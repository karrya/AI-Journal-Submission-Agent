"""Credential-free registration catalog, task, and admin APIs."""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.deps import Principal, get_principal, require_csrf
from app.automation.manual_browser import manual_browser_launcher
from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import AppError
from app.models import (
    Journal,
    JournalSubmissionPortal,
    Publisher,
    Role,
    UserRole,
    utc_now,
)
from app.repositories.registration import RegistrationRepository
from app.schemas.common import ErrorResponse, InputModel
from app.schemas.identification import JournalOption, JournalOptionsResponse, SubmissionPortalResponse
from app.schemas.registration import (
    MailboxAuthorizationCreate,
    MailboxAuthorizationListResponse,
    MailboxAuthorizationResponse,
    ManualBrowserResponse,
    ManualRegistrationConfirmRequest,
    PublisherSupportListResponse,
    PublisherSupportResponse,
    RegistrationAccountPage,
    RegistrationConfirmationChallengeResponse,
    RegistrationConfirmationRequest,
    RegistrationHandoffRequest,
    RegistrationHandoffResponse,
    RegistrationReconcile,
    RegistrationTaskCreate,
    RegistrationTaskPage,
    RegistrationTaskResponse,
)
from app.services.audit import AuditService
from app.services.registration import RegistrationService
from app.services.registration_mailbox import (
    MailboxAuthorizationService,
    mask_email,
)

router = APIRouter(prefix="/api/v1", tags=["registration"])
VALIDATION_RESPONSE: dict[int | str, dict[str, Any]] = {422: {"model": ErrorResponse}}
_CONFIG_AUDIT_FIELDS = frozenset(
    {
        "publisher_code",
        "journal_id",
        "platform_code",
        "normalized_host",
        "verification_status",
        "access_status",
        "support_status",
        "support_level",
        "adapter_code",
        "adapter_name",
        "adapter_version",
        "adapter_support_status",
        "adapter_allowed_domains",
        "adapter_last_verified_at",
        "disabled_reason",
    }
)
SupportStatus = Literal["SUPPORTED", "TESTING", "DISABLED"]
PublisherCode = Literal[
    "SPRINGER_NATURE", "ELSEVIER", "WILEY", "TAYLOR_FRANCIS", "SAGE"
]


class PublisherSupportConfig(InputModel):
    publisher_code: PublisherCode
    display_name: str = Field(min_length=1, max_length=255)
    support_status: SupportStatus
    support_level: Literal["V0_1", "V0_2"]
    official_domains: list[str] | None = Field(default=None, max_length=100)
    notes: str | None = Field(default=None, max_length=2000)


class RegistrationPortalCreate(InputModel):
    final_url: str = Field(min_length=1, max_length=2048)
    platform_code: str = Field(min_length=1, max_length=50)
    adapter_code: str = Field(min_length=1, max_length=100)
    adapter_name: str = Field(min_length=1, max_length=255)
    adapter_version: str = Field(min_length=1, max_length=64)
    adapter_allowed_domains: list[str] = Field(min_length=1, max_length=100)
    adapter_verification_notes: str = Field(min_length=1, max_length=2000)
    verification_confirmed: Literal[True]


class RegistrationPortalUpdate(InputModel):
    adapter_code: str | None = Field(default=None, min_length=1, max_length=100)
    adapter_name: str | None = Field(default=None, min_length=1, max_length=255)
    adapter_version: str | None = Field(default=None, min_length=1, max_length=64)
    adapter_support_status: SupportStatus | None = None
    adapter_allowed_domains: list[str] | None = Field(default=None, max_length=100)
    adapter_last_verified_at: datetime | None = None
    adapter_verification_notes: str | None = Field(default=None, max_length=2000)
    support_status: SupportStatus | None = None
    disabled_reason: str | None = Field(default=None, max_length=1000)

    @field_validator("adapter_last_verified_at")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("adapter_last_verified_at 必须包含时区信息")
        return value

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set:
            raise ValueError("至少需要提供一个可修改字段")
        return self


