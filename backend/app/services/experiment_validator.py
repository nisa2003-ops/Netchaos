"""Domain-level validation for experiments against runtime policy and safety rules."""

from __future__ import annotations

from typing import Any

from app.core.config import Settings
from app.core.exceptions import BadRequestError, TargetNotAllowedError
from app.lifecycle.states import ExperimentType, TargetEnvironment


class ExperimentValidator:
    """Validates experiment duration and target allowlists using application settings."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._allowed_docker_targets = frozenset(
            item.strip().lower() for item in settings.allowed_docker_targets if item.strip()
        )
        self._allowed_k8s_namespaces = frozenset(
            item.strip().lower() for item in settings.allowed_k8s_namespaces if item.strip()
        )
        self._allowed_k8s_targets = frozenset(
            item.strip().lower() for item in settings.allowed_k8s_targets if item.strip()
        )

    def validate_duration(self, duration_seconds: int) -> None:
        """Ensure experiment duration stays within configured safety bounds."""
        min_seconds = self._settings.experiment_min_duration_seconds
        max_seconds = self._settings.experiment_max_duration_seconds
        if duration_seconds < min_seconds or duration_seconds > max_seconds:
            raise BadRequestError(
                f"Experiment duration must be between {min_seconds} and {max_seconds} seconds.",
                error_code="invalid_duration",
                details={
                    "duration_seconds": duration_seconds,
                    "min_duration_seconds": min_seconds,
                    "max_duration_seconds": max_seconds,
                },
            )

    def _assert_target_allowlisted(
        self,
        *,
        target_environment: TargetEnvironment,
        target_service: str,
        target_namespace: str | None,
        field_name: str = "target_service",
    ) -> None:
        normalized_service = target_service.strip().lower()

        if target_environment == TargetEnvironment.DOCKER:
            if normalized_service not in self._allowed_docker_targets:
                raise TargetNotAllowedError(
                    f"Docker target '{normalized_service}' is not in the allowed targets list. "
                    "Experiments against arbitrary external targets are not permitted.",
                    details={
                        "field": field_name,
                        "target_environment": target_environment.value,
                        "target_service": normalized_service,
                    },
                )
            return

        # Kubernetes environment: enforce both namespace and workload allowlists.
        normalized_namespace = (target_namespace or "default").strip().lower()
        if normalized_namespace not in self._allowed_k8s_namespaces:
            raise TargetNotAllowedError(
                f"Kubernetes namespace '{normalized_namespace}' is not in the allowed namespaces list.",
                details={
                    "field": "target_namespace",
                    "target_environment": target_environment.value,
                    "target_namespace": normalized_namespace,
                },
            )
        if normalized_service not in self._allowed_k8s_targets:
            raise TargetNotAllowedError(
                f"Kubernetes target '{normalized_namespace}/{normalized_service}' is not in the "
                "allowed targets list. Experiments against arbitrary external targets are not permitted.",
                details={
                    "field": field_name,
                    "target_environment": target_environment.value,
                    "target_namespace": normalized_namespace,
                    "target_service": normalized_service,
                },
            )

    def validate_target_and_peers(
        self,
        *,
        target_environment: TargetEnvironment,
        target_service: str,
        target_namespace: str | None,
        experiment_type: ExperimentType,
        parameters: dict[str, Any],
    ) -> None:
        """Ensure primary target (and any partition peers) are allowlisted internal workloads."""
        self._assert_target_allowlisted(
            target_environment=target_environment,
            target_service=target_service,
            target_namespace=target_namespace,
        )

        if experiment_type == ExperimentType.NETWORK_PARTITION:
            peer_services = parameters.get("peer_services", [])
            for peer in peer_services:
                self._assert_target_allowlisted(
                    target_environment=target_environment,
                    target_service=peer,
                    target_namespace=target_namespace,
                    field_name="parameters.peer_services",
                )

    def validate_experiment(
        self,
        *,
        target_environment: TargetEnvironment,
        target_service: str,
        target_namespace: str | None,
        experiment_type: ExperimentType,
        parameters: dict[str, Any],
        duration_seconds: int,
    ) -> None:
        """Run all policy checks for an experiment definition."""
        self.validate_duration(duration_seconds)
        self.validate_target_and_peers(
            target_environment=target_environment,
            target_service=target_service,
            target_namespace=target_namespace,
            experiment_type=experiment_type,
            parameters=parameters,
        )
