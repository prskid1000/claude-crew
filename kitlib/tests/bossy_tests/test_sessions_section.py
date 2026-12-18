"""Dashboard sessions in the Runs map (owner 2026-12-05: the Sessions section merged into Runs): the supervising session's live
state over the map; a session row's total = its own turns + its runs + its agents, each once (map_rollup); command labels; each fact
once (dash_live.section_dupes); the coordinator's hours ride Trends.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area sessions-section. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest

SESS = [{'session': 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee', 'name': 'codebase-s1', 'holderPid': 100, 'coordinating': True, 'me': True,
         'started': '2026-12-04T09:00:00Z', 'beat': '2026-12-04T09:20:00Z', 'ram': 1.5},
        {'session': '', 'name': 'unregistered', 'holderPid': 200, 'coordinating': False, 'me': False, 'cwd': 'D:/w', 'ram': 0.5}]


def _runs(sess):
    from bossy.lib import supervise_resources as sr
    j = {'at': '2026-12-04T09:30:00', 'next': 'NEXT 5 min', 'flags': [], 'agents': [], 'sessions': sess, 'shells': [], 'stats': {}}
    return sr.format_supervise_html(j, parts=True, only=('runs',))['secs']['runs']


def test_supervising_pick(kit_env):
    s = _runs(SESS)
    assert 'supervising: <b>codebase-s1</b>' in s and 'RAM 1.5 GB' in s and "class='sup-bar coord'" in s   # the live line sits over the Runs map
    sess = [dict(SESS[0], me=False), dict(SESS[1], name='later', coordinating=True, beat='2026-12-04T09:25:00Z')]
    assert 'supervising: <b>later 200</b>' in _runs(sess)   # no own session: the coordinating one that beat last
    inter = _runs([dict(SESS[0], coordinating=False)])
    assert 'class=\'sup-bar\'' in inter and "class='chip s-fin'>Interactive</span>" in inter


def test_stale_usage_callout(kit_env):
    from bossy.lib import supervise_resources as sr
    j = {'at': '2026-12-06T16:00:00', 'next': 'NEXT 5 min', 'flags': [], 'agents': [], 'sessions': SESS, 'shells': [],
         'stats': {'usage': {'at': '2026-12-06T10:39:00', 'runs': [{'run': 'r1', 'id': 'wf1', 'label': 'x', 'kind': 'build',
                                                                      'started': '2026-12-06T10:00:00', 'status': 'ended', 'at': '2026-12-06T10:20:00', 'tok': 100, 'cost': 0.1, 'wall': 5, 'steps': []}]}}}
    s = sr.format_supervise_html(j, parts=True, only=('runs',))['secs']['runs']
    assert 'class=u-note' in s and 'Stale usage' in s and '12-06 10:39' in s and 'bossy.py budget -Usage' in s


def test_perf_and_settings_sections(kit_env):
    """Settings: a changed group's tile holds its own 7-day table; badge, pill, table and marked rows count the same values."""
    import datetime as dt
    import re
    from _kit import log
    from bossy import kitbag_serve as ks
    from bossy.lib import dash_live as dl, supervise_resources as sr, supervise_stats as ss
    now = dt.datetime(2026, 12, 6, 16, 0)
    chg = lambda key, ctx, old, new, d=6: log.write_log('params-changes', 'change', {'key': key, 'ctx': ctx, 'from': old, 'to': new, 'why': 'p90 up', 'at': f'2026-12-{d:02}T10:00:00Z'})
    chg('supervise.stuckMinutes', 'machine', 30, 20, 4)
    chg('supervise.stuckMinutes', 'kit', 20, 40)   # a layer is no scope: one value, one row
    chg('gate.needGB.web', 'user', 6, 9)   # a learned scope set by hand: its param row, once
    chg('steps.custom', 'user', {'token': 'abc123'}, {'token': 'def456', 'n': 1})
    chg('steps.dev.precheck.SECRET', 'user', 'block', 'warn')   # a mode, not a secret
    chg('pool.size', 'repo web', 3, 4)
    for i in range(18):
        chg('gate.needGB', f'b{i:02}', 71234.5, 80927.34)
    chg('gate.keepFreeGB', '_', 8, None)
    days = ss.param_days(now)
    by = {(r['key'], r['ctx']): r for r in days}
    two = by[('supervise.stuckMinutes', '')]
    assert len(days) == 24 and two['n'] == 2 and [x['t'] for x in two['days'] if x] == [20, 40], days
    assert sum(1 for r in days if r['key'].startswith('gate.') and r['days']) == 16 and 'abc123' not in str(days) and 'def456' not in str(days)   # a group's latest 16 carry their days; all are listed
    assert tuple(ks.SECTIONS) == ('head', 'flags', 'runs', 'machine', 'trends', 'settings')
    j = {'at': '2026-12-06T16:00:00', 'next': 'NEXT 5 min', 'flags': [], 'agents': [], 'sessions': SESS, 'shells': [],
         'stats': {'params': [
             {'key': 'supervise.stuckMinutes', 'ctx': '_', 'value': 40, 'default': 30, 'source': 'config · kit.local.json', 'changed': '2026-12-06T10:00:00Z'},
             {'key': 'gate.needGB', 'ctx': 'b00', 'value': 80927.34, 'default': 6, 'source': 'live', 'changed': '2026-12-06T10:00:00Z', 'why': 'p90 up'},
             {'key': 'gate.needGB', 'ctx': 'web', 'value': 9, 'default': 6, 'source': 'pinned'},
             {'key': 'custom.shadowKey', 'ctx': 'agent', 'value': 5, 'default': 5, 'source': 'shadow', 'learned': 'cand', 'changed': '2026-12-06T10:00:00Z'},
         ], 'paramDays': days, 'setx': {'rows': [{'k': 'gate.needGB', 'v': {'web': 9}, 'd': {}, 'n': 1, 'bh': 1, 's': ['learned']}, {'k': 'gate.needGB.web', 'p': 'gate.needGB', 'e': 'web', 'v': 9, 's': []},
                                                 {'k': 'supervise.stuckMinutes', 'v': 40, 'd': 30}, {'k': 'steps.custom', 'v': {}, 'd': {}}, {'k': 'misc.flag', 'v': True, 's': ['week']}]}}}
    pt = sr.format_supervise_html(j, parts=True)
    assert pt['names'] == list(ks.SECTIONS) and 'id=sec-trends' in pt['secs']['trends'] and 'Performance' in pt['secs']['trends']
    assert dl.section_dupes(pt['secs']) == [] and 'id=setxk' not in sr.format_supervise_html(j, parts=True, only=('runs',))['secs']['runs']
    s = pt['secs']['settings']
    tips = dict(re.findall(r'<template id=tt-([\w-]+)>(.*?)</template>', s, re.S))
    assert set(tips) - {'7'} == {'gate', 'pool', 'steps', 'supervise'} == set(re.findall(r'data-tip=#tt-([\w-]+)', s)), set(tips)   # no change (a shadow proposal too): no table
    gate = tips['gate']
    assert '<b>Gate</b><span>20 values changed in 7 days' in gate and gate.count('<tr><td>') == 16 and '>+4 more<' in gate
    assert '>20 changed<' in s and '>1 changed<' in s and '24 values of 6 keys changed in 7 days' in s
    marked, week = re.findall(r"<tr class='f c7[^>]*>", s), [x for x in re.findall(r"<tr class='f[^>]*>", s) if 's:week' in x]
    assert len(marked) == 24 and marked == week and re.search(r"data-sf='s:week'.*?<small>(\d+)", s).group(1) == '3'   # the filter keeps the marked rows; its chip counts the known keys
    assert sum("data-k='gate.needGB.web'" in x for x in marked) == 1 and 'def456' not in s and 'block→\u200bwarn' in tips['steps']
    assert re.search(r"data-k='pool.size'.*?</i>(\w+)", s).group(1) == 'Local'   # a repo scope is set by a person
    assert '71k→\u200b81k' in gate and 'data-d=up' in gate and 'keepFreeGB' in s and '8 → default' in s
    assert 'data-d=dn>30→\u200b20' in tips['supervise'] and 'data-d=up>20→\u200b40' in tips['supervise'] and 'p90 up' in s


