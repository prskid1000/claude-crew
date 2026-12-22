"""the kit on a non-GitLab stack (Gitea host, command / ssh-docker / unregistered deploy kinds,
no host at all), GitLab natives, crafty scope, devtools scope word, tracker outbox, supervise CI-only MRs, pipes, host failures.
Offline: HTTP, ssh, glab and gh faked (fake_exe, _kit.net.http patched).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area host-generic. Exit codes: pytest's (0 pass, 1 a test failed)."""
import base64, datetime as dt, json, os, re, subprocess, sys, time
import os.path as osp

import pytest

from conftest import clean_env
from helpers import kitfn


def _patch_all(monkeypatch, module, name, fn):
    """module.name = fn, and every loaded module that imported it by name."""
    real = getattr(module, name)
    monkeypatch.setattr(module, name, fn)
    for mod in list(sys.modules.values()):
        if mod is not module and getattr(mod, name, None) is real:
            monkeypatch.setattr(mod, name, fn)


# ---- 1. Gitea on code.acme.internal: deployed check over a command kind, an ssh/docker row and an unknown kind
@pytest.fixture
def gitea(kit_conf, fake_exe, monkeypatch):
    import _kit.net
    kit_conf({'gitHost': 'code.acme.internal', 'gitHostType': 'gitea', 'repos': [{'name': 'shop', 'deploys': [
        {'target': 'k8s-stg', 'command': {'isDeployed': f'"{sys.executable}" -X utf8 -c "print(\'DEPLOYED-{{sha}}\')"'}},
        {'target': 'box-stg', 'ssh': {'host': 'u@box', 'manager': 'docker', 'service': 'shop-web', 'repoDir': '/srv/shop', 'appDir': '/srv/shop/app'}},
        {'target': 'helm-stg', 'kind': 'helm'}]}]})
    http, ssh = [], []

    def fake_http(method, uri, body=None, headers=None):
        http.append(f'{method} {uri}')
        if re.search(r'/repos/shop/pulls/3$', uri):
            return {'number': 3, 'title': 't', 'state': 'closed', 'merged': True, 'merged_at': '2026-10-15T12:00:00Z', 'merge_commit_sha': 'a' * 40,
                    'head': {'ref': 'f/x', 'sha': 'b' * 40}, 'base': {'ref': 'main'}}
        return [] if re.search(r'/pulls/3/files', uri) else None
    _patch_all(monkeypatch, _kit.net, 'http', fake_http)

    def fake_ssh(args, stdin):
        ssh.append(base64.b64decode(args[-1].split(' ')[1]).decode('utf-8'))
        return 'HEAD=abc1234 2026-01-02\nANC=yes\nRC=0\nFILES=1'
    clis = fake_exe('glab', lambda a, s: '')
    fake_exe('gh', lambda a, s: '')
    fake_exe('ssh', fake_ssh)
    verb = kitfn('_kit.host', 'invoke')
    p = verb('mr.parseRef', {'ref': 'shop!3'})
    out = {'parse': p['repo'] == 'shop' and str(p['n']) == '3', 'unknownverb': verb('mr.rebase', {'repo': 'shop', 'n': 3}) is None,
           'lacks': kitfn('pokey.lib.deployed', 'run_deploy_kind')({'target': 'm', 'manual': True}, 'lastDeploy') is None}
    rows = {r['target']: r for r in json.loads(kitfn('pokey.lib.deployed', 'deployed')(mrs='shop!3', json_=True))}
    return {'http': http, 'ssh': '\n'.join(ssh), 'cli': [c for c in clis if not c.startswith('ssh ')], 'rows': rows, **out}


def test_gitea_calls_only_gitea(gitea):
    h = gitea['http']
    assert h and all(re.match(r'^\w+ https://code\.acme\.internal/api/v1/', x) for x in h)
    assert not [x for x in h if re.search('merge_requests|/api/v4|projects/|pipelines', x)] and not gitea['cli']


def test_gitea_parse_unknown_lacks(gitea):
    assert gitea['parse'] and gitea['unknownverb'] and gitea['lacks']


def test_deploy_kind_command(gitea):
    assert gitea['rows']['k8s-stg']['state'] == 'DEPLOYED'


def test_deploy_kind_ssh_docker(gitea):
    assert gitea['rows']['box-stg']['state'] == 'DEPLOYED' and 'docker inspect' in gitea['ssh'] and not re.search('systemctl|sudo -n', gitea['ssh'])


def test_deploy_kind_unregistered(gitea):
    r = gitea['rows']['helm-stg']
    assert r['state'] == 'UNKNOWN' and 'helm has no isDeployed' in r['detail']


# ---- 1b. GitLab natives (recorded glab replies)
@pytest.fixture
def gl(kit_conf, fake_exe):
    kit_conf({'gitHost': 'git.example', 'gitHostType': 'gitlab', 'gitHostGroup': 'grp', 'repos': [{'name': 'shop'}]})

    def glab(args, stdin):
        p = args[1] if len(args) > 1 else ''
        if re.search(r'/jobs\?scope\[\]=failed', p):
            return json.dumps([{'id': 11, 'name': 'lint', 'status': 'failed', 'allow_failure': True, 'failure_reason': 'script_failure', 'web_url': 'https://g/j/11'},
                               {'id': 12, 'name': 'unit', 'status': 'failed', 'allow_failure': False, 'failure_reason': 'runner_system_failure', 'web_url': 'https://g/j/12'}])
        if re.search(r'/jobs/12/trace$', p):
            return '2026-01-01T00:00:00Z 01O ok\n2026-01-01T00:00:01Z 01O ERROR: boom'
        return ''
    return fake_exe('glab', glab)


def test_gitlab_ci_failure(gl):
    f = kitfn('_kit.host', 'invoke')('ci.failure', {'repo': 'grp/shop', 'id': 5})
    all_jobs = [c for c in gl if re.search(r'/jobs\?', c) and 'scope' not in c]
    assert f"{f['job']}|{f['id']}|{f['reason']}|{f['excerpt']}|{len(all_jobs)}" == 'unit|12|infra|ERROR: boom|0'


def test_gitlab_parse_ref(gl):
    verb = kitfn('_kit.host', 'invoke')
    p1, p2 = verb('mr.parseRef', {'ref': '!7', 'repo': 'shop'}), verb('mr.parseRef', {'ref': 'https://git.example/grp/shop/-/merge_requests/9'})
    got = [p1['repo'], p1['n'], p1['type'], verb('mr.parseRef', {'ref': '!7'}) is None, p2['repo'], p2['n'], p2['type'], verb('mr.parseRef', {'ref': '!8', 'repo': 'other/shop'})['repo']]
    assert '|'.join(map(str, got)) == 'grp/shop|7|gitlab|True|grp/shop|9|gitlab|other/shop'


