from dataclasses import replace
from types import SimpleNamespace

from app.automation.registration_challenge import RegistrationChallengeWaiter
from app.automation.registration_completion import (
    CompletionState,
    RegistrationCompletionService,
    run_completion,
)
from app.automation.registration_contracts import RegistrationData, RegistrationReceipt


class FakeObservation:
    def __init__(self, *, email=False, buttons=()):
        self.signals = SimpleNamespace(
            email_verification=email, captcha=False, mfa=False, consent_required=False
        )
        self.buttons = tuple(
            SimpleNamespace(label=label, enabled=True, frame_path="")
            for label in buttons
        )
        self.controls = ()


class FakeBrowser:
    def __init__(self, *, account_id=None, email=False, buttons=(), challenge=None):
        self.stage = ""
        self.account_id = account_id
        self.email = email
        self.buttons = buttons
        self.challenge = challenge
        self.clicks = []
        self.front_calls = 0
        self.waits = 0

    def bring_to_front(self):
        self.front_calls += 1

    def is_closed(self):
        return False

    def challenge_kind(self, *, prefer_email=True):
        kind = self.challenge
        self.challenge = None
        return kind

    def observe_structured(self, *, sensitive_values=()):
        return FakeObservation(email=self.email, buttons=self.buttons)

    def registration_account_id(self, success_marker=None):
        return self.account_id

    def registration_evidence(self, success_marker=None):
        return self.account_id

    def click(self, labels, frame_path=""):
        self.clicks.append(labels[0])

    def wait(self, seconds):
        self.waits += 1


def data(**checkpoint):
    return RegistrationData(
        task_id="task-1",
        login_name="synthetic-login",
        secret="classified-secret",
        profile={"given_name": "Ada", "family_name": "Lovelace"},
        portal_url="https://register.example/start",
        allowed_hosts=("register.example",),
        adapter_code="TEST",
        adapter_version="1.0.0",
        checkpoint=checkpoint,
    )


class Verifier:
    def __init__(self, outcome="VERIFIED"):
        self.outcome = outcome
        self.calls = 0

    def verify(self, **kwargs):
        self.calls += 1
        return self.outcome


def test_restore_sets_submitted_stage_from_checkpoint():
    browser = FakeBrowser()
    state = RegistrationCompletionService().restore(
        data=data(
            phase="SUBMITTED",
            submitted_at="2026-12-06T03:00:00+00:00",
        ),
        browser=browser,
    )

    assert state.submitted is True
    assert browser.stage == "SUBMITTED_PENDING_RESULT"


def test_step_waits_for_challenge_and_then_returns_evidence():
    clicks = []
    browser = FakeBrowser(account_id="account-1", challenge="CAPTCHA")
    service = RegistrationCompletionService(
        challenge_waiter=RegistrationChallengeWaiter(
            poll_seconds=0,
            timeout_seconds=1,
            clock=lambda: 0,
            sleeper=lambda seconds: None,
        )
    )
    state = CompletionState(submitted=True)

    with_challenge = service.step(
        data=data(phase="SUBMITTED"),
        browser=browser,
        checkpoint=clicks.append,
        state=state,
    )
    after_clear = service.step(
        data=data(phase="SUBMITTED"),
        browser=browser,
        checkpoint=clicks.append,
        state=with_challenge.state,
    )

    assert browser.front_calls == 1
    assert clicks[0]["current_step"] == "WAITING_CAPTCHA"
    assert after_clear.receipt.status == "REGISTERED"
    assert after_clear.receipt.checkpoint["external_evidence_ref"] == "account-1"
    assert after_clear.state.submitted is True


def test_step_verifies_email_before_accepting_evidence():
    verifier = Verifier("VERIFIED")
    browser = FakeBrowser(account_id="account-1", email=True)
    service = RegistrationCompletionService(email_verifier=verifier)
    state = CompletionState(submitted=True)
    checkpoints = []

    result = service.step(
        data=replace(
            data(phase="SUBMITTED", submitted_at="2026-12-06T03:00:00+00:00"),
            mailbox=SimpleNamespace(credential_ref="mailbox:1"),
        ),
        browser=browser,
        checkpoint=checkpoints.append,
        state=state,
    )

    assert verifier.calls == 1
    assert result.state.email_verified is True
    assert result.receipt is None
    assert checkpoints[-1]["phase"] == "EMAIL_VERIFIED"


def test_step_never_clicks_more_than_two_post_submit_controls():
    browser = FakeBrowser(account_id=None, buttons=("Verify",))
    service = RegistrationCompletionService()
    checkpoints = []
    state = CompletionState(submitted=True)
    for _ in range(4):
        result = service.step(
            data=data(phase="SUBMITTED"),
            browser=browser,
            checkpoint=checkpoints.append,
            state=state,
        )
        state = result.state

    assert browser.clicks == ["Verify", "Verify"]
    assert state.post_submit_continue_count == 2


def test_run_completion_returns_unknown_without_evidence_or_action():
    browser = FakeBrowser(account_id=None)
    receipt = run_completion(
        service=RegistrationCompletionService(),
        data=data(phase="SUBMITTED"),
        browser=browser,
        checkpoint=lambda value: None,
        state=CompletionState(submitted=True),
        max_steps=2,
    )

    assert isinstance(receipt, RegistrationReceipt)
    assert receipt.status == "NEEDS_MANUAL_REVIEW"
    assert receipt.checkpoint["current_step"] == "HANDOFF_SUBMISSION_UNKNOWN"
