#!/usr/bin/env python3
"""Write docs/release-badge.svg for a given version.

A badge served from the repository itself. GitHub proxies external images
through camo, which has its bad days (shields.io has been answering 504
through it), while a relative path in the README is served straight from
the repo and cannot fail that way.

    python3 tools/make_release_badge.py v0.2.2
"""
from __future__ import annotations

import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "docs" / "release-badge.svg"

LABEL = "release"
LABEL_BG = "#555555"
VALUE_BG = "#fe7d37"  # the orange shields uses for a released version
HEIGHT = 20
PAD = 9

# Rough advance widths for Verdana 11px, enough to size the plates. The text
# itself is pinned with textLength, so it fits whatever font actually renders.
NARROW = set(".,:;'|!iljtfr ")
WIDE = set("ABCDEFGHJKLMNOPQRSTUVWXYZmwMW@")


def text_width(text: str) -> float:
    total = 0.0
    for char in text:
        if char in NARROW:
            total += 3.6
        elif char in WIDE:
            total += 8.4
        elif char.isdigit():
            total += 6.9
        else:
            total += 6.6
    return total


def badge(label: str, value: str) -> str:
    lw = text_width(label) + PAD * 2
    vw = text_width(value) + PAD * 2
    total = lw + vw
    lt, vt = text_width(label), text_width(value)

    return f'''<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="{total:.0f}" height="{HEIGHT}" role="img" aria-label="{label}: {value}">
  <title>{label}: {value}</title>
  <linearGradient id="s" x2="0" y2="100%">
    <stop offset="0" stop-color="#bbb" stop-opacity=".1"/>
    <stop offset="1" stop-opacity=".1"/>
  </linearGradient>
  <clipPath id="r"><rect width="{total:.0f}" height="{HEIGHT}" rx="3" fill="#fff"/></clipPath>
  <g clip-path="url(#r)">
    <rect width="{lw:.0f}" height="{HEIGHT}" fill="{LABEL_BG}"/>
    <rect x="{lw:.0f}" width="{vw:.0f}" height="{HEIGHT}" fill="{VALUE_BG}"/>
    <rect width="{total:.0f}" height="{HEIGHT}" fill="url(#s)"/>
  </g>
  <g fill="#fff" text-anchor="middle" font-family="Verdana,DejaVu Sans,Geneva,sans-serif" font-size="11">
    <text x="{lw / 2:.1f}" y="15" fill="#010101" fill-opacity=".3" textLength="{lt:.1f}" lengthAdjust="spacingAndGlyphs">{label}</text>
    <text x="{lw / 2:.1f}" y="14" textLength="{lt:.1f}" lengthAdjust="spacingAndGlyphs">{label}</text>
    <text x="{lw + vw / 2:.1f}" y="15" fill="#010101" fill-opacity=".3" textLength="{vt:.1f}" lengthAdjust="spacingAndGlyphs">{value}</text>
    <text x="{lw + vw / 2:.1f}" y="14" textLength="{vt:.1f}" lengthAdjust="spacingAndGlyphs">{value}</text>
  </g>
</svg>
'''


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    version = sys.argv[1].strip()
    if not version.startswith("v"):
        version = f"v{version}"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(badge(LABEL, version))
    print(f"Wrote {OUT} for {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
