"""Safe archive extraction helpers that guard against Zip Slip and Tar Slip."""

from __future__ import annotations

import stat
import tarfile
import zipfile
from io import BytesIO
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def _extract_zip(stream: BytesIO, target_dir: Path, resolved_root: Path) -> None:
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


def _extract_tar(stream: BytesIO, target_dir: Path, resolved_root: Path) -> None:
    with tarfile.open(fileobj=stream) as tar_file:
        # Checked by hand, like the zip entries: Debian 12's Python 3.11.2 (the
        # pods and the Pi CI runner) predates tarfile's extraction filters, so
        # `filter='data'` raises TypeError there.
        for member in tar_file.getmembers():
            if not (member.isfile() or member.isdir()):
                msg = f'Refusing link or special entry in archive: {member.name}'
                raise ValueError(msg)
            target = (resolved_root / member.name).resolve()
            if not target.is_relative_to(resolved_root):
                msg = f'Refusing unsafe archive path: {member.name}'
                raise ValueError(msg)
        if hasattr(tarfile, 'data_filter'):
            tar_file.extractall(path=target_dir, filter='data')
        else:
            tar_file.extractall(path=target_dir)  # noqa: S202


def safe_extract_archive(archive_bytes: bytes, target_dir: Path) -> None:
    """Extract a zip or compressed tar archive strictly inside *target_dir*."""
    header = archive_bytes[:6]
    stream = BytesIO(archive_bytes)
    resolved_root = target_dir.resolve()

    if header.startswith(b'PK'):
        _extract_zip(stream, target_dir, resolved_root)
    elif header.startswith((b'\x1f\x8b', b'BZh', b'\xfd7zXZ')):
        _extract_tar(stream, target_dir, resolved_root)
