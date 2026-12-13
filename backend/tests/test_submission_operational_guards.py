from types import SimpleNamespace

import pytest

from app.automation.adapters import AdapterExecutionError
from app.automation.registry import AdapterRegistry
from app.core.config import get_settings
from app.services.credentials import MacOSKeychainCredentialStore
from app.workers.run_submission_worker import (
    build_submission_worker_from_settings,
    validate_submission_portal,
)
from test_editorial_manager_adapter import adapter_config


def portal(**overrides):
    values = {
        "platform_code": "EDITORIAL_MANAGER",
        "adapter_code": "EDITORIAL_MANAGER",
        "adapter_version": "1.0.0",
        "support_status": "SUPPORTED",
        "adapter_support_status": "SUPPORTED",
        "verification_status": "VERIFIED",
        "adapter_capability_config": adapter_config(),
        "adapter_allowed_domains": ["editorialmanager.example"],
        "normalized_host": "editorialmanager.example",
        "final_url": "https://editorialmanager.example/submit",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_submission_automation_is_disabled_by_default(monkeypatch):
    for name in (
        "SUBMISSION_EM_AUTOMATION_ENABLED",
        "SUBMISSION_AUTOMATION_ALLOW_LOOPBACK",
        "SUBMISSION_WORKER_POLL_INTERVAL",
        "SUBMISSION_WORKER_MAX_CONCURRENCY",
    ):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.submission_em_automation_enabled is False
    assert settings.submission_automation_allow_loopback is False
    assert settings.submission_worker_poll_interval == 2.0
    assert settings.submission_worker_max_concurrency == 1
    assert settings.submission_keychain_service == "academic-submission-agent"


def test_worker_refuses_non_test_loopback_policy(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("SUBMISSION_AUTOMATION_ALLOW_LOOPBACK", "true")
    get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="loopback"):
        build_submission_worker_from_settings()


def test_worker_requires_available_keychain_before_execution(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("SUBMISSION_AUTOMATION_ALLOW_LOOPBACK", "false")
    monkeypatch.setattr(
        "app.workers.run_submission_worker.keyring.get_keyring",
        lambda: (_ for _ in ()).throw(RuntimeError("backend unavailable")),
    )
    get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="Keychain"):
        build_submission_worker_from_settings(engine=object())


def test_builder_preserves_default_disabled_adapter(monkeypatch):
    monkeypatch.setenv("SUBMISSION_EM_AUTOMATION_ENABLED", "false")
    monkeypatch.setattr("app.workers.run_submission_worker.keyring.get_keyring", lambda: object())
    monkeypatch.setattr(
        "app.workers.run_submission_worker.validate_operational_portals",
        lambda engine: None,
    )
    get_settings.cache_clear()
    worker = build_submission_worker_from_settings(engine=object(), worker_id="test-worker")
    assert worker.worker_id == "test-worker"
    assert worker.adapter_registry.enabled is False
    assert worker.credentials.service == "academic-submission-agent"


def test_live_adapter_requires_verified_supported_portal():
    unsupported = portal(verification_status="UNVERIFIED")
    with pytest.raises(AdapterExecutionError) as caught:
        AdapterRegistry.from_portal(unsupported, enabled=True).get(
            "EDITORIAL_MANAGER", "1.0.0"
        )
    assert caught.value.code == "ADAPTER_UNSUPPORTED"


def test_portal_contract_rejects_unapproved_host():
    with pytest.raises(RuntimeError, match="domain"):
        validate_submission_portal(
            portal(
                final_url="https://unapproved.example/submit",
                normalized_host="unapproved.example",
            )
        )


def test_portal_contract_rejects_adapter_version_mismatch():
    config = adapter_config()
    config["adapter_version"] = "2.0.0"
    with pytest.raises(RuntimeError, match="version"):
        validate_submission_portal(portal(adapter_capability_config=config))


def test_api_and_worker_share_the_default_keychain_namespace(
    monkeypatch, tmp_path
):
    get_settings.cache_clear()
    api_store = MacOSKeychainCredentialStore(storage_root=tmp_path)
    reference = api_store.put(
        login_name="author@example.test", secret="cross-process-test-secret"
    )
    monkeypatch.setattr(
        "app.workers.run_submission_worker.keyring.get_keyring", lambda: object()
    )
    monkeypatch.setattr(
        "app.workers.run_submission_worker.validate_operational_portals",
        lambda engine: None,
    )

    worker = build_submission_worker_from_settings(engine=object(), worker_id="reader")

    assert worker.credentials.get(reference) == "cross-process-test-secret"
