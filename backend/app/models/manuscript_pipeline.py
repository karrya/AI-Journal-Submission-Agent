"""Persistence for staged manuscript imports and generated document versions."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    CHAR,
    TEXT,
    VARCHAR,
    Boolean,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import BIGINT, DATETIME, INTEGER, TINYINT
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import (
    MYSQL_TABLE_OPTIONS,
    Base,
    CreatedAtMixin,
    CreatedUpdatedByMixin,
    CreatedUpdatedMixin,
    UUIDPrimaryKeyMixin,
    utc_now,
)


class ManuscriptImportJob(UUIDPrimaryKeyMixin, CreatedUpdatedByMixin, Base):
    __tablename__ = "manuscript_import_jobs"
    __table_args__ = (
        UniqueConstraint(
            "owner_author_id", "idempotency_key", name="uq_manuscript_import_idempotency"
        ),
        Index("ix_manuscript_import_available", "status", "available_at", "lease_expires_at"),
        Index("ix_manuscript_import_manuscript", "manuscript_id", "created_at"),
        MYSQL_TABLE_OPTIONS,
    )

    manuscript_id: Mapped[str | None] = mapped_column(
        CHAR(36), ForeignKey("manuscripts.id", ondelete="RESTRICT"), nullable=True
    )
    owner_author_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("authors.id", ondelete="RESTRICT"), nullable=False
    )
    original_filename: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    archive_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    staging_ref: Mapped[str] = mapped_column(VARCHAR(1024), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(VARCHAR(128), nullable=False)
    status: Mapped[str] = mapped_column(VARCHAR(32), default="PENDING", nullable=False)
    current_step: Mapped[str] = mapped_column(VARCHAR(64), default="UPLOADED", nullable=False)
    progress: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=0, nullable=False)
    attempt_count: Mapped[int] = mapped_column(INTEGER(unsigned=True), default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(INTEGER(unsigned=True), default=3, nullable=False)
    retryable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    worker_id: Mapped[str | None] = mapped_column(VARCHAR(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)
    available_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), default=utc_now)
    last_error_code: Mapped[str | None] = mapped_column(VARCHAR(64), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(TEXT, nullable=True)
    review_summary: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)


class ManuscriptImportItem(UUIDPrimaryKeyMixin, CreatedUpdatedMixin, Base):
    __tablename__ = "manuscript_import_items"
    __table_args__ = (
        UniqueConstraint("job_id", "normalized_name_hash", name="uq_manuscript_import_member"),
        Index("ix_manuscript_import_items_job", "job_id", "kind"),
        MYSQL_TABLE_OPTIONS,
    )

    job_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("manuscript_import_jobs.id", ondelete="RESTRICT"), nullable=False
    )
    member_name: Mapped[str] = mapped_column(VARCHAR(1024), nullable=False)
    normalized_name: Mapped[str] = mapped_column(VARCHAR(1024), nullable=False)
    normalized_name_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    display_name: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    mime_type: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BIGINT(unsigned=True), nullable=False)
    kind: Mapped[str] = mapped_column(VARCHAR(64), default="UNKNOWN", nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    review_status: Mapped[str] = mapped_column(VARCHAR(32), default="PENDING", nullable=False)
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    duplicate_group: Mapped[str | None] = mapped_column(CHAR(36), nullable=True)
    parser_ref: Mapped[str | None] = mapped_column(VARCHAR(1024), nullable=True)
    parsed_summary: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    source_file_id: Mapped[str | None] = mapped_column(
        CHAR(36), ForeignKey("manuscript_files.id", ondelete="RESTRICT"), nullable=True
    )
    review_note: Mapped[str | None] = mapped_column(TEXT, nullable=True)


class ManuscriptMetadataCandidate(UUIDPrimaryKeyMixin, CreatedUpdatedMixin, Base):
    __tablename__ = "manuscript_metadata_candidates"
    __table_args__ = (
        UniqueConstraint(
            "item_id", "field_path", "value_hash", name="uq_manuscript_metadata_candidate"
        ),
        Index("ix_manuscript_metadata_job", "job_id", "field_path"),
        MYSQL_TABLE_OPTIONS,
    )

    job_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("manuscript_import_jobs.id", ondelete="RESTRICT"), nullable=False
    )
    item_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("manuscript_import_items.id", ondelete="RESTRICT"), nullable=False
    )
    entity_type: Mapped[str] = mapped_column(VARCHAR(32), nullable=False)
    field_path: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    value_json: Mapped[dict | list | str | int | float | bool | None] = mapped_column(
        JSON, nullable=True
    )
    original_value_json: Mapped[dict | list | str | int | float | bool | None] = mapped_column(
        JSON, nullable=True
    )
    value_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    source_anchor: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    safe_for_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    matched_author_id: Mapped[str | None] = mapped_column(
        CHAR(36), ForeignKey("authors.id", ondelete="RESTRICT"), nullable=True
    )
    review_status: Mapped[str] = mapped_column(VARCHAR(32), default="PENDING", nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(
        CHAR(36), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)


class ManuscriptGenerationJob(UUIDPrimaryKeyMixin, CreatedUpdatedByMixin, Base):
    __tablename__ = "manuscript_generation_jobs"
    __table_args__ = (
        UniqueConstraint(
            "manuscript_version_id", "idempotency_key", name="uq_manuscript_generation_idempotency"
        ),
        ForeignKeyConstraint(
            ["manuscript_id", "manuscript_version_id"],
            ["manuscript_versions.manuscript_id", "manuscript_versions.id"],
            name="fk_manuscript_generation_version_owner",
            ondelete="RESTRICT",
        ),
        Index("ix_manuscript_generation_available", "status", "available_at", "lease_expires_at"),
        MYSQL_TABLE_OPTIONS,
    )

    manuscript_id: Mapped[str] = mapped_column(CHAR(36), nullable=False)
    manuscript_version_id: Mapped[str] = mapped_column(CHAR(36), nullable=False)
    target_document_id: Mapped[str | None] = mapped_column(
        CHAR(36), ForeignKey("manuscript_documents.id", ondelete="RESTRICT"), nullable=True
    )
    target_logical_version: Mapped[int | None] = mapped_column(
        INTEGER(unsigned=True), nullable=True
    )
    target_content_hash: Mapped[str | None] = mapped_column(CHAR(64), nullable=True)
    rendition_kind: Mapped[str] = mapped_column(VARCHAR(8), default="DRAFT", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(VARCHAR(128), nullable=False)
    status: Mapped[str] = mapped_column(VARCHAR(32), default="PENDING", nullable=False)
    current_step: Mapped[str] = mapped_column(VARCHAR(64), default="QUEUED", nullable=False)
    progress: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=0, nullable=False)
    attempt_count: Mapped[int] = mapped_column(INTEGER(unsigned=True), default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(INTEGER(unsigned=True), default=3, nullable=False)
    retryable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    worker_id: Mapped[str | None] = mapped_column(VARCHAR(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)
    available_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), default=utc_now)
    last_error_code: Mapped[str | None] = mapped_column(VARCHAR(64), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(TEXT, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)


class ManuscriptDocument(UUIDPrimaryKeyMixin, CreatedUpdatedByMixin, Base):
    __tablename__ = "manuscript_documents"
    __table_args__ = (
        UniqueConstraint(
            "manuscript_version_id", "document_type", "logical_version",
            name="uq_manuscript_document_version",
        ),
        ForeignKeyConstraint(
            ["manuscript_id", "manuscript_version_id"],
            ["manuscript_versions.manuscript_id", "manuscript_versions.id"],
            name="fk_manuscript_document_version_owner",
            ondelete="RESTRICT",
        ),
        Index("ix_manuscript_documents_version", "manuscript_version_id", "document_type"),
        MYSQL_TABLE_OPTIONS,
    )

    manuscript_id: Mapped[str] = mapped_column(CHAR(36), nullable=False)
    manuscript_version_id: Mapped[str] = mapped_column(CHAR(36), nullable=False)
    document_type: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    logical_version: Mapped[int] = mapped_column(INTEGER(unsigned=True), default=1, nullable=False)
    content: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    content_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    template_version: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    source_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    status: Mapped[str] = mapped_column(VARCHAR(32), default="DRAFT", nullable=False)
    validation_issues: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    parent_id: Mapped[str | None] = mapped_column(
        CHAR(36), ForeignKey("manuscript_documents.id", ondelete="RESTRICT"), nullable=True
    )
    approved_by: Mapped[str | None] = mapped_column(
        CHAR(36), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)


class ManuscriptDocumentRendition(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "manuscript_document_renditions"
    __table_args__ = (
        UniqueConstraint(
            "document_id", "format", "rendition_kind", name="uq_manuscript_document_rendition"
        ),
        Index("ix_manuscript_rendition_current", "document_id", "is_current"),
        MYSQL_TABLE_OPTIONS,
    )

    document_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("manuscript_documents.id", ondelete="RESTRICT"), nullable=False
    )
    file_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("manuscript_files.id", ondelete="RESTRICT"), nullable=False
    )
    format: Mapped[str] = mapped_column(VARCHAR(8), nullable=False)
    rendition_kind: Mapped[str] = mapped_column(VARCHAR(8), nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    renderer_version: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
