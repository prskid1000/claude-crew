"""pokey finalize_publish.py: two items on one task, an item cut off part way, an older run published late.
Usage: python -X utf8 <kit>/kitlib/tests/kit_tests.py --area finalize-publish. Exit codes: pytest's."""
import json, os
from types import SimpleNamespace

import pytest


@pytest.fixture
def pub(tmp_path, monkeypatch):
    """.publish(run, code, checks, tested=) publishes one item against a stub tracker -> its finalize record; .status / .texts / .docs / .index: what was written."""
    from _kit import config, jsonio, tracker
    from pokey.lib import common, finalize_publish as fp, prepare
    w = SimpleNamespace(status={}, texts={}, docs=[], index={}, cut=None)
    real = config.setting
    over = {'qa.holdCauses': ['access'], 'process.qaResult.newDefect': 'none', 'tracker.list': 'L'}
    monkeypatch.setattr(config, 'setting', lambda k, dv=None: over.get(k, real(k, dv)))
    monkeypatch.setattr(config, 'conf', lambda: SimpleNamespace(tracker_type='none'))
    monkeypatch.setattr(fp, 'take_lock', lambda *a: lambda: None)
    monkeypatch.setattr(fp, 'step_on', lambda k: True)

    def tool(name, verb, *a):
        if verb == 'evidence':
            return 0, [json.dumps({'folderId': 'F', 'folderLink': 'https://e', 'files': {}})], []
        w.docs.append(a[a.index('--key') + 1])
        return 0, [f'https://doc/{len(w.docs)}'], []

    def set_status(i, st, back=''):
        if w.status.get(i) == 'closed' and st == 'failedTesting' and not back:
            return f"SKIPPED: {i} kept 'closed': closed -> failedTesting is no role transition"
        w.status[i] = st
        w.index.setdefault(i, {'envRuns': []}).update(kitStatus=st, kitStatusAt='2030-01-01T00:00:00')   # complete_status_write's record
        return 'ok'

    def set_comment(i, kind, text):
        if w.cut == i:
            raise KeyboardInterrupt   # the process ends here
        w.texts[i] = text
        return 'ok'
    monkeypatch.setattr(fp, 'py_run', tool)
    monkeypatch.setattr(tracker, 'set_status', set_status)
    monkeypatch.setattr(tracker, 'set_comment', set_comment)
    monkeypatch.setattr(tracker, 'clear_memo', lambda i: None)
    monkeypatch.setattr(tracker, 'get_task', lambda i: {'status': w.status.get(i, 'inTest')})
    monkeypatch.setattr(tracker, 'status_is', lambda st, ks: st in ks)
    monkeypatch.setattr(common, 'task_doc_link', lambda t: False)
    monkeypatch.setattr(common, 'kit_cmd', lambda *a: (0, ['asked']))   # the real `decide ask` left its file in the worker's shared runtime
    read = jsonio.read_state
    monkeypatch.setattr(jsonio, 'read_tracking', lambda: {})
    monkeypatch.setattr(jsonio, 'read_state', lambda f: w.index.get(os.path.basename(str(f))[:-5]) or read(f))
    monkeypatch.setattr(jsonio, 'update_task_index', lambda t, fn: fn(w.index.setdefault(t, {'envRuns': []})))
    monkeypatch.setattr(prepare, 'deploy_records', lambda: [])

    def publish(run, code, checks, tested=0, no_tracker=False, force=False):
        rd = tmp_path / run['leaf']
        d = rd / code
        os.makedirs(d / 'evidence', exist_ok=True)
        (d / 'results.json').write_text('{}', encoding='utf-8')
        os.utime(d / 'results.json', (1.8e9 + tested, 1.8e9 + tested))
        item = next(i for i in run['items'] if i['code'] == code)
        subs, key = item['subtasks'], f"{run['leaf']}-{code}"
        x = {'d': str(d), 'code': code, 'item': item, 'res': {'checks': checks}, 'run': run, 'run_dir': str(rd), 'rtype': 'md', 'title': 'r', 'date': 'd1', 'run_key': key,
             'pub_key': subs[0]['id'] if len(subs) == 1 else key, 'h_doc': False, 'doc_sib': any(i is not item and [t for t in i['subtasks'] if t in subs] for i in run['items'])}
        return fp._publish(x, [], [], {}, no_tracker, force)
    w.publish = publish
    return w


def test_a_refused_comment_never_uploads_the_report_twice(pub, monkeypatch):
    from _kit import tracker
    from pokey.lib import finalize_publish as fp
    monkeypatch.setattr(fp._Publish, 'report_url', lambda self, cells: 'kept/report.md')   # a kept file: attached to the task
    up, run = [], _run('r1', A=['S1'])
    monkeypatch.setattr(tracker, 'attach_or_link', lambda *a, **k: up.append(a) or {'how': 'attached', 'out': None, 'why': '', 'commentFailed': True})
    rec = pub.publish(run, 'A', [_row('C1', 'S1', 'FAIL')])['subtasks'][0]
    assert rec['commentFailed'] and rec['attached'] and len(up) == 1
    rec = pub.publish(run, 'A', [_row('C1', 'S1', 'FAIL')])['subtasks'][0]
    assert not rec.get('commentFailed') and len(up) == 1 and '(attached: ' in pub.texts['S1']


def _run(leaf, **items):
    return {'leaf': leaf, 'title': 'r', 'target': 'stage', 'started': '2026-12-01T00:00:00', 'items': [{'code': c, 'subtasks': [{'id': t} for t in ts]} for c, ts in items.items()]}


def _row(i, task, result='PASS', **k):
    return {'id': i, 'subtask_id': task, 'result': result, **({'defect': 'own'} if result == 'FAIL' else {}), **k}


def test_two_items_on_one_task_share_its_comment(pub):
    """The last item's comment counts and names the other item's rows and links its report; each keeps its own report document."""
    run = _run('r1', A=['S1'], B=['S1'])
    pub.publish(run, 'B', [_row('D1', 'S1'), _row('D2', 'S1', 'FAIL'), _row('D3', 'S1', 'NOT_TESTED', cause='tool-down', observed='browser gone')])
    out = pub.publish(run, 'A', [_row('C1', 'S1')])
    text = pub.texts['S1']
    assert out['subtasks'][0]['failedTesting'] and pub.status == {'S1': 'failedTesting'}
    assert text.startswith('❌') and '2 of 4 checks pass' in text and '(B/D2)' in text and 'B/D3' in text, text
    assert 'https://doc/1' in text and 'https://doc/2' in text and len(set(pub.docs)) == 2, (text, pub.docs)


def test_one_item_alone_keeps_its_plain_comment(pub):
    """No other item on the task: plain check ids, the report keyed by the task."""
    pub.publish(_run('r1', A=['S1']), 'A', [_row('C1', 'S1'), _row('C2', 'S1', 'FAIL')])
    assert '1 of 2 checks pass' in pub.texts['S1'] and '(C2)' in pub.texts['S1'] and pub.docs == ['S1:qa-report'], pub.texts


@pytest.mark.parametrize('way', ['cut', 'no-tracker'])
def test_a_sibling_counts_only_with_a_posted_record(pub, way):
    """An item cut off before its second task, or published without the tracker, does not let a sibling close that task."""
    run, rows = _run('r1', A=['S1', 'S2'], B=['S2']), [_row('C1', 'S1'), _row('C2', 'S2', 'FAIL')]
    if way == 'cut':
        pub.cut = 'S2'
        with pytest.raises(KeyboardInterrupt):
            pub.publish(run, 'A', rows)
        pub.cut = None
    else:
        pub.publish(run, 'A', rows, no_tracker=True)
    r = pub.publish(run, 'B', [_row('D1', 'S2')])['subtasks'][0]
    assert not r['closed'] and r.get('waitingFor') == ['A'] and 'S2' not in pub.status, (r, pub.status)
    assert pub.publish(run, 'A', rows)['subtasks'][1]['failedTesting'] and pub.status['S2'] == 'failedTesting'


