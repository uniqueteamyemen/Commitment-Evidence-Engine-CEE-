"""HTTP application boundary for CEE cases and artifact intake.

Tenant and actor identity are injected by a trusted server-side context provider.
The API is transport-only for artifact behavior: SQL transactions, byte integrity,
deduplication, and idempotency are owned by artifact product layers.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..artifacts.repository import ArtifactRepository
from ..artifacts.service import (
    ArtifactIntakeService,
    ArtifactNotFoundError,
    CaseNotFoundError,
    EmptyArtifactError,
    IdempotencyConflictError,
    UploadConflictError,
    UploadTooLargeError,
)
from ..artifacts.store import ArtifactIntegrityError, ArtifactStore
from ..persistence.database import build_engine, build_session_factory
from ..persistence.models import CaseRow, TenantRow
from ..storage import ArtifactStorage, LocalFilesystemArtifactStorage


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


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_app(
    *,
    session_factory: Any,
    storage: ArtifactStorage | ArtifactStore,
    context_provider: Callable[[], RequestContext],
    max_upload_bytes: int = 25 * 1024 * 1024,
    on_shutdown: Callable[[], None] | None = None,
) -> FastAPI:
    """Create the API using explicit persistence, storage, and identity boundaries."""
    if max_upload_bytes <= 0:
        raise ValueError("max_upload_bytes must be positive")

    artifact_store = storage if isinstance(storage, ArtifactStore) else ArtifactStore(storage)
    artifact_repository = ArtifactRepository(session_factory)
    artifact_service = ArtifactIntakeService(
        artifact_repository,
        artifact_store,
        max_upload_bytes=max_upload_bytes,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            yield
        finally:
            if on_shutdown is not None:
                on_shutdown()

    app = FastAPI(
        title="Commitment Evidence Engine API",
        version="0.1.0",
        description="Tenant-scoped case and evidence-file intake API.",
        lifespan=lifespan,
    )
    app.state.artifact_store = artifact_store
    app.state.artifact_repository = artifact_repository
    app.state.artifact_service = artifact_service

    def current_context() -> RequestContext:
        try:
            context = context_provider()
        except Exception as exc:
            raise HTTPException(
                status_code=401,
                detail="trusted request identity unavailable",
            ) from exc
        if not isinstance(context, RequestContext):
            raise HTTPException(status_code=500, detail="invalid request context provider")
        return context

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "cee-api"}

    @app.post("/cases", response_model=CaseResponse, status_code=201)
    def create_case(
        request: CaseCreateRequest,
        context: RequestContext = Depends(current_context),
    ) -> dict[str, Any]:
        case_id = f"case-{uuid4().hex}"
        created_at = _now()
        with session_factory() as session, session.begin():
            tenant = session.execute(
                select(TenantRow).where(TenantRow.tenant_id == context.tenant_id)
            ).scalar_one_or_none()
            if tenant is None:
                raise HTTPException(status_code=403, detail="tenant is not provisioned")
            row = CaseRow(
                case_id=case_id,
                tenant_id=context.tenant_id,
                created_by=context.actor_id,
                title=request.title.strip(),
                profile_id=request.profile_id.strip(),
                profile_version=request.profile_version.strip(),
                state="draft",
                created_at=created_at,
            )
            session.add(row)
        return {
            "case_id": case_id,
            "tenant_id": context.tenant_id,
            "title": request.title.strip(),
            "profile_id": request.profile_id.strip(),
            "profile_version": request.profile_version.strip(),
            "state": "draft",
            "created_at": created_at,
        }

    @app.get("/cases", response_model=list[CaseResponse])
    def list_cases(
        context: RequestContext = Depends(current_context),
    ) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.execute(
                select(CaseRow)
                .where(CaseRow.tenant_id == context.tenant_id)
                .order_by(CaseRow.created_at.desc(), CaseRow.case_id)
            ).scalars().all()
        return [
            {
                "case_id": row.case_id,
                "tenant_id": row.tenant_id,
                "title": row.title,
                "profile_id": row.profile_id,
                "profile_version": row.profile_version,
                "state": row.state,
                "created_at": row.created_at,
            }
            for row in rows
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
            .replace("\r", "")
            .replace("\n", "")
            .strip()[:512]
            or "upload.bin"
        )
        media_type = (file.content_type or "application/octet-stream")[:160]
        try:
            file.file.seek(0)
            result = artifact_service.upload(
                tenant_id=context.tenant_id,
                actor_id=context.actor_id,
                case_id=case_id,
                source=file.file,
                original_name=original_name,
                media_type=media_type,
                idempotency_key=idempotency_key,
            )
            return result.as_dict()
        except CaseNotFoundError as exc:
            raise HTTPException(status_code=404, detail="case not found") from exc
        except EmptyArtifactError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except UploadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except IdempotencyConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except UploadConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        finally:
            await file.close()

    @app.get("/cases/{case_id}/inputs/{input_id}")
    def get_input(
        case_id: str,
        input_id: str,
        context: RequestContext = Depends(current_context),
    ) -> dict[str, Any]:
        try:
            return artifact_service.get_input(
                tenant_id=context.tenant_id,
                case_id=case_id,
                input_id=input_id,
            ).as_dict()
        except ArtifactNotFoundError as exc:
            raise HTTPException(status_code=404, detail="input not found") from exc

    @app.get("/cases/{case_id}/artifacts/{artifact_id}")
    def get_artifact_metadata(
        case_id: str,
        artifact_id: str,
        context: RequestContext = Depends(current_context),
    ) -> dict[str, Any]:
        try:
            artifact = artifact_service.get_artifact(
                tenant_id=context.tenant_id,
                case_id=case_id,
                artifact_id=artifact_id,
            )
        except ArtifactNotFoundError as exc:
            raise HTTPException(status_code=404, detail="artifact not found") from exc
        return {
            "artifact_id": artifact.artifact_id,
            "case_id": artifact.case_id,
            "sha256": artifact.sha256,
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
            artifact, original_name, source = artifact_service.open_artifact_content(
                tenant_id=context.tenant_id,
                case_id=case_id,
                artifact_id=artifact_id,
            )
        except ArtifactNotFoundError as exc:
            raise HTTPException(status_code=404, detail="artifact not found") from exc
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=410,
                detail="stored artifact is unavailable",
            ) from exc
        except ArtifactIntegrityError as exc:
            raise HTTPException(
                status_code=500,
                detail="stored artifact failed integrity verification",
            ) from exc

        def chunks():
            try:
                while True:
                    block = source.read(64 * 1024)
                    if not block:
                        break
                    yield block
            finally:
                source.close()

        filename = quote(original_name or "download")
        headers = {
            "Content-Length": str(artifact.byte_length),
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "ETag": f'"{artifact.sha256}"',
        }
        return StreamingResponse(chunks(), media_type=artifact.media_type, headers=headers)

    return app


def create_app_from_env() -> FastAPI:
    """Build the local development app from environment configuration.

    This identity provider is deliberately development-only. Production must
    inject a verified authentication/tenant-membership provider into create_app.
    """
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
    with session_factory() as session, session.begin():
        tenant = session.execute(
            select(TenantRow).where(TenantRow.tenant_id == tenant_id)
        ).scalar_one_or_none()
        if tenant is None:
            session.add(
                TenantRow(
                    tenant_id=tenant_id,
                    name=tenant_name[:200],
                    created_at=_now(),
                )
            )

    storage_root = os.environ.get("CEE_ARTIFACT_ROOT", ".cee-data/artifacts")
    return create_app(
        session_factory=session_factory,
        storage=LocalFilesystemArtifactStorage(Path(storage_root)),
        context_provider=lambda: RequestContext(
            tenant_id=tenant_id,
            actor_id=actor_id,
        ),
        on_shutdown=engine.dispose,
    )
