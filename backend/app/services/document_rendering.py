"""DOCX templating with optional isolated LibreOffice PDF rendering."""

import hashlib
import os
import re
import shutil
import signal
import subprocess
import unicodedata
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from docx import Document
from docx.document import Document as DocxDocument
from docx.enum.section import WD_ORIENT
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_COLOR_INDEX
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from docx.text.paragraph import Paragraph
from pydantic import TypeAdapter
from pypdf import PdfReader

from app.schemas.manuscript_pipeline import (
    AnonymousContent,
    AuthorContributionContent,
    ConflictOfInterestContent,
    CoverLetterContent,
    DeclarationContent,
    DocumentContent,
    EthicsContent,
    GraphicalAbstractContent,
    HighlightsContent,
    ManuscriptContent,
    PermissionContent,
    TitlePageContent,
)


class RenderingError(RuntimeError):
    """A safe, non-rendering-specific failure description."""


@dataclass(frozen=True)
class RenderMetrics:
    paragraphs: int
    tables: int
    images: int
    equations: int
    pdf_pages: int
    pdf_text_chars: int
    text_coverage: float


@dataclass(frozen=True)
class RenderedDocument:
    docx_path: Path
    pdf_path: Path | None
    docx_sha256: str
    pdf_sha256: str | None
    metrics: RenderMetrics | None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def package_metrics(path: Path) -> dict[str, int]:
    with zipfile.ZipFile(path) as package:
        root = ET.fromstring(package.read("word/document.xml"))
        w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        m = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
        paragraphs = sum(
            bool("".join(node.text or "" for node in paragraph.iter(w + "t")).strip())
            for paragraph in root.iter(w + "p")
        )
        return {
            "paragraphs": paragraphs,
            "tables": len(list(root.iter(w + "tbl"))),
            "images": len(
                [name for name in package.namelist() if name.startswith("word/media/")]
            ),
            "equations": len(list(root.iter(m + "oMath"))),
        }


def _add_page_number(paragraph) -> None:
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}fldCharType", "begin")
    instruction = OxmlElement("w:instrText")
    instruction.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    instruction.text = " PAGE "
    end = OxmlElement("w:fldChar")
    end.set("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}fldCharType", "end")
    run._r.extend([begin, instruction, end])


def _style_document(document: DocxDocument, *, draft: bool, landscape: bool = False) -> None:
    styles = document.styles
    normal = styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(12)
    normal.paragraph_format.line_spacing = 1.5
    for name, size in (("Title", 18), ("Heading 1", 15), ("Heading 2", 13)):
        if name in styles:
            styles[name].font.name = "Times New Roman"
            styles[name].font.size = Pt(size)
    if "Source Code" not in styles:
        styles.add_style("Source Code", WD_STYLE_TYPE.PARAGRAPH)
    for section in document.sections:
        if landscape:
            section.orientation = WD_ORIENT.LANDSCAPE
            section.page_width = Mm(297)
            section.page_height = Mm(210)
        else:
            section.page_width = Mm(210)
            section.page_height = Mm(297)
        section.top_margin = section.bottom_margin = Mm(25.4)
        section.left_margin = section.right_margin = Mm(25.4)
        if draft:
            header = section.header.paragraphs[0]
            header.text = "DRAFT — PENDING AUTHOR CONFIRMATION"
            header.alignment = WD_ALIGN_PARAGRAPH.CENTER
            for run in header.runs:
                run.bold = True
                run.font.size = Pt(16)
                run.font.color.rgb = RGBColor(0xB0, 0x30, 0x30)
        _add_page_number(section.footer.paragraphs[0])


def _add_text(container, text: str, style: str | None = None):
    paragraph = container.add_paragraph(style=style) if style else container.add_paragraph()
    parts = str(text).splitlines() or [""]
    for index, part in enumerate(parts):
        if index:
            paragraph.add_run().add_break()
        run = paragraph.add_run(part)
        if "[PENDING:" in part:
            run.font.highlight_color = WD_COLOR_INDEX.YELLOW
    return paragraph


def _pending(value: str, label: str) -> str:
    return value or f"[PENDING: {label}]"


