"""Strict, dependency-free domain records for CEE v0.1.

The records are immutable dataclasses. Validation is explicit so callers can
validate untrusted inputs before invoking the pure deterministic judge.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from types import MappingProxyType
import hashlib
import json
import re
from typing import Any, Mapping


SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class SchemaValidationError(ValueError):
    """Raised when a domain record violates the v0.1 schema contract."""


class ReviewState(str, Enum):
    PENDING = "pending"
    ADMITTED = "admitted"
    REJECTED = "rejected"
    DISPUTED = "disputed"
    QUARANTINED = "quarantined"


class CommitmentAuthenticity(str, Enum):
    VERIFIED = "verified"
    UNVERIFIED = "unverified"
    DISPUTED = "disputed"


class SignalType(str, Enum):
    # Only transitions consumed by the v0.1 judge are in this vocabulary.
    # C0 issuance/amendment/supersession are represented by C0 records;
    # evidence review state is represented by E records, not duplicate signals.
    COMMITMENT_SUSPENDED = "commitment_suspended"
    COMMITMENT_RESUMED = "commitment_resumed"
    COMMITMENT_WITHDRAWN = "commitment_withdrawn"
    EXECUTION_STARTED = "execution_started"
    EXECUTION_PROGRESSED = "execution_progressed"
    EXECUTION_COMPLETED = "execution_completed"
    EXECUTION_REVERSED = "execution_reversed"
    EXECUTION_BLOCKED = "execution_blocked"
    EXECUTION_RESUMED = "execution_resumed"


class BlockerAttribution(str, Enum):
    OBLIGOR = "obligor"
    THIRD_PARTY = "third_party"
    SHARED = "shared"
    FORCE_MAJEURE = "force_majeure"
    UNATTRIBUTED = "unattributed"
    UNKNOWN = "unknown"


class PrimaryStatus(str, Enum):
    NOT_DUE = "NOT_DUE"
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    FULFILLED = "FULFILLED"
    PARTIALLY_FULFILLED = "PARTIALLY_FULFILLED"
    OVERDUE_UNVERIFIED = "OVERDUE_UNVERIFIED"
    BLOCKED = "BLOCKED"
    SUSPENDED = "SUSPENDED"
    WITHDRAWN = "WITHDRAWN"
    SUPERSEDED = "SUPERSEDED"
    DISPUTED = "DISPUTED"
    INSUFFICIENT = "INSUFFICIENT"


class ExecutionState(str, Enum):
    NOT_OBSERVED = "not_observed"
    STARTED = "started"
    PARTIAL = "partial"
    COMPLETED = "completed"
    REVERSED = "reversed"
    UNKNOWN = "unknown"


class TimingState(str, Enum):
    NOT_DUE = "not_due"
    DUE_OPEN = "due_open"
    OVERDUE = "overdue"
    SUSPENDED = "suspended"
    UNKNOWN = "unknown"


class CoverageState(str, Enum):
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    UNKNOWN = "unknown"


def parse_timestamp(value: datetime | str, field_name: str) -> datetime:
    """Parse an offset-aware timestamp and normalize it to UTC."""
    if isinstance(value, str):
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            value = datetime.fromisoformat(text)
        except ValueError as exc:
            raise SchemaValidationError(f"{field_name}: invalid ISO-8601 timestamp") from exc
    if not isinstance(value, datetime):
        raise SchemaValidationError(f"{field_name}: timestamp must be datetime or ISO-8601 string")
    if value.tzinfo is None or value.utcoffset() is None:
        raise SchemaValidationError(f"{field_name}: timezone offset is required")
    return value.astimezone(timezone.utc)


def _require_text(value: Any, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise SchemaValidationError(f"{name}: non-empty string required")


def _require_sha256(value: Any, name: str) -> None:
    if not isinstance(value, str) or SHA256_RE.fullmatch(value) is None:
        raise SchemaValidationError(f"{name}: expected 64 lowercase hexadecimal characters")


def _require_int(value: Any, name: str, *, minimum: int = 0) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise SchemaValidationError(f"{name}: integer >= {minimum} required")


def _json_safe(value: Any, path: str = "payload") -> Any:
    """Return a safe copy; floats and unsupported objects are rejected."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        raise SchemaValidationError(f"{path}: floating-point values are forbidden")
    if isinstance(value, datetime):
        return format_timestamp(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        copied: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise SchemaValidationError(f"{path}: object keys must be strings")
            copied[key] = _json_safe(item, f"{path}.{key}")
        return copied
    if isinstance(value, (list, tuple)):
        return [_json_safe(item, f"{path}[{index}]") for index, item in enumerate(value)]
    raise SchemaValidationError(f"{path}: unsupported value type {type(value).__name__}")


def format_timestamp(value: datetime) -> str:
    value = parse_timestamp(value, "timestamp")
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _freeze_json(value: Any) -> Any:
    """Recursively freeze JSON-shaped domain metadata after defensive copying."""
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze_json(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json(item) for item in value)
    return value


def canonical_bytes(value: Any) -> bytes:
    """CEE-CANON/0.1: sorted keys, compact UTF-8 JSON, integer-only numbers."""
    safe = _json_safe(value)
    try:
        text = json.dumps(
            safe,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise SchemaValidationError(f"canonical serialization failed: {exc}") from exc
    return text.encode("utf-8")


def sha256_hex(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


@dataclass(frozen=True)
class QuantityThreshold:
    target_quantity: int
    unit_code: str
    scope_id: str
    interval_start: datetime | str
    interval_end: datetime | str
    type: str = "quantity_threshold"
    aggregation: str = "sum_unique_execution_events"
    completion_operator: str = "gte"
    partial_rule: str = "positive_sum_below_target"
    duplicate_policy: str = "same_event_key_same_payload_is_idempotent"
    conversion_policy: str = "no_implicit_unit_conversion"

    def __post_init__(self) -> None:
        _require_int(self.target_quantity, "target_quantity", minimum=1)
        _require_text(self.unit_code, "unit_code")
        _require_text(self.scope_id, "scope_id")
        if self.type != "quantity_threshold":
            raise SchemaValidationError("criterion.type: only quantity_threshold is enabled in v0.1")
        expected = {
            "aggregation": "sum_unique_execution_events",
            "completion_operator": "gte",
            "partial_rule": "positive_sum_below_target",
            "duplicate_policy": "same_event_key_same_payload_is_idempotent",
            "conversion_policy": "no_implicit_unit_conversion",
        }
        for field_name, required in expected.items():
            if getattr(self, field_name) != required:
                raise SchemaValidationError(f"criterion.{field_name}: must be {required!r}")
        start = parse_timestamp(self.interval_start, "criterion.interval_start")
        end = parse_timestamp(self.interval_end, "criterion.interval_end")
        if start >= end:
            raise SchemaValidationError("criterion interval_start must be earlier than interval_end")
        object.__setattr__(self, "interval_start", start)
        object.__setattr__(self, "interval_end", end)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "target_quantity": self.target_quantity,
            "unit_code": self.unit_code,
            "scope_id": self.scope_id,
            "interval_start": format_timestamp(self.interval_start),
            "interval_end": format_timestamp(self.interval_end),
            "aggregation": self.aggregation,
            "completion_operator": self.completion_operator,
            "partial_rule": self.partial_rule,
            "duplicate_policy": self.duplicate_policy,
            "conversion_policy": self.conversion_policy,
        }


@dataclass(frozen=True)
class FrozenCommitment:
    commitment_id: str
    version_id: str
    speaker_id: str
    obligor_id: str
    statement_text: str
    source_evidence_id: str
    source_artifact_sha256: str
    source_locator: Mapping[str, Any]
    criterion: QuantityThreshold
    due_at: datetime | str | None
    reviewer_id: str
    approval_id: str
    approved_at: datetime | str
    recorded_at: datetime | str
    approved: bool = True
    authenticity: CommitmentAuthenticity = CommitmentAuthenticity.VERIFIED
    supersedes: str | None = None
    schema_version: str = "c0/0.1"
    content_sha256: str | None = None

    def __post_init__(self) -> None:
        for field_name in (
            "commitment_id", "version_id", "speaker_id", "obligor_id",
            "statement_text", "source_evidence_id", "reviewer_id", "approval_id",
        ):
            _require_text(getattr(self, field_name), field_name)
        _require_sha256(self.source_artifact_sha256, "source_artifact_sha256")
        if not isinstance(self.source_locator, Mapping) or not self.source_locator:
            raise SchemaValidationError("source_locator: non-empty mapping required")
        object.__setattr__(self, "source_locator", _freeze_json(_json_safe(self.source_locator, "source_locator")))
        if not isinstance(self.criterion, QuantityThreshold):
            raise SchemaValidationError("criterion: unsupported criterion object")
        object.__setattr__(self, "approved_at", parse_timestamp(self.approved_at, "approved_at"))
        object.__setattr__(self, "recorded_at", parse_timestamp(self.recorded_at, "recorded_at"))
        if self.recorded_at < self.approved_at:
            raise SchemaValidationError("commitment.recorded_at cannot precede approval")
        if self.due_at is not None:
            object.__setattr__(self, "due_at", parse_timestamp(self.due_at, "due_at"))
        if not isinstance(self.approved, bool):
            raise SchemaValidationError("approved: boolean required")
        if not isinstance(self.authenticity, CommitmentAuthenticity):
            try:
                object.__setattr__(self, "authenticity", CommitmentAuthenticity(self.authenticity))
            except ValueError as exc:
                raise SchemaValidationError("authenticity: unsupported state") from exc
        _require_text(self.schema_version, "schema_version")
        if self.content_sha256 is not None:
            _require_sha256(self.content_sha256, "content_sha256")
        if self.supersedes is not None:
            _require_text(self.supersedes, "supersedes")

    def payload_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "commitment_id": self.commitment_id,
            "version_id": self.version_id,
            "speaker_id": self.speaker_id,
            "obligor_id": self.obligor_id,
            "statement_text": self.statement_text,
            "source_evidence_id": self.source_evidence_id,
            "source_artifact_sha256": self.source_artifact_sha256,
            "source_locator": dict(self.source_locator),
            "criterion": self.criterion.to_dict(),
            "due_at": format_timestamp(self.due_at) if self.due_at else None,
            "reviewer_id": self.reviewer_id,
            "approval_id": self.approval_id,
            "approved_at": format_timestamp(self.approved_at),
            "recorded_at": format_timestamp(self.recorded_at),
            "approved": self.approved,
            "authenticity": self.authenticity.value,
            "supersedes": self.supersedes,
        }

    def to_dict(self) -> dict[str, Any]:
        payload = self.payload_dict()
        payload["content_sha256"] = self.content_sha256
        return payload


@dataclass(frozen=True)
class EvidenceRecord:
    evidence_id: str
    source_id: str
    artifact_sha256: str
    media_type: str
    locator: Mapping[str, Any]
    recorded_at: datetime | str
    captured_at: datetime | str
    review_state: ReviewState = ReviewState.ADMITTED
    occurred_at: datetime | str | None = None
    published_at: datetime | str | None = None
    decision_id: str | None = None

    def __post_init__(self) -> None:
        for field_name in ("evidence_id", "source_id", "media_type"):
            _require_text(getattr(self, field_name), field_name)
        _require_sha256(self.artifact_sha256, "artifact_sha256")
        if not isinstance(self.locator, Mapping) or not self.locator:
            raise SchemaValidationError("evidence.locator: non-empty mapping required")
        object.__setattr__(self, "locator", _freeze_json(_json_safe(self.locator, "evidence.locator")))
        object.__setattr__(self, "recorded_at", parse_timestamp(self.recorded_at, "evidence.recorded_at"))
        object.__setattr__(self, "captured_at", parse_timestamp(self.captured_at, "evidence.captured_at"))
        if self.recorded_at < self.captured_at:
            raise SchemaValidationError("evidence.recorded_at cannot precede captured_at")
        if self.occurred_at is not None:
            object.__setattr__(self, "occurred_at", parse_timestamp(self.occurred_at, "evidence.occurred_at"))
        if self.published_at is not None:
            object.__setattr__(self, "published_at", parse_timestamp(self.published_at, "evidence.published_at"))
        if not isinstance(self.review_state, ReviewState):
            try:
                object.__setattr__(self, "review_state", ReviewState(self.review_state))
            except ValueError as exc:
                raise SchemaValidationError("evidence.review_state: unsupported state") from exc
        if self.review_state != ReviewState.PENDING and not self.decision_id:
            raise SchemaValidationError("evidence.decision_id: required after review")

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "source_id": self.source_id,
            "artifact_sha256": self.artifact_sha256,
            "media_type": self.media_type,
            "locator": dict(self.locator),
            "recorded_at": format_timestamp(self.recorded_at),
            "captured_at": format_timestamp(self.captured_at),
            "occurred_at": format_timestamp(self.occurred_at) if self.occurred_at else None,
            "published_at": format_timestamp(self.published_at) if self.published_at else None,
            "review_state": self.review_state.value,
            "decision_id": self.decision_id,
        }


