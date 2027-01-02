"""task rollup (bossy/lib/task_rollup.py): find_parents skips QA [Bug] parents for delivery, a missing -From is refused, track links -Task writes only with -Apply. Usage: python -X utf8 kitlib/tests/kit_tests.py --area task-rollup. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest

from _kit import cli, jsonio, paths


def test_has_fix_never_asks_an_mr_known_merged_before_the_failing_result(failed_task, monkeypatch):
    """The sweep asks for the fix of every failed task: an MR the probes know as merged before the failing result is not asked; the newest one is asked first."""
    import json, os
    from bossy.lib import track
    jsonio.update_task_index('F1', lambda x: x.update(envRuns=[{'fail': 2, 'at': '2026-01-03T10:00:00Z'}]))
    at = {'1': '2026-01-02T10:00:00Z', '9': '2026-01-04T10:00:00Z'}
    jsonio.write_atomic(os.path.join(paths.kit_path('cache', create=True), 'deployed-rows.json'), json.dumps({f'mr|w!{n}': {'mr': {'state': 'merged', 'merged_at': v}} for n, v in at.items()}))
    asked = []
    monkeypatch.setattr(track, 'proj_path', lambda r: r)
    monkeypatch.setattr(track.host, 'invoke', lambda op, a=None, **k: asked.append(str(a['n'])) or {'state': 'merged' if str(a['n']) in at else 'opened', 'merged_at': at.get(str(a['n']))})
    assert [track.has_fix('F1', {'mrs': m}) for m in (['w!1'], ['w!1', 'w!9'], ['w!1', 'w!30'], [])] == [False, True, True, False]
    assert asked == ['9', '30']


def test_rollup_parent_discovery_and_from(kit_env, monkeypatch, tmp_path):
    """find_parents: a QA [Bug] child's parent gets no delivery rollup (the hook), only the status sweep names it; a stored
    parent tagged parentQa wins, an untagged one is read again; cap and open_only bound the hook. -From missing: refused."""
    from bossy.lib import task_rollup
    tasks = {k: {'task': k, 'done': k == 'D'} for k in ('A', 'Q', 'S', 'D', 'U')}
    st = {'A': {'parent': 'P-A', 'parentQa': ''}, 'U': {'parent': 'P-old'}}   # U: stored before the QA check
    monkeypatch.setattr(task_rollup.jsonio, 'read_tracking', lambda: {'tasks': tasks})
    monkeypatch.setattr(task_rollup.paths, 'task_file', lambda t: t)
    monkeypatch.setattr(task_rollup.jsonio, 'read_state', lambda f: st.get(f))
    monkeypatch.setattr(task_rollup.tracker, 'qa_bug', lambda t: t['name'] == '[Bug] q')
    monkeypatch.setattr(task_rollup.tracker, 'get_task', lambda t: {'name': '[Bug] q' if t in 'QU' else 's', 'parent': f'P-{t}'})
    stored = {}
    monkeypatch.setattr(task_rollup.jsonio, 'update_task_index', lambda t, fn: fn(stored.setdefault(t, {})))
    assert task_rollup.find_parents(False, cap=1, open_only=True) == {'P-A': 1}   # Q is the one read; D skipped
    assert task_rollup.find_parents(True, open_only=True) == {'P-A': 1, 'P-S': 1}
    assert stored == {'Q': {'parent': '', 'parentQa': 'P-Q'}, 'S': {'parent': 'P-S', 'parentQa': ''}, 'U': {'parent': '', 'parentQa': 'P-U'}}
    assert task_rollup.find_parents(False, with_qa=True) == {'P-A': 1, 'P-Q': 1, 'P-S': 1, 'P-D': 1, 'P-U': 1}
    (tmp_path / 'sibling.md').write_text('| ID | Area | Title |\n|---|---|---|\n| X1 | web | decoy |\n', encoding='utf-8')
    with pytest.raises(cli.Stop) as e:   # a missing -From file: refused, the sibling table never read
        task_rollup.task_rollup(task='P1', frm=str(tmp_path / 'missing.md'))
    assert e.value.code == 1 and 'not found' in str(e.value)
    wrote = []   # track links -Task: a dry run unless -Apply (dec-kit-ask-2)
    monkeypatch.setattr(task_rollup, 'update_task_mr_links', lambda t, dry_run=False: f'MRLINKS {t}: would link w!1' if dry_run else wrote.append(t) or f'MRLINKS {t}: w!1')
    assert task_rollup.task_mr_links('T1')[-1] == 'track links: dry run; -Apply writes' and not wrote
    assert task_rollup.task_mr_links('T1', apply=True) == ['MRLINKS T1: w!1'] and wrote == ['T1']


def test_the_hook_reads_the_tracked_tasks_once_per_loop(kit_env, monkeypatch):
    """Four tasks and two parents: one read of every task file per loop; a task's own track is the one read just now."""
    from bossy.lib import task_rollup as tr
    real, reads, seen = tr.jsonio.read_tracking, [], []
    for i in range(4):
        tr.jsonio.update_task_index(f'T{i}', lambda x: x.update(track={'task': 'T', 'mrs': ['web!1']}, parent='P1', parentQa='', itemsFrom='desc', **({'rollup': {}} if i < 2 else {})))
    monkeypatch.setattr(tr.jsonio, 'read_tracking', lambda strict=False: reads.append(1) or real(strict))
    monkeypatch.setattr(tr, '_mr_get', lambda ref: ({'state': 'merged'}, 'web', 1))
    monkeypatch.setattr(tr, 'items_checklist', lambda t, items: seen.append(t))
    monkeypatch.setattr(tr, 'find_parents', lambda *a, **k: {})
    monkeypatch.setattr(tr.tracker, 'get_task', lambda t: {})
    out = tr.track_rollup_hook()
    assert seen == ['T0', 'T1', 'T2', 'T3'] and len(reads) == 2, (seen, len(reads))
    assert [o.split(':')[0] for o in out[-2:]] == ['ROLLUP T0', 'ROLLUP T1']
    late = {'task': 'T0', 'track': {'task': 'T', 'mrs': []}}   # its MR taken off after the shared read
    monkeypatch.setattr(tr.jsonio, 'read_state', lambda f: late)
    assert tr.update_task_items('T0', trk={'T0': {'mrs': ['web!1']}}) is None
    late, _ = {'task': 'T0'}, seen.clear()   # untracked meanwhile
    assert tr.update_task_items('T0', trk={'T0': {'mrs': ['web!1']}}) is None and seen == []


