"""dash_tabs (bossy/lib/dash_tabs.py) and flag_words: the tabs load only their own files, every flag the kit raises has a plain sentence,
Time line and Just finished; Running now (thoughts.py, thoughts.js, transcript_claude.py feed): who runs, from the transcripts, and what may be shown of a thought. Usage: python -X utf8 kitlib/tests/kit_tests.py --area dash-tabs. Exit codes: pytest's (0 pass, 1 a test failed)."""
import ast, datetime, json, os, re, time
from pathlib import Path

import pytest

from bossy import kitbag_serve as ks
from bossy.lib import dash_live as dl, dash_tabs as dt, flag_words as fw, supervise, supervise_resources as sr, thoughts as th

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
                what = k['what'] if 'what' in k and k.keys() & {'level', 'action'} else None   # no level yet: its caller adds it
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
    assert say('ORPHAN: half-web: pool slot shop-web-Kestrel-f-x (f/x), idle 9 min: wip: pushed') == 'Work without an agent: half-web'
    assert say('DECISION dec-a: Add an FYI line to the customer mail?') == '1 question waits for your answer'
    assert say('DECISION 2 FYI: dec-a, dec-b') == '2 notes for you to read'
    assert say('HUNG CALL web-db: no answer for 42 min') == 'Web-db has not answered for 42 min, work waits on it' and fw.plain({'what': 'HUNG CALL x: no answer for 5 min'})[1] == 'The coordinator gets it going again'
    assert say('NEEDS CANCEL web!4: the owner said no') == 'The scheduled merge of web!4 must be cancelled'
    assert say('DECISION 1 FYI: done') == '1 note for you to read' and say('auto-fixed: stopped x') == 'Stopped x'
    assert say('SETTINGS: a.b default -> 2.25') == 'The kit changed a setting to what it measured' and 'x.json' in say('state file x.json: unlisted shape')
    s, nxt, known = fw.plain({'what': 'kit tests (full): 1 failure(s)'})
    assert (s, nxt, known) == ('The full kit test run has 1 failed check', fw.KIT, True)
    s, nxt, known = fw.plain({'what': 'ODD THING: a new sort of text (run x.py -Fix a)'})
    assert not known and s == 'A new sort of text' and nxt == fw.CO and fw.tidy('devy-a went') == 'devy-a went'   # an unknown one: its own words, without the tag and the command


def test_a_tab_loads_only_its_files():
    drawn = [s for _, _, secs in dt.TABS for s in secs]
    assert len(drawn) == len(set(drawn)) and set(drawn) - set(dt.CLIENT) == set(ks.SECTIONS) - {'head'}   # each section in one tab, none forgotten
    page = sr.format_supervise_html(_j(), parts=True)
    assert set(page['names']) == set(ks.SECTIONS)
    whole = sr.format_supervise_html(_j())
    assert all(f'id=sec-{s}' in whole for s in ('flags', 'now', 'timeline', 'done', 'runs', 'machine', 'trends', 'settings'))   # the one-file page holds every tab
    assert 'window.KC_THOUGHTS = {' in whole   # thoughts.js draws Running now
    assert all(f'data-tabp={k}' in whole for k, _, _ in dt.TABS)
    assert 'id=sec-ended' in whole
    none = sr.format_supervise_html(_j(stats={'days': [{'day': AT.strftime('%Y-%m-%d'), 'failed': 0}]}))
    assert 'no data on failed agents' in whole and 'no agent failed or crashed' in none and 'no data on failed agents' not in none   # nothing read is not none failed
    assert dt.files('now') == ['flags'] and '"machine":["machine"]' in dt.pick_js().replace(' ', '')


def test_needs_action():
    h = sr.page_helpers(_j())
    q = {'level': 'ACT', 'what': 'DECISION d-1: Deploy it? A yes, B no', 'action': 'ONE AskUserQuestion call'}
    html = dt.needs(h, [{'level': 'ACT', 'what': 'kit tests (full): 2 failure(s)', 'action': 'repair <it>'}, q], [], ['a <note>'], '')
    assert html.index('for your answer') < html.index('2 failed checks')   # the owner's question first, open
    assert len(re.findall(r"<details class='nf f ACT'[^>]* open>", html)) == 1 and 'AskUserQuestion' not in html and 'repair &lt;it&gt;' in html and '<note>' not in html
    assert 'Nothing needs action' in dt.needs(h, [], [], [], '')
    html = dt.needs(h, [{'level': 'WATCH', 'what': f'ODD {X}', 'action': X, 'who': X}], [{'level': 'INFO', 'what': f'auto-fixed: {X}'}], ['n1'], '')
    assert X not in html and '1 to know' in html and '2 notes' in html
    many = [{'level': 'WATCH', 'what': f'IN TEST UNTESTED t{i}: 5 h', 'group': 'tasks with no test run'} for i in (1, 2)]
    assert '2 tasks with no test run' in dt.needs(h, many, [], [], '')
    keys = lambda *fs: re.findall(r"data-k='([^']*)'", dt.needs(h, [{'level': 'WATCH', 'action': 'x', **f} for f in fs], [], [], ''))   # noqa: E731  N529: its fold, one key per item
    disk = lambda d, gb: {'what': f'DISK {d}: {gb} GB free', 'kind': 'DISK', 'who': 'coordinator'}   # noqa: E731
    orphan = lambda pid, m: {'what': f'SHELL ORPHAN pid {pid} of devy-1 (python x{pid}.py): owner finished, idle {m} min', 'kind': 'SHELL ORPHAN', 'who': 'devy-1', 'age': f'{m} min'}   # noqa: E731
    for a, b in ((disk('C', 5), disk('D', 5)), (orphan(4711, 9), orphan(4712, 9)), ({'what': 'SILENT FAILURE: tracker outbox grew to 3 write(s)'}, {'what': 'SILENT FAILURE: 4 new agent result error(s)'})):
        assert len(set(keys(a, b))) == 2, keys(a, b)
    assert keys(orphan(4711, 9)) == keys(orphan(4711, 14)) != []


def test_every_value_is_escaped(kit_env):
    j = _j(agents=[_agent(f'w{X} (workflow)', 60, run=f'w{X}', task='steps 1/2', doing=X, next=X), _agent(f'a{X} (devy)', 30, run=f'w{X}', area=X, doing=X, wait=X),
                   _agent(f'b{X} (devy)', 9, 5, run=f'r{X}', area=X)])
    h = sr.page_helpers(j)
    for html in (dt.time_line(h, j), dt.finished(h, j)):
        assert X not in html and '&lt;x&gt;' in html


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
    dl.update_dash_sections(('timeline',))
    assert got['boardLeft'] == ['s1']   # an old beat or no entry is no sign-off


