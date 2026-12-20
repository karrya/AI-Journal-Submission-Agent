from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.core.errors import AppError
from app.models import (
    Author,
    AuthorEmail,
    Journal,
    JournalAccount,
    JournalSubmissionPortal,
    Manuscript,
    Publisher,
    RegistrationTask,
    Submission,
    utc_now,
)
from app.schemas.submissions import SubmissionCreate
from app.security.author_passwords import encrypt_author_password
from app.services.submissions import SubmissionService
from app.workers.registration_worker import RegistrationWorker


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


def add_sibling_portal(db_session, records, final_url):
    source = records.portal
    sibling = JournalSubmissionPortal(
        journal_id=records.journal.id,
        original_url=final_url,
        final_url=final_url,
        redirect_chain=[],
        verification_status="VERIFIED",
        access_status="ACCESSIBLE",
        platform_code=source.platform_code,
        confidence=1.0,
        evidence_summary=[],
        normalized_host=source.normalized_host,
        adapter_code=source.adapter_code,
        adapter_name=source.adapter_name,
        adapter_version=source.adapter_version,
        adapter_support_status=source.adapter_support_status,
        adapter_allowed_domains=list(source.adapter_allowed_domains or []),
        adapter_capability_config={},
        support_status=source.support_status,
    )
    db_session.add(sibling)
    db_session.commit()
    return sibling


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


def add_registration(
    db_session,
    submission_records,
    authorization,
    *,
    author=None,
    portal=None,
    status="REGISTERED",
):
    author = author or submission_records.author
    portal = portal or submission_records.portal
    journal = db_session.get(Journal, portal.journal_id)
    assert journal is not None
    publisher = db_session.get(Publisher, journal.publisher_id)
    assert publisher is not None
    record = RegistrationTask(
        author_id=author.id,
        publisher_id=publisher.id,
        journal_id=journal.id,
        portal_id=portal.id,
        authorization_id=authorization.id,
        platform_code=portal.platform_code,
        task_status=status,
        idempotency_key=f"registration-{uuid4()}",
    )
    db_session.add(record)
    db_session.commit()
    return record


@pytest.mark.parametrize(
    ("scope", "status"),
    [
        ("author", "REGISTERED"),
        ("portal", "REGISTERED"),
        ("portal", "PENDING"),
    ],
)
def test_only_matching_completed_registration_satisfies_gate(
    db_session, operator, submission_records, grant_factory, scope, status
):
    authorization = grant(operator, submission_records, grant_factory)
    author = submission_records.author
    portal = submission_records.portal
    if scope == "author":
        author = Author(display_name="Other Registered Author", alternate_names=[])
        db_session.add(author)
        db_session.flush()
        authorization = grant_factory(
            user=operator,
            author=author,
            permissions=["account:register"],
        )
    elif scope == "portal":
        portal = submission_records.second_portal
    add_registration(
        db_session,
        submission_records,
        authorization,
        author=author,
        portal=portal,
        status=status,
    )

    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, operator, "create-wrong-registration").create_for_manuscript(
            submission_records.manuscript.id,
            create_payload(submission_records),
        )

    assert caught.value.code == "SUBMISSION_ACCOUNT_NOT_REGISTERED"
    assert db_session.scalar(select(func.count(Submission.id))) == 0


