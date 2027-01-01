"""supervise resources (bossy/lib/supervise_resources.py): the untracked-MR WATCH (CI-only MRs need no task, failed changes re-asked, answers kept), the prior's foreign tag, no_mrs, the split modules' re-exports.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area supervise-resources. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime as dt, json, os, re
import os.path as osp

import pytest

from helpers import _patch_all, kitfn


# ---- supervise untracked-MR WATCH: CI-only MRs need no task
@pytest.fixture
def untracked(kit_conf, monkeypatch):
    from _kit import host as khost
    kit_conf({'trackerRepos': ['a']})
    mrd = dt.datetime.now(dt.timezone.utc).isoformat()
    st = {'chg': 0, 'fail': False}

    def mk(i, t):
        return {'iid': i, 'title': t, 'source_branch': f'b{i}', 'target_branch': 'main', 'author': {'username': 'u'}, 'merged_at': mrd}

    def invoke(v, p=None, no_memo=False):
        if v == 'mr.list':
            return [mk(1, 'ci: runner'), mk(2, 'chore: pipeline'), mk(3, 'feat: y')]
        if v == 'mr.changes':
            st['chg'] += 1
            if str(p.get('n')) == '2' and st['fail']:
                st['fail'] = False
                raise TimeoutError('timeout')
            return {'changes': [{'new_path': '.gitlab-ci.yml' if str(p.get('n')) == '2' else 'src/a.ts'}]}
    _patch_all(monkeypatch, khost, 'invoke', invoke)
    monkeypatch.setattr(khost, 'host_project', lambda r, raw=False: r, raising=False)
    monkeypatch.setattr(khost, 'host_type', lambda: 'gitlab')
    st['flag'] = kitfn('bossy.lib.supervise_flags', 'untracked_mr_flag')
    st['now'] = dt.datetime.now().astimezone()
    st['s'] = lambda: {'hostUser': {'at': str(st['now']), 'v': 'u'}}
    return st


def _what(f):
    return str((f or {}).get('what', ''))


def test_untracked_ci_only(untracked):
    w = _what(untracked['flag'](untracked['s'](), untracked['now']))
    assert 'a!3' in w and not re.search('a!1 |a!2 ', w)


def test_untracked_failed_changes_reasked(untracked):
    u, n = untracked, untracked['now']
    u['fail'] = True
    s = u['s']()
    w1 = 'a!2' in _what(u['flag'](s, n))
    s['untrackedMrs']['repos'].pop('a')
    f = u['flag'](s, n + dt.timedelta(minutes=1))
    assert (w1, 'a!2' not in _what(f), u['chg']) == (True, True, 3)
    u['chg'], wn = 0, {'n': 0}

    def more():   # a beat cut mid-list keeps the answers fetched, not the half list
        wn['n'] += 1
        return wn['n'] < 3
    s = u['s']()
    u['flag'](s, n, more)
    c4, h4, i4 = u['chg'], bool(s['untrackedMrs']['repos']['a'].get('mrs')), ','.join(s['untrackedMrs']['ci'])
    u['flag'](s, n + dt.timedelta(minutes=1))
    assert f'{c4}:{h4}:{i4}:{u["chg"]}' == '1:False:a!2:2'


def test_untracked_ci_answer_kept(untracked):
    u, n = untracked, untracked['now']
    s = u['s']()
    u['flag'](s, n)
    c1 = u['chg']
    s['untrackedMrs']['repos'].pop('a')
    f = u['flag'](s, n + dt.timedelta(minutes=1))
    assert f'{c1}:{u["chg"]}:{"a!3" in _what(f)}' == '2:2:True'


def test_untracked_tracked_mr_not_asked(untracked, kit_conf, monkeypatch):
    from _kit import host as khost
    u, n, real, on = untracked, untracked['now'], khost.mr_tracked, {'v': True}
    monkeypatch.setattr(khost, 'mr_tracked', lambda r, i, t=None: (on['v'] and str(i) == '3') or real(r, i, t))
    s = u['s']()
    f = u['flag'](s, n)
    assert (u['chg'], 'a!3' in _what(f), s['untrackedMrs']['repos']['a']['mrs'][2]['ciOnly']) == (1, False, None)
    on['v'] = False   # untracked since the list: not flagged unasked; its repo is listed and asked next beat
    assert 'a!3' not in _what(u['flag'](s, n + dt.timedelta(minutes=1))) and s['untrackedMrs']['repos']['a']['again']
    assert 'a!3' in _what(u['flag'](s, n + dt.timedelta(minutes=2))) and u['chg'] == 2
    kit_conf({'trackerRepos': ['a', 'b']})   # listed again it hangs until the beat is over: one turn at the front, not every one
    call, late, on['v'], s = khost.invoke, {'v': False}, True, u['s']()
    u['flag'](s, n)
    on['v'] = False
    _patch_all(monkeypatch, khost, 'invoke', lambda v, p=None, **k: late.update(v=True) if p['repo'] == 'a' else call(v, p))
    for i in range(1, 5):
        late['v'] = False
        u['flag'](s, n + dt.timedelta(minutes=40 * i), lambda: not late['v'])
    assert dt.datetime.fromisoformat(s['untrackedMrs']['repos']['b']['at'].replace('Z', '+00:00')) > n + dt.timedelta(minutes=50)


def test_flag_hours_add_the_current_hour_bucket():
    """A flag goes into a new bucket for this hour; older buckets are kept."""
    from bossy.lib import supervise_stats as ss
    at = dt.datetime.now().astimezone()
    old = {'h': (ss.dt(at) - dt.timedelta(hours=2)).strftime('%Y%m%d%H'), 'f': []}
    out = ss.update_flag_hours([old], at, [{'level': 'WATCH', 'what': 'DEMO thing broke'}])
    assert [b['h'] for b in out] == [old['h'], ss.dt(at).strftime('%Y%m%d%H')] and out[-1]['f'][0]['l'] == 'WATCH'


@pytest.mark.parametrize('bad, cut, hangs, seen', [
    ('a', 99, False, ['b', 'bcd', 'bcd', 'bcd']), ('d', 99, False, ['ab', 'abc', 'abc', 'abc']), ('ab', 99, False, ['', 'cd', 'cd', 'cd']),
    ('abcd', 99, False, ['', '', '', '']), ('a', 2, True, ['', 'b', 'bc', 'bcd']), ('a', 2, False, ['', 'b', 'bc', 'bcd'])])
def test_an_unread_repo_costs_the_others_nothing(untracked, kit_conf, monkeypatch, bad, cut, hangs, seen):
    """Each repo keeps its own outcome: the readable ones are flagged, the unread ones named 'not checked' (never 'no MRs') until they answer."""
    from _kit import host as khost
    from bossy.lib import supervise_flags as sf
    kit_conf({'trackerRepos': list('abcd')})
    real, n, down, at, s = khost.invoke, {'n': 0}, {'v': bad}, untracked['now'], untracked['s']()

    def invoke(v, p=None, **k):
        n['n'] += 1
        if p['repo'] in down['v']:
            if hangs:   # until its time limit: the beat is over
                n['n'] += 99
                raise TimeoutError('timeout')
            return None
        return [m for m in real(v, p) if m['iid'] == 3] if v == 'mr.list' else real(v, p)
    _patch_all(monkeypatch, khost, 'invoke', invoke)

    def beat(i, c=99):
        n['n'] = 0
        w = _what(untracked['flag'](s, at + dt.timedelta(minutes=i), lambda: n['n'] < c))
        return ''.join(r for r in 'abcd' if f'{r}!3' in w)
    assert [beat(i, cut) for i in range(4)] == seen
    w = _what(sf.unread_mrs_flag(s))
    assert 'not checked' in w and [r for r in 'abcd' if f'{r} (last read never)' in w] == list(bad)
    down['v'] = ''
    beat(40)
    assert beat(41) == 'abcd' and sf.unread_mrs_flag(s) is None
    down['v'] = 'a'   # unread later: its known MRs stay
    beat(99)
    assert beat(100) == 'abcd'
    w = _what(sf.unread_mrs_flag(s))
    assert 'a (last read ' in w and 'never' not in w


def test_a_cut_beat_after_a_refused_repo_still_reaches_the_next(untracked, kit_conf, monkeypatch):
    """a stays refused and each beat ends after two host calls: b keeps its turn and its answers, flagged by the third beat."""
    from _kit import host as khost
    kit_conf({'trackerRepos': ['a', 'b']})
    real, n = khost.invoke, {'n': 0}

    def invoke(v, p=None, **k):
        n['n'] += 1
        return None if p['repo'] == 'a' else real(v, p)
    _patch_all(monkeypatch, khost, 'invoke', invoke)
    s = untracked['s']()
    for i in range(3):
        n['n'] = 0
        w = _what(untracked['flag'](s, untracked['now'] + dt.timedelta(minutes=i), lambda: n['n'] < 2))
    assert 'b!3' in w


KINDS = ('ok', 'refused', 'raises', 'hangs', 'files hang', 'late')


@pytest.mark.parametrize('seed', range(40))
def test_every_readable_repo_is_read_within_n_beats(untracked, kit_conf, monkeypatch, seed):
    """Any mix of refused, hanging and slow repos, any budget one readable repo fits in: nobody is first twice while another waits, so each
    readable repo is read in every n beats (n = the repos; once, while a big one saves its 9 answers, 9 more), the others are named 'not checked'."""
    import random
    from _kit import host as khost
    from bossy.lib import supervise_flags as sf
    rng = random.Random(seed)
    repos = list('abcdefgh')[:rng.randint(2, 8)]
    kind = {r: rng.choice(KINDS) for r in repos} | {rng.choice(repos): 'ok'}
    big, cut = rng.choice([r for r in repos if kind[r] == 'ok']), rng.randint(3, 6)
    kit_conf({'trackerRepos': repos})
    n, s = {'n': 0}, untracked['s']()
    mrs = lambda r: [{'iid': i, 'title': 'feat: y', 'source_branch': 'b', 'target_branch': 'main', 'author': {'username': 'u'}, 'merged_at': untracked['now'].isoformat()}
                     for i in range(1, 10 if r == big else 3)]

    def invoke(v, p=None, **k):
        r, ls = p['repo'], v == 'mr.list'
        n['n'] += 100 if kind[r] in ('hangs', 'raises', 'late') or kind[r] == 'files hang' and not ls else 1
        if kind[r] == 'raises':
            raise TimeoutError('timeout')
        if kind[r] in ('refused', 'hangs') or kind[r] == 'files hang' and not ls:
            return None
        return mrs(r) if ls else {'changes': [{'new_path': 'src/a.ts'}]}
    _patch_all(monkeypatch, khost, 'invoke', invoke)
    read, last = {r: -1 for r in repos}, {}
    for i in range(12 * len(repos)):
        n['n'], at = 0, untracked['now'] + dt.timedelta(minutes=40 * i)   # past the cache time: every repo waits in every beat
        s['hostUser']['at'] = str(at)
        untracked['flag'](s, at, lambda: n['n'] < cut)
        for r in repos:
            a = (s['untrackedMrs']['repos'].get(r) or {}).get('at')
            if a != last.get(r):
                last[r], read[r] = a, i
            wait = len(repos) + (0 if 0 <= read[big] <= i - len(repos) else 9)
            assert kind[r] != 'ok' or i - read[r] < wait, (kind, cut, i, r)
    assert read[big] >= 0 and len(s['untrackedMrs']['repos'][big]['mrs']) == 9
    w = _what(sf.unread_mrs_flag(s))
    assert [r for r in repos if f'{r} (last read never)' in w] == [r for r in repos if kind[r] != 'ok']


def test_a_repo_that_needs_several_beats_is_done_before_the_next(untracked, kit_conf, monkeypatch):
    """Two host calls a beat, two answers a repo: one repo flagged every two beats; at the back after each beat all four came only at the end."""
    from _kit import host as khost
    kit_conf({'trackerRepos': list('abcd')})
    real, n, s, seen = khost.invoke, {'n': 0}, untracked['s'](), []

    def invoke(v, p=None, **k):
        n['n'] += 1
        return real(v, p)
    _patch_all(monkeypatch, khost, 'invoke', invoke)
    for i in range(8):
        n['n'] = 0
        w = _what(untracked['flag'](s, untracked['now'] + dt.timedelta(minutes=i), lambda: n['n'] < 2))
        seen.append(''.join(r for r in 'abcd' if f'{r}!3' in w))
    assert seen == ['', 'a', 'a', 'ab', 'ab', 'abc', 'abc', 'abcd']


def test_a_killed_sweep_has_its_try_on_disk(untracked, kit_conf, monkeypatch):
    """The sweep dies inside a's read: the next one starts at b, no other key of the state file is touched; a sweep that only looks writes nothing."""
    from _kit import host as khost, jsonio
    from bossy.lib import supervise
    kit_conf({'trackerRepos': ['a', 'b'], 'tracker': {'type': 'clickup'}})
    asked, real = [], khost.invoke

    def invoke(v, p=None, **k):
        asked.append(p['repo'])
        if p['repo'] == 'a':
            raise KeyboardInterrupt
        return real(v, p)
    _patch_all(monkeypatch, khost, 'invoke', invoke)
    jsonio.write_atomic(supervise.state_file(), jsonio.dumps({'known': {'x': '1'}}))
    for write in (False, True, True):
        st = jsonio.read_json(supervise.state_file())
        st['hostUser'] = {'at': str(untracked['now']), 'v': 'u'}
        sw = supervise.Sweep(untracked['now'].timestamp(), st, budget=60)
        sw.write = write
        with pytest.raises(KeyboardInterrupt):
            supervise.sec_untracked_mrs(sw)
        asked.append('|')
        assert jsonio.read_json(supervise.state_file())['known'] == {'x': '1'}
    assert ''.join(asked) == 'a|a|bbba|'


