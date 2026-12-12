from datetime import datetime

from sqlalchemy import (
    CHAR,
    TEXT,
    VARCHAR,
    Computed,
    ForeignKey,
    Index,
    Integer,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import (
    MYSQL_TABLE_OPTIONS,
    Base,
    CreatedAtMixin,
    CreatedUpdatedByMixin,
    UUIDPrimaryKeyMixin,
)

TERMINAL_SUBMISSION_STATUSES = frozenset(
    {"accepted", "rejected", "withdrawn", "cancelled"}
)


class Submission(UUIDPrimaryKeyMixin, CreatedUpdatedByMixin, Base):
    __tablename__ = "submissions"
    __table_args__ = (
        UniqueConstraint(
            "manuscript_id",
            "journal_id",
            "round_number",
            name="uq_submissions_manuscript_journal_round",
        ),
        UniqueConstraint(
            "manuscript_id",
            "journal_id",
            "active_scope",
            name="uq_submissions_manuscript_journal_active",
        ),
        Index("ix_submissions_manuscript_status", "manuscript_id", "status"),
        MYSQL_TABLE_OPTIONS,
    )

    manuscript_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("manuscripts.id", ondelete="RESTRICT"), nullable=False
    )
    author_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("authors.id", ondelete="RESTRICT"), nullable=False
    )
    journal_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("journals.id", ondelete="RESTRICT"), nullable=False
    )
    portal_id: Mapped[str] = mapped_column(
        CHAR(36),
        ForeignKey("journal_submission_portals.id", ondelete="RESTRICT"),
        nullable=False,
    )
    round_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(VARCHAR(40), default="planned", nullable=False)
    platform_code: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    external_manuscript_id: Mapped[str | None] = mapped_column(
        VARCHAR(255), nullable=True
    )
    external_status: Mapped[str | None] = mapped_column(VARCHAR(255), nullable=True)
    notes: Mapped[str | None] = mapped_column(TEXT, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), nullable=True
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), nullable=True
    )
    active_scope: Mapped[str | None] = mapped_column(
        VARCHAR(7),
        Computed(
            "CASE WHEN status NOT IN ('accepted','rejected','withdrawn','cancelled') "
            "THEN 'BLOCKED' ELSE NULL END",
            persisted=True,
        ),
        nullable=True,
    )


class SubmissionStatusHistory(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "submission_status_history"
    __table_args__ = (
        Index(
            "ix_submission_status_history_submission_created",
            "submission_id",
            "created_at",
        ),
        MYSQL_TABLE_OPTIONS,
    )

    submission_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("submissions.id", ondelete="RESTRICT"), nullable=False
    )
    from_status: Mapped[str | None] = mapped_column(VARCHAR(40), nullable=True)
    to_status: Mapped[str] = mapped_column(VARCHAR(40), nullable=False)
    source: Mapped[str] = mapped_column(VARCHAR(32), nullable=False)
    task_id: Mapped[str | None] = mapped_column(CHAR(36), nullable=True)
    actor_user_id: Mapped[str | None] = mapped_column(
        CHAR(36), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    note: Mapped[str] = mapped_column(TEXT, nullable=False)
