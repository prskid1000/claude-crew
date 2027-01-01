"""task_items and tracker_verb (kitlib/crafty/lib/task_items.py, tracker_verb.py): the task spec merge, new task keys by product name, tracker statuses.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area task-items. Exit codes: pytest's (0 pass, 1 a test failed)."""
import contextlib, io, json, os, re

import pytest

from helpers import _patch_all, kitfn


def test_task_spec_merge():
    """A spec merge leaves the stored spec as read, keeps entries without a key and merges docs by key."""
    merge = kitfn('crafty.lib.task_items', 'merge_task_spec')
    o0 = {'items': [{'code': 'A1', 'desc': 'old'}], 'docs': {'spec': 'https://d/s'}}
    mg = merge(o0, {'items': [{'code': 'A1', 'desc': 'new'}, {'desc': 'no code'}], 'docs': {'testing-doc': 'https://d/t'}})
    assert o0['items'][0]['desc'] == 'old' and mg['items'][0]['desc'] == 'new' and len(mg['items']) == 2 and mg['items'][1]['desc'] == 'no code'
    assert mg['docs'] == {'spec': 'https://d/s', 'testing-doc': 'https://d/t'} and o0['docs'] == {'spec': 'https://d/s'}
    assert merge(mg, {'docs': {'spec': ''}})['docs'] == {'spec': '', 'testing-doc': 'https://d/t'}


def test_tracker_statuses(kit_env, monkeypatch):
    """tracker statuses a,b,c: one line per task read; a task the tracker fails on is left out."""
    import _kit.tracker
    monkeypatch.setenv('KIT_TRACKER_TYPE', 'none')

    def get_task(i, fresh=False):
        if i == 'b':
            raise RuntimeError('down')
        return {'status': f'st {i}'}
    _patch_all(monkeypatch, _kit.tracker, 'get_task', get_task)
    with contextlib.redirect_stdout(io.StringIO()) as buf, contextlib.redirect_stderr(io.StringIO()):
        kitfn('crafty.lib.tracker_verb', 'tracker_')('statuses', 'a,b,c')
    assert [re.sub(r' \d{4}-\d\d-\d\dT\S+ ', ' ', x) for x in buf.getvalue().splitlines()] == ['a st a', 'c st c']


def test_tracker_dry_run_and_unknown_id(kit_env, monkeypatch, capsys):
    """-DryRun stores nothing in the task index; an id the tracker does not know ends a wait and a view with an error."""
    import _kit.tracker as T
    from crafty.lib import task_files as tf, tracker_verb as tv
    monkeypatch.setenv('KIT_TRACKER_TYPE', 'none')
    monkeypatch.setenv('KIT_POLL_MS', '1')
    _patch_all(monkeypatch, T, 'get_task', lambda i, fresh=False: {'id': i, 'name': '', 'status': ''})
    assert tv.tracker_('wait', 'Z9', 'done') == 1 and 'no such task' in capsys.readouterr().err
    with pytest.raises(tv.Stop, match='Z9 not found'):
        tv.tracker_('view', 'Z9')
    stored = []
    monkeypatch.setattr(tf, 'update_task_index', lambda *a: stored.append(a))
    for dry in (True, False):
        monkeypatch.setattr(T, 'DRY', dry)
        tf.set_task_order('Z9', [], '')
        assert bool(stored) == (not dry)


def test_new_task_key_product_name(kit_env):
    """A product given by name (-Product shop) maps to its naming.products code; a code stays as is."""
    from crafty.lib import task_items as ti
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ti, 'setting', lambda k, d=None: {'WS': 'Web Shop', 'BL': 'Blog'} if k == 'naming.products' else d)
        assert ti.new_task_key('x', '', 'web shop-PRC', True) == 'WS-PRC-000'
        assert ti.new_task_key('x', '', 'BL-PRC', True) == 'BL-PRC-000'


