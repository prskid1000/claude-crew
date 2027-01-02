"""Test browsers in the cleanup (bossy/lib/release_cleanup.py cleanup_resources) and in the sweep (supervise_flags.py): which headless browser of the kit is ended.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area cleanup-browsers. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json, os, types
import os.path as osp

import pytest


@pytest.mark.parametrize('tabs, age, ends', [
    (None, 60, True),                                                # no tab file: nobody holds it
    (None, 2, False),                                                # young: its agent may still open a tab
    ({'t1': {'pid': os.getpid()}}, 600, False),                      # a living holder
    ({'t1': {'pid': 999999999}}, 600, True),                         # its holder is gone
    ({'_idle': 'now'}, 600, False),                                  # idle only since now
    ('{"t1": {"pi', 600, False),                                     # a file that cannot be read is not "no tabs"
    ('{"t1": {"pi', 1500, True),                                     # damaged and not written for a day: nobody uses it
])
def test_which_browser_is_ended(kit_env, monkeypatch, tabs, age, ends):
    from _kit import paths
    from bossy.lib import release_cleanup as rc
    now = datetime.datetime.now(datetime.timezone.utc)
    prof = osp.join(paths.kit_path('chrome-profiles', create=True), '9333')
    row = lambda pid, ppid, cmd: {'pid': pid, 'ppid': ppid, 'name': 'chrome.exe', 'cmd': cmd, 'created': now - datetime.timedelta(minutes=age), 'ws': 0, 'cpu': 0}
    mine = f'chrome --headless --remote-debugging-port=9333 --user-data-dir={prof}'
    procs = [row(11, 1, mine), row(12, 11, mine + ' --type=renderer'), row(13, 1, 'chrome --headless --user-data-dir=D:/someone/else'), row(14, 1, f'chrome --user-data-dir={prof}')]
    monkeypatch.setattr(rc, 'sweep_procs', lambda *a: procs)
    ended = []
    monkeypatch.setattr(rc.proc, 'kill_tree', ended.append)
    with open(paths.kit_path('browser-ports', create=True), 'w', encoding='utf-8') as fh:
        json.dump({'a|b': 9333}, fh)
    if tabs is not None:
        if isinstance(tabs, dict) and tabs.get('_idle'):
            tabs = {'_idle': int(now.timestamp() * 1000)}
        with open(osp.join(paths.kit_path('sessions', create=True), 'tabs-a__b.json'), 'w', encoding='utf-8') as fh:
            fh.write(tabs if isinstance(tabs, str) else json.dumps(tabs))
    go = lambda: rc.cleanup_resources(types.SimpleNamespace(now=now, dry_run=False, actions=[], gone=lambda *a: None, old=lambda p, h: p.endswith('.json') and age > h * 60))
    if ends:   # a run with its own folder holds a tab of the same login: one port, one browser
        own = osp.join(paths.kit_path('work'), 'qa-runs', 'testy-9', osp.relpath(paths.kit_path('sessions'), paths.kit_path('runtime')))
        os.makedirs(own)
        with open(osp.join(own, 'tabs-a__b.json'), 'w', encoding='utf-8') as fh:
            json.dump({'t1': {'pid': os.getpid()}}, fh)
        go()
        assert ended == []
        os.remove(osp.join(own, 'tabs-a__b.json'))
    go()
    assert ended == ([11] if ends else [])   # never a child, a person's own or a visible browser


@pytest.mark.parametrize('tabs, age, board, ends', [
    ({'_key': 'a|b'}, 600, None, True),                              # its run is over: nobody holds it
    ({'_key': 'a|b', 't1': {'pid': 999999999}}, 600, None, True),    # its holder is gone
    (None, 600, None, True),                                         # no tab file
    ({'_key': 'a|b', 't1': {'pid': os.getpid()}}, 600, None, False),   # a living holder
    ({'_key': 'a|b'}, 2, None, False),                               # used a moment ago
    ({'_key': 'a|b'}, 600, 'working', False),                        # its run still has an agent on the board
    ({'_key': 'a|b'}, 600, 'left', True),                            # which has left
    ({'_key': 'a|b'}, 600, {'run': ''}, True),                       # an agent without a run is not this run's
    ({'_key': 'a|b'}, 600, {'run': 'other-1'}, True),                # nor is another run's
    ({'_key': 'a|b'}, 600, {'agent': 'testy-9', 'run': ''}, False),  # the folder is the agent's own
    ({'_key': 'a|b'}, 600, 'shared tab', False),                     # an agent with the shared folder uses this browser: one login, one port
    ({'_key': 'a|b', 't1': {'pid': 'x'}}, 600, None, True),          # an odd pid holds nothing
    (['x'], 600, None, False),                                       # a list is no tab file
    ('{"t1": {"pi', 600, None, False),                               # cannot be read: not "no tabs"
])
def test_a_browser_of_a_run_with_its_own_cache_is_ended_by_the_sweep(kit_env, monkeypatch, tabs, age, board, ends):   # N680: three stayed open 17 h after their run
    from _kit import paths
    from bossy.lib import supervise_flags as sf
    now = datetime.datetime.now(datetime.timezone.utc)
    own = osp.join(paths.kit_path('work'), 'qa-runs', 'testy-9')
    at = lambda name: osp.join(own, osp.relpath(paths.kit_path(name), paths.kit_path('runtime')))
    procs = [{'pid': 21, 'ppid': 1, 'name': 'chrome.exe', 'cmd': f"chrome --headless=new --remote-debugging-port=9333 --user-data-dir={osp.join(at('chrome-profiles'), 'a__b')}",
              'created': now - datetime.timedelta(minutes=600), 'ws': 0, 'cpu': 0}]
    monkeypatch.setattr(sf, 'sweep_procs', lambda *a: procs)
    ended = []
    monkeypatch.setattr(sf.proc, 'kill_tree', ended.append)
    os.makedirs(at('sessions'))
    with open(paths.kit_path('browser-ports', create=True), 'w', encoding='utf-8') as fh:
        json.dump({'a|b': 9333}, fh)
    if board == 'shared tab':
        with open(osp.join(paths.kit_path('sessions', create=True), 'tabs-a__b.json'), 'w', encoding='utf-8') as fh:
            json.dump({'_key': 'a|b', 't1': {'pid': os.getpid()}}, fh)
    elif not ends:   # the same login's idle file in the shared folder says nothing about this browser
        with open(osp.join(paths.kit_path('sessions', create=True), 'tabs-a__b.json'), 'w', encoding='utf-8') as fh:
            json.dump({'_key': 'a|b', '_idle': 1}, fh)
    if tabs is not None:
        f = osp.join(at('sessions'), 'tabs-a__b.json')
        with open(f, 'w', encoding='utf-8') as fh:
            fh.write(tabs if isinstance(tabs, str) else json.dumps(tabs))
        os.utime(f, (now.timestamp() - age * 60,) * 2)
    if board and board != 'shared tab':
        with open(osp.join(paths.kit_path('board', create=True), 'checky-9.json'), 'w', encoding='utf-8') as fh:
            json.dump({'agent': 'checky-9', 'run': 'testy-9', 'beat': now.isoformat(), **(board if isinstance(board, dict) else {'status': board})}, fh)
    sf.supervise_guard_resources()
    assert ended == []   # a look only reports
    sf.supervise_guard_resources(auto_fix=True)
    assert ended == ([21] if ends else [])
