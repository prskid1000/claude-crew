"""Test helpers (kitlib/tests/conftest.py + py/conftest.py in Python): kitfn / awaiting (a verb another porter has not landed), JSON + git
fixtures, the GitLab-path host shim.
Usage: `from helpers import kitfn, set_json, save_git_repo` in a kitlib/tests/<area>/test_*.py (pytest.ini puts kitlib/tests on the path).
Exit codes: none (functions only)."""
import contextlib, json, os, subprocess, time
import os.path as osp
import urllib.parse

import pytest


def awaiting(area, what=''):
    """xfail(strict=False): the code under test is another area's, not ported yet; the test phase removes the mark."""
    return pytest.mark.xfail(strict=False, reason=f'awaiting {area} porter' + (f': {what}' if what else ''))


def kitfn(module, name, area='core'):
    """A function of the port by module + name; missing or NotImplementedError (a contract stub) = xfail 'awaiting <area> porter'.
    Only those two outcomes become xfail: a wrong answer from a landed function stays a failure."""
    import importlib
    try:
        fn = getattr(importlib.import_module(module), name)
    except (ImportError, AttributeError) as e:
        pytest.xfail(f'awaiting {area} porter: {module}.{name} ({type(e).__name__})')

    def call(*a, **kw):
        try:
            return fn(*a, **kw)
        except NotImplementedError as e:
            pytest.xfail(f'awaiting {area} porter: {module}.{name} ({e})')
    return call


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


def git(repo, *args, check=True):
    """One git call in a test repo (author + template come from clean_env / the test process env)."""
    r = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True, encoding='utf-8')
    if check and r.returncode:
        raise RuntimeError(f'git {" ".join(args)}: {r.stderr.strip()}')
    return r


def save_git_repo(repo, message):
    """Save-GitRepo: commit everything in repo (a git repo first if it is none)."""
    if not osp.isdir(osp.join(str(repo), '.git')):
        git(repo, 'init', '-q', '-b', 'main')
    git(repo, 'add', '-A')
    git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', message)


def assert_test_path(path, home):
    """Assert-TestPath: a test write lands under the test home, never at a drive root or outside it."""
    if not path:
        raise ValueError('assert_test_path: the dir is empty (the write would land at the drive root)')
    full, base = osp.realpath(str(path)), osp.realpath(str(home))
    if full != base and not full.startswith(base + os.sep):
        raise ValueError(f'assert_test_path: {path} is outside the test home {base}')
    return str(path)


def test_bound(seconds, below=0.0):
    """Get-TestBound: a "returns soon" bound in seconds, stretched by the run's CPU load (KIT_TESTS_SLACK 1-3); below: never at or above it."""
    try:
        slack = float(os.environ.get('KIT_TESTS_SLACK', '1'))
    except ValueError:
        slack = 1.0
    b = seconds * min(3.0, max(1.0, slack))
    return below - 1 if below and b >= below else b


test_bound.__test__ = False   # a helper named test_*, not a test


def add_deploy_record(kit, target='test'):
    """Add-TestDeployRecord: a recorded deploy in a test kit, the proof `tracker status <id> inTest -Deployed test` needs."""
    from datetime import datetime
    p = osp.join(str(kit), '.state', 'deploys.jsonl')
    os.makedirs(osp.dirname(p), exist_ok=True)
    with open(p, 'a', encoding='utf-8', newline='\n') as fh:
        fh.write(json.dumps({'at': datetime.now().isoformat(timespec='seconds'), 'event': 'record', 'target': target}) + '\n')


def file_lock_held(path):
    """Test-FileLockHeld: <file>.lock held by a process now (the kit's byte-0 lock)."""
    from _kit import jsonio
    return jsonio.lock_held(str(path))


@contextlib.contextmanager
def env_set(monkeypatch, **kv):
    """Environment values for one block (None = unset)."""
    for k, v in kv.items():
        monkeypatch.delenv(k, raising=False) if v is None else monkeypatch.setenv(k, str(v))
    yield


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
    if verb == 'mr.url':
        return None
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
    """Run <kit>/skills/<skill>/<script or skill.py> with the test env -> CompletedProcess (.out = stdout + stderr); a verb its
    porter has not landed ('not ported yet', exit 2) = xfail 'awaiting <skill> porter'."""
    import sys
    from conftest import clean_env
    home = osp.join(osp.dirname(str(kit)), 'home')
    r = subprocess.run([sys.executable, '-X', 'utf8', osp.join(str(kit), 'kitlib', skill, script or f'{skill}.py'), *map(str, args)],
                       capture_output=True, text=True, encoding='utf-8', timeout=timeout, cwd=str(cwd or osp.dirname(str(kit))), env=clean_env(home, env))
    r.out = (r.stdout or '') + (r.stderr or '')
    if r.returncode == 2 and 'not ported yet' in r.out:
        pytest.xfail(f'awaiting {skill} porter: {" ".join(map(str, args[:2]))}')
    return r
