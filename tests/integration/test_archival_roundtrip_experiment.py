"""Experiment-only archive round-trip checks.

These tests exercise the existing MySQL metadata schema and a temporary local
filesystem on the GitHub Actions runner. They do not implement a production
storage adapter, HTTP endpoint, or durable archive.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from cee.persistence.database import build_engine
from cee.persistence.models import (
    ArtifactRow,
    CaseInputRow,
    CaseRow,
    InputArtifactRow,
    TenantRow,
)


DATABASE_URL = os.environ.get("CEE_DATABASE_URL")
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)


@unittest.skipUnless(DATABASE_URL, "CEE_DATABASE_URL is required for MySQL integration tests")
class ArchivalRoundTripExperimentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = build_engine(DATABASE_URL)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def _register_case_and_input(self):
        suffix = uuid4().hex
        tenant_id = f"tenant-{suffix}"
        case_id = f"case-{suffix}"
        input_id = f"input-{suffix}"

        with Session(self.engine) as session, session.begin():
            session.add(TenantRow(
                tenant_id=tenant_id,
                name="CEE archival experiment",
                created_at=NOW,
            ))
            session.flush()
            session.add(CaseRow(
                case_id=case_id,
                tenant_id=tenant_id,
                created_by="archive-experiment",
                title="Temporary archive round-trip",
                profile_id="research.claim_source_review",
                profile_version="0.1",
                state="draft",
                created_at=NOW,
            ))
            session.flush()
            session.add(CaseInputRow(
                input_id=input_id,
                tenant_id=tenant_id,
                case_id=case_id,
                submitted_by="archive-experiment",
                kind="file",
                submitted_at=NOW,
                original_name="synthetic-evidence.txt",
                declared_media_type="text/plain",
                idempotency_key=f"archive-experiment:{suffix}",
                state="registered",
            ))

        return tenant_id, case_id, input_id

    def test_five_step_archive_registration_storage_metadata_link_and_retrieval(self):
        # Step 1: a case and its submitted input are registered in MySQL.
        tenant_id, case_id, input_id = self._register_case_and_input()

        # Synthetic content only; no user document or external source is used.
        original_bytes = (
            b"CEE archival experiment\n"
            b"Claim: the recorded sample contains 42 units.\n"
            b"Source: synthetic test fixture.\n"
        )
        expected_digest = hashlib.sha256(original_bytes).hexdigest()
        artifact_id = f"artifact-{uuid4().hex}"
        storage_key = f"{case_id}/{artifact_id}.txt"

        # Step 2: bytes are written only to the runner's temporary filesystem.
        with tempfile.TemporaryDirectory(prefix="cee-archive-experiment-") as temp_dir:
            storage_path = Path(temp_dir) / storage_key
            storage_path.parent.mkdir(parents=True, exist_ok=True)
            storage_path.write_bytes(original_bytes)

            # Step 3: metadata is persisted in the existing artifacts table.
            with Session(self.engine) as session, session.begin():
                session.add(ArtifactRow(
                    artifact_id=artifact_id,
                    tenant_id=tenant_id,
                    case_id=case_id,
                    artifact_sha256=expected_digest,
                    storage_key=storage_key,
                    artifact_kind="original_input",
                    media_type="text/plain",
                    byte_length=len(original_bytes),
                    source_uri=None,
                    source_locator={"capture": "synthetic-ci-fixture"},
                    parent_artifact_id=None,
                    created_at=NOW,
                ))
                session.flush()

                # Step 4: the submitted input is linked to the stored artifact.
                session.add(InputArtifactRow(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    input_id=input_id,
                    artifact_id=artifact_id,
                    relation_kind="original_input",
                    linked_at=NOW,
                ))

            # Step 5: read metadata and retrieve bytes via the recorded key.
            with Session(self.engine) as session:
                artifact = session.execute(
                    select(ArtifactRow).where(
                        ArtifactRow.tenant_id == tenant_id,
                        ArtifactRow.case_id == case_id,
                        ArtifactRow.artifact_id == artifact_id,
                    )
                ).scalar_one()
                input_link = session.execute(
                    select(InputArtifactRow).where(
                        InputArtifactRow.tenant_id == tenant_id,
                        InputArtifactRow.case_id == case_id,
                        InputArtifactRow.input_id == input_id,
                        InputArtifactRow.artifact_id == artifact_id,
                    )
                ).scalar_one()

            retrieved_bytes = (Path(temp_dir) / artifact.storage_key).read_bytes()
            self.assertEqual(artifact.byte_length, len(original_bytes))
            self.assertEqual(artifact.artifact_sha256, expected_digest)
            self.assertEqual(input_link.relation_kind, "original_input")
            self.assertEqual(retrieved_bytes, original_bytes)
            self.assertEqual(len(retrieved_bytes), artifact.byte_length)
            self.assertEqual(hashlib.sha256(retrieved_bytes).hexdigest(), artifact.artifact_sha256)

        # The runner-local copy is deliberately removed when the temporary
        # directory closes; the database metadata is not a durable file archive.
        self.assertFalse(storage_path.exists())

    def test_digest_check_detects_bytes_changed_after_capture(self):
        captured_bytes = b"synthetic source text at capture time"
        captured_digest = hashlib.sha256(captured_bytes).hexdigest()

        with tempfile.TemporaryDirectory(prefix="cee-archive-tamper-") as temp_dir:
            stored_path = Path(temp_dir) / "captured-source.txt"
            stored_path.write_bytes(captured_bytes)
            stored_path.write_bytes(b"synthetic source text altered after capture")

            retrieved_digest = hashlib.sha256(stored_path.read_bytes()).hexdigest()
            self.assertNotEqual(retrieved_digest, captured_digest)

    def test_identical_meaning_with_different_bytes_has_different_digest(self):
        # Different line-ending encodings express the same visible text but
        # are different byte sequences. A file digest is not semantic matching.
        unix_bytes = b"Invoice 42\nStatus: paid\n"
        windows_bytes = b"Invoice 42\r\nStatus: paid\r\n"

        normalized_unix = unix_bytes.decode("utf-8").replace("\r\n", "\n")
        normalized_windows = windows_bytes.decode("utf-8").replace("\r\n", "\n")

        self.assertEqual(normalized_unix, normalized_windows)
        self.assertNotEqual(
            hashlib.sha256(unix_bytes).hexdigest(),
            hashlib.sha256(windows_bytes).hexdigest(),
        )


if __name__ == "__main__":
    unittest.main()
