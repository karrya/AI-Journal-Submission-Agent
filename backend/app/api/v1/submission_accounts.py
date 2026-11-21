"""Authenticated, CSRF-protected journal account APIs without secret reads."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.v1.deps import Principal, get_principal, require_csrf
from app.core.database import get_db
from app.schemas.submission_accounts import (
    JournalAccountCreate,
    JournalAccountPage,
    JournalAccountResponse,
    JournalAccountUpdate,
)
from app.services.submission_accounts import JournalAccountService

router = APIRouter(prefix="/api/v1", tags=["submissions"])


def account_service(
    request: Request, db: Session, principal: Principal
) -> JournalAccountService:
    return JournalAccountService(db, principal.user, request.state.request_id)


@router.get("/journal-accounts", response_model=JournalAccountPage)
def list_journal_accounts(
    request: Request,
    author_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
    portal_id: UUID | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> JournalAccountPage:
    return account_service(request, db, principal).list(
        author_id=str(author_id),
        portal_id=str(portal_id) if portal_id is not None else None,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/journal-accounts", response_model=JournalAccountResponse, status_code=201
)
def create_journal_account(
    request: Request,
    payload: JournalAccountCreate,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> JournalAccountResponse:
    return account_service(request, db, principal).create(payload)


@router.get(
    "/journal-accounts/{account_id}", response_model=JournalAccountResponse
)
def get_journal_account(
    request: Request,
    account_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> JournalAccountResponse:
    return account_service(request, db, principal).get(str(account_id))


@router.patch(
    "/journal-accounts/{account_id}", response_model=JournalAccountResponse
)
def update_journal_account(
    request: Request,
    account_id: UUID,
    payload: JournalAccountUpdate,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> JournalAccountResponse:
    return account_service(request, db, principal).update(str(account_id), payload)


@router.post(
    "/journal-accounts/{account_id}/revoke-session",
    response_model=JournalAccountResponse,
)
def revoke_journal_account_session(
    request: Request,
    account_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
) -> JournalAccountResponse:
    return account_service(request, db, principal).revoke_session(str(account_id))
