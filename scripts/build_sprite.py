"""Build a minimal static/lucide-sprite.svg containing only Lucide icons used in templates/data/code."""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICONS_JSON = os.path.join(ROOT, "apps", "core", "lucide_icons.json")
SPRITE_OUT = os.path.join(ROOT, "static", "lucide-sprite.svg")


def collect_used_icons(all_icons: dict[str, str]) -> list[str]:
    candidates: set[str] = {"wand-2", "box", "home", "arrow-right", "search", "sparkles", "check", "copy", "download"}

    for pat in ("templates/**/*.html", "apps/**/*.py"):
        for f in glob.glob(os.path.join(ROOT, pat), recursive=True):
            with open(f, encoding="utf-8", errors="ignore") as fh:
                txt = fh.read()
            for m in re.findall(r'lucide_icon\(\s*["\']([a-z0-9-]+)["\']', txt):
                candidates.add(m)
            for m in re.findall(r'["\']icon["\']\s*:\s*["\']([a-z0-9-]+)["\']', txt):
                candidates.add(m)
            for m in re.findall(r':\s*["\']([a-z0-9-]+)["\']', txt):
                if m in all_icons:
                    candidates.add(m)

    for yf in (os.path.join(ROOT, "data", "tools.yaml"), os.path.join(ROOT, "data", "blog.yaml")):
        if os.path.isfile(yf):
            with open(yf, encoding="utf-8", errors="ignore") as fh:
                txt = fh.read()
            for m in re.findall(r'^\s*icon:\s*["\']?([a-z0-9-]+)["\']?', txt, re.M):
                candidates.add(m)

    return sorted(c for c in candidates if c in all_icons)


def build_sprite() -> None:
    with open(ICONS_JSON, encoding="utf-8") as f:
        all_icons: dict[str, str] = json.load(f)

    names = collect_used_icons(all_icons)
    symbols: list[str] = []
    for name in names:
        svg = all_icons[name]
        try:
            start = svg.index("<svg")
            end = svg.index(">", start) + 1
            close = svg.rindex("</svg>")
        except ValueError:
            continue
        tag = svg[start:end]
        vb_m = re.search(r'viewBox="([^"]+)"', tag)
        vb = vb_m.group(1) if vb_m else "0 0 24 24"
        inner = re.sub(r">\s+<", "><", svg[end:close].strip())
        symbols.append(f'<symbol id="lucide-{name}" viewBox="{vb}">{inner}</symbol>')

    out = '<svg xmlns="http://www.w3.org/2000/svg" style="display:none">\n' + "\n".join(symbols) + "\n</svg>\n"
    with open(SPRITE_OUT, "w", encoding="utf-8") as f:
        f.write(out)

    h = hashlib.sha256(out.encode("utf-8")).hexdigest()[:8]
    print(f"Built {SPRITE_OUT}: {len(symbols)} symbols, {len(out)} bytes, sha256={h}")


if __name__ == "__main__":
    build_sprite()
