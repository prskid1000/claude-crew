"""Test helpers shared by every test file (fixtures: conftest.py): kitfn (a kit function by module + name), JSON + git + import-path
helpers, file trees (write_tree, rm_tree), the node harnesses (run_workflow, node_js), the GitLab-path host shim, _patch_all (a name patched in every module that imported it). A helper two test files need lives here, never as a per-file copy.
Usage: `from helpers import kitfn, set_json, save_git_repo` in a kitlib/tests/<folder>/test_*.py (pytest.ini puts kitlib/tests on the path).
Exit codes: none (functions only)."""
import contextlib, datetime, json, os, re, subprocess, sys, time
import os.path as osp
import urllib.parse


def kitfn(module, name):
    """A kit function by module + name (lint reads the pair: a test naming a missing function is flagged); missing = the test fails."""
    import importlib
    return getattr(importlib.import_module(module), name)


def kit_import_path(*parts):
    """kitlib/<parts> first on sys.path (a script folder: kitlib/bossy for kitbag_*.py, kitlib/crafty for guard_server.py); kitlib itself is on
    it already (pytest.ini pythonpath)."""
    import importlib, sys
    from conftest import SRC
    p = osp.join(SRC, 'kitlib', *parts)
    for mod in (parts[0], parts[0] + '.lib'):   # the package first: kitlib/crafty on the path would make `crafty` its crafty.py
        if osp.isdir(osp.join(SRC, 'kitlib', *mod.split('.'))):
            importlib.import_module(mod)
    if sys.path[:1] != [p]:
        sys.path.insert(0, p)
    return p


NEVER = 'never here: '   # starts the reason of a skip this machine never lifts (another OS, a missing tool)


OFFLINE = 'not reachable now: '   # starts the reason of a live test whose service gave no answer: pending, never a failed area; no pass either


def runs_again(why):
    """Whether a skipped test may run next time (a login that is gone for now, an unknown reason): its area is not green."""
    return NEVER not in why and OFFLINE not in why


def named_in_kit(name, kit):
    """Whether a kit script holds <name> as a whole word: a folder a test made has its name in the code, a new file's too (git unreadable: yes; a name built at run time is not seen)."""
    return subprocess.run(['git', '-C', kit, 'grep', '--untracked', '-qFw', '-e', name, '--', 'kitlib', 'workflows', 'skills'], capture_output=True).returncode != 1


def file_key(path):
    """'<folder>/test_<name>.py' of a node id or a repo path."""
    return '/'.join(path.replace('\\', '/').split('::')[0].split('/')[-2:])


def stalled(env, t0):
    """A run of which no test finished for KIT_TESTS_STALL_MIN (20) minutes is hung: TimeoutError (DonePlugin touches the done file)."""
    done, stall = (env or {}).get('KIT_TESTS_DONE'), float(os.environ.get('KIT_TESTS_STALL_MIN') or 20) * 60
    if done and time.time() - max(t0, osp.getmtime(done) if osp.exists(done) else t0) > stall:
        raise TimeoutError(f'no test finished for {stall / 60:g} min: killed (hung); a slower test: KIT_TESTS_STALL_MIN')


class DonePlugin:
    """The pytest main process's hooks (conftest.py pytest_configure): a line in file for each test file whose every collected test
    ended without a failure, and "!<test file>" at a file's first failure."""

    def __init__(self, file):
        self.file, self.left, self.bad = file, {}, set()

    def expect(self, ids):
        if not self.left:   # each xdist worker reports the same list
            for i in ids:
                self.left.setdefault(file_key(i), set()).add(i)

    def pytest_collection_finish(self, session):
        self.expect([i.nodeid for i in session.items])

    def pytest_xdist_node_collection_finished(self, node, ids):
        self.expect(ids)

    def pytest_runtest_logreport(self, report):
        f = file_key(report.nodeid)
        again = getattr(report, 'skipped', False) and runs_again(f"{getattr(report, 'wasxfail', '')} {report.longrepr}")
        if (report.failed or again) and f not in self.bad:   # any phase, a crashed worker's test too
            self.bad.add(f)
            self.write('!' + f)
        if report.when == 'teardown':   # the run's sign of life: kit_tests.run_pytest kills a run with none for long
            with contextlib.suppress(OSError):
                open(self.file, 'a', encoding='utf-8').close()
                os.utime(self.file)
        if report.when == 'teardown' and f in self.left:
            self.left[f].discard(report.nodeid)
            if not self.left[f] and f not in self.bad:
                del self.left[f]
                self.write(f)

    def write(self, line):
        with contextlib.suppress(OSError), open(self.file, 'a', encoding='utf-8') as fh:
            fh.write(line + '\n')


