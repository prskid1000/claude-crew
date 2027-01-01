export const meta = {
 name: 'learny',
 description: 'Kit retro: digest of signals, outcomes, guard blocks and faults; one kitty judges and fixes, one revy reviews, one landing through the train',
 whenToUse: 'A /buildy or /testy finished (any outcome), the session-start nudge says signals piled up, or the owner asks for a kit retrospective',
 phases: [
  { title: 'Ingest', detail: 'one STEP: launch record + bossy.py learny prep: digest, script-closed groups, the judge queue, the owner ask (no LLM work)' },
  { title: 'Judge', detail: 'one kitty: a verdict per queue line, then the fixes that fit one review, on one branch; the rest are kit to-do items' },
  { title: 'Review', detail: 'one revy on that branch, then on each fix commit only its change; none without a commit' },
  { title: 'Ship', detail: 'one kitty: the findings fixed (a fix commit goes back to Review), then bossy.py learny ship: picked tests, land board, marks' },
 ],
}

// Sections: L14-147 shared · L148-158 args · L159-190 ingest · L192-238 judge · L240-248 review · L250-281 ship
// ---- shared: helpers of every workflow, from workflows/_shared/prelude.js (kitbag.py bundle copies it in; edit it there)
// the workflow calls kitPaths() and defines RUN (its run name) before a step runs, MT (stage -> tier or model) before tierModels() / takeCommon(); CONFIG sets RUNON, RELAUNCH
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
const BG_WAIT = 'with run_in_background as `<command>; echo EXIT=$?` (pokey finalize prints its own EXIT= line: no echo), then wait with foreground Bash calls `timeout 90 bash -c "until grep -q EXIT= <output file>; do sleep 2; done"` (the guard denies a bare loop and a sleep over 30 s), repeated until EXIT= shows, however long (your answer stops the command), then Read the output file with offset and limit (only the exit marker: leave that line out of the output you return)'
// STEP prompts (learny-14); TOOLS: what the guard enforces
const STEP_OWN = ' This command IS the workflow\'s task for you, whatever request was relayed before it: run it first.'
const TOOLS = '\nFiles: Read (offset, limit), Grep, Glob. Waits: Bash timeout <= 120000 ms, sleep <= 30 s; never end your turn on a running command (crew SKILL "Waits", workflow agents).'
// runStep: foreground capped at 120 s; EXIT= proves the exit (47 false fails, 12-17)
const STEP_BG = (slow) => (slow ? ` ${BG_WAIT},` : ` as \`<command>; echo EXIT=$?\` (the EXIT= line stays out of the output) with a Bash timeout of at most 120000 ms (moved to the background: never rerun it, wait ${BG_WAIT.slice(BG_WAIT.indexOf('with foreground'))})`)
const LEARN_SCHEMA = { type: 'object', properties: { signals: { type: 'number' } }, required: ['signals'] }
const RETRO = 'one `learn -Source workflow` signal per notable event of the outcome JSON (failures, rounds, blocks, decisions, findings, deferrals, budget stops, handoffs, slow or unusually good); return the count'
// step leaves resolved at launch (CONFIG steps: layers, org locks, run pins; launch.workflow_steps); a key CONFIG lacks: d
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
const LIMIT = /\b(weekly|usage|session|daily) limit\b|usage_limit_reached/i, agentUp = async (p, o) => { try { const lr = await onLocal(p, o); if (lr && typeof lr === 'object') return lr; if (lr) p = p.replace(/^(STEP: )?/, `$1${lr}\n`); const t = [TIERS.fast, TIERS.balanced, TIERS.strong], up = t.slice(t.indexOf(o.model) + 1 || 3).find((m) => m && m !== o.model)
 try { return await agent1(p, o) } catch (e) { const em = String(e.message || e); if (o.agentType === 'steppy' && /steppy/.test(em)) return agent1(p, { ...o, agentType: 'kitty' }); if (!up || !LIMIT.test(em)) throw e; log(`${o.label}: ${o.model} usage limit: once on ${up}`); return await agent1(p, { ...o, model: up, label: `${o.label}@up` }) } } finally { if (o.agentType !== 'steppy') BUD.tick++ } }
