"""Catalog Views: Home, Tools directory, Tool detail, Hub categories, and Static pages."""

from __future__ import annotations

import os
from typing import Any

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, HttpResponsePermanentRedirect, JsonResponse
from django.shortcuts import render
from django.template import TemplateDoesNotExist
from django.views.decorators.csrf import csrf_exempt

from apps.blog.services import BlogService
from apps.catalog.services import CatalogService, SeoService, ToolDataLoader, tool_etag
from apps.core.cache import apply_public_html_cache_headers, make_page_etag, vary_on_hx_request
from apps.core.constants import QUARANTINED_BLOG_POSTS, QUARANTINED_TOOLS

_catalog_service = CatalogService()
_seo_service = SeoService()
_blog_service = BlogService()


def _indexable_categories(categories: dict[str, list[dict[str, str]]]) -> dict[str, list[dict[str, str]]]:
    """Return a copy of categories excluding quarantined noindex tools from crawlable listings."""
    filtered: dict[str, list[dict[str, str]]] = {}
    for cat_name, items in categories.items():
        kept = [t for t in items if t.get("slug") not in QUARANTINED_TOOLS]
        if kept:
            filtered[cat_name] = kept
    return filtered


def _indexable_posts(posts: list[Any]) -> list[Any]:
    return [p for p in posts if getattr(p, "slug", "") not in QUARANTINED_BLOG_POSTS]


def _page_context(request: HttpRequest, bare_path: str) -> dict[str, Any]:
    return {
        "request": request,
        "locale": "en",
        "html_lang": "en",
        "og_locale": "en_US",
        "bare_path": bare_path,
        "robots_noindex": False,
        "nonce": getattr(request, "nonce", ""),
        "tool_count": ToolDataLoader.get_indexable_count(),
        "blog_count": len(_blog_service.get_all()),
    }


def _build_home_faqs(tool_count: int) -> list[dict[str, str]]:
    return [
        {
            "q": "What is StoryBrain AI?",
            "a": f"StoryBrain AI is a suite of {tool_count} free online browser tools covering finance calculators (EMI, SIP, GST), image editing (background removal, compression), document tools (PDF converter), developer utilities, and business generators. Every tool runs directly in your browser with zero signups.",
        },
        {
            "q": "Are all tools 100% free with no signups?",
            "a": "Yes. Every tool is completely free forever. You never have to create an account, enter a credit card, or subscribe to any plan. Everything works right in your browser.",
        },
        {
            "q": "Is my data private and secure?",
            "a": f"Yes. Over 115 of our {tool_count} tools process files and inputs entirely inside your device's browser. Server-assisted features like AI background removal, live crypto feeds, and URL auditing process inputs in volatile server RAM with zero disk persistence. See our Privacy Policy for full details.",
        },
        {
            "q": "Does StoryBrain AI work on mobile devices?",
            "a": f"Yes. All {tool_count} tools are designed mobile-first. They function smoothly on iPhones, Android smartphones, iPads, tablets, and desktop computers with zero app installations required.",
        },
        {
            "q": "Where can I find sitemaps and machine-readable indexes?",
            "a": "You can access our XML Sitemap at /sitemap.xml, our HTML Sitemap at /sitemap, and our llms.txt index for AI search agents and web crawlers.",
        },
    ]


def home(request: HttpRequest) -> HttpResponse:
    categories, static_pages = _catalog_service.get_categorized_tools()
    indexable_categories = _indexable_categories(categories)
    recent_posts = _indexable_posts(_blog_service.get_recent(10))[:3]
    popular_posts = _indexable_posts(_blog_service.get_popular(10))[:3]
    pillars = _blog_service.get_pillars()
    base_ctx = _page_context(request, "/")

    ctx = {
        "categories": indexable_categories,
        "static_pages": static_pages,
        "recent_posts": recent_posts,
        "popular_posts": popular_posts,
        "pillars": pillars,
        "home_faqs": _build_home_faqs(base_ctx["tool_count"]),
    }
    ctx.update(base_ctx)
    response = render(request, "index.html", ctx)
    tools_mtime = ToolDataLoader.get_mtime()
    blog_mtime = _blog_service.get_mtime()
    etag = make_page_etag("home", settings.APP_VERSION, f"{tools_mtime}:{blog_mtime}")
    apply_public_html_cache_headers(response, etag, mtime=max(tools_mtime, blog_mtime))
    return response


