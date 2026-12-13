"""Persisted execution path for the existing commitment quantity-threshold profile."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Sequence
from uuid import uuid4

from ..evidence.service import EvidenceService
from ..judge import RULESET_VERSION
from ..platform import require_executable_profile, seal_assessment
from ..runtime.contracts import RunEvidenceRef, RunManifest
from ..schema import (
    EvidenceRecord,
    FrozenCommitment,
    ReviewState,
    canonical_bytes,
    format_timestamp,
    parse_timestamp,
    sha256_hex,
    validate_commitment,
)
from .commitment import assess_commitment
from .commitment_bindings import build_commitment_signals
from ..runtime.repository import (
    ProfileRunRepository,
    RunArtifactLineageError,
    RunCaseNotFoundError,
    RunEvidenceNotFoundError,
    RunNormalizationNotFoundError,
)


class ProfileRunInputError(ValueError):
    """The profile run request does not satisfy the selected profile contract."""


class ProfileRunIntegrityError(RuntimeError):
    """Persisted evidence or normalization provenance is inconsistent."""


class ProfileRunConfigurationError(RuntimeError):
    """Required deployment configuration for reproducible runs is missing or invalid."""


def _domain_review_state(row: Any, *, as_of: datetime, source_cutoff: datetime | None = None) -> tuple[ReviewState, str | None]:
    raw_state = row.review_state
    reviewed_at = row.reviewed_at
    decision_visible = bool(
        reviewed_at is not None
        and parse_timestamp(reviewed_at, "evidence.reviewed_at") <= as_of
        and (source_cutoff is None or parse_timestamp(reviewed_at, "evidence.reviewed_at") <= source_cutoff)
    )
    if raw_state == "accepted" and decision_visible:
        if not row.decision_id:
            raise ProfileRunIntegrityError("accepted evidence is missing its decision_id")
        return ReviewState.ADMITTED, row.decision_id
    if raw_state == "rejected" and decision_visible:
        if not row.decision_id:
            raise ProfileRunIntegrityError("rejected evidence is missing its decision_id")
        return ReviewState.REJECTED, row.decision_id
    if raw_state == "disputed" and decision_visible:
        if not row.decision_id:
            raise ProfileRunIntegrityError("disputed evidence is missing its decision_id")
        return ReviewState.DISPUTED, row.decision_id
    if raw_state == "quarantined" and decision_visible:
        if not row.decision_id:
            raise ProfileRunIntegrityError("quarantined evidence is missing its decision_id")
        return ReviewState.QUARANTINED, row.decision_id
    if raw_state in {"pending", "accepted", "rejected", "disputed", "quarantined"}:
        return ReviewState.PENDING, None
    raise ProfileRunIntegrityError(f"unsupported persisted evidence review_state: {raw_state!r}")


class CommitmentProfileRunService:
    """Connect approved evidence normalizations to the unchanged commitment judge."""

    PROFILE_ID = "commitment.quantity_threshold"

    def __init__(
        self,
        *,
        repository: ProfileRunRepository,
        evidence_service: EvidenceService,
        software_commit_sha: str | None,
    ) -> None:
        self.repository = repository
        self.evidence_service = evidence_service
        self.software_commit_sha = software_commit_sha

    def execute(
        self,
        *,
        tenant_id: str,
        case_id: str,
        commitment: FrozenCommitment,
        normalization_ids: Sequence[str],
        as_of: datetime | str,
    ) -> dict[str, Any]:
        if not isinstance(commitment, FrozenCommitment):
            raise ProfileRunInputError("a hash-sealed FrozenCommitment is required")
        try:
            validate_commitment(commitment)
        except ValueError as exc:
            raise ProfileRunInputError(str(exc)) from exc

        cutoff = parse_timestamp(as_of, "run.as_of")
        import re
        if self.software_commit_sha is None:
            raise ProfileRunConfigurationError(
                "CEE_SOFTWARE_COMMIT_SHA or GITHUB_SHA must be configured before executing persisted runs"
            )
        if not isinstance(self.software_commit_sha, str) or re.fullmatch(
            r"[0-9a-f]{7,40}", self.software_commit_sha
        ) is None:
            raise ProfileRunConfigurationError("configured software commit SHA is invalid")

        try:
            profile = require_executable_profile(self.PROFILE_ID)
            case = self.repository.load_case(tenant_id=tenant_id, case_id=case_id)
        except RunCaseNotFoundError:
            raise
        except ValueError as exc:
            raise ProfileRunInputError(str(exc)) from exc

        if case.profile_id != profile.profile_id or case.profile_version != profile.version:
            raise ProfileRunInputError(
                "case profile_id/profile_version does not match the executable commitment profile"
            )

        if not isinstance(normalization_ids, (tuple, list)):
            raise ProfileRunInputError("normalization_ids must be a list")
        selected_ids = tuple(normalization_ids)
        if any(not isinstance(value, str) or not value.strip() for value in selected_ids):
            raise ProfileRunInputError("normalization_ids must contain non-empty IDs")
        if len(selected_ids) != len(set(selected_ids)):
            raise ProfileRunInputError("normalization_ids cannot contain duplicates")

        c0_source_id = commitment.source_evidence_id
        try:
            context = self.repository.load_profile_inputs(
                tenant_id=tenant_id,
                case_id=case_id,
                evidence_ids=(c0_source_id,),
                normalization_ids=selected_ids,
            )
        except (
            RunEvidenceNotFoundError,
            RunNormalizationNotFoundError,
            RunArtifactLineageError,
        ) as exc:
            raise ProfileRunIntegrityError(str(exc)) from exc

        case = context["case"]
        evidence_rows = context["evidence_rows"]
        normalization_rows = context["normalization_rows"]
        source_artifacts = context["source_artifacts"]
        extraction_artifacts = context["extraction_artifacts"]
        source_observations = context["source_observations"]

        # Every selected normalization contributes its owning evidence identity.
        for row in normalization_rows.values():
            if row.evidence_id == c0_source_id:
                raise ProfileRunInputError(
                    "C0 source evidence cannot also be used as an execution event in this run"
                )
            if row.created_at > cutoff:
                raise ProfileRunInputError(
                    f"normalization {row.normalization_id} was recorded after run.as_of"
                )
            evidence_rows.setdefault(
                row.evidence_id,
                None,
            )
        missing_evidence_ids = sorted(
            evidence_id for evidence_id, row in evidence_rows.items() if row is None
        )
        if missing_evidence_ids:
            try:
                additional = self.repository.load_profile_inputs(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    evidence_ids=missing_evidence_ids,
                    normalization_ids=(),
                )
            except (RunEvidenceNotFoundError, RunArtifactLineageError) as exc:
                raise ProfileRunIntegrityError(str(exc)) from exc
            evidence_rows.update(additional["evidence_rows"])
            source_artifacts.update(additional["source_artifacts"])
            extraction_artifacts.update(additional["extraction_artifacts"])
            source_observations.update(additional["source_observations"])

        if c0_source_id not in evidence_rows:
            raise ProfileRunIntegrityError("C0 source evidence is not present in the case")

        # Re-open each original source and extraction package using Phase E's
        # existing byte-hash, lineage, and exact-segment verification.
        inspected: dict[str, dict[str, Any]] = {}
        for evidence_id in sorted(evidence_rows):
            try:
                inspected[evidence_id] = self.evidence_service.inspect_evidence(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    evidence_id=evidence_id,
                )
            except Exception as exc:
                raise ProfileRunIntegrityError(
                    f"evidence {evidence_id} failed source/extraction verification"
                ) from exc

        # Bind every selected normalization back to the exact extracted segment.
        # Recomputing hashes prevents a changed JSON value or locator from
        # entering the profile simply because the row IDs still exist.
        for normalization in normalization_rows.values():
            detail = inspected.get(normalization.evidence_id)
            if detail is None:
                raise ProfileRunIntegrityError(
                    f"normalization {normalization.normalization_id} has no inspected evidence"
                )
            segment = detail["segment"]
            evidence_row = evidence_rows[normalization.evidence_id]
            raw_bytes = canonical_bytes(normalization.raw_value_json)
            normalized_bytes = canonical_bytes(normalization.normalized_value_json)
            expected_input_sha256 = hashlib.sha256(raw_bytes).hexdigest()
            expected_output_sha256 = hashlib.sha256(normalized_bytes).hexdigest()
            if (
                canonical_bytes(normalization.raw_value_json)
                != canonical_bytes(segment.get("value"))
                or canonical_bytes(normalization.source_locator_json)
                != canonical_bytes(evidence_row.locator_json)
                or normalization.input_sha256 != expected_input_sha256
                or normalization.output_sha256 != expected_output_sha256
                or normalization.provenance_json.get("source_evidence_id")
                != normalization.evidence_id
                or normalization.provenance_json.get("source_id")
                != evidence_row.source_id
                or normalization.provenance_json.get("extraction_id")
                != evidence_row.provenance_json.get("extraction", {}).get("extraction_id")
                or canonical_bytes(normalization.provenance_json.get("evidence_provenance"))
                != canonical_bytes(evidence_row.provenance_json)
                or normalization.provenance_json.get("source_locator")
                != evidence_row.locator_json
            ):
                raise ProfileRunIntegrityError(
                    f"normalization {normalization.normalization_id} no longer matches its verified evidence segment"
                )

        c0_row = evidence_rows[c0_source_id]
        if parse_timestamp(c0_row.recorded_at, "c0_evidence.recorded_at") > parse_timestamp(
            commitment.recorded_at, "commitment.recorded_at"
        ):
            raise ProfileRunInputError(
                "C0 source evidence was registered after the frozen commitment was recorded"
            )
        c0_source_artifact = source_artifacts[
            c0_row.provenance_json["source"]["artifact_id"]
        ]
        if c0_source_artifact.artifact_sha256 != commitment.source_artifact_sha256:
            raise ProfileRunInputError("C0 source_artifact_sha256 does not match the verified source artifact")
        if canonical_bytes(commitment.source_locator) != canonical_bytes(c0_row.locator_json):
            raise ProfileRunInputError("C0 source_locator does not match the selected source evidence locator")
        c0_source_value = inspected[c0_source_id]["segment"].get("value")
        if not isinstance(c0_source_value, str) or c0_source_value != commitment.statement_text:
            raise ProfileRunInputError(
                "C0 statement_text must exactly match the text at its selected source evidence locator"
            )

        domain_evidence: dict[str, EvidenceRecord] = {}
        evidence_available_at: dict[str, datetime] = {}
        evidence_refs: list[RunEvidenceRef] = []
        for evidence_id, row in sorted(evidence_rows.items()):
            provenance = row.provenance_json
            source_details = provenance["source"]
            source_artifact = source_artifacts[source_details["artifact_id"]]
            extraction_artifact = extraction_artifacts[row.artifact_id]
            source_observation = source_observations[row.source_id]

            source_cutoff = (
                parse_timestamp(commitment.recorded_at, "commitment.recorded_at")
                if evidence_id == c0_source_id
                else None
            )
            review_state, decision_id = _domain_review_state(
                row,
                as_of=cutoff,
                source_cutoff=source_cutoff,
            )
            captured_at = parse_timestamp(source_artifact.created_at, "source_artifact.created_at")
            recorded_at = parse_timestamp(row.recorded_at, "evidence.recorded_at")
            if captured_at > recorded_at:
                raise ProfileRunIntegrityError(
                    f"evidence {evidence_id} recorded_at precedes its source artifact capture"
                )
            domain_evidence[evidence_id] = EvidenceRecord(
                evidence_id=row.evidence_id,
                source_id=row.source_id,
                artifact_sha256=source_artifact.artifact_sha256,
                media_type=source_artifact.media_type,
                locator=row.locator_json,
                recorded_at=recorded_at,
                captured_at=captured_at,
                review_state=review_state,
                decision_id=decision_id,
            )
            evidence_available_at[evidence_id] = parse_timestamp(
                row.reviewed_at if review_state != ReviewState.PENDING else row.recorded_at,
                "evidence.available_at",
            )

            normalization_ids_for_evidence = tuple(sorted(
                item.normalization_id
                for item in normalization_rows.values()
                if item.evidence_id == evidence_id
            ))
            evidence_refs.append(RunEvidenceRef(
                input_id=source_observation.input_id,
                evidence_id=evidence_id,
                source_id=row.source_id,
                source_artifact_id=source_artifact.artifact_id,
                source_artifact_sha256=source_artifact.artifact_sha256,
                extraction_artifact_id=extraction_artifact.artifact_id,
                extraction_artifact_sha256=extraction_artifact.artifact_sha256,
                normalization_ids=normalization_ids_for_evidence,
                review_decision_id=decision_id,
                review_state=review_state.value,
            ))

        try:
            signals = build_commitment_signals(
                commitment_version_id=commitment.version_id,
                normalization_rows=tuple(normalization_rows.values()),
                evidence_by_id=domain_evidence,
                evidence_available_at=evidence_available_at,
            )
        except (TypeError, ValueError) as exc:
            raise ProfileRunInputError(str(exc)) from exc

        run_id = f"run-{uuid4().hex}"
        assessment_id = f"assessment-{uuid4().hex}"
        result = assess_commitment(
            assessment_id=assessment_id,
            commitment=commitment,
            evidence=tuple(domain_evidence.values()),
            signals=signals,
            coverage=None,
            as_of=cutoff,
            ruleset_version=RULESET_VERSION,
        )
        result = seal_assessment(replace(
            result,
            limitations=tuple(dict.fromkeys((
                *result.limitations,
                "C0 approval_id and reviewer_id are supplied in the frozen commitment snapshot; CEE verifies its content hash and source-evidence lineage but does not independently authenticate the external approver in this runtime.",
                "This run endpoint executes commitment.quantity_threshold/0.1 only. It does not execute the experimental research profile or the deferred PR #13 source-matching specification.",
                "No EvidenceCoverageContract is supplied by this run endpoint; the judge retains its existing unknown/incomplete coverage behavior.",
            ))),
        ))

        normalization_snapshots = [
            {
                "normalization_id": row.normalization_id,
                "evidence_id": row.evidence_id,
                "value_path": row.value_path,
                "value_type": row.value_type,
                "normalizer_id": row.normalizer_id,
                "normalizer_version": row.normalizer_version,
                "raw_value": row.raw_value_json,
                "normalized_value": row.normalized_value_json,
                "input_sha256": row.input_sha256,
                "output_sha256": row.output_sha256,
                "source_locator": row.source_locator_json,
                "provenance": row.provenance_json,
                "created_at": format_timestamp(row.created_at),
            }
            for row in sorted(normalization_rows.values(), key=lambda item: item.normalization_id)
        ]
        profile_input = {
            "commitment": commitment.to_dict(),
            "evidence": [
                item.to_dict() for item in sorted(
                    domain_evidence.values(), key=lambda item: item.evidence_id
                )
            ],
            "normalizations": normalization_snapshots,
            "signals": [item.to_dict() for item in signals],
            "as_of": format_timestamp(cutoff),
        }
        profile_input_bytes = canonical_bytes(profile_input)
        profile_input_sha256 = hashlib.sha256(profile_input_bytes).hexdigest()
        # Canonical round-trip strips MappingProxyType/tuples before SQLAlchemy JSON.
        profile_input_snapshot = json.loads(profile_input_bytes.decode("utf-8"))
        manifest = RunManifest(
            run_id=run_id,
            case_id=case_id,
            profile_id=profile.profile_id,
            profile_version=profile.version,
            ruleset_version=RULESET_VERSION,
            as_of=cutoff,
            software_commit_sha=self.software_commit_sha,
            created_at=datetime.now(timezone.utc),
            inputs=(),
            evidence_refs=tuple(evidence_refs),
            profile_input_sha256=profile_input_sha256,
        )
        manifest_payload = {
            "manifest": manifest.to_dict(),
            "profile_input": profile_input_snapshot,
        }
        output_payload = result.to_dict()
        output_sha256 = result.output_sha256
        result_payload = result.result_payload
        profile_result_code = str(
            result_payload.get("primary_status", result.run_status.value)
        )
        result_id = f"result-{uuid4().hex}"

        try:
            self.repository.persist_run(
                tenant_id=tenant_id,
                case_id=case_id,
                run_id=run_id,
                result_id=result_id,
                profile_result_code=profile_result_code,
                manifest_payload=manifest_payload,
                manifest_sha256=manifest.manifest_sha256,
                as_of=cutoff,
                software_commit_sha=self.software_commit_sha,
                profile_id=profile.profile_id,
                profile_version=profile.version,
                ruleset_version=RULESET_VERSION,
                output_payload=output_payload,
                output_sha256=output_sha256,
            )
        except RunCaseNotFoundError as exc:
            raise RunCaseNotFoundError(case_id) from exc

        return {
            "run_id": run_id,
            "result_id": result_id,
            "manifest": manifest.to_dict(),
            "result": output_payload,
        }