def _render_title_page(document: DocxDocument, content: TitlePageContent) -> None:
    _add_text(document, f"Article type: {content.article_type}")
    for author in content.authors:
        _add_text(document, f"{author.name}{' *' if author.is_corresponding else ''}")
        _add_text(document, author.affiliation)
        if author.email:
            _add_text(document, f"Email: {author.email}")
    corresponding = next((author for author in content.authors if author.is_corresponding), None)
    if corresponding is not None:
        _add_text(
            document,
            f"Corresponding author: {corresponding.name} ({corresponding.email or '[PENDING: corresponding author email]'})",
        )
    else:
        _add_text(document, "[PENDING: corresponding author]")
    _add_text(document, f"Keywords: {'; '.join(content.keywords)}")


def _render_declaration(document: DocxDocument, content: DeclarationContent) -> None:
    for heading, value in (
        ("Funding", content.funding),
        ("Conflict of Interest", content.conflict_of_interest),
        ("Author Contributions", content.author_contributions),
        ("Ethics Statement", content.ethics),
        ("Data Availability", content.data_availability),
        ("Acknowledgements", content.acknowledgements),
    ):
        _add_text(document, heading, "Heading 2")
        _add_text(document, value)


_IDENTIFYING_HEADINGS = {
    "acknowledgement",
    "acknowledgements",
    "acknowledgment",
    "acknowledgments",
    "funding",
    "funding statement",
    "author contribution",
    "author contributions",
    "conflict of interest",
    "competing interests",
    "declaration of competing interest",
    "ethics",
    "ethics statement",
    "致谢",
    "基金",
    "资助",
    "作者贡献",
    "利益冲突",
    "伦理",
}
_HEADING_NUMBER = re.compile(r"^\s*\d+(?:\.\d+)*[.)、]?\s*")
_NON_TEXT_RUN_CHILDREN = ".//w:drawing | .//w:object | .//m:oMath | .//w:br | .//w:tab"


def _heading_level(paragraph: Paragraph) -> int | None:
    style_name = paragraph.style.name if paragraph.style is not None else ""
    match = re.match(r"^(?:heading|标题)\s*(\d+)$", style_name, re.IGNORECASE)
    return int(match.group(1)) if match else None


def _term_pattern(term: str) -> re.Pattern[str]:
    escaped = re.escape(term)
    if term.isascii():
        return re.compile(rf"(?<!\w){escaped}(?!\w)", re.IGNORECASE)
    return re.compile(escaped, re.IGNORECASE)


def _redact_text_runs(paragraph: Paragraph, patterns: list[re.Pattern[str]]) -> None:
    runs = [
        run
        for run in paragraph.runs
        if not run._r.xpath(_NON_TEXT_RUN_CHILDREN)
    ]
    if not runs:
        return
    text = "".join(run.text for run in runs)
    redacted = text
    for pattern in patterns:
        redacted = pattern.sub("[REDACTED]", redacted)
    if redacted == text:
        return
    runs[0].text = redacted
    for run in runs[1:]:
        run.text = ""


def _all_container_paragraphs(container) -> list[Paragraph]:
    element = container._element
    return [Paragraph(node, container) for node in element.iter(qn("w:p"))]


def _anonymize_document(document: DocxDocument, terms: list[str]) -> None:
    patterns = [_term_pattern(term) for term in terms if term.strip()]
    body = document.element.body
    removed_level: int | None = None
    for child in list(body):
        if child.tag == qn("w:sectPr"):
            continue
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, document)
            level = _heading_level(paragraph)
            normalized = _HEADING_NUMBER.sub("", paragraph.text).strip().rstrip(":：.。").casefold()
            if level is not None and normalized in _IDENTIFYING_HEADINGS:
                removed_level = level
                body.remove(child)
                continue
            if removed_level is not None:
                if level is not None and level <= removed_level:
                    removed_level = None
                else:
                    body.remove(child)
                    continue
        elif child.tag == qn("w:tbl") and removed_level is not None:
            body.remove(child)
            continue
    for container in [
        document,
        *(
            part
            for section in document.sections
            for part in (section.header, section.footer, section.first_page_header, section.first_page_footer)
        ),
    ]:
        for paragraph in _all_container_paragraphs(container):
            _redact_text_runs(paragraph, patterns)
    properties = document.core_properties
    properties.author = ""
    properties.last_modified_by = ""
    properties.comments = ""


