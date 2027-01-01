"""crafty lint_changed.py flat_cfg_dir: eslint runs where the nearest eslint.config.* sits; none up to the root (a legacy
.eslintrc) -> the package's own cwd with ESLINT_USE_FLAT_CONFIG=false; 40 files a tool call; code no linter covers is named; lib/py_names.py reports pyflakes' undefined names only.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area lint-changed. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os.path as osp

from helpers import kit_import_path

kit_import_path('crafty')
import lint_changed as L  # noqa: E402


def test_py_names_keeps_undefined_names_only(tmp_path):
    import pytest
    pytest.importorskip('pyflakes', reason='never here: no pyflakes')
    from crafty.lib import py_names
    (tmp_path / 'a.py').write_text('import os\n\n\ndef f():\n    return genie.run()\n', encoding='utf-8')   # os unused: not reported
    hits = py_names.pyflakes_names(py_names.py_files([str(tmp_path)]))
    assert len(hits) == 1 and "undefined name 'genie'" in hits[0]


def test_flat_cfg_dir_nearest_config_else_legacy_cwd(tmp_path):
    app = tmp_path / 'packages' / 'app'
    (app / 'src').mkdir(parents=True)
    (tmp_path / 'packages' / 'lib' / 'src').mkdir(parents=True)
    (app / 'eslint.config.mjs').write_text('export default []', encoding='utf-8')   # ref-ok: an eslint fixture file name
    (tmp_path / '.eslintrc.json').write_text('{}', encoding='utf-8')
    root = str(tmp_path)
    assert osp.normpath(L.flat_cfg_dir(root, 'packages/app/src/a.ts', root)) == str(app)
    assert L.flat_cfg_dir(root, 'packages/lib/src/b.ts', 'CWD') == 'CWD'   # legacy config only: the package cwd


def test_eslint_chunks_calls_and_legacy_config_env(tmp_path, monkeypatch):
    (tmp_path / 'old').mkdir()
    (tmp_path / 'new').mkdir()
    (tmp_path / 'new' / 'eslint.config.js').write_text('module.exports = []', encoding='utf-8')
    calls = []
    monkeypatch.setattr(L, 'by_package', lambda root, rels, pkg: [{'bin': 'eslint.js', 'cwd': str(tmp_path), 'files': rels}])
    monkeypatch.setattr(L, 'run', lambda args, cwd, ms, env=None: calls.append((len(args) - 4, (env or {}).get('ESLINT_USE_FLAT_CONFIG'))) or (0, '[]', '', None))
    rels = [f'old/f{i}.ts' for i in range(85)] + ['new/a.ts']
    assert L.eslint(str(tmp_path), rels, 1000) == []
    assert sorted(calls) == [(1, None), (5, 'false'), (40, 'false'), (40, 'false')], calls   # 40 per call; .eslintrc-only folders run legacy


def test_custom_chunks_and_unlinted_names_code_without_a_linter(tmp_path, monkeypatch):
    runs = []

    class R:
        communicate = staticmethod(lambda timeout=None: (b'', b''))
    from _kit import proc
    monkeypatch.setattr(L, 'WIN', True)
    monkeypatch.setattr(proc, 'spawn_hidden', lambda cmd, **kw: runs.append(cmd.count('"') // 2) or R())
    row = {'lint': [{'glob': '**/*.java', 'run': 'pmd {files}'}]}
    rels = [f'src/A{i}.java' for i in range(45)] + ['tool.py', 'README.md', 'web/a.ts']
    assert L.custom(str(tmp_path), rels, row, 1000) == [] and runs == [40, 5]
    assert L.unlinted(str(tmp_path), rels, row) == ['tool.py', 'web/a.ts']   # docs never count; no eslint above web/a.ts
    assert L.unlinted(str(tmp_path), rels, None)[:1] == ['src/A0.java']
    monkeypatch.setattr(L, 'DEADLINE', 0)   # the hook's deadline ran out: no tool starts, each is "not run" (a crash, never a finding)
    runs.clear()
    out = L.custom(str(tmp_path), rels, row, 1000)
    assert runs == [] and len(out) == 2 and all(f['crash'] and 'deadline' in f['msg'] for f in out)
    assert L.run(['node', 'x'], str(tmp_path), 1000)[0] is None and L.git(str(tmp_path), ['status']) == ''


def test_a_base_that_is_no_commit_is_no_pass_and_a_spaced_name_is_seen(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(L, 'top_of', lambda d: {'root': str(tmp_path), 'linked': True})
    monkeypatch.setattr(L, 'git', lambda root, a: '')
    assert L.main(['--dir', str(tmp_path), '--base', 'origin/nosuch']) == 3 and 'is no commit here' in capsys.readouterr().out
    monkeypatch.setattr(L, 'git', lambda root, a: '+++ b/my file.py\t\n@@ -1 +1,2 @@\n' if a[0] == 'diff' else 'my file.py\n')
    assert L.on_changed(L.changed_lines(str(tmp_path), 'HEAD', ['my file.py']), 'my file.py', 2)


def test_hook_warn_mode_sends_context_not_a_block(tmp_path, monkeypatch, capsys):
    import io, json, sys
    from _kit import steps
    (tmp_path / 'a.ts').write_text('x', encoding='utf-8')
    monkeypatch.setattr(steps, 'step', lambda k, *a, **kw: 'warn')
    monkeypatch.setattr(L, 'top_of', lambda d: {'root': str(tmp_path), 'linked': True})
    monkeypatch.setattr(L, 'roomy', lambda: True)
    monkeypatch.setattr(L, 'DEADLINE', None)   # main sets it: restored after
    monkeypatch.setattr(L, 'lint', lambda *a: [{'file': 'a.ts', 'line': 1, 'msg': 'error x'}])
    hook = {'tool_name': 'Edit', 'cwd': str(tmp_path), 'tool_input': {'file_path': 'a.ts'}}
    monkeypatch.setattr(sys, 'stdin', type('S', (), {'buffer': io.BytesIO(json.dumps(hook).encode())})())
    assert L.main([]) == 0
    out = json.loads(capsys.readouterr().out)
    assert 'decision' not in out and 'a.ts:1 error x' in out['hookSpecificOutput']['additionalContext']


def test_names_come_on_stdin_and_a_silent_git_is_no_pass(tmp_path, monkeypatch, capsys):
    import io
    from types import SimpleNamespace as NS
    monkeypatch.setattr(L, 'top_of', lambda d: {'root': str(tmp_path), 'linked': True})
    monkeypatch.setattr(L, 'roomy', lambda: True)
    monkeypatch.setattr(L, 'UNREAD', [])
    monkeypatch.setattr(L.sys, 'stdin', NS(buffer=io.BytesIO('a b.py\ncaf\u00e9.py\n'.encode('utf-8'))))
    monkeypatch.setattr(L, 'unlinted', lambda *a: [])
    got = []
    monkeypatch.setattr(L, 'lint', lambda root, rels, base, hook: got.extend(rels) or [])
    real = L.git
    monkeypatch.setattr(L, 'git', lambda d, a: 'sha')
    assert L.main(['--dir', str(tmp_path), '--base', 'main', '--files', '-']) == 0 and got == ['a b.py', 'caf\u00e9.py']
    monkeypatch.setattr(L, 'lint', lambda root, rels, base, hook: real(str(tmp_path / 'no'), ['diff', 'x']) and [])
    assert L.main(['--dir', str(tmp_path), '--base', 'main', 'a.py']) == 3 and 'git did not answer (diff)' in capsys.readouterr().out
    L.UNREAD.clear()
    monkeypatch.setattr(L, 'lint', lambda root, rels, base, hook: real(str(tmp_path / 'no'), ['rev-parse', '--git-common-dir']) and [])   # the repo's own lint row unread
    assert L.main(['--dir', str(tmp_path), '--base', 'main', 'a.py']) == 3 and 'git did not answer (rev-parse)' in capsys.readouterr().out


def test_a_late_tool_rests_and_the_hook_says_it_once(tmp_path, monkeypatch, capsys):
    import io, json, sys
    (tmp_path / 'a.ts').write_text('x', encoding='utf-8')
    monkeypatch.setattr(L, 'top_of', lambda d: {'root': str(tmp_path), 'linked': True})
    monkeypatch.setattr(L, 'roomy', lambda: True)
    monkeypatch.setattr(L, 'DEADLINE', None)
    rows, ran = {}, []
    monkeypatch.setattr(L, 'resting', lambda root, what, now=0.0: rows.setdefault(what, now) if not now else rows.__setitem__(what, now) or now)
    for f in ('eslint', 'prettier', 'custom'):
        monkeypatch.setattr(L, f, lambda *a, f=f: ran.append(f) or [])
    monkeypatch.setattr(L, 'changed_lines', lambda *a: {})
    monkeypatch.setattr(L, 'HOOK_SEC', 1)   # the limit is then 0: every tool is late
    L.lint(str(tmp_path), ['a.ts'], 'HEAD', True)
    assert rows.get('late eslint'), rows
    rows.clear(), ran.clear()
    monkeypatch.setattr(L, 'HOOK_SEC', 60)
    monkeypatch.setattr(L, 'DEADLINE', None)
    rows['late eslint'] = L.time.time()
    hook = {'tool_name': 'Edit', 'cwd': str(tmp_path), 'tool_input': {'file_path': 'a.ts'}}
    said = []
    for _ in range(2):
        monkeypatch.setattr(sys, 'stdin', type('S', (), {'buffer': io.BytesIO(json.dumps(hook).encode())})())
        assert L.main([]) == 0
        said.append(capsys.readouterr().out)
    assert 'eslint ran out of time' in said[0] and 'NOT linted' in said[0] and said[1] == '' and 'eslint' not in ran
    rows.clear()
    rows['late eslint'] = L.time.time()
    assert L.lint(str(tmp_path), ['a.json'], 'HEAD', True) == []   # eslint never lints it: no word of its rest
