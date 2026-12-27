"""SQLAlchemy ORM models for experiments and execution logs."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.lifecycle.states import ExperimentStatus, ExperimentType, LogLevel, TargetEnvironment

JSONType = JSON().with_variant(JSONB(), "postgresql")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _in_clause(column_name: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{value}'" for value in values)
    return f"{column_name} IN ({quoted})"


_TARGET_ENV_VALUES = tuple(env.value for env in TargetEnvironment)
_EXPERIMENT_TYPE_VALUES = tuple(exp_type.value for exp_type in ExperimentType)
_EXPERIMENT_STATUS_VALUES = tuple(status.value for status in ExperimentStatus)
_LOG_LEVEL_VALUES = tuple(level.value for level in LogLevel)


class Experiment(Base):
    """Persistent representation of a NetChaos experiment and its lifecycle state."""

    __tablename__ = "experiments"
    __table_args__ = (
        CheckConstraint(
            _in_clause("target_environment", _TARGET_ENV_VALUES),
            name="target_environment_valid",
        ),
        CheckConstraint(
            _in_clause("experiment_type", _EXPERIMENT_TYPE_VALUES),
            name="experiment_type_valid",
        ),
        CheckConstraint(
            _in_clause("status", _EXPERIMENT_STATUS_VALUES),
            name="status_valid",
        ),
        CheckConstraint("duration_seconds > 0", name="duration_positive"),
        CheckConstraint(
            "end_time IS NULL OR start_time IS NULL OR end_time >= start_time",
            name="time_range_valid",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        Index("ix_experiments_status_created_at", "status", "created_at"),
        Index("ix_experiments_target_env_service", "target_environment", "target_service"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    target_environment: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    target_service: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    target_namespace: Mapped[str | None] = mapped_column(String(63), nullable=True)

    experiment_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False)

    start_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    end_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=ExperimentStatus.DRAFT.value,
        index=True,
    )

    baseline_metrics_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    result_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)

    cancellation_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
    )

    logs: Mapped[list[ExperimentLog]] = relationship(
        "ExperimentLog",
        back_populates="experiment",
        cascade="all, delete-orphan",
        order_by="ExperimentLog.timestamp.asc(), ExperimentLog.id.asc()",
        passive_deletes=True,
    )


class ExperimentLog(Base):
    """Structured execution and audit log entry belonging to an experiment."""

    __tablename__ = "experiment_logs"
    __table_args__ = (
        CheckConstraint(
            _in_clause("level", _LOG_LEVEL_VALUES),
            name="level_valid",
        ),
        Index("ix_experiment_logs_experiment_timestamp", "experiment_id", "timestamp"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("experiments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        index=True,
    )
    level: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=LogLevel.INFO.value,
    )
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    log_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        "metadata",
        JSONType,
        nullable=True,
    )

    experiment: Mapped[Experiment] = relationship("Experiment", back_populates="logs")
