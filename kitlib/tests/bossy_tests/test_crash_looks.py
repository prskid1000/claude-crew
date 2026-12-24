"""crash (bossy/lib/crash.py, start.finished): the ask names work that looks finished in one line and never asks about it, drops it or marks it done; every sign of
open work and every failed read asks. Usage: python -X utf8 kitlib/tests/kit_tests.py --area crash-looks.
Exit codes: pytest's (0 pass, 1 a test failed)."""
import os, re, threading, time, types
import os.path as osp

import pytest

from _kit import jsonio, leases, paths, proc
from bossy.lib import crash, crash_gate, launch, start, util
from crafty.lib import checkpoint
from helpers import asked, cut_runs, git, join, launched, repo

BEFORE, AFTER = '2020-01-01T00:00:00.000Z', '2099-01-01T00:00:00.000Z'
LINE = 'looks finished, not asked: '


def _done_at(**at):
    jsonio.write_state(paths.kit_path('tracking', create=True), {'tasks': {t: {'done': True, 'doneAt': x} for t, x in at.items()}})


@pytest.fixture
def world(desk, monkeypatch, capsys):
    """A cut /buildy run of two areas and a devy alone; .mr: {task: its MR's state}, .status: {task: tracker status}: what is not named is merged and in test."""
    from _kit import host, tracker
    from bossy.lib import hooks, supervise_resources, track
    w = type('World', (), {'mr': {}, 'status': {}, 'wt': desk.wt, 'crash': staticmethod(lambda: cut_runs(desk))})()
    monkeypatch.setattr(hooks, 'run', lambda *a, **k: [])
    monkeypatch.setattr(supervise_resources, 'stop_learn', lambda *a: [])
    monkeypatch.setattr(start, '_owed', lambda *a: None)
    monkeypatch.setattr(track, 'find_task_mrs', lambda t, *a, **k: [f'web!{t[-1]}'])
    monkeypatch.setattr(host, 'host_project', lambda r, raw=False: f'g/{r}')
    monkeypatch.setattr(host, 'invoke', lambda v, a=None, **k: [] if v != 'mr.get' else {'state': w.mr.get(f"abc1234{a['n']}", 'merged'), 'title': f"abc1234{a['n']}", 'source_branch': f"f/{a['n']}", 'sha': 'abc'})
    monkeypatch.setattr(tracker, 'get_task', lambda t, **k: {'status': w.status.get(t, 'in test')} if w.status.get(t) != 'gone' else None)
    monkeypatch.setattr(tracker, 'get_comments', lambda *a, **k: [])
    monkeypatch.setattr(tracker, 'status_is', lambda s, logical, scope='': s == 'in test')
    launched('wave', script='D:/k/workflows/buildy.js', args={'run': 'wave', 'agents': [{'id': f'a{n}', 'items': f'abc1234{n} x', 'area': f'part {n}'} for n in (1, 2)]})
    for name, run, n in (('devy-a1', 'wave', 1), ('devy-a2', 'wave', 2), ('devy-s', 'solo', 3)):
        join(capsys, type_='devy', agent=name, run=run, items=[f'abc1234{n}'])
        checkpoint.checkpoint(agent=name, run=run, step='build', evidence='x', next='ship')
    capsys.readouterr()
    _done_at(abc12341=AFTER, abc12342=AFTER, abc12343=AFTER)
    cut_runs(desk)
    return w


def _ids(capsys):
    """(what start -Ask puts to him, what its one line names)."""
    capsys.readouterr()
    start.start(ask=next(a['id'] for a in crash._asks() if a['status'] == 'pending'))
    out = capsys.readouterr().out
    line = next((x for x in out.splitlines() if LINE in x), '')
    ns = lambda s: sorted({f'abc1234{n}' for n in re.findall(r'abc1234(\d)', s)})
    return ns(''.join(x for x in out.splitlines() if x.startswith('AskUserQuestion'))), ns(line)


