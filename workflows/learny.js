export const meta = {
 name: 'learny',
 description: 'Kit retro by kitty (kind retro): one script step (bossy.py learny prep: digest of signals, task outcomes, guard blocks, script errors, builds, runs, the sweep upkeep (live-clone pull, lint), standing-rule asks; only lines changed since the last judged digest; issue groups split per kit area), then one kitty per busy area judges its groups in parallel, and one kitty judges the rest: lessons, rule edits, fixes through the land train, proposals as kit to-do items',
 whenToUse: 'A /buildy or /testy finished (any outcome), the session-start nudge says signals piled up, or the owner asks for a kit retrospective',
 phases: [
  { title: 'Prep', detail: 'one STEP: launch record + bossy.py learny prep (no LLM work)' },
  { title: 'Judge', detail: 'a kitty per area with learny.areaMin issue groups (read-only, parallel), then one kitty: the rest, note fold, rule edits, script proposals, retro report, learny done' },
 ],
}

// Sections: L12-51 shared · L52-66 args · L67-93 prep · L95-154 judge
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
const OK_SCHEMA = { type: 'object', properties: { ok: { type: 'boolean' }, output: { type: 'string' }, deviations: DEVIATIONS }, required: ['ok', 'output'] }
// runStep's wait: the guard denies a foreground call over 120 s, and a call Bash moved to the background was returned as 'exit unknown' (4 steps, 2026-12-03/05)
const BG_WAIT = 'with run_in_background as `<command>; echo EXIT=$?` (pokey finalize prints its own EXIT= line: no echo), then wait with Bash until-loops of at most 90 s on its output file until EXIT= shows (only the exit marker: leave that line out of the output you return)'
// a foreground timeout over 120000 ms is denied (34x + 24x, tidy-23)
const STEP_BG = (slow) => (slow ? ` ${BG_WAIT},` : ` with a Bash timeout of at most 120000 ms (if Bash moves it to the background, run it again ${BG_WAIT})`)
const LEARN_SCHEMA = { type: 'object', properties: { signals: { type: 'number' } }, required: ['signals'] }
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
// ---- args: all optional
/* args (all optional): {
 kitDir: 'C:/work/.claude',  // absolute (recommended); default '.claude' under workspace root
 runtimeDir: 'C:/work/.claude/.runtime',  // default <kitDir>/.runtime
 mandate: ['<the owner words, verbatim>'],  // as for every workflow (bossy step 3): the judge reads it as WHY
 model: '<model>',  // every step on it (a live models.override: supervise names it); default haiku / sonnet
} */
const A = (() => { try { return (typeof args === 'string' ? JSON.parse(args) : args) || {} } catch { throw new Error('args: not JSON; pass an object with the keys above (or none)') } })()
const badArgs = Object.keys(A).filter((k) => !['kitDir', 'runtimeDir', 'mandate', 'model'].includes(k))   // refused, never dropped
if (badArgs.length) throw new Error(`learny.js args refused: unknown ${badArgs.join(', ')}`)
const C = (A.kitDir || '.claude').replace(/[\\/]+$/, '')
const RT = (A.runtimeDir || `${C}/.runtime`).replace(/[\\/]+$/, '')
// kit paths by name: the same names and values as kitlib/crafty/kit.example.json _paths (kit-lint RUNTIME-MAP keeps them equal)
const KP = {"runtime": {"retros": "logs/retros/", "launches": "work/launches/", "agents": "work/agents/"}, "durable": {}}
const rp = (n) => (n in KP.durable ? `${C}/.state/${KP.durable[n]}` : `${RT}/${KP.runtime[n]}`).replace(/\/$/, '')
// ---- prep: the launch record (a resume needs the args byte-exact) + the script step
const PATHS = (/^([A-Za-z]:|[\\/])/.test(C) ? '' : '\nKit paths below are relative to the workspace root (where this session started); make them absolute.') +
 '\nKit commands run in Bash as written.'
