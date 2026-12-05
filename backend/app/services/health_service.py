"""Health and readiness evaluation service."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from app.core.config import Settings
from app.core.logging import get_logger
from app.schemas.health import HealthResponse, ReadinessCheck, ReadinessResponse

logger = get_logger(__name__)

ReadinessProbe = Callable[[], ReadinessCheck | Awaitable[ReadinessCheck]]


class HealthService:
    """Computes liveness and readiness statuses for the backend service."""

    def __init__(
        self,
        settings: Settings,
        *,
        started_at: datetime | None = None,
        probes: dict[str, ReadinessProbe] | None = None,
    ) -> None:
        self._settings = settings
        self._started_at = started_at or datetime.now(timezone.utc)
        self._probes: dict[str, ReadinessProbe] = (
            dict(probes)
            if probes is not None
            else {
                "configuration": self._check_configuration,
                "runtime": self._check_runtime,
            }
        )

    def _check_configuration(self) -> ReadinessCheck:
        if not self._settings.app_name or not self._settings.api_v1_prefix:
            return ReadinessCheck(status="not_ready", detail="Missing required core configuration.")
        return ReadinessCheck(
            status="ready",
            detail=f"Environment '{self._settings.environment.value}' configured.",
        )

    def _check_runtime(self) -> ReadinessCheck:
        return ReadinessCheck(status="ready", detail="FastAPI application initialized.")

    def register_probe(self, name: str, probe: ReadinessProbe) -> None:
        """Register or replace a named readiness probe."""
        self._probes[name] = probe

    def get_health(self) -> HealthResponse:
        """Return liveness status and basic service metadata."""
        now = datetime.now(timezone.utc)
        uptime_seconds = max(0.0, (now - self._started_at).total_seconds())
        return HealthResponse(
            status="ok",
            service=self._settings.app_name,
            version=self._settings.app_version,
            environment=self._settings.environment,
            timestamp=now,
            uptime_seconds=round(uptime_seconds, 3),
        )

    async def check_readiness(self) -> tuple[ReadinessResponse, bool]:
        """Execute all registered readiness probes and aggregate their results."""
        checks: dict[str, ReadinessCheck] = {}
        all_ready = True

        for name, probe in self._probes.items():
            try:
                result = probe()
                if inspect.isawaitable(result):
                    result = await result
            except Exception as exc:
                logger.exception(
                    "Readiness probe failed with exception",
                    exc_info=exc,
                    extra={"probe": name},
                )
                result = ReadinessCheck(status="not_ready", detail="Probe raised an error.")

            checks[name] = result
            if result.status != "ready":
                all_ready = False

        overall_status = "ready" if all_ready else "not_ready"
        response = ReadinessResponse(
            status=overall_status,
            service=self._settings.app_name,
            version=self._settings.app_version,
            timestamp=datetime.now(timezone.utc),
            checks=checks,
        )
        return response, all_ready