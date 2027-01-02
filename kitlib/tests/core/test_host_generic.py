"""the kit on a non-GitLab stack (Gitea host, command / ssh-docker / unregistered deploy kinds,
no host at all), GitLab natives, host failures.
Offline: HTTP, ssh, glab and gh faked (fake_exe, _kit.net.http patched).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area host-generic. Exit codes: pytest's (0 pass, 1 a test failed)."""
import base64, json, os, re, sys, time
import os.path as osp

import pytest

from helpers import _patch_all, kitfn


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
    os.utime(host._drop_stamp(), (time.time() - 1,) * 2)   # the next read starts after the write: a read in the write's clock tick is never shared
    assert host.invoke('mr.list', q) == [{'iid': 1}] and seen == ['mr.list', 'mr.list', 'mr.note', 'mr.list']
    bf = host._beat_memo(next(k for k in host.MEMO if '|mr.list|' in k))
    host.MEMO.clear(), os.utime(bf, (time.time() - 91, time.time() - 91))   # older than the MEMO's 90 s: asked again
    host.invoke('mr.list', q)
    assert seen[-1] == 'mr.list' and len(seen) == 5
    monkeypatch.setattr(adapters, 'invoke', lambda k, n, v, a=None: seen.append(v) or [{'name': 'deploy', 'status': 'success'}])
    kit_conf({'gitHostType': 'gitlab', 'repos': [{'name': 'shop'}]})
    jobs = [(host.MEMO.clear(), host.invoke('ci.jobs', {'repo': 'shop', 'id': 5}))[1] for _ in 'ab']   # the deploy plan, then the deployed probe
    assert jobs[0] == jobs[1] and jobs[0] and seen.pop() == 'jobs' and len(seen) == 5
    kit_conf({'gitHostType': 'gitea', 'repos': [{'name': 'shop'}]}), host.MEMO.clear()
    (tmp_path / 'ledger').write_text('')
    monkeypatch.setenv('KIT_API_LEDGER', str(tmp_path / 'ledger'))   # supervise: a merged MR outlives its beat (supervise.apiCacheMinutes), a closed one and a write do not
    monkeypatch.setattr(adapters, 'invoke', lambda k, n, v, a=None: seen.append(f"{v} {a.get('n')}") or {'state': 'merged' if a.get('n') == 1 else 'closed'})
    for b in ('b2', 'b3', 'w', 'b4'):
        monkeypatch.setenv('KIT_API_BEAT', b), host.MEMO.clear()
        _ = b == 'w' and (host.invoke('mr.note', {'repo': 'shop', 'n': 1, 'body': 'x'}), os.utime(host._drop_stamp(), (time.time() - 1,) * 2))   # a read after it
        host.invoke('mr.get', {'repo': 'shop', 'n': 1}), host.invoke('mr.get', {'repo': 'shop', 'n': 2})
    assert seen[5:] == ['mr.get 1', 'mr.get 2', 'mr.get 2', 'mr.note 1', 'mr.get 1', 'mr.get 2', 'mr.get 2']   # b4: only the closed MR
    monkeypatch.setattr(adapters, 'invoke', lambda k, n, v, a=None: seen.append(f"{v} {a.get('n')}") or {'changes': []})   # no state: its kept merged mr.get says final
    for b in ('b5', 'b6'):
        monkeypatch.setenv('KIT_API_BEAT', b), host.MEMO.clear()
        host.invoke('mr.changes', {'repo': 'shop', 'n': 1}), host.invoke('mr.changes', {'repo': 'shop', 'n': 2})
    assert seen[12:] == ['mr.changes 1', 'mr.changes 2', 'mr.changes 2']


# ---- a failed host call says why on stderr
@pytest.mark.smoke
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


