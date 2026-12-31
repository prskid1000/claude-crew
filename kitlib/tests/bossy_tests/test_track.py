"""track (bossy/lib/track.py): task refs, fix MRs, promotion past duplicates and on subtask docs, area MRs per item task, a dead workflow's hold, the pending ask by task or MR. Usage: python -X utf8 kitlib/tests/kit_tests.py --area track. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, types

import pytest


def _put(d, name, body):
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name), 'w', encoding='utf-8') as fh:
        json.dump(body, fh)


def test_track_refs_and_dangling_routes(kit_env, monkeypatch, tmp_path):
    from _kit import tracker
    from bossy.lib import track
    assert not track.MR_REF.fullmatch(track.norm_ref('https://gitlab.example/-/project/1234/merge_requests/71'))   # refused on add, BADREF on run
    assert track.MR_REF.fullmatch(track.norm_ref('https://gitlab.example/g/shop-web/-/merge_requests/71'))
    assert track.norm_ref('https://gitlab.example/g/shop-web/merge_requests/71') == track.norm_ref('https://gitlab.example/g/shop-web/-/merge_requests/71')   # both forms: one key
    (tmp_path / 'run-live.json').write_text('{}', encoding='utf-8')
    err = {'run-old': RuntimeError('HTTP 404: task not found'), 'run-ended-b': tracker.TaskGone('HTTP 401 Team not authorized'), 'T2': RuntimeError('timed out')}
    monkeypatch.setattr(tracker, 'get_task', lambda i: {'name': 'x'} if i == 'T1' else (_ for _ in ()).throw(err[i]))
    w = str(tmp_path)
    assert track.route_target_live(w, {'to': 'run-live', 'kind': 'run'}) and not track.route_target_live(w, {'to': 'run-gone', 'kind': 'run'})
    assert track.route_target_live(w, {'to': 'T1', 'kind': 'task'}) and not track.route_target_live(w, {'to': 'run-ended-b', 'kind': 'task'})
    assert not track.route_target_live(w, {'to': 'run-old', 'kind': 'task'}) and track.route_target_live(w, {'to': 'T2', 'kind': 'task'})   # network: not gone
    from _kit import status
    (tmp_path / 'journal.jsonl').write_text('\n'.join(json.dumps({'type': 'result', 'result': r}) for r in (
        {'done': True, 'mrs': True, 'needsLiveCheck': True}, {'done': ['T9 shipped'], 'needsLiveCheck': ['open the card']})), encoding='utf-8')
    monkeypatch.setattr(status, 'workflow_dirs', lambda: [w])
    assert track._Track.live_steps({'task': 'T9', 'mrs': []}) == ['open the card']   # bool fields in a journal result are skipped
    calls, newest = [], [{'iid': 4, 'title': '#T7 fix', 'source_branch': 'x', 'state': 'opened'}, {'iid': 5, 'title': 'y', 'source_branch': 'fix/#T7-a', 'state': 'merged'}]
    monkeypatch.setattr(track, 'proj_path', lambda r: f'g/{r}')
    monkeypatch.setattr(track.host, 'invoke', lambda v, a: calls.append(a.get('search', '')) or ([] if a.get('search') else newest))
    monkeypatch.setattr(track.config.conf(), 'tracker_tag', '#', raising=False)
    assert track.find_task_mrs('T7', ['w'], recent=True) == ['w!4', 'w!5'] and calls == ['']   # a rediscovery: the shared newest list, no per-task search
    assert track.find_task_mrs('T7', ['w']) == ['w!4', 'w!5'] and calls[1:] == ['', '#T7']

    titles = {'4': 'chore: no tag'}
    monkeypatch.setattr(track.host, 'invoke', lambda v, a, **k: {'title': titles[a['n']]} if a['n'] in titles else None)
    assert track.run_track('add', mrs=['w!4'], discover=True)[0].startswith('NO-TASK w!4:')   # an item with no tracker task: nothing to track, no failure
    for kw in ({'mrs': ['w!4']}, {'mrs': ['w!5'], 'discover': True}):   # typed by hand, or an MR that was not read: still refused
        with pytest.raises(Exception, match='needs a real -Task'):
            track.run_track('add', **kw)

    def gone(t, **k):
        raise track.tracker.TaskGone(t)
    monkeypatch.setattr(track.tracker, 'get_task', gone)
    with pytest.raises(Exception, match='merge order would be dropped'):
        track.run_track('add', task='F1', mrs=['w!4'], merge_after=['w!4>w!5'])

    def slow(t, **k):
        raise RuntimeError('timed out')
    monkeypatch.setattr(track.tracker, 'get_task', slow)   # another read error passes
    assert 'merge-after: w!4>w!5' in str(track.run_track('add', task='F1', mrs=['w!4'], merge_after=['w!4>w!5']))


@pytest.mark.parametrize('mr, refused, says', [
    ({'merge_when_pipeline_succeeds': True}, False, 'NOTE: cancelled the scheduled merge of w!4: it merges after w!5'),
    ({'merge_when_pipeline_succeeds': True}, True, 'could NOT be cancelled'),
    (None, True, 'could not check'),
    ({'merge_when_pipeline_succeeds': False}, False, '')])
def test_merge_after_says_whether_the_scheduled_merge_really_stopped(kit_env, monkeypatch, mr, refused, says):
    """N184: a refused cancel and a failed read are said, never 'cancelled' or silence: that MR would merge before the one it waits for."""
    from bossy.lib import track
    asked = []

    def invoke(verb, a=None, **k):
        asked.append(verb)
        monkeypatch.setattr(track.host, 'LAST_FAILED', refused)
        return mr if verb == 'mr.get' else None
    monkeypatch.setattr(track, 'proj_path', lambda r: f'g/{r}')
    monkeypatch.setattr(track.host, 'invoke', invoke)
    monkeypatch.setattr(track._Track, 'mr_state', lambda *a, **k: 'opened')
    monkeypatch.setattr(track.tracker, 'get_task', lambda *a, **k: {'id': 'F1', 'status': 'for review'})
    out = '\n'.join(str(x) for x in track.run_track('add', task='F1', mrs=['w!4'], merge_after=['w!4>w!5']))
    said = [x for x in out.splitlines() if 'scheduled merge' in x]
    assert (says in said[0] if says else not said) and ('mr.unauto' in asked) == bool((mr or {}).get('merge_when_pipeline_succeeds')), out


def test_failed_task_follows_its_fix_mrs(failed_task, monkeypatch):
    """A failed-testing task follows its fix MRs: none marked: stays; one open: review; all merged: promoted (due for its in-test check);
    old merged MRs alone never promote it."""
    from _kit import jsonio, tracker
    from bossy.lib import track
    from crafty.lib import task_items
    st, mrs, sets = failed_task
    fake = tracker.set_status
    monkeypatch.setattr(tracker, 'set_status', lambda i, s, back='', dep='': fake(i, s, back) and task_items.complete_status_write(i, s, 'ok', {}, back) or 'ok')
    t = track._Track({**track._FLAGS, 'detail': True}, {}, [])
    t.promote(t.load('F1'), [])
    assert 'no fix MR marked' in t.out[-1] and not sets
    out = track.run_track('add', task='F1', mrs=['w!2'])
    assert jsonio.read_tracking()['tasks']['F1']['routedMrs'] == ['w!2'] and any('fix MRs: w!2' in x for x in out)
    assert t.route_refs({'kind': 'task', 'to': 'F1'}) == ['w!1', 'w!2'] and t.route_refs({'kind': 'task', 'to': 'gone'}) == []
    track.run_track('run', task='F1', detail=True)   # its fix MR open: review
    assert sets[-1][:2] == ('F1', 'review') and 'fix MR open' in sets[-1][2]
    assert jsonio.read_tracking()['tasks']['F1']['mergedMrs'] == ['w!1']   # a merged MR is kept on the record
    assert t.task_mr_state({'task': 'F1', 'mergedMrs': ['w!1']}, 'w!1') == 'merged'   # answered from the record
    mrs['w!2'], mrs['w!1'], st['F1'] = 'merged', 'opened', 'failed testing'   # w!1 now answers 'opened': a re-asked call would block the promote
    jsonio.update_tracking(lambda x: x['tasks']['F1'].update(lagAt='2000-01-01T00:00:00Z'))
    track.run_track('run', task='F1', detail=True)   # all merged: promoted
    assert sets[-1][:2] == ('F1', 'promoted') and 'fixed by w!2' in sets[-1][2]
    assert jsonio.read_tracking()['tasks']['F1'].get('inTestDue')   # the promote's hook mark survives the run's save
    seen = []   # a LAG line repeated inside track.lagRecheckMinutes: no fresh tracker view per beat
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: seen.append(fresh) or {'id': i, 'name': 'x', 'status': 'in progress'})
    jsonio.update_tracking(lambda x: x['tasks'].update({'F3': {'task': 'F3', 'mrs': ['w!1'], 'onMerged': ['promoted'], 'done': False,
                                                               'lagLine': 'LAG F3: all MRs merged at 10:00', 'lagAt': track._stamp()}}))
    assert 'LAG F3: all MRs merged at 10:00' in track.run_track('run', task='F3', detail=True) and seen and True not in seen


def test_a_task_merged_into_a_feature_branch_waits_for_the_line(failed_task, kit_conf, monkeypatch):
    """N287: all MRs merged, one into another feature branch: held with its reason until that branch is on the main line; an unread one is held too."""
    from _kit import jsonio
    from bossy.lib import track
    st, mrs, sets = failed_task
    kit_conf({'gitHostGroup': 'g', 'repos': [{'name': 'w', 'target': 'main'}]})
    st['F1'], ups = 'for review', []
    mr = {'state': 'merged', 'iid': 1, 'target_branch': 'feat/base', 'merged_at': '2026-01-02T10:00:00Z', 'merge_commit_sha': 'a' * 40}
    monkeypatch.setattr(track.host, 'invoke', lambda v, a=None, **k: {'mr.get': mr, 'mr.list': ups, 'repo.base': {'id': 'b' * 40}}.get(v))
    out = track.run_track('run', task='F1', detail=True)
    assert not sets and any('HOLD F1' in x and 'w!1 is merged into feat/base, waits for feat/base to reach main' in x for x in out), out
    good, mr = mr, {}
    out = track.run_track('run', task='F1', detail=True)
    assert not sets and any('HOLD F1' in x and 'could not check' in x for x in out), out
    mr = good
    ups.append({'iid': 7, 'source_branch': 'feat/base', 'target_branch': 'main', 'merged_at': '2026-01-03T10:00:00Z', 'merge_commit_sha': 'c' * 40})
    track.run_track('run', task='F1', detail=True)
    assert sets[-1][:2] == ('F1', 'promoted') and jsonio.read_tracking()['tasks']['F1']['onLine'] == ['w!1']


def test_a_fix_mark_waits_for_the_status_past_other_adds(failed_task, monkeypatch):
    """The kept mark (unjudged): a second add, an add while a run goes on, a done task's launched fix round, a deleted task."""
    from _kit import jsonio, tracker
    from bossy.lib import track
    st, mrs, sets = failed_task
    read, rec = tracker.get_task, lambda: jsonio.read_tracking()['tasks']['F1']
    monkeypatch.setattr(track.config.conf(), 'tracker_type', 'clickup', raising=False)
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {})
    mrs['w!2'] = mrs['w!3'] = 'opened'
    jsonio.update_tracking(lambda x: x['tasks']['F1'].update(done=True, doneAt=track._stamp()))
    track.run_track('add', task='F1', mrs=['w!2'])
    t = track._Track({**track._FLAGS, 'detail': True}, {}, [])
    o = t.load('F1')   # a run read the record, then the second add comes
    track.run_track('add', task='F1', mrs=['w!3'])
    assert rec()['unjudged'] == {'mrs': ['w!2', 'w!3'], 'done': True}
    monkeypatch.setattr(tracker, 'get_task', read)
    st['F1'] = 'in progress'
    assert t.judge(o)
    t.save(o, run=True)
    assert rec()['routedMrs'] == ['w!2'] and rec()['unjudged']['mrs'] == ['w!2', 'w!3']
    o = t.load('F1')
    assert t.judge(o)
    t.save(o, run=True)
    assert rec()['routedMrs'] == ['w!2', 'w!3'] and 'unjudged' not in rec()
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: (_ for _ in ()).throw(tracker.TaskGone('gone')))
    assert t.judge({'task': 'F1', 'unjudged': {'mrs': ['w!2'], 'done': False}})   # deleted: nothing to wait for


