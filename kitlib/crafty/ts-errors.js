// ts-errors.js: the type errors a TypeScript project had at a commit, read from git over the working tree (no second checkout).
// Usage: node ts-errors.js <typescript folder> <tsconfig> <commit> [ignoreDeprecations]   (run in the project folder)
// Inputs: the tree's files; each file that differs from <commit> is read from git, one <commit> does not have is absent.
// Outputs: tsc's lines (path(line,col): error TSn: text), then `TS-ERRORS <n>`. Exit codes: 0 listed · 1 could not run (no TS-ERRORS line)
const { execFileSync } = require('child_process'), path = require('path')
const [tsDir, config, base, ignore] = process.argv.slice(2), ts = require(path.resolve(tsDir)), cwd = process.cwd()
const git = (...a) => execFileSync('git', ['-c', 'core.quotePath=false', ...a], { cwd, encoding: 'utf8', maxBuffer: 1 << 28, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true })
const key = (p) => { const f = path.resolve(p).replace(/\\/g, '/'); return ts.sys.useCaseSensitiveFileNames ? f : f.toLowerCase() }
const top = git('rev-parse', '--show-toplevel').trim(), gone = new Set(), old = new Map(), dirs = new Set()   // old: file -> its text at the commit (read on demand)
const rows = git('diff', '--name-status', '--no-renames', '-z', base).split('\0')
for (let i = 0; i + 1 < rows.length; i += 2) {
  const full = path.join(top, rows[i + 1])
  if (rows[i] === 'A') gone.add(key(full))
  else {
    old.set(key(full), { rel: rows[i + 1], full })
    for (let d = path.dirname(full); d.length > top.length; d = path.dirname(d)) dirs.add(key(d))
  }
}
for (const f of git('ls-files', '--others', '--exclude-standard', '--full-name', '-z', '--', top).split('\0')) if (f) gone.add(key(path.join(top, f)))
const text = (o) => (o.text === undefined ? (o.text = git('show', `${base}:${o.rel}`)) : o.text)
const over = (sys) => ({
  fileExists: (p) => { const k = key(p); return old.has(k) || (!gone.has(k) && sys.fileExists(p)) },
  readFile: (p, enc) => { const k = key(p); return old.has(k) ? text(old.get(k)) : gone.has(k) ? undefined : sys.readFile(p, enc) },
  directoryExists: (p) => dirs.has(key(p)) || sys.directoryExists(p),
})
const sys = { ...ts.sys, ...over(ts.sys) }, back = [...old.values()].filter((o) => !ts.sys.fileExists(o.full)).map((o) => o.full.replace(/\\/g, '/'))
// a deleted file is back in its folder's listing, an added one is out
sys.readDirectory = (root, ext, exclude, include, depth) => [...ts.sys.readDirectory(root, ext, exclude, include, depth).filter((p) => !gone.has(key(p))),
  ...(back.length ? ts.matchFiles(root, ext, exclude, include, ts.sys.useCaseSensitiveFileNames, cwd, depth, (d) => ({ files: back.filter((f) => key(path.dirname(f)) === key(d)).map((f) => path.basename(f)),
    directories: [...new Set(back.map((f) => path.relative(d, f).replace(/\\/g, '/')).filter((r) => !r.startsWith('..') && !path.isAbsolute(r) && r.includes('/')).map((r) => r.split('/')[0]))] }), (p) => p) : [])]
const parsed = ts.getParsedCommandLineOfConfigFile(path.resolve(config), { noEmit: true, ...(ignore ? { ignoreDeprecations: ignore } : {}) }, { ...sys, getCurrentDirectory: () => cwd, onUnRecoverableConfigFileDiagnostic: (d) => { throw new Error(ts.flattenDiagnosticMessageText(d.messageText, '\n')) } })
const host = ts.createCompilerHost(parsed.options), base0 = { fileExists: host.fileExists, readFile: host.readFile, directoryExists: host.directoryExists }
Object.assign(host, over(base0))
const program = ts.createProgram({ rootNames: parsed.fileNames, options: parsed.options, projectReferences: parsed.projectReferences, host })
const found = ts.sortAndDeduplicateDiagnostics([...parsed.errors, ...ts.getPreEmitDiagnostics(program)]).filter((d) => d.category === ts.DiagnosticCategory.Error)
process.stdout.write(ts.formatDiagnostics(found, { getCurrentDirectory: () => cwd, getCanonicalFileName: (f) => f, getNewLine: () => '\n' }) + `TS-ERRORS ${found.length}\n`)