def _verify_anonymized(docx_path: Path, terms: list[str]) -> None:
    patterns = [_term_pattern(term) for term in terms if term.strip()]
    with zipfile.ZipFile(docx_path) as package:
        for name in package.namelist():
            if not name.endswith(".xml") or name.startswith(("word/styles", "word/theme")):
                continue
            try:
                root = ET.fromstring(package.read(name))
            except ET.ParseError:
                continue
            text = " ".join(root.itertext())
            if any(pattern.search(text) for pattern in patterns):
                raise RenderingError("anonymous manuscript still contains identifying information")


def _render_cover(document: DocxDocument, content: CoverLetterContent) -> None:
    _add_text(document, content.date)
    _add_text(document, "Dear Editor,")
    _add_text(document, f"Manuscript: {content.manuscript_title}")
    _add_text(document, "This submission presents the following manuscript-supported highlights:")
    for item in content.highlights or ["[PENDING: manuscript highlights]"]:
        _add_text(document, item, "List Bullet")
    _add_text(
        document,
        "The authors confirm originality and no concurrent submission."
        if content.originality_confirmed
        else "[PENDING: confirm originality and no concurrent submission]",
    )
    if content.omit_reviewers:
        _add_text(document, "No reviewer suggestions are provided, as confirmed by the authors.")
    elif content.reviewers:
        for reviewer in content.reviewers:
            _add_text(document, f"{reviewer.name} — {reviewer.affiliation} — {reviewer.email}")
    else:
        _add_text(document, "[PENDING: suggested reviewers or explicit omission]")
    _add_text(document, content.conflict_summary)
    _add_text(document, f"Corresponding author: {_pending(content.corresponding_author, 'corresponding author')}")


def _render_credit(document: DocxDocument, content: AuthorContributionContent) -> None:
    table = document.add_table(rows=1, cols=2)
    table.style = "Table Grid"
    table.rows[0].cells[0].text = "Author"
    table.rows[0].cells[1].text = "CRediT roles"
    for assignment in content.assignments:
        cells = table.add_row().cells
        cells[0].text = assignment.author_name
        cells[1].text = ", ".join(role.value for role in assignment.roles)
    _add_text(document, content.narrative)


def _render_ethics(document: DocxDocument, content: EthicsContent) -> None:
    _add_text(document, content.statement)
    for label, value in (
        ("Committee", content.committee),
        ("Approval number", content.approval_number),
        ("Approval date", content.approval_date),
        ("Consent", content.consent),
    ):
        if value:
            _add_text(document, f"{label}: {value}")
    if content.evidence_file_ids:
        _add_text(document, f"Associated original evidence files: {len(content.evidence_file_ids)}")


def _render_permission(document: DocxDocument, content: PermissionContent) -> None:
    _add_text(document, content.statement)
    if content.entries:
        table = document.add_table(rows=1, cols=4)
        table.style = "Table Grid"
        for cell, text in zip(table.rows[0].cells, ("Material", "Source", "Rights holder", "License"), strict=True):
            cell.text = text
        for entry in content.entries:
            cells = table.add_row().cells
            for cell, value in zip(
                cells,
                (entry.material, entry.source, entry.rights_holder, entry.license_number),
                strict=True,
            ):
                cell.text = value or "[PENDING: permission detail]"


def _render_graphical(
    document: DocxDocument,
    content: GraphicalAbstractContent,
    assets: dict[str, Path],
) -> None:
    table = document.add_table(rows=1, cols=len(content.blocks))
    table.style = "Table Grid"
    for cell, block in zip(table.rows[0].cells, content.blocks, strict=True):
        cell.text = ""
        if block.kind == "image" and block.asset_id and str(block.asset_id) in assets:
            cell.paragraphs[0].add_run().add_picture(str(assets[str(block.asset_id)]))
        else:
            run = cell.paragraphs[0].add_run(block.text)
            if "[PENDING:" in block.text:
                run.font.highlight_color = WD_COLOR_INDEX.YELLOW
    _add_text(document, content.caption)


