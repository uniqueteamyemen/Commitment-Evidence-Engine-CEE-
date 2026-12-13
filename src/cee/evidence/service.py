"""Evidence registration over verified Phase C and Phase D artifacts."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from ..artifacts.store import ArtifactIntegrityError, ArtifactStore
from ..extraction.models import EXTRACTION_RESULT_MEDIA_TYPE
from ..extraction.repository import ExtractionRepository
from ..persistence.models import EvidenceRecordRow
from ..schema import canonical_bytes
from .normalization import NORMALIZATION_CONTRACT, normalize_typed_value
from .repository import EvidenceRepository


class EvidenceInputNotFoundError(LookupError):
    """The input is not visible in the trusted tenant/case scope."""


class EvidenceExtractionNotFoundError(LookupError):
    """The requested extraction is not visible for the input."""


class EvidenceSegmentNotFoundError(LookupError):
    """The requested segment does not exist in the exact extraction result."""


class EvidenceNotEligibleError(ValueError):
    """The extraction result cannot supply a reviewable evidence segment."""


class EvidenceIntegrityError(RuntimeError):
    """The source or extraction artifact failed provenance/integrity checks."""


class EvidenceService:
    """Register selected extraction segments as immutable, pending evidence."""

    ELIGIBLE_EXTRACTION_STATES = frozenset({"extracted", "partial"})
    EVIDENCE_PROVENANCE_CONTRACT = "cee-evidence-provenance-v1"
    EVIDENCE_IDENTITY_VERSION = "evidence-segment-registration-v1"

    def __init__(
        self,
        *,
        repository: EvidenceRepository,
        extraction_repository: ExtractionRepository,
        store: ArtifactStore,
    ) -> None:
        self.repository = repository
        self.extraction_repository = extraction_repository
        self.store = store

    @staticmethod
    def _required_text(value: Any, name: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise EvidenceIntegrityError(f"Stored extraction is missing {name}.")
        return value

    def _load_extraction(
        self,
        *,
        tenant_id: str,
        case_id: str,
        input_id: str,
        extraction_id: str,
    ) -> dict[str, Any]:
        input_row = self.extraction_repository.get_input(
            tenant_id=tenant_id, case_id=case_id, input_id=input_id
        )
        if input_row is None:
            raise EvidenceInputNotFoundError(input_id)

        extraction_observation = self.extraction_repository.latest_matching_extraction(
            tenant_id=tenant_id,
            case_id=case_id,
            input_id=input_id,
            extraction_id=extraction_id,
        )
        if extraction_observation is None:
            raise EvidenceExtractionNotFoundError(extraction_id)
        if extraction_observation.outcome not in self.ELIGIBLE_EXTRACTION_STATES:
            raise EvidenceNotEligibleError(
                f"Extraction state {extraction_observation.outcome!r} has no registerable text segments."
            )

        details = extraction_observation.observation_json or {}
        source_id = self._required_text(details.get("source_observation_id"), "source observation ID")
        source_artifact_id = self._required_text(details.get("source_artifact_id"), "source artifact ID")
        extraction_artifact_id = self._required_text(details.get("extraction_artifact_id"), "extraction artifact ID")

        source_artifact = self.extraction_repository.get_source_artifact(
            tenant_id=tenant_id,
            case_id=case_id,
            input_id=input_id,
            artifact_id=source_artifact_id,
        )
        source_observation = self.extraction_repository.get_source_observation(
            tenant_id=tenant_id,
            case_id=case_id,
            input_id=input_id,
            source_observation_id=source_id,
            artifact_id=source_artifact_id,
        )
        extraction_artifact = self.extraction_repository.get_artifact(
            tenant_id=tenant_id,
            case_id=case_id,
            artifact_id=extraction_artifact_id,
        )
        if source_artifact is None or source_observation is None or extraction_artifact is None:
            raise EvidenceIntegrityError("The stored extraction lineage is incomplete or outside this input.")
        if (
            extraction_artifact.artifact_kind != "extraction_result"
            or extraction_artifact.media_type != EXTRACTION_RESULT_MEDIA_TYPE
            or extraction_artifact.parent_artifact_id != source_artifact.artifact_id
        ):
            raise EvidenceIntegrityError("The extraction artifact is not the verified child of the selected source.")
        source_details = source_observation.observation_json or {}
        source_observation_sha256 = source_details.get("sha256") or source_details.get("artifact_sha256")
        if source_observation_sha256 is not None and source_observation_sha256 != source_artifact.artifact_sha256:
            raise EvidenceIntegrityError("The source observation references a different source digest.")
        if details.get("source_sha256") != source_artifact.artifact_sha256:
            raise EvidenceIntegrityError("The extraction observation references a different source digest.")

        try:
            # Verify the original bytes as well as the derived package. No source bytes are changed.
            with self.store.open_verified(
                source_artifact.storage_key,
                expected_sha256=source_artifact.artifact_sha256,
                expected_byte_length=source_artifact.byte_length,
            ):
                pass
            with self.store.open_verified(
                extraction_artifact.storage_key,
                expected_sha256=extraction_artifact.artifact_sha256,
                expected_byte_length=extraction_artifact.byte_length,
            ) as stream:
                package_bytes = stream.read()
        except (FileNotFoundError, ArtifactIntegrityError, OSError) as exc:
            raise EvidenceIntegrityError("A source or extraction artifact is missing or fails SHA-256/length verification.") from exc

        try:
            document = json.loads(package_bytes)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise EvidenceIntegrityError("The stored extraction package is not valid JSON.") from exc
        if not isinstance(document, dict):
            raise EvidenceIntegrityError("The stored extraction package must be a JSON object.")
        source_doc = document.get("source")
        extractor_doc = document.get("extractor")
        if not isinstance(source_doc, dict) or not isinstance(extractor_doc, dict):
            raise EvidenceIntegrityError("The extraction package is missing source or extractor metadata.")
        if (
            document.get("extraction_id") != extraction_id
            or source_doc.get("source_id") != source_id
            or source_doc.get("artifact_id") != source_artifact.artifact_id
            or source_doc.get("sha256") != source_artifact.artifact_sha256
            or extractor_doc.get("version") != details.get("extractor_version")
            or document.get("contract_version") != details.get("contract_version")
            or document.get("status") != extraction_observation.outcome
            or document.get("input_id") != input_id
        ):
            raise EvidenceIntegrityError("Extraction package metadata does not match its persisted source observation.")
        segments = document.get("segments")
        if not isinstance(segments, list):
            raise EvidenceIntegrityError("The extraction package has no segment collection.")

        return {
            "input": input_row,
            "source_artifact": source_artifact,
            "source_observation": source_observation,
            "extraction_observation": extraction_observation,
            "extraction_artifact": extraction_artifact,
            "document": document,
            "segments": segments,
            "source_id": source_id,
            "extraction_id": extraction_id,
        }

    def list_segments(
        self,
        *,
        tenant_id: str,
        case_id: str,
        input_id: str,
        extraction_id: str,
    ) -> dict[str, Any]:
        context = self._load_extraction(
            tenant_id=tenant_id,
            case_id=case_id,
            input_id=input_id,
            extraction_id=extraction_id,
        )
        document = context["document"]
        return {
            "case_id": case_id,
            "input_id": input_id,
            "extraction_id": extraction_id,
            "source_id": context["source_id"],
            "source_artifact_id": context["source_artifact"].artifact_id,
            "source_artifact_sha256": context["source_artifact"].artifact_sha256,
            "extraction_artifact_id": context["extraction_artifact"].artifact_id,
            "extraction_artifact_sha256": context["extraction_artifact"].artifact_sha256,
            "extractor_version": document["extractor"]["version"],
            "contract_version": document["contract_version"],
            "status": document["status"],
            "total": len(context["segments"]),
            "segments": context["segments"],
        }

    @staticmethod
    def _evidence_id(
        *,
        tenant_id: str,
        case_id: str,
        source_id: str,
        extraction_id: str,
        segment_id: str,
        source_sha256: str,
        extraction_sha256: str,
    ) -> str:
        identity = {
            "identity_version": EvidenceService.EVIDENCE_IDENTITY_VERSION,
            "tenant_id": tenant_id,
            "case_id": case_id,
            "source_id": source_id,
            "source_sha256": source_sha256,
            "extraction_id": extraction_id,
            "extraction_sha256": extraction_sha256,
            "segment_id": segment_id,
        }
        digest = hashlib.sha256(canonical_bytes(identity)).hexdigest()
        return "ev-" + digest[:61]

    @staticmethod
    def _row_dict(row: EvidenceRecordRow, *, idempotent_replay: bool = False) -> dict[str, Any]:
        return {
            "evidence_id": row.evidence_id,
            "case_id": row.case_id,
            "artifact_id": row.artifact_id,
            "source_id": row.source_id,
            "evidence_kind": row.evidence_kind,
            "locator": row.locator_json,
            "provenance": row.provenance_json,
            "review_state": row.review_state,
            "recorded_at": row.recorded_at,
            "reviewed_at": row.reviewed_at,
            "reviewer_id": row.reviewer_id,
            "decision_id": row.decision_id,
            "idempotent_replay": idempotent_replay,
        }

    def register_segment(
        self,
        *,
        tenant_id: str,
        case_id: str,
        input_id: str,
        extraction_id: str,
        segment_id: str,
    ) -> dict[str, Any]:
        context = self._load_extraction(
            tenant_id=tenant_id,
            case_id=case_id,
            input_id=input_id,
            extraction_id=extraction_id,
        )
        matches = [
            segment for segment in context["segments"]
            if isinstance(segment, dict) and segment.get("segment_id") == segment_id
        ]
        if not matches:
            raise EvidenceSegmentNotFoundError(segment_id)
        if len(matches) != 1:
            raise EvidenceIntegrityError("The extraction package contains duplicate segment IDs.")
        segment = matches[0]
        evidence_kind = segment.get("kind")
        locator_type = segment.get("locator_type")
        locator = segment.get("locator")
        metadata = segment.get("metadata", {})
        if (
            not isinstance(evidence_kind, str) or not evidence_kind.strip()
            or len(evidence_kind) > 48
            or not isinstance(locator_type, str) or not locator_type.strip()
            or not isinstance(locator, dict) or not locator
            or not isinstance(metadata, dict)
            or "value" not in segment
        ):
            raise EvidenceIntegrityError("The selected segment is missing its kind, value, metadata, or exact source locator.")

        source_artifact = context["source_artifact"]
        extraction_artifact = context["extraction_artifact"]
        document = context["document"]
        extractor = document["extractor"]
        locator_json = {
            "segment_id": segment_id,
            "locator_type": locator_type,
            "locator": locator,
        }
        provenance_json = {
            "provenance_contract": self.EVIDENCE_PROVENANCE_CONTRACT,
            "source": {
                "source_id": context["source_id"],
                "source_kind": context["source_observation"].source_kind,
                "artifact_id": source_artifact.artifact_id,
                "artifact_sha256": source_artifact.artifact_sha256,
            },
            "extraction": {
                "extraction_id": extraction_id,
                "extraction_observation_id": context["extraction_observation"].source_id,
                "contract_version": document["contract_version"],
                "artifact_id": extraction_artifact.artifact_id,
                "artifact_sha256": extraction_artifact.artifact_sha256,
                "parent_artifact_id": extraction_artifact.parent_artifact_id,
                "extractor_id": extractor.get("id"),
                "extractor_code_version": extractor.get("code_version"),
                "extractor_version": extractor.get("version"),
                "runtime_dependencies": extractor.get("runtime_dependencies", []),
            },
            "segment": {
                "segment_id": segment_id,
                "kind": evidence_kind,
                "metadata": metadata,
            },
        }
        evidence_id = self._evidence_id(
            tenant_id=tenant_id,
            case_id=case_id,
            source_id=context["source_id"],
            extraction_id=extraction_id,
            segment_id=segment_id,
            source_sha256=source_artifact.artifact_sha256,
            extraction_sha256=extraction_artifact.artifact_sha256,
        )
        row, replay = self.repository.register(
            tenant_id=tenant_id,
            case_id=case_id,
            evidence_id=evidence_id,
            artifact_id=extraction_artifact.artifact_id,
            source_id=context["source_id"],
            evidence_kind=evidence_kind,
            locator_json=locator_json,
            provenance_json=provenance_json,
        )
        return self._row_dict(row, idempotent_replay=replay)

    @staticmethod
    def _review_event_dict(row: Any) -> dict[str, Any]:
        return {
            "review_event_id": row.review_event_id,
            "case_id": row.case_id,
            "target_type": row.target_type,
            "target_id": row.target_id,
            "action": row.action,
            "actor_id": row.actor_id,
            "reason": row.reason,
            "decision": row.decision_json,
            "created_at": row.created_at,
        }

    def decide_evidence(
        self,
        *,
        tenant_id: str,
        case_id: str,
        evidence_id: str,
        action: str,
        actor_id: str,
        reason: str,
        decision_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Apply one explicit decision to pending evidence and append its audit event."""
        resulting_states = {
            "accept": "accepted",
            "reject": "rejected",
        }
        if action not in resulting_states:
            raise ValueError("action must be accept or reject")
        if not isinstance(actor_id, str) or not actor_id.strip() or len(actor_id) > 128:
            raise ValueError("reviewer identity must contain 1-128 characters")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("review reason must be a non-empty string")
        if len(reason) > 2000:
            raise ValueError("review reason must not exceed 2000 characters")
        payload = {} if decision_payload is None else decision_payload
        if not isinstance(payload, dict):
            raise ValueError("decision_payload must be a JSON object")
        try:
            normalized_payload = json.loads(
                json.dumps(
                    payload,
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                )
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("decision_payload must contain JSON-compatible values") from exc

        resulting_state = resulting_states[action]
        decision_json = {
            "contract": "cee-review-decision-v1",
            "previous_state": "pending",
            "resulting_state": resulting_state,
            "payload": normalized_payload,
        }
        row, event, idempotent_replay = self.repository.decide_for_case(
            tenant_id=tenant_id,
            case_id=case_id,
            evidence_id=evidence_id,
            action=action,
            resulting_state=resulting_state,
            actor_id=actor_id,
            reason=reason.strip(),
            decision_json=decision_json,
        )
        return {
            "evidence": self._row_dict(row),
            "review_event": self._review_event_dict(event),
            "idempotent_replay": idempotent_replay,
        }

    @staticmethod
    def _canonical_values_equal(left: Any, right: Any) -> bool:
        try:
            return canonical_bytes(left) == canonical_bytes(right)
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _normalization_row_dict(row: Any) -> dict[str, Any]:
        return {
            "normalization_id": row.normalization_id,
            "case_id": row.case_id,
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
            "created_at": row.created_at,
        }

    def _load_evidence_segment(
        self,
        *,
        tenant_id: str,
        case_id: str,
        evidence_id: str,
        context_cache: dict[tuple[str, str, str, str], dict[str, Any]] | None = None,
    ) -> tuple[EvidenceRecordRow, dict[str, Any], Any]:
        """Reload the verified extraction and return the exact value linked by E."""
        evidence = self.repository.get_for_case(
            tenant_id=tenant_id,
            case_id=case_id,
            evidence_id=evidence_id,
        )
        provenance = evidence.provenance_json
        if not isinstance(provenance, dict):
            raise EvidenceIntegrityError("Evidence provenance is not a JSON object.")
        source_details = provenance.get("source")
        extraction_details = provenance.get("extraction")
        segment_details = provenance.get("segment")
        if not all(isinstance(item, dict) for item in (source_details, extraction_details, segment_details)):
            raise EvidenceIntegrityError("Evidence provenance is missing source, extraction, or segment identity.")

        source_id = self._required_text(source_details.get("source_id"), "evidence source ID")
        extraction_id = self._required_text(extraction_details.get("extraction_id"), "evidence extraction ID")
        segment_id = self._required_text(segment_details.get("segment_id"), "evidence segment ID")
        source_observation = self.extraction_repository.get_source_observation_by_id(
            tenant_id=tenant_id,
            case_id=case_id,
            source_observation_id=source_id,
        )
        if source_observation is None:
            raise EvidenceIntegrityError("Evidence source observation is missing or no longer acquired.")

        cache_key = (tenant_id, case_id, source_observation.input_id, extraction_id)
        context = context_cache.get(cache_key) if context_cache is not None else None
        if context is None:
            context = self._load_extraction(
                tenant_id=tenant_id,
                case_id=case_id,
                input_id=source_observation.input_id,
                extraction_id=extraction_id,
            )
            if context_cache is not None:
                context_cache[cache_key] = context
        expected_extractor = context["document"]["extractor"]
        expected_runtime = expected_extractor.get("runtime_dependencies", [])
        if (
            evidence.source_id != context["source_id"]
            or evidence.artifact_id != context["extraction_artifact"].artifact_id
            or source_details.get("source_id") != context["source_id"]
            or source_details.get("source_kind") != context["source_observation"].source_kind
            or source_details.get("artifact_id") != context["source_artifact"].artifact_id
            or source_details.get("artifact_sha256") != context["source_artifact"].artifact_sha256
            or extraction_details.get("extraction_id") != context["extraction_id"]
            or extraction_details.get("extraction_observation_id") != context["extraction_observation"].source_id
            or extraction_details.get("contract_version") != context["document"].get("contract_version")
            or extraction_details.get("artifact_id") != context["extraction_artifact"].artifact_id
            or extraction_details.get("artifact_sha256") != context["extraction_artifact"].artifact_sha256
            or extraction_details.get("parent_artifact_id") != context["source_artifact"].artifact_id
            or extraction_details.get("extractor_id") != expected_extractor.get("id")
            or extraction_details.get("extractor_code_version") != expected_extractor.get("code_version")
            or extraction_details.get("extractor_version") != expected_extractor.get("version")
            or not self._canonical_values_equal(extraction_details.get("runtime_dependencies"), expected_runtime)
        ):
            raise EvidenceIntegrityError("Evidence provenance no longer matches the verified extraction lineage.")

        segments_by_id = context.get("_segments_by_id")
        if segments_by_id is None:
            index: dict[str, list[dict[str, Any]]] = {}
            for item in context["segments"]:
                if isinstance(item, dict) and isinstance(item.get("segment_id"), str):
                    index.setdefault(item["segment_id"], []).append(item)
            segments_by_id = index
            context["_segments_by_id"] = segments_by_id
        matches = segments_by_id.get(segment_id, [])
        if len(matches) != 1:
            raise EvidenceIntegrityError("Evidence segment is absent or duplicated in its extraction package.")
        segment = matches[0]
        locator = evidence.locator_json
        if (
            not isinstance(locator, dict)
            or segment.get("locator_type") != locator.get("locator_type")
            or not self._canonical_values_equal(segment.get("locator"), locator.get("locator"))
            or segment.get("kind") != segment_details.get("kind")
            or not self._canonical_values_equal(segment.get("metadata", {}), segment_details.get("metadata", {}))
        ):
            raise EvidenceIntegrityError("Evidence locator or segment kind differs from the immutable extraction package.")

        try:
            raw_value = json.loads(canonical_bytes(segment.get("value")).decode("utf-8"))
        except (TypeError, ValueError) as exc:
            raise EvidenceIntegrityError("Extracted segment value is not canonical JSON.") from exc
        return evidence, segment, raw_value

    def load_verified_segment(
        self,
        *,
        tenant_id: str,
        case_id: str,
        evidence_id: str,
        context_cache: dict[tuple[str, str, str, str], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Return a source-verified extracted segment for deterministic domain execution."""
        evidence, segment, raw_value = self._load_evidence_segment(
            tenant_id=tenant_id,
            case_id=case_id,
            evidence_id=evidence_id,
            context_cache=context_cache,
        )
        provenance = evidence.provenance_json
        return {
            "evidence": self._row_dict(evidence),
            "segment": segment,
            "raw_value": raw_value,
            "source": provenance["source"],
            "extraction": provenance["extraction"],
        }

    def inspect_evidence(
        self,
        *,
        tenant_id: str,
        case_id: str,
        evidence_id: str,
    ) -> dict[str, Any]:
        """Return one evidence record and its source-verified extracted segment."""
        evidence, segment, _raw_value = self._load_evidence_segment(
            tenant_id=tenant_id,
            case_id=case_id,
            evidence_id=evidence_id,
        )
        provenance = evidence.provenance_json
        return {
            "evidence": self._row_dict(evidence),
            "segment": segment,
            "source": provenance["source"],
            "extraction": provenance["extraction"],
        }

    def normalize_evidence_value(
        self,
        *,
        tenant_id: str,
        case_id: str,
        evidence_id: str,
        value_path: str,
        value_type: str,
    ) -> dict[str, Any]:
        """Normalize only the actual segment value recovered from its verified extraction."""
        if not isinstance(value_path, str) or not value_path.strip():
            raise ValueError("value_path must be a non-empty string")
        value_path = value_path.strip()
        if len(value_path) > 512:
            raise ValueError("value_path must not exceed 512 characters")

        evidence, segment, raw_value = self._load_evidence_segment(
            tenant_id=tenant_id,
            case_id=case_id,
            evidence_id=evidence_id,
        )
        normalized = normalize_typed_value(value_type, raw_value)
        raw_json = normalized["raw_value"]
        normalized_json = normalized["normalized_value"]
        input_sha256 = hashlib.sha256(canonical_bytes(raw_json)).hexdigest()
        output_sha256 = hashlib.sha256(canonical_bytes(normalized_json)).hexdigest()
        identity = {
            "contract": NORMALIZATION_CONTRACT,
            "tenant_id": tenant_id,
            "case_id": case_id,
            "evidence_id": evidence_id,
            "segment_id": segment["segment_id"],
            "value_path": value_path,
            "value_type": value_type,
            "normalizer_id": normalized["normalizer_id"],
            "normalizer_version": normalized["normalizer_version"],
            "input_sha256": input_sha256,
        }
        normalization_id = "norm-" + hashlib.sha256(canonical_bytes(identity)).hexdigest()[:59]
        provenance_json = {
            "contract": NORMALIZATION_CONTRACT,
            "normalizer_id": normalized["normalizer_id"],
            "normalizer_version": normalized["normalizer_version"],
            "transformations": normalized["transformations"],
            "assumptions": [],
            "source_evidence_id": evidence_id,
            "source_id": evidence.source_id,
            "extraction_id": evidence.provenance_json["extraction"]["extraction_id"],
            "evidence_provenance": evidence.provenance_json,
            "source_locator": evidence.locator_json,
            "segment_kind": segment["kind"],
            "input_sha256": input_sha256,
            "output_sha256": output_sha256,
        }
        row, replay = self.repository.create_normalization(
            tenant_id=tenant_id,
            case_id=case_id,
            evidence_id=evidence_id,
            normalization_id=normalization_id,
            value_path=value_path,
            value_type=value_type,
            normalizer_id=normalized["normalizer_id"],
            normalizer_version=normalized["normalizer_version"],
            raw_value_json=raw_json,
            normalized_value_json=normalized_json,
            input_sha256=input_sha256,
            output_sha256=output_sha256,
            source_locator_json=evidence.locator_json,
            provenance_json=provenance_json,
        )
        return {
            "normalization": self._normalization_row_dict(row),
            "idempotent_replay": replay,
        }

    def list_normalizations(
        self,
        *,
        tenant_id: str,
        case_id: str,
        evidence_id: str,
        limit: int = 100,
        offset: int = 0,
        value_path: str | None = None,
        value_type: str | None = None,
    ) -> dict[str, Any]:
        if value_path is not None and (not value_path.strip() or len(value_path) > 512):
            raise ValueError("value_path must contain 1-512 characters")
        if value_type is not None and (
            not isinstance(value_type, str)
            or value_type not in {
                "date", "datetime", "quantity", "currency", "identifier", "party", "event"
            }
        ):
            raise ValueError("unsupported value_type filter")
        rows, total = self.repository.list_normalizations_for_evidence(
            tenant_id=tenant_id,
            case_id=case_id,
            evidence_id=evidence_id,
            limit=limit,
            offset=offset,
            value_path=value_path.strip() if value_path is not None else None,
            value_type=value_type,
        )
        return {
            "case_id": case_id,
            "evidence_id": evidence_id,
            "limit": limit,
            "offset": offset,
            "total": total,
            "returned": len(rows),
            "results": [self._normalization_row_dict(row) for row in rows],
        }

    def list_review_events(
        self,
        *,
        tenant_id: str,
        case_id: str,
        evidence_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        rows, total = self.repository.list_review_events_for_evidence(
            tenant_id=tenant_id,
            case_id=case_id,
            evidence_id=evidence_id,
            limit=limit,
            offset=offset,
        )
        return {
            "case_id": case_id,
            "evidence_id": evidence_id,
            "limit": limit,
            "offset": offset,
            "total": total,
            "returned": len(rows),
            "results": [self._review_event_dict(row) for row in rows],
        }

    def list_evidence(
        self,
        *,
        tenant_id: str,
        case_id: str,
        limit: int = 100,
        offset: int = 0,
        review_state: str | None = None,
    ) -> dict[str, Any]:
        rows, total = self.repository.list_for_case(
            tenant_id=tenant_id,
            case_id=case_id,
            limit=limit,
            offset=offset,
            review_state=review_state,
        )
        return {
            "case_id": case_id,
            "limit": limit,
            "offset": offset,
            "total": total,
            "returned": len(rows),
            "results": [self._row_dict(row) for row in rows],
        }

    def get_evidence(
        self, *, tenant_id: str, case_id: str, evidence_id: str
    ) -> dict[str, Any]:
        row = self.repository.get_for_case(
            tenant_id=tenant_id,
            case_id=case_id,
            evidence_id=evidence_id,
        )
        return self._row_dict(row)
