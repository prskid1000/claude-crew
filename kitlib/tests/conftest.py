"""Shared fixtures (kitlib/tests/conftest.py in Python): an isolated temp kit, a CLI runner, fake tracker + git host.
Layout (lint NAME-TESTPREFIX): kitlib/<pkg>/[lib|adapters|vendors/]<module>.py -> kitlib/tests/<pkg>_tests/test_<module>[_<topic>].py
(a <pkg> folder would shadow the package under --import-mode=importlib); kitlib/_kit -> core/, kitlib/tests itself -> runner/, skills/<s>/scripts -> <s>_tests/.
A test is test_<unit>_<behaviour>: a feature case, never one per bug (lint TEST-BUGNAME). A file's folder gives its marker (<pkg>_tests -> <pkg>); its basename its area (test_<name> -> <name>, _ as -).
State: in-process tests write only under kit_env / kit; without one, the real kit's .state is a temp folder of the test's own (_own_state) and _live_guard refuses the rest; shared helpers live here or in helpers.py, never per file.
Rule (owner 2026-12-04): logic tests are fake: in-process (kit_env, fake_exe, fake_tracker, fake_host, kit_conf), no child process, kit copy,
git repo or mysqld; `real` tests (@pytest.mark.real) prove the wiring end to end (run / entry, git_kit, mysqld); a few per folder also carry `smoke`.
Lint TEST-REAL refuses a test using run / entry / git_kit / mysqld, a kit copy or a child process (directly or one level down) without the mark. Kit copies come from one template
(kit_template; every file hard-linked into each copy, its .py read-only: never write a kit file in place), never from git per test; kit_tests.py leases each xdist worker a test slot (_kit/test_slots.py): its template, kit copies and git_kit checkout live there across runs (sync_template, slot_git). Every fake answer keeps its contract (kitlib/tests/contracts.py: the same check runs on the real
adapter in runner/test_contracts.py).
Usage: python -X utf8 -m pytest (pytest.ini). Exit codes: pytest's (0 pass, 1 a test failed)."""
import functools, hashlib, json, os, re, shutil, subprocess, sys, tempfile
import os.path as osp

import pytest

from helpers import AUTHOR, borrow_objects, git, rm_tree, runs_again

SRC = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))   # the kit under test
AREAS = {'core': 'kitlib/_kit (folder core)', 'bossy': 'kitlib/bossy: bossy.py, kitbag*.py, lib (folder bossy_tests)',
         'crafty': 'kitlib/crafty (folder crafty_tests)', 'envy': 'kitlib/envy (folder envy_tests)', 'phoney': 'kitlib/phoney (folder phoney_tests)',
         'pokey': 'kitlib/pokey (folder pokey_tests)', 'reversy': 'skills/reversy/scripts (folder reversy_tests)', 'runner': 'kitlib/tests itself: kit_tests.py, mysqld.py, contracts.py (folder runner)'}   # the folder markers (kit_tests.py --marker reads them)
KEEP_ENV = ('SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'PATH', 'PATHEXT', 'COMSPEC', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'PROGRAMFILES',
            'PROGRAMDATA', 'PSMODULEPATH', 'NUMBER_OF_PROCESSORS', 'PROCESSOR_ARCHITECTURE', 'OS', 'LANG', 'PYTHONPATH')


def pytest_configure(config):
    """No test writes into the caller's runtime: CLAUDE_RUNTIME = a session temp folder (fixtures leaked [null] status caches into the live one)."""
    import tempfile
    from _kit import paths
    for area, what in AREAS.items():
        config.addinivalue_line('markers', f'{area}: {what}')
    # flow parses read the source kit's cache, never write one: a git test kit is "live" and wrote 13 MB per run (kitbag_flow page_data)
    os.environ.setdefault('KIT_FLOW_CACHE_RO', paths.kit_path('kit-flow-cache', kit=paths.main_clone(SRC)))
    config._kit_runtime = os.environ['CLAUDE_RUNTIME'] = tempfile.mkdtemp(prefix='kit-tests-rt-')
    paths.state_dir = functools.partial(_own_state, paths.state_dir)
    rt, st = paths.MAP['runtimeDir'] + '/', paths.MAP['stateDir'] + '/'
    _LIVE.update(private=(rt, st), shared=(*(rt + paths.MAP['runtime'][n] for n in ('tmp', 'pyc', 'kit-flow-cache')), st + osp.dirname(paths.MAP['durable']['kit-tests-db']) + '/'))   # shared: the runs' temp and test kits, bytecode, the flow cache (KIT_FLOW_CACHE_RO), the one test mysqld
    GIT_ENV['GIT_TEMPLATE_DIR'] = osp.join(config._kit_runtime, 'git-template')   # a test repo gets an empty hooks/ and info/exclude, not git's hook samples (15% of the files the git-heavy tests made)
    for d in ('hooks', 'info'):
        os.makedirs(osp.join(GIT_ENV['GIT_TEMPLATE_DIR'], d))
    open(osp.join(GIT_ENV['GIT_TEMPLATE_DIR'], 'info', 'exclude'), 'w').close()
    os.environ.update(GIT_ENV)
    os.fsync = lambda fd: None   # as git's above: a test's files need no power-cut safety, each flush wrote 14 KB of NTFS log; a child flushes, a test of the flush counts the calls
    os.environ['GIT_CEILING_DIRECTORIES'] = os.pathsep.join(filter(None, [osp.abspath(config.getoption('basetemp', None) or tempfile.gettempdir()), config._kit_runtime,   # plain pytest too: a test's tmp dir never resolves to the kit's repo
                                                                          os.environ.get('GIT_CEILING_DIRECTORIES')]))
    if hasattr(config, 'workerinput') or not getattr(config.option, 'numprocesses', 0):   # a test's children: a kit copy's path is new each run, its bytecode was never read again (4.8 GB of links and files a day in the shared folder); xdist's workers keep theirs
        os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    from _kit import stops
    stops.TEST_ROOT = (paths.main_clone(SRC), config._kit_runtime)   # the owner's open stops never refuse a test
    os.environ['KIT_TESTS_SNAPSHOT'] = '1'   # in-process supervise: no weekly kit-tests run, no land conductor (kit_admin)
    os.environ.pop('KIT_PRIVATE_READER', None)   # an agent shell's mark (kit_admin.mark_shells)
    os.environ.pop('CLAUDE_CODE_SESSION_ID', None)   # a test never finds the live session's transcript (a fake-clock test hung on it)
    done = os.environ.pop('KIT_TESTS_DONE', '')   # the main process only: neither a worker nor a test's own pytest run inherits it
    if done and not hasattr(config, 'workerinput'):
        from helpers import DonePlugin
        config.pluginmanager.register(DonePlugin(done), 'kit-done')
    if os.environ.get('KIT_COV_DIR') and (hasattr(config, 'workerinput') or not getattr(config.option, 'numprocesses', 0)):   # a capture run's test process (xdist's controller replays logstart)
        from kit_tests import CovPlugin
        config.pluginmanager.register(CovPlugin(os.environ['KIT_COV_DIR']), 'kit-cov')


