from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.errors import AppError
from app.models import (
    FileFamily,
    JournalAccount,
    JournalSubmissionPortal,
    ManuscriptFile,
    ManuscriptVersion,
    Submission,
    SubmissionFile,
)
from app.services.storage import StorageService


@pytest.fixture(autouse=True)
def enable_universal_ai(monkeypatch):
    monkeypatch.setenv("SUBMISSION_AI_AUTOMATION_ENABLED", "true")


def grant_start_permissions(grant_factory, operator, author):
    now = datetime.now(UTC)
    return grant_factory(
        user=operator,
        author=author,
        permissions=[
            "submission:read",
            "submission:manage",
            "submission:prepare",
            "credential:use",
        ],
        valid_from=now - timedelta(minutes=5),
        valid_to=now + timedelta(hours=1),
    )


def prepare_material(db_session, records, version_file_factory):
    version, file = version_file_factory(manuscript_id=records.manuscript.id)
    records.manuscript.current_version_id = version.id
    db_session.commit()
    return version, file


def start(db_session, operator, records, **overrides):
    from app.schemas.submissions import SubmissionStart
    from app.services.universal_submission_start import UniversalSubmissionStartService

    values = {
        "journal_id": records.journal.id,
        "idempotency_key": f"universal-{uuid4()}",
    }
    values.update(overrides)
    return UniversalSubmissionStartService(
        db_session, operator, "request-universal-start"
    ).start(records.manuscript.id, SubmissionStart(**values))


def assert_start_error(db_session, operator, records, code, **overrides):
    with pytest.raises(AppError) as caught:
        start(db_session, operator, records, **overrides)
    assert caught.value.code == code


def add_file(db_session, storage_root, records, version, *, filename, file_type="figure"):
    content = f"%PDF-1.4\n{filename}\n%%EOF\n".encode()
    family = FileFamily(
        manuscript_id=records.manuscript.id,
        author_id=records.author.id,
        file_type=file_type,
        display_name=filename,
    )
    db_session.add(family)
    db_session.flush()
    file_id = str(uuid4())
    storage = StorageService(storage_root)
    relative = storage.relative_path(
        records.author.id,
        records.manuscript.id,
        version.id,
        file_id,
        ".pdf",
    )
    destination = storage.resolve(relative)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)
    record = ManuscriptFile(
        id=file_id,
        file_family_id=family.id,
        manuscript_id=records.manuscript.id,
        manuscript_version_id=version.id,
        file_version=1,
        original_filename=filename,
        stored_filename=filename,
        storage_path=relative.as_posix(),
        mime_type="application/pdf",
        extension=".pdf",
        size_bytes=len(content),
        sha256=sha256(content).hexdigest(),
        scan_status="not_scanned",
        integrity_status="normal",
        status="active",
    )
    db_session.add(record)
    db_session.commit()
    return record


def test_start_creates_target_and_freezes_current_material(
    db_session,
    operator,
    submission_records,
    verified_submission_accounts,
    grant_factory,
    version_file_factory,
):
    grant_start_permissions(grant_factory, operator, submission_records.author)
    version, file = prepare_material(db_session, submission_records, version_file_factory)
    submission_records.journal.platform_code = "SCHOLARONE"
    submission_records.portal.platform_code = "SCHOLARONE"
    submission_records.portal.adapter_code = None
    submission_records.portal.adapter_support_status = None
    db_session.commit()

    task = start(db_session, operator, submission_records)

    assert task.adapter_code == "UNIVERSAL_AI"
    assert task.adapter_version == "1.0.0"
    assert task.manuscript_version_id == version.id
    assert task.journal_account_id == verified_submission_accounts[0].id
    assert task.declarations == {}
    assert task.metadata_snapshot["title"] == "Frozen study v1"
    assert task.authors_snapshot[0]["position"] == 1
    assert db_session.get(Submission, task.submission_id).status == "preparing"
    frozen = db_session.scalars(
        select(SubmissionFile).where(SubmissionFile.submission_task_id == task.id)
    ).all()
    assert [(item.manuscript_file_id, item.purpose) for item in frozen] == [
        (file.id, "main_manuscript")
    ]


def test_start_reuses_idempotent_task_and_rejects_changed_target(
    db_session,
    operator,
    submission_records,
    verified_submission_accounts,
    grant_factory,
    version_file_factory,
):
    grant_start_permissions(grant_factory, operator, submission_records.author)
    prepare_material(db_session, submission_records, version_file_factory)
    payload = {"idempotency_key": "universal-idempotency-0001"}

    first = start(db_session, operator, submission_records, **payload)
    second = start(db_session, operator, submission_records, **payload)

    assert second.id == first.id
    assert_start_error(
        db_session,
        operator,
        submission_records,
        "IDEMPOTENCY_CONFLICT",
        journal_id=submission_records.second_journal.id,
        **payload,
    )


