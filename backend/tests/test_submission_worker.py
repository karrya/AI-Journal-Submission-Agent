from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.automation.adapters import (
    AdapterExecutionError,
    EvidenceInput,
    PreparationResult,
    SubmissionReceipt,
)
from app.core.errors import AppError
from app.models import (
    Manuscript,
    ManuscriptAuthor,
    Submission,
    SubmissionConfirmation,
    SubmissionEvidence,
    SubmissionFile,
    SubmissionTask,
    utc_now,
)
from app.schemas.submissions import (
    SubmissionCreate,
    SubmissionFileInput,
    SubmissionPrepare,
)
from app.services.credentials import DEFAULT_KEYCHAIN_SERVICE
from app.services.submission_preparation import (
    SubmissionPreparationService,
    canonical_payload_hash,
)
from app.services.submissions import SubmissionService
from app.workers.submission_worker import FINAL_SUBMIT_ACTION, SubmissionWorker


class InjectedCrash(AdapterExecutionError):
    def __init__(self, message: str):
        super().__init__(message, retryable=True, code="INJECTED_CRASH")


class FakeRegistry:
    def __init__(self, adapter):
        self.adapter = adapter

    def get(self, adapter_code: str, adapter_version: str):
        assert adapter_code == "EDITORIAL_MANAGER"
        assert adapter_version == "1.0.0"
        return self.adapter


def registry_with(adapter):
    return FakeRegistry(adapter)


def get_task(engine, task_id) -> SubmissionTask:
    with Session(bind=engine, expire_on_commit=False) as session:
        task = session.get(SubmissionTask, str(task_id))
        assert task is not None
        return task


def get_submission(engine, submission_id) -> Submission:
    with Session(bind=engine, expire_on_commit=False) as session:
        submission = session.get(Submission, str(submission_id))
        assert submission is not None
        return submission


def make_worker(db_engine, adapter, **overrides) -> SubmissionWorker:
    values = {
        "worker_id": "worker-test",
        "adapter_registry": registry_with(adapter),
        "retry_base_seconds": 0,
        "retry_jitter_ratio": 0,
    }
    values.update(overrides)
    return SubmissionWorker(db_engine, **values)


@pytest.fixture
def pending_submission_task(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    fake_keyring,
):
    fake_keyring.set_password(
        DEFAULT_KEYCHAIN_SERVICE,
        journal_account.credential_ref,
        "test-only-submission-secret",
    )
    return SubmissionPreparationService(
        db_session, operator, "worker-preparation"
    ).prepare(
        prepared_submission.id,
        SubmissionPrepare(
            manuscript_version_id=manuscript_version.id,
            journal_account_id=journal_account.id,
            idempotency_key="worker-prepare-key-0001",
            declarations={"original_work": True},
            files=[
                SubmissionFileInput(
                    manuscript_file_id=manuscript_file.id,
                    purpose="main_document",
                )
            ],
        ),
    )


@pytest.fixture
def waiting_submission_task(db_session, pending_submission_task, operator):
    task = pending_submission_task
    task.task_status = "PENDING"
    task.current_step = "FINAL_SUBMIT_AUTHORIZED"
    task.checkpoint = {"draft_id": "frozen-draft"}
    task.confirmation_summary = {
        "title": task.metadata_snapshot["title"],
        "files": [
            {
                "purpose": "main_document",
                "sha256": db_session.scalar(
                    select(SubmissionFile.sha256).where(
                        SubmissionFile.submission_task_id == task.id
                    )
                ),
            }
        ],
    }
    summary_hash = canonical_payload_hash(
        {"payload_hash": task.payload_hash, "summary": task.confirmation_summary}
    )
    submission = db_session.get(Submission, task.submission_id)
    submission.status = "awaiting_confirmation"
    db_session.add(
        SubmissionConfirmation(
            submission_id=task.submission_id,
            submission_task_id=task.id,
            action_type=FINAL_SUBMIT_ACTION,
            summary_hash=summary_hash,
            token_hash=hashlib.sha256(b"test-only-consumed-token").hexdigest(),
            requested_by=operator.id,
            expires_at=utc_now() + timedelta(minutes=10),
            consumed_at=utc_now(),
        )
    )
    db_session.commit()
    return task