def test_the_sweep_shows_an_unread_repo_and_an_ack_hides_only_that_one(untracked, kit_conf, monkeypatch):
    from bossy.lib import supervise, supervise_report
    kit_conf({'trackerRepos': ['api', 'web'], 'tracker': {'type': 'clickup'}})
    st = {'untrackedMrs': {'user': 'u', 'repos': {r: {'at': str(untracked['now'])} for r in ('api', 'web')}, 'ci': {}}}

    def sweep():
        sw = supervise.Sweep(untracked['now'].timestamp(), st, budget=60)
        supervise.sec_untracked_mrs(sw)
        return [f for f in sw.flags if f.get('kind') == 'MRS NOT CHECKED']
    st['untrackedMrs']['repos']['api']['miss'] = str(untracked['now'])
    f = sweep()
    assert len(f) == 1 and 'api (' in f[0]['what'] and 'web (' not in f[0]['what']
    st['known'] = {r: str(untracked['now']) for r in f[0]['refs']}   # what supervise -Ack keeps for a flag with refs
    st['acks'] = {} if f[0]['refs'] else {supervise_report.flag_key(f[0]['what']): {'at': str(untracked['now'])}}
    assert sweep() == []
    st['untrackedMrs']['repos']['web']['miss'] = str(untracked['now'])
    f = supervise_report.select_flags(sweep(), st['acks'], untracked['now'])
    assert len(f) == 1 and 'web (' in f[0]['what'] and 'api (' not in f[0]['what']


