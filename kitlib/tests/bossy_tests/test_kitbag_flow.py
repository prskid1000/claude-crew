"""kitbag flow (bossy/kitbag_flow.py): the impact pick (edited lines of a moved file, the shared prelude, hub names), pure renames.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-flow. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest

from conftest import SRC
from helpers import git


@pytest.mark.real
def test_impact_pick_counts_only_edited_lines_of_a_moved_file(tmp_path, kitbag):
    """kitbag_flow diff_u0: a renamed file, or one copied behind a forwarder at its old path, changes only its edited lines."""
    fl, r = kitbag.plugin('flow'), str(tmp_path)
    g = lambda *a: git(r, *a).stdout
    body = ''.join(f'line {i} of a body long enough to stay similar\n' for i in range(40))
    for n in ('a.py', 'b.py'):
        (tmp_path / n).write_text(body, encoding='utf-8')
    g('init', '-q')
    g('add', '-A')
    g('commit', '-qm', 'base')
    mb = g('rev-parse', 'HEAD').strip()
    (tmp_path / 'lib').mkdir()
    g('mv', 'a.py', 'lib/a.py')
    (tmp_path / 'lib' / 'b.py').write_text(body.replace('line 7 of', 'line seven of'), encoding='utf-8')
    (tmp_path / 'b.py').write_text('forwarder\n', encoding='utf-8')
    g('add', '-A')
    assert fl.renamed_from(r, mb, 'lib/a.py') == 'a.py' and fl.hunk_lines(r, mb, 'lib/a.py') == []
    assert fl.renamed_from(r, mb, 'lib/b.py') == 'b.py' and fl.hunk_lines(r, mb, 'lib/b.py') == [8]


def test_prelude_picks_the_areas_of_every_workflow_carrying_it(monkeypatch, kitbag):
    """A change to the shared prelude picks the areas of every workflow that bundles it."""
    fl, sc = kitbag.plugin('flow'), kitbag.plugin('scaffold')
    monkeypatch.setattr(sc, 'bundle_sources', lambda kit, files=None: {'workflows/b.js': ['workflows/b/p1-m.js'], 'workflows/t.js': []})
    orig, by = fl.pick_areas, {'workflows/b.js': ['buildy', 'shared'], 'workflows/t.js': ['tidy']}
    monkeypatch.setattr(fl, 'pick_areas', lambda kit, data, texts, path, mb, r=None, stable=None, cover=True:
                        orig(kit, data, texts, path, mb, r, stable, cover) if path == sc.SHARED else (by[path], [f'{path}: x']))
    areas, why = fl.pick_areas(SRC, {}, {}, sc.SHARED, 'HEAD')
    assert areas == ['buildy', 'shared', 'tidy'] and why[0] == f'{sc.SHARED}: shared by 2 workflow(s)'


def test_hub_pick_skips_nested_helpers_and_short_names_unless_alone(monkeypatch, kitbag):
    """pick_areas over kitTests.maxAreas: a changed line names its outermost function, never a nested helper; a name under 5
    characters counts only when no other changed part names an area."""
    fl, f = kitbag.plugin('flow'), 'kitlib/x/js_tdz.py'
    monkeypatch.setattr(fl, 'kit_param', lambda k: 2)
    monkeypatch.setattr(fl, 'pointer_edit', lambda *a: None)
    monkeypatch.setattr(fl, 'hunk_lines', lambda *a: [3, 21])
    nodes = [['check_tdz()', 'fn', 0, 1, 0, '', 10], ['walk()', 'fn', 0, 2, 0, '', 5], ['run()', 'fn', 0, 20, 0, '', 25]]
    t = lambda *src: {f: '', **{f'kitlib/tests/core/test_{n}.py': s for n, s in zip(('alpha', 'beta', 'gamma'), src)}}
    pick = lambda texts: fl.pick_areas(SRC, {'nodes': nodes, 'files': [{'id': f}], 'edges': []}, texts, f, 'HEAD', {'areas': ['alpha', 'beta', 'gamma']}, cover=False)[0]
    assert pick(t('walk(x)\n', 'run(y)\n', 'check_tdz(z)\n')) == ['gamma']
    assert pick(t('walk(x)\n', 'run(y)\n', '')) == ['beta']
    assert pick(t('walk(x)\n', 'run(y)\n', "[py, 'js_tdz.py', 'selftest']\n")) == ['beta', 'gamma']   # the file's own selftest rides any change


@pytest.mark.real
def test_gap_counts_a_pure_function_rename_as_renamed(tmp_path, kitbag):
    """kitbag_flow diff_renames / rename_lines: a def renamed with the same signature and its call sites are rename lines (no new
    test asked); a line that also changes logic, or a def whose signature changed, is not."""
    fl, r = kitbag.plugin('flow'), str(tmp_path)
    g = lambda *a: git(r, *a).stdout
    (tmp_path / 'm.py').write_text('def invoke_shell(cmd, log=None):\n    return cmd\n\n\ndef keep(a):\n    return a\n', encoding='utf-8')
    (tmp_path / 'c.py').write_text('import m\nx = m.invoke_shell("a")\ny = m.invoke_shell("b") + 1\nz = "m:invoke_shell_x"\n', encoding='utf-8')
    g('init', '-q')
    g('add', '-A')
    g('commit', '-qm', 'base')
    mb = g('rev-parse', 'HEAD').strip()
    (tmp_path / 'm.py').write_text('def run_shell(cmd, log=None):\n    return cmd\n\n\ndef kept(a, b=0):\n    return a\n', encoding='utf-8')
    (tmp_path / 'c.py').write_text('import m\nx = m.run_shell("a")\ny = m.run_shell("b") + 2\nz = "m:invoke_shell_x"\n', encoding='utf-8')
    rn = fl.diff_renames(r, mb, ['m.py', 'c.py'])
    assert rn == {'invoke_shell': 'run_shell'}   # keep -> kept changed its signature: not a rename
    assert fl.rename_lines(fl.diff_u0(r, mb, 'm.py'), rn) == {1}
    assert fl.rename_lines(fl.diff_u0(r, mb, 'c.py'), rn) == {2}   # line 3 also changes + 1 -> + 2
    assert fl.rename_lines(fl.diff_u0(r, mb, 'c.py'), {}) == set()
    (tmp_path / 'm.py').write_text('def run_shell(cmd, log=None):\n    return cmd + 1\n\n\ndef keep(a):\n    return a\n', encoding='utf-8')
    assert fl.diff_renames(r, mb, ['m.py']) == {}   # same signature, new body: new logic under a new name, no rename
    # a by-name lookup made a direct call: same target (verb_name or name), the rest equal
    lk = "@@ -1,3 +1,4 @@\n-    x = fn('a.b:Get-KitPauseFlags')(1)\n-    y = fn(f'{m}:Close-KitStalePauses')()\n-    z = fn('a.b:Get-KitPauseFlags')(2)\n" \
         "+    from a import b as sr\n+    x = sr.pause_flags(1)\n+    y = sr.close_stale_pauses()\n+    z = sr.other_flags(2)\n"
    assert fl.rename_lines(lk, {}) == {2, 3}   # the import line and a different target (other_flags) are not renames
    assert fl.ps_snake('Get-KitPauseFlags') == 'get_pause_flags'
