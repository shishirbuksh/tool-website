"""HTTP proxy service with DNS-level private-IP blocking, request/response size caps, and header sanitization."""

import asyncio
import concurrent.futures
import contextlib
import ipaddress
import socket
import threading
import time
from typing import Any
from urllib.parse import urljoin, urlparse

import requests

from apps.core.exceptions import ServiceError, ValidationException

_proxy_executor = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="proxy_io")
_original_getaddrinfo = socket.getaddrinfo
_dns_local = threading.local()

# Explicit deny-list (belt) plus `not is_global` (braces) so new IANA special
# ranges cannot silently become SSRF targets. Over-blocking a handful of
# anycast addresses is acceptable for a public URL fetcher.
_BLOCKED_V4 = tuple(
    ipaddress.ip_network(net)
    for net in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",  # CGNAT
        "127.0.0.0/8",
        "169.254.0.0/16",  # link-local + cloud metadata
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",  # multicast
        "240.0.0.0/4",  # reserved
    )
)
_BLOCKED_V6 = tuple(
    ipaddress.ip_network(net)
    for net in (
        "::/128",
        "::1/128",
        "64:ff9b::/96",  # IPv4-mapped translation
        "100::/64",
        "2001:db8::/32",
        "fc00::/7",  # unique local
        "fe80::/10",  # link-local
        "ff00::/8",  # multicast
    )
)


def _patched_getaddrinfo(
    host: Any,
    port: Any,
    family: int = 0,
    type: int = 0,
    proto: int = 0,
    flags: int = 0,
) -> list[tuple[Any, ...]]:
    forced_ip = getattr(_dns_local, "forced_ip", None)
    target_host = getattr(_dns_local, "target_host", None)
    if forced_ip and host == target_host:
        # Preserve address family: IPv6 literals need AF_INET6 + 4-tuple sockaddr.
        # DNS-pinned IP was validated before; this prevents TOCTOU rebinding.
        port_num = port
        if isinstance(port, str):
            try:
                port_num = int(port)
            except ValueError:
                try:
                    port_num = socket.getservbyname(port)
                except OSError:
                    port_num = 0
        try:
            ip_obj = ipaddress.ip_address(forced_ip)
            if isinstance(ip_obj, ipaddress.IPv6Address):
                return [(socket.AF_INET6, type, proto, "", (forced_ip, port_num, 0, 0))]
        except ValueError:
            pass
        return [(socket.AF_INET, type, proto, "", (forced_ip, port_num))]
    return _original_getaddrinfo(host, port, family, type, proto, flags)


socket.getaddrinfo = _patched_getaddrinfo