def _filter_categories(
    categories: dict[str, list[dict[str, str]]],
    q: str = "",
    category_slug: str = "",
) -> dict[str, list[dict[str, str]]]:
    """Filter indexable categories by category slug and/or search query."""
    q_norm = q.strip().lower()
    cat_norm = category_slug.strip().lower()
    out: dict[str, list[dict[str, str]]] = {}
    for cat_name, items in categories.items():
        slug = cat_name.lower().replace(" & ", "-").replace(" ", "-")
        if cat_norm and cat_norm != "all" and slug != cat_norm:
            continue
        if q_norm:
            matched = [
                t
                for t in items
                if q_norm in t.get("name", "").lower()
                or q_norm in t.get("desc", "").lower()
                or q_norm in cat_name.lower()
            ]
        else:
            matched = items
        if matched:
            out[cat_name] = matched
    return out


def tools_page(request: HttpRequest) -> HttpResponse:
    categories, static_pages = _catalog_service.get_categorized_tools()
    indexable = _indexable_categories(categories)
    is_hx = request.headers.get("HX-Request") == "true"
    q = (request.GET.get("q") or "").strip()
    cat = (request.GET.get("category") or "").strip()

    filtered = _filter_categories(indexable, q=q, category_slug=cat) if is_hx else indexable
    ctx: dict[str, Any] = {"categories": filtered, "static_pages": static_pages}
    ctx.update(_page_context(request, "/tools"))
    if q:
        ctx["robots_noindex"] = True

    tpl = "partials/tools_grid.html" if is_hx else "pages/tools.html"
    response = render(request, tpl, ctx)
    tools_mtime = ToolDataLoader.get_mtime()
    etag_key = f"tools:{cat}:{q}:hx" if is_hx else "tools"
    etag = make_page_etag(etag_key, settings.APP_VERSION, tools_mtime)
    apply_public_html_cache_headers(response, etag, mtime=tools_mtime)
    vary_on_hx_request(response)
    return response


def directory_redirect(request: HttpRequest) -> HttpResponse:
    return HttpResponsePermanentRedirect("/tools")


_LEGACY_TOOL_REDIRECTS = {
    "grammar-checker": "/tool/writing-quality-analyzer",
    "pdf-image-extractor": "/tool/pdf-to-images",
    "pdf-to-text": "/tool/image-to-text",
    "interest-rate-calculator": "/tool/compound-calculator",
    "qr-code-generator": "/tool/qr-generator",
}


def tool_detail(request: HttpRequest, tool_name: str) -> HttpResponse:
    if tool_name in _LEGACY_TOOL_REDIRECTS:
        return HttpResponsePermanentRedirect(_LEGACY_TOOL_REDIRECTS[tool_name])
    if tool_name == "crypto-red-flag-self-assessment-tool":
        tool_name = "crypto-scam-checker"

    if ".." in tool_name or "/" in tool_name or "\\" in tool_name:
        raise Http404("Invalid tool name")
    if tool_name in ("tools", "sitemap", "offline"):
        raise Http404("Tool not found")

    valid_tools = _catalog_service.get_valid_tools()
    if tool_name not in valid_tools:
        raise Http404("Tool not found")

    seo_data = _seo_service.get_seo(tool_name)
    dmod = seo_data.date_modified if seo_data else None
    etag = tool_etag(tool_name, dmod)

    template_name = f"tools/{tool_name.replace('-', '_')}.html"
    categories, _ = _catalog_service.get_categorized_tools()
    raw_guides = _blog_service.get_posts_for_tool(tool_name, 10)
    related_guides = raw_guides[:3] if tool_name in QUARANTINED_TOOLS else _indexable_posts(raw_guides)[:3]

    tool_raw = ToolDataLoader.get(tool_name) or {}
    tool_category = tool_raw.get("category", "")
    hub_links = {
        "AI & Crypto": "/ai-tools",
        "Image Processing": "/image-tools",
        "Calculators": "/calculators",
        "Developer & SEO": "/developer-tools",
        "Business & Operations": "/business-tools",
        "Productivity & Utilities": "/productivity-tools",
    }
    hub_url = hub_links.get(tool_category, "/tools")

    ctx = {
        "tool_name": seo_data.name if seo_data else tool_name.replace("-", " ").title(),
        "tool_slug": tool_name,
        "tool_category": tool_category,
        "hub_url": hub_url,
        "categories": categories,
        "seo_data": seo_data,
        "related_guides": related_guides,
    }
    ctx.update(_page_context(request, f"/tool/{tool_name}"))
    if tool_name in QUARANTINED_TOOLS:
        ctx["robots_noindex"] = True

    try:
        response = render(request, template_name, ctx)
    except TemplateDoesNotExist as e:
        raise Http404("Tool template not found") from e

    apply_public_html_cache_headers(
        response,
        etag,
        date_str=dmod,
        mtime=ToolDataLoader.get_mtime(),
    )
    return response


