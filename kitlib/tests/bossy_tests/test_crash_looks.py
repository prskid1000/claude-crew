"""crash (bossy/lib/crash.py, start.finished): the ask names work that looks finished in one line and never asks about it, drops it or marks it done; every sign of
open work and every failed read asks. The join gate (board.py): no join goes on with cut work before his yes. Usage: python -X utf8 kitlib/tests/kit_tests.py --area crash-looks.
Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, os, re, sys, threading, time, types
import os.path as osp

import pytest

from _kit import clock, jsonio, leases, paths, proc, work
from bossy.lib import board, crash, crash_gate, launch, start, units, util
from crafty.lib import checkpoint
from helpers import answer, asked, cut_runs, git, join, key_of, launched, repo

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


def test_two_areas_of_one_task_ask_the_tracker_once(world, monkeypatch):
    from _kit import tracker
    launched('wave', script='D:/k/workflows/buildy.js', args={'run': 'wave', 'agents': [{'id': f'a{n}', 'items': 'abc12341 x', 'area': f'part {n}'} for n in (1, 2)]})
    world.crash()
    seen = []
    monkeypatch.setattr(tracker, 'get_task', lambda t, **k: (seen.append(t), time.sleep(0.2), {'status': 'in test'})[-1])   # the other area asks while it runs
    us = [u for u in crash.refresh()['units'] if u['kind'] == 'run']
    seen.clear()
    start.finished(us, 30)
    assert len(us) == 2 and seen == ['abc12341']


def _words(line, verb='Pick'):
    return dict(zip(('ask', 'pick'), re.search(rf'-Ask (\S+) -{verb} ([\d,]+)', line).groups()))


@pytest.mark.parametrize('then', ['all', 'another check', 'both numbers'])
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


@pytest.mark.parametrize('open_too', [True, False])
def test_one_none_settles_all_the_question_and_its_line_named(world, capsys, monkeypatch, open_too):
    """No new ask for them, also when they no longer look finished; each stays listed with its command."""
    if open_too:
        world.status['abc12342'] = 'in progress'
    o = crash.refresh()['id']
    start.start(ask=o)
    assert start.start(ask=o, pick='none') == 0
    monkeypatch.setattr(start, 'finished', lambda us, seconds: set())
    assert asked() == [] and crash.lines() == [] and not [a for a in crash._asks() if a['status'] == 'pending']
    assert all(crash_gate.ask_first(a, r) for a, r in (('devy-a1', 'wave'), ('devy-a2', 'wave'), ('devy-s', 'solo')))   # none is no yes
    left = [x for x in crash.left_lines() if '(solo devy-s)' in x]
    capsys.readouterr()
    assert len(left) == 1 and start.start(**_words(left[0])) == 0 and '-Agent devy-s' in capsys.readouterr().out


def test_what_is_listed_only_is_never_a_question(world, capsys):
    """12-24: his answer left old and built work in a pending ask with nothing to choose. It waits as listed work: not a question, not an answer of his."""
    world.status.update({f'abc1234{n}': 'in progress' for n in (1, 2, 3)})
    old = clock.stored(util.now() - datetime.timedelta(hours=99))
    jsonio.write_state(osp.join(paths.kit_path('board'), 's5.json'), {'agent': 'kitty-5', 'type': 'kitty', 'session': 's5', 'run': 'r5', 'status': 'left', 'beat': old, 'crashed': old, 'subject': 'old', 'holderPid': 1, 'holderStart': ''})
    o = crash.refresh()['id']
    start.start(ask=o)
    assert start.start(ask=o, pick='none') == 0
    ask = lambda: next(a for a in crash._asks() for u in a['units'] if u['agent'] == 'kitty-5')
    a = ask()
    assert a['id'] != o and a['status'] == 'listed' and not a.get('answer') and crash._state(a['units'][0]) == 'pending' and crash.refresh() is None
    u, = a['units']
    crash._save({**a, 'status': 'pending', 'units': [u, {**u, 'n': u['n'] + 1, 'agent': 'kitty-6', 'old': False, 'built': True, 'members': [{**m, 'name': 'kitty-6'} for m in u['members']]}]})   # one an older kit left open: old and built work
    capsys.readouterr()
    assert start.start(ask=a['id'], pick='none') == 0 and 'no answer is needed' in capsys.readouterr().out and {crash._state(x) for x in ask()['units']} == {'pending'}
    assert crash.refresh() is None and ask()['status'] == 'listed' and not ask().get('answer') and crash_gate.ask_first('kitty-5', 'r5')
    world.crash()
    assert join(capsys, type_='devy', agent='devy-n', run='late', items=['abc12344'])[0] == 0
    checkpoint.checkpoint(agent='devy-n', run='late', step='build', evidence='x', next='ship')
    world.crash()
    assert asked() == ['kitty-6', 'devy-n'] and ask()['status'] == 'pending'   # something to choose: the same record asks, the built one beside it, the old one not
    left, = [x for x in crash.left_lines() if x.startswith('older: ')]
    capsys.readouterr()
    assert start.start(**_words(left)) == 0 and '-Agent kitty-5' in capsys.readouterr().out


def test_none_is_about_the_question_put_to_him_only(world, capsys):
    """Not what another session's lines named since, and nothing before the question was printed."""
    state = lambda: {u['agent']: crash._state(u) for a in crash._asks() for u in a['units']}
    world.status['abc12342'] = 'in progress'
    o = crash.refresh()['id']
    crash.lines()
    assert start.start(ask=o, pick='none') == 1 and set(state().values()) == {'pending'}
    start.start(ask=o)
    assert join(capsys, type_='devy', agent='devy-n', run='late', items=['abc12344'])[0] == 0
    checkpoint.checkpoint(agent='devy-n', run='late', step='build', evidence='x', next='ship')
    _done_at(abc12341=AFTER, abc12342=AFTER, abc12343=AFTER, abc12344=AFTER)
    world.crash()
    assert [x for x in crash.lines() if LINE in x and 'devy-n' in x]
    assert start.start(ask=o, pick='none') == 0
    assert state() == {'a1': 'left out', 'a2': 'left out', 'devy-s': 'left out', 'devy-n': 'pending'}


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
    _done_at(bbbb0002=BEFORE, CU=BEFORE)   # a known task, and a key that is no id
    lease = leases.slot_file('a1-x')   # a pool slot goes to another agent, its path stays: the lease says whose the files are
    for branch, own in (('f/bbbb0002-y', []), ('f/aaaa0001-y', ['f/aaaa0001-y'])):
        jsonio.write_state(lease, {'agent': 'x', 'branch': branch})
        assert [t['branch'] for t in trees()] == own
    os.remove(lease)
    for branch, seen in (('spike/no-id', ['']), ('spike/oauth2-login', ['']), ('f/CU-zzzz0009-y', ['']), ('f/bbbb0002-z', [])):   # changed files on a branch of no task: asked about; of another task: not this area's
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


