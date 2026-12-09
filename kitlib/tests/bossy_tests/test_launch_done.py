"""launch -Done (bossy/lib/outcomes.py complete_launch_done): workflows.relaunchTries is observed once per run, never for a record
already completed; every record file gets its completed stamp. launch -Self (lib/launch.py): -Canon records re-encoded args.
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


def test_done_run_id_given_a_run_name(kit_env, tmp_path, monkeypatch, capsys):   # -RunId finish-1206-r11 printed "no record"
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


def test_done_refused_while_a_live_run_has_no_learn_result(kit_env, tmp_path):   # tidy-22: testy-run-ends-via-launch, 6 hits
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
    assert launch.learn_pending([{**h, 'leaf': 'tidy.js'}], [str(wf)]) == []   # no Learn phase in the workflow


def test_self_record_takes_reencoded_args_by_canon(kit_env, tmp_path, capsys, monkeypatch):   # tidy-19: 9 MISMATCH, the step re-escaped the JSON
    from bossy.lib import launch, usage
    from _kit import paths
    monkeypatch.setattr(usage, 'workflow_config', lambda a, leaf='': {'steps': {'_': {'k': 1}, 'by': {}, 'refused': ['x']}})
    sent = '{"brief":"a—b","n":1}'
    f = tmp_path / 'args.json'
    f.write_text('{"brief": "a\\u2014b", "n": 1}', encoding='utf-8')   # same values, other bytes
    want, canon = paths.fnv(sent), launch.args_canon(json.loads(sent))
    assert launch._launch_self('tidy.js', 'r1', str(f), want, canon, '', '', False, True) == 0
    assert f'RECORDED tidy.js r1 (fnv {want})' in capsys.readouterr().out
    assert json.load(open(launch.self_launch_file('tidy.js', 'r1', want), encoding='utf-8'))['steps'] == {'_': {'k': 1}, 'by': {}}   # the run's pinned settings
    assert launch._launch_self('tidy.js', 'r1', str(f), want, '', '', '', False, True) == 1   # -Fnv alone: byte for byte
    f.write_text('{"brief":"other","n":1}', encoding='utf-8')
    assert launch._launch_self('tidy.js', 'r1', str(f), want, canon, '', '', False, True) == 1   # other values: refused
    assert 'MISMATCH' in capsys.readouterr().out


def test_tasks_finds_the_self_record_of_a_crlf_args_file(kit_env, tmp_path, capsys, monkeypatch):   # buildy 2026-12-09: -Tasks MISSING, killed the run
    from bossy.lib import launch, outcomes, usage
    monkeypatch.setattr(usage, 'workflow_config', lambda a, leaf='': {})
    monkeypatch.setattr(outcomes, 'launch_task_steps', lambda a, run, sf: [])
    f = tmp_path / 'args.json'
    f.write_bytes(b'\xef\xbb\xbf{\r\n "brief": "b",\r\n "n": 1\r\n}\r\n')
    canon = launch.args_canon(json.loads(launch.read_args(str(f))))   # buildy's record-args always passes -Canon
    assert launch._launch_self('buildy.js', 'r2', str(f), '', canon, '', '', False, True) == 0
    assert outcomes.launch_tasks_verb('r2', str(f)) == 0 and 'MISSING' not in capsys.readouterr().out
    assert launch.launch_args_json({'argsFile': str(f)}) == launch.read_args(str(f))


def test_tidy_digest_name_takes_the_folder(kit_env, tmp_path):   # new_name(kind, topic, dir): a `d=` keyword crashed tidy prep
    import datetime
    first = outcomes.digest_file(str(tmp_path), datetime.datetime(2026, 12, 5))
    assert osp.dirname(first) == str(tmp_path) and first.endswith('.md') and 'digest' in osp.basename(first)
