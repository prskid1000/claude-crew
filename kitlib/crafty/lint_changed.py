"""lint_changed.py: the repo's own linters, findings on changed lines only (reviewdog-style: old findings in a touched file never count).
Port of lint_changed.py.
Usage: python -X utf8 <kit>/kitlib/crafty/lint_changed.py < PostToolUse hook input (settings.json, Edit|Write|MultiEdit: the edited file vs HEAD)
       python -X utf8 <kit>/kitlib/crafty/lint_changed.py --dir <worktree> --base <ref> [file ... | --files -]   (precheck LINT: the branch since its merge-base; --files -: names on stdin, a line each)
Tools: eslint from the repo's node_modules (JSON, warnings count; no eslint.config.*: ESLINT_USE_FLAT_CONFIG=false; 40 files a call); hook only: prettier parse errors (exit 2; unformatted is the commit
hook's job); repos[].lint [{glob, run}] adds any other ({files}: quoted repo paths; output lines <path>:<line>[:col] <message>).
Skipped: the kit, a main checkout (linked worktrees only), steps.dev.precheck.LINT off, RAM under gate.keepFreeGB + 1 GB (the build gate's floor).
Exit codes: 0 clean or skipped (hook: always 0, findings go back as a block reason, LINT warn: as context; git + tools share one 55 s deadline) · 1 findings · 2 usage · 3 not run (RAM, a tool crashed)
· 4 no findings, but changed code files had no linter (LINT SKIPPED line).
Sections: L21-124 context · L127-151 changed · L154-316 tools · L319-408 main
"""
import json, os, re, shlex, subprocess, sys, time
import os.path as osp

import kit_config
sys.path.append(osp.dirname(osp.dirname(osp.abspath(__file__))))   # <kit>/skills
import _kit   # noqa: E402,F401  (its import hides every child's window)
from _kit.jsonio import read_json   # noqa: E402
from _kit.paths import glob_rx as _glob_rx, is_kit_tree, walk_up   # noqa: E402

# ---- context: the kit, its config, the worktree of a file
KIT = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))
CFG = kit_config.kit_config(KIT)
WIN = os.name == 'nt'
JS = re.compile(r'(?i)\.(js|jsx|ts|tsx|mjs|cjs|mts|cts|vue)$')
PRETTY = re.compile(r'(?i)\.(js|jsx|ts|tsx|mjs|cjs|vue|html|css|scss|less|json|ya?ml)$')
CODE = re.compile(r'(?i)\.(js|jsx|ts|tsx|mjs|cjs|mts|cts|vue|java|kt|kts|groovy|scala|py|go|rb|php|cs|swift|dart|rs|c|cc|cpp|h|hpp)$')
CHUNK = 40   # files per tool call: a longer command line fails on Windows (WinError 206)
HOOK_SEC = 55   # the hook's one deadline for git and every tool (settings.json hook timeout 60 s)
DEADLINE = None   # time.time() the hook must be done by; None: no deadline (--dir)
REST_SEC = 600   # param-ok: a tool that ran out of time, or a crash line already said, rests this long


def cap_sec(sec):
    """A call's timeout: sec, cut to what DEADLINE leaves (0: it ran out, the call is not run)."""
    return sec if DEADLINE is None else max(0.0, min(sec, DEADLINE - time.time()))


def chunks(xs):
    return [xs[i:i + CHUNK] for i in range(0, len(xs), CHUNK)]


def key(p):
    return (p.lower() if WIN else p).replace('\\', '/')


UNREAD = []   # the diff / ls-files / common-dir calls that failed: --dir never reads them as "nothing changed"


def git(d, args):
    """Run git -C d <args> cleanly and return stdout on exit 0, else ''."""
    code = -1
    try:
        t = cap_sec(60)   # param-ok: hang bound
        if t:
            r = subprocess.run(['git', '-C', d, '-c', 'core.quotepath=false', *args], capture_output=True, timeout=t)
            code = r.returncode
    except (OSError, subprocess.TimeoutExpired):
        pass
    if code:
        UNREAD.extend([args[0]] if args[0] in ('diff', 'ls-files') or '--git-common-dir' in args else [])
        return ''
    return r.stdout.decode('utf-8', 'replace')


def top_of(d):
    """{root, linked}: a worktree's .git file points into .../worktrees/<name> (a submodule's main checkout: .../modules/<name>)."""
    for x in walk_up(d):
        g = osp.join(x, '.git')
        if osp.exists(g):
            linked = False
            if osp.isfile(g):
                with open(g, encoding='utf-8', errors='replace') as h:
                    linked = bool(re.search(r'[\\/]worktrees[\\/]', h.read()))
            return {'root': x, 'linked': linked}
    return None