def test_create_names_the_made_task_when_a_checklist_call_fails(kit_env, monkeypatch):
    from _kit import jsonio, paths, tracker
    from crafty.lib import task_items as ti, tracker_verb as tv
    monkeypatch.setattr(tv, 'spec_gaps', lambda sp: [])
    monkeypatch.setattr(tv, 'task_render', lambda sp, task='': {'name': 'N', 'description': 'D', 'items': [{'code': 'A-1'}], 'decisions': []})
    monkeypatch.setattr(tv, '_prose', lambda t: [])
    monkeypatch.setattr(ti, 'set_spec_key', lambda sp, task: None)
    monkeypatch.setattr(ti, 'assert_code', lambda *a, **k: None)
    monkeypatch.setattr(ti, 'kept_name', lambda task, spec, name, key: name)
    monkeypatch.setattr(tracker, 'new_task', lambda *a, **k: {'id': 'NEW1'})

    def refuse(*a, **k):
        raise RuntimeError('HTTP 400')
    monkeypatch.setattr(ti, 'set_task_checklist', refuse)
    with pytest.raises(RuntimeError, match=r'NEW1 WAS created.*HTTP 400.*tracker update NEW1 -Spec'):
        tv.publish_task_spec({'title': 't', 'proseOk': 'x'})
    assert jsonio.read_state(paths.task_file('NEW1'))['spec'] == {'title': 't'}
    monkeypatch.setattr(tracker, 'DRY', True)
    monkeypatch.setattr(tracker, 'new_task', lambda *a, **k: {'id': 'NEW2'})
    with pytest.raises(RuntimeError, match='NEW2 WAS created'):
        tv.publish_task_spec({'title': 't'})
    assert not (jsonio.read_state(paths.task_file('NEW2')) or {}).get('spec')
    monkeypatch.setattr(tracker, 'clear_memo', lambda i: None)
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'description': ''})
    monkeypatch.setattr(tracker, 'set_name', lambda *a: None)
    monkeypatch.setattr(tracker, 'set_description', lambda *a, **k: None)
    with pytest.raises(RuntimeError, match=r'^tracker: OLD1.s text was written.*HTTP 400'):   # an update's failure never says it was created
        tv.publish_task_spec({'title': 't'}, task='OLD1')


@pytest.fixture
def live_text(kit_env, monkeypatch):
    """A made-up tracker in a dict: a text is stored as ClickUp gives it back (other bullets, escapes, a bare URL as a link)."""
    from _kit import tracker
    from crafty.lib import task_items as ti, tracker_verb as tv
    store, calls = {}, []
    store['calls'] = calls
    monkeypatch.setenv('KIT_TRACKER_TYPE', 'none')
    monkeypatch.setattr(tv, '_prose', lambda t: [])
    monkeypatch.setattr(ti, 'set_spec_key', lambda sp, task: None)
    monkeypatch.setattr(ti, 'kept_name', lambda task, spec, name, key: name)
    monkeypatch.setattr(ti, 'set_task_checklist', lambda *a, **k: None)
    monkeypatch.setattr(ti, 'update_parent_items', lambda *a, **k: '')
    monkeypatch.setattr(ti, 'move_task', lambda *a: None)   # no tracker behind this fake
    for f in ('clear_memo', 'set_name', 'set_assignee'):
        monkeypatch.setattr(tracker, f, lambda *a, f=f: calls.append(f))
    monkeypatch.setattr(tracker, 'status_is', lambda *a: False)
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: calls.append('get_task') or {'id': i, 'name': f'N {i}', 'description': store.get(i, '')})

    def write(i, text, resolved=False):
        store[i] = re.sub(r'(?m)(?<![(\[])(https://\S+)', r'[\1](\1)', re.sub(r'(?m)^- ', '* ', text)).replace('A_1', 'A\\_1')
    monkeypatch.setattr(tracker, 'set_description', write)
    monkeypatch.setattr(tracker, 'new_task', lambda ls, name, text, *a, **k: write('NEW', text) or {'id': 'NEW'})
    return store


