"""_kit.tracker + tracker vendors (_kit "tracker"; tracker vendors): pure helpers, the local store flow, and the
request each REST vendor builds (net.http recorded, no network); the tracker outbox on any adapter.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area tracker. Exit codes: pytest's (0 pass, 1 a test failed)."""
import contextlib
import importlib
import json
import os.path as osp
import re

import pytest

from _kit import adapters, net
from _kit import tracker as T
from helpers import kitfn


@pytest.fixture
def tr(kit_env, monkeypatch):
    """A fresh tracker module state of the given type; net.http recorded: tr('jira', answer) -> calls list."""
    calls = []

    def setup(type_, answer=None, dry=False):
        T._MEMO.clear()
        T._ST.update(owner=None, me=None, statuses=None, init=False)
        monkeypatch.setattr(T, 'DRY', False)
        T.init(type_, dry_run=dry)
        for m in ('tracker_jira', 'tracker_azure', 'tracker_linear', 'tracker_youtrack', 'tracker_clickup'):
            importlib.import_module(f'_kit.vendors.{m}')

        def http(method, uri, body=None, headers=None):
            calls.append((method, uri, body, dict(headers or {})))
            return answer(method, uri, body) if answer else None
        monkeypatch.setattr(net, 'http', http)
        from _kit.vendors import tracker_rest
        monkeypatch.setattr(tracker_rest, '_raw', lambda method, uri, body, hd, file, ctype, timeout: http(method, uri, body, dict(hd, **{'Content-Type': ctype})))
        return calls
    yield setup
    T._ST.update(statuses=None, init=False)


@pytest.fixture
def held_parent(tr, monkeypatch):
    """Parent HP (promoted, held on its done record) and its subtask k0; -> (HP's view, the recorded status writes)."""
    from _kit import jsonio
    tr('none')
    T._ST['statuses'] = {'promoted': ['promoted'], 'inTest': ['in test'], 'closed': ['closed'], 'onHold': ['blocked']}
    views = {'HP': {'id': 'HP', 'name': 'p', 'status': 'promoted', 'subtasks': [{'id': 'k0', 'status': 'in test'}]},
             'k0': {'id': 'k0', 'name': 'k', 'status': 'promoted', 'parent': 'HP', 'subtasks': []}}
    wrote = []
    monkeypatch.setattr(T, 'get_task', lambda i, fresh=False: views[i])
    monkeypatch.setattr(T, '_set_status_raw', lambda i, s, scope='': wrote.append((i, s)) or 'ok')
    jsonio.update_tracking(lambda t: t['tasks'].update({'HP': {'task': 'HP', 'mrs': ['w!1'], 'done': True, 'holdPromotion': 'deferred items: x'},
                                                      'k0': {'task': 'k0', 'mrs': ['w!2'], 'done': True, 'holdPromotion': 'y'}}))   # no subtasks: no parent hold
    return views['HP'], wrote


def test_held_parent_reopened_by_qa_moves_after_its_release(held_parent):
    """A subtask's move lifts the QA reopen (backAt) of a held parent too: once the hold is released the rollup moves it."""
    from _kit import jsonio
    from crafty.lib import task_status as ts
    _, wrote = held_parent
    jsonio.update_task_index('HP', lambda x: x.__setitem__('backAt', '2026-01-01T00:00:00Z'))
    T.set_status('k0', 'inTest', '', 'deploy-intest')
    assert wrote == [('k0', 'inTest')]
    jsonio.update_tracking(lambda t: t['tasks']['HP'].pop('holdPromotion'))
    ts.sync_tracker_parent(parent_id='HP')
    assert wrote[1:] == [('HP', 'inTest')]


@pytest.mark.parametrize('kids', [['in test'], ['closed'], ['in test', 'blocked']], ids=['all-in-test', 'all-closed', 'one-on-hold'])
def test_held_parent_stays_out_of_in_test(held_parent, capsys, kids):
    """A hold on a parent's own record (done too) stops the rollup and deploy intest's direct write, whatever its subtasks say; never its subtask."""
    from _kit import jsonio
    from crafty.lib import task_status as ts
    view, wrote = held_parent
    view['subtasks'] = [{'id': f'k{n}', 'status': k} for n, k in enumerate(kids)]
    said = T.set_status('HP', 'inTest', '', 'deploy-intest')
    assert wrote == []
    assert said == 'SKIPPED: HP not set to inTest: promotion held: deferred items: x'
    if kids == ['in test']:
        T.set_status('k0', 'inTest', '', 'deploy-intest')   # its subtask moves, the rollup after it keeps the parent
        assert wrote == [('k0', 'inTest')]
        assert "parent HP kept 'promoted': not set to inTest: promotion held: deferred items: x" in capsys.readouterr().out
        jsonio.update_tracking(lambda t: t['tasks']['HP'].pop('holdPromotion'))
        assert ts.sync_tracker_parent(parent_id='HP') and wrote[1:] == [('HP', 'inTest')]


def test_a_replayed_status_moves_or_queues_the_parent(held_parent, monkeypatch):
    """A queued rollup of a failed parent follows its subtasks' fixes, never from failed testing; a replayed subtask whose parent
    write fails on the network queues the parent, no wait on the outbox lock."""
    from _kit import jsonio, paths
    view, wrote = held_parent
    T._ST['statuses'].update(inProgress=['in progress'], failedTesting=['failed testing'])
    view['subtasks'] = [{'id': 'k0', 'status': 'promoted'}, {'id': 'k1', 'status': 'promoted'}]
    jsonio.update_tracking(lambda t: t['tasks']['HP'].pop('holdPromotion'))
    jsonio.update_task_index('HP', lambda x: x.update(envRuns=[{'fail': 1, 'at': '2026-01-03T10:00:00Z'}]))
    for was, moved in (('failed testing', []), ('in progress', [('HP', 'promoted')])):
        view['status'] = was
        T._outbox_add('status', 'HP', 'promoted', 'timed out')
        T.flush_outbox()
        assert wrote == moved, was

    def raw(i, s, scope=''):
        if i == 'HP':
            raise RuntimeError('timed out')
        return 'ok'
    monkeypatch.setattr(T, '_set_status_raw', raw)
    monkeypatch.setattr(T, 'get_task', lambda i, fresh=False: view if i == 'HP' else {'id': i, 'name': 'k', 'status': 'in progress', 'parent': 'HP', 'subtasks': []})
    T._outbox_add('status', 'k0', 'promoted', 'timed out')
    assert [x.split()[:3] for x in T.flush_outbox()] == [['SENT', 'status', 'k0']]
    assert [json.loads(x)['id'] for x in jsonio.read_text(paths.kit_path('outbox')).splitlines()] == ['HP'] and not T._REPLAY


def test_a_parent_failed_by_hand_waits_for_a_fix_or_a_word(held_parent, monkeypatch):
    """No route lifts it through its subtasks: their moves, the rollup, a direct or a replayed status. A fix merged since does, or -Back, sent late too."""
    from _kit import host, jsonio, paths
    from crafty.lib import task_items, task_status as ts
    view, wrote = held_parent
    kid = {'id': 'k0', 'name': 'k', 'status': 'promoted', 'parent': 'HP', 'subtasks': []}
    T._ST['statuses'].update(open=['to do'], inProgress=['in progress'], review=['in review'], failedTesting=['failed testing'])
    monkeypatch.setattr(T, 'get_task', lambda i, fresh=False: view if i == 'HP' else kid)
    merged, net = {'at': '2026-01-02T10:00:00Z'}, []

    def raw(i, s, scope=''):
        if i == 'HP' and net:
            raise RuntimeError(net.pop())
        wrote.append((i, s))
        return 'ok'
    monkeypatch.setattr(T, '_set_status_raw', raw)
    monkeypatch.setattr(host, 'invoke', lambda op, a=None, **k: {'state': 'merged', 'merged_at': merged['at']} if op == 'mr.get' else [])
    jsonio.update_tracking(lambda t: t['tasks']['HP'].pop('holdPromotion'))
    moves = lambda: [s for i, s in wrote if i == 'HP']

    def fail(kids='promoted', by='kit', cur='in test'):
        wrote.clear()
        view.update(status=cur if by == 'kit' else 'failed testing', subtasks=[{'id': 'k0', 'status': kids}, {'id': 'k1', 'status': 'in test'}])
        jsonio.update_task_index('HP', lambda x: x.pop('backAt', None))
        if by == 'kit':
            T.set_status('HP', 'failedTesting', 'seen by hand')
            view['status'] = 'failed testing'
            wrote.clear()

    def replayed():
        T._outbox_add('status', 'HP', 'promoted', 'timed out')
        T.flush_outbox()
    routes = {'subtask': lambda: T.set_status('k0', 'inTest', '', 'deploy-intest'), 'rollup': lambda: ts.sync_tracker_parent(parent_id='HP'), 'replay': replayed,
              **{s: lambda s=s: T.set_status('HP', s) for s in ('inProgress', 'review', 'promoted')}}
    for by in ('kit', 'tracker'):
        for kids in ('promoted', 'in review', 'to do'):   # to do: open is no way round
            for name, go in routes.items():
                fail(kids, by)
                go()
                assert moves() == [], (by, kids, name)
    for by, kids, to in (('kit', 'promoted', 'promoted'), ('tracker', 'promoted', 'promoted'), ('kit', 'in review', 'review')):
        fail(kids, by)
        T.set_status('HP', 'promoted', 'works as asked')
        assert moves() == [to], by
        fail(kids, by)
        net.append('timed out')
        T.set_status('HP', 'promoted', 'works as asked')
        assert moves() == []
        T.flush_outbox()
        assert moves() == [to], by
    fail('in review')
    net.append('timed out')
    T.set_status('HP', 'promoted', 'works as asked')
    view['subtasks'][0]['status'] = 'promoted'   # moved before the replay
    T.flush_outbox()
    assert moves() == ['promoted']
    for kids, to in (('promoted', []), ('in test', []), ('in review', ['review'])):   # his word lifts it to the role it names only
        fail(kids)
        T.set_status('HP', 'review', 'new code round')
        assert moves() == to, kids
    jsonio.update_task_index('HP', lambda x: x.update(envRuns=[{'fail': 1, 'at': '2026-01-01T10:00:00Z'}]))   # an MR between that result and today's word is no fix
    fail(cur='in progress')
    ts.sync_tracker_parent(parent_id='HP')
    assert moves() == []
    merged['at'] = '2999-01-01T10:00:00Z'   # its subtask's fix
    for where in ('found by its tag', 'on a subtask of it', 'tracked'):
        fail(cur='in progress')
        jsonio.update_tracking(lambda t: (t['tasks'].pop('HP', None), t['tasks'].pop('k0', None), t['tasks'].update({} if where == 'found by its tag' else {'k9' if 'of it' in where else 'k0': {'mrs': ['w!2']}})))
        kid['subtasks'] = [{'id': 'k9', 'status': 'promoted'}] if 'of it' in where else []
        monkeypatch.setattr(ts, 'task_merged_mrs', lambda i, record=None: ['w!3'] if where == 'found by its tag' and i == 'k0' else [])
        monkeypatch.setattr(task_items, 'task_merged_mrs', ts.task_merged_mrs)
        ts.sync_tracker_parent(parent_id='HP')
        assert moves() == ['promoted'], where
        kid['subtasks'] = []
    assert moves() == ['promoted'] and not jsonio.read_state(paths.task_file('HP')).get('backAt')


