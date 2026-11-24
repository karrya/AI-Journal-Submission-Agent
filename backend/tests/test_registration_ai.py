import json
from types import SimpleNamespace

import httpx
import pytest

from app.automation.registration_ai import AIRegistrationAdapter
from app.automation.registration_browser import VisibleRegistrationBrowser
from app.automation.registration_contracts import (
    RegistrationAutomationError,
    RegistrationReceipt,
)
from app.automation.registration_executor import RegistrationAutomationExecutor
from app.automation.registration_model import RegistrationModelClient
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
    assert browser.events == []


def test_ai_invalid_json_does_not_execute_browser_action():
    class InvalidModel:
        def propose(self, observation):
            return {"kind": "invalid"}

    browser = SafetyBrowser()
    result = AIRegistrationAdapter(model=InvalidModel()).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert browser.events == []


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
    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.checkpoint["current_step"] == f"HANDOFF_{challenge}"
    assert model.observations == []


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

    def resume(self, data, browser, checkpoint):
        return self.execute(data, browser, checkpoint)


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
    assert browser.events == []
    assert model.observations == []


def test_visible_browser_observation_redacts_and_drops_query_fragment():
    browser = VisibleRegistrationBrowser(allowed_hosts=("register.example",))

    class Page:
        url = "https://register.example/form?token=synthetic-login#secret"

        def evaluate(self, script):
            return {
                "controls": [
                    {"label": "Email classified-secret", "required": True}
                ],
                "buttons": ["Register"],
                "errors": ["synthetic-login rejected"],
            }

    browser._page = Page()
    observation = browser.observe(
        sensitive_values=("synthetic-login", "classified-secret")
    )
    dumped = json.dumps(observation)

    assert "synthetic-login" not in dumped
    assert "classified-secret" not in dumped
    assert observation["url"] == "https://register.example/form"