def registration_service(
    db: Session, principal: Principal, request: Request
) -> RegistrationService:
    return RegistrationService(
        db,
        principal.user,
        request.state.request_id,
        generic_ai_enabled=get_settings().registration_generic_ai_enabled,
    )


def _config_audit(
    db: Session,
    principal: Principal,
    request: Request,
    *,
    action: str,
    target_type: str,
    target_id: str,
    result: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    error: AppError | None = None,
) -> None:
    AuditService(db).record(
        actor_user_id=principal.user.id,
        actor_type="user",
        category="business",
        action=action,
        target_type=target_type,
        target_id=target_id,
        request_id=request.state.request_id,
        result=result,
        before=before,
        after=after,
        allowed_fields=_CONFIG_AUDIT_FIELDS,
        error_code=error.code if error else None,
        error_message=error.message if error else None,
    )


def _failed_config(
    db: Session,
    principal: Principal,
    request: Request,
    *,
    action: str,
    target_type: str,
    target_id: str,
    error: AppError,
) -> None:
    db.rollback()
    _config_audit(
        db,
        principal,
        request,
        action=action,
        target_type=target_type,
        target_id=target_id,
        result="failure",
        error=error,
    )
    db.commit()


def require_admin_csrf(
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> Principal:
    is_admin = (
        db.scalar(
            select(Role.code)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(
                UserRole.user_id == principal.user.id,
                Role.code == "system_admin",
            )
        )
        is not None
    )
    if not is_admin:
        raise AppError(403, "PERMISSION_DENIED", "当前用户无权执行此操作")
    return principal


def _not_found() -> AppError:
    return AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")


_HANDOFF_REASONS = {
    "HANDOFF_ROBOTS": "目标站点禁止自动访问，请使用官方人工页面",
    "HANDOFF_ADAPTER_NOT_REGISTERED": "平台适配器尚未注册，请使用官方人工页面",
    "HANDOFF_DATA_INCOMPLETE": "作者资料不完整，请在受控页面补齐",
    "HANDOFF_CAPTCHA": "需要完成验证码或人工挑战",
    "HANDOFF_MFA": "需要完成多因素认证",
    "HANDOFF_FORM_CHANGED": "页面结构已变化，请人工核对后继续",
    "HANDOFF_BROWSER_ERROR": "浏览器步骤异常，请人工处理",
    "HANDOFF_SUBMISSION_UNKNOWN": "提交结果未知，请核查平台实际状态",
    "HANDOFF_SESSION_EXPIRED": "浏览器会话已失效，请使用官方人工页面",
    "HANDOFF_MANUAL_REVIEW": "当前目标需要人工处理",
    "HANDOFF_LOGIN": "需要完成平台登录",
    "HANDOFF_LOGIN_FAILED": "登录失败，请核对密码或使用找回密码",
    "HANDOFF_AI_TIMEOUT": "自动执行超时，请人工核查当前页面",
    "HANDOFF_EMAIL_NOT_AUTHORIZED": "未授权读取验证邮箱，请人工完成邮箱验证",
    "HANDOFF_EMAIL_TIMEOUT": "等待验证邮件超时，请人工核查邮箱",
    "HANDOFF_EMAIL_AMBIGUOUS": "验证邮件或验证码存在歧义，请人工确认",
    "HANDOFF_EMAIL_CONFIG_ERROR": "邮箱配置或网络异常，请检查后重试",
    "HANDOFF_TERMS_NOT_AUTHORIZED": "条款确认未授权，请人工核对",
    "HANDOFF_TRUST_EXPANSION_REQUIRED": "页面跳转到未受信域名，需要人工确认",
    "SUBMISSION_UNKNOWN": "提交结果未知，请核查平台实际状态",
    "RETRY_LIMIT_MANUAL_REVIEW": "自动重试已耗尽，请人工核查平台实际状态",
}


def _safe_manual_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError:
        raise AppError(409, "INVALID_TASK_STATE", "人工入口 URL 不安全") from None
    if parsed.scheme.lower() != "https" or not host or port not in {None, 443}:
        raise AppError(409, "INVALID_TASK_STATE", "人工入口 URL 不安全")
    return urlunsplit(("https", host, parsed.path or "/", "", ""))


def _utc_filter(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise AppError(422, "VALIDATION_ERROR", "时间筛选条件必须包含时区信息")
    return value.astimezone(UTC).replace(tzinfo=None)


def _normalized_domains(domains: list[str]) -> list[str]:
    normalized = []
    for value in domains:
        domain = value.strip().lower().rstrip(".")
        try:
            parsed = urlsplit(f"https://{domain}")
            valid = (
                bool(domain)
                and parsed.hostname == domain
                and parsed.port is None
                and parsed.path == ""
                and parsed.query == ""
                and parsed.fragment == ""
            )
        except ValueError:
            valid = False
        if not valid:
            raise AppError(422, "VALIDATION_ERROR", "适配器域名必须是精确主机名")
        normalized.append(domain)
    return list(dict.fromkeys(normalized))


def _normalized_manual_url(value: str) -> tuple[str, str]:
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise AppError(422, "VALIDATION_ERROR", "投稿入口 URL 包含无效控制字符")
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").encode("idna").decode("ascii").lower().rstrip(".")
        port = parsed.port
    except (ValueError, UnicodeError):
        raise AppError(422, "VALIDATION_ERROR", "投稿入口 URL 格式无效") from None
    if (
        parsed.scheme.lower() != "https"
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or parsed.query
        or port not in {None, 443}
    ):
        raise AppError(422, "VALIDATION_ERROR", "投稿入口必须使用不含查询参数或片段的 HTTPS URL")
    return urlunsplit(("https", host, parsed.path or "/", parsed.query, "")), host


@router.get(
    "/registration/publishers",
    response_model=PublisherSupportListResponse,
    responses=VALIDATION_RESPONSE,
)
def list_registration_publishers(
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> PublisherSupportListResponse:
    records = db.scalars(
        select(Publisher)
        .where(Publisher.deleted_at.is_(None))
        .order_by(Publisher.name.asc(), Publisher.id.asc())
    )
    return PublisherSupportListResponse(
        items=[PublisherSupportResponse.from_publisher(record) for record in records]
    )


@router.get(
    "/registration/publishers/{publisher_id}/journals",
    response_model=JournalOptionsResponse,
    responses=VALIDATION_RESPONSE,
)
def list_registration_journals(
    publisher_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> JournalOptionsResponse:
    support = RegistrationRepository(db).publisher_support(str(publisher_id))
    if support is None:
        raise _not_found()
    records = db.scalars(
        select(Journal)
        .where(
            Journal.publisher_id == str(publisher_id),
            Journal.deleted_at.is_(None),
        )
        .order_by(Journal.name.asc(), Journal.id.asc())
    )
    return JournalOptionsResponse(
        items=[JournalOption.model_validate(record) for record in records]
    )


@router.put(
    "/registration/publishers/{publisher_id}/support",
    response_model=PublisherSupportResponse,
    responses=VALIDATION_RESPONSE,
)
def configure_registration_publisher(
    publisher_id: UUID,
    payload: PublisherSupportConfig,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_admin_csrf)],
) -> PublisherSupportResponse:
    action = "registration.publisher.configure"
    target_id = str(publisher_id)
    try:
        publisher = db.get(Publisher, target_id)
        if publisher is None or publisher.deleted_at is not None:
            raise _not_found()
        if payload.display_name != publisher.name:
            raise AppError(
                422, "VALIDATION_ERROR", "display_name 必须与出版社名称一致"
            )
        before = (
            {
                "publisher_code": publisher.registration_code,
                "support_status": publisher.registration_support_status,
                "support_level": publisher.registration_support_level,
            }
            if publisher.registration_code is not None
            else None
        )
        conflicting = db.scalar(
            select(Publisher).where(
                Publisher.registration_code == payload.publisher_code,
                Publisher.id != target_id,
            )
        )
        if conflicting is not None:
            raise AppError(409, "CONFLICT", "出版社代码已用于其他出版社")
        publisher.registration_code = payload.publisher_code
        publisher.registration_support_status = payload.support_status
        publisher.registration_support_level = payload.support_level
        publisher.registration_official_domains = payload.official_domains
        publisher.registration_notes = payload.notes
        publisher.registration_updated_by = principal.user.id
        after = {
            "publisher_code": payload.publisher_code,
            "support_status": payload.support_status,
            "support_level": payload.support_level,
        }
        _config_audit(
            db,
            principal,
            request,
            action=action,
            target_type="publisher",
            target_id=target_id,
            result="success",
            before=before,
            after=after,
        )
        db.commit()
        return PublisherSupportResponse.from_publisher(publisher)
    except AppError as exc:
        _failed_config(
            db,
            principal,
            request,
            action=action,
            target_type="publisher",
            target_id=target_id,
            error=exc,
        )
        raise
    except IntegrityError:
        error = AppError(409, "CONFLICT", "出版社支持配置唯一性冲突")
        _failed_config(
            db,
            principal,
            request,
            action=action,
            target_type="publisher",
            target_id=target_id,
            error=error,
        )
        raise error from None


@router.post(
    "/journals/{journal_id}/submission-portals",
    response_model=SubmissionPortalResponse,
    status_code=201,
    responses=VALIDATION_RESPONSE,
)
def create_registration_portal(
    journal_id: UUID,
    payload: RegistrationPortalCreate,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_admin_csrf)],
) -> JournalSubmissionPortal:
    action = "registration.portal.create"
    portal_id = str(uuid4())
    try:
        journal = db.scalar(
            select(Journal)
            .where(Journal.id == str(journal_id), Journal.deleted_at.is_(None))
            .with_for_update()
        )
        if journal is None:
            raise _not_found()
        final_url, host = _normalized_manual_url(payload.final_url)
        allowed_domains = _normalized_domains(payload.adapter_allowed_domains)
        if host not in allowed_domains:
            raise AppError(
                403, "PLATFORM_DOMAIN_NOT_ALLOWED", "目标域名不在适配器白名单"
            )
        duplicate = db.scalar(
            select(JournalSubmissionPortal).where(
                JournalSubmissionPortal.journal_id == str(journal_id),
                JournalSubmissionPortal.final_url == final_url,
                JournalSubmissionPortal.platform_code == payload.platform_code,
                JournalSubmissionPortal.adapter_code == payload.adapter_code,
                JournalSubmissionPortal.adapter_version == payload.adapter_version,
            )
        )
        if duplicate is not None:
            raise AppError(409, "CONFLICT", "相同的人工核验入口已存在")

        verified_at = utc_now()
        portal = JournalSubmissionPortal(
            id=portal_id,
            journal_id=journal.id,
            task_id=None,
            original_url=final_url,
            final_url=final_url,
            redirect_chain=[],
            verification_status="VERIFIED",
            access_status="MANUALLY_VERIFIED",
            platform_code=payload.platform_code,
            confidence=1.0,
            evidence_summary=[],
            normalized_host=host,
            adapter_code=payload.adapter_code,
            adapter_name=payload.adapter_name,
            adapter_version=payload.adapter_version,
            adapter_support_status="SUPPORTED",
            adapter_allowed_domains=allowed_domains,
            adapter_last_verified_at=verified_at,
            adapter_verification_notes=payload.adapter_verification_notes,
            support_status="SUPPORTED",
            verified_by=principal.user.id,
            verification_evidence_ref=None,
            last_checked_at=verified_at,
            created_by=principal.user.id,
        )
        db.add(portal)
        db.flush()
        _config_audit(
            db,
            principal,
            request,
            action=action,
            target_type="journal_submission_portal",
            target_id=portal_id,
            result="success",
            after={
                "journal_id": portal.journal_id,
                "platform_code": portal.platform_code,
                "normalized_host": portal.normalized_host,
                "verification_status": portal.verification_status,
                "access_status": portal.access_status,
                "adapter_code": portal.adapter_code,
                "adapter_name": portal.adapter_name,
                "adapter_version": portal.adapter_version,
                "adapter_support_status": portal.adapter_support_status,
                "adapter_allowed_domains": portal.adapter_allowed_domains,
                "adapter_last_verified_at": verified_at.isoformat(),
                "support_status": portal.support_status,
            },
        )
        db.commit()
        return portal
    except AppError as exc:
        _failed_config(
            db,
            principal,
            request,
            action=action,
            target_type="journal_submission_portal",
            target_id=portal_id,
            error=exc,
        )
        raise


