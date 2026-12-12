from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event, Thread
from datetime import datetime, timedelta, timezone
import hashlib
import os
import subprocess
import sys
import tempfile
import time
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from cee.api import RequestContext, create_app
from cee.artifacts.repository import ArtifactRepository
from cee.jobs.repository import (
    JobCancellationRequested,
    JobCheckpointConflictError,
    JobLeaseLostError,
    PipelineJobRepository,
)
from cee.jobs.worker import JobHandlerRegistry, JobWorker
from cee.persistence.database import build_engine, build_session_factory
from cee.persistence.models import PipelineJobRow
from cee.runtime.contracts import JobStage
from cee.schema import canonical_bytes
from cee.storage import LocalFilesystemArtifactStorage

DATABASE_URL = os.environ.get("CEE_DATABASE_URL")
UTC = timezone.utc


@unittest.skipUnless(DATABASE_URL, "CEE_DATABASE_URL is required for worker integration tests")
class PipelineJobIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = build_engine(DATABASE_URL)
        cls.session_factory = build_session_factory(cls.engine)
        cls.artifact_repository = ArtifactRepository(cls.session_factory)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.tenant_id = f"worker-tenant-{uuid4().hex}"
        self.case_id = f"worker-case-{uuid4().hex}"
        self.artifact_repository.ensure_tenant(self.tenant_id, "Worker integration tenant")
        self.artifact_repository.create_case(
            tenant_id=self.tenant_id,
            actor_id="worker-integration-test",
            title="Worker lifecycle test",
            profile_id="shared.worker_test",
            profile_version="0.1",
            case_id=self.case_id,
        )
        self.repository = PipelineJobRepository(self.session_factory)

    def tearDown(self):
        # Do not leave runnable jobs that can be claimed by a later test.
        with self.session_factory() as session, session.begin():
            rows = session.execute(
                select(PipelineJobRow).where(PipelineJobRow.tenant_id == self.tenant_id)
            ).scalars().all()
            for row in rows:
                if row.state not in self.repository.TERMINAL_STATES:
                    row.state = "cancelled"
                    row.finished_at = datetime.now(UTC)
                    row.updated_at = row.finished_at
                    row.worker_id = None
                    row.lease_expires_at = None
                    row.lease_token = None

    def create_job(self, *, stage=JobStage.EXTRACTION, max_attempts=3, payload=None):
        return self.repository.create_job(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            stage=stage,
            max_attempts=max_attempts,
            payload=payload or {"source": "integration-test"},
        )

    def test_two_workers_atomically_claim_distinct_jobs(self):
        first = self.create_job()
        second = self.create_job()

        with ThreadPoolExecutor(max_workers=2) as pool:
            claimed = list(pool.map(
                lambda worker_id: self.repository.claim_next(
                    worker_id=worker_id, lease_seconds=60
                ),
                ("worker-a", "worker-b"),
            ))

        self.assertTrue(all(item is not None for item in claimed))
        self.assertEqual({item.job_id for item in claimed}, {first.job_id, second.job_id})
        self.assertNotEqual(claimed[0].lease_token, claimed[1].lease_token)

    def test_expired_lease_is_reclaimed_and_old_token_is_fenced(self):
        job = self.create_job()
        now = datetime.now(UTC)
        first = self.repository.claim_next(
            worker_id="worker-old", lease_seconds=60, now=now
        )
        self.assertEqual(first.job_id, job.job_id)

        with self.session_factory() as session, session.begin():
            row = session.execute(
                select(PipelineJobRow).where(PipelineJobRow.job_id == job.job_id)
            ).scalar_one()
            row.lease_expires_at = now - timedelta(seconds=1)

        second = self.repository.claim_next(
            worker_id="worker-new", lease_seconds=60, now=now
        )
        self.assertEqual(second.job_id, job.job_id)
        self.assertNotEqual(first.lease_token, second.lease_token)

        with self.assertRaises(JobLeaseLostError):
            self.repository.heartbeat(
                tenant_id=self.tenant_id,
                case_id=self.case_id,
                job_id=job.job_id,
                worker_id="worker-old",
                lease_token=first.lease_token,
                now=now,
            )

    def test_claim_finalizes_more_than_one_hundred_expired_jobs_without_starvation(self):
        now = datetime.now(UTC)
        expired_ids = [f"expired-{uuid4().hex}" for _ in range(101)]
        expired_created_at = now - timedelta(minutes=2)
        with self.session_factory() as session, session.begin():
            session.add_all([
                PipelineJobRow(
                    job_id=job_id,
                    tenant_id=self.tenant_id,
                    case_id=self.case_id,
                    stage=JobStage.EXTRACTION.value,
                    state="running",
                    created_at=expired_created_at + timedelta(microseconds=index),
                    updated_at=expired_created_at + timedelta(microseconds=index),
                    attempt=1,
                    max_attempts=1,
                    progress_permille=0,
                    started_at=expired_created_at,
                    finished_at=None,
                    worker_id="worker-that-disappeared",
                    lease_expires_at=now - timedelta(seconds=1),
                    lease_token=str(uuid4()),
                    available_at=expired_created_at,
                    cancel_requested_at=None,
                    failure_code=None,
                    failure_detail=None,
                    last_error_code=None,
                    last_error_detail=None,
                    payload_json={},
                    checkpoint_json={},
                )
                for index, job_id in enumerate(expired_ids)
            ])

        later_job = self.create_job(payload={"should_be_claimed": True})
        # Ensure the newly created job's available_at is not in the future
        # relative to the deterministic claim timestamp.
        now = datetime.now(UTC) + timedelta(seconds=1)
        claimed = self.repository.claim_next(
            worker_id="worker-after-expired-batch",
            lease_seconds=60,
            now=now,
        )

        self.assertEqual(claimed.job_id, later_job.job_id)
        self.assertEqual(claimed.state, "running")
        with self.session_factory() as session:
            expired_rows = session.execute(
                select(PipelineJobRow).where(
                    PipelineJobRow.tenant_id == self.tenant_id,
                    PipelineJobRow.job_id.in_(expired_ids),
                )
            ).scalars().all()
        self.assertEqual(len(expired_rows), 101)
        self.assertTrue(all(row.state == "failed" for row in expired_rows))
        self.assertTrue(all(row.failure_code == "LEASE_RETRY_LIMIT" for row in expired_rows))

    def test_retry_resets_progress_but_preserves_checkpoints(self):
        job = self.create_job(max_attempts=2)
        first = self.repository.claim_next(
            worker_id="worker-first-attempt", lease_seconds=60
        )
        self.repository.heartbeat(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
            worker_id="worker-first-attempt",
            lease_token=first.lease_token,
            lease_seconds=60,
            progress_permille=700,
        )

        checkpoint_input = {"document_id": "document-1"}
        input_sha256 = hashlib.sha256(canonical_bytes(checkpoint_input)).hexdigest()
        self.repository.save_checkpoint(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
            worker_id="worker-first-attempt",
            lease_token=first.lease_token,
            checkpoint_key="source-acquired",
            input_sha256=input_sha256,
            idempotency_key=f"cee-job:{job.job_id}:acquisition:source-acquired",
            output_json={"artifact_id": "artifact-1"},
        )

        retry = self.repository.fail_attempt(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
            worker_id="worker-first-attempt",
            lease_token=first.lease_token,
            failure_code="TRANSIENT_SOURCE_ERROR",
            failure_detail="temporary interruption after checkpoint",
            retry_delay_seconds=0,
        )
        self.assertEqual(retry.state, "queued")
        self.assertEqual(retry.progress_permille, 0)
        self.assertIn("source-acquired", retry.checkpoint_json)

        second = self.repository.claim_next(
            worker_id="worker-second-attempt", lease_seconds=60
        )
        self.assertEqual(second.job_id, job.job_id)
        self.assertEqual(second.attempt, 2)
        self.assertEqual(second.progress_permille, 0)
        self.assertIn("source-acquired", second.checkpoint_json)

        resumed = self.repository.heartbeat(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
            worker_id="worker-second-attempt",
            lease_token=second.lease_token,
            lease_seconds=60,
            progress_permille=200,
        )
        self.assertEqual(resumed.progress_permille, 200)
        self.assertIn("source-acquired", resumed.checkpoint_json)

    def test_retry_is_bounded_and_exposes_terminal_failure(self):
        job = self.create_job(max_attempts=2)
        now = datetime.now(UTC)
        first = self.repository.claim_next(
            worker_id="worker-a", lease_seconds=60, now=now
        )
        retry = self.repository.fail_attempt(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
            worker_id="worker-a",
            lease_token=first.lease_token,
            failure_code="SOURCE_TIMEOUT",
            failure_detail="first timeout",
            retry_delay_seconds=0,
            now=now + timedelta(seconds=1),
        )
        self.assertEqual(retry.state, "queued")
        self.assertEqual(retry.last_error_code, "SOURCE_TIMEOUT")

        second = self.repository.claim_next(
            worker_id="worker-b",
            lease_seconds=60,
            now=now + timedelta(seconds=1),
        )
        self.assertEqual(second.attempt, 2)
        failed = self.repository.fail_attempt(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
            worker_id="worker-b",
            lease_token=second.lease_token,
            failure_code="SOURCE_TIMEOUT",
            failure_detail="second timeout",
            retry_delay_seconds=0,
            now=now + timedelta(seconds=2),
        )
        self.assertEqual(failed.state, "failed")
        self.assertEqual(failed.failure_code, "SOURCE_TIMEOUT")
        self.assertEqual(failed.failure_detail, "second timeout")

    def test_checkpoint_replay_is_idempotent_and_rejects_changed_input(self):
        job = self.create_job()
        claimed = self.repository.claim_next(worker_id="worker-a", lease_seconds=60)
        value = {"source": "same-input"}
        digest = hashlib.sha256(canonical_bytes(value)).hexdigest()

        first, created = self.repository.save_checkpoint(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
            worker_id="worker-a",
            lease_token=claimed.lease_token,
            checkpoint_key="extract-text",
            input_sha256=digest,
            idempotency_key=f"cee-job:{job.job_id}:extract-text",
            output_json={"text": "extracted"},
        )
        replay, replay_created = self.repository.save_checkpoint(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
            worker_id="worker-a",
            lease_token=claimed.lease_token,
            checkpoint_key="extract-text",
            input_sha256=digest,
            idempotency_key=f"cee-job:{job.job_id}:extract-text",
            output_json={"text": "replay output must be ignored"},
        )
        self.assertTrue(created)
        self.assertFalse(replay_created)
        self.assertEqual(first, replay)
        self.assertEqual(replay, {"text": "extracted"})

        changed = hashlib.sha256(canonical_bytes({"source": "changed"})).hexdigest()
        with self.assertRaises(JobCheckpointConflictError):
            self.repository.save_checkpoint(
                tenant_id=self.tenant_id,
                case_id=self.case_id,
                job_id=job.job_id,
                worker_id="worker-a",
                lease_token=claimed.lease_token,
                checkpoint_key="extract-text",
                input_sha256=changed,
                idempotency_key=f"cee-job:{job.job_id}:extract-text",
                output_json={"text": "must not replace checkpoint"},
            )

    def test_cancellation_is_immediate_for_queued_and_cooperative_for_running(self):
        queued = self.create_job()
        cancelled = self.repository.request_cancel(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=queued.job_id,
        )
        self.assertEqual(cancelled.state, "cancelled")

        running_job = self.create_job()
        claimed = self.repository.claim_next(worker_id="worker-a", lease_seconds=60)
        self.assertEqual(claimed.job_id, running_job.job_id)
        self.repository.request_cancel(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=running_job.job_id,
        )
        with self.assertRaises(JobCancellationRequested):
            self.repository.check_worker_state(
                tenant_id=self.tenant_id,
                case_id=self.case_id,
                job_id=running_job.job_id,
                worker_id="worker-a",
                lease_token=claimed.lease_token,
            )
        finished = self.repository.finish_cancelled(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=running_job.job_id,
            worker_id="worker-a",
            lease_token=claimed.lease_token,
        )
        self.assertEqual(finished.state, "cancelled")

    def test_hard_process_exit_after_claim_is_recovered_by_new_worker(self):
        job = self.create_job()
        child_script = """
import os
from cee.jobs.repository import PipelineJobRepository
from cee.persistence.database import build_engine, build_session_factory

engine = build_engine(os.environ["CEE_DATABASE_URL"])
repository = PipelineJobRepository(build_session_factory(engine))
claimed = repository.claim_next(worker_id="worker-process-that-exits", lease_seconds=1)
if claimed is None:
    os._exit(92)
print(claimed.job_id, flush=True)
os._exit(17)
"""
        child = subprocess.run(
            [sys.executable, "-c", child_script],
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(child.returncode, 17, child.stderr)
        self.assertEqual(child.stdout.strip(), job.job_id)

        # The child exited without releasing its DB lease. A fresh repository
        # instance must reclaim the expired persisted lease after restart.
        time.sleep(1.2)
        restarted_repository = PipelineJobRepository(self.session_factory)
        recovered = restarted_repository.claim_next(
            worker_id="worker-after-restart", lease_seconds=60
        )
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.job_id, job.job_id)
        self.assertNotEqual(recovered.lease_token, None)

        completed = restarted_repository.finish_success(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
            worker_id="worker-after-restart",
            lease_token=recovered.lease_token,
        )
        self.assertEqual(completed.state, "succeeded")

    def test_worker_executes_registered_handler_and_checkpoint(self):
        job = self.create_job(payload={"document_name": "contract.pdf"})
        registry = JobHandlerRegistry()
        seen_idempotency_keys = []

        def handler(context, payload):
            output = context.run_checkpoint(
                "read-document",
                payload,
                lambda value, key: (
                    seen_idempotency_keys.append(key)
                    or {"document_name": value["document_name"], "pages": 3}
                ),
            )
            self.assertEqual(output["pages"], 3)
            context.update_progress(900)

        registry.register(JobStage.EXTRACTION, handler)
        worker = JobWorker(
            self.repository, registry, worker_id="worker-test", lease_seconds=60
        )
        self.assertTrue(worker.run_once())
        completed = self.repository.get_job(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
        )
        self.assertEqual(completed.state, "succeeded")
        self.assertEqual(completed.progress_permille, 1000)
        self.assertEqual(len(seen_idempotency_keys), 1)
        self.assertIn("read-document", completed.checkpoint_json)

    def test_long_handler_renews_lease_automatically_after_threshold(self):
        job = self.create_job()
        registry = JobHandlerRegistry()
        observations = {}

        def handler(context, payload):
            initial_expiry = context.job.lease_expires_at
            time.sleep(0.12)
            current = self.repository.get_job(
                tenant_id=self.tenant_id,
                case_id=self.case_id,
                job_id=job.job_id,
            )
            observations["renewed_expiry"] = current.lease_expires_at
            observations["initial_expiry"] = initial_expiry

        registry.register(JobStage.EXTRACTION, handler)
        worker = JobWorker(
            self.repository,
            registry,
            worker_id="worker-auto-heartbeat",
            lease_seconds=1,
            heartbeat_interval_seconds=0.03,
        )
        self.assertTrue(worker.run_once())
        self.assertGreater(observations["renewed_expiry"], observations["initial_expiry"])
        completed = self.repository.get_job(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
        )
        self.assertEqual(completed.state, "succeeded")

    def test_short_handler_finishes_before_automatic_heartbeat_threshold(self):
        self.create_job()
        registry = JobHandlerRegistry()

        class CountingRepository:
            def __init__(self, inner):
                self.inner = inner
                self.heartbeat_calls = 0

            def __getattr__(self, name):
                return getattr(self.inner, name)

            def heartbeat(self, **kwargs):
                self.heartbeat_calls += 1
                return self.inner.heartbeat(**kwargs)

        def handler(context, payload):
            time.sleep(0.02)

        registry.register(JobStage.EXTRACTION, handler)
        repository = CountingRepository(self.repository)
        worker = JobWorker(
            repository,
            registry,
            worker_id="worker-short-handler",
            lease_seconds=10,
            heartbeat_interval_seconds=4.9,
        )
        self.assertTrue(worker.run_once())
        self.assertEqual(repository.heartbeat_calls, 0)

    def test_automatic_heartbeat_observes_running_job_cancellation(self):
        job = self.create_job()
        registry = JobHandlerRegistry()
        handler_started = Event()
        release_handler = Event()

        def handler(context, payload):
            handler_started.set()
            release_handler.wait(timeout=2)

        registry.register(JobStage.EXTRACTION, handler)
        worker = JobWorker(
            self.repository,
            registry,
            worker_id="worker-auto-cancel",
            lease_seconds=1,
            heartbeat_interval_seconds=0.03,
        )
        worker_thread = Thread(target=worker.run_once)
        worker_thread.start()
        self.assertTrue(handler_started.wait(timeout=2))
        self.repository.request_cancel(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
        )
        time.sleep(0.10)
        release_handler.set()
        worker_thread.join(timeout=3)
        self.assertFalse(worker_thread.is_alive(), "worker thread did not finish")
        cancelled = self.repository.get_job(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
        )
        self.assertEqual(cancelled.state, "cancelled")

    def test_unregistered_stage_handler_fails_without_retry(self):
        job = self.create_job()
        worker = JobWorker(
            self.repository,
            JobHandlerRegistry(),
            worker_id="worker-no-handler",
        )
        self.assertTrue(worker.run_once())
        failed = self.repository.get_job(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
        )
        self.assertEqual(failed.state, "failed")
        self.assertEqual(failed.failure_code, "HANDLER_NOT_REGISTERED")

    def test_job_api_is_tenant_scoped_and_supports_cancel(self):
        with tempfile.TemporaryDirectory(prefix="cee-worker-api-") as root:
            app = create_app(
                session_factory=self.session_factory,
                storage=LocalFilesystemArtifactStorage(root),
                context_provider=lambda: RequestContext(
                    tenant_id=self.tenant_id,
                    actor_id="worker-api-test",
                ),
            )
            with TestClient(app) as client:
                created = client.post(
                    f"/cases/{self.case_id}/jobs",
                    json={
                        "stage": "extraction",
                        "payload": {"artifact_id": "artifact-test"},
                        "max_attempts": 2,
                    },
                )
                self.assertEqual(created.status_code, 202, created.text)
                job_id = created.json()["job_id"]
                self.assertNotIn("lease_token", created.json())

                listed = client.get(f"/cases/{self.case_id}/jobs")
                self.assertEqual(listed.status_code, 200)
                self.assertEqual([item["job_id"] for item in listed.json()], [job_id])

                cancelled = client.post(
                    f"/cases/{self.case_id}/jobs/{job_id}/cancel"
                )
                self.assertEqual(cancelled.status_code, 200)
                self.assertEqual(cancelled.json()["state"], "cancelled")

            other_tenant_id = f"foreign-worker-tenant-{uuid4().hex}"
            self.artifact_repository.ensure_tenant(other_tenant_id, "Foreign worker tenant")
            foreign_app = create_app(
                session_factory=self.session_factory,
                storage=LocalFilesystemArtifactStorage(root),
                context_provider=lambda: RequestContext(
                    tenant_id=other_tenant_id,
                    actor_id="foreign-worker-api-test",
                ),
            )
            with TestClient(foreign_app) as foreign_client:
                foreign = foreign_client.get(
                    f"/cases/{self.case_id}/jobs/{job_id}"
                )
                self.assertEqual(foreign.status_code, 404)