const AJ = JSON.stringify(A), AF = `${rp('launches')}/args-learny.json`
const STEP = { type: 'object', properties: { ok: { type: 'boolean' }, record: { type: 'string' }, prep: { type: 'string' }, run: { type: 'string' } }, required: ['ok', 'record', 'prep', 'run'] }
MODELS.step = A.model || 'haiku'   // a local runOn step (onLocal)
const agentOn = async (p, o) => { const lr = await onLocal(p, o); return lr && typeof lr === 'object' ? lr : agent(lr ? `${lr}\n${p}` : p, o) }
phase('Prep')
let P = null, RUN = 'learny'   // N3 run id from the prep step (an old tidy-<n> run resumes as is)
for (const [label, model] of [['prep', A.model || 'haiku'], ['prep-retry', A.model || 'sonnet']]) {
 const r = await agent(`STEP: record this workflow's launch args, then run the script step. Do exactly this, nothing else:${PATHS}
1. Write the line between the markers to ${AF} with the Write tool, byte for byte (one line of JSON; no markers, nothing added):
<<<ARGS
${AJ}
ARGS>>>
2. run = the line python -X utf8 ${C}/kitlib/bossy/kitbag.py naming next name learny prints. Run in Bash: python -X utf8 ${C}/kitlib/bossy/bossy.py launch -Self -Script learny.js -Run '<run>' -ArgsFile '${AF}' -Fnv ${fnv(AJ)} -Canon ${fnv(canon(A).sort().join('\n'))} -Plan 'step/${A.model || 'haiku'}:1,kitty/:6'
 (MISMATCH = the file differs: write it again once, re-run.) record = its full output.
3. Run in Bash, foreground, default timeout: python -X utf8 ${C}/kitlib/bossy/bossy.py learny prep -Json -Detach -Run '<run>'
 It returns within 90 s; while it prints WAIT, run the same command again (up to 8 times).
 prep = its last output line (one line of JSON), verbatim.
Return ok=true when step 3 printed the JSON line.`, { label, phase: 'Prep', schema: STEP, agentType: 'steppy', ...(label !== 'prep' && { agentType: 'kitty' }), model, effort: 'low' }).catch((e) => log(`${label}: ${String(e.message || e).slice(0, 200)}`))   // a throw (no steppy here): the kitty retry runs
 try { P = JSON.parse((r && r.prep) || ''); RUN = /^(?:learny|tidy)(?:-[a-z0-9]+)*$/.test(r.run) ? r.run : 'learny'; const cf = jl('CONFIG', r.record) || {}; RUNON = cf.runOn || RUNON; if (Number.isFinite(cf.relaunchTries)) RELAUNCH = Math.max(0, Math.min(5, Math.round(cf.relaunchTries))); break } catch (e) { P = null }
}
if (!P) return { applied: [], proposedForApproval: [], rejected: [], report: 'learny prep failed twice: run bossy.py learny prep by hand' }
log(`learny prep: ${P.work} item(s), ${P.groups} group(s) of 2+, ledger ${P.ledger || '-'}, ${P.sec} s: ${(P.steps || []).join(', ')}${P.behind ? `; live clone ${P.behind}` : ''}`)
const PN = [].concat(P.parity || []).map((c) => `parity next: ${c}`)   // script-ranked (kitbag.py parity next); a parity kitty closes them
if (!P.work) return { applied: [], proposedForApproval: PN, rejected: [], report: P.digest, stamped: P.stamped }

// ---- judge: a read-only kitty per busy area (P.areas, in parallel), then one kitty on the rest of the digest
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
const AREAS = [].concat(P.areas || []).filter((a) => a && /^[a-z]+$/.test(a.area) && a.digest)
const AJS = AREAS.map((a) => `${rp('retros')}/${RUN}-${a.area}.json`)
const AP = (a, j) => `Kind retro (area judge, ${a.area}): judge only the ${a.n} issue groups of ${a.digest}. Read-only on the kit: no worktree, no edit; one kitty after you folds your notes, lands fixes and runs learny done.${PATHS}${WHY}
Time box: ${P.minutes || 3} min. Read that file (a line's source only when you need it to decide).
0. python -X utf8 ${C}/kitlib/bossy/bossy.py board join -Type kitty -Run ${RUN} -Subject retro-${a.area} -Area kit (S = its SESSION).
1. One verdict per [g-...] line (a "seen again" or "Hit again" line is a regression: a fix):
 lesson (only when no script, guard, check or default can prevent it; the reason in its entry): python -X utf8 ${C}/kitlib/bossy/kitbag.py note save "<situation> -> <how to avoid it>" --role <s> --why "<the cost seen>" (<= 60 words; org-, project- or vendor-specific: --project <name>) -> "applied";
 fix: a "proposed" row with the exact edit (file, function, new value), every route of its step (AGENTS.md "Routes"), and a kit to-do item: python -X utf8 ${C}/kitlib/bossy/kitbag.py state todo add ${rp('agents')}/kitty/kit-${RUN}-${a.area}.md ${RUN}-${a.area}-p<n> "<proposal, no ·>" <its g-id>;
 reject: a "rejected" row with why.
2. Write ${j} { "date", "applied": [{ "change", "file", "count" }], "proposed": [{ "proposal", "edit" }], "rejected": [{ "signal", "why" }] } (each entry names its [g-...] ids), then python -X utf8 ${C}/kitlib/crafty/devtools.py render retro ${j} ${j.replace(/\.json$/, '.md')}; python -X utf8 ${C}/kitlib/bossy/bossy.py board leave -Session S.
Return the lists and the report path (.md).`
const AR = await Promise.all(AREAS.map((a, i) => agentOn(AP(a, AJS[i]), { label: `judge:${a.area}`, phase: 'Judge', schema: RESULT, agentType: 'kitty', model: A.model || 'sonnet' })
 .catch((e) => (log(`judge:${a.area}: ${String(e.message || e).slice(0, 160)}`), null))))   // a failed area: its groups stay open for the next retro
