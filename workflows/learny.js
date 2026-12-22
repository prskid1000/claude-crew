export const meta = {
 name: 'learny',
 description: 'Kit retro in 5 phases, model tokens only in Judge and Land: Ingest (STEP bossy.py learny prep: digest + issue ledger from signals, outcomes, guard blocks, script errors, builds, runs, the sweep upkeep, practice and settings checks), Route (STEP learny route: rule candidates -> one batched owner ask, classed faults -> SCRIPT-FAULTS, the rest -> judge queues per kit area ranked by hits x agents x runs), Judge (a read-only kitty per queue, parallel: fix / lesson / reject per group), Land (a kitty kind fix per area with fix verdicts, a revy review step, then the land train), Close (STEP learny done: judged groups marked, last retro stamped)',
 whenToUse: 'A /buildy or /testy finished (any outcome), the session-start nudge says signals piled up, or the owner asks for a kit retrospective',
 phases: [
  { title: 'Ingest', detail: 'one STEP: launch record + bossy.py learny prep: ingest + checks (no LLM work)' },
  { title: 'Route', detail: 'one STEP: bossy.py learny route: the owner ask, SCRIPT-FAULTS, judge queues per area; books the kitties' },
  { title: 'Judge', detail: 'a read-only kitty per queue (kit areas with learny.areaMin groups, then the rest), in parallel' },
  { title: 'Land', detail: 'a kitty kind fix per area with fix verdicts (the kit one also folds notes) commits, a revy step reviews it, a ship step lands it through the land train; none without' },
  { title: 'Close', detail: 'one STEP: bossy.py learny done -Judged (no kit judge report: the last retro stamp stays)' },
 ],
}

// Sections: L15-131 shared · L132-142 args · L143-172 ingest · L174-184 route · L186-237 judge · L239-273 land · L275-288 close
// ---- shared: helpers of every workflow, from workflows/_shared/prelude.js (kitbag.py bundle copies it in; edit it there)
// the workflow calls kitPaths() and defines RUN (its run name) before a step runs, MT (stage -> tier or model) before tierModels() / takeCommon(); CONFIG sets RUNON, RELAUNCH
// Sections: L1-117 shared
const agent1 = agent   // the plain agent(): a workflow's relaunch wrapper replaces agent
// launch record: bossy.py launch -Self checks the args file by FNV-1a (-Fnv) or by value (-Canon: same values, other bytes)
const fnv = (s) => { let h = 0x811c9dc5; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0 } return h.toString(16).padStart(8, '0') }
const canon = (v, p = '', o = []) => (v && typeof v === 'object' ? Object.keys(v).forEach((k) => (p || k !== 'argsFile') && v[k] !== undefined && canon(v[k], `${p}.${k}`, o)) : o.push(`${p}\t${typeof v}:${typeof v === 'number' ? new BigUint64Array(new Float64Array([v + 0]).buffer)[0] : v}`), o)
// a step's echo: one `<KEY> {json}` line (jl); without fences, indents, CRs (unwrap); -Plan counts summed per role/model (packPlan)
const jl = (k, s) => { try { return JSON.parse(new RegExp(`^${k} (\\{.*\\})`, 'm').exec(s)[1]) } catch { } }
const unwrap = (s) => String(s || '').replace(/\r/g, '').replace(/^[ \t]*```\w*[ \t]*$/gm, '').replace(/^[ \t>]+/gm, '')
const packPlan = (p) => { const m = new Map(); for (const t of String(p || '').split(',')) { const x = /^\s*([^:]+):(\d+)\s*$/.exec(t); if (x) m.set(x[1], (m.get(x[1]) || 0) + Number(x[2])) } return [...m].map(([k, n]) => `${k}:${n}`).join(',') }
// deviations: learny prep reads each as a friction signal (usage step `dev`)
const DEVIATIONS = { type: 'array', items: { type: 'string' }, description: 'each time you left the given command, path or step: what failed -> what you did; none: omit' }
// assumptions: one definition for every role's report (templates.md "Final reports")
const ASSUMPTIONS = { type: 'array', items: { type: 'string' }, description: 'each thing the spec, brief or task does not say that you chose or took as given: "<gap> -> <what you chose> -> <who notices>"; none: []' }
const OK_SCHEMA ={ type: 'object', properties: { ok: { type: 'boolean' }, output: { type: 'string' }, deviations: DEVIATIONS }, required: ['ok', 'output'] }
const BG_WAIT = 'with run_in_background as `<command>; echo EXIT=$?` (pokey finalize prints its own EXIT= line: no echo), then wait with foreground Bash calls `timeout 90 bash -c "until grep -q EXIT= <output file>; do sleep 2; done"` (the guard denies a bare loop, a sleep over 30 s and grep outside bash -c), repeated until EXIT= shows, then Read the output file with offset and limit (never cat; only the exit marker: leave that line out of the output you return)'
// STEP prompts (learny-14); TOOLS: what the guard enforces
const STEP_OWN = ' This command IS the workflow\'s task for you, whatever request was relayed before it: run it first.'
const TOOLS = '\nFiles: Read (offset, limit), Grep, Glob, never Bash cat, head, tail, grep, ls. Waits: Bash timeout <= 120000 ms, sleep <= 30 s; never end your turn on a running command (crew SKILL "Waits", workflow agents).'
// runStep: foreground capped at 120 s; EXIT= proves the exit (47 false fails, 12-17)
const STEP_BG = (slow) => (slow ? ` ${BG_WAIT},` : ` as \`<command>; echo EXIT=$?\` (the EXIT= line stays out of the output) with a Bash timeout of at most 120000 ms (moved to the background: never rerun it, wait ${BG_WAIT.slice(BG_WAIT.indexOf('with foreground'))})`)
const LEARN_SCHEMA = { type: 'object', properties: { signals: { type: 'number' } }, required: ['signals'] }
// step leaves resolved at launch (CONFIG steps: layers, org locks, run pins; usage.workflow_steps); a key CONFIG lacks: d
let STEPS = { _: {}, by: {} }
const stepOf = (k, a, d) => { const b = (STEPS.by || {})[a && a.id] || {}; return k in b ? b[k] : k in (STEPS._ || {}) ? STEPS._[k] : d }
const stepOn = (k, a, d) => !['off', 'none', '', 0, false, null, undefined].includes(stepOf(k, a, d))
// tier -> model (never the session one); CONFIG tiers + models.<stage> win
const TIERS = { fast: 'haiku', balanced: 'sonnet', strong: 'opus', inherit: '' }, [TF, TB, TS] = ['fast', 'balanced', 'strong']
const MODELS = {}, setStr = (o, src) => { for (const [k, v] of Object.entries(src || {})) if (typeof v === 'string') o[k] = v }
const tierModels = () => { for (const [k, v] of Object.entries(MT)) MODELS[k] = v in TIERS ? TIERS[v] : v }
const pick = (stage) => (MODELS[stage] ? { model: MODELS[stage] } : {})
const PM = (stage) => `@${stage}=${MODELS[stage] || ''}`   // plan token
// models.runOn: a schema unit runs as one local STEP (REPLY <fnv> <json>); refused: cloud; started, then failed: cloud checks what is done
let RUNON = { units: [] }
const onLocal = async (p, o) => { const u = `${o.agentType}:${String(o.label).split(/[:@~]/)[0].replace(/-retry$/, '')}`; if (!o.schema || !RUNON.units.some((x) => x === u || x === '*')) return
 const j = JSON.stringify({ unit: u, agentType: o.agentType, schema: o.schema, prompt: p }); if (j.length > (RUNON.maxJobChars || 1e9)) return
 const r = await agent1(RUNON.step.replace(/\{name\}/g, `${RUN}-${o.label}`.replace(/[^\w.-]/g, '_')).replace('{fnv}', fnv(j)).replace('{job}', () => j), { label: `${o.label}@local`, phase: o.phase, schema: OK_SCHEMA, agentType: 'steppy', model: MODELS.step, effort: 'low' }).catch(() => null)
 const m = /^REPLY (\w{8}) (\{.*\})\s*$/m.exec(String(r && r.output)); try { if (r.ok && fnv(m[2]) === m[1]) return JSON.parse(m[2]) } catch { }
 log(`LOCAL-FALLBACK ${o.label}: ${u} on the cloud (local: ${String((r && r.output) || 'no answer').slice(0, 160)})`); return !/^FALLBACK cloud: /.test(r && r.output) && RUNON.redo }
