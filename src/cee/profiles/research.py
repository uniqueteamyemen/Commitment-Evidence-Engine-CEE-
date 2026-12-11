"""Experimental research profile: transparent claim-to-source lexical review.

This profile ports the deterministic token, numeric-anchor, and phrase-anchor
checks used by the frozen Obama-juncture Evidence Gate. The score is lexical
coverage only; it is not semantic entailment, factual accuracy, or confidence.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import hashlib
from typing import Any, Iterable

from ..platform import (
    AssessmentEnvelope,
    AssessmentRunStatus,
    SourceObservation,
    SourceOutcome,
    get_profile,
    seal_assessment,
)
from ..schema import canonical_bytes, sha256_hex


DEFAULT_STOP_WORDS = frozenset({
    "the", "and", "for", "during", "with", "from", "that", "this", "was", "were",
    "his", "her", "their", "على", "في", "من", "إلى", "عن", "الذي", "التي",
})

TOKEN_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9-]{2,}|[\u0600-\u06ff]{3,}|\b\d+(?:-\d+)?\b")
NUMBER_PATTERN = re.compile(r"\b\d+(?:-\d+)?\b")
LATIN_WORD_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9-]*")


@dataclass(frozen=True)
class ClaimSourceMatch:
    claim_id: str
    source_id: str
    source_outcome: str
    match_status: str
    lexical_coverage_permille: int | None
    matched_tokens: tuple[str, ...]
    missing_tokens: tuple[str, ...]
    missing_numeric_anchors: tuple[str, ...]
    phrase_anchor: str | None
    assessment_boundary: str = "lexical_alignment_only_not_entailment"

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "source_id": self.source_id,
            "source_outcome": self.source_outcome,
            "match_status": self.match_status,
            "lexical_coverage_permille": self.lexical_coverage_permille,
            "lexical_coverage_percent": (
                f"{self.lexical_coverage_permille // 10}.{self.lexical_coverage_permille % 10}%" if self.lexical_coverage_permille is not None else None
            ),
            "matched_tokens": list(self.matched_tokens),
            "missing_tokens": list(self.missing_tokens),
            "missing_numeric_anchors": list(self.missing_numeric_anchors),
            "phrase_anchor": self.phrase_anchor,
            "assessment_boundary": self.assessment_boundary,
        }


def tokenize(text: str, stop_words: Iterable[str] = DEFAULT_STOP_WORDS) -> frozenset[str]:
    """Extract stable English/Arabic tokens; no stemming or semantic model is used."""
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    stop = {item.casefold() for item in stop_words}
    return frozenset(token.casefold() for token in TOKEN_PATTERN.findall(text) if token.casefold() not in stop)


def lexical_match(
    claim_text: str,
    source_text: str,
    *,
    stop_words: Iterable[str] = DEFAULT_STOP_WORDS,
) -> dict[str, Any]:
    """Return token coverage and explicit anchors without claiming entailment."""
    if not isinstance(claim_text, str) or not claim_text.strip():
        raise ValueError("claim_text must be non-empty")
    if not isinstance(source_text, str) or not source_text.strip():
        raise ValueError("source_text must be non-empty")

    stop_words = tuple(stop_words)
    required = tokenize(claim_text, stop_words)
    present = tokenize(source_text, stop_words)
    matched = sorted(required & present)
    missing = sorted(required - present)
    score_permille = ((len(matched) * 1000 + len(required) // 2) // len(required)) if required else 0

    numeric_anchors = sorted(set(NUMBER_PATTERN.findall(claim_text)))
    source_numbers = set(NUMBER_PATTERN.findall(source_text))
    missing_numbers = [number for number in numeric_anchors if number not in source_numbers]

    # Kept compatible with the Obama Evidence Gate's phrase-anchor rule.
    words = LATIN_WORD_PATTERN.findall(claim_text)
    source_fold = source_text.casefold()
    phrase_anchor = ""
    for size in (7, 6, 5, 4, 3):
        for start in range(max(0, len(words) - size + 1)):
            candidate = " ".join(words[start:start + size])
            if len(tokenize(candidate, stop_words)) >= 3 and candidate.casefold() in source_fold:
                phrase_anchor = candidate
                break
        if phrase_anchor:
            break

    return {
        "lexical_coverage_permille": score_permille,
        "matched_tokens": matched[:30],
        "missing_tokens": missing[:30],
        "missing_numeric_anchors": missing_numbers,
        "phrase_anchor": phrase_anchor or None,
    }


def review_claim_source(
    *,
    claim_id: str,
    claim_text: str,
    source: SourceObservation,
    source_text: str | None,
    stop_words: Iterable[str] = DEFAULT_STOP_WORDS,
) -> ClaimSourceMatch:
    """Review the source state first, then compute lexical evidence when possible."""
    if not isinstance(claim_id, str) or not claim_id.strip():
        raise ValueError("claim_id must be non-empty")
    if not isinstance(source, SourceObservation):
        raise TypeError("source must be SourceObservation")
    if not isinstance(claim_text, str) or not claim_text.strip():
        raise ValueError("claim_text must be non-empty")

    text = source_text or ""
    if source.outcome in {SourceOutcome.NOT_CHECKED, SourceOutcome.UNAVAILABLE, SourceOutcome.FETCH_FAILED, SourceOutcome.EXTRACTION_FAILED}:
        if text.strip():
            raise ValueError("source text cannot be supplied when source was not available")
        return ClaimSourceMatch(
            claim_id, source.source_id, source.outcome.value, source.outcome.value,
            None, (), tuple(sorted(tokenize(claim_text, stop_words))),
            tuple(sorted(set(NUMBER_PATTERN.findall(claim_text)))), None,
        )

    if source.outcome == SourceOutcome.EMPTY:
        if text.strip():
            raise ValueError("source_empty cannot carry extracted text")
        return ClaimSourceMatch(
            claim_id, source.source_id, source.outcome.value, "source_empty",
            None, (), tuple(sorted(tokenize(claim_text, stop_words))),
            tuple(sorted(set(NUMBER_PATTERN.findall(claim_text)))), None,
        )

    if not text.strip():
        raise ValueError("source_valid/source_partial requires non-empty source_text")

    matched = lexical_match(claim_text, text, stop_words=stop_words)
    match_status = "source_partial" if source.outcome == SourceOutcome.PARTIAL else (
        "lexically_aligned" if matched["lexical_coverage_permille"] == 1000 else "lexical_gaps"
    )
    return ClaimSourceMatch(
        claim_id=claim_id,
        source_id=source.source_id,
        source_outcome=source.outcome.value,
        match_status=match_status,
        lexical_coverage_permille=matched["lexical_coverage_permille"],
        matched_tokens=tuple(matched["matched_tokens"]),
        missing_tokens=tuple(matched["missing_tokens"]),
        missing_numeric_anchors=tuple(matched["missing_numeric_anchors"]),
        phrase_anchor=matched["phrase_anchor"],
    )


def assess_research_claim_source(
    *,
    assessment_id: str,
    claim_id: str,
    claim_text: str,
    source: SourceObservation,
    source_text: str | None,
    as_of: str,
    evidence_ids: tuple[str, ...] = (),
    stop_words: Iterable[str] = DEFAULT_STOP_WORDS,
) -> AssessmentEnvelope:
    """Build a universal, hash-sealed assessment envelope for one source link."""
    if source.checked_at is not None:
        from ..schema import parse_timestamp
        if parse_timestamp(source.checked_at, "source.checked_at") > parse_timestamp(as_of, "as_of"):
            raise ValueError("source check is later than assessment as_of; look-ahead is forbidden")

    stop_words = tuple(stop_words)
    if source.outcome in {SourceOutcome.VALID, SourceOutcome.PARTIAL} and not evidence_ids:
        raise ValueError("admitted evidence_ids are required for a source with extracted content")

    match = review_claim_source(
        claim_id=claim_id,
        claim_text=claim_text,
        source=source,
        source_text=source_text,
        stop_words=stop_words,
    )
    profile = get_profile("research.claim_source_review")
    if source.outcome in {SourceOutcome.VALID, SourceOutcome.PARTIAL}:
        run_status = AssessmentRunStatus.COMPLETED if source.outcome == SourceOutcome.VALID else AssessmentRunStatus.INCOMPLETE
    else:
        run_status = AssessmentRunStatus.INSUFFICIENT_INPUT

    source_payload = {
        "claim_id": claim_id,
        "claim_text": claim_text,
        "source": source.to_dict(),
        "source_text_sha256": hashlib.sha256(source_text.encode("utf-8")).hexdigest() if source_text else None,
        "stop_words": sorted({word.casefold() for word in stop_words}),
    }
    input_sha = sha256_hex(source_payload)
    limitations = (
        "Lexical token coverage is not semantic entailment, factual accuracy, source authority, or calibrated confidence.",
        "A human reviewer must inspect source context, methods, counterevidence, and whether the source logically supports the claim.",
    )
    return seal_assessment(AssessmentEnvelope(
        assessment_id=assessment_id,
        profile_id=profile.profile_id,
        profile_version=profile.version,
        run_status=run_status,
        as_of=as_of,
        input_sha256=input_sha,
        result_payload=match.to_dict(),
        evidence_ids=evidence_ids,
        warnings=("source claim support is not decided by lexical matching alone",),
        limitations=limitations,
    ))