def test_unregistered_owner_http_denial_leaves_manuscript_unchanged(
    client, db_session, operator_context, operator, submission_records, grant_factory
):
    grant(operator, submission_records, grant_factory)

    response = client.post(
        f"/api/v1/manuscripts/{submission_records.manuscript.id}/submissions",
        json={
            "author_id": submission_records.author.id,
            "journal_id": submission_records.journal.id,
            "portal_id": submission_records.portal.id,
        },
    )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "SUBMISSION_ACCOUNT_NOT_REGISTERED"
    db_session.expire_all()
    assert db_session.get(Manuscript, submission_records.manuscript.id).status == "draft"
    assert db_session.scalar(select(func.count(Submission.id))) == 0
    listed = client.get(
        f"/api/v1/manuscripts/{submission_records.manuscript.id}/submissions"
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 0


def test_completed_standalone_registration_enables_target_through_public_apis(
    client,
    db_engine,
    db_session,
    operator_context,
    operator,
    submission_records,
    grant_factory,
):
    authorization = grant_factory(
        user=operator,
        author=submission_records.author,
        permissions=[
            "manuscript:read",
            "submission:read",
            "submission:manage",
            "account:register",
        ],
        valid_from=datetime.now(UTC) - timedelta(minutes=5),
        valid_to=datetime.now(UTC) + timedelta(hours=1),
    )
    submission_records.author.registration_password_ciphertext = encrypt_author_password(
        "Synthetic-Registration-Passphrase!"
    )
    registration_email = AuthorEmail(
        author_id=submission_records.author.id,
        email="author@example.test",
        normalized_email="author@example.test",
        purpose="registration",
        verification_status="unverified",
        authorization_status="unconfirmed",
    )
    submission_records.journal.platform_code = "TEST_PLATFORM"
    submission_records.portal.platform_code = "TEST_PLATFORM"
    submission_records.portal.adapter_code = "TEST_ADAPTER"
    db_session.add(registration_email)
    db_session.commit()

    registration = client.post(
        "/api/v1/registration/tasks",
        json={
            "author_id": submission_records.author.id,
            "publisher_id": submission_records.publisher.id,
            "journal_id": submission_records.journal.id,
            "authorization_id": authorization.id,
            "registration_email_id": registration_email.id,
            "confirm_registration_email": True,
            "platform_code": "TEST_PLATFORM",
            "idempotency_key": "standalone-registration-before-target",
        },
    )
    assert registration.status_code == 202, registration.text
    registration_id = registration.json()["id"]

    assert RegistrationWorker(db_engine, worker_id="worker-public-flow").run_once() is True
    db_session.expire_all()
    task = db_session.get(RegistrationTask, registration_id)
    assert task.task_status == "NEEDS_MANUAL_REVIEW"
    confirmed = client.post(
        f"/api/v1/registration/tasks/{registration_id}/manual-confirm",
        json={"evidence_ref": "controlled-manual-registration-evidence"},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["task_status"] == "REGISTERED"

    created = client.post(
        f"/api/v1/manuscripts/{submission_records.manuscript.id}/submissions",
        json={
            "author_id": submission_records.author.id,
            "journal_id": submission_records.journal.id,
            "portal_id": submission_records.portal.id,
        },
    )

    assert created.status_code == 201, created.text
    assert created.json()["status"] == "planned"
    assert created.json()["round_number"] == 1
    db_session.expire_all()
    assert db_session.scalar(select(func.count(JournalAccount.id))) == 0


def test_registration_on_equivalent_url_authorizes_target(
    db_session, operator, submission_records, grant_factory
):
    authorization = grant(operator, submission_records, grant_factory)
    sibling = add_sibling_portal(
        db_session, submission_records, "HTTPS://EDITORIALMANAGER.example/submit/"
    )
    add_registration(
        db_session, submission_records, authorization, portal=sibling
    )

    result = SubmissionService(
        db_session, operator, "create-equivalent-portal"
    ).create_for_manuscript(
        submission_records.manuscript.id,
        create_payload(submission_records),
    )

    assert result.status == "planned"


def test_verified_account_on_different_same_journal_url_does_not_authorize(
    db_session, operator, submission_records, grant_factory
):
    grant(operator, submission_records, grant_factory)
    sibling = add_sibling_portal(
        db_session, submission_records, "https://editorialmanager.example/other"
    )
    add_account(db_session, submission_records, portal=sibling)

    with pytest.raises(AppError) as caught:
        SubmissionService(
            db_session, operator, "create-other-url-account"
        ).create_for_manuscript(
            submission_records.manuscript.id, create_payload(submission_records)
        )

    assert caught.value.code == "SUBMISSION_ACCOUNT_NOT_REGISTERED"


def test_registration_on_different_same_journal_url_does_not_authorize(
    db_session, operator, submission_records, grant_factory
):
    authorization = grant(operator, submission_records, grant_factory)
    sibling = add_sibling_portal(
        db_session, submission_records, "https://editorialmanager.example/other"
    )
    add_registration(db_session, submission_records, authorization, portal=sibling)

    with pytest.raises(AppError) as caught:
        SubmissionService(
            db_session, operator, "create-other-url-registration"
        ).create_for_manuscript(
            submission_records.manuscript.id, create_payload(submission_records)
        )

    assert caught.value.code == "SUBMISSION_ACCOUNT_NOT_REGISTERED"
