"""Adapter that places the frozen commitment judge behind the shared platform envelope."""

from __future__ import annotations

from datetime import datetime
from typing import Sequence

from ..judge import RULESET_VERSION, judge
from ..platform import AssessmentEnvelope, AssessmentRunStatus, get_profile, seal_assessment
from ..schema import EvidenceCoverageContract, EvidenceRecord, FrozenCommitment, NormalizedSignal


def assess_commitment(
    *,
    assessment_id: str,
    commitment: FrozenCommitment,
    evidence: Sequence[EvidenceRecord],
    signals: Sequence[NormalizedSignal],
    coverage: EvidenceCoverageContract | None,
    as_of: datetime | str,
    successor_commitment: FrozenCommitment | None = None,
    ruleset_version: str = RULESET_VERSION,
) -> AssessmentEnvelope:
    """Run the existing pure judge and wrap its unchanged verdict in the platform envelope.

    A domain result such as INSUFFICIENT is still a completed evaluation run;
    run status describes execution of the evaluator, not commitment outcome.
    """
    result = judge(
        commitment=commitment,
        evidence=evidence,
        signals=signals,
        coverage=coverage,
        as_of=as_of,
        ruleset_version=ruleset_version,
        successor_commitment=successor_commitment,
    )
    profile = get_profile("commitment.quantity_threshold")
    return seal_assessment(AssessmentEnvelope(
        assessment_id=assessment_id,
        profile_id=profile.profile_id,
        profile_version=profile.version,
        run_status=AssessmentRunStatus.COMPLETED,
        as_of=result.as_of,
        input_sha256=result.assessment_input_hash,
        result_payload=result.to_dict(),
        evidence_ids=result.evidence_ids_used,
        warnings=tuple(result.missing) + tuple(result.conflicts),
        limitations=(
            "This result is a commitment-profile assessment under the declared C0, evidence, signal, coverage, and ruleset contract.",
            "The assessment is not a universal research, legal, or causal judgment.",
        ),
    ))
