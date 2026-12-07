"""Synthetic archive builders used only by backend tests."""

import io
import tarfile
import zipfile
from pathlib import Path


def make_zip_member(tmp_path: Path, name: str, content: bytes) -> Path:
    path = tmp_path / "members.zip"
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr(name, content)
    return path


def make_tar_with_type(path: Path, name: str, kind: bytes) -> Path:
    with tarfile.open(path, "w") as archive:
        info = tarfile.TarInfo(name)
        info.type = kind
        info.linkname = "target" if kind in {tarfile.SYMTYPE, tarfile.LNKTYPE} else ""
        if kind == tarfile.REGTYPE:
            payload = b"hello"
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
        else:
            archive.addfile(info)
    return path


def make_complex_docx(path: Path) -> Path:
    from docx import Document
    from docx.oxml import OxmlElement

    document = Document()
    document.core_properties.title = "Synthetic sensing study"
    document.add_paragraph("Synthetic sensing study", style="Title")
    document.add_heading("Abstract", level=1)
    document.add_paragraph("Abstract: synthetic sensors improve monitoring.")
    document.add_paragraph("Keywords: sensors; monitoring")
    document.add_heading("1 Introduction", level=1)
    document.add_paragraph("A synthetic introduction with one reference [1].")
    document.add_heading("References", level=1)
    document.add_paragraph("[1] Synthetic reference.")
    document.add_table(rows=1, cols=1).cell(0, 0).text = "First table"
    document.add_table(rows=1, cols=1).cell(0, 0).text = "Second table"
    image = __import__("base64").b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    image_path = path.with_suffix(".png")
    image_path.write_bytes(image)
    document.add_picture(str(image_path))
    paragraph = document.add_paragraph("Equation: ")
    math = OxmlElement("m:oMath")
    math_run = OxmlElement("m:r")
    math_text = OxmlElement("m:t")
    math_text.text = "x=y"
    math_run.append(math_text)
    math.append(math_run)
    paragraph._p.append(math)
    document.save(path)
    return path


def make_text_docx(path: Path, lines: list[str], *, title: str | None = None) -> Path:
    from docx import Document

    document = Document()
    if title:
        document.core_properties.title = title
    for line in lines:
        document.add_paragraph(line)
    document.save(path)
    return path


def make_pdf(path: Path, pages: list[list[str]]) -> Path:
    page_ids = [3 + index * 2 for index in range(len(pages))]
    font_id = 3 + len(pages) * 2
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        (
            "<< /Type /Pages /Count "
            + str(len(page_ids))
            + " /Kids ["
            + " ".join(f"{page_id} 0 R" for page_id in page_ids)
            + "] >>"
        ).encode(),
    ]
    for page_index, lines in enumerate(pages):
        content_lines = ["BT", "/F1 12 Tf"]
        y = 72
        for line in lines:
            escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            content_lines.extend([f"1 0 0 1 72 {y} Tm", f"({escaped}) Tj"])
            y += 24
        content_lines.append("ET")
        content = "\n".join(content_lines).encode("latin-1")
        page_id = page_ids[page_index]
        content_id = page_id + 1
        objects.extend(
            [
                (
                    f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                    f"/Resources << /Font << /F1 {font_id} 0 R >> >> "
                    f"/Contents {content_id} 0 R >>"
                ).encode(),
                b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
            ]
        )
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode())
        output.extend(body)
        output.extend(b"\nendobj\n")
    xref = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    path.write_bytes(output)
    return path