def test_an_acknowledged_question_still_waits_for_the_owner(kit_env, monkeypatch):
    d = Path(dl.paths.kit_path('decisions', create=True))
    d.mkdir(parents=True, exist_ok=True)
    (d / 'dec-1.json').write_text(json.dumps({'id': 'dec-1', 'kind': 'decision', 'status': 'pending', 'blocking': True, 'question': 'Deploy it?', 'at': '2026-12-06T10:00:00Z'}), encoding='utf-8')
    (d / 'env-1.json').write_text(json.dumps({'id': 'env-1', 'kind': 'envfix', 'status': 'pending', 'question': 'Start it?', 'at': '2026-12-06T09:00:00Z'}), encoding='utf-8')
    seen = [{'level': 'ACT', 'what': 'ENV-FIX env-1 waiting 5 min: Start it?', 'kind': 'ENV-FIX'}, {'level': 'INFO', 'what': '1 acknowledged flag(s) hidden (supervise -Ack, 24 h)'}]   # the sweep left the question out
    got = supervise.dash_flags(_j(flags=seen))['flags']
    later = time.time() + 600
    monkeypatch.setattr(time, 'time', lambda: later)
    assert [f['what'][:14] for f in got if f['level'] == 'ACT'] == ['DECISION dec-1', 'ENV-FIX env-1 '] and got == supervise.dash_flags(_j(flags=seen))['flags']   # as of the sweep: the same bytes


ODD = 'aB3dE5fG7h' + 'J9kL1mN3pQ5r', '9f86d081884c7d65' + '9a2feaa0c55ad015', 'Zm9vYmFyMTIz' + 'NDU2Nzg5MGFi'   # made up; in two parts: the commit's secret scan
SECRETS = ['The password is tango river, I try it.', 'The password turned out to be sunflower.', 'I set the password field to "hunter2"', 'The PIN is 4821', 'I found the password. It is sunflower7.',
           'pw=sunflower', 'The creds: maya:sunflower', 'Logging in as maya / tango-river.', 'password sunflower works now', 'I type sunflower as the password.', 'DB_PASS is tango', 'my_password is tango', 'The access key is tangoriver',
           'The verification code 482 193 works', 'The token tangoriver works.', 'The PIN 482 opens it', 'login maya, tango river', 'The new password:\nsunflower tango river mountain', 'The API key lives in the vault.',
           'pass=sunflower', 'user/pass is maya/sunflower', 'secretKey is tango', 'The passwordHash is tango', 'The recovery code is tango', 'The 2FA code 482 works', 'CVV 123', 'The seed phrase is tango river', 'The pin: tango',
           'username maya, tango', 'the login for maya, tango river', 'bearer tango', 'session id tango', 'pswd tango', 'Cookie tango', 'The hash is tango', 'the auth header is tango',
           f'token: {ODD[1]} is in the header', f'The key {ODD[0]} works.', 'The login is maya.rao1', f'It sends {ODD[2]} now']
SECRETS += [f.format(v) for v in ('Sunflower#42', 'tango-river-42', ODD[0][:12]) for f in (
    'STRIPE_KEY: {}', 'stripe_key={}', '{{"key": "{}"}}', '{{"stripeKey": "{}"}}', 'dbPass={}', 'userpass={}', 'session_id={}', 'https://app.example.com/magic-link/{}', 'https://app.example.com/reset/{}', 'https://app.example.com/invite?sig={}')]
MASKED = {'DB_HOST=10.0.0.4 is set, so I go on.': '10.0.0.4', 'I call the customer on +91 98300 12345 now.': '98300', 'The card 4111 1111 1111 1111 was declined.': '4111', 'I mail maya.rao@example.com about it.': 'maya',
          'Phone:9830012345': '98300', 'Call 98300/12345 now': '98300', 'I open account 1234567 now.': '1234567', 'It is customer C-88213 again.': '88213', 'at 2026-12-29 4111 1111 1111 1111': '4111',
          'account #1234567': '1234567', 'account number is 1234567': '1234567', 'accounts 1234567 and 2345678': '2345678', 'customer: 88213': '88213', 'Card 4111–1111–1111–1111': '4111', 'No ' + '12' * 12: '1212'}
KEPT = ['The login failed because of a redirect, so I check the login page.', 'It returns code 404 here.', 'I cut 2 of 14 tokens.', "I'm keeping the contract as it is, so no new parameters get added.",
        'Two of 14 checks fail on 2026-12-29 at 09:30.', 'The branch bugfix/T4RKFLOW-7781-exportrace is behind.']


def test_a_thought_never_shows_a_secret():
    """Made-up values: doubtful ones drop the whole thought."""
    assert [t for t in SECRETS if th.clean(t)] == []
    assert [t for t, v in MASKED.items() if v in th.clean(t) or not th.clean(t)] == []
    assert [t for t in KEPT if th.clean(t) != t] == []
    assert th.clean('**Next** step:\n```\nSECRET=x1\n```\nI push `it`.') == 'Next step: I push it.'
    assert th.result('The new password:\nsunflower tango river mountain') == ''   # the line shown alone names no secret
    assert th.result('It is ready:\n```\npassword:\nsunflower tango river mountain\n```') == th.result('| a |\n' * 800 + 'password:\nsunflower tango river mountain') == ''
    assert th.result('```\nls\n```\nThe card page works on all browsers.') == 'The card page works on all browsers.' and th.result('```json\n{"verdict": "fail"}\n```') == 'Failed'
    t0 = time.time()
    th.clean('token ' * 9 + 'ab-' * 20000), th.clean('tokens ' + 'ab-' * 20000), th.clean('_' * 4000)
    assert time.time() - t0 < 2


def test_life_ends_with_the_transcript():
    now, row = 1e9, {'status': 'active'}
    end = lambda text='Done', killed=False, ago=5: {'end': {'at': datetime.datetime.fromtimestamp(now - ago, datetime.timezone.utc).isoformat(), 'text': text, 'killed': killed}}
    for st, r, still_min, dead, want in (
            ({}, row, 1, False, 'run'), ({}, row, 12, False, 'quiet'), ({}, row, 61, False, 'stopped'), ({}, row, 1, True, 'stopped'), ({}, {'status': 'left'}, 2, False, 'done'), ({}, {}, 1, False, 'run'),
            (end(), row, 0, False, 'done'),   # ended: gone at once, whatever its board row says (12-29: a finished one stood there for 7 h)
            (end(killed=True), row, 0, False, 'stopped'), (end('WAITING: the pipeline'), row, 30, False, 'wait'), (end('WAITING: the pipeline'), {'status': 'left'}, 30, False, 'done'),
            (end('WAITING: the pipeline', ago=7 * 3600), row, 420, False, 'done')):
        assert th.life(st, r, now, now - still_min * 60, dead)[0] == want, (st, r, still_min, dead)


