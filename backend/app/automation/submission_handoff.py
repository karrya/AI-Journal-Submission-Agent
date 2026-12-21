"""A non-retryable request for local human handling before final submission."""

from app.automation.adapters import AdapterExecutionError


class SubmissionHandoffRequested(AdapterExecutionError):
    def __init__(self, reason: str, handoff_id: str | None = None):
        self.reason = reason
        self.handoff_id = handoff_id
        super().__init__(
            f"Universal submission requires human action: {reason}",
            retryable=False,
            code=f"HANDOFF_{reason}",
        )
