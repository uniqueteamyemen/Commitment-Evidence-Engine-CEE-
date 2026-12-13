from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from cee.api import RequestContext, create_app
from cee.jobs.worker import JobHandlerRegistry, JobWorker
from cee.persistence.database import build_engine, build_session_factory
from cee.persistence.models import TenantRow
from cee.runtime.contracts import JobStage
from cee.storage import LocalFilesystemArtifactStorage


DATABASE_URL = os.environ.get("CEE_DATABASE_URL")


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


@unittest.skipUnless(DATABASE_URL, "CEE_DATABASE_URL is required for matching integration tests")
class MatchingContractIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = build_engine(DATABASE_URL)
        cls.session_factory = build_session_factory(cls.engine)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.previous_software_commit_sha = os.environ.get("CEE_SOFTWARE_COMMIT_SHA")
        self.test_commit_sha = "a" * 40
        os.environ["CEE_SOFTWARE_COMMIT_SHA"] = self.test_commit_sha
        self.tenant_id = f"tenant-{uuid4().hex}"
        self.actor_id = f"matching-test-{uuid4().hex}"
        with self.session_factory() as session, session.begin():
            session.add(TenantRow(
                tenant_id=self.tenant_id,
                name="CEE matching integration tenant",
                created_at=datetime.now(timezone.utc),
            ))
        self.temp_root = tempfile.TemporaryDirectory(prefix="cee-matching-storage-")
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
        if self.previous_software_commit_sha is None:
            os.environ.pop("CEE_SOFTWARE_COMMIT_SHA", None)
        else:
            os.environ["CEE_SOFTWARE_COMMIT_SHA"] = self.previous_software_commit_sha

    def create_case(self):
        response = self.client.post("/cases", json={
            "title": "Matching contract integration",
            "profile_id": "research.claim_source_review",
            "profile_version": "0.1",
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["case_id"]

    def upload_csv(self, case_id: str, filename: str, body: str):
        response = self.client.post(
            f"/cases/{case_id}/inputs",
            files={"file": (filename, body.encode("utf-8"), "text/csv")},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def run_extraction_worker(self, case_id: str):
        handlers = JobHandlerRegistry()
        handlers.register(JobStage.EXTRACTION, self.app.state.extraction_service.handle_job)
        worker = JobWorker(
            ScopedJobRepository(self.app.state.job_repository, self.tenant_id, case_id),
            handlers,
            worker_id=f"matching-worker-{uuid4().hex[:8]}",
            lease_seconds=30,
            retry_delay_seconds=0,
            heartbeat_interval_seconds=5,
        )
        self.assertTrue(worker.run_once())

    def extract_csv(self, case_id: str, input_id: str):
        queued = self.client.post(
            f"/cases/{case_id}/inputs/{input_id}/extractions",
            json={},
        )
        self.assertEqual(queued.status_code, 202, queued.text)
        for _ in range(queued.json()["job_count"]):
            self.run_extraction_worker(case_id)
        response = self.client.get(
            f"/cases/{case_id}/inputs/{input_id}/extractions",
        )
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()["results"][0]
        segments = self.client.get(
            f"/cases/{case_id}/inputs/{input_id}/extractions/{result['extraction_id']}/segments",
        )
        self.assertEqual(segments.status_code, 200, segments.text)
        self.assertTrue(segments.json()["segments"])
        return result, segments.json()["segments"]

    def register_csv_rows(self, case_id: str, input_id: str, extraction, segments):
        evidence_rows = []
        for segment in segments:
            registered = self.client.post(
                f"/cases/{case_id}/evidence",
                json={
                    "input_id": input_id,
                    "extraction_id": extraction["extraction_id"],
                    "segment_id": segment["segment_id"],
                },
            )
            self.assertEqual(registered.status_code, 201, registered.text)
            evidence_rows.append(registered.json())
        return evidence_rows

    def create_edit_and_approve_contract(self, case_id: str):
        created = self.client.post(
            f"/cases/{case_id}/matching-contracts",
            json={
                "name": "Illustrative thesis registry reconciliation",
                "template_id": "academic_thesis",
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        draft = created.json()["contract"]
        self.assertEqual(draft["lifecycle_state"], "draft")
        self.assertFalse(draft["is_matchable"])

        # The left source uses program before institution; the right source reverses those columns.
        # Both maps are independently editable and are frozen together at approval.
        spec = draft["spec"]
        fields = {item["field_id"]: item for item in spec["fields"]}
        fields["institution_code"]["source_binding"]["left"]["value_selector"]["path"] = [3]
        fields["institution_code"]["source_binding"]["right"]["value_selector"]["path"] = [2]
        fields["program_code"]["source_binding"]["left"]["value_selector"]["path"] = [2]
        fields["program_code"]["source_binding"]["right"]["value_selector"]["path"] = [3]
        edited = self.client.put(
            f"/cases/{case_id}/matching-contracts/{draft['contract_id']}/versions/{draft['contract_version_id']}",
            json={
                "name": "Thesis registry reconciliation — approved field map",
                "spec": spec,
            },
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(
            {item["field_id"]: item["source_binding"]["left"]["value_selector"]["path"] for item in edited.json()["contract"]["spec"]["fields"]}["institution_code"],
            [3],
        )

        approved = self.client.post(
            f"/cases/{case_id}/matching-contracts/{draft['contract_id']}/versions/{draft['contract_version_id']}/approve",
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        contract = approved.json()["contract"]
        self.assertEqual(contract["lifecycle_state"], "approved")
        self.assertTrue(contract["is_matchable"])
        self.assertEqual(len(contract["contract_sha256"]), 64)
        self.assertEqual(contract["spec"], edited.json()["contract"]["spec"])
        approval_replay = self.client.post(
            f"/cases/{case_id}/matching-contracts/{draft['contract_id']}/versions/{draft['contract_version_id']}/approve",
        )
        self.assertEqual(approval_replay.status_code, 200, approval_replay.text)
        self.assertTrue(approval_replay.json()["idempotent_replay"])
        self.assertEqual(approval_replay.json()["contract"]["contract_sha256"], contract["contract_sha256"])
        return contract

    def test_csv_source_to_frozen_contract_to_deterministic_match_and_replay(self):
        case_id = self.create_case()
        left_upload = self.upload_csv(
            case_id,
            "left-theses.csv",
            "TH-001,STU-009,PROG-CS,UNI-01,Master,Distributed Systems,2020-06-01\n"
            "TH-002,STU-010,PROG-NET,UNI-02,Master,Quantum Networks,2021-05-15\n",
        )
        right_upload = self.upload_csv(
            case_id,
            "right-theses.csv",
            "TH-001,STU-009,UNI-01,PROG-CS,Master,Distributed Computing,2020-06-01\n"
            "TH-003,STU-011,UNI-03,PROG-CLD,Master,Cloud Storage,2022-03-22\n",
        )
        left_extraction, left_segments = self.extract_csv(case_id, left_upload["input_id"])
        right_extraction, right_segments = self.extract_csv(case_id, right_upload["input_id"])
        self.assertEqual(len(left_segments), 2, f"left CSV extraction segments: {left_segments!r}")
        self.assertEqual(len(right_segments), 2, f"right CSV extraction segments: {right_segments!r}")

        # Only the first source row on each side is registered before the initial cutoff.
        left_first = self.register_csv_rows(
            case_id, left_upload["input_id"], left_extraction, [left_segments[0]]
        )
        right_first = self.register_csv_rows(
            case_id, right_upload["input_id"], right_extraction, [right_segments[0]]
        )
        contract = self.create_edit_and_approve_contract(case_id)

        endpoint = (
            f"/cases/{case_id}/matching-contracts/{contract['contract_id']}"
            f"/versions/{contract['contract_version_id']}/runs"
        )
        request_body = {
            "left_input_ids": [left_upload["input_id"]],
            "right_input_ids": [right_upload["input_id"]],
            "as_of": datetime.now(timezone.utc).isoformat(),
        }
        initial = self.client.post(endpoint, json=request_body)
        self.assertEqual(initial.status_code, 201, initial.text)
        initial_run = initial.json()
        self.assertEqual(initial_run["status"], "completed")
        self.assertEqual(initial_run["result"]["matching"]["left_summary"]["matched"], 1)
        self.assertEqual(initial_run["result"]["matching"]["right_summary"]["matched"], 1)
        self.assertEqual(
            len(initial_run["result"]["source_manifest"]["field_value_ids"]),
            (len(left_first) + len(right_first)) * len(contract["spec"]["fields"]),
        )

        # Register the remaining source rows after the first run's as_of cutoff.
        left_later = self.register_csv_rows(
            case_id, left_upload["input_id"], left_extraction, left_segments[1:]
        )
        right_later = self.register_csv_rows(
            case_id, right_upload["input_id"], right_extraction, right_segments[1:]
        )
        self.assertEqual(len(left_later), 1, f"left later evidence: {left_later!r}")
        self.assertEqual(len(right_later), 1, f"right later evidence: {right_later!r}")

        # Replaying the old cutoff must exclude later evidence and reproduce the exact first run.
        replay = self.client.post(endpoint, json=request_body)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertTrue(replay.json()["idempotent_replay"])
        self.assertEqual(replay.json()["run_id"], initial_run["run_id"])
        self.assertEqual(replay.json()["result_sha256"], initial_run["result_sha256"])
        self.assertEqual(replay.json()["result"]["matching"]["left_summary"]["matched"], 1)
        self.assertEqual(replay.json()["result"]["matching"]["left_summary"]["unmatched"], 0)

        # A later cutoff includes the new rows and produces a different immutable run.
        later_request = {
            **request_body,
            "as_of": datetime.now(timezone.utc).isoformat(),
        }
        executed = self.client.post(endpoint, json=later_request)
        self.assertEqual(executed.status_code, 201, executed.text)
        run = executed.json()
        self.assertEqual(run["status"], "completed")
        self.assertFalse(run["idempotent_replay"])
        self.assertNotEqual(run["run_id"], initial_run["run_id"])
        self.assertEqual(run["software_commit_sha"], self.test_commit_sha)
        self.assertEqual(run["replay_command"], f"POST {endpoint}")
        self.assertEqual(
            run["replay_request"],
            {
                "left_input_ids": [left_upload["input_id"]],
                "right_input_ids": [right_upload["input_id"]],
                "as_of": run["result"]["as_of"],
            },
        )
        self.assertEqual(len(run["artifact_sha256s"]), 4)
        matching = run["result"]["matching"]
        self.assertEqual(matching["left_summary"]["matched"], 1)
        self.assertEqual(
            matching["left_summary"]["unmatched"],
            1,
            repr({
                "summary": matching["left_summary"],
                "records": [
                    {
                        "status": item["status"],
                        "reasons": item.get("left", {}).get("record_reasons"),
                        "fields": item.get("left", {}).get("fields"),
                        "issues": item.get("left", {}).get("field_binding_issues"),
                    }
                    for item in matching["left_records"]
                ],
                "coverage": run["result"]["input_coverage"],
            }),
        )
        self.assertEqual(matching["right_summary"]["matched"], 1)
        self.assertEqual(matching["right_summary"]["unmatched"], 1)

        expected_field_value_count = (
            len(left_first) + len(left_later) + len(right_first) + len(right_later)
        ) * len(contract["spec"]["fields"])
        self.assertEqual(
            len(run["result"]["source_manifest"]["field_value_ids"]),
            expected_field_value_count,
        )

        matched = next(item for item in matching["left_records"] if item["status"] == "matched")
        field_states = {item["field_id"]: item["state"] for item in matched["field_comparisons"]}
        self.assertEqual(field_states["thesis_record_id"], "equal")
        self.assertEqual(field_states["student_identifier"], "equal")
        self.assertEqual(field_states["institution_code"], "equal")
        self.assertEqual(field_states["program_code"], "equal")
        self.assertEqual(field_states["thesis_title"], "different")

        title_binding = matched["left"]["field_bindings"]["thesis_title"][0]
        self.assertEqual(title_binding["raw_value"], "Distributed Systems")
        self.assertEqual(title_binding["source_binding"]["left"]["value_selector"]["path"], [5])
        self.assertTrue(title_binding["input_sha256"])
        self.assertTrue(title_binding["output_sha256"])
        self.assertTrue(title_binding["source_artifact_sha256"])
        self.assertTrue(title_binding["extraction_artifact_sha256"])

        fetched = self.client.get(f"/cases/{case_id}/matching-runs/{run['run_id']}")
        self.assertEqual(fetched.status_code, 200, fetched.text)
        self.assertEqual(fetched.json()["result_sha256"], run["result_sha256"])
        self.assertEqual(fetched.json()["software_commit_sha"], self.test_commit_sha)
        self.assertEqual(fetched.json()["artifact_sha256s"], run["artifact_sha256s"])
        self.assertEqual(fetched.json()["replay_command"], run["replay_command"])

        frozen_edit = self.client.put(
            f"/cases/{case_id}/matching-contracts/{contract['contract_id']}/versions/{contract['contract_version_id']}",
            json={"name": "forbidden edit", "spec": contract["spec"]},
        )
        self.assertEqual(frozen_edit.status_code, 409)

        revision = self.client.post(
            f"/cases/{case_id}/matching-contracts/{contract['contract_id']}/versions/{contract['contract_version_id']}/revisions",
        )
        self.assertEqual(revision.status_code, 201, revision.text)
        new_version = revision.json()["contract"]
        self.assertEqual(new_version["version_number"], 2)
        self.assertEqual(new_version["lifecycle_state"], "draft")
        self.assertEqual(new_version["parent_contract_version_id"], contract["contract_version_id"])

        history = self.client.get(
            f"/cases/{case_id}/matching-contracts/{contract['contract_id']}/versions",
        )
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(len(history.json()["versions"]), 2)
        self.assertEqual(
            history.json()["versions"][0]["contract_sha256"],
            contract["contract_sha256"],
        )

    def test_contract_and_input_routes_are_tenant_scoped(self):
        case_id = self.create_case()
        contract = self.create_edit_and_approve_contract(case_id)
        foreign_client = TestClient(create_app(
            session_factory=self.session_factory,
            storage=self.storage,
            context_provider=lambda: RequestContext(
                tenant_id=f"tenant-{uuid4().hex}",
                actor_id="foreign-matching-reviewer",
            ),
        ))
        try:
            hidden = foreign_client.get(
                f"/cases/{case_id}/matching-contracts/{contract['contract_id']}/versions/{contract['contract_version_id']}",
            )
            self.assertEqual(hidden.status_code, 404)
        finally:
            foreign_client.close()


if __name__ == "__main__":
    unittest.main()
