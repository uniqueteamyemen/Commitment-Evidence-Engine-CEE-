"""Artifact primitives that can be imported without loading the database adapter."""

from .store import ArtifactIntegrityError, ArtifactStore

__all__ = ["ArtifactIntegrityError", "ArtifactStore"]
