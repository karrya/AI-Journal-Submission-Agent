from datetime import UTC, datetime, timedelta

import pytest

from app.automation.adapters import AdapterExecutionError
from app.automation.submission_actions import SubmissionAction
from app.automation.submission_policy import (
    SubmissionActionContext,
    SubmissionActionPolicy,
)
from app.models import Author, Submission
from app.services.submission_confirmation import SubmissionConfirmationService
from test_universal_submission_preparation import context_for

pytest_plugins = ["test_universal_submission_handoff"]


def prepare_and_confirm(scenario, grant_factory):
    scenario.worker.run_once()
    task = scenario.reload_task()
    assert task.task_status == "NEEDS_SUBMISSION_CONFIRMATION"
    now = datetime.now(UTC)
    grant_factory(
        user=scenario.service.user,
        author=scenario.db_session.get(
            Author, scenario.db_session.get(Submission, task.submission_id).author_id
        ),
        permissions=["submission:confirm"],
        valid_from=now - timedelta(minutes=5),
        valid_to=now + timedelta(hours=1),
    )
    service = SubmissionConfirmationService(
        scenario.db_session, "universal-final-confirmation"
    )
    challenge = service.create_challenge(task=task, user=scenario.service.user)
    service.consume(
        task=task,
        confirmation_id=challenge.id,
        token=challenge.token,
        summary_hash=challenge.summary_hash,
        user=scenario.service.user,
    )


def test_confirmed_universal_task_submits_once_and_saves_receipt(
    universal_scenario, grant_factory
):
    prepare_and_confirm(universal_scenario, grant_factory)

    assert universal_scenario.worker.run_once() is True

    task = universal_scenario.reload_task()
    submission = universal_scenario.db_session.get(Submission, task.submission_id)
    assert task.task_status == "SUCCEEDED"
    assert task.last_external_action == "FINAL_SUBMIT_STARTED"
    assert submission.external_manuscript_id == "AI-MS-0001"
    assert universal_scenario.server.app.state.submit_count == 1


def test_unconfirmed_task_never_calls_final_submit(universal_scenario):
    universal_scenario.worker.run_once()
    task = universal_scenario.reload_task()
    assert task.task_status == "NEEDS_SUBMISSION_CONFIRMATION"
    assert universal_scenario.worker.run_once() is False
    assert universal_scenario.server.app.state.submit_count == 0


def test_direct_adapter_submit_requires_worker_authorization(universal_server, tmp_path):
    from app.automation.ai_browser import ControlledAIBrowser
    from app.automation.universal_submission import UniversalSubmissionAdapter

    context = context_for(universal_server, tmp_path)
    context.final_submission_authorized = False
    with ControlledAIBrowser(
        allowed_hosts=(universal_server.host,), headless=True, allow_loopback=True
    ) as browser:
        adapter = UniversalSubmissionAdapter(browser, object())
        with pytest.raises(AdapterExecutionError) as caught:
            adapter.submit(context, {"title": "Synthetic title"})
    assert caught.value.code == "CONFIRMATION_REQUIRED"
    assert universal_server.app.state.submit_count == 0


def test_review_change_after_confirmation_prevents_final_submit(
    universal_scenario, grant_factory
):
    prepare_and_confirm(universal_scenario, grant_factory)
    universal_scenario.server.app.state.review_override = "Changed after confirmation"

    universal_scenario.worker.run_once()

    task = universal_scenario.reload_task()
    submission = universal_scenario.db_session.get(Submission, task.submission_id)
    assert task.task_status == "NEEDS_SUBMISSION_CONFIRMATION"
    assert task.error_code == "ADAPTER_CONTRACT_ERROR"
    assert submission.status == "awaiting_confirmation"
    assert universal_scenario.server.app.state.submit_count == 0
    challenge = SubmissionConfirmationService(
        universal_scenario.db_session, "new-confirmation-after-preclick-failure"
    ).create_challenge(task=task, user=universal_scenario.service.user)
    assert challenge.token


def test_unavailable_receipt_requires_manual_reconciliation(
    universal_scenario, grant_factory
):
    prepare_and_confirm(universal_scenario, grant_factory)
    universal_scenario.server.app.state.receipt_available = False

    universal_scenario.worker.run_once()

    task = universal_scenario.reload_task()
    submission = universal_scenario.db_session.get(Submission, task.submission_id)
    assert task.task_status == "FAILED"
    assert task.current_step == "SUBMISSION_UNKNOWN"
    assert submission.status == "submission_unknown"
    assert universal_scenario.server.app.state.submit_count == 1
    with pytest.raises(Exception) as caught:
        universal_scenario.service.retry(task.submission_id)
    assert getattr(caught.value, "code", None) == "PLATFORM_RECONCILIATION_REQUIRED"
    with pytest.raises(Exception) as caught:
        universal_scenario.service.resume(task.submission_id)
    assert getattr(caught.value, "code", None) == "PLATFORM_RECONCILIATION_REQUIRED"
    assert universal_scenario.server.app.state.submit_count == 1


def test_submit_now_is_still_recognized_as_final_action():
    action = SubmissionAction.model_validate(
        {
            "kind": "final_submit",
            "control_id": "submit",
            "observation_id": "obs-1",
        }
    )
    context = SubmissionActionContext(
        phase="FINAL_SUBMIT",
        observation_id="obs-1",
        control_labels={"submit": "Submit Now"},
        final_submission_allowed=True,
    )

    assert SubmissionActionPolicy().validate(action, context) is action
