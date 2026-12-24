"""kit_tests.py: the kit's offline tests on pytest (the port of kitlib/tests/kit_tests.py): the areas `kitbag.py flow --impact-diff` picks for the
change since origin/main (the pre-push gate requires the same pick), or named areas / markers; pytest -n auto --dist loadfile in one process.
Usage: python -X utf8 <kit>/kitlib/tests/kit_tests.py [--area a[,b]] [--marker core[,crafty]] [--set essential|extended|all] [--full] [--slow] [--detail] [--detached] [--no-reuse] [--agent <you>] | --mutants <spec.json> (mutants.py: does a test notice each change) | --ask-full
 (none): the picked areas with their why and WARN lines, plus the `smoke` tests (@pytest.mark.smoke) of each picked file's marker folder ("real smoke").
 An area = one kitlib/tests/<folder>/test_<name>.py (folder core, runner or <pkg>_tests; area name: _ as -).
 rule-full-near (owner 2026-12-01, 2026-12-04): --full, --set, --marker and over kitTests.maxAreas areas left to run (a pick: --area chunks of that many, in turn) run only with
 KIT_TESTS_WIDE=idle (the idle run) or KIT_TESTS_WIDE=1 outside an agent session (no CLAUDECODE) or with KIT_DECISION=<the owner's full-suite yes>; else exit 2. --ask-full (the coordinator, on the owner's
 full-run ask): the idle run runs the full suite at its next beat. A pick or --area run reuses an area
 green on a tree whose differences it does not touch (the push gate's rule: kit_admin.reusable_areas), a --set run one whose newest run on this exact
 tree passed, each printed as "<n> areas reused as green from <sha>: <names>"; --no-reuse (a flake proof, opt-in) reuses none; a pick stops at the first failure (-x); a chunked pick runs its real smokes once, in chunk 1, and goes on past a red chunk (all failures listed at its end).
 A cut run goes on: each area is saved as it passes (class Saves: the same tree, settings and tools only); the next run prints "from the save", runs the rest and the
 smokes of the saved areas' folders, then writes one receipt for all; a failed area always runs again; --no-reuse takes no saved pass.
 A clean HEAD whose areas already ran green prints "hint: HEAD <sha> already ran ..." (the land train reuses a clean run's sha: owner 2026-12-11).
 Test slots (_kit/test_slots.py, kitTests.slots machine-wide): one per xdist worker, the land train first; queued 60 min -> exit 3.
Outputs: root: <the kit under test> (its kitlib leads the pytest PYTHONPATH; WARN when your folder is another kit checkout), the picked areas and what the author must act on (WARN, NO OWN AREA, GAP, RENAME), the reused areas, per failed area "== <area> (<s> s): N passed, M failed[, K pending]" (green rows, plain reasons and slots: only in the log its `full:` line names, all printed with --detail; a failed area: its first 40 failure lines, all with --detail; the rest in that log), TEST-ROOT (a new entry at a drive root), TEST-MYSQLD (the one test mysqld started twice), a recap of failed checks, then a total with the tree it ran.
 pytest's temp is <runtime>/tmp/kit-tests/<run> (--basetemp; removed on a pass, a failed run's kept FAIL_TEMP_HOURS); its kit copies link
 their .py from <runtime>/tmp/kit-test-files (KIT_TESTS_STORE, one file per content, conftest.py store_link); each worker's
 kit copies and git kit live in its test slot (KIT_TESTS_SLOTS; git_kit: a checkout reset to KIT_TESTS_TREE, conftest.py slot_git).
 Every run writes <check-logs>/<kit folder>-kit-tests-last.txt (a pick's chunks add to one), the area receipt <runtime>/logs/kit-tests-areas.jsonl (the pre-push gate reads it; none when the files changed during the run: TREE-MOVED) and the
 history (kitbag.py tests record); a failed area keeps <runtime>/logs/kit-tests-fail/<area>-<yyyyMMdd-HHmmss>-<pid>.txt (newest 20): header, slot
 holders, per-check seconds / result / name, output. Not ported from kit_tests.py: TEST-WRITE (kit copies hard-link read-only .py / git objects; KitTemplate.check guards writes).
 Coverage (tests.policy.kit, crafty testing.md Test policy): a --full / --set run (KIT_TESTS_COVERAGE=1: any run, 0: none) captures each check's functions
 (KIT_COV_DIR: conftest.py registers CovPlugin) and updates the map (kitbag.py tests coverage --build: the areas run, the rest kept).
Exit codes: 0 pass · 1 a check failed · 2 usage error, a wide run refused, no pick · 3 queued 60 min behind another run (QUEUED-SKIP) · 5 green but not recorded: files changed mid-run (TREE-MOVED), rerun.
Sections: L47 areas and pick · L183 slots · L231 run and junit · L260 logs and receipts · L447 coverage · L522 main
"""
import contextlib, datetime, json, os, re, subprocess, sys, tempfile, time
import os.path as osp
import xml.etree.ElementTree as ET

KIT = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))
PYTESTS = osp.join(KIT, 'kitlib', 'tests')
sys.path[:0] = [osp.join(KIT, 'kitlib'), PYTESTS]   # _kit, and kitlib/tests/mysqld.py
from _kit import fmt  # noqa: E402
from helpers import rm_tree  # noqa: E402  (a run temp: ignore_errors alone left 1.5 GB behind)
# Every area sits in exactly one set, a new one by choice (test_kit_tests_runner.py checks it); lint NAME-TESTPREFIX refuses a stale name in either.
EXTENDED = ('devtools', 'host-generic', 'host-github', 'kitbag-admin-tools', 'kitbag-lint', 'kitbag-naming', 'kitbag-scaffold', 'liquibase', 'mysql-base-move',
            'params', 'pipes', 'precheck', 'scope', 'storage', 'supervise-flags', 'supervise-report', 'supervise-resources', 'task-clock',
            'task-items', 'usage')   # areas not on each change
ESSENTIAL = ('adapters', 'api-signer', 'board-inbox', 'bugbrief', 'checkpoint-wip', 'cleanup-builds', 'cli', 'clock-fmt-locks', 'config',
             'config-lanes', 'container-tests', 'contracts', 'crafty', 'decide-ask', 'decide-rule-word', 'decide-rules', 'deploy-compare', 'deploy-merge',
             'deploy-schedule', 'deploys', 'envy', 'events', 'gate-os-leases', 'guard-basetools', 'guard-pyread', 'guard-read', 'guard-server', 'guard-unwrap',
             'helpers-workflow', 'host', 'kit-admin', 'kit-tests-runner', 'kitbag-budget', 'kitbag-flow', 'kitbag-modes', 'kitbag-serve-live',
             'kitbag-settings-check', 'kitbag-tests', 'launch-done', 'learn-signals', 'learny', 'lint-changed', 'local-model', 'mysqld', 'notes',
             'orphans-pushed', 'outcomes-agent-perf', 'outcomes-step-failures', 'params-core', 'phase-steps', 'phone-ios-engine', 'phone-lease-live', 'private-files',
             'practice', 'practice-capture', 'process-gates', 'report-nt-reasons', 'results-patch', 'reversy', 'session-history',
             'sessions', 'sessions-section', 'setup-plain', 'start', 'status', 'stops', 'supervise-cards', 'supervise-owner-of', 'supervise-stats', 'supervise-tick',
             'supervise-verbs', 'task-rollup', 'track', 'tracker', 'ui-matrix', 'util', 'video-doc', 'waits', 'work', 'wt', 'wt-lease', 'wt-pool', 'wt-sync')   # --set essential
AREA_PRINT_LINES = 40   # failure lines printed per area; the log file holds all
FAIL_TEMP_HOURS = 24   # a failed run's pytest temp (0.2-0.6 GB) is kept this long for debugging
def area_print(out_lines, area, cap=AREA_PRINT_LINES):
    """A failed area's failure text as printed lines: each cut to 200 chars, at most cap (None: all), then a pointer to the full logs."""
    shown = [x[:200] for t in out_lines for x in t.splitlines()]
    if cap is None or len(shown) <= cap:
        return shown
    return shown[:cap] + [f'  ... {len(shown) - cap} more line(s) of {area}: its failed-area log or the full: file below (read a range)']


