from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.automation.adapters import AdapterExecutionError
from app.automation.submission_actions import SubmissionAction
from app.automation.submission_policy import (
    SubmissionActionContext,
    SubmissionActionPolicy,
)
from app.core.errors import AppError
from app.core.config import get_settings
from test_submission_agent import FakeBrowser, ScriptedModel, adapter_context, control, page, pages
from test_universal_submission_start import (
    grant_start_permissions,
    prepare_material,
    start,
)


pytest_plugins = ["test_universal_submission_handoff"]


@pytest.fixture(autouse=True)
def enable_universal_ai(monkeypatch):
    monkeypatch.setenv("SUBMISSION_AI_AUTOMATION_ENABLED", "true")


def policy_context(**overrides):
    values = {
        "phase": "EDIT_METADATA",
        "observation_id": "obs-1",
        "control_labels": {"button": "Continue", "title": "Title"},
    }
    values.update(overrides)
    return SubmissionActionContext(**values)


def test_review_cannot_click_standalone_chinese_final_label():
    action = SubmissionAction.model_validate(
        {"kind": "click", "intent": "next", "control_id": "button", "observation_id": "obs-1"}
    )
    with pytest.raises(AdapterExecutionError) as caught:
        SubmissionActionPolicy().validate(
            action,
            policy_context(phase="REVIEW", control_labels={"button": "提交"}),
        )
    assert caught.value.code == "FINAL_SUBMIT_NOT_ALLOWED"


def test_receipt_rejects_navigation_and_post_submit_edits():
    action = SubmissionAction.model_validate(
        {"kind": "click", "intent": "next", "control_id": "button", "observation_id": "obs-1"}
    )
    with pytest.raises(AdapterExecutionError) as caught:
        SubmissionActionPolicy().validate(action, policy_context(phase="RECEIPT"))
    assert caught.value.code == "AI_ACTION_NOT_ALLOWED"


def test_secret_cannot_be_written_to_a_text_title_control():
    action = SubmissionAction.model_validate(
        {
            "kind": "fill", "field_key": "secret", "control_id": "title",
            "observation_id": "obs-1",
        }
    )
    with pytest.raises(AdapterExecutionError) as caught:
        SubmissionActionPolicy().validate(
            action, policy_context(
                phase="AUTHENTICATE", control_types={"title": "text"}
            )
        )
    assert caught.value.code == "CREDENTIAL_TARGET_NOT_ALLOWED"


def test_agent_does_not_execute_a_misdirected_secret_fill():
    browser = FakeBrowser(pages())
    model = ScriptedModel([
        {"kind": "fill", "control_id": "c-user", "field_key": "secret"},
        {"kind": "handoff", "reason": "DATA_INCOMPLETE"},
    ])
    from app.automation.submission_agent import SubmissionAgent

    with pytest.raises(AdapterExecutionError) as caught:
        SubmissionAgent(browser, model).prepare(adapter_context())
    assert caught.value.code == "CREDENTIAL_TARGET_NOT_ALLOWED"
    assert browser.fills == []


def test_idempotent_replay_requires_current_manuscript_permissions(
    db_session,
    operator,
    user_factory,
    submission_records,
    verified_submission_accounts,
    grant_factory,
    version_file_factory,
):
    grant_start_permissions(grant_factory, operator, submission_records.author)
    prepare_material(db_session, submission_records, version_file_factory)
    task = start(
        db_session, operator, submission_records, idempotency_key="shared-idempotency-key"
    )
    other = user_factory("other-operator", roles=("submission_operator",))

    with pytest.raises(AppError) as caught:
        start(
            db_session,
            other,
            submission_records,
            idempotency_key="shared-idempotency-key",
        )
    assert caught.value.code == "PERMISSION_DENIED"

    from app.services.universal_submission_start import UniversalSubmissionStartService

    with pytest.raises(AppError) as caught:
        UniversalSubmissionStartService(
            db_session, other, "other-reuse"
        )._reuse_existing(
            task,
            submission_records.manuscript.id,
            __import__("app.schemas.submissions", fromlist=["SubmissionStart"]).SubmissionStart(
                journal_id=submission_records.journal.id,
                idempotency_key="shared-idempotency-key",
            ),
        )
    assert caught.value.code == "PERMISSION_DENIED"


def test_universal_factory_never_uses_registration_registrable_domain_trust(monkeypatch):
    import app.workers.run_submission_worker as worker_module

    captured = {}

    class FakeBrowser:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(worker_module, "ControlledAIBrowser", FakeBrowser)
    monkeypatch.setattr(worker_module, "SubmissionModelClient", lambda: object())
    monkeypatch.setattr(get_settings(), "kimi_api_key", "synthetic-key")
    portal = SimpleNamespace(
        adapter_allowed_domains=["submit.example.com"],
        normalized_host="submit.example.com",
        trust_domain_set=["example.com"],
    )

    worker_module.build_universal_adapter(portal)

    assert captured.get("trust_domains", ()) == ()
    assert captured["allowed_hosts"] == ("submit.example.com",)


