from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.core.errors import AppError
from app.models import (
    Submission,
    SubmissionEvidence,
    SubmissionStatusHistory,
    SubmissionTask,
    utc_now,
)
from app.schemas.submissions import SubmissionCreate, SubmissionReconcile
from app.services.audit import AuditService
from app.services.storage import StorageService
from app.services.submission_evidence import SubmissionEvidenceService
from app.services.submission_reconciliation import SubmissionReconciliationService
from app.services.submissions import SubmissionService


@pytest.fixture
def unknown_submission_task(
    db_session,
    prepared_submission,
    manuscript_version,
    journal_account,
    submission_records,
):
    submission = db_session.get(Submission, prepared_submission.id)
    assert submission is not None
    submission.status = "submission_unknown"
    now = utc_now()
    task = SubmissionTask(
        submission_id=submission.id,
        manuscript_version_id=manuscript_version.id,
        journal_account_id=journal_account.id,
        portal_id=submission_records.portal.id,
        task_type="SUBMISSION",
        task_status="FAILED",
        current_step="SUBMISSION_UNKNOWN",
        adapter_code="EDITORIAL_MANAGER",
        adapter_version="1.0.0",
        metadata_snapshot={"title": "Frozen manuscript"},
        authors_snapshot=[],
        declarations={"original_work": True},
        checkpoint={"draft_id": "frozen-draft"},
        confirmation_summary={"title": "Frozen manuscript"},
        payload_hash="a" * 64,
        request_hash="b" * 64,
        idempotency_key="reconciliation-unknown-0001",
        retryable=False,
        available_at=now,
        last_activity_at=now,
        completed_at=now,
        last_external_action="FINAL_SUBMIT_STARTED",
        error_code="INJECTED_TIMEOUT",
        error_message="Final submission result is unknown",
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)
    assert task.active_scope == "BLOCKED"
    return task


def save_evidence(db_session, submission_id, test_storage_root):
    submission = db_session.get(Submission, str(submission_id))
    assert submission is not None
    record = SubmissionEvidenceService(
        db_session, storage=StorageService(test_storage_root)
    ).save(
        submission=submission,
        task=None,
        kind="manual_receipt",
        content_type="text/plain",
        content=b"journal receipt",
    )
    db_session.commit()
    return record


def reconciliation_history(db_session, submission_id):
    return db_session.scalars(
        select(SubmissionStatusHistory).where(
            SubmissionStatusHistory.submission_id == str(submission_id),
            SubmissionStatusHistory.source == "reconciliation",
        )
    ).all()


def test_submitted_reconciliation_requires_external_id_and_preserves_unknown_state_on_error(
    db_session, unknown_submission_task, operator
):
    service = SubmissionReconciliationService(db_session, operator, "reconcile-missing-id")
    with pytest.raises(AppError) as caught:
        service.reconcile(
            unknown_submission_task.submission_id,
            SubmissionReconcile(outcome="submitted", note="Checked journal dashboard"),
        )
    assert caught.value.status_code == 422
    assert caught.value.code == "EXTERNAL_MANUSCRIPT_ID_REQUIRED"
    submission = db_session.get(Submission, unknown_submission_task.submission_id)
    assert submission.status == "submission_unknown"
    assert unknown_submission_task.reconciled_at is None
    assert reconciliation_history(db_session, submission.id) == []


