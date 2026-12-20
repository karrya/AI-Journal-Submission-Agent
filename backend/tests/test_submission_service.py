from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import (
    Author,
    Manuscript,
    ManuscriptAuthor,
    ManuscriptVersion,
    OperationLog,
    Submission,
    SubmissionStatusHistory,
    SubmissionTask,
    User,
)
from app.schemas.submissions import SubmissionCreate, SubmissionTransition
from app.services.submission_workflow import SubmissionWorkflowService
from app.services.submissions import SubmissionService


pytestmark = pytest.mark.usefixtures("verified_submission_accounts")


def grant_submission_permissions(
    grant_factory, *, user, author, permissions=("submission:read", "submission:manage")
):
    now = datetime.now(UTC)
    return grant_factory(
        user=user,
        author=author,
        permissions=list(permissions),
        valid_from=now - timedelta(minutes=5),
        valid_to=now + timedelta(hours=1),
    )


def submission_payload(records, **overrides):
    values = {
        "author_id": records.author.id,
        "journal_id": records.journal.id,
        "portal_id": records.portal.id,
    }
    values.update(overrides)
    return SubmissionCreate(**values)


def assert_error(caught, status_code, code):
    assert caught.value.status_code == status_code
    assert caught.value.code == code


def test_same_manuscript_can_plan_different_journals(
    db_session, operator, submission_records, grant_factory
):
    grant_submission_permissions(
        grant_factory, user=operator, author=submission_records.author
    )
    service = SubmissionService(db_session, operator, "request-create")
    first = service.create_for_manuscript(
        submission_records.manuscript.id,
        submission_payload(submission_records),
    )
    second = service.create_for_manuscript(
        submission_records.manuscript.id,
        submission_payload(
            submission_records,
            journal_id=submission_records.second_journal.id,
            portal_id=submission_records.second_portal.id,
        ),
    )
    assert first.id != second.id
    assert first.round_number == second.round_number == 1
    assert first.journal_name == "Journal A"
    assert first.publisher_name == "Elsevier"
    assert set(first.allowed_transitions) == {"preparing", "submitted", "cancelled"}
    assert db_session.get(Manuscript, first.manuscript_id).status == "active"


def test_response_projects_latest_task_with_deterministic_order(
    db_session,
    operator,
    submission_records,
    grant_factory,
    verified_submission_accounts,
):
    grant_submission_permissions(
        grant_factory, user=operator, author=submission_records.author
    )
    service = SubmissionService(db_session, operator, "request-latest-task")
    created = service.create_for_manuscript(
        submission_records.manuscript.id, submission_payload(submission_records)
    )
    assert created.latest_task_status is None
    assert created.latest_task_step is None

    version = ManuscriptVersion(
        manuscript_id=submission_records.manuscript.id,
        version_number=1,
        label="Frozen",
        metadata_snapshot={"title": "Frozen", "authors": []},
    )
    db_session.add(version)
    db_session.flush()
    common = {
        "submission_id": str(created.id),
        "manuscript_version_id": version.id,
        "journal_account_id": verified_submission_accounts[0].id,
        "portal_id": submission_records.portal.id,
        "adapter_code": "EDITORIAL_MANAGER",
        "adapter_version": "1.0.0",
        "metadata_snapshot": {},
        "authors_snapshot": [],
        "declarations": {},
        "payload_hash": "a" * 64,
        "request_hash": "b" * 64,
    }
    older = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    tied = older + timedelta(hours=1)
    db_session.add_all(
        [
            SubmissionTask(
                id="ffffffff-ffff-ffff-ffff-ffffffffffff",
                created_at=older,
                task_status="FAILED",
                current_step="FAILED",
                idempotency_key=f"older-{uuid4()}",
                **common,
            ),
            SubmissionTask(
                id="00000000-0000-0000-0000-000000000001",
                created_at=tied,
                task_status="FAILED",
                current_step="FAILED",
                idempotency_key=f"tied-low-{uuid4()}",
                **common,
            ),
            SubmissionTask(
                id="00000000-0000-0000-0000-000000000002",
                created_at=tied,
                task_status="SUCCEEDED",
                current_step="SUBMITTED",
                idempotency_key=f"tied-high-{uuid4()}",
                **common,
            ),
        ]
    )
    db_session.commit()

    detail = service.get(str(created.id))
    listed = service.list(
        submission_records.manuscript.id, page=1, page_size=20, status=None
    )
    assert detail.latest_task_status == "SUCCEEDED"
    assert detail.latest_task_step == "SUBMITTED"
    assert listed.items[0].latest_task_status == "SUCCEEDED"
    assert listed.items[0].latest_task_step == "SUBMITTED"


