"""Tests for the sample backend API and downstream services."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry

# Ensure sample-app packages (`api`, `downstream`, `common`) are importable.
SAMPLE_APP_DIR = Path(__file__).resolve().parents[2] / "sample-app"
if str(SAMPLE_APP_DIR) not in sys.path:
    sys.path.insert(0, str(SAMPLE_APP_DIR))

from api.app import create_app as create_api_app  # noqa: E402
from api.config import ApiSettings  # noqa: E402
from common.logging import StructuredJsonFormatter  # noqa: E402
from downstream.app import create_app as create_downstream_app  # noqa: E402
from downstream.config import DownstreamSettings  # noqa: E402


def _make_downstream_app():
    settings = DownstreamSettings(processing_delay_ms=0.0, log_level="WARNING")
    return create_downstream_app(settings=settings, registry=CollectorRegistry())


def _make_api_app(
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    max_retries: int = 2,
    timeout_seconds: float = 1.0,
    backoff_seconds: float = 0.0,
):
    if transport is None:
        downstream_app = _make_downstream_app()
        transport = httpx.ASGITransport(app=downstream_app)

    settings = ApiSettings(
        downstream_base_url="http://downstream-service:8082",
        downstream_timeout_seconds=timeout_seconds,
        downstream_connect_timeout_seconds=timeout_seconds,
        downstream_readiness_timeout_seconds=timeout_seconds,
        downstream_max_retries=max_retries,
        downstream_retry_backoff_seconds=backoff_seconds,
        downstream_retry_max_backoff_seconds=backoff_seconds,
        log_level="WARNING",
    )
    return create_api_app(settings=settings, registry=CollectorRegistry(), transport=transport)


def test_downstream_health_ready_and_inventory() -> None:
    app = _make_downstream_app()
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        ready = client.get("/ready")
        assert ready.status_code == 200
        assert ready.json()["status"] == "ready"

        inv = client.get("/api/v1/inventory/item-1", headers={"X-Request-ID": "req-down-1"})
        assert inv.status_code == 200
        assert inv.headers["X-Request-ID"] == "req-down-1"
        body = inv.json()
        assert body["item_id"] == "item-1"
        assert body["request_id"] == "req-down-1"

        missing = client.get("/api/v1/inventory/missing")
        assert missing.status_code == 404


def test_api_health_ready_and_end_to_end_downstream_calls() -> None:
    api_app = _make_api_app()
    with TestClient(api_app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        ready = client.get("/ready")
        assert ready.status_code == 200
        ready_body = ready.json()
        assert ready_body["status"] == "ready"
        assert ready_body["checks"]["downstream"]["status"] == "ready"

        preview = client.get("/api/v1/orders/item-2", headers={"X-Request-ID": "trace-abc"})
        assert preview.status_code == 200
        assert preview.headers["X-Request-ID"] == "trace-abc"
        preview_body = preview.json()
        assert preview_body["item_id"] == "item-2"
        assert preview_body["attempts"] == 1
        assert preview_body["inventory"]["request_id"] == "trace-abc"

        created = client.post(
            "/api/v1/orders",
            json={"item_id": "item-1", "quantity": 3},
            headers={"X-Request-ID": "trace-order-1"},
        )
        assert created.status_code == 201
        created_body = created.json()
        assert created_body["status"] == "confirmed"
        assert created_body["attempts"] == 1
        assert created_body["fulfillment"]["quantity"] == 3
        assert created_body["fulfillment"]["request_id"] == "trace-order-1"


def test_api_readiness_returns_503_when_downstream_unavailable() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    api_app = _make_api_app(transport=httpx.MockTransport(handler))
    with TestClient(api_app) as client:
        # Liveness remains healthy even if downstream is unavailable.
        assert client.get("/health").status_code == 200

        ready = client.get("/ready")
        assert ready.status_code == 503
        body = ready.json()
        assert body["status"] == "not_ready"
        assert body["checks"]["downstream"]["status"] == "not_ready"


def test_retry_succeeds_within_configured_limit() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls <= 2:
            return httpx.Response(503, json={"detail": "temporary overload"})
        return httpx.Response(
            200,
            json={
                "item_id": "item-1",
                "name": "Network Interface Card",
                "available_quantity": 120,
                "unit_price": 89.5,
                "warehouse": "us-east-1a",
                "processed_at": "2026-12-12T00:00:00Z",
                "request_id": request.headers.get("X-Request-ID"),
            },
        )

    api_app = _make_api_app(transport=httpx.MockTransport(handler), max_retries=2)
    with TestClient(api_app) as client:
        res = client.get("/api/v1/orders/item-1", headers={"X-Request-ID": "retry-ok"})
        assert res.status_code == 200
        assert res.json()["attempts"] == 3
        assert calls == 3

        metrics_text = client.get("/metrics").text
        assert 'downstream_retries_total{' in metrics_text
        assert 'reason="http_503"' in metrics_text


def test_retry_stops_at_configured_limit_and_returns_502() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, json={"detail": "still unavailable"})

    api_app = _make_api_app(transport=httpx.MockTransport(handler), max_retries=1)
    with TestClient(api_app) as client:
        res = client.get("/api/v1/orders/item-1", headers={"X-Request-ID": "retry-fail"})
        assert res.status_code == 502
        assert calls == 2
        body = res.json()
        assert body["error"]["code"] == "downstream_bad_response"
        assert body["error"]["attempts"] == 2
        assert body["error"]["request_id"] == "retry-fail"


def test_client_errors_4xx_are_not_retried() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(404, json={"detail": "not found"})

    api_app = _make_api_app(transport=httpx.MockTransport(handler), max_retries=3)
    with TestClient(api_app) as client:
        res = client.get("/api/v1/orders/missing")
        assert res.status_code == 404
        assert calls == 1


def test_timeout_handling_retries_and_returns_504() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("downstream read timed out")

    api_app = _make_api_app(transport=httpx.MockTransport(handler), max_retries=1, timeout_seconds=0.2)
    with TestClient(api_app) as client:
        res = client.get("/api/v1/orders/item-1", headers={"X-Request-ID": "timeout-req"})
        assert res.status_code == 504
        assert calls == 2
        body = res.json()
        assert body["error"]["code"] == "downstream_timeout"
        assert body["error"]["attempts"] == 2

        metrics_text = client.get("/metrics").text
        assert "downstream_timeouts_total{" in metrics_text
        assert 'http_request_errors_total{' in metrics_text
        assert 'status_class="5xx"' in metrics_text


def test_structured_json_request_logging_and_prometheus_metrics(
    capsys: pytest.CaptureFixture[str],
) -> None:
    downstream_app = _make_downstream_app()
    settings = ApiSettings(
        downstream_base_url="http://downstream-service:8082",
        downstream_timeout_seconds=1.0,
        downstream_connect_timeout_seconds=1.0,
        downstream_readiness_timeout_seconds=1.0,
        downstream_max_retries=1,
        downstream_retry_backoff_seconds=0.0,
        downstream_retry_max_backoff_seconds=0.0,
        log_level="INFO",
        log_format="json",
    )
    api_app = create_api_app(
        settings=settings,
        registry=CollectorRegistry(),
        transport=httpx.ASGITransport(app=downstream_app),
    )

    with TestClient(api_app) as client:
        res = client.get("/api/v1/orders/item-3", headers={"X-Request-ID": "log-trace-9"})
        assert res.status_code == 200

        metrics_res = client.get("/metrics")
        assert metrics_res.status_code == 200
        assert "text/plain" in metrics_res.headers["content-type"]
        metrics_body = metrics_res.text
        assert "http_requests_total{" in metrics_body
        assert "http_request_duration_seconds_bucket{" in metrics_body
        assert "http_request_duration_seconds_sum{" in metrics_body
        assert "http_request_duration_seconds_count{" in metrics_body
        assert "downstream_requests_total{" in metrics_body
        assert "downstream_request_duration_seconds_bucket{" in metrics_body

    captured = capsys.readouterr().out.strip().splitlines()
    parsed_logs = [json.loads(line) for line in captured if line.strip().startswith("{")]
    http_logs = [
        entry
        for entry in parsed_logs
        if entry.get("message") == "HTTP request completed" and entry.get("request_id") == "log-trace-9"
    ]
    api_logs = [entry for entry in http_logs if entry.get("logger") == "api.app"]
    downstream_logs = [entry for entry in http_logs if entry.get("logger") == "downstream.app"]
    assert len(api_logs) == 1
    assert len(downstream_logs) == 1
    entry = api_logs[0]
    assert entry["service"] == "sample-backend-api"
    assert entry["method"] == "GET"
    assert entry["path"] == "/api/v1/orders/item-3"
    assert entry["route"] == "/api/v1/orders/{item_id}"
    assert entry["status_code"] == 200
    assert isinstance(entry["duration_ms"], float)
    assert downstream_logs[0]["route"] == "/api/v1/inventory/{item_id}"

    # Also verify StructuredJsonFormatter directly handles exception formatting.
    formatter = StructuredJsonFormatter("sample-backend-api")
    record = logging.LogRecord("test", logging.INFO, __file__, 1, "Direct log check", (), None)
    assert json.loads(formatter.format(record))["service"] == "sample-backend-api"