def test_a_repo_read_in_part_is_named_not_checked(untracked):
    from bossy.lib import supervise_flags as sf
    n, s = {'n': 0}, untracked['s']()

    def once():
        n['n'] += 1
        return n['n'] < 3
    assert untracked['flag'](s, untracked['now'], once) is None and 'a (last read never)' in _what(sf.unread_mrs_flag(s))
    untracked['flag'](s, untracked['now'] + dt.timedelta(minutes=1))
    assert sf.unread_mrs_flag(s) is None


def test_the_sweep_tells_its_sections_if_it_writes(kit_conf, monkeypatch):
    from bossy.lib import supervise
    seen = []
    monkeypatch.setattr(supervise, '_beat', lambda sw, fix: seen.append(sw.write))
    monkeypatch.setattr(supervise, '_acks', lambda sw: None)
    monkeypatch.setattr(supervise, '_finish', lambda sw, *a: sw)
    for w in (True, False):
        supervise.sweep(write=w)
    assert seen == [True, False]


def test_an_unreadable_state_file_is_not_written_over(untracked, kit_conf, monkeypatch):
    from _kit import jsonio
    from bossy.lib import supervise
    kit_conf({'trackerRepos': ['a'], 'tracker': {'type': 'clickup'}})
    jsonio.write_atomic(supervise.state_file(), jsonio.dumps({'known': {'x': '1'}}))
    real = jsonio.read_json
    text = jsonio.read_text
    monkeypatch.setattr(jsonio, 'read_text', lambda p: None if p == supervise.state_file() else text(p))
    sw = supervise.Sweep(untracked['now'].timestamp(), untracked['s'](), budget=60)
    sw.write = True
    supervise.sec_untracked_mrs(sw)
    monkeypatch.setattr(jsonio, 'read_text', text)
    assert real(supervise.state_file()) == {'known': {'x': '1'}}


