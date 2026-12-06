"""JSON logging on stdout for the API and the Celery workers.

Call ``configure_logging()`` once at process start. Every record becomes one JSON
object per line with ``timestamp``, ``level``, ``logger`` and ``message``; fields
passed through ``extra=`` and exception tracebacks are included when present.
"""

import json
import logging
import os
import sys
from datetime import datetime, timezone

DEFAULT_LOG_LEVEL = "INFO"
UVICORN_LOGGER_NAMES = ("uvicorn", "uvicorn.error", "uvicorn.access")
STANDARD_RECORD_FIELDS = frozenset(logging.makeLogRecord({}).__dict__) | {"message", "asctime", "color_message"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for name, value in record.__dict__.items():
            if name not in STANDARD_RECORD_FIELDS:
                entry.setdefault(name, value)
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        if record.stack_info:
            entry["stack"] = self.formatStack(record.stack_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_logging() -> None:
    """Route every logger, uvicorn's included, through one JSON handler on stdout."""
    root = logging.getLogger()
    if not any(isinstance(existing.formatter, JsonFormatter) for existing in root.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)
    root.setLevel((os.getenv("LOG_LEVEL") or DEFAULT_LOG_LEVEL).upper())
    for name in UVICORN_LOGGER_NAMES:
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
