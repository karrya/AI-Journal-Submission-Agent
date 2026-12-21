"""Add registration-facing salutation and structured contact fields.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-20
"""

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

_TEXT_FIELDS = (
    ("salutation", sa.VARCHAR(32)),
    ("department_zh", sa.VARCHAR(255)),
    ("department_en", sa.VARCHAR(255)),
    ("address_line1", sa.VARCHAR(255)),
    ("address_line2", sa.VARCHAR(255)),
    ("city", sa.VARCHAR(128)),
    ("region", sa.VARCHAR(128)),
    ("postal_code", sa.VARCHAR(32)),
    ("country_code", sa.CHAR(2)),
)


def upgrade() -> None:
    existing = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("authors")
    }
    for field, column_type in _TEXT_FIELDS:
        if field not in existing:
            op.add_column(
                "authors",
                sa.Column(field, column_type, nullable=True),
            )


def downgrade() -> None:
    existing = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("authors")
    }
    for field, _column_type in reversed(_TEXT_FIELDS):
        if field in existing:
            op.drop_column("authors", field)
