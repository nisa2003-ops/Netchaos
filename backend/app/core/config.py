"""Application configuration loaded from environment variables."""

from __future__ import annotations

import json
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT_DIR = BACKEND_DIR.parent

VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


class Environment(str, Enum):
    """Supported runtime environments."""

    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"
    TEST = "test"


class LogFormat(str, Enum):
    """Supported structured log output formats."""

    JSON = "json"
    TEXT = "text"


def _parse_string_list(value: Any, field_name: str) -> list[str]:
    """Parse list values from Python lists, JSON arrays, or comma-separated strings."""
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON list for {field_name}: {exc}") from exc
            if not isinstance(parsed, list):
                raise ValueError(f"{field_name} JSON value must be a list of strings")
            return [str(item).strip() for item in parsed if str(item).strip()]
        return [item.strip() for item in raw.split(",") if item.strip()]
    raise ValueError(f"Unsupported value type for {field_name}: {type(value).__name__}")


class Settings(BaseSettings):
    """Centralized backend configuration driven by environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="NETCHAOS_",
        env_file=(str(REPO_ROOT_DIR / ".env"), str(BACKEND_DIR / ".env"), ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "NetChaos"
    app_version: str = "0.1.0"
    environment: Environment = Environment.DEVELOPMENT
    debug: bool = False
    api_v1_prefix: str = "/api/v1"

    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)

    log_level: str = "INFO"
    log_format: LogFormat = LogFormat.JSON

    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:3000",
        ]
    )
    cors_allow_credentials: bool = True
    cors_allow_methods: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["*"])
    cors_allow_headers: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["*"])

    database_url: str = Field(
        default="postgresql+psycopg://netchaos:netchaos@localhost:5432/netchaos",
        description="SQLAlchemy database URL (PostgreSQL in production/development).",
    )
    database_pool_size: int = Field(default=5, ge=1, le=50)
    database_max_overflow: int = Field(default=10, ge=0, le=100)
    database_echo: bool = False

    experiment_min_duration_seconds: int = Field(default=5, ge=1, le=3600)
    experiment_max_duration_seconds: int = Field(default=3600, ge=5, le=86400)
    allowed_docker_targets: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "api-service",
            "downstream-service",
            "sample-backend-api",
            "sample-downstream-service",
            "netchaos-sample-api",
            "netchaos-sample-downstream",
        ]
    )
    allowed_k8s_namespaces: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["default", "netchaos", "netchaos-sample"]
    )
    allowed_k8s_targets: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "api-service",
            "downstream-service",
            "sample-backend-api",
            "sample-downstream-service",
        ]
    )

    @field_validator("api_v1_prefix")
    @classmethod
    def normalize_api_prefix(cls, value: str) -> str:
        """Ensure API prefix begins with '/' and has no trailing '/'."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("api_v1_prefix must not be empty")
        if not cleaned.startswith("/"):
            cleaned = f"/{cleaned}"
        return cleaned.rstrip("/") or "/"

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        """Validate and normalize standard Python logging levels."""
        normalized = value.strip().upper()
        if normalized not in VALID_LOG_LEVELS:
            allowed = ", ".join(sorted(VALID_LOG_LEVELS))
            raise ValueError(f"Invalid log_level '{value}'. Expected one of: {allowed}")
        return normalized

    @field_validator(
        "cors_origins",
        "cors_allow_methods",
        "cors_allow_headers",
        "allowed_docker_targets",
        "allowed_k8s_namespaces",
        "allowed_k8s_targets",
        mode="before",
    )
    @classmethod
    def parse_list_setting(cls, value: Any, info: Any) -> list[str]:
        """Support both JSON lists and comma-separated values for list settings."""
        return _parse_string_list(value, info.field_name)

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        """Ensure database_url is non-empty."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("database_url must not be empty")
        return cleaned

    @model_validator(mode="after")
    def validate_duration_bounds(self) -> Settings:
        """Ensure maximum experiment duration is >= minimum experiment duration."""
        if self.experiment_max_duration_seconds < self.experiment_min_duration_seconds:
            raise ValueError(
                "experiment_max_duration_seconds must be greater than or equal to "
                "experiment_min_duration_seconds"
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
