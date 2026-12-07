"""Add staged manuscript imports and generated document renditions.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-06
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def _id() -> sa.Column:
    return sa.Column("id", sa.CHAR(36), primary_key=True)


def _created_at() -> sa.Column:
    return sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False)


def _updated_at() -> sa.Column:
    return sa.Column("updated_at", mysql.DATETIME(fsp=6), nullable=False)


def _created_by(table: str = "users") -> sa.Column:
    return sa.Column(
        "created_by", sa.CHAR(36), sa.ForeignKey(f"{table}.id", ondelete="RESTRICT"), nullable=True
    )


def _job_state() -> list[sa.Column]:
    return [
        sa.Column("status", sa.VARCHAR(32), nullable=False),
        sa.Column("current_step", sa.VARCHAR(64), nullable=False),
        sa.Column("progress", mysql.TINYINT(unsigned=True), nullable=False),
        sa.Column("attempt_count", mysql.INTEGER(unsigned=True), nullable=False),
        sa.Column("max_attempts", mysql.INTEGER(unsigned=True), nullable=False),
        sa.Column("retryable", sa.Boolean(), nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("worker_id", sa.VARCHAR(128), nullable=True),
        sa.Column("lease_expires_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("available_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("last_error_code", sa.VARCHAR(64), nullable=True),
        sa.Column("last_error_message", sa.TEXT(), nullable=True),
    ]


def upgrade() -> None:
    op.create_table(
        "manuscript_import_jobs",
        _id(),
        sa.Column("manuscript_id", sa.CHAR(36), sa.ForeignKey("manuscripts.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("owner_author_id", sa.CHAR(36), sa.ForeignKey("authors.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("original_filename", sa.VARCHAR(255), nullable=False),
        sa.Column("archive_sha256", sa.CHAR(64), nullable=False),
        sa.Column("staging_ref", sa.VARCHAR(1024), nullable=False),
        sa.Column("idempotency_key", sa.VARCHAR(128), nullable=False),
        *_job_state(),
        sa.Column("review_summary", sa.JSON(), nullable=False),
        sa.Column("started_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("completed_at", mysql.DATETIME(fsp=6), nullable=True),
        _created_at(), _updated_at(), _created_by(),
        sa.UniqueConstraint("owner_author_id", "idempotency_key", name="uq_manuscript_import_idempotency"),
        mysql_engine="InnoDB", mysql_charset="utf8mb4",
    )
    op.create_index("ix_manuscript_import_available", "manuscript_import_jobs", ["status", "available_at", "lease_expires_at"])
    op.create_index("ix_manuscript_import_manuscript", "manuscript_import_jobs", ["manuscript_id", "created_at"])

    op.create_table(
        "manuscript_import_items",
        _id(),
        sa.Column("job_id", sa.CHAR(36), sa.ForeignKey("manuscript_import_jobs.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("member_name", sa.VARCHAR(1024), nullable=False),
        sa.Column("normalized_name", sa.VARCHAR(1024), nullable=False),
        sa.Column("normalized_name_hash", sa.CHAR(64), nullable=False),
        sa.Column("display_name", sa.VARCHAR(255), nullable=False),
        sa.Column("sha256", sa.CHAR(64), nullable=False),
        sa.Column("mime_type", sa.VARCHAR(255), nullable=False),
        sa.Column("size_bytes", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("kind", sa.VARCHAR(64), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("review_status", sa.VARCHAR(32), nullable=False),
        sa.Column("sensitive", sa.Boolean(), nullable=False),
        sa.Column("duplicate_group", sa.CHAR(36), nullable=True),
        sa.Column("parser_ref", sa.VARCHAR(1024), nullable=True),
        sa.Column("parsed_summary", sa.JSON(), nullable=False),
        sa.Column("source_file_id", sa.CHAR(36), sa.ForeignKey("manuscript_files.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("review_note", sa.TEXT(), nullable=True),
        _created_at(), _updated_at(),
        sa.UniqueConstraint("job_id", "normalized_name_hash", name="uq_manuscript_import_member"),
        mysql_engine="InnoDB", mysql_charset="utf8mb4",
    )
    op.create_index("ix_manuscript_import_items_job", "manuscript_import_items", ["job_id", "kind"])

    op.create_table(
        "manuscript_metadata_candidates",
        _id(),
        sa.Column("job_id", sa.CHAR(36), sa.ForeignKey("manuscript_import_jobs.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("item_id", sa.CHAR(36), sa.ForeignKey("manuscript_import_items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("entity_type", sa.VARCHAR(32), nullable=False),
        sa.Column("field_path", sa.VARCHAR(255), nullable=False),
        sa.Column("value_json", sa.JSON(), nullable=True),
        sa.Column("original_value_json", sa.JSON(), nullable=True),
        sa.Column("value_hash", sa.CHAR(64), nullable=False),
        sa.Column("source_anchor", sa.JSON(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("safe_for_review", sa.Boolean(), nullable=False),
        sa.Column("matched_author_id", sa.CHAR(36), sa.ForeignKey("authors.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("review_status", sa.VARCHAR(32), nullable=False),
        sa.Column("reviewed_by", sa.CHAR(36), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("reviewed_at", mysql.DATETIME(fsp=6), nullable=True),
        _created_at(), _updated_at(),
        sa.UniqueConstraint("item_id", "field_path", "value_hash", name="uq_manuscript_metadata_candidate"),
        mysql_engine="InnoDB", mysql_charset="utf8mb4",
    )
    op.create_index("ix_manuscript_metadata_job", "manuscript_metadata_candidates", ["job_id", "field_path"])

    op.create_table(
        "manuscript_generation_jobs",
        _id(),
        sa.Column("manuscript_id", sa.CHAR(36), nullable=False),
        sa.Column("manuscript_version_id", sa.CHAR(36), nullable=False),
        sa.Column("idempotency_key", sa.VARCHAR(128), nullable=False),
        *_job_state(),
        sa.Column("completed_at", mysql.DATETIME(fsp=6), nullable=True),
        _created_at(), _updated_at(), _created_by(),
        sa.ForeignKeyConstraint(
            ["manuscript_id", "manuscript_version_id"],
            ["manuscript_versions.manuscript_id", "manuscript_versions.id"],
            name="fk_manuscript_generation_version_owner", ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("manuscript_version_id", "idempotency_key", name="uq_manuscript_generation_idempotency"),
        mysql_engine="InnoDB", mysql_charset="utf8mb4",
    )
    op.create_index("ix_manuscript_generation_available", "manuscript_generation_jobs", ["status", "available_at", "lease_expires_at"])

    op.create_table(
        "manuscript_documents",
        _id(),
        sa.Column("manuscript_id", sa.CHAR(36), nullable=False),
        sa.Column("manuscript_version_id", sa.CHAR(36), nullable=False),
        sa.Column("document_type", sa.VARCHAR(64), nullable=False),
        sa.Column("logical_version", mysql.INTEGER(unsigned=True), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.CHAR(64), nullable=False),
        sa.Column("template_version", sa.VARCHAR(64), nullable=False),
        sa.Column("source_hash", sa.CHAR(64), nullable=False),
        sa.Column("status", sa.VARCHAR(32), nullable=False),
        sa.Column("validation_issues", sa.JSON(), nullable=False),
        sa.Column("parent_id", sa.CHAR(36), sa.ForeignKey("manuscript_documents.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("approved_by", sa.CHAR(36), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("approved_at", mysql.DATETIME(fsp=6), nullable=True),
        _created_at(), _updated_at(), _created_by(),
        sa.ForeignKeyConstraint(
            ["manuscript_id", "manuscript_version_id"],
            ["manuscript_versions.manuscript_id", "manuscript_versions.id"],
            name="fk_manuscript_document_version_owner", ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("manuscript_version_id", "document_type", "logical_version", name="uq_manuscript_document_version"),
        mysql_engine="InnoDB", mysql_charset="utf8mb4",
    )
    op.create_index("ix_manuscript_documents_version", "manuscript_documents", ["manuscript_version_id", "document_type"])

    op.add_column(
        "manuscript_generation_jobs",
        sa.Column(
            "target_document_id",
            sa.CHAR(36),
            sa.ForeignKey("manuscript_documents.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.add_column(
        "manuscript_generation_jobs",
        sa.Column("rendition_kind", sa.VARCHAR(8), nullable=False, server_default="DRAFT"),
    )
    op.alter_column("manuscript_generation_jobs", "rendition_kind", server_default=None)

    op.create_table(
        "manuscript_document_renditions",
        _id(),
        sa.Column("document_id", sa.CHAR(36), sa.ForeignKey("manuscript_documents.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("file_id", sa.CHAR(36), sa.ForeignKey("manuscript_files.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("format", sa.VARCHAR(8), nullable=False),
        sa.Column("rendition_kind", sa.VARCHAR(8), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column("renderer_version", sa.VARCHAR(64), nullable=False),
        sa.Column("sha256", sa.CHAR(64), nullable=False),
        _created_at(),
        sa.UniqueConstraint("document_id", "format", "rendition_kind", name="uq_manuscript_document_rendition"),
        mysql_engine="InnoDB", mysql_charset="utf8mb4",
    )
    op.create_index("ix_manuscript_rendition_current", "manuscript_document_renditions", ["document_id", "is_current"])


def downgrade() -> None:
    op.drop_table("manuscript_document_renditions")
    op.drop_constraint(
        "fk_manuscript_generation_jobs_target_document_id_manuscr_bace",
        "manuscript_generation_jobs",
        type_="foreignkey",
    )
    op.drop_column("manuscript_generation_jobs", "target_document_id")
    op.drop_table("manuscript_documents")
    op.drop_table("manuscript_generation_jobs")
    op.drop_table("manuscript_metadata_candidates")
    op.drop_table("manuscript_import_items")
    op.drop_table("manuscript_import_jobs")