const JP = `Kind retro (judge): you maintain the kit (${C}). The script step did the counting and the upkeep; you only judge.${PATHS}${WHY}
Time box: ${P.minutes || 3} min. Read ${P.digest} (nothing else unless a line needs its source to decide).${AREAS.length ? `\nArea judges took ${AREAS.map((a) => `${a.area} (${a.n})`).join(', ')}: their groups are not yours; their lessons are pending notes your step 1 fold takes in.` : ''}

0. python -X utf8 ${C}/kitlib/bossy/bossy.py board join -Type kitty -Run ${RUN} -Subject retro -Area kit (S = its SESSION, ID = its RUN-ID). Worktree (never edit ${C}, the live clone): python -X utf8 ${C}/kitlib/crafty/crafty.py wt new -Repo ${C} -Branch kit/${RUN} -Target main -Name ${RUN}; W = its dir. Steps 1-3 and 5 use W's copies (W/kitlib/bossy/bossy.py learn, W/kitlib/bossy/kitbag.py, edits in W), never ${C}'s.
1. Notes (python -X utf8 W/kitlib/bossy/kitbag.py note): first fold (the live clone's pending kit notes and hit counts into W/notes/); a "Signal groups" line with "-> lesson ... [<id>]" = bump <id>;
 a group without one = save "<situation> -> <how to avoid it>" --role <s> --why "<the cost seen>" (<= 60 words; an org-, project- or vendor-specific one (names a product, host, tracker, DB or tool our config picks): --project <name>, it goes to the private org repo; then note push);
 a single signal only when it is a clear win or a hard failure; a "seen again" line = a regression: list it as a script-change proposal.
 Then note tidy --apply (merges duplicates, expires notes unused for 90 days; never a protected, rule or decision note); a SIMILAR line that is one fact: note save "<both>" --replaces <id>, then note retire the other. A lint NOTE-CAP role still over: retire its least-hit notes (note list --role <s> --load start --level kit; note retire <id> --why "<why>"; never delete a note file by hand), then python -X utf8 W/kitlib/bossy/kitbag.py forget --target over-cap --apply
 (forget on cap: content is cut and archived; a BATCH line = features: run its decide ask once, never remove them yourself).
2. Rules: a note at (3×) or more and still true -> a "proposed" row: a short rule in its SKILL.md or rules/*.md (W holds notes/ only; the kitty that lands the rule retires the note).
 "Outcomes" lines (results, not friction): a repeat cause or an area / agent with most fix rounds -> a note (--role of the step that failed) or a rule edit for the brief or check that would have caught it.
 A "waste:" signal (ref waste:<role>:<kind>, its fix kind in the text) is never left open: a step 3 fix naming its ref (its commit carries the trailer "Waste-Fix: <its ref>"; Waste panel: fixed once no later run shows it), or close it: learn -Skill <role> -Kind false-positive -Text "<why not>" -Ref <its ref> (Waste panel: ignored, that reason).
 "Standing rules proposed": the script already asked the owner (one decide ask); never apply one. An approved rule that holds for any org -> propose it as a kit rule edit.
3. Scripts, defaults, templates (guard blocks, script errors, slow builds, failed upkeep steps, every "No kit fix" line: a lesson alone only when no script, guard, check or default can prevent it, its reason in "rejected"): never applied here (code takes revy + the land train): a "proposed" row with the exact edit (file, function, new value); the kitty that lands it marks learn -Fixed. Each fix covers every route of its step (AGENTS.md "Routes").
4. The report is rendered, never hand-written: write ${rp('retros')}/${RUN}.json { "date", "applied": [{ "change", "file", "count" }], "proposed":
 [{ "proposal", "edit" }], "rejected": [{ "signal", "why" }], "lint" } (ids, paths, commands in backticks; each entry names the [g-...] group ids of the digest lines it judges: only those leave the ledger's open list), then python -X utf8
 ${C}/kitlib/crafty/devtools.py render retro ${rp('retros')}/${RUN}.json ${rp('retros')}/${RUN}.md. Each proposal is also a kit to-do item (a kitty kind fix ships it, then runs learn -Fixed <g-id> -Ref <sha>): python -X utf8 ${C}/kitlib/bossy/kitbag.py state todo add ${rp('agents')}/kitty/kit-${RUN}.md ${RUN}-p<n> "<proposal, no ·>" <its g-id>.
5. python -X utf8 W/kitlib/bossy/kitbag.py lint: fix what your edits broke; list the rest in the report. Ship W by the land train: python -X utf8 ${C}/kitlib/crafty/crafty.py wt commit -Dir W; python -X utf8 W/kitlib/tests/kit_tests.py once on that HEAD (no --area); python -X utf8 ${C}/kitlib/bossy/bossy.py land board -Agent ID -Session S -Dir W. BOARDED: never touch W again; add the to-do item ${RUN}-land "land kit/${RUN} (boarded <sha>); BOUNCED -> fix, board again" kit/${RUN}. LAND NOT READY: in the report, never into ${C}.
6. python -X utf8 ${C}/kitlib/bossy/bossy.py learny done -At '${P.at}' -Run ${RUN} -Judged ${[`${rp('retros')}/${RUN}.json`, ...AJS].join(',')} (marks these signals reviewed, the named groups judged); python -X utf8 ${C}/kitlib/bossy/bossy.py board leave -Session S.
Return the lists and the report path.`
// hollow: nothing listed and no report path, or pending words; a relaunch never makes a second worktree, edit or push
const hollow = (r) => !!r && ['applied', 'proposedForApproval', 'rejected'].every((k) => !(r[k] || []).length) && (!/\.md$/.test(String(r.report || '').trim()) || PENDING.test(JSON.stringify(r)))
let res = null
for (let n = 0; n <= RELAUNCH; n++) {
 if (n) { log(`apply: relaunch ${n}/${RELAUNCH} (${res ? 'hollow report' : 'no report'})`); if (typeof setTimeout === 'function') await new Promise((ok) => setTimeout(ok, 20000)) }   // param-ok: relaunch back-off
 res = await agentOn(n ? `RELAUNCH ${n} of ${RELAUNCH}: no report came back (or an empty one). First find what is done: python -X utf8 ${C}/kitlib/crafty/crafty.py checkpoint -Agent <your RUN-ID> -Read; origin wip/kit/${RUN} (the last WIP snapshot); ${rp('retros')}/${RUN}.md exists -> return its lists, edit nothing, run step 6 if its signals are not marked reviewed; a kit/${RUN} worktree (git -C ${C} worktree list) -> continue in it, never a second; a boarded or pushed commit is never redone. Wait in the foreground; never end your turn while a wait runs.\n${JP}` : JP,
  { label: n ? `apply@redo${n > 1 ? n : ''}` : 'apply', phase: 'Judge', schema: RESULT, agentType: 'kitty', model: A.model || 'sonnet' }).catch((e) => (log(`apply: ${String(e.message || e).slice(0, 160)}`), null))   // kitty kind retro: sonnet (bossy K1)
 if (res && !hollow(res)) break
 if (n === RELAUNCH) res = null }

for (const k of ['applied', 'proposedForApproval', 'rejected']) if (res) res[k] = [].concat(res[k] || [], ...AR.map((r) => (r && r[k]) || []), k === 'proposedForApproval' ? PN : [])   // the area judges' rows, then parity
log(`applied ${res ? res.applied.length : 0}, awaiting approval ${res ? res.proposedForApproval.length : 0}`)
const ar = (k) => [].concat(...AR.map((r) => (r && r[k]) || []))   // the kit judge failed: its area rows still return; their groups stay open
return res || { applied: ar('applied'), proposedForApproval: ar('proposedForApproval').concat(PN), rejected: ar('rejected'), report: `judge returned nothing: digest ${P.digest}, last retro not stamped` }
