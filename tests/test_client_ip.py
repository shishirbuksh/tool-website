"""Tests for real-client-IP resolution behind Cloudflare."""

from __future__ import annotations

import pytest
from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory

from apps.core.client_ip import (
    get_client_ip,
    is_cloudflare_ip,
    is_internal_request,
    is_trusted_proxy,
)

CF_EDGE_V4 = "104.16.1.1"
CF_EDGE_V4_B = "104.16.1.2"
CF_EDGE_V6 = "2606:4700:10::6810:0"
# Real globally-routable addresses: Cloudflare only ever reports those, and
# documentation ranges (203.0.113.0/24, 198.51.100.0/24) are correctly rejected.
VISITOR = "93.184.216.34"
VISITOR_B = "151.101.1.140"


@pytest.mark.parametrize(
    "value",
    [CF_EDGE_V4, CF_EDGE_V6, "172.64.0.1", "173.245.48.5", "2a06:98c0::1"],
)
def test_cloudflare_ranges_are_recognised(value):
    assert is_cloudflare_ip(value) is True


@pytest.mark.parametrize("value", ["8.8.8.8", "1.1.1.1", "203.0.113.9", "", None, "nope", "999.1.1.1"])
def test_non_cloudflare_addresses_are_rejected(value):
    assert is_cloudflare_ip(value) is False


def test_loopback_is_a_trusted_proxy():
    assert is_trusted_proxy("127.0.0.1") is True
    assert is_trusted_proxy("::1") is True
    assert is_trusted_proxy("8.8.8.8") is False


def _request(**meta):
    return RequestFactory().get("/", **meta)


def test_cloudflare_peer_uses_cf_connecting_ip():
    req = _request(REMOTE_ADDR=CF_EDGE_V4, HTTP_CF_CONNECTING_IP=VISITOR)
    assert get_client_ip(req) == VISITOR


def test_plain_nginx_sets_x_real_ip_to_edge_ip():
    # Nginx: proxy_set_header X-Real-IP $remote_addr; $remote_addr is Cloudflare.
    req = _request(
        REMOTE_ADDR="127.0.0.1",
        HTTP_X_REAL_IP=CF_EDGE_V4,
        HTTP_CF_CONNECTING_IP=VISITOR,
    )
    assert get_client_ip(req) == VISITOR


def test_nginx_realip_module_resolves_visitor_already():
    # set_real_ip_from <cloudflare>; real_ip_header CF-Connecting-IP;
    req = _request(
        REMOTE_ADDR="127.0.0.1",
        HTTP_X_REAL_IP=VISITOR,
        HTTP_CF_CONNECTING_IP=VISITOR,
    )
    assert get_client_ip(req) == VISITOR


def test_direct_connection_cannot_spoof_cf_connecting_ip():
    # Attacker hits the origin IP directly and forges both headers.
    req = _request(
        REMOTE_ADDR="45.33.32.156",
        HTTP_X_REAL_IP="10.0.0.5",
        HTTP_CF_CONNECTING_IP="1.2.3.4",
    )
    assert get_client_ip(req) == "45.33.32.156"


def test_private_cf_header_is_ignored():
    req = _request(REMOTE_ADDR=CF_EDGE_V4, HTTP_CF_CONNECTING_IP="10.0.0.1")
    assert get_client_ip(req) == CF_EDGE_V4


def test_invalid_cf_header_falls_back_to_real_ip():
    req = _request(
        REMOTE_ADDR="127.0.0.1",
        HTTP_X_REAL_IP=VISITOR,
        HTTP_CF_CONNECTING_IP="not-an-ip",
    )
    assert get_client_ip(req) == VISITOR


def test_no_headers_returns_loopback():
    assert get_client_ip(_request(REMOTE_ADDR="127.0.0.1")) == "127.0.0.1"


def test_ipv6_port_and_brackets_are_tolerated():
    req = _request(REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="[2606:4700:10::6810:0]:443")
    # Edge address with no visitor header: keep the (trusted) edge.
    assert get_client_ip(req) == "2606:4700:10::6810:0"


def test_real_ip_is_cached_per_request():
    req = _request(REMOTE_ADDR=CF_EDGE_V4, HTTP_CF_CONNECTING_IP=VISITOR)
    assert get_client_ip(req) == VISITOR
    req.META["HTTP_CF_CONNECTING_IP"] = VISITOR_B
    assert get_client_ip(req) == VISITOR


def test_internal_request_only_for_loopback_clients():
    assert is_internal_request(_request(REMOTE_ADDR="127.0.0.1")) is True
    assert (
        is_internal_request(
            _request(REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP=VISITOR)
        )
        is False
    )
    assert (
        is_internal_request(
            _request(
                REMOTE_ADDR="127.0.0.1",
                HTTP_X_REAL_IP=CF_EDGE_V4,
                HTTP_CF_CONNECTING_IP=VISITOR,
            )
        )
        is False
    )


def test_versionz_reports_the_resolved_visitor_ip():
    from django.test import Client

    resp = Client().get(
        "/versionz",
        REMOTE_ADDR="127.0.0.1",
        HTTP_X_REAL_IP=CF_EDGE_V4,
        HTTP_CF_CONNECTING_IP=VISITOR,
    )
    assert resp.status_code == 200
    assert resp.json()["client_ip"] == VISITOR


def test_rate_limit_buckets_are_per_visitor_behind_one_edge():
    """Two visitors sharing a Cloudflare edge must not share a bucket."""
    from apps.core.middleware import RateLimitMiddleware

    cache.clear()
    mw = RateLimitMiddleware(lambda r: HttpResponse("ok"))

    def hit(visitor):
        req = RequestFactory().post(
            "/api/contact",
            REMOTE_ADDR="127.0.0.1",
            HTTP_X_REAL_IP=CF_EDGE_V4,
            HTTP_CF_CONNECTING_IP=visitor,
        )
        req._force_ratelimit_test = True
        return mw(req).status_code

    # Visitor A burns the whole strict budget (15/min) ...
    assert [hit(VISITOR) for _ in range(15)] == [200] * 15
    assert hit(VISITOR) == 429

    # ... while visitor B, behind the same edge IP, is still unaffected.
    assert [hit(VISITOR_B) for _ in range(15)] == [200] * 15
    assert hit(VISITOR_B) == 429

    cache.clear()
