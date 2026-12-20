#!/usr/bin/env python3
"""Generate the three static SVG charts into this post's figures/ folder.

Run: python3 posts/autobuild/charts.py
Every colour is a CSS custom property with a prefers-color-scheme: dark
override; no background is painted; no JS.  Each axis is computed from the
data with one scale function, so the geometry cannot drift from the values.
"""
import math
import pathlib
import textwrap
from xml.sax.saxutils import escape

OUT = pathlib.Path(__file__).resolve().parent / "figures"

CSS = """
:root{--text:#1f2328;--muted:#57606a;--grid:#d0d7de;--gridminor:#e6eaee;--axis:#6e7781;
--auto:#0b57d0;--single:#b54708;--box:rgba(110,119,129,.12);--parity:#1f2328;--link:#6e7781}
@media (prefers-color-scheme:dark){:root{--text:#e6edf3;--muted:#a3adb8;--grid:#30363d;--gridminor:#21262d;--axis:#8b949e;
--auto:#6ea8fe;--single:#f0a35e;--box:rgba(139,148,158,.16);--parity:#e6edf3;--link:#8b949e}}
text{font-family:system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;font-size:12px;fill:var(--text)}
.m{fill:var(--muted)}.b{font-weight:600}.c{text-anchor:middle}.e{text-anchor:end}.l{font-size:13px}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,"Liberation Mono",monospace}
.grid{stroke:var(--grid);stroke-width:1}.gm{stroke:var(--gridminor);stroke-width:1}
.axis{stroke:var(--axis);stroke-width:1.5}
.par{stroke:var(--parity);stroke-width:1.5;stroke-dasharray:5 3}
.box{fill:var(--box);stroke:var(--axis);stroke-width:1.5}.dash{stroke-dasharray:5 3}.stk{fill:none;stroke:var(--axis);stroke-width:1.5;stroke-linejoin:round}
.arr{stroke:var(--axis);stroke-width:1.5;fill:none}.ah{fill:var(--axis)}
.link{stroke:var(--link);stroke-width:2}.med{stroke:var(--text);stroke-width:2.5}
.da{fill:var(--auto)}.ds{fill:var(--single)}
"""

MARKER = '<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path class="ah" d="M0 0L10 5L0 10z"/></marker></defs>'


def svg(w, h, title, desc, body):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-labelledby="t d">\n'
        f'<title id="t">{escape(title)}</title>\n<desc id="d">{escape(desc)}</desc>\n'
        f"<style>{CSS}</style>\n{MARKER}\n" + "\n".join(body) + "\n</svg>\n"
    )


def T(x, y, s, cls="", extra=""):
    c = f' class="{cls}"' if cls else ""
    return f'<text{c} x="{x:g}" y="{y:g}" {extra}>{s}</text>'


def paras(x, y, s, width, cls="m", lh=17, anchor=None):
    out = []
    for i, line in enumerate(textwrap.wrap(s, width)):
        out.append(T(x, y + i * lh, escape(line), cls))
    return out, y + len(out) * lh


def box(x, y, w, h, lines, dashed=False, stack=0):
    o = []
    for k in range(stack, 0, -1):
        d = 5 * k
        o.append(f'<path class="stk" d="M{x+w-4},{y+d} H{x+w+d} V{y+h+d} H{x+d} V{y+h-4}"/>')
    o.append(f'<rect class="box{" dash" if dashed else ""}" x="{x}" y="{y}" width="{w}" height="{h}" rx="6"/>')
    cy = y + (h - (len(lines) - 1) * 16) / 2 + 4
    for i, (txt, cls) in enumerate(lines):
        o.append(T(x + w / 2, cy + i * 16, txt, "c " + cls))
    return o


def arrow(d):
    return f'<path class="arr" d="{d}" marker-end="url(#ah)"/>'


