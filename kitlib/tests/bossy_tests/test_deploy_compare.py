"""deploy compare (bossy/lib/deploy_compare.py): two branches' own commits (cherry-picks present), merges, MRs and tasks; an env branch's pushes and
reached MRs; deploy intest -Env takes them. Usage: python -X utf8 kitlib/tests/kit_tests.py --area deploy-compare. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json, os, subprocess

import pytest

pytestmark = pytest.mark.bossy


def _git(d, *a, at='2026-12-14T10:00:00+00:00'):
    env = dict(os.environ, GIT_AUTHOR_DATE=at, GIT_COMMITTER_DATE=at, GIT_AUTHOR_NAME='Ann', GIT_AUTHOR_EMAIL='a@x', GIT_COMMITTER_NAME='Ann', GIT_COMMITTER_EMAIL='a@x')
    return subprocess.run(['git', '-C', str(d), *a], env=env, capture_output=True, text=True, check=True).stdout.strip()


def _commit(d, name, at, msg=None):
    (d / name).write_text(name, encoding='utf-8')
    _git(d, 'add', name, at=at)
    _git(d, 'commit', '-q', '-m', msg or f'add {name}', at=at)
    return _git(d, 'rev-parse', 'HEAD')


@pytest.fixture
def repo(kit_env, tmp_path, monkeypatch):
    """main: base, a fix, a feature merge (!5, CU-abc); staging: base, the fix cherry-picked, its own hotfix."""
    from bossy.lib import deploy_compare as dc
    d = tmp_path / 'w'
    d.mkdir()
    _git(d, 'init', '-q', '-b', 'main')
    base = _commit(d, 'base', '2026-12-10T10:00:00+00:00')
    fix = _commit(d, 'fix', '2026-12-14T09:00:00+00:00')
    _git(d, 'checkout', '-q', '-b', 'f/CU-abc-thing')
    _commit(d, 'feat', '2026-12-14T09:30:00+00:00')
    _git(d, 'checkout', '-q', 'main')
    _git(d, 'merge', '-q', '--no-ff', 'f/CU-abc-thing', '-m', "Merge branch 'f/CU-abc-thing' into 'main'\n\nSee merge request g/w!5", at='2026-12-14T10:00:00+00:00')
    _git(d, 'checkout', '-q', '-b', 'staging', base)
    _git(d, 'cherry-pick', fix, at='2026-12-14T11:00:00+00:00')
    hot = _commit(d, 'hot', '2026-12-14T12:00:00+00:00', 'hotfix CU-zz9 on staging')
    _git(d, 'checkout', '-q', 'main')
    monkeypatch.setattr(dc, '_repos', lambda: [{'name': 'w', 'checkout': str(d), 'target': 'main', 'deploys': [{'target': 'stage', 'branch': 'staging'}]}])
    monkeypatch.setattr(dc.host, 'git_fetch', lambda *a, **k: True)
    monkeypatch.setattr(dc.tracker, 'task_tag_rx', lambda: r'CU-(?P<id>[a-z0-9]+)')
    monkeypatch.setattr(dc.tracker, 'get_task', lambda i, fresh=False: {'status': {'abc': 'promoted'}.get(i, 'open')})
    return {'d': d, 'dc': dc, 'base': base, 'hot': hot}


def _host(runs=()):
    def invoke(verb, a=None, no_memo=False):
        return {'mr.list': [], 'mr.get': {'iid': 5, 'title': 'feat: thing', 'source_branch': 'f/CU-abc-thing', 'target_branch': 'main', 'author': {'username': 'bo'}},
                'ci.runs': list(runs)}.get(verb)
    return invoke


def test_compare_two_branches(repo, monkeypatch, capsys):
    """Own commits per side, a cherry-pick counted as present, merges by source, MR + task + status per row."""
    dc = repo['dc']
    monkeypatch.setattr(dc.host, 'invoke', _host())
    assert dc.compare(['w'], 'staging', 'main', [], '2026-12-14', '2026-12-14') == 0
    o = capsys.readouterr().out
    assert 'staging not in main: 1 commit(s), 1 cherry-picked' in o and 'main not in staging: 2 commit(s), 1 cherry-picked' in o
    assert 'merges into: main 1' in o and 'MRs 1' in o and 'tasks 2 (promoted 1, open 1)' in o
    assert '| main only |' in o and 'w!5 | f/CU-abc-thing -> main | bo | abc (promoted)' in o and '| no MR |' in o and 'zz9 (open)' in o
    assert dc.compare(['w'], 'staging', '', [], '', '') == 2 and dc.compare(['w'], 'a', 'b', [], 'soon', '') == 2   # usage
    assert dc.compare(['w'], 'staging', 'nope', [], '', '') == 1 and 'ref nope not found' in capsys.readouterr().out
    monkeypatch.setattr(dc.util, 'fparam', lambda *a, **k: -1)   # deadline gone: no MR list, every task status says why; -Json prints the sidecar
    assert dc.compare(['w'], 'staging', 'main', [], '2026-12-14', '2026-12-14', json_=True) == 0
    rep = json.loads(capsys.readouterr().out)['reports'][0]
    assert rep['tasks'] and set(rep['tasks'].values()) == {'(not read: time)'}


def test_env_reach_and_intest(repo, monkeypatch, capsys):
    """Env: the branch's CI runs give the pushes (a reset to main = a deploy outside the kit); intest -Env maps the reached MRs to tasks."""
    dc, d = repo['dc'], repo['d']
    _git(d, 'branch', '-f', 'staging', 'main')   # someone reset staging to main
    runs = [{'sha': repo['hot'], 'created_at': '2026-12-14T12:05:00Z'}, {'sha': _git(d, 'rev-parse', 'main'), 'created_at': '2026-12-15T03:44:00Z'}]
    monkeypatch.setattr(dc.host, 'invoke', _host(runs))
    since = datetime.datetime(2026, 12, 15, tzinfo=datetime.timezone.utc)
    got, lines = dc.reached_mrs(['stage'], since)
    assert got == {'w!5': ['abc']} and '1 push(es), 3 commit(s), 1 MR(s)' in lines[0] and '(ci runs)' in lines[0]
    assert dc.compare([], '', '', ['stage'], '2026-12-15', '', 14, False) == 0
    assert 'reset to main -> ' in capsys.readouterr().out
    monkeypatch.setattr(dc.host, 'invoke', _host(runs[1:]))   # only the reset's run, no reflog: the base is unknown, said so
    got, lines = dc.reached_mrs(['stage'], since)
    assert 'reset or force-push in range is not visible' in lines[0]
    from bossy.lib import deploys
    monkeypatch.setattr(dc, 'reached_mrs', lambda envs, s, u=None: ({'w!5': ['abc']}, ['REACH w staging']))
    monkeypatch.setattr(deploys.tracker, 'me', lambda: None)
    deploys.mark_in_test(env=['stage'], budget_sec=1)   # no kit deploy record: the reached MRs name the tasks
    o = capsys.readouterr().out
    assert 'REACH w staging' in o and 'MAP   w!5 -> abc' in o
    deploys.mark_in_test(env=['stage'], task=['zz9'], budget_sec=1)   # -Task filters: no env sweep
    o = capsys.readouterr().out
    assert 'REACH' not in o and 'abc' not in o
    with monkeypatch.context() as mp:
        mp.setattr(deploys.jsonio, 'read_tracking', lambda *a, **k: {'tasks': {'abc': {'mrs': ['w!5']}}})
        deploys.mark_in_test(from_mrs=['w!5'], task=['zz9'], budget_sec=1)   # -Task filters -Mrs too
    o = capsys.readouterr().out
    assert 'MAP   w!5 -> abc' in o and 'abc' not in o.split('MAP', 1)[-1].split('\n', 1)[-1]
    monkeypatch.setattr(deploys.tracker, 'me', lambda: 'u1')   # tracker.mineOnly does not apply: a reached task of someone else's is checked and moved
    monkeypatch.setattr(deploys.tracker, 'mine_only', lambda: True)
    monkeypatch.setattr(deploys.tracker, 'get_task', lambda i, fresh=False: {'id': i, 'name': 'x', 'status': 'promoted', 'assignees': []})
    deploys.mark_in_test(env=['stage'], apply=True, budget_sec=1)
    assert 'SKIP  abc  no MRs found' in capsys.readouterr().out   # past the assignee check, at the MR probe
