"""dash_tabs (bossy/lib/dash_tabs.py) and flag_words: the tabs load only their own files, every flag the kit raises has a plain sentence,
Running now, Time line and Just finished. Usage: python -X utf8 kitlib/tests/kit_tests.py --area dash-tabs. Exit codes: pytest's (0 pass, 1 a test failed)."""
import ast, datetime, re
from pathlib import Path

from bossy import kitbag_serve as ks
from bossy.lib import dash_live as dl, dash_tabs as dt, flag_words as fw, supervise_resources as sr

KITLIB = Path(__file__).resolve().parents[2]
AT = datetime.datetime(2026, 12, 6, 16, 0)
X = '<x>'


def _j(**k):
    return {'at': AT.isoformat(), 'next': '5 min', 'flags': [], 'agents': [], 'sessions': [], 'shells': [], 'stats': {}, **k}


def _agent(name, start, end=None, **k):
    d = lambda m: (AT - datetime.timedelta(minutes=m)).isoformat()
    return {'name': name, 'state': 'FINISHED' if end is not None else 'ACTIVE', 'started': d(start), 'ended': None if end is None else d(end), **k}


def _text(n):
    """The texts a flag's f-string, choice or sum can be, {} for each value."""
    if isinstance(n, ast.Constant):
        return [str(n.value)]
    if isinstance(n, ast.JoinedStr):
        out = ['']
        for v in n.values:
            out = [a + b for a in out for b in (_text(v.value) if isinstance(v, ast.FormattedValue) else _text(v))]
        return out
    if isinstance(n, ast.IfExp):
        return _text(n.body) + _text(n.orelse)
    if isinstance(n, ast.BinOp):
        return [a + b for a in _text(n.left) for b in _text(n.right)]
    return ['{}']


def _flags_in_code():
    """{text: file:line} of every ACT / WATCH / INFO flag the kit's scripts raise."""
    out = {}
    for f in (f for d in ('bossy', 'crafty', 'pokey', '_kit') for f in (KITLIB / d).rglob('*.py')):
        for n in ast.walk(ast.parse(f.read_text(encoding='utf-8-sig'))):
            what = None
            if isinstance(n, ast.Call):
                name, kw = getattr(n.func, 'attr', getattr(n.func, 'id', '')), {x.arg: x.value for x in n.keywords}
                if name in ('flag', '_flag', 'fl') and len(n.args) > 1 and any(re.search('ACT|WATCH|INFO', t) for t in _text(n.args[0])):
                    what = n.args[1]
                elif name == '_watch' and n.args:
                    what = n.args[0]
                elif name == 'dict' and {'level', 'what'} <= set(kw):
                    what = kw['what']
            elif isinstance(n, ast.Dict):
                k = {getattr(a, 'value', None): b for a, b in zip(n.keys, n.values)}
                what = k['what'] if {'level', 'what'} <= set(k) else None
            for t in _text(what) if what is not None else []:
                out[t] = f'{f.name}:{n.lineno}'
    return out


def test_every_flag_has_a_plain_sentence():
    flags = {t: w for t, w in _flags_in_code().items() if re.search(r'[A-Za-z]{3}', t.replace('{}', ''))}   # a text that is all value has no form to know
    assert len(flags) > 120, len(flags)   # the scan still finds them
    known = lambda t: any(fw.plain({'what': t.replace('{}', v)})[2] for v in ('7', 'abc-1', 'x7'))
    gaps = {t: w for t, w in flags.items() if not known(t)}
    assert not gaps, f'add a rule to flag_words.RULES: {gaps}'


