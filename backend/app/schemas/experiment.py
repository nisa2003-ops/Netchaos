"""Pydantic request and response schemas for experiment management."""

from __future__ import annotations

import ipaddress
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.lifecycle.states import (
    INITIAL_ALLOWED_STATUSES,
    ExperimentStatus,
    ExperimentType,
    LogLevel,
    TargetEnvironment,
)

# Strict internal workload / service name: lowercase alphanumeric start/end,
# hyphens and underscores allowed, no dots (blocks FQDNs/IPs), no slashes, no shell chars.
_WORKLOAD_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9_-]{0,61}[a-z0-9])?$")
# Strict Kubernetes namespace name (RFC 1123 DNS label).
_K8S_NAMESPACE_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
# Safe reference identifier (e.g., metrics snapshot ID, report ID, relative URI, or prom ref).
_SAFE_REF_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,254}$")

_SHELL_METACHARS = frozenset({";", "|", "&", "$", "`", "<", ">", "'", '"', "\\", "\n", "\r", "\x00"})


def _ensure_no_shell_metachars(value: str, field_name: str) -> None:
    if any(ch in _SHELL_METACHARS for ch in value):
        raise ValueError(f"{field_name} contains disallowed characters.")


def _validate_internal_name(value: str, field_name: str, *, allow_underscore: bool = True) -> str:
    cleaned = value.strip().lower()
    if not cleaned:
        raise ValueError(f"{field_name} must not be empty.")
    _ensure_no_shell_metachars(cleaned, field_name)

    if "://" in cleaned:
        raise ValueError(f"{field_name} must be an internal service name, not a URL.")

    # Reject raw IPv4/IPv6 addresses.
    try:
        ipaddress.ip_address(cleaned)
    except ValueError:
        pass
    else:
        raise ValueError(f"{field_name} must be an internal service name, not an IP address.")

    if "." in cleaned:
        raise ValueError(
            f"{field_name} must be an internal service/workload name without domain dots."
        )

    pattern = _WORKLOAD_NAME_RE if allow_underscore else _K8S_NAMESPACE_RE
    if not pattern.match(cleaned):
        allowed_desc = (
            "lowercase letters, digits, hyphens, and underscores"
            if allow_underscore
            else "lowercase letters, digits, and hyphens"
        )
        raise ValueError(
            f"Invalid {field_name} '{value}'. Must be 1-63 characters using {allowed_desc}, "
            "starting and ending with an alphanumeric character."
        )
    return cleaned


