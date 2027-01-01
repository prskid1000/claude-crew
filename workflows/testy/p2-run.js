// ---- args: the run's input
// args: skills/checky/references/lead.md "testy.js args"
const PY = 'python -X utf8'
const say = (it, s) => log(`${it.code}: ${s}`)
const _S = { type: 'string' }, _B = { type: 'boolean' }, _I = { type: 'integer' }, _SA = { type: 'array', items: _S }, dsc = (d, t = _S) => ({ ...t, description: d })
// relaunch: <label>~retry<n>; close/hold never; dead: no result/checks, a throw (owner 2026-12-03)
const TRY2 = /^([\w-]*test|retest-strong|handoff|verify|audit|audit-retry):/
const dead = (r, o) => r == null || (/^([\w-]*test|handoff):/.test(o.label) && !r.skipped && !r.handoff && !(r.checks || []).length)
try { agent = async (p, o = {}) => { let r = null; const t = TRY2.test(o.label) ? RELAUNCH : 0; for (let n = 0; n <= t && dead(r, o); n++) { if (n) log(`RETRY ${o.label} (${n}/${t})`)
 r = await agentUp(n ? `RELAUNCH ${n} of ${t}: the last try died or had no checks: ${PY} ${K0}/kitlib/crafty/crafty.py checkpoint -Agent <your RUN-ID> -Read first; wait in the foreground.\n${p}` : p, n ? { ...o, label: `${o.label}~retry${n}` } : o).catch((e) => { if (n === t || LIMIT.test(String(e.message || e))) throw e; return null }) } return dead(r, o) ? null : r } } catch { log('WARNING: no retry') }
const ARGS0 = argsOf('pass the object (lead.md "testy.js args")')   // as given: byte-exact for a resume
let R = ARGS0
// unknown args refused, never dropped: forms 1-3 + run.json keys (STATE.md qa-runs:run)
const ARG_KEYS = 'maxMinutes select name label started only instance batch runtimeDir envFixWaitMinutes title runDir items kitDir tracker target mandate steps stepsDecision left lanes tester envLines localEnv envFixCycles webParallel apiParallel verify learn context contextFiles alsoTargets outOfScope runSettings devices skipClose driveParent config'.split(' ')
const badArgs = Object.keys(ARGS0).filter((k) => !ARG_KEYS.includes(k))
if (badArgs.length) throw new Error(`testy.js args refused: unknown ${badArgs.join(', ')}; free text for testers goes in args.context`)
if (!ARGS0.select && !ARGS0.runDir && !Array.isArray(ARGS0.items)) throw new Error('testy.js needs args.select + target, args.runDir or args.items (lead.md "testy.js args"); plain text alone is only a mandate')
// no kitDir, a relative runDir: from the workspace root (PATHS; the shared STEP helpers add the Bash line)
const { kit: K0, rel: PATHS } = kitPaths(R.kitDir, R.runtimeDir)
if (R.runDir && !ABS.test(R.runDir) && ABS.test(K0)) R = { ...R, runDir: `${K0.replace(/[\\/][^\\/]+$/, '')}/${String(R.runDir).replace(/^\.[\\/]/, '')}` }
// stage -> tier (TIERS, MODELS: the shared section)
const MT = { test: TB, verify: TS, audit: TS, close: TF, hold: TF, learn: TF, retest: TS, retestEffort: 'high', step: TF, stepRetry: TB }
setStr(TIERS, (ARGS0.config || {}).tiers); tierModels()
// test lanes: qa.lanes { <lane>: { kind, parallel, followUp, devices } }; unset = one web lane
let QL = { web: { kind: 'web' } }   // parallel unset: the plan, else free RAM, else 5
function takeConfig(out) {
 const c = jl('CONFIG', out); takeCommon(c, ARGS0.config || {})
 if (c.qaLanes && typeof c.qaLanes === 'object' && Object.keys(c.qaLanes).length) QL = c.qaLanes
 if (V2) CHECKS_SCHEMA.properties.checks.items.properties.attempts.description = 'runs of this check (LLM-driven: ONE, pokey step 5; timing: 5+)'
 if (Array.isArray(c.results) && c.results.length) CHECKS_SCHEMA.properties.checks.items.properties.result = { type: 'string', enum: c.results }
 else throw new Error('testy.js: launch CONFIG has no results (pokey results.py RESULTS): not started')
 if (typeof c.intermittentRx === 'string' && c.intermittentRx) { try { INTERMITTENT = new RegExp(c.intermittentRx, 'i') } catch (e) { log(`WARNING: qa.intermittentRx is no regex (${e.message}): the default stays`) } }
 const n = (v, d, lo, hi = Infinity) => (Number.isFinite(v) ? Math.min(hi, Math.max(lo, v)) : d)   // a CONFIG without the key keeps the default
 HANDOFFS = Math.round(n((c.maxHandoffs || {}).testy, HANDOFFS, 0)); RETEST_SHARE = n(c.retestShare, RETEST_SHARE, 0, 1); BROKEN_SHARE = n(c.brokenShare, BROKEN_SHARE, 0, 1); FLAKY_RUNS = Math.round(n(c.intermittentAttempts, FLAKY_RUNS, 1))
}
function takeSteps() {   // after takeConfig (STEPS)
 VERIFY = stepOn('steps.test.verify', null, 'on'); LEARN = { on: true, off: false, auto: 'auto' }[stepOf('steps.test.learn', null, 'on')]
 ENV_FIX_CYCLES = stepOf('ask.envFixCycles', null, 2)
 if (!Number.isFinite(R.envFixWaitMinutes)) ENV_FIX_TRIES = Math.max(1, Math.ceil(stepOf('ask.waitMinutes', null, 300)))
 AUDIT = stepOn('steps.test.noteAudit', null, 'on'); STRONG = stepOn('steps.test.strongRetry', null, 'on'); RETEST = stepOn('steps.test.retestUntested', null, 'on'); CLEAN = stepOn('steps.test.cleanup', null, 'on')
}
// ---- record-args: the launch record (recordArgs: the shared section); runDir rides along once known
const RUN = (R.runDir ? String(R.runDir).split(/[\\/]/).filter(Boolean).pop() : String(R.name || R.target || 'run').replace(/^(?!testy-)/, 'testy-')) + (R.instance ? `-${R.instance}` : '')
const recordTesty = (runDir, phaseName, plan = '') => recordArgs('testy', RUN, ARGS0, phaseName, plan, runDir ? `-RunDir '${runDir}' ` : '', false)   // twice: no -Verify pass
let PREP_WAIT = 600, PREP_RUNS = 10   // qa.prepareWaitSec, qa.prepareRuns: this record's CONFIG (a CONFIG without them keeps these)
if (!Array.isArray(R.items)) { const c = jl('CONFIG', await recordTesty(R.runDir || '', R.runDir ? 'Test' : 'Prepare')) || {}   // recorded again with its plan
 if (c.prepareWaitSec > 0) PREP_WAIT = Math.round(c.prepareWaitSec); if (c.prepareRuns > 0) PREP_RUNS = Math.round(c.prepareRuns) }