// usage limit: next tier once (<label>@up); an unknown steppy: kitty once
const LIMIT = /\b(weekly|usage|session|daily) limit\b|usage_limit_reached/i, agentUp = async (p, o) => { const lr = await onLocal(p, o); if (lr && typeof lr === 'object') return lr; if (lr) p = p.replace(/^(STEP: )?/, `$1${lr}\n`); const t = [TIERS.fast, TIERS.balanced, TIERS.strong], up = t.slice(t.indexOf(o.model) + 1 || 3).find((m) => m && m !== o.model)
 try { return await agent1(p, o) } catch (e) { const em = String(e.message || e); if (o.agentType === 'steppy' && /steppy/.test(em)) return agent1(p, { ...o, agentType: 'kitty' }); if (!up || !LIMIT.test(em)) throw e; log(`${o.label}: ${o.model} usage limit: once on ${up}`); return agent1(p, { ...o, model: up, label: `${o.label}@up` }) } }
// dead = no result, a throw or a hollow report (pending words; owner 2026-12-03): relaunched up to RELAUNCH times
// (CONFIG relaunchTries, learned at launch -Done), each checking what is done first
let RELAUNCH = 2
const PENDING = /\b(not (yet )?(finished|done|complete)|still (queued|running|waiting|held)|end(ed|ing)? (this|my|the) turn|wait(ing)? (on|for) (a |the )?(monitor|gate|land|queue|lease|pipeline))/i
// an unfilled <...> id never reaches Bash (< > redirect; tidy-19)
const UNFILLED = /\s-(Task|Run|Agent|Item|Id|Mrs)\s+'?<[^>\s]/, unfilled = (cmd, label) => (UNFILLED.test(cmd) ? Promise.resolve({ ok: false, output: `REFUSED ${label}: an unfilled <...> placeholder: ${(UNFILLED.exec(cmd) || [''])[0].trim()}` }) : null)
// run setup (kitPaths() first): args, kit paths, launch record, CONFIG, budget, decide waits
const argsOf = (hint) => { if (typeof args !== 'string') return args || {}; try { return JSON.parse(args) || {} } catch (e) { throw new Error(`args not JSON (${e.message}): ${hint}`) } }
// = kit.example.json _paths (lint RUNTIME-MAP)
const KP = {"runtime": {"launches": "work/launches/", "agents": "work/agents/", "retros": "logs/retros/", "qa-runs": "work/qa-runs/"}, "durable": {}}
const ABS = /^([A-Za-z]:|[\\/])/, trim = (p) => p.replace(/[\\/]+$/, '')
// paths: rel + the Bash line of every STEP prompt
let KITP = {}
const kitPaths = (kd, rd) => { const kit = trim(kd || '.claude'), rel = ABS.test(kit) ? '' : '\nKit paths below are relative to the workspace root (where this session started); make them absolute.'
 return (KITP = { kit, rt: trim(rd || `${kit}/.runtime`), rel, paths: `${rel}\nKit commands run in Bash as written.`, orch: `python -X utf8 ${kit}/kitlib/bossy/bossy.py` }) }