def test_a_failed_save_does_not_stop_the_read(untracked, kit_conf, monkeypatch):
    from _kit import jsonio
    from bossy.lib import supervise
    kit_conf({'trackerRepos': ['a'], 'tracker': {'type': 'clickup'}})

    def refuse(*a, **k):
        raise PermissionError('held')
    monkeypatch.setattr(jsonio, 'write_atomic', refuse)
    sw = supervise.Sweep(untracked['now'].timestamp(), untracked['s'](), budget=60)
    sw.write = True
    supervise.sec_untracked_mrs(sw)
    assert any('a!3' in f['what'] for f in sw.flags)


def test_a_refused_repo_is_asked_again_only_after_the_cache_time(untracked, monkeypatch):
    from _kit import host as khost
    asked, s = [], untracked['s']()
    _patch_all(monkeypatch, khost, 'invoke', lambda v, p=None, **k: asked.append(v))
    for i in (0, 1, 40):
        untracked['flag'](s, untracked['now'] + dt.timedelta(minutes=i))
    assert len(asked) == 2


@pytest.mark.parametrize('text', [None, '', '{"known": {"x"', 'null'])
def test_a_missing_or_broken_state_file_still_gets_the_try(untracked, kit_conf, text):
    from _kit import jsonio
    from bossy.lib import supervise
    kit_conf({'trackerRepos': ['a'], 'tracker': {'type': 'clickup'}})
    if text is not None:
        with open(supervise.state_file(), 'w', encoding='utf-8') as h:
            h.write(text)
    sw = supervise.Sweep(untracked['now'].timestamp(), untracked['s'](), budget=60)
    sw.write = True
    supervise.sec_untracked_mrs(sw)
    assert jsonio.read_json(supervise.state_file())['untrackedMrs']['repos']['a']['try']
    assert jsonio.read_text(supervise.state_file() + '.bad') == (text or None)   # what it held is kept beside it