def test_tracker_pure_and_local_flow(tr, monkeypatch, tmp_path):
    tr('none')
    assert T.status_key('') == '' and T.one_line('a\n\n b ') == T.one_line('a b')
    T._ST['statuses'] = {'inTest': ['in test'], 'review': ['inReview', 'for review']}   # the temp kit has no vocab.json
    assert [T.status_key(x) for x in ('in-test', 'inReview', 'for review', 'Nope')] == ['inTest', 'review', 'review', 'Nope']   # a role's name -> the role
    from crafty.lib import task_items as ti, task_status as ts   # a live name of no role: its open / closed type maps it, custom stays unmapped
    T._ST['statuses'] = {'open': ['to do'], 'promoted': ['promoted'], 'inTest': ['in test'], 'closed': ['closed'], 'onHold': ['blocked']}
    m = ti.to_scope_roles('L9', [{'name': n, 'type': y} for n, y in (('To Do', 'open'), ('refined', 'open'), ('shipped', 'closed'), ('odd', 'custom'), ('blocked', 'custom'), ('promoted', 'custom'))])
    assert m['roles'].get('open') == ['To Do', 'refined'] and m['roles']['closed'] == ['shipped'] and m['roles']['onHold'] == ['blocked'] and m['unmapped'] == ['odd']
    assert ti.missing_roles(m) == ['inTest'] and ti.unmapped_status('odd', 'L9').startswith('UNMAPPED STATUS odd (list L9)')
    with monkeypatch.context() as mp:   # inTest turned off on purpose: no MISSING ROLE
        mp.setattr(T, 'status_off', lambda k: k == 'inTest')
        assert ti.missing_roles(m) == []
    with monkeypatch.context() as mp:
        mp.setattr(ts, 'setting', lambda k, d=None: {'L9': {'inTest': None}} if k == 'tracker.statusMap' else d)
        assert ti.missing_roles(m) == []
    # parent follows its subtasks: a held subtask holds it; a held parent moves only to inTest, once every open subtask is in test
    assert ti.parent_status_target('onHold', ['inTest', 'closed']) == 'inTest' and ti.parent_status_target('onHold', ['inTest', 'promoted']) == ''
    assert ti.parent_status_target('promoted', ['inTest', 'onHold']) == '' and ti.parent_status_target('promoted', ['inTest']) == 'inTest'
    assert ti.open_subtasks({'subtasks': [{'id': 'a', 'status': 'blocked'}, {'id': 'b', 'status': 'in test'}]}) == []   # a held subtask: the parent sets its own
    with monkeypatch.context() as mp:   # a closed parent with an open subtask: a -Back reopen writes, a forward move still follows it
        mp.setattr(ts, 'sync_tracker_parent', lambda **k: None)
        par = {'status': 'closed', 'subtasks': [{'id': 'a', 'status': 'in test'}]}
        assert ts.status_write('P', 'inProgress', 'QA found a defect', par) == ''
        assert ts.status_write('P', 'promoted', 'fixed', dict(par, status='to do')).startswith('SKIPPED: P not set to promoted: it follows its 1 open')
    with monkeypatch.context() as mp:   # the rollup never lifts the reopen back to its subtask's inTest
        mp.setattr(T, 'get_task', lambda i, fresh=False: {'id': 'P', 'name': 'p', 'status': 'to do', 'subtasks': [{'id': 'a', 'status': 'in test'}]})
        ts.complete_status_write('P', 'inProgress', 'ok', par, 'QA found a defect')
        assert ts.sync_tracker_parent(parent_id='P') is None
    monkeypatch.setattr(ts, 'scope_roles', lambda sc, refresh=False: {'L9': m, 'L2': {'scope': 'L2', 'live': False, 'unmapped': []}}.get(sc))
    assert ti.scopes_check(['L9', 'L2']) == ([('L9', ['odd'])], ['L2'])   # the setup -Check row: unmapped names, lists not read
    with monkeypatch.context() as mp:   # a queued status whose task cannot be read: nothing sent, the outbox keeps it
        sent = []
        mp.setattr(T, '_set_status_raw', lambda *a: sent.append(a) or 'ok')
        mp.setattr(T, 'tr_can', lambda c: True)
        mp.setattr(T, 'get_task', lambda *a, **k: {'id': 'P1', 'name': '', 'status': ''})
        with pytest.raises(RuntimeError, match='timed out'):
            ts.send_queued_status('P1', 'review')
        def refused(*a, **k):
            raise RuntimeError('tracker: HTTP 401: Unauthorized')
        mp.setattr(T, 'get_task', refused)
        with pytest.raises(RuntimeError, match='timed out'):   # no 'gave up' at the first try
            ts.send_queued_status('P1', 'review')
        mp.setattr(T, 'get_task', lambda *a, **k: {'id': 'P1', 'name': 'n', 'status': 'closed'})
        assert ts.send_queued_status('P1', 'review').startswith('dropped: SKIPPED') and not sent
    with monkeypatch.context() as mp:   # retag writes into the text as it is at the write: a person's edit since the plan stays
        views, wrote = [{'id': 'P1', 'name': 'A-1 Title', 'status': 'open', 'description': 'old'}, {'id': 'P1', 'name': 'A-1 Title', 'status': 'open', 'description': 'edited by hand'}], []
        plan = [{'id': 'P1', 'title': 'Title', 'key': 'A-1', 'tags': [], 'add': [], 'remove': []}]
        mp.setattr(T, 'get_task', lambda *a, **k: views.pop(0) if len(views) > 1 else views[0])
        mp.setattr(T, 'set_description', lambda i, d, **k: wrote.append(d))
        mp.setattr(T, 'set_name', lambda *a: None)
        mp.setattr(ti, 'write_task_tags', lambda *a: None)
        mp.setattr(ti, 'task_key', lambda t: 'A-1')
        mp.setattr(ti, 'task_tags', lambda *a: [])
        mp.setattr(ti, '_naming_lines', lambda argv: [json.dumps(plan)])
        ti._retag('P1', str(tmp_path / 'retag-live.md'), False)
        assert len(wrote) == 1 and wrote[0].startswith('edited by hand') and '**Old title:** A-1 Title' in wrote[0], wrote
        views[:] = [{'id': 'P1', 'name': 'A-1 Title', 'status': 'open', 'description': 'old'}, {'id': 'P1', 'name': 'A-1 Renamed', 'status': 'open', 'description': 'old'}]
        with pytest.raises(SystemExit):   # renamed since the plan: its new name stays
            ti._retag('P1', str(tmp_path / 'retag-named.md'), False)
        assert len(wrote) == 1
    with monkeypatch.context() as mp:   # retag -DryRun whose naming plan is no JSON: the error, and the tracker stays dry
        mp.setattr(T, 'DRY', True)
        mp.setattr(T, 'get_task', lambda *a, **k: {})
        mp.setattr(ti, '_naming_lines', lambda argv: ['not json'])
        with pytest.raises(ValueError):
            ti.tag_verb('retag', 'P1', [], {})
        assert T.DRY is True
        mp.setattr(ti, '_naming_lines', lambda argv: ['[]'])   # an empty plan: _retag's dry answer, nothing written to the tracker
        assert ti._retag('P1', str(tmp_path / 'retag-P1.md'), True)[-1].startswith('DRY RUN: 0 keyed task(s)')
    T._ST['statuses'] = {'inTest': ['in test'], 'review': ['inReview', 'for review']}
    assert (T.priority_('1'), T.priority_('High')) == ('1', '2') and T.tr_prio('2') == 'high' and T.tr_short('x' * 200).endswith('...')
    page = 'API error (HTTP 400): <!DOCTYPE HTML><html><head><style>p{x}</style><title>400 Bad Request</title></head><body><h1>Request Header Too Large</h1></body></html>'
    assert T.tr_short(page) == 'API error (HTTP 400): 400 Bad Request Request Header Too Large'   # an HTML error page: its text
    assert T.bug_norm('Hello World') == T.bug_norm('hello  world ')
    d = T.set_desc_section('intro', 'kit:items', 'body 1')
    assert 'body 1' in d and 'intro' in d and 'body 2' in T.set_desc_section(d, 'kit:items', 'body 2') and 'body 1' not in T.set_desc_section(d, 'kit:items', 'body 2')
    assert T.from_markers(T.to_markers(d)) == d
    assert T.title_words('Fix the CSV export bug') and T.item_text('t1', 'desc', []) and T.status_off('inTest') is False
    sub_ids = [s['id'] for s in T.tr_issue(5, 'n', 'open', 'u', [], 'o/r', 'Part of #1\n- [ ] #6\n- [x] o/r2#7\n- [ ] 8 apples\n- [ ] PR#12 review\n- [ ] [#9](u)', lambda s: {'id': s})['subtasks']]
    assert sub_ids == ['6', 'o/r2#7']   # a cross-repo subtask line (the move writer's '<repo>#<n>') reads back; a plain item is none
    assert T.tr_json('noise {"a": 1}') == {'a': 1} and T.tr_ref('o/r#5') == ['o/r', '5'] and T.tr_date('1700000000000') == '2023-11-14T22:13:20'
    assert T.tr_comment('u', '', 't', 1)['id'] == '1' and T.tr_who(1, 'n') == {'id': '1', 'username': 'n'}
    i = T.new_task('L1', 'First task', 'some text')['id']   # New-TrackerTask returns the vendor's {id, url}
    assert i and T.get_task(i, fresh=True)['name'].endswith('First task')
    T.set_assignee(i, 'ana')   # tracker update -Assignee
    assert [str(x.get('username') if isinstance(x, dict) else x) for x in T.get_task(i, fresh=True)['assignees']] == ['ana']
    T._ST['owner'] = 'bo'
    oid = T.new_task('L1', 'Owned task', 'x', new_task='test: owner default')['id']   # no assignee: tracker.owner
    assert 'bo' in str(T.get_task(oid, fresh=True)['assignees'])
    T._ST['owner'] = None
    seen = []
    with pytest.MonkeyPatch.context() as mp:   # no -List, no tracker.list: one trackerLists entry is the default; two, or a tracker.repo, are not
        mp.setattr(T, 'similar_tasks', lambda name, lid, *a: seen.append(lid) or [])
        for lists, repo in ((['LX'], ''), (['LX', 'LY'], ''), (['LX'], 'o/r')):
            mp.setattr(T, 'value', lambda k, d=None, _l=lists: _l if k == 'trackerLists' else d)
            mp.setattr(T, 'tracker_repo', lambda _r=repo: _r)
            T.new_task('', 'Listed task', 'x')
        bcf = {'tracker.list': 'LL', 'tracker.bugListByProduct': {'SH': 'LS'}}
        mp.setattr(T, 'setting', lambda k, d=None: bcf.get(k, d))   # tracker create of a top-level [Bug]: its product's bug list; other kinds: tracker.list
        T.new_task('', '[Bug] Shop crash', 'x', area='SH-API')
        T.new_task('', 'Shop feature', 'x', area='SH-API')
    assert seen[0] == 'LX' and seen[1] != 'LX' and seen[2] != 'LX' and seen[3:] == ['LS', 'LL']
    with pytest.MonkeyPatch.context() as mp:   # duplicate score counts both titles: a short title inside a long one is no match, a near copy is
        mp.setattr(T, 'statuses', lambda: {'todo': ['to do']})
        mp.setattr(T, 'get_tasks', lambda lid, st='', strict=False: [{'id': 'g1', 'name': 'Traffic sheet HE and HM'}, {'id': 'g2', 'name': '[Bug] Traffic sheet slow on subcontracted legs'}])
        hits = T.similar_tasks('[Bug] Traffic sheet runs one extra query per subcontracted leg (Nicholls 20-30 s loads)', 'L1')
        assert [h['id'] for h in hits] == [] and [h['id'] for h in T.similar_tasks('Traffic sheet slow on subcontracted legs', 'L1')] == ['g2']
    with pytest.raises(ValueError, match='ask'):   # tracker bug without -Parent is top=True only
        T.add_ask_bug('', 'watch-x', 'A', '', [])
    d1 = {'label': 'D1', 'sig': ['sig one'], 'md': 'saw sig one', 'group': ''}
    b1 = T.add_ask_bug('', 'watch-x', 'Watch x A', '', [d1], 'L1', top=True)   # no ask: a top-level [Bug]; the same key again appends, whatever the title
    b2 = T.add_ask_bug('', 'watch-x', 'Watch x A (+1 more)', '', [{**d1, 'label': 'D2', 'sig': ['sig two'], 'md': 'saw sig two'}], 'L1', top=True)
    assert b1['id'] and b2['id'] == b1['id'] and b2['action'] == 'appended'
    with pytest.MonkeyPatch.context() as mp:   # no -List and no default: refused before any list is read; tracker.bugList is the default; other titles are never read
        reads, gets = [], []
        mp.setattr(T, 'get_tasks', lambda lid, st='', strict=False: reads.append(lid) or [{'id': 'o1', 'name': '[Bug] Other thing'}, {'id': 'o2', 'name': '[Bug] Watch y'}])
        mp.setattr(T, 'get_task', lambda i, fresh=False: gets.append(i) or {})
        mp.setattr(T, 'new_task', lambda lid, *a, **k: {'id': f'new-in-{lid}'})
        mp.setattr(T, 'value', lambda k, d=None: ['LX', 'LY'] if k == 'trackerLists' else d)
        mp.setattr(T, 'TYPE', 'clickup')
        for bl in ('', 'LB'):
            mp.setattr(T, 'setting', lambda k, d=None, _b=bl: _b if k == 'tracker.bugList' else d)
            if not bl:
                with pytest.raises(ValueError, match='no list for a top-level'):
                    T.add_ask_bug('', 'watch-y', 'Watch y (+2 more)', '', [d1], top=True)
            else:
                assert T.add_ask_bug('', 'watch-y', 'Watch y (+2 more)', '', [d1], top=True)['id'] == 'new-in-LB'
        cfg = {'tracker.bugList': 'LB', 'tracker.list': 'LL', 'naming.products': {'SH': 'Shop App'}, 'tracker.bugListByProduct': {'shopapp': 'LS'}}
        mp.setattr(T, 'setting', lambda k, d=None: cfg.get(k, d))   # tracker.bugListByProduct first when the product is known (code or name), else tracker.bugList
        assert [T.default_list(True, p) for p in ('SH-API', 'Shop-App', 'XX-API', '')] == ['LS', 'LS', 'LB', 'LB'] and T.default_list(False, 'SH') == 'LL'
        mp.setattr(T, 'TYPE', 'github')   # an issue tracker: its repo is the list
        mp.setattr(T, 'setting', lambda k, d=None: d)
        mp.setattr(T, 'tracker_repo', lambda: 'o/r')
        assert T.add_ask_bug('', 'watch-y', 'Watch y', '', [d1], top=True)['id'] == 'new-in-o/r'
        assert reads == ['LB', 'o/r'] and gets == ['o2', 'o2']
    T.add_comment(i, 'a note')
    assert any('a note' in c['text'] for c in T.get_comments(i))
    T.set_description(i, 'new text')
    assert 'new text' in T.get_task(i, fresh=True)['description']
    p = T.new_task('L1', 'Parent task', 'p', new_task='test: a second top task')['id']
    T.move_task(i, parent=p)
    assert str(T.get_task(i, fresh=True)['parent'] or '').endswith(str(p))
    T.set_status(i, 'review')
    assert T.get_task(i, fresh=True)['status'] == 'inReview'
    T.flush_outbox()
    assert T.tr_none_all()
    from _kit import jsonio, paths   # prior age is tz-aware: a 'Z' stamp 0.5 h old under an IST clock is fresh, 12.5 h is not
    monkeypatch.setenv('KIT_NOW', '2026-12-21T12:00:00+05:30')
    monkeypatch.setenv('KIT_PARAM_PRIOR_VALIDHOURS', '12')
    for at, ok in (('2026-12-21T06:00:00.000Z', True), ('2026-12-20T18:00:00.000Z', False)):
        jsonio.write_state(paths.task_file('P7'), {'prior': {'at': at, 'found': []}})
        with pytest.raises(RuntimeError, match='refused') if not ok else contextlib.nullcontext():
            T.assert_prior('P7', what='wt new')
    q = [{'op': 'status', 'id': i, 'arg': 'review', 'at': at, 'tries': 1} for at in ('2026-12-20T07:00:00Z', '2026-12-20T06:00:00Z')]   # 23.5 h: sent; 24.5 h: given up
    jsonio.write_atomic(paths.kit_path('outbox'), '\n'.join(json.dumps(x) for x in q) + '\n')
    assert [x.split()[0] for x in T.flush_outbox()] == ['SENT', 'GAVE']
    monkeypatch.delenv('KIT_NOW')
    gone = {'HTTP 404: task not found': True, 'Issue does not exist or you do not have permission to see it (404)': True, T.TaskGone('401 Team not authorized'): True,
            'HTTP 401: token expired, resource not found': False, 'invalid token': False, 'timed out': False, 'Error: config file not found': False,
            '404 Not Found <html>nginx</html>': False, 'tracker (linear): workspace not found': False}
    assert {str(k): T.task_gone(k) for k in gone} == {str(k): v for k, v in gone.items()}   # an auth error is never "task gone"
    views = []   # a supervise beat views a task once across its processes; a write clears it; a nameless answer: one call
    monkeypatch.setenv('KIT_API_BEAT', 'b1')
    monkeypatch.setattr(T, '_view', lambda x: views.append(x) or ({'id': x, 'name': 'n'} if x != 'z' else {'id': x}))
    T.get_task(oid, fresh=True), T._MEMO.clear(), T.get_task(oid, fresh=True)
    T.clear_memo(oid), T.get_task(oid, fresh=True), T.get_task('z')
    monkeypatch.delenv('KIT_API_BEAT'), T.clear_memo(oid), monkeypatch.setenv('KIT_API_BEAT', 'b1')   # a write outside the beat clears its copy too
    T.get_task(oid, fresh=True)
    assert views == [oid, oid, 'z', oid]