def test_plain_words():
    say = lambda w: fw.plain({'what': w})[0]
    assert say('DECISION dec-a: Deploy it?') == '1 question waits for your answer' and say('DECISION dec-a, dec-b (2)') == '2 questions wait for your answer'
    assert say('DECISION dec-a FYI: done') == '1 note for you to read' and say('auto-fixed: stopped x') == 'Stopped x'
    assert say('SETTINGS: a.b default -> 2.25') == 'The kit changed a setting to what it measured' and 'x.json' in say('state file x.json: unlisted shape')
    s, nxt, known = fw.plain({'what': 'kit tests (full): 1 failure(s)'})
    assert (s, nxt, known) == ('The full kit test run has 1 failed check', fw.KIT, True)
    s, nxt, known = fw.plain({'what': 'ODD THING: a new sort of text (run x.py -Fix a)'})
    assert not known and s == 'A new sort of text' and nxt == fw.CO and fw.tidy('devy-a went') == 'devy-a went'   # an unknown one: its own words, without the tag and the command


def test_a_tab_loads_only_its_files():
    drawn = [s for _, _, secs in dt.TABS for s in secs]
    assert len(drawn) == len(set(drawn)) and set(drawn) - {'screens'} == set(ks.SECTIONS) - {'head'}   # each section in one tab, none forgotten
    page = sr.format_supervise_html(_j(), parts=True)
    assert set(page['names']) == set(ks.SECTIONS)
    whole = sr.format_supervise_html(_j())
    assert all(f'id=sec-{s}' in whole for s in ('flags', 'now', 'timeline', 'done', 'runs', 'machine', 'trends', 'settings'))   # the one-file page holds every tab
    assert all(f'data-tabp={k}' in whole for k, _, _ in dt.TABS)
    assert dt.files('now') == ['flags', 'now'] and '"machine":["machine"]' in dt.pick_js().replace(' ', '')


def test_needs_action():
    h = sr.page_helpers(_j())
    q = {'level': 'ACT', 'what': 'DECISION d-1: Deploy it? A yes, B no', 'action': 'ONE AskUserQuestion call'}
    html = dt.needs(h, [{'level': 'ACT', 'what': 'kit tests (full): 2 failure(s)', 'action': 'repair <it>'}, q], [], ['a <note>'], '')
    assert html.index('for your answer') < html.index('2 failed checks')   # the owner's question first, open
    assert html.count('<details class=\'nf f ACT\' open') == 1 and 'AskUserQuestion' not in html and 'repair &lt;it&gt;' in html and '<note>' not in html
    assert 'Nothing needs action' in dt.needs(h, [], [], [], '')
    html = dt.needs(h, [{'level': 'WATCH', 'what': f'ODD {X}', 'action': X, 'who': X}], [{'level': 'INFO', 'what': f'auto-fixed: {X}'}], ['n1'], '')
    assert X not in html and '1 to know' in html and '2 notes' in html
    many = [{'level': 'WATCH', 'what': f'IN TEST UNTESTED t{i}: 5 h', 'group': 'tasks with no test run'} for i in (1, 2)]
    assert '2 tasks with no test run' in dt.needs(h, many, [], [], '')


def test_every_value_is_escaped(kit_env):
    j = _j(agents=[_agent(f'w{X} (workflow)', 60, run=f'w{X}', task='steps 1/2', doing=X, next=X), _agent(f'a{X} (devy)', 30, run=f'w{X}', area=X, doing=X, wait=X),
                   _agent(f'b{X} (devy)', 9, 5, run=f'r{X}', area=X)])
    h = sr.page_helpers(j)
    for html in (dt.running(h, j)[1], dt.time_line(h, j), dt.finished(h, j)):
        assert X not in html and '&lt;x&gt;' in html


def test_running_now(kit_env):
    h = sr.page_helpers(_j())
    assert dt.running(h, _j())[1] == '<p class=empty>No agent is running.</p>'
    wf = _agent('buildy-1 (workflow)', 60, run='buildy-1', task='steps 2/5', doing='Build · B1')
    n, html = dt.running(h, _j(agents=[wf, _agent('devy-a (devy)', 30, run='buildy-1', area='A'), _agent('devy-b (devy)', 9, 2, run='buildy-1')], boardLive=[
        {'agent': 'devy-a', 'type': 'devy', 'run': 'buildy-1', 'joined': AT.isoformat()}, {'agent': 'kitty-new', 'type': 'kitty', 'run': 'nightly', 'joined': AT.isoformat()}]))
    assert n == '2 agents in 2 runs' and html.count('devy-a') == 1 and 'devy-b' not in html and 'kitty-new' in html   # joined since the sweep: there too
    assert '2 of 5 steps' in html and html.count('no usual time yet') == 2 and 'data-u=' not in html   # no history: said, not guessed
    assert '<span class=chip>Build</span>' in html and '<span class=chip>Kit</span>' in html
    gone = _j(agents=[_agent('devy-g (devy)', 9, run='r', session='s1'), _agent('devy-s (devy)', 9, run='r', session='s2')], boardLive=[], boardLeft=['s1'])
    assert 'devy-g' not in dt.running(h, gone)[1] and 'devy-s' in dt.running(h, gone)[1]   # s1 left the board since the sweep, s2 only waits


