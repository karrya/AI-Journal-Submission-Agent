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


def test_browser_can_relax_robots_for_ai_registration():
    class Checker:
        def __init__(self):
            self.calls = []

        def assert_allowed(self, url, *, respect_robots=True):
            self.calls.append(respect_robots)
            if respect_robots:
                raise UrlSecurityError("robots 规则禁止访问该路径")

    checker = Checker()
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example.com",),
        allow_robots_denied=True,
        url_checker=checker,
        min_action_delay=0,
        max_action_delay=0,
    )

    browser._assert_url_checker("https://register.example.com/start")

    assert checker.calls == [True, False]

    strict_checker = Checker()
    strict = VisibleRegistrationBrowser(
        allowed_hosts=("register.example.com",),
        url_checker=strict_checker,
        min_action_delay=0,
        max_action_delay=0,
    )
    with pytest.raises(UrlSecurityError):
        strict._assert_url_checker("https://register.example.com/start")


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


def test_body_text_handles_page_with_secondary_body_element():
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
        page.set_content("<html><body><p>Main content</p></body></html>")
        page.evaluate(
            "() => { const extra = document.createElement('body'); document.documentElement.appendChild(extra); }"
        )
        assert browser._body_text() == "Main content"
    finally:
        browser.close()


def test_click_falls_back_to_visible_image_button_without_accessible_text():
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
                body=(
                    "<html><body>"
                    "<button type='button' onclick=\"document.body.dataset.clicked='yes'\">"
                    "<img src='/images/en_US/buttons/next.gif' border='0'></button>"
                    "<button type='button'><img src='/images/en_US/buttons/next.gif'></button>"
                    "</body></html>"
                ),
            ),
        )
        page.goto("https://register.example/start")
        browser.click(["next"])
        assert page.locator("body").get_attribute("data-clicked") == "yes"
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


def test_browser_follows_replacement_page_when_original_page_closes():
    from playwright.sync_api import sync_playwright

    manager = sync_playwright().start()
    chrome = manager.chromium.launch(headless=True, channel="chrome")
    context = chrome.new_context()
    original = context.new_page()
    replacement = context.new_page()
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example",), headless=True
    )
    browser._playwright = manager
    browser._browser = chrome
    browser._context = context
    browser._page = original
    try:
        original.close()

        assert not browser.is_closed()
        assert browser._page is replacement

        replacement.close()
        assert browser.is_closed()
    finally:
        browser.close()


def test_visible_browser_resolves_unlabeled_controls_by_label_name_and_nearby_text():
    from playwright.sync_api import sync_playwright

    html = (
        "<html><body><form><table>"
        "<tr><td><p>Address:</p></td>"
        "<td><input name='ADDRESS_11' id='ADDRESS_11'></td></tr>"
        "<tr><td>&nbsp;</td>"
        "<td><input name='ADDRESS_21' id='ADDRESS_21'></td></tr>"
        "<tr><td><p>City:</p></td>"
        "<td><input name='CITY1' id='CITY1'></td></tr>"
        "<tr><td><p>Country/Region</p></td>"
        "<td><select name='COUNTRY1' id='COUNTRY1'>"
        "<option value='0'>--- Select One ---</option>"
        "<option value='1'>United States</option>"
        "<option value='44'>China</option></select></td></tr>"
        "<tr><td><p>Accept</p></td>"
        "<td><input type='checkbox' name='AGREE1' id='AGREE1'></td></tr>"
        "</table></form></body></html>"
    )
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
                status=200, content_type="text/html", body=html
            ),
        )
        page.goto("https://register.example/address")
        browser.fill(["Address:"], "Synthetic Street 1")
        browser.fill(["ADDRESS_21"], "Synthetic District")
        browser.fill(["City:"], "Synthetic City")
        browser.select(["COUNTRY1"], "china")
        browser.select(["Country/Region"], "United States")
        browser.check(["Accept"])

        assert page.locator('[name="ADDRESS_11"]').input_value() == "Synthetic Street 1"
        assert page.locator('[name="ADDRESS_21"]').input_value() == "Synthetic District"
        assert page.locator('[name="CITY1"]').input_value() == "Synthetic City"
        assert page.locator('[name="COUNTRY1"]').input_value() == "1"
        assert page.locator('[name="AGREE1"]').is_checked()

        observation = browser.observe_structured()
        labels = [item.label for item in observation.controls]
        assert "Address:" in labels
        assert "ADDRESS_21" in labels
        assert "City:" in labels
        assert "Country/Region" in labels
    finally:
        browser.close()


def test_observation_does_not_use_preceding_link_as_input_label():
    from playwright.sync_api import sync_playwright

    html = (
        "<html><body>"
        "<a href='#' id='createAccount'>Create an Account</a>"
        "<input type='text' name='USERID' id='USERID'>"
        "<input type='password' name='PASSWORD' id='PASSWORD'>"
        "<a href='#' id='logInButton'>Log In</a>"
        "</body></html>"
    )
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
                status=200, content_type="text/html", body=html
            ),
        )
        page.goto("https://register.example/login")
        observation = browser.observe_structured()
        labels = [item.label for item in observation.controls]
        assert "USERID" in labels
        assert "PASSWORD" in labels
        assert "Create an Account" not in labels
    finally:
        browser.close()


