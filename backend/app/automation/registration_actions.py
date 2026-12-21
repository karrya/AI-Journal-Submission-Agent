from typing import Literal

from pydantic import Field, TypeAdapter

from app.schemas.common import InputModel

FieldKey = Literal[
    "given_name",
    "middle_name",
    "family_name",
    "display_name",
    "orcid",
    "salutation",
    "degree",
    "login_name",
    "secret",
    "confirm_secret",
    "phone_country_code",
    "phone_number",
    "institution_name",
    "department",
    "position_title",
    "address_line1",
    "address_line2",
    "city",
    "region",
    "postal_code",
    "country_code",
    "title",
    "preferred_name",
]

ClickIntent = Literal[
    "next",
    "continue",
    "back",
    "previous",
    "register",
    "create_account",
    "sign_up",
    "sign_in",
    "verify",
    "resend",
    "accept_terms",
    "finish",
]


class OpenAction(InputModel):
    kind: Literal["open"]
    url: str = Field(max_length=2048)


class FillAction(InputModel):
    kind: Literal["fill"]
    field_key: FieldKey
    labels: tuple[str, ...] = Field(min_length=1, max_length=8)
    frame_path: str = Field(default="", max_length=500)


class SelectAction(InputModel):
    kind: Literal["select"]
    field_key: FieldKey
    option: str = Field(min_length=1, max_length=200)
    labels: tuple[str, ...] = Field(min_length=1, max_length=8)
    frame_path: str = Field(default="", max_length=500)


class CheckAction(InputModel):
    kind: Literal["check"]
    intent: Literal["accept_terms"]
    labels: tuple[str, ...] = Field(min_length=1, max_length=8)
    frame_path: str = Field(default="", max_length=500)


class ClickAction(InputModel):
    kind: Literal["click"]
    intent: ClickIntent | None = None
    labels: tuple[str, ...] = Field(min_length=1, max_length=8)
    frame_path: str = Field(default="", max_length=500)


class WaitAction(InputModel):
    kind: Literal["wait"]
    max_seconds: int = Field(ge=1, le=30)


class FinishAction(InputModel):
    kind: Literal["finish"]
    success_marker: str = Field(min_length=2, max_length=200)


class HandoffAction(InputModel):
    kind: Literal["handoff"]
    reason: Literal[
        "DATA_INCOMPLETE",
        "FORM_CHANGED",
        "CAPTCHA",
        "MFA",
        "SUBMISSION_UNKNOWN",
        "TERMS_NOT_AUTHORIZED",
        "EMAIL_AMBIGUOUS",
        "TRUST_EXPANSION_REQUIRED",
        "ROBOTS",
    ]


_ACTION_ADAPTER: TypeAdapter = TypeAdapter(
    OpenAction
    | FillAction
    | SelectAction
    | CheckAction
    | ClickAction
    | WaitAction
    | FinishAction
    | HandoffAction
)


class _RegistrationActionTypeAdapter:
    @staticmethod
    def model_validate(value):
        return _ACTION_ADAPTER.validate_python(value)

    @staticmethod
    def validate_python(value):
        return _ACTION_ADAPTER.validate_python(value)


RegistrationAction = _RegistrationActionTypeAdapter()
