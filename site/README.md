# Notes from building with Claude Code

A small static blog (this folder, `site/`): one folder per post, one build script, plain HTML out.
Needs Python 3 and the `markdown` package (`pip install markdown`).

## Add a post

1. Make a folder `posts/<slug>/` (lowercase, hyphens, e.g. `posts/my-new-tool/`).
2. Write `posts/<slug>/post.md`. It starts with the title, then two italic lines:

       # The post title

       *December 19, 2026*

       *The standfirst: one or two sentences. It also appears on the home page.*

   Everything after that is ordinary Markdown. The title, date and standfirst are
   the only metadata; there is no config file.
3. Optional: put charts in `posts/<slug>/figures/` as `figure-N.svg` (plus
   `figure-N-narrow.svg` for small screens). A caption written as
   `> **Figure N - ...**` is matched to `figure-N.svg`. Put downloadable files in
   `posts/<slug>/data/`, and post-specific footer text in `footer.html`.
   A `charts.py` in the post folder can generate the figures into its own `figures/`.
4. Placeholders such as `[DATE]`, `[LINK...]`, `[CHECK...]` show up as red marks.
   `<!-- notes -->` and everything after a `---SOURCE MAP---` line are author notes: the build
   drops them and the public export strips them from the published `post.md` (`postsrc.py`).
   A folder starting with `_` is skipped, so use `posts/_draft-name/` for work in progress.

## Build

1. From `site/`, `python3 build.py` writes everything into `out/` (home page, one folder per post,
   `404.html`, `.nojekyll`). `python3 build.py --strict` also fails on any unfinished
   placeholder. A figure caption with no chart file always fails. A failed build leaves
   the previous `out/` as it was.
2. `python3 tools/check_contrast.py` checks the colours of the template and charts.

## Preview locally

1. `python3 -m http.server -d out 8000`
2. Open `http://localhost:8000/`. All links are relative, so the same `out/` also
   works under a subpath such as `/claude-code-skills/`.

## Deploy

1. Run `site/deploy.sh <remote-url> <branch>`, for example
   `site/deploy.sh https://github.com/jonbond5/claude-code-skills.git gh-pages`.
2. It builds strictly, refuses to continue if `out/` contains a private string (local
   paths, an email provider, `192.168.`, `/tmp/`, key headers, `sk-ant`; see
   `tools/check_private.sh`), commits `out/` on top of the branch's current tip and
   pushes it as a fast-forward. It never forces.

The site title is the `SITE_TITLE` constant at the top of `build.py`.
