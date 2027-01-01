"""pokey results patch: a patch that cuts a text field, brings in a prose finding, a PASS whose text says NOT_TESTED or an untagged FAIL on a kit-caused console error is refused and one that drops evidence items keeps them, unless it says force; finalize's [Bug] naming area and QA findings Items. Usage: python -X utf8 kitlib/tests/kit_tests.py --area results-patch. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json
import os
import time

import pytest

from pokey.lib.results import results


@pytest.fixture(autouse=True)
def no_logins(tmp_path, monkeypatch):
    """`results patch` reads the logins file for its targets: here none, never the real one (a test that needs one sets its own)."""
    monkeypatch.setattr('pokey.lib.targets.targets_file', lambda: str(tmp_path / 'no-logins.json'))


def _run(tmp_path):
    d = tmp_path / 'T1'
    os.makedirs(d)
    (d / 'results.json').write_text(json.dumps({'checks': [{'id': 'X3', 'observed': 'list sorted [basis] Note: audit row kept', 'evidence': ['a.png', 'b.log']}]}), encoding='utf-8')
    return str(tmp_path)


def test_a_check_tested_after_all_loses_its_cause(tmp_path):
    """The cause of an untested check goes with a verdict, never on its own."""
    rd = _run(tmp_path)
    results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'result': 'NOT_TESTED', 'cause': 'env-data', 'env_fix': 'the seed order was missing'}}}))
    with pytest.raises(RuntimeError, match='X3.cause would'):
        results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'cause': ''}}}))
    assert 'patched T1' in results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'result': 'FAIL', 'defect': 'own', 'cause': ''}}}))   # tested after all


def test_patch_guards_text_and_evidence(tmp_path):
    """A patch that cuts text is refused; evidence files on disk are kept, missing ones drop; force drops all."""
    rd = _run(tmp_path)
    with pytest.raises(RuntimeError, match='drop evidence or cut text'):
        results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'observed': 'list sorted'}}}))
    # files on disk are kept, missing ones drop
    os.makedirs(tmp_path / 'T1' / 'evidence')
    (tmp_path / 'T1' / 'evidence' / 'a.png').write_bytes(b'x')
    out = results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'evidence': ['c.png']}}}))
    assert 'KEPT X3.evidence a.png' in out and 'b.log' not in out
    assert json.loads((tmp_path / 'T1' / 'results.json').read_text(encoding='utf-8'))['checks'][0]['evidence'] == ['c.png', 'a.png']
    assert 'patched T1' in results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'evidence': ['a.png', 'b.log', 'c.png'], 'result': 'PASS_WITH_NOTE'}}}))
    assert 'patched T1' in results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'result': 'PASS'}}}))   # an enum, not cut text
    assert 'patched T1' in results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'evidence': ['r.png'], 'firstAttempt': 'NOT_TESTED'}}}))   # an adopted retry
    assert 'patched T1' in results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'evidence': []}}, 'force': True}))
    (tmp_path / 'run.json').write_text(json.dumps({'title': 'r', 'items': [{'code': 'T1', 'subtasks': []}]}), encoding='utf-8')
    pf = tmp_path / 'p.json'
    pf.write_text(json.dumps({'set': {'X3': {'observed': 'list sorted [basis] Note: audit row kept ' + 'and the row moved down one place ' * 20}}}), encoding='utf-8')
    was = (tmp_path / 'T1' / 'results.json').read_text(encoding='utf-8')
    out = results('patch', run_dir=rd, code='T1', file=str(pf), check=True)   # -Check: the same verdict, nothing written
    assert out.startswith('ok T1') and 'FIT results.json checks[X3].observed' in out and (tmp_path / 'T1' / 'results.json').read_text(encoding='utf-8') == was
    with pytest.MonkeyPatch.context() as mp:   # a prose child that dies or times out is an error naming why, never "ok"
        from _kit import os_, proc
        real_run = os_.run_exe
        mp.setattr(os_, 'run_exe', lambda exe, args=(), *a, **k: proc.ExeResult(-1, '', 'python timed out after 120 s', True) if 'prose' in args else real_run(exe, args, *a, **k))
        for chk in (True, False):
            with pytest.raises(RuntimeError, match='prose check did not finish.*timed out after 120 s'):
                results('patch', run_dir=rd, code='T1', file=str(pf), check=chk)
    with pytest.MonkeyPatch.context() as mp:
        from pokey.lib import finalize
        mp.setattr(finalize, 'py_run', lambda *a, **k: (1, [], ['Traceback', 'MemoryError']))   # a crash exits 1, as findings do
        with pytest.raises(RuntimeError, match='note fit did not finish.*MemoryError'):
            results('patch', run_dir=rd, code='T1', file=str(pf), check=True)
    assert (tmp_path / 'T1' / 'results.json').read_text(encoding='utf-8') == was
    with pytest.MonkeyPatch.context() as mp:   # a run.json that is there and not read (a locked file) is no "ok"
        from pokey.lib import finalize
        real_read = finalize.read_json
        for got in (None, []):   # not read, or no object
            mp.setattr(finalize, 'read_json', lambda p, *a, got=got: got if str(p).endswith('run.json') else real_read(p, *a))
            with pytest.raises(RuntimeError, match='run.json is there but was not read'):
                results('patch', run_dir=rd, code='T1', file=str(pf), check=True)
        mp.setattr(finalize, 'read_json', lambda p, *a: None if '.patch-check-' in str(p) else real_read(p, *a))   # nor the file it judges
        with pytest.raises(RuntimeError, match='was not read'):
            results('patch', run_dir=rd, code='T1', file=str(pf), check=True)
    with pytest.MonkeyPatch.context() as mp:   # exit 2 is silent only for an unlisted kind, not for an unread templates.md or script
        from _kit import os_, proc
        said = []
        mp.setattr(os_, 'run_exe', lambda *a, **k: proc.ExeResult(2, '', said[-1]))
        for why, silent in (("kitbag prose: --kind 'x' unknown; use --kind <commit|mr> <file | ->", True),
                            ("kitbag prose: --kind 'commit' unknown; use --kind <> <file | ->", False), ("python: can't open file 'kitbag.py'", False)):
            said.append(why)
            assert (os_.prose_check('commit', 'some text') == []) is silent, why
    with pytest.MonkeyPatch.context() as mp:   # -Check: a report that cannot render, or the second verdict's child dying, is no "ok"
        from pokey.lib import finalize

        def seq(*rs):
            it = iter(rs)

            def f(*a, **k):
                if isinstance(r := next(it), Exception):
                    raise r
                return r
            return f
        mp.setattr(finalize, 'prose_now', seq(ValueError('bad row')))
        with pytest.raises(RuntimeError, match=r'-Check: not checked \(ValueError: bad row'):
            results('patch', run_dir=rd, code='T1', file=str(pf), check=True)
        mp.setattr(finalize, 'prose_now', seq((['Notes: 9 bullets (max 5)'], []), finalize.Unfinished('second died')))
        with pytest.raises(RuntimeError, match='second died; nothing written'):
            results('patch', run_dir=rd, code='T1', file=str(pf), check=True)
    with pytest.MonkeyPatch.context() as mp:   # a task spec over the word cap runs a second child: its death is named, not dropped
        from crafty.lib import tracker_verb
        got = iter([['(all): 900 words (max 300)'], ['prose check did not finish: x']])
        mp.setattr(tracker_verb, '_prose', lambda t: next(got))
        mp.setattr(tracker_verb, 'spec_gaps', lambda sp: [])
        mp.setattr(tracker_verb, 'task_render', lambda sp, t: {'name': 'n', 'description': 'd', 'decisions': []})
        mp.setattr(tracker_verb, 'task_text', lambda sp: 't')
        mp.setattr(tracker_verb.ti, 'set_spec_key', lambda sp, t: None)
        with pytest.raises(RuntimeError, match='did not finish: x: nothing was judged'):
            tracker_verb.publish_task_spec({'name': 'n'}, dry_run=True)
    with pytest.MonkeyPatch.context() as mp:   # the fit step fails: the patch says so, not "patched"
        from pokey.lib import finalize
        real, calls = finalize.py_run, []   # the dry-run verdict (first --fit call) stays real; the write-time fit fails
        mp.setattr(finalize, 'py_run', lambda *a, **k: (1, [], ['boom']) if '--fit' in a and calls else (calls.append(1), real(*a, **k))[1])
        with pytest.raises(RuntimeError, match='fitting the notes failed'):
            results('patch', run_dir=rd, code='T1', file=str(pf))
    out = results('patch', run_dir=rd, code='T1', file=str(pf))   # an over-cap observed is fitted (full text in an evidence file), never refused
    assert out.startswith('patched T1: 1 changed') and 'FIT results.json checks[X3].observed' in out and 'PROSE' not in out
    row = json.loads((tmp_path / 'T1' / 'results.json').read_text(encoding='utf-8'))['checks'][0]
    assert '(full text: T1-X3_90_full-observed.txt)' in row['observed'] and (tmp_path / 'T1' / 'evidence' / 'T1-X3_90_full-observed.txt').is_file()
    with pytest.raises(RuntimeError, match='status PASS but the text says NOT_TESTED: X3'):   # publish counts the status, not the text
        results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'verify': 'NOT_TESTED | pre-fix build never run'}}}))
    out = results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'result': 'PASS'}}}))   # a field the patch did not write: no refusal
    assert out.startswith('patched T1: 1 changed') and 'PROSE ' not in out   # the fitted note is within the caps
    with pytest.raises(RuntimeError, match='FAIL citing a console error the kit browser causes: X4'):   # NG05604: the kit's own service-worker block
        results('patch', run_dir=rd, code='T1', patch=json.dumps({'add': [{'id': 'X4', 'result': 'FAIL', 'observed': 'Console shows NG05604 vs none.'}]}))
    tf = tmp_path / 'targets.json'   # the run's target turns the block off (browser.diskCache): a real NG05604, a plain FAIL
    tf.write_text(json.dumps({'targets': {'t': {'browser': {'diskCache': True}}}}), encoding='utf-8')
    (tmp_path / 'run.json').write_text(json.dumps({'title': 'r', 'target': 't', 'items': [{'code': 'T1', 'subtasks': []}]}), encoding='utf-8')
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr('pokey.lib.targets.targets_file', lambda: str(tf))
        assert 'patched T1' in results('patch', run_dir=rd, code='T1', patch=json.dumps({'add': [{'id': 'X5', 'result': 'FAIL', 'observed': 'Console shows NG05604 vs none.'}]}))
    assert 'patched T1' in results('patch', run_dir=rd, code='T1', patch=json.dumps({'add': [{'id': 'X4', 'result': 'FAIL', 'observed': 'Save gives 500 vs saved; NG05604 kit-caused.'}]}))
    with pytest.raises(RuntimeError, match=r'over the prose limits.*data_created\[d1\]\.note'):   # a top note it brings in refuses as -Check does
        results('patch', run_dir=rd, code='T1', patch=json.dumps({'top': {'data_created': [{'id': 'd1', 'note': 'one row. ' * 45}]}}))
    was = (tmp_path / 'T1' / 'results.json').read_text(encoding='utf-8')
    with pytest.raises(RuntimeError, match=r'findings\[0\] \(30 words\): a sentence of 30 words.*findings\[1\] \(30 words\): a sentence of 30 words'):   # every over-cap field in one refusal
        results('patch', run_dir=rd, code='T1', patch=json.dumps({'top': {'findings': [' '.join(['alpha'] * 30) + '.', ' '.join(['beta'] * 30) + '.']}}))
    assert (tmp_path / 'T1' / 'results.json').read_text(encoding='utf-8') == was and not list((tmp_path / 'T1').glob('.patch-check-*'))
    assert 'patched T1' in results('patch', run_dir=rd, code='T1', patch=json.dumps({'add': [{'id': 7, 'result': 'PASS', 'observed': 'Re-run: list sorted [basis] Note: audit row kept.'}]}))   # an old sentence quoted in another field: not this patch's
    with pytest.raises(RuntimeError, match='not both'):
        results('patch', run_dir=rd, code='T1', file=str(pf), patch='{}')
    with pytest.raises(RuntimeError, match='-Code <item code> is required'):
        results('patch', run_dir=rd, patch='{}')
    from pokey.lib import prepare
    recs = []
    saved = lambda: json.loads(results('saved', run_dir=rd).removeprefix('SAVED '))   # dec-stopped: a resumed testy skips these
    rows = [c['result'] for c in json.loads((tmp_path / 'T1' / 'results.json').read_text(encoding='utf-8'))['checks']]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(prepare, 'deploy_records', lambda: recs)
        assert saved() == {}   # tested, neither held nor published: run again
        with pytest.raises(RuntimeError, match='-EnvFix is not JSON'):
            results('hold', run_dir=rd, code='T1', why='env', env_fix='{bad')
        assert saved() == {}   # refused: no held.json
        results('hold', run_dir=rd, code='T1', why='env')
        assert saved() == {'T1': {'state': 'held', 'n': {r: rows.count(r) for r in rows}}}
        fj = tmp_path / 'T1' / 'finalize.json'   # seat acquire's ALREADY reads the same verdict
        (tmp_path / 'run.json').write_text(json.dumps({'target': 't', 'items': [{'code': 'T1', 'subtasks': [{'id': 'K-1', 'mrs': 'g/a!1'}]}]}), encoding='utf-8')
        fj.write_text(json.dumps({'subtasks': [{'id': 'K-1', 'commentFailed': True}]}), encoding='utf-8')
        assert saved()['T1']['state'] == 'partial'   # a publish cut short: finalize again, no retest
        fj.write_text('{}', encoding='utf-8')
        assert saved()['T1']['state'] == 'partial'   # K-1 has no record
        from pokey.lib.seat import already
        assert already(rd, 'T1').endswith('cut short: pokey.py finalize -Code T1')
        fj.write_text(json.dumps({'subtasks': [{'id': 'K-1', 'bugError': 'tracker down'}]}), encoding='utf-8')
        assert saved()['T1']['bugError'] == 'tracker down' and 'new defects not recorded (tracker down)' in already(rd, 'T1')
        fj.write_text(json.dumps({'subtasks': [{'id': 'K-1'}]}), encoding='utf-8')
        recs.append({'target': 't', 'at': '2000-01-01T00:00:00+00:00', 'mrs': ['a!1']})   # deployed before the test: still saved
        assert saved()['T1']['state'] == 'published' and already(rd, 'T1') == 'ALREADY: T1 was finished and published'
        rj, old = tmp_path / 'T1' / 'results.json', time.time() - 7200   # tested on the old build, published after the new deploy
        os.utime(rj, (old, old))
        recs.append({'target': 't', 'at': time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime(old + 3600)), 'mrs': ['a!1']})
        (tmp_path / 'run.json').write_text(json.dumps({'target': 't', 'items': [{'code': 'T1', 'localEnv': 'dev', 'subtasks': [{'id': 'K-1', 'mrs': 'g/a!1'}]}]}), encoding='utf-8')
        assert saved()['T1']['state'] == 'published'   # a local item: remote deploys never age it
        (tmp_path / 'run.json').write_text(json.dumps({'target': 't', 'items': [{'code': 'T1', 'subtasks': [{'id': 'K-1', 'mrs': 'g/a!1'}]}]}), encoding='utf-8')
        (tmp_path / 'T1' / 'results-retry.json').write_text('{}', encoding='utf-8')   # that round's retry goes with it
        assert already(rd, 'T1') == '' and not fj.exists() and list((tmp_path / 'T1').glob('round*/finalize.json')) and not (tmp_path / 'T1' / 'results-retry.json').exists()   # that round archived: tests afresh


def test_another_runs_results_are_refused(tmp_path, capsys):
    """Rows of another task, or files written before run.json started, are no saved result: SAVED, seat, patch, finalize and launch -Check refuse them."""
    from bossy.lib.launch import launch
    from pokey.lib.finalize import finalize
    from pokey.lib.seat import already
    rd = str(tmp_path / 'qa')
    d = tmp_path / 'qa' / 'T1'
    os.makedirs(d)
    run = {'started': time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(time.time() - 3600)), 'target': 't',
           'items': [{'code': 'T1', 'subtasks': [{'id': 'K-1'}]}]}
    (tmp_path / 'qa' / 'run.json').write_text(json.dumps(run), encoding='utf-8')
    args = tmp_path / 'args.json'
    args.write_text(json.dumps({'runDir': rd}), encoding='utf-8')
    put = lambda name, v: (d / name).write_text(json.dumps(v), encoding='utf-8')
    rows = lambda task: {'checks': [{'id': 'C1', 'subtask_id': task, 'result': 'PASS'}]}
    saved = lambda: json.loads(results('saved', run_dir=rd).removeprefix('SAVED '))
    check = lambda: launch(check=True, script='testy.js', args_file=str(args))
    # a live item as a running testy holds it: results, its scoped retry, a publish record, all of this run
    put('results.json', rows('k-1'))
    put('results-retry.json', rows('K-1'))
    put('finalize.json', {'subtasks': [{'id': 'K-1'}]})
    assert saved()['T1']['state'] == 'published' and check() == 0
    old = time.time() - 40 * 86400
    for name, v, age, why in (('results.json', rows('K-9'), None, 'rows of K-9, not K-1'), ('results.json', rows('K-1'), old, 'written before run.json started'),
                              ('finalize.json', {'subtasks': [{'id': 'K-9'}]}, None, 'rows of K-9, not K-1'),
                              ('results-retry.json', rows('K-9'), None, 'rows of K-9, not K-1'), ('held.json', {'code': 'T1'}, old, 'written before run.json started')):
        for f in d.glob('*.json'):
            f.unlink()
        put(name, v)
        if age:
            os.utime(d / name, (age, age))
        got = saved()['T1']
        assert got['state'] == 'stale' and name in got['why'] and why in got['why'] and got['use'] == rd.replace('\\', '/') + '-2', got
        with pytest.raises(RuntimeError, match='STALE RESULTS'):
            already(rd, 'T1')
        capsys.readouterr()
        assert check() == 1 and 'STALE RESULTS' in capsys.readouterr().out
        with pytest.raises(RuntimeError, match='STALE RESULTS'):
            finalize(run_dir=rd, code='T1', no_tracker=True)
        if name == 'results.json':
            with pytest.raises(RuntimeError, match='STALE RESULTS'):
                results('patch', run_dir=rd, code='T1', patch='{}')
    args.write_text(json.dumps({'runDir': rd, 'only': ['T2']}), encoding='utf-8')
    assert check() == 0   # an item the launch leaves out


def test_browser_watch_tags_kit_caused_console_errors():
    from pokey.lib import browser   # browser.watch tags them at capture: kitCaused, out of failed / jsErrors; browser.diskCache on: real ones
    on, msg = {}, lambda t: type('M', (), {'type': 'error', 'text': t})()
    page = type('Page', (), {'url': 'u', 'on': lambda self, ev, fn: on.__setitem__(ev, fn)})()
    for bo in ({}, {'diskCache': True}):
        net = browser.watch(page, None, bo)
        on['console'](msg('NG05604'))
        on['console'](msg('TypeError: options.find'))
        on['pageerror'](Exception('SecurityError: caching service worker is off in kit browsers'))
        assert [c['kitCaused'] for c in net['console']] + [net['jsErrors']] == ([True, False, True, 0] if not bo else [False, False, 1])


def test_seat_gate_failure_is_no_wait(tmp_path, monkeypatch, capsys):   # only the gate's wait (3, timeout -1) reruns; a crash: FAILED exit 1
    import contextlib
    from pokey.lib import seat
    sx = type('Sx', (), {'seats': str(tmp_path), 'dir': str(tmp_path), 'list': lambda self: [], 'locked': lambda self: contextlib.nullcontext()})()
    for rc, want, line, said in ((3, 4, 'STILL WAITING', []), (-1, 4, 'STILL WAITING', []), (2, 1, 'FAILED memory gate exit 2: Traceback boom', []),
                                 (3, 5, 'seat: STOP (r): not started', ['[gate] STOP (r): not started; end your turn'])):   # a STOP: leave, never "run again"
        monkeypatch.setattr(seat, 'kit_cmd', lambda *a, rc=rc, said=said, **k: (rc, ['queued for memory', 'Traceback boom'] + said))
        assert seat._acquire(sx, 'test:T1@r', 'web', {}, '', '', 'w1', 1, 0, '', '', 'r', 1.0, 'T1') == want and line in capsys.readouterr().out


def test_finalize_counts_and_hash_follow_patched_results(tmp_path, monkeypatch):
    """Counts and the results hash reflect patched results; an unconfirmed FAIL counts as unproven."""
    from _kit import config
    from pokey.lib.finalize import new_defect, result_counts, results_hash
    real = config.setting
    monkeypatch.setattr(config, 'setting', lambda k, d=None: r'^N\d' if k == 'qa.newDefectIdRx' else real(k, d))   # no class: the id decides
    assert new_defect({'id': 'N1'}) and not new_defect({'id': 'X1'}) and not new_defect({'id': 'N1', 'defect': 'own'})
    assert not new_defect({'id': 'N1', 'knownBug': 'B-1'}) and 'unproven N1' in result_counts([{'id': 'N1', 'result': 'FAIL', 'verify': 'inconclusive | ?'}])
    monkeypatch.setattr(config, 'setting', real)
    rd = _run(tmp_path)
    before = results_hash(json.loads((tmp_path / 'T1' / 'results.json').read_text(encoding='utf-8'))['checks'])
    results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'result': 'FAIL', 'defect': 'new', 'verify': 'inconclusive | Re-test inconclusive'}},
                                                             'add': [{'id': 'A1n', 'result': 'NOT_TESTED'}]}))
    checks = json.loads((tmp_path / 'T1' / 'results.json').read_text(encoding='utf-8'))['checks']
    got = result_counts(checks)
    assert 'FAIL 1 (X3)' in got and 'NOT_TESTED 1 (A1n)' in got and 'unproven X3' in got
    assert results_hash(checks) != before   # -Check names the correction
    proved = [{**c, 'verify': 'confirmed | seen again'} if c['id'] == 'X3' else c for c in checks]
    assert results_hash(proved) != results_hash(checks) and 'unproven' not in result_counts(proved)
    # a new defect in the task's own scope (its checks' pipeline, its MR, its title) fails the task; a shared screenshot, a sibling's
    # note of another task's MR, a title word on the screen, an unproven one: not
    task = {'id': 't', 'name': '[Backend Unit Test] MetalRate moved out of packs — Dev', 'mrs': 'grp/java!7'}
    planned = {'id': 'C1', 'result': 'PASS', 'subtask_id': 't', 'what_was_done': 'Read pipeline #3176 test report; deploy holds web!61', 'evidence': ['T1-C1_01.png']}
    x = lambda **k: [planned, {'id': 'X1', 'result': 'FAIL', 'defect': 'new', 'subtask_id': 't', 'evidence': ['T1-C1_01.png'], 'verify': 'confirmed | seen again', **k}]
    for row in ({'screen': 'CI unit job (https://h/g/p/-/pipelines/3176)'}, {'what_was_done': 'diffed https://h/grp/java/-/merge_requests/7'},
                {'observed': 'MetalRate moved out of packs fails'}):
        assert 'own scope X1' in result_counts(x(**row), tasks=[task])
    for row in ({'screen': 'Orders list (pipeline 99999)'}, {'what_was_done': 'regression from web!61'}, {'screen': 'MetalRate moved out of packs'},
                {'screen': 'CI (pipeline 3176)', 'verify': 'inconclusive | ?'}):
        assert 'own scope' not in result_counts(x(**row), tasks=[task]), row
    other = x(defect='other', screen='Exports (pipeline 99999)', verify='inconclusive | ?')   # another feature's defect: counted and held like new
    assert 'unproven X1' in result_counts(other, tasks=[task]) and 'own scope X1' in result_counts(x(defect='other', observed='MetalRate moved out of packs fails'), tasks=[task])


def test_an_unknown_result_word_or_a_lost_open_row_is_never_published(tmp_path, capsys):
    """A result outside RESULTS counts nowhere, so it closed the task; a file with fewer open rows than the answer hides a failure."""
    from pokey.lib.finalize import finalize
    rd, f = _run(tmp_path), tmp_path / 'T1' / 'results.json'
    (tmp_path / 'run.json').write_text(json.dumps({'title': 'r', 'items': [{'code': 'T1', 'subtasks': []}]}), encoding='utf-8')
    base = json.loads(f.read_text(encoding='utf-8'))
    first = base['checks'][0]['id']

    def said(word, **k):
        rows = [dict(c, evidence=[], result='PASS') for c in base['checks']]
        if word is None:
            rows[0].pop('result')
        else:
            rows[0]['result'] = word
        f.write_text(json.dumps({**base, 'checks': rows}), encoding='utf-8')
        out = ''
        try:
            finalize(run_dir=rd, code='T1', no_tracker=True, **k)
        except BaseException as e:   # later checks of this bare run are not under test
            out = str(e)
        return out + capsys.readouterr().out
    for word, shown in (('FAILED', 'FAILED'), ('BLOCKED', 'BLOCKED'), ('PASSED', 'PASSED'), ('', 'empty'), (None, 'empty')):
        for k in ({'check': True}, {}):
            assert f'does not know: {first} ({shown})' in (out := said(word, **k)), (word, k, out[-300:])
        assert not (tmp_path / 'T1' / 'finalize.json').exists(), word
    for word in ('PASS', 'fail', 'OUT_OF_SCOPE'):   # any case, as a publish counts them
        assert 'does not know' not in said(word, check=True), word
    lost = 'the workflow sent 1'
    assert lost in said('PASS', check=True, expect_open=1) and lost in said('PASS', expect_open=1)   # the answer had a failure, the file has none
    assert lost not in said('fail', check=True, expect_open=1) and 'the workflow sent 0' in said('fail', check=True, expect_open=0)
    for p in ({'set': {first: {'result': 'FAILED'}}}, {'add': [{'id': 'X9'}]}, {'set': {first: {'cause': 'x'}}, 'add': [{'id': first, 'result': 'BOGUS'}]}):
        with pytest.raises(RuntimeError, match='does not know'):
            results('patch', run_dir=rd, code='T1', patch=json.dumps(p))
    said('FAILED', check=True)
    for p in ({'set': {first: {'cause': 'seen'}}}, {'add': [{'id': first, 'cause': 'seen'}]}):   # not its word: written, and the finish still refuses the row
        results('patch', run_dir=rd, code='T1', patch=json.dumps(p))
    with pytest.raises(RuntimeError, match='does not know'):
        finalize(run_dir=rd, code='T1', no_tracker=True)


def test_finalize_refuses_only_a_shorter_results_file(tmp_path, capsys):
    """The workflow's answer may hold fewer rows than the tester saved: only a file with fewer rows than sent is a truncated copy."""
    from pokey.lib.finalize import finalize
    rd = _run(tmp_path)
    (tmp_path / 'run.json').write_text(json.dumps({'title': 'r', 'items': [{'code': 'T1', 'subtasks': []}]}), encoding='utf-8')
    n = len(json.loads((tmp_path / 'T1' / 'results.json').read_text(encoding='utf-8'))['checks'])
    results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'result': 'FAIL'}}}))   # a row that opens a verdict
    for sent, opened, want in ((n + 1, -1, 'a truncated copy'), (n - 1, -1, '1 row(s) more than'), (n - 1, 0, 'the workflow sent 0')):
        said = ''
        try:
            finalize(run_dir=rd, code='T1', check=True, expect_checks=sent, expect_open=opened)
        except BaseException as e:   # later checks of this bare run are not under test
            said = str(e)
        assert want in said + capsys.readouterr().out, (sent, opened, said[-300:])
    for sub in ('shots', 'evidence'):   # one name in both folders: the publish would take either
        (tmp_path / 'T1' / sub).mkdir(exist_ok=True)
        (tmp_path / 'T1' / sub / 'T1-B1_09_same.json').write_text(sub)
    res = json.loads((tmp_path / 'T1' / 'results.json').read_text(encoding='utf-8'))   # its other files are not here
    (tmp_path / 'T1' / 'results.json').write_text(json.dumps({**res, 'checks': [{**c, 'evidence': []} for c in res['checks']]}), encoding='utf-8')
    for check in (True, False):
        said = ''
        try:
            finalize(run_dir=rd, code='T1', check=check, no_tracker=True)
        except BaseException as e:
            said = str(e)
        assert 'in both shots/ and evidence/' in said + capsys.readouterr().out, (check, said)


