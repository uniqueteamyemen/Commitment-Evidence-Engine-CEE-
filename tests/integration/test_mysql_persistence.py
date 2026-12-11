from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from cee.persistence.database import build_engine
from cee.persistence.models import (
    ArtifactRow,
    AssessmentResultRow,
    CaseInputRow,
    CaseRow,
    EvidenceRecordRow,
    RunManifestRow,
    SourceObservationRow,
    TenantRow,
)


DATABASE_URL = os.environ.get("CEE_DATABASE_URL")
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)


@unittest.skipUnless(DATABASE_URL, "CEE_DATABASE_URL is required for MySQL integration tests")
class MySQLPersistenceIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = build_engine(DATABASE_URL)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def _create_case(self):
        suffix = uuid4().hex
        tenant_id = f"tenant-{suffix}"
        case_id = f"case-{suffix}"
        with Session(self.engine) as session, session.begin():
            session.add(TenantRow(tenant_id=tenant_id, name="Integration Tenant", created_at=NOW))
            session.flush()
            session.add(
                CaseRow(
                    case_id=case_id,
                    tenant_id=tenant_id,
                    created_by="user-test",
                    title="Persistence integration",
                    profile_id="commitment.quantity_threshold",
                    profile_version="0.1",
                    state="draft",
                    created_at=NOW,
                )
            )
        return tenant_id, case_id

    def _create_input(self, tenant_id, case_id, *, suffix=None, idem=None):
        suffix = suffix or uuid4().hex
        input_id = f"input-{suffix}"
        row = CaseInputRow(
            input_id=input_id,
            tenant_id=tenant_id,
            case_id=case_id,
            submitted_by="user-test",
            kind="file",
            submitted_at=NOW,
            original_name="evidence.pdf",
            declared_media_type="application/pdf",
            idempotency_key=idem,
            state="registered",
        )
        with Session(self.engine) as session, session.begin():
            session.add(row)
        return input_id

    def test_migration_creates_all_platform_tables(self):
        names = set(inspect(self.engine).get_table_names())
        required = {
            "tenants",
            "cases",
            "case_inputs",
            "pipeline_jobs",
            "artifacts",
            "input_artifacts",
            "source_observations",
            "evidence_records",
            "review_events",
            "run_manifests",
            "assessment_results",
            "alembic_version",
        }
        self.assertTrue(required.issubset(names), required - names)

    def test_cross_tenant_case_input_link_is_rejected_by_database(self):
        tenant_a, case_a = self._create_case()
        with Session(self.engine) as session, session.begin():
            tenant_b = f"tenant-{uuid4().hex}"
            session.add(TenantRow(tenant_id=tenant_b, name="Other tenant", created_at=NOW))

        with self.assertRaises(IntegrityError):
            with Session(self.engine) as session, session.begin():
                session.add(
                    CaseInputRow(
                        input_id=f"input-{uuid4().hex}",
                        tenant_id=tenant_b,
                        case_id=case_a,
                        submitted_by="user-test",
                        kind="file",
                        submitted_at=NOW,
                        original_name="foreign.pdf",
                        state="registered",
                    )
                )

    def test_datetime_round_trip_is_normalized_to_utc(self):
        tenant_id, case_id = self._create_case()
        with Session(self.engine) as session:
            stored = session.execute(
                select(CaseRow).where(
                    CaseRow.tenant_id == tenant_id,
                    CaseRow.case_id == case_id,
                )
            ).scalar_one()
        self.assertEqual(stored.created_at.utcoffset(), timedelta(0))
        self.assertEqual(stored.created_at, NOW)

    def test_input_idempotency_is_enforced_per_case(self):
        tenant_id, case_id = self._create_case()
        key = f"upload:{uuid4().hex}"
        self._create_input(tenant_id, case_id, idem=key)
        with self.assertRaises(IntegrityError):
            self._create_input(tenant_id, case_id, idem=key)

    def test_duplicate_artifact_digest_is_rejected_within_case(self):
        tenant_id, case_id = self._create_case()
        digest = "a" * 64
        first = ArtifactRow(
            artifact_id=f"artifact-{uuid4().hex}",
            tenant_id=tenant_id,
            case_id=case_id,
            artifact_sha256=digest,
            storage_key=f"cases/{case_id}/original/a.pdf",
            artifact_kind="original",
            media_type="application/pdf",
            byte_length=100,
            created_at=NOW,
        )
        second = ArtifactRow(
            artifact_id=f"artifact-{uuid4().hex}",
            tenant_id=tenant_id,
            case_id=case_id,
            artifact_sha256=digest,
            storage_key=f"cases/{case_id}/original/b.pdf",
            artifact_kind="original",
            media_type="application/pdf",
            byte_length=100,
            created_at=NOW,
        )
        with Session(self.engine) as session, session.begin():
            session.add(first)
        with self.assertRaises(IntegrityError):
            with Session(self.engine) as session, session.begin():
                session.add(second)

    def test_evidence_requires_artifact_and_source_from_same_case(self):
        tenant_id, case_id = self._create_case()
        input_id = self._create_input(tenant_id, case_id)
        artifact_id = f"artifact-{uuid4().hex}"
        source_id = f"source-{uuid4().hex}"
        evidence_id = f"evidence-{uuid4().hex}"

        with Session(self.engine) as session, session.begin():
            session.add(
                ArtifactRow(
                    artifact_id=artifact_id,
                    tenant_id=tenant_id,
                    case_id=case_id,
                    artifact_sha256="b" * 64,
                    storage_key=f"cases/{case_id}/original/source.pdf",
                    artifact_kind="original",
                    media_type="application/pdf",
                    byte_length=200,
                    created_at=NOW,
                )
            )
            session.add(
                SourceObservationRow(
                    source_id=source_id,
                    tenant_id=tenant_id,
                    case_id=case_id,
                    input_id=input_id,
                    source_kind="file",
                    outcome="source_valid",
                    checked_at=NOW,
                    record_count=1,
                    extracted_char_count=500,
                    observation_json={"method": "upload"},
                    created_at=NOW,
                )
            )
        with Session(self.engine) as session, session.begin():
            session.add(
                EvidenceRecordRow(
                    evidence_id=evidence_id,
                    tenant_id=tenant_id,
                    case_id=case_id,
                    artifact_id=artifact_id,
                    source_id=source_id,
                    evidence_kind="document",
                    locator_json={"kind": "page", "page": 1},
                    provenance_json={"input_id": input_id},
                    review_state="pending",
                    recorded_at=NOW,
                )
            )

        with Session(self.engine) as session:
            stored = session.execute(
                select(EvidenceRecordRow).where(EvidenceRecordRow.evidence_id == evidence_id)
            ).scalar_one()
        self.assertEqual(stored.artifact_id, artifact_id)
        self.assertEqual(stored.source_id, source_id)

    def test_assessment_result_must_reference_manifest_in_same_case(self):
        tenant_id, case_id = self._create_case()
        run_id = f"run-{uuid4().hex}"
        with Session(self.engine) as session, session.begin():
            session.add(
                RunManifestRow(
                    run_id=run_id,
                    tenant_id=tenant_id,
                    case_id=case_id,
                    profile_id="commitment.quantity_threshold",
                    profile_version="0.1",
                    ruleset_version="judge/0.1",
                    as_of=NOW,
                    software_commit_sha="0123456789abcdef0123456789abcdef01234567",
                    manifest_sha256="c" * 64,
                    payload_json={"run_id": run_id},
                    created_at=NOW,
                )
            )
            session.flush()
            session.add(
                AssessmentResultRow(
                    result_id=f"result-{uuid4().hex}",
                    tenant_id=tenant_id,
                    case_id=case_id,
                    run_id=run_id,
                    profile_result_code="FULFILLED",
                    output_sha256="d" * 64,
                    output_json={"primary_status": "FULFILLED"},
                    created_at=NOW,
                )
            )


if __name__ == "__main__":
    unittest.main()
