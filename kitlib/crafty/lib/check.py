"""crafty check: gated stack steps (step runners, Use-Lock coordination, and E2E lane helpers); a kit checkout: -Step test runs pytest on -Tests.
Usage: crafty.py check [-Dir d] [-Step quick|compile|typecheck|lint|test|e2e|build|format|migrations] [-Tests t] [-Files f] [-AllTests]
  [-Since yyyyMMddHHmmss] [-Show] [-Touched] [-Full] [-KnownBugs] [-RealAngular] [-Force] [-Lane <env>] [-Cmd "<runner command>"] [-Agent <id>]
Exit codes: 0 ok · the failing step's code · 1 refused · 2 usage / no such step · 3 gate or test lock · 4 no container engine · 5 UNRUN / NOT_TESTED.
Sections: L24-72 lock · L75-194 repo · L197-254 python env · L257-355 e2e lanes · L358-547 e2e · L550-578 migrations ·
  L581-1097 steps
"""
import datetime as dt, fnmatch, glob, importlib.util, json, os, os.path as osp, re, sys, time
from typing import Literal

from _kit import cli, paths
from _kit.os_ import agent_id
from _kit.paths import walk_up
from _kit.config import setting, value
from _kit.jsonio import read_json, read_text, write_atomic
from _kit.proc import python_exe
from crafty.lib import check_stamps as cs, container_tests as ct
from crafty.lib.pipes import record_proof, test_count, work_tree
from _kit import clock

IS_WIN = os.name == 'nt'


# ---- lock: a named machine-wide lock (repos[].exclusiveTests); _kit.gate holds the state
REFUSED = {}


def use_lock(name, holder, d='', wait_minutes=-1.0, pid=None):
    """Acquire named machine-wide gate lock; returns True when held, False after wait cap (setting REFUSED['by'])."""
    from _kit import gate as G, params
    from _kit.locks import locked
    from _kit.leases import write_lease_log
    from _kit.proc import pid_start
    pid, ctx = pid or os.getpid(), f'lock:{name}'
    learned = wait_minutes < 0
    if learned:
        wait_minutes = params.num('gate.waitMinutes', None, ctx)
    me = {'lock': name, 'holder': holder, 'pid': pid, 'pidStart': pid_start(pid), 'at': paths.kit_stamp(), 'dir': d}
    end, n = time.time() + wait_minutes * 60, 0
    REFUSED.clear()
    while True:   # write-ok: a waiter keeps its queue slot, so an unchanged queue is no write (jsonio.write_atomic)
        with locked(G.lock_file()):
            st = G.lock_state()
            h = st['held'].get(name)
            ahead = sorted([w for w in st['waiting'] if w.get('lock') == name and w.get('pid') != pid and str(w.get('at')) < me['at']], key=lambda w: str(w.get('at')))
            by = h if h and h.get('pid') != pid else ({**ahead[0], 'queued': True} if ahead else None)
            st['waiting'] = [w for w in st['waiting'] if w.get('pid') != pid or (by and w == me)]
            if by:
                if me not in st['waiting']:
                    st['waiting'].append(me)
            else:
                st['held'][name] = {**me, 'at': paths.kit_stamp()}   # held since = taken, not queued
            G.save_lock_state(st)
        if not by:
            write_lease_log('acquire', 'lock', name, {'agent': holder, 'at': me['at']})
            if n:
                print(f"[lock] {name} taken after {int((dt.datetime.now(dt.timezone.utc) - clock.parse(me['at'], naive=True).astimezone(dt.timezone.utc)).total_seconds() // 60) if clock.parse(me['at'], naive=True) else 0} min")
            return True
        if n % 20 == 0:
            t = clock.parse(by.get('at'), naive=True)
            print(f"[lock] waiting for lock {name} {'behind' if by.get('queued') else 'held by'} {by.get('holder')} since {t.strftime('%H:%M') if t else '?'} (wait cap {wait_minutes:g} min)")
        if n == 0:   # owner 2026-12-08: a queued check never idles its agent
            print('[lock] not started yet: go on with every step that does not need this result (other items, docs, MR text, tracker, review fixes); '
                  'come back to this output at a step boundary', flush=True)
        n += 1
        if time.time() >= end:
            G.remove_lock(name, pid)
            if learned:
                params.add_obs('gate.waitMinutes', wait_minutes, ctx, 'timeout', 90)
            REFUSED['by'] = by
            return False
        time.sleep(min(15, params.num('gate.queuePollSec')))   # the gate's queue poll; never slower than 15 s


# ---- repo: git facts of the checked folder
_git = cs.git_rc


def _lines(d, *a):
    rc, o = _git(d, *a)
    return [l for l in o.splitlines() if l] if rc == 0 else []


EMPTY_TREE = '4b825dc642cb6eb9a060e54bf8d69288fbee4904'   # git's own name of a tree without files


def wt_target(d):
    """Return tracked target branch stored in worktree's claude-target metadata file."""
    rc, g = _git(d, 'rev-parse', '--git-dir')
    g = g.strip()
    if rc or not g:
        _silent(d, 'rev-parse')
    g = g if osp.isabs(g) else osp.join(d, g)
    return ((read_text(osp.join(g, 'claude-target')) or '').splitlines() or [''])[0].strip()


def merge_base(d):
    """The commit HEAD left its target at (else the default branch, the repo's configured target, main, master, else the upstream: a pushed branch's own copy hides its commits); None: none found."""
    t = wt_target(d)
    rc, top = _git(d, 'symbolic-ref', '-q', '--short', 'refs/remotes/origin/HEAD')
    if rc not in (0, 1):   # 1: not set
        _silent(d, 'symbolic-ref')
    own = (check_repo(d).get('conf') or {}).get('target')
    refs = [x for x in (f'origin/{t}' if t else '', top.strip(), f'origin/{own}' if own else '', 'origin/main', 'origin/master', '@{upstream}') if x]
    for r in refs:
        rc, o = _git(d, 'merge-base', 'HEAD', r)
        if rc < 0:
            _silent(d, 'merge-base')
        if rc == 0 and o.strip():
            return o.strip()
    return None


def _silent(d, verb):
    print(f'[check] exit 5: git {verb} gave no answer in {d}: what changed is unknown, not a pass')
    raise SystemExit(5)


def _must(d, verb, *a, none=()):
    """git's lines; no answer ends the check with 5 (none: the exit codes that mean no match)."""
    rc, o = _git(d, '-c', 'core.quotePath=false', verb, *a)
    return [x for x in o.splitlines() if x] if rc == 0 or rc in none else _silent(d, verb)


def changed_files(d):
    """List absolute paths of existing files added/modified since merge-base plus untracked files. A git that fails ends the check with 5; a folder
    in no repo has none."""
    rc, top = _git(d, 'rev-parse', '--show-toplevel')
    if rc and not any(osp.exists(osp.join(x, '.git')) for x in walk_up(d)):
        return []
    top = top.strip() if rc == 0 else _silent(d, 'rev-parse')
    base = merge_base(d) or (EMPTY_TREE if _git(d, 'rev-parse', '-q', '--verify', 'HEAD')[0] == 1 else 'HEAD')   # no commit yet: every file
    ls = _must(d, 'diff', '--name-only', '--diff-filter=ACMR', base, '--', '.') + _must(d, 'ls-files', '--others', '--exclude-standard', '--full-name', '--', '.')
    return list(dict.fromkeys(p for p in (osp.abspath(osp.join(top, x)) for x in ls) if osp.exists(p)))


def _full(p):
    return osp.normcase(osp.realpath(p)).rstrip('\\/') if p and osp.exists(p) else ''


def check_repo(d):
    """Get-CheckRepo: {top, conf}: the repos[] entry via the main checkout / submodule core.worktree."""
    top = _git(d, 'rev-parse', '--show-toplevel')[1].strip()
    if not top:
        return {}
    common = _git(top, 'rev-parse', '--path-format=absolute', '--git-common-dir')[1].strip()
    cw = _git('', f'--git-dir={common}', 'config', 'core.worktree')[1].strip()
    main = (cw if osp.isabs(cw) else osp.join(common, cw)) if cw else osp.dirname(common)
    roots = [x for x in (_full(main), _full(top)) if x]
    conf = next((r for r in value('repos', []) or [] if isinstance(r, dict) and r.get('checkout') and _full(r['checkout']) in roots), None)
    return {'top': top, 'conf': conf}


