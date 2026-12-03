// lint_changed.mjs: the repo's own linters, findings on changed lines only (reviewdog-style: old findings in a touched file never count).
// Usage: node <kit>/skills/crafty/lint_changed.mjs < PostToolUse hook input (settings.json, Edit|Write|MultiEdit: the edited file vs HEAD)
//        node <kit>/skills/crafty/lint_changed.mjs --dir <worktree> --base <ref> [file ...]   (precheck LINT: the branch since its merge-base)
// Tools: eslint from the repo's node_modules (JSON, warnings count); hook only: prettier parse errors (exit 2; unformatted is the commit
// hook's job); repos[].lint [{glob, run}] adds any other ({files}: quoted repo paths; output lines <path>:<line>[:col] <message>).
// Skipped: the kit, a main checkout (linked worktrees only), steps.policy.precheck.LINT off, RAM under gate.keepFreeGB + 1 GB (the build gate's floor).
// Exit codes: 0 clean or skipped (hook: always 0, findings go back as a block reason) · 1 findings · 2 usage · 3 not run (RAM, a tool crashed).
// Sections: L16 context · L34 changed · L48 tools · L107 main
import { existsSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, relative, resolve, basename } from 'node:path'
import { fileURLToPath } from 'node:url'
import { freemem, totalmem } from 'node:os'
import { spawnSync } from 'node:child_process'
import { kitConfig } from './kit-config.mjs'

