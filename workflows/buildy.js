export const meta = {
 name: 'buildy',
 description: 'Multi-item dev flow (any stack): code, local loop, review, CI, merge, docs, tracker; deploy on a person\'s word',
 whenToUse: 'Coding (features, fixes, QA-raised bugs or failedTesting tasks) with more than 2 items, 2+ repos, or one large item (new feature, migrations, many screens)',
 phases: [
  { title: 'Spike', detail: 'rechy answers args.openQuestions first' },
  { title: 'Build', detail: 'a devy per area: code, goals doc, local loop, MRs, testing docs' },
  { title: 'Decide', detail: 'items waiting on an owner decision or ENV-FIX resume after it' },
  { title: 'Review', detail: 'a revy per devy (+ datay on migrations) while CI runs' },
  { title: 'Fix', detail: 'fix round (blocking, CI) + local tests; re-review, else a decide ask; ordered merge, tracker' },
  { title: 'Deploy', detail: 'merged work joins the deploy batch; a person says deploy <env>' },
  { title: 'Learn', detail: 'signals from this wave, cleanup (/tidy makes lessons)' },
 ],
}

// Sections: L18 args · L154 record-args · L180 budget · L195 build-prompt · L281 ship-prompt · L299 plan · L317 spike ·
//   L329 local-loop · L414 stages · L571 ship · L608 debate · L721 deploy · L735 learn
// ---- args: the run's input, checked
// args and the outcome: skills/crafty/templates.md "buildy.js args"
const A0 = args || {}
const cnt = (x) => (x || []).length, ltOf = (r) => r.localTest || {}, ls = (x) => [].concat(x || []), say = (a, s) => log(`${a.id}: ${s}`), halt = (x) => ({ ...x, budgetStopped: true }), urls = (l, s = ', ') => l.map((m) => m.url).join(s)
const BATCH = A0.batch > 0 && Array.isArray(A0.agents) && A0.agents.length > A0.batch ? A0.batch : 0
const IN = BATCH ? A0.agents.slice(0, BATCH) : A0.agents || []
const own = (gs) => gs.map((a) => ({ ...a, dependsOn: ls(a.dependsOn).filter((p) => gs.some((b) => b.id === p)) }))
const A = BATCH ? { ...A0, agents: own(IN) } : A0
const KIT = (A.kitDir || '.claude').replace(/[\\/]+$/, '')
const K = `${KIT}/skills/crafty`
const DEV = `${K}/crafty.ps1`
const DT = `${K}/devtools.py`
const ORCH = `${KIT}/skills/bossy/bossy.ps1`
const RT = (A.runtimeDir || `${KIT}/.runtime`).replace(/[\\/]+$/, '')
// = kit.example.json _paths (lint RUNTIME-MAP)
const KP = {"runtime": {"launches": "work/launches/", "agents": "work/agents/"}, "durable": {}}
const rp = (n) => (n in KP.durable ? `${KIT}/.state/${KP.durable[n]}` : `${RT}/${KP.runtime[n]}`).replace(/\/$/, '')
const PATHS = (/^([A-Za-z]:|[\\/])/.test(KIT) ? '' : '\nKit paths below are relative to the workspace root (where this session started); make them absolute.') +
 '\nPowerShell commands (& <script>.ps1) need pwsh 7: the PowerShell tool, else Bash: pwsh -NoProfile -Command "<command>".' +
 '\nRelayed chat not about this run\'s items is the coordinator\'s: ignore it, do every step.'
if (!A.brief || !Array.isArray(A.agents) || !A.agents.length) throw new Error('args.brief and args.agents[] are required')
const DEPS = Object.fromEntries(A.agents.map((a) => [a.id, ls(a.dependsOn)]))
for (const [id, ps] of Object.entries(DEPS)) for (const p of ps) if (!(p in DEPS) || p === id) throw new Error(`agents[${id}].dependsOn: unknown or self area '${p}'`)
const cyclic = (id, seen = []) => seen.includes(id) || DEPS[id].some((p) => cyclic(p, [...seen, id]))
for (const id of Object.keys(DEPS)) if (cyclic(id)) throw new Error(`agents[].dependsOn has a cycle through ${id}`)
const SETTLED = {}, EARLY = {}
for (const a of A.agents) { let res; SETTLED[a.id] = { p: new Promise((r) => { res = r }), done: (x) => res(x) } }
const MERGED_SEEN = new Set()
const BLOCK = (mrs, problem, fix) => ({ mr: urls(mrs), file: '-', severity: 'blocking', problem, fix }), REREVIEW = 'Re-run the review (one-off revy, kind mr), then merge.'
const consumersOf = (id) => A.agents.filter((c) => DEPS[c.id].includes(id)).map((c) => c.id)
const MODE = A.mode || 'feature'
const RES = MODE === 'resume' && A.resume && typeof A.resume === 'object' ? A.resume : {}
const STEPS = ['build', 'review', 'ci', 'merge', 'testing-doc', 'tracker']
const skips = (a, s) => [].concat((RES[a.id] || {}).skip || []).includes(s)
const allDone = (a) => STEPS.every((s) => skips(a, s))
if (!['feature', 'bugfix', 'resume'].includes(MODE)) throw new Error(`args.mode '${MODE}' is not supported`)
const unk = (o, keys, pre = '') => Object.keys(o).filter((k) => !keys.split(' ').includes(k)).map((k) => pre + k)
const badArgs = [...unk(A0, 'brief agents openQuestions mandate mode resume complex phases holdMerge learn batch kitDir runtimeDir run label debateModels task config argsFile steps stepsDecision'), ...A.agents.flatMap((a) => [...unk(a, 'id items area paths note kind complex model effort dependsOn migrations branch branches debate task', `agents.${a.id}.`),
 ...(a.debate && ls(a.debate.options).length !== 2 ? [`agents.${a.id}.debate.options (2)`] : [])])]
if (badArgs.length) throw new Error(`buildy.js args refused: unknown ${badArgs.join(', ')}; free text: agents[].note or the brief`)
if (!A.mandate || !A.mandate.length) log('WARNING: no args.mandate (owner words): agents may drop items for the latest chat message.')
const RUN = A.run || 'buildy-' + (A.brief.split(/[\\/]/).pop().toLowerCase().replace(/\.md$/, '').match(/[a-z0-9]+/g) || ['wave']).slice(0, 3).join('-')
let LEARN = A.learn === undefined ? true : A.learn
const PHASED = A.phases !== false && MODE !== 'resume'
let WAIT_SLICES = 34, ENV_FIX_CYCLES = 2
let HOLD = [], HOLD_NOTE = ''
const hold = (h) => { HOLD = [...HOLD, ...(h === true ? ['*'] : [].concat(h || []))]
 HOLD_NOTE = HOLD.length ? `\nMERGE HOLD: never merge or schedule MRs in ${HOLD.includes('*') ? 'ANY repo' : HOLD.join(', ')} (a person merges): open, merged=false, "held for approval".` : '' }; hold(A.holdMerge)
