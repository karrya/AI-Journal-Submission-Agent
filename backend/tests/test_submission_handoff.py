from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import inspect

from app.automation.browser import AutomationBrowser
from app.automation.editorial_manager_registration import (
    EditorialManagerRegistrationExecutor,
)
from app.models import JournalAccount, RegistrationTask, SubmissionTask
from app.services.submission_preparation import SubmissionPreparationService
from app.workers.registration_worker import RegistrationWorker
from app.workers.submission_worker import SubmissionWorker
from test_editorial_manager_registration import (
    FakeHandoff,
    confirm_registration,
    install_registration_pages,
    registration_config,
)
from test_submission_preparation import prepare_input


def test_registration_handoff_schema_links_one_account_and_one_submission(db_engine):
    registration_columns = {
        column["name"]: column for column in inspect(db_engine).get_columns("registration_tasks")
    }
    assert {"submission_id", "journal_account_id"} <= set(registration_columns)
    assert registration_columns["submission_id"]["nullable"] is True
    assert registration_columns["journal_account_id"]["nullable"] is True
    foreign_keys = inspect(db_engine).get_foreign_keys("registration_tasks")
    assert any(
        key["constrained_columns"] == ["submission_id"]
        and key["referred_table"] == "submissions"
        and key["options"].get("ondelete") == "RESTRICT"
        for key in foreign_keys
    )
    assert any(
        key["constrained_columns"] == ["journal_account_id"]
        and key["referred_table"] == "journal_accounts"
        and key["options"].get("ondelete") == "RESTRICT"
        for key in foreign_keys
    )
    unique_columns = {
        tuple(key["column_names"])
        for key in inspect(db_engine).get_unique_constraints("submission_tasks")
    }
    assert ("registration_task_id",) in unique_columns
    model_unique_columns = {
        tuple(column.name for column in constraint.columns)
        for constraint in SubmissionTask.__table__.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    }
    assert ("registration_task_id",) in model_unique_columns


@pytest.mark.parametrize("already_registered", [False, True])
def test_pending_account_registration_resumes_only_the_original_submission(
    db_session,
    db_engine,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    submission_records,
    grant_factory,
    fake_keyring,
    em_server,
    test_storage_root,
    already_registered,
):
    install_registration_pages(em_server)
    journal_account.status = "pending_verification"
    journal_account.login_name = (
        "author@example.test" if already_registered else "new-author@example.test"
    )
    journal_account.normalized_login_name = journal_account.login_name
    grant_factory(
        user=operator,
        author=submission_records.author,
        permissions=["account:register", "credential:use"],
        valid_from=datetime.now(UTC) - timedelta(minutes=5),
        valid_to=datetime.now(UTC) + timedelta(hours=1),
    )
    from app.services.credentials import DEFAULT_KEYCHAIN_SERVICE

    fake_keyring.set_password(
        DEFAULT_KEYCHAIN_SERVICE,
        journal_account.credential_ref,
        "test-password",
    )
    submission_records.portal.adapter_capability_config = registration_config()
    db_session.commit()

    task = SubmissionPreparationService(
        db_session, operator, "test-prepare-registration"
    ).prepare(
        prepared_submission.id,
        prepare_input(
            prepared_submission,
            manuscript_version,
            manuscript_file,
            journal_account,
            key="prepare-with-registration-0001",
        ),
    )

    assert task.task_status == "NEEDS_MANUAL_ACTION"
    assert task.current_step == "WAITING_FOR_ACCOUNT_REGISTRATION"
    assert task.registration_task_id is not None
    registration = db_session.get(RegistrationTask, task.registration_task_id)
    assert registration.submission_id == str(prepared_submission.id)
    assert registration.journal_account_id == journal_account.id
    assert SubmissionWorker(db_engine, worker_id="must-not-claim").claim_next() is None

    portal = submission_records.portal
    portal.final_url = em_server.url
    portal.normalized_host = em_server.host
    portal.adapter_allowed_domains = [em_server.host]
    db_session.commit()

    def browser_factory(policy):
        return AutomationBrowser(policy, headless=True, timeout_ms=1_000)

    executor = EditorialManagerRegistrationExecutor(
        browser_factory,
        allow_loopback=True,
        handoff=FakeHandoff(),
        storage_root=test_storage_root,
    )
    worker = RegistrationWorker(
        db_engine,
        worker_id=f"registration-handoff-{uuid4()}",
        executor=executor.execute,
        retry_base_seconds=0,
        retry_jitter_ratio=0,
    )
    assert worker.run_once() is True
    db_session.expire_all()
    if not already_registered:
        assert db_session.get(SubmissionTask, task.id).task_status == "NEEDS_MANUAL_ACTION"
        assert em_server.app.state.registration_submit_count == 0
        confirm_registration(db_session, operator, registration.id)
        assert worker.run_once() is True

    db_session.expire_all()
    resumed = db_session.get(SubmissionTask, task.id)
    completed = db_session.get(RegistrationTask, registration.id)
    account = db_session.get(JournalAccount, journal_account.id)
    assert completed.task_status == "REGISTERED"
    assert resumed.task_status == "PENDING"
    assert resumed.current_step == "REGISTRATION_COMPLETED"
    assert resumed.registration_task_id == registration.id
    assert resumed.last_external_action is None
    assert account.status == "active"
    assert em_server.app.state.registration_submit_count == (0 if already_registered else 1)