def real_smokes(files, py_root=osp.dirname(osp.abspath(__file__)), skip=(), own=None):
    """The `smoke` tests (@pytest.mark.smoke, a module pytestmark) of each marker folder a picked file sits in, outside the picked files and skip
    (a reused area's: green on this tree): a change to an area's code runs its wiring smoke too (owner 2026-12-04) -> {area: [node id]}.
    own: the picked files that run as areas (default: all)."""
    import ast
    out, slow = {}, bool(os.environ.get('KIT_TESTS_SLOW'))
    for m in sorted({f.split('/')[2] for f in files if f.count('/') >= 3}):
        d = osp.join(py_root, m)
        for f in sorted(os.listdir(d)) if osp.isdir(d) else []:
            rel = f'kitlib/tests/{m}/{f}'
            if not (f.startswith('test_') and f.endswith('.py')) or rel in (files if own is None else own) or rel in skip:
                continue
            with open(osp.join(d, f), encoding='utf-8') as fh:
                tree = ast.parse(fh.read())
            whole = any(isinstance(n, ast.Assign) and any(getattr(t, 'id', '') == 'pytestmark' for t in n.targets) and 'mark.smoke' in ast.unparse(n.value)
                        for n in tree.body)
            ids = [rel] if whole else [f'{rel}::{n.name}' for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith('test_')
                                       and any('mark.smoke' in ast.unparse(dec) for dec in n.decorator_list)
                                       and (slow or not any('mark.slow' in ast.unparse(dec) for dec in n.decorator_list))]   # a deselected slow smoke has no result: it read as red
            if ids:
                out.setdefault(f[5:-3].replace('_', '-'), []).extend(ids)
    return out


def smoke_areas(ids, areas, have):
    """The picked areas sharing a marker folder with the smoke node ids (a red smoke fails them)."""
    folders = {i.split('/')[2] for i in ids}
    return [p for p in areas if any(f.split('/')[2] in folders for f in have.get(p, []))]


def last_on(tree, logs, new=False, key='areas'):
    """{area: 'pass' | 'fail'} of its newest real run (not a reuse) on exactly this tree; new: a pass beside untracked files counts too; key 'smokes': its smokes."""
    last = {}
    if not tree:
        return last
    with contextlib.suppress(OSError):
        with open(osp.join(logs, 'kit-tests-areas.jsonl'), encoding='utf-8') as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:   # a torn row: skipped, the newer rows still read
                    continue
                if isinstance(r, dict) and r.get('tree') == tree and isinstance(r.get(key), dict):
                    last.update({a: v for a, v in r[key].items() if a not in (r.get('reused') or []) and (new or v != 'pass' or not r.get('untracked'))})
    return last


def running_step(monkeypatch, label):
    """<label> is a running workflow step (live-steps file), so its leases stay live (_kit.leases)."""
    from _kit import leases, paths
    monkeypatch.setattr(leases, 'LIVE_CACHE', {})
    os.makedirs(osp.dirname(paths.kit_path('live-steps')), exist_ok=True)
    with open(paths.kit_path('live-steps'), 'w', encoding='utf-8') as fh:
        json.dump({'labels': [label], 'running': [label]}, fh)


def set_json(path, obj):
    """Set-JsonFile: an object as JSON (utf-8, parents made)."""
    os.makedirs(osp.dirname(str(path)) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        json.dump(obj, fh, indent=2)
    return str(path)


def get_json(path, retries=20):
    """Read-Json: a file a background kit process writes ('used by another process') is retried for 2 s."""
    for i in range(retries + 1):
        try:
            with open(path, encoding='utf-8-sig') as fh:
                return json.load(fh)
        except PermissionError:
            if i >= retries:
                raise
            time.sleep(0.1)


AUTHOR = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}