@pytest.mark.parametrize('read_', [True, False])
def test_a_removed_mr_is_no_fix(failed_task, monkeypatch, read_):
    """A wrong MR added and removed again promoted the failed task as fixed by it."""
    from _kit import jsonio, tracker
    from bossy.lib import track
    st, mrs, sets = failed_task
    read = tracker.get_task
    monkeypatch.setattr(track.config.conf(), 'tracker_type', 'clickup', raising=False)
    monkeypatch.setattr(tracker, 'get_task', read if read_ else lambda i, fresh=False: {})
    mrs['w!2'] = 'opened'
    track.run_track('add', task='F1', mrs=['w!2'])
    track.run_track('remove', task='F1', mrs=['w!2'], reason='wrong MR')
    mrs['w!2'] = 'merged'
    monkeypatch.setattr(tracker, 'get_task', read)
    track.run_track('run', task='F1', detail=True)
    rec = jsonio.read_tracking()['tasks']['F1']
    assert not sets and not rec.get('routedMrs') and 'unjudged' not in rec


@pytest.mark.parametrize('mark', ['routedMrs', 'unjudged'])
def test_a_remove_while_a_run_goes_on_leaves_no_fix_mark(failed_task, monkeypatch, mark):
    from _kit import jsonio, tracker
    from bossy.lib import track
    _, mrs, _ = failed_task
    if mark == 'unjudged':
        monkeypatch.setattr(track.config.conf(), 'tracker_type', 'clickup', raising=False)
        monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {})
    mrs['w!2'] = 'opened'
    track.run_track('add', task='F1', mrs=['w!2'])
    t = track._Track({**track._FLAGS, 'detail': True}, {}, [])
    o = t.load('F1')
    assert o.get(mark)
    track.run_track('remove', task='F1', mrs=['w!2'], reason='wrong MR')
    t.save(o, run=True)
    rec = jsonio.read_tracking()['tasks']['F1']
    assert not rec.get('routedMrs') and 'unjudged' not in rec


def test_a_reopened_task_with_an_unread_status_still_names_its_failed_pipeline(failed_task, monkeypatch):
    from _kit import jsonio, tracker
    from bossy.lib import track
    st, mrs, sets = failed_task
    monkeypatch.setattr(track.config.conf(), 'tracker_type', 'clickup', raising=False)
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {})
    mrs['w!1'] = 'opened (pipeline failed)'
    jsonio.update_tracking(lambda x: x['tasks']['F1'].update(discover=True, discoveredAt=track._stamp(), reopenedAt=track._stamp(), mergedMrs=[]))
    assert 'ATTENTION F1: w!1' in str(track.run_track('run', task='F1', detail=True)) and not sets


def test_a_move_another_agent_owns_is_retried_not_kept(failed_task, monkeypatch):
    from _kit import jsonio, tracker
    from bossy.lib import track
    st = failed_task[0]
    st['F1'], move = 'review', tracker.set_status
    monkeypatch.setattr(tracker, 'set_status', lambda i, s, back='': f"SKIPPED: {i} kept 'review': devy-1 owns its code round, not server")
    t = track._Track({**track._FLAGS, 'detail': True}, {}, [])
    t.promote(t.load('F1'), [])
    assert not jsonio.read_tracking()['tasks']['F1'].get('done')
    monkeypatch.setattr(tracker, 'set_status', move)
    t.promote(t.load('F1'), [])
    assert jsonio.read_tracking()['tasks']['F1']['done']


def test_a_status_not_read_moves_and_finishes_no_task(failed_task, monkeypatch):
    """N602: one lost read of a failed task promoted it with no fix, or marked it done, so its later fix was not followed."""
    from _kit import jsonio, tracker
    from bossy.lib import track
    st, sets, rec = failed_task[0], failed_task[2], lambda: jsonio.read_tracking()['tasks']['F1']
    read, move = tracker.get_task, tracker.set_status
    monkeypatch.setattr(track.config.conf(), 'tracker_type', 'clickup', raising=False)   # 'none' never has a status

    def lost(i, fresh=False):
        raise RuntimeError('timed out')
    t = track._Track({**track._FLAGS, 'detail': True}, {}, [])
    monkeypatch.setattr(tracker, 'get_task', lost)
    t.promote(t.load('F1'), [])
    assert not sets and not rec().get('done') and 'status was not read' in t.out[-1]
    monkeypatch.setattr(tracker, 'get_task', read)
    st['F1'] = 'in progress'   # read now, set back to failed before the move
    monkeypatch.setattr(tracker, 'set_status', lambda i, s, back='': f"SKIPPED: {i} kept 'failed testing': {track.no_fix(i, t.load(i))}")
    t.promote(t.load('F1'), [])
    assert not rec().get('done') and 'no fix MR marked' in t.out[-1]
    monkeypatch.setattr(tracker, 'set_status', move)
    t.promote(t.load('F1'), [])
    assert sets[-1][:2] == ('F1', 'promoted') and rec()['done']
    monkeypatch.setattr(track.config.conf(), 'tracker_type', 'none', raising=False)   # no tracker: no status to wait for
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {})
    jsonio.update_tracking(lambda x: x['tasks']['F1'].update(done=False))
    t.promote(t.load('F1'), [])
    assert rec()['done']