@pytest.mark.parametrize('task, want', [('T1', ['P1']), ('86T1', ['P1']), ('P2', ['P2', 'P9']), ('T4', ['P4']), ('', ['P1', 'P2', 'P3', 'P5', 'P9'])])
def test_a_run_for_one_task_refreshes_only_its_parent(kit_env, monkeypatch, task, want):
    """N428: `track run -Task` (after each merge and finish) refreshed every parent and was cut at 180 s with its answer; the sweep's run still does all."""
    from bossy.lib import task_rollup as tr, track
    for t, p in (('T1', 'P1'), ('T3', 'P3'), ('P2', 'P9')):
        tr.jsonio.update_task_index(t, lambda x, t=t, p=p: x.update(track={'task': t, 'mrs': ['web!1'], 'done': False}, parent=p, parentQa='', **({'rollup': {}} if t == 'P2' else {})))
    tr.jsonio.update_task_index('T4', lambda x: x.update(track={'task': 'T4', 'mrs': ['web!1'], 'done': True}, parent='P4', parentQa=''))   # done before: only its own run refreshes P4
    tr.jsonio.update_task_index('P5', lambda x: x.update(rollup={}))   # a stored triage, not tracked: only the full run refreshes it
    monkeypatch.setattr(track.util, 'norm_task', lambda t: t.replace('86', ''))
    done = lambda self, i, ig: tr.jsonio.update_task_index(i, lambda x: x['track'].update(done=True)) if task else None   # promoted in this run: its parent is due
    monkeypatch.setattr(track._Track, 'run_one', done)
    for n in ('rearm', 'share_area_mrs'):
        monkeypatch.setattr(track._Track, n, lambda self: [])
    seen = []
    monkeypatch.setattr(tr, 'update_parent_rollup', lambda p, trk=None: seen.append(p))
    track.run_track('run', task=task)
    assert sorted(seen) == want


def test_rollup_triage_table_agents_and_status_sweep(kit_env, monkeypatch, tmp_path):
    """read_triage: the first .md table with ID + area columns (sev, decision, ports, title), agents from the .json files (one
    per id, the one naming a task wins; a repo alias in the note); ';' merges sources. status_sweep: a dry run unless -Apply."""
    from bossy.lib import task_rollup
    b = tmp_path / 'brief'
    b.mkdir()
    (b / 'a.md').write_text('| Name | Why |\n|---|---|\n| n | w |\n\n| ID | Owner area | Sev | Decision | Ports | Title |\n|---|---|---|---|---|---|\n'
                            '| K1 | web | high | defer | 2 | Fix \\| pipe |\n| | web | low | | | skipped |\n| K2 | api | | | | Plain |\n', encoding='utf-8')
    (b / 'run.json').write_text('{"agents": [{"id": "devy-web", "area": "web for task 86ab12", "note": "in the front repo"}, {"id": "devy-api"}]}', encoding='utf-8')
    (b / 'map.json').write_text('{"agents": [{"id": "devy-api", "task": "T9", "repo": "api"}]}', encoding='utf-8')
    monkeypatch.setattr(task_rollup.config, 'value', lambda name, default=None, kit=None: [{'name': 'shop-site', 'aliases': ['front']}] if name == 'repos' else default)
    tri = task_rollup.read_triage(str(b))
    assert tri['source'] == 'a.md' and [(r['id'], r['area'], r['sev'], r['decision'], r['title']) for r in tri['rows']] == [
        ('K1', 'web', 'high', 'defer', 'Fix | pipe (ports 2)'), ('K2', 'api', '', 'fix', 'Plain')]
    assert sorted((a['area'], a['task'], a['repo']) for a in tri['agents']) == [('devy-api', 'T9', 'api'), ('devy-web', '86ab12', 'shop-site')]
    (tmp_path / 'more.md').write_text('| ID | Agent | Summary |\n|---|---|---|\n| M1 | devy-x | Other |\n', encoding='utf-8')
    both = task_rollup.read_triage(f"{b / 'a.md'}; {tmp_path / 'more.md'}")
    assert both['source'] == 'a.md + more.md' and [r['id'] for r in both['rows']] == ['K1', 'K2', 'M1']
    from bossy.lib import track
    with monkeypatch.context() as mp:   # a list of MRs not read: no table says "not merged"
        mp.setattr(task_rollup.tracker, 'get_task', lambda i, fresh=False: {'id': i, 'name': i, 'status': 'open', 'description': '', 'subtasks': [{'id': 'T9', 'name': 'x', 'status': 'open'}] if i == 'P9' else []})
        mp.setattr(track, 'find_task_mrs', lambda t, repos=None: None)
        assert 'the MRs of T9 were not read, nothing written' in str(task_rollup.task_rollup(task='P9', frm=str(b)))
        assert task_rollup._rollup(jsonio.read_state(paths.task_file('P9')))['readAt']   # a lost read waits its normal time too
    from crafty.lib import task_items
    synced = []
    monkeypatch.setattr(task_items, 'sync_tracker_parent', lambda parent_id='', reopen=False, dry_run=False, **kw: synced.append((parent_id, dry_run)) or (f'{parent_id} -> in progress' if parent_id == 'P1' else ''))
    assert task_rollup.status_sweep(task='P1') == ['WOULD SET P1 -> in progress', 'track rollup -Status: 1 parent(s) read, 1 to change (dry run: add -Apply)']
    assert task_rollup.status_sweep(task='P2', apply=True) == ['track rollup -Status: 1 parent(s) read, 0 changed'] and synced[-1] == ('P2', False)
    with pytest.raises(cli.Stop):
        task_rollup.status_sweep()