@pytest.fixture
def crew(kit_env, tmp_path, monkeypatch):
    """A project folder of made-up transcripts: say(agent, *content blocks, stop=, ago=) appends one record."""
    monkeypatch.setenv('KIT_TRANSCRIPTS', str(tmp_path / 'tr'))
    monkeypatch.setattr(th, '_A', {})
    monkeypatch.setattr(th, '_G', {})
    monkeypatch.setattr(th, '_AT', {'look': 0.0, 'last': 0.0, 'said': None, 'saidAt': 0.0})
    now = time.time()

    def say(name, *blocks, stop=None, ago=0, role='assistant', wf='', job='fix: the Approve card', ses='s1', kind='devy'):
        d = tmp_path / 'tr' / ses / 'subagents' / wf
        d.mkdir(parents=True, exist_ok=True)
        f = d / f'agent-{name}.jsonl'
        f.with_name(f'agent-{name}.meta.json').write_text(json.dumps({'agentType': kind, 'description': job}), encoding='utf-8')
        at = datetime.datetime.fromtimestamp(now - ago, datetime.timezone.utc).isoformat().replace('+00:00', 'Z')
        with open(f, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps({'type': role, 'timestamp': at, 'message': {'content': list(blocks), 'stop_reason': stop}}) + '\n')
        os.utime(f, (now - ago, now - ago))
        return f
    say.now = now
    return say


def test_running_from_the_transcripts(crew, monkeypatch):
    think, step = lambda t: {'type': 'thinking', 'thinking': t}, {'type': 'tool_use', 'id': 't1', 'name': 'Bash', 'input': {'command': 'cat secret.txt', 'description': 'Run the tests'}}
    ask = 'area: the web app only, no other\nUse sunflower tango river mountain.\nThat is the password. Then you test the card page. It must open the card page.'
    f = crew('a', {'type': 'text', 'text': ask}, role='user', ago=40)
    crew('a', think('I read the card first.'), ago=30)
    crew('a', think(''), {'type': 'text', 'text': 'I start.'}, step, ago=20)
    crew('b', {'type': 'text', 'text': '[Workflow harness x]\nThe frame and its rules stand here for all.'}, role='user', wf='workflows/w1', ago=10)
    crew('b', step, wf='workflows/w1', ago=9)   # no words yet: its step's description
    crew('c', {'type': 'text', 'text': json.dumps({'verdict': 'pass', 'summary': 'The card opens.'})}, stop='end_turn', ago=3)
    crew('d', think('Old.'), ago=4 * 3600)
    r = th.running(crew.now)
    a, b = sorted(r['agents'], key=lambda x: x['id'])
    assert (a['name'], a['src'], [w['text'] for w in a['words']], a['state']) == ('Fix: the Approve card', 'thought', ['I read the card first.'], 'run') and a['busy'] == int((crew.now - 20) * 1000)
    assert (b['src'], b['words'][0]['text']) == ('step', 'Run the tests') and 'secret.txt' not in json.dumps(r)
    assert [(d['id'], d['state'], d['result']) for d in r['done']] == [('agent-c', 'done', 'Passed · The card opens.')]
    pos = th._A[os.path.normpath(f)]['st']['pos']
    crew('a', think('Now I change the button.'))
    crew('a', {'type': 'tool_result', 'tool_use_id': 't1', 'content': 'x' * 300000}, role='user')   # one record bigger than the first read
    crew('a', think('The password is tango river.'))
    a = next(x for x in th.running(crew.now + 3)['agents'] if x['id'] == 'agent-a')
    assert [w['text'] for w in a['words']] == ['Now I change the button.', 'I read the card first.'] and 'busy' not in a and th._A[os.path.normpath(f)]['st']['pos'] > pos   # only the new lines were read
    crew('a', {'type': 'text', 'text': 'The card works again.'}, stop='end_turn')
    r = th.running(crew.now + 6)
    assert [x['id'] for x in r['agents']] == ['agent-b'] and {x['id'] for x in r['done']} == {'agent-a', 'agent-c'}
    p = th.panel('agent-a', crew.now + 6)
    monkeypatch.setattr('_kit.host.mr_link', lambda r: {'text': r, 'url': r})
    for pw in ('tango-river', 'p@ss', 'p/w'):
        assert [x['url'] for x in th._links(f'see https://maya:{pw}@git.example.com/g/r/-/merge_requests/12')] == ['https://git.example.com/g/r/-/merge_requests/12']
    assert p['task'] == 'It must open the card page.'
    assert th.panel('agent-b', crew.now + 6)['task'] == ''
    assert p['result'] == 'The card works again.' and len(p['words']) == 2 and th.panel('agent-x', crew.now + 6) is None


