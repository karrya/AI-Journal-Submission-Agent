import io
import zipfile

import pytest

from app.core.config import get_settings
from app.models import ManuscriptImportJob


@pytest.fixture
def zip_bytes():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("folder/main.txt", "hello")
    return buffer.getvalue()


def upload_archive(client, owner, content, key="archive-import-0001", filename="source.zip"):
    return client.post(
        "/api/v1/manuscript-imports",
        data={"owner_author_id": owner.id, "idempotency_key": key},
        files={"archive": (filename, content, "application/zip")},
    )


def test_archive_upload_returns_async_job_and_reuses_idempotency(
    client, operator_context, owner_permissions, owner, zip_bytes
):
    response = upload_archive(client, owner, zip_bytes)
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "PENDING"
    assert response.json()["current_step"] == "UPLOADED"
    assert "staging" not in response.text

    repeat = upload_archive(client, owner, zip_bytes)
    assert repeat.status_code == 202, repeat.text
    assert repeat.json()["id"] == response.json()["id"]

    fetched = client.get(f"/api/v1/manuscript-imports/{response.json()['id']}")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["id"] == response.json()["id"]


def test_archive_upload_enforces_csrf_and_author_permission(
    client, operator_context, owner_permissions, owner, user_factory, auth_context_factory, zip_bytes
):
    denied = client.post(
        "/api/v1/manuscript-imports",
        data={"owner_author_id": owner.id, "idempotency_key": "archive-csrf-00001"},
        files={"archive": ("source.zip", zip_bytes, "application/zip")},
        headers={"X-CSRF-Token": "wrong"},
    )
    assert denied.status_code == 403

    other = user_factory("archive-unauthorized", roles=("submission_operator",))
    auth_context_factory(other)
    forbidden = upload_archive(client, owner, zip_bytes, key="archive-forbidden-01")
    assert forbidden.status_code in {403, 404}


def test_archive_upload_rejects_unknown_extension_and_oversize_content(
    client, operator_context, owner_permissions, owner, zip_bytes, monkeypatch
):
    unsupported = upload_archive(
        client, owner, b"not an archive", key="archive-invalid-001", filename="notes.txt"
    )
    assert unsupported.status_code == 422

    monkeypatch.setattr(get_settings(), "manuscript_archive_max_bytes", 16)
    oversized = upload_archive(client, owner, zip_bytes, key="archive-oversize-01")
    assert oversized.status_code == 413


def test_archive_job_cancel_and_retry_rules(
    client, operator_context, owner_permissions, owner, db_session, zip_bytes
):
    created = upload_archive(client, owner, zip_bytes, key="archive-actions-001")
    job_id = created.json()["id"]

    not_retryable = client.post(f"/api/v1/manuscript-imports/{job_id}/retry")
    assert not_retryable.status_code == 409

    job = db_session.get(ManuscriptImportJob, job_id)
    job.status = "FAILED"
    job.retryable = True
    job.last_error_code = "TEMPORARY"
    db_session.commit()
    retried = client.post(f"/api/v1/manuscript-imports/{job_id}/retry")
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "PENDING"

    cancelled = client.post(f"/api/v1/manuscript-imports/{job_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "CANCELLED"