def test_a_failure_on_a_closed_task_reopens_it(pub):
    """A newer failure on a task that was closed: back to failed testing, never a red comment on a closed task."""
    pub.status['S1'] = 'closed'
    r = pub.publish(_run('r1', A=['S1']), 'A', [_row('C1', 'S1', 'FAIL')])['subtasks'][0]
    assert r['failedTesting'] and pub.status == {'S1': 'failedTesting'}, r


@pytest.mark.parametrize('old, new', [('PASS', 'FAIL'), ('FAIL', 'PASS')])
def test_an_older_run_published_late_writes_nothing(pub, capsys, old, new):
    """A run tested before the newest published one of the same task and target leaves comment, report and status alone and says so."""
    pub.publish(_run('r2', A=['S1']), 'A', [_row('N1', 'S1', new)], tested=100)
    was = dict(pub.status), dict(pub.texts), list(pub.docs)
    r = pub.publish(_run('r1', A=['S1']), 'A', [_row('C1', 'S1', old)])['subtasks'][0]
    assert (pub.status, pub.texts, pub.docs) == was and not r['closed'] and not r['failedTesting']
    said = ''.join(capsys.readouterr())
    assert 'r2' in r['keptOpen'] and 'r2' in said and ('its failed checks C1' in said) == (old == 'FAIL'), said
    pub.publish(_run('r3', A=['S1']), 'A', [_row('C1', 'S1', old)], tested=200)   # tested later: it decides
    assert pub.status['S1'] == {'PASS': 'closed', 'FAIL': 'failedTesting'}[old]


def test_a_run_held_back_posts_once_its_results_are_the_newest(pub):
    """Held back, then tested again later: comment, status and report are written, not the status alone."""
    pub.publish(_run('r2', A=['S1']), 'A', [_row('N1', 'S1')], tested=100)
    run = _run('r1', A=['S1'])
    pub.publish(run, 'A', [_row('C1', 'S1', 'FAIL')])
    pub.publish(run, 'A', [_row('C1', 'S1', 'FAIL')], tested=200)
    assert pub.status['S1'] == 'failedTesting' and '(C1)' in pub.texts['S1'], pub.texts


@pytest.mark.parametrize('row', [{'defect': 'new'}, {'knownBug': 'B-1'}, {'defect': 'new', 'verify': 'inconclusive'}])
def test_a_newer_run_with_only_new_or_known_defects_stands(pub, row):
    """Such a run has no pass and no own failure in its index row, and still is a verdict."""
    pub.publish(_run('r2', A=['S1']), 'A', [_row('N1', 'S1', 'FAIL', **row)], tested=100)
    was = dict(pub.status), dict(pub.texts)
    assert pub.publish(_run('r1', A=['S1']), 'A', [_row('C1', 'S1')])['subtasks'][0]['newerRun'] and (pub.status, pub.texts) == was


def test_a_refused_comment_is_no_posted_result(pub, monkeypatch):
    """A comment the tracker refused: a sibling waits for it, and an older run is not held back by it."""
    from _kit import tracker
    post, run = tracker.set_comment, _run('r2', A=['S1'], B=['S1'])

    def refuse(*a):
        raise RuntimeError('503')
    pub.publish(run, 'A', [_row('C1', 'S1')], tested=100)
    monkeypatch.setattr(tracker, 'set_comment', refuse)
    pub.publish(run, 'B', [_row('D1', 'S1', 'FAIL')], tested=100)
    pub.publish(_run('r3', A=['S2']), 'A', [_row('N1', 'S2')], tested=100)
    monkeypatch.setattr(tracker, 'set_comment', post)
    assert pub.publish(run, 'A', [_row('C1', 'S1')], tested=100)['subtasks'][0].get('waitingFor') == ['B'] and not pub.status
    assert pub.publish(_run('r1', A=['S2']), 'A', [_row('C1', 'S2')])['subtasks'][0]['closed'] and 'S2' in pub.texts


def test_an_older_run_published_again_keeps_its_report(pub, monkeypatch, capsys):
    """The report link of a posted run stays in its record; without the tracker the skipped report is said."""
    from _kit import tracker
    from pokey.lib import finalize_publish as fp
    tool, run = fp.py_run, _run('r1', A=['S1'])
    monkeypatch.setattr(fp, 'py_run', lambda n, v, *a: tool(n, v, *a) if v == 'evidence' else (0, ['D:/kept/r.md'], []))
    monkeypatch.setattr(tracker, 'attach_or_link', lambda *a, **k: 'ok')
    pub.publish(run, 'A', [_row('C1', 'S1', 'FAIL')])
    pub.publish(_run('r2', A=['S1']), 'A', [_row('N1', 'S1')], tested=100)
    assert [pub.publish(run, 'A', [_row('C1', 'S1', 'FAIL')], force=f)['doc'] for f in (False, True)] == ['D:/kept/r.md'] * 2
    capsys.readouterr()
    pub.publish(_run('r0', A=['S1']), 'A', [_row('C1', 'S1', 'FAIL')], no_tracker=True)
    assert 'no report published' in ''.join(capsys.readouterr())


def test_a_reopened_task_says_why(pub, monkeypatch, capsys):
    """An untested check is not called a failed one."""
    pub.status['S1'] = 'closed'
    pub.publish(_run('r1', A=['S1']), 'A', [_row('C1', 'S1'), _row('C2', 'S1', 'NOT_TESTED', cause='tool-down', observed='browser gone')])
    assert pub.status['S1'] == 'failedTesting' and 'failed or was not tested: reopened' in ''.join(capsys.readouterr())
    from _kit import tracker
    set_status = tracker.set_status

    def down(i, st, back=''):
        if back:
            raise RuntimeError('503')
        return set_status(i, st)
    monkeypatch.setattr(tracker, 'set_status', down)
    pub.status['S2'] = 'closed'
    r = pub.publish(_run('r2', A=['S2']), 'A', [_row('C1', 'S2', 'FAIL')])['subtasks'][0]
    assert 'reopened' not in r and 'reopen it by hand' in ''.join(capsys.readouterr()), r
    monkeypatch.setattr(tracker, 'set_status', lambda i, st, back='': down(i, st, back if st == 'failedTesting' else ''))   # only the reopen is refused
    pub.status['S3'] = 'closed'
    r = pub.publish(_run('r3', A=['S3']), 'A', [_row('C1', 'S3', 'FAIL')])['subtasks'][0]
    assert r['statusFallback'] == 'inProgress' and 'by hand' not in ''.join(capsys.readouterr()), r
    monkeypatch.setattr(tracker, 'set_status', lambda i, st, back='': f'SKIPPED: {i} kept')
    pub.status['S4'] = 'closed'
    r = pub.publish(_run('r4', A=['S4']), 'A', [_row('C1', 'S4', 'FAIL')])['subtasks'][0]
    assert not r['failedTesting'] and 'reopen it by hand' in ''.join(capsys.readouterr()), r

    def refused(i, st, back=''):
        if back and st == 'failedTesting':
            raise RuntimeError('503')
        return f'SKIPPED: {i} kept'
    monkeypatch.setattr(tracker, 'set_status', refused)   # the fallback changed nothing either
    pub.status['S5'] = 'closed'
    r = pub.publish(_run('r5', A=['S5']), 'A', [_row('C1', 'S5', 'FAIL')])['subtasks'][0]
    assert not r['failedTesting'] and 'reopen it by hand' in ''.join(capsys.readouterr()), r
    from _kit import config
    real = config.setting
    monkeypatch.setattr(config, 'setting', lambda k, d=None: 'reopen' if k == 'process.qaResult.fail' else real(k, d))
    monkeypatch.setattr(tracker, 'set_status', lambda i, st, back='': f'SKIPPED: {i} kept')
    r = pub.publish(_run('r6', A=['S6']), 'A', [_row('C1', 'S6', 'FAIL')])['subtasks'][0]
    assert not r['failedTesting'] and 'statusFallback' not in r and r['keptOpen'] == 'S6 kept', r


