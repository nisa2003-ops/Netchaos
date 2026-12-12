"""Shared health and readiness response schemas and builders."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Liveness response payload."""

    status: Literal["ok"] = "ok"
    service: str
    version: str
    uptime_seconds: float
    timestamp: datetime


class ReadinessCheck(BaseModel):
    """Individual readiness probe result."""

    status: Literal["ready", "not_ready"]
    detail: str | None = None
    latency_ms: float | None = None


class ReadinessResponse(BaseModel):
    """Aggregate readiness response payload."""

    status: Literal["ready", "not_ready"]
    service: str
    version: str
    timestamp: datetime
    checks: dict[str, ReadinessCheck] = Field(default_factory=dict)


def build_health_response(
    *,
    service_name: str,
    version: str,
    started_at: datetime,
) -> HealthResponse:
    """Create a standardized liveness payload."""
    now = datetime.now(timezone.utc)
    uptime = max(0.0, (now - started_at).total_seconds())
    return HealthResponse(
        status="ok",
        service=service_name,
        version=version,
        uptime_seconds=round(uptime, 3),
        timestamp=now,
    )
