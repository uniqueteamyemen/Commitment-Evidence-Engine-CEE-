"""Explicit bridge from source-bound event normalizations to the commitment profile.

No event fields are inferred or assembled from neighboring segments. One
versioned event normalization produces one typed NormalizedSignal linked to
the exact evidence record that owns that normalization.
"""

from __future__ import annotations

import hashlib
from typing import Any, Mapping, Sequence

from ..schema import (
    EvidenceRecord,
    NormalizedSignal,
    ReviewState,
    SignalType,
    canonical_bytes,
    parse_timestamp,
    validate_signal,
)


def build_commitment_signals(
    *,
    commitment_version_id: str,
    normalization_rows: Sequence[Any],
    evidence_by_id: Mapping[str, EvidenceRecord],
    evidence_available_at: Mapping[str, Any],
) -> tuple[NormalizedSignal, ...]:
    """Build signals only from explicit event normalizations and their evidence.

    The event normalizer supplies event_type, occurred_at, and attributes.
    The event type is used verbatim and must match the existing signal contract.
    All domain payload fields are preserved exactly; no amount/unit conversion,
    field-name inference, or source-text interpretation occurs here.
    """
    if not isinstance(commitment_version_id, str) or not commitment_version_id.strip():
        raise ValueError("commitment_version_id must be non-empty")
    from ..evidence.normalization import NORMALIZER_VERSION

    rows = sorted(normalization_rows, key=lambda row: row.normalization_id)
    seen_ids: set[str] = set()
    signals: list[NormalizedSignal] = []

    for row in rows:
        normalization_id = row.normalization_id
        if normalization_id in seen_ids:
            raise ValueError("duplicate normalization_id in profile binding")
        seen_ids.add(normalization_id)

        if (
            row.value_type != "event"
            or row.normalizer_id != "cee.event"
            or row.normalizer_version != NORMALIZER_VERSION
        ):
            raise ValueError(
                f"normalization {normalization_id} does not use the supported CEE event normalizer contract"
            )
        normalized = row.normalized_value_json
        if not isinstance(normalized, dict) or set(normalized) != {
            "event_type", "occurred_at", "attributes"
        }:
            raise ValueError(
                f"normalization {normalization_id} does not contain the event contract shape"
            )
        event_type = normalized["event_type"]
        if not isinstance(event_type, str) or event_type not in {
            item.value for item in SignalType
        }:
            raise ValueError(
                f"normalization {normalization_id} has an unsupported signal event_type"
            )
        attributes = normalized["attributes"]
        if not isinstance(attributes, dict):
            raise ValueError(
                f"normalization {normalization_id} event attributes must be an object"
            )

        evidence_id = row.evidence_id
        evidence = evidence_by_id.get(evidence_id)
        if evidence is None:
            raise ValueError(
                f"normalization {normalization_id} references evidence outside this run"
            )
        available_at = evidence_available_at.get(evidence_id)
        if available_at is None:
            raise ValueError(
                f"normalization {normalization_id} has no evidence availability time"
            )

        event_at = parse_timestamp(normalized["occurred_at"], "normalized_event.occurred_at")
        recorded_at = max(
            parse_timestamp(row.created_at, "normalization.created_at"),
            parse_timestamp(available_at, "evidence.available_at"),
        )
        if event_at > recorded_at:
            raise ValueError(
                f"normalization {normalization_id} describes an event later than it became recorded; no-lookahead is enforced"
            )

        signal_id = "sig-" + hashlib.sha256(canonical_bytes({
            "binding_contract": "cee-normalized-event-signal-v1",
            "commitment_version_id": commitment_version_id,
            "normalization_id": normalization_id,
            "output_sha256": row.output_sha256,
        })).hexdigest()[:60]

        decision_id = (
            evidence.decision_id
            if evidence.review_state != ReviewState.PENDING
            else None
        )
        signal = NormalizedSignal(
            signal_id=signal_id,
            signal_type=event_type,
            commitment_version_id=commitment_version_id,
            evidence_ids=(evidence_id,),
            event_at=event_at,
            recorded_at=recorded_at,
            review_state=evidence.review_state,
            payload=attributes,
            normalizer_version=row.normalizer_version,
            review_decision_id=decision_id,
        )
        validate_signal(signal)
        signals.append(signal)

    return tuple(signals)
