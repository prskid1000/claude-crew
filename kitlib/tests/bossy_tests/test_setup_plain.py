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
    assert r.returncode == 1, r.stderr   # a script that goes on after it must see that the kit is not ready
    assert 'is not a git clone' in r.stderr
    assert 'to do: skills/crafty/kit.local.json is missing' in r.stdout
    last = r.stdout.rstrip().splitlines()[-1]
    assert last.startswith('kit not ready: ') and 'skills/crafty/kit.local.json is missing' in last and 'kit ready.' not in r.stdout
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
    with monkeypatch.context() as mp, pytest.raises(RuntimeError, match=re.escape(f'the kit needs {low}, this is 3.11')):
        mp.setattr(sys, 'version_info', (3, 11, 9))
        spec.loader.exec_module(importlib.util.module_from_spec(spec))

    named = {n.lower() for v in sc.PACKAGES.values() for n in v} | {'pywin32'}   # listed on Windows only
    pip = {**{v: k for k, v in sc.IMPORTS.items()}, 'packaging': 'pytest'}   # packaging comes with pytest
    files = [osp.join(d, f) for d, ds, fs in os.walk(osp.join(root, 'kitlib')) if ds.sort() is None and 'node_modules' not in d for f in fs if f.endswith('.py')]
    own = {osp.splitext(osp.basename(f))[0] for f in files} | {osp.basename(osp.dirname(f)) for f in files} | set(sys.stdlib_module_names)
    used = {m for f in files for m in re.findall(r'(?m)^ *(?:from +(?=\w[\w.]* +import )|import +(?=\w[\w.]*(?: as \w+)? *(?:$|#|,)))(\w+)', open(f, encoding='utf-8-sig').read()) if m not in own}
    assert 'psutil' in used and not {m for m in used if pip.get(m, m).lower() not in named}, used

    find = importlib.util.find_spec
    monkeypatch.setattr(sc.importlib.util, 'find_spec', lambda n, *a: (None if pip.get(n, n) in gone else True) if pip.get(n, n).lower() in named else find(n, *a))
    monkeypatch.setattr(sc, 'setup_machine_info', lambda machine='': {'ramGB': 0.0, 'cores': 8, 'gpu': '', 'vramGB': 0.0, 'freeGB': 500.0})
    monkeypatch.setattr(sc, '_cfg_merged', lambda kit: {'localEnv': {'envs': {'shop': {}}}})
    monkeypatch.setattr(sc, '_root', lambda: root)
    for gone, state in ((['psutil', 'Pillow'], 'MISSING'), (['Pillow'], 'WARN'), ([], 'PASS')):
        rows = {i['id']: (i['status'], i['what'], i['fix']) for i in sc.setup_items((1, 5), quick=True)}
        assert rows['L1.packages'][0] == state and all(n in ' '.join(rows['L1.packages'][1:]) for n in gone), rows['L1.packages']
        assert rows['L5.size'][0] == 'WARN' and 'psutil' in rows['L5.size'][2]
    with pytest.raises(ValueError, match='pip install psutil'):
        sc.setup_size()


@pytest.fixture
def fake_tasks(kit_env, monkeypatch):
    """A made-up OS scheduler in a live clone: tasks {name: command}, calls [(verb, name)], bad = what a run answers."""
    from types import SimpleNamespace
    from bossy.lib import os_timer as ot
    os.makedirs(osp.join(ot.paths.KIT_DIR, '.git'))
    f = SimpleNamespace(ot=ot, tasks={}, calls=[], bad='')

    def invoke(kind, ad, verb, a):
        if verb == 'names':
            return ['another task', *f.tasks]
        if verb == 'status':
            return {'installed': a['name'] in f.tasks, 'state': 'Ready', 'every': 5, 'command': f.tasks.get(a['name'], '')}
        f.calls.append((verb, a['name']))
        if verb == 'install':
            f.tasks[a['name']] = a['command']
        elif verb == 'uninstall':
            f.tasks.pop(a['name'], None)
        return f.bad if verb == 'run' else None
    monkeypatch.setattr(ot, 'adapter_name', lambda: 'windows')
    monkeypatch.setattr(ot.adapters, 'invoke', invoke)
    return f


