"""Gunicorn config for StoryBrain AI (Django WSGI via gthread workers).

Env:
    HOST, PORT, WORKERS (0=auto: cores+1, capped), WORKERS_PER_CORE, THREADS,
    MAX_AUTO_WORKERS, MAX_REQUESTS, MAX_REQUESTS_JITTER, WORKER_CONNECTIONS,
    LOG_LEVEL, TIMEOUT, GRACEFUL_TIMEOUT, KEEP_ALIVE, WORKER_TMP_DIR,
    FORWARDED_ALLOW_IPS, PROXY_ALLOW_IPS, PRELOAD_APP, GUNICORN_ACCESS_LOG.
"""

import logging
import multiprocessing
import os

log = logging.getLogger(__name__)

host: str = os.getenv("HOST", "127.0.0.1")
port: str = os.getenv("PORT", "8090")
bind: str = f"{host}:{port}"


def _safe_int(name: str, default: int) -> int:
    """Parse int env without crashing master on empty/garbage values."""
    try:
        raw = os.getenv(name, "")
        if raw is None or str(raw).strip() == "":
            return default
        return int(float(str(raw).strip()))
    except (ValueError, TypeError):
        log.warning("Invalid %s=%r, using default %d", name, os.getenv(name), default)
        return default


cores: int = multiprocessing.cpu_count()
workers_per_core: float = float(os.getenv("WORKERS_PER_CORE", "1") or 1)
default_web_concurrency: float = workers_per_core * cores + 1
# WORKERS=0 / unset / any value <= 0 means "auto": cores + 1, capped below.
_requested_workers: int = _safe_int("WORKERS", 0)
# Shared 8 GB VPS (PHP-FPM + MySQL + rembg/onnx): do not let "auto" spawn
# cores+1 fat workers and OOM the box. Override with WORKERS for exact control.
max_auto_workers: int = _safe_int("MAX_AUTO_WORKERS", 4)
if _requested_workers <= 0:
    web_concurrency: int = int(default_web_concurrency)
else:
    web_concurrency = _requested_workers
# If WORKERS is explicitly configured, honor it. When auto (WORKERS=0), floor
# at 2 workers for redundancy and cap at max_auto_workers.
if _requested_workers > 0:
    workers: int = _requested_workers
else:
    workers: int = min(max(int(web_concurrency), 2), max_auto_workers)

worker_class: str = os.getenv("WORKER_CLASS", "gthread")
threads: int = _safe_int("THREADS", 4)
# Recycle workers to bound memory after rembg/onnx runs. Tunable so a small
# VPS can recycle sooner (e.g. 500) without editing this file.
max_requests: int = _safe_int("MAX_REQUESTS", 800)
max_requests_jitter: int = _safe_int("MAX_REQUESTS_JITTER", 150)
worker_connections: int = _safe_int("WORKER_CONNECTIONS", 1000)
# Fork-per-worker after import; False keeps each worker's ML state independent.
preload_app: bool = os.getenv("PRELOAD_APP", "0") == "1"
loglevel: str = os.getenv("LOG_LEVEL", "info").lower()

# Nginx already logs every request; keep gunicorn's own access log off unless
# explicitly enabled to avoid doubling journald volume.
accesslog = None if os.getenv("GUNICORN_ACCESS_LOG", "0") == "0" else "-"
errorlog: str = "-"

timeout: int = _safe_int(
    "TIMEOUT", 320
)  # MUST stay > JobService task_timeout (90s). 320s allows rembg/prophet cold starts.
keepalive: int = _safe_int("KEEP_ALIVE", 5)
# Keep GRACEFUL_TIMEOUT close to TIMEOUT (300 vs 320) so graceful reloads
# (SIGTERM/HUP) let in-flight requests finish; a small value (e.g. 110) would
# kill long ML tasks early and cause 502s on deploy.
graceful_timeout: int = _safe_int("GRACEFUL_TIMEOUT", 300)
# Gunicorn heartbeat files are tiny. PrivateTmp=true gives the service its own
# /tmp, which is always writable; override with WORKER_TMP_DIR=/dev/shm.
worker_tmp_dir: str = os.getenv("WORKER_TMP_DIR", "/tmp")
limit_request_line: int = 8190
limit_request_fields: int = 100

# SECURITY: "*" trusts any X-Forwarded-For sender, allowing IP spoofing of
# internal-guarded endpoints (/metrics, /api/analytics/top). In production set
# FORWARDED_ALLOW_IPS to your trusted reverse proxy only, e.g. "127.0.0.1".
forwarded_allow_ips: str = os.getenv("FORWARDED_ALLOW_IPS", "127.0.0.1")
proxy_allow_ips: str = os.getenv("PROXY_ALLOW_IPS", "127.0.0.1")


def on_starting(server) -> None:
    """Log bind summary on master start (no basicConfig at import)."""
    log.info(
        "Starting server: %s | workers=%d | loglevel=%s | timeout=%s",
        bind,
        workers,
        loglevel,
        timeout,
    )
