"""task-clock: clock phases (vocab clockPhases), the per-task clock (bossy.lib.task_clock), supervise TASK CLOCK, the wave-brief split
check, dead-workflow holds (track in_flight), dev-env tags / precheck, the USAGE LIMIT ACT, check python -Tests <folder>. Usage: python -X utf8 kitlib/tests/kit_tests.py --area task-clock. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json, os, subprocess, sys
import os.path as osp

import pytest

from conftest import clean_env
from helpers import kitfn, save_git_repo, set_json, git


def _py(kit, script, *args):
    home = osp.join(osp.dirname(kit), 'home')
    return subprocess.run([sys.executable, '-X', 'utf8', osp.join(kit, script), *args], capture_output=True, text=True, encoding='utf-8',
                          timeout=120, cwd=osp.dirname(kit), env=clean_env(home))


# ---- phase map: -Step picks '<verb>:<step>', else the verb; the task from -Task; an unmapped verb: none
def test_clock_phase():
    from bossy.lib.task_clock import clock_phase
    a, b = clock_phase('crafty.py', 'check', {'Step': 'test'}), clock_phase('crafty.py', 'check', {})
    c = clock_phase('crafty.py', 'wt lease', {'Task': 'T1'})
    assert (a['phase'], b['phase'], c['phase'], c.get('task')) == ('local', 'build', 'investigate', 'T1')
    assert clock_phase('crafty.py', 'tracker view', {'Task': 'T1'}) is None
    assert clock_phase('crafty.py', 'check', {'Step': 'e2e'})['phase'] == 'local'


def test_clock_rows(module_kit, monkeypatch):
    set_json(osp.join(module_kit, '.state', 'tasks', 'T7.json'), {'task': 'T7', 'schemaVersion': 1})
    for a in (['proof', 'T7'], ['docgaps'], ['mr', 'T7', '--check']):
        out = _py(module_kit, 'kitlib/crafty/devtools.py', *a).stdout
        if a[0] == 'proof':   # learny-14: an off proof says so, never a silent exit 0
            assert 'proof T7:' in out and ('nothing ran' in out or 'gap(s)' in out), out
    import _kit.config, _kit.log, _kit.paths
    monkeypatch.setattr(_kit.paths, 'KIT_DIR', module_kit)
    _kit.config.reload()
    try:
        rows = list(_kit.log.read_log(['clock'], datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=5)))
    finally:
        _kit.config.reload()
    got = [(r.get('event'), r.get('phase'), r.get('task')) for r in rows]
    assert got == [('start', 'local', 'T7'), ('end', 'local', 'T7')], got
    assert str(rows[1].get('rc', '')).lstrip('-').isdigit()


# ---- the clock + flags (one shared board / row set, as the old script builds it)
@pytest.fixture
def clock(kit_env):
    from _kit import paths
    from bossy.lib import task_clock as tc, util
    n = util.now()
    at = lambda m: (n - datetime.timedelta(minutes=m)).isoformat()

    def r(m, t, p, e, ag, rc=0):
        return {'at': at(m), 'task': t, 'phase': p, 'event': e, 'agent': ag, 'run': 'r1', 'rc': rc}
    rows = [r(40, 'T1', 'investigate', 'start', 'a1'), r(30, 'T1', 'investigate', 'end', 'a1'), r(29, '', 'code', 'start', 'a1'), r(28, '', 'code', 'end', 'a1'),
            r(5, 'T1', 'build', 'start', 'a1'), r(22, 'T2', 'investigate', 'start', 'a2'), r(21, 'T2', 'investigate', 'end', 'a2'),
            r(9, 'T3', 'investigate', 'start', 'a3'), r(2, 'T3', 'investigate', 'end', 'a3'), r(50, 'T4', 'investigate', 'start', 'a4'),
            r(45, 'T4', 'mr', 'end', 'a4'), r(300, 'T5', 'investigate', 'start', 'a5'), r(60, 'T6', 'build', 'start', 'a6'), r(9, 'T6', 'build', 'start', 'a6'),
            r(4, 'T6', 'build', 'end', 'a6'), r(3, 'T6', 'mr', 'end', 'a6'), r(2, 'T6', 'merge', 'start', 'a6'), r(1, 'T6', 'merge', 'end', 'a6'),
            r(45, '123', 'investigate', 'start', 'a7'), r(44, '124', 'investigate', 'start', 'a8'),
            r(600, 'T9', 'investigate', 'start', 'a9'), r(590, 'T9', 'investigate', 'end', 'a9'), r(60, 'T9', 'build', 'start', 'a9b'), r(50, 'T9', 'build', 'end', 'a9b'),
            r(260, 'T10', 'investigate', 'start', 'a10'), r(200, 'T10', 'local', 'end', 'a10'), r(40, 'T11', 'investigate', 'start', 'a11'),
            r(5, 'T12', 'code', 'start', 'a12'), r(-2, 'T12', 'local', 'start', 'a12'), r(100, 'T13', 'investigate', 'start', 'a13'),
            r(90, 'T13', 'investigate', 'end', 'a13')]

    def bo(ag, j, b, st='working', it=''):
        return {'agent': ag, 'items': it, 'status': st, 'joined': at(j), 'beat': at(b)}
    brd = [bo('a1', 45, 1), bo('a2', 25, 1), bo('a3', 10, 1), bo('a4', 55, 30, 'left'), bo('a6', 61, 1), bo('a7', 46, 1), bo('a8', 45, 1),
           bo('a9', 600, 560, 'left'), bo('x', 70, 1, 'waiting CI', 'T9 (fix round 2)'), bo('a10', 270, 200, 'left'), bo('a11', 45, 1), bo('a12', 6, 1),
           bo('a13', 100, 40)]
    set_json(paths.task_file('T4'), {'task': 'T4', 'schemaVersion': 1, 'track': {'done': True, 'doneAt': at(30)}})
    set_json(paths.task_file('T11'), {'task': 'T11', 'schemaVersion': 1, 'track': {'done': False, 'mergedSeenAt': at(10)}})
    cl = tc.task_clock(n, rows=rows, board=brd)
    fl = [f"{f['level']} {f['what']} => {f['action']}" for f in tc.supervise_flags_task_clock(pending=[{'id': 'd-9', 'agent': 'a1'}], at=n, clock=cl)]
    return {c['task']: c for c in cl}, ' || '.join(fl), n, at


def test_task_clock_core(clock):
    tx = clock[0]
    t1, t4, t6 = tx['T1'], tx['T4'], tx['T6']
    assert (int(t1['min']), t1['now'], int(t1['spent']['code']), t4['done'], int(t4['min']), int(t6['spent']['build'])) == (40, 'build', 1, True, 20, 5)


def test_task_clock_live(clock):
    tx = clock[0]
    got = (int(tx['T9']['min']), tx['T9']['stopped'], int(tx['T10']['min']), tx['T10']['stopped'], tx['T11']['done'], int(tx['T11']['min']),
           tx['T12']['now'], tx['T12']['nowMin'] >= 0, tx['T5']['stopped'])
    assert got == (110, False, 60, True, True, 30, 'code', True, True)


def test_task_clock_dead_beat(clock):
    assert (int(clock[0]['T13']['min']), clock[0]['T13']['stopped']) == (60, True)


def test_task_clock_tag_and_run(clock, monkeypatch):
    from _kit import config
    from bossy.lib import task_clock as tc
    _, _, n, at = clock
    monkeypatch.setattr(config.conf(), 'tracker_tag', 'CU-')
    rows = [{'at': at(30), 'task': 'CU-T14', 'phase': 'code', 'event': 'start', 'agent': 'a14', 'run': 'r1'},
            {'at': at(20), 'task': 'T14', 'phase': 'code', 'event': 'end', 'agent': 'a14', 'run': 'r1'},
            {'at': at(9), 'task': 'runx', 'phase': 'investigate', 'event': 'start', 'agent': 'a15', 'run': 'r1'},
            {'at': at(8), 'task': 'runx', 'phase': 'investigate', 'event': 'end', 'agent': 'a15', 'run': 'r1'}]
    brd = [{'agent': 'a14', 'items': '', 'status': 'working', 'joined': at(31), 'beat': at(1)},
           {'agent': 'a15', 'run': 'runx', 'items': '', 'status': 'working', 'joined': at(10), 'beat': at(0)}]
    c2 = tc.task_clock(n, rows=rows, board=brd)
    assert [c['task'] for c in c2] == ['T14'] and int(c2[0]['spent']['code']) == 10


def test_task_clock_board_agent(clock):
    from bossy.lib import task_clock as tc
    _, _, n, at = clock
    b = lambda ag, t: [{'agent': ag, 'run': 'rb', 'items': t, 'status': 'working', 'joined': at(20), 'beat': at(0)}]
    c3 = tc.task_clock(n, rows=[{'at': at(1200), 'task': 'T15', 'phase': 'precheck', 'event': ev, 'rc': 1} for ev in ('start', 'end')], board=b('a16', 'T15'))[0]
    c4 = tc.task_clock(n, rows=[{'at': at(60), 'task': 'T16', 'phase': 'local', 'event': 'start'}], board=b('a17', 'T16'))[0]
    left = [{**b('a18', 'dec-x')[0], 'status': 'left', 'joined': at(35), 'beat': at(25)}]
    c5 = tc.task_clock(n, rows=[{'at': at(30), 'task': 'T17', 'phase': 'investigate', 'event': 'start', 'agent': 'a18'}], board=left)[0]
    old = [{'at': at(m), 'task': 'T18', 'phase': 'investigate', 'event': e, 'agent': 'a19'} for m, e in ((300, 'start'), (290, 'end'))]
    c6 = tc.task_clock(n, rows=old, board=b('a19', 'TNEW'))[0]   # its agent lives on under other items: the 3 h rule still closes it
    two = [{'at': at(m), 'task': 'T19', 'phase': 'investigate', 'event': 'start', 'agent': a} for m, a in ((200, 'a20'), (5, 'a21'))]
    c7 = tc.task_clock(n, rows=two, board=[{**b('a20', 'T9')[0], 'status': 'left', 'beat': at(190)}])[0]   # an earlier agent's left row keeps the latest one's clock open
    assert (c3['agent'], c3['run'], c3['now'], int(c3['nowMin']), c4['now'], int(c4['nowMin']), c5['stopped'], c6['stopped'], c7['stopped']) == ('a16', 'rb', 'mr', 20, 'local', 60, True, True, False)
    quiet = lambda m, bd=(): tc.task_clock(n, rows=[{'at': at(x), 'task': 'T20', 'phase': 'investigate', 'event': e, 'agent': 'a22'} for x, e in ((m + 1, 'start'), (m, 'end'))], board=list(bd))[0]
    assert (quiet(30)['stopped'], quiet(5)['stopped'], quiet(30, b('a22', 'other-item'))['stopped']) == (True, False, False)   # no board row, no open phase: quiet past 2 x idle.graceMinutes = finished; a live row under other items keeps 3 h


def test_flags_live(clock):
    fl = clock[1]
    assert 'ACT TASK CLOCK T9: not merged at 110 min' in fl and 'T10' not in fl and 'T11' not in fl


def test_flags_merged_numeric(clock):
    fl = clock[1]
    assert 'T6' not in fl and 'TASK CLOCK task_123: not merged' in fl and 'TASK CLOCK task_124:' in fl


def test_flags_budget(clock):
    fl = clock[1]
    assert ('ACT TASK CLOCK T1: not merged at 40 min (budget 30); now build 5 min, waits on decision d-9 (a1) => Answer decision d-9 now' in fl
            and '|| ACT TASK CLOCK T2: no MR at 22 min (budget 20)' in fl and '|| WATCH TASK CLOCK T3: investigating 9 min (time-box 8)' in fl
            and 'T4' not in fl and 'T5' not in fl), fl


# ---- owner 2026-12-08: an agent waiting on a gated check is told to do its independent steps meanwhile
def test_gate_wait_go_on(kit_env):
    from bossy.lib.task_clock import clock_move
    from bossy.lib.supervise_resources import gate_queue_flags
    mv = [clock_move({'task': 'T1', 'agent': 'a1', 'now': n}, []) for n in ('build', 'local', 'code')]
    assert ['SendMessage a1: do every step that does not need this result' in m['move'] for m in mv] == [True, True, False], mv
    n = datetime.datetime.now()
    q = lambda o, m: {'owner': o, 'kind': 'maven', 'since': (n - datetime.timedelta(minutes=m)).isoformat()}
    wait, fl = gate_queue_flags([q('a1', 40), q('a2', 11), q('lane rm-1', 20), q('a2', 12), q('a3', 5)], n)
    got = [(f['level'], f['what'], 'SendMessage ' in f['action']) for f in fl]
    assert (wait, got) == (40, [('ACT', 'gate: a1 maven has waited 40 min', True), ('WATCH', 'gate: a2 maven queued 12 min', True)]), got
    from _kit import paths   # agents of one session share a harness name: the move names the transcript's agent id (learny-5 p5)
    set_json(osp.join(paths.kit_path('board', create=True), 'k9-s.json'), {'agent': 'k9', 'session': 'k9-s', 'status': 'working', 'transcript': 'x/subagents/agent-a0123456789abcd.jsonl'})
    set_json(osp.join(paths.kit_path('board'), 'w9-s.json'), {'agent': 'w9', 'session': 'w9-s', 'status': 'working', 'transcript': 'x/subagents/workflows/wf_1/agent-a0123456789abce.jsonl'})
    assert 'SendMessage a0123456789abcd (k9): time-box over' in clock_move({'task': 'T1', 'agent': 'k9', 'now': 'code'}, [])['move']
    assert clock_move({'task': 'T1', 'agent': 'w9', 'now': 'code'}, [])['move'].startswith('bossy.py board msg -To w9 ')   # a workflow agent: never SendMessage by id


# ---- wave-brief split check (owner 2026-11-25): shared files or same repo + task in sequence = refused, nothing written; disjoint = rendered
def test_wave_brief_split(module_kit, tmp_path):
    def case(nm, ags, ov=''):
        j, md = set_json(tmp_path / f'{nm}.json', {'name': nm, 'today': 'x', 'mandate': ['m'], 'task': 'T1', 'overlaps': ov, 'agents': ags}), tmp_path / f'{nm}.md'
        r = _py(module_kit, 'kitlib/crafty/devtools.py', 'render', 'wave-brief', j, str(md))
        return f"{'wave-brief refused' in r.stdout + r.stderr}/{md.exists()}"
    A = lambda i, it, ar, rp, ps, **kw: dict(id=i, items=it, area=ar, paths=ps, **({'repos': rp} if rp else {}), **kw)
    xrepo = [A('api-a', 'A1', 'a', 'api', ['src/**']), A('web-b', 'A2', 'b', 'web', ['src/**'], dependsOn=['api-a'])]
    got = [case('share', [A('web-a', 'A1', 'a', 'web', ['src/app/**']), A('web-b', 'A2', 'b', 'web', ['src/app/x.ts'])]),
           case('seq', [A('api-a', 'A1', 'a', 'api', ['m1/**']), A('api-b', 'A2', 'b', 'api', ['m2/**'], dependsOn=['api-a'])]),
           case('hook', [A('web-a', 'A1', 'a', 'web', ['src/a/**', 'src/routes.ts']), A('web-b', 'A2', 'b', 'web', ['src/b/**', 'src/routes.ts'])], 'src/routes.ts one-line hook'),
           case('xrepo', xrepo),
           case('num', [A('area-ACC-2', 'A1', 'a', '', ['a/**'])]),
           case('wild', [A('web-a', 'A1', 'a', '', ['**/*.ts']), A('web-b', 'A2', 'b', '', ['src/x.ts'])], 'src one-line hook')]
    assert ' '.join(got) == 'True/False True/False False/True False/True True/False True/False'
    con = tmp_path / 'xrepo.contracts.md'   # a re-render keeps the wave's appended rule changes and decide ask blocks
    con.write_text(con.read_text(encoding='utf-8') + '- C1 rule change\n\n## DECISION NEEDED dec-1 (a, item A1)\n', encoding='utf-8')
    brief = tmp_path / 'xrepo.md'
    brief.write_text(brief.read_text(encoding='utf-8') + '- R1 owner rule change\n', encoding='utf-8')
    assert case('xrepo', xrepo) == 'False/True' and brief.read_text(encoding='utf-8').endswith('- R1 owner rule change\n')
    kept = con.read_text(encoding='utf-8')
    assert kept.count('Rule changes during the wave') == 1 and kept.endswith('- C1 rule change\n\n## DECISION NEEDED dec-1 (a, item A1)\n'), kept


def test_wave_order_contract_never_closes_a_cycle(capsys):
    """A contract consumer that would close a cycle is skipped with a warning; waves follow dependsOn."""
    import ast, re, sys
    src = open(osp.join(osp.dirname(__file__), '..', '..', 'crafty', 'devtools_render.py'), encoding='utf-8').read()
    ns = {'re': re, 'sys': sys}
    exec(compile(ast.Module([n for n in ast.parse(src).body if getattr(n, 'name', '') == 'wave_order'], []), 'wo', 'exec'), ns)
    ag = lambda i, d=(): {'id': i, 'dependsOn': list(d)}
    s = {'agents': [ag('api'), ag('trk'), ag('tools', ['trk', 'api']), ag('web', ['api'])],
         'contracts': [{'name': 'c1', 'producer': 'tools', 'consumers': ['trk Activity label', 'svc NOTE web']},
                       {'name': 'c2', 'producer': 'api', 'consumers': ['web bug confirmation']}]}
    waves, waits = ns['wave_order'](s)
    assert waves == [(1, ['api', 'trk']), (2, ['tools', 'web'])] and waits['trk'] == [] and waits['web'] == ['api'], (waves, waits)
    assert 'contract c1: trk after tools closes a cycle' in capsys.readouterr().err


# ---- track HOLD on a dead workflow (owner 2026-11-26)
def test_track_dead_hold(tmp_path, monkeypatch):
    """A running wave step holds its MR (track in_flight); the wave of a finished run never does."""
    from bossy.lib import supervise, usage
    from bossy.lib.track import _Track
    w = {'run': 'wf-1', 'running': ['build:web'], 'agents': {'web': {'mrs': ['https://h/grp/web/-/merge_requests/7']}}}
    (tmp_path / 'wf-1.json').write_text(json.dumps(w), encoding='utf-8')
    t = object.__new__(_Track)
    t.waves = str(tmp_path)
    monkeypatch.setattr(usage.status, 'workflow_dirs', lambda: [])
    monkeypatch.setattr(supervise, 'finished_runs', lambda: [])
    assert t.in_flight('grp/web!7') == 'build:web (wf-1)' and t.in_flight('grp/web!8') is None
    monkeypatch.setattr(supervise, 'finished_runs', lambda: ['wf-1'])
    assert t.in_flight('grp/web!7') is None


def test_pending_ask_finds_an_open_ask_by_task_or_mr():
    """An MR's pending ask matches by its task or its MR; answered asks are skipped."""
    from bossy.lib.track import _Track
    pa = _Track.pending_ask
    tr = {'tasks': {'T1': {'task': 'T1', 'mrs': ['grp/web!7']}}}
    recs = [{'id': 'd-1', 'status': 'answered', 'mrs': ['web!7']}, {'id': 'd-2', 'status': 'pending', 'task': 'T1'}, {'id': 'd-3', 'status': 'pending', 'mrs': ['api!9']}]
    assert pa(None, 'grp/web!7', recs, tr) == 'd-2' and pa(None, 'grp/api!9', recs, tr) == 'd-3' and pa(None, 'grp/web!8', recs, tr) == ''