# ---- the join gate
def test_a_join_without_a_key_asks_first_only_for_cut_work(desk, capsys, monkeypatch):
    """The same id, a bare unit, the heir of a handoff, a claimed worktree: none goes on with work the owner has not answered for; new work does."""
    wt = desk.wt + '-.claude'
    os.makedirs(wt)
    a = join(capsys, type_='kitty', agent='kitty-a', run='kitty-a', items=['abc12345'])[2]
    join(capsys, type_='devy', agent='devy-d', run='devy-d', items=['abc12346'])
    checkpoint.checkpoint(agent='devy-d', run='devy-d', step='code', evidence='x', next='push')
    h = join(capsys, type_='kitty', agent='kitty-h', run='r1', area='kit')[2]
    board.claim_worktree(h, wt)
    board.board('leave', session=h, handoff='D:/h.md')
    h2 = join(capsys, type_='kitty', agent='kitty-i', run='r1', area='kit')[2]   # the session lives: nobody to ask
    assert work.row(h)['continuedBy'] == h2
    board.claim_worktree(h2, wt)
    board.board('leave', session=h2, handoff='D:/i.md')
    desk.crash()
    before = sorted(os.listdir(board.board_dir()))
    ways = {'same id': dict(type_='kitty', agent='kitty-a', run='kitty-a'), 'resume': dict(type_='devy', agent='devy-d', run='devy-d', resume=True), 'bare unit': dict(unit='kitty-a.kit'),
            'heir': dict(type_='kitty', agent='kitty-j', run='r1', area='kit')}
    held = lambda: {k for k, kw in ways.items() if (r := join(capsys, **kw))[0] == 1 and 'HELD' in r[1]}
    assert held() == set(ways) and sorted(os.listdir(board.board_dir())) == before   # nothing written
    assert not work.row(h2).get('continuedBy') and work.read('kitty-a.kit')['last']['agent'] == a
    rc, _, new = join(capsys, type_='kitty', agent='kitty-new', run='new', items=['abc12349'])
    assert rc == 0 and board.board('check', worktree=wt, session=new) == 1 and not work.row(new)['worktrees'] and not work.row(h2).get('continuedBy')
    assert join(capsys, type_='coordinator', agent='coordinator')[0] == 0
    with monkeypatch.context() as m:   # a gate that fails holds cut work only
        m.setattr(crash, 'refresh', lambda *a, **k: 1 / 0)
        assert 'crash gate failed' in join(capsys, **ways['same id'])[1] and join(capsys, type_='kitty', agent='kitty-new', run='new', session=new)[0] == 0
    o = crash.refresh()
    start.start(ask=o['id'])
    start.start(ask=o['id'], pick=','.join(str(u['n']) for u in o['units'] if u['agent'] != 'devy-d'))
    assert join(capsys, **ways['resume'])[0] == 1   # left out by the owner
    start.start(run='devy-d')   # his later word
    assert join(capsys, **ways['resume'])[0] == 0 and join(capsys, **ways['same id'])[0] == 0
    assert join(capsys, unit=key_of(units.prompt('kitty-i.kit')), agent='kitty-j')[0] == 0