def test_a_category_group_parent_is_never_the_feature(kit_env, monkeypatch):
    """A '[Category]' parent only groups features: the launch check reads the area task's own feature (the kit's records) instead,
    a normal parent without a delivery section is still refused, and no status or text goes to a group."""
    from _kit import tracker
    from _kit.vendors import tracker_clickup as CU
    from bossy.lib import outcomes, task_rollup
    from crafty.lib import task_items, task_status
    text = '**Items:** K1'
    T = {'G': {'name': '[category] Haulage', 'status': 'open', 'subtasks': [{'id': 'F', 'status': 'in progress'}, {'id': 'A', 'status': 'closed'}]},
         'F': {'name': 'Feature', 'status': 'in progress', 'parent': 'G', 'description': '<!-- kit:delivery -->'},
         'A': {'name': 'Area', 'status': 'in progress', 'parent': 'G', 'description': text},
         'P': {'name': 'Plain', 'status': 'open', 'subtasks': [{'id': 'B', 'status': 'open'}]},
         'B': {'name': 'Area two', 'status': 'open', 'parent': 'P', 'description': text}}
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: dict(T.get(i) or {}, id=i))
    monkeypatch.setattr(tracker, 'clear_memo', lambda *a: None)
    wrote = []
    for f in ('set_description', 'set_name', '_set_status_raw'):
        monkeypatch.setattr(tracker, f, lambda i, *a, **k: wrote.append(i))
    monkeypatch.setattr(task_items, 'task_text_gaps', lambda *a, **k: [])
    monkeypatch.setattr(task_rollup, 'update_task_items', lambda *a, **k: [])
    jsonio.update_task_index('F', lambda x: x.update(areaTasks={'core': 'A'}, rollup={'subtasks': ['A']}))
    assert task_items.feature_of('A') == 'F' and task_items.feature_of('F', 'G') == ''
    args = lambda *ids: {'agents': [{'id': f'a{i}', 'task': i} for i in ids]}
    refused = lambda *ids: [x for x in outcomes.test_launch_tasks(args(*ids))[0] if x.startswith('TASKS REFUSED')]
    assert refused('A') == []
    assert [x.split(':')[0] for x in refused('B', 'G')] == ['TASKS REFUSED B', 'TASKS REFUSED G']
    assert task_status.sync_tracker_parent(parent_id='G') is None and task_status.sync_tracker_parent('A', 'open', 'F', True) is None
    assert task_status.status_write('G', 'closed', '', tracker.get_task('G')).startswith('SKIPPED')
    from bossy.lib import sessions
    many = [f'X{i:02d}' for i in range(22)]
    T.update({i: {'name': i, 'status': 'open'} for i in many if i != 'X03'})
    monkeypatch.setattr(sessions, 'task_claims', lambda run: {'X21': 'run r2 (agent a)'})
    got = outcomes.test_launch_tasks(args(*many))[0]
    assert [x for x in got if 'X21:' in x and 'run r2' in x] and [x for x in got if x.startswith('TASKS NOT READ X20, X21:')], got   # past the first 20 too
    assert [x for x in got if x.startswith('TASKS UNKNOWN X03:')], got
    assert task_items.update_parent_items('G') is None and not task_rollup.rollup_checks('G', 's', 'a', [('K1', 't')])
    assert all('nothing written' in task_rollup.update_parent_rollup(i, force=True) for i in ('G', 'F'))
    from crafty.lib import tracker_verb
    jsonio.update_task_index('G', lambda x: x.update(spec={'items': [{'code': 'K1'}]}))
    with pytest.raises(RuntimeError, match='spec refused'):   # not 'reused': no work is tracked on a group
        tracker_verb.publish_task_spec({'parent': 'G', 'title': 'x'})
    searched = []
    monkeypatch.setattr(tracker, 'get_tasks', lambda lid, st, **k: searched.append(st) or [])
    tracker.similar_tasks('Haulage rates screen', 'L', 'G')
    assert searched
    table = '<!-- kit:meta -->\n| Kit | |\n|---|---|\n| Code | RM-API-001 |\n| Children | 9 |\n<!-- /kit:meta -->'
    T['G']['description'] = table
    monkeypatch.setattr(task_items, 'naming_on', lambda: True)
    monkeypatch.setattr(task_items, 'set_task_tags', lambda i, *a, **k: wrote.append(i))
    monkeypatch.setattr(tracker, 'tr_can', lambda c: False)
    task_items.write_task_tags('G', dict(T['G'], id='G'), {'add': ['x'], 'tags': ['x']})
    task_items.set_shape_tags('G')
    task_items.update_parent_meta('G')
    assert wrote == []
    assert task_items.shape_parent({'id': 'F', 'parent': 'G'}) == '' and task_items.shape_parent({'id': 'A', 'parent': 'G'}) == 'G'
    T['C'] = {'name': 'Loose', 'parent': 'G'}
    assert task_items.feature_of('C') == '' and task_items.feature_of('C', 'F') == 'F'
    assert [x.split(':')[0] for x in outcomes.test_launch_tasks(args('C'))[0] if x.startswith('NO FEATURE')] == ['NO FEATURE C']
    assert [x.split(':')[0] for x in outcomes.test_launch_tasks(args('C', 'GONE'))[0] if x.startswith('TASKS UNKNOWN')] == ['TASKS UNKNOWN GONE']   # one unread task is named, the others checked
    jsonio.update_task_index('C', lambda x: x.update(moves=[{'from': 'F', 'parent': 'G'}]))
    assert task_items.feature_of('C') == 'F'
    jsonio.update_task_index('C', lambda x: x.update(moves=[], spec={'parent': 'P'}))
    assert task_items.feature_of('C') == 'P'
    T['O'] = {'name': 'Own', 'parent': 'G', 'description': '<!-- kit:delivery -->'}   # a feature itself: never checked against another
    jsonio.update_task_index('O', lambda x: x.update(moves=[{'from': 'P'}]))
    assert not [x for x in outcomes.test_launch_tasks(dict(args('O'), task='P'))[0] if x.startswith(('TASKS REFUSED', 'NO FEATURE'))]
    monkeypatch.setitem(task_items._S, 'name_tags', ['x'])
    task_items.new_task_tags('F', 'G')
    assert wrote == ['F']
    wrote.clear()
    published = []
    monkeypatch.setattr(tracker_verb, 'publish_task_spec', lambda *a, **k: published.append(a))
    jsonio.update_task_index('G', lambda x: x.update(spec={'items': []}))
    task_items.task_group('G', ['A'], {})
    assert published == [] and wrote == []
    # a feature and its own area task are one wave under a group (INFO); another feature's is still FOUND
    from crafty.lib import prior
    T.update(F={'name': 'Haulage rates screen', 'parent': 'G'}, A={'name': 'Haulage rates screen - web', 'parent': 'G'},
             Z={'name': 'Haulage rates screen - api', 'parent': 'G'})
    monkeypatch.setattr(tracker, 'similar_tasks', lambda name, lid, par, rel, skip: [{'id': i, 'name': T[i]['name'], 'score': 0.9} for i in found if i not in skip])
    for found, task, rc in ((['A'], 'F', 0), (['F'], 'A', 0), (['Z'], 'F', 1)):
        assert prior.prior(task=task) == rc, (found, task)
    # ClickUp nests one level: asked under the feature, created under the group, the feature named in the text
    views = {'F': {'id': 'F', 'name': 'Feature', 'url': 'u/F', 'parent': 'G'}, 'G': {'id': 'G', 'name': '[Category] Haulage'}}
    monkeypatch.setattr(CU, '_view_json', lambda i: dict(views[i]))
    sent = []
    monkeypatch.setattr(CU, '_cli', lambda *a: sent.append(a) or '{"id": "N"}')
    monkeypatch.setattr(tracker, 'DRY', False)
    CU.create({'list': 'L', 'name': 'n', 'description': 'd', 'parent': 'F'})
    assert '**Feature:** Feature u/F\n\nd' in sent[0] and sent[0][-1] == 'G'


