export const meta = {
  name: 'implement-verify',
  description: 'Verify a build against its acceptance criteria: one reviewer per criterion, then a skeptic per claimed PASS',
  whenToUse: 'Called by autobuild after implementers finish and the suite has been compared. Targets self-preferential bias — implementers over-report success.',
  phases: [
    { title: 'Per-criterion review', detail: 'one reviewer per acceptance criterion' },
    { title: 'Refute passes', detail: 'a skeptic tries to break every claimed PASS' },
    { title: 'Constraints', detail: 'binding-constraint adherence over the whole diff' },
  ],
}

// ---------------------------------------------------------------------------
//   scopeContract  string   passed VERBATIM to every agent
//   criteria       array    ["done when X is observable", ...]  (required)
//   diffRef        string   how to obtain the diff, e.g. "git diff develop...HEAD"
//   constraints    array    binding constraints to check adherence against
// ---------------------------------------------------------------------------

// Args may arrive as an object OR as a JSON-encoded string depending on how the
// caller serializes them. Parse rather than failing at the first field access.
function readArgs(raw) {
  if (raw == null) return {}
  if (typeof raw === 'string') {
    const s = raw.trim()
    if (!s) return {}
    try {
      const parsed = JSON.parse(s)
      return typeof parsed === 'object' && parsed !== null ? parsed : {}
    } catch { return {} }
  }
  return raw
}

const a = readArgs(args)
if (!a.scopeContract) {
  throw new Error(
    `implement-verify: scopeContract is required. Received keys: ` +
    `[${Object.keys(a).join(', ') || 'none'}] (type ${typeof args}).`
  )
}
if (!Array.isArray(a.criteria) || !a.criteria.length) {
  throw new Error('implement-verify: criteria[] is required and must be a non-empty array')
}

const diffRef = a.diffRef || 'git diff $(git merge-base HEAD develop)...HEAD'

const CONTRACT = `
=== SCOPE CONTRACT — verbatim, never paraphrased ===
${a.scopeContract}
=== END SCOPE CONTRACT ===
`

const CRITERION_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  required: ['status', 'evidence', 'evidence_kind'],
  properties: {
    status: { type: 'string', enum: ['PASS', 'FAIL', 'UNVERIFIABLE'] },
    evidence: { type: 'string', description: 'The command run and its actual output, or the file:line proving it. Not a description.' },
    evidence_kind: {
      type: 'string',
      enum: ['MEASURED_OUTPUT', 'CITATION', 'CONFIG_ASSERTION'],
      description:
        'MEASURED_OUTPUT = you ran a command and are quoting its real output. ' +
        'CITATION = you are pointing at code that appears to do it, without running it. ' +
        'CONFIG_ASSERTION = you are relying on a flag, constant, or a test name/green suite. Be honest here.',
    },
    notes: { type: 'string' },
  },
}

// A PASS backed by a command and its real output has already been measured — a
// skeptic re-running the same command adds ~45k tokens and no information.
// A PASS backed by a citation or a config assertion has NOT been measured, and
// that is exactly the shape that ships false passes. So refute selectively.
// The script does not trust the agent's self-classification alone: evidence that
// claims MEASURED_OUTPUT but contains no command-like token is treated as unmeasured.
const COMMAND_MARKER = /(^|\n)\s*[$>]|\bpython3?\b|\bpytest\b|\bcurl\b|\bgit \b|\bsqlite3\b|\bnpm\b|HTTP \d{3}|STATUS:/i
const needsRefutation = (r) => {
  if (r.evidence_kind !== 'MEASURED_OUTPUT') return true
  if (!COMMAND_MARKER.test(r.evidence || '')) return true   // claimed measured, looks asserted
  return false
}

const REFUTE_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  required: ['refuted', 'reason'],
  properties: {
    refuted: { type: 'boolean', description: 'True if the claimed PASS does not actually hold.' },
    reason: { type: 'string' },
    evidence: { type: 'string' },
  },
}

