"""task_items and tracker_verb (kitlib/crafty/lib/task_items.py, tracker_verb.py): the task spec merge, new task keys by product name, tracker statuses.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area task-items. Exit codes: pytest's (0 pass, 1 a test failed)."""
import contextlib, io, re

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
    with pytest.raises(RuntimeError, match='^HTTP 400'):   # an update's failure never says it was created
        tv.publish_task_spec({'title': 't'}, task='OLD1')