@dataclass(frozen=True)
class NormalizedSignal:
    signal_id: str
    signal_type: str
    commitment_version_id: str
    evidence_ids: tuple[str, ...]
    event_at: datetime | str
    recorded_at: datetime | str
    review_state: ReviewState
    payload: Mapping[str, Any]
    normalizer_version: str = "normalizer/0.1"
    review_decision_id: str | None = None

    def __post_init__(self) -> None:
        for field_name in ("signal_id", "signal_type", "commitment_version_id", "normalizer_version"):
            _require_text(getattr(self, field_name), field_name)
        if not self.evidence_ids or any(not isinstance(item, str) or not item.strip() for item in self.evidence_ids):
            raise SchemaValidationError("signal.evidence_ids: at least one non-empty evidence ID required")
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise SchemaValidationError("signal.evidence_ids: duplicates are not allowed")
        object.__setattr__(self, "evidence_ids", tuple(self.evidence_ids))
        object.__setattr__(self, "event_at", parse_timestamp(self.event_at, "signal.event_at"))
        object.__setattr__(self, "recorded_at", parse_timestamp(self.recorded_at, "signal.recorded_at"))
        if self.recorded_at < self.event_at:
            raise SchemaValidationError("signal.recorded_at cannot precede event_at")
        if not isinstance(self.review_state, ReviewState):
            try:
                object.__setattr__(self, "review_state", ReviewState(self.review_state))
            except ValueError as exc:
                raise SchemaValidationError("signal.review_state: unsupported state") from exc
        if self.review_state != ReviewState.PENDING:
            _require_text(self.review_decision_id, "signal.review_decision_id")
        elif self.review_decision_id is not None:
            _require_text(self.review_decision_id, "signal.review_decision_id")
        if not isinstance(self.payload, Mapping):
            raise SchemaValidationError("signal.payload: mapping required")
        object.__setattr__(self, "payload", _freeze_json(_json_safe(self.payload, "signal.payload")))

    def to_dict(self) -> dict[str, Any]:
        return {
            "signal_id": self.signal_id,
            "signal_type": self.signal_type,
            "commitment_version_id": self.commitment_version_id,
            "evidence_ids": list(self.evidence_ids),
            "event_at": format_timestamp(self.event_at),
            "recorded_at": format_timestamp(self.recorded_at),
            "review_state": self.review_state.value,
            "payload": dict(self.payload),
            "normalizer_version": self.normalizer_version,
            "review_decision_id": self.review_decision_id,
        }