const CONSTRAINTS_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  required: ['violations', 'outOfScopeFiles'],
  properties: {
    violations: {
      type: 'array',
      items: {
        type: 'object',
        additionalProperties: false,
        required: ['constraint', 'how'],
        properties: { constraint: { type: 'string' }, how: { type: 'string' }, evidence: { type: 'string' } },
      },
    },
    outOfScopeFiles: {
      type: 'array',
      description: 'Files modified that are not in the plan CHANGES list.',
      items: { type: 'string' },
    },
    observations: {
      type: 'array',
      description: 'At most 3 advisory notes. Anything beyond 3 is dropped.',
      items: { type: 'string' },
    },
  },
}

// ---------------------------------------------------------------------------
// MODEL TIERING — a per-stage judgment, not a global default.
//
//   criterion review  inherit  NOT merely evidence-production here: `needsRefutation`
//                              below SKIPS the skeptic when the reviewer returns
//                              measured command output, so a reviewer's PASS can be
//                              terminal. A stage that can end unchecked is a gate.
//   refute            inherit  defaults to refuted=true when it cannot substantiate,
//                              so a weaker model fails toward overturning true passes
//                              AND toward waving through false ones. Asymmetric both
//                              ways; leave it alone.
//   constraints       sonnet   set comparison plus a fixed checklist over one diff:
//                              which modified files are not in the CHANGES list, and
//                              is each named constraint respected. Bounded, and its
//                              output is a list the orchestrator reads, not a verdict
//                              that terminates anything.
// ---------------------------------------------------------------------------

log(`verifying ${a.criteria.length} criteria: 1 reviewer + up to 1 refuter each, + 1 constraint pass = up to ${a.criteria.length * 2 + 1} agents`)
log(`model tiers: constraints (sonnet/high) — per-criterion reviewers and refuters inherit the session model`)

// pipeline(), not parallel() — each criterion goes review -> refute independently.
// Criterion 1's refutation runs while criterion 4 is still under review. No barrier
// is needed because no stage reads across criteria.
const results = await pipeline(
  a.criteria,

  // Stage 1 — one reviewer per criterion, scoped to that criterion alone.
  (criterion, _orig, i) =>
    agent(
      `${CONTRACT}
Verify EXACTLY ONE acceptance criterion against the built code. Ignore every other criterion —
another reviewer has each of those.

CRITERION: ${criterion}

Obtain the diff with: ${diffRef}

Rules:
- **Assert on the EFFECT, never on the configuration.** "The flag is set to true", "the constant is
  100", "the test named test_x_enforced passes" are NOT evidence the behavior happens. Run the thing
  and observe the output. A green test proves the behavior only if you have READ the test and
  confirmed it exercises the behavior rather than asserting on a constant.
- Evidence means the command you ran and its ACTUAL output, or a file:line that proves it. A
  description of what the code should do is not evidence.
- If you cannot verify it without infrastructure you do not have, return UNVERIFIABLE and say what is
  missing. UNVERIFIABLE is an honest answer; a guessed PASS is not.
- **Verify on the path the USER exercises, not only in isolation.** A guard that is correct as a
  function can be a no-op in production because something upstream already destroyed the condition it
  checks — a COALESCE in SQL, a normalization in a loader, a default applied before the check runs.
  Exercise the endpoint / CLI / entry point, then trace backwards. A green isolation test beside a
  broken exercised path is the single hardest false PASS to see.
- Do not opine on style, future-proofing, or adjacent code.

READING BUDGET. Open the files this criterion touches, plus whatever the check itself requires. Do not
survey the repo for background. Prefer one targeted command over reading files end to end.

OUTPUT DISCIPLINE. Return the verdict and its evidence. No preamble, no restatement of the criterion,
no summary of what you read.`,
      { label: `criterion:${i}`, phase: 'Per-criterion review', schema: CRITERION_SCHEMA, effort: 'high' }
    ).then((v) => ({ criterion, review: v })),

  // Stage 2 — refute SELECTIVELY. FAIL and UNVERIFIABLE need no skeptic, and
  // neither does a PASS already backed by a command and its real output.
  // Measured across two live runs: when the reviewer runs the thing, the refuter
  // has nothing to overturn and costs ~45k tokens to confirm what was measured.
  (r) => {
    if (!r?.review || r.review.status !== 'PASS') return r
    if (!needsRefutation(r.review)) {
      log(`skip refute (${r.review.evidence_kind}, command output present): ${r.criterion.slice(0, 60)}`)
      return { ...r, refutation: { refuted: false, reason: 'PASS backed by measured command output; refutation skipped by evidence-shape rule' }, refuteSkipped: true }
    }
    return agent(
      `${CONTRACT}
An implementer built this and a reviewer says the criterion PASSES. Try to prove it does NOT.
Implementers over-report success and rationalize failures as benign; reviewers sometimes cite evidence
that does not exist. Default to refuted=true if you cannot substantiate the pass yourself.

CRITERION: ${r.criterion}
REVIEWER'S CLAIMED EVIDENCE: ${r.review.evidence}

Check, in order:
1. Does the cited evidence EXIST and say what the reviewer claims? Re-run the command yourself.
2. Is the criterion satisfied on the EDGE cases, or only the happy path? If the change adds a guard,
   construct the violation and watch it fire — a guard verified only on known-good input is unverified.
3. For any new input the change introduces: what does it resolve to when its source is MISSING? A
   default indistinguishable from a real measurement (0.0 for an unmeasured quantity, an empty list
   reading as "nothing happened") means the criterion does not really pass.

Obtain the diff with: ${diffRef}`,
      { label: `refute:${r.criterion.slice(0, 40)}`, phase: 'Refute passes', schema: REFUTE_SCHEMA, effort: 'high' }
    ).then((v) => ({ ...r, refutation: v }))
  }
)

