"""FastAPI application entry point for the NetChaos backend."""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.router import api_router
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, get_logger, reset_request_id, set_request_id
from app.db.session import DatabaseManager
from app.services.experiment_service import ExperimentService
from app.services.health_service import HealthService

logger = get_logger(__name__)


class RequestContextMiddleware:
    """ASGI middleware that binds a correlation ID and emits structured request logs."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = MutableHeaders(scope=scope)
        request_id = headers.get("x-request-id") or uuid.uuid4().hex
        state = scope.setdefault("state", {})
        state["request_id"] = request_id

        token = set_request_id(request_id)
        start = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                response_headers = MutableHeaders(scope=message)
                response_headers["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            client = scope.get("client")
            client_ip = client[0] if client else None
            logger.info(
                "HTTP request completed",
                extra={
                    "method": scope.get("method"),
                    "path": scope.get("path"),
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                    "client_ip": client_ip,
                },
            )
            reset_request_id(token)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage startup and shutdown lifecycle events."""
    settings: Settings = app.state.settings
    logger.info(
        "NetChaos backend starting",
        extra={
            "service": settings.app_name,
            "version": settings.app_version,
            "environment": settings.environment.value,
            "api_prefix": settings.api_v1_prefix,
        },
    )
    try:
        yield
    finally:
        db_manager: DatabaseManager | None = getattr(app.state, "db", None)
        if db_manager is not None:
            db_manager.dispose()
        logger.info(
            "NetChaos backend shutting down",
            extra={
                "service": settings.app_name,
                "version": settings.app_version,
            },
        )


def create_app(
    settings: Settings | None = None,
    *,
    db_manager: DatabaseManager | None = None,
) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    resolved_settings = settings or get_settings()
    configure_logging(
        log_level=resolved_settings.log_level,
        log_format=resolved_settings.log_format,
    )

    started_at = datetime.now(timezone.utc)
    app = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        debug=resolved_settings.debug,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url=f"{resolved_settings.api_v1_prefix}/openapi.json",
    )

    app.state.settings = resolved_settings
    app.state.started_at = started_at
    app.state.db = db_manager or DatabaseManager(resolved_settings)
    app.state.health_service = HealthService(resolved_settings, started_at=started_at)
    app.state.experiment_service = ExperimentService(resolved_settings)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=resolved_settings.cors_allow_credentials,
        allow_methods=resolved_settings.cors_allow_methods,
        allow_headers=resolved_settings.cors_allow_headers,
    )
    app.add_middleware(RequestContextMiddleware)

    register_exception_handlers(app)
    app.include_router(api_router, prefix=resolved_settings.api_v1_prefix)

    return app


app = create_app()
