"""Versioned, source-located extraction result contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


EXTRACTION_CONTRACT_VERSION = "1.0.0"
EXTRACTION_RESULT_MEDIA_TYPE = "application/vnd.cee.extraction+json"


class ExtractionStatus(str, Enum):
    EXTRACTED = "extracted"
    EMPTY = "empty"
    PARTIAL = "partial"
    UNREADABLE = "unreadable"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class ExtractedSegment:
    """One reviewable piece of extracted content and its exact source locator."""

    segment_id: str
    kind: str
    value: Any
    locator_type: str
    locator: dict[str, Any]
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "kind": self.kind,
            "value": self.value,
            "locator_type": self.locator_type,
            "locator": self.locator,
            "metadata": self.metadata,
        }


@dataclass(frozen=True)
class ExtractionResult:
    """Deterministic extraction output; it never mutates or replaces the source."""

    extraction_id: str
    source_observation_id: str
    source_artifact_id: str
    source_sha256: str
    source_media_type: str
    source_name: str
    contract_version: str
    extractor_id: str
    extractor_code_version: str
    extractor_version: str
    status: ExtractionStatus
    runtime_dependencies: tuple[dict[str, str], ...] = ()
    segments: tuple[ExtractedSegment, ...] = ()
    warnings: tuple[dict[str, Any], ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    failure_code: str | None = None

    @property
    def extracted_char_count(self) -> int:
        total = 0
        for segment in self.segments:
            value = segment.value
            if isinstance(value, str):
                total += len(value)
            elif value is not None:
                total += len(str(value))
        return total

    def to_dict(self) -> dict[str, Any]:
        return {
            "extraction_id": self.extraction_id,
            "contract_version": self.contract_version,
            "source": {
                "source_id": self.source_observation_id,
                "artifact_id": self.source_artifact_id,
                "sha256": self.source_sha256,
                "media_type": self.source_media_type,
                "name": self.source_name,
            },
            "extractor": {
                "id": self.extractor_id,
                "code_version": self.extractor_code_version,
                "version": self.extractor_version,
                "runtime_dependencies": list(self.runtime_dependencies),
            },
            "status": self.status.value,
            "segment_count": len(self.segments),
            "extracted_char_count": self.extracted_char_count,
            "failure_code": self.failure_code,
            "warnings": list(self.warnings),
            "metadata": self.metadata,
            "segments": [segment.to_dict() for segment in self.segments],
        }