def git(repo, *args, check=True, env=None):
    """One git call in a test repo (author t unless the process env or env names one; env: extra vars) -> CompletedProcess."""
    r = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True, encoding='utf-8', env={**AUTHOR, **os.environ, **(env or {})})
    if check and r.returncode:
        raise RuntimeError(f'git {" ".join(args)}: {r.stderr.strip()}')
    return r


def borrow_objects(repo, *stores, bare=False):
    """The object stores repo reads from too (its alternates): an object they hold is never written again."""
    with open(osp.join(str(repo), *([] if bare else ['.git']), 'objects', 'info', 'alternates'), 'w', encoding='utf-8', newline='\n') as fh:   # a CR ends the path
        fh.write(''.join(s.replace('\\', '/') + '\n' for s in stores))


def save_git_repo(repo, message):
    """Save-GitRepo: commit everything in repo (a git repo first if it is none)."""
    if not osp.isdir(osp.join(str(repo), '.git')):
        git(repo, 'init', '-q', '-b', 'main')
    git(repo, 'add', '-A')
    git(repo, 'commit', '-q', '-m', message)


def write_tree(root, files):
    """files {relative path: text} under root (parents made, utf-8) -> the relative paths."""
    for rel, body in files.items():
        p = osp.join(str(root), rel)
        os.makedirs(osp.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='utf-8') as fh:
            fh.write(body)
    return list(files)


def rm_tree(path):
    """Remove a tree, read-only files too (git objects, the kit template's .py); a file a live process holds stays (the next prune takes it)."""
    import contextlib, shutil

    def again(fn, p, _e):
        with contextlib.suppress(OSError):
            os.chmod(p, 0o666)
            fn(p)
    shutil.rmtree(path, onexc=again)


# ---- workflow harness: workflows/*.js under node on canned step outputs
WORKFLOW_JS = r'''
globalThis.setTimeout = (ok) => setImmediate(ok)   // no 20 s back-off between relaunches
const fs = require('fs'), file = process.argv[1], { args, replies } = JSON.parse(fs.readFileSync(0, 'utf8'))
const src = fs.readFileSync(file, 'utf8').replace(/^export const meta/m, 'const meta')
const calls = [], logs = [], phases = [], used = {}, missing = []
class NoReply extends Error {}
const agent = async (prompt, o = {}) => {
  calls.push({ ...o, prompt })
  const r = replies[o.label], k = used[o.label] = (used[o.label] || 0) + 1
  const got = Array.isArray(r) ? r[k - 1] : k === 1 ? r : undefined
  if (got === undefined) { missing.push(o.label); throw new NoReply(`NO-REPLY ${o.label}`) }
  if (got && got.__after) {   // answers only once that step was called: proves the two run side by side
    for (let i = 0; !calls.some((c) => c.label === got.__after); i++) { if (i > 5000) throw new Error(`${o.label} waits for ${got.__after}`); await new Promise((r) => setImmediate(r)) }
    return got.reply }
  if (got && got.__throw) throw new Error(got.__throw)
  return got
}
const parallel = (fns) => Promise.all(fns.map((f) => (typeof f === 'function' ? f() : f)))
const pipeline = async (xs, ...st) => Promise.all(xs.map(async (a) => { let v = a; for (const s of st) v = await s(v, a); return v }))
const phase = (name) => { phases.push(name) }, log = (s) => { logs.push(String(s)) }
const fn = new (Object.getPrototypeOf(async function () {}).constructor)('args', 'agent', 'parallel', 'pipeline', 'phase', 'log', src)
const out = (o) => console.log(JSON.stringify({ ...o, ...(missing.length ? { stopped: missing[0], missing } : {}), calls, logs, phases }))
fn(args, agent, parallel, pipeline, phase, log).then((result) => out({ result }), (e) => {
  const m = String((e && e.message) || e)
  out(/^NO-REPLY /.test(m) ? {} : { error: m })
})
'''


def prune_fail_logs(directory, keep=20):
    files = sorted((osp.join(directory, f) for f in os.listdir(directory) if osp.isfile(osp.join(directory, f))), key=osp.getmtime, reverse=True)
    for old in files[keep:]:
        with contextlib.suppress(OSError):
            os.remove(old)


