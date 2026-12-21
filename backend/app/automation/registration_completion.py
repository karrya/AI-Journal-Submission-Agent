"""Shared, replay-safe post-submission coordination for registration adapters."""

from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Any, Callable

from app.automation.registration_challenge import RegistrationChallengeWaiter
from app.automation.registration_checkpoint import (
    checkpoint_submitted_at,
    load_automation_checkpoint,
    merge_automation_checkpoint,
)
from app.automation.registration_contracts import (
    RegistrationData,
    RegistrationReceipt,
    registration_handoff,
)

_CONTINUE_LABELS = frozenset(
    {
        "verify",
        "confirm",
        "continue",
        "continue >",
        "continue >>",
        "proceed",
        "验证",
        "确认",
        "继续",
    }
)


@dataclass(frozen=True)
class CompletionState:
    submitted: bool = False
    email_verified: bool = False
    post_submit_continue_count: int = 0


@dataclass(frozen=True)
class CompletionResult:
    state: CompletionState
    receipt: RegistrationReceipt | None = None
    waited: bool = False


def _state_from_checkpoint(checkpoint: dict[str, Any]) -> CompletionState:
    stored = load_automation_checkpoint(checkpoint)
    submitted = stored.phase in {"SUBMITTED", "EMAIL_VERIFIED", "COMPLETED"} or (
        checkpoint.get("last_external_action") == "SUBMITTING"
    )
    return CompletionState(
        submitted=submitted,
        email_verified=stored.email_verified,
        post_submit_continue_count=stored.post_submit_continue_count,
    )


def _observe(browser, data: RegistrationData):
    structured = getattr(browser, "observe_structured", None)
    if callable(structured):
        return structured(sensitive_values=(data.login_name, data.secret))
    raw = browser.observe(sensitive_values=(data.login_name, data.secret))
    raw_signals = {
        "email_verification": False,
        "captcha": False,
        "mfa": False,
        "consent_required": False,
        "consent_acknowledgement_required": False,
        **(raw.get("signals") or {}),
    }
    signals = SimpleNamespace(**raw_signals)
    return SimpleNamespace(
        signals=signals,
        controls=tuple(
            SimpleNamespace(
                label=item.get("label", ""),
                input_type=item.get("input_type"),
                maxlength=None,
                autocomplete=None,
                frame_path=item.get("frame_path", ""),
            )
            for item in raw.get("controls", ())
        ),
        buttons=tuple(
            SimpleNamespace(label=label, enabled=True, frame_path="")
            for label in raw.get("buttons", ())
        ),
    )


class RegistrationCompletionService:
    def __init__(
        self,
        *,
        email_verifier=None,
        email_timeout_seconds: int = 180,
        challenge_waiter: RegistrationChallengeWaiter | None = None,
    ):
        self.email_verifier = email_verifier
        self.email_timeout_seconds = email_timeout_seconds
        self.challenge_waiter = challenge_waiter or RegistrationChallengeWaiter()

    def restore(self, *, data: RegistrationData, browser) -> CompletionState:
        state = _state_from_checkpoint(data.checkpoint)
        if state.submitted and getattr(browser, "stage", "") in {"", "OPENED"}:
            browser.stage = "SUBMITTED_PENDING_RESULT"
        return state

    def step(
        self,
        *,
        data: RegistrationData,
        browser,
        checkpoint: Callable[[dict[str, Any]], None],
        state: CompletionState,
        success_marker: str | None = None,
    ) -> CompletionResult:
        kind = self.challenge_waiter.detect(browser, prefer_email=True)
        if kind is not None:
            wait = self.challenge_waiter.wait(
                browser=browser, checkpoint=checkpoint, kind=kind
            )
            if wait.outcome == "CLEARED":
                return CompletionResult(state, waited=True)
            return CompletionResult(
                state,
                registration_handoff(
                    f"HANDOFF_{kind}",
                    data.portal_url,
                    last_external_action="SUBMITTING",
                ),
                waited=True,
            )

        observation = _observe(browser, data)
        if not state.email_verified and observation.signals.email_verification:
            if self.email_verifier is None or data.mailbox is None:
                return CompletionResult(
                    state,
                    registration_handoff(
                        "HANDOFF_EMAIL_NOT_AUTHORIZED",
                        data.portal_url,
                        last_external_action="SUBMITTING",
                    ),
                )
            submitted_at = checkpoint_submitted_at(data.checkpoint)
            enriched = replace(
                data,
                checkpoint=merge_automation_checkpoint(
                    data.checkpoint,
                    {
                        "phase": "SUBMITTED",
                        "submitted_at": submitted_at,
                        "email_verified": state.email_verified,
                    },
                ),
            )
            outcome = self.email_verifier.verify(
                data=enriched,
                browser=browser,
                checkpoint=checkpoint,
                timeout_seconds=self.email_timeout_seconds,
            )
            if outcome != "VERIFIED":
                return CompletionResult(
                    state,
                    registration_handoff(
                        f"HANDOFF_{outcome}",
                        data.portal_url,
                        last_external_action="SUBMITTING",
                    ),
                    waited=True,
                )
            state = replace(state, email_verified=True)
            checkpoint(
                {
                    "phase": "EMAIL_VERIFIED",
                    "email_verified": True,
                    "submitted_at": data.checkpoint.get("submitted_at"),
                }
            )
            return CompletionResult(state, waited=True)

        evidence_method = getattr(browser, "registration_evidence", None)
        if callable(evidence_method):
            evidence = evidence_method(success_marker)
        else:
            evidence = browser.registration_account_id(success_marker)
        if evidence:
            checkpoint(
                {
                    "current_step": "COMPLETED",
                    "external_evidence_ref": evidence,
                    "phase": "COMPLETED",
                    "email_verified": state.email_verified,
                }
            )
            return CompletionResult(
                state,
                RegistrationReceipt(
                    "REGISTERED",
                    {
                        "current_step": "COMPLETED",
                        "external_evidence_ref": evidence,
                        "last_external_action": "SUBMITTING",
                    },
                ),
            )

        buttons = [
            button
            for button in observation.buttons
            if button.enabled
            and " ".join(button.label.split()).casefold()
            in _CONTINUE_LABELS
        ]
        if (
            len(buttons) == 1
            and state.post_submit_continue_count < 2
            and not getattr(
                observation.signals,
                "consent_acknowledgement_required",
                False,
            )
        ):
            next_count = state.post_submit_continue_count + 1
            checkpoint(
                {
                    "current_step": "POST_SUBMIT_CONTINUE",
                    "post_submit_continue_count": next_count,
                    "phase": "SUBMITTED",
                }
            )
            browser.click(
                [buttons[0].label], frame_path=buttons[0].frame_path
            )
            return CompletionResult(
                replace(state, post_submit_continue_count=next_count)
            )
        return CompletionResult(state)


def run_completion(
    *,
    service: RegistrationCompletionService,
    data: RegistrationData,
    browser,
    checkpoint: Callable[[dict[str, Any]], None],
    state: CompletionState,
    success_marker: str | None = None,
    max_steps: int = 6,
) -> RegistrationReceipt:
    for _ in range(max_steps):
        result = service.step(
            data=data,
            browser=browser,
            checkpoint=checkpoint,
            state=state,
            success_marker=success_marker,
        )
        state = result.state
        if result.receipt is not None:
            return result.receipt
        wait = getattr(browser, "wait", None)
        if callable(wait):
            wait(1)
    return registration_handoff(
        "HANDOFF_SUBMISSION_UNKNOWN",
        data.portal_url,
        last_external_action="SUBMISSION_UNKNOWN",
    )
