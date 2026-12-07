"""Bind targeted generation jobs to the approved logical content.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-07
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def _existing_columns() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {
        column["name"]
        for column in inspector.get_columns("manuscript_generation_jobs")
    }


def upgrade() -> None:
    existing = _existing_columns()
    if "target_logical_version" not in existing:
        op.add_column(
            "manuscript_generation_jobs",
            sa.Column("target_logical_version", mysql.INTEGER(unsigned=True), nullable=True),
        )
    if "target_content_hash" not in existing:
        op.add_column(
            "manuscript_generation_jobs",
            sa.Column("target_content_hash", sa.CHAR(64), nullable=True),
        )


def downgrade() -> None:
    existing = _existing_columns()
    if "target_content_hash" in existing:
        op.drop_column("manuscript_generation_jobs", "target_content_hash")
    if "target_logical_version" in existing:
        op.drop_column("manuscript_generation_jobs", "target_logical_version")
