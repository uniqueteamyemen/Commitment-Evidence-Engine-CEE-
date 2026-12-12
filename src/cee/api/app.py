"""HTTP transport boundary for tenant-scoped CEE cases and file intake."""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
import logging
import os
from pathlib import Path
from threading import Event, Thread
from typing import Any, Callable
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..artifacts.repository import ArtifactRepository, TenantNotProvisionedError
from ..jobs.repository import JobCaseNotFoundError, JobNotFoundError, PipelineJobRepository
from ..runtime.contracts import JobStage
from ..artifacts.store import ArtifactIntegrityError, ArtifactStore
from ..persistence.database import build_engine, build_session_factory
from ..services.artifact_intake import (
    ArtifactIntakeService,
    ArtifactNotFoundError,
    ArtifactUnavailableError,
    CaseNotFoundError,
    EmptyUploadError,
    IdempotencyConflictError,
    InputNotFoundError,
    PersistenceConflictError,
    UploadTooLargeError,
)
from ..storage import ArtifactStorage, LocalFilesystemArtifactStorage


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RequestContext:
    """Trusted tenant/actor identity supplied by authentication middleware."""

    tenant_id: str
    actor_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.tenant_id, str) or not self.tenant_id.strip():
            raise ValueError("tenant_id must be a non-empty trusted identity")
        if len(self.tenant_id) > 64:
            raise ValueError("tenant_id exceeds the database limit")
        if not isinstance(self.actor_id, str) or not self.actor_id.strip():
            raise ValueError("actor_id must be a non-empty trusted identity")
        if len(self.actor_id) > 128:
            raise ValueError("actor_id exceeds the database limit")


class CaseCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    profile_id: str = Field(min_length=1, max_length=160)
    profile_version: str = Field(min_length=1, max_length=40)


class CaseResponse(BaseModel):
    case_id: str
    tenant_id: str
    title: str
    profile_id: str
    profile_version: str
    state: str
    created_at: datetime


class FileUploadResponse(BaseModel):
    input_id: str
    case_id: str
    artifact_id: str
    original_name: str
    media_type: str
    byte_length: int
    sha256: str
    duplicate: bool = False
    idempotent_replay: bool = False

class JobCreateRequest(BaseModel):
    stage: JobStage
    payload: dict[str, Any] = Field(default_factory=dict)
    max_attempts: int = Field(default=3, ge=1, le=10)



def _case_response(row: Any) -> dict[str, Any]:
    return {
        "case_id": row.case_id,
        "tenant_id": row.tenant_id,
        "title": row.title,
        "profile_id": row.profile_id,
        "profile_version": row.profile_version,
        "state": row.state,
        "created_at": row.created_at,
    }


def _upload_response(receipt: Any) -> dict[str, Any]:
    return {
        "input_id": receipt.input_id,
        "case_id": receipt.case_id,
        "artifact_id": receipt.artifact_id,
        "original_name": receipt.original_name,
        "media_type": receipt.media_type,
        "byte_length": receipt.byte_length,
        "sha256": receipt.sha256,
        "duplicate": receipt.duplicate,
        "idempotent_replay": receipt.idempotent_replay,
    }


def _raise_http_error(exc: Exception) -> None:
    if isinstance(exc, TenantNotProvisionedError):
        raise HTTPException(status_code=403, detail="tenant is not provisioned") from exc
    if isinstance(exc, (CaseNotFoundError, InputNotFoundError, ArtifactNotFoundError)):
        detail = "case not found" if isinstance(exc, CaseNotFoundError) else (
            "input not found" if isinstance(exc, InputNotFoundError) else "artifact not found"
        )
        raise HTTPException(status_code=404, detail=detail) from exc
    if isinstance(exc, ArtifactUnavailableError):
        raise HTTPException(status_code=410, detail="stored artifact is unavailable") from exc
    if isinstance(exc, (IdempotencyConflictError, PersistenceConflictError)):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, UploadTooLargeError):
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    if isinstance(exc, EmptyUploadError):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if isinstance(exc, ArtifactIntegrityError):
        raise HTTPException(
            status_code=500,
            detail="stored artifact failed integrity verification",
        ) from exc
    raise exc


