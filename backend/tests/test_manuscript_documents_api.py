import hashlib
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models import (
    Author,
    FileFamily,
    Manuscript,
    ManuscriptAuthor,
    ManuscriptDocument,
    ManuscriptDocumentRendition,
    ManuscriptFile,
    ManuscriptGenerationJob,
    ManuscriptImportItem,
    ManuscriptImportJob,
    ManuscriptMetadataCandidate,
    ManuscriptVersion,
    OperationLog,
    utc_now,
)
from app.schemas.manuscript_pipeline import (
    ConflictOfInterestContent,
    EthicsContent,
    ManuscriptContent,
)
from app.workers.manuscript_worker import ManuscriptWorker
from manuscript_pipeline_fakes import FakeDraftModel
from test_manuscript_import_review import reviewed_job as reviewed_job_fixture

reviewed_job = reviewed_job_fixture


def content_hash(content):
    return hashlib.sha256(
        json.dumps(content, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


@pytest.fixture
def committed_import(client, operator_context, reviewed_job):
    job = reviewed_job()
    response = client.post(f"/api/v1/manuscript-imports/{job.id}/confirm")
    assert response.status_code == 201, response.text
    data = response.json()
    return SimpleNamespace(
        job_id=data["job_id"],
        manuscript_id=data["manuscript_id"],
        version_id=data["manuscript_version_id"],
        generation_job_id=data["generation_job_id"],
    )


def run_workers(db_session):
    db_session.expire_all()
    worker = ManuscriptWorker(db_session, model=FakeDraftModel(), worker_id="test-generation")
    for _ in range(20):
        if not worker.claim_next():
            return
    raise AssertionError("worker did not become idle")


def create_document(db_session, committed, content):
    values = content.model_dump(mode="json")
    document = ManuscriptDocument(
        id=str(uuid4()),
        manuscript_id=committed.manuscript_id,
        manuscript_version_id=committed.version_id,
        document_type=content.document_type.value,
        logical_version=1,
        content=values,
        content_hash=content_hash(values),
        template_version="generic-v1",
        source_hash="d" * 64,
        status="READY",
        validation_issues=[],
        created_at=utc_now(),
    )
    db_session.add(document)
    db_session.commit()
    return document


def test_generates_only_supported_documents_and_renditions(
    client, operator_context, committed_import, db_session
):
    response = client.post(
        f"/api/v1/manuscripts/{committed_import.manuscript_id}/versions/{committed_import.version_id}/documents/generate",
        json={"idempotency_key": "generate-eight-docs-01"},
    )
    assert response.status_code == 202, response.text
    assert response.json()["id"] == committed_import.generation_job_id
    repeat = client.post(
        f"/api/v1/manuscripts/{committed_import.manuscript_id}/versions/{committed_import.version_id}/documents/generate",
        json={"idempotency_key": "generate-eight-docs-01"},
    )
    assert repeat.json()["id"] == response.json()["id"]
    generation = client.get(f"/api/v1/manuscript-generation-jobs/{response.json()['id']}")
    assert generation.status_code == 200, generation.text
    assert generation.json()["documents_url"] == response.json()["documents_url"]

    run_workers(db_session)
    documents = client.get(response.json()["documents_url"])
    assert documents.status_code == 200, documents.text
    assert len(documents.json()["items"]) == 4
    assert sum(len(item["renditions"]) for item in documents.json()["items"]) == 4, documents.text
    assert {
        rendition["format"]
        for item in documents.json()["items"] for rendition in item["renditions"]
    } == {"DOCX"}
    assert "canary-password-981" not in documents.text


def test_hard_delete_removes_database_graph_but_preserves_storage_and_audit(
    client, operator_context, committed_import, db_session, test_storage_root
):
    run_workers(db_session)
    manuscript_id = committed_import.manuscript_id
    version_id = committed_import.version_id
    import_job_id = committed_import.job_id
    manuscript_record = db_session.get(Manuscript, manuscript_id)
    assert manuscript_record is not None
    owner_id = manuscript_record.owner_author_id
    rendition_ids = list(db_session.scalars(
        select(ManuscriptDocumentRendition.id)
        .join(ManuscriptDocument, ManuscriptDocument.id == ManuscriptDocumentRendition.document_id)
        .where(ManuscriptDocument.manuscript_id == manuscript_id)
    ).all())
    assert rendition_ids
    physical_paths = [
        test_storage_root / record.storage_path
        for record in db_session.scalars(
            select(ManuscriptFile).where(ManuscriptFile.manuscript_id == manuscript_id)
        ).all()
    ]
    assert physical_paths

    response = client.delete(f"/api/v1/manuscripts/{manuscript_id}")

    assert response.status_code == 204, response.text
    db_session.rollback()
    db_session.expire_all()
    assert db_session.get(Manuscript, manuscript_id) is None
    assert db_session.get(ManuscriptVersion, version_id) is None
    assert db_session.get(ManuscriptImportJob, import_job_id) is None
    for model in (
        ManuscriptAuthor, ManuscriptDocument, ManuscriptFile, ManuscriptGenerationJob,
    ):
        assert db_session.scalars(
            select(model).where(model.manuscript_id == manuscript_id)
        ).all() == []
    for model in (ManuscriptImportItem, ManuscriptMetadataCandidate):
        assert db_session.scalars(select(model).where(model.job_id == import_job_id)).all() == []
    assert all(db_session.get(ManuscriptDocumentRendition, rendition_id) is None for rendition_id in rendition_ids)
    assert db_session.scalars(
        select(FileFamily).where(FileFamily.manuscript_id == manuscript_id)
    ).all() == []
    assert db_session.get(Author, owner_id) is not None
    assert db_session.scalar(
        select(OperationLog).where(
            OperationLog.target_type == "manuscript",
            OperationLog.target_id == manuscript_id,
            OperationLog.action == "manuscript.delete",
        )
    ) is not None
    assert all(path.is_file() for path in physical_paths)
    assert client.get(f"/api/v1/manuscripts/{manuscript_id}").status_code == 404


def test_hard_delete_rejects_active_generation_without_removing_records(
    client, operator_context, committed_import, db_session
):
    response = client.delete(f"/api/v1/manuscripts/{committed_import.manuscript_id}")

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "MANUSCRIPT_TASKS_ACTIVE"
    assert db_session.get(Manuscript, committed_import.manuscript_id) is not None
    assert db_session.get(ManuscriptGenerationJob, committed_import.generation_job_id) is not None


def test_pending_approval_is_rejected(client, operator_context, committed_import, db_session):
    content = ConflictOfInterestContent(
        title="COI", statement="[PENDING: declaration]"
    )
    document = create_document(db_session, committed_import, content)
    response = client.post(
        f"/api/v1/manuscript-documents/{document.id}/approve",
        json={"expected_version": 1, "expected_content_hash": document.content_hash},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "DOCUMENT_NOT_READY"


def test_regenerate_invalidates_stale_approval_and_approved_updates_create_child(
    client, operator_context, committed_import, db_session
):
    content = ConflictOfInterestContent(
        title="COI",
        statement="The authors declare no competing interests.",
        confirmed_declaration="The authors declare no competing interests.",
    )
    document = create_document(db_session, committed_import, content)

    regenerated = client.post(
        f"/api/v1/manuscript-documents/{document.id}/regenerate",
        json={"expected_version": 1, "expected_content_hash": document.content_hash},
    )
    assert regenerated.status_code == 202, regenerated.text
    stale = client.post(
        f"/api/v1/manuscript-documents/{document.id}/approve",
        json={"expected_version": 1, "expected_content_hash": document.content_hash},
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "DOCUMENT_VERSION_CONFLICT"
    history = client.get(regenerated.json()["documents_url"], params={"include_history": True})
    assert history.status_code == 200, history.text
    assert [item["logical_version"] for item in history.json()["items"]] == [1, 2]

    child_id = regenerated.json()["target_document_id"]
    child = db_session.get(ManuscriptDocument, child_id)
    approved = client.post(
        f"/api/v1/manuscript-documents/{child_id}/approve",
        json={"expected_version": 2, "expected_content_hash": child.content_hash},
    )
    assert approved.status_code == 202, approved.text
    run_workers(db_session)
    db_session.expire_all()
    child = db_session.get(ManuscriptDocument, child_id)
    assert child.status == "APPROVED"
    assert len(child.renditions) == 2 if hasattr(child, "renditions") else True

    approved_hash = child.content_hash
    updated = client.put(
        f"/api/v1/manuscript-documents/{child_id}",
        json={
            "content": child.content,
            "expected_version": 2,
            "expected_content_hash": child.content_hash,
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["logical_version"] == 3
    assert updated.json()["status"] == "DRAFT"
    db_session.expire_all()
    assert db_session.get(ManuscriptDocument, child_id).content_hash == approved_hash


def test_explicit_not_applicable_can_be_approved_and_downloaded(
    client, operator_context, committed_import, db_session
):
    content = EthicsContent(
        title="Ethics",
        statement="Not applicable, as explicitly confirmed by the authors.",
        not_applicable=True,
    )
    document = create_document(db_session, committed_import, content)
    approved = client.post(
        f"/api/v1/manuscript-documents/{document.id}/approve",
        json={"expected_version": 1, "expected_content_hash": document.content_hash},
    )
    assert approved.status_code == 202, approved.text
    run_workers(db_session)
    response = client.get(f"/api/v1/manuscript-documents/{document.id}")
    assert response.json()["status"] == "APPROVED"
    for rendition in response.json()["renditions"]:
        downloaded = client.get(f"/api/v1/files/{rendition['file_id']}/download")
        assert downloaded.status_code == 200
        assert downloaded.content


def test_document_access_requires_author_permission(
    client, operator_context, committed_import, db_session, user_factory, auth_context_factory
):
    content = ConflictOfInterestContent(
        title="COI",
        statement="The authors declare no competing interests.",
        confirmed_declaration="The authors declare no competing interests.",
    )
    document = create_document(db_session, committed_import, content)
    other = user_factory("document-unauthorized", roles=("submission_operator",))
    auth_context_factory(other)
    response = client.get(f"/api/v1/manuscript-documents/{document.id}")
    assert response.status_code in {403, 404}


def test_generation_cancellation_prevents_processing(
    client, operator_context, committed_import, db_session
):
    response = client.post(
        f"/api/v1/manuscript-generation-jobs/{committed_import.generation_job_id}/cancel"
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "CANCELLED"
    run_workers(db_session)
    documents = client.get(response.json()["documents_url"])
    assert documents.json()["items"] == []


def create_victim_file(db_session, committed_import):
    victim_owner = Author(display_name="Victim Owner", alternate_names=[])
    db_session.add(victim_owner)
    db_session.flush()
    victim = Manuscript(
        internal_number=f"VICTIM-{uuid4().hex}",
        owner_author_id=victim_owner.id,
        title="Victim manuscript",
        abstract="Victim abstract",
        keywords=[],
        article_type="research",
        language="en",
    )
    db_session.add(victim)
    db_session.flush()
    version = ManuscriptVersion(
        manuscript_id=victim.id,
        version_number=1,
        metadata_snapshot={"title": "Victim manuscript", "authors": []},
    )
    db_session.add(version)
    db_session.flush()
    victim.current_version_id = version.id
    db_session.flush()
    family = FileFamily(
        author_id=victim_owner.id,
        manuscript_id=victim.id,
        file_type="main_manuscript",
        display_name="Victim main",
    )
    db_session.add(family)
    db_session.flush()
    file_id = str(uuid4())
    record = ManuscriptFile(
        id=file_id,
        file_family_id=family.id,
        manuscript_id=victim.id,
        manuscript_version_id=version.id,
        file_version=1,
        original_filename="victim.docx",
        stored_filename="victim.docx",
        storage_path=f"tests/{file_id}.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        extension=".docx",
        size_bytes=1,
        sha256="e" * 64,
        scan_status="not_scanned",
        integrity_status="normal",
        status="active",
        uploaded_by=None,
    )
    db_session.add(record)
    db_session.commit()
    return victim, version, record


def test_document_list_rejects_cross_manuscript_version(
    client, operator_context, committed_import, db_session
):
    victim, victim_version, _ = create_victim_file(db_session, committed_import)
    victim_document = create_document(
        db_session,
        SimpleNamespace(manuscript_id=victim.id, version_id=victim_version.id),
        ConflictOfInterestContent(
            title="Victim COI",
            statement="victim-content-marker",
            confirmed_declaration="victim-content-marker",
        ),
    )
    response = client.get(
        f"/api/v1/manuscripts/{committed_import.manuscript_id}/versions/{victim_version.id}/documents"
    )
    assert response.status_code in {403, 404}
    assert "victim-content-marker" not in response.text
    assert victim_document.id not in response.text


def test_main_source_update_rejects_other_manuscript_file(
    client, operator_context, committed_import, db_session
):
    _, _, victim_file = create_victim_file(db_session, committed_import)
    content = ManuscriptContent(
        title="Own manuscript",
        source_file_id=uuid4(),
        language="en",
    )
    document = create_document(db_session, committed_import, content)
    values = document.content
    values["source_file_id"] = victim_file.id
    response = client.put(
        f"/api/v1/manuscript-documents/{document.id}",
        json={
            "content": values,
            "expected_version": 1,
            "expected_content_hash": document.content_hash,
        },
    )
    assert response.status_code in {403, 404, 422}
    db_session.expire_all()
    assert db_session.get(ManuscriptDocument, document.id).content["source_file_id"] != victim_file.id
