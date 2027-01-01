// ---- plan: the budget gate before any agent
const OQ = MODE === 'resume' ? [] : ls(A.openQuestions).map((q) => (q && typeof q === 'object' ? JSON.stringify(q) : String(q))).filter(Boolean)
const PLAN = [...(OQ.length ? [`rechy/${PM('spike')}:1`] : []), ...A.agents.map((a) => `devy/${a.model || PM(isComplex(a) ? 'complex' : 'build')}:${PHASED ? `2,devy/${PM('docs')}:1` : 1},revy/${PM('review')}:1,${a.migrations ? `datay/${PM('review')}:1,` : ''}${a.debate ? `rechy/${PM('debate')}:4,revy/${PM('review')}:2,` : ''}step/${PM('ship')}:3,item:${String(a.items || '').split(',').filter(Boolean).length || 1}`),
 `step/${PM('step')}:2,kitty/${PM('learn')}:1`].join(',')
if (A.agents.every(allDone)) { log('RESUME: every area is done: nothing to run'); return { resumedDone: A.agents.map((a) => ({ agent: a.id, mrs: RES[a.id].mrs || [] })) } }
const REC = (await recordArgs('buildy', RUN, A00, 'Build', PLAN)) + '\n' + (await recordTasks(RUN, A0, 'Build')), GAPS = REC.match(/^(TASKS|STEPS) REFUSED .*$/gm)
Object.assign(BUD, jl('BUDGET', REC)); BUD.unit = BUD.estimate / A.agents.length
takeConfig(REC)
const AREA_TASK = Object.fromEntries([...REC.matchAll(/^AREA TASK (\S+) (?!FAILED)(\S+)/gm)].map((m) => [m[1], m[2]]))
const nextCall = (agents, extra = {}) => ({ scriptPath: `${KIT}/workflows/buildy.js`, args: { ...A0, agents: own(agents), batch: undefined, config: undefined, ...extra, argsFile: undefined } })   // argsFile: the old file holds other content
if (GAPS) { log(`REFUSED:\n${GAPS.join('\n')}`); return { refused: true, taskGaps: GAPS, next: nextCall([], A0) } }
if (BUD.cap && BUD.estimate > BUD.stopAt * BUD.cap) {
 const batch = Math.max(1, Math.floor(A.agents.length * BUD.stopAt * BUD.cap / BUD.estimate)), one = A.agents.length === 1   // a batch of 1 changes nothing: no next
 log(`REFUSED: ${one ? "one area's " : ''}estimate ${BUD.estimate} > ${BUD.stopAt * 100}% of the cap ${BUD.cap}: ${one ? 'split the brief or raise the cap' : `args.batch ${batch}`}`)
 return { refused: true, estimate: BUD.estimate, cap: BUD.cap, ...(one ? { unsplittable: true } : { batch, next: nextCall([], { ...A0, batch }) }) }
}
log(`wave: ${A.agents.length} agents, mode ${MODE}, brief ${A.brief}`)

// ---- spike: rechy answers openQuestions first (steps.dev.spike off: the questions go to the devy briefs unanswered)
if (OQ.length && !stepOn('steps.dev.spike', undefined, 'on')) log(`SPIKE OFF (steps.dev.spike): ${OQ.length} open question(s) left to the devys`)
else if (OQ.length) {
 phase('Spike')
 const sp = await agent(`Kind spike: answer the open questions of the brief ${A.brief} before any devy starts, as your agent definition says.${PATHS}${TOOLS}
${OQ.map((q, i) => `${i + 1}. ${q}`).join('\n')}
Return ok=true when all are answered (else ok=false: the open ones, decide ids), output = one line per question.`,
  { label: 'spike', phase: 'Spike', schema: OK_SCHEMA, agentType: 'rechy', ...pick('spike') })
 if (!(sp && sp.ok)) { const why = sp ? sp.output : 'rechy returned nothing'; log(`SPIKE OPEN: ${why} - no devy started`);   // no answer at all: the next run asks the questions again
   return { spikeOpen: why, next: nextCall(A0.agents, { ...(sp && { openQuestions: undefined }), batch: A0.batch }) } }
 log(`spike: ${OQ.length} open question(s) answered in the brief`)
}

