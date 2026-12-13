"""Tenant-scoped HTTP routes for durable source extraction."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .repository import ExtractionInputNotFoundError, ExtractionSourceNotFoundError
from .service import ExtractionService, NoExtractableArtifactsError


class ExtractionCreateRequest(BaseModel):
    options: dict[str, Any] = Field(default_factory=dict)
    max_attempts: int = Field(default=3, ge=1, le=10)


def build_extraction_router(
    service: ExtractionService,
    context_dependency: Callable[[], Any],
) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/cases/{case_id}/inputs/{input_id}/extractions",
        status_code=202,
    )
    def enqueue_extractions(
        case_id: str,
        input_id: str,
        request: ExtractionCreateRequest,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            jobs = service.enqueue_input(
                tenant_id=context.tenant_id,
                case_id=case_id,
                input_id=input_id,
                options=request.options,
                max_attempts=request.max_attempts,
            )
        except ExtractionInputNotFoundError as exc:
            raise HTTPException(status_code=404, detail="input not found") from exc
        except (NoExtractableArtifactsError, ExtractionSourceNotFoundError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "case_id": case_id,
            "input_id": input_id,
            "job_count": len(jobs),
            "jobs": [job.to_dict() for job in jobs],
        }

    @router.get("/cases/{case_id}/inputs/{input_id}/extractions")
    def list_extractions(
        case_id: str,
        input_id: str,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            observations = service.repository.list_extractions(
                tenant_id=context.tenant_id,
                case_id=case_id,
                input_id=input_id,
            )
        except ExtractionInputNotFoundError as exc:
            raise HTTPException(status_code=404, detail="input not found") from exc
        return {
            "case_id": case_id,
            "input_id": input_id,
            "total": len(observations),
            "results": [
                {
                    "extraction_id": (item.observation_json or {}).get("extraction_id", item.source_id),
                    "source_id": (item.observation_json or {}).get("source_observation_id"),
                    "source_observation_id": (item.observation_json or {}).get("source_observation_id"),
                    "extraction_observation_id": item.source_id,
                    "source_artifact_id": (item.observation_json or {}).get("source_artifact_id"),
                    "extraction_artifact_id": (item.observation_json or {}).get("extraction_artifact_id"),
                    "status": item.outcome,
                    "extractor_id": (item.observation_json or {}).get("extractor_id"),
                    "extractor_code_version": (item.observation_json or {}).get("extractor_code_version"),
                    "extractor_version": (item.observation_json or {}).get("extractor_version"),
                    "runtime_dependencies": (item.observation_json or {}).get("runtime_dependencies", []),
                    "contract_version": (item.observation_json or {}).get("contract_version"),
                    "segment_count": item.record_count,
                    "extracted_char_count": item.extracted_char_count,
                    "failure_code": item.failure_code,
                    "details": item.observation_json,
                    "created_at": item.created_at,
                }
                for item in observations
            ],
        }

    return router
