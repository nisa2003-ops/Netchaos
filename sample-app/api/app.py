"""FastAPI application for the sample backend API service."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from prometheus_client import CollectorRegistry
from pydantic import BaseModel, Field

from api.client import DownstreamClient, DownstreamError
from api.config import ApiSettings, get_settings
from common.health import HealthResponse, ReadinessCheck, ReadinessResponse, build_health_response
from common.logging import configure_logging, get_logger, get_request_id
from common.metrics import ServiceMetrics
from common.middleware import RequestObservabilityMiddleware

logger = get_logger(__name__)


class OrderLookupResponse(BaseModel):
    """Response from GET /api/v1/orders/{item_id}."""

    order_preview_id: str
    item_id: str
    inventory: dict[str, Any]
    attempts: int
    downstream_latency_ms: float
    request_id: str | None = None


class CreateOrderRequest(BaseModel):
    """Payload for POST /api/v1/orders."""

    item_id: str = Field(..., min_length=1, max_length=128)
    quantity: int = Field(default=1, ge=1, le=1000)


class CreateOrderResponse(BaseModel):
    """Response from POST /api/v1/orders."""

    order_id: str
    status: str = "confirmed"
    fulfillment: dict[str, Any]
    attempts: int
    downstream_latency_ms: float
    request_id: str | None = None


def create_app(
    settings: ApiSettings | None = None,
    registry: CollectorRegistry | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Create and configure the backend API FastAPI application."""
    resolved = settings or get_settings()
    configure_logging(
        service_name=resolved.service_name,
        log_level=resolved.log_level,
        log_format=resolved.log_format,
    )

    started_at = datetime.now(timezone.utc)
    metrics = ServiceMetrics(service_name=resolved.service_name, registry=registry)
    downstream_client = DownstreamClient(
        settings=resolved,
        metrics=metrics,
        transport=transport,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "Backend API service starting",
            extra={
                "version": resolved.service_version,
                "downstream_base_url": resolved.downstream_base_url,
                "downstream_timeout_seconds": resolved.downstream_timeout_seconds,
                "downstream_max_retries": resolved.downstream_max_retries,
            },
        )
        try:
            yield
        finally:
            await downstream_client.aclose()
            logger.info("Backend API service shutting down")

    app = FastAPI(
        title="NetChaos Sample Backend API",
        version=resolved.service_version,
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.state.started_at = started_at
    app.state.metrics = metrics
    app.state.downstream_client = downstream_client

    app.add_middleware(
        RequestObservabilityMiddleware,
        service_name=resolved.service_name,
        metrics=metrics,
        logger=logger,
    )

    @app.exception_handler(DownstreamError)
    async def downstream_error_handler(request: Request, exc: DownstreamError) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None) or get_request_id()
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.error_code,
                    "message": exc.message,
                    "attempts": exc.attempts,
                    "details": exc.details,
                    "request_id": request_id,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            },
        )

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None) or get_request_id()
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": f"http_{exc.status_code}",
                    "message": str(exc.detail),
                    "request_id": request_id,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            },
        )

    @app.get("/health", response_model=HealthResponse, status_code=status.HTTP_200_OK)
    async def health() -> HealthResponse:
        return build_health_response(
            service_name=resolved.service_name,
            version=resolved.service_version,
            started_at=started_at,
        )

    @app.get(
        "/ready",
        response_model=ReadinessResponse,
        status_code=status.HTTP_200_OK,
        responses={
            status.HTTP_503_SERVICE_UNAVAILABLE: {
                "model": ReadinessResponse,
                "description": "Downstream dependency is not ready.",
            }
        },
    )
    async def ready() -> JSONResponse:
        downstream_check = await downstream_client.check_readiness()
        checks = {
            "runtime": ReadinessCheck(status="ready"),
            "downstream": downstream_check,
        }
        is_ready = all(check.status == "ready" for check in checks.values())
        payload = ReadinessResponse(
            status="ready" if is_ready else "not_ready",
            service=resolved.service_name,
            version=resolved.service_version,
            timestamp=datetime.now(timezone.utc),
            checks=checks,
        )
        http_status = status.HTTP_200_OK if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE
        return JSONResponse(status_code=http_status, content=payload.model_dump(mode="json"))

    @app.get("/metrics")
    async def prometheus_metrics() -> Response:
        payload, content_type = metrics.render()
        return Response(content=payload, media_type=content_type)

    @app.get("/api/v1/orders/{item_id}", response_model=OrderLookupResponse)
    async def preview_order(item_id: str) -> OrderLookupResponse:
        """Query the downstream inventory service and return order preview metadata."""
        result = await downstream_client.request_json(
            "GET",
            f"/api/v1/inventory/{item_id}",
            operation="get_inventory",
        )
        return OrderLookupResponse(
            order_preview_id=f"prev-{uuid.uuid4().hex[:10]}",
            item_id=item_id,
            inventory=result.data,
            attempts=result.attempts,
            downstream_latency_ms=result.downstream_latency_ms,
            request_id=get_request_id(),
        )

    @app.post(
        "/api/v1/orders",
        response_model=CreateOrderResponse,
        status_code=status.HTTP_201_CREATED,
    )
    async def create_order(payload: CreateOrderRequest) -> CreateOrderResponse:
        """Create an order by calling the downstream fulfillment endpoint."""
        order_id = f"ord-{uuid.uuid4().hex[:12]}"
        result = await downstream_client.request_json(
            "POST",
            "/api/v1/fulfill",
            operation="fulfill_order",
            json_body={
                "order_id": order_id,
                "item_id": payload.item_id,
                "quantity": payload.quantity,
            },
        )
        return CreateOrderResponse(
            order_id=order_id,
            status="confirmed",
            fulfillment=result.data,
            attempts=result.attempts,
            downstream_latency_ms=result.downstream_latency_ms,
            request_id=get_request_id(),
        )

    return app


app = create_app()
