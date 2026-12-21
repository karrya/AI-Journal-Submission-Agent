import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.crawlers import browser as browser_module
from app.crawlers.browser import PlaywrightBrowserClient
from app.crawlers.url_security import ResolvedUrl, UrlSecurityError


class FakeRoute:
    def __init__(self, url):
        self.request = SimpleNamespace(url=url)
        self.actions = []

    def abort(self):
        self.actions.append("abort")

    def continue_(self):
        self.actions.append("continue")


class FakePage:
    def __init__(self, url, html_pages=None, statuses=None):
        self.url = url
        self.html_pages = html_pages or ["<title>Example</title>"]
        self.statuses = statuses or [200] * len(self.html_pages)
        self.page_index = 0
        self.guard = None
        self.response_handler = None
        self.main_frame = object()

    @property
    def current_response(self):
        status = self.statuses[min(self.page_index, len(self.statuses) - 1)]
        return SimpleNamespace(
            status=status,
            headers={},
            request=SimpleNamespace(resource_type="document"),
            frame=self.main_frame,
        )

    def route(self, pattern, guard):
        self.guard = guard

    def on(self, event, handler):
        assert event == "response"
        self.response_handler = handler

    def goto(self, url, **kwargs):
        return self.current_response

    def wait_for_timeout(self, milliseconds):
        if milliseconds <= 100 and self.page_index < len(self.html_pages) - 1:
            self.page_index += 1
            if self.response_handler:
                self.response_handler(self.current_response)

    def wait_for_load_state(self, state, timeout=None):
        self.wait_for_timeout(50)

    def content(self):
        return self.html_pages[min(self.page_index, len(self.html_pages) - 1)]


class FakeBrowser:
    def __init__(self, url, html_pages=None, statuses=None):
        self.page = FakePage(url, html_pages=html_pages, statuses=statuses)
        self.context_kwargs = {}
        self.closed = False

    def new_context(self, **kwargs):
        self.context_kwargs = kwargs
        return SimpleNamespace(new_page=lambda: self.page)

    def close(self):
        self.closed = True


class FakeChromeProcess:
    def __init__(self):
        self.terminated = False
        self.killed = False
        self.waited = False
        self.returncode = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout=None):
        self.waited = True
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9


class FakeCdpPage:
    def __init__(self, url, html, *, status=200, content_errors=0):
        self.url = url
        self.html = html
        self.status = status
        self.content_errors = content_errors

    def wait_for_load_state(self, *args, **kwargs):
        return None

    def content(self):
        if self.content_errors:
            self.content_errors -= 1
            raise RuntimeError(
                "Unable to retrieve content because the page is navigating and changing the content"
            )
        return self.html

    def wait_for_timeout(self, milliseconds):
        return None

    def evaluate(self, script):
        return self.status


class FakeCdpBrowser:
    def __init__(self, page):
        self.contexts = [SimpleNamespace(pages=[page])]
        self.closed = False

    def close(self):
        self.closed = True


class FakePlaywrightManager:
    def __init__(self, chromium):
        self.chromium = chromium

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None


def arrange_browser(monkeypatch, browser, http_client=None):
    launches = []
    chromium = SimpleNamespace(
        launch=lambda **kwargs: launches.append(kwargs) or browser
    )
    monkeypatch.setattr(
        "playwright.sync_api.sync_playwright",
        lambda: FakePlaywrightManager(chromium),
    )
    client = PlaywrightBrowserClient(
        http_client=http_client or SimpleNamespace(assert_allowed=lambda url: None),
        challenge_poll_seconds=0.01,
    )
    resolved = ResolvedUrl(
        url="https://example.com",
        host="example.com",
        port=443,
        ip_addresses=("93.184.216.34",),
        scheme="https",
    )
    monkeypatch.setattr(client.policy, "resolve", lambda url: resolved)
    return client, launches


