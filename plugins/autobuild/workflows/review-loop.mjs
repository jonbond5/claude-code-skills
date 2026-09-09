export const meta = {
  name: 'review-loop',
  description: 'Adversarial architect-reviewer loop: diverse-lens review, per-finding refutation, loop-until-dry with a hard ceiling',
  whenToUse: "Called by autobuild's design phase. Hardens a design against an immutable ask. Not for interactive stages.",
  phases: [
    { title: 'Draft', detail: 'architect produces or revises the design' },
    { title: 'Review', detail: 'diverse lenses attack it in parallel' },
    { title: 'Refute', detail: 'one skeptic per blocking finding tries to kill it' },
    { title: 'Question check', detail: 'does the final design still answer the original ask' },
  ],
}

// ---------------------------------------------------------------------------
// Args (all optional except frozenContext + seed)
//
//   frozenContext  string  passed VERBATIM to every agent, every round
//   seed           string  round 1 input: a brief, a contract + findings, or a plan
//   maxRounds      number  HARD ceiling on draft rounds (default 3)
//   dryRounds      number  consecutive clean rounds required to converge (default 1)
//   lenses         array   review lenses to run each round (default: 3 below)
//   refuteCap      number  max findings refuted per round (default 3)
//   probeFacts     array   optional load-bearing claims to verify before round 1
// ---------------------------------------------------------------------------

// Args may arrive as an object OR as a JSON-encoded string depending on how the
// caller serializes them. Solve it here rather than failing at the first field
// access — a stringified payload otherwise dies instantly with a misleading
// "frozenContext is required" on a call that supplied it.
function readArgs(raw) {
  if (raw == null) return {}
  if (typeof raw === 'string') {
    const s = raw.trim()
    if (!s) return {}
    try {
      const parsed = JSON.parse(s)
      return typeof parsed === 'object' && parsed !== null ? parsed : { seed: s }
    } catch {
      return { seed: s }   // a bare prompt string is a usable seed
    }
  }
  return raw
}

const a = readArgs(args)
const missing = ['frozenContext', 'seed'].filter((k) => !a[k])
if (missing.length) {
  throw new Error(
    `review-loop: missing required arg(s): ${missing.join(', ')}. ` +
    `Received keys: [${Object.keys(a).join(', ') || 'none'}] (type ${typeof args}). ` +
    `Pass args as a JSON object, e.g. { frozenContext: "...", seed: "..." }.`
  )
}

const MAX_ROUNDS = a.maxRounds ?? 3
const DRY_ROUNDS = a.dryRounds ?? 1
const REFUTE_CAP = a.refuteCap ?? 3

// Option A (2026-08-01): altitude rule + severity rebinding. Root cause it fixes,
// measured on the gate-calibration design (5 rounds, blockers 11->11->10, doc
// 250->590 lines): a design that freezes implementation detail as BINDING spec
// turns every mechanical slip into a correctness BLOCKER, and each revision adds
// more frozen mechanism, so the finding surface grows as fast as findings close.
// altitude:false preserves the old behavior — control arm and escape hatch.
const ALTITUDE = a.altitude ?? true

const ALTITUDE_RULE = ALTITUDE ? `
ALTITUDE RULE — keep two kinds of content visibly separate:
- BINDING: the ask, acceptance criteria, numbered invariants (I1, I2, ...), interfaces and
  contracts, failure-class contracts (e.g. 'every failure path terminates loud, never in a state
  indistinguishable from success'), and factual claims about the existing repo. State invariants
  explicitly and number them — they are what reviewers hold you to.
- ILLUSTRATIVE: command lines, code sketches, schemas, flag names — realizations the BUILD phase
  will write and verify with tests. Mark every such block '(illustrative)' in its heading or fence
  info string. A sketch is a sketch: never freeze a runnable command you have not run, and never
  put load-bearing semantics ONLY in a sketch — state the invariant it illustrates in binding
  prose beside it.
` : ''

const SEVERITY_REBIND = ALTITUDE ? `
SEVERITY REBINDING. The design separates BINDING content (numbered invariants, contracts,
interfaces, repo claims) from ILLUSTRATIVE sketches (blocks marked illustrative). A defect inside
ILLUSTRATIVE content is [NITPICK] — the build phase realizes and tests sketches — UNLESS the defect
shows a stated invariant or binding contract cannot hold as designed; then it is [BLOCKER] and you
set falsifies to the invariant it breaks. Defects in BINDING content keep full severity. Mechanism
NOT marked illustrative counts as binding — if you think it should have been a sketch, say so in
one NITPICK rather than attacking its mechanics line by line.
` : ''

