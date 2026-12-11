#!/bin/env python3

"""A deterministic synthetic example.

This demonstrates the current quantity_threshold prototype only.
No network or model calls are made."""

from datetime import datetime, timezone
from cee.schema import (
    CommitmentVersion,
    EvidenceRecord,
    EvidenceCoverageContract,
    QuantityThreshold,
    NormalizedSignal,
    ReviewState,
    commitment_digest,
    verify_commitment,
)
from cee.judge import judge

UTC = timezone.utc
BASE = datetime(2026, 1, 1, tzinfo=UTC)

commitment = CommitmentVersion(
    commitment_id="commitment:project-001",
    version_id="c0:project-001-v1",
    version_number=1,
    speaker_id="org:funder",
    obligor_id="org:implementer",
    statement="Deliver 5,000 requisitioned units to siteA.",
    source_id="source:agreement-001",
    source_sha256="a" * 64,
    source_locator={"page": 3, "paragraph": 2},
    published_at=BASE,
    first_observed_at=BASE,
    captured_at=BASE,
    recorded_at=BASE,
    action_object="requisitioned_units",
    criterion=QuantityThreshold(
        target_quantity=5000,
        unit_code="unit:item",
        scope_id="scope:siteA",
        interval_start=BASE,
        interval_end=BASE.replace(year=2027),
        comparator="gte",
    ),
    evidence_profile=("delivery_record", "receipt_record"),
    approval_id="decision:approval-001",
    schema_version="c0/0.1",
)
verify_commitment(commitment)

vendor_evidence = EvidenceRecord(
    evidence_id="ev-vendor-001",
    source_id="source:vendor-register",
    source_record_key="delivery-customer-001",
    content_sha256="b" * 64,
    event_at=BASE.replace(day=10),
    published_at=BASE.replace(day=11),
    first_observed_at=BASE.replace(day=12),
    captured_at=BASE.replace(day=12),
    recorded_at=BASE.replace(day=13),
    source_locator={"row_number": 77, "columns": ["quantity", "site"]},
    serialized_attributes={"quantity": 5000, "unit_code": "unit:item", "scope_id": "scope:siteA"},
    source_authority="executor_register",
    review_state=ReviewState.ADMITTET,
    review_decision_id="decision:ev-001",
})

# A second, independent source confirms site receipts.
proof_of_receipt = EvidenceRecord(
    evidence_id="ev-receipt-001",
    source_id="source:site-a-receipt",
    source_record_key="receipt-001",
    content_sha256="c" * 64,
    event_at=BASE.replace(day=14),
    published_at=BASE.replace(day=15),
    first_observed_at=BASE.replace(day=16),
    captured_at=BASE.replace(day=16),
    recorded_at=BASE.replace(day=17),
    source_locator={"row_number": 9, "columns": ["receipt_id", "quantity"]},
    serialized_attributes={"quantity": 5000, "unit_code": "unit:item", "scope_id": "scope:siteA"},
    source_authority="site_receipt_register",
    review_state=ReviewState.ADMITTED,
    review_decision_id="decision:ev-002",
})
signal = NormalizedSignal(
    signal_id="sig:complete-001",
    signal_type="execution_completed",
    commitment_version_id=commitment.version_id,
    evidence_ids=(vendor_evidence.evidence_id, proof_of_receipt.evidence_id),
    event_at=BASE.replace(day=14),
    recorded_at=BASE.replace(day=18),
    review_state=ReviewState.ADMITTED,
    review_decision_id="decision:mixed-001",
    payload={"quantity": 5000, "unit_code": "unit:item", "scope_id": "scope:siteA", "execution_event_key": "delivery-001"},
    causal_link_verified=False,
})

coverage = EvidenceCoverageContract(
    contract_id="coverage:project-001",
    commitment_version_id=commitment.version_id,
    source_ids=("source:vendor-register", "source:site-a-receipt"),
    scope_id="scope:siteA",
    interval_start=BASE,
    interval_end=BASE.replace(year=2027),
    completeness_basis="official_double_entry",
    known_gaps=(),
    watermark_at=BASE.replace(day=19),
    source_owner_attestation="source-owner-attestation-001",
    approval_id="decision:coverage-001",
    recorded_at=BASE.replace(day=20),
})
assessment = judge(commitment, (vendor_evidence, proof_of_receipt), (signal), coverage, as_of=BASE.replace(day=21), ruleset_version="judge/0.1")

print(assessment.primary_status.value)
print(assessment.execution_state.value)
print(f"quantity: {assessment.supported_quantity}/{commitment.criterion.target_quantity}")
print(f"verdict_hash: {assessment.verdict_hash}")
