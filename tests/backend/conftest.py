"""Shared pytest fixtures for NetChaos backend unit tests."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import Environment, LogFormat, Settings, get_settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import DatabaseManager  # noqa: E402
from app.main import create_app  # noqa: E402
import app.models  # noqa: E402, F401


@pytest.fixture(autouse=True)
def clear_settings_cache() -> Iterator[None]:
    """Ensure cached settings do not leak between tests."""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def test_settings() -> Settings:
    """Provide isolated test settings using an in-memory database."""
    return Settings(
        _env_file=None,
        environment=Environment.TEST,
        log_level="INFO",
        log_format=LogFormat.JSON,
        cors_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        database_url="sqlite:///:memory:",
    )


@pytest.fixture
def test_db(test_settings: Settings) -> Iterator[DatabaseManager]:
    """Provide an isolated DatabaseManager initialized with the ORM schema."""
    db_manager = DatabaseManager(test_settings)
    Base.metadata.create_all(bind=db_manager.engine)
    try:
        yield db_manager
    finally:
        Base.metadata.drop_all(bind=db_manager.engine)
        db_manager.dispose()


@pytest.fixture
def test_app(test_settings: Settings, test_db: DatabaseManager) -> FastAPI:
    """Provide a FastAPI application configured for testing."""
    return create_app(settings=test_settings, db_manager=test_db)


@pytest.fixture
def client(test_app: FastAPI) -> Iterator[TestClient]:
    """Provide a synchronous TestClient with lifespan active."""
    with TestClient(test_app) as test_client:
        yield test_client
