from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from cee.api import RequestContext, create_app
from cee.jobs.worker import JobHandlerRegistry, JobWorker, PermanentJobError
from cee.jobs.repository import PipelineJobRepository
from cee.runtime.contracts import JobStage
from cee.persistence.database import build_engine, build_session_factory
from cee.persistence.models import ArtifactRow, SourceObservationRow, TenantRow
from cee.storage import LocalFilesystemArtifactStorage


DATABASE_URL = os.environ.get("CEE_DATABASE_URL")
NOW = datetime(2026, 12, 13, 0, 0, tzinfo=timezone.utc)


class ScopedJobRepository:
    def __init__(self, repository, *, tenant_id, case_id):
        self.repository = repository
        self.tenant_id = tenant_id
        self.case_id = case_id

    def claim_next(self, *, worker_id, lease_seconds=60):
        return self.repository.claim_next(
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            tenant_id=self.tenant_id,
            case_id=self.case_id,
        )

    def __getattr__(self, name):
        return getattr(self.repository, name)


class FakeContext:
    def __init__(self, job):
        self.job = job
        self.progress = 0

    def check_cancelled(self):
        return None

    def update_progress(self, value):
        self.progress = value


@unittest.skipUnless(DATABASE_URL, "CEE_DATABASE_URL is required for extraction integration tests")
class ExtractionApiIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = build_engine(DATABASE_URL)
        cls.session_factory = build_session_factory(cls.engine)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.tenant_id = f"tenant-{uuid4().hex}"
        self.actor_id = f"extract-test-{uuid4().hex}"
        with self.session_factory() as session, session.begin():
            session.add(TenantRow(
                tenant_id=self.tenant_id,
                name="CEE extraction integration tenant",
                created_at=NOW,
            ))
        self.temp_root = tempfile.TemporaryDirectory(prefix="cee-extraction-storage-")
        self.storage = LocalFilesystemArtifactStorage(self.temp_root.name)
        self.app = create_app(
            session_factory=self.session_factory,
            storage=self.storage,
            context_provider=lambda: RequestContext(
                tenant_id=self.tenant_id,
                actor_id=self.actor_id,
            ),
        )
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.temp_root.cleanup()

    def create_case(self):
        response = self.client.post(
            "/cases",
            json={
                "title": "Extraction integration",
                "profile_id": "research.claim_source_review",
                "profile_version": "0.1",
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["case_id"]

    def upload_text(self, case_id):
        content = b"First line of evidence.\nSecond line with 500 units.\n"
        response = self.client.post(
            f"/cases/{case_id}/inputs",
            files={"file": ("evidence.txt", content, "text/plain")},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json(), content

    def run_extraction_worker(self, case_id):
        handlers = JobHandlerRegistry()
        handlers.register(
            JobStage.EXTRACTION,
            self.app.state.extraction_service.handle_job,
        )
        worker = JobWorker(
            ScopedJobRepository(
                self.app.state.job_repository,
                tenant_id=self.tenant_id,
                case_id=case_id,
            ),
            handlers,
            worker_id=f"extract-worker-{uuid4().hex[:8]}",
            lease_seconds=30,
            retry_delay_seconds=0,
            heartbeat_interval_seconds=5,
        )
        self.assertTrue(worker.run_once())

    def test_extraction_runs_as_durable_job_and_persists_verified_derived_artifact(self):
        case_id = self.create_case()
        uploaded, original_bytes = self.upload_text(case_id)
        input_id = uploaded["input_id"]
        source_artifact_id = uploaded["artifact_id"]
        phase_c_observations = self.client.get(
            f"/cases/{case_id}/inputs/{input_id}/observations"
        )
        self.assertEqual(phase_c_observations.status_code, 200, phase_c_observations.text)
        upload_observation = next(
            item for item in phase_c_observations.json()
            if item["source_kind"] == "file_upload"
        )
        self.assertEqual(upload_observation["details"]["artifact_id"], source_artifact_id)
        upstream_source_id = upload_observation["source_id"]

        queued = self.client.post(
            f"/cases/{case_id}/inputs/{input_id}/extractions",
            json={"options": {}, "max_attempts": 2},
        )
        self.assertEqual(queued.status_code, 202, queued.text)
        response_data = queued.json()
        self.assertEqual(response_data["job_count"], 1)
        job_id = response_data["jobs"][0]["job_id"]
        self.assertEqual(response_data["jobs"][0]["stage"], "extraction")

        # Repeated API registration is idempotent for the same input, source,
        # extraction contract, and options.
        replay = self.client.post(
            f"/cases/{case_id}/inputs/{input_id}/extractions",
            json={"options": {}, "max_attempts": 2},
        )
        self.assertEqual(replay.status_code, 202, replay.text)
        self.assertEqual(replay.json()["jobs"][0]["job_id"], job_id)

        self.run_extraction_worker(case_id)
        job = self.app.state.job_repository.get_job(
            tenant_id=self.tenant_id,
            case_id=case_id,
            job_id=job_id,
        )
        self.assertEqual(job.state, "succeeded")

        listed = self.client.get(
            f"/cases/{case_id}/inputs/{input_id}/extractions"
        )
        self.assertEqual(listed.status_code, 200, listed.text)
        results = listed.json()["results"]
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(result["status"], "extracted")
        self.assertEqual(result["source_artifact_id"], source_artifact_id)
        self.assertEqual(result["segment_count"], 2)
        self.assertEqual(result["extraction_id"], result["extraction_observation_id"])
        self.assertEqual(result["source_observation_id"], upstream_source_id)
        self.assertEqual(result["source_id"], upstream_source_id)
        self.assertNotEqual(result["extraction_id"], upstream_source_id)
        self.assertIn("charset-normalizer/", result["extractor_version"])
        extraction_artifact_id = result["extraction_artifact_id"]

        downloaded = self.client.get(
            f"/cases/{case_id}/artifacts/{extraction_artifact_id}/content"
        )
        self.assertEqual(downloaded.status_code, 200, downloaded.text)
        document = json.loads(downloaded.content)
        self.assertEqual(document["source"]["artifact_id"], source_artifact_id)
        self.assertEqual(document["source"]["source_id"], upstream_source_id)
        self.assertEqual(document["extraction_id"], result["extraction_id"])
        self.assertEqual(document["extractor"]["version"], result["extractor_version"])
        self.assertIn(
            "charset-normalizer",
            {item["name"] for item in document["extractor"]["runtime_dependencies"]},
        )
        self.assertEqual(document["segments"][0]["metadata"]["text_provenance"], "native")
        self.assertEqual(document["segments"][0]["value"], "First line of evidence.")
        self.assertEqual(document["segments"][1]["locator"]["line"], 2)
        self.assertEqual(document["contract_version"], "1.0.0")

        with self.session_factory() as session:
            derived = session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == self.tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_id == extraction_artifact_id,
                )
            ).scalar_one()
            original = session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == self.tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_id == source_artifact_id,
                )
            ).scalar_one()
        self.assertEqual(derived.artifact_kind, "extraction_result")
        self.assertEqual(derived.parent_artifact_id, source_artifact_id)
        self.assertEqual(original.artifact_sha256, uploaded["sha256"])
        self.assertEqual(
            self.client.get(f"/cases/{case_id}/artifacts/{source_artifact_id}/content").content,
            original_bytes,
        )

        # Simulate at-least-once handler replay after the result was committed.
        context = FakeContext(job)
        replay_result = self.app.state.extraction_service.handle_job(
            context, job.payload_json
        )
        self.assertTrue(replay_result["reused_checkpoint"])
        self.assertEqual(replay_result["extraction_id"], result["extraction_id"])
        self.assertEqual(replay_result["source_id"], upstream_source_id)
        self.assertEqual(context.progress, 990)
        replay_list = self.client.get(
            f"/cases/{case_id}/inputs/{input_id}/extractions"
        ).json()["results"]
        self.assertEqual(len(replay_list), 1)

    def test_legacy_local_upload_gets_a_stable_source_observation_backfill(self):
        case_id = self.create_case()
        uploaded, _ = self.upload_text(case_id)
        input_id = uploaded["input_id"]
        artifact_id = uploaded["artifact_id"]

        # Simulate a C1 file uploaded before file_upload source observations
        # were introduced. The first extraction request materializes the
        # deterministic source identity while leaving the original artifact intact.
        with self.session_factory() as session, session.begin():
            legacy = session.execute(
                select(SourceObservationRow).where(
                    SourceObservationRow.tenant_id == self.tenant_id,
                    SourceObservationRow.case_id == case_id,
                    SourceObservationRow.input_id == input_id,
                    SourceObservationRow.source_kind == "file_upload",
                )
            ).scalar_one()
            session.delete(legacy)

        queued = self.client.post(
            f"/cases/{case_id}/inputs/{input_id}/extractions",
            json={},
        )
        self.assertEqual(queued.status_code, 202, queued.text)
        observations = self.client.get(
            f"/cases/{case_id}/inputs/{input_id}/observations"
        )
        self.assertEqual(observations.status_code, 200, observations.text)
        backfilled = next(
            item for item in observations.json()
            if item["source_kind"] == "file_upload"
        )
        self.assertEqual(backfilled["details"]["artifact_id"], artifact_id)
        self.assertTrue(backfilled["details"]["legacy_backfill"])
        self.assertEqual(
            backfilled["details"]["capture_method"],
            "legacy_upload_backfill",
        )
        # A repeated extraction enqueue must reuse the same backfilled source ID.
        replay = self.client.post(
            f"/cases/{case_id}/inputs/{input_id}/extractions",
            json={},
        )
        self.assertEqual(replay.status_code, 202, replay.text)
        self.assertEqual(
            replay.json()["jobs"][0]["job_id"],
            queued.json()["jobs"][0]["job_id"],
        )

    def test_distinct_phase_c_source_observations_are_not_collapsed_by_shared_artifact(self):
        case_id = self.create_case()
        uploaded, _ = self.upload_text(case_id)
        input_id = uploaded["input_id"]
        artifact_id = uploaded["artifact_id"]
        second_source_id = f"source-{uuid4().hex}"
        with self.session_factory() as session, session.begin():
            session.add(SourceObservationRow(
                source_id=second_source_id,
                tenant_id=self.tenant_id,
                case_id=case_id,
                input_id=input_id,
                source_kind="direct_url",
                requested_uri="https://example.test/duplicate-content",
                final_uri="https://example.test/duplicate-content",
                outcome="acquired",
                checked_at=NOW,
                http_status=200,
                record_count=None,
                byte_count=len(b"First line of evidence.\\nSecond line with 500 units.\\n"),
                extracted_char_count=None,
                failure_code=None,
                observation_json={
                    "artifact_id": artifact_id,
                    "sha256": uploaded["sha256"],
                    "capture_method": "test_duplicate_source",
                },
                created_at=NOW,
            ))

        queued = self.client.post(
            f"/cases/{case_id}/inputs/{input_id}/extractions",
            json={},
        )
        self.assertEqual(queued.status_code, 202, queued.text)
        jobs = queued.json()["jobs"]
        self.assertEqual(queued.json()["job_count"], 2)
        self.assertEqual(len({item["job_id"] for item in jobs}), 2)

        self.run_extraction_worker(case_id)
        self.run_extraction_worker(case_id)
        results = self.client.get(
            f"/cases/{case_id}/inputs/{input_id}/extractions"
        ).json()["results"]
        self.assertEqual(len(results), 2)
        self.assertEqual(
            {item["source_observation_id"] for item in results},
            {
                next(
                    item["source_id"] for item in self.client.get(
                        f"/cases/{case_id}/inputs/{input_id}/observations"
                    ).json()
                    if item["source_kind"] == "file_upload"
                ),
                second_source_id,
            },
        )
        self.assertEqual(len({item["extraction_id"] for item in results}), 2)

    def test_extraction_endpoints_are_tenant_scoped(self):
        case_id = self.create_case()
        uploaded, _ = self.upload_text(case_id)
        input_id = uploaded["input_id"]

        other_root = tempfile.TemporaryDirectory(prefix="cee-other-tenant-")
        other_storage = LocalFilesystemArtifactStorage(other_root.name)
        other_app = create_app(
            session_factory=self.session_factory,
            storage=other_storage,
            context_provider=lambda: RequestContext(
                tenant_id=f"tenant-{uuid4().hex}",
                actor_id="other-actor",
            ),
        )
        other_client = TestClient(other_app)
        try:
            denied = other_client.post(
                f"/cases/{case_id}/inputs/{input_id}/extractions",
                json={},
            )
            self.assertEqual(denied.status_code, 404)
            denied_list = other_client.get(
                f"/cases/{case_id}/inputs/{input_id}/extractions"
            )
            self.assertEqual(denied_list.status_code, 404)
        finally:
            other_client.close()
            other_root.cleanup()

    def test_options_change_creates_a_distinct_replayable_extraction_job(self):
        case_id = self.create_case()
        uploaded, _ = self.upload_text(case_id)
        input_id = uploaded["input_id"]
        default = self.client.post(
            f"/cases/{case_id}/inputs/{input_id}/extractions",
            json={"options": {}},
        )
        changed = self.client.post(
            f"/cases/{case_id}/inputs/{input_id}/extractions",
            json={"options": {"max_segments": 500}},
        )
        self.assertEqual(default.status_code, 202, default.text)
        self.assertEqual(changed.status_code, 202, changed.text)
        self.assertNotEqual(
            default.json()["jobs"][0]["job_id"],
            changed.json()["jobs"][0]["job_id"],
        )
        changed_retry_policy = self.client.post(
            f"/cases/{case_id}/inputs/{input_id}/extractions",
            json={"options": {}, "max_attempts": 4},
        )
        self.assertEqual(changed_retry_policy.status_code, 202, changed_retry_policy.text)
        self.assertNotEqual(
            default.json()["jobs"][0]["job_id"],
            changed_retry_policy.json()["jobs"][0]["job_id"],
        )

    def test_worker_rejects_a_different_parser_runtime_manifest(self):
        case_id = self.create_case()
        uploaded, _ = self.upload_text(case_id)
        queued = self.client.post(
            f"/cases/{case_id}/inputs/{uploaded['input_id']}/extractions",
            json={},
        )
        self.assertEqual(queued.status_code, 202, queued.text)
        job_id = queued.json()["jobs"][0]["job_id"]
        job = self.app.state.job_repository.get_job(
            tenant_id=self.tenant_id,
            case_id=case_id,
            job_id=job_id,
        )
        payload = dict(job.payload_json)
        payload["runtime_manifest_sha256"] = "0" * 64
        with self.assertRaises(PermanentJobError) as error:
            self.app.state.extraction_service.handle_job(FakeContext(job), payload)
        self.assertEqual(error.exception.code, "EXTRACTION_RUNTIME_MISMATCH")

    def test_worker_rejects_an_unsupported_extraction_contract_version(self):
        case_id = self.create_case()
        uploaded, _ = self.upload_text(case_id)
        queued = self.client.post(
            f"/cases/{case_id}/inputs/{uploaded['input_id']}/extractions",
            json={},
        )
        self.assertEqual(queued.status_code, 202, queued.text)
        job_id = queued.json()["jobs"][0]["job_id"]
        job = self.app.state.job_repository.get_job(
            tenant_id=self.tenant_id,
            case_id=case_id,
            job_id=job_id,
        )
        payload = dict(job.payload_json)
        payload["contract_version"] = "0.9.0"
        with self.assertRaises(PermanentJobError) as error:
            self.app.state.extraction_service.handle_job(FakeContext(job), payload)
        self.assertEqual(
            error.exception.code,
            "EXTRACTION_CONTRACT_VERSION_MISMATCH",
        )


if __name__ == "__main__":
    unittest.main()
