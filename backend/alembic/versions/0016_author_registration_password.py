"""Encrypt author registration passwords before database storage.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-06
"""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "authors",
        sa.Column("registration_password_ciphertext", sa.TEXT(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("authors", "registration_password_ciphertext")
