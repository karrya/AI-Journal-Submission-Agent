from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import (
    Author,
    AuthorAuthorization,
    JournalAccount,
    Submission,
    User,
    utc_now,
)
from app.models.submission_automation import SubmissionFile, SubmissionTask
from app.schemas.submissions import SubmissionCreate, SubmissionFileInput, SubmissionPrepare
from app.services.submission_preparation import SubmissionPreparationService
from app.services.submissions import SubmissionService


def prepare_input(
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    *,
    key="prepare-key-00000001",
    declarations=None,
    files=None,
    version=None,
    account=None,
):
    return SubmissionPrepare(
        manuscript_version_id=(version or manuscript_version).id,
        journal_account_id=(account or journal_account).id,
        idempotency_key=key,
        declarations=(
            {"original_work": True} if declarations is None else declarations
        ),
        files=files
        or [
            SubmissionFileInput(
                manuscript_file_id=manuscript_file.id,
                purpose="main_document",
            )
        ],
    )


def prepare(db_session, operator, prepared_submission, payload):
    return SubmissionPreparationService(
        db_session, operator, "request-prepare-test"
    ).prepare(prepared_submission.id, payload)


def test_prepare_freezes_version_files_authors_account_and_declarations(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    submission_records,
):
    task = prepare(
        db_session,
        operator,
        prepared_submission,
        prepare_input(
            prepared_submission,
            manuscript_version,
            manuscript_file,
            journal_account,
        ),
    )

    assert task.manuscript_version_id == manuscript_version.id
    assert task.journal_account_id == journal_account.id
    assert task.portal_id == submission_records.portal.id
    assert task.task_status == "PENDING"
    assert task.task_type == "SUBMISSION"
    assert task.metadata_snapshot == manuscript_version.metadata_snapshot
    assert task.authors_snapshot == [
        {
            "author_id": submission_records.author.id,
            "display_name": "Submission Author",
            "alternate_names": [],
            "position": 1,
            "is_corresponding": True,
        }
    ]
    assert "gender" not in task.authors_snapshot[0]
    assert task.declarations == {"original_work": True}
    assert len(task.payload_hash) == 64
    assert len(task.request_hash) == 64
    snapshot = db_session.scalar(
        select(SubmissionFile).where(SubmissionFile.submission_task_id == task.id)
    )
    assert snapshot.manuscript_version_id == manuscript_version.id
    assert snapshot.original_filename == manuscript_file.original_filename
    assert snapshot.size_bytes == manuscript_file.size_bytes
    assert snapshot.sha256 == manuscript_file.sha256
    stored_submission = db_session.get(Submission, str(prepared_submission.id))
    assert stored_submission.status == "preparing"


def test_prepare_freezes_gender_only_when_platform_declares_control(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    submission_records,
):
    submission_records.author.gender = "female"
    submission_records.portal.adapter_capability_config = {
        "selectors": {"author_gender": "#author-{position}-gender"}
    }
    db_session.commit()
    task = prepare(
        db_session,
        operator,
        prepared_submission,
        prepare_input(
            prepared_submission,
            manuscript_version,
            manuscript_file,
            journal_account,
            key="prepare-key-with-gender",
        ),
    )
    assert task.authors_snapshot[0]["gender"] == "female"


def test_prepare_rejects_missing_declared_gender_before_creating_task(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    submission_records,
):
    submission_records.portal.adapter_capability_config = {
        "selectors": {"author_gender": "#author-{position}-gender"}
    }
    db_session.commit()
    with pytest.raises(AppError) as caught:
        prepare(
            db_session,
            operator,
            prepared_submission,
            prepare_input(
                prepared_submission,
                manuscript_version,
                manuscript_file,
                journal_account,
                key="prepare-key-missing-gender",
            ),
        )
    assert caught.value.status_code == 422
    assert caught.value.code == "SUBMISSION_PROFILE_INCOMPLETE"
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 0


def test_prepare_treats_missing_adapter_config_as_no_gender_control(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    submission_records,
):
    submission_records.portal.adapter_capability_config = None
    db_session.commit()
    task = prepare(
        db_session,
        operator,
        prepared_submission,
        prepare_input(
            prepared_submission,
            manuscript_version,
            manuscript_file,
            journal_account,
            key="prepare-key-null-capability-config",
        ),
    )
    assert "gender" not in task.authors_snapshot[0]


def test_prepare_rejects_file_from_another_version(
    db_session,
    operator,
    prepared_submission,
    other_version_file,
    journal_account,
    manuscript_version,
):
    with pytest.raises(AppError) as caught:
        prepare(
            db_session,
            operator,
            prepared_submission,
            prepare_input(
                prepared_submission,
                manuscript_version,
                other_version_file,
                journal_account,
                key="prepare-key-cross-version",
            ),
        )
    assert caught.value.status_code == 422
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 0


