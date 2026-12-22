"""launch -Done (bossy/lib/outcomes.py complete_launch_done): workflows.relaunchTries is observed once per run, never for a record
already completed; every record file gets its completed stamp. launch -Self (lib/launch.py): -Canon records re-encoded args. A closed run's rows release their agents.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area launch-done. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json
import os.path as osp

from bossy.lib import outcomes


def test_relaunch_obs_once_per_run(kit_env, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(outcomes, 'add_relaunch_obs', seen.append)
    from bossy.lib import supervise_resources
    monkeypatch.setattr(supervise_resources, 'stop_learn', lambda h, by: [])   # no stop-learn
    monkeypatch.setattr(outcomes, 'close_run_rows', lambda files: [])
    files = []
    for i in range(3):
        f = tmp_path / f'launch-{i}.json'
        f.write_text('{}', encoding='utf-8')
        files.append(str(f))
    hit = [{'runId': 'wf_a'}, {'runId': 'wf_a'}, {'runId': 'wf_b', 'completed': '2026-12-04T08:00:00Z'}, {'runId': ''}]
    outcomes.complete_launch_done(hit, files)
    assert seen == ['wf_a']
    assert all(json.loads(open(f, encoding='utf-8').read()).get('completed') for f in files)


def test_launch_done_resolves_a_run_name_to_its_record(kit_env, tmp_path, monkeypatch, capsys):
    """launch -Done given a run name finds that run's launch record."""
    from bossy.lib import launch
    from _kit import status
    rec = tmp_path / 'launch-r11.json'
    rec.write_text('{}', encoding='utf-8')
    monkeypatch.setattr(launch, 'stopped_runs', lambda **k: [{'run': 'r11', 'runId': 'wf_x', 'leaf': 'buildy.js', 'file': str(rec), 'selfFile': None, 'last': None}])
    monkeypatch.setattr(status, 'workflow_dirs', lambda: [])
    got = []
    monkeypatch.setattr(outcomes, 'complete_launch_done', lambda hit, files: got.append((hit, files)) or [])
    launch._launch_done('r11', '', str(tmp_path), lambda x: x)
    assert 'no record' not in capsys.readouterr().out and got and str(rec) in got[0][1]


def test_a_run_record_pairs_with_its_own_self_record_never_a_nearer_other_run(kit_env, tmp_path):
    """A launch record without args pairs with the self record bound to its run (wfDir), not the nearest in time; one bound to another run is never paired."""
    from bossy.lib import launch
    rec = {'_file': str(tmp_path / 'wf_1.json'), 'runId': 'wf_1', 'script': 'workflows/buildy.js', 'at': '2026-12-14T16:13:11Z'}
    own = {'_file': str(tmp_path / 'self-buildy-a.json'), 'script': 'x/buildy.js', 'run': 'a', 'at': '2026-12-14T16:12:42Z', 'wfDir': 'C:/w/wf_1'}
    other = {'_file': str(tmp_path / 'self-buildy-b.json'), 'script': 'x/buildy.js', 'run': 'b', 'at': '2026-12-14T16:13:05Z', 'wfDir': 'C:/w/wf_2'}
    since = launch.util.now() - launch.datetime.timedelta(days=3650)
    assert launch.stopped_runs_of([rec], [other, own], since, True)[0]['selfFile'] == own['_file']
    assert launch.stopped_runs_of([rec], [other], since, True)[0]['selfFile'] is None
    assert launch.agent_keys({'agents': ['plain-string-agent', {'id': 'D', 'items': 'A1, A2 (retry)'}]}) == ['d|a1', 'd|a2']   # a resume launch's string agents: skipped, never a crash