// dead = no result, a throw or a hollow report (pending words; owner 2026-12-03): relaunched up to RELAUNCH times
// (CONFIG relaunchTries, learned at launch -Done), each checking what is done first
let RELAUNCH = 2
// CONFIG flow 2: longer waits, fewer steps; a run recorded without it (before 2026-12-26) keeps its old prompts, so its resume replays; flow 3: /buildy hands the impact map on, no builder's verdict to the reviewer
let V2 = false, V3 = false
const PENDING = /\b(not (yet )?(finished|done|complete)|still (queued|running|waiting|held)|end(ed|ing)? (this|my|the) turn|wait(ing)? (on|for) (a |the )?(monitor|gate|land|queue|lease|pipeline))/i
// an unfilled <...> id never reaches Bash (< > redirect; tidy-19)
const UNFILLED = /\s-(Task|Run|Agent|Item|Id|Mrs)\s+'?<[^>\s]/, unfilled = (cmd, label) => (UNFILLED.test(cmd) ? Promise.resolve({ ok: false, output: `REFUSED ${label}: an unfilled <...> placeholder: ${(UNFILLED.exec(cmd) || [''])[0].trim()}` }) : null)
// an ENV-FIX answer counts as done by its first word ('done: <what>'): 'cannot', 'not now', 'deferred', 'queued' and any other text go back to the coordinator, never into a retest
const ENV_DONE = (w) => /^(done|fixed|resolved|ok(ay)?|yes|ready|live|use|dropped|closed|withdrawn|obsolete|restarted|restored|seeded)\b/i.test(String(w || '').replace(/^[\s\S]*?ANSWERED \S+:/, '').trim())
// rows [[name, value]] as JSON lines for a learn step; what the cap leaves out is named, never cut in the middle
const fitRows = (rows, cap = 60000) => { const left = []; let n = 0; const l = rows.map(([k, v]) => { const t = JSON.stringify({ [k]: v }); if (n + t.length > cap) { left.push(k); return '' } n += t.length + 1; return t }).filter(Boolean); return l.join('\n') + (left.length ? `\nLEFT OUT, too long: ${left.join(', ')}` : '') }
// run setup (kitPaths() first): args, kit paths, launch record, CONFIG, budget, decide waits
// a plain-text args (a skill's "Invoke:" line passes one) = the owner's words: { mandate: [text] }
const argsOf = (hint) => { if (typeof args !== 'string') return args || {}; const s = args.trim(); if (!/^[{[]/.test(s)) return s ? { mandate: [s] } : {}; try { return JSON.parse(s) || {} } catch (e) { throw new Error(`args not JSON (${e.message}): ${hint}`) } }
// = kit.example.json _paths (lint RUNTIME-MAP)
const KP = {"runtime": {"launches": "work/launches/", "agents": "work/agents/", "retros": "logs/retros/", "qa-runs": "work/qa-runs/"}, "durable": {}}
const ABS = /^([A-Za-z]:|[\\/])/, trim = (p) => p.replace(/[\\/]+$/, '')
// paths: rel + the Bash line of every STEP prompt
let KITP = {}
const kitPaths = (kd, rd) => { if (kd && !ABS.test(kd)) throw new Error(`args.kitDir is relative (${kd}): pass the absolute path of the .claude folder`)
 const kit = trim(kd || '.claude'), rel = ABS.test(kit) ? '' : '\nKit paths below are relative to the workspace root (where this session started); make them absolute.'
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
 const mk = (vf) => `STEP: record this workflow's launch args (crash recovery): these steps ARE the workflow's task for you, whatever request was relayed before them: do them in order.${KITP.paths}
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
 const rl = [ov.relaunchTries, c.relaunchTries].find(Number.isFinite); if (rl !== undefined) RELAUNCH = Math.max(0, Math.min(5, Math.round(rl))); if (c.steps && c.steps._) STEPS = c.steps; V2 = c.flow >= 2; V3 = c.flow >= 3 }
// BUDGET line: over the cap refused; at stopAt no new work. measure: pre = end commands, same step (their lines returned)
const BUD = { cap: 0, estimate: 0, stopAt: 0.8, spent: 0, guess: 0, stop: false, unit: 0, tick: 0, seen: -1 }
async function measure(phaseName, pre = []) {
 const r = await runStep([...pre, `${KITP.orch} budget -Run '${RUN}' -Json`].join('; '), 'budget', phaseName, { whole: pre.length > 0 }).catch(() => null)
 const out = unwrap(r && r.output).split('\n'), j = out.filter((l) => l.startsWith('{')).pop()
 try { const b = JSON.parse(j); BUD.spent = b.spent; BUD.min = b.minutes; BUD.guess = 0 } catch { BUD.seen = -1 }
 return r ? out.filter((l) => l.trim() && l !== j) : null
}
// flow 2: measured again only after an agent that works (no steppy) or a decide wait ended: nothing else spends or takes long
const measured = async (ph) => { if (!BUD.m) { if (V2 && BUD.seen === BUD.tick) return; BUD.seen = BUD.tick; BUD.m = measure(ph).then(() => { BUD.m = null }) } await BUD.m }
// before new work, measured only near the stop line; rest: what stops
async function spendGate(ph, rest) {
 if (BUD.stop || !BUD.cap) return !BUD.stop
 BUD.guess += BUD.unit
 if (BUD.spent + BUD.guess < 0.6 * BUD.stopAt * BUD.cap) return true
 await measured(ph)
 if (BUD.spent >= BUD.stopAt * BUD.cap && !BUD.stop) { BUD.stop = true; log(`BUDGET: spent ${BUD.spent} of the cap ${BUD.cap}: ${rest}`) }
 return !BUD.stop
}
// decide wait in foreground slices (a background wait would end the step), rerun on PENDING; a failed step: twice more. tries: minutes;
// flow 2: one step reruns the slice (WAIT_RUNS at most, never past tries), its first and last T<epoch> tell the minutes gone (none: all its runs count); id: one or a,b,c (back at the first answer)
const WAIT_STOP = new Map(), WAIT_RUNS = 12
async function waitAnswer(id, label, tries, ph = 'Decide') {
 for (let t = 0, bad = 0, t0 = 0; t < tries; t++) {
  const n = Math.min(WAIT_RUNS, Math.ceil((tries - t) / 1.7))
  const w = await (V2 ? runStep(`date +T%s; ${KITP.orch} decide wait -Id ${id} -MaxMinutes 1.7`, label, ph, { ok: 'when it prints ANSWERED', whole: true, again: ` While it prints only PENDING, run the same command again, ${n} run(s) at most in this step; output = the first run's T line, then all lines of the last run.` })
   : runStep(`${KITP.orch} decide wait -Id ${id} -MaxMinutes 1`, label, ph, { ok: 'when it prints ANSWERED', again: ' On PENDING, return that line at once: never rerun the command (the workflow loop reruns it).' }))
  if (V2) BUD.tick++
  const o = V2 ? unwrap(w && w.output).trim() : String((w && w.output) || '').trim(), nd = /(^|\n)no decision \S+/.test(o)
  if (V2 && /^ANSWERED \S+/m.test(o)) return o.replace(/^(T\d+|EXIT=\d+|(PENDING|no decision) .*)$\n?/gm, '').trim()
  if (!V2 && w && w.ok) return w.output
  const ts = [...o.matchAll(/^T(\d{9,})$/gm)].map((m) => +m[1]), open = /(^|\n)PENDING \S+/.test(o)
  if (ts.length) { t0 = t0 || ts[0]; t = Math.max(t, Math.floor((ts.pop() - t0) / 60)) } else if (V2 && open) t += Math.round(n * 1.7) - 1
  if (open) { bad = 0; continue }
  if (nd || ++bad > 2) return WAIT_STOP.set(id, nd ? 'no decision record' : `wait failed: ${o.split('\n').pop().slice(0, 120) || 'no output'}`), null
 }
 return WAIT_STOP.set(id, 'no answer within the wait'), null
}
// ---- args: all optional
/* args (all optional): {
 kitDir: 'C:/work/.claude',  // absolute (a relative one is refused); unset: '.claude' under the workspace root
 runtimeDir: 'C:/work/.claude/.runtime',  // default <kitDir>/.runtime
 mandate: ['<the owner words, verbatim>'],  // as for every workflow (bossy step 3): the judge reads it as WHY
 model: '<model>',  // every step on it (a live models.override: supervise names it); default haiku / sonnet
} */
const A = argsOf('pass an object with the keys above (or none)')
const badArgs = Object.keys(A).filter((k) => !['kitDir', 'runtimeDir', 'mandate', 'model'].includes(k))   // refused, never dropped
if (badArgs.length) throw new Error(`learny.js args refused: unknown ${badArgs.join(', ')}`)
const { kit: C, paths: PATHS } = kitPaths(A.kitDir, A.runtimeDir)
// ---- ingest: the launch record (a resume needs the args byte-exact) + the script step (digest, closed groups, judge queue)
const AJ = JSON.stringify(A), AF = `${rp('launches')}/args-learny.json`
const STEP = { type: 'object', properties: { ok: { type: 'boolean' }, record: { type: 'string' }, prep: { type: 'string' }, run: { type: 'string' } }, required: ['ok', 'record', 'prep', 'run'] }
// stage -> tier (TIERS, MODELS: the shared section); args.model: every step on it
const MT = { step: TF, stepRetry: TB, judge: TB }, PIN = A.model ? { models: { step: A.model, stepRetry: A.model, judge: A.model } } : {}
takeCommon({}, PIN)
const agentOn = async (p, o) => { if (!A.model) return agentUp(p, o); const lr = await onLocal(p, o); return lr && typeof lr === 'object' ? lr : agent(lr ? `${lr}\n${p}` : p, o) }
const none = (report, x = {}) => ({ applied: [], proposedForApproval: [], rejected: [], report, ...x })
phase('Ingest')
let P = null, RUN = 'learny'   // N3 run id from the prep step (an old tidy-<n> run resumes as is)
for (const [label, model] of [['prep', MODELS.step], ['prep-retry', MODELS.stepRetry]]) {
 const r = await agent(`STEP: record this workflow's launch args, then run the script step. Do exactly this, nothing else:${PATHS}
1. Write the line between the markers to ${AF} with the Write tool, byte for byte (one line of JSON; no markers, nothing added):
<<<ARGS
${AJ}
ARGS>>>
2. run = the line python -X utf8 ${C}/kitlib/bossy/kitbag.py naming next name learny prints. Run in Bash: python -X utf8 ${C}/kitlib/bossy/bossy.py launch -Self -Script learny.js -Run '<run>' -ArgsFile '${AF}' -Fnv ${fnv(AJ)} -Canon ${fnv(canon(A).sort().join('\n'))} -Plan 'step/${MODELS.step}:1,kitty/:2,revy/:1'
 (MISMATCH = the file differs: write it again once, re-run. LIVE = stop, skip step 3.) record = its full output.
3. Run in Bash, foreground, default timeout: python -X utf8 ${C}/kitlib/bossy/bossy.py learny prep -Json -Detach -Run '<run>'
 It returns within 90 s; while it prints WAIT, run the same command again (up to 8 times).
 prep = its last output line (one line of JSON), verbatim.
Return ok=true when step 3 printed the JSON line.`, { label, phase: 'Ingest', schema: STEP, agentType: 'steppy', ...(label !== 'prep' && { agentType: 'kitty' }), model, effort: 'low' }).catch((e) => log(`${label}: ${String(e.message || e).slice(0, 200)}`))   // a throw (no steppy here): the kitty retry runs
 const rec = unwrap(r && r.record), ok = recOk(rec), lv = !ok && /^(LIVE|STOPPED|REFUSED)\b.*/m.exec(rec)   // launch -Self: the live clone lags (or a pull changed workflows/): relaunch; a person's stop: only his start
 if (lv) return none(lv[0])
 if (!ok) { log(`${label}: launch record unusable: ${rec.slice(0, 160)}`); continue }   // no CONFIG = every switch 'on'
 try { P = JSON.parse((r && r.prep) || ''); RUN = /^(?:learny|tidy)(?:-[a-z0-9]+)*$/.test(r.run) ? r.run : 'learny'; takeCommon(jl('CONFIG', rec), PIN); break } catch (e) { P = null }
}
if (!P) return none('learny prep or its launch record failed twice: run bossy.py learny prep by hand')
const AD = P.adopt, FIX = stepOn('steps.learn.kitFix', null, 'on'), FOLD = stepOn('steps.learn.notesFold', null, 'on') && (P.pending || 0) > 0
log(`learny prep: ${P.lines} line(s) to judge; closed by script: ${P.settled} signal(s), ${P.dropped} group(s); ${P.faults || 0} fault step(s) to SCRIPT-FAULTS; ledger ${P.ledger}, ${P.sec} s${AD ? `; goes on with ${AD.branch} of ${AD.run}` : ''}${P.ask ? `; ${P.ask}` : ''}${(P.failed || []).length ? `; FAILED ${P.failed.join(', ')}` : ''}${P.behind ? `; live clone ${P.behind}` : ''}`)
const PN = [].concat(P.parity || []).map((c) => `parity next: ${c}`)   // script-ranked (kitbag.py parity next); a parity kitty closes them
if (!P.lines && !AD && !(FOLD && P.fold)) return none(P.digest, { proposedForApproval: PN, stamped: P.stamped })

