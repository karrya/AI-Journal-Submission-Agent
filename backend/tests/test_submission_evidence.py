"""Controlled submission evidence storage, API access, and archive guards."""

import base64
import stat
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.core.errors import AppError
from app.models import Submission, SubmissionEvidence, SubmissionTask, utc_now
from app.schemas.submissions import (
    SubmissionCreate,
    SubmissionFileInput,
    SubmissionPrepare,
)
from app.services.manuscripts import ManuscriptService
from app.services.storage import StorageService
from app.services.submission_evidence import SubmissionEvidenceService
from app.services.submission_preparation import SubmissionPreparationService
from app.services.submissions import SubmissionService

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "/A8AAQUBAScY42YAAAAASUVORK5CYII="
)
MAX_EVIDENCE_SIZE = 10 * 1024 * 1024


def prepare_submission_task(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
):
    return SubmissionPreparationService(
        db_session, operator, "request-evidence-fixture"
    ).prepare(
        str(prepared_submission.id),
        SubmissionPrepare(
            manuscript_version_id=manuscript_version.id,
            journal_account_id=journal_account.id,
            idempotency_key="evidence-prepare-0001",
            declarations={"original_work": True},
            files=[
                SubmissionFileInput(
                    manuscript_file_id=manuscript_file.id,
                    purpose="main_document",
                )
            ],
        ),
    )


@pytest.fixture
def waiting_task(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
):
    task = prepare_submission_task(
        db_session,
        operator,
        prepared_submission,
        manuscript_version,
        manuscript_file,
        journal_account,
    )
    task.task_status = "AWAITING_CONFIRMATION"
    task.current_step = "FINAL_CONFIRMATION"
    db_session.commit()
    db_session.refresh(task)
    return task


@pytest.fixture
def evidence_record(db_session, prepared_submission, waiting_task, test_storage_root):
    record = SubmissionEvidenceService(
        db_session, storage=StorageService(test_storage_root)
    ).save(
        submission=prepared_submission,
        task=waiting_task,
        kind="before_final_submit",
        content_type="image/png",
        content=PNG_1X1,
    )
    db_session.commit()
    return record


@pytest.fixture
def other_submission(db_session, operator, prepared_submission, submission_records):
    return SubmissionService(db_session, operator, "request-other-submission").create_for_manuscript(
        submission_records.manuscript.id,
        SubmissionCreate(
            author_id=submission_records.author.id,
            journal_id=submission_records.second_journal.id,
            portal_id=submission_records.second_portal.id,
        ),
    )


def save_manual_evidence(db_session, submission, test_storage_root, **overrides):
    values = {
        "submission": submission,
        "task": None,
        "kind": "manual_receipt",
        "content_type": "image/png",
        "content": PNG_1X1,
    }
    values.update(overrides)
    return SubmissionEvidenceService(
        db_session, storage=StorageService(test_storage_root)
    ).save(**values)


def test_save_and_open_round_trip_uses_only_controlled_uuid_paths(
    db_session, prepared_submission, waiting_task, test_storage_root
):
    service = SubmissionEvidenceService(
        db_session, storage=StorageService(test_storage_root)
    )
    record = service.save(
        submission=prepared_submission,
        task=waiting_task,
        kind="before_final_submit",
        content_type="image/png",
        content=PNG_1X1,
    )
    db_session.commit()

    expected = Path("submissions") / str(prepared_submission.id) / "evidence" / f"{record.id}.png"
    assert record.storage_path == expected.as_posix()
    assert record.sha256 == __import__("hashlib").sha256(PNG_1X1).hexdigest()
    stored = test_storage_root / expected
    assert stored.read_bytes() == PNG_1X1
    assert stat.S_IMODE(stored.stat().st_mode) == 0o600
    opened, content = service.open(
        submission_id=str(prepared_submission.id), evidence_id=record.id
    )
    assert opened.id == record.id
    assert content == PNG_1X1


