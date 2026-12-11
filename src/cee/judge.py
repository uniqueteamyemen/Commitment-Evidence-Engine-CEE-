"""Pure deterministic judgment function for CEE v0.1."""

from __future__ import annotations

from datetime import datetime
import hashlib
from typing import Iterable, Sequence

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
    ReviewState,
    SignalType,
    TimingState,
    canonical_bytes,
    format_timestamp,
    parse_timestamp,
    validate_commitment,
    validate_evidence,
    validate_signal,
)


RULESET_VERSION = "judge/0.1"


def _sort_signals(signals: Iterable[NormalizedSignal]) -> list[NormalizedSignal]:
    return sorted(signals, key=lambda item: (item.event_at, item.recorded_at, item.signal_id))


def _lifecycle_event(signals: Sequence[NormalizedSignal], signal_type: str) -> NormalizedSignal | None:
    matching = [item for item in signals if item.signal_type == signal_type]
    return matching[-1] if matching else None


def _latest_active_event(
    signals: Sequence[NormalizedSignal],
    start_type: str,
    end_type: str,
    key: str | None = None,
) -> NormalizedSignal | None:
    starts = [item for item in signals if item.signal_type == start_type]
    ends = [item for item in signals if item.signal_type == end_type]
    active: list[NormalizedSignal] = []
    for start in starts:
        start_key = start.payload.get(key) if key else None
        ended = any(
            end.event_at >= start.event_at
            and (not key or end.payload.get(key) == start_key)
            for end in ends
        )
        if not ended:
            active.append(start)
    return active[-1] if active else None


def _unique(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(set(values)))