def test_finalize_findings_join_the_task_items(monkeypatch):
    """QA findings become Items on the tested task (one write, the owner's text kept, a list made when missing); other text: a Scope section."""
    from _kit import tracker
    from crafty.lib import tracker_verb as tv
    desc = {'t': 'Goal: export\n\n**Items:**\n- E1 export csv\n- E2 header\n\n**Acceptance:** ok', 'u': 'Goal only'}
    writes = []
    monkeypatch.setattr(tracker, 'get_task', lambda i: {'name': i, 'description': desc[i]})
    monkeypatch.setattr(tracker, 'set_description', lambda i, d: writes.append((i, d)))
    tv.add_scope('t', ['QA1 (QA findings): Export · check T1 X1', 'QA2 (QA findings): Export · check T1 X2'])
    tv.add_scope('u', 'QA1 (QA findings): Orders')
    tv.add_scope('u', 'also cover the PDF export')
    assert writes[0] == ('t', 'Goal: export\n\n**Items:**\n- E1 export csv\n- E2 header\n- QA1 (QA findings): Export · check T1 X1\n- QA2 (QA findings): Export · check T1 X2\n\n**Acceptance:** ok')
    assert writes[1] == ('u', 'Goal only\n\n**Items:**\n- QA1 (QA findings): Orders') and '**Scope (extended ' in writes[2][1]
    from bossy.lib.task_rollup import desc_item_ids
    assert desc_item_ids(writes[0][1]) == ['E1', 'E2', 'QA1', 'QA2']   # the Items checklist ticks them by the MRs naming them
    from pokey.lib.finalize import qa_items
    done, key = {}, lambda c: f"t|T1|{c['id']}"
    rows = [{'id': 'X1', 'screen': 'Export', 'what_was_done': 'clicked CSV', 'observed': 'x ' * 100}, {'id': 'X2', 'screen': 'Export'}]
    add = qa_items(writes[0][1], rows, done, key, 'T1', lambda c: '[a.png](u)')
    assert [a.split(' (')[0] for a in add] == ['QA3', 'QA4'] and done == {'t|T1|X1': 'QA3', 't|T1|X2': 'QA4'} and '…' in add[0] and 'evidence: [a.png](u)' in add[1]
    assert qa_items(writes[0][1], rows, done, key, 'T1') == []   # a re-run adds nothing twice
    old = '- QA1 (QA findings): Export · check T1 X1 · steps: a · saw: b · evidence: none'   # a later run, no signature: screen + check
    assert qa_items(old, [{'id': 'X1', 'screen': 'Export', 'observed': 'other words'}], {}, key, 'T1') == []
    assert qa_items(old, [{'id': 'X1', 'screen': 'Import'}], {}, key, 'T1')[0].startswith('QA2 ')
    # file_findings: same feature -> Items + one comment, other -> one top-level [Bug]; saved after each write; a failed comment
    # or a re-run never adds twice; a retest's same signature reuses its Item; no bug list for an other -> refused
    from _kit import jsonio
    from pokey.lib import finalize as fz
    state, scoped, bugs, said = {}, [], [], []
    monkeypatch.setattr(tracker, 'clear_memo', lambda i: None)
    monkeypatch.setattr(tracker, 'get_task', lambda i: {'name': 'T', 'description': '**Items:**\n- QA1 (QA findings): old'})
    monkeypatch.setattr(tv, 'add_scope', lambda t, a: scoped.append(list(a)))
    monkeypatch.setattr(tracker, 'set_comment', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('code refused')))
    monkeypatch.setattr(tracker, 'add_ask_bug', lambda ask, *a, **k: bugs.append((ask, k.get('top'))) or {'id': 'B-7', 'url': 'u/B-7'})
    monkeypatch.setattr(tracker, 'add_comment', lambda t, x: said.append(t))
    monkeypatch.setattr(jsonio, 'read_state', lambda f: state)
    monkeypatch.setattr(jsonio, 'update_task_index', lambda t, fn: fn(state))
    monkeypatch.setattr(fz, 'task_link', lambda t: '')
    def tries(fn, what):   # try_say: a failure is a warning, never a stop
        try:
            return fn()
        except RuntimeError:
            return None
    x = {'code': 'T1', 'title': 'run', 'date': 'd', 'report': 'r', 'fmt': lambda c, h='': f"### {h or c['id']} — s", 'evidence': lambda c: '', 'list': 'L',
         'owner': '', 'can_create': True, 'bug': '[Bug]', 'try': tries}
    defects = [{'id': 'X1', 'defect': 'new', 'signature': 'orders.ts:12'}, {'id': 'X2', 'defect': 'new'}, {'id': 'X3', 'defect': 'other'}]
    done, saves = {}, []
    got = fz.file_findings({'id': 't', 'name': 'T'}, defects, done, lambda: saves.append(dict(done)), x)
    assert got == {'items': ['QA2', 'QA3'], 'bugs': ['B-7'], 'missing': []} and bugs == [('', True)] and said == ['t'] and len(saves) == 2
    assert fz.file_findings({'id': 't', 'name': 'T'}, defects, done, lambda: None, x)['items'] == ['QA2', 'QA3'] and len(scoped) == 1 and len(bugs) == 1
    again = fz.file_findings({'id': 't', 'name': 'T'}, [{'id': 'X9', 'defect': 'new', 'signature': 'orders.ts:12'}], {}, lambda: None, {**x, 'code': 'T4'})
    assert again['items'] == ['QA2'] and len(scoped) == 1   # the retest's defect is still QA2
    with pytest.raises(RuntimeError, match='no tracker list'):
        fz.file_findings({'id': 't'}, defects, {}, lambda: None, {**x, 'can_create': False})
    # another feature's [Bug] is never a subtask, also not under the tested task's open umbrella parent (owner 2026-12-31): no ask, no move
    tasks = {'t': {'name': 'T', 'parent': 'P'}, 'P': {'name': 'Epic', 'status': 'open', 'list': 'LP'}}
    calls = []
    monkeypatch.setattr(tracker, 'get_task', lambda i: tasks.get(i) or {})
    monkeypatch.setattr(tracker, 'move_task', lambda *a, **k: calls.append('move'))
    monkeypatch.setattr(tracker, 'add_ask_bug', lambda ask, *a, **k: calls.append((ask, k.get('top'), k.get('list_id'), a[2])) or {'id': 'B-8', 'action': 'created'})
    left = {'move|B-1': 'P'}   # a move an older finalize left open is not done either
    assert fz.file_findings({'id': 't', 'name': 'T'}, defects[2:], left, lambda: None, x)['bugs'] == ['B-8']
    assert calls == [('', True, 'L', ['QA run **run** (d) found it while testing T (t): r'])]


