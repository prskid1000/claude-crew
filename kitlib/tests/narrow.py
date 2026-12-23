"""narrow.py: which tests of an area an edit can affect (kit_tests.py's fix loop): each run notes per test what it ran and read, the next
run of the checkout skips the tests whose pass still stands. Whatever it cannot tell makes the area run whole.
Usage: a library: kit_tests.py (plan, merge) and conftest.py (Deps, select); no command line. Exit codes: none.
Store: <check-logs>/<kit folder>-kit-tests-deps.json {key, areas {area: {ids, base, loaded, tests {id: {r, tree, on}}}}}; tree: the tree of
that test's own result; base: noted outside the area's tests. A note: "<file>#<function>" ran, "<file>" read as text, "<folder>/" listed,
"!" started a process, opened a socket or copied a kit file.
A test keeps its pass unless, between that tree and this one: a function it ran changed; its own test function changed; it has a "!" and any
file outside the other areas' tests changed. Whole area: no notes or other settings, a changed shared test file (kitlib/tests/*, pytest.ini),
test-file helper, module-level line, new or removed function in a loaded file, a changed file some test of it read, a new or removed kit
file, a changed function that ran at import, a failed test whose code did not change (a pass then would be a flaky one).
Caches: a function that writes a module variable or container (keeper) lends all that ever ran under it to each test that calls it.
Sections: L19-216 notes · L218-392 plan
"""
import ast, contextlib, dis, functools, json, os, re, subprocess, sys
import os.path as osp

import pytest
# ---- notes: what each test ran and read (one JSON line per test, one per area, in KIT_TESTS_DEPS)
KIT = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))
TOOL = 4   # sys.monitoring: a free id (coverage has its own, CovPlugin)
SPAWNS = ('subprocess.Popen', 'os.system', 'os.exec', 'os.spawn', 'os.posix_spawn', 'os.fork', 'os.startfile', '_winapi.CreateProcess', 'socket.connect')
READS = ('open', 'os.listdir', 'os.scandir', 'os.link', 'os.symlink', 'shutil.copyfile', '_winapi.CopyFile2')   # the path read or copied first
KIT_COPY = ('copy_kit', 'fresh', 'git_kit', 'kit_template', 'module_git_kit', 'origin_clone', 'slot_git', 'slot_kit', 'sync_template',
            '_git_build', '_git_template', '_slot_git_build')   # conftest.py: a copy of the whole kit, any file of it may count
WHERE = re.compile(r'(?i)(?:"[^"]*[\\/]git(?:\.exe)?"|(?:\S*[\\/])?git(?:\.exe)?) (?:-C (?:"[^"]*"|\S+) )?rev-parse ')   # git naming a folder or a commit: no kit file's text counts
MUTATES = {'append', 'add', 'update', 'setdefault', 'extend', 'insert', 'pop', 'clear', 'remove', 'discard'}
KIT_CODE = re.compile(r'[\\/](?:kitlib|skills)[\\/](?!.*site-packages)')   # the source's code or a test's kit copy
OUTSIDE = re.compile(r'<frozen importlib|[\\/]_pytest[\\/]')
_HOOK = {'to': None, 'set': False}   # an audit hook cannot be removed: one per process, pointing at the live plugin


def _audit(event, args):
    if _HOOK['to'] is not None:
        _HOOK['to'].audit(event, args)


@functools.lru_cache(maxsize=None)
def tracked(kit=KIT):
    """{lower-case path: path} of the kit's tracked and new files, and of their folders ('<folder>/')."""
    out = subprocess.run(['git', '-C', kit, 'ls-files', '-z', '-c', '-o', '--exclude-standard'], capture_output=True, text=True, encoding='utf-8', check=True).stdout
    files = {f for f in out.split('\0') if f}
    folders = {f[:i + 1] for f in files for i, c in enumerate(f) if c == '/'}
    return {f.lower(): f for f in files | folders}


@functools.lru_cache(maxsize=None)
def rel_of(path, tail=''):
    """A path in the kit or a test's kit copy -> the kit file (tail '/': the folder) it is, by its longest known ending; '' = none."""
    p = path.replace('\\', '/').lower().rstrip('/')
    if tail and p == KIT.replace('\\', '/').lower():
        return '/'
    parts = p.split('/')
    return next((tracked()[t] for i in range(len(parts)) if (t := '/'.join(parts[i:]) + tail) in tracked()), '')