# ---- areas and pick
def area_files(py_root=PYTESTS):
    """{area: [relative test file, ...]}: kitlib/tests/<marker>/test_<name>.py is the area <name> (_ as -; both spellings are tried by area_name)."""
    out = {}
    for m in sorted(os.listdir(py_root)) if osp.isdir(py_root) else []:
        d = osp.join(py_root, m)
        if not osp.isdir(d) or m.startswith(('_', '.')):
            continue
        for f in sorted(os.listdir(d)):
            if f.startswith('test_') and f.endswith('.py'):
                out.setdefault(f[5:-3].replace('_', '-'), []).append(f'kitlib/tests/{m}/{f}')
    return out


def area_of(nodeid_or_classname):
    """The area of a junit classname 'tests.py.crafty.test_params' or a node id 'kitlib/tests/crafty_tests/test_params.py::t'."""
    parts = [p for p in re.split(r'[./]', nodeid_or_classname.replace('\\', '/').split('::')[0]) if p and p != 'py']
    mods = [p for p in parts if p.startswith('test_')]
    return mods[-1][5:].replace('_', '-') if mods else (parts[-1] if parts else '')


def param(key, fallback, kit=KIT):
    """The kit under test's param (crafty/kit_config.kit_param: env, pins, learned, registry default); a kit whose registry lacks
    the key (a test mini kit): fallback."""
    from crafty.kit_config import kit_param
    v = kit_param(kit, key)
    return float(fallback if v is None else v)


def wide_ok(env=None):
    """rule-full-near: a wide run is the idle run's (KIT_TESTS_WIDE=idle), a person's in a terminal (KIT_TESTS_WIDE=1, no CLAUDECODE) or the owner's recorded yes (KIT_DECISION)."""
    env = os.environ if env is None else env
    if env.get('KIT_TESTS_WIDE') == '1' and env.get('CLAUDECODE') and env.get('KIT_DECISION'):
        from bossy.lib import decide
        return decide.full_suite_word(env['KIT_DECISION'])
    return env.get('KIT_TESTS_WIDE') == 'idle' or (env.get('KIT_TESTS_WIDE') == '1' and not env.get('CLAUDECODE'))


def refuse_wide(full, set_, n_areas, marker_run, env=None):
    """rule-full-near: the refusal text of a wide run (--full, --set, a --marker run, more than kitTests.maxAreas areas left to run, a pick too) unless wide_ok, else ''."""
    max_areas = int(param('kitTests.maxAreas', 10))
    if (full or set_ or marker_run or n_areas > max_areas) and not wide_ok(env):
        return (f'kit_tests.py: refused (rule-full-near): {n_areas} area(s) to run; --full, --set, --marker and runs over {max_areas} areas (kitTests.maxAreas) are the '
                'idle run\'s or a person\'s in a terminal. Run them in chunks: kit_tests.py --area <a,b,..> (at most that many each; each counts for the push gate), '
                'or split the change; an owner-asked full run: the coordinator runs kit_tests.py --ask-full (never every area by hand)')
    return ''


def pick(kit=KIT):
    """The impact pick: (areas, why lines, changed, base) from `kitbag.py flow --impact-diff --json`; raises RuntimeError when it fails."""
    kb = osp.join(kit, 'kitlib', 'bossy', 'kitbag.py')
    if not osp.isfile(kb):
        raise RuntimeError('kit_tests.py: no kitlib/bossy/kitbag.py to pick the areas: name them (--area)')
    r = subprocess.run([sys.executable, '-X', 'utf8', kb, 'flow', kit, '--impact-diff', '--json'], capture_output=True, text=True, encoding='utf-8')
    try:
        data = json.loads([ln for ln in r.stdout.splitlines() if ln.strip()][-1])
    except (IndexError, ValueError):
        data = None
    if r.returncode or not data:
        raise RuntimeError(f'kit_tests.py: kitbag.py flow --impact-diff failed (exit {r.returncode}): {(r.stdout + r.stderr).strip()[:200]}')
    return list(data.get('areas') or []), list(data.get('why') or []), data.get('changed'), data.get('base')


def real_smokes(files, py_root=PYTESTS, skip=()):
    """The `smoke` tests (@pytest.mark.smoke, a module pytestmark) of each marker folder a picked file sits in, outside the picked files and skip
    (a reused area's: green on this tree): a change to an area's code runs its wiring smoke too (owner 2026-12-04) -> {area: [node id]}."""
    import ast
    out, slow = {}, bool(os.environ.get('KIT_TESTS_SLOW'))
    for m in sorted({f.split('/')[2] for f in files if f.count('/') >= 3}):
        d = osp.join(py_root, m)
        for f in sorted(os.listdir(d)) if osp.isdir(d) else []:
            rel = f'kitlib/tests/{m}/{f}'
            if not (f.startswith('test_') and f.endswith('.py')) or rel in files or rel in skip:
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


def pytest_args(areas, files, markers, slow, detail, junit, first_fail=False, basetemp='', workers=0):
    """The pytest command line: the area files (or -m markers), xdist by file, junit xml for the result tables; first_fail: -x;
    basetemp: the run's own temp folder (run_temp), never the OS temp's pytest-of-<user>; workers: one per test slot held."""
    args = [sys.executable, '-X', 'utf8', '-m', 'pytest', '-q', '-rfE', '-p', 'no:randomly', f'--junitxml={junit}', '--tb=short', '--dist', 'loadfile',
            '-n', str(workers) if workers else os.environ.get('KIT_TESTS_WORKERS', 'auto')] + (['-x'] if first_fail else []) + ([f'--basetemp={basetemp}'] if basetemp else [])
    if not slow:
        args += ['-m', 'not slow' if not markers else f'({" or ".join(markers)}) and not slow']
    elif markers:
        args += ['-m', ' or '.join(markers)]
    if not markers:
        args += [osp.join(KIT, f) for f in files]
    else:
        args += [PYTESTS]
    return args


def pytest_env(rt, slots, tree, cov=''):
    """The environment of a run's pytest: its own temp, store and test slots."""
    from _kit.proc import pid_start
    from _kit.test_slots import RUN_ENV, run_mark
    return {**{k: v for k, v in os.environ.items() if k not in COV_ENV}, **({'KIT_COV_DIR': cov} if cov else {}),
            'PYTHONPATH': os.pathsep.join(filter(None, [osp.join(KIT, 'kitlib'), PYTESTS, os.environ.get('PYTHONPATH')])),
            'KIT_TESTS_RUNNER': str(os.getpid()), RUN_ENV: run_mark(os.getpid(), pid_start(os.getpid())), 'KIT_TESTS_DONE': osp.join(rt, 'done.txt'),
            'KIT_TESTS_STORE': osp.join(osp.dirname(osp.dirname(rt)), 'kit-test-files'), 'KIT_TESTS_TREE': tree or '', 'KIT_TESTS_SLOTS': os.pathsep.join(slots.dirs) if slots else '',
            'GIT_CEILING_DIRECTORIES': os.pathsep.join(filter(None, [rt, os.environ.get('GIT_CEILING_DIRECTORIES')]))}   # a test's tmp dir never resolves to the kit's repo


def end_children():
    """Ends all this run started and left (a child of a test whose parent is gone too); the shared test mysqld (no mark) stays for the other runs."""
    import psutil
    from _kit import proc, test_slots
    ended = []
    for pid in test_slots.runner_children({'pid': os.getpid(), 'pidStart': proc.pid_start(os.getpid())}):
        with contextlib.suppress(psutil.Error, OSError):
            p = psutil.Process(pid)
            if not (p.name().lower().startswith('mysqld') and test_slots.RUN_ENV not in p.environ()):
                p.kill()
                ended.append(p)
    psutil.wait_procs(ended, timeout=10)   # a killed process lives on for a moment (up to 70 ms seen): its slot is freed next


