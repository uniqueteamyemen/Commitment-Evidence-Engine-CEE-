"""Tenant-scoped persistence for immutable profile run manifests and results."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Sequence

from sqlalchemy import select

from ..schema import sha256_hex
from ..persistence.models import (
    AssessmentResultRow,
    ArtifactRow,
    CaseRow,
    EvidenceNormalizationRow,
    EvidenceRecordRow,
    RunManifestRow,
    SourceObservationRow,
)


class RunCaseNotFoundError(LookupError):
    """The requested case is not visible in the trusted tenant scope."""


class RunEvidenceNotFoundError(LookupError):
    """One or more selected evidence records are not visible in the case."""


class RunNormalizationNotFoundError(LookupError):
    """One or more selected normalization records are not visible in the case."""


class RunArtifactLineageError(RuntimeError):
    """The selected evidence has incomplete or mismatched source artifact lineage."""


class RunNotFoundError(LookupError):
    """The requested run is not visible in the trusted tenant/case scope."""


class RunStoredResultIntegrityError(RuntimeError):
    """A persisted run manifest/result no longer matches its stored digest."""


class ProfileRunRepository:
    """Read profile inputs and persist a sealed manifest/result pair atomically."""

    def __init__(self, session_factory: Any) -> None:
        self._session_factory = session_factory

    def load_case(self, *, tenant_id: str, case_id: str) -> CaseRow:
        with self._session_factory() as session:
            row = session.execute(
                select(CaseRow).where(
                    CaseRow.tenant_id == tenant_id,
                    CaseRow.case_id == case_id,
                )
            ).scalar_one_or_none()
            if row is None:
                raise RunCaseNotFoundError(case_id)
            return row

    def load_profile_inputs(
        self,
        *,
        tenant_id: str,
        case_id: str,
        evidence_ids: Sequence[str],
        normalization_ids: Sequence[str],
    ) -> dict[str, Any]:
        requested_evidence = set(evidence_ids)
        requested_normalizations = set(normalization_ids)
        if len(requested_evidence) != len(evidence_ids):
            raise ValueError("evidence_ids must be unique")
        if len(requested_normalizations) != len(normalization_ids):
            raise ValueError("normalization_ids must be unique")

        with self._session_factory() as session:
            case = session.execute(
                select(CaseRow).where(
                    CaseRow.tenant_id == tenant_id,
                    CaseRow.case_id == case_id,
                )
            ).scalar_one_or_none()
            if case is None:
                raise RunCaseNotFoundError(case_id)

            evidence_rows = list(
                session.execute(
                    select(EvidenceRecordRow).where(
                        EvidenceRecordRow.tenant_id == tenant_id,
                        EvidenceRecordRow.case_id == case_id,
                        EvidenceRecordRow.evidence_id.in_(sorted(requested_evidence)),
                    )
                ).scalars().all()
            ) if requested_evidence else []
            if {row.evidence_id for row in evidence_rows} != requested_evidence:
                raise RunEvidenceNotFoundError("one or more evidence IDs are unavailable")

            normalization_rows = list(
                session.execute(
                    select(EvidenceNormalizationRow).where(
                        EvidenceNormalizationRow.tenant_id == tenant_id,
                        EvidenceNormalizationRow.case_id == case_id,
                        EvidenceNormalizationRow.normalization_id.in_(sorted(requested_normalizations)),
                    )
                ).scalars().all()
            ) if requested_normalizations else []
            if {row.normalization_id for row in normalization_rows} != requested_normalizations:
                raise RunNormalizationNotFoundError("one or more normalization IDs are unavailable")

            source_artifact_ids: set[str] = set()
            extraction_artifact_ids: set[str] = set()
            source_ids: set[str] = set()
            for evidence in evidence_rows:
                provenance = evidence.provenance_json
                source = provenance.get("source") if isinstance(provenance, dict) else None
                extraction = provenance.get("extraction") if isinstance(provenance, dict) else None
                if not isinstance(source, dict) or not isinstance(extraction, dict):
                    raise RunArtifactLineageError(
                        f"evidence {evidence.evidence_id} has incomplete artifact provenance"
                    )
                if (
                    source.get("source_id") != evidence.source_id
                    or not isinstance(source.get("artifact_id"), str)
                    or not isinstance(source.get("artifact_sha256"), str)
                    or extraction.get("artifact_id") != evidence.artifact_id
                    or not isinstance(extraction.get("artifact_sha256"), str)
                ):
                    raise RunArtifactLineageError(
                        f"evidence {evidence.evidence_id} has inconsistent source/extraction references"
                    )
                source_ids.add(evidence.source_id)
                source_artifact_ids.add(source["artifact_id"])
                extraction_artifact_ids.add(evidence.artifact_id)

            artifact_ids = source_artifact_ids | extraction_artifact_ids
            artifacts = list(
                session.execute(
                    select(ArtifactRow).where(
                        ArtifactRow.tenant_id == tenant_id,
                        ArtifactRow.case_id == case_id,
                        ArtifactRow.artifact_id.in_(sorted(artifact_ids)),
                    )
                ).scalars().all()
            ) if artifact_ids else []
            artifact_by_id = {row.artifact_id: row for row in artifacts}
            if set(artifact_by_id) != artifact_ids:
                raise RunArtifactLineageError("one or more referenced source/extraction artifacts are missing")

            source_observations = list(
                session.execute(
                    select(SourceObservationRow).where(
                        SourceObservationRow.tenant_id == tenant_id,
                        SourceObservationRow.case_id == case_id,
                        SourceObservationRow.source_id.in_(sorted(source_ids)),
                    )
                ).scalars().all()
            ) if source_ids else []
            source_observation_by_id = {row.source_id: row for row in source_observations}
            if set(source_observation_by_id) != source_ids:
                raise RunArtifactLineageError("one or more source observations are missing")

            return {
                "case": case,
                "evidence_rows": {row.evidence_id: row for row in evidence_rows},
                "normalization_rows": {
                    row.normalization_id: row for row in normalization_rows
                },
                "source_artifacts": {
                    artifact_id: artifact_by_id[artifact_id]
                    for artifact_id in source_artifact_ids
                },
                "extraction_artifacts": {
                    artifact_id: artifact_by_id[artifact_id]
                    for artifact_id in extraction_artifact_ids
                },
                "source_observations": source_observation_by_id,
            }

    def persist_run(
        self,
        *,
        tenant_id: str,
        case_id: str,
        run_id: str,
        result_id: str,
        profile_result_code: str,
        manifest_payload: dict[str, Any],
        manifest_sha256: str,
        as_of: datetime,
        software_commit_sha: str,
        profile_id: str,
        profile_version: str,
        ruleset_version: str,
        output_payload: dict[str, Any],
        output_sha256: str,
    ) -> tuple[RunManifestRow, AssessmentResultRow]:
        now = datetime.now(timezone.utc)
        with self._session_factory() as session, session.begin():
            case = session.execute(
                select(CaseRow.case_id).where(
                    CaseRow.tenant_id == tenant_id,
                    CaseRow.case_id == case_id,
                ).with_for_update()
            ).scalar_one_or_none()
            if case is None:
                raise RunCaseNotFoundError(case_id)
            manifest = RunManifestRow(
                run_id=run_id,
                tenant_id=tenant_id,
                case_id=case_id,
                profile_id=profile_id,
                profile_version=profile_version,
                ruleset_version=ruleset_version,
                as_of=as_of,
                software_commit_sha=software_commit_sha,
                manifest_sha256=manifest_sha256,
                payload_json=manifest_payload,
                created_at=now,
            )
            result = AssessmentResultRow(
                result_id=result_id,
                tenant_id=tenant_id,
                case_id=case_id,
                run_id=run_id,
                profile_result_code=profile_result_code,
                output_sha256=output_sha256,
                output_json=output_payload,
                created_at=now,
            )
            session.add(manifest)
            session.flush()
            session.add(result)
            session.flush()
            return manifest, result

    def list_runs(
        self, *, tenant_id: str, case_id: str, limit: int = 100
    ) -> list[tuple[RunManifestRow, AssessmentResultRow]]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 250:
            raise ValueError("limit must be between 1 and 250")
        with self._session_factory() as session:
            case = session.execute(
                select(CaseRow.case_id).where(
                    CaseRow.tenant_id == tenant_id,
                    CaseRow.case_id == case_id,
                )
            ).scalar_one_or_none()
            if case is None:
                raise RunCaseNotFoundError(case_id)
            pairs = session.execute(
                select(RunManifestRow, AssessmentResultRow)
                .join(
                    AssessmentResultRow,
                    (AssessmentResultRow.tenant_id == RunManifestRow.tenant_id)
                    & (AssessmentResultRow.case_id == RunManifestRow.case_id)
                    & (AssessmentResultRow.run_id == RunManifestRow.run_id),
                )
                .where(
                    RunManifestRow.tenant_id == tenant_id,
                    RunManifestRow.case_id == case_id,
                )
                .order_by(RunManifestRow.created_at.desc(), RunManifestRow.run_id.desc())
                .limit(limit)
            ).all()
            return list(pairs)

    def get_run(
        self, *, tenant_id: str, case_id: str, run_id: str
    ) -> tuple[RunManifestRow, AssessmentResultRow]:
        with self._session_factory() as session:
            pair = session.execute(
                select(RunManifestRow, AssessmentResultRow)
                .join(
                    AssessmentResultRow,
                    (AssessmentResultRow.tenant_id == RunManifestRow.tenant_id)
                    & (AssessmentResultRow.case_id == RunManifestRow.case_id)
                    & (AssessmentResultRow.run_id == RunManifestRow.run_id),
                )
                .where(
                    RunManifestRow.tenant_id == tenant_id,
                    RunManifestRow.case_id == case_id,
                    RunManifestRow.run_id == run_id,
                )
            ).one_or_none()
            if pair is None:
                raise RunNotFoundError(run_id)

            manifest, result = pair
            stored = manifest.payload_json
            if not isinstance(stored, dict):
                raise RunStoredResultIntegrityError("stored run payload is not a JSON object")
            manifest_payload = stored.get("manifest")
            profile_input = stored.get("profile_input")
            if not isinstance(manifest_payload, dict) or not isinstance(profile_input, dict):
                raise RunStoredResultIntegrityError("stored run payload is missing its manifest or profile input")
            expected_manifest_sha = manifest_payload.get("manifest_sha256")
            manifest_body = {
                key: value for key, value in manifest_payload.items()
                if key != "manifest_sha256"
            }
            if (
                expected_manifest_sha != manifest.manifest_sha256
                or sha256_hex(manifest_body) != manifest.manifest_sha256
                or sha256_hex(profile_input) != manifest_payload.get("profile_input_sha256")
            ):
                raise RunStoredResultIntegrityError("stored run manifest or profile input digest does not match")

            if not isinstance(result.output_json, dict):
                raise RunStoredResultIntegrityError("stored assessment result is not a JSON object")
            output_body = {
                key: value for key, value in result.output_json.items()
                if key != "output_sha256"
            }
            if (
                result.output_json.get("output_sha256") != result.output_sha256
                or sha256_hex(output_body) != result.output_sha256
            ):
                raise RunStoredResultIntegrityError("stored assessment result digest does not match")
            return pair