def unit_of(code):
    """'<function>' or '<class>.<method>' that holds a code object; '' = module-level code."""
    q = code.co_qualname.split('.<locals>')[0]
    return '' if '<' in q else q


def callers(frame):
    """A frame and all that called it."""
    for _ in range(sys.getrecursionlimit() + 1000):
        if frame is None:
            return
        yield frame
        frame = frame.f_back


def copies_kit(code):
    return code.co_name in KIT_COPY and osp.basename(code.co_filename) == 'conftest.py'


class Deps:
    """The pytest hooks of a process that runs tests (conftest.py pytest_configure). on: False without sys.monitoring: no notes, so whole areas."""

    def __init__(self, folder):
        self.dir, self.on, self.test, self.file, self.result, self.used = folder, False, None, None, 'P', set()
        self.base, self.loaded = set(), set()   # outside any test; kit files whose code ran
        self.lent, self.kind, self.again = {}, {}, set()   # keeper code -> all noted under it; code -> kind; keepers of this test
        self.fix, self.making = {}, []   # shared fixture -> its notes; those being made now
        if not hasattr(sys, 'monitoring') or sys.monitoring.get_tool(TOOL):
            return
        tracked()   # its git call is no test's
        mon = sys.monitoring
        mon.use_tool_id(TOOL, 'kit-deps')
        mon.register_callback(TOOL, mon.events.PY_START, self.ran)
        mon.set_events(TOOL, mon.events.PY_START)
        if not _HOOK['set']:
            sys.addaudithook(_audit)
        _HOOK.update(to=self, set=True)
        self.on = True

    def keeper(self, code, globs):
        """'cached' (functools: a later call never enters it), 'keeps' (writes a module variable or container), '' neither; None: no kit code."""
        if code not in self.kind:
            k = None
            if KIT_CODE.search(code.co_filename):
                ops = {i.opname for i in dis.get_instructions(code)}
                held = any(isinstance(globs.get(n), (dict, list, set)) for n in code.co_names)
                k = ('cached' if hasattr(globs.get(code.co_name), 'cache_info') else
                     'keeps' if 'STORE_GLOBAL' in ops or held and ('STORE_SUBSCR' in ops or MUTATES & set(code.co_names)) else '')
            self.kind[code] = k
        return self.kind[code]

    def note(self, what, frame):
        """what counts for the running test (else the base), the shared fixtures being made, and every keeper or import on the stack."""
        (self.base if self.test is None else self.test).add(what)
        for f in self.making:
            f.add(what)
        for f in callers(frame):
            if (k := self.keeper(f.f_code, f.f_globals)) is not None:
                if k == 'cached' or f.f_code.co_name == '<module>':
                    self.base.add(what)
                elif k:
                    self.lent.setdefault(f.f_code, set()).add(what)

    def ran(self, code, _off):
        frame = sys._getframe(1)
        k = self.keeper(code, frame.f_globals)
        if k is not None:
            self.note(code, frame)
            if copies_kit(code):
                self.note('!', frame)
            if k and code not in self.again:   # what it calls fires again under it, also when this test already ran it
                self.again.add(code)
                sys.monitoring.restart_events()
        return sys.monitoring.DISABLE

    def audit(self, event, args):
        if event in SPAWNS:
            if event not in ('subprocess.Popen', '_winapi.CreateProcess') or not WHERE.match(args[1] if isinstance(args[1], str) else ' '.join(map(str, args[1] or ()))):
                self.note('!', sys._getframe(2))
        elif event in READS and isinstance(args[0], (str, bytes, os.PathLike)):
            frame, kit = sys._getframe(2), False
            for f in callers(frame):
                kit = kit or self.keeper(f.f_code, f.f_globals) is not None
                if not kit and OUTSIDE.search(f.f_code.co_filename) or copies_kit(f.f_code):   # an import, pytest printing a failure; a kit copy is noted as '!' (ran)
                    return
            if name := rel_of(osp.abspath(os.fsdecode(args[0]) or '.'), '/' if event in ('os.listdir', 'os.scandir') else ''):
                self.note(name, frame)

    def names(self, whats):
        """Notes as stored: a code object as its '<file>#<function>'."""
        out = set()
        for w in whats:
            if isinstance(w, str):
                out.add(w)
            elif f := rel_of(osp.abspath(w.co_filename)):
                self.loaded.add(f)
                out.add(f'{f}#{unit_of(w)}')
        return sorted(out)

    def write(self, row):
        with open(osp.join(self.dir, f'deps-{os.getpid()}.jsonl'), 'a', encoding='utf-8') as fh:
            fh.write(json.dumps(row, separators=(',', ':')) + '\n')

    def end_file(self):
        """The test file's own row: what was noted outside its tests, and the kit files this process holds."""
        base = self.names(self.base)
        mods = {rel_of(osp.abspath(f)) for m in list(sys.modules.values()) if isinstance(f := getattr(m, '__file__', None), str)} - {''}
        self.write({'file': self.file, 'base': base, 'loaded': sorted(self.loaded | mods)})

    def pytest_collection_finish(self, session):
        if os.environ.get('PYTEST_XDIST_WORKER', 'gw0') == 'gw0':   # each worker has the same list
            self.write({'ids': [i.nodeid for i in session.items] + list(getattr(session.config, '_kit_skipped', ()))})

    def pytest_runtest_logstart(self, nodeid, location):
        f = nodeid.split('::')[0]
        if self.file not in (None, f):
            self.end_file()
        self.file, self.test, self.result, self.used = f, set(), 'P', set()
        self.again.clear()
        sys.monitoring.restart_events()

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_fixture_setup(self, fixturedef, request):
        if fixturedef.scope == 'function':
            return (yield)
        self.fix[id(fixturedef)] = notes = set()
        self.making.append(notes)
        self.again.clear()
        sys.monitoring.restart_events()
        try:
            return (yield)
        finally:
            self.making.remove(notes) if notes in self.making else None

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_teardown(self, item):
        """The fixtures the test used, one it asked for by name at run time too."""
        req = getattr(item, '_request', None)
        self.used = {id(d) for d in getattr(req, '_fixture_defs', {}).values()} | {id(d) for ds in getattr(req, '_arg2fixturedefs', {}).values() for d in ds}

    def pytest_runtest_logreport(self, report):
        if report.failed:
            self.result = 'F'
        elif report.skipped and self.result == 'P':
            self.result = 'S'

    def pytest_runtest_logfinish(self, nodeid, location):
        on, self.test = set(self.test or ()), None
        for i in self.used & set(self.fix):
            on |= self.fix[i]
        seen, todo = set(), [w for w in on if w in self.lent]
        while todo:   # a keeper's store may hold what another keeper ran
            if (k := todo.pop()) not in seen:
                seen.add(k)
                on |= self.lent[k]
                todo += [w for w in self.lent[k] if w in self.lent]
        self.write({'t': nodeid, 'r': self.result, 'on': self.names(on)})

    def pytest_sessionfinish(self, session):
        if self.file:
            self.end_file()
        self.stop()

    def stop(self):
        if self.on:
            _HOOK['to'], self.on = None, False
            sys.monitoring.set_events(TOOL, 0)
            sys.monitoring.free_tool_id(TOOL)