def test_settings_board_and_merged_folds(kit_env):
    """Owner 2026-12-10: a hidden key shows only once a person changed it or it needs a word; a group left empty gets no tile;
    a section of one sub fold unwraps it, adjacent sub folds become one body with subheads."""
    from bossy.lib import supervise_resources as sr
    assert [sr.board_shown(r) for r in ({}, {'bh': 1}, {'bh': 1, 'c': 'b'}, {'bh': 1, 's': ['changed']}, {'bh': 1, 's': ['learned']})] == [True, False, True, True, False]
    rows = [{'k': 'audit.a', 'v': 1, 'bh': 1}, {'k': 'audit.b', 'v': 2, 'bh': 1}, {'k': 'pool.size', 'v': 3, 'bh': 1, 's': ['changed']}, {'k': 'misc.flag', 'v': True}]
    j = {'at': '2026-12-06T16:00:00', 'next': '', 'flags': [], 'agents': [], 'sessions': [], 'shells': [], 'stats': {'params': [], 'setx': {'rows': rows}}}
    body, _, _, n_keys = sr._settings_html(sr.page_helpers(j), j['stats'])
    assert n_keys == 2 and 'id=tg-pool' in body and 'id=tg-misc' in body and 'id=tg-audit' not in body
    fold = lambda i, body: f"<details class='sec sub' id=sec-{i}><summary><h3>{i}</h3><span class=cnt>(2)</span></summary><div class=bd>{body}</div></details>"
    assert sr.merge_folds(fold('a', '<p>x</p>')) == ('<p>x</p>', '<span class=cnt>(2)</span>')
    merged, tail = sr.merge_folds(fold('a', '<p>x</p>') + '\n' + fold('b', '<details><summary>in</summary>y</details>'))
    assert tail == '' and merged.count('class=mfh') == 2 and '<details><summary>in</summary>y</details>' in merged
    assert sr.merge_folds('<p>lead</p>' + fold('a', 'x')) == ('<p>lead</p>' + fold('a', 'x'), '')   # other content beside: kept as is


