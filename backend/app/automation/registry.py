"""Construct the one supported submission adapter from an explicit portal contract."""

from __future__ import annotations

from typing import Callable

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
    ):
        self.browser_factory = browser_factory or AutomationBrowser
        self.allow_loopback = allow_loopback
        self.enabled = enabled
        self._portal = None

    def for_portal(self, portal) -> AdapterRegistry:
        bound = AdapterRegistry(
            browser_factory=self.browser_factory,
            allow_loopback=self.allow_loopback,
            enabled=self.enabled,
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
    ) -> AdapterRegistry:
        return cls(
            browser_factory=browser_factory,
            allow_loopback=allow_loopback,
            enabled=enabled,
        ).for_portal(portal)

    def get(self, adapter_code: str, adapter_version: str) -> SubmissionAdapter:
        portal = self._portal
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
