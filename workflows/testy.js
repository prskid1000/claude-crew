export const meta = {
 name: 'testy',
 description: 'Any test run (selection, smoke, regression, retest; local or test env) by checky: deployed tasks against their human testing docs, note audit, FAIL re-test, report, result rule',
 whenToUse: 'Deployed tasks on a test environment, each with a human testing doc, are to be tested by agents',
 phases: [
  { title: 'Prepare', detail: 'args.select: pokey.py prepare writes run.json; tasks not live are left out' },
  { title: 'Test', detail: 'one checky per guide; a pool per qa.lanes lane, one guide per device' },
  { title: 'Verify', detail: 'note audit, stronger retry, ENV-FIX (local items), re-test of every FAIL' },
  { title: 'Close', detail: 'report, tracker comment, result rule' },
  { title: 'Learn', detail: 'signals for /learny, cleanup' },
 ],
}

// Sections: L17-61 shared · L62-107 args · L108-129 record-args · L130-168 prepare · L169-190 config · L191-264 prompts ·
//   L266-289 local · L291-319 app · L320-367 test-prompt · L369-420 verify · L422-603 run-item · L605-625 pool ·
//   L627-677 budget · L678-733 run · L735-752 learn
// ---- shared: helpers of every workflow, from workflows/_shared/prelude.js (kitbag.py bundle copies it in; edit it there)
// the workflow defines RUN (its run name) before a step runs, MT (stage -> tier or model) if it calls tierModels(); CONFIG sets RUNON, RELAUNCH
const agent1 = agent   // the plain agent(): a workflow's relaunch wrapper replaces agent
// launch record: bossy.py launch -Self checks the args file by FNV-1a (-Fnv) or by value (-Canon: same values, other bytes)
const fnv = (s) => { let h = 0x811c9dc5; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0 } return h.toString(16).padStart(8, '0') }
const canon = (v, p = '', o = []) => (v && typeof v === 'object' ? Object.keys(v).forEach((k) => (p || k !== 'argsFile') && v[k] !== undefined && canon(v[k], `${p}.${k}`, o)) : o.push(`${p}\t${typeof v}:${typeof v === 'number' ? new BigUint64Array(new Float64Array([v + 0]).buffer)[0] : v}`), o)
// a step's echo: one `<KEY> {json}` line (jl); without fences, indents, CRs (unwrap); -Plan counts summed per role/model (packPlan)
const jl = (k, s) => { try { return JSON.parse(new RegExp(`^${k} (\\{.*\\})`, 'm').exec(s)[1]) } catch { } }
const unwrap = (s) => String(s || '').replace(/\r/g, '').replace(/^[ \t]*```\w*[ \t]*$/gm, '').replace(/^[ \t>]+/gm, '')
const packPlan = (p) => { const m = new Map(); for (const t of String(p || '').split(',')) { const x = /^\s*([^:]+):(\d+)\s*$/.exec(t); if (x) m.set(x[1], (m.get(x[1]) || 0) + Number(x[2])) } return [...m].map(([k, n]) => `${k}:${n}`).join(',') }
// deviations: learny prep reads each as a friction signal (usage step `dev`), so a workaround is seen without a learn call
const DEVIATIONS = { type: 'array', items: { type: 'string' }, description: 'each time you left the given command, path or step: what failed -> what you did; none: omit' }
// assumptions: one definition for every role's report (templates.md "Final reports"); [] when there are none
const ASSUMPTIONS = { type: 'array', items: { type: 'string' }, description: 'each thing the spec, brief or task does not say that you chose or took as given: "<gap> -> <what you chose> -> <who notices>"; none: []' }
const OK_SCHEMA ={ type: 'object', properties: { ok: { type: 'boolean' }, output: { type: 'string' }, deviations: DEVIATIONS }, required: ['ok', 'output'] }
const BG_WAIT = 'with run_in_background as `<command>; echo EXIT=$?` (pokey finalize prints its own EXIT= line: no echo), then wait with foreground Bash calls `timeout 90 bash -c "until grep -q EXIT= <output file>; do sleep 2; done"` (the guard denies a bare loop, a sleep over 30 s and grep outside bash -c), repeated until EXIT= shows, then Read the output file with offset and limit (never cat; only the exit marker: leave that line out of the output you return)'
// runStep: foreground capped at 120 s; EXIT= proves the exit (47 false fails, 12-17)
const STEP_BG = (slow) => (slow ? ` ${BG_WAIT},` : ` as \`<command>; echo EXIT=$?\` (the EXIT= line stays out of the output) with a Bash timeout of at most 120000 ms (moved to the background: never rerun it, wait ${BG_WAIT.slice(BG_WAIT.indexOf('with foreground'))})`)
const LEARN_SCHEMA = { type: 'object', properties: { signals: { type: 'number' } }, required: ['signals'] }
// step leaves resolved at launch (CONFIG steps: layers, org locks, run pins; usage.workflow_steps); a key CONFIG lacks: d (the registry default)
let STEPS = { _: {}, by: {} }
const stepOf = (k, a, d) => { const b = (STEPS.by || {})[a && a.id] || {}; return k in b ? b[k] : k in (STEPS._ || {}) ? STEPS._[k] : d }
const stepOn = (k, a, d) => !['off', 'none', '', 0, false, null, undefined].includes(stepOf(k, a, d))
// tier -> model (never the session one); CONFIG tiers + models.<stage> win
const TIERS = { fast: 'haiku', balanced: 'sonnet', strong: 'opus', inherit: '' }, [TF, TB, TS] = ['fast', 'balanced', 'strong']
const MODELS = {}, setStr = (o, src) => { for (const [k, v] of Object.entries(src || {})) if (typeof v === 'string') o[k] = v }
const tierModels = () => { for (const [k, v] of Object.entries(MT)) MODELS[k] = v in TIERS ? TIERS[v] : v }
const pick = (stage) => (MODELS[stage] ? { model: MODELS[stage] } : {})
const PM = (stage) => `@${stage}=${MODELS[stage] || ''}`   // plan token
// models.runOn: a unit runs as one local STEP; refused: the cloud step; started, then failed: it first checks what is done
let RUNON = { units: [] }
const onLocal = async (p, o) => { const u = `${o.agentType}:${String(o.label).split(/[:@~]/)[0].replace(/-retry$/, '')}`; if (!RUNON.units.some((x) => x === u || x === '*')) return
 const j = JSON.stringify({ unit: u, agentType: o.agentType, schema: o.schema, prompt: p })
 const r = await agent1(RUNON.step.replace(/\{name\}/g, `${RUN}-${o.label}`.replace(/[^\w.-]/g, '_')).replace('{fnv}', fnv(j)).replace('{job}', () => j), { label: `${o.label}@local`, phase: o.phase, schema: OK_SCHEMA, agentType: 'steppy', model: MODELS.step, effort: 'low' }).catch(() => null)
 try { if (r && r.ok) return JSON.parse(r.output) } catch { }
 log(`${o.label}: ${u} on the cloud (local: ${String((r && r.output) || 'no answer').slice(0, 160)})`); return !/^FALLBACK cloud: /.test(r && r.output) && RUNON.redo }
// usage limit: next tier once (<label>@up); an unknown steppy: kitty once
const LIMIT = /\b(weekly|usage|session|daily) limit\b|usage_limit_reached/i, agentUp = async (p, o) => { const lr = await onLocal(p, o); if (lr && typeof lr === 'object') return lr; if (lr) p = p.replace(/^(STEP: )?/, `$1${lr}\n`); const t = [TIERS.fast, TIERS.balanced, TIERS.strong], up = t.slice(t.indexOf(o.model) + 1 || 3).find((m) => m && m !== o.model)
 try { return await agent1(p, o) } catch (e) { const em = String(e.message || e); if (o.agentType === 'steppy' && /steppy/.test(em)) return agent1(p, { ...o, agentType: 'kitty' }); if (!up || !LIMIT.test(em)) throw e; log(`${o.label}: ${o.model} usage limit: once on ${up}`); return agent1(p, { ...o, model: up, label: `${o.label}@up` }) } }