def test_prepare_refuses_unknown_target_group(tmp_path, monkeypatch, capsys):
    """An unknown qa.targets group, an unknown job key or named tasks none readable are refused before any run folder is written;
    -RunDir prints counts + the run.json path, never the run."""
    from _kit import tracker
    from pokey.lib.prepare import _prepare, prepare
    (tmp_path / 'run.json').write_text(json.dumps({'runDir': str(tmp_path), 'items': [{'code': 'T1', 'title': 'x' * 900}], 'left': [{}, {}]}), encoding='utf-8')
    assert prepare(run_dir=str(tmp_path)) == 0
    out = json.loads(capsys.readouterr().out.strip().removeprefix('RUN '))
    assert out == {'runDir': str(tmp_path), 'file': f"{tmp_path.as_posix()}/run.json", 'itemCount': 1, 'leftOut': 2}
    monkeypatch.setattr(tracker, 'get_task', lambda t: {'name': 'one'} if t == 't1' else None)
    (tf := tmp_path / 'targets.local.json').write_text('{"targets": {}}', encoding='utf-8')   # never the main checkout's logins file
    monkeypatch.setattr('pokey.lib.targets.targets_file', lambda: str(tf))
    job = json.dumps({'runFolder': str(tmp_path / 'testy-x'), 'target': 'no-such-group-zz', 'tasks': ['t1']})
    with pytest.raises(RuntimeError, match='no qa.targets.no-such-group-zz group'):
        list(_prepare(job, False, ''))
    spread = {**dict(enumerate('t1')), 'runFolder': str(tmp_path / 'testy-x'), 'target': 'no-such-group-zz'}   # a select string spread into the job
    with pytest.raises(RuntimeError, match='unknown job key'):
        list(_prepare(json.dumps(spread), False, ''))
    with pytest.raises(RuntimeError, match='none of the named tasks t8, t9'):
        list(_prepare(json.dumps({'runFolder': str(tmp_path / 'testy-x'), 'target': 'no-such-group-zz', 'tasks': 't8, t9'}), False, ''))
    for empty in ([], [''], ' '):   # a select with no id never becomes a status sweep
        with pytest.raises(RuntimeError, match='tasks names no task id'):
            list(_prepare(json.dumps({'runFolder': str(tmp_path / 'testy-x'), 'target': 'no-such-group-zz', 'tasks': empty}), False, ''))
    with monkeypatch.context() as mp, pytest.raises(RuntimeError, match='Missing .*nosuch.json - run bossy.py setup -WriteLocal'):   # no logins file: refused
        mp.setattr('pokey.lib.targets.targets_file', lambda: str(tmp_path / 'nosuch.json'))
        list(_prepare(json.dumps({'runFolder': str(tmp_path / 'testy-x'), 'target': 'no-such-group-zz', 'tasks': ['t1']}), False, ''))
    assert not (tmp_path / 'testy-x').exists()
    from _kit import cli
    from pokey.lib.finalize import finalize
    for call, said in ((lambda: prepare(), 'usage: pokey.py prepare -Job'),   # usage errors: exit 2, the text on stderr (testy waits on EXIT=)
                       (lambda: finalize(run_dir=str(tmp_path / 'nosuch'), code='T1', results='r.json'), r'(?s)works only with -Check.*EXIT=2'),
                       (lambda: finalize(run_dir=str(tmp_path / 'nosuch'), code='T1', check=True), r'(?s)Cannot find path.*EXIT=2')):
        with pytest.raises(cli.Stop, match=said) as e:
            call()
        assert e.value.code == 2