def test_observation_truncates_overlong_labels_instead_of_failing():
    from playwright.sync_api import sync_playwright

    long_text = " ".join(["biomechanics"] * 40)
    html = (
        "<html><body><table><tr><td><p>" + long_text + "</p></td>"
        "<td><input name='FIELD1'></td></tr></table></body></html>"
    )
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
                status=200, content_type="text/html", body=html
            ),
        )
        page.goto("https://register.example/address")
        observation = browser.observe_structured()
        assert observation.controls
        assert all(len(control.label) <= 200 for control in observation.controls)
    finally:
        browser.close()


def test_observation_flags_unchecked_required_privacy_checkbox_until_checked():
    from playwright.sync_api import sync_playwright

    html = (
        "<html><body><table><tr>"
        "<td><img src='/images/en_US/icons/required.gif'>"
        "<input type='checkbox' name='TC_AGREED' id='TC_AGREED'></td>"
        "<td>Yes, I have read and now acknowledge the linked privacy policies.</td>"
        "</tr></table></body></html>"
    )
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
                status=200, content_type="text/html", body=html
            ),
        )
        page.goto("https://register.example/user-id-password")
        observation = browser.observe_structured()
        control = next(
            item for item in observation.controls if item.input_type == "checkbox"
        )
        assert "privacy" in control.label.lower()
        assert control.required is True
        assert control.checked is False
        assert observation.signals.consent_acknowledgement_required is True

        page.locator("#TC_AGREED").check()
        checked = browser.observe_structured()
        assert checked.signals.consent_acknowledgement_required is False
    finally:
        browser.close()


def test_observation_reads_checkbox_label_from_next_cell_and_flags_consent():
    from playwright.sync_api import sync_playwright

    html = (
        "<html><body><table><tr>"
        "<td><input type='checkbox' name='answer1'>"
        "<span style='color:#FF0000;'>*</span></td>"
        "<td><span>I acknowledge that my personal information will be "
        "processed in accordance with the Privacy Policy.</span></td>"
        "</tr></table></body></html>"
    )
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
                status=200, content_type="text/html", body=html
            ),
        )
        page.goto("https://register.example/confirm")
        observation = browser.observe_structured()
        control = next(
            item for item in observation.controls if item.input_type == "checkbox"
        )
        assert "acknowledge" in control.label.lower()
        assert control.required is True
        assert control.checked is False
        assert observation.signals.consent_acknowledgement_required is True

        page.locator('[name="answer1"]').check()
        checked = browser.observe_structured()
        assert checked.signals.consent_acknowledgement_required is False
    finally:
        browser.close()


def test_observation_includes_visible_dialog_text_and_hides_hidden_dialogs():
    from playwright.sync_api import sync_playwright

    html = (
        "<html><body>"
        "<div class='ui-dialog' style='display:none'>Hidden dialog</div>"
        "<div class='ui-dialog'>Warning Proceed with this Institution anyway?</div>"
        "<button>OK</button>"
        "</body></html>"
    )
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
                status=200, content_type="text/html", body=html
            ),
        )
        page.goto("https://register.example/form")
        observation = browser.observe_structured()
        assert any(
            "Proceed with this Institution" in error
            for error in observation.errors
        )
        assert not any("Hidden dialog" in error for error in observation.errors)
    finally:
        browser.close()


def test_multiple_visible_browsers_share_playwright_driver():
    first = VisibleRegistrationBrowser(
        allowed_hosts=("register.example",),
        headless=True,
        min_action_delay=0,
        max_action_delay=0,
    )
    second = None
    try:
        first._start()
        second = VisibleRegistrationBrowser(
            allowed_hosts=("register.example",),
            headless=True,
            min_action_delay=0,
            max_action_delay=0,
        )
        second._start()
        assert first._playwright is second._playwright
        assert first._page is not None
        assert second._page is not None
    finally:
        first.close()
        if second is not None:
            second.close()


def test_observation_restricts_controls_and_buttons_to_visible_dialog():
    from playwright.sync_api import sync_playwright

    html = (
        "<html><body>"
        "<button>Continue >></button>"
        "<div class='ui-dialog'>Warning: Proceed anyway?"
        "<button>OK</button><button>Cancel</button></div>"
        "</body></html>"
    )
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
                status=200, content_type="text/html", body=html
            ),
        )
        page.goto("https://register.example/form")
        observation = browser.observe_structured()
        labels = [button.label for button in observation.buttons]
        assert "OK" in labels
        assert "Cancel" in labels
        assert "Continue >>" not in labels
    finally:
        browser.close()
