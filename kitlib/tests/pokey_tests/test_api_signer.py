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
def test_api_path_flag_aliases_and_usage_echoes_the_args(flag):
    """-Uri / -Url / -Endpoint bind to path; without a path the usage stop echoes what it received."""
    from _kit import cli
    from pokey.lib.api import api
    assert cli.parse(api, [flag, '/x', '-Target', 't'], 'api')[1]['path'] == '/x'
    with pytest.raises(cli.Stop) as e:
        api(target='stg')
    assert 'target=stg' in e.value.msg and e.value.code == 2


def test_api_keeps_rc_when_the_output_pipe_closes(monkeypatch):
    """A closed stdout pipe (| head) ends the print loop quietly with the call's rc."""
    from pokey.lib import api
    monkeypatch.setattr(api, 'call', lambda *a, **k: (['HTTP 200', 'x'], 0))
    def broken(*a, **k):
        raise BrokenPipeError
    monkeypatch.setattr('builtins.print', broken)
    assert api.api('/x') == 0


def test_deployed_takes_env_and_names_mrs_in_its_usage(capsys):
    """deployed takes -Env as the target; without -Mrs it stops with exit 2 and shows the -Mrs usage."""
    from _kit import cli
    from pokey.lib.deployed import deployed
    assert cli.parse(deployed, ['-Env', 'staging', '-Mrs', 'a!1'], 'deployed')[1]['target'] == 'staging'
    with pytest.raises(cli.Stop) as e:
        deployed()
    assert '-Mrs <repo>!<iid>' in e.value.msg and e.value.code == 2


def test_send_http_gives_code_0_when_nothing_answers():
    import urllib.request
    from pokey.lib import api
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # no proxy: stays local
    assert api.send_http('GET', 'http://127.0.0.1:9/', {}, None, '', 2, opener=op)[0] == 0
