"""Dashboard sessions in the Runs map (owner 2026-12-05: the Sessions section merged into Runs): the supervising session's live
state over the map; a session row's total = its own turns + its runs + its agents, each once; each fact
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
    assert tuple(ks.SECTIONS) == ('head', 'flags', 'now', 'timeline', 'done', 'runs', 'holds', 'machine', 'trends', 'settings')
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


def test_day_parts_split(kit_env):
    from bossy.lib import supervise_resources as sr
    st = lambda at: {'label': 'build:devy', 'type': 'build', 'role': 'devy', 'result': 'pass', 'at': at, 'min': 60, 'tok': 500, 'cost': 1.0}
    run = {'id': 'wf_x', 'run': 'r1', 'kind': 'build', 'status': 'done', 'started': '2026-12-04T21:00:00', 'at': '2026-12-05T02:00:00', 'tok': 1000, 'cost': 2.0, 'wall': 300,
           'steps': [st('2026-12-04T22:00:00'), st('2026-12-05T02:00:00')]}
    j = {'at': '2026-12-06T12:30:00', 'next': '', 'flags': [], 'agents': [], 'sessions': [], 'shells': [], 'stats': {'usage': {'runs': [run]}}}
    s = sr.format_supervise_html(j, parts=True, only=('runs',))['secs']['runs']
    d4, d5 = s.split("data-g='rd-2026-12-04'")[1].split("data-g='rd-")[0], s.split("data-g='rd-2026-12-05'")[1].split("data-g='rd-")[0]
    assert '>60 min<' in d4 and '>60 min<' in d5 and '>4 h<' not in d5 and '>5 h<' not in d5 and 'Build · 1 runs' in s   # each day its own steps' time (5 Dec holds 2 h of the run, never 4); one run in the kind chip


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
    assert dl.unpack_sec(f"kcSec(\"t\",{dl.jsonio.compact(p['h'])},{dl.jsonio.compact(p['t'])})")[1] == t
    mv, files = dl.lz_shards('runs', m, b)
    assert len(files) == 2 and 'data-lz=1' not in mv + ''.join(files.values())   # one file per group, each nested one versioned
    assert dl.lz_shards('runs', m, {**b, 'b': b['b'] + 'x'})[1].keys().isdisjoint(files)   # a nested change renames it and its parent
    assert dl.lz_shards('runs', m, b) == (mv, files)   # unchanged: the same names, nothing to rewrite
    for f, txt in files.items():
        (tmp_path / f).write_text(txt, encoding='utf-8')
    (tmp_path / 'runs.js').write_text(f"kcSec(\"runs\",{dl.jsonio.compact(mv)},[])", encoding='utf-8')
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


def test_dash_page_reexports():   # KA8-73b move: old supervise_resources / outcomes callers reach the dash_page names
    from bossy.lib import dash_page, outcomes, supervise_resources as sr
    assert all(getattr(sr, n) is getattr(dash_page, n) for n in sr._MOVED['bossy.lib.dash_page'])
    assert outcomes.format_delivery_html is dash_page.format_delivery_html
    with pytest.raises(AttributeError):
        sr.no_such_name


def test_section_refresh_rewrites_shell(kit_env, tmp_path):
    from bossy.lib import dash_live as dl
    j = {'at': '2026-12-04T09:30:00', 'next': 'NEXT 5 min', 'flags': [], 'agents': [], 'sessions': SESS, 'shells': [], 'stats': {}}
    shell = tmp_path / 'supervise-data' / 'index.html'
    assert dl.write_dash_files(j, str(tmp_path), only=['runs'])['files'] >= 1 and shell.exists()   # a kit update's CSS reaches the page
    shell.write_text('old', encoding='utf-8')
    dl.write_dash_files(j, str(tmp_path), only=['runs'])
    assert shell.read_text(encoding='utf-8') != 'old'
    from bossy.lib import supervise_resources as sr
    assert sr.PAGE_CSS.count('{') == sr.PAGE_CSS.count('}')   # dash_page.py builds the CSS from string pieces: a dropped brace breaks the page
    assert dl.write_dash_files(j, str(tmp_path), only=['runs'])['bytes'] == 0   # same bytes: no write
