"""Confirm and snapshot a registration email for each new task.

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-23
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "registration_tasks",
        sa.Column("registration_email_id", sa.CHAR(36), nullable=True),
    )
    op.add_column(
        "registration_tasks",
        sa.Column("registration_email_snapshot", sa.VARCHAR(254), nullable=True),
    )
    op.add_column(
        "registration_tasks",
        sa.Column("registration_email_confirmed_by", sa.CHAR(36), nullable=True),
    )
    op.add_column(
        "registration_tasks",
        sa.Column("registration_email_confirmed_at", DATETIME(fsp=6), nullable=True),
    )
    op.add_column(
        "registration_tasks",
        sa.Column("registration_email_hash", sa.CHAR(64), nullable=True),
    )
    op.create_foreign_key(
        "fk_registration_email_author",
        "registration_tasks",
        "author_emails",
        ["registration_email_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_registration_email_confirmer",
        "registration_tasks",
        "users",
        ["registration_email_confirmed_by"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "idx_registration_email",
        "registration_tasks",
        ["registration_email_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_registration_email_confirmer", "registration_tasks", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_registration_email_author", "registration_tasks", type_="foreignkey"
    )
    op.drop_index("idx_registration_email", table_name="registration_tasks")
    for column in (
        "registration_email_hash",
        "registration_email_confirmed_at",
        "registration_email_confirmed_by",
        "registration_email_snapshot",
        "registration_email_id",
    ):
        op.drop_column("registration_tasks", column)