def test_a_fix_added_while_the_status_is_unread_is_still_the_fix(failed_task, monkeypatch):
    """N602: its mark was lost, and every later run said 'no fix MR marked'."""
    from _kit import jsonio, tracker
    from bossy.lib import track
    st, mrs, sets = failed_task
    read, state = tracker.get_task, {'lost': True}
    monkeypatch.setattr(track.config.conf(), 'tracker_type', 'clickup', raising=False)
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {} if state['lost'] else read(i))
    mrs['w!2'] = 'merged'
    track.run_track('add', task='F1', mrs=['w!2'])
    assert 'status was not read' in str(track.run_track('run', task='F1', detail=True)) and not sets
    state['lost'] = False
    track.run_track('run', task='F1', detail=True)
    rec = jsonio.read_tracking()['tasks']['F1']
    assert sets[-1][:2] == ('F1', 'promoted') and 'fixed by w!2' in sets[-1][2] and 'unjudged' not in rec


@pytest.mark.parametrize('lost', ['the search', 'the newest', 'the status'])
def test_a_list_not_read_is_no_answer(failed_task, monkeypatch, lost):
    """N604: a failed list call read as "no MR in that repo": the task was promoted and finished while the other repo's MR was open."""
    from _kit import jsonio, tracker
    from bossy.lib import track
    st, mrs, sets = failed_task
    conf, read = track.config.conf(), tracker.get_task
    monkeypatch.setattr(conf, 'tracker_type', 'clickup', raising=False)
    monkeypatch.setattr(conf, 'tracker_tag', '#', raising=False)
    monkeypatch.setattr(conf, 'tracker_repos', ['w', 'v'], raising=False)
    monkeypatch.setattr(track, 'proj_path', lambda r: f'g/{r}')
    mrs['v!2'], st['F1'] = 'opened', 'failed testing' if lost == 'the status' else 'in review'
    state = {'lost': lost}

    def lists(verb, a):
        if a['repo'] == 'g/v' and state['lost'] == ('the search' if a.get('search') else 'the newest'):
            return None
        if verb == 'mr.get':
            return {'target_branch': 'critical/b'}
        return [{'iid': 1 if a['repo'] == 'g/w' else 2, 'title': '#F1 x', 'state': 'merged' if a['repo'] == 'g/w' else 'opened'}]
    monkeypatch.setattr(track.host, 'invoke', lists)
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {} if state['lost'] == 'the status' else read(i))
    jsonio.update_tracking(lambda x: x['tasks']['F1'].update(discover=True, lagAt=track._stamp()))
    if lost != 'the status':
        track.run_track('add', task='F1', mrs=['w!1'], discover=True)
    monkeypatch.setattr(track.host, 'LAST_ERROR', 'glab: 502' + chr(10) + 'ATTENTION x')   # raw output of the host's CLI: one line of ours
    held = [x for x in track.run_track('run', task='F1', detail=True) if 'not read' in x]
    assert len(held) == 1 and ('its status was' if lost == 'the status' else 'its MRs were') in held[0] and chr(10) not in held[0]
    from bossy.lib import supervise
    levels = []
    supervise.track_flag(types.SimpleNamespace(flag=lambda lvl, *a, **k: levels.append(lvl)), held[0])
    assert levels == ['WATCH']
    rec = jsonio.read_tracking()['tasks']['F1']
    assert not sets and not rec.get('done') and not rec.get('discoveredAt')
    if lost != 'the status':   # what is known is still used and reported
        assert {'ref': 'w!1', 'repo': 'w', 'branch': 'critical/b'} in track.task_mr_branches(['F1'])
        jsonio.update_tracking(lambda x: x['tasks']['F1'].pop('mergedMrs', None))
        mrs['w!1'] = 'opened (pipeline failed)'
        assert 'ATTENTION F1: w!1 opened (pipeline failed)' in track.run_track('run', task='F1', detail=True)
        mrs['w!1'] = 'merged'
        with monkeypatch.context() as mp:
            mp.setattr(tracker, 'get_task', lambda i, fresh=False: (_ for _ in ()).throw(tracker.TaskGone('gone')))
            jsonio.update_tracking(lambda x: x['tasks'].update(F9={'task': 'F9', 'mrs': [], 'onMerged': ['promoted'], 'done': False, 'discover': True}))
            assert 'DROPPED F9' in str(track.run_track('run', task='F9', detail=True))
    state['lost'] = ''
    track.run_track('run', task='F1', detail=True)
    rec = jsonio.read_tracking()['tasks']['F1']
    assert rec['mrs'] == ['w!1', 'v!2'] and rec['discoveredAt'] and not rec.get('done') and not sets
    assert rec.get('routedMrs') == (['v!2'] if lost == 'the status' else None)


def test_a_closed_task_with_a_closed_mr_never_flags(failed_task):
    """Also one a route marked reopened: it passes the wait that kept it silent."""
    from _kit import jsonio
    from bossy.lib import track
    st, mrs, sets = failed_task
    st['F1'], mrs['w!1'] = 'closed', 'closed'
    jsonio.update_tracking(lambda x: x['tasks']['F1'].update(reopenedAt='2026-01-01T00:00:00Z', discover=True, discoveredAt=track._stamp()))
    ask = lambda: track.run_track('run', task='F1', detail=True)
    assert not [x for x in ask() if 'ATTENTION' in x] and not sets
    mrs['w!2'] = 'opened pipeline failed'   # an MR still open there: worth a look
    jsonio.update_tracking(lambda x: x['tasks']['F1'].update(mrs=['w!1', 'w!2']))
    assert [x for x in ask() if x.startswith('ATTENTION F1:')]
    jsonio.update_tracking(lambda x: x['tasks']['F1'].update(mrs=['w!1']))
    st['F1'] = 'review'
    assert [x for x in ask() if x.startswith('ATTENTION F1:') and 'closed' in x]