def hub_or_page(request: HttpRequest, page_name: str) -> HttpResponse:
    if ".." in page_name or "/" in page_name or "\\" in page_name:
        raise Http404("Invalid page")
    if page_name in ("sw.js", "favicon.ico", "404", "500"):
        raise Http404("Page not found")

    if page_name == "home":
        return HttpResponsePermanentRedirect("/")
    if page_name == "pdf-tools":
        return HttpResponsePermanentRedirect("/productivity-tools")

    hub_categories = getattr(settings, "HUB_CATEGORIES", {})
    categories, static_pages = _catalog_service.get_categorized_tools()
    indexable_categories = _indexable_categories(categories)

    if page_name in hub_categories:
        category_name, seo_title = hub_categories[page_name]
        hub_tools = indexable_categories.get(category_name, [])
        ctx = {
            "hub_name": page_name,
            "category_name": category_name,
            "seo_title": seo_title,
            "title": seo_title or category_name,
            "tools": hub_tools,
            "categories": indexable_categories,
            "static_pages": static_pages,
        }
        ctx.update(_page_context(request, f"/{page_name}"))
        tpl = (
            f"pages/{page_name}.html"
            if os.path.isfile(os.path.join(settings.BASE_DIR, "templates", "pages", f"{page_name}.html"))
            else "hub.html"
        )
        response = render(request, tpl, ctx)
        tools_mtime = ToolDataLoader.get_mtime()
        etag = make_page_etag(f"hub/{page_name}", settings.APP_VERSION, tools_mtime)
        apply_public_html_cache_headers(response, etag, mtime=tools_mtime)
        return response

    if page_name in ("privacy", "terms"):
        target = "/privacy-policy" if page_name == "privacy" else "/terms-of-service"
        return HttpResponsePermanentRedirect(target)

    _page_aliases = {
        "privacy-policy": "privacy",
        "terms-of-service": "terms",
        "student-hub": "student-tools",
    }
    canonical_name = _page_aliases.get(page_name, page_name)

    pages_dir = os.path.join(settings.BASE_DIR, "templates", "pages")
    resolved_path = os.path.join(pages_dir, f"{canonical_name}.html")

    if os.path.isfile(resolved_path):
        ctx = {
            "title": canonical_name.replace("-", " ").title(),
            "categories": indexable_categories,
            "static_pages": static_pages,
        }
        ctx.update(_page_context(request, f"/{page_name}"))
        if page_name == "student-hub":
            base_url = getattr(settings, "SITE_URL", "https://www.storybrainai.com").rstrip("/")
            ctx["page_canonical"] = f"{base_url}/student-tools"
        if page_name == "offline":
            ctx["robots_noindex"] = True
        response = render(request, f"pages/{canonical_name}.html", ctx)
        tools_mtime = ToolDataLoader.get_mtime()
        etag = make_page_etag(f"page/{canonical_name}", settings.APP_VERSION, tools_mtime)
        apply_public_html_cache_headers(response, etag, mtime=tools_mtime)
        if page_name == "offline":
            response["X-Robots-Tag"] = "noindex, follow"
        return response

    msg = f"Page {page_name} not found"
    raise Http404(msg)


