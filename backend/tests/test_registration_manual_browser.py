from types import SimpleNamespace

from app.automation.manual_browser import (
    _cdp_page_ready,
    _manual_entry_url,
    fill_registration_page,
    login_first_then_prepare,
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
    def __init__(self, observations, *, challenge=None, bodies=None):
        self.observations = list(observations)
        self.bodies = list(bodies or [])
        self.index = 0
        self.fills = []
        self.selects = []
        self.clicks = []
        self.waits = []
        self.challenge = challenge

    def observe_structured(self, *, sensitive_values=()):
        return self.observations[min(self.index, len(self.observations) - 1)]

    def body_text(self):
        if not self.bodies:
            return ""
        return self.bodies[min(self.index, len(self.bodies) - 1)]

    def fill(self, labels, value, frame_path=""):
        self.fills.append((labels[0], value))

    def select(self, labels, option, frame_path=""):
        self.selects.append((labels[0], option))

    def click(self, labels, frame_path=""):
        self.clicks.append(labels[0])
        self.index += 1

    def wait(self, seconds):
        self.waits.append(seconds)

    def challenge_kind(self, *, prefer_email=True):
        return self.challenge


def observation(
    *,
    controls,
    buttons,
    url="https://register.example/start",
    title="Register",
    heading="",
    errors=(),
):
    return RegistrationObservation(
        url=url,
        title=title,
        heading=heading,
        controls=tuple(controls),
        buttons=tuple(ObservedButton(label=label) for label in buttons),
        errors=tuple(errors),
    )


def control(
    label,
    *,
    input_type="text",
    required=False,
    autocomplete=None,
    options=(),
    role="input",
):
    return ObservedControl(
        role=role,
        label=label,
        input_type=input_type,
        required=required,
        autocomplete=autocomplete,
        options=tuple(options),
    )


def test_continue_button_accepts_duplicate_image_next_buttons():
    browser = FakeBrowser(
        [
            observation(
                controls=[control("USER_FIRSTNAME", required=True)],
                buttons=["next", "next"],
            )
        ]
    )
    result = fill_registration_page(browser, data())

    assert "next" in browser.clicks
    assert result.stopped_reason in {"FILLED", "NO_FILLABLE_FIELDS"}


def test_selects_salutation_prefix_from_author_academic_profile():
    browser = FakeBrowser(
        [
            observation(
                controls=[
                    control(
                        "USER_SALUTATION",
                        input_type="",
                        options=(
                            "--- Select One ---",
                            "Dr.",
                            "Prof.",
                            "Ms.",
                            "Mr.",
                            "Miss",
                            "Mrs.",
                            "Mx.",
                        ),
                        role="select",
                    ),
                    control("USER_FIRSTNAME", required=True),
                ],
                buttons=["Next"],
            )
        ]
    )
    data_with_title = RegistrationData(
        task_id="task-prefix",
        login_name="synthetic-login",
        secret="classified-secret",
        profile={
            "given_name": "Kai",
            "family_name": "Li",
            "display_name": "Kai Li",
            "professional_title_en": "Associate Professor",
            "professional_title_zh": "副教授",
            "degree_en": "Master's degree",
            "gender": "female",
        },
        portal_url="https://register.example/start",
        allowed_hosts=("register.example",),
        adapter_code="",
        adapter_version="",
    )

    fill_registration_page(browser, data_with_title)

    assert ("USER_SALUTATION", "Prof.") in browser.selects
    assert all(option == "Prof." for _, option in browser.selects)
    assert ("USER_FIRSTNAME", "Kai") in browser.fills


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


def test_login_success_stops_before_registration():
    browser = FakeBrowser(
        [
            observation(
                url="https://idp.springernature.com/gateway",
                controls=[control("Email address", input_type="email", required=True)],
                buttons=["Continue"],
            ),
            observation(
                url="https://idp.springernature.com/gateway/password",
                controls=[
                    control(
                        "Please enter your password",
                        input_type="password",
                        required=True,
                    )
                ],
                buttons=["Sign in"],
            ),
            observation(
                url="https://submission.springernature.com/new-submission/40328/3",
                controls=[],
                buttons=[],
                title="Author Main Menu",
            ),
        ],
        bodies=["", "", "Sign out"],
    )

    result = login_first_then_prepare(browser, data())

    assert result.outcome == "LOGGED_IN"
    assert ("Email address", "synthetic-login") in browser.fills
    assert ("Please enter your password", "classified-secret") in browser.fills
    assert browser.clicks == ["Continue", "Sign in"]
    assert result.evidence == "existing-account:submission.springernature.com"


def test_not_registered_opens_registration_form():
    browser = FakeBrowser(
        [
            observation(
                url="https://idp.springernature.com/gateway",
                controls=[control("Email address", input_type="email", required=True)],
                buttons=["Continue"],
            ),
            observation(
                url="https://idp.springernature.com/gateway/register",
                controls=[
                    control("givenNames", required=True),
                    control("familyName", required=True),
                    control("password", input_type="password", required=True),
                    control("confirmPassword", input_type="password", required=True),
                    control("acceptedTermsAndConditions", input_type="checkbox"),
                ],
                buttons=["Register"],
                title="Create account",
            ),
        ],
        bodies=["", "Create account"],
    )

    result = login_first_then_prepare(browser, data())

    assert result.outcome == "REGISTRATION_FORM_READY"
    assert ("givenNames", "Kai") in browser.fills
    assert ("familyName", "Li") in browser.fills
    assert ("password", "classified-secret") in browser.fills
    assert "Sign in" not in browser.clicks
    assert "Register" not in browser.clicks


def test_wrong_password_does_not_fall_through_to_registration():
    browser = FakeBrowser(
        [
            observation(
                url="https://idp.springernature.com/gateway",
                controls=[control("Email address", input_type="email", required=True)],
                buttons=["Continue"],
            ),
            observation(
                url="https://idp.springernature.com/gateway/password",
                controls=[
                    control(
                        "Please enter your password",
                        input_type="password",
                        required=True,
                    )
                ],
                buttons=["Sign in"],
            ),
            observation(
                url="https://idp.springernature.com/gateway/password",
                controls=[
                    control(
                        "Please enter your password",
                        input_type="password",
                        required=True,
                    )
                ],
                buttons=["Sign in"],
                errors=["The username or password is incorrect."],
            ),
        ],
        bodies=[
            "",
            "",
            "The username or password is incorrect.",
        ],
    )

    result = login_first_then_prepare(browser, data())

    assert result.outcome == "LOGIN_FAILED"
    assert browser.clicks == ["Continue", "Sign in"]
    assert not any(label == "givenNames" for label, _ in browser.fills)


def test_login_with_chinese_field_labels():
    browser = FakeBrowser(
        [
            observation(
                url="https://idp.example/gateway",
                controls=[control("邮箱", input_type="text", required=True)],
                buttons=["继续"],
            ),
            observation(
                url="https://idp.example/gateway/password",
                controls=[control("密码", input_type="password", required=True)],
                buttons=["继续"],
            ),
            observation(
                url="https://submission.example/new-submission/1",
                controls=[],
                buttons=[],
                title="Wiley Authors",
            ),
        ],
        bodies=["", "", "退出登录"],
    )

    result = login_first_then_prepare(browser, data())

    assert result.outcome == "LOGGED_IN"
    assert ("邮箱", "synthetic-login") in browser.fills
    assert ("密码", "classified-secret") in browser.fills
    assert browser.clicks == ["继续", "继续"]


def test_cdp_page_ready_accepts_loaded_page_and_rejects_challenge():
    assert _cdp_page_ready(
        {
            "title": "ScholarOne Manuscripts",
            "url": "https://mc.manuscriptcentral.com/hk_jab",
        },
        "mc.manuscriptcentral.com",
    )
    assert not _cdp_page_ready(
        {
            "title": "Just a moment...",
            "url": "https://mc.manuscriptcentral.com/hk_jab",
        },
        "mc.manuscriptcentral.com",
    )
    assert not _cdp_page_ready(
        {"title": "Other", "url": "https://other.example/"},
        "mc.manuscriptcentral.com",
    )


def test_login_page_with_create_account_link_opens_and_fills_registration_form():
    login_page = observation(
        controls=[
            control("USERID"),
            control("PASSWORD", input_type="password", required=True),
        ],
        buttons=["Log In", "Create An Account"],
        url="https://mc.manuscriptcentral.com/hk_jab",
        title="ScholarOne Manuscripts",
    )
    register_form = observation(
        controls=[
            control("USER_FIRSTNAME", required=True),
            control("USER_LASTNAME", required=True),
            control("USER_EMAIL1", required=True),
            control("USER_EMAIL2"),
            control("CC_EMAIL1"),
            control("USER_EMAIL_CONFIRM1"),
            control("PASSWORD", input_type="password", required=True),
        ],
        buttons=["Next"],
        url="https://mc.manuscriptcentral.com/site/hk_jab/account/create-account",
        title="Welcome to ScholarOne Manuscripts (TM)",
    )
    browser = FakeBrowser(
        [login_page, register_form],
        bodies=["", "Create account"],
    )

    result = login_first_then_prepare(browser, data())

    assert result.outcome == "REGISTRATION_FORM_READY"
    assert ("USER_FIRSTNAME", "Kai") in browser.fills
    assert ("USER_LASTNAME", "Li") in browser.fills
    assert ("USER_EMAIL1", "synthetic-login") in browser.fills
    assert ("USER_EMAIL_CONFIRM1", "synthetic-login") in browser.fills
    assert not any(
        label in {"USER_EMAIL2", "CC_EMAIL1"} for label, _ in browser.fills
    )
    assert ("PASSWORD", "classified-secret") in browser.fills
    assert browser.clicks == ["Create An Account", "Next"]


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


def test_login_ignores_invisible_challenge_when_password_form_is_present():
    browser = FakeBrowser(
        [
            observation(
                url="https://idp.example/gateway",
                controls=[control("邮箱", input_type="text", required=True)],
                buttons=["继续"],
            ),
            observation(
                url="https://idp.example/gateway/password",
                controls=[control("密码", input_type="password", required=True)],
                buttons=["继续"],
            ),
            observation(
                url="https://submission.example/new-submission/1",
                controls=[],
                buttons=[],
                title="Wiley Authors",
            ),
        ],
        bodies=["", "", "退出登录"],
        challenge="CAPTCHA",
    )

    result = login_first_then_prepare(browser, data())

    assert result.outcome == "LOGGED_IN"
    assert ("邮箱", "synthetic-login") in browser.fills
    assert ("密码", "classified-secret") in browser.fills


def test_fill_ignores_invisible_challenge_when_form_is_present():
    browser = FakeBrowser(
        [
            observation(
                controls=[
                    control("email_address", required=True),
                    control("givenNames", required=True),
                ],
                buttons=["Register"],
            )
        ],
        challenge="CAPTCHA",
    )

    result = fill_registration_page(browser, data())

    assert result.stopped_reason == "FILLED"
    assert ("email_address", "synthetic-login") in browser.fills


def test_stops_without_filling_when_challenge_is_present():
    browser = FakeBrowser(
        [observation(controls=[], buttons=["Verify"])],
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


def address_data():
    return RegistrationData(
        task_id="task-address",
        login_name="synthetic-login",
        secret="classified-secret",
        profile={
            "given_name": "Fang",
            "family_name": "Han",
            "display_name": "Kai Li",
            "address_line1": "Synthetic Street 1",
            "address_line2": "Synthetic District",
            "city": "Synthetic City",
            "region": "Henan",
            "postal_code": "000000",
            "country_code": "CN",
            "phone_number": "synthetic-phone",
        },
        portal_url="https://register.example/start",
        allowed_hosts=("register.example",),
        adapter_code="",
        adapter_version="",
    )


def test_fills_address_page_including_selects_and_numbered_lines():
    browser = FakeBrowser(
        [
            observation(
                controls=[
                    control("Address:", required=True),
                    control("ADDRESS_21"),
                    control("City:", required=True),
                    control(
                        "State/Province:",
                        input_type="",
                        role="select",
                        options=("--- Select One ---", "Henan", "Hunan"),
                    ),
                    control("Postal Code:", required=True),
                    control(
                        "Country/Region",
                        input_type="",
                        role="select",
                        options=("--- Select One ---", "China", "United States"),
                    ),
                    control("Phone:"),
                    control("FAX1"),
                    control("ADDRESS_12"),
                    control("CITY2"),
                ],
                buttons=["Next"],
            )
        ]
    )

    result = fill_registration_page(browser, address_data())

    assert ("Address:", "Synthetic Street 1") in browser.fills
    assert ("ADDRESS_21", "Synthetic District") in browser.fills
    assert ("City:", "Synthetic City") in browser.fills
    assert ("Postal Code:", "000000") in browser.fills
    assert ("Phone:", "synthetic-phone") in browser.fills
    assert ("State/Province:", "Henan") in browser.selects
    assert ("Country/Region", "China") in browser.selects
    assert not any(label == "FAX1" for label, _ in browser.fills)
    assert not any(label in {"ADDRESS_12", "CITY2"} for label, _ in browser.fills)
    assert result.stopped_reason == "FILLED"


def test_fills_confirmation_email_and_skips_secondary_email():
    browser = FakeBrowser(
        [
            observation(
                controls=[
                    control("Email:", input_type="email", required=True),
                    control("Confirm Email:", input_type="email", required=True),
                    control("Secondary Email:", input_type="email"),
                    control("CC Email:", input_type="email"),
                    control("Password:", input_type="password", required=True),
                    control("Confirm Password:", input_type="password", required=True),
                ],
                buttons=["Create Account"],
            )
        ]
    )

    fill_registration_page(browser, data())

    assert ("Email:", "synthetic-login") in browser.fills
    assert ("Confirm Email:", "synthetic-login") in browser.fills
    assert ("Password:", "classified-secret") in browser.fills
    assert ("Confirm Password:", "classified-secret") in browser.fills
    assert not any(
        label in {"Secondary Email:", "CC Email:"} for label, _ in browser.fills
    )


def test_fills_editorial_manager_fields_and_stops_before_password_submit():
    profile = {
        "given_name": "Fang",
        "middle_name": "Ai",
        "family_name": "Han",
        "display_name": "Kai Li",
        "salutation": "Prof.",
        "degree_en": "Master's degree",
        "position_title": "associate professor",
        "institution_name": "Zhengzhou Sias University",
        "department": "School of Physical Education",
        "address_line1": "Synthetic Street 1",
        "city": "Xinzheng",
        "region": "Henan",
        "postal_code": "000000",
        "country_code": "CN",
    }
    em_data = RegistrationData(
        task_id="task-em",
        login_name="synthetic-login",
        secret="classified-secret",
        profile=profile,
        portal_url="https://www.editorialmanager.com/jmmb/login.asp",
        allowed_hosts=("www.editorialmanager.com",),
        adapter_code="",
        adapter_version="",
    )
    browser = FakeBrowser(
        [
            observation(
                controls=[
                    control("Enter preferred user name *", required=True),
                    control("Password *", input_type="password", required=True),
                    control("Re-type Password *", input_type="password", required=True),
                    control("Title *", required=True),
                    control("Given/First Name *", required=True),
                    control("Middle Name"),
                    control("Family/Last Name *", required=True),
                    control("Degree"),
                    control("Telephone Number"),
                    control("Position"),
                    control("Institution *", required=True),
                    control("Department"),
                    control("Street Address"),
                    control("City"),
                    control("State or Province"),
                    control("Zip or Postal Code"),
                    control(
                        "Country or Region *",
                        input_type="",
                        role="select",
                        options=("Please select from the list below", "CHINA"),
                    ),
                ],
                buttons=["Continue >>"],
            )
        ]
    )

    result = fill_registration_page(browser, em_data)

    assert ("Enter preferred user name *", "synthetic-login") in browser.fills
    assert ("Password *", "classified-secret") in browser.fills
    assert ("Re-type Password *", "classified-secret") in browser.fills
    assert ("Title *", "Prof.") in browser.fills
    assert ("Degree", "Master's degree") in browser.fills
    assert ("Position", "associate professor") in browser.fills
    assert ("Institution *", "Zhengzhou Sias University") in browser.fills
    assert ("City", "Xinzheng") in browser.fills
    assert ("State or Province", "Henan") in browser.fills
    assert ("Country or Region *", "CHINA") in browser.selects
    assert browser.clicks == []
    assert result.stopped_reason == "FILLED"