@router.patch(
    "/registration/submission-portals/{portal_id}",
    response_model=SubmissionPortalResponse,
    responses=VALIDATION_RESPONSE,
)
def update_registration_portal(
    portal_id: UUID,
    payload: RegistrationPortalUpdate,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_admin_csrf)],
) -> JournalSubmissionPortal:
    action = "registration.portal.configure"
    target_id = str(portal_id)
    try:
        portal = RegistrationRepository(db).supported_portal(target_id)
        if portal is None:
            raise _not_found()
        values = payload.model_dump(exclude_unset=True)
        before = {
            field: getattr(portal, field)
            for field in _CONFIG_AUDIT_FIELDS
            if field in values and hasattr(portal, field)
        }
        if values.get("adapter_allowed_domains") is not None:
            values["adapter_allowed_domains"] = _normalized_domains(
                values["adapter_allowed_domains"]
            )
        verified_at = values.get("adapter_last_verified_at")
        if verified_at is not None:
            values["adapter_last_verified_at"] = verified_at.astimezone(UTC).replace(
                tzinfo=None
            )
        for field, value in values.items():
            setattr(portal, field, value)
        after = {
            field: values[field]
            for field in _CONFIG_AUDIT_FIELDS
            if field in values
        }
        _config_audit(
            db,
            principal,
            request,
            action=action,
            target_type="journal_submission_portal",
            target_id=target_id,
            result="success",
            before=before,
            after=after,
        )
        db.commit()
        return portal
    except AppError as exc:
        _failed_config(
            db,
            principal,
            request,
            action=action,
            target_type="journal_submission_portal",
            target_id=target_id,
            error=exc,
        )
        raise


