"""Experiment management CRUD, lifecycle, cancellation, and log API routes."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.db.session import get_db_session
from app.lifecycle.states import ExperimentStatus, ExperimentType, LogLevel, TargetEnvironment
from app.schemas.experiment import (
    ExperimentCancelRequest,
    ExperimentCreateRequest,
    ExperimentDetailResponse,
    ExperimentListResponse,
    ExperimentLogCreateRequest,
    ExperimentLogListResponse,
    ExperimentLogResponse,
    ExperimentResponse,
    ExperimentStatusTransitionRequest,
    ExperimentUpdateRequest,
)
from app.services.experiment_service import ExperimentService

router = APIRouter(prefix="/experiments", tags=["experiments"])


def _get_experiment_service(request: Request) -> ExperimentService:
    return request.app.state.experiment_service


@router.post(
    "",
    response_model=ExperimentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an experiment",
    description=(
        "Creates and validates a new chaos experiment definition in PostgreSQL. "
        "Does not execute network fault injection."
    ),
)
def create_experiment(
    payload: ExperimentCreateRequest,
    request: Request,
    session: Session = Depends(get_db_session),
) -> ExperimentResponse:
    """Handle POST /api/v1/experiments."""
    service = _get_experiment_service(request)
    experiment = service.create_experiment(session, payload)
    return ExperimentResponse.model_validate(experiment)


@router.get(
    "",
    response_model=ExperimentListResponse,
    status_code=status.HTTP_200_OK,
    summary="List experiments",
    description="Returns paginated experiment history with optional filtering.",
)
def list_experiments(
    request: Request,
    status_filter: ExperimentStatus | None = Query(default=None, alias="status"),
    target_environment: TargetEnvironment | None = Query(default=None),
    target_service: str | None = Query(default=None, max_length=63),
    experiment_type: ExperimentType | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    session: Session = Depends(get_db_session),
) -> ExperimentListResponse:
    """Handle GET /api/v1/experiments."""
    service = _get_experiment_service(request)
    items, total = service.list_experiments(
        session,
        status=status_filter,
        target_environment=target_environment,
        target_service=target_service,
        experiment_type=experiment_type,
        search=search,
        limit=limit,
        offset=offset,
        sort_order=sort_order,
    )
    return ExperimentListResponse(
        items=[ExperimentResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{experiment_id}",
    response_model=ExperimentDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Get experiment details",
    description="Returns full experiment configuration, lifecycle state, and execution logs.",
)
def get_experiment(
    experiment_id: uuid.UUID,
    request: Request,
    session: Session = Depends(get_db_session),
) -> ExperimentDetailResponse:
    """Handle GET /api/v1/experiments/{experiment_id}."""
    service = _get_experiment_service(request)
    experiment = service.get_experiment(session, experiment_id, load_logs=True)
    return ExperimentDetailResponse.model_validate(experiment)


@router.patch(
    "/{experiment_id}",
    response_model=ExperimentResponse,
    status_code=status.HTTP_200_OK,
    summary="Update an experiment",
    description=(
        "Partially updates an experiment. Structural fields are editable only in "
        "'draft' or 'pending' status; metric/result references may be updated anytime."
    ),
)
def update_experiment(
    experiment_id: uuid.UUID,
    payload: ExperimentUpdateRequest,
    request: Request,
    session: Session = Depends(get_db_session),
) -> ExperimentResponse:
    """Handle PATCH /api/v1/experiments/{experiment_id}."""
    service = _get_experiment_service(request)
    experiment = service.update_experiment(session, experiment_id, payload)
    return ExperimentResponse.model_validate(experiment)


@router.delete(
    "/{experiment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an experiment",
    description=(
        "Deletes an experiment in 'draft', 'cancelled', 'completed', or 'failed' status. "
        "Active or pending experiments must be cancelled first."
    ),
)
def delete_experiment(
    experiment_id: uuid.UUID,
    request: Request,
    session: Session = Depends(get_db_session),
) -> Response:
    """Handle DELETE /api/v1/experiments/{experiment_id}."""
    service = _get_experiment_service(request)
    service.delete_experiment(session, experiment_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{experiment_id}/cancel",
    response_model=ExperimentDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Safely cancel an experiment",
    description=(
        "Transitions draft/pending experiments directly to 'cancelled'. "
        "Running experiments enter 'cancelling' for graceful cleanup confirmation. "
        "Repeated cancellation requests while 'cancelling' are idempotent."
    ),
)
def cancel_experiment(
    experiment_id: uuid.UUID,
    request: Request,
    payload: ExperimentCancelRequest | None = None,
    session: Session = Depends(get_db_session),
) -> ExperimentDetailResponse:
    """Handle POST /api/v1/experiments/{experiment_id}/cancel."""
    service = _get_experiment_service(request)
    experiment = service.cancel_experiment(session, experiment_id, payload)
    return ExperimentDetailResponse.model_validate(experiment)


@router.post(
    "/{experiment_id}/status",
    response_model=ExperimentDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Transition experiment lifecycle status",
    description=(
        "Transitions an experiment along an allowed lifecycle state transition. "
        "No actual network fault injection is performed."
    ),
)
def transition_experiment_status(
    experiment_id: uuid.UUID,
    payload: ExperimentStatusTransitionRequest,
    request: Request,
    session: Session = Depends(get_db_session),
) -> ExperimentDetailResponse:
    """Handle POST /api/v1/experiments/{experiment_id}/status."""
    service = _get_experiment_service(request)
    experiment = service.transition_status(session, experiment_id, payload)
    return ExperimentDetailResponse.model_validate(experiment)


@router.get(
    "/{experiment_id}/logs",
    response_model=ExperimentLogListResponse,
    status_code=status.HTTP_200_OK,
    summary="List experiment execution logs",
    description="Returns ordered execution and lifecycle audit logs for an experiment.",
)
def list_experiment_logs(
    experiment_id: uuid.UUID,
    request: Request,
    level: LogLevel | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_db_session),
) -> ExperimentLogListResponse:
    """Handle GET /api/v1/experiments/{experiment_id}/logs."""
    service = _get_experiment_service(request)
    items, total = service.list_logs(
        session,
        experiment_id,
        level=level,
        limit=limit,
        offset=offset,
    )
    return ExperimentLogListResponse(
        items=[ExperimentLogResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/{experiment_id}/logs",
    response_model=ExperimentLogResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Append experiment execution log",
    description="Records a structured execution log entry on an existing experiment.",
)
def append_experiment_log(
    experiment_id: uuid.UUID,
    payload: ExperimentLogCreateRequest,
    request: Request,
    session: Session = Depends(get_db_session),
) -> ExperimentLogResponse:
    """Handle POST /api/v1/experiments/{experiment_id}/logs."""
    service = _get_experiment_service(request)
    entry = service.add_log(session, experiment_id, payload)
    return ExperimentLogResponse.model_validate(entry)
