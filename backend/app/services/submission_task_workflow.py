"""Reason-bearing transitions for submission automation tasks."""

from __future__ import annotations

import hashlib
import json
from typing import NoReturn

from app.core.errors import AppError
from app.models import SubmissionConfirmation, SubmissionTask, utc_now

FINAL_SUBMIT_ACTION = "FINAL_SUBMIT"
FINAL_SUBMIT_STARTED = "FINAL_SUBMIT_STARTED"

_CANCELLABLE = frozenset(
    {
        "PENDING",
        "PROCESSING",
        "NEEDS_MANUAL_ACTION",
        "NEEDS_SUBMISSION_CONFIRMATION",
    }
)


def confirmation_summary_hash(task: SubmissionTask) -> str:
    encoded = json.dumps(
        {"payload_hash": task.payload_hash, "summary": task.confirmation_summary},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _invalid_state() -> NoReturn:
    raise AppError(409, "INVALID_TASK_STATE", "当前投稿任务状态不允许该操作")


def _reconciliation_required() -> NoReturn:
    raise AppError(
        409,
        "PLATFORM_RECONCILIATION_REQUIRED",
        "涉及外部动作的任务必须先核查平台实际状态",
    )


class SubmissionTaskWorkflowService:
    @staticmethod
    def validate_final_confirmation(
        task: SubmissionTask, confirmation: SubmissionConfirmation | None
    ) -> None:
        if (
            confirmation is None
            or confirmation.submission_task_id != task.id
            or confirmation.submission_id != task.submission_id
            or confirmation.action_type != FINAL_SUBMIT_ACTION
            or confirmation.consumed_at is None
        ):
            raise AppError(409, "CONFIRMATION_REQUIRED", "最终投稿需要已消费的人工确认")
        if (
            task.confirmation_summary is None
            or confirmation.summary_hash != confirmation_summary_hash(task)
        ):
            raise AppError(409, "CONFIRMATION_INVALID", "最终确认摘要与冻结任务不匹配")

    @staticmethod
    def cancel(task: SubmissionTask) -> SubmissionTask:
        if task.task_status == "CANCELLED":
            return task
        if task.last_external_action is not None:
            _reconciliation_required()
        if task.task_status not in _CANCELLABLE:
            _invalid_state()
        now = utc_now()
        task.task_status = "CANCELLED"
        task.current_step = "CANCELLED"
        task.cancel_requested = True
        task.retryable = False
        task.worker_id = None
        task.lease_expires_at = None
        task.available_at = now
        task.last_activity_at = now
        task.last_heartbeat_at = now
        task.completed_at = now
        return task

    @staticmethod
    def retry(task: SubmissionTask) -> SubmissionTask:
        if task.last_external_action is not None:
            _reconciliation_required()
        if task.task_status != "FAILED" or not task.retryable:
            _invalid_state()
        now = utc_now()
        task.task_status = "PENDING"
        task.current_step = "RETRY_REQUESTED"
        task.retryable = False
        task.cancel_requested = False
        task.worker_id = None
        task.lease_expires_at = None
        task.available_at = now
        task.last_activity_at = now
        task.last_heartbeat_at = now
        task.completed_at = None
        task.error_code = None
        task.error_message = None
        return task

    @staticmethod
    def resume(task: SubmissionTask) -> SubmissionTask:
        if task.last_external_action is not None:
            _reconciliation_required()
        if task.task_status != "NEEDS_MANUAL_ACTION":
            _invalid_state()
        now = utc_now()
        task.task_status = "PENDING"
        task.current_step = "MANUAL_ACTION_RESUMED"
        task.retryable = False
        task.cancel_requested = False
        task.worker_id = None
        task.lease_expires_at = None
        task.available_at = now
        task.last_activity_at = now
        task.last_heartbeat_at = now
        task.completed_at = None
        task.error_code = None
        task.error_message = None
        return task
