"""Tenant-scoped HTTP routes for persisted profile execution."""

from __future__ import annotations

from dataclasses import MISSING, fields
from datetime import datetime
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from ..schema import (
    FrozenCommitment,
    QuantityThreshold,
    SchemaValidationError,
    validate_commitment,
)
from .execution import (
    CommitmentProfileRunService,
    ProfileRunConfigurationError,
    ProfileRunInputError,
    ProfileRunIntegrityError,
)
from ..runtime.repository import (
    RunArtifactLineageError,
    RunCaseNotFoundError,
    RunEvidenceNotFoundError,
    RunNormalizationNotFoundError,
    RunNotFoundError,
    RunStoredResultIntegrityError,
)


class CommitmentProfileRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: datetime
    commitment: dict[str, Any]
    normalization_ids: list[str] = Field(default_factory=list, max_length=500)


def _construct_dataclass(model: type, payload: Any, *, field_name: str):
    if not isinstance(payload, dict):
        raise ValueError(f"{field_name} must be a JSON object")
    declared = {item.name: item for item in fields(model)}
    extra = set(payload) - set(declared)
    if extra:
        raise ValueError(
            f"{field_name} contains unsupported fields: {', '.join(sorted(extra))}"
        )
    missing = [
        name for name, item in declared.items()
        if name not in payload and item.default is MISSING and item.default_factory is MISSING
    ]
    if missing:
        raise ValueError(
            f"{field_name} is missing required fields: {', '.join(sorted(missing))}"
        )
    return model(**payload)


def parse_frozen_commitment(payload: Any) -> FrozenCommitment:
    if not isinstance(payload, dict):
        raise ValueError("commitment must be a JSON object")
    values = dict(payload)
    if "criterion" not in values:
        raise ValueError("commitment.criterion is required")
    values["criterion"] = _construct_dataclass(
        QuantityThreshold,
        values["criterion"],
        field_name="commitment.criterion",
    )
    commitment = _construct_dataclass(
        FrozenCommitment,
        values,
        field_name="commitment",
    )
    validate_commitment(commitment)
    return commitment


def _run_pair_payload(manifest: Any, result: Any) -> dict[str, Any]:
    stored = manifest.payload_json if isinstance(manifest.payload_json, dict) else {}
    return {
        "run_id": manifest.run_id,
        "case_id": manifest.case_id,
        "profile_id": manifest.profile_id,
        "profile_version": manifest.profile_version,
        "ruleset_version": manifest.ruleset_version,
        "as_of": manifest.as_of,
        "manifest_sha256": manifest.manifest_sha256,
        "created_at": manifest.created_at,
        "manifest": stored.get("manifest", {}),
        "result": result.output_json,
        "result_id": result.result_id,
        "profile_result_code": result.profile_result_code,
        "output_sha256": result.output_sha256,
    }


def build_profile_run_router(
    service: CommitmentProfileRunService,
    context_dependency: Callable[[], Any],
) -> APIRouter:
    router = APIRouter()

    @router.post("/cases/{case_id}/runs", status_code=201)
    def execute_commitment_profile(
        case_id: str,
        request: CommitmentProfileRunRequest,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            commitment = parse_frozen_commitment(request.commitment)
            return service.execute(
                tenant_id=context.tenant_id,
                case_id=case_id,
                commitment=commitment,
                normalization_ids=request.normalization_ids,
                as_of=request.as_of,
            )
        except ProfileRunConfigurationError as exc:
            raise HTTPException(status_code=503, detail="profile run software revision is not configured") from exc
        except RunCaseNotFoundError as exc:
            raise HTTPException(status_code=404, detail="case not found") from exc
        except (RunEvidenceNotFoundError, RunNormalizationNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ProfileRunInputError, SchemaValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except (ProfileRunIntegrityError, RunArtifactLineageError) as exc:
            raise HTTPException(
                status_code=500,
                detail="stored profile input failed evidence or artifact integrity verification",
            ) from exc

    @router.get("/cases/{case_id}/runs")
    def list_profile_runs(
        case_id: str,
        limit: int = Query(default=100, ge=1, le=250),
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            pairs = service.repository.list_runs(
                tenant_id=context.tenant_id,
                case_id=case_id,
                limit=limit,
            )
        except RunCaseNotFoundError as exc:
            raise HTTPException(status_code=404, detail="case not found") from exc
        return {
            "case_id": case_id,
            "limit": limit,
            "total": len(pairs),
            "results": [
                {
                    "run_id": manifest.run_id,
                    "profile_id": manifest.profile_id,
                    "profile_version": manifest.profile_version,
                    "ruleset_version": manifest.ruleset_version,
                    "as_of": manifest.as_of,
                    "created_at": manifest.created_at,
                    "manifest_sha256": manifest.manifest_sha256,
                    "profile_result_code": result.profile_result_code,
                    "output_sha256": result.output_sha256,
                }
                for manifest, result in pairs
            ],
        }

    @router.get("/cases/{case_id}/runs/{run_id}")
    def get_profile_run(
        case_id: str,
        run_id: str,
        context: Any = Depends(context_dependency),
    ) -> dict[str, Any]:
        try:
            manifest, result = service.repository.get_run(
                tenant_id=context.tenant_id,
                case_id=case_id,
                run_id=run_id,
            )
        except RunNotFoundError as exc:
            raise HTTPException(status_code=404, detail="run not found") from exc
        except RunStoredResultIntegrityError as exc:
            raise HTTPException(status_code=500, detail="stored run failed manifest or result integrity verification") from exc
        return _run_pair_payload(manifest, result)

    return router
