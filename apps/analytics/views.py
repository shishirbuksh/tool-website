"""Analytics Views: Track and Top Counts."""

from __future__ import annotations

import json

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from apps.analytics.services import get_counts, track
from apps.core.client_ip import is_internal_request as _is_internal


@csrf_exempt  # type: ignore[misc]
def track_view(request: HttpRequest) -> HttpResponse:
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed"}, status=405)
    try:
        body = json.loads(request.body.decode("utf-8"))
    except Exception:
        body = {}
    name = body.get("name") or request.POST.get("name", "")
    category = body.get("category") or request.POST.get("category", "page_view")
    success = track(name, category)
    return JsonResponse({"status": "ok" if success else "dropped", "ok": bool(success)})


def top_counts(request: HttpRequest) -> HttpResponse:
    if not _is_internal(request):
        return JsonResponse({"detail": "Forbidden"}, status=403)
    try:
        limit = int(request.GET.get("limit", 20))
    except ValueError:
        limit = 20
    counts = get_counts(limit=limit)
    response = JsonResponse(counts)
    response["Cache-Control"] = "public, max-age=60"
    return response
