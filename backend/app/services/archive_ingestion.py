"""Streaming, path-safe archive extraction for manuscript imports."""

import hashlib
import os
import shutil
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import libarchive
from libarchive.exception import ArchiveError


class ArchiveSafetyError(ValueError):
    """An archive violated a structural or resource safety rule."""


@dataclass(frozen=True)
class ArchiveLimits:
    max_members: int = 2000
    max_expanded_bytes: int = 500 * 1024 * 1024
    max_ratio: float = 100.0


@dataclass(frozen=True)
class ExtractedMember:
    display_name: str
    normalized_name: str
    normalized_name_hash: str
    source_path: Path
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class ArchiveExtractionResult:
    members: tuple[ExtractedMember, ...]


def _normalized_path(raw_name: str, *, directory: bool) -> str:
    if "\x00" in raw_name or "\\" in raw_name or raw_name.startswith("/"):
        raise ArchiveSafetyError("unsafe path")
    candidate = raw_name[:-1] if directory and raw_name.endswith("/") else raw_name
    normalized = unicodedata.normalize("NFC", candidate)
    path = PurePosixPath(normalized)
    parts = path.parts
    if (
        not parts
        or any(part in {"", ".", ".."} for part in parts)
        or path.is_absolute()
        or (parts and ":" in parts[0])
    ):
        raise ArchiveSafetyError("unsafe path")
    return str(path)


def _nested_signature(content: bytes, normalized_name: str) -> bool:
    is_ooxml = normalized_name.lower().endswith((".docx", ".xlsx", ".pptx"))
    if is_ooxml and content.startswith(b"PK\x03\x04"):
        return False
    return (
        content.startswith((b"PK\x03\x04", b"Rar!\x1a\x07", b"7z\xbc\xaf\x27\x1c", b"\x1f\x8b", b"BZh", b"\xfd7zXZ"))
        or (len(content) >= 262 and content[257:262] == b"ustar")
    )


def extract_archive(
    source: Path, destination: Path, limits: ArchiveLimits
) -> ArchiveExtractionResult:
    source_size = source.stat().st_size
    if source_size == 0:
        raise ArchiveSafetyError("read archive: empty input")
    try:
        destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    except Exception as exc:
        raise ArchiveSafetyError("create extraction directory") from exc

    members: list[ExtractedMember] = []
    seen_paths: set[str] = set()
    total_expanded = 0
    entry_count = 0

    def check_budget(additional: int) -> None:
        nonlocal total_expanded
        total_expanded += additional
        if total_expanded > limits.max_expanded_bytes:
            raise ArchiveSafetyError("expanded size limit exceeded")
        if total_expanded / max(source_size, 1) > limits.max_ratio:
            raise ArchiveSafetyError("compression ratio limit exceeded")

    try:
        with libarchive.file_reader(str(source)) as archive:
            for entry in archive:
                entry_count += 1
                if entry_count > limits.max_members:
                    raise ArchiveSafetyError("member count limit exceeded")
                normalized = _normalized_path(entry.pathname, directory=entry.isdir)
                duplicate_key = normalized.casefold()
                if duplicate_key in seen_paths:
                    raise ArchiveSafetyError("duplicate path")
                seen_paths.add(duplicate_key)
                if entry.isdir:
                    continue
                if not entry.isfile or entry.issym or entry.islnk or entry.isdev:
                    raise ArchiveSafetyError("unsupported member type")
                if entry.size is not None and entry.size > limits.max_expanded_bytes:
                    raise ArchiveSafetyError("expanded size limit exceeded")

                target = destination.joinpath(*PurePosixPath(normalized).parts)
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                flags |= getattr(os, "O_NOFOLLOW", 0)
                descriptor = os.open(target, flags, 0o600)
                digest = hashlib.sha256()
                size = 0
                prefix = bytearray()
                with os.fdopen(descriptor, "wb") as output:
                    for block in entry.get_blocks():
                        if not block:
                            continue
                        check_budget(len(block))
                        if len(prefix) < 512:
                            prefix.extend(block[: 512 - len(prefix)])
                        digest.update(block)
                        size += len(block)
                        output.write(block)
                    output.flush()
                    os.fsync(output.fileno())
                if _nested_signature(bytes(prefix), normalized):
                    raise ArchiveSafetyError("nested archive is not allowed")
                members.append(
                    ExtractedMember(
                        display_name=normalized,
                        normalized_name=normalized,
                        normalized_name_hash=hashlib.sha256(
                            duplicate_key.encode("utf-8")
                        ).hexdigest(),
                        source_path=target,
                        sha256=digest.hexdigest(),
                        size_bytes=size,
                    )
                )
        return ArchiveExtractionResult(tuple(members))
    except ArchiveSafetyError:
        shutil.rmtree(destination, ignore_errors=True)
        raise
    except (ArchiveError, OSError, EOFError, ValueError) as exc:
        shutil.rmtree(destination, ignore_errors=True)
        raise ArchiveSafetyError("read archive failed") from exc
    except Exception:
        shutil.rmtree(destination, ignore_errors=True)
        raise
