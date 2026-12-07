from types import SimpleNamespace

import pytest

from app.models import ManuscriptDocument, ManuscriptGenerationJob, utc_now
from app.services.document_rendering import DocumentRenderer, RenderingError
from app.workers.manuscript_worker import ManuscriptWorker
from manuscript_pipeline_fakes import FakeDraftModel
from test_manuscript_import_review import reviewed_job as reviewed_job_fixture

reviewed_job = reviewed_job_fixture


@pytest.fixture
def committed_import(client, operator_context, reviewed_job):
    job = reviewed_job()
    response = client.post(f"/api/v1/manuscript-imports/{job.id}/confirm")
    assert response.status_code == 201, response.text
    return SimpleNamespace(**response.json())


def test_renderer_failure_retries_only_missing_renditions(
    client, committed_import, db_session, monkeypatch
):
    original = DocumentRenderer._run_libreoffice
    calls = 0

    def fail_once(self, docx_path, output_dir, profile):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RenderingError("temporary renderer failure")
        return original(self, docx_path, output_dir, profile)

    monkeypatch.setattr(DocumentRenderer, "_run_libreoffice", fail_once)
    worker = ManuscriptWorker(db_session, model=FakeDraftModel())
    assert worker.claim_next() is True
    job = db_session.get(ManuscriptGenerationJob, committed_import.generation_job_id)
    assert job.status == "FAILED"
    assert job.retryable is True

    job.status = "PENDING"
    job.available_at = utc_now()
    db_session.commit()
    worker = ManuscriptWorker(db_session, model=FakeDraftModel())
    for _ in range(20):
        if not worker.claim_next():
            break
    db_session.expire_all()
    assert db_session.get(ManuscriptGenerationJob, job.id).status == "COMPLETED"
    documents = db_session.query(ManuscriptDocument).filter_by(
        manuscript_version_id=committed_import.manuscript_version_id
    ).all()
    assert len(documents) == 8