def create_app(
    *,
    session_factory: Any,
    storage: ArtifactStorage,
    context_provider: Callable[[], RequestContext],
    max_upload_bytes: int = 25 * 1024 * 1024,
    orphan_grace_period_seconds: float = 300.0,
    orphan_reconcile_interval_seconds: float = 60.0,
    shutdown_callback: Callable[[], None] | None = None,
) -> FastAPI:
    """Compose the application services and expose the stable HTTP contract."""
    if orphan_reconcile_interval_seconds <= 0:
        raise ValueError("orphan_reconcile_interval_seconds must be positive")
    repository = ArtifactRepository(session_factory)
    store = ArtifactStore(storage)
    service = ArtifactIntakeService(
        repository=repository,
        store=store,
        max_upload_bytes=max_upload_bytes,
    )
    job_repository = PipelineJobRepository(session_factory)
    def current_context() -> RequestContext:
        try:
            context = context_provider()
        except Exception as exc:
            raise HTTPException(
                status_code=401, detail="trusted request identity unavailable"
            ) from exc
        if not isinstance(context, RequestContext):
            raise HTTPException(status_code=500, detail="invalid request context provider")
        return context

    reconcile_stop = Event()
    reconcile_thread: Thread | None = None

    def reconcile_once() -> None:
        try:
            service.reconcile_orphans(
                grace_period_seconds=orphan_grace_period_seconds
            )
        except Exception:
            # A transient database or storage failure must not terminate the
            # application; the next scheduled pass retries reconciliation.
            logger.exception("CEE orphan-artifact reconciliation failed")

    def reconcile_periodically() -> None:
        while not reconcile_stop.wait(orphan_reconcile_interval_seconds):
            reconcile_once()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        nonlocal reconcile_thread
        reconcile_once()
        reconcile_stop.clear()
        reconcile_thread = Thread(
            target=reconcile_periodically,
            name="cee-artifact-orphan-reconciler",
            daemon=True,
        )
        reconcile_thread.start()
        try:
            yield
        finally:
            reconcile_stop.set()
            if reconcile_thread is not None:
                reconcile_thread.join(timeout=5)
            if shutdown_callback is not None:
                shutdown_callback()

    app = FastAPI(
        title="Commitment Evidence Engine API",
        version="0.2.0",
        description="Tenant-scoped case and evidence-file intake API.",
        lifespan=lifespan,
    )
    app.state.artifact_service = service
    app.state.job_repository = job_repository

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "cee-api"}

    @app.post("/cases", response_model=CaseResponse, status_code=201)
    def create_case(
        request: CaseCreateRequest,
        context: RequestContext = Depends(current_context),
    ) -> dict[str, Any]:
        try:
            row = service.create_case(
                tenant_id=context.tenant_id,
                actor_id=context.actor_id,
                title=request.title.strip(),
                profile_id=request.profile_id.strip(),
                profile_version=request.profile_version.strip(),
            )
        except TenantNotProvisionedError as exc:
            _raise_http_error(exc)
        return _case_response(row)

    @app.get("/cases", response_model=list[CaseResponse])
    def list_cases(
        context: RequestContext = Depends(current_context),
    ) -> list[dict[str, Any]]:
        return [
            _case_response(row)
            for row in service.list_cases(tenant_id=context.tenant_id)
        ]

    @app.post(
        "/cases/{case_id}/inputs",
        response_model=FileUploadResponse,
        status_code=201,
    )
    async def upload_input(
        case_id: str,
        file: UploadFile = File(...),
        idempotency_key: str | None = Form(default=None, max_length=160),
        context: RequestContext = Depends(current_context),
    ) -> dict[str, Any]:
        original_name = (
            (file.filename or "upload.bin")
            .replace("\\", "/")
            .rsplit("/", 1)[-1]
        )
        original_name = (
            original_name.replace("\r", "").replace("\n", "").strip()[:512]
            or "upload.bin"
        )
        media_type = (file.content_type or "application/octet-stream")[:160]
        try:
            file.file.seek(0)
            receipt = service.upload_input(
                tenant_id=context.tenant_id,
                actor_id=context.actor_id,
                case_id=case_id,
                source=file.file,
                original_name=original_name,
                media_type=media_type,
                idempotency_key=idempotency_key,
            )
            return _upload_response(receipt)
        except (
            CaseNotFoundError,
            EmptyUploadError,
            IdempotencyConflictError,
            PersistenceConflictError,
            UploadTooLargeError,
        ) as exc:
            _raise_http_error(exc)
        finally:
            await file.close()

    @app.get("/cases/{case_id}/inputs/{input_id}")
    def get_input(
        case_id: str,
        input_id: str,
        context: RequestContext = Depends(current_context),
    ) -> dict[str, Any]:
        try:
            receipt = service.get_input(
                tenant_id=context.tenant_id,
                case_id=case_id,
                input_id=input_id,
            )
        except InputNotFoundError as exc:
            _raise_http_error(exc)
        return _upload_response(receipt)

    @app.get("/cases/{case_id}/artifacts/{artifact_id}")
    def get_artifact_metadata(
        case_id: str,
        artifact_id: str,
        context: RequestContext = Depends(current_context),
    ) -> dict[str, Any]:
        try:
            artifact = service.get_artifact_metadata(
                tenant_id=context.tenant_id,
                case_id=case_id,
                artifact_id=artifact_id,
            )
        except ArtifactNotFoundError as exc:
            _raise_http_error(exc)
        return {
            "artifact_id": artifact.artifact_id,
            "case_id": artifact.case_id,
            "sha256": artifact.artifact_sha256,
            "byte_length": artifact.byte_length,
            "media_type": artifact.media_type,
            "artifact_kind": artifact.artifact_kind,
            "created_at": artifact.created_at,
        }

    @app.get("/cases/{case_id}/artifacts/{artifact_id}/content")
    def download_artifact(
        case_id: str,
        artifact_id: str,
        context: RequestContext = Depends(current_context),
    ) -> StreamingResponse:
        try:
            verified = service.open_verified_download(
                tenant_id=context.tenant_id,
                case_id=case_id,
                artifact_id=artifact_id,
            )
        except (
            ArtifactNotFoundError,
            ArtifactUnavailableError,
            ArtifactIntegrityError,
        ) as exc:
            _raise_http_error(exc)

        def chunks():
            try:
                while True:
                    block = verified.source.read(64 * 1024)
                    if not block:
                        break
                    yield block
            finally:
                verified.source.close()

        filename = quote(
            verified.input_row.original_name
            if verified.input_row and verified.input_row.original_name
            else "download"
        )
        headers = {
            "Content-Length": str(verified.artifact.byte_length),
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "ETag": f'"{verified.artifact.artifact_sha256}"',
        }
        return StreamingResponse(
            chunks(),
            media_type=verified.artifact.media_type,
            headers=headers,
        )

    @app.post("/cases/{case_id}/jobs", status_code=202)
    def enqueue_job(
        case_id: str,
        request: JobCreateRequest,
        context: RequestContext = Depends(current_context),
    ) -> dict[str, Any]:
        try:
            job = job_repository.create_job(
                tenant_id=context.tenant_id,
                case_id=case_id,
                stage=request.stage,
                payload=request.payload,
                max_attempts=request.max_attempts,
            )
        except JobCaseNotFoundError as exc:
            raise HTTPException(status_code=404, detail="case not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return job.to_dict()

    @app.get("/cases/{case_id}/jobs")
    def list_jobs(
        case_id: str,
        limit: int = 100,
        context: RequestContext = Depends(current_context),
    ) -> list[dict[str, Any]]:
        try:
            return [
                job.to_dict()
                for job in job_repository.list_jobs(
                    tenant_id=context.tenant_id,
                    case_id=case_id,
                    limit=limit,
                )
            ]
        except JobCaseNotFoundError as exc:
            raise HTTPException(status_code=404, detail="case not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/cases/{case_id}/jobs/{job_id}")
    def get_job(
        case_id: str,
        job_id: str,
        context: RequestContext = Depends(current_context),
    ) -> dict[str, Any]:
        job = job_repository.get_job(
            tenant_id=context.tenant_id,
            case_id=case_id,
            job_id=job_id,
        )
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")
        return job.to_dict()

    @app.post("/cases/{case_id}/jobs/{job_id}/cancel")
    def cancel_job(
        case_id: str,
        job_id: str,
        context: RequestContext = Depends(current_context),
    ) -> dict[str, Any]:
        try:
            job = job_repository.request_cancel(
                tenant_id=context.tenant_id,
                case_id=case_id,
                job_id=job_id,
            )
        except JobNotFoundError as exc:
            raise HTTPException(status_code=404, detail="job not found") from exc
        return job.to_dict()

    return app


def create_app_from_env() -> FastAPI:
    """Build the local development app; production must inject trusted identity."""
    environment = os.environ.get("CEE_ENVIRONMENT", "development").lower()
    if environment != "development":
        raise RuntimeError(
            "create_app_from_env is development-only; production must inject trusted identity"
        )

    database_url = os.environ.get("CEE_DATABASE_URL")
    tenant_id = os.environ.get("CEE_DEV_TENANT_ID")
    actor_id = os.environ.get("CEE_DEV_ACTOR_ID", "local-developer")
    tenant_name = os.environ.get("CEE_DEV_TENANT_NAME", "CEE Development Tenant")
    if not database_url or not tenant_id:
        raise RuntimeError(
            "CEE_DATABASE_URL and CEE_DEV_TENANT_ID are required for local development"
        )

    engine = build_engine(database_url)
    session_factory = build_session_factory(engine)
    repository = ArtifactRepository(session_factory)
    repository.ensure_tenant(tenant_id, tenant_name)

    storage_root = os.environ.get("CEE_ARTIFACT_ROOT", ".cee-data/artifacts")
    app = create_app(
        session_factory=session_factory,
        storage=LocalFilesystemArtifactStorage(Path(storage_root)),
        context_provider=lambda: RequestContext(
            tenant_id=tenant_id,
            actor_id=actor_id,
        ),
        orphan_grace_period_seconds=float(
            os.environ.get("CEE_ORPHAN_GRACE_PERIOD_SECONDS", "300")
        ),
        shutdown_callback=engine.dispose,
    )
    return app