def test_validate_version_rejects_another_manuscript(
    db_session, operator, submission_records
):
    from app.services.universal_submission_start import UniversalSubmissionStartService

    service = UniversalSubmissionStartService(db_session, operator, "request-version")
    version = SimpleNamespace(id=uuid4(), manuscript_id="another-manuscript")
    with pytest.raises(AppError) as caught:
        service._validate_version(submission_records.manuscript, version)
    assert caught.value.code == "VALIDATION_ERROR"


def test_missing_current_version_is_created_inside_service(
    db_session, operator, submission_records
):
    from app.services.universal_submission_start import UniversalSubmissionStartService

    service = UniversalSubmissionStartService(db_session, operator, "request-version")
    version = service._current_or_create_version(submission_records.manuscript)

    assert version.manuscript_id == submission_records.manuscript.id
    assert version.label == "AI submission snapshot"
    assert submission_records.manuscript.current_version_id == version.id


def test_start_requires_disambiguation_when_multiple_portals_have_no_account(
    db_session, operator, submission_records, grant_factory, version_file_factory
):
    grant_start_permissions(grant_factory, operator, submission_records.author)
    prepare_material(db_session, submission_records, version_file_factory)
    second = JournalSubmissionPortal(
        journal_id=submission_records.journal.id,
        original_url="https://editorialmanager.example/alternate",
        final_url="https://editorialmanager.example/alternate",
        redirect_chain=[],
        verification_status="VERIFIED",
        access_status="ACCESSIBLE",
        platform_code="SCHOLARONE",
        confidence=1.0,
        evidence_summary=[],
        normalized_host="editorialmanager.example",
        adapter_allowed_domains=["editorialmanager.example"],
        support_status="SUPPORTED",
    )
    db_session.add(second)
    db_session.commit()

    assert_start_error(
        db_session, operator, submission_records, "SUBMISSION_PORTAL_AMBIGUOUS"
    )


def test_start_requires_disambiguation_between_accounts(
    db_session,
    operator,
    submission_records,
    verified_submission_accounts,
    grant_factory,
    version_file_factory,
):
    grant_start_permissions(grant_factory, operator, submission_records.author)
    prepare_material(db_session, submission_records, version_file_factory)
    second = JournalAccount(
        author_id=submission_records.author.id,
        portal_id=submission_records.portal.id,
        login_name="second@example.test",
        normalized_login_name="second@example.test",
        credential_ref=str(uuid4()),
        status="active",
    )
    db_session.add(second)
    db_session.commit()

    assert_start_error(
        db_session, operator, submission_records, "SUBMISSION_ACCOUNT_AMBIGUOUS"
    )
    task = start(
        db_session,
        operator,
        submission_records,
        journal_account_id=verified_submission_accounts[0].id,
    )
    assert task.journal_account_id == verified_submission_accounts[0].id


def test_start_rejects_missing_account(
    db_session,
    operator,
    submission_records,
    verified_submission_accounts,
    grant_factory,
    version_file_factory,
):
    grant_start_permissions(grant_factory, operator, submission_records.author)
    prepare_material(db_session, submission_records, version_file_factory)
    for account in verified_submission_accounts:
        account.status = "revoked"
    db_session.commit()

    assert_start_error(
        db_session, operator, submission_records, "SUBMISSION_ACCOUNT_NOT_REGISTERED"
    )


def test_start_freezes_multiple_files_with_the_same_type(
    db_session,
    operator,
    submission_records,
    verified_submission_accounts,
    grant_factory,
    version_file_factory,
    test_storage_root,
):
    grant_start_permissions(grant_factory, operator, submission_records.author)
    version, main = prepare_material(db_session, submission_records, version_file_factory)
    first = add_file(
        db_session, test_storage_root, submission_records, version, filename="figure-1.pdf"
    )
    second = add_file(
        db_session, test_storage_root, submission_records, version, filename="figure-2.pdf"
    )

    task = start(db_session, operator, submission_records)
    frozen = db_session.scalars(
        select(SubmissionFile).where(SubmissionFile.submission_task_id == task.id)
    ).all()

    assert {item.manuscript_file_id for item in frozen} == {main.id, first.id, second.id}
    assert sum(item.purpose == "figure" for item in frozen) == 2


def test_start_rejects_active_file_with_failed_integrity(
    db_session,
    operator,
    submission_records,
    verified_submission_accounts,
    grant_factory,
    version_file_factory,
):
    grant_start_permissions(grant_factory, operator, submission_records.author)
    _, file = prepare_material(db_session, submission_records, version_file_factory)
    file.integrity_status = "hash_mismatch"
    db_session.commit()

    assert_start_error(
        db_session, operator, submission_records, "FILE_INTEGRITY_ERROR"
    )


def test_start_rejects_version_without_active_files(
    db_session,
    operator,
    submission_records,
    verified_submission_accounts,
    grant_factory,
):
    grant_start_permissions(grant_factory, operator, submission_records.author)
    version = ManuscriptVersion(
        manuscript_id=submission_records.manuscript.id,
        version_number=1,
        metadata_snapshot={"title": "No files"},
    )
    db_session.add(version)
    db_session.flush()
    submission_records.manuscript.current_version_id = version.id
    db_session.commit()

    assert_start_error(db_session, operator, submission_records, "VALIDATION_ERROR")
