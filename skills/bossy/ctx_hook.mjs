// ctx_hook.mjs: the PostToolUse hook (settings.json, Claude Code): the context self-check of every agent, workflow agent and the
// coordinator (owner 2026-11-23). At budget.reviewAt x budget.window tokens, then every budget.reviewEvery, it adds one CONTEXT-CHECK
// line to the agent's context; the agent decides continue or a fresh agent and records it (bossy.ps1 board check -Decision). Same
// record and line as usage.ps1 Get-KitCtxCheckLine (board beat asks it too). Node, not pwsh: it runs after every
// tool call (~50 ms). Also the event queue: a joined agent's unread board msgs (inboxLines) and, while a pause covers it, the KIT PAUSE line (pauseLine). Usage: node <kit>/skills/bossy/ctx_hook.mjs < hook input. Exit codes: 0 always (a check never blocks a call).
// Sections: L11 context · L38 events · L79 main
import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync, openSync, readSync, fstatSync, closeSync, statSync, unlinkSync } from 'node:fs'
import { basename, dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

// ---- context: helpers, a transcript and its last call's context
const here = dirname(fileURLToPath(import.meta.url)), kit = resolve(here, '..', '..')
const json = (f) => { try { return JSON.parse(readFileSync(f, 'utf8')) } catch { return null } }
const at = (o, path) => path.split('.').reduce((v, k) => (v && typeof v === 'object' ? v[k] : undefined), o)

// a subagent's own transcript (hook input names the session's): <session>/subagents[/workflows/<wf>]/agent-<id>.jsonl
function transcriptOf(j) {
  const tp = `${j.transcript_path || ''}`; if (!tp || !j.agent_id) return tp
  const sub = join(tp.replace(/\.jsonl$/i, ''), 'subagents'), name = `agent-${j.agent_id}.jsonl`
  if (existsSync(join(sub, name))) return join(sub, name)
  try { for (const w of readdirSync(join(sub, 'workflows'))) { const f = join(sub, 'workflows', w, name); if (existsSync(f)) return f } } catch { }
  return ''   // never the parent's context for a subagent
}
// the last model call's context (input + cache write + cache read + output), from the transcript's tail
function contextOf(file) {
  const fd = openSync(file, 'r'); let txt = ''
  try { const n = Math.min(fstatSync(fd).size, 512 * 1024), b = Buffer.alloc(n); readSync(fd, b, 0, n, fstatSync(fd).size - n); txt = b.toString('utf8') } finally { closeSync(fd) }
  const ls = txt.split('\n')
  for (let i = ls.length - 1; i >= 0; i--) {
    if (!ls[i].includes('"usage"')) continue
    let o; try { o = JSON.parse(ls[i]) } catch { continue }
    const u = o && o.message && o.message.usage; if (!u) continue
    return (u.input_tokens || 0) + (u.cache_creation_input_tokens || 0) + (u.cache_read_input_tokens || 0) + (u.output_tokens || 0)
  }
  return 0
}

// ---- events: the board row, its unread msgs, the KIT PAUSE line
// board inbox push (event queue): the unread board msgs of this transcript's agent (the live row of the SESSION line board join
// printed into its first 512 KB), added to its context after the tool call. Keys go to inbox/<agent>.pushed: Read-KitInboxNew (the
// per-command print) marks those read without printing them again. A parallel hook or no live row: nothing (the print still works).
function rowOf(tf, board) {
  const fd = openSync(tf, 'r'); let head = '', row = null
  try { const b = Buffer.alloc(Math.min(fstatSync(fd).size, 512 * 1024)); readSync(fd, b, 0, b.length, 0); head = b.toString('utf8') } finally { closeSync(fd) }
  const joinLine = /SESSION ([\w.-]+) {3}\(pass -Session \1 to beat/g
  for (const m of head.matchAll(joinLine)) { const r = json(join(board, `${m[1]}.json`)); if (r && r.agent && r.status !== 'left' && (!r.transcript || resolve(r.transcript).toLowerCase() === resolve(tf).toLowerCase())) row = r }   // a row bound to another transcript: a quoted line
  return row
}
// KIT PAUSE (AGENTS.md "Pause"): every tool call of a live row an open pause covers (lib.ps1 Test-KitPauseCovers), from the pause
// record's own line; a resumed pause says nothing (its old inbox msg is never pushed again)
function pauseLine(row, dir) {
  let ps = []; try { ps = readdirSync(dir).filter((f) => f.endsWith('.json')).map((f) => json(join(dir, f))).filter((p) => p && p.state !== 'resumed') } catch { }
  const run = `${row.run || ''}`, kr = /^(kitty|tidy|kit)-/.test(run)
  const covers = (p) => !(p.released || []).includes(run) && ((p.agents || []).some((a) => a && a.agent === row.agent && (!a.run || a.run === run)) ||
    (p.run === '*' ? !(p.kind === 'product' && kr) && !(p.kind === 'kit' && !kr) : !!run && p.run === run))
  const p = ps.filter(covers).sort((a, b) => Date.parse(a.at) - Date.parse(b.at)).pop()
  if (!p) return ''
  const line = p.line || `KIT PAUSE from the coordinator (bossy.ps1 pause: ${p.reason || 'pause'}): now: checkpoint, wt commit (WIP, no push), release your leases, then board leave -Session {session} -Status paused`   // a record from before the line field
  return `${line}`.split('{session}').join(row.session)
}
function inboxLines(row, board) {
  const name = `${row.agent}`.toLowerCase().replace(/[^\w.-]/g, '_'), f = join(board, 'inbox', `${name}.jsonl`), pf = join(board, 'inbox', `${name}.pushed`)
  if (!existsSync(f)) return []
  const key = (m) => { let h = 0x811c9dc5; for (const c of `${m.text}`.split('')) h = Math.imul(h ^ c.charCodeAt(0), 0x01000193) >>> 0; return `${Date.parse(m.at)}|${m.from}|${h.toString(16).padStart(8, '0')}` }   // = Read-KitInboxNew $key
  const unread = readFileSync(f, 'utf8').split('\n').map((l) => { try { return JSON.parse(l) } catch { return null } }).filter((m) => m && !m.read && !Number.isNaN(Date.parse(m.at)))
  if (!unread.length) return []
  const lock = `${pf}.lock`
  try { if (Date.now() - statSync(lock).mtimeMs > 10000) unlinkSync(lock) } catch { }
  try { writeFileSync(lock, '', { flag: 'wx' }) } catch { return [] }
  try {
    const seen = existsSync(pf) ? readFileSync(pf, 'utf8').split(/\r?\n/) : [], fresh = unread.filter((m) => !seen.includes(key(m)))
    if (!fresh.length) return []
    appendFileSync(pf, fresh.map((m) => `${key(m)}\n`).join(''))
    const hm = (t) => { const d = new Date(t); return `${`${d.getHours()}`.padStart(2, '0')}:${`${d.getMinutes()}`.padStart(2, '0')}` }
    return fresh.filter((m) => m.kind !== 'pause').map((m) => `MESSAGE for ${row.agent} (board inbox; follow it; a rule holds for the rest of your run): ${hm(m.at)} from ${m.from}${m.kind && m.kind !== 'note' ? ` [${m.kind}]` : ''}: ${m.text}${m.ref ? ` (ref ${m.ref})` : ''}`)
  } finally { try { unlinkSync(lock) } catch { } }
}

// ---- main: inbox lines, the KIT PAUSE line, then the context check
const out = []
const emit = () => { if (out.length) process.stdout.write(JSON.stringify({ hookSpecificOutput: { hookEventName: 'PostToolUse', additionalContext: out.join('\n') } })); process.exit(0) }
try {
  const j = JSON.parse(readFileSync(0, 'utf8')), tf = transcriptOf(j); if (!tf || !existsSync(tf)) process.exit(0)
  const ex = json(join(kit, 'skills/crafty/kit.example.json')) || {}, loc = json(join(kit, 'skills/crafty/kit.local.json')) || {}
  const rtv = process.env.CLAUDE_RUNTIME || ex._paths.runtimeDir   // lib.ps1 Get-KitRuntime: kit-relative; '<kit name>/..' workspace-relative
  const rt = resolve(rtv.split(/[\\/]/)[0] === basename(kit) ? dirname(kit) : kit, rtv)
  try { const board = join(rt, ex._paths.runtime.board), row = rowOf(tf, board)
    if (row) { out.push(...inboxLines(row, board)); const pl = pauseLine(row, join(kit, ex._paths.stateDir, ex._paths.durable.pauses)); if (pl) out.push(pl) } } catch { }
  const ctx = contextOf(tf); if (!ctx) emit()
  const reg = (json(join(here, 'params.registry.json')) || {}).params || {}
  const param = (k) => { const v = at(loc, k); if (typeof v === 'number') return v; const m = /default=([\d.]+)/.exec(reg[k] || ''); return m ? Number(m[1]) : 0 }
  const win = Number(at(loc, 'budget.window') || at(ex, 'budget.window') || 0), first = Math.round(param('budget.reviewAt') * win), every = param('budget.reviewEvery')
  if (first <= 0 || every <= 0 || ctx < first) emit()
  const th = first + every * Math.floor((ctx - first) / every), key = basename(tf).replace(/\.jsonl?$/i, '')
  const cache = join(rt, ex._paths.runtime.cache, 'ctx-checks'), cf = join(cache, `${key.replace(/[^\w.-]/g, '_')}.json`)
  mkdirSync(cache, { recursive: true }); const lock = `${cf}.lock`
  try { if (Date.now() - statSync(lock).mtimeMs > 10000) unlinkSync(lock) } catch { }   // a crashed hook's lock
  try { writeFileSync(lock, '', { flag: 'wx' }) } catch { emit() }   // parallel tool calls: one hook asks
  let ask = false
  try { const rec = json(cf) || {}; if (Number(rec.asked || 0) < th) { ask = true; writeFileSync(cf, JSON.stringify(Object.assign(rec, { transcript: tf, asked: th, askedAt: new Date().toISOString() }))) } } finally { try { unlinkSync(lock) } catch { } }
  if (!ask) emit()
  const orch = join(here, 'bossy.ps1').replace(/\\/g, '/')
  const line = `CONTEXT-CHECK: context ${Math.round(ctx / 1000)}k (self-check at ${Math.round(th / 1000)}k, next at ${Math.round((th + every) / 1000)}k): decide now: continue when the rest of this phase fits (reads in ranges, no new phase), else hand off at the phase end (crafty.ps1 checkpoint -Brief, board leave -Handoff, a fresh agent); record it: & '${orch}' board check -Decision continue|handoff -Reason '<why>' -Ctx ${key}`
  out.push(line)
} catch { }
emit()
