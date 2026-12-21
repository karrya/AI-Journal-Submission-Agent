import json
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest

from app.automation.registration_ai import AIRegistrationAdapter
from app.automation.registration_browser import VisibleRegistrationBrowser
from app.automation.registration_challenge import RegistrationChallengeWaiter
from app.automation.registration_completion import RegistrationCompletionService
from app.automation.registration_contracts import (
    RegistrationAutomationError,
    RegistrationReceipt,
)
from app.automation.registration_executor import RegistrationAutomationExecutor
from app.automation.registration_model import RegistrationModelClient
from app.core.config import get_settings
from app.automation.registration_preflight import (
    RegistrationAdapterRegistry,
    RegistrationPreflight,
)
from tests.test_registration_safety_regressions import SafetyBrowser, registration_data


class RecordingModel:
    def __init__(self, actions):
        self.actions = list(actions)
        self.observations = []

    def propose(self, observation):
        self.observations.append(observation)
        if not self.actions:
            return {"kind": "handoff", "reason": "FORM_CHANGED"}
        return self.actions.pop(0)


class FakeHttpClient:
    def __init__(self, *, status=200, body=None):
        self.status = status
        self.body = body
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        body = self.body
        if body is None:
            body = {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {"kind": "handoff", "reason": "FORM_CHANGED"}
                            )
                        }
                    }
                ]
            }
        return httpx.Response(
            self.status, json=body, request=httpx.Request("POST", url)
        )


class LoginSequenceBrowser:
    def __init__(self, observations, bodies):
        self.observations = list(observations)
        self.bodies = list(bodies)
        self.index = 0
        self.stage = ""
        self.fills = []
        self.clicks = []

    def open(self, url):
        self.index = 0

    def observe_structured(self, *, sensitive_values=()):
        return self.observations[min(self.index, len(self.observations) - 1)]

    def body_text(self):
        return self.bodies[min(self.index, len(self.bodies) - 1)]

    def fill(self, labels, value, frame_path=""):
        self.fills.append((labels[0], value))

    def click(self, labels, frame_path=""):
        self.clicks.append(labels[0])
        self.index += 1

    def wait(self, seconds):
        pass

    def challenge_kind(self, *, prefer_email=True):
        return None


def login_observation(url, *, controls=(), buttons=(), title="", errors=()):
    return SimpleNamespace(
        url=url,
        title=title,
        heading="",
        controls=[
            SimpleNamespace(
                label=label,
                input_type=input_type,
                required=True,
                disabled=False,
                frame_path="",
                autocomplete=None,
            )
            for label, input_type in controls
        ],
        buttons=[
            SimpleNamespace(label=label, enabled=True, frame_path="")
            for label in buttons
        ],
        errors=list(errors),
    )


def test_executor_starts_cdp_for_manual_only_retry(monkeypatch):
    calls = []

    def fake_start(task_id, engine, *, mode="playwright"):
        calls.append((str(task_id), mode))
        return "CDP_STARTED"

    monkeypatch.setattr(
        "app.automation.registration_executor.manual_browser_launcher.start",
        fake_start,
    )
    portal = SimpleNamespace(
        final_url="https://authors.wiley.com/dashboard/journal",
        normalized_host="authors.wiley.com",
        adapter_allowed_domains=["authors.wiley.com"],
        adapter_code=None,
        adapter_version=None,
        adapter_support_status=None,
        automation_mode="MANUAL_ONLY",
        support_status="TESTING",
        trust_domain_set=["authors.wiley.com"],
    )
    task = SimpleNamespace(
        id="task-manual-retry",
        portal_id="portal-1",
        journal_id="journal-1",
        browser_handoff_id=None,
        last_external_action=None,
    )
    session = SimpleNamespace(
        get=lambda model, key: portal,
        get_bind=lambda: "engine",
    )
    executor = RegistrationAutomationExecutor(
        preflight=SimpleNamespace(
            evaluate=lambda *args, **kwargs: pytest.fail(
                "CDP path must return before preflight"
            )
        ),
        provider=SimpleNamespace(
            load=lambda claimed, session: registration_data()
        ),
        adapters=SimpleNamespace(),
        browser_factory=lambda **kwargs: pytest.fail(
            "CDP path must not launch a Playwright browser"
        ),
        manual_cdp_fallback=True,
    )

    result = executor.execute(task, session, lambda value: None)

    assert calls == [("task-manual-retry", "cdp")]
    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert result.checkpoint["current_step"] == "HANDOFF_CAPTCHA"


def test_executor_uses_ai_instead_of_cdp_for_manual_only_when_ai_enabled(monkeypatch):
    monkeypatch.setattr(
        "app.automation.registration_executor.manual_browser_launcher.start",
        lambda *args, **kwargs: pytest.fail("AI path must not open CDP browser"),
    )
    captured = {}

    class CapturingAI:
        def execute(self, data, browser, checkpoint):
            captured["url"] = data.portal_url
            return RegistrationReceipt(
                "REGISTERED",
                {"external_evidence_ref": "account-created"},
            )

        def resume(self, data, browser, checkpoint):
            raise AssertionError("resume not expected")

    class Allow:
        def assert_allowed(self, url):
            return None

    class FakeBrowser:
        def close(self):
            pass

    portal = SimpleNamespace(
        final_url="https://mc.manuscriptcentral.com/hk_jab",
        normalized_host="mc.manuscriptcentral.com",
        adapter_allowed_domains=["mc.manuscriptcentral.com"],
        adapter_code=None,
        adapter_version=None,
        adapter_support_status=None,
        automation_mode="MANUAL_ONLY",
        support_status="TESTING",
        trust_domain_set=["mc.manuscriptcentral.com"],
    )
    journal = SimpleNamespace(submission_url=portal.final_url)
    task = SimpleNamespace(
        id="task-manual-ai",
        portal_id="portal-1",
        journal_id="journal-1",
        browser_handoff_id=None,
        last_external_action=None,
    )
    ai_adapter = CapturingAI()
    executor = RegistrationAutomationExecutor(
        preflight=RegistrationPreflight(
            adapters=SimpleNamespace(),
            url_checker=Allow(),
            ai_adapter=ai_adapter,
            ai_enabled=True,
            generic_ai_enabled=True,
        ),
        provider=SimpleNamespace(
            load=lambda claimed, session: registration_data()
        ),
        adapters=SimpleNamespace(),
        browser_factory=lambda **kwargs: FakeBrowser(),
        ai_adapter=ai_adapter,
        generic_ai_enabled=True,
        manual_cdp_fallback=True,
    )
    session = SimpleNamespace(
        get=lambda model, key: portal if key == "portal-1" else journal,
        get_bind=lambda: pytest.fail("CDP engine must not be requested"),
    )

    result = executor.execute(task, session, lambda value: None)

    assert result.status == "REGISTERED"
    assert captured["url"] == portal.final_url


