from app.automation.registration_challenge import RegistrationChallengeWaiter


class FakeClock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value


class FakeSleeper:
    def __init__(self, clock):
        self.clock = clock

    def __call__(self, seconds):
        self.clock.value += seconds


class FakeChallengeBrowser:
    def __init__(self, kinds, *, closes_after=None):
        self.kinds = list(kinds)
        self.closes_after = closes_after
        self.calls = 0
        self.front_calls = 0

    def bring_to_front(self):
        self.front_calls += 1

    def challenge_kind(self, *, prefer_email=True):
        self.calls += 1
        if not self.kinds:
            return None
        return self.kinds.pop(0)

    def is_closed(self):
        return self.closes_after is not None and self.calls >= self.closes_after


def test_waiter_brings_browser_forward_and_clears_without_modal_handoff():
    clock = FakeClock()
    browser = FakeChallengeBrowser(["CAPTCHA", "CAPTCHA", None])
    checkpoints = []
    waiter = RegistrationChallengeWaiter(
        poll_seconds=2, timeout_seconds=10, clock=clock, sleeper=FakeSleeper(clock)
    )

    result = waiter.wait(browser=browser, checkpoint=checkpoints.append, kind="CAPTCHA")

    assert result.outcome == "CLEARED"
    assert browser.front_calls == 1
    assert checkpoints[0]["current_step"] == "WAITING_CAPTCHA"


def test_waiter_returns_timeout_without_clicking_or_reloading():
    clock = FakeClock()
    browser = FakeChallengeBrowser(["CAPTCHA"] * 20)
    waiter = RegistrationChallengeWaiter(
        poll_seconds=2, timeout_seconds=5, clock=clock, sleeper=FakeSleeper(clock)
    )

    result = waiter.wait(
        browser=browser, checkpoint=lambda value: None, kind="CAPTCHA"
    )

    assert result.outcome == "TIMEOUT"
    assert browser.calls < 5


def test_waiter_stops_when_browser_closes():
    clock = FakeClock()
    browser = FakeChallengeBrowser(["CAPTCHA", "CAPTCHA"], closes_after=1)
    waiter = RegistrationChallengeWaiter(
        poll_seconds=2, timeout_seconds=10, clock=clock, sleeper=FakeSleeper(clock)
    )

    result = waiter.wait(
        browser=browser, checkpoint=lambda value: None, kind="CAPTCHA"
    )

    assert result.outcome == "BROWSER_CLOSED"