def test_another_target_or_an_empty_newer_run_holds_nothing(pub):
    """Only a posted run on the same target that has a verdict is newer."""
    pub.publish(_run('r4', A=['S1']), 'A', [_row('N1', 'S1', 'FAIL')], tested=100, no_tracker=True)
    other = _run('r2', A=['S1'])
    other['target'] = 'local'
    pub.publish(other, 'A', [_row('N1', 'S1', 'FAIL')], tested=100)
    pub.publish(_run('r3', A=['S1']), 'A', [_row('N1', 'S1', 'NOT_TESTED', cause='access', observed='x')], tested=100)
    pub.status.clear()
    assert pub.publish(_run('r1', A=['S1']), 'A', [_row('C1', 'S1')])['subtasks'][0]['closed']


def test_a_retest_comment_counts_its_own_rows(pub):
    """A retest item: the FAILs it repeats leave the comment, a FAIL of the first item it did not repeat stays in it."""
    run = _run('r1', A=['S1'], B=['S1'])
    run['items'][1].update(retest=True, only=['C2'])
    rows = [_row('C1', 'S1'), _row('C2', 'S1', 'FAIL')]
    pub.publish(run, 'A', rows)
    assert pub.publish(run, 'B', [_row('C2', 'S1')])['subtasks'][0]['closed'] and '1 of 1 checks pass' in pub.texts['S1'], pub.texts
    run['leaf'] = 'r5'
    pub.publish(run, 'A', [*rows, _row('C3', 'S1', 'FAIL')], tested=9)
    r = pub.publish(run, 'B', [_row('C2', 'S1')], tested=9)['subtasks'][0]
    assert r['failedTesting'] and '1 of 2 checks pass' in pub.texts['S1'] and '(A/C3)' in pub.texts['S1'], pub.texts


def test_results_keep_the_day_they_were_tested(tmp_path, monkeypatch):
    """The date in comment and report is the results' own day; a rename or note fit by the kit does not move it."""
    from pokey.lib import finalize as fz
    d, seen = tmp_path / 'r1' / 'A', []
    d.mkdir(parents=True)
    (tmp_path / 'r1' / 'run.json').write_text(json.dumps({'title': 'r', 'target': 'stage', 'items': [{'code': 'A', 'subtasks': [{'id': 'S1'}]}]}), encoding='utf-8')
    rf = d / 'results.json'
    rf.write_text('{"checks": []}', encoding='utf-8')
    day = 1.8e9
    os.utime(rf, (day, day))

    def fit(path, *a):
        rf.write_text('{"checks": [], "summary": "s"}', encoding='utf-8')
        return []
    from pokey.lib import targets
    monkeypatch.setattr(targets, 'seat_data', lambda leaf: [])   # the real logins stay unread
    monkeypatch.setattr(fz, 'fit_notes', fit)
    monkeypatch.setattr(fz, '_check', lambda x, *a: seen.append(x['date']) or 0)
    fz.finalize(run_dir=str(tmp_path / 'r1'), code='A', check=True, fix_names=True, report='md')
    fz._fix_names(str(d), 'results.json', [], {}, {'a': 'b'}, {})
    assert seen == ['2027-01-15'] and os.path.getmtime(rf) == day
    from pokey.lib import report, results
    rf.write_text(json.dumps({'checks': [_row('C1', 'S1', 'FAIL', observed='x')]}), encoding='utf-8')
    os.utime(rf, (day, day))
    monkeypatch.setattr(fz, 'prose_now', lambda *a: ([], ['C1 fitted']))
    monkeypatch.setattr(fz, 'fit_notes', lambda path, *a: rf.write_text(rf.read_text(encoding='utf-8'), encoding='utf-8') and ['C1'])
    monkeypatch.setattr(report, 'kit_caused_fails', lambda *a: [])
    patch = json.dumps({'set': {'C1': {'verify': 'confirmed'}}})
    results.results('patch', run_dir=str(tmp_path / 'r1'), code='A', patch=patch)
    assert 'confirmed' in rf.read_text(encoding='utf-8') and os.path.getmtime(rf) == day
    (d / 'results-retry.json').write_text('{}', encoding='utf-8')
    os.utime(d / 'results-retry.json', (day + 60, day + 60))   # its rows were tested later
    results.results('patch', run_dir=str(tmp_path / 'r1'), code='A', patch=patch)
    assert os.path.getmtime(rf) == day + 60
    rf.unlink()
    results.use_retry_results(str(d))   # adopted, not tested now
    assert os.path.getmtime(rf) == day + 60


def test_one_task_owns_every_row(pub):
    """A failure with a wrong or missing task id still fails the item's only task."""
    for k, bad in enumerate(('OTHER', '')):
        r = pub.publish(_run(f'r{k}', A=['S1']), 'A', [_row('C1', 'S1'), _row('C2', bad, 'FAIL')], tested=k)['subtasks'][0]
        assert r['failedTesting'] and r['total'] == 2 and '(C2)' in pub.texts['S1'], r


def test_a_retest_drops_only_the_failures_it_ran_again(pub):
    """Asked for two checks, one left out: the other item's old failure stands; its own earlier round's keeps the task open."""
    run = _run('r1', A=['S1'], B=['S1'])
    run['items'][1].update(retest=True, only=['T1', 'T3'])
    pub.publish(run, 'A', [_row('T1', 'S1', 'FAIL'), _row('T3', 'S1', 'FAIL')])
    r = pub.publish(run, 'B', [_row('T3', 'S1')])['subtasks'][0]
    assert r['failedTesting'] and '(A/T1)' in pub.texts['S1'], (r, pub.texts)
    alone = _run('r2', A=['S2'])
    alone['items'][0].update(retest=True, only=['T1', 'T3'])
    r = pub.publish(alone, 'A', [_row('T3', 'S2')])['subtasks'][0]
    assert not r['closed'] and 'no row for T1' in r['keptOpen'], r
    assert pub.publish(alone, 'A', [_row('T3', 'S2'), _row('t1', 'S2')])['subtasks'][0]['closed']


def test_a_follow_up_takes_off_the_checks_left_for_it(pub):
    """A leaves C2 for the phone lane; its follow-up AA closes the task by passing it, not by passing another one."""
    run = _run('r1', A=['S1'])
    pub.publish(run, 'A', [_row('C1', 'S1'), _row('C2', 'S1', 'PENDING')])
    run['items'].append({'code': 'AA', 'subtasks': [{'id': 'S1'}], 'only': ['C2']})
    assert not pub.publish(run, 'AA', [_row('C9', 'S1')])['subtasks'][0]['closed']
    r = pub.publish(run, 'AA', [_row('C2', 'S1')])['subtasks'][0]
    assert r['closed'] and '2 of 2 checks pass' in pub.texts['S1'], (r, pub.texts)
    pub.publish(run, 'A', [_row('C1', 'S1', cause='x'), _row('C2', 'S1', 'PENDING')])   # the first item after its follow-up: still two checks
    assert pub.status['S1'] == 'closed' and '2 of 2 checks pass' in pub.texts['S1'], pub.texts