def test_what_looks_finished_is_named_not_asked_and_still_waits(world, capsys):
    world.status['abc12342'] = 'in progress'
    crash.refresh()
    first = crash.lines()
    assert len([x for x in first if LINE in x]) == 1 and '1 unfinished task(s)' in first[0]
    assert _ids(capsys) == (['abc12342'], ['abc12341', 'abc12343'])
    for a, r in (('devy-a1', 'wave'), ('devy-a2', 'wave'), ('devy-s', 'solo')):
        assert crash_gate.ask_first(a, r)   # named is not a yes
    assert osp.normcase(paths.checkpoint_file('devy-s', 'solo')).startswith(tuple(crash.kept()))   # nor is it done: its records stay
    world.mr['abc12341'] = 'opened'   # checked again each time
    assert _ids(capsys) == (['abc12341', 'abc12342'], ['abc12343'])
    o = crash.refresh()
    assert start.start(ask=o['id'], pick='all') == 0
    capsys.readouterr()
    left, = [x for x in crash.lines() if LINE in x]   # his All was not about it
    assert 'abc12343' in left and crash_gate.ask_first('devy-s', 'solo') and crash.refresh() is None
    assert start.start(**dict(zip(('ask', 'pick'), re.search(r'-Ask (\S+) -Pick (\d+)', left).groups()))) == 0   # the words it prints
    assert '-Agent devy-s' in capsys.readouterr().out and not crash_gate.ask_first('devy-s', 'solo') and not [x for x in crash.lines() if LINE in x]


def test_an_ask_of_finished_work_only_still_says_so(world, capsys):
    crash.refresh()
    line, = crash.lines()
    assert LINE in line and all(f'abc1234{n}' in line for n in (1, 2, 3)) and asked() == []
    assert _ids(capsys) == ([], ['abc12341', 'abc12342', 'abc12343'])
    assert start.start(run='solo') == 0 and '-Agent devy-s' in capsys.readouterr().out   # his word for one: free, the others wait
    assert not crash_gate.ask_first('devy-s', 'solo') and crash_gate.ask_first('devy-a1', 'wave')
    assert join(capsys, type_='devy', agent='devy-s', run='solo', items=['abc12343'], resume=True)[0] == 0
    world.crash()
    assert asked() == ['devy-s']   # cut again: asked until it is checked


def _words(line, verb='Pick'):
    return dict(zip(('ask', 'pick'), re.search(rf'-Ask (\S+) -{verb} ([\d,]+)', line).groups()))


@pytest.mark.parametrize('then', ['all', 'none', 'another check', 'both numbers'])
def test_the_words_it_printed_start_the_work_later_too(world, capsys, monkeypatch, then):
    """His answer moves what he was not asked about to a new ask; another session finds that it no longer looks finished."""
    world.status['abc12342'] = 'in progress'
    o = crash.refresh()['id']
    capsys.readouterr()
    start.start(ask=o)
    words = _words(next(x for x in capsys.readouterr().out.splitlines() if LINE in x))
    asks = next(str(u['n']) for a in crash._asks() for u in a['units'] if u['agent'] == 'a2')
    if then == 'another check':
        monkeypatch.setattr(start, 'finished', lambda us, seconds: set())
        assert '3 unfinished task(s)' in crash.lines()[0]
    else:
        assert start.start(ask=o, pick=asks if then == 'both numbers' else then) == 0
        said = capsys.readouterr().out
        assert [x for x in said.splitlines() if LINE in x and _words(x) != words]   # the new words, at once
        words['pick'] += f',{asks}' if then == 'both numbers' else ''
        assert start.start(**words) == 1 and crash_gate.ask_first('devy-s', 'solo')
        both = capsys.readouterr().out   # an old number is never another task's: where it went
        assert both.count('-Pick') == (2 if then == 'both numbers' else 1)
        words = _words(both.split(' and ')[-1])
    assert start.start(**words) == 0 and '-Agent devy-s' in capsys.readouterr().out
    assert not crash_gate.ask_first('devy-s', 'solo') and not crash_gate.ask_first('devy-a1', 'wave')


