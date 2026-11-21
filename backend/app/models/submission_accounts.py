"""Author- and portal-scoped journal accounts without plaintext secrets."""

from datetime import datetime

from sqlalchemy import CHAR, VARCHAR, ForeignKey, Index, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import (
    MYSQL_TABLE_OPTIONS,
    Base,
    CreatedUpdatedByMixin,
    UUIDPrimaryKeyMixin,
)


class JournalAccount(UUIDPrimaryKeyMixin, CreatedUpdatedByMixin, Base):
    __tablename__ = "journal_accounts"
    __table_args__ = (
        UniqueConstraint(
            "author_id",
            "portal_id",
            "normalized_login_name",
            name="uq_journal_accounts_author_portal_login",
        ),
        UniqueConstraint("credential_ref", name="uq_journal_accounts_credential_ref"),
        UniqueConstraint("session_ref", name="uq_journal_accounts_session_ref"),
        Index("ix_journal_accounts_author_portal", "author_id", "portal_id"),
        MYSQL_TABLE_OPTIONS,
    )

    author_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("authors.id", ondelete="RESTRICT"), nullable=False
    )
    portal_id: Mapped[str] = mapped_column(
        CHAR(36),
        ForeignKey("journal_submission_portals.id", ondelete="RESTRICT"),
        nullable=False,
    )
    login_name: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    normalized_login_name: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    credential_ref: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    retired_credential_ref: Mapped[str | None] = mapped_column(
        VARCHAR(64), nullable=True
    )
    session_ref: Mapped[str | None] = mapped_column(VARCHAR(64), nullable=True)
    status: Mapped[str] = mapped_column(
        VARCHAR(32), default="pending_verification", nullable=False
    )
    last_login_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), nullable=True
    )
    last_verified_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), nullable=True
    )
