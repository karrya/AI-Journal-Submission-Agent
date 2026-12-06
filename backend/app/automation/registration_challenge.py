"""Non-modal challenge detection and waiting for visible browsers."""

import time
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class ChallengeWaitResult:
    kind: str
    outcome: str


class RegistrationChallengeWaiter:
    def __init__(
        self,
        *,
        poll_seconds: float = 2.0,
        timeout_seconds: int = 1800,
        renew_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ):
        self.poll_seconds = poll_seconds
        self.timeout_seconds = timeout_seconds
        self.renew_seconds = renew_seconds
        self.clock = clock
        self.sleeper = sleeper

    @staticmethod
    def detect(browser, *, prefer_email: bool = False) -> str | None:
        challenge = getattr(browser, "challenge_kind", None)
        if callable(challenge):
            kind = challenge(prefer_email=prefer_email)
            if kind:
                return kind
        intervention = getattr(browser, "intervention_for", None)
        if callable(intervention):
            kind = intervention(prefer_email=prefer_email)
            if kind:
                return kind
        return getattr(browser, "intervene_on", None)

    def wait(self, *, browser, checkpoint, kind: str) -> ChallengeWaitResult:
        front = getattr(browser, "bring_to_front", None)
        if callable(front):
            front()
        checkpoint({"current_step": f"WAITING_{kind}"})
        started = self.clock()
        last_renew = started
        while self.clock() - started < self.timeout_seconds:
            self.sleeper(self.poll_seconds)
            if self.clock() - last_renew >= self.renew_seconds:
                checkpoint({"current_step": f"WAITING_{kind}"})
                last_renew = self.clock()
            closed = getattr(browser, "is_closed", None)
            if callable(closed) and closed():
                return ChallengeWaitResult(kind, "BROWSER_CLOSED")
            if self.detect(browser) is None:
                return ChallengeWaitResult(kind, "CLEARED")
        return ChallengeWaitResult(kind, "TIMEOUT")