def test_a_made_run_name_skips_folders_with_files(tmp_path, monkeypatch):
    """<testy-id> takes the next number whose folder holds no file; a typed name is still refused."""
    from pokey.lib import common, prepare, targets
    (tf := tmp_path / 'targets.local.json').write_text('{"targets": {}}', encoding='utf-8')
    monkeypatch.setattr(targets, 'targets_file', lambda: str(tf))
    monkeypatch.setattr(targets, 'resolve_target', lambda tl, t: {'name': t})
    monkeypatch.setattr(prepare, '_candidates', lambda *a: ({}, 0))
    monkeypatch.setattr(prepare, 'guide_doc_spec', lambda: None)
    monkeypatch.setattr(common, 'kit_cmd', lambda *a, **k: None)
    for n in range(1, 13):
        (tmp_path / f'testy-web-{n}' / 'guides').mkdir(parents=True)
        (tmp_path / f'testy-web-{n}' / 'run.json').write_text('{}', encoding='utf-8')
    (tmp_path / 'testy-web-13' / 'guides').mkdir(parents=True)   # no file in it: free
    made = iter(range(1, 99))
    monkeypatch.setattr(common, 'naming_next', lambda kind, *a: f'{kind}-web-{next(made)}')
    job = lambda folder: list(prepare._prepare(json.dumps({'runFolder': f'{tmp_path.as_posix()}/{folder}', 'target': 'hm-st', 'all': True}), False, ''))
    job('<testy-id>')
    assert json.loads((tmp_path / 'testy-web-13' / 'run.json').read_text(encoding='utf-8'))['runDir'].endswith('/testy-web-13')
    with pytest.raises(RuntimeError, match='testy-web-3 exists with files'):
        job('testy-web-3')


