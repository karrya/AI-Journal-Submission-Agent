import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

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

    def content(self):
        return self.html_pages[min(self.page_index, len(self.html_pages) - 1)]


class FakeBrowser:
    def __init__(self, url, html_pages=None, statuses=None):
        self.page = FakePage(url, html_pages=html_pages, statuses=statuses)
        self.closed = False

    def new_context(self, **kwargs):
        return SimpleNamespace(new_page=lambda: self.page)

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
    http_client.assert_allowed.assert_called_with("https://example.com")

    external = FakeRoute("https://other.example/resource")
    browser.page.guard(external)
    assert external.actions == ["abort"]


def test_interactive_browser_waits_for_real_content_and_closes(monkeypatch):
    browser = FakeBrowser(
        "https://example.com",
        html_pages=["Are you a robot? CAPTCHA", "<title>Real Journal</title>"],
        statuses=[403, 200],
    )
    client, launches = arrange_browser(monkeypatch, browser)
    waits = []

    result = client.get("https://example.com", interactive=True, wait_callback=waits.append)

    assert result.status == 200
    assert result.text == "<title>Real Journal</title>"
    assert waits
    assert launches[0]["headless"] is False
    assert browser.closed is True


def test_interactive_browser_times_out_and_closes(monkeypatch):
    browser = FakeBrowser(
        "https://example.com",
        html_pages=["Are you a robot? CAPTCHA"],
        statuses=[403],
    )
    client, launches = arrange_browser(monkeypatch, browser)
    client.challenge_timeout_seconds = 10
    monotonic = Mock(side_effect=[0, 11])
    monkeypatch.setattr(time, "monotonic", monotonic)

    with pytest.raises(UrlSecurityError, match="人机验证"):
        client.get("https://example.com", interactive=True)

    assert launches[0]["headless"] is False
    assert browser.closed is True


def test_wait_callback_exception_propagates_and_closes_browser(monkeypatch):
    browser = FakeBrowser(
        "https://example.com",
        html_pages=["Are you a robot? CAPTCHA"],
        statuses=[403],
    )
    client, _ = arrange_browser(monkeypatch, browser)
    cancellation = RuntimeError("lease lost")

    def cancel(elapsed):
        raise cancellation

    with pytest.raises(RuntimeError) as caught:
        client.get("https://example.com", interactive=True, wait_callback=cancel)

    assert caught.value is cancellation
    assert browser.closed is True
