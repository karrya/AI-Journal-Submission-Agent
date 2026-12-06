import time
from datetime import datetime, timezone

from pydantic import ValidationError

from app.automation.registration_actions import (
    CheckAction,
    ClickAction,
    FillAction,
    FinishAction,
    HandoffAction,
    OpenAction,
    SelectAction,
    WaitAction,
    RegistrationAction,
)
from app.automation.registration_completion import (
    CompletionState,
    RegistrationCompletionService,
)
from app.automation.manual_browser import login_first_then_prepare
from app.automation.registration_contracts import (
    RegistrationAutomationError,
    RegistrationReceipt,
    registration_handoff,
)
from app.automation.registration_policy import (
    ActionContext,
    RegistrationActionPolicy,
    is_dangerous_label,
)

_POST_SUBMIT_CLICK_LABELS = frozenset(
    {
        "verify",
        "confirm",
        "continue",
        "verify email",
        "confirm email",
        "验证",
        "确认",
        "继续",
    }
)

_HANDOFF_STEPS = {
    "DATA_INCOMPLETE": "HANDOFF_DATA_INCOMPLETE",
    "FORM_CHANGED": "HANDOFF_FORM_CHANGED",
    "CAPTCHA": "HANDOFF_CAPTCHA",
    "MFA": "HANDOFF_MFA",
    "SUBMISSION_UNKNOWN": "HANDOFF_SUBMISSION_UNKNOWN",
    "TERMS_NOT_AUTHORIZED": "HANDOFF_TERMS_NOT_AUTHORIZED",
    "EMAIL_AMBIGUOUS": "HANDOFF_EMAIL_AMBIGUOUS",
    "TRUST_EXPANSION_REQUIRED": "HANDOFF_TRUST_EXPANSION_REQUIRED",
    "ROBOTS": "HANDOFF_ROBOTS",
}


