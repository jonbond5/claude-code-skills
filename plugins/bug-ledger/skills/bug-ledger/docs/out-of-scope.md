# Deliberately out of scope (first version)

- **Features.** A separate ledger, built after this one is production-ready; features need an acceptance test instead of a reproducer.
- **Migration of an existing project's notes** (acceptance criterion 6): only the `migrate-notes` drafting tool exists; nothing is written to any project repo by this build.
- **Editing settings.json.** Under the plugin there is nothing to add (the plugin registers its own hooks and `install` prints no JSON). From a manual, non-plugin copy `install` prints the hook JSON under a manual-only heading; the user adds it.
- **Release** to the public skills repo, and any scrub of personal paths.
- **Third-party trackers, network services, a database.** Files in git only.
- **Bugs without a runnable reproducer** (needs the live database etc.): they stay `candidate` or are closed `unconfirmed`; the ledger does not pretend to know their status.
- **Fixtures, conftest files and test-support modules in the fingerprint** (they are hashed and WARN on change, never turn the entry red), fix-commit lookup via git log, cross-entry mechanism analytics. (History append-only enforcement is NOT out of scope: it ships.)
- **Provenance of numbers and subagent-brief premises** (gaps G1/G2 in the handoff's deep probe): not addressed.

- Detecting a faked fix through a data helper at a non-test path, or through `sitecustomize`: test-support files are classified by pytest's own structure (conftest, rootdir, test directories, imports reached from a conftest or the reproducer), never by file name; what that misses is by convention plus review of the `.ledger/` diff.
- **Resisting deliberate multi-step forgery.** The ledger is a consistency tool, not a security boundary (see the threat model in docs/design.md).
- A tombstone for a wontfix/closed-* entry that never had a `fixed` event is not re-run (nothing claims a fix).
- The first reproducer version is not compared with the file at the reproduce commit (the file is often uncommitted then); the hash chain and consecutive-commit continuity rules replace it.
- A tombstoned bug that regresses AFTER the tombstone was added is no longer watched: the tombstone is judged at the commit that added it, in every clone.
- Exclusive-fixture plans are computed at run time (one batched collection, cached in `.git/bug-ledger/plans`, failing closed); the cost is one extra pytest collection per run when the cache is cold.
- `tombstone --target-removed` cannot tell a removal from a rename that changes the body too, or from a removal committed together with unrelated deletions of the same name: it refuses the first it can recognise (same body, still defined at HEAD) and leaves the rest to review.
- A `--target-removed` retirement of a bug whose recorded failure is AttributeError and whose code was removed so that the same AttributeError appears again is refused (the signature exclusion cannot tell them apart): reopen and close it by hand.