def test_executor_restarts_manual_only_ai_task_when_stale_handoff_is_missing():
    captured = {}
    checkpoints = []

    class CapturingAI:
        def execute(self, data, browser, checkpoint):
            captured["url"] = data.portal_url
            return RegistrationReceipt(
                "REGISTERED",
                {"external_evidence_ref": "account-created"},
            )

        def resume(self, data, browser, checkpoint):
            raise AssertionError("resume not expected")

    class Allow:
        def assert_allowed(self, url):
            return None

    class FakeBrowser:
        def close(self):
            pass

    portal = SimpleNamespace(
        final_url="https://mc.manuscriptcentral.com/hk_jab",
        normalized_host="mc.manuscriptcentral.com",
        adapter_allowed_domains=["mc.manuscriptcentral.com"],
        adapter_code=None,
        adapter_version=None,
        adapter_support_status=None,
        automation_mode="MANUAL_ONLY",
        support_status="TESTING",
        trust_domain_set=["mc.manuscriptcentral.com"],
    )
    journal = SimpleNamespace(submission_url=portal.final_url)
    task = SimpleNamespace(
        id="task-stale-handoff",
        portal_id="portal-1",
        journal_id="journal-1",
        browser_handoff_id="stale-handoff",
        last_external_action=None,
    )
    ai_adapter = CapturingAI()
    executor = RegistrationAutomationExecutor(
        preflight=RegistrationPreflight(
            adapters=SimpleNamespace(),
            url_checker=Allow(),
            ai_adapter=ai_adapter,
            ai_enabled=True,
            generic_ai_enabled=True,
        ),
        provider=SimpleNamespace(
            load=lambda claimed, session: registration_data()
        ),
        adapters=SimpleNamespace(),
        browser_factory=lambda **kwargs: FakeBrowser(),
        ai_adapter=ai_adapter,
        generic_ai_enabled=True,
        manual_cdp_fallback=True,
    )
    session = SimpleNamespace(
        get=lambda model, key: portal if key == "portal-1" else journal,
    )

    result = executor.execute(task, session, checkpoints.append)

    assert result.status == "REGISTERED"
    assert captured["url"] == portal.final_url
    assert {"browser_handoff_id": None} in checkpoints


def test_executor_routes_manual_only_task_to_journal_submission_url():
    captured = {}

    class CapturingAI:
        def execute(self, data, browser, checkpoint):
            captured["url"] = data.portal_url
            captured["hosts"] = data.allowed_hosts
            return RegistrationReceipt(
                "REGISTERED",
                {"external_evidence_ref": "existing-account:submission.example"},
            )

        def resume(self, data, browser, checkpoint):
            raise AssertionError("resume not expected")

    class Allow:
        def assert_allowed(self, url):
            return None

    class FakeBrowser:
        def close(self):
            pass

    portal = SimpleNamespace(
        final_url="https://www.editorialmanager.com/agge",
        normalized_host="www.editorialmanager.com",
        adapter_allowed_domains=["www.editorialmanager.com"],
        adapter_code=None,
        adapter_version=None,
        adapter_support_status=None,
        automation_mode="MANUAL_ONLY",
        support_status="TESTING",
        trust_domain_set=["www.editorialmanager.com"],
    )
    journal = SimpleNamespace(
        submission_url=(
            "https://idp.example/gateway?target_redirect_uri="
            "https%3A%2F%2Fsubmission.example%2Fnew%2F1"
        )
    )
    task = SimpleNamespace(
        id="task-manual-ai",
        portal_id="portal-1",
        journal_id="journal-1",
        browser_handoff_id=None,
    )
    executor = RegistrationAutomationExecutor(
        preflight=RegistrationPreflight(
            adapters=SimpleNamespace(),
            url_checker=Allow(),
            ai_adapter=CapturingAI(),
            ai_enabled=False,
            generic_ai_enabled=True,
        ),
        provider=SimpleNamespace(
            load=lambda claimed, session: registration_data()
        ),
        adapters=SimpleNamespace(),
        browser_factory=lambda **kwargs: FakeBrowser(),
        generic_ai_enabled=True,
    )
    session = SimpleNamespace(
        get=lambda model, key: portal if key == "portal-1" else journal
    )

    result = executor.execute(task, session, lambda value: None)

    assert result.status == "REGISTERED"
    assert captured["url"] == "https://submission.example/new/1"
    assert captured["hosts"] == ("submission.example",)


def test_ai_reuses_existing_account_before_registering():
    browser = LoginSequenceBrowser(
        [
            login_observation(
                "https://idp.example/gateway",
                controls=[("Email address", "email")],
                buttons=["Continue"],
            ),
            login_observation(
                "https://idp.example/gateway/password",
                controls=[("Password", "password")],
                buttons=["Sign in"],
            ),
            login_observation(
                "https://submission.example/new-submission/1",
                title="Author Main Menu",
            ),
        ],
        ["", "", "Sign out"],
    )
    model = RecordingModel(actions=[])

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.status == "REGISTERED"
    assert result.checkpoint["current_step"] == "ALREADY_REGISTERED"
    assert result.checkpoint["external_evidence_ref"].startswith(
        "existing-account:"
    )
    assert model.observations == []


def test_ai_does_not_register_after_wrong_password():
    browser = LoginSequenceBrowser(
        [
            login_observation(
                "https://idp.example/gateway",
                controls=[("Email address", "email")],
                buttons=["Continue"],
            ),
            login_observation(
                "https://idp.example/gateway/password",
                controls=[("Password", "password")],
                buttons=["Sign in"],
            ),
            login_observation(
                "https://idp.example/gateway/password",
                controls=[("Password", "password")],
                buttons=["Sign in"],
                errors=["The username or password is incorrect."],
            ),
        ],
        ["", "", "The username or password is incorrect."],
    )
    model = RecordingModel(actions=[])

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert result.checkpoint["current_step"] == "HANDOFF_LOGIN_FAILED"
    assert model.observations == []


def test_ai_never_sends_secret_values_and_fills_from_local_snapshot():
    model = RecordingModel(
        actions=[
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "fill", "field_key": "secret", "labels": ["Password"]},
            {"kind": "click", "labels": ["Register"]},
            {"kind": "finish", "success_marker": "Account created"},
        ]
    )
    browser = SafetyBrowser(
        account_id="account-ai", success_markers={"Account created"}
    )
    data = registration_data()

    result = AIRegistrationAdapter(model=model).execute(
        data, browser, lambda value: None
    )

    assert result.status == "REGISTERED"
    assert "synthetic-login" not in json.dumps(model.observations)
    assert "classified-secret" not in json.dumps(model.observations)
    assert browser.events.count("click") == 1
    assert browser.filled == [
        ("Email", "synthetic-login"),
        ("Password", "classified-secret"),
    ]


def test_ai_rejects_model_supplied_field_value():
    model = RecordingModel(
        actions=[
            {
                "kind": "fill",
                "field_key": "login_name",
                "labels": ["Email"],
                "value": "injected",
            }
        ]
    )
    browser = SafetyBrowser()
    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert browser.filled == []
    assert "click" not in browser.events


def test_ai_invalid_json_does_not_execute_browser_action():
    class InvalidModel:
        def propose(self, observation):
            return {"kind": "invalid"}

    browser = SafetyBrowser()
    result = AIRegistrationAdapter(model=InvalidModel()).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert browser.filled == []
    assert "click" not in browser.events


def test_ai_opens_portal_before_observing():
    class OpenTrackingBrowser(SafetyBrowser):
        def __init__(self):
            super().__init__()
            self.opened = False

        def open(self, url):
            self.opened = True
            super().open(url)

        def observe(self, *, sensitive_values=()):
            assert self.opened, "AI observation must happen after the portal opens"
            return super().observe(sensitive_values=sensitive_values)

    model = RecordingModel(
        actions=[{"kind": "handoff", "reason": "DATA_INCOMPLETE"}]
    )
    browser = OpenTrackingBrowser()

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert browser.events[0] == "open"
    assert result.checkpoint["current_step"] == "HANDOFF_DATA_INCOMPLETE"