def test_done_never_closes_the_record_of_another_live_run(kit_env, tmp_path, monkeypatch):
    """launch -Done -RunId A leaves a self record of live run B alone, bound by wfDir or found by its transcript."""
    from bossy.lib import launch, supervise_resources
    from _kit import status
    (tmp_path / 'wf_A.json').write_text('{}', encoding='utf-8')
    dirs = [tmp_path / 'runs' / 'wf_A', tmp_path / 'runs' / 'wf_B']   # A first: the shared self file (same args relaunched) names no folder
    for w in dirs:
        w.mkdir(parents=True)
        (w / 'agent-1.jsonl').write_text("launch -Self -Script buildy.js -Run 'b' -ArgsFile a.json -Fnv aaa\n", encoding='utf-8')
    monkeypatch.setattr(status, 'workflow_dirs', lambda: [str(w) for w in dirs])
    monkeypatch.setattr(supervise_resources, 'run_live', lambda d, l: str(d).endswith('wf_B'))
    got = []
    monkeypatch.setattr(outcomes, 'complete_launch_done', lambda hit, files: got.append((hit, files)) or [])
    for bound in (True, False):
        sb = tmp_path / 'self-buildy-b.json'
        sb.write_text(json.dumps({'run': 'b', 'script': 'x/buildy.js', 'fnv': 'aaa', **({'wfDir': str(dirs[1])} if bound else {})}), encoding='utf-8')
        hit = {'run': 'a', 'runId': 'wf_A', 'leaf': 'buildy.js', 'file': str(tmp_path / 'wf_A.json'), 'selfFile': str(sb), 'last': launch.util.now(), 'record': None}
        monkeypatch.setattr(launch, 'stopped_runs', lambda **k: [dict(hit)])
        launch._launch_done('wf_A', '', str(tmp_path), lambda x: x)
        assert got[-1][1] == [str(tmp_path / 'wf_A.json')] and got[-1][0][0]['selfFile'] is None


def test_done_refused_while_a_live_run_has_no_learn_result(kit_env, tmp_path):
    """launch -Done is refused while a live run's Learn phase has not returned."""
    import os, time
    from bossy.lib import launch
    from _kit import paths
    os.makedirs(osp.join(paths.KIT_DIR, 'workflows'), exist_ok=True)
    open(osp.join(paths.KIT_DIR, 'workflows', 'testy.js'), 'w', encoding='utf-8').write("phase('Learn')\n")
    wf, h = tmp_path / 'wf_t', {'run': 'testy-a', 'runId': 'wf_t', 'leaf': 'testy.js'}
    wf.mkdir()
    jl = wf / 'journal.jsonl'
    jl.write_text('{"type":"started","agentId":"a1","label":"probe:x"}\n{"type":"result","agentId":"a1"}\nnot json\n', encoding='utf-8')
    assert launch.learn_pending([h], [str(wf)])[0].startswith('REFUSED launch -Done: run testy-a (wf_t) is live')
    jl.write_text(jl.read_text() + '{"type":"started","agentId":"a2","label":"learn"}\n', encoding='utf-8')
    assert launch.learn_pending([h], [str(wf)])   # Learn started, not returned
    jl.write_text(jl.read_text() + '{"type":"result","agentId":"a2"}\n', encoding='utf-8')
    assert launch.learn_pending([h], [str(wf)]) == []
    jl.write_text('{"type":"started","agentId":"c1","label":"cleanup","phase":"Learn"}\n{"type":"result","agentId":"c1"}\n', encoding='utf-8')
    assert launch.learn_pending([h], [str(wf)]) == []   # learn skipped (auto, clean run): finished at its last phase
    jl.write_text('{"type":"started","agentId":"a1","label":"probe:x"}\n', encoding='utf-8')
    assert launch.learn_pending([h], [str(wf)], now=time.time() + 86400) == []   # quiet: stopped for good, stop_learn signals it
    assert launch.learn_pending([{**h, 'leaf': 'learny.js'}], [str(wf)]) == []   # no Learn phase in the workflow


