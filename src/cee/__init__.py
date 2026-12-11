"""Commitment Evidence Engine: deterministic assurance kernel."""

from .judge import judge
from .schema import (
    Assessment,
    BlockerAttribution,
    CommitmentAuthenticity,
    CoverageState,
    EvidenceCoverageContract,
    EvidenceRecord,
    ExecutionState,
    FrozenCommitment,
    NormalizedSignal,
    PrimaryStatus,
    QuantityThreshold,
    ReviewState,
    SchemaValidationError,
    SignalType,
    TimingState,
    seal_commitment,
)

__all__ = [
    "Assessment",
    "BlockerAttribution",
    "CommitmentAuthenticity",
    "CoverageState",
    "EvidenceCoverageContract",
    "EvidenceRecord",
    "ExecutionState",
    "FrozenCommitment",
    "NormalizedSignal",
    "PrimaryStatus",
    "QuantityThreshold",
    "ReviewState",
    "SchemaValidationError",
    "SignalType",
    "TimingState",
    "judge",
    "seal_commitment",
]

# Cross-domain platform contracts and experimental profile APIs.
from .platform import (
    AssessmentEnvelope,
    AssessmentRunStatus,
    ProfileDescriptor,
    ProfileLifecycle,
    SourceObservation,
    SourceOutcome,
    get_profile,
    list_profiles,
    require_executable_profile,
    seal_assessment,
    validate_assessment,
)
from .profiles.commitment import assess_commitment
from .profiles.research import (
    ClaimSourceMatch,
    assess_research_claim_source,
    lexical_match,
    review_claim_source,
)

__all__ += [
    "AssessmentEnvelope",
    "AssessmentRunStatus",
    "ClaimSourceMatch",
    "ProfileDescriptor",
    "ProfileLifecycle",
    "SourceObservation",
    "SourceOutcome",
    "assess_commitment",
    "assess_research_claim_source",
    "get_profile",
    "lexical_match",
    "list_profiles",
    "require_executable_profile",
    "review_claim_source",
    "seal_assessment",
    "validate_assessment",
]