def test_merged_task_promotes_past_a_closed_duplicate(failed_task, tmp_path, monkeypatch):
    """All merged: promoted past a closed duplicate; a lone closed MR: ATTENTION. A deferred hold clears when a newer wave lists each item
    done; a launched run with no wave file is a run. A cached 'failed testing' is read again live: a task closed since then stays closed."""
    from _kit import jsonio, paths, tracker
    from bossy.lib import track
    st, mrs, sets = failed_task
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(routedMrs=['w!1']))
    view = tracker.get_task
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {**view(i), 'status': 'closed'} if fresh else view(i))
    t = track._Track({**track._FLAGS, 'detail': True}, {}, [])
    t.promote(t.load('F1'), [])
    assert not sets and jsonio.read_tracking()['tasks']['F1']['done']
    monkeypatch.setattr(tracker, 'get_task', view)
    fixes = lambda: [jsonio.read_tracking()['tasks']['F1'].get(k) for k in ('routedMrs', 'fixedMrs')]
    assert fixes() == [[], ['w!1']]   # past promoted: its round is over, a second failure needs a new fix
    st['F1'] = 'in test'
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(done=False, routedMrs=['w!1'], fixedMrs=[], holdPromotion='deferred items: X3'))
    assert 'already past promoted' in t.held_past(t.load('F1')) and fixes() == [[], ['w!1']]
    st['F1'] = 'failed testing'
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(done=False, routedMrs=['w!1'], holdPromotion=''))
    jsonio.update_task_index('F1', lambda x: x.update(envRuns=[{'fail': 2, 'at': '2026-01-03T10:00:00Z'}]))
    monkeypatch.setattr(track, 'proj_path', lambda r: r)
    monkeypatch.setattr(track.host, 'invoke', lambda *a, **k: {'state': 'merged', 'merged_at': '2026-01-02T10:00:00Z'})
    t.promote(t.load('F1'), [])   # its fix MR merged before the failing result: never promoted on it
    assert 'no fix MR marked' in t.out[-1] and not sets
    at = {'1': '2026-01-02T10:00:00Z', '9': '2026-01-04T10:00:00Z'}
    monkeypatch.setattr(track.host, 'invoke', lambda op, a=None, **k: {'state': 'merged' if str(a['n']) in at else 'opened', 'merged_at': at.get(str(a['n']))} if op == 'mr.get' else [])
    assert track.fix_mrs('F1', {'mrs': ['w!1', 'w!9', 'w!30']}) == ['w!9', 'w!30']   # none marked: an open one is waited for too
    from crafty.lib import task_status
    write = lambda was, to: task_status.status_write('F1', to, '', {'id': 'F1', 'name': 'x', 'status': was})
    for was in ('open', 'in progress', 'in review', 'failed review', 'on hold', 'failed testing'):   # its fix round runs, or it is still failed: the old MRs never promote it, nor does a direct status call
        for refs, fix, moves in ((['w!1'], [], False), (['w!1', 'w!9'], ['w!9'], True), (['w!1', 'w!9'], [], True)):   # last: linked before it was set failed
            st['F1'] = was
            sets.clear()
            jsonio.update_tracking(lambda t: t['tasks']['F1'].update(done=False, mrs=refs, routedMrs=fix))
            t.promote(t.load('F1'), [])
            assert bool(sets) == moves and (moves or 'no fix MR marked' in t.out[-1]), (was, refs, t.out[-1])
            assert [('no fix MR marked' in write(was, to)) for to in ('promoted', 'inTest')] == [not moves] * 2, (was, refs)
    assert task_status.status_write('F1', 'promoted', 'the owner says so', {'id': 'F1', 'name': 'x', 'status': 'failed testing'}) == ''
    jsonio.update_task_index('F1', lambda x: x.update(envRuns=[], parent='P9'))
    jsonio.update_task_index('P9', lambda x: x.update(envRuns=[{'fail': 1, 'at': '2026-01-03T10:00:00Z'}]))
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(mrs=['w!1'], routedMrs=[]))
    assert not write('in progress', 'promoted') and 'no fix MR marked' in write('failed testing', 'promoted')   # its parent's failure holds a failed subtask only
    task_status.complete_status_write('F1', 'onHold', 'ok', {'status': 'failed testing'}, '')   # a person had set it failed
    assert 'no fix MR marked' in write('in progress', 'promoted') and 'no fix MR marked' in write('in review', 'inTest')   # and its fix round
    task_status.complete_status_write('F1', 'inTest', 'ok', {}, '')
    assert not write('in progress', 'promoted')
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(done=False, routedMrs=[]))
    st['F1'], mrs['w!3'] = 'review', 'closed'
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(mrs=['w!1', 'w!3']))
    track.run_track('run', task='F1', detail=True)
    assert sets[-1][:2] == ('F1', 'promoted') and jsonio.read_tracking()['tasks']['F1']['done']
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(kept='F1 not set to promoted: it follows its 1 open subtask(s)'))
    assert any(x.startswith('KEPT F1: F1 not set') for x in track.run_track('add', task='F1', mrs=['w!1']))   # a done record re-added: its real outcome
    mrs['x!4'] = 'merged'   # a closed MR alone in its repo is no duplicate: ATTENTION
    jsonio.update_tracking(lambda t: t['tasks'].update({'F2': {'task': 'F2', 'mrs': ['w!3', 'x!4'], 'onMerged': ['promoted'], 'done': False}}))
    st['F2'] = 'review'
    assert any('ATTENTION F2: w!3 closed' in x for x in track.run_track('run', task='F2', detail=True))
    t = track._Track({**track._FLAGS, 'detail': True}, {}, [])
    _put(t.waves, 'wf-0.json', {'agents': {'a': {'done': ['F2 J4-1', 'F2 J4-2']}}})   # an older round's: never releases a later hold
    track.run_track('add', task='F2', mrs=['w!3'], holdpromotion='deferred items: F2 J4-1, J4-2')
    o = jsonio.read_tracking()['tasks']['F2']
    assert o['holdSkip'] == ['wf-0.json']
    _put(t.waves, 'wf-0.json', {'agents': {'a': {'done': ['F2 J4-1', 'F2 J4-2']}}})   # rewritten: still skipped
    assert t.clear_stale_hold(o) == '' and t.clear_stale_hold({k: v for k, v in o.items() if k != 'holdSkip'}) == ''
    _put(t.waves, 'wf-a.json', {'agents': {'a': {'done': ['F2 J4-1']}}})
    assert t.clear_stale_hold(o) == '' and o['holdPromotion']   # J4-2 not done yet
    _put(t.waves, 'wf-b.json', {'agents': {'b': {'done': [{'id': 'f2  j4-2'}]}}})
    t.memo.clear()
    assert t.clear_stale_hold(o).startswith('RELEASED F2:') and 'holdPromotion' not in o and 'holdSkip' not in jsonio.read_tracking()['tasks']['F2']
    _put(paths.kit_path('launches'), 'self-buildy-bugfix-q1-ab.json', {'run': 'bugfix-q1'})
    _put(paths.kit_path('launches'), 'self-buildy-fix_q_2-ab.json', {'run': 'fix q/2'})   # launch.py's file name form
    assert track.run_known(t.waves, 'fix q/2') and track.run_known(t.waves, 'bugfix-q1') and not track.run_known(t.waves, 'bugfix-q') and not track.run_known(t.waves, 'F2')


def test_parent_promotes_on_its_subtasks_docs(kit_env, monkeypatch):
    """A parent without testing-doc links: promoted with its subtasks' links once every MR sits on a subtask that has them."""
    from _kit import config, jsonio, tracker
    from crafty.lib import process_gates as pg
    from bossy.lib import track
    monkeypatch.setattr(config.conf(), 'tracker_type', 'clickup')   # the promote gate runs only with a tracker (conf() is cached)
    lb = [d['label'] for d in pg.process_docs() if d['required']]
    line = lambda n: ''.join(f'**{x}:** [open](https://docs/{n}{i})\n\n' for i, x in enumerate(lb))
    own = f'**{lb[0]}:** own\n\nBody' if len(lb) > 1 else 'Body'   # its own doc line stays
    desc, sets = {'P1': own, 'S1': line('a'), 'S2': line('b'), 'S3': ''}, []
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'id': i, 'name': 'x', 'status': 'review', 'description': desc[i],
                                                                     'subtasks': [{'id': s} for s in ('S1', 'S2', 'S3')] if i == 'P1' else []})
    monkeypatch.setattr(tracker, 'set_description', lambda i, d, resolved=False: desc.__setitem__(i, d))
    monkeypatch.setattr(tracker, 'set_status', lambda i, s, back='', dep='': sets.append((i, s)) or 'ok')
    monkeypatch.setattr(pg, 'process_gate', lambda g, p: {'ok': pg.task_doc_link(p['task']) is True, 'how': 'builtin:testingDocs'})
    monkeypatch.setattr(track._Track, 'set_items', lambda self, i: None)
    jsonio.update_tracking(lambda t: t['tasks'].update({'P1': {'task': 'P1', 'mrs': ['w!1', 'w!2'], 'onMerged': ['promoted'], 'done': False},
                                                        'S1': {'task': 'S1', 'mrs': ['w!1', 'w!3']}, 'S3': {'task': 'S3', 'mrs': ['w!2']}}))
    t = track._Track({**track._FLAGS, 'detail': True}, {}, [])
    t.promote(t.load('P1'), [])
    assert not sets and 'no testing-doc link' in t.out[-1] and desc['P1'] == own   # w!2 only on S3, which has no docs
    jsonio.update_tracking(lambda t: t['tasks'].update({'S2': {'task': 'S2', 'mrs': ['w!2']}}))
    t.promote(t.load('P1'), [])
    i = len(lb) - 1
    assert sets == [('P1', 'promoted')] and desc['P1'].endswith(own) and f'[S1](https://docs/a{i}) · [S2](https://docs/b{i})' in desc['P1']


def test_a_failed_parent_follows_its_subtasks(failed_task, monkeypatch, capsys):
    """The sweep's two routes: the fixes of a failed parent are its subtasks' MRs, so its own old MR never holds it; from failed testing it stays."""
    from _kit import jsonio, tracker
    from bossy.lib import deploy_intest, track
    st, _, sets = failed_task
    view = tracker.get_task
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {**view(i), 'subtasks': [{'id': 'K1', 'status': 'promoted'}] if i == 'F1' else []})
    monkeypatch.setattr(track.host, 'invoke', lambda op, a=None, **k: {'state': 'merged', 'merged_at': '2026-01-02T10:00:00Z'} if op == 'mr.get' else [])
    jsonio.update_task_index('F1', lambda x: x.update(envRuns=[{'fail': 1, 'at': '2026-01-03T10:00:00Z'}]))
    t = track._Track({**track._FLAGS, 'detail': True}, {}, [])
    for was, moves in (('failed testing', False), ('open', True), ('in progress', True), ('in review', True)):
        st['F1'] = was
        sets.clear()
        jsonio.update_tracking(lambda t: t['tasks']['F1'].update(done=False))
        t.promote(t.load('F1'), [])
        assert bool(sets) == moves, was
    with monkeypatch.context() as mp:
        def gone(*a, **k):
            raise RuntimeError('timed out')
        mp.setattr(tracker, 'get_task', gone)
        assert track.held_back('F1', t.load('F1'), 'open')   # not read: held, the run goes on
    off, st['F1'] = tracker.status_off, 'in progress'   # a tracker with no promoted and no review status: deploy intest looks at in progress
    monkeypatch.setattr(tracker, 'status_off', lambda r, *a: r in ('promoted', 'review') or off(r, *a))
    monkeypatch.setattr(tracker, 'me', lambda: None)
    asked = []

    class Probe:
        def __init__(self, skill, args):
            asked.append(args[2])
            self.out, self.err = [], []

        def wait(self, cap):
            return True
    monkeypatch.setattr(deploy_intest, 'Child', Probe)
    deploy_intest.mark_in_test(apply=True, task=['F1'])
    assert asked and 'no fix MR marked' not in capsys.readouterr().out   # its MRs are probed, not skipped


