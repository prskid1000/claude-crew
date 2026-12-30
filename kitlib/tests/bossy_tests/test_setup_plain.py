"""bossy setup without -Check / -Size / ... (port of bossy.py Invoke-Setup, bossy/lib/setup.py) on a temp kit; no real setup, no host calls.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area setup-plain. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json
import os
import os.path as osp
import re
import subprocess
import sys

import pytest


@pytest.mark.smoke
@pytest.mark.real   # the area's smoke: bossy.py setup as a child process on a kit copy
def test_plain_setup_not_a_clone(run, kit):
    r = run('bossy', 'setup')
    assert r.returncode == 0, r.stderr
    assert 'is not a git clone' in r.stderr
    assert 'to do: skills/crafty/kit.local.json is missing' in r.stdout
    assert r.stdout.rstrip().endswith('kit ready.')
    assert not osp.exists(osp.join(kit, 'skills', 'crafty', 'kit.local.json'))


@pytest.mark.smoke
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


@pytest.mark.smoke
@pytest.mark.real
def test_allow_keeps_own_entries(run, kit):
    sl = osp.join(kit, 'settings.local.json')
    kp = str(kit).replace('\\', '/')
    own = [f'PowerShell(python "{kit}{osp.sep}skills{osp.sep}old{osp.sep}x.py" -Password hunter2)', 'Bash(.claude/kitlib/gone.py;TOKEN=hunter2)', 'Bash(.claude/skills/gone?token=hunter2)',   # unused
           f'Bash(python {kp}/kitlib/crafty/crafty.py *)', 'Bash(python ~/.claude/skills/mine/run.py)', 'PowerShell(python C:/Users/me/.claude/skills/mine/x.py *)']   # in use, the person's own skills
    with open(sl, 'w', encoding='utf-8') as fh:
        json.dump({'permissions': {'allow': ['Bash(own *)', 'PowerShell(python *.claude\\skills\\*)', 'PowerShell(python3 *.claude/skills/*)', *own]}}, fh)   # 2 and 3: the kit's old shapes
    r = run('bossy', 'setup', '-Allow')
    assert r.returncode == 0, r.stderr
    allow = json.loads(open(sl, encoding='utf-8').read())['permissions']['allow']
    assert allow[0] == 'Bash(own *)' and [a for a in allow if '.claude' in a] == own, allow
    left = 'left: 3 own rule(s) that look unused, yours to drop: skills/old/x.py, kitlib/gone.py, skills/gone\n'   # the path, never the rule's arguments
    assert 'dropped 2 unused: PowerShell(python *' in r.stdout and r.stdout.endswith(left), r.stdout
    assert run('bossy', 'setup', '-Allow').stdout == f'allow: settings.local.json unchanged; {left}'


@pytest.mark.smoke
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


def test_a_long_exclude_list_takes_few_git_calls(monkeypatch):
    """A landing stopped 2026-12-30: one git call per line of a 402-line list ran over the 120 s of test_exclude_block on a full machine."""
    from bossy.lib import setup
    calls = []
    monkeypatch.setattr(setup.proc, 'git_out', lambda kit, *a: calls.append(a) or ' '.join(x for x in a if x in ('--exclude=AGENTS.md', '--exclude=x*')))
    lines = [f'/gone{i}' for i in range(400)]
    assert setup.hiding_lines('k', lines) == [] and len(calls) == 1
    assert setup.hiding_lines('k', ['x*', *lines, 'AGENTS.md']) == ['x*', 'AGENTS.md'] and len(calls) < 40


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


def test_template_blanks_secrets_rewrites_paths_and_drops_owner_keys():
    """setup -Template: secret keys, Bearer values and user:pass URLs blanked (env: / secret: refs kept); repos root, worktree roots
    and another user's home rewritten; a drive path left over is an ask; models.local dropped puts the models on cloud."""
    from bossy.lib.setup_check import convert_template
    t = {'reposRoot': 'D:/Old', 'worktreeRoots': ['D:/Old/wt'], 'gitHostApi': {'token': 'abc'}, 'hooks': {'header': 'Bearer xyz'},
         'remote': 'https://u:p@h/x.git', 'ref': 'env:MY_TOKEN', 'path': 'D:\\Old\\repo\\a', 'home': 'C:/Users/alice/.ssh', 'other': 'E:/elsewhere',
         'secrets': ['s1', 'env:S2'], 'orgTerms': ['tokenish'], 'models': {'local': {'port': 1}, 'runOn': {'chat': 'local'}, 'mode': 'local'}}
    lg = convert_template(t, 'E:\\New\\', 'C:/Users/bob')
    assert (lg['paths'], lg['ask'], lg['secrets']) == (4, ['other'], ['gitHostApi.token', 'hooks.header', 'remote', 'secrets.[0]'])
    assert 'models.local' in lg['dropped'] and t['models'] == {'runOn': {'chat': 'cloud'}, 'mode': 'cloud'}
    assert (t['reposRoot'], t['worktreeRoots'], t['path'], t['home'], t['ref'], t['secrets'], t['orgTerms']) == (
        'E:/New', ['E:/New/wt'], 'E:/New/repo/a', 'C:/Users/bob/.ssh', 'env:MY_TOKEN', ['', 'env:S2'], ['tokenish'])


