"""FastAPI application for the sample downstream service."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from prometheus_client import CollectorRegistry
from pydantic import BaseModel, Field

from common.health import HealthResponse, ReadinessCheck, ReadinessResponse, build_health_response
from common.logging import configure_logging, get_logger, get_request_id
from common.metrics import ServiceMetrics
from common.middleware import RequestObservabilityMiddleware
from downstream.config import DownstreamSettings, get_settings

logger = get_logger(__name__)

_CATALOG: dict[str, dict[str, object]] = {
    "item-1": {"name": "Network Interface Card", "available_quantity": 120, "unit_price": 89.5, "warehouse": "us-east-1a"},
    "item-2": {"name": "Managed Gigabit Switch", "available_quantity": 45, "unit_price": 249.0, "warehouse": "us-east-1b"},
    "item-3": {"name": "Fiber Patch Cable 5m", "available_quantity": 500, "unit_price": 14.99, "warehouse": "eu-west-1a"},
}


class InventoryResponse(BaseModel):
    """Inventory lookup response from the downstream service."""

    item_id: str
    name: str
    available_quantity: int
    unit_price: float
    warehouse: str
    processed_at: datetime
    request_id: str | None = None


class FulfillRequest(BaseModel):
    """Order fulfillment request payload."""

    order_id: str = Field(..., min_length=1, max_length=128)
    item_id: str = Field(..., min_length=1, max_length=128)
    quantity: int = Field(default=1, ge=1, le=1000)


class FulfillResponse(BaseModel):
    """Order fulfillment response payload."""

    fulfillment_id: str
    order_id: str
    item_id: str
    quantity: int
    status: str = "reserved"
    processed_at: datetime
    request_id: str | None = None


def _synthesize_item(item_id: str) -> dict[str, object]:
    """Generate deterministic inventory data for arbitrary item IDs."""
    digest = hashlib.sha256(item_id.encode("utf-8")).digest()
    return {
        "name": f"Catalog Item {item_id}",
        "available_quantity": 10 + (digest[0] % 200),
        "unit_price": round(5.0 + (digest[1] % 150) + (digest[2] % 99) / 100.0, 2),
        "warehouse": "us-east-1a" if digest[3] % 2 == 0 else "eu-west-1a",
    }


def create_app(
    settings: DownstreamSettings | None = None,
    registry: CollectorRegistry | None = None,
) -> FastAPI:
    """Create and configure the downstream FastAPI application."""
    resolved = settings or get_settings()
    configure_logging(
        service_name=resolved.service_name,
        log_level=resolved.log_level,
        log_format=resolved.log_format,
    )

    started_at = datetime.now(timezone.utc)
    metrics = ServiceMetrics(service_name=resolved.service_name, registry=registry)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "Downstream service starting",
            extra={
                "version": resolved.service_version,
                "processing_delay_ms": resolved.processing_delay_ms,
            },
        )
        try:
            yield
        finally:
            logger.info("Downstream service shutting down")

    app = FastAPI(
        title="NetChaos Sample Downstream Service",
        version=resolved.service_version,
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.state.started_at = started_at
    app.state.metrics = metrics

    app.add_middleware(
        RequestObservabilityMiddleware,
        service_name=resolved.service_name,
        metrics=metrics,
        logger=logger,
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

    @app.get("/ready", response_model=ReadinessResponse, status_code=status.HTTP_200_OK)
    async def ready() -> ReadinessResponse:
        return ReadinessResponse(
            status="ready",
            service=resolved.service_name,
            version=resolved.service_version,
            timestamp=datetime.now(timezone.utc),
            checks={"runtime": ReadinessCheck(status="ready")},
        )

    @app.get("/metrics")
    async def prometheus_metrics() -> Response:
        payload, content_type = metrics.render()
        return Response(content=payload, media_type=content_type)

    @app.get("/api/v1/inventory/{item_id}", response_model=InventoryResponse)
    async def get_inventory(item_id: str) -> InventoryResponse:
        if item_id in {"missing", "unknown"}:
            raise HTTPException(status_code=404, detail=f"Item '{item_id}' not found")

        if resolved.processing_delay_ms > 0:
            await asyncio.sleep(resolved.processing_delay_ms / 1000.0)

        item = _CATALOG.get(item_id) or _synthesize_item(item_id)
        return InventoryResponse(
            item_id=item_id,
            name=str(item["name"]),
            available_quantity=int(item["available_quantity"]),
            unit_price=float(item["unit_price"]),
            warehouse=str(item["warehouse"]),
            processed_at=datetime.now(timezone.utc),
            request_id=get_request_id(),
        )

    @app.post("/api/v1/fulfill", response_model=FulfillResponse, status_code=status.HTTP_201_CREATED)
    async def fulfill_order(payload: FulfillRequest) -> FulfillResponse:
        if payload.item_id in {"missing", "unknown"}:
            raise HTTPException(status_code=404, detail=f"Item '{payload.item_id}' not found")

        if resolved.processing_delay_ms > 0:
            await asyncio.sleep(resolved.processing_delay_ms / 1000.0)

        return FulfillResponse(
            fulfillment_id=f"ful-{uuid.uuid4().hex[:12]}",
            order_id=payload.order_id,
            item_id=payload.item_id,
            quantity=payload.quantity,
            status="reserved",
            processed_at=datetime.now(timezone.utc),
            request_id=get_request_id(),
        )

    return app


app = create_app()
