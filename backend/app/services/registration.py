"""Authorized registration task creation, queries, cancellation, and retry."""

import hashlib
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from sqlalchemy import ColumnElement, and_, case, func, or_, select
from sqlalchemy.engine import Row
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.automation.registration_data import (
    KeychainRegistrationCredentialStore,
    author_registration_password_reference,
)
from app.automation.trust_domains import derive_trust_domains, registrable_domain
from app.core.config import get_settings
from app.automation.handoff import (
    HandoffCoordinator,
    HandoffReason,
    HandoffRequest,
    LocalHandoffCoordinator,
)

from app.core.errors import AppError
from app.models import (
    Author,
    AuthorAuthorization,
    AuthorEmail,
    Journal,
    JournalSubmissionPortal,
    Publisher,
    RegistrationConfirmation,
    RegistrationMailboxAuthorization,
    RegistrationTask,
    User,
    utc_now,
)
from app.repositories.authorizations import AuthorizationRepository
from app.repositories.registration import RegistrationRepository
from app.schemas.confirmation import ConfirmationChallenge
from app.schemas.registration import (
    RegistrationAccountItem,
    RegistrationReconcile,
    RegistrationTaskCreate,
)
from app.services.audit import AuditService
from app.services.permissions import (
    Permission,
    has_author_permission,
    has_delegated_submission_role,
)
from app.services.registration_admission import (
    AdmissionResult,
    require_generic_registration_target,
    require_manual_registration_target,
    require_supported_registration_target,
)
from app.services.registration_authorization import require_registration_consent
from app.services.registration_confirmation import ConfirmationService
from app.services.registration_workflow import RegistrationWorkflowService
from app.services.submission_automation import require_em_automation_enabled

_AUDIT_FIELDS = frozenset(
    {
        "task_status",
        "current_step",
        "retryable",
        "retry_count",
        "reused",
        "evidence_sha256",
        "evidence_recorded",
        "entry_source",
        "channel_mode",
        "reconciled_outcome",
    }
)


