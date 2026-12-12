from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time

import pytest

from app.core.errors import AppError
from app.automation.browser import AutomationBrowser
from app.automation.handoff import LocalHandoffCoordinator
from app.core.config import get_settings
from app.models import Author, Submission
from app.schemas.submissions import SubmissionTransition
from app.services.registration import RegistrationService
from app.services.submission_preparation import SubmissionPreparationService
from app.services.submissions import SubmissionService
from sqlalchemy.orm import Session
from test_submission_preparation import prepare_input
from test_editorial_manager_registration import (
    confirm_registration,
    run_registration_worker,
)
from test_editorial_manager_registration import em_registration  # noqa: F401
from test_submission_worker import RecordingAdapter, get_task, make_worker
from test_submission_worker import waiting_submission_task, pending_submission_task  # noqa: F401


def test_active_automation_blocks_generic_transition_and_terminal_worker_execution(
    db_session, operator, waiting_submission_task  # noqa: F811
):
    service = SubmissionService(db_session, operator, "review-cancel-race")
    with pytest.raises(AppError) as caught:
        service.transition(
            waiting_submission_task.submission_id,
            SubmissionTransition(target="cancelled", note="Cancel before worker"),
        )
    assert caught.value.code == "SUBMISSION_TASK_ACTIVE"
    assert service.get(waiting_submission_task.submission_id).allowed_transitions == []

    # Also defend against a terminal business row written by a legacy/concurrent path.
    submission = db_session.get(Submission, waiting_submission_task.submission_id)
    submission.status = "cancelled"
    db_session.commit()
    adapter = RecordingAdapter()
    worker = make_worker(db_session.bind, adapter)

    worker.run_one()

    assert adapter.submit_calls == []
    task = get_task(db_session.bind, waiting_submission_task.id)
    assert task.last_external_action is None


def test_registration_cannot_be_cancelled_after_consumed_confirmation(
    db_session, db_engine, operator, em_registration  # noqa: F811
):
    run_registration_worker(db_engine, em_registration)
    db_session.expire_all()
    confirm_registration(db_session, operator, em_registration.task.id)

    with pytest.raises(AppError) as caught:
        RegistrationService(db_session, operator, "review-registration-cancel").cancel_task(
            em_registration.task.id
        )

    assert caught.value.code == "PLATFORM_RECONCILIATION_REQUIRED"
    assert em_registration.server.app.state.registration_submit_count == 0


def test_registration_rechecks_cancellation_immediately_before_click(
    db_session, db_engine, operator, em_registration, monkeypatch  # noqa: F811
):
    run_registration_worker(db_engine, em_registration)
    db_session.expire_all()
    confirm_registration(db_session, operator, em_registration.task.id)
    db_session.rollback()
    original_click = AutomationBrowser.click

    def cancel_before_click(browser, selector):
        if selector == "#registration-submit":
            with Session(bind=db_engine, expire_on_commit=False) as session:
                task = session.get(type(em_registration.task), em_registration.task.id)
                task.cancel_requested = True
                session.commit()
        return original_click(browser, selector)

    monkeypatch.setattr(AutomationBrowser, "click", cancel_before_click)
    worker = run_registration_worker(db_engine, em_registration)

    assert em_registration.server.app.state.registration_submit_count == 0
    db_session.expire_all()
    assert em_registration.task.task_status == "SUBMISSION_UNKNOWN"
    assert worker.run_once() is False


def test_preparation_rejects_disabled_automation(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
):
    get_settings().submission_em_automation_enabled = False
    with pytest.raises(AppError) as caught:
        SubmissionPreparationService(
            db_session, operator, "review-disabled-preparation"
        ).prepare(
            prepared_submission.id,
            prepare_input(
                prepared_submission,
                manuscript_version,
                manuscript_file,
                journal_account,
                key="review-disabled-prepare-0001",
            ),
        )
    assert caught.value.code == "SUBMISSION_AUTOMATION_DISABLED"


def test_disabled_registration_never_opens_browser_after_confirmation(
    db_session, db_engine, operator, em_registration  # noqa: F811
):
    run_registration_worker(db_engine, em_registration)
    db_session.expire_all()
    confirm_registration(db_session, operator, em_registration.task.id)
    get_settings().submission_em_automation_enabled = False
    browser_calls = []

    def forbidden_browser(policy):
        browser_calls.append(policy)
        raise AssertionError("disabled automation must not open a browser")

    em_registration.executor.browser_factory = forbidden_browser
    run_registration_worker(db_engine, em_registration)

    assert browser_calls == []
    assert em_registration.server.app.state.registration_submit_count == 0
    db_session.expire_all()
    assert em_registration.task.error_code == "SUBMISSION_AUTOMATION_DISABLED"