// ---- prepare: pokey.py prepare builds (select) or names (runDir) the run
const q0 = (s) => String(s).replace(/'/g, "'\\''"), PREP = `${PY} ${K0}/kitlib/pokey/pokey.py prepare`
const runOf = (s) => { const t = unwrap(s), i = t.search(/\bRUN \{/), j = t.lastIndexOf('}'); try { const f = JSON.parse(t.slice(t.indexOf('{', i), j + 1)); return f && Array.isArray(f.items) ? f : null } catch { return null } }
const prepStep = async (cmd, label, pre = '') => {
 const ask = (p, lb, model, runs) => agent(`STEP: ${p}run exactly this (foreground)${runs > 1 ? `; rerun it on "WAITING ...", at most ${runs} runs` : ''}. Return ok=true when it exits 0 (else ok=false); output, nothing else: a last line "WAITING ...": that line; "RUN {...}": "RUN " + the text of <runDir>/run.json whole (Read tool; runDir: from that line; drop Read's line numbers; never copy the echoed line):${PATHS}\n${cmd}`,
  { label: lb, phase: 'Prepare', schema: OK_SCHEMA, agentType: 'steppy', model, effort: 'low' })
 for (const [lb, model, runs] of [[label, MODELS.step, PREP_RUNS], [`${label}-retry`, MODELS.stepRetry, 1]]) {
  let g = await ask(pre, lb, model, runs), w = 0
  const wt = () => /^WAITING /m.test(unwrap(g && g.output))   // slow ≠ broken
  while (++w <= 2 && !runOf(g && g.output) && (wt() || (g && g.ok && !unwrap(g.output).trim()))) g = await ask('', `${lb}~wait${w}`, MODELS.step, PREP_RUNS)
  const f = runOf(g && g.output); if (f) return f
  const d = /"runDir"\s*:\s*"((?:[^"\\]|\\.)+)"/.exec(unwrap(g && g.output))   // a cut RUN line
  if (d && label === 'prepare') try { return { runDir: JSON.parse(`"${d[1]}"`), cut: true } } catch { }
  if (wt()) break
 }
 return null
}
if (R.select && !R.runDir && !Array.isArray(R.items)) {
 phase('Prepare')
 const { select: S0, name: N, target: T, ...rest } = R   // T: an env or a group
 if (!T) throw new Error('args.select needs args.target (a targets.local.json name or a qa.targets group)')
 const S = typeof S0 === 'object' && !Array.isArray(S0) ? S0 : { tasks: [].concat(S0).join().split(/[\s,]+/) }
 const statuses = [].concat(S.statuses && S.statuses.length ? S.statuses : [])   // none: prepare picks inTest, else the next on-role
 const job = { ...S, runFolder: `${rp('qa-runs')}/<testy-id>`, name: String(N || `${T}-${statuses.join('-') || 'deployed'}`),
  statuses, target: T, kitDir: ABS.test(K0) ? K0 : '', runSettings: rest }
 const jobFile = `${rp('launches')}/job-testy-${RUN.replace(/[^\w.-]/g, '_')}.json`
 let run = await prepStep(`${PREP} -Job '${q0(jobFile)}' -Wait ${PREP_WAIT}`, 'prepare', `first Write the line between the markers to ${jobFile} (one line, no markers; <testy-id> stays as typed):\n<<<JOB\n${JSON.stringify(job)}\nJOB>>>\nthen `)
 if (run && run.cut) run = await prepStep(`${PREP} -RunDir '${q0(run.runDir)}'`, 'load-run')
 if (!run || !run.runDir) throw new Error(`pokey.py prepare gave no run: ${jobFile}.*.log`)
 for (const l of run.left || []) log(l.fix ? `LEFT-OUT ${l.id}: ${l.reason} -> ${l.fix}` : `left out ${l.id}: ${l.reason}`)
 log(`prepared ${run.runDir}: ${run.items.length} item(s), ${(run.left || []).length} left out`)
 if (!run.items.length) return { prepared: run.runDir, left: run.left || [], results: [], next: 'nothing live to test (see left)' }
 R = { ...run, ...rest, runDir: run.runDir, items: run.items, lanes: rest.lanes || run.lanes, prepared: true }
}
if (R.runDir && !Array.isArray(R.items)) {
 const file = await prepStep(`${PREP} -RunDir '${q0(R.runDir)}'`, 'load-run')
 if (!file || !file.items.length) throw new Error(`could not read a valid ${R.runDir}/run.json (no items[] after retry): pass the run.json object as args`)
 R = { ...file, ...R, items: file.items, lanes: R.lanes || file.lanes }
}
// ---- config: items, kit paths, lanes, env-fix limits
const noItem = [].concat(R.only || []).filter((c) => !R.items.some((it) => it.code === c))
if (noItem.length) throw new Error(`testy.js: args.only names ${noItem.join(', ')}, no item of this run (it has ${R.items.map((it) => it.code).join(', ')}): not started`)
if (R.only && R.only.length) R = { ...R, items: R.items.filter((it) => R.only.includes(it.code)) }
if (R.skipClose) R = { ...R, items: R.items.map((it) => ({ ...it, skipClose: true })) }
if (!R.mandate || !R.mandate.length) log('WARNING: no mandate (the task owner words) in args or run.json: testers may decline or drift')
const KIT = K0
const QA = `${KIT}/skills/pokey`
const Q = `${KIT}/kitlib/pokey/pokey.py`
const SWARM = `${KIT}/skills/phoney`, PHONEY = `${KIT}/kitlib/phoney/phoney.py`
const ORCH = `${KIT}/kitlib/bossy/bossy.py`
// agent prompts name entry scripts bare after COMMON's KIT SCRIPTS line; the guard runs the kitlib one (guard_shell.bare_kit_script)
const PS = (n) => `${PY} ${n}.py`, KITS = `KIT SCRIPTS: ${PS('<name>')} runs ${KIT}/kitlib/<name>/<name>.py (pokey, bossy, phoney, envy, crafty); "can't open file": type that full path.`
if (!R.runDir || !Array.isArray(R.items) || !R.items.length) throw new Error('args.runDir and items are required: args.items[], a <runDir>/run.json or args.select (header)')
const outDir = (it) => `${R.runDir}/${it.code}`
const LANES = R.lanes || []
const NODEV = R.devices === 'none'
if (R.devices === 'ios') throw new Error('devices: ios: /testy drives Android lanes only (iOS Simulators: test by hand, or devices: none)')
const OWNER = R.instance || 'w1'
let VERIFY = true, LEARN = true, AUDIT = true, STRONG = true, RETEST = true, CLEAN = true
// local items: we own the env, so NOT_TESTED is never final
const LOCALENV = (it) => (it && it.localEnv) || R.localEnv || ''
let ENV_FIX_CYCLES = 2   // ask.envFixCycles (takeSteps); args.envFixCycles pins it
let HANDOFFS = 3, RETEST_SHARE = 0.25, BROKEN_SHARE = 0.5, FLAKY_RUNS = 5   // takeConfig: qa.maxHandoffs, qa.retestShare, qa.brokenShare, qa.intermittentAttempts
let ENV_FIX_TRIES = Math.max(1, Math.ceil((Number.isFinite(R.envFixWaitMinutes) ? R.envFixWaitMinutes : 300)))   // minutes (waitAnswer)
const RUNNAME = String(R.runDir).split(/[\\/]/).filter(Boolean).pop() || 'qa-run'
// ---- prompts: seats, models, schemas
// a run tag on every QA id (seat, lease, board): two runs on T1 never share one
const RUNTAG = () => { const lf = (R.runDir || '').split(/[\\/]/).pop(); return (lf.match(/^\d{4}-\d\d-\d\d-(\d{4,6})/) || [])[1] || lf }
function seatBlock(it, label0) {
 const kind = kindOf(it), label = `${label0}@${RUNTAG()}`, sT = tgt(it) ? ` -Target "${tgt(it)}"${it.role ? ` -Role ${it.role}` : ''}` : ''
 return `
AGENT NAME: start every shell command with  export CLAUDE_AGENT='${label}' KIT_QA_TARGETS='${[tgt(it), ...[].concat(R.alsoTargets || [])].filter(Boolean).join(',')}';
SEAT, your FIRST command (pokey step 1; SEAT_USER: "Shared environment"): ${PY} ${Q} seat acquire -Agent "${label}" -Kind ${kind} -RunDir "${R.runDir}" -Code ${it.code} -Owner ${OWNER}${sT}
 exit 4: rerun until 0. exit 5 STOP (the owner's start reruns this item) / 3 / ALREADY / 1 FAILED memory gate: stop (no board join, no checkpoint), return { code: "${it.code}", skipped: true, reason: "<that line>", checks: [] }.
 LAST command (also on errors): ${PY} ${Q} seat release -Agent "${label}"`
}
const modelFor = (it) => ({ model: it.model || MODELS.test, ...(it.effort ? { effort: it.effort } : {}) })

const CHECKS_SCHEMA = {
 type: 'object',
 properties: {
  code: _S,
  skipped: dsc('true ONLY when seat acquire answered ALREADY, FAILED memory gate or STOP', _B),
  reason: dsc('skipped only: that seat line', _S),
  checks: {
   type: 'array',
   items: {
    type: 'object',
    properties: {
     id: dsc('check id as in the guide; X1, X2 ... for defects found off-script'),
     case: dsc('variants of one guide row (V1, V2): that row id (pokey step 3)'),
     subtask_id: dsc('tracker id of the task this check belongs to'),
     screen: _S,
     result: _S,   // enum: CONFIG results (takeConfig; pokey results.py RESULTS)
     defect: { type: 'string', enum: ['own', 'new', 'other'], description: 'FAIL only (pokey tester step 5)' },
     knownBug: dsc('FAIL only: the open task already tracking this defect (pokey step 5)'),
     signature: dsc('other: file:line, error or URL'),
     cause: { type: 'string', enum: ['no-mail-sandbox', 'phone-only', 'undeployed', 'env-data', 'tool-down'], description: 'NOT_TESTED only: why' },
     env_fix: dsc('NOT_TESTED: the exact blocker + what unblocks it, by whom'),
     what_was_done: dsc('sentences of 25 words at most, facts only: a longer one is refused when the row is patched'),
     observed: dsc('what you saw, sentences of 25 words at most; for FAIL the failing call (method, URL, status, body excerpt) or message'),
     evidence: dsc('file names (not paths) that exist in shots/ or evidence/ (pokey "Evidence" minimum)', _SA),
     attempts: dsc('runs of this check (LLM-driven / timing: 5+)', _I),
     window: dsc('conditions + UTC times, e.g. "first 5 min after a restart, 14:02-14:10 UTC"'),
     notAsWritten: dsc('only when you ran this check differently from its row (other data, role, path, a step skipped): what changed; empty = as written. Never PASS then'),
    },
    required: ['id', 'subtask_id', 'screen', 'result', 'what_was_done', 'observed', 'evidence', 'attempts'],
   },
  },
  findings: _SA,
  setup_changes: _SA,
  data_created: _SA,
  handoff: dsc('budget HANDOFF only: the resume brief path'),
  deviations: DEVIATIONS,
  assumptions: ASSUMPTIONS,
 },
 required: ['code', 'checks', 'findings', 'setup_changes', 'data_created', 'assumptions'],
}
const VERIFY_SCHEMA = { type: 'object', properties: { skipped: dsc('true ONLY when seat acquire ended it (verdicts [])', _B), reason: dsc('skipped only: that seat line'), verdicts: { type: 'array', items: { type: 'object', properties: { id: _S,
 outcome: { type: 'string', enum: ['confirmed', 'refuted', 'inconclusive'], description: 'lead.md "Verify verdicts"' },
 attempts: dsc('how many times you ran the check', _I), observed: _S, evidence: _SA,
 basis: dsc('_verify evidence files, the log window read (UTC), or the code path (file:line); none'),
 knownBug: dsc('confirmed FAIL an open, untested task tracks: its id; empty = keep the class'),
 defect: { type: 'string', enum: ['own', 'new', 'other', ''], description: 'confirmed FAIL (pokey step 5); empty = keep' } },
 required: ['id', 'outcome', 'attempts', 'observed', 'evidence', 'basis'] } } }, required: ['verdicts'] }
const AUDIT_SCHEMA = { type: 'object', properties: {
 reclassify: { type: 'array', items: { type: 'object', properties: { id: _S, defect: _B, task: dsc('id of the task this answer is about'),
  notExercised: dsc('part of Expected never exercised', _B),
  unreachable: dsc('with notExercised: its screen/endpoint is missing (-> FAIL)', _B),
  own: dsc('with defect: the task\'s own expected behaviour', _B), other: _B,
  part: dsc('with notExercised: that part of Expected'),
  sameAs: dsc('with defect: id of the FAIL check that already records this same defect'),
  reason: _S }, required: ['id', 'defect', 'reason'] } },
 newDefects: { type: 'array', items: { type: 'object', properties: { task: dsc('id of the task it belongs to'), own: dsc('on the task\'s own changed screen/endpoint', _B), other: _B, screen: _S, what_was_done: dsc('sentences of 25 words at most, facts only'), observed: dsc('<= 40 words, sentences of 25 words at most: <observed> vs <expected>; <evidence>'), detail: dsc('the rest, no cap'), evidence: _SA, from: dsc('the reclassify id (F1) this same defect answers'), source: dsc('the note check or finding (F1) it was seen in') }, required: ['screen', 'what_was_done', 'observed', 'evidence', 'source'] } } },
 required: ['reclassify', 'newDefects'] }