@pytest.mark.parametrize('reopened', [False, True])
def test_a_helper_beside_its_finished_area_is_started_once(world, capsys, monkeypatch, reopened):
    """Its area looked finished, so it was asked; he picks both. The call of finished areas runs nothing: it has its own line; one reopened meanwhile brings it back."""
    calls = []
    monkeypatch.setattr(start, 'start_runs', lambda *a, **k: calls.append(k['picks']) or 0)
    for run, n in (('both', 5), ('one', 6)):
        launched(run, script='D:/k/workflows/buildy.js', args={'run': run, 'agents': [{'id': f'b{n}', 'items': f'abc1234{n} x', 'area': 'p'}]})
        for typ, name, task in (('devy', f'devy-b{n}', f'abc1234{n}'), ('checky', f'checky-{n}', f'abc1239{n}')):
            join(capsys, type_=typ, agent=name, run=run, items=[task])
            checkpoint.checkpoint(agent=name, run=run, step='build', evidence='x', next='ship')
    world.crash()
    _done_at(abc12345=AFTER, abc12346=AFTER)
    start.start(ask=crash.refresh()['id'])
    o = next(a for a in crash._asks() if a['status'] == 'pending')
    n = {u['agent']: str(u['n']) for u in o['units']}
    if reopened:
        monkeypatch.setattr(start, 'finished', lambda us, seconds: set())
        crash.lines()
    capsys.readouterr()
    assert start.start(ask=o['id'], pick=','.join(n[x] for x in ('checky-5', 'b5', 'checky-6'))) == 0
    out = capsys.readouterr().out
    assert calls == [{'both': ['b5']}] and ('-Agent checky-5' in out) != reopened and 'checky-5' in out and '-Agent checky-6' in out
    launched('both', script='D:/k/workflows/buildy.js', args={'run': 'both', 'agents': [{'id': 'b5', 'items': 'abc12345 x', 'area': 'p'}]})
    late = lambda: [x for x in crash.lines() if 'never started' in x and 'checky-5' in x]
    assert bool(late()) != reopened   # brought back: offered no second time
    for r in util.read_json_files(paths.kit_path('launches')):
        util.update_entry(r['_file'], lambda x: {**x, 'completed': paths.kit_stamp()})
    launch._ARGS.clear()
    assert late()   # closed, and it never came


def test_a_helper_whose_relaunch_is_cut_too_is_asked_again(world, capsys, monkeypatch):
    """The call of an open area was to bring it back; an old area that is finished brings nobody back, whatever its mark says."""
    monkeypatch.setattr(start, 'start_runs', lambda *a, **k: 0)
    run = lambda: launched('r5', script='D:/k/workflows/buildy.js', args={'run': 'r5', 'agents': [{'id': 'b5', 'items': 'abc12345 x', 'area': 'p'}]})
    run()
    for typ, name, task in (('devy', 'devy-b5', 'abc12345'), ('checky', 'checky-5', 'abc12395')):
        join(capsys, type_=typ, agent=name, run='r5', items=[task])
        checkpoint.checkpoint(agent=name, run='r5', step='build', evidence='x', next='ship')
    world.crash()
    over = {'b5'}
    monkeypatch.setattr(start, 'finished', lambda us, seconds: {u['key'] for u in us if u['agent'] in over})

    def pick(*names, drop=()):
        o = crash.refresh()
        start.start(ask=o['id'])
        capsys.readouterr()
        n = {u['agent']: str(u['n']) for a in crash._asks() if a['id'] == o['id'] for u in a['units']}
        start.start(ask=o['id'], pick=','.join(n[x] for x in names) or 'none')
        return capsys.readouterr().out
    crash.refresh()
    crash.lines()   # it looked finished: the helper is asked about
    over.clear()
    assert '-Agent checky-5' not in pick('b5', 'checky-5')
    run()
    world.crash()   # before it was back
    assert any('checky-5' in x for x in crash.lines())
    pick()   # its area does not go on
    assert 'checky-5' in asked()


def test_an_old_finished_area_brings_no_helper_back(world, capsys, monkeypatch):
    """The check marks no old work: whether its call works on is asked when he picks."""
    monkeypatch.setattr(start, 'start_runs', lambda *a, **k: 0)
    o = crash.refresh()
    area, s = [next(u for u in o['units'] if u['agent'] == x) for x in ('a1', 'devy-s')]
    area.update(old=True)
    s.update(helper=True, runs=[*area['runs'], *s['runs']])
    crash._save(o)
    capsys.readouterr()
    assert start.start(ask=o['id'], pick=f"{area['n']},{s['n']}") == 0
    assert '-Agent devy-s' in capsys.readouterr().out