def _jira(method, uri, body):
    if uri.endswith('/transitions') and method == 'GET':
        return {'transitions': [{'id': '31', 'name': 'Start', 'to': {'name': 'In Progress'}}]}
    if '/issue/J-1?fields=summary' in uri:
        return {'key': 'J-1', 'fields': {'summary': 'S', 'status': {'name': 'Open'}, 'project': {'key': 'J'}, 'labels': ['x'], 'subtasks': [],
                                         'description': {'type': 'doc', 'content': [{'type': 'paragraph', 'content': [{'type': 'text', 'text': 'B', 'marks': [{'type': 'strong'}]}]}]}}}
    if method == 'POST' and uri.endswith('/issue'):
        return {'key': 'J-2'}
    return {}


@pytest.mark.parametrize('type_,yes,no', [('clickup', ('86abc1xyz', 'CU-86abc1xyz', 'cu-86abc1xyz'), ('SEC-1', '')), ('jira', ('ABC-12',), ('86abc1xyz',)), ('none', ('SEC-1',), ('',))])
def test_an_item_id_that_is_no_task_id(kit_conf, type_, yes, no):
    """An item with no tracker task (SEC-1) gets no lookup, link or tag."""
    kit_conf({'tracker': {'type': type_}})
    assert all(T.is_task_id(x) for x in yes) and not any(T.is_task_id(x) for x in no)


