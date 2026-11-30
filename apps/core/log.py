"""JSON logging with contextvars-based request ID propagation."""

from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import sys
from datetime import UTC, datetime

_request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        msg = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if isinstance(record.exc_info, (list, tuple)) and record.exc_info[0]:
            msg["exception"] = self.formatException(record.exc_info)
        rid = getattr(record, "request_id", "") or _request_id_var.get()
        if rid:
            msg["request_id"] = rid
        return json.dumps(msg, default=str)


class RequestIDFilter(logging.Filter):
    """Attach the current request id to every record (no-op outside a request)."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = _request_id_var.get()
        return True


class SecretRedactionFilter(logging.Filter):
    """Redact secrets and URL credentials before a record reaches a handler."""

    _PATTERNS = (
        (
            re.compile(
                r"(?i)\b(SECRET_KEY|SECRET|SMTP_PASS|REDIS_URL|API[_-]?KEY|TOKEN|PASSWORD)\s*[=:]\s*\S+"
            ),
            r"\1=***",
        ),
        (re.compile(r"(https?://)[^:@/\s]+:[^@/\s]+@"), r"\1***:***@"),
    )

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True
        redacted = msg
        for pattern, replacement in self._PATTERNS:
            redacted = pattern.sub(replacement, redacted)
        if redacted != msg:
            record.msg = redacted
            record.args = ()
        return True


def setup_logging(force: bool = False) -> None:
    level_name = os.environ.get("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JSONFormatter())

    root = logging.getLogger()
    root.setLevel(level)
    if force:
        root.handlers.clear()
        root.addHandler(handler)
    elif not root.handlers:
        root.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def set_request_id(request_id: str) -> contextvars.Token:
    return _request_id_var.set(request_id)


def reset_request_id(token: contextvars.Token) -> None:
    _request_id_var.reset(token)


def get_request_id() -> str:
    return _request_id_var.get()
