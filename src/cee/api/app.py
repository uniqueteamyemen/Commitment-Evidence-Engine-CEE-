"""HTTP application boundary for cases and file intake.

Tenant and actor identity are injected by a trusted server-side context provider.
The API never trusts a tenant identifier from request bodies or query strings.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import tempfile
from typing import Any, Callable
from urllib.parse import quote
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..persistence.database import build_engine, build_session_factory
from ..persistence.models import (
    ArtifactRow,
    CaseInputRow,
    CaseRow,
    InputArtifactRow,
    TenantRow,
)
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


def _artifact_for_input(
    session: Session, *, tenant_id: str, case_id: str, input_id: str
) -> ArtifactRow | None:
    link = session.execute(
        select(InputArtifactRow).where(
            InputArtifactRow.tenant_id == tenant_id,
            InputArtifactRow.case_id == case_id,
            InputArtifactRow.input_id == input_id,
        )
    ).scalar_one_or_none()
    if link is None:
        return None
    return session.execute(
        select(ArtifactRow).where(
            ArtifactRow.tenant_id == tenant_id,
            ArtifactRow.case_id == case_id,
            ArtifactRow.artifact_id == link.artifact_id,
        )
    ).scalar_one_or_none()


def _upload_response(
    input_row: CaseInputRow,
    artifact: ArtifactRow,
    *,
    duplicate: bool,
    idempotent_replay: bool = False,
) -> dict[str, Any]:
    return {
        "input_id": input_row.input_id,
        "case_id": input_row.case_id,
        "artifact_id": artifact.artifact_id,
        "original_name": input_row.original_name or "",
        "media_type": artifact.media_type,
        "byte_length": artifact.byte_length,
        "sha256": artifact.artifact_sha256,
        "duplicate": duplicate,
        "idempotent_replay": idempotent_replay,
    }


def create_app(
    *,
    session_factory: Any,
    storage: ArtifactStorage,
    context_provider: Callable[[], RequestContext],
    max_upload_bytes: int = 25 * 1024 * 1024,
) -> FastAPI:
    """Create an API app with explicit database, storage, and identity boundaries."""
    if max_upload_bytes <= 0:
        raise ValueError("max_upload_bytes must be positive")

    app = FastAPI(
        title="Commitment Evidence Engine API",
        version="0.1.0",
        description="Tenant-scoped case and evidence-file intake API.",
    )

    def current_context() -> RequestContext:
        try:
            context = context_provider()
        except Exception as exc:
            raise HTTPException(status_code=401, detail="trusted request identity unavailable") from exc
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
        original_name = (file.filename or "upload.bin").replace("\\", "/").rsplit("/", 1)[-1]
        original_name = original_name.replace("\r", "").replace("\n", "").strip()[:512]
        if not original_name:
            original_name = "upload.bin"
        media_type = (file.content_type or "application/octet-stream")[:160]
        key = idempotency_key.strip() if idempotency_key else None
        if key == "":
            key = None

        spool = tempfile.SpooledTemporaryFile(max_size=5 * 1024 * 1024, mode="w+b")
        digest = hashlib.sha256()
        byte_length = 0
        try:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                byte_length += len(chunk)
                if byte_length > max_upload_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"file exceeds maximum size of {max_upload_bytes} bytes",
                    )
                digest.update(chunk)
                spool.write(chunk)
            if byte_length == 0:
                raise HTTPException(status_code=422, detail="empty files are not accepted")
            spool.seek(0)
            sha256 = digest.hexdigest()

            with session_factory() as session:
                case = session.execute(
                    select(CaseRow).where(
                        CaseRow.tenant_id == context.tenant_id,
                        CaseRow.case_id == case_id,
                    )
                ).scalar_one_or_none()
                if case is None:
                    raise HTTPException(status_code=404, detail="case not found")

                if key:
                    previous = session.execute(
                        select(CaseInputRow).where(
                            CaseInputRow.tenant_id == context.tenant_id,
                            CaseInputRow.case_id == case_id,
                            CaseInputRow.idempotency_key == key,
                        )
                    ).scalar_one_or_none()
                    if previous is not None:
                        previous_artifact = _artifact_for_input(
                            session,
                            tenant_id=context.tenant_id,
                            case_id=case_id,
                            input_id=previous.input_id,
                        )
                        if previous_artifact is None:
                            raise HTTPException(status_code=409, detail="idempotent input has no artifact")
                        if previous_artifact.artifact_sha256 != sha256:
                            raise HTTPException(
                                status_code=409,
                                detail="idempotency key was already used with different file bytes",
                            )
                        return _upload_response(
                            previous, previous_artifact,
                            duplicate=False, idempotent_replay=True,
                        )

                existing_artifact = session.execute(
                    select(ArtifactRow).where(
                        ArtifactRow.tenant_id == context.tenant_id,
                        ArtifactRow.case_id == case_id,
                        ArtifactRow.artifact_sha256 == sha256,
                    )
                ).scalar_one_or_none()

            input_id = f"input-{uuid4().hex}"
            input_row = CaseInputRow(
                input_id=input_id,
                tenant_id=context.tenant_id,
                case_id=case_id,
                submitted_by=context.actor_id,
                kind="file",
                submitted_at=_now(),
                original_name=original_name,
                declared_media_type=media_type,
                idempotency_key=key,
                state="acquired",
            )

            if existing_artifact is not None:
                with session_factory() as session, session.begin():
                    session.add(input_row)
                    session.flush()
                    session.add(InputArtifactRow(
                        tenant_id=context.tenant_id,
                        case_id=case_id,
                        input_id=input_id,
                        artifact_id=existing_artifact.artifact_id,
                        relation_kind="duplicate_of_existing",
                        linked_at=_now(),
                    ))
                return _upload_response(
                    input_row, existing_artifact, duplicate=True
                )

            artifact_id = f"artifact-{uuid4().hex}"
            tenant_storage_id = hashlib.sha256(
                context.tenant_id.encode("utf-8")
            ).hexdigest()
            storage_key = (
                f"tenants/{tenant_storage_id}/cases/{case_id}/artifacts/{artifact_id}"
            )
            spool.seek(0)
            storage.put(storage_key, spool)
            try:
                artifact_row = ArtifactRow(
                    artifact_id=artifact_id,
                    tenant_id=context.tenant_id,
                    case_id=case_id,
                    artifact_sha256=sha256,
                    storage_key=storage_key,
                    artifact_kind="original_input",
                    media_type=media_type,
                    byte_length=byte_length,
                    source_uri=None,
                    source_locator={"capture": "api_upload"},
                    parent_artifact_id=None,
                    created_at=_now(),
                )
                with session_factory() as session, session.begin():
                    # Recheck case existence inside the write transaction.
                    case = session.execute(
                        select(CaseRow).where(
                            CaseRow.tenant_id == context.tenant_id,
                            CaseRow.case_id == case_id,
                        )
                    ).scalar_one_or_none()
                    if case is None:
                        raise HTTPException(status_code=404, detail="case not found")
                    session.add(input_row)
                    session.add(artifact_row)
                    session.flush()
                    session.add(InputArtifactRow(
                        tenant_id=context.tenant_id,
                        case_id=case_id,
                        input_id=input_id,
                        artifact_id=artifact_id,
                        relation_kind="original_input",
                        linked_at=_now(),
                    ))
                return _upload_response(input_row, artifact_row, duplicate=False)
            except IntegrityError:
                storage.delete(storage_key)
                # Resolve concurrent idempotent retries before the content-dedup case.
                with session_factory() as session:
                    if key:
                        raced_input = session.execute(
                            select(CaseInputRow).where(
                                CaseInputRow.tenant_id == context.tenant_id,
                                CaseInputRow.case_id == case_id,
                                CaseInputRow.idempotency_key == key,
                            )
                        ).scalar_one_or_none()
                        if raced_input is not None:
                            raced_artifact = _artifact_for_input(
                                session,
                                tenant_id=context.tenant_id,
                                case_id=case_id,
                                input_id=raced_input.input_id,
                            )
                            if raced_artifact is not None:
                                if raced_artifact.artifact_sha256 != sha256:
                                    raise HTTPException(
                                        status_code=409,
                                        detail="idempotency key was concurrently used with different file bytes",
                                    )
                                return _upload_response(
                                    raced_input,
                                    raced_artifact,
                                    duplicate=False,
                                    idempotent_replay=True,
                                )
                    # A concurrent request may have inserted the same digest first.
                    winner = session.execute(
                        select(ArtifactRow).where(
                            ArtifactRow.tenant_id == context.tenant_id,
                            ArtifactRow.case_id == case_id,
                            ArtifactRow.artifact_sha256 == sha256,
                        )
                    ).scalar_one_or_none()
                if winner is None:
                    raise HTTPException(
                        status_code=409,
                        detail="upload conflicts with an existing input or database constraint",
                    )
                with session_factory() as session, session.begin():
                    session.add(input_row)
                    session.flush()
                    session.add(InputArtifactRow(
                        tenant_id=context.tenant_id,
                        case_id=case_id,
                        input_id=input_id,
                        artifact_id=winner.artifact_id,
                        relation_kind="duplicate_of_existing",
                        linked_at=_now(),
                    ))
                return _upload_response(input_row, winner, duplicate=True)
            except BaseException:
                storage.delete(storage_key)
                raise
        finally:
            spool.close()
            await file.close()

    @app.get("/cases/{case_id}/inputs/{input_id}")
    def get_input(
        case_id: str,
        input_id: str,
        context: RequestContext = Depends(current_context),
    ) -> dict[str, Any]:
        with session_factory() as session:
            input_row = session.execute(
                select(CaseInputRow).where(
                    CaseInputRow.tenant_id == context.tenant_id,
                    CaseInputRow.case_id == case_id,
                    CaseInputRow.input_id == input_id,
                )
            ).scalar_one_or_none()
            if input_row is None:
                raise HTTPException(status_code=404, detail="input not found")
            artifact = _artifact_for_input(
                session,
                tenant_id=context.tenant_id,
                case_id=case_id,
                input_id=input_id,
            )
            if artifact is None:
                raise HTTPException(status_code=404, detail="input artifact not found")
        return _upload_response(input_row, artifact, duplicate=False)

    @app.get("/cases/{case_id}/artifacts/{artifact_id}")
    def get_artifact_metadata(
        case_id: str,
        artifact_id: str,
        context: RequestContext = Depends(current_context),
    ) -> dict[str, Any]:
        with session_factory() as session:
            artifact = session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == context.tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_id == artifact_id,
                )
            ).scalar_one_or_none()
        if artifact is None:
            raise HTTPException(status_code=404, detail="artifact not found")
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
        with session_factory() as session:
            artifact = session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == context.tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_id == artifact_id,
                )
            ).scalar_one_or_none()
            input_row = session.execute(
                select(CaseInputRow)
                .join(
                    InputArtifactRow,
                    (CaseInputRow.tenant_id == InputArtifactRow.tenant_id)
                    & (CaseInputRow.case_id == InputArtifactRow.case_id)
                    & (CaseInputRow.input_id == InputArtifactRow.input_id),
                )
                .where(
                    InputArtifactRow.tenant_id == context.tenant_id,
                    InputArtifactRow.case_id == case_id,
                    InputArtifactRow.artifact_id == artifact_id,
                )
                .order_by(CaseInputRow.submitted_at, CaseInputRow.input_id)
            ).scalars().first()
        if artifact is None:
            raise HTTPException(status_code=404, detail="artifact not found")
        try:
            source = storage.open(artifact.storage_key)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=410, detail="stored artifact is unavailable") from exc

        # Verify the stored object before sending any response bytes. The
        # storage contract returns a seekable binary stream so the same opened
        # object can be rewound after verification (avoiding a second-open race).
        retrieved_digest = hashlib.sha256()
        retrieved_length = 0
        try:
            while True:
                block = source.read(1024 * 1024)
                if not block:
                    break
                retrieved_length += len(block)
                retrieved_digest.update(block)
            if (
                retrieved_length != artifact.byte_length
                or retrieved_digest.hexdigest() != artifact.artifact_sha256
            ):
                source.close()
                raise HTTPException(
                    status_code=500,
                    detail="stored artifact failed integrity verification",
                )
            source.seek(0)
        except HTTPException:
            raise
        except Exception as exc:
            source.close()
            raise HTTPException(
                status_code=500,
                detail="stored artifact could not be verified",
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

        filename = quote(
            input_row.original_name if input_row and input_row.original_name else "download"
        )
        headers = {
            "Content-Length": str(artifact.byte_length),
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "ETag": f'"{artifact.artifact_sha256}"',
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
            session.add(TenantRow(
                tenant_id=tenant_id,
                name=tenant_name[:200],
                created_at=_now(),
            ))

    storage_root = os.environ.get("CEE_ARTIFACT_ROOT", ".cee-data/artifacts")
    app = create_app(
        session_factory=session_factory,
        storage=LocalFilesystemArtifactStorage(Path(storage_root)),
        context_provider=lambda: RequestContext(tenant_id=tenant_id, actor_id=actor_id),
    )
    app.add_event_handler("shutdown", engine.dispose)
    return app