# ---------------------------------------------------------------- Figure 1
FIG1_TITLE = "A single agent versus autobuild"
FIG1_DESC = (
    "Two lanes. Top lane, single agent: a request goes into one edit-and-test loop, then done. "
    "Bottom lane, autobuild: an optional design stage where critics review the plan (dashed, run by the harness "
    "before every re-run build and not run in September); planning, which cuts the work into file-disjoint units; "
    "parallel builders, one git worktree each, on Sonnet or Opus; "
    "review by six lenses plus one skeptic per acceptance criterion; and judging, with per-unit judges, a drift audit and a final "
    "judge holding the original request word for word, all on Opus. "
    "An incomplete verdict sends the work back to the builders, up to two remediation rounds, then stuck. "
    "Stages drawn as stacked boxes start several subagents."
)
NOTES = [
    "Stacked boxes start several subagents. Dashed: the design skill, three critics and then one more per revision. "
    "The harness ran it before every re-run build; no September run used it.",
    "Review: six lenses, plus one skeptic per acceptance criterion.",
]


def fig1_wide():
    W = 800
    b = []
    b.append(T(20, 20, "Single agent", "b l"))
    y1, h1 = 32, 44
    b += box(20, y1, 120, h1, [("Request", "")], False)
    b += box(190, y1, 170, h1, [("Edit and test loop", "")])
    b += box(410, y1, 90, h1, [("Done", "")])
    b.append(arrow(f"M140,{y1+22} H188"))
    b.append(arrow(f"M360,{y1+22} H408"))
    b.append(arrow(f"M245,{y1} C245,{y1-18} 305,{y1-18} 305,{y1-2}"))
    b.append(T(520, y1 + 27, "One loop; the agent decides when it is done.", "m"))
    b.append(T(20, 118, "autobuild", "b l mono"))
    y2, h2, bw, g = 130, 104, 112, 20
    xs = [20 + i * (bw + g) for i in range(5)]
    stages = [
        ([("Design", "b"), ("critics review", "m"), ("the plan", "m")], True, 2),
        ([("Plan", "b"), ("scout, cut file-", "m"), ("disjoint units,", "m"), ("check criteria", "m")], False, 0),
        ([("Build", "b"), ("units in parallel,", "m"), ("one git worktree", "m"), ("each", "m"), ("Sonnet or Opus", "m")], False, 2),
        ([("Review", "b"), ("6 lenses, plus", "m"), ("1 skeptic per", "m"), ("criterion", "m"), ("Opus", "m")], False, 2),
        ([("Judge", "b"), ("per-unit judges,", "m"), ("drift audit, final", "m"), ("judge with the", "m"), ("original ask. Opus", "m")], False, 0),
    ]
    for x, (lines, dashed, stack) in zip(xs, stages):
        b += box(x, y2, bw, h2, lines, dashed, stack)
    for i in range(4):
        b.append(arrow(f"M{xs[i]+bw+(8 if stages[i][2] else 0)},{y2+52} H{xs[i+1]-2}"))
    xd = xs[4] + bw + g
    b += box(xd, y2 + 30, 72, 44, [("Done", "")])
    b.append(arrow(f"M{xs[4]+bw},{y2+52} H{xd-2}"))
    # loop back judge -> build
    xb, xj = xs[2] + bw / 2, xs[4] + bw / 2
    yb = y2 + h2 + 30
    b.append(arrow(f"M{xj},{y2+h2} V{yb} H{xb} V{y2+h2+10}"))
    b.append(T((xb + xj) / 2, yb + 18, "incomplete: back to the builders, at most 2 remediation rounds, then \u201cstuck\u201d", "c m"))
    y = yb + 52
    for n in NOTES:
        ps, y = paras(20, y, n, 118)
        b += ps
        y += 4
    return svg(W, y + 4, FIG1_TITLE, FIG1_DESC, b)


