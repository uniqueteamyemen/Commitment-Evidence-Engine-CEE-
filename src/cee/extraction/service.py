"""Durable extraction orchestration over the existing CEE worker and artifact store."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import os
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from sqlalchemy.exc import IntegrityError

from ..artifacts.store import ArtifactIntegrityError, ArtifactStore
from ..jobs.repository import JobCaseNotFoundError, PipelineJobRepository
from ..persistence.models import ArtifactRow
from ..runtime.contracts import JobStage
from ..schema import canonical_bytes
from ..storage import ArtifactStorage
from .adapters import build_default_registry, register_extractor_modules
from .models import (
    EXTRACTION_CONTRACT_VERSION,
    EXTRACTION_RESULT_MEDIA_TYPE,
    ExtractionResult,
    ExtractionStatus,
)
from .registry import ExtractionAdapterRegistry, UnreadableDocumentError
from .repository import (
    ExtractionInputNotFoundError,
    ExtractionRepository,
    ExtractionSourceNotFoundError,
)


class NoExtractableArtifactsError(ValueError):
    """The input has no acquired source artifact that can be extracted."""


class ExtractionService:
    """Register one deterministic extraction job per input/source/configuration."""

    def __init__(
        self,
        *,
        repository: ExtractionRepository,
        job_repository: PipelineJobRepository,
        storage: ArtifactStorage,
        registry: ExtractionAdapterRegistry | None = None,
        max_input_bytes: int = 256 * 1024 * 1024,
        default_max_segments: int = 100_000,
        max_segments_ceiling: int = 1_000_000,
    ) -> None:
        if isinstance(max_input_bytes, bool) or not isinstance(max_input_bytes, int) or max_input_bytes < 1:
            raise ValueError("max_input_bytes must be a positive integer")
        if isinstance(default_max_segments, bool) or not isinstance(default_max_segments, int) or default_max_segments < 1:
            raise ValueError("default_max_segments must be a positive integer")
        if isinstance(max_segments_ceiling, bool) or not isinstance(max_segments_ceiling, int) or max_segments_ceiling < default_max_segments:
            raise ValueError("max_segments_ceiling must be at least default_max_segments")
        self.repository = repository
        self.jobs = job_repository
        self.store = ArtifactStore(storage)
        self.registry = registry if registry is not None else build_default_registry()
        self.max_input_bytes = max_input_bytes
        self.default_max_segments = default_max_segments
        self.max_segments_ceiling = max_segments_ceiling

    def _options(self, options: dict[str, Any] | None) -> dict[str, Any]:
        if options is None:
            value: dict[str, Any] = {}
        elif isinstance(options, dict):
            value = dict(options)
        else:
            raise ValueError("extraction options must be a JSON object")
        for name, default, ceiling in (
            ("max_segments", self.default_max_segments, self.max_segments_ceiling),
            ("max_archive_entries", 20_000, 100_000),
            ("max_archive_uncompressed_bytes", 500 * 1024 * 1024, 2 * 1024 * 1024 * 1024),
            ("max_json_depth", 256, 2_000),
            ("max_cells", 1_000_000, 10_000_000),
            ("ocr_dpi", 180, 600),
        ):
            item = value.get(name, default)
            if isinstance(item, bool) or not isinstance(item, int) or not 1 <= item <= ceiling:
                raise ValueError(f"{name} must be an integer from 1 to {ceiling}")
            value[name] = item
        if "ocr" in value and not isinstance(value["ocr"], bool):
            raise ValueError("ocr must be boolean")
        language = value.get("ocr_language", "eng")
        if (
            not isinstance(language, str)
            or not language.strip()
            or len(language) > 64
            or any(not (char.isalnum() or char in "_+-") for char in language)
        ):
            raise ValueError("ocr_language must contain supported Tesseract language identifiers")
        value["ocr_language"] = language.strip()
        delimiter = value.get("delimiter")
        if delimiter is not None and (not isinstance(delimiter, str) or len(delimiter) != 1):
            raise ValueError("CSV delimiter must be one character")
        quotechar = value.get("quotechar", '"')
        if not isinstance(quotechar, str) or len(quotechar) != 1:
            raise ValueError("CSV quotechar must be one character")
        value["quotechar"] = quotechar
        # Reject NaN, non-JSON objects, and values that cannot be persisted in a job.
        canonical_bytes(value)
        return value

    def enqueue_input(
        self, *, tenant_id: str, case_id: str, input_id: str,
        options: dict[str, Any] | None = None, max_attempts: int = 3,
    ) -> list[Any]:
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or not 1 <= max_attempts <= 10:
            raise ValueError("max_attempts must be between 1 and 10")
        options_value = self._options(options)
        options_sha256 = hashlib.sha256(canonical_bytes(options_value)).hexdigest()
        runtime_manifest_sha256 = self.registry.runtime_manifest(
            options=options_value
        )["sha256"]
        input_row = self.repository.get_input(
            tenant_id=tenant_id, case_id=case_id, input_id=input_id
        )
        if input_row is None:
            raise ExtractionInputNotFoundError(input_id)
        source_artifacts = self.repository.list_source_artifacts(
            tenant_id=tenant_id, case_id=case_id, input_id=input_id
        )
        if not source_artifacts:
            raise NoExtractableArtifactsError(
                "The input has no acquired original or web-page artifacts to extract."
            )

        jobs = []
        for artifact, source_observation in source_artifacts:
            identity = {
                "tenant_id": tenant_id,
                "case_id": case_id,
                "input_id": input_id,
                "source_artifact_id": artifact.artifact_id,
                "source_observation_id": source_observation.source_id,
                "source_sha256": artifact.artifact_sha256,
                "contract_version": EXTRACTION_CONTRACT_VERSION,
                "options_sha256": options_sha256,
                "max_attempts": max_attempts,
                "runtime_manifest_sha256": runtime_manifest_sha256,
            }
            digest = hashlib.sha256(canonical_bytes(identity)).hexdigest()
            job_id = "extract-" + digest[:56]
            payload = {
                "input_id": input_id,
                "source_artifact_id": artifact.artifact_id,
                "source_observation_id": source_observation.source_id,
                "source_sha256": artifact.artifact_sha256,
                "source_name": self._source_name(input_row.original_name, artifact.source_uri),
                "media_type": artifact.media_type,
                "options": options_value,
                "options_sha256": options_sha256,
                "contract_version": EXTRACTION_CONTRACT_VERSION,
                "max_attempts": max_attempts,
                "runtime_manifest_sha256": runtime_manifest_sha256,
            }
            try:
                job = self.jobs.create_job(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    stage=JobStage.EXTRACTION,
                    payload=payload,
                    max_attempts=max_attempts,
                    job_id=job_id,
                )
            except IntegrityError:
                job = self.jobs.get_job(
                    tenant_id=tenant_id, case_id=case_id, job_id=job_id
                )
                if job is None:
                    raise
                if job.payload_json != payload:
                    raise RuntimeError("deterministic extraction job ID payload conflict")
            jobs.append(job)
        return jobs

    @staticmethod
    def _source_name(original_name: str | None, source_uri: str | None) -> str:
        if original_name:
            return original_name
        if source_uri:
            name = PurePosixPath(urlsplit(source_uri).path).name
            return name or source_uri
        return "source.bin"

    def _result_for_oversize(
        self, *, source_artifact: ArtifactRow, source_observation_id: str,
        source_name: str, extraction_id: str, descriptor: dict[str, Any],
    ) -> ExtractionResult:
        return ExtractionResult(
            extraction_id=extraction_id,
            source_observation_id=source_observation_id,
            source_artifact_id=source_artifact.artifact_id,
            source_sha256=source_artifact.artifact_sha256,
            source_media_type=source_artifact.media_type,
            source_name=source_name,
            contract_version=EXTRACTION_CONTRACT_VERSION,
            extractor_id="none",
            extractor_code_version=descriptor["extractor_code_version"],
            extractor_version=descriptor["extractor_version"],
            status=ExtractionStatus.UNREADABLE,
            runtime_dependencies=tuple(descriptor["runtime_dependencies"]),
            warnings=({
                "code": "EXTRACTION_INPUT_TOO_LARGE",
                "detail": f"Source exceeds the configured extraction limit of {self.max_input_bytes} bytes.",
            },),
            failure_code="EXTRACTION_INPUT_TOO_LARGE",
        )

    @staticmethod
    def _build_extraction_id(
        *,
        tenant_id: str,
        case_id: str,
        input_id: str,
        source_artifact: ArtifactRow,
        source_observation_id: str,
        options_sha256: str,
        descriptor: dict[str, Any],
    ) -> str:
        identity = {
            "tenant_id": tenant_id,
            "case_id": case_id,
            "input_id": input_id,
            "source_artifact_id": source_artifact.artifact_id,
            "source_observation_id": source_observation_id,
            "source_sha256": source_artifact.artifact_sha256,
            "options_sha256": options_sha256,
            "contract_version": EXTRACTION_CONTRACT_VERSION,
            "extractor_id": descriptor["extractor_id"],
            "extractor_version": descriptor["extractor_version"],
        }
        return "extraction-" + hashlib.sha256(canonical_bytes(identity)).hexdigest()[:53]

    def handle_job(self, context: Any, payload: dict[str, Any]) -> dict[str, Any]:
        job = context.job
        input_id = payload.get("input_id")
        source_artifact_id = payload.get("source_artifact_id")
        source_observation_id = payload.get("source_observation_id")
        if (
            not isinstance(input_id, str) or not input_id
            or not isinstance(source_artifact_id, str) or not source_artifact_id
            or not isinstance(source_observation_id, str) or not source_observation_id
        ):
            from ..jobs.worker import PermanentJobError
            raise PermanentJobError("INVALID_EXTRACTION_JOB", "Extraction job is missing its input or source artifact ID.")
        context.check_cancelled()
        if payload.get("contract_version") != EXTRACTION_CONTRACT_VERSION:
            from ..jobs.worker import PermanentJobError
            raise PermanentJobError(
                "EXTRACTION_CONTRACT_VERSION_MISMATCH",
                "The queued extraction job targets an unsupported contract version.",
            )
        source_artifact = self.repository.get_source_artifact(
            tenant_id=job.tenant_id,
            case_id=job.case_id,
            input_id=input_id,
            artifact_id=source_artifact_id,
        )
        if source_artifact is None:
            from ..jobs.worker import PermanentJobError
            raise PermanentJobError(
                "EXTRACTION_SOURCE_NOT_FOUND",
                "The selected source artifact is not linked to this input.",
            )
        source_observation = self.repository.get_source_observation(
            tenant_id=job.tenant_id,
            case_id=job.case_id,
            input_id=input_id,
            source_observation_id=source_observation_id,
            artifact_id=source_artifact_id,
        )
        if source_observation is None:
            from ..jobs.worker import PermanentJobError
            raise PermanentJobError(
                "EXTRACTION_SOURCE_OBSERVATION_NOT_FOUND",
                "The selected source observation does not identify this acquired artifact.",
            )
        if source_artifact.artifact_sha256 != payload.get("source_sha256"):
            from ..jobs.worker import PermanentJobError
            raise PermanentJobError(
                "EXTRACTION_SOURCE_CHANGED",
                "Source artifact digest differs from the queued extraction manifest.",
            )

        options = self._options(payload.get("options"))
        options_sha256 = hashlib.sha256(canonical_bytes(options)).hexdigest()
        if options_sha256 != payload.get("options_sha256"):
            from ..jobs.worker import PermanentJobError
            raise PermanentJobError(
                "EXTRACTION_OPTIONS_CHANGED",
                "Extraction options differ from the queued job manifest.",
            )
        current_runtime_manifest = self.registry.runtime_manifest(options=options)
        if current_runtime_manifest["sha256"] != payload.get("runtime_manifest_sha256"):
            from ..jobs.worker import PermanentJobError
            raise PermanentJobError(
                "EXTRACTION_RUNTIME_MISMATCH",
                "API and worker extraction adapter/runtime manifests differ.",
            )

        source_name = payload.get("source_name") or "source.bin"
        try:
            with self.store.open_verified(
                source_artifact.storage_key,
                expected_sha256=source_artifact.artifact_sha256,
                expected_byte_length=source_artifact.byte_length,
            ) as source:
                data = source.read(self.max_input_bytes + 1)
        except (FileNotFoundError, ArtifactIntegrityError) as exc:
            from ..jobs.worker import PermanentJobError
            raise PermanentJobError(
                "SOURCE_ARTIFACT_INTEGRITY_ERROR",
                "The original source artifact is missing or does not match its recorded digest.",
            ) from exc

        media_type = payload.get("media_type") or source_artifact.media_type
        if len(data) > self.max_input_bytes:
            adapter = None
            descriptor = self.registry.describe(None, options=options)
        else:
            adapter = self.registry.resolve(data, source_name, media_type)
            descriptor = self.registry.describe(adapter, options=options)

        extraction_id = self._build_extraction_id(
            tenant_id=job.tenant_id,
            case_id=job.case_id,
            input_id=input_id,
            source_artifact=source_artifact,
            source_observation_id=source_observation_id,
            options_sha256=options_sha256,
            descriptor=descriptor,
        )
        prior = self.repository.latest_matching_extraction(
            tenant_id=job.tenant_id,
            case_id=job.case_id,
            input_id=input_id,
            extraction_id=extraction_id,
        )
        if prior is not None:
            details = prior.observation_json or {}
            result_artifact = self.repository.get_artifact(
                tenant_id=job.tenant_id,
                case_id=job.case_id,
                artifact_id=details["extraction_artifact_id"],
            )
            if result_artifact is not None:
                try:
                    with self.store.open_verified(
                        result_artifact.storage_key,
                        expected_sha256=result_artifact.artifact_sha256,
                        expected_byte_length=result_artifact.byte_length,
                    ):
                        context.update_progress(990)
                        upstream_source_id = details.get("source_observation_id")
                        return {
                            "status": prior.outcome,
                            "extraction_id": extraction_id,
                            "source_id": upstream_source_id,
                            "source_observation_id": upstream_source_id,
                            "extraction_observation_id": prior.source_id,
                            "extraction_artifact_id": result_artifact.artifact_id,
                            "reused_checkpoint": True,
                        }
                except (FileNotFoundError, ArtifactIntegrityError):
                    # Regenerate a missing/corrupt derived object from its verified source.
                    pass

        if len(data) > self.max_input_bytes:
            result = self._result_for_oversize(
                source_artifact=source_artifact,
                source_name=source_name,
                source_observation_id=source_observation_id,
                extraction_id=extraction_id,
                descriptor=descriptor,
            )
        else:
            result = self.registry.extract(
                data,
                source_artifact_id=source_artifact.artifact_id,
                source_observation_id=source_observation_id,
                source_sha256=source_artifact.artifact_sha256,
                filename=source_name,
                media_type=media_type,
                options=options,
                max_segments=options["max_segments"],
                extraction_id=extraction_id,
                adapter=adapter,
                descriptor=descriptor,
            )

        context.check_cancelled()
        document = result.to_dict()
        document["request_options_sha256"] = options_sha256
        document["input_id"] = input_id
        serialized = canonical_bytes(document)
        output_sha256 = hashlib.sha256(serialized).hexdigest()
        existing = self.repository.find_artifact_by_digest(
            tenant_id=job.tenant_id,
            case_id=job.case_id,
            sha256=output_sha256,
        )
        tenant_key = hashlib.sha256(job.tenant_id.encode("utf-8")).hexdigest()
        case_key = hashlib.sha256(job.case_id.encode("utf-8")).hexdigest()
        storage_key = (
            existing.storage_key if existing is not None else
            f"tenants/{tenant_key}/cases/{case_key}/extractions/{output_sha256}.json"
        )
        if existing is not None and existing.parent_artifact_id != source_artifact.artifact_id:
            from ..jobs.worker import PermanentJobError
            raise PermanentJobError(
                "EXTRACTION_DIGEST_CONFLICT",
                "A matching extraction digest is already attached to another source.",
            )
        extraction_artifact = existing or ArtifactRow(
            artifact_id=f"artifact-{uuid4().hex}",
            tenant_id=job.tenant_id,
            case_id=job.case_id,
            artifact_sha256=output_sha256,
            storage_key=storage_key,
            artifact_kind="extraction_result",
            media_type=EXTRACTION_RESULT_MEDIA_TYPE,
            byte_length=len(serialized),
            source_uri=source_artifact.source_uri,
            source_locator={
                "extraction_id": result.extraction_id,
                "source_observation_id": source_observation_id,
                "extraction_contract_version": EXTRACTION_CONTRACT_VERSION,
                "extractor_id": result.extractor_id,
                "extractor_code_version": result.extractor_code_version,
                "extractor_version": result.extractor_version,
                "runtime_dependencies": list(result.runtime_dependencies),
                "source_artifact_id": source_artifact.artifact_id,
                "source_artifact_sha256": source_artifact.artifact_sha256,
                "input_id": input_id,
            },
            parent_artifact_id=source_artifact.artifact_id,
            created_at=datetime.now(timezone.utc),
        )
        stored_ok = False
        if existing is not None:
            try:
                with self.store.open_verified(
                    existing.storage_key,
                    expected_sha256=existing.artifact_sha256,
                    expected_byte_length=existing.byte_length,
                ):
                    stored_ok = True
            except (FileNotFoundError, ArtifactIntegrityError):
                stored_ok = False
        if not stored_ok:
            import io
            self.store.put_verified(
                storage_key,
                io.BytesIO(serialized),
                expected_sha256=output_sha256,
                expected_byte_length=len(serialized),
            )

        try:
            persisted, observation = self.repository.persist_extraction(
                tenant_id=job.tenant_id,
                case_id=job.case_id,
                input_id=input_id,
                source_artifact=source_artifact,
                extraction_artifact=extraction_artifact,
                status=result.status.value,
                segment_count=len(result.segments),
                extracted_char_count=result.extracted_char_count,
                failure_code=result.failure_code,
                observation={
                    "extraction_id": result.extraction_id,
                    "source_observation_id": source_observation_id,
                    "contract_version": EXTRACTION_CONTRACT_VERSION,
                    "extractor_id": result.extractor_id,
                    "extractor_code_version": result.extractor_code_version,
                    "extractor_version": result.extractor_version,
                    "runtime_dependencies": list(result.runtime_dependencies),
                    "source_artifact_id": source_artifact.artifact_id,
                    "source_sha256": source_artifact.artifact_sha256,
                    "options_sha256": options_sha256,
                    "segment_count": len(result.segments),
                    "warning_count": len(result.warnings),
                    "extracted_char_count": result.extracted_char_count,
                },
            )
        except ExtractionInputNotFoundError as exc:
            from ..jobs.worker import PermanentJobError
            raise PermanentJobError("EXTRACTION_INPUT_NOT_FOUND", "Input disappeared during extraction.") from exc
        except ExtractionSourceNotFoundError as exc:
            from ..jobs.worker import PermanentJobError
            raise PermanentJobError("EXTRACTION_SOURCE_NOT_FOUND", "Source artifact is no longer linked to the input.") from exc

        context.update_progress(990)
        return {
            "status": result.status.value,
            "extraction_id": result.extraction_id,
            "source_id": source_observation_id,
            "source_observation_id": source_observation_id,
            "extraction_observation_id": observation.source_id,
            "source_artifact_id": source_artifact.artifact_id,
            "extraction_artifact_id": persisted.artifact_id,
            "segment_count": len(result.segments),
            "extracted_char_count": result.extracted_char_count,
        }


def build_extraction_service(
    *, session_factory: Any, storage: ArtifactStorage,
    job_repository: PipelineJobRepository | None = None,
) -> ExtractionService:
    registry = build_default_registry()
    module_names = tuple(
        item.strip()
        for item in os.environ.get("CEE_EXTRACTION_ADAPTER_MODULES", "").split(",")
        if item.strip()
    )
    register_extractor_modules(registry, module_names)
    return ExtractionService(
        repository=ExtractionRepository(session_factory),
        job_repository=job_repository or PipelineJobRepository(session_factory),
        storage=storage,
        registry=registry,
        max_input_bytes=int(os.environ.get("CEE_EXTRACTION_MAX_INPUT_BYTES", str(256 * 1024 * 1024))),
        default_max_segments=int(os.environ.get("CEE_EXTRACTION_DEFAULT_MAX_SEGMENTS", "100000")),
        max_segments_ceiling=int(os.environ.get("CEE_EXTRACTION_MAX_SEGMENTS_CEILING", "1000000")),
    )