def test_no_git_host(kit_conf, fake_exe, capsys):
    from _kit.config import conf
    kit_conf({'repos': [{'name': 'shop'}]})
    calls = fake_exe('glab', lambda a, s: '')
    fake_exe('gh', lambda a, s: '')
    m = kitfn('_kit.host', 'invoke')('mr.get', {'repo': 'shop', 'n': 1})   # _warn prints to stderr
    assert not m and 'unknown git host: set gitHostType' in capsys.readouterr().err
    assert kitfn('_kit.host', 'host_user')() == '' and conf().git_host == '' and not calls


def test_mr_list_once_per_beat(kit_conf, monkeypatch, tmp_path):   # a supervise beat's processes share one mr.list answer; a write anywhere drops it
    from _kit import adapters, host
    kit_conf({'gitHostType': 'gitea', 'repos': [{'name': 'shop'}]})
    seen = []
    monkeypatch.setattr(adapters, 'invoke', lambda k, n, v, a=None: seen.append(v) or ([{'iid': 1}] if v == 'mr.list' else {}))
    monkeypatch.setenv('KIT_API_BEAT', 'b1')
    q = {'repo': 'shop', 'state': 'opened'}
    host.invoke('mr.list', q), host.MEMO.clear(), host.invoke('mr.list', q)   # MEMO cleared: another process of the beat
    host.invoke('mr.list', q, no_memo=True)
    monkeypatch.delenv('KIT_API_BEAT'), host.invoke('mr.note', {'repo': 'shop', 'n': 1, 'body': 'x'}), monkeypatch.setenv('KIT_API_BEAT', 'b1')
    assert host.invoke('mr.list', q) == [{'iid': 1}] and seen == ['mr.list', 'mr.list', 'mr.note', 'mr.list']
    bf = host._beat_memo(next(k for k in host.MEMO if '|mr.list|' in k))
    host.MEMO.clear(), os.utime(bf, (time.time() - 91, time.time() - 91))   # older than the MEMO's 90 s: asked again
    host.invoke('mr.list', q)
    assert seen[-1] == 'mr.list' and len(seen) == 5
    (tmp_path / 'ledger').write_text('')
    monkeypatch.setenv('KIT_API_LEDGER', str(tmp_path / 'ledger'))   # supervise: a merged MR outlives its beat (supervise.apiCacheMinutes), a closed one and a write do not
    monkeypatch.setattr(adapters, 'invoke', lambda k, n, v, a=None: seen.append(f"{v} {a.get('n')}") or {'state': 'merged' if a.get('n') == 1 else 'closed'})
    for b in ('b2', 'b3', 'w', 'b4'):
        monkeypatch.setenv('KIT_API_BEAT', b), host.MEMO.clear()
        _ = b == 'w' and (host.invoke('mr.note', {'repo': 'shop', 'n': 1, 'body': 'x'}), os.utime(host._drop_stamp(), (time.time() - 1,) * 2))   # a read after it
        host.invoke('mr.get', {'repo': 'shop', 'n': 1}), host.invoke('mr.get', {'repo': 'shop', 'n': 2})
    assert seen[5:] == ['mr.get 1', 'mr.get 2', 'mr.get 2', 'mr.note 1', 'mr.get 1', 'mr.get 2', 'mr.get 2']   # b4: only the closed MR


# ---- area scope: globs, post-hoc WATCH, -Mrs plan, the scope word; tracker statuses; spec merge
@pytest.fixture
def scope_env(kit_env, monkeypatch, capsys):
    from _kit import host as khost, log
    from crafty.lib import scope as sc
    g = ['rm/api/cypress/**', 'rm/api/package.json']
    calls = []

    def invoke(v, a=None, no_memo=False):
        calls.append(v)
        if v == 'mr.changes':
            return {'changes': [{'new_path': 'rm/api/cypress/e2e/a.cy.js'}, {'new_path': 'rm/api/src/Inv.java', 'old_path': 'rm/api/src/Inv.java'}]}
        return {'state': 'opened' if str(a.get('n')) == '7' else 'merged', 'merged_at': dt.datetime.now(dt.timezone.utc).isoformat()}
    monkeypatch.setattr(khost, 'invoke', invoke)
    monkeypatch.setattr(khost, 'host_project', lambda r, *a, **k: f'g/{r}')
    monkeypatch.setenv('KIT_TRACKER_TYPE', 'none')
    for m in ('java!5', 'java!6', 'java!7'):
        log.write_log('scope-log', 'area', {'mr': m, 'branch': f'b{m[-1]}', 'globs': ['rm/**'] if m == 'java!6' else g})

    def run(**kw):
        capsys.readouterr()
        sc.scope(**kw)
        return capsys.readouterr().out.strip()
    return {'g': g, 'calls': calls, 'run': run, 'sc': sc}


def _scope_flag(e):
    f1 = e['run']()
    n1 = len(e['calls'])
    f2 = e['run']()
    return bool(re.match(r'^WATCH OUT-OF-AREA merged: java!5 \(1 file\(s\) outside .*rm/api/src/Inv\.java\) \| Tell the owner', f1)) and \
        not re.search('java!6|java!7', f1) and f2 == f1 and len(e['calls']) == n1


def _scope_reask(e):
    from _kit.paths import kit_path
    e['run']()
    with open(osp.join(kit_path('cache', create=True), 'scope-probes.json'), 'w', encoding='utf-8') as fh:
        json.dump({'java!7': (dt.datetime.now().astimezone() - dt.timedelta(minutes=31)).isoformat()}, fh)
    n3 = len(e['calls'])
    e['run']()
    return len(e['calls']) == n3 + 1   # an open MR: asked again after 30 min, not every sweep


def _scope_plan(e):
    pj = json.loads(e['run'](mrs='https://h/g/java/-/merge_requests/5,java!9', json_=True))
    a = pj[0]
    return f"{a['mr']} {a['files']} {' '.join(a['source'])} {a['test']} {' '.join(a['outside'])}" == 'java!5 2 rm/api/src/Inv.java 1 rm/api/src/Inv.java' and not pj[1]['outside']


def _scope_word(e):
    from _kit import jsonio
    from _kit.paths import kit_path
    jsonio.write_state(osp.join(kit_path('decisions', create=True), 'd-1.json'), {'id': 'd-1', 'gate': 'scope', 'status': 'answered', 'item': 'b5', 'mrs': []})
    return 'WATCH' not in e['run']() and not json.loads(e['run'](mrs='java!5', json_=True))[0]['outside']


def _scope_globs(e):
    so = e['sc'].scope_outside
    d = ['rm/api/cypress/e2e/a.cy.js', 'rm/api/package.json', 'rm/api/src/Inv.java', 'rm/api/cypress.config.js']
    return ' '.join(so(d, e['g'])) == 'rm/api/src/Inv.java rm/api/cypress.config.js' and not so(d, []) and \
        ' '.join(so(['a/x.ts', 'a/b/x.ts', 'A/x.ts'], ['a/*.ts'])) == 'a/b/x.ts A/x.ts' and ' '.join(so(['s/a.ts', 's/b/c.html', 's/d.css'], ['s/**/*.{ts,html}'])) == 's/d.css'


