"""pokey api: the 'command' auth signer runs as an argument list, through the shell only with | > < & ^. Usage: python -X utf8 kitlib/tests/kit_tests.py --area api-signer. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json
import sys

import pytest

from pokey.lib.api import auth_headers


def test_command_signer_keeps_url_and_fills_per_token():
    code = "import os,sys;print('X-Url: '+sys.argv[1]);print('X-User: '+sys.argv[2]);print('X-Body: '+os.environ['KIT_API_BODY'])"
    a = {'cmd': f'"{sys.executable}" -c "{code}" {{url}} "{{user}} x" {{method}}'}
    fill = lambda s: str(s or '').replace('{user}', 'ann b')
    url = 'http://h/a?x=1&y=2|z'
    h = auth_headers('command', a, ('ann b', 'pw'), '', 'get', url, '{"k":1}', fill)
    assert h == {'X-Url': url, 'X-User': 'ann b x', 'X-Body': '{"k":1}'}


@pytest.mark.smoke
@pytest.mark.real   # the area's smoke: a real shell pipe into a real signer process
def test_command_signer_with_a_pipe_runs_through_the_shell():
    code = "import sys;print('X-Sig: '+sys.stdin.read().strip())"
    a = {'cmd': f'echo {{method}} | "{sys.executable}" -c "{code}"'}
    h = auth_headers('command', a, ('u', 'p'), '', 'post', 'http://h', '', lambda s: s)
    assert h == {'X-Sig': 'POST'}


def test_command_signer_missing_program_gives_no_headers():
    h = auth_headers('command', {'cmd': 'no-such-signer-xyz {url}'}, ('u', 'p'), '', 'GET', 'http://h', '', lambda s: s)
    assert h == {}


@pytest.mark.smoke
@pytest.mark.real   # a real hung signer behind a shell pipe: the tree dies at SIGNER_SEC, never a pipe a grandchild holds
def test_command_signer_timeout_fails_both_forms(monkeypatch):
    import time
    from pokey.lib import api
    monkeypatch.setattr(api, 'SIGNER_SEC', 2)
    for cmd in (f'"{sys.executable}" -c "import time; time.sleep(30)" | "{sys.executable}" -c "import sys; sys.stdin.read()"',
                f'"{sys.executable}" -c "import time; time.sleep(30)"'):
        t0 = time.monotonic()
        with pytest.raises(api.ApiError, match='within 2 s'):
            auth_headers('command', {'cmd': cmd}, ('u', 'p'), '', 'GET', 'http://h', '', lambda s: s)
        assert time.monotonic() - t0 < 10


def test_saved_evidence_redacts_secret_names_only():
    from pokey.lib.api import SECRET_PARAM
    red = lambda s: SECRET_PARAM.sub(r'\1[redacted]', s)
    assert red('/x?apiKey=a&refresh_token=b&X-Amz-Signature=c&password=d') == '/x?apiKey=[redacted]&refresh_token=[redacted]&X-Amz-Signature=[redacted]&password=[redacted]'
    assert red('/x?consignmentNo=C1&keyword=dock&passengerCount=3&assignee=7') == '/x?consignmentNo=C1&keyword=dock&passengerCount=3&assignee=7'
    from pokey.lib.api import save_body   # a JSON body over 200 KB stays whole (a cut one never parses); other text over it is cut
    big = [{'id': i, 'pad': 'x' * 100} for i in range(3000)]
    assert save_body(json.dumps(big)) == big and save_body('x' * 300000) == {'_truncated': True, 'text': 'x' * 204800} and save_body('') is None
    assert save_body(json.dumps({'password': 'p', 'pad': 'x' * 250000}), lambda o: {**o, 'password': '[redacted]'})['password'] == '[redacted]'


def test_api_keeps_the_stdlib_http_module():
    """login's cookie jar comes from the stdlib http module."""
    import http
    from pokey.lib import api   # login() builds http.cookiejar.CookieJar
    assert api.http is http


def test_api_body_at_file_sends_the_file_text(tmp_path, monkeypatch):
    """A body of @<file> sends that file's text as the request body."""
    from pokey.lib import api   # a body on the command line over 32k chars fails (WinError 206)
    seen = {}
    monkeypatch.setattr(api, 'call', lambda path, method, body, *a, **k: (seen.update(body=body), (['HTTP 200'], 0))[1])
    (tmp_path / 'b.json').write_text('{"k": 1}', encoding='utf-8')
    assert api.api('/x', method='POST', body='@' + (tmp_path / 'b.json').as_posix()) == 0 and seen['body'] == '{"k": 1}'


@pytest.mark.parametrize('flag', ['-Path', '-Uri', '-Url', '-Endpoint'])
def test_api_path_flag_aliases_bind_to_path(flag):
    """-Uri / -Url / -Endpoint bind to path."""
    from _kit import cli
    from pokey.lib.api import api
    assert cli.parse(api, [flag, '/x', '-Target', 't'], 'api')[1]['path'] == '/x'