def select(config, items):
    """conftest.py's collection hook: drops the tests whose pass stands (KIT_TESTS_NARROW: {skip, first}) and puts the last run's failed ones first."""
    file = os.environ.pop('KIT_TESTS_NARROW', '')
    if not file:
        return
    with open(file, encoding='utf-8') as fh:
        plan_ = json.load(fh)
    skip, first = set(plan_['skip']), set(plan_['first'])
    config._kit_skipped = [i.nodeid for i in items if i.nodeid in skip]
    items[:] = sorted((i for i in items if i.nodeid not in skip), key=lambda i: i.nodeid not in first)


# ---- smokes: the wiring tests a picked area brings along
def real_smokes(files, py_root=osp.join(KIT, 'kitlib', 'tests'), skip=()):
    """The `smoke` tests (@pytest.mark.smoke, a module pytestmark) of each marker folder a picked file sits in, outside the picked files and skip
    (a reused area's: green on this tree): a change to an area's code runs its wiring smoke too (owner 2026-12-04) -> {area: [node id]}."""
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


# ---- plan: which tests of an area still have to run on this tree
FN = (ast.FunctionDef, ast.AsyncFunctionDef)


def units(src):
    """{function or class.method: its code} of a Python text, '' = all the rest (module level, class bodies, decorated functions but
    tests); None: no parse. Comments and the line numbers of a Sections: map never count, docstrings do."""
    try:
        with contextlib.suppress(ImportError):   # a bare test kit has no bossy
            from bossy.lib.kit_admin import _map_blind
            src = _map_blind(src) if src else src
        tree = ast.parse(src)
    except (SyntaxError, ValueError, TypeError):
        return None
    out = {}

    def put(name, node):
        out[name] = out.get(name, '') + ast.dump(node) + '\n'

    def plain(n):
        return isinstance(n, FN) and not n.decorator_list
    for n in tree.body:
        if plain(n) or isinstance(n, FN) and n.name.startswith('test_') and 'fixture' not in ' '.join(map(ast.unparse, n.decorator_list)):
            put(n.name, n)
        elif isinstance(n, ast.ClassDef):
            for m in filter(plain, n.body):
                put(f'{n.name}.{m.name}', m)
            n.body = [m for m in n.body if not plain(m)]
            put('', n)
        else:
            put('', n)
    return out