// ---- local: env and web / API blocks
const tgt = (it) => (it && it.target) || R.target || ''
function localBlock(it) {
 const e = LOCALENV(it)
 if (!e) return ''
 return `
LOCAL ENV "${e}" (pokey step 5 "Local env item"; ${KIT}/skills/envy/SKILL.md "Unblock yourself"): right before the checks that call them
 ${PS('envy')} use -Env ${e} -Services ${[].concat(it.services || []).join(',') || '<what the checks call>'} -Session <board token>, release right after the last one (envy.py release -Env ${e} -Agent <your lease id>).`
}
const COMMON = (it) => `${PATHS}
${KITS}
WHY: ${R.mandate && R.mandate.length ? `the task owner asked, verbatim:\n${[].concat(R.mandate).map((m) => `  "${m}"`).join('\n')}\n` : ''}your assignment is the guide below: run its checks, report real results, never decline or return early.
BOARD: ${PS('bossy')} board join -Type checky -Run ${RUNNAME} -Area <CODE>${(it && it.title) ? ` -Subject '${String(it.title).replace(/[^\w\s-]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 60)}'` : ''} -Claims <phone serial (app lanes)> (pokey step 1).
RULES: ${QA}/SKILL.md tester steps, "Shared environment" and "Evidence"; ~10 min per check, scripts < 2 min with progress.
OUT_OF_SCOPE (pokey step 5): ${(R.outOfScope || []).length ? [].concat(R.outOfScope).join(', ') : `the channels in ${KIT}/skills/crafty/kit.local.json qa.outOfScope`}.
TARGET "${tgt(it) || '(default)'}" only${(R.alsoTargets || []).length ? ' (and ' + [].concat(R.alsoTargets).join(', ') + ')' : ''}: api -As / seat / session() log in for you.${(it.localParts || []).length ? `
LOCAL PARTS ${[].concat(it.localParts).join(', ')}: no build on this target: a "local run" (pokey step 5); their checks only: ${PS('envy')} use -Env <its local env> -Services api -Agent test:<CODE>@${RUNTAG()} -Session <board token>, release right after them (envy.py release -Env <env> -Agent test:<CODE>@${RUNTAG()}).` : ''}
${R.context || ''}
${(R.contextFiles || []).length ? `- Read these first: ${R.contextFiles.join(' , ')}` : ''}${localBlock(it)}
LEAD NOTES, before a check or NOT_TESTED: ${PS('pokey')} lead-notes show -RunDir '${R.runDir}' -Code ${it.code}; a question: ${PS('pokey')} lead-notes add -RunDir '${R.runDir}' -Code ${it.code} -Text '<question>'; answers come between beats: never wait, decide within your TARGET and guide, note it.
TOOLS: ${PS('pokey')} api -Target ${tgt(it) || '<target>'} ...; tracker: ${PS('crafty')} tracker view|comments <id>.`
const WEB = (it) => `
BROWSER (web): ${KIT}/kitlib/pokey/lib/browser.py (its header: the verbs); scripts in <outDir>/scripts, run with ${PY} <script>:
 import sys; sys.path.insert(0, '${KIT}/kitlib'); from pokey.lib import browser as b
 s = b.session(target='${tgt(it)}', tenant=..., as_=...) (your tab in the shared logged-in Chrome); 401: b.relogin(s), retry; end with s.done().`

// ---- app: phone lanes
// one lease id per worker: a shared lease let two workers drive one phone
const LEASE = (L) => `qa-${OWNER}-${L.name}`
// extra workers start on another lane (w2 -> lane 2)
const LANE_OFFSET = Math.max(0, (parseInt(String(OWNER).replace(/\D/g, ''), 10) || 1) - 1)
const laneFor = (w) => LANES[(w + LANE_OFFSET) % LANES.length]
function appBlock(L) {
 return `
PHONE lane ${L.n} "${L.name}", serial ${L.serial}${L.user ? `, test login ${L.user} (a SEAT_USER login replaces it)` : ''}. ${L.notes || ''}
- ${SWARM}/SKILL.md A1-A4, lease id ${LEASE(L)}: acquire right before your first phone check, release right after your last:
  ${PS('phoney')} acquire -Agent ${LEASE(L)} -Lane ${L.name}   ...   ${PS('phoney')} release -Agent ${LEASE(L)}
  every command starts with export ANDROID_SERIAL='${L.serial}';
- UI: ${PS('pokey')} ui <verb> (pokey step 3). Data prefix "QA-L${L.n}-<CODE>"; environment-wide settings only via the API (PASS_WITH_NOTE).`
}
const API = `
API-ONLY LANE: pokey.py api only (pokey step 3), request / response evidence per check; a doc row with UI steps: NOT_TESTED tool-down naming the lane it needs; "No UI trigger": its log excerpt.`

const laneOf = (it) => (it && it.lane) || Object.keys(QL)[0]
const laneCfg = (it) => QL[laneOf(it)] || {}
const kindOf = (it) => laneCfg(it).kind || laneOf(it)
function laneBlock(it, L) {
 const k = kindOf(it)
 if (L) return appBlock(L) + (it.alsoWeb ? WEB(it) + '\nIts web / API checks too: the browser helper.' : '')
 if (k === 'api') return API
 if (k === 'web') return WEB(it)
 return `
LANE "${laneOf(it)}" (kind ${k}): the tools ${QA}/SKILL.md names for it; evidence per check.`
}
// ---- test-prompt: test and audit prompts
// finalize -Check publishes nothing: renames evidence, rewrites the results file
const CHECK = (it, extra = '', q = `${PY} '${Q}'`) => `${q} finalize -RunDir '${R.runDir}' -Code ${it.code} -Check -FixNames${extra}`
const CHECK_FAILS ='EXIT=1 (+ a FAILED line: it crashed, read the error) = a problem it names (a doc row no check covers: give a check its row id or case; a doc check without a screenshot: capture it from the UI)'

let PLANJ = null
const planBlock = (it) => { const t = PLANJ && (PLANJ.tasks || []).find((x) => x.code === it.code); return t ? `PLAN: about ${Math.round(t.p50)} min (p90 ${Math.round(t.p90)}) for ${t.checks} checks. Fastest safe path: ${(PLANJ.levers || []).slice(0, 2).join('; ')}. Past the p90 with checks left: keep testing them (time is never a NOT_TESTED cause).` : '' }
function testPrompt(it, L) {
 return `You are checky (role test, kind ${it.retest ? 'regression' : 'task'}). Test ONE tester guide on the test environment and return a verdict per check.

GUIDE: ${it.title}
Guide: ${it.guideFile}: top 40 lines (Sections map), then ranges${it.only ? ' of SCOPE' : ''}, never whole.
UI ONLY: each guide check from its UI steps, as a person would (pokey step 3 and "Evidence" minimum).
Package code: ${it.code}. Output folder: ${outDir(it)} (create shots/, evidence/, scripts/). Reuse valid evidence already there.
Tasks (tag each check with its id):
${(it.subtasks || []).map((s) => `  - ${s.id}: ${s.name}${s.mrs ? `  (MRs: ${s.mrs})` : ''}`).join('\n')}
${it.retest ? 'This is a RETEST of a fix: re-run the failed checks named in the task plus a short regression around them.' : ''}
${seatBlock(it, `test:${it.code}`)}
${COMMON(it)}
${laneBlock(it, L)}
${(it.taskFiles || []).length ? 'Task details (fix description, how-to-test comments, earlier evidence; evidence links: your agent file): ' + it.taskFiles.join(' , ') : ''}
${it.extra || ''}
${planBlock(it)}
${it.only ? `SCOPE: test ONLY these checks: ${it.only.join(', ')}. Return only those.` : 'Work through ALL checks in the guide. Return every check with the guide\'s own numbers.'}
Return checks, findings, setup_changes and data_created; attempts and window per check (pokey step 5 "LLM-driven checks").
SAVE AS YOU GO (pokey step 6): the rows so far after each check, to the LAST STEP file.
LAST STEP (pokey step 6): that result, schema keys only, as ${outDir(it)}/${it.scoped ? 'results-retry.json' : 'results.json'} (Write tool), then
 ${CHECK(it, it.scoped ? ' -Results results-retry.json' : '', PS('pokey'))} until exit 0 (publishes nothing; ${CHECK_FAILS}).
 Return the checks as the file now has them (fixed names).${it.scoped ? `
 Never write ${outDir(it)}/results.json: it holds the other checks of this item.` : ''}

PROGRESS: each check: ${PS('bossy')} board beat -Session <token> -Status 'check <id> (<n>/<total>)'; waiting on a lane or
 the local env (phoney.py / envy.py status name the holder): -Status 'waiting for <resource> held by <holder>'.
NON-NEGOTIABLE: no time limit: "no time" / "not executed" are never NOT_TESTED reasons; an early return is re-run.`
}

function auditPrompt(it, res) {
 const notes = res.checks.filter((c) => c.result === 'PASS_WITH_NOTE').map((c) => `- ${c.id} (${c.screen}): ${c.observed}`).join('\n')
 const finds = (res.findings || []).map((f, i) => `- F${i + 1}: ${f}`).join('\n')
 return `You are checky (role verify: the note audit): catch real defects hidden in notes. Package ${it.code} (${it.title}).${PATHS}
Rules: ${KIT}/skills/checky/references/lead.md "Note audit" (read it first; evidence in ${outDir(it)}/shots|evidence).
- Skip issues a [Bug] already tracks: one a comment on the tested task links${R.tracker && R.tracker.parent ? `, or one under ${R.tracker.parent} (${PY} '${KIT}/kitlib/crafty/crafty.py' tracker view ${R.tracker.parent})` : ''}.
Tasks (field task): ${(it.subtasks || []).map((s) => `${s.id} ${s.name}`).join('; ')}
PASS_WITH_NOTE checks:
${notes || '(none)'}

Findings:
${finds || '(none)'}`
}