def pytest_unconfigure(config):
    shutil.rmtree(getattr(config, '_kit_runtime', ''), ignore_errors=True)


_LIVE = {'roots': (), 'on': False, 'hits': [], 'state': '', 'shared': (), 'private': ()}
_GUARDED = {'open': 1, 'os.listdir': 1, 'os.scandir': 1, 'os.mkdir': 1, 'os.rmdir': 1, 'os.remove': 1, 'os.truncate': 1, 'os.rename': 2, 'os.link': 2, 'os.symlink': 2, '_winapi.CopyFile2': 2}   # event -> its path args


def _live_guard(event, args):
    """Audit hook: while a test runs, any write to the real kit (this checkout or its main clone), or only reading its logins file, .state or .runtime,
    raises: test_secret_store wrote to the real one. A log line opens its file through the Windows API, unseen here: its folder's mkdir is caught."""
    n_paths = _GUARDED.get(event, 0) if _LIVE['on'] else 0
    for i, p in enumerate(args[:n_paths]):
        if not isinstance(p, (str, bytes, os.PathLike)):
            continue
        p = os.fsdecode(p).removeprefix('\\\\?\\')
        write = (args[2] or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC) if event == 'open' else \
            event not in ('os.listdir', 'os.scandir') and (event != '_winapi.CopyFile2' or i == 1) and not (event == 'os.mkdir' and osp.isdir(p))   # makedirs(exist_ok) of a folder there: no write
        f = osp.normcase(osp.abspath(p))
        rel = next((f[len(r):].replace(os.sep, '/') + '/' for r in _LIVE['roots'] if f.startswith(r)), '')
        if rel and not rel.startswith(_LIVE['shared']) and '/__pycache__/' not in rel and (write or rel.startswith(_LIVE['private']) or osp.basename(f).startswith('targets.local.')):
            _LIVE['hits'].append(f'{event} {f}')
            raise AssertionError(f'a test reached the real local file {f}: isolate it (kit_env)')


def _own_state(real, kit=None):
    """paths.state_dir in the tests: the real kit's .state -> a folder of the running test's own; a test kit's stays."""
    p = real(kit)
    return _LIVE['state'] if osp.normcase(osp.abspath(osp.dirname(p))) + os.sep in _LIVE['roots'] else p


sys.addaudithook(_live_guard)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    from _kit import paths   # hooks, no fixture: a module or session fixture is guarded too
    _LIVE.update(roots=tuple(osp.normcase(osp.abspath(r)) + os.sep for r in {SRC, paths.main_clone(SRC)}), on=True, hits=[],
                 state=osp.join(item.config._kit_runtime, 'state', hashlib.sha1(item.nodeid.encode('utf-8', 'surrogatepass')).hexdigest()[:12]))


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown(item):
    try:
        res = yield
    finally:
        _LIVE['on'] = False
    assert not _LIVE['hits'], f"real local files reached: {_LIVE['hits'][:3]}"   # kit code may swallow the guard's error
    return res


_RED = pytest.StashKey()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item):
    """A passed test's tmp_path goes at once, its read-only files (git objects) at the run's end: kept, every file took a new NTFS record.
    One that failed in setup, body or teardown (pytest's own tmp_path_retention_policy drops the first and the last) or whose skip counts as a failure keeps it."""
    rep = yield
    if rep.failed or rep.skipped and runs_again(f"{getattr(rep, 'wasxfail', '')} {rep.longrepr}"):
        item.stash[_RED] = True
    if rep.when == 'teardown' and not item.stash.get(_RED, False) and (d := (getattr(item, 'funcargs', None) or {}).get('tmp_path')):
        shutil.rmtree(d, ignore_errors=True)   # never rm_tree: its chmod reaches the kit template through a hard link
    return rep


def restore_exe(real):
    """Every module's run_exe back to the real one."""
    for mod in list(sys.modules.values()):
        if getattr(mod, 'run_exe', real) is not real:
            mod.run_exe = real


@pytest.fixture(autouse=True)
def real_exe():
    """No fake run_exe outlives its test: a module first imported while _kit.proc.run_exe was faked kept the fake, so a later `real` test
    asked a fake gh. Nor does the GH_HOST / GITLAB_HOST that kit code sets for a test's own host."""
    from _kit import proc
    real, hosts = proc.run_exe, {k: os.environ.get(k) for k in ('GH_HOST', 'GITLAB_HOST')}
    yield
    restore_exe(real)
    for k, v in hosts.items():
        os.environ.pop(k, None) if v is None else os.environ.update({k: v})


def pytest_collection_modifyitems(items):
    for it in items:
        area = osp.basename(osp.dirname(str(it.fspath))).removesuffix('_tests')
        if area in AREAS:
            it.add_marker(getattr(pytest.mark, area))


def tracked(src=SRC):
    """git ls-files of the kit (a test kit copies tracked files only, never local or runtime ones)."""
    out = subprocess.run(['git', '-C', src, 'ls-files', '-z'], capture_output=True, text=True, encoding='utf-8', check=True).stdout
    return [f for f in out.split('\0') if f and osp.isfile(osp.join(src, f))]


STORE_DAYS = 2   # an unlinked .py version no run used this long goes (the next run that needs it writes it again)


BLOB_MIN = 100_000   # bytes: a bigger non-.py file (png, json) is linked from the store too, a smaller one copied


def store_link(src, to, store, used=None):
    """to = a hard link of <store>/<sha1 of src>/<name> (read-only, written once per content); False = no link here: the caller copies.
    No .pyc: a kit copy's children keep their bytecode under the copy's own runtime (_kit/__init__ PYC) and never read one beside it."""
    with open(src, 'rb') as fh:
        data = fh.read()
    key = hashlib.sha1(data).hexdigest()
    fin = osp.join(store, key, osp.basename(src))
    try:
        if not osp.isfile(fin):
            os.makedirs(osp.dirname(fin), exist_ok=True)
            tmp = f'{fin}.{os.getpid()}.tmp'
            with open(tmp, 'wb') as out:
                out.write(data)
            try:
                os.link(tmp, fin)   # never replaces: the first writer's file stays
            except FileExistsError:
                pass
            os.remove(tmp)
            os.chmod(fin, 0o444)
        with open(fin, 'rb') as fh:
            if fh.read() != data:
                return False   # a store file changed through a link is never trusted (a run's cleanup makes it writable)
        os.link(fin, to)
    except OSError:
        return False
    if used is not None:
        used.add(key)
    return True


