from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.automation.browser import AutomationBrowser
from app.automation.registry import AdapterRegistry
from app.models import (
    Submission,
    SubmissionEvidence,
    SubmissionTask,
)
from app.schemas.submissions import SubmissionFileInput, SubmissionPrepare
from app.services.credentials import DEFAULT_KEYCHAIN_SERVICE
from app.services.submission_confirmation import SubmissionConfirmationService
from app.services.submission_evidence import SubmissionEvidenceService
from app.services.submission_preparation import SubmissionPreparationService
from app.workers.submission_worker import SubmissionWorker
from test_editorial_manager_adapter import adapter_config, install_adapter_pages


@pytest.fixture
def simulated_submission(
    db_session,
    db_engine,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    submission_records,
    fake_keyring,
    grant_factory,
    em_server,
):
    install_adapter_pages(em_server)
    fake_keyring.set_password(
        DEFAULT_KEYCHAIN_SERVICE,
        journal_account.credential_ref,
        "test-password",
    )
    task = SubmissionPreparationService(
        db_session, operator, "em-end-to-end-preparation"
    ).prepare(
        prepared_submission.id,
        SubmissionPrepare(
            manuscript_version_id=manuscript_version.id,
            journal_account_id=journal_account.id,
            idempotency_key="em-end-to-end-prepare-0001",
            declarations={"original_work": True},
            files=[
                SubmissionFileInput(
                    manuscript_file_id=manuscript_file.id,
                    purpose="main_document",
                )
            ],
        ),
    )
    portal = submission_records.portal
    portal.final_url = em_server.url
    portal.normalized_host = em_server.host
    portal.adapter_allowed_domains = [em_server.host]
    portal.adapter_capability_config = adapter_config()
    db_session.commit()
    grant_factory(
        user=operator,
        author=submission_records.author,
        permission="submission:confirm",
        valid_from=datetime.now(UTC) - timedelta(minutes=5),
        valid_to=datetime.now(UTC) + timedelta(hours=1),
    )
    browsers = []

    def browser_factory(policy):
        browser = AutomationBrowser(policy, headless=True, timeout_ms=1_000)
        browsers.append(browser)
        return browser

    worker = SubmissionWorker(
        db_engine,
        worker_id="worker-em-end-to-end",
        adapter_registry=AdapterRegistry(
            browser_factory=browser_factory, allow_loopback=True
        ),
        retry_base_seconds=0,
        retry_jitter_ratio=0,
    )
    return SimpleNamespace(
        task_id=task.id,
        submission_id=task.submission_id,
        worker=worker,
        em_server=em_server,
        browsers=browsers,
    )


def _task(engine, task_id):
    with Session(bind=engine, expire_on_commit=False) as session:
        task = session.get(SubmissionTask, task_id)
        assert task is not None
        return task


def _submission(engine, submission_id):
    with Session(bind=engine, expire_on_commit=False) as session:
        submission = session.get(Submission, submission_id)
        assert submission is not None
        return submission


def test_worker_prepare_confirm_and_receipt_complete_exactly_once(
    db_session, db_engine, operator, simulated_submission, test_storage_root
):
    scenario = simulated_submission
    assert scenario.worker.run_one() is True

    prepared = _task(db_engine, scenario.task_id)
    assert prepared.task_status == "NEEDS_SUBMISSION_CONFIRMATION"
    assert prepared.confirmation_summary["title"] == "Frozen study v1"
    assert prepared.confirmation_summary["files"][0]["sha256"]
    assert prepared.checkpoint == {"draft_id": "EM-0001"}
    assert prepared.last_external_action is None
    assert _submission(db_engine, scenario.submission_id).status == (
        "awaiting_confirmation"
    )
    assert scenario.em_server.app.state.adapter_submit_count == 0
    assert scenario.worker.run_one() is False

    service = SubmissionConfirmationService(db_session)
    task = db_session.get(SubmissionTask, scenario.task_id)
    challenge = service.create_challenge(task=task, user=operator)
    service.consume(
        task=task,
        confirmation_id=challenge.id,
        token=challenge.token,
        summary_hash=challenge.summary_hash,
        user=operator,
    )

    assert scenario.worker.run_one() is True
    assert scenario.worker.run_one() is False
    completed = _task(db_engine, scenario.task_id)
    submission = _submission(db_engine, scenario.submission_id)
    assert completed.task_status == "SUCCEEDED"
    assert completed.last_external_action == "FINAL_SUBMIT_STARTED"
    assert submission.status == "submitted"
    assert submission.external_manuscript_id == "EM-0001"
    assert submission.external_status == "SUBMITTED"
    assert submission.submitted_at is not None
    assert scenario.em_server.app.state.adapter_submit_count == 1

    with Session(bind=db_engine) as session:
        evidence = session.scalars(
            select(SubmissionEvidence)
            .where(SubmissionEvidence.submission_task_id == scenario.task_id)
            .order_by(SubmissionEvidence.created_at)
        ).all()
        assert {item.kind for item in evidence} == {
            "before_final_submit",
            "submission_receipt",
        }
        for item in evidence:
            assert item.content_type == "image/png"
            _record, content = SubmissionEvidenceService(session).open(
                scenario.submission_id, item.id
            )
            assert content.startswith(b"\x89PNG\r\n\x1a\n")
    assert list((test_storage_root / "temp").glob("submission-*")) == []


def test_changed_platform_summary_after_confirmation_never_clicks_or_replays(
    db_session, db_engine, operator, simulated_submission, test_storage_root
):
    scenario = simulated_submission
    scenario.worker.run_one()
    service = SubmissionConfirmationService(db_session)
    task = db_session.get(SubmissionTask, scenario.task_id)
    challenge = service.create_challenge(task=task, user=operator)
    service.consume(
        task=task,
        confirmation_id=challenge.id,
        token=challenge.token,
        summary_hash=challenge.summary_hash,
        user=operator,
    )
    scenario.em_server.app.state.adapter_review_title_override = "changed"

    scenario.worker.run_one()

    failed = _task(db_engine, scenario.task_id)
    assert failed.task_status == "FAILED"
    assert failed.retryable is False
    assert failed.last_external_action == "FINAL_SUBMIT_STARTED"
    assert _submission(db_engine, scenario.submission_id).status == "submission_unknown"
    assert scenario.em_server.app.state.adapter_submit_count == 0
    assert scenario.worker.run_one() is False
    assert list((test_storage_root / "temp").glob("submission-*")) == []


def test_upload_mismatch_cleans_private_files_without_final_action(
    db_engine, simulated_submission, test_storage_root
):
    scenario = simulated_submission
    scenario.em_server.app.state.adapter_upload_mismatch = "size"

    scenario.worker.run_one()

    failed = _task(db_engine, scenario.task_id)
    assert failed.task_status == "FAILED"
    assert failed.error_code == "ADAPTER_CONTRACT_ERROR"
    assert failed.last_external_action is None
    assert scenario.em_server.app.state.adapter_submit_count == 0
    assert list((test_storage_root / "temp").glob("submission-*")) == []