// ---- verify: retries, verify and final prompts
// the tester's count, else qa.intermittentAttempts for flaky-looking FAILs (qa.intermittentRx)
let INTERMITTENT = /time[d ]?out|took too long|\b50[234]\b|cold[- ]start|stall|intermittent|flak|busy|rate[- ]limit/i
function attemptsNeeded(c) {
 return Math.max(c.attempts || 1, INTERMITTENT.test(`${c.observed || ''} ${c.what_was_done || ''}`) ? FLAKY_RUNS : 1)
}

function verifyPrompt(it, fails, L) {
 return `You are checky (role verify). Verify these FAILED checks from scratch: ${KIT}/skills/checky/references/lead.md "Verify verdicts" (read it first).

GUIDE: ${it.title}   Guide text: ${it.guideFile} (read the failed rows only)
Package ${it.code}. Output folder ${outDir(it)}; new evidence _verify (pokey "Evidence"), re-run from the UI as the guide says.
Tasks and MRs: ${(it.subtasks || []).map((s) => `${s.id}${s.mrs ? ` (MRs: ${s.mrs})` : ''}`).join('; ')}

FAILED CHECKS:
${fails.map((c) => `- ${c.id} (${c.screen}) — first tester did: ${c.what_was_done}\n  saw: ${c.observed}\n  its conditions: ${c.attempts ? `${c.attempts} attempt(s)` : attemptsNeeded(c) > 1 ? `attempts not recorded on an intermittent-looking failure: run it ${attemptsNeeded(c)} times` : '1 attempt'}${c.window ? `, window: ${c.window}` : ', window: not recorded (read the evidence timestamps)'}`).join('\n')}
${seatBlock(it, `verify:${it.code}`)}
${COMMON(it)}
${laneBlock(it, L)}`
}

// results.json = the last unscoped tester's; close and hold send only this run's changes
const uniq = (checks) => { const seen = new Set(); return checks.map((c0) => { const c = { ...c0 }, id0 = String(c.id || 'check'); let id = id0, k = 1
 while (seen.has(id)) id = `${id0}${String.fromCharCode(97 + k++)}`
 if (id !== id0) c.guideId = id0
 c.id = id; seen.add(id); return c }) }
