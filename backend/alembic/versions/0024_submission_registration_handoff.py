"""Link Editorial Manager registration to journal accounts and submissions.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op


revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "registration_tasks",
        sa.Column("submission_id", sa.CHAR(36), nullable=True),
    )
    op.add_column(
        "registration_tasks",
        sa.Column("journal_account_id", sa.CHAR(36), nullable=True),
    )
    op.create_foreign_key(
        "fk_registration_tasks_submission",
        "registration_tasks",
        "submissions",
        ["submission_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_registration_tasks_journal_account",
        "registration_tasks",
        "journal_accounts",
        ["journal_account_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_submission_tasks_registration_task",
        "submission_tasks",
        ["registration_task_id"],
    )


def downgrade() -> None:
    registration_fk = next(
        key
        for key in sa.inspect(op.get_bind()).get_foreign_keys("submission_tasks")
        if key["constrained_columns"] == ["registration_task_id"]
        and key["referred_table"] == "registration_tasks"
    )
    # MySQL uses the new unique index to support the pre-existing foreign key.
    op.drop_constraint(
        registration_fk["name"], "submission_tasks", type_="foreignkey"
    )
    op.drop_constraint(
        "uq_submission_tasks_registration_task",
        "submission_tasks",
        type_="unique",
    )
    op.create_foreign_key(
        registration_fk["name"],
        "submission_tasks",
        "registration_tasks",
        ["registration_task_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.drop_constraint(
        "fk_registration_tasks_journal_account",
        "registration_tasks",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_registration_tasks_submission",
        "registration_tasks",
        type_="foreignkey",
    )
    op.drop_column("registration_tasks", "journal_account_id")
    op.drop_column("registration_tasks", "submission_id")
