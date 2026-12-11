"""Safe archive extraction helpers that guard against Zip Slip and Tar Slip."""

from __future__ import annotations

import stat
import tarfile
import zipfile
from io import BytesIO
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def safe_extract_archive(archive_bytes: bytes, target_dir: Path) -> None:
    """Extract a zip or compressed tar archive strictly inside *target_dir*."""
    header = archive_bytes[:6]
    stream = BytesIO(archive_bytes)
    resolved_root = target_dir.resolve()

    if header.startswith(b'PK'):
        with zipfile.ZipFile(stream) as zip_file:
            for info in zip_file.infolist():
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode):
                    msg = f'Refusing symlink entry in archive: {info.filename}'
                    raise ValueError(msg)
                target = (resolved_root / info.filename).resolve()
                if not target.is_relative_to(resolved_root):
                    msg = f'Refusing unsafe archive path: {info.filename}'
                    raise ValueError(msg)
            for info in zip_file.infolist():
                zip_file.extract(info, path=target_dir)
    elif header.startswith((b'\x1f\x8b', b'BZh', b'\xfd7zXZ')):
        with tarfile.open(fileobj=stream) as tar_file:
            tar_file.extractall(path=target_dir, filter='data')
