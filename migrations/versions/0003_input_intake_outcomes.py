"""Persist per-input failures for local multi-file intake.

Revision ID: 0003_input_intake_outcomes
Revises: 0002_pipeline_job_runtime
Create Date: 2026-12-12
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0003_input_intake_outcomes"
down_revision = "0002_pipeline_job_runtime"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "case_inputs",
        sa.Column("failure_code", sa.String(160), nullable=True),
    )
    op.add_column(
        "case_inputs",
        sa.Column("failure_detail", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("case_inputs", "failure_detail")
    op.drop_column("case_inputs", "failure_code")
