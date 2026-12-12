"""Verified artifact byte storage over the provider-neutral storage adapter."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import BinaryIO

from ..storage import ArtifactStorage


class ArtifactIntegrityError(RuntimeError):
    """Raised when stored bytes do not match the captured digest and length."""


@dataclass(frozen=True)
class ArtifactDigest:
    sha256: str
    byte_length: int


class ArtifactStore:
    """Own byte-level artifact writes and verified reads.

    The adapter owns the physical storage mechanism. This layer owns the
    integrity contract and never returns bytes until the complete object has
    been checked against the metadata captured at intake.
    """

    def __init__(self, backend: ArtifactStorage) -> None:
        self._backend = backend

    def put(
        self,
        key: str,
        source: BinaryIO,
        *,
        expected_sha256: str,
        expected_byte_length: int,
    ) -> ArtifactDigest:
        if len(expected_sha256) != 64:
            raise ValueError("expected_sha256 must be a 64-character SHA-256 hex digest")
        if expected_byte_length < 0:
            raise ValueError("expected_byte_length cannot be negative")

        self._backend.put(key, source)
        try:
            with self._backend.open(key) as stored:
                actual = self._digest(stored)
            if (
                actual.sha256 != expected_sha256
                or actual.byte_length != expected_byte_length
            ):
                raise ArtifactIntegrityError(
                    "stored artifact does not match the captured digest and byte length"
                )
            return actual
        except BaseException:
            self._backend.delete(key)
            raise

    def open_verified(
        self,
        key: str,
        *,
        expected_sha256: str,
        expected_byte_length: int,
    ) -> BinaryIO:
        source = self._backend.open(key)
        try:
            actual = self._digest(source)
            if (
                actual.sha256 != expected_sha256
                or actual.byte_length != expected_byte_length
            ):
                raise ArtifactIntegrityError(
                    "stored artifact failed integrity verification"
                )
            source.seek(0)
            return source
        except BaseException:
            source.close()
            raise

    def delete(self, key: str) -> None:
        self._backend.delete(key)

    @staticmethod
    def _digest(source: BinaryIO) -> ArtifactDigest:
        digest = hashlib.sha256()
        byte_length = 0
        while True:
            block = source.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
            byte_length += len(block)
        return ArtifactDigest(
            sha256=digest.hexdigest(),
            byte_length=byte_length,
        )
