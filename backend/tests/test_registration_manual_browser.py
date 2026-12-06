from types import SimpleNamespace

from app.automation.manual_browser import (
    _manual_entry_url,
    fill_registration_page,
)
from app.automation.registration_contracts import RegistrationData
from app.automation.registration_observation import (
    ObservedButton,
    ObservedControl,
    RegistrationObservation,
)


def data():
    return RegistrationData(
        task_id="task-manual",
        login_name="synthetic-login",
        secret="classified-secret",
        profile={
            "given_name": "Kai",
            "family_name": "Li",
            "display_name": "Kai Li",
        },
        portal_url="https://register.example/start",
        allowed_hosts=("register.example",),
        adapter_code="",
        adapter_version="",
    )


class FakeBrowser:
    def __init__(self, observations, *, challenge=None):
        self.observations = list(observations)
        self.index = 0
        self.fills = []
        self.clicks = []
        self.waits = []
        self.challenge = challenge

    def observe_structured(self, *, sensitive_values=()):
        return self.observations[min(self.index, len(self.observations) - 1)]

    def fill(self, labels, value, frame_path=""):
        self.fills.append((labels[0], value))

    def click(self, labels, frame_path=""):
        self.clicks.append(labels[0])
        self.index += 1

    def wait(self, seconds):
        self.waits.append(seconds)

    def challenge_kind(self, *, prefer_email=True):
        return self.challenge


def observation(*, controls, buttons):
    return RegistrationObservation(
        url="https://register.example/start",
        title="Register",
        controls=tuple(controls),
        buttons=tuple(ObservedButton(label=label) for label in buttons),
    )


def control(label, *, input_type="text", required=False, autocomplete=None):
    return ObservedControl(
        label=label,
        input_type=input_type,
        required=required,
        autocomplete=autocomplete,
    )


def test_manual_entry_prefers_stable_submission_target():
    portal = SimpleNamespace(final_url="https://www.editorialmanager.com/agge")
    journal = SimpleNamespace(
        submission_url=(
            "https://idp-personal-authenticator.springernature.com/gateway?"
            "response_type=code&context_code=40328&target_redirect_uri="
            "https%3A%2F%2Fsubmission.springernature.com%2Fnew-submission"
            "%2F40328%2F3"
        )
    )

    url, host, trust = _manual_entry_url(portal, journal)

    assert url == "https://submission.springernature.com/new-submission/40328/3"
    assert host == "submission.springernature.com"
    assert any("springernature.com" in domain for domain in trust)


def test_fills_email_then_personal_details_and_stops_before_register():
    browser = FakeBrowser(
        [
            observation(
                controls=[
                    control("email_address", required=True),
                ],
                buttons=["Continue >>"],
            ),
            observation(
                controls=[
                    control("givenNames", required=True),
                    control("familyName", required=True),
                    control("password", input_type="password", required=True),
                    control("confirmPassword", input_type="password", required=True),
                    control("acceptedTermsAndConditions", input_type="checkbox"),
                ],
                buttons=["Register"],
            ),
        ]
    )

    result = fill_registration_page(browser, data())

    assert browser.fills == [
        ("email_address", "synthetic-login"),
        ("givenNames", "Kai"),
        ("familyName", "Li"),
        ("password", "classified-secret"),
        ("confirmPassword", "classified-secret"),
    ]
    assert browser.clicks == ["Continue >>"]
    assert "Register" not in browser.clicks
    assert result.stopped_reason == "FILLED"
    assert "classified-secret" not in str(result.filled_fields)


def test_rejects_optional_cookies_before_filling():
    browser = FakeBrowser(
        [
            observation(
                controls=[],
                buttons=["Reject optional cookies", "Continue"],
            ),
            observation(
                controls=[control("email_address", required=True)],
                buttons=["Continue >>"],
            ),
            observation(
                controls=[
                    control("givenNames", required=True),
                    control("familyName", required=True),
                ],
                buttons=["Register"],
            ),
        ]
    )

    result = fill_registration_page(browser, data())

    assert browser.clicks[0] == "Reject optional cookies"
    assert ("email_address", "synthetic-login") in browser.fills
    assert result.stopped_reason == "FILLED"


def test_stops_without_filling_when_challenge_is_present():
    browser = FakeBrowser(
        [observation(controls=[control("email_address")], buttons=["Continue"])],
        challenge="CAPTCHA",
    )

    result = fill_registration_page(browser, data())

    assert browser.fills == []
    assert browser.clicks == []
    assert result.stopped_reason == "CHALLENGE"


def test_does_not_advance_when_required_control_is_unmapped():
    browser = FakeBrowser(
        [
            observation(
                controls=[
                    control("email_address", required=True),
                    control("title", required=True),
                ],
                buttons=["Continue >>"],
            )
        ]
    )

    result = fill_registration_page(browser, data())

    assert browser.fills == [("email_address", "synthetic-login")]
    assert browser.clicks == []
    assert result.stopped_reason == "REQUIRED_UNKNOWN_FIELDS"


def test_uses_display_name_when_stored_given_and_family_match():
    browser = FakeBrowser(
        [
            observation(
                controls=[
                    control("givenNames", required=True),
                    control("familyName", required=True),
                ],
                buttons=["Register"],
            )
        ]
    )
    duplicated = RegistrationData(
        task_id="task-manual",
        login_name="synthetic-login",
        secret="classified-secret",
        profile={
            "given_name": "Li",
            "family_name": "Li",
            "display_name": "Kai Li",
        },
        portal_url="https://register.example/start",
        allowed_hosts=("register.example",),
        adapter_code="",
        adapter_version="",
    )

    fill_registration_page(browser, duplicated)

    assert ("givenNames", "Kai") in browser.fills
    assert ("familyName", "Li") in browser.fills