@dataclass(frozen=True)
class EvidenceCoverageContract:
    coverage_contract_id: str
    commitment_version_id: str
    scope_id: str
    interval_start: datetime | str
    interval_end: datetime | str
    source_ids: tuple[str, ...]
    expected_record_classes: tuple[str, ...]
    complete: bool
    completeness_assertion: str
    source_owner_attestation_id: str | None
    reviewer_approval_id: str | None
    data_watermark: datetime | str | None
    recorded_at: datetime | str
    review_state: ReviewState = ReviewState.ADMITTED
    known_gaps: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for field_name in ("coverage_contract_id", "commitment_version_id", "scope_id", "completeness_assertion"):
            _require_text(getattr(self, field_name), field_name)
        start = parse_timestamp(self.interval_start, "coverage.interval_start")
        end = parse_timestamp(self.interval_end, "coverage.interval_end")
        if start >= end:
            raise SchemaValidationError("coverage interval_start must be earlier than interval_end")
        object.__setattr__(self, "interval_start", start)
        object.__setattr__(self, "interval_end", end)
        object.__setattr__(self, "recorded_at", parse_timestamp(self.recorded_at, "coverage.recorded_at"))
        if self.data_watermark is not None:
            object.__setattr__(self, "data_watermark", parse_timestamp(self.data_watermark, "coverage.data_watermark"))
            if self.data_watermark > self.recorded_at:
                raise SchemaValidationError("coverage.data_watermark cannot be later than recorded_at")
        if not isinstance(self.complete, bool):
            raise SchemaValidationError("coverage.complete: boolean required")
        if not isinstance(self.review_state, ReviewState):
            try:
                object.__setattr__(self, "review_state", ReviewState(self.review_state))
            except ValueError as exc:
                raise SchemaValidationError("coverage.review_state: unsupported state") from exc
        if any(not isinstance(item, str) or not item.strip() for item in self.source_ids):
            raise SchemaValidationError("coverage.source_ids: non-empty strings required")
        if any(not isinstance(item, str) or not item.strip() for item in self.expected_record_classes):
            raise SchemaValidationError("coverage.expected_record_classes: non-empty strings required")
        if any(not isinstance(item, str) or not item.strip() for item in self.known_gaps):
            raise SchemaValidationError("coverage.known_gaps: non-empty strings required")
        object.__setattr__(self, "source_ids", tuple(self.source_ids))
        object.__setattr__(self, "expected_record_classes", tuple(self.expected_record_classes))
        object.__setattr__(self, "known_gaps", tuple(self.known_gaps))
        if len(set(self.source_ids)) != len(self.source_ids):
            raise SchemaValidationError("coverage.source_ids: duplicates are not allowed")
        if self.complete:
            if self.known_gaps:
                raise SchemaValidationError("complete coverage cannot declare known_gaps")
            if not self.source_ids or not self.expected_record_classes:
                raise SchemaValidationError("complete coverage requires source IDs and expected record classes")
            _require_text(self.source_owner_attestation_id, "source_owner_attestation_id")
            _require_text(self.reviewer_approval_id, "reviewer_approval_id")
            if self.data_watermark is None:
                raise SchemaValidationError("complete coverage requires data_watermark")

    def to_dict(self) -> dict[str, Any]:
        return {
            "coverage_contract_id": self.coverage_contract_id,
            "commitment_version_id": self.commitment_version_id,
            "scope_id": self.scope_id,
            "interval_start": format_timestamp(self.interval_start),
            "interval_end": format_timestamp(self.interval_end),
            "source_ids": list(self.source_ids),
            "expected_record_classes": list(self.expected_record_classes),
            "complete": self.complete,
            "completeness_assertion": self.completeness_assertion,
            "source_owner_attestation_id": self.source_owner_attestation_id,
            "reviewer_approval_id": self.reviewer_approval_id,
            "data_watermark": format_timestamp(self.data_watermark) if self.data_watermark else None,
            "recorded_at": format_timestamp(self.recorded_at),
            "review_state": self.review_state.value,
            "known_gaps": list(self.known_gaps),
        }


