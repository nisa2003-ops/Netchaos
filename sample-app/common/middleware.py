"""ASGI middleware for correlation IDs, structured request logs, and Prometheus metrics."""

from __future__ import annotations

import logging
import time
import uuid

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from common.logging import reset_request_id, set_request_id
from common.metrics import ServiceMetrics


def _resolve_route_label(scope: Scope) -> str:
    """Return the matched route template path to avoid high-cardinality metric labels."""
    route = scope.get("route")
    route_path = getattr(route, "path", None)
    if isinstance(route_path, str) and route_path:
        return route_path
    return str(scope.get("path") or "/")


class RequestObservabilityMiddleware:
    """Middleware that binds X-Request-ID, records Prometheus metrics, and logs requests."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        service_name: str,
        metrics: ServiceMetrics,
        logger: logging.Logger,
    ) -> None:
        self.app = app
        self.service_name = service_name
        self.metrics = metrics
        self.logger = logger

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = MutableHeaders(scope=scope)
        request_id = headers.get("x-request-id") or uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id

        method = str(scope.get("method") or "GET").upper()
        raw_path = str(scope.get("path") or "/")

        in_progress_gauge = self.metrics.http_requests_in_progress.labels(
            service=self.service_name,
            method=method,
        )
        in_progress_gauge.inc()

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
            duration_seconds = max(0.0, time.perf_counter() - start)
            duration_ms = round(duration_seconds * 1000, 2)
            route_label = _resolve_route_label(scope)

            in_progress_gauge.dec()
            self.metrics.record_http_request(
                method=method,
                path=route_label,
                status_code=status_code,
                duration_seconds=duration_seconds,
            )

            client = scope.get("client")
            client_ip = client[0] if client else None
            self.logger.info(
                "HTTP request completed",
                extra={
                    "method": method,
                    "path": raw_path,
                    "route": route_label,
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                    "client_ip": client_ip,
                },
            )
            reset_request_id(token)