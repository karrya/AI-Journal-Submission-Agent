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
