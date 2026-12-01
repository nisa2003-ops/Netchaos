"""Structured logging setup and request correlation context."""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar, Token
from datetime import datetime, timezone
from typing import Any

from app.core.config import LogFormat

_request_id_ctx: ContextVar[str | None] = ContextVar("netchaos_request_id", default=None)

# Attributes present on standard LogRecord instances that should not be duplicated
# as custom structured fields.
_STANDARD_LOG_RECORD_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "color_message",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)


def set_request_id(request_id: str | None) -> Token[str | None]:
    """Bind a request ID to the current async/thread context."""
    return _request_id_ctx.set(request_id)


def get_request_id() -> str | None:
    """Return the active request ID from context, if any."""
    return _request_id_ctx.get()


def reset_request_id(token: Token[str | None]) -> None:
    """Restore the previous request ID context using its token."""
    _request_id_ctx.reset(token)


def _extract_extra_fields(record: logging.LogRecord) -> dict[str, Any]:
    """Extract custom extra fields attached to a log record."""
    return {
        key: value
        for key, value in record.__dict__.items()
        if key not in _STANDARD_LOG_RECORD_ATTRS and not key.startswith("_")
    }


class StructuredJsonFormatter(logging.Formatter):
    """Formats log records as single-line structured JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat()
        payload: dict[str, Any] = {
            "timestamp": timestamp,
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        request_id = getattr(record, "request_id", None) or get_request_id()
        if request_id is not None:
            payload["request_id"] = request_id

        extra = _extract_extra_fields(record)
        extra.pop("request_id", None)
        if extra:
            payload.update(extra)

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        if record.stack_info:
            payload["stack_info"] = self.formatStack(record.stack_info)

        return json.dumps(payload, default=str, ensure_ascii=False)


class StructuredTextFormatter(logging.Formatter):
    """Formats log records as readable key-value augmented text lines."""

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat()
        parts = [timestamp, record.levelname, record.name]

        request_id = getattr(record, "request_id", None) or get_request_id()
        if request_id is not None:
            parts.append(f"request_id={request_id}")

        line = f"{' | '.join(parts)} | {record.getMessage()}"

        extra = _extract_extra_fields(record)
        extra.pop("request_id", None)
        if extra:
            kv_pairs = " ".join(f"{key}={value!r}" for key, value in extra.items())
            line = f"{line} | {kv_pairs}"

        if record.exc_info:
            line = f"{line}\n{self.formatException(record.exc_info)}"

        return line


def _build_formatter(log_format: LogFormat) -> logging.Formatter:
    if log_format == LogFormat.TEXT:
        return StructuredTextFormatter()
    return StructuredJsonFormatter()


def configure_logging(log_level: str = "INFO", log_format: LogFormat = LogFormat.JSON) -> None:
    """Configure root and server loggers for structured output."""
    numeric_level = getattr(logging, log_level.upper(), logging.INFO)
    formatter = _build_formatter(log_format)

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(numeric_level)
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(numeric_level)
    root_logger.addHandler(handler)

    # Align uvicorn loggers with structured output and avoid duplicate access logs
    # because RequestContextMiddleware emits structured HTTP request logs.
    for logger_name in ("uvicorn", "uvicorn.error"):
        uv_logger = logging.getLogger(logger_name)
        uv_logger.handlers.clear()
        uv_logger.setLevel(numeric_level)
        uv_logger.propagate = True

    access_logger = logging.getLogger("uvicorn.access")
    access_logger.handlers.clear()
    access_logger.disabled = True


def get_logger(name: str) -> logging.Logger:
    """Return a module logger by name."""
    return logging.getLogger(name)