def test_machine_group_rollups_and_single_other_procs(kit_env):
    from bossy.lib import supervise_resources as sr, supervise_stats as ss
    assert ss.agent_cli({'Name': 'claude.exe.old.12345.67'})
    soft = float(ss.param('writes.softGBPerHour'))
    hard = float(ss.param('writes.hardGBPerHour'))
    j = {'at': '2026-12-06T16:00:00Z', 'next': 'NEXT 5 min', 'flags': [], 'agents': [], 'sessions': SESS, 'shells': [],
         'resources': [{'name': 'build web-ui', 'gb': 2.5, 'by': 'web-ui'}, {'name': 'slot 1', 'gb': 1.0, 'by': 'worker'}],
         'stats': {'cpu': {'samples': [{'at': '2026-12-06T15:55:00Z', 's': 60, 'all': 25.0, 'o': 10.0,
                                        'g': {'build web-ui': 5.0, 'slot 1': 2.0}, 'm': {'build web-ui': 2.5},
                                        'top': [{'n': 'MsMpEng', 'p': 4.0}, {'n': 'chrome', 'p': 3.0}]}]},
                   'writes': {'rows': [{'n': 'build web-ui', 'a': '', 'c': '', 'h': [hard + 1.0] * 24, 'now': hard + 1.0, 'peak': hard + 1.0, 'avg': hard + 1.0, 'day': hard + 1.0, 'd7': hard + 1.0},
                                       {'n': 'slot 1', 'a': '', 'c': '', 'h': [soft + 0.1] * 24, 'now': soft + 0.1, 'peak': soft + 0.1, 'avg': soft + 0.1, 'day': soft + 0.1, 'd7': soft + 0.1}]},
                   'gate': {'h0': '2026-12-05T17:00:00', 'rows': [{'name': 'web build', 'done': 2, 'min': 5, 'failed': 0, 'waitAvg': 0.5, 'waitMax': 1.0, 'hours': [[1, 2.0, 0.5]] * 24}]}}}
    mh = sr.format_supervise_html(j, parts=True, only=('machine',))['secs']['machine']
    assert "data-g='rg-op'" in mh and "data-g='rg-op-av'" not in mh and 'rgh dup' in mh and 'hot' in mh and 'warn' in mh
    # Group header rows carry aggregated heatmap spans right on .rgh
    for g in ('rg-build', 'rg-slot', 'rg-op'):
        seg = mh.split(f"data-g='{g}'")[1].split('</div>')[0]
        assert "<span data-mv=c class='gs hm sp'" in seg
    # Whole machine comes first, no separate Other processes inside rg-machine
    mach_seg = mh.split("data-g='rg-machine'")[1].split("data-g='rg-")[0]
    assert mach_seg.index('Whole machine') < mach_seg.index('kit-owned') and 'Other processes' not in mach_seg


def test_session_join(kit_env):
    from bossy.lib import supervise_resources as sr
    ses = lambda i, t, f: {'id': i * 8, 'kind': 'coordinator', 'title': t, 'first': f'2026-12-04T{f}', 'last': '2026-12-04T09:29:00', 'hours': {'2026-12-04 09': 4},
                           'hourTok': {'2026-12-04 09': [1, 2, 3, 4]}}
    hx = {'sessions': [ses('a', 'TA', '09:25:10'), ses('b', 'TB', '09:26:05'), dict(ses('l', 'TL', '09:25:01'), last='2026-12-04T09:25:30')], 'agents': []}
    live = [{'session': 'a' * 8, 'name': 'sa', 'started': '2026-12-04T09:25:00'}, {'session': 'b' * 8, 'name': 'sb', 'started': '2026-12-04T09:26:00'}]
    j = {'at': '2026-12-04T09:30:00', 'next': '', 'flags': [], 'agents': [], 'sessions': live, 'shells': [], 'stats': {}, 'sessionHistory': hx}
    s = sr.format_supervise_html(j, parts=True, only=('runs',))['secs']['runs']
    ra, rb = s.split("data-g='rr-sess-aaaaaaaa'")[1].split("data-g='rr-sess-")[0], s.split("data-g='rr-sess-bbbbbbbb'")[1].split("data-g='rr-sess-")[0]
    assert 'TA' in ra and 'TL' in ra and 'TB' in rb and 'TA' not in rb and 'rr-sess-llllllll' not in s   # no swap; the launch joins the nearest start


