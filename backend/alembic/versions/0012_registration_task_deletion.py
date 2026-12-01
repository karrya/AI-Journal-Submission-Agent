"""Allow deleted registration tasks to release their replacement scope.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-01
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

_PREVIOUS_SCOPE_EXPRESSION = (
    "CASE WHEN task_status NOT IN ('CANCELLED', 'FAILED', 'EXPIRED') "
    "OR last_external_action IS NOT NULL THEN 'BLOCKED' ELSE NULL END"
)
_DELETABLE_SCOPE_EXPRESSION = (
    "CASE WHEN task_status = 'DELETED' THEN NULL "
    "WHEN task_status NOT IN ('CANCELLED', 'FAILED', 'EXPIRED', 'DELETED') "
    "OR last_external_action IS NOT NULL THEN 'BLOCKED' ELSE NULL END"
)


def _replace_scope_expression(expression: str) -> None:
    op.execute(
        "ALTER TABLE registration_tasks "
        "MODIFY COLUMN blocking_scope VARCHAR(7) "
        f"GENERATED ALWAYS AS ({expression}) STORED NULL"
    )


def upgrade() -> None:
    _replace_scope_expression(_DELETABLE_SCOPE_EXPRESSION)


def downgrade() -> None:
    _replace_scope_expression(_PREVIOUS_SCOPE_EXPRESSION)