def test_a_spec_update_keeps_what_a_person_wrote(live_text):
    """A note, a corrected line and a picture outlive a spec update and a group; a line both change: nothing is written."""
    from crafty.lib import task_items as ti, tracker_verb as tv
    spec = {'title': 'Export', 'problem': 'The total is wrong.', 'goal': 'A right total.', 'items': [{'code': 'A_1', 'desc': 'read the file'}, {'code': 'A-2', 'desc': 'add the total'}],
            'acceptance': ['the total has 2 decimals', 'a file without rows says so'], 'links': ['https://h/a'], 'proseOk': 'x'}
    task = tv.publish_task_spec(spec)['id']
    first = live_text[task]
    tv.publish_task_spec({'items': [{'code': 'A-2', 'desc': 'add the total per day'}]}, task=task)
    assert live_text[task] == first.replace('add the total', 'add the total per day')   # nobody edited: as rendered
    edited = live_text[task].replace('the total has 2 decimals', 'the total has 3 decimals').replace('* a file without', '* checked with Ann\n* a file without') + '\n\n![screen](https://h/p.png)\nAsk Bob first.'
    live_text[task] = edited
    tv.publish_task_spec({'items': [{'code': 'A_1', 'desc': 'read the csv file'}, {'code': 'A-3', 'desc': 'log it'}]}, task=task)
    got = live_text[task]
    assert all(x in got for x in ('3 decimals', 'checked with Ann', '![screen](https://h/p.png)\nAsk Bob first.', 'read the csv file', 'A-3', 'total per day')) and '2 decimals' not in got, got
    assert got.count('a file without rows says so') == got.count('https://h/a](') == 1, got
    said = ti.task_group(task, ['T-9'], None)
    grouped = live_text[task]
    assert all(x in grouped for x in ('3 decimals', 'checked with Ann', 'Ask Bob first.', 'T-9')), (said, grouped)
    with pytest.raises(RuntimeError, match=r'nothing written.*3 decimals.*into the spec'):
        tv.publish_task_spec({'acceptance': ['the total has 4 decimals', 'a file without rows says so']}, task=task)
    assert live_text[task] == grouped
    tv.publish_task_spec({'acceptance': ['the total has 3 decimals', 'a file without rows says so']}, task=task)   # the way out: his wording in the spec
    assert live_text[task] == grouped


def test_a_spec_update_keeps_work_added_later(live_text):
    """tracker scope -Add: an item with an id and a free-text scope both outlive every later spec update, a new item at the end too."""
    from crafty.lib import tracker_verb as tv
    task = tv.publish_task_spec({'title': 'Export', 'problem': 'The total is wrong.', 'goal': 'A right total.', 'items': [{'code': 'A-1', 'desc': 'read the file'}, {'code': 'A-2', 'desc': 'add the total'}],
                                 'acceptance': ['two decimals'], 'proseOk': 'x'})['id']
    tv.add_scope(task, ['QA1 the export is broken'])
    tv.add_scope(task, 'also cover the PDF export')
    for upd in ({'items': [{'code': 'A-1', 'desc': 'read the csv'}]}, {'items': [{'code': 'A-2', 'desc': 'add the day total'}]}, {'items': [{'code': 'A-3', 'desc': 'log it'}]}, {'acceptance': ['three decimals']}):
        tv.publish_task_spec(upd, task=task)
        assert all(live_text[task].count(x) == 1 for x in ('QA1 the export is broken', 'also cover the PDF export')), (upd, live_text[task])
    assert all(x in live_text[task] for x in ('read the csv', 'add the day total', 'log it', 'three decimals')), live_text[task]