class RecordingAdapter:
    def __init__(self):
        self.prepare_calls = []
        self.submit_calls = []
        self.uploads = []

    def prepare(self, context) -> PreparationResult:
        self.prepare_calls.append(context)
        self.uploads.extend(context.files)
        for upload in context.files:
            assert upload.path.is_file()
            assert hashlib.sha256(upload.path.read_bytes()).hexdigest() == upload.sha256
        return PreparationResult(
            summary={
                "title": context.metadata["title"],
                "files": [
                    {"purpose": item.purpose, "sha256": item.sha256}
                    for item in context.files
                ],
            },
            checkpoint={"draft_id": "draft-from-fake"},
            evidence=(
                EvidenceInput(
                    "before_final_submit",
                    "image/png",
                    b"\x89PNG\r\n\x1a\nfake-before-submit",
                ),
            ),
        )

    def submit(self, context, expected_summary) -> SubmissionReceipt:
        self.submit_calls.append((context, expected_summary))
        return SubmissionReceipt(
            external_manuscript_id="EM-FAKE-0001",
            external_status="submitted",
            evidence=(
                EvidenceInput(
                    "submission_receipt",
                    "application/json",
                    b'{"receipt":"accepted"}',
                ),
            ),
        )


class CrashBeforeMarkerAdapter:
    def prepare(self, context) -> PreparationResult:
        raise InjectedCrash("crash during prepare")


class CrashAfterMarkerAdapter:
    def submit(self, context, expected_summary) -> SubmissionReceipt:
        raise InjectedCrash("crash before adapter can click")


def test_prepare_waits_for_confirmation_and_uses_private_verified_upload(
    db_engine,
    pending_submission_task,
    manuscript_file,
    test_storage_root,
):
    adapter = RecordingAdapter()
    worker = make_worker(db_engine, adapter)

    assert worker.run_one() is True
    task = get_task(db_engine, pending_submission_task.id)
    assert task.task_status == "NEEDS_SUBMISSION_CONFIRMATION"
    assert task.last_external_action is None
    assert task.confirmation_summary["title"] == "Frozen study v1"
    assert get_submission(db_engine, task.submission_id).status == "awaiting_confirmation"
    assert adapter.submit_calls == []
    assert len(adapter.uploads) == 1
    upload = adapter.uploads[0]
    assert upload.path != test_storage_root / manuscript_file.storage_path
    assert upload.path.is_relative_to(test_storage_root / "temp")
    assert not upload.path.exists()
    assert upload.sha256 == manuscript_file.sha256
    with Session(bind=db_engine) as session:
        evidence = session.scalars(
            select(SubmissionEvidence).where(
                SubmissionEvidence.submission_task_id == task.id,
                SubmissionEvidence.kind == "before_final_submit",
            )
        ).all()
    assert len(evidence) == 1
    assert task.external_evidence_ref == evidence[0].id


def test_crash_after_external_marker_before_click_requires_reconciliation(
    db_engine, waiting_submission_task
):
    worker = make_worker(db_engine, CrashAfterMarkerAdapter())
    worker.run_one()

    task = get_task(db_engine, waiting_submission_task.id)
    assert task.last_external_action == FINAL_SUBMIT_ACTION + "_STARTED"
    assert task.task_status == "FAILED"
    assert task.retryable is False
    assert get_submission(db_engine, task.submission_id).status == "submission_unknown"
    assert worker.claim_next() is None