// ---------------------------------------------------------------------------
// MODEL TIERING — a per-stage judgment, not a global default.
//
// The line: a stage that can END or BLOCK the run on its own inherits the session
// model (omit `model`). A stage that produces EVIDENCE against a written rubric,
// which something downstream then checks, runs on sonnet.
//
//   probe            sonnet  runs commands, quotes output. Mechanical by definition.
//   repo-fidelity    sonnet  grep/read/cite against the real code — a checking task
//                            with a fixed output shape, and every finding it raises
//                            is refuted downstream before it counts.
//   reinvention      inherit needs breadth of recall (name the library, name the
//   failure-modes    inherit pattern), which is exactly what the cheap tier lacks.
//   architect        inherit open-ended synthesis; the artifact everything else grades.
//   refute           inherit ASYMMETRIC FAILURE: the refuter defaults to refuted=true
//                            when it cannot substantiate a finding, so a weaker model
//                            fails toward KILLING real blockers. Do not downgrade.
//   question-check   inherit sole guard against the loop mutating the ask.
//
// A lens may override its own tier by setting `model` in a caller-supplied `lenses`.
// ---------------------------------------------------------------------------

const DEFAULT_LENSES = [
  {
    key: 'reinvention',
    prompt: `Hunt ONLY for reinvention and missed named patterns.
Flag [REINVENT] when custom code duplicates a mature library's job — NAME the library.
Flag [PATTERN] when a named pattern from distributed-systems/architecture literature directly fits
and the design ignores it (outbox, saga, dead-letter queue, backpressure, bulkhead, idempotency key,
circuit breaker, retry-with-jitter).
Do NOT flag: stylistic preference, "you could also use X" when the current choice is defensible, or
custom code the architect gave a stated reason for. If the architect gave a reason, do not re-litigate it.`,
  },
  {
    key: 'failure-modes',
    prompt: `Hunt ONLY for ways this breaks in week one.
Flag [BLOCKER] for: race conditions, unbounded queues or growth, undefined transaction boundaries,
dependency cycles, safety-rule bypass, contradictory constraints, and missing failure modes.
Include NULL PRE-FLIGHT: for every NEW input the design introduces (config value, API field, joined
column, upstream signal), state what it resolves to when its source is MISSING, and classify that
default HONEST (a real neutral, distinguishable from a measurement) or SILENT LIE (indistinguishable
from a genuine value — 0.0 for an unmeasured quantity, an empty list reading as "nothing happened",
a fixture firing on the success path). Every SILENT LIE is a [BLOCKER].`,
  },
  {
    key: 'repo-fidelity',
    model: 'sonnet',
    prompt: `Hunt ONLY for claims about the codebase that are FALSE.
Read the actual code. For every factual assertion the design leans on — this table has rows, this
column exists and is populated, this endpoint exists, this constant is what a comment says it is,
this function is called from there — VERIFY IT and flag [BLOCKER] on any that fails.
Also grep WRITERS and READERS separately for any value the design says one component writes and
another reads: a writer with no readers is a [BLOCKER], not dead code.
Cite file:line for every claim you make. A finding you cannot cite is not a finding.`,
  },
]

const LENSES = a.lenses ?? DEFAULT_LENSES
const BLOCKING = new Set(['BLOCKER', 'REINVENT', 'PATTERN'])

const FINDINGS_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  required: ['findings', 'verdict'],
  properties: {
    findings: {
      type: 'array',
      items: {
        type: 'object',
        additionalProperties: false,
        required: ['tag', 'claim', 'reason'],
        properties: {
          tag: { type: 'string', enum: ['BLOCKER', 'REINVENT', 'PATTERN', 'NITPICK'] },
          claim: { type: 'string', description: 'One sentence: what is wrong.' },
          reason: { type: 'string', description: 'One sentence: the specific library, pattern, or failure mode.' },
          evidence: { type: 'string', description: 'file:line, a command and its output, or empty if none.' },
          narrows_scope: {
            type: 'boolean',
            description: 'True if acting on this finding would NARROW or REDIRECT what the ask asked for.',
          },
          narrows_how: { type: 'string', description: 'If narrows_scope, one sentence on what it would become instead.' },
          falsifies: { type: 'string', description: 'For a BLOCKER against ILLUSTRATIVE content: the numbered invariant or binding contract the defect falsifies. Empty otherwise.' },
        },
      },
    },
    verdict: { type: 'string', enum: ['convergent', 'another round needed', 'redesign'] },
  },
}

