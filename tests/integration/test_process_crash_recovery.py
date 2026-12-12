from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient

from cee.api import RequestContext, create_app
from cee.artifacts.repository import ArtifactRepository
from cee.persistence.database import build_engine, build_session_factory
from cee.storage import LocalFilesystemArtifactStorage


DATABASE_URL = os.environ.get("CEE_DATABASE_URL")
INTERRUPTED_BYTES = b"process interrupted before MySQL metadata commit"


@unittest.skipUnless(DATABASE_URL, "CEE_DATABASE_URL is required for crash-recovery tests")
class ArtifactProcessCrashRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tenant_id = f"tenant-{uuid4().hex}"
        self.actor_id = f"crash-test-{uuid4().hex}"
        self.engine = build_engine(DATABASE_URL)
        self.session_factory = build_session_factory(self.engine)
        self.repository = ArtifactRepository(self.session_factory)
        self.repository.ensure_tenant(self.tenant_id, "CEE interrupted-upload test tenant")
        self.case = self.repository.create_case(
            tenant_id=self.tenant_id,
            actor_id=self.actor_id,
            title="Interrupted artifact write",
            profile_id="shared.file_intake",
            profile_version="0.1",
            case_id=f"case-{uuid4().hex}",
        )
        self.storage_root = (
            Path.cwd() / ".cee-test-artifacts" / f"crash-{uuid4().hex}"
        )
        self.storage_root.mkdir(parents=True, exist_ok=False)

    def tearDown(self):
        self.engine.dispose()
        shutil.rmtree(self.storage_root, ignore_errors=True)

    def test_hard_process_exit_after_store_write_is_reconciled_on_app_restart(self):
        root = Path(__file__).resolve().parents[2]
        helper = Path(__file__).with_name("crash_during_intake.py")
        environment = os.environ.copy()
        environment.update(
            {
                "CEE_DATABASE_URL": DATABASE_URL,
                "CEE_RESTART_TENANT_ID": self.tenant_id,
                "CEE_RESTART_ACTOR_ID": self.actor_id,
                "CEE_RESTART_CASE_ID": self.case.case_id,
                "CEE_ARTIFACT_ROOT": str(self.storage_root),
                "PYTHONPATH": os.pathsep.join(
                    [str(root / "src"), environment.get("PYTHONPATH", "")]
                ),
            }
        )
        interrupted = subprocess.run(
            [sys.executable, str(helper)],
            cwd=root,
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(
            interrupted.returncode,
            73,
            f"fault-injection process did not exit at the intended boundary:\n"
            f"stdout={interrupted.stdout}\nstderr={interrupted.stderr}",
        )

        storage_adapter = LocalFilesystemArtifactStorage(self.storage_root)
        orphaned_objects = list(storage_adapter.iter_objects())
        self.assertEqual(len(orphaned_objects), 1)
        orphaned_path = storage_adapter.root / orphaned_objects[0].key
        self.assertTrue(orphaned_path.exists())

        # A newly constructed API application, using the same MySQL database
        # and durable artifact root, executes its startup reconciliation first.
        app = create_app(
            session_factory=self.session_factory,
            storage=storage_adapter,
            context_provider=lambda: RequestContext(
                tenant_id=self.tenant_id,
                actor_id=self.actor_id,
            ),
            orphan_grace_period_seconds=300,
        )
        with TestClient(app) as client:
            self.assertEqual(client.get("/health").status_code, 200)

        self.assertFalse(orphaned_path.exists())
        self.assertIsNone(
            self.repository.find_artifact_by_digest(
                tenant_id=self.tenant_id,
                case_id=self.case.case_id,
                sha256=hashlib.sha256(INTERRUPTED_BYTES).hexdigest(),
            )
        )


if __name__ == "__main__":
    unittest.main()
