"""Domain-neutral file-intake service coordinating storage and persistence."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import tempfile
from typing import BinaryIO
from uuid import uuid4

from sqlalchemy.exc import IntegrityError

from ..artifacts.repository import ArtifactRepository, TenantNotProvisionedError
from ..artifacts.store import ArtifactIntegrityError, ArtifactStore
from ..persistence.models import ArtifactRow, CaseInputRow, CaseRow, SourceObservationRow
from ..runtime.contracts import InputKind, InputState


class CaseNotFoundError(LookupError):
    pass


class InputNotFoundError(LookupError):
    pass


class ArtifactNotFoundError(LookupError):
    pass


class ArtifactUnavailableError(FileNotFoundError):
    pass


class EmptyUploadError(ValueError):
    pass


class UploadTooLargeError(ValueError):
    pass


class IdempotencyConflictError(ValueError):
    pass


class PersistenceConflictError(RuntimeError):
    pass


@dataclass(frozen=True)
class UploadReceipt:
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


@dataclass(frozen=True)
class VerifiedArtifactDownload:
    artifact: ArtifactRow
    input_row: CaseInputRow | None
    source: BinaryIO


class ArtifactIntakeService:
    """Own the file-intake transaction choreography; no HTTP dependencies."""

    def __init__(
        self,
        *,
        repository: ArtifactRepository,
        store: ArtifactStore,
        max_upload_bytes: int = 25 * 1024 * 1024,
    ) -> None:
        if max_upload_bytes <= 0:
            raise ValueError("max_upload_bytes must be positive")
        self.repository = repository
        self.store = store
        self.max_upload_bytes = max_upload_bytes

    def create_case(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        title: str,
        profile_id: str,
        profile_version: str,
    ) -> CaseRow:
        return self.repository.create_case(
            tenant_id=tenant_id,
            actor_id=actor_id,
            title=title,
            profile_id=profile_id,
            profile_version=profile_version,
            case_id=f"case-{uuid4().hex}",
        )

    def list_cases(self, *, tenant_id: str) -> list[CaseRow]:
        return self.repository.list_cases(tenant_id=tenant_id)

    @staticmethod
    def _receipt(
        input_row: CaseInputRow,
        artifact: ArtifactRow,
        *,
        duplicate: bool,
        idempotent_replay: bool = False,
    ) -> UploadReceipt:
        return UploadReceipt(
            input_id=input_row.input_id,
            case_id=input_row.case_id,
            artifact_id=artifact.artifact_id,
            original_name=input_row.original_name or "",
            media_type=artifact.media_type,
            byte_length=artifact.byte_length,
            sha256=artifact.artifact_sha256,
            kind=input_row.kind,
            state=input_row.state,
            duplicate=duplicate,
            idempotent_replay=idempotent_replay,
        )

    @staticmethod
    def _new_input(
        *,
        tenant_id: str,
        case_id: str,
        actor_id: str,
        original_name: str,
        media_type: str,
        idempotency_key: str | None,
        kind: str = InputKind.FILE.value,
        state: str = InputState.ACQUIRED.value,
        failure_code: str | None = None,
        failure_detail: str | None = None,
    ) -> CaseInputRow:
        return CaseInputRow(
            input_id=f"input-{uuid4().hex}",
            tenant_id=tenant_id,
            case_id=case_id,
            submitted_by=actor_id,
            kind=kind,
            submitted_at=datetime.now(timezone.utc),
            original_name=original_name,
            declared_media_type=media_type,
            idempotency_key=idempotency_key,
            state=state,
            failure_code=failure_code,
            failure_detail=failure_detail,
        )

    @staticmethod
    def _new_upload_observation(
        *, input_row: CaseInputRow, artifact_row: ArtifactRow,
        duplicate_of_existing: bool,
    ) -> SourceObservationRow:
        """Create the Phase C source identity in the same DB transaction as its link."""
        now = datetime.now(timezone.utc)
        return SourceObservationRow(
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
                "duplicate_of_existing": duplicate_of_existing,
            },
            created_at=now,
        )

    def _resolve_integrity_conflict(
        self,
        *,
        tenant_id: str,
        case_id: str,
        actor_id: str,
        original_name: str,
        media_type: str,
        idempotency_key: str | None,
        sha256: str,
        input_kind: str,
    ) -> UploadReceipt:
        if idempotency_key:
            previous = self.repository.find_by_idempotency_key(
                tenant_id=tenant_id,
                case_id=case_id,
                idempotency_key=idempotency_key,
            )
            if previous is not None:
                previous_input, previous_artifact = previous
                if previous_artifact is None:
                    raise PersistenceConflictError(
                        "idempotent submission exists without an artifact link"
                    )
                if previous_artifact.artifact_sha256 != sha256:
                    raise IdempotencyConflictError(
                        "idempotency key was already used with different file bytes"
                    )
                return self._receipt(
                    previous_input,
                    previous_artifact,
                    duplicate=False,
                    idempotent_replay=True,
                )

        winner = self.repository.find_artifact_by_digest(
            tenant_id=tenant_id,
            case_id=case_id,
            sha256=sha256,
        )
        if winner is None:
            raise PersistenceConflictError(
                "upload conflicted with an existing database constraint"
            )

        input_row = self._new_input(
            tenant_id=tenant_id,
            case_id=case_id,
            actor_id=actor_id,
            original_name=original_name,
            media_type=media_type,
            idempotency_key=idempotency_key,
            kind=input_kind,
        )
        try:
            self.repository.create_input_link(
                input_row=input_row,
                artifact_id=winner.artifact_id,
                relation_kind="duplicate_of_existing",
                source_observation=self._new_upload_observation(
                    input_row=input_row,
                    artifact_row=winner,
                    duplicate_of_existing=True,
                ),
            )
        except IntegrityError:
            if idempotency_key:
                previous = self.repository.find_by_idempotency_key(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    idempotency_key=idempotency_key,
                )
                if previous is not None:
                    previous_input, previous_artifact = previous
                    if previous_artifact and previous_artifact.artifact_sha256 == sha256:
                        return self._receipt(
                            previous_input,
                            previous_artifact,
                            duplicate=False,
                            idempotent_replay=True,
                        )
                    raise IdempotencyConflictError(
                        "idempotency key was concurrently used with different file bytes"
                    )
            raise PersistenceConflictError("concurrent duplicate-link conflict")
        return self._receipt(input_row, winner, duplicate=True)

    def upload_input(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        case_id: str,
        source: BinaryIO,
        original_name: str,
        media_type: str,
        idempotency_key: str | None = None,
        input_kind: InputKind | str = InputKind.FILE,
    ) -> UploadReceipt:
        self.require_case(tenant_id=tenant_id, case_id=case_id)
        try:
            normalized_kind = InputKind(input_kind)
        except (TypeError, ValueError) as exc:
            raise ValueError("unsupported input kind for file intake") from exc
        if normalized_kind not in {InputKind.FILE, InputKind.STRUCTURED_DATA}:
            raise ValueError("file intake supports only file and structured_data inputs")

        key = idempotency_key.strip() if idempotency_key else None
        if key == "":
            key = None
        spool = tempfile.SpooledTemporaryFile(
            max_size=5 * 1024 * 1024, mode="w+b"
        )
        digest = hashlib.sha256()
        byte_length = 0
        try:
            while True:
                block = source.read(1024 * 1024)
                if not block:
                    break
                byte_length += len(block)
                if byte_length > self.max_upload_bytes:
                    raise UploadTooLargeError(
                        f"file exceeds maximum size of {self.max_upload_bytes} bytes"
                    )
                digest.update(block)
                spool.write(block)

            if byte_length == 0:
                raise EmptyUploadError("empty files are not accepted")
            sha256 = digest.hexdigest()
            spool.seek(0)

            if key:
                previous = self.repository.find_by_idempotency_key(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    idempotency_key=key,
                )
                if previous is not None:
                    previous_input, previous_artifact = previous
                    if previous_artifact is None:
                        raise PersistenceConflictError(
                            "idempotent submission exists without an artifact link"
                        )
                    if previous_artifact.artifact_sha256 != sha256:
                        raise IdempotencyConflictError(
                            "idempotency key was already used with different file bytes"
                        )
                    return self._receipt(
                        previous_input,
                        previous_artifact,
                        duplicate=False,
                        idempotent_replay=True,
                    )

            existing = self.repository.find_artifact_by_digest(
                tenant_id=tenant_id,
                case_id=case_id,
                sha256=sha256,
            )
            if existing is not None:
                input_row = self._new_input(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    actor_id=actor_id,
                    original_name=original_name,
                    media_type=media_type,
                    idempotency_key=key,
                    kind=normalized_kind.value,
                )
                try:
                    self.repository.create_input_link(
                        input_row=input_row,
                        artifact_id=existing.artifact_id,
                        relation_kind="duplicate_of_existing",
                        source_observation=self._new_upload_observation(
                            input_row=input_row,
                            artifact_row=existing,
                            duplicate_of_existing=True,
                        ),
                    )
                except IntegrityError:
                    return self._resolve_integrity_conflict(
                        tenant_id=tenant_id,
                        case_id=case_id,
                        actor_id=actor_id,
                        original_name=original_name,
                        media_type=media_type,
                        idempotency_key=key,
                        sha256=sha256,
                        input_kind=normalized_kind.value,
                    )
                return self._receipt(input_row, existing, duplicate=True)

            artifact_id = f"artifact-{uuid4().hex}"
            tenant_storage_id = hashlib.sha256(
                tenant_id.encode("utf-8")
            ).hexdigest()
            storage_key = (
                f"tenants/{tenant_storage_id}/cases/{case_id}/artifacts/{artifact_id}"
            )
            input_row = self._new_input(
                tenant_id=tenant_id,
                case_id=case_id,
                actor_id=actor_id,
                original_name=original_name,
                media_type=media_type,
                idempotency_key=key,
                kind=normalized_kind.value,
            )
            artifact_row = ArtifactRow(
                artifact_id=artifact_id,
                tenant_id=tenant_id,
                case_id=case_id,
                artifact_sha256=sha256,
                storage_key=storage_key,
                artifact_kind="original_input",
                media_type=media_type,
                byte_length=byte_length,
                source_uri=None,
                source_locator={"capture": "api_upload"},
                parent_artifact_id=None,
                created_at=datetime.now(timezone.utc),
            )

            spool.seek(0)
            self.store.put_verified(
                storage_key,
                spool,
                expected_sha256=sha256,
                expected_byte_length=byte_length,
            )
            try:
                self.repository.persist_new_artifact(
                    input_row=input_row,
                    artifact_row=artifact_row,
                )
            except IntegrityError:
                self.store.delete(storage_key)
                return self._resolve_integrity_conflict(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    actor_id=actor_id,
                    original_name=original_name,
                    media_type=media_type,
                    idempotency_key=key,
                    sha256=sha256,
                    input_kind=normalized_kind.value,
                )
            except BaseException:
                # A database exception can be ambiguous after a network break.
                # Check whether the transaction actually committed before deleting
                # the corresponding byte object.
                committed = self.repository.find_artifact_by_digest(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    sha256=sha256,
                )
                if committed is not None and committed.storage_key == storage_key:
                    linked = self.repository.get_input_and_artifact(
                        tenant_id=tenant_id,
                        case_id=case_id,
                        input_id=input_row.input_id,
                    )
                    if linked is not None:
                        return self._receipt(
                            linked[0], linked[1], duplicate=False
                        )
                self.store.delete(storage_key)
                raise

            return self._receipt(input_row, artifact_row, duplicate=False)
        finally:
            spool.close()

    def require_case(self, *, tenant_id: str, case_id: str) -> CaseRow:
        case = self.repository.get_case(tenant_id=tenant_id, case_id=case_id)
        if case is None:
            raise CaseNotFoundError(case_id)
        return case

    def get_input_by_idempotency_key(
        self, *, tenant_id: str, case_id: str, idempotency_key: str
    ) -> CaseInputRow | None:
        return self.repository.get_input_by_idempotency_key(
            tenant_id=tenant_id,
            case_id=case_id,
            idempotency_key=idempotency_key,
        )

    def record_failed_input(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        case_id: str,
        original_name: str,
        media_type: str,
        idempotency_key: str | None,
        input_kind: InputKind | str,
        input_state: InputState | str,
        failure_code: str,
        failure_detail: str,
    ) -> tuple[CaseInputRow, bool]:
        """Persist a rejected/failed local intake without inventing an artifact."""
        self.require_case(tenant_id=tenant_id, case_id=case_id)
        try:
            kind = InputKind(input_kind)
            state = InputState(input_state)
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid local input kind or state") from exc
        if kind not in {InputKind.FILE, InputKind.STRUCTURED_DATA}:
            raise ValueError("only local file inputs can have upload failure records")
        if state not in {InputState.REJECTED, InputState.FAILED}:
            raise ValueError("failed input state must be rejected or failed")

        key = idempotency_key.strip() if idempotency_key else None
        key = key or None
        if key:
            previous = self.repository.get_input_by_idempotency_key(
                tenant_id=tenant_id,
                case_id=case_id,
                idempotency_key=key,
            )
            if previous is not None:
                return previous, False

        input_row = self._new_input(
            tenant_id=tenant_id,
            case_id=case_id,
            actor_id=actor_id,
            original_name=original_name,
            media_type=media_type,
            idempotency_key=key,
            kind=kind.value,
            state=state.value,
            failure_code=failure_code[:160],
            failure_detail=failure_detail[:2000],
        )
        try:
            self.repository.create_input_record(input_row=input_row)
        except IntegrityError:
            if key:
                previous = self.repository.get_input_by_idempotency_key(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    idempotency_key=key,
                )
                if previous is not None:
                    return previous, False
            raise
        return input_row, True

    def list_inputs(
        self, *, tenant_id: str, case_id: str, limit: int = 100
    ) -> list[tuple[CaseInputRow, ArtifactRow | None]]:
        self.require_case(tenant_id=tenant_id, case_id=case_id)
        return self.repository.list_inputs(
            tenant_id=tenant_id,
            case_id=case_id,
            limit=limit,
        )


    def get_input(
        self, *, tenant_id: str, case_id: str, input_id: str
    ) -> UploadReceipt:
        pair = self.repository.get_input_and_artifact(
            tenant_id=tenant_id, case_id=case_id, input_id=input_id
        )
        if pair is None:
            raise InputNotFoundError(input_id)
        return self._receipt(pair[0], pair[1], duplicate=False)

    def get_artifact_metadata(
        self, *, tenant_id: str, case_id: str, artifact_id: str
    ) -> ArtifactRow:
        artifact = self.repository.get_artifact_metadata(
            tenant_id=tenant_id, case_id=case_id, artifact_id=artifact_id
        )
        if artifact is None:
            raise ArtifactNotFoundError(artifact_id)
        return artifact

    def open_verified_download(
        self, *, tenant_id: str, case_id: str, artifact_id: str
    ) -> VerifiedArtifactDownload:
        pair = self.repository.get_artifact_for_download(
            tenant_id=tenant_id, case_id=case_id, artifact_id=artifact_id
        )
        if pair is None:
            raise ArtifactNotFoundError(artifact_id)
        artifact, input_row = pair
        try:
            source = self.store.open_verified(
                artifact.storage_key,
                expected_sha256=artifact.artifact_sha256,
                expected_byte_length=artifact.byte_length,
            )
        except FileNotFoundError as exc:
            raise ArtifactUnavailableError(artifact.storage_key) from exc
        except ArtifactIntegrityError:
            raise
        return VerifiedArtifactDownload(
            artifact=artifact,
            input_row=input_row,
            source=source,
        )

    def reconcile_orphans(self, *, grace_period_seconds: float = 300.0) -> list[str]:
        """Delete unreferenced stored objects only after the configured grace period."""
        if grace_period_seconds < 0:
            raise ValueError("grace_period_seconds cannot be negative")
        referenced = self.repository.referenced_storage_keys()
        cutoff = datetime.now(timezone.utc).timestamp() - grace_period_seconds
        removed: list[str] = []
        for stored in self.store.iter_objects():
            if stored.key not in referenced and stored.modified_at <= cutoff:
                self.store.delete(stored.key)
                removed.append(stored.key)
        return removed
