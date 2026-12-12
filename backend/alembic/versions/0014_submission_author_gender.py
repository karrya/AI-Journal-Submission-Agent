"""Add explicitly supplied author gender for configured submission forms.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {
        column["name"] for column in sa.inspect(op.get_bind()).get_columns("authors")
    }
    if "gender" not in columns:
        op.add_column("authors", sa.Column("gender", sa.VARCHAR(32), nullable=True))


def downgrade() -> None:
    columns = {
        column["name"] for column in sa.inspect(op.get_bind()).get_columns("authors")
    }
    if "gender" in columns:
        op.drop_column("authors", "gender")
