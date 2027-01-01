// ---- shared: helpers of every workflow, from workflows/_shared/prelude.js (kitbag.py bundle copies it in; edit it there)
// the workflow calls kitPaths() and defines RUN (its run name) before a step runs, MT (stage -> tier or model) before tierModels() / takeCommon(); CONFIG sets RUNON, RELAUNCH
// Sections: L1-135 shared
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
