"""Provider-neutral byte-storage contract for CEE artifacts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import BinaryIO, Iterable, Protocol


@dataclass(frozen=True)
class StoredObject:
    """A stored object discovered beneath an adapter's configured root."""

    key: str
    modified_at: float


class ArtifactStorage(Protocol):
    """Byte storage only; artifact metadata and ownership live in MySQL."""

    def put(self, key: str, source: BinaryIO) -> None:
        """Atomically write a complete object at key."""

    def open(self, key: str) -> BinaryIO:
        """Open an existing object as a seekable binary stream."""

    def delete(self, key: str) -> None:
        """Delete an object if present."""

    def iter_objects(self) -> Iterable[StoredObject]:
        """List stored objects for conservative orphan reconciliation."""