def test_size_plan_phone_gb_reads_the_merged_key():
    """size_plan on a template config: gate.kindGB.emulator, else its _renamed old key devices.phoneGB, sizes phone lanes."""
    from bossy.lib.setup_check import size_plan
    mc = {'ramGB': 64, 'freeGB': 500}
    why = lambda c: next(r['why'] for r in size_plan({'devices': {'type': 'android'}, **c}, mc, 'machine64')['rows'] if r['key'] == 'swarm.config.json lanes')
    assert '6 GB a phone' in why({'devices': {'type': 'android', 'phoneGB': 6}}) and '5 GB a phone' in why({'gate': {'kindGB': {'emulator': 5}}})


def test_backup_files_leave_out_a_file_named_nul(tmp_path, monkeypatch):
    """Windows reads its full path as the null device: relpath raised, no backup at all."""
    import os, types
    from _kit import config
    from bossy.lib import setup_check
    (tmp_path / 'skills' / 'own').mkdir(parents=True)
    (tmp_path / '.state').mkdir()
    for f in ('skills/own/a.json', '.state/b.json'):
        (tmp_path / f).write_text('{}', encoding='utf-8')
    (tmp_path / 'cfg.json').write_text(json.dumps({'localOnly': ['skills/own']}), encoding='utf-8')
    monkeypatch.setattr(setup_check, '_root', lambda: str(tmp_path))
    monkeypatch.setattr(config.conf(), 'config_file', str(tmp_path / 'cfg.json'))
    for f in ('org/.git/HEAD', 'org/x.local.json', 'old.bak/x.local.json', 'sub/.state/y.local.json'):   # another repo, a backup folder: left out
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text('{}', encoding='utf-8')
    monkeypatch.setattr(setup_check.proc, 'git', lambda *a, input='', **k: types.SimpleNamespace(code=0, out=input))   # check-ignore: every name is ignored
    nul = lambda walk: lambda d: ((p, ds, [*fs, 'nul']) for p, ds, fs in walk(d))   # as a walk lists such a file; a real one would outlive pytest's cleanup
    monkeypatch.setattr(setup_check.os, 'walk', nul(os.walk))
    monkeypatch.setattr(setup_check.os_, 'walk', nul(setup_check.os_.walk))
    assert setup_check.backup_files() == ['skills/own/a.json', 'sub/.state/y.local.json', '.state/b.json']