def test_a_repo_not_reached_yet_is_named_not_checked(untracked, kit_conf):
    from bossy.lib import supervise_flags as sf
    kit_conf({'trackerRepos': ['a', 'b', 'c']})
    s = untracked['s']()
    untracked['flag'](s, untracked['now'])
    f = sf.unread_mrs_flag(s)
    assert 'not reached yet: c' in _what(f) and 'a (' not in _what(f) and 'could not be read' not in _what(f) and 'login' not in str(f)
    s['untrackedMrs']['repos']['a']['miss'] = True   # one refused, one waiting: each says its own
    f = sf.unread_mrs_flag(s)
    assert 'could not be read: a (last read ' in _what(f) and 'not reached yet: c' in _what(f) and 'login' in str(f)


def test_no_git_host_in_the_config_names_no_repo(untracked, kit_conf, monkeypatch):
    from _kit import host as khost
    from bossy.lib import supervise_flags as sf
    s = untracked['s']()
    untracked['flag'](s, untracked['now'])
    monkeypatch.setattr(khost, 'host_type', lambda: '')
    monkeypatch.setattr(khost, 'host_user', lambda: '')
    kit_conf({'trackerRepos': ['a', 'new']})
    s.pop('hostUser')   # its cache time is over
    untracked['flag'](s, untracked['now'] + dt.timedelta(minutes=40))
    assert sf.unread_mrs_flag(s) is None


@pytest.mark.parametrize('older', [None, 'file', 'folder'])
def test_a_broken_state_file_is_kept_byte_for_byte(untracked, kit_conf, older):
    """An older copy stays; no copy possible (a folder has its name): logged, and save leaves the broken file as it is."""
    from pathlib import Path
    from _kit import log
    from bossy.lib import supervise
    kit_conf({'trackerRepos': ['a'], 'tracker': {'type': 'clickup'}})
    f, raw = Path(supervise.state_file()), b'\xef\xbb\xbf{"known":\r\n {"x\xff'
    bad = Path(f'{f}.bad')
    f.write_bytes(raw)
    if older == 'file':
        bad.write_bytes(b'older')
    elif older:
        bad.mkdir()
    sw = supervise.Sweep(untracked['now'].timestamp(), untracked['s'](), budget=60)
    sw.write = True
    supervise.sec_untracked_mrs(sw)
    assert any('a!3' in x['what'] for x in sw.flags)
    logged = [r for r in log.read_log(['calls'], untracked['now'].astimezone(dt.timezone.utc) - dt.timedelta(minutes=1)) if r.get('event') == 'state-bad']
    if older == 'folder':
        assert f.read_bytes() == raw and len(logged) == 1
    else:
        assert Path(f'{f}.bad2' if older else bad).read_bytes() == raw and f.read_bytes() != raw and not logged
        assert not older or bad.read_bytes() == b'older'


def test_a_lone_surrogate_in_the_state_file_does_not_stop_the_read(untracked, kit_conf):
    from bossy.lib import supervise
    kit_conf({'trackerRepos': ['a'], 'tracker': {'type': 'clickup'}})
    with open(supervise.state_file(), 'w', encoding='utf-8') as h:
        h.write('{"known": {"x": "\\ud800"}}')
    sw = supervise.Sweep(untracked['now'].timestamp(), untracked['s'](), budget=60)
    sw.write = True
    supervise.sec_untracked_mrs(sw)
    assert any('a!3' in x['what'] for x in sw.flags)
    from _kit import jsonio
    assert jsonio.read_json(supervise.state_file())['known'] == {'x': '\ud800'} and jsonio.read_json(supervise.state_file())['untrackedMrs']


def test_a_cut_read_keeps_the_known_mrs(untracked):
    from bossy.lib import supervise_flags as sf
    n, s = {'n': 0}, untracked['s']()

    def once():
        n['n'] += 1
        return n['n'] < 3
    assert 'a!3' in _what(untracked['flag'](s, untracked['now']))
    s['untrackedMrs']['ci'].clear()
    assert 'a!3' in _what(untracked['flag'](s, untracked['now'] + dt.timedelta(minutes=40), once))
    w = _what(sf.unread_mrs_flag(s))
    assert 'a (last read ' in w and 'never' not in w


def test_an_unknown_host_user_is_not_checked(untracked, monkeypatch):
    from _kit import host as khost
    from bossy.lib import supervise_flags as sf
    monkeypatch.setattr(khost, 'host_user', lambda: '')
    s, n = {}, untracked['now']
    monkeypatch.setattr(khost, 'host_type', lambda *a: '')   # no git host set up: nothing to check, nothing said
    assert untracked['flag'](s, n) is None and sf.unread_mrs_flag(s) is None
    monkeypatch.setattr(khost, 'host_type', lambda *a: 'gitlab')
    assert untracked['flag'](s, n) is None and 'a (last read never)' in _what(sf.unread_mrs_flag(s))
    monkeypatch.setattr(khost, 'host_user', lambda: 'u')   # known again: read in the next beat
    assert 'a!3' in _what(untracked['flag'](s, n + dt.timedelta(minutes=1))) and sf.unread_mrs_flag(s) is None


