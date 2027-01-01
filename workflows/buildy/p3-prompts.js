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
const areaNote = (a) => (globs(a) ? `AREA PATHS: wt lease -Scope '${globs(a)}'.\n` : '') + (AREA_TASK[a.id] ? `TRACKER TASK: ${AREA_TASK[a.id]} (subtask of ${a.task || A.task}) = <task> in every tracker step; never the parent's status.\n` : '')
const SW = `${K}/references/ship.md "In a /buildy wave"`
// a next run is mode resume for all: an area without a RES entry never started and runs as the first run would have run it; a fix keeps its reproduce-first step
const modeOf = (a) => (MODE !== 'resume' ? MODE : [RES[a.id] && 'resume', a.kind === 'fix' ? 'bugfix' : !RES[a.id] && 'feature'].filter(Boolean).join(', '))
const FLOW = (a) => `THE DEV FLOW = crafty SKILL.md steps 0-9 and your agent rules with your agent definition's "In a /buildy wave" commands: run ${RUN}, mode ${modeOf(a)}, <O> = ${ORCH}. Do NOT merge (the workflow does): merged=false, mergeState OPEN.`
// work mode (kitbag.py settings mode): steps.dev.tests, steps.custom, steps.dev.localPerson / reviewPerson; today's defaults add nothing
const CUSTOM = (p, w) => ls(((stepOf('steps.custom', null, {}) || {})[p] || {})[w])
const TST = (a) => stepOf('steps.dev.tests', a, 'after')
const DOCS_OFF = (a) => [!stepOn('steps.docs.testing-doc', a, 'on') && 'testing-doc', !stepOn('steps.docs.testing-ai', a, 'on') && 'testing-ai', !stepOn('steps.docs.goals', a, 'on') && 'goals'].filter(Boolean)
const docsNote = (off) => (off.length ? `\nDOCS STEP OFF (steps.docs.*: ${off.join(', ')}): write none of those (goals = no cases spec); finish <task> - ${off.includes('testing-ai') ? '' : off.includes('goals') ? '--ai <ai.md> ' : '--ai cases '}; no gate asks for them; testerGuide "n/a: steps.docs off" when testing-doc is off.` : '')
const modeNote = (a) => (stepOn('steps.dev.mr', a, 'on') ? '' : '\nNO MR (steps.dev.mr off): push the branch, raise no MR (devtools.py mr refuses); report mrs []: review, CI and merge are skipped, a person raises it.') + docsNote(DOCS_OFF(a)) + (LOOP_OFF(a) ?'\nNO LOCAL LOOP (steps.dev.local not block): skip crafty step 5 (PHASE code\'s "then step 5" too) unless the brief asks for it; code, unit tests, push, MR, testing docs; report localTest NONE.' : '') + (['test-first', 'bdd'].includes(TST(a)) ? `\nTEST-FIRST (steps.dev.tests ${TST(a)}): ${K}/SKILL.md step 3 CODE, its Test-first line: ${TST(a) === 'bdd' ? "the cases and failing tests from the spec's Given/When/Then scenarios" : 'the failing tests and goals cases'} before product code, each run red and its FAIL recorded (devtools.py cases result <task> <case> FAIL <log>), then code to green, then refactor.` : '') +
 (['code', 'local', 'review'].some((p) => CUSTOM(p, 'pre').length || CUSTOM(p, 'post').length) ? `\nCUSTOM STEPS (steps.custom): at the code, local and review boundaries run python -X utf8 ${DEV} phase run -Phase <phase> -When <pre|post> -Dir <wt> -Task <task>; a DO line is yours to do; a blocking FAIL: fix it before the next phase.` : '')