const rp = (n) => (n in KP.durable ? `${KITP.kit}/.state/${KP.durable[n]}` : `${KITP.rt}/${KP.runtime[n]}`).replace(/\/$/, '')
const SO = (label, phase, model = MODELS.step) => ({ label, phase, schema: OK_SCHEMA, model, effort: 'low' })
// one command by a cheap agent: { ok, output: its last line, or all (whole) }
const runStep = (cmd, label, phaseName, { ok = 'when it ran', slow = false, whole = false, again = '' } = {}) => unfilled(cmd, label) ||
 agent(`STEP: run exactly this in Bash${STEP_BG(slow)} and return ok=true ${ok} (else ok=false) with ${whole ? 'its full output' : 'its last output line'}, nothing else.${STEP_OWN}${again}${KITP.paths}\n${cmd}`, { ...SO(label, phaseName), agentType: 'steppy' })
// launch -Self's echo: RECORDED, CONFIG (+ BUDGET with a plan), SUM (outcomes.launch_sum)
const recOk = (s, plan = true) => /\bRECORDED\b/.test(s) && jl('CONFIG', s) && (!plan || jl('BUDGET', s)) && (/^SUM (\w+)/m.exec(s) || [])[1] === fnv((s.match(/^(BUDGET|CONFIG|TASKS|AREA TASK).*/gm) || []).join('\n'))
// the launch record (a resume needs it byte-exact): a.argsFile is the record, else the args go to <launches>/args-<wf>-<run>.json; ex: more flags;
// verify off: a re-record (new runDir / plan) never passes on -Verify, which checks only that the record exists
async function recordArgs(wf, run, a, phaseName, plan0 = '', ex = '', verify = true) {
 const plan = packPlan(plan0), json = JSON.stringify(a), w = !!a.argsFile, file = a.argsFile || `${rp('launches')}/args-${wf}-${run.replace(/[^\w.-]/g, '_')}.json`
 const mk = (vf) => `STEP: record this workflow's launch args (crash recovery):${KITP.paths}
${w ? '' : `1. Write the line between the markers to ${file} (Write tool), byte for byte: one line of JSON, no markers:
<<<ARGS
${json}
ARGS>>>
`}${w ? 1 : 2}. Run in Bash, as one call: ${KITP.orch} launch -Self -Script ${wf}.js -Run '${run}' -ArgsFile '${file}' ${w ? '-NoTasks ' : `-Fnv ${fnv(json)} `}-Canon ${fnv(canon(a).sort().join('\n'))} ${ex}${vf}${plan ? `-Plan '${plan}'` : ''}
Return ok=true when it prints RECORDED, else ok=false; output = every line it printed, RECORDED through SUM, whole (long BUDGET / CONFIG JSON lines too: SUM checks them) ${w ? '' : '(MISMATCH: write the file again once, re-run).'} (LIVE: stop, no re-run.)`
 for (const [label, vf] of [['record-args', ''], ['record-args-retry', ''], ...(verify ? [['record-args-verify', '-Verify ']] : [])]) {
  const r = await agent(mk(vf), { ...SO(label, phaseName, label !== 'record-args' || (!w && json.length > 6000) ? MODELS.stepRetry : MODELS.step), agentType: 'steppy' }), out = unwrap(r && r.output)
  const lv = /^LIVE .*/m.exec(out)   // the live clone lags: a retry would record on the old script
  if (lv) throw new Error(`${lv[0]} (not started)`)
  if (r && r.ok && recOk(out, plan)) return out
  log(`${label}: echo unusable: ${out.slice(0, 160)}`)
 }
 throw new Error(`launch -Self output re-worded twice: not started${w ? ` (or ${file} differs)` : ''}`)
}
// CONFIG; ov = args.config wins (a resume replays it)
const takeCommon = (c, ov = {}) => { setStr(TIERS, c.tiers); setStr(MT, c.models); setStr(TIERS, ov.tiers); setStr(MT, ov.models); tierModels(); if (c.runOn) RUNON = c.runOn
 const rl = [ov.relaunchTries, c.relaunchTries].find(Number.isFinite); if (rl !== undefined) RELAUNCH = Math.max(0, Math.min(5, Math.round(rl))); if (c.steps && c.steps._) STEPS = c.steps }