def no_checks(d):
    """The repos[] name when its entry says checks none (docs-only / no build), else ''; check and stack honour it."""
    c = check_repo(d if osp.isdir(d) else osp.dirname(d)).get('conf') or {}
    return str(c.get('name') or '?') if str(c.get('checks') or '') == 'none' else ''


def path_builds(ck, step='build'):
    """repos[].builds [{glob, run, step}]: the runs of <step> (default build) whose glob (a repo path) matches a changed file; check -Step <step> adds them
    (a second app the stack command skips: a CI job failed after a green local run)."""
    r = ck['repo']()
    rows = [x for x in (r.get('conf') or {}).get('builds') or [] if isinstance(x, dict) and x.get('run') and (x.get('step') or 'build') == step]
    rels = [osp.relpath(f, r['top']).replace('\\', '/') for f in ck['changed']()] if rows else []
    return [str(x['run']) for x in rows if any(fnmatch.fnmatch(f, str(x.get('glob') or '*')) for f in rels)]


def test_lock(d, names):
    """Get-TestLock: the repos[].exclusiveTests entry whose lock the named tests hold (none named: the folder's)."""
    r = check_repo(d)
    ex = ((r.get('conf') or {}).get('exclusiveTests')) or []
    if not ex:
        return None
    rel = osp.relpath(d, r['top']).replace('\\', '/')
    files = None
    for x in ex if isinstance(ex, list) else [ex]:
        xd = str(x.get('dir') or '').replace('\\', '/').strip('/')
        if xd and rel.lower() != xd.lower() and not rel.lower().startswith(xd.lower() + '/'):
            continue
        if not names:
            return x
        for n in names:
            if re.search(x['match'], n, re.I):
                return x
            src = osp.join(d, n)
            if not osp.isfile(src):
                if files is None:
                    files = _lines(d, 'ls-files')
                cls = n.split('#')[0].split('.')[-1]
                src = next((osp.join(d, f) for f in files if osp.splitext(osp.basename(f))[0] == cls), None)
            if not src or re.search(x['match'], read_text(src) or '', re.I | re.M):   # no source found (a pattern, a package): locked
                return x
    return None


# ---- python env: a failed test whose modules the venv lacks is UNRUN (stale-env), not a code failure
PROBE = r'''import ast, importlib.util as u, os, sys
m, t, c = sys.argv[1], set(), os.getcwd(); sys.path[:0] = [c, c + '/src']
for a in sys.argv[2:]:
    if m == 'names': t.add(a.split('.')[0]); continue
    sys.path.insert(0, os.path.dirname(os.path.abspath(a)))
    try: t |= {x.split('.')[0] for n in ast.parse(open(a, encoding='utf-8').read()).body for x in ([y.name for y in n.names] if isinstance(n, ast.Import) else [n.module] if isinstance(n, ast.ImportFrom) and not n.level and n.module else [])}
    except Exception: pass
def gone(x):
    try: return u.find_spec(x) is None
    except Exception: return False
print(' '.join(x for x in sorted(t) if gone(x)))
'''


def py_stale_modules(d, py, run_text, test_files):
    """Get-PyStaleModules: top-level packages the run's "No module named" lines (no output: the test files' imports) name that the venv lacks."""
    from _kit import params
    from _kit.os_ import resolve_tool
    from _kit.proc import run_exe
    if str(run_text or '').strip():
        mode, items = 'names', re.findall(r"(?:ModuleNotFoundError|ImportError): No module named '([\w.]+)'", run_text)
    else:
        mode = 'files'
        items = [p for p in (osp.join(d, str(t).split('::')[0]) for t in test_files or []) if p.endswith('.py') and osp.exists(p)]
    py = re.split(r'\s+-', re.sub(r'^\s*"([^"]+)".*', r'\1', py))[0].strip('" ')   # "python -X utf8", a quoted path
    exe = osp.join(d, py) if osp.exists(osp.join(d, py)) else resolve_tool(py, *(['python3'] if py == 'python' else []))   # macOS: python3 only
    if not items or not exe:
        return []
    t0 = time.monotonic()
    r = run_exe(exe, ['-X', 'utf8', '-', mode, *items], timeout=int(params.num('check.importProbeSec')), cwd=d, stdin=PROBE)   # stdin: a .bat shim mangles -c
    to = r.code == -1
    params.add_elapsed('check.importProbeSec', time.monotonic() - t0, failed=to)
    return [] if to or r.code == 127 else r.out.split()


def write_py_stale_env(d, py, stale):
    """Write-PyStaleEnv: the ENV-FIX line (each module's requirements.txt pin, the rest as constraints)."""
    venv = osp.join(d, '.venv')
    vdir = osp.realpath(venv) if osp.exists(venv) else ''
    vpy = osp.join(vdir, 'Scripts\\python.exe' if IS_WIN else 'bin/python') if vdir else py

    def norm(s):
        return re.sub(r'[-_.]+', '_', str(s).lower())
    req = [l.split('#')[0].strip() for l in (read_text(osp.join(d, 'requirements.txt')) or '').splitlines()]
    req = [l for l in req if re.match(r'^\w[\w.-]*(\[[^\]]*\])?\s*([=<>~!;]|$)', l)]
    pins = [l for l in req if re.search(r'[=<>~!]', l)]
    hits = {m: next((l for l in req if norm(re.split(r'[\[<>=!~;\s]', l)[0]) == norm(m)), None) for m in stale}
    print(f"[check] stale-env: {', '.join(stale)} (the venv lacks them: not a test failure)")
    for m in [m for m in stale if not hits[m]]:
        print(f'[check] stale-env: no requirements.txt line for {m}: add its package (the import name may differ), then install')
    quoted = ' '.join(f'"{h}"' for h in hits.values() if h)
    if not quoted:
        return
    cons = osp.join(paths.kit_path('logs', create=True), f"constraints-{cs.hash12(d.lower())}.txt")
    with open(cons, 'w', encoding='utf-8') as f:
        f.write(''.join(re.sub(r'\[[^\]]*\]', '', p) + '\n' for p in pins))
    print(f'[check] ENV-FIX to kitty (shared venv, when no build uses it; never run it from a worktree): "{vpy}" -m pip install -c "{cons}" {quoted}')


# ---- e2e lanes: manage lane ports in recipe portFiles around check runs
def port_files_mark(d):
    return osp.join(paths.kit_path('work', create=True), f'e2e-portfiles-{cs.hash12(osp.abspath(d).lower())}.json')


def restore_lane_port_files(d):
    """Restore E2E portFiles modified for a check run using git checkout."""
    mf = port_files_mark(d)
    if not osp.exists(mf):
        return
    for rel in [x for x in (read_json(mf) or {}).get('files') or [] if x]:
        _git(d, 'checkout', '-q', '--', rel)
    os.remove(mf)


def use_lane_port_files(d, files, fix):
    """Rewrite tracked, clean portFiles with fix() and record them for post-run restore."""
    restore_lane_port_files(d)
    use, done = [], []
    names = []
    for x in [x for x in files or [] if x]:   # a glob entry (* ? [) names every tracked file it matches
        names += _lines(d, 'ls-files', '--', f':(glob){x}') if re.search(r'[*?\[]', x) else [x]
    for rel in list(dict.fromkeys(names)):   # every file checked before any is written
        if _git(d, 'ls-files', '--error-unmatch', '--', rel)[0] or not osp.isfile(osp.join(d, rel)):
            print(f'[check] e2e: portFiles {rel} not a tracked file in {d}: skipped')
            continue
        if _lines(d, 'status', '--porcelain', '--', rel):
            raise RuntimeError(f'e2e: portFiles {rel} has edits of its own: commit or revert them (the lane ports are written for the run and put back with git checkout)')
        use.append(rel)
    for rel in use:
        p = osp.join(d, rel)
        with open(p, encoding='utf-8', newline='') as f:
            was = f.read()
        new = fix(was)
        if new == was:
            continue
        with open(p, 'w', encoding='utf-8', newline='') as f:
            f.write(new)
        done.append(rel)
        write_atomic(port_files_mark(d), json.dumps({'files': done}))
    if done:
        print(f"[check] e2e: lane ports in {', '.join(done)} for this run (put back after it)")


def e2e_runs(d, runs, port_files, fix):
    """Execute E2E commands under the gate while managing temporary lane portFiles, returning last non-zero exit code."""
    from crafty.lib.gate import gate
    rc = 0
    try:
        if [x for x in port_files or [] if x] and fix:
            use_lane_port_files(d, port_files, fix)
        else:
            restore_lane_port_files(d)
        for n, r in enumerate(runs, 1):
            if len(runs) > 1:
                print(f'[check] e2e run {n}/{len(runs)}: {r}')
            c = gate(cmd=r, dir=d, log=cs.check_log(d, f'e2e-{n}'))
            if c:
                rc = c
    finally:
        restore_lane_port_files(d)
    return rc