// ---- judge: one kitty gives every queue line its verdict (learny done marks them), then ships what fits one review on one branch
phase('Judge')
const RESULT = {
 type: 'object',
 properties: {
  applied: { type: 'array', items: { type: 'string' } },
  proposedForApproval: { type: 'array', items: { type: 'string' } },
  rejected: { type: 'array', items: { type: 'string' } },
  report: { type: 'string', description: 'path of the retro report written' },
  sha: { type: 'string', description: 'the commit learny part printed; none: ""' },
 },
 required: ['applied', 'proposedForApproval', 'rejected', 'report', 'sha'],
}
const WHY = A.mandate && [].concat(A.mandate).length ? `\nWHY: the owner asked, verbatim:\n${[].concat(A.mandate).map((m) => `  "${m}"`).join('\n')}` : ''
const J = `${rp('retros')}/${RUN}.json`, ST = `${rp('retros')}/${RUN}-state.json`, W = AD ? AD.worktree : 'W', KS = 'python -X utf8 '
// live-kit scripts by name after the KSL line; the guard runs the kitlib one (guard_shell.bare_kit_script)
const KSL = `\nKit scripts: ${KS}<name>.py runs ${C}/kitlib/<bossy|crafty>/<name>.py (bossy.py, kitbag.py: bossy; crafty.py, devtools.py: crafty) from the workspace cwd; "can't open file": type that full path; W/kitlib/... as written.`
const COMMIT = `${KS}crafty.py wt commit -Dir W -Message "<type>(<scope>): <subject>" (it runs tools --write, flow --impact-diff and lint: no lint run of your own), then ${KS}bossy.py learny part -Run ${RUN} -Part commit -Dir W -Agent ID -Session S -Items`
const VERDICTS = `1. One verdict per [g-...] line of ${P.queue} (Read it once, in ranges), from the lines alone: at most 10 lookups in all, each one Grep that tells a fix from a reject; ${P.minutes || 3} min. In this order:
 fix: a script, guard, check, default or prompt can prevent it, or it came back after its fix ("Hit again"): a "proposed" row: the file or verb and what changes (you find the exact edit in step 4, only for what you ship). One row per cause: name all its ids.
 lesson: only when no code can: ${stepOn('steps.learn.lessons', null, 'on') ? `${KS}kitbag.py note save "<situation> -> <how to avoid it>" --role <s> --why "<the cost seen>" (<= 60 words; org-, project- or vendor-specific: --project <name>) -> an "applied" row` : 'LESSONS OFF (steps.learn.lessons): never note save; a "proposed" row with its text'}. A line with "-> lesson" is bumped already, 3 times or more, or failed: a fix, a short rule for its SKILL.md or rules/*.md ("proposed"), or reject.
 reject: a "rejected" row with why. Single signals you leave (wins, one-offs) need no row: "rest" holds the one reason.
 "Outcomes" lines: a repeat cause or the area with most fix rounds -> a note or a "proposed" edit of the brief or check that would have caught it. A "waste:" signal is closed, never left: a fix whose commit carries "Waste-Fix: <its ref>", or ${KS}bossy.py learn -Skill <role> -Kind false-positive -Text "<why not>" -Ref <its ref>.
2. Write ${J} { "date", "applied": [{ "change", "file", "count" }], "proposed": [{ "proposal", "edit" }], "rejected": [{ "signal", "why" }], "rest" } (ids, paths, commands in backticks; proposed: the fixes you will ship first), then
 ${KS}bossy.py learny done -At '${P.at}' -Run ${RUN} -Judged ${J} (marks the groups, opens to-do ${RUN}-p<n> per proposed row; "NO VERDICT for ...": add those, run it again), then ${KS}devtools.py render retro ${J} ${J.replace(/\.json$/, '.md')}.`