def legacy_locale_redirect(request: HttpRequest, rest_path: str = "") -> HttpResponse:
    clean = "/" + rest_path.lstrip("/")
    if len(clean) > 1 and clean.endswith("/"):
        clean = clean.rstrip("/")
    qs = f"?{request.META['QUERY_STRING']}" if request.META.get("QUERY_STRING") else ""
    return HttpResponsePermanentRedirect(f"{clean}{qs}")


def _catalog_tools(request: HttpRequest) -> tuple[list[dict[str, str]], str]:
    """Build the flat searchable catalog (indexable tools only)."""
    categories, _ = _catalog_service.get_categorized_tools()
    indexable = _indexable_categories(categories)
    q = (request.GET.get("q") or "").strip().lower()
    tools: list[dict[str, str]] = []
    for cat_name, cat_tools in indexable.items():
        for t in cat_tools:
            name = str(t.get("name", ""))
            url = str(t.get("url", ""))
            desc = str(t.get("desc", ""))
            if not name or not url:
                continue
            if q and q not in name.lower() and q not in cat_name.lower() and q not in desc.lower():
                continue
            tools.append({"name": name, "url": url, "desc": desc, "category": cat_name})
    return tools, q


def tools_catalog_api(request: HttpRequest) -> HttpResponse:
    """JSON-only catalog consumed by the global search modal.

    This endpoint MUST never vary its body by request header. It previously
    returned an HTML fragment when `HX-Request: true`, relying on `Vary` to keep
    caches straight. Any proxy that ignores `Vary` (or a CDN cache-key rule) can
    then serve that HTML to the modal's `fetch().json()` call, which throws and
    leaves the UI stuck on "Could not load tools. Try again later." Keep JSON
    unconditional here; the HTMX fragment lives at `/api/tools/search`.
    """
    tools, _ = _catalog_tools(request)
    response = JsonResponse(tools, safe=False)
    response["Cache-Control"] = "public, max-age=300, stale-while-revalidate=3600"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def tools_search_api(request: HttpRequest) -> HttpResponse:
    """Optional HTMX fragment endpoint (kept separate from the JSON catalog).

    It intentionally uses its own URL so an HTML response can never poison the
    JSON cache entry used by the Alpine search modal.
    """
    tools, q = _catalog_tools(request)
    if request.headers.get("HX-Request") == "true":
        response = render(request, "partials/omni_search_results.html", {"tools": tools, "q": q})
        response["Cache-Control"] = "public, max-age=60, stale-while-revalidate=300"
        response["X-Content-Type-Options"] = "nosniff"
        vary_on_hx_request(response)
        return response

    response = JsonResponse(tools, safe=False)
    response["Cache-Control"] = "public, max-age=300, stale-while-revalidate=3600"
    response["X-Content-Type-Options"] = "nosniff"
    vary_on_hx_request(response)
    return response


@csrf_exempt  # type: ignore[misc]
def contact_submission(request: HttpRequest) -> HttpResponse:
    is_hx = request.headers.get("HX-Request") == "true"
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed"}, status=405)
    import json

    body = {}
    if request.content_type == "application/json" or (request.body and request.body.startswith(b"{")):
        try:
            body = json.loads(request.body.decode("utf-8"))
        except Exception:
            body = {}
    if not body:
        body = request.POST.dict()

    name = str(body.get("name", "")).strip()
    email = str(body.get("email", "")).strip()
    message = str(body.get("message", "")).strip()
    website = str(body.get("website", "")).strip()
    honeypot = str(body.get("honeypot", "")).strip()

    if website or honeypot:
        if is_hx:
            resp = render(request, "partials/contact_feedback.html", {"success": True})
            vary_on_hx_request(resp)
            return resp
        return JsonResponse({"status": "ok"})
    if not name or not email or "@" not in email or not message:
        if is_hx:
            resp = render(
                request,
                "partials/contact_feedback.html",
                {"success": False, "error_msg": "Please fill in your name, a valid email address, and a message."},
            )
            vary_on_hx_request(resp)
            return resp
        return JsonResponse({"detail": "All fields are required"}, status=400)

    from apps.core.contact import save_and_notify_contact

    save_and_notify_contact(name, email, message)
    if is_hx:
        resp = render(request, "partials/contact_feedback.html", {"success": True})
        vary_on_hx_request(resp)
        return resp
    return JsonResponse({"status": "ok"})