def test_failed_checks_keep_each_screen_under_one_id():
    """Two Failed headings with one check id and different screens stay two defects; the newest doc wins per screen."""
    new = '## Failed\n### X1 — Packages T4\n**Saw:** a\n### X1 — Packages T2\n**Saw:** b\n'
    old = '## Failed\n### X1 — Packages T4 (FAIL)\n**Saw:** older\n'
    assert [(c['screen'], c['saw']) for c in T.failed_checks([new, old])] == [('Packages T4', 'a'), ('Packages T2', 'b')]


def test_ask_bug_names_stay_on_tracker():
    """The ask bugs moved to ask_bugs.py: every moved name still resolves on tracker, as the same object."""
    from _kit import ask_bugs
    assert all(getattr(T, n) is getattr(ask_bugs, n) for n in T._MOVED['_kit.ask_bugs'])


def test_tracker_jira_requests(tr, monkeypatch):
    monkeypatch.setenv('JIRA_BASE_URL', 'https://j.example/')
    monkeypatch.setenv('JIRA_EMAIL', 'e@x')
    monkeypatch.setenv('JIRA_API_TOKEN', 'tok')
    calls = tr('jira', _jira)
    from _kit.vendors import tracker_jira as J
    t = adapters.invoke('tracker', 'jira', 'view', {'id': 'J-1'})
    assert t['description'] == '**B**' and t['tags'] == ['x'] and t['url'] == 'https://j.example/browse/J-1'
    assert adapters.invoke('tracker', 'jira', 'status', {'id': 'J-1', 'status': 'in progress'}) == 'status of J-1: in progress'
    assert calls[-1][:3] == ('POST', 'https://j.example/rest/api/3/issue/J-1/transitions', {'transition': {'id': '31'}})
    assert calls[-1][3]['Authorization'].startswith('Basic ')
    assert adapters.invoke('tracker', 'jira', 'create', {'list': 'J', 'name': 'N', 'description': '- a\n- b', 'priority': '2'})['id'] == 'J-2'
    f = calls[-1][2]['fields']
    assert f['priority'] == {'name': 'High'} and f['description']['content'][0]['type'] == 'bulletList' and f['issuetype'] == {'name': 'Task'}
    adapters.invoke('tracker', 'jira', 'labels', {'id': 'J-1', 'add': ['Kit Tag'], 'remove': ['old']})
    assert calls[-1][2] == {'update': {'labels': [{'add': 'kit-tag'}, {'remove': 'old'}]}}
    adapters.invoke('tracker', 'jira', 'list', {'list': 'J', 'status': 'Open'})
    assert 'search/jql?jql=project%20%3D%20%22J%22' in calls[-1][1]
    assert J.wiki('| a | b |\n|---|---|\n| 1 | x |\n\n**bold** `c`') == '||a||b||\n|1|x|\n*bold* {{c}}'
    assert J.adf_text(J.adf('| h |\n|---|\n| v |')) == '| h |\n|---|\n| v |\n'
    monkeypatch.setattr(T, 'TYPE', 'jira-server')
    assert J.jdoc('**x**') == '*x*' and J.auth()['Authorization'].startswith('Basic ')
    with pytest.raises(RuntimeError):
        adapters.invoke('tracker', 'jira', 'move', {'id': 'J-1', 'list': 'OTHER'})


def test_tracker_azure_requests(tr, monkeypatch):
    monkeypatch.setenv('AZURE_DEVOPS_EXT_PAT', 'pat')
    calls = tr('azure', lambda m, u, b: {'id': 7} if m == 'POST' else {'comments': [{'createdBy': {'displayName': 'D'}, 'text': '<b>hi</b> &amp; you', 'id': 3}]})
    from _kit.vendors import tracker_azure as Z
    assert adapters.invoke('tracker', 'azure', 'create', {'name': 'N', 'description': 'd', 'list': 'Area', 'priority': '3', 'parent': '5'})['id'] == '7'
    m, u, b, h = calls[-1]
    assert m == 'POST' and '/_apis/wit/workitems/$Task?api-version=7.1' in u and h['Authorization'].startswith('Basic ')
    assert {'op': 'add', 'path': '/fields/Microsoft.VSTS.Common.Priority', 'value': 3} in b and b[-1]['value']['rel'] == 'System.LinkTypes.Hierarchy-Reverse'
    assert adapters.invoke('tracker', 'azure', 'comments', {'id': '7'})[0]['text'] == '**hi** & you'
    assert calls[-1][1].endswith('/comments?api-version=7.1-preview.4')
    assert Z.to_html("- a\n- b\n\nx's") == '<ul><li>a</li><li>b</li></ul><div>x&#39;s</div>'
    assert Z.un_html(Z.to_html('| a | b |\n|---|---|\n| 1 | 2 |')) == '| a | b |\n|---|---|\n| 1 | 2 |'
    html = Z.to_html(T.to_markers(T.set_desc_section('intro', 'items', 'body')))   # an HTML comment would be escaped into visible text
    assert '&lt;!--' not in html and '<!-- kit:items -->\nbody\n<!-- /kit:items -->' in T.from_markers(Z.un_html(html))
    assert adapters.invoke('tracker', 'azure', 'status', {'id': '7', 'status': 'Done'}) == 'status of 7: Done'
    assert calls[-1][2] == [{'op': 'add', 'path': '/fields/System.State', 'value': 'Done'}]
    assert adapters.invoke('tracker', 'azure', 'assign', {'id': '7', 'assignee': 'Ann Lee'}) == 'assigned 7'
    assert calls[-1][2] == [{'op': 'add', 'path': '/fields/System.AssignedTo', 'value': 'Ann Lee'}]
    tr('azure', lambda m, u, b: {'relations': [{'rel': 'AttachedFile', 'url': 'https://dev.azure.com/o/_apis/wit/attachments/g1', 'attributes': {'name': 'a.mp4'}},
                                               {'rel': 'System.LinkTypes.Hierarchy-Reverse', 'url': 'https://dev.azure.com/o/_apis/wit/workItems/5'}]})
    assert adapters.invoke('tracker', 'azure', 'files', {'id': '7'}) == [{'name': 'a.mp4', 'url': 'https://dev.azure.com/o/_apis/wit/attachments/g1', 'comment': ''}]


def _linear(m, u, b):
    q = b['query']
    if 'teams' in q:
        return {'data': {'teams': {'nodes': [{'id': 'T1'}]}}}
    if 'issueCreate' in q:
        return {'data': {'issueCreate': {'issue': {'identifier': 'ENG-1', 'url': 'https://linear.app/o/issue/ENG-1'}}}}
    if 'states' in q:
        return {'data': {'issue': {'team': {'states': {'nodes': [{'id': 'S1', 'name': 'Done'}]}}}}}
    if 'users' in q:
        return {'data': {'users': {'nodes': [{'id': 'U1'}] if b['variables']['n'] == 'ann' else []}}}
    if 'attachments' in q:
        up = 'https://uploads.linear.app/w/f'
        return {'data': {'issue': {'description': f'[a.png]({up}/a.png)', 'attachments': {'nodes': [{'title': 'PR 4', 'url': 'https://github.com/o/r/pull/4'}, {'title': 'v.mp4', 'url': f'{up}/v.mp4'}]},
                                   'comments': {'nodes': [{'id': 'c1', 'body': f'see [v.mp4]({up}/v.mp4) [doc](https://x.example/d)'}]}}}}
    return {'data': {'issueUpdate': {'success': True}}}