def _scope_spec(e):   # a spec merge leaves the stored spec as read, keeps entries without a key and merges docs by key
    o0 = {'items': [{'code': 'A1', 'desc': 'old'}], 'docs': {'spec': 'https://d/s'}}
    mg = kitfn('crafty.lib.task_items', 'merge_task_spec')(o0, {'items': [{'code': 'A1', 'desc': 'new'}, {'desc': 'no code'}], 'docs': {'testing-doc': 'https://d/t'}})
    return o0['items'][0]['desc'] == 'old' and mg['items'][0]['desc'] == 'new' and len(mg['items']) == 2 and mg['items'][1]['desc'] == 'no code' and \
        mg['docs'] == {'spec': 'https://d/s', 'testing-doc': 'https://d/t'} and o0['docs'] == {'spec': 'https://d/s'} and \
        kitfn('crafty.lib.task_items', 'merge_task_spec')(mg, {'docs': {'spec': ''}})['docs'] == {'spec': '', 'testing-doc': 'https://d/t'}


def _scope_statuses(e, monkeypatch=None):
    import _kit.tracker

    def get_task(i, fresh=False):
        if i == 'b':
            raise RuntimeError('down')
        return {'status': f'st {i}'}
    _patch_all(e['mp'], _kit.tracker, 'get_task', get_task)
    import contextlib, io
    with contextlib.redirect_stdout(io.StringIO()) as buf, contextlib.redirect_stderr(io.StringIO()):
        kitfn('crafty.lib.tracker_verb', 'tracker_')('statuses', 'a,b,c')
    lines = [re.sub(r' \d{4}-\d\d-\d\dT\S+ ', ' ', x) for x in buf.getvalue().splitlines()]
    return '|'.join(lines) == 'a st a|c st c'


SCOPE = {'globs': _scope_globs, 'spec': _scope_spec, 'flag': _scope_flag, 'reask': _scope_reask, 'statuses': _scope_statuses, 'plan': _scope_plan, 'word': _scope_word}


@pytest.mark.parametrize('check', list(SCOPE))
def test_crafty_scope(scope_env, monkeypatch, check):
    """Area scope: outside-glob files flag once, open MRs are re-asked after 30 min, and a scope decision clears the flag."""
    scope_env['mp'] = monkeypatch
    assert SCOPE[check](scope_env)


@pytest.mark.real
def test_devtools_selftest_passes(kit, tmp_path):   # devtools.py's own offline selftest: a change to it picks this area
    r = subprocess.run([sys.executable, '-X', 'utf8', osp.join(kit, 'kitlib', 'crafty', 'devtools.py'), 'selftest'], capture_output=True, text=True, encoding='utf-8', cwd=str(tmp_path), timeout=300)
    assert r.returncode == 0 and '0 failure(s)' in r.stdout, r.stdout[-600:] + r.stderr[-300:]


def _snippet(tmp_path, code):
    """code under a child python (the test env) -> its last True / False line, else its stderr tail."""
    r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], capture_output=True, text=True, encoding='utf-8', cwd=str(tmp_path),
                       env=clean_env(str(tmp_path / 'home')), timeout=60)
    return ([x for x in r.stdout.splitlines() if x in ('True', 'False')] or [r.stderr[-300:]])[-1]


@pytest.mark.real
def test_devtools_scope_word(kit, tmp_path):
    code = (f"import sys, os, datetime; sys.path[:0] = [r'{kit}/kitlib', r'{kit}/kitlib/crafty']\n"
            "from _kit import jsonio, paths\n"
            "jsonio.write_state(os.path.join(paths.kit_path('decisions', create=True), 'd-73.json'), {'id': 'd-73', 'gate': 'scope', 'status': 'answered', 'item': 'b7',"
            " 'mrs': [], 'by': 'owner', 'source': 'chat', 'answeredAt': datetime.datetime.now().astimezone().isoformat()})\n"
            "import devtools\n"
            "print(devtools.scope_refusal(['x/y.ts'], ['a/**'], 'b7', what='merge') == '' and 'refused' in devtools.scope_refusal(['x/y.ts'], ['a/**'], 'b6', what='merge'))")
    assert _snippet(tmp_path, code) == 'True'


