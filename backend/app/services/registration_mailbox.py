from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.automation.registration_email import (
    ImapMailboxClient,
    MailboxAuthorizationConfig,
)
from app.automation.registration_mailbox_credentials import (
    KeychainMailboxCredentialStore,
)
from app.core.errors import AppError
from app.models import AuthorEmail, RegistrationMailboxAuthorization, User
from app.schemas.registration import MailboxAuthorizationCreate
from app.services.audit import AuditService
from app.services.registration_authorization import require_registration_consent


def normalize_email(value: str) -> str:
    return value.strip().casefold()


def mask_email(value: str) -> str:
    local, separator, domain = value.partition("@")
    if not separator:
        return value[:2] + "***"
    return (local[:1] + "***@" + domain) if local else "***@" + domain


class MailboxAuthorizationService:
    def __init__(
        self,
        db: Session,
        user: User,
        request_id: str | None = None,
        *,
        imap_client=None,
        credential_store=None,
    ):
        self.db = db
        self.user = user
        self.request_id = request_id or str(uuid4())
        self.imap_client = imap_client or ImapMailboxClient()
        self.credential_store = (
            credential_store or KeychainMailboxCredentialStore()
        )
        self.audit = AuditService(db)

    def _require(self, author_id: str, authorization_id, permissions: set[str]):
        return require_registration_consent(
            self.db,
            self.user,
            author_id,
            authorization_id,
            permissions,
            self.request_id,
        )

    def create(self, payload: MailboxAuthorizationCreate):
        self._require(
            str(payload.author_id),
            str(payload.authorization_id),
            {"email:verification:read", "credential:use"},
        )
        normalized = normalize_email(payload.mailbox_email)
        email = self.db.scalar(
            select(AuthorEmail).where(
                AuthorEmail.author_id == str(payload.author_id),
                AuthorEmail.normalized_email == normalized,
                AuthorEmail.purpose == "registration",
                AuthorEmail.deleted_at.is_(None),
            )
        )
        if email is None:
            raise AppError(
                422, "REGISTRATION_EMAIL_INVALID", "邮箱不属于该作者的注册邮箱"
            )
        existing = self.db.scalar(
            select(RegistrationMailboxAuthorization).where(
                RegistrationMailboxAuthorization.author_id
                == str(payload.author_id),
                RegistrationMailboxAuthorization.mailbox_email == normalized,
                RegistrationMailboxAuthorization.provider == "IMAP",
            )
        )
        if existing is not None:
            config = MailboxAuthorizationConfig(
                mailbox_email=normalized,
                imap_host=payload.imap_host,
                imap_port=payload.imap_port,
                use_tls=payload.use_tls,
                username=payload.username,
                credential_ref=existing.credential_ref,
            )
            try:
                self.imap_client.test_connection(config, payload.password)
            except Exception:
                raise AppError(
                    422, "IMAP_CONNECTION_FAILED", "IMAP 连接测试失败"
                ) from None
            previous_password = self.credential_store.get(
                existing.credential_ref
            )
            existing.imap_host = payload.imap_host
            existing.imap_port = payload.imap_port
            existing.use_tls = payload.use_tls
            existing.username = payload.username
            existing.status = "ACTIVE"
            self.credential_store.put(
                existing.credential_ref, payload.password
            )
            try:
                self.db.flush()
            except IntegrityError:
                self.db.rollback()
                if previous_password is not None:
                    self.credential_store.put(
                        existing.credential_ref, previous_password
                    )
                else:
                    self.credential_store.delete(existing.credential_ref)
                raise AppError(
                    409,
                    "MAILBOX_AUTHORIZATION_CONFLICT",
                    "邮箱授权已存在",
                ) from None
            self.audit.record(
                actor_user_id=self.user.id,
                actor_type="user",
                category="business",
                action="registration.mailbox_authorization.update",
                target_type="registration_mailbox_authorization",
                target_id=existing.id,
                author_id=existing.author_id,
                request_id=self.request_id,
                result="success",
                after={"status": "ACTIVE", "provider": "IMAP"},
                allowed_fields={"status", "provider"},
            )
            self.db.commit()
            return existing

        authorization_id = str(uuid4())
        config = MailboxAuthorizationConfig(
            mailbox_email=normalized,
            imap_host=payload.imap_host,
            imap_port=payload.imap_port,
            use_tls=payload.use_tls,
            username=payload.username,
            credential_ref=f"mailbox:{authorization_id}",
        )
        try:
            self.imap_client.test_connection(config, payload.password)
        except Exception:
            raise AppError(
                422, "IMAP_CONNECTION_FAILED", "IMAP 连接测试失败"
            ) from None
        self.credential_store.put(config.credential_ref, payload.password)
        record = RegistrationMailboxAuthorization(
            id=authorization_id,
            author_id=str(payload.author_id),
            provider="IMAP",
            mailbox_email=normalized,
            imap_host=payload.imap_host,
            imap_port=payload.imap_port,
            use_tls=payload.use_tls,
            username=payload.username,
            credential_ref=config.credential_ref,
            status="ACTIVE",
            created_by=self.user.id,
        )
        self.db.add(record)
        try:
            self.db.flush()
        except IntegrityError:
            self.db.rollback()
            self.credential_store.delete(config.credential_ref)
            raise AppError(
                409, "MAILBOX_AUTHORIZATION_CONFLICT", "邮箱授权已存在"
            ) from None
        self.audit.record(
            actor_user_id=self.user.id,
            actor_type="user",
            category="business",
            action="registration.mailbox_authorization.create",
            target_type="registration_mailbox_authorization",
            target_id=record.id,
            author_id=record.author_id,
            request_id=self.request_id,
            result="success",
            after={"status": "ACTIVE", "provider": "IMAP"},
            allowed_fields={"status", "provider"},
        )
        self.db.commit()
        return record

    def list_for_author(self, author_id: str):
        self._require(author_id, None, {"email:verification:read"})
        return list(
            self.db.scalars(
                select(RegistrationMailboxAuthorization)
                .where(
                    RegistrationMailboxAuthorization.author_id == author_id,
                    RegistrationMailboxAuthorization.status == "ACTIVE",
                )
                .order_by(RegistrationMailboxAuthorization.created_at.desc())
            )
        )

    def revoke(self, authorization_id: str):
        record = self.db.get(RegistrationMailboxAuthorization, authorization_id)
        if record is None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "邮箱授权不存在")
        self._require(
            record.author_id,
            None,
            {"email:verification:read", "credential:use"},
        )
        record.status = "REVOKED"
        self.credential_store.delete(record.credential_ref)
        self.audit.record(
            actor_user_id=self.user.id,
            actor_type="user",
            category="business",
            action="registration.mailbox_authorization.revoke",
            target_type="registration_mailbox_authorization",
            target_id=record.id,
            author_id=record.author_id,
            request_id=self.request_id,
            result="success",
            after={"status": "REVOKED"},
            allowed_fields={"status"},
        )
        self.db.commit()
        return record