def store_prune(store, used, days=STORE_DAYS):
    """Drop the store's versions no kit copy links, this tree does not hold and no run made in the last `days` days."""
    import time
    for key in os.listdir(store) if osp.isdir(store) else []:
        d = osp.join(store, key)
        try:
            names = os.listdir(d)
            if key in used or time.time() - os.stat(d).st_ctime < days * 86400 or any(os.stat(osp.join(d, n)).st_nlink > 1 for n in names):
                continue
            for n in names:
                os.chmod(osp.join(d, n), 0o666)
                os.remove(osp.join(d, n))
            os.rmdir(d)
        except OSError:
            pass   # another run's file in the making


def _force_remove(p, store=None):
    """p removed, read-only too (a git object, a store link: the store's own file is read-only again, other runs' copies are that same file). Another
    worker removing its link of the file sets it read-only again between our chmod and remove: tried again for 2 s."""
    import time
    fin = osp.join(store, _sha1(p), osp.basename(p)) if store and os.stat(p).st_nlink > 1 else ''
    for i in range(41):
        os.chmod(p, 0o666)
        try:
            os.remove(p)
            break
        except PermissionError:
            if i == 40:
                raise
            time.sleep(0.05)
    if fin and osp.isfile(fin):
        os.chmod(fin, 0o444)


def copy_kit(dest, prefixes=None, src=SRC, store=None, used=None):
    """Tracked files (under prefixes, default all) into dest; the new kitlib/_kit and entry .py even when not yet committed.
    store: a .py or a big file is linked from it (store_link), never copied; a file dest already holds with these bytes stays as it is
    (a slot's template of an earlier run), any other goes with the folders left empty."""
    files = set(tracked(src))
    for root, _, names in os.walk(osp.join(src, 'kitlib')):
        files |= {osp.relpath(osp.join(root, n), src).replace('\\', '/') for n in names if n.endswith('.py') and '__pycache__' not in root}
    files = {f for f in files if not prefixes or f.startswith(tuple(prefixes))}
    for f in sorted(files):
        frm, to = osp.join(src, f), osp.join(dest, f)
        with open(frm, 'rb') as fh:
            data = fh.read()
        if re.match(r'^agents/[^/]+\.md$', f):   # Copy-TestSourceFile: a live kit's rendered grants (kittools smudge) never reach a test copy
            data = clean_agent_text(data.decode('utf-8')).encode('utf-8')
        if osp.isfile(to):
            with open(to, 'rb') as fh:
                if fh.read() == data:
                    continue
            _force_remove(to, store)   # never written in place: a link is the store's own file
        elif osp.isdir(to):
            rm_tree(to)
        os.makedirs(osp.dirname(to), exist_ok=True)
        if not (store and (f.endswith('.py') or len(data) >= BLOB_MIN) and store_link(frm, to, store, used)):
            with open(to, 'wb') as out:
                out.write(data)
            shutil.copystat(frm, to)
    return dest


def sync_template(dest, prefixes, store=None, used=None, src=SRC):
    """dest = the pristine kit copy of this source: copy_kit, and what the source has no more removed; .py read-only (hard-link sources)."""
    if osp.isdir(dest):
        names = set(tracked(src)) | {osp.relpath(osp.join(r, n), src).replace('\\', '/') for r, _, ns in os.walk(osp.join(src, 'kitlib')) for n in ns if n.endswith('.py')}
        for root, ds, ns in os.walk(dest, topdown=False):
            for n in ns:
                if osp.relpath(osp.join(root, n), dest).replace('\\', '/') not in names:
                    _force_remove(osp.join(root, n), store)
            if root != dest and not os.listdir(root):
                os.rmdir(root)
    copy_kit(dest, prefixes, src, store, used)
    for root, _, ns in os.walk(dest):
        for n in ns:
            if n.endswith('.py') and os.access(osp.join(root, n), os.W_OK):
                os.chmod(osp.join(root, n), 0o444)
    return dest


def _link_or_copy(src, dst, writable=True):
    """A pristine file is hard-linked (no data written; .py read-only, the rest checked after each test: KitTemplate.check), else copied
    with its mtime; writable=False links only read-only files (a legacy side whose scripts write kit files in place)."""
    if writable or not os.access(src, os.W_OK):
        try:
            os.link(src, dst)
            return dst
        except OSError:   # the link limit, another volume
            pass
    return shutil.copy2(src, dst)


def _sha1(p):
    import hashlib
    with open(p, 'rb') as fh:
        return hashlib.sha1(fh.read()).hexdigest()