def test_a_keyed_defect_keeps_what_a_person_wrote(live_text, monkeypatch, capsys):
    from _kit import tracker
    from crafty.lib import tracker_verb as tv
    say = lambda text: (tv.tracker_('create', '-Key', 'watch-dev-x', '-Name', '[Bug] x', '-Description', text), capsys.readouterr().out)[1]
    monkeypatch.setattr(tracker, 'url', lambda i: f'https://h/{i}')
    say('Seen 1 time.\n\nTrace: a')
    live_text['NEW'] += '\n\nBob looks at it.'
    say('Seen 2 times.\n\nTrace: a')
    assert live_text['NEW'] == 'Seen 2 times.\n\nTrace: a\n\nBob looks at it.'
    live_text['NEW'] = live_text['NEW'].replace('Seen 2 times.', 'Seen 2 times, by Ann.')
    was = live_text['NEW']
    assert 'by Ann' in say('Seen 3 times.\n\nTrace: a') and live_text['NEW'] == was


def test_force_names_every_line_it_drops_and_a_refusal_changes_nothing(live_text, monkeypatch, capsys, tmp_path):
    """Both routes: a clashing line and a note elsewhere are named and replaced, the kit's section stays; a refused call renames and assigns nothing."""
    from _kit import tracker
    from _kit.cli import Stop
    from crafty.lib.tracker_verb import kit_path, read_state, write_state
    from crafty.lib import tracker_verb as tv
    calls, sec = live_text['calls'], '<!-- kit:mrs -->\nMR !7\n<!-- /kit:mrs -->'
    say = lambda *a: (tv.tracker_(*a), capsys.readouterr())[1]
    monkeypatch.setattr(tracker, 'url', lambda i: f'https://h/{i}')
    keyed = lambda text, *a: say('create', '-Key', 'watch-dev-y', '-Name', '[Bug] y', '-Description', text, *a).out
    keyed('Seen 1 time.\n\nTrace: a')
    live_text['NEW'] = f'{sec}\n\nSeen 9 times.\n\nTrace: a\n\nAsk Bob first.'
    calls.clear()
    out = keyed('Seen 2 times.\n\nTrace: a')
    assert 'Seen 9 times.' in out and 'Ask Bob first.' in out and calls.index('clear_memo') < calls.index('get_task') and 'set_name' not in calls, (out, calls)
    out = keyed('Seen 2 times.\n\nTrace: a', '-Force')
    assert 'replaced' in out and 'Ask Bob first.' in out and live_text['NEW'] == f'{sec}\n\nSeen 2 times.\n\nTrace: a', (out, live_text['NEW'])
    keyed('Seen 2 times.\n\nTrace: a')   # the kit's own section is no line of a person, with no record of the text either
    kf = os.path.join(kit_path('published'), 'watch-dev-y_task.json')
    write_state(kf, {k: v for k, v in read_state(kf).items() if k != 'text'})
    assert 'textKept' not in keyed('Seen 2 times.\n\nTrace: a')
    spec = {'title': 'Export', 'problem': 'The total is wrong.', 'goal': 'A right total.', 'items': [{'code': 'A-1', 'desc': 'read it'}, {'code': 'A-2', 'desc': 'add it'}], 'acceptance': ['2 decimals'], 'proseOk': 'x'}
    task = tv.publish_task_spec(spec)['id']
    live_text[task] = was = f"{sec}\n\n{live_text[task].replace('A right total.', 'A total per day.')}\n\nAsk Bob first."
    (tmp_path / 's.json').write_text(json.dumps({'goal': 'A total per week.', 'proseOk': 'x'}), encoding='utf-8')
    calls.clear()
    with pytest.raises(Stop, match='nothing written.*A total per day.*Ask Bob first'):
        say('update', task, '-Spec', str(tmp_path / 's.json'), '-Assignee', 'bob')
    assert live_text[task] == was and 'get_task' in calls and not {'set_name', 'set_assignee'} & set(calls) and calls.index('clear_memo') < calls.index('get_task'), calls
    tv.publish_task_spec({'goal': 'A total per week.'}, task=task, force=True)
    err = capsys.readouterr().err
    assert 'A total per day.' in err and 'Ask Bob first.' in err and sec in live_text[task] and 'per week' in live_text[task], (err, live_text[task])
    lost = tracker.lost_lines
    assert lost('', '\n'.join(f'l{i}' for i in range(11)), '', []).endswith('l7 (+3 more)') and lost('', 'x' * 201, '', []).endswith('x...')
    assert lost('a\nb', 'a\nBob', 'c', ['x']) == lost('b', 'c\nBob', 'c', ['x']) == 'Bob' and lost('a\nb', 'a', 'a\nc', ['a deleted line']) == 'a deleted line'


