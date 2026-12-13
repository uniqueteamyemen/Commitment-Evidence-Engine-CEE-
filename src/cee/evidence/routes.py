"""Tenant-scoped API routes for evidence registration and inspection."""

from __future__ import annotations

from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from .repository import (
    EvidenceCaseNotFoundError,
    EvidenceAlreadyReviewedError,
    EvidenceNormalizationConflictError,
    EvidenceConflictError,
    EvidenceNotFoundError,
)
from .service import (
    EvidenceExtractionNotFoundError,
    EvidenceInputNotFoundError,
    EvidenceIntegrityError,
    EvidenceNotEligibleError,
    EvidenceSegmentNotFoundError,
    EvidenceService,
)


class EvidenceReviewRequest(BaseModel):
    action: Literal["accept", "reject"]
    reason: str = Field(min_length=1, max_length=2000)
    decision_payload: dict[str, Any] = Field(default_factory=dict)


class EvidenceNormalizationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value_path: str = Field(min_length=1, max_length=512)
    value_type: Literal["date", "datetime", "quantity", "currency", "identifier", "party", "event"]


class EvidenceRegistrationRequest(BaseModel):
    input_id: str = Field(min_length=1, max_length=64)
    extraction_id: str = Field(min_length=1, max_length=64)
    segment_id: str = Field(min_length=1, max_length=160)