def test_submitted_reconciliation_records_result_evidence_history_and_releases_scope(
    db_session, unknown_submission_task, operator, test_storage_root
):
    evidence = save_evidence(
        db_session, unknown_submission_task.submission_id, test_storage_root
    )
    service = SubmissionReconciliationService(db_session, operator, "reconcile-submitted")
    response = service.reconcile(
        unknown_submission_task.submission_id,
        SubmissionReconcile(
            outcome="submitted",
            external_manuscript_id="EM-2026-42",
            note="Verified the receipt on the journal dashboard",
            evidence_ids=[evidence.id],
        ),
    )

    assert response.status == "submitted"
    assert response.external_manuscript_id == "EM-2026-42"
    assert response.submitted_at is not None
    db_session.refresh(unknown_submission_task)
    db_session.refresh(evidence)
    assert unknown_submission_task.task_status == "SUCCEEDED"
    assert unknown_submission_task.current_step == "RECONCILED_SUBMITTED"
    assert unknown_submission_task.reconciled_at is not None
    assert unknown_submission_task.retryable is False
    assert unknown_submission_task.active_scope is None
    assert unknown_submission_task.last_external_action == "FINAL_SUBMIT_STARTED"
    assert evidence.submission_task_id == unknown_submission_task.id
    history = reconciliation_history(db_session, unknown_submission_task.submission_id)
    assert len(history) == 1
    assert history[0].from_status == "submission_unknown"
    assert history[0].to_status == "submitted"
    assert history[0].task_id == unknown_submission_task.id
    assert history[0].actor_user_id == operator.id
    assert history[0].note == "Verified the receipt on the journal dashboard"


def test_not_submitted_reconciliation_returns_preparing_and_releases_without_retry(
    db_session, unknown_submission_task, operator
):
    response = SubmissionReconciliationService(
        db_session, operator, "reconcile-not-submitted"
    ).reconcile(
        unknown_submission_task.submission_id,
        SubmissionReconcile(
            outcome="not_submitted",
            note="The journal dashboard contains no submitted manuscript",
        ),
    )

    assert response.status == "preparing"
    db_session.refresh(unknown_submission_task)
    assert unknown_submission_task.task_status == "FAILED"
    assert unknown_submission_task.current_step == "RECONCILED_NOT_SUBMITTED"
    assert unknown_submission_task.reconciled_at is not None
    assert unknown_submission_task.retryable is False
    assert unknown_submission_task.active_scope is None
    assert unknown_submission_task.last_external_action == "FINAL_SUBMIT_STARTED"
    history = reconciliation_history(db_session, unknown_submission_task.submission_id)
    assert len(history) == 1
    assert history[0].to_status == "preparing"


def test_reconciliation_is_only_for_unknown_and_cannot_be_repeated(
    db_session, unknown_submission_task, operator
):
    service = SubmissionReconciliationService(db_session, operator, "reconcile-once")
    service.reconcile(
        unknown_submission_task.submission_id,
        SubmissionReconcile(
            outcome="not_submitted", note="Confirmed absent from journal dashboard"
        ),
    )
    with pytest.raises(AppError) as caught:
        service.reconcile(
            unknown_submission_task.submission_id,
            SubmissionReconcile(
                outcome="not_submitted", note="Duplicate reconciliation"
            ),
        )
    assert caught.value.code == "INVALID_SUBMISSION_STATE"
    assert len(reconciliation_history(db_session, unknown_submission_task.submission_id)) == 1


def test_ordinary_retry_cannot_replace_reconciliation(
    db_session, unknown_submission_task, operator
):
    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, operator, "retry-before-reconcile").retry(
            unknown_submission_task.submission_id
        )
    assert caught.value.code == "PLATFORM_RECONCILIATION_REQUIRED"
    submission = db_session.get(Submission, unknown_submission_task.submission_id)
    assert submission.status == "submission_unknown"
    db_session.refresh(unknown_submission_task)
    assert unknown_submission_task.reconciled_at is None
    assert unknown_submission_task.active_scope == "BLOCKED"


