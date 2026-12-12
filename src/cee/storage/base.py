"""Storage boundary used by application services."""

from __future__ import annotations

from typing import BinaryIO, Protocol


class ArtifactStorage(Protocol):
    """Minimal byte-storage interface; persistence metadata lives in MySQL."""

    def put(self, key: str, source: BinaryIO) -> None:
        """Atomically write a complete object at key."""
        ...

    def open(self, key: str) -> BinaryIO:
        """Open an existing object as a seekable binary stream for pre-download verification."""
        ...

    def delete(self, key: str) -> None:
        """Delete an object if present."""
        ...