@pytest.mark.parametrize('by', ['run', 'all'])
def test_a_stop_the_owner_lifts_is_his_word_for_the_join(desk, capsys, by):
    from _kit import stops
    join(capsys, type_='kitty', agent='kitty-c', run='kitty-c', items=['abc12345'])
    join(capsys, type_='devy', agent='devy-s', run='devy-s', items=['abc12346'])
    checkpoint.checkpoint(agent='devy-s', run='devy-s', step='code', evidence='x', next='push')
    stops.add_stop(by, 'devy-s' if by == 'run' else '')
    desk.crash()
    crash.refresh()
    assert start.start(**({'run': 'devy-s'} if by == 'run' else {'all_': True})) == 0
    assert join(capsys, type_='devy', agent='devy-s', run='devy-s', resume=True)[0] == 0
    assert asked() == (['kitty-c'] if by == 'run' else [])   # the other one still waits for his answer
    assert join(capsys, type_='kitty', agent='kitty-c', run='kitty-c')[0] == (1 if by == 'run' else 0)


@pytest.fixture
def go(desk, capsys):
    """go(name, type, run, task, ...) joins and says whether it may; two areas, only the first one's devy and a tester had joined when the session died."""
    def at(name, typ='devy', run='wave', task='', **k):
        rc, out, tok = join(capsys, type_=typ, agent=name, run=run, items=[task] if task else [], **k)
        assert rc == 0 or 'HELD' in out, out
        at.tok = tok
        return rc == 0
    launched('wave', script='D:/k/workflows/buildy.js', args={'run': 'wave', 'agents': [{'id': f'a{n}', 'items': f'abc1234{n} x', 'area': 'p'} for n in (1, 2)]})
    for name, typ, task in (('devy-a1', 'devy', 'abc12341'), ('checky-7', 'checky', 'abc12349')):
        go_ = at(name, typ, task=task)
        assert go_
        checkpoint.checkpoint(agent=name, run='wave', step='build', evidence='x', next='ship')
    cut_runs(desk)
    return at