def fig1_narrow():
    W = 360
    b = []
    b.append(T(16, 20, "Single agent", "b l"))
    y1, h1 = 30, 44
    xs = [16, 134, 252]
    wd = 92
    for x, t in zip(xs, [["Request"], ["Edit and test", "loop"], ["Done"]]):
        b += box(x, y1, wd, h1, [(t[0], "")] + ([(t[1], "")] if len(t) > 1 else []))
    # nudge single-line titles to centre
    b.append(arrow(f"M{xs[0]+wd},{y1+22} H{xs[1]-2}"))
    b.append(arrow(f"M{xs[1]+wd},{y1+22} H{xs[2]-2}"))
    b.append(arrow(f"M{xs[1]+26},{y1} C{xs[1]+26},{y1-14} {xs[1]+66},{y1-14} {xs[1]+66},{y1-2}"))
    b.append(T(16, 104, "autobuild", "b l mono"))
    y = 114
    bw, x0 = 280, 16
    stages = [
        ([("Design (optional)", "b"), ("critics review the plan", "m")], True, 2, 54),
        ([("Plan", "b"), ("scout, cut file-disjoint units,", "m"), ("check criteria", "m")], False, 0, 70),
        ([("Build", "b"), ("units in parallel, one git", "m"), ("worktree each. Sonnet or Opus", "m")], False, 2, 70),
        ([("Review", "b"), ("6 lenses, plus 1 skeptic per", "m"), ("criterion. Opus", "m")], False, 2, 70),
        ([("Judge", "b"), ("per-unit judges, drift audit,", "m"), ("final judge with the original", "m"), ("ask. Opus", "m")], False, 0, 86),
        ([("Done", "")], False, 0, 40),
    ]
    tops = {}
    for i, (lines, dashed, stack, h) in enumerate(stages):
        tops[i] = (y, h)
        b += box(x0, y, bw, h, lines, dashed, stack)
        if i < len(stages) - 1:
            gap = 24
            b.append(arrow(f"M{x0+bw/2},{y+h+(8 if stack else 0)} V{y+h+gap-2}"))
            y += h + gap
        else:
            y += h
    # loop back: judge right edge -> build right edge
    yj, hj = tops[4]
    ybd, hb = tops[2]
    xr = x0 + bw + 8 + 14
    b.append(arrow(f"M{x0+bw},{yj+hj/2} H{xr} V{ybd+hb/2+6} H{x0+bw+9}"))
    y += 28
    notes = [
        "Right-hand arrow: an incomplete verdict sends work back to the builders, at most 2 remediation rounds, then \u201cstuck\u201d.",
    ] + NOTES
    for n in notes:
        ps, y = paras(16, y, n, 52)
        b += ps
        y += 4
    return svg(W, y + 4, FIG1_TITLE, FIG1_DESC, b)


# ---------------------------------------------------------------- scales
def logscale(lo, hi, a, b):
    la, lb = math.log10(lo), math.log10(hi)
    return lambda v: a + (math.log10(v) - la) / (lb - la) * (b - a)


def decades(lo, hi):
    k = math.floor(math.log10(lo))
    out = []
    while 10 ** k <= hi * 1.0001:
        for m in (1, 3):
            v = m * 10 ** k
            if lo <= v <= hi:
                out.append((v, m == 1))
        k += 1
    return out


def fmt_tok(v):
    if v >= 1e9:
        return f"{v/1e9:g}B"
    if v >= 1e6:
        return f"{v/1e6:g}M"
    return f"{v/1e3:g}K"


def fmt_usd(v):
    return f"${v:g}"


def sig3(label):
    from decimal import Decimal, ROUND_HALF_UP
    d = Decimal(label)
    q = Decimal(1).scaleb(d.adjusted() - 2)
    r = d.quantize(q, rounding=ROUND_HALF_UP)
    return f"{r:f}"


def fmt_x(v):
    return f"{v:g}\u00d7"


def axis_log(b, sc, lo, hi, y0, y1, fmt, label_all=False, ylab=None):
    """Gridlines from y0 to y1; labels at ylab.  Decades labelled; 3x minors drawn,
    labelled only if label_all."""
    ylab = ylab if ylab is not None else y1 + 16
    for v, major in decades(lo, hi):
        x = sc(v)
        b.append(f'<line class="{"grid" if major else "gm"}" x1="{x:.1f}" y1="{y0}" x2="{x:.1f}" y2="{y1}"/>')
        if major or label_all:
            b.append(T(round(x, 1), ylab, fmt(v), "c m"))


