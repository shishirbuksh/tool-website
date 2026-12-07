"""Root URL configuration for StoryBrain AI."""

from __future__ import annotations

import os
import sys

from django.conf import settings
from django.http import FileResponse, HttpRequest, HttpResponse, JsonResponse
from django.urls import include, path

from apps.core.client_ip import get_client_ip
from apps.core.client_ip import is_internal_request as _is_internal


def healthz(request: HttpRequest) -> HttpResponse:
    return JsonResponse({"status": "ok"})


def readyz(request: HttpRequest) -> HttpResponse:
    return JsonResponse({"status": "ok"})


def metrics_view(request: HttpRequest) -> HttpResponse:
    if not _is_internal(request):
        return HttpResponse("Forbidden", status=403)
    from apps.core.metrics import request_count

    request_count.labels(method="GET", path="/metrics", status=200).inc()
    from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

    return HttpResponse(generate_latest(), content_type=CONTENT_TYPE_LATEST)


def versionz(request: HttpRequest) -> HttpResponse:
    # client_ip is the caller's own address as resolved through Cloudflare
    # (see apps/core/client_ip.py). Safe to return: a forged header can only
    # ever make a caller see a value they themselves supplied.
    return JsonResponse(
        {
            "version": getattr(settings, "APP_VERSION", "1.0.0"),
            "client_ip": get_client_ip(request),
        }
    )


def favicon_ico(request: HttpRequest) -> HttpResponse:
    path = os.path.join(settings.BASE_DIR, "static", "favicon.ico")
    if os.path.isfile(path):
        response = FileResponse(open(path, "rb"), content_type="image/x-icon")  # noqa: SIM115
        response["Cache-Control"] = "public, max-age=604800, stale-while-revalidate=86400"
        return response
    return HttpResponse(status=404)


def apple_touch_icon(request: HttpRequest) -> HttpResponse:
    path = os.path.join(settings.BASE_DIR, "static", "apple-touch-icon.png")
    if os.path.isfile(path):
        response = FileResponse(open(path, "rb"), content_type="image/png")  # noqa: SIM115
        response["Cache-Control"] = "public, max-age=604800, stale-while-revalidate=86400"
        return response
    return HttpResponse(status=404)


def webmanifest(request: HttpRequest) -> HttpResponse:
    path = os.path.join(settings.BASE_DIR, "static", "manifest.json")
    if os.path.isfile(path):
        response = FileResponse(open(path, "rb"), content_type="application/manifest+json")  # noqa: SIM115
        response["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=3600"
        return response
    return HttpResponse(status=404)


_ADS_TXT_CONTENT = "google.com, pub-6310719489589992, DIRECT, f08c47fec0942fa0\n"


def _ads_txt_response(content: str) -> HttpResponse:
    """Build the ads.txt response for every user agent, with no filtering.

    `/ads.txt` is a public file used by Google's AdSense/Mediapartners crawlers.
    It must never be gated by User-Agent, cookies, CSRF, or content negotiation.
    """
    response = HttpResponse(content, content_type="text/plain; charset=utf-8")
    response["Cache-Control"] = "public, max-age=3600, s-maxage=3600, stale-while-revalidate=86400"
    response["X-Content-Type-Options"] = "nosniff"
    # Verification tools sometimes fetch ads.txt from a browser context; a
    # permissive CORS header removes a needless failure mode for a public file.
    response["Access-Control-Allow-Origin"] = "*"
    return response


def ads_txt(request: HttpRequest) -> HttpResponse:
    candidates = [
        os.path.join(settings.BASE_DIR, "static", "ads.txt"),
        os.path.join(settings.BASE_DIR, "public", "ads.txt"),
        os.path.join(settings.BASE_DIR, "ads.txt"),
    ]
    for p in candidates:
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                content = f.read()
            return _ads_txt_response(content)
    return _ads_txt_response(_ADS_TXT_CONTENT)


def sw_js(request: HttpRequest) -> HttpResponse:
    sw_path = os.path.join(settings.BASE_DIR, "static", "sw.js")
    if os.path.isfile(sw_path):
        response = FileResponse(open(sw_path, "rb"), content_type="application/javascript")  # noqa: SIM115
        response["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response["Service-Worker-Allowed"] = "/"
        return response
    return HttpResponse(status=404)


def handler404_view(request: HttpRequest, exception: object = None) -> HttpResponse:
    from django.shortcuts import render

    from apps.catalog.services import ToolDataLoader

    ctx = {
        "status_code": 404,
        "request": request,
        "nonce": getattr(request, "nonce", ""),
        "bare_path": getattr(request, "path", "/"),
        "tool_count": ToolDataLoader.get_indexable_count(),
    }
    response = render(request, "pages/404.html", ctx, status=404)
    response["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


def handler500_view(request: HttpRequest) -> HttpResponse:
    from django.shortcuts import render

    from apps.catalog.services import ToolDataLoader

    try:
        tool_count = ToolDataLoader.get_indexable_count()
    except Exception:
        tool_count = 123
    ctx = {
        "status_code": 500,
        "request": request,
        "nonce": getattr(request, "nonce", ""),
        "bare_path": getattr(request, "path", "/"),
        "tool_count": tool_count,
    }
    response = render(request, "pages/500.html", ctx, status=500)
    response["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


handler404 = "config.urls.handler404_view"
handler500 = "config.urls.handler500_view"


urlpatterns = [
    # Health checks & ops
    path("healthz", healthz, name="healthz"),
    path("readyz", readyz, name="readyz"),
    path("versionz", versionz, name="versionz"),
    path("metrics", metrics_view, name="metrics"),
    # Static SEO roots
    path("favicon.ico", favicon_ico, name="favicon_ico"),
    path("apple-touch-icon.png", apple_touch_icon, name="apple_touch_icon"),
    path("apple-touch-icon-precomposed.png", apple_touch_icon, name="apple_touch_icon_precomposed"),
    path("site.webmanifest", webmanifest, name="site_webmanifest"),
    path("manifest.json", webmanifest, name="manifest_json"),
    path("ads.txt", ads_txt, name="ads_txt"),
    path("sw.js", sw_js, name="sw_js"),
    path("static/sw.js", sw_js, name="static_sw_js"),
    # SEO & Sitemaps
    path("", include("apps.seo.urls")),
    # Analytics APIs
    path("", include("apps.analytics.urls")),
    # Tools computation APIs
    path("", include("apps.tools_api.urls")),
    # Blog Engine
    path("", include("apps.blog.urls")),
    # Catalog & Pages (mounted last so it catches dynamic pages and root /)
    path("", include("apps.catalog.urls")),
]

if settings.DEBUG or "pytest" in sys.modules:
    from django.urls import re_path
    from django.views.static import serve

    urlpatterns += [
        re_path(
            r"^static/(?P<path>.*)$",
            serve,
            {"document_root": getattr(settings, "STATIC_DIR", os.path.join(settings.BASE_DIR, "static"))},
        ),
    ]
