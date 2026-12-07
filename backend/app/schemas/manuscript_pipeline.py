"""Public enums and typed contracts for manuscript archive processing."""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import Field, JsonValue

from app.schemas.common import InputModel, OutputModel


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


class ModelSection(InputModel):
    heading: str
    text: str
    anchor: str


class ClassificationInput(InputModel):
    document_id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    allowed_anchors: list[str] = Field(min_length=1)


class ClassificationResult(OutputModel):
    item_id: str
    kind: ImportItemKind
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    source_anchor: str


class MetadataCandidateDraft(OutputModel):
    field_path: str = Field(min_length=1, max_length=255)
    value: JsonValue
    source_anchor: str
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)


class MetadataExtractionInput(InputModel):
    document_id: str
    sections: list[ModelSection] = Field(min_length=1)
    allowed_anchors: list[str] = Field(min_length=1)
    allowed_fields: list[str] = Field(min_length=1)


class MetadataExtractionResult(OutputModel):
    candidates: list[MetadataCandidateDraft] = Field(default_factory=list)


class MaterialDraftInput(InputModel):
    document_type: DocumentType
    source_text: str = Field(min_length=1)
    metadata: dict = Field(default_factory=dict)
    allowed_anchors: list[str] = Field(min_length=1)


class MaterialDraftResult(OutputModel):
    document_type: DocumentType
    content: dict
    source_anchors: list[str] = Field(default_factory=list)