def branch_lane(lane, branch):
    """Resolve -Lane or find the local-env lane matching branch -> {env, why, ports, map}."""
    from _kit.proc import run_exe
    why = 'named -Lane'
    if not lane:
        ld = paths.kit_path('localenv')
        if not branch or not osp.isdir(ld):
            return None
        for f in sorted((osp.join(ld, x) for x in os.listdir(ld) if x.endswith('.json')), key=osp.getmtime, reverse=True):
            sj = read_json(f)
            repos = ((sj or {}).get('release') or {}).get('repos') if isinstance(sj, dict) else None
            if isinstance(repos, dict) and any(isinstance(l, dict) and str(l.get('branch')) == branch for r in repos.values() for l in (r or {}).get('layers') or []):
                lane = osp.splitext(osp.basename(f))[0]
                break
        if not lane:
            return None
        why = f'holds {branch}'
    r = run_exe(python_exe(), ['-X', 'utf8', osp.join(paths.KIT_DIR, 'kitlib', 'envy', 'envy.py'), 'envs', '-Json'], timeout=120)   # param-ok: hang bound
    try:
        rows = json.loads(r.out) if r.code == 0 else []
    except ValueError:
        rows = []
    rows = rows if isinstance(rows, list) else [rows]
    me = next((x for x in rows if isinstance(x, dict) and x.get('env') == lane), None)
    if not me:
        print(f'[check] e2e: no local-env lane {lane} (envy.py envs)')
        return None
    base = next((x for x in rows if isinstance(x, dict) and x.get('group') == me.get('group') and str(x.get('lane')) == '1'), None) or {}
    ports, pmap = {}, {}
    for k, v in (me.get('ports') or {}).items():
        ports[k] = str(v)
        bp = str((base.get('ports') or {}).get(k) or '')
        if bp and bp != str(v):
            pmap[bp] = str(v)
    return {'env': lane, 'why': why, 'ports': ports, 'map': pmap}


# ---- e2e: the diff's specs only; none: NOT_TESTED (exit 5)
GENERIC = {'src', 'app', 'apps', 'lib', 'libs', 'components', 'component', 'shared', 'common', 'core', 'pages', 'page', 'views', 'view', 'features',
           'feature', 'modules', 'module', 'services', 'service', 'utils', 'util', 'helpers', 'models', 'assets', 'styles', 'public', 'static',
           'environments', 'ui', 'web', 'client', 'index', 'main', 'private', 'cypress', 'e2e', 'e2e-tests', 'integration', 'tests', 'test', 'specs',
           'spec', 'support', 'fixtures'}
_GRX = {}
JVM_STACK = 'maven|gradle|android|kotlin|java'   # stacks whose tests are named <Class>Test / IT and selected by class name


def test_glob(p, globs):
    """Test-Glob: the first glob p matches (case ignored, a leading / dropped)."""
    for g in [g for g in (globs if isinstance(globs, list) else [globs]) if g]:
        if g not in _GRX:
            _GRX[g] = re.compile(paths.glob_rx(g.strip().replace('\\', '/').lstrip('/'), ci=True))
        if _GRX[g].search(p):
            return g
    return None


def _e2e(st, tests, all_tests, show, lane):
    from _kit.log import write_log
    from crafty.lib.stack_presets import test_runners
    d = st['dir']
    cfg = setting('tests.e2e', None) or {}
    cfg = cfg if isinstance(cfg, dict) else {}
    top = _git(d, 'rev-parse', '--show-toplevel')[1].strip()
    mod = osp.relpath(d, top).replace('\\', '/')
    mod = '' if mod == '.' else mod
    recipe = next((r for r in cfg.get('run') or [] if isinstance(r, dict) and str(r.get('dir') or '').replace('\\', '/').strip('/') == mod), None) or {}
    cmd = str(recipe.get('cmd') or '') or (st['commands'].get('e2e') or '')
    if not cmd:
        print(f"[check] {st['stack']} has no 'e2e' step (no Cypress / Playwright here: set .claude-stack.json commands.e2e with {{specs}})")
        return 2
    alls = list(dict.fromkeys(_lines(d, 'ls-files') + _lines(d, 'ls-files', '--others', '--exclude-standard')))
    if cfg.get('specs'):
        sg = list(cfg['specs']) if isinstance(cfg['specs'], list) else [cfg['specs']]
    else:
        rns = test_runners()
        own = [r for r in rns if re.search(rf"\b{re.escape(str(r.get('name')))}\b", cmd, re.I)]
        sg = [g for r in (own or rns[:1]) for g in r.get('specGlobs') or []] + ['e2e/**/*.spec.*', '**/*.e2e.*']
    specs = [f for f in alls if re.search(r'(?i)\.([cm]?[jt]sx?|feature)$', f) and test_glob(f, sg)]
    emap = [m for m in cfg.get('map') or [] if isinstance(m, dict) and (not m.get('dir') or str(m['dir']).replace('\\', '/').strip('/') == mod)]
    map_specs = [[f for f in alls if test_glob(f, m.get('specs'))] for m in emap]
    chg = [x for x in (osp.relpath(f, d).replace('\\', '/') for f in changed_files(d)) if not x.startswith('../')]
    why = {}

    def add(s, r):
        why.setdefault(s, [])
        if r not in why[s]:
            why[s].append(r)
    by_word, by_imp, by_route, is_spec = {}, {}, {}, set()

    def put(h, key, s, r):
        if key:
            h.setdefault(key.lower(), {})[s] = r
    for s in specs:
        is_spec.add(s.lower())
        p = s.split('/')
        ws = [re.sub(r'^(\d+[-._])+', '', w) for w in p[:-1] + [re.sub(r'^(\d+[-._])+', '', p[-1]).split('.')[0]]]
        for w in ws:
            parts = re.split(r'(?=[-_.])', w)
            for i in range(1, len(parts) + 1):
                put(by_word, ''.join(parts[:i]), s, 1)
        body, sd = read_text(osp.join(d, s)) or '', osp.dirname(s)
        for m in re.finditer(r'''(?:from\s+|require\(\s*|import\(\s*|import\s+)['"](\.[^'"]+)['"]''', body):
            k = osp.relpath(osp.normpath(osp.join(d, sd, m.group(1))), d).replace('\\', '/')
            put(by_imp, re.sub(r'(?i)\.[cm]?[jt]sx?$', '', k), s, 1)
        for m in re.finditer(r'''(?:\bvisit|\bgoto)\(\s*['"`]([^'"`]+)''', body):
            for g in re.split(r'[/?#]', m.group(1)):
                put(by_route, g, s, m.group(1))
    for f in chg:
        if f.lower() in is_spec:
            add(f, 'changed')
            continue
        hit = False
        for mi, m in enumerate(emap):
            g = test_glob(f, m.get('paths'))
            if g:
                hit = True
                for s in map_specs[mi]:
                    add(s, f'map {g}')
        if hit:
            continue
        stem = osp.basename(f).split('.')[0]
        stem = '' if stem.lower() in GENERIC else stem
        dirs = [x for x in osp.dirname(f).replace('\\', '/').split('/') if x and x.lower() not in GENERIC][::-1]
        no_ext = re.sub(r'\.[^./]+$', '', f)
        for n in dict.fromkeys(x for x in [stem] + dirs if x):
            tag, got = ('name' if n == stem else 'folder'), False
            for s in by_word.get(n.lower(), {}):
                add(s, f'{tag} {n}')
                got = True
            for s, r in by_route.get(n.lower(), {}).items():
                add(s, f'visits {r}')
                got = True
            if got:
                break
        for key in (f, no_ext, re.sub(r'/index$', '', no_ext)):
            for s in by_imp.get(key.lower(), {}):
                add(s, f'imports {f}')
    # changed specs only (a 23 min folder for one spec); the rest by -Tests (bare names resolved)
    own = [s for s in why if 'changed' in why[s]]
    supp = [f for f in chg if f.lower() not in is_spec and re.search(r'(?i)(^|/)(cypress|e2e|tests?|__tests__|specs?|fixtures?|support)/', f)]
    if own and len(own) < len(why) and not supp:
        print(f'[check] e2e: the {len(own)} changed spec(s) only; {len(why) - len(own)} related spec(s) left out (name them with -Tests, the whole suite: -AllTests)')
        why = {s: why[s] for s in own}
    miss = []
    low_all = {x.lower() for x in alls}
    for t in [x for x in re.split(r'[,\s]+', tests or '') if x]:
        tn = t.replace('\\', '/')
        if re.search(r'[*?]', tn) or tn.lower() in low_all:
            add(tn, 'named (-Tests)')
            continue
        hs = [s for s in specs if re.search(rf'(?i)(^|/){re.escape(tn)}(\.[^/]*)?$', s)]
        for h in hs:
            add(h, f'named (-Tests {tn})')
        if not hs:
            miss.append(tn)
    if miss:
        print(f"[check] e2e refused: -Tests {', '.join(miss)}: no such spec")
        return 2
    split = str(recipe.get('split') or '').lower() == 'folder'   # one run per spec folder (one long run crashed Cypress)
    groups = {}

    def fold(s):
        fd = osp.dirname(s).replace('\\', '/')
        groups.setdefault(fd, [])
        return fd
    if all_tests:
        print("[check] e2e: the WHOLE suite (-AllTests: the owner's word only), logged")
        if split:
            globbed = set()
            for s in specs:
                fd = fold(s)
                if not re.search(r'(?i)\.cy\.', s):
                    groups[fd].append(s)
                elif fd not in globbed:
                    globbed.add(fd)
                    groups[fd].append(f'{fd}/*.cy.*' if fd else '*.cy.*')
        else:
            cmd = re.sub(r'(?i)\s*\{specs\}', '', re.sub(r'(?i)\s*--spec[=\s]+"?\{specs\}"?', '', cmd))
            groups[''] = []
        if not show:
            write_log('builds', 'e2e-all', {'dir': d, 'branch': _git(d, 'branch', '--show-current')[1].strip(), 'cmd': cmd})
    else:
        if not why:
            ls = ' (' + ', '.join(chg[:5]) + (', ...' if len(chg) > 5 else '') + ')' if chg else ''
            print(f'[check] e2e NOT_TESTED: no spec relates to the {len(chg)} changed file(s){ls} of {len(specs)} spec(s): add a tests.e2e.map entry, a spec or -Tests')
            return 5
        print(f'[check] e2e: {len(why)} spec(s) for {len(chg)} changed file(s) (of {len(specs)}):')
        for s, r in why.items():
            print(f"  {s} <- {'; '.join(r[:3])}{f' (+{len(r) - 3} more)' if len(r) > 3 else ''}")
        for s in why:
            fd = fold(s) if split else ''
            groups.setdefault(fd, []).append(s)
    envs = {k: str(v) for k, v in (recipe.get('env') or {}).items()}
    # the run's lane (-Lane, else the lane holding this branch as a layer): its ports replace lane 1's (retro 2026-11-25)
    ln = branch_lane(lane, _git(d, 'branch', '--show-current')[1].strip())
    fix = None
    if ln:
        def _fix(t, ln=ln):
            t = re.sub(r'\{port:([\w.-]+)\}', lambda m: str(ln['ports'].get(m.group(1), m.group(0))), t)
            return re.sub(r'''(//[^/\s:'"]+:)(\d{2,5})(?!\d)''', lambda m: m.group(1) + str(ln['map'].get(m.group(2), m.group(2))), t)
        fix = _fix
        was = f"{cmd} {' '.join(envs.values())}"
        cmd = _fix(cmd)
        envs = {k: _fix(v) for k, v in envs.items()}
        if f"{cmd} {' '.join(envs.values())}" != was:
            tail = ': its ports in the recipe'
        elif ln['map']:
            tail = f": the recipe names no lane port ({', '.join(f'{k}->{v}' for k, v in ln['map'].items())}): set tests.e2e.run[].env with {{port:<service>}} (what the spec config reads), else the specs hit lane 1"
        else:
            tail = ''
        print(f"[check] e2e: lane {ln['env']} ({ln['why']}){tail}")
    joiner = ',' if re.search(r'--spec[=\s]+"?\{specs\}', cmd) else ' '
    runs = [cmd.replace('{specs}', joiner.join(ss)) if ss else cmd for ss in groups.values()]
    if not runs:
        print('[check] e2e NOT_TESTED: no spec file found (tests.e2e.specs)')
        return 5
    if show:
        if envs:
            print(f"e2e env: {' '.join(f'{k}={v}' for k, v in envs.items())}")
        for r in runs:
            print(f'e2e : {r}')
        return 0
    os.environ.update(envs)
    os.environ['KIT_E2E_ALL'] = '1' if all_tests else ''
    rc = e2e_runs(d, runs, (recipe.get('portFiles') or []) if ln else [], fix)
    print(f"[check] e2e {f'FAILED (exit {rc})' if rc else 'ok'}")
    return rc


