from typing import Literal

from pydantic import Field, TypeAdapter

from app.schemas.common import InputModel


class OpenAction(InputModel):
    kind: Literal["open"]
    url: str = Field(max_length=2048)


class FillAction(InputModel):
    kind: Literal["fill"]
    field_key: Literal["given_name", "middle_name", "family_name", "login_name", "secret"]
    labels: tuple[str, ...] = Field(min_length=1, max_length=8)


class ClickAction(InputModel):
    kind: Literal["click"]
    labels: tuple[str, ...] = Field(min_length=1, max_length=8)


class FinishAction(InputModel):
    kind: Literal["finish"]
    success_marker: str = Field(min_length=2, max_length=200)


class HandoffAction(InputModel):
    kind: Literal["handoff"]
    reason: Literal["DATA_INCOMPLETE", "FORM_CHANGED", "CAPTCHA", "MFA", "SUBMISSION_UNKNOWN"]


_ACTION_ADAPTER: TypeAdapter = TypeAdapter(
    OpenAction | FillAction | ClickAction | FinishAction | HandoffAction
)


class _RegistrationActionTypeAdapter:
    @staticmethod
    def model_validate(value):
        return _ACTION_ADAPTER.validate_python(value)

    @staticmethod
    def validate_python(value):
        return _ACTION_ADAPTER.validate_python(value)


RegistrationAction = _RegistrationActionTypeAdapter()