def test_prepare_rejects_account_from_another_author(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    submission_records,
):
    other_author = Author(display_name="Other Author", alternate_names=[])
    db_session.add(other_author)
    db_session.flush()
    other_account = JournalAccount(
        author_id=other_author.id,
        portal_id=submission_records.portal.id,
        login_name="other@example.test",
        normalized_login_name="other@example.test",
        credential_ref=str(uuid4()),
        status="active",
    )
    db_session.add(other_account)
    db_session.commit()

    with pytest.raises(AppError) as caught:
        prepare(
            db_session,
            operator,
            prepared_submission,
            prepare_input(
                prepared_submission,
                manuscript_version,
                manuscript_file,
                journal_account,
                account=other_account,
                key="prepare-key-other-author",
            ),
        )
    assert caught.value.status_code == 422
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 0


def test_prepare_rejects_account_from_another_portal(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    submission_records,
):
    other_account = JournalAccount(
        author_id=submission_records.author.id,
        portal_id=submission_records.second_portal.id,
        login_name="other-portal@example.test",
        normalized_login_name="other-portal@example.test",
        credential_ref=str(uuid4()),
        status="active",
    )
    db_session.add(other_account)
    db_session.commit()

    with pytest.raises(AppError) as caught:
        prepare(
            db_session,
            operator,
            prepared_submission,
            prepare_input(
                prepared_submission,
                manuscript_version,
                manuscript_file,
                journal_account,
                account=other_account,
                key="prepare-key-other-portal",
            ),
        )
    assert caught.value.status_code == 422
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 0


def test_prepare_rejects_archived_manuscript(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    submission_records,
):
    submission_records.manuscript.status = "archived"
    db_session.commit()
    with pytest.raises(AppError) as caught:
        prepare(
            db_session,
            operator,
            prepared_submission,
            prepare_input(
                prepared_submission,
                manuscript_version,
                manuscript_file,
                journal_account,
                key="prepare-key-archived-01",
            ),
        )
    assert caught.value.status_code == 409
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 0


def test_prepare_rejects_non_editorial_manager_submission(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    submission_records,
):
    submission = SubmissionService(
        db_session, operator, "manual-submission"
    ).create_for_manuscript(
        submission_records.manuscript.id,
        SubmissionCreate(
            author_id=submission_records.author.id,
            journal_id=submission_records.second_journal.id,
            portal_id=submission_records.second_portal.id,
        ),
    )
    account = JournalAccount(
        author_id=submission_records.author.id,
        portal_id=submission_records.second_portal.id,
        login_name="manual@example.test",
        normalized_login_name="manual@example.test",
        credential_ref=str(uuid4()),
        status="active",
    )
    db_session.add(account)
    db_session.commit()
    with pytest.raises(AppError) as caught:
        prepare(
            db_session,
            operator,
            submission,
            prepare_input(
                submission,
                manuscript_version,
                manuscript_file,
                account,
                key="prepare-key-manual-0001",
            ),
        )
    assert caught.value.status_code == 422
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 0


def test_prepare_rejects_unsupported_adapter(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    submission_records,
):
    submission_records.portal.adapter_support_status = "UNSUPPORTED"
    db_session.commit()
    with pytest.raises(AppError) as caught:
        prepare(
            db_session,
            operator,
            prepared_submission,
            prepare_input(
                prepared_submission,
                manuscript_version,
                manuscript_file,
                journal_account,
                key="prepare-key-adapter-01",
            ),
        )
    assert caught.value.status_code == 409
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 0


def test_prepare_rejects_duplicate_file_purpose(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
):
    duplicate = SubmissionFileInput(
        manuscript_file_id=manuscript_file.id, purpose="main_document"
    )
    with pytest.raises(AppError) as caught:
        prepare(
            db_session,
            operator,
            prepared_submission,
            prepare_input(
                prepared_submission,
                manuscript_version,
                manuscript_file,
                journal_account,
                key="prepare-key-duplicate-1",
                files=[duplicate, duplicate],
            ),
        )
    assert caught.value.status_code == 422
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 0


def test_prepare_rejects_missing_required_declaration(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
):
    with pytest.raises(AppError) as caught:
        prepare(
            db_session,
            operator,
            prepared_submission,
            prepare_input(
                prepared_submission,
                manuscript_version,
                manuscript_file,
                journal_account,
                key="prepare-key-declaration",
                declarations={"journal_policy": True},
            ),
        )
    assert caught.value.status_code == 422
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 0


