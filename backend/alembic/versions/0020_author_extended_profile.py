"""Add explicitly supplied extended author profile fields.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

_TEXT_FIELDS = (
    ("birth_date", sa.VARCHAR(10)),
    ("gender", sa.VARCHAR(32)),
    ("ethnicity_zh", sa.VARCHAR(64)),
    ("ethnicity_en", sa.VARCHAR(64)),
    ("native_place_zh", sa.VARCHAR(255)),
    ("native_place_en", sa.VARCHAR(255)),
    ("degree_zh", sa.VARCHAR(128)),
    ("degree_en", sa.VARCHAR(128)),
    ("professional_title_zh", sa.VARCHAR(128)),
    ("professional_title_en", sa.VARCHAR(128)),
)
_LIST_FIELDS = ("research_areas_zh", "research_areas_en")


def upgrade() -> None:
    existing = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("authors")}
    for field, column_type in _TEXT_FIELDS:
        if field not in existing:
            op.add_column("authors", sa.Column(field, column_type, nullable=True))
    for field in _LIST_FIELDS:
        if field not in existing:
            op.add_column("authors", sa.Column(field, sa.JSON(), nullable=True))


def downgrade() -> None:
    existing = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("authors")}
    for field in reversed(_LIST_FIELDS):
        if field in existing:
            op.drop_column("authors", field)
    for field, _column_type in reversed(_TEXT_FIELDS):
        if field in existing:
            op.drop_column("authors", field)