def test_os_beat_plain_name_and_change_over(fake_tasks, monkeypatch):
    from _kit import jsonio
    ot, new = fake_tasks.ot, 'claude-crew-heartbeat'
    assert ot.beat_args(5)['name'] == new
    coded, stored = f'{new}-0a1b2c3d', f'{new}-ffff0000'
    before = {'installed': True, 'gate': 'tick-py', 'minutes': 5, 'name': stored, 'lastTick': ot.paths.kit_stamp()}
    jsonio.write_state(ot.beat_file(), before)
    fake_tasks.tasks.update({coded: 'x', stored: 'x'})
    assert ot.check_row()[0] == 'WARN' and coded in ot.check_row()[1]
    fake_tasks.bad = 'last result 1'
    assert 'UNKNOWN' in ot.change_over() and set(fake_tasks.tasks) == {coded, stored} and ot.read_beat()['name'] == before['name']   # a bad new task goes, the old ones stay
    fake_tasks.tasks[new] = 'x'   # a change-over cut in the middle: the plain task was there
    assert 'did not run well' in ot.set_beat(True, 5) and set(fake_tasks.tasks) == {new, coded, stored}
    del fake_tasks.tasks[new]
    fake_tasks.bad = ''
    fake_tasks.calls.clear()
    for st in ({**before, 'gate': ''}, before):   # from before tick.py too
        jsonio.write_state(ot.beat_file(), st)
        assert stored in ot.os_beat_health() and not fake_tasks.calls   # the session start only says it: it has 6 s
    from bossy.lib import kit_admin
    for name in ('mark_shells', 'set_bash_python'):
        monkeypatch.setattr(kit_admin, name, lambda: None)
    monkeypatch.setattr(kit_admin, '_git', lambda *x, **k: None)
    kit_admin.health(fetch=True)   # the async start hook does it
    assert fake_tasks.calls == [('install', new), ('run', new)] + [('uninstall', n) for n in (coded, stored)] and set(fake_tasks.tasks) == {new}
    assert ot.read_beat()['name'] == new and ot.os_beat_health() is None and ot.change_over() == '' and ot.check_row()[0] == 'PASS' and new in ot.check_row()[1]


@pytest.mark.parametrize('said, bad', [('exit 1: serve ensure failed: OSError: no port', True), ('RESTART FAILED: new code', True), ('UP http://x', False), ('idle: nothing runs', False)])
def test_os_beat_a_tick_that_fails_is_told(fake_tasks, said, bad):
    from _kit import jsonio
    ot = fake_tasks.ot
    ot.set_beat(True, 5)
    jsonio.write_state(ot.beat_file(), {**ot.read_beat(), 'lastTick': ot.paths.kit_stamp(), 'result': said})
    assert (ot.check_row()[0] == 'WARN' and said in ot.check_row()[1] and said in str(ot.os_beat_health())) is bad
    assert bad or ot.check_row()[0] == 'PASS' and ot.os_beat_health() is None


def test_os_beat_setup_twice_and_removed_on_purpose(fake_tasks, monkeypatch):
    ot = fake_tasks.ot
    assert 'installed' in ot.setup_line() and fake_tasks.calls == [('install', 'claude-crew-heartbeat')]
    state = open(ot.beat_file(), encoding='utf-8').read()
    assert 'unchanged' in ot.setup_line() and len(fake_tasks.calls) == 1 and open(ot.beat_file(), encoding='utf-8').read() == state
    assert 'every 10 min' in ot.set_beat(True, 10)   # another interval is a change
    fake_tasks.tasks['claude-crew-heartbeat-0a1b2c3d'] = 'x'
    monkeypatch.setattr(ot, 'adapter_name', lambda: 'none')   # switched off in the settings, the task still there
    assert ot.check_row()[0] == 'WARN' and 'uninstall' in ot.check_row()[2]
    assert 'removed' in ot.set_beat(False) and not fake_tasks.tasks
    assert ot.setup_line() == '' and not fake_tasks.tasks and ot.check_row()[0] == 'PASS'


