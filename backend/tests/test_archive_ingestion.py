import stat
import tarfile
import zipfile
from pathlib import Path

import pytest

from app.services.archive_ingestion import (
    ArchiveLimits,
    ArchiveSafetyError,
    extract_archive,
)
from manuscript_pipeline_fixtures import make_tar_with_type, make_zip_member

FIXTURES = Path(__file__).parent / "fixtures" / "archives"


@pytest.mark.parametrize("suffix", ["zip", "rar", "7z", "tar.gz"])
def test_extracts_supported_formats(suffix, tmp_path):
    result = extract_archive(
        FIXTURES / f"safe.{suffix}", tmp_path / "out", ArchiveLimits()
    )
    assert [(member.display_name, member.size_bytes) for member in result.members] == [
        ("folder/main.txt", 5)
    ]
    assert (tmp_path / "out" / "folder" / "main.txt").read_bytes() == b"hello"


@pytest.mark.parametrize("member", ["../escape", "/absolute", "a/../../b"])
def test_rejects_traversal_before_writing(member, tmp_path):
    source = make_zip_member(tmp_path, member, b"secret")
    with pytest.raises(ArchiveSafetyError, match="unsafe path"):
        extract_archive(source, tmp_path / "out", ArchiveLimits())
    assert not (tmp_path.parent / "escape").exists()
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("kind", [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.CHRTYPE])
def test_rejects_links_and_devices(kind, tmp_path):
    source = make_tar_with_type(tmp_path / "unsafe.tar", "member", kind)
    with pytest.raises(ArchiveSafetyError, match="unsupported member"):
        extract_archive(source, tmp_path / "out", ArchiveLimits())


def test_rejects_zip_symlink(tmp_path):
    source = tmp_path / "symlink.zip"
    with zipfile.ZipFile(source, "w") as archive:
        info = zipfile.ZipInfo("link")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, "target")
    with pytest.raises(ArchiveSafetyError, match="unsupported member"):
        extract_archive(source, tmp_path / "out", ArchiveLimits())


def test_rejects_encrypted_archive(tmp_path):
    with pytest.raises(ArchiveSafetyError):
        extract_archive(FIXTURES / "encrypted.7z", tmp_path / "out", ArchiveLimits())


def test_rejects_nested_archive_by_signature(tmp_path):
    nested = make_zip_member(tmp_path, "inner.txt", b"nested").read_bytes()
    source = make_zip_member(tmp_path, "innocent.txt", nested)
    with pytest.raises(ArchiveSafetyError, match="nested archive"):
        extract_archive(source, tmp_path / "out", ArchiveLimits())


def test_rejects_unicode_normalized_duplicates(tmp_path):
    source = tmp_path / "duplicates.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("café.txt", "one")
        archive.writestr("café.txt", "two")
    with pytest.raises(ArchiveSafetyError, match="duplicate path"):
        extract_archive(source, tmp_path / "out", ArchiveLimits())


def test_enforces_member_and_actual_expanded_size_limits(tmp_path):
    source = make_zip_member(tmp_path, "large.txt", b"0123456789")
    with pytest.raises(ArchiveSafetyError, match="expanded size"):
        extract_archive(source, tmp_path / "one", ArchiveLimits(max_expanded_bytes=9))
    with pytest.raises(ArchiveSafetyError, match="member count"):
        extract_archive(source, tmp_path / "two", ArchiveLimits(max_members=0))


def test_enforces_compression_ratio_and_rejects_truncated_data(tmp_path):
    source = tmp_path / "ratio.zip"
    with zipfile.ZipFile(source, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("zeros.txt", b"0" * 1024 * 1024)
    with pytest.raises(ArchiveSafetyError, match="compression ratio"):
        extract_archive(source, tmp_path / "ratio-out", ArchiveLimits(max_ratio=2))

    truncated = tmp_path / "truncated.zip"
    truncated.write_bytes(source.read_bytes()[:20])
    with pytest.raises(ArchiveSafetyError, match="read archive"):
        extract_archive(truncated, tmp_path / "truncated-out", ArchiveLimits())
