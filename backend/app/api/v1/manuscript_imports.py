"""Authenticated asynchronous manuscript archive import APIs."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from sqlalchemy.orm import Session

from app.api.v1.deps import Principal, get_principal, require_csrf
from app.core.database import get_db
from app.schemas.manuscript_pipeline import (
    ConfirmImportResponse,
    ImportItemReviewResponse,
    ImportJobPage,
    ImportJobResponse,
    ImportReviewResponse,
    MetadataCandidateReviewResponse,
    ReviewCandidateUpdate,
    ReviewItemUpdate,
)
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
    "/manuscript-imports",
    response_model=ImportJobPage,
    response_model_exclude_none=True,
)
def list_manuscript_imports(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    active_only: bool = False,
) -> ImportJobPage:
    return _service(request, db, principal).list_job_page(
        page=page, page_size=page_size, active_only=active_only
    )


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


@router.get(
    "/manuscript-imports/{job_id}/review",
    response_model=ImportReviewResponse,
    response_model_exclude_none=True,
)
def get_manuscript_import_review(
    job_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> ImportReviewResponse:
    return _service(request, db, principal).get_review(str(job_id))


@router.patch(
    "/manuscript-imports/{job_id}/items/{item_id}",
    response_model=ImportItemReviewResponse,
    response_model_exclude_none=True,
)
def update_manuscript_import_item(
    job_id: UUID,
    item_id: UUID,
    payload: ReviewItemUpdate,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> ImportItemReviewResponse:
    item = _service(request, db, principal).update_item(
        str(job_id), str(item_id), payload
    )
    return ImportItemReviewResponse.model_validate(item)


@router.patch(
    "/manuscript-imports/{job_id}/candidates/{candidate_id}",
    response_model=MetadataCandidateReviewResponse,
    response_model_exclude_none=True,
)
def update_manuscript_metadata_candidate(
    job_id: UUID,
    candidate_id: UUID,
    payload: ReviewCandidateUpdate,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> MetadataCandidateReviewResponse:
    candidate = _service(request, db, principal).update_candidate(
        str(job_id), str(candidate_id), payload
    )
    return MetadataCandidateReviewResponse.model_validate(candidate)


@router.post(
    "/manuscript-imports/{job_id}/confirm",
    response_model=ConfirmImportResponse,
    status_code=201,
)
def confirm_manuscript_import(
    job_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> ConfirmImportResponse:
    return _service(request, db, principal).confirm_import(str(job_id))
