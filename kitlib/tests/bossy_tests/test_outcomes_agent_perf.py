"""Agent performance rollups (bossy/lib/outcomes.py perf_value / perf_rollup / perf_samples) and the aware stats cutoff.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area outcomes-agent-perf. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime

from _kit import fmt
from bossy.lib import outcomes

D = datetime.date(2026, 12, 5)


def test_perf_value_rollups():
    assert outcomes.perf_value('pct', [True, False, True, True]) == 75
    assert outcomes.perf_value('median', [3, 1, 2, 4]) == fmt.lower_median([1.0, 2.0, 3.0, 4.0]) == 2.0
    assert outcomes.perf_value('mean', [10, 20]) == 15.0
    assert outcomes.perf_value('ratio', [(3, 2), (1, 2)]) == 1.0
    assert outcomes.perf_value('count', [1, 1, 1], 3) == 1.0
    assert outcomes.perf_value('pct', []) is None and outcomes.perf_value('ratio', [(1, 0)]) is None


def test_perf_rollup_cells_and_arrow():
    sm = {('devy', 'first'): [(D, True), (D, False), (D - datetime.timedelta(days=8), False)]}
    r = outcomes.perf_rollup(sm, D)[('devy', 'first')]
    assert len(r['cells']) == 14 and r['cells'][-1] == {'day': '2026-12-05', 'v': 50, 'n': 2}
    assert r['cells'][0]['v'] is None and r['now'] == 50 and r['prev'] == 0 and r['arrow'] == 'up'
    assert outcomes.perf_rollup({('devy', 'first'): [(D, True)]}, D)[('devy', 'first')]['arrow'] == ''


def test_perf_samples_roles_and_owner_corrections():
    at = '2026-12-05T06:00:00Z'
    tasks = [{'at': at, 'qa': True, 'firstPass': True, 'back': False, 'rounds': 2, 'done': True, 'tokens': 900, 'hStart': 5.0},
             {'at': '2026-10-01T06:00:00Z', 'qa': True, 'firstPass': False, 'back': True, 'rounds': 1}]
    sig = [{'at': at, 'skill': 'kitty', 'kind': 'rule-violation', 'text': 'owner 2026-12-05: never X'},
           {'at': at, 'skill': 'kitty', 'kind': 'friction', 'text': 'owner said'}]
    sm = outcomes.perf_samples(tasks, sig, D)
    assert sm[('all agents', 'first')] == [(D, True)] and ('devy', 'first') not in sm
    assert sm[('all agents', 'cost')] == [(D, 900)] and sm[('kitty', 'owner')] == [(D, 1)]
    r = outcomes.perf_rollup({('kitty', 'owner'): [(D - datetime.timedelta(days=8), 1)]}, D)[('kitty', 'owner')]
    assert r['cells'][-1]['v'] == 0.0 and r['now'] == 0.0 and r['arrow'] == 'down'


def test_aware_makes_a_naive_time_aware_and_drops_min():
    """_aware turns a naive time aware; datetime.min and None become None."""
    assert outcomes._aware(datetime.datetime.min) is None and outcomes._aware(None) is None
    v = outcomes._aware(datetime.datetime(2026, 11, 26, 11, 1))
    assert v.tzinfo is not None and v > outcomes.MIN


def test_perf_day_rows_merged_into_per_day(monkeypatch, tmp_path):
    at = '2026-12-05T06:00:00Z'
    tasks = [{'at': at, 'qa': True, 'firstPass': True, 'back': False, 'rounds': 2, 'done': True, 'tokens': 900, 'hStart': 5.0}]
    dk = ['2026-12-04', '2026-12-05']
    now = datetime.datetime(2026, 12, 5, 12, 0, tzinfo=datetime.timezone.utc)
    monkeypatch.setattr(outcomes.paths, 'kit_path', lambda k: str(tmp_path / 'signals.jsonl'))   # no signals file
    grp = outcomes.perf_day_rows(tasks, dk, now=now)
    assert [r['n'] for r in grp['out']] == ['first-pass rate', 'fix rounds (median)']
    assert [r['n'] for r in grp['mr']] == ['start to promoted p50']
    assert [r['n'] for r in grp['usage']] == ['tokens per finished task']
    assert grp['kit'] == []
    # the 7 d column: over all tasks of the days, never the average of daily values (1 of 1 and 1 of 9: 20%, not 56%)
    two = [dict(tasks[0], at='2026-12-04T06:00:00Z')] + [dict(tasks[0], firstPass=not i, tokens=100, hStart=1.0) for i in range(9)]
    rows = {r['n']: r['t'] for g in outcomes.perf_day_rows(two, dk, now=now).values() for r in g}
    assert (rows['first-pass rate'], rows['start to promoted p50'], rows['tokens per finished task']) == ('20%', '1 h', '180')


def test_a_ci_task_waits_when_a_newer_run_cannot_be_read(monkeypatch):
    """N603: with the newest run unread, an older green run closed the task of a red pipeline job."""
    from bossy.lib import outcomes
    ci = {'jobName': 'build', 'job': '7', 'run': '1', 'branch': 'main', 'url': ''}
    ans = {'mr.get': lambda a: {'merge_commit_sha': 'fix'}, 'ci.runs': lambda a: [{'id': i, 'sha': f's{i}'} for i in ('1', '2', '3')],
           'repo.base': lambda a: {'id': 'fix'}, 'ci.jobs': lambda a: [{'id': '7', 'name': 'build', 'status': 'failed' if a['id'] == '3' else 'success'}]}
    lost = {}
    monkeypatch.setattr(outcomes.host, 'invoke',
                        lambda v, a=None, **k: None if v in lost and lost[v] in (a.get('b'), a.get('id'), '*') else ans[v](a))
    say = lambda **k: (lost.clear(), lost.update({x.replace('_', '.'): y for x, y in k.items()}), outcomes.ci_task_job(dict(ci, jobName='' if k.get('ci_jobs') == '1' else 'build'), ['g/web!5'])['state'])[2]   # noqa: E731
    assert say() == 'fail'
    assert [say(ci_jobs='3'), say(repo_base='s3'), say(ci_runs='*'), say(ci_jobs='1')] == ['wait'] * 4
    ans['ci.jobs'] = lambda a: [] if a['id'] == '3' else [{'id': '7', 'name': 'build', 'status': 'success'}]
    assert say() == 'pass'   # read, and the job is not in the newest run: the older one decides
