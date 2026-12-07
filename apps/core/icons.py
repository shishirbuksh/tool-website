"""Lucide SVG icon rendering: lazy-loaded JSON, cache, and Jinja2 helper."""

from __future__ import annotations

import html
import json
import os
import re
import threading
from collections import OrderedDict

_cache: OrderedDict[str, str] = OrderedDict()
_cache_lock = threading.Lock()
_icons_lock = threading.Lock()
_MAX_CACHE_SIZE = 500

_JSON_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lucide_icons.json")
_SPRITE_PATH = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "static", "lucide-sprite.svg")
)
_icons = None
_sprite_ids: set[str] | None = None
_sprite_version: str = "1"
_sprite_viewboxes: dict[str, str] = {}

# Ordered list (not a set) so kept attributes render deterministically.
_ATTRS_TO_KEEP = ["xmlns", "viewBox", "fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin"]

_COLOR_CLASS_RE = re.compile(
    r"\btext-(?:(?:primary|secondary|accent|neutral|success|warning|error|info)(?:-content)?|base-content|white|black|current)\b"
)


def _load_sprite() -> None:
    global _sprite_ids, _sprite_version, _sprite_viewboxes
    if _sprite_ids is None:
        with _icons_lock:
            if _sprite_ids is None:
                ids: set[str] = set()
                vbs: dict[str, str] = {}
                ver = "1"
                if os.path.isfile(_SPRITE_PATH):
                    import hashlib

                    with open(_SPRITE_PATH, "rb") as f:
                        raw = f.read()
                    ver = hashlib.sha256(raw).hexdigest()[:8]
                    text = raw.decode("utf-8", errors="ignore")
                    for name, vb in re.findall(r'<symbol id="lucide-([^"]+)" viewBox="([^"]+)"', text):
                        ids.add(name)
                        vbs[name] = vb
                _sprite_ids = ids
                _sprite_viewboxes = vbs
                _sprite_version = ver


def _load_icons() -> None:
    global _icons
    _load_sprite()
    if _icons is None:
        with _icons_lock:
            if _icons is None:
                with open(_JSON_PATH, encoding="utf-8") as f:
                    _icons = json.load(f)


def lucide_icon(name: str, class_name: str = "", size: int = 24) -> str:
    _load_icons()

    try:
        size_int = int(size)
    except (TypeError, ValueError):
        size_int = 24
    size_int = max(1, min(size_int, 512))
    safe_class = html.escape(class_name, quote=True)
    safe_name = html.escape(name, quote=True)

    has_color_class = bool(_COLOR_CLASS_RE.search(class_name))
    base_color = "" if has_color_class else "color:var(--color-base-content);"

    if _sprite_ids and name in _sprite_ids:
        with _cache_lock:
            vb = _cache.get(name)
            if vb is not None and not vb.startswith("<svg"):
                _cache.move_to_end(name)
            else:
                vb = _sprite_viewboxes.get(name, "0 0 24 24")
                _cache[name] = vb
                if len(_cache) > _MAX_CACHE_SIZE:
                    _cache.popitem(last=False)
        return (
            f'<svg class="{safe_class}" width="{size_int}" height="{size_int}" '
            f'viewBox="{vb}" fill="none" stroke="currentColor" stroke-width="2" '
            f'stroke-linecap="round" stroke-linejoin="round" '
            f'style="display:inline-block;{base_color}" aria-hidden="true" focusable="false">'
            f'<use href="/static/lucide-sprite.svg?v={_sprite_version}#lucide-{safe_name}"/></svg>'
        )

    # Cache raw SVG by name only (size/class applied per-call).
    svg: str
    with _cache_lock:
        cached_svg = _cache.get(name)
        if cached_svg is not None and cached_svg.startswith("<svg"):
            _cache.move_to_end(name)
            svg = cached_svg
        else:
            if not _icons or name not in _icons:
                return f'<span class="icon-missing" title="Icon {safe_name} not found"></span>'
            svg = _icons[name]
            _cache[name] = svg
            if len(_cache) > _MAX_CACHE_SIZE:
                _cache.popitem(last=False)

    try:
        start = svg.index("<svg")
        end = svg.index(">", start) + 1
    except ValueError:
        return f'<span class="icon-missing" title="Malformed icon {safe_name}"></span>'
    tag = svg[start:end]

    kept = []
    for attr in _ATTRS_TO_KEEP:
        found = re.search(rf'{re.escape(attr)}="[^"]*"', tag)
        if found:
            kept.append(found.group(0))

    new_tag = f'<svg class="{safe_class}" width="{size_int}" height="{size_int}" {" ".join(kept)} style="display:inline-block;{base_color}" aria-hidden="true" focusable="false">'
    inner = svg[end:]
    if "</svg>" not in inner:
        return f'<span class="icon-missing" title="Malformed icon {safe_name} (no closing tag)"></span>'
    svg = new_tag + inner
    return svg
