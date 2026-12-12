"""Atomic local-filesystem artifact storage adapter."""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
from pathlib import Path
from typing import BinaryIO, Iterator

from .base import StoredObject


class StoragePathError(ValueError):
    """Raised when a storage key escapes the configured storage root."""


class LocalFilesystemArtifactStorage:
    """Store artifacts below one configured root using atomic file replacement."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path_for(self, key: str) -> Path:
        if not isinstance(key, str) or not key.strip():
            raise StoragePathError("storage key must be a non-empty string")
        candidate = (self.root / key).resolve()
        if candidate == self.root or self.root not in candidate.parents:
            raise StoragePathError("storage key must remain inside the configured root")
        return candidate

    def put(self, key: str, source: BinaryIO) -> None:
        destination = self._path_for(key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".cee-upload-", suffix=".tmp", dir=destination.parent
        )
        temporary_path = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as target:
                shutil.copyfileobj(source, target, length=1024 * 1024)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary_path, destination)

            # Persist the directory entry as well as the file contents.
            directory_fd = os.open(destination.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except BaseException:
            try:
                temporary_path.unlink(missing_ok=True)
            finally:
                raise

    def open(self, key: str) -> BinaryIO:
        return self._path_for(key).open("rb")

    def delete(self, key: str) -> None:
        path = self._path_for(key)
        path.unlink(missing_ok=True)
        parent = path.parent
        while parent != self.root:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent

    def iter_objects(self) -> Iterator[StoredObject]:
        """Yield files under this root without following symlinks.

        Use os.walk with an ignored onerror callback because concurrent cleanup
        can remove an empty directory after walk() has enumerated it.
        """
        def ignore_concurrent_walk_error(_: OSError) -> None:
            return None

        for directory, directory_names, file_names in os.walk(
            self.root,
            topdown=True,
            followlinks=False,
            onerror=ignore_concurrent_walk_error,
        ):
            directory_path = Path(directory)
            directory_names[:] = [
                name
                for name in directory_names
                if not (directory_path / name).is_symlink()
            ]
            for name in file_names:
                path = directory_path / name
                try:
                    if path.is_symlink():
                        continue
                    metadata = path.stat()
                    if not stat.S_ISREG(metadata.st_mode):
                        continue
                    resolved = path.resolve()
                    if resolved == self.root or self.root not in resolved.parents:
                        continue
                except FileNotFoundError:
                    # Concurrent cleanup may remove an entry during enumeration.
                    continue
                yield StoredObject(
                    key=path.relative_to(self.root).as_posix(),
                    modified_at=metadata.st_mtime,
                )
