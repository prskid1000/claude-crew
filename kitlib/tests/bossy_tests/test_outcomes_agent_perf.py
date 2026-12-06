"""Agent performance rollups (bossy/lib/outcomes.py perf_value / perf_rollup / perf_samples) and the stats cutoff that left the
Trends KPIs at n 0 (a naive supervise_stats cutoff vs aware rows).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area outcomes-agent-perf. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime

from bossy.lib import outcomes

D = datetime.date(2026, 12, 5)


def test_perf_value_rollups():
    assert outcomes.perf_value('pct', [True, False, True, True]) == 75
    assert outcomes.perf_value('median', [3, 1, 2, 4]) == outcomes._lower_median([1.0, 2.0, 3.0, 4.0])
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
    tasks = [{'at': at, 'qa': True, 'firstPass': True, 'back': False, 'rounds': 2, 'done': True, 'spend': 900, 'hStart': 5.0},
             {'at': '2026-10-01T06:00:00Z', 'qa': True, 'firstPass': False, 'back': True, 'rounds': 1}]
    sig = [{'at': at, 'skill': 'kitty', 'kind': 'rule-violation', 'text': 'owner 2026-12-05: never X'},
           {'at': at, 'skill': 'kitty', 'kind': 'friction', 'text': 'owner said'}]
    sm = outcomes.perf_samples(tasks, sig, D)
    assert sm[('all agents', 'first')] == [(D, True)] and ('devy', 'first') not in sm
    assert sm[('all agents', 'cost')] == [(D, 900)] and sm[('kitty', 'owner')] == [(D, 1)]
    r = outcomes.perf_rollup({('kitty', 'owner'): [(D - datetime.timedelta(days=8), 1)]}, D)[('kitty', 'owner')]
    assert r['cells'][-1]['v'] == 0.0 and r['now'] == 0.0 and r['arrow'] == 'down'


def test_naive_stats_cutoff_is_aware():
    assert outcomes._aware(datetime.datetime.min) is None and outcomes._aware(None) is None
    v = outcomes._aware(datetime.datetime(2026, 11, 26, 11, 1))
    assert v.tzinfo is not None and v > outcomes.MIN


def test_format_agent_perf_heatmap():
    import types
    ro = outcomes.perf_rollup({('all agents', 'first'): [(D, True), (D - datetime.timedelta(days=1), False)],
                               ('kitty', 'owner'): [(D, 1), (D, 1)]}, D)
    h = types.SimpleNamespace(e=lambda x: str(x or ''))
    out = outcomes.format_agent_perf_html({'roles': ['kitty', 'all agents'], 'rollup': ro, 'days': 14}, h)
    assert "data-mk=agent-perf" in out and "style='--a:" in out and '.hm.dy i.g{' in out and '.hm.dy i.b{' in out and 'nw' in out


def test_perf_day_rows_merged_into_per_day():
    import pathlib
    at = '2026-12-05T06:00:00Z'
    tasks = [{'at': at, 'qa': True, 'firstPass': True, 'back': False, 'rounds': 2, 'done': True, 'spend': 900, 'hStart': 5.0}]
    dk = ['2026-12-04', '2026-12-05']
    now = datetime.datetime(2026, 12, 5, 12, 0, tzinfo=datetime.timezone.utc)
    orig_kp = outcomes.paths.kit_path
    outcomes.paths.kit_path = lambda k: str(pathlib.Path('/nonexistent/signals.jsonl'))
    try:
        grp = outcomes.perf_day_rows(tasks, dk, now=now)
    finally:
        outcomes.paths.kit_path = orig_kp
    assert [r['n'] for r in grp['out']] == ['first-pass rate', 'fix rounds (median)']
    assert [r['n'] for r in grp['mr']] == ['start to promoted p50']
    assert [r['n'] for r in grp['usage']] == ['tokens per finished task']
    assert grp['kit'] == []
