from __future__ import annotations

import unittest
from datetime import datetime

from cee.schema import (
    NormalizedSignal,
    QuantityThreshold,
    ReviewState,
    SchemaValidationError,
    canonical_bytes,
    parse_timestamp,
)
from helpers import BASE, make_commitment, make_evidence


class SchemaTests(unittest.TestCase):
    def test_commitment_is_sealed_and_digest_verified(self):
        from cee.schema import commitment_digest, validate_commitment
        c = make_commitment()
        validate_commitment(c)
        self.assertEqual(c.content_sha256, commitment_digest(c))

    def test_naive_timestamp_rejected(self):
        with self.assertRaises(SchemaValidationError):
            parse_timestamp(datetime(2026, 1, 1), "as_of")

    def test_binary_float_rejected_from_canonical_payload(self):
        with self.assertRaises(SchemaValidationError):
            canonical_bytes({"quantity": 1.5})

    def test_quantity_threshold_requires_positive_integer(self):
        with self.assertRaises(SchemaValidationError):
            QuantityThreshold(
                target_quantity=0,
                unit_code="unit:item",
                scope_id="scope:site-a",
                interval_start=BASE,
                interval_end=BASE.replace(year=2027),
            )
        with self.assertRaises(SchemaValidationError):
            QuantityThreshold(
                target_quantity=True,
                unit_code="unit:item",
                scope_id="scope:site-a",
                interval_start=BASE,
                interval_end=BASE.replace(year=2027),
            )


    def test_domain_metadata_is_deeply_immutable(self):
        commitment = make_commitment()
        with self.assertRaises(TypeError):
            commitment.source_locator["page"] = 9
        evidence = make_evidence("ev-immutable")
        with self.assertRaises(TypeError):
            evidence.locator["line"] = 9
        signal = NormalizedSignal(
            signal_id="sig-immutable",
            signal_type="execution_started",
            commitment_version_id="c0v-demo-001",
            evidence_ids=[evidence.evidence_id],
            event_at=BASE,
            recorded_at=BASE,
            review_state=ReviewState.ADMITTED,
            payload={"execution_event_key": "start:1", "unit_code": "unit:item", "scope_id": "scope:site-a", "nested": {"x": 1}},
            review_decision_id="decision:immutable",
        )
        with self.assertRaises(TypeError):
            signal.payload["nested"]["x"] = 2
        self.assertEqual(signal.evidence_ids, (evidence.evidence_id,))

    def test_signal_cannot_be_recorded_before_event_time(self):
        ev = make_evidence("ev-premature-signal")
        with self.assertRaises(SchemaValidationError):
            NormalizedSignal(
                signal_id="sig-premature",
                signal_type="execution_started",
                commitment_version_id="c0v-demo-001",
                evidence_ids=(ev.evidence_id,),
                event_at=BASE.replace(day=3),
                recorded_at=BASE,
                review_state=ReviewState.ADMITTED,
                payload={"execution_event_key": "start:1", "unit_code": "unit:item", "scope_id": "scope:site-a"},
                review_decision_id="decision:premature",
            )

    def test_non_pending_signal_requires_review_decision_reference(self):
        ev = make_evidence("ev-no-review-id")
        with self.assertRaises(SchemaValidationError):
            NormalizedSignal(
                signal_id="sig-no-review-id",
                signal_type="execution_started",
                commitment_version_id="c0v-demo-001",
                evidence_ids=(ev.evidence_id,),
                event_at=BASE,
                recorded_at=BASE,
                review_state=ReviewState.ADMITTED,
                payload={"execution_event_key": "start:1", "unit_code": "unit:item", "scope_id": "scope:site-a"},
            )

    def test_complete_coverage_cannot_hide_known_gaps(self):
        from cee.schema import EvidenceCoverageContract
        with self.assertRaises(SchemaValidationError):
            EvidenceCoverageContract(
                coverage_contract_id="coverage:gap",
                commitment_version_id="c0v-demo-001",
                scope_id="scope:site-a",
                interval_start=BASE,
                interval_end=BASE.replace(year=2027),
                source_ids=("source:one",),
                expected_record_classes=("delivery_record",),
                complete=True,
                completeness_assertion="All expected records are present except the known gap.",
                source_owner_attestation_id="attestation:owner",
                reviewer_approval_id="review:coverage",
                data_watermark=BASE,
                recorded_at=BASE,
                review_state=ReviewState.ADMITTED,
                known_gaps=("Outage on one date",),
            )


    def test_coverage_watermark_cannot_exceed_its_recorded_time(self):
        from cee.schema import EvidenceCoverageContract
        with self.assertRaises(SchemaValidationError):
            EvidenceCoverageContract(
                coverage_contract_id="coverage:future-watermark",
                commitment_version_id="c0v-demo-001",
                scope_id="scope:site-a",
                interval_start=BASE,
                interval_end=BASE.replace(year=2027),
                source_ids=("source:one",),
                expected_record_classes=("delivery_record",),
                complete=True,
                completeness_assertion="Records are complete through the watermark.",
                source_owner_attestation_id="attestation:owner",
                reviewer_approval_id="review:coverage",
                data_watermark=BASE.replace(day=5),
                recorded_at=BASE,
                review_state=ReviewState.ADMITTED,
            )

    def test_unknown_signal_type_must_be_quarantined(self):
        ev = make_evidence("ev-x")
        from cee.schema import validate_signal
        with self.assertRaises(SchemaValidationError):
            signal = NormalizedSignal(
                signal_id="sig-unknown-admitted",
                signal_type="execution_magic",
                commitment_version_id="c0v-demo-001",
                evidence_ids=(ev.evidence_id,),
                event_at=BASE,
                recorded_at=BASE,
                review_state=ReviewState.ADMITTED,
                payload={},
                review_decision_id="decision:unknown-admitted",
            )
            validate_signal(signal)
        quarantined = NormalizedSignal(
            signal_id="sig-unknown-quarantined",
            signal_type="execution_magic",
            commitment_version_id="c0v-demo-001",
            evidence_ids=(ev.evidence_id,),
            event_at=BASE,
            recorded_at=BASE,
            review_state=ReviewState.QUARANTINED,
            payload={},
            review_decision_id="decision:unknown-quarantined",
        )
        validate_signal(quarantined)


if __name__ == "__main__":
    unittest.main()