def _mem_gb():
    """(free, total) GB: psutil when installed, else the Windows API, else /proc/meminfo."""
    try:
        import psutil
        v = psutil.virtual_memory()
        return v.available / 2 ** 30, v.total / 2 ** 30
    except ImportError:
        pass
    if os.name == 'nt':
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong)] + [(n, ctypes.c_ulonglong) for n in (
                'ullTotalPhys', 'ullAvailPhys', 'ullTotalPageFile', 'ullAvailPageFile', 'ullTotalVirtual', 'ullAvailVirtual', 'ullAvailExtendedVirtual')]
        m = MS()
        m.dwLength = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.ullAvailPhys / 2 ** 30, m.ullTotalPhys / 2 ** 30
    with open('/proc/meminfo') as h:
        kv = {ln.split(':')[0]: int(ln.split()[1]) for ln in h if ':' in ln}
    return kv.get('MemAvailable', 0) / 2 ** 20, kv.get('MemTotal', 0) / 2 ** 20


def roomy():
    from _kit.gate import keep_free_gb   # lazy: kit and main-checkout edits never load it
    free, total = _mem_gb()
    return free >= keep_free_gb({'TotalGB': total}) + 1


def repo_row(root):
    """repos[] row of the worktree's main checkout (name, alias or checkout folder)."""
    rows = [r for r in CFG.get('repos') or [] if isinstance(r, dict) and r.get('lint')]
    if not rows:
        return None
    cd = osp.normpath(osp.join(root, git(root, ['rev-parse', '--git-common-dir']).strip() or '.git'))
    main = osp.basename(cd if re.search(r'[\\/]\.git[\\/]modules[\\/]', cd) else osp.dirname(cd)).lower()
    for r in rows:
        names = [r.get('name'), *(r.get('aliases') or []), r.get('checkout') and osp.basename(r['checkout'])]
        if main in [str(x).lower() for x in names if x]:
            return r
    return None


def glob_rx(g):
    """A repos[].lint glob: the brief-area matcher (_kit.paths: ** * ? {a,b})."""
    return re.compile(_glob_rx(g))


# ---- changed: line numbers each file adds or changes vs base, as the file is on disk ('all': a new untracked file)
def changed_lines(root, base, rels):
    """Return per-file set of changed line numbers vs base (or 'all' for untracked files)."""
    out, cur = {}, None
    diff = ''.join(git(root, ['diff', '-U0', '--no-color', '--no-ext-diff', '--src-prefix=a/', '--dst-prefix=b/', base, '--', *c]) for c in chunks(rels))
    for ln in diff.split('\n'):
        if ln.startswith('+++ '):
            cur = key(ln[6:].rstrip('\t')) if ln.startswith('+++ b/') else None
            if cur:
                out[cur] = set()
            continue
        h = re.match(r'^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@', ln)
        if h and cur:
            a = int(h.group(1))
            out[cur].update(range(a, a + (1 if h.group(2) is None else int(h.group(2)))))
    tracked = {key(x) for c in chunks(rels) for x in git(root, ['ls-files', '--', *c]).split('\n') if x}
    for f in rels:
        if key(f) not in tracked:
            out[key(f)] = 'all'
    return out


def on_changed(changed, rel, line):
    s = changed.get(key(rel))
    return s == 'all' or (isinstance(s, set) and line in s)


# ---- tools: each returns [{file (repo path), line, msg, always}] ('always': a parse error, wherever it is)
def pkg_bin(frm, root, pkg, name=None):
    """Walk upward from frm to root to locate node_modules/<pkg> binary entry and package cwd."""
    d = frm
    while True:
        j = read_json(osp.join(d, 'node_modules', pkg, 'package.json'))
        b = j and (j.get('bin') if isinstance(j.get('bin'), str) else (j.get('bin') or {}).get(name or pkg))
        if b:
            return {'bin': osp.join(d, 'node_modules', pkg, b), 'cwd': d}
        if key(d) == key(root) or osp.dirname(d) == d:
            return None
        d = osp.dirname(d)


def run(args, cwd, ms, env=None):
    """-> (status | None, stdout, stderr, error); env: extra variables over os.environ."""
    if not cap_sec(ms / 1000):
        return None, '', '', TimeoutError(f'not run: the hook deadline ({HOOK_SEC} s) ran out')
    try:
        r = subprocess.run(args, cwd=cwd, capture_output=True, timeout=cap_sec(ms / 1000), env={**os.environ, **env} if env else None)
        return r.returncode, r.stdout.decode('utf-8', 'replace'), r.stderr.decode('utf-8', 'replace'), None
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, '', '', e


