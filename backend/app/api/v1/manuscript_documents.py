"""Manuscript document generation, editing, approval, and rendition APIs."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.v1.deps import Principal, get_principal, require_csrf
from app.core.database import get_db
from app.schemas.manuscript_pipeline import (
    DocumentGenerationRequest,
    DocumentListResponse,
    DocumentUpdateRequest,
    DocumentVersionAction,
    GenerationJobResponse,
    ManuscriptDocumentResponse,
)
from app.services.manuscript_documents import ManuscriptDocumentService

router = APIRouter(prefix="/api/v1", tags=["manuscript-documents"])


def _service(request: Request, db: Session, principal: Principal) -> ManuscriptDocumentService:
    return ManuscriptDocumentService(db, principal.user, request.state.request_id)


@router.post(
    "/manuscripts/{manuscript_id}/versions/{version_id}/documents/generate",
    response_model=GenerationJobResponse,
    status_code=202,
)
def generate_manuscript_documents(
    manuscript_id: UUID,
    version_id: UUID,
    payload: DocumentGenerationRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> GenerationJobResponse:
    job = _service(request, db, principal).create_generation_job(
        str(manuscript_id), str(version_id), payload.idempotency_key
    )
    return _service(request, db, principal)._generation_response(job)


@router.get(
    "/manuscripts/{manuscript_id}/versions/{version_id}/documents",
    response_model=DocumentListResponse,
    response_model_exclude_none=True,
)
def list_manuscript_documents(
    manuscript_id: UUID,
    version_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
    include_history: Annotated[bool, Query()] = False,
) -> DocumentListResponse:
    return _service(request, db, principal).list_documents(
        str(manuscript_id), str(version_id), include_history=include_history
    )


@router.get(
    "/manuscript-generation-jobs/{job_id}",
    response_model=GenerationJobResponse,
    response_model_exclude_none=True,
)
def get_manuscript_generation(
    job_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> GenerationJobResponse:
    service = _service(request, db, principal)
    return service._generation_response(service.get_generation_job(str(job_id)))


@router.post(
    "/manuscript-generation-jobs/{job_id}/cancel",
    response_model=GenerationJobResponse,
)
def cancel_manuscript_generation(
    job_id: UUID,
    payload: DocumentVersionAction,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> GenerationJobResponse:
    service = _service(request, db, principal)
    return service._generation_response(service.cancel_generation(str(job_id)))


@router.post(
    "/manuscript-generation-jobs/{job_id}/retry",
    response_model=GenerationJobResponse,
)
def retry_manuscript_generation(
    job_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> GenerationJobResponse:
    service = _service(request, db, principal)
    return service._generation_response(service.retry_generation(str(job_id)))


@router.get(
    "/manuscript-documents/{document_id}",
    response_model=ManuscriptDocumentResponse,
    response_model_exclude_none=True,
)
def get_manuscript_document(
    document_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> ManuscriptDocumentResponse:
    return _service(request, db, principal).get_document(str(document_id))


@router.put(
    "/manuscript-documents/{document_id}",
    response_model=ManuscriptDocumentResponse,
    response_model_exclude_none=True,
)
def update_manuscript_document(
    document_id: UUID,
    payload: DocumentUpdateRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> ManuscriptDocumentResponse:
    return _service(request, db, principal).update_content(str(document_id), payload)


@router.post(
    "/manuscript-documents/{document_id}/approve",
    response_model=GenerationJobResponse,
    status_code=202,
)
def approve_manuscript_document(
    document_id: UUID,
    payload: DocumentVersionAction,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> GenerationJobResponse:
    service = _service(request, db, principal)
    job = service.approve(str(document_id), payload)
    return service._generation_response(job)


@router.post(
    "/manuscript-documents/{document_id}/regenerate",
    response_model=GenerationJobResponse,
    status_code=202,
)
def regenerate_manuscript_document(
    document_id: UUID,
    payload: DocumentVersionAction,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> GenerationJobResponse:
    service = _service(request, db, principal)
    job = service.regenerate(str(document_id), payload)
    return service._generation_response(job)