def test_plan_cap_is_agents_times_handoff_not_the_model_window(kit_env, monkeypatch):
    """-PlanCap: n agents x the role's handoff (agentCap), never x the model window."""
    from bossy.lib import launch, usage
    monkeypatch.setattr(usage, 'resolve_plan_model', lambda m, t='': m)
    monkeypatch.setattr(usage, 'budget', lambda tool='', model='', window=0, role='': {'budget': 967000, 'handoff': 400000 if role == 'devy' else 300000})
    c = launch.plan_cap('devy/opus:10,revy/opus:2', 'claude')
    assert c['cap'] == 4000000 + 600000 and c['perModel'] == {'opus': 300000}
    assert launch.budget(run='no-such-run') == 1   # -Run with no launch record or board agent: the board path's exit code


def test_self_record_takes_reencoded_args_by_canon(kit_env, tmp_path, capsys, monkeypatch):
    """launch -Self with -Canon records args with the same values in other bytes; -Fnv alone is byte for byte; other values are refused."""
    from bossy.lib import launch, usage
    from _kit import paths
    monkeypatch.setattr(usage, 'workflow_config', lambda a, leaf='': {'steps': {'_': {'k': 1}, 'by': {}, 'refused': ['x']}})
    lags = ['current']
    monkeypatch.setattr(outcomes, 'live_clone_lag', lambda run='': lags[0])
    sent = '{"brief":"a—b","n":1}'
    f = tmp_path / 'args.json'
    f.write_text('{"brief": "a\\u2014b", "n": 1}', encoding='utf-8')   # same values, other bytes
    want, canon = paths.fnv(sent), launch.args_canon(json.loads(sent))
    assert launch._launch_self('learny.js', 'r1', str(f), want, canon, '', '', False, True) == 0
    assert f'RECORDED learny.js r1 (fnv {want})' in capsys.readouterr().out
    assert json.load(open(launch.self_launch_file('learny.js', 'r1', want), encoding='utf-8'))['steps'] == {'_': {'k': 1}, 'by': {}}   # the run's pinned settings
    launch.jsonio.write_state(launch.self_launch_file('learny.js', 'r9', want), {'run': 'r9', 'plan': 'step/haiku:3,kitty/:1'})
    assert launch.rebook('r9', 'kitty', 4) == 1 and launch.rebook('r0', 'kitty', 4) == 0   # learny route books the kitties its digest needs
    rec = json.load(open(launch.self_launch_file('learny.js', 'r9', want), encoding='utf-8'))
    assert rec['plan'] == 'step/haiku:3,kitty/:4' and rec['cap'] > 0 and launch.rebook('r9', 'kitty', 0) == 1
    assert json.load(open(launch.self_launch_file('learny.js', 'r9', want), encoding='utf-8'))['plan'] == 'step/haiku:3'
    assert launch._launch_self('learny.js', 'r1', str(f), want, '', '', '', False, True) == 1   # -Fnv alone: byte for byte
    f.write_text('{"brief":"a < b & c","n":1}', encoding='utf-8')   # the workflow sees & < > HTML-escaped
    assert launch._launch_self('learny.js', 'r3', str(f), want, launch.args_canon({'brief': 'a &lt; b &amp; c', 'n': 1}), '', '', False, True) == 0
    f.write_text('{"brief":"other","n":1}', encoding='utf-8')
    assert launch._launch_self('learny.js', 'r1', str(f), want, canon, '', '', False, True) == 1   # other values: refused
    assert 'MISMATCH' in capsys.readouterr().out
    monkeypatch.setattr(outcomes, 'launch_task_steps', lambda a, run, sf: [])
    nb = tmp_path / 'b'
    nb.write_text('# brief\n', encoding='utf-8')   # written without the .md the args name
    f.write_bytes(('\ufeff{\r\n "brief": "%s.md",\r\n "n": 1\r\n}\r\n' % nb.as_posix()).encode('utf-8'))
    canon = launch.args_canon(json.loads(launch.read_args(str(f))))   # buildy's record-args always passes -Canon
    assert launch._launch_self('buildy.js', 'r2', str(f), '', canon, '', '', False, True) == 1 and f'({nb.as_posix()} is: rename it' in capsys.readouterr().out
    nb.rename(tmp_path / 'b.md')
    assert launch._launch_self('buildy.js', 'r2', str(f), '', canon, '', '', False, True) == 0
    assert outcomes.launch_tasks_verb('r2', str(f)) == 0 and 'MISSING' not in capsys.readouterr().out
    assert launch.launch_args_json({'argsFile': str(f)}) == launch.read_args(str(f))
    # a run's first record checks the live clone: a lag it cannot pull, or a pull that changed workflows/, stops the launch
    import types
    from _kit import proc
    lags[0] = 'BEHIND 3: not pulled (1 other run(s) live)'
    assert launch._launch_self('buildy.js', 'r3', str(f), '', canon, '', '', False, True) == 1 and 'LIVE BEHIND 3: not pulled' in capsys.readouterr().out
    assert not osp.exists(launch.self_launch_file('buildy.js', 'r3', paths.fnv(launch.read_args(str(f)))))
    assert launch._launch_self('buildy.js', 'r2', str(f), '', canon, '', '', False, True) == 0   # recorded already (testy's second record): no check
    f2 = tmp_path / 'args2.json'
    f2.write_text('{"brief":"b","n":2}', encoding='utf-8')   # a continuation (nextCall): same run, other args
    assert launch._launch_self('buildy.js', 'r2', str(f2), '', launch.args_canon(json.loads(launch.read_args(str(f2)))), '', '', False, True) == 0
    lags[0], diff = 'BEHIND 3: pulled', [types.SimpleNamespace(code=0, out='workflows/buildy.js\n', err='')]
    monkeypatch.setattr(proc, 'run_exe', lambda exe, a, timeout=0, **k: diff[0])
    assert launch._launch_self('buildy.js', 'r3', str(f), '', canon, '', '', False, True) == 1 and 'workflows/ changed' in capsys.readouterr().out
    diff[0] = types.SimpleNamespace(code=128, out='', err='bad revision')   # unknown diff = changed
    assert launch._launch_self('buildy.js', 'r3', str(f), '', canon, '', '', False, True) == 1 and 'workflows/ changed' in capsys.readouterr().out
    diff[0] = types.SimpleNamespace(code=0, out='', err='')
    assert launch._launch_self('buildy.js', 'r3', str(f), '', canon, '', '', False, True) == 0 and 'RECORDED buildy.js r3' in capsys.readouterr().out


