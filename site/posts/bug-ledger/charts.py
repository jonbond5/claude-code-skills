#!/usr/bin/env python3
"""Generate the three static SVG charts for this post into its figures/ folder.

Run: python3 posts/bug-ledger/charts.py
Inputs are the CSV files in data/ (aggregates only).  Colours are CSS custom
properties with a prefers-color-scheme: dark override; no JS; no background.
Each figure is built twice, wide and narrow, from the same data.
"""
import csv
import math
import pathlib
import textwrap
from xml.sax.saxutils import escape

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE / "figures"
DATA = HERE / "data"

CSS = """
:root{--text:#1f2328;--muted:#57606a;--grid:#d0d7de;--axis:#6e7781;--auto:#0b57d0;--single:#b54708;--parity:#1f2328;--link:#6e7781}
@media (prefers-color-scheme:dark){:root{--text:#e6edf3;--muted:#a3adb8;--grid:#30363d;--axis:#8b949e;--auto:#6ea8fe;--single:#f0a35e;--parity:#e6edf3;--link:#8b949e}}
text{font-family:system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;font-size:12px;fill:var(--text)}
.m{fill:var(--muted)}.b{font-weight:600}.c{text-anchor:middle}.e{text-anchor:end}
.grid{stroke:var(--grid);stroke-width:1}.axis{stroke:var(--axis);stroke-width:1.5}
.par{stroke:var(--parity);stroke-width:1.5;stroke-dasharray:5 3}
.rng{stroke:var(--link);stroke-width:3;stroke-linecap:round}
.br{stroke:var(--axis);stroke-width:2}
.fa{fill:var(--auto)}.fs{fill:var(--single)}
"""


def wilson(k, n, z=1.96):
    """95% Wilson score interval for k of n, in percent (computed from the counts)."""
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, 100 * (c - h)), min(100.0, 100 * (c + h))


def rows(name):
    with open(DATA / name, newline="") as f:
        return list(csv.DictReader(f))


def svg(w, h, title, desc, body):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-labelledby="t d">\n'
        f'<title id="t">{escape(title)}</title>\n<desc id="d">{escape(desc)}</desc>\n'
        f"<style>{CSS}</style>\n" + "\n".join(body) + "\n</svg>\n"
    )


def T(x, y, s, cls="", extra=""):
    c = f' class="{cls}"' if cls else ""
    return f'<text{c} x="{x:g}" y="{y:g}" {extra}>{escape(s)}</text>'


def wrap(x, y, s, width, cls="m", lh=16):
    out = [T(x, y + i * lh, line, cls) for i, line in enumerate(textwrap.wrap(s, width))]
    return out, y + len(out) * lh


# ------------------------------------------------------------ Figure 1
def fig1(narrow):
    d = rows("blockers-per-review.csv")
    W = 360 if narrow else 760
    x0, x1 = 40, W - 14
    slot = (x1 - x0) / 13
    base, top = 230, 60
    unit = (base - top) / 4
    b = [T(x0, 20, "Blocking findings per independent review", "b"),
         f'<rect class="fa" x="{x0}" y="30" width="10" height="10"/>',
         T(x0 + 15, 39, "reviews 1 to 7" if narrow else "reviews 1 to 7: all blocking findings"),
         f'<rect class="fs" x="{x0 + (110 if narrow else 160)}" y="30" width="10" height="10"/>',
         T(x0 + (125 if narrow else 175), 39, "reviews 8 to 13" if narrow else "reviews 8 to 13: in-model findings only")]
    for v in range(0, 5):
        y = base - v * unit
        b.append(f'<line class="grid" x1="{x0}" x2="{x1}" y1="{y:g}" y2="{y:g}"/>')
        b.append(T(x0 - 8, y + 4, str(v), "m e"))
    b.append(f'<line class="axis" x1="{x0}" x2="{x1}" y1="{base}" y2="{base}"/>')
    for i, r in enumerate(d):
        n = int(r["review"])
        v = int(r["blocking_findings"])
        bw = slot * 0.62
        cx = x0 + slot * (i + 0.5)
        h = v * unit
        cls = "fa" if n <= 7 else "fs"
        b.append(f'<rect class="{cls}" x="{cx - bw / 2:g}" y="{base - h:g}" width="{bw:g}" height="{h:g}"/>')
        b.append(T(cx, base - h - 5, str(v), "c b"))
        b.append(T(cx, base + 16, str(n), "c m"))
    b.append(T((x0 + x1) / 2, base + 33, "Review number (total 33 findings)", "c m"))
    # blocker-class brackets (which reviews they were found in)
    classes = [(1, 3, "verdict semantics, memory guard", 0), (2, 6, "reproducer fingerprint", 1), (7, 13, "retirement handling", 2)]
    y = base + 58
    for a, z, lab, k in classes:
        xa = x0 + slot * (a - 1) + 3
        xz = x0 + slot * z - 3
        yy = y + k * 34
        b.append(f'<line class="br" x1="{xa:g}" x2="{xz:g}" y1="{yy}" y2="{yy}"/>')
        right = (xa + xz) / 2 > W * 0.55 and narrow
        if right:
            b.append(T(xz, yy + 16, f"{lab} (reviews {a} to {z})", "m e"))
        else:
            b.append(T(xa, yy + 16, f"{lab} (reviews {a} to {z})", "m"))
    H = y + 2 * 34 + 28
    title = "Blocking findings per review, reviews 1 to 13"
    desc = ("Bar chart. Blocking findings per independent review, reviews 1 to 13: 3, 2, 3, 2, 2, 2, 1, 2, 3, 3, 3, 3, 4, "
            "33 in all. Reviews 8 to 13 counted only findings inside the stated threat model. Below the axis, three brackets "
            "show where each class of blocker was found: verdict semantics and the memory guard in reviews 1 to 3, the "
            "reproducer fingerprint in reviews 2 to 6, retirement handling in reviews 7 to 13. The classes narrowed; the counts did not fall.")
    return svg(W, H, title, desc, b)