def test_an_edit_made_during_the_rollup_stays(kit_env, monkeypatch):
    """N438: the parent's text was read before many slow calls and written back whole: a person's edit in between was undone."""
    from bossy.lib import task_rollup as tr
    from crafty.lib import task_items
    text = {'P': 'Old words'}
    monkeypatch.setattr(tr.tracker, 'get_task', lambda i, **k: {'id': 'P', 'name': 'p', 'status': 'open', 'description': text['P'], 'subtasks': [{'id': 'A', 'name': 'A', 'url': 'u', 'status': 'open'}]}
                        if i == 'P' else {'id': 'A', 'name': 'A', 'status': 'open'})
    monkeypatch.setattr(tr.tracker, 'set_description', lambda p, d: text.update({p: d}))
    monkeypatch.setattr(tr.tracker, 'add_comment', lambda *a: None)
    monkeypatch.setattr(task_items, 'sync_tracker_parent', lambda **k: None)
    monkeypatch.setattr(task_items, 'update_parent_items', lambda *a: '')

    def slow(many):   # a person writes while the kit asks host and tracker
        text['P'] = text['P'].replace('Old words', 'New words of a person')
        return ['DELIVERY' for _ in many]
    monkeypatch.setattr(tr.markdown, 'format_doc', slow)
    assert 'description (delivery)' in tr.update_parent_rollup('P', force=True)
    assert 'New words of a person' in text['P'] and 'Old words' not in text['P'] and '<!-- kit:delivery -->' in text['P'] and 'DELIVERY' in text['P']
    text['P'], real = 'x', tr.tracker.get_task
    monkeypatch.setattr(tr.markdown, 'format_doc', lambda many: (monkeypatch.setattr(tr.tracker, 'get_task', lambda i, **k: {}), ['D2'])[1])
    assert 'description FAILED' in tr.update_parent_rollup('P', force=True) and text['P'] == 'x' and real


def test_a_parent_is_read_once_and_a_finished_one_daily(kit_env, monkeypatch):
    import datetime
    from bossy.lib import task_rollup as tr
    from crafty.lib import task_items
    memo, calls, st = {}, [], {'A': 'closed'}
    def get(i, **k):
        if i not in memo:
            calls.append(i)
            memo[i] = {'id': i, 'name': i, 'status': 'closed', 'description': '', 'subtasks': [{'id': 'A', 'name': 'A', 'url': 'u', 'status': st['A']}] if i == 'P' and st else []}
        return memo[i]
    monkeypatch.setattr(tr.tracker, 'get_task', get)
    monkeypatch.setattr(tr.tracker, 'clear_memo', lambda i='': memo.pop(i, None))
    monkeypatch.setattr(tr.tracker, 'status_is', lambda s, w, scope='': s == w)
    monkeypatch.setattr(task_items, 'sync_tracker_parent', lambda parent_id='', **k: (tr.tracker.clear_memo(parent_id), tr.tracker.get_task(parent_id), None)[2])
    monkeypatch.setattr(task_items, 'update_parent_items', lambda *a: '')
    tr.jsonio.update_task_index('P', lambda x: x.update(rollup={'parentClosed': True, 'subtasks': ['A']}))

    def look(hours):
        at = (tr.util.now() - datetime.timedelta(hours=hours)).isoformat()
        tr.jsonio.update_task_index('P', lambda x: x['rollup'].update(readAt=at))
        calls.clear()
        tr.update_parent_rollup('P')
        return calls.count('P')
    assert look(1) == 1   # not two in a row
    assert look(1) == 0 and look(25) == 1   # closed, every subtask closed: once a day
    tr.jsonio.update_task_index('A', lambda x: x.update(track={'task': 'A', 'mrs': ['web!9']}))   # a subtask changes: at once
    st['A'] = 'open'
    assert look(1) == 1 and look(1) == 1   # one is open again: each time
    st.clear()
    tr.jsonio.update_task_index('P', lambda x: x.update(rollup={}))
    tr.jsonio.update_tracking(lambda t: t['tasks'].update(P={'task': 'P', 'mrs': [], 'done': True}))
    tr.update_parent_rollup('P')
    assert look(1) == 0 and look(3) == 1   # finished with no subtasks: every 4th time


