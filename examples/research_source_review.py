"""Synthetic demonstration of the experimental research claim/source profile."""

from __future__ import annotations

import json

from cee import SourceObservation, SourceOutcome, assess_research_claim_source


AS_OF = "2026-12-12T00:00:00Z"
CLAIM = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda omega 420"
SOURCE_TEXT = "alpha beta gamma delta epsilon zeta eta theta other words 420"

source = SourceObservation(
    source_id="source:synthetic-paper-001",
    outcome=SourceOutcome.VALID,
    checked_at="2026-12-11T23:00:00Z",
    record_count=1,
    extracted_char_count=len(SOURCE_TEXT),
)

assessment = assess_research_claim_source(
    assessment_id="assessment:synthetic-research-001",
    claim_id="claim:synthetic-001",
    claim_text=CLAIM,
    source=source,
    source_text=SOURCE_TEXT,
    as_of=AS_OF,
    evidence_ids=("evidence:synthetic-paper-001",),
    stop_words=(),
)

print(json.dumps(assessment.to_dict(), ensure_ascii=False, indent=2))