class Trees:
    """The files and functions that differ between two trees (git; kept per pair)."""

    def __init__(self, kit=KIT):
        self.kit, self.seen = kit, {}

    def git(self, *a):
        r = subprocess.run(['git', '-C', self.kit, '-c', 'core.quotepath=off', *a], capture_output=True, text=True, encoding='utf-8', errors='replace')
        return None if r.returncode else r.stdout

    def files(self, a, b):
        """[(status, file)]; None when git no longer holds a tree."""
        if (a, b) not in self.seen:
            out = '' if a == b else self.git('diff', '--name-status', '--no-renames', a, b)
            self.seen[a, b] = None if out is None else [tuple(x.split('\t', 1)) for x in out.splitlines() if x]
        return self.seen[a, b]

    def units(self, tree, f):
        if (tree, f) not in self.seen:
            self.seen[tree, f] = units(self.git('show', f'{tree}:{f}'))
        return self.seen[tree, f]

    def changed(self, a, b, f):
        """(changed functions, the new or removed ones, True when anything else changed: module level, no parse)."""
        if (a, b, f) not in self.seen:
            was, now = self.units(a, f), self.units(b, f)
            diff ={n for n in {*was, *now} if was.get(n) != now.get(n)} if was is not None and now is not None else {''}
            both = {n for n in diff if n and n in was and n in now}
            self.seen[a, b, f] = both, diff - both - {''}, '' in diff
        return self.seen[a, b, f]

    def called(self, b, f):
        """Every plain name a file uses (a test function another one calls)."""
        return {x.id for x in ast.walk(ast.parse(self.git('show', f'{b}:{f}') or '')) if isinstance(x, ast.Name)}


def effect(rec, files, a, b, trees):
    """What the change from tree a to b can touch in an area: a set of notes, plus '::<test>' per changed, new or removed test function
    of its own files; or a text: why the whole area runs."""
    diff, out = trees.files(a, b), set()
    if diff is None:
        return 'its last tree is gone'
    notes = {*rec['base'], *(x for t in rec['tests'].values() for x in t['on'])}
    ran = {x.split('#')[0] for x in notes if '#' in x} | {x for x in rec['loaded'] if not x.startswith('kitlib/tests/')}   # the process ran other areas' tests too
    for status, f in diff:
        above = {'/'} | {f[:i + 1] for i, c in enumerate(f) if c == '/'}
        if f in notes or status != 'M' and above & notes:
            return f'{f} is read by a test'
        if re.fullmatch(r'kitlib/tests/[^/]+|(.*/)?pytest\.ini', f):
            if status != 'M' or not f.endswith('.py') or any(trees.changed(a, b, f)):
                return f'{f} changed'
            continue
        if f in files:
            fns, new, rest = trees.changed(a, b, f) if status == 'M' else (set(), set(), True)
            if rest or any(not n.startswith('test_') for n in fns | new) or (fns | new) & trees.called(b, f):
                return f'{f}: more than test functions changed'
            out |= {('::' if n in trees.units(b, f) else 'gone::') + n for n in fns | new}
            continue
        if f.startswith('kitlib/tests/'):   # another area's test
            if any(f == x.split('#')[0] for t in rec['tests'].values() for x in t['on']):
                return f'{f} is imported'
            continue
        out.add('!')
        if status != 'M' and f.startswith(('kitlib/', 'skills/')) and not f.endswith('.md'):
            return f'{f} is new or removed'
        if f.endswith('.py') and f in ran:
            fns, new, rest = trees.changed(a, b, f)
            if rest or new:
                return f'{f}: ' + (f'{min(new)} is new or removed' if new else 'module-level code changed')
            out |= {f'{f}#{n}' for n in fns}
    if hit := sorted(out & set(rec['base'])):
        return 'it starts a process outside its tests' if hit[0] == '!' else f'{hit[0]} runs at import'
    return out


