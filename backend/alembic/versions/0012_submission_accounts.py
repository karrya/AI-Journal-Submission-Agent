"""Add author- and portal-scoped journal accounts.

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-21
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

TABLE_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}


def upgrade() -> None:
    op.create_table(
        "journal_accounts",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "author_id",
            sa.CHAR(36),
            sa.ForeignKey("authors.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "portal_id",
            sa.CHAR(36),
            sa.ForeignKey("journal_submission_portals.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("login_name", sa.VARCHAR(255), nullable=False),
        sa.Column("normalized_login_name", sa.VARCHAR(255), nullable=False),
        sa.Column("credential_ref", sa.VARCHAR(64), nullable=False),
        sa.Column("retired_credential_ref", sa.VARCHAR(64), nullable=True),
        sa.Column("session_ref", sa.VARCHAR(64), nullable=True),
        sa.Column("status", sa.VARCHAR(32), nullable=False),
        sa.Column("last_login_at", DATETIME(fsp=6), nullable=True),
        sa.Column("last_verified_at", DATETIME(fsp=6), nullable=True),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
        sa.Column("updated_at", DATETIME(fsp=6), nullable=False),
        sa.Column(
            "created_by",
            sa.CHAR(36),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.UniqueConstraint(
            "author_id",
            "portal_id",
            "normalized_login_name",
            name="uq_journal_accounts_author_portal_login",
        ),
        sa.UniqueConstraint(
            "credential_ref", name="uq_journal_accounts_credential_ref"
        ),
        sa.UniqueConstraint("session_ref", name="uq_journal_accounts_session_ref"),
        **TABLE_OPTIONS,
    )
    op.create_index(
        "ix_journal_accounts_author_portal",
        "journal_accounts",
        ["author_id", "portal_id"],
    )


def downgrade() -> None:
    op.drop_table("journal_accounts")
