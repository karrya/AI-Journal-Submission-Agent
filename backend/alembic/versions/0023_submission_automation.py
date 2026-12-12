"""Add immutable submission automation tasks and snapshot primitives.

Revision ID: 0023
Revises: 0022
Create Date: 2026-11-22
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import BIGINT, DATETIME, INTEGER

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

TABLE_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}


def upgrade() -> None:
    op.create_table(
        "submission_tasks",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "submission_id",
            sa.CHAR(36),
            sa.ForeignKey("submissions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "manuscript_version_id",
            sa.CHAR(36),
            sa.ForeignKey("manuscript_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "journal_account_id",
            sa.CHAR(36),
            sa.ForeignKey("journal_accounts.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "portal_id",
            sa.CHAR(36),
            sa.ForeignKey("journal_submission_portals.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "registration_task_id",
            sa.CHAR(36),
            sa.ForeignKey("registration_tasks.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("task_type", sa.VARCHAR(40), nullable=False),
        sa.Column("task_status", sa.VARCHAR(40), nullable=False),
        sa.Column("current_step", sa.VARCHAR(100), nullable=True),
        sa.Column("adapter_code", sa.VARCHAR(100), nullable=False),
        sa.Column("adapter_version", sa.VARCHAR(64), nullable=False),
        sa.Column("metadata_snapshot", sa.JSON(), nullable=False),
        sa.Column("authors_snapshot", sa.JSON(), nullable=False),
        sa.Column("declarations", sa.JSON(), nullable=False),
        sa.Column("checkpoint", sa.JSON(), nullable=False),
        sa.Column("confirmation_summary", sa.JSON(), nullable=True),
        sa.Column("payload_hash", sa.CHAR(64), nullable=False),
        sa.Column("request_hash", sa.CHAR(64), nullable=False),
        sa.Column("idempotency_key", sa.VARCHAR(128), nullable=False),
        sa.Column("retry_count", INTEGER(unsigned=True), nullable=False),
        sa.Column("retryable", sa.Boolean(), nullable=False),
        sa.Column("available_at", DATETIME(fsp=6), nullable=False),
        sa.Column("worker_id", sa.VARCHAR(64), nullable=True),
        sa.Column("lease_expires_at", DATETIME(fsp=6), nullable=True),
        sa.Column("last_heartbeat_at", DATETIME(fsp=6), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("last_external_action", sa.VARCHAR(100), nullable=True),
        sa.Column("external_evidence_ref", sa.VARCHAR(255), nullable=True),
        sa.Column("browser_handoff_id", sa.VARCHAR(64), nullable=True),
        sa.Column("error_code", sa.VARCHAR(64), nullable=True),
        sa.Column("error_message", sa.TEXT(), nullable=True),
        sa.Column("started_at", DATETIME(fsp=6), nullable=True),
        sa.Column("last_activity_at", DATETIME(fsp=6), nullable=True),
        sa.Column("completed_at", DATETIME(fsp=6), nullable=True),
        sa.Column("reconciled_at", DATETIME(fsp=6), nullable=True),
        sa.Column(
            "active_scope",
            sa.VARCHAR(7),
            sa.Computed(
                "CASE WHEN task_status NOT IN ('SUCCEEDED','FAILED','CANCELLED') "
                "OR (task_status IN ('FAILED','CANCELLED') "
                "AND last_external_action IS NOT NULL AND reconciled_at IS NULL) "
                "THEN 'BLOCKED' ELSE NULL END",
                persisted=True,
            ),
            nullable=True,
        ),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
        sa.Column("updated_at", DATETIME(fsp=6), nullable=False),
        sa.Column(
            "created_by",
            sa.CHAR(36),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.UniqueConstraint(
            "idempotency_key", name="uq_submission_tasks_idempotency"
        ),
        sa.UniqueConstraint(
            "submission_id",
            "active_scope",
            name="uq_submission_tasks_submission_active",
        ),
        sa.UniqueConstraint(
            "journal_account_id",
            "active_scope",
            name="uq_submission_tasks_account_active",
        ),
        **TABLE_OPTIONS,
    )
    op.create_index(
        "ix_submission_tasks_status_available",
        "submission_tasks",
        ["task_status", "available_at"],
    )
    op.create_index(
        "ix_submission_tasks_submission_created",
        "submission_tasks",
        ["submission_id", "created_at"],
    )

    op.create_table(
        "submission_files",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "submission_task_id",
            sa.CHAR(36),
            sa.ForeignKey("submission_tasks.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "manuscript_file_id",
            sa.CHAR(36),
            sa.ForeignKey("manuscript_files.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "manuscript_version_id",
            sa.CHAR(36),
            sa.ForeignKey("manuscript_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("purpose", sa.VARCHAR(64), nullable=False),
        sa.Column("original_filename", sa.VARCHAR(255), nullable=False),
        sa.Column("size_bytes", BIGINT(unsigned=True), nullable=False),
        sa.Column("sha256", sa.CHAR(64), nullable=False),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
        sa.UniqueConstraint(
            "submission_task_id",
            "purpose",
            name="uq_submission_files_task_purpose",
        ),
        **TABLE_OPTIONS,
    )
    op.create_index(
        "ix_submission_files_task",
        "submission_files",
        ["submission_task_id", "manuscript_file_id"],
    )

    op.create_table(
        "submission_confirmations",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "submission_id",
            sa.CHAR(36),
            sa.ForeignKey("submissions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "submission_task_id",
            sa.CHAR(36),
            sa.ForeignKey("submission_tasks.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("action_type", sa.VARCHAR(64), nullable=False),
        sa.Column("summary_hash", sa.CHAR(64), nullable=False),
        sa.Column("token_hash", sa.CHAR(64), nullable=False),
        sa.Column(
            "requested_by",
            sa.CHAR(36),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("expires_at", DATETIME(fsp=6), nullable=False),
        sa.Column("consumed_at", DATETIME(fsp=6), nullable=True),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
        sa.UniqueConstraint("token_hash", name="uq_submission_confirmations_token"),
        **TABLE_OPTIONS,
    )
    op.create_index(
        "ix_submission_confirmations_task_action",
        "submission_confirmations",
        ["submission_task_id", "action_type", "created_at"],
    )

    op.create_table(
        "submission_evidence",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "submission_id",
            sa.CHAR(36),
            sa.ForeignKey("submissions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "submission_task_id",
            sa.CHAR(36),
            sa.ForeignKey("submission_tasks.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("kind", sa.VARCHAR(64), nullable=False),
        sa.Column("content_type", sa.VARCHAR(255), nullable=False),
        sa.Column("storage_path", sa.VARCHAR(1024), nullable=False),
        sa.Column("sha256", sa.CHAR(64), nullable=False),
        sa.Column("collected_at", DATETIME(fsp=6), nullable=False),
        sa.Column("metadata", sa.JSON(), nullable=False),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
        **TABLE_OPTIONS,
    )
    op.create_index(
        "ix_submission_evidence_submission_created",
        "submission_evidence",
        ["submission_id", "created_at"],
    )
    op.create_index(
        "ix_submission_evidence_task",
        "submission_evidence",
        ["submission_task_id"],
    )


def downgrade() -> None:
    op.drop_table("submission_evidence")
    op.drop_table("submission_confirmations")
    op.drop_table("submission_files")
    op.drop_table("submission_tasks")