def write_fail_log(directory, area, info, run_info):
    """A failed area's log <area>-<yyyyMMdd-HHmmss>-<pid>.txt -> its path, or 'failed area log not written: <msg>'."""
    try:
        os.makedirs(directory, exist_ok=True)
        ram = lambda v: 'not measured' if v is None else f'{int(v)}%'
        head = (f'area {area}: exit {1 if info["fail"] else 0}, {int(info["s"])} s of a {int(run_info["seconds"])} s run, tree {run_info.get("tree") or "unknown"}, '
                f'{"slot %s of %s" % (run_info["slot"], run_info["par"]) if run_info.get("slot") else "no slot"}, RAM {ram(run_info.get("ram_start"))} at start / '
                f'{ram(run_info.get("ram_end"))} at end')
        rows = [f'{s:.1f}\t{r}\t{n}' for s, r, n in info['checks']]
        text = '\n'.join([head, 'slot holders:', *run_info.get('holders', []), 'seconds, result, check:', *rows, 'output:', '\n'.join(info['out'])]) + '\n'
        path = osp.join(directory, f'{area}-{datetime.datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}.txt')
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(text)
        prune_fail_logs(directory)
        return path
    except OSError as e:
        return f'failed area log not written: {e}'


AREA_PRINT_LINES = 40   # failure lines kit_tests.py prints per area; the log file holds all


def area_print(out_lines, area, cap=AREA_PRINT_LINES):
    """A failed area's failure text as printed lines: each cut to 200 chars, at most cap (None: all), then a pointer to the full logs."""
    shown = [x[:200] for t in out_lines for x in t.splitlines()]
    if cap is None or len(shown) <= cap:
        return shown
    return shown[:cap] + [f'  ... {len(shown) - cap} more line(s) of {area}: its failed-area log or the full: file below (read a range)']


def reused_lines(reused):
    """One line per commit (or tree) the reused areas ran green on: '<n> areas reused as green from <sha>: <names>'."""
    by = {}
    for a, at in reused.items():
        by.setdefault(at, []).append(a)
    return [f'{len(xs)} area{"s" * (len(xs) != 1)} reused as green from {at}: {", ".join(sorted(xs))}' for at, xs in by.items()]


def run_workflow(script, args, replies, timeout=60):
    """workflows/<script> (or an absolute path) under node with stubbed agent / parallel / phase / pipeline / log (WORKFLOW_JS). args: the
    workflow's args (a str stays a string); replies: {label: reply | [reply, ...]} (a list answers that label's calls in turn; {__after: label, reply} answers once that label was called, {__throw: text} fails). A call with no
    reply left throws NO-REPLY: stopped = the first such label (even when the workflow caught it), missing = all of them.
    -> {'result' | 'error', 'stopped', 'missing', 'calls': [{<agent options>, prompt}], 'logs': [...], 'phases': [...]}; the envelope goes on stdin."""
    from conftest import SRC
    r = subprocess.run(['node', '-e', WORKFLOW_JS, osp.join(SRC, 'workflows', script)],
                       input=json.dumps({'args': args, 'replies': replies}), capture_output=True, text=True, encoding='utf-8', timeout=timeout)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def node_js(js, *args, timeout=60):
    """node runs the harness js (on stdin) with args (a `*.js` arg = that file under workflows/) -> its stdout as JSON; a failed run fails the test."""
    from conftest import SRC
    r = subprocess.run(['node', '-', *[osp.join(SRC, 'workflows', a) if a.endswith('.js') else a for a in args]], input=js, capture_output=True,
                       text=True, encoding='utf-8', timeout=timeout)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


