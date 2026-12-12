"""Provider-neutral storage adapters for CEE artifacts."""

from .base import ArtifactStorage, StoredObject
from .local import LocalFilesystemArtifactStorage, StoragePathError

__all__ = [
    "ArtifactStorage",
    "StoredObject",
    "LocalFilesystemArtifactStorage",
    "StoragePathError",
]