def test_digest_file_lands_in_the_given_folder(kit_env, tmp_path):
    """The learny digest is a .md file named digest, in the folder passed in."""
    import datetime
    first = outcomes.digest_file(str(tmp_path))
    assert osp.dirname(first) == str(tmp_path) and first.endswith('.md') and 'digest' in osp.basename(first)
    # a section: its count, only lines the last judged digest did not show, '<n> more' naming the sidecar
    p = outcomes.digest_part('T', ['a', 'b', 'c', 'd'], ['a'], 2, first)
    assert p == ['', '## T (4, 1 unchanged)', '- b', '- c', f"- 1 more: {osp.basename(first)[:-3]}.json"] and outcomes.digest_part('T', []) == []
    side = first[:-3] + '.json'
    with open(side, 'w', encoding='utf-8') as fh:
        json.dump({'at': '2026-12-05T10:00:00+00:00', 'sections': {'T': ['a']}}, fh)
    at = outcomes._at('2026-12-05T10:00:00+00:00')
    assert outcomes.last_digest_sections(str(tmp_path), at) == {'T': ['a']} and outcomes.last_digest_sections(str(tmp_path), at - datetime.timedelta(minutes=1)) == {}
    # per-area judges: id lines of an area with learny.areaMin of them move to <digest>-<area>.md; the rest stays with the kit judge
    d = ['# h', 'since', '', '## S (4)', '- [g-00000001] 2x kitty kitbag.py lint broke', '- [g-00000002] bossy.py board beat slow', '- [g-00000003] workflows/learny.js step',
         '- [g-00000004] devy npm test app.js timed out on the settings page', '- note x', '', '## Hit again (1)', '- [g-00000001] lint broke (was fix)']
    keep, areas = outcomes.judge_split(d, first, 2)   # an id keeps its first line's area; product text names no kit area
    assert areas == [{'area': 'bossy', 'digest': first[:-3] + '-bossy.md', 'n': 2}] and keep[2] == 'Area judges (their lines are not here): bossy 2'
    assert keep[3:] == ['', '## S (4)', '- [g-00000003] workflows/learny.js step', '- [g-00000004] devy npm test app.js timed out on the settings page', '- note x']   # emptied section dropped
    assert '- [g-00000001] lint broke (was fix)' in open(areas[0]['digest'], encoding='utf-8').read()
    assert outcomes.judge_split(d, first, 5) == (d, []) and outcomes.judge_area('cat x', '## Guard blocks (3)') == 'crafty'   # under areaMin: one judge
    # learny route ranks each section's id lines by weight (hits x agents x runs), the other lines after them
    rows = {'g-00000001': {'status': 'open', 'w': outcomes.rank_weight(2)}, 'g-00000002': {'status': 'open', 'w': outcomes.rank_weight(2, 3, 2)}}
    assert outcomes.route_queue(['## S (3)', '- [g-00000001] a', '- note x', '- [g-00000002] b', '- 1 more: s.json'], rows) == (['## S (3)', '- [g-00000002] b', '- [g-00000001] a', '- note x', '- 1 more: s.json'], 0)


