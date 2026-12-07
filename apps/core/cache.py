"""In-memory and Redis-backed caching with automatic fallback."""

from __future__ import annotations

import asyncio
import json
import random
import threading
import time
from functools import partial
from typing import Any
from urllib.parse import urlparse, urlunparse

from django.conf import settings

from apps.core.log import get_logger

logger = get_logger(__name__)

_redis = None
_redis_available = False
_redis_lock = threading.Lock()
_redis_last_attempt = 0.0
_REDIS_RETRY_INTERVAL = 30.0


def _redact_redis_url(url: str) -> str:
    try:
        parts = urlparse(url)
        if parts.password:
            netloc = parts.hostname or ""
            if parts.port:
                netloc += f":{parts.port}"
            if parts.username:
                netloc = f"{parts.username}:***@{netloc}"
            return urlunparse(parts._replace(netloc=netloc))
    except Exception:
        pass
    import re as _re

    return _re.sub(r"://([^:/@]+):[^@]+@", r"://\1:***@", url)


def _mark_redis_unavailable(reason: Exception | None = None) -> None:
    global _redis, _redis_available
    _redis = None
    _redis_available = False
    if reason:
        logger.warning("Redis operation failed, falling back to in-memory cache: %s", reason)


def _get_redis() -> Any:
    global _redis, _redis_available, _redis_last_attempt
    now = time.time()
    if _redis is not None and _redis_available:
        return _redis
    if now - _redis_last_attempt < _REDIS_RETRY_INTERVAL:
        return None
    with _redis_lock:
        if now - _redis_last_attempt < _REDIS_RETRY_INTERVAL:
            return None
        _redis_last_attempt = now
        try:
            import redis as redis_module

            redis_url = getattr(settings, "REDIS_URL", "") or "redis://localhost:6379/0"
            client = redis_module.from_url(redis_url, socket_timeout=2.0, decode_responses=True)  # type: ignore[no-untyped-call]
            client.ping()
            _redis = client
            _redis_available = True
            logger.info("Redis connected at %s", _redact_redis_url(redis_url))
        except Exception as e:
            _redis = None
            _redis_available = False
            logger.warning("Redis unavailable, falling back to in-memory cache: %s", e)
    return _redis if _redis_available else None


_MISSING: Any = object()
_MISSING_SENTINEL = _MISSING


