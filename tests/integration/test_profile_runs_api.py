from __future__ import annotations

import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient

from cee.api import RequestContext, create_app
from cee.jobs.worker import JobHandlerRegistry, JobWorker
from cee.runtime.contracts import JobStage
from cee.persistence.database import build_engine, build_session_factory
from cee.persistence.models import RunManifestRow, AssessmentResultRow, TenantRow
from cee.schema import (
    CommitmentAuthenticity,
    FrozenCommitment,
    QuantityThreshold,
    canonical_bytes,
    seal_commitment,
)
from cee.storage import LocalFilesystemArtifactStorage
from sqlalchemy import select


DATABASE_URL = os.environ.get("CEE_DATABASE_URL")
UTC = timezone.utc


class ScopedJobRepository:
    def __init__(self, repository, tenant_id, case_id):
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


@unittest.skipUnless(DATABASE_URL, "CEE_DATABASE_URL is required for profile-run integration tests")
class CommitmentProfileRunIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = build_engine(DATABASE_URL)
        cls.session_factory = build_session_factory(cls.engine)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.tenant_id = f"tenant-{uuid4().hex}"
        self.actor_id = f"profile-run-test-{uuid4().hex}"
        with self.session_factory() as session, session.begin():
            session.add(TenantRow(
                tenant_id=self.tenant_id,
                name="CEE profile run integration tenant",
                created_at=datetime.now(UTC),
            ))
        self.temp_root = tempfile.TemporaryDirectory(prefix="cee-profile-run-")
        self.storage = LocalFilesystemArtifactStorage(self.temp_root.name)
        self.app = create_app(
            session_factory=self.session_factory,
            storage=self.storage,
            context_provider=lambda: RequestContext(
                tenant_id=self.tenant_id,
                actor_id=self.actor_id,
            ),
            software_commit_sha="0123456789abcdef0123456789abcdef01234567",
        )
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.temp_root.cleanup()

    def create_case(self):
        response = self.client.post("/cases", json={
            "title": "Commitment profile execution",
            "profile_id": "commitment.quantity_threshold",
            "profile_version": "0.1",
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["case_id"]

    def upload_json(self, case_id, filename, value):
        import json
        data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        response = self.client.post(
            f"/cases/{case_id}/inputs",
            files={"file": (filename, data, "application/json")},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def run_extraction_worker(self, case_id):
        handlers = JobHandlerRegistry()
        handlers.register(JobStage.EXTRACTION, self.app.state.extraction_service.handle_job)
        worker = JobWorker(
            ScopedJobRepository(self.app.state.job_repository, self.tenant_id, case_id),
            handlers,
            worker_id=f"profile-worker-{uuid4().hex[:8]}",
            lease_seconds=30,
            retry_delay_seconds=0,
            heartbeat_interval_seconds=5,
        )
        self.assertTrue(worker.run_once())

    def extract(self, case_id, input_id):
        queued = self.client.post(
            f"/cases/{case_id}/inputs/{input_id}/extractions",
            json={},
        )
        self.assertEqual(queued.status_code, 202, queued.text)
        for _ in range(queued.json()["job_count"]):
            self.run_extraction_worker(case_id)
        response = self.client.get(
            f"/cases/{case_id}/inputs/{input_id}/extractions"
        )
        self.assertEqual(response.status_code, 200, response.text)
        extraction = response.json()["results"][0]
        segments = self.client.get(
            f"/cases/{case_id}/inputs/{input_id}/extractions/"
            f"{extraction['extraction_id']}/segments"
        )
        self.assertEqual(segments.status_code, 200, segments.text)
        return extraction, segments.json()["segments"]

    def register_and_accept(self, case_id, input_id, extraction, segment, reason):
        registered = self.client.post(f"/cases/{case_id}/evidence", json={
            "input_id": input_id,
            "extraction_id": extraction["extraction_id"],
            "segment_id": segment["segment_id"],
        })
        self.assertEqual(registered.status_code, 201, registered.text)
        evidence_id = registered.json()["evidence_id"]
        reviewed = self.client.post(
            f"/cases/{case_id}/evidence/{evidence_id}/review",
            json={"action": "accept", "reason": reason},
        )
        self.assertEqual(reviewed.status_code, 201, reviewed.text)
        current = self.client.get(f"/cases/{case_id}/evidence/{evidence_id}")
        self.assertEqual(current.status_code, 200, current.text)
        self.assertEqual(current.json()["review_state"], "accepted")
        return current.json()

    def test_verified_event_normalization_runs_commitment_profile_and_persists_result(self):
        case_id = self.create_case()

        c0_input = self.upload_json(case_id, "commitment.json", {
            "statement": "Deliver 500 boxes to the Aden site during December 2026.",
            "source_reference": "contract-page-1",
        })
        c0_extraction, c0_segments = self.extract(case_id, c0_input["input_id"])
        c0_statement = "Deliver 500 boxes to the Aden site during December 2026."
        c0_segment = next(
            item for item in c0_segments
            if item["kind"] == "json_value"
            and item["locator"]["json_path"] == '$["statement"]'
            and item["value"] == c0_statement
        )
        c0_evidence = self.register_and_accept(
            case_id,
            c0_input["input_id"],
            c0_extraction,
            c0_segment,
            "The captured source contains the stated quantity, unit, and delivery scope.",
        )

        event_time = datetime.now(UTC) - timedelta(hours=1)
        event_input = self.upload_json(case_id, "delivery-event.json", {
            "event_type": "execution_progressed",
            "occurred_at": event_time.isoformat(),
            "attributes": {
                "execution_event_key": "shipment-aden-001",
                "quantity": 420,
                "unit_code": "boxes",
                "scope_id": "site-aden",
            },
        })
        event_extraction, event_segments = self.extract(case_id, event_input["input_id"])
        event_segment = next(
            item for item in event_segments
            if item["kind"] == "json_object" and item["locator"]["json_path"] == "$"
        )
        event_evidence = self.register_and_accept(
            case_id,
            event_input["input_id"],
            event_extraction,
            event_segment,
            "The extracted record states that 420 boxes were delivered to the Aden site.",
        )

        normalized = self.client.post(
            f"/cases/{case_id}/evidence/{event_evidence['evidence_id']}/normalizations",
            json={"value_path": "delivery.event", "value_type": "event"},
        )
        self.assertEqual(normalized.status_code, 201, normalized.text)
        normalization = normalized.json()["normalization"]
        self.assertEqual(normalization["normalizer_id"], "cee.event")
        self.assertEqual(
            normalization["normalized_value"]["attributes"]["quantity"],
            420,
        )

        c0_reviewed_at = datetime.fromisoformat(
            c0_evidence["reviewed_at"].replace("Z", "+00:00")
        )
        c0 = FrozenCommitment(
            commitment_id=f"commitment-{uuid4().hex}",
            version_id=f"commitment-version-{uuid4().hex}",
            speaker_id="authorized-speaker",
            obligor_id="delivery-operator",
            statement_text=c0_statement,
            source_evidence_id=c0_evidence["evidence_id"],
            source_artifact_sha256=c0_evidence["provenance"]["source"]["artifact_sha256"],
            source_locator=c0_evidence["locator"],
            criterion=QuantityThreshold(
                target_quantity=500,
                unit_code="boxes",
                scope_id="site-aden",
                interval_start=datetime(2026, 12, 1, tzinfo=UTC),
                interval_end=datetime(2027, 1, 1, tzinfo=UTC),
            ),
            due_at=datetime.now(UTC) - timedelta(minutes=1),
            reviewer_id="external-reviewer-17",
            approval_id="external-approval-2026-12",
            approved_at=c0_reviewed_at + timedelta(seconds=1),
            recorded_at=c0_reviewed_at + timedelta(seconds=1),
            approved=True,
            authenticity=CommitmentAuthenticity.VERIFIED,
        )
        c0 = seal_commitment(c0)

        run_as_of = datetime.now(UTC) + timedelta(seconds=5)
        response = self.client.post(
            f"/cases/{case_id}/runs",
            json={
                "as_of": run_as_of.isoformat(),
                "commitment": json.loads(canonical_bytes(c0.to_dict()).decode("utf-8")),
                "normalization_ids": [normalization["normalization_id"]],
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        created = response.json()
        self.assertEqual(created["manifest"]["profile_id"], "commitment.quantity_threshold")
        self.assertEqual(created["manifest"]["profile_version"], "0.1")
        self.assertEqual(len(created["manifest"]["evidence_refs"]), 2)
        normalized_ref = next(
            item for item in created["manifest"]["evidence_refs"]
            if item["evidence_id"] == event_evidence["evidence_id"]
        )
        self.assertEqual(
            normalized_ref["normalization_ids"],
            [normalization["normalization_id"]],
        )

        result = created["result"]["result_payload"]
        self.assertEqual(result["execution_quantity"], 420)
        self.assertEqual(result["dimensions"]["execution_state"], "partial")
        self.assertEqual(result["primary_status"], "PARTIALLY_FULFILLED")
        self.assertEqual(len(result["signal_ids_used"]), 1)
        self.assertTrue(result["signal_ids_used"][0].startswith("sig-"))

        listed = self.client.get(f"/cases/{case_id}/runs")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["total"], 1)
        detail = self.client.get(
            f"/cases/{case_id}/runs/{created['run_id']}"
        )
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(
            detail.json()["manifest_sha256"],
            created["manifest"]["manifest_sha256"],
        )
        self.assertEqual(
            detail.json()["output_sha256"],
            created["result"]["output_sha256"],
        )

        with self.session_factory() as session:
            manifest_row = session.execute(
                select(RunManifestRow).where(
                    RunManifestRow.tenant_id == self.tenant_id,
                    RunManifestRow.case_id == case_id,
                    RunManifestRow.run_id == created["run_id"],
                )
            ).scalar_one()
            result_row = session.execute(
                select(AssessmentResultRow).where(
                    AssessmentResultRow.tenant_id == self.tenant_id,
                    AssessmentResultRow.case_id == case_id,
                    AssessmentResultRow.run_id == created["run_id"],
                )
            ).scalar_one()
        self.assertEqual(manifest_row.manifest_sha256, created["manifest"]["manifest_sha256"])
        self.assertEqual(result_row.output_sha256, created["result"]["output_sha256"])

    def test_profile_run_cannot_read_another_tenants_case(self):
        response = self.client.post("/cases", json={
            "title": "Private commitment profile",
            "profile_id": "commitment.quantity_threshold",
            "profile_version": "0.1",
        })
        self.assertEqual(response.status_code, 201)
        case_id = response.json()["case_id"]

        from cee.api import RequestContext
        foreign_app = create_app(
            session_factory=self.session_factory,
            storage=self.storage,
            context_provider=lambda: RequestContext(
                tenant_id=f"tenant-{uuid4().hex}",
                actor_id="foreign-runner",
            ),
            software_commit_sha="0123456789abcdef0123456789abcdef01234567",
        )
        foreign_client = TestClient(foreign_app)
        try:
            response = foreign_client.get(f"/cases/{case_id}/runs")
            self.assertEqual(response.status_code, 404)
        finally:
            foreign_client.close()


if __name__ == "__main__":
    unittest.main()