def test_manage_requires_explicit_author_grant(db_session, operator, submission_records):
    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, operator, "request-denied").create_for_manuscript(
            submission_records.manuscript.id,
            submission_payload(submission_records),
        )
    assert_error(caught, 403, "PERMISSION_DENIED")


def test_manuscript_update_does_not_imply_submission_manage(
    db_session, operator, submission_records, grant_factory
):
    grant_submission_permissions(
        grant_factory,
        user=operator,
        author=submission_records.author,
        permissions=("manuscript:read", "manuscript:update"),
    )
    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, operator, "request-denied").create_for_manuscript(
            submission_records.manuscript.id,
            submission_payload(submission_records),
        )
    assert_error(caught, 403, "PERMISSION_DENIED")


def test_role_capability_and_author_grant_are_intersected(
    db_session, reviewer, submission_records, grant_factory
):
    grant_submission_permissions(
        grant_factory, user=reviewer, author=submission_records.author
    )
    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, reviewer, "request-reviewer").create_for_manuscript(
            submission_records.manuscript.id,
            submission_payload(submission_records),
        )
    assert_error(caught, 403, "PERMISSION_DENIED")


def test_same_journal_cannot_have_two_active_rounds(
    db_session, operator, submission_records, grant_factory
):
    grant_submission_permissions(
        grant_factory, user=operator, author=submission_records.author
    )
    service = SubmissionService(db_session, operator, "request-duplicate")
    service.create_for_manuscript(
        submission_records.manuscript.id, submission_payload(submission_records)
    )
    with pytest.raises(AppError) as caught:
        service.create_for_manuscript(
            submission_records.manuscript.id, submission_payload(submission_records)
        )
    assert_error(caught, 409, "SUBMISSION_ROUND_ACTIVE")


def test_rejected_round_allows_incremented_new_round(
    db_session, operator, submission_records, grant_factory
):
    grant_submission_permissions(
        grant_factory, user=operator, author=submission_records.author
    )
    service = SubmissionService(db_session, operator, "request-new-round")
    first = service.create_for_manuscript(
        submission_records.manuscript.id, submission_payload(submission_records)
    )
    submission = db_session.get(Submission, str(first.id))
    submission.status = "rejected"
    db_session.commit()

    second = service.create_for_manuscript(
        submission_records.manuscript.id, submission_payload(submission_records)
    )
    assert second.round_number == 2
    assert second.id != first.id


def test_portal_must_belong_to_target_journal(
    db_session, operator, submission_records, grant_factory
):
    grant_submission_permissions(
        grant_factory, user=operator, author=submission_records.author
    )
    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, operator, "request-portal").create_for_manuscript(
            submission_records.manuscript.id,
            submission_payload(
                submission_records, portal_id=submission_records.second_portal.id
            ),
        )
    assert_error(caught, 422, "VALIDATION_ERROR")


def test_author_must_match_manuscript_owner(
    db_session, operator, submission_records, grant_factory
):
    other = Author(display_name="Signed Coauthor", alternate_names=[])
    db_session.add(other)
    db_session.flush()
    db_session.add(
        ManuscriptAuthor(
            manuscript_id=submission_records.manuscript.id,
            author_id=other.id,
            position=2,
            is_corresponding=False,
        )
    )
    db_session.commit()
    grant_submission_permissions(grant_factory, user=operator, author=other)
    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, operator, "request-author").create_for_manuscript(
            submission_records.manuscript.id,
            submission_payload(submission_records, author_id=other.id),
        )
    assert_error(caught, 422, "VALIDATION_ERROR")


def test_author_must_be_a_manuscript_signatory(
    db_session, operator, submission_records, grant_factory
):
    other = Author(display_name="Non-signatory", alternate_names=[])
    db_session.add(other)
    db_session.commit()
    submission_records.manuscript.owner_author_id = other.id
    db_session.commit()
    grant_submission_permissions(grant_factory, user=operator, author=other)
    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, operator, "request-signatory").create_for_manuscript(
            submission_records.manuscript.id,
            submission_payload(submission_records, author_id=other.id),
        )
    assert_error(caught, 422, "VALIDATION_ERROR")


def test_archived_manuscript_cannot_create_submission(
    db_session, operator, submission_records, grant_factory
):
    grant_submission_permissions(
        grant_factory, user=operator, author=submission_records.author
    )
    submission_records.manuscript.status = "archived"
    db_session.commit()
    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, operator, "request-archived").create_for_manuscript(
            submission_records.manuscript.id, submission_payload(submission_records)
        )
    assert_error(caught, 409, "INVALID_MANUSCRIPT_STATE")


