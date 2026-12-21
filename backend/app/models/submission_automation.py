"""Immutable submission automation tasks, material snapshots, and audit primitives."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    CHAR,
    TEXT,
    VARCHAR,
    Boolean,
    Computed,
    ForeignKey,
    Index,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import BIGINT, DATETIME, INTEGER
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import (
    MYSQL_TABLE_OPTIONS,
    Base,
    CreatedAtMixin,
    CreatedUpdatedByMixin,
    UUIDPrimaryKeyMixin,
    utc_now,
)


class SubmissionTask(UUIDPrimaryKeyMixin, CreatedUpdatedByMixin, Base):
    __tablename__ = "submission_tasks"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_submission_tasks_idempotency"),
        UniqueConstraint(
            "registration_task_id", name="uq_submission_tasks_registration_task"
        ),
        UniqueConstraint(
            "submission_id",
            "active_scope",
            name="uq_submission_tasks_submission_active",
        ),
        UniqueConstraint(
            "journal_account_id",
            "active_scope",
            name="uq_submission_tasks_account_active",
        ),
        Index(
            "ix_submission_tasks_status_available",
            "task_status",
            "available_at",
        ),
        Index(
            "ix_submission_tasks_submission_created",
            "submission_id",
            "created_at",
        ),
        MYSQL_TABLE_OPTIONS,
    )

    submission_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("submissions.id", ondelete="RESTRICT"), nullable=False
    )
    manuscript_version_id: Mapped[str] = mapped_column(
        CHAR(36),
        ForeignKey("manuscript_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    journal_account_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("journal_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    portal_id: Mapped[str] = mapped_column(
        CHAR(36),
        ForeignKey("journal_submission_portals.id", ondelete="RESTRICT"),
        nullable=False,
    )
    registration_task_id: Mapped[str | None] = mapped_column(
        CHAR(36), ForeignKey("registration_tasks.id", ondelete="RESTRICT"), nullable=True
    )
    task_type: Mapped[str] = mapped_column(
        VARCHAR(40), default="SUBMISSION", nullable=False
    )
    task_status: Mapped[str] = mapped_column(
        VARCHAR(40), default="PENDING", nullable=False
    )
    current_step: Mapped[str | None] = mapped_column(VARCHAR(100), nullable=True)
    adapter_code: Mapped[str] = mapped_column(VARCHAR(100), nullable=False)
    adapter_version: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    metadata_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    authors_snapshot: Mapped[list] = mapped_column(JSON, nullable=False)
    declarations: Mapped[dict] = mapped_column(JSON, nullable=False)
    checkpoint: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    confirmation_summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    payload_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    request_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(VARCHAR(128), nullable=False)
    retry_count: Mapped[int] = mapped_column(
        INTEGER(unsigned=True), default=0, nullable=False
    )
    retryable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    available_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utc_now, nullable=False
    )
    worker_id: Mapped[str | None] = mapped_column(VARCHAR(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), nullable=True
    )
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), nullable=True
    )
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    last_external_action: Mapped[str | None] = mapped_column(
        VARCHAR(100), nullable=True
    )
    external_evidence_ref: Mapped[str | None] = mapped_column(
        VARCHAR(255), nullable=True
    )
    browser_handoff_id: Mapped[str | None] = mapped_column(VARCHAR(64), nullable=True)
    error_code: Mapped[str | None] = mapped_column(VARCHAR(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(TEXT, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)
    last_activity_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)
    reconciled_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)
    active_scope: Mapped[str | None] = mapped_column(
        VARCHAR(7),
        Computed(
            "CASE WHEN task_status NOT IN ('SUCCEEDED','FAILED','CANCELLED') "
            "OR (task_status IN ('FAILED','CANCELLED') "
            "AND last_external_action IS NOT NULL AND reconciled_at IS NULL) "
            "THEN 'BLOCKED' ELSE NULL END",
            persisted=True,
        ),
        nullable=True,
    )


class SubmissionFile(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "submission_files"
    __table_args__ = (
        UniqueConstraint(
            "submission_task_id",
            "manuscript_file_id",
            name="uq_submission_files_task_manuscript_file",
        ),
        Index(
            "ix_submission_files_task", "submission_task_id", "manuscript_file_id"
        ),
        MYSQL_TABLE_OPTIONS,
    )

    submission_task_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("submission_tasks.id", ondelete="RESTRICT"), nullable=False
    )
    manuscript_file_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("manuscript_files.id", ondelete="RESTRICT"), nullable=False
    )
    manuscript_version_id: Mapped[str] = mapped_column(
        CHAR(36),
        ForeignKey("manuscript_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    purpose: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    original_filename: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BIGINT(unsigned=True), nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)


class SubmissionConfirmation(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "submission_confirmations"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_submission_confirmations_token"),
        Index(
            "ix_submission_confirmations_task_action",
            "submission_task_id",
            "action_type",
            "created_at",
        ),
        MYSQL_TABLE_OPTIONS,
    )

    submission_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("submissions.id", ondelete="RESTRICT"), nullable=False
    )
    submission_task_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("submission_tasks.id", ondelete="RESTRICT"), nullable=False
    )
    action_type: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    summary_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    token_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    requested_by: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)


class SubmissionEvidence(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "submission_evidence"
    __table_args__ = (
        Index(
            "ix_submission_evidence_submission_created",
            "submission_id",
            "created_at",
        ),
        Index("ix_submission_evidence_task", "submission_task_id"),
        MYSQL_TABLE_OPTIONS,
    )

    submission_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("submissions.id", ondelete="RESTRICT"), nullable=False
    )
    submission_task_id: Mapped[str | None] = mapped_column(
        CHAR(36), ForeignKey("submission_tasks.id", ondelete="RESTRICT"), nullable=True
    )
    kind: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    content_type: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    storage_path: Mapped[str] = mapped_column(VARCHAR(1024), nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    collected_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utc_now, nullable=False
    )
    evidence_metadata: Mapped[dict] = mapped_column(
        "metadata", JSON, default=dict, nullable=False
    )
