// ---- stages: build -> review -> fix per area
// open questions and env fixes: wait, then a devy goes on. first: the Decide stage; else after a fix round (its question waited for nobody)
async function decideLoop(a, r, first) {
  if (!r || r.error || !(cnt(r.needsDecision) || cnt(r.needsEnvFix) || cnt(r.debate))) return r
  return releasing(a, 'Decide', async () => {
  let cur = r, envCycles = 0, waiting = [], ran = false, left = [], skipped = r.resumed !== 'merged' && cnt(r.needsEnvFix) > 0   // skipped: local rounds not run, an env fix was open; left: env fixes still waited for; flow 2: waiting = asked, no answer yet; ran = a devy ran since the last release
  const free = async () => { if (V2 && ran) { ran = false; await releaseAll(a.id, 'Decide') } }   // no lease held in an owner wait
  const park = (ds, why) => { for (const d of ds) PARKED.push({ agent: a.id, kind: 'decision', item: d.item, id: d.decisionId }); cur = defer(cur, ds.map((d) => ({ id: d.item, reason: `needs decision ${d.decisionId} (${why})` }))) }
  // local PASS: MRs no item waits on
  const wt = [...ls(r.needsDecision), ...ls(r.needsEnvFix), ...ls(r.debate)].map((d) => d.item), fr = r.mrs.filter((m) => m.head && cnt(m.items) && !m.items.some((i) => wt.includes(i)))
  if (first && fr.length && !r.budgetStopped && !a.migrations && ltOf(r).status === 'PASS') EARLY[a.id] = { h: fr.map((m) => nu(m.url) + m.head), p: reviews(a, { ...r, mrs: fr }).then(([v]) => v, () => null) }
  // got: the answered items the devy finishes; none back: they stay open with their answers
  const goOn = async (c, got, why, l, note) => {
   ran = true
   const r2 = await agent(continuePrompt(a, c, why), dvo(a, l, 'Decide'))
   if (!r2) return halt(defer(c, got.map((d) => ({ id: d.item, reason: `${d.decisionId || d.envFixId} is answered, ${stopWhy(a, l)}` }))))
   KNOWN[a.id] = []
   const o = await localLoop(a, mergeReports({ ...c, needsDecision: ls(c.needsDecision).filter((d) => !got.some((g) => g.decisionId === d.decisionId && g.item === d.item)) }, r2, note), stepOf('steps.dev.localRounds', a, 1), 'Decide')
   skipped = cnt(o.needsEnvFix) > 0
   return o
  }
  const asked = (ASKED[a.id] = ASKED[a.id] || new Set()), ak = (d) => `${d.decisionId} ${d.item}`   // per item: two items may wait for one decision
  for (let round = 0; !cur.budgetStopped && (round < 8 || waiting.length || left.length); round += waiting.length || left.length ? 0 : 1) {   // a round per wait for one more answer is no new round
   for (const q of cur.debate || []) {
    cur = debated(cur, q.item, await debateOrAsk(a, { ...q, trigger: 'low confidence' }, 'Decide'), q.question)
   }
   cur = { ...cur, debate: [] }
   if (skipped && !cnt(cur.needsEnvFix)) { skipped = false; ran = true; cur = await localLoop(a, cur, stepOf('steps.dev.localRounds', a, 1), 'Decide'); if (cur.budgetStopped) break }
   const fixes = ls(cur.needsEnvFix).filter((f, i, l) => l.findIndex((g) => g.envFixId === f.envFixId && g.item === f.item) === i)
   left = left.filter((id) => fixes.some((f) => f.envFixId === id))   // done meanwhile: no longer waited for
   const decs = (cur.needsDecision || []).filter((d) => !asked.has(ak(d)))
   if (!fixes.length && !decs.length && !waiting.length) break
   if (fixes.length) {
    const fresh = fixes.filter((f) => !left.includes(f.envFixId))
    if (fresh.length && envCycles++ >= ENV_FIX_CYCLES) {   // to go on waiting is no new cycle
     cur = defer({ ...cur, needsEnvFix: fixes.filter((f) => !fresh.includes(f)) }, fresh.map((f) => ({ id: f.item, reason: `ENV-FIX ${f.envFixId} unresolved after ${ENV_FIX_CYCLES} cycle(s): the coordinator decides` })))
     say(a, `ENV-FIX unresolved after ${ENV_FIX_CYCLES} cycle(s) for ${fresh.map((f) => f.item).join(', ')} - deferred`)
     continue
    }
    await free()
    for (const f of fixes) if (!left.includes(f.envFixId)) { envFixes.push({ agent: a.id, ...f }); say(a, `item ${f.item} waits for ENV-FIX ${f.envFixId} (coordinator: bossy.py decide answer)`) }
    // flow 2: one wait for every open id, the owner's too; what is answered goes on, the rest is waited for again
    const asks = [...waiting, ...decs], ids = uniq([...fixes.map((f) => f.envFixId), ...asks.map((d) => d.decisionId)]).join(','), said = V2 ? (await waitAnswer(ids, `envfix:${a.id}`, ASK_SLICES)) || '' : ''
    const part = (id) => said.split(/^(?=ANSWERED \S+:)/m).find((x) => x.startsWith(`ANSWERED ${id}:`)), done = []
    for (const f of fixes) done.push({ ...f, ans: V2 ? part(f.envFixId) : await waitAnswer(f.envFixId, `envfix:${a.id}`, ASK_SLICES) })
    const still = done.some((f) => f.ans) || asks.some((d) => part(d.decisionId)) ? done.filter((f) => V2 && !f.ans) : []   // an answer for no asked id: no new wait
    left = still.map((f) => f.envFixId)
    const answered = done.filter((f) => f.ans && ENV_DONE(f.ans))
    const failed = done.filter((f) => !answered.includes(f) && !still.includes(f))
    for (const f of failed) if (!f.ans) PARKED.push({ agent: a.id, kind: 'ENV-FIX', item: f.item, id: f.envFixId })   // picked up again before the run returns
    if (failed.length) cur = defer(cur, failed.map((f) => ({ id: f.item, reason: `ENV-FIX ${f.envFixId}: ${f.ans || WAIT_STOP.get(V2 ? ids : f.envFixId) || 'no fix within the wait'} (the coordinator decides)` })))
    cur = { ...cur, needsEnvFix: still }
    if (!answered.length && !asks.some((d) => part(d.decisionId))) continue
    if (answered.length) {
    know(a, 'ENV-FIX', answered)
    if (!(await gate('Decide'))) { cur = { ...halt(cur), needsEnvFix: [...answered, ...still] }; break }
    cur = await goOn(cur, answered, `The coordinator fixed the local env:\n${answered.map((f) => `- item ${f.item} (${f.envFixId}): ${f.ans}`).join('\n')}\nContinue those items (local test loop, MR, testing doc).${still.length ? ` Not fixed yet, leave them: ${still.map((f) => `${f.item} (${f.envFixId})`).join(', ')}.` : ''}`, 'envfix-resume', 'After ENV-FIX')
    continue
    }
   }
   if (V2) {   // one wait for all open answers; every answer there is goes to one devy
    for (const d of decs) { asked.add(ak(d)); decisions.push({ agent: a.id, ...d }); say(a, `item ${d.item} waits for decision ${d.decisionId} (coordinator: bossy.py decide answer)`) }
    waiting.push(...decs)
    await free()
    const ids = waiting.map((d) => d.decisionId).join(','), said = (await waitAnswer(ids, `decide:${a.id}`, ASK_SLICES)) || ''
    const got = waiting.map((d) => ({ ...d, ans: said.split(/^(?=ANSWERED \S+:)/m).find((x) => x.startsWith(`ANSWERED ${d.decisionId}:`)) })).filter((d) => d.ans)
    if (!got.length) {
     park(waiting, WAIT_STOP.get(ids) || 'no answer within the wait')
     waiting = []
     continue
    }
    know(a, 'decision', got)
    if (!(await gate('Decide'))) { cur = halt(cur); break }
    waiting = waiting.filter((d) => !got.some((g) => g.decisionId === d.decisionId))
    cur = await goOn(cur, got, `The owner answered:\n${got.map((d) => `- decision ${d.decisionId}, item ${d.item}: ${d.ans.trim()}`).join('\n')}\nFinish these items accordingly (testing goals, local test loop, MR, testing doc).${waiting.length ? ` Still without an answer, leave them: ${waiting.map((d) => `${d.item} (${d.decisionId})`).join(', ')}.` : ''}`, 'resume', `Decision ${got.map((d) => d.decisionId).join(', ')}`)
    continue
   }
   for (const d of decs) {
    asked.add(ak(d))
    decisions.push({ agent: a.id, ...d })
    say(a, `item ${d.item} waits for decision ${d.decisionId} (coordinator: bossy.py decide answer)`)
    const ans = await waitAnswer(d.decisionId, `decide:${a.id}`, ASK_SLICES)
    if (!ans) { PARKED.push({ agent: a.id, kind: 'decision', item: d.item, id: d.decisionId }); cur = defer(cur, [{ id: d.item, reason: `needs decision ${d.decisionId} (${WAIT_STOP.get(d.decisionId) || 'no answer within the wait'})` }]); continue }
    know(a, 'decision', [{ ...d, ans }])
    if (!(await gate('Decide'))) { cur = halt(cur); waiting.push(d); break }
    cur = await goOn(cur, [d], `The owner answered decision ${d.decisionId} for item ${d.item}: ${ans}\nFinish item ${d.item} accordingly (testing goals, local test loop, MR, testing doc).`, 'resume', `Decision ${d.decisionId}`)
   }
  }
  {   // the loop ended with open items: none is dropped; an answered one gets its answer in the pickup
   const news = ls(cur.needsDecision).filter((d) => !asked.has(ak(d))), envs = ls(cur.needsEnvFix)
   for (const d of news) decisions.push({ agent: a.id, ...d })
   for (const f of envs) { if (!f.ans && !left.includes(f.envFixId)) envFixes.push({ agent: a.id, ...f }); PARKED.push({ agent: a.id, kind: 'ENV-FIX', item: f.item, id: f.envFixId }) }
   park([...waiting, ...news], 'the Decide stage ended first')
   // an item the report names again stays open: parked, or answered and in no done list
   const parked = (d) => PARKED.some((p) => p.agent === a.id && p.id === d.decisionId && p.item === d.item)
   cur = defer(cur, ls(cur.needsDecision).filter((d) => asked.has(ak(d)) && (parked(d) || !ls(cur.done).includes(d.item)) && !ls(cur.deferred).some((x) => x.id === d.item)).map((d) => ({ id: d.item, reason: `needs decision ${d.decisionId} (${parked(d) ? 'no answer within the wait' : 'answered, but its report names it open again'})` })))
   cur = { ...defer(cur, [...envs.map((f) => ({ id: f.item, reason: `ENV-FIX ${f.envFixId}: the Decide stage ended first (the coordinator decides)` })),
    ...ls(cur.debate).map((q) => ({ id: q.item, reason: `open question, the Decide stage ended first: ${q.question}` }))]), debate: [] }
  }
  return { ...cur, needsDecision: [], needsEnvFix: [] }
  }, first && V2)
}
const results = await pipeline(
 A.agents,
 // Build
 (a) => settleOnThrow(a, async () => {
  if (skips(a, 'build')) {
   const r0 = synth(a)
   say(a, `resumed, skipped: ${[].concat(RES[a.id].skip).join(', ')}`)
   if (r0.resumed === 'open') return releasing(a, 'Build', () => localLoop(a, r0, stepOf('steps.dev.localRounds', a, 1), 'Build'), true)   // no recorded PASS: the loop runs now; the stopped run may have ended before its release
   if (r0.resumed !== 'merged' || skips(a, 'testing-doc') || DV(a)) return r0
   const r2 = await agent(postMergePrompt(a, r0), dvo(a, 'postmerge', 'Build'))
   return { ...mergeReports(r0, r2, 'Post-merge'), mrs: r0.mrs, localTest: r0.localTest, resumed: 'merged' }
  }
  const open = await producersOpen(a)
  if (open.length) { const why = `producer(s) ${open.join(', ')} not MERGED: not started (outcome.afterMerge)`; say(a, why); return { id: a.id, error: why, blocked: why, waitFor: open } }
  return releasing(a, 'Build', async () => {
  const dbt = debateOn(a) ? debateOrAsk(a, { ...a.debate, trigger: 'brief' }, 'Build').catch(() => null) : null
  const ph = PHASED && !NO_CODE_KINDS.includes(a.kind)
  let r = await agent(buildPrompt(a) + (ph ? PH.code : ''), dvo(a, 'build', 'Build'))
  if (!r) return { id: a.id, error: stopWhy(a, 'build') }
  // a HANDOFF keeps its phase; no report: earlier stands
  const asRep = (x) => (x && Array.isArray(x.mrs) ? x : null)
  const goOnIn = async (x, text) => { keep(a, x); for (let h = 0; ph && x.handoff && h < HANDOFFS; h++) { const r2 = asRep(await agent(continuePrompt(a, x, `${text === PH.code ? '' : loopFirst(a, x)}HANDOFF: read your resume brief ${x.handoff} first, continue.${LEARN_NOW} ${text}`), dvo(a, 'handoff', 'Build'))); if (!r2) return halt(x); x = keep(a, mergeReports({ ...x, handoff: '' }, r2, 'Handoff')) } return ph && x.handoff ? spent(a, x) : x }
  const phase = async (x, text, l, more) => { const r2 = (await gate('Build')) && asRep(await agent(continuePrompt(a, x, text), { ...dvo(a, l, 'Build'), ...more })); return r2 ? goOnIn(mergeReports(x, r2, `Phase ${l}`), text) : halt(x) }
  const phaseNext = (x) => ph && !x.budgetStopped && !cnt(x.mrs) && !cnt(x.needsDecision) && !cnt(x.needsEnvFix)
  r = await goOnIn(r, PH.code)
  if (phaseNext(r) && !LOOP_OFF(a) && ['NONE', undefined].includes(ltOf(r).status)) r = await phase(r, PH.local, 'loop', {})
  let o = await localLoop(a, r, stepOf('steps.dev.localRounds', a, 1), 'Build')
  if (phaseNext(o)) { if (holdsMerge(o.localTest, a, o)) await ruleWaiver(o.localTest, a, o); o = { ...(await phase(o, PH.ship + (holdsMerge(o.localTest, a, o) ? PH.held : ''), 'docs', pick('docs'))), localTest: o.localTest } }
  return dbt ? debated(o, a.debate.item, await dbt, a.debate.question) : o
  }, true)
 }),
 // Decide
 (r, a) => settleOnThrow(a, () => decideLoop(a, r, true)),
 // Review + CI, fix, ship
 (r, a) => settleOnThrow(a, async () => {
  if (!r || r.error) return r && r.error ? r : { id: a.id, error: 'agent returned nothing' }
  const E = EARLY[a.id], ev = E && (await E.p)   // reviewed in the owner wait: every way out of this stage carries what it found
  let c0 = [], early = ev ? ruled(r, ev) : []; const cf = (o) => ({ id: a.id, report: r, findings: [...early, ...c0], ...o })
  FOUND[a.id] = () => ({ findings: [...early, ...c0] })
  if (r.budgetStopped) return cf({ budgetStopped: true })
  if (['done', 'merged'].includes(r.resumed)) return cf({ resumed: r.resumed })
  const lt = r.localTest || { status: 'NONE' }
  if (!holdsMerge(lt) && lt.status === 'FAIL') say(a, `local FAIL only env gaps (${fails(lt)}): merged on a green pipeline`)
  if (await mergeHeld(lt, r.mrs.length && a, r)) {
   const why = lt.status === 'BLOCKED' ? `${lt.blockedKind}: ${lt.blockedReason || ''}` : lt.status === 'NONE' ? 'no local loop: run it, or an owner word (localTest.decisionId)' : fails(lt) || lt.env
   say(a, `local test ${lt.status} - not reviewed, not merged (${why})${['FAIL', 'NONE'].includes(lt.status) || lt.blockedKind === 'remote' ? ': the coordinator decides' : ''}`)
   return cf({ blocked: `local test ${lt.status}${lt.status === 'FAIL' && stepOn('steps.dev.localStrong', a, 'on') ? ' after the stronger fix round' : ''}: ${why}` })
  }
  if (!r.mrs.length) return cf((cnt(r.done) || !cnt(r.deferred)) && stepOn('steps.dev.mr', a, 'on') && !NO_LOOP_KINDS.includes(a.kind) && { blocked: `no merge request for ${cnt(r.done)} done item(s): the code is on its branch (${ls(r.worktrees).join(', ') || 'no worktree named'}); open the MR from there` })
  await reloadSteps()
  if (OWED.has(a.id) && !ridesCi(a, r)) { OWED.delete(a.id); await releaseAll(a.id, 'Review') }   // the reloaded steps took the CI step away or put a person before it
  // steps.dev.ci before-review: a CI fix round + local loop first, revy reviews green code
  if (stepOf('steps.dev.ci', a) === 'before-review' && stepOn('steps.dev.ciFixRounds', a, 2) && (c0 = await ciGate(a, r)).length) {
   if (!(await gate('Fix'))) return halt(cf())
   say(a, `${c0.length} failed pipeline(s) before review -> fix round`); const rc = await agent(fixPrompt(a, r, c0), dvo(a, 'fix', 'Fix'))
   if (!rc) return cf({ stopped: stopWhy(a, 'pipeline fix') })
   contested(a, rc)
   const f = await fixLoop(a, r, rc, 'Pipeline fix round'); r = f.rep; if (f.held) return cf({ blocked: f.held })
  }
  // steps.dev.localPerson: a person tests the branch before the agent review
  if (stepOn('steps.dev.localPerson', a)) { const pg = await personGate(a, r, 'local'); r = pg.rep || r; if (pg.held) return cf({ blocked: pg.held }) }
  // review and CI together (owner 2026-11-25): one fix round takes both
  const same = ev ? r.mrs.filter((m) => E.h.includes(nu(m.url) + m.head)) : [], rest = { ...r, mrs: r.mrs.filter((m) => !same.includes(m)) }
  if (same.length) say(a, `${urls(same)}: reviewed in the owner wait`)
  early = ev ? ruled(r, ev) : []; c0 = []
  const [[rv0, mv], ciFails] = await Promise.all([rest.mrs.length ? reviews(a, rest) : [{}], ciGate(a, r)])
  const rv = rv0 && { findings: ruled(r, { findings: [...ls(rv0.findings), ...ls(ev && ev.findings).filter((f) => !rest.mrs.some((m) => has(f, m.url)))], rules: [...ls(rv0.rules), ...ls(ev && ev.rules)] }) }
  if (!rv || (a.migrations && stepOn('steps.dev.reviewData', a, 'on') && !mv)) return cf({ findings: [BLOCK(r.mrs, `The ${rv ? 'migration review (datay)' : 'review agent'} returned nothing: unreviewed, not merged.`, rv ? 'Re-run datay kind migration, then merge.' : REREVIEW), ...(rv ? rv.findings : early), ...ls(mv && mv.findings), ...ciFails], reviewFailed: true })
  const adv = stepOf('steps.dev.review', a, 'blocking') === 'advisory', FR = stepOf('steps.dev.fixRounds', a, 2)   // advisory: revy's blocking -> Follow-ups (datay's stay)
  const findings = named(a, [...rv.findings.map((f) => (adv && mustFix(f) ? { ...f, severity: 'should-fix' } : f)), ...ls(mv && mv.findings)])
  const blocking = [...findings.filter(mustFix), ...ciFails], sf = findings.filter((f) => f.severity === 'should-fix')
  let x = cf({ findings, followUps: sf.map((f) => ({ ...f, written: false })) }), open = []
  // what is open now: a later review's findings take the place of the first round's blocking ones, one entry per finding
  const solved = new Set(), listed = () => [...x.findings.filter((f) => !solved.has(f) && !open.some((o) => o === f || (fkey(o) === fkey(f) && o.problem === f.problem))), ...open]
  FOUND[a.id] = () => ({ findings: listed(), followUps: x.followUps })
  if (blocking.length && !FR) { const d = await askBlocking(a, r, blocking, new Map()); return { ...x, fixed: false, findings: [...findings.filter((f) => !mustFix(f)), ...blocking], ...(d && { decisionAsked: d }), ...(sf.length && { followUps: await followUps(a, r, sf) }) } }
  if (blocking.length) {
   if (!(await gate('Fix'))) return halt(x)
   say(a, `${blocking.length} blocking finding(s) / failed pipeline(s) -> fix round`)
   const r2 = await agent(fixPrompt(a, r, blocking), dvo(a, 'fix', 'Fix'))
   x = { ...x, findings: [...findings.filter((f) => !mustFix(f)), ...blocking], fixed: !!r2 }
   if (!r2) return { ...x, stopped: stopWhy(a, 'review fix') }

   const loop2 = async (b, r5, n) => { const f = await fixLoop(a, b, r5, n); x = { ...x, report: f.rep }; return f.held }
   let lh = await loop2(r, r2, 'Fix round'); if (lh) return { ...x, fixed: false, blocked: lh }
   // re-review: blocking holds (a round, then a decision)
   const gone = [], decided = new Map()   // finding key -> 'A' | 'B' | a pending decision id
   const settle = async (rep, l) => { const k = await settleDisputes(a, rep, l, decided); gone.push(...l.filter((f) => !k.some((y) => fkey(y) === fkey(f)))); x = { ...x, findings: x.findings.filter((f) => !gone.includes(f)) }; return k }
   open = await settle(r2, findings.filter(mustFix))
   let soft = [...sf], unread = moved(r, x.report)   // unread: a fix no reviewer saw, also when nothing is open
   const held = async (y, more = []) => ({ ...x, ...y, fixed: false, findings: listed(), ...((soft.length || more.length) && { followUps: await followUps(a, x.report, [...soft, ...more]) }) })
   const refix = async (why) => {   // -> the held result, or nothing: go on
    if (!(await gate('Fix'))) return held({ budgetStopped: true })
    say(a, `re-review: ${open.length} blocking finding(s) -> ${why}`)
    const ownB = [...decided].filter(([, v]) => v === 'B').map(([k]) => k)
    const r4 = await agent(fixPrompt(a, x.report, open) + (ownB.length ? `\nThe owner decided these stay: fix them, no dispute: ${ownB.join(', ')}` : ''), dvo(a, 'fix', 'Fix'))
    if (!r4) return held({ stopped: stopWhy(a, 're-review fix') })
    KNOWN[a.id] = []
    const seen = x.report
    open = await settle(r4, open)
    if ((lh = await loop2(seen, r4, 'Fix round 2'))) return held({ blocked: lh })
    unread = moved(seen, x.report)
   }
   for (let round = 1; open.length || unread; round++) {
    if (open.some((f) => f.owner)) { const h = await refix("the owner's words are built first"); if (h) return h }
    const rr = `\nRE-REVIEW after fix round ${round}: check that these findings are resolved and that the fix added no new problem:\n${(open.length ? open : ciFails).map((f) => `- ${fkey(f)}: ${f.problem}${f.owner ? ` | the owner decided: ${f.owner}` : ''}`).join('\n')}${gone.length ? `\nSettled in a dispute, never raise again: ${gone.map(fkey).join(', ')}` : ''}`
    const [rv2, mv2] = await reviews(a, x.report, rr, {})
    const again = named(a, [rv2, mv2].flatMap((v) => v ? (v === rv2 ? ruled(x.report, v) : ls(v.findings)).map((f) => (adv && v === rv2 && mustFix(f) ? { ...f, severity: 'should-fix' } : f)) : [BLOCK(x.report.mrs, 'The re-review agent returned nothing: the fix round is unreviewed, not merged.', REREVIEW)]), decided).filter((f) => !f.rule || !gone.some((y) => fkey(y) === fkey(f)))   // a settled rule is not raised again; the same rule judged another way is new
    if (rv2 && mv2) for (const f of findings.filter(mustFix)) solved.add(f)
    else x = { ...x, findings: [...x.findings, ...open.filter((f) => !x.findings.some((o) => !solved.has(o) && fkey(o) === fkey(f) && o.problem === f.problem))] }   // unreviewed: what was open stays listed
    soft.push(...again.filter((f) => f.severity !== 'blocking')); open = again.filter((f) => f.severity === 'blocking')
    if (!open.length) { KNOWN[a.id] = []; x = { ...x, followUps: soft.map((f) => ({ ...f, written: false })) }; FOUND[a.id] = () => ({ findings: x.findings, followUps: x.followUps, fixed: true }); break }
    if (round >= FR || !rv2 || !mv2) { const d = await askBlocking(a, x.report, open, decided); return held(d ? { decisionAsked: d } : {}, d ? open : []) }
    const h = await refix('one last fix round'); if (h) return h
   }
   // Follow-ups, then the pipelines: one step (steps.dev.ci off: Follow-ups alone)
   const fp = soft.length && ciOn(a) ? followUpPart(a, x.report, soft) : null
   if (soft.length && !fp) x = { ...x, followUps: await followUps(a, x.report, soft) }
   const failures = await ciGate(a, x.report, fp && fp.cmd ? fp : undefined)
   if (fp) x = { ...x, followUps: fp.out }
   for (const f of ciFails) if (!failures.unknown || failures.some((o) => o.mr === f.mr)) solved.add(f)
   if (failures.length) { say(a, `pipelines still failing after the fix round - left open`); return { ...x, fixed: false, findings: [...listed(), ...failures] } }
  } else if (sf.length) x = { ...x, followUps: await followUps(a, r, sf) }
  // steps.dev.reviewPerson: a person reviews the MRs after the agent review, before merge
  if (stepOn('steps.dev.reviewPerson', a)) { const pg = await personGate(a, x.report, 'review'); x = { ...x, report: pg.rep || x.report }; if (pg.held) return { ...x, fixed: false, findings: listed(), blocked: pg.held } }
  return ship(a, x)
 }).then((y) => { SETTLED[a.id].done(y); return y }),
 // Track
 async (x, a) => {
  if (x && x.report && !x.report.mrs.length && cnt(x.report.noMr)) say(a, `track: no MR yet (${x.report.noMr.join(', ')} is no MR link): tracker task not registered`)
  if (!x || x.error || !x.report || !x.report.mrs.length || (x.resumed && skips(a, 'tracker'))) return x
  const deferred = (x.report.deferred || []).filter((d) => !d.ownerDecided && d.kind !== 'people')
  const why = x.blocked || (x.budgetStopped ? 'run budget reached: continues in the next run' : '') || (deferred.length ? `deferred items: ${deferred.map((d) => d.id).join(', ')}` : x.stopped ? String(x.stopped) : '')
  if (why) say(a, `tracker task registered with its promotion HELD (${why}): release with bossy.py track add -Task <id> -HoldPromotion ''`)
  const tr = await runStep((a.tasks ? a.tasks.map((t) => `-Task ${t}`) : ['-Discover']).map((t) => `python -X utf8 ${ORCH} track add ${t} -Mrs '${urls(x.report.mrs, ',')}'${why ? ` -HoldPromotion '${why.replace(/'/g, '').slice(0, 200)}'` : AREA_TASK[a.id] ? ` -HoldPromotion ''` : ''}${DV(a) ? ' -OnMerged closed' : ''}${AREA_TASK[a.id] ? ` -Area ${a.id}` : ''}`).join('; '), `track:${a.id}`, 'Fix', { ok: 'when it exits 0 (a HOLD, KEPT or DONE line: promotion held or following open subtasks, is ok, not a failure; output = that line, so the reason promotion is blocked shows)', whole: true, slow: !a.tasks }).catch(() => null)   // -Discover walks the tracker: slower than one foreground window
  if (tr && tr.ok && /^NO-TASK/m.test(tr.output)) say(a, `track: ${tr.output}`)
   if (!tr || !tr.ok) say(a, `WARNING tracker task not registered (${tr ? tr.output : 'agent returned nothing'})`)
  return why ? { ...x, trackHeld: why } : x
 },
)

