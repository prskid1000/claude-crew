"""Dashboard Sessions and Shells (owner 2026-12-05): two sections, each a 24 h map like Resources; Sessions = the supervising session's
live state + the session map (minutes / tokens incl. subagents rolled up); Shells = the live shells + the command map; no runs, agents
or history rows; no empty group; each fact once (dash_live.section_dupes); the coordinator's hours ride Trends.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area sessions-section. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime

SESS = [{'session': 's1', 'name': 'codebase-s1', 'holderPid': 100, 'agents': ['devy-a'], 'runs': ['r1'], 'coordinating': True, 'me': True,
         'started': '2026-12-04T09:00:00Z', 'beat': '2026-12-04T09:20:00Z', 'ram': 1.5},
        {'session': '', 'name': 'unregistered', 'holderPid': 200, 'agents': [], 'runs': [], 'coordinating': False, 'me': False, 'cwd': 'D:/w', 'ram': 0.5}]
SHELLS = [{'pid': 11, 'host': 100, 'owner': 'devy-a', 'state': 'running', 'cmd': 'npm test', 'age': 12},
          {'pid': 12, 'host': 100, 'owner': 'coordinator', 'state': 'STALLED', 'cmd': 'sleep 1', 'age': 30},
          {'pid': 13, 'host': 999, 'owner': 'gone', 'state': 'ORPHAN', 'cmd': 'tail', 'age': 40},
          {'pid': 14, 'host': 200, 'owner': 'other-one', 'state': 'running', 'cmd': 'git log', 'age': 5}]
SID = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
AT = datetime.datetime(2026, 12, 4, 9, 30)
HX = {'sessions': [{'id': SID, 'kind': 'coordinator', 'title': 'Fix login', 'compactions': 1, 'hours': {'2026-12-04 08': 40, '2026-12-04 09': 20},
                    'hourTok': {'2026-12-04 08': 1000, '2026-12-04 09': 500},
                    'shells': {'2026-12-04 08': {'git status': [2.0, 10, 300, 1]}, '2026-12-04 09': {'bossy.py board': [1.0, 20, 40, 2]}}},
                   {'id': 'ffffffff-0000-1111-2222-333333333333', 'kind': 'interactive', 'title': 'Quiet', 'hours': {'2026-12-04 09': 5}, 'hourTok': {}},
                   {'id': 'w1', 'kind': 'workflow', 'hours': {'2026-12-04 09': 60}}]}
USAGE = {'agentSteps': [{'tf': f'C:/p/{SID}/subagents/agent-1.jsonl', 'role': 'devy', 'act': 30, 'hrs': {'2026-12-04 08': [1, 2, 3, 4, 0, 0, 0, 0], '2026-12-04 09': [10, 0, 0, 0]}}],
         'runs': [{'steps': [{'role': 'checky', 'act': 6, 'hrs': {'2026-12-04 09': [100, 0, 0, 0]}}]}]}


def test_session_groups():
    from bossy.lib import supervise_resources as sr
    g = sr.session_groups(SESS, SHELLS)
    s1 = g['sessions'][0]
    assert [x['pid'] for x in s1['agents'][0]['shells']] == [11] and [x['pid'] for x in s1['shells']] == [12]
    assert g['sessions'][1]['agents'] == [] and [x['pid'] for x in g['sessions'][1]['shells']] == [14]
    assert [x['pid'] for x in g['shells_other']] == [13]


def _page(sess, only, **kw):
    from bossy.lib import supervise_resources as sr
    g = sr.session_groups(sess, SHELLS)
    j = {'at': '2026-12-04T09:30:00', 'next': 'NEXT 5 min', 'flags': [], 'agents': [], 'sessions': g['sessions'], 'shells_other': g['shells_other'],
         'claude_other': [{'pid': 300, 'created': '2026-12-04T08:00:00Z', 'cwd': 'D:/other', 'ram': 0.3}], 'stats': {'usage': USAGE}, 'sessionHistory': HX, **kw}
    return sr.format_supervise_html(j, parts=True, only=only)['secs']


def test_sessions_and_shells_sections(kit_env):
    secs = _page(SESS, ('sessions', 'shells'))
    s, sh = secs['sessions'], secs['shells']
    assert 'supervising: <b>codebase-s1</b>' in s and 'RAM 1.5 GB' in s and 'data-mk=usage-hour' in s and 'Fix login' in s
    for gone in ('1 runs', ': r1', '1 agents', 'unregistered', 'other claude', 'ss-history', '(0)'):
        assert gone not in s + sh, gone                     # runs, agents, other sessions, history, empty groups: never here
    assert all(f'>{p}<' in sh for p in (11, 12, 13, 14)) and 'id=sec-ss-live open' in sh and 'data-mk=shells-hour' in sh
    assert 'git status' in sh.lower() and '10↓ 300↑' in sh


def test_supervising_pick(kit_env):
    sess = [dict(SESS[0], me=False), dict(SESS[1], name='later', coordinating=True, beat='2026-12-04T09:25:00Z')]
    assert 'supervising: <b>later 200</b>' in _page(sess, ('sessions',))['sessions']   # no own session: the coordinating one that beat last


def test_session_rollup():
    from bossy.lib import supervise_resources as sr
    rows = sr.session_rollup(HX, USAGE, ['2026-12-04 08', '2026-12-04 09'])
    r = rows[SID]
    assert set(rows) == {SID, 'ffffffff-0000-1111-2222-333333333333'}   # the workflow session is a step, never a row
    assert r['m'] == [40, 20] and r['t'] == [1000 + 10, 500 + 10 + 100]    # own + its subagent (by path) + the run step (busiest that hour)
    assert r['roles']['devy']['t'] == [10, 10] and r['roles']['devy']['m'] == [15.0, 15.0] and r['roles']['checky']['m'] == [0, 6.0]


def test_cmd_label():
    from bossy.lib.session_history import cmd_label
    cases = {'cd D:/x && python -X utf8 D:/k/kitlib/bossy/bossy.py board beat -S': 'bossy.py board', 'git -C D:/x status': 'git status',
             '"C:/v/Scripts/python.exe" -X utf8 "D:/k/tool.py" check': 'tool.py check', 'd=$(node -e 1 dir)': 'node',
             'git status --short': 'git status', 'for m in 1 2; do echo; done': 'for', 'python -X utf8 -c "print(1)"': 'python -c',
             'FOO=1 npm test': 'npm test', 'py -m pytest -q': 'python -m pytest', 'timeout 115 python -X utf8 k.py ui-check': 'k.py ui-check', '': 'shell'}
    assert {c: cmd_label(c) for c in cases} == cases


def test_section_dupes():
    from bossy.lib import dash_live as dl
    tile = "<div class='tl' title='x'><b>3</b><span>Agents live</span></div>"
    secs = {'runs': f"<div class=gk data-mk='runs-day'><span class=gn>Runs started</span></div>{tile}",
            'machine': tile + "<span data-f=session.state>x</span>", 'sessions': "<span data-f=session.state>y</span>",
            'trends': "<div class=gk data-mk='runs-day'><span class=gn>Runs started<small>sub</small></span></div>"}
    assert dl.section_dupes(secs) == [('key:runs-day', ['runs', 'trends']), ('key:session.state', ['machine', 'sessions']),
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