def test_an_old_item_corrected_after_its_retest_reopens_nothing(pub):
    """The retest passed T1 later: a corrected A/T1 row changes no status; a failure the retest never ran reopens the task."""
    run = _run('r1', A=['S1'], B=['S1'])
    run['items'][1].update(retest=True, only=['T1'])
    pub.publish(run, 'A', [_row('T1', 'S1', 'FAIL'), _row('T2', 'S1')])
    assert pub.publish(run, 'B', [_row('T1', 'S1')], tested=1)['subtasks'][0]['closed']
    pub.publish(run, 'A', [_row('T1', 'S1', 'FAIL', cause='x'), _row('T2', 'S1')])
    assert pub.status['S1'] == 'closed'
    pub.publish(run, 'A', [_row('T1', 'S1', 'FAIL', cause='x'), _row('T2', 'S1', 'FAIL')])
    assert pub.status['S1'] == 'failedTesting'


def test_a_check_a_retest_left_out_keeps_the_task_open(pub):
    """The retest has no row for T1, its follow-up passes the rest: open until some item runs T1."""
    run = _run('r1', A=['S1'], B=['S1'], BA=['S1'])
    run['items'][1].update(retest=True, only=['T1', 'T3'])
    run['items'][2].update(retest=True, only=['T3'])
    pub.publish(run, 'A', [_row('T1', 'S1', 'FAIL', defect='new', verify='inconclusive: x'), _row('T3', 'S1', 'FAIL')])
    pub.publish(run, 'B', [_row('T3', 'S1', 'PENDING')], tested=1)
    r = pub.publish(run, 'BA', [_row('T3', 'S1')], tested=2)['subtasks'][0]
    assert not r['closed'] and 'no row for T1' in r['keptOpen'], r


FAIL, BUG = {'result': 'FAIL'}, {'result': 'FAIL', 'defect': 'new', 'knownBug': 'B1'}
UNSURE, NT = {'result': 'FAIL', 'defect': 'new', 'verify': 'inconclusive: x'}, {'result': 'NOT_TESTED', 'cause': 'access'}


@pytest.mark.parametrize('steps, status', [
    # (item, its rows, time tested): A and D are first items, B and C retests, BA and CA their follow-ups
    ((('A', {'T1': NT, 'T2': {}}, 0), ('B', {'T1': {}, 'T3': {}}, 1), ('A', {'T1': {**NT, 'cause': 'undeployed'}, 'T2': {}}, 0)), 'closed'),
    ((('D', {'X1': {}}, 0), ('A', {'T1': FAIL, 'T2': {}}, 0), ('B', {'T1': {}, 'T3': {}}, 1), ('D', {'X1': {'cause': 'x'}}, 0)), 'closed'),
    ((('A', {'T1': UNSURE, 'T3': UNSURE}, 0), ('B', {'T1': {}, 'T3': {}}, 1), ('C', {'T3': {'result': 'PENDING'}}, 2), ('CA', {'T3': {}}, 3)), None),
    ((('A', {'T1': BUG, 'T2': {}}, 0), ('B', {'T3': {}}, 1), ('A', {'T1': {**BUG, 'cause': 'x'}, 'T2': {}}, 0)), None),
    ((('A', {'T1': UNSURE, 'T3': UNSURE}, 0), ('C', {'T1': {}, 'T3': {}}, 2), ('B', {'T3': {}}, 1)), 'closed'),
    ((('A', {'T1': {}, 'T2': {}}, 0), ('D', {'T1': BUG, 'D2': {}}, 0), ('B', {'T1': {}, 'T3': {}}, 1), ('A', {'T1': FAIL, 'T2': {}}, 0)), 'failedTesting'),
    ((('A', {'T1': FAIL, 'T3': FAIL}, 0), ('B', {'T1': {}, 'T3': {'result': 'PENDING'}}, 1), ('BA', {'T3': {}}, 2)), 'closed'),
    ((('A', {'T1': FAIL, 'T3': FAIL}, 0), ('B', {'T1': FAIL, 'T3': {}}, 1), ('C', {'T1': {}, 'T3': {}}, 2)), 'closed'),
], ids=['not tested, then retested', 'another item corrected', 'an older retest answers nothing', 'the first item answers nothing for its retest', 'a later retest ran it',
        'two items with one check id', 'retest and its follow-up', 'second retest'])
def test_the_newest_run_of_a_check_decides(pub, steps, status):
    """Whatever the order of the publishes, each check counts as its newest run left it; a check the newest retest never ran keeps the task open."""
    run = _run('r1', A=['S1'])
    for code, rows, at in steps:
        if code not in [i['code'] for i in run['items']]:
            run['items'].append({'code': code, 'subtasks': [{'id': 'S1'}], **({'retest': True, 'only': ['T3'] if code[1:] else ['T1', 'T3']} if code[0] in 'BC' else {})})
            pub.status.pop('S1', None)   # a new item is tested on a task that is back in test
        r = pub.publish(run, code, [_row(i, 'S1', **{'result': 'PASS', **v}) for i, v in rows.items()], tested=at)['subtasks'][0]
    assert pub.status.get('S1') == status, (r, pub.texts)


@pytest.mark.parametrize('bad', [FAIL, {**NT, 'cause': 'undeployed'}], ids=['failed', 'not tested'])
def test_a_retest_on_its_own_code_answers_no_other_item(pub, tmp_path, bad):
    """A was retested under its own code (its first round is archived): D's check with the same id still fails the task."""
    run, old = _run('r1', A=['S1'], D=['S1']), tmp_path / 'r1' / 'A' / 'round'
    old.mkdir(parents=True)
    (old / 'results.json').write_text(json.dumps({'checks': [_row('C1', 'S1', 'FAIL')]}), encoding='utf-8')
    run['items'][0].update(retest=True, only=['C1'])
    pub.publish(run, 'A', [_row('C1', 'S1')], tested=100)
    r = pub.publish(run, 'D', [_row('C1', 'S1', **bad), _row('D2', 'S1')], tested=50)['subtasks'][0]
    assert r['failedTesting'] and pub.status['S1'] == 'failedTesting', r


@pytest.mark.parametrize('only', [['T1'], []], ids=['only', 'no only'])
def test_a_second_retest_on_its_own_code_still_answers_the_first_item(pub, tmp_path, only):
    """B retested A's T1, failed, and ran again under its own code: A corrected later keeps the task closed."""
    from pokey.lib.retest import archive_round
    run = _run('r1', A=['S1'])
    pub.publish(run, 'A', [_row('T1', 'S1', **FAIL), _row('T2', 'S1')], tested=0)
    run['items'].append({**_run('r1', B=['S1'])['items'][0], 'retest': True, 'only': only})
    pub.publish(run, 'B', [_row('T1', 'S1', **FAIL)], tested=100)
    (tmp_path / 'r1' / 'run.json').write_text(json.dumps(run), encoding='utf-8')
    (tmp_path / 'r1' / 'B' / 'results.json').write_text(json.dumps({'checks': [_row('T1', 'S1', **FAIL)]}), encoding='utf-8')
    archive_round(str(tmp_path / 'r1'), 'B')
    pub.publish(run, 'B', [_row('T1', 'S1')], tested=200)
    r = pub.publish(run, 'A', [_row('T1', 'S1', **{**FAIL, 'cause': 'x'}), _row('T2', 'S1')], tested=0)['subtasks'][0]
    assert r['closed'] and not r['failedTesting'] and pub.status['S1'] == 'closed', r