def test_untracked_off_without_tracker(kit_conf, monkeypatch):
    """tracker.type none: no untracked-MR WATCH and no host call."""
    sec = kitfn('bossy.lib.supervise', 'sec_untracked_mrs')
    monkeypatch.setitem(sec.__globals__, 'fn', lambda name: pytest.fail(f'called {name}'))
    kit_conf({'tracker': {'type': 'none'}})
    sw = type('SW', (), {'state': {}, 'dt': None, 'flags': [], 'within': lambda self, x: True})()
    assert sec(sw) is None and sw.flags == []


def test_prior_foreign_tag(kit_conf):
    """tracker.branchTag: a tag-prefixed hit of its own task is no PRIOR; another task's is, unless a live brief names both."""
    pf = kitfn('bossy.lib.supervise_flags', 'prior_foreign')
    kit_conf({'tracker': {'branchTag': 'CU-'}})
    own, other = {'task': 'abc1', 'reason': '', 'matched': [{'ref': 'f/CU-abc1-x'}]}, {'ref': 'f/CU-zzz9-y'}
    assert list(pf(own, [])) == [] and list(pf({**own, 'matched': [other]}, [])) == [other]
    assert list(pf({**own, 'matched': [other]}, ['wave: abc1 and zzz9'])) == []
    kit_conf({'tracker': {'branchTag': ''}})
    assert list(pf({**own, 'matched': [other]}, ['wave: abc1 and zzz9'])) == [other]   # no tag: no task id read from a ref


def test_no_mrs():
    from bossy.lib.supervise_resources import no_mrs
    s = [{'agentId': 'b1', 'label': 'build:W2'}, {'agentId': 'b2', 'label': 'local:W2'}]
    r1 = {'mrs': [], 'worktrees': ['C:\\wt\\w2-web'], 'deferred': [{'id': 'T9'}]}
    rs = [{'agentId': 'b1', 'result': r1}, {'agentId': 'b2', 'result': {'mrs': [{'url': 'u'}]}}]
    tk = {'tasks': {'T9': {'mrs': ['api!4']}}}
    got = [no_mrs(s, rs, 'build:W2', r1, 'not done', tk), no_mrs(s, rs[:1], 'build:W2', r1, 'not done', tk),
           no_mrs(s, rs[:1], 'build:W2', r1, 'not done', {'tasks': {'T9': {'mrs': ['web!5']}}}), no_mrs(s, rs[:1], 'build:W2', r1, 'shipped', tk),
           no_mrs(s, rs[:1], 'build:W2', r1, 'not done', {'tasks': {'T9': {'done': True, 'mrs': ['web!5']}}})]
    assert [bool(x) for x in got] == [False, True, False, False, True]
    assert no_mrs(s, [*rs[:1], {'agentId': 'b2', 'result': 'plain text'}], 'build:W2', r1, 'not done', tk)   # a step that answered in words
    r9 = {'mrs': [], 'done': ['T9'], 'worktrees': ['D:/w/x-web']}
    assert no_mrs([], [], 'build:T9', r9, 'not done', tracking={'tasks': {'T9': {'done': False, 'mrs': ['web!12']}}}) is False
    assert no_mrs([], [], 'build:T9', r9, 'not done', tracking={'tasks': {'T9': [{'done': True, 'mrs': ['web!12']}]}}) is True


def test_split_modules_reexport():   # KA8-73b R9 move: old supervise_resources callers reach the flags, shells, release and stop names
    import importlib
    from bossy.lib import supervise_resources as sr
    for mod in ('bossy.lib.supervise_flags', 'bossy.lib.supervise_shells', 'bossy.lib.release_cleanup', 'bossy.lib.stop'):
        m = importlib.import_module(mod)
        assert all(getattr(sr, n) is getattr(m, n) for n in sr._MOVED[mod]), mod
    from bossy.lib.supervise_resources import close_finished_runs, release_agent   # from-import reaches them too
    assert release_agent.__module__ == 'bossy.lib.release_cleanup' and close_finished_runs.__module__ == 'bossy.lib.stop'


def test_a_quiet_shell_is_named_after_half_an_hour_whatever_ran_before(kit_env, monkeypatch):
    """N40: the limit was learned from how long shells live: 30 became 60 min."""
    import datetime
    from _kit import log
    from bossy.lib import supervise_shells as shells
    now = datetime.datetime.now(datetime.timezone.utc)
    shells.shell_sweep({'shells': {'1@x': {'listed': True, 'age': 900}}}, now, procs=[], sampler=lambda pids: {}, gap_seconds=0)
    assert shells._p('supervise.shellStuckMinutes') == 30 and not [o for o in log.read_log(['params'], now) if o.get('key') == 'supervise.shellStuckMinutes']


