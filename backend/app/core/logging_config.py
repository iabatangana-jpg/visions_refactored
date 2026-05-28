"""
Visions Talents — Structured Logging
======================================
Affordable, production-grade logging that:
  - Writes JSON lines (one log event per line)
  - Rotates log files daily, keeps 14 days
  - Never logs sensitive data (passwords, tokens, NID, TIN)
  - Tags every request with a unique request_id for tracing
  - Costs nothing extra (writes to disk, not a paid service)

To view logs:
  docker compose exec api tail -f /app/logs/app.log
  docker compose exec api grep "ERROR" /app/logs/app.log

To search for a specific employer:
  docker compose exec api grep "employer_id=5" /app/logs/app.log
"""

import json
import logging
import logging.handlers
import os
import sys
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone

# ── Request ID context var (set per request in middleware) ────────────────────
request_id_var: ContextVar[str] = ContextVar("request_id", default="")


# ── Sensitive field patterns to scrub from logs ───────────────────────────────
_SENSITIVE_KEYS = {
    "password", "password_hash", "token", "access_token", "refresh_token",
    "secret_key", "tin_number", "rssb_number", "nid", "nid_encrypted",
    "tin_number_encrypted", "rssb_number_encrypted", "authorization",
}

def _scrub(obj, depth=0):
    """Recursively scrub sensitive keys from dicts before logging."""
    if depth > 5:
        return obj
    if isinstance(obj, dict):
        return {
            k: "***REDACTED***" if k.lower() in _SENSITIVE_KEYS else _scrub(v, depth+1)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_scrub(i, depth+1) for i in obj]
    return obj


# ── JSON log formatter ────────────────────────────────────────────────────────

class JSONFormatter(logging.Formatter):
    """
    Formats each log record as a single JSON line.
    Every line contains: timestamp, level, message, module,
    request_id (if in a request context), and any extra fields.
    """

    def format(self, record: logging.LogRecord) -> str:
        log_entry = {
            "ts":         datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
            "level":      record.levelname,
            "logger":     record.name,
            "msg":        record.getMessage(),
            "module":     record.module,
            "line":       record.lineno,
        }

        # Add request_id if available
        rid = request_id_var.get("")
        if rid:
            log_entry["request_id"] = rid

        # Add any extra fields passed to logger.info(..., extra={...})
        extra_keys = set(record.__dict__) - {
            "name", "msg", "args", "created", "filename", "funcName",
            "levelname", "levelno", "lineno", "module", "msecs",
            "message", "pathname", "process", "processName",
            "relativeCreated", "stack_info", "thread", "threadName",
            "exc_info", "exc_text",
        }
        for key in extra_keys:
            val = getattr(record, key)
            if not callable(val):
                log_entry[key] = _scrub(val)

        # Add exception info if present (but not the full traceback in prod)
        if record.exc_info:
            exc_type = record.exc_info[0]
            log_entry["exception_type"] = exc_type.__name__ if exc_type else "Unknown"
            # Full traceback only in non-production
            if os.getenv("ENVIRONMENT") != "production":
                log_entry["traceback"] = self.formatException(record.exc_info)

        return json.dumps(log_entry, default=str)


# ── Setup function — call once at startup ─────────────────────────────────────

def setup_logging():
    """
    Configure application-wide logging.
    Call this once at the start of main.py.

    Log files:
      /app/logs/app.log     — all INFO+ messages, rotates daily, 14 days kept
      /app/logs/error.log   — ERROR+ only, rotates daily, 30 days kept

    In development (ENVIRONMENT != production), also logs to stdout.
    """
    log_dir  = os.getenv("LOG_DIR", "/app/logs")
    log_level = os.getenv("LOG_LEVEL", "INFO").upper()

    os.makedirs(log_dir, exist_ok=True)

    formatter = JSONFormatter()

    # ── File handler: all messages ──────────────────────────────────────
    app_handler = logging.handlers.TimedRotatingFileHandler(
        filename=os.path.join(log_dir, "app.log"),
        when="midnight",
        backupCount=14,          # 14 days — ~5MB/day at normal volume
        encoding="utf-8",
    )
    app_handler.setFormatter(formatter)
    app_handler.setLevel(log_level)

    # ── File handler: errors only ────────────────────────────────────────
    err_handler = logging.handlers.TimedRotatingFileHandler(
        filename=os.path.join(log_dir, "error.log"),
        when="midnight",
        backupCount=30,          # 30 days for errors
        encoding="utf-8",
    )
    err_handler.setFormatter(formatter)
    err_handler.setLevel(logging.ERROR)

    # ── Console handler (dev only) ───────────────────────────────────────
    handlers = [app_handler, err_handler]
    if os.getenv("ENVIRONMENT", "development") != "production":
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(formatter)
        console.setLevel(log_level)
        handlers.append(console)

    # ── Root logger ──────────────────────────────────────────────────────
    root = logging.getLogger()
    root.setLevel(log_level)
    for h in handlers:
        root.addHandler(h)

    # Silence noisy third-party loggers
    for noisy in ["uvicorn.access", "sqlalchemy.engine", "passlib"]:
        logging.getLogger(noisy).setLevel(logging.WARNING)

    logging.getLogger("uvicorn.error").setLevel(logging.INFO)

    logging.getLogger(__name__).info(
        "Logging configured",
        extra={"log_dir": log_dir, "log_level": log_level}
    )


# ── Request logging middleware helper ─────────────────────────────────────────

class RequestLogger:
    """
    Logs every incoming request and its outcome.
    Attach as FastAPI middleware.
    Usage: app.middleware("http")(RequestLogger.log_requests)
    """

    logger = logging.getLogger("visions.requests")

    @staticmethod
    async def log_requests(request, call_next):
        rid       = str(uuid.uuid4())[:8]
        token     = request_id_var.set(rid)
        start     = time.perf_counter()

        RequestLogger.logger.info(
            f"{request.method} {request.url.path}",
            extra={
                "request_id": rid,
                "method":     request.method,
                "path":       request.url.path,
                "ip":         request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
                              or (request.client.host if request.client else "unknown"),
            }
        )

        try:
            response = await call_next(request)
        except Exception as exc:
            RequestLogger.logger.error(
                f"Unhandled exception on {request.method} {request.url.path}",
                exc_info=True,
                extra={"request_id": rid},
            )
            raise
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000)
            request_id_var.reset(token)

        level = logging.WARNING if response.status_code >= 400 else logging.INFO
        RequestLogger.logger.log(
            level,
            f"{response.status_code} {request.method} {request.url.path} {duration_ms}ms",
            extra={
                "request_id":  rid,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            }
        )
        return response
