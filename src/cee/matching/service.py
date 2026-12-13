"""Matching-contract lifecycle and execution over source-bound normalizations."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import re
from typing import Any
from uuid import uuid4

from ..evidence.normalization import normalize_typed_value
from ..evidence.service import EvidenceIntegrityError, EvidenceService
from ..schema import canonical_bytes, format_timestamp, parse_timestamp
from .contracts import (
    get_matching_template,
    get_matching_templates,
    resolve_source_selector,
    source_binding_matches,
    validate_contract_spec,
    validate_source_selector,
)
from .engine import MATCHING_ENGINE_VERSION, execute_matching
from .repository import (
    MatchingCaseNotFoundError,
    MatchingContractFrozenError,
    MatchingContractNotFoundError,
    MatchingContractStateError,
    MatchingInputNotFoundError,
    MatchingRepository,
)


class MatchingInputError(ValueError):
    """The requested input selection or execution cutoff is invalid."""


class MatchingConfigurationError(RuntimeError):
    """The matching runtime is missing mandatory build provenance."""


class MatchingService:
    def __init__(
        self,
        *,
        repository: MatchingRepository,
        evidence_service: EvidenceService,
        software_commit_sha: str | None = None,
    ) -> None:
        self.repository = repository
        self.evidence_service = evidence_service
        self.software_commit_sha = software_commit_sha
        if software_commit_sha is not None and re.fullmatch(r"[0-9a-f]{40}", software_commit_sha) is None:
            raise ValueError("software_commit_sha must be a full 40-character lowercase Git commit SHA")

    @staticmethod
    def list_templates() -> dict[str, Any]:
        return {
            "classification": "illustrative_not_authoritative",
            "templates": list(get_matching_templates()),
        }

    @staticmethod
    def _contract_payload(row: Any) -> dict[str, Any]:
        return {
            "schema_version": "cee.approved-matching-contract/1.0",
            "tenant_id": row.tenant_id,
            "case_id": row.case_id,
            "contract_id": row.contract_id,
            "contract_version_id": row.contract_version_id,
            "version_number": row.version_number,
            "parent_contract_version_id": row.parent_contract_version_id,
            "name": row.name,
            "template_id": row.template_id,
            "created_by": row.created_by,
            "created_at": format_timestamp(row.created_at),
            "spec": row.spec_json,
        }

    @classmethod
    def _contract_sha256(
        cls,
        row: Any,
        *,
        approved_by: str | None = None,
        approved_at: datetime | None = None,
    ) -> str:
        payload = cls._contract_payload(row)
        approver = approved_by if approved_by is not None else row.approved_by
        approval_time = approved_at if approved_at is not None else row.approved_at
        payload["approval"] = {
            "approved_by": approver,
            "approved_at": format_timestamp(approval_time) if approval_time is not None else None,
        }
        return hashlib.sha256(canonical_bytes(payload)).hexdigest()

    @staticmethod
    def _version_dict(row: Any) -> dict[str, Any]:
        return {
            "contract_id": row.contract_id,
            "contract_version_id": row.contract_version_id,
            "version_number": row.version_number,
            "parent_contract_version_id": row.parent_contract_version_id,
            "name": row.name,
            "template_id": row.template_id,
            "lifecycle_state": row.lifecycle_state,
            "spec": row.spec_json,
            "contract_sha256": row.contract_sha256,
            "created_by": row.created_by,
            "created_at": format_timestamp(row.created_at),
            "updated_at": format_timestamp(row.updated_at),
            "approved_by": row.approved_by,
            "approved_at": format_timestamp(row.approved_at) if row.approved_at else None,
            "is_matchable": row.lifecycle_state == "approved" and row.contract_sha256 is not None,
        }

    @staticmethod
    def _validate_name(name: Any) -> str:
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 200:
            raise ValueError("contract name must contain 1-200 characters")
        return name.strip()

    def create_contract(
        self,
        *,
        tenant_id: str,
        case_id: str,
        name: str,
        template_id: str,
        actor_id: str,
        spec: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if template_id == "custom":
            if spec is None:
                raise ValueError("custom contracts require an explicit spec")
            template_spec = spec
        else:
            template = get_matching_template(template_id)
            template_spec = template["spec"] if spec is None else spec
        validated = validate_contract_spec(template_spec)
        if validated["template_id"] != template_id:
            raise ValueError("template_id must match the contract spec template_id")
        now = datetime.now(timezone.utc)
        row = self.repository.create_draft(
            tenant_id=tenant_id,
            case_id=case_id,
            contract_id="mc-" + uuid4().hex,
            contract_version_id="mcv-" + uuid4().hex,
            name=self._validate_name(name),
            template_id=template_id,
            spec_json=validated,
            created_by=actor_id,
            now=now,
        )
        return {
            "contract": self._version_dict(row),
            "template_notice": "Illustrative template only; verify source authority and field mapping before approval.",
        }

    def list_contracts(self, *, tenant_id: str, case_id: str) -> dict[str, Any]:
        rows = self.repository.list_contracts(tenant_id=tenant_id, case_id=case_id)
        return {
            "case_id": case_id,
            "total": len(rows),
            "contracts": [self._version_dict(item) for item in rows],
        }

    def list_versions(
        self, *, tenant_id: str, case_id: str, contract_id: str
    ) -> dict[str, Any]:
        rows = self.repository.list_versions(
            tenant_id=tenant_id, case_id=case_id, contract_id=contract_id
        )
        if not rows:
            raise MatchingContractNotFoundError(contract_id)
        return {
            "case_id": case_id,
            "contract_id": contract_id,
            "total": len(rows),
            "versions": [self._version_dict(item) for item in rows],
        }

    def get_version(
        self,
        *,
        tenant_id: str,
        case_id: str,
        contract_id: str,
        contract_version_id: str,
    ) -> dict[str, Any]:
        row = self.repository.get_version(
            tenant_id=tenant_id,
            case_id=case_id,
            contract_id=contract_id,
            contract_version_id=contract_version_id,
        )
        return {"contract": self._version_dict(row)}

    def update_draft(
        self,
        *,
        tenant_id: str,
        case_id: str,
        contract_id: str,
        contract_version_id: str,
        name: str,
        spec: dict[str, Any],
    ) -> dict[str, Any]:
        current = self.repository.get_version(
            tenant_id=tenant_id,
            case_id=case_id,
            contract_id=contract_id,
            contract_version_id=contract_version_id,
        )
        if current.lifecycle_state != "draft":
            raise MatchingContractFrozenError(contract_version_id)
        validated = validate_contract_spec(spec)
        if validated["template_id"] != current.template_id:
            raise ValueError("contract template_id cannot be changed within a version")
        row = self.repository.update_draft(
            tenant_id=tenant_id,
            case_id=case_id,
            contract_id=contract_id,
            contract_version_id=contract_version_id,
            name=self._validate_name(name),
            spec_json=validated,
            now=datetime.now(timezone.utc),
        )
        return {"contract": self._version_dict(row)}

    def approve_contract(
        self,
        *,
        tenant_id: str,
        case_id: str,
        contract_id: str,
        contract_version_id: str,
        actor_id: str,
    ) -> dict[str, Any]:
        row = self.repository.get_version(
            tenant_id=tenant_id,
            case_id=case_id,
            contract_id=contract_id,
            contract_version_id=contract_version_id,
        )
        validated = validate_contract_spec(row.spec_json)
        if validated != row.spec_json:
            raise ValueError("stored contract spec is not in canonical supported form")
        if row.lifecycle_state == "approved":
            if self._contract_sha256(row) != row.contract_sha256:
                raise EvidenceIntegrityError("approved contract metadata no longer matches its SHA-256 seal")
            return {
                "contract": self._version_dict(row),
                "idempotent_replay": True,
            }
        approved_at = datetime.now(timezone.utc)
        contract_sha256 = self._contract_sha256(
            row,
            approved_by=actor_id,
            approved_at=approved_at,
        )
        approved, replay = self.repository.approve(
            tenant_id=tenant_id,
            case_id=case_id,
            contract_id=contract_id,
            contract_version_id=contract_version_id,
            contract_sha256=contract_sha256,
            expected_name=row.name,
            expected_template_id=row.template_id,
            expected_version_number=row.version_number,
            expected_parent_contract_version_id=row.parent_contract_version_id,
            expected_spec_json=row.spec_json,
            approved_by=actor_id,
            now=approved_at,
        )
        if self._contract_sha256(approved) != approved.contract_sha256:
            raise EvidenceIntegrityError("approved contract metadata no longer matches its SHA-256 seal")
        return {
            "contract": self._version_dict(approved),
            "idempotent_replay": replay,
        }

    def create_revision(
        self,
        *,
        tenant_id: str,
        case_id: str,
        contract_id: str,
        parent_contract_version_id: str,
        actor_id: str,
    ) -> dict[str, Any]:
        row = self.repository.create_revision(
            tenant_id=tenant_id,
            case_id=case_id,
            parent_contract_id=contract_id,
            parent_contract_version_id=parent_contract_version_id,
            contract_version_id="mcv-" + uuid4().hex,
            created_by=actor_id,
            now=datetime.now(timezone.utc),
        )
        return {"contract": self._version_dict(row)}

    @staticmethod
    def _input_ids(values: Any, name: str) -> list[str]:
        if not isinstance(values, list) or not 1 <= len(values) <= 100:
            raise MatchingInputError(f"{name} must contain 1-100 input IDs")
        if any(not isinstance(item, str) or not item.strip() or len(item) > 64 for item in values):
            raise MatchingInputError(f"{name} must contain non-empty input IDs")
        normalized = [item.strip() for item in values]
        if len(normalized) != len(set(normalized)):
            raise MatchingInputError(f"{name} cannot contain duplicate input IDs after trimming")
        return sorted(normalized)

    @staticmethod
    def _row_snapshot(
        *,
        evidence: Any,
        source: Any,
        case_input: Any,
        verified: dict[str, Any],
        field_value: dict[str, Any] | None,
    ) -> dict[str, Any]:
        locator = evidence.locator_json or {}
        provenance = evidence.provenance_json or {}
        source_details = provenance.get("source") or {}
        extraction_details = provenance.get("extraction") or {}
        return {
            "input_id": case_input.input_id,
            "source_id": source.source_id,
            "evidence_id": evidence.evidence_id,
            "locator_type": locator.get("locator_type"),
            "locator": locator.get("locator"),
            "source_artifact_id": source_details.get("artifact_id"),
            "source_artifact_sha256": source_details.get("artifact_sha256"),
            "extraction_id": extraction_details.get("extraction_id"),
            "extraction_artifact_id": extraction_details.get("artifact_id"),
            "extraction_artifact_sha256": extraction_details.get("artifact_sha256"),
            "extractor_id": extraction_details.get("extractor_id"),
            "extractor_version": extraction_details.get("extractor_version"),
            "segment_kind": verified["segment"]["kind"],
            "field_value": field_value,
        }

    def _normalize_contract_field(
        self,
        *,
        contract_version_id: str,
        evidence_id: str,
        source_id: str,
        locator_type: str,
        locator: dict[str, Any],
        field_def: dict[str, Any],
        source_binding: dict[str, Any],
        raw_segment_value: Any,
        source_artifact_id: str,
        source_artifact_sha256: str,
        extraction_id: str,
        extraction_artifact_id: str,
        extraction_artifact_sha256: str,
        extractor_version: str,
    ) -> dict[str, Any]:
        """Apply the approved contract's frozen source selector and normalizer."""
        binding = source_binding
        selector = validate_source_selector(binding["value_selector"])
        identity: dict[str, Any] = {
            "contract_version_id": contract_version_id,
            "evidence_id": evidence_id,
            "source_id": source_id,
            "locator_type": locator_type,
            "locator": locator,
            "field_id": field_def["field_id"],
            "source_binding": binding,
            "normalizer_id": field_def["normalizer_id"],
            "normalizer_version": field_def["normalizer_version"],
            "source_artifact_id": source_artifact_id,
            "source_artifact_sha256": source_artifact_sha256,
            "extraction_id": extraction_id,
            "extraction_artifact_id": extraction_artifact_id,
            "extraction_artifact_sha256": extraction_artifact_sha256,
            "extractor_version": extractor_version,
        }
        raw_value = None
        try:
            raw_value = resolve_source_selector(raw_segment_value, selector)
            normalized = normalize_typed_value(field_def["value_type"], raw_value)
            if (
                normalized["normalizer_id"] != field_def["normalizer_id"]
                or normalized["normalizer_version"] != field_def["normalizer_version"]
            ):
                raise ValueError("contract normalizer does not match installed normalizer")
            input_sha256 = self._digest(normalized["raw_value"])
            output_sha256 = self._digest(normalized["normalized_value"])
            identity["input_sha256"] = input_sha256
            field_value_id = "mval-" + self._digest(identity)[:59]
            return {
                "field_value_id": field_value_id,
                "value_path": field_def["value_path"],
                "value_type": field_def["value_type"],
                "normalizer_id": normalized["normalizer_id"],
                "normalizer_version": normalized["normalizer_version"],
                "source_binding": binding,
                "source_selector": selector,
                "source_artifact_id": source_artifact_id,
                "source_artifact_sha256": source_artifact_sha256,
                "extraction_id": extraction_id,
                "extraction_artifact_id": extraction_artifact_id,
                "extraction_artifact_sha256": extraction_artifact_sha256,
                "extractor_version": extractor_version,
                "evidence_id": evidence_id,
                "source_id": source_id,
                "locator_type": locator_type,
                "locator": locator,
                "raw_value": normalized["raw_value"],
                "normalized_value": normalized["normalized_value"],
                "input_sha256": input_sha256,
                "output_sha256": output_sha256,
            }
        except ValueError as exc:
            identity["normalization_issue"] = type(exc).__name__
            field_value_id = "mval-" + self._digest(identity)[:59]
            return {
                "field_value_id": field_value_id,
                "value_path": field_def["value_path"],
                "value_type": field_def["value_type"],
                "normalizer_id": field_def["normalizer_id"],
                "normalizer_version": field_def["normalizer_version"],
                "source_binding": binding,
                "source_selector": selector,
                "source_artifact_id": source_artifact_id,
                "source_artifact_sha256": source_artifact_sha256,
                "extraction_id": extraction_id,
                "extraction_artifact_id": extraction_artifact_id,
                "extraction_artifact_sha256": extraction_artifact_sha256,
                "extractor_version": extractor_version,
                "evidence_id": evidence_id,
                "source_id": source_id,
                "locator_type": locator_type,
                "locator": locator,
                "raw_value": raw_value,
                "issue": "source_value_invalid",
                "issue_detail": str(exc)[:500],
                "input_sha256": self._digest(raw_segment_value),
                "output_sha256": None,
            }

    @staticmethod
    def _digest(value: Any) -> str:
        return hashlib.sha256(canonical_bytes(value)).hexdigest()

    def execute(
        self,
        *,
        tenant_id: str,
        case_id: str,
        contract_id: str,
        contract_version_id: str,
        left_input_ids: list[str],
        right_input_ids: list[str],
        as_of: str | datetime,
    ) -> dict[str, Any]:
        contract_row = self.repository.get_version(
            tenant_id=tenant_id,
            case_id=case_id,
            contract_id=contract_id,
            contract_version_id=contract_version_id,
        )
        if contract_row.lifecycle_state != "approved" or not contract_row.contract_sha256:
            raise MatchingContractStateError("only an approved contract version can be executed")
        if self.software_commit_sha is None:
            raise MatchingConfigurationError(
                "CEE_SOFTWARE_COMMIT_SHA must be set to the full deployed Git commit before matching execution"
            )
        if self._contract_sha256(contract_row) != contract_row.contract_sha256:
            raise EvidenceIntegrityError("approved contract content does not match its frozen SHA-256")
        spec = validate_contract_spec(contract_row.spec_json)

        left_ids = self._input_ids(left_input_ids, "left_input_ids")
        right_ids = self._input_ids(right_input_ids, "right_input_ids")
        if set(left_ids) & set(right_ids):
            raise MatchingInputError("left and right input selections must be disjoint")
        cutoff = parse_timestamp(as_of, "matching.as_of")

        all_input_ids = sorted(set(left_ids + right_ids))
        submitted_at = self.repository.validate_input_ids(
            tenant_id=tenant_id,
            case_id=case_id,
            input_ids=all_input_ids,
        )
        left_not_visible = sorted(item for item in left_ids if submitted_at[item] > cutoff)
        right_not_visible = sorted(item for item in right_ids if submitted_at[item] > cutoff)
        eligible_left_ids = sorted(set(left_ids) - set(left_not_visible))
        eligible_right_ids = sorted(set(right_ids) - set(right_not_visible))
        eligible_input_ids = sorted(set(eligible_left_ids + eligible_right_ids))
        loaded = self.repository.list_input_evidence_rows(
            tenant_id=tenant_id,
            case_id=case_id,
            input_ids=eligible_input_ids,
            as_of=cutoff,
        )

        left_rows: list[dict[str, Any]] = []
        right_rows: list[dict[str, Any]] = []
        input_snapshot_rows: list[dict[str, Any]] = []
        seen_left: set[str] = set()
        seen_right: set[str] = set()
        used_field_value_ids: set[str] = set()
        used_evidence_ids: set[str] = set()
        used_source_ids: set[str] = set()
        used_artifacts: dict[tuple[str, str], dict[str, str]] = {}
        extraction_context_cache: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        for evidence, source, case_input in loaded:
            side = "left" if case_input.input_id in left_ids else "right"
            locator_type = spec["record_grouping"][side]
            verified = self.evidence_service.load_verified_segment(
                tenant_id=tenant_id,
                case_id=case_id,
                evidence_id=evidence.evidence_id,
                context_cache=extraction_context_cache,
            )
            verified_evidence = verified["evidence"]
            source_details = verified["source"]
            if (
                verified_evidence["evidence_id"] != evidence.evidence_id
                or verified_evidence["source_id"] != source.source_id
                or source_details.get("source_id") != source.source_id
                or source_details.get("artifact_id") != (evidence.provenance_json or {}).get("source", {}).get("artifact_id")
                or source_details.get("artifact_sha256") != (evidence.provenance_json or {}).get("source", {}).get("artifact_sha256")
            ):
                raise EvidenceIntegrityError("matching input evidence no longer resolves to the registered source lineage")

            used_evidence_ids.add(evidence.evidence_id)
            used_source_ids.add(source.source_id)
            for role, details in (
                ("source", source_details),
                ("extraction", verified["extraction"]),
            ):
                artifact_id = details.get("artifact_id")
                artifact_sha256 = details.get("artifact_sha256")
                if (
                    not isinstance(artifact_id, str)
                    or not artifact_id
                    or not isinstance(artifact_sha256, str)
                    or re.fullmatch(r"[0-9a-f]{64}", artifact_sha256) is None
                ):
                    raise EvidenceIntegrityError("matching source lineage is missing a valid artifact SHA-256")
                identity = (role, artifact_id)
                artifact_record = {
                    "role": role,
                    "artifact_id": artifact_id,
                    "artifact_sha256": artifact_sha256,
                }
                previous = used_artifacts.get(identity)
                if previous is not None and previous != artifact_record:
                    raise EvidenceIntegrityError("one artifact ID resolved to conflicting SHA-256 values")
                used_artifacts[identity] = artifact_record
            locator = evidence.locator_json or {}
            segment = verified["segment"]
            matching_fields = [
                field_def for field_def in spec["fields"]
                if source_binding_matches(
                    locator_type=locator_type,
                    locator=locator.get("locator", {}),
                    segment_kind=segment["kind"],
                    source_binding=field_def["source_binding"][side],
                )
            ]
            if not matching_fields:
                snapshots = [None]
            else:
                snapshots = [
                    self._normalize_contract_field(
                        contract_version_id=contract_version_id,
                        evidence_id=evidence.evidence_id,
                        source_id=source.source_id,
                        locator_type=locator.get("locator_type"),
                        locator=locator.get("locator"),
                        field_def=field_def,
                        source_binding=field_def["source_binding"][side],
                        raw_segment_value=verified["raw_value"],
                        source_artifact_id=source_details["artifact_id"],
                        source_artifact_sha256=source_details["artifact_sha256"],
                        extraction_id=verified["extraction"]["extraction_id"],
                        extraction_artifact_id=verified["extraction"]["artifact_id"],
                        extraction_artifact_sha256=verified["extraction"]["artifact_sha256"],
                        extractor_version=verified["extraction"].get("extractor_version") or "",
                    )
                    for field_def in matching_fields
                ]

            for field_value in snapshots:
                if field_value is not None:
                    used_field_value_ids.add(field_value["field_value_id"])
                row = self._row_snapshot(
                    evidence=evidence,
                    source=source,
                    case_input=case_input,
                    verified=verified,
                    field_value=field_value,
                )
                input_snapshot_rows.append(row)
                if side == "left":
                    left_rows.append(row)
                    seen_left.add(case_input.input_id)
                else:
                    right_rows.append(row)
                    seen_right.add(case_input.input_id)

        left_without_records = sorted(set(eligible_left_ids) - seen_left)
        right_without_records = sorted(set(eligible_right_ids) - seen_right)
        matching_result = execute_matching(
            spec=spec,
            left_rows=left_rows,
            right_rows=right_rows,
        )

        as_of_text = format_timestamp(cutoff)
        input_snapshot = {
            "snapshot_schema": "cee.match-input-snapshot/1.0",
            "contract_id": contract_id,
            "contract_version_id": contract_version_id,
            "contract_sha256": contract_row.contract_sha256,
            "engine_version": MATCHING_ENGINE_VERSION,
            "software_commit_sha": self.software_commit_sha,
            "left_input_ids": left_ids,
            "right_input_ids": right_ids,
            "eligible_input_ids": eligible_input_ids,
            "left_inputs_not_visible_at_as_of": left_not_visible,
            "right_inputs_not_visible_at_as_of": right_not_visible,
            "as_of": as_of_text,
            "evidence_ids": sorted(used_evidence_ids),
            "source_ids": sorted(used_source_ids),
            "field_value_ids": sorted(used_field_value_ids),
            "rows": sorted(
                input_snapshot_rows,
                key=lambda item: (
                    item["input_id"],
                    item["source_id"],
                    item["evidence_id"],
                    item["field_value"]["field_value_id"] if item["field_value"] else "",
                ),
            ),
        }
        replay_command = (
            f"POST /cases/{case_id}/matching-contracts/"
            f"{contract_id}/versions/{contract_version_id}/runs"
        )
        replay_request = {
            "left_input_ids": left_ids,
            "right_input_ids": right_ids,
            "as_of": as_of_text,
        }
        input_snapshot["replay_command"] = replay_command
        input_snapshot["replay_request"] = replay_request
        input_sha256 = self._digest(input_snapshot)
        run_id_payload = {
            "tenant_id": tenant_id,
            "case_id": case_id,
            "contract_version_id": contract_version_id,
            "input_sha256": input_sha256,
        }
        run_id = "mr-" + self._digest(run_id_payload)[:59]
        result_payload = {
            "schema_version": "cee.match-run-result/1.0",
            "run_id": run_id,
            "contract": {
                "contract_id": contract_id,
                "contract_version_id": contract_version_id,
                "version_number": contract_row.version_number,
                "name": contract_row.name,
                "template_id": contract_row.template_id,
                "contract_sha256": contract_row.contract_sha256,
            },
            "engine_version": MATCHING_ENGINE_VERSION,
            "software_commit_sha": self.software_commit_sha,
            "execution_mode": "deterministic",
            "as_of": as_of_text,
            "input_sha256": input_sha256,
            "source_manifest": {
                "input_ids": all_input_ids,
                "evidence_ids": sorted(used_evidence_ids),
                "source_ids": sorted(used_source_ids),
                "field_value_ids": sorted(used_field_value_ids),
                "artifacts": sorted(
                    used_artifacts.values(),
                    key=lambda item: (item["role"], item["artifact_id"]),
                ),
                "artifact_sha256s": sorted({
                    item["artifact_sha256"] for item in used_artifacts.values()
                }),
            },
            "replay_command": replay_command,
            "replay_request": replay_request,
            "input_coverage": {
                "left_inputs_without_eligible_evidence": left_without_records,
                "right_inputs_without_eligible_evidence": right_without_records,
                "left_inputs_not_visible_at_as_of": left_not_visible,
                "right_inputs_not_visible_at_as_of": right_not_visible,
            },
            "matching": matching_result,
            "interpretation_limits": [
                "The result reports deterministic record correspondence under this exact approved contract version.",
                "Each source selector and normalizer is frozen inside the contract; field values are recomputed from verified captured evidence.",
                "It does not certify an academic award, professional licence, identity, legal status, or fitness.",
                "Evidence review history is independent and does not gate or alter the deterministic matching calculation.",
                "A different non-key value is reported as different; it does not cancel a key-based record match.",
                "Ambiguous and incomplete records are reported without selecting a preferred candidate.",
            ],
        }
        result_sha256 = self._digest(result_payload)
        result_payload["result_sha256"] = result_sha256
        row, replay = self.repository.create_run(
            tenant_id=tenant_id,
            case_id=case_id,
            run_id=run_id,
            contract_id=contract_id,
            contract_version_id=contract_version_id,
            contract_sha256=contract_row.contract_sha256,
            left_input_ids=left_ids,
            right_input_ids=right_ids,
            as_of=cutoff,
            engine_version=MATCHING_ENGINE_VERSION,
            software_commit_sha=self.software_commit_sha,
            input_sha256=input_sha256,
            result_sha256=result_sha256,
            result_json=result_payload,
        )
        return {
            "run_id": row.run_id,
            "case_id": case_id,
            "contract_id": contract_id,
            "contract_version_id": contract_version_id,
            "status": (
                "completed_with_gaps"
                if left_without_records or right_without_records or left_not_visible or right_not_visible
                else "completed"
            ),
            "input_sha256": row.input_sha256,
            "result_sha256": row.result_sha256,
            "software_commit_sha": row.software_commit_sha,
            "artifact_sha256s": row.result_json["source_manifest"]["artifact_sha256s"],
            "replay_command": row.result_json["replay_command"],
            "replay_request": row.result_json["replay_request"],
            "created_at": format_timestamp(row.created_at),
            "idempotent_replay": replay,
            "result": row.result_json,
        }

    def get_run(
        self, *, tenant_id: str, case_id: str, run_id: str
    ) -> dict[str, Any]:
        row = self.repository.get_run(tenant_id=tenant_id, case_id=case_id, run_id=run_id)
        if self._digest({
            key: value for key, value in row.result_json.items() if key != "result_sha256"
        }) != row.result_sha256:
            raise EvidenceIntegrityError("stored matching run result failed SHA-256 verification")
        if (
            row.result_json.get("run_id") != row.run_id
            or row.result_json.get("contract", {}).get("contract_id") != row.contract_id
            or row.result_json.get("input_sha256") != row.input_sha256
            or row.result_json.get("engine_version") != row.engine_version
            or row.result_json.get("software_commit_sha") != row.software_commit_sha
            or row.result_json.get("contract", {}).get("contract_version_id") != row.contract_version_id
            or row.result_json.get("contract", {}).get("contract_sha256") != row.contract_sha256
            or row.result_json.get("as_of") != format_timestamp(row.as_of)
            or row.result_json.get("replay_request", {}).get("left_input_ids") != row.left_input_ids_json
            or row.result_json.get("replay_request", {}).get("right_input_ids") != row.right_input_ids_json
            or row.result_json.get("replay_request", {}).get("as_of") != format_timestamp(row.as_of)
        ):
            raise EvidenceIntegrityError("stored matching run manifest differs from its database identity")
        return {
            "run_id": row.run_id,
            "case_id": row.case_id,
            "contract_id": row.contract_id,
            "contract_version_id": row.contract_version_id,
            "input_sha256": row.input_sha256,
            "result_sha256": row.result_sha256,
            "software_commit_sha": row.software_commit_sha,
            "artifact_sha256s": row.result_json["source_manifest"]["artifact_sha256s"],
            "replay_command": row.result_json["replay_command"],
            "replay_request": row.result_json["replay_request"],
            "created_at": format_timestamp(row.created_at),
            "result": row.result_json,
        }
