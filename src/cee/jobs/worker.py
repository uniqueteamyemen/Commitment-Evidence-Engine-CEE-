"""Runnable database-backed worker for CEE pipeline jobs."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Event, Lock, Thread
from typing import Any, Callable
import hashlib
import math

from ..schema import canonical_bytes
from ..runtime.contracts import JobStage
from .repository import (
    JobCancellationRequested,
    JobCheckpointConflictError,
    JobLeaseLostError,
    JobRecord,
    PipelineJobRepository,
)


class PermanentJobError(RuntimeError):
    """A handler failure that must not be retried."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        if not isinstance(code, str) or not code.replace("_", "").isalnum() or len(code) > 160:
            raise ValueError("permanent error code must be a stable identifier")
        self.code = code.upper()


JobHandler = Callable[["JobExecutionContext", dict[str, Any]], Any]
CheckpointHandler = Callable[[Any, str], Any]


class _AutomaticLeaseRenewer:
    """Renew a running job lease only while its handler remains active."""

    def __init__(
        self,
        context: "JobExecutionContext",
        *,
        interval_seconds: float,
    ) -> None:
        self._context = context
        self._interval_seconds = interval_seconds
        self._stop = Event()
        self._thread = Thread(
            target=self._run,
            name=f"cee-lease-{context.job.job_id}",
            daemon=True,
        )
        self._error: Exception | None = None
        self._error_lock = Lock()

    def __enter__(self) -> "_AutomaticLeaseRenewer":
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> bool:
        self._stop.set()
        self._thread.join()
        with self._error_lock:
            heartbeat_error = self._error
        if isinstance(heartbeat_error, (JobLeaseLostError, JobCancellationRequested)):
            raise heartbeat_error
        if exc_type is None and heartbeat_error is not None:
            raise heartbeat_error
        return False

    def _run(self) -> None:
        context = self._context
        while not self._stop.wait(self._interval_seconds):
            try:
                context.repository.heartbeat(
                    tenant_id=context.job.tenant_id,
                    case_id=context.job.case_id,
                    job_id=context.job.job_id,
                    worker_id=context.worker_id,
                    lease_token=context._lease_token,
                    lease_seconds=context.lease_seconds,
                )
            except (JobLeaseLostError, JobCancellationRequested) as exc:
                with self._error_lock:
                    self._error = exc
                self._stop.set()
                return
            except Exception as exc:
                # A transient database failure gets another attempt at the next
                # interval. A later successful heartbeat clears this error.
                with self._error_lock:
                    self._error = exc
            else:
                with self._error_lock:
                    self._error = None


class JobHandlerRegistry:
    """Explicit registry of executable pipeline-stage handlers."""

    def __init__(self) -> None:
        self._handlers: dict[JobStage, JobHandler] = {}

    def register(self, stage: JobStage | str, handler: JobHandler) -> None:
        try:
            key = JobStage(stage)
        except (ValueError, TypeError) as exc:
            raise ValueError("unsupported pipeline stage") from exc
        if not callable(handler):
            raise TypeError("job handler must be callable")
        if key in self._handlers:
            raise ValueError(f"a handler is already registered for {key.value}")
        self._handlers[key] = handler

    def get(self, stage: JobStage | str) -> JobHandler | None:
        return self._handlers.get(JobStage(stage))

    def __len__(self) -> int:
        return len(self._handlers)


@dataclass
class JobExecutionContext:
    repository: PipelineJobRepository
    job: JobRecord
    worker_id: str
    lease_seconds: int

    @property
    def _lease_token(self) -> str:
        if not self.job.lease_token:
            raise JobLeaseLostError(self.job.job_id)
        return self.job.lease_token

    @property
    def idempotency_scope(self) -> str:
        return f"cee-job:{self.job.job_id}:{self.job.stage}"

    def heartbeat(self) -> None:
        self.job = self.repository.heartbeat(
            tenant_id=self.job.tenant_id,
            case_id=self.job.case_id,
            job_id=self.job.job_id,
            worker_id=self.worker_id,
            lease_token=self._lease_token,
            lease_seconds=self.lease_seconds,
        )

    def update_progress(self, progress_permille: int) -> None:
        self.job = self.repository.heartbeat(
            tenant_id=self.job.tenant_id,
            case_id=self.job.case_id,
            job_id=self.job.job_id,
            worker_id=self.worker_id,
            lease_token=self._lease_token,
            lease_seconds=self.lease_seconds,
            progress_permille=progress_permille,
        )

    def check_cancelled(self) -> None:
        self.repository.check_worker_state(
            tenant_id=self.job.tenant_id,
            case_id=self.job.case_id,
            job_id=self.job.job_id,
            worker_id=self.worker_id,
            lease_token=self._lease_token,
        )

    def run_checkpoint(
        self,
        checkpoint_key: str,
        input_value: Any,
        handler: CheckpointHandler,
    ) -> Any:
        """Run/replay a checkpoint with a stable downstream idempotency key.

        If a process dies after an external side effect but before the checkpoint
        transaction commits, the handler may run again. Pass the supplied key to
        downstream systems that support idempotent requests.
        """
        self.check_cancelled()
        input_sha256 = hashlib.sha256(canonical_bytes(input_value)).hexdigest()
        existing = self.job.checkpoint_json.get(checkpoint_key)
        if existing is not None:
            if existing.get("input_sha256") != input_sha256:
                raise JobCheckpointConflictError(
                    f"checkpoint {checkpoint_key!r} was already completed with different input"
                )
            return existing.get("output_json")

        idempotency_key = f"{self.idempotency_scope}:{checkpoint_key}"
        output = handler(input_value, idempotency_key)
        saved, _created = self.repository.save_checkpoint(
            tenant_id=self.job.tenant_id,
            case_id=self.job.case_id,
            job_id=self.job.job_id,
            worker_id=self.worker_id,
            lease_token=self._lease_token,
            checkpoint_key=checkpoint_key,
            input_sha256=input_sha256,
            idempotency_key=idempotency_key,
            output_json=output,
        )
        refreshed = self.repository.get_job(
            tenant_id=self.job.tenant_id,
            case_id=self.job.case_id,
            job_id=self.job.job_id,
        )
        if refreshed is not None:
            self.job = refreshed
        return saved


