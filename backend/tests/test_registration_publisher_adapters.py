from types import SimpleNamespace

import pytest

from app.automation.registration_adapters import LabelFormRegistrationAdapter
from app.automation.registration_contracts import (
    RegistrationAutomationError,
    RegistrationData,
    RegistrationFieldMapping,
    RegistrationReceipt,
)
from app.automation.registration_executor import RegistrationAutomationExecutor
from app.automation.registration_preflight import (
    RegistrationAdapterRegistry,
    RegistrationPreflight,
)


class Allow:
    def assert_allowed(self, url):
        return None


def portal(**overrides):
    values = {
        "final_url": "https://register.example/start",
        "normalized_host": "register.example",
        "adapter_allowed_domains": ["register.example"],
        "adapter_code": "LABEL_FORM",
        "adapter_version": "1.0.0",
        "support_status": "SUPPORTED",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_publisher_mapping_overrides_shared_labels_without_duplicating_adapter():
    shared = RegistrationFieldMapping()
    elsevier = shared.with_overrides(
        register_labels=("Create account", "Register now")
    )

    assert shared.register_labels == ("Register", "Create Account")
    assert elsevier.register_labels == ("Create account", "Register now")
    assert elsevier.email_labels == shared.email_labels


def test_unknown_publisher_uses_shared_adapter_and_missing_adapter_uses_ai():
    registry = RegistrationAdapterRegistry()
    shared = LabelFormRegistrationAdapter()
    ai = object()
    registry.register("LABEL_FORM", "1.0.0", shared)

    assert registry.get("LABEL_FORM", "1.0.0", publisher_code="UNKNOWN") is shared
    assert registry.get_or_ai("UNKNOWN", "1.0.0", ai_adapter=ai) is ai


def test_registry_prefers_publisher_override_then_shared_adapter():
    registry = RegistrationAdapterRegistry()
    shared = LabelFormRegistrationAdapter()
    override = LabelFormRegistrationAdapter(
        mapping=RegistrationFieldMapping(register_labels=("Create account",))
    )
    registry.register("LABEL_FORM", "1.0.0", shared)
    registry.register("LABEL_FORM", "1.0.0", override, publisher_code="ELSEVIER")

    assert registry.get("LABEL_FORM", "1.0.0", publisher_code="ELSEVIER") is override
    assert registry.get("LABEL_FORM", "1.0.0", publisher_code="OTHER") is shared
    assert registry.get("LABEL_FORM", "1.0.0") is shared


def test_registry_rejects_non_mapping_publisher_override():
    registry = RegistrationAdapterRegistry()

    with pytest.raises(ValueError):
        registry.register(
            "LABEL_FORM", "1.0.0", object(), publisher_code="ELSEVIER"
        )


def test_preflight_falls_back_from_publisher_to_shared_to_ai():
    registry = RegistrationAdapterRegistry()
    shared = LabelFormRegistrationAdapter()
    override = LabelFormRegistrationAdapter(
        mapping=RegistrationFieldMapping(register_labels=("Register now",))
    )
    ai = object()
    registry.register("LABEL_FORM", "1.0.0", shared)
    registry.register("LABEL_FORM", "1.0.0", override, publisher_code="ELSEVIER")
    enabled = RegistrationPreflight(
        adapters=registry, url_checker=Allow(), ai_adapter=ai, ai_enabled=True
    )

    assert enabled.evaluate(portal(), publisher_code="ELSEVIER") is override
    assert enabled.evaluate(portal(), publisher_code="OTHER") is shared

    missing = RegistrationPreflight(
        adapters=RegistrationAdapterRegistry(),
        url_checker=Allow(),
        ai_adapter=ai,
        ai_enabled=True,
    )
    assert missing.evaluate(portal(adapter_code="MISSING")) is ai

    disabled = RegistrationPreflight(
        adapters=RegistrationAdapterRegistry(),
        url_checker=Allow(),
        ai_adapter=ai,
        ai_enabled=False,
    )
    with pytest.raises(RegistrationAutomationError) as caught:
        disabled.evaluate(portal(adapter_code="MISSING"))
    assert caught.value.code == "ADAPTER_NOT_REGISTERED"


def test_get_or_ai_does_not_swallow_other_errors():
    registry = RegistrationAdapterRegistry()

    def explode(code, version, *, publisher_code=None):
        raise RegistrationAutomationError("PLATFORM_DOMAIN_NOT_ALLOWED", "blocked")

    registry.get = explode
    with pytest.raises(RegistrationAutomationError) as caught:
        registry.get_or_ai("BROKEN", "1.0.0", ai_adapter=object())
    assert caught.value.code == "PLATFORM_DOMAIN_NOT_ALLOWED"


def test_executor_passes_publisher_code_to_preflight():
    seen = {}

    class RecordingPreflight:
        def evaluate(self, requested_portal, publisher_code=None):
            seen["publisher_code"] = publisher_code
            return RegistrationReceipt(
                "NEEDS_MANUAL_REVIEW",
                {"current_step": "HANDOFF_TEST", "browser_handoff_id": "handoff-test"},
            )

    data = RegistrationData(
        task_id="task-publisher",
        login_name="synthetic-login",
        secret="classified-secret",
        profile={"given_name": "Ada", "family_name": "Lovelace"},
        portal_url="https://register.example/start",
        allowed_hosts=("register.example",),
        adapter_code="LABEL_FORM",
        adapter_version="1.0.0",
        publisher_code="ELSEVIER",
    )
    executor = RegistrationAutomationExecutor(
        preflight=RecordingPreflight(),
        provider=SimpleNamespace(load=lambda task, session: data),
        adapters=SimpleNamespace(),
    )
    task = SimpleNamespace(
        id="task-publisher",
        portal_id="portal-1",
        current_step=None,
        browser_handoff_id=None,
    )
    session = SimpleNamespace(
        get=lambda model, key: SimpleNamespace(final_url="https://register.example/start")
    )

    result = executor.execute(task, session, lambda value: None)

    assert seen["publisher_code"] == "ELSEVIER"
    assert result.status == "NEEDS_MANUAL_REVIEW"
