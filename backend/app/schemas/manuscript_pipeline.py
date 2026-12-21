"""Public enums and typed contracts for manuscript archive processing."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, JsonValue, model_validator

from app.schemas.common import InputModel, OutputModel, Page


class DocumentType(StrEnum):
    MANUSCRIPT = "MANUSCRIPT"
    TITLE_PAGE = "TITLE_PAGE"
    ANONYMOUS = "ANONYMOUS"
    COVER_LETTER = "COVER_LETTER"
    DECLARATION = "DECLARATION"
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
    original_filename: str
    status: str
    current_step: str
    progress: int
    attempt_count: int
    retryable: bool
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


ImportJobPage = Page[ImportJobResponse]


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
    sections: list[ModelSection] = Field(default_factory=list)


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
    safe_for_review: bool = False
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
    matched_author_id: UUID | None = None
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


class PendingValue(InputModel):
    value: str | None = None
    reason: str


class SourceReference(InputModel):
    anchor: str


class Reviewer(InputModel):
    name: str = ""
    affiliation: str = ""
    email: str = ""
    reason: str = ""


class CreditRole(StrEnum):
    CONCEPTUALIZATION = "Conceptualization"
    DATA_CURATION = "Data curation"
    FORMAL_ANALYSIS = "Formal analysis"
    FUNDING_ACQUISITION = "Funding acquisition"
    INVESTIGATION = "Investigation"
    METHODOLOGY = "Methodology"
    PROJECT_ADMINISTRATION = "Project administration"
    RESOURCES = "Resources"
    SOFTWARE = "Software"
    SUPERVISION = "Supervision"
    VALIDATION = "Validation"
    VISUALIZATION = "Visualization"
    WRITING_ORIGINAL_DRAFT = "Writing – original draft"
    WRITING_REVIEW_EDITING = "Writing – review & editing"


class CreditAssignment(InputModel):
    author_id: UUID
    author_name: str
    roles: list[CreditRole] = Field(default_factory=list)


class PermissionEntry(InputModel):
    material: str
    source: str = ""
    rights_holder: str = ""
    license_number: str = ""
    evidence_file_id: UUID | None = None


class GraphicalBlock(InputModel):
    kind: Literal["text", "image", "flow"]
    text: str = ""
    position: int = Field(ge=1)
    asset_id: UUID | None = None


class DocumentIssue(OutputModel):
    code: str
    message: str
    field_path: str = ""
    blocking: bool = True


class BaseDocumentContent(InputModel):
    title: str = ""


class ManuscriptContent(BaseDocumentContent):
    document_type: Literal[DocumentType.MANUSCRIPT] = DocumentType.MANUSCRIPT
    source_file_id: UUID
    language: str
    declarations: dict = Field(default_factory=dict)


class TitlePageAuthor(InputModel):
    name: str
    affiliation: str = ""
    email: str = ""
    is_corresponding: bool = False


class TitlePageContent(BaseDocumentContent):
    document_type: Literal[DocumentType.TITLE_PAGE] = DocumentType.TITLE_PAGE
    article_type: str = ""
    language: str = ""
    keywords: list[str] = Field(default_factory=list)
    authors: list[TitlePageAuthor] = Field(default_factory=list)


class AnonymousContent(BaseDocumentContent):
    document_type: Literal[DocumentType.ANONYMOUS] = DocumentType.ANONYMOUS
    source_file_id: UUID
    language: str
    redacted_terms: list[str] = Field(default_factory=list)


class DeclarationContent(BaseDocumentContent):
    document_type: Literal[DocumentType.DECLARATION] = DocumentType.DECLARATION
    funding: str = ""
    conflict_of_interest: str = ""
    author_contributions: str = ""
    ethics: str = ""
    data_availability: str = ""
    acknowledgements: str = ""


class CoverLetterContent(BaseDocumentContent):
    document_type: Literal[DocumentType.COVER_LETTER] = DocumentType.COVER_LETTER
    date: str
    target_journal: str = ""
    editor: str = ""
    manuscript_title: str
    highlights: list[str] = Field(default_factory=list)
    reviewers: list[Reviewer] = Field(default_factory=list)
    omit_reviewers: bool = False
    originality_confirmed: bool = False
    conflict_summary: str = ""
    corresponding_author: str = ""


class ConflictOfInterestContent(BaseDocumentContent):
    document_type: Literal[DocumentType.CONFLICT_OF_INTEREST] = DocumentType.CONFLICT_OF_INTEREST
    confirmed_declaration: str | None = None
    statement: str
    per_author: dict[str, str] = Field(default_factory=dict)


class AuthorContributionContent(BaseDocumentContent):
    document_type: Literal[DocumentType.AUTHOR_CONTRIBUTION] = DocumentType.AUTHOR_CONTRIBUTION
    assignments: list[CreditAssignment] = Field(default_factory=list)
    narrative: str
    credit_confirmed: bool = False


class EthicsContent(BaseDocumentContent):
    document_type: Literal[DocumentType.ETHICS] = DocumentType.ETHICS
    statement: str
    committee: str = ""
    approval_number: str = ""
    approval_date: str = ""
    consent: str = ""
    not_applicable: bool = False
    evidence_file_ids: list[UUID] = Field(default_factory=list)


class PermissionContent(BaseDocumentContent):
    document_type: Literal[DocumentType.PERMISSION] = DocumentType.PERMISSION
    statement: str
    entries: list[PermissionEntry] = Field(default_factory=list)
    not_applicable: bool = False


class HighlightsContent(BaseDocumentContent):
    document_type: Literal[DocumentType.HIGHLIGHTS] = DocumentType.HIGHLIGHTS
    items: list[str] = Field(default_factory=list)
    source_anchors: list[str] = Field(default_factory=list)


class GraphicalAbstractContent(BaseDocumentContent):
    document_type: Literal[DocumentType.GRAPHICAL_ABSTRACT] = DocumentType.GRAPHICAL_ABSTRACT
    caption: str
    blocks: list[GraphicalBlock] = Field(default_factory=list)
    landscape: bool = True
    layout_confirmed: bool = False


DocumentContent = Annotated[
    ManuscriptContent
    | TitlePageContent
    | AnonymousContent
    | CoverLetterContent
    | DeclarationContent
    | ConflictOfInterestContent
    | AuthorContributionContent
    | EthicsContent
    | PermissionContent
    | HighlightsContent
    | GraphicalAbstractContent,
    Field(discriminator="document_type"),
]


class DocumentGenerationRequest(InputModel):
    idempotency_key: str = Field(min_length=16, max_length=128)


class DocumentUpdateRequest(InputModel):
    content: dict
    expected_version: int = Field(ge=1)
    expected_content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class DocumentVersionAction(InputModel):
    expected_version: int = Field(ge=1)
    expected_content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class GenerationJobResponse(OutputModel):
    id: UUID
    manuscript_id: UUID
    manuscript_version_id: UUID
    status: str
    current_step: str
    progress: int
    attempt_count: int
    retryable: bool
    documents_url: str
    target_document_id: UUID | None
    created_at: datetime
    completed_at: datetime | None


class RenditionResponse(OutputModel):
    id: UUID
    file_id: UUID
    format: RenditionFormat
    rendition_kind: RenditionKind
    renderer_version: str
    sha256: str
    created_at: datetime


class ManuscriptDocumentResponse(OutputModel):
    id: UUID
    manuscript_id: UUID
    manuscript_version_id: UUID
    document_type: DocumentType
    logical_version: int
    content: dict
    content_hash: str
    template_version: str
    status: DocumentStatus
    validation_issues: list[DocumentIssue]
    parent_id: UUID | None
    approved_by: UUID | None
    approved_at: datetime | None
    created_at: datetime
    renditions: list[RenditionResponse] = Field(default_factory=list)
    generation_job_id: UUID | None = None


class DocumentListResponse(OutputModel):
    items: list[ManuscriptDocumentResponse]
