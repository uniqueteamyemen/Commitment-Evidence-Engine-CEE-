"""Add immutable, versioned evidence normalization records.

Revision ID: 0005_evidence_normalizations
Revises: 0004_source_acquisition_options
Create Date: 2026-12-13
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision = "0005_evidence_normalizations"
down_revision = "0004_source_acquisition_options"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "evidence_normalizations",
        sa.Column("normalization_id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("case_id", sa.String(64), nullable=False),
        sa.Column("evidence_id", sa.String(64), nullable=False),
        sa.Column("value_path", sa.String(512), nullable=False),
        sa.Column("value_type", sa.String(32), nullable=False),
        sa.Column("normalizer_id", sa.String(80), nullable=False),
        sa.Column("normalizer_version", sa.String(40), nullable=False),
        sa.Column("raw_value_json", sa.JSON(), nullable=False),
        sa.Column("normalized_value_json", sa.JSON(), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("output_sha256", sa.String(64), nullable=False),
        sa.Column("source_locator_json", sa.JSON(), nullable=False),
        sa.Column("provenance_json", sa.JSON(), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id", "evidence_id"],
            ["evidence_records.tenant_id", "evidence_records.case_id", "evidence_records.evidence_id"],
            name="fk_evidence_normalizations_evidence",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "tenant_id", "case_id", "normalization_id",
            name="uq_evidence_normalizations_case_id",
        ),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )
    op.create_index(
        "ix_evidence_normalizations_evidence_created",
        "evidence_normalizations",
        ["tenant_id", "case_id", "evidence_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_evidence_normalizations_evidence_created",
        table_name="evidence_normalizations",
    )
    op.drop_table("evidence_normalizations")
