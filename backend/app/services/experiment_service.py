"""Business logic for experiment CRUD, validation, lifecycle management, and safe cancellation."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError
from sqlalchemy import asc, desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.core.exceptions import (
    AppError,
    ConflictError,
    NotFoundError,
)
from app.core.logging import get_logger
from app.lifecycle.states import (
    DELETABLE_STATUSES,
    EDITABLE_STATUSES,
    TERMINAL_STATUSES,
    ExperimentStatus,
    ExperimentType,
    LogLevel,
    TargetEnvironment,
    assert_transition,
    resolve_cancellation_target,
)
from app.models.experiment import Experiment, ExperimentLog
from app.schemas.experiment import (
    ExperimentCancelRequest,
    ExperimentCreateRequest,
    ExperimentLogCreateRequest,
    ExperimentStatusTransitionRequest,
    ExperimentUpdateRequest,
    validate_experiment_parameters,
)
from app.services.experiment_validator import ExperimentValidator

logger = get_logger(__name__)

_REF_ONLY_FIELDS = frozenset({"baseline_metrics_ref", "result_ref", "expected_version"})


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _validation_app_error(message: str, details: Any | None = None) -> AppError:
    return AppError(
        message,
        status_code=422,
        error_code="validation_error",
        details=details,
    )


class ExperimentService:
    """Coordinates experiment persistence, validation, logging, and lifecycle transitions."""

    def __init__(self, settings: Settings, validator: ExperimentValidator | None = None) -> None:
        self._settings = settings
        self._validator = validator or ExperimentValidator(settings)

    def _get_experiment_or_404(
        self,
        session: Session,
        experiment_id: uuid.UUID,
        *,
        for_update: bool = False,
        load_logs: bool = False,
        populate_existing: bool = False,
    ) -> Experiment:
        stmt = select(Experiment).where(Experiment.id == experiment_id)
        if load_logs:
            stmt = stmt.options(selectinload(Experiment.logs))
        if populate_existing:
            stmt = stmt.execution_options(populate_existing=True)
        if for_update:
            stmt = stmt.with_for_update()

        experiment = session.execute(stmt).scalar_one_or_none()
        if experiment is None:
            raise NotFoundError(
                f"Experiment '{experiment_id}' was not found.",
                details={"experiment_id": str(experiment_id)},
            )
        return experiment

    def _check_version(self, experiment: Experiment, expected_version: int | None) -> None:
        if expected_version is not None and experiment.version != expected_version:
            raise ConflictError(
                "Experiment was modified concurrently. Please reload and retry.",
                error_code="version_conflict",
                details={
                    "experiment_id": str(experiment.id),
                    "expected_version": expected_version,
                    "current_version": experiment.version,
                },
            )

    def _append_log(
        self,
        session: Session,
        experiment: Experiment,
        *,
        message: str,
        level: LogLevel = LogLevel.INFO,
        source: str = "lifecycle",
        metadata: dict[str, Any] | None = None,
    ) -> ExperimentLog:
        entry = ExperimentLog(
            experiment_id=experiment.id,
            level=level.value,
            source=source,
            message=message,
            log_metadata=metadata,
            timestamp=_utc_now(),
        )
        session.add(entry)
        return entry

    def _commit_or_conflict(self, session: Session) -> None:
        try:
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            logger.warning(
                "Database integrity error during experiment persistence",
                extra={"error": str(exc)},
            )
            raise ConflictError(
                "Experiment operation violated a database constraint.",
                error_code="integrity_conflict",
            ) from exc

    def create_experiment(self, session: Session, payload: ExperimentCreateRequest) -> Experiment:
        """Validate, persist, and log creation of a new experiment."""
        self._validator.validate_experiment(
            target_environment=payload.target_environment,
            target_service=payload.target_service,
            target_namespace=payload.target_namespace,
            experiment_type=payload.experiment_type,
            parameters=payload.parameters,
            duration_seconds=payload.duration_seconds,
        )

        now = _utc_now()
        experiment = Experiment(
            name=payload.name,
            description=payload.description,
            target_environment=payload.target_environment.value,
            target_service=payload.target_service,
            target_namespace=payload.target_namespace,
            experiment_type=payload.experiment_type.value,
            parameters=payload.parameters,
            duration_seconds=payload.duration_seconds,
            start_time=payload.start_time,
            end_time=payload.end_time,
            status=payload.status.value,
            baseline_metrics_ref=payload.baseline_metrics_ref,
            result_ref=payload.result_ref,
            cancellation_requested=False,
            cancellation_reason=None,
            version=1,
            created_at=now,
            updated_at=now,
        )
        session.add(experiment)
        session.flush()

        self._append_log(
            session,
            experiment,
            source="api",
            message=(
                f"Experiment created in status '{experiment.status}' "
                f"for {experiment.target_environment}/{experiment.target_service} "
                f"({experiment.experiment_type}). No fault injection executed."
            ),
            metadata={
                "status": experiment.status,
                "experiment_type": experiment.experiment_type,
                "duration_seconds": experiment.duration_seconds,
            },
        )
        self._commit_or_conflict(session)
        session.refresh(experiment)

        logger.info(
            "Experiment created",
            extra={
                "experiment_id": str(experiment.id),
                "experiment_type": experiment.experiment_type,
                "target_environment": experiment.target_environment,
                "target_service": experiment.target_service,
                "status": experiment.status,
            },
        )
        return experiment

    def list_experiments(
        self,
        session: Session,
        *,
        status: ExperimentStatus | None = None,
        target_environment: TargetEnvironment | None = None,
        target_service: str | None = None,
        experiment_type: ExperimentType | None = None,
        search: str | None = None,
        limit: int = 20,
        offset: int = 0,
        sort_order: str = "desc",
    ) -> tuple[list[Experiment], int]:
        """List experiments with optional filtering and pagination."""
        conditions = []
        if status is not None:
            conditions.append(Experiment.status == status.value)
        if target_environment is not None:
            conditions.append(Experiment.target_environment == target_environment.value)
        if target_service is not None:
            conditions.append(Experiment.target_service == target_service.strip().lower())
        if experiment_type is not None:
            conditions.append(Experiment.experiment_type == experiment_type.value)
        if search is not None and search.strip():
            escaped = (
                search.strip()
                .lower()
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            conditions.append(func.lower(Experiment.name).like(f"%{escaped}%", escape="\\"))

        count_stmt = select(func.count()).select_from(Experiment)
        query_stmt = select(Experiment)
        if conditions:
            count_stmt = count_stmt.where(*conditions)
            query_stmt = query_stmt.where(*conditions)

        total = int(session.execute(count_stmt).scalar_one())
        order_fn = asc if sort_order == "asc" else desc
        query_stmt = (
            query_stmt.order_by(order_fn(Experiment.created_at), order_fn(Experiment.id))
            .limit(limit)
            .offset(offset)
        )
        items = list(session.execute(query_stmt).scalars().all())
        return items, total

    def get_experiment(
        self,
        session: Session,
        experiment_id: uuid.UUID,
        *,
        load_logs: bool = True,
    ) -> Experiment:
        """Fetch a single experiment by ID."""
        return self._get_experiment_or_404(session, experiment_id, load_logs=load_logs)

    def update_experiment(
        self,
        session: Session,
        experiment_id: uuid.UUID,
        payload: ExperimentUpdateRequest,
    ) -> Experiment:
        """Update an experiment while enforcing editability, safety, and concurrency checks."""
        experiment = self._get_experiment_or_404(session, experiment_id, for_update=True)
        self._check_version(experiment, payload.expected_version)

        fields_set = set(payload.model_fields_set)
        structural_fields_set = fields_set - _REF_ONLY_FIELDS
        current_status = ExperimentStatus(experiment.status)

        if structural_fields_set and current_status not in EDITABLE_STATUSES:
            raise ConflictError(
                f"Cannot modify experiment configuration while in status '{current_status.value}'. "
                "Only baseline_metrics_ref and result_ref may be updated after scheduling.",
                error_code="experiment_not_editable",
                details={
                    "current_status": current_status.value,
                    "editable_statuses": sorted(s.value for s in EDITABLE_STATUSES),
                    "attempted_fields": sorted(structural_fields_set),
                },
            )

        if not (fields_set - {"expected_version"}):
            return experiment

        merged_env = (
            payload.target_environment
            if "target_environment" in fields_set and payload.target_environment is not None
            else TargetEnvironment(experiment.target_environment)
        )
        merged_service = (
            payload.target_service
            if "target_service" in fields_set and payload.target_service is not None
            else experiment.target_service
        )
        if "target_namespace" in fields_set:
            merged_namespace = payload.target_namespace
        else:
            merged_namespace = experiment.target_namespace

        if merged_env == TargetEnvironment.DOCKER:
            if "target_namespace" in fields_set and payload.target_namespace is not None:
                raise _validation_app_error(
                    "target_namespace is only supported for kubernetes targets.",
                    details={"field": "target_namespace"},
                )
            merged_namespace = None
        elif merged_namespace is None:
            merged_namespace = "default"

        merged_type = (
            payload.experiment_type
            if "experiment_type" in fields_set and payload.experiment_type is not None
            else ExperimentType(experiment.experiment_type)
        )
        merged_parameters_raw = (
            payload.parameters
            if "parameters" in fields_set and payload.parameters is not None
            else experiment.parameters
        )
        merged_duration = (
            payload.duration_seconds
            if "duration_seconds" in fields_set and payload.duration_seconds is not None
            else experiment.duration_seconds
        )
        merged_start = (
            payload.start_time if "start_time" in fields_set else _as_utc(experiment.start_time)
        )
        merged_end = payload.end_time if "end_time" in fields_set else _as_utc(experiment.end_time)

        if merged_start is not None and merged_end is not None and merged_end < merged_start:
            raise _validation_app_error(
                "end_time must be greater than or equal to start_time.",
                details={"start_time": merged_start.isoformat(), "end_time": merged_end.isoformat()},
            )

        try:
            normalized_parameters = validate_experiment_parameters(
                merged_type,
                merged_parameters_raw,
                target_service=merged_service,
            )
        except ValidationError as exc:
            raise _validation_app_error(
                "Experiment parameters failed validation.",
                details=exc.errors(),
            ) from exc
        except ValueError as exc:
            raise _validation_app_error(str(exc), details={"field": "parameters"}) from exc

        if structural_fields_set:
            self._validator.validate_experiment(
                target_environment=merged_env,
                target_service=merged_service,
                target_namespace=merged_namespace,
                experiment_type=merged_type,
                parameters=normalized_parameters,
                duration_seconds=merged_duration,
            )

        if "name" in fields_set and payload.name is not None:
            experiment.name = payload.name
        if "description" in fields_set:
            experiment.description = payload.description

        experiment.target_environment = merged_env.value
        experiment.target_service = merged_service
        experiment.target_namespace = merged_namespace
        experiment.experiment_type = merged_type.value
        experiment.parameters = normalized_parameters
        experiment.duration_seconds = merged_duration
        experiment.start_time = merged_start
        experiment.end_time = merged_end

        if "baseline_metrics_ref" in fields_set:
            experiment.baseline_metrics_ref = payload.baseline_metrics_ref
        if "result_ref" in fields_set:
            experiment.result_ref = payload.result_ref

        experiment.version += 1
        experiment.updated_at = _utc_now()

        updated_fields = sorted(fields_set - {"expected_version"})
        self._append_log(
            session,
            experiment,
            source="api",
            message=f"Experiment updated ({', '.join(updated_fields)}).",
            metadata={"updated_fields": updated_fields, "version": experiment.version},
        )
        self._commit_or_conflict(session)
        session.refresh(experiment)

        logger.info(
            "Experiment updated",
            extra={
                "experiment_id": str(experiment.id),
                "updated_fields": updated_fields,
                "version": experiment.version,
            },
        )
        return experiment

    def delete_experiment(self, session: Session, experiment_id: uuid.UUID) -> None:
        """Delete an experiment if it is not currently active or awaiting execution."""
        experiment = self._get_experiment_or_404(session, experiment_id, for_update=True)
        current_status = ExperimentStatus(experiment.status)

        if current_status not in DELETABLE_STATUSES:
            raise ConflictError(
                f"Cannot delete experiment in status '{current_status.value}'. "
                "Cancel the experiment safely before deleting it.",
                error_code="experiment_not_deletable",
                details={
                    "current_status": current_status.value,
                    "deletable_statuses": sorted(s.value for s in DELETABLE_STATUSES),
                },
            )

        session.delete(experiment)
        self._commit_or_conflict(session)
        logger.info(
            "Experiment deleted",
            extra={"experiment_id": str(experiment_id), "previous_status": current_status.value},
        )

    def cancel_experiment(
        self,
        session: Session,
        experiment_id: uuid.UUID,
        payload: ExperimentCancelRequest | None = None,
    ) -> Experiment:
        """Safely cancel an experiment with two-phase handling for active runs.

        - DRAFT / PENDING: transitions directly to CANCELLED.
        - RUNNING: transitions to CANCELLING and flags cancellation_requested=True.
        - CANCELLING: idempotent no-op returning the current experiment state.
        - Terminal states: raises InvalidStateTransitionError (HTTP 409).
        """
        request = payload or ExperimentCancelRequest()
        experiment = self._get_experiment_or_404(
            session,
            experiment_id,
            for_update=True,
            load_logs=False,
        )
        self._check_version(experiment, request.expected_version)

        current_status = ExperimentStatus(experiment.status)
        next_status = resolve_cancellation_target(current_status)

        if current_status == ExperimentStatus.CANCELLING:
            logger.info(
                "Duplicate cancellation request ignored (idempotent)",
                extra={"experiment_id": str(experiment.id), "status": current_status.value},
            )
            return self._get_experiment_or_404(
                session,
                experiment.id,
                load_logs=True,
                populate_existing=True,
            )

        now = _utc_now()
        reason = request.reason or "Cancellation requested via API."

        experiment.status = next_status.value
        experiment.cancellation_requested = True
        experiment.cancellation_reason = reason
        experiment.version += 1
        experiment.updated_at = now

        if next_status == ExperimentStatus.CANCELLED:
            start_utc = _as_utc(experiment.start_time)
            if start_utc is not None and experiment.end_time is None and now >= start_utc:
                experiment.end_time = now
            log_message = f"Experiment safely cancelled from '{current_status.value}'. Reason: {reason}"
            log_level = LogLevel.INFO
        else:
            log_message = (
                f"Safe cancellation requested while '{current_status.value}'; "
                f"transitioned to 'cancelling' pending cleanup confirmation. Reason: {reason}"
            )
            log_level = LogLevel.WARNING

        self._append_log(
            session,
            experiment,
            level=log_level,
            source="lifecycle",
            message=log_message,
            metadata={
                "previous_status": current_status.value,
                "new_status": next_status.value,
                "reason": reason,
                "version": experiment.version,
            },
        )
        self._commit_or_conflict(session)

        logger.info(
            "Experiment cancellation processed",
            extra={
                "experiment_id": str(experiment.id),
                "previous_status": current_status.value,
                "new_status": next_status.value,
                "version": experiment.version,
            },
        )
        return self._get_experiment_or_404(
            session,
            experiment.id,
            load_logs=True,
            populate_existing=True,
        )

    def transition_status(
        self,
        session: Session,
        experiment_id: uuid.UUID,
        payload: ExperimentStatusTransitionRequest,
    ) -> Experiment:
        """Transition an experiment along a validated lifecycle path."""
        experiment = self._get_experiment_or_404(
            session,
            experiment_id,
            for_update=True,
            load_logs=False,
        )
        self._check_version(experiment, payload.expected_version)

        current_status = ExperimentStatus(experiment.status)
        target_status = payload.status
        assert_transition(current_status, target_status)

        now = _utc_now()
        experiment.status = target_status.value
        experiment.version += 1
        experiment.updated_at = now

        if target_status == ExperimentStatus.RUNNING and experiment.start_time is None:
            experiment.start_time = now

        if target_status == ExperimentStatus.CANCELLING:
            experiment.cancellation_requested = True
            if payload.reason:
                experiment.cancellation_reason = payload.reason

        if target_status in TERMINAL_STATUSES:
            start_utc = _as_utc(experiment.start_time)
            if experiment.end_time is None and (start_utc is None or now >= start_utc):
                experiment.end_time = now
            if target_status == ExperimentStatus.CANCELLED:
                experiment.cancellation_requested = True
                if payload.reason and not experiment.cancellation_reason:
                    experiment.cancellation_reason = payload.reason

        note = f" Reason: {payload.reason}" if payload.reason else ""
        if target_status == ExperimentStatus.RUNNING:
            message = (
                f"Status transitioned from '{current_status.value}' to 'running'. "
                "Actual network fault injection is not enabled in this stage."
                f"{note}"
            )
        elif current_status == ExperimentStatus.CANCELLING and target_status == ExperimentStatus.CANCELLED:
            message = f"Safe cancellation completed; status transitioned to 'cancelled'.{note}"
        else:
            message = (
                f"Status transitioned from '{current_status.value}' to '{target_status.value}'.{note}"
            )

        level = LogLevel.ERROR if target_status == ExperimentStatus.FAILED else LogLevel.INFO
        self._append_log(
            session,
            experiment,
            level=level,
            source="lifecycle",
            message=message,
            metadata={
                "previous_status": current_status.value,
                "new_status": target_status.value,
                "reason": payload.reason,
                "version": experiment.version,
            },
        )
        self._commit_or_conflict(session)

        logger.info(
            "Experiment status transitioned",
            extra={
                "experiment_id": str(experiment.id),
                "previous_status": current_status.value,
                "new_status": target_status.value,
                "version": experiment.version,
            },
        )
        return self._get_experiment_or_404(
            session,
            experiment.id,
            load_logs=True,
            populate_existing=True,
        )

    def list_logs(
        self,
        session: Session,
        experiment_id: uuid.UUID,
        *,
        level: LogLevel | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[ExperimentLog], int]:
        """Return paginated execution logs for an experiment."""
        self._get_experiment_or_404(session, experiment_id, load_logs=False)

        conditions = [ExperimentLog.experiment_id == experiment_id]
        if level is not None:
            conditions.append(ExperimentLog.level == level.value)

        total = int(
            session.execute(
                select(func.count()).select_from(ExperimentLog).where(*conditions)
            ).scalar_one()
        )
        stmt = (
            select(ExperimentLog)
            .where(*conditions)
            .order_by(asc(ExperimentLog.timestamp), asc(ExperimentLog.id))
            .limit(limit)
            .offset(offset)
        )
        items = list(session.execute(stmt).scalars().all())
        return items, total

    def add_log(
        self,
        session: Session,
        experiment_id: uuid.UUID,
        payload: ExperimentLogCreateRequest,
    ) -> ExperimentLog:
        """Append a structured execution log entry to an experiment."""
        experiment = self._get_experiment_or_404(session, experiment_id, load_logs=False)
        entry = self._append_log(
            session,
            experiment,
            level=payload.level,
            source=payload.source,
            message=payload.message,
            metadata=payload.metadata,
        )
        self._commit_or_conflict(session)
        session.refresh(entry)
        return entry