// ---- local-loop: waits, report merges, the loop
// merge: a later round reports its own work
const uniq = (x) => [...new Set(x)], fails = (lt) => (lt.failing || []).join('; ')
// C:\a\b and c:/a/b/ = one worktree
const uniqPath = (x) => { const seen = new Set(); return x.filter((p) => { const k = String(p || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase(); return k && !seen.has(k) && seen.add(k) }) }
const byKey = (x, k) => [...new Map(x.map((d) => [typeof k === 'function' ? k(d) : d[k], d])).values()], byId = (x) => byKey(x, 'id')
const PARKED = []   // waitAnswer, WAIT_STOP: the shared section
// LAST: an area's newest report; KNOWN: answers no devy has worked in yet; FOUND: what its review holds open. All outlive an agent that dies. ASKED: decisions it waited for
const LAST = {}, KNOWN = {}, FOUND = {}, ASKED = {}, keep = (a, r) => { if (r && Array.isArray(r.mrs)) LAST[a.id] = r; return r }
const know = (a, kind, l) => { KNOWN[a.id] = byKey([...ls(KNOWN[a.id]), ...l.map((d) => ({ agent: a.id, kind, item: d.item, id: d.decisionId || d.envFixId, ans: String(d.ans).trim() }))], (d) => `${d.id} ${d.item}`) }   // two items may wait for one answer
function mergeReports(x, r2, note) {
 if (!r2) return x
 const mrs = [...r2.mrs, ...x.mrs.filter((m) => !r2.mrs.some((n) => nu(n.url) === nu(m.url))).map((m) => ({ ...m, head: '' }))]
 const both = (f) => [...(x[f] || []), ...(r2[f] || [])]
 const o = { needsDecision: (d) => `${d.decisionId} ${d.item}`, debate: 'item', needsEnvFix: (d) => `${d.envFixId} ${d.item}` }
 for (const f in o) o[f] = byKey([...ls(x[f]).filter((d) => !ls(r2.done).includes(d.item)), ...ls(r2[f])], o[f])   // what the later round finished waits no more
 for (const f of ['done', 'needsLiveCheck', 'seed', 'assumptions', 'noMr']) o[f] = uniq(both(f))
 return { ...x, ...r2, ...o, mrs, worktrees: uniqPath(both('worktrees')), deferred: byId(both('deferred')).filter((d) => !(r2.done || []).includes(d.id)),
  testerGuide: r2.testerGuide && !/^(none|n\/a)/i.test(r2.testerGuide) ? r2.testerGuide : x.testerGuide, summary: `${x.summary}\n\n${note}: ${r2.summary}` }
}
// a stage that throws (usage limit): the area stays in the result with its last report and goes to outcome.next
const settleOnThrow = async (a, fn) => { try { const o = await fn(); keep(a, o && (o.report || o)); return o } catch (e) { SETTLED[a.id].done(null); const why = `its agent died: ${String((e && e.message) || e).slice(0, 200)}`; say(a, `ERROR ${why}`); return { id: a.id, error: why, blocked: why, ...(FOUND[a.id] && FOUND[a.id]()), ...(LAST[a.id] && { report: LAST[a.id] }) } } }
// leases are held by the board RUN-ID devy-<area> (RID): the bare area id released nothing
const releaseCmd = (ids) => `python -X utf8 ${ORCH} release -Agent '${[...new Set([].concat(ids).flatMap((id) => [RID({ id }), ...(OTHER_RID[id] || [])]))].join(',')}' -Reason 'agent finished'`
const releaseAll = (ids, phaseName) => runStep(releaseCmd(ids), `release:${[].concat(ids).join('-')}`, phaseName, { ok: 'when it exits 0 ("no lease held" is ok: nothing to free)' })
 .then((r) => { if (!r || (!r.ok && (/\bFAILED\b/.test(r.output || '') || !/no lease held/.test(r.output || '')))) log(`WARNING release of ${ids} failed (${r ? r.output : 'no answer'}): the server's sweep reclaims after the grace`) }).catch(() => null)
// OWED: a clean build (flow 2: a decision round too) goes straight to review + CI, so its release runs first in the CI step (revy reads by sha, needs no lease); no wait on a person or fix between
const OWED = new Set(), ciOn = (a) => stepOn('steps.dev.ci', a, 'with-review')
const ridesCi = (a, o) => { const lt = (o && o.localTest) || { status: 'NONE' }
 return !!o && !o.error && !o.budgetStopped && ls(o.mrs).some((m) => !m.merged) && ciOn(a) && !stepOn('steps.dev.localPerson', a) && ![o.needsDecision, o.needsEnvFix, o.debate].some(cnt) && !holdsMerge(lt) && !noneGated(lt, a, o) }
const releasing = async (a, phaseName, fn, rides) => { let o; try { return (o = await fn()) } finally { if (rides && ridesCi(a, o)) OWED.add(a.id); else await releaseAll(a.id, phaseName) } }
const decisions = []
const envFixes = []
function normLocal(r) {
 const lt = r && r.localTest
 if (lt && lt.status === 'BLOCKED' && !['decision', 'remote'].includes(lt.blockedKind)) return { ...r, localTest: { ...lt, status: 'FAIL', failing: [...(lt.failing || []), `reported BLOCKED without blockedKind (${lt.blockedReason || lt.env || 'no reason'}): the local env is ours`] } }
 return r
}
// NONE: each MR repo's CONFIG local fallback (unit: a passed unitRun)
const unitRan = (u) => /crafty\.py\W+check\b/.test(String((u || {}).command)) && /\b(pass(ed)?|ok|green)\b/i.test(String((u || {}).result)) && !/\bfail/i.test(String((u || {}).result))
const fallbackOk = (lt, r) => (lt.fallback !== 'unit' || unitRan(lt.unitRun)) && (((r && r.mrs) || []).length ? r.mrs.every((m) => [lt.fallback || 'ci', 'ci'].includes(repoNames(m).map((n) => CFG.local[n]).find(Boolean))) : !!Object.keys(CFG.local)[0])
// BLOCKED, a FAIL beyond env gaps; with a: a code area's NONE, no decide id or fallback
// steps.dev.local off / warn (owner 2026-12-15 "no local testing unless i say"): NONE needs no round or waiver, as the Python gates
const LOOP_OFF = (a) => stepOf('steps.dev.local', a, 'block') !== 'block'   // the local step gates only at block (warn: as the Python gates)
const noneGated = (lt, a, r) => !!a && !!lt && lt.status === 'NONE' && !NO_LOOP_KINDS.includes(a.kind) && !fallbackOk(lt, r) && !LOOP_OFF(a)
const RULE_WAIVED = {}
// NONE's decide ids, in turn: the devy's own, the area's / run's args.localWaiver, ruleWaiver's find or record
const noneIds = (lt, a) => [lt.decisionId, a.localWaiver, A.localWaiver, RULE_WAIVED[a.id]].filter((x, i, l) => DEC_ID.test(x) && l.indexOf(x) === i)
const holdsMerge = (lt, a, r) => !!lt && (lt.status === 'BLOCKED' || (lt.status === 'FAIL' && !lt.envGap) || (noneGated(lt, a, r) && !noneIds(lt, a).length))
// no id passes: a proof word recorded on the area or run (a waiver the devy never copied, 2026-12-08), else the configured
// standing rule as the owner's word, recorded; once per area
async function ruleWaiver(lt, a, r) {
 const rule = String(CFG.localWaiverRule || '').replace(/[^\w-]/g, '')
 if (!noneGated(lt, a, r) || a.id in RULE_WAIVED) return
 RULE_WAIVED[a.id] = await noneWordOk(a, r, '')
 if (RULE_WAIVED[a.id]) return say(a, `localTest NONE without a decisionId: recorded proof word ${RULE_WAIVED[a.id]}`)
 if (!rule) return
 const out = String(((await runStep(`python -X utf8 ${ORCH} decide record -Rule '${rule}' -Item '${String(a.id).replace(/['"`$\r\n]/g, '')}' -Run ${RUN} -NoPublish`, `rule-waiver:${a.id}`, 'Review', { ok: 'when it prints RECORDED' })) || {}).output || '').trim()
 const id = (/^RECORDED (\S+)/.exec(out) || [])[1]
 if (id) { RULE_WAIVED[a.id] = id; say(a, `localTest NONE without a decisionId: standing rule ${rule} recorded as ${id}`) } else say(a, `localTest NONE, standing rule ${rule} not recorded (${out.slice(0, 200)})`)
}
// NONE: a person's word on this area or run (no id: any proof word on them) -> its id, '' when none
async function noneWordOk(a, r, id, proof) {
 const its = [a.id, a.task, AREA_TASK[a.id], a.branch, ...ls(a.branches), ...String(a.items).split(','), RUN, ...r.mrs.flatMap((x) => repoNames(x).map((n) => `${n}!${(/(\d+)\/?$/.exec(nu(x.url)) || [])[1]}`))]
 const cmd = `python -X utf8 ${ORCH} decide check ${id ? `-Id ${id} -Gate ${proof ? 'proof' : "'merge,scope,other,proof'"}` : '-Gate proof'} -Item '${its.filter(Boolean).map((s) => String(s).trim()).join(',').replace(/['"`$\r\n]/g, '')}' -MaxHours 720`
 const ask = async (again) => String(((await runStep(cmd, `none-word:${a.id}`, 'Review', { ok: 'when it prints WORD', again })) || {}).output || '').trim()
 let out = await ask('')
 if (!/^(NO-)?WORD\b/.test(out)) out = await ask(' The first try printed no answer.')   // timed out or cut: not a "no"
 if (!/^(NO-)?WORD\b/.test(out)) { say(a, `decide check lookup gave no answer, run again (${out.slice(0, 200)})`); return '' }
 // with or without an id: only a word decide check marks as a clear waiver (decide_rules.waives_local); proof: -Gate proof also takes a gateless ask (dec-waive-local-99)
 const okw = /^WORD \S+ \(waives local; /.test(out)
 if (!okw) say(a, `localTest ${(r.localTest || {}).status || 'NONE'}, ${id ? `decisionId ${id} is no clear local-test waiver` : 'no recorded local-test waiver'} (${out.slice(0, 200)})`)
 return okw ? (/^WORD (\S+)/.exec(out) || [])[1] || '' : ''
}
async function mergeHeld(lt, a, r) {
 if (!noneGated(lt, a, r)) return holdsMerge(lt, a, r)
 const tried = []
 for (let pass = 0; pass < 2; pass++) {
  for (const id of noneIds(lt, a)) if (!tried.includes(id)) { tried.push(id); if (await noneWordOk(a, r, id) || await noneWordOk(a, r, id, true)) return false }
  if (!pass) await ruleWaiver(lt, a, r)
 }
 return true
}
// BLOCKED on a decision whose answer is a waiver word (decide check passes) = NONE + that id (dec-waive-local-99 held a merge, 2026-12-09)
async function waivedBlock(a, r) {
 const lt = ltOf(r || {}), id = lt.status === 'BLOCKED' && lt.blockedKind === 'decision' && [lt.decisionId, (/\b(?:dec-[a-z0-9]+(?:-[a-z0-9]+)*|d-\d{14}-[\w-]+)/.exec(String(lt.blockedReason || '')) || [])[0]].find((x) => DEC_ID.test(x || ''))
 if (!id || !(await noneWordOk(a, r, id, true))) return r
 say(a, `localTest BLOCKED on answered waiver ${id}: NONE + decisionId`)
 return { ...r, localTest: { ...lt, status: 'NONE', decisionId: id, blockedKind: '', blockedReason: '' } }
}
// a fix round's local loop; held: why the merge waits
// a fix round with no loop keeps the NONE waiver it merged on; after a PASS one local round proves the new head (its NONE held 3 runs' MRs open)
const keepLocal = (b, r5) => (r5 && ltOf(b || {}).status === 'NONE' && ['NONE', undefined].includes(ltOf(r5).status) ? { ...r5, localTest: { ...ltOf(r5), ...ltOf(b) } } : r5)
const fixLoop = async (a, b, r5, n) => { const rep = await decideLoop(a, await releasing(a, 'Fix', () => localLoop(a, mergeReports(b, keepLocal(b, r5), n), 1, 'Fix'))), l = ltOf(rep); return { rep, held: rep.budgetStopped ? `${n.toLowerCase()} not finished: the next run goes on` : (await mergeHeld(l, a, rep)) && `local test ${l.status} after ${n.toLowerCase()}` } }
const LEARN_NOW = LEARN === false ? '' : ` First record its notable events (failures, rounds, blockers, decisions) as signals: python -X utf8 ${ORCH} learn -Skill <skill> -Kind <kind> -Text "<what + fix>" -Ref ${RUN} -Source workflow.`
const LOOPED = new Set(), loopFirst = (a, x) => (LOOP_OFF(a) || NO_LOOP_KINDS.includes(a.kind) || LOOPED.has(a.id) || ltOf(x).status === 'PASS' ? '' : 'LOOP FIRST: finish the open code, then the local test loop (step 5). ')
const spent = (a, x) => (say(a, 'handoffs used up'), halt(x))
async function localLoop(a, r, retries, stage) {
 keep(a, r)
 for (let h = 0; r && r.handoff && !r.budgetStopped && h < HANDOFFS; h++) {
  say(a, `HANDOFF at its budget (${r.handoff}): a fresh devy continues`)
  const r2 = await agent(continuePrompt(a, r, `${loopFirst(a, r)}HANDOFF: read the previous devy's resume brief ${r.handoff} first, continue.${LEARN_NOW}`), dvo(a, 'handoff', stage))
  if (!r2) { say(a, stopWhy(a, 'handoff')); return halt(r) }   // the next run goes on from its brief: half-done work is never reviewed
  r = keep(a, mergeReports({ ...r, handoff: '' }, r2, 'Handoff'))
 }
 if (r && r.handoff) return spent(a, r)
 r = await waivedBlock(a, normLocal(r))
 if (cnt(r.needsEnvFix)) return r
 const go = async (s, why, l, note, more) => { say(a, s); const r2 = await agent(continuePrompt(a, r, why), { ...dvo(a, l, stage), ...more }); if (r2 && Array.isArray(r2.mrs)) r = keep(a, await waivedBlock(a, normLocal(mergeReports(r, r2, note)))) }
 const failing = () => ltOf(r).status === 'FAIL' && holdsMerge(r.localTest)
 if (retries && cnt(r.mrs) && (r.localTest || { status: 'NONE' }).status === 'NONE' && await mergeHeld({ status: 'NONE', ...r.localTest }, a, r)) {
  if (!(await gate(stage))) return halt(r)
  await go(`${r.resumed ? 'resumed, local loop not proven' : 'reported done with no local loop'} - local round before review`, `${r.resumed ? `RESUMED: the local test loop of this code is ${ltOf(r).env}.` : 'You reported done without the local test loop (localTest NONE).'} Run it now on the local env: every goal, then report localTest.`, 'local', 'Local loop round')
 }
 for (let i = 0; i < retries && failing(); i++) {
  if (!(await gate(stage))) return halt(r)
  await go(`local test FAILED (${fails(r.localTest)}) - local round ${i + 2}`, `Your local test loop still FAILS: ${fails(r.localTest)}. Debug locally (logs, DB state, debugger), fix, redeploy, re-run every goal.`, 'local', `Local round ${i + 2}`)
 }
 if (failing() && stepOn('steps.dev.localStrong', a, 'on')) {   // models.retest picks the model only ('' / inherit: the session model)
  if (!(await gate(stage))) return halt(r)
  await go(`local test still FAILS - one stronger fix round on ${MODELS.retest || 'the session model'}`, `STRONGER FIX ROUND: earlier rounds could not make these goals pass: ${fails(r.localTest)}.
From the evidence (logs, DB state, the reproduction): root cause, fix, redeploy, re-run every goal. An env problem is ours to fix
(crafty step 5; envy "Unblock yourself"), never a reason to stop.`, 'local-strong', 'Stronger fix round', { model: MODELS.retest || undefined, effort: MODELS.retestEffort || 'high' })
 }
 if (failing() && stepOf('steps.dev.localOnFail', a) === 'ask') {
  const q = `FAIL: ${fails(r.localTest)}`, id = await debateOrAsk(a, { item: a.id, question: q, options: ['A: merge', 'B: hold'], recommend: 'B' }, stage, 1)
  if (id) decisions.push({ agent: a.id, item: a.id, decisionId: id, question: q })
 }
 if (ltOf(r).status === 'PASS') LOOPED.add(a.id)
 return r
}