// ---- context: the kit, its config, the worktree of a file
const kit = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..'), cfg = kitConfig(kit)
const WIN = process.platform === 'win32', JS = /\.(js|jsx|ts|tsx|mjs|cjs|mts|cts|vue)$/i, PRETTY = /\.(js|jsx|ts|tsx|mjs|cjs|vue|html|css|scss|less|json|ya?ml)$/i
const readJson = (f) => { try { return JSON.parse(readFileSync(f, 'utf8')) } catch { return null } }
const key = (p) => (WIN ? p.toLowerCase() : p).replaceAll('\\', '/')
const git = (dir, args) => { const r = spawnSync('git', ['-C', dir, '-c', 'core.quotepath=false', ...args], { encoding: 'utf8', maxBuffer: 64 << 20, timeout: 60000 }); return r.status === 0 ? r.stdout : '' }
// linked: a worktree's .git file points into .../worktrees/<name> (a submodule's main checkout points into .../modules/<name>)
function topOf(d) { for (; ; d = dirname(d)) { const g = join(d, '.git'); if (existsSync(g)) return { root: d, linked: statSync(g).isFile() && /[\\/]worktrees[\\/]/.test(readFileSync(g, 'utf8')) }; if (dirname(d) === d) return null } }
const isKit = (root) => existsSync(join(root, 'skills', 'bossy', 'kitbag.py'))
const roomy = () => freemem() / 2 ** 30 >= (typeof cfg?.gate?.keepFreeGB === 'number' ? cfg.gate.keepFreeGB : Math.max(6, totalmem() / 2 ** 30 * 0.15)) + 1
function repoRow(root) {   // repos[] row of the worktree's main checkout (name, alias or checkout folder)
  const rows = (cfg.repos || []).filter((r) => r && r.lint); if (!rows.length) return null
  const cd = resolve(root, git(root, ['rev-parse', '--git-common-dir']).trim() || '.git')   // <checkout>/.git or <super>/.git/modules/<name>
  const main = basename(/[\\/]\.git[\\/]modules[\\/]/.test(cd) ? cd : dirname(cd)).toLowerCase()
  return rows.find((r) => [r.name, ...(r.aliases || []), r.checkout && basename(r.checkout)].filter(Boolean).map((x) => `${x}`.toLowerCase()).includes(main)) || null
}
const globRx = (g) => new RegExp('^' + g.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*\*\//g, '\u0000').replace(/\*\*/g, '.*').replace(/\*/g, '[^/]*').replace(/\?/g, '[^/]').replaceAll('\u0000', '(?:.*/)?') + '$')

// ---- changed: line numbers each file adds or changes vs base, as the file is on disk ('all': a new untracked file)
function changedLines(root, base, rels) {
  const out = new Map(); let cur = null
  for (const ln of git(root, ['diff', '-U0', '--no-color', '--no-ext-diff', '--src-prefix=a/', '--dst-prefix=b/', base, '--', ...rels]).split('\n')) {
    if (ln.startsWith('+++ ')) { cur = ln.startsWith('+++ b/') ? key(ln.slice(6)) : null; if (cur) out.set(cur, new Set()); continue }
    const h = /^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@/.exec(ln)
    if (h && cur) for (let i = +h[1]; i < +h[1] + (h[2] === undefined ? 1 : +h[2]); i++) out.get(cur).add(i)
  }
  const tracked = new Set(git(root, ['ls-files', '--', ...rels]).split('\n').filter(Boolean).map(key))
  for (const f of rels) if (!tracked.has(key(f))) out.set(key(f), 'all')
  return out
}
const onChanged = (changed, rel, line) => { const s = changed.get(key(rel)); return s === 'all' || (s instanceof Set && s.has(line)) }

// ---- tools: each returns [{file (repo path), line, msg, always}] ('always': a parse error, wherever it is)
function pkgBin(from, root, pkg, name) {
  for (let d = from; ; d = dirname(d)) {
    const j = readJson(join(d, 'node_modules', pkg, 'package.json')), b = j && (typeof j.bin === 'string' ? j.bin : j.bin?.[name || pkg])
    if (b) return { bin: join(d, 'node_modules', pkg, b), cwd: d }
    if (key(d) === key(root) || dirname(d) === d) return null
  }
}
const run = (exe, args, cwd, ms) => spawnSync(exe, args, { cwd, encoding: 'utf8', maxBuffer: 64 << 20, timeout: ms, shell: false, windowsHide: true })
function byPackage(root, rels, pkg) {   // files grouped by the package folder that holds the tool
  const groups = new Map()
  for (const f of rels) { const t = pkgBin(dirname(join(root, f)), root, pkg); if (t) { const g = groups.get(t.bin) || { ...t, files: [] }; g.files.push(f); groups.set(t.bin, g) } }
  return [...groups.values()]
}
function flatCfgDir(root, rel, dflt) {   // eslint 9 reads eslint.config.* from its cwd only: the file's package folder, not the folder of a shared root install
  for (let d = dirname(join(root, rel)); ; d = dirname(d)) {
    if (['js', 'mjs', 'cjs', 'ts'].some((x) => existsSync(join(d, `eslint.config.${x}`)))) return d
    if (key(d) === key(root) || dirname(d) === d) return dflt
  }
}
function eslint(root, rels, ms) {
  const out = []
  for (const pg of byPackage(root, rels.filter((f) => JS.test(f)), 'eslint')) {
    const cwds = new Map(); for (const f of pg.files) { const c = flatCfgDir(root, f, pg.cwd); cwds.set(c, [...(cwds.get(c) || []), f]) }
    for (const [cwd, files] of cwds) {
      const g = { ...pg, cwd, files }, r = run(process.execPath, [g.bin, '-f', 'json', ...g.files.map((f) => join(root, f))], g.cwd, ms)
      let rep; try { rep = JSON.parse(r.stdout) } catch { out.push({ file: g.files[0], line: 0, msg: `eslint did not run (exit ${r.status}): ${`${r.stderr || r.error || ''}`.trim().split('\n')[0]}`, always: true, crash: true }); continue }
      for (const f of rep) for (const m of f.messages || []) {
        if (!m.ruleId && !m.fatal && /ignore/i.test(m.message)) continue   // "File ignored": no finding
        out.push({ file: relative(root, f.filePath), line: m.line || 0, msg: `${m.severity === 2 ? 'error' : 'warning'} ${m.message}${m.ruleId ? ` (${m.ruleId})` : ''}`, always: !!m.fatal })
      }
    }
  }
  return out
}
function prettier(root, rels, ms) {   // exit 2 = it could not parse the file; exit 1 (unformatted) is the commit hook's
  const out = []
  for (const g of byPackage(root, rels.filter((f) => PRETTY.test(f)), 'prettier')) for (const f of g.files) {
    const r = run(process.execPath, [g.bin, '--check', join(root, f)], g.cwd, ms)
    if (r.status === 2) out.push({ file: f, line: 0, msg: `prettier: ${`${r.stderr}`.split('\n').find((x) => /error/i.test(x)) || 'parse error'}`.trim(), always: true })
  }
  return out
}
function custom(root, rels, row, ms) {   // repos[].lint: any linter whose output names <path>:<line>
  const out = [], LINE = /^\s*(?:\[\w+\]\s*)?((?:[A-Za-z]:)?[^:\s()][^:()]*?)(?::|\()(\d+)(?:[:,]\d+)?\)?:?\s*(.*)$/
  for (const l of row?.lint || []) {
    const files = rels.filter((f) => globRx(l.glob || '**').test(f.replaceAll('\\', '/'))); if (!files.length || !l.run) continue
    const r = spawnSync(`${l.run}`.replaceAll('{files}', files.map((f) => `"${f}"`).join(' ')), { cwd: root, shell: true, encoding: 'utf8', maxBuffer: 64 << 20, timeout: ms, windowsHide: true })
    if (r.error) { out.push({ file: files[0], line: 0, msg: `repos[].lint ${l.run.split(' ')[0]} did not run: ${r.error.message}`, always: true, crash: true }); continue }
    for (const ln of `${r.stdout}\n${r.stderr}`.split('\n')) { const m = LINE.exec(ln); if (m && !/^https?$/i.test(m[1])) out.push({ file: relative(root, resolve(root, m[1].trim())), line: +m[2], msg: m[3].trim() }) }
  }
  return out
}
function lint(root, rels, base, hook) {
  const ms = hook ? 25000 : 300000, row = repoRow(root), changed = changedLines(root, base, rels)
  const all = [...eslint(root, rels, ms), ...(hook ? prettier(root, rels, ms) : []), ...custom(root, rels, row, ms)]
  return all.filter((f) => f.always || onChanged(changed, f.file, f.line)).map((f) => ({ ...f, file: f.file.replaceAll('\\', '/') }))
}

// ---- main: hook input on stdin, or --dir/--base
const argv = process.argv.slice(2), opt = (k) => { const i = argv.indexOf(k); return i >= 0 ? argv[i + 1] : '' }
if (cfg.steps?.policy?.precheck?.LINT === 'off') process.exit(0)
if (opt('--dir')) {
  const dir = resolve(opt('--dir')), top = topOf(dir); if (!top || !opt('--base')) { console.error('usage: lint_changed.mjs --dir <worktree> --base <ref> [file ...]'); process.exit(2) }
  for (let i = 0; !roomy(); i++) { if (i >= 12) { console.log('LINT not run: RAM under gate.keepFreeGB for 2 min'); process.exit(3) }; Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 10000) }
  const mb = git(top.root, ['merge-base', opt('--base'), 'HEAD']).trim() || opt('--base'), named = argv.filter((a, i) => !a.startsWith('--') && !['--dir', '--base'].includes(argv[i - 1]))
  const rels = named.length ? named : [...git(top.root, ['diff', '--name-only', '--diff-filter=ACMR', mb]).split('\n'), ...git(top.root, ['ls-files', '-o', '--exclude-standard']).split('\n')].filter(Boolean)
  const found = rels.length ? lint(top.root, rels, mb, false) : []
  for (const f of found) console.log(`LINT ${f.file}:${f.line} ${f.msg}`)
  process.exit(found.some((f) => f.crash) && found.every((f) => f.crash) ? 3 : found.length ? 1 : 0)
}
let j = {}; try { j = JSON.parse(readFileSync(0, 'utf8') || '{}') } catch { process.exit(0) }
const fp = j.tool_input?.file_path || j.tool_input?.notebook_path
if (!/^(Edit|Write|MultiEdit)$/.test(j.tool_name || '') || !fp) process.exit(0)
const file = resolve(j.cwd || process.cwd(), fp), top = existsSync(file) ? topOf(dirname(file)) : null
if (!top || !top.linked || isKit(top.root) || !roomy()) process.exit(0)
if (!JS.test(file) && !PRETTY.test(file) && !(cfg.repos || []).some((r) => r && r.lint)) process.exit(0)
const all = lint(top.root, [relative(top.root, file).replaceAll('\\', '/')], 'HEAD', true), found = all.filter((f) => !f.crash)
for (const f of all.filter((x) => x.crash)) console.error(`lint_changed: ${f.msg}`)   // a tool fault is no finding of the edit
if (found.length) {
  const lines = found.slice(0, 15).map((f) => `${f.file}:${f.line} ${f.msg}`)
  console.log(JSON.stringify({ decision: 'block', reason: `lint_changed: ${found.length} finding(s) on the lines you changed (the repo's own linters; fix them now, precheck LINT refuses them later):\n${lines.join('\n')}${found.length > 15 ? `\n+ ${found.length - 15} more` : ''}` }))
}
process.exit(0)
