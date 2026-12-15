"""pokey api: the 'command' auth signer runs as an argument list, through the shell only with | > < & ^. Usage: python -X utf8 kitlib/tests/kit_tests.py --area api-signer. Exit codes: pytest's (0 pass, 1 a test failed)."""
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


@pytest.mark.real   # the area's smoke: a real shell pipe into a real signer process
def test_command_signer_with_a_pipe_runs_through_the_shell():
    code = "import sys;print('X-Sig: '+sys.stdin.read().strip())"
    a = {'cmd': f'echo {{method}} | "{sys.executable}" -c "{code}"'}
    h = auth_headers('command', a, ('u', 'p'), '', 'post', 'http://h', '', lambda s: s)
    assert h == {'X-Sig': 'POST'}


def test_command_signer_missing_program_gives_no_headers():
    h = auth_headers('command', {'cmd': 'no-such-signer-xyz {url}'}, ('u', 'p'), '', 'GET', 'http://h', '', lambda s: s)
    assert h == {}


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


@pytest.mark.parametrize('err', [BrokenPipeError(), OSError(22, 'Invalid argument')])
def test_api_keeps_rc_when_the_output_pipe_closes(monkeypatch, err):
    """A closed stdout pipe (| head; Windows: OSError 22) ends the print loop through cli.pipe_closed with the call's rc."""
    from _kit import cli
    from pokey.lib import api
    monkeypatch.setattr(api, 'call', lambda *a, **k: (['HTTP 200', 'x'], 0))
    seen = []
    monkeypatch.setattr(cli, 'pipe_closed', lambda e: seen.append(e) or True)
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


def test_read_only_tenant_refuses_api_writes_and_seat_creates(tmp_path, monkeypatch, capsys):
    """qa.readOnlyTenants {target: [tenant]}: api POST / PUT / DELETE refuse (rc 1) with no call; a seat uses an existing login, or says NOT_TESTED; seat logins list as data_created."""
    from pokey.lib import api, seat, targets
    tg = {'users': {'admin': ['admin', 'pw']}, 'defaultTenant': 'jr', 'api': 'http://h/{tenant}', 'defaultUser': 'admin',
          'created': {'qa-r-s1': {'seat': True, 'run': 'r', 'tenant': 'jr', 'role': 'admin'}}}
    data = {'default': 't', 'targets': {'t': tg}}
    f = tmp_path / 'targets.local.json'
    f.write_text('{}', encoding='utf-8')
    monkeypatch.setattr(targets, 'setting', lambda k, d=None: {'t': ['JR']} if k == 'qa.readOnlyTenants' else d)
    for mod in (api, seat):
        monkeypatch.setattr(mod, 'pokey_targets', lambda: {'file': str(f), 'data': data})
    monkeypatch.setattr(targets, 'pokey_targets', lambda: {'file': str(f), 'data': data})
    monkeypatch.setattr(api, 'targets_file', lambda: str(f))
    for m in ('POST', 'PUT', 'PATCH', 'DELETE'):
        lines, rc = api.call('/x', m, '{}', 't', 'admin')
        assert rc == 1 and 'read-only' in lines[0] and 'NOT_TESTED' in lines[0]
    s = seat.seat_login(None, 't', '', {'name': 'web', 'kind': 'web'}, 'r2')
    assert 'read-only' in s['why'] and not s.get('create') and not s.get('refuse')
    assert api.call('/x', 'PUT', '{}', 'T', 'admin')[1] == 1   # target name in another case
    from pokey.lib import users
    monkeypatch.setattr(users, 'pokey_targets', lambda: {'file': str(f), 'data': data})
    monkeypatch.setattr(users, 'user_recipe', lambda t: {'name': 'r', 'roles': {}})
    monkeypatch.setattr(users.api_mod, 'call', lambda *a, **k: pytest.fail('a recipe step reached the api'))
    for act in ('create', 'reset', 'deactivate'):
        assert users._user(act, 'T', 'qa-x', 'admin', '', '', 'r', '', True, '', '') == 1
    import contextlib, types
    sx = types.SimpleNamespace(locked=contextlib.nullcontext, list=lambda: [], marks=str(tmp_path), seats=str(tmp_path))
    monkeypatch.setattr(seat, 'seat_recipe', lambda t: {'seats': {}})
    tg['created']['qa-o-s1'] = {'seat': True, 'run': 'o', 'tenant': 'other'}
    seat._cleanup(sx, False, 'r', True)
    out = capsys.readouterr().out
    assert 'qa-o-s1' in out and 'qa-r-s1' not in out   # the read-only tenant's seat login is left to the owner
    del tg['users']['admin']
    s = seat.seat_login(None, 't', '', {'name': 'web', 'kind': 'web'}, 'r2')
    assert s['refuse'] and 'NOT_TESTED' in seat.format_login(s, 't') and not s.get('create')
    assert targets.seat_data('r') == ['seat login qa-r-s1 created on t, tenant jr, role admin'] and targets.seat_data('r2') == []


def test_send_http_gives_code_0_when_nothing_answers():
    import urllib.request
    from pokey.lib import api
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # no proxy: stays local
    assert api.send_http('GET', 'http://127.0.0.1:9/', {}, None, '', 2, opener=op)[0] == 0