def test_area_subtask_links_the_spec_ids_of_its_area(kit_env, monkeypatch):
    """A multi-area wave: an area subtask is linked to the parent's spec with that area's specIds; none given: not linked (it would own every S-id)."""
    import types
    calls, state = [], {'P': {'specKey': 'P'}}
    monkeypatch.setattr(outcomes.jsonio, 'read_state', lambda f: state.get(osp.basename(str(f)).split('.')[0], {}))
    monkeypatch.setattr(outcomes.paths, 'task_file', lambda t: f'{t}.json')
    monkeypatch.setattr(outcomes.proc, 'run_exe', lambda exe, a, timeout=0, **k: calls.append(a[3:]) or types.SimpleNamespace(code=0, out='spec P v1 linked on S1', err=''))
    assert outcomes._link_area_spec('P', 'A', 'S1', {'specIds': 'S1, S3'}).startswith('AREA SPEC A S1:') and calls[-1] == ['spec', 'link', 'S1', 'P', '--ids', 'S1,S3']
    assert 'NOT LINKED' in outcomes._link_area_spec('P', 'B', 'S2', {}) and len(calls) == 1
    state['S1'] = {'specKey': 'P', 'specIds': ['S1', 'S3']}
    assert outcomes._link_area_spec('P', 'A', 'S1', {'specIds': ['S1', 'S3']}) == '' and len(calls) == 1   # already linked: no second call
    assert outcomes._link_area_spec('Q', 'A', 'S1', {'specIds': ['S1']}) == ''   # the parent has no spec


