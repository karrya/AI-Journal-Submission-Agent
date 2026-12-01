"""Add generic registration automation fields.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-01
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "journal_submission_portals",
        sa.Column("entry_source", sa.String(32), nullable=True),
    )
    op.add_column(
        "journal_submission_portals",
        sa.Column("automation_mode", sa.String(32), nullable=True),
    )
    op.add_column(
        "journal_submission_portals",
        sa.Column("trust_domain_set", sa.JSON(), nullable=True),
    )
    op.add_column(
        "journal_submission_portals",
        sa.Column("trust_basis", sa.String(64), nullable=True),
    )
    op.execute(
        "UPDATE journal_submission_portals SET "
        "entry_source = 'DISCOVERED', "
        "automation_mode = CASE "
        "WHEN access_status = 'MANUAL_REVIEW' THEN 'MANUAL_ONLY' "
        "ELSE 'ADAPTER' END, "
        "trust_basis = 'OFFICIAL_SITE'"
    )

    connection = op.get_bind()
    rows = connection.execute(
        sa.text(
            "SELECT id, normalized_host, adapter_allowed_domains "
            "FROM journal_submission_portals"
        )
    ).mappings()
    for row in rows:
        domains: set[str] = set()
        if row["normalized_host"]:
            domains.add(str(row["normalized_host"]).lower().rstrip("."))
        raw = row["adapter_allowed_domains"]
        if raw:
            values = json.loads(raw) if isinstance(raw, str) else raw
            for domain in values:
                if domain:
                    domains.add(str(domain).lower().rstrip("."))
        connection.execute(
            sa.text(
                "UPDATE journal_submission_portals "
                "SET trust_domain_set = :domains WHERE id = :portal_id"
            ),
            {"domains": json.dumps(sorted(domains)), "portal_id": row["id"]},
        )

    op.add_column(
        "registration_tasks",
        sa.Column("entry_source", sa.String(32), nullable=True),
    )
    op.add_column(
        "registration_tasks",
        sa.Column("trust_domain_set", sa.JSON(), nullable=True),
    )
    op.add_column(
        "registration_tasks",
        sa.Column("channel_mode", sa.String(32), nullable=True),
    )
    op.add_column(
        "registration_tasks",
        sa.Column("channel_plan", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("registration_tasks", "channel_plan")
    op.drop_column("registration_tasks", "channel_mode")
    op.drop_column("registration_tasks", "trust_domain_set")
    op.drop_column("registration_tasks", "entry_source")
    op.drop_column("journal_submission_portals", "trust_basis")
    op.drop_column("journal_submission_portals", "trust_domain_set")
    op.drop_column("journal_submission_portals", "automation_mode")
    op.drop_column("journal_submission_portals", "entry_source")
