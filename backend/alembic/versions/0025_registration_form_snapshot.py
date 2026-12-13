"""Freeze non-secret registration form material for confirmation binding.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op


revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "registration_tasks",
        sa.Column("form_snapshot", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("registration_tasks", "form_snapshot")
