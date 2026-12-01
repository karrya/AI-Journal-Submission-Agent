import pytest

from app.automation.registration_browser import VisibleRegistrationBrowser
from app.automation.registration_contracts import RegistrationAutomationError


class FakeLocator:
    def __init__(self, text, *, url="https://register.example/continue"):
        self.text = text
        self.url = url
        self.clicks = 0

    def count(self):
        return 1

    @property
    def first(self):
        return self

    def inner_text(self):
        return self.text

    def evaluate(self, script):
        return self.url

    def click(self):
        self.clicks += 1


class EmptyLocator:
    def inner_text(self):
        return ""


class FakePage:
    url = "https://register.example/start"

    def __init__(self, locator):
        self.button = locator

    def get_by_role(self, role, name, exact=False):
        return self.button

    def locator(self, selector):
        return EmptyLocator()


def test_click_rejects_dangerous_resolved_button_text():
    locator = FakeLocator("Delete draft and continue")
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example",),
        min_action_delay=0,
        max_action_delay=0,
    )
    browser._page = FakePage(locator)

    with pytest.raises(RegistrationAutomationError) as caught:
        browser.click(("Continue",))

    assert caught.value.code == "AI_ACTION_NOT_ALLOWED"
    assert locator.clicks == 0
