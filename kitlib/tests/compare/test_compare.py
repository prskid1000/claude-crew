"""COMPARE: each case runs `pwsh <skill>.ps1 <args>` and `python <skill>.py <args>` on the same fresh fixture kit and diffs stdout,
the warnings (pwsh: stdout, Python: stderr), stderr's first line class, the exit code and the files written under the state and runtime work folders. A verb still 'pending'
in the entry's VERBS: xfail (it turns into a real check the moment its porter maps it). Cases: cases.json.
The legacy side is the outside tool (frozen at LEGACY_REF): its answer per case is recorded (kit-tests-compare, the main clone's state) and
replayed; pwsh runs live when no record exists, when the Python side differs from the record (a stale record is re-checked, never trusted
for a failure) and in the wide runs (KIT_TESTS_WIDE=1), each refreshing the record.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area compare. Exit codes: pytest's (0 pass, 1 a test failed)."""
import functools, hashlib, io, json, os, re, runpy, shutil, subprocess, sys, tarfile
import os.path as osp

import pytest

from conftest import SRC, KitTemplate, _link_or_copy, clean_env, kit_template

CASES = [c for f in ('cases.json', 'cases.harvest.json') if osp.isfile(osp.join(osp.dirname(__file__), f))   # harvest: harvest.py output
         for c in json.load(open(osp.join(osp.dirname(__file__), f), encoding='utf-8'))['cases']]
PWSH = shutil.which('pwsh')
WIDE = os.environ.get('KIT_TESTS_WIDE') in ('1', 'idle')
WATCH = ('.state', osp.join('.runtime', 'work'))   # written files compared here; logs, cache, tmp differ by design
VOLATILE_KEYS = {'updated', 'at', 'holder', 'pid', 'pidStart', 'holderPid', 'holderStart', 'ms', 'joined', 'beat'}
VOLATILE = re.compile(r'"(' + '|'.join(sorted(VOLATILE_KEYS)) + r')"\s*:\s*("[^"]*"|\{[^}]*\}|-?\d+|null)')


LEGACY_REF = os.environ.get('KIT_COMPARE_REF', 'c4245615')   # the last tree with the .ps1 entries (py-port-int before the switch)


def legacy_tree(dest, new):
    """The old side's kit: the new pristine (copy2: the same mtimes, so a reset between sides moves only the scripts) plus LEGACY_REF's
    .ps1 / .psm1 / .mjs scripts (the switch deleted them; docs and registries stay the same on both sides), or None when this clone lacks the ref."""
    r = subprocess.run(['git', '-C', SRC, 'archive', '--format=tar', LEGACY_REF, 'skills'], capture_output=True)
    if r.returncode:
        return None
    link = functools.partial(_link_or_copy, writable=False)   # the legacy scripts write kit files in place: only .py / .pyc linked
    shutil.copytree(new, dest, copy_function=link)   # .py / .pyc: links of the template's, no bytes written
    lib = osp.join(dest, 'kitlib')   # the old layout: kitlib/<x>/ files also at skills/<x>/, where the legacy scripts read them
    for root, dirs, names in os.walk(lib):
        dirs[:] = [d for d in dirs if d != '__pycache__' and not (root == lib and d == 'tests')]
        for n in names:
            to = osp.join(dest, 'skills', osp.relpath(osp.join(root, n), lib))
            if not osp.exists(to):   # a skills/ file of the same name stays
                os.makedirs(osp.dirname(to), exist_ok=True)
                link(osp.join(root, n), to)
    with tarfile.open(fileobj=io.BytesIO(r.stdout)) as t:
        t.extractall(dest, members=[m for m in t.getmembers() if m.name.endswith(('.ps1', '.psm1', '.mjs'))])
    return dest


class LegacyKit:
    """The old side's template, built by the first case that runs pwsh live: a run whose records all match never writes it (32 MB a run)."""
    def __init__(self, dest, new):
        self.dest, self.new, self.tpl = dest, new, None

    def fresh(self, kit):
        if self.tpl is None:
            if not legacy_tree(self.dest, self.new):
                pytest.skip(f'{LEGACY_REF} not in this clone: nothing to compare against')
            self.tpl = KitTemplate(self.dest, writable=False)
        return self.tpl.fresh(kit)


@pytest.fixture(scope='session')
def fixture_kit(tmp_path_factory):
    """(kit, home, (old template, new template)): each side starts from its pristine (a reset, nothing one side wrote reaches the other)."""
    base = tmp_path_factory.mktemp('cmp')
    new = kit_template(tmp_path_factory)
    return str(base / '.claude'), str(base / 'home'), (LegacyKit(str(base / 'legacy'), new.dir), new)


