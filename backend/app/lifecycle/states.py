"""Experiment domain enums and lifecycle state machine."""

from __future__ import annotations

from enum import Enum

from app.core.exceptions import InvalidStateTransitionError


class TargetEnvironment(str, Enum):
    """Supported execution environments for chaos experiments."""

    DOCKER = "docker"
    KUBERNETES = "kubernetes"


class ExperimentType(str, Enum):
    """Supported network fault injection experiment types."""

    NETWORK_LATENCY = "network_latency"
    PACKET_LOSS = "packet_loss"
    BANDWIDTH_RESTRICTION = "bandwidth_restriction"
    NETWORK_PARTITION = "network_partition"
    NETWORK_JITTER = "network_jitter"


class ExperimentStatus(str, Enum):
    """Lifecycle states of a NetChaos experiment."""

    DRAFT = "draft"
    PENDING = "pending"
    RUNNING = "running"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    FAILED = "failed"


class LogLevel(str, Enum):
    """Supported severity levels for experiment execution logs."""

    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


ALLOWED_TRANSITIONS: dict[ExperimentStatus, frozenset[ExperimentStatus]] = {
    ExperimentStatus.DRAFT: frozenset({ExperimentStatus.PENDING, ExperimentStatus.CANCELLED}),
    ExperimentStatus.PENDING: frozenset(
        {
            ExperimentStatus.RUNNING,
            ExperimentStatus.CANCELLING,
            ExperimentStatus.CANCELLED,
            ExperimentStatus.FAILED,
        }
    ),
    ExperimentStatus.RUNNING: frozenset(
        {
            ExperimentStatus.CANCELLING,
            ExperimentStatus.COMPLETED,
            ExperimentStatus.FAILED,
        }
    ),
    ExperimentStatus.CANCELLING: frozenset(
        {
            ExperimentStatus.CANCELLED,
            ExperimentStatus.FAILED,
        }
    ),
    ExperimentStatus.COMPLETED: frozenset(),
    ExperimentStatus.CANCELLED: frozenset(),
    ExperimentStatus.FAILED: frozenset(),
}

TERMINAL_STATUSES: frozenset[ExperimentStatus] = frozenset(
    {
        ExperimentStatus.COMPLETED,
        ExperimentStatus.CANCELLED,
        ExperimentStatus.FAILED,
    }
)

EDITABLE_STATUSES: frozenset[ExperimentStatus] = frozenset(
    {
        ExperimentStatus.DRAFT,
        ExperimentStatus.PENDING,
    }
)

DELETABLE_STATUSES: frozenset[ExperimentStatus] = frozenset(
    {
        ExperimentStatus.DRAFT,
        ExperimentStatus.CANCELLED,
        ExperimentStatus.COMPLETED,
        ExperimentStatus.FAILED,
    }
)

CANCELLABLE_STATUSES: frozenset[ExperimentStatus] = frozenset(
    {
        ExperimentStatus.DRAFT,
        ExperimentStatus.PENDING,
        ExperimentStatus.RUNNING,
        ExperimentStatus.CANCELLING,
    }
)

INITIAL_ALLOWED_STATUSES: frozenset[ExperimentStatus] = frozenset(
    {
        ExperimentStatus.DRAFT,
        ExperimentStatus.PENDING,
    }
)


def can_transition(current: ExperimentStatus, target: ExperimentStatus) -> bool:
    """Return True if transitioning from current status to target status is permitted."""
    return target in ALLOWED_TRANSITIONS.get(current, frozenset())


def assert_transition(current: ExperimentStatus, target: ExperimentStatus) -> None:
    """Raise InvalidStateTransitionError if the transition is not permitted."""
    if not can_transition(current, target):
        allowed = sorted(state.value for state in ALLOWED_TRANSITIONS.get(current, frozenset()))
        raise InvalidStateTransitionError(
            f"Cannot transition experiment from '{current.value}' to '{target.value}'.",
            details={
                "current_status": current.value,
                "target_status": target.value,
                "allowed_transitions": allowed,
            },
        )


def resolve_cancellation_target(current: ExperimentStatus) -> ExperimentStatus:
    """Determine the safe next state when cancellation is requested.

    - DRAFT / PENDING: immediately transition to CANCELLED (no active fault exists).
    - RUNNING: transition to CANCELLING so active workloads can be cleaned up safely
      before moving to CANCELLED.
    - CANCELLING: idempotently remain in CANCELLING.
    - Terminal states: raise InvalidStateTransitionError.
    """
    if current in (ExperimentStatus.DRAFT, ExperimentStatus.PENDING):
        return ExperimentStatus.CANCELLED
    if current in (ExperimentStatus.RUNNING, ExperimentStatus.CANCELLING):
        return ExperimentStatus.CANCELLING
    raise InvalidStateTransitionError(
        f"Cannot cancel experiment in terminal status '{current.value}'.",
        details={
            "current_status": current.value,
            "cancellable_statuses": sorted(s.value for s in CANCELLABLE_STATUSES),
        },
    )