# ------------------------------------------------------------ Figure 2
def fig2(narrow):
    d = rows("guard-recall.csv")
    W = 360 if narrow else 760
    labw = 0 if narrow else 270
    x0, x1 = labw + 14, W - (14 if narrow else 96)
    if narrow:
        x0 = 14
    rowh = 52 if narrow else 40
    top = 70
    sx = lambda p: x0 + (x1 - x0) * p / 100.0
    b = [T(14, 20, "Memory guard: share of status-claim lines caught", "b"),
         f'<circle class="fs" cx="20" cy="36" r="5"/>', T(30, 40, "measured on the builder's own lines" if not narrow else "builder's own lines"),
         f'<circle class="fa" cx="{250 if not narrow else 175}" cy="36" r="5"/>', T((260 if not narrow else 185), 40, "measured on held-out lines" if not narrow else "held-out lines")]
    for p in range(0, 101, 25):
        b.append(f'<line class="grid" x1="{sx(p):g}" x2="{sx(p):g}" y1="{top - 8}" y2="{top + rowh * len(d) - 8}"/>')
        b.append(T(sx(p), top + rowh * len(d) + 8, f"{p}%", "c m"))
    for i, r in enumerate(d):
        c, n = int(r["lines_caught"]), int(r["lines_total"])
        p = 100.0 * c / n
        y = top + rowh * i + (26 if narrow else 8)
        held = r["kind"].startswith("held-out")
        cls = "fa" if held else "fs"
        if narrow:
            short = r["row"].replace("first held-out corpus (later contaminated)", "1st held-out (contaminated)")
            b.append(T(x0, y - 12, f"{short}: {c} of {n}", "m"))
        else:
            b.append(T(14, y + 4, r["row"], "m"))
            b.append(T(x1 + 14, y + 4, f"{c} of {n}", "b"))
        if r["range95_low_pct"]:
            lo, hi = float(r["range95_low_pct"]), float(r["range95_high_pct"])
            b.append(f'<line class="rng" x1="{sx(lo):g}" x2="{sx(hi):g}" y1="{y}" y2="{y}"/>')
        b.append(f'<circle class="{cls}" cx="{sx(p):g}" cy="{y}" r="6"/>')
    note_y = top + rowh * len(d) + 30
    notes, endy = wrap(14, note_y, "Grey bar: 95% range, given only for the last row. The first hook and the rebuilt guard "
                       "are different builds; the first held-out corpus was later found to share one line with the "
                       "builder's development set and is diagnostic only. The release re-measure also gave 79 of 80 "
                       "on new notes.", 44 if narrow else 105)
    b += notes
    return svg(W, endy + 8, "Memory guard recall, own lines versus held-out lines",
               "Dot chart, five rows. Share of status-claim lines caught. First hook: 19 of 19 on the builder's own lines, 15 of 40 on held-out lines. "
               "Rebuilt guard: 40 of 40 on the builder's development set, 18 of 60 on the first held-out corpus (diagnostic only). "
               "Isolated-classifier guard, pre-registered run: 79 of 80 on a second held-out corpus, 95% range 93.3 to 99.8 percent. The release re-measure also gave 79 of 80 on new notes.", b)


