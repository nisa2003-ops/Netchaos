"""Configuration settings for the sample backend API service."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class ApiSettings(BaseSettings):
    """Environment-driven settings for the sample backend API service."""

    model_config = SettingsConfigDict(
        env_prefix="API_",
        case_sensitive=False,
        extra="ignore",
    )

    service_name: str = "sample-backend-api"
    service_version: str = "0.1.0"
    host: str = "0.0.0.0"
    port: int = 8081
    log_level: str = "INFO"
    log_format: str = "json"

    downstream_base_url: str = "http://downstream-service:8082"
    downstream_target_name: str = "downstream-service"
    downstream_timeout_seconds: float = Field(default=1.5, gt=0.0, le=60.0)
    downstream_connect_timeout_seconds: float = Field(default=0.5, gt=0.0, le=30.0)
    downstream_readiness_timeout_seconds: float = Field(default=1.0, gt=0.0, le=30.0)

    downstream_max_retries: int = Field(default=2, ge=0, le=10)
    downstream_retry_backoff_seconds: float = Field(default=0.1, ge=0.0, le=10.0)
    downstream_retry_max_backoff_seconds: float = Field(default=1.0, ge=0.0, le=30.0)
    downstream_retry_status_codes: Annotated[tuple[int, ...], NoDecode] = (500, 502, 503, 504)

    @field_validator("downstream_retry_status_codes", mode="before")
    @classmethod
    def _parse_retry_status_codes(cls, value: object) -> tuple[int, ...]:
        if isinstance(value, str):
            parts = [part.strip() for part in value.split(",") if part.strip()]
            return tuple(int(part) for part in parts)
        if isinstance(value, (list, tuple, set)):
            return tuple(int(item) for item in value)
        raise ValueError("downstream_retry_status_codes must be a comma-separated string or sequence of ints")


def get_settings() -> ApiSettings:
    """Load backend API settings from environment variables."""
    return ApiSettings()
