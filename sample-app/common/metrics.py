"""Prometheus-compatible application metrics for sample services."""

from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram, generate_latest

DEFAULT_LATENCY_BUCKETS = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
)


def classify_http_outcome(status_code: int) -> str:
    """Classify an HTTP status code into a low-cardinality outcome label."""
    if status_code >= 500:
        return "server_error"
    if status_code >= 400:
        return "client_error"
    return "success"


class ServiceMetrics:
    """Encapsulates Prometheus HTTP and downstream metrics on an isolated registry."""

    def __init__(
        self,
        service_name: str,
        registry: CollectorRegistry | None = None,
    ) -> None:
        self.service_name = service_name
        self.registry = registry or CollectorRegistry()

        self.http_requests_total = Counter(
            "http_requests_total",
            "Total number of HTTP requests processed.",
            labelnames=("service", "method", "path", "status_code", "outcome"),
            registry=self.registry,
        )
        self.http_request_duration_seconds = Histogram(
            "http_request_duration_seconds",
            "HTTP request latency distribution in seconds.",
            labelnames=("service", "method", "path", "status_code"),
            buckets=DEFAULT_LATENCY_BUCKETS,
            registry=self.registry,
        )
        self.http_requests_in_progress = Gauge(
            "http_requests_in_progress",
            "Number of HTTP requests currently being processed.",
            labelnames=("service", "method"),
            registry=self.registry,
        )
        self.http_request_errors_total = Counter(
            "http_request_errors_total",
            "Total number of HTTP error responses (4xx and 5xx).",
            labelnames=("service", "method", "path", "status_class"),
            registry=self.registry,
        )

        self.downstream_requests_total = Counter(
            "downstream_requests_total",
            "Total number of downstream HTTP call attempts.",
            labelnames=("service", "target", "operation", "status_code", "outcome"),
            registry=self.registry,
        )
        self.downstream_request_duration_seconds = Histogram(
            "downstream_request_duration_seconds",
            "Downstream HTTP call attempt latency in seconds.",
            labelnames=("service", "target", "operation", "outcome"),
            buckets=DEFAULT_LATENCY_BUCKETS,
            registry=self.registry,
        )
        self.downstream_retries_total = Counter(
            "downstream_retries_total",
            "Total number of downstream request retries attempted.",
            labelnames=("service", "target", "operation", "reason"),
            registry=self.registry,
        )
        self.downstream_timeouts_total = Counter(
            "downstream_timeouts_total",
            "Total number of downstream request timeouts.",
            labelnames=("service", "target", "operation"),
            registry=self.registry,
        )

    def record_http_request(
        self,
        *,
        method: str,
        path: str,
        status_code: int,
        duration_seconds: float,
    ) -> None:
        """Record request count, latency, and error metrics for an HTTP response."""
        status_str = str(status_code)
        outcome = classify_http_outcome(status_code)

        self.http_requests_total.labels(
            service=self.service_name,
            method=method,
            path=path,
            status_code=status_str,
            outcome=outcome,
        ).inc()

        self.http_request_duration_seconds.labels(
            service=self.service_name,
            method=method,
            path=path,
            status_code=status_str,
        ).observe(duration_seconds)

        if status_code >= 400:
            status_class = "5xx" if status_code >= 500 else "4xx"
            self.http_request_errors_total.labels(
                service=self.service_name,
                method=method,
                path=path,
                status_class=status_class,
            ).inc()

    def record_downstream_attempt(
        self,
        *,
        target: str,
        operation: str,
        status_code: str,
        outcome: str,
        duration_seconds: float,
    ) -> None:
        """Record a single downstream request attempt and its latency."""
        self.downstream_requests_total.labels(
            service=self.service_name,
            target=target,
            operation=operation,
            status_code=status_code,
            outcome=outcome,
        ).inc()
        self.downstream_request_duration_seconds.labels(
            service=self.service_name,
            target=target,
            operation=operation,
            outcome=outcome,
        ).observe(duration_seconds)

    def record_downstream_retry(self, *, target: str, operation: str, reason: str) -> None:
        """Increment retry counter before a retry attempt."""
        self.downstream_retries_total.labels(
            service=self.service_name,
            target=target,
            operation=operation,
            reason=reason,
        ).inc()

    def record_downstream_timeout(self, *, target: str, operation: str) -> None:
        """Increment timeout counter when a downstream attempt times out."""
        self.downstream_timeouts_total.labels(
            service=self.service_name,
            target=target,
            operation=operation,
        ).inc()

    def render(self) -> tuple[bytes, str]:
        """Serialize all registered Prometheus metrics."""
        return generate_latest(self.registry), CONTENT_TYPE_LATEST
