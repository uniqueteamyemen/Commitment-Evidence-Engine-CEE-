from __future__ import annotations

import hashlib
import io
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from cee.artifacts.repository import ArtifactRepository
from cee.artifacts.service import (
    ArtifactIntakeService,
    CaseNotFoundError,
    IdempotencyConflictError,
)
from cee.artifacts.store import ArtifactStore
from cee.persistence.database import build_engine, build_session_factory
from cee.persistence.models import ArtifactRow, CaseRow, TenantRow
from cee.storage import LocalFilesystemArtifactStorage


DATABASE_URL = os.environ.get("CEE_DATABASE_URL")
NOW = datetime.now(timezone.utc)


@unittest.skipUnless(DATABASE_URL, "CEE_DATABASE_URL is required for artifact-layer integration tests")
class ArtifactLayersMySQLIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = build_engine(DATABASE_URL)
        cls.session_factory = build_session_factory(cls.engine)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.tenant_id = f"tenant-{uuid4().hex}"
        self.other_tenant_id = f"tenant-{uuid4().hex}"
        self.actor_id = f"artifact-layer-test-{uuid4().hex}"
        self.case_id = f"case-{uuid4().hex}"
        self.storage_dir = tempfile.TemporaryDirectory(prefix="cee-layered-artifacts-")
        self.backend = LocalFilesystemArtifactStorage(self.storage_dir.name)
        self.store = ArtifactStore(self.backend)
        self.repository = ArtifactRepository(self.session_factory)
        self.service = ArtifactIntakeService(self.repository, self.store)

        with self.session_factory() as session, session.begin():
            session.add_all(
                [
                    TenantRow(tenant_id=self.tenant_id, name="Artifact layer tenant", created_at=NOW),
                    TenantRow(tenant_id=self.other_tenant_id, name="Other tenant", created_at=NOW),
                ]
            )
            # The MySQL foreign key requires the parent tenant rows to be inserted first.
            session.flush()
            session.add(
                CaseRow(
                    case_id=self.case_id,
                    tenant_id=self.tenant_id,
                    created_by=self.actor_id,
                    title="Artifact layer integration case",
                    profile_id="platform.file_intake",
                    profile_version="0.1",
                    state="draft",
                    created_at=NOW,
                )
            )

    def tearDown(self):
        self.storage_dir.cleanup()

    def _upload(self, payload: bytes, *, name="evidence.bin", key=None, tenant_id=None, case_id=None):
        return self.service.upload(
            tenant_id=tenant_id or self.tenant_id,
            actor_id=self.actor_id,
            case_id=case_id or self.case_id,
            source=io.BytesIO(payload),
            original_name=name,
            media_type="application/octet-stream",
            idempotency_key=key,
        )

    def test_service_repository_and_store_directly_enforce_dedupe_idempotency_and_tenant_scope(self):
        payload = b"layer-direct MySQL artifact payload\x00"
        first = self._upload(payload, name="first.bin", key="one")
        self.assertFalse(first.duplicate)
        self.assertEqual(first.sha256, hashlib.sha256(payload).hexdigest())

        artifact = self.repository.get_artifact(
            tenant_id=self.tenant_id,
            case_id=self.case_id,
            artifact_id=first.artifact_id,
        )
        self.assertIsNotNone(artifact)
        self.assertEqual(artifact.byte_length, len(payload))

        with self.store.open_verified(
            artifact.storage_key,
            expected_sha256=artifact.sha256,
            expected_byte_length=artifact.byte_length,
        ) as retrieved:
            self.assertEqual(retrieved.read(), payload)

        duplicate = self._upload(payload, name="second-name.bin", key="two")
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.artifact_id, first.artifact_id)
        self.assertNotEqual(duplicate.input_id, first.input_id)

        replay = self._upload(payload, name="changed-name.bin", key="one")
        self.assertTrue(replay.idempotent_replay)
        self.assertEqual(replay.input_id, first.input_id)

        with self.assertRaises(IdempotencyConflictError):
            self._upload(b"different bytes", key="one")

        self.assertIsNone(
            self.repository.get_artifact(
                tenant_id=self.other_tenant_id,
                case_id=self.case_id,
                artifact_id=first.artifact_id,
            )
        )
        with self.assertRaises(CaseNotFoundError):
            self._upload(
                payload,
                tenant_id=self.other_tenant_id,
                case_id=self.case_id,
            )

        with self.session_factory() as session:
            artifacts = session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == self.tenant_id,
                    ArtifactRow.case_id == self.case_id,
                    ArtifactRow.artifact_sha256 == first.sha256,
                )
            ).scalars().all()
        self.assertEqual(len(artifacts), 1)

    def test_mysql_commit_failure_leaves_recoverable_content_addressed_bytes(self):
        payload = b"persist bytes before relational metadata commit"
        digest = hashlib.sha256(payload).hexdigest()
        storage_key = self.service.storage_key_for(self.tenant_id, self.case_id, digest)
        injected = {"armed": True}

        def fail_once_before_artifact_commit(session):
            # No transaction is committed between the service's read-only
            # repository lookups and its final artifact metadata transaction.
            # Inject the first commit failure after the verified blob write.
            if injected["armed"]:
                injected["armed"] = False
                raise RuntimeError("injected MySQL transaction commit failure")

        event.listen(Session, "before_commit", fail_once_before_artifact_commit)
        try:
            with self.assertRaisesRegex(RuntimeError, "injected MySQL transaction commit failure"):
                self._upload(payload, key="commit-retry")
        finally:
            event.remove(Session, "before_commit", fail_once_before_artifact_commit)

        self.assertTrue((Path(self.storage_dir.name) / storage_key).is_file())
        self.assertIsNone(
            self.repository.find_artifact_by_digest(
                tenant_id=self.tenant_id,
                case_id=self.case_id,
                sha256=digest,
            )
        )

        recovered = self._upload(payload, key="commit-retry")
        self.assertEqual(recovered.sha256, digest)
        self.assertTrue((Path(self.storage_dir.name) / storage_key).is_file())
        self.assertIsNotNone(
            self.repository.find_artifact_by_digest(
                tenant_id=self.tenant_id,
                case_id=self.case_id,
                sha256=digest,
            )
        )

    def test_storage_write_failure_creates_no_mysql_artifact_record(self):
        class FailingBackend:
            def put(self, key, source):
                raise OSError("injected storage write failure")

            def open(self, key):
                raise FileNotFoundError(key)

            def delete(self, key):
                return None

        service = ArtifactIntakeService(
            self.repository,
            ArtifactStore(FailingBackend()),
        )
        payload = b"this upload must fail before MySQL metadata exists"
        digest = hashlib.sha256(payload).hexdigest()
        with self.assertRaisesRegex(OSError, "injected storage write failure"):
            service.upload(
                tenant_id=self.tenant_id,
                actor_id=self.actor_id,
                case_id=self.case_id,
                source=io.BytesIO(payload),
                original_name="failed.bin",
                media_type="application/octet-stream",
            )
        self.assertIsNone(
            self.repository.find_artifact_by_digest(
                tenant_id=self.tenant_id,
                case_id=self.case_id,
                sha256=digest,
            )
        )


if __name__ == "__main__":
    unittest.main()