def test_text_nobody_can_place_is_never_overwritten(live_text, monkeypatch, capsys):
    """An identifier he corrected, a line he took out or that both add, a text of unknown origin, his doc link: kept once, or nothing is written and it says so."""
    from _kit import tracker
    from _kit.jsonio import update_task_index
    from crafty.lib import process_gates, tracker_verb as tv
    from bossy.lib import task_rollup
    assert tracker.merge_text('read A_1\ngo', 'read A1\ngo', 'read A_1\ngo on') == ('read A1\ngo on', [])
    assert tracker.merge_text('read init.py\ngo', 'read __init__.py\ngo', 'read init.py\ngo on') == ('read __init__.py\ngo on', []) and tracker.line_key('**a** _b_ *c*') == 'a b c'
    assert tracker.merge_text('a\nb\nc', 'a\nc', 'b\na\nc') == (None, ['b'])
    assert tracker.merge_text('a\nz', 'a\nh\nz', 'a\nh\nf\nz') == ('a\nh\nf\nz', [])
    assert tracker.merge_text(None, 'old\na', 'a\nb') == (None, ['old']) and tracker.merge_text(None, 'a', 'a\nb') == ('a\nb', [])
    live_text['T'] = 'Written by Ann.'
    spec = {'title': 'Export', 'problem': 'The total is wrong.', 'goal': 'A right total.', 'items': [{'code': 'A-1', 'desc': 'read it'}, {'code': 'A-2', 'desc': 'add it'}],
            'acceptance': ['2 decimals'], 'proseOk': 'x'}
    with pytest.raises(RuntimeError, match='no record of who wrote.*Written by Ann.*-Force'):
        tv.publish_task_spec(spec, task='T')
    assert live_text['T'] == 'Written by Ann.'
    tv.publish_task_spec(spec, task='T', force=True)
    assert 'Ann' not in live_text['T'] and 'A right total.' in live_text['T']
    monkeypatch.setattr(process_gates, 'process_docs', lambda **k: [{'key': 'plan', 'label': 'Plan'}, {'key': 'design', 'label': 'Design'}])
    live_text['T'] = '**Plan:** https://h/mine\n\n**Design:** https://h/same\n\n' + live_text['T'] + '\n\nPlan: Ann checks it Friday'
    update_task_index('T', lambda x: x.pop('specText'))   # a task of before the record
    task_rollup.forget_items('T', 'A-1')
    tv.publish_task_spec({'goal': 'A right sum.', 'proseOk': 'x'}, task='T')
    assert all(x in live_text['T'] for x in ('https://h/mine', 'Ann checks it Friday', 'A right sum.')) and 'A-1' not in live_text['T'], live_text['T']
    assert 'own link' not in capsys.readouterr().err   # kept, so not named
    tv.publish_task_spec({'docs': {'plan': 'https://h/kit', 'design': 'https://h/same'}, 'proseOk': 'x'}, task='T')
    err = capsys.readouterr().err
    assert 'https://h/mine' in err and 'https://h/same' not in err and 'https://h/kit' in live_text['T'] and 'https://h/mine' not in live_text['T'], (err, live_text['T'])
    tv.publish_task_spec({'docs': {'plan': 'https://h/kit2'}, 'proseOk': 'x'}, task='T')
    assert 'own link' not in capsys.readouterr().err and 'https://h/kit2' in live_text['T'], live_text['T']   # the kit's own old link