def test_tracker_linear_requests(tr, monkeypatch):
    monkeypatch.setenv('LINEAR_API_KEY', 'key')
    calls = tr('linear', _linear)
    assert adapters.invoke('tracker', 'linear', 'create', {'list': 'ENG', 'name': 'N', 'description': 'd', 'priority': '2'}) == {'id': 'ENG-1', 'url': 'https://linear.app/o/issue/ENG-1'}
    m, u, b, h = calls[-1]
    assert u == 'https://api.linear.app/graphql' and h == {'Authorization': 'key'} and b['variables']['in'] == {'teamId': 'T1', 'title': 'N', 'description': 'd', 'priority': 2}
    assert adapters.invoke('tracker', 'linear', 'status', {'id': 'ENG-1', 'status': 'done'}) == 'status of ENG-1: done'
    assert calls[-1][2]['variables'] == {'id': 'ENG-1', 'in': {'stateId': 'S1'}}
    assert adapters.invoke('tracker', 'linear', 'assign', {'id': 'ENG-1', 'assignee': 'ann'}) == 'assigned ENG-1'
    assert calls[-1][2]['variables'] == {'id': 'ENG-1', 'in': {'assigneeId': 'U1'}}
    with pytest.raises(RuntimeError, match="no user 'bob'"):   # a typo'd name never unassigns
        adapters.invoke('tracker', 'linear', 'assign', {'id': 'ENG-1', 'assignee': 'bob'})
    fs = adapters.invoke('tracker', 'linear', 'files', {'id': 'ENG-1'})   # upload attachments + upload links, once each; a PR attachment is no file
    assert [(f['name'], f['comment']) for f in fs] == [('v.mp4', 'c1'), ('a.png', '')]
    with pytest.raises(RuntimeError):
        tr('linear', lambda m, u, b: {'errors': [{'message': 'bad'}]})
        adapters.invoke('tracker', 'linear', 'comment', {'id': 'ENG-1', 'text': 't'})


def _yt(m, u, b):
    if 'admin/projects' in u:
        return [{'id': '0-1', 'shortName': 'P'}]
    if u.endswith('issues?fields=idReadable'):
        return {'idReadable': 'P-1'}
    if '/attachments?' in u:
        return [{'name': 'v.mp4', 'url': '/youtrack/api/files/1-1?sign=s', 'comment': {'id': '4-2'}}, {'name': 'a.png', 'url': '/youtrack/api/files/1-2', 'comment': None}]
    return {}


def test_tracker_youtrack_requests(tr, monkeypatch):
    monkeypatch.setenv('YOUTRACK_URL', 'https://yt.example')
    monkeypatch.setenv('YOUTRACK_TOKEN', 'tok')
    calls = tr('youtrack', _yt)
    assert adapters.invoke('tracker', 'youtrack', 'create', {'list': 'P', 'name': 'N', 'description': 'd', 'parent': 'P-0', 'priority': '1'})['id'] == 'P-1'
    assert calls[-1][:3] == ('POST', 'https://yt.example/api/commands', {'query': 'subtask of P-0 Priority Critical', 'issues': [{'idReadable': 'P-1'}]})
    assert calls[-1][3]['Accept'] == 'application/json'
    adapters.invoke('tracker', 'youtrack', 'status', {'id': 'P-1', 'status': 'Fixed'})
    assert calls[-1][2]['query'] == 'State {Fixed}'
    adapters.invoke('tracker', 'youtrack', 'list', {'list': 'P', 'status': 'Open'})
    assert 'issues?query=project%3A%20%7BP%7D%20State%3A%20%7BOpen%7D' in calls[-1][1]
    adapters.invoke('tracker', 'youtrack', 'assign', {'id': 'P-1', 'assignee': 'ann'})
    assert calls[-1][2] == {'query': 'for ann', 'issues': [{'idReadable': 'P-1'}]}
    monkeypatch.setenv('YOUTRACK_URL', 'https://yt.example/youtrack')   # a file url holds the context path: joined to the host, never doubled
    assert adapters.invoke('tracker', 'youtrack', 'files', {'id': 'P-1'}) == [{'name': 'v.mp4', 'url': 'https://yt.example/youtrack/api/files/1-1?sign=s', 'comment': '4-2'},
                                                                              {'name': 'a.png', 'url': 'https://yt.example/youtrack/api/files/1-2', 'comment': ''}]


def test_tracker_image_token_only_to_own_host(tr, monkeypatch):
    from _kit.vendors import tracker_rest
    got = []
    monkeypatch.setattr(tracker_rest, 'image_file', lambda vendor, url, file, hd, host_rx: got.append((url, bool(hd), host_rx)) or {})
    monkeypatch.setenv('YOUTRACK_URL', 'https://yt.example')
    monkeypatch.setenv('YOUTRACK_TOKEN', 'tok')
    monkeypatch.setenv('LINEAR_API_KEY', 'key')
    tr('youtrack')
    adapters.invoke('tracker', 'youtrack', 'image', {'url': '/api/files/1-2?sign=s', 'file': 'f.png'})
    tr('linear')
    adapters.invoke('tracker', 'linear', 'image', {'url': 'https://uploads.linear.app/a/b', 'file': 'f.png'})
    (yu, yt_auth, yrx), (lu, l_auth, lrx) = got
    assert yu == 'https://yt.example/api/files/1-2?sign=s' and yt_auth and yrx == r'^yt\.example$'
    assert lu == 'https://uploads.linear.app/a/b' and l_auth and lrx == r'^uploads\.linear\.app$'


def test_tracker_files(tr, monkeypatch, tmp_path):
    """tracker files: jira attachments; the fallback (no verb, none listed, a failed verb) lists only uploads, description first;
    gitlab relative uploads; -Save keeps a 2xx file, drops a sign-in page; verb exit codes."""
    for k, v in (('JIRA_BASE_URL', 'https://j.example'), ('JIRA_EMAIL', 'a@b'), ('JIRA_API_TOKEN', 't')):
        monkeypatch.setenv(k, v)
    tr('jira', lambda m, u, b: [{'displayName': 'Ann Lee', 'accountId': 'a1'}] if 'user/search' in u else {'accountId': 'me'})   # owner by name (dec-kit-ask-5)
    assert adapters.invoke('tracker', 'jira', 'owner', {'name': 'Ann Lee'}) == 'a1'
    with pytest.raises(RuntimeError, match="no user named 'Ann Le'"):   # a typo'd assignee errors, never the token user 'me'
        adapters.invoke('tracker', 'jira', 'owner', {'name': 'Ann Le'})
    tr('jira', lambda m, u, b: {'fields': {'attachment': [{'filename': 'a.mp4', 'content': 'https://j.example/a'}, {'filename': 'x'}]}})
    assert adapters.invoke('tracker', 'jira', 'files', {'id': 'J-1'}) == [{'name': 'a.mp4', 'url': 'https://j.example/a', 'comment': ''}]
    from crafty.lib import task_files as tf, task_items as ti, tracker_verb as tv
    monkeypatch.setattr(ti.tracker, 'get_task', lambda i: {'description': '[d.pdf](https://github.com/user-attachments/files/9/d.pdf)'})
    monkeypatch.setattr(ti.tracker, 'get_comments', lambda i: [{'id': 'c1', 'text': '[MR](https://g/x/-/merge_requests/1) [v.mp4](https://g/p/uploads/h/v.mp4) [i](https://uploads.linear.app/a/i.png)'}])
    monkeypatch.setattr(ti.tracker, 'tr_can', lambda c: True)
    for native in (lambda v, a: [], lambda v, a: 1 / 0):   # the verb lists none or fails (token scope): the text links
        monkeypatch.setattr(ti.tracker, 'tr_a', native)
        assert [(r['name'], r['comment']) for r in ti.tracker_files('T1')] == [('d.pdf', ''), ('v.mp4', 'c1'), ('i', 'c1')]   # an MR link is no file
    monkeypatch.setattr(ti.tracker, 'tr_can', lambda c: False)
    monkeypatch.setattr(ti.tracker, 'get_task', lambda i: {})
    from _kit.vendors import host_gitlab as GL   # relative uploads resolve: /uploads/ to the project, full_path /-/project/ to the host
    h = 'a' * 32
    monkeypatch.setattr(GL, 'tr_gl', lambda m, p, b=None: {'web_url': 'https://gl.example/g/p/-/issues/3', 'description': f'[a.log](/uploads/{h}/a.log) [MR](/g/p/-/merge_requests/1)'})
    monkeypatch.setattr(GL, '_comments', lambda a, v: [{'id': '8', 'text': f'[b.mp4](/-/project/5/uploads/{h}/b.mp4) [a.log](/uploads/{h}/a.log)'}])
    assert [(r['url'], r['comment']) for r in GL._files({'id': 'g/p#3'}, '')] == [(f'https://gl.example/g/p/uploads/{h}/a.log', '8'), (f'https://gl.example/-/project/5/uploads/{h}/b.mp4', '8')]   # one row per upload
    monkeypatch.setattr(tf, 'kit_path', lambda k: str(tmp_path))
    monkeypatch.setattr(tf, 'tracker_image_file', lambda u, f: open(f, 'w').close() or {'code': 200, 'type': 'text/html' if 'v.mp4' in u else 'image/png'})
    rows = ti.tracker_files('T1', save=True)
    assert [bool(r['file']) for r in rows] == [False, True] and 'HTTP 200 text/html' in rows[0]['why']   # a sign-in page is never kept
    assert (tv._tracker(['files']), tv._tracker(['files', 'T1', '-Save'])) == (2, 1)
    from types import SimpleNamespace
    from _kit import proc
    f, posts = tmp_path / 'r.log', []   # attach_or_link: attached, else Drive + its link, else the text comment; the comment always posts
    f.write_text('x')
    monkeypatch.setattr(T, 'tr_can', lambda c: True)
    monkeypatch.setattr(T, 'setting', lambda k, d=None: 'domain:x.org')
    monkeypatch.setattr(T, 'add_comment', lambda i, t, k='comment': posts.append(t) or 'c1')
    monkeypatch.setattr(T, 'add_attachment', lambda i, p, t='': 'a1')
    assert T.attach_or_link('T1', str(f), 'QA')['how'] == 'attached' and not posts
    monkeypatch.setattr(T, 'add_attachment', lambda i, p, t='': (_ for _ in ()).throw(RuntimeError('HTTP 413: storage limit reached')))
    monkeypatch.setattr(proc, 'run_exe', lambda *a, **k: SimpleNamespace(out='{"files": {"r.log": {"link": "https://d/1"}}}', err=''))
    r = T.attach_or_link('T1', str(f), 'QA')
    assert (r['how'], posts[-1]) == ('drive', 'QA [r.log](https://d/1)') and 'storage full' in r['why']
    monkeypatch.setattr(proc, 'run_exe', lambda *a, **k: 1 / 0)
    r = T.attach_or_link('T1', str(f), 'QA', link='https://run/doc')
    assert (r['how'], posts[-1]) == ('text', 'QA\n\nr.log could not be attached (tracker storage full or file too large): https://run/doc') and 'division by zero' in r['why']
    assert not re.search(T._FULL_RX, 'POST issue/PROJ-413/attachments failed: HTTP 404') and not re.search(T._FULL_RX, 'HTTP 429: rate limit exceeded')
    sink = {'v': 'none'}   # send_code_file: docs.codeSink none refuses; drive skips the attachment; drive refused raises (a config gap); dry says so
    monkeypatch.setattr(T, 'hook', lambda n: (lambda k: sink['v']) if n == 'get_step' else None)
    with pytest.raises(RuntimeError, match='docs.codeSink none'):
        tf.send_code_file('T1', str(f))
    sink['v'] = 'drive'
    monkeypatch.setattr(T, 'add_attachment', lambda *a: 1 / 0)
    monkeypatch.setattr(proc, 'run_exe', lambda *a, **k: SimpleNamespace(out='{"files": {"r.log": {"link": "https://d/2"}}}', err=''))
    assert tf.send_code_file('T1', str(f)) == 'attached r.log to T1 via Drive (comment links it)'
    monkeypatch.setattr(T, 'setting', lambda k, d=None: 'anyone')
    with pytest.raises(RuntimeError, match='not on Drive: reports.share'):
        tf.send_code_file('T1', str(f))
    sink['v'] = 'attach'
    monkeypatch.setattr(T, 'add_attachment', lambda i, p, t='': None)
    monkeypatch.setattr(T, 'DRY', True)
    assert tf.send_code_file('T1', str(f)) == 'dry run: would have attached r.log to T1; nothing uploaded'