def test_list_get_and_status_filter(
    db_session, operator, submission_records, grant_factory
):
    grant_submission_permissions(
        grant_factory, user=operator, author=submission_records.author
    )
    service = SubmissionService(db_session, operator, "request-query")
    first = service.create_for_manuscript(
        submission_records.manuscript.id, submission_payload(submission_records)
    )
    second = service.create_for_manuscript(
        submission_records.manuscript.id,
        submission_payload(
            submission_records,
            journal_id=submission_records.second_journal.id,
            portal_id=submission_records.second_portal.id,
        ),
    )
    service.transition(
        str(first.id),
        SubmissionTransition(target="cancelled", note="No longer a target"),
    )

    page = service.list(
        submission_records.manuscript.id, page=1, page_size=1, status=None
    )
    assert page.total == 2
    assert page.page == page.page_size == 1
    assert len(page.items) == 1
    cancelled = service.list(
        submission_records.manuscript.id, page=1, page_size=20, status="cancelled"
    )
    assert [item.id for item in cancelled.items] == [first.id]
    assert service.get(str(second.id)).journal_id == second.journal_id


def test_manual_transition_appends_one_history_row_per_change(
    db_session, operator, submission_records, grant_factory
):
    grant_submission_permissions(
        grant_factory, user=operator, author=submission_records.author
    )
    service = SubmissionService(db_session, operator, "request-history")
    created = service.create_for_manuscript(
        submission_records.manuscript.id, submission_payload(submission_records)
    )
    submitted_at = datetime.now(UTC) - timedelta(minutes=10)
    transitions = [
        SubmissionTransition(target="preparing", note="Preparing the files"),
        SubmissionTransition(
            target="submitted",
            note="Submitted on the journal site",
            submitted_at=submitted_at,
            external_manuscript_id="JOURNAL-123",
        ),
        SubmissionTransition(target="under_review", note="Editor sent it to review"),
        SubmissionTransition(target="rejected", note="Decision received"),
    ]
    for payload in transitions:
        service.transition(str(created.id), payload)

    history = list(
        db_session.scalars(
            select(SubmissionStatusHistory)
            .where(SubmissionStatusHistory.submission_id == str(created.id))
            .order_by(SubmissionStatusHistory.created_at, SubmissionStatusHistory.id)
        )
    )
    assert len(history) == len(transitions)
    assert [item.from_status for item in history] == [
        "planned",
        "preparing",
        "submitted",
        "under_review",
    ]
    assert [item.to_status for item in history] == [
        "preparing",
        "submitted",
        "under_review",
        "rejected",
    ]
    assert [item.note for item in history] == [item.note for item in transitions]
    assert {item.source for item in history} == {"manual"}
    assert {item.actor_user_id for item in history} == {operator.id}
    stored = db_session.get(Submission, str(created.id))
    assert stored.submitted_at == submitted_at.replace(tzinfo=None)
    assert stored.external_manuscript_id == "JOURNAL-123"


def test_submitted_requires_actual_submission_time_and_note_is_required(
    db_session, operator, submission_records, grant_factory
):
    grant_submission_permissions(
        grant_factory, user=operator, author=submission_records.author
    )
    service = SubmissionService(db_session, operator, "request-validation")
    created = service.create_for_manuscript(
        submission_records.manuscript.id, submission_payload(submission_records)
    )
    with pytest.raises(AppError) as caught:
        service.transition(
            str(created.id),
            SubmissionTransition(target="submitted", note="Missing actual time"),
        )
    assert_error(caught, 422, "VALIDATION_ERROR")
    with pytest.raises(AppError) as caught:
        service.transition(
            str(created.id),
            SubmissionTransition.model_construct(target="cancelled", note="  "),
        )
    assert_error(caught, 422, "VALIDATION_ERROR")
    assert db_session.get(Submission, str(created.id)).status == "planned"
    assert db_session.scalar(select(SubmissionStatusHistory)) is None


def test_invalid_manual_transition_does_not_change_state_or_history(
    db_session, operator, submission_records, grant_factory
):
    grant_submission_permissions(
        grant_factory, user=operator, author=submission_records.author
    )
    service = SubmissionService(db_session, operator, "request-invalid")
    created = service.create_for_manuscript(
        submission_records.manuscript.id, submission_payload(submission_records)
    )
    with pytest.raises(AppError) as caught:
        service.transition(
            str(created.id), SubmissionTransition(target="accepted", note="Invalid")
        )
    assert_error(caught, 409, "INVALID_SUBMISSION_STATE")
    assert db_session.get(Submission, str(created.id)).status == "planned"
    assert db_session.scalar(select(SubmissionStatusHistory)) is None


