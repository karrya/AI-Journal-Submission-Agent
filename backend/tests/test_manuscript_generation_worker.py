import hashlib
from types import SimpleNamespace
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models import (
    Author,
    AuthorInstitution,
    FileFamily,
    Institution,
    Manuscript,
    ManuscriptDocument,
    ManuscriptDocumentRendition,
    ManuscriptFile,
    ManuscriptGenerationJob,
    ManuscriptImportItem,
    utc_now,
)
from app.schemas.manuscript_pipeline import ConflictOfInterestContent
from app.services.manuscript_generation import ManuscriptGenerationService
from app.workers.manuscript_worker import ManuscriptWorker
from test_manuscript_documents_api import create_document
from app.services.document_rendering import DocumentRenderer, RenderingError
from app.services.manuscript_model import ManuscriptModelError
from app.services.storage import StorageService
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


def test_generation_context_uses_manuscript_language_affiliation(
    committed_import, db_session
):
    job = db_session.get(ManuscriptGenerationJob, committed_import.generation_job_id)
    manuscript = db_session.get(Manuscript, job.manuscript_id)
    manuscript.language = "en"
    owner = db_session.get(Author, manuscript.owner_author_id)
    owner.affiliation_zh = "中文单位"
    owner.affiliation_en = "English affiliation"
    db_session.commit()
    service = ManuscriptGenerationService(db_session)
    context = service._context(job)
    assert context.authors[0].affiliation == "English affiliation"


def test_generation_context_ignores_soft_deleted_legacy_affiliation(
    committed_import, db_session
):
    job = db_session.get(ManuscriptGenerationJob, committed_import.generation_job_id)
    manuscript = db_session.get(Manuscript, job.manuscript_id)
    owner = db_session.get(Author, manuscript.owner_author_id)
    owner.affiliation_zh = None
    owner.affiliation_en = None
    db_session.query(AuthorInstitution).filter_by(author_id=owner.id).delete()
    institution = Institution(
        name="Deleted Institution", normalized_name="deleted institution"
    )
    db_session.add(institution)
    db_session.flush()
    db_session.add(
        AuthorInstitution(
            author_id=owner.id,
            institution_id=institution.id,
            is_current=True,
            deleted_at=utc_now(),
        )
    )
    db_session.commit()
    service = ManuscriptGenerationService(db_session)
    context = service._context(job)
    assert context.authors[0].affiliation == ""


