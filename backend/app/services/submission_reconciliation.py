"""Manual, evidence-aware reconciliation for uncertain final submissions."""

from __future__ import annotations

from sqlalchemy import select

from app.core.errors import AppError
from app.models import SubmissionEvidence, SubmissionStatusHistory, utc_now
from app.schemas.submissions import SubmissionReconcile, SubmissionResponse
from app.services.submissions import SubmissionService


class SubmissionReconciliationService(SubmissionService):
    def reconcile(
        self, submission_id: str, payload: SubmissionReconcile
    ) -> SubmissionResponse:
        try:
            submission, task = self._action_target(str(submission_id))
            if submission.status != "submission_unknown" or task.reconciled_at is not None:
                raise AppError(
                    409,
                    "INVALID_SUBMISSION_STATE",
                    "只有待核查且尚未核查的投稿可以登记核查结果",
                )
            if not payload.note.strip():
                raise AppError(422, "VALIDATION_ERROR", "核查说明不能为空")
            if payload.outcome == "submitted" and not payload.external_manuscript_id:
                raise AppError(
                    422,
                    "EXTERNAL_MANUSCRIPT_ID_REQUIRED",
                    "确认已提交时必须填写外部稿件编号",
                )

            evidence_ids = [str(item) for item in payload.evidence_ids]
            if len(set(evidence_ids)) != len(evidence_ids):
                raise AppError(422, "EVIDENCE_INVALID", "核查证据引用无效")
            evidence = []
            if evidence_ids:
                evidence = list(
                    self.db.scalars(
                        select(SubmissionEvidence)
                        .where(
                            SubmissionEvidence.submission_id == submission.id,
                            SubmissionEvidence.id.in_(evidence_ids),
                        )
                        .with_for_update()
                    ).all()
                )
                if len(evidence) != len(evidence_ids) or any(
                    item.submission_task_id not in {None, task.id} for item in evidence
                ):
                    raise AppError(422, "EVIDENCE_INVALID", "核查证据引用无效")

            now = utc_now()
            previous = submission.status
            if payload.outcome == "submitted":
                submission.status = "submitted"
                submission.external_manuscript_id = payload.external_manuscript_id
                submission.submitted_at = now
                task.task_status = "SUCCEEDED"
                task.current_step = "RECONCILED_SUBMITTED"
                task.completed_at = now
            else:
                submission.status = "preparing"
                task.current_step = "RECONCILED_NOT_SUBMITTED"
            submission.last_checked_at = now
            task.reconciled_at = now
            task.retryable = False
            task.available_at = now
            task.worker_id = None
            task.lease_expires_at = None
            task.last_heartbeat_at = now
            task.last_activity_at = now
            for item in evidence:
                item.submission_task_id = task.id
            self.repository.add_history(
                SubmissionStatusHistory(
                    submission_id=submission.id,
                    from_status=previous,
                    to_status=submission.status,
                    source="reconciliation",
                    task_id=task.id,
                    actor_user_id=self.user.id,
                    note=payload.note,
                )
            )
            self._audit(
                action="submission.reconcile",
                submission=submission,
                before={"status": previous},
                after={
                    "status": submission.status,
                    "external_manuscript_id": submission.external_manuscript_id,
                    "submitted_at": (
                        submission.submitted_at.isoformat()
                        if submission.submitted_at is not None
                        else None
                    ),
                },
            )
            response = self._response(submission)
            self.db.commit()
            return response
        except Exception:
            self.db.rollback()
            raise