def test_live_work_is_not_called_undeployed(kit_env, monkeypatch):
    """N289: the task's own liveOn counts as deployed, a row in test or closed is never 'not deployed'; a parent written before gets no late milestone post."""
    from bossy.lib import task_rollup as tr
    st, posted, desc = {'A': 'promoted', 'B': 'promoted'}, [], {'P': ''}
    task = lambda i: {'id': 'P', 'name': 'p', 'status': 'in progress', 'description': desc['P'], 'subtasks': [{'id': k, 'name': k, 'url': 'u', 'status': v} for k, v in st.items()]} if i == 'P' else {
        'id': i, 'name': i, 'status': st[i]}
    monkeypatch.setattr(tr.tracker, 'get_task', lambda i, **k: task(i))
    monkeypatch.setattr(tr.tracker, 'status_is', lambda s, w: str(s) in (w if isinstance(w, (list, tuple)) else [w]))
    monkeypatch.setattr(tr.tracker, 'set_description', lambda p, d: desc.update({p: d}))
    monkeypatch.setattr(tr.tracker, 'add_comment', lambda p, t: posted.append(t))
    monkeypatch.setattr(tr, '_mr_get', lambda ref: ({'state': 'merged', 'merged_at': '2026-01-02T10:00:00Z'}, 'g/web', 1))
    from crafty.lib import task_items
    monkeypatch.setattr(task_items, 'sync_tracker_parent', lambda **k: None)
    monkeypatch.setattr(task_items, 'update_parent_items', lambda *a: '')
    monkeypatch.setattr(tr.markdown, 'format_doc', lambda many: [str(j['data'].get('next') or f"{j['data'].get('event')} {j['data'].get('env', '')}") for j in many])
    for t in st:
        tr.jsonio.update_task_index(t, lambda x, t=t: x.update(track={'task': t, 'mrs': [f'web!{ord(t)}']}))
    tr.update_parent_rollup('P', force=True)
    assert '2 merged, not deployed' in desc['P'] and posted == ['merged ']
    tr.jsonio.update_task_index('P', lambda x: x['rollup'].pop('liveSeen', None))   # as an older version left it
    for t in st:
        tr.jsonio.update_task_index(t, lambda x: x['track'].update(liveOn=['stage']))
    tr.update_parent_rollup('P')   # liveOn alone is a change: no force
    assert 'move to in test: 2' in desc['P'] and posted == ['merged '] and 'deployed:stage' in tr.jsonio.read_state(tr.paths.task_file('P'))['rollup']['milestones']
    for t in st:
        tr.jsonio.update_task_index(t, lambda x: x['track'].update(liveOn=['stage', 'crit']))
    tr.update_parent_rollup('P')
    assert posted == ['merged ', 'deployed crit']   # a later one is posted as ever
    for t in st:
        tr.jsonio.update_task_index(t, lambda x: x['track'].pop('liveOn'))
        st[t] = 'inTest'
    tr.update_parent_rollup('P', force=True)
    assert 'QA: 2 in test' in desc['P'], desc['P']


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
    assert track.taken_out({'reverts': ['w!9'], 'mrs': ['w!1']}) == ('w!9', False) and not track.taken_out({'mrs': ['w!1']})[0]   # an unread revert holds
    if not moved:   # one lost read is no order to build it again
        jsonio.update_tracking(lambda t: t['tasks']['F1'].update(reverts=['w!9']))
        out = '\n'.join(track.run_track('run', task='F1', detail=True))
        assert 'HOLD F1: its status was not read (w!9' in out and 'taken out by' not in out and not sets, out


@pytest.mark.parametrize('case', ['add -Discover', 'add -Mrs', 'route -Mrs', 'closed', 'removed', 'ignored', 'work of another task'])
def test_a_revert_holds_its_task_on_every_route_and_can_be_lifted(failed_task, monkeypatch, case):
    from _kit import jsonio
    from bossy.lib import track
    st, mrs, sets = failed_task
    st['F1'] = 'closed' if case == 'closed' else 'in review'
    c = track.config.conf()
    for k, v in (('tracker_type', 'clickup'), ('tracker_tag', '#'), ('tracker_repos', ['w'])):
        monkeypatch.setattr(c, k, v, raising=False)
    monkeypatch.setattr(track, 'proj_path', lambda r: f'g/{r}')
    title = 'Revert "#T9 b"' if case == 'work of another task' else 'Revert "#F1 a"'
    rows = [{'iid': i, 'title': t, 'merged_at': f'2026-12-0{i}T10:00:00Z', 'state': 'merged', 'source_branch': b} for i, t, b in ((1, '#F1 a', 'x'), (2, title, 'feat/#F1'))]
    mrs.update({'w!1': 'merged', 'w!2': 'merged'})
    monkeypatch.setattr(track.host, 'invoke', lambda v, a, **k: rows if v == 'mr.list' else next((r for r in rows if str(r['iid']) == str(a.get('n'))), None) if v == 'mr.get' else None)
    monkeypatch.setattr(track.tracker, 'status_is', lambda s, want, scope='': {'in review': 'review', 'closed': 'closed'}.get(s) in ([want] if isinstance(want, str) else want))
    rec = lambda: jsonio.read_tracking()['tasks']['F1']
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(mrs=['w!1']))
    if case in ('add -Discover', 'work of another task'):
        out = track.run_track('add', task='F1', discover=True)
    elif case == 'add -Mrs':
        out = track.run_track('add', task='F1', mrs=['w!2'])
    elif case == 'route -Mrs':
        track.run_track('add', task='T9', mrs=['w!1'])
        sets.clear()   # its own status
        monkeypatch.setattr(track, 'route_target_live', lambda *a: True)
        out = track.run_track('route', **{'from': 'F1', 'to': 'T9', 'mrs': ['w!2']})
    else:
        jsonio.update_tracking(lambda t: t['tasks']['F1'].update(discover=True, reverts=['w!2'], reopenedAt='x'))
        if case == 'removed':
            assert any('its change was taken out by w!2' in x and 'track remove -Task F1 -Mrs w!2' in x for x in track.run_track('run', task='F1', detail=True))
            track.run_track('remove', task='F1', mrs=['w!2'], reason='on purpose')
            assert not rec().get('reverts')
        elif case == 'ignored':
            track.run_track('ignore', mrs=['w!2'], reason='on purpose')
        out = track.run_track('run', task='F1', detail=True)
    held = case.startswith(('add', 'route'))
    if case == 'work of another task':
        assert rec()['mrs'] == ['w!1', 'w!2'] and not rec().get('reverts')
    elif held:
        assert rec()['reverts'] == ['w!2'] and 'w!2' not in rec()['mrs'] + (rec().get('routedMrs') or [])
    assert not (held and sets), (out, sets)
    assert any('taken out by' in x for x in out) is (held and not case.startswith('route')), out   # a routed task waits for its fix first