# ------------------------------------------------------------ Figure 3
def fig3(narrow):
    fb = rows("classifier-false-blocks.csv")
    ab = rows("classifier-ab-12-lines.csv")
    W = 360 if narrow else 760
    x0 = 14 if narrow else 210
    x1 = W - 20
    sxA = lambda p: x0 + (x1 - x0) * p / 16.0
    b = [T(14, 20, "A: harmless lines wrongly blocked, of 80 (the same 80 lines both times)", "b") if not narrow
         else T(14, 20, "A: harmless lines wrongly blocked, of 80", "b")]
    top = 54
    rowh = 44 if narrow else 34
    for p in (0, 4, 8, 12, 16):
        b.append(f'<line class="grid" x1="{sxA(p):g}" x2="{sxA(p):g}" y1="{top - 10}" y2="{top + rowh * 4 - 8}"/>')
        b.append(T(sxA(p), top + rowh * 4 + 6, f"{p}%", "c m"))
    bar = sxA(5.0)
    if narrow:
        # draw the dashed bar only between the label rows, so it does not cross label text
        segs, start = [], top - 10
        for i in range(4):
            segs.append((start, top + rowh * i + 1))
            start = top + rowh * i + 19
        segs.append((start, top + rowh * 4 - 8))
    else:
        segs = [(top - 10, top + rowh * 4 - 8)]
    for ya, yb_ in segs:
        b.append(f'<line class="par" x1="{bar:g}" x2="{bar:g}" y1="{ya}" y2="{yb_}"/>')
    b.append(T(bar + 5, top - 14, "pre-set bar: at most 4 of 80", "m"))
    for i, r in enumerate(fb):
        c, n = int(r["harmless_lines_wrongly_blocked"]), int(r["of"])
        y = top + rowh * i + (26 if narrow else 8)
        label = f"{r['path']}, {r['build']}: {c} of {n}"
        cls = "fa" if r["build"] == "round 13" else "fs"
        if narrow:
            b.append(T(x0, y - 12, label, "m"))
        else:
            b.append(T(14, y + 4, label, "m"))
        if r["range95_low_pct"]:
            lo, hi = float(r["range95_low_pct"]), float(r["range95_high_pct"])
        else:
            lo, hi = wilson(c, n)  # no range in the record: computed from the counts
        b.append(f'<line class="rng" x1="{sxA(lo):g}" x2="{sxA(hi):g}" y1="{y}" y2="{y}"/>')
        b.append(f'<circle class="{cls}" cx="{sxA(100.0 * c / n):g}" cy="{y}" r="6"/>')
    ytop = top + rowh * 4 + 40
    b.append(T(14, ytop, "B: same-day test on the 12 lines that quote status words, 3 runs each" if not narrow else "B: 12 status-quoting lines, 3 runs each", "b"))
    sxB = lambda v: x0 + (x1 - x0) * v / 12.0
    yb = ytop + 22
    for v in (0, 3, 6, 9, 12):
        b.append(f'<line class="grid" x1="{sxB(v):g}" x2="{sxB(v):g}" y1="{yb - 6}" y2="{yb + rowh * 2 - 8}"/>')
        b.append(T(sxB(v), yb + rowh * 2 + 6, str(v), "c m"))
    for k, name in enumerate(("previous", "shipped")):
        y = yb + rowh * k + (26 if narrow else 8)
        vals = [int(r["blocked_of_12"]) for r in ab if r["prompt"] == name]
        lab = f"{name} prompt: blocked {', '.join(map(str, vals))}"
        if narrow:
            b.append(T(x0, y - 12, lab, "m"))
        else:
            b.append(T(14, y + 4, lab, "m"))
        seen = {}
        for v in vals:
            k = seen.get(v, 0)
            seen[v] = k + 1
            m = vals.count(v)
            dy = (k - (m - 1) / 2) * 9  # repeated values are offset so both runs show
            b.append(f'<circle class="{"fa" if name == "previous" else "fs"}" cx="{sxB(v):g}" cy="{y + dy:g}" r="5" fill-opacity="0.85"/>')
        for v, m in seen.items():
            if m > 1:
                b.append(T(sxB(v) + 12, y + 4, f"\u00d7{m}", "m"))
    ye = yb + rowh * 2 + 32
    notes, endy = wrap(14, ye, "Blue: before. Orange: after. Grey bar: 95% range; new-note rows use the record's ranges, edit rows use "
                       "95% Wilson ranges computed here from the counts (z = 1.96). The same lines blocked more often on the "
                       "later date, and the shipped prompt blocked no more than the previous one in test B, which points to "
                       "the model behind the classifier (a three-run comparison over 12 lines). Two repeated runs are "
                       "drawn as offset dots marked \u00d72.", 46 if narrow else 108)
    b += notes
    return svg(W, endy + 8, "Classifier false blocks moved on unchanged inputs",
               "Two panels. A: of 80 harmless lines, new-note path wrongly blocked 0 in round 13 and 5 at release (95% ranges 0 to 4.6 and about 3 to 14 percent); "
               "edit path 1 in round 13 (95% Wilson range computed from the counts, 0.2 to 6.7 percent) and 4 at release (2.0 to 12.2 percent); a dashed line marks the pre-set bar of at most 4 of 80. "
               "B: on the 12 lines that quote status words, three runs each, the previous prompt blocked 4, 3 and 7; the shipped prompt blocked 2, 3 and 3, with the two runs of 3 drawn as offset dots.", b)


def main():
    OUT.mkdir(exist_ok=True)
    for n, fn in ((1, fig1), (2, fig2), (3, fig3)):
        (OUT / f"figure-{n}.svg").write_text(fn(False))
        (OUT / f"figure-{n}-narrow.svg").write_text(fn(True))
        print("wrote figure", n)


if __name__ == "__main__":
    main()
