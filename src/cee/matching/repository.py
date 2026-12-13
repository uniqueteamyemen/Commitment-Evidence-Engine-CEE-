"""Tenant-scoped persistence for immutable matching contracts and deterministic runs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.exc import IntegrityError

from ..persistence.models import (
    CaseInputRow,
    CaseRow,
    EvidenceRecordRow,
    MatchingContractVersionRow,
    MatchingRunRow,
    SourceObservationRow,
)


class MatchingCaseNotFoundError(LookupError):
    """The case is not visible in the trusted tenant scope."""


class MatchingInputNotFoundError(LookupError):
    """An input ID is not visible in the requested tenant/case scope."""


class MatchingContractNotFoundError(LookupError):
    """The requested contract/version is not visible in the trusted case scope."""


class MatchingContractFrozenError(RuntimeError):
    """An approved contract version is immutable."""


class MatchingContractStateError(RuntimeError):
    """The requested contract lifecycle transition is not allowed."""


class MatchingRunNotFoundError(LookupError):
    """The requested deterministic run is not visible in the trusted case scope."""


class MatchingRunConflictError(RuntimeError):
    """A deterministic run identity was reused with different content."""


class MatchingRepository:
    def __init__(self, session_factory: Any) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _case_exists(session: Any, *, tenant_id: str, case_id: str) -> bool:
        return session.execute(
            select(CaseRow.case_id).where(
                CaseRow.tenant_id == tenant_id,
                CaseRow.case_id == case_id,
            )
        ).scalar_one_or_none() is not None

    def create_draft(
        self,
        *,
        tenant_id: str,
        case_id: str,
        contract_id: str,
        contract_version_id: str,
        name: str,
        template_id: str,
        spec_json: dict[str, Any],
        created_by: str,
        now: datetime,
    ) -> MatchingContractVersionRow:
        with self._session_factory() as session, session.begin():
            if not self._case_exists(session, tenant_id=tenant_id, case_id=case_id):
                raise MatchingCaseNotFoundError(case_id)
            row = MatchingContractVersionRow(
                contract_version_id=contract_version_id,
                tenant_id=tenant_id,
                case_id=case_id,
                contract_id=contract_id,
                version_number=1,
                parent_contract_version_id=None,
                name=name,
                template_id=template_id,
                lifecycle_state="draft",
                spec_json=spec_json,
                contract_sha256=None,
                created_by=created_by,
                created_at=now,
                updated_at=now,
                approved_by=None,
                approved_at=None,
            )
            session.add(row)
            session.flush()
            return row

    def get_version(
        self,
        *,
        tenant_id: str,
        case_id: str,
        contract_id: str,
        contract_version_id: str,
    ) -> MatchingContractVersionRow:
        with self._session_factory() as session:
            row = session.execute(
                select(MatchingContractVersionRow).where(
                    MatchingContractVersionRow.tenant_id == tenant_id,
                    MatchingContractVersionRow.case_id == case_id,
                    MatchingContractVersionRow.contract_id == contract_id,
                    MatchingContractVersionRow.contract_version_id == contract_version_id,
                )
            ).scalar_one_or_none()
            if row is None:
                raise MatchingContractNotFoundError(contract_version_id)
            return row

    def list_versions(
        self,
        *,
        tenant_id: str,
        case_id: str,
        contract_id: str,
    ) -> list[MatchingContractVersionRow]:
        with self._session_factory() as session:
            if not self._case_exists(session, tenant_id=tenant_id, case_id=case_id):
                raise MatchingCaseNotFoundError(case_id)
            return list(
                session.execute(
                    select(MatchingContractVersionRow).where(
                        MatchingContractVersionRow.tenant_id == tenant_id,
                        MatchingContractVersionRow.case_id == case_id,
                        MatchingContractVersionRow.contract_id == contract_id,
                    ).order_by(MatchingContractVersionRow.version_number)
                ).scalars().all()
            )

    def list_contracts(
        self, *, tenant_id: str, case_id: str
    ) -> list[MatchingContractVersionRow]:
        """Return only the latest version row for each contract ID."""
        with self._session_factory() as session:
            if not self._case_exists(session, tenant_id=tenant_id, case_id=case_id):
                raise MatchingCaseNotFoundError(case_id)
            latest = (
                select(
                    MatchingContractVersionRow.tenant_id,
                    MatchingContractVersionRow.case_id,
                    MatchingContractVersionRow.contract_id,
                    func.max(MatchingContractVersionRow.version_number).label("latest_version"),
                )
                .where(
                    MatchingContractVersionRow.tenant_id == tenant_id,
                    MatchingContractVersionRow.case_id == case_id,
                )
                .group_by(
                    MatchingContractVersionRow.tenant_id,
                    MatchingContractVersionRow.case_id,
                    MatchingContractVersionRow.contract_id,
                )
                .subquery()
            )
            return list(
                session.execute(
                    select(MatchingContractVersionRow)
                    .join(
                        latest,
                        and_(
                            MatchingContractVersionRow.tenant_id == latest.c.tenant_id,
                            MatchingContractVersionRow.case_id == latest.c.case_id,
                            MatchingContractVersionRow.contract_id == latest.c.contract_id,
                            MatchingContractVersionRow.version_number == latest.c.latest_version,
                        ),
                    )
                    .where(
                        MatchingContractVersionRow.tenant_id == tenant_id,
                        MatchingContractVersionRow.case_id == case_id,
                    )
                    .order_by(MatchingContractVersionRow.created_at, MatchingContractVersionRow.contract_id)
                ).scalars().all()
            )

    def update_draft(
        self,
        *,
        tenant_id: str,
        case_id: str,
        contract_id: str,
        contract_version_id: str,
        name: str,
        spec_json: dict[str, Any],
        now: datetime,
    ) -> MatchingContractVersionRow:
        with self._session_factory() as session, session.begin():
            row = session.execute(
                select(MatchingContractVersionRow).where(
                    MatchingContractVersionRow.tenant_id == tenant_id,
                    MatchingContractVersionRow.case_id == case_id,
                    MatchingContractVersionRow.contract_id == contract_id,
                    MatchingContractVersionRow.contract_version_id == contract_version_id,
                ).with_for_update()
            ).scalar_one_or_none()
            if row is None:
                raise MatchingContractNotFoundError(contract_version_id)
            if row.lifecycle_state != "draft":
                raise MatchingContractFrozenError(contract_version_id)
            row.name = name
            row.spec_json = spec_json
            row.updated_at = now
            session.flush()
            return row

    def approve(
        self,
        *,
        tenant_id: str,
        case_id: str,
        contract_id: str,
        contract_version_id: str,
        contract_sha256: str,
        expected_name: str,
        expected_template_id: str,
        expected_version_number: int,
        expected_parent_contract_version_id: str | None,
        expected_spec_json: dict[str, Any],
        approved_by: str,
        now: datetime,
    ) -> tuple[MatchingContractVersionRow, bool]:
        with self._session_factory() as session, session.begin():
            row = session.execute(
                select(MatchingContractVersionRow).where(
                    MatchingContractVersionRow.tenant_id == tenant_id,
                    MatchingContractVersionRow.case_id == case_id,
                    MatchingContractVersionRow.contract_id == contract_id,
                    MatchingContractVersionRow.contract_version_id == contract_version_id,
                ).with_for_update()
            ).scalar_one_or_none()
            if row is None:
                raise MatchingContractNotFoundError(contract_version_id)
            if row.lifecycle_state == "approved":
                same_draft = (
                    row.name == expected_name
                    and row.template_id == expected_template_id
                    and row.version_number == expected_version_number
                    and row.parent_contract_version_id == expected_parent_contract_version_id
                    and row.spec_json == expected_spec_json
                )
                if (
                    same_draft
                    and row.contract_sha256 is not None
                    and row.approved_by is not None
                    and row.approved_at is not None
                ):
                    return row, True
                raise MatchingContractFrozenError(contract_version_id)
            if row.lifecycle_state != "draft":
                raise MatchingContractStateError("only a draft contract version can be approved")
            if (
                row.name != expected_name
                or row.template_id != expected_template_id
                or row.version_number != expected_version_number
                or row.parent_contract_version_id != expected_parent_contract_version_id
                or row.spec_json != expected_spec_json
            ):
                raise MatchingContractStateError(
                    "draft changed during approval; reload the contract before approving"
                )
            row.lifecycle_state = "approved"
            row.contract_sha256 = contract_sha256
            row.approved_by = approved_by
            row.approved_at = now
            row.updated_at = now
            session.flush()
            return row, False

    def create_revision(
        self,
        *,
        tenant_id: str,
        case_id: str,
        parent_contract_id: str,
        parent_contract_version_id: str,
        contract_version_id: str,
        created_by: str,
        now: datetime,
    ) -> MatchingContractVersionRow:
        with self._session_factory() as session, session.begin():
            versions = list(
                session.execute(
                    select(MatchingContractVersionRow).where(
                        MatchingContractVersionRow.tenant_id == tenant_id,
                        MatchingContractVersionRow.case_id == case_id,
                        MatchingContractVersionRow.contract_id == parent_contract_id,
                    ).with_for_update()
                ).scalars().all()
            )
            parent = next(
                (item for item in versions if item.contract_version_id == parent_contract_version_id),
                None,
            )
            if parent is None:
                raise MatchingContractNotFoundError(parent_contract_version_id)
            if parent.lifecycle_state != "approved" or not parent.contract_sha256:
                raise MatchingContractStateError("a new revision must descend from an approved version")
            row = MatchingContractVersionRow(
                contract_version_id=contract_version_id,
                tenant_id=tenant_id,
                case_id=case_id,
                contract_id=parent_contract_id,
                version_number=max(item.version_number for item in versions) + 1,
                parent_contract_version_id=parent.contract_version_id,
                name=parent.name,
                template_id=parent.template_id,
                lifecycle_state="draft",
                spec_json=parent.spec_json,
                contract_sha256=None,
                created_by=created_by,
                created_at=now,
                updated_at=now,
                approved_by=None,
                approved_at=None,
            )
            session.add(row)
            session.flush()
            return row

    def validate_input_ids(
        self,
        *,
        tenant_id: str,
        case_id: str,
        input_ids: list[str],
    ) -> dict[str, datetime]:
        with self._session_factory() as session:
            if not self._case_exists(session, tenant_id=tenant_id, case_id=case_id):
                raise MatchingCaseNotFoundError(case_id)
            rows = list(
                session.execute(
                    select(CaseInputRow).where(
                        CaseInputRow.tenant_id == tenant_id,
                        CaseInputRow.case_id == case_id,
                        CaseInputRow.input_id.in_(input_ids),
                    )
                ).scalars().all()
            )
            found = {row.input_id: row.submitted_at for row in rows}
            missing = sorted(set(input_ids) - set(found))
            if missing:
                raise MatchingInputNotFoundError(", ".join(missing))
            return found

    def list_input_evidence_rows(
        self,
        *,
        tenant_id: str,
        case_id: str,
        input_ids: list[str],
        as_of: datetime,
    ) -> list[tuple[Any, Any, Any]]:
        """Load source-bound evidence only when every upstream observation existed by as_of."""
        if not input_ids:
            return []
        statement = (
            select(EvidenceRecordRow, SourceObservationRow, CaseInputRow)
            .join(
                SourceObservationRow,
                and_(
                    SourceObservationRow.tenant_id == EvidenceRecordRow.tenant_id,
                    SourceObservationRow.case_id == EvidenceRecordRow.case_id,
                    SourceObservationRow.source_id == EvidenceRecordRow.source_id,
                ),
            )
            .join(
                CaseInputRow,
                and_(
                    CaseInputRow.tenant_id == SourceObservationRow.tenant_id,
                    CaseInputRow.case_id == SourceObservationRow.case_id,
                    CaseInputRow.input_id == SourceObservationRow.input_id,
                ),
            )
            .where(
                EvidenceRecordRow.tenant_id == tenant_id,
                EvidenceRecordRow.case_id == case_id,
                CaseInputRow.input_id.in_(input_ids),
                CaseInputRow.submitted_at <= as_of,
                EvidenceRecordRow.recorded_at <= as_of,
                SourceObservationRow.checked_at.is_not(None),
                SourceObservationRow.checked_at <= as_of,
                SourceObservationRow.created_at <= as_of,
                SourceObservationRow.outcome == "acquired",
            )
            .order_by(
                CaseInputRow.input_id,
                SourceObservationRow.source_id,
                EvidenceRecordRow.evidence_id,
            )
        )
        with self._session_factory() as session:
            if not self._case_exists(session, tenant_id=tenant_id, case_id=case_id):
                raise MatchingCaseNotFoundError(case_id)
            return list(session.execute(statement).all())

    def create_run(
        self,
        *,
        tenant_id: str,
        case_id: str,
        run_id: str,
        contract_id: str,
        contract_version_id: str,
        contract_sha256: str,
        left_input_ids: list[str],
        right_input_ids: list[str],
        as_of: datetime,
        engine_version: str,
        software_commit_sha: str | None,
        input_sha256: str,
        result_sha256: str,
        result_json: dict[str, Any],
    ) -> tuple[MatchingRunRow, bool]:
        expected = {
            "contract_id": contract_id,
            "contract_version_id": contract_version_id,
            "contract_sha256": contract_sha256,
            "left_input_ids_json": left_input_ids,
            "right_input_ids_json": right_input_ids,
            "as_of": as_of,
            "engine_version": engine_version,
            "software_commit_sha": software_commit_sha,
            "input_sha256": input_sha256,
            "result_sha256": result_sha256,
            "result_json": result_json,
        }
        try:
            with self._session_factory() as session, session.begin():
                existing = session.execute(
                    select(MatchingRunRow).where(
                        MatchingRunRow.tenant_id == tenant_id,
                        MatchingRunRow.case_id == case_id,
                        MatchingRunRow.run_id == run_id,
                    ).with_for_update()
                ).scalar_one_or_none()
                if existing is not None:
                    if any(getattr(existing, key) != value for key, value in expected.items()):
                        raise MatchingRunConflictError("the deterministic run ID already has different content")
                    return existing, True

                row = MatchingRunRow(
                    run_id=run_id,
                    tenant_id=tenant_id,
                    case_id=case_id,
                    contract_id=contract_id,
                    contract_version_id=contract_version_id,
                    contract_sha256=contract_sha256,
                    left_input_ids_json=left_input_ids,
                    right_input_ids_json=right_input_ids,
                    as_of=as_of,
                    engine_version=engine_version,
                    software_commit_sha=software_commit_sha,
                    input_sha256=input_sha256,
                    result_sha256=result_sha256,
                    result_json=result_json,
                    created_at=datetime.now(timezone.utc),
                )
                session.add(row)
                session.flush()
                return row, False
        except IntegrityError:
            with self._session_factory() as session:
                existing = session.execute(
                    select(MatchingRunRow).where(
                        MatchingRunRow.tenant_id == tenant_id,
                        MatchingRunRow.case_id == case_id,
                        MatchingRunRow.run_id == run_id,
                    )
                ).scalar_one_or_none()
                if existing is None:
                    raise
                if any(getattr(existing, key) != value for key, value in expected.items()):
                    raise MatchingRunConflictError("concurrent run identity collision with different content")
                return existing, True

    def get_run(
        self, *, tenant_id: str, case_id: str, run_id: str
    ) -> MatchingRunRow:
        with self._session_factory() as session:
            row = session.execute(
                select(MatchingRunRow).where(
                    MatchingRunRow.tenant_id == tenant_id,
                    MatchingRunRow.case_id == case_id,
                    MatchingRunRow.run_id == run_id,
                )
            ).scalar_one_or_none()
            if row is None:
                raise MatchingRunNotFoundError(run_id)
            return row
