"""Authorized submission detail, manual transition, and history APIs."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import Principal, get_principal, require_csrf
from app.core.database import get_db
from app.models import SubmissionStatusHistory
from app.schemas.common import OutputModel
from app.schemas.submissions import (
    SubmissionPrepare,
    SubmissionResponse,
    SubmissionStatus,
    SubmissionTaskResponse,
    SubmissionTransition,
)
from app.services.submission_preparation import SubmissionPreparationService
from app.services.submissions import SubmissionService

router = APIRouter(prefix="/api/v1", tags=["submissions"])


class SubmissionHistoryResponse(OutputModel):
    id: UUID
    submission_id: UUID
    from_status: SubmissionStatus | None
    to_status: SubmissionStatus
    source: str
    task_id: UUID | None
    actor_user_id: UUID | None
    note: str
    created_at: datetime


class SubmissionHistoryListResponse(OutputModel):
    items: list[SubmissionHistoryResponse]


class _SubmissionApiService(SubmissionService):
    def history(self, submission_id: str) -> SubmissionHistoryListResponse:
        self.get(submission_id)
        records = self.db.scalars(
            select(SubmissionStatusHistory)
            .where(SubmissionStatusHistory.submission_id == submission_id)
            .order_by(SubmissionStatusHistory.created_at, SubmissionStatusHistory.id)
        )
        items = []
        for record in records:
            created_at = record.created_at
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=UTC)
            items.append(
                SubmissionHistoryResponse(
                    id=record.id,
                    submission_id=record.submission_id,
                    from_status=record.from_status,
                    to_status=record.to_status,
                    source=record.source,
                    task_id=record.task_id,
                    actor_user_id=record.actor_user_id,
                    note=record.note,
                    created_at=created_at,
                )
            )
        return SubmissionHistoryListResponse(items=items)


@router.get(
    "/submissions/{submission_id}",
    response_model=SubmissionResponse,
    response_model_exclude_none=True,
)
def get_submission(
    request: Request,
    submission_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> SubmissionResponse:
    return SubmissionService(db, principal.user, request.state.request_id).get(
        str(submission_id)
    )


@router.post(
    "/submissions/{submission_id}/prepare",
    response_model=SubmissionTaskResponse,
    response_model_exclude_none=True,
)
def prepare_submission(
    request: Request,
    submission_id: UUID,
    payload: SubmissionPrepare,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> SubmissionTaskResponse:
    task = SubmissionPreparationService(
        db, principal.user, request.state.request_id
    ).prepare(str(submission_id), payload)
    return SubmissionTaskResponse.model_validate(task)


@router.post(
    "/submissions/{submission_id}/transitions",
    response_model=SubmissionResponse,
    response_model_exclude_none=True,
)
def transition_submission(
    request: Request,
    submission_id: UUID,
    payload: SubmissionTransition,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> SubmissionResponse:
    return SubmissionService(db, principal.user, request.state.request_id).transition(
        str(submission_id), payload
    )


@router.get(
    "/submissions/{submission_id}/history",
    response_model=SubmissionHistoryListResponse,
)
def list_submission_history(
    request: Request,
    submission_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> SubmissionHistoryListResponse:
    return _SubmissionApiService(db, principal.user, request.state.request_id).history(
        str(submission_id)
    )
