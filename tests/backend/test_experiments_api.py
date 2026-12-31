"""Integration tests for the experiment management API and persistent storage."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.db.session import DatabaseManager
from app.models.experiment import Experiment


def _create_experiment(
    client: TestClient,
    *,
    name: str = "Latency Injection Test",
    description: str | None = "Baseline test experiment",
    target_environment: str = "docker",
    target_service: str = "api-service",
    target_namespace: str | None = None,
    experiment_type: str = "network_latency",
    parameters: dict[str, Any] | None = None,
    duration_seconds: int = 60,
    status: str = "draft",
    baseline_metrics_ref: str | None = None,
    result_ref: str | None = None,
    start_time: str | None = None,
    end_time: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": name,
        "description": description,
        "target_environment": target_environment,
        "target_service": target_service,
        "experiment_type": experiment_type,
        "parameters": parameters if parameters is not None else {"latency_ms": 150, "jitter_ms": 20},
        "duration_seconds": duration_seconds,
        "status": status,
    }
    if target_namespace is not None:
        payload["target_namespace"] = target_namespace
    if baseline_metrics_ref is not None:
        payload["baseline_metrics_ref"] = baseline_metrics_ref
    if result_ref is not None:
        payload["result_ref"] = result_ref
    if start_time is not None:
        payload["start_time"] = start_time
    if end_time is not None:
        payload["end_time"] = end_time

    response = client.post("/api/v1/experiments", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.parametrize(
    ("exp_type", "params", "env", "namespace"),
    [
        ("network_latency", {"latency_ms": 250, "jitter_ms": 30}, "docker", None),
        ("packet_loss", {"loss_percent": 12.5}, "docker", None),
        ("bandwidth_restriction", {"rate_kbps": 512, "burst_kb": 32}, "kubernetes", "netchaos-sample"),
        (
            "network_partition",
            {"partition_mode": "partial", "peer_services": ["downstream-service"]},
            "docker",
            None,
        ),
        ("network_jitter", {"base_latency_ms": 120, "jitter_ms": 40}, "kubernetes", "default"),
    ],
)
def test_create_and_get_all_experiment_types(
    client: TestClient,
    test_db: DatabaseManager,
    exp_type: str,
    params: dict[str, Any],
    env: str,
    namespace: str | None,
) -> None:
    created = _create_experiment(
        client,
        name=f"{exp_type} experiment",
        target_environment=env,
        target_namespace=namespace,
        experiment_type=exp_type,
        parameters=params,
        baseline_metrics_ref="metrics:baseline-001",
    )

    assert created["status"] == "draft"
    assert created["experiment_type"] == exp_type
    assert created["target_environment"] == env
    assert created["target_namespace"] == namespace
    assert created["baseline_metrics_ref"] == "metrics:baseline-001"
    assert created["version"] == 1
    assert created["cancellation_requested"] is False

    # Verify persistence through a fresh database session.
    with test_db.session_factory() as session:
        row = session.get(Experiment, uuid.UUID(created["id"]))
        assert row is not None
        assert row.experiment_type == exp_type

    detail_resp = client.get(f"/api/v1/experiments/{created['id']}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["id"] == created["id"]
    assert len(detail["logs"]) == 1
    assert "No fault injection executed" in detail["logs"][0]["message"]


def test_list_experiments_filtering_search_and_pagination(client: TestClient) -> None:
    _create_experiment(
        client,
        name="Alpha Latency 100%",
        target_environment="docker",
        target_service="api-service",
        experiment_type="network_latency",
        parameters={"latency_ms": 100},
        status="draft",
    )
    _create_experiment(
        client,
        name="Beta Packet Loss",
        target_environment="kubernetes",
        target_namespace="netchaos-sample",
        target_service="downstream-service",
        experiment_type="packet_loss",
        parameters={"loss_percent": 10},
        status="pending",
    )
    _create_experiment(
        client,
        name="Gamma Jitter",
        target_environment="docker",
        target_service="downstream-service",
        experiment_type="network_jitter",
        parameters={"base_latency_ms": 80, "jitter_ms": 20},
        status="pending",
    )

    all_resp = client.get("/api/v1/experiments", params={"limit": 2, "offset": 0, "sort_order": "asc"})
    assert all_resp.status_code == 200
    body = all_resp.json()
    assert body["total"] == 3
    assert len(body["items"]) == 2
    assert body["items"][0]["name"] == "Alpha Latency 100%"

    filtered = client.get(
        "/api/v1/experiments",
        params={"status": "pending", "target_environment": "kubernetes"},
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["name"] == "Beta Packet Loss"

    # Ensure literal '%' in search does not act as an unescaped SQL wildcard.
    wildcard_search = client.get("/api/v1/experiments", params={"search": "100%"})
    assert wildcard_search.status_code == 200
    assert wildcard_search.json()["total"] == 1
    assert wildcard_search.json()["items"][0]["name"] == "Alpha Latency 100%"


def test_update_experiment_and_optimistic_locking(client: TestClient) -> None:
    created = _create_experiment(client, name="Initial Name")
    exp_id = created["id"]

    # Update name, type, parameters, and duration together.
    patch_resp = client.patch(
        f"/api/v1/experiments/{exp_id}",
        json={
            "name": "Updated Bandwidth Exp",
            "experiment_type": "bandwidth_restriction",
            "parameters": {"rate_kbps": 2048},
            "duration_seconds": 120,
            "expected_version": 1,
        },
    )
    assert patch_resp.status_code == 200, patch_resp.text
    updated = patch_resp.json()
    assert updated["name"] == "Updated Bandwidth Exp"
    assert updated["experiment_type"] == "bandwidth_restriction"
    assert updated["parameters"]["rate_kbps"] == 2048
    assert updated["duration_seconds"] == 120
    assert updated["version"] == 2

    # Stale expected_version must conflict.
    stale_resp = client.patch(
        f"/api/v1/experiments/{exp_id}",
        json={"name": "Stale Edit", "expected_version": 1},
    )
    assert stale_resp.status_code == 409
    assert stale_resp.json()["error"]["code"] == "version_conflict"

    # Switching experiment_type without compatible parameters fails validation cleanly.
    bad_combo = client.patch(
        f"/api/v1/experiments/{exp_id}",
        json={"experiment_type": "packet_loss"},
    )
    assert bad_combo.status_code == 422
    assert bad_combo.json()["error"]["code"] == "validation_error"

    # Switching docker -> kubernetes auto-defaults namespace; kubernetes -> docker clears it.
    to_k8s = client.patch(
        f"/api/v1/experiments/{exp_id}",
        json={"target_environment": "kubernetes"},
    )
    assert to_k8s.status_code == 200
    assert to_k8s.json()["target_namespace"] == "default"

    to_docker = client.patch(
        f"/api/v1/experiments/{exp_id}",
        json={"target_environment": "docker"},
    )
    assert to_docker.status_code == 200
    assert to_docker.json()["target_namespace"] is None


def test_update_locks_structural_fields_when_running_but_allows_refs(client: TestClient) -> None:
    created = _create_experiment(client, status="pending")
    exp_id = created["id"]

    start_resp = client.post(f"/api/v1/experiments/{exp_id}/status", json={"status": "running"})
    assert start_resp.status_code == 200
    assert start_resp.json()["start_time"] is not None

    blocked = client.patch(
        f"/api/v1/experiments/{exp_id}",
        json={"duration_seconds": 300},
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "experiment_not_editable"

    ref_update = client.patch(
        f"/api/v1/experiments/{exp_id}",
        json={
            "baseline_metrics_ref": "metrics:baseline-run-42",
            "result_ref": "reports:exp-run-42",
        },
    )
    assert ref_update.status_code == 200
    assert ref_update.json()["baseline_metrics_ref"] == "metrics:baseline-run-42"
    assert ref_update.json()["result_ref"] == "reports:exp-run-42"


def test_safe_cancellation_draft_pending_and_two_phase_running(client: TestClient) -> None:
    # 1. Draft -> cancelled immediately
    draft = _create_experiment(client, name="Draft Cancel", status="draft")
    cancel_draft = client.post(
        f"/api/v1/experiments/{draft['id']}/cancel",
        json={"reason": "No longer needed"},
    )
    assert cancel_draft.status_code == 200
    assert cancel_draft.json()["status"] == "cancelled"
    assert cancel_draft.json()["cancellation_requested"] is True
    assert cancel_draft.json()["cancellation_reason"] == "No longer needed"

    # Cancelling again is rejected because status is terminal.
    cancel_again = client.post(f"/api/v1/experiments/{draft['id']}/cancel")
    assert cancel_again.status_code == 409
    assert cancel_again.json()["error"]["code"] == "invalid_state_transition"

    # 2. Pending -> cancelled immediately
    pending = _create_experiment(client, name="Pending Cancel", status="pending")
    cancel_pending = client.post(f"/api/v1/experiments/{pending['id']}/cancel")
    assert cancel_pending.status_code == 200
    assert cancel_pending.json()["status"] == "cancelled"

    # 3. Running -> cancelling (two-phase safe cancellation) -> idempotent repeat -> cancelled
    running = _create_experiment(client, name="Running Cancel", status="pending")
    client.post(f"/api/v1/experiments/{running['id']}/status", json={"status": "running"})

    first_cancel = client.post(
        f"/api/v1/experiments/{running['id']}/cancel",
        json={"reason": "Latency spike observed"},
    )
    assert first_cancel.status_code == 200
    first_body = first_cancel.json()
    assert first_body["status"] == "cancelling"
    assert first_body["cancellation_requested"] is True
    assert first_body["end_time"] is None
    version_after_first = first_body["version"]

    # Repeated cancel while cancelling must be idempotent.
    second_cancel = client.post(f"/api/v1/experiments/{running['id']}/cancel")
    assert second_cancel.status_code == 200
    assert second_cancel.json()["status"] == "cancelling"
    assert second_cancel.json()["version"] == version_after_first

    # Cannot delete while cancelling.
    delete_while_cancelling = client.delete(f"/api/v1/experiments/{running['id']}")
    assert delete_while_cancelling.status_code == 409
    assert delete_while_cancelling.json()["error"]["code"] == "experiment_not_deletable"

    # Finalize cancellation after cleanup.
    finalize = client.post(
        f"/api/v1/experiments/{running['id']}/status",
        json={"status": "cancelled", "reason": "Cleanup verified"},
    )
    assert finalize.status_code == 200
    assert finalize.json()["status"] == "cancelled"
    assert finalize.json()["end_time"] is not None

    # Now deletion succeeds cleanly.
    delete_after_cancel = client.delete(f"/api/v1/experiments/{running['id']}")
    assert delete_after_cancel.status_code == 204
    assert client.get(f"/api/v1/experiments/{running['id']}").status_code == 404


def test_full_lifecycle_completion_and_invalid_transitions(client: TestClient) -> None:
    created = _create_experiment(client, name="Full Lifecycle", status="draft")
    exp_id = created["id"]

    invalid_jump = client.post(
        f"/api/v1/experiments/{exp_id}/status",
        json={"status": "completed"},
    )
    assert invalid_jump.status_code == 409
    assert invalid_jump.json()["error"]["code"] == "invalid_state_transition"

    assert client.post(f"/api/v1/experiments/{exp_id}/status", json={"status": "pending"}).status_code == 200
    run_resp = client.post(f"/api/v1/experiments/{exp_id}/status", json={"status": "running"})
    assert run_resp.status_code == 200
    assert run_resp.json()["start_time"] is not None
    assert "not enabled" in run_resp.json()["logs"][-1]["message"]

    complete_resp = client.post(f"/api/v1/experiments/{exp_id}/status", json={"status": "completed"})
    assert complete_resp.status_code == 200
    assert complete_resp.json()["status"] == "completed"
    assert complete_resp.json()["end_time"] is not None


def test_security_rejects_external_targets_invalid_duration_and_commands(client: TestClient) -> None:
    # Non-allowlisted internal-looking Docker target -> 403 target_not_allowed
    disallowed = client.post(
        "/api/v1/experiments",
        json={
            "name": "Disallowed Target",
            "target_environment": "docker",
            "target_service": "production-payments",
            "experiment_type": "network_latency",
            "parameters": {"latency_ms": 100},
            "duration_seconds": 30,
        },
    )
    assert disallowed.status_code == 403
    assert disallowed.json()["error"]["code"] == "target_not_allowed"

    # Non-allowlisted Kubernetes namespace -> 403 target_not_allowed
    disallowed_ns = client.post(
        "/api/v1/experiments",
        json={
            "name": "Disallowed K8s NS",
            "target_environment": "kubernetes",
            "target_service": "api-service",
            "target_namespace": "kube-system",
            "experiment_type": "packet_loss",
            "parameters": {"loss_percent": 5},
            "duration_seconds": 30,
        },
    )
    assert disallowed_ns.status_code == 403
    assert disallowed_ns.json()["error"]["code"] == "target_not_allowed"

    # Arbitrary external URL / IP -> 422 validation_error
    external_url = client.post(
        "/api/v1/experiments",
        json={
            "name": "External URL",
            "target_environment": "docker",
            "target_service": "https://google.com",
            "experiment_type": "network_latency",
            "parameters": {"latency_ms": 100},
            "duration_seconds": 30,
        },
    )
    assert external_url.status_code == 422
    assert external_url.json()["error"]["code"] == "validation_error"

    # Duration below minimum (default min=5) -> 400 invalid_duration
    short_duration = client.post(
        "/api/v1/experiments",
        json={
            "name": "Too Short",
            "target_environment": "docker",
            "target_service": "api-service",
            "experiment_type": "network_latency",
            "parameters": {"latency_ms": 100},
            "duration_seconds": 2,
        },
    )
    assert short_duration.status_code == 400
    assert short_duration.json()["error"]["code"] == "invalid_duration"

    # Arbitrary shell command -> 422 validation_error
    shell_cmd = client.post(
        "/api/v1/experiments",
        json={
            "name": "Command Injection",
            "target_environment": "docker",
            "target_service": "api-service",
            "experiment_type": "network_latency",
            "parameters": {"latency_ms": 100, "command": "tc qdisc del dev eth0 root"},
            "duration_seconds": 30,
        },
    )
    assert shell_cmd.status_code == 422


def test_execution_logs_append_filter_and_cascade_delete(client: TestClient) -> None:
    created = _create_experiment(client, name="Logs Test")
    exp_id = created["id"]

    log1 = client.post(
        f"/api/v1/experiments/{exp_id}/logs",
        json={
            "level": "WARNING",
            "source": "precheck",
            "message": "High baseline CPU observed.",
            "metadata": {"cpu_percent": 82.4},
        },
    )
    assert log1.status_code == 201
    assert log1.json()["metadata"] == {"cpu_percent": 82.4}

    log2 = client.post(
        f"/api/v1/experiments/{exp_id}/logs",
        json={"level": "ERROR", "source": "validator", "message": "Sample error log."},
    )
    assert log2.status_code == 201

    all_logs = client.get(f"/api/v1/experiments/{exp_id}/logs")
    assert all_logs.status_code == 200
    assert all_logs.json()["total"] == 3  # 1 creation log + 2 appended logs

    warn_logs = client.get(f"/api/v1/experiments/{exp_id}/logs", params={"level": "WARNING"})
    assert warn_logs.status_code == 200
    assert warn_logs.json()["total"] == 1
    assert warn_logs.json()["items"][0]["message"] == "High baseline CPU observed."

    assert client.delete(f"/api/v1/experiments/{exp_id}").status_code == 204
    assert client.get(f"/api/v1/experiments/{exp_id}/logs").status_code == 404


def test_scheduled_future_start_time_cancel_respects_time_constraint(client: TestClient) -> None:
    future_start = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    created = _create_experiment(
        client,
        name="Future Scheduled Experiment",
        status="pending",
        start_time=future_start,
    )
    cancelled = client.post(f"/api/v1/experiments/{created['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["end_time"] is None


def test_missing_experiment_returns_404(client: TestClient) -> None:
    unknown_id = uuid.uuid4()
    resp = client.get(f"/api/v1/experiments/{unknown_id}")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"