class RegistrationService:
    def __init__(
        self,
        db: Session,
        user: User,
        request_id: str | None = None,
        *,
        generic_ai_enabled: bool | None = None,
        credential_store=None,
    ):
        self.db = db
        self.user = user
        self.request_id = request_id or str(uuid4())
        self.credential_store = (
            credential_store or KeychainRegistrationCredentialStore()
        )
        self.generic_ai_enabled = (
            get_settings().registration_generic_ai_enabled
            if generic_ai_enabled is None
            else generic_ai_enabled
        )
        self.repository = RegistrationRepository(db)
        self.workflow = RegistrationWorkflowService()
        self.audit = AuditService(db)

    def _require_consent(self, author_id: str, authorization_id: str) -> None:
        require_registration_consent(
            self.db,
            self.user,
            author_id,
            authorization_id,
            {"account:register"},
            self.request_id,
        )

    def _require_author_registration_password(self, author_id: str) -> None:
        author = self.db.get(Author, author_id)
        if author is None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        if author.registration_password_ciphertext:
            return
        try:
            secret = self.credential_store.get(
                author_registration_password_reference(author_id)
            )
        except Exception:
            raise AppError(
                503,
                "CREDENTIAL_STORE_UNAVAILABLE",
                "无法访问系统钥匙串，请检查钥匙串权限",
            ) from None
        if secret is None:
            raise AppError(
                422,
                "REGISTRATION_PASSWORD_REQUIRED",
                "请先设置作者投稿平台注册密码",
            )

    def _confirm_registration_email(self, payload: RegistrationTaskCreate) -> AuthorEmail:
        email = self.db.get(AuthorEmail, str(payload.registration_email_id))
        if (
            email is None
            or email.deleted_at is not None
            or email.author_id != str(payload.author_id)
            or email.purpose != "registration"
        ):
            raise AppError(
                422,
                "REGISTRATION_EMAIL_INVALID",
                "注册邮箱不属于该作者或用途无效",
            )
        return email

    def _audit(
        self,
        *,
        action: str,
        target_id: str,
        result: str,
        author_id: str | None = None,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        error: AppError | None = None,
    ) -> None:
        self.audit.record(
            actor_user_id=self.user.id,
            actor_type="user",
            category="business",
            action=action,
            target_type="registration_task",
            target_id=target_id,
            author_id=author_id,
            request_id=self.request_id,
            result=result,
            before=before,
            after=after,
            allowed_fields=_AUDIT_FIELDS,
            error_code=error.code if error else None,
            error_message=error.message if error else None,
        )

    def _matches_input(
        self, task: RegistrationTask, payload: RegistrationTaskCreate
    ) -> bool:
        expected = {
            "author_id": str(payload.author_id),
            "publisher_id": str(payload.publisher_id),
            "journal_id": str(payload.journal_id),
            "authorization_id": str(payload.authorization_id),
            "registration_email_id": str(payload.registration_email_id),
            "platform_code": payload.platform_code,
        }
        if payload.platform_code is None:
            expected.pop("platform_code")
        if payload.entry_source is not None:
            expected["entry_source"] = payload.entry_source
        if not all(
            getattr(task, field) == value for field, value in expected.items()
        ):
            return False
        if payload.entry_url is not None:
            portal = (
                self.db.get(JournalSubmissionPortal, task.portal_id)
                if task.portal_id
                else None
            )
            if portal is None or portal.final_url != payload.entry_url:
                return False
        return True

    def _reuse_existing(
        self, task: RegistrationTask, payload: RegistrationTaskCreate
    ) -> RegistrationTask:
        if not self._matches_input(task, payload):
            raise AppError(
                409,
                "IDEMPOTENCY_KEY_REUSED",
                "相同幂等键已用于其他注册任务",
            )
        journal_id = task.journal_id
        portal_id = task.portal_id
        if journal_id is None or portal_id is None:
            raise AppError(409, "INVALID_TASK_STATE", "注册任务缺少期刊或投稿入口")
        portal = self.db.get(JournalSubmissionPortal, portal_id)
        if portal is not None and portal.access_status == "MANUAL_REVIEW":
            require_manual_registration_target(
                self.db, task.publisher_id, journal_id, portal_id
            )
            return task
        if portal is not None and portal.automation_mode == "GENERIC_AI":
            if not self.generic_ai_enabled:
                raise AppError(409, "GENERIC_AI_DISABLED", "通用 AI 注册未启用")
            require_generic_registration_target(
                self.db, task.publisher_id, journal_id, portal_id
            )
            return task
        require_supported_registration_target(
            self.db,
            task.publisher_id,
            journal_id,
            portal_id,
            task.platform_code,
        )
        return task

    def _admit_new_target(
        self, payload: RegistrationTaskCreate
    ) -> AdmissionResult:
        if payload.entry_url:
            return self._user_provided_target(payload)
        portal_ids = list(
            self.db.scalars(
                select(JournalSubmissionPortal.id)
                .where(
                    JournalSubmissionPortal.journal_id == str(payload.journal_id),
                    *(
                        [JournalSubmissionPortal.platform_code == payload.platform_code]
                        if payload.platform_code is not None
                        else []
                    ),
                )
                .order_by(
                    JournalSubmissionPortal.created_at.desc(),
                    JournalSubmissionPortal.id.asc(),
                )
                .with_for_update()
            )
        )
        first_error: AppError | None = None
        for portal_id in portal_ids:
            portal = self.db.get(JournalSubmissionPortal, portal_id)
            if portal is None:
                continue
            try:
                return require_supported_registration_target(
                    self.db,
                    str(payload.publisher_id),
                    str(payload.journal_id),
                    portal_id,
                    payload.platform_code or portal.platform_code,
                )
            except AppError as exc:
                if first_error is None:
                    first_error = exc
        for portal_id in portal_ids:
            portal = self.db.get(JournalSubmissionPortal, portal_id)
            if portal is None or portal.automation_mode != "GENERIC_AI":
                continue
            if not self.generic_ai_enabled:
                raise AppError(409, "GENERIC_AI_DISABLED", "通用 AI 注册未启用")
            try:
                return require_generic_registration_target(
                    self.db,
                    str(payload.publisher_id),
                    str(payload.journal_id),
                    portal_id,
                )
            except AppError as exc:
                if first_error is None:
                    first_error = exc
        if payload.platform_code is not None:
            if first_error is not None:
                raise first_error
            raise AppError(404, "JOURNAL_ENDPOINT_NOT_FOUND", "期刊入口不存在")
        return self._manual_target(payload, portal_ids)

    def _user_provided_target(
        self, payload: RegistrationTaskCreate
    ) -> AdmissionResult:
        if not self.generic_ai_enabled:
            raise AppError(409, "GENERIC_AI_DISABLED", "通用 AI 注册未启用")
        journal = self.db.get(Journal, str(payload.journal_id))
        if journal is None or journal.deleted_at is not None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "期刊不存在")
        url = (payload.entry_url or "").strip()
        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or "").lower().rstrip(".")
            port = parsed.port
        except ValueError:
            raise AppError(422, "VALIDATION_ERROR", "注册入口 URL 无效") from None
        if (
            parsed.scheme.lower() != "https"
            or not host
            or port not in {None, 443}
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise AppError(422, "VALIDATION_ERROR", "注册入口 URL 无效")
        portal = self.db.scalar(
            select(JournalSubmissionPortal)
            .where(
                JournalSubmissionPortal.journal_id == journal.id,
                JournalSubmissionPortal.final_url == url,
            )
            .with_for_update()
        )
        if portal is None:
            trust_domains = derive_trust_domains(
                url, journal.submission_url or ""
            )
            portal = JournalSubmissionPortal(
                id=str(uuid4()),
                journal_id=journal.id,
                original_url=url,
                final_url=url,
                redirect_chain=[],
                verification_status="UNVERIFIED",
                access_status="USER_PROVIDED",
                platform_code="UNKNOWN",
                confidence=0.0,
                evidence_summary=[],
                normalized_host=host,
                adapter_allowed_domains=[],
                support_status="TESTING",
                entry_source="USER_PROVIDED",
                automation_mode="GENERIC_AI",
                trust_domain_set=list(trust_domains),
                trust_basis="USER_PROVIDED",
                created_by=self.user.id,
            )
            self.db.add(portal)
            self.db.flush()
        elif portal.automation_mode != "GENERIC_AI":
            raise AppError(
                409, "GENERIC_AUTOMATION_NOT_ALLOWED", "该入口未开放通用自动化"
            )
        self.audit.record(
            actor_user_id=self.user.id,
            actor_type="user",
            category="business",
            action="registration.portal.user_provided",
            target_type="journal_submission_portal",
            target_id=portal.id,
            author_id=str(payload.author_id),
            request_id=self.request_id,
            result="success",
            after={
                "entry_source": "USER_PROVIDED",
                "trust_domain_set": list(portal.trust_domain_set or []),
            },
            allowed_fields={"entry_source", "trust_domain_set"},
        )
        return require_generic_registration_target(
            self.db, str(payload.publisher_id), journal.id, portal.id
        )

    def _manual_target(
        self, payload: RegistrationTaskCreate, portal_ids: list[str]
    ) -> AdmissionResult:
        for portal_id in portal_ids:
            portal = self.db.get(JournalSubmissionPortal, portal_id)
            if portal is not None and portal.access_status == "MANUAL_REVIEW":
                return require_manual_registration_target(
                    self.db,
                    str(payload.publisher_id),
                    str(payload.journal_id),
                    portal_id,
                )
        journal = self.db.get(Journal, str(payload.journal_id))
        if journal is None or journal.deleted_at is not None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "期刊不存在")
        manual_url = (journal.submission_url or "").strip()
        if not manual_url:
            raise AppError(404, "JOURNAL_ENDPOINT_NOT_FOUND", "期刊没有可用的人工处理入口")
        try:
            parsed = urlsplit(manual_url)
            host = (parsed.hostname or "").lower().rstrip(".")
            port = parsed.port
        except ValueError:
            raise AppError(422, "VALIDATION_ERROR", "人工处理入口 URL 无效") from None
        if (
            parsed.scheme.lower() != "https"
            or not host
            or port not in {None, 443}
            or parsed.query
            or parsed.fragment
        ):
            raise AppError(422, "VALIDATION_ERROR", "人工处理入口 URL 无效")
        portal = JournalSubmissionPortal(
            id=str(uuid4()),
            journal_id=journal.id,
            original_url=manual_url,
            final_url=manual_url,
            redirect_chain=[],
            verification_status="UNVERIFIED",
            access_status="MANUAL_REVIEW",
            platform_code="UNKNOWN",
            confidence=0.0,
            evidence_summary=[],
            normalized_host=host,
            adapter_allowed_domains=[host],
            support_status="TESTING",
            entry_source="MANUAL",
            automation_mode="MANUAL_ONLY",
            trust_domain_set=[host],
            trust_basis="USER_PROVIDED",
            created_by=self.user.id,
        )
        self.db.add(portal)
        self.db.flush()
        return require_manual_registration_target(
            self.db, str(payload.publisher_id), journal.id, portal.id
        )

    def _reject_conflicting_task(self, payload: RegistrationTaskCreate, portal_id: str) -> None:
        portal = self.db.get(JournalSubmissionPortal, portal_id)
        current_domain = (
            registrable_domain(portal.normalized_host or "") if portal else ""
        )
        rows = self.db.execute(
            select(
                RegistrationTask.portal_id,
                JournalSubmissionPortal.normalized_host,
            )
            .join(
                JournalSubmissionPortal,
                JournalSubmissionPortal.id == RegistrationTask.portal_id,
            )
            .where(
                RegistrationTask.author_id == str(payload.author_id),
                RegistrationTask.blocking_scope == "BLOCKED",
            )
        ).all()
        for conflict_portal_id, host in rows:
            same_portal = conflict_portal_id == portal_id
            same_domain = bool(
                current_domain
                and registrable_domain(host or "") == current_domain
            )
            if same_portal or same_domain:
                raise AppError(
                    409,
                    "REGISTRATION_TASK_CONFLICT",
                    "同一作者和投稿入口或同一可注册域已有进行中、待核查或已完成的注册任务；"
                    "请先处理或删除已有任务",
                )

    def _reject_replacement_task(self, task: RegistrationTask) -> None:
        self.db.scalar(
            select(JournalSubmissionPortal.id)
            .where(JournalSubmissionPortal.id == task.portal_id)
            .with_for_update()
        )
        conflict = self.db.scalar(
            select(RegistrationTask.id).where(
                RegistrationTask.author_id == task.author_id,
                RegistrationTask.portal_id == task.portal_id,
                RegistrationTask.blocking_scope == "BLOCKED",
                RegistrationTask.id != task.id,
            )
        )
        if conflict is not None:
            raise AppError(
                409,
                "REGISTRATION_TASK_CONFLICT",
                "同一作者和投稿入口已有替代任务，不能重试旧任务",
            )

    def _create_task(
        self, payload: RegistrationTaskCreate, target_id: str
    ) -> tuple[RegistrationTask, bool]:
        if payload.platform_code == "EDITORIAL_MANAGER":
            require_em_automation_enabled()
        self._require_consent(str(payload.author_id), str(payload.authorization_id))
        existing = self.repository.task_by_idempotency(payload.idempotency_key)
        if existing is not None:
            return self._reuse_existing(existing, payload), True

        self._require_author_registration_password(str(payload.author_id))
        registration_email = self._confirm_registration_email(payload)
        mailbox_authorization = self.db.scalar(
            select(RegistrationMailboxAuthorization).where(
                RegistrationMailboxAuthorization.author_id
                == str(payload.author_id),
                RegistrationMailboxAuthorization.mailbox_email
                == registration_email.normalized_email,
                RegistrationMailboxAuthorization.provider == "IMAP",
                RegistrationMailboxAuthorization.status == "ACTIVE",
            )
        )
        admission = self._admit_new_target(payload)
        # The portal lock serializes scope checks; recheck idempotency after waiting.
        existing = self.repository.task_by_idempotency(payload.idempotency_key)
        if existing is not None:
            return self._reuse_existing(existing, payload), True
        self._reject_conflicting_task(payload, admission.portal.id)
        mode = admission.portal.automation_mode or "ADAPTER"
        channel_mode = (
            "GENERIC_AI"
            if mode == "GENERIC_AI"
            else "MANUAL_ONLY"
            if mode == "MANUAL_ONLY"
            else "ADAPTER"
        )
        task = RegistrationTask(
            id=target_id,
            author_id=str(payload.author_id),
            publisher_id=str(payload.publisher_id),
            journal_id=str(payload.journal_id),
            portal_id=admission.portal.id,
            authorization_id=str(payload.authorization_id),
            registration_email_id=registration_email.id,
            registration_email_snapshot=registration_email.normalized_email,
            registration_email_hash=hashlib.sha256(
                registration_email.normalized_email.encode("utf-8")
            ).hexdigest(),
            registration_email_confirmed_by=self.user.id,
            registration_email_confirmed_at=utc_now(),
            platform_code=payload.platform_code or admission.portal.platform_code,
            adapter_code=admission.portal.adapter_code,
            adapter_version=admission.portal.adapter_version,
            entry_source=(
                admission.portal.entry_source
                or payload.entry_source
                or "DISCOVERED"
            ),
            trust_domain_set=list(admission.portal.trust_domain_set or []),
            channel_mode=channel_mode,
            channel_plan={
                "mode": channel_mode,
                "entry_source": admission.portal.entry_source,
                "preflight": None,
            },
            mailbox_authorization_id=(
                mailbox_authorization.id if mailbox_authorization else None
            ),
            task_status="PENDING",
            idempotency_key=payload.idempotency_key,
            created_by=self.user.id,
            available_at=utc_now(),
        )
        self.db.add(task)
        try:
            self.db.flush()
        except IntegrityError:
            self.db.rollback()
            existing = self.repository.task_by_idempotency(payload.idempotency_key)
            if existing is not None:
                return self._reuse_existing(existing, payload), True
            self._reject_conflicting_task(payload, admission.portal.id)
            raise
        return task, False

    def create_task(self, payload: RegistrationTaskCreate) -> RegistrationTask:
        target_id = str(uuid4())
        try:
            task, reused = self._create_task(payload, target_id)
            self._audit(
                action="registration.task.create",
                target_id=task.id,
                author_id=task.author_id,
                result="success",
                after={
                    "task_status": task.task_status,
                    "reused": reused,
                    "entry_source": task.entry_source,
                    "channel_mode": task.channel_mode,
                },
            )
            self.db.commit()
            return task
        except AppError as exc:
            self.db.rollback()
            self._audit(
                action="registration.task.create",
                target_id=target_id,
                result="failure",
                error=exc,
            )
            self.db.commit()
            raise

    def get_task(self, task_id: str) -> RegistrationTask:
        task = self.db.get(RegistrationTask, str(task_id))
        if task is None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        self._require_consent(task.author_id, task.authorization_id)
        return task

    def get_handoff(
        self, task_id: str
    ) -> tuple[RegistrationTask, JournalSubmissionPortal]:
        task = self.get_task(task_id)
        step = task.current_step or ""
        step_allowed = (
            step.startswith("HANDOFF_")
            or step in {"SUBMISSION_UNKNOWN", "RETRY_LIMIT_MANUAL_REVIEW"}
        )
        status_allowed = task.task_status in {
            "NEEDS_MANUAL_REVIEW",
            "SUBMISSION_UNKNOWN",
        }
        if not step_allowed or not status_allowed:
            raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        portal = self.db.get(JournalSubmissionPortal, task.portal_id)
        if portal is None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        return task, portal

    def can_resume_handoff(self, task: RegistrationTask) -> bool:
        return self.workflow.can_resume_handoff(task)

    def resume_handoff(self, task_id: str) -> RegistrationTask:
        try:
            task = self._task_for_update(task_id)
            before = {"task_status": task.task_status, "retryable": task.retryable}
            self.workflow.resume_handoff(task, actor_id=self.user.id)
            self._audit(
                action="registration.task.resume",
                target_id=task.id,
                author_id=task.author_id,
                result="success",
                before=before,
                after={
                    "task_status": task.task_status,
                    "current_step": task.current_step,
                    "retryable": task.retryable,
                },
            )
            self.db.commit()
            return task
        except AppError as exc:
            self.db.rollback()
            failed_task = self.db.get(RegistrationTask, str(task_id))
            self._audit(
                action="registration.task.resume",
                target_id=str(task_id),
                author_id=failed_task.author_id if failed_task else None,
                result="failure",
                error=exc,
            )
            self.db.commit()
            raise

    def _authorized_grant_ids(self) -> list[str]:
        active_grants = AuthorizationRepository.active_grant_query(
            user_id=(
                None
                if has_delegated_submission_role(self.db, self.user)
                else self.user.id
            ),
            author_id=AuthorAuthorization.author_id,
            permission="account:register",
            now_utc=utc_now(),
        )
        grants = self.db.execute(
            select(AuthorAuthorization.id, AuthorAuthorization.author_id).where(
                AuthorAuthorization.id.in_(active_grants)
            )
        ).all()
        return [
            grant_id
            for grant_id, author_id in grants
            if has_author_permission(
                self.db,
                self.user,
                author_id,
                Permission.ACCOUNT_REGISTER,
                allow_delegated_submission=True,
            )
        ]

    def list_tasks(
        self,
        filters: Mapping[str, object] | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[RegistrationTask], int]:
        if page < 1:
            raise ValueError("page must be greater than or equal to 1")
        if page_size < 1 or page_size > 100:
            raise ValueError("page_size must be between 1 and 100")
        filters = filters or {}
        authorized_grants = self._authorized_grant_ids()
        if not authorized_grants:
            return [], 0

        predicates: list[ColumnElement[bool]] = [
            RegistrationTask.authorization_id.in_(authorized_grants),
            Author.deleted_at.is_(None),
            Publisher.deleted_at.is_(None),
            RegistrationTask.journal_id.is_(None) | Journal.deleted_at.is_(None),
        ]
        for field in ("author_id", "publisher_id", "journal_id", "task_status"):
            value = filters.get(field)
            if value is not None:
                predicates.append(getattr(RegistrationTask, field) == value)
        if filters.get("task_status") is None:
            predicates.append(RegistrationTask.task_status != "DELETED")
        created_from = filters.get("created_from")
        if created_from is not None:
            predicates.append(RegistrationTask.created_at >= created_from)
        created_to = filters.get("created_to")
        if created_to is not None:
            predicates.append(RegistrationTask.created_at <= created_to)

        statement = (
            select(RegistrationTask)
            .join(Author, Author.id == RegistrationTask.author_id)
            .join(Publisher, Publisher.id == RegistrationTask.publisher_id)
            .outerjoin(Journal, Journal.id == RegistrationTask.journal_id)
            .where(*predicates)
        )
        total = (
            self.db.scalar(select(func.count()).select_from(statement.subquery())) or 0
        )
        records = self.db.scalars(
            statement.order_by(
                RegistrationTask.created_at.desc(), RegistrationTask.id.asc()
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(records), total

    def list_accounts(
        self,
        filters: Mapping[str, object] | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[RegistrationAccountItem], int]:
        if page < 1:
            raise ValueError("page must be greater than or equal to 1")
        if page_size < 1 or page_size > 100:
            raise ValueError("page_size must be between 1 and 100")
        filters = filters or {}
        authorized_grants = self._authorized_grant_ids()
        if not authorized_grants:
            return [], 0

        predicates: list[ColumnElement[bool]] = [
            RegistrationTask.authorization_id.in_(authorized_grants),
            RegistrationTask.task_status != "DELETED",
            Author.deleted_at.is_(None),
            Publisher.deleted_at.is_(None),
            or_(
                RegistrationTask.journal_id.is_(None),
                Journal.deleted_at.is_(None),
            ),
        ]
        for field in ("author_id", "publisher_id", "journal_id"):
            value = filters.get(field)
            if value is not None:
                predicates.append(getattr(RegistrationTask, field) == value)

        terminal_statuses = {"REGISTERED", "FAILED", "CANCELLED", "EXPIRED"}
        pending_predicate = RegistrationTask.task_status.not_in(terminal_statuses)
        failed_predicate = RegistrationTask.task_status.in_(["FAILED", "EXPIRED"])
        success_count = func.sum(
            case((RegistrationTask.task_status == "REGISTERED", 1), else_=0)
        )
        pending_count = func.sum(case((pending_predicate, 1), else_=0))
        failed_count = func.sum(case((failed_predicate, 1), else_=0))
        cancelled_count = func.sum(
            case((RegistrationTask.task_status == "CANCELLED", 1), else_=0)
        )
        activity = func.coalesce(
            RegistrationTask.last_activity_at, RegistrationTask.created_at
        )
        group_activity = func.max(activity)
        result = case(
            (success_count > 0, "SUCCESS"),
            (pending_count > 0, "PENDING"),
            (failed_count > 0, "FAILED"),
            else_="CANCELLED",
        )
        statement = (
            select(
                RegistrationTask.author_id,
                RegistrationTask.journal_id,
                result.label("result"),
                group_activity.label("last_activity_at"),
                success_count.label("success_count"),
                failed_count.label("failed_count"),
                cancelled_count.label("cancelled_count"),
                func.count(RegistrationTask.id).label("total_count"),
            )
            .join(Author, Author.id == RegistrationTask.author_id)
            .join(Publisher, Publisher.id == RegistrationTask.publisher_id)
            .outerjoin(Journal, Journal.id == RegistrationTask.journal_id)
            .where(*predicates)
            .group_by(RegistrationTask.author_id, RegistrationTask.journal_id)
        )
        if filters.get("result") is not None:
            statement = statement.having(result == filters["result"])
        total = (
            self.db.scalar(select(func.count()).select_from(statement.subquery())) or 0
        )
        groups = self.db.execute(
            statement.order_by(
                group_activity.desc(),
                RegistrationTask.author_id.asc(),
                RegistrationTask.journal_id.asc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        if not groups:
            return [], total

        group_predicate = or_(
            *(
                and_(
                    RegistrationTask.author_id == group.author_id,
                    (
                        RegistrationTask.journal_id.is_(None)
                        if group.journal_id is None
                        else RegistrationTask.journal_id == group.journal_id
                    ),
                )
                for group in groups
            )
        )
        details = (
            select(
                RegistrationTask.id,
                RegistrationTask.author_id,
                RegistrationTask.publisher_id,
                RegistrationTask.journal_id,
                RegistrationTask.registration_email_snapshot,
                RegistrationTask.task_status,
                RegistrationTask.current_step,
                Author.display_name.label("author_name"),
                Publisher.name.label("publisher_name"),
                Journal.name.label("journal_name"),
            )
            .join(Author, Author.id == RegistrationTask.author_id)
            .join(Publisher, Publisher.id == RegistrationTask.publisher_id)
            .outerjoin(Journal, Journal.id == RegistrationTask.journal_id)
            .where(*predicates, group_predicate)
            .order_by(
                activity.desc(),
                RegistrationTask.created_at.desc(),
                RegistrationTask.id.asc(),
            )
        )
        grouped: dict[tuple[str, str | None], list[Row[Any]]] = {}
        for row in self.db.execute(details).all():
            grouped.setdefault((row.author_id, row.journal_id), []).append(row)

        accounts: list[RegistrationAccountItem] = []
        for group in groups:
            rows = grouped[(group.author_id, group.journal_id)]
            if group.result == "SUCCESS":
                representative = next(
                    row for row in rows if row.task_status == "REGISTERED"
                )
            elif group.result == "PENDING":
                representative = next(
                    row for row in rows if row.task_status not in terminal_statuses
                )
            elif group.result == "FAILED":
                representative = next(
                    row for row in rows if row.task_status in {"FAILED", "EXPIRED"}
                )
            else:
                representative = next(
                    row for row in rows if row.task_status == "CANCELLED"
                )
            accounts.append(
                RegistrationAccountItem(
                    author_id=group.author_id,
                    author_name=representative.author_name,
                    publisher_id=representative.publisher_id,
                    publisher_name=representative.publisher_name,
                    journal_id=group.journal_id,
                    journal_name=representative.journal_name or "未关联期刊",
                    registration_email=(
                        representative.registration_email_snapshot or "未记录"
                    ),
                    result=group.result,
                    task_status=representative.task_status,
                    current_step=representative.current_step,
                    last_activity_at=group.last_activity_at,
                    success_count=int(group.success_count),
                    failed_count=int(group.failed_count),
                    cancelled_count=int(group.cancelled_count),
                    total_count=group.total_count,
                )
            )
        return accounts, total

    def _task_for_update(self, task_id: str) -> RegistrationTask:
        task = self.db.scalar(
            select(RegistrationTask)
            .where(RegistrationTask.id == str(task_id))
            .with_for_update()
        )
        if task is None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        self._require_consent(task.author_id, task.authorization_id)
        return task

    def delete_task(self, task_id: str) -> RegistrationTask:
        try:
            task = self._task_for_update(task_id)
            before = {"task_status": task.task_status}
            self.workflow.transition(
                task,
                "DELETED",
                actor_id=self.user.id,
                reason="DELETED",
            )
            task.retryable = False
            self._audit(
                action="registration.task.delete",
                target_id=task.id,
                author_id=task.author_id,
                result="success",
                before=before,
                after={"task_status": task.task_status},
            )
            self.db.commit()
            return task
        except AppError as exc:
            self.db.rollback()
            failed_task = self.db.get(RegistrationTask, str(task_id))
            self._audit(
                action="registration.task.delete",
                target_id=str(task_id),
                author_id=failed_task.author_id if failed_task else None,
                result="failure",
                error=exc,
            )
            self.db.commit()
            raise

    def cancel_task(
        self, task_id: str, *, reason: str = "用户取消"
    ) -> RegistrationTask:
        try:
            task = self._task_for_update(task_id)
            consumed = self.db.scalar(
                select(RegistrationConfirmation.id)
                .where(
                    RegistrationConfirmation.task_id == task.id,
                    RegistrationConfirmation.action_type == "SUBMIT_REGISTRATION",
                    RegistrationConfirmation.consumed_at.is_not(None),
                )
                .limit(1)
            )
            if consumed is not None or task.last_external_action is not None:
                raise AppError(
                    409,
                    "PLATFORM_RECONCILIATION_REQUIRED",
                    "注册确认已消费或外部动作已开始，不能普通取消",
                )
            before = {"task_status": task.task_status, "retryable": task.retryable}
            self.workflow.cancel(task, actor_id=self.user.id, reason=reason)
            self._audit(
                action="registration.task.cancel",
                target_id=task.id,
                author_id=task.author_id,
                result="success",
                before=before,
                after={
                    "task_status": task.task_status,
                    "current_step": task.current_step,
                    "retryable": task.retryable,
                },
            )
            self.db.commit()
            return task
        except AppError as exc:
            self.db.rollback()
            failed_task = self.db.get(RegistrationTask, str(task_id))
            self._audit(
                action="registration.task.cancel",
                target_id=str(task_id),
                author_id=failed_task.author_id if failed_task else None,
                result="failure",
                error=exc,
            )
            self.db.commit()
            raise

    def reconcile_task(
        self, task_id: str, payload: RegistrationReconcile
    ) -> RegistrationTask:
        try:
            task = self._task_for_update(task_id)
            if (
                task.task_status
                not in {"NEEDS_MANUAL_REVIEW", "SUBMISSION_UNKNOWN"}
                or task.last_external_action is None
            ):
                raise AppError(
                    409,
                    "INVALID_TASK_STATE",
                    "当前任务没有需要核查的外部动作",
                )
            before = {
                "task_status": task.task_status,
                "current_step": task.current_step,
            }
            task.last_external_action = None
            task.external_evidence_ref = None
            task.browser_handoff_id = None
            task.automation_checkpoint = None
            task.form_snapshot = None
            task.error_code = None
            task.error_message = None
            self.workflow.cancel(
                task,
                actor_id=self.user.id,
                reason="平台核查未注册，已取消",
            )
            task.retryable = False
            task.worker_id = None
            task.lease_expires_at = None
            task.available_at = None
            task.completed_at = utc_now()
            self._audit(
                action="registration.task.reconcile",
                target_id=task.id,
                author_id=task.author_id,
                result="success",
                before=before,
                after={
                    "task_status": task.task_status,
                    "current_step": task.current_step,
                    "reconciled_outcome": payload.outcome,
                },
            )
            self.db.commit()
            return task
        except AppError as exc:
            self.db.rollback()
            failed_task = self.db.get(RegistrationTask, str(task_id))
            self._audit(
                action="registration.task.reconcile",
                target_id=str(task_id),
                author_id=failed_task.author_id if failed_task else None,
                result="failure",
                error=exc,
            )
            self.db.commit()
            raise

    def retry_task(
        self, task_id: str, *, reason: str = "重新执行"
    ) -> RegistrationTask:
        try:
            task = self._task_for_update(task_id)
            self._reject_replacement_task(task)
            before = {"task_status": task.task_status, "retryable": task.retryable}
            self.workflow.restart(task, actor_id=self.user.id, reason=reason)
            self._audit(
                action="registration.task.retry",
                target_id=task.id,
                author_id=task.author_id,
                result="success",
                before=before,
                after={
                    "task_status": task.task_status,
                    "current_step": task.current_step,
                    "retryable": task.retryable,
                },
            )
            self.db.commit()
            return task
        except AppError as exc:
            self.db.rollback()
            failed_task = self.db.get(RegistrationTask, str(task_id))
            self._audit(
                action="registration.task.retry",
                target_id=str(task_id),
                author_id=failed_task.author_id if failed_task else None,
                result="failure",
                error=exc,
            )
            self.db.commit()
            raise
        except IntegrityError as exc:
            self.db.rollback()
            if "uk_registration_blocking_scope" not in str(exc):
                raise
            failed_task = self.db.get(RegistrationTask, str(task_id))
            conflict = AppError(
                409,
                "REGISTRATION_TASK_CONFLICT",
                "同一作者和投稿入口已有替代任务，不能重试旧任务",
            )
            self._audit(
                action="registration.task.retry",
                target_id=str(task_id),
                author_id=failed_task.author_id if failed_task else None,
                result="failure",
                error=conflict,
            )
            self.db.commit()
            raise conflict from exc

    def confirm_manual_registration(
        self, task_id: str, *, evidence_ref: str
    ) -> RegistrationTask:
        evidence = evidence_ref.strip()
        try:
            task = self._task_for_update(task_id)
            if task.task_status not in {
                "NEEDS_MANUAL_REVIEW",
                "SUBMISSION_UNKNOWN",
            }:
                raise AppError(
                    409,
                    "INVALID_TASK_STATE",
                    "只有人工复核或结果未知的任务可以人工确认注册",
                )
            if not evidence:
                raise AppError(422, "VALIDATION_ERROR", "请提供人工注册证据")
            before = {
                "task_status": task.task_status,
                "current_step": task.current_step,
                "retryable": task.retryable,
            }
            self.workflow.mark_registered(
                task,
                actor_id=self.user.id,
                evidence_ref=evidence,
                reason="COMPLETED",
            )
            task.completed_at = utc_now()
            task.retryable = False
            task.worker_id = None
            task.lease_expires_at = None
            task.error_code = None
            task.error_message = None
            self._audit(
                action="registration.task.manual_confirm",
                target_id=task.id,
                author_id=task.author_id,
                result="success",
                before=before,
                after={
                    "task_status": task.task_status,
                    "current_step": task.current_step,
                    "retryable": task.retryable,
                    "evidence_recorded": True,
                    "evidence_sha256": hashlib.sha256(
                        evidence.encode("utf-8")
                    ).hexdigest(),
                },
            )
            self.db.commit()
            return task
        except AppError as exc:
            self.db.rollback()
            failed_task = self.db.get(RegistrationTask, str(task_id))
            self._audit(
                action="registration.task.manual_confirm",
                target_id=str(task_id),
                author_id=failed_task.author_id if failed_task else None,
                result="failure",
                error=exc,
            )
            self.db.commit()
            raise

    def create_confirmation_challenge(self, task_id: str) -> ConfirmationChallenge:
        try:
            task = self._task_for_update(task_id)
            if task.task_status != "READY_TO_SUBMIT":
                raise AppError(
                    409, "INVALID_TASK_STATE", "当前注册任务不能签发提交确认"
                )
            from app.automation.editorial_manager_registration import (
                registration_confirmation_summary,
            )

            challenge = ConfirmationService(self.db).create_challenge(
                task=task,
                action_type="SUBMIT_REGISTRATION",
                summary=registration_confirmation_summary(task),
                user=self.user,
            )
            self._audit(
                action="registration.confirmation_challenge",
                target_id=task.id,
                author_id=task.author_id,
                result="success",
                after={"task_status": task.task_status},
            )
            self.db.commit()
            return challenge
        except Exception:
            self.db.rollback()
            raise

    def confirm_submission(
        self,
        task_id: str,
        *,
        confirmation_id: str,
        token: str,
        summary_hash: str,
    ) -> RegistrationTask:
        task = self._task_for_update(task_id)
        try:
            ConfirmationService(self.db).consume(
                task,
                confirmation_id,
                token,
                summary_hash,
                self.user,
                expected_action="SUBMIT_REGISTRATION",
                legal_states={"READY_TO_SUBMIT"},
            )
            self.workflow._transition(
                task, "PENDING", reason="SUBMISSION_CONFIRMED"
            )
            now = utc_now()
            task.available_at = now
            task.completed_at = None
            task.retryable = False
            self._audit(
                action="registration.confirm_submission",
                target_id=task.id,
                author_id=task.author_id,
                result="success",
                after={
                    "task_status": task.task_status,
                    "current_step": task.current_step,
                    "retryable": False,
                },
            )
            self.db.commit()
            return task
        except Exception:
            self.db.rollback()
            raise

    def open_local_handoff(
        self,
        task_id: str,
        reason: HandoffReason,
        *,
        coordinator: HandoffCoordinator | None = None,
    ) -> str:
        try:
            task = self._task_for_update(task_id)
            if task.task_status != "NEEDS_MANUAL_ACTION":
                raise AppError(
                    409, "INVALID_TASK_STATE", "当前注册任务不需要本地人工接管"
                )
            if task.last_external_action is not None:
                raise AppError(
                    409,
                    "PLATFORM_RECONCILIATION_REQUIRED",
                    "涉及外部动作的接管必须先核查平台实际状态",
                )
            portal = self.db.get(JournalSubmissionPortal, task.portal_id)
            if portal is None:
                raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
            request = HandoffRequest(
                id=str(uuid4()),
                task_id=task.id,
                reason=reason,
                expires_at=datetime.now(UTC) + timedelta(minutes=30),
                portal_url=portal.final_url,
                allowed_hosts=tuple(portal.adapter_allowed_domains or []),
            )
            (coordinator or LocalHandoffCoordinator()).open(request)
            task.browser_handoff_id = request.id
            task.current_step = f"HANDOFF_{reason.upper()}"
            task.last_activity_at = utc_now()
            self._audit(
                action="registration.handoff.open",
                target_id=task.id,
                author_id=task.author_id,
                result="success",
                after={
                    "task_status": task.task_status,
                    "current_step": task.current_step,
                },
            )
            self.db.commit()
            return request.id
        except Exception:
            self.db.rollback()
            raise

    def resume_task(
        self,
        task_id: str,
        *,
        coordinator: HandoffCoordinator | None = None,
    ) -> RegistrationTask:
        try:
            task = self._task_for_update(task_id)
            if task.browser_handoff_id is not None:
                (coordinator or LocalHandoffCoordinator()).complete(
                    task.browser_handoff_id
                )
            self.workflow.resume(task, actor_id=self.user.id)
            self._audit(
                action="registration.handoff.resume",
                target_id=task.id,
                author_id=task.author_id,
                result="success",
                after={
                    "task_status": task.task_status,
                    "current_step": task.current_step,
                    "retryable": False,
                },
            )
            self.db.commit()
            return task
        except Exception:
            self.db.rollback()
            raise

    def request_remote_handoff(
        self, task_id: str, reason: HandoffReason
    ) -> RegistrationTask:
        try:
            self._task_for_update(task_id)
            raise AppError(
                409,
                "HANDOFF_LOCAL_ONLY",
                "请在 Worker 主机完成浏览器人工接管",
            )
        finally:
            self.db.rollback()
