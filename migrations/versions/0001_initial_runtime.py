"""Initial tenant-scoped CEE platform persistence schema.

Revision ID: 0001_initial_runtime
Revises:
Create Date: 2026-12-12
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision = "0001_initial_runtime"
down_revision = None
branch_labels = None
depends_on = None


def dt():
    return mysql.DATETIME(fsp=6)


def opts():
    return {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("tenant_id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("created_at", dt(), nullable=False),
        **opts(),
    )

    op.create_table(
        "cases",
        sa.Column("case_id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("profile_id", sa.String(160), nullable=False),
        sa.Column("profile_version", sa.String(40), nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("created_at", dt(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], name="fk_cases_tenant", ondelete="RESTRICT"),
        sa.UniqueConstraint("tenant_id", "case_id", name="uq_cases_tenant_case"),
        **opts(),
    )
    op.create_index("ix_cases_tenant_created", "cases", ["tenant_id", "created_at"])

    op.create_table(
        "case_inputs",
        sa.Column("input_id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("case_id", sa.String(64), nullable=False),
        sa.Column("submitted_by", sa.String(128), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("submitted_at", dt(), nullable=False),
        sa.Column("original_name", sa.String(512), nullable=True),
        sa.Column("source_uri", sa.Text(), nullable=True),
        sa.Column("declared_media_type", sa.String(160), nullable=True),
        sa.Column("idempotency_key", sa.String(160), nullable=True),
        sa.Column("state", sa.String(32), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["cases.tenant_id", "cases.case_id"],
            name="fk_inputs_tenant_case", ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "input_id", name="uq_inputs_tenant_input"),
        sa.UniqueConstraint("tenant_id", "case_id", "input_id", name="uq_inputs_tenant_case_input"),
        sa.UniqueConstraint("tenant_id", "case_id", "idempotency_key", name="uq_inputs_case_idempotency"),
        **opts(),
    )
    op.create_index("ix_inputs_tenant_case_submitted", "case_inputs", ["tenant_id", "case_id", "submitted_at"])

    op.create_table(
        "pipeline_jobs",
        sa.Column("job_id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("case_id", sa.String(64), nullable=False),
        sa.Column("stage", sa.String(40), nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("created_at", dt(), nullable=False),
        sa.Column("updated_at", dt(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("progress_permille", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", dt(), nullable=True),
        sa.Column("finished_at", dt(), nullable=True),
        sa.Column("worker_id", sa.String(128), nullable=True),
        sa.Column("lease_expires_at", dt(), nullable=True),
        sa.Column("failure_code", sa.String(160), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["cases.tenant_id", "cases.case_id"],
            name="fk_jobs_tenant_case", ondelete="RESTRICT",
        ),
        **opts(),
    )
    op.create_index("ix_jobs_claim", "pipeline_jobs", ["state", "stage", "created_at", "job_id"])
    op.create_index("ix_jobs_expired_lease", "pipeline_jobs", ["state", "lease_expires_at"])

    op.create_table(
        "artifacts",
        sa.Column("artifact_id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("case_id", sa.String(64), nullable=False),
        sa.Column("artifact_sha256", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.String(1024), nullable=False),
        sa.Column("artifact_kind", sa.String(40), nullable=False),
        sa.Column("media_type", sa.String(160), nullable=False),
        sa.Column("byte_length", sa.BigInteger(), nullable=False),
        sa.Column("source_uri", sa.Text(), nullable=True),
        sa.Column("source_locator", sa.JSON(), nullable=True),
        sa.Column("parent_artifact_id", sa.String(64), nullable=True),
        sa.Column("created_at", dt(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["cases.tenant_id", "cases.case_id"],
            name="fk_artifacts_tenant_case", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id", "parent_artifact_id"],
            ["artifacts.tenant_id", "artifacts.case_id", "artifacts.artifact_id"],
            name="fk_artifacts_parent", ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "artifact_id", name="uq_artifacts_tenant_id"),
        sa.UniqueConstraint("tenant_id", "case_id", "artifact_sha256", name="uq_artifacts_case_digest"),
        sa.UniqueConstraint("tenant_id", "case_id", "artifact_id", name="uq_artifacts_case_id"),
        **opts(),
    )
    op.create_index("ix_artifacts_tenant_case_created", "artifacts", ["tenant_id", "case_id", "created_at"])

    op.create_table(
        "input_artifacts",
        sa.Column("tenant_id", sa.String(64), primary_key=True),
        sa.Column("case_id", sa.String(64), primary_key=True),
        sa.Column("input_id", sa.String(64), primary_key=True),
        sa.Column("artifact_id", sa.String(64), primary_key=True),
        sa.Column("relation_kind", sa.String(32), nullable=False),
        sa.Column("linked_at", dt(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id", "input_id"],
            ["case_inputs.tenant_id", "case_inputs.case_id", "case_inputs.input_id"],
            name="fk_input_artifacts_input", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id", "artifact_id"],
            ["artifacts.tenant_id", "artifacts.case_id", "artifacts.artifact_id"],
            name="fk_input_artifacts_artifact", ondelete="RESTRICT",
        ),
        **opts(),
    )

    op.create_table(
        "source_observations",
        sa.Column("source_id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("case_id", sa.String(64), nullable=False),
        sa.Column("input_id", sa.String(64), nullable=False),
        sa.Column("source_kind", sa.String(32), nullable=False),
        sa.Column("requested_uri", sa.Text(), nullable=True),
        sa.Column("final_uri", sa.Text(), nullable=True),
        sa.Column("outcome", sa.String(40), nullable=False),
        sa.Column("checked_at", dt(), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("record_count", sa.Integer(), nullable=True),
        sa.Column("extracted_char_count", sa.BigInteger(), nullable=True),
        sa.Column("failure_code", sa.String(160), nullable=True),
        sa.Column("observation_json", sa.JSON(), nullable=False),
        sa.Column("created_at", dt(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["cases.tenant_id", "cases.case_id"],
            name="fk_sources_tenant_case", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id", "input_id"],
            ["case_inputs.tenant_id", "case_inputs.case_id", "case_inputs.input_id"],
            name="fk_sources_input", ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "case_id", "source_id", name="uq_source_observation"),
        **opts(),
    )
    op.create_index("ix_sources_tenant_case_checked", "source_observations", ["tenant_id", "case_id", "checked_at"])

    op.create_table(
        "evidence_records",
        sa.Column("evidence_id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("case_id", sa.String(64), nullable=False),
        sa.Column("artifact_id", sa.String(64), nullable=False),
        sa.Column("source_id", sa.String(64), nullable=True),
        sa.Column("evidence_kind", sa.String(48), nullable=False),
        sa.Column("locator_json", sa.JSON(), nullable=False),
        sa.Column("provenance_json", sa.JSON(), nullable=False),
        sa.Column("review_state", sa.String(24), nullable=False),
        sa.Column("recorded_at", dt(), nullable=False),
        sa.Column("reviewed_at", dt(), nullable=True),
        sa.Column("reviewer_id", sa.String(128), nullable=True),
        sa.Column("decision_id", sa.String(64), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["cases.tenant_id", "cases.case_id"],
            name="fk_evidence_tenant_case", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id", "artifact_id"],
            ["artifacts.tenant_id", "artifacts.case_id", "artifacts.artifact_id"],
            name="fk_evidence_artifact", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id", "source_id"],
            ["source_observations.tenant_id", "source_observations.case_id", "source_observations.source_id"],
            name="fk_evidence_source", ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "case_id", "evidence_id", name="uq_evidence_case_id"),
        **opts(),
    )
    op.create_index("ix_evidence_tenant_case_review", "evidence_records", ["tenant_id", "case_id", "review_state"])

    op.create_table(
        "review_events",
        sa.Column("review_event_id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("case_id", sa.String(64), nullable=False),
        sa.Column("target_type", sa.String(48), nullable=False),
        sa.Column("target_id", sa.String(64), nullable=False),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("actor_id", sa.String(128), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("decision_json", sa.JSON(), nullable=False),
        sa.Column("created_at", dt(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["cases.tenant_id", "cases.case_id"],
            name="fk_review_events_tenant_case", ondelete="RESTRICT",
        ),
        **opts(),
    )
    op.create_index("ix_review_events_case_created", "review_events", ["tenant_id", "case_id", "created_at"])
    op.create_index("ix_review_events_target", "review_events", ["tenant_id", "case_id", "target_type", "target_id"])

    op.create_table(
        "run_manifests",
        sa.Column("run_id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("case_id", sa.String(64), nullable=False),
        sa.Column("profile_id", sa.String(160), nullable=False),
        sa.Column("profile_version", sa.String(40), nullable=False),
        sa.Column("ruleset_version", sa.String(100), nullable=False),
        sa.Column("as_of", dt(), nullable=False),
        sa.Column("software_commit_sha", sa.String(40), nullable=False),
        sa.Column("manifest_sha256", sa.String(64), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("created_at", dt(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["cases.tenant_id", "cases.case_id"],
            name="fk_runs_tenant_case", ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "case_id", "run_id", name="uq_runs_tenant_case_run"),
        **opts(),
    )
    op.create_index("ix_runs_tenant_case_created", "run_manifests", ["tenant_id", "case_id", "created_at"])

    op.create_table(
        "assessment_results",
        sa.Column("result_id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("case_id", sa.String(64), nullable=False),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("profile_result_code", sa.String(80), nullable=False),
        sa.Column("output_sha256", sa.String(64), nullable=False),
        sa.Column("output_json", sa.JSON(), nullable=False),
        sa.Column("created_at", dt(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id", "run_id"],
            ["run_manifests.tenant_id", "run_manifests.case_id", "run_manifests.run_id"],
            name="fk_assessment_run", ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "case_id", "run_id", name="uq_assessment_run"),
        **opts(),
    )
    op.create_index("ix_assessment_case_created", "assessment_results", ["tenant_id", "case_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_assessment_case_created", table_name="assessment_results")
    op.drop_table("assessment_results")
    op.drop_index("ix_runs_tenant_case_created", table_name="run_manifests")
    op.drop_table("run_manifests")
    op.drop_index("ix_review_events_target", table_name="review_events")
    op.drop_index("ix_review_events_case_created", table_name="review_events")
    op.drop_table("review_events")
    op.drop_index("ix_evidence_tenant_case_review", table_name="evidence_records")
    op.drop_table("evidence_records")
    op.drop_index("ix_sources_tenant_case_checked", table_name="source_observations")
    op.drop_table("source_observations")
    op.drop_table("input_artifacts")
    op.drop_index("ix_artifacts_tenant_case_created", table_name="artifacts")
    op.drop_table("artifacts")
    op.drop_index("ix_jobs_expired_lease", table_name="pipeline_jobs")
    op.drop_index("ix_jobs_claim", table_name="pipeline_jobs")
    op.drop_table("pipeline_jobs")
    op.drop_index("ix_inputs_tenant_case_submitted", table_name="case_inputs")
    op.drop_table("case_inputs")
    op.drop_index("ix_cases_tenant_created", table_name="cases")
    op.drop_table("cases")
    op.drop_table("tenants")