// BUDGET line: over the cap refused; at stopAt no new work. measure: pre = end commands, same step (their lines returned)
const BUD = { cap: 0, estimate: 0, stopAt: 0.8, spent: 0, guess: 0, stop: false, unit: 0 }
async function measure(phaseName, pre = []) {
 const r = await runStep([...pre, `${KITP.orch} budget -Run '${RUN}' -Json`].join('; '), 'budget', phaseName, { whole: pre.length > 0 }).catch(() => null)
 const out = unwrap(r && r.output).split('\n'), j = out.filter((l) => l.startsWith('{')).pop()
 try { const b = JSON.parse(j); BUD.spent = b.spent; BUD.min = b.minutes; BUD.guess = 0 } catch {}
 return r ? out.filter((l) => l.trim() && l !== j) : null
}
// before new work, measured only near the stop line; rest: what stops
async function spendGate(ph, rest) {
 if (BUD.stop || !BUD.cap) return !BUD.stop
 BUD.guess += BUD.unit
 if (BUD.spent + BUD.guess < 0.6 * BUD.stopAt * BUD.cap) return true
 await (BUD.m = BUD.m || measure(ph).then(() => { BUD.m = null }))
 if (BUD.spent >= BUD.stopAt * BUD.cap && !BUD.stop) { BUD.stop = true; log(`BUDGET: spent ${BUD.spent} of the cap ${BUD.cap}: ${rest}`) }
 return !BUD.stop
}
// decide wait in 1-min foreground slices (the guard blocks a background poll loop), rerun on PENDING; a failed step: twice more
const WAIT_STOP = new Map()
async function waitAnswer(id, label, tries, ph = 'Decide') {
 for (let t = 0, bad = 0; t < tries; t++) {
  const w = await runStep(`${KITP.orch} decide wait -Id ${id} -MaxMinutes 1`, label, ph, { ok: 'when it prints ANSWERED', again: ' On PENDING, return that line at once: never rerun the command (the workflow loop reruns it).' })
  if (w && w.ok) return w.output
  const o = String((w && w.output) || '').trim(), nd = /(^|\n)no decision \S+/.test(o)
  if (/(^|\n)PENDING \S+/.test(o)) { bad = 0; continue }
  if (nd || ++bad > 2) return WAIT_STOP.set(id, nd ? 'no decision record' : `wait failed: ${o.split('\n').pop().slice(0, 120) || 'no output'}`), null
 }
 return WAIT_STOP.set(id, 'no answer within the wait'), null
}
// ---- args: all optional
/* args (all optional): {
 kitDir: 'C:/work/.claude',  // absolute (recommended); default '.claude' under workspace root
 runtimeDir: 'C:/work/.claude/.runtime',  // default <kitDir>/.runtime
 mandate: ['<the owner words, verbatim>'],  // as for every workflow (bossy step 3): the judge reads it as WHY
 model: '<model>',  // every step on it (a live models.override: supervise names it); default haiku / sonnet
} */
const A = argsOf('pass an object with the keys above (or none)')
const badArgs = Object.keys(A).filter((k) => !['kitDir', 'runtimeDir', 'mandate', 'model'].includes(k))   // refused, never dropped
if (badArgs.length) throw new Error(`learny.js args refused: unknown ${badArgs.join(', ')}`)
const { kit: C, paths: PATHS } = kitPaths(A.kitDir, A.runtimeDir)
// ---- ingest: the launch record (a resume needs the args byte-exact) + the script step (ingest + checks)
const AJ = JSON.stringify(A), AF = `${rp('launches')}/args-learny.json`
const STEP = { type: 'object', properties: { ok: { type: 'boolean' }, record: { type: 'string' }, prep: { type: 'string' }, run: { type: 'string' }, route: { type: 'string' } }, required: ['ok', 'record', 'prep', 'run'] }
// stage -> tier (TIERS, MODELS: the shared section); args.model: every step on it
const MT = { step: TF, stepRetry: TB, judge: TB }, PIN = A.model ? { models: { step: A.model, stepRetry: A.model, judge: A.model } } : {}
takeCommon({}, PIN)
const agentOn = async (p, o) => { const lr = await onLocal(p, o); return lr && typeof lr === 'object' ? lr : agent(lr ? `${lr}\n${p}` : p, o) }
phase('Ingest')
let P = null, RUN = 'learny', RO = ''   // N3 run id from the prep step (an old tidy-<n> run resumes as is); RO: its route line
for (const [label, model] of [['prep', MODELS.step], ['prep-retry', MODELS.stepRetry]]) {
 const r = await agent(`STEP: record this workflow's launch args, then run the script step. Do exactly this, nothing else:${PATHS}
1. Write the line between the markers to ${AF} with the Write tool, byte for byte (one line of JSON; no markers, nothing added):
<<<ARGS
${AJ}
ARGS>>>
2. run = the line python -X utf8 ${C}/kitlib/bossy/kitbag.py naming next name learny prints. Run in Bash: python -X utf8 ${C}/kitlib/bossy/bossy.py launch -Self -Script learny.js -Run '<run>' -ArgsFile '${AF}' -Fnv ${fnv(AJ)} -Canon ${fnv(canon(A).sort().join('\n'))} -Plan 'step/${MODELS.step}:2,kitty/:1,revy/:1'
 (MISMATCH = the file differs: write it again once, re-run. LIVE = stop, skip steps 3-4.) record = its full output.
3. Run in Bash, foreground, default timeout: python -X utf8 ${C}/kitlib/bossy/bossy.py learny prep -Json -Detach -Run '<run>'
 It returns within 90 s; while it prints WAIT, run the same command again (up to 8 times).
 prep = its last output line (one line of JSON), verbatim.
4. Only when step 3 printed the JSON line, run in Bash, foreground, default timeout: python -X utf8 ${C}/kitlib/bossy/bossy.py learny route -Run '<run>' -Json
 route = its JSON line, verbatim (failed: route = "").
Return ok=true when step 3 printed the JSON line.`, { label, phase: 'Ingest', schema: STEP, agentType: 'steppy', ...(label !== 'prep' && { agentType: 'kitty' }), model, effort: 'low' }).catch((e) => log(`${label}: ${String(e.message || e).slice(0, 200)}`))   // a throw (no steppy here): the kitty retry runs
 const lv = /^LIVE .*/m.exec(String((r && r.record) || ''))   // launch -Self: the live clone lags (or a pull changed workflows/): relaunch
 if (lv) return { applied: [], proposedForApproval: [], rejected: [], report: lv[0] }
 try { P = JSON.parse((r && r.prep) || ''); RO = String(r.route || ''); RUN = /^(?:learny|tidy)(?:-[a-z0-9]+)*$/.test(r.run) ? r.run : 'learny'; takeCommon(jl('CONFIG', r.record) || {}, PIN); break } catch (e) { P = null }
}
if (!P) return { applied: [], proposedForApproval: [], rejected: [], report: 'learny prep failed twice: run bossy.py learny prep by hand' }
log(`learny prep: ${P.work} item(s), ${P.groups} group(s) of 2+, ledger ${P.ledger || '-'}, ${P.sec} s: ${(P.steps || []).join(', ')}${P.behind ? `; live clone ${P.behind}` : ''}`)
const PN = [].concat(P.parity || []).map((c) => `parity next: ${c}`)   // script-ranked (kitbag.py parity next); a parity kitty closes them