def test_map_rollup():
    from bossy.lib.supervise_stats import map_rollup
    cx = lambda pk: {'n': 1, 's0': 10, 'pk': pk, 'sum': pk}
    rows = [{'m': [10] + [0] * 23, 'sp': {'tok': 100, 'cost': 1.0, 'min': 10, 'tm': [1, 0, 0, 0, 0, 9], 'cx': cx(500), 'hrs': {'h': [1, 2, 3, 4, 0, 0, 0, 0]}}, 'wall': 12},
            {'m': [55, 5] + [0] * 22, 'sp': {'tok': 50, 'cost': 0.5, 'min': 60, 'tm': [2, 0, 0, 0, 0, 58], 'cx': cx(900), 'hrs': {'h': [1, 1, 1, 1, 0, 0, 0, 0]}}, 'wall': 60},
            {'m': [0] * 24, 'sp': None, 'wall': 5}]
    r = map_rollup(rows)
    assert r['m'][:3] == [65, 5, 0] and r['wall'] == 77   # "N more": each hour's minutes and the time added
    assert r['sp']['tok'] == 150 and r['sp']['cost'] == 1.5 and r['sp']['tm'] == [3, 0, 0, 0, 0, 67] and r['sp']['hrs'] == {'h': [2, 3, 4, 5, 0, 0, 0, 0]}
    assert r['sp']['cx']['pk'] == 900 and map_rollup([{'m': [], 'sp': None}])['sp'] is None   # the highest context peak; nothing recorded: None
    assert r['c'][:3] == [2, 1, 0] and map_rollup([r, rows[0]])['c'][:2] == [3, 1]  # rows active per hour: a summing row brings its own count


def test_day_parts_split(kit_env):
    from bossy.lib import supervise_resources as sr
    st = lambda at: {'label': 'build:devy', 'type': 'build', 'role': 'devy', 'result': 'pass', 'at': at, 'min': 60, 'tok': 500, 'cost': 1.0}
    run = {'id': 'wf_x', 'run': 'r1', 'kind': 'build', 'status': 'done', 'started': '2026-12-04T21:00:00', 'at': '2026-12-05T02:00:00', 'tok': 1000, 'cost': 2.0, 'wall': 300,
           'steps': [st('2026-12-04T22:00:00'), st('2026-12-05T02:00:00')]}
    j = {'at': '2026-12-06T12:30:00', 'next': '', 'flags': [], 'agents': [], 'sessions': [], 'shells': [], 'stats': {'usage': {'runs': [run]}}}
    s = sr.format_supervise_html(j, parts=True, only=('runs',))['secs']['runs']
    d4, d5 = s.split("data-g='rd-2026-12-04'")[1].split("data-g='rd-")[0], s.split("data-g='rd-2026-12-05'")[1].split("data-g='rd-")[0]
    assert '>60 min<' in d4 and '>4 h<' in d5 and '>5 h<' not in d5 and 'Build · 1 runs' in s   # time 300 = 60 + 240; one run in the kind chip
    from bossy.lib.usage import run_launches
    f = lambda i, at, lk, rs=False: {'run': 'testy-rm', 'id': i, 'started': at, '_lk': lk, '_rs': rs}
    g = run_launches([f('wf_new', '2026-12-18T10:07', ['self-b']), f('wf_old', '2026-12-14T15:48', ['self-a']), f('wf_res', '2026-12-15T21:04', ['self-a']),
                      f('wf_brief', '2026-12-16T02:00', [], True)])
    assert [[r['id'] for r in x] for x in g] == [['wf_old', 'wf_res', 'wf_brief'], ['wf_new']]   # a reused name: one row per launch; its resumes join it
    assert all('_lk' not in r and '_rs' not in r for x in g for r in x)


