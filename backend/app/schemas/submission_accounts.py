"""Secret-free journal account API contracts."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, SecretStr, model_validator

from app.schemas.common import InputModel, OutputModel, Page

JournalAccountStatus = Literal[
    "pending_verification", "active", "locked", "disabled"
]


class JournalAccountCreate(InputModel):
    author_id: UUID
    portal_id: UUID
    login_name: str = Field(min_length=1, max_length=255)
    password: SecretStr = Field(min_length=1, max_length=1024)


class JournalAccountUpdate(InputModel):
    status: JournalAccountStatus | None = None
    password: SecretStr | None = Field(default=None, min_length=1, max_length=1024)

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set:
            raise ValueError("至少需要提供一个可修改字段")
        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("账号状态不能为空")
        if "password" in self.model_fields_set and self.password is None:
            raise ValueError("账号密码不能为空")
        return self


class JournalAccountResponse(OutputModel):
    id: UUID
    author_id: UUID
    portal_id: UUID
    login_name: str
    status: JournalAccountStatus
    has_session: bool
    last_login_at: datetime | None
    last_verified_at: datetime | None
    created_at: datetime
    updated_at: datetime
    created_by: UUID | None


JournalAccountPage = Page[JournalAccountResponse]