def test_ai_unknown_result_never_clicks_twice():
    model = RecordingModel(
        actions=[
            {"kind": "click", "labels": ["Register"]},
            {"kind": "finish", "success_marker": "Account created"},
        ]
    )
    browser = SafetyBrowser(account_id=None)
    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.checkpoint["current_step"] == "HANDOFF_SUBMISSION_UNKNOWN"
    assert browser.submit_calls == 1


def test_ai_refuses_second_click_after_submission():
    model = RecordingModel(
        actions=[
            {"kind": "click", "labels": ["Register"]},
            {"kind": "click", "labels": ["Register"]},
        ]
    )
    browser = SafetyBrowser(account_id=None)
    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.checkpoint["current_step"] == "HANDOFF_SUBMISSION_UNKNOWN"
    assert browser.submit_calls == 1


def test_ai_http_retryable_error_is_not_a_completed_registration():
    class RetryableModel:
        def propose(self, observation):
            raise RegistrationAutomationError("AI_RATE_LIMIT", "limited", retryable=True)

    with pytest.raises(RegistrationAutomationError) as caught:
        AIRegistrationAdapter(model=RetryableModel()).execute(
            registration_data(), SafetyBrowser(), lambda value: None
        )
    assert caught.value.retryable is True


@pytest.mark.parametrize("challenge", ["CAPTCHA", "MFA"])
def test_ai_stops_before_model_call_on_browser_challenge(challenge):
    model = RecordingModel(actions=[])
    browser = SafetyBrowser()
    browser.intervene_on = challenge
    result = AIRegistrationAdapter(
        model=model,
        completion=RegistrationCompletionService(
            challenge_waiter=RegistrationChallengeWaiter(
                poll_seconds=0, timeout_seconds=0
            )
        ),
    ).execute(registration_data(), browser, lambda value: None)

    assert result.checkpoint["current_step"] == f"HANDOFF_{challenge}"
    assert model.observations == []


def test_model_uses_shared_kimi_temperature(monkeypatch):
    settings = get_settings().model_copy(update={"kimi_temperature": 1})
    monkeypatch.setattr("app.automation.registration_model.get_settings", lambda: settings)
    http_client = FakeHttpClient()
    client = RegistrationModelClient(http_client=http_client)

    client.propose({"controls": []})

    assert http_client.calls[0][1]["json"]["temperature"] == 1


@pytest.mark.parametrize("status", [429, 500])
def test_model_server_errors_are_retryable(status):
    client = RegistrationModelClient(http_client=FakeHttpClient(status=status))
    with pytest.raises(RegistrationAutomationError) as caught:
        client.propose({"controls": []})
    assert caught.value.retryable is True


@pytest.mark.parametrize("status", [400, 422])
def test_model_bad_request_is_not_retryable(status):
    client = RegistrationModelClient(http_client=FakeHttpClient(status=status))
    with pytest.raises(RegistrationAutomationError) as caught:
        client.propose({"controls": []})
    assert caught.value.retryable is False


def test_model_invalid_response_is_not_retryable():
    client = RegistrationModelClient(
        http_client=FakeHttpClient(
            body={"choices": [{"message": {"content": "not-json"}}]}
        )
    )
    with pytest.raises(RegistrationAutomationError) as caught:
        client.propose({"controls": []})
    assert caught.value.retryable is False


def test_preflight_uses_ai_only_when_enabled_for_missing_adapter():
    registry = RegistrationAdapterRegistry()
    ai = object()
    portal = SimpleNamespace(
        final_url="https://register.example/start",
        normalized_host="register.example",
        adapter_allowed_domains=["register.example"],
        adapter_code="MISSING",
        adapter_version="1.0.0",
        support_status="SUPPORTED",
    )

    class Allow:
        def assert_allowed(self, url):
            return None

    enabled = RegistrationPreflight(
        adapters=registry, url_checker=Allow(), ai_adapter=ai, ai_enabled=True
    )
    assert enabled.evaluate(portal) is ai

    disabled = RegistrationPreflight(
        adapters=registry, url_checker=Allow(), ai_adapter=ai, ai_enabled=False
    )
    with pytest.raises(RegistrationAutomationError) as caught:
        disabled.evaluate(portal)
    assert caught.value.code == "ADAPTER_NOT_REGISTERED"

    manual = SimpleNamespace(**{**vars(portal), "support_status": "MANUAL_REVIEW"})
    with pytest.raises(RegistrationAutomationError) as caught:
        enabled.evaluate(manual)
    assert caught.value.code == "ADAPTER_NOT_REGISTERED"


def _executor(browser, receipt_adapter, model):
    provider = SimpleNamespace(load=lambda task, session: registration_data())
    preflight = SimpleNamespace(evaluate=lambda portal: receipt_adapter)
    executor = RegistrationAutomationExecutor(
        preflight=preflight,
        provider=provider,
        adapters=SimpleNamespace(),
        browser_factory=lambda **kwargs: browser,
        ai_adapter=AIRegistrationAdapter(model=model),
    )
    task = SimpleNamespace(
        id="task-ai",
        portal_id="portal-1",
        current_step=None,
        browser_handoff_id=None,
    )
    portal = SimpleNamespace(
        final_url="https://register.example/start",
        adapter_code="TEST_ADAPTER",
        adapter_version="1.0.0",
    )
    session = SimpleNamespace(get=lambda model, key: portal)
    return executor, task, session


class FormChangedAdapter:
    def execute(self, data, browser, checkpoint):
        return RegistrationReceipt(
            "NEEDS_MANUAL_REVIEW",
            {
                "current_step": "HANDOFF_FORM_CHANGED",
                "browser_handoff_id": "handoff-form-changed",
            },
        )


class TrustExpansionAdapter:
    def execute(self, data, browser, checkpoint):
        raise RegistrationAutomationError(
            "TRUST_EXPANSION_REQUIRED", "https://evil.example.net/start"
        )

    def resume(self, data, browser, checkpoint):
        raise RegistrationAutomationError(
            "TRUST_EXPANSION_REQUIRED", "https://evil.example.net/start"
        )


def test_executor_maps_trust_expansion_error_to_handoff():
    executor, task, session = _executor(
        SafetyBrowser(), TrustExpansionAdapter(), RecordingModel([])
    )

    result = executor.execute(task, session, lambda value: None)

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert result.checkpoint["current_step"] == "HANDOFF_TRUST_EXPANSION_REQUIRED"


class StaticAIAdapter:
    def __init__(self, receipt):
        self.receipt = receipt
        self.resumed = False

    def execute(self, data, browser, checkpoint):
        return self.receipt

    def resume(self, data, browser, checkpoint):
        self.resumed = True
        raise AssertionError("generic AI handoff must not auto-resume")


class RecordingVerifier:
    def __init__(self, outcome="VERIFIED"):
        self.outcome = outcome
        self.calls = 0

    def verify(self, **kwargs):
        self.calls += 1
        return self.outcome


