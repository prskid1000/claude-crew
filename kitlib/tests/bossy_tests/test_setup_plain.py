"""bossy setup without -Check / -Size / ... (port of bossy.py Invoke-Setup, bossy/lib/setup.py) on a temp kit; no real setup, no host calls.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area setup-plain. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json
import os.path as osp
import subprocess

import pytest


@pytest.mark.real   # the area's smoke: bossy.py setup as a child process on a kit copy
def test_plain_setup_not_a_clone(run, kit):
    r = run('bossy', 'setup')
    assert r.returncode == 0, r.stderr
    assert 'is not a git clone' in r.stderr
    assert 'to do: skills/crafty/kit.local.json is missing' in r.stdout
    assert r.stdout.rstrip().endswith('kit ready.')
    assert not osp.exists(osp.join(kit, 'skills', 'crafty', 'kit.local.json'))


@pytest.mark.real
def test_write_local_and_quiet(run, kit, tmp_path):
    (tmp_path / 'home' / 'org').mkdir(parents=True, exist_ok=True)   # the run fixture's KIT_ORG_DIR
    (tmp_path / 'home' / 'org' / 'kit.org.json').write_text(json.dumps({'gitHost': 'git.org.example', 'configVersion': 5}), encoding='utf-8')
    r = run('bossy', 'setup', '-WriteLocal', '-Quiet')
    assert r.returncode == 0 and r.stdout == '', r.stdout + r.stderr
    cfg = json.loads(open(osp.join(kit, 'skills', 'crafty', 'kit.local.json'), encoding='utf-8').read())
    assert '_manifest' not in cfg and 'localFiles' not in cfg and '_readme' not in cfg and 'commitStyle' not in cfg   # docs and null samples stay out
    assert 'gitHost' not in cfg and cfg['configVersion'] == 5   # an org-set key is not copied; the file's version always is
    from bossy.lib.setup import prune   # a key the org layer sets is never copied: it would hide the org value
    ex = {'a': {'b': 1, 'c': 2, '_readme': 'x'}, 'd': [], 'e': {'f': None}, 'g': {}, 'h': None}
    assert prune(ex, {'a': {'b': 5}, 'd': ['o']}) == {'a': {'c': 2}, 'g': {}}


@pytest.mark.real
def test_allow_keeps_own_entries(run, kit):
    sl = osp.join(kit, 'settings.local.json')
    with open(sl, 'w', encoding='utf-8') as fh:
        json.dump({'permissions': {'allow': ['Bash(own *)']}}, fh)
    r = run('bossy', 'setup', '-Allow')
    assert r.returncode == 0, r.stderr
    allow = json.loads(open(sl, encoding='utf-8').read())['permissions']['allow']
    assert allow[0] == 'Bash(own *)' and len(allow) > 1
    assert run('bossy', 'setup', '-Allow').stdout == ''   # unchanged: no line


@pytest.mark.real
def test_exclude_block(run, kit):
    subprocess.run(['git', '-C', kit, 'init', '-q'], check=True, capture_output=True)
    with open(osp.join(kit, 'skills', 'crafty', 'kit.local.json'), 'w', encoding='utf-8') as fh:
        json.dump({'localOnly': ['skills/secret', 'rules\\x.md']}, fh)
    r = run('bossy', 'setup', '-Exclude')
    assert r.returncode == 0, r.stderr
    assert 'excluded 2 localOnly path(s)' in r.stdout
    ex = open(osp.join(kit, '.git', 'info', 'exclude'), encoding='utf-8').read()
    assert '/skills/secret\n/rules/x.md\n# <<< kit localOnly' in ex
    assert 'excluded' not in run('bossy', 'setup', '-Exclude').stdout   # second run: same file
    subprocess.run(['git', '-C', kit, 'add', 'AGENTS.md'], check=True, capture_output=True)   # a line hiding a tracked file is dropped, the rest kept
    with open(osp.join(kit, '.git', 'info', 'exclude'), 'w', encoding='utf-8') as fh:
        fh.write('*.tmp\n' + ''.join(f'/gone{i}\n' for i in range(400)) + '!AGENTS.md\nAGENTS.md\n')
    assert 'dropped .git/info/exclude line(s) hiding tracked files: AGENTS.md' in run('bossy', 'setup', '-Exclude').stdout
    ex = open(osp.join(kit, '.git', 'info', 'exclude'), encoding='utf-8').read()
    assert '\nAGENTS.md\n' not in ex and '!AGENTS.md\n' in ex and '/gone399\n' in ex


def test_check_reads_every_layer(tmp_path, monkeypatch):
    from _kit import config, paths
    from bossy.lib.setup_check import _cfg_merged
    sc = tmp_path / 'skills' / 'crafty'
    sc.mkdir(parents=True)
    (sc / 'kit.local.json').write_text(json.dumps({'a': 1}), encoding='utf-8')
    (sc / 'kit.personal.local.json').write_text(json.dumps({'b': 2}), encoding='utf-8')
    (tmp_path / 'org').mkdir()
    (tmp_path / 'org' / 'kit.org.json').write_text(json.dumps({'a': 0, 'c': 3, '_locks': {'a': 1}}), encoding='utf-8')
    monkeypatch.setattr(paths, 'KIT_DIR', str(tmp_path))
    monkeypatch.delenv('KIT_ORG_DIR', raising=False)
    config.reload()
    try:
        cfg = _cfg_merged(str(tmp_path))
        assert (cfg['a'], cfg['b'], cfg['c']) == (0, 2, 3)   # personal layer read, the org lock wins
        (sc / 'kit.local.json').write_text('{}', encoding='utf-8')
        assert not _cfg_merged(str(tmp_path))   # no machine config: L0.config MISSING
    finally:
        config.reload()


def test_real_python(tmp_path):
    from bossy.lib.setup_check import real_python
    store = tmp_path / 'WindowsApps'
    store.mkdir()
    assert not real_python(str(store / 'python.exe'))   # the stub: no package folder
    (store / 'PythonSoftwareFoundation.Python.3.12_x').mkdir()
    assert real_python(str(store / 'python.exe'))
    assert real_python(r'C:\Users\x\.pyenv\pyenv-win\versions\3.12.1\python.EXE')
    assert real_python('/usr/bin/python')
    assert not real_python(None)
    assert not real_python(r'C:\Users\x\.pyenv\pyenv-win\shims\python.BAT')
    assert not real_python(r'C:\Users\x\AppData\Local\Microsoft\WindowsApps\python.exe')


def test_ide_ignore_missing():   # L3.ideIgnore: IDE diagnostics on agent files reach the session as context
    from bossy.lib.setup_check import ide_ignore_missing
    assert len(ide_ignore_missing(None, '.claude')) == 3   # no file
    assert ide_ignore_missing('{\n // jsonc\n "python.analysis.ignore": ["**/.claude/.runtime/**", "**/.kit-worktrees/**", "**/.worktrees/**"]}', '.claude') == []
    assert ide_ignore_missing('{"python.analysis.ignore": ["**/.worktrees/**"], "x": ["**/.kit-worktrees/**"]}', '.claude') == ['**/.claude/.runtime/**', '**/.kit-worktrees/**']