def test_naming_tags_dev_env(module_kit):
    cfg = osp.join(module_kit, 'skills', 'crafty', 'kit.local.json')
    with open(cfg, 'w', encoding='utf-8') as fh:
        json.dump({'steps': {'tags': {'kind': 'on', 'flow': 'on'}}}, fh)
    try:
        ok = _py(module_kit, 'kitlib/bossy/kitbag.py', 'naming', 'tags', '--have', 'feature,website', 'kind=chore', 'flow=dev-env')
        bad = _py(module_kit, 'kitlib/bossy/kitbag.py', 'naming', 'tags', 'flow=staging')
    finally:
        os.remove(cfg)
    assert ','.join(json.loads(ok.stdout)['tags']) == 'chore,dev-env,website'
    assert "flow tag 'staging': not in the vocabulary" in bad.stdout + bad.stderr


def test_precheck_dev_env(module_kit, tmp_path):
    repo = tmp_path / 'dv-repo'
    repo.mkdir()
    (repo / 'app.cfg').write_text('retries = 3\n', encoding='utf-8')
    save_git_repo(repo, 'i')
    git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    git(repo, 'checkout', '-q', '-b', 'feat/DV9-lane')
    spec = set_json(tmp_path / 'dv-mr.json', {'task': 'DV9', 'type': 'chore', 'scope': '', 'change': 'lane host key', 'summary': 'Lane host',
                                              'changes': [{'text': 'New key'}], 'checksRun': [{'name': 'env', 'result': 'PASS'}], 'notRun': 'nothing',
                                              'risks': [{'text': 'none: one key'}]})

    def pc(*kind):
        r = _py(module_kit, 'kitlib/crafty/devtools.py', 'precheck', 'DV9', '--dir', str(repo), '--spec', spec, *kind, '--json')
        j = json.loads(r.stdout or '[]')
        return [x.get('code') for x in (j if isinstance(j, list) else [j])]
    (repo / 'app.cfg').write_text('retries = 3\nlane_host = lane\n', encoding='utf-8')
    save_git_repo(repo, 'chore: lane host key')
    new = pc('--kind', 'dev-env')
    (repo / 'app.cfg').write_text('retries = 5\nlane_host = lane\n', encoding='utf-8')
    save_git_repo(repo, 'chore: more retries')
    chg, plain = pc('--kind', 'dev-env'), pc()
    bad = _py(module_kit, 'kitlib/crafty/devtools.py', 'precheck', 'DV9', '--kind', 'staging').returncode
    assert 'DEFAULTS' not in new and 'LOOP' in new and 'DEFAULTS' in chg and 'DEFAULTS' not in plain and 'LOOP' in plain and bad == 2, (new, chg, plain, bad)


