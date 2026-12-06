"""Public enums and typed contracts for manuscript archive processing."""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from app.schemas.common import OutputModel


class DocumentType(StrEnum):
    MANUSCRIPT = "MANUSCRIPT"
    COVER_LETTER = "COVER_LETTER"
    CONFLICT_OF_INTEREST = "CONFLICT_OF_INTEREST"
    AUTHOR_CONTRIBUTION = "AUTHOR_CONTRIBUTION"
    ETHICS = "ETHICS"
    PERMISSION = "PERMISSION"
    HIGHLIGHTS = "HIGHLIGHTS"
    GRAPHICAL_ABSTRACT = "GRAPHICAL_ABSTRACT"


class DocumentStatus(StrEnum):
    DRAFT = "DRAFT"
    NEEDS_INPUT = "NEEDS_INPUT"
    READY = "READY"
    APPROVED = "APPROVED"
    SUPERSEDED = "SUPERSEDED"


class ImportItemKind(StrEnum):
    MAIN_MANUSCRIPT = "MAIN_MANUSCRIPT"
    AUTHOR_METADATA = "AUTHOR_METADATA"
    COVER_LETTER = "COVER_LETTER"
    CONFLICT_OF_INTEREST = "CONFLICT_OF_INTEREST"
    AUTHOR_CONTRIBUTION = "AUTHOR_CONTRIBUTION"
    ETHICS_STATEMENT = "ETHICS_STATEMENT"
    ETHICS_EVIDENCE = "ETHICS_EVIDENCE"
    PERMISSION = "PERMISSION"
    PERMISSION_EVIDENCE = "PERMISSION_EVIDENCE"
    HIGHLIGHTS = "HIGHLIGHTS"
    GRAPHICAL_ABSTRACT = "GRAPHICAL_ABSTRACT"
    FIGURE = "FIGURE"
    TABLE = "TABLE"
    SUPPLEMENT = "SUPPLEMENT"
    SENSITIVE_CREDENTIAL = "SENSITIVE_CREDENTIAL"
    UNKNOWN = "UNKNOWN"


class ReviewStatus(StrEnum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    EDITED = "EDITED"


class RenditionFormat(StrEnum):
    DOCX = "DOCX"
    PDF = "PDF"


class RenditionKind(StrEnum):
    DRAFT = "DRAFT"
    FINAL = "FINAL"


class ImportJobResponse(OutputModel):
    id: UUID
    manuscript_id: UUID | None
    owner_author_id: UUID
    status: str
    current_step: str
    progress: int
    attempt_count: int
    retryable: bool
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