def test_json_and_utf8_text_evidence_round_trip(db_session, prepared_submission, test_storage_root):
    service = SubmissionEvidenceService(
        db_session, storage=StorageService(test_storage_root)
    )
    json_record = service.save(
        submission=prepared_submission,
        task=None,
        kind="receipt",
        content_type="application/json",
        content='{"receipt":"EM-123","nested":{"ok":true}}'.encode(),
    )
    text_record = service.save(
        submission=prepared_submission,
        task=None,
        kind="note",
        content_type="text/plain",
        content="投稿回执".encode("utf-8"),
    )
    db_session.commit()
    assert service.open(str(prepared_submission.id), json_record.id)[1].startswith(b"{")
    assert service.open(str(prepared_submission.id), text_record.id)[1].decode() == "投稿回执"


def test_manual_upload_and_scoped_download(
    client,
    db_session,
    operator_context,
    prepared_submission,
    test_storage_root,
):
    uploaded = client.post(
        f"/api/v1/submissions/{prepared_submission.id}/evidence",
        data={"kind": "manual_receipt"},
        files={"file": ("receipt.png", PNG_1X1, "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    body = uploaded.json()
    assert body["submission_id"] == str(prepared_submission.id)
    assert body["kind"] == "manual_receipt"
    assert body["content_type"] == "image/png"
    assert body["sha256"] == __import__("hashlib").sha256(PNG_1X1).hexdigest()
    assert "storage_path" not in body
    assert "evidence_metadata" not in body

    downloaded = client.get(
        f"/api/v1/submissions/{prepared_submission.id}/evidence/{body['id']}"
    )
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.content == PNG_1X1
    assert downloaded.headers["content-type"] == "image/png"
    assert downloaded.headers["x-content-type-options"] == "nosniff"
    assert downloaded.headers["cache-control"] == "no-store"
    record = db_session.get(SubmissionEvidence, body["id"])
    assert record is not None
    assert (test_storage_root / record.storage_path).read_bytes() == PNG_1X1


def test_evidence_routes_require_authentication(
    client, prepared_submission, evidence_record
):
    path = f"/api/v1/submissions/{prepared_submission.id}/evidence"
    assert client.post(
        path,
        data={"kind": "manual_receipt"},
        files={"file": ("receipt.png", PNG_1X1, "image/png")},
    ).status_code == 401
    assert client.get(f"{path}/{evidence_record.id}").status_code == 401


def test_evidence_upload_requires_csrf(client, operator_context, prepared_submission):
    client.headers.pop("X-CSRF-Token")
    response = client.post(
        f"/api/v1/submissions/{prepared_submission.id}/evidence",
        data={"kind": "manual_receipt"},
        files={"file": ("receipt.png", PNG_1X1, "image/png")},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "SECURITY_CHECK_FAILED"


def test_evidence_cannot_be_read_through_another_submission(
    client, operator_context, prepared_submission, evidence_record, other_submission
):
    response = client.get(
        f"/api/v1/submissions/{other_submission.id}/evidence/{evidence_record.id}"
    )
    assert response.status_code == 404
    assert response.json()["code"] == "RESOURCE_NOT_FOUND"


def test_cross_author_evidence_access_is_denied(
    client,
    db_session,
    operator_context,
    prepared_submission,
    evidence_record,
    submission_records,
    user_factory,
    auth_context_factory,
    grant_factory,
):
    from app.models import Author

    other_author = Author(display_name="Evidence Other Author", alternate_names=[])
    db_session.add(other_author)
    db_session.commit()
    other_user = user_factory("evidence-other", roles=("submission_operator",))
    now = utc_now()
    from datetime import timedelta
    grant_factory(
        user=other_user,
        author=other_author,
        permissions=["submission:read", "submission:manage"],
        valid_from=now - timedelta(minutes=1),
        valid_to=now + timedelta(hours=1),
    )
    auth_context_factory(other_user)
    response = client.get(
        f"/api/v1/submissions/{prepared_submission.id}/evidence/{evidence_record.id}"
    )
    assert response.status_code == 403
    assert response.json()["code"] == "PERMISSION_DENIED"


def test_evidence_hash_mismatch_is_not_served(
    db_session, prepared_submission, evidence_record, test_storage_root
):
    path = test_storage_root / evidence_record.storage_path
    path.write_bytes(PNG_1X1 + b"tampered")
    with pytest.raises(AppError) as caught:
        SubmissionEvidenceService(
            db_session, storage=StorageService(test_storage_root)
        ).open(str(prepared_submission.id), evidence_record.id)
    assert caught.value.status_code == 409
    assert caught.value.code == "EVIDENCE_INTEGRITY_ERROR"


def test_tampered_storage_path_is_never_opened(
    db_session, prepared_submission, evidence_record, test_storage_root
):
    outside = test_storage_root / "outside.png"
    outside.write_bytes(PNG_1X1)
    evidence_record.storage_path = "../outside.png"
    db_session.commit()
    with pytest.raises(AppError) as caught:
        SubmissionEvidenceService(
            db_session, storage=StorageService(test_storage_root)
        ).open(str(prepared_submission.id), evidence_record.id)
    assert caught.value.code == "EVIDENCE_INTEGRITY_ERROR"


def test_evidence_symlink_is_not_followed(
    db_session, prepared_submission, evidence_record, test_storage_root
):
    path = test_storage_root / evidence_record.storage_path
    replacement = test_storage_root / "replacement.png"
    replacement.write_bytes(PNG_1X1)
    path.unlink()
    path.symlink_to(replacement)
    with pytest.raises(AppError) as caught:
        SubmissionEvidenceService(
            db_session, storage=StorageService(test_storage_root)
        ).open(str(prepared_submission.id), evidence_record.id)
    assert caught.value.code == "EVIDENCE_INTEGRITY_ERROR"


@pytest.mark.parametrize(
    ("content_type", "content", "code"),
    [
        ("application/pdf", b"%PDF-1.4", "EVIDENCE_TYPE_INVALID"),
        ("image/jpeg", PNG_1X1, "EVIDENCE_TYPE_INVALID"),
        ("image/png", b"not a png", "EVIDENCE_CONTENT_INVALID"),
        ("application/json", b"{broken", "EVIDENCE_CONTENT_INVALID"),
        ("application/json", b'{"password":"secret"}', "EVIDENCE_CONTENT_INVALID"),
        ("application/json", b'{"nested":[{"Cookie":"secret"}]}', "EVIDENCE_CONTENT_INVALID"),
        ("application/json", b'{"access_token":"secret"}', "EVIDENCE_CONTENT_INVALID"),
        ("text/plain", b"\xff\xfe", "EVIDENCE_CONTENT_INVALID"),
        ("text/plain", b"", "EVIDENCE_SIZE_INVALID"),
        ("text/plain", b"x" * (MAX_EVIDENCE_SIZE + 1), "EVIDENCE_SIZE_INVALID"),
    ],
)
def test_save_rejects_unsafe_content_without_leaving_files(
    db_session,
    prepared_submission,
    test_storage_root,
    content_type,
    content,
    code,
):
    with pytest.raises(AppError) as caught:
        save_manual_evidence(
            db_session,
            prepared_submission,
            test_storage_root,
            content_type=content_type,
            content=content,
        )
    assert caught.value.status_code == 422
    assert caught.value.code == code
    assert db_session.scalar(select(func.count()).select_from(SubmissionEvidence)) == 0
    evidence_root = test_storage_root / "submissions"
    assert not evidence_root.exists() or not list(evidence_root.rglob("*.*"))


def test_manual_upload_empty_file_is_rejected_without_database_or_file(
    client, db_session, operator_context, prepared_submission, test_storage_root
):
    response = client.post(
        f"/api/v1/submissions/{prepared_submission.id}/evidence",
        data={"kind": "manual_receipt"},
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "EVIDENCE_SIZE_INVALID"
    assert db_session.scalar(select(func.count()).select_from(SubmissionEvidence)) == 0
    evidence_root = test_storage_root / "submissions"
    assert not evidence_root.exists() or not list(evidence_root.rglob("*.*"))


def test_database_failure_removes_new_evidence_file(
    db_session, prepared_submission, test_storage_root, monkeypatch
):
    service = SubmissionEvidenceService(
        db_session, storage=StorageService(test_storage_root)
    )

    def fail_flush(*args, **kwargs):
        raise RuntimeError("injected evidence flush failure")

    monkeypatch.setattr(db_session, "flush", fail_flush)
    with pytest.raises(RuntimeError, match="injected evidence flush failure"):
        service.save(
            submission=prepared_submission,
            task=None,
            kind="manual_receipt",
            content_type="image/png",
            content=PNG_1X1,
        )
    evidence_root = test_storage_root / "submissions"
    assert not evidence_root.exists() or not [
        path for path in evidence_root.rglob("*") if path.is_file()
    ]


def test_save_rejects_task_from_another_submission(
    db_session, prepared_submission, waiting_task, other_submission, test_storage_root
):
    with pytest.raises(AppError) as caught:
        save_manual_evidence(
            db_session,
            other_submission,
            test_storage_root,
            task=waiting_task,
        )
    assert caught.value.status_code == 422
    assert caught.value.code == "EVIDENCE_TASK_MISMATCH"


@pytest.mark.parametrize("identifier", ["../escape", "not-a-uuid", "AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA"])
def test_evidence_path_rejects_noncanonical_uuid(test_storage_root, identifier):
    storage = StorageService(test_storage_root)
    with pytest.raises(ValueError):
        storage.evidence_relative_path(identifier, str(uuid4()), "image/png")
    with pytest.raises(ValueError):
        storage.evidence_relative_path(str(uuid4()), identifier, "image/png")
    with pytest.raises(ValueError):
        storage.evidence_relative_path(str(uuid4()), str(uuid4()), "image/svg+xml")


def test_archive_rejected_while_task_waits_for_confirmation(
    db_session, operator, prepared_submission, submission_records, waiting_task
):
    with pytest.raises(AppError) as caught:
        ManuscriptService(db_session, operator, "request-archive").archive(
            submission_records.manuscript.id
        )
    assert caught.value.status_code == 409
    assert caught.value.code == "MANUSCRIPT_AUTOMATION_ACTIVE"
    db_session.expire_all()
    assert db_session.get(Submission, str(prepared_submission.id)) is not None
    assert db_session.get(SubmissionTask, waiting_task.id) is not None


def test_archive_rejects_unreconciled_failed_task(
    db_session, operator, submission_records, waiting_task
):
    waiting_task.task_status = "FAILED"
    waiting_task.last_external_action = "FINAL_SUBMIT"
    waiting_task.reconciled_at = None
    db_session.commit()
    db_session.refresh(waiting_task)
    assert waiting_task.active_scope == "BLOCKED"
    with pytest.raises(AppError) as caught:
        ManuscriptService(db_session, operator, "request-archive").archive(
            submission_records.manuscript.id
        )
    assert caught.value.code == "MANUSCRIPT_AUTOMATION_ACTIVE"


def test_archive_allows_reconciled_failed_task(
    db_session, operator, submission_records, waiting_task
):
    waiting_task.task_status = "FAILED"
    waiting_task.last_external_action = "FINAL_SUBMIT"
    waiting_task.reconciled_at = utc_now()
    db_session.commit()
    db_session.refresh(waiting_task)
    assert waiting_task.active_scope is None
    response = ManuscriptService(db_session, operator, "request-archive").archive(
        submission_records.manuscript.id
    )
    assert response.status == "archived"


def test_archive_api_blocks_active_task_without_deleting_evidence(
    client,
    db_session,
    operator_context,
    submission_records,
    waiting_task,
    evidence_record,
):
    response = client.post(f"/api/v1/manuscripts/{submission_records.manuscript.id}/archive")
    assert response.status_code == 409
    assert response.json()["code"] == "MANUSCRIPT_AUTOMATION_ACTIVE"
    db_session.expire_all()
    assert db_session.get(SubmissionEvidence, evidence_record.id) is not None
    assert db_session.get(SubmissionTask, waiting_task.id) is not None


def test_archived_submission_history_and_evidence_remain_readable(
    client,
    db_session,
    operator_context,
    prepared_submission,
    submission_records,
    test_storage_root,
):
    record = save_manual_evidence(db_session, prepared_submission, test_storage_root)
    db_session.commit()
    transitioned = client.post(
        f"/api/v1/submissions/{prepared_submission.id}/transitions",
        json={
            "target": "submitted",
            "note": "Manual receipt preserved",
            "submitted_at": "2026-11-21T08:00:00Z",
        },
    )
    assert transitioned.status_code == 200, transitioned.text
    archived = client.post(f"/api/v1/manuscripts/{submission_records.manuscript.id}/archive")
    assert archived.status_code == 200, archived.text
    assert archived.json()["status"] == "archived"

    detail = client.get(f"/api/v1/submissions/{prepared_submission.id}")
    history = client.get(f"/api/v1/submissions/{prepared_submission.id}/history")
    evidence = client.get(
        f"/api/v1/submissions/{prepared_submission.id}/evidence/{record.id}"
    )
    assert detail.status_code == history.status_code == evidence.status_code == 200
    assert history.json()["items"][-1]["to_status"] == "submitted"
    assert evidence.content == PNG_1X1
    assert db_session.get(SubmissionEvidence, record.id) is not None


def test_archived_submission_rejects_new_evidence_and_transitions(
    client,
    db_session,
    operator_context,
    prepared_submission,
    submission_records,
    test_storage_root,
):
    record = save_manual_evidence(db_session, prepared_submission, test_storage_root)
    db_session.commit()
    archived = client.post(f"/api/v1/manuscripts/{submission_records.manuscript.id}/archive")
    assert archived.status_code == 200, archived.text

    upload = client.post(
        f"/api/v1/submissions/{prepared_submission.id}/evidence",
        data={"kind": "late_receipt"},
        files={"file": ("late.png", PNG_1X1, "image/png")},
    )
    transition = client.post(
        f"/api/v1/submissions/{prepared_submission.id}/transitions",
        json={"target": "cancelled", "note": "Must remain read only"},
    )
    assert upload.status_code == transition.status_code == 409
    assert upload.json()["code"] == transition.json()["code"] == "INVALID_MANUSCRIPT_STATE"
    assert db_session.scalar(select(func.count()).select_from(SubmissionEvidence)) == 1
    assert db_session.get(SubmissionEvidence, record.id) is not None


def test_archive_requires_authentication_csrf_and_authorization(
    client,
    db_session,
    operator_context,
    submission_records,
    user_factory,
    auth_context_factory,
):
    path = f"/api/v1/manuscripts/{submission_records.manuscript.id}/archive"
    client.headers.pop("X-CSRF-Token")
    denied = client.post(path)
    assert denied.status_code == 403
    assert denied.json()["code"] == "SECURITY_CHECK_FAILED"
    client.headers["X-CSRF-Token"] = operator_context.csrf_token

    other = user_factory("archive-other", roles=("submission_operator",))
    auth_context_factory(other)
    forbidden = client.post(path)
    assert forbidden.status_code == 404
    assert forbidden.json()["code"] == "RESOURCE_NOT_FOUND"
