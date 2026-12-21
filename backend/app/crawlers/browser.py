import hashlib
import json
import logging
import os
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from app.crawlers.html_parser import parse_page
from app.crawlers.url_security import (
    CHROME_HEADERS,
    FetchResult,
    SafeHttpClient,
    UrlSecurityError,
    UrlSecurityPolicy,
)


logger = logging.getLogger(__name__)

_CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "google-chrome",
    "google-chrome-stable",
    "chromium",
)
_CDP_CHALLENGE_TITLE_MARKERS = (
    "just a moment",
    "performing security verification",
    "checking your browser",
    "verify you are human",
    "verifying you are human",
    "are you a robot",
    "captcha",
    "请稍候",
    "正在验证",
    "正在进行安全验证",
    "安全验证",
    "验证您是否为真人",
    "人机验证",
)


def _chrome_binary() -> str | None:
    for candidate in _CHROME_CANDIDATES:
        if candidate.startswith("/"):
            if Path(candidate).exists():
                return candidate
            continue
        found = shutil.which(candidate)
        if found:
            return found
    return None


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _cdp_json(port: int, path: str):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as response:
        return json.loads(response.read().decode("utf-8"))


def _cdp_page(port: int) -> dict | None:
    tabs = _cdp_json(port, "/json/list")
    return next((item for item in tabs if item.get("type") == "page"), None)


