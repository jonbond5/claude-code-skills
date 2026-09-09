# Changelog

Versions follow the marketplace manifest. Each release records the private source commit it was
built from, so any published file can be traced back to the revision that produced it.

## 0.2.0 — 2026-09-08

The first release built entirely by the export pipeline rather than finished by hand in this
repository. Everything the 0.1.0 release had corrected downstream — the version numbers, the
changelog itself, the `rules/` cut, the README's project note — was recovered into the private
sources it is generated from, so it survives this release and the next one.

### Added
- **`review`** — a third skill in `autobuild`. Grades finished work through independent lenses in
  parallel, attacks every claimed pass, and emits a verdict record a gate can read rather than a
  prose opinion a reader has to trust. `build` calls it as a mandatory stage.
- **Seven subagents** — `unit-cutter` (cutting an ask into file-disjoint units is now a dispatched
  decision with a transcript, not an inline one), `criteria-verifier` (proves a criteria set can be
  jointly satisfied by some real state of the code *before* an implementer is sent at it),
  `drift-auditor` (maps every requirement in the original ask to a verdict), `transcript-auditor`
  (grades how a claim was reached, not only what it says), `lens-security`, and a two-agent cleanup
  team — `cleanup-scout` gathers evidence and proposes nothing, `disposal-verifier` independently
  proves each candidate disposable and returns the command that establishes it.
- **Six gate scripts** (`scripts/`), each one a check the recipes previously carried as prose and
  that was therefore skipped under pressure. Each exits non-zero on its own verdict, so the step
  after it can depend on the exit status instead of on someone reading a line of output:
  `unit-gate` (the unit landed, stayed in its lane, and is still green from a fresh clone with the
  environment stripped), `review-gate` (every lens reported, every criterion was attacked, and the
  reviewer left the work byte-unchanged), `drift-gate` (every requirement reached a verdict and
  every drop carries a justification), `cleanup-gate` (reports by default; removes only proven-
  redundant literal paths, never a pattern), `process-audit-gate` (whether a claim's evidence
  exists in the agent's own transcript), and `suite-check` (whether the suite is internally
  coherent enough to run at all).
- **Two workflow scripts** (`workflows/`) restoring deterministic control flow — a hard round
  ceiling, per-finding refutation, and convergence on consecutive clean rounds — to the review and
  implement-verify loops.
- **`plugins/autobuild/tests/`** — a conformance suite for everything above. Every case drives a
  gate in both directions: a constructed violation it must refuse, and legitimate input it must
  stay quiet on. The workflow scripts cannot be executed outside their runner, so they are checked
  structurally instead — the metadata block is a pure literal, and every declared phase is entered
  and every entered phase declared.

### Changed
- `autobuild` ships executable code again, and the release pipeline now refuses to publish any of
  it without a passing suite alongside — a rule that previously had nothing to bite on. That code
  is narrow by design: gates a recipe invokes by path and that exit when they are done. The
  hook-based runtime deleted in 0.1.0 stays deleted, and with it the state file whose per-project
  lock made two concurrent runs impossible.
- The lane check that lets a unit commit its own run trace now inspects the file's contents, not
  just its path. A real source file committed under a trace filename previously passed.
- `docs/installing.md` covers the two directories a manual install has to place by hand, including
  the workflow scripts, which resolve from `~/.claude/workflows/` rather than from the plugin.

### Fixed
- Every published version number. All four were renumbered to 0.1.0 by editing this repository
  directly, while the sources they are generated from still said 1.0.0 — so the next release would
  have republished the whole marketplace as 1.0.0 without anyone choosing it. A release gate now
  refuses to publish when the marketplace version and the plugin manifests disagree, or when the
  version has no entry in this file.
- The `rules/` cut described in 0.1.0 below was applied only to this repository, so every fresh
  export silently republished all six removed files. It is now an exclusion in the manifest. The
  two entries that cut kept by relocating — the harness-timeout `docker exec` orphan and the
  fabricating-fallback-fixture rule — were also downstream-only, and now exist in the sources they
  were said to have been moved into.

### Notes
- Numbering stays deliberately conservative: this adds capability and removes nothing, so 0.2.0.
- An independent disclosure review was run against the built tree before this release, deliberately
  working past the leak gate's pattern list rather than re-running it. It found six things the gate
  had no rule for: a domain noun naming the subject of a private pipeline, a personal behavioural
  observation left behind by a rewrite that fired on half a sentence, two dated personal
  authorisations published as if they were general guidance, one machine's hardware capability
  stated as fact, and storage figures from one host. All are fixed at the source, and the gate's
  own pattern list grew the nouns it had been missing — each with a case that watches it fire and a
  control that watches it stay quiet.
- `autobuild` now names six verify lenses. Five come from
  `pr-review-toolkit@claude-plugins-official` and the sixth ships here. It runs without that
  plugin installed; you lose those five.

## 0.1.0 — 2026-08-12

First public release.

### Added
- **autobuild** — autonomous build pipeline: unit scoping, worktree-isolated implementers, standing
  verify lenses, one adversarial skeptic per acceptance criterion, and an independent judge that
  terminates the run against the original ask. Bundles `design` for turning a discussion into a
  build-ready handoff. Built from Claude Code's own primitives — subagents, worktree isolation, the
  task list and git — with no state file, no lock directory and no session hooks, so two runs in one
  repository cannot observe or block each other.
- **session-lifecycle** — `distill`, `docker-sweep`, `close-session`.
- **agent-waits** — `sleep-gate`, `constantly-monitor`.
- **rules/** — five path-scoped rule files loaded automatically on matching file types.
- **docs/working-rules.md** — the always-loaded working agreement the plugins were written against.

### Notes
- Numbered 0.1.0, not 1.0.0. An earlier `v1.0.0` tag existed locally and was never published
  anywhere; this is the first release to leave the repository, and 0.1.0 states its maturity
  honestly.
- `rules/` was cut back to the harness core before publication. Six stack-specific files
  (`python.md`, `database.md`, `ml-modeling.md`, `gpu-torch.md`, `frontend.md`,
  `docker-containers.md`) and three `testing.md` entries were removed as lore inherited from the
  private origin repo rather than anything about the Claude Code harness; two entries were kept by
  relocating them — the harness-timeout `docker exec` orphan into `testing.md`, and the
  fabricating-fallback-fixture rule into `writing-code.md`. Git history is the archive.
- `autobuild`'s two optional verify lenses come from `pr-review-toolkit@claude-plugins-official`.
  It runs without that plugin installed; those two lenses are skipped.
- Four planning skills that `autobuild` superseded (`feature-to-plan`, `harden-plan`,
  `implement-plan`, `project-to-plan`) are not published. Two of them covered plan-only work that
  `autobuild` deliberately does not do — attacking a plan without building it, and interactive
  whole-project requirements hardening. If that is what you want, `design` is the closest thing here.