@dataclass(frozen=True)
class Assessment:
    assessment_id: str
    commitment_version_id: str
    commitment_sha256: str
    as_of: datetime
    ruleset_version: str
    primary_status: PrimaryStatus
    commitment_state: str
    execution_state: ExecutionState
    blocker_attribution: BlockerAttribution
    timing_state: TimingState
    coverage_state: CoverageState
    coverage_contract_id: str | None
    coverage_limits: tuple[str, ...]
    reason_codes: tuple[str, ...]
    missing: tuple[str, ...]
    conflicts: tuple[str, ...]
    evidence_ids_used: tuple[str, ...]
    signal_ids_used: tuple[str, ...]
    execution_quantity: int
    target_quantity: int
    assessment_input_hash: str
    verdict_hash: str

    def to_dict(self, *, include_verdict_hash: bool = True) -> dict[str, Any]:
        data = {
            "schema_version": "assessment/0.1",
            "assessment_id": self.assessment_id,
            "commitment_version_id": self.commitment_version_id,
            "commitment_sha256": self.commitment_sha256,
            "as_of": format_timestamp(self.as_of),
            "ruleset_version": self.ruleset_version,
            "primary_status": self.primary_status.value,
            "dimensions": {
                "commitment_state": self.commitment_state,
                "execution_state": self.execution_state.value,
                "blocker_attribution": self.blocker_attribution.value,
                "timing_state": self.timing_state.value,
            },
            "coverage": {
                "state": self.coverage_state.value,
                "contract_id": self.coverage_contract_id,
                "limits": list(self.coverage_limits),
            },
            "reason_codes": list(self.reason_codes),
            "missing": list(self.missing),
            "conflicts": list(self.conflicts),
            "evidence_ids_used": list(self.evidence_ids_used),
            "signal_ids_used": list(self.signal_ids_used),
            "execution_quantity": self.execution_quantity,
            "target_quantity": self.target_quantity,
            "assessment_input_hash": self.assessment_input_hash,
        }
        if include_verdict_hash:
            data["verdict_hash"] = self.verdict_hash
        return data


