"""Dashboard Sessions (owner 2026-12-05): one section, one 24 h map like Resources: the supervising session's live state + rows
session -> role -> agent (its board id, by transcript) -> its shell commands, a live shell as a chip on its command row; no empty
group; each fact once (dash_live.section_dupes); the coordinator's hours ride Trends.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area sessions-section. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime

SID = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
SESS = [{'session': SID, 'name': 'codebase-s1', 'holderPid': 100, 'agents': ['devy-a'], 'runs': ['r1'], 'coordinating': True, 'me': True,
         'started': '2026-12-04T09:00:00Z', 'beat': '2026-12-04T09:20:00Z', 'ram': 1.5},
        {'session': '', 'name': 'unregistered', 'holderPid': 200, 'agents': [], 'runs': [], 'coordinating': False, 'me': False, 'cwd': 'D:/w', 'ram': 0.5}]
SHELLS = [{'pid': 11, 'host': 100, 'owner': 'devy-a', 'state': 'running', 'cmd': 'npm test', 'age': 12},
          {'pid': 12, 'host': 100, 'owner': 'coordinator', 'state': 'STALLED', 'cmd': 'sleep 1', 'age': 30},
          {'pid': 13, 'host': 999, 'owner': 'gone', 'state': 'ORPHAN', 'cmd': 'tail', 'age': 40},
          {'pid': 14, 'host': 200, 'owner': 'other-one', 'state': 'running', 'cmd': 'git log', 'age': 5}]
AT = datetime.datetime(2026, 12, 4, 9, 30)
TF = f'C:/p/{SID}/subagents/agent-1.jsonl'
HX = {'sessions': [{'id': SID, 'kind': 'coordinator', 'title': 'Fix login', 'compactions': 1, 'hours': {'2026-12-04 08': 40, '2026-12-04 09': 20},
                    'hourTok': {'2026-12-04 08': 1000, '2026-12-04 09': 500},
                    'shells': {'2026-12-04 08': {'git status': [2.0, 10, 300, 1]}, '2026-12-04 09': {'bossy.py board': [1.0, 20, 40, 2]}}},
                   {'id': 'ffffffff-0000-1111-2222-333333333333', 'kind': 'interactive', 'title': 'Quiet', 'hours': {'2026-12-04 09': 5}, 'hourTok': {}},
                   {'id': 'w1', 'kind': 'workflow', 'hours': {'2026-12-04 09': 60}}],
      'agents': [{'id': 'agent-1', 'parent': SID, 'tf': TF, 'role': 'devy', 'hours': {'2026-12-04 08': 30}, 'hourTok': {'2026-12-04 08': 10, '2026-12-04 09': 10},
                  'shells': {'2026-12-04 08': {'npm test': [3.0, 5, 50, 1]}}},
                 {'id': 'agent-2', 'parent': SID, 'tf': 'x', 'role': 'checky', 'desc': 'Check login', 'hours': {'2026-12-04 09': 6}, 'hourTok': {'2026-12-04 09': 100}},
                 {'id': 'agent-3', 'parent': SID, 'tf': 'y', 'role': 'checky', 'hours': {'2026-12-03 01': 6}}]}   # out of the 24 h: no row
BOARD = [{'agent': 'devy-a', 'type': 'devy', 'run': 'r1', 'items': 'T1 / T2: fix login app-repo!12', 'transcript': TF.replace('/', '\\').upper(), 'status': 'working'}]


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
         'claude_other': [{'pid': 300, 'created': '2026-12-04T08:00:00Z', 'cwd': 'D:/other', 'ram': 0.3}], 'stats': {}, 'sessionHistory': HX, 'boardAgents': BOARD, **kw}
    return sr.format_supervise_html(j, parts=True, only=only)['secs']


def test_sessions_section(kit_env):
    secs = _page(SESS, ('sessions', 'shells'))
    s = secs['sessions']
    assert set(secs) == {'sessions'} and 'supervising: <b>codebase-s1</b>' in s and 'RAM 1.5 GB' in s and 'data-mk=session-hour' in s
    for gone in ('Fix login<', 'agents of', 'unregistered', 'other claude', 'ss-history', '(0)', 'class=sp'):
        assert gone not in s, gone                          # the title only in a tooltip; no other sessions, history, empty groups, two-line cells
    assert all(f'PID {p} ' in s for p in (11, 12, 13, 14)) and 'id=sec-sessions open' in s   # every live shell a chip; a STALLED one opens the section
    sd = s.replace('&#183;', '·')
    assert '>devy-a<' in s and 'T1 / T2 · app-repo!12' in sd and '>codebase-s1<' in s and 'coordinator · r1' in sd.lower()   # ids, not titles


def test_session_tree():
    from bossy.lib import supervise_resources as sr
    sess = sr.session_groups(SESS, SHELLS)['sessions']
    t = sr.session_tree(HX, sess, BOARD, AT)
    assert [x['name'] for x in t] == ['codebase-s1', 'ffffffff'] and t[0]['m'][-2:] == [40, 20]   # the workflow session is never a row
    assert t[0]['t'][-2:] == [1000 + 10, 500 + 10 + 100]   # own + its agents by transcript
    own, checky, devy = t[0]['kids']   # own shells, then roles by tokens
    assert own['name'] == 'shells' and [k['name'] for k in own['kids']] == ['other', 'git status', 'bossy.py board'] and own['kids'][0]['chips'][0]['pid'] == 12
    assert devy['name'] == 'devy-a' and not devy['done'] and [(k['name'], [c['pid'] for c in k['chips']]) for k in devy['kids']] == [('npm test', [11])]
    assert checky['name'] == 'checky' and checky['m'][-1] == 6   # one agent of a role: no role row; agent-3 ran outside the 24 h
    many = dict(HX, agents=[dict(HX['agents'][1], id=f'a{i}', tf=str(i)) for i in range(sr.TREE_TOP + 3)])
    role = sr.session_tree(many, [], [], AT)[0]['kids'][-1]
    assert role['kind'] == 'role' and len(role['kids']) == sr.TREE_TOP + 1 and role['kids'][-1]['m'][-1] == 18   # the rest summed in one row
    sh = {'pid': 900, 'state': 'STALLED', 'cmd': 'npm test'}
    held = dict(many, agents=many['agents'][:-1] + [dict(many['agents'][-1], hourTok={})])   # the least busy agent holds a stalled shell
    lv = [{'session': SID, 'agents': [{'name': 'a', 'shells': [sh]}]}]
    kids = sr.session_tree(held, lv, [{'agent': 'a', 'type': 'checky', 'transcript': held['agents'][-1]['tf']}], AT)[0]['kids'][-1]['kids']
    assert kids[0]['name'] == 'a' and kids[0]['kids'][0]['chips'] == [sh]   # a row holding a live shell never folds into "N more"


def test_supervising_pick(kit_env):
    sess = [dict(SESS[0], me=False), dict(SESS[1], name='later', coordinating=True, beat='2026-12-04T09:25:00Z')]
    assert 'supervising: <b>later 200</b>' in _page(sess, ('sessions',))['sessions']   # no own session: the coordinating one that beat last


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
