"""Create experiments and experiment_logs tables.

Revision ID: 0001_create_experiments
Revises:
Create Date: 2026-12-20 07:38:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_create_experiments"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "experiments",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("target_environment", sa.String(length=32), nullable=False),
        sa.Column("target_service", sa.String(length=255), nullable=False),
        sa.Column("target_namespace", sa.String(length=63), nullable=True),
        sa.Column("experiment_type", sa.String(length=64), nullable=False),
        sa.Column("parameters", _JSON_TYPE, nullable=False),
        sa.Column("duration_seconds", sa.Integer(), nullable=False),
        sa.Column("start_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("end_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("baseline_metrics_ref", sa.String(length=255), nullable=True),
        sa.Column("result_ref", sa.String(length=255), nullable=True),
        sa.Column("cancellation_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "target_environment IN ('docker', 'kubernetes')",
            name=op.f("ck_experiments_target_environment_valid"),
        ),
        sa.CheckConstraint(
            "experiment_type IN ('network_latency', 'packet_loss', 'bandwidth_restriction', "
            "'network_partition', 'network_jitter')",
            name=op.f("ck_experiments_experiment_type_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'pending', 'running', 'cancelling', "
            "'cancelled', 'completed', 'failed')",
            name=op.f("ck_experiments_status_valid"),
        ),
        sa.CheckConstraint(
            "duration_seconds > 0",
            name=op.f("ck_experiments_duration_positive"),
        ),
        sa.CheckConstraint(
            "end_time IS NULL OR start_time IS NULL OR end_time >= start_time",
            name=op.f("ck_experiments_time_range_valid"),
        ),
        sa.CheckConstraint(
            "version >= 1",
            name=op.f("ck_experiments_version_positive"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_experiments")),
    )
    op.create_index(op.f("ix_experiments_name"), "experiments", ["name"], unique=False)
    op.create_index(
        op.f("ix_experiments_target_environment"),
        "experiments",
        ["target_environment"],
        unique=False,
    )
    op.create_index(
        op.f("ix_experiments_target_service"),
        "experiments",
        ["target_service"],
        unique=False,
    )
    op.create_index(
        op.f("ix_experiments_experiment_type"),
        "experiments",
        ["experiment_type"],
        unique=False,
    )
    op.create_index(op.f("ix_experiments_status"), "experiments", ["status"], unique=False)
    op.create_index(
        "ix_experiments_status_created_at",
        "experiments",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_experiments_target_env_service",
        "experiments",
        ["target_environment", "target_service"],
        unique=False,
    )

    op.create_table(
        "experiment_logs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("experiment_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("level", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("metadata", _JSON_TYPE, nullable=True),
        sa.CheckConstraint(
            "level IN ('DEBUG', 'INFO', 'WARNING', 'ERROR')",
            name=op.f("ck_experiment_logs_level_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["experiment_id"],
            ["experiments.id"],
            name=op.f("fk_experiment_logs_experiment_id_experiments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_experiment_logs")),
    )
    op.create_index(
        op.f("ix_experiment_logs_experiment_id"),
        "experiment_logs",
        ["experiment_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_experiment_logs_timestamp"),
        "experiment_logs",
        ["timestamp"],
        unique=False,
    )
    op.create_index(
        "ix_experiment_logs_experiment_timestamp",
        "experiment_logs",
        ["experiment_id", "timestamp"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_experiment_logs_experiment_timestamp", table_name="experiment_logs")
    op.drop_index(op.f("ix_experiment_logs_timestamp"), table_name="experiment_logs")
    op.drop_index(op.f("ix_experiment_logs_experiment_id"), table_name="experiment_logs")
    op.drop_table("experiment_logs")

    op.drop_index("ix_experiments_target_env_service", table_name="experiments")
    op.drop_index("ix_experiments_status_created_at", table_name="experiments")
    op.drop_index(op.f("ix_experiments_status"), table_name="experiments")
    op.drop_index(op.f("ix_experiments_experiment_type"), table_name="experiments")
    op.drop_index(op.f("ix_experiments_target_service"), table_name="experiments")
    op.drop_index(op.f("ix_experiments_target_environment"), table_name="experiments")
    op.drop_index(op.f("ix_experiments_name"), table_name="experiments")
    op.drop_table("experiments")