# ---- migrations: repos[].migrations.check, else the migration adapter's check verb (a tool without one = UNRUN, exit 5)
def _migrations(st, since, show):
    import importlib
    from _kit import adapters
    from crafty.lib.gate import gate
    d = st['dir']
    top = _git(d, 'rev-parse', '--show-toplevel')[1].strip()
    mc = ((check_repo(d).get('conf') or {}).get('migrations')) or {}
    chk = mc.get('check')
    if chk:
        if show:
            print(f'migrations : {chk}')
            return 0
        print(f'[check] migrations: {chk}')
        return gate(cmd=chk, dir=top)
    mt = str(mc.get('tool') or setting('migrations.tool', 'none') or 'none').lower()
    if mt == 'none':
        print('[check] migrations: no migration tool configured (kit.local.json migrations.tool, repos[].migrations.tool or .check) - not checked')
        return 0
    try:
        importlib.import_module('crafty.lib.' + re.sub(r'\W', '_', mt))
    except ImportError:
        pass
    mad = adapters.ADAPTERS.get('migration', {}).get(mt)
    if not mad or not callable(mad.get('check')):
        print(f"[check] migrations UNRUN: migration tool {mt} has no kit check: set kit.local.json repos[].migrations.check (its validate / dry run); say 'migrations unrun' in the MR.")
        return 5
    rc = mad['check']({'top': top, 'dir': d, 'since': since, 'show': bool(show)})
    return 0 if show else int(rc or 0)


# ---- steps: quick = compile, typecheck, lint; each gated, stamped, its digest printed
TC_RX = r'^\s*(def test_|class \w+\(.*TestCase\)|import (unittest|pytest)|from (unittest|pytest)\b)'
RECREATE_RX = re.compile(r'Attempt to recreate a file')   # javac Filer error after an incremental compile
OFFLINE_MISS_RX = re.compile(r'in offline mode and the artifact \S+ has not been downloaded')   # Maven -o: main added a dependency
PROOF_STEPS = ('compile', 'typecheck', 'build', 'test')   # recorded by tree for devtools.py merge (ci.mrPipelines false)
FREE_RC = (3, 4, 5, 124, 130, 137, 143)   # gate / unrun / kill: no stamp


def fill_batches(cmd, key, items, sep):
    """Fill `key` ({files} / {tests}) with as many items per command as fit under cmd.exe's 8,191 chars (7,000: the gate wraps it)."""
    out, cur, room = [], [], (7000 - len(cmd)) // max(1, cmd.count(key))   # each slot gets the list
    for x in items:
        if cur and len(sep.join(cur + [x])) > room:
            out.append(cmd.replace(key, sep.join(cur)))
            cur = []
        cur.append(x)
    return out + [cmd.replace(key, sep.join(cur))]


