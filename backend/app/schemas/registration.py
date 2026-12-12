"""Typed, credential-free contracts for registration resources."""

from datetime import datetime
from typing import TYPE_CHECKING, Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.schemas.common import InputModel, OutputModel, Page

if TYPE_CHECKING:
    from app.models import Publisher


class RegistrationTaskCreate(InputModel):
    author_id: UUID
    publisher_id: UUID
    journal_id: UUID
    authorization_id: UUID
    registration_email_id: UUID = Field(title="注册邮箱 ID")
    confirm_registration_email: Literal[True] = Field(title="确认使用所选注册邮箱")
    platform_code: str | None = Field(default=None, max_length=64)
    entry_url: str | None = Field(default=None, max_length=2048, title="注册入口 URL")
    entry_source: Literal["DISCOVERED", "USER_PROVIDED"] | None = Field(
        default=None, title="入口来源"
    )
    idempotency_key: str = Field(min_length=16, max_length=128)

    @model_validator(mode="after")
    def validate_entry_source(self):
        if self.entry_source == "USER_PROVIDED" and not self.entry_url:
            raise ValueError("USER_PROVIDED 必须提供 entry_url")
        if self.entry_url and self.entry_source not in {None, "USER_PROVIDED"}:
            raise ValueError("entry_url 只能与 USER_PROVIDED 一起使用")
        return self


class RegistrationTaskResponse(OutputModel):
    id: UUID
    author_id: UUID
    publisher_id: UUID
    journal_id: UUID
    platform_code: str
    task_status: str
    current_step: str | None
    retryable: bool
    created_at: datetime
    entry_source: str | None = Field(default=None, title="入口来源")
    channel_mode: str | None = Field(default=None, title="执行通道")
    trust_domain_set: list[str] | None = Field(default=None, title="受信域集合")
    mailbox_authorized: bool = Field(default=False, title="是否已授权邮箱验证")
    already_registered: bool = Field(default=False, title="是否已注册")


RegistrationTaskPage = Page[RegistrationTaskResponse]


class RegistrationAccountItem(OutputModel):
    author_id: UUID
    author_name: str
    publisher_id: UUID
    publisher_name: str
    journal_id: UUID | None
    journal_name: str
    registration_email: str
    result: Literal["SUCCESS", "FAILED", "PENDING", "CANCELLED"]
    task_status: str
    current_step: str | None
    last_activity_at: datetime
    success_count: int
    failed_count: int
    cancelled_count: int
    total_count: int


RegistrationAccountPage = Page[RegistrationAccountItem]


class ManualRegistrationConfirmRequest(InputModel):
    evidence_ref: str = Field(
        min_length=1, max_length=255, title="人工注册证据"
    )


class ManualBrowserResponse(OutputModel):
    status: Literal["STARTED", "FOCUSED", "CDP_STARTED"]


class RegistrationHandoffResponse(OutputModel):
    task_id: UUID
    reason: str
    manual_url: str
    browser_handoff_id: str | None
    current_step: str
    resumable: bool


class MailboxAuthorizationCreate(InputModel):
    author_id: UUID
    authorization_id: UUID
    mailbox_email: str = Field(min_length=1, max_length=254)
    imap_host: str = Field(min_length=1, max_length=255)
    imap_port: int = Field(default=993, ge=1, le=65535)
    use_tls: bool = True
    username: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=1024)


class MailboxAuthorizationResponse(OutputModel):
    id: UUID
    author_id: UUID
    provider: str
    masked_email: str
    imap_host: str
    imap_port: int
    use_tls: bool
    status: str
    last_used_at: datetime | None
    created_at: datetime


class MailboxAuthorizationListResponse(OutputModel):
    items: list[MailboxAuthorizationResponse]


class RegistrationConfirmationChallengeResponse(OutputModel):
    author_id: UUID
    author_name: str
    publisher_id: UUID
    publisher_name: str
    journal_id: UUID | None
    journal_name: str
    registration_email: str
    result: Literal["SUCCESS", "FAILED", "PENDING", "CANCELLED"]
    task_status: str
    current_step: str | None
    last_activity_at: datetime
    success_count: int
    failed_count: int
    cancelled_count: int
    total_count: int


RegistrationAccountPage = Page[RegistrationAccountItem]


class ManualRegistrationConfirmRequest(InputModel):
    evidence_ref: str = Field(
        min_length=1, max_length=255, title="人工注册证据"
    )


class ManualBrowserResponse(OutputModel):
    status: Literal["STARTED", "FOCUSED", "CDP_STARTED"]


class RegistrationHandoffResponse(OutputModel):
    task_id: UUID
    reason: str
    manual_url: str
    browser_handoff_id: str | None
    current_step: str
    resumable: bool


class MailboxAuthorizationCreate(InputModel):
    author_id: UUID
    authorization_id: UUID
    mailbox_email: str = Field(min_length=1, max_length=254)
    imap_host: str = Field(min_length=1, max_length=255)
    imap_port: int = Field(default=993, ge=1, le=65535)
    use_tls: bool = True
    username: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=1024)


class MailboxAuthorizationResponse(OutputModel):
    id: UUID
    author_id: UUID
    provider: str
    masked_email: str
    imap_host: str
    imap_port: int
    use_tls: bool
    status: str
    last_used_at: datetime | None
    created_at: datetime


class MailboxAuthorizationListResponse(OutputModel):
    items: list[MailboxAuthorizationResponse]


class RegistrationConfirmationChallengeResponse(OutputModel):
    id: UUID
    token: str
    summary_hash: str = Field(min_length=64, max_length=64)


class RegistrationConfirmationRequest(InputModel):
    confirmation_id: UUID
    token: str = Field(min_length=1, max_length=512)
    summary_hash: str = Field(min_length=64, max_length=64)


class RegistrationHandoffRequest(InputModel):
    reason: Literal["captcha", "mfa", "email_verification"]


class PublisherSupportResponse(OutputModel):
    id: UUID
    publisher_id: UUID
    publisher_code: str
    display_name: str
    support_status: str
    support_level: str
    official_domains: list[str] | None
    notes: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_publisher(cls, publisher: "Publisher") -> "PublisherSupportResponse":
        code = publisher.registration_code
        status = publisher.registration_support_status
        level = publisher.registration_support_level
        if code is None or status is None or level is None:
            raise ValueError("注册支持配置不完整")
        return cls(
            id=UUID(publisher.id),
            publisher_id=UUID(publisher.id),
            publisher_code=code,
            display_name=publisher.name,
            support_status=status,
            support_level=level,
            official_domains=publisher.registration_official_domains,
            notes=publisher.registration_notes,
            created_at=publisher.created_at,
            updated_at=publisher.updated_at,
        )


class PublisherSupportListResponse(OutputModel):
    items: list[PublisherSupportResponse]