def test_idempotent_retry_returns_original_immutable_snapshot(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    submission_records,
):
    payload = prepare_input(
        prepared_submission,
        manuscript_version,
        manuscript_file,
        journal_account,
        key="prepare-key-immutable-1",
    )
    original = prepare(db_session, operator, prepared_submission, payload)
    frozen_metadata = deepcopy(original.metadata_snapshot)
    frozen_authors = deepcopy(original.authors_snapshot)

    manuscript_version.metadata_snapshot = {"title": "Changed after preparation"}
    submission_records.author.display_name = "Changed Author"
    journal_account.login_name = "changed@example.test"
    db_session.commit()
    repeated = prepare(db_session, operator, prepared_submission, payload)

    assert repeated.id == original.id
    assert repeated.payload_hash == original.payload_hash
    assert repeated.metadata_snapshot == frozen_metadata
    assert repeated.authors_snapshot == frozen_authors
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 1


def test_same_idempotency_key_with_different_payload_conflicts(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
):
    key = "prepare-key-conflict-01"
    prepare(
        db_session,
        operator,
        prepared_submission,
        prepare_input(
            prepared_submission,
            manuscript_version,
            manuscript_file,
            journal_account,
            key=key,
        ),
    )
    with pytest.raises(AppError) as caught:
        prepare(
            db_session,
            operator,
            prepared_submission,
            prepare_input(
                prepared_submission,
                manuscript_version,
                manuscript_file,
                journal_account,
                key=key,
                declarations={"original_work": True, "journal_policy": True},
            ),
        )
    assert caught.value.status_code == 409
    assert caught.value.code == "IDEMPOTENCY_CONFLICT"
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 1


def test_changed_material_requires_a_new_task_without_overwriting_history(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    version_file_factory,
):
    original = prepare(
        db_session,
        operator,
        prepared_submission,
        prepare_input(
            prepared_submission,
            manuscript_version,
            manuscript_file,
            journal_account,
            key="prepare-key-original-01",
        ),
    )
    original_hash = original.payload_hash
    original.task_status = "FAILED"
    db_session.commit()
    new_version, new_file = version_file_factory(
        manuscript_id=str(prepared_submission.manuscript_id), version_number=2
    )

    replacement = prepare(
        db_session,
        operator,
        prepared_submission,
        prepare_input(
            prepared_submission,
            manuscript_version,
            manuscript_file,
            journal_account,
            key="prepare-key-replacement",
            version=new_version,
            files=[
                SubmissionFileInput(
                    manuscript_file_id=new_file.id, purpose="main_document"
                )
            ],
        ),
    )
    assert replacement.id != original.id
    assert replacement.manuscript_version_id == new_version.id
    assert original.payload_hash == original_hash
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 2


def test_active_submission_task_blocks_changed_preparation(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
):
    prepare(
        db_session,
        operator,
        prepared_submission,
        prepare_input(
            prepared_submission,
            manuscript_version,
            manuscript_file,
            journal_account,
        ),
    )
    with pytest.raises(AppError) as caught:
        prepare(
            db_session,
            operator,
            prepared_submission,
            prepare_input(
                prepared_submission,
                manuscript_version,
                manuscript_file,
                journal_account,
                key="prepare-key-second-0001",
            ),
        )
    assert caught.value.status_code == 409
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 1


def test_external_action_failure_blocks_until_reconciliation(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
):
    original = prepare(
        db_session,
        operator,
        prepared_submission,
        prepare_input(
            prepared_submission,
            manuscript_version,
            manuscript_file,
            journal_account,
        ),
    )
    original.task_status = "FAILED"
    original.last_external_action = "FINAL_SUBMIT_STARTED"
    db_session.commit()
    payload = prepare_input(
        prepared_submission,
        manuscript_version,
        manuscript_file,
        journal_account,
        key="prepare-key-after-failure",
    )
    with pytest.raises(AppError) as caught:
        prepare(db_session, operator, prepared_submission, payload)
    assert caught.value.status_code == 409

    original.reconciled_at = utc_now()
    db_session.commit()
    replacement = prepare(db_session, operator, prepared_submission, payload)
    assert replacement.id != original.id


def test_prepare_rejects_changed_file_bytes(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    test_storage_root,
):
    (test_storage_root / manuscript_file.storage_path).write_bytes(
        b"%PDF-1.4\nchanged after upload\n%%EOF\n"
    )
    with pytest.raises(AppError) as caught:
        prepare(
            db_session,
            operator,
            prepared_submission,
            prepare_input(
                prepared_submission,
                manuscript_version,
                manuscript_file,
                journal_account,
                key="prepare-key-bad-hash-001",
            ),
        )
    assert caught.value.status_code == 409
    assert caught.value.code == "FILE_INTEGRITY_ERROR"
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 0


