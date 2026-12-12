from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from datetime import datetime, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cee.api import RequestContext, create_app
from cee.persistence.database import build_engine, build_session_factory
from cee.persistence.models import (
    ArtifactRow,
    CaseInputRow,
    CaseRow,
    InputArtifactRow,
    TenantRow,
)
from cee.storage import LocalFilesystemArtifactStorage


DATABASE_URL = os.environ.get("CEE_DATABASE_URL")
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)


@unittest.skipUnless(DATABASE_URL, "CEE_DATABASE_URL is required for API integration tests")
class FileIntakeApiIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = build_engine(DATABASE_URL)
        cls.session_factory = build_session_factory(cls.engine)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.tenant_id = f"tenant-{uuid4().hex}"
        self.actor_id = f"api-test-{uuid4().hex}"
        self._provision_tenant(self.tenant_id)
        self.storage_dir = tempfile.TemporaryDirectory(prefix="cee-api-storage-")
        self.storage = LocalFilesystemArtifactStorage(self.storage_dir.name)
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
        self.storage_dir.cleanup()

    def _provision_tenant(self, tenant_id):
        with self.session_factory() as session, session.begin():
            session.add(TenantRow(
                tenant_id=tenant_id,
                name="CEE API integration tenant",
                created_at=NOW,
            ))

    def _create_case(self, client=None):
        response = (client or self.client).post(
            "/cases",
            json={
                "title": "File intake API integration",
                "profile_id": "research.claim_source_review",
                "profile_version": "0.1",
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["case_id"]

    def _upload(self, case_id, body, *, filename="evidence.txt", key=None, client=None):
        data = {"idempotency_key": key} if key is not None else {}
        return (client or self.client).post(
            f"/cases/{case_id}/inputs",
            files={"file": (filename, body, "text/plain")},
            data=data,
        )

    def _batch_upload(self, case_id, entries, *, keys=None, client=None):
        files = [
            ("files", (filename, body, media_type))
            for filename, body, media_type in entries
        ]
        data = {"idempotency_keys": keys} if keys is not None else None
        return (client or self.client).post(
            f"/cases/{case_id}/inputs/batch",
            data=data,
            files=files,
        )

    def test_case_create_upload_metadata_exact_download_and_duplicate_reuse(self):
        case_id = self._create_case()
        original_bytes = (
            b"Supplier statement\n"
            b"Invoice: INV-2026-0042\n"
            b"Amount: 420.00\n"
        )

        first = self._upload(
            case_id, original_bytes, filename="first-evidence.txt", key="upload-first"
        )
        self.assertEqual(first.status_code, 201, first.text)
        first_payload = first.json()
        self.assertFalse(first_payload["duplicate"])
        self.assertEqual(
            first_payload["sha256"], hashlib.sha256(original_bytes).hexdigest()
        )
        self.assertEqual(first_payload["byte_length"], len(original_bytes))

        metadata = self.client.get(
            f"/cases/{case_id}/artifacts/{first_payload['artifact_id']}"
        )
        self.assertEqual(metadata.status_code, 200, metadata.text)
        self.assertEqual(metadata.json()["sha256"], first_payload["sha256"])

        downloaded = self.client.get(
            f"/cases/{case_id}/artifacts/{first_payload['artifact_id']}/content"
        )
        self.assertEqual(downloaded.status_code, 200, downloaded.text)
        self.assertEqual(downloaded.content, original_bytes)
        self.assertEqual(
            hashlib.sha256(downloaded.content).hexdigest(),
            metadata.json()["sha256"],
        )

        # A separate submission of the same bytes retains its own input record
        # but reuses the existing case-scoped artifact.
        second = self._upload(
            case_id, original_bytes, filename="second-copy.txt", key="upload-second"
        )
        self.assertEqual(second.status_code, 201, second.text)
        second_payload = second.json()
        self.assertTrue(second_payload["duplicate"])
        self.assertEqual(second_payload["artifact_id"], first_payload["artifact_id"])
        self.assertNotEqual(second_payload["input_id"], first_payload["input_id"])

        with self.session_factory() as session:
            artifact_count = session.scalar(
                select(func.count()).select_from(ArtifactRow).where(
                    ArtifactRow.tenant_id == self.tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_sha256 == first_payload["sha256"],
                )
            )
            input_count = session.scalar(
                select(func.count()).select_from(CaseInputRow).where(
                    CaseInputRow.tenant_id == self.tenant_id,
                    CaseInputRow.case_id == case_id,
                )
            )
            link_count = session.scalar(
                select(func.count()).select_from(InputArtifactRow).where(
                    InputArtifactRow.tenant_id == self.tenant_id,
                    InputArtifactRow.case_id == case_id,
                    InputArtifactRow.artifact_id == first_payload["artifact_id"],
                )
            )
        self.assertEqual(artifact_count, 1)
        self.assertEqual(input_count, 2)
        self.assertEqual(link_count, 2)

    def test_batch_registers_local_files_and_structured_inputs_without_extraction(self):
        case_id = self._create_case()
        entries = [
            ("ledger.csv", b"account,debit,credit\n100,50,0\n", "text/csv"),
            ("workbook.xlsx", b"original-xlsx-bytes", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            ("records.json", b'{"invoice":"INV-1","amount":25}', "application/json"),
            ("contract.pdf", b"%PDF-original-bytes", "application/pdf"),
        ]

        response = self._batch_upload(
            case_id,
            entries,
            keys=["csv-key", "xlsx-key", "json-key", "pdf-key"],
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["summary"]["total"], 4)
        self.assertEqual(payload["summary"]["acquired"], 4)
        self.assertEqual(
            [item["kind"] for item in payload["results"]],
            ["structured_data", "structured_data", "structured_data", "file"],
        )
        self.assertTrue(all(item["outcome"] == "acquired" for item in payload["results"]))

        for entry, result in zip(entries, payload["results"]):
            downloaded = self.client.get(
                f"/cases/{case_id}/artifacts/{result['artifact_id']}/content"
            )
            self.assertEqual(downloaded.status_code, 200, downloaded.text)
            self.assertEqual(downloaded.content, entry[1])

        listed = self.client.get(f"/cases/{case_id}/inputs")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(len(listed.json()), 4)
        self.assertEqual(
            {row["kind"] for row in listed.json()},
            {"file", "structured_data"},
        )

        with self.session_factory() as session:
            rows = session.execute(
                select(CaseInputRow).where(
                    CaseInputRow.tenant_id == self.tenant_id,
                    CaseInputRow.case_id == case_id,
                )
            ).scalars().all()
        self.assertEqual(len(rows), 4)
        self.assertEqual(sum(row.kind == "structured_data" for row in rows), 3)
        self.assertTrue(all(row.state == "acquired" for row in rows))

    def test_batch_partial_success_persists_one_input_per_file_and_continues(self):
        limited_app = create_app(
            session_factory=self.session_factory,
            storage=self.storage,
            context_provider=lambda: RequestContext(
                tenant_id=self.tenant_id,
                actor_id=self.actor_id,
            ),
            max_upload_bytes=5,
        )
        limited_client = TestClient(limited_app)
        try:
            case_id = self._create_case(client=limited_client)
            response = self._batch_upload(
                case_id,
                [
                    ("small.csv", b"a,b", "text/csv"),
                    ("empty.json", b"", "application/json"),
                    ("large.xlsx", b"more-than-five", "application/octet-stream"),
                ],
                keys=["small-key", "empty-key", "large-key"],
                client=limited_client,
            )
            self.assertEqual(response.status_code, 200, response.text)
            payload = response.json()
            self.assertEqual(payload["summary"]["total"], 3)
            self.assertEqual(payload["summary"]["acquired"], 1)
            self.assertEqual(payload["summary"]["rejected"], 2)
            self.assertEqual(
                [item["outcome"] for item in payload["results"]],
                ["acquired", "rejected", "rejected"],
            )
            self.assertEqual(
                [item["failure_code"] for item in payload["results"]],
                [None, "EMPTY_UPLOAD", "UPLOAD_TOO_LARGE"],
            )

            listed = limited_client.get(f"/cases/{case_id}/inputs")
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(len(listed.json()), 3)
            by_name = {row["original_name"]: row for row in listed.json()}
            self.assertEqual(by_name["small.csv"]["state"], "acquired")
            self.assertIsNotNone(by_name["small.csv"]["artifact_id"])
            self.assertEqual(by_name["empty.json"]["state"], "rejected")
            self.assertEqual(by_name["empty.json"]["failure_code"], "EMPTY_UPLOAD")
            self.assertIsNone(by_name["empty.json"]["artifact_id"])
            self.assertEqual(by_name["large.xlsx"]["state"], "rejected")
            self.assertEqual(by_name["large.xlsx"]["failure_code"], "UPLOAD_TOO_LARGE")
            self.assertIsNone(by_name["large.xlsx"]["artifact_id"])

            with self.session_factory() as session:
                count = session.scalar(
                    select(func.count()).select_from(CaseInputRow).where(
                        CaseInputRow.tenant_id == self.tenant_id,
                        CaseInputRow.case_id == case_id,
                    )
                )
                artifact_count = session.scalar(
                    select(func.count()).select_from(ArtifactRow).where(
                        ArtifactRow.tenant_id == self.tenant_id,
                        ArtifactRow.case_id == case_id,
                    )
                )
            self.assertEqual(count, 3)
            self.assertEqual(artifact_count, 1)

            replay = self._batch_upload(
                case_id,
                [("empty.json", b"", "application/json")],
                keys=["empty-key"],
                client=limited_client,
            )
            self.assertEqual(replay.status_code, 200, replay.text)
            self.assertEqual(replay.json()["results"][0]["outcome"], "conflict")
            self.assertEqual(
                replay.json()["results"][0]["failure_code"],
                "IDEMPOTENCY_KEY_REUSED",
            )
            changed_after_rejection = self._batch_upload(
                case_id,
                [("different.json", b'{"different": true}', "application/json")],
                keys=["empty-key"],
                client=limited_client,
            )
            self.assertEqual(changed_after_rejection.status_code, 200, changed_after_rejection.text)
            self.assertEqual(
                changed_after_rejection.json()["results"][0]["outcome"],
                "conflict",
            )
            self.assertEqual(
                replay.json()["results"][0]["input_id"],
                payload["results"][1]["input_id"],
            )
        finally:
            limited_client.close()

    def test_batch_idempotency_is_independent_per_file_and_rejects_key_reuse(self):
        case_id = self._create_case()
        entries = [
            ("one.csv", b"one,a", "text/csv"),
            ("two.json", b'{"two":2}', "application/json"),
        ]
        keys = ["key-one", "key-two"]
        first = self._batch_upload(case_id, entries, keys=keys)
        self.assertEqual(first.status_code, 200, first.text)
        first_results = first.json()["results"]
        self.assertNotEqual(first_results[0]["input_id"], first_results[1]["input_id"])

        replay = self._batch_upload(case_id, entries, keys=keys)
        self.assertEqual(replay.status_code, 200, replay.text)
        replay_results = replay.json()["results"]
        self.assertTrue(all(item["idempotent_replay"] for item in replay_results))
        self.assertTrue(all(item["outcome"] == "replayed" for item in replay_results))
        self.assertEqual(
            [item["input_id"] for item in replay_results],
            [item["input_id"] for item in first_results],
        )

        changed = self._batch_upload(
            case_id,
            [("one.csv", b"changed", "text/csv"), entries[1]],
            keys=keys,
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        changed_results = changed.json()["results"]
        self.assertEqual(changed_results[0]["outcome"], "conflict")
        self.assertEqual(changed_results[0]["failure_code"], "IDEMPOTENCY_KEY_REUSED")
        self.assertEqual(changed_results[1]["outcome"], "replayed")
        self.assertTrue(changed_results[1]["idempotent_replay"])

        with self.session_factory() as session:
            input_count = session.scalar(
                select(func.count()).select_from(CaseInputRow).where(
                    CaseInputRow.tenant_id == self.tenant_id,
                    CaseInputRow.case_id == case_id,
                )
            )
            artifact_count = session.scalar(
                select(func.count()).select_from(ArtifactRow).where(
                    ArtifactRow.tenant_id == self.tenant_id,
                    ArtifactRow.case_id == case_id,
                )
            )
        self.assertEqual(input_count, 2)
        self.assertEqual(artifact_count, 2)

    def test_batch_unknown_or_foreign_case_returns_not_found(self):
        missing = self._batch_upload(
            "case-does-not-exist",
            [("input.txt", b"payload", "text/plain")],
            keys=["missing-case-key"],
        )
        self.assertEqual(missing.status_code, 404, missing.text)

    def test_batch_requires_one_unique_idempotency_key_per_file(self):
        case_id = self._create_case()
        duplicate_keys = self._batch_upload(
            case_id,
            [
                ("one.csv", b"one", "text/csv"),
                ("two.csv", b"two", "text/csv"),
            ],
            keys=["same-key", "same-key"],
        )
        self.assertEqual(duplicate_keys.status_code, 422, duplicate_keys.text)

        mismatched_keys = self._batch_upload(
            case_id,
            [
                ("one.csv", b"one", "text/csv"),
                ("two.csv", b"two", "text/csv"),
            ],
            keys=["only-one-key"],
        )
        self.assertEqual(mismatched_keys.status_code, 422, mismatched_keys.text)
        listed = self.client.get(f"/cases/{case_id}/inputs")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json(), [])

    def test_download_refuses_artifact_changed_after_upload(self):
        case_id = self._create_case()
        original_bytes = b"captured original file bytes"
        uploaded = self._upload(
            case_id, original_bytes, key="integrity-check-upload"
        )
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        artifact_id = uploaded.json()["artifact_id"]

        with self.session_factory() as session:
            artifact = session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == self.tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_id == artifact_id,
                )
            ).scalar_one()

        # Simulate storage corruption after the original digest was recorded.
        stored_path = self.storage.root / artifact.storage_key
        stored_path.write_bytes(b"tampered bytes after capture")

        response = self.client.get(
            f"/cases/{case_id}/artifacts/{artifact_id}/content"
        )
        self.assertEqual(response.status_code, 500, response.text)
        self.assertEqual(
            response.json()["detail"],
            "stored artifact failed integrity verification",
        )

    def test_idempotency_key_replays_same_upload_and_rejects_changed_bytes(self):
        case_id = self._create_case()
        first = self._upload(case_id, b"original bytes", key="stable-upload-key")
        self.assertEqual(first.status_code, 201, first.text)

        replay = self._upload(
            case_id, b"original bytes", filename="renamed.txt", key="stable-upload-key"
        )
        self.assertEqual(replay.status_code, 201, replay.text)
        self.assertTrue(replay.json()["idempotent_replay"])
        self.assertEqual(replay.json()["input_id"], first.json()["input_id"])

        conflict = self._upload(
            case_id, b"different bytes", key="stable-upload-key"
        )
        self.assertEqual(conflict.status_code, 409, conflict.text)

    def test_other_tenant_cannot_list_or_retrieve_another_tenants_case_artifact(self):
        case_a = self._create_case()
        upload = self._upload(case_a, b"tenant A private file", key="tenant-a-upload")
        self.assertEqual(upload.status_code, 201, upload.text)
        artifact_id = upload.json()["artifact_id"]

        tenant_b = f"tenant-{uuid4().hex}"
        self._provision_tenant(tenant_b)
        app_b = create_app(
            session_factory=self.session_factory,
            storage=self.storage,
            context_provider=lambda: RequestContext(
                tenant_id=tenant_b,
                actor_id="tenant-b-user",
            ),
        )
        client_b = TestClient(app_b)
        try:
            listed = client_b.get("/cases")
            self.assertEqual(listed.status_code, 200)
            self.assertEqual(listed.json(), [])

            metadata = client_b.get(f"/cases/{case_a}/artifacts/{artifact_id}")
            content = client_b.get(
                f"/cases/{case_a}/artifacts/{artifact_id}/content"
            )
            upload_to_foreign_case = self._upload(
                case_a, b"attempted cross-tenant upload",
                key="tenant-b-foreign-case", client=client_b
            )
            batch_to_foreign_case = self._batch_upload(
                case_a,
                [("attempted.txt", b"attempted cross-tenant upload", "text/plain")],
                keys=["tenant-b-foreign-batch"],
                client=client_b,
            )
            self.assertEqual(metadata.status_code, 404)
            self.assertEqual(content.status_code, 404)
            self.assertEqual(upload_to_foreign_case.status_code, 404)
            self.assertEqual(batch_to_foreign_case.status_code, 404)
        finally:
            client_b.close()

    def test_upload_limit_rejects_file_before_any_database_or_storage_write(self):
        limited_app = create_app(
            session_factory=self.session_factory,
            storage=self.storage,
            context_provider=lambda: RequestContext(
                tenant_id=self.tenant_id,
                actor_id=self.actor_id,
            ),
            max_upload_bytes=5,
        )
        limited_client = TestClient(limited_app)
        try:
            case_id = self._create_case()
            response = self._upload(
                case_id, b"this is too large", key="over-limit",
                client=limited_client
            )
            self.assertEqual(response.status_code, 413, response.text)
            with self.session_factory() as session:
                inputs = session.scalar(
                    select(func.count()).select_from(CaseInputRow).where(
                        CaseInputRow.tenant_id == self.tenant_id,
                        CaseInputRow.case_id == case_id,
                    )
                )
                artifacts = session.scalar(
                    select(func.count()).select_from(ArtifactRow).where(
                        ArtifactRow.tenant_id == self.tenant_id,
                        ArtifactRow.case_id == case_id,
                    )
                )
            self.assertEqual(inputs, 0)
            self.assertEqual(artifacts, 0)
            self.assertEqual(list(self.storage.root.rglob("*")), [])
        finally:
            limited_client.close()


if __name__ == "__main__":
    unittest.main()
