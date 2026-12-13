"""Add immutable matching contract versions and replayable runs.

Revision ID: 0006_deterministic_matching
Revises: 0005_evidence_normalizations
Create Date: 2026-12-13
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision = "0006_deterministic_matching"
down_revision = "0005_evidence_normalizations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "matching_contract_versions",
        sa.Column("contract_version_id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("case_id", sa.String(64), nullable=False),
        sa.Column("contract_id", sa.String(64), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("parent_contract_version_id", sa.String(64), nullable=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("template_id", sa.String(80), nullable=False),
        sa.Column("lifecycle_state", sa.String(24), nullable=False),
        sa.Column("spec_json", sa.JSON(), nullable=False),
        sa.Column("contract_sha256", sa.String(64), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("updated_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("approved_by", sa.String(128), nullable=True),
        sa.Column("approved_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id"],
            ["cases.tenant_id", "cases.case_id"],
            name="fk_matching_contract_tenant_case",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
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
        sa.UniqueConstraint(
            "tenant_id", "case_id", "contract_id", "version_number",
            name="uq_matching_contract_version_number",
        ),
        sa.UniqueConstraint(
            "tenant_id", "case_id", "contract_id", "contract_version_id",
            name="uq_matching_contract_version_identity",
        ),
        sa.CheckConstraint(
            "version_number >= 1",
            name="ck_matching_contract_version_positive",
        ),
        sa.CheckConstraint(
            "lifecycle_state IN ('draft', 'approved')",
            name="ck_matching_contract_lifecycle",
        ),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )
    op.create_index(
        "ix_matching_contract_history",
        "matching_contract_versions",
        ["tenant_id", "case_id", "contract_id", "version_number"],
    )

    op.create_table(
        "matching_runs",
        sa.Column("run_id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("case_id", sa.String(64), nullable=False),
        sa.Column("contract_id", sa.String(64), nullable=False),
        sa.Column("contract_version_id", sa.String(64), nullable=False),
        sa.Column("contract_sha256", sa.String(64), nullable=False),
        sa.Column("left_input_ids_json", sa.JSON(), nullable=False),
        sa.Column("right_input_ids_json", sa.JSON(), nullable=False),
        sa.Column("as_of", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("engine_version", sa.String(40), nullable=False),
        sa.Column("software_commit_sha", sa.String(40), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("result_sha256", sa.String(64), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id"],
            ["cases.tenant_id", "cases.case_id"],
            name="fk_matching_run_tenant_case",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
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
        sa.UniqueConstraint(
            "tenant_id", "case_id", "run_id",
            name="uq_matching_run_scope",
        ),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )
    op.create_index(
        "ix_matching_runs_contract_created",
        "matching_runs",
        ["tenant_id", "case_id", "contract_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_matching_runs_contract_created",
        table_name="matching_runs",
    )
    op.drop_table("matching_runs")
    op.drop_index(
        "ix_matching_contract_history",
        table_name="matching_contract_versions",
    )
    op.drop_table("matching_contract_versions")
