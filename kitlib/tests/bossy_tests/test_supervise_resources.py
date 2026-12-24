"""supervise resources (bossy/lib/supervise_resources.py): the untracked-MR WATCH (CI-only MRs need no task, failed changes re-asked, answers kept), the prior's foreign tag, no_mrs, the split modules' re-exports.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area supervise-resources. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime as dt, re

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
    s['untrackedMrs']['repos'].pop('a', None)   # not kept: listed again next beat
    f = u['flag'](s, n + dt.timedelta(minutes=1))
    assert (w1, 'a!2' not in _what(f), u['chg']) == (False, True, 3)   # its files not read: asked again before it is flagged
    u['chg'], wn = 0, {'n': 0}

    def more():   # a beat cut mid-list keeps the answers fetched, not the half list
        wn['n'] += 1
        return wn['n'] < 3
    s = u['s']()
    u['flag'](s, n, more)
    c4, h4, i4 = u['chg'], bool(s['untrackedMrs']['repos'].get('a')), ','.join(s['untrackedMrs']['ci'])
    u['flag'](s, n + dt.timedelta(minutes=1))
    assert f'{c4}:{h4}:{i4}:{u["chg"]}' == '1:False:a!2:2'


@pytest.mark.parametrize('lost', ['mr.list', 'mr.changes'])
def test_an_unreadable_repo_takes_no_turn_from_the_others(untracked, kit_conf, monkeypatch, lost):
    """Two repos a beat: a and b stay refused, c and d are flagged by the second beat; an MR whose files stay unread by its second ask."""
    from _kit import host as khost
    kit_conf({'trackerRepos': ['a', 'b', 'c', 'd']})
    real = khost.invoke
    _patch_all(monkeypatch, khost, 'invoke', lambda v, p=None, **k: None if v == lost and p['repo'] in 'ab' else real(v, p))
    s, seen = untracked['s'](), []
    for i in range(4):
        w = _what(untracked['flag'](s, untracked['now'] + dt.timedelta(minutes=i)))
        seen.append([r for r in 'abcd' if f'{r}!3' in w])
    assert seen[1] == ['c', 'd'] and seen[3] == (['c', 'd'] if lost == 'mr.list' else ['a', 'b', 'c', 'd']), seen


def test_untracked_ci_answer_kept(untracked):
    u, n = untracked, untracked['now']
    s = u['s']()
    u['flag'](s, n)
    c1 = u['chg']
    s['untrackedMrs']['repos'].pop('a')
    f = u['flag'](s, n + dt.timedelta(minutes=1))
    assert f'{c1}:{u["chg"]}:{"a!3" in _what(f)}' == '2:2:True'


def test_untracked_tracked_mr_not_asked(untracked, monkeypatch):
    from _kit import host as khost
    u, n, real, on = untracked, untracked['now'], khost.mr_tracked, {'v': True}
    monkeypatch.setattr(khost, 'mr_tracked', lambda r, i, t=None: (on['v'] and str(i) == '3') or real(r, i, t))
    s = u['s']()
    f = u['flag'](s, n)
    assert (u['chg'], 'a!3' in _what(f), s['untrackedMrs']['repos']['a']['mrs'][2]['ciOnly']) == (1, False, None)
    on['v'] = False   # untracked since the list: not flagged unasked; its repo is listed and asked next beat
    assert 'a!3' not in _what(u['flag'](s, n + dt.timedelta(minutes=1))) and 'a' not in s['untrackedMrs']['repos']
    assert 'a!3' in _what(u['flag'](s, n + dt.timedelta(minutes=2))) and u['chg'] == 2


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
