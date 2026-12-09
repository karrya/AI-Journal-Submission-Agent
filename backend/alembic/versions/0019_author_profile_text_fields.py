"""Add bilingual author affiliation and biography text.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-09
"""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

_FIELDS = ("affiliation_zh", "affiliation_en", "biography_zh", "biography_en")


def upgrade() -> None:
    existing = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("authors")}
    for field in _FIELDS:
        if field not in existing:
            op.add_column("authors", sa.Column(field, sa.TEXT(), nullable=True))
    op.execute(
        """
        UPDATE authors AS a
        SET affiliation_zh = (
            SELECT CONCAT_WS(
                '\n', NULLIF(i.name, ''), NULLIF(ai.department, ''),
                NULLIF(i.address_line1, ''), NULLIF(i.address_line2, ''),
                NULLIF(i.region, ''), NULLIF(i.city, ''),
                NULLIF(i.postal_code, ''), NULLIF(i.country_code, '')
            )
            FROM author_institutions AS ai
            JOIN institutions AS i ON i.id = ai.institution_id
            WHERE ai.author_id = a.id
              AND ai.deleted_at IS NULL AND i.deleted_at IS NULL
            ORDER BY ai.is_current DESC, ai.display_order ASC, ai.created_at ASC
            LIMIT 1
        )
        WHERE a.affiliation_zh IS NULL
        """
    )


def downgrade() -> None:
    existing = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("authors")}
    for field in reversed(_FIELDS):
        if field in existing:
            op.drop_column("authors", field)
