from datetime import datetime, timezone

from app.automation.registration_completion import (
    CompletionState,
    RegistrationCompletionService,
    run_completion,
)
from app.automation.registration_contracts import (
    RegistrationAutomationError,
    RegistrationFieldMapping,
    RegistrationReceipt,
    registration_handoff,
)


class LabelFormRegistrationAdapter:
    def __init__(
        self,
        *,
        mapping: RegistrationFieldMapping | None = None,
        completion: RegistrationCompletionService | None = None,
    ):
        self.mapping = mapping or RegistrationFieldMapping()
        self.completion = completion or RegistrationCompletionService()

    def execute(self, data, browser, checkpoint):
        state = self.completion.restore(data=data, browser=browser)
        if state.submitted:
            return run_completion(
                service=self.completion,
                data=data,
                browser=browser,
                checkpoint=checkpoint,
                state=state,
            )
        checkpoint({"current_step": "OPENING_PORTAL"})
        browser.open(data.portal_url)
        browser.stage = "OPENED"
        return self._continue(data, browser, checkpoint)

    def resume(self, data, browser, checkpoint):
        return self._continue(data, browser, checkpoint)

    def _continue(self, data, browser, checkpoint):
        state = self.completion.restore(data=data, browser=browser)
        if state.submitted or browser.stage == "SUBMITTED_PENDING_RESULT":
            return run_completion(
                service=self.completion,
                data=data,
                browser=browser,
                checkpoint=checkpoint,
                state=state,
            )
        challenge = self.completion.challenge_waiter.detect(browser)
        if challenge:
            wait = self.completion.challenge_waiter.wait(
                browser=browser, checkpoint=checkpoint, kind=challenge
            )
            if wait.outcome != "CLEARED":
                return self._intervene(data, browser, challenge)
        if browser.stage == "SUBMITTING_REGISTRATION":
            return self._unknown(data)

        try:
            checkpoint({"current_step": "FILLING_IDENTITY"})
            browser.fill(
                self.mapping.given_name_labels, data.profile["given_name"]
            )
            browser.fill(
                self.mapping.family_name_labels, data.profile["family_name"]
            )
            checkpoint({"current_step": "FILLING_ACCOUNT"})
            browser.fill(self.mapping.email_labels, data.login_name)
            browser.fill(self.mapping.password_labels, data.secret)
            browser.fill(self.mapping.confirm_password_labels, data.secret)
            browser.stage = "FORM_FILLED"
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
            browser.click(self.mapping.register_labels)
            browser.stage = "SUBMITTED_PENDING_RESULT"
        except RegistrationAutomationError as exc:
            if exc.retryable:
                raise
            if browser.stage in {
                "SUBMITTING_REGISTRATION",
                "SUBMITTED_PENDING_RESULT",
            }:
                return self._unknown(data)
            recovery = (
                int(data.checkpoint.get("pre_submit_recovery_count", 0) or 0)
                + 1
            )
            if recovery > 2:
                return self._intervene(data, browser, "FORM_CHANGED")
            checkpoint(
                {
                    "current_step": "PRE_SUBMIT_RECOVERY",
                    "pre_submit_recovery_count": recovery,
                }
            )
            data.checkpoint["pre_submit_recovery_count"] = recovery
            wait = getattr(browser, "wait", None)
            if callable(wait):
                wait(1)
            return self._continue(data, browser, checkpoint)

        state = CompletionState(
            submitted=True,
            email_verified=False,
            post_submit_continue_count=0,
        )
        return run_completion(
            service=self.completion,
            data=data,
            browser=browser,
            checkpoint=checkpoint,
            state=state,
        )

    def _intervene(self, data, browser, kind, *, last_external_action=None):
        checkpoint = {"manual_url": data.portal_url}
        if last_external_action is not None:
            checkpoint["last_external_action"] = last_external_action
        return RegistrationReceipt(
            "NEEDS_MANUAL_REVIEW",
            browser.intervene(kind, checkpoint),
        )

    def _unknown(self, data):
        return registration_handoff(
            "HANDOFF_SUBMISSION_UNKNOWN",
            data.portal_url,
            last_external_action="SUBMISSION_UNKNOWN",
        )