def test_area_mr_tracks_under_every_item_task(failed_task):
    """An area MR tracks under every task its area's items name, once."""
    from _kit import jsonio, paths
    from bossy.lib import track
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(task='zz9f1a'))   # keyed F1: a short ref needs a long id
    jsonio.update_tracking(lambda t: t['tasks'].update({'zz9f1a': {**t['tasks'].pop('F1'), 'done': True}}))
    failed_task[0]['zz9f1a'] = 'in progress'   # the launch started its fix round
    for d, n, body in (('launches', 'self-buildy-r1-1.json', {'run': 'r1', 'wfDir': 'C:/wf/wf_1', 'args': {'run': 'r1', 'agents': [{'id': 'web', 'task': 'P-1', 'items': '9f1a, K14'}]}}),
                       ('waves', 'wf_1.json', {'run': 'wf_1', 'agents': {'web': {'mrs': ['https://git.example/g/w/-/merge_requests/2']}}})):
        _put(paths.kit_path(d), n, body)
    out = track._Track(dict(track._FLAGS), {}, []).share_area_mrs()
    fix = jsonio.read_tracking()['tasks']['zz9f1a']['routedMrs']
    assert out[0].startswith(f'SHARED {fix[0]} -> zz9f1a') and len(fix) == 1 and fix[0].endswith('w!2')
    assert not track._Track(dict(track._FLAGS), {}, []).share_area_mrs()   # once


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


def test_rearm_merges_only_the_reviewed_head(monkeypatch):
    """A dropped merge-when-green is armed again for the head it was set for or a rebase with the same diff
    (not where a merge needs the full tests of its head), always by sha; a new commit,
    another function, another target, an unreadable diff or an entry without a head goes back to review, as an ACT of the sweep."""
    from _kit import host
    from bossy.lib import supervise, track
    from crafty.lib import process_gates
    ch = lambda sha, line, at='@@ -1 +1 @@ f()': {'sha': sha, 'changes': [{'old_path': 'a', 'new_path': 'a', 'diff': f'{at}\n-x\n+{line}\n'}]}
    cut = {**ch('new', 'y'), 'overflow': True}
    was = {'at': 't', 'sha': 'old', 'diff': host.diff_key(ch('old', 'y'), 'old'), 'target': 'main'}
    assert was['diff'] and not host.diff_key(cut, 'new') and not host.diff_key(ch('old', 'y'), 'new') and not host.diff_key({'raw': 'error'}, 'new')
    monkeypatch.setattr(process_gates, 'merge_held', lambda p: False)
    from crafty.lib import pipes
    monkeypatch.setattr(pipes, 'mr_ci_off', lambda repo: False)   # hermetic: the org's repos[] 'web' has no MR CI
    no_target = {k: v for k, v in was.items() if k != 'target'}
    full = {**was, 'full': True}
    for entry, head, now, armed in ((full, 'old', None, True), (full, 'new', ch('new', 'y'), False), (no_target, 'old', None, False), (was, 'old', None, True), (was, 'new', ch('new', 'y', '@@ -9 +9 @@ f()'), True), (was, 'new', ch('new', 'z'), False), (was, 'new', ch('new', 'y', '@@ -1 +1 @@ g()'), False), ({**was, 'target': 'dev'}, 'old', None, False),
                                    (was, 'new', cut, False), ({'at': 't', 'sha': 'old', 'diff': ''}, 'new', ch('new', 'y'), False), ('2026-12-01 10:00', 'old', None, False)):
        merges, t = [], object.__new__(track._Track)
        t.out, t.o = [], {}
        monkeypatch.setattr(pipes, 'full_asked', lambda repo, e=entry: 'full' in e)
        monkeypatch.setattr(track.jsonio, 'read_tracking', lambda e=entry: {'automerge': {'g/web!7': e}})
        monkeypatch.setattr(track.host, 'invoke', lambda v, a, no_memo=False, head=head, now=now: {'mr.get': {'state': 'opened', 'sha': head, 'target_branch': 'main', 'head_pipeline': {'status': 'running'}},
                                                                                                 'mr.changes': now}.get(v) or merges.append(a['sha']) or {'merge_when_pipeline_succeeds': True})
        for n in ('producer_open', 'in_flight', 'pending_ask'):
            monkeypatch.setattr(t, n, lambda *a: '', raising=False)
        said = []
        monkeypatch.setattr(t, 'say', said.append, raising=False)
        t.rearm()
        assert merges == ([head] if armed else []) and ('re-armed' if armed else 'NEEDS REVIEW g/web!7') in said[-1], (entry, head)
        flags = []
        supervise.track_flag(types.SimpleNamespace(flag=lambda *a: flags.append(a[0])), said[-1])
        assert armed or flags == ['ACT']
    from crafty.lib import pipes   # no MR CI: nothing is armed again, devtools.py merge reads the local proof
    with monkeypatch.context() as mp:
        mp.setattr(pipes, 'mr_ci_off', lambda repo: True)
        merges, said, t = [], [], object.__new__(track._Track)
        t.out, t.o = [], {}
        mp.setattr(track.jsonio, 'read_tracking', lambda: {'automerge': {'g/web!7': was}})
        mp.setattr(track.host, 'invoke', lambda v, a, no_memo=False: {'state': 'opened', 'sha': 'old', 'target_branch': 'main', 'head_pipeline': {'status': 'success'}} if v == 'mr.get' else merges.append(v))
        for n in ('producer_open', 'in_flight', 'pending_ask'):
            mp.setattr(t, n, lambda *a: '', raising=False)
        mp.setattr(t, 'say', said.append, raising=False)
        t.rearm()
        assert not merges and 'no MR CI' in said[-1], said
    # a required manual job is not green yet: the pipeline's own green arms nothing
    merges, said, t = [], [], object.__new__(track._Track)
    t.out, t.o = [], {}
    monkeypatch.setattr(track.jsonio, 'read_tracking', lambda: {'automerge': {'g/web!7': was}})
    monkeypatch.setattr(track.host, 'invoke', lambda v, a, no_memo=False: {'state': 'opened', 'sha': 'old', 'target_branch': 'main', 'head_pipeline': {'status': 'success'}} if v == 'mr.get' else merges.append(v))
    for n in ('producer_open', 'in_flight', 'pending_ask'):
        monkeypatch.setattr(t, n, lambda *a: '', raising=False)
    monkeypatch.setattr(t, 'say', said.append, raising=False)
    with monkeypatch.context() as mp:
        mp.setattr(pipes, 'required_open', lambda repo, mr, type_='': [{'job': 'unit-api', 'status': 'pending'}] if (repo, mr['iid']) == ('g/web', '7') else [])
        t.rearm()
    assert not merges and said == ['HOLD g/web!7: required CI job unit-api pending: no re-arm until it is green']
    calls, t = [], object.__new__(track._Track)   # its CI could not be read: no re-arm on it, asked again next sweep
    t.out, t.o = [], {}
    monkeypatch.setattr(track.jsonio, 'read_tracking', lambda: {'automerge': {'g/web!7': was}})
    monkeypatch.setattr(track.host, 'invoke', lambda v, a, no_memo=False: calls.append(v) or {'state': 'opened', 'sha': 'old', 'target_branch': 'main', 'head_pipeline': {'id': None, 'status': 'unknown'}})
    for n in ('producer_open', 'in_flight', 'pending_ask'):
        monkeypatch.setattr(t, n, lambda *a: '', raising=False)
    said = []
    monkeypatch.setattr(t, 'say', said.append, raising=False)
    t.rearm()
    assert calls == ['mr.get'] and said[0].startswith('HOLD g/web!7: its checks could not be read')
    for why in ('', 'no check result'):   # the kit itself waits for green: nothing was re-armed or failed; only a wait it cannot judge is said
        said = []
        monkeypatch.setattr(track.host, 'invoke', lambda v, a, no_memo=False, why=why: {'state': 'opened', 'sha': 'old', 'target_branch': 'main', 'head_pipeline': {'status': 'running'},
                                                                                       **({'auto_merge': 'kit', 'auto_why': why} if v == 'mr.merge' else {})})
        monkeypatch.setattr(t, 'say', said.append, raising=False)
        t.rearm()
        assert [x.split(':')[0] for x in said] == (['HOLD g/web!7'] if why else [])
    for pipe, r, line in ((None, None, 'HOLD g/web!7: no check result on its head yet: not merged'),   # no merge call: nothing to judge by
                          ({'status': 'success'}, None, 'HOLD g/web!7: its checks are green, the host did not merge it (review required)'),
                          ({'status': 'running'}, None, 'HOLD g/web!7: no auto merge on Gitea: why'),
                          ({'status': 'success'}, {'state': 'merged'}, 'merged g/web!7: its checks are green')):
        said, calls = [], []
        monkeypatch.setattr(track.host, 'LAST_FAILED', r is None)
        monkeypatch.setattr(track.host, 'LAST_ERROR', 'review required' if pipe != {'status': 'running'} else 'no auto merge on Gitea: why')
        monkeypatch.setattr(track.host, 'invoke', lambda v, a, no_memo=False, pipe=pipe, r=r: calls.append(v) or (r if v == 'mr.merge' else {'state': 'opened', 'sha': 'old', 'target_branch': 'main', 'head_pipeline': pipe}))
        monkeypatch.setattr(t, 'say', said.append, raising=False)
        t.rearm()
        assert said == [line] and ('mr.merge' in calls) == bool(pipe)
    from _kit import stops   # a stop refuses one re-arm: said, and the next armed MR and the tasks still get their turn
    said, asked, t = [], [], object.__new__(track._Track)
    t.out, t.o = [], {}

    def host_call(v, a, no_memo=False):
        if v == 'mr.merge':
            asked.append(a['n'])
            if a['n'] == '7':
                raise stops.Stopped('STOPPED: stop-1')
        return {'state': 'opened', 'sha': 'old', 'target_branch': 'main', 'head_pipeline': {'status': 'running'}} if v == 'mr.get' else {'merge_when_pipeline_succeeds': True}
    monkeypatch.setattr(track.jsonio, 'read_tracking', lambda: {'automerge': {'g/web!7': was, 'g/web!8': was}})
    monkeypatch.setattr(track.host, 'invoke', host_call)
    for n in ('producer_open', 'in_flight', 'pending_ask'):
        monkeypatch.setattr(t, n, lambda *a: '', raising=False)
    monkeypatch.setattr(t, 'say', said.append, raising=False)
    t.rearm()
    assert asked == ['7', '8'] and said[0].startswith('HOLD g/web!7: STOPPED') and 're-armed' in said[1]
    for entry, head, now, failed, back in ((was, 'new', ch('new', 'z'), False, 'was cancelled'), (was, 'new', ch('new', 'z'), True, 'could NOT be cancelled'), (no_target, 'old', None, False, 'was cancelled'),
                                           (was, 'new', ch('new', 'y', '@@ -9 +9 @@ f()'), False, '')):   # still armed on the host after a push: taken back unless the code is the reviewed one
        calls, said, t = [], [], object.__new__(track._Track)
        t.out, t.o = [], {}
        monkeypatch.setattr(track.jsonio, 'read_tracking', lambda e=entry: {'automerge': {'g/web!7': e}})
        monkeypatch.setattr(track.host, 'LAST_FAILED', failed)
        monkeypatch.setattr(track.host, 'invoke', lambda v, a, no_memo=False, head=head, now=now: calls.append(v) or {'mr.get': {'state': 'opened', 'sha': head, 'target_branch': 'main', 'merge_when_pipeline_succeeds': True,
                                                                                                               'head_pipeline': {'status': 'running'}}, 'mr.changes': now}.get(v))
        for n in ('producer_open', 'in_flight', 'pending_ask'):
            monkeypatch.setattr(t, n, lambda *a: '', raising=False)
        monkeypatch.setattr(t, 'say', said.append, raising=False)
        t.rearm()
        assert ('mr.unauto' in calls) == bool(back) and 'mr.merge' not in calls and (not back or back in said[-1]), (entry, head, said)