const REFUTE_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  required: ['refuted', 'reason'],
  properties: {
    refuted: { type: 'boolean', description: 'True if the finding does NOT hold up.' },
    reason: { type: 'string' },
    evidence: { type: 'string' },
  },
}

const QUESTION_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  required: ['answers_ask', 'drifted'],
  properties: {
    answers_ask: { type: 'boolean' },
    drifted: {
      type: 'array',
      description: 'Headline items in the design that do NOT trace to the ask.',
      items: { type: 'string' },
    },
    became_the_question: {
      type: 'string',
      description: 'A reviewer control that got promoted into the organizing question, if any.',
    },
  },
}

// A finding's identity, for dedup across lenses AND across rounds.
const keyOf = (f) => `${f.tag}:${f.claim.toLowerCase().replace(/[^a-z0-9 ]/g, '').split(/\s+/).slice(0, 12).join(' ')}`

const ASK_BLOCK = `
=== FROZEN CONTEXT — reproduced verbatim, never paraphrased ===
${a.frozenContext}
=== END FROZEN CONTEXT ===

Your concerns become gates INSIDE this question. They never become the question.
`

// ---------------------------------------------------------------------------

// Probes are agents too. Excluding them under-reported the real fan-out by the
// probe count on the first live run (projected 5, ran 7) — the same silent-cap
// dishonesty this script logs elsewhere to avoid.
const MAX_PROBE_CLAIMS = 6
const N_PROBE_CLAIMS = Math.min(a.probeFacts?.length ?? 0, MAX_PROBE_CLAIMS)
const N_PROBE_AGENTS = N_PROBE_CLAIMS ? 1 : 0   // one agent verifies every claim
const projected = N_PROBE_AGENTS + MAX_ROUNDS * (1 + LENSES.length + REFUTE_CAP) + 1
log(`ceiling ${N_PROBE_AGENTS} probe agent (${N_PROBE_CLAIMS} claims) + ${MAX_ROUNDS} rounds x (1 architect + ${LENSES.length} lenses + up to ${REFUTE_CAP} refuters) + 1 question check = up to ${projected} agents`)
log(`altitude rule: ${ALTITUDE ? 'ON — binding/illustrative severity rebinding' : 'OFF — legacy behavior (control)'}`)
// Report the tiering rather than applying it silently — a downgraded stage that
// nobody was told about reads as "the whole loop ran at full strength".
const downgraded = ['probe (sonnet/low)', ...LENSES.filter((l) => l.model).map((l) => `${l.key} (${l.model})`)]
log(`model tiers: ${downgraded.join(', ')} — architect, remaining lenses, refuters and question-check inherit the session model`)
if ((a.probeFacts?.length ?? 0) > MAX_PROBE_CLAIMS) {
  log(`DROPPED ${a.probeFacts.length - MAX_PROBE_CLAIMS} probe claim(s) over the cap of ${MAX_PROBE_CLAIMS} — they go UNVERIFIED`)
}

// Budget-aware termination. Rate limits are real — agents have died mid-task
// against per-model and weekly limits. The countermeasure is stopping cleanly at
// a round boundary with a written design, not pre-emptively shrinking the work.
// Reserve enough for one more round plus the question check.
const PER_ROUND_EST = (1 + LENSES.length + REFUTE_CAP) * 12_000
const budgetExhausted = () =>
  budget.total !== null && budget.remaining() < PER_ROUND_EST
if (budget.total !== null) {
  log(`budget: ${Math.round(budget.remaining() / 1000)}k remaining, ~${Math.round(PER_ROUND_EST / 1000)}k reserved per round`)
}
let stoppedOnBudget = false

