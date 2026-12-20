#!/usr/bin/env python3
"""Build every post under posts/ into out/.   Usage:  python3 build.py [--strict]

Layout in:   posts/<slug>/post.md        the post (required)
             posts/<slug>/figures/       charts (optional); figure-N.svg [+ figure-N-narrow.svg]
             posts/<slug>/data/          files published next to the post (optional)
             posts/<slug>/footer.html    post-specific footer paragraph(s) (optional)
             posts/<slug>/charts.py      chart generator (optional; not published)
Layout out:  out/index.html              home page, newest post first
             out/<slug>/index.html       the post, with its figures/ and data/ beside it
             out/404.html, out/.nojekyll

Per post (same rules as the old single-page build):
- title = the first '# ' line; the first two italic-only paragraphs after it are
  the date ("December 19, 2026") and the standfirst
- everything from '---SOURCE MAP---' on is dropped; HTML comments are stripped
- '> **Figure N - ...**' caption blocks become <figure> with figures/figure-N.svg
  (and figure-N-narrow.svg, if it exists, for narrow screens) above the caption
- the '> **Timeline**' block and its <picture> become the timeline figure
- [LINK...] [DATE] [CHECK...] [FACT-CHECK...] [OWNER...] [RERUN...] slots are
  rendered as red <mark class="slot"> and listed on stderr

All links are relative, so out/ works at a domain root or under a subpath.
The build goes into a temporary directory and replaces out/ only on success.
Exit status: 0 on success; 1 if any caption has no chart file, any post has no
title or an unreadable date, or (with --strict) any slot is unfinished.  On
failure the previous out/ is left untouched.
"""
import datetime
import html
import pathlib
import re
import shutil
import sys
import tempfile

import markdown

# build.py runs from the PUBLIC checkout too (deploy.sh), where a site/__pycache__/ left by
# importing postsrc would make the checkout "not clean" and block the next release's sync.
sys.dont_write_bytecode = True
from postsrc import strip_post_notes  # noqa: E402  (shared with publish/export.py)

ROOT = pathlib.Path(__file__).resolve().parent
POSTS = ROOT / "posts"
OUT = ROOT / "out"
SITE_TITLE = "Notes from building with Claude Code"  # placeholder; change here only
SITE_DESC = "Write-ups of things built with Claude Code, one post per project."
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SLOT = re.compile(r"\[((?:LINK|CHECK|DATE|FACT-CHECK|RERUN|OWNER)[^\]]*)\]")
NARROW_BP = 720
DATE_FORMATS = ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d")
# Slots that resolve to links at build time: (slot text prefix, href, link text).
# Anything not listed stays a visible red slot.  Hrefs are relative to the post.
SLOT_LINKS = [
    ("LINK: run data", "data/", "run data"),
    ("LINK: tag v0.2.0", "https://github.com/jonbond5/claude-code-skills/tree/v0.2.0", "v0.2.0 on GitHub"),
]
DEFAULT_FOOTER = ""


def svg_title(path):
    m = re.search(r"<title[^>]*>(.*?)</title>", path.read_text(), re.S)
    return html.unescape(m.group(1)) if m else path.stem


def fill(tpl, values):
    return re.sub(r"\{\{([A-Z_]+)\}\}", lambda m: values[m.group(1)], tpl)


def inline(t):
    h = markdown.markdown(t).strip()
    return h[3:-4] if h.startswith("<p>") and h.endswith("</p>") else h


def resolve(inner):
    for prefix, href, label in SLOT_LINKS:
        if inner.startswith(prefix):
            return f'<a href="{href}">{label}</a>'
    return None


def mark(text):
    return SLOT.sub(lambda s: resolve(s.group(1)) or f'<mark class="slot">[{s.group(1)}]</mark>', text)


def parse_date(text):
    for f in DATE_FORMATS:
        try:
            return datetime.datetime.strptime(text.strip(), f).date()
        except ValueError:
            pass
    return None


