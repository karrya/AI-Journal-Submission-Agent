"""Add a non-secret automation checkpoint to registration tasks.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-06
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "registration_tasks",
        sa.Column("automation_checkpoint", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("registration_tasks", "automation_checkpoint")