// Optional pre-flight: verify load-bearing facts BEFORE designing against them.
// A reviewer reading prose cannot discover that a column is 100% NULL. An agent
// that runs one query can.
let probeReport = ''
if (a.probeFacts?.length) {
  phase('Draft')
  // ONE agent verifies every claim, not one per claim.
  // Measured on the first live run: 3 probe agents cost 114k tokens (34% of the
  // whole run) to execute three one-line SQL queries — ~38k each, almost all of
  // it fixed context setup rather than work. Probes are independent one-liners
  // against the same repo: they need neither a clean context per claim nor
  // parallel latency, so the fan-out bought nothing and cost a third of the run.
  const claims = a.probeFacts.slice(0, N_PROBE_CLAIMS)
  const probeOut = await agent(
    `${ASK_BLOCK}

Verify each factual claim below against the actual repo/database. RUN A REAL COMMAND for each one.
Do not design anything. Do not read more of the codebase than each check needs.

${claims.map((c, i) => `CLAIM ${i + 1}: ${c}`).join('\n')}

For EACH claim return exactly four lines:
  CLAIM <n>: <restated>
  VERDICT: MEASURED | FALSE | UNVERIFIABLE
  COMMAND: <the exact command you ran>
  OUTPUT:  <its actual output — not a description of it>
If FALSE, add one line: TRUTH: <what is actually the case>.
Be terse. No preamble, no summary, no recommendations.`,
    { label: `probe:${claims.length}-claims`, phase: 'Draft', model: 'sonnet', effort: 'low' }
  )
  if (probeOut) {
    probeReport = `
=== PRE-FLIGHT PROBES (MEASURED this session — treat as ground truth) ===
${probeOut}
=== END PROBES ===
`
    log(`probed ${claims.length} load-bearing facts in 1 agent`)
  } else {
    log(`WARNING: probe agent returned nothing — ${claims.length} claim(s) went UNVERIFIED into the design`)
  }
}

let design = null
let round = 0
let dry = 0
let lastDryRound = 0
let ceilingHit = false
let narrowing = null
const seen = new Set()
const surviving = []      // findings a skeptic tried to kill and could not
const unverifiedOut = [] // blocking findings over refuteCap — nobody checked these
const refutedOut = []     // findings a skeptic killed
const advisory = []       // NITPICKs, never refuted, never blocking