def run_pytest(args, out, beat=30, limit=6 * 3600, **kw):
    """pytest with a progress line every `beat` s (lesson 2026-12-05: a 45 min run printed nothing); its stdout / stderr kept whole."""
    import threading, types
    from _kit import proc
    proc.children_end_with_me()   # a killed run takes pytest and its workers down: none writes on in a freed test slot
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace', **kw)
    bufs = {'out': [], 'err': []}
    rd = [threading.Thread(target=lambda s, b: b.extend(iter(s.readline, '')), args=(s, bufs[k]), daemon=True) for k, s in (('out', p.stdout), ('err', p.stderr))]
    for t in rd:
        t.start()
    t0, told = time.time(), 0
    try:
        for _ in range(int(limit / beat)):   # a run past 6 h is hung: killed below
            try:
                p.wait(timeout=beat)
                break
            except subprocess.TimeoutExpired:
                if time.time() - t0 < 2 * told:   # each line at twice the time of the last: 5 lines in 10 min, not 20
                    continue
                told = time.time() - t0
                pct = re.findall(r'\[\s*(\d+)%\]', ''.join(bufs['out'][-20:]))
                out(f'  kit-tests: running {int(told)} s' + (f', {pct[-1]} % done' if pct else ''))
        else:
            raise TimeoutError(f'pytest ran past {limit} s: killed (hung)')
    except BaseException:   # Ctrl-C, a hung run: pytest never outlives its slots
        p.kill()
        end_children()
        p.wait(30)
        raise
    finally:
        end_children()   # before its slots are freed
        proc.children_end_with_me(False)
    for t in rd:
        t.join(10)
    return types.SimpleNamespace(returncode=p.returncode, stdout=''.join(bufs['out']), stderr=''.join(bufs['err']))


# ---- slots
class Slots:
    """The run's test slots (_kit/test_slots.py: kitTests.slots machine-wide, one xdist worker each): the land train (branch kit/train) first,
    an agent run up to KIT_TESTS_WORKERS (default: all it may take; a fixed count: one at RAM >= supervise.ramCleanupPct), a wide run alone; queued over
    KIT_TESTS_QUEUE_MINUTES (60) -> QUEUED-SKIP exit 3."""

    def __init__(self, tree, wide):
        self.tree, self.wide, self.held, self.dirs, self.slot, self.par, self.wait = tree, wide, [], [], 0, 1, 0.0

    def take(self, say=print, keep=None, agent=''):
        """Takes the slots for agent (default: its branch); wait: the minutes queued; say: a printed line, keep: one only the log needs (default: printed)."""
        from _kit import test_slots
        branch = head_line()[0]
        kind = 'train' if branch == 'kit/train' else 'wide' if self.wide else 'agent'
        self.par = test_slots.maximum()
        w = os.environ.get('KIT_TESTS_WORKERS', '')
        want = 1 if w == '0' else int(w) if w.isdigit() else self.par   # 0: no xdist, one slot
        ram = ram_used_pct()
        if test_slots.fixed() and ram is not None and ram >= param('supervise.ramCleanupPct', 85):
            want = 1
            say(f'kit-tests: RAM {int(ram)}% used (supervise.ramCleanupPct): 1 slot')
        since, qmax = time.time(), float(os.environ.get('KIT_TESTS_QUEUE_MINUTES') or 60)
        got = test_slots.acquire(kind, want, self.tree, KIT, qmax, say, agent=agent)
        if got is None:
            say(f'kit-tests: QUEUED-SKIP other runs held the test slots {qmax:g} min: nothing ran, rerun later')
            raise SystemExit(3)
        self.held, self.slot = got, got[0]
        self.dirs, self.wait, self.par = [test_slots.slot_dir(s) for s in got], round((time.time() - since) / 60, 1), test_slots.status()['max']
        (keep or say)(f"kit-tests: {kind} run, test slot(s) {','.join(map(str, got))} of {self.par}, queue wait {int(time.time() - since)} s")

    def release(self):
        if self.held:
            from _kit import test_slots
            test_slots.release(self.held)
        self.held = []

    def holders(self):
        from _kit import test_slots
        return test_slots.lines()


def ram_used_pct():
    try:
        import psutil
        return psutil.virtual_memory().percent
    except Exception:
        return None


# ---- run and junit
def parse_junit(xml_path):
    """junit xml -> {area: {'s': seconds, 'pass': n, 'fail': n, 'pending': n, 'checks': [(seconds, 'P'|'F'|'S', name)], 'out': failure text}}.
    The check name is the test name; pending = an xfail or skip."""
    areas = {}
    try:
        root = ET.parse(xml_path).getroot()
    except (OSError, ET.ParseError):
        return areas
    for tc in root.iter('testcase'):
        a = areas.setdefault(area_of(tc.get('classname', '')), {'s': 0.0, 'pass': 0, 'fail': 0, 'pending': 0, 'checks': [], 'out': []})
        secs = float(tc.get('time') or 0)
        a['s'] += secs
        name = tc.get('name', '')
        bad = tc.find('failure') if tc.find('failure') is not None else tc.find('error')
        skipped = tc.find('skipped')
        if bad is not None:
            a['fail'] += 1
            a['checks'].append((secs, 'F', name))
            a['out'].append(f'FAIL {name}\n{(bad.text or bad.get("message") or "").strip()}')
        elif skipped is not None:
            a['pending'] += 1
            a['checks'].append((secs, 'S', name))
        else:
            a['pass'] += 1
            a['checks'].append((secs, 'P', name))
    return areas


# ---- logs and receipts
def logs_dir(kit=KIT):
    from _kit import paths
    return paths.kit_path('logs', create=True, kit=paths.main_clone(kit))


def last_log(kit=KIT):
    """The run's full output, one file per checkout: another worktree's run never replaces it."""
    from _kit import paths
    return osp.join(paths.kit_path('check-logs', create=True, kit=paths.main_clone(kit)), f'{osp.basename(kit)}-kit-tests-last.txt')


def ask_full(kit=KIT):
    """--ask-full: the owner's full-run ask (<cache>/kit-tests-ask.txt, read by kit_admin.weekly_tests) -> the printed line."""
    from _kit import jsonio, paths
    main = paths.main_clone(kit)
    jsonio.write_atomic(osp.join(paths.kit_path('cache', create=True, kit=main), 'kit-tests-ask.txt'),
                        datetime.datetime.now().astimezone().isoformat(timespec='seconds'))
    return (f'asked: the kit\'s full run starts at the next idle supervise beat (after a live run ends); result: '
            f'{osp.join(paths.kit_path("logs", kit=main), "kit-tests-full.txt")} total line, failures as an ACT flag')


def run_temp(kit=KIT, keep=()):
    """A new <main runtime>/tmp/kit-tests/<yyyyMMdd-HHmmss>-<pid>-<x>: the run's pytest --basetemp (tmp/) and junit xml; a passed run removes it,
    a failed run's stays for debugging; kept ones older than FAIL_TEMP_HOURS go here,
    never one of keep (a cut run's coverage still to be built)."""
    from _kit import paths
    root = osp.join(paths.kit_path('tmp', create=True, kit=paths.main_clone(kit)), 'kit-tests')
    os.makedirs(root, exist_ok=True)
    now = time.time()
    for d in [x for x in os.listdir(root) if x not in keep]:
        with contextlib.suppress(OSError):
            if now - osp.getmtime(osp.join(root, d)) > FAIL_TEMP_HOURS * 3600:
                rm_tree(osp.join(root, d))
    kept = sorted((osp.join(root, x) for x in os.listdir(root)), key=osp.getmtime, reverse=True)
    for old in kept[2:]:   # with the new run at most 3, as pytest's own retention; a parallel run's live temp stays
        m = re.match(r'^(\d{8}-\d{6})-(\d+)-', osp.basename(old))
        if osp.basename(old) not in keep and not (m and run_alive(int(m.group(2)), m.group(1))):
            rm_tree(old)
    return tempfile.mkdtemp(prefix=f'{datetime.datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}-', dir=root)   # unique within a second too