@router.post(
    "/registration/tasks",
    response_model=RegistrationTaskResponse,
    status_code=202,
    responses=VALIDATION_RESPONSE,
)
def create_registration_task(
    request: Request,
    payload: RegistrationTaskCreate,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> RegistrationTaskResponse:
    task = registration_service(db, principal, request).create_task(payload)
    return RegistrationTaskResponse.model_validate(task)


@router.get(
    "/registration/tasks",
    response_model=RegistrationTaskPage,
    responses=VALIDATION_RESPONSE,
)
def list_registration_tasks(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    author_id: UUID | None = None,
    publisher_id: UUID | None = None,
    journal_id: UUID | None = None,
    task_status: str | None = Query(None, max_length=40),
    created_from: datetime | None = None,
    created_to: datetime | None = None,
) -> RegistrationTaskPage:
    start = _utc_filter(created_from)
    end = _utc_filter(created_to)
    if start is not None and end is not None and end < start:
        raise AppError(422, "VALIDATION_ERROR", "created_to 不得早于 created_from")
    records, total = registration_service(db, principal, request).list_tasks(
        {
            "author_id": str(author_id) if author_id else None,
            "publisher_id": str(publisher_id) if publisher_id else None,
            "journal_id": str(journal_id) if journal_id else None,
            "task_status": task_status,
            "created_from": start,
            "created_to": end,
        },
        page=page,
        page_size=page_size,
    )
    return RegistrationTaskPage(
        items=[RegistrationTaskResponse.model_validate(record) for record in records],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get(
    "/registration/accounts",
    response_model=RegistrationAccountPage,
    responses=VALIDATION_RESPONSE,
)
def list_registration_accounts(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    author_id: UUID | None = None,
    publisher_id: UUID | None = None,
    journal_id: UUID | None = None,
    result: Literal["SUCCESS", "FAILED", "PENDING", "CANCELLED"] | None = None,
) -> RegistrationAccountPage:
    records, total = registration_service(db, principal, request).list_accounts(
        {
            "author_id": str(author_id) if author_id else None,
            "publisher_id": str(publisher_id) if publisher_id else None,
            "journal_id": str(journal_id) if journal_id else None,
            "result": result,
        },
        page=page,
        page_size=page_size,
    )
    return RegistrationAccountPage(
        items=records,
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get(
    "/registration/tasks/{task_id}/handoff",
    response_model=RegistrationHandoffResponse,
    responses=VALIDATION_RESPONSE,
)
def get_registration_handoff(
    task_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> RegistrationHandoffResponse:
    service = registration_service(db, principal, request)
    task, portal = service.get_handoff(str(task_id))
    step = task.current_step or "SUBMISSION_UNKNOWN"
    return RegistrationHandoffResponse(
        task_id=UUID(task.id),
        reason=_HANDOFF_REASONS.get(step, "需要人工接管"),
        manual_url=_safe_manual_url(portal.final_url),
        browser_handoff_id=task.browser_handoff_id,
        current_step=step,
        resumable=service.can_resume_handoff(task),
    )


@router.post(
    "/registration/tasks/{task_id}/resume",
    response_model=RegistrationTaskResponse,
    responses=VALIDATION_RESPONSE,
)
def resume_registration_task(
    task_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> RegistrationTaskResponse:
    service = registration_service(db, principal, request)
    task = service.get_task(str(task_id))
    if task.platform_code == "EDITORIAL_MANAGER" and task.task_status == "NEEDS_MANUAL_ACTION":
        task = service.resume_task(str(task_id))
    else:
        task = service.resume_handoff(str(task_id))
    return RegistrationTaskResponse.model_validate(task)


@router.post(
    "/registration/tasks/{task_id}/reconcile",
    response_model=RegistrationTaskResponse,
    responses=VALIDATION_RESPONSE,
)
def reconcile_registration_task(
    task_id: UUID,
    payload: RegistrationReconcile,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> RegistrationTaskResponse:
    return RegistrationTaskResponse.model_validate(
        registration_service(db, principal, request).reconcile_task(
            str(task_id), payload
        )
    )


@router.post(
    "/registration/tasks/{task_id}/manual-browser",
    response_model=ManualBrowserResponse,
    status_code=202,
    responses=VALIDATION_RESPONSE,
)
def open_manual_registration_browser(
    task_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
    mode: Literal["playwright", "cdp"] = "playwright",
) -> ManualBrowserResponse:
    service = registration_service(db, principal, request)
    task = service.get_task(str(task_id))
    if task.task_status not in {"NEEDS_MANUAL_REVIEW", "SUBMISSION_UNKNOWN"}:
        raise AppError(409, "INVALID_TASK_STATE", "当前任务无需人工浏览器")
    status = manual_browser_launcher.start(
        task.id, db.get_bind(), mode=mode
    )
    return ManualBrowserResponse(status=status)


@router.post(
    "/registration/tasks/{task_id}/manual-confirm",
    response_model=RegistrationTaskResponse,
    responses=VALIDATION_RESPONSE,
)
def confirm_manual_registration(
    task_id: UUID,
    payload: ManualRegistrationConfirmRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> RegistrationTaskResponse:
    task = registration_service(
        db, principal, request
    ).confirm_manual_registration(str(task_id), evidence_ref=payload.evidence_ref)
    return RegistrationTaskResponse.model_validate(task)


@router.delete(
    "/registration/tasks/{task_id}",
    status_code=204,
    responses=VALIDATION_RESPONSE,
)
def delete_registration_task(
    task_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> None:
    registration_service(db, principal, request).delete_task(str(task_id))


@router.get(
    "/registration/tasks/{task_id}",
    response_model=RegistrationTaskResponse,
    responses=VALIDATION_RESPONSE,
)
def get_registration_task(
    task_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> RegistrationTaskResponse:
    task = registration_service(db, principal, request).get_task(str(task_id))
    return RegistrationTaskResponse.model_validate(task)


@router.post(
    "/registration/tasks/{task_id}/cancel",
    response_model=RegistrationTaskResponse,
    responses=VALIDATION_RESPONSE,
)
def cancel_registration_task(
    task_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> RegistrationTaskResponse:
    task = registration_service(db, principal, request).cancel_task(str(task_id))
    return RegistrationTaskResponse.model_validate(task)


@router.post(
    "/registration/tasks/{task_id}/retry",
    response_model=RegistrationTaskResponse,
    responses=VALIDATION_RESPONSE,
)
def retry_registration_task(
    task_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> RegistrationTaskResponse:
    task = registration_service(db, principal, request).retry_task(str(task_id))
    return RegistrationTaskResponse.model_validate(task)


def _mailbox_response(record) -> MailboxAuthorizationResponse:
    return MailboxAuthorizationResponse(
        id=record.id,
        author_id=record.author_id,
        provider=record.provider,
        masked_email=mask_email(record.mailbox_email),
        imap_host=record.imap_host,
        imap_port=record.imap_port,
        use_tls=record.use_tls,
        status=record.status,
        last_used_at=record.last_used_at,
        created_at=record.created_at,
    )


@router.get(
    "/registration/mailbox-authorizations",
    response_model=MailboxAuthorizationListResponse,
    responses=VALIDATION_RESPONSE,
)
def list_mailbox_authorizations(
    request: Request,
    author_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> MailboxAuthorizationListResponse:
    records = MailboxAuthorizationService(
        db, principal.user, request.state.request_id
    ).list_for_author(str(author_id))
    return MailboxAuthorizationListResponse(
        items=[_mailbox_response(record) for record in records]
    )


@router.post(
    "/registration/mailbox-authorizations",
    response_model=MailboxAuthorizationResponse,
    status_code=201,
    responses=VALIDATION_RESPONSE,
)
def create_mailbox_authorization(
    payload: MailboxAuthorizationCreate,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> MailboxAuthorizationResponse:
    record = MailboxAuthorizationService(
        db, principal.user, request.state.request_id
    ).create(payload)
    return _mailbox_response(record)


@router.delete(
    "/registration/mailbox-authorizations/{authorization_id}",
    response_model=MailboxAuthorizationResponse,
    responses=VALIDATION_RESPONSE,
)
def revoke_mailbox_authorization(
    authorization_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> MailboxAuthorizationResponse:
    record = MailboxAuthorizationService(
        db, principal.user, request.state.request_id
    ).revoke(str(authorization_id))
    return _mailbox_response(record)


@router.post(
    "/registration/tasks/{task_id}/confirmation-challenges",
    response_model=RegistrationConfirmationChallengeResponse,
    responses=VALIDATION_RESPONSE,
)
def create_registration_confirmation_challenge(
    task_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> RegistrationConfirmationChallengeResponse:
    challenge = registration_service(
        db, principal, request
    ).create_confirmation_challenge(str(task_id))
    return RegistrationConfirmationChallengeResponse.model_validate(challenge)


@router.post(
    "/registration/tasks/{task_id}/confirm-submission",
    response_model=RegistrationTaskResponse,
    responses=VALIDATION_RESPONSE,
)
def confirm_registration_submission(
    task_id: UUID,
    payload: RegistrationConfirmationRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> RegistrationTaskResponse:
    task = registration_service(db, principal, request).confirm_submission(
        str(task_id),
        confirmation_id=str(payload.confirmation_id),
        token=payload.token,
        summary_hash=payload.summary_hash,
    )
    return RegistrationTaskResponse.model_validate(task)


@router.post(
    "/registration/tasks/{task_id}/handoff",
    response_model=RegistrationTaskResponse,
    responses=VALIDATION_RESPONSE,
)
def request_registration_handoff(
    task_id: UUID,
    payload: RegistrationHandoffRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> RegistrationTaskResponse:
    task = registration_service(db, principal, request).request_remote_handoff(
        str(task_id), payload.reason
    )
    return RegistrationTaskResponse.model_validate(task)