def test_the_cells_of_a_run(crew):
    """A slot counts the steps of the run's agents, the ended too; a long step fills the slots it ran through; no secret in a cell."""
    use = lambda i, d: {'type': 'tool_use', 'id': i, 'name': 'Bash', 'input': {'command': 'cat secret.txt', 'description': d}}
    back = lambda i, **k: {'type': 'tool_result', 'tool_use_id': i, 'content': 'x', **k}
    ended = crew('b', use('b1', 'Read the card'), ago=2000)
    crew('b', {'type': 'text', 'text': json.dumps({'verdict': 'fail', 'summary': 'The password is hunter2'})}, stop='end_turn', ago=1990)
    f = crew('a', use('1', 'Run | the tests'), ago=5000)
    crew('a', back('1', is_error=True), role='user', ago=2000)
    crew('a', use('2', 'The password is hunter2'), ago=1)
    dead = crew('c', use('c1', 'Wait for it'), ago=6000)
    crew('c', {'type': 'text', 'text': '{"role": "devy"}'}, ago=5900)
    for x, n in ((f, 'devy-a'), (ended, 'devy-b'), (dead, 'devy-reset-password-hunter2')):
        _boarded(x, crew.now, 'pair-run', n, 5100)
    r = th.running(crew.now)
    g, at = r['tree'][0]['groups'][0], lambda ago: str(int((crew.now - ago) // th.SLOT))
    assert g['agents'] == ['agent-a'] and g['blind'] == 0 and sum(c['n'] for c in g['heat'].values()) == 4
    assert {at(5000), at(4000), at(3000), at(2000), at(0)} <= set(g['heat'])   # between its start and its end no record was written
    by = [b for c in g['heat'].values() for b in c['by']]
    first = min((b for b in by if 'devy-a' in b['name']), key=lambda b: b['at'])
    assert first['end'] > first['at'] and not any(b['end'] > (crew.now - 5000) * 1000 for b in by if 'devy-' not in b['name'])   # c died in its step: no work after it
    assert not any('role' in b['step'] for b in by)
    assert next(b['step'] for b in g['heat'][at(3000)]['by']) == 'Run, the tests' and sum(b['bad'] for c in g['heat'].values() for b in c['by']) == 1
    assert any('devy-b' in b['name'] for c in g['heat'].values() for b in c['by'])
    assert 'hunter2' not in json.dumps([r['tree'], [[d['who'], d['result']] for d in r['done']]]) and 'secret.txt' not in json.dumps(r)
    assert r['ended'] == {'failed': 1, 'stopped': 1} and r['done'][0]['out'] == 'failed'
    x = {'id': 'x', 'name': 'reset-password-hunter2'}
    th.heat([x], crew.now)
    assert x['tip'] == 'Run'   # a run's name is masked in the popover too


def test_a_cell_names_the_rest_for_the_filter(crew, monkeypatch):
    use = lambda i, d: {'type': 'tool_use', 'id': i, 'name': 'Bash', 'input': {'command': 'x', 'description': d}}
    b, a = crew('b', use('b1', 'Read the card'), ago=2000), crew('a', use('1', 'Run the tests'), ago=2000)
    for x, n in ((a, 'devy-a'), (b, 'devy-b')):
        _boarded(x, crew.now, 'pair-run', n, 2100)
    monkeypatch.setattr(th, 'NAMED', 1)
    c = th.running(crew.now)['tree'][0]['groups'][0]['heat'][str(int((crew.now - 2000) // th.SLOT))]
    assert c['more'] == 1 and len(c['by']) == 1 and len(c['also']) == 1 and {'devy-a', 'devy-b'} == {n[-7:-1] for n in [c['by'][0]['name']] + c['also']}


def test_how_an_agent_ended():
    for text, want in (('{"verdict": "fail"}', 'failed'), ('{"status": "blocked"}', 'blocked'), ('{"verdict": "pass", "failed": 0}', 'done'), ('BLOCKED, not merged.', 'blocked'), ('**Failed**: two checks', 'failed'),
                       ('Failed tests are fixed now.', 'done'), ('**Fail at 2cd44cdb3: 2 blocking**', 'failed'), ('Fail at `2cd44cdb3`: 2 blocking', 'failed'), ('Fail at login is fixed', 'done'), ('BLOCKING findings: none', 'done'), ('{"result": "Failed tests are fixed"}', 'done'), ('{"result": "fail"}', 'failed'), ('{"status": "error"}', 'failed'), ('', 'done'),
                       ('**Verdict: FAIL** at 2cd44, with 3 findings', 'failed'), ('Verdict: blocking findings none', 'done'), ('Result: failed', 'failed'), ('Result: FAILED 3 of 9', 'failed'),
                       ('Result: failed tests are fixed', 'done'), ('Status: Blocked - no login', 'blocked'), ('{"result": "Failed - two checks"}', 'failed')):
        assert th.outcome('done', text) == want, text
    for text in ('WAITING: the pipeline', '**WAITING: checks failed?**'):   # its turn ended, its work did not
        assert th.outcome('done', text) == 'waited' and th.outcome('stopped', text) == 'stopped'
    assert th.outcome('stopped', '{"verdict": "pass"}') == 'stopped'


def _boarded(f, now, wave, agent, joined, contracts='', **k):
    d = Path(th.paths.kit_path('board'))
    d.mkdir(parents=True, exist_ok=True)
    at = datetime.datetime.fromtimestamp(now - joined, datetime.timezone.utc).isoformat().replace('+00:00', 'Z')
    b = d / f'{agent}-{int(joined)}.json'
    b.write_text(json.dumps({'agent': agent, 'type': agent.split('-')[0], 'run': wave, 'joined': at, 'transcript': str(f), 'contracts': contracts, 'status': 'working', **k}), encoding='utf-8')
    return b


def test_the_running_list_is_the_runs_tabs_tree(crew, tmp_path, monkeypatch):
    t, w = crew.now, {'type': 'thinking', 'thinking': 'I look at the card.'}
    brief = tmp_path / 'wave-brief.contracts.md'
    brief.with_name('wave-brief.md').write_text('# Wave brief: wave-brief, 2026-12-29\n', encoding='utf-8')
    brief.with_name('wave-brief.owner.md').write_text('# Plan: driver rules and waiting time\n', encoding='utf-8')
    gone = _boarded(crew('x', w, ago=5 * 3600), t, 'tms-stops', 'devy-first', 9000, str(brief))
    _boarded(crew('a', w, ago=9), t, 'tms-stops', 'devy-a', 500)
    _boarded(crew('b', {'type': 'text', 'text': 'WAITING: the pipeline'}, stop='end_turn', ago=8), t, 'tms-stops', 'devy-b', 600)
    _boarded(crew('p', w, ago=7), t, 'pair-run', 'devy-p', 700)
    _boarded(crew('q', w, ago=7), t, 'pair-run', 'devy-q', 650)
    pair = _boarded(crew('n', w, ago=5 * 3600), t, 'left-run', 'devy-n', 680)
    _boarded(crew('m', w, ago=7), t, 'left-run', 'devy-m', 660)
    _boarded(crew('one', w, ago=7), t, 'one-job', 'devy-one', 9900)   # a lone builder, the oldest of all: no run of its own
    _boarded(crew('k', w, ago=6, kind='kitty'), t, 'kitty-7', 'kitty-k', 400)
    _boarded(crew('r', w, ago=6, kind='revy'), t, 'kitty-7', 'revy-1', 300)   # its reviewer stands by it
    _boarded(tmp_path / 'tr' / 's1.jsonl', t, 'one-job', 'coordinator-1', 9950)   # the session's own row makes no run
    crew('d', w, ago=6, kind='opsy')   # no board row
    odd = _boarded(crew('u', w, ago=6), t, 'odd', 'devy-u', 100, str(brief))   # a stamp nobody can read
    odd.write_text(json.dumps({**json.loads(odd.read_text(encoding='utf-8')), 'joined': 'soon'}), encoding='utf-8')
    _boarded(crew('z', w, ago=6, ses='s2'), t, 'one-job', 'devy-z', 200)
    live = Path(th.paths.kit_path('live-sessions'))
    live.mkdir(parents=True, exist_ok=True)
    (live / 's1.json').write_text(json.dumps({'name': 'codebase-ed', 'started': '2026-12-01T00:00:00Z'}), encoding='utf-8')
    (live / 's2.json').write_text(json.dumps({'name': 'password is hunter2', 'started': '2026-12-02T00:00:00Z'}), encoding='utf-8')
    shape = lambda r: [(s['name'], [(g['name'], g['run'], [i[6:] for i in g['agents']]) for g in s['groups']]) for s in r['tree']]
    r = th.running(t)
    first = shape(r)
    assert first == [('codebase-ed', [('Driver rules and waiting time', 'tms-stops', ['a', 'b']), ('Pair run', 'pair-run', ['p', 'q']), ('Left run', 'left-run', ['m']), ('Build', '', ['one', 'u']), ('Kit', '', ['k', 'r']), ('Deploy', '', ['d'])]),
                     ('s2', [('Build', '', ['z'])])]
    assert r['tree'][0]['groups'][0]['since'] == int((t - 9000) * 1000)
    gone.unlink()
    pair.unlink()   # the row with the brief and one of a pair leave, others think on: name, place and order stay
    monkeypatch.setitem(th._AT, 'look', 0.0)
    crew('q', w)
    crew('a', w)
    assert shape(th.running(t + 3)) == first
    crew('p', {'type': 'text', 'text': 'WAITING: the review'}, stop='end_turn')
    assert shape(th.running(t + 6))[0][1][1] == ('Pair run', 'pair-run', ['q', 'p'])   # only a change of state moves a row


def test_a_run_that_asks_the_owner_says_so(crew):
    """Open questions of the run or of its agent count; an answered one, an FYI, an environment fix and another run's do not."""
    w = {'type': 'thinking', 'thinking': 'I look at the card.'}
    for n, run in (('a', 'pair-run'), ('b', 'pair-run'), ('one', 'one-job')):
        _boarded(crew(n, w, ago=7), crew.now, run, f'devy-{n}', 700)
    d = Path(th.paths.kit_path('decisions'))
    d.mkdir(parents=True, exist_ok=True)
    ask = lambda i, agent, run, **k: (d / f'{i}.json').write_text(json.dumps({'id': i, 'agent': agent, 'run': run, 'status': 'pending', 'blocking': True, **k}), encoding='utf-8')
    ask('1', 'coordinator', 'pair-run')
    ask('2', 'devy-a', 'pair-run')
    ask('3', 'devy-one', 'one-job')   # a lone agent has no run of its own on the page
    ask('4', 'coordinator', '')
    ask('9', 'coordinator', 'one-job')
    ask('10', 'devy-one', '')
    ask('5', 'devy-b', 'pair-run', status='answered', answer='A')
    ask('6', 'devy-b', 'pair-run', blocking=False)
    ask('7', 'devy-b', 'pair-run', kind='envfix')
    ask('8', 'devy-one', 'old-job')
    assert [(g['name'], g['asks']) for g in th.running(crew.now)['tree'][0]['groups']] == [('Pair run', 2), ('Build', 3)]


def test_a_runs_name_in_words(crew, monkeypatch):
    rt = Path(th.paths.kit_path('runtime'))
    (rt / 'briefs').mkdir(parents=True, exist_ok=True)
    head = lambda text: (rt / 'briefs' / 'n.md').write_text(f'# {text}\n', encoding='utf-8')
    head('Plan: driver rules')
    for c in ('briefs/n', f'{rt.name}/briefs/n', f'{rt.parent.name}/{rt.name}/briefs/n', str(rt / 'briefs' / 'n')):   # from the kit, from the workspace, whole
        assert th._title({'contracts': c + '.contracts.md'}) == ('' if c == 'briefs/n' else 'Driver rules'), c
    head('Plan for the staging password: hunter2 on the box')
    assert th._title({'contracts': str(rt / 'briefs' / 'n.contracts.md')}) == ''
    head('Plan: call 9876543210 for the rules')
    assert '98765' not in th._title({'contracts': str(rt / 'briefs' / 'n.contracts.md')})
    from bossy.lib import usage
    monkeypatch.setitem(usage._LAUNCH, 'recs', [])
    monkeypatch.setitem(usage._LAUNCH, 'at', crew.now + 99)
    w = {'type': 'thinking', 'thinking': 'I look at the card.'}
    old = crew('o', w, wf='workflows/wf_1', ago=660)   # the older one is quiet: it stands second
    crew('n', w, wf='workflows/wf_1', ago=5)
    group = lambda n: next((g['name'], g['run'], g['since']) for g in th.running(crew.now + n)['tree'][0]['groups'])
    assert group(0)[:2] == ('Workflow', 'wf_1')
    def named(n, run, mandate):   # its launch record comes after the first look
        usage._LAUNCH['recs'] = [{'run': run, 'wfDir': 'D:/x/workflows/wf_1/', 'args': {'mandate': mandate}, 'script': 'buildy.js'}]
        th._G.clear()
        return group(n)
    usage._LAUNCH['recs'] = [{'run': '', 'wfDir': 'D:/x/workflows/wf_1/', 'args': {'mandate': 'use the key: zebrablue for staging'}}]
    assert group(3)[0] == 'Workflow'
    usage._LAUNCH['recs'][0]['args']['mandate'] = 'Build the driver rules'
    a = th._A[os.path.normpath(old)]
    a['born'] -= 600
    name, _, since = group(6)
    assert name == 'Build the driver rules' and since == int(a['born'] * 1000)
    assert named(9, 'tms-money', 'money')[0] == 'Tms money'
    assert named(12, 'password-is-hunter2', 'money')[0] == named(15, 'a8Kd92Lm-3Nq7Rt5V-x1Zb6Yc4', 'money')[0] == 'Workflow'   # judged with its dashes
    assert named(18, 'tms-money', 'move the money page ' * 10)[0] == 'Tms money'
    name = named(21, '', 'move the money page ' * 10)[0]
    assert name.startswith('Move the money page') and name.endswith('page …') and len(name) <= 82


@pytest.mark.real
def test_the_tree_folds_filters_and_keeps_its_rows(tmp_path):
    """thoughts.js in a real Chrome: the Runs tab's fold with its memory, a folded group's newest thought, the filter over the groups, rows that stay the same element."""
    from bossy.lib import dash_page as dp, supervise_stats as ss
    from pokey.lib import browser as b, engine_playwright as ep
    if not b.CHROME:
        pytest.skip('never here: no Chrome')
    now = int(time.time() * 1000)
    stamp = lambda ago: datetime.datetime.fromtimestamp(now / 1000 - ago, datetime.timezone.utc).isoformat().replace('+00:00', 'Z')
    ag = lambda i, kind, ago: {'id': i, 'name': f'Job {i}', 'kind': kind, 'agent': f'devy-{i}', 'run': 'r1', 'since': now, 'state': 'run', 'at': now, 'src': 'thought', 'words': [{'at': stamp(ago), 'text': f'{i} thinks {ago}'}]}
    end = lambda i, out, res: {'id': i, 'name': f'Job {i}', 'kind': 'Build', 'agent': f'devy-{i}', 'run': 'r1', 'since': now - 120000, 'at': now, 'state': 'done', 'out': out, 'result': res}
    cell = {str(now // 900000): {'n': 4, 'more': 0, 'by': [{'name': 'Job a (devy-a)', 'n': 4, 'bad': 1, 'at': now - 60000, 'end': now, 'step': 'Run the <b>tests</b>'}]}}
    j = {'now': now, 'on': True, 'last': now, 'slot': 900000, 'slots': 12, 'ended': {'done': 1, 'failed': 1}, 'done': [end('y', 'failed', 'Failed · 2 findings'), end('z', 'done', '')], 'agents': [ag('a', 'Build', 9), ag('b', 'Review', 5), ag('c', 'Kit', 7)],
         'tree': [{'id': 'nw-s', 'name': 'codebase-ed', 'groups': [{'id': 'nw-s-r-r1', 'name': 'Driver rules ' + 'and a long name ' * 14, 'run': 'r1', 'since': now - 60000, 'asks': 1, 'agents': ['a', 'b'], 'heat': cell, 'blind': now - 7200000, 'tip': 'Driver rules'}, {'id': 'nw-s-k-Kit', 'name': 'Kit', 'run': '', 'since': None, 'agents': ['c']}]}]}
    page = (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><style>{dp.PAGE_CSS}{ss.STATS_CSS}{dp.THOUGHTS_CSS}</style><main class=wrap><input id=q><details class=sec id=sec-now open><summary>x<span class=cnt></span></summary>"
            f"<div class=bd><p class=thn></p><div class='thl rtl'></div></div></details><details class=sec id=sec-ended open hidden><summary>y<span class=cnt></span></summary><div class=bd><div class=thd></div></div></details><details class=sec id=sec-know><summary><h3>z</h3></summary><div class=bd><p class=f>Zulu</p></div></details></main><script>{ss.STATS_JS}</script><script>{ss.popover_js()}</script><script>{dl.LZ_JS}</script><script>{dp.client_js('thoughts')}</script>")
    br = ep.playwright().chromium.launch(executable_path=b.CHROME, headless=True)
    try:
        p = br.new_page(viewport={'width': 390, 'height': 800})
        errs = []
        p.on('pageerror', lambda e: errs.append(str(e)))
        p.route('**/*', lambda r: r.fulfill(json=j) if '/api/running' in r.request.url else r.fulfill(body=page, content_type='text/html'))
        p.goto('http://now.test/')
        p.wait_for_selector('.thx:visible')
        seen = lambda: p.eval_on_selector_all('.thl .thr', "xs => xs.filter(x => x.getClientRects().length).map(x => x.querySelector('b').textContent)")
        chips = lambda: p.eval_on_selector_all('.thl .tha .chip', 'xs => xs.map(x => !x.hidden)')
        folds = lambda: p.eval_on_selector_all('.thl .rtg', "xs => xs.map(x => x.getAttribute('aria-expanded'))")
        assert seen() == [] and folds() == ['true', 'false', 'false'] and p.locator('.thx:visible').all_text_contents() == ['b thinks 5', 'c thinks 7']   # each run folded, its session open
        assert p.locator('.thl .ths').all_text_contents() == ['2 working', 'needs you', '1 working']
        p.locator('.rtg').nth(1).press('Enter')
        p.locator('.rtg').nth(2).press('Enter')
        assert seen() == ['Job a', 'Job b', 'Job c'] and chips() == [True, True, False]   # the kind only where kinds differ
        for wide in (1300, 900, 360):
            p.set_viewport_size({'width': wide, 'height': 800})
            assert p.evaluate("document.documentElement.scrollWidth <= innerWidth && [...document.querySelectorAll('.thl, .thl .rgh, .thl .gn')].every(x => x.scrollWidth <= x.clientWidth + 1)"), wide
        p.evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")   # the last resize event hides a popover
        assert not p.locator('.thx').first.is_visible()
        tip = lambda: p.inner_text('#tip') if p.locator('#tip').is_visible() else ''
        p.locator('.thh').focus()   # the newest cell first, then the arrows
        assert all(x in tip() for x in ('Job a (devy-a)', 'Run the <b>tests</b>', '4 steps, 1 failed', '1 min'))
        p.keyboard.press('ArrowLeft')
        assert 'No work in this time' in tip()
        p.keyboard.press('Home')
        assert 'older work was not read' in tip()
        p.keyboard.press('Escape')
        p.locator('.the i.failed').click()
        assert '2 findings' in tip() and p.locator('.the i.failed').inner_text() == '✕'
        p.keyboard.press('Escape')
        assert p.inner_text('#sec-ended .cnt') == '(2 · 1 failed)' and p.locator('.thf .chip').all_text_contents() == ['Failed', 'Done']
        p.locator('.thr').nth(1).focus()
        j['agents'][0].update(state='wait', waits='the review')
        j['tree'][0]['groups'][0]['agents'] = ['b', 'a']
        p.wait_for_function("document.querySelector('.thr b').textContent === 'Job b'")
        assert p.evaluate("document.activeElement.matches('.thr') && document.activeElement.querySelector('b').textContent") == 'Job b'   # a neighbour's move keeps the focus
        j['agents'][0]['state'] = 'run'
        j['tree'][0]['groups'][0]['agents'] = ['a', 'b']
        p.wait_for_function("document.querySelector('.thr b').textContent === 'Job a'")
        j['agents'].append(ag('n', 'Deploy', 3))   # a new run comes folded, the open ones stay
        j['tree'][0]['groups'].append({'id': 'nw-s-k-Deploy', 'name': 'Deploy', 'run': '', 'since': None, 'agents': ['n']})
        p.wait_for_function("document.querySelectorAll('.rtg').length === 4")
        assert folds() == ['true', 'true', 'true', 'false'] and seen() == ['Job a', 'Job b', 'Job c'] and p.locator('.thx:visible').all_text_contents() == ['n thinks 3']
        j['agents'][3].update(state='wait', waits='your answer', at=now + 1000)
        p.wait_for_function("[...document.querySelectorAll('.thx')].some(x => x.getClientRects().length && x.textContent === 'Waiting for: your answer')")
        j['agents'].pop()
        j['tree'][0]['groups'].pop()
        p.wait_for_function("document.querySelectorAll('.rtg').length === 3")
        p.evaluate("window.rowC = [...document.querySelectorAll('.thr')][2]")
        p.click('text=Driver rules')
        assert seen() == ['Job c'] and p.locator('.thx:visible').all_text_contents() == ['b thinks 5']
        j['agents'][0]['words'].insert(0, {'at': stamp(1), 'text': 'a thinks again'})
        p.wait_for_function("[...document.querySelectorAll('.thx')].some(x => x.getClientRects().length && x.textContent === 'a thinks again')")   # it stays alive, and folded
        assert seen() == ['Job c'] and p.evaluate("rowC === [...document.querySelectorAll('.thr')][2]")
        p.reload()
        p.wait_for_selector('.thx:visible')
        assert seen() == ['Job c'] and p.get_attribute('.thl .rgg .rgg .rtg', 'aria-expanded') == 'false'
        p.evaluate("document.documentElement.classList.add('flq')")   # the page's own filter sets it
        p.fill('#q', 'driver rules')
        assert seen() == ['Job a', 'Job b'] and not p.locator('text=Kit').first.is_visible()   # a group's name finds its rows, the folded one opens
        assert folds()[1] == 'true'
        p.fill('#q', '')
        assert folds() == ['true', 'false', 'true']   # and folds again with the filter's end
        p.fill('#q', 'driver rules')
        p.click('text=Driver rules')   # the filter opened it: a click shuts it, for good
        assert seen() == [] and folds()[1] == 'false'
        p.fill('#q', '')
        assert seen() == ['Job c'] and folds()[1] == 'false'
        p.fill('#q', 'pelican')
        for text, rows in (('the pelican', ['Job a']), ('a heron', []), ('the pelican', ['Job a'])):   # a match that a poll brings opens its run
            j['agents'][0]['words'] = [{'at': stamp(1), 'text': text}]
            p.wait_for_function("t => document.querySelector('.thr .thm').textContent === t", arg=text)
            assert seen() == rows and folds()[1] == str(bool(rows)).lower(), text
        p.click('text=Driver rules')
        p.wait_for_timeout(3300)
        assert seen() == []   # shut by hand: no poll opens it
        p.fill('#q', '')
        know = lambda q: (p.fill('#q', q), p.evaluate("document.getElementById('sec-know').open"), p.locator('#sec-know .thq:visible').all_inner_texts())[1:]
        assert [know(q) for q in ('zulu', 'nobody', '')] == [(True, []), (False, []), (False, [])]   # a fold the filter opened shuts with its last match
        p.click('#sec-know>summary')
        assert know('nobody') == (True, ['No match for “nobody”: 1 hidden.']) and know('') == (True, [])   # one opened by hand stays, and says so
        assert not errs
    finally:
        br.close()


@pytest.mark.real
def test_a_refresh_keeps_the_filters_and_a_slash_stays_in_its_box():
    """dash_page.PAGE_JS in a real Chrome: Settings chips, column sort and the Performance row filter outlive a reload; '/' typed in a text box stays there."""
    from bossy.lib import dash_page as dp
    from pokey.lib import browser as b, engine_playwright as ep
    if not b.CHROME:
        pytest.skip('never here: no Chrome')
    row = lambda k, n: f"<tr data-k={k} data-f='s:{k}'><td>{k}</td><td>{n}</td></tr>"
    page = (f"<!doctype html><meta charset=utf-8><style>[hidden],.sx,.fo{{display:none}}</style><header class=top></header><span id=age data-at=2026-12-31T10:00:00Z></span><span id=nx data-dn=1 data-due=x data-tail='' data-tz=''></span>"
            f"<button id=tt>t</button><button id=ar>a</button><input id=q><p id=nm hidden></p><i data-ft='#perf' data-fv=x role=button tabindex=0>only x</i>"
            f"<div id=perf><p class=fclr hidden><b></b><button>clear</button></p><p data-fk=x>row x</p><p data-fk=y>row y</p></div>"
            f"<button data-sf='s:aa' aria-pressed=false>A</button><button data-sf='s:bb' aria-pressed=false>B</button><button data-sfx hidden>clear all</button>"
            f"<div class=tgs><input id=tgq><textarea></textarea><button class=tgb id=t1 aria-controls=p1>T</button><div class=tgp id=p1 data-t=t1><table><thead><tr><th aria-sort=none><button class=tks>K</button></th>"
            f"<th aria-sort=none><button class=tks>N</button></th></tr></thead><tbody>{row('aa', 3)}{row('bb', 1)}{row('cc', 2)}</tbody></table></div></div><script>window.KC_TAB='x';{dp.PAGE_JS}</script>")
    br = ep.playwright().chromium.launch(executable_path=b.CHROME, headless=True)
    try:
        p, errs = br.new_page(), []
        p.on('pageerror', lambda e: errs.append(str(e)))
        p.route('**/*', lambda r: r.fulfill(body=page, content_type='text/html'))
        p.goto('http://keep.test/')
        rows = lambda: p.eval_on_selector_all('tbody tr', "xs => xs.filter(x => x.getClientRects().length).map(x => x.dataset.k)")
        p.click('.tks >> nth=1')
        p.click('.tks >> nth=1')   # largest first
        p.click("[data-sf='s:aa']")
        p.click("[data-sf='s:bb']")
        p.click('text=only x')
        want = lambda: (rows(), p.get_attribute('th >> nth=1', 'aria-sort'), p.locator('[data-sfx]').is_visible(), p.get_attribute("[data-sf='s:bb']", 'aria-pressed'), p.locator('text=row y').is_visible())
        assert want() == (['aa', 'bb'], 'descending', True, 'true', False)
        p.reload()
        assert want() == (['aa', 'bb'], 'descending', True, 'true', False)
        p.click('[data-sfx]')
        p.click('.fclr button')
        p.reload()
        assert want() == (['aa', 'cc', 'bb'], 'descending', False, 'false', True)
        for box in ('#tgq', 'textarea', '#q'):
            p.focus(box)
            p.keyboard.type('a/b')
            assert p.input_value(box) == 'a/b', box
            p.fill(box, '')
        p.evaluate('document.activeElement.blur()')
        p.keyboard.press('/')
        assert p.evaluate('document.activeElement.id') == 'q' and p.input_value('#q') == '' and not errs, errs
    finally:
        br.close()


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


def test_a_review_that_found_problems_did_not_fail(crew):
    for n, kind in (('r', 'revy'), ('d', 'devy')):
        crew(n, {'type': 'text', 'text': '{"verdict": "fail", "summary": "Two holes."}'}, stop='end_turn', ago=5, kind=kind)
    crew('b', {'type': 'text', 'text': '{"verdict": "blocked"}'}, stop='end_turn', ago=5, kind='revy')
    r = th.running(crew.now)
    by = {d['id']: d for d in r['done']}
    assert r['ended'] == {'found': 1, 'failed': 1, 'blocked': 1} and by['agent-r']['result'] == 'Found problems · Two holes.' and by['agent-d']['result'].startswith('Failed')
    assert "found: ['warn'" in (KITLIB / 'bossy' / 'lib' / 'thoughts.js').read_text(encoding='utf-8')


def test_the_live_count_holds_the_agents_without_a_board_row(crew):
    step = {'type': 'tool_use', 'id': 't', 'name': 'Bash', 'input': {'command': 'x', 'description': 'Run'}}
    a = crew('a', step, ago=5)
    crew('b', step, ago=1800, kind='revy')   # a long step
    c = crew('c', step, ago=5)
    c.write_text(json.dumps({'type': 'assistant', 'message': {'role': 'assistant', 'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': 'Done.'}]}}, separators=(',', ':')) + '\n', encoding='utf-8')   # ended, as the harness writes it
    crew('d', step, ago=2 * 3600)
    names = th.at_work([{'agent': 'devy-a', 'transcript': str(a)}, {'agent': 'opsy-1'}], crew.now)
    assert names == ['devy-a', 'opsy-1', 'revy']
    html = sr.format_supervise_html(_j(boardLive=[{'agent': 'devy-a'}], agentsLive=names), parts=True, only=('machine',))['secs']['machine']
    assert re.search(r'>3 / \d+<', html), html[:2000]


def test_performance_says_no_data_when_there_is_none(crew):
    say = lambda days: sr.format_supervise_html(_j(stats={'days': days}), parts=True, only=('trends',))['secs']['trends']
    day = AT.strftime('%Y-%m-%d')
    assert 'all green' not in say([]) and 'no data on failed agents' in say([])
    assert 'no agent failed or crashed' in say([{'day': day, 'failed': 0, 'left': 4}]) and '2 agents failed or crashed' in say([{'day': day, 'failed': 2, 'left': 4}])


def test_each_settings_button_counts_the_rows_it_leaves():
    from bossy.lib import settings_edit as se
    rows = {'a': {'k': 'a', 'a': 'dev', 'c': 'a'}}
    drawn = [{'key': 'a', 'f': 'a:dev kd: c:a ly:machine'}, {'key': 'a', 'ctx': 'web', 'f': 'a:dev kd: c:a'}, {'key': 'gone', 'f': ''}]
    got = dict(re.findall(r"data-sf='([^']+)'.*?<small>(\d+)</small>", se.filter_chips(drawn, rows)))
    assert got == {'a:dev': '2', 'c:a': '2', 'ly:machine': '1'} and se.filter_chips([], {}) is None


@pytest.mark.real
def test_an_opened_line_and_a_typed_setting_stay(tmp_path):
    """N529: an opened line folded when its count or age moved. N526: a typed value was lost on a refused save, a sort and another tab."""
    from bossy.lib import settings_edit as se, supervise_stats as ss
    from pokey.lib import browser as b, engine_playwright as ep
    if not b.CHROME:
        pytest.skip('never here: no Chrome')
    line = lambda n, key='': f"<details class=nf{key}><summary>Agent waits {n} min</summary><p>x</p></details>"   # noqa: E731
    said, sent = {'n': 5, 'status': 'refused', 'at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}, []
    rows = ''.join(f"<tr data-k={k}><td>{k}</td><td class='tv tve' tabindex=0>{v}</td></tr>" for k, v in (('a.text', 'old'), ('c.sec', '30'), ('b.list', 'x')))
    setx = json.dumps({'org': '', 'edits': {}, 'rows': [{'k': 'a.text', 'v': 'old', 'd': 'old', 'ct': 'text', 'b': 'text', 't': 'user', 'ly': 'user'}, {'k': 'b.list', 'v': ['x'], 'd': [], 'ct': 'chips', 'b': 'list', 't': 'user'}, {'k': 'c.sec', 'v': 30, 'd': 30, 'u': 's', 'ct': 'duration', 'b': 'number', 't': 'user', 'ly': 'user'}]})
    sort = "document.addEventListener('click',function(e){if(e.target.closest('.tks')){var t=document.querySelector('tbody');[].slice.call(t.rows).map(function(r){return r.cells[1].textContent&&r}).reverse().forEach(function(r){t.appendChild(r)})}})"
    page = lambda: (f"<!doctype html><meta charset=utf-8><div id=s1>{line(said['n'])}{line(said['n'], ' data-k=STUCK')}</div><table class=tkt><thead><tr><th><button class=tks>k</button><th>v</thead><tbody>{rows}</tbody></table>"   # noqa: E731
                    f"<script type=application/json id=setx>{setx}</script><script type=application/json id=setxk>{{\"tok\":\"t\",\"build\":\"b\",\"exp\":1}}</script><script>{ss.STATS_JS}</script><script>{sort}</script><script>{se.edit_js()}</script>")
    br = ep.playwright().chromium.launch(executable_path=b.CHROME, headless=True)
    try:
        p = br.new_page()
        errs = []
        p.on('pageerror', lambda e: errs.append(str(e)))
        p.route('**/*', lambda r: r.fulfill(json={'results': [(sent.append(e['value']), {'key': e['key'], 'status': said['status'], 'why': 'a guard says no', 'at': said['at']})[1] for e in json.loads(json.loads(r.request.post_data)['body'])]}) if '/api/settings' in r.request.url
                else r.fulfill(body=page(), content_type='text/html'))
        p.goto('http://localhost/')
        for s in p.locator('.nf summary').all():
            s.click()
        p.wait_for_function("Object.keys(JSON.parse(localStorage.getItem('kc-dx')||'{}')).length==2")
        said['n'] = 17
        p.reload()
        assert p.eval_on_selector_all('.nf', 'xs => xs.map(x => x.open)') == [True, True]
        p.locator('td.tve').first.click()
        typed = lambda: p.input_value('tr[data-k="a.text"] + tr.sedr input')   # noqa: E731
        p.fill('tr.sedr input', 'a long new text')
        p.locator('td.tve').last.click()
        p.fill('.sadd', 'y')
        p.press('.sadd', 'Enter')
        p.click('.tks')
        p.wait_for_selector('tr.sedr')
        assert typed() == 'a long new text' and p.eval_on_selector_all('tbody tr', 'xs => xs.map(x => x.dataset.k || "ed")') == ['b.list', 'ed', 'c.sec', 'a.text', 'ed']
        p.reload()   # what another tab and its way back does: the page is written anew
        assert typed() == 'a long new text' and p.eval_on_selector_all('.sch', 'xs => xs.map(x => x.dataset.v)') == ['"x"', '"y"']
        p.click('tr[data-k="a.text"] + tr.sedr [data-sa=save]')
        p.wait_for_function("document.querySelector('tr[data-k=\"a.text\"] + tr.sedr .serr').textContent == 'refused: a guard says no'")
        assert typed() == 'a long new text' and p.is_enabled('tr[data-k="a.text"] + tr.sedr [data-sa=save]')
        said['status'] = 'applied'
        p.click('tr[data-k="a.text"] + tr.sedr [data-sa=save]')
        p.wait_for_function("document.querySelectorAll('tr.sedr').length == 1")
        p.click('tr.sedr [data-sa=cancel]')
        p.reload()
        assert p.locator('tr.sedr').count() == 0 and errs == []   # saved or cancelled: nothing comes back
        p.locator('td.tve').last.click()
        p.fill('.sadd', 'typed')   # no Enter
        p.click('tr.sedr [data-sa=save]')
        p.wait_for_function("document.querySelectorAll('tr.sedr').length == 0")
        assert sent[-1] == ['x', 'typed']
        p.locator('td.tve').nth(1).click()
        unit = lambda u: p.select_option('tr.sedr select', u)   # noqa: E731
        unit('h'), unit('d')
        p.click('tr.sedr [data-sa=save]')
        p.wait_for_function("document.querySelectorAll('tr.sedr').length == 0")
        assert sent[-1] == 30   # 30 s shown in hours and days is still 30 s
        p.locator('td.tve').nth(1).click()
        unit('min')
        p.fill('tr.sedr input', '2')
        p.click('tr.sedr [data-sa=save]')
        p.wait_for_function("document.querySelectorAll('tr.sedr').length == 0")
        assert sent[-1] == 120
        here = p.evaluate("(t => ('0'+t.getHours()).slice(-2)+':'+('0'+t.getMinutes()).slice(-2))(new Date('" + said['at'] + "'))")
        assert p.inner_text('tr[data-k="c.sec"] .sst').startswith('applied ' + here) and errs == []
    finally:
        br.close()