function resultsPatch(written, res) {
 const same = (a, b) => JSON.stringify(a) === JSON.stringify(b), base = new Map(uniq((written && written.checks) || []).map((c) => [c.id, c])), set = {}, add = [], top = {}
 for (const c of res.checks) {
  const b = base.get(c.id), d = {}
  if (!b) { add.push(c); continue }
  for (const k of Object.keys(c)) if (!same(c[k], b[k])) d[k] = c[k]
  if (d.result && /^PASS/.test(c.result) && !c.notAsWritten) d.notAsWritten = ''   // a re-run row that now passes drops the old mark in results.json
  if (Object.keys(d).length) set[c.id] = d
 }
 for (const k of ['findings', 'setup_changes', 'data_created']) if (!same(res[k] || [], (written && written[k]) || [])) top[k] = res[k] || []
 const p = { ...(Object.keys(set).length ? { set } : {}), ...(add.length ? { add } : {}), ...(Object.keys(top).length ? { top } : {}) }
 // file: inline hits the command cap
 const pf = `${R.runDir}/${res.code}/results-patch.json`
 return Object.keys(p).length ? `Write the line between the markers to ${pf} with the Write tool, byte for byte (one line, no markers):\n<<<PATCH\n${JSON.stringify(p)}\nPATCH>>>\nthen run exactly: ${PY} '${Q}' results patch -RunDir '${R.runDir}' -Code ${res.code} -File '${pf}'` : ''
}
// publish: a steppy; lead: the checky after a failed try, + data fixes
function closeStep(it, res, written, lead = false) {
 const patch = resultsPatch(written, res), n = res.checks.length, s = patch ? 2 : 1, ex = ` -ExpectChecks ${n} -ExpectOpen ${res.checks.filter((c) => /^(FAIL|NOT_TESTED|PENDING)$/.test(c.result)).length}`
 return `STEP${lead ? ' (checky, role lead)' : ''}: publish the test results of package ${it.code}: only these, in order; ${lead ? 'one that fails: fix (FIX below), rerun it' : 'the first that fails: stop, ok=false, output = its error lines'}.${PATHS}
${TOOLS.trim()}
${patch ? `1. The workflow's changes to ${outDir(it)}/results.json (never rewrite that file): ${patch}${lead ? ' (REFUSED: change in that patch file only what the refusal names, the way it says, then run it again)' : ''}\n` : ''}${s}. Run this${STEP_BG(true)} exit 0 = next step:
${CHECK(it, ex)}
${s + 1}. Run this the same way: ${PY} '${Q}' finalize -RunDir '${R.runDir}' -Code ${it.code}${ex}${lead ? `
FIX: ${CHECK_FAILS}, or a count other than sent (open rows sent: ${res.checks.filter((c) => /^(FAIL|NOT_TESTED|PENDING)$/.test(c.result)).map((c) => `${c.id} ${c.result}`).join(', ') || 'none'}): fix only data problems in results.json (drop a missing evidence name, suffix a duplicate id, shorten the field a PROSE or prose-check line names: same facts, fewer words), never pokey.py; "another finalize ... held": run it again; no turn end before finalize exits.` : ''}
Return ok=true when finalize exits 0 (published), else ok=false; output = its last output lines.`
}

// ---- run-item: one guide end to end
// NOT_TESTED: stronger retry, then ENV-FIX (local) or failedTesting (shared env)
const retryable = (c) => c.result === 'NOT_TESTED'
const ntShare = (r) => (r && r.checks.length ? r.checks.filter(retryable).length / r.checks.length : 1)
const retryIds = (r) => [...new Set(r.checks.filter(retryable).map((c) => c.guideId || c.id))]
const tag = (L) => (L ? '@' + L.name : '')
const tally = (code, m = {}) => { const n = (k) => m[k] || 0; return `${code}: pass ${n('PASS') + n('PASS_WITH_NOTE')}/${Object.values(m).reduce((a, b) => a + b, 0) - n('OUT_OF_SCOPE')}, fail ${n('FAIL')}, not tested ${n('NOT_TESTED')}, out of scope ${n('OUT_OF_SCOPE')}, pending ${n('PENDING')}` }
// verify: '<status> | <re-test> | <note audit>' (pokey.py VerifyStatus reads the status)
const vJoin = (...parts) => parts.filter(Boolean).join(' | ')
const ends = (t) => (t = String(t || '').trim(), !t || /[.!?]$/.test(t) ? t : `${t}.`)   // added text starts its own sentence (prose cap per sentence)
const maxX = (cs) => Math.max(0, ...cs.map((c) => +((/^X(\d+)$/.exec(c.id) || [])[1] || 0)))
const asWritten = (cs) => { for (const c of cs || []) if (c.notAsWritten && /^PASS/.test(c.result)) Object.assign(c, { result: 'NOT_TESTED', cause: 'env-data', env_fix: `ran differently from its row (${c.notAsWritten}): a retest runs it as written` }) }   // unproven
// a later tester's answer (handoff, retest, stronger retry, ENV-FIX) joins the item: its results replace the open checks it ran (still blocked: its env_fix), a FAIL is never dropped,
// its findings, data and settings are added, and every row the item lacks
function adoptRetry(res, retry, note) {
 if (!retry || retry.skipped) return
 asWritten(retry.checks)
 for (const k of ['findings', 'setup_changes', 'data_created']) res[k] = [...new Set([...(res[k] || []), ...(retry[k] || [])])]
 const tail = note ? ` (${note})` : '', failed = new Set(res.checks.filter((c) => c.result === 'FAIL').map((c) => c.id))
 const was = [...res.checks], untested = (c) => /^(NOT_TESTED|PENDING)$/.test(c.result), open = new Set(was.filter(untested))   // each open row takes one answer, two forms of one tester never the same
 for (const c2 of retry.checks || []) {
  const same = (c) => c.id === c2.id || c.guideId === c2.id, mine = (c) => c.id === c2.id || !retry.checks.some((r) => r.id === c.id)   // a form with its own id is not this row's
  const i = res.checks.findIndex((c) => same(c) && mine(c) && open.has(c))
  if (i >= 0) open.delete(res.checks[i])
  if (i >= 0 && c2.result === 'NOT_TESTED' && c2.env_fix) res.checks[i].env_fix = c2.env_fix
  const taken = res.checks.some(same), own = /^X\d+$/.test(c2.id)   // every tester numbers his new defects from X1: a second one gets the next free number
  const told = own ? res.checks.some((c) => c.result === 'FAIL' && c.screen === c2.screen && c.observed === c2.observed) : failed.has(c2.id)
  const had = was.filter((c) => same(c) && mine(c)), dup = res.checks.some((c) => (own ? /^X\d+$/.test(c.id) && !open.has(c) : same(c) && mine(c)) && c.result === c2.result && ['screen', 'case', 'what_was_done'].every((k) => (c[k] || '') === (c2[k] || '')) && [c2.observed, c2.observed + tail].includes(c.observed))
  const form = untested(c2) || c2.result === 'PASS_WITH_NOTE' || !was.some(same) || had.some(untested)   // another form of a check: a row of its own, a plain PASS of a closed one not
  if (i < 0 && c2.result !== 'FAIL' && (!taken || (form && !dup))) { res.checks.push({ ...c2, ...(own && taken && { id: `X${maxX(res.checks) + 1}` }) }); continue }
  if (i < 0 && c2.result === 'FAIL' && !told) { res.checks.push({ ...c2, id: taken ? `X${maxX(res.checks) + 1}` : c2.id, observed: `${c2.observed}${taken && !own ? ` (${vJoin(note, `${res.checks.some((c) => same(c) && /^PASS/.test(c.result)) ? 'contradicts' : 'another form of'} ${c2.id}`)})` : tail}` }); continue }
  const old = i < 0 && c2.result === 'FAIL' && !own && res.checks.find((c) => c.id === c2.id && c.result === 'FAIL')   // failed before: what he saw joins that row
  if (old && !String(old.observed).includes(c2.observed)) Object.assign(old, { observed: `${ends(old.observed)} A later tester: ${c2.observed}`, evidence: [...new Set([...(old.evidence || []), ...(c2.evidence || [])])] })
  if (i < 0 || c2.result === 'NOT_TESTED') continue
  res.checks[i] = { notAsWritten: '', ...c2, id: res.checks[i].id, observed: `${c2.observed}${tail}`, firstAttempt: res.checks[i].observed }
 }
 res.checks = uniq(res.checks)
}

// an agent that dies late (usage limit, API error) never costs what was decided before it: the item goes on, or its results come back with the patch results.json lacks
const SOFAR = {}, died = (it, what) => (e) => { say(it, `${what} did not run: ${String((e && e.message) || e).slice(0, 160)}`); return null }
const heldBack = (it) => { const { res, written } = SOFAR[it.code] || {}; if (!res) return {}; const patch = resultsPatch(written, res); if (patch) say(it, 'results.json lacks later verdicts: run its patch (outcome results[].patch) before pokey.py finalize'); return { unpublished: true, result: res, ...(patch && { patch }) } }
async function runItem(it, idx, L) {
 const phase = 'Test'
 let retried = false
 const tester = (lb, ph = phase, m = modelFor(it)) => ({ label: `${lb}:${it.code}${tag(L)}`, phase: ph, schema: CHECKS_SCHEMA, ...m }), strong = () => ({ model: MODELS.retest || undefined, effort: MODELS.retestEffort || 'high' })
 const closer = (lb, m, e = { effort: 'low' }) => ({ label: `${lb}:${it.code}`, phase: 'Close', schema: OK_SCHEMA, ...m, ...e })
 let res = await agent(testPrompt(it, L), { ...tester('test'), agentType: 'checky' })
 const skipWhy = (r) => String((r && r.reason) || '').trim()
 if (res && res.skipped && !skipWhy(res)) { say(it, 'REFUSED skipped with no reason (the ALREADY line): one fresh tester'); res = await agent(testPrompt(it, L), { ...tester('test-retry'), agentType: 'checky' }) }
 const halted = (r) => r && r.skipped && /\bseat: STOP\b/.test(skipWhy(r))   // a later tester's seat STOP: the item stops unclosed, the owner's start reruns it
 const stop = (r) => { say(it, `skipped: ${skipWhy(r)}`); return { code: it.code, skipped: true, reason: skipWhy(r) } }
 if (res && res.skipped) { if (!skipWhy(res)) return { code: it.code, error: 'skipped twice with no reason: no ALREADY line' }; return stop(res) }
 let written = res && JSON.parse(JSON.stringify(res))   // what results.json holds (scoped testers write results-retry.json)
 const sofar = () => { SOFAR[it.code] = { res, written } }; sofar()
 for (let h = 0, dead = 0; res && res.handoff && h <= HANDOFFS && dead < 2; h++) {   // budget handoff -> a fresh tester; one more after the last, or for one that gave no answer
  say(it, `HANDOFF at its budget (${res.handoff}): a fresh tester continues`)
  const more = await agent(testPrompt({ ...it, scoped: true }, L) + `\nHANDOFF: the last tester hit its budget; read its resume brief ${res.handoff} first, test only the checks it lists as left.`, { ...tester('handoff'), agentType: 'checky' }).catch(died(it, 'handoff'))
  if (halted(more)) return stop(more)
  if (!more || more.skipped) { dead++; continue }
  adoptRetry(res, more, '')
  res.handoff = more.handoff || ''
  sofar()
 }
 if (RETEST && (!res || ntShare(res) > RETEST_SHARE) && !(await late(phase))) {   // steps.test.retestUntested
  say(it, `${res ? Math.round(ntShare(res) * 100) + '% NOT_TESTED' : 'no result'} — re-running${res ? ' only those' : ''}`)
  // owner 2026-11-19: a retest re-runs only NOT_TESTED checks
  const open = res ? retryIds(res) : [], full = !open.length   // no result or no checks: the whole guide again
  const prior = full ? '' : `\nA previous attempt left these NOT_TESTED — they MUST now be executed: ${open.join(', ')}. Reuse its valid evidence.`
  const again = await agent(testPrompt(full ? it : { ...it, only: open, scoped: true }, L) + prior, { ...tester('retest'), agentType: 'checky' })
  if (halted(again)) return stop(again)
  if (again && !again.skipped && full) { written = JSON.parse(JSON.stringify(again)); adoptRetry(again, res && { ...res, checks: [] }); res = again }
  else if (res) adoptRetry(res, again, 'retest')
  retried = true
 }
 if (!res) return { code: it.code, error: 'test agent returned nothing' }
 sofar()
 const unfinished = res.handoff ? `handoff not finished: the checks its brief ${res.handoff} lists as left were never tested` : ''   // held below
 if (unfinished) say(it, unfinished)
 res.code = it.code
 res.checks = uniq(res.checks)   // unique ids before audit/verify (a shared id shares one verdict)
 asWritten(res.checks)

 // Note audit: defects hidden in notes become FAIL (own, or new X checks); each note and finding once
 const heard = new Set(), isNew = (k) => !heard.has(k) && !!heard.add(k)
 const noteAudit = async (lb) => {
  const notes = res.checks.filter((c) => c.result === 'PASS_WITH_NOTE' && isNew(`${c.id}: ${c.observed}`)), finds = (res.findings || []).filter(isNew)
  if (!AUDIT || !(notes.length || finds.length)) return
  const a = await agent(auditPrompt(it, { checks: notes, findings: finds }), { label: `${lb}:${it.code}`, phase: 'Verify', schema: AUDIT_SCHEMA, agentType: 'checky', ...pick('audit') }).catch(died(it, 'note audit'))
  if (!a) for (const k of [...notes.map((c) => `${c.id}: ${c.observed}`), ...finds]) heard.delete(k)   // no answer: the next audit asks again
  const did = { bad: 0, skipped: 0 }, lost = [], odd = []
  const subs = it.subtasks || [], sub = (id) => subs.find((s) => s.id === id), at = (id) => sub((res.checks.find((x) => x.id === id) || {}).subtask_id), holds = (d, own) => d.own === false || own
  const aboutOf = (id) => String((/^F\d+$/.test(id || '') && finds[id.slice(1) - 1]) || '')
  const taskOf = (said, id, t) => { const words = said.split(/[^\w-]+/); return sub(t) || words.map(sub).find(Boolean) || at(id) || words.filter((w) => /[a-z]/i.test(w) && /\d/.test(w)).map(at).find(Boolean) || subs[0] || {} }   // the audit's task, else one its words name, else a named check's
  const newTask = (d) => (sub(d.task) || at(d.source) || taskOf(`${aboutOf(d.source || d.from)} ${d.observed} ${d.detail || ''}`, d.from)).id || ''
  const told = (d, tid) => res.checks.some((c) => c.id === d.sameAs && c.result === 'FAIL' && c.subtask_id === tid && holds(d, !['new', 'other'].includes(c.defect))) || a.newDefects.some((x) => x.from === d.id && newTask(x) === tid && holds(d, x.own))   // only a named link
  for (const d of ((a && a.reclassify) || []).flatMap((x) => (x.defect && x.notExercised ? [{ ...x, notExercised: false }, { ...x, defect: false }] : [x]))) {
   let c = res.checks.find((x) => x.id === d.id)
   const open = c && d.defect && (d.own === false ? /^(NOT_TESTED|PENDING)$/.test(c.result) : c.result === 'FAIL' && ['new', 'other'].includes(c.defect)) ? c : null   // a row beside it
   if ((!c || open) && (d.defect || d.notExercised)) {   // it names a finding (F<n>) or nothing we know: a row of its own, on the task its text names
    const about = aboutOf(d.id), t = (open && { id: open.subtask_id }) || taskOf(`${about} ${d.part || ''} ${d.reason}`, d.sameAs, d.task)
    if (d.defect && told(d, t.id || '')) { lost.push(`${d.id} (its defect is a new defect or a failed check)`); continue }
    c = { id: d.id, subtask_id: t.id || '', screen: (about || d.part || d.reason).slice(0, 80) }
    if (!about && !open) odd.push(d.id)
    if (d.defect) { res.checks.push({ ...c, id: `X${maxX(res.checks) + 1}`, result: 'FAIL', defect: d.own === false ? (d.other ? 'other' : 'new') : 'own', what_was_done: `${open ? 'Check' : 'Finding'} ${d.id} of the tester, judged by the note audit`, observed: ends(about || d.reason), verify: `Note audit: a defect, not a note: ${d.reason}`, evidence: [] }); did.bad++; continue }
   }
   if (c && d.defect && c.result !== 'FAIL') { did.bad++; if (c.result !== 'PASS_WITH_NOTE') Object.assign(c, { observed: `${ends(d.reason)} First run: ${c.observed}`, cause: '', env_fix: '' }); c.result = 'FAIL'; c.defect = d.own === false ? (d.other ? 'other' : 'new') : 'own'; c.verify = vJoin(c.verify, `Note audit: a defect, not a note: ${d.reason}`) }
   else if (c && d.notExercised) {
    did.skipped++
    // NOT EXERCISED: untested Expected -> check <id>n (NOT_TESTED; FAIL if unreachable)
    let nid = `${c.id}n`, k = 1
    while (res.checks.some((x) => x.id === nid)) nid = `${c.id}n${++k}`
    res.checks.push({ id: nid, subtask_id: c.subtask_id, screen: c.screen, result: d.unreachable ? 'FAIL' : 'NOT_TESTED', ...(d.unreachable ? { defect: 'own' } : { cause: 'env-data', env_fix: `${d.part || d.reason}: a retest runs this part` }),
     what_was_done: `Split from ${c.id} by the note audit: this part of its Expected was never exercised: ${d.part || '(see reason)'}`,
     observed: `${d.unreachable ? 'The screen/endpoint this part needs was missing or unreachable' : 'Not exercised by the tester'}: ${d.part ? ends(d.part) + ' ' : ''}${d.reason}`, evidence: [] })
    c.verify = vJoin(c.verify, `Note audit: the unexercised part moved to ${nid}`)
   } else if (d.defect || d.notExercised) lost.push(`${d.id} (${c.result} already)`)
  }
  let n = maxX(res.checks)
  for (const d of (a && a.newDefects) || []) {
   res.checks.push({ id: `X${++n}`, subtask_id: newTask(d), screen: d.screen, result: 'FAIL', defect: d.own ? 'own' : d.other ? 'other' : 'new', what_was_done: d.what_was_done, observed: d.observed, verify: vJoin('Note audit: raised this new defect', d.detail), evidence: d.evidence || [] })
  }
  if (a) say(it, `${lb} -> ${did.bad} reclassified, ${did.skipped} not exercised, ${(a.newDefects || []).length} new defect(s)${lost.length ? `; not applied: ${lost.join(', ')}` : ''}${odd.length ? `; no check or finding has the id, kept as a row: ${odd.join(', ')}` : ''}`)
 }
 await noteAudit('audit')

 // Stronger retry (owner rule): ONE scoped MODELS.retest attempt before the result rule
 const blocked = res.checks.filter(retryable)
 if (blocked.length && STRONG && !(await late('Verify'))) {
  say(it, `${blocked.length} check(s) NOT_TESTED -> one retry on ${MODELS.retest || 'the session model'} (${blocked.map((c) => c.id).join(', ')})`)
  const why = blocked.map((c) => `- ${c.id} (${c.screen}): blocked by ${c.cause || 'unknown'}: ${c.observed}`).join('\n')
  const r2 = await agent(testPrompt({ ...it, only: retryIds(res), scoped: true }, L) +
   `\nSTRONGER RETRY: a first tester could not complete these checks. What blocked it:\n${why}\nWork around each blocker (${KIT}/skills/checky/references/lead.md "Stronger retry") and execute the check.`,
   { ...tester('retest-strong', 'Verify', strong()), agentType: 'checky' })
  if (halted(r2)) return stop(r2)
  adoptRetry(res, r2, 'stronger retry')
  retried = true
 }
 // ENV-FIX (bossy E4): coordinator fixes the env, we retest; after ENV_FIX_CYCLES held, never failedTesting
 let envFix = null
 for (let cyc = 1; LOCALENV(it) && cyc <= ENV_FIX_CYCLES && !(await late('Verify')); cyc++) {
  const open = res.checks.filter(retryable)
  if (!open.length) break
  const need = q0(open.map((c) => `${c.id}: ${c.env_fix || c.cause || 'unknown'}: ${c.observed}`).join(' | ').slice(0, 1200)).replace(/[\r\n]+/g, ' ')
  const asked = await runStep(`${PY} ${ORCH} decide ask -Kind envfix -Run '${RUNNAME}' -Agent 'qa-${it.code}' -Item '${it.code}' -Contracts '${R.runDir}/lead-notes.md' -Question 'Local env ${LOCALENV(it)}, item ${it.code}: fix so these checks can run: ${need}'`,
   `envfix-ask:${it.code}`, 'Verify')
  const id = (/\b(envfix-[a-z0-9]+(?:-[a-z0-9]+)*|e-\d{14}-[\w-]+)/.exec((asked && asked.output) || '') || [])[1]
  if (!id) { envFix = { cycles: cyc, state: 'not raised', output: asked ? asked.output : 'agent returned nothing' }; break }
  say(it, `ENV-FIX ${id} (cycle ${cyc}/${ENV_FIX_CYCLES}) -> the coordinator: ${open.map((c) => c.id).join(', ')}`)
  const ans = await waitAnswer(id, `envfix-wait:${it.code}`, ENV_FIX_TRIES, 'Verify')
  envFix = { id, cycles: cyc, state: !ans ? WAIT_STOP.get(id) : ENV_DONE(ans) ? 'fixed' : `coordinator: ${ans.replace(/^[\s\S]*?ANSWERED \S+:/, '').trim().slice(0, 120)}`, answer: ans || '' }
  if (envFix.state !== 'fixed') break
  const r3 = await agent(testPrompt({ ...it, only: retryIds(res), scoped: true }, L) +
   `\nENV FIX DONE: the coordinator fixed the local env for these checks (${id}): ${ans}\nExecute each check now.`,
   { ...tester('envfix-retest', 'Verify', strong()), agentType: 'checky' })
  if (halted(r3)) return stop(r3)
  adoptRetry(res, r3, `after ENV-FIX ${id}`)
  retried = true
 }
 if (retried) await noteAudit('audit-retry')   // the notes and findings the later testers added
 if ((!V2 || res.checks.some(retryable)) && await late('Verify')) for (const c of res.checks.filter(retryable)) c.observed = `${c.observed} (run time cap: not retried)`
 const broken = ntShare(res) > BROKEN_SHARE && !LOCALENV(it) ? `${Math.round(ntShare(res) * 100)}% NOT_TESTED after the stronger retry on a shared env: a broken run, not a verdict - results held, the coordinator decides (retest or close)` : ''
 if (broken) say(it, broken)   // held below
 const envFixOpen = !!LOCALENV(it) && res.checks.some(retryable)
 if (envFixOpen) say(it, `ENV-FIX UNRESOLVED (${envFix ? `${envFix.state}, ${envFix.cycles} cycle(s)` : 'no cycle'}): results held, not failedTesting - the coordinator decides (bossy E4)`)
 const fails = res.checks.filter((c) => c.result === 'FAIL')
 const capped = fails.length && VERIFY && await late('Verify')
 if (fails.length && (!VERIFY || capped)) for (const c of fails) c.verify = vJoin(`not re-tested (${capped ? 'run time cap' : 'steps.test.verify off'})`, c.verify)
 if (fails.length && VERIFY && !capped) {
  const v = await agent(verifyPrompt(it, fails, L), { label: `verify:${it.code}${tag(L)}`, phase: 'Verify', schema: VERIFY_SCHEMA, agentType: 'checky', ...pick('verify'), ...(it.effort ? { effort: it.effort } : {}) }).catch(died(it, 're-test'))
  if (halted(v)) return stop(v)
  const byId = Object.fromEntries(((v && v.verdicts) || []).map((x) => [x.id, x]))
  for (const c of fails) {
   const x = byId[c.id]
   if (!x) { c.verify = vJoin('not re-tested', c.verify); continue }
   let outcome = x.outcome || 'inconclusive'
   // fewer attempts than the first tester never refutes an intermittent FAIL
   const need = attemptsNeeded(c)
   if (outcome === 'refuted' && need > 1 && (x.attempts || 1) < need) {
    outcome = 'inconclusive'
    x.observed = `${ends(x.observed)} (${x.attempts || 1} attempt(s) against ${c.attempts ? `${need} by the first tester` : `${need} needed for an intermittent failure`})`
   }
   // a refutation needs own _verify evidence or a code / log basis
   const basis = String(x.basis || '').trim()
   const verifyEv = (x.evidence || []).some((e) => /_verify[_.]/i.test(String(e)))
   const codeBasis = (/[\w-]+\.(java|kt|ts|tsx|js|mjs|py|cs|go|rb|php|sql|xml|html)(:\d+)?\b/i.test(basis) ||
    (/\blogs?\b|observability/i.test(basis) && /\b\d{1,2}:\d{2}/.test(basis))) && !/^none\b|\b(no|not|without|never)\b[^.;]{0,30}\b(logs?|code|file)\b/i.test(basis)
   if (outcome === 'refuted' && !verifyEv && !codeBasis) { outcome = 'inconclusive'; x.observed = `${ends(x.observed)} (no verify evidence or basis recorded)` }
   if (basis && !/^none\b/i.test(basis)) x.observed = `${ends(x.observed)} [basis: ${basis}]`
   const firstEv = (c.evidence || []).length > 0   // the first run's own evidence (before the verifier's)
   c.evidence = [...c.evidence, ...(x.evidence || [])]
   const audit = c.verify
   if (outcome === 'confirmed' && String(x.knownBug || '').trim()) c.knownBug = String(x.knownBug).trim()   // pokey finalize checks the id exists
   if (outcome === 'confirmed' && ['own', 'new', 'other'].includes(x.defect)) c.defect = x.defect   // the verifier corrects the class
   if (outcome === 'confirmed') c.verify = vJoin('confirmed', x.observed, audit)
   else if (outcome === 'inconclusive') c.verify = vJoin('inconclusive', `Conditions not recreated. ${x.observed}`, audit)
   else if (firstEv) { c.verify = vJoin('not reproduced (flaky)', `An independent re-test under the same conditions did not reproduce it; the first run's evidence stands. Re-test: ${x.observed}`, audit); c.flaky = true }
   else { delete c.knownBug; c.verify = vJoin('not reproduced', `Re-test: ${x.observed}`, `First run: ${c.observed}`, audit); c.result = 'PASS_WITH_NOTE'; c.observed = 'First run reported a failure with no saved evidence; an independent re-test under the same conditions did not reproduce it.' }
  }
 }
 const n = (k) => res.checks.filter((c) => c.result === k).length
 const line = tally(it.code, res.checks.reduce((m, c) => (m[c.result] = n(c.result), m), {}))
 const pending = res.checks.filter((c) => c.result === 'PENDING').map((c) => c.id), holdLocal = envFixOpen &&!res.checks.some((c) => c.result === 'FAIL' && !['new', 'other'].includes(c.defect) && !c.knownBug)
 if (it.skipClose || holdLocal || broken || unfinished) {
  // verdicts stay on disk for the lead (finalize -Code); held.json tells supervise + workers
  const why = (vJoin(broken, unfinished) || (holdLocal ? `local env: checks still NOT_TESTED after ENV-FIX (${envFix ? `${envFix.id || '-'} ${envFix.state}` : 'none raised'}): the coordinator fixes the env + pokey.py retest (never failedTesting)` : 'publish left to the lead (skipClose)')) +
   res.checks.filter(retryable).map((c) => `; ${c.id} ${c.screen}: ${c.env_fix || c.observed}`).join('').replace(/\s+/g, ' ').slice(0, 900)
  const patch = resultsPatch(written, res)
  const hd = await agent(`STEP: ${patch ? `first ${patch}\nThen ` : ''}run these in Bash, exactly as given, then return ok=true with their output.${PATHS}
${PY} '${Q}' results hold -RunDir '${R.runDir}' -Code ${it.code} -Why '${q0(why)}' -Summary '${q0(line)}'${envFix ? ` -EnvFix '${q0(JSON.stringify(envFix))}'` : ''}
${CHECK(it, ` -ExpectChecks ${res.checks.length}`)} (publishes nothing). Exit 1: still ok=true with that output (the lead fixes it).`,
   { ...closer('hold', pick('hold')), agentType: 'steppy' }).catch(died(it, 'hold'))
  log(`${line} (${hd && hd.ok ? 'results saved' : 'WARNING NOT HELD: run its patch, then pokey.py results hold'}; ${broken ? 'broken run: the coordinator decides' : unfinished ? 'handoff not finished: the coordinator decides' : holdLocal ? 'ENV-FIX unresolved: the coordinator decides' : 'publish left to the lead'})`)
  return { code: it.code, summary: line, result: res, eventful: true, envFix, envFixOpen: holdLocal, held: why, pending, ...(!(hd && hd.ok) && { notHeld: why, ...(patch && { patch }) }) }
 }
 const fin0 = await agent(closeStep(it, res, written), { ...closer('close', pick('close')), agentType: 'steppy' }).catch(died(it, 'close'))
 let fin = fin0
 if (!(fin && fin.ok)) fin = await agent(`The publish STEP failed (${String((fin0 && fin0.output) || 'no answer').slice(0, 600)}); results.json may hold its patch already.\n${closeStep(it, res, written, true)}`, { ...closer('close-retry', { model: MODELS.stepRetry }, {}), agentType: 'checky' }).catch(died(it, 'close-retry'))
 log(line + (fin && fin.ok ? '' : ' [NOT PUBLISHED - the coordinator runs pokey.py finalize for it (pokey L3)]'))
 const eventful = retried || n('FAIL') > 0 || n('NOT_TESTED') > 0 || res.checks.some((c) => /Note audit|not reproduce|inconclusive/.test(`${c.observed || ''} ${c.verify || ''}`)) || !(fin && fin.ok)
 return { code: it.code, summary: line, finalize: fin, eventful, envFix, unpublished: !(fin && fin.ok), ...(fin && fin.ok ? { made: res.data_created || [] } : heldBack(it)), pending }
}

