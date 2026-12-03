"""Common API response schemas."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    """Structured error payload returned by exception handlers."""

    code: str = Field(..., description="Machine-readable error code.")
    message: str = Field(..., description="Human-readable error summary.")
    details: Any | None = Field(default=None, description="Optional structured error details.")
    request_id: str | None = Field(default=None, description="Correlation request identifier.")
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC timestamp when the error occurred.",
    )


class ErrorResponse(BaseModel):
    """Top-level error response envelope."""

    error: ErrorDetail