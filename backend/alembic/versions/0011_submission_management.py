"""Add manuscript submission rounds and append-only status history.

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-21
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

TABLE_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}


def upgrade() -> None:
    op.create_table(
        "submissions",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "manuscript_id",
            sa.CHAR(36),
            sa.ForeignKey("manuscripts.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "author_id",
            sa.CHAR(36),
            sa.ForeignKey("authors.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "journal_id",
            sa.CHAR(36),
            sa.ForeignKey("journals.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "portal_id",
            sa.CHAR(36),
            sa.ForeignKey("journal_submission_portals.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("round_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.VARCHAR(40), nullable=False),
        sa.Column("platform_code", sa.VARCHAR(64), nullable=False),
        sa.Column("external_manuscript_id", sa.VARCHAR(255), nullable=True),
        sa.Column("external_status", sa.VARCHAR(255), nullable=True),
        sa.Column("notes", sa.TEXT(), nullable=True),
        sa.Column("submitted_at", DATETIME(fsp=6), nullable=True),
        sa.Column("last_checked_at", DATETIME(fsp=6), nullable=True),
        sa.Column(
            "active_scope",
            sa.VARCHAR(7),
            sa.Computed(
                "CASE WHEN status NOT IN "
                "('accepted','rejected','withdrawn','cancelled') "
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
            "manuscript_id",
            "journal_id",
            "round_number",
            name="uq_submissions_manuscript_journal_round",
        ),
        sa.UniqueConstraint(
            "manuscript_id",
            "journal_id",
            "active_scope",
            name="uq_submissions_manuscript_journal_active",
        ),
        **TABLE_OPTIONS,
    )
    op.create_index(
        "ix_submissions_manuscript_status",
        "submissions",
        ["manuscript_id", "status"],
    )
    op.create_table(
        "submission_status_history",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "submission_id",
            sa.CHAR(36),
            sa.ForeignKey("submissions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("from_status", sa.VARCHAR(40), nullable=True),
        sa.Column("to_status", sa.VARCHAR(40), nullable=False),
        sa.Column("source", sa.VARCHAR(32), nullable=False),
        sa.Column("task_id", sa.CHAR(36), nullable=True),
        sa.Column(
            "actor_user_id",
            sa.CHAR(36),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("note", sa.TEXT(), nullable=False),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
        **TABLE_OPTIONS,
    )
    op.create_index(
        "ix_submission_status_history_submission_created",
        "submission_status_history",
        ["submission_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("submission_status_history")
    op.drop_table("submissions")