// dead = no result, a throw or a hollow report (pending words; owner 2026-12-03): relaunched up to RELAUNCH times
// (CONFIG relaunchTries = params workflows.relaunchTries, learned at launch -Done), each checking what is done first
let RELAUNCH = 2
const PENDING = /\b(not (yet )?(finished|done|complete)|still (queued|running|waiting|held)|end(ed|ing)? (this|my|the) turn|wait(ing)? (on|for) (a |the )?(monitor|gate|land|queue|lease|pipeline))/i
// an unfilled <...> id never reaches Bash: it reads < > as redirections (9 failed order / track steps, tidy-19)
const UNFILLED = /\s-(Task|Run|Agent|Item|Id|Mrs)\s+'?<[^>\s]/, unfilled = (cmd, label) => (UNFILLED.test(cmd) ? Promise.resolve({ ok: false, output: `REFUSED ${label}: an unfilled <...> placeholder: ${(UNFILLED.exec(cmd) || [''])[0].trim()}` }) : null)
// ---- args: the run's input
// args: skills/checky/references/lead.md "testy.js args"
// kit paths by name = kitlib/crafty/kit.example.json _paths (lint RUNTIME-MAP)
const PY = 'python -X utf8'
const KP = {"runtime": {"launches": "work/launches/", "qa-runs": "work/qa-runs/"}}
const say = (it, s) => log(`${it.code}: ${s}`)
const _S = { type: 'string' }, _B = { type: 'boolean' }, _I = { type: 'integer' }, _SA = { type: 'array', items: _S }, dsc = (d, t = _S) => ({ ...t, description: d })
// relaunch: <label>~retry<n>; close/hold never; dead: no result/checks, a throw (owner 2026-12-03)
const TRY2 = /^([\w-]*test|retest-strong|handoff|verify|audit):/
const dead = (r, o) => r == null || (/^([\w-]*test|handoff):/.test(o.label) && !r.skipped && !r.handoff && !(r.checks || []).length)
try { agent = async (p, o = {}) => { let r = null; const t = TRY2.test(o.label) ? RELAUNCH : 0; for (let n = 0; n <= t && dead(r, o); n++) { if (n) log(`RETRY ${o.label} (${n}/${t})`)
 r = await agentUp(n ? `RELAUNCH ${n} of ${t}: the last try died or had no checks: ${PY} ${K0}/kitlib/crafty/crafty.py checkpoint -Agent <your RUN-ID> -Read first; wait in the foreground.\n${p}` : p, n ? { ...o, label: `${o.label}~retry${n}` } : o).catch((e) => { if (n === t || LIMIT.test(String(e.message || e))) throw e; return null }) } return dead(r, o) ? null : r } } catch { log('WARNING: no retry') }
