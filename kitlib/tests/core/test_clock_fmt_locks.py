"""_kit.clock, _kit.fmt, _kit.locks, _kit.proc.git (the shared core of the simplify pass).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area clock-fmt-locks. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime as dt
import os
import os.path as osp
import subprocess
import sys

import pytest

from _kit import clock, fmt, leases, locks, proc


def test_clock_parse_now_minutes(monkeypatch):
    z = clock.parse('2026-12-04T10:00:00.1234567Z')
    assert z.tzinfo and z.astimezone(dt.timezone.utc).hour == 10 and z.microsecond == 123456
    assert clock.parse('12/04/2026 10:00:00') == clock.parse('2026-12-04T10:00:00') and clock.parse('junk') is None and clock.parse('') is None
    assert clock.parse('2026-12-04T10:00:00Z', naive=True).tzinfo is None
    monkeypatch.setenv('KIT_NOW', '2026-12-04T10:30:00Z')
    assert clock.now() == z.replace(microsecond=0) + dt.timedelta(minutes=30) and clock.now(naive=True).tzinfo is None
    assert round(clock.minutes_since('2026-12-04T10:00:00Z')) == 30 and clock.minutes_since(None) is None
    assert clock.minutes_since('junk', missing=float('inf')) == float('inf')
    assert leases._now() == clock.now()   # parity: _kit.clock.now honours the fake clock in leases too
    from _kit import paths
    assert paths.kit_stamp() == clock.stored() == '2026-12-04T10:30:00.000Z' and clock.stamp('file') == '20261204-103000'
    assert clock.stored(clock.epoch('2026-12-04T10:30:00.250Z')) == '2026-12-04T10:30:00.250Z' and clock.stored(0) == '1970-01-01T00:00:00.000Z'   # epoch seconds in


def test_clock_since_ticks(monkeypatch):
    monkeypatch.setenv('KIT_NOW', '2026-12-04T10:30:00Z')
    at = clock.now()
    assert clock.since('90m') == at - dt.timedelta(minutes=90) and clock.since('2h') == at - dt.timedelta(hours=2)
    assert clock.since('3') == clock.since('3d') == at - dt.timedelta(days=3) and clock.since('') is None
    assert clock.since('2026-12-01T00:00:00Z') == clock.parse('2026-12-01T00:00:00Z') and clock.since('2026-12-01').tzinfo
    assert clock.since('20261201') == clock.since('2026-12-01')   # a date, not a count of days
    for bad in ('5w', 'yesterday', '-2h', '999999d'):
        with pytest.raises(ValueError):
            clock.since(bad)
    assert clock.net_ticks('1970-01-01T00:00:00Z') == clock.EPOCH_TICKS and clock.net_ticks(1.5) == clock.EPOCH_TICKS + 15000000
    assert clock.net_ticks('0001-01-01T00:00:00Z') == 0 and clock.net_ticks(None) == clock.net_ticks('junk') == 0
    assert clock.MIN < clock.parse('1900-01-01T00:00:00Z')


def test_paths_glob_tree(tmp_path, monkeypatch):
    from _kit import paths
    exe = tmp_path / 'Google' / 'Chrome' / 'Application' / 'chrome.exe'
    exe.parent.mkdir(parents=True)
    exe.write_text('')
    edge = tmp_path / 'pf' / 'Microsoft' / 'Edge' / 'Application' / 'msedge.exe'
    edge.parent.mkdir(parents=True)
    edge.write_text('')
    monkeypatch.setenv('CHROME_PATH', str(tmp_path / 'none'))
    monkeypatch.setenv('ProgramFiles', str(tmp_path / 'pf'))
    monkeypatch.setenv('ProgramFiles(x86)', str(tmp_path / 'pf'))
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    assert paths.find_browser() == osp.join(str(tmp_path), 'Google', 'Chrome', 'Application', 'chrome.exe')   # one list (report pdf + pokey): Chrome before Edge
    monkeypatch.setenv('CHROME_PATH', str(exe))
    assert paths.find_browser() == str(exe)   # CHROME_PATH first
    import re
    m = lambda g, p, ci=False: bool(re.match(paths.glob_rx(g, ci), p))
    assert m('src/**/*.py', 'src/a/b/c.py') and m('src/**/*.py', 'src/c.py') and not m('src/*.py', 'src/a/c.py')
    assert m('docs/', 'docs/a/b.md') and m('./x/{a, b}.js', 'x/b.js') and not m('x/{a,b}.js', 'x/c.js')
    assert not m('SRC/*.PY', 'src/a.py') and m('SRC/*.PY', 'src/a.py', ci=True) and not m('a?c', 'a/c')
    f = tmp_path / 'k' / 'kitlib' / 'bossy' / 'kitbag.py'
    f.parent.mkdir(parents=True)
    f.write_text('')
    k = str(tmp_path / 'k')
    assert paths.is_kit_tree(k) and not paths.is_kit_tree(str(tmp_path)) and not paths.is_kit_tree('')
    assert paths.same(k + os.sep, k.upper() if os.name == 'nt' else k) and not paths.same(k, '') and paths.full(None) == ''
    assert list(paths.walk_up(str(f.parent), k)) == [paths.full(f.parent), paths.full(f.parent.parent), paths.full(k)]
    assert list(paths.walk_up(k))[-1] == osp.dirname(list(paths.walk_up(k))[-1])   # no stop: up to the drive root
    os.utime(str(f), ns=(0, 1_500_000_000))
    assert paths.file_ticks(str(f)) == clock.EPOCH_TICKS + 15_000_000 and paths.file_ticks(str(tmp_path / 'none')) is None
    assert paths.hash_text('a', 'MD5', 12) == paths.hash_text('a', 'MD5')[:12] == '0CC175B9C0F1'


def test_clock_epoch_fmt_num_text():
    from _kit.clock import epoch
    from _kit.fmt import num_text, text_of, value_text
    assert epoch('1970-01-01T00:01:00Z') == 60.0 and epoch('junk') == 0.0 and epoch(None) == 0.0
    assert num_text(12.0) == '12' and num_text(1.5) == '1.5' and num_text(None) == 'None' and num_text('12.0') == '12.0'
    assert text_of(None) == '' and text_of(2.0) == '2.0' and text_of(False) == 'False'
    assert value_text(None) == '' and value_text([2.0, True, (1.5, None)]) == '2 True 1.5 ' and value_text(1e20) == str(10 ** 20)
    assert fmt.show_text(0.1 + 0.2) == '0.3' and fmt.show_text([7.0, None, True]) == '7  True' and fmt.show_text(1e20, 'E') == '1E+20'
    assert fmt.exact_text(0.1 + 0.2) == '0.30000000000000004' and fmt.exact_text(7.0) == '7' and fmt.exact_text(1e20) == '1e+20'
    assert fmt.tokens('') == 0 and fmt.tokens('abcde') == 2 and fmt.tokens('é') == 1 and fmt.tokens(None) == 0   # bytes, rounded up
    assert fmt.first_line(ValueError('a\r\nb')) == 'a' and fmt.first_line(None) == ''
    assert fmt.as_list(None) == [] and fmt.as_list((1, 2)) == [1, 2] and fmt.as_list('x') == ['x'] and fmt.as_dict([1]) == {}
    assert fmt.as_list(['', 0, {}, 'a'], drop_empty=True) == [{}, 'a'] and fmt.as_list({3}) == [3] and fmt.lower_median([4, 1, 3, 2]) == 2
    from _kit import status   # pre-1970 naive stamps stay readable (Windows astimezone() raises there)
    assert fmt.json_date('0001-01-01T00:00:00') == '0001-01-01T00:00:00' and status._dt('1969-07-20T20:17:00') == dt.datetime(1969, 7, 20, 20, 17)
    assert fmt.fmt_dt('2026-12-04T10:00:00Z').tzinfo is dt.timezone.utc and fmt.fmt_dt('2026-12-04T10:00:00+05:00').tzinfo is None


def test_proc_hidden_flags(monkeypatch):
    assert proc.hidden_flags() == (proc.NO_WINDOW | getattr(__import__('subprocess'), 'CREATE_NEW_PROCESS_GROUP', 0) if os.name == 'nt' else 0)
    assert proc.hidden_flags(group=False, extra=8) == (proc.NO_WINDOW | 8 if os.name == 'nt' else 0)
    p = proc.spawn_hidden([proc.python_exe(), '-c', 'pass'], stdout=-3)
    assert p.wait(30) == 0


def test_proc_hide_console_children(monkeypatch):
    """The _kit import default: a child of a console-less process gets CREATE_NO_WINDOW; a console to share, or DETACHED, is left alone."""
    import subprocess
    import pytest
    if os.name != 'nt':
        pytest.skip('never here: Windows-only wrapper')
    assert getattr(subprocess.Popen.__init__, 'kit_orig', None) is proc.POPEN_INIT
    seen = []
    monkeypatch.setattr(proc, 'POPEN_INIT', lambda self, args, *a, **kw: seen.append(kw.get('creationflags', 0)))
    for console, flags in ((False, None), (False, 0x200), (True, None), (False, 0x08)):   # hidden-ok: DETACHED_PROCESS is left as given
        monkeypatch.setattr(proc, 'has_console', lambda c=console: c)
        subprocess.Popen.__init__(object.__new__(subprocess.Popen), ['x'], **({} if flags is None else {'creationflags': flags}))
    assert seen == [proc.NO_WINDOW, proc.NO_WINDOW | 0x200, 0, 0x08]
    seen.clear()
    subprocess.Popen.__init__(object.__new__(subprocess.Popen), ['x'], *([None] * 12), 0x200)   # creationflags positional: left as given
    assert seen == [0]
    proc.hide_console_children()   # a second install keeps the one wrapper
    assert not hasattr(subprocess.Popen.__init__.kit_orig, 'kit_orig')


def test_fmt_forms():
    assert fmt.ps_num(90.0) == 90 and fmt.ps_num('2.5') == 2.5 and fmt.ps_num('x') == 'x'
    assert fmt.ps_num(0.1 + 0.2, text=True) == '0.30000000000000004' and fmt.ps_num(0.1 + 0.2, text=True, digits=15) == '0.3'
    assert fmt.ps_num(None, text=True) == '' and fmt.ps_num(True, text=True) == 'True' and fmt.ps_num(3.0, text=True) == '3'
    assert fmt.ps_str([1.0, None, True, float('nan'), 1e20]) == '1  True NaN 1E+20'
    assert fmt.json_text({'a': [1, 2.0], 'b': {}}) == '{\n  "a": [\n    1,\n    2.0\n  ],\n  "b": {}\n}'
    import json
    assert json.loads(fmt.json_text([float('nan'), float('-inf'), 1e20], compress=True)) == [None, None, 1e20]
    assert fmt.json_text({'a': 'x '}, compress=True) == '{"a":"x\\u2028"}'


@pytest.mark.real   # another process holds the lock
def test_locks_try_and_hold(tmp_path, monkeypatch):
    p = str(tmp_path / 'x.lock')
    fd = locks.try_lock(p)
    assert fd is not None and locks.try_lock(p) is None
    os.close(fd)
    os.utime(p, (0, 0))
    fd = locks.try_lock(p, stale=10)   # an old lock file is taken over
    assert fd is not None
    os.close(fd)
    from types import SimpleNamespace as NS
    from bossy.lib import supervise_resources as sr
    y, gone = str(tmp_path / 'y'), []
    open(y, 'w').close()
    from _kit import paths
    w = osp.join(paths.kit_path('cache', create=True), f'kit-test-gone-{os.getpid()}.json')   # its data file is gone; a direct holder keeps <w>.lock
    open(w + '.lock', 'w').close()
    ctx = NS(old=lambda p, h: True, gone=lambda p, why: gone.append(p) if p in (locks.lock_path(y), w + '.lock') else None)
    with locks.locked(y):
        assert osp.exists(locks.lock_path(y)) and not osp.exists(y + '.lock')   # nothing beside the data file
    z = str(tmp_path / 'z')   # no data file: its lock file stays on release too (only the cleanup drops it)
    with locks.locked(z):
        pass
    assert osp.exists(locks.lock_path(z))
    kid = subprocess.Popen([sys.executable, '-c', 'import sys; sys.path[:0] = [sys.argv[1]]; from _kit import locks; [locks.try_hold(p) for p in sys.argv[2:]]; print(1, flush=True); sys.stdin.read()',
                            osp.dirname(osp.dirname(locks.__file__)), locks.lock_path(y), w + '.lock'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:   # held by another process: blocks
        assert kid.stdout.readline().strip() == '1' and locks.lock_held(y)
        if sys.platform != 'darwin':   # macOS takes a stale file over
            with pytest.raises(TimeoutError), locks.locked(y, stale=-10):   # end = now: the first refused attempt raises
                pass
        sr.cleanup_locks(ctx)   # the lock cleanup never takes a held lock file ...
    finally:
        kid.stdin.close()
        kid.wait(10)
    assert not locks.lock_held(y) and not gone
    sr.cleanup_locks(ctx)
    assert gone == [locks.lock_path(y), w + '.lock']   # ... and drops it once unheld and old
    os.remove(w + '.lock')
    with locks.machine_lock('Global\\kit-test-' + str(os.getpid()), timeout=5, path=str(tmp_path / 'm')):
        pass
    import contextlib   # POSIX machine_lock: timeout=None waits without a limit (as the Windows mutex does), a number is passed on
    seen = []
    monkeypatch.setattr(locks, 'locked', lambda p, stale=120: seen.append(stale) or contextlib.nullcontext())
    monkeypatch.setattr(locks.os, 'name', 'posix')
    for t in (None, 5):
        with locks.machine_lock('m', timeout=t, path=str(tmp_path / 'm')):
            pass
    monkeypatch.undo()
    assert seen == [None, 5]
    with locks._locked_file('d', str(tmp_path / 'd.lock'), None):   # no limit: the free lock is taken
        pass


def test_a_file_being_replaced_does_not_read_as_missing(tmp_path, monkeypatch):
    """N58: Windows refuses the open for some ms while a file is replaced; the readers took that as 'not there': a live agent fell out of one board read."""
    import builtins
    from _kit import jsonio, status
    f, left, real = tmp_path / 'a.json', [], builtins.open
    f.write_text('{"agent": "a"}', encoding='utf-8')

    def held(p, *a, **k):
        if left and str(p) == str(f):
            left.pop()
            raise PermissionError(13, 'in use', str(p))
        return real(p, *a, **k)
    monkeypatch.setattr(builtins, 'open', held)
    for read in (lambda: jsonio.read_json(f), lambda: status.read_json_files(str(tmp_path))[0]):
        left[:] = [1] * 15
        assert read()['agent'] == 'a' and not left
    left[:] = [1] * 9999   # held for good: given up after 0.1 s
    assert jsonio.read_text(f) is None and len(left) == 9999 - 21
    slept = []
    monkeypatch.setattr(jsonio.time, 'sleep', slept.append)
    assert jsonio.read_text(tmp_path / 'none') is jsonio.read_text(tmp_path) is None and not slept   # missing, or a folder: at once


@pytest.mark.real   # the git wiring itself
def test_proc_git(tmp_path):
    assert proc.git(str(tmp_path), 'init', '-q').code == 0
    r = proc.git(str(tmp_path), 'rev-parse', '--show-toplevel')
    assert r.code == 0 and osp.samefile(r.out, str(tmp_path))
    assert proc.git('', '--version').out.startswith('git version')


# ---- fmt.KEYS: the key forms every reader hides or finds
MADE_UP = 'M4deUp0' * 7   # the starts below stand apart from it: the kit's own secret scan reads this file


@pytest.mark.parametrize('start', ['gh' + 'p_', 'github' + '_pat_', 'gl' + 'pat-', 'gl' + 'ptt-', 'gl' + 'rt-', 'GR' + '1348941', 'xo' + 'xb-', 'xa' + 'pp-', 'hooks.sl' + 'ack.com/services/T0MADEUP0/B0MADEUP0/',
                                   'AT' + 'ATT3', 'AT' + 'BB', 'AI' + 'za', 'GO' + 'CSPX-', 'ya' + '29.', 'sk' + '_live_', 'wh' + 'sec_', 'np' + 'm_', 'NR' + 'AK-', 'sk' + '-ant-', 'sk' + '-admin-', 'sk' + '-', 'SG' + '.M4deUp0M4deUp0M4deUp0.', 'pi' + '_M4deUp0M4deUp0_secret_'])
def test_a_key_form_is_hidden_and_found_whatever_stands_beside_it(start):
    """Kit review 2026-12-30: GitLab trigger and runner, Atlassian, Google, Stripe, Slack and npm keys came back unchanged. One list (fmt.KEYS) for every reader."""
    from _kit import log, notes, private_files as pf
    from crafty.adapters import precheck
    key = start + MADE_UP
    for say in (log.mask, log.redact, lambda t: pf.SHAPES.sub('[redacted]', t)):
        for form in ('used ~ then', '{"id":"~"}', r'a\n~\nb', 'https://h/x?id=~&b=1', 'id%3D~', r'id\u003d~', '\x1b[32m~', '\x1b[0;32m~'):
            assert MADE_UP not in say(form.replace('~', key)), form
    assert pf.leaks(key) and notes.SECRET.search(key) and len(precheck.secret_hits(f'+++ b/a.txt\n@@ -0,0 +1 @@\n+id {key}\n')) == 1


def test_a_key_block_a_signed_link_and_a_session_cookie_are_hidden():
    from _kit import log
    head, tail, body = '-----BEGIN RSA PRIV' + 'ATE KEY-----', '-----END RSA PRIV' + 'ATE KEY-----', [MADE_UP] * 3 + ['M4deUp==']
    for nl in ('\n', '\r\n', '\\n', '\\r\\n'):
        assert log.mask(f'a {head}{nl}{nl.join(body)}{nl}{tail} z') == 'a [redacted] z'
        assert MADE_UP not in log.redact(f'a {head}{nl}{MADE_UP}{nl}{MADE_UP}')   # cut before its END line
    assert log.mask(f'["{head}", "next"]') == '["[redacted]", "next"]'
    assert 'the step after' in log.mask(f'a check for {head} and the step after, up to {tail}')   # named in a sentence: no key text follows
    assert MADE_UP not in log.mask(f'{head}\nProc-Type: 4,ENCRYPTED\n\n{MADE_UP}\n{tail}')
    for key in ('S' + 'K' + '0a1b2c3d' * 4, 'pk' + '_12345678_' + 'M4DEUP0X' * 4):   # Twilio, ClickUp: a fixed alphabet
        assert key not in log.mask(f'used {key} then')
    for link in ('https://b.s3.amazonaws.com/f?X-Amz-Expires=60&X-Amz-Signature=~&x=1', 'https://b.blob.core.windows.net/c/f?se=2030&sig=~', 'https://h/f?X-Goog-Signature=~', 'to=https%3A%2F%2Fh%2Ff%3FX-Amz-Signature%3D~'):
        assert log.mask(link.replace('~', MADE_UP)) == link.replace('~', '[redacted]')
    for form in ('JSESSIONID=~; Path=/', 'got PHPSESSID=~', '{"connect.sid": "~"}', 'sessionid=~', 'SESSION=~'):
        assert log.redact(form.replace('~', MADE_UP)) == form.replace('~', '[redacted]')


@pytest.mark.parametrize('same', ['session=ed1174a8-bdf0-45b3-8296-cf7b47f9b9f1', 'SESSION=kitty-safety-d88a514b', 'npm_config_cache=D:/x', 'npm_lifecycle_event', 'sig=4f3a', 'glances-at', 'design=abcdefghijklmnopqrst', 'ATBB is a word',
                                  'task-force-of-many-people', 'https://h/f?signal=abcdefghijklmnopqrstu', 'the private key block', 'see hooks.sl' + 'ack.com', 'git log 1//0'])
def test_ordinary_text_near_a_key_form_stays(same):
    from _kit import log
    assert log.mask(same) == same


def test_only_a_sure_key_form_is_a_finding():
    """A primary key or a class name starts like a key: hidden in a log, no finding in a diff."""
    from crafty.adapters import precheck
    assert precheck.secret_hits('+++ b/a.sql\n@@ -0,0 +1,2 @@\n+CONSTRAINT pk_customer_orders_2024 PRIMARY KEY (id)\n+.sk-loading-spinner-wrapper2 {}\n') == []