@pytest.mark.real
def test_precheck_brief_scope_reads_paths_by_branch_or_task(kit, tmp_path):
    """brief_scope takes paths from wave briefs by branch, branches[], an area sub-task's row (spec code + parent) or the task / branch task id; no match gives []."""
    import importlib.util
    (tmp_path / 'b1').mkdir()
    (tmp_path / 'b1' / 'w.args.json').write_text(json.dumps({'agents': [{'branch': 'f/x', 'paths': ['a/**']}, {'branches': ['f/y'], 'paths': ['b/**']}]}), encoding='utf-8')
    sp = importlib.util.spec_from_file_location('precheck_t', osp.join(kit, 'kitlib', 'crafty', 'adapters', 'precheck.py'))
    pc = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(pc)
    (tmp_path / 'b1' / 'v.args.json').write_text(json.dumps({'agents': [{'tasks': ['T7'], 'paths': ['c/**']}]}), encoding='utf-8')
    bs = lambda *a: pc.brief_scope(a[0], str(tmp_path), *a[1:])
    assert bs('f/y') == ['b/**'] and bs('f/z') == [] and bs('') == [] and bs('f/z', 'T7') == ['c/**']
    (tmp_path / 'b1' / 'u.args.json').write_text(json.dumps({'agents': [{'id': 'a1', 'task': 'P1', 'paths': ['p1/**']}, {'id': 'a2', 'task': 'P1', 'paths': ['p2/**']}]}), encoding='utf-8')
    from types import SimpleNamespace as NS
    pc.DT = NS(task_of_branch=lambda b: (re.match(r'f/CU-(\w+)-', b) or [0, ''])[1], task_file=lambda t: t,
               state_read=lambda t: {'S2': {'spec': {'code': 'a2', 'parent': 'P1'}}}.get(t))
    assert bs('f/CU-S2-x', 'P1') == ['p2/**'] and bs('f/CU-T7-x') == ['c/**'] and bs('f/CU-S3-x', 'P1') == ['p1/**']
    (tmp_path / 'b1' / 't.args.json').write_text(json.dumps({'agents': [{'id': 'a3', 'task': 'P1', 'paths': ['p3/**']}]}), encoding='utf-8')
    os.utime(tmp_path / 'b1' / 't.args.json', (time.time() + 60, time.time() + 60))   # the newest brief
    assert bs('f/CU-S2-x', 'P1') == ['p2/**'] and bs('f/CU-S3-x', 'P1') == ['p3/**']   # an older brief's area row beats a newer parent row
    repo, wt = tmp_path / 'r', tmp_path / 'w'   # no --dir: the branch's worktree holds the scope lease, not the main checkout
    for a in (['init', '-q', '-b', 'main', str(repo)], ['-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'x'],
              ['-C', str(repo), 'worktree', 'add', '-q', '-b', 'f/x', str(wt)]):
        subprocess.run(['git', *a], check=True)
    assert osp.samefile(pc.branch_wt(str(repo), 'f/x'), wt) and pc.branch_wt(str(repo), 'f/none') == ''


@pytest.mark.real
def test_precheck_typecheck_memo_keeps_clean_runs_only(kit, tmp_path):
    """lint_facts caches a clean typecheck per package and code state; a failure runs again (a deps fix shows)."""
    import importlib.util
    from types import SimpleNamespace as NS
    sp = importlib.util.spec_from_file_location('precheck_m', osp.join(kit, 'kitlib', 'crafty', 'adapters', 'precheck.py'))
    pc = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(pc)
    (tmp_path / 'tsconfig.json').write_text('{}', encoding='utf-8')
    pc.DT, pc.git = NS(KIT_DIR=kit, kit_path=lambda n: str(tmp_path / 'c')), lambda d, *a: 'a.ts' if '--name-only' in a else 'h'
    rc, calls = [1], []
    pc.subprocess = NS(run=lambda a, **k: calls.append(a) or NS(returncode=rc[0], stdout='a.ts(1,1): error TS1: bad' if rc[0] else ''), SubprocessError=OSError)
    for rc[0] in (1, 1, 0, 0):
        assert bool(pc.lint_facts(str(tmp_path), 'b', 'h', {'lint': []})[0]) == bool(rc[0])
    assert len(calls) == 3   # both failures ran; the second clean one came from the cache


@pytest.mark.real
def test_devtools_rows_by_owner(kit, tmp_path):
    """rows_by_owner splits case rows into the agent's own and other agents' rows, by owner."""
    code = (f"import sys; sys.path[:0] = [r'{kit}/kitlib', r'{kit}/kitlib/crafty']\nimport devtools as d\n"
            "s = {'cases': [{'id': 'A1', 'by': 'me'}, {'id': 'A2', 'by': 'devy-2'}]}\n"
            "print(d.rows_by_owner('T', ['A1', 'A2 (T2)', 'A3'], 'me', s) == (['A1', 'A3'], {'devy-2': ['A2 (T2)']}) and d.rows_by_owner('T', ['A2'], '', s) == (['A2'], {}))")
    assert _snippet(tmp_path, code) == 'True'


@pytest.mark.real
def test_devtools_followups_url_without_group_uses_host_group(kit, tmp_path):
    """An MR URL without a group resolves to <hostGroup>/<repo>; a grouped URL keeps its group."""
    code = (f"import sys; sys.path[:0] = [r'{kit}/kitlib', r'{kit}/kitlib/crafty']\nimport devtools as d\nseen = []\n"
            "d.host_group = lambda: 'grp'; d._host = lambda verb, **k: seen.append(k['repo'])\n"
            "for u in ('https://gitlab.com/shop-web/-/merge_requests/7', 'https://gitlab.com/org/shop-web/-/merge_requests/8'):\n"
            "    try: d.followups([], u)\n    except SystemExit: pass\n"
            "print(seen == ['grp/shop-web', 'org/shop-web'])")
    assert _snippet(tmp_path, code) == 'True'


@pytest.mark.real
def test_devtools_spec_merge_and_decision_clash(kit, tmp_path):
    """A reused decision id with another question clashes; merge_spec drops None keys and replaces list sections; show --part: one
    line per entry (rules: id text | acceptance), 40 lines then a 'more: --all' hint; an object part a key per line; --fields: only those keys."""
    code = (f"import sys, io, contextlib; sys.path[:0] = [r'{kit}/kitlib', r'{kit}/kitlib/crafty']\nimport devtools as d\nq = {{'decisions': [{{'id': 'D2', 'question': 'q'}}]}}\n"
            "d.spec_rec, d.state_read = (lambda k: {'data': {'rules': [{'id': f'S{i}', 'text': 't', 'acceptance': 'a', 'status': 'removed' if i == 0 else ''} for i in range(45)],"
            " 'decisions': [{'id': 'D1', 'question': 'q', 'why': 'w'}], 'scope': {'in': 'x', 'out': ['y']}}}), (lambda p: {})\n"
            "def sh(*x, part='rules'):\n    with contextlib.redirect_stdout(io.StringIO()) as o:\n        d.spec_cmd(['show', 'T1', '--part', part, *x])\n    return o.getvalue().splitlines()\n"
            "p, pa = sh(), sh('--all')\n"
            "assert sh('--fields', 'id,question', part='decisions') == ['{\"id\": \"D1\", \"question\": \"q\"}'] and sh(part='scope') == ['in: x', 'out: [\"y\"]'], sh(part='scope')\n"
            "print(d.decision_clash(q, {'decisions': [{'id': 'D2', 'question': 'x'}]}) == ['D2'] and not d.decision_clash(q, q) and not d.decision_clash(q, {'decisions': [{'question': 'x'}]})"
            " and d.merge_spec({'i': {'c': 1, 'p': 1}}, {'i': {'l': 1, 'p': None}}) == {'i': {'c': 1, 'l': 1}} and d.merge_spec({'r': {'n': 1}}, {'r': {'t': 1}}, d.SPEC_LISTS) == {'r': {'t': 1}}"
            " and p[0] == 'S1 t | a' and len(p) == 41 and p[-1].startswith('+4 more: --all') and len(pa) == 44)")
    assert _snippet(tmp_path, code) == 'True'



DEVTOOLS_GATES = r'''
import importlib.util, json, os, sys
sys.path[:0] = [KIT + '/kitlib', KIT + '/kitlib/crafty']
import devtools as d
def plug(n):
    sp = importlib.util.spec_from_file_location('t_' + n, f'{KIT}/kitlib/crafty/adapters/{n}.py')
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); m.DT = d
    return m
pc, pf = plug('precheck'), plug('proof')
cfg0 = d.cfg
d.cfg = lambda k, df=None: [r'^Customer-visible change: (Yes|No)\b'] if k == 'mr.requiredLines' else cfg0(k, df)
d._mr_task = lambda *a: ''
pipe = [bool(pc.r_pipeline({'pipeline': {'id': 9, 'status': s, 'sha': 'abc'}})) for s in ('failed', 'canceled', 'running', 'success')] + [bool(pc.r_pipeline({}))]
draft = pc.r_title({'task': 'T1', 'title': 'Draft: fix: x (T1)'}) == [] and pc.r_title({'task': 'T1', 'title': 'Draft: x'}) != []
spec = (d.mr_spec_title({'title': 'feat: x [K-1]', 'draft': True}) == 'Draft: feat: x [K-1]' and d.mr_spec_title({'title': 'Draft: y', 'draft': True}) == 'Draft: y'
        and [d.customer_visible(s) for s in ({'type': 'feat'}, {'type': 'chore'}, {'type': 'fix', 'customerVisible': False}, {'type': 'test', 'customerVisible': 'yes'}, {'title': 'feat(x): y'})] == ['Yes', 'No', 'No', 'Yes', 'Yes']
        and d.render_mr_body({'type': 'fix', 'change': 'c', 'summary': 'Inner.\nCustomer-visible change: No', 'changes': [{'text': 'x'}]}).count('Customer-visible change:') == 1
        and d.check_ok('52 passed') and d.check_ok('PASS') and not d.check_ok('52 passed, 1 failed') and not d.check_ok('FAIL'))
open_mrs = [[{'web_url': 'https://h/g/r/5', 'iid': 5, 'target_branch': 'main'}]]
d.remote, d._host, d.scope_of, d.scope_note, d.SCOPE_OK = (lambda w: ('gitlab', 'g/r')), (lambda v, **k: open_mrs[0]), (lambda *a: []), (lambda *a: None), 'dec-1'
run0, d._run = d._run, (lambda cmd, **k: 'f/x')
sok = d.mr_scope_ok(TMP)
open_mrs[0] = []
try:
    d.mr_scope_ok(TMP); none = ''
except SystemExit as e:
    none = str(e)
d._run = run0
import contextlib, io
with contextlib.redirect_stdout(io.StringIO()) as ho:
    hrc = d.cases_cmd(['add', '--help'])
ag0 = os.environ.get('CLAUDE_AGENT')   # cases -Agent <id>: the caller's id, as CLAUDE_AGENT
aga = d.agent_arg(['add', 'T1', '-Agent', 'CC', 'c.json']) == ['add', 'T1', 'c.json'] and os.environ.get('CLAUDE_AGENT') == 'CC'
os.environ.pop('CLAUDE_AGENT') if ag0 is None else os.environ.__setitem__('CLAUDE_AGENT', ag0)
sys.argv, d.NO_DOCS = ['devtools.py', 'merge', TMP, '5', '--no-docs', '--help'], ''   # --help is no flag value
with contextlib.redirect_stdout(io.StringIO()) as mo:
    try:
        d._cli(); mrc = None
    except SystemExit as e:
        mrc = e.code
print('MR', pipe == [True, True, False, False, False] and draft and spec and sok.startswith('https://h/g/r/5: scope ok (dec-1') and 'no open MR from f/x' in none
      and hrc == 0 and 'cases add T1 cases-t1.json' in ho.getvalue() and aga and mrc == 0 and d.NO_DOCS == '' and ' merge <worktree>' in mo.getvalue())
bl = pc.merge_loop_gap({'description': 'Summary'}, 'g/r', '7', '')
ok = pc.merge_loop_gap({'description': 'Summary\nCustomer-visible change: No'}, 'g/r', '7', '')
lp = lambda t: (True, '')
lp.last = {'dir': TMP + '/gone', 'head': 'abc1234'}
d.local_pass, d.OVERRIDE, d.kitlog = lp, '', (lambda *a: None)
gone = pc.finish_lint_gap('T1')
lp.last = {'dir': TMP, 'head': 'abc1234'}
closed = pc.finish_lint_gap('T1')
d.OVERRIDE = 'owner word'
passed = pc.finish_lint_gap('T1')
d.OVERRIDE, lp.last, dcalls = '', {'dir': TMP, 'head': ''}, []   # a merged paired MR: the second (merged-base) scan never lints
pc.mr_targets, pc.merged_base, d.target_of = (lambda *a: []), (lambda *a: 'mb123456'), (lambda w: 'main')
pc.diff_facts = lambda wt, base, head, repo='', lint=True: dcalls.append((base, head, lint)) or {}
pc.finish_lint_gap('T1')
d.state_read = lambda f: {'cases': {'checks': [{'id': 'C1', 'channel': 'ui'}]}}
spec = TMP + '/s.json'
json.dump({'checks': [{'id': 'C1'}, {'id': 'C2'}, {'id': 'C3', 'channel': 'api'}, {'id': 'C4', '_del': True}]}, open(spec, 'w'))
miss = pf.new_checks_without_channel('T1', spec)
d.task_index = lambda tid, fn: fn({})
try:
    d.cases_cmd(['round', 'T1']); rnd = ''
except SystemExit as e:
    rnd = str(e)
d._pub_read = lambda key: {'rounds': [{'body': '| A1 | regression | s | ok | PASS | |'}]}
words = {'T1': 'NO-WORD gate proof T1', 'T2': 'WORD dec-1 (proof T2): "waive local tests" by standing rule r | question: q', 'T3': 'WORD dec-2 (proof T3): "yes" by owner | question: Allow the scope?',
         'T4': 'WORD dec-3 (proof T4): "No, run it locally" by owner | question: Waive the local loop?'}
d._run = lambda cmd, **k: words[cmd[cmd.index('-Item') + 1]]
from devtools import _repro_row
rep = [_repro_row({'task': t})[0] for t in ('T1', 'T2', 'T3', 'T4')]
print('REP', rep == [False, True, False, False])
print('BL', 'precheck BODY-LINES' in bl and bl.endswith('NOT_MERGED') and ok == '')
print('FIN', 'not readable' in closed and passed == '' and gone == '' and dcalls == [('mb123456', 'HEAD', True), ('origin/main', 'mb123456', False)])
print('CH', miss == ['C2'])
print('RND', 'no case result in round 1' in rnd)
d._pub_read, d.state_read = (lambda key: {'url': f'https://h/{key}'}), (lambda f: {'cases': {'checks': [{'id': 'P1'}]}} if 'P9' in f else {})
ad_set = d.area_docs('S1', {'parent': 'P9'}, {'spec': {'docs': {'testing-ai': 'https://h/ai-set'}}}, None, None)
ad_own = d.area_docs('S1', {'parent': 'P9'}, {'cases': {'checks': [{'id': 'C1'}]}}, None, None)
ad_none = d.area_docs('S1', {'parent': 'P9'}, {}, None, '-')   # '-': no human doc, none taken from the parent
print('AREA', ad_set[:2] == ('https://h/ai-set', 'https://h/P9:testing-doc') and ad_set[2]['cases']['checks'][0]['id'] == 'P1' and ad_own[:2] == (None, None)
      and ad_none[1] == '-')
'''


@pytest.mark.real
def test_devtools_merge_finish_and_case_gates(kit, tmp_path):
    """MR spec title / draft / visible line, a red head pipeline, mr --scope-ok alone, cases --help; merge needs the required body lines;
    finish needs a readable lint pass; an area subtask without a goals doc takes its spec's or parent's docs and goals; new checks need a
    channel; a round needs case results."""
    code = f'KIT, TMP = {str(kit)!r}, {tmp_path.as_posix()!r}\n' + DEVTOOLS_GATES
    r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], capture_output=True, text=True, encoding='utf-8', cwd=str(tmp_path),
                       env=clean_env(str(tmp_path / 'home')), timeout=60)
    got = [x for x in r.stdout.splitlines() if x.split(' ')[0] in ('MR', 'REP', 'BL', 'FIN', 'CH', 'RND', 'AREA')]
    assert got == ['MR True', 'REP True', 'BL True', 'FIN True', 'CH True', 'RND True', 'AREA True'], r.stdout[-600:] + r.stderr[-600:]