def test_guide_map_ranges_match_headings(tmp_path):
    """A long guide gets one Sections line whose L<a> is each heading's new line; a short or mapped guide is left alone."""
    from pokey.lib.prepare import add_guide_map
    body = ['# Guide: x'] + [x for n in range(50) for x in (f'## Part {n}', *[f'row {n}.{k}' for k in range(5)])]
    g = tmp_path / 'g.md'
    g.write_text('\n'.join(body) + '\n', encoding='utf-8')
    add_guide_map(str(g))
    ls = g.read_text(encoding='utf-8').splitlines()
    assert ls[1].startswith('Sections: ') and ls[2] == ''
    assert ls[int(ls[1].split(' L')[1].split('-')[0]) - 1] == '## Part 0' and ls[1].endswith('(rest)')
    before = g.read_text(encoding='utf-8')
    add_guide_map(str(g))
    assert g.read_text(encoding='utf-8') == before
    s = tmp_path / 's.md'
    s.write_text('# Guide\n\n## A\nrow\n', encoding='utf-8')
    add_guide_map(str(s))
    assert s.read_text(encoding='utf-8') == '# Guide\n\n## A\nrow\n'


def test_an_unread_change_list_proves_no_path_absent(monkeypatch):
    from _kit import host
    from pokey.lib import prepare
    monkeypatch.setattr(prepare, 'task_mrs', lambda d, t: ['a!1'])
    monkeypatch.setattr(host, 'host_project', lambda *a, **k: 'g/a')
    for ch, why in ((None, 'not read'), ({'changes': [{'new_path': 'x'}]}, 'no qa.targets.test rule')):
        monkeypatch.setattr(host, 'invoke', lambda v, a, **k: ch)
        it, _, left = prepare._item_for('t', {}, 'n', '', {'target': 'test', 'rules': [{'pathRegex': '^api/', 'target': 'hm'}], 'by_deploy': [], 'local': ''}, None)
        assert it is None and why in left, left
    from _kit import tracker
    monkeypatch.setattr(host, 'invoke', lambda v, a, **k: {'changes': [{'new_path': 'api/x'}]})
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {})
    monkeypatch.setattr(tracker, 'tr_can', lambda c: False)
    it, _, left = prepare._item_for('t', {'status': 'in test'}, 'n', '', {'target': 'test', 'rules': [{'pathRegex': '^api/', 'target': 'test'}], 'by_deploy': [], 'local': ''}, None)
    assert it and it['subtasks'][0]['status'] == 'in test', left   # finalize compares it with the status at publish


