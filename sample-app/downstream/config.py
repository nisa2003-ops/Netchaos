"""Configuration settings for the sample downstream service."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class DownstreamSettings(BaseSettings):
    """Environment-driven settings for the downstream service."""

    model_config = SettingsConfigDict(
        env_prefix="DOWNSTREAM_",
        case_sensitive=False,
        extra="ignore",
    )

    service_name: str = "sample-downstream-service"
    service_version: str = "0.1.0"
    host: str = "0.0.0.0"
    port: int = 8082
    log_level: str = "INFO"
    log_format: str = "json"
    processing_delay_ms: float = Field(default=10.0, ge=0.0, le=30000.0)


def get_settings() -> DownstreamSettings:
    """Load downstream settings from environment variables."""
    return DownstreamSettings()