def test_api_usage_echoes_the_args_it_received():
    """Without a path the usage stop echoes the args (a body only by size) with exit 2."""
    from _kit import cli
    from pokey.lib.api import api
    with pytest.raises(cli.Stop) as e:
        api(target='stg', body='{"password":"s3cret"}')
    assert 'target=stg' in e.value.msg and 'body=<21 chars>' in e.value.msg and 's3cret' not in e.value.msg and e.value.code == 2


def test_api_says_nothing_was_saved_when_the_call_stops_before_an_answer(monkeypatch, capsys):
    """A refused login, a missing -Body file and NO-USER each name the -Save file they did not write, on stderr; an answered call does not."""
    from _kit import cli
    from pokey.lib import api
    def refused(*a, **k):
        raise api.ApiError('login refused')
    monkeypatch.setattr(api, 'call', refused)
    for kw, there in (({'save': 'T1_01'}, True), ({}, False), ({'save': 'T1_01', 'body': '@no/such.json'}, True)):
        with pytest.raises(cli.Stop) as e:
            api.api('/x', **kw)
        assert ("NOTHING SAVED for -Save 'T1_01'" in e.value.msg) is there, kw
    for ans, there in ((['NO-USER x'], 2), True), ((['HTTP 404'], 1), False):   # an HTTP error is saved
        monkeypatch.setattr(api, 'call', lambda *a, **k: ans)
        assert api.api('/x', save='T1_01') == ans[1] and ('NOTHING SAVED' in capsys.readouterr().err) is there
    def crash(*a, **k):
        raise OSError('stalled mid-body')
    monkeypatch.setattr(api, 'call', crash)
    with pytest.raises(OSError):
        api.api('/x', save='T1_01')
    assert "NOTHING SAVED for -Save 'T1_01'" in capsys.readouterr().err
    for flag in (['-Save', 'T1_01'], ['-Save:T1_01']):   # a flag error stops before api() runs
        assert cli.run_verb('pokey', 'api', api.api, ['-Path', '/x', *flag, '-TimeoutSec', 'abc']) == 2
        assert "NOTHING SAVED for -Save 'T1_01'" in capsys.readouterr().err


@pytest.mark.parametrize('err', [BrokenPipeError(), OSError(22, 'Invalid argument')])
def test_api_keeps_rc_when_the_output_pipe_closes(monkeypatch, err):
    """A closed stdout pipe (| head; Windows: OSError 22) ends the print loop through cli.pipe_closed with the call's rc."""
    from _kit import cli
    from pokey.lib import api
    monkeypatch.setattr(api, 'call', lambda *a, **k: (['HTTP 200', 'x'], 0))
    seen = []
    monkeypatch.setattr(cli, 'pipe_closed', lambda e, printing=False: printing and not seen.append(e))
    def broken(*a, **k):
        raise err
    monkeypatch.setattr('builtins.print', broken)
    assert api.api('/x') == 0 and seen == [err]


def test_deployed_takes_env_and_names_mrs_in_its_usage(capsys):
    """deployed takes -Env as the target; without -Mrs it stops with exit 2 and shows the -Mrs usage."""
    from _kit import cli
    from pokey.lib.deployed import deployed
    assert cli.parse(deployed, ['-Env', 'staging', '-Mrs', 'a!1'], 'deployed')[1]['target'] == 'staging'
    with pytest.raises(cli.Stop) as e:
        deployed()
    assert '-Mrs <repo>!<iid>' in e.value.msg and e.value.code == 2


def test_deployed_rows_cache_adds_lines_and_survives_a_cut_one(tmp_path, monkeypatch):
    """A save adds one line with the probe's own new keys; past half of line 1, or after a cut line, the file is written whole."""
    from pokey.lib import deployed as dp
    monkeypatch.setenv('KIT_API_BEAT', 'b1')
    monkeypatch.setattr(dp, 'kit_path', lambda *a, **k: str(tmp_path))
    f = tmp_path / 'deployed-rows.json'
    lines = lambda: f.read_bytes().count(b'\n')
    f.write_text(json.dumps({f'on|{i}': {'at': dp.kit_stamp()} for i in range(40)} | {'row|old': {'at': '2020-01-01T00:00:00Z'}}), encoding='utf-8')   # the old format: no line end

    def save(*keys):
        p = dp.Probe()
        for k in keys:
            p.remember(k, {'v': 1})
        p.save()
        return p
    save('on|a')
    assert lines() == 1 and 'row|old' not in dp.cached_rows(f)
    stale = dp.Probe()
    save('on|b').save()   # a second save with nothing new adds nothing
    stale.remember('on|c', {})
    stale.save()
    assert lines() == 3 and {'on|0', 'on|a', 'on|b', 'on|c'} <= set(dp.cached_rows(f)) and f.read_bytes().splitlines()[-1].count(b'on|') == 1
    with open(f, 'ab') as fh:
        fh.write(b'{"on|cut": {"a')
    assert len(dp.Probe().rcache) == 43
    save('on|d')
    assert lines() == 1 and len(dp.cached_rows(f)) == 44
    save(*(f'on|n{i}' for i in range(40)))
    assert lines() == 1 and len(dp.cached_rows(f)) == 84


