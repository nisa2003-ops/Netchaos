"""Unit tests for environment-based configuration management."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Environment, LogFormat, Settings


def test_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings should provide sensible local defaults when no env vars are set."""
    for key in (
        "NETCHAOS_APP_NAME",
        "NETCHAOS_APP_VERSION",
        "NETCHAOS_ENVIRONMENT",
        "NETCHAOS_LOG_LEVEL",
        "NETCHAOS_LOG_FORMAT",
        "NETCHAOS_CORS_ORIGINS",
    ):
        monkeypatch.delenv(key, raising=False)

    settings = Settings(_env_file=None)
    assert settings.app_name == "NetChaos"
    assert settings.app_version == "0.1.0"
    assert settings.environment == Environment.DEVELOPMENT
    assert settings.api_v1_prefix == "/api/v1"
    assert settings.log_level == "INFO"
    assert settings.log_format == LogFormat.JSON
    assert "http://localhost:5173" in settings.cors_origins


def test_settings_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """Environment variables with NETCHAOS_ prefix should override defaults."""
    monkeypatch.setenv("NETCHAOS_APP_NAME", "NetChaos-Test")
    monkeypatch.setenv("NETCHAOS_ENVIRONMENT", "staging")
    monkeypatch.setenv("NETCHAOS_PORT", "9001")
    monkeypatch.setenv("NETCHAOS_LOG_LEVEL", "debug")
    monkeypatch.setenv("NETCHAOS_LOG_FORMAT", "text")
    monkeypatch.setenv("NETCHAOS_API_V1_PREFIX", "api/v1/")

    settings = Settings(_env_file=None)
    assert settings.app_name == "NetChaos-Test"
    assert settings.environment == Environment.STAGING
    assert settings.port == 9001
    assert settings.log_level == "DEBUG"
    assert settings.log_format == LogFormat.TEXT
    assert settings.api_v1_prefix == "/api/v1"


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        (
            '["http://localhost:5173", "http://localhost:3000"]',
            ["http://localhost:5173", "http://localhost:3000"],
        ),
        (
            "http://localhost:5173, http://127.0.0.1:5173",
            ["http://localhost:5173", "http://127.0.0.1:5173"],
        ),
    ],
)
def test_cors_origins_parsing(
    monkeypatch: pytest.MonkeyPatch,
    raw_value: str,
    expected: list[str],
) -> None:
    """CORS origins should accept both JSON arrays and comma-separated strings."""
    monkeypatch.setenv("NETCHAOS_CORS_ORIGINS", raw_value)
    settings = Settings(_env_file=None)
    assert settings.cors_origins == expected


def test_invalid_log_level_raises() -> None:
    """Invalid logging levels should fail validation."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, log_level="VERBOSE")


def test_invalid_port_raises() -> None:
    """Out-of-range TCP ports should fail validation."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, port=70000)


def test_invalid_experiment_duration_bounds_raises() -> None:
    """Maximum experiment duration must be >= minimum experiment duration."""
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            experiment_min_duration_seconds=120,
            experiment_max_duration_seconds=60,
        )


def test_target_allowlists_parse_comma_separated(monkeypatch: pytest.MonkeyPatch) -> None:
    """Allowlist settings should parse comma-separated strings cleanly."""
    monkeypatch.setenv("NETCHAOS_ALLOWED_DOCKER_TARGETS", "svc-a, svc-b")
    settings = Settings(_env_file=None)
    assert settings.allowed_docker_targets == ["svc-a", "svc-b"]
