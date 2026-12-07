"""Local manuscript document parsing, source anchors, and credential redaction."""

import hashlib
import math
import re
import shutil
import subprocess
import tempfile
import unicodedata
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

from docx import Document
from pypdf import PdfReader

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_HEADING_PATTERN = re.compile(
    r"^(?:\d+(?:\.\d+)*\s+\S+|abstract\b|keywords?\b|acknowledg(?:e|)ments?\b|"
    r"references\b|摘要|关键词|引言|方法|结果|讨论|结论|参考文献)",
    re.IGNORECASE,
)
_INLINE_HEADING = re.compile(
    r"^(abstract|keywords?|摘要|关键词)\s*[:：]\s*(.*)$", re.IGNORECASE
)
_TOKEN_PATTERN = re.compile(r"\w+", re.UNICODE)


class DocumentExtractionError(ValueError):
    """A document could not be parsed without exposing server internals."""


@dataclass(frozen=True)
class SourceAnchor:
    page: int | None = None
    paragraph_start: int | None = None
    paragraph_end: int | None = None
    table_index: int | None = None


@dataclass(frozen=True)
class ParsedSection:
    heading: str
    text: str
    anchor: SourceAnchor
    level: int = 1


@dataclass(frozen=True)
class ParsedDocument:
    sha256: str
    title: str | None
    sections: tuple[ParsedSection, ...]
    model_text: str
    table_count: int
    image_count: int
    equation_count: int
    needs_ocr: bool = False
    source_name: str = ""

    def section_named(self, name: str) -> ParsedSection:
        normalized = name.strip().casefold()
        for section in self.sections:
            if section.heading.strip().casefold() == normalized:
                return section
        raise KeyError(name)


@dataclass(frozen=True)
class CredentialFinding:
    category: str
    anchor: SourceAnchor | None


@dataclass(frozen=True)
class RedactionResult:
    document: ParsedDocument
    model_text: str
    audit_summary: str
    findings: tuple[CredentialFinding, ...]


@dataclass(frozen=True)
class DuplicateEvidence:
    title_similarity: float
    body_similarity: float
    content_hash_equal: bool
    is_duplicate: bool


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _heading(line: str, style: str = "") -> tuple[str, str] | None:
    stripped = line.strip()
    inline = _INLINE_HEADING.match(stripped)
    if inline:
        return inline.group(1), inline.group(2).strip()
    if _HEADING_PATTERN.match(stripped) or style.casefold().startswith(("heading", "title")):
        return stripped, ""
    return None


def _sections_from_lines(
    lines: list[str], anchors: list[SourceAnchor]
) -> tuple[ParsedSection, ...]:
    sections: list[ParsedSection] = []
    current_heading: str | None = None
    current_parts: list[str] = []
    current_anchor: SourceAnchor | None = None

    def flush() -> None:
        nonlocal current_heading, current_parts, current_anchor
        if current_heading is not None:
            sections.append(
                ParsedSection(
                    current_heading,
                    "\n".join(part for part in current_parts if part).strip(),
                    current_anchor or SourceAnchor(),
                )
            )
        current_heading = None
        current_parts = []
        current_anchor = None

    for line, anchor in zip(lines, anchors, strict=True):
        heading = _heading(line)
        if heading is not None:
            flush()
            current_heading, remaining = heading
            if remaining:
                current_parts.append(remaining)
            current_anchor = anchor
        elif current_heading is not None:
            current_parts.append(line)
    flush()
    return tuple(sections)


def _title(lines: list[str], declared: str | None) -> str | None:
    if declared and declared.strip():
        return declared.strip()
    for line in lines:
        stripped = line.strip()
        if stripped and not _INLINE_HEADING.match(stripped):
            return stripped[:1000]
    return None


def _parse_docx(path: Path) -> ParsedDocument:
    try:
        document = Document(str(path))
        lines: list[str] = []
        anchors: list[SourceAnchor] = []
        for paragraph in document.paragraphs:
            text = paragraph.text.strip()
            if not text:
                continue
            lines.append(text)
            anchors.append(SourceAnchor(paragraph_start=len(lines), paragraph_end=len(lines)))
        table_text: list[str] = []
        for table_index, table in enumerate(document.tables, 1):
            for row in table.rows:
                table_text.append("\t".join(cell.text.strip() for cell in row.cells))
        image_relationships = {
            relationship.rId
            for relationship in document.part.rels.values()
            if relationship.reltype.endswith("/image")
        }
        equation_count = len(document.element.xpath(".//m:oMath"))
        sections = _sections_from_lines(lines, anchors)
        raw_text = "\n".join([*lines, *table_text])
        return ParsedDocument(
            sha256=_file_hash(path),
            title=_title(lines, document.core_properties.title),
            sections=sections,
            model_text=raw_text,
            table_count=len(document.tables),
            image_count=len(image_relationships),
            equation_count=equation_count,
        )
    except Exception as exc:
        raise DocumentExtractionError("DOCX parsing failed") from exc


