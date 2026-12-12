"""Add durable worker payload, lease fencing, and checkpoint fields."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0002_pipeline_job_runtime"
down_revision = "0001_initial_runtime"
branch_labels = None
depends_on = None


def dt():
    return mysql.DATETIME(fsp=6)


def upgrade() -> None:
    op.add_column("pipeline_jobs", sa.Column("lease_token", sa.String(36), nullable=True))
    op.add_column("pipeline_jobs", sa.Column("available_at", dt(), nullable=True))
    op.add_column("pipeline_jobs", sa.Column("cancel_requested_at", dt(), nullable=True))
    op.add_column("pipeline_jobs", sa.Column("failure_detail", sa.Text(), nullable=True))
    op.add_column("pipeline_jobs", sa.Column("last_error_code", sa.String(160), nullable=True))
    op.add_column("pipeline_jobs", sa.Column("last_error_detail", sa.Text(), nullable=True))
    op.add_column("pipeline_jobs", sa.Column("payload_json", sa.JSON(), nullable=True))
    op.add_column("pipeline_jobs", sa.Column("checkpoint_json", sa.JSON(), nullable=True))
    op.execute(
        sa.text("UPDATE pipeline_jobs SET available_at = created_at WHERE available_at IS NULL")
    )
    op.create_index(
        "ix_jobs_available_claim",
        "pipeline_jobs",
        ["state", "available_at", "created_at", "job_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_jobs_available_claim", table_name="pipeline_jobs")
    for column in (
        "checkpoint_json",
        "payload_json",
        "last_error_detail",
        "last_error_code",
        "failure_detail",
        "cancel_requested_at",
        "available_at",
        "lease_token",
    ):
        op.drop_column("pipeline_jobs", column)