def test_os_beat_only_the_live_clone_changes_the_task(fake_tasks, tmp_path, monkeypatch):
    ot = fake_tasks.ot
    git = osp.join(ot.paths.KIT_DIR, '.git')
    live = tmp_path / 'live' / 'kitlib' / 'bossy' / 'tick.py'
    live.parent.mkdir(parents=True)
    (tmp_path / 'live' / '.git').mkdir()
    live.write_text('', encoding='utf-8')
    for name in ('claude-crew-heartbeat-0a1b2c3d', 'claude-crew-heartbeat'):   # a second full clone, before and after the live one's change-over
        fake_tasks.tasks.clear()
        fake_tasks.tasks[name] = f'conhost --headless "py" -X utf8 "{live}"'
        assert all('another kit copy' in ot.set_beat(on) for on in (True, False)) and not fake_tasks.calls and ot.check_row()[0] == 'WARN'
    os.link(live, tmp_path / 'tick.py')
    assert not ot.other_kit(f'"py" -X utf8 "{live}"', str(tmp_path / 'tick.py'))   # this kit by a link
    (tmp_path / 'live' / '.git').rmdir()
    assert not ot.other_kit(f'"py" -X utf8 "{live}"', ot.beat_args(5)['script'])   # a copy without git cannot change it itself: this clone takes it
    os.rmdir(git)
    for worktree in (False, True):   # no git at all, then a worktree's .git file
        if worktree:
            open(git, 'w').close()
        assert all(ot.set_beat(on).startswith('UNKNOWN') for on in (True, False)) and ot.setup_line() == '' and not fake_tasks.calls
    os.remove(git)
    os.mkdir(git)
    live.unlink()
    assert not ot.other_kit(fake_tasks.tasks['claude-crew-heartbeat'], ot.beat_args(5)['script'])
    assert 'installed' in ot.set_beat(True)   # the script moved: this kit's own task again
    monkeypatch.setattr(ot.proc, 'run_exe', lambda *a, **k: pytest.fail('a test reached the real scheduler'))
    assert ot.sched_cmd('schtasks', ['/Query'])['code'] == 1


def test_os_beat_windows_run_waits_for_result_0(kit_env, monkeypatch):
    from bossy.lib import os_timer as ot, scheduler_windows as sw
    rows = [{'lastRunText': '01/02/2027 16:25:17', 'lastResult': '0'}, {'lastRunText': '01/02/2027 16:25:17', 'lastResult': '0'},
            {'lastRunText': '01/02/2027 16:30:17', 'lastResult': '267009'}, {'lastRunText': '01/02/2027 16:30:17', 'lastResult': '0'}]
    monkeypatch.setattr(sw, '_cmd', lambda args: {'code': 0, 'out': ''})
    tick = {'lastTick': ot.paths.kit_stamp('stored', ot.util.now() + ot.datetime.timedelta(minutes=1)), 'result': 'UP x'}
    monkeypatch.setattr(ot, 'read_beat', lambda: tick)
    monkeypatch.setattr(sw, 'status', lambda a: rows.pop(0))
    monkeypatch.setattr(sw.time, 'sleep', lambda s: None)
    assert sw.run({'name': 'x'}) == '' and not rows   # an older run and a running one do not count, whatever the date's order
    n = []
    monkeypatch.setattr(sw.time, 'time', lambda: n.append(0) or 15 * len(n))
    for bad in ({**tick, 'result': 'exit 1: serve ensure failed'}, {**tick, 'lastTick': '2026-01-01T00:00:00Z'}):   # conhost says 0 for a tick.py that failed or never ran
        runs = []
        monkeypatch.setattr(ot, 'read_beat', lambda b=bad: b)
        monkeypatch.setattr(sw, 'status', lambda a, runs=runs: runs.append(0) or {'lastRunText': str(len(runs)), 'lastResult': '0'})
        assert 'last tick' in sw.run({'name': 'x'})
    monkeypatch.setattr(sw, 'status', lambda a: {})
    monkeypatch.setattr(sw, '_cmd', lambda args: {'code': 5, 'out': 'no'})
    assert 'exit 5' in sw.run({'name': 'x'})
    with pytest.raises(RuntimeError, match='exit 5'):
        sw.names({})
    monkeypatch.setattr(sw, '_cmd', lambda args: {'code': 0, 'out': '"\\claude-crew-heartbeat","x","Ready"\n"\\A\\b","x","Ready"'})
    assert sw.names({}) == ['claude-crew-heartbeat', 'A\\b']


