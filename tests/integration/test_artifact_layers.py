from __future__ import annotations

import hashlib
import io
import os
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from cee.api import RequestContext, create_app
from cee.artifacts.repository import ArtifactRepository
from cee.artifacts.store import ArtifactStore
from cee.persistence.database import build_engine, build_session_factory
from cee.services.artifact_intake import (
    ArtifactIntakeService,
    ArtifactNotFoundError,
    IdempotencyConflictError,
)
from cee.storage import LocalFilesystemArtifactStorage


DATABASE_URL = os.environ.get("CEE_DATABASE_URL")
ADMIN_DATABASE_URL = os.environ.get("CEE_ADMIN_DATABASE_URL")


@unittest.skipUnless(DATABASE_URL, "CEE_DATABASE_URL is required for artifact layer tests")
class ArtifactLayerIntegrationTests(unittest.TestCase):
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
        self.repository = ArtifactRepository(self.session_factory)
        self.repository.ensure_tenant(self.tenant_id, "Artifact layer tenant")
        self.repository.ensure_tenant(self.other_tenant_id, "Other artifact layer tenant")
        self.storage_dir = tempfile.TemporaryDirectory(prefix="cee-artifact-layer-")
        self.storage_adapter = LocalFilesystemArtifactStorage(self.storage_dir.name)
        self.store = ArtifactStore(self.storage_adapter)
        self.service = ArtifactIntakeService(
            repository=self.repository,
            store=self.store,
        )
        self.case = self.service.create_case(
            tenant_id=self.tenant_id,
            actor_id="artifact-layer-test",
            title="Direct service integration",
            profile_id="shared.file_intake",
            profile_version="0.1",
        )

    def tearDown(self):
        self.storage_dir.cleanup()

    def test_service_repository_and_store_directly_enforce_scope_dedup_and_idempotency(self):
        content = b"direct artifact layer test payload"
        first = self.service.upload_input(
            tenant_id=self.tenant_id,
            actor_id="layer-user",
            case_id=self.case.case_id,
            source=io.BytesIO(content),
            original_name="first.bin",
            media_type="application/octet-stream",
            idempotency_key="layer-upload-1",
        )
        self.assertFalse(first.duplicate)
        self.assertEqual(first.sha256, hashlib.sha256(content).hexdigest())
        self.assertEqual(first.byte_length, len(content))

        artifact_row = self.repository.get_artifact_metadata(
            tenant_id=self.tenant_id,
            case_id=self.case.case_id,
            artifact_id=first.artifact_id,
        )
        self.assertIsNotNone(artifact_row)
        with self.store.open_verified(
            artifact_row.storage_key,
            expected_sha256=first.sha256,
            expected_byte_length=first.byte_length,
        ) as stored:
            self.assertEqual(stored.read(), content)

        duplicate = self.service.upload_input(
            tenant_id=self.tenant_id,
            actor_id="layer-user",
            case_id=self.case.case_id,
            source=io.BytesIO(content),
            original_name="second.bin",
            media_type="application/octet-stream",
            idempotency_key="layer-upload-2",
        )
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.artifact_id, first.artifact_id)
        self.assertNotEqual(duplicate.input_id, first.input_id)

        replay = self.service.upload_input(
            tenant_id=self.tenant_id,
            actor_id="layer-user",
            case_id=self.case.case_id,
            source=io.BytesIO(content),
            original_name="renamed.bin",
            media_type="application/octet-stream",
            idempotency_key="layer-upload-1",
        )
        self.assertTrue(replay.idempotent_replay)
        self.assertEqual(replay.input_id, first.input_id)

        with self.assertRaises(IdempotencyConflictError):
            self.service.upload_input(
                tenant_id=self.tenant_id,
                actor_id="layer-user",
                case_id=self.case.case_id,
                source=io.BytesIO(b"different bytes"),
                original_name="different.bin",
                media_type="application/octet-stream",
                idempotency_key="layer-upload-1",
            )

        self.assertIsNone(
            self.repository.get_artifact_metadata(
                tenant_id=self.other_tenant_id,
                case_id=self.case.case_id,
                artifact_id=first.artifact_id,
            )
        )
        with self.assertRaises(ArtifactNotFoundError):
            self.service.open_verified_download(
                tenant_id=self.other_tenant_id,
                case_id=self.case.case_id,
                artifact_id=first.artifact_id,
            )

    def test_database_failure_after_storage_write_is_compensated(self):
        content = b"cleanup after metadata transaction failure"
        with patch.object(
            self.repository,
            "persist_new_artifact",
            side_effect=RuntimeError("synthetic database commit failure"),
        ):
            with self.assertRaisesRegex(RuntimeError, "synthetic database commit failure"):
                self.service.upload_input(
                    tenant_id=self.tenant_id,
                    actor_id="layer-user",
                    case_id=self.case.case_id,
                    source=io.BytesIO(content),
                    original_name="failed.bin",
                    media_type="application/octet-stream",
                )

        self.assertEqual(list(self.storage_adapter.iter_objects()), [])

    def test_storage_write_failure_leaves_no_object_or_database_metadata(self):
        content = b"storage write failure must not create database metadata"
        digest = hashlib.sha256(content).hexdigest()
        idempotency_key = f"storage-failure-{uuid4().hex}"

        with patch.object(
            self.storage_adapter,
            "put",
            side_effect=OSError("injected storage write failure"),
        ):
            with self.assertRaisesRegex(OSError, "injected storage write failure"):
                self.service.upload_input(
                    tenant_id=self.tenant_id,
                    actor_id="storage-failure-test",
                    case_id=self.case.case_id,
                    source=io.BytesIO(content),
                    original_name="storage-failure.bin",
                    media_type="application/octet-stream",
                    idempotency_key=idempotency_key,
                )

        self.assertEqual(
            list(self.storage_adapter.iter_objects()),
            [],
            "a failed storage write left an artifact object behind",
        )
        self.assertIsNone(
            self.repository.find_artifact_by_digest(
                tenant_id=self.tenant_id,
                case_id=self.case.case_id,
                sha256=digest,
            ),
            "artifact metadata was created even though storage failed",
        )
        self.assertIsNone(
            self.repository.find_by_idempotency_key(
                tenant_id=self.tenant_id,
                case_id=self.case.case_id,
                idempotency_key=idempotency_key,
            ),
            "input/idempotency metadata was created even though storage failed",
        )

    @unittest.skipUnless(
        ADMIN_DATABASE_URL,
        "CEE_ADMIN_DATABASE_URL is required to terminate a real MySQL connection",
    )
    def test_real_mysql_commit_disconnect_rolls_back_metadata_and_compensates_storage(self):
        content = b"real MySQL commit failure must not leave an orphaned artifact"
        idempotency_key = f"commit-failure-{uuid4().hex}"
        admin_engine = create_engine(ADMIN_DATABASE_URL, pool_pre_ping=True)
        killed_connections: list[int] = []
        flush_count = 0
        armed = True

        def terminate_transaction_connection_after_flush(
            session: Session, flush_context: object
        ) -> None:
            nonlocal armed, flush_count
            flush_count += 1
            # persist_new_artifact flushes input/artifact rows first, then the
            # input-artifact link. Kill only after the second flush, with every
            # transaction INSERT sent to MySQL but before Session.commit().
            if not armed or flush_count < 2:
                return
            armed = False
            transaction_connection = session.connection()
            connection_id = int(
                transaction_connection.exec_driver_sql(
                    "SELECT CONNECTION_ID()"
                ).scalar_one()
            )
            with admin_engine.connect() as administrator:
                administrator.exec_driver_sql(
                    f"KILL CONNECTION {connection_id}"
                )
            killed_connections.append(connection_id)

        event.listen(
            Session,
            "after_flush_postexec",
            terminate_transaction_connection_after_flush,
        )
        try:
            with self.assertRaises(DBAPIError):
                self.service.upload_input(
                    tenant_id=self.tenant_id,
                    actor_id="commit-failure-test",
                    case_id=self.case.case_id,
                    source=io.BytesIO(content),
                    original_name="commit-failure.bin",
                    media_type="application/octet-stream",
                    idempotency_key=idempotency_key,
                )
        finally:
            event.remove(
                Session,
                "after_flush_postexec",
                terminate_transaction_connection_after_flush,
            )
            admin_engine.dispose()

        self.assertGreaterEqual(flush_count, 2, "fault injection did not reach the final metadata/link flush")
        self.assertEqual(len(killed_connections), 1, "fault injection did not kill the transaction connection")
        self.assertIsNone(
            self.repository.find_artifact_by_digest(
                tenant_id=self.tenant_id,
                case_id=self.case.case_id,
                sha256=hashlib.sha256(content).hexdigest(),
            ),
            "artifact metadata survived a transaction whose connection was killed before COMMIT",
        )
        self.assertIsNone(
            self.repository.find_by_idempotency_key(
                tenant_id=self.tenant_id,
                case_id=self.case.case_id,
                idempotency_key=idempotency_key,
            ),
            "input/idempotency metadata survived the failed transaction",
        )
        self.assertEqual(
            list(self.storage_adapter.iter_objects()),
            [],
            "the file object was not compensated after the real MySQL commit failure",
        )

    def test_app_lifespan_invokes_shutdown_callback(self):
        callbacks = []
        app = create_app(
            session_factory=self.session_factory,
            storage=self.storage_adapter,
            context_provider=lambda: RequestContext(
                tenant_id=self.tenant_id,
                actor_id="lifecycle-test",
            ),
            orphan_reconcile_interval_seconds=3600,
            shutdown_callback=lambda: callbacks.append("disposed"),
        )
        with patch.object(ArtifactIntakeService, "reconcile_orphans", return_value=[]):
            with TestClient(app) as client:
                self.assertEqual(client.get("/health").status_code, 200)
        self.assertEqual(callbacks, ["disposed"])

    def test_orphan_reconciliation_removes_only_unreferenced_objects_older_than_grace(self):
        orphan_key = "tenants/orphan/cases/orphan/artifacts/abandoned.bin"
        self.storage_adapter.put(orphan_key, io.BytesIO(b"interrupted upload"))
        orphan_path = self.storage_adapter.root / orphan_key
        old_time = 1_700_000_000
        os.utime(orphan_path, (old_time, old_time))

        referenced = self.service.upload_input(
            tenant_id=self.tenant_id,
            actor_id="layer-user",
            case_id=self.case.case_id,
            source=io.BytesIO(b"valid artifact"),
            original_name="valid.bin",
            media_type="application/octet-stream",
        )
        removed = self.service.reconcile_orphans(grace_period_seconds=60)
        self.assertEqual(removed, [orphan_key])
        self.assertEqual(len(list(self.storage_adapter.iter_objects())), 1)
        self.assertEqual(
            self.repository.get_artifact_metadata(
                tenant_id=self.tenant_id,
                case_id=self.case.case_id,
                artifact_id=referenced.artifact_id,
            ).artifact_sha256,
            referenced.sha256,
        )


if __name__ == "__main__":
    unittest.main()