const ARGS0 = (() => { if (typeof args !== 'string') return args || {}; try { return JSON.parse(args) || {} } catch (e) { throw new Error(`args not JSON (${e.message}): pass the object (lead.md "testy.js args")`) } })()   // as given: byte-exact for a resume
let R = ARGS0
// unknown args refused, never dropped: forms 1-3 + run.json keys (STATE.md qa-runs:run)
const ARG_KEYS = 'maxMinutes select name label started only instance batch runtimeDir envFixWaitMinutes title runDir items kitDir tracker target mandate steps stepsDecision left lanes tester envLines localEnv envFixCycles webParallel apiParallel verify learn context contextFiles alsoTargets outOfScope runSettings devices skipClose driveParent config'.split(' ')
const badArgs = Object.keys(ARGS0).filter((k) => !ARG_KEYS.includes(k))
if (badArgs.length) throw new Error(`testy.js args refused: unknown ${badArgs.join(', ')}; free text for testers goes in args.context`)
const K0 = (R.kitDir || '.claude').replace(/[\\/]+$/, '')
// relative kitDir: step paths break; relative runDir: from the workspace root
const ABS0 = /^([A-Za-z]:|[\\/])/
if (!ABS0.test(K0)) throw new Error(`testy.js args.kitDir '${K0}': the absolute <workspace>/.claude path (bossy SKILL "Launch")`)
if (R.runDir && !ABS0.test(R.runDir) && ABS0.test(K0)) R = { ...R, runDir: `${K0.replace(/[\\/][^\\/]+$/, '')}/${String(R.runDir).replace(/^\.[\\/]/, '')}` }
// stage -> tier (TIERS, MODELS: the shared section)
const MT = { test: TB, verify: TS, audit: TS, close: TF, hold: TF, learn: TF, retest: TS, retestEffort: 'high', step: TF, stepRetry: TB }
setStr(TIERS, (ARGS0.config || {}).tiers); tierModels()
// test lanes: qa.lanes { <lane>: { kind, parallel, followUp, devices } }; unset = one web lane
let QL = { web: { kind: 'web' } }   // parallel unset: the plan, else free RAM, else 5
// SUM: launch -Self's fnv of BUDGET / CONFIG
const recOk = (s, plan) => /\bRECORDED\b/.test(s) && jl('CONFIG', s) && (!plan || jl('BUDGET', s)) && (/^SUM (\w+)/m.exec(s) || [])[1] === fnv((s.match(/^(BUDGET|CONFIG) \{.*\}/gm) || []).join('\n'))
function takeConfig(out) {
 const c = jl('CONFIG', out)
 // args.config wins (a resume replays CONFIG)
 const ov = ARGS0.config || {}; setStr(TIERS, c.tiers); setStr(MT, c.models); setStr(TIERS, ov.tiers); setStr(MT, ov.models); tierModels()
 if (c.runOn) RUNON = c.runOn
 RELAUNCH = Math.min(5, Math.max(0, [ov.relaunchTries, c.relaunchTries].find(Number.isFinite) ?? RELAUNCH))
 if (c.qaLanes && typeof c.qaLanes === 'object' && Object.keys(c.qaLanes).length) QL = c.qaLanes
 if (typeof c.intermittentRx === 'string' && c.intermittentRx) { try { INTERMITTENT = new RegExp(c.intermittentRx, 'i') } catch (e) { log(`WARNING: qa.intermittentRx is no regex (${e.message}): the default stays`) } }
}
function takeSteps(c) {
 if (c && c.steps && c.steps._) STEPS = c.steps
 VERIFY = stepOn('steps.test.verify', null, 'on'); LEARN = { on: true, off: false, auto: 'auto' }[stepOf('steps.test.learn', null, 'on')]
 ENV_FIX_CYCLES = stepOf('ask.envFixCycles', null, 2)
 if (!Number.isFinite(R.envFixWaitMinutes)) ENV_FIX_TRIES = Math.max(1, Math.ceil(stepOf('ask.waitMinutes', null, 300)))
 AUDIT = stepOn('steps.test.noteAudit', null, 'on'); STRONG = stepOn('steps.test.strongRetry', null, 'on'); RETEST = stepOn('steps.test.retestUntested', null, 'on'); CLEAN = stepOn('steps.test.cleanup', null, 'on')
}
// ---- record-args: the launch record (a resume needs it byte-exact)
// bossy.py launch -Self (FNV-1a) first; runDir rides along once known
const RTD = (R.runtimeDir || `${K0}/.runtime`).replace(/[\\/]+$/, ''), RUN = (R.runDir ? String(R.runDir).split(/[\\/]/).filter(Boolean).pop() : String(R.name || R.target || 'run').replace(/^(?!testy-)/, 'testy-')) + (R.instance ? `-${R.instance}` : '')
async function recordArgs(run, runDir, phaseName, plan0 = '') {
 const plan = packPlan(plan0), json = JSON.stringify(ARGS0), file = `${RTD}/${KP.runtime.launches}args-testy-${run.replace(/[^\w.-]/g, '_')}.json`
 const prompt = `STEP: record this workflow's launch args (crash recovery):
1. Write the line between the markers to ${file} with the Write tool, byte for byte (one line of JSON; no markers, nothing added):
<<<ARGS
${json}
ARGS>>>
2. Run in Bash, as one call: ${PY} ${K0}/kitlib/bossy/bossy.py launch -Self -Script testy.js -Run '${run}' -ArgsFile '${file}' -Fnv ${fnv(json)} -Canon ${fnv(canon(ARGS0).sort().join('\n'))}${runDir ? ` -RunDir '${runDir}'` : ''}${plan ? ` -Plan '${plan}'` : ''}
Return ok=true when it prints RECORDED, else ok=false; output = every line it printed, RECORDED through SUM, whole (SUM checks the long JSON lines) (MISMATCH: write the file again once, re-run; LIVE: stop, no re-run).`
 for (const [label, model] of [['record-args', MODELS.step], ['record-args-retry', MODELS.stepRetry]]) {
  const r = await agent(prompt, { label, phase: phaseName, schema: OK_SCHEMA, agentType: 'steppy', model, effort: 'low' }), out = unwrap(r && r.output)
  const lv = /^LIVE .*/m.exec(out)   // a lagging clone: a retry records on the old script
  if (lv) throw new Error(`${lv[0]} (not started)`)
  if (r && r.ok && recOk(out, plan)) return out
  log(`${label}: echo unusable: ${out.slice(0, 160)}`)
 }
 throw new Error('launch -Self output re-worded twice: not started')
}
if (!Array.isArray(R.items)) await recordArgs(RUN, R.runDir || '', R.runDir ? 'Test' : 'Prepare')   // recorded again with its plan
// ---- prepare: pokey.py prepare builds (args.select) or names (runDir) the run; last line RUN <runDir + counts>: the step Reads run.json
const q0 = (s) => String(s).replace(/'/g, "'\\''"), PREP = `${PY} ${K0}/kitlib/pokey/pokey.py prepare`, PREP_RUNS = 10
const runOf = (s) => { const t = unwrap(s), i = t.search(/\bRUN \{/), j = t.lastIndexOf('}'); try { const f = JSON.parse(t.slice(t.indexOf('{', i), j + 1)); return f && Array.isArray(f.items) ? f : null } catch { return null } }
const prepStep = async (cmd, label, pre = '') => {
 const ask = (p, lb, model, runs) => agent(`STEP: ${p}run exactly this (foreground)${runs > 1 ? `; rerun it on "WAITING ...", at most ${runs} runs` : ''}. Return ok=true when it exits 0 (else ok=false); output, nothing else: a last line "WAITING ...": that line; "RUN {...}": "RUN " + the text of <runDir>/run.json whole (Read tool; runDir: from that line; drop Read's line numbers; never copy the echoed line):\n${cmd}`,
  { label: lb, phase: 'Prepare', schema: OK_SCHEMA, agentType: 'steppy', model, effort: 'low' })
 for (const [lb, model, runs] of [[label, MODELS.step, PREP_RUNS], [`${label}-retry`, MODELS.stepRetry, 1]]) {
  let g = await ask(pre, lb, model, runs), w = 0
  const wt = () => /^WAITING /m.test(unwrap(g && g.output))   // slow ≠ broken
  while (++w <= 2 && !runOf(g && g.output) && wt()) g = await ask('', `${lb}~wait${w}`, MODELS.step, PREP_RUNS)
  const f = runOf(g && g.output); if (f) return f
  const d = /"runDir"\s*:\s*"((?:[^"\\]|\\.)+)"/.exec(unwrap(g && g.output))   // a cut RUN line: its runDir loads run.json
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
 const job = { ...S, runFolder: `${RTD}/${KP.runtime['qa-runs']}<testy-id>`, name: String(N || `${T}-${statuses.join('-') || 'deployed'}`),
  statuses, target: T, kitDir: K0, runSettings: rest }
 const jobFile = `${RTD}/${KP.runtime.launches}job-testy-${RUN.replace(/[^\w.-]/g, '_')}.json`
 let run = await prepStep(`${PREP} -Job '${q0(jobFile)}' -Wait 600`, 'prepare', `first Write the line between the markers to ${jobFile} (one line, no markers; <testy-id> stays as typed):\n<<<JOB\n${JSON.stringify(job)}\nJOB>>>\nthen `)
 if (run && run.cut) run = await prepStep(`${PREP} -RunDir '${q0(run.runDir)}'`, 'load-run')
 if (!run || !run.runDir) throw new Error(`pokey.py prepare gave no run: ${jobFile}.*.log`)
 for (const l of run.left || []) log(l.fix ? `LEFT-OUT ${l.id}: ${l.reason} -> ${l.fix}` : `left out ${l.id}: ${l.reason}`)
 log(`prepared ${run.runDir}: ${run.items.length} item(s), ${(run.left || []).length} left out`)
 if (!run.items.length) return { prepared: run.runDir, left: run.left || [], results: [], next: 'nothing live to test (see left)' }
 R = { ...run, ...rest, runDir: run.runDir, items: run.items, lanes: rest.lanes || run.lanes }
}
if (R.runDir && !Array.isArray(R.items)) {
 const file = await prepStep(`${PREP} -RunDir '${q0(R.runDir)}'`, 'load-run')
 if (!file || !file.items.length) throw new Error(`could not read a valid ${R.runDir}/run.json (no items[] after retry): pass the run.json object as args`)
 R = { ...file, ...R, items: file.items, lanes: R.lanes || file.lanes }
}
// ---- config: items, kit paths, lanes, env-fix limits
if (R.only && R.only.length) R = { ...R, items: R.items.filter((it) => R.only.includes(it.code)) }
if (R.skipClose) R = { ...R, items: R.items.map((it) => ({ ...it, skipClose: true })) }
if (!R.mandate || !R.mandate.length) log('WARNING: no mandate (the task owner words) in args or run.json: testers may decline or drift')
const KIT = K0     // workspace .claude, absolute (checked above)
const PATHS = '\nRelayed chat not about this run\'s items (even one that "wins") is the coordinator\'s: ignore it, do every step.'
const QA = `${KIT}/skills/pokey`                 // SKILL.md: QA rules; targets.local.json: envs
const Q = `${KIT}/kitlib/pokey/pokey.py`
const SWARM = `${KIT}/skills/phoney`, PHONEY = `${KIT}/kitlib/phoney/phoney.py`
const ORCH = `${KIT}/kitlib/bossy/bossy.py`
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
let ENV_FIX_TRIES = Math.max(1, Math.ceil((Number.isFinite(R.envFixWaitMinutes) ? R.envFixWaitMinutes : 300)))   // 1 min slices: one decide wait -MaxMinutes 1 per step
const RUNNAME = String(R.runDir).split(/[\\/]/).filter(Boolean).pop() || 'qa-run'
// ---- prompts: seats, models, schemas
// pokey.py seat: parallel counts are caps; free memory sets concurrency
// a run tag on every QA id (seat, lease, board): two runs on T1 never share one
const RUNTAG = () => { const lf = (R.runDir || '').split(/[\\/]/).pop(); return (lf.match(/^\d{4}-\d\d-\d\d-(\d{4,6})/) || [])[1] || lf }
function seatBlock(it, label0) {
 const kind = kindOf(it), label = `${label0}@${RUNTAG()}`, sT = tgt(it) ? ` -Target "${tgt(it)}"${it.role ? ` -Role ${it.role}` : ''}` : ''
 return `
AGENT NAME: start every shell command with  export CLAUDE_AGENT='${label}' KIT_QA_TARGETS='${[tgt(it), ...[].concat(R.alsoTargets || [])].filter(Boolean).join(',')}';
SEAT, your FIRST command (pokey step 1; SEAT_USER: "Shared environment"): ${PY} ${Q} seat acquire -Agent "${label}" -Kind ${kind} -RunDir "${R.runDir}" -Code ${it.code} -Owner ${OWNER}${sT}
 exit 4: run it again until 0. exit 3 / "ALREADY": stop, return { code: "${it.code}", skipped: true, reason: "<its ALREADY line>", checks: [] }.
 LAST command (also on errors): ${PY} ${Q} seat release -Agent "${label}"`
}
const modelFor = (it) => ({ model: it.model || MODELS.test, ...(it.effort ? { effort: it.effort } : {}) })