def _digest(value: object) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def judge(
    commitment: FrozenCommitment,
    evidence: Sequence[EvidenceRecord],
    signals: Sequence[NormalizedSignal],
    coverage: EvidenceCoverageContract | None,
    as_of: datetime | str,
    ruleset_version: str = RULESET_VERSION,
    successor_commitment: FrozenCommitment | None = None,
) -> Assessment:
    """Assess one frozen commitment at an explicit knowledge cutoff.

    This function is pure: it reads only arguments, does not consult a clock,
    network, filesystem, model, or mutable external state.
    """
    cutoff = parse_timestamp(as_of, "as_of")
    if not isinstance(ruleset_version, str) or not ruleset_version.strip():
        raise ValueError("ruleset_version must be a non-empty string")
    validate_commitment(commitment)
    # Future records are deliberately excluded before deeper validation so
    # that a later malformed record cannot alter a historical assessment.
    visible_input_evidence = [item for item in evidence if item.recorded_at <= cutoff]
    for item in visible_input_evidence:
        validate_evidence(item)
    visible_input_signals = [
        item for item in signals
        if item.commitment_version_id == commitment.version_id
        and item.recorded_at <= cutoff
        and item.event_at <= cutoff
    ]
    for item in visible_input_signals:
        validate_signal(item)
    if coverage is not None and not isinstance(coverage, EvidenceCoverageContract):
        raise TypeError("coverage must be EvidenceCoverageContract or None")
    if successor_commitment is not None and not isinstance(successor_commitment, FrozenCommitment):
        raise TypeError("successor_commitment must be FrozenCommitment or None")

    reasons: list[str] = []
    missing: list[str] = []
    conflicts: list[str] = []

    # Build unique indexes; conflicting duplicate IDs are not silently selected.
    evidence_by_id: dict[str, EvidenceRecord] = {}
    evidence_collision_ids: set[str] = set()
    for item in visible_input_evidence:
        previous = evidence_by_id.get(item.evidence_id)
        if previous is not None and previous.to_dict() != item.to_dict():
            conflicts.append(f"EVIDENCE_ID_COLLISION:{item.evidence_id}")
            evidence_collision_ids.add(item.evidence_id)
        else:
            evidence_by_id[item.evidence_id] = item

    execution_related_types = {
        SignalType.EXECUTION_STARTED.value,
        SignalType.EXECUTION_PROGRESSED.value,
        SignalType.EXECUTION_COMPLETED.value,
        SignalType.EXECUTION_REVERSED.value,
    }
    execution_conflicts: list[str] = []
    visible_signals: list[NormalizedSignal] = []
    quarantined_unknown = False
    signal_id_records: dict[str, NormalizedSignal] = {}
    for item in _sort_signals(visible_input_signals):
        prior_signal = signal_id_records.get(item.signal_id)
        if prior_signal is not None:
            if prior_signal.to_dict() != item.to_dict():
                code = f"SIGNAL_ID_COLLISION:{item.signal_id}"
                conflicts.append(code)
                if item.signal_type in execution_related_types or prior_signal.signal_type in execution_related_types:
                    execution_conflicts.append(code)
            continue
        signal_id_records[item.signal_id] = item
        if item.review_state == ReviewState.QUARANTINED:
            if item.signal_type not in {s.value for s in SignalType}:
                quarantined_unknown = True
                reasons.append(f"UNKNOWN_SIGNAL_QUARANTINED:{item.signal_id}")
            else:
                reasons.append(f"KNOWN_SIGNAL_QUARANTINED:{item.signal_id}")
            continue
        if item.review_state != ReviewState.ADMITTED:
            if item.review_state == ReviewState.DISPUTED:
                code = f"SIGNAL_DISPUTED:{item.signal_id}"
                conflicts.append(code)
                if item.signal_type in execution_related_types:
                    execution_conflicts.append(code)
            elif item.review_state == ReviewState.PENDING:
                reasons.append(f"SIGNAL_PENDING_REVIEW:{item.signal_id}")
            elif item.review_state == ReviewState.REJECTED:
                reasons.append(f"SIGNAL_REJECTED:{item.signal_id}")
            continue
        linked = [evidence_by_id.get(evidence_id) for evidence_id in item.evidence_ids]
        if any(record is None for record in linked):
            code = f"SIGNAL_EVIDENCE_MISSING:{item.signal_id}"
            missing.append(code)
            if item.signal_type in execution_related_types:
                execution_conflicts.append(code)
            continue
        if any(record.recorded_at > cutoff for record in linked if record is not None):
            # The signal cannot make later-recorded evidence visible retroactively.
            reasons.append(f"RECORD_NOT_VISIBLE_AT_AS_OF:{item.signal_id}")
            continue
        if any(item.recorded_at < record.recorded_at for record in linked if record is not None):
            code = f"SIGNAL_PRECEDES_EVIDENCE_RECORD:{item.signal_id}"
            conflicts.append(code)
            if item.signal_type in execution_related_types:
                execution_conflicts.append(code)
            continue
        if any(evidence_id in evidence_collision_ids for evidence_id in item.evidence_ids):
            code = f"EVIDENCE_ID_COLLISION_FOR_SIGNAL:{item.signal_id}"
            conflicts.append(code)
            if item.signal_type in execution_related_types:
                execution_conflicts.append(code)
            continue
        if any(record.review_state == ReviewState.DISPUTED for record in linked if record is not None):
            code = f"EVIDENCE_DISPUTED_FOR_SIGNAL:{item.signal_id}"
            conflicts.append(code)
            if item.signal_type in execution_related_types:
                execution_conflicts.append(code)
            continue
        if any(record.review_state != ReviewState.ADMITTED for record in linked if record is not None):
            reasons.append(f"SIGNAL_LINKS_NON_ADMITTED_EVIDENCE:{item.signal_id}")
            continue
        visible_signals.append(item)

    if quarantined_unknown:
        reasons.append("UNKNOWN_SIGNAL_QUARANTINED")

    # The frozen source itself must be present, admitted, and visible.
    source_evidence = evidence_by_id.get(commitment.source_evidence_id)
    source_is_admitted = bool(
        source_evidence
        and source_evidence.review_state == ReviewState.ADMITTED
        and source_evidence.artifact_sha256 == commitment.source_artifact_sha256
        and source_evidence.recorded_at <= commitment.recorded_at
        and source_evidence.recorded_at <= cutoff
    )
    source_is_disputed = bool(source_evidence and source_evidence.review_state == ReviewState.DISPUTED)
    if source_is_disputed:
        conflicts.append("C0_SOURCE_EVIDENCE_DISPUTED")
    elif not source_is_admitted:
        missing.append("C0_SOURCE_EVIDENCE_NOT_ADMITTED_OR_NOT_VISIBLE")

    if not commitment.approved:
        missing.append("C0_NOT_APPROVED")
    if commitment.authenticity == CommitmentAuthenticity.DISPUTED:
        conflicts.append("C0_MATERIAL_DISPUTE")
    elif commitment.authenticity == CommitmentAuthenticity.UNVERIFIED:
        missing.append("C0_AUTHENTICITY_UNVERIFIED")
    if commitment.recorded_at > cutoff:
        missing.append("C0_NOT_VISIBLE_AT_AS_OF")

    # Filter execution and lifecycle events to records that are semantically relevant.
    lifecycle = visible_signals
    close_events = [
        item for item in lifecycle
        if item.signal_type == SignalType.COMMITMENT_WITHDRAWN.value
    ]
    close_event = close_events[0] if close_events else None
    withdrawn = close_event

    # Supersession is proven by the successor C0 itself, never by a standalone
    # event claim. A successor recorded after the cutoff is invisible here.
    visible_successor = None
    successor_source_is_admitted = False
    successor_is_valid = False
    if successor_commitment is not None and successor_commitment.recorded_at <= cutoff:
        validate_commitment(successor_commitment)
        visible_successor = successor_commitment
        if (
            successor_commitment.commitment_id != commitment.commitment_id
            or successor_commitment.version_id == commitment.version_id
            or successor_commitment.supersedes != commitment.version_id
        ):
            conflicts.append("SUCCESSOR_C0_RELATION_INVALID")
        else:
            successor_source = evidence_by_id.get(successor_commitment.source_evidence_id)
            successor_source_is_admitted = bool(
                successor_source
                and successor_source.review_state == ReviewState.ADMITTED
                and successor_source.artifact_sha256 == successor_commitment.source_artifact_sha256
                and successor_source.recorded_at <= successor_commitment.recorded_at
            )
            if not successor_source_is_admitted:
                missing.append("SUCCESSOR_C0_SOURCE_EVIDENCE_NOT_ADMITTED_OR_NOT_VISIBLE")
            if not successor_commitment.approved:
                missing.append("SUCCESSOR_C0_NOT_APPROVED")
            if successor_commitment.authenticity == CommitmentAuthenticity.DISPUTED:
                conflicts.append("SUCCESSOR_C0_MATERIAL_DISPUTE")
            elif successor_commitment.authenticity == CommitmentAuthenticity.UNVERIFIED:
                missing.append("SUCCESSOR_C0_AUTHENTICITY_UNVERIFIED")
            successor_is_valid = bool(
                successor_source_is_admitted
                and successor_commitment.approved
                and successor_commitment.authenticity == CommitmentAuthenticity.VERIFIED
            )
    superseded = visible_successor if successor_is_valid else None
    if withdrawn and superseded:
        conflicts.append("CONFLICTING_COMMITMENT_TERMINAL_TRANSITIONS")

    # `approved_at` is the successor's valid-time boundary; it affects an
    # assessment only after the successor is visible at the knowledge cutoff.
    # A later-recorded successor therefore cannot alter earlier as_of results.
    closure_times = [item.event_at for item in (withdrawn,) if item is not None]
    if superseded is not None:
        closure_times.append(superseded.approved_at)
    close_time = min(closure_times) if closure_times else None

    execution_types = {
        SignalType.EXECUTION_STARTED.value,
        SignalType.EXECUTION_PROGRESSED.value,
        SignalType.EXECUTION_COMPLETED.value,
        SignalType.EXECUTION_REVERSED.value,
    }
    execution_signals = [
        item for item in visible_signals
        if (
            item.signal_type == SignalType.EXECUTION_REVERSED.value
            or (
                item.signal_type in execution_types
                and (close_time is None or item.event_at <= close_time)
            )
        )
    ]
    # Validate reversals and create the active quantity-event set.
    eligible_quantity_signals = [
        item for item in execution_signals
        if item.signal_type in (
            SignalType.EXECUTION_PROGRESSED.value,
            SignalType.EXECUTION_COMPLETED.value,
        )
        and commitment.criterion.interval_start <= item.event_at <= commitment.criterion.interval_end
        and item.payload.get("unit_code") == commitment.criterion.unit_code
        and item.payload.get("scope_id") == commitment.criterion.scope_id
    ]
    eligible_event_keys = {
        str(item.payload["execution_event_key"]): item
        for item in eligible_quantity_signals
    }
    all_visible_quantity_signals = [
        item for item in visible_signals
        if item.signal_type in (
            SignalType.EXECUTION_PROGRESSED.value,
            SignalType.EXECUTION_COMPLETED.value,
        )
    ]
    reversed_event_keys: set[str] = set()
    for item in execution_signals:
        if item.signal_type == SignalType.EXECUTION_REVERSED.value:
            event_key = str(item.payload.get("reverses_execution_event_key"))
            target = eligible_event_keys.get(event_key)
            if target is None:
                candidates = [
                    candidate for candidate in all_visible_quantity_signals
                    if candidate.payload.get("execution_event_key") == event_key
                ]
                if (
                    candidates
                    and close_time is not None
                    and all(
                        candidate.event_at <= item.event_at
                        and candidate.recorded_at <= item.recorded_at
                        and candidate.event_at > close_time
                        for candidate in candidates
                    )
                ):
                    reasons.append(f"REVERSAL_TARGET_AFTER_COMMITMENT_CLOSURE:{item.signal_id}")
                elif candidates and all(
                    candidate.event_at <= item.event_at and candidate.recorded_at <= item.recorded_at
                    for candidate in candidates
                ):
                    # The target exists but is outside this criterion's unit,
                    # scope, or time interval. It is not a conflict for this C0.
                    reasons.append(f"REVERSAL_TARGET_OUT_OF_SCOPE:{item.signal_id}")
                else:
                    code = f"INVALID_EXECUTION_REVERSAL:{item.signal_id}"
                    conflicts.append(code)
                    execution_conflicts.append(code)
            elif target.event_at > item.event_at or target.recorded_at > item.recorded_at:
                code = f"INVALID_EXECUTION_REVERSAL:{item.signal_id}"
                conflicts.append(code)
                execution_conflicts.append(code)
            else:
                reversed_event_keys.add(event_key)

    event_by_key: dict[str, tuple[dict, NormalizedSignal]] = {}
    for item in execution_signals:
        if item.signal_type not in (
            SignalType.EXECUTION_PROGRESSED.value,
            SignalType.EXECUTION_COMPLETED.value,
        ):
            continue
        payload = dict(item.payload)
        event_key = str(payload["execution_event_key"])
        if event_key in reversed_event_keys:
            continue
        if item.event_at < commitment.criterion.interval_start or item.event_at > commitment.criterion.interval_end:
            continue
        if payload["unit_code"] != commitment.criterion.unit_code or payload["scope_id"] != commitment.criterion.scope_id:
            # An out-of-scope record is preserved, but cannot be counted.
            reasons.append(f"EXECUTION_EVENT_OUT_OF_SCOPE:{item.signal_id}")
            continue
        previous = event_by_key.get(event_key)
        if previous is not None:
            prior_signature = (previous[0], format_timestamp(previous[1].event_at))
            current_signature = (payload, format_timestamp(item.event_at))
            if prior_signature != current_signature:
                code = f"DUPLICATE_EXECUTION_EVENT_CONFLICT:{event_key}"
                conflicts.append(code)
                execution_conflicts.append(code)
            else:
                reasons.append(f"DUPLICATE_EXECUTION_EVENT_IDEMPOTENT:{event_key}")
            continue
        event_by_key[event_key] = (payload, item)

    execution_quantity = sum(entry[0]["quantity"] for entry in event_by_key.values())
    target_quantity = commitment.criterion.target_quantity
    start_signals = [
        item for item in execution_signals
        if item.signal_type == SignalType.EXECUTION_STARTED.value
        and commitment.criterion.interval_start <= item.event_at <= commitment.criterion.interval_end
        and item.payload.get("unit_code") == commitment.criterion.unit_code
        and item.payload.get("scope_id") == commitment.criterion.scope_id
    ]
    for item in execution_signals:
        if item.signal_type == SignalType.EXECUTION_STARTED.value and item not in start_signals:
            reasons.append(f"EXECUTION_START_OUT_OF_SCOPE:{item.signal_id}")
    has_start = bool(start_signals)
    had_reversal = bool(reversed_event_keys)

    if execution_conflicts:
        execution_state = ExecutionState.UNKNOWN
    elif execution_quantity >= target_quantity:
        execution_state = ExecutionState.COMPLETED
    elif execution_quantity > 0:
        execution_state = ExecutionState.PARTIAL
    elif has_start:
        execution_state = ExecutionState.STARTED
    elif had_reversal:
        execution_state = ExecutionState.REVERSED
    else:
        execution_state = ExecutionState.NOT_OBSERVED

    # Commitment lifecycle: active suspension, withdrawal, and supersession.
    active_suspension = _latest_active_event(
        lifecycle,
        SignalType.COMMITMENT_SUSPENDED.value,
        SignalType.COMMITMENT_RESUMED.value,
        key="suspension_id",
    )
    # `withdrawn` and `superseded` were resolved before execution filtering.

    commitment_state = "verified"
    if commitment.authenticity == CommitmentAuthenticity.DISPUTED or source_is_disputed:
        commitment_state = "disputed"
    elif not commitment.approved or commitment.authenticity == CommitmentAuthenticity.UNVERIFIED or not source_is_admitted:
        commitment_state = "unverified"
    elif withdrawn:
        commitment_state = "withdrawn"
    elif superseded:
        commitment_state = "superseded"

    # Determine a current blocker. It can only be active if its causal link was reviewed.
    block_signals = [item for item in lifecycle if item.signal_type == SignalType.EXECUTION_BLOCKED.value]
    active_blockers: list[NormalizedSignal] = []
    for blocker in block_signals:
        blocker_id = blocker.payload["blocker_id"]
        resumed = any(
            item.signal_type == SignalType.EXECUTION_RESUMED.value
            and item.payload.get("blocker_id") == blocker_id
            and item.event_at >= blocker.event_at
            for item in lifecycle
        )
        if not resumed:
            if (
                blocker.payload.get("causal_link_verified") is True
                and blocker.payload.get("affected_scope_id") == commitment.criterion.scope_id
                and blocker.payload.get("causal_review_id")
                and parse_timestamp(blocker.payload["affected_interval_start"], "blocker.affected_interval_start") <= commitment.criterion.interval_end
                and (
                    blocker.payload.get("affected_interval_end") is None
                    or parse_timestamp(blocker.payload["affected_interval_end"], "blocker.affected_interval_end") >= commitment.criterion.interval_start
                )
                and parse_timestamp(blocker.payload["affected_interval_start"], "blocker.affected_interval_start") <= cutoff
                and (
                    blocker.payload.get("affected_interval_end") is None
                    or cutoff < parse_timestamp(blocker.payload["affected_interval_end"], "blocker.affected_interval_end")
                )
            ):
                active_blockers.append(blocker)
            else:
                reasons.append(f"BLOCKER_CAUSAL_LINK_MISSING:{blocker.signal_id}")
    blocker = active_blockers[-1] if active_blockers else None
    blocker_attributions = {
        BlockerAttribution(item.payload.get("attribution", "unknown"))
        for item in active_blockers
    }
    if len(blocker_attributions) == 1:
        blocker_attribution = next(iter(blocker_attributions))
    else:
        # Separate blockers are not proof of jointly shared responsibility.
        # `shared` must be explicitly supported in an individual reviewed finding.
        blocker_attribution = BlockerAttribution.UNKNOWN
    if len(active_blockers) > 1:
        reasons.append("MULTIPLE_ACTIVE_CAUSAL_BLOCKERS")
        if len(blocker_attributions) > 1:
            reasons.append("MULTIPLE_BLOCKER_ATTRIBUTION_REQUIRES_JOINT_EVIDENCE")

    if active_suspension:
        timing_state = TimingState.SUSPENDED
    elif commitment.due_at is None:
        timing_state = TimingState.UNKNOWN
    elif cutoff < commitment.due_at:
        timing_state = TimingState.NOT_DUE
    elif cutoff == commitment.due_at:
        timing_state = TimingState.DUE_OPEN
    else:
        timing_state = TimingState.OVERDUE

    # Coverage is descriptive and bounded; it never turns absence into abandonment.
    coverage_state = CoverageState.UNKNOWN
    coverage_id = None
    coverage_limits: list[str] = []
    coverage_digest_payload = None
    if coverage is not None and coverage.recorded_at <= cutoff:
        coverage_id = coverage.coverage_contract_id
        coverage_digest_payload = coverage.to_dict()
        commitment_matches = coverage.commitment_version_id == commitment.version_id
        scope_matches = coverage.scope_id == commitment.criterion.scope_id
        required_coverage_end = min(cutoff, commitment.criterion.interval_end)
        coverage_applicable = cutoff >= commitment.criterion.interval_start
        interval_covers = (
            coverage_applicable
            and coverage.interval_start <= commitment.criterion.interval_start
            and coverage.interval_end >= required_coverage_end
        )
        if not coverage_applicable:
            coverage_limits.append("COVERAGE_NOT_YET_APPLICABLE")
        watermark_covers = bool(
            coverage.data_watermark is not None
            and coverage.data_watermark >= required_coverage_end
            and coverage.data_watermark <= cutoff
        )
        approved = coverage.review_state == ReviewState.ADMITTED
        if not commitment_matches:
            coverage_limits.append("COVERAGE_COMMITMENT_MISMATCH")
        if not scope_matches:
            coverage_limits.append("COVERAGE_SCOPE_MISMATCH")
        if not interval_covers:
            coverage_limits.append("COVERAGE_INTERVAL_INCOMPLETE")
        if not watermark_covers:
            coverage_limits.append("COVERAGE_WATERMARK_INCOMPLETE")
        if not approved:
            coverage_limits.append("COVERAGE_NOT_APPROVED")
        if coverage.complete and approved and commitment_matches and scope_matches and interval_covers and watermark_covers:
            coverage_state = CoverageState.COMPLETE
        else:
            coverage_state = CoverageState.INCOMPLETE
    else:
        # A contract created after the cutoff is indistinguishable from no
        # contract at that historical point; even its existence is not exposed.
        coverage_limits.append("NO_EVIDENCE_COVERAGE_CONTRACT")

    # Primary status follows the normative truth table. Completion is evaluated
    # before timing and lifecycle closure to preserve proven prior fulfillment.
    if conflicts:
        primary_status = PrimaryStatus.DISPUTED
        reasons.append("EVIDENCE_CONFLICT_UNRESOLVED")
    elif missing or not commitment.approved or commitment.authenticity != CommitmentAuthenticity.VERIFIED:
        primary_status = PrimaryStatus.INSUFFICIENT
    elif execution_state == ExecutionState.COMPLETED:
        primary_status = PrimaryStatus.FULFILLED
        reasons.append("FULL_CRITERION_MET")
    elif withdrawn is not None:
        primary_status = PrimaryStatus.WITHDRAWN
        reasons.append("COMMITMENT_WITHDRAWN")
    elif superseded is not None:
        primary_status = PrimaryStatus.SUPERSEDED
        reasons.append("COMMITMENT_SUPERSEDED")
    elif active_suspension is not None:
        primary_status = PrimaryStatus.SUSPENDED
        reasons.append("COMMITMENT_SUSPENDED")
    elif execution_state == ExecutionState.PARTIAL:
        primary_status = PrimaryStatus.PARTIALLY_FULFILLED
        reasons.append("PARTIAL_CRITERION_MET")
    elif blocker is not None:
        primary_status = PrimaryStatus.BLOCKED
        reasons.append("BLOCKER_CAUSAL_LINK_VERIFIED")
    elif execution_state == ExecutionState.STARTED:
        primary_status = PrimaryStatus.IN_PROGRESS
    elif timing_state == TimingState.NOT_DUE:
        primary_status = PrimaryStatus.NOT_DUE
    elif timing_state == TimingState.DUE_OPEN:
        primary_status = PrimaryStatus.OPEN
    elif timing_state == TimingState.OVERDUE and execution_state in (ExecutionState.NOT_OBSERVED, ExecutionState.REVERSED):
        primary_status = PrimaryStatus.OVERDUE_UNVERIFIED
        reasons.append("NO_ADMITTED_EXECUTION_SIGNAL")
    else:
        primary_status = PrimaryStatus.INSUFFICIENT
        if timing_state == TimingState.UNKNOWN:
            missing.append("DUE_DATE_MISSING")
        if execution_state == ExecutionState.UNKNOWN:
            missing.append("EXECUTION_STATE_UNKNOWN")

    if commitment.authenticity == CommitmentAuthenticity.UNVERIFIED:
        reasons.append("C0_AUTHENTICITY_UNVERIFIED")
    if not source_is_admitted:
        reasons.append("C0_SOURCE_EVIDENCE_NOT_ADMITTED_OR_NOT_VISIBLE")
    if quarantined_unknown:
        reasons.append("UNKNOWN_SIGNAL_QUARANTINED")

    used_signals = [item for item in visible_signals if item.signal_id in {
        *(entry[1].signal_id for entry in event_by_key.values()),
        *(item.signal_id for item in lifecycle),
        *(item.signal_id for item in block_signals),
    }]
    used_evidence_ids = {commitment.source_evidence_id}
    if superseded is not None and successor_commitment is not None:
        used_evidence_ids.add(successor_commitment.source_evidence_id)
    for item in used_signals:
        used_evidence_ids.update(item.evidence_ids)
    used_signals = sorted({item.signal_id: item for item in used_signals}.values(), key=lambda item: item.signal_id)

    # Bind all relevant records visible at the cutoff, including rejected or
    # quarantined candidates that affected reason/conflict reporting. Future
    # records are absent from this structure by construction.
    input_evidence_records: dict[str, dict] = {}
    input_signal_records: dict[str, dict] = {}
    for item in visible_input_evidence:
        if item.evidence_id == commitment.source_evidence_id or any(item.evidence_id in signal.evidence_ids for signal in visible_input_signals):
            payload = item.to_dict()
            input_evidence_records[_digest(payload)] = payload
    if visible_successor is not None:
        successor_source_record = evidence_by_id.get(visible_successor.source_evidence_id)
        if successor_source_record is not None:
            payload = successor_source_record.to_dict()
            input_evidence_records[_digest(payload)] = payload
    for item in visible_input_signals:
        payload = item.to_dict()
        input_signal_records[_digest(payload)] = payload
    input_payload = {
        "commitment": commitment.to_dict(),
        "successor_commitment": visible_successor.to_dict() if visible_successor is not None else None,
        "evidence": sorted(input_evidence_records.values(), key=lambda item: (item["evidence_id"], item["artifact_sha256"], item["recorded_at"])),
        "signals": sorted(input_signal_records.values(), key=lambda item: (item["signal_id"], item["signal_type"], item["recorded_at"])),
        "coverage": coverage_digest_payload if coverage_digest_payload else None,
        "as_of": format_timestamp(cutoff),
        "ruleset_version": ruleset_version,
        "schema_version": "assessment/0.1",
    }
    assessment_input_hash = _digest(input_payload)

    reason_codes = _unique(reasons)
    missing_values = _unique(missing)
    conflict_values = _unique(conflicts)
    assessment_payload = {
        "schema_version": "assessment/0.1",
        "commitment_version_id": commitment.version_id,
        "commitment_sha256": commitment.content_sha256,
        "as_of": format_timestamp(cutoff),
        "ruleset_version": ruleset_version,
        "primary_status": primary_status.value,
        "dimensions": {
            "commitment_state": commitment_state,
            "execution_state": execution_state.value,
            "blocker_attribution": blocker_attribution.value,
            "timing_state": timing_state.value,
        },
        "coverage": {
            "state": coverage_state.value,
            "contract_id": coverage_id,
            "limits": list(_unique(coverage_limits)),
        },
        "reason_codes": list(reason_codes),
        "missing": list(missing_values),
        "conflicts": list(conflict_values),
        "evidence_ids_used": sorted(used_evidence_ids),
        "signal_ids_used": [item.signal_id for item in used_signals],
        "execution_quantity": execution_quantity,
        "target_quantity": target_quantity,
        "assessment_input_hash": assessment_input_hash,
    }
    verdict_hash = _digest(assessment_payload)
    assessment_id = f"asmt_{verdict_hash[:20]}"

    return Assessment(
        assessment_id=assessment_id,
        commitment_version_id=commitment.version_id,
        commitment_sha256=commitment.content_sha256,
        as_of=cutoff,
        ruleset_version=ruleset_version,
        primary_status=primary_status,
        commitment_state=commitment_state,
        execution_state=execution_state,
        blocker_attribution=blocker_attribution,
        timing_state=timing_state,
        coverage_state=coverage_state,
        coverage_contract_id=coverage_id,
        coverage_limits=_unique(coverage_limits),
        reason_codes=reason_codes,
        missing=missing_values,
        conflicts=conflict_values,
        evidence_ids_used=tuple(sorted(used_evidence_ids)),
        signal_ids_used=tuple(item.signal_id for item in used_signals),
        execution_quantity=execution_quantity,
        target_quantity=target_quantity,
        assessment_input_hash=assessment_input_hash,
        verdict_hash=verdict_hash,
    )