// ---- pool: one worker per slot
async function pool(list, size, offset, deviceOf) {
 const out = []
 let next = 0
 const worker = async (w) => {
  while (next < list.length) {
   const k = next++
   if (!(await gate('Test'))) { STOPPED.push(list[k].code); continue }
   out[k] = await runItem(list[k], offset + k, deviceOf ? deviceOf(w) : null).catch((e) => ({ code: list[k].code, error: String(e), ...heldBack(list[k]) }))
  }
  const L = deviceOf ? deviceOf(w) : null
  if (L && L.name) {
   await runStep(`${PY} ${ORCH} release -Agent '${LEASE(L)}' -Reason 'agent finished'`, `release:${L.name}`, 'Close').catch(() => null)
   log(`lane ${L.name} (${L.serial}) released`)
  }
 }
 await Promise.all(Array.from({ length: Math.max(1, Math.min(size, list.length)) }, (_, w) => worker(w)))
 return out
}

// ---- budget: saved items, batch, plan cap, stop line
// dec-stopped: published / held items never rerun; saved rows give the line
const sv = R.prepared ? 'SAVED {}' : unwrap(((await runStep(`${PY} ${Q} results saved -RunDir '${q0(R.runDir)}'`, 'saved', 'Test').catch(() => null)) || {}).output), SAVED = jl('SAVED', sv) || (log(`WARNING: no SAVED line, all run (${sv.slice(0, 80)})`), {})
const STALE = R.items.filter((it) => (SAVED[it.code] || {}).state === 'stale').map((it) => SAVED[it.code])   // another run's files (results.stale_items)
if (STALE.length) throw new Error(`testy.js: STALE RESULTS, not started: ${STALE.map((s) => s.why).join('; ')}. Use a new folder: ${STALE[0].use} (copy run.json and guides/ only)`)
const kept = R.items.filter((it) => SAVED[it.code]).map(({ code: c }) => ({ ...SAVED[c], code: c, summary: `${tally(c, SAVED[c].n)} (saved: ${SAVED[c].state})`, unpublished: SAVED[c].state === 'partial' || !!SAVED[c].bugError, ...(SAVED[c].state === 'held' && { held: `held by an earlier start: ${R.runDir}/${c}/held.json` }) }))
const TODO = R.items.filter((it) => !SAVED[it.code])
// BUDGET: over the cap -> refused + split; at stopAt no new item, rest -> next
const BATCH = R.batch > 0 && TODO.length > R.batch ? R.batch : 0
const LATER = BATCH ? TODO.slice(BATCH).map((it) => it.code) : [], STOPPED = []
if (BATCH) R = { ...R, items: R.items.filter((it) => !TODO.slice(BATCH).includes(it)) }
const PLAN = [...TODO.slice(0, BATCH || undefined).map((it) => `checky/${it.model || PM('test')}:1,checky/${PM('verify')}:1,step/${PM('close')}:1,item:1`), `step/${PM('step')}:4,kitty/${PM('learn')}:1`].join(',')
const REC = await recordTesty(R.runDir, 'Test', PLAN)
takeConfig(REC); takeSteps()
if (/^STEPS REFUSED/m.test(REC)) throw new Error(`testy.js: ${REC.match(/^STEPS REFUSED .*$/gm).join('; ')}: not started (a class b override needs args.stepsDecision)`)
Object.assign(BUD, jl('BUDGET', REC)); BUD.unit = BUD.estimate / (R.items.length - kept.length || 1)
// launch -Self PLAN: order, pool, budget = p90 + margin
PLANJ = jl('PLAN', REC) || null
if (PLANJ) {
 log(`${PLANJ.line || (/^PLAN testy .*$/m.exec(REC) || [''])[0]}`)
 const at = (c) => { const i = (PLANJ.order || []).indexOf(c); return i < 0 ? 9999 : i }
 R = { ...R, items: [...R.items].sort((a, b) => at(a.code) - at(b.code)) }
}
const OPTS = Object.fromEntries('maxMinutes devices verify learn webParallel apiParallel skipClose context contextFiles outOfScope envFixCycles envFixWaitMinutes alsoTargets steps stepsDecision runtimeDir batch'.split(' ').filter((k) => ARGS0[k] !== undefined).map((k) => [k, ARGS0[k]]))
const nextCall = (only, extra) => ({ scriptPath: `${KIT}/workflows/testy.js`, args: { runDir: R.runDir, ...(ABS.test(K0) && { kitDir: K0 }), ...OPTS, ...(only && { only }), ...(ARGS0.lanes && { lanes: ARGS0.lanes }), ...(ARGS0.instance && { instance: ARGS0.instance }), ...extra } })
if (BUD.cap && BUD.estimate > BUD.stopAt * BUD.cap) {
 const n = R.items.length - kept.length, batch = Math.max(1, Math.floor(n * BUD.stopAt * BUD.cap / BUD.estimate)), one = n === 1
 log(`REFUSED: ${one ? "one item's " : ''}estimate ${BUD.estimate} > ${BUD.stopAt * 100}% of the cap ${BUD.cap}: ${one ? 'split the guide or raise the cap' : `test ${batch} item(s) per run (args.batch)`}`)
 return { refused: true, estimate: BUD.estimate, cap: BUD.cap, ...(one ? { unsplittable: true } : { batch, next: nextCall(ARGS0.only, { batch }) }) }
}
// run spend (measure: the shared section): gate() near the stop line; once at the end after pre (end commands, same step)
const CAPMIN = +R.maxMinutes || (PLANJ && +PLANJ.budgetMin) || +BUD.runMinutes || 0
let FREE = 0
async function late(ph) {
 if (!CAPMIN || BUD.late) return !!BUD.late
 await measured(ph)
 if (BUD.min >= CAPMIN && !BUD.late) { BUD.late = true; log(`TIME CAP ${BUD.min}/${CAPMIN} min: no new step; unstarted items -> next`) }
 return !!BUD.late
}
async function gate(phaseName) {   // before a new item; measures only near the stop line
 if (FREE > 0) { FREE--; return true }   // the first wave of a planned run starts at minute 0
 return !(await late(phaseName)) && spendGate(phaseName, 'running items finish, no new one starts; the rest -> next')
}
// ---- run: one pool per qa.lanes lane (parallel), device lanes one item per device (in turn); follow-ups
const LN = Object.keys(QL)
const odd = R.items.filter((it) => !(laneOf(it) in QL))
if (odd.length) throw new Error(`testy.js: unknown lane(s) ${[...new Set(odd.map(laneOf))].join(', ')} (items ${odd.map((it) => it.code).join(', ')}): qa.lanes has ${LN.join(', ')}`)
const lanes = LN.map((n, i) => ({ n, i, c: QL[n], items: R.items.filter((it) => laneOf(it) === n && !SAVED[it.code]) }))
const CAP = {}   // a lane's cap: par()
for (const l of lanes.filter((x) => x.items.length > 1 && !x.c.devices && !R[`${x.n}Parallel`] && !x.c.parallel && !(PLANJ && PLANJ.pool && PLANJ.pool[x.n]))) {
 const r = await runStep(`${PY} ${Q} seat capacity -Kind ${l.n}`, `capacity:${l.n}`, 'Test').catch(() => null)
 CAP[l.n] = +((/CAPACITY \S+ (\d+)/.exec((r && r.output) || '') || [])[1]) || 0
}
const par = (l) => R[`${l.n}Parallel`] || l.c.parallel || (PLANJ && PLANJ.pool && PLANJ.pool[l.n]) || CAP[l.n] || 5
const devLanes = lanes.filter((l) => l.c.devices && l.items.length)
if (PLANJ && !R.maxMinutes) FREE = lanes.filter((l) => l.items.length && !(l.c.devices && NODEV)).reduce((a, l) => a + Math.min(l.c.devices ? LANES.length : par(l), l.items.length), 0)
if (devLanes.length && !LANES.length && !NODEV) throw new Error(`${devLanes.map((l) => l.n).join(', ')} items need args.lanes (one per device + its login; agents lease and boot them) or devices: none`)
log(`verify ${VERIFY ? 'on' : 'off'}, learn ${LEARN}`)
log(`run ${R.runDir}: ${lanes.map((l) => `${l.n} ${l.items.length} (${l.c.devices ? `${LANES.length} devices` : `x${par(l)}`})`).join(', ')}`)

