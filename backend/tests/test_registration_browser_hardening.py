from app.automation.registration_browser import VisibleRegistrationBrowser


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