def test_a_refresh_drops_who_left_the_board(kit_env, monkeypatch):
    got = {}
    monkeypatch.setattr(dl, 'dash_live', lambda: {'boardLive': [], 'usage': {}})
    monkeypatch.setattr(dl, 'write_dash_files', lambda j, *a, **k: got.update(j) or {'files': 0, 'bytes': 0})
    board = Path(dl.paths.kit_path('board', create=True))
    board.mkdir(parents=True, exist_ok=True)
    (board / 's1.json').write_text('{"status": "left"}', encoding='utf-8')
    (board / 's2.json').write_text('{"status": "active", "beat": "2020-01-01T00:00:00Z"}', encoding='utf-8')
    rep = Path(dl.paths.kit_path('supervise-report', create=True)).with_suffix('.json')
    rep.write_text(dl.jsonio.compact(_j(agents=[_agent(f'devy-{s} (devy)', 9, session=s) for s in ('s1', 's2', 's3')])), encoding='utf-8')
    dl.update_dash_sections(('now',))
    assert got['boardLeft'] == ['s1']   # an old beat or no entry is no sign-off


def test_usual_time_only_from_history(kit_env, monkeypatch):
    plan = {'tasks': [{'code': 'T1', 'p50': 40, 'basis': 'history of 6'}, {'code': 'T2', 'p50': 40, 'basis': 'default'}]}
    monkeypatch.setattr(dt.jsonio, 'read_json', lambda *a, **k: plan)
    assert dt._plan_usual('testy-1', 'T1') == 40 and dt._plan_usual('testy-1', 'T2') is None and dt._plan_usual('testy-1', 'T9') is None
    bar, left = dt._left(sr.page_helpers(_j()), AT - datetime.timedelta(minutes=60), 40)
    assert 'data-b=' in bar and "data-u='40'" in left


def test_time_line_and_finished():
    h = sr.page_helpers(_j())
    assert 'Nothing ran' in dt.time_line(h, _j()) and 'Nothing finished yet' in dt.finished(h, _j())
    xs = [_agent('devy-a (devy)', 90, 30, run='r1', area='<A>'), _agent('devy-b (devy)', 60, run='r1'), _agent('devy-c (devy)', 25, 24.5, run='r1'), _agent('old (devy)', 900, 800, run='r0')]
    line = dt.time_line(h, _j(agents=xs))
    assert line.count("class='ln f'") == 1 and line.count("<i class='jb ") == 3 and line.count("class='jb run'") == 1   # r0 ended before the window
    assert '&lt;A&gt;' in line and '<A>' not in line and 'top:19px' in line   # two at once: one above the other
    five = dt.time_line(h, _j(agents=[_agent(f'd{i} (devy)', 60, run='r1') for i in range(5)]))
    assert '+1 more' in five and five.count("<i class='jb ") == 4
    done = dt.finished(h, _j(agents=xs + [_agent('x (devy)', 9, 5, stopped=True)]))
    assert re.findall(r'took ([^<]+)', done) == ['4 min', 'under 1 min', '1 h 0 min', '1 h 40 min'] and done.count('>Stopped<') == 1 and 'devy-b' not in done   # newest first


def test_section_files_have_no_double_ids():
    assert dl.section_dupes(sr.format_supervise_html(_j(agents=[_agent('devy-a (devy)', 9, run='r')]), parts=True)['secs']) == []