def arrange_real_chrome(
    monkeypatch,
    tmp_path,
    *,
    cdp_pages,
    html,
    status=200,
    content_errors=0,
    cdp_url="https://example.com",
):
    process = FakeChromeProcess()
    launches = []
    monkeypatch.setattr(browser_module, "_chrome_binary", lambda: "/fake/Chrome")
    monkeypatch.setattr(browser_module, "_free_port", lambda: 9333)
    monkeypatch.setattr(browser_module, "_wait_for_cdp", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        browser_module.tempfile,
        "mkdtemp",
        lambda **kwargs: str(tmp_path / "profile"),
    )
    monkeypatch.setattr(
        browser_module.subprocess,
        "Popen",
        lambda args, **kwargs: launches.append(args) or process,
    )
    states = {"index": 0}

    def cdp_page(port):
        index = min(states["index"], len(cdp_pages) - 1)
        states["index"] += 1
        return cdp_pages[index]

    monkeypatch.setattr(browser_module, "_cdp_page", cdp_page)
    cdp_page_object = FakeCdpPage(
        cdp_url,
        html,
        status=status,
        content_errors=content_errors,
    )
    cdp_browser = FakeCdpBrowser(cdp_page_object)
    connect_calls = []
    chromium = SimpleNamespace(
        connect_over_cdp=lambda url: connect_calls.append(url) or cdp_browser
    )
    monkeypatch.setattr(
        "playwright.sync_api.sync_playwright",
        lambda: FakePlaywrightManager(chromium),
    )
    client = PlaywrightBrowserClient(
        http_client=SimpleNamespace(assert_allowed=lambda url: None),
        challenge_poll_seconds=0.01,
    )
    resolved = ResolvedUrl(
        url="https://example.com",
        host="example.com",
        port=443,
        ip_addresses=("93.184.216.34",),
        scheme="https",
    )
    monkeypatch.setattr(client.policy, "resolve", lambda url: resolved)
    return client, launches, process, cdp_browser, connect_calls


def test_browser_pins_only_approved_host_and_blocks_unmapped_hosts(monkeypatch):
    browser = FakeBrowser("https://example.com")
    http_client = SimpleNamespace(assert_allowed=Mock())
    client, launches = arrange_browser(monkeypatch, browser, http_client)

    client.get("https://example.com")

    arguments = launches[0]["args"]
    assert any("MAP example.com 93.184.216.34" in argument for argument in arguments)
    assert all("MAP * 0.0.0.0" not in argument for argument in arguments)
    assert "--no-proxy-server" in arguments
    assert launches[0]["headless"] is True
    assert "HeadlessChrome" not in browser.context_kwargs["user_agent"]
    assert "Chrome/" in browser.context_kwargs["user_agent"]
    http_client.assert_allowed.assert_called_with("https://example.com")

    external = FakeRoute("https://other.example/resource")
    browser.page.guard(external)
    assert external.actions == ["abort"]


def test_headless_browser_waits_for_spa_render_after_shell(monkeypatch):
    browser = FakeBrowser(
        "https://example.com",
        html_pages=[
            "<title>hk</title>",
            "<title>Real Journal</title><a href='/journal/home'>Home</a>",
        ],
    )
    client, _ = arrange_browser(monkeypatch, browser)

    result = client.get("https://example.com")

    assert "Real Journal" in result.text


def test_interactive_browser_waits_for_real_content_in_system_chrome(monkeypatch, tmp_path):
    client, launches, process, cdp_browser, connect_calls = arrange_real_chrome(
        monkeypatch,
        tmp_path,
        cdp_pages=[
            {"type": "page", "title": "Are you a robot?", "url": "https://example.com/"},
            {"type": "page", "title": "Real Journal", "url": "https://example.com/"},
        ],
        html="<title>Real Journal</title>",
    )
    waits = []

    result = client.get("https://example.com", interactive=True, wait_callback=waits.append)

    assert result.status == 200
    assert result.text == "<title>Real Journal</title>"
    assert waits
    arguments = launches[0]
    assert "--remote-debugging-port=9333" in arguments
    assert any(argument.startswith("--user-data-dir=") for argument in arguments)
    assert "--host-resolver-rules=MAP example.com 93.184.216.34" in arguments
    assert "--no-proxy-server" in arguments
    assert arguments[-1] == "https://example.com"
    assert connect_calls == ["http://127.0.0.1:9333"]
    assert cdp_browser.closed is True
    assert process.terminated is True


