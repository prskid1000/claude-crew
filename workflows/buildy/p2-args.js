// ---- args: the run's input, checked
// args (`.args.json`: devtools.py render writes it; unknown keys refused, badArgs): brief (required), agents[] (the spec's,
//   no repos / services; migrationRange -> migrations, startAfter -> dependsOn / note; + kind, branch(es), debate), mode
//   (feature | bugfix | resume), mandate, task, openQuestions, holdMerge, kitDir, label, debateModels, resume + config
//   (bossy.py recover), complex, phases, learn (+ 'auto'), batch, runtimeDir, run, argsFile, steps (class b: + stepsDecision;
//   c: refused), localWaiver
// returns: outcome, { resumedDone } / { refused, batch | taskGaps, next } / { spikeOpen, next }
const ARG0 = (() => { try { return (typeof args === 'string' ? JSON.parse(args) : args) || {} } catch { throw new Error('args: not JSON; pass the args object (workflows/buildy.js "args" comment), e.g. the content of briefy\'s <brief>.args.json') } })()   // a large object can arrive as its JSON text
// {argsFile} alone: a steppy reads the file; launch -Self -Canon (record-args) then checks the copy against it
const fileArgs = async (a) => { const r = await agent1(`STEP: Read ${a.argsFile} with the Read tool (a relative path is from the workspace root) and return ok=true with output = its whole content, byte for byte, nothing else; not found or not JSON: ok=false, output = the error.`,
 { label: 'read-args', phase: 'Build', schema: OK_SCHEMA, agentType: 'steppy', model: TIERS.balanced, effort: 'low' }).catch((e) => ({ ok: false, output: String(e.message || e) }))
 let j; try { j = JSON.parse(unwrap(r && r.output)) } catch { }
 if (!r || !r.ok || !j || typeof j !== 'object' || Array.isArray(j)) throw new Error(`args.argsFile ${a.argsFile}: not read (${String((r && r.output) || 'no answer').slice(0, 120)}); pass its content as args`)
 return { ...j, ...a } }