def test_day_pick():
    from bossy.lib.supervise_stats import day_pick
    dk = ['2026-12-05', '2026-12-06']
    rows = [{'mk': 'mrs-day-a', 'vs': [1.0, None], 'so': None}, {'mk': 'mrs-day-b', 'vs': [2.0, 3.0], 'so': None}, {'mk': 'br-day', 'vs': [5.0, 4.0], 'so': None}]
    (l1, v1, _, t1), (_, v2, _, t2) = day_pick([{'l': 'MRs', 'mk': ['mrs-day-']}, {'l': 'x', 'd': ['2026-12-06'], 'v': [7.0]}], rows, dk)
    assert (l1, v1, t1, v2, t2) == ('MRs', [3.0, 3.0], '6', [None, 7.0], '7')   # prefix rows summed per day, 7 d = the sum; explicit values aligned by date
    assert day_pick([{'l': 'b', 'mk': ['br-day'], 'agg': 'peak'}, {'l': 'x', 'mk': ['br-day']}], rows, dk)[0][3] == '5' and day_pick([{'l': 'a', 'mk': ['none']}, {}], rows, dk) is None


def test_session_rollup(kit_env):
    from bossy.lib import supervise_resources as sr
    p, h9 = 'D:/p/' + 'a' * 8 + '/subagents/', '2026-12-04 09'
    ag = lambda i, wf, role, desc, m, t: {'id': i, 'parent': 'a' * 8, 'wf': wf, 'tf': f"{p}{'workflows/' + wf + '/' if wf else ''}agent-{i}.jsonl", 'role': role, 'desc': desc,
                                          'done': True, 'hours': {h9: m}, 'hourTok': {h9: t}, 'shells': {h9: {f'kit|{i}.py run': [2, 10, 20, 3]}}}
    hx = {'sessions': [{'id': 'a' * 8, 'kind': 'coordinator', 'title': 'TA', 'first': '2026-12-04T09:00:00', 'last': '2026-12-04T09:29:00', 'hours': {h9: 20},
                        'hourTok': {h9: [100, 200, 0, 0]}}],
          'agents': [ag('x1', 'wf_1', 'devy', 'build:area-one', 5, [0, 0, 0, 0]), ag('x2', 'wf_1', 'revy', 'review:area-two', 5, [0, 0, 0, 0]),
                     ag('x3', '', 'kitty', 'kitty fix', 10, [10, 40, 0, 0])]}
    st = lambda lb, role, tok, at: {'label': lb, 'role': role, 'tok': tok, 'cost': tok / 1000, 'min': 5, 'at': at, 'result': 'pass'}
    run = {'run': 'r1', 'id': 'wf_1', 'label': 'build things', 'kind': 'build', 'started': '2026-12-04T09:05:00', 'status': 'ended', 'at': '2026-12-04T09:25:00', 'tok': 1000,
           'cost': 1.0, 'wall': 20, 'steps': [st('build:area-one', 'devy', 600, '2026-12-04T09:15:00'), st('review:area-two', 'revy', 400, '2026-12-04T09:25:00')]}
    old = dict(run, run='r2', id='wf_2', tok=0, cost=0, steps=[])   # no agent transcript left: its session from its folder (wfSess)
    hx['wfSess'] = {'wf_2': 'a' * 8}
    j = {'at': '2026-12-04T09:30:00', 'next': '', 'flags': [], 'agents': [], 'sessions': [{'session': 'a' * 8, 'name': 'sa', 'started': '2026-12-04T09:00:00'}], 'shells': [],
         'stats': {'usage': {'runs': [run, old], 'at': '2026-12-04T09:30:00'}}, 'sessionHistory': hx}
    s = sr.format_supervise_html(j, parts=True, only=('runs',))['secs']['runs']
    row = lambda g: s.split(f"data-g='{g}'")[1].split('</div>')[0]
    assert 'total 1.4k tokens' in row('rr-sess-aaaaaaaa')   # 300 own + 1,000 run + 50 agent, each once
    assert '2 runs' in row('rs-2026-12-04-aaaaaaaa-wf') and "-none'" not in s and '2 agents' in row('rr-wf_1-ag') and '1 agents' in row('rs-2026-12-04-aaaaaaaa-ag')
    assert 'x1.py run' in s.split("data-g='rr-wf_1-a0'")[1].split("data-g='rr-wf_1-a1'")[0]   # a command under its own agent, never a run-level Shells sum
    assert "data-g='rr-wf_1-sh'" not in s and 'x3.py run' in s.split("data-g='rs-2026-12-04-aaaaaaaa-ag'")[1]
    import re
    cnt = lambda g: re.findall(r'agent-min &#183; (\d+) runs \+ agents', row(g))   # a summing row's hour tip: its rows' minutes, the rows active
    assert cnt('rr-wf_1-ag') == ['2'] and cnt('rr-sess-aaaaaaaa') == ['4'] and 'agent-min' not in row('rr-wf_1-a0')


