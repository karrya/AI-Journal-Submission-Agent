"""Deterministic safety policy for universal submission actions."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Mapping

from app.automation.adapters import AdapterExecutionError
from app.automation.submission_actions import (
    CheckAction,
    ClickAction,
    FillAction,
    FinalSubmitAction,
    ReceiptAction,
    ReviewReadyAction,
    SelectAction,
    TargetedAction,
    UploadAction,
)

_DANGEROUS_MARKERS = (
    "pay",
    "purchase",
    "subscribe",
    "delete",
    "remove account",
    "cancel account",
    "change password",
    "withdraw manuscript",
    "付款",
    "删除账号",
    "修改密码",
)
_FINAL_MARKERS = (
    "submit manuscript",
    "submit submission",
    "finish submission",
    "complete submission",
    "approve and submit",
    "submit for review",
    "提交稿件",
    "完成投稿",
    "最终提交",
    "确认提交",
)
_FINAL_EXACT_LABELS = frozenset(
    {"submit", "提交", "finish", "complete", "完成", "finish submission", "complete submission"}
)
_PHASE_ACTIONS = {
    "AUTHENTICATE": frozenset({"fill", "click", "wait", "handoff"}),
    "START_OR_RESTORE_DRAFT": frozenset(
        {"fill", "select", "check", "click", "upload", "wait", "handoff"}
    ),
    "EDIT_METADATA": frozenset(
        {"fill", "select", "check", "click", "upload", "wait", "handoff"}
    ),
    "EDIT_AUTHORS": frozenset(
        {"fill", "select", "check", "click", "upload", "wait", "handoff"}
    ),
    "UPLOAD_FILES": frozenset(
        {"fill", "select", "check", "click", "upload", "wait", "handoff"}
    ),
    "ADDITIONAL_REQUIREMENTS": frozenset(
        {"fill", "select", "check", "click", "upload", "wait", "handoff"}
    ),
    "REVIEW": frozenset({"review_ready", "wait", "handoff"}),
    "FINAL_SUBMIT": frozenset({"final_submit", "handoff"}),
    "RECEIPT": frozenset({"receipt", "wait", "handoff"}),
}
_CLICK_LABELS = {
    "next": ("next", "continue", "proceed", "下一步", "继续"),
    "previous": ("back", "previous", "返回", "上一步"),
    "save_draft": ("save", "start", "create", "new submission", "保存", "新建", "创建"),
    "build_review": ("review", "build", "generate", "preview", "回读", "生成"),
    "sign_in": ("sign in", "log in", "login", "登录"),
}
_CONSENT_MARKERS = (
    "i agree",
    "terms and conditions",
    "terms of service",
    "privacy policy",
    "accept the",
    "同意",
    "条款",
    "隐私",
)


@dataclass(frozen=True)
class SubmissionActionContext:
    phase: str
    observation_id: str
    control_labels: Mapping[str, str]
    control_types: Mapping[str, str] = field(default_factory=dict)
    allowed_file_ids: frozenset[str] = field(default_factory=frozenset)
    final_submission_allowed: bool = False
    step_count: int = 0
    recent_actions: tuple[str, ...] = ()


class SubmissionActionPolicy:
    def __init__(self, *, max_steps: int = 80):
        self.max_steps = max_steps

    @staticmethod
    def _error(code: str, message: str) -> AdapterExecutionError:
        return AdapterExecutionError(message, retryable=False, code=code)

    @staticmethod
    def _normalized(value: str) -> str:
        return " ".join(str(value).casefold().split())

    @classmethod
    def _final_label(cls, label: str) -> bool:
        normalized = cls._normalized(label)
        return (
            normalized in _FINAL_EXACT_LABELS
            or re.search(r"\bsubmit\b", normalized) is not None
            or any(marker in normalized for marker in _FINAL_MARKERS)
        )

    @staticmethod
    def _fingerprint(action) -> str:
        return ":".join(
            str(value)
            for value in (
                action.kind,
                getattr(action, "control_id", ""),
                getattr(action, "intent", ""),
                getattr(action, "field_key", ""),
                getattr(action, "submission_file_id", ""),
            )
            if value
        )

    def _validate_target(self, action, context: SubmissionActionContext) -> None:
        if not isinstance(action, TargetedAction):
            return
        if action.observation_id != context.observation_id:
            raise self._error("STALE_OBSERVATION", "AI 观察已过期")
        control_ids = [action.control_id]
        if isinstance(action, ReceiptAction):
            control_ids.append(action.status_control_id)
        if any(item not in context.control_labels for item in control_ids):
            raise self._error("STALE_OBSERVATION", "AI 控件不属于最新观察")
        labels = [context.control_labels[item] for item in control_ids]
        if any(
            marker in self._normalized(label)
            for label in labels
            for marker in _DANGEROUS_MARKERS
        ):
            raise self._error(
                "AI_ACTION_NOT_ALLOWED", "AI 不能执行付款、删除、撤稿或改密动作"
            )

    def validate(self, action, context: SubmissionActionContext):
        if context.step_count >= self.max_steps:
            raise self._error("AI_STEP_LIMIT", "AI 投稿步骤超过上限")
        fingerprint = self._fingerprint(action)
        recent = (*context.recent_actions[-2:], fingerprint)
        if len(recent) == 3 and len(set(recent)) == 1:
            raise self._error("AI_ACTION_LOOP", "AI 投稿动作循环")
        self._validate_target(action, context)
        if isinstance(action, FillAction) and action.field_key in {
            "secret", "confirm_secret"
        }:
            if (
                context.phase != "AUTHENTICATE"
                or context.control_types.get(action.control_id) != "password"
            ):
                raise self._error(
                    "CREDENTIAL_TARGET_NOT_ALLOWED",
                    "密码只能填入认证阶段的密码控件",
                )
        if isinstance(action, ClickAction):
            label = self._normalized(context.control_labels[action.control_id])
            markers = _CLICK_LABELS.get(action.intent, ())
            if not self._final_label(label) and not any(
                marker in label for marker in markers
            ):
                raise self._error(
                    "AI_ACTION_NOT_ALLOWED", "导航动作与页面按钮语义不匹配"
                )

        if isinstance(action, FinalSubmitAction):
            if context.phase != "FINAL_SUBMIT":
                raise self._error("FINAL_SUBMIT_NOT_ALLOWED", "当前阶段不能最终投稿")
            if not context.final_submission_allowed:
                raise self._error("CONFIRMATION_REQUIRED", "最终投稿需要人工确认")
            label = context.control_labels[action.control_id]
            if not self._final_label(label):
                raise self._error(
                    "FINAL_SUBMIT_LABEL_MISMATCH", "最终动作目标不是投稿提交按钮"
                )
            return action

        if context.phase == "FINAL_SUBMIT":
            raise self._error("FINAL_SUBMIT_ONLY", "最终阶段只能执行已确认的提交动作")

        if isinstance(action, TargetedAction) and self._final_label(
            context.control_labels[action.control_id]
        ):
            raise self._error("FINAL_SUBMIT_NOT_ALLOWED", "准备阶段不能最终投稿")

        if isinstance(action, CheckAction):
            label = self._normalized(context.control_labels[action.control_id])
            if any(marker in label for marker in _CONSENT_MARKERS):
                raise self._error("TERMS_NOT_AUTHORIZED", "未知条款需要人工确认")

        if isinstance(action, (FillAction, SelectAction, CheckAction, UploadAction)):
            if context.phase in {"REVIEW", "RECEIPT"}:
                raise self._error("REVIEW_READ_ONLY", "回读和回执阶段不能修改材料")

        if isinstance(action, UploadAction):
            if action.submission_file_id not in context.allowed_file_ids:
                raise self._error(
                    "SUBMISSION_FILE_NOT_FROZEN", "只能上传本次冻结清单中的文件"
                )

        if isinstance(action, ReviewReadyAction) and context.phase != "REVIEW":
            raise self._error("REVIEW_NOT_READY", "当前页面不能作为投稿回读")
        if isinstance(action, ReceiptAction) and context.phase != "RECEIPT":
            raise self._error("RECEIPT_NOT_ALLOWED", "当前阶段不能读取投稿回执")
        if action.kind not in _PHASE_ACTIONS.get(context.phase, frozenset()):
            raise self._error("AI_ACTION_NOT_ALLOWED", "当前投稿阶段不允许该动作")
        return action