def render_post(post_dir, tpl):
    """Return a dict: slug, page (html), title, date, date_text, standfirst, problems, slots."""
    slug = post_dir.name
    problems, slots = [], []
    if not SLUG.match(slug):
        problems.append(f"{slug}: folder name must be lowercase-hyphenated (a-z, 0-9, -)")
    src_file = post_dir / "post.md"
    if not src_file.exists():
        return dict(slug=slug, problems=problems + [f"{slug}: no post.md"], slots=[])
    src = strip_post_notes(src_file.read_text())   # postsrc.py: shared with publish/export.py

    m = re.search(r"^# (.+)$", src, re.M)
    if not m:
        return dict(slug=slug, problems=problems + [f"{slug}: post.md has no '# ' title"], slots=[])
    title_md = m.group(1).strip()
    src = src[: m.start()] + src[m.end():]

    # footnote section heading: markdown puts the footnotes at the end itself
    src = re.sub(r"^#{2,3} Footnotes\s*$", "", src, flags=re.M)

    # pull the first two italic-only paragraphs (date, standfirst) into the header
    head_paras = []
    for _ in range(2):
        mm = re.match(r"\s*\*(?!\*)(.+?)\*[ \t]*(?:\n|$)", src, re.S)
        if not mm:
            break
        head_paras.append(mm.group(1).strip())
        src = src[mm.end():]

    # timeline picture: drop the '> **Timeline**' marker line, keep the <picture>
    src = re.sub(r"^> \*\*Timeline\*\*\s*$", "TIMELINE§MARK", src, flags=re.M)
    src = re.sub(r"(<picture>.*?</picture>)", r"\n\nTIMELINE§PIC \1\n\n", src, flags=re.S)

    # bare URLs in prose become links (python-markdown does not autolink them)
    src = re.sub(r"(?<![(<\"'=])(https?://[^\s<>()\"']+[^\s<>()\"'.,;:])", r"<\1>", src)
    md = markdown.Markdown(extensions=["tables", "footnotes", "md_in_html", "sane_lists"])
    body = md.convert(src)

    body = re.sub(r"<p>TIMELINE§MARK</p>\s*", "", body)
    body = re.sub(r"<p>TIMELINE§PIC (<picture>.*?</picture>)</p>",
                  r'<figure class="timeline wide">\1</figure>', body, flags=re.S)

    figdir = post_dir / "figures"

    def figure(mo):
        inner = mo.group(1)
        fm = re.search(r"<strong>Figure (\d+) ", inner)
        if not fm:
            return f'<figure class="caption"><figcaption>{inner}</figcaption></figure>'
        n = fm.group(1)
        wide = figdir / f"figure-{n}.svg"
        narrow = figdir / f"figure-{n}-narrow.svg"
        if not wide.exists():
            problems.append(f"{slug}: Figure {n}: no chart file posts/{slug}/figures/{wide.name}")
            return f'<figure class="caption"><mark class="slot">[CHART MISSING: figure {n}]</mark><figcaption>{inner}</figcaption></figure>'
        alt = f"Figure {n}: {svg_title(wide)}"
        pic = ""
        if narrow.exists():
            pic += f'<source media="(max-width: {NARROW_BP - 1}px)" srcset="figures/{narrow.name}">'
        pic += f'<img src="figures/{wide.name}" alt="{html.escape(alt, quote=True)}">'
        return f'<figure class="chart wide"><picture>{pic}</picture><figcaption>{inner}</figcaption></figure>'

    body = re.sub(r"<blockquote>\s*<p>(.*?)</p>\s*</blockquote>", figure, body, flags=re.S)

    body = body.replace("<table>", '<div class="tablewrap wide"><table>').replace("</table>", "</table></div>")
    body = body.replace('<div class="footnote">', '<h3>Notes</h3>\n<div class="footnote">')

    slots = [s.group(0) for s in SLOT.finditer(body + " ".join(head_paras) + title_md) if not resolve(s.group(1))]
    body = mark(body)

    heads = [mark(inline(p)) for p in head_paras]
    meta, desc = "", ""
    if heads:
        meta += f'<p class="date">{heads[0]}</p>\n'
    if len(heads) > 1:
        meta += f'<p class="standfirst">{heads[1]}</p>'
        plain = re.sub(r"<[^>]+>", "", inline(head_paras[1]))
        desc = html.unescape(plain).strip()
    if len(desc) > 300:
        desc = desc[:297].rsplit(" ", 1)[0] + "..."
    title_html = mark(inline(title_md))
    title_text = html.unescape(re.sub(r"<[^>]+>", "", inline(title_md)))

    date_text = head_paras[0] if head_paras else ""
    date = parse_date(date_text)
    if date is None and not SLOT.search(date_text):
        problems.append(f"{slug}: first italic line {date_text!r} is not a date like 'December 19, 2026'")

    footer_file = post_dir / "footer.html"
    footer = footer_file.read_text().strip() + "\n" if footer_file.exists() else DEFAULT_FOOTER

    page = fill(tpl, dict(
        TITLE_TEXT=html.escape(title_text), DESC=html.escape(desc, quote=True), OGTYPE="article",
        BACKLINK=f'<nav class="backnav"><a href="../index.html">&larr; {html.escape(SITE_TITLE)}</a></nav>\n',
        TITLE=title_html, HEADMETA=meta, BODY=body, FOOTER=footer))
    return dict(slug=slug, page=page, title_html=title_html, title_text=title_text,
                date=date or datetime.date.min, date_text=date_text,
                standfirst=re.sub(r"</?a\b[^>]*>", "", heads[1]) if len(heads) > 1 else "",
                problems=problems, slots=slots)