# ---- py/conftest.py: GitLab-path mocks behind host verbs
def gitlab_path(verb, a):
    """The GitLab API path a host verb maps to (the keys canned answers use); None for an unmapped verb."""
    q = lambda s: urllib.parse.quote(str(s), safe='')
    p = 'projects/' + q(a.get('repo', ''))
    skip_always = {'repo', 'type', 'n', 'id', 'searchIn'}
    if verb == 'mr.get':
        return f'{p}/merge_requests/{a.get("n")}'
    if verb == 'mr.changes':
        return f'{p}/merge_requests/{a.get("n")}/changes?access_raw_diffs=true'
    if verb == 'mr.list':
        kv = [f'{k}={q(a[k])}' for k in sorted(a) if k not in skip_always]
        if a.get('searchIn'):
            kv.append(f'in={a["searchIn"]}')
        return f'{p}/merge_requests' + ('?' + '&'.join(kv) if kv else '')
    if verb == 'mr.unauto':
        return f'{p}/merge_requests/{a.get("n")}/cancel_merge_when_pipeline_succeeds'
    if verb == 'mr.merge':
        return f'{p}/merge_requests/{a.get("n")}/merge'
    if verb == 'repo.base':
        return f'{p}/repository/merge_base?refs[]={a.get("a")}&refs[]={q(a.get("b"))}'
    if verb == 'repo.commit':
        return f'{p}/repository/commits/{q(a.get("ref"))}'
    if verb == 'repo.compare':
        return f'{p}/repository/compare?from={q(a.get("from"))}&to={q(a.get("to"))}&straight=true'
    if verb == 'ci.runs':
        return f'{p}/pipelines?ref={q(a.get("ref"))}&per_page={a.get("per_page") or 20}'
    if verb == 'ci.jobs':
        return f'{p}/pipelines/{a.get("id")}/jobs?per_page=100'
    if verb == 'ci.log':
        return f'{p}/jobs/{a.get("id")}/trace'
    return None


def gitlab_shim(canned):
    """A fake_host answer function: verb + args -> canned[<gitlab path>] (a dict path -> value | callable(path)); mr.url as adapters/gitlab.
    A path with no canned answer fails closed (AssertionError naming verb and path), never a silent None."""
    def answer(verb, a):
        if verb == 'mr.url':
            return f'https://git.example/{a.get("repo")}/-/merge_requests/{a.get("n")}'
        path = gitlab_path(verb, a)
        if path not in canned:
            raise AssertionError(f'gitlab_host: no canned answer for {verb} -> {path} (args {dict(a)})')
        v = canned[path]
        return v(path) if callable(v) else v
    return answer


def entry(kit, skill, *args, env=None, cwd=None, timeout=120, script=None):
    """Run <kit>/kitlib/<skill>/<script or skill.py> with the test env -> CompletedProcess (.out = stdout + stderr)."""
    import sys
    from conftest import clean_env
    home = osp.join(osp.dirname(str(kit)), 'home')
    r = subprocess.run([sys.executable, '-X', 'utf8', osp.join(str(kit), 'kitlib', skill, script or f'{skill}.py'), *map(str, args)],
                       capture_output=True, text=True, encoding='utf-8', timeout=timeout, cwd=str(cwd or osp.dirname(str(kit))), env=clean_env(home, env))
    r.out = (r.stdout or '') + (r.stderr or '')
    return r


def _patch_all(monkeypatch, module, name, fn):
    """module.name = fn, and every loaded module that imported it by name."""
    real = getattr(module, name)
    monkeypatch.setattr(module, name, fn)
    for mod in list(sys.modules.values()):
        if mod is not module and getattr(mod, name, None) is real:
            monkeypatch.setattr(mod, name, fn)


def _repo(tmp_path, branch):
    d, o = tmp_path / 'wt', tmp_path / 'origin.git'
    subprocess.run(['git', 'init', '-q', '--bare', str(o)], check=True, capture_output=True)
    d.mkdir()
    git(d, 'init', '-q', '-b', 'main')
    (d / 'a.txt').write_text('a', encoding='utf-8')
    git(d, 'add', '-A')
    git(d,'commit', '-q', '-m', 'feat: base')
    git(d, 'remote', 'add', 'origin', str(o))
    git(d, 'push', '-q', 'origin', 'main')
    git(d, 'switch', '-q', '-c', branch)
    (d / 'b.txt').write_text('b', encoding='utf-8')
    return d, o


def _commit(d, msg, **files):
    for f, t in files.items():
        (d / f).write_text(t, encoding='utf-8')
    git(d, 'add', '-A')
    git(d,'commit', '-q', '-m', msg)
    return git(d, 'rev-parse', 'HEAD').stdout.strip()