def test_renderer_failure_retries_only_missing_renditions(
    client, committed_import, db_session, monkeypatch
):
    original = DocumentRenderer.render
    calls = 0

    def fail_once(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RenderingError("temporary renderer failure")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(DocumentRenderer, "render", fail_once)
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
    assert len(documents) == 7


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


def test_declaration_policy_uses_metadata_and_explicit_not_applicable_choices():
    from app.services.manuscript_generation import required_document_types

    context = SimpleNamespace(
        manuscript=SimpleNamespace(
            conflict_of_interest_statement="No competing interests.",
            author_contributions="A: Writing.",
            ethics_statement=None,
        ),
        credit_assignments=[],
        ethics_not_applicable=True,
        permission_not_applicable=True,
        permission_statement=None,
        permission_entries=[],
    )

    assert required_document_types(context, set()) == [
        "MANUSCRIPT", "TITLE_PAGE", "ANONYMOUS", "COVER_LETTER", "DECLARATION",
        "CONFLICT_OF_INTEREST", "AUTHOR_CONTRIBUTION", "ETHICS", "PERMISSION",
        "HIGHLIGHTS", "GRAPHICAL_ABSTRACT",
    ]


def test_generation_reports_current_document_type_during_drafting_and_rendering(
    committed_import, db_session
):
    job_id = committed_import.generation_job_id
    draft_steps = []
    render_steps = []

    class RecordingModel(FakeDraftModel):
        def draft_material(self, payload):
            draft_steps.append(
                (payload.document_type.value, db_session.get(ManuscriptGenerationJob, job_id).current_step)
            )
            return super().draft_material(payload)

    renderer = DocumentRenderer()
    original_render = renderer.render

    def record_render(document, *args, **kwargs):
        render_steps.append(
            (document.document_type, db_session.get(ManuscriptGenerationJob, job_id).current_step)
        )
        return original_render(document, *args, **kwargs)

    renderer.render = record_render
    worker = ManuscriptWorker(db_session, model=RecordingModel(), renderer=renderer)

    assert worker.claim_next() is True

    assert draft_steps == [
        ("COVER_LETTER", "DRAFTING_COVER_LETTER"),
        ("HIGHLIGHTS", "DRAFTING_HIGHLIGHTS"),
        ("GRAPHICAL_ABSTRACT", "DRAFTING_GRAPHICAL_ABSTRACT"),
    ]
    assert len(render_steps) == 7
    assert all(
        step == f"RENDERING_{document_type}" for document_type, step in render_steps
    )


def test_regeneration_reuses_family_and_deletes_previous_generated_file(
    client, committed_import, db_session
):
    worker = ManuscriptWorker(db_session, model=FakeDraftModel())
    assert worker.claim_next() is True
    original = db_session.scalar(
        select(ManuscriptDocument).where(
            ManuscriptDocument.manuscript_version_id == committed_import.version_id,
            ManuscriptDocument.document_type == "HIGHLIGHTS",
        )
    )
    assert original is not None
    original_rendition = db_session.scalar(
        select(ManuscriptDocumentRendition).where(
            ManuscriptDocumentRendition.document_id == original.id,
            ManuscriptDocumentRendition.format == "DOCX",
        )
    )
    assert original_rendition is not None
    original_file = db_session.get(ManuscriptFile, original_rendition.file_id)
    assert original_file is not None
    storage = StorageService()
    original_path = storage.resolve(original_file.storage_path)
    content = dict(original.content)
    content["items"] = ["Updated finding one", "Updated finding two", "Updated finding three"]
    updated = client.put(
        f"/api/v1/manuscript-documents/{original.id}",
        json={
            "content": content,
            "expected_version": original.logical_version,
            "expected_content_hash": original.content_hash,
        },
    )
    assert updated.status_code == 200, updated.text
    db_session.rollback()
    worker.generation.process(updated.json()["generation_job_id"])
    queued = client.post(
        f"/api/v1/manuscript-documents/{updated.json()['id']}/regenerate",
        json={
            "expected_version": updated.json()["logical_version"],
            "expected_content_hash": updated.json()["content_hash"],
        },
    )
    assert queued.status_code == 202, queued.text
    latest_id = queued.json()["target_document_id"]
    db_session.rollback()

    worker.generation.process(queued.json()["id"])

    generation = db_session.get(ManuscriptGenerationJob, queued.json()["id"])
    latest_document = db_session.get(ManuscriptDocument, latest_id)
    assert generation.status == "COMPLETED", (
        generation.last_error_code,
        generation.current_step,
        latest_document.validation_issues,
        [
            (job.id, job.target_document_id, job.status)
            for job in db_session.scalars(select(ManuscriptGenerationJob)).all()
        ],
    )
    latest_file = db_session.get(ManuscriptFile, original_file.id)
    remaining_documents = db_session.scalars(
        select(ManuscriptDocument).where(
            ManuscriptDocument.manuscript_version_id == committed_import.version_id,
            ManuscriptDocument.document_type == "HIGHLIGHTS",
        )
    ).all()
    remaining_files = db_session.scalars(
        select(ManuscriptFile)
        .join(FileFamily, FileFamily.id == ManuscriptFile.file_family_id)
        .where(
            ManuscriptFile.manuscript_version_id == committed_import.version_id,
            FileFamily.file_type == "highlights",
        )
    ).all()
    assert [document.id for document in remaining_documents] == [latest_id]
    assert len(remaining_files) == 1
    assert remaining_files[0].file_family_id == original_file.file_family_id
    assert latest_file is None
    assert not original_path.exists()
    assert storage.resolve(remaining_files[0].storage_path).is_file()


def test_highlights_draft_receives_anchor_text_sections(committed_import, db_session):
    captured = {}

    class SectionRecordingModel(FakeDraftModel):
        def draft_material(self, payload):
            if payload.document_type.value == "HIGHLIGHTS":
                captured["payload"] = payload
            return super().draft_material(payload)

    worker = ManuscriptWorker(db_session, model=SectionRecordingModel())
    assert worker.claim_next() is True

    payload = captured["payload"]
    assert payload.sections
    assert {section.anchor for section in payload.sections} == set(payload.allowed_anchors)
    assert all(section.text.strip() for section in payload.sections)
    assert any("Synthetic" in section.text for section in payload.sections)


def test_generation_includes_accepted_declaration_materials_from_archive(
    client, operator_context, reviewed_job, db_session
):
    job = reviewed_job()
    main = db_session.scalar(
        select(ManuscriptImportItem).where(
            ManuscriptImportItem.job_id == job.id,
            ManuscriptImportItem.kind == "MAIN_MANUSCRIPT",
        )
    )
    assert main is not None
    for kind in (
        "CONFLICT_OF_INTEREST", "AUTHOR_CONTRIBUTION", "ETHICS_STATEMENT", "PERMISSION",
    ):
        filename = f"{kind.lower()}.docx"
        db_session.add(ManuscriptImportItem(
            id=str(uuid4()),
            job_id=job.id,
            member_name=filename,
            normalized_name=filename,
            normalized_name_hash=hashlib.sha256(filename.encode()).hexdigest(),
            display_name=filename,
            sha256=main.sha256,
            mime_type=main.mime_type,
            size_bytes=main.size_bytes,
            kind=kind,
            confidence=0.99,
            review_status="ACCEPTED",
            parser_ref=main.parser_ref,
            parsed_summary={},
        ))
    db_session.commit()
    confirmed = client.post(f"/api/v1/manuscript-imports/{job.id}/confirm")
    assert confirmed.status_code == 201, confirmed.text

    worker = ManuscriptWorker(db_session, model=FakeDraftModel())
    for _ in range(20):
        if not worker.claim_next():
            break

    documents = db_session.query(ManuscriptDocument).filter_by(
        manuscript_version_id=confirmed.json()["manuscript_version_id"]
    ).all()
    assert {document.document_type for document in documents} == {
        "MANUSCRIPT", "TITLE_PAGE", "ANONYMOUS", "COVER_LETTER", "DECLARATION",
        "CONFLICT_OF_INTEREST", "AUTHOR_CONTRIBUTION", "ETHICS", "PERMISSION",
        "HIGHLIGHTS", "GRAPHICAL_ABSTRACT",
    }
