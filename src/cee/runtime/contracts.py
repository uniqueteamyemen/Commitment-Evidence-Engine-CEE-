"""Versioned application runtime contracts for the CEE platform.

These records describe cases, registered inputs, durable jobs, and frozen run
manifests. They sit above the deterministic kernel and do not change its rules.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
import hashlib
import re
from urllib.parse import urlsplit

from ..schema import (
    canonical_bytes,
    format_timestamp,
    parse_timestamp,
)


class RuntimeContractError(ValueError):
    """Raised when a platform runtime record is invalid."""


def _require_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RuntimeContractError(f"{field_name}: non-empty string required")
    return value.strip()


def _coerce_enum(value: object, enum_type: type[Enum], field_name: str) -> Enum:
    if isinstance(value, enum_type):
        return value
    try:
        return enum_type(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeContractError(f"{field_name}: unsupported value") from exc


def _validate_http_uri(value: object, field_name: str) -> str:
    uri = _require_text(value, field_name)
    try:
        parsed = urlsplit(uri)
        # Accessing .port also validates malformed port syntax/ranges.
        _ = parsed.port
    except ValueError as exc:
        raise RuntimeContractError(f"{field_name}: invalid URI") from exc
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise RuntimeContractError(f"{field_name}: absolute HTTP(S) URI required")
    if parsed.username is not None or parsed.password is not None:
        raise RuntimeContractError(f"{field_name}: embedded credentials are forbidden")
    return uri


class CaseState(str, Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    CLOSED = "closed"
    ARCHIVED = "archived"


class InputKind(str, Enum):
    FILE = "file"
    STRUCTURED_DATA = "structured_data"
    URL = "url"
    SITEMAP = "sitemap"


class InputState(str, Enum):
    REGISTERED = "registered"
    QUEUED = "queued"
    PROCESSING = "processing"
    ACQUIRED = "acquired"
    PARTIAL = "partial"
    EMPTY = "empty"
    BLOCKED = "blocked"
    UNAVAILABLE = "unavailable"
    UNSUPPORTED = "unsupported"
    FAILED = "failed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class JobStage(str, Enum):
    ACQUISITION = "acquisition"
    EXTRACTION = "extraction"
    NORMALIZATION = "normalization"
    REVIEW_PREPARATION = "review_preparation"
    ASSESSMENT = "assessment"
    REPORTING = "reporting"


class JobState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    BLOCKED = "blocked"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class CaseDescriptor:
    case_id: str
    tenant_id: str
    created_by: str
    title: str
    profile_id: str
    profile_version: str
    created_at: datetime | str
    state: CaseState = CaseState.DRAFT

    def __post_init__(self) -> None:
        for name in (
            "case_id",
            "tenant_id",
            "created_by",
            "title",
            "profile_id",
            "profile_version",
        ):
            _require_text(getattr(self, name), f"case.{name}")
        object.__setattr__(self, "created_at", parse_timestamp(self.created_at, "case.created_at"))
        object.__setattr__(self, "state", _coerce_enum(self.state, CaseState, "case.state"))

    def to_dict(self) -> dict[str, str]:
        return {
            "case_id": self.case_id,
            "tenant_id": self.tenant_id,
            "created_by": self.created_by,
            "title": self.title,
            "profile_id": self.profile_id,
            "profile_version": self.profile_version,
            "created_at": format_timestamp(self.created_at),
            "state": self.state.value,
        }


@dataclass(frozen=True)
class InputRegistration:
    input_id: str
    case_id: str
    submitted_by: str
    kind: InputKind | str
    submitted_at: datetime | str
    original_name: str | None = None
    source_uri: str | None = None
    declared_media_type: str | None = None
    idempotency_key: str | None = None
    state: InputState = InputState.REGISTERED

    def __post_init__(self) -> None:
        for name in ("input_id", "case_id", "submitted_by"):
            _require_text(getattr(self, name), f"input.{name}")
        raw_kind = (
            self.kind.value if isinstance(self.kind, InputKind)
            else _require_text(self.kind, "input.kind")
        )
        if len(raw_kind) > 64:
            raise RuntimeContractError("input.kind must contain at most 64 characters")
        normalized_kind = raw_kind.strip().lower()
        if not normalized_kind:
            raise RuntimeContractError("input.kind must be non-empty")
        object.__setattr__(
            self,
            "kind",
            InputKind(normalized_kind) if normalized_kind in {item.value for item in InputKind} else normalized_kind,
        )
        object.__setattr__(self, "state", _coerce_enum(self.state, InputState, "input.state"))
        object.__setattr__(self, "submitted_at", parse_timestamp(self.submitted_at, "input.submitted_at"))

        if self.original_name is not None:
            _require_text(self.original_name, "input.original_name")
        if self.declared_media_type is not None:
            _require_text(self.declared_media_type, "input.declared_media_type")
        if self.idempotency_key is not None:
            _require_text(self.idempotency_key, "input.idempotency_key")

        if normalized_kind in {InputKind.FILE.value, InputKind.STRUCTURED_DATA.value}:
            if self.original_name is None or not self.original_name.strip():
                raise RuntimeContractError("file and structured inputs require original_name")
            if self.source_uri is not None:
                raise RuntimeContractError("file and structured inputs cannot carry source_uri")
        elif normalized_kind in {InputKind.URL.value, InputKind.SITEMAP.value}:
            if self.source_uri is None:
                raise RuntimeContractError("URL and sitemap inputs require source_uri")
            object.__setattr__(
                self,
                "source_uri",
                _validate_http_uri(self.source_uri, "input.source_uri"),
            )
            if self.original_name is not None:
                raise RuntimeContractError("URL and sitemap inputs cannot carry original_name")
        else:
            if self.source_uri is None:
                raise RuntimeContractError("source inputs require a non-empty source reference")
            source_reference = _require_text(self.source_uri, "input.source_uri")
            if len(source_reference) > 2048 or any(ord(char) < 32 or ord(char) == 127 for char in source_reference):
                raise RuntimeContractError("input.source_uri is invalid or too long")
            if self.original_name is not None:
                raise RuntimeContractError("source inputs cannot carry original_name")

    def to_dict(self) -> dict[str, str | None]:
        return {
            "input_id": self.input_id,
            "case_id": self.case_id,
            "submitted_by": self.submitted_by,
            "kind": self.kind.value if isinstance(self.kind, InputKind) else self.kind,
            "submitted_at": format_timestamp(self.submitted_at),
            "original_name": self.original_name,
            "source_uri": self.source_uri,
            "declared_media_type": self.declared_media_type,
            "idempotency_key": self.idempotency_key,
            "state": self.state.value,
        }


@dataclass(frozen=True)
class PipelineJob:
    job_id: str
    case_id: str
    stage: JobStage
    state: JobState
    created_at: datetime | str
    updated_at: datetime | str
    attempt: int = 0
    max_attempts: int = 3
    progress_permille: int = 0
    started_at: datetime | str | None = None
    finished_at: datetime | str | None = None
    worker_id: str | None = None
    lease_expires_at: datetime | str | None = None
    failure_code: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.job_id, "job.job_id")
        _require_text(self.case_id, "job.case_id")
        object.__setattr__(self, "stage", _coerce_enum(self.stage, JobStage, "job.stage"))
        object.__setattr__(self, "state", _coerce_enum(self.state, JobState, "job.state"))

        created = parse_timestamp(self.created_at, "job.created_at")
        updated = parse_timestamp(self.updated_at, "job.updated_at")
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)
        if updated < created:
            raise RuntimeContractError("job.updated_at cannot precede created_at")

        for field_name in ("started_at", "finished_at", "lease_expires_at"):
            value = getattr(self, field_name)
            if value is not None:
                parsed = parse_timestamp(value, f"job.{field_name}")
                object.__setattr__(self, field_name, parsed)

        if isinstance(self.attempt, bool) or not isinstance(self.attempt, int) or self.attempt < 0:
            raise RuntimeContractError("job.attempt must be an integer >= 0")
        if isinstance(self.max_attempts, bool) or not isinstance(self.max_attempts, int) or self.max_attempts < 1:
            raise RuntimeContractError("job.max_attempts must be an integer >= 1")
        if self.attempt > self.max_attempts:
            raise RuntimeContractError("job.attempt cannot exceed max_attempts")
        if (
            isinstance(self.progress_permille, bool)
            or not isinstance(self.progress_permille, int)
            or not 0 <= self.progress_permille <= 1000
        ):
            raise RuntimeContractError("job.progress_permille must be an integer from 0 to 1000")

        if self.worker_id is not None:
            _require_text(self.worker_id, "job.worker_id")
        if self.failure_code is not None:
            _require_text(self.failure_code, "job.failure_code")

        if self.started_at is not None:
            if self.started_at < created or self.started_at > updated:
                raise RuntimeContractError("job.started_at is outside the job timeline")
        if self.finished_at is not None:
            if self.started_at is not None and self.finished_at < self.started_at:
                raise RuntimeContractError("job.finished_at precedes started_at")
            if self.finished_at > updated:
                raise RuntimeContractError("job.finished_at is after updated_at")

        if self.state == JobState.QUEUED:
            if self.worker_id is not None or self.lease_expires_at is not None or self.finished_at is not None:
                raise RuntimeContractError("queued jobs cannot hold a worker lease or finished_at")
        elif self.state == JobState.RUNNING:
            if self.worker_id is None or self.lease_expires_at is None or self.started_at is None:
                raise RuntimeContractError("running jobs require worker_id, lease_expires_at, and started_at")
            if self.finished_at is not None or self.lease_expires_at <= updated:
                raise RuntimeContractError("running jobs require an active lease and no finished_at")
        else:
            if self.finished_at is None or self.worker_id is not None or self.lease_expires_at is not None:
                raise RuntimeContractError("terminal jobs require finished_at and cannot retain a worker lease")

        if self.state in {
            JobState.RUNNING,
            JobState.SUCCEEDED,
            JobState.PARTIAL,
            JobState.BLOCKED,
            JobState.FAILED,
        } and self.attempt < 1:
            raise RuntimeContractError("executed jobs require at least one attempt")
        if self.state == JobState.RUNNING:
            if self.progress_permille == 1000:
                raise RuntimeContractError("running jobs cannot report completed progress")
            if self.failure_code is not None:
                raise RuntimeContractError("running jobs cannot carry failure_code")
        if self.state in {JobState.FAILED, JobState.BLOCKED} and self.failure_code is None:
            raise RuntimeContractError("failed and blocked jobs require a stable failure_code")
        if self.state == JobState.SUCCEEDED:
            if self.failure_code is not None:
                raise RuntimeContractError("succeeded jobs cannot carry failure_code")
            if self.progress_permille != 1000:
                raise RuntimeContractError("succeeded jobs must report completed progress")

    def to_dict(self) -> dict[str, str | int | None]:
        return {
            "job_id": self.job_id,
            "case_id": self.case_id,
            "stage": self.stage.value,
            "state": self.state.value,
            "created_at": format_timestamp(self.created_at),
            "updated_at": format_timestamp(self.updated_at),
            "attempt": self.attempt,
            "max_attempts": self.max_attempts,
            "progress_permille": self.progress_permille,
            "started_at": format_timestamp(self.started_at) if self.started_at else None,
            "finished_at": format_timestamp(self.finished_at) if self.finished_at else None,
            "worker_id": self.worker_id,
            "lease_expires_at": format_timestamp(self.lease_expires_at) if self.lease_expires_at else None,
            "failure_code": self.failure_code,
        }


_ALLOWED_TRANSITIONS: dict[JobState, frozenset[JobState]] = {
    JobState.QUEUED: frozenset({JobState.RUNNING, JobState.CANCELLED}),
    JobState.RUNNING: frozenset({
        JobState.SUCCEEDED,
        JobState.PARTIAL,
        JobState.BLOCKED,
        JobState.FAILED,
        JobState.CANCELLED,
    }),
    JobState.PARTIAL: frozenset({JobState.QUEUED, JobState.CANCELLED}),
    JobState.BLOCKED: frozenset({JobState.QUEUED, JobState.CANCELLED}),
    JobState.FAILED: frozenset({JobState.QUEUED, JobState.CANCELLED}),
    JobState.SUCCEEDED: frozenset(),
    JobState.CANCELLED: frozenset(),
}


def transition_job(
    job: PipelineJob,
    new_state: JobState | str,
    now: datetime | str,
    *,
    worker_id: str | None = None,
    lease_expires_at: datetime | str | None = None,
    progress_permille: int | None = None,
    failure_code: str | None = None,
) -> PipelineJob:
    """Return a new job version after validating a legal state transition."""
    target = _coerce_enum(new_state, JobState, "job.new_state")
    moment = parse_timestamp(now, "job.transition_at")
    if moment < job.updated_at:
        raise RuntimeContractError("job transitions cannot move time backwards")
    if target not in _ALLOWED_TRANSITIONS[job.state]:
        raise RuntimeContractError(
            f"illegal job transition: {job.state.value} -> {target.value}"
        )

    progress = job.progress_permille if progress_permille is None else progress_permille
    if (
        isinstance(progress, bool)
        or not isinstance(progress, int)
        or not 0 <= progress <= 1000
    ):
        raise RuntimeContractError("progress_permille must be an integer from 0 to 1000")

    if target == JobState.RUNNING:
        if job.attempt >= job.max_attempts:
            raise RuntimeContractError("job retry limit exhausted")
        worker = _require_text(worker_id, "job.worker_id")
        if lease_expires_at is None:
            raise RuntimeContractError("running transition requires lease_expires_at")
        lease = parse_timestamp(lease_expires_at, "job.lease_expires_at")
        if lease <= moment:
            raise RuntimeContractError("job lease must expire after transition time")
        return replace(
            job,
            state=target,
            updated_at=moment,
            attempt=job.attempt + 1,
            progress_permille=progress,
            started_at=job.started_at or moment,
            finished_at=None,
            worker_id=worker,
            lease_expires_at=lease,
            failure_code=None,
        )

    if target == JobState.QUEUED:
        if job.attempt >= job.max_attempts:
            raise RuntimeContractError("job retry limit exhausted")
        return replace(
            job,
            state=target,
            updated_at=moment,
            progress_permille=0,
            finished_at=None,
            worker_id=None,
            lease_expires_at=None,
            failure_code=None,
        )

    if target in {JobState.FAILED, JobState.BLOCKED}:
        code = _require_text(failure_code, "job.failure_code")
    else:
        code = None

    if target == JobState.SUCCEEDED:
        progress = 1000

    return replace(
        job,
        state=target,
        updated_at=moment,
        progress_permille=progress,
        finished_at=moment,
        worker_id=None,
        lease_expires_at=None,
        failure_code=code,
    )


@dataclass(frozen=True)
class RunInputRef:
    input_id: str
    artifact_sha256: str
    evidence_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _require_text(self.input_id, "run_input.input_id")
        if not isinstance(self.artifact_sha256, str) or re.fullmatch(r"[0-9a-f]{64}", self.artifact_sha256) is None:
            raise RuntimeContractError("run_input.artifact_sha256 must be lowercase SHA-256")
        if not isinstance(self.evidence_ids, (tuple, list)):
            raise RuntimeContractError("run_input.evidence_ids must be a sequence")
        evidence_ids = tuple(sorted(_require_text(value, "run_input.evidence_id") for value in self.evidence_ids))
        if len(evidence_ids) != len(set(evidence_ids)):
            raise RuntimeContractError("run_input.evidence_ids cannot contain duplicates")
        object.__setattr__(self, "evidence_ids", evidence_ids)

    def to_dict(self) -> dict[str, str | list[str]]:
        return {
            "input_id": self.input_id,
            "artifact_sha256": self.artifact_sha256,
            "evidence_ids": list(self.evidence_ids),
        }


@dataclass(frozen=True)
class RunEvidenceRef:
    input_id: str
    evidence_id: str
    source_id: str
    source_artifact_id: str
    source_artifact_sha256: str
    extraction_artifact_id: str
    extraction_artifact_sha256: str
    normalization_ids: tuple[str, ...] = ()
    review_decision_id: str | None = None
    review_state: str = "pending"

    def __post_init__(self) -> None:
        for name in (
            "input_id", "evidence_id", "source_id", "source_artifact_id",
            "extraction_artifact_id", "review_state",
        ):
            _require_text(getattr(self, name), f"run_evidence.{name}")
        for name in ("source_artifact_sha256", "extraction_artifact_sha256"):
            value = getattr(self, name)
            if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
                raise RuntimeContractError(f"run_evidence.{name} must be lowercase SHA-256")
        if not isinstance(self.normalization_ids, (tuple, list)):
            raise RuntimeContractError("run_evidence.normalization_ids must be a sequence")
        normalization_ids = tuple(sorted(
            _require_text(value, "run_evidence.normalization_id")
            for value in self.normalization_ids
        ))
        if len(normalization_ids) != len(set(normalization_ids)):
            raise RuntimeContractError("run_evidence.normalization_ids cannot contain duplicates")
        object.__setattr__(self, "normalization_ids", normalization_ids)
        if self.review_decision_id is not None:
            _require_text(self.review_decision_id, "run_evidence.review_decision_id")

    def to_dict(self) -> dict[str, object]:
        return {
            "input_id": self.input_id,
            "evidence_id": self.evidence_id,
            "source_id": self.source_id,
            "source_artifact_id": self.source_artifact_id,
            "source_artifact_sha256": self.source_artifact_sha256,
            "extraction_artifact_id": self.extraction_artifact_id,
            "extraction_artifact_sha256": self.extraction_artifact_sha256,
            "normalization_ids": list(self.normalization_ids),
            "review_decision_id": self.review_decision_id,
            "review_state": self.review_state,
        }


@dataclass(frozen=True)
class RunManifest:
    run_id: str
    case_id: str
    profile_id: str
    profile_version: str
    ruleset_version: str
    as_of: datetime | str
    software_commit_sha: str
    created_at: datetime | str
    inputs: tuple[RunInputRef, ...]
    evidence_refs: tuple[RunEvidenceRef, ...] = ()
    profile_input_sha256: str | None = None

    def __post_init__(self) -> None:
        for name in (
            "run_id",
            "case_id",
            "profile_id",
            "profile_version",
            "ruleset_version",
            "software_commit_sha",
        ):
            _require_text(getattr(self, name), f"run.{name}")
        if re.fullmatch(r"[0-9a-f]{7,40}", self.software_commit_sha) is None:
            raise RuntimeContractError("run.software_commit_sha must be a 7-40 character lowercase Git SHA")
        object.__setattr__(self, "as_of", parse_timestamp(self.as_of, "run.as_of"))
        object.__setattr__(self, "created_at", parse_timestamp(self.created_at, "run.created_at"))
        if not isinstance(self.inputs, (tuple, list)):
            raise RuntimeContractError("run.inputs must be a sequence of RunInputRef records")
        raw_inputs = tuple(self.inputs)
        if any(not isinstance(item, RunInputRef) for item in raw_inputs):
            raise RuntimeContractError("run.inputs must contain RunInputRef records")
        inputs = tuple(sorted(raw_inputs, key=lambda item: item.input_id))
        input_ids = [item.input_id for item in inputs]
        if len(input_ids) != len(set(input_ids)):
            raise RuntimeContractError("run.inputs cannot contain duplicate input_id values")
        object.__setattr__(self, "inputs", inputs)
        if not isinstance(self.evidence_refs, (tuple, list)):
            raise RuntimeContractError("run.evidence_refs must be a sequence of RunEvidenceRef records")
        raw_refs = tuple(self.evidence_refs)
        if any(not isinstance(item, RunEvidenceRef) for item in raw_refs):
            raise RuntimeContractError("run.evidence_refs must contain RunEvidenceRef records")
        evidence_refs = tuple(sorted(raw_refs, key=lambda item: item.evidence_id))
        evidence_ids = [item.evidence_id for item in evidence_refs]
        if len(evidence_ids) != len(set(evidence_ids)):
            raise RuntimeContractError("run.evidence_refs cannot contain duplicate evidence IDs")
        object.__setattr__(self, "evidence_refs", evidence_refs)
        if self.profile_input_sha256 is not None and (
            not isinstance(self.profile_input_sha256, str)
            or re.fullmatch(r"[0-9a-f]{64}", self.profile_input_sha256) is None
        ):
            raise RuntimeContractError("run.profile_input_sha256 must be lowercase SHA-256")

    def payload(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "case_id": self.case_id,
            "profile_id": self.profile_id,
            "profile_version": self.profile_version,
            "ruleset_version": self.ruleset_version,
            "as_of": format_timestamp(self.as_of),
            "software_commit_sha": self.software_commit_sha,
            "created_at": format_timestamp(self.created_at),
            "inputs": [item.to_dict() for item in self.inputs],
            "evidence_refs": [item.to_dict() for item in self.evidence_refs],
            "profile_input_sha256": self.profile_input_sha256,
        }

    @property
    def manifest_sha256(self) -> str:
        return hashlib.sha256(canonical_bytes(self.payload())).hexdigest()

    def to_dict(self) -> dict[str, object]:
        result = self.payload()
        result["manifest_sha256"] = self.manifest_sha256
        return result
