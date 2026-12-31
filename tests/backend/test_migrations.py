"""Integration tests for Alembic migrations and PostgreSQL DDL generation."""

from __future__ import annotations

import io
import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"


def _make_alembic_config(db_url: str, *, stdout: io.StringIO | None = None) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"), stdout=stdout)
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_alembic_upgrade_and_downgrade_roundtrip(tmp_path: Path) -> None:
    """Migration 0001 should upgrade, expose expected schema, downgrade, and re-upgrade cleanly."""
    env_pg_url = os.getenv("NETCHAOS_TEST_DATABASE_URL")
    db_url = env_pg_url or f"sqlite:///{tmp_path / 'migration_test.db'}"
    cfg = _make_alembic_config(db_url)

    command.upgrade(cfg, "head")

    engine = create_engine(db_url)
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert "experiments" in tables
        assert "experiment_logs" in tables

        exp_columns = {col["name"] for col in inspector.get_columns("experiments")}
        assert {
            "id",
            "name",
            "description",
            "target_environment",
            "target_service",
            "target_namespace",
            "experiment_type",
            "parameters",
            "duration_seconds",
            "start_time",
            "end_time",
            "status",
            "baseline_metrics_ref",
            "result_ref",
            "cancellation_requested",
            "cancellation_reason",
            "version",
            "created_at",
            "updated_at",
        }.issubset(exp_columns)

        log_columns = {col["name"] for col in inspector.get_columns("experiment_logs")}
        assert {
            "id",
            "experiment_id",
            "timestamp",
            "level",
            "source",
            "message",
            "metadata",
        }.issubset(log_columns)

        fks = inspector.get_foreign_keys("experiment_logs")
        assert len(fks) == 1
        assert fks[0]["referred_table"] == "experiments"
    finally:
        engine.dispose()

    command.downgrade(cfg, "base")

    engine = create_engine(db_url)
    try:
        tables_after_downgrade = set(inspect(engine).get_table_names())
        assert "experiments" not in tables_after_downgrade
        assert "experiment_logs" not in tables_after_downgrade
    finally:
        engine.dispose()

    command.upgrade(cfg, "head")


def test_alembic_postgresql_offline_sql_renders_native_types(capsys) -> None:
    """Offline PostgreSQL DDL should emit UUID, JSONB, TIMESTAMPTZ, and CHECK constraints."""
    cfg = _make_alembic_config(
        "postgresql+psycopg://netchaos:netchaos@localhost:5432/netchaos",
    )
    command.upgrade(cfg, "head", sql=True)

    sql_output = capsys.readouterr().out
    assert "CREATE TABLE experiments" in sql_output
    assert "CREATE TABLE experiment_logs" in sql_output
    assert "JSONB" in sql_output
    assert "UUID" in sql_output
    assert "TIMESTAMP WITH TIME ZONE" in sql_output
    assert "ON DELETE CASCADE" in sql_output
    assert "ck_experiments_experiment_type_valid" in sql_output
    assert "ck_experiments_status_valid" in sql_output