def test_select_rejects_option_that_does_not_match_frozen_value():
    observations = pages()
    observations[0] = page(
        0,
        "Country",
        controls=[control("c-country", "Country", "select", options=["China", "United States"])],
    )
    context = adapter_context()
    context.authors[0]["country_code"] = "CN"
    action = {
        "kind": "select",
        "control_id": "c-country",
        "field_key": "author.1.country_code",
        "option": "United States",
    }
    from app.automation.submission_agent import SubmissionAgent
    from app.automation.submission_handoff import SubmissionHandoffRequested

    browser = FakeBrowser(observations)
    with pytest.raises(SubmissionHandoffRequested) as caught:
        SubmissionAgent(browser, ScriptedModel([action])).prepare(context)
    assert caught.value.reason == "AMBIGUOUS_MAPPING"
    assert browser.selects == []


def test_review_mutation_during_final_model_call_prevents_click():
    from app.automation.submission_agent import SubmissionAgent
    from app.automation.submission_summary import SubmissionSummaryBuilder

    browser = FakeBrowser(pages())
    context = adapter_context()
    context.final_submission_authorized = True
    context.checkpoint = {
        "phase": "REVIEW",
        "draft_id": "DRAFT-0001",
        "draft_url": "https://journal.example/draft/DRAFT-0001/review",
    }
    marker_calls = []
    context.final_action_callback = lambda: marker_calls.append("marked")
    browser.index = 4
    draft = browser.draft_reference()
    expected = SubmissionSummaryBuilder(browser).build(
        context, draft, "r-review", "obs-4"
    )

    class MutatingModel:
        calls = 0

        def propose(self, observation):
            self.calls += 1
            if self.calls == 1:
                return {
                    "kind": "review_ready", "control_id": "r-review",
                    "observation_id": observation["observation_id"],
                }
            browser.review_text = browser.review_text.replace(
                "Synthetic title", "Changed during final model call"
            )
            return {
                "kind": "final_submit", "control_id": "b-submit",
                "observation_id": observation["observation_id"],
            }

    with pytest.raises(AdapterExecutionError) as caught:
        SubmissionAgent(browser, MutatingModel()).submit(
            context, expected, final_submission_allowed=True
        )
    assert caught.value.code == "ADAPTER_CONTRACT_ERROR"
    assert browser.final_submit_calls == 0
    assert marker_calls == []


def test_same_filename_with_different_remote_hash_is_not_skipped():
    from app.automation.ai_browser import UploadedFile
    from app.automation.submission_agent import SubmissionAgent
    from app.automation.submission_handoff import SubmissionHandoffRequested

    observations = pages()
    observations[0] = observations[0].model_copy(
        update={
            "controls": [control("c-file", "Manuscript File", "file")],
            "uploaded_files": [UploadedFile(filename="main.pdf", sha256="b" * 64)],
        }
    )
    context = adapter_context()
    action = {
        "kind": "upload", "control_id": "c-file", "submission_file_id": "file-1"
    }
    browser = FakeBrowser(observations)
    with pytest.raises(SubmissionHandoffRequested) as caught:
        SubmissionAgent(browser, ScriptedModel([action])).prepare(context)
    assert caught.value.reason == "FORM_CHANGED"
    assert browser.uploads == []


def fresh_worker(scenario):
    from app.automation.ai_browser import ControlledAIBrowser
    from app.automation.universal_submission import UniversalSubmissionAdapter
    from app.workers.submission_worker import SubmissionWorker
    from test_universal_submission_preparation import (
        ScriptedUniversalModel,
        UniversalRegistry,
    )

    browser = ControlledAIBrowser(
        allowed_hosts=(scenario.server.host,), headless=True, allow_loopback=True
    )
    adapter = UniversalSubmissionAdapter(
        browser, ScriptedUniversalModel(), handoff_manager=scenario.manager
    )
    worker = SubmissionWorker(
        scenario.worker.engine,
        worker_id=f"fresh-{uuid4()}",
        adapter_registry=UniversalRegistry(adapter),
        handoff_manager=scenario.manager,
        retry_base_seconds=0,
        retry_jitter_ratio=0,
    )
    return worker, adapter


def test_crash_after_remote_draft_creation_reconciles_existing_draft(
    universal_scenario,
):
    scenario = universal_scenario
    original = scenario.worker.save_agent_checkpoint
    failed = False

    def fail_after_draft(task_id, value):
        nonlocal failed
        if value.get("draft_id") and not failed:
            failed = True
            raise AdapterExecutionError(
                "crash after remote draft commit", retryable=True, code="INJECTED_CRASH"
            )
        return original(task_id, value)

    scenario.worker.save_agent_checkpoint = fail_after_draft
    scenario.worker.run_once()
    assert failed
    assert scenario.reload_task().task_status == "PENDING"

    worker, adapter = fresh_worker(scenario)
    try:
        assert worker.run_once() is True
    finally:
        adapter.close()
    assert scenario.server.app.state.draft_count == 1