# ---------------------------------------------------------------- Figure 2
# per-pair data: (name, detail, review_ran, tokens_auto, tokens_single, tok_ratio_label, usd_auto, usd_single, usd_ratio_label)
F2 = [
    ("pytest 6aa6188a41", "no review", False, 4488709, 911886, "4.92", 1.581, 1.016, "1.56"),
    ("django 23ec619534", "reviewed", True, 205808283, 1271343, "161.88", 52.529, 1.360, "38.64"),
    ("django 70695700fc", "reviewed", True, 22753104, 557078, "40.84", 13.863, 0.690, "20.08"),
    ("django 8873e8db88", "campaign, no review", False, 4013466, 319794, "12.55", 1.509, 0.427, "3.54"),
    ("django 8873e8db88", "09-10 pilot, reviewed", True, 115012639, 987638, "116.5", 33.352, 1.019, "32.73"),
    ("django 8873e8db88", "09-18 readiness, reviewed", True, 14869095, 381976, "38.9", 8.821, 0.464, "19.00"),
    ("sympy 4ce41a2657", "no review", False, 4893990, 1173995, "4.17", 1.865, 1.384, "1.35"),
]
FIG2_TITLE = "Per-task cost, September SWE-bench, single agent versus autobuild (log scale)"


def f2_desc():
    rows = []
    for n, d, rv, ta, ts, tr, ua, us, ur in F2:
        rows.append(f"{n} ({d}): tokens {ts:,} single agent, {ta:,} autobuild ({tr} times); list-price dollars {us:.3f} and {ua:.3f} ({ur} times)")
    return (
        "Two panels on logarithmic axes, tokens and list-price dollars, one row per run pair. Each row joins the single agent's value "
        "to autobuild's, and autobuild is higher in every row. Circles mark autobuild runs where review ran; diamonds mark runs where review was skipped. "
        + "; ".join(rows) + "."
    )


def f2_legend(b, x, y):
    b.append(f'<circle class="ds" cx="{x+6}" cy="{y-4}" r="5"/>')
    b.append(T(x + 16, y, "single agent"))
    x2 = x + 112
    b.append(f'<circle class="da" cx="{x2+6}" cy="{y-4}" r="5"/>')
    b.append(T(x2 + 16, y, "autobuild, review ran"))
    x3 = x2 + 170
    b.append(f'<path class="da" d="M{x3+6},{y-10} l6,6 l-6,6 l-6,-6z"/>')
    b.append(T(x3 + 18, y, "autobuild, review skipped"))


def dumbbell(b, sc, y, a, s, review_ran):
    xa, xs = sc(a), sc(s)
    b.append(f'<line class="link" x1="{xs:.1f}" y1="{y}" x2="{xa:.1f}" y2="{y}"/>')
    b.append(f'<circle class="ds" cx="{xs:.1f}" cy="{y}" r="5"/>')
    if review_ran:
        b.append(f'<circle class="da" cx="{xa:.1f}" cy="{y}" r="5"/>')
    else:
        b.append(f'<path class="da" d="M{xa:.1f},{y-7} l7,7 l-7,7 l-7,-7z"/>')