def test_one_bug_per_key_whichever_command_opened_it(live_text, monkeypatch, capsys):
    """N356: tracker create -Key and tracker bug -Key find each other's task, in any list state and under any title; create never writes over the other's text."""
    from _kit import tracker
    from _kit.ask_bugs import key_file
    from crafty.lib import tracker_verb as tv
    said, made, new = [], [], tracker.new_task
    monkeypatch.setattr(tracker, 'url', lambda i: f'https://h/{i}')
    monkeypatch.setattr(tracker, 'set_comment', lambda *a: said.append(a))
    monkeypatch.setattr(tracker, 'get_tasks', lambda *a: [])   # the list shows no such title
    monkeypatch.setattr(tracker, 'new_task', lambda *a, **k: made.append(a[1]) or new(*a, **k))
    create = lambda key, text, *a: (tv.tracker_('create', '-Key', key, '-Name', f'[Bug] {text[:9]}', '-Description', text, *a), json.loads(capsys.readouterr().out))[1]
    bug = lambda key, md: tracker.add_ask_bug('', key, f'{md[:9]} again', '', [{'label': 'D', 'sig': [], 'md': md, 'group': ''}], 'L1', top=True)
    create('watch-dev-a', 'Seen 1 time.')
    assert bug('watch-dev-a', 'saw it')['action'] == 'appended' and len(made) == 1 and all(x in live_text['NEW'] for x in ('Seen 1 time.', 'saw it')), (made, live_text['NEW'])
    bug('watch-dev-b', 'saw that')
    was = live_text['NEW']
    got = create('watch-dev-b', 'Seen 2 times.')
    assert got['reused'] and 'comment' in got['textKept'] and len(made) == 2 and live_text['NEW'] == was and said[-1][0] == 'NEW' and said[-1][2] == 'Seen 2 times.', (got, made, said)
    create('watch-dev-b', 'Seen 3 times.', '-Force')
    assert live_text['NEW'] == was and len(made) == 2   # -Force drops lines of a text create wrote, never the other command's section
    for n, key in enumerate(('watch-prod-GET /api/x/', 'watch-' + 'k' * 90, 'watch-' + 'k' * 300), 3):   # a key `tracker bug` cleans or shortens in its section
        create(key, 'Seen 1 time.')
        assert bug(key, 'saw it')['action'] == 'appended' and len(made) == n, key
    del made[2:]
    os.remove(key_file('watch-dev-b'))   # opened on another machine: found by its mark, then known here too
    live_text['NEW'] = was
    with monkeypatch.context() as mp:
        mp.setattr(tracker, 'get_tasks', lambda *a: [{'id': 'NEW', 'name': '[Bug] saw that again'}])
        assert bug('watch-dev-b', 'saw that')['id'] == 'NEW'
    assert create('watch-dev-b', 'Seen 4 times.')['reused'] and len(made) == 2
    monkeypatch.setattr(tracker, 'status_is', lambda *a: True)   # closed: a new one
    assert bug('watch-dev-b', 'saw it anew')['action'] == 'created' and len(made) == 3
    monkeypatch.setattr(tracker, 'DRY', True)
    bug('watch-dev-c', 'dry')
    monkeypatch.setattr(tracker, 'DRY', False)
    assert not os.path.exists(key_file('watch-dev-c')) and os.path.exists(key_file('watch-dev-b'))


