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
            self.assertEqual(metadata.status_code, 404)
            self.assertEqual(content.status_code, 404)
            self.assertEqual(upload_to_foreign_case.status_code, 404)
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