if __name__ == "__main__":
    unittest.main()
        job = self.create_job(max_attempts=2)
        now = datetime.now(UTC)
        first = self.repository.claim_next(
            worker_id="worker-a", lease_seconds=60, now=now
        )
        retry = self.repository.fail_attempt(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
            worker_id="worker-a",
            lease_token=first.lease_token,
            failure_code="SOURCE_TIMEOUT",
            failure_detail="first timeout",
            retry_delay_seconds=0,
            now=now + timedelta(seconds=1),
        )
        self.assertEqual(retry.state, "queued")
        self.assertEqual(retry.last_error_code, "SOURCE_TIMEOUT")

        second = self.repository.claim_next(
            worker_id="worker-b",
            lease_seconds=60,
            now=now + timedelta(seconds=1),
        )
        self.assertEqual(second.attempt, 2)
        failed = self.repository.fail_attempt(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
            worker_id="worker-b",
            lease_token=second.lease_token,
            failure_code="SOURCE_TIMEOUT",
            failure_detail="second timeout",
            retry_delay_seconds=0,
            now=now + timedelta(seconds=2),
        )
        self.assertEqual(failed.state, "failed")
        self.assertEqual(failed.failure_code, "SOURCE_TIMEOUT")
        self.assertEqual(failed.failure_detail, "second timeout")

    def test_checkpoint_replay_is_idempotent_and_rejects_changed_input(self):
        job = self.create_job()
        claimed = self.repository.claim_next(worker_id="worker-a", lease_seconds=60)
        value = {"source": "same-input"}
        digest = hashlib.sha256(canonical_bytes(value)).hexdigest()

        first, created = self.repository.save_checkpoint(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
            worker_id="worker-a",
            lease_token=claimed.lease_token,
            checkpoint_key="extract-text",
            input_sha256=digest,
            idempotency_key=f"cee-job:{job.job_id}:extract-text",
            output_json={"text": "extracted"},
        )
        replay, replay_created = self.repository.save_checkpoint(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
            worker_id="worker-a",
            lease_token=claimed.lease_token,
            checkpoint_key="extract-text",
            input_sha256=digest,
            idempotency_key=f"cee-job:{job.job_id}:extract-text",
            output_json={"text": "replay output must be ignored"},
        )
        self.assertTrue(created)
        self.assertFalse(replay_created)
        self.assertEqual(first, replay)
        self.assertEqual(replay, {"text": "extracted"})

        changed = hashlib.sha256(canonical_bytes({"source": "changed"})).hexdigest()
        with self.assertRaises(JobCheckpointConflictError):
            self.repository.save_checkpoint(
                tenant_id=self.tenant_id,
                case_id=self.case_id,
                job_id=job.job_id,
                worker_id="worker-a",
                lease_token=claimed.lease_token,
                checkpoint_key="extract-text",
                input_sha256=changed,
                idempotency_key=f"cee-job:{job.job_id}:extract-text",
                output_json={"text": "must not replace checkpoint"},
            )

    def test_cancellation_is_immediate_for_queued_and_cooperative_for_running(self):
        queued = self.create_job()
        cancelled = self.repository.request_cancel(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=queued.job_id,
        )
        self.assertEqual(cancelled.state, "cancelled")

        running_job = self.create_job()
        claimed = self.repository.claim_next(worker_id="worker-a", lease_seconds=60)
        self.assertEqual(claimed.job_id, running_job.job_id)
        self.repository.request_cancel(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=running_job.job_id,
        )
        with self.assertRaises(JobCancellationRequested):
            self.repository.check_worker_state(
                tenant_id=self.tenant_id,
                case_id=self.case_id,
                job_id=running_job.job_id,
                worker_id="worker-a",
                lease_token=claimed.lease_token,
            )
        finished = self.repository.finish_cancelled(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=running_job.job_id,
            worker_id="worker-a",
            lease_token=claimed.lease_token,
        )
        self.assertEqual(finished.state, "cancelled")

    def test_hard_process_exit_after_claim_is_recovered_by_new_worker(self):
        job = self.create_job()
        child_script = """
import os
from cee.jobs.repository import PipelineJobRepository
from cee.persistence.database import build_engine, build_session_factory

engine = build_engine(os.environ["CEE_DATABASE_URL"])
repository = PipelineJobRepository(build_session_factory(engine))
claimed = repository.claim_next(worker_id="worker-process-that-exits", lease_seconds=1)
if claimed is None:
    os._exit(92)
print(claimed.job_id, flush=True)
os._exit(17)
"""
        child = subprocess.run(
            [sys.executable, "-c", child_script],
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(child.returncode, 17, child.stderr)
        self.assertEqual(child.stdout.strip(), job.job_id)

        # The child exited without releasing its DB lease. A fresh repository
        # instance must reclaim the expired persisted lease after restart.
        time.sleep(1.2)
        restarted_repository = PipelineJobRepository(self.session_factory)
        recovered = restarted_repository.claim_next(
            worker_id="worker-after-restart", lease_seconds=60
        )
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.job_id, job.job_id)
        self.assertNotEqual(recovered.lease_token, None)

        completed = restarted_repository.finish_success(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
            worker_id="worker-after-restart",
            lease_token=recovered.lease_token,
        )
        self.assertEqual(completed.state, "succeeded")

    def test_worker_executes_registered_handler_and_checkpoint(self):
        job = self.create_job(payload={"document_name": "contract.pdf"})
        registry = JobHandlerRegistry()
        seen_idempotency_keys = []

        def handler(context, payload):
            output = context.run_checkpoint(
                "read-document",
                payload,
                lambda value, key: (
                    seen_idempotency_keys.append(key)
                    or {"document_name": value["document_name"], "pages": 3}
                ),
            )
            self.assertEqual(output["pages"], 3)
            context.update_progress(900)

        registry.register(JobStage.EXTRACTION, handler)
        worker = JobWorker(
            self.repository, registry, worker_id="worker-test", lease_seconds=60
        )
        self.assertTrue(worker.run_once())
        completed = self.repository.get_job(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
        )
        self.assertEqual(completed.state, "succeeded")
        self.assertEqual(completed.progress_permille, 1000)
        self.assertEqual(len(seen_idempotency_keys), 1)
        self.assertIn("read-document", completed.checkpoint_json)

    def test_long_handler_renews_lease_automatically_after_threshold(self):
        job = self.create_job()
        registry = JobHandlerRegistry()
        observations = {}

        def handler(context, payload):
            initial_expiry = context.job.lease_expires_at
            time.sleep(0.12)
            current = self.repository.get_job(
                tenant_id=self.tenant_id,
                case_id=self.case_id,
                job_id=job.job_id,
            )
            observations["renewed_expiry"] = current.lease_expires_at
            observations["initial_expiry"] = initial_expiry

        registry.register(JobStage.EXTRACTION, handler)
        worker = JobWorker(
            self.repository,
            registry,
            worker_id="worker-auto-heartbeat",
            lease_seconds=1,
            heartbeat_interval_seconds=0.03,
        )
        self.assertTrue(worker.run_once())
        self.assertGreater(observations["renewed_expiry"], observations["initial_expiry"])
        completed = self.repository.get_job(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
        )
        self.assertEqual(completed.state, "succeeded")

    def test_short_handler_finishes_before_automatic_heartbeat_threshold(self):
        self.create_job()
        registry = JobHandlerRegistry()

        class CountingRepository:
            def __init__(self, inner):
                self.inner = inner
                self.heartbeat_calls = 0

            def __getattr__(self, name):
                return getattr(self.inner, name)

            def heartbeat(self, **kwargs):
                self.heartbeat_calls += 1
                return self.inner.heartbeat(**kwargs)

        def handler(context, payload):
            time.sleep(0.02)

        registry.register(JobStage.EXTRACTION, handler)
        repository = CountingRepository(self.repository)
        worker = JobWorker(
            repository,
            registry,
            worker_id="worker-short-handler",
            lease_seconds=10,
            heartbeat_interval_seconds=4.9,
        )
        self.assertTrue(worker.run_once())
        self.assertEqual(repository.heartbeat_calls, 0)

    def test_automatic_heartbeat_observes_running_job_cancellation(self):
        job = self.create_job()
        registry = JobHandlerRegistry()
        handler_started = Event()
        release_handler = Event()

        def handler(context, payload):
            handler_started.set()
            release_handler.wait(timeout=2)

        registry.register(JobStage.EXTRACTION, handler)
        worker = JobWorker(
            self.repository,
            registry,
            worker_id="worker-auto-cancel",
            lease_seconds=1,
            heartbeat_interval_seconds=0.03,
        )
        worker_thread = Thread(target=worker.run_once)
        worker_thread.start()
        self.assertTrue(handler_started.wait(timeout=2))
        self.repository.request_cancel(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
        )
        time.sleep(0.10)
        release_handler.set()
        worker_thread.join(timeout=3)
        self.assertFalse(worker_thread.is_alive(), "worker thread did not finish")
        cancelled = self.repository.get_job(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
        )
        self.assertEqual(cancelled.state, "cancelled")

    def test_unregistered_stage_handler_fails_without_retry(self):
        job = self.create_job()
        worker = JobWorker(
            self.repository,
            JobHandlerRegistry(),
            worker_id="worker-no-handler",
        )
        self.assertTrue(worker.run_once())
        failed = self.repository.get_job(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            job_id=job.job_id,
        )
        self.assertEqual(failed.state, "failed")
        self.assertEqual(failed.failure_code, "HANDLER_NOT_REGISTERED")

    def test_job_api_is_tenant_scoped_and_supports_cancel(self):
        with tempfile.TemporaryDirectory(prefix="cee-worker-api-") as root:
            app = create_app(
                session_factory=self.session_factory,
                storage=LocalFilesystemArtifactStorage(root),
                context_provider=lambda: RequestContext(
                    tenant_id=self.tenant_id,
                    actor_id="worker-api-test",
                ),
            )
            with TestClient(app) as client:
                created = client.post(
                    f"/cases/{self.case_id}/jobs",
                    json={
                        "stage": "extraction",
                        "payload": {"artifact_id": "artifact-test"},
                        "max_attempts": 2,
                    },
                )
                self.assertEqual(created.status_code, 202, created.text)
                job_id = created.json()["job_id"]
                self.assertNotIn("lease_token", created.json())

                listed = client.get(f"/cases/{self.case_id}/jobs")
                self.assertEqual(listed.status_code, 200)
                self.assertEqual([item["job_id"] for item in listed.json()], [job_id])

                cancelled = client.post(
                    f"/cases/{self.case_id}/jobs/{job_id}/cancel"
                )
                self.assertEqual(cancelled.status_code, 200)
                self.assertEqual(cancelled.json()["state"], "cancelled")

            other_tenant_id = f"foreign-worker-tenant-{uuid4().hex}"
            self.artifact_repository.ensure_tenant(other_tenant_id, "Foreign worker tenant")
            foreign_app = create_app(
                session_factory=self.session_factory,
                storage=LocalFilesystemArtifactStorage(root),
                context_provider=lambda: RequestContext(
                    tenant_id=other_tenant_id,
                    actor_id="foreign-worker-api-test",
                ),
            )
            with TestClient(foreign_app) as foreign_client:
                foreign = foreign_client.get(
                    f"/cases/{self.case_id}/jobs/{job_id}"
                )
                self.assertEqual(foreign.status_code, 404)


if __name__ == "__main__":
    unittest.main()