def test_an_area_is_held_by_whoever_takes_it_up_never_its_run(go):
    """An area cut before its agent joined, under any name; the reviewer and the tester of another area are held by none of it."""
    ways = [dict(name='devy-a2'), dict(name='devy-a2', area='a2', task='abc12342'), dict(name='devy-9', area='a2'), dict(name='devy-9', task='abc12342')]
    assert [w for w in ways if go(**w)] == [] and sorted(asked()) == ['a1', 'a2']   # and the question still has it
    answer(('a1', 'wave'))
    for r in (paths.kit_path('launches'),):   # its areas start one by one
        for f in os.listdir(r):
            os.remove(osp.join(r, f))
    assert go('devy-a1', task='abc12341', area='a1', resume=True)
    for _ in range(2):   # a second round
        assert go('revy-9', 'revy', task='abc12341') and board.board('leave', session=go.tok) == 0
        assert go('checky-8', 'checky', task='abc12341') and board.board('leave', session=go.tok) == 0
    assert [w for w in ways if go(**w)] == []   # left out


def test_cut_work_of_one_agent_is_held_under_another_name_in_its_run(desk, go):
    assert go('kitty-a', 'kitty', 'r1', 'abc12345', area='kit') and go('devy-d', run='rd', task='abc12346') and go('revy-1', 'revy', 'rd', 'abc12346')
    checkpoint.checkpoint(agent='revy-1', run='rd', step='read', evidence='x', next='report')
    desk.crash()
    ways = [dict(name='kitty-b', typ='kitty', run='r1', task='abc12345', area='kit'), dict(name='kitty-b', typ='kitty', run='r1', area='kit'), dict(name='', typ='kitty', run='r1', task='abc12345'),
            dict(name='', run='rd', task='abc12346')]
    assert [w for w in ways if go(**w)] == []
    assert not go('devy-n', run='rd')   # it names no task: it may be this one
    assert go('checky-n', 'checky', 'rd', 'abc12346') and go('kitty-n', 'kitty', 'r1', area='other')
    assert go('revy-2', 'revy', 'rd', 'abc12346') and go('devy-e', run='rd', task='abc12347') and go('kitty-c', 'kitty', 'r2', 'abc12349', area='kit')


@pytest.mark.parametrize('windows,mine,cut', [(['12:30'], '12:30', True), (['12:30'], '', True), (['12:30'], '11:00', False), (['12:30', '11:00'], '12:30', False), ([], '12:30', False), ([''], '12:30', False), (['12:30', None], '12:30', False)])
def test_he_comes_back_minutes_after_the_crash(desk, go, monkeypatch, tmp_path, windows, mine, cut):
    """12-18: agents joined on cut work 2 to 8 minutes after a crash. No window that runs now was open at its last word: cut, he is asked first. One that was, or one
    that is not known: it may live there, so nothing is held before the 20 minutes are over."""
    tx = tmp_path / 'y.jsonl'
    tx.write_text('{}', encoding='utf-8')
    monkeypatch.setenv('KIT_TRANSCRIPT', str(tx))
    assert go('kitty-y', 'kitty', 'ry', 'abc12345')
    monkeypatch.delenv('KIT_TRANSCRIPT')
    at = lambda hhmm: datetime.datetime.fromisoformat(f'2026-12-18T{hhmm}:00+00:00')
    monkeypatch.setattr(proc, 'holder', lambda: {'holderPid': desk.me['pid'], 'holderStart': mine and at(mine).isoformat()})   # mine: the caller's own window
    monkeypatch.setattr(time, 'time', lambda: at('12:35').timestamp())
    os.utime(tx, (at('12:28').timestamp(),) * 2)
    for n, w in enumerate(['10:00', *windows]):   # the first one died with it
        jsonio.write_state(osp.join(paths.kit_path('live-sessions', create=True), f's{n}.json'), {'session': f's{n}', 'holderPid': w is not None and desk.me['pid'] + n, 'holderStart': w and at(w).isoformat()})
    desk.crash()
    assert ('kitty-y' in asked()) is cut and go('kitty-y', 'kitty', 'ry', 'abc12345', resume=True) is not cut and go('kitty-n', 'kitty', 'rn', 'abc12346')
    if cut:
        answer(('kitty-y', 'ry'))
        assert go('kitty-y', 'kitty', 'ry', 'abc12345', resume=True)


