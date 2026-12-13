"""Tenant-scoped MySQL repository for cases, inputs, and artifacts."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..persistence.models import (
    ArtifactRow,
    CaseInputRow,
    CaseRow,
    InputArtifactRow,
    SourceObservationRow,
    TenantRow,
)


class TenantNotProvisionedError(LookupError):
    """The trusted tenant identity is not registered in the database."""


class ArtifactRepository:
    """Encapsulate all SQL access used by the file-intake service."""

    def __init__(self, session_factory: Any) -> None:
        self._session_factory = session_factory

    def ensure_tenant(self, tenant_id: str, name: str) -> None:
        with self._session_factory() as session, session.begin():
            tenant = session.execute(
                select(TenantRow).where(TenantRow.tenant_id == tenant_id)
            ).scalar_one_or_none()
            if tenant is None:
                session.add(
                    TenantRow(
                        tenant_id=tenant_id,
                        name=name[:200],
                        created_at=datetime.now(timezone.utc),
                    )
                )

    def create_case(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        title: str,
        profile_id: str,
        profile_version: str,
        case_id: str,
    ) -> CaseRow:
        with self._session_factory() as session, session.begin():
            tenant = session.execute(
                select(TenantRow).where(TenantRow.tenant_id == tenant_id)
            ).scalar_one_or_none()
            if tenant is None:
                raise TenantNotProvisionedError(tenant_id)
            row = CaseRow(
                case_id=case_id,
                tenant_id=tenant_id,
                created_by=actor_id,
                title=title,
                profile_id=profile_id,
                profile_version=profile_version,
                state="draft",
                created_at=datetime.now(timezone.utc),
            )
            session.add(row)
            session.flush()
            return row

    def list_cases(self, *, tenant_id: str) -> list[CaseRow]:
        with self._session_factory() as session:
            return list(
                session.execute(
                    select(CaseRow)
                    .where(CaseRow.tenant_id == tenant_id)
                    .order_by(CaseRow.created_at.desc(), CaseRow.case_id)
                ).scalars().all()
            )

    def get_case(self, *, tenant_id: str, case_id: str) -> CaseRow | None:
        with self._session_factory() as session:
            return session.execute(
                select(CaseRow).where(
                    CaseRow.tenant_id == tenant_id,
                    CaseRow.case_id == case_id,
                )
            ).scalar_one_or_none()

    def get_input_by_idempotency_key(
        self, *, tenant_id: str, case_id: str, idempotency_key: str
    ) -> CaseInputRow | None:
        with self._session_factory() as session:
            return session.execute(
                select(CaseInputRow).where(
                    CaseInputRow.tenant_id == tenant_id,
                    CaseInputRow.case_id == case_id,
                    CaseInputRow.idempotency_key == idempotency_key,
                )
            ).scalar_one_or_none()

    def create_input_record(self, *, input_row: CaseInputRow) -> CaseInputRow:
        """Persist an input outcome that has no artifact (for rejected/failed intake)."""
        with self._session_factory() as session, session.begin():
            case = session.execute(
                select(CaseRow.case_id).where(
                    CaseRow.tenant_id == input_row.tenant_id,
                    CaseRow.case_id == input_row.case_id,
                )
            ).scalar_one_or_none()
            if case is None:
                raise LookupError("case is not available in the scoped tenant")
            session.add(input_row)
            session.flush()
            return input_row

    def list_inputs(
        self, *, tenant_id: str, case_id: str, limit: int = 100
    ) -> list[tuple[CaseInputRow, ArtifactRow | None]]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 250:
            raise ValueError("limit must be between 1 and 250")
        with self._session_factory() as session:
            case = session.execute(
                select(CaseRow.case_id).where(
                    CaseRow.tenant_id == tenant_id,
                    CaseRow.case_id == case_id,
                )
            ).scalar_one_or_none()
            if case is None:
                return []
            inputs = session.execute(
                select(CaseInputRow)
                .where(
                    CaseInputRow.tenant_id == tenant_id,
                    CaseInputRow.case_id == case_id,
                )
                .order_by(CaseInputRow.submitted_at.desc(), CaseInputRow.input_id)
                .limit(limit)
            ).scalars().all()
            return [
                (
                    input_row,
                    self._artifact_for_input(
                        session,
                        tenant_id=tenant_id,
                        case_id=case_id,
                        input_id=input_row.input_id,
                    ),
                )
                for input_row in inputs
            ]

    @staticmethod
    def _artifact_for_input(
        session: Session,
        *,
        tenant_id: str,
        case_id: str,
        input_id: str,
    ) -> ArtifactRow | None:
        link = session.execute(
            select(InputArtifactRow).where(
                InputArtifactRow.tenant_id == tenant_id,
                InputArtifactRow.case_id == case_id,
                InputArtifactRow.input_id == input_id,
            ).order_by(InputArtifactRow.linked_at, InputArtifactRow.artifact_id)
        ).scalars().first()
        if link is None:
            return None
        return session.execute(
            select(ArtifactRow).where(
                ArtifactRow.tenant_id == tenant_id,
                ArtifactRow.case_id == case_id,
                ArtifactRow.artifact_id == link.artifact_id,
            )
        ).scalar_one_or_none()

    def find_by_idempotency_key(
        self,
        *,
        tenant_id: str,
        case_id: str,
        idempotency_key: str,
    ) -> tuple[CaseInputRow, ArtifactRow | None] | None:
        with self._session_factory() as session:
            input_row = session.execute(
                select(CaseInputRow).where(
                    CaseInputRow.tenant_id == tenant_id,
                    CaseInputRow.case_id == case_id,
                    CaseInputRow.idempotency_key == idempotency_key,
                )
            ).scalar_one_or_none()
            if input_row is None:
                return None
            artifact = self._artifact_for_input(
                session,
                tenant_id=tenant_id,
                case_id=case_id,
                input_id=input_row.input_id,
            )
            return input_row, artifact

    def find_artifact_by_digest(
        self,
        *,
        tenant_id: str,
        case_id: str,
        sha256: str,
    ) -> ArtifactRow | None:
        with self._session_factory() as session:
            return session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_sha256 == sha256,
                )
            ).scalar_one_or_none()

    def create_input_link(
        self,
        *,
        input_row: CaseInputRow,
        artifact_id: str,
        relation_kind: str,
        source_observation: SourceObservationRow | None = None,
    ) -> CaseInputRow:
        with self._session_factory() as session, session.begin():
            artifact = session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == input_row.tenant_id,
                    ArtifactRow.case_id == input_row.case_id,
                    ArtifactRow.artifact_id == artifact_id,
                )
            ).scalar_one_or_none()
            if artifact is None:
                raise LookupError("artifact is not available in the scoped case")
            session.add(input_row)
            session.flush()
            session.add(
                InputArtifactRow(
                    tenant_id=input_row.tenant_id,
                    case_id=input_row.case_id,
                    input_id=input_row.input_id,
                    artifact_id=artifact_id,
                    relation_kind=relation_kind,
                    linked_at=datetime.now(timezone.utc),
                )
            )
            if source_observation is not None:
                session.add(source_observation)
            session.flush()
            return input_row

    def persist_new_artifact(
        self,
        *,
        input_row: CaseInputRow,
        artifact_row: ArtifactRow,
    ) -> tuple[CaseInputRow, ArtifactRow]:
        """Commit artifact metadata and the submission link in one DB transaction."""
        with self._session_factory() as session, session.begin():
            case = session.execute(
                select(CaseRow).where(
                    CaseRow.tenant_id == artifact_row.tenant_id,
                    CaseRow.case_id == artifact_row.case_id,
                )
            ).scalar_one_or_none()
            if case is None:
                raise LookupError("case is not available in the scoped tenant")
            session.add(input_row)
            session.add(artifact_row)
            session.flush()
            session.add(
                InputArtifactRow(
                    tenant_id=artifact_row.tenant_id,
                    case_id=artifact_row.case_id,
                    input_id=input_row.input_id,
                    artifact_id=artifact_row.artifact_id,
                    relation_kind="original_input",
                    linked_at=datetime.now(timezone.utc),
                )
            )
            now = artifact_row.created_at or datetime.now(timezone.utc)
            session.add(SourceObservationRow(
                source_id=f"source-{uuid4().hex}",
                tenant_id=input_row.tenant_id,
                case_id=input_row.case_id,
                input_id=input_row.input_id,
                source_kind="file_upload",
                requested_uri=None,
                final_uri=None,
                outcome="acquired",
                checked_at=now,
                http_status=None,
                record_count=None,
                byte_count=artifact_row.byte_length,
                extracted_char_count=None,
                failure_code=None,
                observation_json={
                    "artifact_id": artifact_row.artifact_id,
                    "sha256": artifact_row.artifact_sha256,
                    "byte_length": artifact_row.byte_length,
                    "media_type": artifact_row.media_type,
                    "original_name": input_row.original_name,
                    "input_kind": input_row.kind,
                    "capture_method": "api_upload",
                    "duplicate_of_existing": False,
                },
                created_at=now,
            ))
            session.flush()
            return input_row, artifact_row

    def get_input_and_artifact(
        self,
        *,
        tenant_id: str,
        case_id: str,
        input_id: str,
    ) -> tuple[CaseInputRow, ArtifactRow] | None:
        with self._session_factory() as session:
            input_row = session.execute(
                select(CaseInputRow).where(
                    CaseInputRow.tenant_id == tenant_id,
                    CaseInputRow.case_id == case_id,
                    CaseInputRow.input_id == input_id,
                )
            ).scalar_one_or_none()
            if input_row is None:
                return None
            artifact = self._artifact_for_input(
                session,
                tenant_id=tenant_id,
                case_id=case_id,
                input_id=input_id,
            )
            if artifact is None:
                return None
            return input_row, artifact

    def get_artifact_for_download(
        self,
        *,
        tenant_id: str,
        case_id: str,
        artifact_id: str,
    ) -> tuple[ArtifactRow, CaseInputRow | None] | None:
        with self._session_factory() as session:
            artifact = session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_id == artifact_id,
                )
            ).scalar_one_or_none()
            if artifact is None:
                return None
            input_row = session.execute(
                select(CaseInputRow)
                .join(
                    InputArtifactRow,
                    (CaseInputRow.tenant_id == InputArtifactRow.tenant_id)
                    & (CaseInputRow.case_id == InputArtifactRow.case_id)
                    & (CaseInputRow.input_id == InputArtifactRow.input_id),
                )
                .where(
                    InputArtifactRow.tenant_id == tenant_id,
                    InputArtifactRow.case_id == case_id,
                    InputArtifactRow.artifact_id == artifact_id,
                )
                .order_by(CaseInputRow.submitted_at, CaseInputRow.input_id)
            ).scalars().first()
            return artifact, input_row

    def get_artifact_metadata(
        self, *, tenant_id: str, case_id: str, artifact_id: str
    ) -> ArtifactRow | None:
        with self._session_factory() as session:
            return session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_id == artifact_id,
                )
            ).scalar_one_or_none()

    def referenced_storage_keys(self) -> set[str]:
        with self._session_factory() as session:
            return set(
                session.execute(select(ArtifactRow.storage_key)).scalars().all()
            )