def test_caller_sessions():
    from bossy.lib.sessions import caller_sessions
    u = '5bdd82c4-35e0-4200-94e1-78b72fe9bd3b'
    row = lambda s, j, **k: dict({'session': s, 'joined': f'2026-12-08T09:{j}:00Z', 'holderPid': 1, 'holderStart': 't'}, **k)
    got = caller_sessions([row('a', 10, callerSession='S1'), row('b', 20, transcript=f'C:/p/D--x/{u}/subagents/agent-1.jsonl'),
                           row('c', 21), row('d', 22, holderPid=2), row('e', 11, holderStart='t2'), row('f', 15),
                           row('g', 30, holderPid=3, callerSession='X', transcript=f'C:/p/D--x/{u}.jsonl'), dict(row('h', 31, holderPid=3), joined='2026-12-15T09:31:00Z')])
    assert got == {'a': 'S1', 'b': u, 'c': u, 'g': u}   # stamped; transcript folder first; a cut join line: its holder's peer within 30 min
    # no peer, a /resume between two peers (f: S1 before, u after), a peer 7 days before: none


def test_board_agent_ambiguous_transcript(kit_env, tmp_path):
    from bossy.lib import session_history as sh
    used = '{"type":"assistant","timestamp":"2026-12-04T09:00:05Z","message":{"id":"msg_1","model":"m","usage":{"input_tokens":2,"output_tokens":5}}}\n'
    for n, body in (('h', '{"type":"user","isMeta":true,"turnOrigin":"scheduled","timestamp":"2026-12-04T09:00:00Z","message":{"content":"Run x"}}\n' + used),
                    ('o', '{"type":"user","timestamp":"2026-12-04T09:00:00Z","message":{"content":"fix it"}}\n{"type":"user","isMeta":true,"turnOrigin":"scheduled","timestamp":"2026-12-04T09:01:00Z","message":{"content":"Run x"}}\n')):
        (tmp_path / f'{n * 8}.jsonl').write_text(body, encoding='utf-8')
    kinds = {s['id']: s['kind'] for s in sh.history(dirs=[str(tmp_path)], cache_file=str(tmp_path / 'c.json'))['sessions']}
    assert kinds.get('h' * 8) == 'heartbeat' and kinds.get('o' * 8) != 'heartbeat'   # only a session with no owner prompt
    s = _board_page(kit_env, extra_agent=True)
    assert '>No usage record<' in s   # two same-role agents alive at the join: no transcript guessed


def _board_page(kit_env, extra_agent=False):   # a board run whose join stamped the coordinator 'a', a heartbeat 'h' before its /resume
    import json
    from _kit import paths
    from bossy.lib import supervise_resources as sr
    b = {'agent': 'devy-x', 'type': 'devy', 'session': 'devy-x-1', 'run': 'r9', 'joined': '2026-12-04T09:00:00', 'beat': '2026-12-04T09:10:00', 'callerSession': 'a' * 8}
    with open(paths.kit_path('board', create=True) + '/devy-x-1.json', 'w', encoding='utf-8') as fh:
        json.dump(b, fh)
    h9 = '2026-12-04 09'
    ses = lambda i, k, f0, l0, **x: dict({'id': i * 8, 'kind': k, 'title': 'T' + i, 'first': f'2026-12-04T{f0}', 'last': f'2026-12-04T{l0}', 'hours': {h9: 1}, 'hourTok': {h9: [1, 2, 0, 0]}}, **x)
    ag = lambda i: {'id': i, 'parent': 'a' * 8, 'wf': '', 'tf': f'D:/p/aaaaaaaa/subagents/agent-{i}.jsonl', 'role': 'devy', 'desc': 'fix', 'done': True,
                    'first': '2026-12-04T08:59:30', 'last': '2026-12-04T09:10:00', 'hours': {h9: 10}, 'hourTok': {h9: [5, 6, 0, 0]}}
    hx = {'sessions': [ses('a', 'coordinator', '08:00:00', '09:29:00', segs=[['2026-12-04T08:00:00', '2026-12-04T08:30:00', 1800], ['2026-12-04T09:03:00', '2026-12-04T09:29:00', 1560]]),
                       ses('h', 'heartbeat', '09:02:00', '09:02:30')], 'agents': [ag('g1')] + ([ag('g2')] if extra_agent else [])}
    j = {'at': '2026-12-04T09:30:00', 'next': '', 'flags': [], 'agents': [], 'sessions': [], 'shells': [], 'stats': {}, 'sessionHistory': hx, 'boardLive': [b]}
    return sr.format_supervise_html(j, parts=True, only=('runs',))['secs']['runs']