class KitTemplate:
    """One pristine kit copy (copy_kit once per run, its .py read-only); fresh(dest) = a working copy: linked the first time (.py) or
    copied, then reset to the pristine by a stat manifest (extra files and folders removed, changed ones put back); writable files are
    linked too (rule-minimal-disk: 0.8 MB of .json / .md per kit), their sha1 proves no test wrote one in place (check)."""
    def __init__(self, pristine, writable=True):
        self.dir, self.files, self.dirs, self.sums, self.data = pristine, {}, set(), {}, {}
        self.link = functools.partial(_link_or_copy, writable=writable)
        for root, ds, names in os.walk(pristine):
            rel = osp.relpath(root, pristine)
            self.dirs.update(osp.normpath(osp.join(rel, d)) for d in ds)
            for n in names:
                r, st = osp.normpath(osp.join(rel, n)), os.stat(osp.join(root, n))
                self.files[r] = (st.st_size, st.st_mtime_ns)
                if not n.endswith('.py'):   # 0.8 MB kept: check puts a written one back
                    with open(osp.join(root, n), 'rb') as fh:
                        self.data[r] = fh.read()
                    self.sums[r] = hashlib.sha1(self.data[r]).hexdigest()

    def touched(self, r):
        """True when pristine r kept its bytes (only its time moved: write_atomic's same-text touch); the manifest takes the new time."""
        p = osp.join(self.dir, r)
        if r not in self.sums or _sha1(p) != self.sums[r]:
            return False
        st = os.stat(p)
        self.files[r] = (st.st_size, st.st_mtime_ns)
        return True

    def check(self):
        """After a test: a pristine file written through a link fails that test and is put back as a new file (later tests stay green;
        fresh relinks the old links, their stat differs)."""
        bad = []
        for r in self.sums:
            p = osp.join(self.dir, r)
            st = os.stat(p)
            if (st.st_size, st.st_mtime_ns) != self.files[r] and not self.touched(r):
                tmp = f'{p}.{os.getpid()}.tmp'
                with open(tmp, 'wb') as fh:
                    fh.write(self.data[r])
                os.replace(tmp, p)
                st = os.stat(p)
                self.files[r] = (st.st_size, st.st_mtime_ns)
                bad.append(r)
        if bad:
            raise AssertionError(f"{', '.join(bad)}: the kit template changed through a hard link (an in-place write of a kit file): write it atomically (temp + replace)")

    def protect(self):
        """Read-only again: a chmod through any link is the pristine's own (one file, many names)."""
        for r in self.files:
            if r.endswith('.py'):
                os.chmod(osp.join(self.dir, r), 0o444)

    def fresh(self, dest):
        if not osp.isdir(dest):
            shutil.copytree(self.dir, dest, copy_function=self.link)   # links and copy2 keep the manifest's mtimes
            return dest
        seen, linked = set(), []

        def drop(fn, p, _e=None):
            if osp.isfile(p):
                linked.append(os.stat(p).st_nlink > 1)
                return _force_remove(p, os.environ.get('KIT_TESTS_STORE'))
            os.chmod(p, 0o666)
            fn(p)
        for root, ds, names in os.walk(dest):
            rel = osp.relpath(root, dest)
            for d in list(ds):
                if osp.normpath(osp.join(rel, d)) not in self.dirs:
                    ds.remove(d)
                    shutil.rmtree(osp.join(root, d), onexc=drop)   # git's read-only objects
            for n in names:
                r, p = osp.normpath(osp.join(rel, n)), osp.join(root, n)
                st = os.stat(p)
                if r not in self.files:
                    drop(os.remove, p)
                elif (st.st_size, st.st_mtime_ns) != self.files[r] or r in self.sums and not osp.samefile(p, osp.join(self.dir, r)):   # an older run's writable link: check() guards only this run's pristine
                    if st.st_nlink > 1 and osp.samefile(p, osp.join(self.dir, r)):
                        if self.touched(r):
                            seen.add(r)
                            continue
                        raise AssertionError(f'{r}: the kit template changed through a hard link (a write or utime of a kit file): fix the writer')
                    drop(os.remove, p)   # never copy2 onto a link: it would write the pristine
                    self.link(osp.join(self.dir, r), p)
                seen.add(r)
        for r in set(self.files) - seen:
            os.makedirs(osp.dirname(osp.join(dest, r)), exist_ok=True)
            self.link(osp.join(self.dir, r), osp.join(dest, r))
        if any(linked):
            self.protect()
        return dest


_TEMPLATES = {}


def _run_root(tmp_path_factory):
    """The session's temp root, shared by every xdist worker (their basetemps are its popen-gw<n> children)."""
    base = tmp_path_factory.getbasetemp()
    return base.parent if os.environ.get('PYTEST_XDIST_WORKER') else base


def _build_once(root, name, build):
    """root/name built by the first worker of the run (an atomic mkdir lock); the others wait for its done marker."""
    import time
    final, lock = osp.join(root, name), osp.join(root, f'{name}.lock')
    try:
        os.mkdir(lock)
    except FileExistsError:
        for _ in range(1800):
            if osp.isfile(osp.join(lock, 'done')):
                return final
            if osp.isfile(osp.join(lock, 'failed')):
                with open(osp.join(lock, 'failed'), encoding='utf-8') as fh:
                    raise RuntimeError(f'{final}: the building worker failed: {fh.read()}')
            time.sleep(0.1)
        raise TimeoutError(f'{final}: another worker never finished building it')
    try:
        build(final)
    except BaseException as e:   # the waiting workers fail at once, not after 180 s each
        with open(osp.join(lock, 'failed'), 'w', encoding='utf-8') as fh:
            fh.write(f'{type(e).__name__}: {e}')
        raise
    open(osp.join(lock, 'done'), 'w').close()
    return final


def kit_template(tmp_path_factory, prefixes=None):
    """The KitTemplate of copy_kit(prefixes). Under kit_tests.py it stays in the worker's test slot across runs, so a run writes only the
    files that changed since the slot's last one (rule-minimal-disk: a new template per run was ~400 links and 120 folders made and
    removed, and unlinked every slot copy's writable files); else built once per session for all workers."""
    key = tuple(prefixes or ())
    if key not in _TEMPLATES:
        name, slot = 'kit-template-' + re.sub(r'\W+', '-', '-'.join(key) or 'all').strip('-'), worker_slot()
        store, used = os.environ.get('KIT_TESTS_STORE') or None, set()   # kit_tests.py names it; plain pytest: copies
        if slot:
            d = sync_template(osp.join(slot, name, '.claude'), prefixes, store, used)
            if store and os.environ.get('PYTEST_XDIST_WORKER', 'gw0') == 'gw0':
                store_prune(store, used)
        else:
            d = osp.join(_build_once(str(_run_root(tmp_path_factory)), name, lambda b: sync_template(osp.join(b, '.claude'), prefixes, store, used)), '.claude')
        _TEMPLATES[key] = KitTemplate(d)
    return _TEMPLATES[key]


def clean_agent_text(text):
    """The filter's clean fallback (kitbag_admin tools_filter): `, mcp__x` grants dropped from the tools line, line endings kept."""
    return re.sub(r'(?m)^(tools:[^\r\n]*?)(?:,\s*mcp__[\w*-]+)+(?=\r?$)', r'\1', text)


GIT_ENV = {'GIT_CONFIG_COUNT': '2', 'GIT_CONFIG_KEY_0': 'maintenance.auto', 'GIT_CONFIG_VALUE_0': 'false',   # _kit/paths.py's own
           'GIT_CONFIG_KEY_1': 'core.fsync', 'GIT_CONFIG_VALUE_1': 'none'}   # a throw-away repo needs no flush per ref and object: each one also flushed the NTFS log


