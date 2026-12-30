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


def _run(leaf, **items):
    return {'leaf': leaf, 'title': 'r', 'target': 'stage', 'items': [{'code': c, 'subtasks': [{'id': t} for t in ts]} for c, ts in items.items()]}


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
