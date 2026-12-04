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


def test_http_module_not_shadowed_by_the_sender():
    import http
    from pokey.lib import api   # login() builds http.cookiejar.CookieJar: a function named http broke it (retro tidy-17)
    assert api.http is http


def test_send_http_gives_code_0_when_nothing_answers():
    import urllib.request
    from pokey.lib import api
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # no proxy: stays local
    assert api.send_http('GET', 'http://127.0.0.1:9/', {}, None, '', 2, opener=op)[0] == 0