def test_os_beat_cron_and_launchd_change_over(kit_env, monkeypatch, tmp_path):
    from _kit import jsonio
    from bossy.lib import os_timer as ot
    os.makedirs(osp.join(ot.paths.KIT_DIR, '.git'))
    new, old = 'claude-crew-heartbeat', 'claude-crew-heartbeat-0a1b2c3d'
    tab, calls, broken = ['0 1 * * * backup', f'*/5 * * * * "py" x # {old}'], [], []

    def crontab(exe, args=(), stdin=None):
        if args == ['-l']:
            return {'code': 1, 'out': 'permission denied'} if broken else {'code': 0, 'out': '\n'.join(tab)}
        tab[:] = stdin.splitlines()
        return {'code': 0, 'out': ''}
    monkeypatch.setattr(ot, 'adapter_name', lambda: 'cron')
    monkeypatch.setattr(ot, 'sched_cmd', crontab)
    monkeypatch.setattr(ot, 'tick', lambda: calls.append(len(tab)) or 'UP')
    broken.append(1)
    before = list(tab)
    assert 'permission denied' in ot.set_beat(True, 5) and tab == before   # an unreadable crontab is never written
    broken.clear()
    assert 'installed' in ot.set_beat(True, 5) and calls == [3]   # both lines there while the new one is tried
    assert tab[0] == '0 1 * * * backup' and len(tab) == 2 and tab[1].endswith(f'# {new}')
    monkeypatch.setattr(ot, 'launch_agent_dir', lambda: str(tmp_path / 'agents'))
    monkeypatch.setattr(ot, 'adapter_name', lambda: 'launchd')
    (tmp_path / 'agents').mkdir()
    (tmp_path / 'agents' / f'{old}.plist').write_text('<plist/>', encoding='utf-8')
    exit_code, clock = ['1'], [0]

    def launchctl(exe, args=(), stdin=None):
        if args[0] == 'start':
            jsonio.write_state(ot.beat_file(), {'lastTick': ot.paths.kit_stamp()})
        return {'code': 0, 'out': f'"LastExitStatus" = {exit_code[0]};'}
    monkeypatch.setattr(ot, 'sched_cmd', launchctl)
    monkeypatch.setattr(ot.time, 'time', lambda: clock.append(0) or 30 * len(clock))
    monkeypatch.setattr(ot.time, 'sleep', lambda s: None)
    plists = lambda: sorted(f.name for f in (tmp_path / 'agents').iterdir())   # noqa: E731
    assert 'did not run well' in ot._ld_run({'name': new}) + ot.set_beat(True, 5) and plists() == [f'{old}.plist']   # launchd itself must run it well
    exit_code[0] = '0'
    assert 'installed' in ot.set_beat(True, 5) and plists() == [f'{new}.plist']