def ng_unit(d, tests):
    """(tests for ng, specs its test targets' own `include` leaves out, the command that runs those: the test:unit script, else the
    fallback runner): their tsconfig lacks such a spec, ng fails on it. No target with an include, or all specs are ng's: (tests, [], '')."""
    from crafty.lib.stack_presets import node_pm, node_run, node_spec_cmd, node_tools
    ts = [(r, t.get('options') or {}) for p in ((read_json(osp.join(d, 'angular.json'), {}) or {}).get('projects') or {}).values()
          if (t := (p.get('architect') or p.get('targets') or {}).get('test')) for r in dict.fromkeys((str(p.get('root') or ''), str(p.get('sourceRoot') or '')))]   # ng reads include from sourceRoot
    globs = [osp.normpath(f'{r}/{g}'.lstrip('/')).replace(os.sep, '/') for r, o in ts for g in o.get('include') or []]
    globs += [f'{g}/**/*.spec.ts' for g in globs if '*' not in g and not g.endswith('.ts')]   # a folder
    cmd = node_run(node_pm(d), 'test:unit', '{tests}') if 'test:unit' in node_tools(d)['scripts'] else node_spec_cmd()
    if not cmd or not globs or not all(o.get('include') for _, o in ts):
        return tests, [], ''
    tracked, ng, unit = None, [], []
    for t in tests:
        p = t if '*' in t else osp.relpath(osp.join(d, t), d).replace('\\', '/')
        fs = [p]
        if '*' in t or osp.isdir(osp.join(d, p)):   # a bare spec name or a folder: the files it means
            tracked = _lines(d, 'ls-files', '--cached', '--others', '--exclude-standard') if tracked is None else tracked
            fs = [f for f in tracked if (test_glob(f, t) if '*' in t else (p == '.' or f.startswith(p + '/')) and f.endswith('.spec.ts'))]
        own = [f for f in fs if not test_glob(f, globs)]
        unit += own
        ng += [f for f in fs if f not in own] if own else [t]
    return ng, list(dict.fromkeys(unit)), cmd if unit else ''


def test_file(d, name):
    """A bare test file name (with or without .py) as the one tracked file it names; anything else as given."""
    if re.search(r'[/\\:*]', name) or osp.exists(osp.join(d, name)) or not re.match(r'(?i)(test_.*|.*_test)(\.py)?$', name):
        return name
    hit = [f for f in _lines(d, 'ls-files') if osp.basename(f) in (name, name + '.py')]
    return hit[0] if len(hit) == 1 else name


def script_test(path, unittest_runner):
    """A python file the runner finds no cases in (exit 5): run it as a script. unittest sees classes only, so a __main__ file of
    plain functions is a script even when it imports a test library."""
    if not path.endswith('.py') or not osp.isfile(path):
        return False
    text = read_text(path) or ''
    if not re.search(TC_RX, text, re.I | re.M):
        return True
    mains = ['pytest\\.main', *(rf'{a}\.main' for a in re.findall(r'^\s*import [^\n#]*?\bpytest as (\w+)', text, re.M)),   # pytest's main by any name
             *(m or 'main' for m in re.findall(r'^\s*from pytest import (?:\([^)]*?|[^\n#(]*?)\bmain\b(?: as (\w+))?', text, re.M))]
    return unittest_runner and '__main__' in text and not re.search(rf'^\s*(class \w+\(|def load_tests\b)|(?<!xit\()(?<![\w.])(?:{"|".join(mains)})\(', text, re.M)


def hide_unbuilt_canvas(d):
    """jsdom dies on an installed canvas whose native part was never built: hide it from node, so only a spec that draws fails."""
    x = osp.abspath(d)
    while not osp.isdir(osp.join(x, 'node_modules', 'canvas')):
        if osp.dirname(x) == x:
            return
        x = osp.dirname(x)
    if glob.glob(osp.join(x, 'node_modules', 'canvas', 'build', '*', '*.node')):
        return
    hook = osp.join(paths.KIT_DIR, 'kitlib', 'crafty', 'no-canvas.js').replace('\\', '/')
    if hook not in os.environ.get('NODE_OPTIONS', ''):
        os.environ['NODE_OPTIONS'] = f'{os.environ.get("NODE_OPTIONS", "")} --require "{hook}"'.strip()
    print('[check] canvas has no native build: hidden from this test run')


def borrowed_pytest(d, files):
    """The `-m unittest` replacement when a file holds module-level test functions (unittest runs none of them) and the kit python
    has pytest; '' otherwise."""
    if not any(re.search(r'^(async )?def test_', read_text(osp.join(d, t.split('::')[0])) or '', re.M) for t in files if t.split('::')[0].endswith('.py')):
        return ''
    spec = importlib.util.find_spec('pytest')
    if not spec or not spec.origin:
        return ''
    run = osp.join(paths.KIT_DIR, 'kitlib', 'crafty', 'borrowed_pytest.py')
    return f' "{run}" "{osp.dirname(osp.dirname(spec.origin))}"'


def dot_folder_match(d, cmd):
    """jest on Windows matches no spec under a dot folder (a .worktrees slot) when testMatch starts with <rootDir>: the same globs
    from anywhere, as a last flag; '' where not needed."""
    if os.name != 'nt' or not re.search(r'[\\/]\.[^\\/.]', osp.abspath(d)) or '--testMatch' in cmd:
        return ''
    named = re.search(r'(?:--config|-c)[ =]"?([^\s"]+)', cmd)
    for n in [named.group(1)] if named else ['jest.config.js', 'jest.config.ts', 'jest.config.cjs', 'jest.config.mjs', 'jest.config.json', 'package.json']:   # ref-ok: a product repo's jest config names
        gap = r'(?:\s|//[^\n]*\n|/\*(?:[^*]|\*(?!/))*\*/)*'   # blanks and comments
        m = re.search(r'testMatch["\']?\s*:\s*\[((?:' + gap + r'(?:"[^"\n]*"|\'[^\'\n]*\')' + gap + r',?)*)' + gap + r'\]', read_text(osp.join(d, n)) or '')
        if m:   # the flag replaces the list: every glob goes along
            globs = [a or b for a, b in re.findall(r'//[^\n]*|/\*(?:[^*]|\*(?!/))*\*/|"([^"\n]*)"|\'([^\'\n]*)\'', m.group(1)) if a or b]
            return ' --testMatch ' + ' '.join('"' + re.sub(r'^(!?)<rootDir>/', r'\1**/', g) + '"' for g in globs) if any('<rootDir>' in g for g in globs) else ''
    return ''


def outside_path(d, cmd):
    """The first argument of a -Cmd runner that names a file or folder outside d's checkout ('' = none); the program, a settings file
    and the kit's spec runner may. Paths count as written: a linked node_modules is the checkout's own."""
    rc, up = _git(d, 'rev-parse', '--show-cdup')[:2]
    if rc:
        return ''
    low = lambda p: osp.normcase(osp.abspath(p)).rstrip('\\/') + os.sep
    top = low(osp.join(d, up.strip()))
    words = [w.strip('"\'') for w in re.findall(r'"[^"]*"|\'[^\']*\'|\S+', cmd)]
    maven = words and re.search(r'(?i)(?:^|[\\/])mvn[wd]?(?:\.cmd|\.bat)?$', words[0])
    conf = ('-c', '--config', '--rootdir', '--file', '--settings') + (('-f', '-s') if maven else ())
    for prev, w in zip(words, words[1:]):
        p = w.split('::')[0]
        if w.startswith('-') or prev in conf or not re.search(r'[\\/]|^\.\.$', p) or re.search(r'(?:^|[\\/])(?:run-specs[^\\/]*|spec\.mjs)$', p):  # ref-ok: run-specs is the name being matched
            continue
        full = osp.join(d, p)
        if osp.exists(full) and not low(full).startswith(top):
            return w
    return ''


def kit_stack(d):
    """A kit checkout (kitlib/tests/pytest.ini up from d) has no .claude-stack.json: -Step test runs its pytest files through the gate."""
    x = osp.abspath(d)
    while not osp.isfile(osp.join(x, 'kitlib', 'tests', 'pytest.ini')):
        if osp.dirname(x) == x:
            return None
        x = osp.dirname(x)
    ini = osp.join(x, 'kitlib', 'tests', 'pytest.ini')   # never the kit copies under .runtime
    return {'stack': 'kit', 'dir': x, 'deps': [], 'commands': {'test': f'"{sys.executable}" -X utf8 -m pytest -q -p no:randomly -c "{ini}" --rootdir "{osp.dirname(ini)}" {{tests}}'}}


TOUCHED_MAX = 20   # param-ok: half the suite may name one class (a base entity)


def naming_tests(d, names, have):
    """Tests of d that mention a changed class by its whole name, most mentions first, at most TOUCHED_MAX -> (paths, how many more)."""
    names, hits = [n for n in dict.fromkeys(names) if re.fullmatch(r'\w+', n)], {}
    for ln in _must(d, 'grep', '-Fwc', *(x for n in names for x in ('-e', n)), '--', '.', none=(1,)) if names else []:
        f, _, n = ln.rpartition(':')
        if re.search(r'(?:Test|Tests|IT)\.\w+$', f) and osp.abspath(osp.join(d, f)) not in have:
            hits[osp.abspath(osp.join(d, f))] = int(n)
    found = sorted(hits, key=lambda f: (-hits[f], f))
    return found[:TOUCHED_MAX], max(0, len(found) - TOUCHED_MAX)