def test_crash_after_remote_upload_does_not_duplicate_file(universal_scenario):
    scenario = universal_scenario
    original = scenario.worker.save_agent_checkpoint
    failed = False

    def fail_after_upload(task_id, value):
        nonlocal failed
        if scenario.server.app.state.uploads.get("main.pdf") and not failed:
            failed = True
            raise AdapterExecutionError(
                "crash after remote upload", retryable=True, code="INJECTED_CRASH"
            )
        return original(task_id, value)

    scenario.worker.save_agent_checkpoint = fail_after_upload
    scenario.worker.run_once()
    assert failed
    assert scenario.reload_task().task_status == "PENDING"

    worker, adapter = fresh_worker(scenario)
    try:
        assert worker.run_once() is True
    finally:
        adapter.close()
    assert scenario.server.app.state.draft_count == 1
    assert len(scenario.server.app.state.uploads["main.pdf"]) == 1


def test_session_revocation_and_disable_win_over_finally_persistence(universal_scenario):
    from app.models import JournalAccount

    scenario = universal_scenario
    account = scenario.db_session.get(JournalAccount, scenario.task.journal_account_id)
    browser = SimpleNamespace(
        storage_state=lambda: {"cookies": [{"name": "ai", "value": "synthetic"}]}
    )
    adapter = SimpleNamespace(
        detached=False,
        browser=browser,
        session_reference_at_start=account.session_ref,
    )

    scenario.worker._persist_adapter_session(scenario.task.id, adapter)
    scenario.db_session.refresh(account)
    first_reference = account.session_ref
    assert first_reference

    account.session_ref = None
    scenario.db_session.commit()
    adapter.session_reference_at_start = first_reference
    scenario.worker._persist_adapter_session(scenario.task.id, adapter)
    scenario.db_session.refresh(account)
    assert account.session_ref is None

    account.status = "disabled"
    scenario.db_session.commit()
    scenario.worker._persist_adapter_session(scenario.task.id, adapter)
    scenario.db_session.refresh(account)
    assert account.session_ref is None


def test_live_handoff_rechecks_portal_and_rejects_other_worker(universal_scenario):
    scenario = universal_scenario
    scenario.server.app.state.unknown_required = True
    scenario.worker.run_once()
    task = scenario.reload_task()

    adapter, state = scenario.manager.take(
        task.browser_handoff_id, worker_id="another-worker"
    )
    assert adapter is None
    assert isinstance(state, dict)


def test_live_handoff_expiry_closes_browser(universal_scenario):
    scenario = universal_scenario
    scenario.server.app.state.unknown_required = True
    scenario.worker.run_once()
    task = scenario.reload_task()
    scenario.manager._now = lambda: datetime.now(UTC) + timedelta(hours=2)

    with pytest.raises(AppError) as caught:
        scenario.manager.take(task.browser_handoff_id)
    assert caught.value.code == "HANDOFF_EXPIRED"
    assert scenario.manager.live_count == 0
    assert scenario.adapter.browser._page is None
    assert scenario.adapter.browser._context is None


def test_handoff_url_strips_query_secrets(universal_scenario):
    scenario = universal_scenario

    class FakeContext:
        def storage_state(self):
            return {"cookies": []}

    class FakeAdapter:
        browser = SimpleNamespace(_context=FakeContext())
        allowed_hosts = ("submit.example.com",)
        detached = False

        def detach(self, handoff_id):
            self.detached = True

        def reattach(self):
            self.detached = False

        def close(self):
            self.detached = False

    adapter = FakeAdapter()
    handoff_id = scenario.manager.open(
        scenario.task.id,
        adapter,
        "DATA_INCOMPLETE",
        "https://submit.example.com/draft/AI-1?token=classified",
    )
    text = (scenario.root / f"{handoff_id}.json").read_text()
    assert "classified" not in text
    assert "token" not in text
    scenario.manager.cancel(handoff_id)


def test_live_handoff_rejects_revoked_portal_before_reuse(universal_scenario):
    scenario = universal_scenario
    scenario.server.app.state.unknown_required = True
    scenario.worker.run_once()
    task = scenario.reload_task()
    portal = scenario.db_session.get(type(scenario.task), scenario.task.id)
    from app.models import JournalSubmissionPortal

    portal = scenario.db_session.get(JournalSubmissionPortal, task.portal_id)
    portal.verification_status = "UNVERIFIED"
    scenario.db_session.commit()

    scenario.service.resume(task.submission_id)
    scenario.worker.run_once()
    failed = scenario.reload_task()
    assert failed.error_code == "SUBMISSION_PREREQUISITE_INVALID"
    assert scenario.server.app.state.submit_count == 0


def test_cancel_task_releases_live_handoff(universal_scenario):
    scenario = universal_scenario
    scenario.server.app.state.unknown_required = True
    scenario.worker.run_once()
    task = scenario.reload_task()

    scenario.service.cancel(task.submission_id)

    assert scenario.manager.live_count == 0
    assert scenario.adapter.browser._page is None
    assert scenario.adapter.browser._context is None