def clean_env(home, extra=None):
    """The child env: system vars only, an own HOME, no KIT_* / CLAUDE_* from the caller (py/conftest.py does the same)."""
    env = {k: v for k, v in os.environ.items() if k.upper() in KEEP_ENV}
    os.makedirs(osp.join(home, 'org'), exist_ok=True)
    env.update(HOME=home, CLAUDE_CONFIG_DIR=home, TEMP=home, TMP=home, PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1', **GIT_ENV,
               KIT_ORG_DIR=osp.join(home, 'org'),
               KIT_SERVE='0', KIT_STORAGE_SCAN='0', KIT_GUARD_BASETOOLS='off', GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@t',
               KIT_TESTS_SNAPSHOT='1',   # a test kit's idle supervise spawns no full kit-tests run, no land conductor
               GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@t', GIT_CEILING_DIRECTORIES=osp.dirname(home))
    from kit_tests import COV_ENV   # a capture run (kit_tests.py coverage): a child's hits count for the running check
    from _kit.test_slots import RUN_ENV   # its test slot stays taken while a child lives
    env.update({k: os.environ[k] for k in (*COV_ENV, RUN_ENV) if os.environ.get(k)}, **(extra or {}))
    return env


KIT_PREFIXES = ['skills/', 'kitlib/', 'ROUTER.md', 'AGENTS.md']


def slot_kit(tpl, slot, dest):
    """Generator: the worker's kit copy `slot` moved to dest (one rename), reset to the template (only changed files), moved back after
    the test (rule-minimal-disk: ~600 links per test were most of a run's NTFS metadata writes); a held slot is copied anew."""
    if osp.isdir(slot):
        try:
            os.rename(slot, dest)
        except OSError:
            pass   # a file still held: fresh copies it
    k = tpl.fresh(dest)
    try:
        yield k
        tpl.check()
    finally:
        try:
            os.rename(dest, slot)
        except OSError:   # a child still holds a file: the next test copies anew
            if osp.isdir(slot):   # a stuck slot (its move in failed): this copy replaces it, or every later test copies
                shutil.rmtree(slot, ignore_errors=True)
                try:
                    os.rename(dest, slot)
                except OSError:
                    pass


def worker_slot():
    """This xdist worker's test slot folder (kit_tests.py leases them: KIT_TESTS_SLOTS, one per worker gw<i>; _kit/test_slots.py), else None."""
    dirs = [d for d in os.environ.get('KIT_TESTS_SLOTS', '').split(os.pathsep) if d]
    m = re.fullmatch(r'gw(\d+)', os.environ.get('PYTEST_XDIST_WORKER', 'gw0'))
    i = int(m.group(1)) if m else 0
    return dirs[i] if i < len(dirs) else None


def _slot_path(tmp_path_factory, name):
    """The worker's reused kit copy: <its test slot>/<name> (kept across runs), else one in this run's temp root."""
    slot = worker_slot()
    if slot:
        os.makedirs(slot, exist_ok=True)   # slot_kit moves the copy back into it after each test
    return osp.join(slot, name) if slot else \
        osp.join(str(_run_root(tmp_path_factory)), f"kit-slot-{os.environ.get('PYTEST_XDIST_WORKER', 'main')}-{name}")


@pytest.fixture
def kit(tmp_path, tmp_path_factory):
    """A temp kit: skills/ + the kit's root files, its own .state / .runtime, no org layer, no local config (the worker's reused copy)."""
    os.makedirs(osp.join(tmp_path, 'home'), exist_ok=True)
    yield from slot_kit(kit_template(tmp_path_factory, KIT_PREFIXES), _slot_path(tmp_path_factory, 'kit'), str(tmp_path / '.claude'))


@pytest.fixture(scope='module')
def module_kit(tmp_path_factory):
    """The kit fixture shared by one test module (its tests see each other's writes): <base>/.claude + <base>/home."""
    base = tmp_path_factory.mktemp('module-kit')
    os.makedirs(base / 'home', exist_ok=True)
    yield from slot_kit(kit_template(tmp_path_factory, KIT_PREFIXES), _slot_path(tmp_path_factory, 'module'), str(base / '.claude'))


@pytest.fixture
def run(kit, tmp_path):
    """run('crafty', 'dir', '-Agent', 'a') -> CompletedProcess of <kit>/skills/<skill>/<skill>.py (text, utf-8)."""
    def _run(skill, *args, stdin=None, env=None, timeout=120):
        return subprocess.run([sys.executable, '-X', 'utf8', osp.join(kit, 'kitlib', skill, f'{skill}.py'), *args], input=stdin,
                              capture_output=True, text=True, encoding='utf-8', timeout=timeout, cwd=str(tmp_path),
                              env=clean_env(str(tmp_path / 'home'), env))
    return _run


@pytest.fixture
def kit_env(tmp_path, monkeypatch):
    """In-process: _kit resolves every path, config and log under a temp kit (no copy: paths only)."""
    import _kit.config, _kit.paths
    k = tmp_path / '.claude'
    (k / 'kitlib' / 'crafty').mkdir(parents=True)
    (k / 'skills' / 'crafty').mkdir(parents=True)   # machine config (kit.local.json) stays under skills/
    for f in ('kit.example.json', 'vocab.json'):   # vocab: tracker status roles
        shutil.copyfile(osp.join(SRC, 'kitlib', 'crafty', f), k / 'kitlib' / 'crafty' / f)
    monkeypatch.setattr(_kit.paths, 'KIT_DIR', str(k))
    monkeypatch.setattr(_kit.paths, 'SKILLS', str(k / 'skills'))   # the logins file: never the real one
    tr, hst, pm, ls = (sys.modules.get(m) for m in ('_kit.tracker', '_kit.host', '_kit.params', '_kit.leases'))   # type, statuses, host and memos are per process: a test starts clean
    if pm:   # a 60 s param state memo of an earlier test (the live .state) beats this kit's
        monkeypatch.setattr(pm, '_MEMO', {})
    if ls:   # 15 s live board / steps / gate memo, keyed without the kit path
        monkeypatch.setattr(ls, 'LIVE_CACHE', {})
    if hst:
        monkeypatch.setattr(hst, '_ST', {'ctx': None, 'warned': False, 'names': None})
        monkeypatch.setattr(hst, 'MEMO', {})
    if tr:
        monkeypatch.setattr(tr, '_ST', {'owner': None, 'me': None, 'statuses': None, 'init': False})
        monkeypatch.setattr(tr, '_MEMO', {})
        monkeypatch.setattr(tr, '_URLS', {})
    monkeypatch.setattr(tempfile, 'tempdir', tempfile.tempdir)   # kitbag, first imported here, points it into this tmp_path: gone for the next test
    monkeypatch.setenv('KIT_ORG_DIR', str(tmp_path / 'org'))
    for v in ('CLAUDE_RUNTIME', 'KIT_AGENT', 'KIT_RUN', 'KIT_SESSION', 'KIT_TRACKER_TYPE', 'KIT_REPORT_TYPE', 'KIT_TRANSCRIPT'):
        monkeypatch.delenv(v, raising=False)
    _kit.config.reload()
    yield str(k)
    _kit.config.reload()


class FakeMiss(AssertionError):
    """A fake asked for a verb it holds no answer for (fail closed: never a silent None)."""


class Fake:
    """A fake adapter: records (verb, args) and answers from a dict verb -> value | callable(a); an explicit None answer is allowed.
    A verb with no answer raises FakeMiss, an answer that breaks its contract (kitlib/tests/contracts.py) raises FakeMiss too; both land in
    .misses: the fixture fails the test even when kit code swallowed the error. ci verbs are 'ci.<verb>'."""
    def __init__(self, kind, answers=None):
        self.kind, self.calls, self.answers, self.misses = kind, [], dict(answers or {}), []

    def verbs(self, prefix=''):
        from contracts import check

        def any_verb(a, verb):
            verb = prefix + verb
            self.calls.append((verb, dict(a)))
            if verb not in self.answers:
                self.misses.append(f'{self.kind} {verb} {dict(a)}')
                raise FakeMiss(f'fake {self.kind}: no answer for verb {verb!r} (args {dict(a)}): set .answers[{verb!r}]')
            ans = self.answers[verb]
            val = ans(a) if callable(ans) else ans
            bad = check(f'ci {verb[3:]}' if verb.startswith('ci.') else f'{self.kind} {verb}', val)
            if bad:
                self.misses += bad
                raise FakeMiss(f'fake {self.kind}: the {verb!r} answer breaks its contract (kitlib/tests/contracts.py): {bad[:3]}')
            return val
        return {'*': any_verb}

    def check(self):
        assert not self.misses, f'fake {self.kind}: verbs without an answer or answers that break their contract: {self.misses[:5]}'


@pytest.fixture
def desk(kit_env, tmp_path, monkeypatch):
    """A session process (pid 1, later 2), a repo as the kitty's worktree, no network."""
    from _kit import proc
    from bossy.lib import board, start, units, util
    from crafty.lib import checkpoint
    dead, me = set(), {'pid': 1}
    monkeypatch.setattr(proc, 'pid_alive', lambda pid, start=None: pid not in dead)
    monkeypatch.setattr(proc, 'holder', lambda: {'holderPid': me['pid'], 'holderStart': ''})
    monkeypatch.setattr(util, 'holder_alive', lambda r: (r.get('holderPid') not in dead) if r.get('holderPid') else None)
    monkeypatch.setattr(start, 'online', lambda: True)
    monkeypatch.setattr(checkpoint.host, 'wip_snapshot', lambda *a: '')
    monkeypatch.setattr(units, 'own_transcript', lambda *a: '')
    d = tmp_path / 'wt'
    d.mkdir()
    (d / 'a.py').write_text('one\ntwo\n', encoding='utf-8')

    def crash_():
        dead.add(me['pid'])
        me['pid'] += 1
        board.set_crashed()
    return type('Desk', (), {'wt': str(d), 'crash': staticmethod(crash_), 'dead': dead, 'me': me})


@pytest.fixture
def fake_tracker(kit_env, monkeypatch):
    """tracker.type fake: _kit.adapters routes every tracker verb here; .answers sets replies, .calls records them; a verb without an answer fails the test."""
    import _kit.adapters
    f = Fake('tracker')   # into the live registry: a vendor that registers during the test stays (a swapped dict lost it: 'tracker none: no such adapter')
    monkeypatch.setitem(_kit.adapters.ADAPTERS.setdefault('tracker', {}), 'fake', f.verbs())
    monkeypatch.setenv('KIT_TRACKER_TYPE', 'fake')
    yield f
    f.check()


@pytest.fixture
def fake_host(kit_env, monkeypatch):
    """gitHost fake: gitHostType 'fake'; every git-host verb ('mr.get') and ci verb ('ci.runs') recorded and answered from .answers;
    a verb without an answer or an answer that breaks its contract fails the test."""
    import _kit.adapters, _kit.host
    f = Fake('git-host')
    monkeypatch.setitem(_kit.adapters.ADAPTERS.setdefault('git-host', {}), 'fake', f.verbs())   # the live registry, as fake_tracker
    monkeypatch.setitem(_kit.adapters.ADAPTERS.setdefault('ci', {}), 'fake', f.verbs('ci.'))
    monkeypatch.setattr(_kit.host, 'host_type', lambda: 'fake')
    yield f
    f.check()


# ---- the tests area (py/conftest.py helpers in Python): git kit copy, GitLab-path host, the one test mysqld, linked kit, local test API
_GIT_TEMPLATES = {}
SLOT_COMMIT_ENV = {**AUTHOR, 'GIT_AUTHOR_DATE': '2026-01-01T00:00:00+0000', 'GIT_COMMITTER_DATE': '2026-01-01T00:00:00+0000'}   # one sha per tree: no new object per reset
SLOT_PRISTINE = ('config', 'info/exclude')   # saved as <name>.slot at build, copied back per reset
SLOT_TRANSIENT = ('index.lock', 'rebase-merge', 'rebase-apply', 'sequencer', 'BISECT_LOG', 'BISECT_START', 'BISECT_TERMS', 'MERGE_HEAD',
                  'MERGE_MSG', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'info/attributes', 'info/sparse-checkout', 'shallow')   # a test's leftovers


def _git(kc, *a, env=None):
    return git(kc, *a, env=env).stdout.strip()


def _git_build(base, push, src=SRC):
    """base/.claude (one commit on main) + the bare base/origin.git (pushed when push): a run's own template outside kit_tests.py."""
    kc = copy_kit(osp.join(base, '.claude'), src=src)
    for a in (['init', '-q', '-b', 'main'], ['add', '-A'], ['commit', '-q', '-m', 'feat: base'],
              ['repack', '-adq']):   # one pack, not ~560 loose objects in every git_kit copy
        _git(kc, *a)
    subprocess.run(['git', 'init', '-q', '--bare', osp.join(base, 'origin.git')], check=True, capture_output=True)
    _git(kc, 'remote', 'add', 'origin', osp.join(base, 'origin.git'))
    if push:
        _git(kc, 'push', '-q', 'origin', 'main')
        _git(kc, 'fetch', '-q', 'origin')


def _slot_git_build(base, objects):
    """<slot>/git: .claude (git init, src's object store as its alternate: no object copied) + the bare origin.git (alternates: both
    stores, a push copies nothing); the pristine config kept as .git/config.slot (written last: its presence = built)."""
    rm_tree(base)
    kc, og = osp.join(base, '.claude'), osp.join(base, 'origin.git')
    subprocess.run(['git', 'init', '-q', '-b', 'main', kc], check=True, capture_output=True)
    subprocess.run(['git', 'init', '-q', '--bare', og], check=True, capture_output=True)
    borrow_objects(kc, objects)
    borrow_objects(og, objects, osp.join(kc, '.git', 'objects'), bare=True)
    _git(kc, 'remote', 'add', 'origin', og)
    for gd in (osp.join(kc, '.git'), og):   # the pristine files a reset puts back (_slot_git_state)
        for f in SLOT_PRISTINE:
            if not osp.isfile(osp.join(gd, f)):   # a git without the default template
                os.makedirs(osp.dirname(osp.join(gd, f)), exist_ok=True)
                open(osp.join(gd, f), 'w').close()
            shutil.copyfile(osp.join(gd, f), osp.join(gd, f + '.slot'))


def _slot_git_state(gd):
    """A slot repo's git dir back to its build: config and info/exclude copied back, hooks and the state a test may leave
    (rebase, merge, bisect, sequencer, a killed index.lock) removed, HEAD on main."""
    import filecmp
    for f in SLOT_PRISTINE:
        if not (osp.isfile(osp.join(gd, f)) and filecmp.cmp(osp.join(gd, f + '.slot'), osp.join(gd, f), shallow=False)):
            shutil.copyfile(osp.join(gd, f + '.slot'), osp.join(gd, f))
    for f in SLOT_TRANSIENT + tuple(osp.join('hooks', h) for h in os.listdir(osp.join(gd, 'hooks')) if not h.endswith('.sample')):
        p = osp.join(gd, f)
        if osp.isdir(p):
            rm_tree(p)
        elif osp.lexists(p):
            _force_remove(p)
    with open(osp.join(gd, 'HEAD'), 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('ref: refs/heads/main\n')


def slot_git(slot, tree, push=False, src=SRC):
    """The slot's git kit reset to tree (rule-minimal-disk: a 12 MB copy per test): git dirs back (_slot_git_state), main = one commit
    of tree (checkout -f writes only files that differ, clean -ffdx drops the rest), other refs and worktrees dropped (the slot's lw
    worktree is kept, detached), origin.git emptied (push: main pushed and fetched), loose objects packed past 200. -> .claude"""
    base = osp.join(slot, 'git')
    kc, og = osp.join(base, '.claude'), osp.join(base, 'origin.git')
    lw = osp.join(base, 'main kit wt', '.claude')
    common = _git(src, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    if not all(osp.isfile(osp.join(gd, f + '.slot')) for gd in (osp.join(kc, '.git'), og) for f in SLOT_PRISTINE):   # not built, or by older code
        _slot_git_build(base, osp.join(common, 'objects'))
    for gd in (osp.join(kc, '.git'), og):
        _slot_git_state(gd)
    try:
        sha = _git(kc, 'commit-tree', tree, '-m', 'feat: base', env=SLOT_COMMIT_ENV)
    except RuntimeError:   # a broken slot (its alternate moved, a torn build): built again once
        _slot_git_build(base, osp.join(common, 'objects'))
        sha = _git(kc, 'commit-tree', tree, '-m', 'feat: base', env=SLOT_COMMIT_ENV)
    _git(kc, 'checkout', '-q', '-f', '-B', 'main', sha)
    for w in _git(kc, 'worktree', 'list', '--porcelain').split('\n\n')[1:]:
        p = w.splitlines()[0][len('worktree '):] if w.strip() else ''
        if p and osp.normcase(osp.normpath(p)) == osp.normcase(osp.normpath(lw)):
            subprocess.run(['git', '-C', lw, 'checkout', '-q', '-f', '--detach'], capture_output=True)   # git_kit.linked puts lw back
        elif p:
            subprocess.run(['git', '-C', kc, 'worktree', 'remove', '-f', '-f', p], capture_output=True)
    for repo in (kc, og):
        drop = [r for r in _git(repo, 'for-each-ref', '--format=%(refname)').splitlines() if r and r != 'refs/heads/main' or repo == og and r]
        if drop:
            subprocess.run(['git', '-C', repo, 'update-ref', '--stdin'], input=''.join(f'delete {r}\n' for r in drop).encode(), check=True, capture_output=True)   # bytes: text mode writes CRLF
    _git(kc, 'clean', '-ffdxq')
    _git(kc, 'worktree', 'prune')
    _git(kc, '-c', 'gc.auto=200', 'gc', '--auto', '--quiet')   # test commits stay loose in a long-lived slot
    if push:
        _git(kc, 'push', '-q', 'origin', 'main')
        _git(kc, 'fetch', '-q', 'origin')
    return kc


def _git_template(tmp_path_factory, push):
    """A run's own git kit template outside kit_tests.py (no test slot): <base>/.claude (one commit on main) + the bare <base>/origin.git."""
    if push not in _GIT_TEMPLATES:
        base = str(tmp_path_factory.mktemp('git-kit-template'))
        _git_build(base, push)
        _GIT_TEMPLATES[push] = base
    return _GIT_TEMPLATES[push]


def _protect_read_only(root):
    """A writable .py / .pyc / git object in the template (another run's cleanup chmods shared links) is read-only again before it is linked."""
    for d, _, names in os.walk(root):
        obj = 'objects' in d.replace('\\', '/').split('/')
        for n in names:
            if (obj or n.endswith(('.py', '.pyc'))) and os.access(osp.join(d, n), os.W_OK):
                os.chmod(osp.join(d, n), 0o444)


@pytest.fixture
def git_kit(tmp_path, tmp_path_factory):
    """New-GitKitCopy: factory git_kit(push=False) -> a kit as a git repo (one commit on main) with the bare origin.git next to it.
    Under kit_tests.py: the worker's test slot checkout reset to the tree under test (slot_git), else a copy of the run's template.
    One per test (the slot holds one). git_kit.linked(main) -> main's linked worktree '<..>/main kit wt/.claude' on branch lw at main's
    HEAD (a slot keeps it across tests, detached and branchless while unused: `worktree list` may show it). Never write a kit .py in place (template links): temp + replace."""
    made, slot, tree = [], worker_slot(), os.environ.get('KIT_TESTS_TREE', '')

    def make(push=False):
        assert not made, 'git_kit: one git kit per test'
        if slot and tree:
            kc = slot_git(slot, tree, push)
        else:
            base = tmp_path / 'gk'
            tpl = _git_template(tmp_path_factory, push)
            _protect_read_only(tpl)
            shutil.copytree(tpl, base, copy_function=functools.partial(_link_or_copy, writable=False))
            kc = str(base / '.claude')
            _git(kc, 'remote', 'set-url', 'origin', str(base / 'origin.git'))
        made.append(kc)
        return kc

    def linked(main):
        lw = osp.join(osp.dirname(main), 'main kit wt', '.claude')
        head = _git(main, 'rev-parse', 'HEAD')
        if osp.isfile(osp.join(lw, '.git')):
            _git(lw, 'checkout', '-q', '-f', '-B', 'lw', head)
            _git(lw, 'clean', '-ffdxq')
        else:
            rm_tree(osp.dirname(lw))
            _git(main, 'worktree', 'add', '-q', '-B', 'lw', lw, head)
        return lw
    make.linked = linked
    return make


@pytest.fixture(scope='module')
def module_git_kit(tmp_path_factory):
    """One git kit for a test module whose tests write kit files in place (a test file with it uses no git_kit: the slot holds one)."""
    slot, tree = worker_slot(), os.environ.get('KIT_TESTS_TREE', '')
    if slot and tree:
        return slot_git(slot, tree)
    base = str(tmp_path_factory.mktemp('module-git-kit'))
    _git_build(base, False)
    return osp.join(base, '.claude')


@pytest.fixture
def gitlab_host(fake_host):
    """py/conftest.py: fake_host answers each host / ci verb from canned GitLab-path answers: gitlab_host(canned) -> the Fake (.calls)."""
    from helpers import gitlab_shim
    verbs = ('mr.get', 'mr.changes', 'mr.list', 'mr.unauto', 'mr.merge', 'mr.url', 'repo.base', 'repo.commit', 'repo.compare', 'ci.runs', 'ci.jobs', 'ci.log')

    def use(canned):
        answer = gitlab_shim(canned)
        for v in verbs:
            fake_host.answers[v] = (lambda a, v=v: answer(v, a))
        return fake_host
    return use


@pytest.fixture(scope='module')
def mysqld():
    """The ONE kit-test mysqld (kitlib/tests/mysqld.py): a started Server (.port, .sql(q)); skipped where mysqld / mysql are not on PATH."""
    from mysqld import have_mysqld, kit_mysql
    if not have_mysqld():
        pytest.skip('never here: mysqld / mysql not on PATH')
    with kit_mysql() as srv:
        yield srv


# ---- area core tests: a vendor CLI faked behind _kit.proc.run_exe, a config layer in place
@pytest.fixture
def fake_exe(monkeypatch):
    """fake_exe('gh', answer) -> calls ['gh <args>']: _kit.proc.run_exe of that program returns answer(args, stdin) (str | (code, out, err)
    | ExeResult); other programs run. Modules that imported run_exe by name get the fake too (the kit runs CLIs only through it).
    A successful answer to a call a CLI contract covers (kitlib/tests/contracts.py CLI) that breaks it fails the test."""
    import _kit.proc as proc
    from contracts import check, cli_contract
    real, fakes, calls, breaks = proc.run_exe, {}, [], []

    def fake_run(exe, args=(), timeout=60, cwd=None, stdin=None, env=None):
        name = re.sub(r'\.(exe|cmd|bat|ps1)$', '', osp.basename(str(exe)), flags=re.I).lower()
        if name not in fakes:
            return real(exe, args, timeout=timeout, cwd=cwd, stdin=stdin, env=env)
        args = [str(a) for a in args]
        calls.append(' '.join([name, *args]))
        r = fakes[name](args, stdin)
        if not isinstance(r, proc.ExeResult):
            code, out, err = r if isinstance(r, tuple) else (0, '' if r is None else str(r), '')
            r = proc.ExeResult(code, out, err)
        contract = cli_contract(name, args)
        if contract and not r.code:
            try:
                bad = check(contract, json.loads(r.out))
            except ValueError:
                bad = [f'{contract}: not JSON: {r.out[:60]!r}']
            breaks.extend(f'{" ".join([name, *args])}: {b}' for b in bad)
        return r
    fake_run.kit_real = real
    for mod in list(sys.modules.values()):   # proc too; a module imported mid-test: `real_exe` gives it the real one back
        if getattr(mod, 'run_exe', None) is real:
            monkeypatch.setattr(mod, 'run_exe', fake_run)

    def add(name, answer):
        fakes[name.lower()] = answer
        return calls
    yield add
    assert not breaks, f'fake_exe answers break their CLI contract (kitlib/tests/contracts.py; record real ones: contracts.py --record): {breaks[:5]}'


@pytest.fixture
def kit_conf(kit_env):
    """kit_conf({...}) writes the temp kit's kit.local.json (kit_env) and reloads config; returns the kit dir."""
    import _kit.config
    import json as _json

    def put(obj):
        with open(osp.join(kit_env, 'skills', 'crafty', 'kit.local.json'), 'w', encoding='utf-8') as fh:
            _json.dump(obj, fh)
        _kit.config.reload()
        return kit_env
    return put


@pytest.fixture(scope='session')
def kitbag():
    """kitlib/bossy/kitbag.py imported in-process (its plugins: kitbag.plugin('<name>'))."""
    from helpers import kit_import_path
    kit_import_path('bossy')
    import kitbag as kb
    return kb


@pytest.fixture
def origin_clone(tmp_path):
    """origin_clone(seed=False) -> (tmp_path/origin.git, tmp_path/kit): a bare origin on main and its clone (author t in its config: the
    code under test commits too); seed: one empty commit pushed and origin/HEAD set."""
    def make(seed=False):
        org, kc = tmp_path / 'origin.git', tmp_path / 'kit'
        git(tmp_path, 'init', '-q', '--bare', '-b', 'main', str(org))
        git(tmp_path, 'clone', '-q', str(org), str(kc))
        for k, v in (('user.name', 't'), ('user.email', 't@t')):
            git(kc, 'config', k, v)
        if seed:
            git(kc, 'commit', '-q', '--allow-empty', '-m', 'init')
            git(kc, 'push', '-q', 'origin', 'main')
            git(kc, 'remote', 'set-head', 'origin', 'main')
        return org, kc
    return make


@pytest.fixture
def failed_task(kit_env, monkeypatch):
    """F1 failed testing with merged w!1; tracker writes recorded; MR states from the dict returned."""
    from _kit import jsonio, tracker
    from crafty.lib import process_gates
    from bossy.lib import track
    st, mrs, sets = {'F1': 'failed testing'}, {'w!1': 'merged'}, []
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'id': i, 'name': 'x', 'status': st.get(i, 'promoted')})
    monkeypatch.setattr(tracker, 'set_status', lambda i, s, back='', dep='': sets.append((i, s, back)) or st.__setitem__(i, s) or 'ok')
    monkeypatch.setattr(track._Track, '_mr_state', staticmethod(lambda r: mrs.get(r, 'opened')))
    monkeypatch.setattr(track._Track, 'set_items', lambda self, i: None)
    monkeypatch.setattr(track, 'task_of_mr', lambda r: '')
    monkeypatch.setattr(process_gates, 'process_gate', lambda *a, **k: {'ok': True})
    monkeypatch.setattr(process_gates, 'task_doc_link', lambda t: True)
    jsonio.update_tracking(lambda t: t['tasks'].update({'F1': {'task': 'F1', 'mrs': ['w!1'], 'onMerged': ['promoted'], 'done': False}}))
    return st, mrs, sets