@pytest.mark.parametrize('kind', ['clickup', 'github', 'gitlab', 'linear', 'jira', 'youtrack', 'azure'])
def test_report_is_a_summary_and_a_drive_link_on_every_tracker(tr, tmp_path, monkeypatch, capsys, kind):
    """A report document (owner 2026-12-23): a short summary + its Drive link, uploaded under a neutral name; a failed upload says so.
    Never its text, its file name or the native attachment."""
    from types import SimpleNamespace
    from _kit import proc
    tr(kind)
    f, posts, sent = tmp_path / 'Acme Jane Doe.html', [], []
    f.write_text('<h1>Acme</h1>\n<p>Jane Doe raw body</p>\n', encoding='utf-8')
    monkeypatch.setattr(T, 'DRY', False)
    monkeypatch.setattr(T, 'setting', lambda k, d=None: 'domain:x.org' if k == 'reports.share' else d)
    monkeypatch.setattr(T, 'add_comment', lambda i, t, k='comment': posts.append(t) or 'c1')
    monkeypatch.setattr(T, 'add_attachment', lambda *a: pytest.fail('native attachment'))

    def upload(exe, a, **k):
        p = next(x for x in a if x.endswith('.html'))
        sent.append((osp.basename(p), osp.isfile(p), p))
        return SimpleNamespace(out=json.dumps({'files': {osp.basename(p): {'link': 'https://d/1'}}}), err='[evidence] app.log: secrets redacted before upload')   # a note is no failure
    monkeypatch.setattr(proc, 'run_exe', upload)
    assert T.attach_or_link('T1', str(f), '')['how'] == 'drive' and posts[-1] == 'Report (html): 1 section(s), 2 line(s) [Report](https://d/1)'
    assert re.fullmatch(r'report-[0-9A-F]{8}\.html', sent[0][0]) and sent[0][1] and not osp.exists(sent[0][2])   # the temp copy is gone
    assert T.attach_or_link('T1', str(f), 'word ' * 400)['how'] == 'drive' and len(posts[-1]) < 1050
    monkeypatch.setattr(proc, 'run_exe', lambda *a, **k: SimpleNamespace(out='', err='Acme Jane Doe.html: quota'))
    r = T.attach_or_link('T1', str(f), '2 of 3 pass', native=False)
    assert r['how'] == 'text' and posts[-1] == '2 of 3 pass\n\nThe report file could not be linked (the Drive upload failed): kept with the run'
    monkeypatch.setattr(T, 'setting', lambda k, d=None: 'anyone' if k == 'reports.share' else d)   # no Drive, no attachment: still no name
    monkeypatch.setattr(T, 'add_attachment', lambda *a: 1 / 0)
    assert T.attach_or_link('T1', str(f), '')['how'] == 'text' and 'The report file could not be attached' in posts[-1]
    assert not re.search('Acme|Jane|raw body', ' '.join(posts))
    assert T.tr_can('attach') == (kind not in ('github', 'gitlab', 'linear'))   # no adapter posts a file's text


def test_tracker_wait_exits_on_status_or_cap(tr, capsys, monkeypatch):   # tracker wait: 0 at a wanted status, 4 at -MaxMinutes
    from crafty.lib import tracker_verb as tv
    tr('none')
    seen = iter(['to do', 'in review', 'in test'])
    monkeypatch.setattr(tv.tracker, 'get_task', lambda i: {'id': i, 'status': next(seen)})
    monkeypatch.setenv('KIT_POLL_MS', '1')
    assert tv._tracker(['wait', 'T1', 'In Test,closed']) == 0 and capsys.readouterr().out.strip() == 'T1 in test'
    monkeypatch.setattr(tv.tracker, 'get_task', lambda i: {'status': 'to do'})
    assert tv._tracker(['wait', 'T1', 'closed', '-MaxMinutes', '0']) == 4 and 'T1 still to do after 0 min' in capsys.readouterr().out
    monkeypatch.setattr(tv.tracker, 'status_is', lambda st, w, scope='': (st, w) == ('qa now', 'inTest'))   # a kit role name
    monkeypatch.setattr(tv.tracker, 'get_task', lambda i: {'status': 'qa now'})
    assert tv._tracker(['wait', 'T1', 'inTest']) == 0
    monkeypatch.setattr(tv.tracker, 'get_task', lambda i: 1 / 0)   # a bad id or login: 3 failed reads end it
    assert tv._tracker(['wait', 'T9', 'closed']) == 1 and '3 reads failed' in capsys.readouterr().err


