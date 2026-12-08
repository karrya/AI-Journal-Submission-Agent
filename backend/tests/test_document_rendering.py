import os
import signal
import subprocess
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

import pytest
from docx import Document
from pypdf import PdfReader

from app.models import Manuscript
from app.schemas.manuscript_pipeline import DocumentType
from app.services.document_rendering import (
    DocumentRenderer,
    RenderingError,
    package_metrics,
    render_document,
)
from app.services.document_templates import DocumentContext, build_document
from manuscript_pipeline_fixtures import make_complex_docx


def logical_document(document_type, source_file_id=None):
    manuscript = Manuscript(
        id=str(uuid4()),
        internal_number="MS-RENDER",
        owner_author_id=str(uuid4()),
        title="Synthetic rendering study",
        abstract="Synthetic abstract",
        keywords=["rendering"],
        article_type="research",
        language="en",
    )
    context = DocumentContext(
        manuscript=manuscript,
        authors=[],
        source_file_id=source_file_id or str(uuid4()),
    )
    built = build_document(document_type, context)
    return SimpleNamespace(
        document_type=document_type.value,
        content=built.content.model_dump(mode="json"),
    )


def test_main_manuscript_preserves_complex_ooxml(tmp_path):
    source = make_complex_docx(tmp_path / "source.docx")
    result = render_document(
        logical_document(DocumentType.MANUSCRIPT), source, tmp_path / "render", draft=True
    )
    assert package_metrics(result.docx_path)["tables"] == package_metrics(source)["tables"]
    assert package_metrics(result.docx_path)["images"] == package_metrics(source)["images"]
    assert package_metrics(result.docx_path)["equations"] == package_metrics(source)["equations"]
    assert result.pdf_path.read_bytes().startswith(b"%PDF-")
    assert "Synthetic sensing study" in " ".join(
        page.extract_text() or "" for page in PdfReader(result.pdf_path).pages
    )


def test_docx_only_render_never_starts_libreoffice(tmp_path, monkeypatch):
    source = make_complex_docx(tmp_path / "source.docx")
    monkeypatch.setattr(
        DocumentRenderer,
        "_run_libreoffice",
        lambda *args: pytest.fail("DOCX-only rendering must not start LibreOffice"),
    )

    result = DocumentRenderer(executable=None).render(
        logical_document(DocumentType.MANUSCRIPT),
        source,
        tmp_path / "docx-only",
        True,
        include_pdf=False,
    )

    assert result.docx_path.is_file()
    assert result.pdf_path is None
    assert result.pdf_sha256 is None
    assert result.metrics is None
    assert not (tmp_path / "docx-only" / "pdf").exists()


def test_stale_pdf_is_never_returned_after_libreoffice_failure(tmp_path, monkeypatch):
    source = make_complex_docx(tmp_path / "source.docx")

    def write_stale_pdf_and_fail(self, docx_path, output_dir, profile):
        (output_dir / f"{docx_path.stem}.pdf").write_bytes(b"stale")
        raise RenderingError("conversion failed")

    monkeypatch.setattr(DocumentRenderer, "_run_libreoffice", write_stale_pdf_and_fail)
    with pytest.raises(RenderingError, match="conversion failed"):
        render_document(logical_document(DocumentType.MANUSCRIPT), source, tmp_path / "new", True)


def test_missing_pdf_output_is_rejected(tmp_path, monkeypatch):
    source = make_complex_docx(tmp_path / "source.docx")
    monkeypatch.setattr(DocumentRenderer, "_run_libreoffice", lambda *args: None)
    with pytest.raises(RenderingError, match="missing PDF"):
        render_document(logical_document(DocumentType.MANUSCRIPT), source, tmp_path / "empty", True)


def test_cover_letter_renders_without_journal_placeholders(tmp_path):
    result = render_document(
        logical_document(DocumentType.COVER_LETTER),
        None,
        tmp_path / "generic-cover",
        True,
        include_pdf=False,
    )

    paragraphs = [paragraph.text for paragraph in Document(result.docx_path).paragraphs]
    assert "Dear Editor," in paragraphs
    assert not any("Target journal" in paragraph for paragraph in paragraphs)
    assert not any("editor name" in paragraph for paragraph in paragraphs)
    assert not any("target journal" in paragraph for paragraph in paragraphs)


def test_draft_watermark_pending_highlight_and_graphical_landscape(tmp_path):
    coi = render_document(
        logical_document(DocumentType.CONFLICT_OF_INTEREST), None, tmp_path / "coi", True
    )
    document = Document(coi.docx_path)
    assert "DRAFT" in " ".join(
        paragraph.text for paragraph in document.sections[0].header.paragraphs
    )
    assert 'w:highlight w:val="yellow"' in document.element.xml
    pdf_text = " ".join(page.extract_text() or "" for page in PdfReader(coi.pdf_path).pages)
    assert "DRAFT" in pdf_text

    graphical = render_document(
        logical_document(DocumentType.GRAPHICAL_ABSTRACT), None, tmp_path / "graphical", True
    )
    section = Document(graphical.docx_path).sections[0]
    assert section.page_width > section.page_height


def test_timeout_terminates_process_group(tmp_path, monkeypatch):
    source = make_complex_docx(tmp_path / "source.docx")

    class FakeProcess:
        pid = 987654

        def __init__(self):
            self.calls = 0

        def communicate(self, timeout=None):
            self.calls += 1
            if self.calls == 1:
                raise subprocess.TimeoutExpired("soffice", timeout)
            return b"", b""

    process = FakeProcess()
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: process)
    killed = []
    monkeypatch.setattr(os, "killpg", lambda pid, sig: killed.append((pid, sig)))

    with pytest.raises(RenderingError, match="timed out"):
        DocumentRenderer(timeout=0.01).render(
            logical_document(DocumentType.MANUSCRIPT), source, tmp_path / "timeout", True
        )
    assert killed == [(process.pid, signal.SIGTERM)]


def test_timeout_escalates_to_sigkill_for_stubborn_process(tmp_path, monkeypatch):
    source = make_complex_docx(tmp_path / "source.docx")

    class StubbornProcess:
        pid = 987655

        def communicate(self, timeout=None):
            if timeout is not None:
                raise subprocess.TimeoutExpired("soffice", timeout)
            return b"", b""

    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: StubbornProcess())
    killed = []
    monkeypatch.setattr(os, "killpg", lambda pid, sig: killed.append((pid, sig)))
    with pytest.raises(RenderingError, match="timed out"):
        DocumentRenderer(timeout=0.01).render(
            logical_document(DocumentType.MANUSCRIPT), source, tmp_path / "stubborn", True
        )
    assert killed == [(987655, signal.SIGTERM), (987655, signal.SIGKILL)]


def test_concurrent_renders_use_independent_profiles(tmp_path):
    source = make_complex_docx(tmp_path / "source.docx")

    def render(index):
        return render_document(
            logical_document(DocumentType.MANUSCRIPT), source, tmp_path / f"render-{index}", True
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(render, [1, 2]))
    assert results[0].docx_path != results[1].docx_path
    assert all(result.pdf_path.stat().st_size > 0 for result in results)
