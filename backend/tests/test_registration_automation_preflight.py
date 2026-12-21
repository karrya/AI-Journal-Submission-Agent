from types import SimpleNamespace

import pytest

from app.automation.registration_preflight import RegistrationAdapterRegistry, RegistrationPreflight
from app.automation.registration_contracts import RegistrationAutomationError
from app.crawlers.url_security import UrlSecurityError


class FakeUrlChecker:
    def __init__(self, *, allowed: bool):
        self.allowed = allowed
        self.calls = []

    def assert_allowed(self, url: str) -> None:
        self.calls.append(url)
        if not self.allowed:
            raise UrlSecurityError("robots 规则禁止访问该路径")


def portal(**overrides):
    values = {
        "final_url": "https://wiley.atyponrex.com/journal/APEC",
        "normalized_host": "wiley.atyponrex.com",
        "adapter_code": "TEST_ADAPTER",
        "adapter_version": "1.0.0",
        "adapter_allowed_domains": ["wiley.atyponrex.com"],
        "platform_code": "WILEY_RESEARCH_EXCHANGE",
    }
    return SimpleNamespace(**(values | overrides))


def test_apec_returns_manual_handoff_without_opening_browser():
    registry = RegistrationAdapterRegistry()
    registry.register("TEST_ADAPTER", "1.0.0", object())
    checker = FakeUrlChecker(allowed=False)
    preflight = RegistrationPreflight(adapters=registry, url_checker=checker)

    result = preflight.evaluate(portal())

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert result.checkpoint["current_step"] == "HANDOFF_ROBOTS"
    assert result.checkpoint["manual_url"] == portal().final_url
    assert checker.calls == [portal().final_url]


def test_generic_ai_portal_relaxes_robots_after_url_policy_check():
    class RobotsChecker:
        def __init__(self):
            self.calls = []

        def assert_allowed(self, url, *, respect_robots=True):
            self.calls.append((url, respect_robots))
            if respect_robots:
                raise UrlSecurityError("robots 规则禁止访问该路径")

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
    checker = RobotsChecker()
    ai = FakeAI()
    preflight = RegistrationPreflight(
        adapters=RegistrationAdapterRegistry(),
        url_checker=checker,
        ai_adapter=ai,
        ai_enabled=False,
        generic_ai_enabled=True,
    )

    assert preflight.evaluate(portal) is ai
    assert checker.calls == [(portal.final_url, True), (portal.final_url, False)]


def test_generic_ai_portal_blocks_when_url_security_fails_without_robots():
    class BlockedChecker:
        def assert_allowed(self, url, *, respect_robots=True):
            raise UrlSecurityError("目标地址属于禁止访问的网络范围")

    portal = SimpleNamespace(
        final_url="https://register.example.com/start",
        normalized_host="register.example.com",
        adapter_allowed_domains=[],
        adapter_code=None,
        adapter_version=None,
        adapter_support_status=None,
        automation_mode="GENERIC_AI",
        support_status="TESTING",
        trust_domain_set=["example.com"],
    )
    preflight = RegistrationPreflight(
        adapters=RegistrationAdapterRegistry(),
        url_checker=BlockedChecker(),
        ai_adapter=FakeAI(),
        ai_enabled=False,
        generic_ai_enabled=True,
    )

    result = preflight.evaluate(portal)
    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert result.checkpoint["current_step"] == "HANDOFF_ROBOTS"


def test_missing_adapter_cannot_be_fabricated():
    with pytest.raises(RegistrationAutomationError) as error:
        RegistrationAdapterRegistry().get("WILEY_RESEARCH_EXCHANGE", "1.0.0")

    assert error.value.code == "ADAPTER_NOT_REGISTERED"


def test_allowed_target_returns_exact_registered_adapter():
    adapter = object()
    registry = RegistrationAdapterRegistry()
    registry.register("TEST_ADAPTER", "1.0.0", adapter)
    checker = FakeUrlChecker(allowed=True)
    preflight = RegistrationPreflight(adapters=registry, url_checker=checker)

    assert preflight.evaluate(portal()) is adapter
    assert checker.calls == [portal().final_url]


class FakeChecker:
    def assert_allowed(self, url):
        return None


class FakeAI:
    def execute(self, data, browser, checkpoint):
        raise AssertionError("not executed in this test")

    def resume(self, data, browser, checkpoint):
        raise AssertionError("not executed in this test")


def test_generic_portal_uses_ai_adapter_when_enabled():
    portal = SimpleNamespace(
        final_url="https://register.example.com/start",
        normalized_host="register.example.com",
        adapter_allowed_domains=[],
        adapter_code=None,
        adapter_version=None,
        adapter_support_status=None,
        automation_mode="GENERIC_AI",
        support_status="TESTING",
        trust_domain_set=["example.com"],
    )
    ai = FakeAI()
    preflight = RegistrationPreflight(
        adapters=RegistrationAdapterRegistry(),
        url_checker=FakeChecker(),
        ai_adapter=ai,
        ai_enabled=False,
        generic_ai_enabled=True,
    )

    assert preflight.evaluate(portal) is ai


def test_manual_only_portal_falls_back_to_ai_when_enabled():
    legacy_portal = SimpleNamespace(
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
    ai = FakeAI()
    enabled = RegistrationPreflight(
        adapters=RegistrationAdapterRegistry(),
        url_checker=FakeChecker(),
        ai_adapter=ai,
        ai_enabled=False,
        generic_ai_enabled=True,
    )

    assert enabled.evaluate(legacy_portal) is ai

    disabled = RegistrationPreflight(
        adapters=RegistrationAdapterRegistry(),
        url_checker=FakeChecker(),
        ai_adapter=ai,
        ai_enabled=False,
        generic_ai_enabled=False,
    )
    with pytest.raises(RegistrationAutomationError) as caught:
        disabled.evaluate(legacy_portal)
    assert caught.value.code == "ADAPTER_NOT_REGISTERED"


def test_adapter_portal_does_not_use_generic_trust_domain():
    portal = SimpleNamespace(
        final_url="https://auth.example.com/start",
        normalized_host="auth.example.com",
        adapter_allowed_domains=["register.example.com"],
        adapter_code="TEST_ADAPTER",
        adapter_version="1.0.0",
        adapter_support_status="SUPPORTED",
        automation_mode="ADAPTER",
        support_status="SUPPORTED",
        trust_domain_set=["example.com"],
    )
    registry = RegistrationAdapterRegistry()
    registry.register("TEST_ADAPTER", "1.0.0", object())
    preflight = RegistrationPreflight(adapters=registry, url_checker=FakeChecker())

    with pytest.raises(RegistrationAutomationError) as caught:
        preflight.evaluate(portal)
    assert caught.value.code == "PLATFORM_DOMAIN_NOT_ALLOWED"


def test_generic_portal_is_rejected_when_generic_ai_disabled():
    portal = SimpleNamespace(
        final_url="https://register.example.com/start",
        normalized_host="register.example.com",
        adapter_allowed_domains=[],
        adapter_code=None,
        adapter_version=None,
        adapter_support_status=None,
        automation_mode="GENERIC_AI",
        support_status="TESTING",
        trust_domain_set=["example.com"],
    )
    preflight = RegistrationPreflight(
        adapters=RegistrationAdapterRegistry(),
        url_checker=FakeChecker(),
        ai_adapter=FakeAI(),
        ai_enabled=False,
        generic_ai_enabled=False,
    )

    with pytest.raises(RegistrationAutomationError) as caught:
        preflight.evaluate(portal)
    assert caught.value.code == "GENERIC_AI_DISABLED"
