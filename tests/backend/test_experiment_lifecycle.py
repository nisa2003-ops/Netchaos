"""Unit tests for experiment lifecycle transitions and policy validator."""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.core.exceptions import BadRequestError, InvalidStateTransitionError, TargetNotAllowedError
from app.lifecycle.states import (
    ALLOWED_TRANSITIONS,
    TERMINAL_STATUSES,
    ExperimentStatus,
    ExperimentType,
    TargetEnvironment,
    assert_transition,
    can_transition,
    resolve_cancellation_target,
)
from app.services.experiment_validator import ExperimentValidator


def test_terminal_states_have_no_outgoing_transitions() -> None:
    for terminal in TERMINAL_STATUSES:
        assert ALLOWED_TRANSITIONS[terminal] == frozenset()
        for target in ExperimentStatus:
            assert not can_transition(terminal, target)


def test_valid_and_invalid_transitions() -> None:
    assert_transition(ExperimentStatus.DRAFT, ExperimentStatus.PENDING)
    assert_transition(ExperimentStatus.PENDING, ExperimentStatus.RUNNING)
    assert_transition(ExperimentStatus.RUNNING, ExperimentStatus.CANCELLING)
    assert_transition(ExperimentStatus.CANCELLING, ExperimentStatus.CANCELLED)
    assert_transition(ExperimentStatus.RUNNING, ExperimentStatus.COMPLETED)
    assert_transition(ExperimentStatus.RUNNING, ExperimentStatus.FAILED)

    with pytest.raises(InvalidStateTransitionError):
        assert_transition(ExperimentStatus.DRAFT, ExperimentStatus.RUNNING)
    with pytest.raises(InvalidStateTransitionError):
        assert_transition(ExperimentStatus.COMPLETED, ExperimentStatus.RUNNING)
    with pytest.raises(InvalidStateTransitionError):
        assert_transition(ExperimentStatus.CANCELLED, ExperimentStatus.PENDING)


def test_resolve_cancellation_target() -> None:
    assert resolve_cancellation_target(ExperimentStatus.DRAFT) == ExperimentStatus.CANCELLED
    assert resolve_cancellation_target(ExperimentStatus.PENDING) == ExperimentStatus.CANCELLED
    assert resolve_cancellation_target(ExperimentStatus.RUNNING) == ExperimentStatus.CANCELLING
    assert resolve_cancellation_target(ExperimentStatus.CANCELLING) == ExperimentStatus.CANCELLING

    for terminal in TERMINAL_STATUSES:
        with pytest.raises(InvalidStateTransitionError):
            resolve_cancellation_target(terminal)


def test_validator_enforces_duration_bounds() -> None:
    settings = Settings(
        _env_file=None,
        experiment_min_duration_seconds=10,
        experiment_max_duration_seconds=300,
    )
    validator = ExperimentValidator(settings)

    validator.validate_duration(10)
    validator.validate_duration(300)

    with pytest.raises(BadRequestError):
        validator.validate_duration(9)
    with pytest.raises(BadRequestError):
        validator.validate_duration(301)


def test_validator_enforces_docker_and_k8s_allowlists() -> None:
    settings = Settings(
        _env_file=None,
        allowed_docker_targets=["api-service", "downstream-service"],
        allowed_k8s_namespaces=["netchaos-sample"],
        allowed_k8s_targets=["api-service"],
    )
    validator = ExperimentValidator(settings)

    validator.validate_target_and_peers(
        target_environment=TargetEnvironment.DOCKER,
        target_service="api-service",
        target_namespace=None,
        experiment_type=ExperimentType.NETWORK_PARTITION,
        parameters={"partition_mode": "partial", "peer_services": ["downstream-service"]},
    )

    with pytest.raises(TargetNotAllowedError):
        validator.validate_target_and_peers(
            target_environment=TargetEnvironment.DOCKER,
            target_service="external-db",
            target_namespace=None,
            experiment_type=ExperimentType.NETWORK_LATENCY,
            parameters={"latency_ms": 100},
        )

    with pytest.raises(TargetNotAllowedError):
        validator.validate_target_and_peers(
            target_environment=TargetEnvironment.DOCKER,
            target_service="api-service",
            target_namespace=None,
            experiment_type=ExperimentType.NETWORK_PARTITION,
            parameters={"partition_mode": "partial", "peer_services": ["unknown-peer"]},
        )

    with pytest.raises(TargetNotAllowedError):
        validator.validate_target_and_peers(
            target_environment=TargetEnvironment.KUBERNETES,
            target_service="api-service",
            target_namespace="kube-system",
            experiment_type=ExperimentType.PACKET_LOSS,
            parameters={"loss_percent": 10},
        )