@pytest.mark.parametrize('read, want', [({'automerge': {'o/r!7': {'sha': 'abc'}}}, 'SCHEDULED'), ({'automerge': {'o/r!7': {'sha': 'old'}}}, 'OPEN'), ({}, 'OPEN'), (None, 'OPEN')])
def test_wave_report_shows_a_merge_the_kit_waits_for(kit_env, monkeypatch, read, want, shipped=''):
    """wave_report: an open MR on the kit's own merge-when-green list for this head is SCHEDULED; a tracking file that cannot be read never costs the report."""
    from bossy.lib import report, supervise
    monkeypatch.setattr(report.status, 'workflow_dirs', lambda s: ['wf-1'])
    monkeypatch.setattr(report, '_journal', lambda d: [{'type': 'started', 'agentId': 'a', 'label': 'build:web'},
                                                       {'type': 'result', 'agentId': 'a', 'result': {'mrs': [{'url': 'https://github.com/o/r/pull/7', 'mergeState': shipped}]}}])
    monkeypatch.setattr(supervise, 'finished_runs', lambda: ['wf-1'])
    monkeypatch.setattr(report.host, 'invoke', lambda v, a: {'state': 'opened', 'sha': 'abc'})

    def tracking():
        if read is None:
            raise ValueError('bad json')
        return read
    monkeypatch.setattr(report.jsonio, 'read_tracking', tracking)
    assert report.wave_report('wf-1')['agents']['web']['mrs'][0]['mergeState'] == want


def test_wave_report_keeps_a_held_merge(kit_env, monkeypatch):
    test_wave_report_shows_a_merge_the_kit_waits_for(kit_env, monkeypatch, {}, 'HELD', shipped='HELD')


def test_pending_ask_finds_an_open_ask_by_task_or_mr():
    """An MR's pending ask matches by its task or its MR; answered asks are skipped."""
    from bossy.lib.track import _Track
    pa = _Track.pending_ask
    tr = {'tasks': {'T1': {'task': 'T1', 'mrs': ['grp/web!7']}}}
    recs = [{'id': 'd-1', 'status': 'answered', 'mrs': ['web!7']}, {'id': 'd-2', 'status': 'pending', 'task': 'T1'}, {'id': 'd-3', 'status': 'pending', 'mrs': ['api!9']}]
    assert pa(None, 'grp/web!7', recs, tr) == 'd-2' and pa(None, 'grp/api!9', recs, tr) == 'd-3' and pa(None, 'grp/web!8', recs, tr) == ''


def test_a_stated_producer_holds_until_merge_rewrites_it(kit_env, monkeypatch):
    """statedAfter (merge writes it from the brief) holds the re-arm like mergeAfter; a run that loaded the older record never brings a lifted pair back."""
    from _kit import jsonio
    from bossy.lib import track
    jsonio.update_tracking(lambda t: t['tasks'].update(T1={'task': 'T1', 'mrs': ['web!7'], 'statedAfter': ['web!7>svc!3']}))
    t = object.__new__(track._Track)
    t.readd = []
    now = ['opened']
    monkeypatch.setattr(t, 'mr_state', lambda r: now[0], raising=False)
    assert t.producer_open('g/web', '7') and not t.producer_open('g/web', '8')
    now[0] = 'closed'   # merge counts a closed stated producer as no wait; one a person registered still holds
    assert not t.producer_open('g/web', '7')
    jsonio.update_tracking(lambda x: x['tasks'].update(T2={'task': 'T2', 'mrs': ['web!9'], 'mergeAfter': ['web!9>svc!3']}))
    assert t.producer_open('g/web', '9')
    now[0] = 'opened'
    old = dict(jsonio.read_tracking()['tasks']['T1'])
    jsonio.update_tracking(lambda x: x['tasks']['T1'].update(statedAfter=[], mergeHeads={'g/web!7': 'abc1234'}))
    t.save(old, run=True)
    assert jsonio.read_tracking()['tasks']['T1']['mergeHeads'] == {'g/web!7': 'abc1234'}
    assert not jsonio.read_tracking()['tasks']['T1'].get('statedAfter') and not t.producer_open('g/web', '7')


def test_a_waiting_merge_keeps_its_reviewed_head(kit_env, monkeypatch):
    from types import SimpleNamespace
    from bossy.lib import track
    t, calls = object.__new__(track._Track), []
    monkeypatch.setattr(track.proc, 'run_exe', lambda exe, args, **k: calls.append(args) or SimpleNamespace(out='MERGED', err=''))
    o = {'task': 'T1', 'mergeHeads': {'grp/web!7': 'abc1234', 'grp/web!70': 'fff'}}
    assert t.merge_dep(o, 'web!7', '/co/web') == 'MERGED' and calls[0][-4:] == ['/co/web', '7', '--head', 'abc1234']
    assert 'no reviewed head' in t.merge_dep(o, 'api!7', '/co/api') and calls[1][-2:] == ['/co/api', '7']


