import time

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
from app.automation.registration_contracts import (
    RegistrationAutomationError,
    RegistrationReceipt,
    registration_handoff,
)
from app.automation.registration_policy import ActionContext, RegistrationActionPolicy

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
    ):
        self.model = model
        self.policy = policy or RegistrationActionPolicy(max_steps=max_steps)
        self.timeout_seconds = timeout_seconds
        self.email_verifier = email_verifier
        self.email_timeout_seconds = email_timeout_seconds
        self.clock = clock or time.monotonic

    def execute(self, data, browser, checkpoint):
        checkpoint({"current_step": "OPENING_PORTAL"})
        browser.open(data.portal_url)
        return self._run(data, browser, checkpoint)

    def resume(self, data, browser, checkpoint):
        return self._run(data, browser, checkpoint)

    def _run(self, data, browser, checkpoint):
        if data.checkpoint.get("current_step") in {
            "SUBMITTING_REGISTRATION",
            "SUBMITTED_PENDING_RESULT",
        } or data.checkpoint.get("last_external_action") in {
            "SUBMITTING",
            "SUBMISSION_UNKNOWN",
        }:
            return registration_handoff(
                "HANDOFF_SUBMISSION_UNKNOWN",
                data.portal_url,
                last_external_action="SUBMISSION_UNKNOWN",
            )
        started = self.clock()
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
        submitted = False
        email_verified = False
        post_submit_clicks = 0
        while True:
            if self.clock() - started >= self.timeout_seconds:
                return registration_handoff("HANDOFF_AI_TIMEOUT", data.portal_url)
            prefer_email = (
                submitted and data.mailbox is not None and not email_verified
            )
            intervention = (
                browser.intervention_for(prefer_email=True)
                if prefer_email and hasattr(browser, "intervention_for")
                else browser.intervene_on
            )
            if intervention:
                return self._intervene(
                    data, browser, intervention, submitted=submitted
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
                if not submitted:
                    return registration_handoff(
                        "HANDOFF_AI_ACTION_REJECTED", data.portal_url
                    )
                receipt = self._finish(data, browser, action.success_marker)
                if receipt.status == "REGISTERED" or not observation.get(
                    "signals", {}
                ).get("email_verification"):
                    return receipt

            if (
                submitted
                and not email_verified
                and observation.get("signals", {}).get("email_verification")
            ):
                if self.email_verifier is None or data.mailbox is None:
                    return registration_handoff(
                        "HANDOFF_EMAIL_NOT_AUTHORIZED",
                        data.portal_url,
                        last_external_action="SUBMITTING",
                    )
                outcome = self.email_verifier.verify(
                    data=data,
                    browser=browser,
                    checkpoint=checkpoint,
                    timeout_seconds=self.email_timeout_seconds,
                )
                if outcome == "VERIFIED":
                    email_verified = True
                    started = self.clock()
                    continue
                return registration_handoff(
                    f"HANDOFF_{outcome}",
                    data.portal_url,
                    last_external_action="SUBMITTING",
                )

            if isinstance(action, HandoffAction):
                return self._handoff(data, action.reason, submitted=submitted)
            if submitted:
                if (
                    isinstance(action, ClickAction)
                    and action.intent in {"verify", "continue"}
                    and post_submit_clicks < 2
                ):
                    post_submit_clicks += 1
                    self._click(browser, action.labels, action.frame_path)
                    continue
                return registration_handoff(
                    "HANDOFF_SUBMISSION_UNKNOWN",
                    data.portal_url,
                    last_external_action="SUBMISSION_UNKNOWN",
                )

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
                self._fill(browser, action.labels, value, action.frame_path)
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
                    checkpoint(
                        {
                            "current_step": "SUBMITTING_REGISTRATION",
                            "last_external_action": "SUBMITTING",
                        }
                    )
                    browser.stage = "SUBMITTING_REGISTRATION"
                    self._click(browser, action.labels, action.frame_path)
                    browser.stage = "SUBMITTED_PENDING_RESULT"
                    submitted = True
                else:
                    self._click(browser, action.labels, action.frame_path)

    def _finish(self, data, browser, success_marker):
        evidence = (
            browser.registration_evidence(success_marker)
            if hasattr(browser, "registration_evidence")
            else browser.registration_account_id(success_marker)
        )
        if not evidence:
            return registration_handoff(
                "HANDOFF_SUBMISSION_UNKNOWN",
                data.portal_url,
                last_external_action="SUBMISSION_UNKNOWN",
            )
        return RegistrationReceipt(
            "REGISTERED",
            {
                "current_step": "COMPLETED",
                "external_evidence_ref": evidence,
                "last_external_action": "SUBMITTING",
            },
        )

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

    def _intervene(self, data, browser, kind, *, submitted=False):
        checkpoint = {"manual_url": data.portal_url}
        if submitted:
            checkpoint["last_external_action"] = "SUBMITTING"
        return RegistrationReceipt(
            "NEEDS_MANUAL_REVIEW",
            browser.intervene(kind, checkpoint),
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

    def _is_registration_click(self, labels, intent=None):
        if intent in {"register", "create_account", "sign_up"}:
            return True
        return any(
            " ".join(label.split()).casefold() in self.policy.registration_labels
            for label in labels
        )

    def _fingerprint(self, action):
        return f"{action.kind}:{':'.join(getattr(action, 'labels', ()))}"