def _parse_pdf(path: Path) -> ParsedDocument:
    try:
        document = PdfReader(path)
        lines: list[str] = []
        anchors: list[SourceAnchor] = []
        image_count = 0
        for page_index, page in enumerate(document.pages, 1):
            image_count += len(page.images)
            for line in (page.extract_text() or "").splitlines():
                stripped = line.strip()
                if stripped:
                    lines.append(stripped)
                    anchors.append(SourceAnchor(page=page_index))
        declared_title = document.metadata.title if document.metadata else None
        page_count = len(document.pages)
        return ParsedDocument(
            sha256=_file_hash(path),
            title=_title(lines, declared_title),
            sections=_sections_from_lines(lines, anchors),
            model_text="\n".join(lines),
            table_count=0,
            image_count=image_count,
            equation_count=0,
            needs_ocr=page_count > 0 and (
                not lines or len("\n".join(lines)) / page_count < 200
            ),
        )
    except Exception as exc:
        raise DocumentExtractionError("PDF parsing failed") from exc


def _convert_legacy_doc(path: Path) -> ParsedDocument:
    executable = shutil.which("soffice")
    if executable is None:
        raise DocumentExtractionError("LibreOffice is unavailable")
    with tempfile.TemporaryDirectory(prefix="manuscript-doc-") as temporary:
        root = Path(temporary)
        output = root / "output"
        output.mkdir(mode=0o700)
        profile = root / "profile"
        try:
            subprocess.run(
                [
                    executable,
                    "--headless",
                    "--norestore",
                    "--nolockcheck",
                    "--nodefault",
                    "--nofirststartwizard",
                    f"-env:UserInstallation={profile.as_uri()}",
                    "--convert-to",
                    "docx",
                    "--outdir",
                    str(output),
                    str(path),
                ],
                check=True,
                capture_output=True,
                timeout=60,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise DocumentExtractionError("DOC conversion failed") from exc
        converted = output / f"{path.stem}.docx"
        if not converted.is_file() or converted.stat().st_size == 0:
            raise DocumentExtractionError("DOC conversion produced no DOCX")
        return _parse_docx(converted)


def parse_document(path: Path, media_type: str) -> ParsedDocument:
    normalized = media_type.split(";", 1)[0].strip().lower()
    if normalized == DOCX_MIME or path.suffix.lower() == ".docx":
        return replace(_parse_docx(path), source_name=path.name)
    if normalized == "application/pdf" or path.suffix.lower() == ".pdf":
        return replace(_parse_pdf(path), source_name=path.name)
    if normalized == "application/msword" or path.suffix.lower() == ".doc":
        return replace(_convert_legacy_doc(path), source_name=path.name)
    if normalized in {"text/plain", "text/markdown"} or path.suffix.lower() in {
        ".txt",
        ".md",
    }:
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            raise DocumentExtractionError("text parsing failed") from exc
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        anchors = [SourceAnchor(paragraph_start=index, paragraph_end=index) for index in range(1, len(lines) + 1)]
        return ParsedDocument(
            sha256=_file_hash(path),
            title=_title(lines, None),
            sections=_sections_from_lines(lines, anchors),
            model_text="\n".join(lines),
            table_count=0,
            image_count=0,
            equation_count=0,
            source_name=path.name,
        )
    raise DocumentExtractionError("unsupported document type")


def _redact_text(text: str) -> tuple[str, list[tuple[str, str]]]:
    findings: list[tuple[str, str]] = []
    patterns: tuple[tuple[str, re.Pattern[str], str], ...] = (
        (
            "password",
            re.compile(
                r"(?i)(?:password|passwd|pwd|密码|口令)\s*[:：=]?\s*([^\s,;，；]+)"
            ),
            "[REDACTED_PASSWORD]",
        ),
        (
            "token",
            re.compile(r"(?i)\bBearer\s+([A-Za-z0-9._~+/=-]+)"),
            "[REDACTED_TOKEN]",
        ),
        (
            "token",
            re.compile(
                r"(?i)(?:access[_ -]?token|api[_ -]?key|令牌|密钥)\s*[:：=]\s*([^\s,;，；]+)"
            ),
            "[REDACTED_TOKEN]",
        ),
        (
            "private_key",
            re.compile(
                r"-----BEGIN ((?:[A-Z0-9]+ )*PRIVATE KEY)-----.*?-----END \1-----", re.DOTALL
            ),
            "[REDACTED_PRIVATE_KEY]",
        ),
        (
            "cookie",
            re.compile(r"(?i)(?:cookie|cookie_value)\s*[:：=]\s*([^\r\n]+)"),
            "[REDACTED_COOKIE]",
        ),
    )
    redacted = text
    for category, pattern, replacement in patterns:
        def replace_secret(match: re.Match[str], *, kind=category, marker=replacement) -> str:
            secret = match.group(1) if match.lastindex else match.group(0)
            if secret:
                findings.append((kind, secret))
            return marker

        redacted = pattern.sub(replace_secret, redacted)
    return redacted, findings


def redact_text_credentials(text: str) -> str:
    """Redact secret values from an arbitrary string before an external call."""
    return _redact_text(text)[0]


def redact_credentials(document: ParsedDocument) -> RedactionResult:
    model_text, raw_findings = _redact_text(document.model_text)
    sections: list[ParsedSection] = []
    for section in document.sections:
        redacted_section, _ = _redact_text(section.text)
        sections.append(replace(section, text=redacted_section))
    findings: list[CredentialFinding] = []
    for category, secret in raw_findings:
        anchor = next(
            (
                section.anchor
                for section in document.sections
                if secret and secret in section.text
            ),
            None,
        )
        findings.append(CredentialFinding(category, anchor))
    categories = sorted({finding.category for finding in findings})
    summary = f"redacted {len(findings)} credential finding(s): {', '.join(categories)}"
    return RedactionResult(
        document=replace(
            document,
            sections=tuple(sections),
            model_text=model_text,
        ),
        model_text=model_text,
        audit_summary=summary,
        findings=tuple(findings),
    )


def _normalized_title(document: ParsedDocument) -> str:
    return " ".join(
        unicodedata.normalize("NFKC", document.title or "").casefold().split()
    )


def _body_tokens(document: ParsedDocument) -> Counter[str]:
    text = document.model_text
    if document.title:
        text = text.replace(document.title, " ", 1)
    return Counter(_TOKEN_PATTERN.findall(unicodedata.normalize("NFKC", text).casefold()))


def _cosine(left: Counter[str], right: Counter[str]) -> float:
    if not left or not right:
        return 0.0
    shared = set(left) & set(right)
    numerator = sum(left[token] * right[token] for token in shared)
    left_norm = math.sqrt(sum(value * value for value in left.values()))
    right_norm = math.sqrt(sum(value * value for value in right.values()))
    return numerator / (left_norm * right_norm)


def _title_similarity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    import difflib

    return difflib.SequenceMatcher(None, left, right).ratio()


def _base_name(document: ParsedDocument) -> str:
    name = unicodedata.normalize("NFC", document.source_name).casefold()
    for _ in range(2):
        for suffix in (".docx", ".pdf", ".doc"):
            if name.endswith(suffix):
                name = name[: -len(suffix)]
                break
    return name


def compare_documents(left: ParsedDocument, right: ParsedDocument) -> DuplicateEvidence:
    title_similarity = _title_similarity(_normalized_title(left), _normalized_title(right))
    body_similarity = _cosine(_body_tokens(left), _body_tokens(right))
    same_hash = left.sha256 == right.sha256
    substantial = len(left.model_text) >= 100 and len(right.model_text) >= 100
    same_base = bool(_base_name(left)) and _base_name(left) == _base_name(right)
    left_doc = left.source_name.lower().endswith((".docx", ".doc"))
    right_doc = right.source_name.lower().endswith((".docx", ".doc"))
    left_pdf = left.source_name.lower().endswith(".pdf")
    right_pdf = right.source_name.lower().endswith(".pdf")
    scanned_duplicate = (
        same_base
        and ((left_doc and right_pdf) or (right_doc and left_pdf))
        and (left.needs_ocr or right.needs_ocr)
    )
    duplicate = same_hash or scanned_duplicate or (
        substantial
        and (
            (title_similarity >= 0.9 and body_similarity >= 0.85)
            or body_similarity >= 0.98
        )
    )
    return DuplicateEvidence(title_similarity, body_similarity, same_hash, duplicate)