def test_reopened_task_is_promoted_once_its_follow_up_mrs_merged(failed_task):
    """done, set back (-Back), then its follow-up MR added already merged: promoted at once, no LAG from the earlier round's clocks."""
    from _kit import jsonio
    from bossy.lib import track
    st, mrs, sets = failed_task
    st['F1'], mrs['w!2'] = 'in progress', 'merged'
    jsonio.update_tracking(lambda x: x['tasks']['F1'].update(done=True, discover=True, discoveredAt=track._stamp(),
                                                            mergedSeenAt='2000-01-01T00:00:00Z', lagAt='2000-01-01T00:00:00Z'))
    out = track.run_track('add', task='F1', mrs=['w!2'], detail=True)
    assert [s[:2] for s in sets] == [('F1', 'promoted')] and not any(x.startswith('LAG') for x in out)
    jsonio.update_tracking(lambda x: x['tasks']['F1'].update(done=True, mergedSeenAt='2000-01-01T00:00:00Z', lagAt='2000-01-01T00:00:00Z'))
    mrs['w!3'] = 'opened'
    track.run_track('route', frm='F1', to='T2', mrs=['w!3'])   # the other way a task is reopened
    rec = jsonio.read_tracking()['tasks']['F1']
    assert not rec['done'] and '2000' not in str([rec.get('mergedSeenAt'), rec.get('lagAt')])
    t = track._Track(dict(track._FLAGS), {}, [])
    stale = dict(rec, task='F1', done=True, doneAt=track._stamp(), reopenedAt='2000-01-01T00:00:00Z', lagAt='2000-01-01T00:00:00Z')
    jsonio.update_tracking(lambda x: x['tasks']['F1'].pop('lagAt', None))
    t.save(stale)   # read before the reopen, saved after it
    assert stale['done'] is False and 'lagAt' not in jsonio.read_tracking()['tasks']['F1']


@pytest.fixture
def git_host(kit_env, monkeypatch):
    """A made-up git host: web!7 of task T-7 is set to merge when green, on the kit's list and on the host; .on: still set there, .stuck: the host keeps it, .merged: heads sent."""
    import types
    from _kit import decisions, jsonio, paths
    from bossy.lib import track
    from crafty.lib import pipes, process_gates
    h = types.SimpleNamespace(on=True, stuck=False, merged=[], calls=[])

    def invoke(v, a=None, no_memo=False):
        h.calls.append(v)
        if v == 'mr.unauto' and not h.stuck:
            h.on = False
        if v == 'mr.merge':
            process_gates.assert_merge_allowed(dict(a))
            h.merged.append(a['n'])
            h.on = True
        return {'state': 'opened', 'sha': 'aaa', 'target_branch': 'main', 'source_branch': 'fix/T-7-x', 'merge_when_pipeline_succeeds': h.on, 'head_pipeline': {'status': 'running'}}
    monkeypatch.setattr(track.host, 'invoke', invoke)
    monkeypatch.setattr(track.host, 'LAST_FAILED', False)
    monkeypatch.setattr(pipes, 'mr_ci_off', lambda repo: False)
    monkeypatch.setattr(pipes, 'required_open', lambda *a: [])
    monkeypatch.setattr(process_gates, 'merge_held', lambda p: False)
    monkeypatch.setattr(process_gates, 'any_live', lambda: False)   # main deploys nothing live here
    monkeypatch.setattr(process_gates, 'mr_only', lambda: False)
    paths.kit_path('decisions', create=True)
    h.arm = lambda: jsonio.update_tracking(lambda t: t.update(tasks={'T-7': {'task': 'T-7', 'mrs': ['web!7']}}, automerge={'g/web!7': {'sha': 'aaa', 'target': 'main'}}))
    h.listed = lambda: jsonio.read_tracking().get('automerge') or {}
    h.arm()

    def sweep():
        t, said = object.__new__(track._Track), []
        t.out, t.o = [], {}
        monkeypatch.setattr(t, 'in_flight', lambda *a: '', raising=False)
        monkeypatch.setattr(t, 'say', said.append, raising=False)
        t.rearm()
        return ' | '.join(said)
    h.sweep = sweep
    return h


def _merge_word(answer, **k):
    from _kit import decisions
    from bossy.lib import decide
    decide.decide('record', **{'gate': 'merge', 'item': 'web!7', 'question': 'Merge web!7 now?', 'answer': answer, 'source': 'chat', 'no_publish': True, **k})
    return decisions.records()[-1]['id']


@pytest.mark.parametrize('on_it', [{}, {'item': 'T-7', 'question': 'Merge the MR of T-7 now?'}, {'item': 'fix/T-7-x'}, {'item': 'web', 'question': 'Merge the web MRs now?'}, {'item': 'web!6', 'mrs': ['web!6', 'web!7']}])
def test_the_owners_no_ends_a_merge_set_to_go_when_green(git_host, capsys, on_it):
    """Kit review 2026-12-30: his No changed the record only, the host merged on green and the next sweep set it again, on every branch that deploys nothing live."""
    from _kit import stops
    from bossy.lib import decide
    did = _merge_word('No, do not merge it', **on_it)
    out = capsys.readouterr().out
    assert not git_host.on and git_host.listed() == {} and 'g/web!7' in out and 'cancelled' in out, out
    git_host.arm()   # set again by a call that was under way
    assert did in git_host.sweep() and not git_host.merged and git_host.listed() == {}
    with pytest.raises(stops.Stopped, match=did):
        host_merge()
    git_host.arm()
    decide.decide('withdraw', id_=did)   # the No is taken back: nothing holds it
    assert 're-armed' in git_host.sweep() and git_host.merged == ['7']


def host_merge():
    from bossy.lib import track
    return track.host.invoke('mr.merge', {'repo': 'g/web', 'n': '7', 'sha': 'aaa', 'auto': True})


def test_a_yes_taken_back_ends_the_merge_and_a_refusing_host_is_said(git_host, capsys):
    from bossy.lib import decide, supervise
    did = _merge_word('yes')
    assert git_host.on and list(git_host.listed()) == ['g/web!7']   # a yes takes nothing back
    capsys.readouterr()
    git_host.stuck = True
    decide.decide('withdraw', id_=did)
    out = capsys.readouterr().out
    assert 'NOT' in out and 'g/web!7' in out and git_host.listed()   # kept on the list: the next sweep tries again, and never arms it
    said, flags = git_host.sweep(), []
    assert 'NOT' in said and git_host.listed() and not git_host.merged
    supervise.track_flag(types.SimpleNamespace(flag=lambda *a, **k: flags.append(a[0])), said)
    assert flags == ['ACT'], said   # an alarm, never the quiet HOLD line
    git_host.stuck = False
    assert 'cancelled' in git_host.sweep() and git_host.listed() == {} and not git_host.on and not git_host.merged


def test_a_later_yes_and_another_mrs_no_hold_nothing(git_host, capsys):
    _merge_word('No, not web!8', item='web!8', question='Merge web!8 now?')
    assert git_host.on and git_host.listed()
    no = _merge_word('No')
    assert not git_host.on
    _merge_word('yes', question='Merge web!7 now?')
    git_host.arm()
    said = git_host.sweep()
    assert 're-armed' in said and no not in said and git_host.merged == ['7']


def test_an_unreadable_record_holds_a_merge_and_cancels_none(git_host, capsys):
    """Review of N496: one half-written file counted as his no, every scheduled merge was cancelled and dropped from the list."""
    from _kit import paths
    f = os.path.join(paths.kit_path('decisions'), 'dec-broken.json')
    with open(f, 'w', encoding='utf-8') as h:
        h.write('{"id": "dec-bro')
    said = git_host.sweep()
    assert 'HOLD' in said and 'unreadable' in said and git_host.on and list(git_host.listed()) == ['g/web!7'], said
    os.remove(f)
    git_host.on = False
    assert 're-armed' in git_host.sweep() and git_host.on


@pytest.mark.parametrize('undo', ['a newer yes', 'a newer yes on its branch', 'the no withdrawn'])
def test_a_newer_word_ends_a_refused_cancel(git_host, capsys, undo):
    """Review of N496: the cancel mark a refusing host left outlived his later yes, and the next sweep cancelled what he had allowed."""
    from bossy.lib import decide
    git_host.stuck = True
    did = _merge_word('No, do not merge it')
    assert git_host.on and git_host.listed()['g/web!7']['cancel'].startswith(did)
    git_host.stuck = False
    if undo == 'the no withdrawn':
        decide.decide('withdraw', id_=did)
    else:
        _merge_word('yes', question='Merge it now, again?', **({'item': 'fix/T-7-x'} if 'branch' in undo else {}))
    said = git_host.sweep()
    assert git_host.on and git_host.listed() == {'g/web!7': {'sha': 'aaa', 'target': 'main'}}, said


