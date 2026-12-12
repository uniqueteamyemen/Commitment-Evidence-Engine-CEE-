"""MySQL persistence for extensible source registration and acquisition lineage."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..persistence.models import (
    ArtifactRow,
    CaseInputRow,
    CaseRow,
    InputArtifactRow,
    PipelineJobRow,
    SourceObservationRow,
)
from ..runtime.contracts import JobStage, JobState, InputState


class SourceRegistrationConflict(ValueError):
    """An idempotency key was reused for a different source request."""


class SourcePersistenceConflict(RuntimeError):
    """Source state could not be persisted consistently."""


@dataclass(frozen=True)
class SourceRegistration:
    input_row: CaseInputRow
    job_row: PipelineJobRow
    replay: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_id": self.input_row.input_id,
            "case_id": self.input_row.case_id,
            "source_type": self.input_row.kind,
            "source_uri": self.input_row.source_uri,
            "state": self.input_row.state,
            "job_id": self.job_row.job_id,
            "job_state": self.job_row.state,
            "idempotent_replay": self.replay,
        }


class SourceRepository:
    """Transaction boundary for registration, jobs, captures, and observations."""

    def __init__(self, session_factory: Any) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _json_object(value: dict[str, Any] | None, field: str) -> dict[str, Any]:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise ValueError(f"{field} must be a JSON object")
        try:
            return json.loads(json.dumps(
                value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field} must contain JSON-compatible values") from exc

    @staticmethod
    def _matching_job(session, *, tenant_id: str, case_id: str, input_id: str):
        rows = session.execute(
            select(PipelineJobRow).where(
                PipelineJobRow.tenant_id == tenant_id,
                PipelineJobRow.case_id == case_id,
                PipelineJobRow.stage == JobStage.ACQUISITION.value,
            ).order_by(PipelineJobRow.created_at.desc())
        ).scalars()
        for row in rows:
            if (row.payload_json or {}).get("input_id") == input_id:
                return row
        return None

    def register_source(
        self,
        *,
        tenant_id: str,
        case_id: str,
        actor_id: str,
        source_type: str,
        source_uri: str,
        options: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        max_attempts: int = 3,
    ) -> SourceRegistration:
        if not isinstance(source_type, str) or not source_type.strip() or len(source_type) > 64:
            raise ValueError("source_type must contain 1-64 characters")
        if not isinstance(source_uri, str) or not source_uri.strip():
            raise ValueError("source_uri must be a non-empty string")
        if not isinstance(actor_id, str) or not actor_id.strip() or len(actor_id) > 128:
            raise ValueError("actor_id must contain 1-128 characters")
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts < 1:
            raise ValueError("max_attempts must be a positive integer")
        key = idempotency_key.strip() if idempotency_key else None
        if key == "":
            key = None
        if key is not None and len(key) > 160:
            raise ValueError("idempotency_key exceeds 160 characters")
        options_value = self._json_object(options, "options")
        now = datetime.now(timezone.utc)

        try:
            with self._session_factory() as session, session.begin():
                case = session.execute(
                    select(CaseRow.case_id).where(
                        CaseRow.tenant_id == tenant_id,
                        CaseRow.case_id == case_id,
                    )
                ).scalar_one_or_none()
                if case is None:
                    raise LookupError("case not found")

                if key:
                    previous = session.execute(
                        select(CaseInputRow).where(
                            CaseInputRow.tenant_id == tenant_id,
                            CaseInputRow.case_id == case_id,
                            CaseInputRow.idempotency_key == key,
                        )
                    ).scalar_one_or_none()
                    if previous is not None:
                        same_request = (
                            previous.kind == source_type
                            and previous.source_uri == source_uri
                            and (previous.source_options_json or {}) == options_value
                        )
                        if not same_request:
                            raise SourceRegistrationConflict(
                                "idempotency key is already associated with a different source request"
                            )
                        job = self._matching_job(
                            session, tenant_id=tenant_id, case_id=case_id,
                            input_id=previous.input_id,
                        )
                        if job is None:
                            raise SourcePersistenceConflict(
                                "source input exists without its acquisition job"
                            )
                        if job.max_attempts != max_attempts:
                            raise SourceRegistrationConflict(
                                "idempotency key is already associated with a different retry policy"
                            )
                        return SourceRegistration(previous, job, True)

                input_row = CaseInputRow(
                    input_id=f"input-{uuid4().hex}",
                    tenant_id=tenant_id,
                    case_id=case_id,
                    submitted_by=actor_id,
                    kind=source_type,
                    submitted_at=now,
                    original_name=None,
                    source_uri=source_uri,
                    declared_media_type=None,
                    idempotency_key=key,
                    state=InputState.QUEUED.value,
                    source_options_json=options_value,
                    failure_code=None,
                    failure_detail=None,
                )
                job_row = PipelineJobRow(
                    job_id=f"job-{uuid4().hex}",
                    tenant_id=tenant_id,
                    case_id=case_id,
                    stage=JobStage.ACQUISITION.value,
                    state=JobState.QUEUED.value,
                    created_at=now,
                    updated_at=now,
                    attempt=0,
                    max_attempts=max_attempts,
                    progress_permille=0,
                    started_at=None,
                    finished_at=None,
                    worker_id=None,
                    lease_expires_at=None,
                    lease_token=None,
                    available_at=now,
                    cancel_requested_at=None,
                    failure_code=None,
                    failure_detail=None,
                    last_error_code=None,
                    last_error_detail=None,
                    payload_json={"input_id": input_row.input_id},
                    checkpoint_json={},
                )
                session.add(input_row)
                session.add(job_row)
                session.flush()
                return SourceRegistration(input_row, job_row, False)
        except IntegrityError:
            if key:
                replay = self.get_registration_by_key(
                    tenant_id=tenant_id, case_id=case_id, idempotency_key=key
                )
                if replay is not None:
                    if (
                        replay.input_row.kind == source_type
                        and replay.input_row.source_uri == source_uri
                        and (replay.input_row.source_options_json or {}) == options_value
                        and replay.job_row.max_attempts == max_attempts
                    ):
                        return replay
                    raise SourceRegistrationConflict(
                        "idempotency key was concurrently used for a different source request"
                    )
            raise SourcePersistenceConflict("source registration transaction conflicted")

    def get_registration_by_key(
        self, *, tenant_id: str, case_id: str, idempotency_key: str
    ) -> SourceRegistration | None:
        with self._session_factory() as session:
            row = session.execute(
                select(CaseInputRow).where(
                    CaseInputRow.tenant_id == tenant_id,
                    CaseInputRow.case_id == case_id,
                    CaseInputRow.idempotency_key == idempotency_key,
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            job = self._matching_job(
                session, tenant_id=tenant_id, case_id=case_id, input_id=row.input_id
            )
            if job is None:
                return None
            return SourceRegistration(row, job, True)

    def get_input(
        self, *, tenant_id: str, case_id: str, input_id: str
    ) -> CaseInputRow | None:
        with self._session_factory() as session:
            return session.execute(
                select(CaseInputRow).where(
                    CaseInputRow.tenant_id == tenant_id,
                    CaseInputRow.case_id == case_id,
                    CaseInputRow.input_id == input_id,
                )
            ).scalar_one_or_none()

    def list_observations(
        self, *, tenant_id: str, case_id: str, input_id: str
    ) -> list[SourceObservationRow]:
        with self._session_factory() as session:
            return list(session.execute(
                select(SourceObservationRow).where(
                    SourceObservationRow.tenant_id == tenant_id,
                    SourceObservationRow.case_id == case_id,
                    SourceObservationRow.input_id == input_id,
                ).order_by(SourceObservationRow.created_at, SourceObservationRow.source_id)
            ).scalars().all())

    def set_input_state(
        self, *, tenant_id: str, case_id: str, input_id: str,
        state: str, failure_code: str | None = None,
        failure_detail: str | None = None,
    ) -> CaseInputRow:
        with self._session_factory() as session, session.begin():
            row = session.execute(
                select(CaseInputRow).where(
                    CaseInputRow.tenant_id == tenant_id,
                    CaseInputRow.case_id == case_id,
                    CaseInputRow.input_id == input_id,
                ).with_for_update()
            ).scalar_one_or_none()
            if row is None:
                raise LookupError("input not found")
            row.state = state
            row.failure_code = failure_code[:160] if failure_code else None
            row.failure_detail = failure_detail[:2000] if failure_detail else None
            return row

    @staticmethod
    def _new_observation(
        *, tenant_id: str, case_id: str, input_id: str, source_kind: str,
        requested_uri: str | None, final_uri: str | None, outcome: str,
        http_status: int | None, record_count: int | None,
        byte_count: int | None, extracted_char_count: int | None,
        failure_code: str | None,
        observation: dict[str, Any], now: datetime | None = None,
    ) -> SourceObservationRow:
        moment = now or datetime.now(timezone.utc)
        return SourceObservationRow(
            source_id=f"source-{uuid4().hex}",
            tenant_id=tenant_id,
            case_id=case_id,
            input_id=input_id,
            source_kind=source_kind[:32],
            requested_uri=requested_uri,
            final_uri=final_uri,
            outcome=outcome[:40],
            checked_at=moment,
            http_status=http_status,
            record_count=record_count,
            byte_count=byte_count,
            extracted_char_count=extracted_char_count,
            failure_code=failure_code[:160] if failure_code else None,
            observation_json=SourceRepository._json_object(observation, "observation"),
            created_at=moment,
        )

    def record_observation(
        self, *, tenant_id: str, case_id: str, input_id: str,
        source_kind: str, requested_uri: str | None, final_uri: str | None,
        outcome: str, http_status: int | None = None,
        record_count: int | None = None, byte_count: int | None = None,
        extracted_char_count: int | None = None,
        failure_code: str | None = None, observation: dict[str, Any] | None = None,
    ) -> SourceObservationRow:
        row = self._new_observation(
            tenant_id=tenant_id, case_id=case_id, input_id=input_id,
            source_kind=source_kind, requested_uri=requested_uri,
            final_uri=final_uri, outcome=outcome, http_status=http_status,
            record_count=record_count, byte_count=byte_count,
            extracted_char_count=extracted_char_count,
            failure_code=failure_code, observation=observation or {},
        )
        with self._session_factory() as session, session.begin():
            exists = session.execute(
                select(CaseInputRow.input_id).where(
                    CaseInputRow.tenant_id == tenant_id,
                    CaseInputRow.case_id == case_id,
                    CaseInputRow.input_id == input_id,
                )
            ).scalar_one_or_none()
            if exists is None:
                raise LookupError("input not found")
            session.add(row)
            session.flush()
        return row

    def find_artifact_by_digest(
        self, *, tenant_id: str, case_id: str, sha256: str
    ) -> ArtifactRow | None:
        with self._session_factory() as session:
            return session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_sha256 == sha256,
                )
            ).scalar_one_or_none()

    def get_artifact(
        self, *, tenant_id: str, case_id: str, artifact_id: str
    ) -> ArtifactRow | None:
        """Return one tenant- and case-scoped captured artifact."""
        with self._session_factory() as session:
            return session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_id == artifact_id,
                )
            ).scalar_one_or_none()

    def persist_source_capture(
        self, *, tenant_id: str, case_id: str, input_id: str,
        artifact: ArtifactRow, observation: SourceObservationRow,
    ) -> tuple[ArtifactRow, bool]:
        """Atomically link an input, preserve the artifact and record its observation.

        Returns (persisted_artifact, reused_existing_digest). A caller-created
        temporary storage object is unused when the digest already exists.
        """
        with self._session_factory() as session, session.begin():
            input_row = session.execute(
                select(CaseInputRow).where(
                    CaseInputRow.tenant_id == tenant_id,
                    CaseInputRow.case_id == case_id,
                    CaseInputRow.input_id == input_id,
                ).with_for_update()
            ).scalar_one_or_none()
            if input_row is None:
                raise LookupError("input not found")

            persisted = session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_sha256 == artifact.artifact_sha256,
                ).with_for_update()
            ).scalar_one_or_none()
            reused = persisted is not None
            if persisted is None:
                session.add(artifact)
                session.flush()
                persisted = artifact

            link = session.execute(
                select(InputArtifactRow).where(
                    InputArtifactRow.tenant_id == tenant_id,
                    InputArtifactRow.case_id == case_id,
                    InputArtifactRow.input_id == input_id,
                    InputArtifactRow.artifact_id == persisted.artifact_id,
                )
            ).scalar_one_or_none()
            if link is None:
                session.add(InputArtifactRow(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    input_id=input_id,
                    artifact_id=persisted.artifact_id,
                    relation_kind="source_capture" if not reused else "source_capture_duplicate",
                    linked_at=datetime.now(timezone.utc),
                ))
            observation.observation_json = dict(observation.observation_json or {})
            observation.observation_json["artifact_id"] = persisted.artifact_id
            observation.observation_json["parent_artifact_id"] = artifact.parent_artifact_id
            session.add(observation)
            session.flush()
            return persisted, reused