def commitment_digest(commitment: FrozenCommitment) -> str:
    return sha256_hex(commitment.payload_dict())


def seal_commitment(commitment: FrozenCommitment) -> FrozenCommitment:
    """Return a copy with content_sha256 bound to its canonical C0 payload."""
    digest = commitment_digest(commitment)
    return replace(commitment, content_sha256=digest)


def validate_commitment(commitment: FrozenCommitment) -> None:
    if not isinstance(commitment, FrozenCommitment):
        raise SchemaValidationError("commitment: FrozenCommitment required")
    if commitment.content_sha256 is None:
        raise SchemaValidationError("commitment.content_sha256: required; use seal_commitment()")
    if commitment_digest(commitment) != commitment.content_sha256:
        raise SchemaValidationError("commitment.content_sha256: digest mismatch")


def validate_evidence(evidence: EvidenceRecord) -> None:
    if not isinstance(evidence, EvidenceRecord):
        raise SchemaValidationError("evidence item: EvidenceRecord required")


def validate_signal(signal: NormalizedSignal) -> None:
    if not isinstance(signal, NormalizedSignal):
        raise SchemaValidationError("signal item: NormalizedSignal required")
    if signal.signal_type not in {item.value for item in SignalType}:
        if signal.review_state != ReviewState.QUARANTINED:
            raise SchemaValidationError("unknown signal types must be quarantined")
        return

    payload = signal.payload
    if signal.signal_type == SignalType.EXECUTION_STARTED.value:
        _require_text(payload.get("execution_event_key"), "signal.payload.execution_event_key")
        _require_text(payload.get("unit_code"), "signal.payload.unit_code")
        _require_text(payload.get("scope_id"), "signal.payload.scope_id")
    elif signal.signal_type in (SignalType.EXECUTION_PROGRESSED.value, SignalType.EXECUTION_COMPLETED.value):
        _require_text(payload.get("execution_event_key"), "signal.payload.execution_event_key")
        _require_int(payload.get("quantity"), "signal.payload.quantity", minimum=0)
        _require_text(payload.get("unit_code"), "signal.payload.unit_code")
        _require_text(payload.get("scope_id"), "signal.payload.scope_id")
    elif signal.signal_type == SignalType.EXECUTION_REVERSED.value:
        _require_text(payload.get("reverses_execution_event_key"), "signal.payload.reverses_execution_event_key")
    elif signal.signal_type == SignalType.COMMITMENT_SUSPENDED.value:
        _require_text(payload.get("suspension_id"), "signal.payload.suspension_id")
        _require_text(payload.get("authority_reference"), "signal.payload.authority_reference")
    elif signal.signal_type == SignalType.COMMITMENT_RESUMED.value:
        _require_text(payload.get("suspension_id"), "signal.payload.suspension_id")
        _require_text(payload.get("authority_reference"), "signal.payload.authority_reference")
    elif signal.signal_type == SignalType.COMMITMENT_WITHDRAWN.value:
        _require_text(payload.get("authority_reference"), "signal.payload.authority_reference")
    elif signal.signal_type == SignalType.EXECUTION_BLOCKED.value:
        _require_text(payload.get("blocker_id"), "signal.payload.blocker_id")
        _require_text(payload.get("affected_scope_id"), "signal.payload.affected_scope_id")
        if not isinstance(payload.get("causal_link_verified"), bool):
            raise SchemaValidationError("signal.payload.causal_link_verified: boolean required")
        attribution = payload.get("attribution", BlockerAttribution.UNKNOWN.value)
        try:
            BlockerAttribution(attribution)
        except ValueError as exc:
            raise SchemaValidationError("signal.payload.attribution: unsupported value") from exc
        _require_text(payload.get("affected_interval_start"), "signal.payload.affected_interval_start")
        start = parse_timestamp(payload["affected_interval_start"], "signal.payload.affected_interval_start")
        if start > signal.event_at:
            raise SchemaValidationError("blocker affected interval cannot begin after the signal event time")
        if payload.get("affected_interval_end") is not None:
            end = parse_timestamp(payload["affected_interval_end"], "signal.payload.affected_interval_end")
            if end <= start:
                raise SchemaValidationError("blocker affected interval end must be later than start")
        if payload.get("causal_link_verified"):
            _require_text(payload.get("causal_review_id"), "signal.payload.causal_review_id")
            if payload["causal_review_id"] != signal.review_decision_id:
                raise SchemaValidationError("causal_review_id must equal the signal review_decision_id")
    elif signal.signal_type == SignalType.EXECUTION_RESUMED.value:
        _require_text(payload.get("blocker_id"), "signal.payload.blocker_id")