def test_prepare_group_resolves_by_deployment(monkeypatch, tmp_path):
    """A deploy group resolves to the target where the MRs are deployed; local and unknown groups are not deploy groups.
    Deploy rows come in-process on one Probe per prepare: shared over tasks, failed answers asked again, a new prepare starts fresh."""
    from pokey.lib import deployed as dp, prepare
    from pokey.lib.prepare import deploy_group, live_target
    rows = {'rm-st': [{'mr': 'a!1', 'state': 'N/A', 'detail': 'n/a for rm-st'}], 'hm-st': [{'mr': 'a!1', 'state': 'DEPLOYED'}], 'x': [{'mr': 'a!1', 'state': 'NOT-DEPLOYED'}]}
    dep = lambda mrs, t: rows[t]
    assert live_target(['a!1'], ['rm-st', 'x', 'hm-st'], dep) == 'hm-st' and live_target(['a!1'], ['rm-st', 'x'], dep) == ''
    assert deploy_group('test') and not deploy_group('local') and not deploy_group('no-such-group-zz')
    assert prepare.task_mrs('see HTTPS://H/G/svc/-/MERGE_REQUESTS/12 and https://h/o/p/_git/web/pullrequest/3', None) == ['svc!12', 'web!3']
    seen = []
    monkeypatch.setattr(dp, 'Probe', lambda: type('P', (), {'memo': {}})())
    monkeypatch.setattr(dp, 'deployed_rows', lambda mrs, t, probe=None: (seen.append(probe), probe.memo.update({'ok': 1, 'bad': None}), rows[t])[2])
    prepare.PROBE.clear()
    assert prepare.deployed_rows(['a!1'], 'hm-st') == rows['hm-st'] and prepare.deployed_rows(['b!2'], 'x') == rows['x']
    assert seen[0] is seen[1] and seen[0].memo == {'ok': 1}
    with pytest.raises(RuntimeError):
        list(prepare._prepare('{}', False, ''))
    assert not prepare.PROBE
    # a rerun selection leaves out a task fully tested after the last deploy of its MRs there (dec-stopped)
    runs = [{'env': 'hm-st', 'run': 'r1', 'code': 'T1', 'notTested': 0, 'at': '2026-12-20T10:00:00+00:00'}]
    monkeypatch.setattr(prepare, 'read_state', lambda f: {'envRuns': runs})
    rec = lambda at, **k: {'target': 'hm-st', 'at': at, 'mrs': [], **k}
    assert prepare.tested_on_deploy('t', ['g/a!1'], 'hm-st', [rec('2026-12-20T09:00:00+00:00', mrs=['a!1'])]) == runs[0]
    assert prepare.tested_on_deploy('t', ['a!1'], 'hm-st', [rec('2026-12-20T09:00:00+00:00', batch=['g/a!1, b!2'])]) == runs[0]
    assert prepare.tested_on_deploy('t', ['a!1'], 'hm-st', [rec('2026-12-20T11:00:00+00:00', mrs=['a!1'])]) is None   # deployed again since
    assert prepare.tested_on_deploy('t', ['a!1'], 'hm-st', [rec('2026-12-20T09:00:00+00:00', mrs=['b!2'])]) is None   # its deploy unproven
    assert prepare.tested_on_deploy('t', ['a!1', 'b!2'], 'hm-st', [rec('2026-12-20T09:00:00+00:00', mrs=['a!1'])]) is None   # a newer fix without a record
    from pokey.lib.finalize import deployed_before, when   # finalize's late merges: the same records, a batch deploy covers too
    t0 = when('2026-12-20T10:00:00+00:00')
    assert deployed_before('g/a!1', 'hm-st', t0, [rec('2026-12-20T09:00:00+00:00', batch=['b!2, g/a!1'])])
    assert not deployed_before('a!1', 'hm-st', t0, [rec('2026-12-20T11:00:00+00:00', mrs=['a!1']), rec('2026-12-20T09:00:00+00:00', target='x', mrs=['a!1'])])
    runs[0]['tested'] = '2026-12-20T08:00:00+00:00'   # tested on the old build, published after the deploy
    assert prepare.tested_on_deploy('t', ['a!1'], 'hm-st', [rec('2026-12-20T09:00:00+00:00', mrs=['a!1'])]) is None
    del runs[0]['tested']
    runs[0]['pending'] = 1
    assert prepare.tested_on_deploy('t', ['a!1'], 'hm-st', [rec('2026-12-20T09:00:00+00:00', mrs=['a!1'])]) is None   # PENDING checks left: not done
    runs[0].update(pending=0, notTested=1)
    assert prepare.tested_on_deploy('t', ['a!1'], 'hm-st', [rec('2026-12-20T09:00:00+00:00', mrs=['a!1'])]) is None   # an incomplete result
    runs[0]['notTested'] = 0   # a selection of that task: left out with the run that tested it
    from pokey.lib import common   # crafty's task_waits_on gives {waitsOn, wave}: a prerequisite not live holds the task
    with monkeypatch.context() as mp:
        mp.setattr(common, '_hook', lambda n: lambda tid, tk: {'waitsOn': ['p1'], 'wave': ''})
        mp.setattr(prepare, 'read_state', lambda f: {'track': {'mrs': ['b!2']}})
        assert prepare.waits_on_not_live('t1', {}, 'hm-st', lambda mrs, t: [{'mr': 'b!2', 'state': 'NOT-DEPLOYED'}]) == ['p1']
        from _kit import tracker
        mp.setattr(prepare, 'read_state', lambda f: None)   # no known MR: its status decides
        mp.setattr(tracker, 'status_is', lambda st, ks: st in ks)
        for st, held in (('inProgress', ['p1']), ('', ['p1']), ('closed', []), ('inTest', [])):
            mp.setattr(tracker, 'get_task', lambda t, st=st: {'status': st})
            assert prepare.waits_on_not_live('t1', {}, 'hm-st', None) == held, st
    from pokey.lib import targets
    monkeypatch.setattr(tracker, 'get_task', lambda t: {'name': 'one', 'description': 'x'})
    monkeypatch.setattr(targets, 'resolve_target', lambda tl, t: {'name': t})
    monkeypatch.setattr(targets, 'target_local_env', lambda t: '')
    (tf := tmp_path / 'targets.local.json').write_text('{"targets": {}}', encoding='utf-8')   # never the main checkout's logins file
    monkeypatch.setattr(targets, 'targets_file', lambda: str(tf))
    for k, v in {'task_mrs': lambda d, t: ['a!1'], 'guide_doc_spec': lambda: None, 'waits_on_not_live': lambda *a: [],
                 'deploy_records': lambda: [rec('2026-12-20T09:00:00+00:00', mrs=['a!1'])]}.items():
        monkeypatch.setattr(prepare, k, v)
    monkeypatch.setattr(prepare, 'deployed_rows', lambda mrs, t: [{'mr': 'a!1', 'state': 'DEPLOYED'}])
    msgs = []
    monkeypatch.setattr(prepare, 'left_out_fix', lambda *a: 'deploy it')
    monkeypatch.setattr(common, 'kit_cmd', lambda *a, **k: msgs.append(a))
    lines = list(prepare._prepare(json.dumps({'runFolder': str(tmp_path / 'testy-x'), 'target': 'hm-st', 'tasks': ['t1'], 'all': True}), False, ''))
    assert [m[m.index('-Kind') + 1] for m in msgs if 'msg' in m] == ['blocked']   # LEFT-OUT with a fix rings the coordinator
    left = json.loads((tmp_path / 'testy-x' / 'run.json').read_text(encoding='utf-8'))['left']
    assert ' 0 item(s), 1 left out' in lines[0] and left[0]['reason'].startswith('tested on this deploy: r1 T1, pass'), (lines, left)
    from pokey.lib.finalize import with_seats   # the run's seat logins join data_created unless a row names that login whole
    seat = lambda n: f'seat login {n} created on hm-st, tenant t, role r'
    assert with_seats(['user qa10 made'], [seat('qa1'), seat('qa10')]) == ['user qa10 made', seat('qa1')]


def test_finalize_report_route_follows_the_testing_doc_switch(tmp_path, monkeypatch):
    """Results go into a published human testing doc only while its process doc is on; off: the run report (qa-report) still publishes."""
    from pokey.lib import common
    from pokey.lib.finalize import human_doc_on
    rec = tmp_path / 't1_testing-doc.json'
    rec.write_text('{}', encoding='utf-8')
    monkeypatch.setattr(common, 'process_docs', lambda: [{'key': 'testing-doc'}])
    assert human_doc_on(str(rec)) and not human_doc_on(str(tmp_path / 'none.json'))
    monkeypatch.setattr(common, 'process_docs', lambda: [{'key': 'goals'}])   # steps.docs.testing-doc off
    assert not human_doc_on(str(rec))


def test_finalize_bug_area_from_tested_task():
    """A new [Bug] takes its naming area from the first tested task that has a key."""
    from pokey.lib.finalize import key_area
    keys = {'t1': '', 't2': 'WEB-ORD-12', 't3': 'APP-KYC-4'}
    assert key_area(['t1', 't2', 't3'], keys.get) == 'WEB-ORD' and key_area(['t1', None], keys.get) == ''


def test_finalize_publish_name_stays_on_finalize():
    """The publish step moved to finalize_publish.py: finalize still resolves it, as the same object."""
    from pokey.lib import finalize, finalize_publish
    assert all(getattr(finalize, n) is getattr(finalize_publish, n) for n in finalize._MOVED['pokey.lib.finalize_publish'])


