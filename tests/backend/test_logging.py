"""Unit tests for structured logging configuration and formatters."""

from __future__ import annotations

import json
import logging

from app.core.config import LogFormat
from app.core.logging import (
    StructuredJsonFormatter,
    StructuredTextFormatter,
    configure_logging,
    reset_request_id,
    set_request_id,
)


def _make_record(
    message: str,
    *,
    level: int = logging.INFO,
    extra: dict[str, object] | None = None,
    exc_info: tuple[type[BaseException], BaseException, object] | None = None,
) -> logging.LogRecord:
    record = logging.LogRecord(
        name="app.test",
        level=level,
        pathname=__file__,
        lineno=1,
        msg=message,
        args=(),
        exc_info=exc_info,  # type: ignore[arg-type]
    )
    if extra:
        for key, value in extra.items():
            setattr(record, key, value)
    return record


def test_json_formatter_outputs_structured_fields() -> None:
    """JSON formatter should emit valid JSON with request_id and extra fields."""
    formatter = StructuredJsonFormatter()
    token = set_request_id("req-abc-123")
    try:
        record = _make_record(
            "Experiment checked",
            extra={"method": "GET", "status_code": 200},
        )
        output = formatter.format(record)
    finally:
        reset_request_id(token)

    parsed = json.loads(output)
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "app.test"
    assert parsed["message"] == "Experiment checked"
    assert parsed["request_id"] == "req-abc-123"
    assert parsed["method"] == "GET"
    assert parsed["status_code"] == 200
    assert "timestamp" in parsed


def test_json_formatter_includes_exception_traceback() -> None:
    """JSON formatter should serialize exception details when exc_info is provided."""
    formatter = StructuredJsonFormatter()
    try:
        raise RuntimeError("boom")
    except RuntimeError as exc:
        record = _make_record(
            "Failure occurred",
            level=logging.ERROR,
            exc_info=(type(exc), exc, exc.__traceback__),
        )

    parsed = json.loads(formatter.format(record))
    assert parsed["level"] == "ERROR"
    assert "RuntimeError: boom" in parsed["exception"]


def test_text_formatter_includes_context_and_extra() -> None:
    """Text formatter should include request_id and key=value extra fields."""
    formatter = StructuredTextFormatter()
    token = set_request_id("req-text-42")
    try:
        record = _make_record("Started", extra={"port": 8000})
        formatted = formatter.format(record)
    finally:
        reset_request_id(token)

    assert "INFO" in formatted
    assert "request_id=req-text-42" in formatted
    assert "Started" in formatted
    assert "port=8000" in formatted


def test_configure_logging_sets_root_level() -> None:
    """configure_logging should apply the requested level and attach a handler."""
    configure_logging(log_level="DEBUG", log_format=LogFormat.JSON)
    root = logging.getLogger()
    assert root.level == logging.DEBUG
    assert len(root.handlers) == 1