def test_same_place_is_host_port_and_no_step_down_from_https():
    from _kit import net
    same = net.same_place
    assert same('https://h/a', 'https://H:443/b') and same('http://h/a', 'https://h/a') and same('http://h:80/a', 'http://h/b')
    assert not any(same(a, b) for a, b in (('https://h/a', 'http://h/a'), ('https://h/a', 'https://x.h/a'), ('http://h:1/a', 'http://h:2/a'), ('https://h/a', 'https://h@evil/a'), ('https://h/a', 'https://h:x/a')))


STACK = {'state': 'merged', 'iid': 4, 'target_branch': 'feat/base', 'merged_at': '2026-01-02T10:00:00Z', 'merge_commit_sha': 'a' * 40}
UP = {'iid': 7, 'source_branch': 'feat/base', 'target_branch': 'main', 'merged_at': '2026-01-03T10:00:00Z', 'merge_commit_sha': 'c' * 40}
TO_ST = {**UP, 'target_branch': 'staging'}


@pytest.mark.parametrize('mr, ups, base, want', [
    ({**STACK, 'target_branch': 'main'}, {}, None, ('main', 'a')),                                       # on the line itself: nothing asked
    ({**STACK, 'target_branch': 'staging'}, {}, None, ('staging', 'a')),                                  # a deploy branch
    (STACK, {'feat/base': []}, 'b', {}),                                                                  # not merged on: waits
    (STACK, {'feat/base': [UP]}, 'b', ('main', 'c')),
    (STACK, {'feat/base': [{**UP, 'merged_at': '2026-01-01T10:00:00Z'}]}, 'b', {}),                       # that merge came before it
    (STACK, {'feat/base': [{**UP, 'target_branch': 'feat/top'}], 'feat/top': [{**UP, 'source_branch': 'feat/top', 'merge_commit_sha': 'd' * 40, 'merged_at': '2026-01-04T10:00:00Z'}]}, 'b', ('main', 'd')),
    (STACK, {'feat/base': [{**UP, 'target_branch': 'feat/top'}], 'feat/top': []}, 'b', {}),
    (STACK, {'feat/base': [TO_ST]}, 'b', {}), (STACK, {'feat/base': [TO_ST], 'staging': [{**UP, 'source_branch': 'staging'}]}, 'b', {}),   # a deploy branch carries nothing
    (STACK, {'feat/base': [TO_ST, UP]}, 'b', ('main', 'c')), (STACK, {'feat/base': [{**UP, 'target_branch': 'rel'}, UP]}, 'b', ('main', 'c')),   # from: rel, a main line first
    (STACK, {'feat/base': []}, 'a', ('main', 'a')),                                                       # brought there with no merge request
    (STACK, {}, 'b', None), (STACK, {'feat/base': []}, None, None)])                                      # the host did not answer
def test_a_merge_into_another_branch_counts_from_when_that_branch_is_on_the_line(kit_conf, monkeypatch, mr, ups, base, want):
    """N287: merged into a feature branch is on no line: on_line says waits ({}), unknown (None), or the line and the commit that carried it."""
    from _kit import host as hst
    for k, v in (('FAILED', {}), ('LAST_FAILED', False), ('LAST_ERROR', '')):
        monkeypatch.setattr(hst, k, v)
    kit_conf({'repos': [{'name': 'web', 'target': 'main', 'deploys': [{'target': 'st', 'branch': 'staging', 'from': ['rel']}]}]})
    asked = []

    def invoke(verb, a=None, no_memo=False):
        asked.append(verb)
        v = ups.get(a['source_branch']) if verb == 'mr.list' else {'id': base * 40} if base else None
        if v is None:
            hst._fail('host down')
        return v
    monkeypatch.setattr(hst, 'invoke', invoke)
    got = hst.on_line('web', 'g/web', mr)
    assert (got if not got else (got['target_branch'], got['merge_commit_sha'][0])) == want
    assert bool(asked) == (mr['target_branch'] == 'feat/base')
    kit_conf({'repos': [{'name': 'web'}]})
    assert hst.on_line('web', 'g/web', mr) == mr   # no line configured: nothing to hold against
