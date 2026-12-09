"""Shared fixtures (kitlib/tests/conftest.py in Python): an isolated temp kit, a CLI runner, fake tracker + git host.
Layout (lint NAME-TESTPREFIX): kitlib/<pkg>/[lib|adapters|vendors/]<module>.py -> kitlib/tests/<pkg>_tests/test_<module>[_<topic>].py
(a <pkg> folder would shadow the package under --import-mode=importlib); kitlib/_kit -> core/, kitlib/tests itself -> runner/, compare/ apart.
A test is test_<unit>_<behaviour>. A file's folder gives its marker (<pkg>_tests -> <pkg>); its basename its area (test_<name> -> <name>, _ as -).
State: in-process tests write only under kit_env / kit (never the real .state); shared helpers live here or in helpers.py, never per file.
Rule (owner 2026-12-04): logic tests are fake: in-process (kit_env, fake_exe, fake_tracker, fake_host, kit_conf), no child process, kit copy,
git repo or mysqld; `real` tests (@pytest.mark.real) prove the wiring end to end (run / cli / entry, git_kit, mysqld), a few per area.
Lint TEST-REAL refuses a test using run / cli / entry / git_kit / mysqld without the mark. Kit copies come from one template per run
(kit_template, shared by every xdist worker; every file hard-linked into each copy, its .py / .pyc read-only: never write a kit file in place), never from git per test; git_kit copies from a pool across runs (git_pool_template). Every fake answer keeps its contract (kitlib/tests/contracts.py: the same check runs on the real
adapter in runner/test_contracts.py).
Usage: python -X utf8 -m pytest (pytest.ini). Exit codes: pytest's (0 pass, 1 a test failed)."""
import functools, hashlib, importlib.util, json, os, re, shutil, subprocess, sys
import os.path as osp

import pytest

SRC = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))   # the kit under test
AREAS = {'core', 'bossy', 'crafty', 'envy', 'phoney', 'pokey', 'compare', 'runner'}   # the folder markers (pytest.ini)
KEEP_ENV = ('SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'PATH', 'PATHEXT', 'COMSPEC', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'PROGRAMFILES',
            'PROGRAMDATA', 'PSMODULEPATH', 'NUMBER_OF_PROCESSORS', 'PROCESSOR_ARCHITECTURE', 'OS', 'LANG', 'PYTHONPATH')


def pytest_configure(config):
    """No test writes into the caller's runtime: CLAUDE_RUNTIME = a session temp folder (fixtures leaked [null] status caches into the live one)."""
    import tempfile
    config._kit_runtime = os.environ['CLAUDE_RUNTIME'] = tempfile.mkdtemp(prefix='kit-tests-rt-')
    os.environ['KIT_TESTS_SNAPSHOT'] = '1'   # in-process supervise: no weekly kit-tests run, no land conductor (kit_admin)


def pytest_unconfigure(config):
    shutil.rmtree(getattr(config, '_kit_runtime', ''), ignore_errors=True)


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


def store_link(src, to, store, used=None):
    """to + its .pyc = hard links of <store>/<sha1 of src>/<name>.py[c] (read-only, written once per content): a run's templates write only
    the .py versions no earlier run had (rule-minimal-disk: templates were 73 MB of a median 98 MB run). False = no link here: the caller copies."""
    import hashlib, importlib.util, py_compile
    with open(src, 'rb') as fh:
        data = fh.read()
    key = hashlib.sha1(data).hexdigest()
    py = osp.join(store, key, osp.basename(src))

    def publish(final, make):
        if not osp.isfile(final):
            tmp = f'{final}.{os.getpid()}.tmp'
            make(tmp)
            try:
                os.link(tmp, final)   # never replaces: the first writer's file stays (its .pyc is compiled from it)
            except FileExistsError:
                pass
            os.remove(tmp)
            os.chmod(final, 0o444)

    def write(tmp):
        with open(tmp, 'wb') as out:
            out.write(data)
    pyc = importlib.util.cache_from_source(to)
    try:
        os.makedirs(osp.dirname(py), exist_ok=True)
        publish(py, write)
        with open(py, 'rb') as fh:
            if fh.read() != data:
                return False   # a store file changed through a link is never trusted (a run's cleanup makes it writable)
        publish(py + 'c', lambda tmp: py_compile.compile(py, cfile=tmp, doraise=True))
        os.makedirs(osp.dirname(pyc), exist_ok=True)
        os.link(py + 'c', pyc)
        os.link(py, to)
    except (OSError, py_compile.PyCompileError):
        if osp.isfile(pyc) and not osp.isfile(to):   # half linked (the link limit): the copy compiles its own
            os.chmod(pyc, 0o666)
            os.remove(pyc)
            os.chmod(py + 'c', 0o444)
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