def full_run(d, st, show, asked):
    """-Full: the whole suite of an app that repos[].ci.fullTests names, on the committed head (asked: the folder given, its stack may lie
    above it). The result is recorded, a red one with its failed tests: merge asks for it (devtools_merge full_gap)."""
    from crafty.lib import pipes
    from crafty.lib.gate import gate
    repo = check_repo(d)
    top = repo.get('top') or d
    apps, rows = [osp.relpath(x, top).replace('\\', '/') for x in (asked, d)], pipes.full_rows(repo.get('conf'))
    row = next((x for a in apps for x in rows if x['dir'] == a), None)
    if not row:
        cli.fail('Check', f'-Full: repos[].ci.fullTests names no app {apps[0]}: -Step test -Tests <names> -Touched')
        return 1
    app = row['dir']
    m = re.match(r'^"?(.+?)"?\s+-m\s', (st['commands'] or {}).get('test') or '')
    exe = m.group(1) if m else python_exe()
    exe = osp.join(d, exe) if osp.exists(osp.join(d, exe)) else exe
    d = osp.join(top, app)
    fill = lambda s: str(s).replace('{python}', f'"{exe}"').replace('{top}', top.replace('\\', '/'))
    cmd = fill(row['cmd'])
    if show:
        print(f'test : {cmd}')
        return 0
    tree = work_tree(d)
    if not tree or tree != _git(d, 'rev-parse', 'HEAD^{tree}')[1].strip():
        cli.fail('Check', '-Full records the head: commit, ignore or remove what git status lists first')
        return 1
    log = cs.check_log(d, 'full')
    print(f'[check] full tests of {app}: output goes to {log}; its digest prints when the run ends')
    no_count = lambda why: pipes.record_full(app, tree, row['cmd'], None, why)   # noqa: E731
    no_count('it began and its end is not recorded: cut, or still running')
    env = {'PYTHONUTF8': '1', **{k: fill(v) for k, v in (row.get('env') or {}).items()}}
    was = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        rc = gate(cmd=cmd, dir=d, log=log)
    finally:
        for k, v in was.items():
            os.environ.pop(k, None) if v is None else os.environ.update({k: v})
    text = read_text(log) or ''
    failed = pipes.failed_tests(text) if rc == 1 else None
    if rc and failed is None:
        why = f'exit {rc}, ' + ('the output does not name each failed test' if rc == 1 else 'it did not start, was stopped or broke off')
        why += f'; log {log}' if osp.isfile(log) else ''
        no_count(why)
        print(f'[check] full tests FAILED: not counted, {why}')
        return rc
    if not rc and not test_count(text):
        no_count(f'no test ran or no count in the output; log {log}')
        print(f'[check] exit 5: no test ran or no count in the output: not counted (log {log})')
        return 5
    if work_tree(d) != tree:
        no_count('files changed during the run')
        print('[check] full tests: files changed during the run (git status): not counted')
        return rc or 5
    pipes.record_full(app, tree, row['cmd'], failed or [])
    if not rc:
        record_proof(d, tree, 'test', any((st['commands'] or {}).get(x) for x in PROOF_STEPS[:-1]))
        print(f'[check] full tests of {app} ok, recorded for this commit')
        return 0
    print(f'[check] full tests of {app}: {len(failed)} failed, recorded for this commit; merge accepts only those that fail on the commit it branched from too:\n  ' + '\n  '.join(failed))
    return rc


