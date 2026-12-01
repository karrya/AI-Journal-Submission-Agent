import pytest
from pydantic import ValidationError

from app.automation.registration_actions import (
    CheckAction,
    ClickAction,
    FillAction,
    FinishAction,
    HandoffAction,
    OpenAction,
    RegistrationAction,
)
from app.automation.registration_contracts import RegistrationAutomationError
from app.automation.registration_policy import ActionContext, RegistrationActionPolicy


def action_context(**overrides):
    values = {
        "allowed_hosts": ("register.example",),
        "filled_keys": frozenset(),
    }
    return ActionContext(**(values | overrides))


def test_policy_rejects_script_and_arbitrary_model_value():
    with pytest.raises(ValidationError):
        RegistrationAction.model_validate(
            {
                "kind": "fill",
                "field_key": "given_name",
                "labels": ["Given name"],
                "value": "injected",
            }
        )


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "open", "url": "javascript:alert(1)"},
        {"kind": "open", "url": "https://register.example/start", "script": "alert(1)"},
        {"kind": "fill", "field_key": "arbitrary", "labels": ["Name"]},
        {"kind": "click", "labels": ["Next"], "selector": "button:nth-child(2)"},
        {"kind": "fill", "field_key": "secret", "labels": ["Password"], "script": "alert(1)"},
    ],
)
def test_action_schema_rejects_unsafe_or_unknown_fields(payload):
    with pytest.raises((ValidationError, RegistrationAutomationError)):
        action = RegistrationAction.validate_python(payload)
        RegistrationActionPolicy().validate(action, action_context())


@pytest.mark.parametrize(
    "url",
    [
        "http://register.example/start",
        "https://outside.example/start",
        "https://register.example.evil.example/start",
        "https://register.example@outside.example/start",
        "https://register.example:444/start",
        "https://register.example:invalid/start",
        "https:///start",
        "javascript:alert(1)",
    ],
)
def test_policy_rejects_non_https_or_cross_origin_open(url):
    action = OpenAction(kind="open", url=url)

    with pytest.raises(RegistrationAutomationError) as caught:
        RegistrationActionPolicy().validate(action, action_context())

    assert caught.value.code == "PLATFORM_DOMAIN_NOT_ALLOWED"


def test_policy_rejects_cross_origin_open():
    policy = RegistrationActionPolicy()
    with pytest.raises(RegistrationAutomationError) as caught:
        policy.validate(
            OpenAction(kind="open", url="https://outside.example/start"),
            ActionContext(allowed_hosts=("register.example",), filled_keys=frozenset()),
        )
    assert caught.value.code == "PLATFORM_DOMAIN_NOT_ALLOWED"


def test_policy_accepts_https_open_on_exact_allowed_host_and_default_port():
    action = OpenAction(kind="open", url="https://REGISTER.EXAMPLE:443/start?from=portal")

    assert RegistrationActionPolicy().validate(action, action_context()) is action


@pytest.mark.parametrize(
    "field_key", ["given_name", "middle_name", "family_name", "login_name", "secret"]
)
def test_fill_action_exposes_only_an_allowed_field_key(field_key):
    action = RegistrationAction.validate_python(
        {"kind": "fill", "field_key": field_key, "labels": ["Field"]}
    )

    assert isinstance(action, FillAction)
    assert action.field_key == field_key
    assert not hasattr(action, "value")
    assert RegistrationActionPolicy().validate(action, action_context()) is action


@pytest.mark.parametrize("field_key", ["arbitrary", "ssn", "credit_card"])
def test_action_schema_rejects_unapproved_field_keys(field_key):
    with pytest.raises(ValidationError):
        RegistrationAction.validate_python(
            {"kind": "fill", "field_key": field_key, "labels": ["Field"]}
        )


def test_fill_action_accepts_generic_field_keys():
    for field_key in (
        "display_name",
        "orcid",
        "confirm_secret",
        "phone_country_code",
        "phone_number",
        "institution_name",
        "department",
        "position_title",
        "city",
        "postal_code",
        "country_code",
        "title",
        "preferred_name",
    ):
        action = RegistrationAction.validate_python(
            {"kind": "fill", "field_key": field_key, "labels": ["Field"]}
        )
        assert isinstance(action, FillAction)
        assert action.field_key == field_key


def test_fill_action_accepts_optional_frame_path():
    action = RegistrationAction.validate_python(
        {
            "kind": "fill",
            "field_key": "given_name",
            "labels": ["Given name"],
            "frame_path": "main-frame",
        }
    )
    assert action.frame_path == "main-frame"


