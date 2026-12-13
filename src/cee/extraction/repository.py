"""Tenant- and case-scoped persistence for extraction artifacts and outcomes."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import select

from ..persistence.models import (
    ArtifactRow,
    CaseInputRow,
    InputArtifactRow,
    SourceObservationRow,
)


class ExtractionInputNotFoundError(LookupError):
    """The requested input is not visible in the trusted tenant/case scope."""


class ExtractionSourceNotFoundError(LookupError):
    """The input does not own the requested original or acquired source artifact."""


class ExtractionRepository:
    """Persist derived extraction packages without modifying original artifacts."""

    SOURCE_ARTIFACT_KINDS = frozenset({"original_input", "source_capture"})

    def __init__(self, session_factory: Any) -> None:
        self._session_factory = session_factory

    def get_input(self, *, tenant_id: str, case_id: str, input_id: str) -> CaseInputRow | None:
        with self._session_factory() as session:
            return session.execute(
                select(CaseInputRow).where(
                    CaseInputRow.tenant_id == tenant_id,
                    CaseInputRow.case_id == case_id,
                    CaseInputRow.input_id == input_id,
                )
            ).scalar_one_or_none()

    @staticmethod
    def _is_sitemap_document(artifact: ArtifactRow) -> bool:
        locator = artifact.source_locator or {}
        return (
            artifact.artifact_kind == "source_capture"
            and isinstance(locator, dict)
            and "depth" in locator
            and "discovery_method" not in locator
        )

    def list_source_artifacts(
        self, *, tenant_id: str, case_id: str, input_id: str
    ) -> list[tuple[ArtifactRow, SourceObservationRow]]:
        """Return each source lineage independently, even when bytes are deduplicated."""
        import hashlib

        with self._session_factory() as session, session.begin():
            input_row = session.execute(
                select(CaseInputRow).where(
                    CaseInputRow.tenant_id == tenant_id,
                    CaseInputRow.case_id == case_id,
                    CaseInputRow.input_id == input_id,
                ).with_for_update()
            ).scalar_one_or_none()
            if input_row is None:
                raise ExtractionInputNotFoundError(input_id)

            artifacts = session.execute(
                select(ArtifactRow)
                .join(
                    InputArtifactRow,
                    (InputArtifactRow.tenant_id == ArtifactRow.tenant_id)
                    & (InputArtifactRow.case_id == ArtifactRow.case_id)
                    & (InputArtifactRow.artifact_id == ArtifactRow.artifact_id),
                )
                .where(
                    InputArtifactRow.tenant_id == tenant_id,
                    InputArtifactRow.case_id == case_id,
                    InputArtifactRow.input_id == input_id,
                    ArtifactRow.artifact_kind.in_(self.SOURCE_ARTIFACT_KINDS),
                )
                .order_by(ArtifactRow.created_at, ArtifactRow.artifact_id)
            ).scalars().all()
            artifacts = [
                artifact for artifact in artifacts
                if not self._is_sitemap_document(artifact)
            ]
            observations = session.execute(
                select(SourceObservationRow)
                .where(
                    SourceObservationRow.tenant_id == tenant_id,
                    SourceObservationRow.case_id == case_id,
                    SourceObservationRow.input_id == input_id,
                    SourceObservationRow.source_kind != "extraction",
                )
                .order_by(
                    SourceObservationRow.created_at,
                    SourceObservationRow.source_id,
                )
            ).scalars().all()

            result: list[tuple[ArtifactRow, SourceObservationRow]] = []
            for artifact in artifacts:
                matching = [
                    observation for observation in observations
                    if (observation.observation_json or {}).get("artifact_id")
                    == artifact.artifact_id
                ]
                if not matching and artifact.artifact_kind == "original_input":
                    # C1 uploads made before file_upload observations existed
                    # receive a deterministic lineage record, without changing
                    # the artifact bytes or their original capture timestamp.
                    digest = hashlib.sha256(
                        (
                            "cee-legacy-upload-source-v1:"
                            + tenant_id + ":" + case_id + ":"
                            + input_id + ":" + artifact.artifact_id
                        ).encode("utf-8")
                    ).hexdigest()
                    source_id = "source-" + digest[:57]
                    observation = session.get(SourceObservationRow, source_id)
                    if observation is None:
                        moment = artifact.created_at
                        observation = SourceObservationRow(
                            source_id=source_id,
                            tenant_id=tenant_id,
                            case_id=case_id,
                            input_id=input_id,
                            source_kind="file_upload",
                            requested_uri=None,
                            final_uri=None,
                            outcome="acquired",
                            checked_at=moment,
                            http_status=None,
                            record_count=None,
                            byte_count=artifact.byte_length,
                            extracted_char_count=None,
                            failure_code=None,
                            observation_json={
                                "artifact_id": artifact.artifact_id,
                                "sha256": artifact.artifact_sha256,
                                "byte_length": artifact.byte_length,
                                "media_type": artifact.media_type,
                                "original_name": input_row.original_name,
                                "input_kind": input_row.kind,
                                "capture_method": "legacy_upload_backfill",
                                "legacy_backfill": True,
                            },
                            created_at=moment,
                        )
                        session.add(observation)
                        session.flush()
                    matching = [observation]
                if not matching:
                    raise ExtractionSourceNotFoundError(
                        f"source artifact {artifact.artifact_id} has no Phase C source observation"
                    )
                # Do not collapse two source observations merely because their
                # content SHA-256 resolves to the same artifact.
                result.extend((artifact, observation) for observation in matching)
            return result

    def get_source_observation(
        self, *, tenant_id: str, case_id: str, input_id: str,
        source_observation_id: str, artifact_id: str,
    ) -> SourceObservationRow | None:
        with self._session_factory() as session:
            row = session.execute(
                select(SourceObservationRow).where(
                    SourceObservationRow.tenant_id == tenant_id,
                    SourceObservationRow.case_id == case_id,
                    SourceObservationRow.input_id == input_id,
                    SourceObservationRow.source_id == source_observation_id,
                    SourceObservationRow.source_kind != "extraction",
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            if (row.observation_json or {}).get("artifact_id") != artifact_id:
                return None
            if row.outcome != "acquired":
                return None
            return row

    def get_source_observation_by_id(
        self, *, tenant_id: str, case_id: str, source_observation_id: str
    ) -> SourceObservationRow | None:
        """Resolve an acquired source observation to its owning input in this case."""
        with self._session_factory() as session:
            return session.execute(
                select(SourceObservationRow).where(
                    SourceObservationRow.tenant_id == tenant_id,
                    SourceObservationRow.case_id == case_id,
                    SourceObservationRow.source_id == source_observation_id,
                    SourceObservationRow.source_kind != "extraction",
                    SourceObservationRow.outcome == "acquired",
                )
            ).scalar_one_or_none()

    def get_source_artifact(
        self, *, tenant_id: str, case_id: str, input_id: str, artifact_id: str
    ) -> ArtifactRow | None:
        with self._session_factory() as session:
            return session.execute(
                select(ArtifactRow)
                .join(
                    InputArtifactRow,
                    (InputArtifactRow.tenant_id == ArtifactRow.tenant_id)
                    & (InputArtifactRow.case_id == ArtifactRow.case_id)
                    & (InputArtifactRow.artifact_id == ArtifactRow.artifact_id),
                )
                .where(
                    InputArtifactRow.tenant_id == tenant_id,
                    InputArtifactRow.case_id == case_id,
                    InputArtifactRow.input_id == input_id,
                    ArtifactRow.artifact_id == artifact_id,
                    ArtifactRow.artifact_kind.in_(self.SOURCE_ARTIFACT_KINDS),
                )
            ).scalar_one_or_none()

    def get_artifact(
        self, *, tenant_id: str, case_id: str, artifact_id: str
    ) -> ArtifactRow | None:
        with self._session_factory() as session:
            return session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_id == artifact_id,
                )
            ).scalar_one_or_none()

    def find_artifact_by_digest(
        self, *, tenant_id: str, case_id: str, sha256: str
    ) -> ArtifactRow | None:
        with self._session_factory() as session:
            return session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_sha256 == sha256,
                )
            ).scalar_one_or_none()

    def latest_matching_extraction(
        self, *, tenant_id: str, case_id: str, input_id: str,
        extraction_id: str,
    ) -> SourceObservationRow | None:
        """Fetch the exact extraction identity, including parser/runtime versions."""
        if not isinstance(extraction_id, str) or not 1 <= len(extraction_id) <= 64:
            raise ValueError("extraction_id must contain 1-64 characters")
        with self._session_factory() as session:
            return session.execute(
                select(SourceObservationRow).where(
                    SourceObservationRow.tenant_id == tenant_id,
                    SourceObservationRow.case_id == case_id,
                    SourceObservationRow.input_id == input_id,
                    SourceObservationRow.source_kind == "extraction",
                    SourceObservationRow.source_id == extraction_id,
                )
            ).scalar_one_or_none()

    def list_extractions(
        self, *, tenant_id: str, case_id: str, input_id: str
    ) -> list[SourceObservationRow]:
        with self._session_factory() as session:
            exists = session.execute(
                select(CaseInputRow.input_id).where(
                    CaseInputRow.tenant_id == tenant_id,
                    CaseInputRow.case_id == case_id,
                    CaseInputRow.input_id == input_id,
                )
            ).scalar_one_or_none()
            if exists is None:
                raise ExtractionInputNotFoundError(input_id)
            return list(session.execute(
                select(SourceObservationRow)
                .where(
                    SourceObservationRow.tenant_id == tenant_id,
                    SourceObservationRow.case_id == case_id,
                    SourceObservationRow.input_id == input_id,
                    SourceObservationRow.source_kind == "extraction",
                )
                .order_by(SourceObservationRow.created_at, SourceObservationRow.source_id)
            ).scalars().all())

    def persist_extraction(
        self, *,
        tenant_id: str,
        case_id: str,
        input_id: str,
        source_artifact: ArtifactRow,
        extraction_artifact: ArtifactRow,
        status: str,
        segment_count: int,
        extracted_char_count: int,
        failure_code: str | None,
        observation: dict[str, Any],
    ) -> tuple[ArtifactRow, SourceObservationRow]:
        """Atomically link the derived package and append its extraction outcome."""
        extraction_id = observation.get("extraction_id")
        if not isinstance(extraction_id, str) or not 1 <= len(extraction_id) <= 64:
            raise ValueError("observation must contain a valid extraction_id")
        now = datetime.now(timezone.utc)
        with self._session_factory() as session, session.begin():
            input_row = session.execute(
                select(CaseInputRow).where(
                    CaseInputRow.tenant_id == tenant_id,
                    CaseInputRow.case_id == case_id,
                    CaseInputRow.input_id == input_id,
                ).with_for_update()
            ).scalar_one_or_none()
            if input_row is None:
                raise ExtractionInputNotFoundError(input_id)

            linked_source = session.execute(
                select(InputArtifactRow.artifact_id).where(
                    InputArtifactRow.tenant_id == tenant_id,
                    InputArtifactRow.case_id == case_id,
                    InputArtifactRow.input_id == input_id,
                    InputArtifactRow.artifact_id == source_artifact.artifact_id,
                )
            ).scalar_one_or_none()
            if linked_source is None:
                raise ExtractionSourceNotFoundError(source_artifact.artifact_id)

            persisted = session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == tenant_id,
                    ArtifactRow.case_id == case_id,
                    ArtifactRow.artifact_sha256 == extraction_artifact.artifact_sha256,
                ).with_for_update()
            ).scalar_one_or_none()
            if persisted is None:
                session.add(extraction_artifact)
                session.flush()
                persisted = extraction_artifact
            elif persisted.parent_artifact_id != source_artifact.artifact_id:
                raise RuntimeError("extraction digest is already associated with a different source artifact")

            link = session.execute(
                select(InputArtifactRow).where(
                    InputArtifactRow.tenant_id == tenant_id,
                    InputArtifactRow.case_id == case_id,
                    InputArtifactRow.input_id == input_id,
                    InputArtifactRow.artifact_id == persisted.artifact_id,
                )
            ).scalar_one_or_none()
            if link is None:
                session.add(InputArtifactRow(
                    tenant_id=tenant_id,
                    case_id=case_id,
                    input_id=input_id,
                    artifact_id=persisted.artifact_id,
                    relation_kind="extraction_result",
                    linked_at=now,
                ))

            existing_observation = session.execute(
                select(SourceObservationRow).where(
                    SourceObservationRow.tenant_id == tenant_id,
                    SourceObservationRow.case_id == case_id,
                    SourceObservationRow.input_id == input_id,
                    SourceObservationRow.source_kind == "extraction",
                    SourceObservationRow.source_id == extraction_id,
                ).with_for_update()
            ).scalar_one_or_none()
            if existing_observation is not None:
                existing_details = existing_observation.observation_json or {}
                if existing_details.get("extraction_artifact_id") != persisted.artifact_id:
                    raise RuntimeError("extraction_id is already associated with a different result artifact")
                return persisted, existing_observation

            details = dict(observation)
            details["extraction_id"] = extraction_id
            details["extraction_artifact_id"] = persisted.artifact_id
            details["source_artifact_id"] = source_artifact.artifact_id
            row = SourceObservationRow(
                source_id=extraction_id,
                tenant_id=tenant_id,
                case_id=case_id,
                input_id=input_id,
                source_kind="extraction",
                requested_uri=source_artifact.source_uri,
                final_uri=source_artifact.source_uri,
                outcome=status,
                checked_at=now,
                http_status=None,
                record_count=segment_count,
                byte_count=extraction_artifact.byte_length,
                extracted_char_count=extracted_char_count,
                failure_code=failure_code,
                observation_json=details,
                created_at=now,
            )
            session.add(row)
            session.flush()
            return persisted, row