@pytest.mark.parametrize('reading, left', [(0, 60), (90, 10), (150, 4)])
def test_the_list_leaves_the_check_what_a_shell_call_has_left(world, monkeypatch, reading, left):
    now, got = [0], []
    monkeypatch.setattr(start, 'time', types.SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(start, 'start_runs', lambda *a, **k: now.__setitem__(0, reading))
    monkeypatch.setattr(crash, 'lines', lambda s=4: got.append(s) or [])
    assert start.start(list_=True) == 0 and got == [left]


SIGNS = {'nothing': {}, 'an open MR': {'mr': 'opened'}, 'an MR nobody could read': {'mr': ''}, 'back in progress': {'status': 'in progress'}, 'a task nobody could read': {'status': 'gone'},
         'done before the agent began': {'done': BEFORE}, 'not done in the store': {'done': ''}, 'no store': {'store': None}, 'uncommitted work': {'tree': {'dirty': 1}}, 'commits no MR has': {'tree': {'unpushed': '2'}},
         'a pushed commit no MR has': {'tree': {'ahead': '1'}}, 'a tree git cannot read': {'tree': {'read': False}}, 'a clean tree inside a rebase': {'tree': {'detached': True}}, 'the head of its MR, squashed': {'tree': {'unpushed': '2', 'head': 'abc'}},
         'a failed list': {'fail': True}, 'offline': {'online': False}, 'a crash of the check': {'raise': True}}


@pytest.mark.parametrize('sign', SIGNS)
def test_each_sign_of_open_work_and_each_failed_read_asks(world, capsys, monkeypatch, sign):
    from _kit import host
    from bossy.lib import track
    k = SIGNS[sign]
    world.mr.update({'abc12341': k['mr']} if 'mr' in k else {})
    world.status.update({'abc12341': k['status']} if 'status' in k else {})
    if 'done' in k:
        _done_at(abc12342=AFTER, abc12343=AFTER, **({'abc12341': k['done']} if k['done'] else {}))
    if 'store' in k:
        os.remove(paths.kit_path('tracking'))
    if 'tree' in k:
        monkeypatch.setattr(start, '_area_dirs', lambda ag, *a: [{'dir': world.wt, 'branch': ''}] if ag['id'] == 'a1' else [])
        monkeypatch.setattr(start, '_tree', lambda w: {**w, 'read': True, 'dirty': 0, 'unpushed': '0', 'ahead': '0', 'head': 'zzz', 'target': 'main', 'last': '', **k['tree']})
    if 'fail' in k:   # one repo is down, the next one answers
        monkeypatch.setattr(track, 'find_task_mrs', lambda t, *a, **kw: (t == 'abc12341' and host._fail('down')) or [f'web!{t[-1]}'])
    if 'online' in k:
        monkeypatch.setattr(start, 'online', lambda *a, **kw: False)
    if 'raise' in k:
        monkeypatch.setattr(start, 'area_state', lambda *a, **kw: 1 / 0)
    crash.refresh()
    if 'store' in k or 'online' in k or 'raise' in k:
        assert _ids(capsys) == (['abc12341', 'abc12342', 'abc12343'], [])
    else:
        over = sign in ('nothing', 'the head of its MR, squashed')
        assert _ids(capsys) == ([], ['abc12341', 'abc12342', 'abc12343']) if over else _ids(capsys) == (['abc12341'], ['abc12342', 'abc12343'])


def test_a_call_that_hangs_never_keeps_the_ask_from_showing(world, monkeypatch):
    from _kit import tracker
    crash.refresh()
    crash.lines()   # named before
    hang, was = threading.Event(), tracker.get_task
    monkeypatch.setattr(tracker, 'get_task', lambda t, **k: hang.wait(30) and None if t == 'abc12342' else was(t))
    t0 = time.monotonic()
    out = crash.lines(1)
    hang.set()
    assert time.monotonic() - t0 < 15 and '1 unfinished task(s)' in out[0] and 'abc12342' in out[0] and LINE in out[1] and 'abc12342' not in out[1]


def test_only_a_devys_work_is_checked(desk, capsys, monkeypatch):
    """A kitty, a tester, a shippy beside the devy of an area: host and tracker cannot say that their work is over."""
    got = []
    monkeypatch.setattr(start, 'finished', lambda us, seconds: got.extend(us) or {u['key'] for u in us})
    for typ, name, run in (('kitty', 'kitty-k', 'rk'), ('checky', 'checky-1', 'rc')):
        join(capsys, type_=typ, agent=name, run=run, items=['abc12345'])
        checkpoint.checkpoint(agent=name, run=run, step='x', evidence='x', next='y')
    desk.crash()
    crash.refresh()
    crash.lines()
    assert got == [] and sorted(asked()) == ['checky-1', 'kitty-k']


def test_a_tree_nobody_can_name_is_told_not_handed_over(world, capsys, monkeypatch):
    monkeypatch.setattr(start, '_area_dirs', lambda ag, *a: [{'dir': f'D:/w/{b or "loose"}', 'branch': b} for b in ('', 'f/abc12341-x')] if ag['id'] == 'a1' else [])
    monkeypatch.setattr(start, '_tree', lambda w: {**w, 'read': True, 'dirty': 2, 'unpushed': '0', 'ahead': '0', 'head': 'z', 'target': 'main', 'last': ''})
    o = crash.refresh()['id']
    start.start(ask=o)
    capsys.readouterr()
    assert start.start(ask=o, pick='all') == 0
    out = capsys.readouterr().out
    call = next(x for x in out.splitlines() if 'RELAUNCH' in x)
    assert 'D:/w/f/abc12341-x' in call and 'loose' not in call and [x for x in out.splitlines() if 'loose' in x and 'not handed over' in x] and 'UNCOMMITTED: a1 D:/w/loose' not in out


@pytest.mark.real
def test_a_tree_cut_inside_a_rebase_is_seen(kit_env, monkeypatch, tmp_path):
    from _kit import config
    d, conf = tmp_path / 'wts' / 'a1-x', config.conf()
    d.mkdir(parents=True)
    (d / 'a.py').write_text('one\n', encoding='utf-8')
    repo(str(d))
    mine = type('C', (), {'worktree_roots': [str(tmp_path / 'wts')], '__getattr__': lambda s, n: getattr(conf, n)})()
    monkeypatch.setattr(start, 'config', type('M', (), {'conf': staticmethod(lambda: mine)}))
    trees = lambda: [start._tree(w) for w in start._area_dirs({'id': 'a1', 'items': 'aaaa0001 x'}, [], {}, False)]
    proc.git_out(str(d), 'checkout', '-q', '--detach')
    assert trees() == []   # an idle slot
    (d / 'a.py').write_text('two two\n', encoding='utf-8')   # another size: git sees the change without its clock
    assert [(t['branch'], t['dirty'], t['read']) for t in trees()] == [('', 1, True)]
    _done_at(bbbb0002=BEFORE)   # a known task
    lease = leases.slot_file('a1-x')   # a pool slot goes to another agent, its path stays: the lease says whose the files are
    for branch, own in (('f/bbbb0002-y', []), ('f/aaaa0001-y', ['f/aaaa0001-y'])):
        jsonio.write_state(lease, {'agent': 'x', 'branch': branch})
        assert [t['branch'] for t in trees()] == own
    os.remove(lease)
    for branch, seen in (('spike/no-id', ['']), ('spike/oauth2-login', ['']), ('f/bbbb0002-z', [])):   # changed files on a branch of no task: asked about; of another task: not this area's
        git(d, 'checkout', '-qb', branch)
        assert [t['branch'] for t in trees()] == seen
        git(d, 'checkout', '-q', '--detach')
    index = (d / '.git' / 'index').read_bytes()
    (d / '.git' / 'index').write_bytes(b'0' * 40)
    assert [t['read'] for t in trees()] == [False]
    (d / '.git' / 'index').write_bytes(index)
    git(d, 'commit', '-qam', 'two')
    two = git(d, 'rev-parse', 'HEAD').stdout.strip()
    for branch, own in (('f/bbbb0002-y', []), ('f/aaaa0001-y', ['f/aaaa0001-y'])):   # stopped in a rebase
        git(d, 'checkout', '-qB', branch, 'kit/x')
        (d / 'a.py').write_text('three\n', encoding='utf-8')
        git(d, 'commit', '-qam', 'three')
        git(d, 'rebase', two, check=False)
        assert not proc.git_out(str(d), 'branch', '--show-current') and [t['branch'] for t in trees()] == own
        assert all(t['detached'] for t in trees())
        git(d, 'rebase', '--abort')