def record_path(case):
    """The recorded legacy answer of a case: <state>/kit-tests/compare/<id>-<hash of LEGACY_REF + the case>.json in the main clone."""
    from _kit import paths
    key = hashlib.sha1(json.dumps([LEGACY_REF, case], sort_keys=True).encode('utf-8')).hexdigest()[:12]
    return osp.join(paths.kit_path('kit-tests-compare', create=True, kit=paths.main_clone(SRC)), f"{case['id']}-{key}.json")


def recorded(case):
    try:
        with open(record_path(case), encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def record(case, old):
    p = record_path(case)
    with open(f'{p}.{os.getpid()}.tmp', 'w', encoding='utf-8', newline='\n') as fh:
        json.dump(old, fh, ensure_ascii=False, sort_keys=True)
    os.replace(f'{p}.{os.getpid()}.tmp', p)


def same(new, old):
    return (new['rc'], new['out'], new['warn'], new['files']) == (old['rc'], old['out'], old['warn'], old['files']) \
        and (not old['rc'] or bool(new['err']) == bool(old['err']))   # a failing side says why on stderr on both sides


def _unvolatile(o):
    if isinstance(o, dict):
        return {k: '<v>' if k in VOLATILE_KEYS else _unvolatile(v) for k, v in o.items()}
    return [_unvolatile(x) for x in o] if isinstance(o, list) else o


def canon(text):
    """JSON (or JSON lines) with keys sorted and volatile values masked: key order is never a behaviour difference; else None."""
    if not (text or '').lstrip()[:1] in ('{', '['):
        return None
    dump = lambda t: json.dumps(_unvolatile(json.loads(t)), sort_keys=True, ensure_ascii=False)
    try:
        return dump(text)
    except ValueError:
        pass
    try:
        return '\n'.join(dump(x) for x in text.splitlines() if x.strip())
    except ValueError:
        return None


def norm(text, kit):
    """Line endings, the kit path, script names (.ps1 = .py), stamps, durations: never a behaviour difference."""
    home = osp.join(osp.dirname(kit), 'home')   # a session temp folder: never part of a recorded answer
    t = (text or '').replace('\r\n', '\n').replace(home, '<home>').replace(home.replace('\\', '/'), '<home>')
    t = t.replace(kit, '<kit>').replace(kit.replace('\\', '/'), '<kit>')
    t = re.sub(r'(?<=[\w>])\.ps1\b', '.py', t)   # name.ps1 and <placeholder>.ps1
    t = re.sub(r'\bkitlib/(?=[\w-]+/(?![\w./-]*(?:\.local\.json|swarm\.config\.json)))', 'skills/', t)   # machine files keep skills/
    t = re.sub(r'\b(?:docs/reference|skills/[\w-]+/references)/(?=[\w-]+\.md\b)', '<ref>/', t)
    t = re.sub(r'(?m)^(\s*)(& |python -X utf8 )(<kit>/)', r'\1\3', t)   # a usage line's run form
    t = re.sub(r'(?m)^Sections: L\d+(?:-\d+)? .*(\n  L\d+(?:-\d+)? .*)*', '', t)   # the header's own line map (one per file)
    t = re.sub(r'\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:\d\d)?', '<t>', t)
    t = re.sub(r'(?im)^(.*?\bfree\b.*?)\b\d+(\.\d+)? ?(KB|MB|GB)\b', r'\1<size>', t)   # free RAM / disk at run time, never a cap
    return re.sub(r'\b\d+(\.\d+)? ?(ms|s|min)\b', '<d>', t).strip()


def unordered(text, patterns):
    """Lines matching any pattern are sorted among themselves, in their own slots: content compared in full, order ignored."""
    lines = text.split('\n')
    slots = [i for i, x in enumerate(lines) if any(re.search(p, x) for p in patterns)]
    for i, x in zip(slots, sorted(lines[i] for i in slots)):
        lines[i] = x
    return '\n'.join(lines)


def test_unordered_sorts_only_matching_lines():
    assert unordered('h\nb x\nmid\na x\nz', [r'^[ab] x']) == 'h\na x\nmid\nb x\nz'
    assert unordered('b\na', []) == 'b\na'


def warnings_out(text):
    """(text, warnings): pwsh -File writes Write-Warning to stdout as an ANSI 'WARNING: ' line; Python warns on stderr."""
    lines = (text or '').replace('\r\n', '\n').split('\n')
    warn = [re.sub(r'\x1b\[[\d;]*m', '', x).split('WARNING: ', 1)[1].strip() for x in lines if 'WARNING: ' in re.sub(r'\x1b\[[\d;]*m', '', x)[:12]]
    return '\n'.join(x for x in lines if 'WARNING: ' not in re.sub(r'\x1b\[[\d;]*m', '', x)[:12]), warn


def snapshot(kit):
    """Written files, the kitlog folder out (calls lines name the script: checked by kitlib/tests/core instead)."""
    audit, out = osp.normpath(osp.join(kit, '.state', 'audit')), {}
    for w in WATCH:
        for root, _, names in os.walk(osp.join(kit, w)):
            for n in names:
                p = osp.join(root, n)
                if n.endswith(('.lock', '.tmp')) or p.startswith(audit):
                    continue
                with open(p, encoding='utf-8', errors='replace') as fh:
                    t = fh.read()
                out[osp.relpath(p, kit).replace('\\', '/')] = norm(canon(t) or VOLATILE.sub(r'"\1":"<v>"', t), kit)
    return out


def side(kit, home, pristine, case, new):
    if osp.exists(home):
        shutil.rmtree(home, onexc=lambda fn, p, _e: (os.chmod(p, 0o666), fn(p)))   # git's read-only objects (Windows)
    (pristine[1] if new else pristine[0]).fresh(kit)
    os.makedirs(home)
    for rel, text in (case.get('seed') or {}).items():
        os.makedirs(osp.dirname(osp.join(kit, rel)), exist_ok=True)
        if osp.isfile(osp.join(kit, rel)):   # a hard link of the template: a new file, never an in-place write
            os.remove(osp.join(kit, rel))
        with open(osp.join(kit, rel), 'w', encoding='utf-8', newline='') as fh:
            fh.write(text)
    if case.get('git'):   # a folder the verb reads with git (ls-files, diff): a repo with the seed committed
        g = ['git', '-C', osp.join(kit, case['git']), '-c', 'user.name=t', '-c', 'user.email=t@t']
        for a in (['init', '-q'], ['add', '-A'], ['commit', '-qm', 'seed']):
            subprocess.run(g + a, capture_output=True, check=True)
    script =osp.join(kit, 'kitlib' if new else 'skills', case['skill'], case['skill'] + ('.py' if new else '.ps1'))
    exe = [sys.executable, '-X', 'utf8', script] if new else [PWSH, '-NoProfile', '-File', script]
    args = [a.replace('{kit}', kit) for a in case['args']]
    r = subprocess.run(exe + args, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180, cwd=home,
                       env=clean_env(home, {'USERPROFILE': home}))   # ~ is the temp home on Windows too
    masks = case.get('mask') or []
    stdout, warn = warnings_out(r.stdout)
    warn = sorted(norm(w, kit) for w in warn + warnings_out(r.stderr)[1])
    o = norm(canon(stdout) or stdout, kit)
    for m in masks:
        o = re.sub(m, '<m>', o)
    o = unordered(o, case.get('unordered') or [])
    return {'rc': r.returncode, 'out': o, 'warn': warn, 'err': norm(r.stderr, kit).split('\n')[0], 'files': snapshot(kit)}


def pending(case):
    """The entry's VERBS (runpy, not as __main__; the entry's sys.path[0] change is undone)."""
    keep = list(sys.path)
    try:
        ns = runpy.run_path(osp.join(SRC, 'kitlib', case['skill'], case['skill'] + '.py'), run_name='compare_verbs')
    finally:
        sys.path[:] = keep
    target = ns['VERBS'].get(case['args'][0].lower(), '') if case['args'] else ''
    return isinstance(target, str) and target.startswith('pending:')


@pytest.mark.real   # every case runs the new entry as a child process (the area's smoke is the area)
@pytest.mark.parametrize('case', CASES, ids=[c['id'] for c in CASES])
def test_compare_case_matches_legacy(case, fixture_kit):
    if pending(case):
        pytest.xfail(f"{case['skill']} {case['args'][0]}: still pending")
    kit, home, pristine = fixture_kit
    new = side(kit, home, pristine, case, True)
    old = None if WIDE else recorded(case)
    if old is None or not same(new, old):   # no record, a wide run, or a difference: the legacy side runs live (a stale record never fails a case)
        if not PWSH:
            pytest.skip('pwsh not installed and no matching recorded legacy answer: nothing to compare against')
        old = side(kit, home, pristine, case, False)
        record(case, old)
    assert (new['rc'], new['out'], new['warn'], new['files']) == (old['rc'], old['out'], old['warn'], old['files'])
    if old['rc']:
        assert bool(new['err']) == bool(old['err'])   # a failing side says why on stderr on both sides
