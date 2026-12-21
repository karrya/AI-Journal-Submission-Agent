"""Construct the one supported submission adapter from an explicit portal contract."""

from __future__ import annotations

import os
from typing import Callable
from urllib.parse import urlsplit

from pydantic import ValidationError

from app.automation.adapters import (
    AdapterContractError,
    AdapterExecutionError,
    SubmissionAdapter,
)
from app.automation.browser import AutomationBrowser
from app.automation.editorial_manager import EditorialManagerAdapter
from app.automation.editorial_manager_config import EditorialManagerAdapterConfig
from app.automation.network_policy import BrowserNetworkPolicy, BrowserSecurityError


_SUPPORTED = "EDITORIAL_MANAGER"


def _unsupported() -> AdapterExecutionError:
    return AdapterExecutionError(
        "the requested submission adapter or version is not supported",
        retryable=False,
        code="ADAPTER_UNSUPPORTED",
    )


class AdapterRegistry:
    def __init__(
        self,
        *,
        browser_factory: Callable[[BrowserNetworkPolicy], AutomationBrowser] | None = None,
        allow_loopback: bool = False,
        enabled: bool = True,
        universal_enabled: bool = False,
        universal_factory: Callable | None = None,
    ):
        self.browser_factory = browser_factory or AutomationBrowser
        self.allow_loopback = allow_loopback
        self.enabled = enabled
        self.universal_enabled = universal_enabled
        self.universal_factory = universal_factory
        self._portal = None

    def for_portal(self, portal) -> AdapterRegistry:
        bound = AdapterRegistry(
            browser_factory=self.browser_factory,
            allow_loopback=self.allow_loopback,
            enabled=self.enabled,
            universal_enabled=self.universal_enabled,
            universal_factory=self.universal_factory,
        )
        bound._portal = portal
        return bound

    @classmethod
    def from_portal(
        cls,
        portal,
        *,
        enabled: bool = True,
        browser_factory: Callable[[BrowserNetworkPolicy], AutomationBrowser] | None = None,
        allow_loopback: bool = False,
        universal_enabled: bool = False,
        universal_factory: Callable | None = None,
    ) -> AdapterRegistry:
        return cls(
            browser_factory=browser_factory,
            allow_loopback=allow_loopback,
            enabled=enabled,
            universal_enabled=universal_enabled,
            universal_factory=universal_factory,
        ).for_portal(portal)

    def get(self, adapter_code: str, adapter_version: str) -> SubmissionAdapter:
        portal = self._portal
        if adapter_code == "UNIVERSAL_AI":
            if (
                portal is None
                or not self.universal_enabled
                or self.universal_factory is None
                or adapter_version != "1.0.0"
                or portal.support_status not in {"SUPPORTED", "TESTING"}
                or portal.verification_status != "VERIFIED"
                or portal.access_status != "ACCESSIBLE"
            ):
                raise _unsupported()
            host = (urlsplit(portal.final_url).hostname or "").lower().rstrip(".")
            if not host or host != (portal.normalized_host or "").lower().rstrip("."):
                raise _unsupported()
            allowed = tuple(portal.adapter_allowed_domains or [host])
            try:
                policy = BrowserNetworkPolicy(
                    allowed_hosts=allowed,
                    allow_loopback=self.allow_loopback,
                    environment=os.environ.get("ENVIRONMENT", "development"),
                )
                policy.validate(portal.final_url)
            except (BrowserSecurityError, ValueError):
                raise AdapterContractError(
                    "Universal AI portal configuration is invalid", retryable=False
                ) from None
            return self.universal_factory(portal)
        if (
            portal is None
            or not self.enabled
            or adapter_code != _SUPPORTED
            or portal.platform_code != _SUPPORTED
            or portal.adapter_code != _SUPPORTED
            or portal.support_status != "SUPPORTED"
            or portal.adapter_support_status != "SUPPORTED"
            or portal.verification_status != "VERIFIED"
            or portal.adapter_version != adapter_version
        ):
            raise _unsupported()
        raw_config = portal.adapter_capability_config or {}
        if raw_config.get("adapter_version") != adapter_version:
            raise _unsupported()
        try:
            config = EditorialManagerAdapterConfig.model_validate(raw_config)
            policy = BrowserNetworkPolicy(
                allowed_hosts=tuple(portal.adapter_allowed_domains or []),
                allow_loopback=self.allow_loopback,
            )
        except (ValidationError, BrowserSecurityError):
            raise AdapterContractError(
                "Editorial Manager portal configuration is invalid", retryable=False
            ) from None
        browser = self.browser_factory(policy)
        try:
            entered = browser.__enter__()
        except Exception:
            raise
        return EditorialManagerAdapter(entered, config=config, owns_browser=True)