def validate_safe_reference(value: str | None, field_name: str) -> str | None:
    """Validate optional reference identifiers for baseline metrics or results."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    _ensure_no_shell_metachars(cleaned, field_name)
    if ".." in cleaned:
        raise ValueError(f"{field_name} must not contain path traversal sequences ('..').")
    lowered = cleaned.lower()
    if lowered.startswith(("javascript:", "data:", "file:")):
        raise ValueError(f"{field_name} uses a disallowed URI scheme.")
    if not _SAFE_REF_RE.match(cleaned):
        raise ValueError(
            f"Invalid {field_name}. Allowed characters: alphanumeric, '.', '_', '-', ':', '/'."
        )
    return cleaned


def _ensure_aware_utc(value: datetime | None, field_name: str) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be a timezone-aware ISO-8601 timestamp.")
    return value.astimezone(timezone.utc)


def _strip_text(value: str | None, field_name: str, *, allow_empty: bool = False) -> str | None:
    if value is None:
        return None
    if "\x00" in value:
        raise ValueError(f"{field_name} must not contain null bytes.")
    cleaned = value.strip()
    if not cleaned:
        if allow_empty:
            return None
        raise ValueError(f"{field_name} must not be blank.")
    return cleaned


# ---------------------------------------------------------------------------
# Typed experiment parameter schemas (extra="forbid" blocks arbitrary commands)
# ---------------------------------------------------------------------------


class NetworkLatencyParams(BaseModel):
    """Parameters for network latency fault injection."""

    model_config = ConfigDict(extra="forbid")

    latency_ms: int = Field(..., ge=1, le=30000, description="Added latency in milliseconds.")
    jitter_ms: int = Field(default=0, ge=0, le=10000, description="Optional jitter in milliseconds.")
    correlation_percent: float = Field(
        default=0.0, ge=0.0, le=100.0, description="Delay correlation percentage."
    )
    distribution: Literal["normal", "pareto", "paretonormal", "uniform"] = Field(
        default="normal",
        description="Statistical delay distribution.",
    )
    direction: Literal["egress", "ingress", "both"] = Field(
        default="egress",
        description="Traffic direction affected.",
    )

    @model_validator(mode="after")
    def validate_jitter_bound(self) -> NetworkLatencyParams:
        if self.jitter_ms > self.latency_ms:
            raise ValueError("jitter_ms must not exceed latency_ms.")
        return self


class PacketLossParams(BaseModel):
    """Parameters for packet loss fault injection."""

    model_config = ConfigDict(extra="forbid")

    loss_percent: float = Field(
        ..., gt=0.0, le=100.0, description="Percentage of packets to drop (0, 100]."
    )
    correlation_percent: float = Field(
        default=0.0, ge=0.0, le=100.0, description="Loss correlation percentage."
    )
    direction: Literal["egress", "ingress", "both"] = Field(
        default="egress",
        description="Traffic direction affected.",
    )


class BandwidthRestrictionParams(BaseModel):
    """Parameters for bandwidth throttling / restriction."""

    model_config = ConfigDict(extra="forbid")

    rate_kbps: int = Field(
        ..., ge=1, le=10_000_000, description="Bandwidth rate limit in kilobits per second."
    )
    burst_kb: int | None = Field(
        default=None, ge=1, le=1_000_000, description="Optional burst size in kilobytes."
    )
    buffer_limit_bytes: int | None = Field(
        default=None,
        ge=1024,
        le=100_000_000,
        description="Optional queue buffer limit in bytes.",
    )
    direction: Literal["egress", "ingress", "both"] = Field(
        default="egress",
        description="Traffic direction affected.",
    )


class NetworkPartitionParams(BaseModel):
    """Parameters for network partition fault injection."""

    model_config = ConfigDict(extra="forbid")

    partition_mode: Literal["full", "partial"] = Field(
        default="full",
        description="Full isolation or partial isolation against selected internal peer services.",
    )
    peer_services: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="Internal peer service names to isolate when partition_mode is 'partial'.",
    )
    direction: Literal["egress", "ingress", "both"] = Field(
        default="both",
        description="Traffic direction affected.",
    )

    @field_validator("peer_services")
    @classmethod
    def validate_peer_services(cls, value: list[str]) -> list[str]:
        normalized: list[str] = []
        seen: set[str] = set()
        for peer in value:
            cleaned = _validate_internal_name(peer, "peer_services item")
            if cleaned in seen:
                raise ValueError(f"Duplicate peer service '{cleaned}' in peer_services.")
            seen.add(cleaned)
            normalized.append(cleaned)
        return normalized

    @model_validator(mode="after")
    def validate_partition_mode(self) -> NetworkPartitionParams:
        if self.partition_mode == "partial" and not self.peer_services:
            raise ValueError("peer_services must be non-empty when partition_mode is 'partial'.")
        return self


class NetworkJitterParams(BaseModel):
    """Parameters for network jitter fault injection."""

    model_config = ConfigDict(extra="forbid")

    base_latency_ms: int = Field(
        default=50, ge=1, le=30000, description="Base latency around which jitter fluctuates."
    )
    jitter_ms: int = Field(
        ..., ge=1, le=10000, description="Latency variation (jitter) in milliseconds."
    )
    correlation_percent: float = Field(
        default=25.0, ge=0.0, le=100.0, description="Jitter correlation percentage."
    )
    distribution: Literal["normal", "pareto", "paretonormal", "uniform"] = Field(
        default="normal",
        description="Statistical jitter distribution.",
    )
    direction: Literal["egress", "ingress", "both"] = Field(
        default="egress",
        description="Traffic direction affected.",
    )

    @model_validator(mode="after")
    def validate_jitter_bound(self) -> NetworkJitterParams:
        if self.jitter_ms > self.base_latency_ms:
            raise ValueError("jitter_ms must not exceed base_latency_ms.")
        return self


EXPERIMENT_PARAMETER_SCHEMAS: dict[ExperimentType, type[BaseModel]] = {
    ExperimentType.NETWORK_LATENCY: NetworkLatencyParams,
    ExperimentType.PACKET_LOSS: PacketLossParams,
    ExperimentType.BANDWIDTH_RESTRICTION: BandwidthRestrictionParams,
    ExperimentType.NETWORK_PARTITION: NetworkPartitionParams,
    ExperimentType.NETWORK_JITTER: NetworkJitterParams,
}


def validate_experiment_parameters(
    experiment_type: ExperimentType,
    raw_parameters: dict[str, Any],
    *,
    target_service: str | None = None,
) -> dict[str, Any]:
    """Validate and normalize experiment parameters for the specified experiment type."""
    if not isinstance(raw_parameters, dict):
        raise ValueError("parameters must be a JSON object.")

    schema_cls = EXPERIMENT_PARAMETER_SCHEMAS[experiment_type]
    validated = schema_cls.model_validate(raw_parameters)
    normalized = validated.model_dump(mode="json")

    if experiment_type == ExperimentType.NETWORK_PARTITION and target_service is not None:
        peers = normalized.get("peer_services", [])
        if target_service in peers:
            raise ValueError(
                f"target_service '{target_service}' cannot be included in its own peer_services."
            )

    return normalized


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------


class ExperimentCreateRequest(BaseModel):
    """Payload to create a new NetChaos experiment."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=120, description="Experiment display name.")
    description: str | None = Field(
        default=None, max_length=2000, description="Optional experiment description."
    )
    target_environment: TargetEnvironment = Field(
        ..., description="Target runtime environment: docker or kubernetes."
    )
    target_service: str = Field(
        ..., min_length=1, max_length=63, description="Allowlisted internal service or workload."
    )
    target_namespace: str | None = Field(
        default=None,
        max_length=63,
        description="Kubernetes namespace (required/defaulted for kubernetes; disallowed for docker).",
    )
    experiment_type: ExperimentType = Field(..., description="Type of network fault experiment.")
    parameters: dict[str, Any] = Field(
        ..., description="Strongly-typed parameters matching experiment_type."
    )
    duration_seconds: int = Field(
        ..., ge=1, le=86400, description="Planned experiment duration in seconds."
    )
    start_time: datetime | None = Field(
        default=None, description="Optional planned/actual UTC start time (ISO-8601)."
    )
    end_time: datetime | None = Field(
        default=None, description="Optional planned/actual UTC end time (ISO-8601)."
    )
    status: ExperimentStatus = Field(
        default=ExperimentStatus.DRAFT,
        description="Initial lifecycle status ('draft' or 'pending').",
    )
    baseline_metrics_ref: str | None = Field(
        default=None, max_length=255, description="Optional reference ID/URI to baseline metrics."
    )
    result_ref: str | None = Field(
        default=None, max_length=255, description="Optional reference ID/URI to experiment results."
    )

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        result = _strip_text(value, "name")
        assert result is not None
        return result

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str | None) -> str | None:
        return _strip_text(value, "description", allow_empty=True)

    @field_validator("target_service")
    @classmethod
    def validate_target_service(cls, value: str) -> str:
        return _validate_internal_name(value, "target_service", allow_underscore=True)

    @field_validator("target_namespace")
    @classmethod
    def validate_target_namespace(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_internal_name(value, "target_namespace", allow_underscore=False)

    @field_validator("start_time", "end_time")
    @classmethod
    def validate_timestamps(cls, value: datetime | None, info: Any) -> datetime | None:
        return _ensure_aware_utc(value, info.field_name)

    @field_validator("baseline_metrics_ref", "result_ref")
    @classmethod
    def validate_refs(cls, value: str | None, info: Any) -> str | None:
        return validate_safe_reference(value, info.field_name)

    @field_validator("status")
    @classmethod
    def validate_initial_status(cls, value: ExperimentStatus) -> ExperimentStatus:
        if value not in INITIAL_ALLOWED_STATUSES:
            allowed = ", ".join(sorted(s.value for s in INITIAL_ALLOWED_STATUSES))
            raise ValueError(f"Initial experiment status must be one of: {allowed}.")
        return value

    @model_validator(mode="after")
    def validate_consistency(self) -> ExperimentCreateRequest:
        if self.target_environment == TargetEnvironment.DOCKER:
            if self.target_namespace is not None:
                raise ValueError("target_namespace is only supported for kubernetes targets.")
        elif self.target_namespace is None:
            self.target_namespace = "default"

        if self.start_time and self.end_time and self.end_time < self.start_time:
            raise ValueError("end_time must be greater than or equal to start_time.")

        self.parameters = validate_experiment_parameters(
            self.experiment_type,
            self.parameters,
            target_service=self.target_service,
        )
        return self


class ExperimentUpdateRequest(BaseModel):
    """Partial update payload for an existing experiment."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    target_environment: TargetEnvironment | None = None
    target_service: str | None = Field(default=None, min_length=1, max_length=63)
    target_namespace: str | None = Field(default=None, max_length=63)
    experiment_type: ExperimentType | None = None
    parameters: dict[str, Any] | None = None
    duration_seconds: int | None = Field(default=None, ge=1, le=86400)
    start_time: datetime | None = None
    end_time: datetime | None = None
    baseline_metrics_ref: str | None = Field(default=None, max_length=255)
    result_ref: str | None = Field(default=None, max_length=255)
    expected_version: int | None = Field(
        default=None,
        ge=1,
        description="Optional optimistic concurrency version check.",
    )

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        return _strip_text(value, "name") if value is not None else None

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str | None) -> str | None:
        return _strip_text(value, "description", allow_empty=True)

    @field_validator("target_service")
    @classmethod
    def validate_target_service(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_internal_name(value, "target_service", allow_underscore=True)

    @field_validator("target_namespace")
    @classmethod
    def validate_target_namespace(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_internal_name(value, "target_namespace", allow_underscore=False)

    @field_validator("start_time", "end_time")
    @classmethod
    def validate_timestamps(cls, value: datetime | None, info: Any) -> datetime | None:
        return _ensure_aware_utc(value, info.field_name)

    @field_validator("baseline_metrics_ref", "result_ref")
    @classmethod
    def validate_refs(cls, value: str | None, info: Any) -> str | None:
        return validate_safe_reference(value, info.field_name)


class ExperimentCancelRequest(BaseModel):
    """Optional payload when requesting safe cancellation of an experiment."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(
        default=None,
        max_length=500,
        description="Optional human-readable cancellation reason.",
    )
    expected_version: int | None = Field(
        default=None,
        ge=1,
        description="Optional optimistic concurrency version check.",
    )

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str | None) -> str | None:
        return _strip_text(value, "reason", allow_empty=True)