@pytest.mark.parametrize('text', [None, '', '{"checks": [{"id"', '[]', '{}', '{"checks": [null]}'], ids=['missing', 'empty', 'torn', 'list', 'no checks', 'null row'])
def test_a_damaged_archived_round_answers_no_other_item(pub, tmp_path, text):
    run, old = _run('r1', A=['S1'], D=['S1']), tmp_path / 'r1' / 'A' / 'round'
    old.mkdir(parents=True)
    (old / 'finalize.json').write_text('{}', encoding='utf-8')
    if text is not None:
        (old / 'results.json').write_text(text, encoding='utf-8')
    run['items'][0].update(retest=True, only=['C1'])
    pub.publish(run, 'A', [_row('C1', 'S1')], tested=100)
    r = pub.publish(run, 'D', [_row('C1', 'S1', **FAIL), _row('D2', 'S1')], tested=50)['subtasks'][0]
    assert r['failedTesting'] and pub.status['S1'] == 'failedTesting', r


@pytest.mark.parametrize('cut', ['no results', 'pictures only'])
def test_an_archive_cut_short_keeps_another_retests_answer(pub, tmp_path, cut):
    """A's archive was cut short: a round without results.json, or a round of pictures only before the full one. B's later pass still answers D's T1."""
    from pokey.lib.retest import archive_round
    run, a = _run('r1', A=['S1'], D=['S1']), tmp_path / 'r1' / 'A'
    pub.publish(run, 'A', [_row('X1', 'S1', **FAIL)])
    pub.publish(run, 'D', [_row('T1', 'S1', **FAIL), _row('D2', 'S1')], tested=5)
    (tmp_path / 'r1' / 'run.json').write_text(json.dumps(run), encoding='utf-8')
    if cut == 'no results':
        (a / 'results.json').unlink()
    else:
        (a / 'round' / 'shots').mkdir(parents=True)
        (a / 'results.json').write_text(json.dumps({'checks': [_row('X1', 'S1', **FAIL)]}), encoding='utf-8')
    archive_round(str(tmp_path / 'r1'), 'A')
    run['items'][0].update(retest=True, only=['X1'])
    pub.publish(run, 'A', [_row('X1', 'S1')], tested=100)
    run['items'].append({**_run('r1', B=['S1'])['items'][0], 'retest': True, 'only': ['T1']})
    pub.publish(run, 'B', [_row('T1', 'S1')], tested=200)
    r = pub.publish(run, 'D', [_row('T1', 'S1', **{**FAIL, 'cause': 'x'}), _row('D2', 'S1')], tested=5)['subtasks'][0]
    assert r['closed'] and pub.status['S1'] == 'closed', r


@pytest.mark.parametrize('case', ['another task', 'another subtask', 'another subtask, no results', 'pending'])
def test_an_archived_round_counts_only_its_rows_on_the_task(pub, tmp_path, case):
    """A's archived round has X1 for another task, for another of its subtasks, or PENDING: B's later pass still answers D's X1."""
    from pokey.lib.retest import archive_round
    ts = {'another task': ['S9'], 'pending': ['S1']}.get(case, ['S9', 'S1'])
    run, a = _run('r1', A=ts, D=['S1']), tmp_path / 'r1' / 'A'
    rows = [_row('X1', ts[0], **({'result': 'PENDING'} if case == 'pending' else FAIL))] + [_row('A2', t) for t in ts]
    pub.publish(run, 'A', rows)
    pub.publish(run, 'D', [_row('X1', 'S1', **FAIL), _row('D2', 'S1')], tested=5)
    (tmp_path / 'r1' / 'run.json').write_text(json.dumps(run), encoding='utf-8')
    (a / 'results.json').write_text(json.dumps({'checks': rows}), encoding='utf-8')
    if 'no results' in case:
        (a / 'results.json').unlink()   # its finalize.json has the ids per task
    archive_round(str(tmp_path / 'r1'), 'A')
    run['items'][0].update(retest=True, only=['A2'], subtasks=[{'id': ts[0]}])
    pub.publish(run, 'A', [_row('A2', ts[0])], tested=100)
    run['items'].append({**_run('r1', B=['S1'])['items'][0], 'retest': True, 'only': ['X1']})
    pub.publish(run, 'B', [_row('X1', 'S1')], tested=200)
    r = pub.publish(run, 'D', [_row('X1', 'S1', **{**FAIL, 'cause': 'x'}), _row('D2', 'S1')], tested=5)['subtasks'][0]
    assert r['closed'] and pub.status['S1'] == 'closed', r


def test_a_corrected_item_counts_only_its_rows_on_the_task(pub):
    """B passed A's X1 on S1; D has X1 on its other task S9: D corrected later keeps S1 closed."""
    run = _run('r1', A=['S1'], D=['S9', 'S1'])
    pub.publish(run, 'A', [_row('X1', 'S1', **FAIL)])
    pub.publish(run, 'D', [_row('X1', 'S9'), _row('D2', 'S1')], tested=5)
    run['items'].append({**_run('r1', B=['S1'])['items'][0], 'retest': True, 'only': ['X1']})
    pub.publish(run, 'B', [_row('X1', 'S1')], tested=100)
    r = pub.publish(run, 'D', [_row('X1', 'S9', cause='x'), _row('D2', 'S1')], tested=5)['subtasks'][1]
    assert r['closed'] and pub.status['S1'] == 'closed', r


def test_a_retest_of_two_tasks_answers_a_check_only_on_its_task(pub):
    """R passes X1 on S9 and X2 on S1: D's failed X1 on S1 was never run again, S1 stays open."""
    run = _run('r1', A=['S9', 'S1'], D=['S1'])
    pub.publish(run, 'A', [_row('X1', 'S9', **FAIL), _row('X2', 'S1', **FAIL)])
    pub.publish(run, 'D', [_row('X1', 'S1', **FAIL), _row('D2', 'S1')], tested=5)
    run['items'].append({**_run('r1', R=['S9', 'S1'])['items'][0], 'retest': True, 'only': ['X1', 'X2']})
    s9, s1 = pub.publish(run, 'R', [_row('X1', 'S9'), _row('X2', 'S1')], tested=100)['subtasks']
    assert s9['closed'] and pub.status['S9'] == 'closed', s9
    assert not s1['closed'] and pub.status['S1'] == 'failedTesting', s1


def test_a_check_left_out_and_run_later_on_its_task_closes_both(pub):
    """R left X1 (S9) out, which holds S9 and S1; Q runs both checks: both tasks close."""
    run = _run('r1', A=['S9', 'S1'])
    pub.publish(run, 'A', [_row('X1', 'S9', **FAIL), _row('X2', 'S1', **FAIL)])
    for c, rows, t in (('R', [_row('X2', 'S1')], 100), ('Q', [_row('X1', 'S9'), _row('X2', 'S1')], 200)):
        run['items'].append({**_run('r1', **{c: ['S9', 'S1']})['items'][0], 'retest': True, 'only': ['X1', 'X2']})
        out = pub.publish(run, c, rows, tested=t)['subtasks']
        assert [v['closed'] for v in out] == [c == 'Q'] * 2, out