def test_tracker_clickup_and_dry_runs(tr, capsys, monkeypatch):
    tr('clickup', dry=True)
    assert adapters.invoke('tracker', 'clickup', 'url', {'id': 'abc'}) == 'https://app.clickup.com/t/abc'
    from _kit.vendors import tracker_clickup as CU
    parts = [{'text': 'see'}, {'type': 'attachment', 'attachment': {'title': 'v.mp4', 'url': 'https://a.clickup-attachments.com/v.mp4'}}, {'type': 'image', 'image': {'name': 'i.png', 'url': 'https://a/i.png'}}, 'x']
    monkeypatch.setattr(CU, 'rest', lambda m, u, b, w: {'comments': [{'id': 9, 'comment': parts}, None]})
    assert adapters.invoke('tracker', 'clickup', 'files', {'id': 'abc'}) == [{'name': 'v.mp4', 'url': 'https://a.clickup-attachments.com/v.mp4', 'comment': '9'}, {'name': 'i.png', 'url': 'https://a/i.png', 'comment': '9'}]   # comment files the CLI drops
    row = {'name': 'n', 'status': {'status': 'done'}, 'list': {'id': 'L'}}
    monkeypatch.setattr(CU, 'workspace', lambda v: 'w')
    monkeypatch.setattr(CU, 'rest', lambda m, u, b, w: seen.append(u) or {'tasks': [{'id': len(seen), **row}] * (100 if len(seen) == 1 else 1)} if len(seen) < 3 else {})
    seen = []
    got = adapters.invoke('tracker', 'clickup', 'updated', {'lists': ['L', 'M'], 'since': 5})
    assert len(got) == 101 and got[-1] == {'id': '2', 'name': 'n', 'status': 'done', 'list': 'L'} and 'subtasks=true&include_closed=true' in seen[1] and seen[1].endswith('date_updated_gt=5000&list_ids%5B%5D=L&list_ids%5B%5D=M&page=1')
    with pytest.raises(RuntimeError, match='cut after 0'):   # seen: 2, then no answer
        seen.append('') or adapters.invoke('tracker', 'clickup', 'updated', {'lists': ['L'], 'since': 5})
    long = 'W1 · fix it · ' + ' '.join(f'https://g/r/-/merge_requests/{n}' for n in range(30))
    assert CU.item_cap(long, 120) == 'W1 · fix it · https://g/r/-/merge_requests/0 https://g/r/-/merge_requests/1 https://g/r/-/merge_requests/2 +27 MRs'
    assert CU.item_cap('W1 · ' + 'w' * 50, 20) == 'W1 · ' + 'w' * 14 + '…' and CU.item_cap('W1 · ok') == 'W1 · ok'   # checklist names within ClickUp's cap
    monkeypatch.setenv('JIRA_BASE_URL', 'https://j.example')
    monkeypatch.setattr(T, 'TYPE', 'jira')
    assert adapters.invoke('tracker', 'jira', 'create', {'list': 'J', 'name': 'N', 'description': 'd'}) == {'id': '<new>', 'url': ''}
    out = capsys.readouterr().out
    assert 'DRYRUN: POST https://j.example/rest/api/3/issue  body=' in out
    from _kit.vendors import tracker_rest as R
    assert R.prio_name('3', 'A B C D') == 'C' and R.prio_name('x', 'A') == 'x' and R.base('NOPE_ENV') == '<NOPE_ENV>'
    rows = R.tag_prune_rows('s', ['a', 'b', 'kit-x'], [], lambda t: 0 if t == 'a' else 1, lambda t: None, keep='kit-')
    assert [r['result'] for r in rows] == ['would delete', 'skipped (in use)', 'skipped (status label)']
    did = []
    monkeypatch.setattr(T, 'tr_cli', lambda exe, a: did.append(a) or '{"id": "T1", "assignees": [{"id": 7}, {"id": 123}]}')
    CU.assign({'id': 'T1', 'assignee': '123'})
    assert did[-1] == ['task', 'edit', 'T1', '--assignee', '123', '--remove-assignee', '7']   # the earlier owner comes off
    for dry, said in ((True, None), (False, 'No comments found on task T1'), (False, 'null'), (False, '')):   # a dry run reads nothing
        with monkeypatch.context() as m, contextlib.nullcontext() if dry or said else pytest.raises(RuntimeError, match='timed out or no answer'):
            m.setattr(T, 'DRY', dry)
            m.setattr(T, 'tr_cli', lambda exe, a, _s=said: _s)
            assert CU.comments({'id': 'T1'}) == []
    monkeypatch.setattr(T, 'tr_cli', lambda exe, a: "Status changed: 'Open' -> 'done'\r\n\r\n---\r\nQuick actions:\r\n  View:  clickup task view T1\r\n  JSON:  clickup task view T1 --json\r\n\nwarning: slow")
    assert CU.status({'id': 'T1', 'status': 'done'}).split('\n') == ["Status changed: 'Open' -> 'done'", 'warning: slow']   # no CLI tips after the result
    monkeypatch.setattr(T, 'tr_cli', lambda exe, a: (_ for _ in ()).throw(RuntimeError('HTTP 401 Team not authorized')))   # an unknown id, or a token without the workspace
    for team_ok, kind in ((True, T.TaskGone), (False, RuntimeError)):
        monkeypatch.setattr(CU, 'rest', lambda m, u, b, w, _ok=team_ok: {} if _ok else (_ for _ in ()).throw(RuntimeError('401')))
        with pytest.raises(RuntimeError) as ei:
            CU._cli('task', 'view', 'zz9')
        assert type(ei.value) is kind


# ---- tracker outbox on any tracker adapter
def _outbox(kit_env, monkeypatch):
    from _kit import adapters
    from _kit.paths import kit_path
    monkeypatch.setenv('KIT_NET_TRIES', '1')
    fails = {'v': 'dial tcp: lookup api.example: no such host'}

    def status(a, verb):
        if fails['v']:
            raise RuntimeError(fails['v'])
        return 'ok'
    monkeypatch.setitem(adapters.ADAPTERS.setdefault('tracker', {}), 'fake', {'status': status})
    kitfn('_kit.tracker', 'init')('fake')
    st = kitfn('_kit.tracker', 'set_status')
    from crafty.lib import task_status
    seen, sw = [], task_status.status_write
    monkeypatch.setitem(task_status._SCOPES, 'set', {})   # what this process wrote: per case
    monkeypatch.setattr(task_status, 'status_write', lambda i, s, back, was: seen.append(back) or sw(i, s, back, was))
    q = st('o/r#9', 'inTest', deployed='deploy-intest', back='the owner said so')
    res = {'queued': str(q).startswith('QUEUED') and osp.exists(kit_path('outbox'))}
    fails['v'] = ''
    s = list(kitfn('_kit.tracker', 'flush_outbox')() or [])
    res['sent'] = bool(s) and str(s[0]).startswith('SENT status o/r#9') and seen[-1] == 'the owner said so' and not osp.exists(kit_path('outbox'))
    fails['v'] = 'no issue 9 in o/r (HTTP 404)'
    task_status._SCOPES['set'].clear()
    try:
        st('o/r#9', 'inTest', deployed='deploy-intest')
        res['real'] = False
    except Exception:
        res['real'] = not osp.exists(kit_path('outbox'))
    return res


def test_outbox_cut_or_stopped_sends_each_comment_once(kit_env, monkeypatch):
    """A replay cut after its comment landed, then a stop, then a start: each comment is there once; an unreadable line is kept aside."""
    from _kit import jsonio, paths, stops
    there = []

    def comment(a, verb):
        there.append(a['text'])
        if len(there) == 2:   # the process ends here: sent, not settled
            raise KeyboardInterrupt
        return 'ok'
    monkeypatch.setitem(adapters.ADAPTERS.setdefault('tracker', {}), 'fake', {'comment': comment, 'comments': lambda a, v: [{'text': x} for x in there]})
    kitfn('_kit.tracker', 'init')('fake')
    f = paths.kit_path('outbox', create=True)
    rows = [json.dumps({'op': 'comment', 'id': 'o/r#9', 'arg': f'**note** {n}', 'at': paths.kit_stamp(), 'tries': 1}) for n in ('one', 'two', 'three')]
    jsonio.write_atomic(f, '\n'.join([rows[0], '{cut', *rows[1:]]) + '\n')
    with pytest.raises(KeyboardInterrupt):
        T.flush_outbox()
    s = stops.add_stop('all')
    assert [x.split(' comment')[0] for x in T.flush_outbox()] == ['ALREADY THERE', 'QUEUED'] and len(there) == 2
    stops.clear_stops([s['id']])
    assert [x.split()[0] for x in T.flush_outbox()] == ['SENT'] and not osp.exists(f)
    assert [x.split()[-1] for x in there] == ['one', 'two', 'three'] and jsonio.read_text(f + '.bad') == '{cut\n'
    monkeypatch.setitem(adapters.ADAPTERS['tracker']['fake'], 'comments', lambda a, v: [{'text': x, 'date': '2026-01-01 10:00'} for x in there])
    jsonio.write_atomic(f, rows[0] + '\n')   # the same words in an older round are not this comment
    assert [x.split()[0] for x in T.flush_outbox()] == ['SENT']
    now = T.tr_date(int(__import__('time').time() * 1000))   # UTC without a zone: just now in every time zone
    monkeypatch.setitem(adapters.ADAPTERS['tracker']['fake'], 'comments', lambda a, v: [{'text': x, 'date': now} for x in there])
    jsonio.write_atomic(f, rows[0] + '\n')
    assert [x.split()[0] for x in T.flush_outbox()] == ['ALREADY']


@pytest.mark.parametrize('check', ['queued', 'sent', 'real'])
def test_outbox_case_holds(kit_env, monkeypatch, check):
    assert _outbox(kit_env, monkeypatch)[check]


LOST = 'dial tcp: lookup api.example: i/o timeout'


@pytest.fixture
def fake(kit_env, monkeypatch):
    """A tracker of one task and its comments; net: the verbs that fail with `says`."""
    import types
    f = types.SimpleNamespace(net=set(), says=LOST, sent=[], there=[], task={'id': 'o/r#9', 'name': 'n', 'status': 'review', 'list': '', 'subtasks': []})

    def verb(name, do):
        def run(a, v):
            if name in f.net:
                raise RuntimeError(f.says)
            if name not in ('view', 'comments', 'url'):
                f.sent.append(name)
            return do(a)
        return run
    acts = {'view': lambda a: dict(f.task), 'status': lambda a: f.task.update(status=a['logical']) or 'ok', 'comments': lambda a: [dict(c) for c in f.there], 'url': lambda a: 'u',
            'comment': lambda a: f.there.append({'id': str(len(f.there) + 1), 'text': a['text']}) or {'id': str(len(f.there))},
            'comment-edit': lambda a: next(c for c in f.there if c['id'] == a['comment']).update(text=a['text']) or 'ok'}
    monkeypatch.setitem(adapters.ADAPTERS.setdefault('tracker', {}), 'fake', {k: verb(k, v) for k, v in acts.items()})
    T._MEMO.clear()
    T._ST.update(owner=None, me=None, statuses=None, init=False)
    kitfn('_kit.tracker', 'init')('fake')
    from crafty.lib import task_status
    monkeypatch.setitem(task_status._SCOPES, 'set', {})
    yield f
    T._ST.update(statuses=None, init=False)


def test_a_kit_comment_is_changed_later_never_posted_twice(fake):
    """Kit review N59: an edit or a list lost on the network ended in a second comment; the newest text wins, whenever it is sent."""
    T.set_comment('o/r#9', 'qa-result', 'first')
    for lost in ({'comment-edit'}, {'comment-edit', 'comments'}):
        fake.net = lost
        assert T.set_comment('o/r#9', 'qa-result', f'second {len(lost)}').startswith('QUEUED kit-comment')
    fake.net = set()
    assert [x.split()[0] for x in T.flush_outbox()] == ['SENT'] and [c['text'] for c in fake.there] == ['second 2']
    fake.net = {'comment-edit'}
    T.set_comment('o/r#9', 'qa-result', 'old')
    fake.net = set()
    T.set_comment('o/r#9', 'qa-result', 'new')
    assert T.flush_outbox() == [] and [c['text'] for c in fake.there] == ['new']