class ExperimentStatusTransitionRequest(BaseModel):
    """Payload to transition an experiment to a valid lifecycle status."""

    model_config = ConfigDict(extra="forbid")

    status: ExperimentStatus = Field(..., description="Target lifecycle status.")
    reason: str | None = Field(
        default=None,
        max_length=500,
        description="Optional reason recorded in execution logs.",
    )
    expected_version: int | None = Field(
        default=None,
        ge=1,
        description="Optional optimistic concurrency version check.",
    )

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str | None) -> str | None:
        return _strip_text(value, "reason", allow_empty=True)


class ExperimentLogCreateRequest(BaseModel):
    """Payload to append a structured execution log entry to an experiment."""

    model_config = ConfigDict(extra="forbid")

    level: LogLevel = Field(default=LogLevel.INFO, description="Log severity level.")
    source: str = Field(
        default="api",
        min_length=1,
        max_length=64,
        description="Subsystem or component emitting the log entry.",
    )
    message: str = Field(..., min_length=1, max_length=2000, description="Log message text.")
    metadata: dict[str, Any] | None = Field(
        default=None,
        description="Optional structured key-value context.",
    )

    @field_validator("source")
    @classmethod
    def validate_source(cls, value: str) -> str:
        return _validate_internal_name(value, "source", allow_underscore=True)

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        cleaned = _strip_text(value, "message")
        assert cleaned is not None
        return cleaned


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------