def fig2_wide():
    W, rh = 790, 40
    lab_x = 12
    px = [(196, 430), (508, 742)]
    rx = [478, 790 - 10]
    ytop = 76
    n = len(F2)
    ybot = ytop + n * rh
    b = []
    f2_legend(b, 12, 20)
    specs = [
        ("Tokens (input, output and cache)", 2e5, 5e8, fmt_tok, lambda r: r[3], lambda r: r[4], lambda r: r[5]),
        ("List-price dollars", 0.3, 100, fmt_usd, lambda r: r[6], lambda r: r[7], lambda r: r[8]),
    ]
    for (title, lo, hi, fmt, fa, fs, fr), (x0, x1), rxe in zip(specs, px, rx):
        sc = logscale(lo, hi, x0, x1)
        b.append(T(x0, 50, title, "b"))
        b.append(T(rxe, 66, "ratio", "e m"))
        axis_log(b, sc, lo, hi, ytop - 4, ybot, fmt)
        b.append(f'<line class="axis" x1="{x0}" y1="{ybot}" x2="{x1}" y2="{ybot}"/>')
        for i, r in enumerate(F2):
            y = ytop + i * rh + rh / 2
            dumbbell(b, sc, y, fa(r), fs(r), r[2])
            b.append(T(rxe, y + 4, f"{sig3(fr(r))}\u00d7", "e"))
    for i, r in enumerate(F2):
        y = ytop + i * rh + rh / 2
        b.append(T(lab_x, y - 1, r[0], "mono"))
        b.append(T(lab_x, y + 14, r[1], "m"))
    return svg(W, ybot + 30, FIG2_TITLE, f2_desc(), b)


def fig2_narrow():
    W, rh = 360, 46
    x0, x1 = 20, 332
    n = len(F2)
    b = []
    f2_legend_n(b)
    y = 70
    specs = [
        ("Tokens (input, output and cache)", 2e5, 5e8, fmt_tok, lambda r: r[3], lambda r: r[4], lambda r: r[5]),
        ("List-price dollars", 0.3, 100, fmt_usd, lambda r: r[6], lambda r: r[7], lambda r: r[8]),
    ]
    for title, lo, hi, fmt, fa, fs, fr in specs:
        sc = logscale(lo, hi, x0, x1)
        b.append(T(16, y, title, "b l"))
        ytop = y + 14
        ybot = ytop + n * rh
        axis_log(b, sc, lo, hi, ytop, ybot, fmt)
        b.append(f'<line class="axis" x1="{x0}" y1="{ybot}" x2="{x1}" y2="{ybot}"/>')
        for i, r in enumerate(F2):
            yy = ytop + i * rh
            b.append(T(16, yy + 14, f"{r[0].split(' ')[0]} {r[0].split(' ')[1][:4]}, {r[1]}", "m"))
            b.append(T(344, yy + 14, f"{sig3(fr(r))}\u00d7", "e b"))
            dumbbell(b, sc, yy + 31, fa(r), fs(r), r[2])
        y = ybot + 50
    return svg(W, y - 20, FIG2_TITLE, f2_desc(), b)


def f2_legend_n(b):
    b.append(f'<circle class="ds" cx="22" cy="16" r="5"/>')
    b.append(T(32, 20, "single agent"))
    b.append(f'<circle class="da" cx="132" cy="16" r="5"/>')
    b.append(T(142, 20, "autobuild, review ran"))
    b.append(f'<path class="da" d="M22,32 l6,6 l-6,6 l-6,-6z"/>')
    b.append(T(32, 43, "autobuild, review skipped"))


# ---------------------------------------------------------------- Figure 3
F3 = {
    "usd": ("List-price dollars", [121.1471, 14.8943, 19.1828, 53.9908, 20.4730, 32.2214], 26.3472, "26.3\u00d7"),
    "tok": ("Tokens", [278.0107, 21.2014, 22.7287, 97.2141, 42.6204, 49.4377], 46.0290, "46.0\u00d7"),
    "wall": ("Wall-clock time", [37.6577, 8.1556, 8.1915, 20.5127, 7.3338, 11.1293], 9.6604, "9.66\u00d7"),
}
FIG3_TITLE = "Cost multiples, six complete pairs, Opus 5.5 re-run on reckon (log scale)"