const FIXES = `3. ${AD ? `Go on with ${AD.branch} of the cut run ${AD.run}: W = ${AD.worktree}, its items ${(AD.items || []).join(', ') || 'none'}${AD.findings ? `, its review findings in ${rp('retros')}/${AD.run}-state.json (fix each still open)` : ''}${AD.why ? `; it stopped at: ${AD.why}` : ''}; never a second worktree. Add your own fixes to it.` : `No proposed row${FOLD && P.fold ? ': open the worktree all the same, a note fold is due.' : ': go to step 6. Else'} W = the dir of ${KS}crafty.py wt new -Repo ${C} -Branch kit/${RUN} -Target main -Name ${RUN} (exists: go on in it), then ${KS}bossy.py learny part -Run ${RUN} -Part work -Dir W -Agent ID -Session S (a cut run is found by it).`} Never edit ${C}, the live clone.
4. ${FIX ? '' : 'FIXES OFF (steps.learn.kitFix): ship no proposed row, only the cut run\'s items and the note fold. '}Ship each proposed row that is a small, certain edit, most hits first, while W's whole diff stays one review (about 400 changed lines). Left as its to-do item: a larger one, one that needs the owner's word, one an open kit/* branch already makes. Per fix: ${KS}W/kitlib/bossy/kitbag.py flow --impact <file or function>, the edit on every route, a test case only for code-level logic, as a missing case in the feature's test.${FOLD ? `
 Notes, once a branch exists (${KS}W/kitlib/bossy/kitbag.py note): fold; tidy --apply (never a protected, rule or decision note); a lint NOTE-CAP role still over: note retire its least-hit ones --why "<why>".` : ''}
5. ${COMMIT} <the shipped to-do codes, comma-separated>; its sha is yours. Nothing left to edit (a cut run's branch): only the learny part line. No tests and no land board here: the Ship step runs them once, after the review.`
const JP = `Kind retro: ${P.lines ? `judge the ${P.lines} lines of ${P.queue}, then ship the fixes` : 'ship what waits'} as one kit change.${PATHS}${KSL}${WHY}
0. ${KS}bossy.py board join -Type kitty -Run ${RUN} -Subject retro -Area kit (S = its SESSION, ID = its RUN-ID).
${P.lines ? VERDICTS : '1-2. Nothing to judge.'}
${FIX || AD || (FOLD && P.fold) ? FIXES : '3-5. FIXES OFF (steps.learn.kitFix): no worktree; the to-do items stay open.'}
6. ${KS}bossy.py board leave -Session S (a commit: add -Status open). Return applied, proposedForApproval ("<code>: <proposal>" of each row NOT in the commit), rejected, report = ${P.lines ? J.replace(/\.json$/, '.md') : P.digest}, sha.`
// hollow: nothing listed, no commit and no report path, or pending words
const hollow = (r) => !!r && !r.sha && ['applied', 'proposedForApproval', 'rejected'].every((k) => !(r[k] || []).length) && (!/\.md$/.test(String(r.report || '').trim()) || PENDING.test(JSON.stringify(r)))
let res = null
for (let n = 0; n <= RELAUNCH; n++) {
 if (n) { log(`judge: relaunch ${n}/${RELAUNCH} (${res ? 'hollow report' : 'no report'})`); if (typeof setTimeout === 'function') await new Promise((ok) => setTimeout(ok, 20000)) }   // param-ok: relaunch back-off
 res = await agentOn(n ? `RELAUNCH ${n} of ${RELAUNCH}: no report came back (or an empty one). Read ${ST} first: a part in it is done (judge: steps 1-2; commit: 3-5, its key = sha); ${J} exists -> run its learny done again, never judge twice; a kit/${RUN} worktree -> go on in it.\n${JP}` : JP,
  { label: n ? `judge@redo${n > 1 ? n : ''}` : 'judge', phase: 'Judge', schema: RESULT, agentType: 'kitty', model: MODELS.judge }).catch((e) => (log(`judge: ${String(e.message || e).slice(0, 160)}`), null))   // kitty kind retro: sonnet (bossy K1)
 if (res && !hollow(res)) break
 if (n === RELAUNCH) res = null }