def build_evidence_router(
    service: EvidenceService,
    context_dependency: Callable[[], Any],
) -> APIRouter:
    router = APIRouter()

    @router.get("/cases/{case_id}/inputs/{input_id}/extractions/{extraction_id}/segments")
    def list_segments(
        case_id: str,
        input_id: str,
        extraction_id: str,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            return service.list_segments(
                tenant_id=context.tenant_id,
                case_id=case_id,
                input_id=input_id,
                extraction_id=extraction_id,
            )
        except (EvidenceInputNotFoundError, EvidenceExtractionNotFoundError) as exc:
            raise HTTPException(status_code=404, detail="input or extraction not found") from exc
        except EvidenceNotEligibleError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except EvidenceIntegrityError as exc:
            raise HTTPException(status_code=500, detail="stored extraction failed evidence-lineage integrity checks") from exc

    @router.post("/cases/{case_id}/evidence", status_code=201)
    def register_evidence(
        case_id: str,
        request: EvidenceRegistrationRequest,
        response: Response,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            result = service.register_segment(
                tenant_id=context.tenant_id,
                case_id=case_id,
                input_id=request.input_id,
                extraction_id=request.extraction_id,
                segment_id=request.segment_id,
            )
        except EvidenceInputNotFoundError as exc:
            raise HTTPException(status_code=404, detail="input not found") from exc
        except EvidenceCaseNotFoundError as exc:
            raise HTTPException(status_code=404, detail="case not found") from exc
        except EvidenceExtractionNotFoundError as exc:
            raise HTTPException(status_code=404, detail="extraction not found") from exc
        except EvidenceSegmentNotFoundError as exc:
            raise HTTPException(status_code=404, detail="extracted segment not found") from exc
        except (EvidenceNotEligibleError, EvidenceConflictError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except EvidenceIntegrityError as exc:
            raise HTTPException(status_code=500, detail="stored extraction failed evidence-lineage integrity checks") from exc
        if result["idempotent_replay"]:
            response.status_code = 200
        return result

    @router.get("/cases/{case_id}/evidence")
    def list_evidence(
        case_id: str,
        limit: int = Query(default=100, ge=1, le=250),
        offset: int = Query(default=0, ge=0),
        review_state: str | None = Query(default=None, min_length=1, max_length=24),
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            return service.list_evidence(
                tenant_id=context.tenant_id,
                case_id=case_id,
                limit=limit,
                offset=offset,
                review_state=review_state,
            )
        except EvidenceCaseNotFoundError as exc:
            raise HTTPException(status_code=404, detail="case not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/cases/{case_id}/evidence/{evidence_id}")
    def get_evidence(
        case_id: str,
        evidence_id: str,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            return service.get_evidence(
                tenant_id=context.tenant_id,
                case_id=case_id,
                evidence_id=evidence_id,
            )
        except EvidenceNotFoundError as exc:
            raise HTTPException(status_code=404, detail="evidence not found") from exc

    @router.get("/cases/{case_id}/evidence/{evidence_id}/inspection")
    def inspect_evidence(
        case_id: str,
        evidence_id: str,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            return service.inspect_evidence(
                tenant_id=context.tenant_id,
                case_id=case_id,
                evidence_id=evidence_id,
            )
        except EvidenceNotFoundError as exc:
            raise HTTPException(status_code=404, detail="evidence not found") from exc
        except (EvidenceInputNotFoundError, EvidenceExtractionNotFoundError) as exc:
            raise HTTPException(status_code=404, detail="evidence source not found") from exc
        except EvidenceIntegrityError as exc:
            raise HTTPException(
                status_code=500,
                detail="stored evidence failed source or extraction integrity verification",
            ) from exc

    @router.post(
        "/cases/{case_id}/evidence/{evidence_id}/review",
        status_code=201,
    )
    def decide_evidence(
        case_id: str,
        evidence_id: str,
        request: EvidenceReviewRequest,
        response: Response,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            result = service.decide_evidence(
                tenant_id=context.tenant_id,
                case_id=case_id,
                evidence_id=evidence_id,
                action=request.action,
                actor_id=context.actor_id,
                reason=request.reason,
                decision_payload=request.decision_payload,
            )
            if result["idempotent_replay"]:
                response.status_code = 200
            return result
        except EvidenceNotFoundError as exc:
            raise HTTPException(status_code=404, detail="evidence not found") from exc
        except EvidenceAlreadyReviewedError as exc:
            raise HTTPException(
                status_code=409,
                detail="evidence already has a review decision",
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/cases/{case_id}/evidence/{evidence_id}/review-events")
    def list_review_events(
        case_id: str,
        evidence_id: str,
        limit: int = Query(default=100, ge=1, le=250),
        offset: int = Query(default=0, ge=0),
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            return service.list_review_events(
                tenant_id=context.tenant_id,
                case_id=case_id,
                evidence_id=evidence_id,
                limit=limit,
                offset=offset,
            )
        except EvidenceNotFoundError as exc:
            raise HTTPException(status_code=404, detail="evidence not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post(
        "/cases/{case_id}/evidence/{evidence_id}/normalizations",
        status_code=201,
    )
    def normalize_evidence_value(
        case_id: str,
        evidence_id: str,
        request: EvidenceNormalizationRequest,
        response: Response,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            result = service.normalize_evidence_value(
                tenant_id=context.tenant_id,
                case_id=case_id,
                evidence_id=evidence_id,
                value_path=request.value_path,
                value_type=request.value_type,
            )
            if result["idempotent_replay"]:
                response.status_code = 200
            return result
        except (EvidenceNotFoundError, EvidenceInputNotFoundError, EvidenceExtractionNotFoundError) as exc:
            raise HTTPException(status_code=404, detail="evidence or source not found") from exc
        except EvidenceNormalizationConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except EvidenceIntegrityError as exc:
            raise HTTPException(status_code=500, detail="stored evidence failed lineage or integrity verification") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/cases/{case_id}/evidence/{evidence_id}/normalizations")
    def list_normalizations(
        case_id: str,
        evidence_id: str,
        limit: int = Query(default=100, ge=1, le=250),
        offset: int = Query(default=0, ge=0),
        value_path: str | None = Query(default=None, min_length=1, max_length=512),
        value_type: str | None = Query(default=None, min_length=1, max_length=32),
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            return service.list_normalizations(
                tenant_id=context.tenant_id,
                case_id=case_id,
                evidence_id=evidence_id,
                limit=limit,
                offset=offset,
                value_path=value_path,
                value_type=value_type,
            )
        except EvidenceNotFoundError as exc:
            raise HTTPException(status_code=404, detail="evidence not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return router