def test_crash_before_external_marker_can_resume_same_snapshot(
    db_engine, pending_submission_task
):
    worker = make_worker(db_engine, CrashBeforeMarkerAdapter())
    worker.run_one()

    task = get_task(db_engine, pending_submission_task.id)
    assert task.last_external_action is None
    assert task.task_status == "PENDING"
    assert task.retryable is True
    assert task.manuscript_version_id == pending_submission_task.manuscript_version_id
    assert task.payload_hash == pending_submission_task.payload_hash
    assert get_submission(db_engine, task.submission_id).status == "preparing"


def test_final_submitter_observes_committed_marker_and_receipt_is_persisted(
    db_engine, waiting_submission_task
):
    task_id = waiting_submission_task.id

    class MarkerObservingAdapter(RecordingAdapter):
        def submit(self, context, expected_summary):
            assert get_task(db_engine, task_id).last_external_action == (
                "FINAL_SUBMIT_STARTED"
            )
            return super().submit(context, expected_summary)

    adapter = MarkerObservingAdapter()
    make_worker(db_engine, adapter).run_one()

    task = get_task(db_engine, task_id)
    submission = get_submission(db_engine, task.submission_id)
    assert task.task_status == "SUCCEEDED"
    assert submission.status == "submitted"
    assert submission.external_manuscript_id == "EM-FAKE-0001"
    assert submission.external_status == "submitted"
    assert submission.submitted_at is not None
    assert len(adapter.submit_calls) == 1
    with Session(bind=db_engine) as session:
        receipt = session.scalar(
            select(SubmissionEvidence).where(
                SubmissionEvidence.submission_task_id == task.id,
                SubmissionEvidence.kind == "submission_receipt",
            )
        )
    assert receipt is not None
    assert task.external_evidence_ref == receipt.id


def test_competing_workers_have_only_one_lease_owner(
    db_engine, pending_submission_task
):
    barrier = Barrier(2)
    workers = [
        make_worker(db_engine, RecordingAdapter(), worker_id=f"worker-{index}")
        for index in range(2)
    ]

    def claim(worker):
        barrier.wait()
        return worker.claim_next()

    with ThreadPoolExecutor(max_workers=2) as pool:
        claimed = list(pool.map(claim, workers))
    assert claimed.count(str(pending_submission_task.id)) == 1
    assert claimed.count(None) == 1
    task = get_task(db_engine, pending_submission_task.id)
    assert task.worker_id in {"worker-0", "worker-1"}
    assert task.retry_count == 1


def test_stale_lease_with_external_marker_becomes_unknown_without_replay(
    db_session, db_engine, pending_submission_task
):
    worker = make_worker(db_engine, RecordingAdapter())
    assert worker.claim_next() == pending_submission_task.id
    task = db_session.get(SubmissionTask, pending_submission_task.id)
    task.last_external_action = "FINAL_SUBMIT_STARTED"
    task.lease_expires_at = utc_now() - timedelta(seconds=1)
    db_session.commit()

    assert worker.claim_next() is None
    recovered = get_task(db_engine, task.id)
    assert recovered.task_status == "FAILED"
    assert recovered.retryable is False
    assert recovered.worker_id is None
    assert get_submission(db_engine, task.submission_id).status == "submission_unknown"


def test_expired_lease_after_marker_cannot_commit_a_late_success(
    db_engine, waiting_submission_task
):
    task_id = waiting_submission_task.id

    class ExpireLeaseAdapter(RecordingAdapter):
        def submit(self, context, expected_summary):
            with Session(bind=db_engine) as session:
                task = session.get(SubmissionTask, task_id)
                task.lease_expires_at = utc_now() - timedelta(seconds=1)
                session.commit()
            return super().submit(context, expected_summary)

    make_worker(db_engine, ExpireLeaseAdapter()).run_one()
    task = get_task(db_engine, task_id)
    assert task.task_status == "FAILED"
    assert task.retryable is False
    assert get_submission(db_engine, task.submission_id).status == "submission_unknown"