def test_a_typing_error_in_the_config_is_never_written_over(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace
    from bossy.lib import setup_check as sc
    f = tmp_path / 'kit.local.json'
    f.write_text('{"a": 1,}', encoding='utf-8')
    monkeypatch.setattr(sc.config, 'conf', lambda: SimpleNamespace(kit=str(tmp_path), config_file=str(f)))
    monkeypatch.setattr(sc, 'setup_machine_info', lambda m='': {'ramGB': 16, 'cores': 8, 'gpu': '', 'vramGB': 0.0, 'freeGB': 500.0})
    for call in (lambda: sc.setup_size(apply=True), lambda: sc.setup_services(apply=True), lambda: sc.setup_template(str(f), apply=True)):
        with pytest.raises(ValueError, match='nothing written'):
            call()
    assert f.read_text(encoding='utf-8') == '{"a": 1,}' and os.listdir(tmp_path) == ['kit.local.json']
    f.write_text('[]', encoding='utf-8')
    with pytest.raises(ValueError):
        sc.own_cfg(str(f))
    os.remove(f)
    assert sc.own_cfg(str(f)) == {}


def test_setup_says_not_ready_when_a_link_or_a_hook_did_not_hold(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace
    from bossy.lib import hooks, setup as st
    (tmp_path / '.git').mkdir()
    monkeypatch.setattr(st.config, 'conf', lambda: SimpleNamespace(kit=str(tmp_path), config_file=str(tmp_path / 'kit.local.json')))
    for step in ('set_memory', 'set_allow_list'):
        monkeypatch.setattr(st, step, lambda kit: None)
    monkeypatch.setattr(st, '_origin_protection', lambda: [])
    monkeypatch.setattr(st.proc, 'git', lambda *a, **k: SimpleNamespace(code=0, out='', err=''))
    lines, on = [], [True]
    monkeypatch.setattr(hooks, 'run', lambda *a, **k: lines)
    monkeypatch.setattr(st, 'hooks_on', lambda kit: on[0])
    for lines[:], on[0], want in (([], False, 'the git hooks are off'), (['skills/x: NOT linked (a folder is there)'], True, 'NOT linked')):
        assert st.run_setup(write_local=True) == 1
        assert want in capsys.readouterr().out.splitlines()[-1]


def test_a_phone_machine_gets_a_stub_of_the_lanes(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace
    from bossy.lib import hooks, setup as st
    (tmp_path / '.git').mkdir()
    monkeypatch.setattr(st.config, 'conf', lambda: SimpleNamespace(kit=str(tmp_path), config_file=str(tmp_path / 'kit.local.json')))
    for step in ('set_memory', 'set_allow_list'):
        monkeypatch.setattr(st, step, lambda kit: None)
    monkeypatch.setattr(st, '_origin_protection', lambda: [])
    monkeypatch.setattr(st, 'hooks_on', lambda kit: True)
    monkeypatch.setattr(hooks, 'run', lambda *a, **k: [])
    f, real = tmp_path / 'skills' / 'phoney' / 'swarm.config.json', st.config.setting
    for kind, there in (('none', False), ('android', True)):
        monkeypatch.setattr(st.config, 'setting', lambda k, d=None, *a, kind=kind, **kw: kind if k == 'devices.type' else real(k, d, *a, **kw))
        assert st.run_setup(write_local=True) == 0 and f.exists() == there
    assert json.loads(f.read_text(encoding='utf-8'))['lanes']


def test_an_install_line_names_the_package_of_its_own_manager():
    from bossy.lib.setup_check import install_line
    assert [install_line('git', p) for p in ('win32', 'darwin', 'linux')] == ['winget install Git.Git', 'brew install git', 'sudo apt install git']
    assert install_line('node', 'darwin') == 'brew install node' and install_line('bb', 'linux') == 'sudo apt install bb'


def test_a_value_of_another_settings_file_is_named_with_it(tmp_path, monkeypatch):
    """-Size and -Services write kit.local.json only: a count or a lane of the org file stayed as it was after the named fix."""
    from bossy.lib import setup_check as sc
    org, user, own = (str(tmp_path / f'{n}.json') for n in ('org', 'user', 'own'))
    layers = [('org', {'pool': {'size': 9}, 'localEnv': {'envs': {'a': {}}}}), ('user', {}), ('machine', {'phones': {'lanes': 4}})]
    monkeypatch.setattr(sc.config, 'layers', lambda *a: layers)
    monkeypatch.setattr(sc.config, 'layer_files', lambda *a: [org, user, own])
    monkeypatch.setattr(sc.config, 'config_file', lambda *a: own)
    assert (sc.set_by('pool.size'), sc.set_by('phones.lanes'), sc.set_by('x.y')) == (org, own, '')
    here, far = {'key': 'phones.lanes', 'rec': 2}, {'key': 'pool.size', 'rec': 3}
    assert sc.size_fix([here]) == sc.size_fix([]) == 'bossy.py setup -Size -Apply'
    assert sc.size_fix([far]).startswith(f'pool.size is set in {org}: ') and sc.size_fix([here, far]).startswith('bossy.py setup -Size -Apply; pool.size')
    assert org in sc.envs_from()
    layers[2][1]['localEnv'] = {'envs': {'a': {}}}
    (tmp_path / 'own.json').write_text(json.dumps(layers[2][1]), encoding='utf-8')
    assert sc.envs_from() == ''


def test_refused_service_ports_leave_no_record(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace
    from bossy.lib import setup_check as sc
    f = tmp_path / 'kit.local.json'
    before = json.dumps({'localEnv': {'envs': {'a': {'services': [{'name': 'mysql', 'port': 3306, 'start': 'x'}]}}}})
    monkeypatch.setattr(sc.config, 'conf', lambda: SimpleNamespace(kit=str(tmp_path), config_file=str(f)))
    monkeypatch.setattr(sc, 'setup_machine_info', lambda m='': {'ramGB': 16, 'cores': 8, 'gpu': '', 'vramGB': 0.0, 'freeGB': 500.0})
    monkeypatch.setattr(sc, 'set_service_cfg', lambda cfg, rows: ['localEnv.envs.a.services: mysql :3307'])
    monkeypatch.setattr(sc.paths, 'state_dir', lambda *a: str(tmp_path))
    for level, code in (('FAIL', 1), ('PASS', 0)):
        f.write_text(before, encoding='utf-8')
        said = json.dumps([{'level': level, 'what': 'port 3307 is taken'}])
        monkeypatch.setattr(sc.proc, 'kit_cmd', lambda *a, said=said, **k: SimpleNamespace(code=code, out=said, err=''))
        assert sc.setup_services(apply=True, detect='{"ports": [3306]}') == code
        assert (tmp_path / 'setup-services.json').exists() == (code == 0) and ('recorded: ' in capsys.readouterr().out) == (code == 0)


def test_the_printed_steps_need_no_lock_file():
    root = osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__)))))
    for rel in ('SETUP.md', 'README.md', 'kitlib/bossy/lib/setup_check.py'):
        text = open(osp.join(root, rel), encoding='utf-8').read()
        assert 'npm ci --prefix kitlib/pokey' not in text, rel   # package-lock.json is not in git


