from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from app.schemas.common import InputModel, OutputModel, Page

SubmissionStatus = Literal[
    "planned",
    "preparing",
    "awaiting_confirmation",
    "submitted",
    "under_review",
    "revision_requested",
    "submission_unknown",
    "accepted",
    "rejected",
    "withdrawn",
    "cancelled",
]

SUBMISSION_STATUSES = frozenset(
    {
        "planned",
        "preparing",
        "awaiting_confirmation",
        "submitted",
        "under_review",
        "revision_requested",
        "submission_unknown",
        "accepted",
        "rejected",
        "withdrawn",
        "cancelled",
    }
)


class SubmissionCreate(InputModel):
    author_id: UUID
    journal_id: UUID
    portal_id: UUID
    notes: str | None = None


class SubmissionTransition(InputModel):
    target: str = Field(min_length=1, max_length=40)
    note: str = Field(min_length=1)
    submitted_at: datetime | None = None
    external_manuscript_id: str | None = Field(
        default=None, min_length=1, max_length=255
    )
    external_status: str | None = Field(default=None, min_length=1, max_length=255)


class SubmissionResponse(OutputModel):
    id: UUID
    manuscript_id: UUID
    author_id: UUID
    journal_id: UUID
    journal_name: str
    publisher_name: str
    portal_id: UUID
    round_number: int = Field(ge=1)
    status: SubmissionStatus
    platform_code: str
    external_manuscript_id: str | None
    external_status: str | None
    notes: str | None
    submitted_at: datetime | None
    last_checked_at: datetime | None
    allowed_transitions: list[str]
    created_at: datetime
    updated_at: datetime
    created_by: UUID | None


SubmissionPage = Page[SubmissionResponse]