def _wip_refs(o):
    return git(o, 'for-each-ref', '--format=%(refname)', 'refs/heads/wip/').stdout.strip()


def _note(nid, body, level='kit', **kw):
    from _kit import notes
    n = dict(id=nid, kind='lesson', load='start', roles=['devy'], phases=[], project='', source='migrated', status='ok', protect=False,
             created='2026-12-01', updated='2026-12-01', hits=1, body=body)
    n.update(kw)
    d, _ = notes.folder(level, n['project'])
    notes._write(osp.join(d if level != 'kit' else osp.join(notes.paths.KIT_DIR, 'notes'), nid + '.md'), n)


ROUTER_CRLF = '# R\r\n<!-- when no.such.key=on -->\r\nmode text\r\n<!-- /when -->\r\n'


def _py(kit, script, *args):   # script: kitlib/<skill>/<file>
    _, skill, name = script.split('/')
    return entry(kit, skill, *args, script=name)


def repo(d):
    """Folder d as a git repo with one commit on kit/x."""
    for a in (['init', '-q', '-b', 'kit/x'], ['config', 'user.email', 'a@example.com'], ['config', 'user.name', 'a'], ['add', '-A'], ['commit', '-qm', 'base']):
        subprocess.run(['git', '-C', d, *a], check=True)


def join(capsys, **kw):
    """board join -> (exit code, its output, the board session)."""
    from bossy.lib import board
    rc = board.board('join', **kw)
    out = capsys.readouterr().out
    m = re.search(r'SESSION (\S+)', out)
    return rc, out, m[1] if m else ''


def key_of(text):
    """The work unit key a start line names."""
    return re.search(r'Work unit (\S+#\d+-[0-9a-f]{8})', text)[1]


def sweep_after(tok, hours):
    """The row's last sign of life was so long ago, then a sweep -> the row."""
    import datetime
    from _kit import work
    from bossy.lib import board, supervise, util
    at = (util.now() - datetime.timedelta(hours=hours)).isoformat()
    util.update_entry(osp.join(board.board_dir(), f'{tok}.json'), lambda x: {**x, 'joined': at, 'beat': at, 'transcript': ''})
    supervise.sec_board(supervise.Sweep(datetime.datetime.now().timestamp(), {}, True, 'server'))
    return work.row(tok)


def asked():
    """The agents the open crash ask names."""
    from bossy.lib import crash
    seen = []
    o = crash.refresh(seen)
    return [u['agent'] for u in crash.options(o, *seen)] if o else []


def launched(name, **k):
    """A workflow launch record of the session that runs now."""
    from _kit import jsonio, paths, proc
    from bossy.lib import launch
    jsonio.write_state(osp.join(paths.kit_path('launches', create=True), f'self-{name}.json'), {'run': name, 'at': paths.kit_stamp(), **proc.holder(), **k})
    launch._ARGS.clear()


def cut_runs(desk):
    """The session dies; its runs and agents are seen as cut."""
    from _kit import paths
    from bossy.lib import launch, util
    desk.crash()
    for r in util.read_json_files(paths.kit_path('launches')):
        if util.holder_alive(r) is False:
            util.update_entry(r['_file'], lambda x: {**x, 'crashed': paths.kit_stamp()})
    launch._ARGS.clear()


def answer(*picked):
    """The owner's answer to the open ask: (agent, run) of each pick; nothing is printed or started."""
    import contextlib, io
    from bossy.lib import crash
    seen = []
    o = crash.refresh(seen)
    ns = [str(u['n']) for u in crash.options(o, *seen) if (u['agent'], u['run']) in picked]
    was, crash.start_units = crash.start_units, lambda *a, **k: 0
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            crash.answer(o['id'])
            crash.answer(o['id'], ','.join(ns) or 'none')
    finally:
        crash.start_units = was


def mem_state(monkeypatch, state, st):
    """envy state in memory: read_state gives st, update_state changes it."""
    monkeypatch.setattr(state, 'read_state', lambda e: st)
    monkeypatch.setattr(state, 'update_state', lambda e, change: change(st))
    return st