def test_local_env_queued_agent_waits_and_idle_log_spikes(kit_env):
    """status_waits hook: an env-queued agent is WAITING while the controller beats; an idle log keeps its size, so its first errors flag."""
    import time
    from _kit import jsonio, paths, proc
    from bossy.lib import hooks, localenv_supervise as le
    me, d = os.getpid(), paths.kit_path('localenv', create=True)
    st = {'loop': {'beat': paths.kit_stamp(), 'pid': me, 'pstart': proc.pid_start(me)}, 'train': {'id': 't1', 'phase': 'waiting for build'},
          'requests': [{'agent': 'devy-1', 'kind': 'deploy', 'id': 'q1', 'status': 'queued'}, {'agent': 'devy-2', 'kind': 'deploy', 'id': 'q2', 'status': 'done'}]}
    jsonio.write_atomic(osp.join(d, 'rm.json'), json.dumps(st))
    w = hooks.run('status_waits')
    assert [x['agent'] for x in w] == ['devy-1'] and w[0]['why'] == 'rm deploy q1 queued, train t1 waits for build', w
    jsonio.write_atomic(osp.join(d, 'rm.json'), json.dumps({**st, 'loop': {**st['loop'], 'beat': '2020-01-01T00:00:00Z'}}))
    assert hooks.run('status_waits') == []   # no controller beat: STUCK rules again
    lg = osp.join(paths.kit_path('localenv-logs', create=True), 'rm-api.log')
    with open(lg, 'w', encoding='utf-8') as fh:
        fh.write('started\n')
    os.utime(lg, (time.time() - 30 * 86400,) * 2)
    assert le.log_spikes([]) == []   # idle past localEnv.logWindowHours: its size kept
    with open(lg, 'a', encoding='utf-8') as fh:
        fh.write('ERROR boom\n')
    assert [f['what'] for f in le.log_spikes([])] == [f'ERROR SPIKE: 1 new error line(s) in {osp.abspath(lg)}']


def test_local_env_flag_once_past_an_unread_status(kit_env, monkeypatch):
    """A dead train and expired marks flag once: a status that could not be read between two sweeps does not bring them back."""
    looked = []
    from _kit import jsonio, paths, proc
    from bossy.lib import localenv_supervise as le
    jsonio.write_atomic(osp.join(paths.kit_path('localenv', create=True), 'rm.json'), '{}')
    for n, v in (('_has_local', lambda: True), ('_background', lambda *a: []), ('log_spikes', lambda *a: looked.append(1) or []), ('dep_source_flags', lambda: [])):
        monkeypatch.setattr(le, n, v)
    good = json.dumps([{'env': 'rm', 'services': [], 'trainDead': {'id': 't1', 'phase': 'build', 'why': 'x'}, 'marks': {'expired': ['m1'], 'baseline': 'b', 'binlogDays': 30}}])
    seen = []
    for out, code in ((good, 0), ('', -1), (good, 0)):
        monkeypatch.setattr(le, 'read_env_status', lambda sw, out=out, code=code: proc.ExeResult(code, out, '', code < 0))
        seen.append([f['what'].split(':')[0] for f in le.supervise_flags_local_env() if 'what' in f])
    assert seen == [['TRAIN STALLED', 'MARKS EXPIRED'], ['LOCAL ENV STATUS unread this sweep'], []]
    assert len(looked) == 2   # unread: a running test's lease is unseen, so the log lines wait, unjudged


def test_a_service_restarts_when_its_database_is_back_and_never_while_it_runs(kit_env, monkeypatch):
    import types
    from _kit import paths
    from bossy.lib import localenv_supervise as le
    import os.path as osp
    lg, db, did = osp.join(paths.kit_path('localenv-logs', create=True), 'rm-api.log'), {'up': False}, []
    monkeypatch.setattr(le, '_answers', lambda dep: db['up'])
    monkeypatch.setattr(le.proc, 'kit_cmd', lambda *a, **k: did.append(a) or types.SimpleNamespace(code=0, out=''))
    envs = [{'env': 'rm', 'release': 1, 'services': [{'service': 'api', 'state': 'down'}]}]

    def look(*lines):
        with open(lg, 'a', encoding='utf-8') as fh:
            fh.writelines(x + '\n' for x in lines)
        return [(f['level'], f['what'][:11]) for f in le.log_spikes(envs, auto_fix=True)]
    bad = 'ERROR failed to start: connection refused: localhost:3306'
    look('started')
    assert look(bad) == [('ACT', 'ERROR SPIKE')] and look() == [] and not did
    db['up'] = True   # no new line: the restart waits in the size file
    assert look() == [('INFO', 'auto-fixed:')] and len(did) == 1 and look() == []
    db['up'] = False
    look(bad)
    db['up'], envs[0]['services'][0]['state'] = True, 'up'   # it came up by itself, then a line that only looks like a failed start
    assert look() == [] and look(bad) == [('ACT', 'ERROR SPIKE')] and len(did) == 1
    db['up'], envs[0]['services'][0]['state'] = False, 'down'
    os.remove(osp.join(paths.kit_path('cache'), 'localenv-retries.json'))   # the next window
    look(bad)
    db['up'] = True   # back, with one more line of the failed start: one restart, not one for the line and one for the wait
    assert look(bad) == [('INFO', 'auto-fixed:')] and len(did) == 2