const A0 = ARG0.argsFile && !ARG0.brief && !ARG0.agents ? await fileArgs(ARG0) : ARG0
const cnt = (x) => (x || []).length, ltOf = (r) => r.localTest || {}, ls = (x) => [].concat(x || []), say = (a, s) => log(`${a.id}: ${s}`), halt = (x) => ({ ...x, budgetStopped: true }), urls = (l, s = ', ') => l.map((m) => m.url).join(s)
const BATCH = A0.batch > 0 && Array.isArray(A0.agents) && A0.agents.length > A0.batch ? A0.batch : 0
const IN = BATCH ? A0.agents.slice(0, BATCH) : A0.agents || []
const own = (gs) => gs.map((a) => ({ ...a, dependsOn: ls(a.dependsOn).filter((p) => gs.some((b) => b.id === p)) }))
const A = BATCH ? { ...A0, agents: own(IN) } : A0
const KIT = (A.kitDir || '.claude').replace(/[\\/]+$/, '')
const K = `${KIT}/skills/crafty`
const DEV = `${KIT}/kitlib/crafty/crafty.py`
const DT = `${KIT}/kitlib/crafty/devtools.py`
const ORCH = `${KIT}/kitlib/bossy/bossy.py`
const RT = (A.runtimeDir || `${KIT}/.runtime`).replace(/[\\/]+$/, '')
// = kit.example.json _paths (lint RUNTIME-MAP)
const KP = {"runtime": {"launches": "work/launches/", "agents": "work/agents/"}, "durable": {}}
const rp = (n) => (n in KP.durable ? `${KIT}/.state/${KP.durable[n]}` : `${RT}/${KP.runtime[n]}`).replace(/\/$/, '')
const PATHS = (/^([A-Za-z]:|[\\/])/.test(KIT) ? '' : '\nKit paths below are relative to the workspace root (where this session started); make them absolute.') +
 '\nKit commands run in Bash as written.'   // relayed chat: skills/crew/SKILL.md "Working with others"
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
const DONE_STEPS = ['build', 'review', 'ci', 'merge', 'testing-doc', 'tracker']   // recover's per-area skip list (STEPS: the leaf values)
const skips = (a, s) => [].concat((RES[a.id] || {}).skip || []).includes(s)
const allDone = (a) => DONE_STEPS.every((s) => skips(a, s))
if (!['feature', 'bugfix', 'resume'].includes(MODE)) throw new Error(`args.mode '${MODE}' is not supported`)
const unk = (o, keys, pre = '') => Object.keys(o).filter((k) => !keys.split(' ').includes(k)).map((k) => pre + k)
// a standing local-waiver rule id too: decide check -Id rule-... -Gate proof records it as the word (tidy-23)
const DEC_ID = /^(?:(?:dec|rule)-[a-z0-9]+(?:-[a-z0-9]+)*|d-\d{14}-[\w-]+)$/
const badId = (v, k) => v !== undefined && !DEC_ID.test(v) ? [`${k} (a decide id: dec-..., d-... or a standing rule-...)`] : []
const badArgs = [...unk(A0, 'brief agents openQuestions mandate mode resume complex phases holdMerge learn batch kitDir runtimeDir run label debateModels task config argsFile steps stepsDecision localWaiver'), ...badId(A0.localWaiver, 'localWaiver'), ...A.agents.flatMap((a) => [...unk(a, 'id items area paths note kind complex model effort dependsOn migrations branch branches debate task tasks shipAlone localWaiver specIds', `agents.${a.id}.`),
 ...badId(a.localWaiver, `agents.${a.id}.localWaiver`),
 ...(a.debate && ls(a.debate.options).length !== 2 ? [`agents.${a.id}.debate.options (2)`] : []),
 ...(a.debate && a.debate.recommend !== undefined && !/^[AB]$/i.test(a.debate.recommend) ? [`agents.${a.id}.debate.recommend (A|B)`] : [])])]
if (badArgs.length) throw new Error(`buildy.js args refused: unknown ${badArgs.join(', ')}; free text: agents[].note or the brief; devtools.py render writes valid args (migrationRange -> migrations, startAfter -> dependsOn / note)`)
if (!A.mandate || !A.mandate.length) log('WARNING: no args.mandate (owner words): agents may drop items for the latest chat message.')
const RUN = A.run || 'buildy-' + (A.brief.split(/[\\/]/).pop().toLowerCase().replace(/\.md$/, '').match(/[a-z0-9]+/g) || ['wave']).slice(0, 3).join('-')
let LEARN = true   // steps.dev.learn from CONFIG (takeConfig)
const PHASED = A.phases !== false && MODE !== 'resume'
// 9 min pipes slices; 1 min decide wait slices (one foreground 1-min call per step, the loop reruns it)
let WAIT_SLICES = 34, ASK_SLICES = 300, ENV_FIX_CYCLES = 2
let HOLD = [], HOLD_NOTE = ''
const hold = (h) => { HOLD = [...HOLD, ...(h === true ? ['*'] : [].concat(h || []).map((x) => String(x).toLowerCase().replace(/\/+$/, '').split('/').pop()))]
 HOLD_NOTE = HOLD.length ? `\nMERGE HOLD: never merge or schedule MRs in ${HOLD.includes('*') ? 'ANY repo' : HOLD.join(', ')} (a person merges): open, merged=false, "held for approval".` : '' }; hold(A.holdMerge)
