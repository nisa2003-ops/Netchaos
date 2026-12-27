"""Database engine, session factory, and lifecycle management."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

from fastapi import Request
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.logging import get_logger
from app.schemas.health import ReadinessCheck

logger = get_logger(__name__)


def _is_sqlite(url: str) -> bool:
    return url.startswith("sqlite")


def create_db_engine(settings: Settings) -> Engine:
    """Create a configured SQLAlchemy engine without connecting eagerly."""
    url = settings.database_url
    kwargs: dict[str, Any] = {
        "echo": settings.database_echo,
        "future": True,
    }

    if _is_sqlite(url):
        kwargs["connect_args"] = {"check_same_thread": False}
        if url in ("sqlite://", "sqlite:///:memory:"):
            kwargs["poolclass"] = StaticPool
    else:
        kwargs["pool_pre_ping"] = True
        kwargs["pool_size"] = settings.database_pool_size
        kwargs["max_overflow"] = settings.database_max_overflow

    engine = create_engine(url, **kwargs)

    if _is_sqlite(url):

        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a sessionmaker bound to the given engine."""
    return sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )


class DatabaseManager:
    """Owns the SQLAlchemy engine and session factory for the application."""

    def __init__(self, settings: Settings, *, engine: Engine | None = None) -> None:
        self._settings = settings
        self.engine = engine or create_db_engine(settings)
        self.session_factory = create_session_factory(self.engine)

    def get_session(self) -> Generator[Session, None, None]:
        """Yield a database session and ensure it is closed cleanly."""
        session = self.session_factory()
        try:
            yield session
        finally:
            session.close()

    def check_readiness(self) -> ReadinessCheck:
        """Execute a lightweight query to confirm database connectivity."""
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return ReadinessCheck(status="ready", detail="Database connection healthy.")
        except Exception as exc:
            logger.warning(
                "Database readiness check failed",
                extra={"error": str(exc)},
            )
            return ReadinessCheck(status="not_ready", detail="Database is unreachable.")

    def dispose(self) -> None:
        """Dispose pooled database connections."""
        self.engine.dispose()


def get_db_session(request: Request) -> Generator[Session, None, None]:
    """FastAPI dependency yielding a SQLAlchemy session from app.state.db."""
    db_manager: DatabaseManager = request.app.state.db
    yield from db_manager.get_session()
