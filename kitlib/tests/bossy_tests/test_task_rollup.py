"""task rollup (bossy/lib/task_rollup.py): find_parents skips QA [Bug] parents for delivery, a missing -From is refused, track links -Task writes only with -Apply. Usage: python -X utf8 kitlib/tests/kit_tests.py --area task-rollup. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest

from _kit import cli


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
    from crafty.lib import task_items
    synced = []
    monkeypatch.setattr(task_items, 'sync_tracker_parent', lambda parent_id='', reopen=False, dry_run=False, **kw: synced.append((parent_id, dry_run)) or (f'{parent_id} -> in progress' if parent_id == 'P1' else ''))
    assert task_rollup.status_sweep(task='P1') == ['WOULD SET P1 -> in progress', 'track rollup -Status: 1 parent(s) read, 1 to change (dry run: add -Apply)']
    assert task_rollup.status_sweep(task='P2', apply=True) == ['track rollup -Status: 1 parent(s) read, 0 changed'] and synced[-1] == ('P2', False)
    with pytest.raises(cli.Stop):
        task_rollup.status_sweep()
