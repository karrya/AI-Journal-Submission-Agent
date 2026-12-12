"""Short-lived, hash-bound, single-use final submission confirmations."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import NoReturn
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import (
    JournalAccount,
    Submission,
    SubmissionConfirmation,
    SubmissionEvidence,
    SubmissionTask,
    User,
    utc_now,
)
from app.schemas.confirmation import ConfirmationChallenge
from app.schemas.submissions import SubmissionConfirmationContextResponse
from app.services.audit import AuditService
from app.services.permissions import Permission, require_author_permission
from app.services.submission_task_workflow import (
    FINAL_SUBMIT_ACTION,
    confirmation_summary_hash,
)

_WAITING_STATE = "NEEDS_SUBMISSION_CONFIRMATION"
_AUDIT_FIELDS = frozenset({"task_status", "current_step"})


def _not_found() -> AppError:
    return AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")


def _invalid_state() -> AppError:
    return AppError(409, "INVALID_TASK_STATE", "当前投稿任务状态不允许该操作")


def _invalid_confirmation() -> AppError:
    return AppError(409, "CONFIRMATION_INVALID", "确认请求无效")


class SubmissionConfirmationService:
    def __init__(self, db: Session, request_id: str | None = None):
        self.db = db
        self.request_id = request_id or str(uuid4())

    def latest_task(self, submission_id: str) -> SubmissionTask:
        task = self.db.scalar(
            select(SubmissionTask)
            .where(SubmissionTask.submission_id == str(submission_id))
            .order_by(SubmissionTask.created_at.desc(), SubmissionTask.id.desc())
            .limit(1)
        )
        if task is None:
            raise _not_found()
        return task

    def _require_author(
        self, task: SubmissionTask, user: User, permission: Permission
    ) -> Submission:
        submission = self.db.get(Submission, task.submission_id)
        if submission is None:
            raise _not_found()
        try:
            author = require_author_permission(
                self.db,
                user,
                submission.author_id,
                permission,
                request_id=self.request_id,
            )
        except AppError as exc:
            if exc.status_code == 404:
                raise AppError(
                    403, "PERMISSION_DENIED", "当前用户无权执行此操作"
                ) from None
            raise
        if author.deleted_at is not None or author.status != "active":
            raise AppError(403, "PERMISSION_DENIED", "当前用户无权执行此操作")
        return submission

    def _audit(
        self,
        *,
        action: str,
        task: SubmissionTask,
        user: User,
        before: dict,
        after: dict,
    ) -> None:
        submission = self.db.get(Submission, task.submission_id)
        AuditService(self.db).record(
            actor_user_id=user.id,
            actor_type="user",
            category="business",
            action=action,
            target_type="submission_task",
            target_id=task.id,
            author_id=submission.author_id if submission else None,
            request_id=self.request_id,
            result="success",
            before=before,
            after=after,
            allowed_fields=_AUDIT_FIELDS,
        )

    def context(
        self, *, task: SubmissionTask, user: User
    ) -> SubmissionConfirmationContextResponse:
        self._require_author(task, user, Permission.SUBMISSION_READ)
        if task.confirmation_summary is None:
            raise AppError(409, "CONFIRMATION_INVALID", "投稿任务缺少冻结确认摘要")
        evidence_ids = self.db.scalars(
            select(SubmissionEvidence.id)
            .where(SubmissionEvidence.submission_task_id == task.id)
            .order_by(SubmissionEvidence.created_at, SubmissionEvidence.id)
        ).all()
        return SubmissionConfirmationContextResponse(
            submission_id=UUID(task.submission_id),
            task_id=UUID(task.id),
            task_status=task.task_status,
            summary=task.confirmation_summary,
            summary_hash=confirmation_summary_hash(task),
            evidence_ids=[UUID(item) for item in evidence_ids],
            allowed_actions=(
                ["confirm_submission"]
                if task.task_status == _WAITING_STATE and evidence_ids
                else []
            ),
        )

    def create_challenge(
        self,
        *,
        task: SubmissionTask,
        user: User,
        ttl_seconds: int = 600,
    ) -> ConfirmationChallenge:
        try:
            self._require_author(task, user, Permission.SUBMISSION_CONFIRM)
            if task.task_status != _WAITING_STATE:
                raise _invalid_state()
            if task.confirmation_summary is None:
                raise _invalid_confirmation()
            if self.db.scalar(
                select(SubmissionEvidence.id)
                .where(SubmissionEvidence.submission_task_id == task.id)
                .limit(1)
            ) is None:
                raise AppError(
                    409,
                    "CONFIRMATION_EVIDENCE_REQUIRED",
                    "最终确认前必须保存提交前证据",
                )
            token = secrets.token_urlsafe(32)
            record = SubmissionConfirmation(
                submission_id=task.submission_id,
                submission_task_id=task.id,
                action_type=FINAL_SUBMIT_ACTION,
                summary_hash=confirmation_summary_hash(task),
                token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
                requested_by=user.id,
                expires_at=utc_now() + timedelta(seconds=ttl_seconds),
            )
            self.db.add(record)
            self.db.flush()
            self._audit(
                action="submission.confirmation_challenge.create",
                task=task,
                user=user,
                before={
                    "task_status": task.task_status,
                    "current_step": task.current_step,
                },
                after={
                    "task_status": task.task_status,
                    "current_step": task.current_step,
                },
            )
            return ConfirmationChallenge(
                id=record.id,
                token=token,
                summary_hash=record.summary_hash,
            )
        except Exception:
            self.db.rollback()
            raise

    def consume(
        self,
        *,
        task: SubmissionTask,
        confirmation_id: str,
        token: str,
        summary_hash: str,
        user: User,
    ) -> SubmissionConfirmation:
        try:
            locked_task = self.db.scalar(
                select(SubmissionTask)
                .where(SubmissionTask.id == task.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if locked_task is None:
                raise _not_found()
            self._require_author(locked_task, user, Permission.SUBMISSION_CONFIRM)
            submission = self.db.get(Submission, locked_task.submission_id)
            account = self.db.get(JournalAccount, locked_task.journal_account_id)
            if (
                submission is None
                or account is None
                or account.status != "active"
                or account.author_id != submission.author_id
                or account.portal_id != locked_task.portal_id
            ):
                raise AppError(
                    409,
                    "SUBMISSION_PREREQUISITE_INVALID",
                    "冻结期刊账号已不可用",
                )
            now = utc_now()
            current_summary_hash = confirmation_summary_hash(locked_task)
            token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
            legal_task = select(SubmissionTask.id).where(
                SubmissionTask.id == locked_task.id,
                SubmissionTask.task_status == _WAITING_STATE,
                SubmissionTask.cancel_requested.is_(False),
                SubmissionTask.last_external_action.is_(None),
            )
            result = self.db.execute(
                update(SubmissionConfirmation)
                .where(
                    SubmissionConfirmation.id == str(confirmation_id),
                    SubmissionConfirmation.submission_id == locked_task.submission_id,
                    SubmissionConfirmation.submission_task_id == locked_task.id,
                    SubmissionConfirmation.submission_task_id.in_(legal_task),
                    SubmissionConfirmation.action_type == FINAL_SUBMIT_ACTION,
                    SubmissionConfirmation.requested_by == user.id,
                    SubmissionConfirmation.consumed_at.is_(None),
                    SubmissionConfirmation.expires_at > now,
                    SubmissionConfirmation.token_hash == token_hash,
                    SubmissionConfirmation.summary_hash == current_summary_hash,
                    SubmissionConfirmation.summary_hash == summary_hash,
                )
                .values(consumed_at=now)
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                self._reject_consume(
                    task=locked_task,
                    task_status=locked_task.task_status,
                    current_summary_hash=current_summary_hash,
                    confirmation_id=str(confirmation_id),
                    token_hash=token_hash,
                    client_summary_hash=summary_hash,
                    user=user,
                    now=now,
                )

            transitioned = self.db.execute(
                update(SubmissionTask)
                .where(
                    SubmissionTask.id == locked_task.id,
                    SubmissionTask.task_status == _WAITING_STATE,
                    SubmissionTask.cancel_requested.is_(False),
                    SubmissionTask.last_external_action.is_(None),
                )
                .values(
                    task_status="PENDING",
                    current_step="FINAL_SUBMIT_AUTHORIZED",
                    retryable=False,
                    available_at=now,
                    worker_id=None,
                    lease_expires_at=None,
                    last_heartbeat_at=now,
                    last_activity_at=now,
                    completed_at=None,
                    error_code=None,
                    error_message=None,
                )
                .execution_options(synchronize_session=False)
            )
            if transitioned.rowcount != 1:
                self.db.rollback()
                raise _invalid_state()
            self.db.refresh(locked_task)
            record = self.db.scalar(
                select(SubmissionConfirmation)
                .where(SubmissionConfirmation.id == str(confirmation_id))
                .execution_options(populate_existing=True)
            )
            if record is None:
                raise _invalid_confirmation()
            self._audit(
                action="submission.confirm",
                task=locked_task,
                user=user,
                before={
                    "task_status": _WAITING_STATE,
                    "current_step": "AWAITING_FINAL_SUBMIT_CONFIRMATION",
                },
                after={
                    "task_status": locked_task.task_status,
                    "current_step": locked_task.current_step,
                },
            )
            self.db.commit()
            return record
        except Exception:
            self.db.rollback()
            raise

    def _reject_consume(
        self,
        *,
        task: SubmissionTask,
        task_status: str,
        current_summary_hash: str,
        confirmation_id: str,
        token_hash: str,
        client_summary_hash: str,
        user: User,
        now: datetime,
    ) -> NoReturn:
        self.db.rollback()
        record = self.db.scalar(
            select(SubmissionConfirmation)
            .where(SubmissionConfirmation.id == confirmation_id)
            .execution_options(populate_existing=True)
        )
        if (
            record is None
            or record.submission_id != task.submission_id
            or record.submission_task_id != task.id
            or record.action_type != FINAL_SUBMIT_ACTION
            or record.requested_by != user.id
            or not secrets.compare_digest(record.token_hash, token_hash)
            or not secrets.compare_digest(record.summary_hash, client_summary_hash)
        ):
            raise _invalid_confirmation()
        if record.consumed_at is not None:
            raise AppError(409, "CONFIRMATION_CONSUMED", "确认已使用")
        if record.expires_at <= now:
            raise AppError(409, "CONFIRMATION_EXPIRED", "确认已过期")
        if task_status != _WAITING_STATE:
            raise _invalid_state()
        if not secrets.compare_digest(record.summary_hash, current_summary_hash):
            raise _invalid_confirmation()
        raise _invalid_confirmation()