def test_select_action_requires_an_option():
    action = RegistrationAction.validate_python(
        {
            "kind": "select",
            "field_key": "country_code",
            "option": "United Kingdom",
            "labels": ["Country"],
        }
    )
    assert action.kind == "select"
    assert action.option == "United Kingdom"


def test_check_action_accepts_only_terms_intent():
    action = RegistrationAction.validate_python(
        {"kind": "check", "intent": "accept_terms", "labels": ["I agree"]}
    )
    assert action.kind == "check"
    with pytest.raises(ValidationError):
        RegistrationAction.validate_python(
            {"kind": "check", "intent": "subscribe", "labels": ["Newsletter"]}
        )


def test_wait_action_is_bounded():
    assert RegistrationAction.validate_python(
        {"kind": "wait", "max_seconds": 5}
    ).max_seconds == 5
    with pytest.raises(ValidationError):
        RegistrationAction.validate_python({"kind": "wait", "max_seconds": 0})
    with pytest.raises(ValidationError):
        RegistrationAction.validate_python({"kind": "wait", "max_seconds": 31})


def test_click_intent_is_whitelisted():
    action = RegistrationAction.validate_python(
        {"kind": "click", "intent": "verify", "labels": ["Verify email"]}
    )
    assert action.intent == "verify"
    with pytest.raises(ValidationError):
        RegistrationAction.validate_python(
            {"kind": "click", "intent": "delete_account", "labels": ["Delete"]}
        )


@pytest.mark.parametrize(
    "label", ["Next", "Back", "Continue", "Previous", "Register", "Create Account", "Sign Up"]
)
def test_policy_allows_only_navigation_and_registration_clicks(label):
    action = ClickAction(kind="click", labels=(label,))

    assert RegistrationActionPolicy().validate(action, action_context()) is action


@pytest.mark.parametrize(
    "label",
    [
        "Submit Manuscript",
        "Delete",
        "Purchase",
        "Subscribe",
        "Submit",
        "Pay Now",
        "Register and Submit Manuscript",
    ],
)
def test_policy_rejects_non_registration_final_actions(label):
    action = ClickAction(kind="click", labels=(label,))

    with pytest.raises(RegistrationAutomationError) as caught:
        RegistrationActionPolicy().validate(action, action_context())

    assert caught.value.code == "AI_ACTION_NOT_ALLOWED"


def test_policy_rejects_dangerous_label_hidden_among_navigation_labels():
    action = ClickAction(kind="click", labels=("Next", "Delete"))

    with pytest.raises(RegistrationAutomationError) as caught:
        RegistrationActionPolicy().validate(action, action_context())

    assert caught.value.code == "AI_ACTION_NOT_ALLOWED"


def test_finish_action_requires_a_bounded_success_marker():
    action = RegistrationAction.validate_python(
        {"kind": "finish", "success_marker": "Account created"}
    )

    assert isinstance(action, FinishAction)
    assert action.success_marker == "Account created"
    assert RegistrationActionPolicy().validate(action, action_context()) is action


@pytest.mark.parametrize("success_marker", ["", " ", "x", "x" * 201])
def test_finish_action_rejects_missing_or_unbounded_success_marker(success_marker):
    with pytest.raises(ValidationError):
        RegistrationAction.validate_python(
            {"kind": "finish", "success_marker": success_marker}
        )


@pytest.mark.parametrize(
    "reason",
    [
        "DATA_INCOMPLETE",
        "FORM_CHANGED",
        "CAPTCHA",
        "MFA",
        "SUBMISSION_UNKNOWN",
        "TERMS_NOT_AUTHORIZED",
        "EMAIL_AMBIGUOUS",
        "TRUST_EXPANSION_REQUIRED",
        "ROBOTS",
    ],
)
def test_handoff_action_accepts_only_known_reasons(reason):
    action = RegistrationAction.validate_python({"kind": "handoff", "reason": reason})

    assert isinstance(action, HandoffAction)
    assert RegistrationActionPolicy().validate(action, action_context()) is action


def test_handoff_action_rejects_unknown_reason():
    with pytest.raises(ValidationError):
        RegistrationAction.validate_python({"kind": "handoff", "reason": "IGNORE_CAPTCHA"})