def test_live_clone_pull_and_upkeep_due(kit_env, monkeypatch):
    """The sweep's upkeep pulls a lagging live clone only when no pause holds it, no other run is live and no tracked file changed;
    it is due by lint.sweepHours."""
    import datetime, types
    from bossy.lib import learny
    st, calls, live = {'rev-list': '2', 'status': '', 'rev-parse': ''}, [], []
    monkeypatch.setattr(outcomes.proc, 'run_exe', lambda exe, a, timeout=0, **k: calls.append(a[2]) or types.SimpleNamespace(code=0, out=st.get(a[2], ''), err=''))
    monkeypatch.setattr(learny, '_json_files', lambda *a: live)
    monkeypatch.setattr(outcomes.util, 'holder_alive', lambda l: True)
    assert outcomes.live_clone_lag('t1') == 'not a clone, lag unknown' and 'fetch' not in calls   # a test kit inside a clone: never its parent repo
    st['rev-parse'] = outcomes.paths.KIT_DIR
    assert outcomes.live_clone_lag('t1') == 'BEHIND 2: pulled' and calls[-1] == 'pull'
    live.append({'run': 'b1'})
    assert outcomes.live_clone_lag('t1') == 'BEHIND 2: not pulled (1 other run(s) live)' and outcomes.live_clone_lag('b1') == 'BEHIND 2: pulled'
    real = outcomes.config.setting
    monkeypatch.setattr(outcomes.config, 'setting', lambda k, d=None: True if k == 'launch.pullWhileLive' else real(k, d))   # dec-pull-landed: pull with runs live
    assert outcomes.live_clone_lag('t1') == 'BEHIND 2: pulled'
    st['status'] = ' M kitlib/x.py'
    assert outcomes.live_clone_lag('t1') == 'BEHIND 2: not pulled (tracked changes in the live clone)' and outcomes.live_clone_lag('t1', paused=True).endswith('(a pause holds auto-fixes)')
    st['status'] = ''
    monkeypatch.setattr(outcomes.config, 'setting', real)
    live.clear()
    st['status'] = ' M kitlib/x.py'
    assert outcomes.live_clone_lag('t1') == 'BEHIND 2: not pulled (tracked changes in the live clone)'
    st['status'] = ''
    assert outcomes.live_clone_lag('', paused=True) == 'BEHIND 2: not pulled (a pause holds auto-fixes)'
    outcomes.upkeep(no_pull=True)   # the sweep's upkeep: lag + lint into the file learny prep reads
    assert (outcomes.jsonio.read_json(outcomes._upkeep_file()) or {}).get('live') == 'BEHIND 2: not pulled (a pause holds auto-fixes)'
    st['rev-list'] = '0'
    assert outcomes.live_clone_lag('t1') == 'current'
    now = outcomes.util.now()
    for age, lag, due in ((7, '', 'lint'), (1, '', ''), (1, 'BEHIND 2: not pulled (1 other run(s) live)', 'pull')):   # a held pull retries each sweep
        outcomes.jsonio.write_atomic(outcomes._upkeep_file(), json.dumps({'at': (now - datetime.timedelta(hours=age)).isoformat(), 'live': lag, 'lint': ['kitbag lint: 0']}))
        assert outcomes.upkeep_due() == due
    st['rev-list'] = '2'
    outcomes.upkeep(pull_only=True)
    assert (outcomes.jsonio.read_json(outcomes._upkeep_file()) or {}) == {'at': (now - datetime.timedelta(hours=1)).isoformat(), 'live': 'BEHIND 2: pulled', 'lint': ['kitbag lint: 0']}


def test_closed_run_rows_release_their_agents(kit_env, tmp_path, monkeypatch):
    """launch -Done leaves a closed run's board rows and releases their agents' leases."""
    from bossy.lib import outcomes, supervise_resources
    from crafty.lib import wt_pool
    lf = tmp_path / 'launch.json'
    lf.write_text('{"run": "r1"}', encoding='utf-8')
    row = {'_file': str(tmp_path / 'row.json'), 'agent': 'devy-1', 'run': 'r1', 'type': 'devy', 'status': 'working', 'beat': '2026-01-01T00:00:00Z'}
    monkeypatch.setattr(outcomes, '_json_files', lambda kind: [row] if kind == 'board' else [])
    monkeypatch.setattr(supervise_resources, 'stop_left_shells', lambda e: [])
    monkeypatch.setattr(wt_pool, 'remove_pool_waits', lambda ag: None)
    monkeypatch.setattr(outcomes.util, 'update_entry', lambda f, fn: fn(dict(row)))
    got = []
    monkeypatch.setattr(supervise_resources, 'release_agent', lambda agents, reason='', session='': got.append((agents, reason)) or ['released'])
    out = outcomes.close_run_rows([str(lf)])
    assert got == [(['devy-1'], 'run closed (launch -Done)')] and out[-1] == 'released'
