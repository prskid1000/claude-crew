"""Sessions from the OS process list (bossy/lib/sessions.py process_sessions, owner 2026-12-04): this kit's claude processes joined to
their live-sessions rows; unregistered ones listed; claude outside the kit apart; the desktop app and gone rows dropped.
Usage: pytest tests/py -m bossy. Exit codes: pytest's."""
import datetime
import json
import os

import pytest

T0 = datetime.datetime(2026, 12, 4, 9, 0, tzinfo=datetime.timezone.utc)
pytestmark = pytest.mark.bossy


def _p(pid, name, cl='', ppid=1, ws=2 ** 30, path=''):
    return {'Id': pid, 'ParentId': ppid, 'Name': name, 'CommandLine': cl, 'Path': path, 'WorkingSet': float(ws), 'Created': T0}


def test_process_sessions(kit_env, tmp_path, monkeypatch):
    from _kit import paths
    from bossy.lib import sessions, util
    clone = tmp_path / 'clone'
    (clone / 'skills' / 'bossy').mkdir(parents=True)
    other = os.path.abspath(os.sep)   # tmp_path may sit inside a kit (the runtime folder): the drive root holds none
    d = paths.kit_path('live-sessions', create=True)
    for sid, pid in (('s1', 100), ('gone', 999)):
        with open(os.path.join(d, f'{sid}.json'), 'w', encoding='utf-8') as f:
            json.dump({'session': sid, 'name': f'codebase-{sid}', 'holderPid': pid, 'holderStart': '2026-12-04T09:00:00.5000000Z',
                       'started': '2026-12-04T09:00:01Z', 'seen': paths.kit_stamp()}, f)
    monkeypatch.setattr(util, 'holder_alive', lambda r: str(r.get('holderPid')) == '100')
    monkeypatch.setattr(sessions, '_ROWS', None)
    monkeypatch.setattr(sessions, '_ME', {'holderPid': 100, 'holderStart': ''})
    procs = [_p(100, 'claude.exe', r'C:\u\.local\bin\claude.exe'), _p(101, 'node.exe', 'node x.js', ppid=100),
             _p(200, 'node.exe', r'node C:\npm\node_modules\@anthropic-ai\claude-code\cli.js'),
             _p(300, 'claude.exe'), _p(400, 'claude.exe', r'C:\AnthropicClaude\claude.exe --type=renderer'),
             _p(600, 'claude', f'claude --add-dir "{clone}"'), _p(700, 'node.exe', r'python -X utf8 D:\x\.claude\skills\pokey\lib\browser.py')]
    cwd = {100: str(tmp_path), 200: os.path.join(kit_env, 'skills'), 300: other, 600: ''}
    r = sessions.process_sessions(procs, cwd_of=lambda pid: cwd.get(pid, ''))
    by = {s['holderPid']: s for s in r['sessions']}
    assert set(by) == {100, 200, 600}   # 999's process is gone, 300 is outside the kit, 400 the desktop app, 700 a kit script
    assert by[100]['name'] == 'codebase-s1' and by[100]['registered'] and by[100]['me'] and by[100]['ram'] == 2.0
    assert by[200]['name'] == 'unregistered' and not by[200]['registered'] and by[200]['cwd'].endswith('skills')
    assert by[600]['cwd'] == str(clone)   # the command line when the cwd is unreadable: a kit clone counts
    assert [(o['pid'], o['cwd']) for o in r['other']] == [(300, other)]
    json.dumps(r)   # the report writes it as is


def test_kit_of(kit_env, tmp_path):
    from bossy.lib import sessions
    assert sessions.kit_of(str(tmp_path)) == 'this' and sessions.kit_of(kit_env) == 'this'
    assert sessions.kit_of(os.path.join(kit_env, 'skills', 'crafty')) == 'this'
    assert sessions.kit_of('') == ''


def test_unparsable_stamp_is_never_fresh(kit_env):
    from bossy.lib import sessions
    assert not sessions.session_fresh({'beat': 'not a time'}) and not sessions.session_fresh({})
    assert sessions._mins('bad') == float('inf')
