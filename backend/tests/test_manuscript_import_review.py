import hashlib
import json
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models import (
    Author,
    Manuscript,
    ManuscriptGenerationJob,
    ManuscriptImportItem,
    ManuscriptImportJob,
    ManuscriptMetadataCandidate,
)
from app.services.files import FileService
from manuscript_pipeline_fixtures import make_complex_docx


def value_hash(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def create_author_candidate(db_session, job_id, item_id):
    value = "author@example.org"
    candidate = ManuscriptMetadataCandidate(
        job_id=job_id,
        item_id=item_id,
        entity_type="author",
        field_path="author.email",
        value_json=value,
        original_value_json=value,
        value_hash=value_hash(value),
        source_anchor={"key": "p1"},
        confidence=0.99,
    )
    db_session.add(candidate)
    db_session.commit()
    return candidate.id


@pytest.fixture
def reviewed_job(db_session, owner, owner_permissions, operator, tmp_path):
    def create(manuscript_id=None):
        job_id = str(uuid4())
        directory = tmp_path / job_id
        directory.mkdir()
        source = make_complex_docx(directory / "main.docx")
        job = ManuscriptImportJob(
            id=job_id,
            manuscript_id=manuscript_id,
            owner_author_id=owner.id,
            original_filename="source.zip",
            archive_sha256="b" * 64,
            staging_ref=str(directory),
            idempotency_key=f"review-{job_id}",
            status="AWAITING_REVIEW",
            current_step="REVIEW_REQUIRED",
            progress=100,
            review_summary={"requires_main_selection": False},
            created_by=operator.id,
        )
        db_session.add(job)
        db_session.flush()
        item = ManuscriptImportItem(
            id=str(uuid4()),
            job_id=job.id,
            member_name="main.docx",
            normalized_name="main.docx",
            normalized_name_hash=hashlib.sha256(b"main.docx").hexdigest(),
            display_name="main.docx",
            sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            size_bytes=source.stat().st_size,
            kind="MAIN_MANUSCRIPT",
            confidence=0.98,
            review_status="ACCEPTED",
            parser_ref=str(source),
            parsed_summary={},
        )
        db_session.add(item)
        db_session.flush()
        for field, value, status in (
            ("title", "Accepted title", "ACCEPTED"),
            ("abstract", "Accepted abstract", "ACCEPTED"),
            ("abstract", "Rejected abstract", "REJECTED"),
            ("keywords", ["synthetic"], "ACCEPTED"),
            ("article_type", "research", "ACCEPTED"),
            ("language", "en", "ACCEPTED"),
        ):
            db_session.add(
                ManuscriptMetadataCandidate(
                    job_id=job.id,
                    item_id=item.id,
                    entity_type="manuscript",
                    field_path=field,
                    value_json=value,
                    original_value_json=value,
                    value_hash=value_hash(value),
                    source_anchor={"key": "p1"},
                    confidence=0.95,
                    review_status=status,
                )
            )
        db_session.commit()
        return job

    return create


def test_review_and_confirm_create_manuscript_from_accepted_candidates(
    client, operator_context, reviewed_job, db_session
):
    job = reviewed_job()
    review = client.get(f"/api/v1/manuscript-imports/{job.id}/review")
    assert review.status_code == 200, review.text
    assert review.json()["requires_main_selection"] is False
    assert "staging_ref" not in review.text

    response = client.post(f"/api/v1/manuscript-imports/{job.id}/confirm")
    assert response.status_code == 201, response.text
    manuscript_id = response.json()["manuscript_id"]
    manuscript = client.get(f"/api/v1/manuscripts/{manuscript_id}").json()
    assert manuscript["title"] == "Accepted title"
    assert manuscript["abstract"] == "Accepted abstract"
    assert manuscript["abstract"] != "Rejected abstract"
    files = client.get(
        f"/api/v1/manuscripts/{manuscript_id}/versions/{manuscript['current_version_id']}/files"
    ).json()
    assert files["total"] == 1
    generation = db_session.scalar(
        select(ManuscriptGenerationJob).where(
            ManuscriptGenerationJob.manuscript_version_id == manuscript["current_version_id"]
        )
    )
    assert generation is not None

    repeated = client.post(f"/api/v1/manuscript-imports/{job.id}/confirm")
    assert repeated.status_code == 201
    assert repeated.json()["manuscript_id"] == manuscript_id


def test_candidate_edit_and_classification_review(client, operator_context, reviewed_job, db_session):
    job = reviewed_job()
    review = client.get(f"/api/v1/manuscript-imports/{job.id}/review").json()
    title = next(c for c in review["candidates"] if c["field_path"] == "title")
    edited = client.patch(
        f"/api/v1/manuscript-imports/{job.id}/candidates/{title['id']}",
        json={"value": "Accepted edited title", "review_status": "EDITED"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["value_json"] == "Accepted edited title"
    assert edited.json()["original_value_json"] == "Accepted title"

    item = review["items"][0]
    updated = client.patch(
        f"/api/v1/manuscript-imports/{job.id}/items/{item['id']}",
        json={"kind": "MAIN_MANUSCRIPT", "review_status": "ACCEPTED"},
    )
    assert updated.status_code == 200, updated.text


def test_confirm_requires_selected_main_and_csrf(client, operator_context, reviewed_job, db_session):
    job = reviewed_job()
    item = db_session.scalar(select(ManuscriptImportItem).where(ManuscriptImportItem.job_id == job.id))
    item.review_status = "PENDING"
    db_session.commit()
    blocked = client.post(f"/api/v1/manuscript-imports/{job.id}/confirm")
    assert blocked.status_code == 409

    item.review_status = "ACCEPTED"
    db_session.commit()
    denied = client.post(
        f"/api/v1/manuscript-imports/{job.id}/confirm",
        headers={"X-CSRF-Token": "wrong"},
    )
    assert denied.status_code == 403


def test_sensitive_candidates_are_not_returned(client, operator_context, reviewed_job, db_session):
    job = reviewed_job()
    sensitive = ManuscriptImportItem(
        job_id=job.id,
        member_name="credentials.txt",
        normalized_name="credentials.txt",
        normalized_name_hash=hashlib.sha256(b"credentials.txt").hexdigest(),
        display_name="credentials.txt",
        sha256="c" * 64,
        mime_type="text/plain",
        size_bytes=20,
        kind="SENSITIVE_CREDENTIAL",
        review_status="PENDING",
        sensitive=True,
        parsed_summary={},
    )
    db_session.add(sensitive)
    db_session.flush()
    db_session.add(
        ManuscriptMetadataCandidate(
            job_id=job.id,
            item_id=sensitive.id,
            entity_type="author",
            field_path="author.email",
            value_json="canary-password-981",
            original_value_json="canary-password-981",
            value_hash=value_hash("canary-password-981"),
            source_anchor={},
            confidence=1,
        )
    )
    db_session.commit()
    review = client.get(f"/api/v1/manuscript-imports/{job.id}/review")
    assert review.status_code == 200
    assert "canary-password-981" not in review.text
    assert "敏感" in review.text or "隔离" in review.text


def test_failed_file_registration_rolls_back_new_manuscript(
    client, operator_context, reviewed_job, db_session, monkeypatch
):
    job = reviewed_job()

    def fail_registration(self, **kwargs):
        raise RuntimeError("synthetic registration failure")

    monkeypatch.setattr(FileService, "register_staged_member", fail_registration)
    response = client.post(f"/api/v1/manuscript-imports/{job.id}/confirm")
    assert response.status_code == 500, response.text
    db_session.expire_all()
    assert db_session.scalar(select(Manuscript).where(Manuscript.title == "Accepted title")) is None


def test_existing_manuscript_confirm_creates_new_version(
    client, operator_context, reviewed_job, manuscript, db_session
):
    previous_version = manuscript.current_version_id
    job = reviewed_job(manuscript_id=manuscript.id)
    response = client.post(f"/api/v1/manuscript-imports/{job.id}/confirm")
    assert response.status_code == 201, response.text
    db_session.expire_all()
    updated = db_session.get(Manuscript, manuscript.id)
    assert updated.current_version_id != previous_version
    assert response.json()["manuscript_id"] == manuscript.id


def test_candidate_author_match_is_explicitly_editable(
    client, admin_context, reviewed_job, owner, db_session
):
    job = reviewed_job()
    review = client.get(f"/api/v1/manuscript-imports/{job.id}/review").json()
    item_id = review["items"][0]["id"]
    response = client.patch(
        f"/api/v1/manuscript-imports/{job.id}/candidates/{create_author_candidate(db_session, job.id, item_id)}",
        json={"matched_author_id": owner.id, "review_status": "ACCEPTED"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["matched_author_id"] == owner.id


def test_reviewed_author_match_is_committed_as_coauthor(
    client, operator_context, reviewed_job, owner, owner_permissions, operator, db_session, grant_factory
):
    matched = Author(display_name="Matched Coauthor", alternate_names=[])
    db_session.add(matched)
    db_session.commit()
    grant_factory(
        user=operator,
        author=matched,
        permissions=["author:profile:read"],
        valid_from=owner_permissions.valid_from,
        valid_to=owner_permissions.valid_to,
    )
    job = reviewed_job()
    review = client.get(f"/api/v1/manuscript-imports/{job.id}/review").json()
    item_id = review["items"][0]["id"]
    candidate_id = create_author_candidate(db_session, job.id, item_id)
    accepted = client.patch(
        f"/api/v1/manuscript-imports/{job.id}/candidates/{candidate_id}",
        json={"matched_author_id": matched.id, "review_status": "ACCEPTED"},
    )
    assert accepted.status_code == 200, accepted.text

    confirmed = client.post(f"/api/v1/manuscript-imports/{job.id}/confirm")
    assert confirmed.status_code == 201, confirmed.text
    manuscript = client.get(
        f"/api/v1/manuscripts/{confirmed.json()['manuscript_id']}"
    ).json()
    assert [author["author_id"] for author in manuscript["authors"]] == [owner.id, matched.id]
    assert manuscript["authors"][0]["is_corresponding"] is True
    assert manuscript["authors"][1]["is_corresponding"] is False


def test_reviewed_author_match_updates_existing_manuscript(
    client, operator_context, reviewed_job, manuscript, owner_permissions, operator, db_session, grant_factory
):
    matched = Author(display_name="Matched Existing Coauthor", alternate_names=[])
    db_session.add(matched)
    db_session.commit()
    grant_factory(
        user=operator,
        author=matched,
        permissions=["author:profile:read"],
        valid_from=owner_permissions.valid_from,
        valid_to=owner_permissions.valid_to,
    )
    job = reviewed_job(manuscript_id=manuscript.id)
    review = client.get(f"/api/v1/manuscript-imports/{job.id}/review").json()
    candidate_id = create_author_candidate(db_session, job.id, review["items"][0]["id"])
    accepted = client.patch(
        f"/api/v1/manuscript-imports/{job.id}/candidates/{candidate_id}",
        json={"matched_author_id": matched.id, "review_status": "ACCEPTED"},
    )
    assert accepted.status_code == 200, accepted.text

    confirmed = client.post(f"/api/v1/manuscript-imports/{job.id}/confirm")
    assert confirmed.status_code == 201, confirmed.text
    updated = client.get(f"/api/v1/manuscripts/{manuscript.id}").json()
    assert [author["author_id"] for author in updated["authors"]] == [
        manuscript.owner_author_id, matched.id
    ]
    version = client.get(
        f"/api/v1/manuscripts/{manuscript.id}/versions/{updated['current_version_id']}"
    ).json()
    assert [author["author_id"] for author in version["metadata_snapshot"]["authors"]] == [
        manuscript.owner_author_id, matched.id
    ]


def test_safe_candidate_from_sensitive_item_can_be_reviewed_but_unsafe_cannot(
    client, operator_context, reviewed_job, db_session
):
    job = reviewed_job()
    item_id = client.get(f"/api/v1/manuscript-imports/{job.id}/review").json()["items"][0]["id"]
    safe_id = create_author_candidate(db_session, job.id, item_id)
    sensitive_item = ManuscriptImportItem(
        job_id=job.id,
        member_name="credentials.txt",
        normalized_name="credentials.txt",
        normalized_name_hash=hashlib.sha256(b"credentials.txt").hexdigest(),
        display_name="credentials.txt",
        sha256="f" * 64,
        mime_type="text/plain",
        size_bytes=20,
        kind="SENSITIVE_CREDENTIAL",
        review_status="PENDING",
        sensitive=True,
        parsed_summary={},
    )
    db_session.add(sensitive_item)
    db_session.flush()
    safe_candidate = db_session.get(ManuscriptMetadataCandidate, safe_id)
    safe_candidate.item_id = sensitive_item.id
    safe_candidate.safe_for_review = True
    db_session.commit()

    accepted = client.patch(
        f"/api/v1/manuscript-imports/{job.id}/candidates/{safe_id}",
        json={"review_status": "ACCEPTED"},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["review_status"] == "ACCEPTED"

    rejected = client.patch(
        f"/api/v1/manuscript-imports/{job.id}/candidates/{safe_id}",
        json={"value": "password: canary-new-secret", "review_status": "EDITED"},
    )
    assert rejected.status_code == 422
    assert "canary-new-secret" not in rejected.text
    confirmed = client.post(f"/api/v1/manuscript-imports/{job.id}/confirm")
    assert confirmed.status_code == 201, confirmed.text
    assert "canary-new-secret" not in confirmed.text
    assert "canary-password-981" not in confirmed.text
