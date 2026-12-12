"""Verified artifact byte operations, independent of HTTP and SQLAlchemy."""

from __future__ import annotations

import hashlib
from typing import BinaryIO, Iterable

from ..storage import ArtifactStorage, StoredObject


class ArtifactIntegrityError(RuntimeError):
    """Stored bytes do not match the metadata captured at intake."""


class ArtifactStore:
    """Coordinate byte storage and verify every write/read against captured metadata."""

    def __init__(self, storage: ArtifactStorage) -> None:
        self._storage = storage

    def put_verified(
        self,
        key: str,
        source: BinaryIO,
        *,
        expected_sha256: str,
        expected_byte_length: int,
    ) -> None:
        if expected_byte_length < 0:
            raise ValueError("expected_byte_length cannot be negative")
        try:
            self._storage.put(key, source)
            with self.open_verified(
                key,
                expected_sha256=expected_sha256,
                expected_byte_length=expected_byte_length,
            ):
                pass
        except BaseException:
            # The key is generated uniquely by the intake service. Removing it
            # here is safe even when verification or the adapter write fails.
            self._storage.delete(key)
            raise

    def open_verified(
        self,
        key: str,
        *,
        expected_sha256: str,
        expected_byte_length: int,
    ) -> BinaryIO:
        source = self._storage.open(key)
        digest = hashlib.sha256()
        byte_length = 0
        try:
            while True:
                block = source.read(1024 * 1024)
                if not block:
                    break
                byte_length += len(block)
                digest.update(block)

            actual_sha256 = digest.hexdigest()
            if byte_length != expected_byte_length or actual_sha256 != expected_sha256:
                raise ArtifactIntegrityError(
                    "stored artifact does not match its captured length and SHA-256"
                )
            source.seek(0)
            return source
        except BaseException:
            source.close()
            raise

    def delete(self, key: str) -> None:
        self._storage.delete(key)

    def iter_objects(self) -> Iterable[StoredObject]:
        return self._storage.iter_objects()