def _force_remove(p):
    os.chmod(p, 0o666)   # read-only: a store link, a git object
    os.remove(p)


def copy_kit(dest, prefixes=None, src=SRC, store=None, used=None, refresh=False):
    """Tracked files (under prefixes, default all) into dest; the new kitlib/_kit and entry .py even when not yet committed.
    store: a .py is linked from it with its .pyc (store_link), never copied. refresh: dest holds an older copy: only a file whose bytes
    differ is written (the old one removed first: its other links keep their version), files gone from the kit removed (.git kept)."""
    files = set(tracked(src))
    for root, _, names in os.walk(osp.join(src, 'kitlib')):
        files |= {osp.relpath(osp.join(root, n), src).replace('\\', '/') for n in names if n.endswith('.py') and '__pycache__' not in root}
    want = set()
    for f in sorted(files):
        if prefixes and not f.startswith(tuple(prefixes)):
            continue
        to = osp.join(dest, f)
        want.add(osp.normcase(osp.normpath(to)))
        os.makedirs(osp.dirname(to), exist_ok=True)
        agent = re.match(r'^agents/[^/]+\.md$', f)
        if refresh and osp.isfile(to):
            with open(osp.join(src, f), 'rb') as a, open(to, 'rb') as b:
                data = a.read()
                if (clean_agent_text(data.decode('utf-8')).encode('utf-8') if agent else data) == b.read():
                    continue
            _force_remove(to)
            pyc = importlib.util.cache_from_source(to)
            if osp.isfile(pyc):
                _force_remove(pyc)
        if agent:   # Copy-TestSourceFile: a live kit's rendered grants (kittools smudge) never reach a test copy
            with open(osp.join(src, f), 'rb') as fh, open(to, 'wb') as out:
                out.write(clean_agent_text(fh.read().decode('utf-8')).encode('utf-8'))
            shutil.copystat(osp.join(src, f), to)
        elif not (store and f.endswith('.py') and store_link(osp.join(src, f), to, store, used)):
            shutil.copy2(osp.join(src, f), to)   # the source's time: a pooled slot's unchanged file matches the next run's template
    for root, ds, names in os.walk(dest, topdown=False) if refresh else ():
        if '.git' in osp.relpath(root, dest).replace('\\', '/').split('/'):
            continue
        for n in names:
            p = osp.join(root, n)
            if osp.normcase(osp.normpath(p)) not in want and '__pycache__' not in p:
                _force_remove(p)
        if root != dest and not os.listdir(root):
            os.rmdir(root)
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
                if not n.endswith(('.py', '.pyc')):   # 0.8 MB kept: check puts a written one back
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
            if r.endswith(('.py', '.pyc')):
                os.chmod(osp.join(self.dir, r), 0o444)

    def fresh(self, dest):
        if not osp.isdir(dest):
            shutil.copytree(self.dir, dest, copy_function=self.link)   # links and copy2 keep the manifest's mtimes
            return dest
        seen, linked = set(), []

        def drop(fn, p, _e=None):
            if osp.isfile(p):
                linked.append(os.stat(p).st_nlink > 1)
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
    """The run's KitTemplate of copy_kit(prefixes): built once per session for all workers, its .py read-only (hard-link sources)."""
    key = tuple(prefixes or ())
    if key not in _TEMPLATES:
        def build(d):
            import compileall
            store, used = os.environ.get('KIT_TESTS_STORE') or None, set()   # kit_tests.py names it; plain pytest: copies, as before
            compileall.compile_dir(copy_kit(osp.join(d, '.claude'), prefixes, store=store, used=used), quiet=2)   # linked .pyc: a child never compiles a module
            if store and not key:   # the whole tree's template knows every version in use
                store_prune(store, used)
            for root, _, names in os.walk(d):
                for n in names:
                    if n.endswith(('.py', '.pyc')):
                        os.chmod(osp.join(root, n), 0o444)
        name = 'kit-template-' + re.sub(r'\W+', '-', '-'.join(key) or 'all').strip('-')
        _TEMPLATES[key] = KitTemplate(osp.join(_build_once(str(_run_root(tmp_path_factory)), name, build), '.claude'))
    return _TEMPLATES[key]


