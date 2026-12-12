"""Experiment-only checks for the five requested archive requirements.

The tests use a real temporary file and MySQL metadata on the GitHub runner.
The repository still has no production upload/download API or storage service.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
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

    def _register_case(self, *, tenant_label="archive-experiment"):
        suffix = uuid4().hex
        tenant_id = f"tenant-{suffix}"
        case_id = f"case-{suffix}"
        with Session(self.engine) as session, session.begin():
            session.add(TenantRow(
                tenant_id=tenant_id,
                name=tenant_label,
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
        return tenant_id, case_id

    def _register_input(self, tenant_id, case_id, *, original_name="evidence.txt"):
        suffix = uuid4().hex
        input_id = f"input-{suffix}"
        with Session(self.engine) as session, session.begin():
            session.add(CaseInputRow(
                input_id=input_id,
                tenant_id=tenant_id,
                case_id=case_id,
                submitted_by="archive-experiment",
                kind="file",
                submitted_at=NOW,
                original_name=original_name,
                declared_media_type="text/plain",
                idempotency_key=f"archive-experiment:{suffix}",
                state="registered",
            ))
        return input_id

    def _write_artifact_metadata(
        self, *, tenant_id, case_id, artifact_id, storage_key, file_bytes
    ):
        with Session(self.engine) as session, session.begin():
            session.add(ArtifactRow(
                artifact_id=artifact_id,
                tenant_id=tenant_id,
                case_id=case_id,
                artifact_sha256=hashlib.sha256(file_bytes).hexdigest(),
                storage_key=storage_key,
                artifact_kind="original_input",
                media_type="text/plain",
                byte_length=len(file_bytes),
                source_uri=None,
                source_locator={"capture": "temporary-github-runner"},
                parent_artifact_id=None,
                created_at=NOW,
            ))

    def test_01_real_file_capture_hash_metadata_and_exact_retrieval(self):
        # 1. Register a real file submission against a case.
        tenant_id, case_id = self._register_case()
        input_id = self._register_input(
            tenant_id, case_id, original_name="evidence-from-submitter.txt"
        )

        with tempfile.TemporaryDirectory(prefix="cee-upload-source-") as source_dir, \
             tempfile.TemporaryDirectory(prefix="cee-archive-storage-") as storage_dir:
            incoming_file = Path(source_dir) / "evidence-from-submitter.txt"
            incoming_file.write_text(
                "Supplier statement\nInvoice: INV-2026-0042\nAmount: 420.00\n",
                encoding="utf-8",
            )
            self.assertTrue(incoming_file.is_file())

            # Read the actual source file and copy its bytes into a separate
            # temporary storage location, representing the upload/save step.
            original_bytes = incoming_file.read_bytes()
            artifact_id = f"artifact-{uuid4().hex}"
            storage_key = f"{case_id}/{artifact_id}.txt"
            stored_file = Path(storage_dir) / storage_key
            stored_file.parent.mkdir(parents=True, exist_ok=True)
            stored_file.write_bytes(original_bytes)

            # 2. Persist SHA-256 and file metadata in MySQL.
            self._write_artifact_metadata(
                tenant_id=tenant_id,
                case_id=case_id,
                artifact_id=artifact_id,
                storage_key=storage_key,
                file_bytes=original_bytes,
            )

            # Link the registered input to the persisted artifact metadata.
            with Session(self.engine) as session, session.begin():
                session.add(InputArtifactRow(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    input_id=input_id,
                    artifact_id=artifact_id,
                    relation_kind="original_input",
                    linked_at=NOW,
                ))

            # 3. Retrieve by the database storage key and verify byte identity.
            with Session(self.engine) as session:
                artifact = session.execute(
                    select(ArtifactRow).where(
                        ArtifactRow.tenant_id == tenant_id,
                        ArtifactRow.case_id == case_id,
                        ArtifactRow.artifact_id == artifact_id,
                    )
                ).scalar_one()

            retrieved_bytes = (Path(storage_dir) / artifact.storage_key).read_bytes()
            self.assertEqual(retrieved_bytes, original_bytes)
            self.assertEqual(artifact.byte_length, len(retrieved_bytes))
            self.assertEqual(
                hashlib.sha256(retrieved_bytes).hexdigest(),
                artifact.artifact_sha256,
            )

        # Temporary file content is not retained after the experiment.
        self.assertFalse(stored_file.exists())

    def test_04_other_tenant_cannot_link_an_artifact_to_its_case(self):
        tenant_a, case_a = self._register_case(tenant_label="Tenant A")
        input_a = self._register_input(tenant_a, case_a)
        tenant_b, case_b = self._register_case(tenant_label="Tenant B")
        input_b = self._register_input(tenant_b, case_b)

        artifact_id = f"artifact-{uuid4().hex}"
        file_bytes = b"tenant A private source file"
        with tempfile.TemporaryDirectory(prefix="cee-tenant-isolation-") as temp_dir:
            stored_file = Path(temp_dir) / "tenant-a-private.txt"
            stored_file.write_bytes(file_bytes)
            self._write_artifact_metadata(
                tenant_id=tenant_a,
                case_id=case_a,
                artifact_id=artifact_id,
                storage_key=stored_file.name,
                file_bytes=file_bytes,
            )

            # A Tenant B input cannot establish a relationship to Tenant A's
            # artifact: the composite tenant/case/artifact foreign key rejects it.
            with self.assertRaises(IntegrityError):
                with Session(self.engine) as session, session.begin():
                    session.add(InputArtifactRow(
                        tenant_id=tenant_b,
                        case_id=case_b,
                        input_id=input_b,
                        artifact_id=artifact_id,
                        relation_kind="original_input",
                        linked_at=NOW,
                    ))

            # A tenant-scoped artifact lookup also returns no row for Tenant B.
            with Session(self.engine) as session:
                foreign_lookup = session.execute(
                    select(ArtifactRow).where(
                        ArtifactRow.tenant_id == tenant_b,
                        ArtifactRow.case_id == case_b,
                        ArtifactRow.artifact_id == artifact_id,
                    )
                ).scalar_one_or_none()
            self.assertIsNone(foreign_lookup)

            # Positive control: Tenant A can still retrieve its own artifact.
            with Session(self.engine) as session:
                own_lookup = session.execute(
                    select(ArtifactRow).where(
                        ArtifactRow.tenant_id == tenant_a,
                        ArtifactRow.case_id == case_a,
                        ArtifactRow.artifact_id == artifact_id,
                    )
                ).scalar_one()
            self.assertEqual(own_lookup.artifact_id, artifact_id)

        # Scope note: this proves database relationship isolation and scoped
        # lookup behavior, not API authorization. No application API exists yet.

    def test_05_duplicate_upload_reuses_one_artifact_but_keeps_both_inputs(self):
        tenant_id, case_id = self._register_case()
        first_input_id = self._register_input(
            tenant_id, case_id, original_name="first-copy.txt"
        )
        second_input_id = self._register_input(
            tenant_id, case_id, original_name="second-copy.txt"
        )

        file_bytes = b"same file bytes submitted twice"
        digest = hashlib.sha256(file_bytes).hexdigest()
        artifact_id = f"artifact-{uuid4().hex}"

        with tempfile.TemporaryDirectory(prefix="cee-dedup-") as temp_dir:
            stored_file = Path(temp_dir) / "single-stored-copy.txt"
            stored_file.write_bytes(file_bytes)
            self._write_artifact_metadata(
                tenant_id=tenant_id,
                case_id=case_id,
                artifact_id=artifact_id,
                storage_key=stored_file.name,
                file_bytes=file_bytes,
            )

            # A second artifact row for the same bytes in the same case is
            # rejected by the existing unique (tenant, case, SHA-256) key.
            duplicate_row = ArtifactRow(
                artifact_id=f"artifact-{uuid4().hex}",
                tenant_id=tenant_id,
                case_id=case_id,
                artifact_sha256=digest,
                storage_key="must-not-be-written-twice.txt",
                artifact_kind="original_input",
                media_type="text/plain",
                byte_length=len(file_bytes),
                created_at=NOW,
            )
            with self.assertRaises(IntegrityError):
                with Session(self.engine) as session, session.begin():
                    session.add(duplicate_row)
                    session.flush()

            # Preserve both submission records by linking the second input
            # to the already stored artifact, rather than writing another copy.
            with Session(self.engine) as session, session.begin():
                session.add_all([
                    InputArtifactRow(
                        tenant_id=tenant_id,
                        case_id=case_id,
                        input_id=first_input_id,
                        artifact_id=artifact_id,
                        relation_kind="original_input",
                        linked_at=NOW,
                    ),
                    InputArtifactRow(
                        tenant_id=tenant_id,
                        case_id=case_id,
                        input_id=second_input_id,
                        artifact_id=artifact_id,
                        relation_kind="duplicate_of_existing",
                        linked_at=NOW,
                    ),
                ])

            with Session(self.engine) as session:
                artifact_count = session.scalar(
                    select(func.count()).select_from(ArtifactRow).where(
                        ArtifactRow.tenant_id == tenant_id,
                        ArtifactRow.case_id == case_id,
                        ArtifactRow.artifact_sha256 == digest,
                    )
                )
                links = session.execute(
                    select(InputArtifactRow).where(
                        InputArtifactRow.tenant_id == tenant_id,
                        InputArtifactRow.case_id == case_id,
                        InputArtifactRow.artifact_id == artifact_id,
                    )
                ).scalars().all()

            self.assertEqual(artifact_count, 1)
            self.assertEqual({link.input_id for link in links}, {
                first_input_id, second_input_id
            })
            self.assertEqual(
                (Path(temp_dir) / "single-stored-copy.txt").read_bytes(),
                file_bytes,
            )

    def test_digest_check_detects_bytes_changed_after_capture(self):
        captured_bytes = b"source text at capture time"
        captured_digest = hashlib.sha256(captured_bytes).hexdigest()
        with tempfile.TemporaryDirectory(prefix="cee-archive-tamper-") as temp_dir:
            stored_path = Path(temp_dir) / "captured-source.txt"
            stored_path.write_bytes(captured_bytes)
            stored_path.write_bytes(b"source text altered after capture")
            retrieved_digest = hashlib.sha256(stored_path.read_bytes()).hexdigest()
            self.assertNotEqual(retrieved_digest, captured_digest)

    def test_identical_text_with_different_line_endings_has_different_digest(self):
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