def test_board_run_session_and_heartbeat(kit_env, tmp_path):
    from bossy.lib import session_history as sh
    f = tmp_path / 'x.jsonl'
    f.write_text('{"type":"user","isMeta":true,"turnOrigin":"scheduled"}\n', encoding='utf-8')
    assert sh.scheduled(str(f)) and not sh.scheduled(str(tmp_path / 'none.jsonl'))
    s = _board_page(kit_env)
    assert "-none'" not in s and '>No usage record<' not in s   # the board run joins the session that spawned it, its agent's transcript by role + join time
    assert 'rr-sess-hhhhhhhh' not in s and 'aaaaaaaa · Ta' in s   # the heartbeat folds into the session /resume opened next; an ended session: id + first prompt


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


def test_cmd_label():
    from bossy.lib.session_history import cmd_label
    cases = {'cd D:/x && python -X utf8 D:/k/kitlib/bossy/bossy.py board beat -S': 'bossy.py board', 'git -C D:/x status': 'git status',
             '"C:/v/Scripts/python.exe" -X utf8 "D:/k/tool.py" check': 'tool.py check', 'd=$(node -e 1 dir)': 'node',
             'git status --short': 'git status', 'for m in 1 2; do echo; done': 'other', 'python -X utf8 -c "print(1)"': 'python -c',
             'for r in a b; do git -C D:/x/$r fetch -q 2>&1 | tail -1; done': 'git fetch', 'cd D:/k && L=$(python -X utf8 c.py dir -A x | tail -1); cat $L': 'c.py dir',
             'ls; pwsh -NoProfile -File D:/k/crafty.ps1 dir -Agent a': 'crafty.ps1 dir',   # ref-ok: transcripts hold old calls
             '(cd D:/x && make)': 'make', '$env:X=1; python a.py run': 'a.py run', 'if git diff --quiet; then echo; fi': 'git diff', 'Set-Location D:/x; Get-Content a': 'other',
             'FOO=1 npm test': 'npm test', 'py -m pytest -q': 'python -m pytest', 'timeout 115 python -X utf8 k.py ui-check': 'k.py ui-check', '': 'shell'}
    assert {c: cmd_label(c) for c in cases} == cases


OC_KEYS = ('empty', 'fail', 'stopped', 'running', 'stuck', 'wait')


@pytest.mark.parametrize('card', OC_KEYS)
def test_step_card_list_only_its_status(kit_env, card):
    from bossy.lib import supervise_resources as sr
    steps = [{'label': f'{k}-step:T{i}', 'type': f'{k}-step', 'role': 'devy', 'result': k, 'at': '2026-12-06T10:0{i}:00', 'min': 1, 'err': 'boom' if k == 'fail' else ''}
             for i, k in enumerate(OC_KEYS + ('pass',))]
    u = {'at': '2026-12-06T16:00:00', 'days': [{'day': '2026-12-06', 'tok': 10}], 'rates': {'n': 7, **{k: 1 for k in OC_KEYS}},
         'runs': [{'run': 'r1', 'id': 'wf1', 'label': 'x', 'kind': 'build', 'started': '2026-12-06T10:00:00', 'status': 'ended', 'at': '2026-12-06T10:20:00', 'steps': steps}]}
    j = {'at': '2026-12-06T16:00:00', 'next': 'NEXT 5 min', 'flags': [], 'agents': [], 'sessions': [], 'shells': [], 'stats': {'usage': u}}
    s = sr.format_supervise_html(j, parts=True, only=('trends',))['secs']['trends']
    assert f"class='tl ocb' data-oc={card} " in s   # the card is in the row
    lst = s.split(f'<div class=ocl data-ocl={card}>', 1)[1].split('<div class=ocl ', 1)[0]
    assert f'{card}-step:T' in lst and not [k for k in OC_KEYS + ('pass',) if k != card and f'>{k}-step:T' in lst]   # its rows only


def test_section_dupes():
    from bossy.lib import dash_live as dl
    tile = "<div class='tl' title='x'><b>3</b><span>Agents live</span></div>"
    secs = {'runs': f"<div class=gk data-mk='runs-day'><span class=gn>Runs started</span></div>{tile}",
            'machine': tile + "<span data-f=session.state>x</span>", 'flags': "<span data-f=session.state>y</span>",
            'trends': "<div class=gk data-mk='runs-day'><span class=gn>Runs started<small>sub</small></span></div>"}
    assert dl.section_dupes(secs) == [('key:runs-day', ['runs', 'trends']), ('key:session.state', ['flags', 'machine']),
                                      ('row:runs started', ['runs', 'trends']), ('tile:agents live', ['machine', 'runs'])]
    assert dl.section_dupes({'a': tile, 'b': "<span class=gn>Other</span>"}) == []


