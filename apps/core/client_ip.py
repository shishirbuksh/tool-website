"""Resolve the visitor's real IP through the Cloudflare -> Nginx -> Gunicorn chain.

Why this exists
---------------
Nginx sets ``X-Real-IP`` from ``$remote_addr``. Behind Cloudflare that value is
the *edge* address, not the visitor: thousands of unrelated users share one edge
IP, so per-IP rate limiting collapses into a handful of shared buckets and
any client that rotates its own IP can bypass the limit by keeping the edge IP
constant.

Cloudflare sends the true address in ``CF-Connecting-IP``, but that header is
trivial to spoof when the origin is reachable directly (which is exactly the
case while the firewall rule is missing). The only safe rule is:

* trust ``CF-Connecting-IP`` **only** when the hop in front of us is a
  Cloudflare edge address or an explicitly configured proxy;
* otherwise fall back to what Nginx observed (``X-Real-IP``), and to the socket
  peer for direct/untrusted connections.

Ranges come from https://www.cloudflare.com/ips/ (keep in sync there) and can be
extended at runtime through ``CLOUDFLARE_EXTRA_CIDRS`` (another CDN, a load
balancer, ...). Extra trusted proxies go in ``TRUSTED_PROXY_CIDRS``; loopback
is always trusted because it cannot be spoofed over the network.
"""

from __future__ import annotations

import functools
import ipaddress
from typing import Any

from django.conf import settings

_Address = ipaddress.IPv4Address | ipaddress.IPv6Address
_Network = ipaddress.IPv4Network | ipaddress.IPv6Network

# https://www.cloudflare.com/ips-v4 and https://www.cloudflare.com/ips-v6
CLOUDFLARE_CIDRS: tuple[str, ...] = (
    # IPv4
    "173.245.48.0/20",
    "103.21.244.0/22",
    "103.22.200.0/22",
    "103.31.4.0/22",
    "141.101.64.0/18",
    "108.162.192.0/18",
    "190.93.240.0/20",
    "188.114.96.0/20",
    "197.234.240.0/22",
    "198.41.128.0/17",
    "162.158.0.0/15",
    "104.16.0.0/13",
    "104.24.0.0/14",
    "172.64.0.0/13",
    "131.0.72.0/22",
    # IPv6
    "2400:cb00::/32",
    "2606:4700::/32",
    "2803:f800::/32",
    "2405:b500::/32",
    "2405:8100::/32",
    "2a06:98c0::/29",
    "2c0f:f248::/32",
)


def _parse(value: object) -> _Address | None:
    """Parse a header/socket value into an ipaddress object, or ``None``."""
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate or len(candidate) > 64:
        return None
    # Tolerate common proxy formats: "[::1]:443", "1.2.3.4:5678", "fe80::1%eth0".
    if candidate.startswith("["):
        end = candidate.find("]")
        candidate = candidate[1:end] if end > 0 else candidate[1:]
    if "%" in candidate:
        candidate = candidate.split("%", 1)[0]
    if candidate.count(":") == 1 and "." in candidate:  # IPv4 with a port
        candidate = candidate.split(":", 1)[0]
    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        return None


def _setting_cidrs(name: str) -> tuple[str, ...]:
    raw = getattr(settings, name, ()) or ()
    return tuple(c for c in raw if isinstance(c, str) and c.strip())


@functools.lru_cache(maxsize=16)
def _networks(cidrs: tuple[str, ...]) -> tuple[_Network, ...]:
    nets: list[_Network] = [ipaddress.ip_network(c) for c in CLOUDFLARE_CIDRS]
    for cidr in cidrs:
        try:
            nets.append(ipaddress.ip_network(cidr.strip(), strict=False))
        except ValueError:
            continue
    return tuple(nets)


@functools.lru_cache(maxsize=16)
def _proxy_networks(cidrs: tuple[str, ...]) -> tuple[_Network, ...]:
    nets: list[_Network] = []
    for cidr in cidrs:
        try:
            nets.append(ipaddress.ip_network(cidr.strip(), strict=False))
        except ValueError:
            continue
    return tuple(nets)


def _as_address(value: object) -> _Address | None:
    if isinstance(value, ipaddress.IPv4Address | ipaddress.IPv6Address):
        return value
    return _parse(value)


def is_cloudflare_ip(value: object) -> bool:
    """True when ``value`` is an address inside a Cloudflare edge range."""
    ip = _as_address(value)
    if ip is None:
        return False
    return any(ip in net for net in _networks(_setting_cidrs("CLOUDFLARE_EXTRA_CIDRS")) if net.version == ip.version)


def is_trusted_proxy(value: object) -> bool:
    """True when ``value`` may legitimately set forwarding headers."""
    ip = _as_address(value)
    if ip is None:
        return False
    if ip.is_loopback:
        return True
    return any(ip in net for net in _proxy_networks(_setting_cidrs("TRUSTED_PROXY_CIDRS")) if net.version == ip.version)


def _is_public(ip: _Address) -> bool:
    """A routable, unicast address - Cloudflare never reports anything else."""
    return ip.is_global and not ip.is_multicast


def get_client_ip(request: Any) -> str:
    """Return the visitor IP, or the best trusted fallback, as a string."""
    cached = getattr(request, "_resolved_client_ip", None)
    if cached:
        return str(cached)

    meta = request.META
    peer = _parse(meta.get("REMOTE_ADDR"))
    if peer is None:
        ip = "unknown"
        request._resolved_client_ip = ip
        return ip

    # A direct connection from an arbitrary address: every forwarding header is
    # attacker-controlled, so the socket peer is the only truth.
    if not (is_trusted_proxy(peer) or is_cloudflare_ip(peer)):
        ip = str(peer)
        request._resolved_client_ip = ip
        return ip

    real = _parse(meta.get("HTTP_X_REAL_IP"))
    if real is not None and not real.is_loopback and not is_cloudflare_ip(real):
        # Nginx already resolved the visitor: either there is no CDN in front,
        # or ngx_http_realip_module rewrote $remote_addr from CF-Connecting-IP.
        ip = str(real)
    elif getattr(settings, "TRUST_CLOUDFLARE", True):
        cf = _parse(meta.get("HTTP_CF_CONNECTING_IP"))
        if cf is not None and _is_public(cf):
            ip = str(cf)
        elif real is not None:
            ip = str(real)
        else:
            ip = str(peer)
    elif real is not None:
        ip = str(real)
    else:
        ip = str(peer)

    request._resolved_client_ip = ip
    return ip


def is_internal_request(request: Any) -> bool:
    """True when the request really originates on this host (ops endpoints)."""
    ip = _parse(get_client_ip(request))
    return bool(ip is not None and (ip.is_loopback or ip.is_unspecified))
