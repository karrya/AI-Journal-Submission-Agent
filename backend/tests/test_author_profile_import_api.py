import shutil
import subprocess

import pytest
from sqlalchemy import func, select

from app.models import Author, OperationLog
from app.services.manuscript_model import ManuscriptModelClient
from manuscript_pipeline_fixtures import make_text_docx
from test_author_profile_parser import PASSWORD, SAMPLE

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOC_MIME = "application/msword"


def test_docx_parse_returns_no_store_draft_without_database_writes(
    client, admin_context, db_session, tmp_path, caplog
):
    source = make_text_docx(tmp_path / "author.docx", SAMPLE.splitlines())
    before_authors = db_session.scalar(select(func.count(Author.id)))
    before_logs = db_session.scalar(select(func.count(OperationLog.id)))
    with source.open("rb") as stream:
        response = client.post(
            "/api/v1/author-profile-imports/parse",
            files={"file": ("author.docx", stream, DOCX_MIME)},
        )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["draft"]["display_name"] == "韩某"
    assert db_session.scalar(select(func.count(Author.id))) == before_authors
    assert db_session.scalar(select(func.count(OperationLog.id))) == before_logs
    assert PASSWORD not in caplog.text
    assert "storage_path" not in response.text


def test_parse_requires_csrf(client, admin_context, tmp_path):
    source = make_text_docx(tmp_path / "author.docx", ["姓名：韩某"])
    client.headers["X-CSRF-Token"] = "wrong"
    with source.open("rb") as stream:
        denied = client.post(
            "/api/v1/author-profile-imports/parse",
            files={"file": ("author.docx", stream, DOCX_MIME)},
        )
    assert denied.status_code == 403


def test_parse_rejects_docx_spoofed_as_legacy_doc(client, admin_context, tmp_path):
    source = make_text_docx(tmp_path / "author.docx", ["姓名：韩某"])
    with source.open("rb") as stream:
        response = client.post(
            "/api/v1/author-profile-imports/parse",
            files={"file": ("author.doc", stream, DOC_MIME)},
        )
    assert response.status_code == 415
    assert response.json()["code"] == "UNSUPPORTED_FILE_TYPE"


def test_create_parse_requires_admin(client, operator_context, tmp_path):
    source = make_text_docx(tmp_path / "author.docx", ["姓名：韩某"])
    with source.open("rb") as stream:
        response = client.post(
            "/api/v1/author-profile-imports/parse",
            files={"file": ("author.docx", stream, DOCX_MIME)},
        )
    assert response.status_code == 403


def test_edit_parse_requires_author_access(
    client, operator_context, author, tmp_path
):
    source = make_text_docx(tmp_path / "author.docx", ["姓名：韩某"])
    with source.open("rb") as stream:
        response = client.post(
            "/api/v1/author-profile-imports/parse",
            data={"author_id": author.id},
            files={"file": ("author.docx", stream, DOCX_MIME)},
        )
    assert response.status_code == 404


def test_parse_never_calls_external_model(
    client, admin_context, tmp_path, monkeypatch
):
    def reject_external_model(*args, **kwargs):
        raise AssertionError("external model must not be constructed")

    monkeypatch.setattr(ManuscriptModelClient, "__init__", reject_external_model)
    source = make_text_docx(tmp_path / "author.docx", SAMPLE.splitlines())
    with source.open("rb") as stream:
        response = client.post(
            "/api/v1/author-profile-imports/parse",
            files={"file": ("author.docx", stream, DOCX_MIME)},
        )
    assert response.status_code == 200, response.text


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice is not installed")
def test_legacy_doc_parse_uses_controlled_conversion(
    client, admin_context, tmp_path
):
    source = make_text_docx(tmp_path / "legacy-source.docx", SAMPLE.splitlines())
    output = tmp_path / "legacy"
    output.mkdir()
    subprocess.run(
        [
            "soffice",
            "--headless",
            "--norestore",
            f"-env:UserInstallation={(tmp_path / 'lo-profile').as_uri()}",
            "--convert-to",
            "doc",
            "--outdir",
            str(output),
            str(source),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    legacy = output / "legacy-source.doc"
    with legacy.open("rb") as stream:
        response = client.post(
            "/api/v1/author-profile-imports/parse",
            files={"file": ("author.doc", stream, DOC_MIME)},
        )
    assert response.status_code == 200, response.text
    assert response.json()["draft"]["display_name"] == "韩某"
    assert response.json()["draft"]["registration_password"] == PASSWORD