def test_a_keyed_text_is_recorded_only_when_written(live_text, monkeypatch, capsys):
    """tracker create -Key and tracker bug -Key: a dry run records nothing; text of unknown origin stays; the bug's new text then goes into a comment."""
    from _kit import tracker
    from _kit.jsonio import read_state, update_task_index, write_state
    from _kit.paths import kit_path
    from crafty.lib import tracker_verb as tv
    say = lambda text, *a: (tv.tracker_('create', '-Key', 'watch-dev-y', '-Name', '[Bug] y', '-Description', text, *a), capsys.readouterr().out)[1]
    monkeypatch.setattr(tracker, 'url', lambda i: f'https://h/{i}')
    say('Seen 1 time.')
    rec = kit_path('published') + '/watch-dev-y_task.json'
    say('Seen 9 times.', '-DryRun')
    assert read_state(rec)['text'] == 'Seen 1 time.'
    write_state(rec, {k: v for k, v in read_state(rec).items() if k != 'text'})
    live_text['NEW'] = was = 'Seen 1 time.\n\nBob looks at it.'
    assert 'Bob' in say('Seen 2 times.') and live_text['NEW'] == was
    assert 'textKept' not in say('Seen 2 times.', '-Force') and live_text['NEW'] == 'Seen 2 times.'
    said = []
    monkeypatch.setattr(tracker, 'set_comment', lambda *a: said.append(a))
    monkeypatch.setattr(tracker, 'bug_collector', lambda t: True)
    monkeypatch.setattr(tracker, 'get_tasks', lambda *a: [{'id': i, 'name': '[Bug] z'} for i in live_text if i == 'NEW'])
    bug = lambda md: tracker.add_ask_bug('', 'watch-z', 'z', '', [{'label': 'D', 'sig': [], 'md': md, 'group': ''}], 'L1', top=True)
    live_text.clear()
    bug('saw one')
    live_text['NEW'] += '\n\nBob looks at it.'
    assert 'textKept' not in bug('saw two') and all(x in live_text['NEW'] for x in ('saw two', 'Bob looks')) and 'saw one' not in live_text['NEW'], live_text['NEW']
    update_task_index('NEW', lambda x: x.pop('bugText'))
    was = live_text['NEW']
    kept = bug('saw three')['textKept']
    assert 'no record' in kept and 'Bob looks' in kept and live_text['NEW'] == was and 'saw three' in said[0][2]


def test_a_spec_written_meanwhile_stays(live_text, monkeypatch):
    """Another writer's item, stored while this run talks to the tracker, outlives the update and the group."""
    from _kit import jsonio, paths, tracker
    from crafty.lib import task_items as ti, tracker_verb as tv
    spec = {'title': 'Export', 'problem': 'The total is wrong.', 'goal': 'A right total.', 'items': [{'code': 'A-1', 'desc': 'read the file'}],
            'acceptance': ['a total shows'], 'proseOk': 'x'}
    task = tv.publish_task_spec(spec)['id']

    def add(code):
        ti.update_task_index(task, lambda x: x['spec']['items'].append({'code': code, 'desc': code}))
    stored = lambda: [i.get('code') for i in jsonio.read_state(paths.task_file(task))['spec']['items']]
    write = tracker.set_description
    monkeypatch.setattr(tracker, 'set_description', lambda *a, **k: (write(*a, **k), add('B-1')))
    tv.publish_task_spec({'items': [{'code': 'A-2', 'desc': 'add the total'}]}, task=task)
    assert {'A-1', 'A-2', 'B-1'} <= set(stored())
    monkeypatch.setattr(tracker, 'set_description', write)
    get = tracker.get_task
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: (add('B-2') if i == 'T-9' else None) or get(i, fresh))
    monkeypatch.setattr(ti, 'move_task', lambda *a: None)
    ti.task_group(task, ['T-9'], None)
    assert 'B-2' in stored()


