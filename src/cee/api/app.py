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

from ..acquisition.repository import (
    SourcePersistenceConflict,
    SourceRegistrationConflict,
    SourceRepository,
)
from ..acquisition.service import (
    SourceAcquisitionService,
    SourceAdapterRegistry,
    register_adapter_modules,
)
from ..artifacts.repository import ArtifactRepository, TenantNotProvisionedError
from ..evidence.repository import EvidenceRepository
from ..evidence.routes import build_evidence_router
from ..evidence.service import EvidenceService
from ..matching.repository import MatchingRepository
from ..matching.routes import build_matching_router
from ..matching.service import MatchingService
from ..extraction.routes import build_extraction_router
from ..extraction.service import build_extraction_service
from ..jobs.repository import JobCaseNotFoundError, JobNotFoundError, PipelineJobRepository
from ..runtime.contracts import InputKind, InputState, JobStage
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
from ..profiles.execution import CommitmentProfileRunService
from ..profiles.routes import build_profile_run_router
from ..runtime.repository import ProfileRunRepository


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
    kind: str
    state: str
    duplicate: bool = False
    idempotent_replay: bool = False

class JobCreateRequest(BaseModel):
    stage: JobStage
    payload: dict[str, Any] = Field(default_factory=dict)
    max_attempts: int = Field(default=3, ge=1, le=10)

class SourceRegistrationRequest(BaseModel):
    source_type: str = Field(min_length=1, max_length=64)
    source_uri: str = Field(min_length=1, max_length=2048)
    options: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=160)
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



def _safe_upload_name(filename: str | None) -> str:
    name = (
        (filename or "upload.bin")
        .replace("\\", "/")
        .rsplit("/", 1)[-1]
    )
    return (
        name.replace("\r", "").replace("\n", "").strip()[:512]
        or "upload.bin"
    )


def _local_input_kind(filename: str) -> InputKind:
    if Path(filename).suffix.lower() in {".csv", ".xlsx", ".json"}:
        return InputKind.STRUCTURED_DATA
    return InputKind.FILE


