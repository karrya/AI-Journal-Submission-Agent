"""Allow universal submissions to reuse a file purpose across distinct files.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-21
"""

from alembic import op
from sqlalchemy import text

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def _assert_no_duplicates(columns: tuple[str, ...], message: str) -> None:
    projection = ", ".join(columns)
    statement = text(
        f"SELECT {projection} FROM submission_files "
        f"GROUP BY {projection} HAVING COUNT(*) > 1 LIMIT 1"
    )
    if op.get_bind().execute(statement).first() is not None:
        raise ValueError(message)


def upgrade() -> None:
    _assert_no_duplicates(
        ("submission_task_id", "manuscript_file_id"),
        "duplicate manuscript file identity prevents the 0027 upgrade",
    )
    # Keep the old guarantee until the replacement has been created successfully.
    op.create_unique_constraint(
        "uq_submission_files_task_manuscript_file",
        "submission_files",
        ["submission_task_id", "manuscript_file_id"],
    )
    op.drop_constraint(
        "uq_submission_files_task_purpose",
        "submission_files",
        type_="unique",
    )


def downgrade() -> None:
    _assert_no_duplicates(
        ("submission_task_id", "purpose"),
        "duplicate submission purpose prevents the 0027 downgrade",
    )
    op.create_unique_constraint(
        "uq_submission_files_task_purpose",
        "submission_files",
        ["submission_task_id", "purpose"],
    )
    op.drop_constraint(
        "uq_submission_files_task_manuscript_file",
        "submission_files",
        type_="unique",
    )