def test_a_repo_without_a_path_says_how_to_tell_the_kit(tmp_path):
    """N246: a new colleague saw 'repo web at' with nothing behind it and a clone command without a target."""
    from bossy.lib import setup_check as sc
    root = tmp_path / 'src'
    cfg = {'repos': [{'name': 'web'}, {'name': 'api', 'checkout': str(root / 'api')}], 'gitHost': 'gitlab.com', 'gitHostGroup': 'g', 'reposRoot': str(root)}
    rows = lambda: {r['what'].split(' at ')[0]: r for r in sc.repo_rows(cfg, str(tmp_path / '.claude'))}   # noqa: E731
    one = rows()['repo web']
    assert not one['ok'] and one['what'].endswith('src/web (no path set)') and one['fix'].startswith('git clone https://gitlab.com/g/web.git "') and 'kit.local.json' in one['fix']
    assert 'kit.local.json' not in rows()['repo api']['fix']
    for n in ('web', 'api'):
        (root / n / '.git').mkdir(parents=True)
    got = rows()
    assert got['repo api']['ok'] and not got['repo web']['ok'] and 'git clone' not in got['repo web']['fix']   # cloned already: only its path is missing


@pytest.mark.real
def test_setup_texts_name_the_item_the_folders_and_the_day(tmp_path, monkeypatch):
    import shutil, types
    from bossy.lib import dash_live, setup_check
    monkeypatch.setattr(setup_check, 'setup_items', lambda *a, **k: [{'status': 'MISSING', 'what': 'repo svc at D:/x (no path set)', 'level': 1}])
    assert setup_check.health_lines_setup()[-1] == 'setup: 1 missing (repo svc): bossy.py setup -Check'
    (tmp_path / 'skills' / 'big').mkdir(parents=True)
    (tmp_path / 'skills' / 'big' / 'a.bin').write_bytes(b'x' * (3 << 20))
    monkeypatch.setattr(setup_check, '_root', lambda: str(tmp_path))
    monkeypatch.setattr(setup_check, '_pass', lambda confirm=False: '12345678')
    monkeypatch.setattr(setup_check, 'backup_files', lambda full=False: ['skills/big/a.bin'])
    real = os.path.getsize
    monkeypatch.setattr(os.path, 'getsize', lambda p: 2 ** 31 if p.endswith('.zip') else real(p))
    with pytest.raises(ValueError) as e:
        setup_check.backup_local(str(tmp_path / 'out'))
    assert str(e.value) == 'backup over 1 GB; largest folders: skills/big 3 MB'
    with pytest.raises(ValueError, match='run it without -Full'):
        setup_check.backup_local(str(tmp_path / 'out'), full=True, force=True)
    if not (node := shutil.which('node')):
        pytest.skip('no node')
    js = [x for x in dash_live.LIVE_JS.splitlines() if x.startswith(('function kcT', 'function kcHm'))]
    js.append("console.log(kcHm('2020-03-05T10:00:00'));console.log(kcHm(new Date().toISOString()))")
    out = subprocess.run([node, '-e', chr(10).join(js)], capture_output=True, text=True, check=True).stdout.splitlines()
    assert out[0] == 'as of Mar 05 10:00' and re.fullmatch(r'as of \d\d:\d\d', out[1])