@pytest.mark.parametrize('case', ['two tasks, no results', 'one task, no task id'])
def test_an_archived_rounds_shared_id_answers_neither(pub, tmp_path, case):
    """A's archived round and D both have X1 on S1; B passes X1: it may be either's, so D corrected keeps the task open."""
    from pokey.lib.retest import archive_round
    ts = ['S9', 'S1'] if 'two' in case else ['S1']
    run, a = _run('r1', A=ts, D=['S1']), tmp_path / 'r1' / 'A'
    rows = [_row('X1', 'S1' if 'two' in case else '', **FAIL), _row('A2', ts[0])]
    pub.publish(run, 'A', rows)
    pub.publish(run, 'D', [_row('X1', 'S1', **FAIL), _row('D2', 'S1')], tested=5)
    (tmp_path / 'r1' / 'run.json').write_text(json.dumps(run), encoding='utf-8')
    (a / 'results.json').write_text(json.dumps({'checks': rows}), encoding='utf-8')
    if 'no results' in case:
        (a / 'results.json').unlink()
    archive_round(str(tmp_path / 'r1'), 'A')
    run['items'][0].update(retest=True, only=['A2'], subtasks=[{'id': ts[0]}])
    pub.publish(run, 'A', [_row('A2', ts[0])], tested=100)
    run['items'].append({**_run('r1', B=['S1'])['items'][0], 'retest': True, 'only': ['X1']})
    pub.publish(run, 'B', [_row('X1', 'S1')], tested=200)
    r = pub.publish(run, 'D', [_row('X1', 'S1', **{**FAIL, 'cause': 'x'}), _row('D2', 'S1')], tested=5)['subtasks'][0]
    assert not r['closed'] and pub.status['S1'] == 'failedTesting', r


def test_a_dup_task_counts_its_primarys_rows(pub):
    """D tests S9, whose dup is S1 (same rows); A and D both failed X1 on S1: B's pass answers neither, S1 stays open."""
    run = _run('r1', A=['S1'], D=['S9', 'S1'])
    run['items'][1]['dups'] = {'S1': 'S9'}
    pub.publish(run, 'A', [_row('X1', 'S1', **FAIL)])
    pub.publish(run, 'D', [_row('X1', 'S9', **FAIL), _row('D2', 'S9')], tested=5)
    run['items'].append({**_run('r1', B=['S1'])['items'][0], 'retest': True, 'only': ['X1']})
    pub.publish(run, 'B', [_row('X1', 'S1')], tested=100)
    r = pub.publish(run, 'D', [_row('X1', 'S9', **{**FAIL, 'cause': 'x'}), _row('D2', 'S9')], tested=5)['subtasks'][1]
    assert not r['closed'], r


def test_an_answered_check_still_counts_as_shared(pub):
    """A and D both failed X1; A, corrected after B passed it, still had X1: D, posted last, is not answered by B's pass."""
    run, a = _run('r1', A=['S1'], D=['S1']), [_row('X1', 'S1', **FAIL), _row('A2', 'S1')]
    pub.publish(run, 'A', a)
    run['items'].append({**_run('r1', B=['S1'])['items'][0], 'retest': True, 'only': ['X1']})
    pub.publish(run, 'B', [_row('X1', 'S1')], tested=100)
    pub.publish(run, 'A', [{**a[0], 'cause': 'x'}, a[1]])
    r = pub.publish(run, 'D', [_row('X1', 'S1', **FAIL), _row('D2', 'S1')], tested=5)['subtasks'][0]
    assert not r['closed'] and pub.status['S1'] == 'failedTesting', r


@pytest.mark.parametrize('archived', [False, True])
def test_a_record_without_open_ids_counts_all_it_ran(pub, tmp_path, archived):
    """D's record is from before openIds: it counts all D ran. X1 among them (not archived): B's pass answers neither; not among them: A's is answered."""
    from pokey.lib.retest import archive_round
    run, a = _run('r1', A=['S1'], D=['S1']), [_row('X1', 'S1', **FAIL), _row('A2', 'S1')]
    pub.publish(run, 'A', a)
    pub.publish(run, 'D', [_row('D1' if archived else 'X1', 'S1', **FAIL), _row('D2', 'S1')], tested=5)
    f = tmp_path / 'r1' / 'D' / 'finalize.json'
    fin = json.loads(f.read_text(encoding='utf-8'))
    del fin['subtasks'][0]['openIds']
    f.write_text(json.dumps(fin), encoding='utf-8')
    if archived:
        (tmp_path / 'r1' / 'run.json').write_text(json.dumps(run), encoding='utf-8')
        (tmp_path / 'r1' / 'D' / 'results.json').unlink()
        archive_round(str(tmp_path / 'r1'), 'D')
        run['items'][1].update(retest=True, only=['D1'])
        pub.publish(run, 'D', [_row('D1', 'S1')], tested=50)
    run['items'].append({**_run('r1', B=['S1'])['items'][0], 'retest': True, 'only': ['X1']})
    pub.publish(run, 'B', [_row('X1', 'S1')], tested=100)
    r = pub.publish(run, 'A', [{**a[0], 'cause': 'x'}, a[1]])['subtasks'][0]
    assert r['ranLater'] == archived and r['closed'] == archived, r


@pytest.mark.parametrize('who', ['A', 'D', 'A, D archived', 'A, D archived without results'])
def test_a_check_only_one_item_failed_is_answered(pub, tmp_path, who):
    """A failed X1, D passed its own X1: B's pass is A's, so A or D corrected later keeps the task closed."""
    from pokey.lib.retest import archive_round
    run = _run('r1', A=['S1'], D=['S1'])
    rows = {'A': [_row('X1', 'S1', **FAIL), _row('A2', 'S1')], 'D': [_row('X1', 'S1'), _row('D2', 'S1')]}
    pub.publish(run, 'A', rows['A'])
    pub.publish(run, 'D', rows['D'], tested=5)
    if 'archived' in who:
        f = tmp_path / 'r1' / 'D' / 'results.json'
        (tmp_path / 'r1' / 'run.json').write_text(json.dumps(run), encoding='utf-8')
        f.write_text(json.dumps({'checks': rows['D']}), encoding='utf-8')
        if 'without' in who:
            f.unlink()
        archive_round(str(tmp_path / 'r1'), 'D')
        run['items'][1].update(retest=True, only=['D2'])
        pub.publish(run, 'D', [_row('D2', 'S1')], tested=50)
    run['items'].append({**_run('r1', B=['S1'])['items'][0], 'retest': True, 'only': ['X1']})
    pub.publish(run, 'B', [_row('X1', 'S1')], tested=100)
    assert pub.status['S1'] == 'closed'
    c = who[0]
    pub.publish(run, c, [rows[c][0], {**rows[c][1], 'cause': 'x'}], tested=5 if c == 'D' else 0)
    assert pub.status['S1'] == 'closed'


def test_a_follow_up_takes_off_a_pending_check_only_on_its_task(pub):
    """AA has A's PENDING T1 (S1) under S9: S1 stays open, as when A is finalized last."""
    run = _run('r1', A=['S9', 'S1'])
    pub.publish(run, 'A', [_row('A1', 'S9'), _row('T1', 'S1', 'PENDING'), _row('A2', 'S1')])
    run['items'].append({**_run('r1', AA=['S9', 'S1'])['items'][0], 'only': ['T1']})
    r = pub.publish(run, 'AA', [_row('T1', 'S9'), _row('T2', 'S1')], tested=50)['subtasks'][1]
    assert not r['closed'] and 'S1' not in pub.status, r