while (round < MAX_ROUNDS) {
  if (round > 0 && budgetExhausted()) {
    stoppedOnBudget = true
    log(`STOPPED ON BUDGET after round ${round}: ~${Math.round(budget.remaining() / 1000)}k left, under the ~${Math.round(PER_ROUND_EST / 1000)}k a round needs. ${surviving.length} vetted + ${unverifiedOut.length} unverified finding(s) live.`)
    break
  }
  round++

  // ---- Draft / revise -----------------------------------------------------
  phase('Draft')
  const brief = round === 1
    ? `${ASK_BLOCK}${probeReport}${ALTITUDE_RULE}
Produce a first-pass design per your mandate. Return the complete document.

SEED:
${a.seed}`
    : `${ASK_BLOCK}${probeReport}${ALTITUDE_RULE}
Revise the design below. For EVERY finding listed, do exactly one of: (a) incorporate the fix and
describe how, (b) reject it with a one-line reason, or (c) mark it an open question. NO SILENT DROPS —
a finding you do not explicitly address is a bug in your revision.

Begin with a "§0 Change log" section enumerating every finding and your disposition.
Return the complete revised document, not a diff.

FINDINGS THAT SURVIVED ADVERSARIAL REFUTATION (a skeptic tried to kill these and failed — take them seriously):
${surviving.map((f, i) => `${i + 1}. [${f.tag}] ${f.claim} — ${f.reason}${f.evidence ? ` (${f.evidence})` : ''}`).join('\n') || '(none)'}

UNVERIFIED FINDINGS (over the refutation budget — NOBODY checked these; weigh them accordingly and say so in your change log):
${unverifiedOut.map((f, i) => `${i + 1}. [${f.tag}] ${f.claim} — ${f.reason}${f.evidence ? ` (${f.evidence})` : ''}`).join('\n') || '(none)'}

ADVISORY, non-blocking (address or ignore, your call):
${advisory.map((f) => `- [${f.tag}] ${f.claim}`).join('\n') || '(none)'}

CURRENT DESIGN:
${design}`

  design = await agent(brief, {
    label: round === 1 ? 'architect:draft' : `architect:revise-r${round}`,
    phase: 'Draft',
    agentType: 'architect-agent',
  })
  if (!design) { log(`round ${round}: architect returned nothing — stopping`); break }

  // ---- Review: diverse lenses in parallel --------------------------------
  // A barrier is correct here: we dedup across all lenses before spending
  // refuters, and the round is sequentially dependent by definition.
  phase('Review')
  const sycophancyWarning = round > 1
    ? `
This is round ${round}. Second-and-later critiques in iterative loops drift toward agreement. RESIST.
If the revision is genuinely tight, say so in one sentence and return zero findings — do NOT invent
issues to appear useful. If real holes remain, name them with round-1 bluntness. Do not soften a tag
to keep the peace. Flag only NEW issues the revision introduced, OR findings the architect silently
dropped. Do NOT re-raise anything the architect explicitly rejected with a reasoned basis.`
    : ''

  const reviews = await parallel(
    LENSES.map((lens) => () =>
      agent(
        `${ASK_BLOCK}${probeReport}
You are a hostile reviewer with ONE lens. Stay in your lane — other reviewers cover other angles.

${lens.prompt}
${SEVERITY_REBIND}${sycophancyWarning}

READING BUDGET. Open the files the design names, plus whatever a specific claim you are testing
requires. Do NOT survey the repo for background you were not asked for, and do not re-verify a claim
already MEASURED in the pre-flight probes above — those are ground truth. Prefer one targeted grep or
query over reading a file end to end.

OUTPUT DISCIPLINE. Return findings only. No preamble, no restatement of the design, no summary of what
you read, no closing assessment. A finding you cannot cite is not a finding — drop it rather than
padding the list.

Set narrows_scope=true on any finding whose fix would NARROW or REDIRECT what the ask asked for, even
if the finding is methodologically correct. That flag parks the finding for the user (park trigger 6,
agents/scope-arbiter.md); the decision is not yours to make.

DESIGN UNDER REVIEW:
${design}`,
        {
          label: `review:${lens.key}-r${round}`,
          phase: 'Review',
          agentType: 'researcher-agent',
          schema: FINDINGS_SCHEMA,
          effort: 'high',
          // Per-lens tier; omitted -> inherits the session model. See the tiering
          // note above DEFAULT_LENSES for why only repo-fidelity is downgraded.
          ...(lens.model ? { model: lens.model } : {}),
        }
      )
    )
  )

  const all = reviews.filter(Boolean).flatMap((r) => r.findings || [])

  // Dedup against `seen` — NOT against `surviving`. Deduping against surviving
  // makes refuted findings reappear every round and the loop never converges.
  const fresh = all.filter((f) => {
    const k = keyOf(f)
    if (seen.has(k)) return false
    seen.add(k)
    return true
  })

  const freshBlocking = fresh.filter((f) => BLOCKING.has(f.tag))
  advisory.push(...fresh.filter((f) => !BLOCKING.has(f.tag)))

  // Gate: a narrowing finding is a park — trigger 6 in agents/scope-arbiter.md.
  const narrowers = fresh.filter((f) => f.narrows_scope)
  if (narrowers.length) {
    narrowing = narrowers
    log(`round ${round}: ${narrowers.length} finding(s) would NARROW the ask — exiting for user ratification`)
    break
  }

  log(`round ${round}: ${all.length} raised, ${fresh.length} new (${freshBlocking.length} blocking)`)

  if (freshBlocking.length === 0) {
    dry++
    lastDryRound = round
    if (dry >= DRY_ROUNDS) { log(`converged: ${dry} consecutive round(s) with no new blocking findings`); break }
    continue
  }
  dry = 0

  // ---- Refute: one skeptic per blocking finding --------------------------
  // Targets self-preferential bias, and the known failure mode of reviewers
  // citing evidence that does not exist.
  phase('Refute')
  const ranked = freshBlocking.sort(
    (x, y) => (x.tag === 'BLOCKER' ? 0 : 1) - (y.tag === 'BLOCKER' ? 0 : 1)
  )
  const toRefute = ranked.slice(0, REFUTE_CAP)
  const unrefuted = ranked.slice(REFUTE_CAP)
  if (unrefuted.length) {
    log(`NOT REFUTED (over refuteCap=${REFUTE_CAP}): ${unrefuted.length} finding(s) — reported as UNVERIFIED, not as surviving`)
  }

  const verdicts = await parallel(
    toRefute.map((f, i) => () =>
      agent(
        `${ASK_BLOCK}
Try to REFUTE this review finding. Default to refuted=true if you cannot substantiate it.

FINDING: [${f.tag}] ${f.claim}
REVIEWER'S REASON: ${f.reason}
REVIEWER'S CITED EVIDENCE: ${f.evidence || '(none given)'}

Check three things:
1. Does the cited evidence EXIST and say what the reviewer claims? Reviewers here have cited
   file:line references and spec items that do not exist. An uncitable finding is refuted.
2. Does the failure actually reproduce against the real code, or only in the reviewer's reading?
3. Did the design already address it somewhere the reviewer missed?

Read the code. refuted=true means the finding does not hold up.

DESIGN:
${design}`,
        { label: `refute:${f.tag}-${i}-r${round}`, phase: 'Refute', schema: REFUTE_SCHEMA, effort: 'high' }
      ).then((v) => ({ finding: f, verdict: v }))
    )
  )

  for (const r of verdicts.filter(Boolean)) {
    if (r.verdict?.refuted) refutedOut.push({ ...r.finding, refutedBecause: r.verdict.reason })
    else surviving.push({ ...r.finding, _round: round })
  }

  // Findings over the refuteCap are NOT survivors — nothing checked them.
  // Keeping them in `surviving` conflated "a skeptic tried to kill this and
  // failed" with "nobody looked", which is the confusion refutation exists to
  // remove. Measured: refuteCap=1 against 10 blocking findings put 9 unchecked
  // items into `surviving`, where a reader would assume they had been vetted.
  unverifiedOut.push(...unrefuted)

  log(`round ${round}: ${surviving.length} refuted-and-survived, ${unverifiedOut.length} unverified (over cap), ${refutedOut.length} killed`)

  if (round === MAX_ROUNDS) {
    ceilingHit = true
    log(`HARD CEILING at ${MAX_ROUNDS} rounds — ${surviving.length} vetted blocker(s) + ${unverifiedOut.length} unverified: design is NOT ready to implement`)
  }
}

