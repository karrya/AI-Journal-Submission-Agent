"""Resolve model field keys exclusively from frozen submission material."""

from __future__ import annotations

import re
from typing import Any

from app.automation.adapters import AdapterExecutionError, FrozenUpload

_AUTHOR_FIELD = re.compile(r"^author\.([1-9][0-9]*)\.([a-z][a-z0-9_]*)$")
_METADATA_FIELDS = frozenset(
    {
        "title",
        "abstract",
        "keywords",
        "article_type",
        "subject_field",
        "language",
        "funding_statement",
        "funding_number",
        "funding_name",
        "publication_statement",
        "acknowledgements",
        "author_contributions",
        "clinical_trial_number",
        "conflict_of_interest_statement",
        "ethics_statement",
        "data_availability_statement",
        "notes",
    }
)
_AUTHOR_FIELDS = frozenset(
    {
        "given_name",
        "middle_name",
        "family_name",
        "display_name",
        "orcid",
        "email",
        "phone_country_code",
        "phone_number",
        "gender",
        "salutation",
        "institution_name",
        "department",
        "position_title",
        "address_line1",
        "address_line2",
        "city",
        "region",
        "postal_code",
        "country_code",
        "is_corresponding",
    }
)


class SubmissionValueResolver:
    def __init__(self, context):
        self.context = context

    @staticmethod
    def _error(code: str, message: str) -> AdapterExecutionError:
        return AdapterExecutionError(message, retryable=False, code=code)

    @staticmethod
    def _string(value: Any, field_key: str) -> str | bool:
        if value is None:
            return ""
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value
        if field_key == "keywords" and isinstance(value, list) and all(
            isinstance(item, str) for item in value
        ):
            return ", ".join(value)
        raise SubmissionValueResolver._error(
            "SUBMISSION_DATA_INCOMPLETE", f"冻结字段 {field_key} 的类型无效"
        )

    def value(self, field_key: str) -> str | bool:
        if field_key == "login_name":
            return self.context.login_name
        if field_key in {"secret", "confirm_secret"}:
            return self.context.secret
        if field_key in _METADATA_FIELDS:
            return self._string(self.context.metadata.get(field_key), field_key)
        if field_key in self.context.declarations:
            return bool(self.context.declarations[field_key])
        match = _AUTHOR_FIELD.fullmatch(field_key)
        if match is None:
            raise self._error(
                "SUBMISSION_DATA_INCOMPLETE", f"未知投稿字段 {field_key}"
            )
        position = int(match.group(1))
        name = match.group(2)
        if name not in _AUTHOR_FIELDS:
            raise self._error(
                "SUBMISSION_DATA_INCOMPLETE", f"未知作者字段 {field_key}"
            )
        author = next(
            (
                item
                for item in self.context.authors
                if item.get("position") == position
            ),
            None,
        )
        if author is None:
            raise self._error(
                "SUBMISSION_DATA_INCOMPLETE", f"稿件不包含作者位置 {position}"
            )
        return self._string(author.get(name), field_key)

    def upload(self, file_id: str) -> FrozenUpload:
        for upload in self.context.files:
            if upload.file_id and upload.file_id == file_id:
                return upload
        raise self._error(
            "SUBMISSION_FILE_NOT_FROZEN", "文件不属于本次冻结材料或缺少稳定 ID"
        )
