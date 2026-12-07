import shutil
import subprocess

import pytest

import app.services.document_extraction as extraction
from app.services.document_extraction import (
    compare_documents,
    parse_document,
    redact_credentials,
)
from manuscript_pipeline_fixtures import make_complex_docx, make_pdf, make_text_docx

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF_MIME = "application/pdf"


def test_docx_preserves_structure_and_source_anchors(tmp_path):
    source = make_complex_docx(tmp_path / "complex.docx")
    parsed = parse_document(source, DOCX_MIME)
    assert parsed.title == "Synthetic sensing study"
    assert parsed.table_count == 2
    assert parsed.image_count == 1
    assert parsed.equation_count == 1
    assert parsed.section_named("Abstract").anchor.paragraph_start == 2
    assert parsed.section_named("1 Introduction").anchor.paragraph_start == 5


def test_redaction_removes_unicode_labeled_secrets_and_private_keys(tmp_path):
    source = make_text_docx(
        tmp_path / "metadata.docx",
        [
            "作者：Test Author",
            "邮箱信息：author@example.org  密码：canary-password-981",
            "Password : canary-password-two",
            "Authorization: Bearer canary-token",
            "-----BEGIN PRIVATE KEY-----\ncanary-private\n-----END PRIVATE KEY-----",
        ],
    )
    parsed = parse_document(source, DOCX_MIME)
    redacted = redact_credentials(parsed)
    for canary in (
        "canary-password-981",
        "canary-password-two",
        "canary-token",
        "canary-private",
    ):
        assert canary not in redacted.model_text
        assert canary not in redacted.audit_summary
    assert redacted.findings[0].category == "password"
    assert "author@example.org" in redacted.model_text


def test_redaction_normalizes_fullwidth_labels_and_redacts_document_title(tmp_path):
    source = make_text_docx(
        tmp_path / "sensitive-title.docx",
        [
            "API key＝canary-fullwidth",
            "token: canary-generic",
            "secret：canary-secret",
        ],
        title="Password: canary-title",
    )
    redacted = redact_credentials(parse_document(source, DOCX_MIME))
    for canary in ("canary-fullwidth", "canary-generic", "canary-secret", "canary-title"):
        assert canary not in redacted.model_text
        assert canary not in (redacted.document.title or "")
        assert canary not in redacted.audit_summary


def test_pdf_has_page_anchors_and_detects_image_only_documents(tmp_path):
    source = make_pdf(
        tmp_path / "manuscript.pdf",
        [["Synthetic sensing study", "Abstract: synthetic abstract"], ["1 Introduction"]],
    )
    parsed = parse_document(source, PDF_MIME)
    assert parsed.section_named("Abstract").anchor.page == 1
    assert parsed.section_named("1 Introduction").anchor.page == 2

    image_only = make_pdf(tmp_path / "image-only.pdf", [[]])
    assert parse_document(image_only, PDF_MIME).needs_ocr is True


def test_duplicate_detection_uses_content_not_filenames(tmp_path):
    lines = [
        "Synthetic sensing study",
        "Abstract: synthetic abstract with enough shared words.",
        "1 Introduction",
        "Synthetic body content for comparing document formats.",
    ]
    docx = parse_document(
        make_text_docx(tmp_path / "random-left.docx", lines, title="Synthetic sensing study"),
        DOCX_MIME,
    )
    pdf = parse_document(
        make_pdf(tmp_path / "different-name.pdf", [lines]), PDF_MIME
    )
    duplicate = compare_documents(docx, pdf)
    assert duplicate.is_duplicate is True
    assert duplicate.body_similarity > 0.95

    different = parse_document(
        make_text_docx(
            tmp_path / "other.docx",
            ["Different title", "Abstract: unrelated study", "Different body"],
            title="Different title",
        ),
        DOCX_MIME,
    )
    assert compare_documents(docx, different).is_duplicate is False


def test_same_base_scanned_pdf_is_a_duplicate_but_readable_unrelated_pdf_is_not(tmp_path):
    lines = [
        "Same study",
        "Abstract: a shared title with a long body.",
        "1 Introduction",
        "domain-specific-body " * 50,
    ]
    docx = parse_document(make_text_docx(tmp_path / "same.docx", lines), DOCX_MIME)
    scanned = parse_document(make_pdf(tmp_path / "same.pdf", [[]]), PDF_MIME)
    assert compare_documents(docx, scanned).is_duplicate is True

    unrelated = parse_document(
        make_pdf(tmp_path / "same.pdf", [["Different title", "Unrelated body " * 100]]),
        PDF_MIME,
    )
    assert compare_documents(docx, unrelated).is_duplicate is False


def test_plain_text_is_parseable(tmp_path):
    source = tmp_path / "notes.txt"
    source.write_text("Synthetic title\nAbstract: plain text", encoding="utf-8")
    parsed = parse_document(source, "text/plain")
    assert parsed.title == "Synthetic title"
    assert parsed.section_named("Abstract").text == "plain text"


def test_legacy_doc_uses_hardened_renderer(tmp_path, monkeypatch):
    source = tmp_path / "legacy.doc"
    source.write_bytes(b"legacy")

    class FakeRenderer:
        def __init__(self, *, timeout):
            self.timeout = timeout

        def convert_to_docx(self, source, output, profile):
            assert profile is not None
            return make_text_docx(output / "legacy.docx", ["Legacy study", "Abstract: legacy"])

    monkeypatch.setattr(extraction, "DocumentRenderer", FakeRenderer)
    parsed = extraction.parse_document(source, "application/msword")
    assert parsed.title == "Legacy study"


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice is not installed")
def test_legacy_doc_uses_controlled_docx_conversion(tmp_path):
    source = make_text_docx(tmp_path / "legacy-source.docx", ["Legacy study", "Abstract: legacy"])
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
    parsed = parse_document(output / "legacy-source.doc", "application/msword")
    assert parsed.title == "Legacy study"
    assert parsed.section_named("Abstract").text == "legacy"