def by_package(root, rels, pkg):
    """Files grouped by the package folder that holds the tool."""
    groups = {}
    for f in rels:
        t = pkg_bin(osp.dirname(osp.join(root, f)), root, pkg)
        if t:
            groups.setdefault(t['bin'], {**t, 'files': []})['files'].append(f)
    return list(groups.values())


def flat_cfg_dir(root, rel, dflt):
    """eslint 9 reads eslint.config.* from its cwd only: the file's package folder, not the folder of a shared root install."""
    d = osp.dirname(osp.join(root, rel))
    while True:
        if any(osp.exists(osp.join(d, f'eslint.config.{x}')) for x in ('js', 'mjs', 'cjs', 'ts')):
            return d
        if key(d) == key(root) or osp.dirname(d) == d:
            return dflt
        d = osp.dirname(d)


def eslint(root, rels, ms):
    """Run project eslint on changed JS/TS files per eslint.config.* directory and collect findings."""
    out, node = [], 'node'
    for pg in by_package(root, [f for f in rels if JS.search(f)], 'eslint'):
        cwds = {}
        for f in pg['files']:
            cwds.setdefault(flat_cfg_dir(root, f, pg['cwd']), []).append(f)
        for cwd, files, part in ((c, fs, p) for c, fs in cwds.items() for p in chunks(fs)):
            legacy = {'ESLINT_USE_FLAT_CONFIG': 'false'} if flat_cfg_dir(root, files[0], None) is None else None   # .eslintrc under eslint 9
            st, so, se, err = run([node, pg['bin'], '-f', 'json', *[osp.join(root, f) for f in part]], cwd, ms, legacy)
            try:
                rep = json.loads(so)
            except ValueError:
                first = str(se or err or '').strip().split('\n')[0]
                out.append({'file': part[0], 'line': 0, 'msg': f'eslint did not run (exit {st}): {first}', 'always': True, 'crash': True})
                continue
            for f in rep:
                for m in f.get('messages') or []:
                    if not m.get('ruleId') and not m.get('fatal') and re.search(r'(?i)ignore', str(m.get('message'))):
                        continue   # "File ignored": no finding
                    out.append({'file': osp.relpath(f['filePath'], root), 'line': m.get('line') or 0, 'always': bool(m.get('fatal')),
                                'msg': f"{'error' if m.get('severity') == 2 else 'warning'} {m.get('message')}{' (' + m['ruleId'] + ')' if m.get('ruleId') else ''}"})
    return out


def prettier(root, rels, ms):
    """Exit 2 = it could not parse the file; exit 1 (unformatted) is the commit hook's."""
    out = []
    for g in by_package(root, [f for f in rels if PRETTY.search(f)], 'prettier'):
        for f in g['files']:
            st, _so, se, _err = run(['node', g['bin'], '--check', osp.join(root, f)], g['cwd'], ms)
            if st == 2:
                line = next((x for x in se.split('\n') if re.search(r'(?i)error', x)), 'parse error')
                out.append({'file': f, 'line': 0, 'msg': f'prettier: {line}'.strip(), 'always': True})
    return out


LINE = re.compile(r'^\s*(?:\[\w+\]\s*)?((?:[A-Za-z]:)?[^:\s()][^:()]*?)(?::|\()(\d+)(?:[:,]\d+)?\)?:?\s*(.*)$')


def custom_files(rels, row):
    """[(lint row, its files)]: the repos[].lint rows with a run and the changed files their glob matches."""
    pairs = [(lt, [f for f in rels if glob_rx(lt.get('glob') or '**').match(f.replace('\\', '/'))]) for lt in (row or {}).get('lint') or [] if lt.get('run')]
    return [(lt, fs) for lt, fs in pairs if fs]


