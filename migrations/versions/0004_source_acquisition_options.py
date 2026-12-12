"""Add source options and raw-byte observations; broaden source kind identifiers.

Revision ID: 0004_source_acquisition_options
Revises: 0003_input_intake_outcomes
Create Date: 2026-12-12
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0004_source_acquisition_options"
down_revision = "0003_input_intake_outcomes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "case_inputs",
        "kind",
        existing_type=sa.String(length=32),
        type_=sa.String(length=64),
        existing_nullable=False,
    )
    op.add_column(
        "case_inputs",
        sa.Column("source_options_json", sa.JSON(), nullable=True),
    )
    op.add_column(
        "source_observations",
        sa.Column("byte_count", sa.BigInteger(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("source_observations", "byte_count")
    op.drop_column("case_inputs", "source_options_json")
    op.alter_column(
        "case_inputs",
        "kind",
        existing_type=sa.String(length=64),
        type_=sa.String(length=32),
        existing_nullable=False,
    )