@pytest.mark.parametrize(
    "source,target",
    [
        ("planned", "preparing"),
        ("planned", "submitted"),
        ("planned", "cancelled"),
        ("preparing", "submitted"),
        ("preparing", "cancelled"),
        ("awaiting_confirmation", "cancelled"),
        ("submitted", "under_review"),
        ("submitted", "revision_requested"),
        ("submitted", "accepted"),
        ("submitted", "rejected"),
        ("submitted", "withdrawn"),
        ("under_review", "revision_requested"),
        ("under_review", "accepted"),
        ("under_review", "rejected"),
        ("under_review", "withdrawn"),
        ("revision_requested", "preparing"),
    ],
)
def test_workflow_allows_only_documented_manual_targets(source, target):
    submission = Submission(status=source)
    SubmissionWorkflowService().transition(submission, target)
    assert submission.status == target


@pytest.mark.parametrize(
    "source,target",
    [
        ("awaiting_confirmation", "submitted"),
        ("submission_unknown", "preparing"),
        ("accepted", "withdrawn"),
        ("planned", "submission_unknown"),
    ],
)
def test_workflow_rejects_non_manual_or_terminal_transitions(source, target):
    submission = Submission(status=source)
    with pytest.raises(AppError) as caught:
        SubmissionWorkflowService().transition(submission, target)
    assert_error(caught, 409, "INVALID_SUBMISSION_STATE")
    assert submission.status == source


def run_concurrent_creates(db_engine, records, operator, targets):
    def create(journal_id: str, portal_id: str) -> str:
        try:
            with Session(bind=db_engine, expire_on_commit=False) as session:
                user = session.get(User, operator.id)
                SubmissionService(session, user, "request-concurrent").create_for_manuscript(
                    records.manuscript.id,
                    SubmissionCreate(
                        author_id=records.author.id,
                        journal_id=journal_id,
                        portal_id=portal_id,
                    ),
                )
                return "created"
        except AppError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(lambda args: create(*args), targets))


def test_concurrent_same_journal_round_has_one_winner(
    db_engine, submission_records, operator, grant_factory
):
    grant_submission_permissions(
        grant_factory, user=operator, author=submission_records.author
    )
    outcomes = run_concurrent_creates(
        db_engine,
        submission_records,
        operator,
        [
            (submission_records.journal.id, submission_records.portal.id),
            (submission_records.journal.id, submission_records.portal.id),
        ],
    )
    assert sorted(outcomes) == ["SUBMISSION_ROUND_ACTIVE", "created"]


def test_concurrent_different_journals_both_create(
    db_engine, submission_records, operator, grant_factory
):
    grant_submission_permissions(
        grant_factory, user=operator, author=submission_records.author
    )
    outcomes = run_concurrent_creates(
        db_engine,
        submission_records,
        operator,
        [
            (submission_records.journal.id, submission_records.portal.id),
            (
                submission_records.second_journal.id,
                submission_records.second_portal.id,
            ),
        ],
    )
    assert sorted(outcomes) == ["created", "created"]


def test_create_and_transition_write_business_audits(
    db_session, operator, submission_records, grant_factory
):
    grant_submission_permissions(
        grant_factory, user=operator, author=submission_records.author
    )
    service = SubmissionService(db_session, operator, "request-audit")
    created = service.create_for_manuscript(
        submission_records.manuscript.id, submission_payload(submission_records)
    )
    service.transition(
        str(created.id), SubmissionTransition(target="cancelled", note="Cancelled")
    )
    logs = list(
        db_session.scalars(
            select(OperationLog).where(OperationLog.request_id == "request-audit")
        )
    )
    assert {log.action for log in logs} == {"submission.create", "submission.transition"}
    assert {log.target_id for log in logs} == {str(created.id)}
    assert {log.actor_user_id for log in logs} == {operator.id}
    assert all(log.result == "success" for log in logs)


def test_missing_manuscript_and_submission_return_not_found(
    db_session, operator, submission_records, grant_factory
):
    grant_submission_permissions(
        grant_factory, user=operator, author=submission_records.author
    )
    service = SubmissionService(db_session, operator, "request-missing")
    with pytest.raises(AppError) as caught:
        service.create_for_manuscript(str(uuid4()), submission_payload(submission_records))
    assert_error(caught, 404, "RESOURCE_NOT_FOUND")
    with pytest.raises(AppError) as caught:
        service.get(str(uuid4()))
    assert_error(caught, 404, "RESOURCE_NOT_FOUND")