if (!res) return none(`the judge returned nothing: queue ${P.queue || P.digest}; the next /learny goes on from ${ST}`, { proposedForApproval: PN })
const out = { ...res, proposedForApproval: (res.proposedForApproval || []).concat(PN) }
delete out.sha
if (!res.sha) { log(`no commit: ${(res.rejected || []).length} rejected, ${(res.applied || []).length} noted`); return out }

// ---- review: a workflow agent cannot start agents (learny-5: a land kitty boarded 0980fe32 unreviewed), so revy runs as its own step
const BR = AD ? AD.branch : `kit/${RUN}`
const REVIEW = { type: 'object', properties: { findings: { type: 'array', items: { type: 'object', properties: { file: { type: 'string' }, line: { type: 'number' }, severity: { type: 'string', enum: ['blocking', 'should-fix', 'nit'] }, problem: { type: 'string' }, fix: { type: 'string' } }, required: ['file', 'severity', 'problem', 'fix'] } } }, required: ['findings'] }
const FJ = `${rp('retros')}/${RUN}-findings.json`
const ROUNDS = 3   // reviews in all: the branch, then each fix commit
let sha = res.sha, last = '', rv = null, sh = null, said = []
const review = (n) => agentOn(`Kind kit (run ${RUN}, learny): review ${BR} at ${sha} (its worktree: place.worktree of ${ST}) against ${last ? `${last}, its last reviewed commit: only that change, and whether it fixes these findings: ${JSON.stringify(rv.findings || [])}; the fixer rejected: ${JSON.stringify(said)}. List again each blocking one still open` : 'origin/main'}, in parts (crafty.py diff -Repo <its worktree> -Base ${last || 'origin/main'} -Head ${sha}, then every -Part <n>), as your agent definition says; findings only. The kit tests run after you, on the final commit: run only a probe of your own.${PATHS}
Before you return: Write { "sha": "${sha}", "findings": [...] }, the list you return, to ${FJ}, then run ${KS}${C}/kitlib/bossy/bossy.py learny part -Run ${RUN} -Part review -File ${FJ}.`, { label: n > 1 ? `review@${n}` : 'review', phase: 'Review', schema: REVIEW, agentType: 'revy', ...(A.model ? { model: A.model } : {}) }).catch((e) => (log(`review: ${String(e.message || e).slice(0, 160)}`), null))
const held = (why) => { out.rejected = (out.rejected || []).concat(`${BR} ${sha}: ${why}; the next /learny goes on with it`); return out }

