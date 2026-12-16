"""Resilient HTTP client for calling the downstream service with timeouts and retries."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

import httpx

from api.config import ApiSettings
from common.health import ReadinessCheck
from common.logging import get_logger, get_request_id
from common.metrics import ServiceMetrics

logger = get_logger(__name__)


class DownstreamError(Exception):
    """Base exception raised when a downstream service call fails."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        error_code: str,
        attempts: int,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        self.attempts = attempts
        self.details = details or {}


class DownstreamTimeoutError(DownstreamError):
    """Raised when downstream requests time out across all retry attempts."""


class DownstreamUnavailableError(DownstreamError):
    """Raised when the downstream service cannot be reached due to network errors."""


class DownstreamBadGatewayError(DownstreamError):
    """Raised when the downstream service returns 5xx errors after retries."""


class DownstreamClientError(DownstreamError):
    """Raised when the downstream service returns a non-retryable 4xx error."""


@dataclass(frozen=True, slots=True)
class DownstreamCallResult:
    """Successful downstream call result with attempt and timing metadata."""

    data: dict[str, Any]
    attempts: int
    downstream_latency_ms: float
    status_code: int


class DownstreamClient:
    """Async HTTP client wrapping timeout handling, retries, logging, and metrics."""

    def __init__(
        self,
        settings: ApiSettings,
        metrics: ServiceMetrics,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.metrics = metrics
        self._client = httpx.AsyncClient(
            base_url=settings.downstream_base_url.rstrip("/"),
            timeout=httpx.Timeout(
                timeout=settings.downstream_timeout_seconds,
                connect=settings.downstream_connect_timeout_seconds,
            ),
            transport=transport,
        )

    async def aclose(self) -> None:
        """Close underlying HTTP connections."""
        await self._client.aclose()

    def _build_headers(self) -> dict[str, str]:
        request_id = get_request_id()
        if request_id:
            return {"X-Request-ID": request_id}
        return {}

    def _compute_backoff(self, attempt_index: int) -> float:
        """Compute exponential backoff delay before retry attempt (1-based)."""
        if self.settings.downstream_retry_backoff_seconds <= 0:
            return 0.0
        delay = self.settings.downstream_retry_backoff_seconds * (2 ** (attempt_index - 1))
        return min(delay, self.settings.downstream_retry_max_backoff_seconds)

    async def _sleep_before_retry(self, *, operation: str, attempt: int, reason: str) -> None:
        delay = self._compute_backoff(attempt)
        self.metrics.record_downstream_retry(
            target=self.settings.downstream_target_name,
            operation=operation,
            reason=reason,
        )
        logger.warning(
            "Retrying downstream request",
            extra={
                "target": self.settings.downstream_target_name,
                "operation": operation,
                "attempt": attempt,
                "max_attempts": 1 + self.settings.downstream_max_retries,
                "reason": reason,
                "backoff_seconds": round(delay, 4),
            },
        )
        if delay > 0:
            await asyncio.sleep(delay)

    async def request_json(
        self,
        method: str,
        path: str,
        *,
        operation: str,
        json_body: dict[str, Any] | None = None,
    ) -> DownstreamCallResult:
        """Execute an HTTP request against the downstream service with timeout and retry limits."""
        max_attempts = 1 + self.settings.downstream_max_retries
        target = self.settings.downstream_target_name
        overall_start = time.perf_counter()

        for attempt in range(1, max_attempts + 1):
            attempt_start = time.perf_counter()
            try:
                response = await self._client.request(
                    method=method,
                    url=path,
                    json=json_body,
                    headers=self._build_headers(),
                )
                attempt_duration = max(0.0, time.perf_counter() - attempt_start)
                attempt_ms = round(attempt_duration * 1000, 2)

                if 200 <= response.status_code < 300:
                    self.metrics.record_downstream_attempt(
                        target=target,
                        operation=operation,
                        status_code=str(response.status_code),
                        outcome="success",
                        duration_seconds=attempt_duration,
                    )
                    total_ms = round((time.perf_counter() - overall_start) * 1000, 2)
                    logger.info(
                        "Downstream request succeeded",
                        extra={
                            "target": target,
                            "operation": operation,
                            "attempt": attempt,
                            "max_attempts": max_attempts,
                            "downstream_status": response.status_code,
                            "downstream_duration_ms": attempt_ms,
                            "total_downstream_duration_ms": total_ms,
                        },
                    )
                    return DownstreamCallResult(
                        data=response.json(),
                        attempts=attempt,
                        downstream_latency_ms=total_ms,
                        status_code=response.status_code,
                    )

                if 400 <= response.status_code < 500:
                    self.metrics.record_downstream_attempt(
                        target=target,
                        operation=operation,
                        status_code=str(response.status_code),
                        outcome="client_error",
                        duration_seconds=attempt_duration,
                    )
                    raise DownstreamClientError(
                        f"Downstream rejected request with status {response.status_code}",
                        status_code=response.status_code,
                        error_code="downstream_client_error",
                        attempts=attempt,
                        details={"downstream_status": response.status_code, "operation": operation},
                    )

                # 5xx or unexpected non-2xx/4xx response
                self.metrics.record_downstream_attempt(
                    target=target,
                    operation=operation,
                    status_code=str(response.status_code),
                    outcome="http_error",
                    duration_seconds=attempt_duration,
                )
                is_retryable = response.status_code in self.settings.downstream_retry_status_codes
                if is_retryable and attempt < max_attempts:
                    await self._sleep_before_retry(
                        operation=operation,
                        attempt=attempt,
                        reason=f"http_{response.status_code}",
                    )
                    continue

                raise DownstreamBadGatewayError(
                    f"Downstream returned error status {response.status_code} after {attempt} attempt(s)",
                    status_code=502,
                    error_code="downstream_bad_response",
                    attempts=attempt,
                    details={"downstream_status": response.status_code, "operation": operation},
                )

            except httpx.TimeoutException as exc:
                attempt_duration = max(0.0, time.perf_counter() - attempt_start)
                self.metrics.record_downstream_timeout(target=target, operation=operation)
                self.metrics.record_downstream_attempt(
                    target=target,
                    operation=operation,
                    status_code="timeout",
                    outcome="timeout",
                    duration_seconds=attempt_duration,
                )
                logger.warning(
                    "Downstream request timed out",
                    extra={
                        "target": target,
                        "operation": operation,
                        "attempt": attempt,
                        "max_attempts": max_attempts,
                        "timeout_seconds": self.settings.downstream_timeout_seconds,
                        "error": str(exc),
                    },
                )
                if attempt < max_attempts:
                    await self._sleep_before_retry(
                        operation=operation,
                        attempt=attempt,
                        reason="timeout",
                    )
                    continue
                raise DownstreamTimeoutError(
                    f"Downstream request timed out after {attempt} attempt(s)",
                    status_code=504,
                    error_code="downstream_timeout",
                    attempts=attempt,
                    details={
                        "timeout_seconds": self.settings.downstream_timeout_seconds,
                        "operation": operation,
                    },
                ) from exc

            except httpx.RequestError as exc:
                attempt_duration = max(0.0, time.perf_counter() - attempt_start)
                self.metrics.record_downstream_attempt(
                    target=target,
                    operation=operation,
                    status_code="network_error",
                    outcome="network_error",
                    duration_seconds=attempt_duration,
                )
                logger.warning(
                    "Downstream network request failed",
                    extra={
                        "target": target,
                        "operation": operation,
                        "attempt": attempt,
                        "max_attempts": max_attempts,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                    },
                )
                if attempt < max_attempts:
                    await self._sleep_before_retry(
                        operation=operation,
                        attempt=attempt,
                        reason="network_error",
                    )
                    continue
                raise DownstreamUnavailableError(
                    f"Downstream service unavailable after {attempt} attempt(s)",
                    status_code=502,
                    error_code="downstream_unavailable",
                    attempts=attempt,
                    details={"error_type": type(exc).__name__, "operation": operation},
                ) from exc

        raise DownstreamUnavailableError(
            "Downstream call failed after exhausting retry attempts",
            status_code=502,
            error_code="downstream_unavailable",
            attempts=max_attempts,
        )

    async def check_readiness(self) -> ReadinessCheck:
        """Probe downstream /ready endpoint without retries."""
        start = time.perf_counter()
        try:
            response = await self._client.get(
                "/ready",
                headers=self._build_headers(),
                timeout=self.settings.downstream_readiness_timeout_seconds,
            )
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            if response.status_code == 200:
                payload = response.json()
                if payload.get("status") == "ready":
                    return ReadinessCheck(status="ready", latency_ms=latency_ms)
            return ReadinessCheck(
                status="not_ready",
                detail=f"Downstream returned HTTP {response.status_code}",
                latency_ms=latency_ms,
            )
        except Exception as exc:
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            return ReadinessCheck(
                status="not_ready",
                detail=f"Downstream probe failed: {type(exc).__name__}",
                latency_ms=latency_ms,
            )