def test_ai_triggers_email_verifier_after_submit():
    class EmailSignalBrowser(SafetyBrowser):
        def observe(self, *, sensitive_values=()):
            payload = super().observe(sensitive_values=sensitive_values)
            payload["signals"] = {"email_verification": True}
            return payload

    verifier = RecordingVerifier("VERIFIED")
    model = RecordingModel(
        actions=[
            {"kind": "click", "labels": ["Register"]},
            {"kind": "handoff", "reason": "FORM_CHANGED"},
        ]
    )
    browser = EmailSignalBrowser()
    data = replace(
        registration_data(),
        mailbox=SimpleNamespace(credential_ref="mailbox:1"),
        task_started_at=datetime(2026, 12, 1, 15, 55),
    )

    result = AIRegistrationAdapter(
        model=model, email_verifier=verifier
    ).execute(data, browser, lambda value: None)

    assert verifier.calls == 1
    assert result.checkpoint["current_step"] == "HANDOFF_SUBMISSION_UNKNOWN"


def test_ai_without_mailbox_hands_off_email_not_authorized():
    class EmailSignalBrowser(SafetyBrowser):
        def observe(self, *, sensitive_values=()):
            payload = super().observe(sensitive_values=sensitive_values)
            payload["signals"] = {"email_verification": True}
            return payload

    model = RecordingModel(actions=[{"kind": "click", "labels": ["Register"]}])
    browser = EmailSignalBrowser()

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.checkpoint["current_step"] == "HANDOFF_EMAIL_NOT_AUTHORIZED"
    assert result.checkpoint["last_external_action"] == "SUBMITTING"


def test_ai_allows_post_submit_verify_click():
    model = RecordingModel(
        actions=[
            {"kind": "click", "labels": ["Register"]},
            {"kind": "click", "intent": "verify", "labels": ["Verify email"]},
            {"kind": "finish", "success_marker": "Account created"},
        ]
    )
    class MarkerOnlyBrowser(SafetyBrowser):
        def observe(self, *, sensitive_values=()):
            payload = super().observe(sensitive_values=sensitive_values)
            payload["buttons"] = ["Verify email"]
            return payload

        def registration_account_id(self, success_marker=None):
            if success_marker in self.success_markers:
                return "account-after-verify"
            return None

    browser = MarkerOnlyBrowser(
        account_id=None, success_markers={"Account created"}
    )

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.status == "REGISTERED"
    assert browser.events.count("click") == 2


def test_ai_email_wait_does_not_consume_ai_timeout():
    class Clock:
        def __init__(self):
            self.value = 0.0

        def __call__(self):
            return self.value

    clock = Clock()

    class AdvancingVerifier:
        def __init__(self):
            self.calls = 0

        def verify(self, **kwargs):
            self.calls += 1
            clock.value += 200
            kwargs["browser"].account_id = "account"
            kwargs["browser"].success_markers.add("Account created")
            return "VERIFIED"

    class EmailSignalBrowser(SafetyBrowser):
        def observe(self, *, sensitive_values=()):
            payload = super().observe(sensitive_values=sensitive_values)
            payload["signals"] = {"email_verification": True}
            return payload

    verifier = AdvancingVerifier()
    model = RecordingModel(
        actions=[
            {"kind": "click", "labels": ["Register"]},
            {"kind": "finish", "success_marker": "Account created"},
            {"kind": "finish", "success_marker": "Account created"},
        ]
    )
    browser = EmailSignalBrowser(account_id=None)
    data = replace(
        registration_data(),
        mailbox=SimpleNamespace(credential_ref="mailbox:1"),
        task_started_at=datetime(2026, 12, 1, 15, 55),
    )

    result = AIRegistrationAdapter(
        model=model,
        email_verifier=verifier,
        timeout_seconds=120,
        clock=clock,
    ).execute(data, browser, lambda value: None)

    assert verifier.calls == 1
    assert result.status == "REGISTERED"


def test_executor_passes_browser_settings_to_factory():
    captured = {}

    def factory(**kwargs):
        captured.update(kwargs)
        return SafetyBrowser()

    adapter = StaticAIAdapter(
        RegistrationReceipt(
            "NEEDS_MANUAL_REVIEW",
            {"current_step": "HANDOFF_FORM_CHANGED"},
        )
    )
    executor = RegistrationAutomationExecutor(
        preflight=SimpleNamespace(evaluate=lambda portal: adapter),
        provider=SimpleNamespace(load=lambda task, session: registration_data()),
        adapters=SimpleNamespace(),
        browser_factory=factory,
        browser_locale="en-GB",
        browser_timezone="Europe/London",
        proxy_url="http://127.0.0.1:7890",
    )
    task = SimpleNamespace(
        id="task-browser-settings",
        portal_id="portal-1",
        current_step=None,
        browser_handoff_id=None,
    )
    session = SimpleNamespace(
        get=lambda model, key: SimpleNamespace(
            final_url="https://register.example/start"
        )
    )

    executor.execute(task, session, lambda value: None)

    assert captured["locale"] == "en-GB"
    assert captured["timezone_id"] == "Europe/London"
    assert captured["proxy_url"] == "http://127.0.0.1:7890"


def test_executor_does_not_auto_resume_generic_ai_handoff():
    adapter = StaticAIAdapter(
        RegistrationReceipt(
            "NEEDS_MANUAL_REVIEW",
            {
                "current_step": "HANDOFF_FORM_CHANGED",
                "browser_handoff_id": "handoff-generic-ai",
            },
        )
    )
    provider = SimpleNamespace(load=lambda task, session: registration_data())
    executor = RegistrationAutomationExecutor(
        preflight=SimpleNamespace(evaluate=lambda portal: adapter),
        provider=provider,
        adapters=SimpleNamespace(),
        browser_factory=lambda **kwargs: SafetyBrowser(),
        ai_adapter=adapter,
    )
    task = SimpleNamespace(
        id="task-generic-ai",
        portal_id="portal-1",
        current_step=None,
        browser_handoff_id=None,
    )
    portal = SimpleNamespace(final_url="https://register.example/start")
    session = SimpleNamespace(get=lambda model, key: portal)

    result = executor.execute(task, session, lambda value: None)

    assert adapter.resumed is False
    assert result.checkpoint["current_step"] == "HANDOFF_FORM_CHANGED"

    def resume(self, data, browser, checkpoint):
        return self.execute(data, browser, checkpoint)


def test_executor_closes_browser_for_nonresumable_submission_unknown_handoff():
    class UnknownAdapter:
        def execute(self, data, browser, checkpoint):
            return RegistrationReceipt(
                "NEEDS_MANUAL_REVIEW",
                {
                    "current_step": "HANDOFF_SUBMISSION_UNKNOWN",
                    "last_external_action": "SUBMISSION_UNKNOWN",
                    "browser_handoff_id": "handoff-unknown",
                },
            )

        def resume(self, data, browser, checkpoint):
            raise AssertionError("resume not expected")

    browser = SafetyBrowser(account_id=None)
    provider = SimpleNamespace(load=lambda task, session: registration_data())
    executor = RegistrationAutomationExecutor(
        preflight=SimpleNamespace(evaluate=lambda portal: UnknownAdapter()),
        provider=provider,
        adapters=SimpleNamespace(),
        browser_factory=lambda **kwargs: browser,
    )
    task = SimpleNamespace(
        id="task-unknown",
        portal_id="portal-1",
        current_step=None,
        browser_handoff_id=None,
    )
    session = SimpleNamespace(
        get=lambda model, key: SimpleNamespace(
            final_url="https://register.example/start"
        )
    )

    result = executor.execute(task, session, lambda value: None)

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert browser.closed is True