// args.phases: a devy goes on under budget.handoffAt (the BUDGET line; read once it is recorded)
const GO = () => { const p = `${Math.round(100 * (BUD.handoffAt > 0 && BUD.handoffAt <= 1 ? BUD.handoffAt : 0.8))}%`; return ` Under ${p} of your budget (beat) go on yourself; at ${p}: checkpoint, HANDOFF.` }
const PH = {
 get code() { return `\nPHASE code (1 of 3): crafty steps 0-4 (code, cases spec, unit tests, commit, push), checkpoint -Step commit; then step 5, its PASS: ${K}/references/ship.md steps 6-9.${GO()}` },
 get local() { return `PHASE local (2 of 3): crafty step 5 on your pushed branch (a fix: steps 3-4 again), checkpoint -Step loop; its PASS: ${K}/references/ship.md steps 6-9.${GO()}` },
 ship: `PHASE ship (3 of 3): ${K}/references/ship.md steps 6-9 only; code changes only when a check fails; a local-loop waiver moves who tests or when, the testing docs (steps.docs.*) and their gates hold (AGENTS.md "Routes"). Report.`,
 held: ' The local loop is held (FAIL, BLOCKED or not run): Draft MRs only; no finish, tracker step or deploy request.' }

// the board RUN-ID holds leases, commits and env deploys: fixed at join (-Agent) so build, lease and ship agree; the bare area id was refused 4x (tidy-11)
const RID = (a) => `devy-${a.id}`, RID_NOTE = ' (board join PARALLEL / REFUSED names another RUN-ID: then use that one wherever this prompt says devy-<area>, and report it as runId)'
// --run: step 0's notes read the run's pinned settings (work mode), as this workflow does
const BOARD = (a) => `Step 0 note inject: add --run '${RUN}/${a.id}'.\nBoard: python -X utf8 ${ORCH} board join -Type devy -Agent ${RID(a)} -Run ${RUN} -Area ${a.id} -Items '${a.items}'`
const debateOn = (a) => a.debate && (MODE !== 'resume' || !RES[a.id] || RES[a.id].debateDue)   // debateDue: its builder died before the question was asked for good; no RES entry: never started
function buildPrompt(a) {
 const dn = debateOn(a) ? `ITEM ${a.debate.item} WAITS for the owner (${a.debate.question}; the workflow debates and asks): build the rest, never report it.\n` : '', rs = RES[a.id] || {}
 return `${WHY}${dn}
You are devy ${a.id} in a parallel wave (${modeOf(a)}; kind: ${a.kind || (MODE === 'bugfix' ? 'fix' : 'feature')}).${ENV(RID(a))}${RID_NOTE}
Follow ${K}/SKILL.md and the brief (it wins): your part only, python -X utf8 ${DT} brief ${A.brief} ${a.id}, never Read it whole.
${RES[a.id] ? `RESUMING: done steps at recovery: ${ls(rs.skip).join(', ') || 'none'}${cnt(rs.mrs) ? `; open MRs ${urls(rs.mrs, ' ')}` : ''}${cnt(rs.worktrees) ? `; worktrees ${rs.worktrees.join(' ')} (continue there)` : ''}${cnt(rs.answers) ? `; answered while the run waited (finish those items accordingly): ${rs.answers.join(' | ')}` : ''}${cnt(rs.done) ? `; items already done, never redo: ${rs.done.join(', ')}${cnt(rs.merged) ? ` (merged: ${rs.merged.join(' ')})` : ''}` : ''}${cnt(rs.deferred) ? `; put off by the owner, leave them: ${rs.deferred.map((d) => d.id).join(', ')}` : ''}${rs.handoff ? `; the builder before you left a resume brief, read it first: ${rs.handoff}` : ''}; the rest: templates.md "Resume brief".\n` : ''}YOU ARE ${a.id}. Items: ${a.items}. Area: ${a.area}.
${BOARD(a)} -Contracts <brief>.contracts.md if any; DUPLICATE -> stop.
Worktrees: pool slots leased as ${RID(a)} (crafty Rules "Worktrees").
${V3 && a.note ? 'NOTE (a guess in it, or a line under "Verify yourself": check it before you build on it): ' : ''}${a.note || ''}
${depNote(a)}${areaNote(a)}${FLOW(a)}${modeNote(a)}${HOLD_NOTE}`
}
const itemsOf = (a) => String(a.items || '').split(',').map((x) => x.trim()).filter(Boolean)
function synth(a) {
 const s = RES[a.id], stage = allDone(a) ? 'done' : skips(a, 'merge') ? 'merged' : 'open', lp = s.loop || {}, st = LOOP_OFF(a) && lp.status === 'FAIL' ? 'NONE' : lp.status || 'NONE'   // lp: bossy.py start's loop record; none = not proven, never a PASS; a FAIL holds only where the loop gates
 return { mrs: (s.mrs || []).map((m) => ({ ...m, merged: !!m.merged, mergeState: m.merged ? 'MERGED' : 'OPEN' })), worktrees: uniqPath(s.worktrees || []), done: itemsOf(a).filter((i) => !ls(s.deferred).some((d) => d.id === i)),
  deferred: ls(s.deferred), needsDecision: [], needsEnvFix: [], localTest: { status: st, env: `${['PASS', 'FAIL'].includes(lp.status) ? `recorded ${lp.status}` : 'not proven'} (resume: ${stage}): ${lp.evidence || 'no local loop recorded'}`, rounds: 0, failing: st === 'FAIL' ? [lp.evidence] : [], goalsDoc: '' }, needsLiveCheck: [], seed: [],
  summary: `resumed: skipped ${ls(s.skip).join(', ')}`, testerGuide: s.doc || '', resumed: stage }
}
function postMergePrompt(a, r) {
 return continuePrompt(a, r, `RESUME, ONLY THE HUMAN TESTING DOC: every MR below is MERGED (host-verified at recovery); build, review, CI and merge are done: never redo them, open no branch or MR.
${r.mrs.map((m) => `- ${m.url}`).join('\n')}
Complete the cases spec (devtools.py cases add / result), run devtools.py finish <task> cases review --ai cases (updates the task's docs, never new ones). Report these MRs merged=true, testerGuide = the human doc link.`)
}
const openBranches = (r) => (r.mrs || []).filter((m) => !m.merged).map((m) => ` ${m.url}${m.branch ? ` = ${m.branch}` : ''}`).join(';')
// the goals doc a report names: a path or link, never 'n/a', 'none' or nothing (262 of 269 'cases render goals' calls failed: no doc was written)
const goalsOf = (r) => { const g = String(ltOf(r).goalsDoc || '').trim(); return /^\W*(n\/?a|none|null|no|not|nothing|unknown)?\b\W*$|^\W*(n\/a|none|no|not|nothing)\b/i.test(g) ? '' : g }
function continuePrompt(a, r, why) {
 return `${WHY}
You are devy ${a.id} again (items ${a.items}, area ${a.area}).${ENV(RID(a))}${RID_NOTE}
${BOARD(a)}
Follow ${K}/SKILL.md and ${A.brief}. Lease again (python -X utf8 ${DEV} wt lease -Repo <repo> -Branch <branch> -Agent ${RID(a)}; last in ${(r.worktrees || []).join(', ') || 'see the board'}).${openBranches(r) && ` <branch> = the open MR's source branch, never a name from the brief:${openBranches(r)} (none shown: read it from the MR).`} Testing-goals doc: ${goalsOf(r) || '(none reported)'}.
${why}
Before any edit: ${V3 && goalsOf(r) ? 'read "## Impact map (before code)" of the goals doc; crafty step 2 only for what this work touches and the map lacks; no map: step 2 whole' : 'crafty step 2 (investigate, impact map)'}.
${areaNote(a)}${FLOW(a)}${modeNote(a)}${HOLD_NOTE}
Return the full report.`
}
const noGoals = (r) => r.resumed ? '(path not known after a resume: devtools.py cases render <task> goals; it says no cases spec: no goals check)' : '(none written: no goals check)'
function reviewPrompt(a, r) {
 const wait = [...ls(r.deferred).map((d) => `${d.id} (${d.reason})`), ...[...ls(r.needsDecision), ...ls(r.needsEnvFix), ...ls(r.debate)].map((d) => `${d.item} (${d.decisionId || d.envFixId || 'open question'})`)]
 const ap = globs(a)   // the brief's file may be named for another task: the area travels here (precheck SCOPE had no area)
 return `Kind mr: review devy ${a.id}'s MRs (items ${a.items}, area ${a.area}${ap ? `, paths ${ap}: precheck --scope '${ap}'` : ''}; its brief part: python -X utf8 ${DT} brief ${A.brief} ${a.id}; run ${RUN}) per your agent definition.${ENV(`review-${a.id}`)}
${r.mrs.map((m) => `- ${m.url} (${m.repo}${m.merged ? ', merged' : ''})`).join('\n')}
Testing-goals doc: ${goalsOf(r) || noGoals(r)}; ${V3 ? `judge the local test by its evidence links${r.resumed ? `; record at recovery, check it: ${ltOf(r).env}` : ''}` :`local test: ${ltOf(r).status || '?'} on ${ltOf(r).env || '?'}`}.
Task ${a.task || A.task || '(none)'}, contracts ${A.brief}.contracts.md: report rules[] (your step 3).
${cnt(r.assumptions) ? `The builder took as given (judge each against the spec and the brief): ${r.assumptions.join(' | ')}\n` : ''}${wait.length ? `Not in these MRs, open: ${wait.join('; ')}: a rule only such an item builds gets decision = that item and its reason.\n` : ''}Rules: ${K}/SKILL.md Rules, your steps 3 and 5 (precheck runs the mechanical rules: review logic). Only real problems; "blocking" = fix before it ships; scope: brief + these MRs.`
}
function migrationPrompt(a, r) {
 return `Kind migration: review the migrations in devy ${a.id}'s MRs (brief ${A.brief}; run ${RUN}) per your agent definition; findings only.${ENV(`migration-review-${a.id}`)}
${r.mrs.map((m) => `- ${m.url} (${m.repo})`).join('\n')}
blocking = data loss, no rollback, rows touched outside the change's filter.`
}
// steps.dev.review off: no revy (CI still gates); steps.dev.reviewData off: no datay migration review
const reviews = (a, r, more = '', none = null) => Promise.all([stepOf('steps.dev.review', a, 'blocking') === 'off' ? { findings: [] } : agent(reviewPrompt(a, r) + more, { label: `review:${a.id}`, phase: 'Review', schema: REVIEW_SCHEMA, agentType: 'revy', ...pick('review') }),
 a.migrations && stepOn('steps.dev.reviewData', a, 'on') ? agent(migrationPrompt(a, r) + more, { label: `migration-review:${a.id}`, phase: 'Review', schema: REVIEW_SCHEMA, agentType: 'datay', ...pick('review') }) : none])