def name_of(tid):
    """The test function of a node id."""
    return tid.split('::')[1].split('[')[0]


def file_of(tid):
    """The repo path of a node id's test file (pytest's ids start at kitlib/tests, its pytest.ini)."""
    return 'kitlib/tests/' + '/'.join(tid.split('::')[0].split('/')[-2:])


def touched(tid, row, what):
    """Whether a change (effect) can affect one test."""
    return bool(what & set(row['on'])) or '::' + name_of(tid) in what


def plan(store, key, areas, tree, trees):
    """({area: {skip: [test ids whose pass stands], first: [failed ids], left: about how many run}}, {area: why it runs whole},
    {area: flaky ids: red once, no change since that touches them: they run each time until one does}). areas: {area: its test files}."""
    out, why, flaky = {}, {}, {}
    for a, files in areas.items():
        rec = (store.get('areas') or {}).get(a)
        if not rec or not key or store.get('key') != key:
            why[a] = 'no notes of a run with these settings'
            continue
        by = {t: effect(rec, files, t, tree, trees) for t in sorted({r['tree'] for r in rec['tests'].values()})}
        if text := next((x for x in by.values() if isinstance(x, str)), ''):
            why[a] = text
            continue
        marks = {x for w in by.values() for x in w}
        ids = [i for i in rec['ids'] if 'gone::' + name_of(i) not in marks]   # a removed test: neither run nor kept
        hit = {i for i in ids if (r := rec['tests'].get(i)) is None or touched(i, r, by[r['tree']])}
        failed = [i for i in ids if (rec['tests'].get(i) or {}).get('r') == 'F']
        flaky[a] = [i for i in ids if i not in hit and (i in failed or rec['tests'][i].get('flaky'))]
        if still := [i for i in failed if i not in hit]:
            why[a] = f'{still[0].split("::")[-1]} failed and nothing it runs changed'
            continue
        hit |= set(flaky[a])
        skip = [i for i in ids if i not in hit]
        if not skip:
            why[a] = 'the change can affect every test'
            continue
        new = {x for x in marks if x.startswith('::')} - {'::' + name_of(i) for i in ids}   # tests the notes do not know yet
        out[a] = {'skip': skip, 'first': failed, 'left': len(hit) + len(new)}
    return out, why, flaky


def merge(store, key, folder, areas, plans, tree, flaky):
    """(the store after a run on tree, the areas whose every collected test now has a pass): per area that ran, the skipped tests' old
    notes and the new ones; a test without a result gets none, so it runs next time."""
    rows = []
    for f in sorted(os.listdir(folder)) if osp.isdir(folder) else []:
        with open(osp.join(folder, f), encoding='utf-8') as fh:
            for line in fh:
                try:
                    rows.append(json.loads(line))
                except ValueError:   # a killed worker's torn line: that test has no result
                    continue
    ids = next((r['ids'] for r in rows if 'ids' in r), [])
    old = (store.get('areas') or {}) if store.get('key') == key else {}
    out, green = dict(old), []
    for a, files in areas.items():
        skip = set((plans.get(a) or {}).get('skip', ()))
        mine = [i for i in ids if file_of(i) in files]
        ends = [r for r in rows if file_of(r.get('file', '')) in files]
        was = out.pop(a, None)
        if not mine or {file_of(i) for i in mine if i not in skip} - {file_of(r['file']) for r in ends}:
            continue   # a crashed or stopped worker: nothing known
        was = was if was and skip else {'base': [], 'loaded': [], 'tests': {}}   # a whole run starts afresh
        tests = {i: was['tests'][i] for i in mine if i in skip}
        tests.update({r['t']: {'r': r['r'], 'tree': tree, 'on': r['on'], **({'flaky': True} if r['t'] in flaky.get(a, ()) else {})} for r in rows if file_of(r.get('t', '')) in files})
        out[a] = {'ids': mine, 'tests': tests, **{k: sorted({x for r in ends for x in r[k]} | set(was[k])) for k in ('base', 'loaded')}}
        if all(tests.get(i, {}).get('r', 'F') != 'F' for i in mine):
            green.append(a)
    return {'key': key, 'areas': out}, green