def test_finalize_publish_routes_each_subtask(tmp_path, monkeypatch):
    """_publish: evidence map, report url, one result per subtask (close, failed testing + kids, owner ask, late merge, kept new defect), indexes; a re-run keeps closed records; -NoTracker posts nothing."""
    from types import SimpleNamespace
    from _kit import config, host, jsonio, tracker
    from pokey.lib import common, finalize_publish as fp, prepare
    d = tmp_path / 'T1'
    os.makedirs(d / 'evidence')
    (d / 'evidence' / 'T1-C1_01.png').write_bytes(b'x')
    (d / 'results.json').write_text('{}', encoding='utf-8')
    calls, texts, real = [], {}, config.setting
    over = {'qa.holdCauses': ['access'], 'process.qaResult.newDefect': 'none', 'tracker.list': 'L'}
    monkeypatch.setattr(config, 'setting', lambda k, dv=None: over.get(k, real(k, dv)))
    monkeypatch.setattr(config, 'conf', lambda: SimpleNamespace(tracker_type='none'))
    monkeypatch.setattr(fp, 'take_lock', lambda *a: lambda: None)
    monkeypatch.setattr(fp, 'step_on', lambda k: True)
    ev = json.dumps({'folderId': 'F1', 'folderLink': 'FL', 'label': 'Drive', 'files': {'T1-C1_01.png': {'id': 'f1', 'link': 'L1'}}})
    monkeypatch.setattr(fp, 'py_run', lambda *a: (calls.append(a[1]), (0, [ev] if a[1] == 'evidence' else ['https://doc/1'], []))[1])
    monkeypatch.setattr(tracker, 'set_status', lambda i, st, *a: calls.append(f'{i}={st}') or 'ok')
    monkeypatch.setattr(tracker, 'set_comment', lambda i, k, t: texts.update({i: t}) or calls.append(f'comment {i}'))
    monkeypatch.setattr(tracker, 'clear_memo', lambda i: None)
    monkeypatch.setattr(tracker, 'get_task', lambda i: {'subtasks': [{'id': 'K1', 'status': 'inTest'}, {'id': 'K2', 'status': 'open'}]})
    monkeypatch.setattr(tracker, 'status_is', lambda st, ks: st in ks)
    monkeypatch.setattr(common, 'kit_cmd', lambda *a: (0, ['DECISION', 'dec-1']))
    monkeypatch.setattr(common, 'task_doc_link', lambda t: False)
    monkeypatch.setattr(jsonio, 'read_tracking', lambda: {})
    monkeypatch.setattr(jsonio, 'update_task_index', lambda t, fn: calls.append(f'index {t}'))
    monkeypatch.setattr(prepare, 'deploy_records', lambda: [])
    monkeypatch.setattr(host, 'host_project', lambda rp, raw=False: rp)
    monkeypatch.setattr(host, 'invoke', lambda verb, a, **k: {'merged_at': '2999-01-01T00:00:00+00:00'})
    checks = [{'id': 'C1', 'subtask_id': 'S1', 'result': 'PASS', 'evidence': ['T1-C1_01.png']}, {'id': 'C2', 'subtask_id': 'S2', 'result': 'FAIL', 'defect': 'own'},
              {'id': 'C3', 'subtask_id': 'S3', 'result': 'NOT_TESTED', 'cause': 'access', 'observed': 'no login'}, {'id': 'C4', 'subtask_id': 'S4', 'result': 'PASS'},
              {'id': 'C5', 'subtask_id': 'S5', 'result': 'FAIL', 'defect': 'new', 'signature': 'a.ts:1', 'verify': 'FAIL again'}]
    item = {'code': 'T1', 'subtasks': [{'id': 'S1'}, {'id': 'S2'}, {'id': 'S3'}, {'id': 'S4', 'mrs': 'g/a!1'}, {'id': 'S5'}]}
    run = {'title': 'r', 'target': 't', 'items': [item]}
    x = {'d': str(d), 'code': 'T1', 'item': item, 'res': {'checks': checks}, 'run': run, 'run_dir': str(tmp_path), 'rtype': 'md', 'title': 'r', 'date': 'd1',
         'run_key': 'r-T1', 'pub_key': 'r:T1', 'h_doc': False}
    files = [{'path': str(d / 'evidence' / 'T1-C1_01.png'), 'name': 'T1-C1_01.png', 'dir': str(d / 'evidence')}]
    pub = lambda no_tracker=False, force=False: fp._publish(x, files, [], {}, no_tracker, force)
    out = pub()
    row = lambda r: (r['id'], r['closed'], r['failedTesting'], r.get('keptOpen', ''), r.get('decision'), r['late'])
    assert (out['doc'], out['folderId'], out['files'], out['watch']) == ('https://doc/1', 'F1', {'T1-C1_01.png': {'id': 'f1', 'link': 'L1'}}, [])
    assert [row(r) for r in out['subtasks']] == [
        ('S1', True, False, '', None, []), ('S2', False, True, '', None, []),
        ('S3', False, False, '1 check(s) not tested, no developer can fix: C3  (access): no login. Status kept, the owner decides', 'DECISION dec-1', []),
        ('S4', False, False, 'status unchanged: g/a!1 merged after this run started (a newer fix round): retest after their deploy', None, ['g/a!1']),
        ('S5', False, False, 'no check passed (C5: another bug): never closed as tested, retest after the fix', None, [])]   # 0 passes closed two tasks (2026-12-21)
    assert calls == ['evidence', 'doc', 'comment S1', 'S1=closed', 'comment S2', 'S2=failedTesting', 'K1=failedTesting', 'comment S3', 'comment S4', 'comment S5',
                     'index S1', 'index S2', 'index S3', 'index S4', 'index S5']
    assert json.loads((tmp_path / 'index.json').read_text(encoding='utf-8'))['items']['T1']['tasks'] == ['S1', 'S2', 'S3', 'S4', 'S5'] and json.loads((d / 'finalize.json').read_text(encoding='utf-8')) == out
    calls.clear()
    idx = ['index S1', 'index S2', 'index S3', 'index S4', 'index S5']
    assert [row(r) for r in pub()['subtasks']] == [row(r) for r in out['subtasks']] and calls == ['evidence'] + idx   # a re-run: closed / failed kept, the rest re-resolved, no comment, the doc kept
    calls.clear()
    assert all(r['noTracker'] for r in pub(no_tracker=True, force=True)['subtasks']) and calls == ['evidence', 'doc'] + idx
    over['process.qaResult.newDefect'] = 'items'   # recorded: its QA finding Item keeps the task open
    monkeypatch.setattr(fp, 'file_findings', lambda st, df, done, save, a: calls.append(a['fmt'](df[0], 'QA1')) or {'items': ['QA1'], 'bugs': ['B-1'], 'missing': []})
    r5 = pub(force=True)['subtasks'][4]
    assert (r5['findings'], r5['bug'], r5['keptOpen']) == (['QA1'], 'B-1', 'QA findings QA1 are open Items on it: supervise ACT -> bugbrief fix wave, then a retest')
    monkeypatch.setattr(fp, 'file_findings', lambda *a: {'items': [], 'bugs': ['B-1'], 'missing': []})   # another feature's bug, a known bug, out of scope: none is a pass
    checks[4]['defect'] = 'other'
    checks += [{'id': 'C7', 'subtask_id': 'S5', 'result': 'FAIL', 'defect': 'known', 'knownBug': 'B-9'}, {'id': 'C8', 'subtask_id': 'S5', 'result': 'OUT_OF_SCOPE'}]
    r5 = pub(force=True)['subtasks'][4]
    assert all(x in texts['S5'] for x in ('0 of 2', 'C5', 'B-1', 'C7 (B-9)', 'the task stays in test')) and 'stays in test' not in texts['S2'], texts
    assert not r5['closed'] and r5['keptOpen'] == 'no check passed (C7 -> B-9; C5: B-1; C8: out of scope): never closed as tested, retest after the fix', r5
    checks.append({'id': 'C9', 'subtask_id': 'S5', 'result': 'PASS_WITH_NOTE'})   # one pass: as before
    assert pub(force=True)['subtasks'][4]['closed']
    checks[4]['defect'] = 'new'
    del checks[-3:]
    fake = tmp_path / 'T0' / 'finalize.json'   # S5 again in another item: its passes and open rows count, those of a retested round too
    fake.parent.mkdir()
    run['items'].insert(0, {'code': 'T0', 'subtasks': [{'id': 'S5'}]})
    known = [{'id': 'C5', 'subtask_id': 'S5', 'result': 'FAIL', 'defect': 'known', 'knownBug': 'B-9'}]
    was, checks[:] = list(checks), known

    def with_other(row, retest, at=fake):
        item.update(retest=retest, only=['C5'] if retest else [])
        at.parent.mkdir(exist_ok=True)
        fake.write_text(json.dumps({'subtasks': [{'id': 'S5'}]}), encoding='utf-8')   # T0 is through: S5 does not wait for it
        at.write_text(json.dumps({'subtasks': [{'id': 'S5', **row}]}), encoding='utf-8')
        r = pub(force=True)['subtasks'][4]
        at.write_text('{}', encoding='utf-8')
        return r['closed'], r['failedTesting'], 'stays in test' in texts['S5']
    five, none = {'pass': 5, 'fail': 1, 'failIds': ['C5']}, {'pass': 0, 'fail': 1, 'failIds': ['X2']}
    assert with_other(five, True) == (True, False, False) == with_other(five, True, d / 'round' / 'finalize.json')
    assert with_other({**five, 'pass': 0}, True) == (False, False, True)
    assert with_other(none, True) == (False, True, False) == with_other(none, False)   # failed testing: the comment never says it stays in test
    checks[:] = [{'id': 'C8', 'subtask_id': 'S5', 'result': 'OUT_OF_SCOPE'}]
    assert with_other({}, False) == (False, False, True) and '1 (C8) out of scope' in texts['S5'], texts['S5']
    checks[:] = was
    item.update(retest=False, only=[])
    del run['items'][0]
    checks.append({'id': 'C6', 'subtask_id': 'S9', 'result': 'FAIL', 'defect': 'own'})   # an orphan keeps a passing subtask open
    assert pub(force=True)['subtasks'][0]['keptOpen'] == '1 check(s) name no subtask of this item (S9): fix their subtask_id, finalize again'
    assert '### QA1 — \n**Steps:** check T1 C5: \n\n**Saw:** \n\n**Independent re-test:** FAIL again\n\n**Evidence:** none\n' in calls   # the finding text bugbrief parses
    rf, said = d / 'report.md', []   # a kept report file the tracker refuses (storage full), no Drive: the result is still posted, never commentFailed
    rf.write_text('r', encoding='utf-8')
    monkeypatch.setattr(fp, 'py_run', lambda *a: (0, [ev] if a[1] == 'evidence' else [str(rf)], []))
    monkeypatch.setattr(tracker, 'tr_can', lambda c: True)
    monkeypatch.setattr(tracker, 'setting', lambda k, dv=None: 'anyone')
    monkeypatch.setattr(tracker, 'add_attachment', lambda *a: (_ for _ in ()).throw(RuntimeError('HTTP 413: storage limit reached')))
    monkeypatch.setattr(tracker, 'add_comment', lambda i, t, k='comment': said.append((i, t)))
    s1 = pub(force=True)['subtasks'][0]
    assert not s1.get('commentFailed') and not said and texts['S1'].endswith('The report file could not be attached (tracker storage full or file too large): kept with the run')   # FL: no web link
    ev2 = json.dumps({**json.loads(ev), 'folderLink': 'https://drive.example/F1'})   # a web folderLink is named in the text comment
    monkeypatch.setattr(fp, 'py_run', lambda *a: (0, [ev2] if a[1] == 'evidence' else [str(rf)], []))
    said.clear()
    assert not pub(force=True)['subtasks'][0].get('commentFailed') and texts['S1'].endswith('(tracker storage full or file too large): https://drive.example/F1')
    from _kit import proc   # Drive on: every refused subtask links one upload of the report, keyed by the run
    keys = []
    monkeypatch.setattr(tracker, 'setting', lambda k, dv=None: 'domain:x.org')
    monkeypatch.setattr(tracker, '_ensure', lambda: 'clickup')   # a real tracker: with none, nothing goes to Drive
    real_run = proc.run_exe   # only the Drive upload is stubbed; format_doc's kitbag call runs for real
    monkeypatch.setattr(proc, 'run_exe', lambda exe, a, **k: (keys.append(a[a.index('--key') + 1]) or SimpleNamespace(out=json.dumps({'files': {os.path.basename(next(x for x in a if x.endswith('.md'))): {'link': 'https://d/r'}}}), err=''))
                        if 'evidence' in a else real_run(exe, a, **k))
    monkeypatch.setattr(tracker, '_DRIVE_DONE', {})
    said.clear()
    pub(force=True)
    assert keys == ['r:T1:qa-report-file'] and not said and all(texts[i].endswith('[Report](https://d/r)') and 'report.md' not in texts[i] for i in ('S1', 'S2', 'S3', 'S4', 'S5'))