const cl = (s, n) => String(s || '').replace(/["'`$\r\n]+/g, ' ').replace(/,/g, ';').slice(0, n)
// the finding of the list l that a text names: its key, its number, else the one key it holds
const hit = (l, t) => {
 const s = String(t || '').trim(), n = /^\W*F(\d+)\b/.exec(s), at = (k) => new RegExp('(^|[^\\w/.-])' + k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![\\w-]|:\\d)').test(s)
 const c = l.filter((f) => at(fkey(f))).sort((x, y) => fkey(y).length - fkey(x).length)
 return l.find((f) => fkey(f) === s) || (n && l[n[1] - 1]) || (c.every((f) => fkey(c[0]).includes(fkey(f))) ? c[0] : undefined)
}
const fplace = (f) => `${f.file}${f.line ? ':' + f.line : ''}`, fkey = (f) => f.id || fplace(f)
// two findings at one place, or a new text where no line says it is the same or the first was dropped (decided A): each its own id, so an answer to one never drops the other
const SAID = {}
const named = (a, l, decided = new Map()) => {
 const seen = (SAID[a.id] = SAID[a.id] || {}), sum = (f) => fnv(`${f.rule ? '' : nu(f.mr)} ${cl(f.problem, 2000)}`), now = {}
 for (const f of l) now[fplace(f)] = [...new Set([...ls(now[fplace(f)]), sum(f)])]
 return l.map((f) => {
  const p = fplace(f), s = sum(f), old = (seen[p] = seen[p] || {}), n = Object.keys(old).length
  if (!(s in old)) old[s] = now[p].length === 1 && (!n || (f.line && n === 1 && decided.get(Object.values(old)[0] || p) !== 'A')) ? (n ? Object.values(old)[0] : '') : `${p} [${s}]`
  return old[s] ? { ...f, id: old[s] } : f
 })
}
// a spec rule judged not as written that no finding names and no decision allows is a finding itself; one missing in some MRs holds when another review of the area saw it as written
const allows = (d, open) => String(d || '').split(/[\s,;:()]+/).some((w) => open.includes(w.replace(/\.$/, ''))) || (/\w/.test(d || '') && !/^\W*(decision\W+)?(none|n\/?a|null|nil|unknown|unclear|pending|undecided|tbd)\b|^\W*(decision\W+(?!.*\b(?:(?:dec|rule)-\w|d-\d{14}-)))?(no|not|nothing|missing|without)\b|^(?!.*\b(?:(?:dec|rule)-\w|d-\d{14}-)).*\b(cannot|could not|can't) find ([\w']+ ){0,4}(decisions?|one|anything|owner word)\b|\b(cannot|could not|can't) find (an? |any |the |owner )*decision\b|\bno (owner )?decision\b|\bis none\b/i.test(d))
const ruled = (r, v) => {
 const open = [...ls(r.deferred).map((d) => d.id), ...[...ls(r.needsDecision), ...ls(r.needsEnvFix), ...ls(r.debate)].map((d) => d.item)]
 const rs = ls(v.rules), t = ls(v.findings).map((f) => ` ${f.problem} ${f.fix} `).join(' ')
 const named_ = (id) => t.split(id).some((x, i, l) => i && !/[\w-]$/.test(l[i - 1]) && !/^(?:[\w-]|\.\d)/.test(x))
 const bad = rs.filter((x, i) => x.id && ['missing', 'different'].includes(x.state) && !allows(x.decision, open) && !rs.some((y, j) => y.id === x.id && ((y.state === 'as-written' && x.state === 'missing') || (j < i && y.state === x.state && !allows(y.decision, open)))) && !named_(x.id))
 return [...ls(v.findings), ...bad.map((x) => ({ mr: urls(r.mrs), file: `rule ${x.id}`, severity: 'blocking', rule: true, problem: `Spec rule ${x.id} is ${x.state === 'missing' ? 'missing' : 'built differently'} and no decision allows it.`, fix: `Build it as the spec says (read at ${x.where || '?'}), or dispute it with the decision that changed it.` }))]
}
const ANSWERS = obj({ answers: arr(obj({ finding: dsc('its number in the list (F2)'), verdict: { enum: ['withdrawn', 'upheld'] }, evidence: S, why: S }, ['finding', 'verdict', 'evidence'])) })
const DEB = { used: 0 }, DM = ls(A.debateModels)
const debated = (o, item, id, question) => id ? { ...o, needsDecision: [...(o.needsDecision || []), { item, decisionId: id, question }] } : { ...o, deferred: [...(o.deferred || []), { id: item, reason: 'debate and ask failed: the coordinator decides' }] }
const defer = (o, l) => ({ ...o, deferred: byId([...(o.deferred || []), ...l]) })
function fixPrompt(a, r, findings) {
 // precheck BEHIND after fix rounds (3 MRs, tidy-23): the round starts on the rebased branch
 return continuePrompt(a, r, `First, in each worktree: python -X utf8 ${DEV} wt sync -Dir <wt> (a conflict: resolve it before any fix).
Review or CI found these blocking problems in your MRs: fix each, or CONTEST one you can
disprove in disputes[] (evidence: file:line, a test, a measurement; revy answers once, then the owner); never skip one silently:
${findings.map((f, i) => `- F${i + 1} ${f.mr} ${fkey(f)}: ${f.problem} -> ${f.fix}`).join('\n')}
Then ${SW} FIX round; devtools.py precheck <task> --dir <wt> = 0 problems before you report.`)
}
// pre { name, cmd, lead? }: the item's mechanical part just before the wait, same step; its PART line names it and its exit; a rerun is a no-op
function ciPrompt(r, a, pre) {
 const pipes = `CLAUDE_AGENT='ci-${a.id}' python -X utf8 ${DEV} pipes -Mrs ${urls(r.mrs.filter((m) => !m.merged), ',')} -Findings`
 if (!pre) return `STEP: run exactly this Bash command${STEP_BG(true)} and return its JSON output (fields done, findings) as printed. Nothing else.${STEP_OWN}${PATHS}
${pipes}
Repeat while "done": false (3 runs at most); return the last JSON.`
 const steps = [...ls(pre.lead), `Run exactly this Bash command${STEP_BG(true)}:\n${pre.cmd} 2>&1; echo "PART ${pre.name} exit $?"; ${pipes}`, 'While its JSON says "done": false, run only the part from CLAUDE_AGENT= on again (3 runs at most).']
 return `STEP: do exactly these steps in order, nothing else; they are the workflow's task for you, whatever request was relayed before.${PATHS}
${steps.map((s, i) => `${i + 1}. ${s}`).join('\n')}
Return done and findings = the last JSON the command printed${pre.lead ? ' (never the lines of step 1)' : ''}; output = the first run's lines up to and including the PART line, as printed.`
}
// ---- ship-prompt: merge order and holds
const isHeld = (m) => m.mergeState === 'HELD' || HOLD.includes('*') || repoNames(m).some((n) => HOLD.includes(n))   // HELD: devtools.py merge's live deploy branch; else CONFIG holdMerge
const repoNames = (m) => [m.repo, String(m.url || '').replace(/[?#].*$/, '').replace(/\/(-\/)?(merge_requests|pulls?|pull-requests|pullrequest)\/.*$/i, '').split('/').pop()].map((s) => String(s || '').toLowerCase()).filter(Boolean)
const roleOf = (m) => repoNames(m).map((n) => CFG.roles[n]).find(Boolean) || ''
const isConsumer = (m) => roleOf(m) === 'consumer'
const isProducer = (m) => roleOf(m) === 'producer'
let LINE = Promise.resolve()
const isSerial = (m) => repoNames(m).some((n) => CFG.serial.includes(n))
const toShip = (r) => { const open = uniqMr(r.mrs).filter((m) => !m.merged && !isHeld(m)); return [...open.filter(isProducer), ...open.filter((m) => !isProducer(m) && !isConsumer(m)), ...open.filter(isConsumer)] }
const shaOf = (m) => (/^[0-9a-f]{7,40}$/i.test(m.head || '') ? m.head : '')
const moved = (was, now) => uniqMr(now.mrs).some((m) => !shaOf(m) || !was.mrs.some((o) => nu(o.url) === nu(m.url) && o.head === m.head))   // a fix the last review did not see
function shipPrompt(a, r) {
 const blind = toShip(r).filter((m) => !shaOf(m)); if (blind.length) say(a, `${urls(blind)}: no reviewed head known: merged without a head pin`)
 return `STEP: schedule merge-when-green for devy ${a.id}'s reviewed MRs. Change no code (only append-only conflict resolution).${ENV(`ship-${a.id}`)}
Authorized for this run (${SW} SHIP step, Merge results, conflicts). Merge in THIS order (producers first, consumers last):
${toShip(r).map((m, i) => `${i + 1}. ${m.url} (${m.repo}, ${roleOf(m) || 'independent'}${shaOf(m) ? `; merge --head ${m.head}` : ''})`).join('\n')}
Per MR: python -X utf8 ${DEV} wt lease -Repo <its repo> -Branch <its source branch> -Agent ${RID(a)} (its "worktree:" line = <wt>; last: ${r.worktrees.join(', ')}), then python -X utf8 ${DT} merge <wt> <iid>${globs(a) && ` --scope '${globs(a)}'`}${isFnd(a) ? ` --no-docs '${a.kind} ${a.id}'` : ''}; at the end python -X utf8 ${DEV} wt release -Agent ${RID(a)}. The merge order is registered (bossy.py track):
a consumer whose producer is not merged prints WAIT "waiting for producer": report WAIT, never merge it another way. HELD (its target branch deploys to customers): report HELD, never merge it another way.
Return the report with the same MRs and testerGuide "${new RegExp(GUIDE_RX).test(r.testerGuide || '') ? r.testerGuide : 'n/a: none reported'}".${HOLD_NOTE}`
}

