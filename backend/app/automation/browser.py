"""A narrow, isolated Playwright interface for submission adapters."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.automation.network_policy import BrowserNetworkPolicy, BrowserSecurityError

if TYPE_CHECKING:
    from playwright.sync_api import Browser, BrowserContext, Page, Playwright
    from app.services.credentials import SessionCipher


class AutomationBrowser:
    """Expose form operations without exposing arbitrary page evaluation."""

    def __init__(
        self,
        policy: BrowserNetworkPolicy,
        *,
        headless: bool = True,
        timeout_ms: int = 30_000,
    ):
        self.policy = policy
        self.headless = headless
        self.timeout_ms = timeout_ms
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._route_error: BrowserSecurityError | None = None

    def __enter__(self) -> AutomationBrowser:
        from playwright.sync_api import sync_playwright

        self._playwright = sync_playwright().start()
        try:
            self._browser = self._playwright.chromium.launch(
                headless=self.headless,
                args=[
                    f"--host-resolver-rules={self.policy.chromium_resolver_rules()}",
                    "--no-proxy-server",
                ],
            )
            self._new_context()
            return self
        except Exception:
            self._cleanup()
            raise

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self._cleanup()

    def _cleanup(self) -> None:
        for resource in (self._context, self._browser):
            if resource is not None:
                try:
                    resource.close()
                except Exception:
                    pass
        self._context = None
        self._browser = None
        self._page = None
        if self._playwright is not None:
            try:
                self._playwright.stop()
            except Exception:
                pass
            self._playwright = None

    def _new_context(self, *, storage_state: dict | None = None) -> None:
        assert self._browser is not None
        if self._context is not None:
            self._context.close()
        options: dict[str, Any] = {
            "accept_downloads": False,
            "ignore_https_errors": False,
            "java_script_enabled": True,
            "service_workers": "block",
        }
        if storage_state is not None:
            options["storage_state"] = storage_state
        self._context = self._browser.new_context(**options)
        self._context.route("**/*", self._guard_request)
        self._page = self._context.new_page()
        self._page.on("request", self._record_request_error)
        self._page.set_default_timeout(self.timeout_ms)
        self._page.set_default_navigation_timeout(self.timeout_ms)
        self._route_error = None

    def _record_request_error(self, request) -> None:
        """Redirect requests can fail DNS before Playwright invokes its route."""
        try:
            self.policy.validate(request.url)
        except BrowserSecurityError as exc:
            self._route_error = exc

    def _guard_request(self, route) -> None:
        try:
            self.policy.validate(route.request.url)
        except BrowserSecurityError as exc:
            self._route_error = exc
            route.abort()
        else:
            route.continue_()

    def _raise_route_error(self) -> None:
        error = self._route_error
        if error is not None:
            self._route_error = None
            raise error

    def _validate_current_url(self) -> None:
        assert self._page is not None
        if self._page.url.startswith(("http://", "https://")):
            self.policy.validate(self._page.url)

    def goto(self, url: str) -> None:
        assert self._page is not None
        self.policy.validate(url)
        self._route_error = None
        try:
            self._page.goto(url, wait_until="domcontentloaded")
            self._raise_route_error()
            self._validate_current_url()
        except Exception:
            self._raise_route_error()
            raise

    def fill(self, selector: str, value: str) -> None:
        assert self._page is not None
        self._raise_route_error()
        self._page.locator(selector).fill(value)

    def select_option(self, selector: str, value: str) -> None:
        assert self._page is not None
        self._raise_route_error()
        self._page.locator(selector).select_option(value=value)

    def click(self, selector: str) -> None:
        assert self._page is not None
        self._raise_route_error()
        try:
            self._page.locator(selector).click()
            self._raise_route_error()
            self._validate_current_url()
        except Exception:
            self._raise_route_error()
            raise

    def set_input_files(self, selector: str, path: Path) -> None:
        candidate = Path(path)
        if candidate.is_symlink() or not candidate.is_file():
            raise BrowserSecurityError("invalid upload path")
        assert self._page is not None
        self._raise_route_error()
        self._page.locator(selector).set_input_files(str(candidate))

    def text(self, selector: str) -> str:
        assert self._page is not None
        self._raise_route_error()
        return self._page.locator(selector).inner_text()

    def screenshot(self) -> bytes:
        assert self._page is not None
        self._raise_route_error()
        return self._page.screenshot(type="png", full_page=True)

    def storage_state(
        self, cipher: SessionCipher, encrypted: bytes | None = None
    ) -> bytes | None:
        """Seal state for storage, or restore ciphertext without touching disk."""
        if encrypted is not None:
            self._new_context(storage_state=cipher.open(encrypted))
            return None
        self._raise_route_error()
        assert self._context is not None
        return cipher.seal(dict(self._context.storage_state()))

    def restore_session(self, state: dict) -> None:
        """Restore a validated encrypted-session payload into a fresh context."""
        if not isinstance(state, dict):
            raise BrowserSecurityError("invalid session state")
        self._new_context(storage_state=state)
