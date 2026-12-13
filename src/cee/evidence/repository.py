"""Tenant- and case-scoped persistence for immutable evidence registrations."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..persistence.models import CaseRow, EvidenceNormalizationRow, EvidenceRecordRow, ReviewEventRow
from ..schema import canonical_bytes


class EvidenceCaseNotFoundError(LookupError):
    """The requested case is not visible in the trusted tenant scope."""


class EvidenceNotFoundError(LookupError):
    """The requested evidence record is not visible in the trusted case scope."""


class EvidenceConflictError(RuntimeError):
    """An evidence identity was reused for different immutable provenance."""


class EvidenceAlreadyReviewedError(RuntimeError):
    """The evidence record already has a decision and cannot be reviewed again."""


class EvidenceNormalizationConflictError(RuntimeError):
    """A deterministic normalization identity was reused for different content."""


class EvidenceRepository:
    """Persist evidence registrations and one-time review decisions in MySQL."""

    def __init__(self, session_factory: Any) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _same_registration(
        row: EvidenceRecordRow,
        *,
        artifact_id: str,
        source_id: str,
        evidence_kind: str,
        locator_json: dict[str, Any],
        provenance_json: dict[str, Any],
    ) -> bool:
        return (
            row.artifact_id == artifact_id
            and row.source_id == source_id
            and row.evidence_kind == evidence_kind
            and canonical_bytes(row.locator_json) == canonical_bytes(locator_json)
            and canonical_bytes(row.provenance_json) == canonical_bytes(provenance_json)
        )

    @classmethod
    def _require_same_registration(cls, row: EvidenceRecordRow, **expected: Any) -> None:
        if not cls._same_registration(row, **expected):
            raise EvidenceConflictError(
                "The deterministic evidence identity already exists with different provenance."
            )

    def register(
        self,
        *,
        tenant_id: str,
        case_id: str,
        evidence_id: str,
        artifact_id: str,
        source_id: str,
        evidence_kind: str,
        locator_json: dict[str, Any],
        provenance_json: dict[str, Any],
    ) -> tuple[EvidenceRecordRow, bool]:
        """Create once; a repeated identical registration returns the original row."""
        expected = {
            "artifact_id": artifact_id,
            "source_id": source_id,
            "evidence_kind": evidence_kind,
            "locator_json": locator_json,
            "provenance_json": provenance_json,
        }
        try:
            with self._session_factory() as session, session.begin():
                case = session.execute(
                    select(CaseRow.case_id).where(
                        CaseRow.tenant_id == tenant_id,
                        CaseRow.case_id == case_id,
                    )
                ).scalar_one_or_none()
                if case is None:
                    raise EvidenceCaseNotFoundError(case_id)
                existing = session.execute(
                    select(EvidenceRecordRow).where(
                        EvidenceRecordRow.tenant_id == tenant_id,
                        EvidenceRecordRow.case_id == case_id,
                        EvidenceRecordRow.evidence_id == evidence_id,
                    ).with_for_update()
                ).scalar_one_or_none()
                if existing is not None:
                    self._require_same_registration(existing, **expected)
                    return existing, True

                row = EvidenceRecordRow(
                    evidence_id=evidence_id,
                    tenant_id=tenant_id,
                    case_id=case_id,
                    artifact_id=artifact_id,
                    source_id=source_id,
                    evidence_kind=evidence_kind,
                    locator_json=locator_json,
                    provenance_json=provenance_json,
                    review_state="pending",
                    recorded_at=datetime.now(timezone.utc),
                )
                session.add(row)
                session.flush()
                return row, False
        except IntegrityError:
            # Resolve concurrent registration using the deterministic identity.
            # If the conflicting key belongs to another record, preserve the error.
            with self._session_factory() as session:
                existing = session.execute(
                    select(EvidenceRecordRow).where(
                        EvidenceRecordRow.tenant_id == tenant_id,
                        EvidenceRecordRow.case_id == case_id,
                        EvidenceRecordRow.evidence_id == evidence_id,
                    )
                ).scalar_one_or_none()
                if existing is None:
                    raise
                self._require_same_registration(existing, **expected)
                return existing, True

    def list_for_case(
        self,
        *,
        tenant_id: str,
        case_id: str,
        limit: int = 100,
        offset: int = 0,
        review_state: str | None = None,
    ) -> tuple[list[EvidenceRecordRow], int]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 250:
            raise ValueError("limit must be between 1 and 250")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        with self._session_factory() as session:
            case = session.execute(
                select(CaseRow.case_id).where(
                    CaseRow.tenant_id == tenant_id,
                    CaseRow.case_id == case_id,
                )
            ).scalar_one_or_none()
            if case is None:
                raise EvidenceCaseNotFoundError(case_id)
            statement = select(EvidenceRecordRow).where(
                EvidenceRecordRow.tenant_id == tenant_id,
                EvidenceRecordRow.case_id == case_id,
            )
            total_statement = select(func.count()).select_from(EvidenceRecordRow).where(
                EvidenceRecordRow.tenant_id == tenant_id,
                EvidenceRecordRow.case_id == case_id,
            )
            if review_state is not None:
                statement = statement.where(EvidenceRecordRow.review_state == review_state)
                total_statement = total_statement.where(EvidenceRecordRow.review_state == review_state)
            total = session.execute(total_statement).scalar_one()
            rows = list(
                session.execute(
                    statement.order_by(
                        EvidenceRecordRow.recorded_at,
                        EvidenceRecordRow.evidence_id,
                    ).limit(limit).offset(offset)
                ).scalars().all()
            )
            return rows, total

    def get_for_case(
        self, *, tenant_id: str, case_id: str, evidence_id: str
    ) -> EvidenceRecordRow:
        with self._session_factory() as session:
            row = session.execute(
                select(EvidenceRecordRow).where(
                    EvidenceRecordRow.tenant_id == tenant_id,
                    EvidenceRecordRow.case_id == case_id,
                    EvidenceRecordRow.evidence_id == evidence_id,
                )
            ).scalar_one_or_none()
            if row is None:
                raise EvidenceNotFoundError(evidence_id)
            return row

    @staticmethod
    def _same_normalization(row: EvidenceNormalizationRow, **expected: Any) -> bool:
        scalar_fields = (
            "normalization_id", "value_path", "value_type", "normalizer_id",
            "normalizer_version", "input_sha256", "output_sha256",
        )
        if any(getattr(row, name) != expected[name] for name in scalar_fields):
            return False
        json_fields = (
            "raw_value_json", "normalized_value_json", "source_locator_json",
            "provenance_json",
        )
        return all(
            canonical_bytes(getattr(row, name)) == canonical_bytes(expected[name])
            for name in json_fields
        )

    @classmethod
    def _require_same_normalization(cls, row: EvidenceNormalizationRow, **expected: Any) -> None:
        if not cls._same_normalization(row, **expected):
            raise EvidenceNormalizationConflictError(
                "The deterministic normalization identity already exists with different content."
            )

    def create_normalization(
        self,
        *,
        tenant_id: str,
        case_id: str,
        evidence_id: str,
        normalization_id: str,
        value_path: str,
        value_type: str,
        normalizer_id: str,
        normalizer_version: str,
        raw_value_json: Any,
        normalized_value_json: dict[str, Any],
        input_sha256: str,
        output_sha256: str,
        source_locator_json: dict[str, Any],
        provenance_json: dict[str, Any],
    ) -> tuple[EvidenceNormalizationRow, bool]:
        """Insert one immutable normalization; exact identity replay returns the original row."""
        expected = {
            "normalization_id": normalization_id,
            "value_path": value_path,
            "value_type": value_type,
            "normalizer_id": normalizer_id,
            "normalizer_version": normalizer_version,
            "raw_value_json": raw_value_json,
            "normalized_value_json": normalized_value_json,
            "input_sha256": input_sha256,
            "output_sha256": output_sha256,
            "source_locator_json": source_locator_json,
            "provenance_json": provenance_json,
        }
        try:
            with self._session_factory() as session, session.begin():
                evidence = session.execute(
                    select(EvidenceRecordRow.evidence_id).where(
                        EvidenceRecordRow.tenant_id == tenant_id,
                        EvidenceRecordRow.case_id == case_id,
                        EvidenceRecordRow.evidence_id == evidence_id,
                    )
                ).scalar_one_or_none()
                if evidence is None:
                    raise EvidenceNotFoundError(evidence_id)

                existing = session.execute(
                    select(EvidenceNormalizationRow).where(
                        EvidenceNormalizationRow.normalization_id == normalization_id,
                        EvidenceNormalizationRow.tenant_id == tenant_id,
                        EvidenceNormalizationRow.case_id == case_id,
                        EvidenceNormalizationRow.evidence_id == evidence_id,
                    ).with_for_update()
                ).scalar_one_or_none()
                if existing is not None:
                    self._require_same_normalization(existing, **expected)
                    return existing, True

                row = EvidenceNormalizationRow(
                    normalization_id=normalization_id,
                    tenant_id=tenant_id,
                    case_id=case_id,
                    evidence_id=evidence_id,
                    value_path=value_path,
                    value_type=value_type,
                    normalizer_id=normalizer_id,
                    normalizer_version=normalizer_version,
                    raw_value_json=raw_value_json,
                    normalized_value_json=normalized_value_json,
                    input_sha256=input_sha256,
                    output_sha256=output_sha256,
                    source_locator_json=source_locator_json,
                    provenance_json=provenance_json,
                    created_at=datetime.now(timezone.utc),
                )
                session.add(row)
                session.flush()
                return row, False
        except IntegrityError:
            # Concurrent exact submissions can race on the deterministic primary key.
            with self._session_factory() as session:
                existing = session.execute(
                    select(EvidenceNormalizationRow).where(
                        EvidenceNormalizationRow.normalization_id == normalization_id,
                        EvidenceNormalizationRow.tenant_id == tenant_id,
                        EvidenceNormalizationRow.case_id == case_id,
                        EvidenceNormalizationRow.evidence_id == evidence_id,
                    )
                ).scalar_one_or_none()
                if existing is None:
                    raise
                self._require_same_normalization(existing, **expected)
                return existing, True

    def list_normalizations_for_evidence(
        self,
        *,
        tenant_id: str,
        case_id: str,
        evidence_id: str,
        limit: int = 100,
        offset: int = 0,
        value_path: str | None = None,
        value_type: str | None = None,
    ) -> tuple[list[EvidenceNormalizationRow], int]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 250:
            raise ValueError("limit must be between 1 and 250")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a non-negative integer")

        with self._session_factory() as session:
            evidence = session.execute(
                select(EvidenceRecordRow.evidence_id).where(
                    EvidenceRecordRow.tenant_id == tenant_id,
                    EvidenceRecordRow.case_id == case_id,
                    EvidenceRecordRow.evidence_id == evidence_id,
                )
            ).scalar_one_or_none()
            if evidence is None:
                raise EvidenceNotFoundError(evidence_id)

            filters = [
                EvidenceNormalizationRow.tenant_id == tenant_id,
                EvidenceNormalizationRow.case_id == case_id,
                EvidenceNormalizationRow.evidence_id == evidence_id,
            ]
            if value_path is not None:
                filters.append(EvidenceNormalizationRow.value_path == value_path)
            if value_type is not None:
                filters.append(EvidenceNormalizationRow.value_type == value_type)

            total = session.execute(
                select(func.count()).select_from(EvidenceNormalizationRow).where(*filters)
            ).scalar_one()
            rows = list(
                session.execute(
                    select(EvidenceNormalizationRow)
                    .where(*filters)
                    .order_by(
                        EvidenceNormalizationRow.created_at,
                        EvidenceNormalizationRow.normalization_id,
                    )
                    .limit(limit)
                    .offset(offset)
                ).scalars().all()
            )
            return rows, total

    def decide_for_case(
        self,
        *,
        tenant_id: str,
        case_id: str,
        evidence_id: str,
        action: str,
        resulting_state: str,
        actor_id: str,
        reason: str,
        decision_json: dict[str, Any],
    ) -> tuple[EvidenceRecordRow, ReviewEventRow, bool]:
        """Apply one pending-evidence decision, with exact-request replay support."""
        with self._session_factory() as session, session.begin():
            row = session.execute(
                select(EvidenceRecordRow).where(
                    EvidenceRecordRow.tenant_id == tenant_id,
                    EvidenceRecordRow.case_id == case_id,
                    EvidenceRecordRow.evidence_id == evidence_id,
                ).with_for_update()
            ).scalar_one_or_none()
            if row is None:
                raise EvidenceNotFoundError(evidence_id)
            if row.review_state != "pending":
                existing_event = None
                if row.decision_id:
                    existing_event = session.execute(
                        select(ReviewEventRow).where(
                            ReviewEventRow.review_event_id == row.decision_id,
                            ReviewEventRow.tenant_id == tenant_id,
                            ReviewEventRow.case_id == case_id,
                            ReviewEventRow.target_type == "evidence",
                            ReviewEventRow.target_id == evidence_id,
                        )
                    ).scalar_one_or_none()
                if (
                    existing_event is not None
                    and existing_event.action == action
                    and existing_event.actor_id == actor_id
                    and existing_event.reason == reason
                    and canonical_bytes(existing_event.decision_json)
                    == canonical_bytes(decision_json)
                ):
                    return row, existing_event, True
                raise EvidenceAlreadyReviewedError(evidence_id)

            now = datetime.now(timezone.utc)
            event = ReviewEventRow(
                review_event_id=f"review-{uuid4().hex}",
                tenant_id=tenant_id,
                case_id=case_id,
                target_type="evidence",
                target_id=evidence_id,
                action=action,
                actor_id=actor_id,
                reason=reason,
                decision_json=decision_json,
                created_at=now,
            )
            row.review_state = resulting_state
            row.reviewed_at = now
            row.reviewer_id = actor_id
            row.decision_id = event.review_event_id
            session.add(event)
            session.flush()
            return row, event, False

    def list_review_events_for_evidence(
        self,
        *,
        tenant_id: str,
        case_id: str,
        evidence_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[ReviewEventRow], int]:
        """List append-only review events for one tenant-visible evidence record."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 250:
            raise ValueError("limit must be between 1 and 250")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a non-negative integer")

        with self._session_factory() as session:
            evidence = session.execute(
                select(EvidenceRecordRow.evidence_id).where(
                    EvidenceRecordRow.tenant_id == tenant_id,
                    EvidenceRecordRow.case_id == case_id,
                    EvidenceRecordRow.evidence_id == evidence_id,
                )
            ).scalar_one_or_none()
            if evidence is None:
                raise EvidenceNotFoundError(evidence_id)

            filters = (
                ReviewEventRow.tenant_id == tenant_id,
                ReviewEventRow.case_id == case_id,
                ReviewEventRow.target_type == "evidence",
                ReviewEventRow.target_id == evidence_id,
            )
            total = session.execute(
                select(func.count()).select_from(ReviewEventRow).where(*filters)
            ).scalar_one()
            rows = list(
                session.execute(
                    select(ReviewEventRow)
                    .where(*filters)
                    .order_by(
                        ReviewEventRow.created_at,
                        ReviewEventRow.review_event_id,
                    )
                    .limit(limit)
                    .offset(offset)
                ).scalars().all()
            )
            return rows, total
