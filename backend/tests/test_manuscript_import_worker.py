import json
import zipfile

import pytest
from sqlalchemy import select

from app.models import ManuscriptImportItem, ManuscriptImportJob, ManuscriptMetadataCandidate, utc_now
from app.schemas.manuscript_pipeline import (
    ClassificationResult,
    ImportItemKind,
    MetadataExtractionResult,
)
from app.services.manuscript_model import ManuscriptModelError
from app.workers.manuscript_worker import ManuscriptWorker
from manuscript_pipeline_fixtures import make_pdf, make_text_docx


class FakeModel:
    def __init__(self, error=None, on_classify=None):
        self.error = error
        self.on_classify = on_classify
        self.seen_text = []

    def classify(self, payload):
        self.seen_text.append(payload.text)
        if self.error:
            raise self.error
        if self.on_classify:
            self.on_classify()
        main = "Abstract" in payload.text and "References" in payload.text
        return ClassificationResult(
            item_id=payload.document_id,
            kind=ImportItemKind.MAIN_MANUSCRIPT if main else ImportItemKind.AUTHOR_METADATA,
            confidence=0.96,
            source_anchor=payload.allowed_anchors[0],
        )

    def extract_metadata(self, payload):
        self.seen_text.append(" ".join(section.text for section in payload.sections))
        return MetadataExtractionResult(candidates=[])


@pytest.fixture
def import_job_factory(db_session, owner, owner_permissions, operator, tmp_path):
    def create(*, files, title="Study", sensitive=False, duplicate_pdf=False):
        job_id = str(__import__("uuid").uuid4())
        directory = tmp_path / job_id
        directory.mkdir()
        archive_path = directory / "source.archive"
        with zipfile.ZipFile(archive_path, "w") as archive:
            for index, name in enumerate(files):
                source = directory / f"member-{index}.docx"
                if name.endswith(".docx"):
                    if "notes" in name or "metadata" in name:
                        lines = ["作者：Test Author", "单位：Test University"]
                    else:
                        lines = [
                            f"{title} {index}",
                            "Abstract: sufficiently detailed synthetic abstract.",
                            "Keywords: synthetic; sensors",
                            "1 Introduction",
                            f"domain{index} method{index} " * 250
                            + "Synthetic manuscript body with distinct subject matter. ",
                            "References",
                            "[1] Synthetic reference.",
                        ]
                    if sensitive and ("notes" in name or "metadata" in name):
                        lines.append("邮箱信息：author@example.org  密码：canary-password-981")
                    make_text_docx(source, lines, title=f"{title} {index}")
                    archive.write(source, name)
                else:
                    archive.writestr(name, b"unknown binary")
                if duplicate_pdf and name.endswith(".docx"):
                    pdf = make_pdf(directory / f"member-{index}.pdf", [lines])
                    archive.write(pdf, name + ".pdf")
        job = ManuscriptImportJob(
            id=job_id,
            owner_author_id=owner.id,
            original_filename="source.zip",
            archive_sha256="a" * 64,
            staging_ref=str(directory),
            idempotency_key=f"worker-{job_id}",
            status="PENDING",
            current_step="UPLOADED",
            progress=0,
            available_at=utc_now(),
            created_by=operator.id,
        )
        db_session.add(job)
        db_session.commit()
        return job

    return create


def items_for(db_session, job_id):
    return db_session.query(ManuscriptImportItem).filter_by(job_id=job_id).all()


def test_similar_archives_do_not_depend_on_sample_names(db_session, import_job_factory):
    first = import_job_factory(files=["random-a.docx", "notes.docx"], title="Study A")
    second = import_job_factory(files=["nested/unknown.bin", "x.docx"], title="Study B")
    model = FakeModel()
    worker = ManuscriptWorker(db_session, model=model)

    worker.process_import(first.id)
    worker.process_import(second.id)

    assert db_session.get(ManuscriptImportJob, first.id).status == "AWAITING_REVIEW"
    assert db_session.get(ManuscriptImportJob, second.id).status == "AWAITING_REVIEW"
    assert any(item.kind == "MAIN_MANUSCRIPT" for item in items_for(db_session, first.id))
    assert any(item.kind == "AUTHOR_METADATA" for item in items_for(db_session, first.id))