def test_a_waits_on_link_can_be_taken_off(kit_env, monkeypatch):
    """N166: off removes the native link and the description line; the other links stay; a link the tracker keeps is named."""
    import _kit.tracker as T
    from crafty.lib import task_files as tf
    links, desc = ['A', 'B', 'S'], ['Text\n\n<!-- kit:order -->\n**Waits on:** B\n<!-- /kit:order -->']

    def tr_a(verb, a):
        links[:] = [x for x in links if x == 'S' or x not in (a.get('off') or [])]
        return list(links)
    monkeypatch.setattr(T, 'tr_can', lambda c: c == 'dependencies')
    monkeypatch.setattr(T, 'tr_a', tr_a)
    _patch_all(monkeypatch, T, 'get_task', lambda i, fresh=False: {'id': i, 'name': 'n', 'description': desc[-1]})
    monkeypatch.setattr(T, 'set_description', lambda i, d: desc.append(d))
    out = tf.set_task_order('T1', [], '', ['B', 'S'])
    assert links == ['A', 'S'] and tf.task_waits_on('T1')['waitsOn'] == ['A', 'S'] and 'Waits on' not in desc[-1] and desc[-1].startswith('Text')
    assert out.endswith('remove by hand in the tracker: S'), out
    assert "not linked: #9 (it waits on: A, S)" in tf.set_task_order('T1', [], '', ['#9'])


def test_clickup_takes_a_dependency_off(monkeypatch):
    from _kit.vendors import tracker_clickup as CU
    sent = []
    monkeypatch.setattr(CU.T, 'DRY', False)
    monkeypatch.setattr(CU, '_view_json', lambda i: {'dependencies': [{'task_id': 'T1', 'depends_on': 'A'}, {'task_id': 'T1', 'depends_on': 'B'}]})
    monkeypatch.setattr(CU, 'rest', lambda m, u, b, w: sent.append((m, u.split('/task/')[1])))
    assert CU.dependencies({'id': 'T1', 'on': [], 'off': ['B', 'X']}) == ['A'] and sent == [('DELETE', 'T1/dependency?depends_on=B')], sent


def test_order_apply_passes_the_links_to_take_off(monkeypatch, tmp_path):
    from crafty.lib import task_items as ti, tracker_verb
    got, f = [], tmp_path / 'o.json'
    f.write_text('{"tasks": [{"task": "T1", "off": ["B"]}]}', encoding='utf-8')
    monkeypatch.setattr(ti, 'set_task_order', lambda *a: got.append(a) or '')
    monkeypatch.setattr(ti, 'task_order', lambda p: {})
    tracker_verb.tracker_('order', 'P', '-Apply', str(f), '-Json')
    assert got == [('T1', [], '', ['B'])], got


def test_item_holds_reads_the_tracked_hold_texts(kit_env, monkeypatch):
    """item_holds: a named item is held with the rest of its entry as the reason, an entry of another task or item holds nothing here, one the
    items' words name holds that item, one nothing matches holds the task, a planned area not done is not delivered."""
    from bossy.lib import outcomes
    holds = kitfn('crafty.lib.task_items', 'item_holds')
    monkeypatch.setattr(outcomes, 'planned_areas', lambda task, since=None: ['web'])
    items = [{'id': 'A1', 'desc': 'export the report'}, {'id': 'A2', 'desc': 'web screen', 'area': 'web'}, {'id': 'A3', 'desc': 'mail the report'}]
    own = lambda text: {'T1': {'task': 'T1', 'holdPromotion': text}}
    for tracking, want in (
            (own('deferred items: A1 waits for the vendor'), {'A1': 'held: waits for the vendor', 'A2': 'not delivered: web'}),
            (own('deferred items: export / report, T9-2 later, X-2 (a, b)'), {'A1': 'held: export / report', 'A2': 'not delivered: web'}),
            (own('deferred items: the audit'), {'A2': 'not delivered: web', '': 'held: the audit'}),
            ({'T9': {'task': 'T9', 'holdPromotion': 'deferred items: A3 with T1'}}, {'A3': 'held: with T1'}),
            ({'T9': {'task': 'T9', 'done': True, 'holdPromotion': 'A3'}}, {})):
        assert holds('T1', items, tracking) == want, tracking
