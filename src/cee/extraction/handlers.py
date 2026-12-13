"""Convenience worker handler registration for extraction-only deployments."""

from __future__ import annotations

from typing import Any

from ..jobs.worker import JobHandlerRegistry
from ..runtime.contracts import JobStage
from ..storage import ArtifactStorage
from .service import build_extraction_service


def register_extraction_handler(
    registry: JobHandlerRegistry,
    *,
    session_factory: Any,
    storage: ArtifactStorage,
) -> None:
    service = build_extraction_service(
        session_factory=session_factory,
        storage=storage,
    )
    registry.register(JobStage.EXTRACTION, service.handle_job)
