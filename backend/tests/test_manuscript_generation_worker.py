from types import SimpleNamespace
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models import ManuscriptDocument, ManuscriptDocumentRendition, ManuscriptGenerationJob, utc_now
from app.schemas.manuscript_pipeline import ConflictOfInterestContent
from app.workers.manuscript_worker import ManuscriptWorker
from test_manuscript_documents_api import create_document
from app.services.document_rendering import DocumentRenderer, RenderingError
from app.services.manuscript_model import ManuscriptModelError
from manuscript_pipeline_fakes import FakeDraftModel
from test_manuscript_import_review import reviewed_job as reviewed_job_fixture

reviewed_job = reviewed_job_fixture


@pytest.fixture
def committed_import(client, operator_context, reviewed_job):
    job = reviewed_job()
    response = client.post(f"/api/v1/manuscript-imports/{job.id}/confirm")
    assert response.status_code == 201, response.text
    data = response.json()
    return SimpleNamespace(**data, version_id=data["manuscript_version_id"])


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


def test_final_job_rejects_content_edited_after_approval(
    client, committed_import, db_session
):
    approved_content = ConflictOfInterestContent(
        title="COI",
        statement="The authors declare no competing interests.",
        confirmed_declaration="The authors declare no competing interests.",
    )
    document = create_document(db_session, committed_import, approved_content)
    approved = client.post(
        f"/api/v1/manuscript-documents/{document.id}/approve",
        json={"expected_version": 1, "expected_content_hash": document.content_hash},
    )
    assert approved.status_code == 202, approved.text
    final_job_id = approved.json()["id"]
    changed = ConflictOfInterestContent(
        title="COI", statement="[PENDING: changed declaration]"
    )
    edited = client.put(
        f"/api/v1/manuscript-documents/{document.id}",
        json={
            "content": changed.model_dump(mode="json"),
            "expected_version": 1,
            "expected_content_hash": document.content_hash,
        },
    )
    assert edited.status_code == 200, edited.text

    worker = ManuscriptWorker(db_session, model=FakeDraftModel())
    worker.generation.process(final_job_id)
    db_session.expire_all()
    final_job = db_session.get(ManuscriptGenerationJob, final_job_id)
    current = db_session.get(ManuscriptDocument, document.id)
    assert final_job.status == "FAILED"
    assert final_job.last_error_code == "DOCUMENT_VERSION_CONFLICT"
    assert current.status != "APPROVED"


def test_final_job_rejects_superseded_target_after_regeneration(
    client, committed_import, db_session
):
    content = ConflictOfInterestContent(
        title="COI",
        statement="The authors declare no competing interests.",
        confirmed_declaration="The authors declare no competing interests.",
    )
    document = create_document(db_session, committed_import, content)
    approved = client.post(
        f"/api/v1/manuscript-documents/{document.id}/approve",
        json={"expected_version": 1, "expected_content_hash": document.content_hash},
    )
    final_job_id = approved.json()["id"]
    regenerated = client.post(
        f"/api/v1/manuscript-documents/{document.id}/regenerate",
        json={"expected_version": 1, "expected_content_hash": document.content_hash},
    )
    assert regenerated.status_code == 202, regenerated.text

    worker = ManuscriptWorker(db_session, model=FakeDraftModel())
    worker.generation.process(final_job_id)
    db_session.expire_all()
    assert db_session.get(ManuscriptGenerationJob, final_job_id).status == "FAILED"
    assert db_session.get(ManuscriptDocument, document.id).status != "APPROVED"


def test_final_render_cancellation_does_not_publish_or_approve(
    client, committed_import, db_session
):
    content = ConflictOfInterestContent(
        title="COI",
        statement="The authors declare no competing interests.",
        confirmed_declaration="The authors declare no competing interests.",
    )
    document = create_document(db_session, committed_import, content)
    approved = client.post(
        f"/api/v1/manuscript-documents/{document.id}/approve",
        json={"expected_version": 1, "expected_content_hash": document.content_hash},
    )
    job_id = approved.json()["id"]
    renderer = DocumentRenderer()
    original_render = renderer.render

    def cancel_during_render(*args, **kwargs):
        job = db_session.get(ManuscriptGenerationJob, job_id)
        job.cancel_requested = True
        job.status = "CANCELLED"
        db_session.commit()
        return original_render(*args, **kwargs)

    renderer.render = cancel_during_render
    worker = ManuscriptWorker(db_session, model=FakeDraftModel(), renderer=renderer)
    worker.generation.process(job_id)
    db_session.expire_all()
    assert db_session.get(ManuscriptGenerationJob, job_id).status == "CANCELLED"
    assert db_session.get(ManuscriptDocument, document.id).status != "APPROVED"
    assert db_session.scalars(
        select(ManuscriptDocumentRendition).where(
            ManuscriptDocumentRendition.document_id == document.id,
            ManuscriptDocumentRendition.rendition_kind == "FINAL",
        )
    ).all() == []


def test_generation_stops_when_lease_is_owned_by_another_worker(
    client, committed_import, db_session
):
    content = ConflictOfInterestContent(
        title="COI",
        statement="The authors declare no competing interests.",
        confirmed_declaration="The authors declare no competing interests.",
    )
    document = create_document(db_session, committed_import, content)
    approved = client.post(
        f"/api/v1/manuscript-documents/{document.id}/approve",
        json={"expected_version": 1, "expected_content_hash": document.content_hash},
    )
    job_id = approved.json()["id"]
    job = db_session.get(ManuscriptGenerationJob, job_id)
    job.worker_id = "another-worker"
    job.status = "PROCESSING"
    job.lease_expires_at = utc_now() - timedelta(seconds=1)
    db_session.commit()

    worker = ManuscriptWorker(db_session, model=FakeDraftModel())
    worker.generation.process(job_id)
    db_session.expire_all()
    assert db_session.get(ManuscriptGenerationJob, job_id).worker_id == "another-worker"
    assert db_session.get(ManuscriptDocument, document.id).status != "APPROVED"


def test_model_rate_limit_during_initial_drafting_remains_retryable(
    committed_import, db_session
):
    class RateLimitedModel(FakeDraftModel):
        def draft_material(self, payload):
            raise ManuscriptModelError("MODEL_RATE_LIMIT", "limited", retryable=True)

    worker = ManuscriptWorker(db_session, model=RateLimitedModel())
    assert worker.claim_next() is True
    job = db_session.get(ManuscriptGenerationJob, committed_import.generation_job_id)
    assert job.status == "FAILED"
    assert job.last_error_code == "MODEL_RATE_LIMIT"
    assert job.retryable is True
