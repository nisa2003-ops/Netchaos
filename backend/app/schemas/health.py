"""Pydantic schemas for health and readiness endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.config import Environment


class HealthResponse(BaseModel):

    status: Literal["ok"] = Field(default="ok", description="Liveness status.")
    service: str = Field(..., description="Application service name.")
    version: str = Field(..., description="Application semantic version.")
    environment: Environment = Field(..., description="Active deployment environment.")
    timestamp: datetime = Field(..., description="Current UTC timestamp.")
    uptime_seconds: float = Field(..., ge=0.0, description="Process uptime in seconds.")


class ReadinessCheck(BaseModel):
    """Status of an individual readiness dependency or subsystem."""

    status: Literal["ready", "not_ready"] = Field(..., description="Component readiness status.")
    detail: str | None = Field(default=None, description="Optional diagnostic detail.")


class ReadinessResponse(BaseModel):
    """Aggregated readiness probe response."""

    status: Literal["ready", "not_ready"] = Field(..., description="Overall readiness status.")
    service: str = Field(..., description="Application service name.")
    version: str = Field(..., description="Application semantic version.")
    timestamp: datetime = Field(..., description="Current UTC timestamp.")
    checks: dict[str, ReadinessCheck] = Field(
        default_factory=dict,
        description="Per-component readiness check results.",
    )