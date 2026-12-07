"""Public enums and typed contracts for manuscript archive processing."""

from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import Field, JsonValue, model_validator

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


class ImportItemReviewResponse(OutputModel):
    id: UUID
    member_name: str
    display_name: str
    sha256: str
    mime_type: str
    size_bytes: int
    kind: ImportItemKind
    confidence: float
    review_status: ReviewStatus
    sensitive: bool
    duplicate_group: UUID | None
    parsed_summary: dict
    review_note: str | None


class MetadataCandidateReviewResponse(OutputModel):
    id: UUID
    item_id: UUID
    entity_type: str
    field_path: str
    value_json: JsonValue
    original_value_json: JsonValue
    source_anchor: dict
    confidence: float
    matched_author_id: UUID | None
    review_status: ReviewStatus


class ImportReviewResponse(OutputModel):
    job: ImportJobResponse
    items: list[ImportItemReviewResponse]
    candidates: list[MetadataCandidateReviewResponse]
    requires_main_selection: bool
    blocking_issues: list[str]
    sensitive_message: str | None


class ReviewItemUpdate(InputModel):
    kind: ImportItemKind | None = None
    review_status: ReviewStatus | None = None
    review_note: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set:
            raise ValueError("至少需要一个审核修改")
        return self


class ReviewCandidateUpdate(InputModel):
    review_status: Literal["ACCEPTED", "REJECTED", "EDITED"] | None = None
    value: JsonValue | None = None

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set:
            raise ValueError("至少需要一个审核修改")
        if "value" in self.model_fields_set and self.review_status is None:
            self.review_status = "EDITED"
        return self


class ConfirmImportResponse(OutputModel):
    job_id: UUID
    manuscript_id: UUID
    manuscript_version_id: UUID
    generation_job_id: UUID