def test_policy_rejects_step_limit_and_action_loop():
    policy = RegistrationActionPolicy()
    action = ClickAction(kind="click", labels=("Next",))
    with pytest.raises(RegistrationAutomationError, match="上限") as step_error:
        policy.validate(
            action,
            ActionContext(
                allowed_hosts=("register.example",), filled_keys=frozenset(), step_count=12
            ),
        )
    assert step_error.value.code == "AI_STEP_LIMIT"

    with pytest.raises(RegistrationAutomationError, match="循环") as loop_error:
        policy.validate(
            action,
            ActionContext(
                allowed_hosts=("register.example",),
                filled_keys=frozenset(),
                recent_actions=("click:Next", "click:Next", "click:Next"),
            ),
        )
    assert loop_error.value.code == "AI_ACTION_LOOP"


def test_policy_allows_step_before_limit_and_non_repeating_actions():
    policy = RegistrationActionPolicy()
    action = ClickAction(kind="click", labels=("Next",))

    assert (
        policy.validate(
            action,
            action_context(step_count=11, recent_actions=("click:Back", "click:Next")),
        )
        is action
    )


def test_policy_allows_subdomain_of_generic_trust_domain():
    action = OpenAction(kind="open", url="https://auth.example.com/register")
    context = ActionContext(
        allowed_hosts=("register.example.com",),
        filled_keys=frozenset(),
        trust_domains=("example.com",),
    )
    assert RegistrationActionPolicy().validate(action, context) is action


def test_policy_rejects_cross_registrable_domain_even_with_intent():
    action = ClickAction(kind="click", intent="register", labels=("Register",))
    context = ActionContext(
        allowed_hosts=("register.example.com",),
        filled_keys=frozenset(),
        trust_domains=("example.com",),
    )
    assert RegistrationActionPolicy().validate(action, context) is action

    evil = OpenAction(kind="open", url="https://evil.example.net/register")
    with pytest.raises(RegistrationAutomationError) as caught:
        RegistrationActionPolicy().validate(evil, context)
    assert caught.value.code == "PLATFORM_DOMAIN_NOT_ALLOWED"


def test_policy_rejects_dangerous_label_even_with_safe_intent():
    action = ClickAction(
        kind="click", intent="continue", labels=("Delete draft and continue",)
    )
    with pytest.raises(RegistrationAutomationError) as caught:
        RegistrationActionPolicy().validate(action, action_context())
    assert caught.value.code == "AI_ACTION_NOT_ALLOWED"


def test_policy_requires_terms_authorization_for_terms_checkbox():
    check = CheckAction(
        kind="check", intent="accept_terms", labels=("I agree to the terms",)
    )
    with pytest.raises(RegistrationAutomationError) as caught:
        RegistrationActionPolicy().validate(check, action_context())
    assert caught.value.code == "AI_ACTION_NOT_ALLOWED"

    assert (
        RegistrationActionPolicy().validate(
            check, action_context(terms_authorized=True)
        )
        is check
    )


def test_policy_rejects_consent_label_with_non_terms_intent():
    action = ClickAction(
        kind="click", intent="continue", labels=("I agree and continue",)
    )
    with pytest.raises(RegistrationAutomationError) as caught:
        RegistrationActionPolicy().validate(action, action_context())
    assert caught.value.code == "AI_ACTION_NOT_ALLOWED"
    assert (
        RegistrationActionPolicy().validate(
            action, action_context(terms_authorized=True)
        )
        is action
    )


def test_policy_requires_terms_authorization_for_terms_click():
    action = ClickAction(
        kind="click", intent="accept_terms", labels=("Accept and continue",)
    )
    with pytest.raises(RegistrationAutomationError):
        RegistrationActionPolicy().validate(action, action_context())
    assert (
        RegistrationActionPolicy().validate(
            action, action_context(terms_authorized=True)
        )
        is action
    )


def test_policy_accepts_explicit_verify_and_resend_intents():
    for intent, label in (("verify", "Verify email"), ("resend", "Resend email")):
        action = ClickAction(kind="click", intent=intent, labels=(label,))
        assert (
            RegistrationActionPolicy().validate(action, action_context()) is action
        )


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "click", "labels": []},
        {"kind": "click", "labels": ["Next"] * 9},
        {"kind": "fill", "field_key": "given_name", "labels": []},
        {"kind": "fill", "field_key": "given_name", "labels": ["Name"] * 9},
    ],
)
def test_label_alternatives_are_required_and_bounded(payload):
    with pytest.raises(ValidationError):
        RegistrationAction.validate_python(payload)
