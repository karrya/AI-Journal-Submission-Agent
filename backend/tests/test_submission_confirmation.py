from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import (
    JournalAccount,
    OperationLog,
    Submission,
    SubmissionConfirmation,
    SubmissionEvidence,
    SubmissionTask,
    User,
    UserRole,
    utc_now,
)
from app.schemas.submissions import SubmissionFileInput, SubmissionPrepare
from app.services.audit import AuditService
from app.services.credentials import DEFAULT_KEYCHAIN_SERVICE
from app.services.submission_confirmation import SubmissionConfirmationService
from app.services.submission_preparation import SubmissionPreparationService
from app.services.submission_task_workflow import FINAL_SUBMIT_ACTION


def expected_summary_hash(task: SubmissionTask) -> str:
    encoded = json.dumps(
        {"payload_hash": task.payload_hash, "summary": task.confirmation_summary},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


@pytest.fixture
def confirmation_grant(db_session, operator, prepared_submission, submission_records, grant_factory):
    return grant_factory(
        user=operator,
        author=submission_records.author,
        permission="submission:confirm",
        valid_from=datetime.now(UTC) - timedelta(minutes=5),
        valid_to=datetime.now(UTC) + timedelta(hours=1),
    )


@pytest.fixture
def waiting_submission_task(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    fake_keyring,
    confirmation_grant,
):
    fake_keyring.set_password(
        DEFAULT_KEYCHAIN_SERVICE,
        journal_account.credential_ref,
        "test-only-submission-secret",
    )
    task = SubmissionPreparationService(
        db_session, operator, "confirmation-preparation"
    ).prepare(
        prepared_submission.id,
        SubmissionPrepare(
            manuscript_version_id=manuscript_version.id,
            journal_account_id=journal_account.id,
            idempotency_key="confirmation-prepare-0001",
            declarations={"original_work": True},
            files=[
                SubmissionFileInput(
                    manuscript_file_id=manuscript_file.id,
                    purpose="main_document",
                )
            ],
        ),
    )
    submission = db_session.get(Submission, prepared_submission.id)
    assert submission is not None
    submission.status = "awaiting_confirmation"
    task.task_status = "NEEDS_SUBMISSION_CONFIRMATION"
    task.current_step = "AWAITING_FINAL_SUBMIT_CONFIRMATION"
    task.confirmation_summary = {
        "title": task.metadata_snapshot["title"],
        "external_manuscript_id": "EM-DRAFT-1",
    }
    db_session.add(
        SubmissionEvidence(
            submission_id=submission.id,
            submission_task_id=task.id,
            kind="before_final_submit",
            content_type="image/png",
            storage_path=f"submissions/{submission.id}/evidence/before.png",
            sha256="a" * 64,
            evidence_metadata={"size_bytes": 8},
        )
    )
    db_session.commit()
    return task


def consume(service, task, challenge, user, **overrides):
    values = {
        "task": task,
        "confirmation_id": challenge.id,
        "token": challenge.token,
        "summary_hash": challenge.summary_hash,
        "user": user,
    }
    values.update(overrides)
    return service.consume(**values)


def test_challenge_is_hash_only_short_lived_and_context_has_no_token(
    db_session, waiting_submission_task, operator
):
    service = SubmissionConfirmationService(db_session)
    before = utc_now()
    challenge = service.create_challenge(task=waiting_submission_task, user=operator)
    db_session.commit()

    assert challenge.summary_hash == expected_summary_hash(waiting_submission_task)
    record = db_session.get(SubmissionConfirmation, challenge.id)
    assert record is not None
    assert record.token_hash == hashlib.sha256(challenge.token.encode()).hexdigest()
    assert record.token_hash != challenge.token
    assert record.action_type == FINAL_SUBMIT_ACTION
    assert record.requested_by == operator.id
    assert before + timedelta(seconds=599) <= record.expires_at <= before + timedelta(seconds=601)

    context = service.context(task=waiting_submission_task, user=operator)
    assert context.summary == waiting_submission_task.confirmation_summary
    assert context.summary_hash == challenge.summary_hash
    assert len(context.evidence_ids) == 1
    assert context.allowed_actions == ["confirm_submission"]
    assert "token" not in context.model_dump()


def test_changed_summary_invalidates_confirmation(
    db_session, waiting_submission_task, operator
):
    service = SubmissionConfirmationService(db_session)
    challenge = service.create_challenge(task=waiting_submission_task, user=operator)
    waiting_submission_task.confirmation_summary = {
        **waiting_submission_task.confirmation_summary,
        "title": "changed",
    }
    db_session.commit()

    with pytest.raises(AppError) as caught:
        consume(service, waiting_submission_task, challenge, operator)
    assert caught.value.code == "CONFIRMATION_INVALID"
    record = db_session.get(SubmissionConfirmation, challenge.id)
    assert record is not None and record.consumed_at is None
    assert waiting_submission_task.task_status == "NEEDS_SUBMISSION_CONFIRMATION"


@pytest.mark.parametrize(
    ("override", "expected_code"),
    [
        ({"token": "wrong-token"}, "CONFIRMATION_INVALID"),
        ({"summary_hash": "0" * 64}, "CONFIRMATION_INVALID"),
    ],
)
def test_wrong_token_or_client_summary_is_invalid_without_side_effects(
    db_session, waiting_submission_task, operator, override, expected_code
):
    service = SubmissionConfirmationService(db_session)
    challenge = service.create_challenge(task=waiting_submission_task, user=operator)
    db_session.commit()

    with pytest.raises(AppError) as caught:
        consume(service, waiting_submission_task, challenge, operator, **override)
    assert caught.value.code == expected_code
    db_session.expire_all()
    assert db_session.get(SubmissionConfirmation, challenge.id).consumed_at is None
    assert db_session.get(SubmissionTask, waiting_submission_task.id).task_status == (
        "NEEDS_SUBMISSION_CONFIRMATION"
    )


def test_other_user_cannot_consume_even_with_confirmation_permission(
    db_session,
    waiting_submission_task,
    operator,
    submission_records,
    user_factory,
    grant_factory,
):
    other = user_factory("other-confirmer", roles=("submission_operator",))
    grant_factory(
        user=other,
        author=submission_records.author,
        permission="submission:confirm",
        valid_from=datetime.now(UTC) - timedelta(minutes=5),
        valid_to=datetime.now(UTC) + timedelta(hours=1),
    )
    service = SubmissionConfirmationService(db_session)
    challenge = service.create_challenge(task=waiting_submission_task, user=operator)
    db_session.commit()

    with pytest.raises(AppError) as caught:
        consume(service, waiting_submission_task, challenge, other)
    assert caught.value.code == "CONFIRMATION_INVALID"
    assert db_session.get(SubmissionConfirmation, challenge.id).consumed_at is None


def test_expired_confirmation_is_stable_and_does_not_authorize_task(
    db_session, waiting_submission_task, operator
):
    service = SubmissionConfirmationService(db_session)
    challenge = service.create_challenge(task=waiting_submission_task, user=operator)
    record = db_session.get(SubmissionConfirmation, challenge.id)
    record.expires_at = utc_now() - timedelta(seconds=1)
    db_session.commit()

    with pytest.raises(AppError) as caught:
        consume(service, waiting_submission_task, challenge, operator)
    assert caught.value.code == "CONFIRMATION_EXPIRED"
    assert waiting_submission_task.task_status == "NEEDS_SUBMISSION_CONFIRMATION"


def test_task_state_is_rechecked_at_consume(
    db_session, waiting_submission_task, operator
):
    service = SubmissionConfirmationService(db_session)
    challenge = service.create_challenge(task=waiting_submission_task, user=operator)
    waiting_submission_task.task_status = "CANCELLED"
    db_session.commit()

    with pytest.raises(AppError) as caught:
        consume(service, waiting_submission_task, challenge, operator)
    assert caught.value.code == "INVALID_TASK_STATE"
    assert db_session.get(SubmissionConfirmation, challenge.id).consumed_at is None


def test_challenge_requires_waiting_state(
    db_session, waiting_submission_task, operator
):
    waiting_submission_task.task_status = "PENDING"
    db_session.commit()
    with pytest.raises(AppError) as caught:
        SubmissionConfirmationService(db_session).create_challenge(
            task=waiting_submission_task, user=operator
        )
    assert caught.value.code == "INVALID_TASK_STATE"
    assert db_session.scalars(select(SubmissionConfirmation)).all() == []


@pytest.mark.parametrize("revocation", ["grant", "role"])
def test_consume_rechecks_authorization_and_role(
    db_session,
    waiting_submission_task,
    operator,
    confirmation_grant,
    revocation,
):
    service = SubmissionConfirmationService(db_session)
    challenge = service.create_challenge(task=waiting_submission_task, user=operator)
    db_session.commit()
    if revocation == "grant":
        confirmation_grant.revoked_at = utc_now()
    else:
        for role in db_session.scalars(
            select(UserRole).where(UserRole.user_id == operator.id)
        ):
            db_session.delete(role)
    db_session.commit()

    with pytest.raises(AppError) as caught:
        consume(service, waiting_submission_task, challenge, operator)
    assert caught.value.status_code == 403
    db_session.expire_all()
    assert db_session.get(SubmissionConfirmation, challenge.id).consumed_at is None
    assert db_session.get(SubmissionTask, waiting_submission_task.id).task_status == (
        "NEEDS_SUBMISSION_CONFIRMATION"
    )


def test_consume_rechecks_frozen_journal_account(
    db_session, waiting_submission_task, operator
):
    service = SubmissionConfirmationService(db_session)
    challenge = service.create_challenge(task=waiting_submission_task, user=operator)
    account = db_session.get(JournalAccount, waiting_submission_task.journal_account_id)
    assert account is not None
    account.status = "disabled"
    db_session.commit()

    with pytest.raises(AppError) as caught:
        consume(service, waiting_submission_task, challenge, operator)
    assert caught.value.code == "SUBMISSION_PREREQUISITE_INVALID"
    db_session.expire_all()
    assert db_session.get(SubmissionConfirmation, challenge.id).consumed_at is None
    assert db_session.get(SubmissionTask, waiting_submission_task.id).task_status == (
        "NEEDS_SUBMISSION_CONFIRMATION"
    )


def test_duplicate_consume_is_consumed_not_a_second_task_transition(
    db_session, waiting_submission_task, operator
):
    service = SubmissionConfirmationService(db_session)
    challenge = service.create_challenge(task=waiting_submission_task, user=operator)
    db_session.commit()
    consume(service, waiting_submission_task, challenge, operator)

    with pytest.raises(AppError) as caught:
        consume(service, waiting_submission_task, challenge, operator)
    assert caught.value.code == "CONFIRMATION_CONSUMED"
    assert waiting_submission_task.task_status == "PENDING"
    assert waiting_submission_task.current_step == "FINAL_SUBMIT_AUTHORIZED"
    assert db_session.scalar(
        select(func.count())
        .select_from(OperationLog)
        .where(OperationLog.action == "submission.confirm")
    ) == 1


def test_concurrent_consume_has_one_winner_and_stable_consumed_loser(
    db_engine, db_session, waiting_submission_task, operator
):
    service = SubmissionConfirmationService(db_session)
    challenge = service.create_challenge(task=waiting_submission_task, user=operator)
    db_session.commit()
    task_id = waiting_submission_task.id
    user_id = operator.id
    barrier = Barrier(2)

    def attempt():
        with Session(bind=db_engine, expire_on_commit=False) as session:
            task = session.get(SubmissionTask, task_id)
            user = session.get(User, user_id)
            barrier.wait(timeout=10)
            try:
                consume(SubmissionConfirmationService(session), task, challenge, user)
                return "ok"
            except AppError as exc:
                return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(lambda _: attempt(), range(2)))
    assert results == ["CONFIRMATION_CONSUMED", "ok"]

    with Session(bind=db_engine) as session:
        records = session.scalars(
            select(SubmissionConfirmation).where(
                SubmissionConfirmation.submission_task_id == task_id
            )
        ).all()
        assert len(records) == 1
        assert records[0].consumed_at is not None
        task = session.get(SubmissionTask, task_id)
        assert task.task_status == "PENDING"
        assert task.current_step == "FINAL_SUBMIT_AUTHORIZED"
        assert session.scalar(
            select(func.count())
            .select_from(OperationLog)
            .where(OperationLog.action == "submission.confirm")
        ) == 1