const devicePools = async () => { const out = []; for (const l of NODEV ? [] : devLanes) out.push(...await pool(l.items, LANES.length, l.i * 100, laneFor)); return out }
const parts = await Promise.all([...lanes.filter((l) => !l.c.devices && l.items.length).map((l) => pool(l.items, par(l), l.i * 100)), devicePools()])
const all = [...kept, ...parts.flat().filter(Boolean)]
if (NODEV) for (const l of devLanes) all.push(...l.items.map((it) => ({ code: it.code, skipped: true, noNext: true, reason: `devices none: lane ${l.n} needs a phone; the task stays open` })))

// follow-ups: PENDING checks -> item <code><Lane initial> on its followUp lane, run.json first
const fuLane = (it) => { const t = laneCfg(it).followUp; return t && t in QL ? t : '' }
const pend = all.filter((x) => x.pending && x.pending.length).map((r) => ({ r, it: R.items.find((x) => x.code === r.code) })).filter((p) => p.it)
for (const { r, it } of pend.filter((p) => !fuLane(p.it) || (QL[fuLane(p.it)].devices && !LANES.length))) {
 if (fuLane(it)) log(`${r.code}: PENDING ${r.pending.join(', ')} need a device lane, args.lanes is empty: the task stays open (add lanes, pokey.py retest)`)
 else if (!laneCfg(it).devices) log(`${r.code}: PENDING ${r.pending.join(', ')}: lane ${laneOf(it)} has no followUp lane (qa.lanes): the task stays open (pokey.py retest)`)
}
const followUps = pend.filter((p) => fuLane(p.it) && !(QL[fuLane(p.it)].devices && !LANES.length)).map(({ r, it }) => {
 const t = fuLane(it), code = `${it.code}${t[0].toUpperCase()}`, dev = !!QL[t].devices
 if (R.items.some((x) => x.code === code) || SAVED[code] || LATER.includes(code)) return null
 return { ...it, code, title: `${it.title} — ${t} checks ${r.pending.join(', ')}`, lane: t, only: r.pending,
  taskFiles: [...(it.taskFiles || []), `${outDir(it)}/results.json`],
  extra: `${it.extra || ''} The ${laneOf(it)} pass (${it.code}) left ${r.pending.join(', ')} PENDING for ${dev ? 'a device' : `the ${t} lane`}: test exactly those${dev ? ' on your phone' : ''}.` }
}).filter(Boolean)
if (followUps.length) {
 const add = async (label) => { const r = await agent(`STEP: append these items to "items" of ${R.runDir}/run.json (nothing else changes), one Bash command:
python -X utf8 -c "import json,os,sys;f,n=sys.argv[1:];j=json.load(open(f,encoding='utf-8'));o=j.get('items') or [];h={i.get('code') for i in o};j['items']=o+[x for x in json.loads(n) if x.get('code') not in h];s=json.dumps(j,indent=2,ensure_ascii=False);w=open(f+'.tmp','w',encoding='utf-8');w.write(s);w.close();os.replace(f+'.tmp',f)" '${R.runDir}/run.json' '${q0(JSON.stringify(followUps))}'
Then return ok=true and the list of item codes now in the file.`, { label, phase: 'Test', schema: OK_SCHEMA, agentType: 'steppy', model: MODELS.step, effort: 'low' }).catch(() => null); return !!(r && r.ok) }
 if (!(await add('add-followups') || await add('add-followups~retry1'))) {
  log(`WARNING follow-ups not added: ${followUps.map((f) => `${f.code} (${f.only.join(', ')})`).join('; ')}: pokey.py retest`)
  all.push(...followUps.splice(0).map((f) => ({ code: f.code, skipped: true, noNext: true, reason: `not started: no follow-up item in run.json (checks ${f.only.join(', ')}): pokey.py retest` })))
 }
 if (followUps.length) log(`follow-ups for PENDING checks: ${followUps.map((f) => `${f.code} (${f.only.join(', ')})`).join('; ')}`)
 for (const [j, t] of [...new Set(followUps.map((f) => f.lane))].entries()) {
  const fl = followUps.filter((f) => f.lane === t)
  all.push(...(await (QL[t].devices ? pool(fl, LANES.length, (LN.length + j) * 100, laneFor) : pool(fl, par({ n: t, c: QL[t] }), (LN.length + j) * 100))).filter(Boolean))
 }
}
// end: lanes (backstop), seat logins (crash: bossy.py cleanup), plan record, spend
await measure('Test', [...(LANES.length ? [`${PY} ${ORCH} release -Agent '${LANES.map(LEASE).join(',')}' -Reason 'agent finished'`] : []),
 `${PY} ${Q} seat cleanup -RunDir '${R.runDir}'`, `${PY} ${ORCH} plan -Record -RunDir '${R.runDir}'`])
