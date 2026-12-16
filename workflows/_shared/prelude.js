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
// runStep's wait: the guard denies a foreground call over 120 s, and a call Bash moved to the background was returned as 'exit unknown' (4 steps, 2026-12-03/05)
const BG_WAIT = 'with run_in_background as `<command>; echo EXIT=$?` (pokey finalize prints its own EXIT= line: no echo), then wait with foreground Bash calls `timeout 90 bash -c "until grep -q EXIT= <output file>; do sleep 2; done"` (the guard denies a bare loop, a sleep over 30 s and grep outside bash -c), repeated until EXIT= shows, then Read the output file with offset and limit (never cat; only the exit marker: leave that line out of the output you return)'
// a foreground timeout over 120000 ms is denied (34x + 24x, tidy-23)
const STEP_BG = (slow) => (slow ? ` ${BG_WAIT},` : ` with a Bash timeout of at most 120000 ms (if Bash moves it to the background, run it again ${BG_WAIT})`)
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
