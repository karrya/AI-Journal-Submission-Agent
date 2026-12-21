"""Typed, secret-free actions proposed by the universal submission model."""

from typing import Literal

from pydantic import Field, TypeAdapter

from app.schemas.common import InputModel


class TargetedAction(InputModel):
    control_id: str = Field(min_length=1, max_length=100)
    observation_id: str = Field(min_length=1, max_length=100)


class FillAction(TargetedAction):
    kind: Literal["fill"]
    field_key: str = Field(
        pattern=r"^[a-z][a-z0-9_]*(?:\.[1-9][0-9]*\.[a-z][a-z0-9_]*)?$"
    )


class SelectAction(TargetedAction):
    kind: Literal["select"]
    field_key: str = Field(
        pattern=r"^[a-z][a-z0-9_]*(?:\.[1-9][0-9]*\.[a-z][a-z0-9_]*)?$"
    )
    option: str = Field(min_length=1, max_length=200)


class CheckAction(TargetedAction):
    kind: Literal["check"]
    field_key: str = Field(
        pattern=r"^[a-z][a-z0-9_]*(?:\.[1-9][0-9]*\.[a-z][a-z0-9_]*)?$"
    )
    checked: bool


class ClickAction(TargetedAction):
    kind: Literal["click"]
    intent: Literal["next", "previous", "save_draft", "build_review", "sign_in"]


class UploadAction(TargetedAction):
    kind: Literal["upload"]
    submission_file_id: str = Field(min_length=1, max_length=64)


class WaitAction(InputModel):
    kind: Literal["wait"]
    max_seconds: int = Field(ge=1, le=30)


class ReviewReadyAction(TargetedAction):
    kind: Literal["review_ready"]


class ReceiptAction(TargetedAction):
    kind: Literal["receipt"]
    status_control_id: str = Field(min_length=1, max_length=100)


class HandoffAction(InputModel):
    kind: Literal["handoff"]
    reason: Literal[
        "DATA_INCOMPLETE",
        "FORM_CHANGED",
        "CAPTCHA",
        "MFA",
        "TERMS_NOT_AUTHORIZED",
        "TRUST_EXPANSION_REQUIRED",
        "AMBIGUOUS_MAPPING",
    ]


class FinalSubmitAction(TargetedAction):
    kind: Literal["final_submit"]


_ACTION_ADAPTER: TypeAdapter = TypeAdapter(
    FillAction
    | SelectAction
    | CheckAction
    | ClickAction
    | UploadAction
    | WaitAction
    | ReviewReadyAction
    | ReceiptAction
    | HandoffAction
    | FinalSubmitAction
)


class _SubmissionActionTypeAdapter:
    @staticmethod
    def model_validate(value):
        return _ACTION_ADAPTER.validate_python(value)

    @staticmethod
    def validate_python(value):
        return _ACTION_ADAPTER.validate_python(value)


SubmissionAction = _SubmissionActionTypeAdapter()