def test_a_retest_row_with_a_wrong_task_id_counts_on_the_one_task(pub):
    """One task: every row is its own, so the retest's pass closes it."""
    run = _run('r1', A=['S1'])
    pub.publish(run, 'A', [_row('X1', 'S1', **FAIL), _row('A2', 'S1')])
    run['items'].append({**_run('r1', B=['S1'])['items'][0], 'retest': True, 'only': ['X1']})
    r = pub.publish(run, 'B', [_row('X1', 'S8')], tested=100)['subtasks'][0]
    assert r['closed'] and pub.status['S1'] == 'closed', r


def test_a_follow_up_retested_on_its_own_code_still_answers_the_first_item(pub, tmp_path):
    """AA ran A's PENDING T1, failed, and passed under its own code: A's T1 written as FAIL later keeps the task closed."""
    from pokey.lib.retest import archive_round
    run = _run('r1', A=['S1'], AA=['S1'])
    run['items'][1]['only'] = ['T1']
    pub.publish(run, 'A', [_row('T1', 'S1', 'PENDING'), _row('T2', 'S1')])
    pub.publish(run, 'AA', [_row('T1', 'S1', **FAIL)], tested=10)
    (tmp_path / 'r1' / 'run.json').write_text(json.dumps(run), encoding='utf-8')
    (tmp_path / 'r1' / 'AA' / 'results.json').write_text(json.dumps({'checks': [_row('T1', 'S1', **FAIL)]}), encoding='utf-8')
    archive_round(str(tmp_path / 'r1'), 'AA')
    run['items'][1]['retest'] = True
    pub.publish(run, 'AA', [_row('T1', 'S1')], tested=100)
    r = pub.publish(run, 'A', [_row('T1', 'S1', **FAIL), _row('T2', 'S1')])['subtasks'][0]
    assert r['closed'] and pub.status['S1'] == 'closed', r


def test_the_next_finalize_writes_what_the_tracker_refused(pub, monkeypatch):
    """A defect and the subtasks were both not written: the next finalize does both; a defect a later retest passed is asked for no more."""
    from _kit import config, tracker
    from pokey.lib import finalize_publish as fp
    real = config.setting
    monkeypatch.setattr(config, 'setting', lambda k, dv=None: 'items' if k == 'process.qaResult.newDefect' else real(k, dv))

    def down(*a, **k):
        raise RuntimeError('503')
    up = tracker.get_task
    monkeypatch.setattr(fp, 'file_findings', down)
    monkeypatch.setattr(tracker, 'get_task', down)
    run, rows = _run('r1', A=['S1']), [_row('T1', 'S1', 'FAIL'), _row('T9', 'S1', 'FAIL', defect='new', verify='seen again')]
    r = pub.publish(run, 'A', rows)['subtasks'][0]
    assert r['bugError'] and r['kidsLeft'], r
    monkeypatch.setattr(fp, 'file_findings', lambda *a, **k: {'items': ['QA1'], 'bugs': [], 'missing': []})
    monkeypatch.setattr(tracker, 'get_task', lambda i: {'status': pub.status.get(i), 'subtasks': [{'id': 'K1', 'status': 'inTest'}]})
    r = pub.publish(run, 'A', rows)['subtasks'][0]
    assert not r.get('bugError') and 'kidsLeft' not in r and pub.status['K1'] == 'failedTesting', (r, pub.status)
    monkeypatch.setattr(fp, 'file_findings', down)
    monkeypatch.setattr(tracker, 'get_task', up)
    run = _run('r2', A=['S2'], B=['S2'])
    run['items'][1].update(retest=True, only=['T9'])
    assert pub.publish(run, 'A', rows2 := [_row('T1', 'S2'), _row('T9', 'S2', 'FAIL', defect='new', verify='seen again')])['subtasks'][0]['bugError']
    pub.publish(run, 'B', [_row('T9', 'S2')], tested=1)
    assert not pub.publish(run, 'A', rows2)['subtasks'][0]['bugError']


@pytest.mark.parametrize('old, new', [('FAIL', 'PASS'), ('PASS', 'FAIL')])
def test_corrected_results_are_published_in_full(pub, old, new):
    """Changed rows without -Force: comment, report and status follow; the same rows again write nothing."""
    run = _run('r1', A=['S1'])
    pub.publish(run, 'A', [_row('C1', 'S1', old)])
    pub.publish(run, 'A', [_row('C1', 'S1', new)])
    assert pub.status['S1'] == {'PASS': 'closed', 'FAIL': 'failedTesting'}[new] and f"{int(new == 'PASS')} of 1 checks pass" in pub.texts['S1'], pub.texts
    pub.texts.clear()
    pub.publish(run, 'A', [_row('C1', 'S1', new)])
    assert not pub.texts


def test_subtasks_of_a_failed_parent_follow_later(pub, monkeypatch, capsys):
    """Subtasks that could not be read are set by the next finalize."""
    from _kit import tracker
    run, rows = _run('r1', A=['S1']), [_row('C1', 'S1', 'FAIL')]

    def down(i):
        raise RuntimeError('503')
    monkeypatch.setattr(tracker, 'get_task', down)
    assert pub.publish(run, 'A', rows)['subtasks'][0]['kidsLeft'] and 'run finalize -Code A again' in ''.join(capsys.readouterr())
    monkeypatch.setattr(tracker, 'get_task', lambda i: {'status': pub.status[i], 'subtasks': [{'id': 'K1', 'status': 'inTest'}, {'id': 'K2', 'status': 'open'}]})
    r = pub.publish(run, 'A', rows)['subtasks'][0]
    assert 'kidsLeft' not in r and pub.status == {'S1': 'failedTesting', 'K1': 'failedTesting'}, (r, pub.status)
    pub.status.clear()
    monkeypatch.setattr(tracker, 'get_task', down)
    pub.publish(run, 'A', rows, force=True)
    pub.status['S1'] = 'closed'   # the parent moved on: its subtasks stay
    monkeypatch.setattr(tracker, 'get_task', lambda i: {'status': pub.status[i], 'subtasks': [{'id': 'K1', 'status': 'inTest'}]})
    pub.publish(run, 'A', rows)
    assert pub.status == {'S1': 'closed'}


def test_a_fix_merged_during_the_test_or_not_readable_keeps_the_task_open(pub, monkeypatch, tmp_path):
    """The test starts with its first picture, not with a file written at the publish; an MR the host does not answer for is no 'nothing newer'."""
    from _kit import host
    shot = tmp_path / 'r1' / 'A' / 'shots' / 'A-C1_01_x.png'
    shot.parent.mkdir(parents=True)
    shot.write_text('x', encoding='utf-8')
    late = tmp_path / 'r1' / 'A' / 'evidence' / 'A-C1_02_x.txt'
    late.parent.mkdir()
    late.write_text('x', encoding='utf-8')
    os.utime(shot, (1.8e9, 1.8e9))
    os.utime(late, (1.8e9 + 3600, 1.8e9 + 3600))
    run = _run('r1', A=['S1'])
    run['items'][0]['subtasks'][0]['mrs'] = 'g/a!1'
    monkeypatch.setattr(host, 'host_project', lambda r, raw=False: r)
    monkeypatch.setattr(host, 'invoke', lambda *a, **k: {'merged_at': '2027-01-15T08:30:00+00:00'})   # 30 min after the first picture
    r = pub.publish(run, 'A', [_row('C1', 'S1')])['subtasks'][0]
    assert r['late'] == ['g/a!1'] and not r['closed'], r
    for answer in (None, {}):
        monkeypatch.setattr(host, 'invoke', lambda *a, v=answer, **k: v)
        r = pub.publish(run, 'A', [_row('C1', 'S1')])['subtasks'][0]
        assert not r['closed'] and 'g/a!1 could not be read' in r['keptOpen'], r
    answers = iter([None, {'merged_at': '2027-01-15T07:00:00+00:00'}])
    monkeypatch.setattr(host, 'invoke', lambda *a, **k: next(answers))   # one lost read holds nothing
    assert pub.publish(run, 'A', [_row('C1', 'S1')])['subtasks'][0]['closed']