DOC_QUALITY = r'''
import os, subprocess, sys
sys.path[:0] = [KIT + '/kitlib', KIT + '/kitlib/crafty']
import devtools as d
from devtools import human_doc_gaps, ai_doc_gaps, quality_waived, quality_line
gx = lambda g, *a: subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', '-C', g, *a], capture_output=True, text=True)
def repo(n, f, t):
    g = os.path.abspath(n); os.makedirs(g); gx(g, 'init', '-q', '-b', 'main'); open(os.path.join(g, f), 'w').write(t)
    gx(g, 'add', '-A'); gx(g, 'commit', '-qm', 'base'); gx(g, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    return g
web, api = repo('web', 'index.html', '<a>Orders</a>'), repo('api', 'Svc.java', 'class Svc {}')
open(web + '/App.java', 'w').write('String s = "Backend only";'); os.makedirs(web + '/lang'); open(web + '/lang/en.json', 'w').write('{"x": "Lang only"}'); gx(web, 'add', '-A'); gx(web, 'commit', '-qm', 'java'); gx(web, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
open(web + '/list.html', 'w').write('<button>Save draft</button>'); gx(web, 'add', '-A'); gx(web, 'commit', '-qm', 'ui')
open(api + '/Svc.java', 'w').write('class Svc { int n; }'); gx(api, 'commit', '-qam', 'api')
lp = lambda t: (True, 'round 1 PASS')
d.local_pass, d.target_of, d.read_tracking = lp, (lambda g: 'main'), (lambda: {'tasks': {'T3': {'mrs': ['g/other!9']}}})
d.CFG = {**d.CFG, 'repos': [{'name': 'web', 'checkout': web, 'target': 'main'}]}
lp.last = {'dir': web, 'head': 'HEAD'}; f1 = d.ui_facts('T1')
lp.last = {'dir': api, 'head': 'HEAD'}; f2 = d.ui_facts('T2')
lp.last, d._host = None, (lambda v, **k: {'sha': 'abc', 'target_branch': 'main'} if v == 'mr.get' else {'changes': [{'new_path': 'x.vue', 'diff': '+<b>New</b>'}]})
f3 = d.ui_facts('T3')
d.read_tracking = lambda: {'tasks': {'T4': {'mrs': ['g/other!8', 'g/other!9']}}}   # !8 merged before the round's loop: an earlier round's MR, skipped
lp.last, d._host = {'dir': api, 'head': 'HEAD', 'at': '2026-12-11T10:00:00Z'}, (lambda v, **k: {'sha': 'abc', 'target_branch': 'main', 'merged_at': f"2026-12-1{1 if str(k['n']) == '9' else 0}T11:00:00Z"}
                                                                                if v == 'mr.get' else {'changes': [{'new_path': f"m{k['n']}.vue", 'diff': ''}]})
f4 = d.ui_facts('T4')
print('UIF', f1['ui'] == ['list.html'] and f1['has']('Save draft') and f1['has']('Ghost') is False and not f2['ui'] and f2['has']('Orders')
      and f2['has']('Ghost') is False and f2['has']('Backend only') is False and f2['has']('Lang only') and f3['ui'] == ['x.vue'] and f3['has']('New') and f3['has']('Ghost') is None
      and f4['ui'] == ['m9.vue'])
H = ('# Testing: X\n|  |  |\n|---|---|\n| Environment | staging |\n| Logins | planner role |\n| Test data | a list, status: Delivered |\n## Before you start\n'
     "1. Menu > Lists: create the driver's list 'Acme stock' with two rows\n## Checks\n| # | UI steps | Expected on screen | Screenshot | Extra evidence | Result |\n"
     "|---|---|---|---|---|---|\n| T1 | 1. Menu > Lists > All tab: open the first list 2. Open a list with two rows | the Rows column shows 2 for 'Acme stock', 'Delivered' |  |  |  |\n")
d.ui_facts = lambda t: {'ui': ['list.html'], 'has': lambda lb: lb in {'Menu', 'Lists', 'All', 'Rows', 'Status', 'Save'}}
bad = human_doc_gaps(H.replace('| staging |', '|  |').replace('1. Menu > Lists > All tab: open the first list', '1. Open lists').replace('1. Menu > Lists: create', '- create').replace('Rows column', 'Ghost column').replace('two rows\n## Checks', 'two rows, see the Ghost column\n## Checks'), (), 'T1')
plain = H.replace('| a list, status: Delivered |', '| n/a — UI only |').replace("1. Menu > Lists: create the driver's list 'Acme stock' with two rows\n", '').replace(
    '2. Open a list with two rows', '2. Type "Acme Ltd" in the name box 3. Enter a name with spaces 4. Click Save; a toast appears with the text').replace("the Rows column shows 2 for 'Acme stock', 'Delivered'", 'Check Status column shows 2')
print('HUM', not human_doc_gaps(H, (), 'T1') and not human_doc_gaps(plain, (), 'T1') and [g.split(' ')[0] for g in bad] == ['header', 'check(s)', 'the', 'label(s)']
      and "'Acme stock'" not in bad[-1] and d._step1('1. A > B 2. C') == 'A > B')
ai = '# AI\nSetup: n/a\n| # | Type | Steps / API call + payload | Expected | Result | Evidence |\n|---|---|---|---|---|---|\n| A1 (T1) | positive | GET /l | 200 | PASS | [j](https://j) |\n'
d._loop_waived = lambda t: False   # hermetic: no decide check child
ai_wv = ai + '| A2 (T1) | UI | waived, a person checks on staging | n/a | n/a | n/a |\n'
wv_off = len(ai_doc_gaps(ai_wv, H, 'T1'))
d._loop_waived = lambda t: True
wv_on = [x.split(' ')[0] for x in ai_doc_gaps(ai_wv, H, 'T1')]
d._loop_waived = lambda t: False
print('AI', wv_off == 2 and wv_on == ['the'] and len(ai_doc_gaps(ai, H, 'T1')) == 2 and not ai_doc_gaps(ai.replace('n/a', 'list L-7').replace('[j](https://j)', '![a](https://i/a.png)'), H, 'T1')
      and not ai_doc_gaps('', H, 'T1') and d._needs_data(H))
d.QUALITY_OK, d.kitlog = 'a person checks on staging', (lambda *a: None)
print('WAIVE', quality_waived('finish T1', bad) and not quality_waived('finish T1', []) and quality_line(quality_line(H, 'testing-ai'), 'testing-ai').count('Quality check waived') == 1
      and quality_line(H, 'spec') == H)
pubs = {'T1:testing-ai': {'url': 'https://x/a', 'rounds': [{'body': ai}]}, 'T1:testing-doc': {'url': 'https://x/h', 'rounds': [{'body': H}]}}
d._pub_read, d.task_link, d._mr_task, d.PROSE_OK = (lambda k: pubs.get(k, {})), (lambda: 'tracker/t/'), (lambda *a: 'T1'), ''
mq = d._merge_docs({'title': 't'}, 'g/r', '5', lambda v, **a: {}, 'tracker/t/T1')
pubs['T1:testing-doc']['rounds'][0]['body'] = quality_line(H, 'testing-doc')
hq = d.merge_quality_gap('T1', '5')   # a human doc's waiver is for its own gaps
pubs['T1:testing-ai']['rounds'][0]['body'] = quality_line(ai, 'testing-ai')
open('a.md', 'w', encoding='utf-8').write(ai); d.publish = lambda *a, **k: 1 / 0
try:
    d._doc_url('T1', 'testing-ai', 'a.md', check=True); chk = ''
except SystemExit as e:
    chk = str(e)
os.makedirs('pub'); d.kit_path = lambda n, create=False: os.path.abspath('pub')
open('pub/a.json', 'w').write('{"key": "T1:testing-ai", "url": "https://docs.google.com/document/d/AbC-1/edit", "rounds": [{"body": "x"}]}')
gd = d._pub_key_of('https://docs.google.com/document/d/AbC-1/edit?tab=t.0') == 'T1:testing-ai' and d._pub_key_of('https://docs.google.com/document/d/AbC/edit') == ''
print('MERGE', gd and 'no UI case' in mq and mq.endswith('NOT_MERGED') and hq.endswith('NOT_MERGED') and d.merge_quality_gap('T1', '5') == '' and 'no negative row' in chk
      and d._pub_key_of('https://x.invalid/none') == '' and d.publish_gates('T1:spec', 'x.txt', 'x') is None)
'''