def test_ambiguous_main_manuscript_requires_review(db_session, import_job_factory):
    job = import_job_factory(files=["a.docx", "b.docx"])
    ManuscriptWorker(db_session, model=FakeModel()).process_import(job.id)

    items = items_for(db_session, job.id)
    assert sum(item.kind == ImportItemKind.MAIN_MANUSCRIPT for item in items) == 0
    assert job.review_summary["requires_main_selection"] is True


def test_sensitive_mixed_metadata_never_reaches_model(db_session, import_job_factory):
    job = import_job_factory(files=["main.docx", "metadata.docx"], sensitive=True)
    model = FakeModel()
    ManuscriptWorker(db_session, model=model).process_import(job.id)

    sensitive = next(item for item in items_for(db_session, job.id) if item.sensitive)
    assert sensitive.kind == ImportItemKind.SENSITIVE_CREDENTIAL
    assert all("canary-password-981" not in text for text in model.seen_text)
    email = db_session.scalar(
        select(ManuscriptMetadataCandidate).where(
            ManuscriptMetadataCandidate.item_id == sensitive.id,
            ManuscriptMetadataCandidate.field_path == "author.email",
        )
    )
    assert email is not None
    assert email.value_json == "author@example.org"


def test_docx_pdf_duplicate_group_and_checkpoint_restart(db_session, import_job_factory):
    job = import_job_factory(files=["main.docx"], duplicate_pdf=True)
    worker = ManuscriptWorker(db_session, model=FakeModel())
    worker.process_import(job.id)
    worker.process_import(job.id)

    items = items_for(db_session, job.id)
    assert len(items) == 2
    assert len({item.duplicate_group for item in items}) == 1
    assert items[0].duplicate_group is not None
    assert job.review_summary["requires_main_selection"] is False
    assert sum(item.kind == ImportItemKind.MAIN_MANUSCRIPT for item in items) == 1
    main = next(item for item in items if item.kind == ImportItemKind.MAIN_MANUSCRIPT)
    assert main.mime_type.endswith("wordprocessingml.document")


def test_cancel_and_retryable_model_failure(db_session, import_job_factory):
    cancelled = import_job_factory(files=["main.docx"])
    cancelled.status = "CANCELLED"
    cancelled.cancel_requested = True
    db_session.commit()
    ManuscriptWorker(db_session, model=FakeModel()).process_import(cancelled.id)
    assert items_for(db_session, cancelled.id) == []

    failed = import_job_factory(files=["main.docx"])
    error = ManuscriptModelError("MODEL_RATE_LIMIT", "limited", retryable=True)
    ManuscriptWorker(db_session, model=FakeModel(error)).process_import(failed.id)
    db_session.refresh(failed)
    assert failed.status == "FAILED"
    assert failed.retryable is True

    failed.status = "PENDING"
    db_session.commit()
    ManuscriptWorker(db_session, model=FakeModel()).process_import(failed.id)
    assert failed.status == "AWAITING_REVIEW"


def test_sensitive_title_is_not_stored_in_public_item_summary(db_session, import_job_factory):
    job = import_job_factory(
        files=["metadata.docx"], title="Password: canary-title", sensitive=True
    )
    ManuscriptWorker(db_session, model=FakeModel()).process_import(job.id)
    item = items_for(db_session, job.id)[0]
    assert item.sensitive is True
    assert "canary-title" not in json.dumps(item.parsed_summary)
    candidates = db_session.scalars(
        select(ManuscriptMetadataCandidate).where(ManuscriptMetadataCandidate.item_id == item.id)
    ).all()
    assert "canary-title" not in json.dumps([
        (candidate.value_json, candidate.original_value_json) for candidate in candidates
    ])


def test_cancellation_during_model_call_is_not_overwritten(db_session, import_job_factory):
    job = import_job_factory(files=["main.docx"])

    def cancel_during_model():
        job.status = "CANCELLED"
        job.cancel_requested = True
        db_session.commit()

    model = FakeModel(on_classify=cancel_during_model)
    ManuscriptWorker(db_session, model=model).process_import(job.id)
    db_session.refresh(job)
    assert job.status == "CANCELLED"
    assert job.current_step == "CANCELLED"


def test_claim_next_sets_lease_and_processes_job(db_session, import_job_factory):
    job = import_job_factory(files=["main.docx"])
    worker = ManuscriptWorker(db_session, model=FakeModel(), worker_id="test-worker")

    assert worker.claim_next() is True
    assert job.status == "AWAITING_REVIEW"
    assert job.attempt_count == 1
    assert job.worker_id is None
    assert job.lease_expires_at is None
    assert worker.claim_next() is False