def test_a_refused_comment_ends_the_publish_red(tmp_path, monkeypatch, capsys):
    """No comment and no status written: EXIT=1, so the caller's repeat runs."""
    from pokey.lib import finalize as fz, finalize_publish as fp, targets
    d = tmp_path / 'r1' / 'A'
    d.mkdir(parents=True)
    (tmp_path / 'r1' / 'run.json').write_text(json.dumps({'title': 'r', 'target': 'stage', 'items': [{'code': 'A', 'subtasks': [{'id': 'S1'}]}]}), encoding='utf-8')
    (d / 'results.json').write_text(json.dumps({'checks': [_row('C1', 'S1')]}), encoding='utf-8')
    monkeypatch.setattr(targets, 'seat_data', lambda leaf: [])
    monkeypatch.setattr(fz, '_prose', lambda *a: [])
    monkeypatch.setattr(fz, 'kit_caused_fails', lambda *a: [])
    rec = {'id': 'S1', 'commentFailed': True}
    monkeypatch.setattr(fp, '_publish', lambda *a: {'doc': 'd', 'subtasks': [rec]})
    assert fz.finalize(run_dir=str(tmp_path / 'r1'), code='A', report='md') == 1 and 'EXIT=1' in capsys.readouterr().out
    del rec['commentFailed']
    assert fz.finalize(run_dir=str(tmp_path / 'r1'), code='A', report='md') == 0


def test_a_new_round_starts_without_the_old_pictures(tmp_path, monkeypatch):
    """The archived round takes its pictures with it; a round that never had a result keeps them."""
    from pokey.lib.finalize import _gather
    from pokey.lib.retest import archive_round
    d = tmp_path / 'A'
    (d / 'shots').mkdir(parents=True)
    (d / 'shots' / 'A-C1_01_x.png').write_text('old', encoding='utf-8')
    assert not archive_round(str(tmp_path), 'A') and (d / 'shots').is_dir()
    (d / 'results.json').write_text('{}', encoding='utf-8')
    move = os.replace

    def locked(a, b):
        raise PermissionError(a)
    monkeypatch.setattr(os, 'replace', locked)
    with pytest.raises(PermissionError):
        archive_round(str(tmp_path), 'A')
    assert (d / 'results.json').exists()   # the next try archives the round again
    monkeypatch.setattr(os, 'replace', move)
    archive_round(str(tmp_path), 'A')
    assert not (d / 'shots').exists() and [p.read_text(encoding='utf-8') for p in d.glob('round*/shots/*.png')] == ['old']
    lost = _gather(str(d), str(tmp_path), 'A', {'checks': [{'id': 'C1', 'evidence': ['A-C1_01_x.png']}]}, True, 'results.json')[2]
    assert [n for _, n in lost] == ['A-C1_01_x.png']   # cited by the new round, not taken from the old one


@pytest.mark.parametrize('result', ['PASS', 'FAIL'])
def test_a_task_put_on_hold_since_the_test_keeps_its_status(pub, result):
    pub.status['S1'] = 'onHold'
    r = pub.publish(_run('r1', A=['S1']), 'A', [_row('C1', 'S1', result)])['subtasks'][0]
    assert pub.status == {'S1': 'onHold'} and 'moved to onHold' in r['keptOpen'] and pub.texts['S1'], r


@pytest.mark.parametrize('tested, now, wrote, result, ends, says', [
    ('inTest', 'inProgress', '', 'PASS', 'inProgress', 'moved to inProgress since the test'), ('inTest', 'review', '', 'FAIL', 'review', 'moved to review since the test'),
    ('inTest', 'failedTesting', '', 'PASS', 'failedTesting', 'moved to failedTesting since the test'), ('inTest', 'promoted', '', 'FAIL', 'promoted', 'moved to promoted since the test'),
    ('', 'review', '', 'PASS', 'review', 'status at the test is not recorded'), ('review', 'review', '', 'PASS', 'closed', ''), ('review', 'promoted', '', 'PASS', 'closed', ''),
    ('failedTesting', 'failedTesting', '', 'PASS', 'closed', ''), ('inTest', 'inProgress', 'inProgress', 'PASS', 'closed', ''), ('inTest', 'onHold', 'onHold', 'PASS', 'onHold', 'moved to onHold')])
def test_a_status_a_person_moved_since_the_test_is_kept(pub, monkeypatch, tested, now, wrote, result, ends, says):
    """N512: publishing adds its comment only. The tested status, the kit's own last write or a later step of the flow is no move."""
    run = _run('r1', A=['S1'])
    run['items'][0]['subtasks'][0]['status'] = tested
    pub.status['S1'] = now
    pub.index['S1'] = {'envRuns': [], 'kitStatus': wrote, 'kitStatusAt': '2026-12-02T00:00:00'}
    r = pub.publish(run, 'A', [_row('C1', 'S1', result)])['subtasks'][0]
    assert pub.status == {'S1': ends} and pub.texts['S1'] and says in str(r.get('keptOpen') or ''), r


def test_a_status_not_read_is_kept(pub, monkeypatch):
    from _kit import tracker

    def lost(i):
        raise RuntimeError('503')
    monkeypatch.setattr(tracker, 'get_task', lost)
    r = pub.publish(_run('r1', A=['S1']), 'A', [_row('C1', 'S1')])['subtasks'][0]
    assert not pub.status and 'could not be read' in r['keptOpen'], r


def test_a_retest_records_the_status_it_tests(monkeypatch, tmp_path):
    from _kit import tracker
    from pokey.lib.retest import retest
    (tmp_path / 'run.json').write_text('{"items": []}', encoding='utf-8')
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'name': 'n', 'status': 'failed testing'})
    monkeypatch.setattr(tracker, 'get_comments', lambda i: [])
    retest(run_dir=str(tmp_path).replace('\\', '/'), task='S1', code='B', only=['C1'], lane='api')
    assert json.loads((tmp_path / 'run.json').read_text(encoding='utf-8'))['items'][0]['subtasks'][0]['status'] == 'failed testing'


@pytest.mark.parametrize('since, moved', [('2020-01-01T00:00:00', False), ('2099-01-01T00:00:00', True)])
def test_the_kits_own_write_since_the_test_is_no_move(kit_env, monkeypatch, since, moved):
    """The real store: the record complete_status_write leaves is the one moved() reads; one older than the test excuses nothing."""
    from _kit import tracker
    from crafty.lib import task_status
    from pokey.lib.finalize_publish import _Publish
    monkeypatch.setattr(tracker, 'DRY', False)
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'id': i, 'status': 'inProgress'})
    monkeypatch.setattr(tracker, 'status_is', lambda st, ks: st in ks)
    p = _Publish.__new__(_Publish)
    p.item, p.run, p.try_say = {'added': since}, {}, lambda fn, what: fn()
    task_status.complete_status_write('F1', 'inProgress', 'ok', {}, '')
    assert bool(p.moved({'id': 'F1', 'status': 'inTest'})) is moved