def test_registration_form_change_requires_a_new_confirmation(
    db_session, db_engine, operator, em_registration  # noqa: F811
):
    run_registration_worker(db_engine, em_registration)
    db_session.expire_all()
    confirm_registration(db_session, operator, em_registration.task.id)
    author = db_session.get(Author, em_registration.task.author_id)
    author.display_name = "Changed After Confirmation"
    db_session.commit()

    run_registration_worker(db_engine, em_registration)

    assert em_registration.server.app.state.registration_submit_count == 0
    db_session.expire_all()
    assert em_registration.task.task_status == "READY_TO_SUBMIT"
    assert em_registration.task.form_snapshot["display_name"] == "Changed After Confirmation"

    confirm_registration(db_session, operator, em_registration.task.id)
    run_registration_worker(db_engine, em_registration)
    assert em_registration.server.app.state.registration_submit_count == 1


def test_challenge_handoff_restores_encrypted_session_on_resume(
    db_session, db_engine, operator, em_registration, test_storage_root, monkeypatch  # noqa: F811
):
    coordinator = LocalHandoffCoordinator(test_storage_root / "handoffs")
    em_registration.executor.handoff = coordinator
    em_registration.server.app.state.registration_challenge = "captcha"
    restored = []
    original_new_context = AutomationBrowser._new_context

    def track_restore(browser, storage_state=None):
        if storage_state is not None:
            restored.append(storage_state)
        return original_new_context(browser, storage_state=storage_state)

    monkeypatch.setattr(AutomationBrowser, "_new_context", track_restore)
    worker = run_registration_worker(db_engine, em_registration)
    db_session.expire_all()
    assert em_registration.task.task_status == "NEEDS_MANUAL_ACTION"
    handoff_id = em_registration.task.browser_handoff_id
    assert handoff_id

    em_registration.server.app.state.registration_challenge = None
    RegistrationService(db_session, operator, "review-handoff-resume").resume_task(
        em_registration.task.id, coordinator=coordinator
    )
    worker.run_once()
    db_session.expire_all()
    assert em_registration.task.task_status == "READY_TO_SUBMIT"
    assert len(restored) == 1

    confirm_registration(db_session, operator, em_registration.task.id)
    worker.run_once()
    assert em_registration.server.app.state.registration_submit_count == 1
    assert not (test_storage_root / "handoffs" / f"{handoff_id}.json").exists()
    assert not (test_storage_root / "accounts" / handoff_id / "session.enc").exists()


def test_long_preparation_heartbeat_prevents_a_second_worker(
    db_engine, pending_submission_task  # noqa: F811
):
    class SlowAdapter(RecordingAdapter):
        def __init__(self):
            super().__init__()
            self.started = Event()
            self.release = Event()

        def prepare(self, context):
            self.started.set()
            assert self.release.wait(timeout=5)
            return super().prepare(context)

    adapter = SlowAdapter()
    first = make_worker(
        db_engine, adapter, worker_id="heartbeat-owner", lease_seconds=0.05
    )
    second = make_worker(
        db_engine, RecordingAdapter(), worker_id="heartbeat-competitor"
    )
    assert first.claim_next() == pending_submission_task.id
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(first.execute_claimed, pending_submission_task.id)
        assert adapter.started.wait(timeout=2)
        try:
            time.sleep(0.12)
            assert second.claim_next() is None
        finally:
            adapter.release.set()
        running.result(timeout=5)

    assert len(adapter.prepare_calls) == 1


def test_worker_supervision_exits_when_one_worker_fails():
    from app.workers.run_submission_worker import supervise_submission_workers

    class FailedWorker:
        def run_forever(self, *, poll_interval, stop_event):
            raise RuntimeError("injected worker crash")

    class WaitingWorker:
        def __init__(self):
            self.stopped = False

        def run_forever(self, *, poll_interval, stop_event):
            self.stopped = stop_event.wait(timeout=2)

    stop = Event()
    waiting = WaitingWorker()
    with pytest.raises(RuntimeError, match="injected worker crash"):
        supervise_submission_workers(
            [FailedWorker(), waiting], stop, poll_interval=0.01
        )
    assert stop.is_set()
    assert waiting.stopped


def test_configured_declarations_are_shared_by_preparation_and_response(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    submission_records,
):
    submission_records.portal.adapter_capability_config = {
        "required_declarations": ["journal_policy"]
    }
    db_session.commit()
    task = SubmissionPreparationService(
        db_session, operator, "review-declarations"
    ).prepare(
        prepared_submission.id,
        prepare_input(
            prepared_submission,
            manuscript_version,
            manuscript_file,
            journal_account,
            key="review-declarations-0001",
            declarations={"journal_policy": True},
        ),
    )

    assert task.declarations == {"journal_policy": True}
    response = SubmissionService(db_session, operator, "review-capabilities").get(
        str(prepared_submission.id)
    )
    assert response.automation_enabled is True
    assert response.required_declarations == ["journal_policy"]