class AIRegistrationAdapter:
    def __init__(
        self,
        *,
        model,
        policy=None,
        max_steps: int = 12,
        timeout_seconds: int = 120,
        email_verifier=None,
        email_timeout_seconds: int = 180,
        clock=None,
        completion: RegistrationCompletionService | None = None,
    ):
        self.model = model
        self.policy = policy or RegistrationActionPolicy(max_steps=max_steps)
        self.timeout_seconds = timeout_seconds
        self.email_verifier = email_verifier
        self.email_timeout_seconds = email_timeout_seconds
        self.clock = clock or time.monotonic
        self.completion = completion or RegistrationCompletionService(
            email_verifier=email_verifier,
            email_timeout_seconds=email_timeout_seconds,
        )

    def execute(self, data, browser, checkpoint):
        state = self.completion.restore(data=data, browser=browser)
        if state.submitted:
            return self._run_post_submit(data, browser, checkpoint, state)
        checkpoint({"current_step": "OPENING_PORTAL"})
        browser.open(data.portal_url)
        login = None
        if callable(getattr(browser, "observe_structured", None)) and callable(
            getattr(browser, "body_text", None)
        ):
            login = login_first_then_prepare(browser, data)
            if login.outcome == "CHALLENGE":
                wait = self.completion.challenge_waiter.wait(
                    browser=browser,
                    checkpoint=checkpoint,
                    kind="CAPTCHA",
                )
                if wait.outcome == "CLEARED":
                    login = login_first_then_prepare(browser, data)
                else:
                    return registration_handoff(
                        "HANDOFF_CAPTCHA", data.portal_url
                    )
        if login is not None and login.outcome == "LOGGED_IN" and login.evidence:
            return RegistrationReceipt(
                "REGISTERED",
                {
                    "current_step": "ALREADY_REGISTERED",
                    "external_evidence_ref": login.evidence,
                },
            )
        if login is not None and login.outcome == "LOGIN_FAILED":
            return registration_handoff("HANDOFF_LOGIN_FAILED", data.portal_url)
        if login is not None and login.outcome == "LOGIN_UNKNOWN":
            return registration_handoff("HANDOFF_LOGIN", data.portal_url)
        if login is not None and login.outcome == "CHALLENGE":
            return registration_handoff("HANDOFF_CAPTCHA", data.portal_url)
        return self._run(data, browser, checkpoint)

    def resume(self, data, browser, checkpoint):
        state = self.completion.restore(data=data, browser=browser)
        if state.submitted:
            return self._run_post_submit(data, browser, checkpoint, state)
        return self._run(data, browser, checkpoint)

    def _run_post_submit(self, data, browser, checkpoint, state):
        started = self.clock()
        self._post_submit_started = started
        while True:
            if self.clock() - started >= self.timeout_seconds:
                return registration_handoff("HANDOFF_AI_TIMEOUT", data.portal_url)
            result = self.completion.step(
                data=data,
                browser=browser,
                checkpoint=checkpoint,
                state=state,
            )
            if result.waited:
                started = self.clock()
            state = result.state
            if result.receipt is not None:
                return result.receipt
            observation = browser.observe(
                sensitive_values=(data.login_name, data.secret)
            )
            try:
                raw_action = self.model.propose(observation)
                action = RegistrationAction.model_validate(raw_action)
            except RegistrationAutomationError as exc:
                if exc.retryable:
                    raise
                return registration_handoff(
                    "HANDOFF_AI_ACTION_REJECTED", data.portal_url
                )
            except ValidationError:
                return registration_handoff(
                    "HANDOFF_AI_ACTION_REJECTED", data.portal_url
                )
            if isinstance(action, FinishAction):
                final = self.completion.step(
                    data=data,
                    browser=browser,
                    checkpoint=checkpoint,
                    state=state,
                    success_marker=action.success_marker,
                )
                if final.receipt is not None:
                    return final.receipt
                return registration_handoff(
                    "HANDOFF_SUBMISSION_UNKNOWN",
                    data.portal_url,
                    last_external_action="SUBMISSION_UNKNOWN",
                )
            if (
                isinstance(action, ClickAction)
                and self._is_allowed_post_submit_click(action, observation)
                and state.post_submit_continue_count < 2
            ):
                next_count = state.post_submit_continue_count + 1
                checkpoint(
                    {
                        "current_step": "POST_SUBMIT_CONTINUE",
                        "post_submit_continue_count": next_count,
                        "phase": "SUBMITTED",
                    }
                )
                state = CompletionState(
                    submitted=True,
                    email_verified=state.email_verified,
                    post_submit_continue_count=next_count,
                )
                self._click(browser, action.labels, action.frame_path)
                continue
            return registration_handoff(
                "HANDOFF_SUBMISSION_UNKNOWN",
                data.portal_url,
                last_external_action="SUBMISSION_UNKNOWN",
            )

    def _run(self, data, browser, checkpoint):
        state = self.completion.restore(data=data, browser=browser)
        if state.submitted:
            return self._run_post_submit(data, browser, checkpoint, state)
        started = self.clock()
        self._post_submit_started = started
        values = {
            "given_name": data.profile.get("given_name", ""),
            "middle_name": data.profile.get("middle_name", ""),
            "family_name": data.profile.get("family_name", ""),
            "display_name": data.profile.get("display_name", ""),
            "orcid": data.profile.get("orcid", ""),
            "login_name": data.login_name,
            "secret": data.secret,
            "confirm_secret": data.secret,
            "phone_country_code": data.profile.get("phone_country_code", ""),
            "phone_number": data.profile.get("phone_number", ""),
            "institution_name": data.profile.get("institution_name", ""),
            "department": data.profile.get("department", ""),
            "position_title": data.profile.get("position_title", ""),
            "city": data.profile.get("city", ""),
            "postal_code": data.profile.get("postal_code", ""),
            "country_code": data.profile.get("country_code", ""),
            "title": data.profile.get("title", ""),
            "preferred_name": data.profile.get("preferred_name", ""),
        }
        sensitive_values = tuple(
            value
            for value in (
                data.login_name,
                data.secret,
                data.profile.get("given_name", ""),
                data.profile.get("middle_name", ""),
                data.profile.get("family_name", ""),
                data.profile.get("display_name", ""),
                data.profile.get("orcid", ""),
                data.profile.get("phone_number", ""),
                data.profile.get("institution_name", ""),
            )
            if value
        )
        filled = set()
        recent = ()
        step_count = 0
        while True:
            if self.clock() - started >= self.timeout_seconds:
                return registration_handoff("HANDOFF_AI_TIMEOUT", data.portal_url)
            waiter_kind = self.completion.challenge_waiter.detect(browser)
            if waiter_kind:
                wait = self.completion.challenge_waiter.wait(
                    browser=browser, checkpoint=checkpoint, kind=waiter_kind
                )
                started = self.clock()
                if wait.outcome != "CLEARED":
                    return registration_handoff(
                        f"HANDOFF_{waiter_kind}", data.portal_url
                    )
            try:
                observation = browser.observe(sensitive_values=sensitive_values)
                raw_action = self.model.propose(observation)
                action = RegistrationAction.model_validate(raw_action)
                self.policy.validate(
                    action,
                    ActionContext(
                        allowed_hosts=data.allowed_hosts,
                        trust_domains=data.trust_domains,
                        filled_keys=frozenset(filled),
                        step_count=step_count,
                        recent_actions=recent,
                    ),
                )
            except RegistrationAutomationError as exc:
                if exc.retryable:
                    raise
                return registration_handoff(
                    "HANDOFF_AI_ACTION_REJECTED", data.portal_url
                )
            except ValidationError:
                return registration_handoff(
                    "HANDOFF_AI_ACTION_REJECTED", data.portal_url
                )
            step_count += 1
            recent = (*recent[-1:], self._fingerprint(action))

            if isinstance(action, FinishAction):
                return registration_handoff(
                    "HANDOFF_AI_ACTION_REJECTED", data.portal_url
                )
            if isinstance(action, HandoffAction):
                return self._handoff(data, action.reason, submitted=False)

            try:
                if isinstance(action, OpenAction):
                    browser.open(action.url)
                elif isinstance(action, FillAction):
                    value = values.get(action.field_key, "")
                    if not value:
                        if action.field_key in {
                            "given_name",
                            "family_name",
                            "login_name",
                            "secret",
                            "confirm_secret",
                        }:
                            return registration_handoff(
                                "HANDOFF_DATA_INCOMPLETE", data.portal_url
                            )
                        continue
                    self._fill(
                        browser, action.labels, value, action.frame_path
                    )
                    filled.add(action.field_key)
                elif isinstance(action, SelectAction):
                    if not values.get(action.field_key, ""):
                        return registration_handoff(
                            "HANDOFF_DATA_INCOMPLETE", data.portal_url
                        )
                    self._select(
                        browser, action.labels, action.option, action.frame_path
                    )
                    filled.add(action.field_key)
                elif isinstance(action, CheckAction):
                    self._check(browser, action.labels, action.frame_path)
                elif isinstance(action, WaitAction):
                    browser.wait(action.max_seconds)
                elif isinstance(action, ClickAction):
                    external = self._is_registration_click(
                        action.labels, action.intent
                    ) or bool(filled & {"login_name", "secret"})
                    if external:
                        submitted_at = (
                            data.checkpoint.get("submitted_at")
                            or datetime.now(timezone.utc).isoformat()
                        )
                        submission_checkpoint = {
                            "current_step": "SUBMITTING_REGISTRATION",
                            "last_external_action": "SUBMITTING",
                            "phase": "SUBMITTED",
                            "submitted_at": submitted_at,
                            "email_verified": False,
                        }
                        checkpoint(submission_checkpoint)
                        data.checkpoint.update(submission_checkpoint)
                        browser.stage = "SUBMITTING_REGISTRATION"
                        self._click(
                            browser, action.labels, action.frame_path
                        )
                        browser.stage = "SUBMITTED_PENDING_RESULT"
                        return self._run_post_submit(
                            data,
                            browser,
                            checkpoint,
                            CompletionState(
                                submitted=True,
                                email_verified=False,
                                post_submit_continue_count=0,
                            ),
                        )
                    self._click(browser, action.labels, action.frame_path)
            except RegistrationAutomationError as exc:
                if exc.retryable:
                    raise
                if getattr(browser, "stage", "") in {
                    "SUBMITTING_REGISTRATION",
                    "SUBMITTED_PENDING_RESULT",
                }:
                    return registration_handoff(
                        "HANDOFF_SUBMISSION_UNKNOWN",
                        data.portal_url,
                        last_external_action="SUBMISSION_UNKNOWN",
                    )
                recovery = (
                    int(
                        data.checkpoint.get(
                            "pre_submit_recovery_count", 0
                        )
                        or 0
                    )
                    + 1
                )
                if recovery > 2:
                    return registration_handoff(
                        "HANDOFF_FORM_CHANGED", data.portal_url
                    )
                checkpoint(
                    {
                        "current_step": "PRE_SUBMIT_RECOVERY",
                        "pre_submit_recovery_count": recovery,
                    }
                )
                data.checkpoint["pre_submit_recovery_count"] = recovery
                recent = ()
                browser.wait(1)
                continue

    def _handoff(self, data, reason, *, submitted=False):
        if submitted or reason == "SUBMISSION_UNKNOWN":
            return registration_handoff(
                "HANDOFF_SUBMISSION_UNKNOWN",
                data.portal_url,
                last_external_action="SUBMISSION_UNKNOWN",
            )
        return RegistrationReceipt(
            "NEEDS_MANUAL_REVIEW",
            {
                "current_step": _HANDOFF_STEPS[reason],
                "manual_url": data.portal_url,
            },
        )

    @staticmethod
    def _fill(browser, labels, value, frame_path):
        if frame_path:
            browser.fill(labels, value, frame_path=frame_path)
        else:
            browser.fill(labels, value)

    @staticmethod
    def _select(browser, labels, option, frame_path):
        if frame_path:
            browser.select(labels, option, frame_path=frame_path)
        else:
            browser.select(labels, option)

    @staticmethod
    def _check(browser, labels, frame_path):
        if frame_path:
            browser.check(labels, frame_path=frame_path)
        else:
            browser.check(labels)

    @staticmethod
    def _click(browser, labels, frame_path):
        if frame_path:
            browser.click(labels, frame_path=frame_path)
        else:
            browser.click(labels)

    @staticmethod
    def _is_allowed_post_submit_click(action, observation):
        if action.intent not in {"verify", "continue"}:
            return False
        labels = [
            " ".join(str(label).split()).casefold() for label in action.labels
        ]
        if not labels or any(
            label not in _POST_SUBMIT_CLICK_LABELS for label in labels
        ):
            return False
        if any(is_dangerous_label(label) for label in action.labels):
            return False
        buttons = [
            " ".join(str(button).split()).casefold()
            for button in observation.get("buttons") or ()
        ]
        if buttons:
            matching = [
                button
                for button in buttons
                if button in _POST_SUBMIT_CLICK_LABELS
            ]
            if len(matching) != 1 or matching[0] not in labels:
                return False
        return True

    def _is_registration_click(self, labels, intent=None):
        if intent in {"register", "create_account", "sign_up"}:
            return True
        return any(
            " ".join(label.split()).casefold() in self.policy.registration_labels
            for label in labels
        )

    def _fingerprint(self, action):
        return f"{action.kind}:{':'.join(getattr(action, 'labels', ()))}"
