import io
import json
import zipfile
from pathlib import Path

from docx import Document
from pypdf import PdfReader

from app.models import ManuscriptFile, OperationLog
from app.schemas.manuscript_pipeline import ClassificationResult, ImportItemKind, MetadataExtractionResult
from app.services.document_rendering import package_metrics
from app.services.storage import StorageService
from app.workers.manuscript_worker import ManuscriptWorker
from manuscript_pipeline_fakes import FakeDraftModel
from manuscript_pipeline_fixtures import make_complex_docx, make_pdf, make_text_docx


class CombinedFakeModel(FakeDraftModel):
    def classify(self, payload):
        main = "Abstract" in payload.text and "References" in payload.text
        return ClassificationResult(
            item_id=payload.document_id,
            kind=ImportItemKind.MAIN_MANUSCRIPT if main else ImportItemKind.AUTHOR_METADATA,
            confidence=1.0,
            source_anchor=payload.allowed_anchors[0],
        )

    def extract_metadata(self, payload):
        return MetadataExtractionResult(candidates=[])


def archive_bytes(source_dir: Path, main: Path, metadata: Path, pdf: Path | None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.write(main, "varying-folder/paper.docx")
        if pdf:
            archive.write(pdf, "varying-folder/rendition.pdf")
        archive.write(metadata, "nested/different-author-file.docx")
    return buffer.getvalue()


def upload(client, owner, content, key):
    return client.post(
        "/api/v1/manuscript-imports",
        data={"owner_author_id": owner.id, "idempotency_key": key},
        files={"archive": ("arbitrary-name.zip", content, "application/zip")},
    )


def review_for(client, job_id):
    response = client.get(f"/api/v1/manuscript-imports/{job_id}/review")
    assert response.status_code == 200, response.text
    return response.json()


def accept_candidate(client, job_id, candidate):
    response = client.patch(
        f"/api/v1/manuscript-imports/{job_id}/candidates/{candidate['id']}",
        json={"review_status": "ACCEPTED"},
    )
    assert response.status_code == 200, response.text


def test_archive_to_sixteen_renditions_with_secret_isolation_and_ooxml_preservation(
    client, operator_context, owner, owner_permissions, db_session, tmp_path
):
    source = make_complex_docx(tmp_path / "source.docx")
    document = Document(source)
    lines = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables:
        for row in table.rows:
            lines.extend(cell.text for cell in row.cells)
    pdf = make_pdf(tmp_path / "same-content.pdf", [lines[index:index + 30] for index in range(0, len(lines), 30)])
    metadata = make_text_docx(
        tmp_path / "metadata.docx",
        ["作者：Test Author", "单位：Test University", "邮箱信息：author@example.org  密码：canary-password-981"],
    )
    created = upload(client, owner, archive_bytes(tmp_path, source, metadata, pdf), "full-acceptance-001")
    assert created.status_code == 202, created.text
    job_id = created.json()["id"]
    worker = ManuscriptWorker(db_session, model=CombinedFakeModel())
    assert worker.claim_next() is True

    review = review_for(client, job_id)
    assert review["requires_main_selection"] is False
    assert review["sensitive_message"]
    assert "canary-password-981" not in json.dumps(review)
    main_item = next(item for item in review["items"] if item["kind"] == "MAIN_MANUSCRIPT")
    selected = client.patch(
        f"/api/v1/manuscript-imports/{job_id}/items/{main_item['id']}",
        json={"kind": "MAIN_MANUSCRIPT", "review_status": "ACCEPTED"},
    )
    assert selected.status_code == 200, selected.text
    for field in ("title", "abstract", "keywords"):
        candidates = [
            candidate for candidate in review["candidates"]
            if candidate["field_path"] == field and candidate["item_id"] == main_item["id"]
        ]
        assert candidates, field
        accept_candidate(client, job_id, candidates[0])
    emails = [
        candidate for candidate in review["candidates"] if candidate["field_path"] == "author.email"
    ]
    assert emails, json.dumps(review["candidates"], ensure_ascii=False)
    email = emails[0]
    assert email["value_json"] == "author@example.org"

    confirmed = client.post(f"/api/v1/manuscript-imports/{job_id}/confirm")
    assert confirmed.status_code == 201, confirmed.text
    worker = ManuscriptWorker(db_session, model=CombinedFakeModel())
    for _ in range(20):
        if not worker.claim_next():
            break
    documents = client.get(
        f"/api/v1/manuscripts/{confirmed.json()['manuscript_id']}/versions/{confirmed.json()['manuscript_version_id']}/documents"
    )
    assert documents.status_code == 200, documents.text
    assert len(documents.json()["items"]) == 8
    assert sum(len(item["renditions"]) for item in documents.json()["items"]) == 16
    assert "canary-password-981" not in documents.text

    main_document = next(item for item in documents.json()["items"] if item["document_type"] == "MANUSCRIPT")
    docx_rendition = next(item for item in main_document["renditions"] if item["format"] == "DOCX")
    record = db_session.get(ManuscriptFile, docx_rendition["file_id"])
    generated = StorageService().resolve(record.storage_path)
    assert package_metrics(generated)["tables"] == package_metrics(source)["tables"]
    assert package_metrics(generated)["images"] == package_metrics(source)["images"]
    assert package_metrics(generated)["equations"] == package_metrics(source)["equations"]
    assert "canary-password-981" not in Document(generated).element.xml
    pdf_rendition = next(item for item in main_document["renditions"] if item["format"] == "PDF")
    pdf_record = db_session.get(ManuscriptFile, pdf_rendition["file_id"])
    pdf_text = " ".join(
        page.extract_text() or "" for page in PdfReader(StorageService().resolve(pdf_record.storage_path)).pages
    )
    assert "canary-password-981" not in pdf_text
    assert "canary-password-981" not in json.dumps([
        log.after_summary for log in db_session.query(OperationLog).all()
    ])


def test_multiple_main_candidates_require_explicit_selection(
    client, operator_context, owner, owner_permissions, db_session, tmp_path
):
    sources = []
    for index in range(3):
        lines = [
            f"Different study {index}",
            "Abstract: distinct abstract",
            "Keywords: distinct",
            "1 Introduction",
            f"unique-domain-{index} " * 300,
            "References",
            "[1] Reference",
        ]
        sources.append(make_text_docx(tmp_path / f"study-{index}.docx", lines))
    metadata_a = make_text_docx(tmp_path / "metadata-a.docx", ["作者：Author A", "单位：University A"])
    metadata_b = make_text_docx(tmp_path / "metadata-b.docx", ["作者：Author B", "单位：University B"])
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for index, source in enumerate(sources):
            archive.write(source, f"changed/{index}/renamed.docx")
        archive.write(metadata_a, "authors/a.docx")
        archive.write(metadata_b, "authors/b.docx")
    created = upload(client, owner, buffer.getvalue(), "ambiguous-acceptance-001")
    job_id = created.json()["id"]
    ManuscriptWorker(db_session, model=CombinedFakeModel()).process_import(job_id)

    review = review_for(client, job_id)
    assert review["requires_main_selection"] is True
    assert not any(item["kind"] == "MAIN_MANUSCRIPT" for item in review["items"])
    chosen = review["items"][1]
    response = client.patch(
        f"/api/v1/manuscript-imports/{job_id}/items/{chosen['id']}",
        json={"kind": "MAIN_MANUSCRIPT", "review_status": "ACCEPTED"},
    )
    assert response.status_code == 200, response.text
    updated = review_for(client, job_id)
    assert sum(
        item["kind"] == "MAIN_MANUSCRIPT" and item["review_status"] == "ACCEPTED"
        for item in updated["items"]
    ) == 1
