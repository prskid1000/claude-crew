"""Test helpers shared by every test file (fixtures: conftest.py): kitfn (a verb another porter has not landed), JSON + git + import-path
helpers, the GitLab-path host shim. A helper two test files need lives here, never as a per-file copy.
Usage: `from helpers import kitfn, set_json, save_git_repo` in a kitlib/tests/<folder>/test_*.py (pytest.ini puts kitlib/tests on the path).
Exit codes: none (functions only)."""
import json, os, subprocess, time
import os.path as osp
import urllib.parse

import pytest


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


def git(repo, *args, check=True, env=None):
    """One git call in a test repo (author + template come from clean_env / the test process env; env: extra vars) -> CompletedProcess."""
    r = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True, encoding='utf-8', env={**os.environ, **env} if env else None)
    if check and r.returncode:
        raise RuntimeError(f'git {" ".join(args)}: {r.stderr.strip()}')
    return r


def save_git_repo(repo, message):
    """Save-GitRepo: commit everything in repo (a git repo first if it is none)."""
    if not osp.isdir(osp.join(str(repo), '.git')):
        git(repo, 'init', '-q', '-b', 'main')
    git(repo, 'add', '-A')
    git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', message)


def add_deploy_record(kit, target='test', mrs=None):
    """Add-TestDeployRecord: a recorded deploy (of mrs) in a test kit, the proof `tracker status <id> inTest -Deployed test` needs."""
    from datetime import datetime
    p = osp.join(str(kit), '.state', 'deploys.jsonl')
    os.makedirs(osp.dirname(p), exist_ok=True)
    with open(p, 'a', encoding='utf-8', newline='\n') as fh:
        fh.write(json.dumps({'at': datetime.now().isoformat(timespec='seconds'), 'event': 'record', 'target': target, **({'mrs': mrs} if mrs is not None else {})}) + '\n')


def file_lock_held(path):
    """Test-FileLockHeld: <file>.lock beside the file held by a process now (a direct try_hold, e.g. net_count)."""
    from _kit import locks
    return locks.held_file(str(path) + '.lock')


# ---- workflow harness: workflows/*.js under node on canned step outputs
WORKFLOW_JS = r'''
const fs = require('fs'), file = process.argv[1], { args, replies } = JSON.parse(fs.readFileSync(0, 'utf8'))
const src = fs.readFileSync(file, 'utf8').replace(/^export const meta/m, 'const meta')
const calls = [], logs = [], phases = [], used = {}, missing = []
class NoReply extends Error {}
const agent = async (prompt, o = {}) => {
  calls.push({ ...o, prompt })
  const r = replies[o.label], k = used[o.label] = (used[o.label] || 0) + 1
  const got = Array.isArray(r) ? r[k - 1] : k === 1 ? r : undefined
  if (got === undefined) { missing.push(o.label); throw new NoReply(`NO-REPLY ${o.label}`) }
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


def run_workflow(script, args, replies, timeout=60):
    """workflows/<script> (or an absolute path) under node with stubbed agent / parallel / phase / pipeline / log (WORKFLOW_JS). args: the
    workflow's args (a str stays a string); replies: {label: reply | [reply, ...]} (a list answers that label's calls in turn). A call with no
    reply left throws NO-REPLY: stopped = the first such label (even when the workflow caught it), missing = all of them.
    -> {'result' | 'error', 'stopped', 'missing', 'calls': [{<agent options>, prompt}], 'logs': [...], 'phases': [...]}; the envelope goes on stdin."""
    from conftest import SRC
    r = subprocess.run(['node', '-e', WORKFLOW_JS, osp.join(SRC, 'workflows', script)],
                       input=json.dumps({'args': args, 'replies': replies}), capture_output=True, text=True, encoding='utf-8', timeout=timeout)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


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
