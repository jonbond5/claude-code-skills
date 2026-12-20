#!/usr/bin/env python3
"""Measure WCAG contrast of the colours in the chart SVGs and the page template.
Usage: python3 tools/check_contrast.py [files...]   (default: posts/*/figures/*.svg + template.html)
Text colours must reach 4.5:1 and chart marks 3:1 against the real background
(#ffffff light, #0d1117 dark).  Exit status 1 if any measured pair fails."""
import pathlib
import re
import sys

SITE = pathlib.Path(__file__).resolve().parent.parent
BG = {"light": "#ffffff", "dark": "#0d1117"}
# (variable, kind, background override or None). kind: text = 4.5, mark = 3.0
SVG_VARS = [("text", 4.5), ("muted", 4.5), ("auto", 3.0), ("single", 3.0), ("axis", 3.0), ("parity", 3.0), ("link", 3.0)]
PAGE_VARS = [("fg", 4.5, "bg"), ("muted", 4.5, "bg"), ("accent", 4.5, "bg"), ("fg", 4.5, "surface"), ("muted", 4.5, "surface"), ("slot-fg", 4.5, "slot-bg")]


def lum(h):
    h = h.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def ratio(a, b):
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def vars_of(block):
    return dict(re.findall(r"--([\w-]+)\s*:\s*(#[0-9a-fA-F]{6})\b", block))


def schemes(css):
    dark_m = re.search(r"@media\s*\(prefers-color-scheme:\s*dark\)\s*\{\s*:root\s*\{(.*?)\}\s*\}", css, re.S)
    light_m = re.search(r":root\s*\{(.*?)\}", css, re.S)
    light = vars_of(light_m.group(1))
    dark = dict(light)
    dark.update(vars_of(dark_m.group(1)))
    return light, dark


def main(files):
    fails = 0
    rows = []
    for f in files:
        p = pathlib.Path(f)
        css = p.read_text()
        light, dark = schemes(css)
        is_page = p.suffix == ".html"
        for scheme, v in (("light", light), ("dark", dark)):
            if is_page:
                for name, need, bgname in PAGE_VARS:
                    bg = v[bgname] if bgname != "bg" else BG[scheme]
                    if bgname == "bg":
                        assert v["bg"].lower() == BG[scheme], f"page bg {v['bg']} != {BG[scheme]}"
                    r = ratio(v[name], bg)
                    rows.append((p.name, scheme, f"{name} on {bgname}", v[name], bg, r, need))
            else:
                for name, need in SVG_VARS:
                    if name in v:
                        r = ratio(v[name], BG[scheme])
                        rows.append((p.name, scheme, name, v[name], BG[scheme], r, need))
    print(f"{'file':22} {'mode':5} {'pair':18} {'fg':8} {'bg':8} {'ratio':>6} {'need':>4}")
    for n, s, pair, fg, bg, r, need in rows:
        ok = r >= need
        fails += not ok
        print(f"{n:22} {s:5} {pair:18} {fg:8} {bg:8} {r:6.2f} {need:4}  {'ok' if ok else 'FAIL'}")
    print(f"{len(rows)} pairs measured, {fails} below threshold")
    return 1 if fails else 0


if __name__ == "__main__":
    args = sys.argv[1:] or [str(x) for x in sorted(SITE.glob("posts/*/figures/*.svg"))] + [str(SITE / "template.html")]
    sys.exit(main(args))
