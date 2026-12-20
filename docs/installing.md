# Installing

## As plugins (recommended)

```
/plugin marketplace add jonbond5/claude-code-skills
/plugin install session-lifecycle
/plugin install agent-waits
/plugin install bug-ledger
```

Install only what you want — the three plugins are independent.

Verify with `/plugin` (the plugin should be listed and enabled) and by typing `/sleep-gate` or
`/distill` and seeing the skill load rather than an opaque `Execute skill:` line.

## Manually

Clone, then copy the skill directories into your own skills folder:

```bash
git clone https://github.com/jonbond5/claude-code-skills.git
cd claude-code-skills

# these two plugins are plain skill directories
cp -r plugins/session-lifecycle/skills/* ~/.claude/skills/
cp -r plugins/agent-waits/skills/*       ~/.claude/skills/
```

For those two there is no hook to register, no state file and no daemon, so the manual copy is a
complete install rather than a degraded one. The plugin route is still easier to update.

`bug-ledger` is different: it registers hooks (a session brief and a memory guard), so install it as a
plugin. A manual copy gives you the skill and CLI but not the hooks.

## Installing the rules

`rules/` holds path-scoped rule files. Claude Code loads one automatically when it touches a file
matching the `paths:` glob in that file's frontmatter, so they cost nothing until they are relevant.

```bash
cp rules/*.md ~/.claude/rules/
```

Read them before adopting them. Each one encodes a specific incident on a specific stack, and a few
are strong claims that may not hold for you — `workflow-scripts.md` assumes a particular
dynamic-workflow runner shape, and `testing.md`'s traps are written around containerised pytest
suites. Take what applies.

`docs/working-rules.md` is the always-loaded working agreement these were factored out of. It is a
worked example rather than something to install wholesale; copying another person's operating rules
into your own `CLAUDE.md` unread is how that file becomes long enough to stop being read.

## Requirements

- Claude Code, on Linux or macOS
- `git`
- `python3` 3.11 or later, for the skills that ship scripts
- `bash`
- Docker, optional — only `docker-sweep` uses it

## Checking it works

Type `/sleep-gate` or `/distill` and confirm the skill loads. These plugins are prose and ship no
scripts of their own, so there is no suite to run.

## Uninstalling

```
/plugin uninstall session-lifecycle
/plugin uninstall agent-waits
/plugin uninstall bug-ledger
```

`sleep-gate` writes state under `~/.claude/sleep-gate/` and `close-session` under
`~/.claude/session-closes/`. Uninstalling leaves those in place; remove them by hand if you want the
state gone.

If you installed `autobuild` from an earlier release, uninstall it too (`/plugin uninstall autobuild`);
it was removed after 0.2.0 and is absent from 0.4.0, the first release without it (a 0.3.0 was prepared but never published).
