"""Add IMAP mailbox authorizations for registration email verification.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-02
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME, INTEGER

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "registration_mailbox_authorizations",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "author_id",
            sa.CHAR(36),
            sa.ForeignKey("authors.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("mailbox_email", sa.String(254), nullable=False),
        sa.Column("imap_host", sa.String(255), nullable=False),
        sa.Column("imap_port", INTEGER(unsigned=True), nullable=False),
        sa.Column("use_tls", sa.Boolean(), nullable=False),
        sa.Column("username", sa.String(255), nullable=False),
        sa.Column("credential_ref", sa.String(255), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column(
            "created_by",
            sa.CHAR(36),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
        sa.Column("updated_at", DATETIME(fsp=6), nullable=False),
        sa.Column("last_used_at", DATETIME(fsp=6), nullable=True),
        sa.UniqueConstraint(
            "author_id",
            "mailbox_email",
            "provider",
            name="uq_mailbox_authorization_scope",
        ),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )
    op.create_index(
        "idx_mailbox_authorization_author",
        "registration_mailbox_authorizations",
        ["author_id", "status"],
    )
    op.add_column(
        "registration_tasks",
        sa.Column("mailbox_authorization_id", sa.CHAR(36), nullable=True),
    )
    op.create_foreign_key(
        "fk_registration_tasks_mailbox_authorization",
        "registration_tasks",
        "registration_mailbox_authorizations",
        ["mailbox_authorization_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.add_column(
        "registration_tasks",
        sa.Column("email_message_hash", sa.CHAR(64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("registration_tasks", "email_message_hash")
    op.drop_constraint(
        "fk_registration_tasks_mailbox_authorization",
        "registration_tasks",
        type_="foreignkey",
    )
    op.drop_column("registration_tasks", "mailbox_authorization_id")
    op.drop_index(
        "idx_mailbox_authorization_author",
        table_name="registration_mailbox_authorizations",
    )
    op.drop_table("registration_mailbox_authorizations")