@pytest.mark.parametrize("missing", ["submission:prepare", "credential:use"])
def test_prepare_requires_both_prepare_and_credential_permissions(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    submission_records,
    grant_factory,
    missing,
):
    grants = db_session.scalars(
        select(AuthorAuthorization).where(
            AuthorAuthorization.user_id == operator.id,
            AuthorAuthorization.author_id == submission_records.author.id,
        )
    ).all()
    for grant in grants:
        grant.revoked_at = utc_now()
    db_session.commit()
    permissions = [
        "manuscript:read",
        "manuscript:update",
        "manuscript:file:manage",
        "submission:read",
        "submission:manage",
        "submission:prepare",
        "credential:use",
    ]
    permissions.remove(missing)
    grant_factory(
        user=operator,
        author=submission_records.author,
        permissions=permissions,
        valid_from=grants[0].valid_from,
        valid_to=grants[0].valid_to,
    )

    with pytest.raises(AppError) as caught:
        prepare(
            db_session,
            operator,
            prepared_submission,
            prepare_input(
                prepared_submission,
                manuscript_version,
                manuscript_file,
                journal_account,
                key=f"prepare-key-denied-{missing.split(':')[0]}",
            ),
        )
    assert caught.value.status_code == 403
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 0


def test_submission_task_uniqueness_is_database_enforced():
    constraints = {
        tuple(column.name for column in constraint.columns)
        for constraint in SubmissionTask.__table__.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    }
    assert ("submission_id", "active_scope") in constraints
    assert ("journal_account_id", "active_scope") in constraints
    assert ("idempotency_key",) in constraints
    computed = SubmissionTask.__table__.c.active_scope.computed
    assert computed is not None and computed.persisted is True
    expression = str(computed.sqltext.text)
    assert "reconciled_at" in expression
    assert "last_external_action" in expression
    assert "SUCCEEDED" in expression


def test_concurrent_preparation_of_one_submission_has_one_winner(
    db_engine,
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
):
    barrier = Barrier(2)

    def run(key):
        session = Session(bind=db_engine, expire_on_commit=False)
        try:
            user = session.get(User, operator.id)
            payload = prepare_input(
                prepared_submission,
                manuscript_version,
                manuscript_file,
                journal_account,
                key=key,
            )
            barrier.wait()
            try:
                task = SubmissionPreparationService(
                    session, user, f"concurrent-{key}"
                ).prepare(prepared_submission.id, payload)
                return "ok", task.id
            except AppError as exc:
                session.rollback()
                return "error", exc.status_code
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(run, ["prepare-key-concurrent-a", "prepare-key-concurrent-b"])
        )
    assert sorted(result[0] for result in results) == ["error", "ok"]
    assert [result[1] for result in results if result[0] == "error"] == [409]
    db_session.rollback()
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 1


def test_concurrent_same_idempotency_key_returns_the_same_task(
    db_engine,
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
):
    barrier = Barrier(2)

    def run(_):
        session = Session(bind=db_engine, expire_on_commit=False)
        try:
            user = session.get(User, operator.id)
            payload = prepare_input(
                prepared_submission,
                manuscript_version,
                manuscript_file,
                journal_account,
                key="prepare-key-concurrent-same",
            )
            barrier.wait()
            task = SubmissionPreparationService(
                session, user, "concurrent-idempotent"
            ).prepare(prepared_submission.id, payload)
            return task.id
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        task_ids = list(pool.map(run, range(2)))
    assert task_ids[0] == task_ids[1]
    db_session.rollback()
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 1


def test_prepare_api_returns_dedicated_snapshot_response_without_secrets(
    client,
    operator_context,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
):
    response = client.post(
        f"/api/v1/submissions/{prepared_submission.id}/prepare",
        json={
            "manuscript_version_id": manuscript_version.id,
            "journal_account_id": journal_account.id,
            "idempotency_key": "prepare-key-api-000001",
            "declarations": {"original_work": True},
            "files": [
                {
                    "manuscript_file_id": manuscript_file.id,
                    "purpose": "main_document",
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["submission_id"] == str(prepared_submission.id)
    assert body["manuscript_version_id"] == manuscript_version.id
    assert body["task_status"] == "PENDING"
    assert len(body["payload_hash"]) == 64
    assert body["declarations"] == {"original_work": True}
    assert "credential_ref" not in response.text
    assert "request_hash" not in body
    assert "storage_path" not in body