const CHECKS_SCHEMA = {
 type: 'object',
 properties: {
  code: _S,
  skipped: dsc('true ONLY when seat acquire answered ALREADY', _B),
  reason: dsc('skipped only: the ALREADY line', _S),
  checks: {
   type: 'array',
   items: {
    type: 'object',
    properties: {
     id: dsc('check id as in the guide; X1, X2 ... for defects found off-script'),
     case: dsc('variants of one guide row (V1, V2): that row id (pokey step 3)'),
     subtask_id: dsc('tracker id of the task this check belongs to'),
     screen: _S,
     result: { type: 'string', enum: ['PASS', 'PASS_WITH_NOTE', 'FAIL', 'NOT_TESTED', 'OUT_OF_SCOPE', 'PENDING'] },
     defect: { type: 'string', enum: ['own', 'new'], description: 'FAIL only (pokey tester step 5)' },
     knownBug: dsc('FAIL only: the open task already tracking this defect (pokey step 5)'),
     signature: dsc('new defect: file:line, exact error text or URL pattern (the open collector [Bug] dedupes on it)'),
     cause: { type: 'string', enum: ['no-mail-sandbox', 'phone-only', 'undeployed', 'env-data', 'tool-down'], description: 'NOT_TESTED only: why' },
     env_fix: dsc('NOT_TESTED: the exact blocker + what unblocks it, by whom'),
     what_was_done: _S,
     observed: dsc('what you saw; for FAIL the failing call (method, URL, status, body excerpt) or message'),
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
const VERIFY_SCHEMA = { type: 'object', properties: { verdicts: { type: 'array', items: { type: 'object', properties: { id: _S,
 outcome: { type: 'string', enum: ['confirmed', 'refuted', 'inconclusive'], description: 'lead.md "Verify verdicts"' },
 attempts: dsc('how many times you ran the check', _I), observed: _S, evidence: _SA,
 basis: dsc('_verify evidence files, the log window read (UTC), or the code path (file:line); none'),
 knownBug: dsc('confirmed FAIL an open, untested task tracks: its id; empty = keep the class'),
 defect: { type: 'string', enum: ['own', 'new', ''], description: 'confirmed FAIL: own = the task\'s own expected behaviour, new = another defect; empty = keep' } },
 required: ['id', 'outcome', 'attempts', 'observed', 'evidence', 'basis'] } } }, required: ['verdicts'] }
const AUDIT_SCHEMA = { type: 'object', properties: {
 reclassify: { type: 'array', items: { type: 'object', properties: { id: _S, defect: _B,
  notExercised: dsc('part of Expected never exercised', _B),
  unreachable: dsc('with notExercised: its screen/endpoint is missing (-> FAIL)', _B),
  own: dsc('with defect: the task\'s own expected behaviour', _B),
  part: dsc('with notExercised: that part of Expected'),
  reason: _S }, required: ['id', 'defect', 'reason'] } },
 newDefects: { type: 'array', items: { type: 'object', properties: { own: dsc('on the task\'s own changed screen/endpoint', _B), screen: _S, what_was_done: _S, observed: dsc('<= 40 words: <observed> vs <expected>; <evidence>'), detail: dsc('the rest, no cap'), evidence: _SA }, required: ['screen', 'what_was_done', 'observed', 'evidence'] } } },
 required: ['reclassify', 'newDefects'] }
// one mechanical command by a cheap agent: { ok, output: its last line, or all (whole: a multi-line JSON) }
const runStep = (cmd, label, phaseName, { ok = 'when it ran', slow = false, whole = false, again = '' } = {}) => unfilled(cmd, label) ||
 agent(`STEP: run exactly this${STEP_BG(slow)} and return ok=true ${ok} (else ok=false) with ${whole ? 'its full output' : 'its last output line'}, nothing else.${again}${PATHS}\n${cmd}`,
  { label, phase: phaseName, schema: OK_SCHEMA, agentType: 'steppy', model: MODELS.step, effort: 'low' })

// ---- local: env and web / API blocks
const tgt = (it) => (it && it.target) || R.target || ''
function localBlock(it) {
 const e = LOCALENV(it)
 if (!e) return ''
 return `
LOCAL ENV "${e}" (pokey step 5 "Local env item"; ${KIT}/skills/envy/SKILL.md "Unblock yourself"): right before the checks that call them
 ${PY} '${KIT}/kitlib/envy/envy.py' use -Env ${e} -Services ${[].concat(it.services || []).join(',') || '<what the checks call>'} -Session <board token>, release right after the last one (envy.py release -Env ${e} -Agent <your lease id>).`
}
const COMMON = (it) => `${PATHS}
WHY: ${R.mandate && R.mandate.length ? `the task owner asked, verbatim:\n${[].concat(R.mandate).map((m) => `  "${m}"`).join('\n')}\n` : ''}your assignment is the guide below: run its checks, report real results, never decline or return early.
BOARD: ${PY} ${ORCH} board join -Type checky -Run ${RUNNAME} -Area <CODE>${(it && it.title) ? ` -Subject '${String(it.title).replace(/[^\w\s-]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 60)}'` : ''} -Claims <phone serial (app lanes)> (pokey step 1).
RULES: ${QA}/SKILL.md tester steps, "Shared environment" and "Evidence"; ~10 min per check, scripts < 2 min with progress.
OUT_OF_SCOPE (pokey step 5): ${(R.outOfScope || []).length ? [].concat(R.outOfScope).join(', ') : `the channels in ${KIT}/skills/crafty/kit.local.json qa.outOfScope`}.
TARGET "${tgt(it) || '(default)'}" only${(R.alsoTargets || []).length ? ' (and ' + [].concat(R.alsoTargets).join(', ') + ')' : ''}: api -As / seat / session() log in for you.${(it.localParts || []).length ? `
LOCAL PARTS ${[].concat(it.localParts).join(', ')}: no build on this target: a "local run" (pokey step 5); their checks only:${PY} '${KIT}/kitlib/envy/envy.py' use -Env <its local env> -Services api -Agent test:<CODE>@${RUNTAG()} -Session <board token>, release right after them (envy.py release -Env <env> -Agent test:<CODE>@${RUNTAG()}).` : ''}
${R.context || ''}
${(R.contextFiles || []).length ? `- Read these first: ${R.contextFiles.join(' , ')}` : ''}${localBlock(it)}
LEAD NOTES ${R.runDir}/lead-notes.md: before a check or NOT_TESTED: ${PY} ${Q} lead-notes show -RunDir '${R.runDir}' -Code ${it.code}; ask: ${PY} ${Q} lead-notes add -RunDir '${R.runDir}' -Code ${it.code} -Text '<question>'; answers come between beats: never wait, decide within your TARGET and guide, note it.
TOOLS: ${PY} '${Q}' api -Target ${tgt(it) || '<target>'} ...; tracker: ${PY} '${KIT}/kitlib/crafty/crafty.py' tracker view|comments <id>.`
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
  ${PY} '${PHONEY}' acquire -Agent ${LEASE(L)} -Lane ${L.name}   ...   ${PY} '${PHONEY}' release -Agent ${LEASE(L)}
  every command starts with export ANDROID_SERIAL='${L.serial}';
- UI: ${PY} ${Q} ui <verb> (pokey step 3). Data prefix "QA-L${L.n}-<CODE>"; environment-wide settings only via the API (PASS_WITH_NOTE).`
}
const API = `
API-ONLY LANE: pokey.py api only (pokey step 3), request / response evidence per check; a doc row with UI steps: NOT_TESTED tool-down naming the lane it needs; "No UI trigger": its log excerpt.`

// an item's lane (default: the first qa.lanes entry); a devices lane: one item per device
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
const CHECK = (it, extra = '') => `${PY} '${Q}' finalize -RunDir '${R.runDir}' -Code ${it.code} -Check -FixNames${extra}`
const BG_RUN = 'Both runs: run_in_background, then Read its output file until the last line is EXIT=<n> (a 600 s foreground wait is denied).'
const CHECK_FAILS ='EXIT=1 (+ a FAILED line: it crashed, read the error) = a problem it names (a doc row no check covers: give a check its row id or case; a doc check without a screenshot: capture it from the UI)'

let PLANJ = null
const planBlock = (it) => { const t = PLANJ && (PLANJ.tasks || []).find((x) => x.code === it.code); return t ? `PLAN: about ${Math.round(t.p50)} min (p90 ${Math.round(t.p90)}) for ${t.checks} checks. Fastest safe path: ${(PLANJ.levers || []).slice(0, 2).join('; ')}. Past the p90 with checks left: NOT_TESTED with their cause, not running on.` : '' }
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
LAST STEP (pokey step 6): that result, schema keys only, as ${outDir(it)}/${it.scoped ? 'results-retry.json' : 'results.json'} (Write tool), then
 ${CHECK(it, it.scoped ? ' -Results results-retry.json' : '')} until exit 0 (publishes nothing; ${CHECK_FAILS}).
 Return the checks as the file now has them (fixed names).${it.scoped ? `
 Never write ${outDir(it)}/results.json: it holds the other checks of this item.` : ''}

PROGRESS: each check:${PY} ${ORCH} board beat -Session <token> -Status 'check <id> (<n>/<total>)'; waiting on a lane or
 the local env (phoney.py / envy.py status name the holder): -Status 'waiting for <resource> held by <holder>'.
NON-NEGOTIABLE: no time limit: "no time" / "not executed" are never NOT_TESTED reasons; an early return is re-run.`
}

function auditPrompt(it, res) {
 const notes = res.checks.filter((c) => c.result === 'PASS_WITH_NOTE').map((c) => `- ${c.id} (${c.screen}): ${c.observed}`).join('\n')
 const finds = (res.findings || []).map((f, i) => `- F${i + 1}: ${f}`).join('\n')
 return `You are checky (role verify: the note audit): catch real defects hidden in notes. Package ${it.code} (${it.title}).${PATHS}
Rules: ${KIT}/skills/checky/references/lead.md "Note audit" (read it first; evidence in ${outDir(it)}/shots|evidence).
${R.tracker && R.tracker.parent ? `- Skip issues already tracked by a [Bug] task under ${R.tracker.parent} (${PY} '${KIT}/kitlib/crafty/crafty.py' tracker view ${R.tracker.parent}).` : ''}
PASS_WITH_NOTE checks:
${notes || '(none)'}

Findings:
${finds || '(none)'}`
}

// ---- verify: retries, verify and final prompts
// the tester's count, else 5 for flaky-looking FAILs (qa.intermittentRx)
let INTERMITTENT = /time[d ]?out|took too long|\b50[234]\b|cold[- ]start|stall|intermittent|flak|busy|rate[- ]limit/i
function attemptsNeeded(c) {
 return Math.max(c.attempts || 1, INTERMITTENT.test(`${c.observed || ''} ${c.what_was_done || ''}`) ? 5 : 1)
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
  if (Object.keys(d).length) set[c.id] = d
 }
 for (const k of ['findings', 'setup_changes', 'data_created']) if (!same(res[k] || [], (written && written[k]) || [])) top[k] = res[k] || []
 const p = { ...(Object.keys(set).length ? { set } : {}), ...(add.length ? { add } : {}), ...(Object.keys(top).length ? { top } : {}) }
 // file: inline hits the command cap
 const pf = `${R.runDir}/${res.code}/results-patch.json`
 return Object.keys(p).length ? `Write the line between the markers to ${pf} with the Write tool, byte for byte (one line, no markers):\n<<<PATCH\n${JSON.stringify(p)}\nPATCH>>>\nthen run exactly: ${PY} '${Q}' results patch -RunDir '${R.runDir}' -Code ${res.code} -File '${pf}'` : ''
}
function finalPrompt(it, res, written) {
 const patch = resultsPatch(written, res)
 return `STEP (checky, role lead): publish the test results of package ${it.code}.${PATHS}
1. ${patch ? `The workflow's changes to ${outDir(it)}/results.json (never rewrite that file): ${patch}` : `${outDir(it)}/results.json is final: nothing to change.`}
2. Run in Bash: ${CHECK(it, ` -ExpectChecks ${res.checks.length}`)} (publishes nothing). ${CHECK_FAILS}, or a count
 other than sent: fix that data (step 3) and re-run it until exit 0.
 Then: ${PY} '${Q}' finalize -RunDir '${R.runDir}' -Code ${it.code} -ExpectChecks ${res.checks.length} (EXIT=0 = published).
 ${BG_RUN}
Read with limit, Grep; no poll loop, no turn end before finalize exits. Patch REFUSED: rerun once.
3. If it errors, fix only data problems in results.json (drop a missing evidence name, suffix a duplicate id, shorten the field a PROSE or prose-check line names: same facts, fewer words) and run it once more. Don't edit pokey.py.
Return ok=true/false and the script's output.`
}

// ---- run-item: one guide end to end
// NOT_TESTED: stronger retry, then ENV-FIX (local) or failedTesting (shared env)
const retryable = (c) => c.result === 'NOT_TESTED'
const mergeFindings = (r1, r2) => [...new Set([...(r1.findings || []), ...(r2.findings || [])])]
const ntShare = (r) => (r && r.checks.length ? r.checks.filter(retryable).length / r.checks.length : 1)
const retryIds = (r) => [...new Set(r.checks.filter(retryable).map((c) => c.guideId || c.id))]
const tag = (L) => (L ? '@' + L.name : '')
// a retry's results replace the NOT_TESTED checks it ran (still blocked: its env_fix)
// verify: '<status> | <re-test> | <note audit>' (pokey.py VerifyStatus reads the status)
const vJoin = (...parts) => parts.filter(Boolean).join(' | ')
const ends = (t) => (t = String(t || '').trim(), !t || /[.!?]$/.test(t) ? t : `${t}.`)   // added text starts its own sentence (prose cap per sentence)
const maxX = (cs) => Math.max(0, ...cs.map((c) => +((/^X(\d+)$/.exec(c.id) || [])[1] || 0)))
const asWritten = (cs) => { for (const c of cs || []) if (c.notAsWritten && /^PASS/.test(c.result)) Object.assign(c, { result: 'NOT_TESTED', cause: 'env-data', env_fix: `ran differently from its row (${c.notAsWritten}): a retest runs it as written` }) }   // unproven, never PASS (owner 2026-12-14)
function adoptRetry(res, retry, note) {
 asWritten(retry && retry.checks)
 for (const c2 of (retry && !retry.skipped && retry.checks) || []) {
  const i = res.checks.findIndex((c) => (c.id === c2.id || c.guideId === c2.id) && c.result === 'NOT_TESTED')
  if (i >= 0 && c2.result === 'NOT_TESTED' && c2.env_fix) res.checks[i].env_fix = c2.env_fix
  const taken = res.checks.some((c) => c.id === c2.id || c.guideId === c2.id)   // a retry's own new defect stays (T3 X1/X2 lost 2026-12-09)
  if (i < 0 && c2.result === 'FAIL') { res.checks.push({ ...c2, id: taken ? `X${maxX(res.checks) + 1}` : c2.id, observed: `${c2.observed} (${note}${taken && !/^X\d+$/.test(c2.id) ? `; contradicts ${c2.id}` : ''})` }); continue }
  if (i < 0 || c2.result === 'NOT_TESTED') continue
  res.checks[i] = { notAsWritten: '', ...c2, id: res.checks[i].id, observed: `${c2.observed} (${note})`, firstAttempt: res.checks[i].observed }
 }
}

async function runItem(it, idx, L) {
 const phase = 'Test'
 let retried = false
 const tester = (lb, ph = phase, m = modelFor(it)) => ({ label: `${lb}:${it.code}${tag(L)}`, phase: ph, schema: CHECKS_SCHEMA, ...m }), strong = () => ({ model: MODELS.retest || undefined, effort: MODELS.retestEffort || 'high' })
 const closer = (lb, m, e = { effort: 'low' }) => ({ label: `${lb}:${it.code}`, phase: 'Close', schema: OK_SCHEMA, ...m, ...e })
 let res = await agent(testPrompt(it, L), { ...tester('test'), agentType: 'checky' })
 const skipWhy = (r) => String((r && r.reason) || '').trim()
 if (res && res.skipped && !skipWhy(res)) { say(it, 'REFUSED skipped with no reason (the ALREADY line): one fresh tester'); res = await agent(testPrompt(it, L), { ...tester('test-retry'), agentType: 'checky' }) }
 if (res && res.skipped) { if (!skipWhy(res)) return { code: it.code, error: 'skipped twice with no reason: no ALREADY line' }; say(it, `skipped: ${skipWhy(res)}`); return { code: it.code, skipped: true, reason: skipWhy(res) } }
 let written = res && JSON.parse(JSON.stringify(res))   // what results.json holds (scoped testers write results-retry.json)
 for (let h = 0; res && res.handoff && h < 3; h++) {   // budget handoff -> a fresh tester
  say(it, `HANDOFF at its budget (${res.handoff}): a fresh tester continues`)
  const more = await agent(testPrompt({ ...it, scoped: true }, L) + `\nHANDOFF: the last tester hit its budget; read its resume brief ${res.handoff} first, test only the checks it lists as left.`, { ...tester('handoff'), agentType: 'checky' })
  res = more && !more.skipped ? { ...res, handoff: more.handoff || '', checks: [...res.checks.filter((c) => !more.checks.some((m) => m.id === c.id)), ...more.checks], findings: mergeFindings(res, more) } : { ...res, handoff: '' }
 }
 if (RETEST && (!res || ntShare(res) > 0.25) && !(await late(phase))) {   // steps.test.retestUntested
  say(it, `${res ? Math.round(ntShare(res) * 100) + '% NOT_TESTED' : 'no result'} — re-running${res ? ' only those' : ''}`)
  // owner 2026-11-19: a retest re-runs only NOT_TESTED checks
  const open = res ? retryIds(res) : [], full = !open.length   // no result or no checks: the whole guide again
  const prior = full ? '' : `\nA previous attempt left these NOT_TESTED — they MUST now be executed: ${open.join(', ')}. Reuse its valid evidence.`
  const again = await agent(testPrompt(full ? it : { ...it, only: open, scoped: true }, L) + prior, { ...tester('retest'), agentType: 'checky' })
  if (again && !again.skipped && full) { written = JSON.parse(JSON.stringify(again)); res = again }   // an unscoped tester wrote results.json anew
  else if (again && !again.skipped && res) {
   for (const c2 of again.checks || []) {
    const i = res.checks.findIndex((c) => c.id === c2.id)
    if (i < 0) res.checks.push(c2)
    else if (res.checks[i].result === 'NOT_TESTED' && c2.result !== 'NOT_TESTED') res.checks[i] = c2
   }
   res.findings = mergeFindings(res, again)
  }
  retried = true
 }
 if (!res) return { code: it.code, error: 'test agent returned nothing' }
 res.code = it.code
 res.checks = uniq(res.checks)   // unique ids before audit/verify (a shared id shares one verdict)
 asWritten(res.checks)

 // Note audit: defects hidden in notes become FAIL (own, or new X checks)
 if (AUDIT && (res.checks.some((c) => c.result === 'PASS_WITH_NOTE') || (res.findings || []).length)) {
  const a = await agent(auditPrompt(it, res), { label: `audit:${it.code}`, phase: 'Verify', schema: AUDIT_SCHEMA, agentType: 'checky', ...pick('audit') })
  for (const d of (a && a.reclassify) || []) {
   const c = res.checks.find((x) => x.id === d.id)
   if (c && d.defect && c.result === 'PASS_WITH_NOTE') { c.result = 'FAIL'; c.defect = d.own === false ? 'new' : 'own'; c.verify = vJoin(c.verify, `Note audit: a defect, not a note: ${d.reason}`) }
   else if (c && d.notExercised) {
    // NOT EXERCISED: untested Expected -> check <id>n (NOT_TESTED; FAIL if unreachable)
    let nid = `${c.id}n`, k = 1
    while (res.checks.some((x) => x.id === nid)) nid = `${c.id}n${++k}`
    res.checks.push({ id: nid, subtask_id: c.subtask_id, screen: c.screen, result: d.unreachable ? 'FAIL' : 'NOT_TESTED', ...(d.unreachable ? { defect: 'own' } : { cause: 'env-data', env_fix: `${d.part || d.reason}: a retest runs this part` }),
     what_was_done: `Split from ${c.id} by the note audit: this part of its Expected was never exercised: ${d.part || '(see reason)'}`,
     observed: `${d.unreachable ? 'The screen/endpoint this part needs was missing or unreachable' : 'Not exercised by the tester'}: ${d.reason}`, evidence: [] })
    c.verify = vJoin(c.verify, `Note audit: the unexercised part moved to ${nid}`)
   }
  }
  let n = maxX(res.checks)
  for (const d of (a && a.newDefects) || []) {
   res.checks.push({ id: `X${++n}`, subtask_id: ((it.subtasks || [])[0] || {}).id || '', screen: d.screen, result: 'FAIL', defect: d.own ? 'own' : 'new', what_was_done: d.what_was_done, observed: d.observed, verify: vJoin('Note audit: raised this new defect', d.detail), evidence: d.evidence || [] })
  }
  if (a) say(it, `audit -> ${(a.reclassify || []).filter((d) => d.defect).length} note(s) reclassified, ${(a.reclassify || []).filter((d) => !d.defect && d.notExercised).length} not exercised, ${(a.newDefects || []).length} new defect(s)`)
 }

 // Stronger retry (owner rule): ONE scoped MODELS.retest attempt before the result rule
 const blocked = res.checks.filter(retryable)
 if (blocked.length && STRONG && !(await late('Verify'))) {
  say(it, `${blocked.length} check(s) NOT_TESTED -> one retry on ${MODELS.retest || 'the session model'} (${blocked.map((c) => c.id).join(', ')})`)
  const why = blocked.map((c) => `- ${c.id} (${c.screen}): blocked by ${c.cause || 'unknown'}: ${c.observed}`).join('\n')
  const r2 = await agent(testPrompt({ ...it, only: retryIds(res), scoped: true }, L) +
   `\nSTRONGER RETRY: a first tester could not complete these checks. What blocked it:\n${why}\nWork around each blocker (${KIT}/skills/checky/references/lead.md "Stronger retry") and execute the check.`,
   { ...tester('retest-strong', 'Verify', strong()), agentType: 'checky' })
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
  let ans = null, w = { output: 'PENDING ' }, bad = 0
  for (let t = 0; t < ENV_FIX_TRIES && !ans && /PENDING /.test(w.output); t++) {
   w = (await runStep(`${PY} ${ORCH} decide wait -Id ${id} -MaxMinutes 1`, `envfix-wait:${it.code}`, 'Verify', { ok: 'when it prints ANSWERED', again: ' On PENDING, return that line at once: never rerun the command (the workflow loop reruns it).' })) || { output: '-' }   // foreground: the guard blocks a background poll loop
   if (w.ok) ans = w.output
   else if (!/PENDING /.test(w.output) && bad++ < 2) w = { output: 'PENDING ' }   // a failed step: tried twice more
  }
  envFix = { id, cycles: cyc, state: !ans ? (/PENDING /.test(w.output) ? 'no answer' : `wait failed: ${String(w.output).slice(-99)}`) : /:\s*cannot\b/i.test(ans) ? 'coordinator cannot' : 'fixed', answer: ans || '' }
  if (envFix.state !== 'fixed') break
  const r3 = await agent(testPrompt({ ...it, only: retryIds(res), scoped: true }, L) +
   `\nENV FIX DONE: the coordinator fixed the local env for these checks (${id}): ${ans}\nExecute each check now.`,
   { ...tester('envfix-retest', 'Verify', strong()), agentType: 'checky' })
  adoptRetry(res, r3, `after ENV-FIX ${id}`)
  retried = true
 }
 if (await late('Verify')) for (const c of res.checks.filter(retryable)) c.observed = `${c.observed} (run time cap: not retried)`
 const broken = ntShare(res) > 0.5 && !LOCALENV(it) ? `${Math.round(ntShare(res) * 100)}% NOT_TESTED after the stronger retry on a shared env: a broken run, not a verdict - results held, the coordinator decides (retest or close)` : ''
 if (broken) say(it, broken)   // held below
 const envFixOpen = !!LOCALENV(it) && res.checks.some(retryable)
 if (envFixOpen) say(it, `ENV-FIX UNRESOLVED (${envFix ? `${envFix.state}, ${envFix.cycles} cycle(s)` : 'no cycle'}): results held, not failedTesting - the coordinator decides (bossy E4)`)
 const fails = res.checks.filter((c) => c.result === 'FAIL')
 const capped = fails.length && VERIFY && await late('Verify')
 if (fails.length && (!VERIFY || capped)) for (const c of fails) c.verify = vJoin(`not re-tested (${capped ? 'run time cap' : 'steps.test.verify off'})`, c.verify)
 if (fails.length && VERIFY && !capped) {
  const v = await agent(verifyPrompt(it, fails, L), { label: `verify:${it.code}${tag(L)}`, phase: 'Verify', schema: VERIFY_SCHEMA, agentType: 'checky', ...pick('verify'), ...(it.effort ? { effort: it.effort } : {}) })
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
   // re-test + audit text in verify (outside the Results cell); observed stays within the note cap
   const audit = c.verify
   if (outcome === 'confirmed' && String(x.knownBug || '').trim()) c.knownBug = String(x.knownBug).trim()   // pokey finalize checks the id exists
   if (outcome === 'confirmed' && ['own', 'new'].includes(x.defect)) c.defect = x.defect   // the verifier corrects the class
   if (outcome === 'confirmed') c.verify = vJoin('confirmed', x.observed, audit)   // the status and the report's "Independent re-test" label say it
   else if (outcome === 'inconclusive') c.verify = vJoin('inconclusive', `Conditions not recreated. ${x.observed}`, audit)
   else if (firstEv) { c.verify = vJoin('not reproduced (flaky)', `An independent re-test under the same conditions did not reproduce it; the first run's evidence stands. Re-test: ${x.observed}`, audit); c.flaky = true }
   else { delete c.knownBug; c.verify = vJoin('not reproduced', `Re-test: ${x.observed}`, `First run: ${c.observed}`, audit); c.result = 'PASS_WITH_NOTE'; c.observed = 'First run reported a failure with no saved evidence; an independent re-test under the same conditions did not reproduce it.' }   // knownBug: FAIL only
  }
 }
 const n = (k) => res.checks.filter((c) => c.result === k).length
 const line =`${it.code}: pass ${n('PASS') + n('PASS_WITH_NOTE')}/${res.checks.length - n('OUT_OF_SCOPE')}, fail ${n('FAIL')}, not tested ${n('NOT_TESTED')}, out of scope ${n('OUT_OF_SCOPE')}, pending ${n('PENDING')}`
 const pending = res.checks.filter((c) => c.result === 'PENDING').map((c) => c.id), holdLocal = envFixOpen &&!res.checks.some((c) => c.result === 'FAIL' && c.defect !== 'new' && !c.knownBug)
 if (it.skipClose || holdLocal || broken) {
  // verdicts stay on disk for the lead (finalize -Code); held.json tells supervise + workers
  const why = (broken || (holdLocal ? `local env: checks still NOT_TESTED after ENV-FIX (${envFix ? `${envFix.id || '-'} ${envFix.state}` : 'none raised'}): the coordinator fixes the env + pokey.py retest (never failedTesting)` : 'publish left to the lead (skipClose)')) +
   res.checks.filter(retryable).map((c) => `; ${c.id} ${c.screen}: ${c.env_fix || c.observed}`).join('').replace(/\s+/g, ' ').slice(0, 900)
  const patch = resultsPatch(written, res)
  await agent(`STEP (checky, role lead): ${patch ? `first ${patch}\nThen ` : ''}run these in Bash, exactly as given, then return ok=true with their output.
${PY} '${Q}' results hold -RunDir '${R.runDir}' -Code ${it.code} -Why '${q0(why)}' -Summary '${q0(line)}'${envFix ? ` -EnvFix '${q0(JSON.stringify(envFix))}'` : ''}
${CHECK(it, ` -ExpectChecks ${res.checks.length}`)} (publishes nothing). Exit 1: still ok=true with that output (the lead fixes it).`,
   { ...closer('hold', pick('hold')), agentType: 'checky' })
  log(`${line} (results saved; ${broken ? 'broken run: the coordinator decides' : holdLocal ? 'ENV-FIX unresolved: the coordinator decides' : 'publish left to the lead'})`)
  return { code: it.code, summary: line, result: res, eventful: true, envFix, envFixOpen: holdLocal, pending }
 }
 let fin = await agent(finalPrompt(it, res, written), { ...closer('close', pick('close')), agentType: 'checky' })
 if (!(fin && fin.ok)) fin = await agent(`RELAUNCH: ${PY} ${K0}/kitlib/crafty/crafty.py checkpoint -Agent <your RUN-ID> -Read first.\n${finalPrompt(it, res, written)}`, { ...closer('close-retry', { model: MODELS.stepRetry }, {}), agentType: 'checky' })
 log(line + (fin && fin.ok ? '' : ' [NOT PUBLISHED - the coordinator runs pokey.py finalize for it (pokey L3)]'))
 const eventful = retried || n('FAIL') > 0 || n('NOT_TESTED') > 0 || res.checks.some((c) => /Note audit|not reproduce|inconclusive/.test(`${c.observed || ''} ${c.verify || ''}`)) || !(fin && fin.ok)
 return { code: it.code, summary: line, finalize: fin, eventful, envFix, unpublished: !(fin && fin.ok), result: fin && fin.ok ? undefined : res, pending }
}

// ---- pool: one worker per slot
// web and API pools run in parallel; app guides run one per phone
async function pool(list, size, offset, deviceOf) {
 const out = []
 let next = 0
 const worker = async (w) => {
  while (next < list.length) {
   const k = next++
   if (!(await gate('Test'))) { STOPPED.push(list[k].code); continue }
   out[k] = await runItem(list[k], offset + k, deviceOf ? deviceOf(w) : null).catch((e) => ({ code: list[k].code, error: String(e) }))
  }
  // app lane done: every lease of its id goes (phone unless someone waits, env, GPU, builds, tabs)
  const L = deviceOf ? deviceOf(w) : null
  if (L && L.name) {
   await runStep(`${PY} ${ORCH} release -Agent '${LEASE(L)}' -Reason 'agent finished'`, `release:${L.name}`, 'Close').catch(() => null)
   log(`lane ${L.name} (${L.serial}) released`)
  }
 }
 await Promise.all(Array.from({ length: Math.max(1, Math.min(size, list.length)) }, (_, w) => worker(w)))
 return out
}

// ---- budget: batch, plan cap, stop line
// BUDGET: over the cap -> refused + split; at stopAt no new item, rest -> next
const BATCH = R.batch > 0 && R.items.length > R.batch ? R.batch : 0
const LATER = BATCH ? R.items.slice(BATCH).map((it) => it.code) : [], STOPPED = []
if (BATCH) R = { ...R, items: R.items.slice(0, BATCH) }
const BUD = { cap: 0, estimate: 0, stopAt: 0.8, spent: 0, guess: 0, stop: false, unit: 0 }
const PLAN = [...R.items.map((it) => `checky/${it.model || PM('test')}:1,checky/${PM('verify')}:1,step/${PM('close')}:1,item:1`), `step/${PM('step')}:6,kitty/${PM('learn')}:1`].join(',')
const REC = await recordArgs(RUN, R.runDir, 'Test', PLAN)
takeConfig(REC); takeSteps(jl('CONFIG', REC))
if (/^STEPS REFUSED/m.test(REC)) throw new Error(`testy.js: ${REC.match(/^STEPS REFUSED .*$/gm).join('; ')}: not started (a class b override needs args.stepsDecision)`)
Object.assign(BUD, jl('BUDGET', REC)); BUD.unit = BUD.estimate / R.items.length
// launch -Self PLAN <json>: order, pool, budget = p90 + margin; none: old limits
PLANJ = jl('PLAN', REC) || null
if (PLANJ) {
 log(`${PLANJ.line || (/^PLAN testy .*$/m.exec(REC) || [''])[0]}`)
 const at = (c) => { const i = (PLANJ.order || []).indexOf(c); return i < 0 ? 9999 : i }
 R = { ...R, items: [...R.items].sort((a, b) => at(a.code) - at(b.code)) }
}
// the caller's run options carry into next (a short-form call reads the rest from run.json)
const OPTS = Object.fromEntries('maxMinutes devices verify learn webParallel apiParallel skipClose context contextFiles outOfScope envFixCycles envFixWaitMinutes alsoTargets'.split(' ').filter((k) => ARGS0[k] !== undefined).map((k) => [k, ARGS0[k]]))
const nextCall = (only, extra) => ({ scriptPath: `${KIT}/workflows/testy.js`, args: { runDir: R.runDir, kitDir: K0, ...OPTS, ...(only && { only }), ...(ARGS0.lanes && { lanes: ARGS0.lanes }), ...(ARGS0.instance && { instance: ARGS0.instance }), ...extra } })
if (BUD.cap && BUD.estimate > BUD.stopAt * BUD.cap) {
 const batch = Math.max(1, Math.floor(R.items.length * BUD.stopAt * BUD.cap / BUD.estimate))
 log(`REFUSED: estimate ${BUD.estimate} > ${BUD.stopAt * 100}% of the cap ${BUD.cap}: test ${batch} item(s) per run (args.batch)`)
 return { refused: true, estimate: BUD.estimate, cap: BUD.cap, batch, next: nextCall(ARGS0.only, { batch }) }
}
// run spend (transcripts): gate() near the stop line, once for the outcome
async function measure(phaseName) {
 const r = await runStep(`${PY} ${ORCH} budget -Run '${RUN}' -Json`, 'budget', phaseName).catch(() => null)
 try { const j = JSON.parse(r.output); BUD.spent = j.spent; BUD.min = j.minutes; BUD.guess = 0 } catch (e) {}
}
// wall-clock budget: args.maxMinutes, else plan p90 + margin, else budget.runMinutes
const CAPMIN = +R.maxMinutes || (PLANJ && +PLANJ.budgetMin) || +BUD.runMinutes || 0
let FREE = 0
async function late(ph) {
 if (!CAPMIN || BUD.late) return !!BUD.late
 BUD.m = BUD.m || measure(ph).then(() => { BUD.m = null }); await BUD.m
 if (BUD.min >= CAPMIN && !BUD.late) { BUD.late = true; log(`TIME CAP ${BUD.min}/${CAPMIN} min: no new step; unstarted items -> next`) }
 return !!BUD.late
}
async function gate(phaseName) {   // before a new item; measures only near the stop line
 if (FREE > 0) { FREE--; return true }   // the first wave of a planned run starts at minute 0
 if (await late(phaseName)) return false
 if (BUD.stop || !BUD.cap) return !BUD.stop
 BUD.guess += BUD.unit
 if (BUD.spent + BUD.guess < 0.6 * BUD.stopAt * BUD.cap) return true
 BUD.m = BUD.m || measure(phaseName).then(() => { BUD.m = null })
 await BUD.m
 if (BUD.spent >= BUD.stopAt * BUD.cap && !BUD.stop) { BUD.stop = true; log(`BUDGET: spent ${BUD.spent} of the cap ${BUD.cap}: running items finish, no new one starts; the rest -> next`) }
 return !BUD.stop
}
// ---- run: one pool per qa.lanes lane (parallel), device lanes one item per device (in turn); follow-ups
const LN = Object.keys(QL)
const odd = R.items.filter((it) => !(laneOf(it) in QL))
if (odd.length) throw new Error(`testy.js: unknown lane(s) ${[...new Set(odd.map(laneOf))].join(', ')} (items ${odd.map((it) => it.code).join(', ')}): qa.lanes has ${LN.join(', ')}`)
const lanes = LN.map((n, i) => ({ n, i, c: QL[n], items: R.items.filter((it) => laneOf(it) === n) }))
// a lane's cap: args <lane>Parallel, else qa.lanes.<lane>.parallel, else free RAM, never login count
const CAP = {}
for (const l of lanes.filter((x) => x.items.length > 1 && !x.c.devices && !R[`${x.n}Parallel`] && !x.c.parallel && !(PLANJ && PLANJ.pool && PLANJ.pool[x.n]))) {
 const r = await runStep(`${PY} ${Q} seat capacity -Kind ${l.n}`, `capacity:${l.n}`, 'Test').catch(() => null)
 CAP[l.n] = +((/CAPACITY \S+ (\d+)/.exec((r && r.output) || '') || [])[1]) || 0
}
const par = (l) => R[`${l.n}Parallel`] || l.c.parallel || (PLANJ && PLANJ.pool && PLANJ.pool[l.n]) || CAP[l.n] || 5
const devLanes = lanes.filter((l) => l.c.devices && l.items.length)
if (PLANJ && !R.maxMinutes) FREE = lanes.filter((l) => l.items.length && !(l.c.devices && NODEV)).reduce((a, l) => a + Math.min(l.c.devices ? LANES.length : par(l), l.items.length), 0)   // first-wave gates: no clock read
if (devLanes.length && !LANES.length && !NODEV) throw new Error(`${devLanes.map((l) => l.n).join(', ')} items need args.lanes (one per device + its login; agents lease and boot them) or devices: none`)
log(`verify ${VERIFY ? 'on' : 'off'}, learn ${LEARN}`)
log(`run ${R.runDir}: ${lanes.map((l) => `${l.n} ${l.items.length} (${l.c.devices ? `${LANES.length} devices` : `x${par(l)}`})`).join(', ')}`)

const devicePools = async () => { const out = []; for (const l of NODEV ? [] : devLanes) out.push(...await pool(l.items, LANES.length, l.i * 100, laneFor)); return out }   // in turn: one lease per device
const parts = await Promise.all([...lanes.filter((l) => !l.c.devices && l.items.length).map((l) => pool(l.items, par(l), l.i * 100)), devicePools()])
const all = parts.flat().filter(Boolean)
if (NODEV && devLanes.length) log(`NOT_TESTED (devices none; tasks stay open): ${devLanes.flatMap((l) => l.items.map((it) => it.code)).join(', ')}`)

// follow-ups: PENDING checks -> an item <code><Lane initial> on its followUp lane, in run.json first
const fuLane = (it) => { const t = laneCfg(it).followUp; return t && t in QL ? t : '' }
const pend = all.filter((x) => x.pending && x.pending.length).map((r) => ({ r, it: R.items.find((x) => x.code === r.code) })).filter((p) => p.it)
for (const { r, it } of pend.filter((p) => !fuLane(p.it) || (QL[fuLane(p.it)].devices && !LANES.length))) {
 if (fuLane(it)) log(`${r.code}: PENDING ${r.pending.join(', ')} need a device lane, args.lanes is empty: the task stays open (add lanes, pokey.py retest)`)
 else if (!laneCfg(it).devices) log(`${r.code}: PENDING ${r.pending.join(', ')}: lane ${laneOf(it)} has no followUp lane (qa.lanes): the task stays open (pokey.py retest)`)
}
const followUps = pend.filter((p) => fuLane(p.it) && !(QL[fuLane(p.it)].devices && !LANES.length)).map(({ r, it }) => {
 const t = fuLane(it), code = `${it.code}${t[0].toUpperCase()}`, dev = !!QL[t].devices
 if (R.items.some((x) => x.code === code)) return null
 return { ...it, code, title: `${it.title} — ${t} checks ${r.pending.join(', ')}`, lane: t, only: r.pending,
  taskFiles: [...(it.taskFiles || []), `${outDir(it)}/results.json`],
  extra: `${it.extra || ''} The ${laneOf(it)} pass (${it.code}) left ${r.pending.join(', ')} PENDING for ${dev ? 'a device' : `the ${t} lane`}: test exactly those${dev ? ' on your phone' : ''}.` }
}).filter(Boolean)
if (followUps.length) {
 await agent(`STEP: append these items to "items" of ${R.runDir}/run.json (nothing else changes), one Bash command:
python -X utf8 -c "import json,os,sys;f,n=sys.argv[1:];j=json.load(open(f,encoding='utf-8'));o=j.get('items') or [];h={i.get('code') for i in o};j['items']=o+[x for x in json.loads(n) if x.get('code') not in h];s=json.dumps(j,indent=2,ensure_ascii=False);w=open(f+'.tmp','w',encoding='utf-8');w.write(s);w.close();os.replace(f+'.tmp',f)" '${R.runDir}/run.json' '${q0(JSON.stringify(followUps))}'
Then return ok=true and the list of item codes now in the file.`, { label: 'add-followups', phase: 'Test', schema: OK_SCHEMA, agentType: 'steppy', model: MODELS.step, effort: 'low' })
 log(`follow-ups for PENDING checks: ${followUps.map((f) => `${f.code} (${f.only.join(', ')})`).join('; ')}`)
 for (const [j, t] of [...new Set(followUps.map((f) => f.lane))].entries()) {
  const fl = followUps.filter((f) => f.lane === t)
  all.push(...(await (QL[t].devices ? pool(fl, LANES.length, (LN.length + j) * 100, laneFor) : pool(fl, par({ n: t, c: QL[t] }), (LN.length + j) * 100))).filter(Boolean))
 }
}
await measure('Test')
if (LANES.length) await runStep(`${PY} ${ORCH} release -Agent '${LANES.map(LEASE).join(',')}' -Reason 'agent finished'`, 'release:lanes', 'Close').catch(() => null)   // backstop: idempotent
// seat logins deactivated (a crashed run: bossy.py cleanup)
await runStep(`${PY} ${Q} seat cleanup -RunDir '${R.runDir}'`, 'seat-logins', 'Close').catch(() => null)
// actual vs predicted minutes -> .state/qa-times.jsonl (the next plan learns)
await runStep(`${PY} ${ORCH} plan -Record -RunDir '${R.runDir}'`, 'plan-record', 'Close').catch(() => null)
const made = all.flatMap((r) => (r.result && r.result.data_created) || [])
if (made.length && stepOn('steps.test.dataCleanup', null, 'off')) log(`data cleanup: ${((await agent(`Kind cleanup: drop this run's test data (keep [Bug] evidence).${PATHS}\n${made.slice(0, 200).join('\n')}`, { label: 'data-cleanup', phase: 'Close', schema: OK_SCHEMA, agentType: 'datay' })) || {}).ok ? 'done' : 'open'}`)
log('DONE: ' + all.map((r) => r.summary || (r.skipped ? `${r.code}: skipped (${r.reason || 'other worker'})` : `${r.code}: ${r.error}`)).join(' | '))

// ---- learn: signals for /learny
// LEARN 'auto': only after something eventful; a clean run gets the cleanup
phase('Learn')
// every finished run ends with a retro (bossy E10)
const retroDue = (results) => { log('RETRO DUE: run /learny (bossy E10) once no other workflow of this session runs'); return { results, unpublished: results.filter((r) => r.unpublished || r.error).map((r) => r.code), envFixOpen: results.filter((r) => r.envFixOpen).map((r) => r.code), retroDue: true,
 budget: { cap: BUD.cap, estimate: BUD.estimate, spent: BUD.spent, stopped: BUD.stop, ...(PLANJ && { plan: { wallP50: PLANJ.wallP50, wallP90: PLANJ.wallP90, budgetMin: PLANJ.budgetMin, basis: PLANJ.basis } }), ...(CAPMIN && { minutes: BUD.min, capMinutes: CAPMIN, timeCapped: !!BUD.late }) }, ...(STOPPED.length + LATER.length ? { next: nextCall([...STOPPED, ...LATER]) } : {}) } }
const eventful = all.some((r) => r.error || r.eventful)
if (LEARN === false || (LEARN === 'auto' && !eventful)) {
 if (CLEAN) await runStep(`${PY} ${ORCH} cleanup -Quiet`, 'cleanup', 'Learn')
 log(`learn: skipped (${LEARN === false ? 'steps.test.learn off' : 'auto: clean run'}); cleanup ${CLEAN ? 'ran' : 'off (steps.test.cleanup)'}`)
 return retroDue(all)
}
// signals only: /learny (run after every finished run) turns them into lessons
const learned = await agent(`Kind retro (learn step, your agent file) for this /testy run: -Skill pokey unless another skill's; notable here too: NOT_TESTED causes, audit splits, verify "not reproduced" / "inconclusive"${CLEAN ? `; then ${PY} ${ORCH} cleanup (kit leftovers only): say what it freed` : ''}.${PATHS}
Outcome (JSON):
${JSON.stringify(all).slice(0, 60000)}`, { label: 'learn', phase: 'Learn', schema: LEARN_SCHEMA, agentType: 'kitty', ...pick('learn'), effort: 'low' })
if (learned) log(`learn: ${learned.signals} signal(s)`)
return retroDue(all)