def render_home(posts, tpl):
    items = []
    for p in posts:
        items.append(
            f'<li><h2><a href="{p["slug"]}/index.html">{p["title_html"]}</a></h2>\n'
            f'<p class="date">{p["date_text"]}</p>\n'
            f'<p class="standfirst">{p["standfirst"]}</p></li>')
    body = '<ul class="posts">\n' + "\n".join(items) + "\n</ul>" if items else "<p>No posts yet.</p>"
    return fill(tpl, dict(
        TITLE_TEXT=html.escape(SITE_TITLE), DESC=html.escape(SITE_DESC, quote=True), OGTYPE="website",
        BACKLINK="", TITLE=html.escape(SITE_TITLE), HEADMETA="", BODY=body, FOOTER=""))


NOT_FOUND = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Page not found</title><meta name="color-scheme" content="light dark">
<style>body{font:17px/1.6 system-ui,sans-serif;max-width:40rem;margin:4rem auto;padding:0 1rem}
@media (prefers-color-scheme:dark){body{background:#0d1117;color:#e6edf3}}</style></head>
<body><h1>Page not found</h1><p>There is nothing at this address. Go back to the home page of this site.</p></body></html>
"""


def build(strict):
    tpl = (ROOT / "template.html").read_text()
    post_dirs = sorted(d for d in POSTS.iterdir() if d.is_dir() and not d.name.startswith(("_", "."))) if POSTS.is_dir() else []
    posts = [render_post(d, tpl) for d in post_dirs]
    problems = [x for p in posts for x in p["problems"]]
    for p in posts:
        for s in p["slots"]:
            print(f"SLOT: {p['slug']}: {s[:110]}", file=sys.stderr)
    nslots = sum(len(p["slots"]) for p in posts)
    print(f"{len(posts)} post(s), {nslots} unfinished slot(s)", file=sys.stderr)
    for x in problems:
        print("error:", x, file=sys.stderr)
    if problems or (strict and nslots):
        if strict and nslots and not problems:
            print("error: --strict and unfinished slots", file=sys.stderr)
        print(f"{OUT.name}/ NOT written; previous output left in place", file=sys.stderr)
        return 1

    posts.sort(key=lambda p: (p["date"], p["slug"]), reverse=True)
    tmp = pathlib.Path(tempfile.mkdtemp(prefix=".out-build-", dir=ROOT))
    try:
        for p in posts:
            dest = tmp / p["slug"]
            dest.mkdir()
            (dest / "index.html").write_text(p["page"])
            for sub in ("figures", "data"):
                if (POSTS / p["slug"] / sub).is_dir():
                    shutil.copytree(POSTS / p["slug"] / sub, dest / sub)
        (tmp / "index.html").write_text(render_home(posts, tpl))
        (tmp / "404.html").write_text(NOT_FOUND)
        (tmp / ".nojekyll").write_text("")
        old = ROOT / ".out-old"
        if old.exists():
            shutil.rmtree(old)
        if OUT.exists():
            OUT.rename(old)
        tmp.rename(OUT)
        if old.exists():
            shutil.rmtree(old)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    print(f"wrote {OUT} ({len(posts)} post(s))")
    return 0


if __name__ == "__main__":
    argv = sys.argv[1:]
    if [a for a in argv if a != "--strict"]:
        sys.exit(__doc__)
    sys.exit(build("--strict" in argv))
