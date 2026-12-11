"""Shared cross-domain contracts for the CEE multi-profile platform.

These contracts provide common provenance, source-state, and result envelopes.
Domain evaluators keep their own decision semantics and may not overwrite one
another's statuses or interpretation rules.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
import re
from types import MappingProxyType
from typing import Any, Mapping

from .schema import canonical_bytes, parse_timestamp, sha256_hex


class PlatformContractError(ValueError):
    """Raised when a shared platform contract is invalid."""


class ProfileLifecycle(str, Enum):
    IMPLEMENTED = "implemented"
    EXPERIMENTAL = "experimental"
    REFERENCE_ONLY = "reference_only"
    PLANNED = "planned"


@dataclass(frozen=True)
class ProfileDescriptor:
    profile_id: str
    version: str
    domain: str
    name: str
    lifecycle: ProfileLifecycle
    purpose: str

    def __post_init__(self) -> None:
        for field_name in ("profile_id", "version", "domain", "name", "purpose"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise PlatformContractError(f"{field_name}: non-empty string required")
        if not isinstance(self.lifecycle, ProfileLifecycle):
            try:
                object.__setattr__(self, "lifecycle", ProfileLifecycle(self.lifecycle))
            except ValueError as exc:
                raise PlatformContractError("lifecycle: unsupported profile state") from exc

    @property
    def executable(self) -> bool:
        return self.lifecycle in {ProfileLifecycle.IMPLEMENTED, ProfileLifecycle.EXPERIMENTAL}

    def to_dict(self) -> dict[str, str | bool]:
        return {
            "profile_id": self.profile_id,
            "version": self.version,
            "domain": self.domain,
            "name": self.name,
            "lifecycle": self.lifecycle.value,
            "executable": self.executable,
            "purpose": self.purpose,
        }


BUILTIN_PROFILES: tuple[ProfileDescriptor, ...] = (
    ProfileDescriptor(
        profile_id="commitment.quantity_threshold",
        version="0.1",
        domain="commitment_assurance",
        name="Commitment Assurance",
        lifecycle=ProfileLifecycle.IMPLEMENTED,
        purpose="Deterministic assessment of a frozen quantity-threshold commitment.",
    ),
    ProfileDescriptor(
        profile_id="research.claim_source_review",
        version="0.1",
        domain="research_evidence_review",
        name="Research Claim-to-Source Review",
        lifecycle=ProfileLifecycle.EXPERIMENTAL,
        purpose="Deterministic lexical and numeric-anchor comparison of a claim with an admitted source text; not semantic entailment.",
    ),
    ProfileDescriptor(
        profile_id="historical.juncture_attention",
        version="2+3",
        domain="historical_signal_analysis",
        name="Historical Juncture and Attention Signals",
        lifecycle=ProfileLifecycle.REFERENCE_ONLY,
        purpose="Frozen Obama-juncture case-study methods; reusable patterns require a separately specified and validated adapter.",
    ),
)


def list_profiles() -> tuple[dict[str, str | bool], ...]:
    """Return stable metadata for all built-in domain profiles."""
    return tuple(profile.to_dict() for profile in BUILTIN_PROFILES)


def get_profile(profile_id: str) -> ProfileDescriptor:
    for profile in BUILTIN_PROFILES:
        if profile.profile_id == profile_id:
            return profile
    raise PlatformContractError(f"unknown profile_id: {profile_id}")


def require_executable_profile(profile_id: str) -> ProfileDescriptor:
    profile = get_profile(profile_id)
    if not profile.executable:
        raise PlatformContractError(
            f"profile {profile_id!r} is {profile.lifecycle.value} and cannot be executed as a product profile"
        )
    return profile


class SourceOutcome(str, Enum):
    VALID = "source_valid"
    EMPTY = "source_empty"
    UNAVAILABLE = "source_unavailable"
    FETCH_FAILED = "source_fetch_failed"
    EXTRACTION_FAILED = "source_extraction_failed"
    PARTIAL = "source_partial"
    NOT_CHECKED = "source_not_checked"


@dataclass(frozen=True)
class SourceObservation:
    """One observed source-ingestion outcome, kept distinct from evidence truth."""

    source_id: str
    outcome: SourceOutcome
    checked_at: datetime | str | None = None
    record_count: int | None = None
    extracted_char_count: int | None = None
    failure_code: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise PlatformContractError("source_id: non-empty string required")
        if not isinstance(self.outcome, SourceOutcome):
            try:
                object.__setattr__(self, "outcome", SourceOutcome(self.outcome))
            except ValueError as exc:
                raise PlatformContractError("outcome: unsupported source state") from exc

        if self.record_count is not None:
            _require_nonnegative_int(self.record_count, "record_count")
        if self.extracted_char_count is not None:
            _require_nonnegative_int(self.extracted_char_count, "extracted_char_count")
        if self.failure_code is not None and (not isinstance(self.failure_code, str) or not self.failure_code.strip()):
            raise PlatformContractError("failure_code: use null or a non-empty stable code")

        if self.checked_at is not None:
            object.__setattr__(self, "checked_at", parse_timestamp(self.checked_at, "source.checked_at"))

        if self.outcome == SourceOutcome.NOT_CHECKED:
            if any(value is not None for value in (self.checked_at, self.record_count, self.extracted_char_count, self.failure_code)):
                raise PlatformContractError("source_not_checked cannot carry check results")
        elif self.outcome in {SourceOutcome.UNAVAILABLE, SourceOutcome.FETCH_FAILED}:
            if self.checked_at is None or self.failure_code is None:
                raise PlatformContractError("unavailable/fetch_failed requires checked_at and failure_code")
            if self.record_count is not None or self.extracted_char_count is not None:
                raise PlatformContractError("unavailable/fetch_failed cannot claim observed record or text counts")
        elif self.outcome == SourceOutcome.EXTRACTION_FAILED:
            if self.checked_at is None or not self.record_count or self.extracted_char_count != 0 or self.failure_code is None:
                raise PlatformContractError("source_extraction_failed requires a fetched record, zero extracted chars, and failure_code")
        elif self.outcome == SourceOutcome.EMPTY:
            if self.checked_at is None or self.record_count != 0 or self.extracted_char_count != 0:
                raise PlatformContractError("source_empty requires checked_at and zero record/text counts")
            if self.failure_code is not None:
                raise PlatformContractError("source_empty is not a fetch failure")
        elif self.outcome == SourceOutcome.VALID:
            if self.checked_at is None or not self.record_count or not self.extracted_char_count:
                raise PlatformContractError("source_valid requires checked_at and positive record/text counts")
            if self.failure_code is not None:
                raise PlatformContractError("source_valid cannot carry failure_code")
        elif self.outcome == SourceOutcome.PARTIAL:
            if self.checked_at is None or not self.record_count or not self.extracted_char_count or self.failure_code is None:
                raise PlatformContractError("source_partial requires positive counts, checked_at, and failure_code")

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "outcome": self.outcome.value,
            "checked_at": _timestamp_or_none(self.checked_at),
            "record_count": self.record_count,
            "extracted_char_count": self.extracted_char_count,
            "failure_code": self.failure_code,
        }


class AssessmentRunStatus(str, Enum):
    COMPLETED = "completed"
    INCOMPLETE = "incomplete"
    INSUFFICIENT_INPUT = "insufficient_input"
    INVALID_INPUT = "invalid_input"
    FAILED = "failed"


@dataclass(frozen=True)
class AssessmentEnvelope:
    """Uniform audit envelope around a profile-specific result payload."""

    assessment_id: str
    profile_id: str
    profile_version: str
    run_status: AssessmentRunStatus
    as_of: datetime | str
    input_sha256: str
    result_payload: Mapping[str, Any]
    evidence_ids: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    output_sha256: str | None = None

    def __post_init__(self) -> None:
        for name in ("assessment_id", "profile_id", "profile_version"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise PlatformContractError(f"{name}: non-empty string required")
        if not isinstance(self.run_status, AssessmentRunStatus):
            try:
                object.__setattr__(self, "run_status", AssessmentRunStatus(self.run_status))
            except ValueError as exc:
                raise PlatformContractError("run_status: unsupported value") from exc
        object.__setattr__(self, "as_of", parse_timestamp(self.as_of, "assessment.as_of"))
        _require_sha256(self.input_sha256, "input_sha256")
        if not isinstance(self.result_payload, Mapping):
            raise PlatformContractError("result_payload: mapping required")
        # Canonical serialization rejects floats, mutable foreign objects, and non-JSON values.
        copied = _json_round_trip(self.result_payload)
        object.__setattr__(self, "result_payload", _deep_freeze(copied))
        for name in ("evidence_ids", "warnings", "limitations"):
            values = tuple(getattr(self, name))
            if any(not isinstance(item, str) or not item.strip() for item in values):
                raise PlatformContractError(f"{name}: entries must be non-empty strings")
            if len(values) != len(set(values)):
                raise PlatformContractError(f"{name}: duplicate entries are not allowed")
            object.__setattr__(self, name, values)
        if self.output_sha256 is not None:
            _require_sha256(self.output_sha256, "output_sha256")

    def payload_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "cee.assessment-envelope/0.1",
            "assessment_id": self.assessment_id,
            "profile_id": self.profile_id,
            "profile_version": self.profile_version,
            "run_status": self.run_status.value,
            "as_of": _timestamp_or_none(self.as_of),
            "input_sha256": self.input_sha256,
            "result_payload": _json_round_trip(self.result_payload),
            "evidence_ids": list(self.evidence_ids),
            "warnings": list(self.warnings),
            "limitations": list(self.limitations),
        }

    def to_dict(self, *, include_output_sha256: bool = True) -> dict[str, Any]:
        data = self.payload_dict()
        if include_output_sha256:
            data["output_sha256"] = self.output_sha256
        return data


def seal_assessment(envelope: AssessmentEnvelope) -> AssessmentEnvelope:
    """Bind the universal result envelope to its canonical output hash."""
    if not isinstance(envelope, AssessmentEnvelope):
        raise PlatformContractError("envelope: AssessmentEnvelope required")
    return replace(envelope, output_sha256=sha256_hex(envelope.payload_dict()))


def validate_assessment(envelope: AssessmentEnvelope) -> None:
    if not isinstance(envelope, AssessmentEnvelope):
        raise PlatformContractError("envelope: AssessmentEnvelope required")
    if envelope.output_sha256 is None:
        raise PlatformContractError("output_sha256: assessment must be sealed")
    expected = sha256_hex(envelope.payload_dict())
    if expected != envelope.output_sha256:
        raise PlatformContractError("output_sha256: digest mismatch")


def _require_nonnegative_int(value: Any, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PlatformContractError(f"{name}: integer >= 0 required")


def _require_sha256(value: Any, name: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise PlatformContractError(f"{name}: expected 64 lowercase hexadecimal characters")


def _timestamp_or_none(value: datetime | str | None) -> str | None:
    return parse_timestamp(value, "timestamp").isoformat(timespec="microseconds").replace("+00:00", "Z") if value is not None else None


def _json_round_trip(value: Any) -> Any:
    import json

    return json.loads(canonical_bytes(value).decode("utf-8"))


def _deep_freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: _deep_freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_deep_freeze(item) for item in value)
    return value