def test_reconciliation_rejects_evidence_from_another_submission_without_side_effects(
    db_session,
    unknown_submission_task,
    operator,
    submission_records,
    test_storage_root,
):
    other = SubmissionService(db_session, operator, "other-submission").create_for_manuscript(
        submission_records.manuscript.id,
        SubmissionCreate(
            author_id=submission_records.author.id,
            journal_id=submission_records.second_journal.id,
            portal_id=submission_records.second_portal.id,
        ),
    )
    other_evidence = save_evidence(db_session, other.id, test_storage_root)

    with pytest.raises(AppError) as caught:
        SubmissionReconciliationService(
            db_session, operator, "reconcile-wrong-evidence"
        ).reconcile(
            unknown_submission_task.submission_id,
            SubmissionReconcile(
                outcome="not_submitted",
                note="Checked with unrelated evidence",
                evidence_ids=[other_evidence.id],
            ),
        )
    assert caught.value.status_code == 422
    assert caught.value.code == "EVIDENCE_INVALID"
    submission = db_session.get(Submission, unknown_submission_task.submission_id)
    assert submission.status == "submission_unknown"
    db_session.refresh(unknown_submission_task)
    db_session.refresh(other_evidence)
    assert unknown_submission_task.active_scope == "BLOCKED"
    assert unknown_submission_task.reconciled_at is None
    assert other_evidence.submission_task_id is None
    assert reconciliation_history(db_session, submission.id) == []


def test_reconciliation_rolls_back_status_history_and_evidence_link_on_audit_failure(
    db_session,
    unknown_submission_task,
    operator,
    test_storage_root,
    monkeypatch,
):
    evidence = save_evidence(
        db_session, unknown_submission_task.submission_id, test_storage_root
    )

    def fail_audit(*args, **kwargs):
        raise RuntimeError("injected reconciliation audit failure")

    monkeypatch.setattr(AuditService, "record", fail_audit)
    with pytest.raises(RuntimeError, match="injected reconciliation audit failure"):
        SubmissionReconciliationService(
            db_session, operator, "reconcile-audit-failure"
        ).reconcile(
            unknown_submission_task.submission_id,
            SubmissionReconcile(
                outcome="submitted",
                external_manuscript_id="EM-ROLLBACK",
                note="Audit must be atomic",
                evidence_ids=[evidence.id],
            ),
        )

    db_session.expire_all()
    submission = db_session.get(Submission, unknown_submission_task.submission_id)
    task = db_session.get(SubmissionTask, unknown_submission_task.id)
    persisted_evidence = db_session.get(SubmissionEvidence, evidence.id)
    assert submission.status == "submission_unknown"
    assert submission.external_manuscript_id is None
    assert task.task_status == "FAILED"
    assert task.reconciled_at is None
    assert task.active_scope == "BLOCKED"
    assert persisted_evidence.submission_task_id is None
    assert reconciliation_history(db_session, submission.id) == []


def test_reconcile_api_validates_required_fields_and_returns_submission(
    client,
    operator_context,
    db_session,
    unknown_submission_task,
    test_storage_root,
):
    evidence = save_evidence(
        db_session, unknown_submission_task.submission_id, test_storage_root
    )
    path = f"/api/v1/submissions/{unknown_submission_task.submission_id}/reconcile"
    missing_id = client.post(
        path,
        json={"outcome": "submitted", "note": "Checked journal receipt"},
    )
    assert missing_id.status_code == 422
    assert missing_id.json()["code"] == "EXTERNAL_MANUSCRIPT_ID_REQUIRED"
    blank_note = client.post(
        path,
        json={"outcome": "not_submitted", "note": "   "},
    )
    assert blank_note.status_code == 422
    assert blank_note.json()["code"] == "VALIDATION_ERROR"

    reconciled = client.post(
        path,
        json={
            "outcome": "not_submitted",
            "note": "Confirmed no submission exists",
            "evidence_ids": [evidence.id],
        },
    )
    assert reconciled.status_code == 200, reconciled.text
    assert reconciled.json()["id"] == unknown_submission_task.submission_id
    assert reconciled.json()["status"] == "preparing"
    assert client.post(
        path,
        json={"outcome": "not_submitted", "note": "Repeat"},
    ).status_code == 409
    assert db_session.scalar(
        select(func.count())
        .select_from(SubmissionStatusHistory)
        .where(SubmissionStatusHistory.source == "reconciliation")
    ) == 1