@pytest.mark.real
def test_devtools_testing_doc_quality(kit, tmp_path):
    """ui_facts on git repos (changed, unchanged web repo, change list only); human doc: header cells, step-1 path, numbered data
    steps, labels (created records are data); AI doc: a UI case and a Setup with data, none without a doc; --quality-ok waives, logged,
    its line passes merge's AI doc gate; finish's check route refuses before any publish."""
    code = f'KIT = {str(kit)!r}\n' + DOC_QUALITY
    r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], capture_output=True, text=True, encoding='utf-8', cwd=str(tmp_path),
                       env=clean_env(str(tmp_path / 'home')), timeout=60)
    assert [x for x in r.stdout.splitlines() if x.split(' ')[0] in ('UIF', 'HUM', 'AI', 'WAIVE', 'MERGE')] == ['UIF True', 'HUM True', 'AI True', 'WAIVE True', 'MERGE True'], r.stdout[-600:] + r.stderr[-600:]


# ---- tracker outbox on any tracker adapter
def _outbox(kit_env, monkeypatch):
    from _kit import adapters
    from _kit.paths import kit_path
    monkeypatch.setenv('KIT_NET_TRIES', '1')
    fails = {'v': 'dial tcp: lookup api.example: no such host'}

    def status(a, verb):
        if fails['v']:
            raise RuntimeError(fails['v'])
        return 'ok'
    monkeypatch.setitem(adapters.ADAPTERS.setdefault('tracker', {}), 'fake', {'status': status})
    kitfn('_kit.tracker', 'init')('fake')
    st = kitfn('_kit.tracker', 'set_status')
    q = st('o/r#9', 'inTest', deployed='deploy-intest')
    res = {'queued': str(q).startswith('QUEUED') and osp.exists(kit_path('outbox'))}
    fails['v'] = ''
    s = list(kitfn('_kit.tracker', 'flush_outbox')() or [])
    res['sent'] = bool(s) and str(s[0]).startswith('SENT status o/r#9') and not osp.exists(kit_path('outbox'))
    fails['v'] = 'no issue 9 in o/r (HTTP 404)'
    try:
        st('o/r#9', 'inTest', deployed='deploy-intest')
        res['real'] = False
    except Exception:
        res['real'] = not osp.exists(kit_path('outbox'))
    return res


