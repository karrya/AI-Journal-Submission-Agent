"""Universal, policy-gated manuscript preparation agent."""

from __future__ import annotations

import time
from copy import deepcopy

from pydantic import ValidationError

from app.automation.adapters import (
    AdapterContractError,
    AdapterExecutionError,
    EvidenceInput,
    PreparationResult,
    SubmissionReceipt,
)
from app.automation.ai_browser import DraftReference
from app.automation.submission_actions import (
    CheckAction,
    ClickAction,
    FillAction,
    FinalSubmitAction,
    HandoffAction,
    ReceiptAction,
    ReviewReadyAction,
    SelectAction,
    UploadAction,
    WaitAction,
    SubmissionAction,
)
from app.automation.submission_handoff import SubmissionHandoffRequested
from app.automation.submission_policy import (
    SubmissionActionContext,
    SubmissionActionPolicy,
)
from app.automation.submission_summary import SubmissionSummaryBuilder
from app.automation.submission_values import SubmissionValueResolver
from app.services.submission_preparation import canonical_payload_hash

PREPARATION_PHASES = (
    "AUTHENTICATE",
    "START_OR_RESTORE_DRAFT",
    "EDIT_METADATA",
    "EDIT_AUTHORS",
    "UPLOAD_FILES",
    "ADDITIONAL_REQUIREMENTS",
    "REVIEW",
)
_COUNTRY_ALIASES = {
    "CN": {"cn", "china", "中国", "中华人民共和国"},
    "US": {"us", "usa", "united states", "united states of america", "美国"},
    "GB": {"gb", "uk", "united kingdom", "england", "英国"},
    "CA": {"ca", "canada", "加拿大"},
    "AU": {"au", "australia", "澳大利亚", "澳洲"},
    "JP": {"jp", "japan", "日本"},
    "KR": {"kr", "south korea", "korea", "韩国"},
    "SG": {"sg", "singapore", "新加坡"},
    "DE": {"de", "germany", "德国"},
    "FR": {"fr", "france", "法国"},
    "IT": {"it", "italy", "意大利"},
    "ES": {"es", "spain", "西班牙"},
    "NL": {"nl", "netherlands", "荷兰"},
    "SE": {"se", "sweden", "瑞典"},
    "CH": {"ch", "switzerland", "瑞士"},
    "HK": {"hk", "hong kong", "香港"},
    "TW": {"tw", "taiwan", "台湾"},
}