const has = (f, u) => new RegExp(u.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?!\\d)').test(String(f.mr || ''))
// one MR key <repo>!<iid> for every form (.../-/merge_requests/<n>, .../merge_requests/<n>, a sub-page, group/repo!n): one MR stored twice stays one
const nu = (u) => { const s = String(u || '').replace(/[?#].*$/, '').replace(/\/+$/, '').toLowerCase(), m = /\/([^/]+)\/(?:-\/)?(?:merge_requests|pulls?|pull-requests|pullrequest)\/(\d+)(?:\/|$)/.exec(s) || /([^/\s!]+)!(\d+)$/.exec(s); return m ? `${m[1]}!${m[2]}` : s }
const uniqMr = (l) => l.filter((m, i) => l.findIndex((n) => nu(n.url) === nu(m.url)) === i).map((m) => ({ ...m, merged: l.some((n) => nu(n.url) === nu(m.url) && n.merged) }))   // merged is final: any copy
// a report's mrs: MR links or <repo>!<iid> only; a URL an agent built from remote + branch (github.com/origin/<branch>, faults 2026-12-09) = no MR yet
const MR_LINK = /(\/(-\/)?(merge_requests|pulls?|pull-requests|pullrequest)\/\d+|^[\w./-]+!\d+)(\/(diffs|commits|pipelines|changes|files|checks|overview))?$/i
const MR_PAGE = /(\/(?:-\/)?(?:merge_requests|pulls?|pull-requests|pullrequest)\/\d+)\/(?:diffs|commits|pipelines|changes|files|checks|overview)\/?(?=[?#]|$)/i   // a sub-page: the bare MR link kept
const mrRefs = (r, label) => { if (!r || !Array.isArray(r.mrs)) return r; const bad = r.mrs.filter((m) => !MR_LINK.test(String((m && m.url) || '').replace(/[?#].*$/, '').replace(/\/+$/, '')))
 if (bad.length) log(`${label}: no MR yet: ${bad.map((m) => (m && m.url) || '(no url)').join(', ')} is no MR link (<host>/.../merge_requests/<iid> or <repo>!<iid>): left out`)
 const mrs = r.mrs.filter((m) => !bad.includes(m)).map((m) => (MR_PAGE.test(m.url) ? { ...m, url: m.url.replace(MR_PAGE, '$1') } : m))
 return bad.length || mrs.some((m, i) => m !== r.mrs[i]) ? { ...r, mrs, ...(bad.length ? { noMr: [...ls(r.noMr), ...bad.map((m) => String((m && m.url) || ''))] } : {}) } : r }
const ENV = (name) => PATHS + AGENT_ENV(name), AGENT_ENV = (name) => `
AGENT NAME: start every shell command with  export CLAUDE_AGENT='${name}';  - the build gate's
owner name for your builds (shell state does not persist).`

const S = { type: 'string' }, SA = { type: 'array', items: S }, B = { type: 'boolean' }, N = { type: 'number' }, dsc = (d, t = S) => ({ ...t, description: d }), arr = (i, d) => (d ? { type: 'array', items: i, description: d } : { type: 'array', items: i }), obj = (p, req = Object.keys(p)) => ({ type: 'object', properties: p, required: req })
const GUIDE_RX = '^(https?://|[A-Za-z]:[\\\\/]|/|n/a: \\S)'   // a doc link, a kept file (reports.type markdown / html) or n/a with its why
const REPORT = {
 type: 'object',
 properties: {
  mrs: arr(obj({ url: dsc('the MR link the host printed (.../merge_requests/<iid>, .../pull/<n>); no MR yet: no entry'), repo: S,
   merged: dsc('only on a confirmed merge (MERGED printed, or the host)', B),
   mergeState: { ...S, enum: ['MERGED', 'SCHEDULED', 'WAIT', 'CONFLICT', 'PIPELINE_FAILED', 'NOT_MERGED', 'OPEN'] }, items: dsc('item ids it carries', SA), head: dsc('head commit sha') }, ['url', 'repo', 'merged'])),
  worktrees: SA,
  done: dsc('item ids done: local pass, MR open', SA),
  deferred: arr(obj({ id: S, reason: S, ownerDecided: B, kind: { enum: ['code', 'people'], description: 'people: no code' } }, ['id', 'reason'])),
  needsDecision: arr(obj({ item: S, decisionId: dsc('decide ask id'), question: S }), 'items waiting on the owner'),
  debate: arr(obj({ item: S, question: S, options: SA, recommend: { ...S, enum: ['A', 'B'], description: 'the default when the owner is not sure' } }, ['item', 'question', 'options', 'recommend']), '2 paths no test settles: "A: <label> — <effect>"'),
  disputes: arr(obj({ finding: S, evidence: S }), 'contested findings; evidence: file:line, test or measurement'),
  needsEnvFix: arr(obj({ item: S, envFixId: dsc('decide ask -Kind envfix id'), need: S }), 'items waiting on a coordinator env fix'),
  localTest: { type: 'object', properties: {
   status: { ...S, enum: ['PASS', 'FAIL', 'BLOCKED', 'NONE'], description: 'PASS goals met, clean logs · FAIL · BLOCKED owner / remote-only · NONE no local env' },
   decisionId: dsc('NONE: the decide id (dec-... or d-...) your agent note names, copied exactly; empty only when the note names none (the merge is then held)'),
   fallback: { ...S, enum: ['ci', 'unit'], description: 'NONE: the localFallback that passed' },
   unitRun: { ...obj({ command: S, result: S }), description: 'fallback unit: check + result' },
   blockedKind: { ...S, enum: ['decision', 'remote'], description: 'BLOCKED: owner / remote-only system' },
   blockedReason: dsc('decision id or remote dependency'),
   envGap: dsc('FAIL: every failing goal is an env gap', B),
   env: dsc('<env> r<n> | none: <why>'), rounds: N,
   failing: dsc('failing goal ids, a line each', SA),
   goalsDoc: dsc('cases render <task> goals path') }, required: ['status', 'env', 'rounds', 'failing', 'goalsDoc'] },
  needsLiveCheck: SA,
  deviations: DEVIATIONS,
  specRules: arr(obj({ id: dsc('S-id (no spec: an acceptance line, "A1")'), state: { ...S, enum: ['as-written', 'different', 'missing'] }, where: dsc('file:line of the code'), test: dsc('the case id or test that proves it'), decision: dsc('different / missing: the owner decision id; else empty') }, ['id', 'state', 'where', 'test', 'decision']),
   'every rule of your area: judged by the reviewer from the code; no spec and no acceptance lines: []. With a spec the goals doc carries the same list (cases add "specRules"): precheck PROOF refuses a gap or an open decision'),
  assumptions: ASSUMPTIONS,
  testerGuide: { ...S, pattern: GUIDE_RX, description: 'human testing doc link or kept file path (devtools.py finish publishes it), or "n/a: <why>" (handoff, no UI change); never empty or MISSING' },
  seed: dsc('seed after deploy', SA),
  foreignHooks: SA,
  summary: dsc('<=200 words; merge state: mrs'),
  handoff: dsc('handoff only: resume brief path'),
  runId: dsc('the RUN-ID board join gave you when it differs from devy-<area> (PARALLEL / REFUSED); it holds your leases'),
 },
 required: ['mrs', 'worktrees', 'done', 'deferred', 'needsDecision', 'localTest', 'needsLiveCheck', 'seed', 'foreignHooks', 'summary', 'testerGuide', 'specRules', 'assumptions'],
}
const REVIEW_SCHEMA = obj({ findings: arr(obj({ mr: S, file: S, line: N, severity: { ...S, enum: ['blocking', 'should-fix', 'nit'] }, problem: S, fix: S }, ['mr', 'file', 'severity', 'problem', 'fix'])),
 rules: arr(obj({ id: S, state: { ...S, enum: ['as-written', 'different', 'missing'] }, where: dsc('file:line you read') }), 'kind mr: each rule of the area judged from the code; other kinds: []'), assumptions: ASSUMPTIONS })
const mustFix = (f) => f.severity === 'blocking'   // should-fix -> MR Follow-ups (owner 2026-11-26)
const CI_SCHEMA = obj({ done: B, findings: REVIEW_SCHEMA.properties.findings })
const VERDICT = obj({ recommend: { ...S, enum: ['A', 'B'] }, why: S, settleBy: S }, ['recommend', 'why'])   // the debate summariser's answer
// an option is picked when the answer is one line: the option word alone or then : - . ! ( (decide wait's [Rationale] tags dropped);
// "A lot is broken" or a second line is free text
const PICKED = (w, words) => new RegExp(`^(${words})[ \\t]*(?:[:\\-.!(][^\\n]*)?$`, 'i').test(String(w).replace(/^[\s\S]*?ANSWERED \S+:[ \t]*/, '').trim().replace(/( \[(Rationale|scope word):[^\]]*\])+$/, ''))
const PERSON_OK = (w) => PICKED(w, 'A|approved?')
const REDO =/^(review|migration-review|dispute|none-word|budget|producer-wait|merge-wait|ci|followups)(?=:|$)/, EDIT = /^(build|ship|track|handoff|local|local-strong|fix|resume|envfix-resume|postmerge|loop|docs):/
// a devy that joined under another RUN-ID holds its leases there: releaseAll frees it too
const OTHER_RID = {}, noteRid = (o, r) => { const ar = String(o.label || '').split(':')[1], ri = r && typeof r.runId === 'string' ? r.runId.trim() : ''; if (o.agentType === 'devy' && ar && /^devy-[\w.-]+$/.test(ri)) (OTHER_RID[ar.split('@')[0]] = OTHER_RID[ar.split('@')[0]] || new Set()).add(ri) }
// hollow: an agent ended its turn while a wait ran; relaunched from its checkpoint (RELAUNCH: the shared section)
const hollow = (r, keys, work) => { if (!r || typeof r !== 'object' || r.skipped || r.handoff || !Array.isArray(r[keys[0]]) || keys.some((k) => ls(r[k]).length)) return false
  const st = ltOf(r).status; if (st === 'FAIL' || st === 'BLOCKED') return false   // a real verdict, never dead
  return PENDING.test(JSON.stringify(r)) || (work && (!st || st === 'NONE') && !ls(r.worktrees).length) }
// a step with no result after its relaunches stops with this reason; resume = checkpoint -Read
let RETRY_ON = false
const stopWhy = (a, what) => { const rid = [...(OTHER_RID[a.id] || [])].pop(); return `${what} agent returned no usable report (none or hollow) ${RETRY_ON ? `after ${RELAUNCH} relaunches` : 'with no relaunch (step retry off)'}: resume at its checkpoint (crafty.py checkpoint -Agent ${rid || `<devy run id of ${a.id}: bossy.py board>`} -Read)` }
const WORK_KEYS =['done', 'mrs', 'deferred', 'needsDecision', 'needsEnvFix', 'debate', 'disputes']
// a STEP prompt goes to Bash as written: its note holds no <...> (a redirect)
const relaunchNote = (n, ed, step) => step ? `RELAUNCH ${n} of ${RELAUNCH}: no report came back; rerun the same command.\n` : `RELAUNCH ${n} of ${RELAUNCH}: no report came back${ed ? ` (or an empty one). First find what is done: python -X utf8 ${DEV} checkpoint -Agent <your RUN-ID> -Read, origin wip/<your branch> (the last WIP snapshot: git fetch origin, restore its files), wt lease + wt status, git log, board, MR state; never apply a change twice; then ` : `: first python -X utf8 ${DEV} checkpoint -Agent <your RUN-ID> -Read (resume there), then `}do it now (a merged MR: report it, never merge twice). Wait in the foreground; never end your turn while a wait runs.\n`
try { RETRY_ON = true; agent = async (p, o = {}) => { const ed = EDIT.test(o.label), tries = ed || REDO.test(o.label) ? RELAUNCH : 0; let r, err
 for (let n = 0; n <= tries; n++) {
  if (n) { log(`${o.label}: relaunch ${n}/${tries} (${err ? String(err.message || err).slice(0, 80) : r ? 'hollow report' : 'no report'})`); if (typeof setTimeout === 'function') await new Promise((ok) => setTimeout(ok, 20000)) }   // param-ok: relaunch back-off
  const o2 = n ? { agentType: 'devy', ...o, label: `${o.label}@redo${n > 1 ? n : ''}` } : o
  const p2 = n ? p.replace(/^(STEP: )?/, `$1${relaunchNote(n, ed, o2.agentType === 'steppy')}`) : p
  try { err = null; r = await ((o2.agentType === 'steppy' && unfilled(p2, o2.label)) || agentUp(p2, o2)) } catch (e) { if (!tries || LIMIT.test(String(e.message || e))) throw e; err = e; r = null }
  noteRid(o2, r); if (r && !hollow(r, WORK_KEYS, ed)) return mrRefs(r, o2.label) }
 if (err) throw err; return null } } catch { log('WARNING: no step retry') }
const SO = (label, phase, model = MODELS.step) => ({ label, phase, schema: OK_SCHEMA, model, effort: 'low' })
const runStep = (cmd, label, phaseName, { ok = 'when it ran', slow = false, whole = false, again = '' } = {}) => unfilled(cmd, label) ||
 agent(`STEP: run exactly this in Bash${STEP_BG(slow)} and return ok=true ${ok} (else ok=false) with ${whole ? 'its full output' : 'its last output line'}, nothing else.${again}${PATHS}\n${cmd}`, { ...SO(label, phaseName), agentType: 'steppy' })

const WHY = `WHY: ${A.mandate && A.mandate.length ? `the owner asked for this, verbatim:\n${[].concat(A.mandate).map((m) => `  "${m}"`).join('\n')}\n` : ''}Your items below ARE that request.
`
// stage -> tier (TIERS, MODELS: the shared section)
const MT = { spike: TS, debate: TB, build: TB, review: TS, ci: TF, ship: TF, docs: TB, learn: TF, complex: TB, retest: TS, retestEffort: 'high', step: TF, stepRetry: TB }
setStr(TIERS, (A0.config || {}).tiers); tierModels()
const recOk = (s) => /\bRECORDED\b/.test(s) && jl('CONFIG', s) && jl('BUDGET', s) && (/^SUM (\w+)/m.exec(s) || [])[1] === fnv((s.match(/^(BUDGET|CONFIG|TASKS|AREA TASK).*/gm) || []).join('\n'))
// repos[].role (name / alias): merge order
const CFG = { roles: {}, local: {}, serial: [] }
function takeConfig(out) {
 const c = jl('CONFIG', out)
 // args.config wins (a resume replays the cached CONFIG)
 const ov = A0.config || {}; setStr(TIERS, c.tiers); setStr(MT, c.models); setStr(TIERS, ov.tiers); setStr(MT, ov.models); tierModels()
 CFG.roles = c.roles || {}; CFG.serial = ls(c.serial)
 CFG.local = c.local || {}; CFG.humanDoc = c.humanDoc; CFG.localWaiverRule = c.localWaiverRule; if (c.runOn) RUNON = c.runOn
 hold(c.holdMerge); STEPS = c.steps || STEPS
 WAIT_SLICES = Math.ceil(stepOf('ask.waitMinutes', null, 300) / 9); ASK_SLICES = Math.ceil(stepOf('ask.waitMinutes', null, 300)); ENV_FIX_CYCLES = stepOf('ask.envFixCycles', null, 2)
 const rl = [ov.relaunchTries, c.relaunchTries].find(Number.isFinite); if (rl !== undefined) RELAUNCH = Math.max(0, Math.min(5, Math.round(rl)))
 LEARN = { on: true, off: false, auto: 'auto' }[stepOf('steps.dev.learn', null, 'on')]   // args.learn: a run pin in CONFIG (usage.workflow_steps)
}
// a mode use mid-run (LIVE line) re-pins the run's steps: reloaded once, when the first area reaches Review
let RELOAD = null
const reloadSteps = () => (RELOAD = RELOAD || runStep(`python -X utf8 ${KIT}/kitlib/bossy/kitbag.py settings mode run '${RUN}'`, 'steps-reload', 'Review', { ok: 'when it prints a STEPS line', whole: true })
 .then((r) => { const o = unwrap(r && r.output), m = /^STEPS (\{.*\})$/m.exec(o), s = jl('STEPS', o); if (s && s._ && m && (/^SUM (\w+)/m.exec(o) || [])[1] === fnv(m[1])) STEPS = s }, () => {}))
// ---- record-args: the launch record
async function recordArgs(wf, run, a, phaseName, plan0) {
 const plan = packPlan(plan0), json = JSON.stringify(a), w = !!a.argsFile, file = a.argsFile || `${rp('launches')}/args-${wf}-${run.replace(/[^\w.-]/g, '_')}.json`
 const mk = (vf) => `STEP: record this workflow's launch args (crash recovery):${PATHS}
${w ? '' : `1. Write the line between the markers to ${file} (Write tool), byte for byte: one line of JSON, no markers:
<<<ARGS
${json}
ARGS>>>
`}${w ? 1 : 2}. Run in Bash, as one call: python -X utf8 ${ORCH} launch -Self -Script ${wf}.js -Run '${run}' -ArgsFile '${file}' ${w ? '-NoTasks ' : `-Fnv ${fnv(json)} `}-Canon ${fnv(canon(a).sort().join('\n'))} ${vf}-Plan '${plan}'
Return ok=true when it prints RECORDED, else ok=false; output = every line it printed, RECORDED through SUM, whole (long BUDGET / CONFIG JSON lines too: SUM checks them) ${w ? '' : '(MISMATCH: write the file again once, re-run).'} (LIVE: stop, no re-run.)`
 for (const [label, vf] of [['record-args', ''], ['record-args-retry', ''], ['record-args-verify', '-Verify ']]) {
  const r = await agent(mk(vf), { ...SO(label, phaseName, label !== 'record-args' || (!w && json.length > 6000) ? MODELS.stepRetry : MODELS.step), agentType: 'steppy' }), out = unwrap(r && r.output)
  const lv = /^LIVE .*/m.exec(out)   // the live clone lags or a pull changed workflows/: a retry would record on the old script
  if (lv) throw new Error(`${lv[0]} (not started)`)
  if (r && r.ok && recOk(out)) return out
  log(`${label}: echo unusable: ${out.slice(0, 160)}`)
 }
 throw new Error(`launch -Self output re-worded twice: not started${w ? ` (or ${file} differs)` : ''}`)
}
async function recordTasks(run, a, ph) {
 if (!a.argsFile) return ''
 for (const l of ['record-tasks', 'record-tasks-retry']) {
  const r = await runStep(`python -X utf8 ${ORCH} launch -Tasks -Run '${run}' -ArgsFile '${a.argsFile}'`, l, ph, { ok: 'when it prints TASKS DONE', slow: true, whole: true }), o = unwrap((r || {}).output)
  if (r && r.ok && /^TASKS DONE/m.test(o) && (/^SUM (\w+)/m.exec(o) || [])[1] === fnv((o.match(/^(TASKS|AREA TASK).*/gm) || []).join('\n'))) return o
 }
 throw new Error('launch -Tasks re-worded twice')
}
// ---- budget: over the cap refused; at stopAt the rest -> next
const BUD = { cap: 0, estimate: 0, stopAt: 0.8, spent: 0, guess: 0, stop: false, unit: 0 }
// pre: end commands first, same step (whole output: budget's JSON line + their lines, returned)
async function measure(phaseName, pre = []) {
 const r = await runStep([...pre, `python -X utf8 ${ORCH} budget -Run '${RUN}' -Json`].join('; '), 'budget', phaseName, { whole: pre.length > 0 }).catch(() => null)
 const out = unwrap(r && r.output).split('\n'), j = out.filter((l) => l.startsWith('{')).pop()
 try { BUD.spent = JSON.parse(j).spent; BUD.guess = 0 } catch {}
 return r ? out.filter((l) => l.trim() && l !== j) : null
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