def f3_desc():
    parts = []
    for k, (name, vals, med, ml) in F3.items():
        parts.append(f"{name}: pairs 1 to 6 are " + ", ".join(f"{v:g}" for v in vals) + f" times, median {ml.replace(chr(215), ' times')}")
    return (
        "A dot plot on a logarithmic axis of autobuild divided by single agent, one dot per pair, six pairs, in three rows. "
        "A dashed line marks parity at 1 times; every dot lies far to its right. "
        + "; ".join(parts) + ". Each row's median is marked with a vertical bar."
    )


def beeswarm(xs, r=5.2, step=11):
    placed = []
    offs = [0]
    for k in range(1, 4):
        offs += [-k * step, k * step]
    res = {}
    for i in sorted(range(len(xs)), key=lambda i: xs[i]):
        for o in offs:
            if all((xs[i] - px) ** 2 + (o - po) ** 2 >= (2 * r + 1) ** 2 for px, po in placed):
                placed.append((xs[i], o))
                res[i] = o
                break
    return [res[i] for i in range(len(xs))]


def fig3(narrow):
    W = 360 if narrow else 800
    lo, hi = 0.7, 400
    if narrow:
        x0, x1 = 24, 336
        rh = 104
    else:
        x0, x1 = 150, 760
        rh = 96
    sc = logscale(lo, hi, x0, x1)
    ytop = 44
    rows = list(F3.values())
    ybot = ytop + len(rows) * rh
    b = []
    b.append(T(x0 if not narrow else 16, 18, "autobuild \u00f7 single agent, one dot per pair (n = 6)", "b"))
    px = sc(1)

    def band(ya, yb):
        for v, major in decades(lo, hi):
            x = sc(v)
            b.append(f'<line class="{"grid" if major else "gm"}" x1="{x:.1f}" y1="{ya}" x2="{x:.1f}" y2="{yb}"/>')
        b.append(f'<line class="par" x1="{px:.1f}" y1="{ya}" x2="{px:.1f}" y2="{yb}"/>')

    if narrow:
        for i in range(len(rows)):
            band(ytop + i * rh + 22, ytop + (i + 1) * rh - 6)
    else:
        band(ytop - 6, ybot)
    for v, major in decades(lo, hi):
        b.append(T(round(sc(v), 1), ybot + 16, fmt_x(v), "c m"))
    b.append(f'<line class="axis" x1="{x0}" y1="{ybot}" x2="{x1}" y2="{ybot}"/>')
    for i, (name, vals, med, ml) in enumerate(rows):
        yc = ytop + i * rh + (66 if narrow else 54)
        xsx = [sc(v) for v in vals]
        offs = beeswarm(xsx)
        rng = f"{min(vals):.3g}\u00d7 to {max(vals):.3g}\u00d7"
        if narrow:
            b.append(T(16, ytop + i * rh + 14, name, "b l"))
            b.append(T(344, ytop + i * rh + 14, "range " + rng, "e m"))
        else:
            b.append(T(12, yc + 1, name, "b l"))
            b.append(T(12, yc + 19, "range " + rng, "m"))
        mx = sc(med)
        b.append(f'<line class="med" x1="{mx:.1f}" y1="{yc-30}" x2="{mx:.1f}" y2="{yc+30}"/>')
        b.append(T(round(mx, 1), yc - 36, f"median {ml}", "c b"))
        for xx, o in zip(xsx, offs):
            b.append(f'<circle class="da" cx="{xx:.1f}" cy="{yc+o}" r="5.2"/>')
    b.append(T(px + 5, ybot + 36, "dashed line: 1\u00d7, parity (no cost difference)", "m"))
    return svg(W, ybot + 46, FIG3_TITLE, f3_desc(), b)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    files = {
        "figure-1.svg": fig1_wide(),
        "figure-1-narrow.svg": fig1_narrow(),
        "figure-2.svg": fig2_wide(),
        "figure-2-narrow.svg": fig2_narrow(),
        "figure-3.svg": fig3(False),
        "figure-3-narrow.svg": fig3(True),
    }
    for n, s in files.items():
        (OUT / n).write_text(s)
        print("wrote", n, len(s))


if __name__ == "__main__":
    main()