# ---- usage limit (owner 2026-11-26): two agents of two runs hit one weekly limit -> ONE ACT; a 4 h old one none
def test_usage_limit(kit_env, tmp_path, monkeypatch):
    flags = kitfn('bossy.lib.supervise', 'supervise_flags_usage_limit', 'supervise')
    txt = tmp_path / 'txul'
    for wf, model, age in (('wf_ul1', 'claude-m-a', 0), ('wf_ul2', 'claude-m-b', 0), ('wf_ul3', 'claude-m-c', 240)):
        d = txt / 's1' / 'subagents' / 'workflows' / wf
        d.mkdir(parents=True)
        f = d / 'agent-a1.jsonl'
        f.write_text(json.dumps({'type': 'assistant', 'message': {'model': model, 'content': [{'type': 'text', 'text': 'work'}]}}) + '\n' +
                     json.dumps({'type': 'assistant', 'message': {'model': '<synthetic>', 'content': [{'type': 'text', 'text': "You've hit your weekly limit · resets Dec 2, 8:30am (UTC)"}]},
                                 'apiError': 'usage_limit_reached'}) + '\n', encoding='utf-8')
        t = (datetime.datetime.now() - datetime.timedelta(minutes=age)).timestamp()
        os.utime(f, (t, t))
    monkeypatch.setenv('KIT_TRANSCRIPTS', str(txt))
    out = [f"{x['level']}|{x['what']}|{x['who']}" for x in flags()]
    assert out == ["ACT|USAGE LIMIT: You've hit your weekly limit · resets Dec 2, 8:30am (UTC)|claude-m-a, claude-m-b in run(s) wf_ul1, wf_ul2"], out


