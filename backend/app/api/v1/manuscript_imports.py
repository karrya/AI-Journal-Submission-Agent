"""Authenticated asynchronous manuscript archive import APIs."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlalchemy.orm import Session

from app.api.v1.deps import Principal, get_principal, require_csrf
from app.core.database import get_db
from app.schemas.manuscript_pipeline import ImportJobResponse
from app.services.manuscript_imports import ManuscriptImportService

router = APIRouter(prefix="/api/v1", tags=["manuscript-imports"])


def _service(request: Request, db: Session, principal: Principal) -> ManuscriptImportService:
    return ManuscriptImportService(db, principal.user, request.state.request_id)


@router.post(
    "/manuscript-imports",
    response_model=ImportJobResponse,
    response_model_exclude_none=True,
    status_code=202,
)
def create_manuscript_import(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
    archive: Annotated[UploadFile, File()],
    owner_author_id: Annotated[UUID, Form()],
    idempotency_key: Annotated[str, Form(min_length=16, max_length=128)],
    manuscript_id: Annotated[UUID | None, Form()] = None,
) -> ImportJobResponse:
    job = _service(request, db, principal).create_archive_job(
        owner_author_id=str(owner_author_id),
        manuscript_id=str(manuscript_id) if manuscript_id else None,
        archive=archive,
        idempotency_key=idempotency_key,
    )
    return ImportJobResponse.model_validate(job)


@router.get(
    "/manuscript-imports/{job_id}",
    response_model=ImportJobResponse,
    response_model_exclude_none=True,
)
def get_manuscript_import(
    job_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> ImportJobResponse:
    job = _service(request, db, principal).get_job(str(job_id))
    return ImportJobResponse.model_validate(job)


@router.post(
    "/manuscript-imports/{job_id}/cancel",
    response_model=ImportJobResponse,
    response_model_exclude_none=True,
)
def cancel_manuscript_import(
    job_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> ImportJobResponse:
    job = _service(request, db, principal).cancel(str(job_id))
    return ImportJobResponse.model_validate(job)


@router.post(
    "/manuscript-imports/{job_id}/retry",
    response_model=ImportJobResponse,
    response_model_exclude_none=True,
)
def retry_manuscript_import(
    job_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> ImportJobResponse:
    job = _service(request, db, principal).retry(str(job_id))
    return ImportJobResponse.model_validate(job)