// One pass over the whole diff for constraints and scope creep — this genuinely
// needs the full change set, so it is not per-criterion.
phase('Constraints')
const constraintCheck = await agent(
  `${CONTRACT}
Review the COMPLETE diff for two things only.

1. **Binding-constraint adherence.** For each constraint below, is it respected or violated? Cite
   evidence for every violation.
${(a.constraints || []).map((c, i) => `   ${i + 1}. ${c}`).join('\n') || '   (none supplied)'}

2. **Scope.** List every modified file that is NOT in the plan's CHANGES list.

Then at most THREE advisory observations. Anything beyond three is dropped, so choose.
Do not opine on style or future-proofing.

Obtain the diff with: ${diffRef}`,
  { label: 'constraints', phase: 'Constraints', schema: CONSTRAINTS_SCHEMA, model: 'sonnet', effort: 'high' }
)

const clean = results.filter(Boolean)
const verified = clean.filter((r) => r.review?.status === 'PASS' && !r.refutation?.refuted)
const overturned = clean.filter((r) => r.review?.status === 'PASS' && r.refutation?.refuted)
const failed = clean.filter((r) => r.review?.status === 'FAIL')
const unverifiable = clean.filter((r) => r.review?.status === 'UNVERIFIABLE')

log(`${verified.length} verified, ${overturned.length} overturned by refutation, ${failed.length} failed, ${unverifiable.length} unverifiable`)

return {
  allCriteriaPass: failed.length === 0 && overturned.length === 0 && unverifiable.length === 0,
  verified: verified.map((r) => ({ criterion: r.criterion, evidence: r.review.evidence })),
  overturned: overturned.map((r) => ({ criterion: r.criterion, claimed: r.review.evidence, refutedBecause: r.refutation.reason })),
  failed: failed.map((r) => ({ criterion: r.criterion, evidence: r.review.evidence })),
  unverifiable: unverifiable.map((r) => ({ criterion: r.criterion, missing: r.review.evidence })),
  constraintViolations: constraintCheck?.violations || [],
  outOfScopeFiles: constraintCheck?.outOfScopeFiles || [],
  observations: (constraintCheck?.observations || []).slice(0, 3),
}