def test_consume_rolls_back_confirmation_and_task_if_audit_fails(
    db_session, waiting_submission_task, operator, monkeypatch
):
    service = SubmissionConfirmationService(db_session)
    challenge = service.create_challenge(task=waiting_submission_task, user=operator)
    db_session.commit()

    def fail_audit(*args, **kwargs):
        raise RuntimeError("injected audit failure")

    monkeypatch.setattr(AuditService, "record", fail_audit)
    with pytest.raises(RuntimeError, match="injected audit failure"):
        consume(service, waiting_submission_task, challenge, operator)

    db_session.expire_all()
    assert db_session.get(SubmissionConfirmation, challenge.id).consumed_at is None
    task = db_session.get(SubmissionTask, waiting_submission_task.id)
    assert task.task_status == "NEEDS_SUBMISSION_CONFIRMATION"
    assert task.current_step == "AWAITING_FINAL_SUBMIT_CONFIRMATION"


def test_confirmation_api_flow_and_consumed_cancellation_guard(
    client,
    operator_context,
    db_session,
    waiting_submission_task,
    operator,
):
    base = f"/api/v1/submissions/{waiting_submission_task.submission_id}"
    context = client.get(f"{base}/confirmation-context")
    assert context.status_code == 200, context.text
    assert context.json()["summary"] == waiting_submission_task.confirmation_summary
    assert len(context.json()["evidence_ids"]) == 1
    assert "token" not in context.json()

    issued = client.post(f"{base}/confirmation-challenges")
    assert issued.status_code == 200, issued.text
    challenge = issued.json()
    assert set(challenge) == {"id", "token", "summary_hash"}

    confirmed = client.post(
        f"{base}/confirm-submission",
        json={
            "confirmation_id": challenge["id"],
            "token": challenge["token"],
            "summary_hash": challenge["summary_hash"],
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["task_status"] == "PENDING"
    assert confirmed.json()["current_step"] == "FINAL_SUBMIT_AUTHORIZED"
    assert "token" not in confirmed.json()

    repeated = client.post(
        f"{base}/confirm-submission",
        json={
            "confirmation_id": challenge["id"],
            "token": challenge["token"],
            "summary_hash": challenge["summary_hash"],
        },
    )
    assert repeated.status_code == 409
    assert repeated.json()["code"] == "CONFIRMATION_CONSUMED"
    cancelled = client.post(f"{base}/cancel")
    assert cancelled.status_code == 409
    assert cancelled.json()["code"] == "CONFIRMATION_CONSUMED"


def test_final_confirmation_requires_pre_submit_evidence(
    db_session, waiting_submission_task, operator
):
    for evidence in db_session.scalars(
        select(SubmissionEvidence).where(
            SubmissionEvidence.submission_task_id == waiting_submission_task.id
        )
    ):
        db_session.delete(evidence)
    db_session.commit()
    service = SubmissionConfirmationService(db_session)

    assert service.context(task=waiting_submission_task, user=operator).allowed_actions == []
    with pytest.raises(AppError) as caught:
        service.create_challenge(task=waiting_submission_task, user=operator)
    assert caught.value.code == "CONFIRMATION_EVIDENCE_REQUIRED"
