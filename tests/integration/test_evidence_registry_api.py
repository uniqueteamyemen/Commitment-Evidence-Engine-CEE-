from __future__ import annotations

import io
import os
import tempfile
import unittest
from datetime import datetime, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from cee.api import RequestContext, create_app
from cee.jobs.worker import JobHandlerRegistry, JobWorker
from cee.runtime.contracts import JobStage
from cee.persistence.database import build_engine, build_session_factory
from cee.persistence.models import ArtifactRow, EvidenceRecordRow, ReviewEventRow, SourceObservationRow, TenantRow
from cee.storage import LocalFilesystemArtifactStorage


DATABASE_URL = os.environ.get("CEE_DATABASE_URL")
NOW = datetime(2026, 12, 13, 0, 0, tzinfo=timezone.utc)


class ScopedJobRepository:
    def __init__(self, repository, tenant_id, case_id):
        self.repository, self.tenant_id, self.case_id = repository, tenant_id, case_id

    def claim_next(self, *, worker_id, lease_seconds=60):
        return self.repository.claim_next(
            worker_id=worker_id, lease_seconds=lease_seconds,
            tenant_id=self.tenant_id, case_id=self.case_id,
        )

    def __getattr__(self, name):
        return getattr(self.repository, name)


@unittest.skipUnless(DATABASE_URL, "CEE_DATABASE_URL is required for evidence integration tests")
class EvidenceRegistryIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = build_engine(DATABASE_URL)
        cls.session_factory = build_session_factory(cls.engine)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.tenant_id = f"tenant-{uuid4().hex}"
        self.actor_id = f"evidence-test-{uuid4().hex}"
        with self.session_factory() as session, session.begin():
            session.add(TenantRow(
                tenant_id=self.tenant_id, name="CEE evidence integration tenant",
                created_at=NOW,
            ))
        self.temp_root = tempfile.TemporaryDirectory(prefix="cee-evidence-storage-")
        self.storage = LocalFilesystemArtifactStorage(self.temp_root.name)
        self.app = create_app(
            session_factory=self.session_factory, storage=self.storage,
            context_provider=lambda: RequestContext(
                tenant_id=self.tenant_id, actor_id=self.actor_id,
            ),
        )
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.temp_root.cleanup()

    def create_case(self):
        response = self.client.post("/cases", json={
            "title": "Evidence registry integration",
            "profile_id": "research.claim_source_review", "profile_version": "0.1",
        })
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
        handlers.register(JobStage.EXTRACTION, self.app.state.extraction_service.handle_job)
        worker = JobWorker(
            ScopedJobRepository(self.app.state.job_repository, self.tenant_id, case_id),
            handlers, worker_id=f"evidence-worker-{uuid4().hex[:8]}",
            lease_seconds=30, retry_delay_seconds=0, heartbeat_interval_seconds=5,
        )
        self.assertTrue(worker.run_once())

    def create_extractions(self, case_id, input_id):
        queued = self.client.post(
            f"/cases/{case_id}/inputs/{input_id}/extractions", json={},
        )
        self.assertEqual(queued.status_code, 202, queued.text)
        for _ in range(queued.json()["job_count"]):
            self.run_extraction_worker(case_id)
        results = self.client.get(
            f"/cases/{case_id}/inputs/{input_id}/extractions",
        )
        self.assertEqual(results.status_code, 200, results.text)
        return results.json()["results"]

    def segments(self, case_id, input_id, extraction_id):
        response = self.client.get(
            f"/cases/{case_id}/inputs/{input_id}/extractions/{extraction_id}/segments",
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def register(self, case_id, input_id, extraction, segment):
        return self.client.post(f"/cases/{case_id}/evidence", json={
            "input_id": input_id,
            "extraction_id": extraction["extraction_id"],
            "segment_id": segment["segment_id"],
        })

    def test_registers_exact_segment_and_idempotent_replay_preserves_pending_state(self):
        case_id = self.create_case()
        uploaded, original_bytes = self.upload_text(case_id)
        input_id, source_artifact_id = uploaded["input_id"], uploaded["artifact_id"]
        source_rows = self.client.get(
            f"/cases/{case_id}/inputs/{input_id}/observations",
        ).json()
        source = next(item for item in source_rows if item["source_kind"] == "file_upload")
        source_id = source["source_id"]

        extraction = self.create_extractions(case_id, input_id)[0]
        package = self.segments(case_id, input_id, extraction["extraction_id"])
        segment = package["segments"][0]
        created = self.register(case_id, input_id, extraction, segment)
        self.assertEqual(created.status_code, 201, created.text)
        record = created.json()
        self.assertFalse(record["idempotent_replay"])
        self.assertEqual(record["review_state"], "pending")
        self.assertEqual(record["artifact_id"], extraction["extraction_artifact_id"])
        self.assertEqual(record["source_id"], source_id)
        self.assertEqual(record["locator"], {
            "segment_id": segment["segment_id"],
            "locator_type": segment["locator_type"],
            "locator": segment["locator"],
        })
        provenance = record["provenance"]
        self.assertEqual(provenance["source"]["source_id"], source_id)
        self.assertEqual(provenance["source"]["artifact_id"], source_artifact_id)
        self.assertEqual(provenance["source"]["artifact_sha256"], uploaded["sha256"])
        self.assertEqual(provenance["extraction"]["extraction_id"], extraction["extraction_id"])
        self.assertEqual(provenance["extraction"]["artifact_id"], extraction["extraction_artifact_id"])
        self.assertEqual(provenance["extraction"]["extractor_version"], extraction["extractor_version"])

        replay = self.register(case_id, input_id, extraction, segment)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertTrue(replay.json()["idempotent_replay"])
        self.assertEqual(replay.json()["evidence_id"], record["evidence_id"])
        listing = self.client.get(f"/cases/{case_id}/evidence").json()
        self.assertEqual((listing["total"], listing["returned"]), (1, 1))
        with self.session_factory() as session:
            count = session.execute(
                select(func.count()).select_from(EvidenceRecordRow).where(
                    EvidenceRecordRow.tenant_id == self.tenant_id,
                    EvidenceRecordRow.case_id == case_id,
                )
            ).scalar_one()
            reviews = session.execute(
                select(func.count()).select_from(ReviewEventRow).where(
                    ReviewEventRow.tenant_id == self.tenant_id,
                    ReviewEventRow.case_id == case_id,
                )
            ).scalar_one()
        self.assertEqual((count, reviews), (1, 0))
        self.assertEqual(
            self.client.get(f"/cases/{case_id}/artifacts/{source_artifact_id}/content").content,
            original_bytes,
        )

    def test_same_artifact_with_distinct_source_observations_keeps_distinct_evidence(self):
        case_id = self.create_case()
        uploaded, content = self.upload_text(case_id)
        input_id = uploaded["input_id"]
        second_source_id = f"source-{uuid4().hex}"
        with self.session_factory() as session, session.begin():
            session.add(SourceObservationRow(
                source_id=second_source_id, tenant_id=self.tenant_id, case_id=case_id,
                input_id=input_id, source_kind="direct_url",
                requested_uri="https://example.test/same-bytes",
                final_uri="https://example.test/same-bytes", outcome="acquired",
                checked_at=NOW, http_status=200, record_count=None,
                byte_count=len(content), extracted_char_count=None, failure_code=None,
                observation_json={"artifact_id": uploaded["artifact_id"], "sha256": uploaded["sha256"]},
                created_at=NOW,
            ))
        extractions = self.create_extractions(case_id, input_id)
        self.assertEqual(len(extractions), 2)
        evidence = []
        for extraction in extractions:
            segment = self.segments(case_id, input_id, extraction["extraction_id"])["segments"][0]
            response = self.register(case_id, input_id, extraction, segment)
            self.assertEqual(response.status_code, 201, response.text)
            evidence.append(response.json())
        self.assertEqual(len({item["evidence_id"] for item in evidence}), 2)
        self.assertEqual(
            {item["source_id"] for item in evidence},
            {item["source_observation_id"] for item in extractions},
        )

    def test_missing_segment_and_cross_tenant_access_are_rejected(self):
        case_id = self.create_case()
        uploaded, _ = self.upload_text(case_id)
        extraction = self.create_extractions(case_id, uploaded["input_id"])[0]
        missing = self.client.post(f"/cases/{case_id}/evidence", json={
            "input_id": uploaded["input_id"],
            "extraction_id": extraction["extraction_id"],
            "segment_id": "not-a-real-segment",
        })
        self.assertEqual(missing.status_code, 404, missing.text)

        other_root = tempfile.TemporaryDirectory(prefix="cee-other-evidence-")
        other = TestClient(create_app(
            session_factory=self.session_factory,
            storage=LocalFilesystemArtifactStorage(other_root.name),
            context_provider=lambda: RequestContext(
                tenant_id=f"tenant-{uuid4().hex}", actor_id="other-actor",
            ),
        ))
        try:
            self.assertEqual(other.get(f"/cases/{case_id}/evidence").status_code, 404)
            denied = other.post(f"/cases/{case_id}/evidence", json={
                "input_id": uploaded["input_id"],
                "extraction_id": extraction["extraction_id"],
                "segment_id": "some-segment",
            })
            self.assertEqual(denied.status_code, 404)
        finally:
            other.close()
            other_root.cleanup()

    def test_corrupted_extraction_package_is_not_registered(self):
        case_id = self.create_case()
        uploaded, _ = self.upload_text(case_id)
        extraction = self.create_extractions(case_id, uploaded["input_id"])[0]
        segment = self.segments(case_id, uploaded["input_id"], extraction["extraction_id"])["segments"][0]
        with self.session_factory() as session:
            artifact = session.execute(select(ArtifactRow).where(
                ArtifactRow.tenant_id == self.tenant_id,
                ArtifactRow.case_id == case_id,
                ArtifactRow.artifact_id == extraction["extraction_artifact_id"],
            )).scalar_one()
            storage_key = artifact.storage_key
        self.storage.put(storage_key, io.BytesIO(b"tampered extraction package"))
        rejected = self.register(case_id, uploaded["input_id"], extraction, segment)
        self.assertEqual(rejected.status_code, 500, rejected.text)
        with self.session_factory() as session:
            count = session.execute(
                select(func.count()).select_from(EvidenceRecordRow).where(
                    EvidenceRecordRow.tenant_id == self.tenant_id,
                    EvidenceRecordRow.case_id == case_id,
                )
            ).scalar_one()
        self.assertEqual(count, 0)


if __name__ == "__main__":
    unittest.main()
