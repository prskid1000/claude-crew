"""Test browsers in the cleanup (bossy/lib/release_cleanup.py cleanup_resources): which headless browser of the kit is ended.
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
    rc.cleanup_resources(types.SimpleNamespace(now=now, dry_run=False, actions=[], gone=lambda *a: None, old=lambda p, h: p.endswith('.json') and age > h * 60))
    assert ended == ([11] if ends else [])   # never a child, a person's own or a visible browser
