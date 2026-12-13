"""Relational persistence schema for the CEE platform runtime."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from ..schema import parse_timestamp


class Base(DeclarativeBase):
    """Declarative base for CEE persistence records."""


class UTCDateTime(TypeDecorator[datetime]):
    """Store UTC instants in MySQL DATETIME(6), restore UTC-aware values."""

    impl = DateTime(timezone=False)
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "mysql":
            return dialect.type_descriptor(mysql.DATETIME(fsp=6))
        return dialect.type_descriptor(DateTime(timezone=False))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return parse_timestamp(value, "database.timestamp").replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


_TABLE_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}


class TenantRow(Base):
    __tablename__ = "tenants"
    __table_args__ = _TABLE_OPTIONS

    tenant_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class CaseRow(Base):
    __tablename__ = "cases"
    __table_args__ = (
        UniqueConstraint("tenant_id", "case_id", name="uq_cases_tenant_case"),
        Index("ix_cases_tenant_created", "tenant_id", "created_at"),
        _TABLE_OPTIONS,
    )

    case_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), nullable=False
    )
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    profile_id: Mapped[str] = mapped_column(String(160), nullable=False)
    profile_version: Mapped[str] = mapped_column(String(40), nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class CaseInputRow(Base):
    __tablename__ = "case_inputs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "input_id", name="uq_inputs_tenant_input"),
        UniqueConstraint("tenant_id", "case_id", "input_id", name="uq_inputs_tenant_case_input"),
        UniqueConstraint("tenant_id", "case_id", "idempotency_key", name="uq_inputs_case_idempotency"),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["cases.tenant_id", "cases.case_id"],
            name="fk_inputs_tenant_case", ondelete="RESTRICT",
        ),
        Index("ix_inputs_tenant_case_submitted", "tenant_id", "case_id", "submitted_at"),
        _TABLE_OPTIONS,
    )

    input_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), nullable=False)
    submitted_by: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    original_name: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    declared_media_type: Mapped[str | None] = mapped_column(String(160), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    source_options_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(160), nullable=True)
    failure_detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class PipelineJobRow(Base):
    __tablename__ = "pipeline_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["cases.tenant_id", "cases.case_id"],
            name="fk_jobs_tenant_case", ondelete="RESTRICT",
        ),
        Index("ix_jobs_claim", "state", "stage", "created_at", "job_id"),
        Index("ix_jobs_expired_lease", "state", "lease_expires_at"),
        Index("ix_jobs_available_claim", "state", "available_at", "created_at", "job_id"),
        _TABLE_OPTIONS,
    )

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), nullable=False)
    stage: Mapped[str] = mapped_column(String(40), nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    progress_permille: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    lease_token: Mapped[str | None] = mapped_column(String(36), nullable=True)
    available_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(160), nullable=True)
    failure_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(160), nullable=True)
    last_error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    checkpoint_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class ArtifactRow(Base):
    __tablename__ = "artifacts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "artifact_id", name="uq_artifacts_tenant_id"),
        UniqueConstraint("tenant_id", "case_id", "artifact_sha256", name="uq_artifacts_case_digest"),
        UniqueConstraint("tenant_id", "case_id", "artifact_id", name="uq_artifacts_case_id"),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["cases.tenant_id", "cases.case_id"],
            name="fk_artifacts_tenant_case", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "case_id", "parent_artifact_id"],
            ["artifacts.tenant_id", "artifacts.case_id", "artifacts.artifact_id"],
            name="fk_artifacts_parent", ondelete="RESTRICT",
        ),
        Index("ix_artifacts_tenant_case_created", "tenant_id", "case_id", "created_at"),
        _TABLE_OPTIONS,
    )

    artifact_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), nullable=False)
    artifact_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    artifact_kind: Mapped[str] = mapped_column(String(40), nullable=False)
    media_type: Mapped[str] = mapped_column(String(160), nullable=False)
    byte_length: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_locator: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    parent_artifact_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class InputArtifactRow(Base):
    __tablename__ = "input_artifacts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "case_id", "input_id"],
            ["case_inputs.tenant_id", "case_inputs.case_id", "case_inputs.input_id"],
            name="fk_input_artifacts_input", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "case_id", "artifact_id"],
            ["artifacts.tenant_id", "artifacts.case_id", "artifacts.artifact_id"],
            name="fk_input_artifacts_artifact", ondelete="RESTRICT",
        ),
        _TABLE_OPTIONS,
    )

    tenant_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    input_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    relation_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    linked_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class SourceObservationRow(Base):
    __tablename__ = "source_observations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "case_id", "source_id", name="uq_source_observation"),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["cases.tenant_id", "cases.case_id"],
            name="fk_sources_tenant_case", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "case_id", "input_id"],
            ["case_inputs.tenant_id", "case_inputs.case_id", "case_inputs.input_id"],
            name="fk_sources_input", ondelete="RESTRICT",
        ),
        Index("ix_sources_tenant_case_checked", "tenant_id", "case_id", "checked_at"),
        _TABLE_OPTIONS,
    )

    source_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), nullable=False)
    input_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    requested_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    final_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    outcome: Mapped[str] = mapped_column(String(40), nullable=False)
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    record_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    byte_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    extracted_char_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(160), nullable=True)
    observation_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class EvidenceRecordRow(Base):
    __tablename__ = "evidence_records"
    __table_args__ = (
        UniqueConstraint("tenant_id", "case_id", "evidence_id", name="uq_evidence_case_id"),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["cases.tenant_id", "cases.case_id"],
            name="fk_evidence_tenant_case", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "case_id", "artifact_id"],
            ["artifacts.tenant_id", "artifacts.case_id", "artifacts.artifact_id"],
            name="fk_evidence_artifact", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "case_id", "source_id"],
            ["source_observations.tenant_id", "source_observations.case_id", "source_observations.source_id"],
            name="fk_evidence_source", ondelete="RESTRICT",
        ),
        Index("ix_evidence_tenant_case_review", "tenant_id", "case_id", "review_state"),
        _TABLE_OPTIONS,
    )

    evidence_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), nullable=False)
    artifact_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    evidence_kind: Mapped[str] = mapped_column(String(48), nullable=False)
    locator_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    provenance_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    review_state: Mapped[str] = mapped_column(String(24), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    reviewer_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decision_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class EvidenceNormalizationRow(Base):
    __tablename__ = "evidence_normalizations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "case_id", "evidence_id"],
            ["evidence_records.tenant_id", "evidence_records.case_id", "evidence_records.evidence_id"],
            name="fk_evidence_normalizations_evidence", ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "tenant_id", "case_id", "normalization_id",
            name="uq_evidence_normalizations_case_id",
        ),
        Index(
            "ix_evidence_normalizations_evidence_created",
            "tenant_id", "case_id", "evidence_id", "created_at",
        ),
        _TABLE_OPTIONS,
    )

    normalization_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_id: Mapped[str] = mapped_column(String(64), nullable=False)
    value_path: Mapped[str] = mapped_column(String(512), nullable=False)
    value_type: Mapped[str] = mapped_column(String(32), nullable=False)
    normalizer_id: Mapped[str] = mapped_column(String(80), nullable=False)
    normalizer_version: Mapped[str] = mapped_column(String(40), nullable=False)
    raw_value_json: Mapped[object] = mapped_column(JSON, nullable=False)
    normalized_value_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    output_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_locator_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    provenance_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class ReviewEventRow(Base):
    __tablename__ = "review_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["cases.tenant_id", "cases.case_id"],
            name="fk_review_events_tenant_case", ondelete="RESTRICT",
        ),
        Index("ix_review_events_case_created", "tenant_id", "case_id", "created_at"),
        Index("ix_review_events_target", "tenant_id", "case_id", "target_type", "target_id"),
        _TABLE_OPTIONS,
    )

    review_event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(48), nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class RunManifestRow(Base):
    __tablename__ = "run_manifests"
    __table_args__ = (
        UniqueConstraint("tenant_id", "case_id", "run_id", name="uq_runs_tenant_case_run"),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["cases.tenant_id", "cases.case_id"],
            name="fk_runs_tenant_case", ondelete="RESTRICT",
        ),
        Index("ix_runs_tenant_case_created", "tenant_id", "case_id", "created_at"),
        _TABLE_OPTIONS,
    )

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), nullable=False)
    profile_id: Mapped[str] = mapped_column(String(160), nullable=False)
    profile_version: Mapped[str] = mapped_column(String(40), nullable=False)
    ruleset_version: Mapped[str] = mapped_column(String(100), nullable=False)
    as_of: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    software_commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class AssessmentResultRow(Base):
    __tablename__ = "assessment_results"
    __table_args__ = (
        UniqueConstraint("tenant_id", "case_id", "run_id", name="uq_assessment_run"),
        ForeignKeyConstraint(
            ["tenant_id", "case_id", "run_id"],
            ["run_manifests.tenant_id", "run_manifests.case_id", "run_manifests.run_id"],
            name="fk_assessment_run", ondelete="RESTRICT",
        ),
        Index("ix_assessment_case_created", "tenant_id", "case_id", "created_at"),
        _TABLE_OPTIONS,
    )

    result_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    profile_result_code: Mapped[str] = mapped_column(String(80), nullable=False)
    output_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    output_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class MatchingContractVersionRow(Base):
    __tablename__ = "matching_contract_versions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "case_id", "contract_id", "version_number",
            name="uq_matching_contract_version_number",
        ),
        UniqueConstraint(
            "tenant_id", "case_id", "contract_id", "contract_version_id",
            name="uq_matching_contract_version_identity",
        ),
        CheckConstraint(
            "version_number >= 1",
            name="ck_matching_contract_version_positive",
        ),
        CheckConstraint(
            "lifecycle_state IN ('draft', 'approved')",
            name="ck_matching_contract_lifecycle",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"],
            ["cases.tenant_id", "cases.case_id"],
            name="fk_matching_contract_tenant_case",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "case_id", "contract_id", "parent_contract_version_id"],
            [
                "matching_contract_versions.tenant_id",
                "matching_contract_versions.case_id",
                "matching_contract_versions.contract_id",
                "matching_contract_versions.contract_version_id",
            ],
            name="fk_matching_contract_parent",
            ondelete="RESTRICT",
        ),
        Index(
            "ix_matching_contract_history",
            "tenant_id", "case_id", "contract_id", "version_number",
        ),
        _TABLE_OPTIONS,
    )

    contract_version_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), nullable=False)
    contract_id: Mapped[str] = mapped_column(String(64), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_contract_version_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    template_id: Mapped[str] = mapped_column(String(80), nullable=False)
    lifecycle_state: Mapped[str] = mapped_column(String(24), nullable=False)
    spec_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    contract_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class MatchingRunRow(Base):
    __tablename__ = "matching_runs"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "case_id", "run_id",
            name="uq_matching_run_scope",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"],
            ["cases.tenant_id", "cases.case_id"],
            name="fk_matching_run_tenant_case",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "case_id", "contract_id", "contract_version_id"],
            [
                "matching_contract_versions.tenant_id",
                "matching_contract_versions.case_id",
                "matching_contract_versions.contract_id",
                "matching_contract_versions.contract_version_id",
            ],
            name="fk_matching_run_contract_version",
            ondelete="RESTRICT",
        ),
        Index(
            "ix_matching_runs_contract_created",
            "tenant_id", "case_id", "contract_id", "created_at",
        ),
        _TABLE_OPTIONS,
    )

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), nullable=False)
    contract_id: Mapped[str] = mapped_column(String(64), nullable=False)
    contract_version_id: Mapped[str] = mapped_column(String(64), nullable=False)
    contract_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    left_input_ids_json: Mapped[list] = mapped_column(JSON, nullable=False)
    right_input_ids_json: Mapped[list] = mapped_column(JSON, nullable=False)
    as_of: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(40), nullable=False)
    software_commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    result_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    result_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