def custom(root, rels, row, ms):
    """repos[].lint: any linter whose output names <path>:<line>."""
    out = []
    for lt, files in ((lt, part) for lt, fs in custom_files(rels, row) for part in chunks(fs)):
        try:
            if not cap_sec(ms / 1000):
                raise TimeoutError(f'the hook deadline ({HOOK_SEC} s) ran out')
            quoted = [f'"{f}"' for f in files if '%' not in f] if WIN else [shlex.quote(f) for f in files]   # sh runs $(...) inside "..."; cmd expands %X% there
            if len(quoted) < len(files):
                out.append({'file': files[0], 'line': 0, 'msg': 'repos[].lint not run on a file with % in its name: rename it', 'always': True, 'crash': True})
            if not quoted:
                continue
            from _kit.proc import kill_tree, spawn_hidden   # no console window; a group of its own, ended whole
            p = spawn_hidden(str(lt['run']).replace('{files}', ' '.join(quoted)), cwd=root, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                so, se = p.communicate(timeout=cap_sec(ms / 1000))
            except subprocess.TimeoutExpired:
                # the shell's child holds the pipes: ending the shell alone waits for it
                kill_tree(p.pid)
                p.communicate()
                raise
        except (OSError, subprocess.TimeoutExpired) as e:
            out.append({'file': files[0], 'line': 0, 'msg': f"repos[].lint {lt['run'].split(' ')[0]} did not run: {e}", 'always': True, 'crash': True})
            continue
        for ln in (so.decode('utf-8', 'replace') + '\n' + se.decode('utf-8', 'replace')).split('\n'):
            m = LINE.match(ln.rstrip('\r'))
            if m and not re.fullmatch(r'(?i)https?', m.group(1)):
                out.append({'file': osp.relpath(osp.normpath(osp.join(root, m.group(1).strip())), root), 'line': int(m.group(2)), 'msg': m.group(3).strip()})
    return out


def unlinted(root, rels, row):
    """Changed code files no linter covers: no eslint above a JS file, no repos[].lint glob."""
    mine = {f for _lt, fs in custom_files(rels, row) for f in fs}
    return [f for f in rels if CODE.search(f) and f not in mine and not (JS.search(f) and pkg_bin(osp.dirname(osp.join(root, f)), root, 'eslint'))]


def lint(root, rels, base, hook):
    """Run eslint, prettier (in hook mode), and custom repos[].lint filtered to changed lines; hook: all within HOOK_SEC."""
    global DEADLINE
    DEADLINE = (DEADLINE or time.time() + HOOK_SEC) if hook else None
    if hook:
        ms = HOOK_SEC * 1000
    else:
        from _kit import params   # lazy: the hook path never loads it
        ms = params.num('check.lintToolSec') * 1000
    row, changed = repo_row(root), changed_lines(root, base, rels)
    found = []
    covers = {'eslint': any(JS.search(f) for f in rels), 'prettier': any(PRETTY.search(f) for f in rels), 'repos[].lint': bool(custom_files(rels, row))}
    for tool, call in (('eslint', lambda: eslint(root, rels, ms)), ('prettier', lambda: prettier(root, rels, ms) if hook else []),
                       ('repos[].lint', lambda: custom(root, rels, row, ms))):
        if hook and time.time() - resting(root, f'late {tool}') < REST_SEC:
            if covers[tool]:
                found.append({'file': rels[0], 'line': 0, 'msg': f'{tool} ran out of time and rests up to {REST_SEC // 60} min', 'always': True, 'crash': True})
            continue
        t0, got = time.time(), call()
        if hook and time.time() - t0 >= min(ms / 1000, HOOK_SEC) - 1:
            resting(root, f'late {tool}', time.time())
        found += got
    return [{**f, 'file': f['file'].replace('\\', '/')} for f in found if f.get('always') or on_changed(changed, f['file'], f['line'])]


def resting(root, what, now=0.0):
    """When (time.time()) `what` was last noted for this worktree, 0: never; now: note it."""
    from _kit.jsonio import write_atomic
    from _kit.paths import kit_path
    f = osp.join(kit_path('cache', create=True), 'lint-rest.json')
    rows, k = read_json(f) or {}, f'{key(root)}|{what}'
    if now:
        write_atomic(f, json.dumps({**{a: b for a, b in rows.items() if now - b < REST_SEC}, k: now}))
    return float(rows.get(k) or 0)


# ---- main: hook input on stdin, or --dir/--base
def main(argv):
    """CLI/PostToolUse hook entry point running line-scoped linters on edited or branched files."""
    def opt(k):
        return argv[argv.index(k) + 1] if k in argv and argv.index(k) + 1 < len(argv) else ''
    from _kit import steps
    key = 'steps.dev.precheck.LINT'
    mode, per_repo = steps.step(key), key in str((CFG.get('steps') or {}).get('byRepo') or '')
    if mode == 'off' and not per_repo:
        return 0

    def for_repo(root):
        if not per_repo:
            return mode
        from crafty.lib.process_gates import repo_step
        return repo_step(key, git(root, ['remote', 'get-url', 'origin']).strip())
    if opt('--dir'):
        d = osp.abspath(opt('--dir'))
        top = top_of(d)
        if not top or not opt('--base'):
            print('usage: lint_changed.py --dir <worktree> --base <ref> [file ...]', file=sys.stderr)
            return 2
        if not git(top['root'], ['rev-parse', '-q', '--verify', opt('--base') + '^{commit}']).strip():   # every finding would be off its changed lines
            print(f"LINT not run: --base {opt('--base')} is no commit here (git fetch)")
            return 3
        if for_repo(top['root']) == 'off':
            return 0
        i = 0
        while not roomy():
            if i >= 12:
                print('LINT not run: RAM under gate.keepFreeGB for 2 min')
                return 3
            time.sleep(10)   # param-ok: local poll step
            i += 1
        mb = git(top['root'], ['merge-base', opt('--base'), 'HEAD']).strip() or opt('--base')
        named = [a for i, a in enumerate(argv) if not a.startswith('--') and (i == 0 or argv[i - 1] not in ('--dir', '--base', '--files'))]
        if opt('--files') == '-':
            named += [x for x in sys.stdin.buffer.read().decode('utf-8').splitlines() if x.strip()]
        rels = named or [x for x in git(top['root'], ['diff', '--name-only', '--diff-filter=ACMR', mb]).split('\n') + git(top['root'], ['ls-files', '-o', '--exclude-standard']).split('\n') if x]
        found = lint(top['root'], rels, mb, False) if rels else []
        if UNREAD:
            print(f'LINT not run: git did not answer ({", ".join(sorted(set(UNREAD)))})')
            return 3
        for f in found:
            print(f"LINT {f['file']}:{f['line']} {f['msg']}")
        bare = unlinted(top['root'], rels, repo_row(top['root']))
        if bare:   # a silent pass hid a repo with no linter
            print(f"LINT SKIPPED {len(bare)} changed code file(s), no linter (eslint in node_modules, or repos[].lint: PMD, Semgrep, ...): "
                  + ', '.join(bare[:5]) + (' ...' if len(bare) > 5 else ''))
        return 3 if found and all(f.get('crash') for f in found) else 1 if found else 4 if bare else 0
    try:
        j = json.loads(sys.stdin.buffer.read().decode('utf-8') or '{}')
    except ValueError:
        return 0
    global DEADLINE
    DEADLINE = time.time() + HOOK_SEC   # the hook's one deadline: top_of's git counts too
    ti = j.get('tool_input') or {}
    fp = ti.get('file_path') or ti.get('notebook_path')
    if not re.fullmatch(r'Edit|Write|MultiEdit', str(j.get('tool_name') or '')) or not fp:
        return 0
    file = osp.normpath(osp.join(j.get('cwd') or os.getcwd(), fp))
    top = top_of(osp.dirname(file)) if osp.exists(file) else None
    if not top or not top['linked'] or is_kit_tree(top['root']) or (mode := for_repo(top['root'])) == 'off':
        return 0
    if not JS.search(file) and not PRETTY.search(file) and not any(isinstance(r, dict) and r.get('lint') for r in CFG.get('repos') or []) or not roomy():   # the RAM check last: 80 ms
        return 0
    found_all = lint(top['root'], [osp.relpath(file, top['root']).replace('\\', '/')], 'HEAD', True)
    found = [f for f in found_all if not f.get('crash')]
    crashed = [f['msg'] for f in found_all if f.get('crash')]
    for m in crashed:
        print(f"lint_changed: {m}", file=sys.stderr)   # a tool fault is no finding of the edit
    if not found and crashed and time.time() - resting(top['root'], 'said') >= REST_SEC:   # a hook that ends 0 shows no stderr: the file would read as clean
        resting(top['root'], 'said', time.time())
        print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PostToolUse', 'additionalContext': f'lint_changed: this edit, and any in the next {REST_SEC // 60} min with the same fault, was NOT linted: {crashed[0]}'[:600]}},
                         ensure_ascii=False, separators=(',', ':')))
    if found:
        lines = '\n'.join(f"{f['file']}:{f['line']} {f['msg']}" for f in found[:15])
        more = f'\n+ {len(found) - 15} more' if len(found) > 15 else ''
        text = f"lint_changed: {len(found)} finding(s) on the lines you changed (the repo's own linters; "
        if mode == 'warn':   # warn prints, never blocks
            out = {'hookSpecificOutput': {'hookEventName': 'PostToolUse', 'additionalContext': f'{text}precheck LINT warns):\n{lines}{more}'}}
        else:
            out = {'decision': 'block', 'reason': f'{text}fix them now, precheck LINT refuses them later):\n{lines}{more}'}
        print(json.dumps(out, ensure_ascii=False, separators=(',', ':')))
    return 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main(sys.argv[1:]))
