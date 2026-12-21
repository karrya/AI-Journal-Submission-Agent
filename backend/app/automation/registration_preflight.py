from urllib.parse import urlsplit

from app.automation.registration_contracts import (
    RegistrationAdapter,
    RegistrationAutomationError,
    registration_handoff,
)
from app.automation.registration_adapters import LabelFormRegistrationAdapter
from app.automation.trust_domains import host_allowed
from app.crawlers.url_security import UrlSecurityError


class RegistrationAdapterRegistry:
    def __init__(self):
        self._adapters = {}

    def register(
        self,
        code: str,
        version: str,
        adapter: RegistrationAdapter,
        *,
        publisher_code: str | None = None,
    ) -> None:
        if publisher_code is not None and not isinstance(
            adapter, LabelFormRegistrationAdapter
        ):
            raise ValueError(
                "出版社覆盖只能使用标签表单适配器和字段映射"
            )
        self._adapters[(code, version, publisher_code)] = adapter

    def get(
        self, code: str, version: str, *, publisher_code: str | None = None
    ) -> RegistrationAdapter:
        if publisher_code is not None:
            specific = self._adapters.get((code, version, publisher_code))
            if specific is not None:
                return specific
        try:
            return self._adapters[(code, version, None)]
        except KeyError:
            raise RegistrationAutomationError(
                "ADAPTER_NOT_REGISTERED", "平台适配器尚未注册"
            ) from None

    def get_or_ai(
        self,
        code: str,
        version: str,
        *,
        publisher_code: str | None = None,
        ai_adapter=None,
    ):
        try:
            return self.get(code, version, publisher_code=publisher_code)
        except RegistrationAutomationError as error:
            if error.code != "ADAPTER_NOT_REGISTERED" or ai_adapter is None:
                raise
            return ai_adapter


class RegistrationPreflight:
    def __init__(
        self,
        *,
        adapters,
        url_checker,
        ai_adapter=None,
        ai_enabled=False,
        generic_ai_enabled=False,
    ):
        self.adapters = adapters
        self.url_checker = url_checker
        self.ai_adapter = ai_adapter
        self.ai_enabled = ai_enabled
        self.generic_ai_enabled = generic_ai_enabled

    def evaluate(self, portal, publisher_code: str | None = None):
        if (
            getattr(portal, "automation_mode", None) == "MANUAL_ONLY"
            and self.generic_ai_enabled
            and self.ai_adapter is not None
        ):
            adapter = self.ai_adapter
        elif getattr(portal, "automation_mode", None) == "GENERIC_AI":
            if not self.generic_ai_enabled or self.ai_adapter is None:
                raise RegistrationAutomationError(
                    "GENERIC_AI_DISABLED", "通用 AI 注册未启用"
                )
            adapter = self.ai_adapter
        else:
            ai_adapter = (
                self.ai_adapter
                if self.ai_enabled and portal.support_status == "SUPPORTED"
                else None
            )
            adapter = self.adapters.get_or_ai(
                portal.adapter_code,
                portal.adapter_version,
                publisher_code=publisher_code,
                ai_adapter=ai_adapter,
            )
        try:
            parsed = urlsplit(portal.final_url)
            host = (parsed.hostname or "").lower().rstrip(".")
            port = parsed.port
        except ValueError:
            raise RegistrationAutomationError(
                "PLATFORM_DOMAIN_NOT_ALLOWED", "目标入口 URL 或端口不受信任"
            ) from None
        trust_domains = (
            tuple(getattr(portal, "trust_domain_set", None) or ())
            if getattr(portal, "automation_mode", None) == "GENERIC_AI"
            else ()
        )
        allowed_hosts = {
            str(domain).lower().rstrip(".")
            for domain in (portal.adapter_allowed_domains or [])
        }
        host_ok = (
            host_allowed(host, trust_domains)
            if trust_domains
            else host in allowed_hosts
        )
        if (
            parsed.scheme.lower() != "https"
            or port not in {None, 443}
            or not host
            or host != (portal.normalized_host or "").lower().rstrip(".")
            or not host_ok
        ):
            raise RegistrationAutomationError(
                "PLATFORM_DOMAIN_NOT_ALLOWED", "目标域名不在适配器白名单"
            )
        try:
            self.url_checker.assert_allowed(portal.final_url)
        except UrlSecurityError as exc:
            if adapter is not self.ai_adapter or "robots" not in str(exc):
                return registration_handoff("HANDOFF_ROBOTS", portal.final_url)
            try:
                self.url_checker.assert_allowed(
                    portal.final_url, respect_robots=False
                )
            except UrlSecurityError:
                return registration_handoff("HANDOFF_ROBOTS", portal.final_url)
            except TypeError:
                policy = getattr(self.url_checker, "policy", None)
                if policy is None:
                    return registration_handoff("HANDOFF_ROBOTS", portal.final_url)
                try:
                    policy.resolve(portal.final_url)
                except UrlSecurityError:
                    return registration_handoff("HANDOFF_ROBOTS", portal.final_url)
        return adapter