def test_executor_hands_form_change_to_ai_in_same_browser():
    model = RecordingModel(
        actions=[
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "fill", "field_key": "secret", "labels": ["Password"]},
            {"kind": "click", "labels": ["Register"]},
            {"kind": "finish", "success_marker": "Account created"},
        ]
    )
    browser = SafetyBrowser(
        account_id="account-ai", success_markers={"Account created"}
    )
    executor, task, session = _executor(browser, FormChangedAdapter(), model)

    result = executor.execute(task, session, lambda value: None)

    assert result.status == "REGISTERED"
    assert model.observations
    assert browser.closed is True


@pytest.mark.parametrize(
    "checkpoint",
    [
        {"current_step": "HANDOFF_CAPTCHA"},
        {"current_step": "HANDOFF_MFA"},
        {
            "current_step": "HANDOFF_SUBMISSION_UNKNOWN",
            "last_external_action": "SUBMISSION_UNKNOWN",
        },
        {
            "current_step": "HANDOFF_FORM_CHANGED",
            "last_external_action": "SUBMITTING",
        },
    ],
)
def test_executor_never_hands_unsafe_states_to_ai(checkpoint):
    model = RecordingModel(actions=[])
    browser = SafetyBrowser()

    class UnsafeAdapter(FormChangedAdapter):
        def execute(self, data, browser, checkpoint_callback):
            return RegistrationReceipt(
                "NEEDS_MANUAL_REVIEW",
                {**checkpoint, "browser_handoff_id": "handoff-unsafe"},
            )

    executor, task, session = _executor(browser, UnsafeAdapter(), model)

    result = executor.execute(task, session, lambda value: None)

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert model.observations == []


def test_ai_timeout_stops_before_any_browser_action():
    ticks = iter([0.0, 121.0])
    model = RecordingModel(actions=[{"kind": "click", "labels": ["Register"]}])
    browser = SafetyBrowser()
    adapter = AIRegistrationAdapter(
        model=model, timeout_seconds=120, clock=lambda: next(ticks)
    )

    result = adapter.execute(registration_data(), browser, lambda value: None)

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert result.checkpoint["current_step"] == "HANDOFF_AI_TIMEOUT"
    assert browser.filled == []
    assert "click" not in browser.events
    assert model.observations == []


def test_ai_treats_navigation_click_after_credentials_as_external_submit():
    model = RecordingModel(
        actions=[
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "click", "labels": ["Continue"]},
            {"kind": "click", "labels": ["Register"]},
            {"kind": "finish", "success_marker": "Account created"},
        ]
    )
    browser = SafetyBrowser(account_id=None)
    checkpoints = []

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, checkpoints.append
    )

    assert result.checkpoint["current_step"] == "HANDOFF_SUBMISSION_UNKNOWN"
    assert browser.submit_calls == 1
    assert any(
        item.get("last_external_action") == "SUBMITTING" for item in checkpoints
    )


def test_ai_post_click_handoff_is_unknown_and_not_resumable():
    model = RecordingModel(
        actions=[
            {"kind": "click", "labels": ["Register"]},
            {"kind": "handoff", "reason": "FORM_CHANGED"},
        ]
    )
    browser = SafetyBrowser(account_id=None)

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.checkpoint["current_step"] == "HANDOFF_SUBMISSION_UNKNOWN"
    assert result.checkpoint["last_external_action"] == "SUBMISSION_UNKNOWN"
    assert browser.submit_calls == 1


def test_ai_post_click_captcha_keeps_submitting_marker():
    class CaptchaAfterClickBrowser(SafetyBrowser):
        def click(self, labels):
            super().click(labels)
            self.intervene_on = "CAPTCHA"

    browser = CaptchaAfterClickBrowser(account_id=None)

    result = AIRegistrationAdapter(
        model=RecordingModel(actions=[{"kind": "click", "labels": ["Register"]}]),
        completion=RegistrationCompletionService(
            challenge_waiter=RegistrationChallengeWaiter(
                poll_seconds=0, timeout_seconds=0
            )
        ),
    ).execute(registration_data(), browser, lambda value: None)

    assert result.checkpoint["current_step"] == "HANDOFF_CAPTCHA"
    assert result.checkpoint["last_external_action"] == "SUBMITTING"
    assert browser.submit_calls == 1


def test_ai_click_exception_after_submit_is_unknown_not_browser_error():
    class ExplodingClickBrowser(SafetyBrowser):
        def click(self, labels):
            self.submit_calls += 1
            raise RuntimeError("browser crashed after dispatch")

    browser = ExplodingClickBrowser(account_id=None)
    model = RecordingModel(actions=[{"kind": "click", "labels": ["Register"]}])
    executor, task, session = _executor(browser, FormChangedAdapter(), model)

    result = executor.execute(task, session, lambda value: None)

    assert result.checkpoint["current_step"] == "HANDOFF_SUBMISSION_UNKNOWN"
    assert result.checkpoint["last_external_action"] == "SUBMISSION_UNKNOWN"


def test_executor_missing_adapter_opens_portal_then_runs_ai():
    registry = RegistrationAdapterRegistry()
    model = RecordingModel(
        actions=[
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "fill", "field_key": "secret", "labels": ["Password"]},
            {"kind": "click", "labels": ["Register"]},
            {"kind": "finish", "success_marker": "Account created"},
        ]
    )
    ai = AIRegistrationAdapter(model=model)

    class Allow:
        def assert_allowed(self, url):
            return None

    preflight = RegistrationPreflight(
        adapters=registry, url_checker=Allow(), ai_adapter=ai, ai_enabled=True
    )
    browser = SafetyBrowser(
        account_id="account-ai", success_markers={"Account created"}
    )
    provider = SimpleNamespace(
        load=lambda task, session: replace(
            registration_data(), adapter_code="MISSING"
        )
    )
    executor = RegistrationAutomationExecutor(
        preflight=preflight,
        provider=provider,
        adapters=registry,
        browser_factory=lambda **kwargs: browser,
    )
    task = SimpleNamespace(
        id="task-ai",
        portal_id="portal-1",
        current_step=None,
        browser_handoff_id=None,
    )
    portal = SimpleNamespace(
        final_url="https://register.example/start",
        normalized_host="register.example",
        adapter_allowed_domains=["register.example"],
        adapter_code="MISSING",
        adapter_version="1.0.0",
        support_status="SUPPORTED",
    )
    session = SimpleNamespace(get=lambda model, key: portal)

    result = executor.execute(task, session, lambda value: None)

    assert result.status == "REGISTERED"
    assert browser.events[0] == "open"
    assert model.observations


def test_ai_runs_against_real_local_page():
    from playwright.sync_api import sync_playwright

    html = """<!doctype html><form>
    <label>Email <input name="email" /></label>
    <label>Password <input name="password" type="password" /></label>
    <button type="submit">Register</button></form>
    <script>document.querySelector('form').addEventListener('submit', (event) => {
      event.preventDefault();
      const receipt = document.createElement('div');
      receipt.dataset.accountId = 'ai-account-1';
      receipt.textContent = 'Account created';
      document.body.appendChild(receipt);
    });</script>"""
    manager = sync_playwright().start()
    chrome = manager.chromium.launch(headless=True, channel="chrome")
    page = chrome.new_page()
    page.route(
        "https://register.example/**",
        lambda route: route.fulfill(status=200, content_type="text/html", body=html),
    )
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example",), headless=True
    )
    browser._playwright = manager
    browser._browser = chrome
    browser._page = page
    model = RecordingModel(
        actions=[
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "fill", "field_key": "secret", "labels": ["Password"]},
            {"kind": "click", "labels": ["Register"]},
            {"kind": "finish", "success_marker": "Account created"},
        ]
    )
    try:
        result = AIRegistrationAdapter(model=model).execute(
            registration_data(), browser, lambda value: None
        )
        assert result.status == "REGISTERED"
        assert result.checkpoint["external_evidence_ref"] == "ai-account-1"
        assert page.locator('input[name="email"]').input_value() == "synthetic-login"
        assert page.locator('input[name="password"]').input_value() == "classified-secret"
        assert model.observations
    finally:
        browser.close()