def check(*, dir='', step: Literal['quick', 'compile', 'typecheck', 'lint', 'test', 'e2e', 'build', 'format', 'migrations'] = 'quick', tests='',
          files='', all_tests: bool = False, since='', show: bool = False, touched: bool = False, real_angular: bool = False, force: bool = False,
          lane='', agent='', cmd='', full: bool = False, known_bugs: bool = False):
    """Run the `crafty check` verb across detected project stack steps. -Agent: names the build's owner when the session has none.
    -Cmd (test step): a targeted test run the step cannot start itself, run by the kit on a clean head and recorded with its test count.
    -KnownBugs: runs the tests of repos[].ci.knownBugGroups too."""
    if agent:
        os.environ.setdefault('KIT_AGENT', agent)
    given = cmd
    from crafty.lib.gate import gate
    from crafty.lib.stack import find_stack
    from crafty.lib.ts_typecheck import typecheck
    since = since or (dt.datetime.now() - dt.timedelta(days=14)).strftime('%Y%m%d000000')   # param-ok: default lookback, -Since overrides
    st, dd = None, dir or os.getcwd()
    if nc := no_checks(dd):   # a docs-only / no-build repo: a pass with nothing run, never a stack failure
        print(f'[check] no checks: repos[].checks is none for {nc}')
        return 0
    try:
        st, dd = find_stack(dd)
    except (LookupError, FileNotFoundError) as e:
        cli.fail('Check', str(e))
    st = st or (kit_stack(dd) if step == 'test' else None)   # other kit steps: refused, never an empty pass
    if st and st['stack'] == 'kit' and (all_tests or not tests):
        cli.fail('Check', 'a kit checkout: -Step test needs -Tests <files>; the whole suite runs only through kitlib/tests/kit_tests.py (rule-full-near)')
    if st and st['stack'] == 'kit':   # learny-14: -Tests paths resolve against the checkout root, else name the kitlib/tests path
        fix = []
        for t in [x for x in re.split(r'[,\s]+', tests) if x]:
            f, _, node = t.partition('::')   # a pytest node id keeps its ::name; a folder is accepted
            kt = osp.join(st['dir'], 'kitlib', 'tests')
            c = [p for p in (osp.join(st['dir'], f), osp.join(dd, f), osp.join(kt, f), osp.join(kt, osp.basename(f))) if osp.exists(p)]
            if not c:
                hit = [osp.relpath(osp.join(r, n), st['dir']).replace('\\', '/') for r, _, ns in os.walk(kt) for n in ns if n == osp.basename(f)]
                cli.fail('Check', f'-Tests {t}: no such path under {st["dir"]}' + (f'; did you mean {hit[0]}' if hit else '; kit tests live in kitlib/tests/<area>_tests/'))
            fix.append(osp.relpath(c[0], st['dir']).replace('\\', '/') + ('::' + node if node else ''))   # relative, unquoted: the splits below stay whole
        tests = ','.join(fix)
    if not st:
        cli.fail('Check', f'No known stack under {dd} (up to the git root): add a .claude-stack.json')
        raise SystemExit(1)   # fail exits; keeps st non-None below
    d = st['dir']
    print(f"[check] {st['stack']} in {d}")
    if full:
        if step != 'test' or tests or cmd or all_tests:
            cli.fail('Check', '-Full goes with -Step test alone')
        return full_run(d, st, show, dd)
    if step == 'migrations':
        return _migrations(st, since, show)
    if step == 'e2e':
        return _e2e(st, tests, all_tests, show, lane)
    ck = {'dir': d, 'tests': tests, 'named': tests, 'all_tests': all_tests, 'show': show, 'force': force, 'state': {}, 'stack': st['stack'],
          'repo': lambda: check_repo(d), 'changed': lambda: changed_files(d)}
    cs.exit_ci_runs(ck, step, touched)   # tests.ciRuns
    if given:
        from crafty.lib.pipes import RUNNER_RX
        if step != 'test':
            cli.fail('Check', '-Cmd goes with -Step test only')
        if not re.search(RUNNER_RX, given):
            cli.fail('Check', f'-Cmd takes one test runner command (jest, vitest, pytest, unittest, node --test, mvn test, <pm> test), no chaining or inline code: {given}')
        if x := outside_path(d, given):
            cli.fail('Check', f'-Cmd runs tests of this checkout only, {x} is outside it: run it with -Dir of that checkout')
        if not show and work_tree(d) != _git(d, 'rev-parse', 'HEAD^{tree}')[1].strip():
            cli.fail('Check', '-Cmd records the head: commit, ignore or remove what git status lists first')
        force = ck['force'] = True   # it runs now: a stamp has no test count
    any_unrun, ran, py_run, tl = False, 0, None, []
    for s in (['compile', 'typecheck', 'lint'] if step == 'quick' else [step]):
        cmd, fill, pre = (st['commands'] or {}).get(s), None, []
        if not cmd and s == 'test' and osp.exists(osp.join(d, 'package.json')):
            cmd = f'"{python_exe()}" -X utf8 "{osp.join(paths.KIT_DIR, "kitlib", "crafty", "spec.py")}" {{tests}}'   # never a python.bat shim
        if not cmd:
            if step != 'quick':
                print(f"[check] {st['stack']} has no '{s}' step")
                return 2
            continue
        more = path_builds(ck, s) if s in ('build', 'test') else []
        if more:
            print(f"[check] {s}: + {', '.join(more)} (repos[].builds)")
        if s == 'test' and 'spec.py' in cmd and not show and real_angular:
            cmd += ' --real-angular'
        if given:
            cmd, more, tests = given, [], ''
        if touched and s == 'test' and not given:   # CI may skip tests
            chg = changed_files(d)
            lay = setting(f"tests.{st['stack']}", None)
            pat = (lay or {}).get('testFor') if isinstance(lay, dict) else None
            if pat:
                pat = pat if isinstance(pat, list) else [pat]
            elif re.search(JVM_STACK, st['stack'], re.I):
                pat = ['{name}Test', '{name}Tests', '{name}IT']
            elif re.search(r'dotnet|msbuild', st['stack'], re.I):
                pat = ['{name}Tests', '{name}Test']
            elif re.search('python', st['stack'], re.I):
                pat = ['test_{name}', '{name}_test']
            elif re.search('go', st['stack'], re.I):
                pat = ['{name}_test']
            else:
                pat = ['{name}.spec', '{name}.test']
            tracked = _must(d, 'ls-files') if chg else []
            found = []
            for cf in chg:
                n = re.sub(r'(?i)\.(spec|test)$', '', osp.splitext(osp.basename(cf))[0])
                if re.search(r'(?i)\.(spec|test)\.\w+$', cf) or re.search(r'(Test|Tests|IT|_test)$', n) or re.match(r'(?i)test_', n):
                    found.append(cf)
                    continue
                for p in pat:
                    w = p.replace('{name}', n).lower()
                    found += [osp.join(d, x) for x in tracked if osp.basename(x).lower().startswith(w + '.')]
            by_name, more_n = re.search(JVM_STACK + '|dotnet|msbuild', st['stack'], re.I), 0
            if by_name:
                src = [osp.splitext(osp.basename(f))[0] for f in chg if re.search(r'\.(java|kt|scala|groovy|cs|vb|fs)$', f) and f not in found]
                also, more_n = naming_tests(d, src, set(map(osp.abspath, found)))
                found += also
            sel = list(dict.fromkeys(osp.splitext(osp.basename(f))[0] if by_name else osp.relpath(f, d).replace('\\', '/') for f in found if f))
            print(f"[check] -Touched: {len(sel)} test(s) for {len(chg)} changed file(s){': ' + cs.cut_line(', '.join(sel)) if sel else ''}"
                  + (f'; {more_n} more name a changed class and do NOT run (at most {TOUCHED_MAX}): add those that matter to -Tests' if more_n else ''))
            if sel:
                tests = ','.join(dict.fromkeys([x for x in re.split(r'[,\s]+', tests) if x] + sel))
                ck['tests'] = tests
            elif not tests:
                print('[check] -Touched: no test file matches the changes: add tests (skills/crafty/references/testing.md) or pass -Tests')
                return 1
        if '{tests}' in cmd and not given:
            if not tests and not all_tests:
                cli.fail('Check', "-Step test needs -Tests '<names or paths>' (or -AllTests)")
            tl = [x for x in re.split(r'[,\s]+', tests) if x]   # commas reached runners as one name, spaces broke -Dtest
            here = osp.abspath(dir or os.getcwd())   # a path relative to -Dir below the stack root ran as 'file not found' (exit 4)
            tl = [osp.relpath(osp.join(here, t.split('::')[0]), d).replace('\\', '/') + t[len(t.split('::')[0]):]   # a pytest node id (path::name) keeps its ::name
                  if not osp.isabs(t) and not osp.exists(osp.join(d, t.split('::')[0])) and osp.exists(osp.join(here, t.split('::')[0])) else t for t in tl]
            if st['stack'] == 'kit':
                tl = [f'"{x}"' if ' ' in x else x for x in tl]   # quote a spaced path at fill time
            if '--include {tests}' in cmd and re.search(r'\bng\b|angular', cmd + st['stack'], re.I):   # ng matches paths: a bare spec name found nothing
                tl = [t if re.search(r'[/\\*]', t) or osp.exists(osp.join(d, t)) else '**/' + re.sub(r'(\.spec)?(\.ts)?$', '', t) + '.spec.ts' for t in tl]
                tl, own, unit = ng_unit(d, tl)
                if own:
                    print(f'[check] {len(own)} spec(s) outside the ng test target\'s include: run by {unit.split(" {tests}")[0]}')
                    pre = fill_batches(unit, '{tests}', own, ' ')
            m = re.match(r'^(?P<py>.+?)\s+-m\s+(pytest|unittest)\b', cmd) if st['stack'] == 'python' else None
            py_run = m.group('py') if m else None
            if py_run:   # plain test_*.py scripts (no test cases): run below (0 tests found = exit 5); a folder with cases: the runner's
                out = []
                for t in tl:
                    td = osp.join(d, t)
                    tdf = [osp.join(r, f) for r, _, fs in os.walk(td) for f in fs if re.match(r'(?i)test_.*\.py$', f)] if osp.isdir(td) else []
                    if tdf and not any(re.search(TC_RX, read_text(f) or '', re.I | re.M) for f in tdf):
                        out += [osp.relpath(f, d).replace('\\', '/') for f in tdf]
                    else:
                        out.append(t)
                tl = [test_file(d, t) for t in out]
            scripts = [t for t in tl if script_test(osp.join(d, t), ' -m unittest' in cmd)] if py_run else []
            if ' -m unittest' in cmd and (borrowed := borrowed_pytest(d, [t for t in tl if t not in scripts])):
                cmd = cmd.replace(' -m unittest', borrowed, 1)
                print('[check] pytest-style tests and the module venv has no pytest: run with the kit python\'s pytest, the venv\'s packages first')
            if scripts and len(scripts) == len(tl):   # unittest / pytest exit 5 on files without test cases
                cmd, fill = '{tests}', ('{tests}', [f'{py_run} "{x}"' for x in scripts], ' && ')
                print(f"[check] {len(scripts)} file(s) without test cases: running each with python (exit = the script's)")
            elif scripts:   # mixed: each script on its own, then the runner on the rest
                cmd = ' && '.join([f'{py_run} "{x}"' for x in scripts] + [cmd.replace('{tests}', ' '.join(t for t in tl if t not in scripts))])
                print(f'[check] {len(scripts)} file(s) without test cases run with python, the rest by the runner')
            elif tl:   # filled per batch below, after the reactor flags
                fill = ('{tests}', tl, ',' if '-Dtest={tests}' in cmd else ' --tests ' if '--tests {tests}' in cmd
                        else ' --include ' if '--include {tests}' in cmd else '|' if re.search(r'(-run|-R|--filter) "\{tests\}"', cmd) else ' ')
            elif not pre:
                cmd = cmd.replace('{tests}', '')
                for a, b in ((r' --tests\s*(?=\s|$)', ''), (r' -Dtest=\s', ' '), (r' --include\s*(?=\s|$)', ''), (r' -run ""', ''), (r' --filter ""', '')):
                    cmd = re.sub(a, b, cmd)
        if s == 'test' and re.search(r'maven|gradle|java|kotlin', st['stack'], re.I):
            rc = ct.test_docker_for_container_tests(ck)
            if rc and not show:
                return rc
        if s != 'lint' and not given:
            cmd = ct.add_reactor_test_flags(cmd, ck)   # compile too
        left = ''
        if s == 'test' and not given and not known_bugs:
            cmd, left = ct.leave_known_bugs(cmd, d, ((ck['repo']().get('conf') or {}).get('ci') or {}).get('knownBugGroups'), tl)
            if left:
                print(f'[check] test: {left}')
        if '{files}' in cmd and not files and step == 'quick' and (s == 'lint' or (s == 'compile' and st['stack'] == 'python')):
            ext = r'(?i)\.(py|pyi)$' if st['stack'] == 'python' else r'(?i)\.(ts|tsx|mts|cts|js|jsx|mjs|cjs)$'
            rel = [osp.relpath(f, d) for f in changed_files(d) if re.search(ext, f)]   # relative: absolute paths overflow cmd.exe's 8191 chars
            rel = [r if r.startswith('..') else '.' + os.sep + r for r in rel]
            if not rel:
                print(f'[check] {s}: no changed files')
                if s in PROOF_STEPS and not show and (tree := work_tree(d)):
                    record_proof(d, tree, s, True)   # the change has nothing for this step to build
                continue
            files = ' '.join(f'"{x}"' for x in rel)
        if '{files}' in cmd:
            fill = ('{files}', re.findall(r'"[^"]*"|[^\s,]+', files) if files else ['.'], ' ')
        batches = pre + (fill_batches(cmd, *fill) if fill else [] if pre else [cmd])
        unrun = False
        tree = work_tree(d) if s in PROOF_STEPS and not show else ''
        for bi, cmd in enumerate(batches):
            if len(batches) > 1:
                print(f'[check] {s} batch {bi + 1}/{len(batches)}')
            if re.search(r'\btsc\b', cmd) and not re.search('incremental|tsBuildInfoFile', cmd):
                cmd += f' --incremental --tsBuildInfoFile "{osp.join(paths.kit_path("tsbuild", create=True), cs.hash12(d.lower()) + ".tsbuildinfo")}"'
            if 'gradlew' in cmd and 'build-cache' not in cmd:
                cmd += ' --build-cache'
            if s == 'test' and re.search(r'(?<![\w.-])jest(?=["\s]|$)|\b(yarn|npm|pnpm) (run )?test', cmd):
                cmd += dot_folder_match(d, cmd)
                if not show:
                    hide_unbuilt_canvas(d)
            cmd = ' && '.join([cmd] + more)   # after the stack command's own flags
            if show:
                print(f'{s} : {cmd}')
                continue
            ck.update(cmd=cmd, step=s)
            unrun, refused, run_log, run_text, bt0 = False, False, None, None, dt.datetime.now().astimezone()
            slot = f"{s}|{cs.hash12(cmd + ('|other files' if s == 'typecheck' else ''))}" if s in ('compile', 'typecheck', 'test') else None   # build: its output may be gone
            was = cs.test_stamp(d, slot, force, ck) if slot else -1
            if was == 0:
                ran += 1
                continue
            if was > 0:
                return was
            if s == 'typecheck' and re.search(r'\btsc\b', cmd):   # crafty.lib.ts_typecheck: a huge tsc baseline = unrun (exit 5)
                r = typecheck(cmd, ck)
                if r == 'unrun':
                    unrun = any_unrun = True
                    rc = 0
                else:
                    rc = int(r)
            else:
                lk = test_lock(d, [x for x in re.split(r'[,\s]+', tests) if x]) if s == 'test' else None
                if lk and not use_lock(str(lk.get('lock')), agent_id() or osp.basename(check_repo(d).get('top') or d), d):
                    print(f"[check] test not started: lock {lk.get('lock')} still held by {(REFUSED.get('by') or {}).get('holder')} (repos[].exclusiveTests); retry when it ends")
                    return 3
                run_log = cs.check_log(d, s)   # every step: the gate prints its digest (failure lines + summary), the log keeps the rest
                prior = (read_text(run_log) or '') if bi else ''   # batches share one log, appended in order
                print(f'[check] {s} output goes to {run_log}; its digest prints when the run ends')
                if py_run:
                    os.environ['PYTHONUTF8'] = '1'
                bt0 = dt.datetime.now().astimezone() - dt.timedelta(seconds=2)   # param-ok: clock slack
                try:
                    rc = gate(cmd=cmd, dir=d, log=run_log)
                    refused = rc == 2 and not osp.exists(run_log)   # by the gate: nothing ran; asked before the earlier batches' text is put back
                finally:
                    if lk:
                        from _kit.gate import remove_lock
                        remove_lock(str(lk.get('lock')))
                    if prior:
                        with open(run_log, 'w', encoding='utf-8', newline='') as h:
                            h.write(prior + (read_text(run_log) or ''))
                    if py_run and s == 'test':
                        run_text = read_text(run_log)
            ran += 1
            if rc and run_log and re.search(r'\s-o\s', cmd) and OFFLINE_MISS_RX.search(read_text(run_log) or ''):   # one online resolve, later runs stay offline
                print(f'[check] {s}: dependency missing offline: rerunning once without -o to download it')
                rc = gate(cmd=re.sub(r'\s-o(?=\s)', '', cmd, count=1), dir=d, log=run_log)
            stale = py_stale_modules(d, py_run, run_text, tl) if rc and py_run and s == 'test' else []   # 24 of 39 python builds failed on the env
            if stale:
                write_py_stale_env(d, py_run, stale)
                print(f'[check] exit 5: {s} UNRUN (stale-env, test exit {rc})')
                return 5
            inc = ((ck['state'].get('java_inc') or {}).get('mode') == 'incremental') if rc and rc not in FREE_RC and not force else False   # a forced run differs only from an incremental one
            if inc and run_log and RECREATE_RX.search(read_text(run_log) or ''):   # stale incremental javac output: one full rerun
                print(f"[check] {s}: javac 'Attempt to recreate' (stale incremental output): rerunning once with -Force")
                return check(dir=dir, step=step, tests=tests, files=files, all_tests=all_tests, since=since, show=show, touched=touched,
                             real_angular=real_angular, force=True, lane=lane, known_bugs=known_bugs)
            if rc:   # a code failure (not gate / unrun / kill) is kept
                if slot and run_log and not refused and rc > 0 and rc not in FREE_RC:
                    cs.save_stamp(d, slot, rc, run_log, cs.run_failures((read_text(run_log) or '').splitlines()), ck)
                print(f"[check] {s} FAILED (exit {rc}){f'; log {run_log} (read a range, never rerun to see more)' if run_log else ''}")
                return rc
            if bi < len(pre) and (m := re.search(r'\b([1-9]\d*) not run\b', read_text(run_log) or '')):   # the unit runner names a spec it cannot run and still exits 0
                print(f'[check] exit 5: {m.group(1)} spec(s) NOT RUN by the unit runner: not a pass (log {run_log})')
                return 5
            if s == 'test' and tl and re.search(r'\b(mvn|mvnw|mvnd)\b', cmd) and not ct.tests_ran(d, bt0.timestamp()):   # its flags let a name that matches nothing pass
                print(f'[check] exit 5: no test ran for -Tests {tests}: no such test class (not a pass){"; " + left if left else ""}')
                return 5
            if s == 'test' and tl and re.search(r'\b(mvn|mvnw|mvnd)\b', cmd) and (gone := [n for n in ct.classes_not_run(d, bt0.timestamp(), [t for t in tl if t in cmd]) if not ct.skipped_by_design(d, n, cmd)]):
                print(f'[check] exit 5: no test ran for {", ".join(gone)}: no such test class (not a pass)')
                return 5
            if s == 'test' and tl and re.search(r'\bdotnet\b.*\btest\b', cmd):
                log = read_text(run_log) or ''
                if 'No test matches the given testcase filter' in log and not re.search(r'Total(?: tests)?:\s*[1-9]', log):   # a solution prints it per project: only when none ran
                    print(f'[check] exit 5: no test ran for -Tests {tests}: no such test (not a pass)')
                    return 5
            if s == 'test' and not unrun:
                said = read_text(run_log) or ''
                count = test_count(said[len(prior):] if prior and said.startswith(prior) else said)   # this batch's own: an earlier count hid an empty one
                if count == 0 or given and count is None:
                    print(f'[check] exit 5: {"no test ran" if count == 0 else "no test count in the output"}: not a pass, no merge proof (log {run_log}){"; " + left if left else ""}')
                    return 5
            if s == 'build' and not unrun and tree and work_tree(d) == tree:   # a commit made while it ran is not what was built
                cs.save_check_build(d, cmd, bt0, ck)
            if slot and not unrun and not given:
                cs.save_stamp(d, slot, ck=ck)
        if not show:
            print(f"[check] {s} {'UNRUN (not a pass: see above)' if unrun else 'ok'}")
        if tree and not unrun:
            if work_tree(d) != tree:
                print(f'[check] {s}: files changed during the run (git status): no merge proof recorded')
            else:
                record_proof(d, tree, s, any((st['commands'] or {}).get(x) for x in PROOF_STEPS[:-1]),
                             **({'cmd': given, 'exit': 0, 'tests': count} if given else {'left_out': left} if left else {}))
                if tree != _git(d, 'rev-parse', 'HEAD^{tree}')[1].strip():
                    print('[check] merge proof is for the working tree, not HEAD: commit, ignore or remove what git status lists')
    if not show and not ran:
        print(f'[check] nothing to run for {step}')
    if any_unrun:
        print('[check] exit 5: typecheck UNRUN (not a pass)')
        return 5
    return 0