// ---- route: the one batched owner ask, SCRIPT-FAULTS, judge queues per kit area (ranked), kitties booked; runs on a no-news prep too (the ask)
phase('Route')
const line1 = (s) => { try { const j = JSON.parse(unwrap(s).split('\n').filter((l) => l.startsWith('{')).pop()); return j && typeof j === 'object' && 'kit' in j ? j : null } catch { return null } }
// the prep step ran route (its step 4); no JSON line from it: route's own step
const RT1 = line1(RO) ? { ok: true, output: RO } : await agentOn(`STEP: run exactly this in Bash, foreground as \`<command>; echo EXIT=$?\` (the EXIT= line stays out of the output), default timeout, nothing else.${STEP_OWN}${PATHS}${TOOLS}
python -X utf8 ${C}/kitlib/bossy/bossy.py learny route -Run '${RUN}' -Json
Return ok=true when it printed one JSON line; output = that line, verbatim.`, { label: 'route', phase: 'Route', schema: OK_SCHEMA, agentType: 'steppy', model: MODELS.step, effort: 'low' }).catch((e) => (log(`route: ${String(e.message || e).slice(0, 160)}`), null))
let R = line1(RT1 && RT1.output)
if (!R) { log('route failed: the kit judge takes the whole digest'); R = { digest: P.digest, kit: 1, areas: [], judges: 1, faults: P.faults || 0, pending: P.pending || 0, ask: '' } }
log(`route: kit ${R.kit || 0} line(s), areas ${[].concat(R.areas || []).map((a) => `${a.area} ${a.n}`).join(', ') || 'none'}, ${R.dropped || 0} already judged, ${R.faults || 0} fault step(s) to SCRIPT-FAULTS${R.ask ? `; ${R.ask}` : ''}`)
if (!P.work) return { applied: [], proposedForApproval: PN, rejected: [], report: P.digest, stamped: P.stamped }