def test_an_area_is_not_held_for_another_with_the_same_task(go):
    """Two checks of one task are two areas; one that names no area of its own may be either."""
    asked()
    launched('wave', script='D:/k/workflows/buildy.js', args={'run': 'wave', 'agents': [{'id': 'a3', 'items': 'abc12342 F3', 'area': 'p'}]})
    launched('wave-b', script='D:/k/workflows/buildy.js', args={'run': 'wave', 'agents': [{'id': 'a4', 'items': 'abc12342 F4', 'area': 'p'}]})   # a relaunch: another name, the same run
    assert go('devy-a4', task='abc12342 F4', area='a4')
    assert go('devy-a3', task='abc12342 F3', area='a3') and not go('devy-a2', task='abc12342 F2', area='a2') and not go('devy-9', task='abc12342')


def test_what_he_left_out_is_held_with_its_row_gone(go):
    asked()
    answer()
    for f in os.listdir(board.board_dir()):
        if f.endswith('.json'):
            os.remove(osp.join(board.board_dir(), f))
    assert not go('devy-a1', task='abc12341', resume=True)


def test_a_helper_the_relaunch_brings_back_joins(desk, go):
    helper = lambda: go('checky-7', 'checky', task='abc12349', resume=True)
    assert asked() == ['a1', 'a2'] and not helper()   # it waits for its areas, nobody brings it
    answer(('a1', 'wave'), ('a2', 'wave'))
    assert not helper()
    launched('wave-b', script='D:/k/workflows/buildy.js', args={'run': 'wave', 'brief': 'D:/b/wave.resume.md', 'agents': [{'id': 'a1', 'items': 'abc12341 x', 'area': 'p'}]})
    crash.refresh()
    cut_runs(desk)   # before it joined
    assert not helper()
    launched('wave-c', script='D:/k/workflows/buildy.js', args={'run': 'wave', 'brief': 'D:/b/wave.resume.md', 'agents': [{'id': 'a1', 'items': 'abc12341 x', 'area': 'p'}]})
    assert helper()


@pytest.mark.real
@pytest.mark.parametrize('branch', ['main', 'f/abc12345-x', ''])
def test_a_worktree_holds_nobody_for_who_used_it_before(desk, go, branch):
    """A shared checkout, a slot and a kit tree go on to others: only the cut agent itself waits."""
    d, kit = desk.wt, desk.wt + '-.claude'
    repo(d)
    git(d, 'checkout', '-q', *(['-b', branch] if branch else ['--detach']))
    with open(osp.join(d, 'new.html'), 'w', encoding='utf-8') as h:
        h.write('x')
    os.makedirs(kit)
    assert go('opsy-1', 'opsy', 'dep-1', 'abc12345', worktrees=[d, kit])
    desk.crash()
    for wt in (d, kit):
        assert go('opsy-2', 'opsy', 'dep-2') and board.board('check', worktree=wt, session=go.tok) == 0 and board.board('leave', session=go.tok) == 0
    assert go('opsy-3', 'opsy', 'dep-3', worktrees=[d, kit]) and not go('opsy-1', 'opsy', 'dep-1')


@pytest.mark.parametrize('broken', ['refresh', 'set_crashed', 'no module'])
def test_a_gate_that_fails_holds_only_what_was_begun(desk, go, monkeypatch, broken):
    """Or nobody could join to repair it, or work in any worktree."""
    old, new = (desk.wt + f'-{x}-.claude' for x in ('old', 'new'))
    for d in (old, new):
        os.makedirs(d)
    assert go('kitty-a', 'kitty', 'ka', 'abc12345') and board.claim_worktree(go.tok, old) == 0
    desk.crash()
    if broken == 'no module':
        monkeypatch.delattr('bossy.lib.crash_gate')
        monkeypatch.setitem(sys.modules, 'bossy.lib.crash_gate', None)
    else:
        monkeypatch.setattr(*((crash, 'refresh') if broken == 'refresh' else (board, 'set_crashed')), lambda *a, **k: 1 / 0)
    assert go('coordinator', 'coordinator', '')
    assert not go('devy-a1', task='abc12341', resume=True) and go('kitty-new', 'kitty', 'new', 'abc12350')
    assert board.board('check', worktree=old, session=go.tok) == 0 and board.board('check', worktree=new, session=go.tok) == 0
    assert go('devy-n', run='rn', task='abc12352', worktrees=[old, new]) and not go('kitty-a', 'kitty', 'ka', 'abc12345')
