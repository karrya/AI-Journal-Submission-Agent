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


class _RegistrationActionTypeAdapter(TypeAdapter):
    def model_validate(self, value):
        return self.validate_python(value)


RegistrationAction = _RegistrationActionTypeAdapter(
    OpenAction | FillAction | ClickAction | FinishAction | HandoffAction
)