# ---- python -Tests <folder>: its test_*.py scripts run directly, never `unittest <folder>` (0 tests, exit 5)
@pytest.fixture(scope='module')
def py_val(tmp_path_factory):
    d = tmp_path_factory.mktemp('pyval')
    (d / 'validation').mkdir()
    (d / 'requirements.txt').write_text('x==1\n')
    (d / 'validation' / 'test_alpha.py').write_text('print("ok")\n')
    (d / 'validation' / 'helper.py').write_text('print("ok")\n')
    (d / 'cases' / 'sub').mkdir(parents=True)
    (d / 'cases' / 'sub' / 'test_c.py').write_text('import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n')
    return str(d)


def _check_show(module_kit, d, tests):
    r = _py(module_kit, 'kitlib/crafty/crafty.py', 'check', '-Dir', d, '-Step', 'test', '-Tests', tests, '-Show')
    out = r.stdout + r.stderr
    if 'check: not ported yet (porter area ' in r.stderr:   # cli.dispatch's exact pending marker; any other output is a result
        pytest.xfail('awaiting crafty porter: crafty.py check')
    return out


def test_check_tests_folder_cases(module_kit, py_val):
    import re
    out = _check_show(module_kit, py_val, 'cases')
    assert re.search(r'test\s*:.*\bcases\b', out) and 'test_c.py' not in out, out
    names = [f'cases/sub/t_{n:03}_{"x" * 30}.py' for n in range(300)]
    out = _check_show(module_kit, py_val, ','.join(names))   # over cmd.exe's 8,191 chars: batched
    cmds = [ln[len('test : '):] for ln in out.splitlines() if ln.startswith('test : ')]
    assert len(cmds) == 3 and 'test batch 3/3' in out and max(map(len, cmds)) <= 7000, out[-800:]
    assert [w for c in cmds for w in c.split() if w.startswith('cases/')] == names


def test_check_tests_folder_scripts(module_kit, py_val):
    import re
    out = _check_show(module_kit, py_val, 'validation')
    assert re.search(r'test\s*:.*"validation/test_alpha\.py"', out) and not re.search(r'unittest|helper\.py', out), out
    out = _check_show(module_kit, f'{py_val}/validation', 'test_alpha.py')   # a -Tests path relative to a -Dir below the stack root
    assert re.search(r'test\s*:.*"validation/test_alpha\.py"', out), out
    out = _check_show(module_kit, f'{py_val}/cases', 'sub/test_c.py::T::test_a')   # a node id keeps its ::name after the rebase
    assert 'cases/sub/test_c.py::T::test_a' in out, out
