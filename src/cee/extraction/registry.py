"""Extensible adapter registry and common deterministic extraction contract."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from importlib.metadata import PackageNotFoundError, version as package_version
import json
import platform
from typing import Any, Protocol

from .models import (
    EXTRACTION_CONTRACT_VERSION,
    ExtractedSegment,
    ExtractionResult,
    ExtractionStatus,
)


class UnsupportedFormatError(ValueError):
    """The input format has no registered extraction adapter."""


class UnreadableDocumentError(ValueError):
    """The format is known, but its content cannot be read reliably."""

    def __init__(self, message: str, *, code: str = "DOCUMENT_UNREADABLE") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class AdapterOutput:
    metadata: dict[str, Any] = field(default_factory=dict)
    warnings: tuple[dict[str, Any], ...] = ()
    status: ExtractionStatus | None = None
    failure_code: str | None = None


class ExtractionAdapter(Protocol):
    extractor_id: str
    version: str
    runtime_dependencies: tuple[str, ...]

    def matches(self, data: bytes, filename: str, media_type: str) -> bool:
        ...

    def extract(
        self,
        data: bytes,
        *,
        filename: str,
        media_type: str,
        options: dict[str, Any],
        collector: "SegmentCollector",
    ) -> AdapterOutput:
        ...


class SegmentCollector:
    """Bounded segment writer shared by all adapters."""

    def __init__(self, limit: int) -> None:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("max_segments must be a positive integer")
        self.limit = limit
        self.segments: list[ExtractedSegment] = []
        self.truncated = False

    LOCATOR_TYPES = {
        "pdf_page_text": "pdf_page",
        "pdf_table": "pdf_table_region",
        "heading": "docx_paragraph",
        "paragraph": "docx_paragraph",
        "docx_table_cell": "docx_table_cell",
        "xlsx_cell": "xlsx_cell",
        "csv_row": "csv_row",
        "html_title": "html_css_selector",
        "html_heading": "html_css_selector",
        "html_text_block": "html_css_selector",
        "html_table_row": "html_table_row",
        "html_link": "html_css_selector",
        "json_value": "json_path",
        "json_container": "json_path",
        "json_object": "json_path",
        "text_line": "text_line",
        "ocr_text": "image_frame",
    }

    def add(
        self,
        kind: str,
        value: Any,
        locator: dict[str, Any],
        metadata: dict[str, Any] | None = None,
        *,
        locator_type: str | None = None,
    ) -> bool:
        if len(self.segments) >= self.limit:
            self.truncated = True
            return False
        selected_locator_type = locator_type or self.LOCATOR_TYPES.get(kind)
        if not isinstance(selected_locator_type, str) or not selected_locator_type.strip():
            raise ValueError(
                f"segment kind {kind!r} requires an explicit locator_type"
            )
        segment_metadata = dict(metadata or {})
        segment_metadata.setdefault("text_provenance", "native")
        self.segments.append(
            ExtractedSegment(
                segment_id=f"segment-{len(self.segments) + 1:08d}",
                kind=kind,
                value=value,
                locator_type=selected_locator_type,
                locator=dict(locator),
                metadata=segment_metadata,
            )
        )
        return True


class ExtractionAdapterRegistry:
    """Register format adapters without closing the platform to new formats."""

    def __init__(self) -> None:
        self._adapters: dict[str, ExtractionAdapter] = {}

    def register(self, adapter: ExtractionAdapter, *, replace: bool = False) -> None:
        name = getattr(adapter, "extractor_id", None)
        version = getattr(adapter, "version", None)
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise ValueError("extractor_id must contain 1-100 characters")
        if not isinstance(version, str) or not version.strip() or len(version) > 40:
            raise ValueError("extractor version must contain 1-40 characters")
        dependencies = getattr(adapter, "runtime_dependencies", None)
        if not isinstance(dependencies, (tuple, list)):
            raise ValueError(
                "every extractor must declare runtime_dependencies (use an empty tuple for standard-library-only adapters)"
            )
        if any(
            not isinstance(item, str) or not item.strip() or len(item) > 128
            for item in dependencies
        ):
            raise ValueError("runtime_dependencies must contain non-empty distribution names")
        if name in self._adapters and not replace:
            raise ValueError(f"extractor {name!r} is already registered")
        self._adapters[name] = adapter

    def get(self, extractor_id: str) -> ExtractionAdapter | None:
        return self._adapters.get(extractor_id)

    def list_adapters(self) -> list[dict[str, str]]:
        return [
            {"extractor_id": adapter.extractor_id, "version": adapter.version}
            for adapter in sorted(self._adapters.values(), key=lambda item: item.extractor_id)
        ]

    def resolve(self, data: bytes, filename: str, media_type: str) -> ExtractionAdapter | None:
        for adapter in self._adapters.values():
            if adapter.matches(data, filename, media_type):
                return adapter
        return None

    @staticmethod
    def describe(
        adapter: ExtractionAdapter | None,
        *,
        options: dict[str, Any] | None = None,
        include_external_runtime: bool = True,
    ) -> dict[str, Any]:
        """Return the exact adapter and parser runtime versions used for this result."""
        if adapter is None:
            return {
                "extractor_id": "none",
                "extractor_code_version": "0",
                "extractor_version": "none/0",
                "runtime_dependencies": (
                    {"name": "python", "version": platform.python_version(), "kind": "runtime"},
                ),
            }

        dependencies = []
        runtime_packages = set(getattr(adapter, "runtime_dependencies", ()))
        if (options or {}).get("ocr"):
            runtime_packages.update(("Pillow", "pytesseract"))
        for distribution in sorted(runtime_packages):
            try:
                installed_version = package_version(distribution)
            except PackageNotFoundError:
                installed_version = "not-installed"
            dependencies.append({
                "name": distribution,
                "version": installed_version,
                "kind": "python-distribution",
            })

        runtime_options = dict(options or {})
        if include_external_runtime and (
            runtime_options.get("ocr") or adapter.extractor_id == "tesseract-ocr"
        ):
            from .ocr import TesseractOCRAdapter

            dependencies.append(TesseractOCRAdapter.engine_dependency())

        dependencies.append({
            "name": "python",
            "version": platform.python_version(),
            "kind": "runtime",
        })
        code_version = adapter.version
        composite_version = ";".join(
            [f"adapter/{code_version}"]
            + [f"{item['name']}/{item['version']}" for item in dependencies]
        )
        return {
            "extractor_id": adapter.extractor_id,
            "extractor_code_version": code_version,
            "extractor_version": composite_version,
            "runtime_dependencies": tuple(dependencies),
        }

    def runtime_manifest(self, *, options: dict[str, Any] | None = None) -> dict[str, Any]:
        """Fingerprint installed adapter/parser packages for API-worker parity."""
        adapters = []
        for adapter in sorted(self._adapters.values(), key=lambda item: item.extractor_id):
            descriptor = self.describe(
                adapter,
                options=options,
                include_external_runtime=False,
            )
            adapters.append({
                "extractor_id": adapter.extractor_id,
                "extractor_code_version": descriptor["extractor_code_version"],
                "extractor_version": descriptor["extractor_version"],
                "runtime_dependencies": list(descriptor["runtime_dependencies"]),
            })
        value = {"adapters": adapters}
        encoded = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        return {"sha256": hashlib.sha256(encoded).hexdigest(), **value}

    @staticmethod
    def _fallback_extraction_id(
        *,
        source_artifact_id: str,
        source_observation_id: str,
        source_sha256: str,
        filename: str,
        media_type: str,
        options: dict[str, Any],
        descriptor: dict[str, Any],
    ) -> str:
        identity = {
            "source_artifact_id": source_artifact_id,
            "source_observation_id": source_observation_id,
            "source_sha256": source_sha256,
            "filename": filename,
            "media_type": media_type,
            "options": options,
            "contract_version": EXTRACTION_CONTRACT_VERSION,
            "extractor_version": descriptor["extractor_version"],
        }
        encoded = json.dumps(
            identity, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
        return "extraction-" + hashlib.sha256(encoded).hexdigest()[:53]

    def extract(
        self,
        data: bytes,
        *,
        source_artifact_id: str,
        source_observation_id: str,
        source_sha256: str,
        filename: str,
        media_type: str,
        options: dict[str, Any] | None = None,
        max_segments: int = 100_000,
        extraction_id: str | None = None,
        adapter: ExtractionAdapter | None = None,
        descriptor: dict[str, Any] | None = None,
    ) -> ExtractionResult:
        if not isinstance(data, bytes):
            raise TypeError("extraction input must be bytes")
        if not isinstance(filename, str) or not filename.strip():
            filename = "source.bin"
        normalized_media_type = (
            media_type.split(";", 1)[0].strip().lower()
            if isinstance(media_type, str) and media_type.strip()
            else "application/octet-stream"
        )
        options_value = dict(options or {})
        collector = SegmentCollector(max_segments)
        selected_adapter = adapter or self.resolve(data, filename, normalized_media_type)
        selected_descriptor = descriptor or self.describe(
            selected_adapter, options=options_value
        )
        result_id = extraction_id or self._fallback_extraction_id(
            source_artifact_id=source_artifact_id,
            source_observation_id=source_observation_id,
            source_sha256=source_sha256,
            filename=filename,
            media_type=normalized_media_type,
            options=options_value,
            descriptor=selected_descriptor,
        )

        if selected_adapter is None:
            return ExtractionResult(
                extraction_id=result_id,
                source_observation_id=source_observation_id,
                source_artifact_id=source_artifact_id,
                source_sha256=source_sha256,
                source_media_type=normalized_media_type,
                source_name=filename,
                contract_version=EXTRACTION_CONTRACT_VERSION,
                extractor_id="none",
                extractor_code_version="0",
                extractor_version="none/0",
                status=ExtractionStatus.UNSUPPORTED,
                runtime_dependencies=tuple(selected_descriptor["runtime_dependencies"]),
                warnings=({"code": "NO_MATCHING_EXTRACTOR", "detail": "No registered adapter matches the media type or file signature."},),
                failure_code="UNSUPPORTED_FORMAT",
            )

        try:
            output = selected_adapter.extract(
                data,
                filename=filename,
                media_type=normalized_media_type,
                options=options_value,
                collector=collector,
            )
        except UnreadableDocumentError as exc:
            return ExtractionResult(
                extraction_id=result_id,
                source_observation_id=source_observation_id,
                source_artifact_id=source_artifact_id,
                source_sha256=source_sha256,
                source_media_type=normalized_media_type,
                source_name=filename,
                contract_version=EXTRACTION_CONTRACT_VERSION,
                extractor_id=selected_adapter.extractor_id,
                extractor_code_version=selected_descriptor["extractor_code_version"],
                extractor_version=selected_descriptor["extractor_version"],
                status=ExtractionStatus.UNREADABLE,
                runtime_dependencies=tuple(selected_descriptor["runtime_dependencies"]),
                warnings=({"code": exc.code, "detail": str(exc)[:1000]},),
                failure_code=exc.code,
            )

        warnings = list(output.warnings)
        has_partial_warning = any(item.get("partial", True) for item in warnings)
        status = output.status
        failure_code = output.failure_code
        if collector.truncated:
            warnings.append({
                "code": "SEGMENT_LIMIT_REACHED",
                "detail": f"Extraction stopped after {max_segments} segments.",
                "partial": True,
            })
            status = ExtractionStatus.PARTIAL
            failure_code = failure_code or "SEGMENT_LIMIT_REACHED"
        elif status is None:
            if has_partial_warning and collector.segments:
                status = ExtractionStatus.PARTIAL
            elif not collector.segments:
                status = ExtractionStatus.EMPTY
            else:
                status = ExtractionStatus.EXTRACTED
        if has_partial_warning and collector.segments and status == ExtractionStatus.EXTRACTED:
            status = ExtractionStatus.PARTIAL

        return ExtractionResult(
            extraction_id=result_id,
            source_observation_id=source_observation_id,
            source_artifact_id=source_artifact_id,
            source_sha256=source_sha256,
            source_media_type=normalized_media_type,
            source_name=filename,
            contract_version=EXTRACTION_CONTRACT_VERSION,
            extractor_id=selected_adapter.extractor_id,
            extractor_code_version=selected_descriptor["extractor_code_version"],
            extractor_version=selected_descriptor["extractor_version"],
            status=status,
            runtime_dependencies=tuple(selected_descriptor["runtime_dependencies"]),
            segments=tuple(collector.segments),
            warnings=tuple(warnings),
            metadata=dict(output.metadata),
            failure_code=failure_code,
        )