def test_interactive_browser_retries_content_during_challenge_navigation(monkeypatch, tmp_path):
    client, _, process, _, _ = arrange_real_chrome(
        monkeypatch,
        tmp_path,
        cdp_pages=[
            {"type": "page", "title": "Just a moment...", "url": "https://example.com/"},
            {"type": "page", "title": "Real Journal", "url": "https://example.com/"},
        ],
        html="<html><head><title>Real Journal</title></head><body>ISSN 0378-5955</body></html>",
        content_errors=1,
    )
    waits = []

    result = client.get("https://example.com", interactive=True, wait_callback=waits.append)

    assert result.status == 200
    assert "Real Journal" in result.text
    assert waits
    assert process.terminated is True


def test_browser_guard_allows_cloudflare_challenge_assets(monkeypatch):
    browser = FakeBrowser("https://example.com")
    client, _ = arrange_browser(monkeypatch, browser)

    client.get("https://example.com")

    challenge = FakeRoute(
        "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1"
    )
    browser.page.guard(challenge)
    assert challenge.actions == ["continue"]

    external = FakeRoute("https://other.example/resource")
    browser.page.guard(external)
    assert external.actions == ["abort"]


def test_interactive_browser_waits_through_cloudflare_just_a_moment(monkeypatch, tmp_path):
    client, _, process, _, _ = arrange_real_chrome(
        monkeypatch,
        tmp_path,
        cdp_pages=[
            {"type": "page", "title": "Just a moment...", "url": "https://example.com/"},
            {"type": "page", "title": "Real Journal", "url": "https://example.com/"},
        ],
        html="<html><head><title>Real Journal</title></head><body>ISSN 0378-5955</body></html>",
    )
    waits = []

    result = client.get("https://example.com", interactive=True, wait_callback=waits.append)

    assert result.status == 200
    assert "Real Journal" in result.text
    assert waits
    assert process.terminated is True


def test_interactive_browser_times_out_and_closes(monkeypatch, tmp_path):
    client, _, process, cdp_browser, connect_calls = arrange_real_chrome(
        monkeypatch,
        tmp_path,
        cdp_pages=[
            {"type": "page", "title": "请稍候…", "url": "https://example.com/"},
        ],
        html="<title>Challenge</title>",
    )
    client.challenge_timeout_seconds = 10
    monotonic = Mock(side_effect=[0, 11])
    monkeypatch.setattr(time, "monotonic", monotonic)

    with pytest.raises(UrlSecurityError, match="人机验证"):
        client.get("https://example.com", interactive=True)

    assert process.terminated is True
    assert connect_calls == []
    assert cdp_browser.closed is False


def test_wait_callback_exception_propagates_and_closes_browser(monkeypatch, tmp_path):
    client, _, process, _, connect_calls = arrange_real_chrome(
        monkeypatch,
        tmp_path,
        cdp_pages=[
            {"type": "page", "title": "Are you a robot?", "url": "https://example.com/"},
        ],
        html="<title>Challenge</title>",
    )
    cancellation = RuntimeError("lease lost")

    def cancel(elapsed):
        raise cancellation

    with pytest.raises(RuntimeError) as caught:
        client.get("https://example.com", interactive=True, wait_callback=cancel)

    assert caught.value is cancellation
    assert process.terminated is True
    assert connect_calls == []
