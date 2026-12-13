"""Tenant-scoped HTTP surface for matching contracts and deterministic runs."""

from __future__ import annotations

from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from ..evidence.service import EvidenceIntegrityError
from .repository import (
    MatchingCaseNotFoundError,
    MatchingContractFrozenError,
    MatchingContractNotFoundError,
    MatchingContractStateError,
    MatchingInputNotFoundError,
    MatchingRunConflictError,
    MatchingRunNotFoundError,
)
from .service import MatchingConfigurationError, MatchingInputError, MatchingService


class MatchingContractCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    template_id: Literal["academic_thesis", "legal_accountant", "custom"]
    spec: dict[str, Any] | None = None


class MatchingContractUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    spec: dict[str, Any]


class MatchingRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    left_input_ids: list[str] = Field(min_length=1, max_length=100)
    right_input_ids: list[str] = Field(min_length=1, max_length=100)
    as_of: str = Field(min_length=1, max_length=64)


def build_matching_router(
    service: MatchingService,
    context_dependency: Callable[[], Any],
) -> APIRouter:
    router = APIRouter()

    @router.get("/matching/templates")
    def list_matching_templates() -> dict[str, Any]:
        return service.list_templates()

    @router.post("/cases/{case_id}/matching-contracts", status_code=201)
    def create_matching_contract(
        case_id: str,
        request: MatchingContractCreateRequest,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            return service.create_contract(
                tenant_id=context.tenant_id,
                case_id=case_id,
                name=request.name,
                template_id=request.template_id,
                actor_id=context.actor_id,
                spec=request.spec,
            )
        except MatchingCaseNotFoundError as exc:
            raise HTTPException(status_code=404, detail="case not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/cases/{case_id}/matching-contracts")
    def list_matching_contracts(
        case_id: str,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            return service.list_contracts(
                tenant_id=context.tenant_id,
                case_id=case_id,
            )
        except MatchingCaseNotFoundError as exc:
            raise HTTPException(status_code=404, detail="case not found") from exc

    @router.get("/cases/{case_id}/matching-contracts/{contract_id}/versions")
    def list_matching_contract_versions(
        case_id: str,
        contract_id: str,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            return service.list_versions(
                tenant_id=context.tenant_id,
                case_id=case_id,
                contract_id=contract_id,
            )
        except MatchingCaseNotFoundError as exc:
            raise HTTPException(status_code=404, detail="case not found") from exc
        except MatchingContractNotFoundError as exc:
            raise HTTPException(status_code=404, detail="contract not found") from exc

    @router.get("/cases/{case_id}/matching-contracts/{contract_id}/versions/{contract_version_id}")
    def get_matching_contract_version(
        case_id: str,
        contract_id: str,
        contract_version_id: str,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            return service.get_version(
                tenant_id=context.tenant_id,
                case_id=case_id,
                contract_id=contract_id,
                contract_version_id=contract_version_id,
            )
        except MatchingContractNotFoundError as exc:
            raise HTTPException(status_code=404, detail="contract version not found") from exc

    @router.put("/cases/{case_id}/matching-contracts/{contract_id}/versions/{contract_version_id}")
    def update_matching_contract_draft(
        case_id: str,
        contract_id: str,
        contract_version_id: str,
        request: MatchingContractUpdateRequest,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            return service.update_draft(
                tenant_id=context.tenant_id,
                case_id=case_id,
                contract_id=contract_id,
                contract_version_id=contract_version_id,
                name=request.name,
                spec=request.spec,
            )
        except MatchingContractNotFoundError as exc:
            raise HTTPException(status_code=404, detail="contract version not found") from exc
        except MatchingContractFrozenError as exc:
            raise HTTPException(status_code=409, detail="approved contract versions are immutable") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/cases/{case_id}/matching-contracts/{contract_id}/versions/{contract_version_id}/approve")
    def approve_matching_contract(
        case_id: str,
        contract_id: str,
        contract_version_id: str,
        response: Response,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            result = service.approve_contract(
                tenant_id=context.tenant_id,
                case_id=case_id,
                contract_id=contract_id,
                contract_version_id=contract_version_id,
                actor_id=context.actor_id,
            )
            if result["idempotent_replay"]:
                response.status_code = 200
            return result
        except MatchingContractNotFoundError as exc:
            raise HTTPException(status_code=404, detail="contract version not found") from exc
        except MatchingContractFrozenError as exc:
            raise HTTPException(status_code=409, detail="approved contract version is immutable") from exc
        except MatchingContractStateError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/cases/{case_id}/matching-contracts/{contract_id}/versions/{contract_version_id}/revisions", status_code=201)
    def create_matching_contract_revision(
        case_id: str,
        contract_id: str,
        contract_version_id: str,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            return service.create_revision(
                tenant_id=context.tenant_id,
                case_id=case_id,
                contract_id=contract_id,
                parent_contract_version_id=contract_version_id,
                actor_id=context.actor_id,
            )
        except MatchingContractNotFoundError as exc:
            raise HTTPException(status_code=404, detail="parent contract version not found") from exc
        except MatchingContractStateError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/cases/{case_id}/matching-contracts/{contract_id}/versions/{contract_version_id}/runs", status_code=201)
    def execute_matching_contract(
        case_id: str,
        contract_id: str,
        contract_version_id: str,
        request: MatchingRunRequest,
        response: Response,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            result = service.execute(
                tenant_id=context.tenant_id,
                case_id=case_id,
                contract_id=contract_id,
                contract_version_id=contract_version_id,
                left_input_ids=request.left_input_ids,
                right_input_ids=request.right_input_ids,
                as_of=request.as_of,
            )
            if result["idempotent_replay"]:
                response.status_code = 200
            return result
        except (MatchingContractNotFoundError, MatchingInputNotFoundError) as exc:
            raise HTTPException(status_code=404, detail="contract or selected input not found") from exc
        except (MatchingContractStateError, MatchingRunConflictError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except MatchingConfigurationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except MatchingInputError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except EvidenceIntegrityError as exc:
            raise HTTPException(status_code=500, detail="matching input failed source or normalization integrity verification") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/cases/{case_id}/matching-runs/{run_id}")
    def get_matching_run(
        case_id: str,
        run_id: str,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            return service.get_run(
                tenant_id=context.tenant_id,
                case_id=case_id,
                run_id=run_id,
            )
        except MatchingRunNotFoundError as exc:
            raise HTTPException(status_code=404, detail="matching run not found") from exc
        except EvidenceIntegrityError as exc:
            raise HTTPException(status_code=500, detail="stored matching run result failed integrity verification") from exc

    return router
