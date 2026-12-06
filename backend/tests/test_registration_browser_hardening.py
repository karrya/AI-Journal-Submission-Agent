from types import SimpleNamespace

import pytest

from app.automation.registration_browser import VisibleRegistrationBrowser
from app.crawlers.url_security import UrlSecurityError


class FakePage:
    def route(self, pattern, handler):
        pass


class FakeContext:
    def __init__(self):
        self.init_script = ""
        self.options = {}

    def add_init_script(self, script):
        self.init_script = script

    def new_page(self):
        return FakePage()


class FakeBrowser:
    def __init__(self):
        self.context = FakeContext()

    def new_context(self, **kwargs):
        self.context.options = kwargs
        return self.context


class FakeChromium:
    def __init__(self):
        self.launches = []
        self.browser = FakeBrowser()

    def launch(self, **kwargs):
        self.launches.append(kwargs)
        return self.browser


class FakePlaywright:
    def __init__(self):
        self.chromium = FakeChromium()


class FakeManager:
    def __init__(self):
        self.playwright = FakePlaywright()

    def start(self):
        return self.playwright


def test_browser_disables_automation_flags_and_sets_context(monkeypatch):
    manager = FakeManager()
    monkeypatch.setattr(
        "app.automation.registration_browser.sync_playwright",
        lambda: manager,
    )
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example.com",),
        min_action_delay=0,
        max_action_delay=0,
    )
    browser._start()

    launch = manager.playwright.chromium.launches[0]
    assert launch["headless"] is False
    assert launch["channel"] == "chrome"
    assert "--disable-blink-features=AutomationControlled" in launch["args"]
    assert "--no-sandbox" not in launch["args"]
    assert manager.playwright.chromium.browser.context.options["locale"] == "en-US"
    assert manager.playwright.chromium.browser.context.options["viewport"] == {
        "width": 1280,
        "height": 800,
    }
    init_script = manager.playwright.chromium.browser.context.init_script
    assert "navigator" in init_script
    assert "webdriver" in init_script


def test_browser_allows_subdomain_of_generic_trust_domain():
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example.com",),
        trust_domains=("example.com",),
        min_action_delay=0,
        max_action_delay=0,
    )
    browser._assert_allowed("https://auth.example.com/register")


def test_open_checks_url_policy_before_navigation():
    class Checker:
        def assert_allowed(self, url):
            raise UrlSecurityError("blocked")

    class Page:
        def __init__(self):
            self.goto_calls = 0

        def goto(self, *args, **kwargs):
            self.goto_calls += 1

    page = Page()
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example.com",),
        min_action_delay=0,
        max_action_delay=0,
        url_checker=Checker(),
    )
    browser._page = page

    with pytest.raises(UrlSecurityError):
        browser.open("https://register.example.com/start")

    assert page.goto_calls == 0


def test_email_otp_phrasing_is_not_mfa_when_prefer_email():
    class Body:
        def inner_text(self):
            return "Enter the verification code sent to your email"

    class Page:
        def locator(self, selector):
            return Body()

    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example.com",),
        min_action_delay=0,
        max_action_delay=0,
    )
    browser._page = Page()

    assert browser.challenge_kind(prefer_email=True) is None
    assert browser.challenge_kind(prefer_email=False) == "MFA"


def test_otp_email_wording_is_not_mfa_on_real_page():
    from playwright.sync_api import sync_playwright

    manager = sync_playwright().start()
    chrome = manager.chromium.launch(headless=True, channel="chrome")
    page = chrome.new_page()
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example",), headless=True
    )
    browser._playwright = manager
    browser._browser = chrome
    browser._page = page
    try:
        page.set_content(
            "<html><body><p>We sent a verification code to your "
            "email address.</p></body></html>"
        )
        assert browser.challenge_kind(prefer_email=True) is None
        assert browser.challenge_kind(prefer_email=False) is None
    finally:
        browser.close()


def test_fill_manual_falls_back_to_name_without_associated_label():
    from playwright.sync_api import sync_playwright

    manager = sync_playwright().start()
    chrome = manager.chromium.launch(headless=True, channel="chrome")
    page = chrome.new_page()
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example",),
        headless=True,
        min_action_delay=0,
        max_action_delay=0,
    )
    browser._playwright = manager
    browser._browser = chrome
    browser._page = page
    try:
        page.route(
            "https://register.example/**",
            lambda route: route.fulfill(
                status=200,
                content_type="text/html",
                body='<html><body><input name="givenNames"></body></html>',
            ),
        )
        page.goto("https://register.example/register")
        browser.fill_manual(["givenNames"], "Kai")
        assert page.locator('[name="givenNames"]').input_value() == "Kai"
    finally:
        browser.close()