class ExperimentLogResponse(BaseModel):
    """Serialized experiment execution log entry."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: uuid.UUID
    experiment_id: uuid.UUID
    timestamp: datetime
    level: LogLevel
    source: str
    message: str
    metadata: dict[str, Any] | None = Field(
        default=None,
        validation_alias=AliasChoices("log_metadata", "metadata"),
    )

    @field_validator("timestamp", mode="before")
    @classmethod
    def normalize_timestamp_utc(cls, value: Any) -> Any:
        if isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


class ExperimentLogListResponse(BaseModel):
    """Paginated list of experiment execution logs."""

    items: list[ExperimentLogResponse]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)


class ExperimentResponse(BaseModel):
    """Serialized summary/record of an experiment."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    target_environment: TargetEnvironment
    target_service: str
    target_namespace: str | None
    experiment_type: ExperimentType
    parameters: dict[str, Any]
    duration_seconds: int
    start_time: datetime | None
    end_time: datetime | None
    status: ExperimentStatus
    baseline_metrics_ref: str | None
    result_ref: str | None
    cancellation_requested: bool
    cancellation_reason: str | None
    version: int
    created_at: datetime
    updated_at: datetime

    @field_validator("start_time", "end_time", "created_at", "updated_at", mode="before")
    @classmethod
    def normalize_datetimes_utc(cls, value: Any) -> Any:
        if isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


class ExperimentDetailResponse(ExperimentResponse):
    """Detailed experiment response including ordered execution logs."""

    logs: list[ExperimentLogResponse] = Field(default_factory=list)


class ExperimentListResponse(BaseModel):
    """Paginated list of experiments."""

    items: list[ExperimentResponse]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)
