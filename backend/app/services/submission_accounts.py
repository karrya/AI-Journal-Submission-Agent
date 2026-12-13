"""Authorized journal account management with secret-safe persistence."""

from datetime import UTC, datetime
from typing import cast, overload
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import Author, JournalAccount, JournalSubmissionPortal, User
from app.schemas.submission_accounts import (
    JournalAccountCreate,
    JournalAccountPage,
    JournalAccountResponse,
    JournalAccountStatus,
    JournalAccountUpdate,
)
from app.services.audit import AuditService
from app.services.credentials import (
    CredentialStore,
    CredentialStoreError,
    EncryptedSessionStore,
    MacOSKeychainCredentialStore,
)
from app.services.permissions import Permission, require_author_permission

_AUDIT_FIELDS = frozenset({"status"})


def _not_found() -> AppError:
    return AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")


def _permission_denied() -> AppError:
    return AppError(403, "PERMISSION_DENIED", "当前用户无权执行此操作")


def _validation(message: str) -> AppError:
    return AppError(422, "VALIDATION_ERROR", message)


@overload
def _utc(value: datetime) -> datetime: ...


@overload
def _utc(value: None) -> None: ...


def _utc(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _masked_login(value: str) -> str:
    if "@" in value:
        local, domain = value.rsplit("@", 1)
        if local and domain:
            return f"{value[0]}***@{domain.casefold()}"
    return f"{value[0]}***"


def _is_unique_violation(error: IntegrityError) -> bool:
    return bool(
        error.orig is not None and error.orig.args and error.orig.args[0] == 1062
    )


class JournalAccountService:
    def __init__(
        self,
        db: Session,
        user: User,
        request_id: str | None = None,
        *,
        credential_store: CredentialStore | None = None,
        session_store: EncryptedSessionStore | None = None,
    ):
        self.db = db
        self.user = user
        self.request_id = request_id or str(uuid4())
        self.credentials = credential_store or MacOSKeychainCredentialStore()
        self.sessions = session_store or EncryptedSessionStore(self.credentials)
        self.audit = AuditService(db)

    def _require_author(self, author_id: str, *permissions: Permission) -> Author:
        author = None
        for permission in permissions:
            try:
                author = require_author_permission(
                    self.db,
                    self.user,
                    author_id,
                    permission,
                    request_id=self.request_id,
                )
            except AppError as exc:
                if exc.status_code == 404:
                    raise _permission_denied() from None
                raise
        if author is None or author.deleted_at is not None or author.status != "active":
            raise _permission_denied()
        return author

    def _account(self, account_id: str, *, lock: bool = False) -> JournalAccount:
        statement = select(JournalAccount).where(JournalAccount.id == account_id)
        if lock:
            statement = statement.with_for_update()
        account = self.db.scalar(statement)
        if account is None:
            raise _not_found()
        return account

    def _audit(
        self,
        *,
        action: str,
        account: JournalAccount,
        before: dict | None = None,
        after: dict | None = None,
    ) -> None:
        self.audit.record(
            actor_user_id=self.user.id,
            actor_type="user",
            category="business",
            action=action,
            target_type="journal_account",
            target_id=account.id,
            author_id=account.author_id,
            request_id=self.request_id,
            result="success",
            before=before,
            after=after,
            allowed_fields=_AUDIT_FIELDS,
        )

    def _response(self, account: JournalAccount) -> JournalAccountResponse:
        created_at = _utc(account.created_at)
        updated_at = _utc(account.updated_at)
        assert created_at is not None and updated_at is not None
        return JournalAccountResponse(
            id=UUID(account.id),
            author_id=UUID(account.author_id),
            portal_id=UUID(account.portal_id),
            login_name=_masked_login(account.login_name),
            status=cast(JournalAccountStatus, account.status),
            has_session=self.sessions.has_live_session(
                account.id, account.session_ref
            ),
            last_login_at=_utc(account.last_login_at),
            last_verified_at=_utc(account.last_verified_at),
            created_at=created_at,
            updated_at=updated_at,
            created_by=UUID(account.created_by) if account.created_by else None,
        )

    def _cleanup_credential(self, reference: str) -> None:
        try:
            self.credentials.delete(reference)
        except CredentialStoreError:
            # Cleanup must never replace the original business/persistence error.
            pass

    def _reconcile_retired_credential(
        self, account: JournalAccount, *, commit: bool = True
    ) -> None:
        reference = account.retired_credential_ref
        if reference is None:
            return
        try:
            if commit:
                # Cleanup outside update() must not overwrite a newer rotation.
                self.db.refresh(account, with_for_update=True)
                if account.retired_credential_ref != reference:
                    self.db.rollback()
                    return
            self.credentials.delete(reference)
            account.retired_credential_ref = None
            if commit:
                self.db.commit()
        except Exception:
            # The retired reference remains durable and will be retried later.
            if commit:
                self.db.rollback()

    def create(self, payload: JournalAccountCreate) -> JournalAccountResponse:
        author_id = str(payload.author_id)
        portal_id = str(payload.portal_id)
        credential_ref = None
        try:
            self._require_author(
                author_id, Permission.SUBMISSION_READ, Permission.SUBMISSION_MANAGE
            )
            if self.db.get(JournalSubmissionPortal, portal_id) is None:
                raise _validation("投稿入口不存在或不可用")
            credential_ref = self.credentials.put(
                login_name=payload.login_name,
                secret=payload.password.get_secret_value(),
            )
            account = JournalAccount(
                author_id=author_id,
                portal_id=portal_id,
                login_name=payload.login_name,
                normalized_login_name=payload.login_name.casefold(),
                credential_ref=credential_ref,
                status="pending_verification",
                created_by=self.user.id,
            )
            self.db.add(account)
            self.db.flush()
            self._audit(
                action="journal_account.create",
                account=account,
                after={"status": account.status},
            )
            response = self._response(account)
            self.db.commit()
            return response
        except IntegrityError as exc:
            self.db.rollback()
            if credential_ref is not None:
                self._cleanup_credential(credential_ref)
            if _is_unique_violation(exc):
                raise AppError(
                    409, "JOURNAL_ACCOUNT_CONFLICT", "同一投稿入口的登录账号已存在"
                ) from None
            raise
        except Exception:
            self.db.rollback()
            if credential_ref is not None:
                self._cleanup_credential(credential_ref)
            raise

    def list(
        self,
        *,
        author_id: str,
        portal_id: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> JournalAccountPage:
        self._require_author(author_id, Permission.SUBMISSION_READ)
        predicates = [JournalAccount.author_id == author_id]
        if portal_id is not None:
            predicates.append(JournalAccount.portal_id == portal_id)
        total = self.db.scalar(
            select(func.count()).select_from(JournalAccount).where(*predicates)
        )
        records = list(
            self.db.scalars(
                select(JournalAccount)
                .where(*predicates)
                .order_by(JournalAccount.created_at.desc(), JournalAccount.id.asc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        for record in records:
            self._reconcile_retired_credential(record)
        return JournalAccountPage(
            items=[self._response(record) for record in records],
            page=page,
            page_size=page_size,
            total=total or 0,
        )

    def get(self, account_id: str) -> JournalAccountResponse:
        account = self._account(account_id)
        self._require_author(account.author_id, Permission.SUBMISSION_READ)
        self._reconcile_retired_credential(account)
        return self._response(account)

    def _revoke_material(self, account: JournalAccount) -> None:
        self.sessions.delete(account.id, account.session_ref)
        account.session_ref = None

    def update(
        self, account_id: str, payload: JournalAccountUpdate
    ) -> JournalAccountResponse:
        new_credential_ref = None
        old_credential_ref = None
        try:
            account = self._account(account_id, lock=True)
            self._require_author(
                account.author_id,
                Permission.SUBMISSION_READ,
                Permission.SUBMISSION_MANAGE,
            )
            self._reconcile_retired_credential(account, commit=False)
            before = {"status": account.status}
            if payload.password is not None:
                if account.retired_credential_ref is not None:
                    raise CredentialStoreError("previous credential cleanup is pending")
                old_credential_ref = account.credential_ref
                new_credential_ref = self.credentials.put(
                    login_name=account.login_name,
                    secret=payload.password.get_secret_value(),
                )
                account.credential_ref = new_credential_ref
                account.retired_credential_ref = old_credential_ref
            if payload.status is not None:
                account.status = payload.status
            if account.status == "disabled":
                self._revoke_material(account)
            self.db.flush()
            self._audit(
                action="journal_account.update",
                account=account,
                before=before,
                after={"status": account.status},
            )
            response = self._response(account)
            self.db.commit()
        except Exception:
            self.db.rollback()
            if new_credential_ref is not None:
                self._cleanup_credential(new_credential_ref)
            raise
        self._reconcile_retired_credential(account)
        return response

    def revoke_session(self, account_id: str) -> JournalAccountResponse:
        try:
            account = self._account(account_id, lock=True)
            self._require_author(
                account.author_id,
                Permission.SUBMISSION_READ,
                Permission.SUBMISSION_MANAGE,
            )
            self._revoke_material(account)
            self.db.flush()
            self._audit(
                action="journal_account.revoke_session",
                account=account,
                after={"status": account.status},
            )
            response = self._response(account)
            self.db.commit()
            return response
        except Exception:
            self.db.rollback()
            raise
