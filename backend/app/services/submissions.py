"""Authorized submission creation, queries, and manual state transitions."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.automation.editorial_manager_config import required_declaration_names
from app.core.config import get_settings
from app.models import (
    Author,
    Journal,
    JournalSubmissionPortal,
    Publisher,
    Submission,
    SubmissionConfirmation,
    SubmissionStatusHistory,
    SubmissionTask,
    User,
)
from app.repositories.submissions import SubmissionRepository
from app.schemas.submissions import (
    SUBMISSION_STATUSES,
    SubmissionCreate,
    SubmissionHistoryListResponse,
    SubmissionHistoryResponse,
    SubmissionPage,
    SubmissionResponse,
    SubmissionTransition,
)
from app.services.audit import AuditService
from app.services.permissions import Permission, require_author_permission
from app.services.submission_task_workflow import SubmissionTaskWorkflowService
from app.services.submission_workflow import SubmissionWorkflowService

_AUDIT_FIELDS = frozenset(
    {
        "manuscript_id",
        "author_id",
        "journal_id",
        "portal_id",
        "round_number",
        "platform_code",
        "status",
        "submitted_at",
        "external_manuscript_id",
        "external_status",
    }
)


def _not_found() -> AppError:
    return AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")


def _validation(message: str) -> AppError:
    return AppError(422, "VALIDATION_ERROR", message)


def _permission_denied() -> AppError:
    return AppError(403, "PERMISSION_DENIED", "当前用户无权执行此操作")


def _utc(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _mysql_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _is_unique_violation(error: IntegrityError) -> bool:
    return bool(error.orig is not None and error.orig.args and error.orig.args[0] == 1062)


class SubmissionService:
    def __init__(self, db: Session, user: User, request_id: str | None = None):
        self.db = db
        self.user = user
        self.request_id = request_id or str(uuid4())
        self.repository = SubmissionRepository(db)
        self.workflow = SubmissionWorkflowService()
        self.task_workflow = SubmissionTaskWorkflowService()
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

    def _audit(
        self,
        *,
        action: str,
        submission: Submission,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
    ) -> None:
        self.audit.record(
            actor_user_id=self.user.id,
            actor_type="user",
            category="business",
            action=action,
            target_type="submission",
            target_id=submission.id,
            author_id=submission.author_id,
            request_id=self.request_id,
            result="success",
            before=before,
            after=after,
            allowed_fields=_AUDIT_FIELDS,
        )

    def _response(self, submission: Submission) -> SubmissionResponse:
        journal = self.db.get(Journal, submission.journal_id)
        publisher = (
            self.db.get(Publisher, journal.publisher_id) if journal is not None else None
        )
        portal = self.db.get(JournalSubmissionPortal, submission.portal_id)
        if journal is None or publisher is None or portal is None:
            raise _not_found()
        values = {
            field: getattr(submission, field)
            for field in (
                "id",
                "manuscript_id",
                "author_id",
                "journal_id",
                "portal_id",
                "round_number",
                "status",
                "platform_code",
                "external_manuscript_id",
                "external_status",
                "notes",
                "submitted_at",
                "last_checked_at",
                "created_at",
                "updated_at",
                "created_by",
            )
        }
        latest_task = self.db.scalar(
            select(SubmissionTask)
            .where(SubmissionTask.submission_id == submission.id)
            .order_by(SubmissionTask.created_at.desc(), SubmissionTask.id.desc())
            .limit(1)
        )
        values.update(
            journal_name=journal.name,
            publisher_name=publisher.name,
            latest_task_status=(
                latest_task.task_status if latest_task is not None else None
            ),
            latest_task_step=(
                latest_task.current_step if latest_task is not None else None
            ),
            automation_enabled=(
                get_settings().submission_ai_automation_enabled
                if latest_task is not None
                and latest_task.adapter_code == "UNIVERSAL_AI"
                else get_settings().submission_em_automation_enabled
                and portal.platform_code == "EDITORIAL_MANAGER"
                and portal.adapter_support_status == "SUPPORTED"
                and portal.support_status == "SUPPORTED"
                and portal.verification_status == "VERIFIED"
            ),
            required_declarations=(
                []
                if latest_task is not None
                and latest_task.adapter_code == "UNIVERSAL_AI"
                else required_declaration_names(portal.adapter_capability_config)
            ),
            allowed_transitions=(
                []
                if self.db.scalar(
                    select(SubmissionTask.id)
                    .where(
                        SubmissionTask.submission_id == submission.id,
                        SubmissionTask.active_scope == "BLOCKED",
                    )
                    .limit(1)
                )
                else self.workflow.allowed_targets(submission.status)
            ),
        )
        for field in ("submitted_at", "last_checked_at", "created_at", "updated_at"):
            values[field] = _utc(values[field])
        return SubmissionResponse.model_validate(values)

    def _validate_create_target(
        self, manuscript, payload: SubmissionCreate
    ) -> tuple[Journal, JournalSubmissionPortal]:
        author_id = str(payload.author_id)
        journal_id = str(payload.journal_id)
        portal_id = str(payload.portal_id)
        if author_id != manuscript.owner_author_id:
            raise _validation("投稿作者必须是稿件所有者")
        if not self.repository.has_authorship(
            manuscript_id=manuscript.id, author_id=author_id
        ):
            raise _validation("投稿作者必须是稿件署名作者")
        if self.repository.get_author(author_id) is None:
            raise _validation("投稿作者不存在或不可用")
        journal = self.repository.get_journal(journal_id)
        portal = self.repository.get_portal(portal_id)
        if journal is None or portal is None or portal.journal_id != journal.id:
            raise _validation("期刊与投稿入口不匹配或不可用")
        if not (journal.platform_code or portal.platform_code):
            raise _validation("投稿入口缺少平台信息")
        return journal, portal

    def create_for_manuscript(
        self, manuscript_id: str, payload: SubmissionCreate
    ) -> SubmissionResponse:
        try:
            manuscript = self.repository.lock_manuscript(manuscript_id)
            if manuscript is None:
                raise _not_found()
            if manuscript.status == "archived":
                raise AppError(409, "INVALID_MANUSCRIPT_STATE", "归档稿件不能新建投稿")
            journal, portal = self._validate_create_target(manuscript, payload)
            self._require_author(
                str(payload.author_id),
                Permission.SUBMISSION_READ,
                Permission.SUBMISSION_MANAGE,
            )
            if not (
                self.repository.has_verified_account(
                    author_id=str(payload.author_id), portal_id=portal.id
                )
                or self.repository.has_completed_registration(
                    author_id=str(payload.author_id), portal_id=portal.id
                )
            ):
                raise AppError(
                    422,
                    "SUBMISSION_ACCOUNT_NOT_REGISTERED",
                    "稿件所有者尚未在该期刊注册并完成验证，请先注册",
                )
            submission = self.repository.add(
                Submission(
                    manuscript_id=manuscript.id,
                    author_id=str(payload.author_id),
                    journal_id=journal.id,
                    portal_id=str(payload.portal_id),
                    round_number=self.repository.next_round_number(
                        manuscript_id=manuscript.id, journal_id=journal.id
                    ),
                    status="planned",
                    platform_code=journal.platform_code or portal.platform_code,
                    notes=payload.notes,
                    created_by=self.user.id,
                )
            )
            if manuscript.status == "draft":
                manuscript.status = "active"
            self.db.flush()
            self._audit(
                action="submission.create",
                submission=submission,
                after={
                    "manuscript_id": submission.manuscript_id,
                    "author_id": submission.author_id,
                    "journal_id": submission.journal_id,
                    "portal_id": submission.portal_id,
                    "round_number": submission.round_number,
                    "platform_code": submission.platform_code,
                    "status": submission.status,
                },
            )
            response = self._response(submission)
            self.db.commit()
            return response
        except IntegrityError as exc:
            self.db.rollback()
            if _is_unique_violation(exc):
                raise AppError(
                    409, "SUBMISSION_ROUND_ACTIVE", "同一期刊已有有效投稿轮次"
                ) from None
            raise
        except Exception:
            self.db.rollback()
            raise

    def list(
        self,
        manuscript_id: str,
        *,
        page: int,
        page_size: int,
        status: str | None,
    ) -> SubmissionPage:
        if page < 1 or not 1 <= page_size <= 100:
            raise _validation("分页参数不合法")
        if status is not None and status not in SUBMISSION_STATUSES:
            raise _validation("不支持的投稿状态")
        manuscript = self.repository.get_manuscript(manuscript_id)
        if manuscript is None:
            raise _not_found()
        self._require_author(manuscript.owner_author_id, Permission.SUBMISSION_READ)
        records, total = self.repository.list_page(
            manuscript_id=manuscript_id,
            page=page,
            page_size=page_size,
            status=status,
        )
        return SubmissionPage(
            items=[self._response(record) for record in records],
            page=page,
            page_size=page_size,
            total=total,
        )

    def get_record(
        self,
        submission_id: str,
        *permissions: Permission,
        lock: bool = False,
    ) -> Submission:
        submission = self.repository.get(submission_id, lock=lock)
        if submission is None:
            raise _not_found()
        self._require_author(
            submission.author_id, *(permissions or (Permission.SUBMISSION_READ,))
        )
        return submission

    def get_mutable_record(
        self,
        submission_id: str,
        *permissions: Permission,
        lock: bool = False,
    ) -> Submission:
        submission = self.get_record(submission_id, *permissions, lock=lock)
        manuscript = (
            self.repository.lock_manuscript(submission.manuscript_id)
            if lock
            else self.repository.get_manuscript(submission.manuscript_id)
        )
        if manuscript is None:
            raise _not_found()
        if manuscript.status == "archived":
            raise AppError(409, "INVALID_MANUSCRIPT_STATE", "归档稿件不能修改投稿")
        return submission

    def get(self, submission_id: str) -> SubmissionResponse:
        return self._response(self.get_record(submission_id))

    def history(self, submission_id: str) -> SubmissionHistoryListResponse:
        self.get_record(submission_id)
        records = self.db.scalars(
            select(SubmissionStatusHistory)
            .where(SubmissionStatusHistory.submission_id == submission_id)
            .order_by(SubmissionStatusHistory.created_at, SubmissionStatusHistory.id)
        )
        items = []
        for record in records:
            items.append(
                SubmissionHistoryResponse.model_validate(
                    {
                        "id": record.id,
                        "submission_id": record.submission_id,
                        "from_status": record.from_status,
                        "to_status": record.to_status,
                        "source": record.source,
                        "task_id": record.task_id,
                        "actor_user_id": record.actor_user_id,
                        "note": record.note,
                        "created_at": _utc(record.created_at),
                    }
                )
            )
        return SubmissionHistoryListResponse(items=items)

    def latest_task(self, submission_id: str) -> SubmissionTask:
        self.get_record(submission_id)
        task = self.db.scalar(
            select(SubmissionTask)
            .where(SubmissionTask.submission_id == submission_id)
            .order_by(SubmissionTask.created_at.desc(), SubmissionTask.id.desc())
            .limit(1)
        )
        if task is None:
            raise _not_found()
        return task

    def _latest_task_for_update(self, submission_id: str) -> SubmissionTask:
        task = self.db.scalar(
            select(SubmissionTask)
            .where(SubmissionTask.submission_id == submission_id)
            .order_by(SubmissionTask.created_at.desc(), SubmissionTask.id.desc())
            .limit(1)
            .with_for_update()
        )
        if task is None:
            raise _not_found()
        return task

    def _action_target(
        self, submission_id: str
    ) -> tuple[Submission, SubmissionTask]:
        submission = self.get_mutable_record(
            submission_id,
            Permission.SUBMISSION_READ,
            Permission.SUBMISSION_MANAGE,
            lock=True,
        )
        return submission, self._latest_task_for_update(submission.id)

    def cancel(self, submission_id: str) -> SubmissionTask:
        try:
            submission, task = self._action_target(submission_id)
            consumed = self.db.scalar(
                select(SubmissionConfirmation.id)
                .where(
                    SubmissionConfirmation.submission_task_id == task.id,
                    SubmissionConfirmation.consumed_at.is_not(None),
                )
                .limit(1)
            )
            if consumed is not None:
                raise AppError(
                    409,
                    "CONFIRMATION_CONSUMED",
                    "最终确认已消费，不能普通取消投稿任务",
                )
            if submission.status not in {"preparing", "awaiting_confirmation"}:
                raise AppError(
                    409, "INVALID_SUBMISSION_STATE", "当前投稿状态不能取消自动化任务"
                )
            previous = submission.status
            self.task_workflow.cancel(task)
            submission.status = "cancelled"
            self.repository.add_history(
                SubmissionStatusHistory(
                    submission_id=submission.id,
                    from_status=previous,
                    to_status="cancelled",
                    source="automation",
                    task_id=task.id,
                    actor_user_id=self.user.id,
                    note="用户取消投稿自动化任务",
                )
            )
            self._audit(
                action="submission.cancel",
                submission=submission,
                before={"status": previous},
                after={"status": "cancelled"},
            )
            self.db.commit()
            from app.automation.submission_handoff_manager import (
                SubmissionHandoffManager,
            )

            SubmissionHandoffManager.cancel_task(task.id)
            return task
        except Exception:
            self.db.rollback()
            raise

    def retry(self, submission_id: str) -> SubmissionTask:
        try:
            submission, task = self._action_target(submission_id)
            self.task_workflow.retry(task)
            self._audit(
                action="submission.retry",
                submission=submission,
                before={"status": submission.status},
                after={"status": submission.status},
            )
            self.db.commit()
            return task
        except IntegrityError:
            self.db.rollback()
            raise AppError(
                409,
                "SUBMISSION_TASK_ACTIVE",
                "同一投稿或期刊账号已有替代任务，不能重试旧任务",
            ) from None
        except Exception:
            self.db.rollback()
            raise

    def resume(self, submission_id: str) -> SubmissionTask:
        try:
            submission, task = self._action_target(submission_id)
            self.task_workflow.resume(task)
            self._audit(
                action="submission.resume",
                submission=submission,
                before={"status": submission.status},
                after={"status": submission.status},
            )
            self.db.commit()
            return task
        except IntegrityError:
            self.db.rollback()
            raise AppError(
                409,
                "SUBMISSION_TASK_ACTIVE",
                "同一投稿或期刊账号已有替代任务，不能恢复旧任务",
            ) from None
        except Exception:
            self.db.rollback()
            raise

    def transition(
        self, submission_id: str, payload: SubmissionTransition
    ) -> SubmissionResponse:
        try:
            submission = self.get_mutable_record(
                submission_id,
                Permission.SUBMISSION_READ,
                Permission.SUBMISSION_MANAGE,
                lock=True,
            )
            if not payload.note or not payload.note.strip():
                raise _validation("状态流转备注不能为空")
            if self.repository.active_task(submission_id=submission.id) is not None:
                raise AppError(
                    409,
                    "SUBMISSION_TASK_ACTIVE",
                    "活动投稿任务只能通过专用取消、确认或核查动作处理",
                )
            if payload.target == "submitted" and payload.submitted_at is None:
                raise _validation("人工登记已投稿时必须提供实际投稿时间")
            submitted_at = payload.submitted_at
            previous_status = submission.status
            self.workflow.transition(submission, payload.target)
            if payload.target == "submitted" and submitted_at is not None:
                submission.submitted_at = _mysql_utc(submitted_at)
            if payload.external_manuscript_id is not None:
                submission.external_manuscript_id = payload.external_manuscript_id
            if payload.external_status is not None:
                submission.external_status = payload.external_status
            self.repository.add_history(
                SubmissionStatusHistory(
                    submission_id=submission.id,
                    from_status=previous_status,
                    to_status=submission.status,
                    source="manual",
                    actor_user_id=self.user.id,
                    note=payload.note,
                )
            )
            self.db.flush()
            after: dict[str, Any] = {"status": submission.status}
            if payload.target == "submitted" and submitted_at is not None:
                after["submitted_at"] = submitted_at.isoformat()
            if payload.external_manuscript_id is not None:
                after["external_manuscript_id"] = submission.external_manuscript_id
            if payload.external_status is not None:
                after["external_status"] = submission.external_status
            self._audit(
                action="submission.transition",
                submission=submission,
                before={"status": previous_status},
                after=after,
            )
            response = self._response(submission)
            self.db.commit()
            return response
        except Exception:
            self.db.rollback()
            raise
