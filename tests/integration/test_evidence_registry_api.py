from __future__ import annotations

import io
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import datetime, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from cee.api import RequestContext, create_app
from cee.jobs.worker import JobHandlerRegistry, JobWorker
from cee.runtime.contracts import JobStage
from cee.persistence.database import build_engine, build_session_factory
from cee.persistence.models import ArtifactRow, EvidenceNormalizationRow, EvidenceRecordRow, ReviewEventRow, SourceObservationRow, TenantRow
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

    def create_pending_evidence(self, case_id):
        uploaded, _ = self.upload_text(case_id)
        extraction = self.create_extractions(case_id, uploaded["input_id"])[0]
        segment = self.segments(
            case_id, uploaded["input_id"], extraction["extraction_id"]
        )["segments"][0]
        response = self.register(case_id, uploaded["input_id"], extraction, segment)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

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


    def test_evidence_inspection_returns_verified_segment_and_lineage(self):
        case_id = self.create_case()
        evidence = self.create_pending_evidence(case_id)

        response = self.client.get(
            f"/cases/{case_id}/evidence/{evidence['evidence_id']}/inspection"
        )
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()

        self.assertEqual(result["evidence"]["evidence_id"], evidence["evidence_id"])
        self.assertEqual(result["evidence"]["review_state"], "pending")
        self.assertEqual(result["segment"]["segment_id"], evidence["locator"]["segment_id"])
        self.assertEqual(result["segment"]["value"], "First line of evidence.")
        self.assertEqual(result["segment"]["locator_type"], evidence["locator"]["locator_type"])
        self.assertEqual(result["segment"]["locator"], evidence["locator"]["locator"])
        self.assertEqual(result["source"]["source_id"], evidence["source_id"])
        self.assertEqual(result["source"]["artifact_id"], evidence["provenance"]["source"]["artifact_id"])
        self.assertEqual(result["source"]["artifact_sha256"], evidence["provenance"]["source"]["artifact_sha256"])
        self.assertEqual(result["extraction"]["extraction_id"], evidence["provenance"]["extraction"]["extraction_id"])
        self.assertEqual(result["extraction"]["artifact_id"], evidence["artifact_id"])
        self.assertEqual(result["extraction"]["artifact_sha256"], evidence["provenance"]["extraction"]["artifact_sha256"])

    def test_review_decision_updates_pending_state_and_appends_audit_event(self):
        case_id = self.create_case()
        evidence = self.create_pending_evidence(case_id)
        self.assertEqual(evidence["review_state"], "pending")

        endpoint = f"/cases/{case_id}/evidence/{evidence['evidence_id']}/review"
        decision_request = {
            "action": "accept",
            "reason": "The selected passage matches the source record.",
            "decision_payload": {
                "checks": ["source_match", "locator_confirmed"],
                "review_schema": "v1",
            },
            "actor_id": "untrusted-body-actor",
        }
        response = self.client.post(endpoint, json=decision_request)
        self.assertEqual(response.status_code, 201, response.text)
        result = response.json()
        reviewed = result["evidence"]
        event = result["review_event"]

        self.assertEqual(reviewed["review_state"], "accepted")
        self.assertEqual(reviewed["reviewer_id"], self.actor_id)
        self.assertEqual(reviewed["decision_id"], event["review_event_id"])
        self.assertIsNotNone(reviewed["reviewed_at"])
        self.assertEqual(event["target_type"], "evidence")
        self.assertEqual(event["target_id"], evidence["evidence_id"])
        self.assertEqual(event["action"], "accept")
        self.assertEqual(event["actor_id"], self.actor_id)
        self.assertEqual(
            event["reason"],
            "The selected passage matches the source record.",
        )
        self.assertEqual(event["decision"], {
            "contract": "cee-review-decision-v1",
            "previous_state": "pending",
            "resulting_state": "accepted",
            "payload": {
                "checks": ["source_match", "locator_confirmed"],
                "review_schema": "v1",
            },
        })
        self.assertIsNotNone(event["created_at"])
        self.assertFalse(result["idempotent_replay"])

        replay = self.client.post(endpoint, json=decision_request)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertTrue(replay.json()["idempotent_replay"])
        self.assertEqual(
            replay.json()["review_event"]["review_event_id"],
            event["review_event_id"],
        )

        history = self.client.get(
            f"/cases/{case_id}/evidence/{evidence['evidence_id']}/review-events"
        )
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual((history.json()["total"], history.json()["returned"]), (1, 1))
        self.assertEqual(
            history.json()["results"][0]["review_event_id"],
            event["review_event_id"],
        )

        with self.session_factory() as session:
            event_count = session.execute(
                select(func.count()).select_from(ReviewEventRow).where(
                    ReviewEventRow.tenant_id == self.tenant_id,
                    ReviewEventRow.case_id == case_id,
                    ReviewEventRow.target_id == evidence["evidence_id"],
                )
            ).scalar_one()
        self.assertEqual(event_count, 1)

    def test_partial_support_records_the_observed_gap_and_stops(self):
        case_id = self.create_case()
        evidence = self.create_pending_evidence(case_id)
        endpoint = f"/cases/{case_id}/evidence/{evidence['evidence_id']}/review"
        assessment = {
            "assessment": "insufficient",
            "required": {"value": 500, "unit": "units"},
            "supported": {"value": 420, "unit": "units"},
            "gap": {"value": 80, "unit": "units"},
        }

        recorded = self.client.post(endpoint, json={
            "action": "reject",
            "reason": "The evidence supports 420 of 500 required units; the gap is 80 units.",
            "decision_payload": assessment,
        })
        self.assertEqual(recorded.status_code, 201, recorded.text)
        result = recorded.json()
        self.assertEqual(result["evidence"]["review_state"], "rejected")
        self.assertEqual(result["review_event"]["action"], "reject")
        self.assertEqual(result["review_event"]["decision"]["payload"], assessment)
        self.assertEqual(
            result["review_event"]["decision"]["resulting_state"],
            "rejected",
        )

        # The recorded factual result is final for this evidence item; no
        # correction request or second review decision is part of this flow.
        second = self.client.post(endpoint, json={
            "action": "accept",
            "reason": "A second decision must not overwrite the recorded result.",
        })
        self.assertEqual(second.status_code, 409, second.text)

        current = self.client.get(
            f"/cases/{case_id}/evidence/{evidence['evidence_id']}"
        )
        self.assertEqual(current.status_code, 200, current.text)
        self.assertEqual(current.json()["review_state"], "rejected")
        history = self.client.get(
            f"/cases/{case_id}/evidence/{evidence['evidence_id']}/review-events"
        )
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(history.json()["total"], 1)
        self.assertEqual(history.json()["results"][0]["decision"]["payload"], assessment)

    def test_versioned_normalization_uses_verified_extracted_value_and_source_anchor(self):
        case_id = self.create_case()
        evidence = self.create_pending_evidence(case_id)
        endpoint = f"/cases/{case_id}/evidence/{evidence['evidence_id']}/normalizations"
        request = {
            "value_path": "document.first_line",
            "value_type": "identifier",
        }

        # An API caller cannot replace the value contained in the evidence.
        forged = self.client.post(endpoint, json={
            **request,
            "raw_value": "A caller-supplied value not present in the source.",
        })
        self.assertEqual(forged.status_code, 422)

        first = self.client.post(endpoint, json=request)
        self.assertEqual(first.status_code, 201, first.text)
        record = first.json()["normalization"]
        self.assertFalse(first.json()["idempotent_replay"])
        self.assertEqual(record["raw_value"], "First line of evidence.")
        self.assertEqual(
            record["normalized_value"],
            {"value": "First line of evidence.", "case_sensitive": True},
        )
        self.assertEqual(record["normalizer_id"], "cee.identifier")
        self.assertEqual(record["normalizer_version"], "1.0.0")
        self.assertEqual(record["source_locator"], evidence["locator"])
        self.assertEqual(record["provenance"]["source_locator"], evidence["locator"])
        self.assertEqual(record["provenance"]["source_evidence_id"], evidence["evidence_id"])
        self.assertEqual(record["provenance"]["source_id"], evidence["source_id"])
        self.assertEqual(
            record["provenance"]["evidence_provenance"],
            evidence["provenance"],
        )
        self.assertEqual(record["provenance"]["assumptions"], [])
        self.assertEqual(len(record["input_sha256"]), 64)
        self.assertEqual(len(record["output_sha256"]), 64)

        replay = self.client.post(endpoint, json=request)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertTrue(replay.json()["idempotent_replay"])
        self.assertEqual(
            replay.json()["normalization"]["normalization_id"],
            record["normalization_id"],
        )

        listing = self.client.get(
            endpoint + "?value_path=document.first_line&value_type=identifier"
        )
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(listing.json()["total"], 1)
        self.assertEqual(
            listing.json()["results"][0]["normalization_id"],
            record["normalization_id"],
        )

        with self.session_factory() as session:
            rows = list(session.execute(
                select(EvidenceNormalizationRow).where(
                    EvidenceNormalizationRow.tenant_id == self.tenant_id,
                    EvidenceNormalizationRow.case_id == case_id,
                    EvidenceNormalizationRow.evidence_id == evidence["evidence_id"],
                )
            ).scalars().all())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].raw_value_json, "First line of evidence.")
        current_evidence = self.client.get(
            f"/cases/{case_id}/evidence/{evidence['evidence_id']}"
        )
        self.assertEqual(current_evidence.json()["review_state"], "pending")

    def test_invalid_normalization_is_rejected_and_tenant_scoped(self):
        case_id = self.create_case()
        evidence = self.create_pending_evidence(case_id)
        endpoint = f"/cases/{case_id}/evidence/{evidence['evidence_id']}/normalizations"

        invalid_date = self.client.post(endpoint, json={
            "value_path": "document.first_line",
            "value_type": "date",
        })
        self.assertEqual(invalid_date.status_code, 422)

        structured_type_mismatch = self.client.post(endpoint, json={
            "value_path": "delivery.actual_quantity",
            "value_type": "quantity",
        })
        self.assertEqual(structured_type_mismatch.status_code, 422)

        other_root = tempfile.TemporaryDirectory(prefix="cee-other-normalization-")
        other = TestClient(create_app(
            session_factory=self.session_factory,
            storage=LocalFilesystemArtifactStorage(other_root.name),
            context_provider=lambda: RequestContext(
                tenant_id=f"tenant-{uuid4().hex}", actor_id="foreign-normalizer",
            ),
        ))
        try:
            self.assertEqual(other.get(endpoint).status_code, 404)
            denied = other.post(endpoint, json={
                "value_path": "document.first_line",
                "value_type": "identifier",
            })
            self.assertEqual(denied.status_code, 404)
        finally:
            other.close()
            other_root.cleanup()

        listing = self.client.get(endpoint)
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(listing.json()["total"], 0)

    def test_normalization_refuses_tampered_extraction_artifact(self):
        case_id = self.create_case()
        evidence = self.create_pending_evidence(case_id)
        with self.session_factory() as session:
            artifact = session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == self.tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_id == evidence["artifact_id"],
                )
            ).scalar_one()
            storage_key = artifact.storage_key

        self.storage.put(storage_key, io.BytesIO(b"tampered extraction package"))
        endpoint = f"/cases/{case_id}/evidence/{evidence['evidence_id']}/normalizations"
        response = self.client.post(endpoint, json={
            "value_path": "document.first_line",
            "value_type": "identifier",
        })
        self.assertEqual(response.status_code, 500, response.text)

        history = self.client.get(endpoint)
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(history.json()["total"], 0)

    def test_concurrent_review_decisions_append_exactly_one_event(self):
        case_id = self.create_case()
        evidence = self.create_pending_evidence(case_id)
        barrier = Barrier(2)

        def submit_decision(action, reason):
            app = create_app(
                session_factory=self.session_factory,
                storage=self.storage,
                context_provider=lambda: RequestContext(
                    tenant_id=self.tenant_id, actor_id=self.actor_id,
                ),
            )
            client = TestClient(app)
            try:
                barrier.wait(timeout=5)
                return client.post(
                    f"/cases/{case_id}/evidence/{evidence['evidence_id']}/review",
                    json={"action": action, "reason": reason},
                )
            finally:
                client.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(
                lambda item: submit_decision(*item),
                (
                    ("accept", "Concurrent acceptance attempt."),
                    ("reject", "Concurrent rejection attempt."),
                ),
            ))

        self.assertEqual(sorted(response.status_code for response in responses), [201, 409])
        history = self.client.get(
            f"/cases/{case_id}/evidence/{evidence['evidence_id']}/review-events"
        )
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(history.json()["total"], 1)
        self.assertIn(
            history.json()["results"][0]["action"],
            {"accept", "reject"},
        )

        current = self.client.get(
            f"/cases/{case_id}/evidence/{evidence['evidence_id']}"
        )
        self.assertEqual(current.status_code, 200, current.text)
        self.assertIn(current.json()["review_state"], {"accepted", "rejected"})
        self.assertEqual(
            current.json()["decision_id"],
            history.json()["results"][0]["review_event_id"],
        )

    def test_review_and_audit_history_are_tenant_scoped(self):
        case_id = self.create_case()
        evidence = self.create_pending_evidence(case_id)
        foreign_tenant = f"tenant-{uuid4().hex}"
        with self.session_factory() as session, session.begin():
            session.add(TenantRow(
                tenant_id=foreign_tenant, name="Foreign review tenant", created_at=NOW
            ))
        other_root = tempfile.TemporaryDirectory(prefix="cee-other-review-")
        other = TestClient(create_app(
            session_factory=self.session_factory,
            storage=LocalFilesystemArtifactStorage(other_root.name),
            context_provider=lambda: RequestContext(
                tenant_id=foreign_tenant, actor_id="foreign-reviewer",
            ),
        ))
        try:
            endpoint = f"/cases/{case_id}/evidence/{evidence['evidence_id']}"
            denied_decision = other.post(
                endpoint + "/review",
                json={"action": "accept", "reason": "Cross-tenant attempt."},
            )
            denied_history = other.get(endpoint + "/review-events")
            denied_inspection = other.get(endpoint + "/inspection")
            self.assertEqual(denied_decision.status_code, 404)
            self.assertEqual(denied_history.status_code, 404)
            self.assertEqual(denied_inspection.status_code, 404)
        finally:
            other.close()
            other_root.cleanup()

        owner_record = self.client.get(
            f"/cases/{case_id}/evidence/{evidence['evidence_id']}"
        )
        self.assertEqual(owner_record.status_code, 200, owner_record.text)
        self.assertEqual(owner_record.json()["review_state"], "pending")
        owner_history = self.client.get(
            f"/cases/{case_id}/evidence/{evidence['evidence_id']}/review-events"
        )
        self.assertEqual(owner_history.status_code, 200, owner_history.text)
        self.assertEqual(owner_history.json()["total"], 0)

    def test_invalid_review_request_does_not_change_pending_evidence(self):
        case_id = self.create_case()
        evidence = self.create_pending_evidence(case_id)
        endpoint = f"/cases/{case_id}/evidence/{evidence['evidence_id']}/review"

        unsupported_correction = self.client.post(endpoint, json={
            "action": "request_correction",
            "reason": "Correction requests are not part of the evidence-review contract.",
        })
        self.assertEqual(unsupported_correction.status_code, 422)

        invalid_action = self.client.post(endpoint, json={
            "action": "maybe",
            "reason": "This action is not part of the review contract.",
        })
        self.assertEqual(invalid_action.status_code, 422)

        blank_reason = self.client.post(endpoint, json={
            "action": "reject",
            "reason": "   ",
        })
        self.assertEqual(blank_reason.status_code, 422)

        current = self.client.get(
            f"/cases/{case_id}/evidence/{evidence['evidence_id']}"
        )
        self.assertEqual(current.status_code, 200, current.text)
        self.assertEqual(current.json()["review_state"], "pending")
        history = self.client.get(
            f"/cases/{case_id}/evidence/{evidence['evidence_id']}/review-events"
        )
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(history.json()["total"], 0)


if __name__ == "__main__":
    unittest.main()
