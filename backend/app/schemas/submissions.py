from datetime import datetime
from typing import Any, Literal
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


class SubmissionStart(InputModel):
    journal_id: UUID
    portal_id: UUID | None = None
    journal_account_id: UUID | None = None
    idempotency_key: str = Field(min_length=16, max_length=128)


class SubmissionTransition(InputModel):
    target: str = Field(min_length=1, max_length=40)
    note: str = Field(min_length=1)
    submitted_at: datetime | None = None
    external_manuscript_id: str | None = Field(
        default=None, min_length=1, max_length=255
    )
    external_status: str | None = Field(default=None, min_length=1, max_length=255)


class SubmissionConfirmationContextResponse(OutputModel):
    submission_id: UUID
    task_id: UUID
    task_status: str
    summary: dict[str, Any]
    summary_hash: str
    evidence_ids: list[UUID]
    allowed_actions: list[str]


class SubmissionConfirmationChallengeResponse(OutputModel):
    id: UUID
    token: str
    summary_hash: str


class SubmissionConfirmationRequest(InputModel):
    confirmation_id: UUID
    token: str = Field(min_length=1, max_length=512)
    summary_hash: str = Field(min_length=64, max_length=64)


class SubmissionReconcile(InputModel):
    outcome: Literal["submitted", "not_submitted"]
    note: str = Field(min_length=1, max_length=2000)
    external_manuscript_id: str | None = Field(
        default=None, min_length=1, max_length=255
    )
    evidence_ids: list[UUID] = Field(default_factory=list, max_length=100)


class SubmissionFileInput(InputModel):
    manuscript_file_id: UUID
    purpose: str = Field(min_length=1, max_length=64)


class SubmissionPrepare(InputModel):
    manuscript_version_id: UUID
    journal_account_id: UUID
    idempotency_key: str = Field(min_length=16, max_length=128)
    declarations: dict[str, bool] = Field(min_length=1)
    files: list[SubmissionFileInput] = Field(min_length=1, max_length=100)


class SubmissionFileSnapshotResponse(OutputModel):
    purpose: str
    original_filename: str
    size_bytes: int
    sha256: str


class SubmissionTaskResponse(OutputModel):
    id: UUID
    submission_id: UUID
    manuscript_version_id: UUID
    journal_account_id: UUID
    portal_id: UUID
    registration_task_id: UUID | None
    task_type: str
    task_status: str
    current_step: str | None
    adapter_code: str
    adapter_version: str
    metadata_snapshot: dict[str, Any]
    authors_snapshot: list[dict[str, Any]]
    declarations: dict[str, bool]
    checkpoint: dict[str, Any]
    confirmation_summary: dict[str, Any] | None
    payload_hash: str
    retry_count: int
    retryable: bool
    available_at: datetime
    cancel_requested: bool
    error_code: str | None
    error_message: str | None
    files: list[SubmissionFileSnapshotResponse] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class SubmissionHistoryResponse(OutputModel):
    id: UUID
    submission_id: UUID
    from_status: SubmissionStatus | None
    to_status: SubmissionStatus
    source: str
    task_id: UUID | None
    actor_user_id: UUID | None
    note: str
    created_at: datetime


class SubmissionHistoryListResponse(OutputModel):
    items: list[SubmissionHistoryResponse]


class SubmissionEvidenceResponse(OutputModel):
    id: UUID
    submission_id: UUID
    submission_task_id: UUID | None
    kind: str
    content_type: str
    sha256: str
    collected_at: datetime
    created_at: datetime


class SubmissionEvidenceListResponse(OutputModel):
    items: list[SubmissionEvidenceResponse]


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
    automation_enabled: bool
    required_declarations: list[str]
    latest_task_status: str | None = Field(default=None, title="最新任务状态")
    latest_task_step: str | None = Field(default=None, title="最新任务步骤")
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