class ProxyService:
    def __init__(self, settings: Any = None) -> None:
        self.settings = settings
        self._dns_cache: dict[str, tuple[str | None, float]] = {}
        self._dns_ttl = 300
        self._dns_maxsize = 100
        self._lock = threading.Lock()

    def _is_blocked_ip(self, ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
        # Defense-in-depth: unwrap IPv4-mapped IPv6 (e.g. ::ffff:127.0.0.1, ::ffff:169.254.169.254)
        if isinstance(ip_obj, ipaddress.IPv6Address) and getattr(ip_obj, "ipv4_mapped", None) is not None:
            mapped = ip_obj.ipv4_mapped
            assert mapped is not None
            ip_obj = mapped
        # Explicit deny-list first (belt), then fail-closed on anything that is
        # not globally routable (braces) so new IANA special ranges cannot slip
        # through. Over-blocking a few anycast ranges is fine for a URL fetcher.
        networks = _BLOCKED_V4 if isinstance(ip_obj, ipaddress.IPv4Address) else _BLOCKED_V6
        if any(ip_obj in network for network in networks):
            return True
        return not ip_obj.is_global

    def _resolve_cached(self, hostname: str) -> str | None:
        # Normalize: strip brackets (IPv6 literals) + trailing dot.
        host = (hostname or "").strip().strip("[]").rstrip(".")
        if not host:
            return None
        # Explicit 0.0.0.0 / unspecified fast-path (decimal/octal bypass attempts
        # like 0x7f.0.0.1 still go through getaddrinfo below and get blocked there).
        if host == "0.0.0.0":
            now = time.time()
            with self._lock:
                self._dns_cache[hostname] = (None, now)
            return None
        now = time.time()
        with self._lock:
            cached = self._dns_cache.get(hostname)
        if cached and now - cached[1] < self._dns_ttl:
            return cached[0]
        # IP-literal fast path (v4 + v6): no DNS, validate directly.
        try:
            literal = ipaddress.ip_address(host)
            if self._is_blocked_ip(literal):
                with self._lock:
                    self._dns_cache[hostname] = (None, now)
                return None
            with self._lock:
                self._dns_cache[hostname] = (str(literal), now)
                self._evict_dns_cache()
            return str(literal)
        except ValueError:
            pass
        try:
            # Use getaddrinfo (not gethostbyname) so IPv6 AAAA records are
            # resolved and validated too; block if ANY returned addr is blocked.
            infos = socket.getaddrinfo(host, None, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM)
            if not infos:
                raise socket.gaierror("no addr")
            first_ip: str | None = None
            for _fam, _t, _p, _c, sockaddr in infos:
                ip_str = sockaddr[0]
                try:
                    ip_obj = ipaddress.ip_address(ip_str)
                except ValueError:
                    continue
                if self._is_blocked_ip(ip_obj):
                    with self._lock:
                        self._dns_cache[hostname] = (None, now)
                    return None
                if first_ip is None:
                    first_ip = ip_str
            if first_ip is None:
                raise socket.gaierror("no valid addr")
            with self._lock:
                self._dns_cache[hostname] = (first_ip, now)
                self._evict_dns_cache()
            return first_ip
        except socket.gaierror:
            with self._lock:
                self._dns_cache[hostname] = (None, now)
            return None

    def _evict_dns_cache(self) -> None:
        if len(self._dns_cache) <= self._dns_maxsize:
            return
        sorted_items = sorted(self._dns_cache.items(), key=lambda x: x[1][1])
        self._dns_cache = dict(sorted_items[self._dns_maxsize // 2 :])

    def execute_sync(
        self,
        url: str,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        body: str | None = None,
    ) -> dict[str, Any]:
        """Execute an SSRF-validated HTTP request synchronously (safe for Django WSGI threads)."""
        _max_redirects = 3
        parsed_url = urlparse(url)
        scheme = parsed_url.scheme
        hostname = parsed_url.hostname
        if not hostname:
            raise ValidationException("Invalid URL: missing hostname")
        if scheme not in ("http", "https"):
            raise ValidationException("Only http and https URLs are allowed")
        if parsed_url.username or parsed_url.password:
            raise ValidationException("URLs with embedded credentials are not allowed")
        if body and len(body) > 512_000:
            raise ValidationException("Request body exceeds 512KB limit")

        def _strip(v: str) -> str:
            return v.replace("\r", "").replace("\n", "").replace("\x00", "")

        headers_cleaned = {
            _strip(k): _strip(v)
            for k, v in (headers or {}).items()
            # Strip credentials + Host: forwarding user-supplied Host enables
            # cache-poisoning/SSRF quirks; requests sets Host from URL instead.
            if k.lower() not in ("authorization", "cookie", "host")
        }
        # Provide browser-grade defaults so public websites do not reject crawler/analyzer requests
        headers_cleaned.setdefault(
            "User-Agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 (compatible; StoryBrainAI/1.0; +https://www.storybrainai.com)",
        )
        headers_cleaned.setdefault("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8")
        headers_cleaned.setdefault("Accept-Language", "en-US,en;q=0.9")

        current_url = url
        current_method = method.upper()
        current_data: bytes | None = body.encode("utf-8") if body else None
        response = None
        start_time = time.time()

        _max_resp = 5_000_000

        for _redirect in range(_max_redirects + 1):
            parsed_current = urlparse(current_url)
            cur_scheme = parsed_current.scheme
            cur_host = parsed_current.hostname
            if not cur_host:
                raise ValidationException("Invalid URL: missing hostname")
            if cur_scheme not in ("http", "https"):
                raise ValidationException("Only http and https URLs are allowed")
            if parsed_current.username or parsed_current.password:
                raise ValidationException("URLs with embedded credentials are not allowed")

            ip = self._resolve_cached(cur_host)
            if ip is None:
                raise ValidationException("Access to internal networks is forbidden.")
            # Validate port AFTER SSRF check so private-IP probes report
            # "internal" (tests + security clarity) rather than port errors.
            try:
                port = parsed_current.port
            except ValueError:
                raise ValidationException("Invalid port in URL") from None
            if port is not None and port not in (80, 443):
                raise ValidationException("Only ports 80/443 allowed")

            # Do NOT forward/set Host manually — requests derives it from the URL.
            kwargs = {
                "method": current_method,
                "url": current_url,
                "headers": headers_cleaned,
                "timeout": 15.0,
                "verify": True,
                "allow_redirects": False,
                "stream": True,
            }
            if current_data:
                kwargs["data"] = current_data

            host_val: str = cur_host
            ip_val: str = ip

            def _make_request(
                kw: dict[str, Any] = kwargs,
                h: str = host_val,
                pinned: str = ip_val,
            ) -> requests.Response:
                _dns_local.target_host = h
                _dns_local.forced_ip = pinned
                try:
                    resp = requests.request(**kw)
                    try:
                        # Content-Length pre-check before reading body.
                        cl = resp.headers.get("Content-Length")
                        if cl is not None:
                            try:
                                if int(str(cl).strip()) > _max_resp:
                                    resp.close()
                                    raise ValidationException("Response exceeds 5MB limit")
                            except ValidationException:
                                raise
                            except (ValueError, TypeError):
                                pass
                        # Cap body via iter_content (never buffer unbounded).
                        chunks: list[bytes] = []
                        total = 0
                        truncated = False
                        for chunk in resp.iter_content(chunk_size=64 * 1024):
                            if not chunk:
                                continue
                            if total + len(chunk) > _max_resp:
                                truncated = True
                                # Keep only up to cap.
                                remaining = _max_resp - total
                                if remaining > 0:
                                    chunks.append(chunk[:remaining])
                                break
                            total += len(chunk)
                            chunks.append(chunk)
                        body_bytes = b"".join(chunks)
                        resp._capped_body = body_bytes  # type: ignore[attr-defined]
                        resp._truncated = truncated  # type: ignore[attr-defined]
                        with contextlib.suppress(Exception):
                            resp.close()
                        return resp
                    except ValidationException:
                        with contextlib.suppress(Exception):
                            resp.close()
                        raise
                    except Exception:
                        with contextlib.suppress(Exception):
                            resp.close()
                        raise
                finally:
                    # Clear thread-local pin so pooled threads never leak
                    # a stale forced IP into an unrelated request.
                    _dns_local.target_host = None
                    _dns_local.forced_ip = None

            try:
                response = _make_request()
            except ValidationException:
                raise
            except requests.exceptions.Timeout:
                raise ServiceError("Request timed out after 15 seconds", status_code=502) from None
            except requests.exceptions.ConnectionError:
                raise ServiceError("Failed to connect to the remote server", status_code=502) from None
            except requests.exceptions.RequestException:
                raise ServiceError("Request failed", status_code=502) from None
            except Exception:
                raise ServiceError("An unexpected error occurred", status_code=502) from None
            finally:
                # Defense-in-depth: ensure no pin leaks if executor reuses thread
                # after an unexpected throw before _make_request ran.
                try:
                    _dns_local.target_host = None
                    _dns_local.forced_ip = None
                except Exception:
                    pass

            # Manual redirect handling (allow_redirects=False above): follow max
            # _max_redirects, re-validating SSRF/scheme/port on each hop.
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get("Location")
                if location:
                    if _redirect >= _max_redirects:
                        raise ValidationException("Too many redirects")
                    next_url = urljoin(current_url, location)
                    nxt = urlparse(next_url)
                    if nxt.scheme not in ("http", "https") or not nxt.hostname:
                        raise ValidationException("Invalid redirect target")
                    current_url = next_url
                    if response.status_code in (301, 302, 303) and current_method != "HEAD":
                        current_method = "GET"
                        current_data = None
                    continue

            end_time = time.time()

            raw_body: bytes = getattr(response, "_capped_body", b"")
            truncated = bool(getattr(response, "_truncated", False))
            try:
                body_content = raw_body.decode("utf-8", errors="replace")
            except Exception:
                body_content = ""
            if truncated:
                body_content = body_content[:_max_resp] + "\n[truncated: response exceeds 5MB limit]"

            # Drop Set-Cookie (session fixation via proxied cookies).
            resp_headers = {k: v for k, v in response.headers.items() if k.lower() != "set-cookie"}

            return {
                "status": "success",
                "status_code": response.status_code,
                "time_ms": int((end_time - start_time) * 1000),
                "size_bytes": len(raw_body),
                "headers": resp_headers,
                "body": body_content,
            }
        raise ServiceError("An unexpected error occurred") from None

    async def execute(
        self,
        url: str,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        body: str | None = None,
    ) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            _proxy_executor,
            lambda: self.execute_sync(url=url, method=method, headers=headers, body=body),
        )
