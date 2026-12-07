"""Shared HTML sanitization — single source of truth for Jinja `sanitize` filter."""

from __future__ import annotations

import html
import re

import nh3
from django.conf import settings
from markupsafe import Markup

_ALLOWED_TAGS = {
    "a",
    "abbr",
    "b",
    "blockquote",
    "br",
    "caption",
    "code",
    "dd",
    "div",
    "dl",
    "dt",
    "em",
    "h1",
    "h2",
    "h3",
    "h4",
    "hr",
    "i",
    "img",
    "li",
    "ol",
    "p",
    "pre",
    "span",
    "strong",
    "table",
    "tbody",
    "td",
    "th",
    "thead",
    "tr",
    "u",
    "ul",
}

_ALLOWED_ATTRIBUTES = {
    "a": {"href", "title", "target"},
    "img": {"src", "alt", "title", "width", "height", "loading"},
    "div": {"class", "role", "aria-label", "tabindex"},
    "span": {"class"},
    "p": {"class"},
    "code": {"class"},
    "pre": {"class"},
    "table": {"class"},
    "th": {"scope", "colspan", "rowspan", "class"},
    "td": {"scope", "colspan", "rowspan", "class"},
    "tr": {"class"},
    "thead": {"class"},
    "tbody": {"class"},
}

_ALLOWED_URL_SCHEMES = {"http", "https", "mailto"}


def sanitize_html(html: str | None) -> Markup:
    """Clean untrusted HTML and mark safe for Jinja."""
    cleaned = nh3.clean(
        html or "",
        tags=_ALLOWED_TAGS,
        attributes=_ALLOWED_ATTRIBUTES,
        url_schemes=_ALLOWED_URL_SCHEMES,
        link_rel="noopener noreferrer nofollow",
    )
    origin = getattr(settings, "SITE_URL", "https://www.storybrainai.com").rstrip("/")

    def _fix_link(m: re.Match[str]) -> str:
        tag = m.group(0)
        href = m.group(1)
        if href.startswith(("/", "#")) or (origin and href.startswith(origin)):

            def _strip_nofollow(rm: re.Match[str]) -> str:
                tokens = [t for t in rm.group(1).split() if t != "nofollow"]
                return 'rel="' + " ".join(tokens) + '"'

            tag = re.sub(r'rel="([^"]*)"', _strip_nofollow, tag)
        return str(tag)

    cleaned = re.sub(r'<a\b[^>]*href="([^"]*)"[^>]*>', _fix_link, cleaned)
    return Markup(cleaned)


_HTML_TAG_RE = re.compile(
    r"</?(?:a|abbr|b|blockquote|br|code|dd|div|dl|dt|em|h[1-6]|hr|i|img|li|ol|p|pre|span|strong|table|tbody|td|th|thead|tr|u|ul)\b[^>]*>",
    re.IGNORECASE,
)
_ANCHOR_RE = re.compile(r"""<a\b[^>]*href=["']([^"']+)["'][^>]*>(.*?)</a>""", re.IGNORECASE | re.DOTALL)


def schema_text(value: str | None) -> str:
    """Return a plain-text value suitable for JSON-LD text fields.

    Visible FAQ/HowTo copy may contain HTML links. Schema text should be plain
    text with absolute URLs, so anchors become "label (https://.../path)" and
    remaining markup is removed.
    """
    text = str(value or "")
    origin = getattr(settings, "SITE_URL", "https://www.storybrainai.com").rstrip("/")

    def _anchor(match: re.Match[str]) -> str:
        href = html.unescape(match.group(1)).strip()
        label = html.unescape(_HTML_TAG_RE.sub("", match.group(2))).strip()
        if href.startswith("#"):
            return str(label)
        if href.startswith("/"):
            href = origin + href
        return f"{label} ({href})" if label else href

    text = _ANCHOR_RE.sub(_anchor, text)
    text = _HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def enhance_tables(html: str | None) -> str:
    """Make author-written tables responsive + accessible before sanitizing."""
    text = html or ""

    def _scope_th(m: re.Match[str]) -> str:
        tag = str(m.group(0))
        if "scope" in tag.lower():
            return tag
        if tag.endswith("/>"):
            return tag[:-2] + ' scope="col"/>'
        return tag[:-1] + ' scope="col">'

    text = re.sub(r"<th(\s[^>]*)?>", _scope_th, text, flags=re.IGNORECASE)
    text = re.sub(
        r"<table(\s[^>]*)?>",
        r'<div class="table-scroll" role="region" aria-label="Data table" tabindex="0"><table\1>',
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"</table>", "</table></div>", text, flags=re.IGNORECASE)
    return text