@pytest.mark.parametrize('check', ['queued', 'sent', 'real'])
def test_outbox_case_holds(kit_env, monkeypatch, check):
    assert _outbox(kit_env, monkeypatch)[check]


# ---- supervise untracked-MR WATCH: CI-only MRs need no task
@pytest.fixture
def untracked(kit_conf, monkeypatch):
    from _kit import host as khost
    kit_conf({'trackerRepos': ['a']})
    mrd = dt.datetime.now(dt.timezone.utc).isoformat()
    st = {'chg': 0, 'fail': False}

    def mk(i, t):
        return {'iid': i, 'title': t, 'source_branch': f'b{i}', 'target_branch': 'main', 'author': {'username': 'u'}, 'merged_at': mrd}

    def invoke(v, p=None, no_memo=False):
        if v == 'mr.list':
            return [mk(1, 'ci: runner'), mk(2, 'chore: pipeline'), mk(3, 'feat: y')]
        if v == 'mr.changes':
            st['chg'] += 1
            if str(p.get('n')) == '2' and st['fail']:
                st['fail'] = False
                raise TimeoutError('timeout')
            return {'changes': [{'new_path': '.gitlab-ci.yml' if str(p.get('n')) == '2' else 'src/a.ts'}]}
    _patch_all(monkeypatch, khost, 'invoke', invoke)
    monkeypatch.setattr(khost, 'host_project', lambda r, raw=False: r, raising=False)
    st['flag'] = kitfn('bossy.lib.supervise_resources', 'untracked_mr_flag')
    st['now'] = dt.datetime.now().astimezone()
    st['s'] = lambda: {'hostUser': {'at': str(st['now']), 'v': 'u'}}
    return st


def _what(f):
    return str((f or {}).get('what', ''))


def test_untracked_ci_only(untracked):
    w = _what(untracked['flag'](untracked['s'](), untracked['now']))
    assert 'a!3' in w and not re.search('a!1 |a!2 ', w)


def test_untracked_failed_changes_reasked(untracked):
    u, n = untracked, untracked['now']
    u['fail'] = True
    s = u['s']()
    w1 = 'a!2' in _what(u['flag'](s, n))
    s['untrackedMrs']['repos'].pop('a')
    f = u['flag'](s, n + dt.timedelta(minutes=1))
    assert (w1, 'a!2' not in _what(f), u['chg']) == (True, True, 3)
    u['chg'], wn = 0, {'n': 0}

    def more():   # a beat cut mid-list keeps the answers fetched, not the half list
        wn['n'] += 1
        return wn['n'] < 3
    s = u['s']()
    u['flag'](s, n, more)
    c4, h4, i4 = u['chg'], bool(s['untrackedMrs']['repos'].get('a')), ','.join(s['untrackedMrs']['ci'])
    u['flag'](s, n + dt.timedelta(minutes=1))
    assert f'{c4}:{h4}:{i4}:{u["chg"]}' == '1:False:a!2:2'


def test_untracked_ci_answer_kept(untracked):
    u, n = untracked, untracked['now']
    s = u['s']()
    u['flag'](s, n)
    c1 = u['chg']
    s['untrackedMrs']['repos'].pop('a')
    f = u['flag'](s, n + dt.timedelta(minutes=1))
    assert f'{c1}:{u["chg"]}:{"a!3" in _what(f)}' == '2:2:True'