// ---- ship: findings fixed, then one script job tests the final HEAD, boards it and marks the shipped groups; it outlives this step
const SHIP = { type: 'object', properties: { state: { type: 'string', enum: ['boarded', 'waiting', 'red', 'fixed'] }, line: { type: 'string', description: 'the last line learny ship printed, verbatim; fixed: ""' }, sha: { type: 'string', description: 'fixed: the commit learny part printed' }, shipped: { type: 'array', items: { type: 'string' } }, rejected: { type: 'array', items: { type: 'string' } } }, required: ['state', 'line', 'shipped', 'rejected'] }
const ship = (n) => agentOn(`Kind fix (learny ${RUN}, ship step): ${BR} at ${sha} is reviewed; W = place.worktree of ${ST}; its items: owed there.${PATHS}${KSL}
0. ${KS}bossy.py board join -Type kitty -Run ${RUN} -Subject ship -Area kit (S = its SESSION, ID = its RUN-ID), then ${KS}bossy.py board check -Worktree W -Session S.
1. Findings: ${JSON.stringify(rv.findings || [])}
 Fix each blocking${n > 1 ? ' one in W; the rest only beside a blocking one' : ' and should-fix in W'} (a test case only for code-level logic; one you reject: the reason in "rejected"; a blocking one rejected and nothing to commit: go to 3 with state fixed and sha ${sha}, the reviewer decides). After any fix: ${COMMIT} "" (a new commit, never an amend: its review reads only what is new), then go to 3 with state fixed and its sha: a reviewer reads it before it ships. No fix: the same learny part line, so the record names you.
2. ${KS}bossy.py learny ship -Run ${RUN}: the picked tests, land board and the marks in one background job. It returns within 90 s: WAIT -> run it again, up to 5 times in all; RED or NOT READY -> fix what it names, commit as in 1, state fixed (nothing to change: run it again once); LAND BOARDED -> never touch W again; REFUSED: not the recorded commit -> the learny part commit line, again; REFUSED: went on in <run> -> state red with that line, never touch W; REFUSED: no review, or a blocking finding -> state red with that line, never a review part of your own. Never kit_tests.py or land board by hand.
3. Still WAIT: the job boards alone when green and tells the coordinator when red. ${KS}bossy.py board leave -Session S (not boarded: add -Status open).
Return state (boarded; waiting; red; fixed), line, sha, shipped ("<g-ids>: <change> (<sha>)" per item), rejected.`, { label: n > 1 ? `ship@${n}` : 'ship', phase: 'Ship', schema: SHIP, agentType: 'kitty', model: MODELS.judge }).catch((e) => (log(`ship: ${String(e.message || e).slice(0, 160)}`), null))
for (let n = 1; ; n++) {
 phase('Review')
 rv = await review(n)
 log(`review ${n}: ${rv ? `${(rv.findings || []).length} finding(s)` : 'none came back: not boarded'}`)
 if (!rv) return held('not reviewed, not landed')
 phase('Ship')
 sh = await ship(n)
 if (!sh) {   // it may have died after the job started: learny ship prints the recorded end, or starts the first job
  const e = await runStep(`${KS}${C}/kitlib/bossy/bossy.py learny ship -Run ${RUN}`, 'ship-end', 'Ship', { ok: 'when it exits 0', slow: true }).catch(() => null), ln = unwrap(e && e.output).trim().split('\n').pop()
  if (!/^(LAND BOARDED\b|WAIT\b(?!.*HEAD moved))/.test(ln)) return held(`its ship step returned nothing${ln ? `; ${ln}` : ''}`)
  sh = { state: /^WAIT/.test(ln) ? 'waiting' : 'boarded', line: ln, shipped: [`${BR} ${sha.slice(0, 9)}: ${ln}`], rejected: [] } }
 log(`ship ${n}: ${sh.state}: ${sh.line || sh.sha}`)
 said = sh.rejected || []
 if (sh.state === 'red') return held(sh.line)
 if (sh.state !== 'fixed') break
 out.rejected = (out.rejected || []).concat(said)
 if (!sh.sha || (sh.sha === sha && !said.length)) return held('its ship step named no fix commit')
 last = sha; sha = sh.sha
 if (n === ROUNDS) return held(`fixed again after ${ROUNDS} reviews: this commit is not reviewed, not landed`)
}
out.applied = (out.applied || []).concat([].concat(sh.shipped || []).map((x) => (sh.state === 'boarded' ? x : `${x} (tests still queued: it boards alone when green)`)))
out.rejected = (out.rejected || []).concat(sh.rejected || [])
return out