def clean_agent_text(text):
    """The filter's clean fallback (kitbag_admin tools_filter): `, mcp__x` grants dropped from the tools line, line endings kept."""
    return re.sub(r'(?m)^(tools:[^\r\n]*?)(?:,\s*mcp__[\w*-]+)+(?=\r?$)', r'\1', text)


def clean_env(home, extra=None):
    """The child env: system vars only, an own HOME, no KIT_* / CLAUDE_* from the caller (py/conftest.py does the same)."""
    env = {k: v for k, v in os.environ.items() if k.upper() in KEEP_ENV}
    os.makedirs(osp.join(home, 'org'), exist_ok=True)
    env.update(HOME=home, CLAUDE_CONFIG_DIR=home, TEMP=home, TMP=home, PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1',   # kit copies link the template's .pyc
               KIT_ORG_DIR=osp.join(home, 'org'),
               KIT_SERVE='0', KIT_STORAGE_SCAN='0', KIT_GUARD_BASETOOLS='off', GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@t',
               KIT_TESTS_SNAPSHOT='1',   # a test kit's idle supervise spawns no full kit-tests run, no land conductor
               GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@t', GIT_CEILING_DIRECTORIES=osp.dirname(home))
    env.update(extra or {})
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


_SLOTS = {}


def claim_slot(pool, name, tries=64):
    """A kit slot kept across runs under pool (<runtime>/tmp/kit-test-slots): the first free or dead-claimed `<i>-<name>`. A claim
    `<i>-<name>.claim` is published with its owner (pid + start) in one rename; a dead one is renamed away by one taker only; freed at
    exit (a run's slots were ~600 links per worker, deleted on a pass). Unclaimed slots idle STORE_DAYS go (they pin store versions)."""
    import atexit, tempfile, time
    from _kit.proc import pid_alive, pid_start
    os.makedirs(pool, exist_ok=True)

    def live(claim):
        try:
            with open(osp.join(claim, 'owner'), encoding='utf-8') as fh:
                pid, start = fh.read().split()
            return pid_alive(pid, start)
        except (OSError, ValueError):
            return False   # no owner file: never published by this code, or torn
    for n in os.listdir(pool):   # prune: idle slots and a killed claimer's leftovers
        p = osp.join(pool, n)
        try:
            idle = time.time() - os.stat(p).st_mtime
        except OSError:
            continue   # another worker's claim in the making, renamed meanwhile
        if n.endswith(('.new', '.dead')) and idle > 3600 or not n.endswith('.claim') and '.' not in n \
                and not osp.isdir(p + '.claim') and idle > STORE_DAYS * 86400:
            shutil.rmtree(p, onexc=lambda fn, x, _e: (os.chmod(x, 0o666), fn(x)))
    for i in range(tries):
        claim, new = osp.join(pool, f'{i}-{name}.claim'), tempfile.mkdtemp(prefix=f'{i}-{name}.', suffix='.new', dir=pool)
        with open(osp.join(new, 'owner'), 'w', encoding='utf-8') as fh:
            fh.write(f'{os.getpid()} {pid_start(os.getpid())}')
        for _ in range(2):
            try:
                os.rename(new, claim)   # atomic: a claim never exists without its owner
                atexit.register(shutil.rmtree, claim, True)
                slot = osp.join(pool, f'{i}-{name}')
                if osp.isdir(slot):
                    os.utime(slot)   # used this run: the prune keeps it
                return slot
            except OSError:
                if not osp.isdir(claim) or live(claim):
                    break
                try:
                    os.rename(claim, new + '.dead')   # its worker died: one taker wins the rename
                except OSError:
                    break
                shutil.rmtree(new + '.dead', True)
        shutil.rmtree(new, True)
    return None


def _slot_path(tmp_path_factory, name):
    """The worker's slot: pooled across runs under kit_tests.py (KIT_TESTS_STORE's sibling), else one in this run's temp root."""
    if name not in _SLOTS:
        store = os.environ.get('KIT_TESTS_STORE')
        _SLOTS[name] = (store and claim_slot(osp.join(osp.dirname(store), 'kit-test-slots'), name)) or \
            osp.join(str(_run_root(tmp_path_factory)), f"kit-slot-{os.environ.get('PYTEST_XDIST_WORKER', 'main')}-{name}")
    return _SLOTS[name]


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
    tr, hst = sys.modules.get('_kit.tracker'), sys.modules.get('_kit.host')   # type, statuses, host and memos are per process: a test starts clean
    if hst:
        monkeypatch.setattr(hst, '_ST', {'ctx': None, 'warned': False, 'names': None})
        monkeypatch.setattr(hst, 'MEMO', {})
    if tr:
        monkeypatch.setattr(tr, '_ST', {'owner': None, 'me': None, 'statuses': None, 'init': False})
        monkeypatch.setattr(tr, '_MEMO', {})
        monkeypatch.setattr(tr, '_URLS', {})
    monkeypatch.setenv('KIT_ORG_DIR', str(tmp_path / 'org'))
    for v in ('CLAUDE_RUNTIME', 'KIT_AGENT', 'KIT_RUN', 'KIT_SESSION', 'KIT_TRACKER_TYPE', 'KIT_REPORT_TYPE'):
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
def fake_tracker(kit_env, monkeypatch):
    """tracker.type fake: _kit.adapters routes every tracker verb here; .answers sets replies, .calls records them; a verb without an answer fails the test."""
    import _kit.adapters
    f = Fake('tracker')
    monkeypatch.setitem(_kit.adapters.ADAPTERS, 'tracker', {'fake': f.verbs()})
    monkeypatch.setenv('KIT_TRACKER_TYPE', 'fake')
    yield f
    f.check()


@pytest.fixture
def fake_host(kit_env, monkeypatch):
    """gitHost fake: gitHostType 'fake'; every git-host verb ('mr.get') and ci verb ('ci.runs') recorded and answered from .answers;
    a verb without an answer or an answer that breaks its contract fails the test."""
    import _kit.adapters, _kit.host
    f = Fake('git-host')
    monkeypatch.setitem(_kit.adapters.ADAPTERS, 'git-host', {**_kit.adapters.ADAPTERS.get('git-host', {}), 'fake': f.verbs()})
    monkeypatch.setitem(_kit.adapters.ADAPTERS, 'ci', {**_kit.adapters.ADAPTERS.get('ci', {}), 'fake': f.verbs('ci.')})
    monkeypatch.setattr(_kit.host, 'host_type', lambda: 'fake')
    yield f
    f.check()


# ---- the tests area (py/conftest.py helpers in Python): git kit copy, GitLab-path host, the one test mysqld, linked kit, local test API
_GIT_TEMPLATES = {}
GIT_POOL_KEEP = 2   # pooled git templates kept per push value, idle ones pruned to it (a live run's always stay)
GIT_POOL_LOOSE = 500   # a refreshed template past this many loose objects is built anew (each refresh adds a few)


def _git(kc, *a):
    subprocess.run(['git', '-C', kc, *a], check=True, capture_output=True)


def _git_build(base, push, store=None, refresh=False, src=SRC):
    """base/.claude (one commit on main) + the bare base/origin.git (pushed when push); refresh: base holds an older tree: only the changed
    files written, the commit amended (git add rehashes only those) and force-pushed."""
    kc = copy_kit(osp.join(base, '.claude'), src=src, store=store, refresh=refresh)
    ident = ['-c', 'user.name=t', '-c', 'user.email=t@t']
    if refresh:
        _git(kc, 'add', '-A')
        if subprocess.run(['git', '-C', kc, 'diff', '--cached', '--quiet'], capture_output=True).returncode:
            _git(kc, *ident, 'commit', '-q', '--amend', '-m', 'feat: base')
            if push:
                _git(kc, 'remote', 'set-url', 'origin', osp.join(base, 'origin.git'))   # built under another name (<name>.new)
                _git(kc, 'push', '-q', '-f', 'origin', 'main')
                _git(kc, 'fetch', '-q', 'origin')
        return
    for a in (['init', '-q', '-b', 'main'], ['add', '-A'], [*ident, 'commit', '-q', '-m', 'feat: base'],
              ['repack', '-adq']):   # one pack, not ~560 loose objects in every git_kit copy
        _git(kc, *a)
    subprocess.run(['git', 'init', '-q', '--bare', osp.join(base, 'origin.git')], check=True, capture_output=True)
    _git(kc, 'remote', 'add', 'origin', osp.join(base, 'origin.git'))
    if push:
        _git(kc, 'push', '-q', 'origin', 'main')
        _git(kc, 'fetch', '-q', 'origin')


def _rm_tree(p):
    try:
        shutil.rmtree(p, onexc=lambda fn, x, _e: (os.chmod(x, 0o666), fn(x)))
    except OSError:
        pass   # a file still held (antivirus, a child): the next pool call removes it


def _loose_objects(base):
    r = subprocess.run(['git', '-C', osp.join(base, '.claude'), 'count-objects'], capture_output=True, text=True)
    return int(r.stdout.split()[0]) if r.returncode == 0 and r.stdout.split() else GIT_POOL_LOOSE + 1


def git_pool_template(pool, push, tree, runner, store=None, src=SRC):
    """<pool>/<0|1 push>-<tree[:12]>: the git template of this tree, shared by the run's workers and later runs (rule-minimal-disk: a 12 MB full copy
    per worker per run). Missing: an idle one is refreshed (only the changed files; a run's use marker <dir>.use.<runner pid> keeps its
    template from refresh and prune), else built; at most GIT_POOL_KEEP per push value stay. One pool.lock holder at a time."""
    import time
    from mysqld import _FileLock
    from _kit.proc import pid_alive, pid_start
    os.makedirs(pool, exist_ok=True)
    name = f'{int(bool(push))}-{tree[:12]}'
    final, lock = osp.join(pool, name), _FileLock(osp.join(pool, 'pool.lock'))
    for _ in range(3000):
        if lock.try_take():
            break
        time.sleep(0.1)
    else:
        raise TimeoutError(f'{pool}: pool.lock held 300 s')
    try:
        mark = osp.join(pool, f'{name}.use.{runner}')
        if not osp.isfile(mark):
            with open(mark, 'w', encoding='utf-8') as fh:
                fh.write(pid_start(runner))
        live = set()
        for n in os.listdir(pool):
            if '.use.' in n:
                with open(osp.join(pool, n), encoding='utf-8') as fh:
                    start = fh.read().strip()
                if pid_alive(n.rsplit('.', 1)[1], start):
                    live.add(n.split('.use.')[0])
                else:
                    os.remove(osp.join(pool, n))
            elif n.endswith('.new'):   # a build the lock holder never finished
                _rm_tree(osp.join(pool, n))
        idle = sorted((n for n in os.listdir(pool) if n.startswith(f'{int(bool(push))}-') and '.' not in n and n != name and n not in live),
                      key=lambda n: os.stat(osp.join(pool, n)).st_mtime, reverse=True)
        removed = False
        if not osp.isdir(final):
            built = False
            if idle and _loose_objects(osp.join(pool, idle[0])) <= GIT_POOL_LOOSE:
                try:
                    os.rename(osp.join(pool, idle.pop(0)), final + '.new')
                    removed = True
                    _git_build(final + '.new', push, store, refresh=True, src=src)
                    built = True
                except (OSError, subprocess.CalledProcessError) as e:
                    print(f'WARN git_pool_template: refresh of {name} failed, built anew: {e}', file=sys.stderr)
                    _rm_tree(final + '.new')
            if not built:
                _git_build(final + '.new', push, store, src=src)
            for i in range(5):   # a transient hold (antivirus) on a fresh file
                try:
                    os.rename(final + '.new', final)
                    break
                except OSError:
                    if i == 4:
                        raise
                    time.sleep(0.2)
        os.utime(final)
        busy = sum(n.startswith(f'{int(bool(push))}-') and n != name for n in live)   # other live runs' templates count against the cap
        for n in idle[max(0, GIT_POOL_KEEP - 1 - busy):]:
            _rm_tree(osp.join(pool, n))
            removed = True
        if removed and store:
            _protect_read_only(store)   # a removed link's chmod 0o666 was the shared store file's own
        return final
    finally:
        lock.release()


def _git_template(tmp_path_factory, push):
    """The git kit template (one per push value): pooled across runs under kit_tests.py (KIT_TESTS_TREE + KIT_TESTS_RUNNER), else
    built in the worker's temp: <base>/.claude (one commit on main) + the bare <base>/origin.git."""
    if push not in _GIT_TEMPLATES:
        store, tree, runner = (os.environ.get(k, '') for k in ('KIT_TESTS_STORE', 'KIT_TESTS_TREE', 'KIT_TESTS_RUNNER'))
        if store and tree and runner.isdigit():
            _GIT_TEMPLATES[push] = git_pool_template(osp.join(osp.dirname(store), 'kit-test-git'), push, tree, runner, store)
        else:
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
    """New-GitKitCopy: factory git_kit(push=False) -> a kit copy as a git repo (one commit on main) with the bare origin.git next to it
    (a copy of the template, origin re-pointed: no copy_kit, add or commit per test; read-only files (.py, git objects) hard-linked:
    never write a kit .py in place, use temp + replace)."""
    def make(push=False):
        base = tmp_path / 'gk'
        tpl = _git_template(tmp_path_factory, push)
        _protect_read_only(tpl)
        shutil.copytree(tpl, base, copy_function=functools.partial(_link_or_copy, writable=False))
        kc = str(base / '.claude')
        subprocess.run(['git', '-C', kc, 'remote', 'set-url', 'origin', str(base / 'origin.git')], check=True, capture_output=True)
        return kc
    return make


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
        pytest.skip('mysqld / mysql not on PATH')
    with kit_mysql() as srv:
        yield srv


# ---- area core tests: a CLI verb still pending in its entry, a vendor CLI faked behind _kit.proc.run_exe, a config layer in place
@pytest.fixture
def cli(run):
    """cli('crafty', 'tracker', ...) = run(...); a verb its entry still maps to 'pending:<area>' -> xfail 'awaiting <area> porter'."""
    def _cli(skill, *args, **kw):
        r = run(skill, *args, **kw)
        m = re.search(r'not ported yet \(porter area ([\w-]+)', r.stderr or '')
        if r.returncode == 2 and m:
            pytest.xfail(f'awaiting {m.group(1)} porter: {skill} {args[0] if args else ""}')
        stub = re.search(r'NotImplementedError: (_kit\.\w+): area (\w+)', r.stderr or '')
        if r.returncode == 1 and stub:   # a ported verb reached a contract stub
            pytest.xfail(f'awaiting {stub.group(2)} porter: {stub.group(1)} ({skill} {args[0] if args else ""})')
        return r
    return _cli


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
    fake_run.kit_fake = True   # a module imported mid-test keeps that test's fake: the next test replaces it too
    real = getattr(real, 'kit_real', real)
    fake_run.kit_real = real
    monkeypatch.setattr(proc, 'run_exe', fake_run)
    for mod in list(sys.modules.values()):
        ex = getattr(mod, 'run_exe', None)
        if mod is not proc and (ex is real or getattr(ex, 'kit_fake', False)):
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
