import pytest
from types import SimpleNamespace

from app.core.config import Settings
from app.workers.run_registration_worker import ensure_registration_policy


def test_generic_registration_flags_default_safe(monkeypatch):
    for key in (
        "REGISTRATION_GENERIC_AI_ENABLED",
        "REGISTRATION_RESPECT_ROBOTS",
        "REGISTRATION_TRUST_EXPANSION_REQUIRES_APPROVAL",
        "REGISTRATION_BROWSER_LOCALE",
        "REGISTRATION_BROWSER_TIMEZONE",
        "REGISTRATION_PROXY_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    settings = Settings(_env_file=None)
    assert settings.registration_generic_ai_enabled is False
    assert settings.registration_respect_robots is True
    assert settings.registration_trust_expansion_requires_approval is True
    assert settings.registration_browser_locale == "en-US"
    assert settings.registration_browser_timezone is None
    assert settings.registration_proxy_url is None


def test_challenge_waiter_defaults(monkeypatch):
    monkeypatch.delenv("REGISTRATION_CHALLENGE_POLL_SECONDS", raising=False)
    monkeypatch.delenv("REGISTRATION_CHALLENGE_TIMEOUT_SECONDS", raising=False)
    settings = Settings(_env_file=None)

    assert settings.registration_challenge_poll_seconds == 2.0
    assert settings.registration_challenge_timeout_seconds == 1800


def test_registration_model_wait_time_has_generous_defaults(monkeypatch):
    monkeypatch.delenv("AI_REGISTRATION_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("REGISTRATION_MODEL_TIMEOUT_SECONDS", raising=False)
    settings = Settings(_env_file=None)

    assert settings.registration_model_timeout_seconds == 180.0
    assert settings.ai_registration_timeout_seconds == 480


def test_worker_rejects_disabled_robots_policy():
    with pytest.raises(RuntimeError):
        ensure_registration_policy(
            SimpleNamespace(registration_respect_robots=False)
        )
