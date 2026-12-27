#!/usr/bin/env python3
"""Write the README's badges into docs/ as plain SVG files.

GitHub serves a relative image straight from the repository, while an
external one goes through its image proxy, which has answered 504 for
shields.io often enough to leave the badge row broken. Generating them
here keeps the row working regardless of anyone else's uptime.

    python3 tools/make_badges.py           # versions read from the repo
    python3 tools/make_badges.py v0.3.0    # release badge set explicitly

The wording is derived rather than repeated: the Home Assistant minimum
comes from hacs.json and the release from manifest.json, so a badge
cannot drift away from what the repository actually declares.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
HACS = ROOT / "hacs.json"
MANIFEST = ROOT / "custom_components" / "cloudflare_multi" / "manifest.json"

LABEL_BG = "#555555"
HEIGHT = 20
PAD = 5  # 5px either side of the text, as shields does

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


def xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )


def badge(label: str, value: str, colour: str) -> str:
    lw = text_width(label) + PAD * 2
    vw = text_width(value) + PAD * 2
    total = lw + vw
    lt, vt = text_width(label), text_width(value)
    el, ev = xml_escape(label), xml_escape(value)

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{total:.0f}" height="{HEIGHT}" role="img" aria-label="{el}: {ev}">
  <title>{el}: {ev}</title>
  <linearGradient id="s" x2="0" y2="100%">
    <stop offset="0" stop-color="#bbb" stop-opacity=".1"/>
    <stop offset="1" stop-opacity=".1"/>
  </linearGradient>
  <clipPath id="r"><rect width="{total:.0f}" height="{HEIGHT}" rx="3" fill="#fff"/></clipPath>
  <g clip-path="url(#r)">
    <rect width="{lw:.0f}" height="{HEIGHT}" fill="{LABEL_BG}"/>
    <rect x="{lw:.0f}" width="{vw:.0f}" height="{HEIGHT}" fill="{colour}"/>
    <rect width="{total:.0f}" height="{HEIGHT}" fill="url(#s)"/>
  </g>
  <g fill="#fff" text-anchor="middle" font-family="Verdana,DejaVu Sans,Geneva,sans-serif" font-size="11">
    <text x="{lw / 2:.1f}" y="15" fill="#010101" fill-opacity=".3" textLength="{lt:.1f}" lengthAdjust="spacingAndGlyphs">{el}</text>
    <text x="{lw / 2:.1f}" y="14" textLength="{lt:.1f}" lengthAdjust="spacingAndGlyphs">{el}</text>
    <text x="{lw + vw / 2:.1f}" y="15" fill="#010101" fill-opacity=".3" textLength="{vt:.1f}" lengthAdjust="spacingAndGlyphs">{ev}</text>
    <text x="{lw + vw / 2:.1f}" y="14" textLength="{vt:.1f}" lengthAdjust="spacingAndGlyphs">{ev}</text>
  </g>
</svg>
'''


def release_version(argv: list[str]) -> str:
    if len(argv) > 1 and argv[1].strip():
        version = argv[1].strip()
    else:
        version = json.loads(MANIFEST.read_text())["version"]
    return version if version.startswith("v") else f"v{version}"


def ha_minimum() -> str:
    """'2026.8.0' in hacs.json reads as '2026.8+' on the badge."""
    minimum = json.loads(HACS.read_text())["homeassistant"]
    parts = minimum.split(".")
    if len(parts) == 3 and parts[2] == "0":
        minimum = ".".join(parts[:2])
    return f"{minimum}+"


def main() -> int:
    DOCS.mkdir(parents=True, exist_ok=True)
    wanted = {
        "release-badge.svg": ("release", release_version(sys.argv), "#fe7d37"),
        "ha-version-badge.svg": ("Home Assistant", ha_minimum(), "#007ec6"),
        "records-badge.svg": ("records", "A & AAAA", "#67ac09"),
    }
    for name, (label, value, colour) in wanted.items():
        (DOCS / name).write_text(badge(label, value, colour))
        print(f"{name}: {label} {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