// ---- judge: a read-only kitty per queue (R.areas, then the kit rest), in parallel; verdicts only (Land ships, Close marks)
phase('Judge')
const RESULT = {
 type: 'object',
 properties: {
  applied: { type: 'array', items: { type: 'string' } },
  proposedForApproval: { type: 'array', items: { type: 'string' } },
  rejected: { type: 'array', items: { type: 'string' } },
  report: { type: 'string', description: 'path of the retro report written' },
 },
 required: ['applied', 'proposedForApproval', 'rejected', 'report'],
}
const WHY = A.mandate && [].concat(A.mandate).length ? `\nWHY: the owner asked, verbatim:\n${[].concat(A.mandate).map((m) => `  "${m}"`).join('\n')}` : ''
const AREAS = [].concat(R.areas || []).filter((a) => a && /^[a-z]+$/.test(a.area) && a.digest)
const AJS = AREAS.map((a) => `${rp('retros')}/${RUN}-${a.area}.json`), KJ = `${rp('retros')}/${RUN}.json`, KIT = !!(R.kit && R.digest)
const NOLESSON = stepOn('steps.learn.lessons', null, 'on') ? '' : '\nLESSONS OFF (steps.learn.lessons): never run note save; a lesson verdict is "proposed" with its text.'
// judge steps both judges share: board join, the lesson note, a fix row + its to-do, the report
const JOIN = (s) => `python -X utf8 ${C}/kitlib/bossy/bossy.py board join -Type kitty -Run ${RUN} -Subject ${s} -Area kit (S = its SESSION).`
const SAVE = '"<situation> -> <how to avoid it>" --role <s> --why "<the cost seen>" (<= 60 words; org-, project- or vendor-specific (names a product, host, tracker, DB or tool our config picks): --project <name>) -> "applied"'
const FIX_ROW = (id) => `a "proposed" row with the exact edit (file, function, new value), every route of its step (AGENTS.md "Routes"), and a kit to-do item: python -X utf8 ${C}/kitlib/bossy/kitbag.py state todo add ${rp('agents')}/kitty/kit-${id}.md ${id}-p<n> "<proposal, no ·>" <its g-id>`
const WRITE = (j) => `Write ${j} { "date", "applied": [{ "change", "file", "count" }], "proposed": [{ "proposal", "edit" }], "rejected": [{ "signal", "why" }] } (ids, paths, commands in backticks; each entry names its [g-...] ids: only those leave the ledger's open list), then python -X utf8 ${C}/kitlib/crafty/devtools.py render retro ${j} ${j.replace(/\.json$/, '.md')}; python -X utf8 ${C}/kitlib/bossy/bossy.py board leave -Session S.
Return the lists and the report path (.md).`
const AP = (a, j) => `Kind retro (area judge, ${a.area}): judge only the ${a.n} issue groups of ${a.digest}. Read-only on the kit: no worktree, no edit; the Land phase ships your fix verdicts and folds your lessons, Close runs learny done.${PATHS}${WHY}${NOLESSON}
Time box: ${P.minutes || 3} min. Read that file (a line's source only when you need it to decide).
0. ${JOIN(`retro-${a.area}`)}
1. One verdict per [g-...] line (a "seen again" or "Hit again" line is a regression: a fix):
 lesson (only when no script, guard, check or default can prevent it; the reason in its entry): python -X utf8 ${C}/kitlib/bossy/kitbag.py note save ${SAVE};
 fix: ${FIX_ROW(`${RUN}-${a.area}`)};
 reject: a "rejected" row with why.
2. ${WRITE(j)}`
const ARP = Promise.all(AREAS.map((a, i) => agentOn(AP(a, AJS[i]), { label: `judge:${a.area}`, phase: 'Judge', schema: RESULT, agentType: 'kitty', model: MODELS.judge })
 .catch((e) => (log(`judge:${a.area}: ${String(e.message || e).slice(0, 160)}`), null))))   // a failed area: its groups stay open for the next retro
const JP = `Kind retro (kit judge): judge the ${R.kit} lines of ${R.digest}: verdicts only. Read-only on the kit: no worktree, no edit; the Land phase ships fix verdicts and folds lessons, Close runs learny done.${PATHS}${WHY}${NOLESSON}
Time box: ${P.minutes || 3} min. Read that file (nothing else unless a line needs its source to decide).${AREAS.length ? `\nArea judges take ${AREAS.map((a) => `${a.area} (${a.n})`).join(', ')}: their groups are not yours.` : ''}
0. ${JOIN('retro')}
1. Notes (python -X utf8 ${C}/kitlib/bossy/kitbag.py note): a "Signal groups" line with "-> lesson ... [<id>]" = bump <id>; a group without one = save ${SAVE}; a single signal only when it is a clear win or a hard failure; a "seen again" line = a regression: a fix.
 A note at (3×) or more and still true -> a "proposed" short rule in its SKILL.md or rules/*.md (its lander retires the note).
2. "Outcomes" lines (results, not friction): a repeat cause or an area / agent with most fix rounds -> a note (--role of the step that failed) or a proposed rule edit for the brief or check that would have caught it.
 A "waste:" signal (ref waste:<role>:<kind>) is never left open: a fix naming its ref (its commit carries the trailer "Waste-Fix: <its ref>"), or close it: python -X utf8 ${C}/kitlib/bossy/bossy.py learn -Skill <role> -Kind false-positive -Text "<why not>" -Ref <its ref>.
3. Scripts, defaults, templates (guard blocks, script errors, slow builds, failed upkeep steps, every "No kit fix" line; a lesson alone only when no script, guard, check or default can prevent it, its reason in "rejected"): ${FIX_ROW(RUN)}.
4. ${WRITE(KJ)}`
// hollow: nothing listed and no report path, or pending words
const hollow = (r) => !!r && ['applied', 'proposedForApproval', 'rejected'].every((k) => !(r[k] || []).length) && (!/\.md$/.test(String(r.report || '').trim()) || PENDING.test(JSON.stringify(r)))
let res = null
for (let n = 0; KIT && n <= RELAUNCH; n++) {
 if (n) { log(`judge:kit: relaunch ${n}/${RELAUNCH} (${res ? 'hollow report' : 'no report'})`); if (typeof setTimeout === 'function') await new Promise((ok) => setTimeout(ok, 20000)) }   // param-ok: relaunch back-off
 res = await agentOn(n ? `RELAUNCH ${n} of ${RELAUNCH}: no report came back (or an empty one). ${KJ.replace(/\.json$/, '.md')} exists -> return its lists, write nothing.\n${JP}` : JP,
  { label: n ? `judge:kit@redo${n > 1 ? n : ''}` : 'judge:kit', phase: 'Judge', schema: RESULT, agentType: 'kitty', model: MODELS.judge }).catch((e) => (log(`judge:kit: ${String(e.message || e).slice(0, 160)}`), null))   // kitty kind retro: sonnet (bossy K1)
 if (res && !hollow(res)) break
 if (n === RELAUNCH) res = null }