def test_restore_keeps_newer_files_and_refuses_paths_outside_the_kit(tmp_path, monkeypatch):
    import shutil, zipfile
    from bossy.lib import setup_check
    kit, src = tmp_path / 'kit', tmp_path / 'b.zip'
    (kit / 'skills').mkdir(parents=True)
    (kit / 'skills' / 'new.json').write_text('disk', encoding='utf-8')   # written now: newer than the 2020 backup entry
    with zipfile.ZipFile(src, 'w') as z:
        for name in ('skills/x.local.json', 'skills/new.json'):
            z.writestr(zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0)), 'backup')
    monkeypatch.setattr(setup_check, '_root', lambda: str(kit))
    monkeypatch.setattr(setup_check.params, 'param', lambda key, default=None, context='': default)
    monkeypatch.setattr(setup_check, 'open_backup', lambda p: shutil.copyfile(p, tmp_path / 'open.zip'))
    assert setup_check.restore_local(str(src)) == 1
    assert (kit / 'skills' / 'x.local.json').read_text() == 'backup' and (kit / 'skills' / 'new.json').read_text() == 'disk'
    assert setup_check.restore_local(str(src), force=True) == 0 and (kit / 'skills' / 'new.json').read_text() == 'backup'
    with zipfile.ZipFile(src, 'w') as z:
        z.writestr('../evil.txt', 'x')
    with pytest.raises(ValueError, match='unsafe path in backup: ../evil.txt'):
        setup_check.restore_local(str(src))
    assert not (tmp_path / 'evil.txt').exists() and not (tmp_path / 'open.zip').exists()


def test_python_version_and_packages_named(monkeypatch):
    """One lowest Python in code, README, SETUP and the check, an older one stops at once; setup -Check knows every package the kit
    imports and names one that is not there, and RAM that is not known sizes nothing."""
    import importlib.util
    import _kit
    from bossy.lib import setup_check as sc
    root = osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__)))))
    text = lambda f: open(osp.join(root, f), encoding='utf-8-sig').read()
    low = 'Python %d.%d+' % _kit.PY_MIN
    for f in ('README.md', 'SETUP.md'):
        assert set(re.findall(r'Python \d+\.\d+\+', text(f))) == {low}, f
    spec = importlib.util.spec_from_file_location('kit_old', osp.join(root, 'kitlib', '_kit', '__init__.py'))
    with monkeypatch.context() as mp, pytest.raises(SystemExit, match=re.escape(f'the kit needs {low}, this is 3.11')):
        mp.setattr(sys, 'version_info', (3, 11, 9))
        spec.loader.exec_module(importlib.util.module_from_spec(spec))

    named = {n.lower() for v in sc.PACKAGES.values() for n in v} | {'pywin32'}   # listed on Windows only
    pip = {'PIL': 'pillow', 'yaml': 'pyyaml', 'cv2': 'opencv-python', 'win32com': 'pywin32', 'packaging': 'pytest'}   # packaging comes with pytest
    files = [osp.join(d, f) for d, ds, fs in os.walk(osp.join(root, 'kitlib')) if ds.sort() is None and 'node_modules' not in d for f in fs if f.endswith('.py')]
    own = {osp.splitext(osp.basename(f))[0] for f in files} | {osp.basename(osp.dirname(f)) for f in files} | set(sys.stdlib_module_names)
    used = {m for f in files for m in re.findall(r'(?m)^ *(?:from +(?=\w[\w.]* +import )|import +(?=\w[\w.]*(?: as \w+)? *(?:$|#|,)))(\w+)', open(f, encoding='utf-8-sig').read()) if m not in own}
    assert 'psutil' in used and not {m for m in used if pip.get(m, m).lower() not in named}, used

    def version(name):
        if name in gone:
            raise sc.importlib.metadata.PackageNotFoundError(name)
        return '1'
    monkeypatch.setattr(sc.importlib.metadata, 'version', version)
    monkeypatch.setattr(sc, 'setup_machine_info', lambda machine='': {'ramGB': 0.0, 'cores': 8, 'gpu': '', 'vramGB': 0.0, 'freeGB': 500.0})
    monkeypatch.setattr(sc, '_cfg_merged', lambda kit: {'localEnv': {'envs': {'shop': {}}}})
    monkeypatch.setattr(sc, '_root', lambda: root)
    for gone, state in ((['psutil', 'Pillow'], 'MISSING'), (['Pillow'], 'WARN'), ([], 'PASS')):
        rows = {i['id']: (i['status'], i['what'], i['fix']) for i in sc.setup_items((1, 5), quick=True)}
        assert rows['L1.packages'][0] == state and all(n in ' '.join(rows['L1.packages'][1:]) for n in gone), rows['L1.packages']
        assert rows['L5.size'][0] == 'WARN' and 'psutil' in rows['L5.size'][2]
    with pytest.raises(ValueError, match='pip install psutil'):
        sc.setup_size()
