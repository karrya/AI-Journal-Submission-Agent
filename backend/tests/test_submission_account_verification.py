from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import JournalAccount, RegistrationTask, SubmissionTask
from app.services.credentials import EncryptedSessionStore
from app.services.submission_confirmation import SubmissionConfirmationService
from test_editorial_manager_registration import run_registration_worker
from test_editorial_manager_registration import em_registration  # noqa: F401
from test_submission_end_to_end import simulated_submission  # noqa: F401
from em_simulator.app import TEST_PASSWORD, TEST_USERNAME


def use_existing_account(db_session, scenario, *, password=TEST_PASSWORD):
    account = scenario.account
    account.login_name = TEST_USERNAME
    account.normalized_login_name = TEST_USERNAME
    scenario.executor.credentials.delete(account.credential_ref)
    reference = scenario.executor.credentials.put(
        login_name=TEST_USERNAME, secret=password
    )
    account.credential_ref = reference
    db_session.commit()


def test_pending_but_registered_account_is_verified_without_duplicate_registration(
    db_session, em_registration  # noqa: F811
):
    use_existing_account(db_session, em_registration)

    result = em_registration.executor.execute(em_registration.task, db_session)

    assert result.status == "REGISTERED"
    assert result.checkpoint["current_step"] == "EXISTING_ACCOUNT_VERIFIED"
    assert em_registration.account.status == "active"
    assert em_registration.server.app.state.registration_submit_count == 0


def test_invalid_existing_credentials_never_trigger_registration(
    db_session, db_engine, em_registration  # noqa: F811
):
    use_existing_account(db_session, em_registration, password="wrong-test-password")

    run_registration_worker(db_engine, em_registration)

    db_session.expire_all()
    assert em_registration.task.task_status == "NEEDS_MANUAL_ACTION"
    assert em_registration.task.current_step == "ACCOUNT_LOGIN_FAILED"
    assert em_registration.account.status == "pending_verification"
    assert em_registration.server.app.state.registration_submit_count == 0


def test_submission_restores_valid_encrypted_session_without_password(
    db_session, db_engine, operator, simulated_submission, test_storage_root  # noqa: F811
):
    scenario = simulated_submission
    task = db_session.get(SubmissionTask, scenario.task_id)
    account = db_session.get(JournalAccount, task.journal_account_id)
    token = "valid-encrypted-session"
    scenario.em_server.app.state.sessions[token] = TEST_USERNAME
    store = EncryptedSessionStore(
        scenario.worker.credentials, storage_root=test_storage_root
    )
    account.session_ref = store.save(
        account.id,
        {
            "cookies": [
                {
                    "name": "em-test-session",
                    "value": token,
                    "domain": scenario.em_server.host,
                    "path": "/",
                    "expires": -1,
                    "httpOnly": True,
                    "secure": False,
                    "sameSite": "Strict",
                }
            ],
            "origins": [],
        },
    )
    scenario.worker.credentials.delete(account.credential_ref)
    db_session.commit()

    assert scenario.worker.run_one() is True
    db_session.expire_all()
    assert task.task_status == "NEEDS_SUBMISSION_CONFIRMATION", (
        task.error_code,
        task.error_message,
    )
    service = SubmissionConfirmationService(db_session)
    challenge = service.create_challenge(task=task, user=operator)
    service.consume(
        task=task,
        confirmation_id=challenge.id,
        token=challenge.token,
        summary_hash=challenge.summary_hash,
        user=operator,
    )
    assert scenario.worker.run_one() is True

    assert scenario.em_server.app.state.adapter_submit_count == 1


def test_active_account_login_failure_requires_manual_action_without_submission(
    db_session, simulated_submission  # noqa: F811
):
    scenario = simulated_submission
    task = db_session.get(SubmissionTask, scenario.task_id)
    account = db_session.get(JournalAccount, task.journal_account_id)
    scenario.worker.credentials.delete(account.credential_ref)
    account.credential_ref = scenario.worker.credentials.put(
        login_name=account.login_name, secret="wrong-test-password"
    )
    db_session.commit()

    scenario.worker.run_one()

    db_session.expire_all()
    task = db_session.get(SubmissionTask, scenario.task_id)
    assert task.task_status == "NEEDS_MANUAL_ACTION"
    assert task.current_step == "ACCOUNT_LOGIN_FAILED"
    assert scenario.em_server.app.state.adapter_submit_count == 0
    assert db_session.scalar(select(RegistrationTask.id).limit(1)) is None


def test_platform_not_found_links_registration_without_submission(
    db_session, simulated_submission, operator, submission_records, grant_factory  # noqa: F811
):
    grant_factory(
        user=operator,
        author=submission_records.author,
        permissions=["account:register", "credential:use"],
        valid_from=datetime.now(UTC) - timedelta(minutes=5),
        valid_to=datetime.now(UTC) + timedelta(hours=1),
    )
    scenario = simulated_submission
    task = db_session.get(SubmissionTask, scenario.task_id)
    account = db_session.get(JournalAccount, task.journal_account_id)
    account.login_name = "unknown-author@example.test"
    account.normalized_login_name = account.login_name
    scenario.worker.credentials.delete(account.credential_ref)
    account.credential_ref = scenario.worker.credentials.put(
        login_name=account.login_name, secret=TEST_PASSWORD
    )
    db_session.commit()

    scenario.worker.run_one()

    db_session.expire_all()
    task = db_session.get(SubmissionTask, scenario.task_id)
    assert task.task_status == "NEEDS_MANUAL_ACTION"
    assert task.current_step == "WAITING_FOR_ACCOUNT_REGISTRATION"
    assert task.registration_task_id is not None
    registration = db_session.get(RegistrationTask, task.registration_task_id)
    assert registration.journal_account_id == account.id
    assert registration.submission_id == task.submission_id
    assert account.status == "pending_verification"
    assert scenario.em_server.app.state.adapter_submit_count == 0