def _jittered_ttl(base: int, spread: int = 60) -> int:
    try:
        b = int(base)
        s = max(1, min(int(spread), b // 3))
        return max(1, b + random.randint(-s, s))
    except Exception:
        return int(base)


class MemoryCache:
    def __init__(self, default_ttl: int | None = None):
        if default_ttl is None:
            try:
                default_ttl = int(getattr(settings, "CACHE_DEFAULT_TTL", 300))
            except Exception:
                default_ttl = 300
        self._data: dict[str, tuple[Any, float, int]] = {}
        self._default_ttl = default_ttl
        self._lock = threading.Lock()

    def get(self, key: str, default: Any | None = None) -> Any | None:
        with self._lock:
            entry = self._data.get(key)
            if entry:
                value, store_time, ttl = entry
                if time.time() - store_time < ttl:
                    return value
                del self._data[key]
        return default

    def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        with self._lock:
            self._data[key] = (value, time.time(), ttl if ttl is not None else self._default_ttl)
            if len(self._data) > 1000:
                self._evict()

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)

    def _evict(self) -> None:
        now = time.time()
        self._data = {k: v for k, v in self._data.items() if now - v[1] < v[2]}
        if len(self._data) > 1000:
            excess = len(self._data) - 1000
            oldest = sorted(self._data.items(), key=lambda kv: kv[1][1])[:excess]
            for k, _ in oldest:
                self._data.pop(k, None)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


_memory_cache = MemoryCache()
_STR_MARKER = "\x00str\x00"


def _wrap_for_storage(value: Any) -> str:
    if isinstance(value, str):
        return _STR_MARKER + value
    if isinstance(value, bytes):
        return _STR_MARKER + "bytes:" + value.hex()
    try:
        return json.dumps(value, default=str)
    except (TypeError, ValueError):
        return json.dumps(str(value))


def _unwrap_stored(payload: str) -> Any:
    if payload.startswith(_STR_MARKER):
        raw = payload[len(_STR_MARKER) :]
        if raw.startswith("bytes:"):
            try:
                return bytes.fromhex(raw[6:])
            except (ValueError, TypeError):
                return payload
        return raw
    try:
        return json.loads(payload)
    except (ValueError, TypeError):
        return payload


class CacheService:
    def __init__(self, default_ttl: int | None = None) -> None:
        if default_ttl is None:
            try:
                default_ttl = int(getattr(settings, "CACHE_DEFAULT_TTL", 300))
            except Exception:
                default_ttl = 300
        self._default_ttl = default_ttl

    def get(self, key: str, default: Any | None = None) -> Any | None:
        redis = _get_redis()
        if redis:
            try:
                val = redis.get(key)
                if val is not None:
                    return _unwrap_stored(val)
                return default
            except Exception as exc:
                logger.exception("Redis get failed for key: %s", key)
                _mark_redis_unavailable(exc)
        return _memory_cache.get(key, default)

    def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        base = ttl if ttl is not None else self._default_ttl
        ttl = _jittered_ttl(base)
        _memory_cache.set(key, value, ttl)
        redis = _get_redis()
        if redis:
            try:
                payload = _wrap_for_storage(value)
                redis.setex(key, ttl, payload)
            except Exception as exc:
                logger.exception("Redis set failed for key: %s", key)
                _mark_redis_unavailable(exc)

    def delete(self, key: str) -> None:
        _memory_cache.delete(key)
        redis = _get_redis()
        if redis:
            try:
                redis.delete(key)
            except Exception as exc:
                logger.exception("Redis delete failed for key: %s", key)
                _mark_redis_unavailable(exc)

    def clear(self) -> None:
        _memory_cache.clear()
        redis = _get_redis()
        if redis:
            try:
                for pattern in ("cache:*", "ratelimit:*", "fng:*", "seo:*", "blog:*"):
                    try:
                        for key in redis.scan_iter(match=pattern, count=500):
                            try:
                                redis.delete(key)
                            except Exception:
                                logger.exception("Redis delete failed for key: %s", key)
                    except Exception:
                        logger.exception("Redis scan_iter failed for pattern: %s", pattern)
            except Exception:
                logger.exception("Redis clear failed")
                _mark_redis_unavailable()

    async def async_get(self, key: str, default: Any | None = None) -> Any | None:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, partial(self.get, key, default))

    async def async_set(self, key: str, value: Any, ttl: int | None = None) -> None:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, partial(self.set, key, value, ttl))

    async def async_delete(self, key: str) -> None:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, partial(self.delete, key))


_cache_service: CacheService | None = None
_cache_service_lock = threading.Lock()


def get_cache() -> CacheService:
    global _cache_service
    if _cache_service is None:
        with _cache_service_lock:
            if _cache_service is None:
                _cache_service = CacheService()
    return _cache_service


def make_page_etag(key: str, version: str, mtime: float | str = "") -> str:
    """Build a deterministic weak ETag for public HTML responses."""
    import hashlib

    raw = f"{key}:{mtime}:{version}".encode()
    return 'W/"' + hashlib.sha1(raw).hexdigest()[:32] + '"'


def vary_on_hx_request(response: Any) -> None:
    """Ensure CDN/browser caches separate HTMX partial fragments from full SSR pages."""
    existing = response.get("Vary", "")
    parts = [p.strip() for p in existing.split(",") if p.strip()] if existing else []
    if not any(p.lower() == "hx-request" for p in parts):
        parts.append("HX-Request")
        response["Vary"] = ", ".join(parts)


def apply_public_html_cache_headers(
    response: Any,
    etag: str | None = None,
    *,
    date_str: str | None = None,
    mtime: float | None = None,
) -> None:
    """Apply consistent CDN/browser conditional-GET cache headers to public SSR HTML."""
    from datetime import UTC, datetime
    from email.utils import formatdate

    response["Cache-Control"] = "public, max-age=0, s-maxage=300, stale-while-revalidate=86400, must-revalidate"
    if etag:
        response["ETag"] = etag
    if date_str:
        try:
            dt = datetime.strptime(date_str.strip(), "%Y-%m-%d").replace(tzinfo=UTC)
            response["Last-Modified"] = formatdate(dt.timestamp(), usegmt=True)
            return
        except Exception:
            pass
    if mtime and mtime > 0:
        import contextlib

        with contextlib.suppress(Exception):
            response["Last-Modified"] = formatdate(float(mtime), usegmt=True)