def test_untracked_tracked_mr_not_asked(untracked, monkeypatch):
    from _kit import host as khost
    u, n, real, on = untracked, untracked['now'], khost.mr_tracked, {'v': True}
    monkeypatch.setattr(khost, 'mr_tracked', lambda r, i, t=None: (on['v'] and str(i) == '3') or real(r, i, t))
    s = u['s']()
    f = u['flag'](s, n)
    assert (u['chg'], 'a!3' in _what(f), s['untrackedMrs']['repos']['a']['mrs'][2]['ciOnly']) == (1, False, None)
    on['v'] = False   # untracked since the list: not flagged unasked; its repo is listed and asked next beat
    assert 'a!3' not in _what(u['flag'](s, n + dt.timedelta(minutes=1))) and 'a' not in s['untrackedMrs']['repos']
    assert 'a!3' in _what(u['flag'](s, n + dt.timedelta(minutes=2))) and u['chg'] == 2


def test_untracked_off_without_tracker(kit_conf, monkeypatch):
    """tracker.type none: no untracked-MR WATCH and no host call."""
    sec = kitfn('bossy.lib.supervise', 'sec_untracked_mrs')
    monkeypatch.setitem(sec.__globals__, 'fn', lambda name: pytest.fail(f'called {name}'))
    kit_conf({'tracker': {'type': 'none'}})
    sw = type('SW', (), {'state': {}, 'dt': None, 'flags': [], 'within': lambda self, x: True})()
    assert sec(sw) is None and sw.flags == []


def test_prior_foreign_tag(kit_conf):
    """tracker.branchTag: a tag-prefixed hit of its own task is no PRIOR; another task's is, unless a live brief names both."""
    pf = kitfn('bossy.lib.supervise_resources', 'prior_foreign')
    kit_conf({'tracker': {'branchTag': 'CU-'}})
    own, other = {'task': 'abc1', 'reason': '', 'matched': [{'ref': 'f/CU-abc1-x'}]}, {'ref': 'f/CU-zzz9-y'}
    assert list(pf(own, [])) == [] and list(pf({**own, 'matched': [other]}, [])) == [other]
    assert list(pf({**own, 'matched': [other]}, ['wave: abc1 and zzz9'])) == []
    kit_conf({'tracker': {'branchTag': ''}})
    assert list(pf({**own, 'matched': [other]}, ['wave: abc1 and zzz9'])) == [other]   # no tag: no task id read from a ref


# ---- pipes -Repo -Branch reads the branch's newest pipeline and names its failed job; -Branch alone = usage
@pytest.mark.real
def test_pipes_branch_names_newest_failed_job(kit_env, monkeypatch, capsys, run):
    """pipes -Repo -Branch reads the branch's newest pipeline and names its failed job; -Branch alone prints usage."""
    from _kit import host as khost
    calls = []

    def invoke(verb, a=None, no_memo=False):
        calls.append(f"CALL {verb} {a.get('repo')} {a.get('ref') or ''}".strip())
        return {'ci.runs': [{'id': 6, 'sha': 'aaa111', 'state': 'success'}, {'id': 7, 'sha': 'bbb222', 'state': 'failed'}],
                'ci.jobs': [{'id': 9, 'name': 'deploy-stg', 'status': 'failed'}], 'ci.log': 'ok\nERROR: rollout timed out'}.get(verb)
    _patch_all(monkeypatch, khost, 'invoke', invoke)
    monkeypatch.setattr(khost, 'host_project', lambda repo, raw=False: repo, raising=False)
    pipes = kitfn('crafty.lib.pipes', 'pipes')
    assert pipes(repo='shop', branch='staging', sha='bbb', max_minutes=1) == 1   # a red pipeline: exit 1 (0 green, 4 still running)
    assert pipes(repo='shop', branch='staging', sha='bbb', max_minutes=1, findings=True) == 0
    pb = capsys.readouterr().out
    pu = run('crafty', 'pipes', '-Branch', 'staging')
    assert '"done":true' in pb and '"mr":"branch:shop@staging","status":"failed","job":"deploy-stg","reason":"","infra":false,"error":"ERROR: rollout timed out"' in pb
    assert 'CALL ci.runs shop staging' in calls and '-Branch needs -Repo' in pu.stdout + pu.stderr
    assert '"findings":[{"mr":"branch:shop@staging","file":"CI job deploy-stg","severity":"blocking","problem":"The MR pipeline failed in job deploy-stg:\\nERROR: rollout timed out"' in pb
    quota = {'ci.runs': [{'id': 7, 'sha': 'bbb222', 'state': 'failed'}], 'ci.log': '',   # a CI quota stop: no log, its failure_reason only
             'ci.jobs': [{'id': 9, 'name': 'unit', 'status': 'failed', 'failure_reason': 'ci_quota_exceeded', 'reason': 'infra'}]}
    _patch_all(monkeypatch, khost, 'invoke', lambda verb, a=None, no_memo=False: quota.get(verb))
    pipes(repo='shop', branch='staging', sha='bbb', max_minutes=1, findings=True)
    assert 'INFRA ci_quota_exceeded: no code fault. The MR pipeline failed in job unit:\\nfailure_reason ci_quota_exceeded' in capsys.readouterr().out
    import importlib
    monkeypatch.setattr(importlib.import_module('crafty.lib.pipes'), 'pipe_state', lambda u, *a: {'mr': u, 'status': 'failed' if u == 'u1' else 'running'})
    assert pipes(mrs=['u1', 'u2'], until_merged=True, max_minutes=1) == 1   # red beats one still running: no "run it again"


# ---- a failed host call says why on stderr
@pytest.mark.real
def test_host_failure_says_why_on_stderr(kit, run, tmp_path):
    """A failed host command prints null plus 'host <verb> failed: <exit and stderr>'; mr.list passes stdout through."""
    hf, hl = tmp_path / 'hf.py', tmp_path / 'hl.py'
    hf.write_text("import sys\nsys.stderr.write('409 branch already has an MR\\n')\nsys.exit(3)\n", encoding='utf-8')
    hl.write_text("print('[{\"iid\":1}]')\n", encoding='utf-8')
    with open(osp.join(kit, 'skills', 'crafty', 'kit.local.json'), 'w', encoding='utf-8') as fh:
        json.dump({'gitHostType': 'command', 'gitHostApi': {'commands': {'mr.create': f'"{sys.executable}" "{hf}"', 'mr.list': f'"{sys.executable}" "{hl}"'}}}, fh)
    r = run('crafty', 'host', 'mr.create', '{"repo":"shop","source":"f/x","target":"main","title":"t","body":"b"}')
    hl1 = run('crafty', 'host', 'mr.list', '{"repo":"shop","state":"opened"}').stdout.strip()
    out = r.stdout + r.stderr
    assert re.search(r'(?m)^null', out) and re.search(r'host mr\.create failed: mr\.create exit 3: .*409 branch already has an MR', out) and hl1 == '[{"iid":1}]'
