"""Unit tests for health, readiness, CORS, and error-handling behavior."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.exceptions import AppError
from app.schemas.health import ReadinessCheck


def test_health_endpoint_returns_ok(client: TestClient) -> None:
    """GET /api/v1/health should return 200 with service liveness metadata."""
    response = client.get("/api/v1/health", headers={"X-Request-ID": "health-req-1"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "health-req-1"

    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "NetChaos"
    assert body["version"] == "0.1.0"
    assert body["environment"] == "test"
    assert body["uptime_seconds"] >= 0.0
    assert "timestamp" in body


def test_health_endpoint_generates_request_id_when_missing(client: TestClient) -> None:
    """Requests without X-Request-ID should receive a generated X-Request-ID header."""
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.headers.get("X-Request-ID")


def test_readiness_endpoint_returns_ready(client: TestClient) -> None:
    """GET /api/v1/ready should return 200 when all readiness probes succeed."""
    response = client.get("/api/v1/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["service"] == "NetChaos"
    assert body["checks"]["configuration"]["status"] == "ready"
    assert body["checks"]["runtime"]["status"] == "ready"


def test_readiness_endpoint_returns_503_when_probe_not_ready(
    test_app: FastAPI,
    client: TestClient,
) -> None:
    """GET /api/v1/ready should return 503 if any registered probe reports not_ready."""

    def failing_probe() -> ReadinessCheck:
        return ReadinessCheck(status="not_ready", detail="Dependency unavailable.")

    test_app.state.health_service.register_probe("database", failing_probe)

    response = client.get("/api/v1/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["database"]["status"] == "not_ready"
    assert body["checks"]["database"]["detail"] == "Dependency unavailable."


def test_readiness_endpoint_handles_probe_exception(
    test_app: FastAPI,
    client: TestClient,
) -> None:
    """GET /api/v1/ready should degrade gracefully to 503 if a probe raises."""

    async def crashing_probe() -> ReadinessCheck:
        raise ConnectionError("cannot connect")

    test_app.state.health_service.register_probe("k8s", crashing_probe)

    response = client.get("/api/v1/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["k8s"]["status"] == "not_ready"


def test_cors_allows_local_frontend_origin(client: TestClient) -> None:
    """Configured local frontend origins should receive CORS headers."""
    origin = "http://localhost:5173"
    preflight = client.options(
        "/api/v1/health",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == origin

    actual = client.get("/api/v1/health", headers={"Origin": origin})
    assert actual.status_code == 200
    assert actual.headers.get("access-control-allow-origin") == origin


def test_cors_blocks_unconfigured_origin(client: TestClient) -> None:
    """Origins outside cors_origins should not receive allow-origin headers."""
    response = client.get("/api/v1/health", headers={"Origin": "http://untrusted.example.com"})
    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


def test_not_found_returns_structured_error_response(client: TestClient) -> None:
    """Unknown routes should return the standard ErrorResponse JSON structure."""
    response = client.get("/api/v1/does-not-exist", headers={"X-Request-ID": "err-404"})
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "http_404"
    assert body["error"]["request_id"] == "err-404"
    assert "timestamp" in body["error"]


def test_app_error_handler_returns_structured_payload(
    test_app: FastAPI,
    client: TestClient,
) -> None:
    """Custom AppError instances should be formatted via the global exception handler."""

    @test_app.get("/api/v1/_test-error")
    async def trigger_app_error() -> None:
        raise AppError(
            "Chaos target invalid",
            status_code=400,
            error_code="invalid_target",
            details={"field": "target"},
        )

    response = client.get("/api/v1/_test-error", headers={"X-Request-ID": "err-400"})
    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "invalid_target"
    assert body["error"]["message"] == "Chaos target invalid"
    assert body["error"]["details"] == {"field": "target"}
    assert body["error"]["request_id"] == "err-400"