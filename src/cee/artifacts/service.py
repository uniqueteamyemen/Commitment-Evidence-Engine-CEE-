"""Application service for tenant-scoped artifact intake and retrieval."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import tempfile
from typing import BinaryIO
from uuid import uuid4

from sqlalchemy.exc import IntegrityError

from .repository import (
    ArtifactRecord,
    ArtifactRepository,
    InputRecord,
    UploadRecords,
)
from .store import ArtifactStore


class CaseNotFoundError(LookupError):
    """The requested case does not exist in the trusted tenant scope."""


class EmptyArtifactError(ValueError):
    """Empty uploads are not accepted as evidence artifacts."""


class UploadTooLargeError(ValueError):
    """The upload exceeded the configured byte limit."""


class IdempotencyConflictError(ValueError):
    """An idempotency key was reused for different bytes."""


class UploadConflictError(RuntimeError):
    """A concurrent upload could not be resolved to a committed artifact."""


class ArtifactNotFoundError(LookupError):
    """The requested artifact or input is not available to this tenant."""


@dataclass(frozen=True)
class FileUploadResult:
    input_id: str
    case_id: str
    artifact_id: str
    original_name: str
    media_type: str
    byte_length: int
    sha256: str
    duplicate: bool = False
    idempotent_replay: bool = False

    @classmethod
    def from_records(
        cls,
        records: UploadRecords,
        *,
        duplicate: bool = False,
        idempotent_replay: bool = False,
    ) -> "FileUploadResult":
        return cls(
            input_id=records.input.input_id,
            case_id=records.input.case_id,
            artifact_id=records.artifact.artifact_id,
            original_name=records.input.original_name,
            media_type=records.artifact.media_type,
            byte_length=records.artifact.byte_length,
            sha256=records.artifact.sha256,
            duplicate=duplicate,
            idempotent_replay=idempotent_replay,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "input_id": self.input_id,
            "case_id": self.case_id,
            "artifact_id": self.artifact_id,
            "original_name": self.original_name,
            "media_type": self.media_type,
            "byte_length": self.byte_length,
            "sha256": self.sha256,
            "duplicate": self.duplicate,
            "idempotent_replay": self.idempotent_replay,
        }


class ArtifactIntakeService:
    """Coordinate capture, verified storage, and tenant-scoped persistence.

    Storage keys are content-addressed within hashed tenant/case namespaces.
    If a process stops after the byte write but before the MySQL commit, a
    retry of the same upload addresses the same object, verifies it, and
    completes the missing metadata transaction without creating a second blob.
    """

    def __init__(
        self,
        repository: ArtifactRepository,
        store: ArtifactStore,
        *,
        max_upload_bytes: int = 25 * 1024 * 1024,
    ) -> None:
        if max_upload_bytes <= 0:
            raise ValueError("max_upload_bytes must be positive")
        self.repository = repository
        self.store = store
        self.max_upload_bytes = max_upload_bytes

    @staticmethod
    def storage_key_for(
        tenant_id: str,
        case_id: str,
        sha256: str,
    ) -> str:
        tenant_namespace = hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()
        case_namespace = hashlib.sha256(case_id.encode("utf-8")).hexdigest()
        return (
            f"tenants/{tenant_namespace}/cases/{case_namespace}/sha256/{sha256}"
        )

    def upload(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        case_id: str,
        source: BinaryIO,
        original_name: str,
        media_type: str,
        idempotency_key: str | None = None,
    ) -> FileUploadResult:
        if not tenant_id or not actor_id or not case_id:
            raise ValueError("trusted tenant, actor, and case identifiers are required")
        key = idempotency_key.strip() if idempotency_key else None
        if key is not None and len(key) > 160:
            raise ValueError("idempotency_key exceeds 160 characters")

        safe_name = self._safe_original_name(original_name)
        safe_media_type = (media_type or "application/octet-stream")[:160]
        with tempfile.SpooledTemporaryFile(
            max_size=5 * 1024 * 1024,
            mode="w+b",
        ) as spool:
            digest = hashlib.sha256()
            byte_length = 0
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                if not isinstance(chunk, bytes):
                    raise TypeError("upload source must return bytes")
                byte_length += len(chunk)
                if byte_length > self.max_upload_bytes:
                    raise UploadTooLargeError(
                        f"file exceeds maximum size of {self.max_upload_bytes} bytes"
                    )
                digest.update(chunk)
                spool.write(chunk)

            if byte_length == 0:
                raise EmptyArtifactError("empty files are not accepted")
            sha256 = digest.hexdigest()
            spool.seek(0)

            if not self.repository.case_exists(
                tenant_id=tenant_id,
                case_id=case_id,
            ):
                raise CaseNotFoundError("case not found")

            if key:
                prior = self.repository.find_idempotent_upload(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    idempotency_key=key,
                )
                if prior is not None:
                    if prior.artifact.sha256 != sha256:
                        raise IdempotencyConflictError(
                            "idempotency key was already used with different file bytes"
                        )
                    return FileUploadResult.from_records(
                        prior,
                        idempotent_replay=True,
                    )

            existing = self.repository.find_artifact_by_digest(
                tenant_id=tenant_id,
                case_id=case_id,
                sha256=sha256,
            )
            input_record = self._new_input(
                tenant_id=tenant_id,
                actor_id=actor_id,
                case_id=case_id,
                original_name=safe_name,
                media_type=safe_media_type,
                idempotency_key=key,
            )
            if existing is not None:
                try:
                    records = self.repository.create_input_for_existing_artifact(
                        input_record=input_record,
                        artifact=existing,
                    )
                    return FileUploadResult.from_records(records, duplicate=True)
                except IntegrityError:
                    return self._resolve_concurrent_upload(
                        tenant_id=tenant_id,
                        case_id=case_id,
                        sha256=sha256,
                        idempotency_key=key,
                        input_record=input_record,
                    )

            artifact_id = f"artifact-{uuid4().hex}"
            storage_key = self.storage_key_for(tenant_id, case_id, sha256)
            artifact_record = ArtifactRecord(
                tenant_id=tenant_id,
                case_id=case_id,
                artifact_id=artifact_id,
                sha256=sha256,
                storage_key=storage_key,
                artifact_kind="original_input",
                media_type=safe_media_type,
                byte_length=byte_length,
                created_at=datetime.now(timezone.utc),
            )

            spool.seek(0)
            self.store.put(
                storage_key,
                spool,
                expected_sha256=sha256,
                expected_byte_length=byte_length,
            )

            try:
                records = self.repository.create_artifact_with_input(
                    artifact=artifact_record,
                    input_record=input_record,
                )
                return FileUploadResult.from_records(records)
            except IntegrityError:
                # The object key is content-addressed. Do not delete it here:
                # a concurrent transaction may have committed the same object.
                return self._resolve_concurrent_upload(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    sha256=sha256,
                    idempotency_key=key,
                    input_record=input_record,
                )

    def _resolve_concurrent_upload(
        self,
        *,
        tenant_id: str,
        case_id: str,
        sha256: str,
        idempotency_key: str | None,
        input_record: InputRecord,
    ) -> FileUploadResult:
        if idempotency_key:
            prior = self.repository.find_idempotent_upload(
                tenant_id=tenant_id,
                case_id=case_id,
                idempotency_key=idempotency_key,
            )
            if prior is not None:
                if prior.artifact.sha256 != sha256:
                    raise IdempotencyConflictError(
                        "idempotency key was concurrently used with different file bytes"
                    )
                return FileUploadResult.from_records(
                    prior,
                    idempotent_replay=True,
                )

        winner = self.repository.find_artifact_by_digest(
            tenant_id=tenant_id,
            case_id=case_id,
            sha256=sha256,
        )
        if winner is None:
            raise UploadConflictError(
                "upload transaction conflicted and no matching artifact was committed"
            )
        try:
            records = self.repository.create_input_for_existing_artifact(
                input_record=input_record,
                artifact=winner,
            )
        except IntegrityError:
            if idempotency_key:
                prior = self.repository.find_idempotent_upload(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    idempotency_key=idempotency_key,
                )
                if prior is not None and prior.artifact.sha256 == sha256:
                    return FileUploadResult.from_records(
                        prior,
                        idempotent_replay=True,
                    )
            raise UploadConflictError(
                "a concurrent upload claimed the submission identity"
            )
        return FileUploadResult.from_records(records, duplicate=True)

    def get_input(
        self,
        *,
        tenant_id: str,
        case_id: str,
        input_id: str,
    ) -> FileUploadResult:
        records = self.repository.get_input_upload(
            tenant_id=tenant_id,
            case_id=case_id,
            input_id=input_id,
        )
        if records is None:
            raise ArtifactNotFoundError("input not found")
        return FileUploadResult.from_records(records)

    def get_artifact(
        self,
        *,
        tenant_id: str,
        case_id: str,
        artifact_id: str,
    ) -> ArtifactRecord:
        artifact = self.repository.get_artifact(
            tenant_id=tenant_id,
            case_id=case_id,
            artifact_id=artifact_id,
        )
        if artifact is None:
            raise ArtifactNotFoundError("artifact not found")
        return artifact

    def open_artifact_content(
        self,
        *,
        tenant_id: str,
        case_id: str,
        artifact_id: str,
    ) -> tuple[ArtifactRecord, str, BinaryIO]:
        record = self.repository.get_artifact_for_download(
            tenant_id=tenant_id,
            case_id=case_id,
            artifact_id=artifact_id,
        )
        if record is None:
            raise ArtifactNotFoundError("artifact not found")
        artifact, original_name = record
        source = self.store.open_verified(
            artifact.storage_key,
            expected_sha256=artifact.sha256,
            expected_byte_length=artifact.byte_length,
        )
        return artifact, original_name, source

    @staticmethod
    def _new_input(
        *,
        tenant_id: str,
        actor_id: str,
        case_id: str,
        original_name: str,
        media_type: str,
        idempotency_key: str | None,
    ) -> InputRecord:
        return InputRecord(
            tenant_id=tenant_id,
            case_id=case_id,
            input_id=f"input-{uuid4().hex}",
            submitted_by=actor_id,
            submitted_at=datetime.now(timezone.utc),
            original_name=original_name,
            media_type=media_type,
            idempotency_key=idempotency_key,
        )

    @staticmethod
    def _safe_original_name(value: str) -> str:
        name = (value or "upload.bin").replace("\\", "/").rsplit("/", 1)[-1]
        name = name.replace("\r", "").replace("\n", "").strip()[:512]
        return name or "upload.bin"
