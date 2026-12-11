"""Run a complete CEE v0.1 quantity-threshold assessment with synthetic data."""

from __future__ import annotations

import hashlib
import json

from cee import (
    CommitmentAuthenticity,
    EvidenceRecord,
    FrozenCommitment,
    NormalizedSignal,
    QuantityThreshold,
    ReviewState,
    judge,
    seal_commitment,
)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


start = "2026-01-01T00:00:00Z"
completion_time = "2026-01-15T10:30:00Z"
cutoff = "2026-01-31T23:59:59Z"

commitment_source = EvidenceRecord(
    evidence_id="ev:agreement-001",
    source_id="source:executed-agreement",
    artifact_sha256=digest(b"synthetic executed agreement"),
    media_type="text/plain",
    locator={"kind": "paragraph", "number": 12},
    captured_at=start,
    recorded_at=start,
    review_state=ReviewState.ADMITTED,
    decision_id="review:agreement-source",
)

commitment = seal_commitment(FrozenCommitment(
    commitment_id="com:programme-001",
    version_id="c0:programme-001:v1",
    speaker_id="entity:funding-agency",
    obligor_id="entity:implementing-partner",
    statement_text="The implementing partner shall deliver 5,000 units at site A by 31 January 2026.",
    source_evidence_id=commitment_source.evidence_id,
    source_artifact_sha256=commitment_source.artifact_sha256,
    source_locator={"kind": "paragraph", "number": 12},
    criterion=QuantityThreshold(
        target_quantity=5000,
        unit_code="unit:item",
        scope_id="scope:site-A",
        interval_start=start,
        interval_end="2026-02-01T00:00:00Z",
    ),
    due_at="2026-01-31T23:59:59Z",
    reviewer_id="user:commitment-reviewer",
    approval_id="approval:C0-001",
    approved_at=start,
    recorded_at=start,
    approved=True,
    authenticity=CommitmentAuthenticity.VERIFIED,
))

delivery_evidence = EvidenceRecord(
    evidence_id="ev:delivery-register-001",
    source_id="source:warehouse-register",
    artifact_sha256=digest(b"synthetic delivery register row 001"),
    media_type="text/csv",
    locator={"kind": "row", "number": 1},
    captured_at=completion_time,
    recorded_at=completion_time,
    review_state=ReviewState.ADMITTED,
    decision_id="review:delivery-evidence",
)

delivery_signal = NormalizedSignal(
    signal_id="sig:delivery-completed-001",
    signal_type="execution_completed",
    commitment_version_id=commitment.version_id,
    evidence_ids=(delivery_evidence.evidence_id,),
    event_at=completion_time,
    recorded_at=completion_time,
    review_state=ReviewState.ADMITTED,
    review_decision_id="review:delivery-signal",
    payload={
        "execution_event_key": "delivery:batch-001",
        "quantity": 5000,
        "unit_code": "unit:item",
        "scope_id": "scope:site-A",
    },
)

assessment = judge(
    commitment=commitment,
    evidence=(commitment_source, delivery_evidence),
    signals=(delivery_signal,),
    coverage=None,
    as_of=cutoff,
)

print(json.dumps(assessment.to_dict(), ensure_ascii=False, indent=2))