@pytest.mark.parametrize('second, held', [('lost', True), ('no title', False)])
def test_the_title_of_a_merged_mr_is_read_once(failed_task, monkeypatch, second, held):
    """N660: its second answer can be lost; a host that answers without a title was still read."""
    from _kit import jsonio
    from bossy.lib import track
    st, mrs, sets = failed_task
    st['F1'], asked = 'in review', []
    monkeypatch.setattr(track.config.conf(), 'tracker_tag', '#', raising=False)
    monkeypatch.setattr(track, 'proj_path', lambda r: f'g/{r}')
    monkeypatch.setattr(track.tracker, 'status_is', lambda s, want, scope='': {'in review': 'review'}.get(s) in ([want] if isinstance(want, str) else want))

    def invoke(v, a, **k):
        if v != 'mr.get':
            return None
        row = {'iid': int(a['n']), 'state': 'merged', 'merged_at': f"2026-12-0{a['n']}T10:00:00Z"}
        if second == 'no title':
            return row
        asked.append(a['n'])
        return {**row, 'title': 'Revert "#F1 a"' if a['n'] == '2' else '#F1 a'} if asked.count(a['n']) == 1 else None
    monkeypatch.setattr(track.host, 'invoke', invoke)
    mrs.update({'w!1': 'merged', 'w!2': 'merged'})
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(mrs=['w!1', 'w!2']))
    out = track.run_track('run', task='F1', detail=True)
    assert bool(sets) is not held and any(x.startswith('HOLD F1') for x in out) is held, (out, sets)


@pytest.mark.parametrize('case', ['another repo', 'its repo', 'noted as a normal MR', 'noted while a run went on', 'its title is not read', 'its title is lost after its state'])
def test_a_reverted_change_is_not_released_by_the_way(failed_task, monkeypatch, case):
    from _kit import jsonio
    from bossy.lib import track
    st, mrs, sets = failed_task
    st['F1'] = 'in review'
    monkeypatch.setattr(track.config.conf(), 'tracker_tag', '#', raising=False)
    monkeypatch.setattr(track, 'proj_path', lambda r: f'g/{r}')
    monkeypatch.setattr(track.tracker, 'status_is', lambda s, want, scope='': {'in review': 'review'}.get(s) in ([want] if isinstance(want, str) else want))
    rows = {('g/w', 1): '#F1 a', ('g/w', 2): 'Revert "#F1 a"', ('g/w', 3): '#F1 a again', ('g/api', 5): '#F1 api part'}
    monkeypatch.setattr(track.host, 'invoke', lambda v, a, **k: {'title': rows[k2], 'merged_at': f'2026-12-0{k2[1]}T10:00:00Z', 'state': 'merged'} if v == 'mr.get' and (k2 := (a['repo'], int(a['n']))) in rows else None)
    mrs.update({r: 'merged' for r in ('w!1', 'w!2', 'w!3', 'api!5')})
    rec = {'another repo': {'mrs': ['w!1', 'api!5'], 'reverts': ['w!2']}, 'its repo': {'mrs': ['w!1', 'w!3'], 'reverts': ['w!2']}, 'noted as a normal MR': {'mrs': ['w!1', 'w!2']}, 'its title is not read': {'mrs': ['w!1', 'w!4'], 'mergedMrs': ['w!1', 'w!4']}, 'its title is lost after its state': {'mrs': ['w!1', 'w!4']}}.get(case, {'mrs': ['w!1']})
    mrs['w!4'] = 'merged'
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(rec))
    if case == 'noted while a run went on':
        seen, keep = [], track._Track.save
        monkeypatch.setattr(track._Track, 'save', lambda self, o, **k: seen.append(self) or keep(self, o, **k))
        old = jsonio.read_tracking()['tasks']['F1']
        track.run_track('add', task='F1', mrs=['w!2'])
        keep(seen[-1], old, run=True)
        assert jsonio.read_tracking()['tasks']['F1']['reverts'] == ['w!2']
    out = track.run_track('run', task='F1', detail=True)
    held = case != 'its repo'
    assert any(('w!4 could not be read' if 'title' in case else 'taken out by w!2') in x for x in out) is held and bool(sets) is not held, (out, sets)


@pytest.mark.real
def test_a_conflict_is_proven_in_the_clone(kit_env, monkeypatch, tmp_path):
    """N42: the host keeps an old conflict answer until a merge asks again: a false alarm, and a waiting MR skipped without a word."""
    import subprocess
    from bossy.lib import track
    from _kit import config, host
    d, far = str(tmp_path / 'web'), str(tmp_path / 'web.git')
    git = lambda *a: subprocess.run(['git', '-C', d, '-c', 'user.name=t', '-c', 'user.email=t@t', *a], check=True, capture_output=True, text=True).stdout.strip()   # noqa: E731
    subprocess.run(['git', 'init', '-q', '--bare', far], check=True)
    subprocess.run(['git', 'init', '-q', '-b', 'main', d], check=True)

    def put(branch, name, text):
        git('checkout', '-q', '-B', branch, *(['base'] if branch != 'main' else []))
        (tmp_path / 'web' / name).write_text(text)
        git('add', name)
        git('commit', '-q', '-m', name)
        git('push', '-q', '-f', 'origin', branch)
        return git('rev-parse', 'HEAD')
    git('remote', 'add', 'origin', far)
    put('main', 'f.txt', 'a')
    git('branch', 'base')
    clean, bad = put('ok', 'g.txt', 'x'), put('bad', 'f.txt', 'mine')
    git('checkout', '-q', 'main')
    put('main', 'f.txt', 'theirs')
    monkeypatch.setattr(config, 'repo_row', lambda k, *a: {'name': 'web', 'checkout': d} if k == 'web' else None)
    mr = lambda sha, br, **k: {'state': 'opened', 'sha': sha, 'source_branch': br, 'target_branch': 'main', 'has_conflicts': True, **k}   # noqa: E731
    assert [track.conflicts(h, p) for h, p in ((mr(clean, 'ok'), 'g/web'), (mr(bad, 'bad'), 'g/web'), (mr(clean, 'gone'), 'g/web'), (mr(clean, 'ok'), 'g/api'),
                                               (mr(bad, 'bad', has_conflicts=False), 'g/web'))] == [False, True, True, True, False]
    monkeypatch.setattr(track, 'proj_path', lambda r: f'g/{r}')
    now = {}
    monkeypatch.setattr(host, 'invoke', lambda v, a=None, **k: now.get(str(a.get('n'))) if v == 'mr.get' else None)
    now.update({'1': mr(clean, 'ok', created_at='2026-12-02T10:00:00+02:00'), '2': mr(bad, 'bad', created_at='2026-12-01T10:00:00Z')})
    asked, real = [], track.util.git
    monkeypatch.setattr(track.util, 'git', lambda *a, **k: asked.append(a[0]) or real(*a, **k))
    track._PROVEN.clear()
    assert [track._Track._mr_state(f'web!{n}') for n in '1212'] == ['opened', 'opened (conflict)'] * 2
    assert asked == ['fetch', 'merge-tree'] * 2   # one proof a run for the automerge list and the task's own line
    from _kit.vendors import host_azure, host_bitbucket
    assert host_azure.az_mr({'pullRequestId': 9, 'creationDate': 'c'})['created_at'] == host_bitbucket.bb_mr({'id': 1, 'created_on': 'c'})['created_at'] == 'c'   # N474: no opening time, no hours
    assert track.opened_at(['web!1', 'web!2']) == '2026-12-01T10:00:00Z' and track.opened_at(['web!1']) == '2026-12-02T08:00:00Z' and track.opened_at(['web!1', 'web!3']) is track.opened_at([]) is None


