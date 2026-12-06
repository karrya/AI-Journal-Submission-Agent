"""Regenerate tiny safe archive fixtures; test runtime only reads the outputs."""

import struct
import subprocess
import tarfile
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).parent
SOURCE = ROOT / "fixture-source"


def rar_block(kind: int, flags: int, body: bytes) -> bytes:
    header = bytes([kind]) + struct.pack("<HH", flags, len(body) + 7) + body
    return struct.pack("<H", zlib.crc32(header) & 0xFFFF) + header


def write_minimal_rar(path: Path, name: bytes, data: bytes) -> None:
    main = rar_block(0x73, 0, struct.pack("<HI", 0, 0))
    file_body = (
        struct.pack("<II", len(data), len(data))
        + bytes([3])
        + struct.pack("<I", zlib.crc32(data))
        + struct.pack("<I", 0)
        + bytes([20, 0x30])
        + struct.pack("<H", len(name))
        + struct.pack("<I", 0o100644)
        + name
    )
    end = rar_block(0x7B, 0, b"")
    path.write_bytes(
        b"Rar!\x1a\x07\x00" + main + rar_block(0x74, 0, file_body) + data + end
    )


def main() -> None:
    SOURCE.mkdir(exist_ok=True)
    member = SOURCE / "folder" / "main.txt"
    member.parent.mkdir(exist_ok=True)
    member.write_bytes(b"hello")
    with zipfile.ZipFile(ROOT / "safe.zip", "w") as archive:
        archive.write(member, "folder/main.txt")
    with tarfile.open(ROOT / "safe.tar.gz", "w:gz") as archive:
        archive.add(member, "folder/main.txt")
    write_minimal_rar(ROOT / "safe.rar", b"folder/main.txt", b"hello")
    subprocess.run(
        ["7zz", "a", str(ROOT / "safe.7z"), "folder/main.txt"],
        cwd=SOURCE,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["7zz", "a", "-pfixture-password", "-mhe=on", str(ROOT / "encrypted.7z"), "folder/main.txt"],
        cwd=SOURCE,
        check=True,
        capture_output=True,
    )


if __name__ == "__main__":
    main()
