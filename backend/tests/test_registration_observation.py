from app.automation.registration_browser import VisibleRegistrationBrowser
from app.automation.registration_observation import detect_signals, sanitize_url


class FakeFrame:
    name = ""
    url = "https://register.example.com/start"

    def evaluate(self, script):
        return {
            "controls": [
                {
                    "role": "input",
                    "label": "Email synthetic-login",
                    "input_type": "email",
                    "required": True,
                    "options": [],
                    "disabled": False,
                }
            ],
            "buttons": [{"label": "Next", "role": "button", "enabled": True}],
            "errors": ["Ada Lovelace is already registered"],
            "heading": "Create account",
        }


class FakePage:
    url = "https://register.example.com/start?token=abc123#fragment"
    main_frame = FakeFrame()
    frames = [FakeFrame()]

    def title(self):
        return "Register"


def test_observe_structured_redacts_sensitive_values_and_url():
    browser = VisibleRegistrationBrowser(allowed_hosts=("register.example.com",))
    browser._page = FakePage()

    observation = browser.observe_structured(
        sensitive_values=("synthetic-login", "Ada Lovelace")
    )

    assert observation.url == "https://register.example.com/start"
    assert "[REDACTED]" in observation.controls[0].label
    assert "[REDACTED]" in observation.errors[0]
    assert "synthetic-login" not in observation.model_dump_json()
    assert "Ada Lovelace" not in observation.model_dump_json()
    assert observation.buttons[0].label == "Next"


def test_detect_signals_recognizes_challenge_and_email_prompts():
    signals = detect_signals(
        "Please complete the CAPTCHA to continue",
        controls=(),
        buttons=(),
    )
    assert signals.captcha is True

    email_signals = detect_signals(
        "Check your email to verify your registration",
        controls=(),
        buttons=(),
    )
    assert email_signals.email_verification is True


def test_sanitize_url_strips_query_and_fragment():
    assert (
        sanitize_url("https://register.example.com/start?token=abc123#fragment")
        == "https://register.example.com/start"
    )