def test_visible_browser_observation_redacts_and_drops_query_fragment():
    browser = VisibleRegistrationBrowser(allowed_hosts=("register.example",))

    class Page:
        url = "https://register.example/form?token=synthetic-login#secret"
        main_frame = None
        frames = None

        def __init__(self):
            self.main_frame = self
            self.frames = [self]

        def title(self):
            return "Registration form"

        def evaluate(self, script):
            return {
                "controls": [
                    {
                        "role": "input",
                        "label": "Email classified-secret",
                        "input_type": "email",
                        "required": True,
                        "options": [],
                        "disabled": False,
                    }
                ],
                "buttons": [
                    {"label": "Register", "role": "button", "enabled": True}
                ],
                "errors": ["synthetic-login rejected"],
                "heading": "Registration form",
            }

    browser._page = Page()
    observation = browser.observe(
        sensitive_values=("synthetic-login", "classified-secret")
    )
    dumped = json.dumps(observation)

    assert "synthetic-login" not in dumped
    assert "classified-secret" not in dumped
    assert observation["url"] == "https://register.example/form"


def test_ai_executes_select_and_wait():
    model = RecordingModel(
        actions=[
            {
                "kind": "select",
                "field_key": "country_code",
                "option": "United Kingdom",
                "labels": ["Country"],
            },
            {"kind": "wait", "max_seconds": 1},
            {"kind": "handoff", "reason": "FORM_CHANGED"},
        ]
    )
    browser = SafetyBrowser()
    data = replace(
        registration_data(),
        profile={"given_name": "Ada", "family_name": "Lovelace", "country_code": "GB"},
    )

    result = AIRegistrationAdapter(model=model).execute(
        data, browser, lambda value: None
    )

    assert "select:Country" in browser.events
    assert "wait" in browser.events
    assert result.status == "NEEDS_MANUAL_REVIEW"


def test_ai_passes_frame_path_to_browser():
    model = RecordingModel(
        actions=[
            {
                "kind": "fill",
                "field_key": "given_name",
                "labels": ["Given name"],
                "frame_path": "main-frame",
            },
            {"kind": "handoff", "reason": "FORM_CHANGED"},
        ]
    )
    browser = SafetyBrowser()

    AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert browser.frame_paths == ["main-frame"]


def test_ai_hands_off_when_local_field_value_is_missing():
    model = RecordingModel(
        actions=[
            {
                "kind": "fill",
                "field_key": "family_name",
                "labels": ["Family name"],
            }
        ]
    )
    browser = SafetyBrowser()
    data = replace(registration_data(), profile={"given_name": "Ada"})

    result = AIRegistrationAdapter(model=model).execute(
        data, browser, lambda value: None
    )

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert result.checkpoint["current_step"] == "HANDOFF_DATA_INCOMPLETE"
    assert result.checkpoint.get("browser_handoff_id")
    assert browser.filled == []


def test_ai_cannot_check_terms_without_authorization():
    model = RecordingModel(
        actions=[
            {
                "kind": "check",
                "intent": "accept_terms",
                "labels": ["I agree"],
            }
        ]
    )
    browser = SafetyBrowser()

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert result.checkpoint["current_step"] == "HANDOFF_AI_ACTION_REJECTED"
    assert not any(event.startswith("check") for event in browser.events)


class FlakyFillBrowser(SafetyBrowser):
    def __init__(self, *, failures=2):
        super().__init__(
            account_id="account-recovered",
            success_markers={"Account created"},
        )
        self.failures = failures
        self.fill_calls = 0

    def fill(self, labels, value, frame_path=""):
        self.fill_calls += 1
        if self.fill_calls <= self.failures:
            raise RegistrationAutomationError(
                "FORM_FIELD_NOT_FOUND", labels[0]
            )
        super().fill(labels, value, frame_path)


def test_ai_recovers_pre_submit_field_failure_twice():
    model = RecordingModel(
        actions=[
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "click", "labels": ["Register"]},
            {"kind": "finish", "success_marker": "Account created"},
        ]
    )
    browser = FlakyFillBrowser(failures=2)
    checkpoints = []

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, checkpoints.append
    )

    assert result.status == "REGISTERED"
    assert browser.fill_calls == 3
    assert any(
        item.get("pre_submit_recovery_count") == 2
        for item in checkpoints
    )


def test_ai_post_submit_verify_intent_cannot_click_register_again():
    model = RecordingModel(
        actions=[
            {"kind": "click", "labels": ["Register"]},
            {"kind": "click", "intent": "verify", "labels": ["Register"]},
            {"kind": "finish", "success_marker": "Account created"},
        ]
    )
    browser = SafetyBrowser(account_id=None)

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert browser.submit_calls == 1
    assert result.checkpoint["current_step"] == "HANDOFF_SUBMISSION_UNKNOWN"


def test_resumed_post_submit_does_not_use_stale_start_time():
    class Clock:
        def __call__(self):
            return 1000.0

    browser = SafetyBrowser(account_id="account-resumed")
    adapter = AIRegistrationAdapter(
        model=RecordingModel(actions=[]),
        clock=Clock(),
        timeout_seconds=120,
    )
    adapter._post_submit_started = 0.0
    data = replace(
        registration_data(),
        checkpoint={
            "phase": "SUBMITTED",
            "submitted_at": "2026-12-06T03:00:00+00:00",
        },
    )

    result = adapter.resume(data, browser, lambda value: None)

    assert result.status == "REGISTERED"


def test_ai_resume_prefills_available_fields_before_model_loop():
    from app.automation.registration_observation import (
        ObservedButton,
        ObservedControl,
        RegistrationObservation,
    )

    class ResumePrefillBrowser(SafetyBrowser):
        def observe_structured(self, *, sensitive_values=()):
            return RegistrationObservation(
                url="https://register.example/start",
                title="Create account",
                controls=(
                    ObservedControl(
                        role="select",
                        label="USER_SALUTATION",
                        input_type="",
                        options=("--- Select One ---", "Dr.", "Prof.", "Ms."),
                    ),
                    ObservedControl(
                        label="USER_FIRSTNAME",
                        input_type="text",
                        required=True,
                    ),
                ),
                buttons=(ObservedButton(label="Next"),),
            )

    browser = ResumePrefillBrowser()
    data = replace(
        registration_data(),
        profile={
            "given_name": "Ada",
            "family_name": "Lovelace",
            "professional_title_en": "Associate Professor",
            "gender": "female",
        },
    )
    adapter = AIRegistrationAdapter(
        model=RecordingModel(actions=[{"kind": "handoff", "reason": "DATA_INCOMPLETE"}])
    )

    adapter.resume(data, browser, lambda value: None)

    assert ("USER_SALUTATION", "Prof.") in browser.filled
    assert ("USER_FIRSTNAME", "Ada") in browser.filled


