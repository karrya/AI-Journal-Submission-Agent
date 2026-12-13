"""Versioned, explicit page contract for Editorial Manager automation."""

from __future__ import annotations

import re
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator

from app.schemas.common import InputModel


_FIXED_SELECTORS = frozenset(
    {
        "username",
        "password",
        "login",
        "account",
        "dom_version",
        "required_fields",
        "draft_id",
        "article_type",
        "title",
        "abstract",
        "keywords",
        "language",
        "save_metadata",
        "author_name",
        "author_corresponding",
        "save_authors",
        "declaration",
        "save_declarations",
        "upload",
        "review_article_type",
        "review_title",
        "review_abstract",
        "review_keywords",
        "review_language",
        "review_authors",
        "review_declarations",
        "review_files",
        "final_submit",
        "receipt_id",
        "receipt_status",
    }
)
_UPLOAD_SELECTORS = frozenset(
    {"upload:main_document", "upload:cover_letter", "upload:supplementary"}
)
_OPTIONAL_SELECTORS = frozenset({"author_gender", "login_error"})
_ALLOWED_SELECTORS = _FIXED_SELECTORS | _UPLOAD_SELECTORS | _OPTIONAL_SELECTORS
_DECLARATION_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def required_declaration_names(capability_config: dict | None) -> list[str]:
    configured = (capability_config or {}).get(
        "required_declarations", ["original_work"]
    )
    if (
        not isinstance(configured, list)
        or not configured
        or len(set(configured)) != len(configured)
        or any(not isinstance(item, str) or not _DECLARATION_NAME.fullmatch(item) for item in configured)
    ):
        raise ValueError("required declarations must be unique known field names")
    return list(configured)


_REGISTRATION_SELECTORS = frozenset(
    {
        "challenges",
        "display_name",
        "login_name",
        "password",
        "submit",
        "account_id",
        "status",
    }
)


def _relative_path(value: str) -> str:
    parsed = urlsplit(value)
    if (
        not value.startswith("/")
        or value.startswith("//")
        or parsed.scheme
        or parsed.netloc
        or parsed.query
        or parsed.fragment
        or "\\" in value
        or any(part in {"", ".", ".."} for part in parsed.path.split("/")[1:])
    ):
        raise ValueError("adapter paths must be clean site-relative paths")
    return value


class EditorialManagerRegistrationConfig(InputModel):
    path: str
    receipt_path: str
    selectors: dict[str, str]

    @field_validator("path", "receipt_path")
    @classmethod
    def validate_paths(cls, value: str) -> str:
        return _relative_path(value)

    @field_validator("path")
    @classmethod
    def reject_path_template(cls, value: str) -> str:
        if "{" in value or "}" in value:
            raise ValueError("registration path must be static")
        return value

    @field_validator("receipt_path")
    @classmethod
    def validate_receipt_template(cls, value: str) -> str:
        if value.count("{account_id}") != 1 or value.replace(
            "{account_id}", ""
        ).find("{") >= 0:
            raise ValueError("receipt_path requires one account_id placeholder")
        if "}" in value.replace("{account_id}", ""):
            raise ValueError("receipt_path contains an unknown placeholder")
        return value

    @field_validator("selectors")
    @classmethod
    def validate_registration_selectors(cls, value: dict[str, str]) -> dict[str, str]:
        if set(value) != _REGISTRATION_SELECTORS or any(
            not item or not item.strip() for item in value.values()
        ):
            raise ValueError("registration selectors must be complete and non-empty")
        return value


class EditorialManagerAdapterConfig(InputModel):
    adapter_version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    login_path: str
    new_submission_path: str
    draft_path: str
    receipt_path: str
    dom_version: str = Field(min_length=1)
    selectors: dict[str, str]
    required_declarations: list[str] = Field(min_length=1)
    author_gender_control: Literal["input", "select"] = "input"
    author_gender_values: dict[str, str] = Field(default_factory=dict)
    registration: EditorialManagerRegistrationConfig | None = None
    account_not_found_value: str | None = None
    invalid_credential_value: str | None = None

    @field_validator("login_path", "new_submission_path", "draft_path", "receipt_path")
    @classmethod
    def validate_relative_path(cls, value: str) -> str:
        return _relative_path(value)

    @field_validator("login_path", "new_submission_path")
    @classmethod
    def reject_static_path_templates(cls, value: str) -> str:
        if "{" in value or "}" in value:
            raise ValueError("only draft_path may contain a path template")
        return value

    @field_validator("draft_path", "receipt_path")
    @classmethod
    def validate_draft_template(cls, value: str) -> str:
        if value.count("{draft_id}") != 1 or value.replace(
            "{draft_id}", ""
        ).find("{") >= 0:
            raise ValueError("draft_path must contain only one draft_id placeholder")
        if "}" in value.replace("{draft_id}", ""):
            raise ValueError("draft_path contains an unknown placeholder")
        return value

    @field_validator("required_declarations")
    @classmethod
    def validate_declarations(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value) or any(
            not _DECLARATION_NAME.fullmatch(item) for item in value
        ):
            raise ValueError("required declarations must be unique known field names")
        return value

    @field_validator("selectors")
    @classmethod
    def validate_selectors(cls, value: dict[str, str]) -> dict[str, str]:
        unknown = set(value) - _ALLOWED_SELECTORS
        if unknown or any(not item or not item.strip() for item in value.values()):
            raise ValueError("selectors must use non-empty whitelisted entries")
        return value

    @model_validator(mode="after")
    def require_complete_page_contract(self):
        missing = _FIXED_SELECTORS - set(self.selectors)
        if missing:
            raise ValueError(
                f"Editorial Manager selector contract is incomplete: {sorted(missing)}"
            )
        for key, placeholder in (
            ("author_name", "{position}"),
            ("author_corresponding", "{position}"),
            ("declaration", "{name}"),
        ):
            if self.selectors[key].count(placeholder) != 1:
                raise ValueError(f"{key} selector requires one {placeholder} placeholder")
        if (
            "author_gender" in self.selectors
            and self.selectors["author_gender"].count("{position}") != 1
        ):
            raise ValueError("author_gender selector requires one {position} placeholder")
        if "author_gender" in self.selectors:
            expected_genders = {"male", "female", "other"}
            if set(self.author_gender_values) != expected_genders or any(
                not value.strip() for value in self.author_gender_values.values()
            ):
                raise ValueError(
                    "author_gender_values must map male, female and other explicitly"
                )
        elif self.author_gender_values:
            raise ValueError("author_gender_values require an author_gender selector")
        if self.account_not_found_value is not None and "login_error" not in self.selectors:
            raise ValueError("account_not_found_value requires a login_error selector")
        return self