def run_alive(pid, stamp):
    """The run's own process: alive and started before its temp folder's stamp (a reused pid starts later)."""
    import psutil
    try:
        return psutil.Process(pid).create_time() <= time.mktime(time.strptime(stamp, '%Y%m%d-%H%M%S')) + 1
    except (psutil.Error, ValueError, OverflowError):
        return False


def prune_fail_logs(directory, keep=20):
    files = sorted((osp.join(directory, f) for f in os.listdir(directory) if osp.isfile(osp.join(directory, f))), key=osp.getmtime, reverse=True)
    for old in files[keep:]:
        with contextlib.suppress(OSError):
            os.remove(old)


def write_fail_log(directory, area, info, run_info):
    """A failed area's log (carry-in kit-testplan-flaky-2): <area>-<yyyyMMdd-HHmmss>-<pid>.txt; the header, slot holders, per-check rows, the output.
    Returns the path; an error returns 'failed area log not written: <msg>' and never fails the run."""
    try:
        os.makedirs(directory, exist_ok=True)
        ram = lambda v: 'not measured' if v is None else f'{int(v)}%'
        head = (f'area {area}: exit {1 if info["fail"] else 0}, {int(info["s"])} s of a {int(run_info["seconds"])} s run, tree {run_info.get("tree") or "unknown"}, '
                f'{"slot %s of %s" % (run_info["slot"], run_info["par"]) if run_info.get("slot") else "no slot"}, RAM {ram(run_info.get("ram_start"))} at start / '
                f'{ram(run_info.get("ram_end"))} at end, KIT_TESTS_SLACK {os.environ.get("KIT_TESTS_SLACK", "")}')
        rows = [f'{s:.1f}\t{r}\t{n}' for s, r, n in info['checks']]
        text = '\n'.join([head, 'slot holders:', *run_info.get('holders', []), 'seconds, result, check:', *rows, 'output:', '\n'.join(info['out'])]) + '\n'
        path = osp.join(directory, f'{area}-{datetime.datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}.txt')
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(text)
        prune_fail_logs(directory)
        return path
    except OSError as e:
        return f'failed area log not written: {e}'


def work_tree(kit=KIT):
    """The tree id of the working files (a temp index: the impact gate's receipt key) and whether the tree is clean."""
    idx = subprocess.run(['git', '-C', kit, 'rev-parse', '--path-format=absolute', '--git-path', 'index'], capture_output=True, text=True).stdout.strip()
    if not idx or not osp.isfile(idx):
        return '', False
    clean = not subprocess.run(['git', '-C', kit, 'status', '--porcelain'], capture_output=True, text=True).stdout.strip()
    tmp = f'{idx}.kit-tests-{os.getpid()}'
    import shutil
    shutil.copyfile(idx, tmp)
    try:
        env = {**os.environ, 'GIT_INDEX_FILE': tmp}
        if subprocess.run(['git', '-C', kit, 'add', '-A'], env=env, capture_output=True).returncode:   # a file it cannot read: the tree is unknown, never the old one
            return '', clean
        return subprocess.run(['git', '-C', kit, 'write-tree'], env=env, capture_output=True, text=True).stdout.strip(), clean
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)


def reusable(tree, areas, kit=KIT):
    """{area: the sha (a dirty checkout: tree <id>) it ran green on}: green on this tree or a tree no change of theirs touches (bossy
    kit_admin.reusable_areas, the push gate's rule); {} when unknown."""
    try:
        from bossy.lib import kit_admin
        src = {}
        ok = kit_admin.reusable_areas(kit, areas, tree, head_line(kit)[0], src) if tree else []
        return {a: str(src[a].get('sha') or '')[:9] or f'tree {str(src[a].get("tree"))[:9]}' for a in ok}
    except Exception:   # no receipts or no bossy lib: every area runs
        return {}


def reused_lines(reused):
    """One line per commit (or tree) the reused areas ran green on: '<n> areas reused as green from <sha>: <names>'."""
    by = {}
    for a, at in reused.items():
        by.setdefault(at, []).append(a)
    return [f'{len(xs)} area{"s" * (len(xs) != 1)} reused as green from {at}: {", ".join(sorted(xs))}' for at, xs in by.items()]


def same_tree_passes(tree, areas, logs=None):
    """The idle essential run's cache: areas whose newest real run (not a reuse) on exactly this tree passed; [] when unknown."""
    if not tree:
        return []
    last = {}
    with contextlib.suppress(OSError):
        with open(osp.join(logs or logs_dir(), 'kit-tests-areas.jsonl'), encoding='utf-8') as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:   # a torn row: skipped, the newer rows still read
                    continue
                if isinstance(r, dict) and r.get('tree') == tree and isinstance(r.get('areas'), dict):
                    last.update({a: v for a, v in r['areas'].items() if a not in (r.get('reused') or [])})
    return [a for a in areas if last.get(a) == 'pass']


def head_line(kit=KIT):
    """(branch, HEAD sha) of the checkout; '' each when git fails."""
    def git(*a):
        return subprocess.run(['git', '-C', kit, 'rev-parse', *a], capture_output=True, text=True).stdout.strip()
    return git('--abbrev-ref', 'HEAD'), git('HEAD')


def tested_hint(sha, branch, areas, clean):
    """One line when this clean HEAD already ran these areas green (the land train reuses that run); '' otherwise."""
    try:
        from bossy.lib import kit_admin
        done = kit_admin.head_passes(sha, branch) if clean and sha else {}
    except Exception:
        return ''
    if not areas or not all(a in done for a in areas):
        return ''
    return f'hint: HEAD {sha[:12]} already ran these {len(areas)} area(s) green ({max(done[a] for a in areas)}): the land train reuses this sha\'s run unless another boarded branch touches an area'


def param_overrides():
    """The KIT_PARAM_* settings of this process: a run under them proves nothing for the defaults (no receipt, no reuse)."""
    return sorted(k for k in os.environ if k.upper().startswith('KIT_PARAM_'))