def _wait_for_cdp(port: int, *, timeout_seconds: float = 20.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            _cdp_json(port, "/json/version")
            return
        except Exception:
            time.sleep(0.5)
    raise UrlSecurityError("浏览器调试端口未就绪")


def _cdp_challenge_title(title: str) -> bool:
    normalized = (title or "").strip().lower()
    return not normalized or any(
        marker in normalized for marker in _CDP_CHALLENGE_TITLE_MARKERS
    )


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
        if effective_interactive:
            return self._get_with_system_chrome(
                url, pinned_host, pinned_ip, wait_callback
            )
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
                        headless=True,
                        channel=channel,
                        args=launch_args,
                    )
                except Exception:
                    browser = playwright.chromium.launch(
                        headless=True,
                        args=launch_args,
                    )
                try:
                    context = browser.new_context(
                        accept_downloads=False,
                        ignore_https_errors=False,
                        java_script_enabled=True,
                        user_agent=CHROME_HEADERS["User-Agent"],
                    )
                    page = context.new_page()

                    def guard(route):
                        target = route.request.url
                        target_host = (urlsplit(target).hostname or "").lower().rstrip(".")
                        if target_host not in {pinned_host, "challenges.cloudflare.com"}:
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
                    self._wait_for_rendered_content(page)
                    final_url = page.url
                    if (urlsplit(final_url).hostname or "").lower().rstrip(".") != pinned_host:
                        raise UrlSecurityError("浏览器重定向到了未固定的主机")
                    self.policy.resolve(final_url)
                    html = self._read_attached_content(page)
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
            logger.exception("JavaScript 页面访问失败：%s", url)
            raise UrlSecurityError("JavaScript 页面访问失败") from exc

    def _get_with_system_chrome(
        self,
        url: str,
        pinned_host: str,
        pinned_ip: str,
        wait_callback,
    ) -> FetchResult:
        binary = _chrome_binary()
        if binary is None:
            raise UrlSecurityError("未找到系统 Google Chrome")
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise UrlSecurityError("JavaScript 浏览器依赖未安装") from exc
        port = _free_port()
        profile = tempfile.mkdtemp(prefix="discovery-chrome-")
        process = None
        callback_error = None
        try:
            process = subprocess.Popen(
                [
                    binary,
                    f"--remote-debugging-port={port}",
                    f"--user-data-dir={profile}",
                    "--no-first-run",
                    "--no-default-browser-check",
                    f"--host-resolver-rules=MAP {pinned_host} {pinned_ip}",
                    "--no-proxy-server",
                    url,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            _wait_for_cdp(port)
            started = time.monotonic()
            while True:
                elapsed = time.monotonic() - started
                if elapsed >= self.challenge_timeout_seconds:
                    raise UrlSecurityError("人机验证等待超时，请手动访问目标网站")
                if wait_callback is not None:
                    try:
                        wait_callback(elapsed)
                    except Exception as exc:
                        callback_error = exc
                        raise
                try:
                    page_info = _cdp_page(port)
                except Exception:
                    page_info = None
                if page_info and self._page_ready(page_info, pinned_host):
                    break
                if process.poll() is not None:
                    raise UrlSecurityError("人工验证浏览器已关闭")
                time.sleep(self.challenge_poll_seconds)
            with sync_playwright() as playwright:
                cdp_browser = playwright.chromium.connect_over_cdp(
                    f"http://127.0.0.1:{port}"
                )
                try:
                    page = self._attached_page(cdp_browser, pinned_host)
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=self.timeout_ms)
                    except Exception:
                        pass
                    final_url = page.url
                    if (urlsplit(final_url).hostname or "").lower().rstrip(".") != pinned_host:
                        raise UrlSecurityError("浏览器重定向到了未固定的主机")
                    self.policy.resolve(final_url)
                    html = self._read_attached_content(page)
                    body = html.encode("utf-8")
                    if len(body) > self.max_bytes:
                        raise UrlSecurityError("页面超过大小限制")
                    return FetchResult(
                        final_url=final_url,
                        status=self._navigation_status(page),
                        headers={},
                        body=body,
                        text=html,
                        redirects=(),
                        content_sha256=hashlib.sha256(body).hexdigest(),
                    )
                finally:
                    cdp_browser.close()
        except UrlSecurityError:
            raise
        except Exception as exc:
            if callback_error is not None and exc is callback_error:
                raise
            logger.exception("系统浏览器访问失败：%s", url)
            raise UrlSecurityError("系统浏览器访问失败") from exc
        finally:
            if process is not None:
                try:
                    process.terminate()
                    process.wait(timeout=5)
                except Exception:
                    try:
                        process.kill()
                    except Exception:
                        pass
            shutil.rmtree(profile, ignore_errors=True)

    @staticmethod
    def _page_ready(page_info: dict, pinned_host: str) -> bool:
        page_url = page_info.get("url") or ""
        page_host = (urlsplit(page_url).hostname or "").lower().rstrip(".")
        title = page_info.get("title") or ""
        return (
            page_host == pinned_host
            and not _cdp_challenge_title(title)
            and "__cf_chl" not in page_url.lower()
        )

    @staticmethod
    def _attached_page(cdp_browser, pinned_host: str):
        pages = [
            page
            for context in cdp_browser.contexts
            for page in context.pages
        ]
        for page in pages:
            page_host = (urlsplit(page.url).hostname or "").lower().rstrip(".")
            if page_host == pinned_host:
                return page
        if pages:
            return pages[0]
        raise UrlSecurityError("系统浏览器页面不存在")

    def _wait_for_rendered_content(self, page) -> None:
        html = self._read_attached_content(page)
        lowered_html = html.lower()
        parsed = parse_page(html, page.url)
        spa_shell = any(
            marker in lowered_html
            for marker in ('id="root"', "id='root'", 'id="app"', "id='app'", 'id="__next"')
        )
        if not spa_shell and parsed.links and len(parsed.text) >= 200:
            return
        wait_for_load_state = getattr(page, "wait_for_load_state", None)
        if callable(wait_for_load_state):
            try:
                wait_for_load_state("networkidle", timeout=min(self.timeout_ms, 3000))
            except Exception:
                pass
        html = self._read_attached_content(page)
        parsed = parse_page(html, page.url)
        if not spa_shell and parsed.links and len(parsed.text) >= 200:
            return
        if "<script" not in html.lower():
            return
        deadline = time.monotonic() + 8.0
        last_signature = None
        stable_since = None
        while time.monotonic() < deadline:
            html = self._read_attached_content(page)
            parsed = parse_page(html, page.url)
            now = time.monotonic()
            signature = (parsed.title, len(parsed.text), len(parsed.links))
            if signature == last_signature:
                if stable_since is None:
                    stable_since = now
                if now - stable_since >= 1.5:
                    return
            else:
                last_signature = signature
                stable_since = now
            page.wait_for_timeout(500)

    @staticmethod
    def _read_attached_content(page) -> str:
        for attempt in range(5):
            try:
                return page.content()
            except Exception:
                if attempt == 4:
                    raise
                page.wait_for_timeout(100)
        raise RuntimeError("unreachable")

    @staticmethod
    def _navigation_status(page) -> int:
        try:
            status = page.evaluate(
                "() => { const entry = performance.getEntriesByType('navigation')[0];"
                " return entry && entry.responseStatus ? entry.responseStatus : 200; }"
            )
        except Exception:
            return 200
        if isinstance(status, (int, float)) and status:
            return int(status)
        return 200
