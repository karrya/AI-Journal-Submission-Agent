import hashlib
import os
import time
from urllib.parse import urlsplit

from app.crawlers.html_parser import parse_page
from app.crawlers.url_security import FetchResult, SafeHttpClient, UrlSecurityError, UrlSecurityPolicy


class PlaywrightBrowserClient:
    def __init__(
        self,
        *,
        timeout_ms: int = 30000,
        max_bytes: int = 2_000_000,
        http_client=None,
        interactive: bool = False,
        challenge_timeout_seconds: int = 600,
        challenge_poll_seconds: float = 2.0,
    ):
        self.timeout_ms = timeout_ms
        self.max_bytes = max_bytes
        self.policy = UrlSecurityPolicy()
        self.http_client = http_client or SafeHttpClient()
        self.interactive = interactive
        self.challenge_timeout_seconds = challenge_timeout_seconds
        self.challenge_poll_seconds = challenge_poll_seconds

    def get(self, url: str, *, interactive=None, wait_callback=None) -> FetchResult:
        resolved = self.policy.resolve(url)
        self.http_client.assert_allowed(url)
        pinned_host = resolved.host
        pinned_ip = resolved.ip_addresses[0]
        effective_interactive = self.interactive if interactive is None else interactive
        callback_error = None
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise UrlSecurityError("JavaScript 浏览器依赖未安装") from exc
        try:
            with sync_playwright() as playwright:
                channel = os.environ.get("PLAYWRIGHT_CHROMIUM_CHANNEL", "chrome")
                launch_args = [
                    f"--host-resolver-rules=MAP {pinned_host} {pinned_ip}",
                    "--no-proxy-server",
                ]
                try:
                    browser = playwright.chromium.launch(
                        headless=not effective_interactive,
                        channel=channel,
                        args=launch_args,
                    )
                except Exception:
                    browser = playwright.chromium.launch(
                        headless=not effective_interactive,
                        args=launch_args,
                    )
                try:
                    context = browser.new_context(
                        accept_downloads=False,
                        ignore_https_errors=False,
                        java_script_enabled=True,
                    )
                    page = context.new_page()

                    def guard(route):
                        target = route.request.url
                        target_host = (urlsplit(target).hostname or "").lower().rstrip(".")
                        if target_host != pinned_host:
                            route.abort()
                            return
                        if not target.lower().startswith(("http://", "https://")):
                            route.abort()
                            return
                        try:
                            self.policy.resolve(target)
                            self.http_client.assert_allowed(target)
                        except UrlSecurityError:
                            route.abort()
                        else:
                            route.continue_()

                    page.route("**/*", guard)
                    document_responses = []

                    def track_response(response):
                        if (
                            response.request.resource_type == "document"
                            and response.frame == page.main_frame
                        ):
                            document_responses.append(response)

                    page.on("response", track_response)
                    response = page.goto(
                        url,
                        wait_until="domcontentloaded",
                        timeout=self.timeout_ms,
                    )
                    if not document_responses:
                        document_responses.append(response)
                    page.wait_for_timeout(500)
                    started = time.monotonic()
                    while effective_interactive and parse_page(page.content(), page.url).has_captcha:
                        elapsed = time.monotonic() - started
                        if elapsed >= self.challenge_timeout_seconds:
                            raise UrlSecurityError("人机验证等待超时，请手动访问目标网站")
                        if wait_callback is not None:
                            try:
                                wait_callback(elapsed)
                            except Exception as exc:
                                callback_error = exc
                                raise
                        page.wait_for_timeout(self.challenge_poll_seconds * 1000)
                    final_url = page.url
                    if (urlsplit(final_url).hostname or "").lower().rstrip(".") != pinned_host:
                        raise UrlSecurityError("浏览器重定向到了未固定的主机")
                    self.policy.resolve(final_url)
                    html = page.content()
                    body = html.encode("utf-8")
                    if len(body) > self.max_bytes:
                        raise UrlSecurityError("页面超过大小限制")
                    response = document_responses[-1]
                    headers = dict(response.headers) if response else {}
                    return FetchResult(
                        final_url=final_url,
                        status=response.status if response else 200,
                        headers={key.lower(): value for key, value in headers.items()},
                        body=body,
                        text=html,
                        redirects=(),
                        content_sha256=hashlib.sha256(body).hexdigest(),
                    )
                finally:
                    browser.close()
        except UrlSecurityError:
            raise
        except Exception as exc:
            if callback_error is not None and exc is callback_error:
                raise
            raise UrlSecurityError("JavaScript 页面访问失败") from exc