def test_a_rollback_ends_a_kept_deployed_answer(tmp_path, monkeypatch):
    """The deploy job of an older run ran again after the answer was kept, or the branch went back: the next beat looks again."""
    from pokey.lib import deployed as dp
    new, old, day, head = 'a' * 40, 'b' * 40, '2026-12-10T%s:00Z', ['a' * 40]
    monkeypatch.setattr(dp, 'kit_path', lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(dp, 'value', lambda k, d=None: [{'name': 'w', 'deploys': [{'target': 'st', 'branch': 'rel', 'job': 'deploy*'}]}] if k == 'repos' else d)
    monkeypatch.setattr(dp.host, 'host_project', lambda r, raw=False: f'g/{r}')
    monkeypatch.setattr(dp.host, 'on_line', lambda n, p, mr: mr)
    ends = {9: '10:05', 8: '08:05'}
    runs = lambda: [{'id': i, 'sha': c, 'status': 'success', 'created_at': day % m, 'updated_at': day % ends[i]} for i, c, m in ((9, new, '10:00'), (8, old, '08:00'))]
    answers = {'mr.get': lambda a: {'iid': a['n'], 'state': 'merged', 'merge_commit_sha': new, 'merged_at': day % '09:50', 'target_branch': 'main'}, 'ci.runs': lambda a: runs(),
               'ci.jobs': lambda a: [{'name': 'deploy-st', 'status': 'success', 'finished_at': day % ends[a['id']]}],
               'repo.commit': lambda a: {'id': head[0] if a['ref'] == 'rel' else a['ref'], 'committed_date': day % '07:00'},
               'repo.base': lambda a: {'id': old if old in (a['a'], a['b'], head[0] if a['b'] == 'rel' else '') else a['a']}}
    monkeypatch.setattr(dp.host, 'invoke', lambda v, a, **k: answers[v](a) if v in answers else None)

    def ask(beat):
        monkeypatch.setenv('KIT_API_BEAT', beat)
        return dp.deployed_rows(['w!1'], 'st')[0]
    kept = ask('b1')
    assert kept['state'] == 'DEPLOYED' and ask('b2') == kept
    head[0], base = 'c' * 40, answers['repo.base']   # the branch moved on and the compare is lost on the network: no 'no'
    answers['repo.base'] = lambda a: dp.host._fail('x', True)
    assert ask('b2a') == kept
    monkeypatch.delenv('KIT_API_BEAT')
    assert dp.deployed_rows(['w!1'], 'st')[0]['state'] == 'UNKNOWN'
    head[0], answers['repo.base'] = new, base
    ends[8] = '11:00'
    back = ask('b3')
    assert back['state'] == 'NOT-DEPLOYED' and 'rolled back' in back['detail'], back
    ends[8] = '08:05'
    assert ask('b4')['state'] == 'DEPLOYED'
    head[0], answers['ci.runs'] = old, lambda a: dp.host._fail('x', True)   # a lost CI list does not hide the branch set back
    assert ask('b5')['state'] == 'NOT-DEPLOYED'
    for at, local, base, back in ((None, None, 'x', False), ('h', None, 'x', False), ('n', False, 'h', True), ('n', True, 'x', False), ('n', None, 'H', False), ('n', None, 'x', True), ('n', None, None, False)):
        monkeypatch.setattr(dp, 'local_ancestor', lambda *a: local)
        c = type('C', (), {'r': {}, 'ref_sha': lambda s, r: at, 'hv': lambda s, v, a: base and {'id': base}})()
        assert dp._ci_reset(c, {'branch': 'rel'}, 'h') is back, (at, local, base)
        assert dp._ci_reset(c, {'branch': 'rel'}, None) is False


def test_deployed_rows_side_by_side_keep_the_order_and_ask_once(tmp_path, monkeypatch):
    """MRs are checked side by side: rows in the MRs' order, each with its own merge, a shared question, ssh host and stack
    asked once, a row out before the MR's next target answers; an unread commit is no 'no'."""
    import threading
    from pokey.lib import deployed as dp
    monkeypatch.delenv('KIT_API_BEAT', raising=False)
    monkeypatch.setattr(dp, 'kit_path', lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(dp, 'value', lambda k, d=None: [{'name': 'a', 'deploys': [{'target': 'st', 'branch': 'rel', 'kind': 'branch-mr'}]}] if k == 'repos' else d)
    monkeypatch.setattr(dp.host, 'host_project', lambda r, raw=False: f'g/{r}')
    asked, both, again = [], threading.Barrier(2, timeout=20), threading.Event()   # MR 1 and 2 must be under way together

    def invoke(verb, a):
        asked.append((verb, a.get('ref')))
        if verb == 'repo.commit':   # slow: without the lock a second MR asks it meanwhile
            again.set() if asked.count((verb, a.get('ref'))) > 1 else again.wait(0.5)
        if verb == 'mr.get':
            if a['n'] in '12':
                both.wait()
            return {'iid': a['n'], 'state': 'merged', 'merge_commit_sha': f"{a['n']}" * 40, 'target_branch': 'main'}
        return {'id': 'f' * 40} if verb == 'repo.commit' else {'id': a['a']} if verb == 'repo.base' and a['a'][0] != '2' else None
    monkeypatch.setattr(dp.host, 'invoke', invoke)
    seen = []
    rows = dp.deployed_rows(['a!1', 'a!2', 'nope', 'a!3'], on_row=lambda r: seen.append(r['mr']))
    assert seen == [r['mr'] for r in rows]
    assert [(r['mr'], r['state']) for r in rows] == [('a!1', 'DEPLOYED'), ('a!2', 'NOT-DEPLOYED'), ('nope', 'BAD-REF'), ('a!3', 'DEPLOYED')]
    assert asked.count(('repo.commit', 'rel')) == 1
    p = dp.Probe()
    monkeypatch.setattr(dp.host, 'invoke', lambda v, a: dp.host._fail('x', True) if v == 'repo.base' and a['a'][0] == '3' else invoke(v, a))
    assert [r['state'] for m in (['a!3'], ['a!1', 'a!2']) for r in dp.deployed_rows(m, probe=p)] == ['UNKNOWN', 'DEPLOYED', 'NOT-DEPLOYED']   # a!3's lost compare is a!3's alone
    monkeypatch.setattr(dp, 'value', lambda k, d=None: [{'name': 'a', 'deploys': [{'target': t, 'branch': t, 'kind': 'branch-mr'} for t in ('rel', 'rel2')]}] if k == 'repos' else d)
    monkeypatch.setattr(dp.host, 'invoke', lambda v, a: dp.host._fail('x', True) if v == 'repo.base' and a['b'] == 'rel' else {'iid': a['n'], 'state': 'merged', 'merge_commit_sha': '2' * 40, 'target_branch': 'main'} if v == 'mr.get' else invoke(v, a))
    assert [r['state'] for r in dp.deployed_rows(['a!2'])] == ['UNKNOWN', 'NOT-DEPLOYED']   # nor does one target's lost compare count for the next
    deploys = [{'target': 'h', 'ssh': {'host': 'h1', 'repoDir': '/r', 'appDir': '/a'}}, {'target': 's', 'awsStack': 'st'}]
    first, calls, ancestor = threading.Event(), [], dp.local_ancestor
    monkeypatch.setattr(dp, 'value', lambda k, d=None: [{'name': 'a', 'deploys': deploys}] if k == 'repos' else d)
    monkeypatch.setattr(dp, 'add_elapsed', lambda *a, **k: None)
    monkeypatch.setattr(dp, 'local_ancestor', lambda *a: True)
    monkeypatch.setattr(dp.host, 'invoke', lambda verb, a: {'iid': a['n'], 'state': 'merged', 'merge_commit_sha': 'c' * 40, 'merged_at': '2026-12-01T00:00:00Z'} if verb == 'mr.get' else None)
    monkeypatch.setattr(dp, 'bounded_ssh', lambda a, s: calls.append('ssh') or ['HEAD=abc1234 x', 'ANC=yes', 'FILES=1', 'RC=0'])
    monkeypatch.setattr(dp, 'run_exe', lambda *a, **k: calls.append(('aws', first.wait(20))) or type('R', (), {'out': '2026-12-02T00:00:00Z UPDATE_COMPLETE x', 'code': 0, 'err': ''})())
    dp.deployed_rows(['a!4', 'a!5', 'a!6', 'a!7'], on_row=lambda r: first.set())
    assert sorted(calls, key=str) == [('aws', True), 'ssh'], calls
    deploys[:] = [{'target': 't', 'tag': 'v1'}]
    fetching, twice = [], threading.Event()

    def git(co, *a, **k):
        if a[0] == 'fetch':   # slow: without the lock a second MR fetches the tags meanwhile
            fetching.append(1)
            twice.set() if len(fetching) > 1 else twice.wait(0.5)
            fetching.pop()
        return type('R', (), {'code': 0, 'out': 'v1'})()
    monkeypatch.setattr(dp, '_git', git)
    assert [r['state'] for r in dp.deployed_rows(['a!8', 'a!9'])] == ['DEPLOYED'] * 2 and not twice.is_set()
    monkeypatch.setattr(dp, '_git', lambda *a, **k: type('R', (), {'code': codes.pop(0), 'out': ''})())
    codes = [0, 1, 128, -1]   # yes, no, a commit the checkout lacks, a hung git
    assert [ancestor(str(tmp_path), 'x', 'y') for _ in range(4)] == [True, False, None, None]
    codes = [0, 128]
    assert [dp.local_same(str(tmp_path), 'x', 'y', ['f']) for _ in range(2)] == [True, None]


def test_send_http_gives_code_0_when_nothing_answers():
    import urllib.request
    from pokey.lib import api
    no_proxy = [urllib.request.ProxyHandler({})]   # stays local
    assert api.send_http('GET', 'http://127.0.0.1:9/', {}, None, '', 2, handlers=no_proxy)[0] == 0


def test_a_released_seat_never_comes_back(tmp_path, monkeypatch):
    """A look at the seats read the file before the release: its write brings nothing back; a seat still held gets its new 'seen'."""
    import os
    from pokey.lib import seat
    monkeypatch.setattr(seat.paths, 'kit_path', lambda *a, **k: str(tmp_path.joinpath(*a)))
    monkeypatch.setattr(seat, 'update_lease', lambda v: v.update(seen='12:00') or True)
    sx, o = seat.Seats(), {'agent': 'checky:T1', 'holderPid': 1, 'since': seat.clock.now(naive=True).isoformat()}
    f = os.path.join(sx.seats, 'a.json')
    assert sx.lease_live(dict(o), f) and not os.path.exists(f)
    with open(f, 'w', encoding='utf-8') as fh:
        json.dump(o, fh)
    assert sx.lease_live(dict(o), f) and seat._read(f)['seen'] == '12:00'


def test_seat_data_lists_one_runs_seat_logins_for_data_created(monkeypatch):
    from pokey.lib import targets
    made = {'qa-r-s1': {'seat': True, 'run': 'r', 'tenant': 'jr', 'role': 'admin'}, 'qa-x-s1': {'seat': True, 'run': 'x'}}
    monkeypatch.setattr(targets, 'pokey_targets', lambda: {'data': {'targets': {'t': {'created': made}}}})
    assert targets.seat_data('r') == ['seat login qa-r-s1 created on t, tenant jr, role admin'] and targets.seat_data('r2') == []
    monkeypatch.setattr(targets, 'pokey_targets', lambda: (_ for _ in ()).throw(RuntimeError('no file')))
    assert targets.seat_data('r') == []


def test_user_store_rows_off_and_forgotten(tmp_path, monkeypatch, capsys):
    """deactivate never sends an unfilled {id}; -StoreOnly marks the row without a call; forget drops only a dead login, and an emptied entry."""
    import json
    from _kit import cli
    from pokey.lib import users
    f, sent, there = tmp_path / 'logins.json', [], []
    live = {'api': 'http://h', 'users': {'shared': ['s', 'x'], 'a': ['a', 'x'], 'b': ['b', 'x']}, 'created': {'a': {'tenant': 'd'}, 'b': {'tenant': 'd', 'ids': {'uid': 7}}}}
    f.write_text(json.dumps({'targets': {'t': live, 'stray': {'users': {'z': ['z', 'secret:targets/stray/z/password']}, 'created': {'z': {}}}}}), encoding='utf-8')
    get = lambda: json.loads(f.read_text(encoding='utf-8'))['targets']
    find = {'path': '/find/{login}', 'match': 'login', 'save': {'uid': 'id'}}
    monkeypatch.setattr(users, 'pokey_targets', lambda: {'file': str(f), 'data': {'targets': get()}})
    monkeypatch.setattr(users, 'user_recipe', lambda target: {'name': 'r', 'find': find, 'deactivate': [find, {'method': 'DELETE', 'path': '/u/{uid}'}]})
    monkeypatch.setattr(users.api_mod, 'call', lambda path, method, *a, **k: (sent.append(f'{method} {path}') or ['HTTP 200', json.dumps(there)], None))
    ops = []
    monkeypatch.setattr(users, 'secret_op', lambda verb, name, value=None: ops.append((verb, name)))
    run = lambda action, name, target='t', **k: users.user(action, target=target, name=name, **k)
    with pytest.raises(cli.Stop):   # the app does not list it: no DELETE /u/{uid}
        run('deactivate', 'a')
    assert sent == ['GET /find/a'] and 'deactivated' not in get()['t']['created']['a']
    assert run('forget', 'a') == 1 == run('forget', 'shared') == run('deactivate', 'shared', store_only=True)
    sent.clear()
    assert run('deactivate', 'a', store_only=True) == 0 == run('forget', 'a') and not sent and 'a' not in {**get()['t']['users'], **get()['t']['created']}
    there.append({'login': 'b'})   # listed without its id: the stored one is used
    assert run('deactivate', 'b') == 0 and sent[-1] == 'DELETE /u/7' and get()['t']['created']['b']['deactivated']
    assert run('forget', 'nobody') == 2 and run('forget', 'z', 'stray') == 0 and list(get()) == ['t'] and ops == [('delete', 'targets/stray/z/password')]
    assert get()['t']['users'] == {'shared': ['s', 'x']} and '/x' not in capsys.readouterr().out
    monkeypatch.setattr(users, 'secret_store', lambda: 'vault')   # deactivate dropped the row naming the secret: forget still deletes it
    assert run('forget', 'b') == 0 and ops[-1] == ('delete', 'targets/t/b/password')
    monkeypatch.setattr(users, 'secret_store', lambda: 'file')
    old = {'tenant': 'd', 'ids': {'uid': 7}, 'deactivated': 'x'}
    f.write_text(json.dumps({'targets': {'t': {'api': 'http://h', 'users': {}, 'created': {'c': old}}}}), encoding='utf-8')
    recipe = {'name': 'r', 'roles': {'admin': {}}, 'create': [{'method': 'POST', 'path': '/u', 'save': {'uid': 'id'}}],
              'deactivate': [{'method': 'POST', 'path': '/off', 'body': {'id': '{uid}'}}]}
    monkeypatch.setattr(users, 'user_recipe', lambda target: recipe)
    there[:] = [{'login': 'c'}]
    assert run('create', 'c', role='admin', tenant='e') == 0 and not get()['t']['created']['c']['ids']   # made again elsewhere: never the old account's id
    recipe['deactivate'] = [{'method': 'POST', 'path': '/off', 'body': {'id': '{nope}'}}]
    sent.clear()
    with pytest.raises(cli.Stop):   # an unfilled name in a body is not sent either
        run('deactivate', 'c')
    assert not sent


def test_user_create_keeps_a_secret_ref_and_login_tenant_follows_api(tmp_path, monkeypatch, capsys):
    """user create on a login stored as secret:<name> uses the resolved password and keeps the ref; ui login's tenant chain is api's."""
    import json
    from pokey.lib import common, targets, users
    ref = 'secret:targets/t/qa1/password'
    tt = {'api': 'http://h', 'production': False, 'users': {'qa1': ['qa1', ref]}, 'created': {}}
    f = tmp_path / 'targets.local.json'
    f.write_text(json.dumps({'targets': {'t': tt}}), encoding='utf-8')
    ops, seen = [], []
    monkeypatch.setattr(users, 'pokey_targets', lambda: {'file': str(f), 'data': {'targets': {'t': tt}}})
    monkeypatch.setattr(users, 'user_recipe', lambda target: {'name': 'r', 'roles': {'admin': {}}, 'find': [{'path': '/u'}], 'create': [{'path': '/u'}]})
    monkeypatch.setattr(users, 'user_step', lambda st, v, *a: seen.append(v['password']) or {'id': 1})
    monkeypatch.setattr(users, 'secret_store', lambda: 'vault')
    for m in (common, users):
        monkeypatch.setattr(m, 'secret_op', lambda verb, name, value=None: ops.append(verb) or ('pw-real' if verb == 'get' else None))
    assert users.user('create', target='t', name='qa1', role='admin', run='') == 0
    assert seen == ['pw-real'] and 'set' not in ops and json.loads(f.read_text(encoding='utf-8'))['targets']['t']['users']['qa1'] == ['qa1', ref]
    assert not json.loads(f.read_text(encoding='utf-8'))['targets']['t']['created']   # it was there: still a shared login
    assert 'SETUP_CHANGE' not in capsys.readouterr().out   # nothing to remove: deactivate refuses a shared login
    assert users.user('deactivate', target='t', name='qa1') == 1
    with monkeypatch.context() as mp:
        mp.setattr(users, 'pokey_targets', lambda: {'file': str(f), 'data': {'targets': {'t': {**tt, 'created': {'qa1': {'tenant': ''}}}}}})
        assert users.user('create', target='t', name='qa1', role='admin', run='') == 0 and 'SETUP_CHANGE: test login qa1 (admin) reused' in capsys.readouterr().out
    f.write_text(json.dumps({'targets': {'t': tt}}), encoding='utf-8')
    from _kit import cli
    seen.clear()
    monkeypatch.setattr(users, 'user_step', lambda st, v, *a: seen.append(v['password']) or ((_ for _ in ()).throw(RuntimeError('500')) if st['path'] == '/c' else None))
    monkeypatch.setattr(users, 'user_recipe', lambda target: {'name': 'r', 'roles': {'admin': {}}, 'find': [{'path': '/f'}], 'create': [{'path': '/c'}]})
    with pytest.raises(cli.Stop):   # a failed create: the ref and its secret stay
        users.user('create', target='t', name='qa1', role='admin', run='')
    assert seen[1] == 'pw-real' and 'delete' not in ops and json.loads(f.read_text(encoding='utf-8'))['targets']['t']['users']['qa1'] == ['qa1', ref]
    monkeypatch.setattr(users, 'secret_store', lambda: 'file')   # a stored password and its created row come back as they were
    was = {'users': {'qa1': ['qa1', 'pw']}, 'created': {'qa1': {'tenant': '', 'role': 'admin', 'ids': {'id': 4}, 'seat': True}}}
    f.write_text(json.dumps({'targets': {'t': {**tt, **was}}}), encoding='utf-8')
    monkeypatch.setattr(users, 'pokey_targets', lambda: {'file': str(f), 'data': {'targets': {'t': {**tt, **was}}}})
    with pytest.raises(cli.Stop):
        users.user('create', target='t', name='qa1', role='admin', run='')
    got = json.loads(f.read_text(encoding='utf-8'))['targets']['t']
    assert {k: got[k] for k in was} == was
    monkeypatch.setattr(users, 'pokey_targets', lambda: {'file': str(f), 'data': {'targets': {'t': tt}}})
    monkeypatch.setattr(users, 'secret_store', lambda: 'vault')
    tt['created']['qa1'] = {'tenant': ''}
    f.write_text(json.dumps({'targets': {'t': tt}}), encoding='utf-8')
    ops.clear()
    for m in (common, users):   # the ref is gone from the store: create on an existing account refuses, deactivate still runs
        monkeypatch.setattr(m, 'secret_op', lambda verb, name, value=None: ops.append(verb) or ((_ for _ in ()).throw(LookupError(name)) if verb == 'get' else None))
    monkeypatch.setattr(users, 'user_step', lambda st, v, *a: {'id': 1})
    monkeypatch.setattr(users, 'user_recipe', lambda target: {'name': 'r', 'roles': {'admin': {}}, 'find': [{'path': '/f'}], 'create': [{'path': '/c'}]})
    with pytest.raises(cli.Stop):
        users.user('create', target='t', name='qa1', role='admin', run='')
    assert 'set' not in ops and json.loads(f.read_text(encoding='utf-8'))['targets']['t']['users']['qa1'] == ['qa1', ref]
    monkeypatch.setattr(users, 'user_recipe', lambda target: {'name': 'r', 'deactivate': [{'path': '/d'}]})
    assert users.user('deactivate', target='t', name='qa1') == 0
    t = {'defaultTenant': 'd', 'created': {'a': {'tenant': 'c'}}, 'userAuth': {'a': {'tenant': 'u'}}, 'profiles': {'p': {'fields': {'tenant': 'f'}}}}
    assert [targets.login_tenant(t, 'a', 'g'), targets.login_tenant(t, 'a'), targets.login_tenant({**t, 'userAuth': {}}, 'a'),
            targets.login_tenant(t, 'p'), targets.login_tenant(t, 'x')] == ['g', 'u', 'c', 'f', 'd']
    typed = []   # ui login types the same chain's tenant: given, else the login's own (KA8-03u)
    monkeypatch.setattr(users, 'pokey_targets', lambda: {'file': '', 'data': {'targets': {'t': {**t, 'users': {'a': ['a', 'pw']}}}}})
    monkeypatch.setattr(users, 'user_recipe', lambda target: {'app': {'steps': [{'into': 'ten', 'text': '{tenant}'}]}})
    monkeypatch.setattr('pokey.lib.ui.ui_call', lambda verb, *a: typed.append(a[0]) if verb == 'type' else [])
    assert users.ui_login('t', 'a') == 0 == users.ui_login('t', 'a', tenant='g') and typed == ['u', 'g'], typed


def test_a_cookie_of_an_https_login_goes_to_https_only():
    """Kit review 2026-12-30: a login that https redirects to http sent its new session cookie along in clear text. A login over http (a local app) keeps its cookie."""
    import email, http.cookiejar, types, urllib.request
    from pokey.lib.api import HttpsCookies

    def sent(login, then):
        jar, req = http.cookiejar.CookieJar(HttpsCookies()), urllib.request.Request(then)
        head = email.message_from_string('Set-Cookie: sid=made-up; Path=/\n\n')
        jar.extract_cookies(types.SimpleNamespace(info=lambda: head), urllib.request.Request(login))
        jar.add_cookie_header(req)
        return req.get_header('Cookie')
    assert sent('https://h.test/login', 'http://h.test/x') is None
    assert sent('https://h.test/login', 'https://h.test/x') == sent('http://h.test/login', 'http://h.test/x') == 'sid=made-up'


def test_a_saved_login_is_a_private_file(kit_env, tmp_path, monkeypatch):
    """Kit review 2026-12-30: a login was saved as <user>.txt, which every agent's cat and wide search could print. By script the saved login still serves the next call."""
    import fnmatch
    import os
    from _kit import paths, private_files as pf
    from pokey.lib import api
    f = tmp_path / 'targets.json'
    f.write_text('{}')
    t = {'api': 'http://127.0.0.1:9', 'auth': {'type': 'login', 'path': '/login', 'body': {'u': '{user}'}, 'tokenField': 'token'}, 'users': {'bob': ['bob', 'made-up']}}
    went = []

    def send(method, uri, h, *a, **k):
        went.append((uri.rsplit('/', 1)[-1], h.get('Authorization')))
        return (200, '{"token": "made-up-token"}', 'application/json', {})
    monkeypatch.setattr(api, 'targets_file', lambda *a, **k: str(f))
    monkeypatch.setattr(api, 'pokey_targets', lambda *a, **k: {'data': {'targets': {'t': t}, 'default': 't'}})
    monkeypatch.setattr(api, 'send_http', send)
    old = os.path.join(paths.kit_path('tokens', create=True), 't--bob.txt')
    with open(old, 'w', encoding='utf-8') as fh:
        fh.write('made-up')   # saved before .key: an agent could still print it
    for _ in range(2):
        api.call('/x', target='t', as_='bob')
    assert [n for n, _ in went] == ['login', 'x', 'x'] and went[2][1] == 'Bearer made-up-token', went
    t.update(web='https://{tenant}.app.test/home', api='https://api.app.test')
    went.clear()
    for path in ('http://other.test/x', 'http://api.app.test@other.test/x', 'https://two.app.test.other.test/x', '@other.test/x', '.other.test/x', 'http://api.app.test/x'):   # another host, or no TLS: never the login
        with pytest.raises(api.ApiError, match='is not an address of target'):
            api.call(path, target='t', as_='bob', tenant='two')
    from _kit import adapters
    with monkeypatch.context() as mp:   # an adapter's login neither
        mp.setattr(adapters, 'load', lambda *a: went.append(a))
        mp.setitem(t, 'auth', {'type': 'signed'})
        with pytest.raises(api.ApiError, match='is not an address of target'):
            api.call('https://other.test/x', target='t', as_='bob')
    assert not went
    t['api'] = 'http://127.0.0.1:9'
    api.call('http://127.0.0.1:9/y', target='t', as_='bob')
    api.call('https://TWO.app.test/z', target='t', as_='bob', tenant='two', tenant_given=True)
    api.call('http://other.test/open', target='t', anonymous=True)
    assert [(n, bool(a)) for n, a in went if n != 'login'] == [('y', True), ('z', True), ('open', False)], went
    for n in os.listdir(paths.kit_path('tokens')):
        'two' in n and os.remove(os.path.join(paths.kit_path('tokens'), n))
    d = paths.kit_path('tokens')
    saved = os.listdir(d)
    assert pf.by_name(os.path.join(d, 't-bob.key.123.tmp')) == 'holder' and fnmatch.fnmatchcase('t-bob.key.123.tmp', '*.key.*.tmp') and '*.key.*.tmp' in pf.SKIP_NAMES   # half written
    assert len(saved) == 1 and all(pf.by_name(os.path.join(d, n)) == 'holder' and any(fnmatch.fnmatchcase(n.lower(), g) for g in pf.SKIP_NAMES) for n in saved), saved


def test_body_file_extension_is_safe_and_no_user_reaches_the_calls_log(monkeypatch):
    from _kit import cli, log
    from pokey.lib import api
    head = {'content-disposition': 'inline; filename="=?UTF-8?Q?a.png?="'}   # an encoded word: was '.png?=', Errno 22
    assert api._ext(head, 'image/png', b'x') == '.png'
    rows = []
    monkeypatch.setattr(api, 'call', lambda *a, **k: (['NO-USER x in target t'], 2))
    monkeypatch.setattr(log, 'write_log', lambda stream, event='', fields=None, who_=None: rows.append((event, fields or {})))
    assert cli.run_verb('pokey.py', 'api', api.api, ['/x']) == 2
    assert [f['error'] for e, f in rows if e == 'end'] == ['NO-USER x in target t']


@pytest.mark.real
def test_ssh_check_says_old_only_for_installed_files_newer_than_the_service(tmp_path, monkeypatch):
    import os, shutil, subprocess
    from pokey.lib import deployed
    git = shutil.which('git')
    bash = next(b for b in (os.path.join(os.path.dirname(os.path.dirname(git)), 'bin', 'bash.exe'), shutil.which('bash')) if b and os.path.isfile(b))
    repo, app = tmp_path / 'repo', tmp_path / 'app'
    for d in (repo, app):
        d.mkdir()
        (d / 'a.txt').write_text('1', encoding='utf-8')
    for args in (['init', '-q'], ['add', '-A'], ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'a']):
        subprocess.run([git, '-C', str(repo), *args], check=True)
    spec = {'repoDir': repo.as_posix(), 'appDir': app.as_posix(), 'service': 'x', 'sudo': False}
    for since, old in (('2000-01-01', True), ('2999-01-01', False), ('', False)):
        monkeypatch.setattr(deployed, 'ssh_service_cmd', lambda *a: f'echo {since}')
        out = subprocess.run([bash, '-s'], input=deployed.ssh_script(spec, 'HEAD').encode(), capture_output=True, timeout=60).stdout.decode()
        assert ('OLD=yes' in out) is old and 'RC=0' in out, (since, out)
