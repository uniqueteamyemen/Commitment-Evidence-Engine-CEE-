"""MySQL-backed repository for durable CEE pipeline jobs."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from typing import Any
from uuid import uuid4

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ..persistence.models import CaseRow, PipelineJobRow
from ..runtime.contracts import JobStage, JobState
from ..schema import canonical_bytes, format_timestamp


class JobCaseNotFoundError(LookupError):
    """The tenant-scoped case does not exist."""


class JobNotFoundError(LookupError):
    """The tenant-scoped job does not exist."""


class JobLeaseLostError(RuntimeError):
    """The caller no longer owns a live lease for this job."""


class JobCancellationRequested(RuntimeError):
    """The job has received a cooperative cancellation request."""


class JobCheckpointConflictError(RuntimeError):
    """A checkpoint key was reused with different input."""


@dataclass(frozen=True)
class JobRecord:
    job_id: str
    tenant_id: str
    case_id: str
    stage: str
    state: str
    created_at: datetime
    updated_at: datetime
    attempt: int
    max_attempts: int
    progress_permille: int
    started_at: datetime | None
    finished_at: datetime | None
    worker_id: str | None
    lease_expires_at: datetime | None
    lease_token: str | None
    available_at: datetime | None
    cancel_requested_at: datetime | None
    failure_code: str | None
    failure_detail: str | None
    last_error_code: str | None
    last_error_detail: str | None
    payload_json: dict[str, Any]
    checkpoint_json: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        """Public response; the fencing token is never exposed."""
        return {
            "job_id": self.job_id,
            "tenant_id": self.tenant_id,
            "case_id": self.case_id,
            "stage": self.stage,
            "state": self.state,
            "created_at": format_timestamp(self.created_at),
            "updated_at": format_timestamp(self.updated_at),
            "attempt": self.attempt,
            "max_attempts": self.max_attempts,
            "progress_permille": self.progress_permille,
            "started_at": format_timestamp(self.started_at) if self.started_at else None,
            "finished_at": format_timestamp(self.finished_at) if self.finished_at else None,
            "worker_id": self.worker_id,
            "lease_expires_at": format_timestamp(self.lease_expires_at) if self.lease_expires_at else None,
            "available_at": format_timestamp(self.available_at) if self.available_at else None,
            "cancel_requested_at": format_timestamp(self.cancel_requested_at) if self.cancel_requested_at else None,
            "failure_code": self.failure_code,
            "failure_detail": self.failure_detail,
            "last_error_code": self.last_error_code,
            "last_error_detail": self.last_error_detail,
            "payload": deepcopy(self.payload_json),
            "checkpoints": deepcopy(self.checkpoint_json),
        }


def _now(value: datetime | None = None) -> datetime:
    result = value or datetime.now(timezone.utc)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("job timestamps must be timezone-aware")
    return result.astimezone(timezone.utc)


def _json_value(value: Any, field: str) -> Any:
    try:
        encoded = json.dumps(
            value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        )
        return json.loads(encoded)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must contain JSON-compatible values") from exc


def _digest(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def _record(row: PipelineJobRow) -> JobRecord:
    return JobRecord(
        job_id=row.job_id,
        tenant_id=row.tenant_id,
        case_id=row.case_id,
        stage=row.stage,
        state=row.state,
        created_at=row.created_at,
        updated_at=row.updated_at,
        attempt=row.attempt,
        max_attempts=row.max_attempts,
        progress_permille=row.progress_permille,
        started_at=row.started_at,
        finished_at=row.finished_at,
        worker_id=row.worker_id,
        lease_expires_at=row.lease_expires_at,
        lease_token=row.lease_token,
        available_at=row.available_at,
        cancel_requested_at=row.cancel_requested_at,
        failure_code=row.failure_code,
        failure_detail=row.failure_detail,
        last_error_code=row.last_error_code,
        last_error_detail=row.last_error_detail,
        payload_json=deepcopy(row.payload_json or {}),
        checkpoint_json=deepcopy(row.checkpoint_json or {}),
    )


class PipelineJobRepository:
    """Durable queue semantics implemented with MySQL transactions and row locks."""

    TERMINAL_STATES = frozenset(
        {"succeeded", "partial", "blocked", "failed", "cancelled"}
    )

    def __init__(self, session_factory: Any) -> None:
        self._session_factory = session_factory

    def create_job(
        self,
        *,
        tenant_id: str,
        case_id: str,
        stage: JobStage | str,
        payload: dict[str, Any] | None = None,
        max_attempts: int = 3,
        job_id: str | None = None,
        now: datetime | None = None,
    ) -> JobRecord:
        moment = _now(now)
        try:
            stage_value = JobStage(stage).value
        except (ValueError, TypeError) as exc:
            raise ValueError("unsupported job stage") from exc
        if (
            isinstance(max_attempts, bool)
            or not isinstance(max_attempts, int)
            or not 1 <= max_attempts <= 10
        ):
            raise ValueError("max_attempts must be between 1 and 10")
        payload_value = _json_value(payload if payload is not None else {}, "payload")
        if not isinstance(payload_value, dict):
            raise ValueError("payload must be a JSON object")
        identifier = job_id or f"job-{uuid4().hex}"

        with self._session_factory() as session, session.begin():
            case = session.execute(
                select(CaseRow.case_id).where(
                    CaseRow.tenant_id == tenant_id,
                    CaseRow.case_id == case_id,
                )
            ).scalar_one_or_none()
            if case is None:
                raise JobCaseNotFoundError(case_id)
            row = PipelineJobRow(
                job_id=identifier,
                tenant_id=tenant_id,
                case_id=case_id,
                stage=stage_value,
                state=JobState.QUEUED.value,
                created_at=moment,
                updated_at=moment,
                attempt=0,
                max_attempts=max_attempts,
                progress_permille=0,
                started_at=None,
                finished_at=None,
                worker_id=None,
                lease_expires_at=None,
                lease_token=None,
                available_at=moment,
                cancel_requested_at=None,
                failure_code=None,
                failure_detail=None,
                last_error_code=None,
                last_error_detail=None,
                payload_json=payload_value,
                checkpoint_json={},
            )
            session.add(row)
            session.flush()
            return _record(row)

    def get_job(
        self, *, tenant_id: str, case_id: str, job_id: str
    ) -> JobRecord | None:
        with self._session_factory() as session:
            row = session.execute(
                select(PipelineJobRow).where(
                    PipelineJobRow.tenant_id == tenant_id,
                    PipelineJobRow.case_id == case_id,
                    PipelineJobRow.job_id == job_id,
                )
            ).scalar_one_or_none()
            return _record(row) if row is not None else None

    def list_jobs(
        self, *, tenant_id: str, case_id: str, limit: int = 100
    ) -> list[JobRecord]:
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
                raise JobCaseNotFoundError(case_id)
            rows = session.execute(
                select(PipelineJobRow)
                .where(
                    PipelineJobRow.tenant_id == tenant_id,
                    PipelineJobRow.case_id == case_id,
                )
                .order_by(PipelineJobRow.created_at.desc(), PipelineJobRow.job_id)
                .limit(limit)
            ).scalars().all()
            return [_record(row) for row in rows]

    def claim_next(
        self,
        *,
        worker_id: str,
        lease_seconds: int = 60,
        tenant_id: str | None = None,
        case_id: str | None = None,
        now: datetime | None = None,
    ) -> JobRecord | None:
        """Commit terminalization batches, then claim one job with attempt-local progress."""
        if not isinstance(worker_id, str) or not worker_id.strip() or len(worker_id) > 128:
            raise ValueError("worker_id must contain 1-128 characters")
        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, int)
            or lease_seconds < 1
        ):
            raise ValueError("lease_seconds must be a positive integer")
        if tenant_id is not None and (
            not isinstance(tenant_id, str) or not tenant_id.strip()
        ):
            raise ValueError("tenant_id scope must be non-empty when supplied")
        if case_id is not None and (
            not isinstance(case_id, str) or not case_id.strip()
        ):
            raise ValueError("case_id scope must be non-empty when supplied")
        scope_filters = []
        if tenant_id is not None:
            scope_filters.append(PipelineJobRow.tenant_id == tenant_id)
        if case_id is not None:
            scope_filters.append(PipelineJobRow.case_id == case_id)

        # Commit terminal state transitions before looking for another batch.
        # Otherwise a scan cap followed by an exception can roll back every
        # finalized row and permanently starve later claimable jobs.
        while True:
            moment = _now(now)
            eligible = or_(
                and_(
                    PipelineJobRow.state == JobState.QUEUED.value,
                    or_(
                        PipelineJobRow.available_at.is_(None),
                        PipelineJobRow.available_at <= moment,
                    ),
                ),
                and_(
                    PipelineJobRow.state == JobState.RUNNING.value,
                    PipelineJobRow.lease_expires_at <= moment,
                ),
            )
            with self._session_factory() as session, session.begin():
                terminalizable = session.execute(
                    select(PipelineJobRow)
                    .where(
                        eligible,
                        or_(
                            PipelineJobRow.cancel_requested_at.is_not(None),
                            PipelineJobRow.attempt >= PipelineJobRow.max_attempts,
                        ),
                        *scope_filters,
                    )
                    .order_by(PipelineJobRow.created_at, PipelineJobRow.job_id)
                    .limit(100)
                    .with_for_update(skip_locked=True)
                ).scalars().all()

                if terminalizable:
                    for row in terminalizable:
                        row.updated_at = moment
                        row.finished_at = moment
                        row.worker_id = None
                        row.lease_expires_at = None
                        row.lease_token = None
                        if row.cancel_requested_at is not None:
                            row.state = JobState.CANCELLED.value
                            row.failure_code = None
                            row.failure_detail = None
                        else:
                            row.state = JobState.FAILED.value
                            row.failure_code = "LEASE_RETRY_LIMIT"
                            row.failure_detail = (
                                "Worker lease expired after maximum attempts."
                            )
                    session.flush()
                    # Exiting the transaction commits this batch. Then scan
                    # the next batch rather than raising inside the transaction.
                    continue

            moment = _now(now)
            eligible = or_(
                and_(
                    PipelineJobRow.state == JobState.QUEUED.value,
                    or_(
                        PipelineJobRow.available_at.is_(None),
                        PipelineJobRow.available_at <= moment,
                    ),
                ),
                and_(
                    PipelineJobRow.state == JobState.RUNNING.value,
                    PipelineJobRow.lease_expires_at <= moment,
                ),
            )
            with self._session_factory() as session, session.begin():
                row = session.execute(
                    select(PipelineJobRow)
                    .where(
                        eligible,
                        PipelineJobRow.cancel_requested_at.is_(None),
                        PipelineJobRow.attempt < PipelineJobRow.max_attempts,
                        *scope_filters,
                    )
                    .order_by(PipelineJobRow.created_at, PipelineJobRow.job_id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                ).scalar_one_or_none()

                if row is None:
                    return None

                was_expired_running = row.state == JobState.RUNNING.value
                if was_expired_running:
                    # Progress is attempt-local on lease recovery as well as
                    # explicit retries. Durable checkpoints remain untouched.
                    row.progress_permille = 0
                row.state = JobState.RUNNING.value
                row.attempt += 1
                row.updated_at = moment
                row.started_at = row.started_at or moment
                row.finished_at = None
                row.worker_id = worker_id
                row.lease_expires_at = moment + timedelta(seconds=lease_seconds)
                row.lease_token = str(uuid4())
                row.failure_code = None
                row.failure_detail = None
                session.flush()
                return _record(row)

    def _owned_row(
        self,
        session: Session,
        *,
        tenant_id: str,
        case_id: str,
        job_id: str,
        worker_id: str,
        lease_token: str,
        now: datetime,
    ) -> PipelineJobRow:
        row = session.execute(
            select(PipelineJobRow)
            .where(
                PipelineJobRow.tenant_id == tenant_id,
                PipelineJobRow.case_id == case_id,
                PipelineJobRow.job_id == job_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if row is None:
            raise JobNotFoundError(job_id)
        if (
            row.state != JobState.RUNNING.value
            or row.worker_id != worker_id
            or row.lease_token != lease_token
            or row.lease_expires_at is None
            or row.lease_expires_at <= now
        ):
            raise JobLeaseLostError(job_id)
        if row.cancel_requested_at is not None:
            raise JobCancellationRequested(job_id)
        return row

    def check_worker_state(
        self,
        *,
        tenant_id: str,
        case_id: str,
        job_id: str,
        worker_id: str,
        lease_token: str,
        now: datetime | None = None,
    ) -> JobRecord:
        moment = _now(now)
        with self._session_factory() as session:
            row = session.execute(
                select(PipelineJobRow).where(
                    PipelineJobRow.tenant_id == tenant_id,
                    PipelineJobRow.case_id == case_id,
                    PipelineJobRow.job_id == job_id,
                )
            ).scalar_one_or_none()
            if row is None:
                raise JobNotFoundError(job_id)
            if (
                row.state != JobState.RUNNING.value
                or row.worker_id != worker_id
                or row.lease_token != lease_token
                or row.lease_expires_at is None
                or row.lease_expires_at <= moment
            ):
                raise JobLeaseLostError(job_id)
            if row.cancel_requested_at is not None:
                raise JobCancellationRequested(job_id)
            return _record(row)

    def heartbeat(
        self,
        *,
        tenant_id: str,
        case_id: str,
        job_id: str,
        worker_id: str,
        lease_token: str,
        lease_seconds: int = 60,
        progress_permille: int | None = None,
        now: datetime | None = None,
    ) -> JobRecord:
        moment = _now(now)
        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, int)
            or lease_seconds < 1
        ):
            raise ValueError("lease_seconds must be a positive integer")
        if progress_permille is not None and (
            isinstance(progress_permille, bool)
            or not isinstance(progress_permille, int)
            or not 0 <= progress_permille <= 999
        ):
            raise ValueError("running progress must be an integer from 0 to 999")

        with self._session_factory() as session, session.begin():
            row = self._owned_row(
                session,
                tenant_id=tenant_id,
                case_id=case_id,
                job_id=job_id,
                worker_id=worker_id,
                lease_token=lease_token,
                now=moment,
            )
            if progress_permille is not None:
                if progress_permille < row.progress_permille:
                    raise ValueError("job progress cannot move backwards")
                row.progress_permille = progress_permille
            row.updated_at = moment
            row.lease_expires_at = moment + timedelta(seconds=lease_seconds)
            session.flush()
            return _record(row)

    def save_checkpoint(
        self,
        *,
        tenant_id: str,
        case_id: str,
        job_id: str,
        worker_id: str,
        lease_token: str,
        checkpoint_key: str,
        input_sha256: str,
        idempotency_key: str,
        output_json: Any,
        now: datetime | None = None,
    ) -> tuple[Any, bool]:
        """Persist a checkpoint once; return (output, was_created)."""
        if (
            not isinstance(checkpoint_key, str)
            or re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", checkpoint_key) is None
        ):
            raise ValueError("checkpoint_key must use 1-128 safe identifier characters")
        if re.fullmatch(r"[0-9a-f]{64}", input_sha256 or "") is None:
            raise ValueError("input_sha256 must be a lowercase SHA-256 digest")
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise ValueError("idempotency_key is required")
        output_value = _json_value(output_json, "checkpoint output")
        output_sha256 = _digest(output_value)
        moment = _now(now)

        with self._session_factory() as session, session.begin():
            row = self._owned_row(
                session,
                tenant_id=tenant_id,
                case_id=case_id,
                job_id=job_id,
                worker_id=worker_id,
                lease_token=lease_token,
                now=moment,
            )
            checkpoints = deepcopy(row.checkpoint_json or {})
            existing = checkpoints.get(checkpoint_key)
            if existing is not None:
                if existing.get("input_sha256") != input_sha256:
                    raise JobCheckpointConflictError(
                        f"checkpoint {checkpoint_key!r} was already completed with different input"
                    )
                return deepcopy(existing.get("output_json")), False

            checkpoints[checkpoint_key] = {
                "input_sha256": input_sha256,
                "idempotency_key": idempotency_key,
                "output_sha256": output_sha256,
                "output_json": output_value,
                "completed_at": format_timestamp(moment),
            }
            row.checkpoint_json = checkpoints
            row.updated_at = moment
            session.flush()
            return deepcopy(output_value), True

    def request_cancel(
        self, *, tenant_id: str, case_id: str, job_id: str,
        now: datetime | None = None,
    ) -> JobRecord:
        moment = _now(now)
        with self._session_factory() as session, session.begin():
            row = session.execute(
                select(PipelineJobRow)
                .where(
                    PipelineJobRow.tenant_id == tenant_id,
                    PipelineJobRow.case_id == case_id,
                    PipelineJobRow.job_id == job_id,
                )
                .with_for_update()
            ).scalar_one_or_none()
            if row is None:
                raise JobNotFoundError(job_id)
            if row.state in self.TERMINAL_STATES:
                return _record(row)
            row.cancel_requested_at = row.cancel_requested_at or moment
            row.updated_at = moment
            if row.state == JobState.QUEUED.value:
                row.state = JobState.CANCELLED.value
                row.finished_at = moment
                row.worker_id = None
                row.lease_expires_at = None
                row.lease_token = None
            session.flush()
            return _record(row)

    def finish_success(
        self, *, tenant_id: str, case_id: str, job_id: str,
        worker_id: str, lease_token: str, now: datetime | None = None,
    ) -> JobRecord:
        moment = _now(now)
        with self._session_factory() as session, session.begin():
            row = self._owned_row(
                session, tenant_id=tenant_id, case_id=case_id, job_id=job_id,
                worker_id=worker_id, lease_token=lease_token, now=moment,
            )
            row.state = JobState.SUCCEEDED.value
            row.progress_permille = 1000
            row.updated_at = moment
            row.finished_at = moment
            row.worker_id = None
            row.lease_expires_at = None
            row.lease_token = None
            session.flush()
            return _record(row)

    def finish_cancelled(
        self, *, tenant_id: str, case_id: str, job_id: str,
        worker_id: str, lease_token: str, now: datetime | None = None,
    ) -> JobRecord:
        moment = _now(now)
        with self._session_factory() as session, session.begin():
            row = session.execute(
                select(PipelineJobRow)
                .where(
                    PipelineJobRow.tenant_id == tenant_id,
                    PipelineJobRow.case_id == case_id,
                    PipelineJobRow.job_id == job_id,
                )
                .with_for_update()
            ).scalar_one_or_none()
            if row is None:
                raise JobNotFoundError(job_id)
            if (
                row.state != JobState.RUNNING.value
                or row.worker_id != worker_id
                or row.lease_token != lease_token
                or row.lease_expires_at is None
                or row.lease_expires_at <= moment
                or row.cancel_requested_at is None
            ):
                raise JobLeaseLostError(job_id)
            row.state = JobState.CANCELLED.value
            row.updated_at = moment
            row.finished_at = moment
            row.worker_id = None
            row.lease_expires_at = None
            row.lease_token = None
            session.flush()
            return _record(row)

    def fail_attempt(
        self, *, tenant_id: str, case_id: str, job_id: str,
        worker_id: str, lease_token: str, failure_code: str,
        failure_detail: str, retryable: bool = True,
        retry_delay_seconds: int = 1, now: datetime | None = None,
    ) -> JobRecord:
        moment = _now(now)
        if not isinstance(failure_code, str) or re.fullmatch(r"[A-Z0-9_]{1,160}", failure_code) is None:
            raise ValueError("failure_code must be a stable uppercase identifier")
        if (
            isinstance(retry_delay_seconds, bool)
            or not isinstance(retry_delay_seconds, int)
            or retry_delay_seconds < 0
        ):
            raise ValueError("retry_delay_seconds must be a non-negative integer")
        detail = (failure_detail or failure_code).strip()[:2000]

        with self._session_factory() as session, session.begin():
            row = session.execute(
                select(PipelineJobRow)
                .where(
                    PipelineJobRow.tenant_id == tenant_id,
                    PipelineJobRow.case_id == case_id,
                    PipelineJobRow.job_id == job_id,
                )
                .with_for_update()
            ).scalar_one_or_none()
            if row is None:
                raise JobNotFoundError(job_id)
            if (
                row.state != JobState.RUNNING.value
                or row.worker_id != worker_id
                or row.lease_token != lease_token
                or row.lease_expires_at is None
                or row.lease_expires_at <= moment
            ):
                raise JobLeaseLostError(job_id)

            if row.cancel_requested_at is not None:
                row.state = JobState.CANCELLED.value
                row.finished_at = moment
                row.failure_code = None
                row.failure_detail = None
            elif retryable and row.attempt < row.max_attempts:
                row.state = JobState.QUEUED.value
                row.available_at = moment + timedelta(seconds=retry_delay_seconds)
                # Progress is attempt-local. Retain durable checkpoints so the
                # next attempt can resume without replaying completed stages.
                row.progress_permille = 0
                row.failure_code = None
                row.failure_detail = None
                row.last_error_code = failure_code
                row.last_error_detail = detail
            else:
                row.state = JobState.FAILED.value
                row.finished_at = moment
                row.failure_code = failure_code
                row.failure_detail = detail
                row.last_error_code = failure_code
                row.last_error_detail = detail

            row.updated_at = moment
            row.worker_id = None
            row.lease_expires_at = None
            row.lease_token = None
            session.flush()
            return _record(row)
