"""Health and readiness API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from app.schemas.health import HealthResponse, ReadinessResponse
from app.services.health_service import HealthService

router = APIRouter(tags=["health"])


def _get_health_service(request: Request) -> HealthService:
    return request.app.state.health_service


@router.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Liveness health check",
    description="Returns basic liveness status and service metadata.",
)
async def get_health(request: Request) -> HealthResponse:
    """Handle GET /api/v1/health."""
    health_service = _get_health_service(request)
    return health_service.get_health()


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    status_code=status.HTTP_200_OK,
    summary="Readiness check",
    description="Evaluates registered subsystem readiness probes.",
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ReadinessResponse,
            "description": "One or more readiness checks failed.",
        }
    },
)
async def get_readiness(request: Request) -> JSONResponse:
    """Handle GET /api/v1/ready."""
    health_service = _get_health_service(request)
    readiness, is_ready = await health_service.check_readiness()
    http_status = status.HTTP_200_OK if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=http_status, content=readiness.model_dump(mode="json"))