def test_a_status_is_not_written_unseen(fake):
    """N592, N413: an unread task waits in the outbox, any other read error is raised; a queued status never goes over a newer one."""
    fake.net = {'view'}
    assert T.set_status('o/r#9', 'inProgress', 'again').startswith('QUEUED') and not fake.sent
    with pytest.raises(RuntimeError, match='only after a deploy'):   # the gates are asked before it is queued
        T.set_status('o/r#9', 'inTest')
    fake.says = 'boom'
    with pytest.raises(RuntimeError, match='boom'):
        T.set_status('o/r#9', 'inProgress', 'again')
    fake.net, fake.says = set(), LOST
    assert T.flush_outbox()[0].startswith('SENT') and fake.task['status'] == 'inProgress'
    fake.net = {'status'}
    T.set_status('o/r#9', 'failedTesting', 'it fails')
    fake.net, fake.task['status'] = set(), 'closed'
    assert T.flush_outbox()[0].startswith('DROPPED status o/r#9 -> failedTesting') and fake.task['status'] == 'closed'
    fake.task['status'] = 'inProgress'
    fake.net = {'status'}
    for s in ('review', 'failedReview'):
        T.set_status('o/r#9', s, 'why')
    fake.net = set()
    assert [x.split()[0] for x in T.flush_outbox()] == ['SENT', 'SENT'] and fake.task['status'] == 'failedReview'   # the kit's own moves, in order


def test_a_status_queued_unread_is_checked_when_sent(fake, monkeypatch):
    """N413, N592: no status was seen when it was queued: the replay reads first, and takes only a usual step from there."""
    def queue(st, now, back='it fails'):
        fake.net = {'view', 'status'}
        assert T.set_status('o/r#9', st, back).startswith('QUEUED')
        assert T.flush_outbox() == [] and 'status' not in fake.sent   # still down: kept, nothing written
        fake.net, fake.task['status'] = set(), now
        out = T.flush_outbox()
        fake.sent.clear()
        return out[0]
    assert 'dropped' in queue('failedTesting', 'closed') and fake.task['status'] == 'closed'
    assert queue('failedTesting', 'inTest').startswith('SENT') and fake.task['status'] == 'failedTesting'
    hook, has = T.hook, {'review', 'inProgress'}
    monkeypatch.setattr(T, 'hook', lambda n: (lambda st, sc: [st] if st in has else []) if n == 'role_names' else hook(n))
    fake.task['list'] = 'L'
    assert queue('failedReview', 'review').startswith('SENT') and fake.task['status'] == 'inProgress'   # as a direct write does
    has.clear()
    assert queue('failedReview', 'review').startswith('DROPPED') and fake.task['status'] == 'review'


@pytest.mark.parametrize('says', ['HTTP 401 token expired', LOST])
def test_a_comment_that_fails_keeps_the_queued_one(fake, monkeypatch, says):
    """The older queued text goes only when the newer one is written or queued; a dry run touches nothing; an unread list is no empty one."""
    for heading in ('', 'Results'):
        put = lambda t: T.set_comment('o/r#9', 'qa-result', f'Results\n{t}', heading=heading)   # noqa: E731
        fake.net, fake.says, fake.there[:] = {'comment', 'comment-edit'}, LOST, []
        put('old')
        monkeypatch.setattr(T, 'DRY', True)
        with contextlib.suppress(RuntimeError):
            put('new')
        monkeypatch.setattr(T, 'DRY', False)
        fake.says = says
        if says == LOST:
            put('new')
        else:
            with pytest.raises(RuntimeError, match='401'):
                put('new')
        fake.net = set()
        assert len(T.flush_outbox()) == 1 and [c['text'].split()[-1] for c in fake.there] == ['new' if says == LOST else 'old'], heading
    fake.net, fake.there[:], fake.says = {'comment', 'comment-edit'}, [], LOST
    for run in ('A', 'B'):   # one kind, a comment per heading: both are kept
        T.set_comment('o/r#9', 'qa-findings', f'Run {run}\nseen', heading=f'Run {run}')
    fake.net = set()
    T.flush_outbox()
    assert [c['text'].split()[1] for c in fake.there] == ['A', 'B']
    fake.net = {'comment'}
    T.set_comment('o/r#9', 'qa-findings', 'Run C\nold', heading='Run C')
    fake.net, reads, comments = set(), [], adapters.ADAPTERS['tracker']['fake']['comments']

    def once(a, v):   # the network goes after the post
        reads.append(1)
        if len(reads) > 1:
            raise RuntimeError(LOST)
        return comments(a, v)
    monkeypatch.setitem(adapters.ADAPTERS['tracker']['fake'], 'comments', once)
    T.set_comment('o/r#9', 'qa-findings', 'Run C\nnew', heading='Run C')
    assert T.flush_outbox() == [] and fake.there[-1]['text'].endswith('new')
    fake.there[1:] = []
    monkeypatch.setitem(adapters.ADAPTERS['tracker']['fake'], 'comments', lambda a, v: None)
    assert T.set_comment('o/r#9', 'mrs', 'text').startswith('QUEUED') and len(fake.there) == 1


def test_a_queued_comment_is_never_lost(fake):
    """N237: a refused login keeps the row; one given up keeps its text beside the queue and says where."""
    from _kit import jsonio, paths
    fake.net = {'comment'}
    T.add_comment('o/r#9', 'three words here')
    fake.says = 'HTTP 401 token expired'
    assert T.flush_outbox()[0].startswith('QUEUED comment o/r#9') and osp.exists(paths.kit_path('outbox'))
    fake.says = 'HTTP 422 refused'
    said = T.flush_outbox()[0]
    kept = paths.kit_path('outbox') + '.gaveup'
    assert said.startswith('GAVE UP comment') and kept in said and 'three words here' in said and not osp.exists(paths.kit_path('outbox'))
    assert json.loads(jsonio.read_text(kept))['arg'] == 'three words here'


def test_an_unread_part_is_no_answer_to_the_duplicate_check(tr, monkeypatch):
    """N594: one list of two that cannot be read: the create says UNKNOWN; a status name a list does not have is no lost part."""
    tr('none')
    monkeypatch.setattr(T, 'value', lambda k, d=None: ['L1', 'L2'] if k == 'trackerLists' else d)
    said = {'L2': LOST}

    def rows(verb, a):
        if verb == 'list' and a['list'] in said:
            raise RuntimeError(said[a['list']])
        return []
    monkeypatch.setattr(T, 'tr_a', rows)
    monkeypatch.setattr(T, 'hook', lambda n, h=T.hook: (lambda st, sc: [st]) if n == 'role_names' else h(n))
    with pytest.raises(RuntimeError, match='i/o timeout'):
        T.similar_tasks('Export orders weekly')
    assert T.get_tasks('', 'review') == []   # other readers: a warning
    for says in ('Status does not exist', "The value 'in test' does not exist for the field 'status'.", 'invalid value for status', 'no matching status found', 'unknown status: x'):
        said['L2'] = says
        assert T.similar_tasks('Export orders weekly') == [], says


def test_a_write_is_sent_once_after_a_timeout(monkeypatch):
    """N593: a checklist write and an API write with 'status' in its address counted as reads and were sent up to three times."""
    from _kit import net, proc
    monkeypatch.setattr(T, 'DRY', False)
    monkeypatch.setattr(proc, 'which', lambda x: x)
    seen = {}
    monkeypatch.setattr(net, 'retry', lambda call, tries=None, connect=False: seen.update(once=connect) or proc.ExeResult(0, '{}', ''))
    for args, once in ((['task', 'checklist', 'item', 'add', 'c1', 'x'], True), (['task', 'checklist', 'add', 't', 'n'], True), (['api', '-X', 'POST', 'x/statuses/9'], True),
                       (['status', 'set', 'done', 't'], False), (['task', 'view', 't'], False), (['api', 'x/status'], False)):
        T.tr_cli('cli', args)
        assert seen['once'] is once, args


def test_failed_review_falls_back_to_in_progress(tr, monkeypatch):
    """A tracker, or this task's scope, without a failedReview status takes inProgress for the fix round; the role switched off, or a tracker
    without either status, keeps the task as it is."""
    tr('none')
    from _kit import steps
    wrote, scope, has = [], {'list': ''}, set()
    monkeypatch.setattr(T, 'get_task', lambda i, fresh=False: {'id': i, 'status': 'in review', 'subtasks': [], **scope})
    monkeypatch.setattr(T, '_set_status_raw', lambda i, s, scope='': wrote.append(s) or 'ok')
    hook0 = T.hook
    monkeypatch.setattr(T, 'hook', lambda n: (lambda st, sc: [st] if st in has else []) if n == 'role_names' else hook0(n))
    base = {'inProgress': ['in progress'], 'review': ['in review']}

    def move(statuses):
        wrote.clear()
        T._ST['statuses'] = statuses
        said = T.set_status('X1', 'failedReview')
        return wrote or [str(said)[:8]]
    assert move({**base, 'failedReview': ['changes requested']}) == ['failedReview']
    assert move(base) == move({**base, 'failedReview': None}) == ['inProgress']
    scope['list'], has = 'L1', {'inProgress'}   # the tracker has the role, this list does not
    assert move({**base, 'failedReview': ['changes requested']}) == ['inProgress']
    has = {'inProgress', 'failedReview'}
    assert move({**base, 'failedReview': ['changes requested']}) == ['failedReview']
    step0 = steps.step
    monkeypatch.setattr(steps, 'step', lambda k, *a, **kw: 'off' if k == 'steps.tracker.failedReview' else step0(k, *a, **kw))
    assert move(base) == ['SKIPPED:']
