"""supervise_cards (bossy/lib/supervise_cards.py): the Runs map rollup, the Trends day pick, the no-record reason, the flag and
resource heat maps, other processes by kind. Usage: python -X utf8 kitlib/tests/kit_tests.py --area supervise-cards. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime

from bossy.lib import supervise_resources as sr
from bossy.lib import supervise_stats as ss   # supervise_stats.py: its page CSS is checked by ui-check, not here


def test_map_rollup():
    from bossy.lib.supervise_stats import map_rollup
    from bossy.lib.usage_context import NC
    cx = lambda pk: {'n': 1, 's0': 10, 'pk': pk, 'sum': pk, 'car': [0] * NC}
    rows = [{'m': [10] + [0] * 23, 'sp': {'tok': 100, 'cost': 1.0, 'min': 10, 'tm': [1, 0, 0, 0, 0, 9], 'cx': cx(500), 'hrs': {'h': [1, 2, 3, 4, 0, 0, 0, 0, 9]}}, 'wall': 12},
            {'m': [55, 5] + [0] * 22, 'sp': {'tok': 50, 'cost': 0.5, 'min': 60, 'tm': [2, 0, 0, 0, 0, 58], 'cx': cx(900), 'hrs': {'h': [1, 1, 1, 1, 0, 0, 0, 0]}}, 'wall': 60},
            {'m': [0] * 24, 'sp': None, 'wall': 5}]
    r = map_rollup(rows)
    assert r['m'][:3] == [65, 5, 0] and r['wall'] == 77   # "N more": each hour's minutes and the time added
    assert r['sp']['tok'] == 150 and r['sp']['cost'] == 1.5 and r['sp']['tm'] == [3, 0, 0, 0, 0, 67] and r['sp']['hrs'] == {'h': [2, 3, 4, 5, 0, 0, 0, 0, 9]}   # the 9th: tokens without a price
    assert r['sp']['cx']['pk'] == 900 and map_rollup([{'m': [], 'sp': None}])['sp'] is None   # the highest context peak; nothing recorded: None
    assert r['c'][:3] == [2, 1, 0] and map_rollup([r, rows[0]])['c'][:2] == [3, 1]  # rows active per hour: a summing row brings its own count
    a, b = dict(cx(100), s0=9000), dict(cx(100), s0=1000, agents=3)
    sp = map_rollup([{'m': [], 'sp': {'tm': [1] * 6, 'cx': a}}, {'m': [], 'sp': {'tm': [1] * 6, 'tmN': 3, 'tmAll': 3, 'cx': b}}])['sp']
    assert (sp['tmN'], sp['tmAll'], sp['cx']['s0']) == (4, 4, 3000)   # a part that sums 3 agents counts as 3: agents and start size alike


def test_day_pick():
    from bossy.lib.supervise_stats import day_pick
    dk = ['2026-12-05', '2026-12-06']
    rows = [{'mk': 'mrs-day-a', 'vs': [1.0, None], 'so': None}, {'mk': 'mrs-day-b', 'vs': [2.0, 3.0], 'so': None}, {'mk': 'br-day', 'vs': [5.0, 4.0], 'so': None}]
    (l1, v1, _, t1), (_, v2, _, t2) = day_pick([{'l': 'MRs', 'mk': ['mrs-day-']}, {'l': 'x', 'd': ['2026-12-06'], 'v': [7.0]}], rows, dk)
    assert (l1, v1, t1, v2, t2) == ('MRs', [3.0, 3.0], '6', [None, 7.0], '7')   # prefix rows summed per day, 7 d = the sum; explicit values aligned by date
    assert day_pick([{'l': 'b', 'mk': ['br-day'], 'agg': 'peak'}, {'l': 'x', 'mk': ['br-day']}], rows, dk)[0][3] == '5' and day_pick([{'l': 'a', 'mk': ['none']}, {}], rows, dk) is None


def test_no_record_reason(kit_env):
    from bossy.lib.supervise_stats import no_record
    row = lambda **k: no_record(dict({'n': 'kitty-x', 'bs': 'kitty-x-1a2b'}, **k), '2026-12-04T09:30:00')
    assert "from tool 'nosuchtool', which has no transcript reader" in row(tool='nosuchtool')   # another tool: its tokens can never be read
    assert 'no transcript was matched' in row(tool='') and 'board session kitty-x-1a2b' in row(tool='')   # a default-tool row: not matched
    assert 'transcript agent-a1.jsonl is not in the usage pass of 12-04 09:30' in row(tf='C:\\p\\subagents\\agent-a1.jsonl')   # found, not read yet
    assert all('time: board joined -> last beat' in row(**k) for k in ({'tool': 'nosuchtool'}, {}, {'tf': 'a.jsonl'})) and 'this sweep' in row(live=True)   # the time's source
    from bossy.lib import supervise_resources as sr
    j = {'at': '2026-12-04T09:30:00', 'next': '', 'flags': [], 'agents': [], 'sessions': [], 'shells': [], 'stats': {}, 'boardLive': [
        {'agent': 'kitty-x', 'type': 'kitty', 'run': 'r9', 'joined': '2026-12-04T09:00:00', 'beat': '2026-12-04T09:29:00', 'tool': 'nosuchtool', 'session': 'kitty-x-1a2b'}]}
    s = sr.format_supervise_html(j, parts=True, only=('runs',))['secs']['runs']
    assert s.count('tool &#39;nosuchtool&#39;, which has no transcript reader') >= 2 and '1 runs running' in s   # on the agent's cell and its run's


def test_page_renderers_smoke(kit_env):
    now = datetime.datetime.now().replace(microsecond=0)
    h = sr.page_helpers({'at': now.isoformat(), 'next': '15 min'})
    assert 'id=sec-flagmap' in ss.flag_heat(h, [{'h': now.strftime('%Y%m%d%H'), 'f': [{'l': 'ACT', 'k': 'DISK', 'y': 'd', 't': 'DISK D: low'}]}])
    cpu = {'samples': [{'at': (now - datetime.timedelta(minutes=30)).isoformat(), 's': 300, 'all': 40, 'g': {'a · api': 10}, 'm': {'a · api': 1}}]}
    assert 'id=sec-res24' in ss.res_heat(h, cpu, [{'name': 'a · api', 'gb': 1, 'by': 'devy-1'}], [], 16, 8)
    assert "title='it&#39;s'" in __import__('bossy.lib.usage', fromlist=['legend']).legend('k', "it's")   # WebUtility.HtmlEncode, not &#x27;
    assert ss.label_case('<span class=gn>agents failed</span>') == '<span class=gn>Agents failed</span>'


def test_other_processes_rows_by_kind(kit_env):
    now = datetime.datetime.now().replace(microsecond=0)
    h = sr.page_helpers({'at': now.isoformat(), 'next': '15 min'})
    top = [{'n': 'MsMpEng.exe', 'p': 30}, {'n': 'chrome.exe', 'p': 12}] + [{'n': f'tool{i}.exe', 'p': 20 - i} for i in range(7)]
    cpu = {'samples': [{'at': (now - datetime.timedelta(minutes=30)).isoformat(), 's': 300, 'all': 90, 'g': {}, 'm': {}, 'top': top}]}
    out = ss.res_heat(h, cpu, [], [], 16, 8)
    assert [ss.proc_kind(x) for x in ('MsMpEng.exe', 'chrome', 'Code.exe', 'tool1.exe')] == ['op-av', 'op-br', 'op-ide', 'op-oth']
    assert "data-g='rg-op'" in out and '<small>Antivirus / OS</small>' in out and '<small>Browsers</small>' in out and 'tool4.exe' in out and 'tool5.exe' not in out
    assert 'Other &#183; 2 more &#183; by CPU' in out and 'Top other processes' not in out   # tool5 + tool6 summed into one row
    kind = lambda n, done, wait: {'name': n, 'done': done, 'min': 1, 'failed': 0, 'waitAvg': wait, 'waitMax': 9.0, 'hours': [[0, 0.0, 0.0]] * 24}   # noqa: E731
    out = ss.res_heat(h, {}, [{'name': 'web build', 'gb': 1.0}], [], 16, 8, gate={'h0': now.isoformat(), 'rows': [kind('web build', 9, 1.0), kind('web test', 1, 6.0)]})
    assert '>1.5<' in out and '>3.5<' not in out   # the group's average wait counts each build, not each kind
