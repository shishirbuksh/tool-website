"""SEO Services: Dynamic XML Sitemaps, robots.txt, llms.txt, and IndexNow."""

from __future__ import annotations

import os
import re
import threading
import time
from datetime import UTC, datetime
from html import escape
from typing import Any

from django.conf import settings

from apps.blog.services import BlogService
from apps.catalog.services import ToolDataLoader
from apps.core.constants import QUARANTINED_BLOG_POSTS, QUARANTINED_TOOLS

_YAML_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _today_iso() -> str:
    """Current UTC date as YYYY-MM-DD.

    Computed on every sitemap render (never cached at import time) so a
    long-running Gunicorn worker cannot keep emitting a stale "today".
    """
    return datetime.now(UTC).date().isoformat()


class SitemapService:
    def __init__(self, settings: Any = None) -> None:
        self.settings = settings
        self._sitemap_cache: tuple[float, str, str] | None = None
        self._robots_cache: tuple[float, str] | None = None
        self._llms_cache: tuple[float, str] | None = None
        self._cache_ttl = 3600
        self._lock = threading.RLock()

    def _get_lastmod(self, filepath: str) -> str | None:
        try:
            return datetime.fromtimestamp(os.path.getmtime(filepath), tz=UTC).strftime("%Y-%m-%d")
        except OSError:
            return None

    def _collect_pages(self) -> list[dict[str, Any]]:
        pages: list[dict[str, Any]] = []
        templates_dir = os.path.join(settings.BASE_DIR, "templates")

        index_path = os.path.join(templates_dir, "index.html")
        pages.append({"loc": "/", "priority": "1.0", "changefreq": "weekly", "filepath": index_path})

        sitemap_path = os.path.join(templates_dir, "pages", "sitemap.html")
        pages.append({"loc": "/sitemap", "priority": "0.5", "changefreq": "monthly", "filepath": sitemap_path})

        # Hub pages
        hub_categories = getattr(settings, "HUB_CATEGORIES", {})
        hub_path = os.path.join(templates_dir, "hub.html")
        for hub in hub_categories:
            if hub in ("pdf-tools", "student-tools"):
                continue
            pages.append({"loc": f"/{hub}", "priority": "0.6", "changefreq": "weekly", "filepath": hub_path})

        # Tool pages
        tools_dir = os.path.join(templates_dir, "tools")
        if os.path.exists(tools_dir):
            all_slugs = ToolDataLoader.get_slugs()
            for slug in all_slugs:
                if slug in QUARANTINED_TOOLS:
                    continue
                fname = f"{slug.replace('-', '_')}.html"
                fpath = os.path.join(tools_dir, fname)
                if os.path.isfile(fpath):
                    info = ToolDataLoader.get(slug) or {}
                    yaml_date = info.get("date_modified")
                    pages.append(
                        {
                            "loc": f"/tool/{slug}",
                            "priority": str(info.get("sitemap_priority", 0.7)),
                            "changefreq": "weekly",
                            "filepath": fpath,
                            "yaml_date": yaml_date,
                        }
                    )

        # Pages in templates/pages.
        # `privacy` and `terms` are legacy aliases that 301 to their canonical
        # legal URLs; never list them in the sitemap (only the canonical URL
        # below may appear). Keeping them out here also avoids a cache/version
        # window where both aliases and canonical URLs are emitted.
        pages_dir = os.path.join(templates_dir, "pages")
        skip_pages = {"sitemap", "404", "offline", "500", "privacy", "terms"}
        if os.path.exists(pages_dir):
            for f in sorted(os.listdir(pages_dir)):
                if f.endswith(".html"):
                    slug = f[:-5]
                    if slug not in skip_pages:
                        priority = "0.8" if slug in ("tools", "student-tools") else "0.4"
                        freq = "weekly" if slug in ("tools", "student-tools") else "monthly"
                        pages.append(
                            {
                                "loc": f"/{slug}",
                                "priority": priority,
                                "changefreq": freq,
                                "filepath": os.path.join(pages_dir, f),
                            }
                        )

        # Blog posts
        blog_service = BlogService()
        blog_tpl_dir = os.path.join(templates_dir, "blog")
        pages.append(
            {
                "loc": "/blog",
                "priority": "0.8",
                "changefreq": "weekly",
                "filepath": os.path.join(blog_tpl_dir, "index.html"),
            }
        )
        for pinfo in blog_service.get_pillars():
            pages.append(
                {
                    "loc": f"/blog/{pinfo}",
                    "priority": "0.6",
                    "changefreq": "weekly",
                    "filepath": os.path.join(blog_tpl_dir, "pillar.html"),
                }
            )

        for post in blog_service.get_all():
            if post.slug in QUARANTINED_BLOG_POSTS:
                continue
            pages.append(
                {
                    "loc": f"/blog/{post.pillar}/{post.slug}",
                    "priority": "0.5",
                    "changefreq": "monthly",
                    "filepath": os.path.join(blog_tpl_dir, "post.html"),
                    "yaml_date": post.date_modified or None,
                }
            )

        # Required legal aliases for Google AdSense compliance bot verification
        pages.append(
            {
                "loc": "/privacy-policy",
                "priority": "0.5",
                "changefreq": "monthly",
                "filepath": os.path.join(pages_dir, "privacy.html"),
            }
        )
        pages.append(
            {
                "loc": "/terms-of-service",
                "priority": "0.5",
                "changefreq": "monthly",
                "filepath": os.path.join(pages_dir, "terms.html"),
            }
        )

        deduped: list[dict[str, Any]] = []
        seen = set()
        for p in pages:
            loc = p["loc"]
            if loc not in seen:
                seen.add(loc)
                deduped.append(p)
        return deduped

    def _render_urlset(self, pages: list[dict[str, Any]]) -> str:
        # Defense in depth: legacy legal aliases must never appear even if a
        # caller passes a hand-built page list.
        blocked_locs = {"/privacy", "/terms"}
        pages = [p for p in pages if p.get("loc") not in blocked_locs]
        lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
        ]
        base = getattr(settings, "SITE_URL", "https://www.storybrainai.com").rstrip("/")
        today_str = _today_iso()
        for page in pages:
            loc_url = escape(f"{base}{page['loc']}")
            lines.append("  <url>")
            lines.append(f"    <loc>{loc_url}</loc>")

            yaml_date = page.get("yaml_date")
            filepath = page.get("filepath")
            lastmod = None
            if yaml_date:
                # Accept both "YYYY-MM-DD" and full ISO datetimes by taking the
                # date prefix. A malformed/empty value falls back to mtime.
                candidate = str(yaml_date).strip()[:10]
                if _YAML_DATE_RE.match(candidate):
                    lastmod = candidate
            if lastmod is None and filepath and os.path.isfile(filepath):
                lastmod = self._get_lastmod(filepath)

            if lastmod:
                if len(lastmod) >= 10 and lastmod[:10] > today_str:
                    lastmod = today_str
                lines.append(f"    <lastmod>{escape(lastmod)}</lastmod>")

            lines.append(f"    <changefreq>{page['changefreq']}</changefreq>")
            lines.append(f"    <priority>{page['priority']}</priority>")
            lines.append("  </url>")
        lines.append("</urlset>")
        return "\n".join(lines)

    def build_sitemap_xml(self) -> str:
        with self._lock:
            now = time.time()
            today_str = _today_iso()
            if self._sitemap_cache:
                cached_at, cached_xml, cached_day = self._sitemap_cache
                # Never serve a previous day's render: its "today" clamp may be
                # older than the current UTC date.
                if cached_day == today_str and now - cached_at < self._cache_ttl:
                    return cached_xml
            pages = self._collect_pages()
            xml = self._render_urlset(pages)
            self._sitemap_cache = (now, xml, today_str)
            return xml

    def build_robots_txt(self) -> str:
        with self._lock:
            now = time.time()
            if self._robots_cache and now - self._robots_cache[0] < 60:
                return self._robots_cache[1]
            site_url = getattr(settings, "SITE_URL", "https://www.storybrainai.com").rstrip("/")
            content = (
                "User-agent: *\n"
                "Allow: /ads.txt\n"
                "Allow: /sitemap.xml\n"
                "Allow: /llms.txt\n"
                "Allow: /static/\n"
                "Allow: /static/*\n"
                "Allow: /*.css*\n"
                "Allow: /*.js*\n"
                "Allow: /*.svg*\n"
                "Allow: /*.png*\n"
                "Allow: /*.webp*\n"
                "Allow: /*.jpg*\n"
                "Allow: /*.ico*\n"
                "Allow: /*.woff2*\n"
                "Allow: /sw.js\n"
                "Disallow: /api/\n"
                "Disallow: /offline\n"
                "Disallow: /healthz\n"
                "Disallow: /readyz\n"
                "Disallow: /versionz\n"
                "Disallow: /metrics\n"
                "\n"
                "User-agent: Googlebot\n"
                "User-agent: Mediapartners-Google\n"
                "User-agent: AdsBot-Google\n"
                "User-agent: Google-AdSense\n"
                "User-agent: Google-AdSense-Review\n"
                "Allow: /ads.txt\n"
                "Disallow: /offline\n"
                "Disallow: /healthz\n"
                "Disallow: /readyz\n"
                "Disallow: /versionz\n"
                "Disallow: /metrics\n"
                "Allow: /\n"
                "\n"
                "User-agent: GPTBot\n"
                "User-agent: OAI-SearchBot\n"
                "User-agent: ClaudeBot\n"
                "User-agent: Claude-SearchBot\n"
                "User-agent: PerplexityBot\n"
                "User-agent: Applebot-Extended\n"
                "User-agent: Google-Extended\n"
                "Allow: /llms.txt\n"
                "Disallow: /api/\n"
                "Disallow: /offline\n"
                "Disallow: /healthz\n"
                "Disallow: /readyz\n"
                "Disallow: /versionz\n"
                "Disallow: /metrics\n"
                "Allow: /\n"
                "\n"
                f"Sitemap: {site_url}/sitemap.xml\n"
            )
            self._robots_cache = (now, content)
            return content

    def build_llms_txt(self) -> str:
        with self._lock:
            now = time.time()
            if self._llms_cache and now - self._llms_cache[0] < self._cache_ttl:
                return self._llms_cache[1]
            site_url = getattr(settings, "SITE_URL", "https://www.storybrainai.com").rstrip("/")
            all_tools = ToolDataLoader.get_all()
            indexable_slugs = [s for s in sorted(all_tools.keys()) if s not in QUARANTINED_TOOLS]
            lines = [
                f"# {getattr(settings, 'PROJECT_NAME', 'StoryBrain AI')} — AI Tool Directory",
                "",
                f"> Discover {len(indexable_slugs)} free AI-powered tools, calculators, and business utilities.",
                "",
                "## Tools",
            ]
            for slug in indexable_slugs:
                info = all_tools.get(slug, {})
                name = info.get("name") or slug.replace("-", " ").title()
                desc = (info.get("description") or "").strip().replace("\n", " ")
                link = f"{site_url}/tool/{slug}"
                if desc:
                    lines.append(f"- [{name}]({link}): {desc}")
                else:
                    lines.append(f"- [{name}]({link})")

            lines.append("")
            lines.append("## Categories")
            lines.append("")
            lines.append(f"- [All Tools]({site_url}/tools): complete directory of every free tool")
            lines.append(
                f"- [Student Hub & Exam Calculators]({site_url}/student-tools): CBSE/university CGPA, negative marking, passing marks, typing test & exam age tools"
            )
            hub_categories = getattr(
                settings, "HUB_CATEGORIES", ["calculators", "developer-tools", "business-tools", "image-tools"]
            )
            for hub in hub_categories:
                if hub == "pdf-tools":
                    continue
                lines.append(f"- [{hub}]({site_url}/{hub})")

            lines.append("")
            lines.append("## Guides")
            lines.append("")
            lines.append(f"- [Blog]({site_url}/blog): step-by-step guides for every free tool")
            for post in BlogService().get_all():
                if post.slug in QUARANTINED_BLOG_POSTS:
                    continue
                lines.append(f"- [{post.title}]({site_url}/blog/{post.pillar}/{post.slug})")

            lines.append("")
            lines.append(f"Sitemap: {site_url}/sitemap.xml")

            content = "\n".join(lines)
            self._llms_cache = (now, content)
            return content