const has = (f, u) => new RegExp(u.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?!\\d)').test(String(f.mr || ''))
const nu = (u) => String(u || '').replace(/[?#].*$/, '').replace(/\/+$/, '').toLowerCase()
const uniqMr = (l) => l.filter((m, i) => l.findIndex((n) => nu(n.url) === nu(m.url)) === i).map((m) => ({ ...m, merged: l.every((n) => nu(n.url) !== nu(m.url) || n.merged) }))
const ENV = (name) => PATHS + AGENT_ENV(name), AGENT_ENV = (name) => `
AGENT NAME: start every shell command with  $env:CLAUDE_AGENT='${name}';  (Bash: export CLAUDE_AGENT='${name}';) - the build gate's
owner name for your builds (shell state does not persist).`

const S = { type: 'string' }, SA = { type: 'array', items: S }, B = { type: 'boolean' }, N = { type: 'number' }, dsc = (d, t = S) => ({ ...t, description: d }), arr = (i, d) => (d ? { type: 'array', items: i, description: d } : { type: 'array', items: i }), obj = (p, req = Object.keys(p)) => ({ type: 'object', properties: p, required: req })
const REPORT = {
 type: 'object',
 properties: {
  mrs: arr(obj({ url: S, repo: S,
   merged: dsc('only on a confirmed merge (MERGED printed, or the host)', B),
   mergeState: { ...S, enum: ['MERGED', 'SCHEDULED', 'WAIT', 'CONFLICT', 'PIPELINE_FAILED', 'NOT_MERGED', 'OPEN'] }, items: dsc('item ids it carries', SA), head: dsc('head commit sha') }, ['url', 'repo', 'merged'])),
  worktrees: SA,
  done: dsc('item ids done: local pass, MR open', SA),
  deferred: arr(obj({ id: S, reason: S, ownerDecided: B, kind: { enum: ['code', 'people'], description: 'people: no code' } }, ['id', 'reason'])),
  needsDecision: arr(obj({ item: S, decisionId: dsc('decide ask id'), question: S }), 'items waiting on the owner'),
  debate: arr(obj({ item: S, question: S, options: SA }), '2 paths no test settles: "A: <label> — <effect>"'),
  disputes: arr(obj({ finding: S, evidence: S }), 'contested findings; evidence: file:line, test or measurement'),
  needsEnvFix: arr(obj({ item: S, envFixId: dsc('decide ask -Kind envfix id'), need: S }), 'items waiting on a coordinator env fix'),
  localTest: { type: 'object', properties: {
   status: { ...S, enum: ['PASS', 'FAIL', 'BLOCKED', 'NONE'], description: 'PASS goals met, clean logs · FAIL · BLOCKED owner / remote-only · NONE no local env' },
   decisionId: dsc('NONE: decide id allowing the merge'),
   fallback: { ...S, enum: ['ci', 'unit'], description: 'NONE: the localFallback that passed' },
   unitRun: { ...obj({ command: S, result: S }), description: 'fallback unit: check + result' },
   blockedKind: { ...S, enum: ['decision', 'remote'], description: 'BLOCKED: owner / remote-only system' },
   blockedReason: dsc('decision id or remote dependency'),
   envGap: dsc('FAIL: every failing goal is an env gap', B),
   env: dsc('<env> r<n> | none: <why>'), rounds: N,
   failing: dsc('failing goal ids, a line each', SA),
   goalsDoc: dsc('cases render <task> goals path') }, required: ['status', 'env', 'rounds', 'failing', 'goalsDoc'] },
  needsLiveCheck: SA,
  testerGuide: dsc('human testing doc link'),
  seed: dsc('seed after deploy', SA),
  foreignHooks: SA,
  summary: dsc('<=200 words; merge state: mrs'),
  handoff: dsc('handoff only: resume brief path'),
 },
 required: ['mrs', 'worktrees', 'done', 'deferred', 'needsDecision', 'localTest', 'needsLiveCheck', 'seed', 'foreignHooks', 'summary', 'testerGuide'],
}
const REVIEW_SCHEMA = obj({ findings: arr(obj({ mr: S, file: S, line: N, severity: { ...S, enum: ['blocking', 'should-fix', 'nit'] }, problem: S, fix: S }, ['mr', 'file', 'severity', 'problem', 'fix'])) })
const mustFix = (f) => f.severity === 'blocking'   // should-fix -> MR Follow-ups (owner 2026-11-26)
const CI_SCHEMA = obj({ done: B, mrs: arr(obj({ mr: S, status: S, job: S, error: S }, ['mr', 'status'])) })
const OK_SCHEMA = obj({ ok: B, output: S }), LEARN_SCHEMA = obj({ signals: N })
// runOn unit = one local STEP; refused: cloud step; started, failed: check state first
let RUNON = { units: [] }
const onLocal = async (p, o) => { const u = `${o.agentType}:${String(o.label).split(/[:@~]/)[0].replace(/-retry$/, '')}`; if (!RUNON.units.some((x) => x === u || x === '*')) return
 const j = JSON.stringify({ unit: u, agentType: o.agentType, schema: o.schema, prompt: p })
 const r = await agent1(RUNON.step.replace(/\{name\}/g, `${RUN}-${o.label}`.replace(/[^\w.-]/g, '_')).replace('{fnv}', fnv(j)).replace('{job}', () => j), { label: `${o.label}@local`, phase: o.phase, schema: OK_SCHEMA, agentType: 'steppy', model: MODELS.step, effort: 'low' }).catch(() => null)
 try { if (r && r.ok) return JSON.parse(r.output) } catch { }
 log(`${o.label}: ${u} on the cloud (local: ${String((r && r.output) || 'no answer').slice(0, 160)})`); return !/^FALLBACK cloud: /.test(r && r.output) && RUNON.redo }
const agent1 = agent, REDO = /^(review|migration-review|dispute|none-word|budget|producer-wait|merge-wait|ci|followups)(?=:|$)/, EDIT = /^(build|ship|track|handoff|local|local-strong|fix|resume|envfix-resume|postmerge|loop|docs):/
const LIMIT = /\b(weekly|usage|session|daily) limit\b|usage_limit_reached/i, agentUp = async (p, o) => { const lr = await onLocal(p, o); if (lr && typeof lr === 'object') return lr; if (lr) p = p.replace(/^(STEP: )?/, `$1${lr}\n`); const t = [TIERS.fast, TIERS.balanced, TIERS.strong], up = t.slice(t.indexOf(o.model) + 1 || 3).find((m) => m && m !== o.model)
 try { return await agent1(p, o) } catch (e) { const em = String(e.message || e); if (o.agentType === 'steppy' && /steppy/.test(em)) return agent1(p, { ...o, agentType: 'kitty' }); if (!up || !LIMIT.test(em)) throw e; log(`${o.label}: ${o.model} usage limit: once on ${up}`); return agent1(p, { ...o, model: up, label: `${o.label}@up` }) } }
try { agent = async (p, o = {}) => { const r = await agentUp(p, o), ed = EDIT.test(o.label); if (r || !(ed || REDO.test(o.label))) return r
 log(`${o.label}: redo`); if (typeof setTimeout === 'function') await new Promise((ok) => setTimeout(ok, 20000))
 return agentUp(p.replace(/^(STEP: )?/, `$1No report came back: ${ed ? 'first find what is done (wt lease + wt status, git log, board, MR state), never apply a change twice; then ' : ''}do it now (a merged MR: report it, never merge twice).\n`), { agentType: 'devy', ...o, label: `${o.label}@redo` }) } } catch { log('WARNING: no step retry') }
const SO = (label, phase, model = MODELS.step) => ({ label, phase, schema: OK_SCHEMA, model, effort: 'low' })
const runStep = (cmd, label, phaseName, { ok = 'when it ran', slow = false, whole = false } = {}) =>
 agent(`STEP: run exactly this in PowerShell${slow ? ' (tool timeout 600000)' : ''} and return ok=true ${ok} (else ok=false) with ${whole ? 'its full output' : 'its last output line'}, nothing else:${PATHS}\n${cmd}`, { ...SO(label, phaseName), agentType: 'steppy' })

const WHY = `WHY: ${A.mandate && A.mandate.length ? `the owner asked for this, verbatim:\n${[].concat(A.mandate).map((m) => `  "${m}"`).join('\n')}\n` : ''}Your items below ARE that request.
`
// tier -> model; CONFIG tiers, models win
const TIERS = { fast: 'haiku', balanced: 'sonnet', strong: 'opus', inherit: '' }, [TF, TB, TS] = ['fast', 'balanced', 'strong']
const MT = { spike: TS, debate: TB, build: TB, review: TS, ci: TF, ship: TF, docs: TB, learn: TF, complex: TB, retest: TS, retestEffort: 'high', step: TF, stepRetry: TB }
const MODELS = {}, setStr = (o, src) => { for (const [k, v] of Object.entries(src || {})) if (typeof v === 'string') o[k] = v }
const tierModels = () => { for (const [k, v] of Object.entries(MT)) MODELS[k] = v in TIERS ? TIERS[v] : v }
setStr(TIERS, (A0.config || {}).tiers); tierModels()
const jl = (k, s) => { try { return JSON.parse(new RegExp(`^${k} (\\{.*\\})`, 'm').exec(s)[1]) } catch { } }
const recOk = (s) => /^RECORDED\b/m.test(s) && jl('CONFIG', s) && jl('BUDGET', s) && (/^SUM (\w+)/m.exec(s) || [])[1] === fnv((s.match(/^(BUDGET|CONFIG|TASKS|AREA TASK).*/gm) || []).join('\n'))
const pick = (stage) => (MODELS[stage] ? { model: MODELS[stage] } : {})
const PM = (stage) => `@${stage}=${MODELS[stage] || ''}`
// repos[].role (name / alias): merge order
const CFG = { roles: {}, local: {}, serial: [], steps: {} }
// a setting at launch: the area's, else the run's, else d
const stepOf = (k, a, d) => { const s = CFG.steps, b = (s.by || {})[a && a.id] || {}; return k in b ? b[k] : k in (s._ || {}) ? s._[k] : d }
function takeConfig(out) {
 const c = jl('CONFIG', out)
 // args.config wins (a resume replays the cached CONFIG)
 const ov = A0.config || {}; setStr(TIERS, c.tiers); setStr(MT, c.models); setStr(TIERS, ov.tiers); setStr(MT, ov.models); tierModels()
 CFG.roles = c.roles || {}; CFG.serial = ls(c.serial)
 CFG.local = c.local || {}; CFG.humanDoc = c.humanDoc; if (c.runOn) RUNON = c.runOn
 hold(c.holdMerge); CFG.steps = c.steps || {}
 WAIT_SLICES = Math.ceil(stepOf('ask.waitMinutes', null, 300) / 9); ENV_FIX_CYCLES = stepOf('ask.envFixCycles', null, 2)
 if (A.learn === undefined) LEARN = { on: true, off: false, auto: 'auto' }[stepOf('steps.buildy.learn', null, 'on')]
}
// ---- record-args: the launch record
function fnv(s) { let h = 0x811c9dc5; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0 } return h.toString(16).padStart(8, '0') }
const canon = (v, p = '', o = []) => (v && typeof v === 'object' ? Object.keys(v).forEach((k) => (p || k !== 'argsFile') && v[k] !== undefined && canon(v[k], `${p}.${k}`, o)) : o.push(`${p}\t${typeof v}:${typeof v === 'number' ? new BigUint64Array(new Float64Array([v + 0]).buffer)[0] : v}`), o)
async function recordArgs(wf, run, a, phaseName, plan) {
 const json = JSON.stringify(a), w = !!a.argsFile, file = a.argsFile || `${rp('launches')}/args-${wf}-${run.replace(/[^\w.-]/g, '_')}.json`
 const mk = (vf) => `STEP: record this workflow's launch args (crash recovery):${PATHS}
${w ? '' : `1. Write the line between the markers to ${file} (Write tool), byte for byte: one line of JSON, no markers:
<<<ARGS
${json}
ARGS>>>
`}${w ? 1 : 2}. Run in PowerShell: & ${ORCH} launch -Self -Script ${wf}.js -Run '${run}' -ArgsFile '${file}' ${w ? `-NoTasks -Canon ${fnv(canon(a).sort().join('\n'))} ` : `-Fnv ${fnv(json)} `}${vf}-Plan '${plan}'
Return ok=true when it prints RECORDED, else ok=false; output = its output ${w ? '' : '(MISMATCH: write the file again once, re-run).'}`
 for (const [label, vf] of [['record-args', ''], ['record-args-retry', ''], ['record-args-verify', '-Verify ']]) {
  const r = await agent(mk(vf), { ...SO(label, phaseName, label !== 'record-args' || (!w && json.length > 6000) ? MODELS.stepRetry : MODELS.step), agentType: 'steppy' })
  if (r && r.ok && recOk(r.output)) return r.output
 }
 throw new Error(`launch -Self output re-worded twice: not started${w ? ` (or ${file} differs)` : ''}`)
}
async function recordTasks(run, a, ph) {
 if (!a.argsFile) return ''
 for (const l of ['record-tasks', 'record-tasks-retry']) {
  const r = await runStep(`& ${ORCH} launch -Tasks -Run '${run}' -ArgsFile '${a.argsFile}'`, l, ph, { ok: 'when it prints TASKS DONE', slow: true, whole: true }), o = (r || {}).output || ''
  if (r && r.ok && /^TASKS DONE/m.test(o) && (/^SUM (\w+)/m.exec(o) || [])[1] === fnv((o.match(/^(TASKS|AREA TASK).*/gm) || []).join('\n'))) return o
 }
 throw new Error('launch -Tasks re-worded twice')
}
// ---- budget: over the cap refused; at stopAt the rest -> next
const BUD = { cap: 0, estimate: 0, stopAt: 0.8, spent: 0, guess: 0, stop: false, unit: 0 }
async function measure(phaseName) {
 const r = await runStep(`& ${ORCH} budget -Run '${RUN}' -Json`, 'budget', phaseName).catch(() => null)
 try { BUD.spent = JSON.parse(r.output).spent; BUD.guess = 0 } catch {}
}
async function gate(phaseName) {
 if (BUD.stop || !BUD.cap) return !BUD.stop
 BUD.guess += BUD.unit
 if (BUD.spent + BUD.guess < 0.6 * BUD.stopAt * BUD.cap) return true
 BUD.m = BUD.m || measure(phaseName).then(() => { BUD.m = null })
 await BUD.m
 if (BUD.spent >= BUD.stopAt * BUD.cap && !BUD.stop) { BUD.stop = true; log(`BUDGET: spent ${BUD.spent} of the cap ${BUD.cap}: no new round; the rest -> next`) }
 return !BUD.stop
}
// ---- build-prompt: devy, revy, fix and CI prompts
const isComplex = (a) => a.complex === true || ls(A.complex).includes(a.id)
const modelOf = (a) => ({ ...(a.model ? { model: a.model } : pick(isComplex(a) ? 'complex' : 'build')), ...(a.effort ? { effort: a.effort } : {}) })
const dvo = (a, l, phase) => ({ label: `${l}:${a.id}`, phase, schema: REPORT, agentType: 'devy', ...modelOf(a) })

function depNote(a) {
 const ps = DEPS[a.id], cs = consumersOf(a.id)
 return (ps.length ? `MERGE ORDER: you consume ${ps.join(', ')} (merged first): name their MRs in your MR description.\n` : '') +
  (cs.length ? `MERGE ORDER: ${cs.join(', ')} consume your work: open your MRs early, say which MR carries the contract.\n` : '')
}
const globs = (a) => ls(a.paths).join(',')
const isFnd = (a) => /^(foundation|dev-env)$/.test((a || {}).kind), DV = (x) => (A.agents.find((g) => g.id === x.id) || x).kind === 'dev-env'
const areaNote = (a) => (globs(a) ? `AREA PATHS: wt lease -Scope '${globs(a)}'.\n` : '') + (AREA_TASK[a.id] ? `TRACKER TASK: ${AREA_TASK[a.id]} (subtask of ${a.task || A.task}) = <task> in every tracker step (status, MR title, track add); never the parent's status.\n` : '')
const SW = `${K}/ship.md "In a /buildy wave"`
const FLOW = `THE DEV FLOW = crafty SKILL.md steps 0-9 and your agent rules with your agent definition's "In a /buildy wave" commands: run ${RUN}, mode ${MODE}, <O> = ${ORCH}. Do NOT merge (the workflow does): merged=false, mergeState OPEN.`
// args.phases: a devy goes on under 80% budget
const GO = ' Under 80% of your budget (beat) go on yourself; at 80%: checkpoint, HANDOFF.'
const PH = {
 code: `\nPHASE code (1 of 3): crafty steps 0-4 (code, cases spec, unit tests, commit, push), checkpoint -Step commit; then step 5, its PASS: ${K}/ship.md steps 6-9.${GO}`,
 local: `PHASE local (2 of 3): crafty step 5 on your pushed branch (a fix: steps 3-4 again), checkpoint -Step loop; its PASS: ${K}/ship.md steps 6-9.${GO}`,
 ship: `PHASE ship (3 of 3): ${K}/ship.md steps 6-9 only; code changes only when a check fails. Report.`,
 held: ' The local loop is held (FAIL, BLOCKED or not run): Draft MRs only; no finish, tracker step or deploy request.' }

const BOARD = (a) => `Board: & ${ORCH} board join -Type devy -Run ${RUN} -Area ${a.id} -Items '${a.items}'`
function buildPrompt(a) {
 const dn = a.debate && MODE !== 'resume' ? `ITEM ${a.debate.item} WAITS for the owner (${a.debate.question}; the workflow debates and asks): build the rest, never report it.\n` : '', rs = RES[a.id] || {}
 return `${WHY}${dn}
You are devy ${a.id} in a parallel wave (${MODE}; kind: ${a.kind || (MODE === 'bugfix' ? 'fix' : 'feature')}).${ENV(a.id)}
Follow ${K}/SKILL.md (tools ${DEV}, ${DT}) and the brief ${A.brief} (it wins): its head, Repos, your Agents row, Contracts, rule changes only.
${MODE === 'resume' ? `RESUMING: done steps at recovery: ${ls(rs.skip).join(', ') || 'none'}${cnt(rs.mrs) ? `; open MRs ${urls(rs.mrs, ' ')}` : ''}${cnt(rs.worktrees) ? `; worktrees ${rs.worktrees.join(' ')} (continue there)` : ''}; the rest: templates.md "Resume brief".\n` : ''}YOU ARE ${a.id}. Items: ${a.items}. Area: ${a.area}.
${BOARD(a)} -Contracts <brief>.contracts.md if any; DUPLICATE -> stop.
Worktrees: pool slots leased as ${a.id} (crafty Rules "Worktrees").
${a.note || ''}
${depNote(a)}${areaNote(a)}${FLOW}${HOLD_NOTE}`
}
function synth(a) {
 const s = RES[a.id], stage = allDone(a) ? 'done' : skips(a, 'merge') ? 'merged' : 'open'
 return { mrs: (s.mrs || []).map((m) => ({ ...m, merged: !!m.merged, mergeState: m.merged ? 'MERGED' : 'OPEN' })), worktrees: uniqPath(s.worktrees || []), done: String(a.items || '').split(',').map((x) => x.trim()).filter(Boolean),
  deferred: [], needsDecision: [], needsEnvFix: [], localTest: { status: 'PASS', env: `before the stop (resume: ${stage})`, rounds: 0, failing: [], goalsDoc: '' }, needsLiveCheck: [], seed: [], foreignHooks: [],
  summary: `resumed: skipped ${ls(s.skip).join(', ')}`, testerGuide: s.doc || '', resumed: stage }
}
function postMergePrompt(a, r) {
 return continuePrompt(a, r, `RESUME, ONLY THE HUMAN TESTING DOC: every MR below is MERGED (host-verified at recovery); build, review, CI and merge are done: never redo them, open no branch or MR.
${r.mrs.map((m) => `- ${m.url}`).join('\n')}
Complete the cases spec (devtools.py cases add / result), run devtools.py finish <task> cases review --ai cases (updates the task's docs, never new ones). Report these MRs merged=true, testerGuide = the human doc link.`)
}
function continuePrompt(a, r, why) {
 return `${WHY}
You are devy ${a.id} again (items ${a.items}, area ${a.area}).${ENV(a.id)}
${BOARD(a)}
Follow ${K}/SKILL.md and ${A.brief}. Lease again (& ${DEV} wt lease -Repo <repo> -Branch <branch> -Agent ${a.id}; last in ${(r.worktrees || []).join(', ') || 'see the board'}). Testing-goals doc: ${ltOf(r).goalsDoc || '(yours)'}.
${why}
Before any edit: crafty step 2 (investigate, impact map).
${areaNote(a)}${FLOW}${HOLD_NOTE}
Return the full report.`
}
function reviewPrompt(a, r) {
 return `Kind mr: review devy ${a.id}'s MRs (items ${a.items}, area ${a.area}; brief ${A.brief}; run ${RUN}) per your agent definition.${ENV(`review-${a.id}`)}
${r.mrs.map((m) => `- ${m.url} (${m.repo}${m.merged ? ', merged' : ''})`).join('\n')}
Testing-goals doc: ${ltOf(r).goalsDoc || '(none reported)'}; local test: ${ltOf(r).status || '?'} on ${ltOf(r).env || '?'}.
Rules: ${K}/SKILL.md Rules, your steps 3 and 5 (precheck runs the mechanical rules: review logic). Only real problems; "blocking" = fix before it ships; scope: brief + these MRs.`
}
function migrationPrompt(a, r) {
 return `Kind migration: review the migrations in devy ${a.id}'s MRs (brief ${A.brief}; run ${RUN}) per your agent definition; findings only.${ENV(`migration-review-${a.id}`)}
${r.mrs.map((m) => `- ${m.url} (${m.repo})`).join('\n')}
blocking = data loss, no rollback, rows touched outside the change's filter.`
}
const reviews = (a, r, more = '', none = null) => Promise.all([agent(reviewPrompt(a, r) + more, { label: `review:${a.id}`, phase: 'Review', schema: REVIEW_SCHEMA, agentType: 'revy', ...pick('review') }),
 a.migrations ? agent(migrationPrompt(a, r) + more, { label: `migration-review:${a.id}`, phase: 'Review', schema: REVIEW_SCHEMA, agentType: 'datay', ...pick('review') }) : none])
const fkey = (f) => `${f.file}${f.line ? ':' + f.line : ''}`
const cl = (s, n) => String(s || '').replace(/["'`$\r\n]+/g, ' ').replace(/,/g, ';').slice(0, n)
const ANSWERS = obj({ answers: arr(obj({ finding: S, verdict: { enum: ['withdrawn', 'upheld'] }, evidence: S, why: S }, ['finding', 'verdict', 'evidence'])) })
const DEB = { used: 0 }, DM = ls(A.debateModels)
const debated = (o, item, id, question) => id ? { ...o, needsDecision: [...(o.needsDecision || []), { item, decisionId: id, question }] } : { ...o, deferred: [...(o.deferred || []), { id: item, reason: 'debate and ask failed: the coordinator decides' }] }
const defer = (o, l) => ({ ...o, deferred: byId([...(o.deferred || []), ...l]) })
function fixPrompt(a, r, findings) {
 return continuePrompt(a, r, `Review or CI found these blocking problems in your MRs: fix each, or CONTEST one you can
disprove in disputes[] (evidence: file:line, a test, a measurement; revy answers once, then the owner); never skip one silently:
${findings.map((f) => `- ${f.mr} ${fkey(f)}: ${f.problem} -> ${f.fix}`).join('\n')}
Then ${SW} FIX round; devtools.py precheck <task> --dir <wt> = 0 problems before you report.`)
}
function ciPrompt(r, a) {
 return `STEP: run exactly this PowerShell command (tool timeout 600000) and return its JSON output (fields done, mrs). Nothing else.${PATHS}
$env:CLAUDE_AGENT='ci-${a.id}'; & ${DEV} pipes -Mrs ${urls(r.mrs.filter((m) => !m.merged), ',')} -MaxMinutes 8
Repeat while "done": false (3 runs at most); return the last JSON.`
}
// ---- ship-prompt: merge order and holds
const isHeld = (m) => HOLD.includes('*') || HOLD.includes(m.repo) || HOLD.some((h) => (m.url || '').includes(`/${h}/`))
const repoNames = (m) => [m.repo, String(m.url || '').replace(/[?#].*$/, '').replace(/\/(-\/)?(merge_requests|pulls?|pull-requests|pullrequest)\/.*$/i, '').split('/').pop()].map((s) => String(s || '').toLowerCase()).filter(Boolean)
const roleOf = (m) => repoNames(m).map((n) => CFG.roles[n]).find(Boolean) || ''
const isConsumer = (m) => roleOf(m) === 'consumer'
const isProducer = (m) => roleOf(m) === 'producer'
let LINE = Promise.resolve()
const isSerial = (m) => repoNames(m).some((n) => CFG.serial.includes(n))
const toShip = (r) => { const open = uniqMr(r.mrs).filter((m) => !m.merged && !isHeld(m)); return [...open.filter(isProducer), ...open.filter((m) => !isProducer(m) && !isConsumer(m)), ...open.filter(isConsumer)] }
function shipPrompt(a, r) {
 return `STEP: schedule merge-when-green for devy ${a.id}'s reviewed MRs. Change no code (only append-only conflict resolution).${ENV(`ship-${a.id}`)}
Authorized for this run (${SW} SHIP step, Merge results, conflicts). Merge in THIS order (producers first, consumers last):
${toShip(r).map((m, i) => `${i + 1}. ${m.url} (${m.repo}, ${roleOf(m) || 'independent'}${((EARLY[a.id] || {}).pin || []).includes(nu(m.url) + m.head) ? `; merge --head ${m.head}` : ''})`).join('\n')}
Per MR: & ${DEV} wt lease -Repo <its repo> -Branch <its source branch> -Agent ${a.id} (its "worktree:" line = <wt>; last: ${r.worktrees.join(', ')}), then python ${DT} merge <wt> <iid>${globs(a) && ` --scope '${globs(a)}'`}${isFnd(a) ? ` --no-docs '${a.kind} ${a.id}'` : ''}; at the end & ${DEV} wt release -Agent ${a.id}. The merge order is registered (bossy.ps1 track):
a consumer whose producer is not merged prints WAIT "waiting for producer": report WAIT, never merge it another way.
Return the report with the same MRs and testerGuide "${r.testerGuide || 'none reported'}".${HOLD_NOTE}`
}

// ---- plan: the budget gate before any agent
const OQ = MODE === 'resume' ? [] : ls(A.openQuestions).map(String).filter(Boolean)
const PLAN = [...(OQ.length ? [`rechy/${PM('spike')}:1`] : []), ...A.agents.map((a) => `devy/${a.model || PM(isComplex(a) ? 'complex' : 'build')}:${PHASED ? `2,devy/${PM('docs')}:1` : 1},revy/${PM('review')}:1,${a.migrations ? `datay/${PM('review')}:1,` : ''}${a.debate ? `rechy/${PM('debate')}:5,revy/${PM('review')}:1,` : ''}step/${PM('ship')}:3,item:${String(a.items || '').split(',').filter(Boolean).length || 1}`),
 `step/${PM('step')}:2,kitty/${PM('learn')}:1`].join(',')
if (A.agents.every(allDone)) { log('RESUME: every area is done: nothing to run'); return { resumedDone: A.agents.map((a) => ({ agent: a.id, mrs: RES[a.id].mrs || [] })) } }
const REC = (await recordArgs('buildy', RUN, A0, 'Build', PLAN)) + '\n' + (await recordTasks(RUN, A0, 'Build')), GAPS = REC.match(/^(TASKS|STEPS) REFUSED .*$/gm)
Object.assign(BUD, jl('BUDGET', REC)); BUD.unit = BUD.estimate / A.agents.length
takeConfig(REC)
const AREA_TASK = Object.fromEntries([...REC.matchAll(/^AREA TASK (\S+) (?!FAILED)(\S+)/gm)].map((m) => [m[1], m[2]]))
const nextCall = (agents, extra = {}) => ({ scriptPath: `${KIT}/workflows/buildy.js`, args: { ...A0, agents: own(agents), batch: undefined, config: undefined, ...extra } })
if (GAPS) { log(`REFUSED:\n${GAPS.join('\n')}`); return { refused: true, taskGaps: GAPS, next: nextCall([], A0) } }
if (BUD.cap && BUD.estimate > BUD.stopAt * BUD.cap) {
 const batch = Math.max(1, Math.floor(A.agents.length * BUD.stopAt * BUD.cap / BUD.estimate)), one = A.agents.length === 1   // a batch of 1 changes nothing: no next
 log(`REFUSED: ${one ? "one area's " : ''}estimate ${BUD.estimate} > ${BUD.stopAt * 100}% of the cap ${BUD.cap}: ${one ? 'split the brief or raise the cap' : `args.batch ${batch}`}`)
 return { refused: true, estimate: BUD.estimate, cap: BUD.cap, ...(one ? { unsplittable: true } : { batch, next: nextCall([], { ...A0, batch }) }) }
}
log(`wave: ${A.agents.length} agents, mode ${MODE}, brief ${A.brief}`)

// ---- spike: rechy answers openQuestions first
if (OQ.length) {
 phase('Spike')
 const sp = await agent(`Kind spike: answer the open questions of the brief ${A.brief} before any devy starts, as your agent definition says.${PATHS}
${OQ.map((q, i) => `${i + 1}. ${q}`).join('\n')}
Append one block per question under "## Findings (rechy)" in the brief: answer, evidence, recommendation, confidence (an owner choice: its decide ask id).
Return ok=true when all are answered (else ok=false: the open ones, decide ids), output = one line per question.`,
  { label: 'spike', phase: 'Spike', schema: OK_SCHEMA, agentType: 'rechy', ...pick('spike') })
 if (!(sp && sp.ok)) { const why = sp ? sp.output : 'rechy returned nothing'; log(`SPIKE OPEN: ${why} - no devy started`); return { spikeOpen: why, next: nextCall(A.agents, { openQuestions: undefined }) } }
 log(`spike: ${OQ.length} open question(s) answered in the brief`)
}

// ---- local-loop: waits, report merges, the loop
// merge: a later round reports its own work
const uniq = (x) => [...new Set(x)], fails = (lt) => (lt.failing || []).join('; ')
// C:\a\b and c:/a/b/ = one worktree
const uniqPath = (x) => { const seen = new Set(); return x.filter((p) => { const k = String(p || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase(); return k && !seen.has(k) && seen.add(k) }) }
const byKey = (x, k) => [...new Map(x.map((d) => [d[k], d])).values()], byId = (x) => byKey(x, 'id')
// slices fit the agent's tool timeout
async function waitAnswer(id, label, tries) {
 for (let t = 0; t < tries; t++) {
  const w = await runStep(`& ${ORCH} decide wait -Id ${id} -MaxMinutes 9`, label, 'Decide', { ok: 'when it prints ANSWERED', slow: true })
  if (w && w.ok) return w.output
 }
 return null
}
function mergeReports(x, r2, note) {
 if (!r2) return x
 const mrs = [...r2.mrs, ...x.mrs.filter((m) => !r2.mrs.some((n) => nu(n.url) === nu(m.url))).map((m) => ({ ...m, head: '' }))]
 const both = (f) => [...(x[f] || []), ...(r2[f] || [])]
 const o = { needsDecision: 'decisionId', debate: 'item', needsEnvFix: 'envFixId' }
 for (const f in o) o[f] = byKey(both(f), o[f])
 for (const f of ['done', 'needsLiveCheck', 'seed', 'foreignHooks']) o[f] = uniq(both(f))
 return { ...x, ...r2, ...o, mrs, worktrees: uniqPath(both('worktrees')), deferred: byId(both('deferred')).filter((d) => !(r2.done || []).includes(d.id)),
  testerGuide: r2.testerGuide && !/^none/i.test(r2.testerGuide) ? r2.testerGuide : x.testerGuide, summary: `${x.summary}\n\n${note}: ${r2.summary}` }
}
const settleOnThrow = async (a, fn) => { try { return await fn() } catch (e) { SETTLED[a.id].done(null); throw e } }
const releaseAll = (ids, phaseName) => runStep(`& ${ORCH} release -Agent '${[].concat(ids).join(',')}' -Reason 'agent finished'`, `release:${[].concat(ids).join('-')}`, phaseName, { ok: 'when it exits 0' })
 .then((r) => { if (!r || !r.ok) log(`WARNING release of ${ids} failed (${r ? r.output : 'no answer'}): supervise -AutoFix reclaims after the grace`) }).catch(() => null)
const releasing = async (a, phaseName, fn) => { try { return await fn() } finally { await releaseAll(a.id, phaseName) } }
const decisions = []
const envFixes = []
function normLocal(r) {
 const lt = r && r.localTest
 if (lt && lt.status === 'BLOCKED' && !['decision', 'remote'].includes(lt.blockedKind)) return { ...r, localTest: { ...lt, status: 'FAIL', failing: [...(lt.failing || []), `reported BLOCKED without blockedKind (${lt.blockedReason || lt.env || 'no reason'}): the local env is ours`] } }
 return r
}
// NONE: each MR repo's CONFIG local fallback (unit: a passed unitRun)
const unitRan = (u) => /crafty\.ps1\W+check\b/.test(String((u || {}).command)) && /\b(pass(ed)?|ok|green)\b/i.test(String((u || {}).result)) && !/\bfail/i.test(String((u || {}).result))
const fallbackOk = (lt, r) => (lt.fallback !== 'unit' || unitRan(lt.unitRun)) && (((r && r.mrs) || []).length ? r.mrs.every((m) => [lt.fallback || 'ci', 'ci'].includes(repoNames(m).map((n) => CFG.local[n]).find(Boolean))) : !!Object.keys(CFG.local)[0])
// BLOCKED, a FAIL beyond env gaps; with a: a code area's NONE, no decide id or fallback
const noneGated = (lt, a, r) => !!a && !!lt && lt.status === 'NONE' && !['doc', 'spike', 'repro'].includes(a.kind) && !fallbackOk(lt, r)
const holdsMerge = (lt, a, r) => !!lt && (lt.status === 'BLOCKED' || (lt.status === 'FAIL' && !lt.envGap) || (noneGated(lt, a, r) && !/^(?:dec-[a-z0-9]+(?:-[a-z0-9]+)*|d-\d{14}-[\w-]+)$/.test(lt.decisionId)))
// NONE: a person's word on this area
async function noneWordOk(a, r, id) {
 const its = [a.id, a.task, AREA_TASK[a.id], a.branch, ...ls(a.branches), ...String(a.items).split(','), ...r.mrs.flatMap((x) => repoNames(x).map((n) => `${n}!${(/(\d+)\/?$/.exec(nu(x.url)) || [])[1]}`))]
 const out = String(((await runStep(`& ${ORCH} decide check -Id ${id} -Gate 'merge,scope,other' -Item '${its.filter(Boolean).map((s) => String(s).trim()).join(',').replace(/['"`$\r\n]/g, '')}' -MaxHours 720`, `none-word:${a.id}`, 'Review', { ok: 'when it prints WORD' })) || {}).output || '').trim()
 if (!/^WORD /.test(out)) say(a, `localTest NONE, decisionId ${id} refused (${out.slice(0, 200)})`)
 return /^WORD /.test(out)
}
const mergeHeld = async (lt, a, r) => holdsMerge(lt, a, r) || (noneGated(lt, a, r) && !(await noneWordOk(a, r, lt.decisionId)))
const LEARN_NOW = LEARN === false ? '' : ` First record its notable events (failures, rounds, blockers, decisions) as signals: & ${ORCH} learn -Skill <skill> -Kind <kind> -Text "<what + fix>" -Ref ${RUN} -Source workflow.`
const LOOPED = new Set(), loopFirst = (a, x) => (['doc', 'spike', 'repro'].includes(a.kind) || LOOPED.has(a.id) || ltOf(x).status === 'PASS' ? '' : 'LOOP FIRST: finish the open code, then the local test loop (step 5). ')
const HANDOFFS = 8, spent = (a, x) => (say(a, 'handoffs used up'), halt(x))
async function localLoop(a, r, retries, stage) {
 for (let h = 0; r && r.handoff && !r.budgetStopped && h < HANDOFFS; h++) {
  say(a, `HANDOFF at its budget (${r.handoff}): a fresh devy continues`)
  const r2 = await agent(continuePrompt(a, r, `${loopFirst(a, r)}HANDOFF: read the previous devy's resume brief ${r.handoff} first, continue.${LEARN_NOW}`), dvo(a, 'handoff', stage))
  r = mergeReports({ ...r, handoff: '' }, r2, 'Handoff')
 }
 if (r && r.handoff) return spent(a, r)
 r = normLocal(r)
 if (cnt(r.needsEnvFix)) return r
 const go = async (s, why, l, note, more) => { say(a, s); const r2 = await agent(continuePrompt(a, r, why), { ...dvo(a, l, stage), ...more }); if (r2 && Array.isArray(r2.mrs)) r = normLocal(mergeReports(r, r2, note)) }
 const failing = () => ltOf(r).status === 'FAIL' && holdsMerge(r.localTest)
 if (retries && cnt(r.mrs) && (r.localTest || { status: 'NONE' }).status === 'NONE' && await mergeHeld({ status: 'NONE', ...r.localTest }, a, r)) {
  if (!(await gate(stage))) return halt(r)
  await go('reported done with no local loop - local round before review', 'You reported done without the local test loop (localTest NONE). Run it now on the local env: every goal, then report localTest.', 'local', 'Local loop round')
 }
 for (let i = 0; i < retries && failing(); i++) {
  if (!(await gate(stage))) return halt(r)
  await go(`local test FAILED (${fails(r.localTest)}) - local round ${i + 2}`, `Your local test loop still FAILS: ${fails(r.localTest)}. Debug locally (logs, DB state, debugger), fix, redeploy, re-run every goal.`, 'local', `Local round ${i + 2}`)
 }
 if (failing() && MT.retest !== '' && stepOf('steps.buildy.local.strong', a, 'on') !== 'off') {   // models.retest '' = off; inherit = the session model
  if (!(await gate(stage))) return halt(r)
  await go(`local test still FAILS - one stronger fix round on ${MODELS.retest || 'the session model'}`, `STRONGER FIX ROUND: earlier rounds could not make these goals pass: ${fails(r.localTest)}.
From the evidence (logs, DB state, the reproduction): root cause, fix, redeploy, re-run every goal. An env problem is ours to fix
(THE DEV FLOW step 3), never a reason to stop.`, 'local-strong', 'Stronger fix round', { model: MODELS.retest || undefined, effort: MODELS.retestEffort || 'high' })
 }
 if (failing() && stepOf('steps.buildy.local.onFail', a) === 'ask') {
  const q = `FAIL: ${fails(r.localTest)}`, id = await debateOrAsk(a, { item: a.id, question: q, options: ['A: merge', 'B: hold'] }, stage, 1)
  if (id) decisions.push({ agent: a.id, item: a.id, decisionId: id, question: q })
 }
 if (ltOf(r).status === 'PASS') LOOPED.add(a.id)
 return r
}

// ---- stages: build -> review -> fix per area
const results = await pipeline(
 A.agents,
 // Build
 (a) => settleOnThrow(a, async () => {
  if (skips(a, 'build')) {
   const r0 = synth(a)
   say(a, `resumed, skipped: ${[].concat(RES[a.id].skip).join(', ')}`)
   if (r0.resumed !== 'merged' || skips(a, 'testing-doc') || DV(a)) return r0
   const r2 = await agent(postMergePrompt(a, r0), dvo(a, 'postmerge', 'Build'))
   return { ...mergeReports(r0, r2, 'Post-merge'), mrs: r0.mrs, localTest: r0.localTest, resumed: 'merged' }
  }
  const open = await producersOpen(a)
  if (open.length) { const why = `producer(s) ${open.join(', ')} not MERGED: not started (outcome.afterMerge)`; say(a, why); return { id: a.id, error: why, blocked: why, waitFor: open } }
  return releasing(a, 'Build', async () => {
  const dbt = a.debate && MODE !== 'resume' ? debateOrAsk(a, { ...a.debate, trigger: 'brief' }, 'Build') : null
  const ph = PHASED && !['spike', 'repro'].includes(a.kind)
  let r = await agent(buildPrompt(a) + (ph ? PH.code : ''), dvo(a, 'build', 'Build'))
  if (!r) return { id: a.id, error: 'agent returned nothing (twice)' }
  // a HANDOFF stays in its phase; no report after a redo: the earlier phase stands
  const asRep = (x) => (x && Array.isArray(x.mrs) ? x : null)
  const goOnIn = async (x, text) => { for (let h = 0; ph && x.handoff && h < HANDOFFS; h++) x = mergeReports({ ...x, handoff: '' }, asRep(await agent(continuePrompt(a, x, `${text === PH.code ? '' : loopFirst(a, x)}HANDOFF: read your resume brief ${x.handoff} first, continue.${LEARN_NOW} ${text}`), dvo(a, 'handoff', 'Build'))), 'Handoff'); return ph && x.handoff ? spent(a, x) : x }
  const phase = async (x, text, l, more) => ((await gate('Build')) ? goOnIn(mergeReports(x, asRep(await agent(continuePrompt(a, x, text), { ...dvo(a, l, 'Build'), ...more })), `Phase ${l}`), text) : halt(x))
  const phaseNext = (x) => ph && !x.budgetStopped && !cnt(x.mrs) && !cnt(x.needsDecision) && !cnt(x.needsEnvFix)
  r = await goOnIn(r, PH.code)
  if (phaseNext(r) && ['NONE', undefined].includes(ltOf(r).status)) r = await phase(r, PH.local, 'loop', {})
  let o = await localLoop(a, r, stepOf('steps.buildy.local.rounds', a, 1), 'Build')
  if (phaseNext(o)) o = { ...(await phase(o, PH.ship + (holdsMerge(o.localTest, a) ? PH.held : ''), 'docs', pick('docs'))), localTest: o.localTest }
  return dbt ? debated(o, a.debate.item, await dbt, a.debate.question) : o
  })
 }),
 // Decide
 (r, a) => settleOnThrow(a, async () => {
  if (!r || r.error || r.budgetStopped || !(cnt(r.needsDecision) || cnt(r.needsEnvFix) || cnt(r.debate))) return r
  return releasing(a, 'Decide', async () => {
  let cur = r, envCycles = 0
  // local PASS: MRs with no waiting item reviewed now, reused at that head
  const wt = [...ls(r.needsDecision), ...ls(r.needsEnvFix), ...ls(r.debate)].map((d) => d.item), fr = r.mrs.filter((m) => m.head && cnt(m.items) && !m.items.some((i) => wt.includes(i)))
  if (fr.length && !a.migrations && ltOf(r).status === 'PASS') EARLY[a.id] = { h: fr.map((m) => nu(m.url) + m.head), p: reviews(a, { ...r, mrs: fr }).then(([v]) => v, () => null) }
  const goOn = async (c, why, l, note) => localLoop(a, mergeReports(c, await agent(continuePrompt(a, c, why), dvo(a, l, 'Decide')), note), stepOf('steps.buildy.local.rounds', a, 1), 'Decide')
  const asked = new Set()
  for (let round = 0; round < 8; round++) {
   for (const q of cur.debate || []) {
    cur = debated(cur, q.item, await debateOrAsk(a, { ...q, trigger: 'low confidence' }, 'Decide'), q.question)
   }
   cur = { ...cur, debate: [] }
   const fixes = cur.needsEnvFix || []
   const decs = (cur.needsDecision || []).filter((d) => !asked.has(d.decisionId))
   if (!fixes.length && !decs.length) break
   if (fixes.length) {
    if (envCycles++ >= ENV_FIX_CYCLES) {
     cur = defer({ ...cur, needsEnvFix: [] }, fixes.map((f) => ({ id: f.item, reason: `ENV-FIX ${f.envFixId} unresolved after ${ENV_FIX_CYCLES} cycle(s): the coordinator decides` })))
     say(a, `ENV-FIX unresolved after ${ENV_FIX_CYCLES} cycle(s) for ${fixes.map((f) => f.item).join(', ')} - deferred`)
     continue
    }
    const done = []
    for (const f of fixes) {
     envFixes.push({ agent: a.id, ...f })
     say(a, `item ${f.item} waits for ENV-FIX ${f.envFixId} (coordinator: bossy.ps1 decide answer)`)
     done.push({ ...f, ans: await waitAnswer(f.envFixId, `envfix:${a.id}`, WAIT_SLICES) })
    }
    const answered = done.filter((f) => f.ans && !/:\s*cannot\b/i.test(f.ans))
    const failed = done.filter((f) => !answered.includes(f))
    if (failed.length) cur = defer(cur, failed.map((f) => ({ id: f.item, reason: `ENV-FIX ${f.envFixId}: ${f.ans || 'no fix within the wait'} (the coordinator decides)` })))
    cur = { ...cur, needsEnvFix: [] }
    if (!answered.length) continue
    if (!(await gate('Decide'))) { cur = halt(cur); break }
    cur = await goOn(cur, `The coordinator fixed the local env:\n${answered.map((f) => `- item ${f.item} (${f.envFixId}): ${f.ans}`).join('\n')}\nContinue those items (local test loop, MR, testing doc).`, 'envfix-resume', 'After ENV-FIX')
    continue
   }
   for (const d of decs) {
    asked.add(d.decisionId)
    decisions.push({ agent: a.id, ...d })
    say(a, `item ${d.item} waits for decision ${d.decisionId} (coordinator: bossy.ps1 decide answer)`)
    const ans = await waitAnswer(d.decisionId, `decide:${a.id}`, WAIT_SLICES)
    if (!ans) { cur = defer(cur, [{ id: d.item, reason: `needs decision ${d.decisionId} (no answer within the wait)` }]); continue }
    if (!(await gate('Decide'))) { cur = halt(cur); break }
    cur = await goOn(cur, `The owner answered decision ${d.decisionId} for item ${d.item}: ${ans}\nFinish item ${d.item} accordingly (testing goals, local test loop, MR, testing doc).`, 'resume', `Decision ${d.decisionId}`)
   }
   if (cur.budgetStopped) break
  }
  return { ...cur, needsDecision: [], needsEnvFix: [] }
  })
 }),
 // Review + CI, fix, ship
 (r, a) => settleOnThrow(a, async () => {
  if (!r || r.error) return r && r.error ? r : { id: a.id, error: 'agent returned nothing' }
  if (r.budgetStopped) return { id: a.id, report: r, findings: [], budgetStopped: true }
  if (['done', 'merged'].includes(r.resumed)) return { id: a.id, report: r, findings: [], resumed: r.resumed }
  const lt = r.localTest || { status: 'NONE' }
  if (!holdsMerge(lt) && lt.status === 'FAIL') say(a, `local FAIL only env gaps (${fails(lt)}): merged on a green pipeline`)
  if (await mergeHeld(lt, r.mrs.length && a, r)) {
   const why = lt.status === 'BLOCKED' ? `${lt.blockedKind}: ${lt.blockedReason || ''}` : lt.status === 'NONE' ? 'no local loop: run it, or an owner word (localTest.decisionId)' : fails(lt) || lt.env
   say(a, `local test ${lt.status} - not reviewed, not merged (${why})${['FAIL', 'NONE'].includes(lt.status) || lt.blockedKind === 'remote' ? ': the coordinator decides' : ''}`)
   return { id: a.id, report: r, findings: [], blocked: `local test ${lt.status}${lt.status === 'FAIL' ? ' after the stronger fix round' : ''}: ${why}` }
  }
  if (!r.mrs.length) return { id: a.id, report: r, findings: [] }
  // review and CI together (owner 2026-11-25): one fix round takes both
  const E = EARLY[a.id], ev = E && (await E.p), same = ev ? r.mrs.filter((m) => E.h.includes(nu(m.url) + m.head)) : [], rest = { ...r, mrs: r.mrs.filter((m) => !same.includes(m)) }
  if (ev) E.pin = E.h
  if (same.length) say(a, `${urls(same)}: reviewed in the owner wait`)
  const [[rv0, mv], ciFails] = await Promise.all([rest.mrs.length ? reviews(a, rest) : [{}], ciGate(a, r)])
  const rv = rv0 && { findings: [...ls(rv0.findings), ...ls(ev && ev.findings).filter((f) => !rest.mrs.some((m) => has(f, m.url)))] }
  if (!rv || (a.migrations && !mv)) return { id: a.id, report: r, findings: [BLOCK(r.mrs, `The ${rv ? 'migration review (datay)' : 'review agent'} returned nothing: unreviewed, not merged.`, rv ? 'Re-run datay kind migration, then merge.' : REREVIEW)], reviewFailed: true }
  const adv = stepOf('steps.buildy.review', a, 'blocking') === 'advisory', FR = stepOf('steps.buildy.fix.rounds', a, 2)   // advisory: revy's blocking -> Follow-ups (datay's stay)
  const findings = [...rv.findings.map((f) => (adv && mustFix(f) ? { ...f, severity: 'should-fix' } : f)), ...ls(mv && mv.findings)]
  const blocking = [...findings.filter(mustFix), ...ciFails], sf = findings.filter((f) => f.severity === 'should-fix')
  let x = { id: a.id, report: r, findings, followUps: sf.map((f) => ({ ...f, written: false })) }
  if (blocking.length && !FR) { const d = await askBlocking(a, r, blocking, new Map()); return { ...x, fixed: false, findings: [...findings.filter((f) => !mustFix(f)), ...blocking], ...(d && { decisionAsked: d }), ...(sf.length && { followUps: await followUps(a, r, sf) }) } }
  if (blocking.length) {
   if (!(await gate('Fix'))) return halt(x)
   say(a, `${blocking.length} blocking finding(s) / failed pipeline(s) -> fix round`)
   const r2 = await agent(fixPrompt(a, r, blocking), dvo(a, 'fix', 'Fix'))
   x = { ...x, findings: [...findings.filter((f) => !mustFix(f)), ...blocking], fixed: !!r2 }
   if (!r2) return { ...x, stopped: true }

   const loop2 = async (b, r5, n) => { x = { ...x, report: await releasing(a, 'Fix', () => localLoop(a, mergeReports(b, r5, n), 0, 'Fix')) }; const l = ltOf(x.report); return (await mergeHeld(l, a, x.report)) && `local test ${l.status} after ${n.toLowerCase()}` }
   let lh = await loop2(r, r2, 'Fix round'); if (lh) return { ...x, fixed: false, blocked: lh }
   // re-review: blocking holds (a round, then a decision)
   const gone = [], decided = new Map()   // finding key -> 'A' | 'B' | a pending decision id
   const settle = async (rep, l) => { const k = await settleDisputes(a, rep, l, decided); gone.push(...l.filter((f) => !k.includes(f))); x = { ...x, findings: x.findings.filter((f) => !gone.includes(f)) }; return k }
   let open = await settle(r2, findings.filter(mustFix)), soft = [...sf]
   const held = async (y, more = []) => ({ ...x, ...y, fixed: false, findings: [...x.findings, ...open], ...((soft.length || more.length) && { followUps: await followUps(a, x.report, [...soft, ...more]) }) })
   for (let round = 1; open.length; round++) {
    const rr = `\nRE-REVIEW after fix round ${round}: check that these findings are resolved and that the fix added no new problem:\n${open.map((f) => `- ${fkey(f)}: ${f.problem}`).join('\n')}${gone.length ? `\nSettled in a dispute, never raise again: ${gone.map(fkey).join(', ')}` : ''}`
    const [rv2, mv2] = await reviews(a, x.report, rr, {})
    const again = [rv2, mv2].flatMap((v) => v ? (v.findings || []) : [BLOCK(x.report.mrs, 'The re-review agent returned nothing: the fix round is unreviewed, not merged.', REREVIEW)])
    soft.push(...again.filter((f) => f.severity !== 'blocking')); open = again.filter((f) => f.severity === 'blocking')
    if (!open.length) break
    if (round >= FR || !rv2 || !mv2) { const d = await askBlocking(a, x.report, open, decided); return held(d ? { decisionAsked: d } : {}, d ? open : []) }
    if (!(await gate('Fix'))) return held({ budgetStopped: true })
    say(a, `re-review: ${open.length} blocking finding(s) -> one last fix round`)
    const ownB = [...decided].filter(([, v]) => v === 'B').map(([k]) => k)
    const r4 = await agent(fixPrompt(a, x.report, open) + (ownB.length ? `\nThe owner decided these stay: fix them, no dispute: ${ownB.join(', ')}` : ''), dvo(a, 'fix', 'Fix'))
    if (!r4) return held({ stopped: true })
    open = await settle(r4, open)
    if ((lh = await loop2(x.report, r4, 'Fix round 2'))) return held({ blocked: lh })
   }
   if (soft.length) x = { ...x, followUps: await followUps(a, x.report, soft) }
   const failures = await ciGate(a, x.report)
   if (failures.length) { say(a, `pipelines still failing after the fix round - left open`); return { ...x, fixed: false, findings: [...x.findings, ...failures] } }
  } else if (sf.length) x = { ...x, followUps: await followUps(a, r, sf) }
  return ship(a, x)
 }).then((y) => { SETTLED[a.id].done(y); return y }),
 // Track
 async (x, a) => {
  if (!x || x.error || !x.report || !x.report.mrs.length || (x.resumed && skips(a, 'tracker'))) return x
  const deferred = (x.report.deferred || []).filter((d) => !d.ownerDecided && d.kind !== 'people')
  const why = x.blocked || (x.budgetStopped ? 'run budget reached: continues in the next run' : '') || (deferred.length ? `deferred items: ${deferred.map((d) => d.id).join(', ')}` : x.stopped ? 'agent stopped' : '')
  if (why) say(a, `tracker task registered with its promotion HELD (${why}): release with bossy.ps1 track add -Task <id> -HoldPromotion ''`)
  // track add groups MRs by task
  const tr = await runStep(`& ${ORCH} track add -Discover -Mrs '${urls(x.report.mrs, ',')}'${why ? ` -HoldPromotion '${why.replace(/'/g, '').slice(0, 200)}'` : AREA_TASK[a.id] ? ` -HoldPromotion ''` : ''}${DV(a) ? ' -OnMerged closed' : ''}`, `track:${a.id}`, 'Fix', { ok: 'when it exits 0', whole: true })
  if (!tr || !tr.ok) say(a, `WARNING tracker task not registered (${tr ? tr.output : 'agent returned nothing'})`)
  return why ? { ...x, trackHeld: why } : x
 },
)

// ---- ship: CI gate, merge, outcome
async function ciGate(a, r) {
 if (!r.mrs.some((m) => !m.merged)) return []
 const ci = await agent(ciPrompt(r, a), { label: `ci:${a.id}`, phase: 'Review', schema: CI_SCHEMA, agentType: 'steppy', model: MODELS.ci || MODELS.step, effort: 'low' })
 if (!ci) { say(a, `WARNING CI gate: no answer; merge-when-green still waits for the pipelines`); return [] }
 return (ci.mrs || []).filter((m) => m.status === 'failed').map((m) => ({ mr: m.mr, file: `CI job ${m.job || '?'}`, severity: 'blocking',
  problem: `The MR pipeline failed in job ${m.job || '?'}:\n${m.error || '(no error text captured)'}`,
  fix: 'Reproduce the failing job locally through the gate (crafty.ps1 check), fix the cause, push, green pipeline.' }))
}
// soft findings -> MR Follow-ups
async function followUps(a, r, soft) {
 const file = `${rp('agents')}/${a.id}/followups.json`, mrs = r.mrs.filter((m) => !m.merged)
 if (!mrs.length) return []
 if (stepOf('steps.buildy.followUps', a, 'on') === 'off') return soft.map((f) => ({ ...f, written: false }))   // listed in outcome.followUps only
 for (const m of mrs) say(a, `${m.url}: ${soft.filter((f) => has(f, m.url) || !mrs.some((o) => has(f, o.url))).map((f) => `${f.severity} ${fkey(f)}`).join(', ') || 'no'} finding(s) -> Follow-ups`)
 const st = await agent(`STEP: put review follow-ups into the MR descriptions. Do exactly this, nothing else:${PATHS}
1. Write the line between the markers to ${file} with the Write tool, byte for byte (one line of JSON; no markers); read it back: it parses:
<<<JSON
${JSON.stringify(soft)}
JSON>>>
2. Run in PowerShell: python -X utf8 ${DT} followups ${file} ${urls(mrs, ' ')}
Return ok=true when it exits 0, output = its full output.`, { ...SO(`followups:${a.id}`, 'Fix'), agentType: 'devy' })
 if (!st || !st.ok) { say(a, `WARNING Follow-ups not written (${st ? st.output : 'the step returned nothing'}): add them by hand`); return soft.map((f) => ({ ...f, written: false })) }
 return soft
}
// blocking after 2 rounds: owner decision
async function askBlocking(a, r, open, decided) {
 const pend = open.map((f) => decided.get(fkey(f))).filter((v) => v && !['A', 'B'].includes(v))
 if (pend.length === open.length) { say(a, `still blocking; the owner's answer to ${pend[0]} is pending - not merged`); return pend[0] }
 const mrs = urls(r.mrs, ' '), q = cl(open.map((f) => `${fkey(f)}: ${f.problem}`).join(' / '), 400), k = stepOf('steps.buildy.fix.rounds', a, 2), n = `${k} fix round${k === 1 ? '' : 's'}`
 const dv = cl(open.map((f) => ((r.disputes || []).find((d) => d.finding === fkey(f)) || {}).evidence).filter(Boolean).join('; ') || (r.summary || '').split('\n').pop(), 200)
 const id = await debateOrAsk(a, { item: mrs, question: `Still blocking after ${n}: ${q}`, trigger: 'rejected twice', recommend: 'B',
  options: [`A: merge by hand, the finding goes to Follow-ups (devy: ${dv})`, `B: hold, fix it by hand (revy: ${cl(open[0].fix, 150)})`] }, 'Fix')
 say(a, `re-review still blocking after ${n} (${open.length}): ${id ? `decision ${id} asked` : 'WARNING decide ask failed'} - not merged`)
 if (id) decisions.push({ agent: a.id, item: mrs, decisionId: id, question: `still blocking: ${q}` })
 return id
}
// ---- debate: one revy answer per dispute; still split -> a debate or an A/B ask
async function settleDisputes(a, rep, open, decided) {
 const of = (d) => open.find((f) => fkey(f) === d.finding), ds = ((rep && rep.disputes) || []).filter((d) => d && d.evidence && of(d) && !decided.has(d.finding))
 if (!ds.length) return open
 const said = new Map()   // finding key -> the owner's free-text answer
 say(a, `devy contests ${ds.length} finding(s) -> one revy answer`)
 const v = await agent(`Kind dispute: devy ${a.id} contests your findings on ${urls(rep.mrs)}; answer as your agent definition says.${PATHS}
${ds.map((d) => `- ${d.finding}: ${of(d).problem} | devy: ${d.evidence}`).join('\n')}`, { label: `dispute:${a.id}`, phase: 'Review', schema: ANSWERS, agentType: 'revy', ...pick('review') })
 for (const d of ds) {
  const ans = ((v && v.answers) || []).find((x) => x.finding === d.finding) || {}, q = `Dispute on ${d.finding}: ${cl(of(d).problem, 200)} (revy: ${cl(ans.why, 150)})`
  if (ans.verdict === 'withdrawn') { decided.set(d.finding, 'A'); continue }
  const id = await debateOrAsk(a, { item: d.finding, question: q, trigger: 'dispute', recommend: 'B', options: [`A: devy - no fix: ${d.evidence}`, `B: revy - fix it: ${ans.evidence || of(d).fix}`] }, 'Review')
  if (id) { decisions.push({ agent: a.id, item: d.finding, decisionId: id, question: q }); decided.set(d.finding, id) }
 }
 await Promise.all([...decided].filter(([k, v]) => ds.some((d) => d.finding === k) && !['A', 'B'].includes(v)).map(async ([k, id]) => {
  const w = (await waitAnswer(id, `dispute-wait:${a.id}`, WAIT_SLICES)) || '', ch = (/ANSWERED \S+:\s*(A|devy)\b/i.test(w) && 'A') || (/ANSWERED \S+:\s*(B|revy)\b/i.test(w) && 'B')
  if (ch) decided.set(k, ch)
  else if (/ANSWERED \S+:\s*\S/i.test(w)) { decided.set(k, 'B'); said.set(k, w.replace(/^[\s\S]*?ANSWERED \S+:\s*/i, '').trim()) }
 }))
 return open.filter((f) => decided.get(fkey(f)) !== 'A').map((f) => (said.has(fkey(f)) ? { ...f, fix: `${f.fix || ''} (owner: ${cl(said.get(fkey(f)), 300)})` } : f))
}
// one debate per run, else an A/B ask
async function debateOrAsk(a, d, ph, plain) {
 const arg = `-Item '${cl(d.item, 200)}' -Question "${cl(d.question, 400)}" -Options ${[].concat(d.options).slice(0, 2).map((o) => `"${cl(o, 300)}"`).join(',')}`
 const did = (s) => (((s && s.output) || '').match(/DECISION (\S+)/) || [])[1] || '', DOK = { ok: 'when it prints DECISION <id>' }
 const dm = stepOf('steps.buildy.debate', a, 'once')
 if (!plain && (d.owner || dm === 'always' || (dm === 'once' && !DEB.used++)) && await gate(ph)) {
  const mod = await agent(`Kind debate: & ${ORCH} debate start -Run ${RUN} -Agent ${a.id} ${arg} -Why '${d.trigger}'${d.owner ? ' -Owner' : ''}, then moderate the file it prints
as your agent definition says (advocate models: ${DM.join(', ') || MODELS.debate}); output = that file.${PATHS}`, { label: `debate:${a.id}`, phase: ph, schema: OK_SCHEMA, agentType: 'rechy', ...pick('debate') })
  const id = did(mod && mod.ok && await runStep(`& ${ORCH} debate ask -File '${mod.output}'`, `debate-ask:${a.id}`, ph, DOK))
  say(a, `debate (${d.trigger}) on ${d.item}: ${id ? `decision ${id}` : 'failed, plain ask'}`)
  if (id) return id
 }
 return did(await runStep(`& ${ORCH} decide ask -Run ${RUN} -Agent ${a.id} -Context "${cl(d.why || `${d.trigger || 'a review'} left 2 valid paths`, 200)}" ${arg}${d.recommend ? ` -Recommend ${d.recommend}` : ''}`, `decide:${a.id}`, ph, DOK))
}
// producers open: consumers wait
async function waitMerged(wait, label, tries = WAIT_SLICES) {
 for (let t = 0; t < tries && wait.length; t++) {
  const w = await runStep(`& ${DEV} pipes -Mrs ${urls(wait, ',')} -MaxMinutes 9 -UntilMerged`, label, 'Fix', { ok: 'when it prints JSON', slow: true, whole: true })
  let st
  try { st = JSON.parse((w && w.output) || '').mrs || [] } catch (e) { break }
  for (const s of st) if (s.status === 'merged') MERGED_SEEN.add(nu(s.mr))
  wait = wait.filter((m) => !MERGED_SEEN.has(nu(m.url)))
  if (st.some((s) => ['failed', 'canceled', 'closed', 'bad-url'].includes(s.status))) break
 }
}
async function producersOpen(a) {
 if (!DEPS[a.id].length) return []
 const prods = await Promise.all(DEPS[a.id].map((id) => SETTLED[id].p))
 const unmerged = (i) => !prods[i] || !prods[i].report || !prods[i].report.mrs.length ? [{ url: '' }] : prods[i].report.mrs.filter((m) => !m.merged && !MERGED_SEEN.has(nu(m.url)))
 const wait = DEPS[a.id].flatMap((id, i) => unmerged(i))
 if (wait.every((m) => m.url && ['SCHEDULED', 'WAIT'].includes(m.mergeState) && !isHeld(m))) await waitMerged(wait, `producer-wait:${a.id}`)
 return DEPS[a.id].filter((id, i) => unmerged(i).length)
}
async function ship(a, x) {
 const held = x.report.mrs.filter((m) => !m.merged && isHeld(m))
 if (held.length) say(a, `${held.length} MR(s) held for approval (holdMerge): ${urls(held)}`)
 if (!toShip(x.report).length) return x
 const late = await producersOpen(a)
 if (late.length) return { ...x, shipFindings: [BLOCK(x.report.mrs, `Producer(s) ${late.join(', ')} not merged: nor these (merge order).`, 'Merge the producer, then these.')], mergeOrderHeld: true }
 const open = toShip(x.report), cons = open.filter(isConsumer)
 const pairs = cons.flatMap((c) => open.filter(isProducer).map((p) => `${c.url}>${p.url}`))
 if (pairs.length) {
  const reg = await runStep(`& ${ORCH} track add -Task <task id: the MR title after the tracker tag, else the branch> -Mrs '${(cons[0] || open[0]).url}' -MergeAfter '${pairs.join(',')}'`,
   `order:${a.id}`, 'Fix', { ok: 'when its last line lists "merge-after:"' })
  if (!reg || !reg.ok || !/merge-after:/.test(reg.output)) return { ...x, mergeOrderHeld: true, shipFindings: [BLOCK(open, `Merge order not registered (${reg ? reg.output : 'the step returned nothing'}): nothing merged.`, `bossy.ps1 track add -Task <id> -MergeAfter '${pairs.join(',')}', then devtools.py merge`)] }
 }
 const go = async () => { const s = await agent(shipPrompt(a, x.report), { label: `ship:${a.id}`, phase: 'Fix', schema: REPORT, agentType: 'devy', ...pick('ship'), effort: 'low' })
  if (s) await waitMerged(s.mrs.filter((m) => m.mergeState === 'SCHEDULED' && isSerial(m)), `merge-wait:${a.id}`, 7)
  return s }
 const r3 = await (open.some(isSerial) ? (LINE = LINE.then(go, go)) : go())
 if (!r3) { say(a, `WARNING ship agent returned nothing - MRs not scheduled`); return x }
 const state = new Map(r3.mrs.map((m) => [nu(m.url), m.mergeState || (m.merged ? 'MERGED' : 'OPEN')]))
 const mrs = uniqMr(x.report.mrs).map((m) => { const s = m.merged ? 'MERGED' : (state.get(nu(m.url)) || m.mergeState || 'OPEN'); return { ...m, mergeState: s, merged: s === 'MERGED' } })
 const conflicts = mrs.filter((m) => m.mergeState === 'CONFLICT').map((m) => BLOCK([m], `Merge conflict outside append-only files: ${r3.summary}`.slice(0, 1500), 'wt sync, resolve by hand, re-check, push --force-with-lease, devtools.py merge again.'))
 const NEXT = { 'WAIT': 'devtools.py merge again later (or bossy.ps1 track run once the producer merged)',
  'PIPELINE_FAILED': 'reproduce the failing job through the gate (crafty.ps1 check), fix, push, merge again (a /buildy fix round)',
  'NOT_MERGED': 'read the MR state (approvals, draft, permissions), then devtools.py merge again or by hand', 'OPEN': 'devtools.py merge again' }
 for (const m of mrs.filter((m) => !isHeld(m) && m.mergeState in NEXT)) {
  conflicts.push({ mr: m.url, file: '-', severity: 'blocking', problem: `Not merged (${m.mergeState}): ${r3.summary}`.slice(0, 1500), fix: NEXT[m.mergeState] })
 }
 return { ...x, shipFindings: conflicts, report: { ...x.report, mrs, summary: `MR state (authoritative): ${mrs.map((m) => `${m.url} ${m.mergeState}`).join(', ')}\n\n${x.report.summary}` } }
}

const out = results.filter(Boolean), fromReports = (k) => out.flatMap((x) => (x.report ? x.report[k] : []))
for (const x of out) {
 if (x.error) { if (x.waitFor) say(x, `BLOCKED by unmerged producer(s) ${x.waitFor.join(', ')}: not started (outcome.afterMerge.next)`); else if (!x.blocked) say(x, `ERROR ${x.error}`); continue }
 const r = x.report
 say(x, `${r.mrs.filter((m) => m.merged).length}/${r.mrs.length} MRs merged, scheduled ${r.mrs.filter((m) => m.mergeState === 'SCHEDULED').length}, local ${ltOf(r).status || '?'}, done ${r.done.length}, deferred ${r.deferred.length}${x.blocked ? `, BLOCKED (${x.blocked})` : ''}`)
}
await measure('Fix')
await releaseAll(A.agents.map((a) => a.id), 'Fix')
const outcome = {
 agents: out,
 deferred: out.flatMap((x) => (x.report ? x.report.deferred.map((d) => ({ agent: x.id, ...d })) : [])),
 blocked: out.filter((x) => x.blocked).map((x) => ({ agent: x.id, why: x.blocked, ...(x.waitFor ? { blockedBy: x.waitFor } : {}) })),
 decisions,
 envFixes,
 needsLiveCheck: fromReports('needsLiveCheck'),
 seed: fromReports('seed'),
 openFindings: out.flatMap((x) => [...(x.fixed ? [] : (x.findings || []).filter(mustFix)), ...(x.shipFindings || [])]),
 followUps: out.flatMap((x) => (x.followUps || []).map((f) => ({ agent: x.id, ...f }))),
 testerGuides: out.filter((x) => x.report).map((x) => ({ agent: x.id, ...(isFnd(A.agents.find((g) => g.id === x.id)) ? { guide: 'exempt', docsExempt: true } : { guide: x.report.testerGuide || 'MISSING' }) })),
 budget: { cap: BUD.cap, estimate: BUD.estimate, spent: BUD.spent, stopped: BUD.stop, handoffs: out.filter((x) => /Handoff:/.test((x.report || {}).summary || '')).map((x) => x.id) },
}
const orig = (id) => A0.agents.find((g) => g.id === id)
const leftover = [...out.filter((x) => x.budgetStopped).map((x) => orig(x.id)).filter(Boolean), ...(BATCH ? A0.agents.slice(BATCH) : [])]
const resMap = Object.fromEntries(out.filter((x) => x.budgetStopped).map((x) => { const r = x.report || {}; return [x.id, { ...(RES[x.id] || {}), state: 'budget stop', skip: [...new Set([].concat((RES[x.id] || {}).skip || [], cnt(r.mrs) && ltOf(r).status === 'PASS' ? ['build'] : []))], mrs: r.mrs || [], doc: r.testerGuide || '', worktrees: r.worktrees || [] }] }))
if (leftover.length) { outcome.next = nextCall(leftover, Object.keys(resMap).length ? { mode: 'resume', resume: resMap } : {}); log(`NEXT: ${leftover.length} area(s) continue in a new run: ${leftover.map((g) => g.id).join(', ')} (outcome.next)`) }
const held = out.filter((x) => x.waitFor)
if (held.length) outcome.afterMerge = { waitFor: uniq(held.flatMap((x) => x.waitFor)), next: nextCall(held.map((x) => orig(x.id))) }
for (const g of outcome.testerGuides) if (g.docsExempt) log(`${g.agent}: ${g.guide}`); else if (CFG.humanDoc !== false && (!g.guide || g.guide === 'MISSING' || /^none/i.test(g.guide))) log(`${g.agent}: no human testing doc (${g.guide}): the coordinator gets one before testers start`)

// ---- deploy: merged work joins the deploy batch (bossy E5)
phase('Deploy')
const shipped = stepOf('steps.buildy.deployBatch', null, 'on') === 'off' ? (log('deploy batch: off (steps.buildy.deployBatch): a person names the MRs in deploy <env>'), []) : out.flatMap((x) => (x.report && x.resumed !== 'done' && !DV(x) ? x.report.mrs.filter((m) => m.merged || m.mergeState === 'SCHEDULED').map((m) => m.url) : []))
const dp = shipped.length ? await runStep(`# record the merged MRs as pending only: this step deploys nothing and asks nobody
if (Test-Path '${KIT}/skills/bossy/adapters/deploys.ps1') { & ${ORCH} deploy request -Mrs ${shipped.join(',')} -Run ${RUN} -Note "buildy ${RUN}" -Json -Quiet } else { 'NO-DEPLOYS' }`,
 'deploy-batch', 'Deploy', { whole: true }) : null
if (dp && /NO-DEPLOYS/.test(dp.output || '')) log('deploy batch skipped: no deploys adapter in this kit (merged work waits for a person)')
else if (shipped.length) {
 try { outcome.deployBatch = JSON.parse((dp && dp.output) || '[]') } catch (e) { outcome.deployBatch = { raw: dp ? dp.output : 'deploy-batch agent returned nothing' } }
 const ask = Array.isArray(outcome.deployBatch) && outcome.deployBatch.some((p) => p && p.trigger === 'ask')
 log(ask ? `DEPLOY ASK: ${shipped.length} MR(s) merged; the coordinator asks the owner once per env (bossy.ps1 deploy plan)`
  : `DEPLOY BATCH: ${shipped.length} MR(s) merged; they wait for a person's "deploy <env>" (nobody asks)`)
}

// ---- learn: signals for /tidy
phase('Learn')
const retroDue = (o) => { log('RETRO DUE: run /tidy once no other workflow of this session runs'); return { ...o, retroDue: true } }
const eventful = out.some((x) => x.error || x.blocked || x.fixed !== undefined || cnt(x.findings) || (x.report && x.report.deferred.length)) || outcome.openFindings.length > 0 || decisions.length > 0 || envFixes.length > 0
if (LEARN === false || (LEARN === 'auto' && !eventful)) {
 await runStep(`& ${ORCH} cleanup -Quiet -WorktreeIdleHours 0`, 'cleanup', 'Learn')
 return retroDue(outcome)
}
const learned = await agent(`Kind retro (learn step): record this /buildy run's signals.${PATHS}
Outcome (JSON):
${JSON.stringify(outcome).slice(0, 60000)}

1. One signal per notable event (failures, local rounds, blocks, decisions, findings, deferrals, budget stops, handoffs, slow or unusually good): & ${ORCH} learn -Skill <crafty|envy|other skill> -Kind <kind> -Text "<what + fix>" -Ref <id> -Source workflow
2. & ${ORCH} cleanup -WorktreeIdleHours 0: mention what it freed.
Return how many signals you recorded.`, { label: 'learn', phase: 'Learn', schema: LEARN_SCHEMA, agentType: 'kitty', ...pick('learn'), effort: 'low' })
if (learned) log(`learn: ${learned.signals} signal(s)`)
return retroDue(outcome)