class SubmissionAgent:
    def __init__(
        self,
        browser,
        model,
        policy=None,
        max_steps=80,
        timeout_seconds=900,
        checkpoint_callback=lambda value: None,
        clock=time.monotonic,
    ):
        self.browser = browser
        self.model = model
        self.policy = policy or SubmissionActionPolicy(max_steps=max_steps)
        self.max_steps = max_steps
        self.timeout_seconds = timeout_seconds
        self.checkpoint_callback = checkpoint_callback
        self.clock = clock
        self.checkpoint = {}
        self.context = None
        self.resolver = None
        self.recent_actions = ()

    @staticmethod
    def _error(code: str, message: str, *, retryable=False):
        return AdapterExecutionError(message, retryable=retryable, code=code)

    def _sensitive_values(self) -> tuple[str, ...]:
        values = [self.context.login_name, self.context.secret]
        values.extend(
            str(value)
            for value in self.context.metadata.values()
            if isinstance(value, str)
        )
        for author in self.context.authors:
            values.extend(
                str(value) for value in author.values() if isinstance(value, str)
            )
        return tuple(value for value in values if value)

    def _record_checkpoint(self) -> None:
        draft = self.browser.draft_reference()
        if draft is not None:
            self.checkpoint["draft_id"] = draft.id
            self.checkpoint["draft_url"] = draft.url
        self.checkpoint["schema_version"] = 1
        self.checkpoint["action_count"] = int(
            self.checkpoint.get("action_count", 0)
        ) + 1
        self.context.checkpoint.update(deepcopy(self.checkpoint))
        self.checkpoint_callback(deepcopy(self.checkpoint))

    def restore(self, context) -> DraftReference:
        draft_url = context.checkpoint.get("draft_url")
        expected_id = context.checkpoint.get("draft_id")
        if not isinstance(draft_url, str) or not isinstance(expected_id, str):
            raise self._error("DRAFT_NOT_FOUND", "缺少可恢复的投稿草稿")
        if context.session_state is not None:
            self.browser.restore_session(context.session_state)
        self.browser.open(draft_url)
        draft = self.browser.draft_reference()
        if draft is None or draft.id != expected_id:
            raise self._error("DRAFT_NOT_FOUND", "投稿草稿标识与检查点不一致")
        return draft

    def prepare(self, context) -> PreparationResult:
        self.context = context
        self.resolver = SubmissionValueResolver(context)
        self.checkpoint = deepcopy(context.checkpoint)
        self.checkpoint.setdefault("phase", "AUTHENTICATE")
        self.checkpoint.setdefault("action_count", 0)
        if self.checkpoint.get("draft_url"):
            self.restore(context)
        else:
            if context.session_state is not None:
                self.browser.restore_session(context.session_state)
            self.browser.open(context.portal_url)
        return self._run_prepare()

    def _phase(self, observation) -> str:
        current = self.checkpoint.get("phase", "AUTHENTICATE")
        heading = observation.heading.casefold()
        if "review" in heading or "review submission" in heading:
            return "REVIEW"
        if current == "AUTHENTICATE":
            has_password = any(
                item.input_type == "password" for item in observation.controls
            )
            return "AUTHENTICATE" if has_password else "START_OR_RESTORE_DRAFT"
        labels = " ".join(item.label.casefold() for item in observation.controls)
        if any(item.input_type == "file" for item in observation.controls):
            return "UPLOAD_FILES"
        if any(token in labels for token in ("author", "corresponding")):
            return "EDIT_AUTHORS"
        if any(token in labels for token in ("title", "abstract", "keyword")):
            return "EDIT_METADATA"
        return current

    def _available_field_keys(self) -> list[str]:
        keys = ["login_name", "secret", *self.context.metadata.keys()]
        keys.extend(self.context.declarations.keys())
        for author in self.context.authors:
            position = author.get("position")
            keys.extend(
                f"author.{position}.{name}"
                for name in author
                if name not in {"position", "author_id", "alternate_names"}
            )
        return sorted(set(keys))

    def _model_observation(self, observation, phase: str) -> dict:
        allowed = ["wait", "handoff"]
        if phase == "FINAL_SUBMIT":
            allowed = ["final_submit", "handoff"]
        elif phase == "RECEIPT":
            allowed = ["receipt", "wait", "handoff"]
        elif phase == "REVIEW":
            allowed.append("review_ready")
        else:
            allowed.extend(["fill", "select", "check", "click", "upload"])
        return {
            "observation_id": observation.observation_id,
            "url": observation.url,
            "title": observation.title,
            "heading": observation.heading,
            "phase": phase,
            "controls": [item.model_dump() for item in observation.controls],
            "buttons": [item.model_dump() for item in observation.buttons],
            "review_controls": [
                item.model_dump() for item in observation.review_controls
            ],
            "uploaded_files": [
                item.model_dump() for item in observation.uploaded_files
            ],
            "errors": list(observation.errors),
            "signals": observation.signals.model_dump(),
            "allowed_actions": allowed,
            "allowed_file_ids": [
                item.file_id for item in self.context.files if item.file_id
            ],
            "available_field_keys": self._available_field_keys(),
            "draft_id": self.checkpoint.get("draft_id"),
        }

    @staticmethod
    def _check_challenges(observation) -> None:
        signals = observation.signals
        if signals.captcha:
            raise SubmissionHandoffRequested("CAPTCHA")
        if signals.mfa:
            raise SubmissionHandoffRequested("MFA")
        if signals.consent_required or signals.consent_acknowledgement_required:
            raise SubmissionHandoffRequested("TERMS_NOT_AUTHORIZED")

    def _control(self, observation, control_id):
        return next(
            (item for item in observation.controls if item.control_id == control_id),
            None,
        )

    def _value_for(self, action, observation):
        control = self._control(observation, action.control_id)
        try:
            value = self.resolver.value(action.field_key)
        except AdapterExecutionError:
            if control is not None and control.required:
                raise SubmissionHandoffRequested("DATA_INCOMPLETE") from None
            raise
        if value == "" and control is not None and control.required:
            raise SubmissionHandoffRequested("DATA_INCOMPLETE")
        return value

    def _select(self, action: SelectAction, observation) -> None:
        value = self._value_for(action, observation)
        if value == "":
            return
        control = self._control(observation, action.control_id)
        if control is None:
            raise self._error("STALE_OBSERVATION", "下拉控件不存在")
        wanted_value = " ".join(str(value).casefold().split())
        if action.field_key.endswith("country_code"):
            aliases = _COUNTRY_ALIASES.get(str(value).upper(), {wanted_value})
            matches = [
                option
                for option in control.options
                if " ".join(option.casefold().split()) in aliases
            ]
        else:
            exact = [
                option
                for option in control.options
                if " ".join(option.casefold().split()) == wanted_value
            ]
            partial = [
                option
                for option in control.options
                if wanted_value
                and (
                    wanted_value in " ".join(option.casefold().split())
                    or " ".join(option.casefold().split()) in wanted_value
                )
            ]
            matches = exact or partial
        if len(matches) != 1:
            raise SubmissionHandoffRequested("AMBIGUOUS_MAPPING")
        selected = matches[0]
        model_option = " ".join(action.option.casefold().split())
        selected_normalized = " ".join(selected.casefold().split())
        if not (
            model_option == selected_normalized
            or model_option in selected_normalized
            or selected_normalized in model_option
        ):
            raise SubmissionHandoffRequested("AMBIGUOUS_MAPPING")
        self.browser.select_control(
            action.control_id, action.observation_id, selected
        )

    def _remote_file_matches(self, upload, remote) -> bool:
        if remote.remote_id:
            expected = self.checkpoint.get("remote_file_ids", {}).get(upload.file_id)
            if expected and expected == remote.remote_id:
                return True
        if not remote.sha256 or remote.sha256 != upload.sha256:
            return False
        size = getattr(upload, "size_bytes", None)
        if size is None:
            try:
                size = upload.path.stat().st_size
            except OSError:
                return False
        return (
            (remote.size_bytes is None or remote.size_bytes == size)
            and (not remote.purpose or remote.purpose == upload.purpose)
        )

    def _execute(self, action, observation):
        if isinstance(action, HandoffAction):
            raise SubmissionHandoffRequested(action.reason)
        if isinstance(action, WaitAction):
            self.browser.wait(action.max_seconds)
            return None
        if isinstance(action, FillAction):
            value = self._value_for(action, observation)
            if value == "":
                return None
            if isinstance(value, bool):
                value = str(value).lower()
            self.browser.fill_control(
                action.control_id, action.observation_id, value
            )
            return None
        if isinstance(action, SelectAction):
            self._select(action, observation)
            return None
        if isinstance(action, CheckAction):
            value = self._value_for(action, observation)
            if not isinstance(value, bool) or value != action.checked:
                raise self._error(
                    "AI_ACTION_NOT_ALLOWED", "复选框状态不符合冻结资料"
                )
            self.browser.set_checked(
                action.control_id, action.observation_id, value
            )
            return None
        if isinstance(action, UploadAction):
            upload = self.resolver.upload(action.submission_file_id)
            matches = [
                item
                for item in observation.uploaded_files
                if item.filename == upload.filename
            ]
            if matches:
                if len(matches) == 1 and self._remote_file_matches(upload, matches[0]):
                    return None
                raise SubmissionHandoffRequested("FORM_CHANGED")
            self.browser.upload_control(
                action.control_id, action.observation_id, upload.path
            )
            return None
        if isinstance(action, ClickAction):
            label = observation.labels_by_id().get(action.control_id, "").casefold()
            if (
                action.intent == "save_draft"
                and not self.checkpoint.get("draft_id")
                and any(token in label for token in ("start", "new", "create", "新建", "创建"))
            ):
                finder = getattr(self.browser, "find_draft_candidates", None)
                candidates = finder(self.context.metadata.get("title", "")) if callable(finder) else []
                if len(candidates) > 1:
                    raise SubmissionHandoffRequested("FORM_CHANGED")
                if len(candidates) == 1:
                    candidate = candidates[0]
                    self.browser.open(candidate.url)
                    self.checkpoint.update(
                        {"draft_id": candidate.id, "draft_url": candidate.url}
                    )
                    return None
            self.browser.click_control(action.control_id, action.observation_id)
            if action.intent == "sign_in":
                self.checkpoint["phase"] = "START_OR_RESTORE_DRAFT"
            return None
        if isinstance(action, ReviewReadyAction):
            draft = self.browser.draft_reference()
            if draft is None:
                draft_id = self.checkpoint.get("draft_id")
                draft_url = self.checkpoint.get("draft_url")
                if isinstance(draft_id, str) and isinstance(draft_url, str):
                    draft = DraftReference(id=draft_id, url=draft_url)
            if draft is None:
                raise self._error(
                    "DRAFT_NOT_FOUND", "没有明确的投稿草稿标识，不能进入确认"
                )
            summary = SubmissionSummaryBuilder(self.browser).build(
                self.context,
                draft,
                action.control_id,
                action.observation_id,
            )
            self.checkpoint.update(
                {"phase": "REVIEW", "draft_id": draft.id, "draft_url": draft.url}
            )
            self._record_checkpoint()
            return PreparationResult(
                summary=summary,
                checkpoint=deepcopy(self.checkpoint),
                evidence=(
                    EvidenceInput(
                        "before_final_submit", "image/png", self.browser.screenshot()
                    ),
                ),
            )
        raise self._error("AI_ACTION_NOT_ALLOWED", "投稿准备不允许该动作")

    def _action_for(
        self,
        observation,
        phase: str,
        *,
        final_submission_allowed: bool,
        steps: int,
    ):
        raw = self.model.propose(self._model_observation(observation, phase))
        try:
            action = SubmissionAction.model_validate(raw)
        except ValidationError:
            raise self._error(
                "AI_INVALID_RESPONSE", "AI 返回了不符合协议的投稿动作"
            ) from None
        context = SubmissionActionContext(
            phase=phase,
            observation_id=observation.observation_id,
            control_labels=observation.labels_by_id(),
            control_types={item.control_id: item.input_type for item in observation.controls},
            allowed_file_ids=frozenset(
                item.file_id for item in self.context.files if item.file_id
            ),
            final_submission_allowed=final_submission_allowed,
            step_count=steps,
            recent_actions=self.recent_actions,
        )
        self.policy.validate(action, context)
        return action

    def _run_prepare(self) -> PreparationResult:
        started = self.clock()
        steps = 0
        while True:
            if self.clock() - started >= self.timeout_seconds:
                raise self._error("AI_TIMEOUT", "AI 投稿准备超时")
            observation = self.browser.observe_submission(
                sensitive_values=self._sensitive_values()
            )
            self._check_challenges(observation)
            phase = self._phase(observation)
            self.checkpoint["phase"] = phase
            action = self._action_for(
                observation,
                phase,
                final_submission_allowed=False,
                steps=steps,
            )
            result = self._execute(action, observation)
            steps += 1
            fingerprint = ":".join(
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
            self.recent_actions = (*self.recent_actions[-1:], fingerprint)
            if isinstance(result, PreparationResult):
                return result
            self._record_checkpoint()

    def submit(self, context, expected_summary, *, final_submission_allowed: bool):
        if not final_submission_allowed:
            raise self._error("CONFIRMATION_REQUIRED", "最终投稿需要人工确认")
        if not isinstance(expected_summary, dict) or not expected_summary:
            raise AdapterContractError("expected submission summary is missing")
        self.context = context
        self.resolver = SubmissionValueResolver(context)
        self.checkpoint = deepcopy(context.checkpoint)
        self.recent_actions = ()
        draft = self.restore(context)
        observation = self.browser.observe_submission(
            sensitive_values=self._sensitive_values()
        )
        if self._phase(observation) != "REVIEW":
            raise AdapterContractError("restored draft is not on its review page")
        review_action = self._action_for(
            observation,
            "REVIEW",
            final_submission_allowed=False,
            steps=0,
        )
        if not isinstance(review_action, ReviewReadyAction):
            raise AdapterContractError("AI did not identify a review container")
        actual_summary = SubmissionSummaryBuilder(self.browser).build(
            context,
            draft,
            review_action.control_id,
            review_action.observation_id,
        )
        if canonical_payload_hash(actual_summary) != canonical_payload_hash(
            expected_summary
        ):
            raise AdapterContractError(
                "actual review summary differs from the confirmed summary"
            )

        self.checkpoint["phase"] = "FINAL_SUBMIT"
        final_action = self._action_for(
            observation,
            "FINAL_SUBMIT",
            final_submission_allowed=True,
            steps=1,
        )
        if not isinstance(final_action, FinalSubmitAction):
            raise AdapterContractError("AI did not select the final submission control")

        confirmed_again = SubmissionSummaryBuilder(self.browser).build(
            context,
            draft,
            review_action.control_id,
            review_action.observation_id,
        )
        current_draft = self.browser.draft_reference()
        if (
            canonical_payload_hash(confirmed_again)
            != canonical_payload_hash(expected_summary)
            or current_draft is None
            or current_draft.id != draft.id
            or current_draft.url != draft.url
        ):
            raise AdapterContractError(
                "review or draft changed during final action selection"
            )
        self.policy.validate(
            final_action,
            SubmissionActionContext(
                phase="FINAL_SUBMIT",
                observation_id=observation.observation_id,
                control_labels=observation.labels_by_id(),
                control_types={
                    item.control_id: item.input_type for item in observation.controls
                },
                final_submission_allowed=True,
                step_count=1,
                recent_actions=self.recent_actions,
            ),
        )
        callback = context.final_action_callback
        if not callable(callback):
            raise self._error(
                "CONFIRMATION_REQUIRED", "缺少 Worker 最终动作授权回调"
            )
        callback()
        try:
            self.browser.click_control(
                final_action.control_id, final_action.observation_id
            )
        except Exception as exc:
            raise self._error(
                "RECEIPT_UNAVAILABLE", "最终投稿后无法取得明确回执"
            ) from exc
        self.checkpoint["phase"] = "RECEIPT"

        started = self.clock()
        try:
            while True:
                if self.clock() - started >= self.timeout_seconds:
                    raise self._error(
                        "RECEIPT_UNAVAILABLE", "最终投稿回执等待超时"
                    )
                observation = self.browser.observe_submission(
                    sensitive_values=self._sensitive_values()
                )
                action = self._action_for(
                    observation,
                    "RECEIPT",
                    final_submission_allowed=True,
                    steps=2,
                )
                if isinstance(action, WaitAction):
                    self.browser.wait(action.max_seconds)
                    continue
                if isinstance(action, HandoffAction):
                    raise self._error(
                        "RECEIPT_UNAVAILABLE", "最终投稿回执需要人工核查"
                    )
                if not isinstance(action, ReceiptAction):
                    raise self._error(
                        "RECEIPT_UNAVAILABLE", "AI 未识别投稿回执"
                    )
                external_id = self.browser.text_control(
                    action.control_id, action.observation_id
                ).strip()
                status = self.browser.text_control(
                    action.status_control_id, action.observation_id
                ).strip()
                normalized_status = " ".join(status.casefold().split())
                if (
                    not external_id
                    or len(external_id) > 255
                    or normalized_status
                    not in {
                        "submitted",
                        "submission successful",
                        "accepted for review",
                        "已提交",
                        "投稿成功",
                    }
                ):
                    raise self._error(
                        "RECEIPT_UNAVAILABLE", "投稿回执缺少明确编号或成功状态"
                    )
                return SubmissionReceipt(
                    external_manuscript_id=external_id,
                    external_status=status,
                    evidence=(
                        EvidenceInput(
                            "submission_receipt",
                            "image/png",
                            self.browser.screenshot(),
                        ),
                    ),
                )
        except AdapterExecutionError:
            raise
        except Exception as exc:
            raise self._error(
                "RECEIPT_UNAVAILABLE", "最终投稿后无法取得明确回执"
            ) from exc
