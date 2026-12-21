"""Persistence and row-locking queries for manuscript submission rounds."""

from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models import (
    Author,
    FileFamily,
    Journal,
    JournalAccount,
    JournalSubmissionPortal,
    Manuscript,
    ManuscriptAuthor,
    ManuscriptFile,
    ManuscriptVersion,
    RegistrationTask,
    Submission,
    SubmissionStatusHistory,
    SubmissionTask,
)


def _normalized_endpoint(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parts = urlsplit(value.strip())
        if (
            parts.scheme.lower() not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
        ):
            return None
        host = parts.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        port = parts.port
    except ValueError:
        return None
    authority = host if port is None else f"{host}:{port}"
    return urlunsplit(
        (
            parts.scheme.lower(),
            authority,
            parts.path.rstrip("/"),
            parts.query,
            parts.fragment,
        )
    )


class SubmissionRepository:
    def __init__(self, db: Session):
        self.db = db

    def lock_manuscript(self, manuscript_id: str) -> Manuscript | None:
        return self.db.scalar(
            select(Manuscript)
            .where(
                Manuscript.id == manuscript_id,
                Manuscript.deleted_at.is_(None),
            )
            .with_for_update()
        )

    def get_manuscript(self, manuscript_id: str) -> Manuscript | None:
        return self.db.scalar(
            select(Manuscript).where(
                Manuscript.id == manuscript_id,
                Manuscript.deleted_at.is_(None),
            )
        )

    def get_author(self, author_id: str) -> Author | None:
        return self.db.scalar(
            select(Author).where(
                Author.id == author_id,
                Author.deleted_at.is_(None),
                Author.status == "active",
            )
        )

    def has_authorship(self, *, manuscript_id: str, author_id: str) -> bool:
        return (
            self.db.scalar(
                select(ManuscriptAuthor.id).where(
                    ManuscriptAuthor.manuscript_id == manuscript_id,
                    ManuscriptAuthor.author_id == author_id,
                )
            )
            is not None
        )

    def get_journal(self, journal_id: str, *, lock: bool = False) -> Journal | None:
        statement = select(Journal).where(
            Journal.id == journal_id,
            Journal.deleted_at.is_(None),
            Journal.status == "active",
        )
        if lock:
            statement = statement.with_for_update()
        return self.db.scalar(statement)

    def get_portal(
        self, portal_id: str, *, lock: bool = False
    ) -> JournalSubmissionPortal | None:
        statement = select(JournalSubmissionPortal).where(
            JournalSubmissionPortal.id == portal_id
        )
        if lock:
            statement = statement.with_for_update()
        return self.db.scalar(statement)

    def next_round_number(self, *, manuscript_id: str, journal_id: str) -> int:
        latest = self.db.scalar(
            select(func.max(Submission.round_number)).where(
                Submission.manuscript_id == manuscript_id,
                Submission.journal_id == journal_id,
            )
        )
        return (latest or 0) + 1

    def add(self, submission: Submission) -> Submission:
        self.db.add(submission)
        return submission

    def get(self, submission_id: str, *, lock: bool = False) -> Submission | None:
        statement = select(Submission).where(Submission.id == submission_id)
        if lock:
            statement = statement.with_for_update()
        return self.db.scalar(statement)

    def list_page(
        self,
        *,
        manuscript_id: str,
        page: int,
        page_size: int,
        status: str | None,
    ) -> tuple[list[Submission], int]:
        predicates = [Submission.manuscript_id == manuscript_id]
        if status is not None:
            predicates.append(Submission.status == status)
        total = self.db.scalar(
            select(func.count()).select_from(Submission).where(*predicates)
        )
        records = self.db.scalars(
            select(Submission)
            .where(*predicates)
            .order_by(Submission.created_at.desc(), Submission.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(records), total or 0

    def add_history(self, history: SubmissionStatusHistory) -> None:
        self.db.add(history)

    def _equivalent_portal_ids(
        self, portal: JournalSubmissionPortal
    ) -> list[str]:
        endpoint = _normalized_endpoint(portal.final_url or portal.original_url)
        if endpoint is None:
            return [portal.id]
        candidates = self.db.scalars(
            select(JournalSubmissionPortal).where(
                JournalSubmissionPortal.journal_id == portal.journal_id
            )
        ).all()
        return [
            candidate.id
            for candidate in candidates
            if _normalized_endpoint(
                candidate.final_url or candidate.original_url
            )
            == endpoint
        ]

    def has_verified_account(self, *, author_id: str, portal_id: str) -> bool:
        portal = self.db.get(JournalSubmissionPortal, portal_id)
        if portal is None:
            return False
        portal_ids = self._equivalent_portal_ids(portal)
        return self.db.scalar(
            select(JournalAccount.id)
            .where(
                JournalAccount.author_id == author_id,
                JournalAccount.portal_id.in_(portal_ids),
                JournalAccount.status == "active",
                JournalAccount.last_verified_at.is_not(None),
            )
            .limit(1)
        ) is not None

    def has_completed_registration(self, *, author_id: str, portal_id: str) -> bool:
        portal = self.db.get(JournalSubmissionPortal, portal_id)
        if portal is None:
            return False
        portal_ids = self._equivalent_portal_ids(portal)
        return self.db.scalar(
            select(RegistrationTask.id)
            .where(
                RegistrationTask.author_id == author_id,
                RegistrationTask.task_status == "REGISTERED",
                RegistrationTask.portal_id.in_(portal_ids),
            )
            .limit(1)
        ) is not None

    def lock_account(self, account_id: str) -> JournalAccount | None:
        return self.db.scalar(
            select(JournalAccount)
            .where(JournalAccount.id == account_id)
            .with_for_update()
        )

    def get_version(
        self, version_id: str, *, lock: bool = False
    ) -> ManuscriptVersion | None:
        statement = select(ManuscriptVersion).where(ManuscriptVersion.id == version_id)
        if lock:
            statement = statement.with_for_update()
        return self.db.scalar(statement)

    def list_files(
        self, file_ids: list[str], *, lock: bool = False
    ) -> list[ManuscriptFile]:
        statement = select(ManuscriptFile).where(ManuscriptFile.id.in_(file_ids))
        if lock:
            statement = statement.with_for_update()
        return list(self.db.scalars(statement))

    def eligible_portals(
        self, journal_id: str, *, lock: bool = False
    ) -> list[JournalSubmissionPortal]:
        statement = (
            select(JournalSubmissionPortal)
            .where(
                JournalSubmissionPortal.journal_id == journal_id,
                JournalSubmissionPortal.verification_status == "VERIFIED",
                JournalSubmissionPortal.access_status == "ACCESSIBLE",
                JournalSubmissionPortal.support_status.in_(["SUPPORTED", "TESTING"]),
            )
            .order_by(
                JournalSubmissionPortal.created_at.desc(),
                JournalSubmissionPortal.id.asc(),
            )
        )
        if lock:
            statement = statement.with_for_update()
        return list(self.db.scalars(statement).all())

    def portal_accounts(
        self,
        *,
        author_id: str,
        portal_id: str,
        lock: bool = False,
    ) -> list[JournalAccount]:
        statement = (
            select(JournalAccount)
            .where(
                JournalAccount.author_id == author_id,
                JournalAccount.portal_id == portal_id,
                JournalAccount.status.in_(["active", "pending_verification"]),
            )
            .order_by(
                case((JournalAccount.status == "active", 0), else_=1),
                JournalAccount.created_at.asc(),
                JournalAccount.id.asc(),
            )
        )
        if lock:
            statement = statement.with_for_update()
        return list(self.db.scalars(statement).all())

    def reusable_submission(
        self, *, manuscript_id: str, journal_id: str, portal_id: str
    ) -> Submission | None:
        return self.db.scalar(
            select(Submission)
            .where(
                Submission.manuscript_id == manuscript_id,
                Submission.journal_id == journal_id,
                Submission.portal_id == portal_id,
                Submission.status.in_(["planned", "revision_requested"]),
            )
            .order_by(Submission.created_at.desc(), Submission.id.asc())
            .limit(1)
            .with_for_update()
        )

    def current_files(
        self, version_id: str, *, lock: bool = False
    ) -> list[tuple[ManuscriptFile, str]]:
        statement = (
            select(ManuscriptFile, FileFamily.file_type)
            .join(FileFamily, FileFamily.id == ManuscriptFile.file_family_id)
            .where(
                ManuscriptFile.manuscript_version_id == version_id,
                ManuscriptFile.deleted_at.is_(None),
                ManuscriptFile.status == "active",
                FileFamily.deleted_at.is_(None),
            )
            .order_by(ManuscriptFile.created_at.asc(), ManuscriptFile.id.asc())
        )
        if lock:
            statement = statement.with_for_update()
        return [
            (record, file_type)
            for record, file_type in self.db.execute(statement).all()
        ]

    def task_by_idempotency(
        self, idempotency_key: str, *, lock: bool = False
    ) -> SubmissionTask | None:
        statement = select(SubmissionTask).where(
            SubmissionTask.idempotency_key == idempotency_key
        )
        if lock:
            statement = statement.with_for_update()
        return self.db.scalar(statement)

    def active_task(
        self, *, submission_id: str | None = None, account_id: str | None = None
    ) -> SubmissionTask | None:
        predicates = [SubmissionTask.active_scope == "BLOCKED"]
        if submission_id is not None:
            predicates.append(SubmissionTask.submission_id == submission_id)
        if account_id is not None:
            predicates.append(SubmissionTask.journal_account_id == account_id)
        return self.db.scalars(
            select(SubmissionTask).where(*predicates).with_for_update()
        ).first()