def test_ai_stops_after_two_pre_submit_recoveries():
    model = RecordingModel(
        actions=[
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
        ]
    )
    browser = FlakyFillBrowser(failures=3)

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.checkpoint["current_step"] == "HANDOFF_FORM_CHANGED"
    assert browser.submit_calls == 0


def test_ai_fills_address_fields_from_local_author_data():
    data = replace(
        registration_data(),
        profile={
            "given_name": "Ada",
            "family_name": "Lovelace",
            "address_line1": "Synthetic Street 1",
            "address_line2": "Synthetic District",
            "city": "Synthetic City",
            "region": "Synthetic Region",
            "postal_code": "000000",
            "country_code": "CN",
        },
    )
    model = RecordingModel(
        actions=[
            {"kind": "fill", "field_key": "address_line1", "labels": ["ADDRESS_11"]},
            {"kind": "fill", "field_key": "address_line2", "labels": ["Address:"]},
            {"kind": "fill", "field_key": "city", "labels": ["City:"]},
            {"kind": "fill", "field_key": "postal_code", "labels": ["Postal Code:"]},
            {"kind": "select", "field_key": "country_code", "option": "China", "labels": ["Country/Region"]},
            {"kind": "handoff", "reason": "FORM_CHANGED"},
        ]
    )
    browser = SafetyBrowser()

    result = AIRegistrationAdapter(model=model).execute(
        data, browser, lambda value: None
    )

    assert ("ADDRESS_11", "Synthetic Street 1") in browser.filled
    assert ("Address:", "Synthetic District") in browser.filled
    assert ("City:", "Synthetic City") in browser.filled
    assert ("Postal Code:", "000000") in browser.filled
    assert ("Country/Region", "China") in browser.filled
    assert result.checkpoint["current_step"] == "HANDOFF_FORM_CHANGED"


def test_ai_hands_off_data_incomplete_when_author_address_is_missing():
    model = RecordingModel(
        actions=[
            {"kind": "fill", "field_key": "address_line1", "labels": ["ADDRESS_11"]}
        ]
    )
    browser = SafetyBrowser()

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert result.checkpoint["current_step"] == "HANDOFF_DATA_INCOMPLETE"
    assert browser.filled == []


def test_ai_navigation_intent_after_credentials_advances_to_next_step():
    data = replace(
        registration_data(),
        profile={
            "given_name": "Ada",
            "family_name": "Lovelace",
            "address_line1": "Synthetic Street 1",
        },
    )
    model = RecordingModel(
        actions=[
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "click", "intent": "continue", "labels": ["Next"]},
            {"kind": "fill", "field_key": "address_line1", "labels": ["Address:"]},
            {"kind": "click", "labels": ["Register"]},
            {"kind": "finish", "success_marker": "Account created"},
        ]
    )
    browser = SafetyBrowser(
        account_id="account-multi-step",
        success_markers={"Account created"},
    )
    checkpoints = []

    result = AIRegistrationAdapter(model=model).execute(
        data, browser, checkpoints.append
    )

    assert result.status == "REGISTERED"
    assert ("Address:", "Synthetic Street 1") in browser.filled
    assert browser.submit_calls == 2
    assert any(
        item.get("last_external_action") == "SUBMITTING"
        for item in checkpoints
    )


def test_ai_hands_off_terms_when_required_consent_checkbox_is_unchecked():
    class ConsentBrowser(SafetyBrowser):
        def observe(self, *, sensitive_values=()):
            payload = super().observe(sensitive_values=sensitive_values)
            payload["signals"] = {
                "consent_acknowledgement_required": True,
            }
            return payload

    model = RecordingModel(
        actions=[
            {"kind": "click", "intent": "finish", "labels": ["finish"]}
        ]
    )
    browser = ConsentBrowser()

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert result.checkpoint["current_step"] == "HANDOFF_TERMS_NOT_AUTHORIZED"
    assert result.checkpoint.get("browser_handoff_id")
    assert model.observations == []
    assert browser.submit_calls == 0


def test_executor_retains_browser_for_retryable_failure_and_reuses_on_retry():
    from app.workers.registration_worker import RegistrationExecutionError

    class RetryableAdapter:
        def __init__(self):
            self.execute_calls = 0
            self.resume_calls = 0

        def execute(self, data, browser, checkpoint):
            self.execute_calls += 1
            raise RegistrationAutomationError(
                "AI_UNAVAILABLE", "temporary", retryable=True
            )

        def resume(self, data, browser, checkpoint):
            self.resume_calls += 1
            return RegistrationReceipt(
                "REGISTERED",
                {"external_evidence_ref": "reused-browser-account"},
            )

    browser = SafetyBrowser()
    checkpoints = []
    executor, task, session = _executor(browser, RetryableAdapter(), RecordingModel([]))

    with pytest.raises(RegistrationExecutionError) as caught:
        executor.execute(task, session, checkpoints.append)

    assert caught.value.retryable is True
    assert browser.closed is False
    handoff_ids = [
        item["browser_handoff_id"]
        for item in checkpoints
        if item.get("browser_handoff_id")
    ]
    assert len(handoff_ids) == 1

    task.browser_handoff_id = handoff_ids[0]
    result = executor.execute(task, session, checkpoints.append)

    assert result.status == "REGISTERED"
    assert browser.closed is True


def test_executor_retry_limit_manual_review_keeps_browser_for_resume():
    from app.workers.registration_worker import RegistrationExecutionError

    class RetryableAdapter:
        def execute(self, data, browser, checkpoint):
            raise RegistrationAutomationError(
                "AI_UNAVAILABLE", "temporary", retryable=True
            )

        def resume(self, data, browser, checkpoint):
            raise AssertionError("resume not expected yet")

    browser = SafetyBrowser()
    checkpoints = []
    executor, task, session = _executor(browser, RetryableAdapter(), RecordingModel([]))

    with pytest.raises(RegistrationExecutionError):
        executor.execute(task, session, checkpoints.append)

    handoff_id = next(
        item["browser_handoff_id"]
        for item in checkpoints
        if item.get("browser_handoff_id")
    )
    assert browser.closed is False
    assert executor._handoffs[handoff_id][0] is browser


def test_ai_treats_finish_intent_after_prefill_as_external_submission():
    class PrefilledBrowser(SafetyBrowser):
        def observe(self, *, sensitive_values=()):
            payload = super().observe(sensitive_values=sensitive_values)
            for control in payload["controls"]:
                control["filled"] = True
            return payload

    model = RecordingModel(
        actions=[
            {"kind": "click", "intent": "finish", "labels": ["finish"]},
            {"kind": "finish", "success_marker": "Account created"},
        ]
    )
    browser = PrefilledBrowser(
        account_id="account-finished",
        success_markers={"Account created"},
    )
    checkpoints = []

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, checkpoints.append
    )

    assert result.status == "REGISTERED"
    assert browser.submit_calls == 1
    assert any(
        item.get("last_external_action") == "SUBMITTING"
        for item in checkpoints
    )


def test_executor_returns_session_expired_when_retained_browser_was_closed():
    class ClosedBrowser(SafetyBrowser):
        def is_closed(self):
            return True

    class NeverResumeAdapter:
        def execute(self, data, browser, checkpoint):
            raise AssertionError("execute must not run")

        def resume(self, data, browser, checkpoint):
            raise AssertionError("resume must not run on a closed browser")

    executor, task, session = _executor(
        ClosedBrowser(), NeverResumeAdapter(), RecordingModel([])
    )
    executor._handoffs["handoff-closed"] = (executor.browser_factory(), None)
    task.browser_handoff_id = "handoff-closed"

    result = executor.execute(task, session, lambda value: None)

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert result.checkpoint["current_step"] == "HANDOFF_SESSION_EXPIRED"
    assert "handoff-closed" not in executor._handoffs