class JobWorker:
    """Polling worker; concurrent instances coordinate through MySQL row locks."""

    def __init__(
        self,
        repository: PipelineJobRepository,
        handlers: JobHandlerRegistry,
        *,
        worker_id: str,
        lease_seconds: int = 60,
        retry_delay_seconds: int = 2,
        heartbeat_interval_seconds: float | None = None,
    ) -> None:
        if not isinstance(worker_id, str) or not worker_id.strip() or len(worker_id) > 128:
            raise ValueError("worker_id must contain 1-128 characters")
        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, int)
            or lease_seconds < 1
            or isinstance(retry_delay_seconds, bool)
            or not isinstance(retry_delay_seconds, int)
            or retry_delay_seconds < 0
        ):
            raise ValueError("lease_seconds must be positive and retry delay non-negative")
        interval = (
            lease_seconds / 3
            if heartbeat_interval_seconds is None
            else heartbeat_interval_seconds
        )
        if (
            isinstance(interval, bool)
            or not isinstance(interval, (int, float))
            or not math.isfinite(interval)
            or interval <= 0
            or interval >= lease_seconds / 2
        ):
            raise ValueError(
                "heartbeat interval must be positive and less than half the lease duration"
            )
        self.repository = repository
        self.handlers = handlers
        self.worker_id = worker_id
        self.lease_seconds = lease_seconds
        self.retry_delay_seconds = retry_delay_seconds
        self.heartbeat_interval_seconds = float(interval)

    def run_once(self) -> bool:
        job = self.repository.claim_next(
            worker_id=self.worker_id,
            lease_seconds=self.lease_seconds,
        )
        if job is None:
            return False

        try:
            handler = self.handlers.get(job.stage)
            if handler is None:
                raise PermanentJobError(
                    "HANDLER_NOT_REGISTERED",
                    f"No handler is registered for stage {job.stage}.",
                )
            context = JobExecutionContext(
                self.repository, job, self.worker_id, self.lease_seconds
            )
            context.check_cancelled()
            # Short handlers finish before the first interval and perform no
            # automatic heartbeat write. Long handlers renew until they return.
            with _AutomaticLeaseRenewer(
                context,
                interval_seconds=self.heartbeat_interval_seconds,
            ):
                handler(context, dict(job.payload_json))
            context.check_cancelled()
            self.repository.finish_success(
                tenant_id=job.tenant_id,
                case_id=job.case_id,
                job_id=job.job_id,
                worker_id=self.worker_id,
                lease_token=job.lease_token or "",
            )
        except JobCancellationRequested:
            try:
                self.repository.finish_cancelled(
                    tenant_id=job.tenant_id,
                    case_id=job.case_id,
                    job_id=job.job_id,
                    worker_id=self.worker_id,
                    lease_token=job.lease_token or "",
                )
            except JobLeaseLostError:
                pass
        except JobLeaseLostError:
            # A newer lease owner is responsible for continuation/recovery.
            pass
        except PermanentJobError as exc:
            try:
                self.repository.fail_attempt(
                    tenant_id=job.tenant_id,
                    case_id=job.case_id,
                    job_id=job.job_id,
                    worker_id=self.worker_id,
                    lease_token=job.lease_token or "",
                    failure_code=exc.code,
                    failure_detail=str(exc),
                    retryable=False,
                )
            except JobLeaseLostError:
                pass
        except Exception as exc:
            try:
                self.repository.fail_attempt(
                    tenant_id=job.tenant_id,
                    case_id=job.case_id,
                    job_id=job.job_id,
                    worker_id=self.worker_id,
                    lease_token=job.lease_token or "",
                    failure_code="HANDLER_ERROR",
                    failure_detail=f"{type(exc).__name__}: {exc}",
                    retryable=True,
                    retry_delay_seconds=self.retry_delay_seconds,
                )
            except JobLeaseLostError:
                pass
        return True

    def run_forever(
        self,
        stop_event: Event,
        *,
        poll_interval_seconds: float = 1.0,
    ) -> None:
        if poll_interval_seconds <= 0:
            raise ValueError("poll_interval_seconds must be positive")
        while not stop_event.is_set():
            if not self.run_once():
                stop_event.wait(poll_interval_seconds)