def test_a_real_error_behind_200_known_ones_is_seen(kit_env, monkeypatch):
    from _kit import paths
    from bossy.lib import localenv_supervise as le
    import os.path as osp
    lg = osp.join(paths.kit_path('localenv-logs', create=True), 'rm-api.log')
    monkeypatch.setattr(le.config, 'setting', lambda k, d=None: ['known noise'] if k == 'localEnv.expectedErrors' else d)
    open(lg, 'w', encoding='utf-8').close()
    le.log_spikes([])
    with open(lg, 'a', encoding='utf-8') as fh:
        fh.write('ERROR known noise\n' * 200 + 'ERROR application failed to start\n')
    text = le.jsonio.read_text
    sizes = osp.join(paths.kit_path('cache'), 'localenv-log-sizes.json')
    with monkeypatch.context() as mp:   # the size file is held for a moment: nothing is forgotten
        mp.setattr(le.jsonio, 'read_text', lambda p: None if str(p) == sizes else text(p))
        assert le.log_spikes([]) == []
        held = [None]   # held for the first read only: held, not empty
        mp.setattr(le.jsonio, 'read_text', lambda p: held.pop() if held and str(p) == sizes else text(p))
        assert le._kept(sizes) == ({}, False)
    assert ['failed to start' in f['what'] and '1 new error' in f['problem'] for f in le.log_spikes([])] == [True]
    d = osp.dirname(lg)
    for n in ('rm-web.log', 'rm-web.fail-r12.log'):   # a new log is read from its start (N50); the kept copy of a failed start is no service (N404)
        with open(osp.join(d, n), 'w', encoding='utf-8') as fh:
            fh.write('ERROR at start\n')
    assert [f['what'] for f in le.log_spikes([])] == [f"ERROR SPIKE: 1 new error line(s) in {osp.abspath(osp.join(d, 'rm-web.log'))}"]
    le.jsonio.write_atomic(sizes, '{"pending rm/api": "localhost:1"}')   # no log read yet: old lines are no news
    assert le.log_spikes([]) == []


def test_a_sweep_writes_its_times_only_to_the_same_holder(kit_env):
    from _kit import paths
    import contextlib
    from bossy.lib.supervise_flags import save_times
    f = osp.join(paths.kit_path('phones', create=True), 'p1.json')
    read = lambda: json.load(open(f, encoding='utf-8'))
    old = {'lane': 'p1', 'agent': 'a', 'session': 's1', 'since': 't1'}
    for now, want in ((old | {'note': 'n'}, old | {'note': 'n', 'seen': 't9'}), ({'lane': 'p1', 'agent': 'b', 'session': 's2', 'since': 't5'},) * 2):
        with open(f, 'w', encoding='utf-8') as fh:
            json.dump(now, fh)
        save_times(f, old | {'seen': 't9'}, contextlib.nullcontext)
        assert read() == want
    os.remove(f)
    save_times(f, old, contextlib.nullcontext)   # released since the read
    assert not osp.exists(f)


def test_a_lane_with_a_bird_name_takes_its_products_expected_errors(kit_env, monkeypatch):
    """N405: envy's resolved lane config carries the product's list, with or without a lane entry of its own."""
    from bossy.lib import localenv_supervise as le
    from envy.lib import config as envs

    def cfg(e):
        if e == 'rm-kestrel':
            return {'expectedErrors': ['listed']}
        raise RuntimeError('unknown env')
    monkeypatch.setattr(envs, 'get_env_cfg', cfg)
    monkeypatch.setattr(le.config, 'setting', lambda k, d=None: ['listed'] if k == 'localEnv.envs.hm.expectedErrors' else d)
    flag = lambda env, line: le.spike_flag({'path': f'x/{env}-api.log', 'expected': 0, 'lines': [line], **le.log_class([line])}, [{'env': env, 'leases': 1}], False, {}, None)
    for env in ('rm-kestrel', 'hm2'):
        assert flag(env, 'ERROR listed') is None and flag(env, 'ERROR other'), env
