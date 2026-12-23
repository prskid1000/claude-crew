import { readFileSync } from 'node:fs'
import { join } from 'node:path'

const kit = (process.argv[2] || '.claude').replace(/[\\/]+$/, '')
const shown = (process.argv[4] || kit).replace(/[\\/]+$/, '')   // the kit path prompts carry: the live clone's, so a worktree measures what runs
const MR = (repo, n) => ({ url: `https://git.example.com/acme/${repo}/-/merge_requests/${n}`, repo, merged: false })
const report = (id) => ({ mrs: [MR('api', id === 'X2' ? 2 : 1)], worktrees: [`${id.toLowerCase()}-api`], done: ['A1'], deferred: [], needsLiveCheck: ['open the form and save'], seed: [], foreignHooks: [], summary: 'implemented, checks green', needsDecision: [], localTest: { status: 'PASS', env: 'shop r1', rounds: 1, failing: [], goalsDoc: 'goals.md' }, testerGuide: 'doc',
 changedLines: id === 'X2' ? 12 : 30, changedFiles: id === 'X2' ? ['src/auth/LoginService.java'] : ['web/src/order-form.ts'] })

function mock(label) {
 const [kind, rest = ''] = label.split(':'); const id = rest.split('@')[0]
 switch (kind) {
  case 'build': case 'fix': case 'ship': return report(id)
  case 'review': return { findings: id === 'X2' ? [{ mr: MR('api', 2).url, file: 'src/Order.java', line: 10, severity: 'blocking', problem: 'null check missing', fix: 'add it' }] : [] }
  case 'ci': return { done: true, findings: [], output: 'no lease held\nPART release exit 0' }
  case 'learn': return { signals: 1, lessonsChanged: [] }
  case 'test': case 'retest': return { code: id, checks: [
   { id: 'T1', subtask_id: 't1', screen: 'Orders', result: 'PASS', what_was_done: 'saved', observed: 'saved', evidence: [`${id}-T1_01_saved.jpeg`] },
   { id: 'T2', subtask_id: 't1', screen: 'Orders', result: 'PASS_WITH_NOTE', what_was_done: 'opened', observed: 'label differs', evidence: [] },
   { id: 'T3', subtask_id: 't1', screen: 'Orders', result: 'FAIL', what_was_done: 'cancelled', observed: 'PUT /api/orders -> 500', evidence: [] }],
   findings: ['seed data was old'], setup_changes: [], data_created: [] }
  case 'audit': return { reclassify: [{ id: 'T2', defect: false, reason: 'cosmetic' }], newDefects: [] }
  case 'verify': return { verdicts: [{ id: 'T3', outcome: 'confirmed', observed: '500 again', evidence: [] }] }
  case 'close': case 'hold': case 'add-followups': return { ok: true, output: 'published' }
  case 'prepare': return { ok: true, output: 'RUN ' + JSON.stringify({ ...SAMPLE['testy'], left: [{ id: 't3', reason: 'not live' }] }) }
  case 'load-run': return { ok: true, output: 'RUN ' + JSON.stringify(SAMPLE['testy']) }
  case 'prep': case 'prep-retry': return { ok: true, record: 'ok', prep: JSON.stringify({ work: 3, groups: 1, sec: 20, steps: ['signals'], digest: '/ws/.claude/<runtime>/logs/retros/digest.md', at: '2026-01-01T00:00:00', minutes: 30 }), route: mock('route').output }
  case 'analyse': return { proposals: [{ file: `${shown}/skills/crafty/LESSONS.md`, change: 'add-lesson', text: 'x', evidence: '2 signals', occurrences: 2, confidence: 'high' }] }
  case 'route': return { ok: true, output: JSON.stringify({ digest: '/ws/.claude/<runtime>/logs/retros/digest-kit.md', kit: 3, areas: [{ area: 'bossy', digest: '/ws/.claude/<runtime>/logs/retros/digest-bossy.md', n: 2 }], judges: 2, booked: 4, pending: 1, dropped: 0, faults: 0, ask: '' }) }
  case 'judge': case 'land': return { applied: ['x'], proposedForApproval: ['fix y [g-00000001]'], rejected: [], report: 'r.md' }
  case 'record-args': case 'record-args-retry': case 'record-args-verify': {   // launch -Self's lines + their SUM (FNV-1a, as the workflows check it)
   const ln = 'BUDGET {"cap":0,"estimate":0,"stopAt":0.8}\nCONFIG {"roles":{"api":"producer","app":"consumer"},"qaLanes":{"web":{"kind":"web","parallel":5,"followUp":"app"},"api":{"kind":"api","parallel":5,"followUp":"app"},"app":{"kind":"app","devices":"android"}},"results":' + (process.argv[3] || '[]') + '}'   // results: pokey RESULTS, as launch.workflow_config (testy refuses a CONFIG without them)
   let h = 0x811c9dc5; for (let i = 0; i < ln.length; i++) { h ^= ln.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0 }
   return { ok: true, output: `RECORDED\n${ln}\nSUM ${h.toString(16).padStart(8, '0')}` } }
  default: return 'ok'
 }
}

const SAMPLE = {
 'buildy': { brief: '/ws/.claude/<runtime>/work/briefs/wave-brief.md', kitDir: shown, mandate: ['Fix the order form bugs from the QA run and ship them.'],
  agents: [{ id: 'X1', items: 'A1, A2', area: 'order form' }, { id: 'X2', items: 'A3', area: 'order list', complex: true }] },
 'testy': { runDir: '/ws/.claude/<runtime>/work/qa-runs/2026-01-01-sample', kitDir: shown, title: 'Sample epic', target: 'my-staging', tester: 'QA',
  mandate: ['Test the deployed epic tasks and close them.'], context: 'Use tenant acme.', tracker: { list: 'L1', parent: 'P1' },
  lanes: [{ n: 1, name: 'lane-01', serial: 'emulator-5556', user: 'qa-user-1' }],
  items: [{ code: 'W1', title: 'Order form', guideFile: '/ws/guides/W1.md', lane: 'web', subtasks: [{ id: 't1', name: 'Order form', mrs: 'api!1' }] },
   { code: 'P1', title: 'Order app', guideFile: '/ws/guides/P1.md', lane: 'app', subtasks: [{ id: 't2', name: 'Order app', mrs: 'app!3' }] }] },
 'learny': { kitDir: shown },
 'testy#select': { select: { statuses: ['promoted', 'inTest'] }, target: 'local', kitDir: shown, mandate: ['Test everything promoted or in test on local.'] },
}

const calls = []
for (const wf of Object.keys(SAMPLE)) {
 const src = readFileSync(join(kit, 'workflows', `${wf.split('#')[0]}.js`), 'utf8').replace(/^export const meta/m, 'const meta')
 const body = new Function('args', 'agent', 'pipeline', 'parallel', 'log', 'phase', `return (async () => {\n${src}\n})()`)
 const agent = async (prompt, opts = {}) => {
  calls.push({ wf, label: opts.label || '?', agentType: opts.agentType || '', model: opts.model || '', effort: opts.effort || '', bytes: Buffer.byteLength(prompt, 'utf8') })
  return mock(opts.label || '')
 }
 const pipeline = async (items, ...stages) => Promise.all(items.map(async (it) => { let r = it; for (const [i, s] of stages.entries()) r = i === 0 ? await s(it) : await s(r, it); return r }))
 const parallel = async (fns) => Promise.all(fns.map((f) => f()))
 await body(JSON.parse(JSON.stringify(SAMPLE[wf])), agent, pipeline, parallel, () => {}, () => {})
}
console.log(JSON.stringify({ calls }))