def _tokens(text: str) -> Counter[str]:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return Counter(re.findall(r"\w+", normalized, re.UNICODE))


def _text_coverage(expected: str, actual: str) -> float:
    expected_tokens = _tokens(expected)
    actual_tokens = _tokens(actual)
    total = sum(expected_tokens.values())
    if total == 0:
        return 1.0
    matched = sum(min(count, actual_tokens[token]) for token, count in expected_tokens.items())
    return matched / total


class DocumentRenderer:
    def __init__(self, *, timeout: float = 120.0, executable: str | None = None):
        self.timeout = timeout
        self.executable = executable or shutil.which("soffice")

    def _run_libreoffice(self, docx_path: Path, output_dir: Path, profile: Path, target: str = "pdf") -> None:
        if not self.executable:
            raise RenderingError("LibreOffice is unavailable")
        profile_user = profile / "user"
        profile_user.mkdir(parents=True, exist_ok=True)
        (profile_user / "registrymodifications.xcu").write_text(
            "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
            "<oor:items xmlns:oor=\"http://openoffice.org/2001/registry\" "
            "xmlns:xs=\"http://www.w3.org/2001/XMLSchema\">"
            "<item oor:path=\"/org.openoffice.Office.Common/Security/Scripting\">"
            "<prop oor:name=\"MacroSecurityLevel\" oor:op=\"fuse\"><value>3</value></prop></item>"
            "<item oor:path=\"/org.openoffice.Office.Common/InternalPaths\">"
            "<prop oor:name=\"UpdateLinks\" oor:op=\"fuse\"><value>0</value></prop></item>"
            "</oor:items>",
            encoding="utf-8",
        )
        command = [
            self.executable,
            "--headless",
            "--norestore",
            "--nolockcheck",
            "--nodefault",
            "--nofirststartwizard",
            f"-env:UserInstallation={profile.as_uri()}",
            "--convert-to",
            target,
            "--outdir",
            str(output_dir),
            str(docx_path),
        ]
        environment = os.environ.copy()
        environment["SAL_USE_VCLPLUGIN"] = "svp"
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            env=environment,
        )
        try:
            _, _ = process.communicate(timeout=self.timeout)
        except subprocess.TimeoutExpired as exc:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
            raise RenderingError("LibreOffice conversion timed out") from exc
        except OSError as exc:
            raise RenderingError("conversion failed") from exc
        if process.returncode != 0:
            raise RenderingError("conversion failed")

    def convert_to_docx(self, source: Path, output_dir: Path, profile: Path) -> Path:
        self._run_libreoffice(source, output_dir, profile, target="docx")
        converted = output_dir / f"{source.stem}.docx"
        if not converted.is_file() or converted.stat().st_size == 0:
            raise RenderingError("DOC conversion produced no DOCX")
        return converted

    def render(
        self,
        document,
        source: Path | None,
        destination: Path,
        draft: bool,
        *,
        assets: dict[str, Path] | None = None,
        include_pdf: bool = True,
    ) -> RenderedDocument:
        try:
            if destination.exists() and any(destination.iterdir()):
                raise RenderingError("render destination is not empty")
            destination.mkdir(parents=True, exist_ok=True, mode=0o700)
            content: DocumentContent = TypeAdapter(DocumentContent).validate_python(document.content)
            if content.document_type.value != document.document_type:
                raise RenderingError("document type does not match content")
            kind = content.document_type.value.lower()
            docx_path = destination / f"{kind}{'-draft' if draft else ''}.docx"
            if isinstance(content, (ManuscriptContent, AnonymousContent)):
                if source is None or not source.is_file():
                    raise RenderingError("source manuscript is missing")
                rendered = Document(str(source))
                if isinstance(content, AnonymousContent):
                    _anonymize_document(rendered, content.redacted_terms)
                _style_document(rendered, draft=draft)
                rendered.save(str(docx_path))
                source_metrics = package_metrics(source)
                output_metrics = package_metrics(docx_path)
                preserved = (
                    ("tables", "images", "equations")
                    if isinstance(content, ManuscriptContent)
                    else ("images", "equations")
                )
                for field in preserved:
                    if output_metrics[field] != source_metrics[field]:
                        raise RenderingError(f"main manuscript lost {field}")
                if isinstance(content, AnonymousContent):
                    _verify_anonymized(docx_path, content.redacted_terms)
            else:
                rendered = Document()
                _style_document(
                    rendered,
                    draft=draft,
                    landscape=isinstance(content, GraphicalAbstractContent),
                )
                _add_text(rendered, content.title, "Title")
                if isinstance(content, TitlePageContent):
                    _render_title_page(rendered, content)
                elif isinstance(content, CoverLetterContent):
                    _render_cover(rendered, content)
                elif isinstance(content, DeclarationContent):
                    _render_declaration(rendered, content)
                elif isinstance(content, ConflictOfInterestContent):
                    _add_text(rendered, content.statement)
                elif isinstance(content, AuthorContributionContent):
                    _render_credit(rendered, content)
                elif isinstance(content, EthicsContent):
                    _render_ethics(rendered, content)
                elif isinstance(content, PermissionContent):
                    _render_permission(rendered, content)
                elif isinstance(content, HighlightsContent):
                    for item in content.items:
                        _add_text(rendered, item, "List Bullet")
                elif isinstance(content, GraphicalAbstractContent):
                    _render_graphical(rendered, content, assets or {})
                rendered.save(str(docx_path))

            docx_sha256 = _sha256(docx_path)
            if not include_pdf:
                return RenderedDocument(
                    docx_path=docx_path,
                    pdf_path=None,
                    docx_sha256=docx_sha256,
                    pdf_sha256=None,
                    metrics=None,
                )

            pdf_dir = destination / "pdf"
            pdf_dir.mkdir(mode=0o700)
            profile = destination / "libreoffice-profile"
            profile.mkdir(mode=0o700)
            self._run_libreoffice(docx_path, pdf_dir, profile)
            pdf_path = pdf_dir / f"{docx_path.stem}.pdf"
            if not pdf_path.is_file() or pdf_path.stat().st_size == 0:
                raise RenderingError("missing PDF output")
            if pdf_path.stat().st_mtime_ns < docx_path.stat().st_mtime_ns:
                raise RenderingError("stale PDF output")
            pdf_bytes = pdf_path.read_bytes()
            if not pdf_bytes.startswith(b"%PDF-") or b"%%EOF" not in pdf_bytes[-1024:]:
                raise RenderingError("invalid PDF output")
            reader = PdfReader(pdf_path)
            if len(reader.pages) == 0:
                raise RenderingError("PDF has no pages")
            pdf_text = "\n".join(page.extract_text() or "" for page in reader.pages)
            docx_metrics = package_metrics(docx_path)
            expected_text = "\n".join(
                paragraph.text for paragraph in Document(str(docx_path)).paragraphs
            )
            coverage = _text_coverage(expected_text, pdf_text)
            minimum = 0.90 if isinstance(content, (ManuscriptContent, AnonymousContent)) else 0.98
            if coverage < minimum:
                raise RenderingError("PDF text is incomplete")
            metrics = RenderMetrics(
                paragraphs=docx_metrics["paragraphs"],
                tables=docx_metrics["tables"],
                images=docx_metrics["images"],
                equations=docx_metrics["equations"],
                pdf_pages=len(reader.pages),
                pdf_text_chars=len(pdf_text),
                text_coverage=coverage,
            )
            return RenderedDocument(
                docx_path=docx_path,
                pdf_path=pdf_path,
                docx_sha256=docx_sha256,
                pdf_sha256=_sha256(pdf_path),
                metrics=metrics,
            )
        except Exception:
            shutil.rmtree(destination, ignore_errors=True)
            raise


def render_document(
    document,
    source: Path | None,
    destination: Path,
    draft: bool,
    *,
    assets: dict[str, Path] | None = None,
    include_pdf: bool = True,
) -> RenderedDocument:
    return DocumentRenderer().render(
        document, source, destination, draft, assets=assets, include_pdf=include_pdf
    )
