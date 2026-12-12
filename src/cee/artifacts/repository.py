"""Tenant-scoped MySQL repository for artifact and input records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..persistence.models import (
    ArtifactRow,
    CaseInputRow,
    CaseRow,
    InputArtifactRow,
)


class RepositoryInvariantError(RuntimeError):
    """Raised when persisted input/artifact relationships are incomplete."""


@dataclass(frozen=True)
class ArtifactRecord:
    tenant_id: str
    case_id: str
    artifact_id: str
    sha256: str
    storage_key: str
    artifact_kind: str
    media_type: str
    byte_length: int
    created_at: datetime


@dataclass(frozen=True)
class InputRecord:
    tenant_id: str
    case_id: str
    input_id: str
    submitted_by: str
    submitted_at: datetime
    original_name: str
    media_type: str
    idempotency_key: str | None


@dataclass(frozen=True)
class UploadRecords:
    input: InputRecord
    artifact: ArtifactRecord


class ArtifactRepository:
    """Own SQLAlchemy queries and transactions for artifact intake.

    Every artifact/input lookup includes the trusted tenant and case scope.
    Returned dataclasses are detached value records, not live ORM objects.
    """

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _artifact_record(row: ArtifactRow) -> ArtifactRecord:
        return ArtifactRecord(
            tenant_id=row.tenant_id,
            case_id=row.case_id,
            artifact_id=row.artifact_id,
            sha256=row.artifact_sha256,
            storage_key=row.storage_key,
            artifact_kind=row.artifact_kind,
            media_type=row.media_type,
            byte_length=row.byte_length,
            created_at=row.created_at,
        )

    @staticmethod
    def _input_record(row: CaseInputRow) -> InputRecord:
        return InputRecord(
            tenant_id=row.tenant_id,
            case_id=row.case_id,
            input_id=row.input_id,
            submitted_by=row.submitted_by,
            submitted_at=row.submitted_at,
            original_name=row.original_name or "",
            media_type=row.declared_media_type or "application/octet-stream",
            idempotency_key=row.idempotency_key,
        )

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

    def case_exists(self, *, tenant_id: str, case_id: str) -> bool:
        with self._session_factory() as session:
            return session.execute(
                select(CaseRow.case_id).where(
                    CaseRow.tenant_id == tenant_id,
                    CaseRow.case_id == case_id,
                )
            ).scalar_one_or_none() is not None

    def find_idempotent_upload(
        self,
        *,
        tenant_id: str,
        case_id: str,
        idempotency_key: str,
    ) -> UploadRecords | None:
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
            artifact_row = self._artifact_for_input(
                session,
                tenant_id=tenant_id,
                case_id=case_id,
                input_id=input_row.input_id,
            )
            if artifact_row is None:
                raise RepositoryInvariantError(
                    "idempotent input exists without its linked artifact"
                )
            return UploadRecords(
                input=self._input_record(input_row),
                artifact=self._artifact_record(artifact_row),
            )

    def find_artifact_by_digest(
        self,
        *,
        tenant_id: str,
        case_id: str,
        sha256: str,
    ) -> ArtifactRecord | None:
        with self._session_factory() as session:
            row = session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_sha256 == sha256,
                )
            ).scalar_one_or_none()
            return self._artifact_record(row) if row is not None else None

    def create_artifact_with_input(
        self,
        *,
        artifact: ArtifactRecord,
        input_record: InputRecord,
    ) -> UploadRecords:
        with self._session_factory() as session, session.begin():
            session.add(
                CaseInputRow(
                    input_id=input_record.input_id,
                    tenant_id=input_record.tenant_id,
                    case_id=input_record.case_id,
                    submitted_by=input_record.submitted_by,
                    kind="file",
                    submitted_at=input_record.submitted_at,
                    original_name=input_record.original_name,
                    declared_media_type=input_record.media_type,
                    idempotency_key=input_record.idempotency_key,
                    state="acquired",
                )
            )
            session.add(
                ArtifactRow(
                    artifact_id=artifact.artifact_id,
                    tenant_id=artifact.tenant_id,
                    case_id=artifact.case_id,
                    artifact_sha256=artifact.sha256,
                    storage_key=artifact.storage_key,
                    artifact_kind=artifact.artifact_kind,
                    media_type=artifact.media_type,
                    byte_length=artifact.byte_length,
                    source_uri=None,
                    source_locator={"capture": "api_upload"},
                    parent_artifact_id=None,
                    created_at=artifact.created_at,
                )
            )
            session.flush()
            session.add(
                InputArtifactRow(
                    tenant_id=input_record.tenant_id,
                    case_id=input_record.case_id,
                    input_id=input_record.input_id,
                    artifact_id=artifact.artifact_id,
                    relation_kind="original_input",
                    linked_at=input_record.submitted_at,
                )
            )
        return UploadRecords(input=input_record, artifact=artifact)

    def create_input_for_existing_artifact(
        self,
        *,
        input_record: InputRecord,
        artifact: ArtifactRecord,
    ) -> UploadRecords:
        with self._session_factory() as session, session.begin():
            session.add(
                CaseInputRow(
                    input_id=input_record.input_id,
                    tenant_id=input_record.tenant_id,
                    case_id=input_record.case_id,
                    submitted_by=input_record.submitted_by,
                    kind="file",
                    submitted_at=input_record.submitted_at,
                    original_name=input_record.original_name,
                    declared_media_type=input_record.media_type,
                    idempotency_key=input_record.idempotency_key,
                    state="acquired",
                )
            )
            session.flush()
            session.add(
                InputArtifactRow(
                    tenant_id=input_record.tenant_id,
                    case_id=input_record.case_id,
                    input_id=input_record.input_id,
                    artifact_id=artifact.artifact_id,
                    relation_kind="duplicate_of_existing",
                    linked_at=input_record.submitted_at,
                )
            )
        return UploadRecords(input=input_record, artifact=artifact)

    def get_input_upload(
        self,
        *,
        tenant_id: str,
        case_id: str,
        input_id: str,
    ) -> UploadRecords | None:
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
            artifact_row = self._artifact_for_input(
                session,
                tenant_id=tenant_id,
                case_id=case_id,
                input_id=input_id,
            )
            if artifact_row is None:
                raise RepositoryInvariantError(
                    "registered input exists without its linked artifact"
                )
            return UploadRecords(
                input=self._input_record(input_row),
                artifact=self._artifact_record(artifact_row),
            )

    def get_artifact(
        self,
        *,
        tenant_id: str,
        case_id: str,
        artifact_id: str,
    ) -> ArtifactRecord | None:
        with self._session_factory() as session:
            row = session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_id == artifact_id,
                )
            ).scalar_one_or_none()
            return self._artifact_record(row) if row is not None else None

    def get_artifact_for_download(
        self,
        *,
        tenant_id: str,
        case_id: str,
        artifact_id: str,
    ) -> tuple[ArtifactRecord, str] | None:
        with self._session_factory() as session:
            artifact_row = session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_id == artifact_id,
                )
            ).scalar_one_or_none()
            if artifact_row is None:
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
            if input_row is None:
                raise RepositoryInvariantError(
                    "artifact exists without a linked input submission"
                )
            return self._artifact_record(artifact_row), input_row.original_name or "download"