def _batch_input_result(
    *,
    index: int,
    original_name: str,
    kind: InputKind,
    outcome: str,
    input_id: str | None = None,
    state: str | None = None,
    artifact_id: str | None = None,
    byte_length: int | None = None,
    sha256: str | None = None,
    duplicate: bool = False,
    idempotent_replay: bool = False,
    failure_code: str | None = None,
    failure_detail: str | None = None,
) -> dict[str, Any]:
    return {
        "index": index,
        "input_id": input_id,
        "original_name": original_name,
        "kind": kind.value,
        "outcome": outcome,
        "state": state,
        "artifact_id": artifact_id,
        "byte_length": byte_length,
        "sha256": sha256,
        "duplicate": duplicate,
        "idempotent_replay": idempotent_replay,
        "failure_code": failure_code,
        "failure_detail": failure_detail,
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
        "kind": receipt.kind,
        "state": receipt.state,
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
    software_commit_sha: str | None = None,
    source_adapter_registry: SourceAdapterRegistry | None = None,
    source_adapter_modules: tuple[str, ...] | None = None,
    source_max_attempts_ceiling: int | None = None,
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
    source_repository = SourceRepository(session_factory)
    source_service = SourceAcquisitionService(
        repository=source_repository,
        storage=storage,
        adapters=source_adapter_registry,
        default_max_requests_per_host=int(
            os.environ.get("CEE_ACQUISITION_DEFAULT_MAX_REQUESTS_PER_HOST", "100")
        ),
        max_requests_per_host_ceiling=int(
            os.environ.get("CEE_ACQUISITION_MAX_REQUESTS_PER_HOST_CEILING", "1000")
        ),
        max_attempts_ceiling=(
            source_max_attempts_ceiling
            if source_max_attempts_ceiling is not None
            else int(os.environ.get("CEE_ACQUISITION_MAX_ATTEMPTS_CEILING", "10"))
        ),
    )
    configured_adapter_modules = source_adapter_modules
    if configured_adapter_modules is None:
        configured_adapter_modules = tuple(
            item.strip()
            for item in os.environ.get("CEE_ACQUISITION_ADAPTER_MODULES", "").split(",")
            if item.strip()
        )
    register_adapter_modules(source_service, configured_adapter_modules)
    extraction_service = build_extraction_service(
        session_factory=session_factory,
        storage=storage,
        job_repository=job_repository,
    )
    evidence_repository = EvidenceRepository(session_factory)
    evidence_service = EvidenceService(
        repository=evidence_repository,
        extraction_repository=extraction_service.repository,
        store=extraction_service.store,
    )
    profile_run_repository = ProfileRunRepository(session_factory)
    configured_software_commit = (
        software_commit_sha
        or os.environ.get("CEE_SOFTWARE_COMMIT_SHA")
        or os.environ.get("GITHUB_SHA")
    )
    profile_run_service = CommitmentProfileRunService(
        repository=profile_run_repository,
        evidence_service=evidence_service,
        software_commit_sha=configured_software_commit,
    )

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

    extraction_router = build_extraction_router(extraction_service, current_context)
    evidence_router = build_evidence_router(evidence_service, current_context)
    matching_repository = MatchingRepository(session_factory)
    matching_service = MatchingService(
        repository=matching_repository,
        evidence_service=evidence_service,
        software_commit_sha=os.environ.get("CEE_SOFTWARE_COMMIT_SHA"),
    )
    matching_router = build_matching_router(matching_service, current_context)
    profile_run_router = build_profile_run_router(profile_run_service, current_context)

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
    app.state.source_repository = source_repository
    app.state.source_acquisition_service = source_service
    app.state.extraction_service = extraction_service
    app.state.evidence_repository = evidence_repository
    app.state.evidence_service = evidence_service
    app.state.profile_run_repository = profile_run_repository
    app.state.profile_run_service = profile_run_service
    app.state.software_commit_sha = configured_software_commit
    app.state.matching_repository = matching_repository
    app.state.matching_service = matching_service
    app.include_router(extraction_router)
    app.include_router(evidence_router)
    app.include_router(profile_run_router)
    app.include_router(matching_router)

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
        original_name = _safe_upload_name(file.filename)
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

    @app.get("/source-adapters")
    def list_source_adapters(
        context: RequestContext = Depends(current_context),
    ) -> list[str]:
        return list(source_service.adapters.types())

    @app.post("/cases/{case_id}/sources", status_code=202)
    def register_source(
        case_id: str,
        request: SourceRegistrationRequest,
        context: RequestContext = Depends(current_context),
    ) -> dict[str, Any]:
        try:
            registration = source_service.register_source(
                tenant_id=context.tenant_id,
                case_id=case_id,
                actor_id=context.actor_id,
                source_type=request.source_type,
                source_uri=request.source_uri,
                options=request.options,
                idempotency_key=request.idempotency_key,
                max_attempts=request.max_attempts,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="case not found") from exc
        except SourceRegistrationConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except SourcePersistenceConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        result = registration.to_dict()
        result["job"] = {
            "job_id": registration.job_row.job_id,
            "stage": registration.job_row.stage,
            "state": registration.job_row.state,
        }
        return result

    @app.get("/cases/{case_id}/inputs/{input_id}/observations")
    def list_input_observations(
        case_id: str,
        input_id: str,
        context: RequestContext = Depends(current_context),
    ) -> list[dict[str, Any]]:
        source_input = source_repository.get_input(
            tenant_id=context.tenant_id, case_id=case_id, input_id=input_id
        )
        if source_input is None:
            raise HTTPException(status_code=404, detail="input not found")
        observations = source_repository.list_observations(
            tenant_id=context.tenant_id, case_id=case_id, input_id=input_id
        )
        return [
            {
                "source_id": item.source_id,
                "source_kind": item.source_kind,
                "requested_uri": item.requested_uri,
                "final_uri": item.final_uri,
                "outcome": item.outcome,
                "checked_at": item.checked_at,
                "http_status": item.http_status,
                "record_count": item.record_count,
                "byte_count": item.byte_count,
                "extracted_char_count": item.extracted_char_count,
                "failure_code": item.failure_code,
                "details": item.observation_json,
            }
            for item in observations
        ]

    @app.post("/cases/{case_id}/inputs/batch")
    async def upload_inputs(
        case_id: str,
        files: list[UploadFile] = File(...),
        idempotency_keys: list[str] = Form(default=[]),
        context: RequestContext = Depends(current_context),
    ) -> dict[str, Any]:
        if not files:
            raise HTTPException(status_code=422, detail="at least one file is required")
        if idempotency_keys and len(idempotency_keys) != len(files):
            raise HTTPException(
                status_code=422,
                detail="provide exactly one idempotency key per file or omit them all",
            )
        keys = [
            (value.strip() or None) if value is not None else None
            for value in idempotency_keys
        ]
        supplied_keys = [key for key in keys if key]
        if len(supplied_keys) != len(set(supplied_keys)):
            raise HTTPException(
                status_code=422,
                detail="idempotency keys must be unique within a batch",
            )

        try:
            service.require_case(tenant_id=context.tenant_id, case_id=case_id)
        except CaseNotFoundError as exc:
            for upload in files:
                await upload.close()
            raise HTTPException(status_code=404, detail="case not found") from exc
        results: list[dict[str, Any]] = []
        for index, upload in enumerate(files):
            original_name = _safe_upload_name(upload.filename)
            media_type = (upload.content_type or "application/octet-stream")[:160]
            kind = _local_input_kind(original_name)
            key = keys[index] if keys else None
            try:
                upload.file.seek(0)
                receipt = service.upload_input(
                    tenant_id=context.tenant_id,
                    actor_id=context.actor_id,
                    case_id=case_id,
                    source=upload.file,
                    original_name=original_name,
                    media_type=media_type,
                    idempotency_key=key,
                    input_kind=kind,
                )
                results.append(
                    _batch_input_result(
                        index=index,
                        original_name=original_name,
                        kind=kind,
                        outcome="replayed" if receipt.idempotent_replay else "acquired",
                        input_id=receipt.input_id,
                        state=receipt.state,
                        artifact_id=receipt.artifact_id,
                        byte_length=receipt.byte_length,
                        sha256=receipt.sha256,
                        duplicate=receipt.duplicate,
                        idempotent_replay=receipt.idempotent_replay,
                    )
                )
            except (EmptyUploadError, UploadTooLargeError) as exc:
                failure_code = (
                    "EMPTY_UPLOAD" if isinstance(exc, EmptyUploadError)
                    else "UPLOAD_TOO_LARGE"
                )
                failure_detail = str(exc)[:500]
                row, created = service.record_failed_input(
                    tenant_id=context.tenant_id,
                    actor_id=context.actor_id,
                    case_id=case_id,
                    original_name=original_name,
                    media_type=media_type,
                    idempotency_key=key,
                    input_kind=kind,
                    input_state=InputState.REJECTED,
                    failure_code=failure_code,
                    failure_detail=failure_detail,
                )
                if created:
                    outcome = "rejected"
                    result_failure_code = row.failure_code or failure_code
                    result_failure_detail = row.failure_detail or failure_detail
                else:
                    # Failed inputs have no content digest. A replay cannot be
                    # proven identical, so reusing this key is a conflict.
                    outcome = "conflict"
                    result_failure_code = "IDEMPOTENCY_KEY_REUSED"
                    result_failure_detail = (
                        "The earlier rejected submission has no stored content digest; "
                        "the replay cannot be verified."
                    )
                results.append(
                    _batch_input_result(
                        index=index,
                        original_name=original_name,
                        kind=kind,
                        outcome=outcome,
                        input_id=row.input_id,
                        state=row.state,
                        failure_code=result_failure_code,
                        failure_detail=result_failure_detail,
                        idempotent_replay=False,
                    )
                )
            except IdempotencyConflictError:
                previous = (
                    service.get_input_by_idempotency_key(
                        tenant_id=context.tenant_id,
                        case_id=case_id,
                        idempotency_key=key,
                    )
                    if key else None
                )
                results.append(
                    _batch_input_result(
                        index=index,
                        original_name=original_name,
                        kind=kind,
                        outcome="conflict",
                        input_id=previous.input_id if previous else None,
                        state=previous.state if previous else None,
                        failure_code="IDEMPOTENCY_KEY_REUSED",
                        failure_detail="This idempotency key is already associated with a different file.",
                    )
                )
            except PersistenceConflictError:
                previous = (
                    service.get_input_by_idempotency_key(
                        tenant_id=context.tenant_id,
                        case_id=case_id,
                        idempotency_key=key,
                    )
                    if key else None
                )
                if previous is not None:
                    results.append(
                        _batch_input_result(
                            index=index,
                            original_name=original_name,
                            kind=kind,
                            outcome="conflict",
                            input_id=previous.input_id,
                            state=previous.state,
                            failure_code="IDEMPOTENCY_KEY_REUSED",
                            failure_detail=(
                                "The earlier submission has no verified artifact digest; "
                                "the replay cannot be verified."
                            ),
                            idempotent_replay=False,
                        )
                    )
                else:
                    row, created = service.record_failed_input(
                        tenant_id=context.tenant_id,
                        actor_id=context.actor_id,
                        case_id=case_id,
                        original_name=original_name,
                        media_type=media_type,
                        idempotency_key=key,
                        input_kind=kind,
                        input_state=InputState.FAILED,
                        failure_code="PERSISTENCE_CONFLICT",
                        failure_detail="The input could not be committed to the case.",
                    )
                    results.append(
                        _batch_input_result(
                            index=index,
                            original_name=original_name,
                            kind=kind,
                            outcome="failed" if created else "conflict",
                            input_id=row.input_id,
                            state=row.state,
                            failure_code=(
                                row.failure_code if created else "IDEMPOTENCY_KEY_REUSED"
                            ),
                            failure_detail=(
                                row.failure_detail if created else
                                "The earlier failed submission has no verified artifact digest; "
                                "the replay cannot be verified."
                            ),
                            idempotent_replay=False,
                        )
                    )
            except (ArtifactIntegrityError, OSError):
                logger.exception("CEE batch input artifact storage failed")
                row, created = service.record_failed_input(
                    tenant_id=context.tenant_id,
                    actor_id=context.actor_id,
                    case_id=case_id,
                    original_name=original_name,
                    media_type=media_type,
                    idempotency_key=key,
                    input_kind=kind,
                    input_state=InputState.FAILED,
                    failure_code="ARTIFACT_STORAGE_FAILURE",
                    failure_detail="The original file could not be stored.",
                )
                if created:
                    outcome = "failed"
                    result_failure_code = row.failure_code or "ARTIFACT_STORAGE_FAILURE"
                    result_failure_detail = row.failure_detail or "The original file could not be stored."
                else:
                    outcome = "conflict"
                    result_failure_code = "IDEMPOTENCY_KEY_REUSED"
                    result_failure_detail = (
                        "The earlier failed submission has no verified artifact digest; "
                        "the replay cannot be verified."
                    )
                results.append(
                    _batch_input_result(
                        index=index,
                        original_name=original_name,
                        kind=kind,
                        outcome=outcome,
                        input_id=row.input_id,
                        state=row.state,
                        failure_code=result_failure_code,
                        failure_detail=result_failure_detail,
                        idempotent_replay=not created,
                    )
                )
            finally:
                await upload.close()

        outcomes = [item["outcome"] for item in results]
        summary = {
            "total": len(results),
            "acquired": sum(
                result["outcome"] == "acquired"
                or (
                    result["outcome"] == "replayed"
                    and result["state"] == InputState.ACQUIRED.value
                )
                for result in results
            ),
            "rejected": sum(item == "rejected" for item in outcomes),
            "failed": sum(item == "failed" for item in outcomes),
            "conflicts": sum(item == "conflict" for item in outcomes),
            "replayed": sum(item == "replayed" for item in outcomes),
        }
        return {"case_id": case_id, "summary": summary, "results": results}

    @app.get("/cases/{case_id}/inputs")
    def list_inputs(
        case_id: str,
        limit: int = 100,
        context: RequestContext = Depends(current_context),
    ) -> list[dict[str, Any]]:
        try:
            rows = service.list_inputs(
                tenant_id=context.tenant_id,
                case_id=case_id,
                limit=limit,
            )
        except CaseNotFoundError as exc:
            raise HTTPException(status_code=404, detail="case not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return [
            {
                "input_id": input_row.input_id,
                "case_id": input_row.case_id,
                "kind": input_row.kind,
                "original_name": input_row.original_name,
                "source_uri": input_row.source_uri,
                "declared_media_type": input_row.declared_media_type,
                "state": input_row.state,
                "failure_code": input_row.failure_code,
                "failure_detail": input_row.failure_detail,
                "submitted_at": input_row.submitted_at,
                "artifact_id": artifact.artifact_id if artifact else None,
                "sha256": artifact.artifact_sha256 if artifact else None,
                "byte_length": artifact.byte_length if artifact else None,
            }
            for input_row, artifact in rows
        ]

    @app.get("/cases/{case_id}/inputs/{input_id}")
    def get_input(
        case_id: str,
        input_id: str,
        context: RequestContext = Depends(current_context),
    ) -> dict[str, Any]:
        input_row = source_repository.get_input(
            tenant_id=context.tenant_id, case_id=case_id, input_id=input_id
        )
        if input_row is None:
            raise HTTPException(status_code=404, detail="input not found")
        pair = service.repository.get_input_and_artifact(
            tenant_id=context.tenant_id, case_id=case_id, input_id=input_id
        )
        artifact = pair[1] if pair is not None else None
        if pair is not None:
            receipt = service.get_input(
                tenant_id=context.tenant_id, case_id=case_id, input_id=input_id
            )
            response = _upload_response(receipt)
            response["source_uri"] = input_row.source_uri
            return response
        return {
            "input_id": input_row.input_id,
            "case_id": input_row.case_id,
            "kind": input_row.kind,
            "original_name": input_row.original_name,
            "source_uri": input_row.source_uri,
            "declared_media_type": input_row.declared_media_type,
            "state": input_row.state,
            "failure_code": input_row.failure_code,
            "failure_detail": input_row.failure_detail,
            "artifact_id": artifact.artifact_id if artifact else None,
            "sha256": artifact.artifact_sha256 if artifact else None,
            "byte_length": artifact.byte_length if artifact else None,
        }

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
