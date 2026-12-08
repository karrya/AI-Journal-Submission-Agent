from uuid import uuid4

from sqlalchemy import select

from app.models import (
    FileFamily,
    ManuscriptDocument,
    ManuscriptDocumentRendition,
    ManuscriptFile,
)
from app.schemas.manuscript_pipeline import DocumentType
from app.services.files import FileService
from app.services.manuscript_documents import content_hash
from app.services.storage import StorageService
from test_manuscript_documents_api import (
    committed_import as committed_import_fixture,
    run_workers,
)
from test_manuscript_import_review import reviewed_job as reviewed_job_fixture

committed_import = committed_import_fixture
reviewed_job = reviewed_job_fixture


def test_cleanup_deletes_duplicate_generated_documents_and_disk_files_only(
    committed_import, db_session, operator
):
    run_workers(db_session)
    storage = StorageService()
    original = db_session.scalar(
        select(ManuscriptDocument).where(
            ManuscriptDocument.manuscript_version_id == committed_import.version_id,
            ManuscriptDocument.document_type == DocumentType.HIGHLIGHTS.value,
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
    original_path = storage.resolve(original_file.storage_path)
    uploaded_main = db_session.scalar(
        select(ManuscriptFile)
        .join(FileFamily, FileFamily.id == ManuscriptFile.file_family_id)
        .where(
            ManuscriptFile.manuscript_version_id == committed_import.version_id,
            FileFamily.file_type == "main_manuscript",
        )
    )
    assert uploaded_main is not None
    uploaded_main_path = storage.resolve(uploaded_main.storage_path)

    intermediate = ManuscriptDocument(
        id=str(uuid4()),
        manuscript_id=original.manuscript_id,
        manuscript_version_id=original.manuscript_version_id,
        document_type=original.document_type,
        logical_version=original.logical_version + 1,
        content=original.content,
        content_hash=content_hash(original.content),
        template_version=original.template_version,
        source_hash=original.source_hash,
        status="SUPERSEDED",
        validation_issues=[],
        parent_id=original.id,
        created_by=original.created_by,
    )
    db_session.add(intermediate)
    db_session.flush()
    latest = ManuscriptDocument(
        id=str(uuid4()),
        manuscript_id=original.manuscript_id,
        manuscript_version_id=original.manuscript_version_id,
        document_type=original.document_type,
        logical_version=original.logical_version + 2,
        content=original.content,
        content_hash=content_hash(original.content),
        template_version=original.template_version,
        source_hash=original.source_hash,
        status="READY",
        validation_issues=[],
        parent_id=intermediate.id,
        created_by=original.created_by,
    )
    db_session.add(latest)
    db_session.flush()
    latest_file = FileService(db_session, operator, "duplicate-cleanup-test").register_staged_member(
        manuscript_id=latest.manuscript_id,
        version_id=latest.manuscript_version_id,
        source_path=original_path,
        filename="highlights-draft.docx",
        declared_mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        file_type="highlights",
        display_name="highlights-draft.docx",
    )
    latest_rendition = ManuscriptDocumentRendition(
        document_id=latest.id,
        file_id=latest_file.id,
        format="DOCX",
        rendition_kind="DRAFT",
        is_current=True,
        renderer_version="python-docx-1.2.0",
        sha256=latest_file.sha256,
    )
    db_session.add(latest_rendition)
    db_session.commit()
    latest_path = storage.resolve(latest_file.storage_path)

    from app.services.generated_document_cleanup import cleanup_generated_documents

    preview = cleanup_generated_documents(db_session, storage, apply=False)
    assert preview.documents >= 1
    assert preview.files >= 1
    assert preview.families >= 1
    assert db_session.get(ManuscriptDocument, original.id) is not None
    assert original_path.is_file()

    result = cleanup_generated_documents(db_session, storage, apply=True)
    db_session.commit()
    for path in result.paths:
        storage.remove(path)

    remaining_documents = db_session.scalars(
        select(ManuscriptDocument).where(
            ManuscriptDocument.manuscript_version_id == committed_import.version_id,
            ManuscriptDocument.document_type == DocumentType.HIGHLIGHTS.value,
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
    assert [document.id for document in remaining_documents] == [latest.id]
    assert [record.id for record in remaining_files] == [latest_file.id]
    assert db_session.get(ManuscriptDocumentRendition, original_rendition.id) is None
    assert db_session.get(ManuscriptDocumentRendition, latest_rendition.id) is not None
    assert not original_path.exists()
    assert latest_path.is_file()
    assert uploaded_main_path.is_file()
