"""Dashboard sessions in the Runs map (owner 2026-12-05: the Sessions section merged into Runs): the supervising session's live
state over the map; a session row's total = its own turns + each agent of no run once (own_and_total); command labels; each fact
once (dash_live.section_dupes); the coordinator's hours ride Trends.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area sessions-section. Exit codes: pytest's (0 pass, 1 a test failed)."""
SESS = [{'session': 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee', 'name': 'codebase-s1', 'holderPid': 100, 'coordinating': True, 'me': True,
         'started': '2026-12-04T09:00:00Z', 'beat': '2026-12-04T09:20:00Z', 'ram': 1.5},
        {'session': '', 'name': 'unregistered', 'holderPid': 200, 'coordinating': False, 'me': False, 'cwd': 'D:/w', 'ram': 0.5}]


def _runs(sess):
    from bossy.lib import supervise_resources as sr
    j = {'at': '2026-12-04T09:30:00', 'next': 'NEXT 5 min', 'flags': [], 'agents': [], 'sessions': sess, 'shells': [], 'stats': {}}
    return sr.format_supervise_html(j, parts=True, only=('runs',))['secs']['runs']


def test_supervising_pick(kit_env):
    s = _runs(SESS)
    assert 'supervising: <b>codebase-s1</b>' in s and 'RAM 1.5 GB' in s   # the live line sits over the Runs map
    sess = [dict(SESS[0], me=False), dict(SESS[1], name='later', coordinating=True, beat='2026-12-04T09:25:00Z')]
    assert 'supervising: <b>later 200</b>' in _runs(sess)   # no own session: the coordinating one that beat last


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


def test_own_and_total():
    from bossy.lib.supervise_stats import own_and_total
    agent = {'own': {'tok': 50, 'in': 5, 'out': 5, 'cr': 30, 'cw': 10, 'cost': 0.5, 'min': 10, 'tm': [1, 0, 0, 0, 2, 7], 'hrs': {'h': [5, 5, 30, 10]}}}
    sess = {'own': {'tok': 100, 'in': 10, 'out': 20, 'cr': 60, 'cw': 10, 'cost': 1.0, 'min': 30, 'tm': None, 'hrs': {'h': [10, 20, 60, 10]}}, 'kids': [agent]}
    t = own_and_total(sess)
    assert t['tok'] == 150 and t['cost'] == 1.5 and t['min'] == 40 and t['hrs'] == {'h': [15, 25, 90, 20]}   # the session's own + its agent, once
    assert t['tm'] is None and own_and_total({'own': {}})['tok'] is None   # a split one part lacks: none; never recorded: None, never 0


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


def test_session_rollup(kit_env):
    import re
    from bossy.lib import supervise_resources as sr
    p, h9 ='D:/p/' + 'a' * 8 + '/subagents/', '2026-12-04 09'
    ag = lambda i, wf, role, desc, m, t: {'id': i, 'parent': 'a' * 8, 'wf': wf, 'tf': f"{p}{'workflows/' + wf + '/' if wf else ''}agent-{i}.jsonl", 'role': role, 'desc': desc,
                                          'done': True, 'hours': {h9: m}, 'hourTok': {h9: t}, 'shells': {h9: {f'kit|{i}.py run': [2, 10, 20, 3]}}}
    hx = {'sessions': [{'id': 'a' * 8, 'kind': 'coordinator', 'title': 'TA', 'first': '2026-12-04T09:00:00', 'last': '2026-12-04T09:29:00', 'hours': {h9: 20},
                        'hourTok': {h9: [100, 200, 0, 0]}}],
          'agents': [ag('x1', 'wf_1', 'devy', 'build:area-one', 5, [0, 0, 0, 0]), ag('x2', 'wf_1', 'revy', 'review:area-two', 5, [0, 0, 0, 0]),
                     ag('x3', '', 'kitty', 'kitty fix', 10, [10, 40, 0, 0])]}
    st = lambda lb, role, tok, at: {'label': lb, 'role': role, 'tok': tok, 'cost': tok / 1000, 'min': 5, 'at': at, 'result': 'pass'}
    run = {'run': 'r1', 'id': 'wf_1', 'label': 'build things', 'kind': 'build', 'started': '2026-12-04T09:05:00', 'status': 'ended', 'at': '2026-12-04T09:25:00', 'tok': 1000,
           'cost': 1.0, 'wall': 20, 'steps': [st('build:area-one', 'devy', 600, '2026-12-04T09:15:00'), st('review:area-two', 'revy', 400, '2026-12-04T09:25:00')]}
    j = {'at': '2026-12-04T09:30:00', 'next': '', 'flags': [], 'agents': [], 'sessions': [{'session': 'a' * 8, 'name': 'sa', 'started': '2026-12-04T09:00:00'}], 'shells': [],
         'stats': {'usage': {'runs': [run], 'at': '2026-12-04T09:30:00'}}, 'sessionHistory': hx}
    s = sr.format_supervise_html(j, parts=True, only=('runs',))['secs']['runs']
    row = lambda g: s.split(f"data-g='{g}'")[1].split('</div>')[0]
    assert 'total 1.4k tokens' in row('rr-sess-aaaaaaaa')   # 300 own + 1,000 run + 50 agent, each once
    assert '1 runs' in row('rs-2026-12-04-aaaaaaaa-wf') and '2 agents' in row('rr-wf_1-ag') and '1 agents' in row('rs-2026-12-04-aaaaaaaa-ag')
    assert 'x1.py run' in s.split("data-g='rr-wf_1-a0'")[1].split("data-g='rr-wf_1-a1'")[0]   # a command under its own agent, never a run-level Shells sum
    assert "data-g='rr-wf_1-sh'" not in s and 'x3.py run' in s.split("data-g='rs-2026-12-04-aaaaaaaa-ag'")[1]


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


def test_section_dupes():
    from bossy.lib import dash_live as dl
    tile = "<div class='tl' title='x'><b>3</b><span>Agents live</span></div>"
    secs = {'runs': f"<div class=gk data-mk='runs-day'><span class=gn>Runs started</span></div>{tile}",
            'machine': tile + "<span data-f=session.state>x</span>", 'flags': "<span data-f=session.state>y</span>",
            'trends': "<div class=gk data-mk='runs-day'><span class=gn>Runs started<small>sub</small></span></div>"}
    assert dl.section_dupes(secs) == [('key:runs-day', ['runs', 'trends']), ('key:session.state', ['flags', 'machine']),
                                      ('row:runs started', ['runs', 'trends']), ('tile:agents live', ['machine', 'runs'])]
    assert dl.section_dupes({'a': tile, 'b': "<span class=gn>Other</span>"}) == []


def test_coord_day_row():
    from bossy.lib import supervise_resources as sr
    hx = {'sessions': [{'kind': 'coordinator', 'active': 999999, 'days': {'2026-11-01': [600, 1, 1], '2026-12-03': [90, 1, 1], '2026-12-04': [30, 1, 1]}},
                       {'kind': 'interactive', 'days': {'2026-12-04': [30, 0, 1]}}, {'kind': 'workflow', 'days': {'2026-12-04': [600, 0, 1]}},
                       {'kind': 'coordinator', 'hidden': True, 'days': {'2026-12-04': [600, 0, 1]}}]}
    r = sr.coord_day_row(hx, ['2026-12-02', '2026-12-03', '2026-12-04'])[0]
    assert r['v'] == [None, 1.5, 1.0] and r['t'] == '2.5' and r['mk'] == 'coordinator-hours-day'   # the window's days only, never the lifetime 'active'
    assert sr.coord_day_row({}, ['2026-12-04']) == []