def write_receipt(logs, tree, clean, branch, state, keep=500, reused=(), sha='', wait=None):
    """One row {at, tree, clean, branch, areas, reused, sha, waitMin}: waitMin the run's queue for test slots; reused areas are copied passes the push gate never counts as a run; sha (a clean
    checkout's HEAD) lets the land train reuse the author's run of the boarded head. Appended; cut to the newest keep rows once over keep + 10 %.
    Under KIT_PARAM_* overrides: no row (gate-os-leases passed with a set slot count and landed red on the default, 2026-12-23)."""
    if param_overrides():
        return
    f = osp.join(logs, 'kit-tests-areas.jsonl')
    rec = json.dumps({'at': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'tree': tree, 'clean': clean, 'branch': branch, 'areas': state,
                      **({'reused': sorted(reused)} if reused else {}), **({'sha': sha} if clean and sha else {}), **({} if wait is None else {'waitMin': wait})}, separators=(',', ':'))
    text = ''
    with contextlib.suppress(OSError):
        with open(f, encoding='utf-8') as fh:
            text = fh.read()
    old = text.splitlines()
    if len(old) < keep + max(1, keep // 10):
        with open(f, 'a', encoding='utf-8', newline='\n') as fh:
            fh.write(('\n' if text and not text.endswith('\n') else '') + rec + '\n')   # a torn last line stays its own line
        return
    with open(f, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('\n'.join((old + [rec])[-keep:]) + '\n')


def record_history(kit, tree, kind, rows):
    """kitbag.py tests record -: one JSON run {tree, kind, areas:[{a, s, x, c:[{n, s, r}]}]}; a failure prints a line, never fails the run."""
    run = {'tree': tree, 'kind': kind, 'areas': rows}
    r = subprocess.run([sys.executable, '-X', 'utf8', osp.join(kit, 'kitlib', 'bossy', 'kitbag.py'), 'tests', 'record', '-'], input=json.dumps(run),
                       capture_output=True, text=True, encoding='utf-8')
    return f'kit-tests: history not recorded: {(r.stdout + r.stderr).strip()}' if r.returncode else ''


def drive_roots():
    roots = {osp.splitdrive(KIT)[0] + os.sep if osp.splitdrive(KIT)[0] else '/', osp.splitdrive(tempfile.gettempdir())[0] + os.sep if osp.splitdrive(tempfile.gettempdir())[0] else '/'}
    return {r: set(os.listdir(r)) for r in roots if osp.isdir(r)}


def root_line(kit=KIT, top=None):
    """The kit root under test (its kitlib leads PYTHONPATH); a WARN when the caller's folder (top: its git top level) is another kit checkout
    (a worktree running the live clone's kit_tests.py tests the live clone: its new tests never ran)."""
    if top is None:
        top = subprocess.run(['git', '-C', os.getcwd(), 'rev-parse', '--show-toplevel'], capture_output=True, text=True, encoding='utf-8').stdout.strip()
    other = top and osp.normcase(osp.abspath(top)) != osp.normcase(osp.abspath(kit)) and osp.isfile(osp.join(top, 'kitlib', 'tests', 'kit_tests.py'))
    return f'root: {kit}' + (f'; WARN your folder is the kit checkout {top}: to test it, run {osp.join(top, "kitlib", "tests", "kit_tests.py")}' if other else '')


# ---- saves: a cut run's finished areas
SAVE_ENV = re.compile(r'(?:KIT_|PYTHON|PYTEST_|NODE_|GIT_|LC_|ANDROID_)|(?:CLAUDECODE|CLAUDE_RUNTIME|JAVA_HOME|GH_HOST|GITLAB_HOST)$')   # with conftest.KEEP_ENV: the env settings a saved pass depends on
SAVE_ENV_NOT = ('KIT_AGENT', 'KIT_RUN')   # who runs it, never what it runs


def file_key(path):
    """'<folder>/test_<name>.py' of a node id or a repo path."""
    return '/'.join(path.replace('\\', '/').split('::')[0].split('/')[-2:])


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
        if report.failed and f not in self.bad:   # any phase, a crashed worker's test too
            self.bad.add(f)
            self.write('!' + f)
        if report.when == 'teardown' and f in self.left:
            self.left[f].discard(report.nodeid)
            if not self.left[f] and f not in self.bad:
                del self.left[f]
                self.write(f)

    def write(self, line):
        with contextlib.suppress(OSError), open(self.file, 'a', encoding='utf-8') as fh:
            fh.write(line + '\n')


class Saves:
    """The areas a run passed so far (<check-logs>/<kit folder>-kit-tests-saved.json, jsonio.write_safe), each written as it ends, so a cut run goes on
    with the rest. A pass counts for the same key only (key_now); a failure is never saved; a broken file or its older copy counts as not run.
    No gate reads this file: an area reaches the receipt only when a run ends, after its folder's smokes (row smoke: they were still open).
    Row cov: a full / set run's raw hits folder ('': capture off), None for a run that never captures."""

    def __init__(self, tree, slow, kit=KIT):
        import shutil
        self.kit, self.slow, self.file = kit, bool(slow), last_log(kit).removesuffix('last.txt') + 'saved.json'
        self.err, self.moved, self.got, self.need, self.open, self.done, self.cov, self.thread = '', False, set(), {}, (), '', None, None
        try:
            tools = [(t, p, *((s.st_size, s.st_mtime_ns) if p and (s := os.stat(p)) else ())) for t in ('git', 'node', 'bash', 'mysqld', 'mysql', 'gh') for p in [shutil.which(t)]]
            packs = [sorted(x for x in os.listdir(p) if x.endswith('.dist-info')) for p in sys.path if osp.basename(p) == 'site-packages' and osp.isdir(p)]
        except OSError:   # an input it cannot read: nothing saved, nothing taken
            tree, tools, packs = '', [], []
        self.fixed = [osp.normcase(osp.abspath(kit)), sys.version, sys.executable, tools, packs]
        self.key = self.key_now(tree)

    def key_now(self, tree):
        """The hash of all a saved pass depends on: checkout, tree, the tracked file names (conftest copy_kit copies only
        those: a new file counts once it is added), --slow, Python and its packages, the tools tests call, env settings, config layers; '' when one cannot be read."""
        import hashlib
        from _kit import config
        from conftest import KEEP_ENV
        try:
            env = sorted((k, v) for k, v in os.environ.items() if (k.upper() in KEEP_ENV or SAVE_ENV.match(k)) and k not in SAVE_ENV_NOT)
            tracked = subprocess.run(['git', '-C', self.kit, 'ls-files', '-z'], capture_output=True, text=True, encoding='utf-8', check=True).stdout
            return hashlib.sha256(json.dumps([tree, tracked, self.slow, self.fixed, env, config.layers(self.kit)], sort_keys=True).encode('utf-8')).hexdigest() if tree else ''
        except (OSError, ValueError, TypeError, subprocess.SubprocessError):
            return ''

    def read(self):
        """{area: {at, smoke, cov}} saved under this run's key; {} for another key and for a cut, broken or unreadable file."""
        from _kit import jsonio
        try:
            data, state = jsonio.read_safe(self.file)
        except OSError:
            return {}
        return data['areas'] if self.key and state == 'ok' and data.get('key') == self.key and isinstance(data.get('areas'), dict) else {}

    def change(self, add=None, drop=()):
        """The file with add's rows and without drop's (another key's rows go too); no row left: removed. A problem is kept in err."""
        from _kit import jsonio, locks
        try:
            with locks.locked(self.file, stale=10):
                rows = {**{a: r for a, r in self.read().items() if a not in drop}, **(add or {})}
                if rows:
                    jsonio.write_safe(self.file, {'key': self.key, 'areas': rows})
                for f in () if rows else (self.file, self.file + '.bak'):
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(f)
        except OSError as e:   # TimeoutError too
            self.err = f'{type(e).__name__}: {e}'

    def start(self, done, need, open_, cov=None):
        """Watches done (DonePlugin's file) and saves each area of need {area: files} as its last file ends; open_: the areas whose folder's smokes run too."""
        import threading
        self.done, self.need, self.open, self.cov, self.stop = done, {a: {file_key(f) for f in fs} for a, fs in need.items()}, open_, cov, threading.Event()

        def loop():
            for _ in range(6 * 3600 * 2):   # as long as run_pytest waits
                if self.stop.wait(0.5):
                    return
                self.sweep()
        self.thread = threading.Thread(target=loop, daemon=True)
        self.thread.start()

    def end(self):
        self.stop.set()
        self.thread.join(60)

    def sweep(self):
        """Saves the areas that ended since the last sweep when the key, read after they ended, is still the run's; one change stops saving for the whole run.
        A failed area loses a pass another run of this checkout saved meanwhile."""
        with contextlib.suppress(FileNotFoundError), open(self.done, encoding='utf-8') as fh:
            files = {x.strip() for x in fh if x.endswith('\n')}
            red = [a for a, fs in self.need.items() if any('!' + f in files for f in fs)]
            if any(a in self.read() for a in red):
                self.change(drop=red)
            ready = [a for a, fs in self.need.items() if a not in self.got and fs <= files]
            if not ready or self.moved or not self.key:
                return
            try:
                self.moved = self.key_now(work_tree(self.kit)[0]) != self.key
            except OSError as e:   # another git process holds the index: tried again at the next sweep
                self.err = f'{type(e).__name__}: {e}'
                return
            if not self.moved:
                at = datetime.datetime.now().astimezone().isoformat(timespec='seconds')
                self.change(add={a: {'at': at, 'smoke': a in self.open, 'cov': self.cov} for a in ready})
                self.got.update(ready)


# ---- coverage: per-check capture (tests.policy.kit; the map: kitbag_tests.py build_map, read_python / read_node)
COV_ENV = ('KIT_COV_DIR', 'KIT_COV_SEG', 'NODE_V8_COVERAGE')   # conftest.py clean_env passes them to a test's child processes
KIT_CODE = re.compile(r'[\\/](?:kitlib[\\/](?!tests[\\/])|skills[\\/])')   # a kit code file (the source or a test's kit copy)


def cov_wanted(kind, env=None):
    """A full / set run (the idle run's) or KIT_TESTS_COVERAGE=1; never with 0, without sys.monitoring or inside another run's capture (a nested run)."""
    env = os.environ if env is None else env
    want = env.get('KIT_TESTS_COVERAGE', '')
    return hasattr(sys, 'monitoring') and not env.get('KIT_COV_DIR') and want != '0' and (kind in ('full', 'set') or want == '1')


def cov_start(kind, rt, out, kit=KIT):
    """The raw hits folder <rt>/cov when this run captures and the kit's policy has an adapter (kitbag.py tests coverage --on), else ''."""
    kb = osp.join(kit, 'kitlib', 'bossy', 'kitbag.py')
    if not cov_wanted(kind) or not osp.isfile(kb) or subprocess.run([sys.executable, '-X', 'utf8', kb, 'tests', 'coverage', '--on'], capture_output=True).returncode:
        return ''
    d = osp.join(rt, 'cov')
    os.makedirs(d, exist_ok=True)
    out('coverage: per-check capture on (tests.policy.kit)')
    return d


class CovPlugin:
    """A capture run's pytest hooks: conftest.py pytest_configure registers it before collection (a test module importing kitbag.py
    would take the monitoring tool id first); every kit function once per check. on: False when the tool id is taken (a debugger)."""

    def __init__(self, d, monitor=True):
        self.dir, self.seen, self.seg, self.n, self.on = d, set(), '', 0, False
        if not monitor or not hasattr(sys, 'monitoring'):
            return
        mon = sys.monitoring
        try:
            mon.use_tool_id(mon.COVERAGE_ID, 'kit-cov')
        except ValueError:
            return

        def hit(code, _off):
            self.seen.add((code.co_filename, code.co_name))
            return mon.DISABLE
        mon.register_callback(mon.COVERAGE_ID, mon.events.PY_START, hit)
        mon.set_events(mon.COVERAGE_ID, mon.events.PY_START)
        self.on = True

    def pytest_runtest_logstart(self, nodeid, location):
        self.n += 1
        self.seg = os.environ['KIT_COV_SEG'] = f'{area_of(nodeid)}.{os.getpid()}{self.n:06d}'   # a child kitbag.py's hits land in this check too
        os.environ['NODE_V8_COVERAGE'] = osp.join(self.dir, 'node', self.seg)
        self.seen.clear()
        if self.on:
            sys.monitoring.restart_events()   # a function the last check ran fires again

    def pytest_runtest_logfinish(self, nodeid, location):
        if self.seg:
            cov_dump(self.dir, self.seg, area_of(nodeid), nodeid.split('::')[-1], self.seen)
            self.seen.clear()


def cov_dump(d, seg, area, name, seen):
    """One check's hits: py-w<pid>.tsv "<seg> <path> <function>" and seg-w<pid>.tsv "<seg> <area> <name>" (the junit name: the history's check id)."""
    name, seen = re.sub(r'[\t\r\n]+', ' ', name), list(seen)   # a copy: the loop's own code still adds hits
    with contextlib.suppress(OSError):
        with open(osp.join(d, f'py-w{os.getpid()}.tsv'), 'a', encoding='utf-8') as fh:
            fh.writelines(f'{seg}\t{f}\t{n}\n' for f, n in seen if KIT_CODE.search(f) and 'site-packages' not in f)   # pytest and stdlib: ~1,000 lines per check
        with open(osp.join(d, f'seg-w{os.getpid()}.tsv'), 'a', encoding='utf-8') as fh:
            fh.write(f'{seg}\t{area}\t{name}\n')


def cov_build(cov, tree, out, kit=KIT):
    """The map from this run's hits (kitbag.py tests coverage --build): its areas' checks replaced, the rest kept."""
    r = subprocess.run([sys.executable, '-X', 'utf8', osp.join(kit, 'kitlib', 'bossy', 'kitbag.py'), 'tests', 'coverage', '--build', cov, '--tree', tree or ''],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    out(([x for x in (r.stdout + r.stderr).splitlines() if x.strip()] or [f'tests coverage: exit {r.returncode}'])[-1])


# ---- main
def run_chunks(areas, o, out, runner=None):
    """An impact pick over kitTests.maxAreas: --area runs of at most that many areas, in turn (each counts for the push gate); -> the first non-zero exit, else 0.
    A red chunk does not stop the pick: every chunk runs, then one list of all failures; a run without a result (queued, files changed, usage) stops it.
    A red real smoke stays red for its folder's areas in the later chunks (--smoke-red): their own pass never replaces it in the receipt."""
    n, runner = max(1, int(param('kitTests.maxAreas', 10))), runner or run
    flags = [f for f, on in (('--slow', o.slow), ('--detail', o.detail), ('--no-reuse', o.no_reuse)) if on] + (['--agent', o.agent] if getattr(o, 'agent', '') else [])
    chunks = [areas[i:i + n] for i in range(0, len(areas), n)]
    first, smoked, red, smoke_red, tree = 0, False, [], [], work_tree()[0]
    for i, chunk in enumerate(chunks, 1):
        out(f'chunk {i} of {len(chunks)} (kitTests.maxAreas {n}): {",".join(chunk)}')
        seen = []
        smoke = '' if smoked else ','.join(areas)   # the pick's real smokes once (each chunk ran them: 54-69 s kit copies twice)
        code = runner(['--area', ','.join(chunk), '--smoke', smoke, *(['--tree', tree] if tree else []), *(['--smoke-red', ','.join(smoke_red)] if smoke_red else []), *flags], lambda s, seen=seen: (seen.append(str(s)), out(s))[1])
        smoked = smoked or not any(re.match(r'0 failure\(s\) in 0 area\(s\), \d+ reused', x) for x in seen)   # a chunk all reused meanwhile ran none: the next one does
        first = first or code
        red += [x for x in seen if re.match(r'  \[[\w-]+\] |TEST-(MYSQLD|ROOT) |== .*(no test result|real smoke .* failed)', x)]
        names = [m[1] for x in seen if (m := re.match(r'== ([\w-]+) real smoke .* failed', x))]
        if names:
            have = area_files()
            smoke_red = smoke_areas([f for a in names for f in have.get(a, [])], areas, have)
        if code not in (0, 1):
            if i < len(chunks):
                out(f'stopped: exit {code} in chunk {i}; not run: {",".join(a for c in chunks[i:] for a in c)}')
            break
    if red:
        out(f'All failures of the {len(chunks)} chunks:')
        for x in red:
            out(x)
    return first


def run(argv=None, out=print):
    """One run: returns the exit code (see the header); --slow's KIT_TESTS_SLOW is restored after (an in-process caller must not leak it).
    The land train and the idle run test the defaults: the KIT_PARAM_* of the shell that started them are off for the run."""
    before = os.environ.get('KIT_TESTS_SLOW')
    own = param_overrides()
    off = {k: os.environ.pop(k) for k in own} if own and (os.environ.get('KIT_TESTS_WIDE') == 'idle' or head_line()[0] == 'kit/train') else {}
    try:
        return _run(argv, out)
    finally:
        os.environ.update(off)
        if before is None:
            os.environ.pop('KIT_TESTS_SLOW', None)
        else:
            os.environ['KIT_TESTS_SLOW'] = before


def _run(argv, out):
    import argparse
    ap = argparse.ArgumentParser(prog='kit_tests.py', add_help=True)
    ap.add_argument('--area', action='append', default=[])
    ap.add_argument('--marker', action='append', default=[])
    ap.add_argument('--set', dest='set_', choices=['essential', 'extended', 'all'], default='')
    ap.add_argument('--full', action='store_true')
    ap.add_argument('--slow', action='store_true')
    ap.add_argument('--detail', action='store_true')
    ap.add_argument('--detached', action='store_true')
    ap.add_argument('--ask-full', action='store_true')
    ap.add_argument('--agent', default='')   # whose wake row the run's end writes (__main__)
    ap.add_argument('--no-reuse', action='store_true')   # a flake proof: every area runs, no green receipt reused (the gate's rule unchanged)
    ap.add_argument('--mutants', default='')   # a spec file: mutants.py
    ap.add_argument('--smoke', default=None, help=argparse.SUPPRESS)   # run_chunks: an --area chunk of a pick; the areas whose real smokes it runs ('': none)
    ap.add_argument('--tree', default='', help=argparse.SUPPRESS)   # run_chunks: the tree the pick started on (its real smokes ran there only)
    ap.add_argument('--smoke-red', default='', help=argparse.SUPPRESS)   # run_chunks: the areas an earlier chunk's red smoke fails
    try:
        o = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if o.ask_full:
        out(ask_full())
        return 0
    if o.mutants:
        import mutants
        return mutants.run(o.mutants, out, o.agent, [a for x in o.area for a in x.split(',') if a], o.slow)
    kept = []   # lines only the last_log file holds (--detail: printed too)

    def keep(line):
        kept.append(line)
        if o.detail:
            out(line)
    if o.slow:
        os.environ['KIT_TESTS_SLOW'] = '1'
    if o.smoke is None:   # a chunk of a pick: printed once by the pick
        root = root_line()
        (out if 'WARN' in root else keep)(root)
        if param_overrides():
            out(f'NO-RECEIPT this run has {", ".join(param_overrides())}: it proves nothing for the defaults (push gate, reuse, land train); unset, then run again')
    have = area_files()
    full = o.full or 'all' in o.area or o.set_ == 'all' or (bool(os.environ.get('KIT_TESTS_FULL')) and not o.area and not o.set_ and not o.marker)
    named = [a for x in o.area for a in x.split(',') if a]
    markers = [m for x in o.marker for m in x.split(',') if m]
    from conftest import AREAS   # the folder markers
    unknown_marker = [m for m in markers if m not in AREAS]
    if unknown_marker:
        out(f'kit_tests.py: unknown marker(s) {", ".join(unknown_marker)}; known: {", ".join(AREAS)}')
        return 2
    if o.set_ and named:
        out('kit_tests.py: --set and --area are exclusive')
        return 2
    msg = refuse_wide(full, o.set_, 0, bool(markers))   # an area count is checked after reuse
    if msg:
        out(msg)
        return 2
    kind = 'full' if full else 'set' if o.set_ else 'area' if named or markers else 'pick'
    if full:
        areas = sorted(have)
    elif o.set_:
        areas = sorted(a for a in have if (a in EXTENDED) == (o.set_ == 'extended'))   # an unlisted area runs as essential
    elif named:
        areas = named
    elif markers:
        areas = sorted(a for a, fs in have.items() if any(osp.basename(osp.dirname(f)).removesuffix('_tests') in markers for f in fs))   # bossy_tests/ = marker bossy
    else:
        try:
            areas, why, changed, base = pick()
        except RuntimeError as e:
            out(str(e))
            return 2
        for w in why:
            (out if re.match(r'WARN |NO OWN AREA |GAP |RENAME ', w) else keep)(f'  {w}')
        out(f'areas: kitbag.py flow --impact-diff picked {len(areas)} for {changed} changed file(s) since {base}' + (f': {fmt.names(areas)}' if areas else ''))
        if len(areas) > 6:
            keep(f'  {",".join(areas)}')
        if not areas:
            out('no area tests what changed: nothing to run')
            return 0
    unknown = [a for a in areas if a not in have]
    if kind == 'area' and unknown:
        out(f'kit_tests.py: unknown area(s) {", ".join(unknown)}; known: {", ".join(sorted(have))}')
        return 2
    for a in unknown:
        out(f'== {a}: no kitlib/tests file')
    areas = [a for a in areas if a in have]
    if not areas:
        out('no area file to run')
        return 0
    started = time.time()
    tree, clean = work_tree()
    if o.tree and tree != o.tree:
        out('TREE-MOVED the working files changed since the pick started: this chunk did not run; rerun once the edits stop')
        return 5
    branch, sha = head_line()
    hint = tested_hint(sha, branch, areas, clean)
    if hint:
        out(hint)
    narrow = kind in ('pick', 'area')   # the idle run's wide runs run every area to its end; its essential set skips exact repeats only
    reused = {} if o.no_reuse or param_overrides() else reusable(tree, areas) if narrow else {a: f'tree {tree[:9]}' for a in same_tree_passes(tree, areas)} if kind == 'set' else {}
    for x in reused_lines(reused):
        kept.append(x)
        out(x)
    picked = areas = [a for a in areas if a not in reused]
    saves = Saves(tree, o.slow)
    wide_cov = cov_wanted(kind)
    saved = {} if o.no_reuse or markers else {a: r for a, r in saves.read().items() if a in areas   # -m runs whole folders
                                              and (not wide_cov or r.get('cov') == '' or osp.isdir(r.get('cov') or ''))}   # a full / set run: with its coverage only
    covs = sorted({r['cov'] for r in saved.values() if wide_cov and r.get('cov')})
    areas = [a for a in areas if a not in saved]
    msg = refuse_wide(False, '', len(areas), False) if narrow else ''
    if msg and kind == 'pick':   # the refusal's own advice, done here (6x friction: agents split picks by hand)
        with contextlib.suppress(OSError), open(last_log(), 'w', encoding='utf-8') as fh:   # the chunks add their rows
            fh.write('\n'.join(kept) + '\n')
        return run_chunks(picked, o, out)   # each chunk takes its own saved areas
    if msg:
        out(msg)
        return 2
    if saved:
        out(f'from the save, not run now: {len(saved)} area(s) a cut run passed on this same tree and settings: ' + ', '.join(f'{a} ({r.get("at")})' for a, r in saved.items())
            + f'; running now: {",".join(areas) or "no area"}')
    files = sorted({f for a in areas for f in have[a]})
    if o.smoke is not None:
        smokes = real_smokes(sorted({f for a in o.smoke.split(',') if a in have for f in have[a]}))
    else:
        owed = picked if kind == 'pick' else [a for a, r in saved.items() if r.get('smoke') is not False]   # --area after a cut pick: its saved areas' smokes are still open
        smokes = real_smokes({f for a in owed for f in have[a]}, skip={f for a in [*reused, *areas] for f in have[a]}) if owed else {}
    if not areas and not smokes:
        with contextlib.suppress(Exception):
            write_receipt(logs_dir(), tree, clean, branch, {a: 'fail' if a in o.smoke_red.split(',') else 'pass' for a in [*saved, *reused]}, reused=reused, sha=sha)
            saves.change(drop=saved)
        for d in covs:
            cov_build(d, tree, out)
        out(f'0 failure(s) in 0 area(s), {len(reused)} reused' + (f', {len(saved)} from the save' if saved else ''))
        try:
            with open(last_log(), 'w' if o.smoke is None else 'a', encoding='utf-8') as fh:
                fh.write('\n'.join(kept) + '\n')
            out(f'full: {last_log()}')
        except OSError as e:
            out('\n'.join([*kept, f'(not saved: {e})']))
        return 0
    for a, ids in smokes.items():
        keep(f'  real smoke {a}: {len(ids)} test(s) of a picked marker folder (never counted as an area pass)')
    slots = None
    if not os.environ.get('KIT_TESTS_RUNNER_OUTER'):
        slots = Slots(tree, wide=wide_ok())
        slots.take(out, keep, o.agent)
    roots0, ram0 = drive_roots(), ram_used_pct()
    rt = run_temp(keep=[osp.basename(osp.dirname(d)) for d in covs])
    junit = osp.join(rt, 'junit.xml')
    cov = cov_start(kind, rt, out)
    env = pytest_env(rt, slots, tree, cov)
    saves.change(drop=areas)   # a pass never stands while its area runs again
    saves.start(osp.join(rt, 'done.txt'), {a: have[a] for a in areas}, [*smoke_areas([i for ids in smokes.values() for i in ids], areas, have), *o.smoke_red.split(',')], cov if wide_cov else None)
    try:
        proc = run_pytest(pytest_args(areas, files + [i for ids in smokes.values() for i in ids], markers, o.slow, o.detail, junit, first_fail=kind == 'pick', basetemp=osp.join(rt, 'tmp'), workers=len(slots.dirs) if slots and os.environ.get('KIT_TESTS_WORKERS') != '0' else 0), out, cwd=KIT, env=env)
    finally:
        saves.end()
        if slots:
            slots.release()
    ram1 = ram_used_pct()
    res = parse_junit(junit)
    fails, state, log_lines, unfinished = 0, {a: 'pass' for a in saved}, [], []
    wall = time.time() - started
    stopped = kind == 'pick' and proc.returncode in (1, 2) and any(r['fail'] for r in res.values())   # -x (xdist: exit 2 Interrupted): the other areas did not finish
    if stopped:   # the smokes may not have run: the saved areas wait in the save
        state = {}
        saves.sweep()
    for a in areas:
        r = res.get(a)
        if stopped and not (r or {}).get('fail'):
            unfinished.append(a)
            continue
        if not r:
            state[a] = 'fail'
            fails += 1
            out(f'== {a} (0 s): no test result (collection error or crash)')
            continue
        bad = r['fail']
        fails += bad
        state[a] = 'fail' if bad else 'pass'
        line = f'== {a} ({int(r["s"])} s): {r["pass"]} passed' + (f', {bad} failed' if bad else '') + (f', {r["pending"]} pending' if r['pending'] else '')
        log_lines += [line, *r['out']]
        if bad or o.detail:   # a green row is only in the log
            out(line)
        if bad or o.detail:
            for x in area_print(r['out'], a, None if o.detail else AREA_PRINT_LINES):
                out(x)
    for a in smokes:
        if stopped and a not in res:
            unfinished.append(f'{a} real smoke')
            continue
        r = res.get(a) or {'s': 0, 'pass': 0, 'fail': 1, 'pending': 0, 'out': ['no test result (collection error or crash)']}
        fails += r['fail']
        log_lines += [f'== {a} real smoke', *r['out']] if r['fail'] else []
        (out if r['fail'] else keep)(f'== {a} real smoke ({int(r["s"])} s): {r["pass"]} passed' + (f', {r["fail"]} failed' if r['fail'] else '')
            + (f', {r.get("pending")} pending' if r.get('pending') else ''))
        for x in area_print(r['out'], a, None if o.detail else AREA_PRINT_LINES) if r['fail'] else []:
            out(x)
        if r['fail']:   # a red smoke fails the picked areas of its folder: the push gate reads the receipt
            for p in smoke_areas(smokes[a], [*saved, *areas] if o.smoke is None else [x for x in o.smoke.split(',') if x in have], have):   # a chunk's smokes: the whole pick's
                state[p] = 'fail'
    state.update({a: 'fail' for a in o.smoke_red.split(',') if a in state})
    unfinished = [a for a in unfinished if a not in state]   # a red smoke failed it: recorded
    held = [a for a in unfinished if a in saves.read()] if stopped else []
    if held:
        out(f'saved (passed before the stop; the next run on this same code takes them): {",".join(held)}')
    if unfinished := [a for a in unfinished if a not in held]:
        out(f'stopped (-x: a check failed first; not recorded, run next time): {",".join(unfinished)}')
    if saves.err:
        out(f'kit-tests: areas not saved ({saves.err}): a cut run would run them again')
    if not stopped and (proc.returncode not in (0, 1) or (not res and proc.returncode)):   # a collection error / usage error of pytest itself
        out((proc.stdout + proc.stderr).strip()[-1500:])
        if proc.returncode not in (0, 1):
            fails += 1
    for dr, before in roots0.items():
        for nw in sorted(set(os.listdir(dr)) - before):
            if not re.match(r'^\$|.*\.sys$', nw):
                out(f'TEST-ROOT {osp.join(dr, nw)}: new at a drive root during this run (a test or another process; a test\'s "<empty>/<name>": build it under tmp_path)')
                fails += 1
    try:
        from mysqld import exit_holder, mysql_home
        if osp.isfile(osp.join(mysql_home(), 'server.json')):
            my = exit_holder(mysql_home(), os.getpid())
            if my['starts'] > 1:
                out(f'TEST-MYSQLD this run started the test mysqld {my["starts"]} times (at most 1: kitlib/tests/mysqld.py)')
                fails += 1
            for sy in my['strays']:
                out(f'TEST-MYSQLD a second kit-test mysqld ran during this run (one at a time machine-wide): {sy.split(" ", 1)[-1]}')
                fails += 1
    except Exception as e:   # no mysql in a run: nothing to stop
        if os.environ.get('KIT_TESTS_DEBUG'):
            out(f'TEST-MYSQLD: {e}')
    failed = [(a, n) for a in areas for (s, r_, n) in (res.get(a) or {'checks': []})['checks'] if r_ == 'F']
    if failed:
        out('Failed checks:')
        for a, n in failed:
            out(f'  [{a}] {n}')
    n_pass, n_wait = (sum(r[key] for r in res.values()) for key in ('pass', 'pending'))
    out(f'{fails} failure(s) in {len(areas)} area(s), {n_pass} passed' + (f', {n_wait} pending' if n_wait else '') + (f', {len(reused)} area(s) reused' if reused else '') + (f', {len(saved)} area(s) from the save' if saved else '')
        + f', {int(wall)} s' + (f' (slot wait {slots.wait:g} min)' if slots else '') + f', tree {tree[:9]}')
    moved = bool(tree) and work_tree()[0] != tree
    if moved:   # the receipt keys results by tree: files edited during the queue or run make them another tree's
        out(f'TREE-MOVED the working files changed since this run read tree {tree[:9]}: no receipt written (push gate, reuse, land train); rerun once the edits stop')
    # logs, receipt, history, failed-area logs (a write problem is a line, never a failed run)
    try:
        logs = logs_dir()
        with open(last_log(), 'w' if o.smoke is None else 'a', encoding='utf-8') as fh:   # --smoke: a chunk of a pick
            fh.write('\n'.join([*kept, *log_lines]) + '\n')
        out(f'full: {last_log()}')
        if tree and not moved:
            write_receipt(logs, tree, clean, branch, {**state, **{a: 'pass' for a in reused}}, reused=reused, sha=sha, wait=slots.wait if slots else None)
            saves.change(drop=state)   # the receipt holds them now
        rows = []
        for a in state:
            if a in saved:   # no run of its own
                continue
            r = res.get(a) or {'s': 0, 'checks': [], 'fail': 1}
            rows.append({'a': a, 's': int(r['s']), 'x': int(state[a] == 'fail'),
                         'c': [{'n': n, 's': round(s, 1), 'r': r_} for s, r_, n in r['checks'] if r_ != 'S']})
        note = record_history(KIT, tree, kind, rows)
        if note:
            out(note)
        for a in state:
            if state[a] == 'fail' and res.get(a):
                p = write_fail_log(osp.join(logs, 'kit-tests-fail'), a, res[a], {'seconds': wall, 'tree': tree, 'slot': slots.slot if slots else 0, 'par': slots.par if slots else 0,
                                                                                    'ram_start': ram0, 'ram_end': ram1, 'holders': slots.holders() if slots else []})
                out(p if p.startswith('failed area log not') else f'failed area log: {p}')
    except Exception as e:
        out(f'kit-tests: logs not written: {type(e).__name__}: {e}')
    if not stopped and proc.returncode in (0, 1):   # -x or a pytest crash: a half run would replace whole areas' map rows
        for d in filter(None, [*covs, cov]):   # the cut run's hits first: this run's areas replace its half ones
            cov_build(d, tree, out)
    if fails:
        out(f'pytest temp kept {FAIL_TEMP_HOURS} h: {rt}')
    else:
        rm_tree(rt)
    return 1 if fails else 5 if moved else 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)   # each line as printed: a queued run into a file showed nothing for ~40 min (KT-flush)
    if os.name != 'nt':   # a stopped run ends its pytest tree first (Windows: children_end_with_me)
        import signal
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    code = run(sys.argv[1:])
    from _kit import wake
    wake.post(next((b for a, b in zip(sys.argv[1:], sys.argv[2:]) if a == '--agent'), ''), 'kit_tests.py', code)   # a background run's end wakes its agent (crew SKILL "Waits")
    sys.exit(code)
