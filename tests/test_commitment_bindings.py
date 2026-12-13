from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from cee.profiles.commitment_bindings import build_commitment_signals
from cee.schema import EvidenceRecord, ReviewState


UTC = timezone.utc
T0 = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)


def evidence(review_state=ReviewState.ADMITTED, decision_id="review-1"):
    return EvidenceRecord(
        evidence_id="evidence-1",
        source_id="source-1",
        artifact_sha256="a" * 64,
        media_type="application/json",
        locator={"segment_id": "segment-1", "locator_type": "json_path", "locator": {"json_path": "$"}},
        recorded_at=T0 + timedelta(minutes=1),
        captured_at=T0,
        review_state=review_state,
        decision_id=decision_id if review_state != ReviewState.PENDING else None,
    )


def event_normalization(**overrides):
    normalized = {
        "event_type": "execution_progressed",
        "occurred_at": "2026-12-12T10:00:00Z",
        "attributes": {
            "execution_event_key": "shipment-1",
            "quantity": 420,
            "unit_code": "boxes",
            "scope_id": "site-aden",
        },
    }
    normalized.update(overrides)
    return SimpleNamespace(
        normalization_id="norm-1",
        evidence_id="evidence-1",
        value_type="event",
        normalizer_id="cee.event",
        normalizer_version="1.0.0",
        normalized_value_json=normalized,
        output_sha256="b" * 64,
        created_at=T0 + timedelta(minutes=2),
    )


class CommitmentSignalBindingTests(unittest.TestCase):
    def test_event_normalization_becomes_a_signal_linked_to_accepted_evidence(self):
        signal = build_commitment_signals(
            commitment_version_id="commitment-v1",
            normalization_rows=[event_normalization()],
            evidence_by_id={"evidence-1": evidence()},
            evidence_available_at={"evidence-1": T0 + timedelta(minutes=3)},
        )[0]

        self.assertEqual(signal.signal_type, "execution_progressed")
        self.assertEqual(signal.commitment_version_id, "commitment-v1")
        self.assertEqual(signal.evidence_ids, ("evidence-1",))
        self.assertEqual(signal.review_state, ReviewState.ADMITTED)
        self.assertEqual(signal.review_decision_id, "review-1")
        self.assertEqual(signal.payload["quantity"], 420)
        self.assertEqual(signal.payload["unit_code"], "boxes")
        self.assertEqual(signal.recorded_at, T0 + timedelta(minutes=3))
        self.assertEqual(signal.normalizer_version, "1.0.0")

    def test_pending_evidence_produces_a_pending_signal_not_an_admitted_one(self):
        signal = build_commitment_signals(
            commitment_version_id="commitment-v1",
            normalization_rows=[event_normalization()],
            evidence_by_id={"evidence-1": evidence(ReviewState.PENDING)},
            evidence_available_at={"evidence-1": T0 + timedelta(minutes=1)},
        )[0]
        self.assertEqual(signal.review_state, ReviewState.PENDING)
        self.assertIsNone(signal.review_decision_id)

    def test_future_event_is_rejected_instead_of_looked_ahead(self):
        row = event_normalization(occurred_at="2026-12-12T12:00:00Z")
        with self.assertRaisesRegex(ValueError, "no-lookahead"):
            build_commitment_signals(
                commitment_version_id="commitment-v1",
                normalization_rows=[row],
                evidence_by_id={"evidence-1": evidence()},
                evidence_available_at={"evidence-1": T0 + timedelta(minutes=3)},
            )

    def test_unknown_event_type_is_not_guessed_or_mapped(self):
        row = event_normalization(event_type="delivery-ish")
        with self.assertRaisesRegex(ValueError, "unsupported signal event_type"):
            build_commitment_signals(
                commitment_version_id="commitment-v1",
                normalization_rows=[row],
                evidence_by_id={"evidence-1": evidence()},
                evidence_available_at={"evidence-1": T0 + timedelta(minutes=3)},
            )

    def test_non_event_normalization_cannot_be_bound_as_a_signal(self):
        row = event_normalization()
        row.value_type = "identifier"
        row.normalizer_id = "cee.identifier"
        with self.assertRaisesRegex(ValueError, "does not use the supported CEE event normalizer contract"):
            build_commitment_signals(
                commitment_version_id="commitment-v1",
                normalization_rows=[row],
                evidence_by_id={"evidence-1": evidence()},
                evidence_available_at={"evidence-1": T0 + timedelta(minutes=3)},
            )


if __name__ == "__main__":
    unittest.main()
