from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.automation.ai_browser import ControlledAIBrowser
from app.core.errors import AppError
from app.models import SubmissionTask
from app.services.credentials import DEFAULT_KEYCHAIN_SERVICE
from app.services.submissions import SubmissionService
from test_universal_submission_preparation import (
    ScriptedUniversalModel,
    UniversalRegistry,
)
from test_universal_submission_start import (
    grant_start_permissions,
    prepare_material,
    start,
)


pytest_plugins = ["test_universal_submission_preparation"]


@pytest.fixture(autouse=True)
def enable_universal_ai(monkeypatch):
    monkeypatch.setenv("SUBMISSION_AI_AUTOMATION_ENABLED", "true")


@pytest.fixture
def universal_scenario(
    db_engine,
    db_session,
    operator,
    submission_records,
    verified_submission_accounts,
    grant_factory,
    version_file_factory,
    fake_keyring,
    universal_server,
    tmp_path,
):
    from app.automation.submission_handoff_manager import SubmissionHandoffManager
    from app.automation.universal_submission import UniversalSubmissionAdapter
    from app.workers.submission_worker import SubmissionWorker

    grant_start_permissions(grant_factory, operator, submission_records.author)
    prepare_material(db_session, submission_records, version_file_factory)
    portal = submission_records.portal
    portal.final_url = universal_server.url
    portal.original_url = universal_server.url
    portal.normalized_host = universal_server.host
    portal.adapter_allowed_domains = [universal_server.host]
    portal.adapter_code = None
    portal.adapter_version = None
    portal.adapter_support_status = None
    submission_records.journal.platform_code = "SCHOLARONE"
    db_session.commit()
    task = start(db_session, operator, submission_records)
    account = verified_submission_accounts[0]
    fake_keyring.set_password(
        DEFAULT_KEYCHAIN_SERVICE, account.credential_ref, "classified-secret"
    )
    manager = SubmissionHandoffManager(root=tmp_path / "handoffs")
    browser = ControlledAIBrowser(
        allowed_hosts=(universal_server.host,), headless=True, allow_loopback=True
    )
    adapter = UniversalSubmissionAdapter(
        browser, ScriptedUniversalModel(), handoff_manager=manager
    )
    worker = SubmissionWorker(
        db_engine,
        worker_id=f"universal-handoff-{uuid4()}",
        adapter_registry=UniversalRegistry(adapter),
        handoff_manager=manager,
        retry_base_seconds=0,
        retry_jitter_ratio=0,
    )

    def reload_task():
        db_session.expire_all()
        return db_session.get(SubmissionTask, task.id)

    scenario = SimpleNamespace(
        server=universal_server,
        worker=worker,
        manager=manager,
        service=SubmissionService(db_session, operator, "universal-handoff-resume"),
        task=task,
        reload_task=reload_task,
        root=tmp_path / "handoffs",
        db_session=db_session,
        adapter=adapter,
    )
    try:
        yield scenario
    finally:
        adapter.reattach()
        adapter.close()


def test_unknown_required_field_pauses_and_resumes_same_draft(universal_scenario):
    scenario = universal_scenario
    scenario.server.app.state.unknown_required = True

    assert scenario.worker.run_once() is True
    task = scenario.reload_task()
    assert task.task_status == "NEEDS_MANUAL_ACTION"
    assert task.current_step == "HANDOFF_DATA_INCOMPLETE"
    assert task.browser_handoff_id
    assert scenario.manager.live_count == 1
    handoff_file = scenario.root / f"{task.browser_handoff_id}.json"
    assert handoff_file.is_file()
    assert "classified-secret" not in handoff_file.read_text()

    scenario.server.app.state.unknown_required = False
    scenario.service.resume(task.submission_id)
    assert scenario.worker.run_once() is True

    resumed = scenario.reload_task()
    assert resumed.task_status == "NEEDS_SUBMISSION_CONFIRMATION"
    assert resumed.browser_handoff_id is None
    assert scenario.manager.live_count == 0
    assert scenario.server.app.state.draft_count == 1
    assert scenario.server.app.state.submit_count == 0


def test_handoff_can_restore_encrypted_session_after_manager_restart(universal_scenario):
    from app.automation.submission_handoff_manager import SubmissionHandoffManager

    universal_scenario.server.app.state.unknown_required = True
    universal_scenario.worker.run_once()
    task = universal_scenario.reload_task()

    restarted = SubmissionHandoffManager(root=universal_scenario.root)
    adapter, state = restarted.take(task.browser_handoff_id)

    assert adapter is None
    assert isinstance(state, dict)
    assert state["cookies"]
    assert not (universal_scenario.root / f"{task.browser_handoff_id}.json").exists()


def test_expired_handoff_is_not_resumable(universal_scenario):
    from app.automation.submission_handoff_manager import SubmissionHandoffManager

    universal_scenario.server.app.state.unknown_required = True
    universal_scenario.worker.run_once()
    task = universal_scenario.reload_task()
    universal_scenario.manager.coordinator._now = lambda: datetime.now(UTC) + timedelta(hours=2)

    restarted = SubmissionHandoffManager(root=universal_scenario.root)
    restarted.coordinator._now = universal_scenario.manager.coordinator._now
    with pytest.raises(AppError) as caught:
        restarted.take(task.browser_handoff_id)
    assert caught.value.code == "HANDOFF_EXPIRED"


def test_final_action_cannot_use_ordinary_resume(universal_scenario):
    task = universal_scenario.reload_task()
    task.task_status = "NEEDS_MANUAL_ACTION"
    task.last_external_action = "FINAL_SUBMIT_STARTED"
    universal_scenario.db_session.commit()

    with pytest.raises(AppError) as caught:
        universal_scenario.service.resume(task.submission_id)
    assert caught.value.code == "PLATFORM_RECONCILIATION_REQUIRED"
