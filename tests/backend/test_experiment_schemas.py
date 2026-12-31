"""Unit tests for experiment Pydantic schemas and input validation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.lifecycle.states import ExperimentStatus, ExperimentType, TargetEnvironment
from app.schemas.experiment import (
    ExperimentCancelRequest,
    ExperimentCreateRequest,
    ExperimentLogCreateRequest,
    ExperimentUpdateRequest,
    validate_experiment_parameters,
)


@pytest.mark.parametrize(
    ("exp_type", "params", "expected_subset"),
    [
        (
            ExperimentType.NETWORK_LATENCY,
            {"latency_ms": 200, "jitter_ms": 25},
            {
                "latency_ms": 200,
                "jitter_ms": 25,
                "correlation_percent": 0.0,
                "distribution": "normal",
                "direction": "egress",
            },
        ),
        (
            ExperimentType.PACKET_LOSS,
            {"loss_percent": 15.5, "direction": "both"},
            {"loss_percent": 15.5, "correlation_percent": 0.0, "direction": "both"},
        ),
        (
            ExperimentType.BANDWIDTH_RESTRICTION,
            {"rate_kbps": 1024, "burst_kb": 64},
            {
                "rate_kbps": 1024,
                "burst_kb": 64,
                "buffer_limit_bytes": None,
                "direction": "egress",
            },
        ),
        (
            ExperimentType.NETWORK_PARTITION,
            {"partition_mode": "partial", "peer_services": ["downstream-service"]},
            {
                "partition_mode": "partial",
                "peer_services": ["downstream-service"],
                "direction": "both",
            },
        ),
        (
            ExperimentType.NETWORK_JITTER,
            {"base_latency_ms": 100, "jitter_ms": 40, "distribution": "uniform"},
            {
                "base_latency_ms": 100,
                "jitter_ms": 40,
                "correlation_percent": 25.0,
                "distribution": "uniform",
                "direction": "egress",
            },
        ),
    ],
)
def test_valid_parameters_for_all_experiment_types(
    exp_type: ExperimentType,
    params: dict[str, object],
    expected_subset: dict[str, object],
) -> None:
    """All five initial experiment types should validate and normalize defaults."""
    normalized = validate_experiment_parameters(exp_type, params, target_service="api-service")
    assert normalized == expected_subset


def test_latency_rejects_jitter_greater_than_latency() -> None:
    with pytest.raises(ValidationError, match="jitter_ms must not exceed latency_ms"):
        validate_experiment_parameters(
            ExperimentType.NETWORK_LATENCY,
            {"latency_ms": 50, "jitter_ms": 100},
        )


def test_jitter_rejects_jitter_greater_than_base_latency() -> None:
    with pytest.raises(ValidationError, match="jitter_ms must not exceed base_latency_ms"):
        validate_experiment_parameters(
            ExperimentType.NETWORK_JITTER,
            {"base_latency_ms": 20, "jitter_ms": 50},
        )


def test_packet_loss_bounds() -> None:
    with pytest.raises(ValidationError):
        validate_experiment_parameters(ExperimentType.PACKET_LOSS, {"loss_percent": 0})
    with pytest.raises(ValidationError):
        validate_experiment_parameters(ExperimentType.PACKET_LOSS, {"loss_percent": 101})


def test_bandwidth_bounds() -> None:
    with pytest.raises(ValidationError):
        validate_experiment_parameters(ExperimentType.BANDWIDTH_RESTRICTION, {"rate_kbps": 0})


def test_partial_partition_requires_peers() -> None:
    with pytest.raises(ValidationError, match="peer_services must be non-empty"):
        validate_experiment_parameters(
            ExperimentType.NETWORK_PARTITION,
            {"partition_mode": "partial", "peer_services": []},
        )


def test_partition_rejects_self_isolation_and_duplicates() -> None:
    with pytest.raises(ValueError, match="cannot be included in its own peer_services"):
        validate_experiment_parameters(
            ExperimentType.NETWORK_PARTITION,
            {"partition_mode": "partial", "peer_services": ["api-service"]},
            target_service="api-service",
        )
    with pytest.raises(ValidationError, match="Duplicate peer service"):
        validate_experiment_parameters(
            ExperimentType.NETWORK_PARTITION,
            {"partition_mode": "partial", "peer_services": ["downstream-service", "downstream-service"]},
        )


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"command": "tc qdisc add dev eth0 root netem delay 200ms"},
        {"shell": "rm -rf /"},
        {"latency_ms": 100, "exec": "sh -c id"},
    ],
)
def test_parameter_schemas_reject_shell_command_fields(bad_payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        validate_experiment_parameters(ExperimentType.NETWORK_LATENCY, bad_payload)


@pytest.mark.parametrize(
    "bad_target",
    [
        "https://example.com",
        "http://127.0.0.1:8080",
        "8.8.8.8",
        "2001:4860:4860::8888",
        "google.com",
        "api-service;whoami",
        "api-service|cat /etc/passwd",
        "../other-service",
        "api-service$(id)",
    ],
)
def test_create_request_rejects_external_or_unsafe_targets(bad_target: str) -> None:
    with pytest.raises(ValidationError):
        ExperimentCreateRequest(
            name="Unsafe Target Test",
            target_environment=TargetEnvironment.DOCKER,
            target_service=bad_target,
            experiment_type=ExperimentType.NETWORK_LATENCY,
            parameters={"latency_ms": 100},
            duration_seconds=30,
        )


def test_create_request_rejects_extra_command_field() -> None:
    with pytest.raises(ValidationError):
        ExperimentCreateRequest.model_validate(
            {
                "name": "Shell Injection Test",
                "target_environment": "docker",
                "target_service": "api-service",
                "experiment_type": "network_latency",
                "parameters": {"latency_ms": 100},
                "duration_seconds": 30,
                "command": "echo pwned",
            }
        )


def test_docker_disallows_namespace_and_k8s_defaults_namespace() -> None:
    with pytest.raises(ValidationError, match="target_namespace is only supported for kubernetes"):
        ExperimentCreateRequest(
            name="Docker NS",
            target_environment=TargetEnvironment.DOCKER,
            target_service="api-service",
            target_namespace="default",
            experiment_type=ExperimentType.PACKET_LOSS,
            parameters={"loss_percent": 5.0},
            duration_seconds=30,
        )

    k8s_req = ExperimentCreateRequest(
        name="K8s Default NS",
        target_environment=TargetEnvironment.KUBERNETES,
        target_service="api-service",
        experiment_type=ExperimentType.PACKET_LOSS,
        parameters={"loss_percent": 5.0},
        duration_seconds=30,
    )
    assert k8s_req.target_namespace == "default"


def test_create_request_rejects_invalid_initial_status_and_time_order() -> None:
    with pytest.raises(ValidationError, match="Initial experiment status"):
        ExperimentCreateRequest(
            name="Invalid Status",
            target_environment=TargetEnvironment.DOCKER,
            target_service="api-service",
            experiment_type=ExperimentType.NETWORK_LATENCY,
            parameters={"latency_ms": 100},
            duration_seconds=30,
            status=ExperimentStatus.RUNNING,
        )

    now = datetime.now(timezone.utc)
    with pytest.raises(ValidationError, match="end_time must be greater than or equal"):
        ExperimentCreateRequest(
            name="Bad Window",
            target_environment=TargetEnvironment.DOCKER,
            target_service="api-service",
            experiment_type=ExperimentType.NETWORK_LATENCY,
            parameters={"latency_ms": 100},
            duration_seconds=30,
            start_time=now,
            end_time=now - timedelta(seconds=10),
        )

    with pytest.raises(ValidationError, match="timezone-aware"):
        ExperimentCreateRequest(
            name="Naive Timestamp",
            target_environment=TargetEnvironment.DOCKER,
            target_service="api-service",
            experiment_type=ExperimentType.NETWORK_LATENCY,
            parameters={"latency_ms": 100},
            duration_seconds=30,
            start_time=datetime(2026, 12, 20, 7, 0, 0),
        )


def test_reference_validation_rejects_unsafe_values() -> None:
    with pytest.raises(ValidationError):
        ExperimentCreateRequest(
            name="Traversal Ref",
            target_environment=TargetEnvironment.DOCKER,
            target_service="api-service",
            experiment_type=ExperimentType.NETWORK_LATENCY,
            parameters={"latency_ms": 100},
            duration_seconds=30,
            baseline_metrics_ref="../secrets/metrics",
        )
    with pytest.raises(ValidationError):
        ExperimentUpdateRequest(result_ref="javascript:alert(1)")


def test_cancel_and_log_requests_forbid_extra_fields() -> None:
    with pytest.raises(ValidationError):
        ExperimentCancelRequest.model_validate({"reason": "stop", "command": "kill -9 1"})
    with pytest.raises(ValidationError):
        ExperimentLogCreateRequest.model_validate({"message": "ok", "shell": "id"})