@pytest.mark.parametrize('status, rings', [('closed', False), ('in progress', True), ('', False)])
def test_a_route_to_a_gone_run_rings_for_an_open_task_only(failed_task, monkeypatch, status, rings):
    """N669: a closed task (or one whose status was not read) never gets the alert and is never moved; a new or a re-added MR clears it."""
    from _kit import jsonio
    from bossy.lib import track
    st, mrs, sets = failed_task
    st['F1'] = status
    monkeypatch.setattr(track.config.conf(), 'tracker_type', 'clickup', raising=False)
    monkeypatch.setattr(track, 'mr_head', lambda r: {'title': '#F1 a'})
    rec = lambda: jsonio.read_tracking()['tasks']['F1']
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(routes=[{'to': 'gone-run', 'kind': 'run', 'at': '2026-12-02T10:00:00Z'}]))
    run = lambda: '\n'.join(track.run_track('run', task='F1', detail=True))
    assert ('DANGLING F1' in (out := run())) is rings, out
    assert not sets and bool(rec().get('done')) is (status == 'closed')
    if status == 'closed':   # a late MR re-opens the record, never the task
        mrs['w!2'] = 'merged'
        track.run_track('add', task='F1', mrs=['w!2'])
        assert 'DANGLING' not in run() and not sets and rec()['done']
        jsonio.update_tracking(lambda t: t['tasks']['F1'].update(done=False, routedMrs=[], routes=[{'to': 'gone-run', 'kind': 'run'}, {'to': 'F2', 'kind': 'task'}]))
        assert 'HOLD F1: routed to' in (out := run()) and 'DANGLING' not in out and not sets   # one route still lives
        jsonio.update_tracking(lambda t: t['tasks']['F1'].update(done=False, routedMrs=[], routes=[None, {'to': 'gone-run', 'kind': 'run'}]))
        assert 'HOLD' not in run() and rec()['done'] and not sets
        jsonio.update_tracking(lambda t: t['tasks']['F1'].update(done=False, mrs=[], routedMrs=[], routes=[{'to': 'gone-run', 'kind': 'run'}]))
        assert 'no MR of its own' in run() and rec()['done'] and not sets
        jsonio.update_tracking(lambda t: t['tasks']['F1'].update(done=False, mrs=['w!1']))
        monkeypatch.setattr(track.tracker, 'get_task', lambda i, fresh=False: {'id': i, 'name': 'x', 'status': 'failed testing' if fresh else 'closed'})
        assert 'DANGLING F1' in run() and not rec().get('done')   # a kept Closed view, re-opened by hand since
        monkeypatch.setattr(track.tracker, 'get_task', lambda i, fresh=False: {} if fresh else {'id': i, 'name': 'x', 'status': 'closed'})
        assert 'its status was not read' in run() and not rec().get('done')   # the fresh read failed: the kept view ends nothing
    if rings:   # its MR was tracked before: the add names the command that clears it
        jsonio.update_tracking(lambda t: t['tasks']['F1'].update(fixedMrs=['w!1']))   # used once
        assert 'track remove -Task F1 -Mrs w!1' in '\n'.join(track.run_track('add', task='F1', mrs=['w!1'])) and 'DANGLING' in run()
        track.run_track('remove', task='F1', mrs=['w!1'])
        track.run_track('add', task='F1', mrs=['w!1'])
        assert 'w!1' in (rec().get('routedMrs') or []) or rec()['done']
        assert 'DANGLING' not in run()


def test_a_deleted_task_with_a_gone_route_is_dropped(failed_task, monkeypatch):
    from bossy.lib import track
    def get(i, fresh=False):
        raise RuntimeError('gone')
    monkeypatch.setattr(track.tracker, 'get_task', get)
    monkeypatch.setattr(track.tracker, 'task_gone', lambda e: True)
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(routes=[{'to': 'gone-run', 'kind': 'run'}]))
    out = '\n'.join(track.run_track('run', task='F1', detail=True))
    assert 'DROPPED F1' in out and 'DANGLING' not in out, out


@pytest.mark.parametrize('status', ['failed testing', 'in progress', ''])
def test_a_re_added_mr_is_the_fix_only_after_a_remove(failed_task, monkeypatch, status):
    """It may be the MR that failed, whatever the status says now: the add says so and names the way."""
    from bossy.lib import track
    failed_task[0]['F1'] = status
    monkeypatch.setattr(track.config.conf(), 'tracker_type', 'clickup', raising=False)
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(routes=[{'to': 'gone-run', 'kind': 'run'}]))
    fixes = lambda: jsonio.read_tracking()['tasks']['F1'].get('routedMrs') or []
    failed_task[1]['w!2'] = 'opened'
    out = '\n'.join(track.run_track('add', task='F1', mrs=['w!1']))
    assert 'NOTE: w!1 was on F1 already' in out and not fixes() and not failed_task[2], out
    track.run_track('remove', task='F1', mrs=['w!1'])
    out = '\n'.join(track.run_track('add', task='F1', mrs=['w!1']))
    assert 'NOTE: w!1 was on' not in out and fixes() == ['w!1'], out
    for had in ([], ['w!3']):   # a new fix MR in the same add, or one known before: nothing to clear
        jsonio.update_tracking(lambda t: t['tasks']['F1'].update(done=False, mrs=['w!1', *had], routedMrs=had))
        assert 'NOTE: w!1 was on' not in '\n'.join(track.run_track('add', task='F1', mrs=['w!1'] + ['w!2'] * (not had)))