const AR = await ARP
const PFA = (r) => (r && r.proposedForApproval) || []

// ---- land: a kitty kind fix per judge with fix verdicts (the kit one also folds the lessons judges saved), in parallel, through the land train
phase('Land')
const FOLD = stepOn('steps.learn.notesFold', null, 'on') && ((R.pending || 0) > 0 || [res, ...AR].some((r) => r && (r.applied || []).length))
const JUD = [...(KIT ? [{ area: 'kit', r: res, j: KJ, todo: `${rp('agents')}/kitty/kit-${RUN}.md` }] : []), ...AREAS.map((a, i) => ({ area: a.area, r: AR[i], j: AJS[i], todo: `${rp('agents')}/kitty/kit-${RUN}-${a.area}.md` }))]
if (FOLD && !JUD.some((x) => x.area === 'kit')) JUD.unshift({ area: 'kit', r: null, j: KJ, todo: `${rp('agents')}/kitty/kit-${RUN}.md` })
const LP = (x, fold) => `Kind fix (learny land, ${x.area}): ship the fix verdicts of ${x.j} (its "proposed" rows; to-do items in ${x.todo}) as one kit change through the land train.${PATHS}${WHY}
0. python -X utf8 ${C}/kitlib/bossy/bossy.py board join -Type kitty -Run ${RUN} -Subject land-${x.area} -Area kit (S = its SESSION, ID = its RUN-ID). A rerun: python -X utf8 ${C}/kitlib/crafty/crafty.py checkpoint -Agent ID -Read; a kit/${RUN}-${x.area} worktree (git -C ${C} worktree list) -> continue in it, never a second; a boarded or pushed commit is never redone (done items in ${x.todo} are shipped). Worktree (never edit ${C}, the live clone): python -X utf8 ${C}/kitlib/crafty/crafty.py wt new -Repo ${C} -Branch kit/${RUN}-${x.area} -Target main -Name ${RUN}-${x.area}; W = its dir; W's own scripts (W/kitlib/...) for every step below but the board, land and learn.${fold ? `
1. Notes (python -X utf8 W/kitlib/bossy/kitbag.py note): fold (the live clone's pending notes and hit counts into W/notes/); tidy --apply (never a protected, rule or decision note); a SIMILAR line that is one fact: save "<both>" --replaces <id>, then retire the other. A lint NOTE-CAP role still over: retire its least-hit notes (note list --role <s> --load start --level kit; note retire <id> --why "<why>"; never delete a note file by hand), then python -X utf8 W/kitlib/bossy/kitbag.py forget --target over-cap --apply (a BATCH line: run its decide ask once).` : ''}
2. Each proposal: python -X utf8 W/kitlib/bossy/kitbag.py flow --impact <its file or function>, then its exact edit on every route of its step (AGENTS.md "Routes"); a test case only for code-level logic, as a missing case in the feature's test. One that needs the owner's word, or that an open kit/* branch already makes: leave its to-do item open, list it in "proposedForApproval" with the exact edit.
3. python -X utf8 W/kitlib/bossy/kitbag.py lint (0 from your edits); python -X utf8 ${C}/kitlib/crafty/crafty.py wt commit -Dir W (it runs tools --write and flow --impact-diff); python -X utf8 W/kitlib/tests/kit_tests.py, once on that HEAD (no --area).
4. No land board: python -X utf8 ${C}/kitlib/bossy/bossy.py board leave -Session S -Status paused (nothing committed: board leave -Session S); the workflow reviews the commit with revy, then a ship step rejoins as ID and lands it. Return applied ("<g-ids>: <change>" each), proposedForApproval (left open), rejected, report = ${x.todo}, sha = W's HEAD ("" when nothing was committed), dir = W, session = S, agent = ID.`
// review + ship: a workflow agent cannot start agents (learny-5: a land kitty boarded 0980fe32 unreviewed), so revy runs as its own step
const LAND = { ...RESULT, properties: { ...RESULT.properties, sha: { type: 'string' }, dir: { type: 'string' }, session: { type: 'string' }, agent: { type: 'string' } }, required: [...RESULT.required, 'sha', 'dir', 'session', 'agent'] }
const REVIEW = { type: 'object', properties: { findings: { type: 'array', items: { type: 'object', properties: { file: { type: 'string' }, line: { type: 'number' }, severity: { type: 'string', enum: ['blocking', 'should-fix', 'nit'] }, problem: { type: 'string' }, fix: { type: 'string' } }, required: ['file', 'severity', 'problem', 'fix'] } } }, required: ['findings'] }
const RVP = (x, l) => `Kind kit (run ${RUN}, learny land ${x.area}): review kit/${RUN}-${x.area} at ${l.sha} in ${l.dir} against origin/main, per file (git -C ${l.dir} diff origin/main...${l.sha} -- <file>), as your agent definition says; findings only.${PATHS}`
const SHP = (x, l, rv) => `Kind fix (learny land, ${x.area}), ship step: you continue agent ${l.agent}; W = ${l.dir} holds kit/${RUN}-${x.area} at ${l.sha}; its to-do items: ${x.todo}.${PATHS}
0. python -X utf8 ${C}/kitlib/bossy/bossy.py board join -Type kitty -Agent ${l.agent} -Run ${RUN} -Subject land-${x.area} -Area kit -Resume (S = its SESSION), then python -X utf8 ${C}/kitlib/bossy/bossy.py board check -Worktree W -Session S.
1. ${rv ? `revy's findings below: fix each blocking and should-fix in W (a test case only for code-level logic; one you reject: the reason in "rejected"); after any fix: python -X utf8 W/kitlib/bossy/kitbag.py lint, python -X utf8 ${C}/kitlib/crafty/crafty.py wt commit -Dir W, python -X utf8 W/kitlib/tests/kit_tests.py, once on that HEAD.
Findings: ${JSON.stringify(rv.findings || [])}` : `no review came back: never land board; "rejected" gets "kit/${RUN}-${x.area} ${l.sha}: not reviewed, not landed"; go to step 3.`}
2. python -X utf8 ${C}/kitlib/bossy/bossy.py land board -Agent ${l.agent} -Session S -Dir W. BOARDED: never touch W again; per shipped group: python -X utf8 ${C}/kitlib/bossy/bossy.py learn -Fixed <g-id> -Ref <sha>, and python -X utf8 ${C}/kitlib/bossy/kitbag.py state todo done ${x.todo} <code>. LAND NOT READY: the reason in "rejected", never into ${C}.
3. python -X utf8 ${C}/kitlib/bossy/bossy.py board leave -Session S.
Return applied ("<g-ids>: <change> (<sha>)" each, boarded ones only), proposedForApproval (left open), rejected, report = ${x.todo}.`
const landOne = async (x) => {
 const o = { phase: 'Land', agentType: 'kitty', model: MODELS.judge }
 const l = await agentOn(LP(x, x.area === 'kit' && FOLD), { ...o, label: `land:${x.area}`, schema: LAND })
 if (!l || !l.sha) return l   // nothing committed: nothing to review or board
 const rv = await agent(RVP(x, l), { label: `review:${x.area}`, phase: 'Land', schema: REVIEW, agentType: 'revy', ...(A.model ? { model: A.model } : {}) }).catch((e) => (log(`review:${x.area}: ${String(e.message || e).slice(0, 160)}`), null))
 log(`review:${x.area}: ${rv ? `${(rv.findings || []).length} finding(s)` : 'none came back: not boarded'}`)
 return agentOn(SHP(x, l, rv), { ...o, label: `land:${x.area}~ship`, schema: RESULT })
}
// steps.learn.kitFix off: fix verdicts stay proposed (no lander); steps.learn.notesFold off: the kit lander folds no notes
const LANDS = JUD.filter((x) => (stepOn('steps.learn.kitFix', null, 'on') && PFA(x.r).length) || (x.area === 'kit' && FOLD))
const LR = await Promise.all(LANDS.map((x) => landOne(x)
 .catch((e) => (log(`land:${x.area}: ${String(e.message || e).slice(0, 160)}`), null))))   // a failed lander: its to-do items stay open for a kitty kind fix
log(`land: ${LANDS.length ? LANDS.map((x, i) => `${x.area} ${LR[i] ? `${(LR[i].applied || []).length} shipped` : 'failed'}`).join(', ') : 'no fix verdicts'}`)

// ---- close: the judged groups marked (a shipped fix stays fixed); no kit judge report: the last retro stamp stays (its lines come back, judged groups do not)
phase('Close')
const JF = [...(KIT ? [KJ] : []), ...AJS]
const CL = await agentOn(`STEP: run exactly this in Bash, foreground as \`<command>; echo EXIT=$?\` (the EXIT= line stays out of the output), default timeout, nothing else.${STEP_OWN}${PATHS}${TOOLS}
python -X utf8 ${C}/kitlib/bossy/bossy.py learny done -At '${P.at}' -Run '${RUN}'${JF.length ? ` -Judged '${JF.join(',')}'` : ''}
Return ok=true when it exits 0; output = its output, verbatim.`, { label: 'close', phase: 'Close', schema: OK_SCHEMA, agentType: 'steppy', model: MODELS.step, effort: 'low' }).catch((e) => (log(`close: ${String(e.message || e).slice(0, 160)}`), null))
log(`close: ${String((CL && CL.output) || 'failed: run bossy.py learny done by hand').replace(/\s+/g, ' ').slice(0, 200)}`)
// a judge's rows; its lander's open list replaces its proposals (shipped ones are done), its shipped rows join applied
const LBY = Object.fromEntries(LANDS.map((x, i) => [x.area, LR[i]]))
const all = (k) => [].concat(...JUD.map((x) => (k === 'proposedForApproval' && LBY[x.area] ? PFA(LBY[x.area]) : (x.r && x.r[k]) || [])), ...(k === 'applied' ? LR.map((r) => (r && r.applied) || []) : []), k === 'rejected' ? [].concat(...LR.map((r) => (r && r.rejected) || [])) : [])
const out = { applied: all('applied'), proposedForApproval: all('proposedForApproval').concat(PN), rejected: all('rejected'),
 report: res ? res.report : KIT ? `kit judge returned nothing: queue ${R.digest}, last retro not stamped` : (AR.find((r) => r && r.report) || { report: P.digest }).report }
log(`applied ${out.applied.length}, awaiting approval ${out.proposedForApproval.length}`)
return out
