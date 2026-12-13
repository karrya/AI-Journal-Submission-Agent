"""Authorized submission detail, transitions, history, and evidence APIs."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import Principal, get_principal, require_csrf
from app.core.database import get_db
from app.models import SubmissionEvidence, SubmissionFile
from app.schemas.submissions import (
    SubmissionConfirmationChallengeResponse,
    SubmissionConfirmationContextResponse,
    SubmissionConfirmationRequest,
    SubmissionEvidenceListResponse,
    SubmissionEvidenceResponse,
    SubmissionFileSnapshotResponse,
    SubmissionHistoryListResponse,
    SubmissionPrepare,
    SubmissionReconcile,
    SubmissionResponse,
    SubmissionTaskResponse,
    SubmissionTransition,
)
from app.services.permissions import Permission
from app.services.submission_confirmation import SubmissionConfirmationService
from app.services.submission_evidence import (
    MAX_EVIDENCE_SIZE,
    SubmissionEvidenceService,
)
from app.services.submission_preparation import SubmissionPreparationService
from app.services.submission_reconciliation import SubmissionReconciliationService
from app.services.submissions import SubmissionService

router = APIRouter(prefix="/api/v1", tags=["submissions"])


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


@router.get(
    "/submissions/{submission_id}/tasks/latest",
    response_model=SubmissionTaskResponse,
    response_model_exclude_none=True,
)
def get_latest_submission_task(
    request: Request,
    submission_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> SubmissionTaskResponse:
    task = SubmissionService(db, principal.user, request.state.request_id).latest_task(
        str(submission_id)
    )
    files = db.scalars(
        select(SubmissionFile)
        .where(SubmissionFile.submission_task_id == task.id)
        .order_by(SubmissionFile.purpose, SubmissionFile.id)
    )
    return SubmissionTaskResponse.model_validate(task).model_copy(
        update={
            "files": [
                SubmissionFileSnapshotResponse.model_validate(record)
                for record in files
            ]
        }
    )


@router.get(
    "/submissions/{submission_id}/evidence",
    response_model=SubmissionEvidenceListResponse,
)
def list_submission_evidence(
    request: Request,
    submission_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> SubmissionEvidenceListResponse:
    SubmissionService(db, principal.user, request.state.request_id).get_record(
        str(submission_id)
    )
    return SubmissionEvidenceService(db).list(str(submission_id))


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


@router.get(
    "/submissions/{submission_id}/confirmation-context",
    response_model=SubmissionConfirmationContextResponse,
)
def get_submission_confirmation_context(
    request: Request,
    submission_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> SubmissionConfirmationContextResponse:
    service = SubmissionConfirmationService(db, request.state.request_id)
    task = service.latest_task(str(submission_id))
    return service.context(task=task, user=principal.user)


@router.post(
    "/submissions/{submission_id}/confirmation-challenges",
    response_model=SubmissionConfirmationChallengeResponse,
)
def create_submission_confirmation_challenge(
    request: Request,
    submission_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> SubmissionConfirmationChallengeResponse:
    service = SubmissionConfirmationService(db, request.state.request_id)
    task = service.latest_task(str(submission_id))
    try:
        challenge = service.create_challenge(task=task, user=principal.user)
        response = SubmissionConfirmationChallengeResponse.model_validate(challenge)
        db.commit()
        return response
    except Exception:
        db.rollback()
        raise


@router.post(
    "/submissions/{submission_id}/confirm-submission",
    response_model=SubmissionTaskResponse,
    response_model_exclude_none=True,
)
def confirm_submission(
    request: Request,
    submission_id: UUID,
    payload: SubmissionConfirmationRequest,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> SubmissionTaskResponse:
    service = SubmissionConfirmationService(db, request.state.request_id)
    task = service.latest_task(str(submission_id))
    service.consume(
        task=task,
        confirmation_id=str(payload.confirmation_id),
        token=payload.token,
        summary_hash=payload.summary_hash,
        user=principal.user,
    )
    return SubmissionTaskResponse.model_validate(task)


@router.post(
    "/submissions/{submission_id}/reconcile",
    response_model=SubmissionResponse,
    response_model_exclude_none=True,
)
def reconcile_submission(
    request: Request,
    submission_id: UUID,
    payload: SubmissionReconcile,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> SubmissionResponse:
    return SubmissionReconciliationService(
        db, principal.user, request.state.request_id
    ).reconcile(str(submission_id), payload)


@router.post(
    "/submissions/{submission_id}/cancel",
    response_model=SubmissionTaskResponse,
    response_model_exclude_none=True,
)
def cancel_submission(
    request: Request,
    submission_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> SubmissionTaskResponse:
    task = SubmissionService(db, principal.user, request.state.request_id).cancel(
        str(submission_id)
    )
    return SubmissionTaskResponse.model_validate(task)


@router.post(
    "/submissions/{submission_id}/retry",
    response_model=SubmissionTaskResponse,
    response_model_exclude_none=True,
)
def retry_submission(
    request: Request,
    submission_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> SubmissionTaskResponse:
    task = SubmissionService(db, principal.user, request.state.request_id).retry(
        str(submission_id)
    )
    return SubmissionTaskResponse.model_validate(task)


@router.post(
    "/submissions/{submission_id}/resume",
    response_model=SubmissionTaskResponse,
    response_model_exclude_none=True,
)
def resume_submission(
    request: Request,
    submission_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> SubmissionTaskResponse:
    task = SubmissionService(db, principal.user, request.state.request_id).resume(
        str(submission_id)
    )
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
    return SubmissionService(db, principal.user, request.state.request_id).history(
        str(submission_id)
    )


@router.post(
    "/submissions/{submission_id}/evidence",
    response_model=SubmissionEvidenceResponse,
    response_model_exclude_none=True,
    status_code=201,
)
def upload_submission_evidence(
    request: Request,
    submission_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
    file: Annotated[UploadFile, File()],
    kind: Annotated[str, Form(min_length=1, max_length=64)],
) -> SubmissionEvidenceResponse:
    submission = SubmissionService(
        db, principal.user, request.state.request_id
    ).get_mutable_record(
        str(submission_id),
        Permission.SUBMISSION_READ,
        Permission.SUBMISSION_MANAGE,
        lock=True,
    )
    service = SubmissionEvidenceService(db)
    record = None
    try:
        record = service.save(
            submission=submission,
            task=None,
            kind=kind,
            content_type=file.content_type or "",
            content=file.file.read(MAX_EVIDENCE_SIZE + 1),
        )
        response = service.response(record)
        db.commit()
        return response
    except Exception:
        db.rollback()
        if record is not None:
            try:
                persisted = db.get(SubmissionEvidence, record.id)
            except Exception:
                persisted = record
            if persisted is None:
                try:
                    service.remove_orphan(record)
                except OSError:
                    pass
        raise


@router.get(
    "/submissions/{submission_id}/evidence/{evidence_id}",
    response_class=Response,
)
def download_submission_evidence(
    request: Request,
    submission_id: UUID,
    evidence_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> Response:
    SubmissionService(db, principal.user, request.state.request_id).get_record(
        str(submission_id)
    )
    record, content = SubmissionEvidenceService(db).open(
        str(submission_id), str(evidence_id)
    )
    return Response(
        content=content,
        media_type=record.content_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
            "Content-Length": str(len(content)),
        },
    )
