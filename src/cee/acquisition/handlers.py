"""Explicit worker registration for the built-in source-acquisition adapters."""
from __future__ import annotations

import atexit
import os
from pathlib import Path
from ..jobs.worker import JobHandlerRegistry
from ..jobs.repository import PipelineJobRepository
from ..extraction.service import build_extraction_service
from ..persistence.database import build_engine, build_session_factory
from ..runtime.contracts import JobStage
from ..storage import LocalFilesystemArtifactStorage
from .repository import SourceRepository
from .service import SourceAcquisitionService, register_adapter_modules


def register_handlers(registry: JobHandlerRegistry) -> None:
    """Register acquisition handlers for the CEE worker CLI.

    Configure CEE_JOB_HANDLERS_MODULE=cee.acquisition.handlers:register_handlers.
    The API process only registers jobs; network activity runs in this worker.
    """
    database_url = os.environ.get("CEE_DATABASE_URL")
    if not database_url:
        raise RuntimeError("CEE_DATABASE_URL is required for source acquisition")

    engine = build_engine(database_url)
    atexit.register(engine.dispose)
    session_factory = build_session_factory(engine)
    storage_root = Path(os.environ.get("CEE_ARTIFACT_ROOT", ".cee-data/artifacts"))
    storage = LocalFilesystemArtifactStorage(storage_root)
    source_service = SourceAcquisitionService(
        repository=SourceRepository(session_factory),
        storage=storage,
        default_max_pages=int(os.environ.get("CEE_ACQUISITION_DEFAULT_MAX_PAGES", "50")),
        max_pages_ceiling=int(os.environ.get("CEE_ACQUISITION_MAX_PAGES_CEILING", "500")),
        default_max_requests_per_host=int(
            os.environ.get("CEE_ACQUISITION_DEFAULT_MAX_REQUESTS_PER_HOST", "100")
        ),
        max_requests_per_host_ceiling=int(
            os.environ.get("CEE_ACQUISITION_MAX_REQUESTS_PER_HOST_CEILING", "1000")
        ),
        default_max_sitemaps=int(os.environ.get("CEE_ACQUISITION_DEFAULT_MAX_SITEMAPS", "20")),
        max_sitemaps_ceiling=int(os.environ.get("CEE_ACQUISITION_MAX_SITEMAPS_CEILING", "100")),
        default_max_depth=int(os.environ.get("CEE_ACQUISITION_DEFAULT_MAX_DEPTH", "5")),
        max_depth_ceiling=int(os.environ.get("CEE_ACQUISITION_MAX_DEPTH_CEILING", "20")),
        default_resource_bytes=int(os.environ.get("CEE_ACQUISITION_DEFAULT_RESOURCE_BYTES", str(10 * 1024 * 1024))),
        max_resource_bytes_ceiling=int(os.environ.get("CEE_ACQUISITION_MAX_RESOURCE_BYTES_CEILING", str(50 * 1024 * 1024))),
        fetch_timeout_seconds=float(os.environ.get("CEE_ACQUISITION_TIMEOUT_SECONDS", "15")),
        max_redirects=int(os.environ.get("CEE_ACQUISITION_MAX_REDIRECTS", "5")),
        allowed_http_ports=tuple(
            int(value.strip())
            for value in os.environ.get("CEE_ACQUISITION_ALLOWED_PORTS", "80,443").split(",")
            if value.strip()
        ),
        max_attempts_ceiling=int(
            os.environ.get("CEE_ACQUISITION_MAX_ATTEMPTS_CEILING", "10")
        ),
        user_agent=os.environ.get("CEE_ACQUISITION_USER_AGENT", "CEE-Source-Acquisition/0.2"),
    )
    configured_adapter_modules = tuple(
        item.strip()
        for item in os.environ.get("CEE_ACQUISITION_ADAPTER_MODULES", "").split(",")
        if item.strip()
    )
    register_adapter_modules(source_service, configured_adapter_modules)
    registry.register(JobStage.ACQUISITION, source_service.handle_job)

    extraction_service = build_extraction_service(
        session_factory=session_factory,
        storage=storage,
        job_repository=PipelineJobRepository(session_factory),
    )
    registry.register(JobStage.EXTRACTION, extraction_service.handle_job)