def test_ai_treats_continue_click_on_filled_password_page_as_submission():
    class PrefilledFormBrowser(SafetyBrowser):
        def observe(self, *, sensitive_values=()):
            payload = super().observe(sensitive_values=sensitive_values)
            payload["controls"] = [
                {
                    "label": "Password *",
                    "input_type": "password",
                    "required": True,
                    "checked": False,
                    "filled": True,
                }
            ]
            payload["buttons"] = ["Continue >>"]
            return payload

    model = RecordingModel(
        actions=[
            {"kind": "click", "intent": "continue", "labels": ["Continue >>"]},
            {"kind": "finish", "success_marker": "Account created"},
        ]
    )
    browser = PrefilledFormBrowser(
        account_id="account-em",
        success_markers={"Account created"},
    )
    checkpoints = []

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, checkpoints.append
    )

    assert result.status == "REGISTERED"
    assert browser.submit_calls == 1
    assert any(
        item.get("last_external_action") == "SUBMITTING"
        for item in checkpoints
    )


def test_ai_hands_off_terms_when_post_submit_page_requires_consent():
    class PostSubmitConsentBrowser(SafetyBrowser):
        def observe(self, *, sensitive_values=()):
            payload = super().observe(sensitive_values=sensitive_values)
            payload["signals"] = {
                "consent_acknowledgement_required": True,
            }
            return payload

    model = RecordingModel(actions=[])
    browser = PostSubmitConsentBrowser(account_id=None)
    data = replace(
        registration_data(),
        checkpoint={
            "phase": "SUBMITTED",
            "submitted_at": "2026-12-20T10:00:00+00:00",
            "last_external_action": "SUBMITTING",
        },
    )

    result = AIRegistrationAdapter(model=model).execute(
        data, browser, lambda value: None
    )

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert result.checkpoint["current_step"] == "HANDOFF_TERMS_NOT_AUTHORIZED"
    assert result.checkpoint.get("browser_handoff_id")
    assert model.observations == []


def test_ai_allows_post_submit_ok_dialog_click():
    class DialogBrowser(SafetyBrowser):
        def observe(self, *, sensitive_values=()):
            payload = super().observe(sensitive_values=sensitive_values)
            payload["buttons"] = (
                ["Continue >>", "OK", "Cancel"]
                if self.submit_calls == 0
                else ["Continue >>", "<< Previous Page"]
            )
            return payload

        def registration_account_id(self, success_marker=None):
            return "account-em" if self.submit_calls >= 2 else None

    model = RecordingModel(
        actions=[
            {"kind": "click", "intent": "continue", "labels": ["OK"]},
            {"kind": "click", "intent": "continue", "labels": ["Continue >>"]},
        ]
    )
    browser = DialogBrowser()
    data = replace(
        registration_data(),
        checkpoint={
            "phase": "SUBMITTED",
            "submitted_at": "2026-12-20T10:00:00+00:00",
            "last_external_action": "SUBMITTING",
        },
    )

    result = AIRegistrationAdapter(model=model).execute(
        data, browser, lambda value: None
    )

    assert result.status == "REGISTERED"
    assert browser.submit_calls == 2


def test_executor_closes_stale_handoff_browser_when_task_restarts():
    class RegisteredAdapter:
        def execute(self, data, browser, checkpoint):
            return RegistrationReceipt(
                "REGISTERED", {"external_evidence_ref": "fresh-browser"}
            )

        def resume(self, data, browser, checkpoint):
            raise AssertionError("fresh run must not resume")

    stale = SafetyBrowser()
    fresh = SafetyBrowser()
    executor, task, session = _executor(
        fresh, RegisteredAdapter(), RecordingModel([])
    )
    executor._handoffs["stale-handoff"] = (stale, None)
    executor._handoff_tasks["stale-handoff"] = str(task.id)
    task.browser_handoff_id = None

    result = executor.execute(task, session, lambda value: None)

    assert result.status == "REGISTERED"
    assert stale.closed is True
    assert "stale-handoff" not in executor._handoffs


def test_ai_auto_accepts_terms_when_authorized():
    class AutoConsentBrowser(SafetyBrowser):
        def __init__(self):
            super().__init__(account_id=None)
            self.consent_checked = False

        def observe(self, *, sensitive_values=()):
            payload = super().observe(sensitive_values=sensitive_values)
            payload["controls"] = [
                {
                    "label": "I acknowledge the privacy policy",
                    "input_type": "checkbox",
                    "required": True,
                    "checked": self.consent_checked,
                    "filled": self.consent_checked,
                    "disabled": False,
                    "frame_path": "",
                }
            ]
            payload["signals"] = {
                "consent_acknowledgement_required": not self.consent_checked,
            }
            return payload

        def check(self, labels, frame_path=""):
            self.consent_checked = True
            self.events.append(f"check:{labels[0]}")

    browser = AutoConsentBrowser()
    model = RecordingModel(
        actions=[{"kind": "handoff", "reason": "DATA_INCOMPLETE"}]
    )
    checkpoints = []

    result = AIRegistrationAdapter(
        model=model, terms_authorized=True
    ).execute(registration_data(), browser, checkpoints.append)

    assert browser.consent_checked is True
    assert any(event.startswith("check:") for event in browser.events)
    assert result.checkpoint["current_step"] == "HANDOFF_DATA_INCOMPLETE"


def test_post_submit_auto_accepts_consent_and_clicks_continue():
    class ConfirmPageBrowser(SafetyBrowser):
        def __init__(self):
            super().__init__(account_id=None)
            self.consent_checked = False
            self.clicked = []

        def observe(self, *, sensitive_values=()):
            payload = super().observe(sensitive_values=sensitive_values)
            payload["controls"] = [
                {
                    "label": "I acknowledge the privacy policy",
                    "input_type": "checkbox",
                    "required": True,
                    "checked": self.consent_checked,
                    "filled": self.consent_checked,
                    "disabled": False,
                    "frame_path": "content",
                }
            ]
            payload["buttons"] = ["Continue >>", "<< Previous Page"]
            payload["signals"] = {
                "consent_acknowledgement_required": not self.consent_checked,
            }
            return payload

        def check(self, labels, frame_path=""):
            self.consent_checked = True
            self.events.append("check-consent")

        def click(self, labels, frame_path=""):
            self.clicked.append((labels[0], frame_path))
            self.submit_calls += 1
            self.events.append("click-continue")

        def registration_account_id(self, success_marker=None):
            return "em-account" if self.submit_calls >= 1 else None

    browser = ConfirmPageBrowser()
    data = replace(
        registration_data(),
        checkpoint={
            "phase": "SUBMITTED",
            "submitted_at": "2026-12-20T12:00:00+00:00",
            "last_external_action": "SUBMITTING",
        },
    )

    result = AIRegistrationAdapter(
        model=RecordingModel(actions=[]),
        terms_authorized=True,
    ).execute(data, browser, lambda value: None)

    assert result.status == "REGISTERED"
    assert browser.consent_checked is True
    assert [label for label, _ in browser.clicked] == ["Continue >>"]
