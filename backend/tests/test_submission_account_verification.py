from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

import pytest

from app.workers.registration_worker import RegistrationExecutionError
from app.models import JournalAccount, RegistrationTask, Submission, SubmissionTask, utc_now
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


def grant_registration(operator, submission_records, grant_factory):
    return grant_factory(
        user=operator,
        author=submission_records.author,
        permissions=["account:register", "credential:use"],
        valid_from=datetime.now(UTC) - timedelta(minutes=5),
        valid_to=datetime.now(UTC) + timedelta(hours=1),
    )


def make_account_not_found(db_session, scenario):
    task = db_session.get(SubmissionTask, scenario.task_id)
    account = db_session.get(JournalAccount, task.journal_account_id)
    account.login_name = "unknown-author@example.test"
    account.normalized_login_name = account.login_name
    scenario.worker.credentials.delete(account.credential_ref)
    account.credential_ref = scenario.worker.credentials.put(
        login_name=account.login_name, secret=TEST_PASSWORD
    )
    db_session.commit()
    return task, account


def test_registration_link_permission_failure_enters_manual_state(
    db_session, simulated_submission  # noqa: F811
):
    scenario = simulated_submission
    task, account = make_account_not_found(db_session, scenario)

    scenario.worker.run_one()

    db_session.expire_all()
    task = db_session.get(SubmissionTask, scenario.task_id)
    assert task.task_status == "NEEDS_MANUAL_ACTION"
    assert task.current_step == "ACCOUNT_LOGIN_FAILED"
    assert task.registration_task_id is None
    assert account.status == "pending_verification"
    assert scenario.em_server.app.state.adapter_submit_count == 0


def test_cancellation_during_account_not_found_creates_no_registration(
    db_session, simulated_submission, operator, submission_records, grant_factory, monkeypatch  # noqa: F811
):
    grant_registration(operator, submission_records, grant_factory)
    scenario = simulated_submission
    make_account_not_found(db_session, scenario)
    original = scenario.worker._save_failure

    def cancel_before_save(task_id, **kwargs):
        with Session(bind=db_session.bind, expire_on_commit=False) as session:
            task = session.get(SubmissionTask, task_id)
            task.cancel_requested = True
            session.commit()
        return original(task_id, **kwargs)

    monkeypatch.setattr(scenario.worker, "_save_failure", cancel_before_save)
    scenario.worker.run_one()

    db_session.expire_all()
    task = db_session.get(SubmissionTask, scenario.task_id)
    assert task.task_status == "CANCELLED"
    assert task.registration_task_id is None
    assert db_session.scalar(select(RegistrationTask.id).limit(1)) is None


def test_expired_lease_cannot_create_registration_after_authentication(
    db_session, simulated_submission, operator, submission_records, grant_factory, monkeypatch  # noqa: F811
):
    grant_registration(operator, submission_records, grant_factory)
    scenario = simulated_submission
    task, account = make_account_not_found(db_session, scenario)
    original = scenario.worker._save_failure

    def expire_before_save(task_id, **kwargs):
        with Session(bind=db_session.bind, expire_on_commit=False) as session:
            claimed = session.get(SubmissionTask, task_id)
            claimed.lease_expires_at = utc_now() - timedelta(seconds=1)
            session.commit()
        return original(task_id, **kwargs)

    monkeypatch.setattr(scenario.worker, "_save_failure", expire_before_save)
    scenario.worker.run_one()

    db_session.expire_all()
    assert task.registration_task_id is None
    assert account.status == "active"
    assert db_session.scalar(select(RegistrationTask.id).limit(1)) is None


def test_unknown_login_error_is_not_invalid_credentials_or_registration(
    db_session, simulated_submission  # noqa: F811
):
    scenario = simulated_submission
    task = db_session.get(SubmissionTask, scenario.task_id)
    account = db_session.get(JournalAccount, task.journal_account_id)
    scenario.worker.credentials.delete(account.credential_ref)
    account.credential_ref = scenario.worker.credentials.put(
        login_name=account.login_name, secret="wrong-test-password"
    )
    scenario.em_server.app.state.login_error_override = "RATE_LIMITED"
    db_session.commit()

    scenario.worker.run_one()

    db_session.expire_all()
    task = db_session.get(SubmissionTask, scenario.task_id)
    assert task.task_status == "FAILED"
    assert task.error_code == "ADAPTER_CONTRACT_ERROR"
    assert task.registration_task_id is None
    assert scenario.em_server.app.state.adapter_submit_count == 0


@pytest.mark.parametrize("failure", ["wrong_url", "wrong_account"])
def test_existing_account_requires_exact_authenticated_page_contract(
    db_session, em_registration, failure  # noqa: F811
):
    use_existing_account(db_session, em_registration)
    if failure == "wrong_url":
        em_registration.server.app.state.login_redirect_override = "/login"
    else:
        em_registration.server.app.state.login_account_override = "other@example.test"

    with pytest.raises(RegistrationExecutionError) as caught:
        em_registration.executor.execute(em_registration.task, db_session)

    assert caught.value.code == "REGISTRATION_CONTRACT_ERROR"
    assert em_registration.account.status == "pending_verification"
    assert em_registration.server.app.state.registration_submit_count == 0


def test_completed_registration_requires_manual_recheck_before_reregistration(
    db_session, simulated_submission, operator, submission_records, grant_factory  # noqa: F811
):
    grant = grant_registration(operator, submission_records, grant_factory)
    scenario = simulated_submission
    task, account = make_account_not_found(db_session, scenario)
    submission = db_session.get(Submission, task.submission_id)
    completed = RegistrationTask(
        author_id=submission.author_id,
        publisher_id=submission_records.publisher.id,
        journal_id=submission.journal_id,
        portal_id=submission.portal_id,
        journal_account_id=account.id,
        submission_id=submission.id,
        authorization_id=grant.id,
        platform_code="EDITORIAL_MANAGER",
        adapter_code="EDITORIAL_MANAGER",
        adapter_version="1.0.0",
        task_status="REGISTERED",
        idempotency_key=f"completed-registration-{uuid4()}",
        created_by=operator.id,
    )
    db_session.add(completed)
    db_session.flush()
    task.registration_task_id = completed.id
    db_session.commit()

    scenario.worker.run_one()

    db_session.expire_all()
    assert task.task_status == "NEEDS_MANUAL_ACTION"
    assert task.current_step == "ACCOUNT_REGISTRATION_RECHECK_REQUIRED"
    assert task.registration_task_id == completed.id
    assert completed.task_status == "REGISTERED"
    assert db_session.scalar(
        select(RegistrationTask.id).where(RegistrationTask.id != completed.id)
    ) is None
    assert scenario.em_server.app.state.adapter_submit_count == 0


def test_corrupt_encrypted_session_falls_back_to_valid_password(
    db_session, simulated_submission, test_storage_root  # noqa: F811
):
    scenario = simulated_submission
    task = db_session.get(SubmissionTask, scenario.task_id)
    account = db_session.get(JournalAccount, task.journal_account_id)
    store = EncryptedSessionStore(
        scenario.worker.credentials, storage_root=test_storage_root
    )
    account.session_ref = store.save(account.id, {"cookies": [], "origins": []})
    db_session.commit()
    (test_storage_root / "accounts" / account.id / "session.enc").write_bytes(
        b"corrupt-ciphertext"
    )

    assert scenario.worker.run_one() is True

    db_session.expire_all()
    assert task.task_status == "NEEDS_SUBMISSION_CONFIRMATION"
    assert task.registration_task_id is None
    assert scenario.em_server.app.state.adapter_submit_count == 0