def test_cloudflare_challenge_domain_is_allowed_for_verification():
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example",),
        min_action_delay=0,
        max_action_delay=0,
    )

    browser._assert_allowed(
        "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/x"
    )

    with pytest.raises(Exception):
        browser._assert_allowed("https://not-allowed.example/x")


def test_cloudflare_title_is_detected_without_body_text():
    from playwright.sync_api import sync_playwright

    manager = sync_playwright().start()
    chrome = manager.chromium.launch(headless=True, channel="chrome")
    page = chrome.new_page()
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example",), headless=True
    )
    browser._playwright = manager
    browser._browser = chrome
    browser._page = page
    try:
        page.set_content(
            "<html><head><title>Just a moment...</title></head>"
            "<body></body></html>"
        )
        assert browser.challenge_kind(prefer_email=True) == "CAPTCHA"
    finally:
        browser.close()


def test_cloudflare_checking_page_is_detected_as_challenge():
    class Body:
        def inner_text(self):
            return "Checking your browser before accessing the site"

    class Page:
        url = "https://register.example.com/"
        title = "Just a moment..."
        _html = "<html><body>Checking your browser</body></html>"

        def evaluate(self, script, *args):
            return {
                "captcha": True,
                "mfa": False,
                "email": False,
                "login": False,
            }

        def locator(self, selector):
            return Body()

    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example.com",),
        min_action_delay=0,
        max_action_delay=0,
    )
    browser._page = Page()

    assert browser.challenge_kind(prefer_email=True) == "CAPTCHA"


def test_captcha_widget_is_detected_without_body_text():
    from playwright.sync_api import sync_playwright

    manager = sync_playwright().start()
    chrome = manager.chromium.launch(headless=True, channel="chrome")
    page = chrome.new_page()
    page.route(
        "https://register.example/**",
        lambda route: route.fulfill(
            status=200,
            content_type="text/html",
            body=(
                '<html><body><div class="g-recaptcha" '
                'data-sitekey="synthetic"></div></body></html>'
            ),
        ),
    )
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example",), headless=True
    )
    browser._playwright = manager
    browser._browser = chrome
    browser._page = page
    try:
        page.goto("https://register.example/register")
        assert browser.challenge_kind() == "CAPTCHA"
        page.set_content(
            "<html><body><h1>Sign in</h1><input type='password'></body></html>"
        )
        assert browser.challenge_kind() == "LOGIN"
        page.set_content(
            "<html><body><h1>Create account</h1><a>Sign in</a>"
            "<input type='password'></body></html>"
        )
        assert browser.challenge_kind() is None
    finally:
        browser.close()


def test_registration_evidence_falls_back_to_success_page_hash():
    class Marker:
        def count(self):
            return 0

    class Body:
        def inner_text(self):
            return "Registration complete"

    class Page:
        url = "https://register.example.com/complete"

        def locator(self, selector):
            return Marker() if selector == "[data-account-id]" else Body()

    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example.com",),
        min_action_delay=0,
        max_action_delay=0,
    )
    browser._page = Page()
    browser._pre_click_text = "before submit"

    evidence = browser.registration_evidence("Registration complete")

    assert evidence is not None
    assert evidence.startswith("success-page:")


def test_browser_passes_configured_proxy(monkeypatch):
    manager = FakeManager()
    monkeypatch.setattr(
        "app.automation.registration_browser.sync_playwright",
        lambda: manager,
    )
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example.com",),
        min_action_delay=0,
        max_action_delay=0,
        proxy_url="http://127.0.0.1:7890",
    )
    browser._start()

    assert manager.playwright.chromium.launches[0]["proxy"] == {
        "server": "http://127.0.0.1:7890"
    }


def test_guard_records_main_frame_trust_expansion():
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example.com",),
        min_action_delay=0,
        max_action_delay=0,
    )
    main_frame = object()
    browser._page = SimpleNamespace(
        main_frame=main_frame, url="https://register.example.com/start"
    )

    class Request:
        url = "https://evil.example.net/start"
        resource_type = "document"
        frame = main_frame

    class Route:
        request = Request()
        aborted = False

        def abort(self):
            self.aborted = True

        def continue_(self):
            raise AssertionError("must not continue")

    route = Route()
    browser._guard_request(route)

    assert route.aborted is True
    assert browser.trust_expansion_required_host == "evil.example.net"