@pytest.mark.parametrize('status', ['in test', 'promoted'])
def test_a_done_record_takes_no_fix_mark(failed_task, monkeypatch, status):
    """Its MR given again after it moved the task: a mark would count as the fix of the next failure (deploy intest)."""
    from bossy.lib import track
    failed_task[0]['F1'] = status
    monkeypatch.setattr(track.config.conf(), 'tracker_type', 'clickup', raising=False)
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(done=True, fixedMrs=['w!1'], routes=[{'to': 'gone-run', 'kind': 'run'}]))
    out = '\n'.join(track.run_track('add', task='F1', mrs=['w!1']))
    o = jsonio.read_tracking()['tasks']['F1']
    assert not o.get('routedMrs') and not track.has_fix('F1', o) and 'NOTE: w!1 was on' not in out, out


def test_a_linked_fix_counts_like_a_routed_one(failed_task, monkeypatch):
    from _kit import jsonio
    from bossy.lib import deploy_intest, track
    st, mrs, sets = failed_task
    monkeypatch.setattr(track, 'proj_path', lambda r: f'g/{r}')
    jsonio.update_task_index('F1', lambda x: x.update({'envRuns': [{'fail': 1, 'tested': '2026-12-02T10:00:00Z'}]}))
    for day, fixed in ((1, False), (3, True)):   # merged before, then after the failure
        monkeypatch.setattr(track.host, 'invoke', lambda v, a=None, day=day, **k: {'iid': 1, 'state': 'merged', 'title': '#F1 a', 'merged_at': f'2026-12-0{day}T10:00:00Z'} if v == 'mr.get' else None)
        jsonio.update_tracking(lambda t: t['tasks']['F1'].update(lagLine='LAG F1: x', routes=[{'to': 'run-x'}]))
        o = jsonio.read_tracking()['tasks']['F1']
        assert ('no fix MR yet' in deploy_intest.track_blocker('F1', {'tasks': {'F1': o}}, 'failed testing')) is not fixed
        t = track._Track({**track._FLAGS, 'task': 'F1'}, {}, [])
        assert t.lag_live(o) is fixed


def test_a_search_by_a_short_id_takes_no_other_task(monkeypatch):
    from bossy.lib import track
    monkeypatch.setattr(track, 'proj_path', lambda r: f'g/{r}')
    monkeypatch.setattr(track.config.conf(), 'tracker_tag', '', raising=False)
    found = [{'iid': 1, 'title': 'PROJ-1 a', 'state': 'merged'}, {'iid': 2, 'title': 'PROJ-12 b', 'state': 'merged'}]
    monkeypatch.setattr(track.host, 'invoke', lambda v, a, **k: found if 'search' in a else [])
    assert track.find_task_mrs('PROJ-1', ['w']) == ['w!1']


@pytest.mark.parametrize('read', [True, False])
def test_unread_comments_are_not_taken_for_none(failed_task, monkeypatch, read):
    from crafty.lib import process_gates
    from _kit import tracker
    from bossy.lib import track
    st, mrs, sets = failed_task
    st['F1'], posted = 'for review', []

    def comments(i):
        if not read:
            raise RuntimeError('timed out')
        return []
    monkeypatch.setattr(track, 'mr_head', lambda ref: {'title': 'x'})
    monkeypatch.setattr(process_gates, 'task_doc_link', lambda t: False)
    monkeypatch.setattr(tracker, 'get_comments', comments)
    monkeypatch.setattr(tracker, 'add_comment', lambda *a: posted.append(a))
    monkeypatch.setattr(track._Track, 'live_steps', staticmethod(lambda o: ['open the card']))
    out = track.run_track('run', task='F1', detail=True)
    assert bool(posted) is read and sum('comments could not be read' in x for x in out) == (not read), out


def test_a_released_task_whose_change_is_reverted_is_said(kit_env, monkeypatch):
    """N662: a done task stayed done when a merged Revert MR took its change out, and no line said so."""
    from _kit import jsonio, tracker
    from bossy.lib import track
    c = track.config.conf()
    monkeypatch.setattr(c, 'tracker_tag', '#', raising=False)
    monkeypatch.setattr(c, 'tracker_repos', ['w'], raising=False)
    monkeypatch.setattr(track, 'proj_path', lambda r: f'g/{r}')
    monkeypatch.setattr(tracker, 'status_is', lambda *a, **k: False)
    jsonio.update_tracking(lambda t: t['tasks'].update({'F1': {'task': 'F1', 'mrs': ['w!1'], 'done': True, 'doneAt': 'x', 'created': 'c'}}))
    rows = [{'iid': 5, 'title': 'Revert "#F1 a"', 'source_branch': 'x', 'state': 'merged'}]
    mr = lambda at: {'state': 'merged', 'merged_at': at}
    monkeypatch.setattr(track.host, 'invoke', lambda v, a, **k: rows if v == 'mr.list' else mr('2026-02-01T00:00:00Z' if str(a['n']) == '5' else '2026-01-01T00:00:00Z'))
    t = track._Track({**track._FLAGS}, {}, [])
    monkeypatch.setattr(t, 'task_status', lambda tk: 'promoted')
    t.released_taken_out([])
    assert any('F1' in x and 'w!5' in x for x in t.out) and jsonio.read_tracking()['tasks']['F1']['done']
    t.out.clear()
    t.released_taken_out(['w!5'])
    assert not t.out
    rows.append({'iid': 6, 'title': '#F1 again', 'source_branch': 'x', 'state': 'merged'})   # merged after the revert: back in
    mrs_at = {'5': '2026-02-01T00:00:00Z', '6': '2026-03-01T00:00:00Z'}
    monkeypatch.setattr(track.host, 'invoke', lambda v, a, **k: rows if v == 'mr.list' else mr(mrs_at.get(str(a['n']), '2026-01-01T00:00:00Z')))
    t.released_taken_out([])
    assert not t.out