def test_cancel_before_confirmation_stops_worker(
    client,
    operator_context,
    db_engine,
    pending_submission_task,
):
    response = client.post(
        f"/api/v1/submissions/{pending_submission_task.submission_id}/cancel"
    )
    assert response.status_code == 200, response.text
    assert response.json()["task_status"] == "CANCELLED"
    adapter = RecordingAdapter()
    assert make_worker(db_engine, adapter).run_one() is False
    assert adapter.prepare_calls == []
    assert get_submission(db_engine, pending_submission_task.submission_id).status == (
        "cancelled"
    )


def test_consumed_confirmation_bans_normal_cancellation(
    client, operator_context, db_engine, waiting_submission_task
):
    response = client.post(
        f"/api/v1/submissions/{waiting_submission_task.submission_id}/cancel"
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "CONFIRMATION_CONSUMED"
    assert get_task(db_engine, waiting_submission_task.id).task_status == "PENDING"


def test_retry_requires_retryable_failure_without_external_marker(
    client,
    operator_context,
    db_session,
    db_engine,
    pending_submission_task,
):
    task = db_session.get(SubmissionTask, pending_submission_task.id)
    task.task_status = "FAILED"
    task.retryable = True
    db_session.commit()

    response = client.post(f"/api/v1/submissions/{task.submission_id}/retry")
    assert response.status_code == 200, response.text
    assert response.json()["task_status"] == "PENDING"
    assert response.json()["retryable"] is False
    assert get_task(db_engine, task.id).payload_hash == task.payload_hash

    task = db_session.get(SubmissionTask, task.id)
    task.task_status = "FAILED"
    task.retryable = True
    task.last_external_action = "FINAL_SUBMIT_STARTED"
    db_session.commit()
    denied = client.post(f"/api/v1/submissions/{task.submission_id}/retry")
    assert denied.status_code == 409, denied.text
    assert denied.json()["code"] == "PLATFORM_RECONCILIATION_REQUIRED"


def test_resume_only_accepts_manual_action_without_external_marker(
    client,
    operator_context,
    db_session,
    pending_submission_task,
):
    task = db_session.get(SubmissionTask, pending_submission_task.id)
    task.task_status = "NEEDS_MANUAL_ACTION"
    db_session.commit()
    response = client.post(f"/api/v1/submissions/{task.submission_id}/resume")
    assert response.status_code == 200, response.text
    assert response.json()["task_status"] == "PENDING"

    task = db_session.get(SubmissionTask, task.id)
    task.task_status = "NEEDS_MANUAL_ACTION"
    task.last_external_action = "FINAL_SUBMIT_STARTED"
    db_session.commit()
    denied = client.post(f"/api/v1/submissions/{task.submission_id}/resume")
    assert denied.status_code == 409, denied.text
    assert denied.json()["code"] == "PLATFORM_RECONCILIATION_REQUIRED"


def test_file_hash_change_before_execution_fails_closed_without_adapter_call(
    db_engine,
    pending_submission_task,
    manuscript_file,
    test_storage_root,
):
    (test_storage_root / manuscript_file.storage_path).write_bytes(
        b"%PDF-1.4\nchanged after preparation\n%%EOF\n"
    )
    adapter = RecordingAdapter()
    make_worker(db_engine, adapter).run_one()

    task = get_task(db_engine, pending_submission_task.id)
    assert task.task_status == "FAILED"
    assert task.retryable is False
    assert task.error_code == "FILE_INTEGRITY_ERROR"
    assert task.last_external_action is None
    assert adapter.prepare_calls == []
    assert get_submission(db_engine, task.submission_id).status == "preparing"


def test_stale_claim_owner_cannot_run_adapter(
    db_session, db_engine, pending_submission_task
):
    adapter = RecordingAdapter()
    worker = make_worker(db_engine, adapter)
    assert worker.claim_next() == pending_submission_task.id
    task = db_session.get(SubmissionTask, pending_submission_task.id)
    task.worker_id = "another-owner"
    db_session.commit()

    worker.execute_claimed(task.id)
    assert adapter.prepare_calls == []
    assert get_task(db_engine, task.id).worker_id == "another-owner"


def test_lease_transfer_during_execution_construction_prevents_prepare(
    db_engine, pending_submission_task, test_storage_root
):
    task_id = pending_submission_task.id

    class LeaseStealingCredentialStore:
        def get(self, reference):
            with Session(bind=db_engine) as session:
                task = session.get(SubmissionTask, task_id)
                assert task.worker_id == "worker-test"
                task.worker_id = "another-owner"
                session.commit()
            return "test-only-submission-secret"

    adapter = RecordingAdapter()
    worker = make_worker(
        db_engine,
        adapter,
        credential_store=LeaseStealingCredentialStore(),
    )
    worker.run_one()

    assert adapter.prepare_calls == []
    assert adapter.submit_calls == []
    assert get_task(db_engine, task_id).worker_id == "another-owner"
    assert list((test_storage_root / "temp").glob("submission-*")) == []


def test_two_tasks_for_one_account_cannot_overlap_active_execution(
    db_session,
    db_engine,
    operator,
    pending_submission_task,
    prepared_submission,
    submission_records,
    journal_account,
    version_file_factory,
):
    first = pending_submission_task
    second_manuscript = Manuscript(
        internal_number=f"M-{uuid4()}",
        owner_author_id=submission_records.author.id,
        title="Second account serialization study",
        abstract="Abstract",
        keywords=[],
        article_type="research",
        language="en",
    )
    db_session.add(second_manuscript)
    db_session.flush()
    db_session.add(
        ManuscriptAuthor(
            manuscript_id=second_manuscript.id,
            author_id=submission_records.author.id,
            position=1,
            is_corresponding=True,
        )
    )
    db_session.commit()
    second_submission = SubmissionService(
        db_session, operator, "account-serialization-submission"
    ).create_for_manuscript(
        second_manuscript.id,
        SubmissionCreate(
            author_id=submission_records.author.id,
            journal_id=submission_records.journal.id,
            portal_id=submission_records.portal.id,
        ),
    )
    second_version, second_file = version_file_factory(
        manuscript_id=second_manuscript.id,
        content=b"%PDF-1.4\nsecond account task\n%%EOF\n",
    )
    payload = SubmissionPrepare(
        manuscript_version_id=second_version.id,
        journal_account_id=journal_account.id,
        idempotency_key="worker-prepare-key-0002",
        declarations={"original_work": True},
        files=[
            SubmissionFileInput(
                manuscript_file_id=second_file.id,
                purpose="main_document",
            )
        ],
    )
    preparation = SubmissionPreparationService(
        db_session, operator, "account-serialization-preparation"
    )
    with pytest.raises(AppError) as blocked:
        preparation.prepare(second_submission.id, payload)
    assert blocked.value.status_code == 409
    assert blocked.value.code == "JOURNAL_ACCOUNT_ACTIVE"

    first = db_session.get(SubmissionTask, first.id)
    first.task_status = "FAILED"
    first.retryable = True
    db_session.commit()
    second = preparation.prepare(second_submission.id, payload)
    assert second.journal_account_id == first.journal_account_id

    with pytest.raises(AppError) as overlap:
        SubmissionService(
            db_session, operator, "account-serialization-retry"
        ).retry(str(prepared_submission.id))
    assert overlap.value.status_code == 409
    assert overlap.value.code == "SUBMISSION_TASK_ACTIVE"

    adapter = RecordingAdapter()
    assert make_worker(db_engine, adapter).run_one() is True
    assert get_task(db_engine, first.id).task_status == "FAILED"
    assert get_task(db_engine, second.id).task_status == (
        "NEEDS_SUBMISSION_CONFIRMATION"
    )
    assert len(adapter.prepare_calls) == 1
    assert adapter.prepare_calls[0].files[0].sha256 == second_file.sha256
