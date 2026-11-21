from app.core.errors import AppError
from app.models import Submission


class SubmissionWorkflowService:
    _manual_targets = frozenset(
        {
            "preparing",
            "submitted",
            "under_review",
            "revision_requested",
            "accepted",
            "rejected",
            "withdrawn",
            "cancelled",
        }
    )
    _allowed = {
        "planned": {"preparing", "submitted", "cancelled"},
        "preparing": {"submitted", "cancelled"},
        "awaiting_confirmation": {"cancelled"},
        "submitted": {
            "under_review",
            "revision_requested",
            "accepted",
            "rejected",
            "withdrawn",
        },
        "under_review": {
            "revision_requested",
            "accepted",
            "rejected",
            "withdrawn",
        },
        "revision_requested": {"preparing"},
    }

    def allowed_targets(self, status: str) -> list[str]:
        return sorted(self._allowed.get(status, set()) & self._manual_targets)

    def transition(self, submission: Submission, target: str) -> None:
        if target not in self._manual_targets or target not in self._allowed.get(
            submission.status, set()
        ):
            raise AppError(409, "INVALID_SUBMISSION_STATE", "当前投稿状态不允许该流转")
        submission.status = target
