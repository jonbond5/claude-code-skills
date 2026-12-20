# claude-code-skills

_Note_: **This repo is human-designed, 100% AI developed**. 
For my thoughts on the methodology and why this project matters, please read the [blog on this repo's GitHub Pages site](https://jonbond5.github.io/claude-code-skills/). This repo will be actively maintained (sentiment CAO August 2026).

Three Claude Code plugins built around one idea: **an agent that checks its own work has to be
able to watch the check fail.**

Every guard in here ships with a negative test. Every gate is wired so its exit status is what the
next step depends on — not a line of output somebody reads. That constraint shaped all three
plugins, and it is most of what makes them different from a prompt in a markdown file.

| Plugin | What it does |
|---|---|
| **[session-lifecycle](plugins/session-lifecycle/)** | Closing a session properly: capture what was learned (`distill`), reclaim what was created (`docker-sweep`), and file the thread as finished (`close-session`). |
| **[agent-waits](plugins/agent-waits/)** | Making an agent wait without burning tokens. `sleep-gate` bridges a bounded wait such as a rate-limit window; `constantly-monitor` sets up a recurring, self-healing wake loop that survives the window it is waiting out. |
| **[bug-ledger](plugins/bug-ledger/)** | Bug status derived from each bug's own reproducer test instead of prose in notes: a bug is open exactly while its test fails. Adds a session brief of derived-open bugs and a memory guard that refuses writes asserting bug status. |

Also here: **[`rules/`](rules/)** — five path-scoped rule files that load automatically when Claude
touches a matching file (skill authoring, workflow scripts, git staging, writing code, testing), and
**[`docs/working-rules.md`](docs/working-rules.md)**, the always-loaded working agreement the plugins
were written against.

## Install

```bash
/plugin marketplace add jonbond5/claude-code-skills
/plugin install session-lifecycle
/plugin install agent-waits
/plugin install bug-ledger
```

Full instructions, including the manual copy route and how to install `rules/`, are in
[docs/installing.md](docs/installing.md).

## The idea, in one example

`docker-sweep` reports by default and deletes only on an explicit opt-in, because it runs against a
shared daemon where a pattern-matched `docker rm` can take out another project's database.
`sleep-gate` writes a durable breadcrumb before it sleeps, because the whole point is surviving a
context the agent will not remember. In both, the safe behaviour is the default and the dangerous one
has to be asked for.

## What these assume

Written for Claude Code on Linux with `git`, `python3` (3.11+) and `bash`. Nothing here calls a paid
API beyond Claude Code itself.

## Status and honesty about it

These came out of one person's daily use, not a product plan. Consequences worth knowing:

- **The rules encode specific incidents.** Each entry in `rules/` and `docs/working-rules.md` exists
  because something broke. They read as strong claims because they were expensive. Yours will differ;
  fork them.
- **Mostly prose.** The skills here are instructions to an agent, and prose is tested by running it.

Issues and PRs welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Retired: autobuild

`autobuild` was removed after 0.2.0 (the first release that no longer ships it is 0.4.0; a 0.3.0 was
prepared but never published). It is no longer maintained and should not be installed. Its last
published version is tag `v0.2.0` in this repository's history.

## Licence

MIT. See [LICENSE](LICENSE).