def test_a_yes_taken_back_outlives_a_later_no_that_is_withdrawn(git_host, capsys):
    from bossy.lib import decide
    yes = _merge_word('yes')
    git_host.stuck = True
    decide.decide('withdraw', id_=yes)
    no = _merge_word('No, do not merge it', question='Merge web!7 after all?')
    decide.decide('withdraw', id_=no)
    git_host.stuck = False
    said = git_host.sweep()
    assert 'cancelled' in said and not git_host.on and git_host.listed() == {}, said   # no yes stands


def test_the_mark_of_an_unreadable_record_ends_once_it_reads(git_host, capsys):
    from _kit import jsonio
    mark = {'sha': 'aaa', 'target': 'main', 'cancel': 'HELD g/web!7: unreadable decision record x.json: it may be a no; its scheduled merge is NOT confirmed cancelled'}   # devtools_merge.py writes it
    jsonio.update_tracking(lambda t: t['automerge'].update({'g/web!7': mark}))
    said = git_host.sweep()
    assert git_host.on and 'cancel' not in git_host.listed()['g/web!7'], said


def test_a_host_that_raises_never_costs_the_answer(git_host, capsys, monkeypatch):
    from _kit import jsonio, paths, wake
    from bossy.lib import decide, track
    did, posts = 'dec-ask-2', []
    jsonio.write_state(os.path.join(paths.kit_path('decisions'), did + '.json'), {'id': did, 'kind': 'decision', 'status': 'pending', 'gate': 'merge', 'item': 'fix/T-7-x', 'agent': 'devy-1', 'run': 'r1',
                                                                                 'question': 'Merge fix/T-7-x now?', 'options': [{'key': 'A', 'label': 'Yes'}, {'key': 'B', 'label': 'No, do not merge it'}]}, 2)
    monkeypatch.setattr(wake, 'post', lambda *a, **k: posts.append(a[0]))

    def down(*a, **k):
        raise LookupError('made-up')
    monkeypatch.setattr(track.host, 'invoke', down)
    decide.decide('answer', id_=did, answer='B', source='askuser', no_publish=True)
    out = capsys.readouterr().out
    assert posts and 'web!7' in out and 'could not be read' in out, (posts, out)


def test_a_no_to_an_ask_ends_the_merge_too(git_host, capsys):
    """The asked route (decide answer), and an answer changed from yes to No."""
    from _kit import jsonio, paths
    from bossy.lib import decide
    did = 'dec-ask-1'
    jsonio.write_state(os.path.join(paths.kit_path('decisions'), did + '.json'), {'id': did, 'kind': 'decision', 'status': 'pending', 'gate': 'merge', 'item': 'web!7', 'mrs': ['web!7'], 'agent': 'devy-1', 'run': 'r1',
                                                                                 'question': 'Merge web!7 now?', 'options': [{'key': 'A', 'label': 'Yes'}, {'key': 'B', 'label': 'No, do not merge it'}]}, 2)
    decide.decide('answer', id_=did, answer='A', source='askuser', no_publish=True)
    assert git_host.on
    decide.decide('answer', id_=did, answer='B', source='askuser', no_publish=True)
    assert not git_host.on and git_host.listed() == {} and 'cancelled' in capsys.readouterr().out


def test_wave_report_keeps_a_finding_raised_after_the_fix(kit_env, monkeypatch):
    from bossy.lib import report, supervise
    ev, n = [], 0
    for lab, res in (('build:web', {'mrs': []}), ('review:web', {'findings': [{'severity': 'blocking', 'problem': 'first'}]}), ('migration-review:web', {'findings': [{'severity': 'blocking', 'problem': 'drop'}]}),
                     ('fix:web', {'mrs': []}), ('review:web', {'findings': [{'severity': 'blocking', 'problem': 'new'}]}), ('migration-review:web', {'findings': [{'severity': 'blocking', 'problem': 'drop'}]})):
        n += 1
        ev += [{'type': 'started', 'agentId': n, 'label': lab}, {'type': 'result', 'agentId': n, 'result': res}]
    monkeypatch.setattr(report.status, 'workflow_dirs', lambda s: ['wf-1'])
    monkeypatch.setattr(report, '_journal', lambda d: ev)
    monkeypatch.setattr(supervise, 'finished_runs', lambda: ['wf-1'])
    got = report.wave_report('wf-1')
    assert [f['problem'] for f in got['openFindings']] == ['new', 'drop'] and [f['problem'] for f in got['_addressed']] == ['first', 'drop']


def test_a_removed_mr_leaves_every_list_of_its_task(failed_task):
    from _kit import jsonio
    from bossy.lib import track
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(mrs=['w!1', 'w!2'], fixedMrs=['w!2'], mergedMrs=['w!1', 'w!2']))
    track.run_track('remove', task='F1', mrs=['w!2'], reason='wrong MR')
    rec = jsonio.read_tracking()['tasks']['F1']
    assert rec['mrs'] == ['w!1'] and rec['mergedMrs'] == ['w!1'] and not rec['fixedMrs']


@pytest.mark.parametrize('done', [False, True])
def test_a_forced_rebuild_only_adds_the_mrs_it_found(failed_task, monkeypatch, done):
    from _kit import jsonio
    from bossy.lib import track
    c = track.config.conf()
    monkeypatch.setattr(c, 'tracker_tag', '#', raising=False)
    monkeypatch.setattr(c, 'tracker_repos', ['w'], raising=False)
    monkeypatch.setattr(track, 'proj_path', lambda r: f'g/{r}')
    was = {'task': 'F1', 'mrs': ['w!1'], 'onMerged': ['inTest'], 'done': done, 'created': 'c', 'holdPromotion': 'the owner waits', 'wave': 'r1', 'removed': [{'mr': 'w!3'}]}
    jsonio.update_tracking(lambda t: t['tasks'].update({'F1': dict(was)}))
    rows = [{'iid': i, 'title': t, 'source_branch': 'x', 'state': 'opened'} for i, t in ((1, '#F1 a'), (3, '#F1 taken off'), (5, 'Revert "#F1 a"'))]
    monkeypatch.setattr(track.host, 'invoke', lambda v, a, **k: rows)
    track.run_track('rebuild', force=True)
    assert jsonio.read_tracking()['tasks']['F1'] == was
    rows.append({'iid': 4, 'title': '#F1 b', 'source_branch': 'x', 'state': 'opened'})
    track.run_track('rebuild', force=True)
    rec = jsonio.read_tracking()['tasks']['F1']
    assert rec['mrs'] == ['w!1', 'w!4'] and rec['holdPromotion'] == 'the owner waits' and rec['wave'] == 'r1' and not rec['done']


@pytest.mark.parametrize('later, moved', [(None, False), ({'iid': 3, 'title': '#F1 again', 'merged_at': '2026-12-03T10:00:00Z'}, True), ({'iid': 3, 'title': 'Revert "Revert "#F1 a""', 'merged_at': '2026-12-03T10:00:00Z'}, True)])
def test_a_revert_is_no_fix_and_holds_its_task(failed_task, monkeypatch, later, moved):
    from _kit import jsonio
    from bossy.lib import track
    st, mrs, sets = failed_task
    st['F1'] = 'in review'
    c = track.config.conf()
    monkeypatch.setattr(c, 'tracker_type', 'clickup', raising=False)
    monkeypatch.setattr(c, 'tracker_tag', '#', raising=False)
    monkeypatch.setattr(c, 'tracker_repos', ['w'], raising=False)
    monkeypatch.setattr(track, 'proj_path', lambda r: f'g/{r}')
    rows = [{'iid': 1, 'title': '#F1 a', 'merged_at': '2026-12-01T10:00:00Z'}, {'iid': 2, 'title': 'Revert "#F1 a"', 'merged_at': '2026-12-02T10:00:00Z'}] + ([later] if later else [])
    rows = [{**r, 'state': 'merged', 'source_branch': 'x'} for r in rows]
    mrs.update({f"w!{r['iid']}": 'merged' for r in rows})
    monkeypatch.setattr(track.host, 'invoke', lambda v, a, **k: rows if v == 'mr.list' else next((r for r in rows if str(r['iid']) == str(a.get('n'))), None) if v == 'mr.get' else None)
    monkeypatch.setattr(track.tracker, 'status_is', lambda s, want, scope='': s == 'in review' and 'review' in ([want] if isinstance(want, str) else want))
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(discover=True))
    out = '\n'.join(track.run_track('run', task='F1', detail=True))
    assert bool(sets) is moved, out
    assert ('its change was taken out by w!2' in out) is not moved
    assert 'w!2' not in jsonio.read_tracking()['tasks']['F1']['mrs']
    since = track.util.parse_at('2026-12-01T12:00:00Z')
    assert not track._after(['w!2'], since) and track._after(['w!3'], since) is moved
    assert track.taken_out({'reverts': ['w!9'], 'mrs': ['w!1']}) == 'w!9' and not track.taken_out({'mrs': ['w!1']})   # an unread revert holds