def test_lazy_split_and_pack_round_trip(tmp_path):
    from bossy.lib import dash_live as dl
    row = "<div class='gk rr'><div class=c>r</div></div>"   # a row holding a div: the body starts after the row's own close
    inner = f"<div class='rgg cl' data-g='b'>{row}{'<div class=x>y</div>' * 3}</div>"
    h = f"<div class='rgg rdg' data-g='d'>{row}<div class='rgg cl' data-g='a' data-oc='k'>{row}{inner}<div class=x>z</div></div><div class='rgg cl' data-g='s'>{row}x</div></div>"
    m, b = dl.lazy_split(h, min_len=20)
    assert set(b) == {'a', 'b'} and "data-lz=1 data-g='a'" in m and 'data-g=\'b\'' not in m   # folded bodies out, small 's' kept, open 'd' kept
    assert b['a'].startswith("<div class='rgg cl' data-lz=1 data-g='b'>" + row + '<!--lz-->')
    assert dl.lazy_fill(m, b) == h and dl.lazy_split('<div>unclosed', 1)[0] == '<div>unclosed' and dl.lazy_fill(*dl.lazy_split(h + '</div>', 1)) == h + '</div>'
    t = "<tr><td class=tds>a long shared description text</td></tr>" * 2 + "<td class=tds>one single long description text</td>"
    p = dl.sec_pack(t)
    assert p['h'].count('data-tx=0') == 2 and 'one single' in p['h']   # repeats only
    assert dl.unpack_sec(f"kcSec(\"t\",{dl._js(p['h'])},{dl._js(p['t'])})")[1] == t
    mv, files = dl.lz_shards('runs', m, b)
    assert len(files) == 2 and 'data-lz=1' not in mv + ''.join(files.values())   # one file per group, each nested one versioned
    assert dl.lz_shards('runs', m, {**b, 'b': b['b'] + 'x'})[1].keys().isdisjoint(files)   # a nested change renames it and its parent
    assert dl.lz_shards('runs', m, b) == (mv, files)   # unchanged: the same names, nothing to rewrite
    for f, txt in files.items():
        (tmp_path / f).write_text(txt, encoding='utf-8')
    (tmp_path / 'runs.js').write_text(f"kcSec(\"runs\",{dl._js(mv)},[])", encoding='utf-8')
    assert dl.read_dash_secs(str(tmp_path)) == {'runs': h}   # the page and checks see every row
    import re
    assert re.findall(r"<p class='m kc-miss'([^>]*)>newer data", dl.LZ_JS) == [" style='grid-column:1/-1'"]   # a stale group's note: one full grid row, the cells below keep their columns


def test_coord_day_row():
    from bossy.lib import supervise_resources as sr
    hx = {'sessions': [{'kind': 'coordinator', 'active': 999999, 'days': {'2026-11-01': [600, 1, 1], '2026-12-03': [90, 1, 1], '2026-12-04': [30, 1, 1]}},
                       {'kind': 'interactive', 'days': {'2026-12-04': [30, 0, 1]}}, {'kind': 'workflow', 'days': {'2026-12-04': [600, 0, 1]}},
                       {'kind': 'coordinator', 'hidden': True, 'days': {'2026-12-04': [600, 0, 1]}}]}
    r = sr.coord_day_row(hx, ['2026-12-02', '2026-12-03', '2026-12-04'])[0]
    assert r['v'] == [None, 1.5, 1.0] and r['t'] == '2.5' and r['mk'] == 'coordinator-hours-day'   # the window's days only, never the lifetime 'active'
    assert sr.coord_day_row({}, ['2026-12-04']) == []


def test_section_refresh_rewrites_shell(kit_env, tmp_path):
    from bossy.lib import dash_live as dl
    j = {'at': '2026-12-04T09:30:00', 'next': 'NEXT 5 min', 'flags': [], 'agents': [], 'sessions': SESS, 'shells': [], 'stats': {}}
    shell = tmp_path / 'supervise-data' / 'index.html'
    assert dl.write_dash_files(j, str(tmp_path), only=['runs'])['files'] >= 1 and shell.exists()   # a kit update's CSS reaches the page
    shell.write_text('old', encoding='utf-8')
    dl.write_dash_files(j, str(tmp_path), only=['runs'])
    assert shell.read_text(encoding='utf-8') != 'old'
    from bossy.lib import supervise_resources as sr
    assert sr.PAGE_CSS.count('{') == sr.PAGE_CSS.count('}')   # supervise_resources.py builds the CSS from string pieces: a dropped brace breaks the page
    assert dl.write_dash_files(j, str(tmp_path), only=['runs'])['bytes'] == 0   # same bytes: no write
