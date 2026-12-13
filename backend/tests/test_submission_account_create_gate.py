from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.core.errors import AppError
from app.models import Author, JournalAccount, Submission, utc_now
from app.schemas.submissions import SubmissionCreate
from app.services.submissions import SubmissionService


def grant(operator, submission_records, grant_factory):
    return grant_factory(
        user=operator,
        author=submission_records.author,
        permissions=["submission:read", "submission:manage"],
        valid_from=datetime.now(UTC) - timedelta(minutes=5),
        valid_to=datetime.now(UTC) + timedelta(hours=1),
    )


def add_account(db_session, submission_records, *, author=None, portal=None, status="active", verified=True):
    portal = portal or submission_records.portal
    author = author or submission_records.author
    record = JournalAccount(
        author_id=author.id,
        portal_id=portal.id,
        login_name="author@example.test",
        normalized_login_name="author@example.test",
        credential_ref=str(uuid4()),
        status=status,
        last_verified_at=utc_now() if verified else None,
    )
    db_session.add(record)
    db_session.commit()
    return record


def create_payload(records, *, portal=None):
    portal = portal or records.portal
    return SubmissionCreate(
        author_id=records.author.id,
        journal_id=records.journal.id if portal == records.portal else records.second_journal.id,
        portal_id=portal.id,
    )


def test_unregistered_owner_cannot_create_a_submission_target(
    db_session, operator, submission_records, grant_factory
):
    grant(operator, submission_records, grant_factory)
    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, operator, "create-unregistered").create_for_manuscript(
            submission_records.manuscript.id,
            create_payload(submission_records),
        )
    assert caught.value.code == "SUBMISSION_ACCOUNT_NOT_REGISTERED"
    assert db_session.scalar(select(func.count(Submission.id))) == 0


@pytest.mark.parametrize(
    ("status", "verified"),
    [("pending_verification", False), ("active", False), ("pending_verification", True)],
)
def test_pending_or_unverified_owner_account_cannot_create_target(
    db_session, operator, submission_records, grant_factory, status, verified
):
    grant(operator, submission_records, grant_factory)
    add_account(db_session, submission_records, status=status, verified=verified)

    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, operator, "create-unverified").create_for_manuscript(
            submission_records.manuscript.id,
            create_payload(submission_records),
        )

    assert caught.value.code == "SUBMISSION_ACCOUNT_NOT_REGISTERED"
    assert db_session.scalar(select(func.count(Submission.id))) == 0


def test_verified_owner_account_allows_submission_target_creation(
    db_session, operator, submission_records, grant_factory
):
    grant(operator, submission_records, grant_factory)
    add_account(db_session, submission_records)

    result = SubmissionService(db_session, operator, "create-verified").create_for_manuscript(
        submission_records.manuscript.id,
        create_payload(submission_records),
    )

    assert result.status == "planned"
    assert result.round_number == 1


def test_verified_account_for_another_portal_does_not_authorize_target(
    db_session, operator, submission_records, grant_factory
):
    grant(operator, submission_records, grant_factory)
    add_account(db_session, submission_records, portal=submission_records.second_portal)

    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, operator, "create-wrong-portal").create_for_manuscript(
            submission_records.manuscript.id,
            create_payload(submission_records),
        )

    assert caught.value.code == "SUBMISSION_ACCOUNT_NOT_REGISTERED"
    assert db_session.scalar(select(func.count(Submission.id))) == 0


def test_verified_account_for_another_author_does_not_authorize_target(
    db_session, operator, submission_records, grant_factory
):
    grant(operator, submission_records, grant_factory)
    other = Author(display_name="Other Author", alternate_names=[])
    db_session.add(other)
    db_session.flush()
    add_account(db_session, submission_records, author=other)

    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, operator, "create-wrong-author").create_for_manuscript(
            submission_records.manuscript.id,
            create_payload(submission_records),
        )

    assert caught.value.code == "SUBMISSION_ACCOUNT_NOT_REGISTERED"
    assert db_session.scalar(select(func.count(Submission.id))) == 0
