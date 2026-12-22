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
