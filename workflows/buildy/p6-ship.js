// ---- ship: CI gate, merge, outcome
// part (ciPrompt's pre): an owed release, else the caller's; ok() on its PART line with exit 0, anything else: named, then solo() runs it as its own step
async function ciGate(a, r, part) {
 if (!r.mrs.some((m) => !m.merged) || !ciOn(a)) return []   // steps.dev.ci off: no pipeline wait here
 const pre = OWED.delete(a.id) ? { name: 'release', cmd: releaseCmd(a.id), ok: () => {}, solo: () => releaseAll(a.id, 'Review') } : part
 let ci = null
 try { ci = await agent(ciPrompt(r, a, pre), { label: `ci:${a.id}`, phase: 'Review', schema: pre ? CI_PRE : CI_SCHEMA, agentType: 'steppy', model: MODELS.ci || MODELS.step, effort: 'low' }) } finally {
  if (ci && !Array.isArray(ci.findings)) ci = null   // refused before it ran: no CI answer
  const o = unwrap(ci && ci.output).trim(), x = pre && new RegExp(`^PART ${pre.name} exit (\\d+)`, 'm').exec(o)
  if (x && x[1] === '0') pre.ok(); else if (pre) { say(a, `CI step part ${pre.name} ${x ? `FAILED (${o})` : 'not proven (no PART line)'}: run alone`); await pre.solo() } }
 if (ci && !ci.done && !ci.findings.some((f) => /^CI job /.test(String(f.file))) && /can.t open file/.test(JSON.stringify(ci))) { say(a, 'CI step NOT RUN (kit script not found): run it again with an absolute args.kitDir'); ci = null }
 if (!ci) say(a, `WARNING CI gate: no answer; merge-when-green still waits for the pipelines`)
 return Object.assign([...ls(ci && ci.findings)], { unknown: !ci || !ci.done })   // unknown: no answer is not green; crafty.py pipes -Findings: failed pipelines as blocking findings
}
// soft findings -> MR Follow-ups: the part to run (none: nothing to write), out = the findings with what was written
function followUpPart(a, r, soft) {
 const file = `${rp('agents')}/${a.id}/followups.json`, mrs = r.mrs.filter((m) => !m.merged), un = () => soft.map((f) => ({ ...f, written: false }))
 if (!mrs.length) return { out: [] }
 if (stepOf('steps.dev.followUps', a, 'on') === 'off') return { out: un() }   // listed in outcome.followUps only
 for (const m of mrs) say(a, `${m.url}: ${soft.filter((f) => has(f, m.url) || !mrs.some((o) => has(f, o.url))).map((f) => `${f.severity} ${fkey(f)}`).join(', ') || 'no'} finding(s) -> Follow-ups`)
 const p = { name: 'followups', out: un(), cmd: `python -X utf8 ${DT} followups ${file} ${urls(mrs, ' ')}`,
  lead: `Write the line between the markers to ${file} with the Write tool, byte for byte (one line of JSON; no markers); read it back: it parses:
<<<JSON
${JSON.stringify(soft.map((f) => ({ ...f, mr: urls(mrs.filter((m) => has(f, m.url))) || f.mr })))}
JSON>>>`,
  ok: () => { p.out = soft },
  solo: async () => { const st = await agent(`STEP: put review follow-ups into the MR descriptions. Do exactly this, nothing else:${PATHS}
1. ${p.lead}
2. Run in Bash: ${p.cmd}
Return ok=true when it exits 0, output = its full output.`, { ...SO(`followups:${a.id}`, 'Fix'), agentType: V2 ? 'steppy' : 'devy' })
   if (st && st.ok) p.ok(); else say(a, `WARNING Follow-ups not written (${st ? st.output : 'the step returned nothing'}): add them by hand`) } }
 return p
}
async function followUps(a, r, soft) { const p = followUpPart(a, r, soft); if (p.cmd) await p.solo(); return p.out }
// blocking after steps.dev.fixRounds rounds: owner decision
async function askBlocking(a, r, open, decided) {
 const pend = open.map((f) => decided.get(fkey(f))).filter((v) => v && !['A', 'B'].includes(v))
 if (pend.length === open.length) { say(a, `still blocking; the owner's answer to ${pend[0]} is pending - not merged`); return pend[0] }
 const mrs = urls(r.mrs, ' '), q = cl(open.map((f) => `${fkey(f)}: ${f.problem}`).join(' / '), 400), k = stepOf('steps.dev.fixRounds', a, 2), n = `${k} fix round${k === 1 ? '' : 's'}`
 const dv = cl(open.map((f) => ((r.disputes || []).find((d) => d.finding === fkey(f)) || {}).evidence).filter(Boolean).join('; ') || (r.summary || '').split('\n').pop(), 200)
 const id = await debateOrAsk(a, { item: mrs, question: `Still blocking after ${n}: ${q}`, trigger: 'rejected twice', recommend: 'B',
  options: [`A: merge by hand, the finding goes to Follow-ups (devy: ${dv})`, `B: hold, fix it by hand (revy: ${cl(open[0].fix, 150)})`] }, 'Fix')
 say(a, `re-review still blocking after ${n} (${open.length}): ${id ? `decision ${id} asked` : 'WARNING decide ask failed'} - not merged`)
 if (id) decisions.push({ agent: a.id, item: mrs, decisionId: id, question: `still blocking: ${q}` })
 return id
}
// a person's phase (steps.dev.localPerson / reviewPerson): ask, wait; changes -> a fix round with the person's words, asked again
async function personGate(a, r, ph) {
 const what = ph === 'local' ? 'test the branch by hand (testing-goals doc)' : 'review the MRs'
 for (let round = 0; ; round++) {
  const mrs = urls(r.mrs, ' '), id = await debateOrAsk(a, { item: mrs, question: `${ph}:person (steps.dev.${ph}Person): ${what}: ${mrs}`, why: `flow hand-off ${ph}:person, round ${round + 1}`, recommend: 'A',
   options: ['A: approved - go on', 'B: changes - say what in the answer'] }, ph === 'local' ? 'Review' : 'Fix', true)
  if (!id) return { rep: r, held: `${ph}:person: the ask failed` }
  decisions.push({ agent: a.id, item: mrs, decisionId: id, question: `${ph}:person` })
  say(a, `${ph}:person: waits for ${id}`)
  const w = (await waitAnswer(id, `person-${ph}:${a.id}`, ASK_SLICES)) || ''
  if (PERSON_OK(w)) return { rep: r }
  if (!/ANSWERED \S+:\s*\S/i.test(w)) return { rep: r, held: `${ph}:person ${id}: ${WAIT_STOP.get(id) || 'no answer within the wait'}` }
  if (round >= stepOf('steps.dev.fixRounds', a, 2) || !(await gate('Fix'))) return { rep: r, held: `${ph}:person ${id}: changes asked after ${round} fix round(s): a person finishes it` }
  const said = w.replace(/^[\s\S]*?ANSWERED \S+:\s*/i, '').trim()
  const r2 = await agent(fixPrompt(a, r, [{ mr: urls(r.mrs), file: '-', severity: 'blocking', problem: `${ph}:person asked for changes: ${cl(said, 600)}`, fix: 'as the person says' }]), dvo(a, 'fix', 'Fix'))
  if (!r2) return { rep: r, held: `${ph}:person: the fix agent returned nothing` }
  contested(a, r2)
  const f = await fixLoop(a, r, r2, `Person ${ph} round`)
  if (f.held) return f
  r = f.rep
 }
}
// steps.custom.merge.pre|post (crafty.py phase run): none set -> no step
async function customSteps(a, r, w) {
 if (!CUSTOM('merge', w).length) return ''
 const s = await runStep(`python -X utf8 ${DEV} phase run -Phase merge -When ${w} -Task '${AREA_TASK[a.id] || a.task || A.task || ''}' -Dir '${ls(r.worktrees)[0] || '.'}'`, `custom-merge-${w}:${a.id}`, 'Fix', { ok: 'when it exits 0', whole: true })
 say(a, `custom merge.${w}: ${s && s.ok ? 'ok' : 'FAIL'}`)
 return s && s.ok ? '' : `custom step merge.${w} failed: ${String((s && s.output) || 'no answer').slice(0, 300)}`
}
// ---- debate: one revy answer per dispute; still split -> a debate or an A/B ask
async function settleDisputes(a, rep, open, decided) {
 const of = (d) => open.find((f) => fkey(f) === d.finding), all = ls(rep && rep.disputes).filter((d) => d && d.evidence && !decided.has(d.finding))
 for (const d of all) { const f = hit(open, d.finding); if (f) d.finding = fkey(f); else say(a, `WARNING the devy contests '${cl(d.finding, 120)}', no open blocking finding: ${cl(d.evidence, 200)}`) }
 const ds = all.filter((d) => of(d) && !decided.has(d.finding))
 if (!ds.length || !stepOn('steps.dev.disputes', a, 'on')) return open   // steps.dev.disputes off: a contested finding stays open (fix round, then an ask)
 const said = new Map()   // finding key -> the owner's free-text answer
 say(a, `devy contests ${ds.length} finding(s) -> one revy answer`)
 const v = await agent(`Kind dispute: devy ${a.id} contests your findings on ${urls(rep.mrs)}; answer as your agent definition says.${PATHS}
${ds.map((d, i) => `- F${i + 1} ${d.finding}: ${of(d).problem} | devy: ${d.evidence}`).join('\n')}`, { label: `dispute:${a.id}`, phase: 'Review', schema: ANSWERS, agentType: 'revy', ...pick('review') })
 for (const x of ls(v && v.answers)) if (!hit(ds.map(of), x.finding)) say(a, `WARNING the reviewer answers '${cl(x.finding, 120)}', no contested finding`)
 for (const d of ds) {
  const ans = ls(v && v.answers).find((x) => hit(ds.map(of), x.finding) === of(d)) || {}, q = `Dispute on ${d.finding}: ${cl(of(d).problem, 200)} (revy: ${cl(ans.why, 150)})`
  if (ans.verdict === 'withdrawn') { decided.set(d.finding, 'A'); continue }
  const id = await debateOrAsk(a, { item: d.finding, question: q, trigger: 'dispute', recommend: 'B', options: [`A: devy - no fix: ${d.evidence}`, `B: revy - fix it: ${ans.evidence || of(d).fix}`] }, 'Review')
  if (id) { decisions.push({ agent: a.id, item: d.finding, decisionId: id, question: q }); decided.set(d.finding, id) }
 }
 await Promise.all([...decided].filter(([k, v]) => ds.some((d) => d.finding === k) && !['A', 'B'].includes(v)).map(async ([k, id]) => {
  const w = (await waitAnswer(id, `dispute-wait:${a.id}`, ASK_SLICES)) || '', ch = (PICKED(w, 'A|devy') && 'A') || (PICKED(w, 'B|revy') && 'B')
  if (ch) decided.set(k, ch)
  else if (/ANSWERED \S+:\s*\S/i.test(w)) { decided.set(k, 'B'); said.set(k, w.replace(/^[\s\S]*?ANSWERED \S+:\s*/i, '').trim()); know(a, 'decision', [{ item: k, decisionId: id, ans: w }]) }
 }))
 return open.filter((f) => decided.get(fkey(f)) !== 'A').map((f) => (said.has(fkey(f)) ? { ...f, owner: cl(said.get(fkey(f)), 300), fix: `${f.fix || ''} (owner: ${cl(said.get(fkey(f)), 300)})` } : f))
}
// the workflow runs every debate turn itself: a workflow agent cannot start agents (10 failed moderator steps to 2026-12-08)
async function debateRun(a, f, ph) {
 const turn = (sd, rd) => agent(`Kind debate-turn (${sd === 'revy' ? 'the summariser' : `advocate of option ${sd}`}, round ${rd}): run python -X utf8 ${ORCH} debate brief -File '${f}' -Side ${sd} -Round ${rd}, follow it, record your JSON with the debate put line it prints, then return ${sd === 'revy' ? 'that JSON' : 'ok=true (false: the put failed), output = the DEBATE PUT line'}.${PATHS}`,
  sd === 'revy' ? { label: `debate:${a.id}~revy${rd}`, phase: ph, schema: VERDICT, agentType: 'revy', ...pick('review') }
   : { label: `debate:${a.id}~${sd}${rd}`, phase: ph, schema: OK_SCHEMA, agentType: 'rechy', ...(DM.length ? { model: DM[sd === 'A' ? 0 : DM.length - 1] } : pick('debate')) })
 for (const rd of [0, 1]) if (!(await Promise.all(['A', 'B'].map((sd) => turn(sd, rd)))).every((r) => r && r.ok)) return false
 const v = await turn('revy', 1)
 if (v && String(v.settleBy || '').trim()) await turn('revy', 2)
 return !!(v && v.recommend)
}
// one debate per run, else an A/B ask
async function debateOrAsk(a, d, ph, plain) {
 const arg = `-Item '${cl(d.item, 200)}' -Question "${cl(d.question, 400)}" -Options ${[].concat(d.options).slice(0, 2).map((o) => `"${cl(o, 300)}"`).join(' ')}`
 const did = (s) => (((s && s.output) || '').match(/DECISION (\S+)/) || [])[1] || '', DOK = { ok: 'when it prints DECISION <id>' }
 const dm = stepOf('steps.dev.debate', a, 'once')
 if (!plain && (d.owner || dm === 'always' || (dm === 'once' && !DEB.used++)) && await gate(ph)) {
  // debate start refuses a 2nd debate per run unless -Always (mode always; tidy-24: REFUSED debate-still-<n>)
  const st = await runStep(`python -X utf8 ${ORCH} debate start -Run ${RUN}${dm === 'always' ? ' -Always' : ''} -Agent ${a.id} ${arg} -Why '${d.trigger}'${d.owner ? ' -Owner' : ''}`, `debate-start:${a.id}`, ph, { ok: 'when it prints DEBATE <file>', again: ' On a REFUSED line (the run had its debate), return it at once: never rerun the command (the workflow asks A/B).' })
  const f = (((st && st.output) || '').match(/DEBATE (\S.*\.json)/) || [])[1] || ''
  const id = did(f && await debateRun(a, f, ph) && await runStep(`python -X utf8 ${ORCH} debate ask -File '${f}'`, `debate-ask:${a.id}`, ph, DOK))
  say(a, `debate (${d.trigger}) on ${d.item}: ${id ? `decision ${id}` : 'failed, plain ask'}`)
  if (id) return id
 }
 return did(await runStep(`python -X utf8 ${ORCH} decide ask -Run ${RUN} -Agent ${a.id} -Context "${cl(d.why || `${d.trigger || 'a review'} left 2 valid paths`, 200)}" ${arg} -Recommend ${/^[AB]$/i.test(d.recommend) ? d.recommend.toUpperCase() : 'B'}`, `decide:${a.id}`, ph, DOK))
}
// a step's JSON: fences and lines round it do not count (a function: the stages above call it before this line runs)
function jsonOf(s) { const t = unwrap(s), i = t.search(/^[[{]/m); return JSON.parse(i < 0 ? '' : t.slice(i, Math.max(t.lastIndexOf(']'), t.lastIndexOf('}')) + 1)) }
// producers open: consumers wait
async function waitMerged(wait, label, tries = WAIT_SLICES) {
 for (let t = 0, bad = 0; t < tries && wait.length; t++) {
  const w = await runStep(`python -X utf8 ${DEV} pipes -Mrs ${urls(wait, ',')} -MaxMinutes ${PIPE_MIN} -UntilMerged`, label, 'Fix', { ok: 'when it prints JSON', slow: true, whole: true }).catch(() => null)
  let st
  try { st = jsonOf(w && w.output).mrs || [] } catch (e) { if (++bad > 2) break; continue }   // two unreadable answers are allowed
  for (const s of st) if (s.status === 'merged') MERGED_SEEN.add(nu(s.mr))
  wait = wait.filter((m) => !MERGED_SEEN.has(nu(m.url)))
  if (st.some((s) => ['failed', 'canceled', 'closed', 'bad-url'].includes(s.status))) break
 }
}
async function producersOpen(a) {
 if (!DEPS[a.id].length) return []
 const prods = await Promise.all(DEPS[a.id].map((id) => SETTLED[id].p))
 const unmerged = (i) => !prods[i] || !prods[i].report || !prods[i].report.mrs.length ? [{ url: '' }] : uniqMr(prods[i].report.mrs).filter((m) => !m.merged && !MERGED_SEEN.has(nu(m.url)))
 const wait = DEPS[a.id].flatMap((id, i) => unmerged(i))
 if (wait.every((m) => m.url && ['SCHEDULED', 'WAIT'].includes(m.mergeState) && !isHeld(m))) await waitMerged(wait, `producer-wait:${a.id}`)
 return DEPS[a.id].filter((id, i) => unmerged(i).length)
}
async function ship(a, x) {
 const held = x.report.mrs.filter((m) => !m.merged && isHeld(m))
 if (held.length) say(a, `${held.length} MR(s) held for approval: ${urls(held)}`)
 if (!toShip(x.report).length) return x
 const late = await producersOpen(a)
 if (late.length) return { ...x, shipFindings: [BLOCK(x.report.mrs, `Producer(s) ${late.join(', ')} not merged: nor these (merge order).`, 'Merge the producer, then these.')], mergeOrderHeld: true }
 const cpre = await customSteps(a, x.report, 'pre')
 if (cpre) return { ...x, blocked: cpre, shipFindings: [BLOCK(x.report.mrs, cpre, 'Fix what the step names, then merge (crafty.py phase run -Phase merge -When pre).')] }
 const open = toShip(x.report), cons = open.filter(isConsumer)
 const pairs = cons.flatMap((c) => open.filter(isProducer).map((p) => `${c.url}>${p.url}`))
 if (pairs.length) {
  const tid = String(ls(a.tasks)[0] || AREA_TASK[a.id] || a.task || A.task || (String(a.items || '').trim().match(/^[^\s,;]+/) || [''])[0] || a.branch || '').replace(/['"`$\r\n]/g, '').trim()
  const reg = tid ? await runStep(`python -X utf8 ${ORCH} track add -Task '${tid}' -Mrs '${(cons[0] || open[0]).url}' -MergeAfter '${pairs.join(',')}'`,
   `order:${a.id}`, 'Fix', { ok: 'when its last line lists "merge-after:"' }) : { ok: false, output: `no task id for area ${a.id} (args agents[].tasks, task, branch or items)` }
  if (!reg || !reg.ok || !/merge-after:/.test(reg.output)) return { ...x, mergeOrderHeld: true, shipFindings: [BLOCK(open, `Merge order not registered (${reg ? reg.output : 'the step returned nothing'}): nothing merged.`, `bossy.py track add -Task <id> -MergeAfter '${pairs.join(',')}', then devtools.py merge`)] }
 }
 const go = async () => { const s = await agent(shipPrompt(a, x.report), { label: `ship:${a.id}`, phase: 'Fix', schema: REPORT, agentType: 'devy', ...pick('ship'), effort: 'low' })
  if (s) await waitMerged(s.mrs.filter((m) => m.mergeState === 'SCHEDULED' && isSerial(m)), `merge-wait:${a.id}`, MERGE_SLICES)
  return s }
 const r3 = await (open.some(isSerial) ? (LINE = LINE.then(go, go)) : go())
 if (!r3) { say(a, `WARNING ship agent returned nothing`); return { ...x, shipFindings: [BLOCK(open, 'Merge state unknown: the merge step returned nothing.', 'Read each MR: merged or scheduled is fine, else devtools.py merge again.')] } }
 const state = new Map(r3.mrs.map((m) => [nu(m.url), m.mergeState || (m.merged ? 'MERGED' : 'OPEN')]))
 const mrs = uniqMr(x.report.mrs).map((m) => { const s = m.merged ? 'MERGED' : (state.get(nu(m.url)) || m.mergeState || 'OPEN'); return { ...m, mergeState: s, merged: s === 'MERGED' } })
 const live = mrs.filter((m) => m.mergeState === 'HELD')
 if (live.length) say(a, `${live.length} MR(s) held: the merge deploys to customers and needs the owner's word: ${urls(live)}`)
 const conflicts = mrs.filter((m) => m.mergeState === 'CONFLICT').map((m) => BLOCK([m], `Merge conflict outside append-only files: ${r3.summary}`.slice(0, 1500), 'wt sync, resolve by hand, re-check, push --force-with-lease, devtools.py merge again.'))
 const NEXT = { 'WAIT': 'devtools.py merge again later (or bossy.py track run once the producer merged)',
  'PIPELINE_FAILED': 'reproduce the failing job through the gate (crafty.py check), fix, push, merge again (a /buildy fix round)',
  'NOT_MERGED': 'read the MR state (approvals, draft, permissions), then devtools.py merge again or by hand', 'OPEN': 'devtools.py merge again' }
 for (const m of mrs.filter((m) => !isHeld(m) && m.mergeState in NEXT)) {
  conflicts.push({ mr: m.url, file: '-', severity: 'blocking', problem: `Not merged (${m.mergeState}): ${r3.summary}`.slice(0, 1500), fix: NEXT[m.mergeState] })
 }
 const cpost = mrs.some((m) => m.merged) ? await customSteps(a, x.report, 'post').catch((e) => `custom step merge.post did not run: ${String((e && e.message) || e).slice(0, 200)}`) : ''
 if (cpost) conflicts.push({ mr: urls(mrs), file: '-', severity: 'should-fix', problem: cpost, fix: 'crafty.py phase run -Phase merge -When post, by hand' })
 return { ...x, shipFindings: conflicts, report: { ...x.report, mrs, summary: `MR state (authoritative): ${mrs.map((m) => `${m.url} ${m.mergeState}`).join(', ')}\n\n${x.report.summary}` } }
}

const out = results.filter(Boolean), fromReports = (k) => out.flatMap((x) => (x.report ? x.report[k] : []))
for (const x of out) {
 if (x.error) { if (x.waitFor) say(x, `BLOCKED by unmerged producer(s) ${x.waitFor.join(', ')}: not started (outcome.afterMerge.next)`); else if (!x.blocked) say(x, `ERROR ${x.error}`); continue }
 const r = x.report
 say(x, `${r.mrs.filter((m) => m.merged).length}/${r.mrs.length} MRs merged, scheduled ${r.mrs.filter((m) => m.mergeState === 'SCHEDULED').length}, local ${ltOf(r).status || '?'}, done ${r.done.length}, deferred ${r.deferred.length}${x.blocked ? `, BLOCKED (${x.blocked})` : ''}`)
}
const endOut = await measure('Fix', [releaseCmd(A.agents.map((a) => a.id))])   // every area's leases (backstop), then the spend
if (!endOut || endOut.some((l) => /\b(error|failed|refused)\b/i.test(l) && !/no lease held/.test(l))) log(`WARNING release of ${A.agents.map((a) => a.id)} failed (${endOut ? endOut.join(' ').slice(0, 300) : 'no answer'}): the server's sweep reclaims after the grace`)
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
// parked waits (no answer within the wait, or a step that failed): one look each before the run returns; answered meanwhile -> the area continues in outcome.next
const BACK = Object.values(KNOWN).flat()
// a question whose wait step died gets its look too
for (const x of out.filter((y) => y.error && !y.waitFor && y.report)) for (const d of ls(x.report.needsDecision)) if (d.decisionId && !PARKED.some((p) => p.agent === x.id && p.id === d.decisionId && p.item === d.item)) PARKED.push({ agent: x.id, kind: 'decision', item: d.item, id: d.decisionId })
await Promise.all(PARKED.filter((p) => !BACK.some((b) => b.agent === p.agent && b.id === p.id && b.item === p.item)).map(async (p) => {
 const w = await runStep(`python -X utf8 ${ORCH} decide wait -Id ${p.id} -MaxMinutes ${V2 ? 0 : 1}`, `pickup:${p.id}`, 'Fix', { ok: 'when it prints ANSWERED' }).catch(() => null)
 if (w && w.ok && !(p.kind === 'ENV-FIX' && !ENV_DONE(w.output))) BACK.push({ ...p, ans: String(w.output).trim() })
}))
// answers of the run before that no report finished, then this run's
const ansOf = (id, r) => uniq([...ls((RES[id] || {}).answers).filter((s) => !ls(r && r.done).some((i) => String(s).includes(`(item ${i})`))), ...BACK.filter((p) => p.agent === id).map((p) => `${p.kind} ${p.id} (item ${p.item}): ${p.ans}`)])
const doneOf = (id, r, open) => uniq([...ls((RES[id] || {}).done), ...ls(r.done)]).filter((i) => !open.includes(i))
const dead = (x) => (x.error && !x.waitFor) || x.stopped, cutOff = (x) => x.budgetStopped || (x.report && x.report.budgetStopped) || dead(x)
const backIds = uniq(BACK.map((p) => p.agent)).filter((id) => orig(id) && out.some((x) => x.id === id && x.report && !cutOff(x)))
if (backIds.length) log(`PICKUP: answered while parked: ${BACK.map((p) => `${p.kind} ${p.id} (${p.agent})`).join(', ')}`)
const cut = out.filter(cutOff)   // stopped by the budget or dead: they go on in the next run
const leftover = [...cut.map((x) => orig(x.id)).filter(Boolean), ...backIds.map(orig), ...(BATCH ? A0.agents.slice(BATCH) : [])]
// an open item is never skipped with the build, nor one the report does not name (free text: not decidable)
const openOf = (r) => [...ls(r.deferred).filter((d) => !d.ownerDecided && d.kind !== 'people').map((d) => d.id), ...[...ls(r.needsDecision), ...ls(r.needsEnvFix), ...ls(r.debate)].map((d) => d.item)]
const unsaid = (id, r) => itemsOf(orig(id) || {}).filter((i) => /^[\w.#-]*\d[\w.#-]*$/.test(i) && ![...ls((RES[id] || {}).done), ...ls(r.done), ...ls(r.deferred).map((d) => d.id)].some((d) => String(d).split(/[\s,;:()]+/).includes(i)))
const putOff = (id, r) => byId([...ls((RES[id] || {}).deferred), ...ls(r.deferred).filter((d) => d.ownerDecided)])
// a brief's debate question nobody was asked yet, or whose answer nobody holds: the next run asks it
const debateDue = (id, r) => { const a = orig(id), i = debateOn(a) && a.debate.item; return (i && !decisions.some((d) => d.agent === id && d.item === i && (!ls(r.needsDecision).some((n) => n.decisionId === d.decisionId && n.item === i) || BACK.some((b) => b.agent === id && b.id === d.decisionId && b.item === i))) && !ls(r.deferred).some((d) => d.id === i)) || undefined }
// an area the batch puts off keeps what the run before knew
const resMap = Object.fromEntries([...(BATCH ? A0.agents.slice(BATCH) : []).filter((g) => RES[g.id]).map((g) => [g.id, RES[g.id]]), ...cut.map((x) => {
 const p = RES[x.id] || {}, r = x.report, answers = ansOf(x.id, r), state = dead(x) ? 'died' : 'budget stop'
 if (!r) return [x.id, { ...p, state, skip: ls(p.skip), answers, ...(debateOn(orig(x.id)) && { debateDue: true }) }]
 const open = openOf(r), again = open.length || answers.length || r.handoff || unsaid(x.id, r).length, skip = again ? ls(p.skip).filter((k) => k !== 'build') : uniq([...ls(p.skip), ...(cnt(r.mrs) && ltOf(r).status === 'PASS' ? ['build'] : [])])
 // dead: commits after its report are possible, so its test result and heads prove nothing
 return [x.id, { ...p, debateDue: debateDue(x.id, r), state, skip, loop: dead(x) ? { status: 'NONE', evidence: String(x.error || x.stopped) } : { status: ltOf(r).status, evidence: ltOf(r).env }, mrs: dead(x) ? ls(r.mrs).map(({ head, ...m }) => m) : r.mrs || [], doc: r.testerGuide || '', worktrees: r.worktrees || [], answers, handoff: r.handoff || undefined, ...(again && { done: doneOf(x.id, r, open) }), ...(cnt(putOff(x.id, r)) && { deferred: putOff(x.id, r) }) }] }),
 // the answered items are built; the others stay done (never redone), merged MRs named
 ...backIds.map((id) => { const r = out.find((x) => x.id === id).report; return [id, { ...(RES[id] || {}), handoff: undefined, debateDue: undefined, ...(cnt(putOff(id, r)) && { deferred: putOff(id, r) }), state: 'answered while parked', skip: [], mrs: r.mrs.filter((m) => !m.merged), merged: r.mrs.filter((m) => m.merged).map((m) => m.url), done: doneOf(id, r, BACK.filter((p) => p.agent === id).map((p) => p.item)), doc: r.testerGuide || '', worktrees: r.worktrees || [], answers: ansOf(id, r) }] })])
if (leftover.length) { outcome.next = nextCall(leftover.map((g) => (MODE === 'bugfix' ? { ...g, kind: g.kind || 'fix' } : g)), Object.keys(resMap).length ? { mode: 'resume', resume: resMap } : {}); log(`NEXT: ${leftover.length} area(s) continue in a new run: ${leftover.map((g) => g.id).join(', ')} (outcome.next)`) }
const held = out.filter((x) => x.waitFor)
if (held.length) outcome.afterMerge = { waitFor: uniq(held.flatMap((x) => x.waitFor)), next: nextCall(held.map((x) => orig(x.id))) }
for (const g of outcome.testerGuides) if (g.docsExempt) log(`${g.agent}: ${g.guide}`); else if (CFG.humanDoc !== false && (!g.guide || g.guide === 'MISSING' || /^(none|n\/a)/i.test(g.guide))) log(`${g.agent}: no human testing doc (${g.guide}): the coordinator gets one before testers start`)

// ---- deploy: merged work joins the deploy batch (bossy E5)
phase('Deploy')
const shipped = !stepOn('steps.dev.deployRequest', null, 'on') ? (log('deploy request: off (steps.dev.deployRequest): a person names the MRs in deploy <env>'), []) : out.flatMap((x) => (x.report && x.resumed !== 'done' && !DV(x) ? x.report.mrs.filter((m) => m.merged || m.mergeState === 'SCHEDULED').map((m) => m.url) : []))
const dp = shipped.length ? await runStep(`# record the merged MRs as pending only: this step deploys nothing and asks nobody
python -X utf8 ${ORCH} deploy request -Mrs ${shipped.join(',')} -Run ${RUN} -Note "buildy ${RUN}" -Json -Quiet`,
 'deploy-batch', 'Deploy', { whole: true }).catch(() => null) : null
if (shipped.length) {
 try { outcome.deployBatch = dp.output ? jsonOf(dp.output) : [] } catch (e) { outcome.deployBatch = { raw: dp ? dp.output : 'deploy-batch agent returned nothing' } }
 if (!Array.isArray(outcome.deployBatch)) log(`WARNING deploy request failed (${String(outcome.deployBatch.raw || '').slice(0, 200)}): bossy.py deploy request by hand for ${shipped.length} MR(s)`)
 const ask = Array.isArray(outcome.deployBatch) && outcome.deployBatch.some((p) => p && p.trigger === 'ask')
 if (Array.isArray(outcome.deployBatch)) log(ask ? `DEPLOY ASK: ${shipped.length} MR(s) merged; the coordinator asks the owner once per env (bossy.py deploy plan)`
  : `DEPLOY BATCH: ${shipped.length} MR(s) merged; they wait for a person's "deploy <env>" (nobody asks)`)
}

// ---- learn: signals for /learny
phase('Learn')
const retroDue = (o) => { log('RETRO DUE: run /learny once no other workflow of this session runs'); return { ...o, retroDue: true } }
const eventful = out.some((x) => x.error || x.blocked || x.fixed !== undefined || cnt(x.findings) || (x.report && x.report.deferred.length)) || outcome.openFindings.length > 0 || decisions.length > 0 || envFixes.length > 0
const CLEAN = stepOn('steps.dev.cleanup', null, 'on')   // its own leaf; rides in the learn agent's turn only when both run
if (LEARN === false || (LEARN === 'auto' && !eventful)) {
 if (CLEAN) await runStep(`python -X utf8 ${ORCH} cleanup -Quiet -WorktreeIdleHours 0`, 'cleanup', 'Learn').catch(() => log('WARNING cleanup did not run: the heartbeat does it later')); else log('cleanup: off (steps.dev.cleanup)')
 return retroDue(outcome)
}
const learned = await agent(`Kind retro (learn step): this /buildy run's signals (skills crafty | envy | other): ${RETRO}${CLEAN ? `; cleanup: python -X utf8 ${ORCH} cleanup -WorktreeIdleHours 0 (say what it freed)` : ''}.${PATHS}
Outcome (JSON, a row per line):
${fitRows([...Object.entries(outcome).filter(([k]) => k !== 'agents'), ...out.map((x) => [`agent ${x.id}`, x])])}`, { label: 'learn', phase: 'Learn', schema: LEARN_SCHEMA, agentType: 'kitty', ...pick('learn'), effort: 'low' }).catch(() => null)
if (learned) log(`learn: ${learned.signals} signal(s)`)
return retroDue(outcome)