// ---- Question check: did the loop mutate the question? --------------------
phase('Question check')
const questionCheck = design
  ? await agent(
      `${ASK_BLOCK}
Rounds optimize the artifact they are handed. Nothing else in this loop re-checks that the artifact
still answers the ORIGINAL ask. That is your only job.

Re-read the frozen context above, then the design. Report:
- answers_ask: does every headline deliverable and test still trace to the ask?
- drifted: any headline item that does NOT trace to it.
- became_the_question: any reviewer control or methodological concern that got promoted from a GATE
  into the organizing question of the design.

DESIGN:
${design}`,
      { label: 'question-check', phase: 'Question check', schema: QUESTION_SCHEMA, effort: 'high' }
    )
  : null

// Only findings a skeptic TRIED to kill and could not are blocking. Findings over
// refuteCap were examined by nobody (see `unverifiedOut` above) — stopping a build on
// an unexamined objection is strictly worse than building and disclosing it. This also
// latched: both arrays are append-only, so one unchecked round-1 finding pinned
// status=BLOCKED for the entire run (a later architect fix could not clear it) and
// `jobs/from-design.md` then refused the handoff outright. Unverified findings are now
// REPORTED — they are still returned below as `unverified` — but do not block.
// (Softened 2026-07-31 rules audit.)
// A survived finding the architect then FIXED must not latch the run BLOCKED.
// The lenses are explicitly instructed to re-raise anything the architect
// silently dropped, so a full review round with zero fresh blocking findings is
// affirmative evidence that earlier fixes stood. A surviving finding is OPEN
// only if no dry round examined the revision that addressed it — i.e. it was
// recorded after the last dry round. Same latch shape as the unverifiedOut fix
// above (2026-07-31), missed for `surviving` then; MEASURED 2026-08-01: a
// control-arm run fixed its one vetted blocker, logged 'converged', and still
// returned status=BLOCKED from this line.
const openSurviving = surviving.filter((f) => (f._round ?? 0) > lastDryRound)
const resolvedByRevision = surviving.filter((f) => (f._round ?? 0) <= lastDryRound)
const blocked = openSurviving.length > 0 || narrowing !== null

return {
  design,
  rounds: round,
  status: narrowing ? 'NEEDS_USER_RATIFICATION' : blocked ? 'BLOCKED' : 'CONVERGED',
  readyToImplement: !blocked && questionCheck?.answers_ask !== false,
  narrowing,
  surviving: openSurviving,
  resolvedByRevision,
  unverified: unverifiedOut,
  refuted: refutedOut,
  advisory,
  questionCheck,
  ceilingHit,
  stoppedOnBudget,
  agentsProjected: projected,
}