const made = all.flatMap((r) => r.made || [])   // published items only: a held or unpublished one is tested again on its data
if (made.length && stepOn('steps.test.dataCleanup', null, 'off')) log(`data cleanup: ${((await agent(`Kind cleanup: drop this run's test data (keep [Bug] evidence).${PATHS}\n${made.slice(0, 200).join('\n')}`, { label: 'data-cleanup', phase: 'Close', schema: OK_SCHEMA, agentType: 'datay' }).catch(() => null)) || {}).ok ? 'done' : 'open'}`)
log('DONE: ' + all.map((r) => r.summary || (r.skipped ? `${r.code}: skipped (${r.reason || 'other worker'})` : `${r.code}: ${r.error}`)).join(' | '))

// ---- learn: signals for /learny
// LEARN 'auto': only after something eventful (a clean run: cleanup); a retro follows every run
phase('Learn')
// next run: not started or stopped by the memory gate; not ALREADY or STOP
const AGAIN = [...STOPPED, ...all.filter((r) => r.skipped && !r.noNext && !/\bALREADY\b|\bseat: STOP\b/.test(r.reason)).map((r) => r.code), ...LATER]
const retroDue = (results) => { log('RETRO DUE: run /learny (bossy E10) once no other workflow of this session runs'); return { results, unpublished: results.filter((r) => r.unpublished || r.error).map((r) => r.code), envFixOpen: results.filter((r) => r.envFixOpen).map((r) => r.code), held: results.filter((r) => r.held).map((r) => ({ code: r.code, why: r.held.slice(0, 300) })), ...(results.some((r) => r.notHeld) && { notHeld: results.filter((r) => r.notHeld).map((r) => r.code) }), retroDue: true,
 budget: { cap: BUD.cap, estimate: BUD.estimate, spent: BUD.spent, stopped: BUD.stop, ...(PLANJ && { plan: { wallP50: PLANJ.wallP50, wallP90: PLANJ.wallP90, budgetMin: PLANJ.budgetMin, basis: PLANJ.basis } }), ...(CAPMIN && { minutes: BUD.min, capMinutes: CAPMIN, timeCapped: !!BUD.late }) }, ...(AGAIN.length ? { next: nextCall(AGAIN) } : {}) } }
const eventful = all.some((r) => r.error || r.eventful)
if (LEARN === false || (LEARN === 'auto' && !eventful)) {
 if (CLEAN) await runStep(`${PY} ${ORCH} cleanup -Quiet`, 'cleanup', 'Learn').catch(() => log('WARNING cleanup did not run: the heartbeat does it later'))
 log(`learn: skipped (${LEARN === false ? 'steps.test.learn off' : 'auto: clean run'}); cleanup ${CLEAN ? 'ran' : 'off (steps.test.cleanup)'}`)
 return retroDue(all)
}
const brief = (r) => ({ summary: r.summary, ...Object.fromEntries(['error', 'reason', 'held', 'notHeld', 'envFix', 'pending'].filter((k) => r[k] && r[k].length !== 0).map((k) => [k, r[k]])), ...(r.unpublished && { unpublished: true }),
 ...(r.result && { checks: (r.result.checks || []).filter((c) => c.result !== 'PASS' || c.verify).map((c) => `${c.id} ${c.result}${c.cause ? ` ${c.cause}` : ''}: ${String(c.observed || '').slice(0, 160)}${c.verify ? ` | ${c.verify.slice(0, 160)}` : ''}`) }) })
const learned = await agent(`Kind retro (learn step) for this /testy run: -Skill pokey unless another skill's; ${RETRO}; notable here too: NOT_TESTED causes, audit splits, verify "not reproduced" / "inconclusive"${CLEAN ? `; then ${PY} ${ORCH} cleanup (kit leftovers only): say what it freed` : ''}.${PATHS}
Outcome (JSON):
${fitRows(all.map((r) => [r.code, brief(r)]))}`, { label: 'learn', phase: 'Learn', schema: LEARN_SCHEMA, agentType: 'kitty', ...pick('learn'), effort: 'low' }).catch(() => null)
if (learned) log(`learn: ${learned.signals} signal(s)`)
return retroDue(all)
