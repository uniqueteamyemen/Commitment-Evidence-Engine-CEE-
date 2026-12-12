"""Provider-neutral storage adapters for CEE artifacts."""

from .base import ArtifactStorage
from .local import LocalFilesystemArtifactStorage, StoragePathError

__all__ = [
    "ArtifactStorage",
    "LocalFilesystemArtifactStorage",
    "StoragePathError",
]