def test_finalize_bug_needs_an_ask_unless_top_level():
    """A [Bug] with no ask is refused unless it is top-level (finalize files another feature's defect with top=True)."""
    from _kit import tracker
    for no_ask in ('', '-'):
        with pytest.raises(ValueError, match='ask'):
            tracker.add_ask_bug(no_ask, 'qa-x', 'n', '', [])


def test_unjudged_text_is_refused_on_every_route(tmp_path, monkeypatch, capsys):
    """A prose check that never ran (dead child, unread templates.md) refuses and says run it again; never a pass, a rewrite or a waiver."""
    import kitbag
    from _kit import os_
    from crafty import devtools
    from crafty.adapters import precheck
    from crafty.lib import task_files, tracker_verb
    from pokey.lib.finalize import finalize
    said = [f'{os_.PROSE_UNRUN}: x']
    kitbag.plugin('prose')   # a plugin copies kitbag's names at its first load: loaded under the patch it keeps the empty standards for the whole process
    with monkeypatch.context() as mp:
        def dead(*a, **k):
            raise devtools.subprocess.TimeoutExpired('python', 30)
        mp.setattr(devtools.subprocess, 'run', dead)
        mp.setattr(kitbag, 'writing_standards', lambda *a: ({}, []))
        with pytest.raises(SystemExit, match='did not finish.*Writing standards.*run it again'):
            devtools.prose_gate('mr-title', 'x' * 300)
        mp.setattr(precheck, 'DT', devtools)
        assert os_.PROSE_UNRUN in precheck._std()('mr-title', 'x')[0]
        c = {'prose': {'mr-title': said}, 'commits': [('a' * 40, 'feat: x', said)]}
        assert [fix for *_, fix in precheck.r_prose(c) + precheck.r_commits(c)] == ['nothing was judged: run it again'] * 2
    with monkeypatch.context() as mp:
        mp.setattr(os_, 'prose_check', lambda *a, **k: said)
        with pytest.raises(RuntimeError, match='did not finish: x: nothing was judged'):
            task_files.assert_code('comment', 'unjudged text', target='tracker')
        mp.setattr(tracker_verb.tracker, 'init', lambda *a: None)
        mp.setattr(tracker_verb.tracker, 'tr_text', lambda t: t)
        mp.setattr(tracker_verb.tracker, 'add_comment', lambda *a: pytest.fail('posted'))
        assert tracker_verb._tracker(['comment', 'T1', 'some text', '-Kind', 'comment']) == 1
        out = capsys.readouterr().out
        assert 'run it again' in out and '-ProseOk' not in out
    rd = _run(tmp_path)
    (tmp_path / 'run.json').write_text(json.dumps({'title': 'r', 'items': [{'code': 'T1', 'subtasks': []}]}), encoding='utf-8')
    for text in ('', '{broken'):
        (tmp_path / 'T1' / 'results.json').write_text(text, encoding='utf-8')
        with pytest.raises((RuntimeError, ValueError), match='is missing or not JSON'):
            finalize(run_dir=rd, code='T1', check=True, fix_names=True)


def test_finalize_records_again_the_defects_a_failed_tracker_write_left_out():
    """A rerun over a record with bugError writes the defects and the comment again; the status it already set stays."""
    from pokey.lib.finalize_publish import _Publish
    for prev, resolved in (({'bugError': 'not recorded'}, 1), ({'bugError': 'not recorded', 'failedTesting': True}, 0), ({'failedTesting': True}, None)):
        p, did = object.__new__(_Publish), []
        p.out, p.prev, p.target, p.no_tracker, p.report_file = {'subtasks': [], 'watch': []}, {'subtasks': [{'id': 'K-1', **prev}]}, 'qa', False, ''
        p.subtask_counts = lambda st, subs, dups: ({'id': st['id']}, {'news': ['X1'], 'unp': [], 'pend': 0})
        p.late_merges, p.save, p.newer_run = lambda st: [], lambda: None, lambda tid: ''
        p.qa_text = lambda st, rec, c, did=did: did.append('write') or 'text'
        p.try_say = lambda fn, what, did=did: did.append('comment') or True
        p.resolve_outcome = lambda rec, st, pend, did=did: did.append('resolve')
        p.post_subtask({'id': 'K-1'}, [], {})
        assert did == ([] if resolved is None else ['write', 'comment'] + ['resolve'] * resolved), (prev, did)
        assert bool(p.out['subtasks'][0].get('failedTesting')) == bool(prev.get('failedTesting')), prev
        if prev == {'bugError': 'not recorded', 'failedTesting': True}:   # its comment fails, then a rerun: still no second status write
            p.out, p.prev, did[:] = {'subtasks': [], 'watch': []}, {'subtasks': [{'id': 'K-1', **prev}]}, []
            p.try_say = lambda fn, what: False
            p.post_subtask({'id': 'K-1'}, [], {})
            p.out, p.prev = {'subtasks': [], 'watch': []}, p.out
            p.try_say = lambda fn, what: True
            p.post_subtask({'id': 'K-1'}, [], {})
            assert 'resolve' not in did and p.out['subtasks'][0]['failedTesting'], did


def test_lead_notes_show_is_empty_only_for_a_real_run_without_notes(tmp_path):
    from pokey.lib.lead_notes import lead_notes
    assert lead_notes('show', run_dir=str(tmp_path)).startswith('no lead notes')
    for action, d in (('show', tmp_path / 'typo'), ('add', tmp_path)):
        with pytest.raises(RuntimeError, match='no lead-notes.md'):
            lead_notes(action, run_dir=str(d), code='T1', text='x')
