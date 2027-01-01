"""crafty lib/guard_unwrap.py unwrap and guard.check_inner: a refused command stays refused inside a loop, a block, a function or a one-line shell
string, a free one stays free, and text that cannot be read for certain is left to the answer to the typed command.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area guard-unwrap. Exit codes: pytest's (0 pass, 1 a test failed)."""
import base64
import json
import os
import re
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

BLOCKS = ('for f in a; do {}; done', 'for f in a b\ndo\n  {}\ndone', 'for ((i=0;i<2;i++)); do {}; done', 'while true; do {}; done', 'until {}; do :; done', 'ls | while read -r f; do {}; done',
          'if true; then {}; fi', 'if false; then :; elif {}; then :; else :; fi', 'case x in\n  (a|b) echo ")";;\n  *) {} ;;\nesac', '{{ {}; }}', '( {} )', 'f() {{ {}; }}; f', 'function f {{ {}; }}; f',
          'X=$({})', 'echo "a `{}`"', '! {}', 'time {{ {}; }}', "# it's\nfor f in a; do {} & done", 'bash <<E\n{}\nE', 'if [[ a > b ]]; then echo "it\'s"; {}; fi')
STRINGS = ('bash -c "{}"', 'sh -lc "{}"', 'timeout 60 bash -o pipefail -c "{}"', 'A=1 /usr/bin/bash -c "{}"', 'eval "{}"', 'echo "{}" | bash', 'bash <<< "{}"', 'C="{}"; bash -c "$C"', 'cmd //c "{}"', 'cmd /c "if exist a ({})"', 'pwsh -NoProfile -Command "{}"')   # ref-ok: typed launchers

ODD_BLANKS = r"""
import faulthandler, json, sys
from crafty.lib import guard as g
g.write_log = lambda *a, **k: None
from crafty.lib import guard_scripts as gs
gs.bash_parse = gs.ps_parse_error = lambda text: ''   # the shells' own parsers: one start took over 5 s on a full machine
gs.ps_cmd_asts = lambda text: []
from crafty.lib import guard_shell
guard_shell.bash_parse_ahead = lambda text: None
def judge(tool, cmd):
    faulthandler.dump_traceback_later(5, exit=True)   # an endless scan ends here, long before its memory counts
    x = g._Guard({'tool_name': tool, 'cwd': sys.argv[1], 'agent_type': 'devy', 'agent_id': 'a', 'tool_input': {'command': cmd}})   # no bypass mode: rewrites ask
    try:
        x.run()
    except g._Done as d:
        o = json.loads(d.out)['hookSpecificOutput']
        return o.get('permissionDecision', ''), o.get('permissionDecisionReason', ''), (o.get('updatedInput') or {}).get('command', '')
    return '', '', ''
for tool, cmd in json.load(sys.stdin):
    print(json.dumps(judge(tool, cmd)), flush=True)
"""


def judge(tmp_path, calls, blank=' '):
    """The guard's answer per (tool, command), ~ the blank, in a process that ends itself on an endless scan."""
    p = subprocess.run([sys.executable, '-X', 'utf8', '-c', ODD_BLANKS, str(tmp_path)], input=json.dumps([(t, c.replace('~', blank)) for t, c in calls]), capture_output=True, text=True, encoding='utf-8', timeout=120,
                       env={**os.environ, 'PYTHONPATH': os.pathsep.join(sys.path)})
    out = [json.loads(x) for x in p.stdout.splitlines()]
    assert p.returncode == 0, (ascii(blank), calls[len(out)], p.stderr[-300:])
    return out


def test_guard_refuses_a_recursive_delete_of_a_root(tmp_path, monkeypatch, kit_env):
    """The drive, home, the workspace, the live kit, a checkout, the worktrees' folder, work/ while runs are on: typed, by variable, star or braces; a folder inside one passes (guard_rules check_wipe)."""
    from crafty.lib import guard
    ws, home, tmp = (tmp_path / n for n in ('ws', 'home', 'tmp'))
    app, lone, wts, kit = ws / 'app', ws / 'lone', ws / '.wts', ws / '.kit'
    own = kit / '.runtime' / 'work' / 'agents' / 'a'
    for d in (app / 'node_modules' / 'x', app / 'src', app / '.git', lone / '.git', wts / 'w1' / 'dist', kit / '.git', own / 'clone' / '.git', own / 'out', home / '.claude', tmp):
        d.mkdir(parents=True)
    (wts / 'w1' / '.git').write_text('gitdir: x')
    init = guard._Guard.__init__

    def here(self, hook):
        init(self, hook)
        self.ws_root, self.live, self.kit_root, self.uh, self.rt_full = str(ws), str(kit), str(kit), str(home), str(kit / '.runtime')
        self.main_roots, self.wt_roots, self.tmp_roots = [str(app)], [str(wts)], [str(tmp)]
        self.active_work = lambda: ['work/board']
    monkeypatch.setattr(guard._Guard, '__init__', here)
    monkeypatch.setenv('SET_HERE', str(ws))
    monkeypatch.delenv('NOT_SET', raising=False)
    monkeypatch.delenv('TMPDIR', raising=False)   # the shell has it, the hook's process may not
    said = lambda c, d=app, tool='Bash': (lambda r: r[1] if r[0] == 'deny' else '')(guard.judge(c, d, tool))
    W, A = ws.as_posix(), app.as_posix()
    wipes = [f'rm -rf {A}', f'rm -r -f "{A}/"', f'rm -fR {A}/*', f'rm --recursive {A}/.', f'rm -rf {W}', f'rm -rf {W}/*', f'rm -rf {W}/{{app,x}}', f'rm -rf {W}/a*', f'rm -rf {W}/lone', f'rm -rf {W}/.kit',
             f'rm -rf {W}/.wts/*', f'rm -rf {W}/.wts/w1', f'rm -rf {A}/.git', 'rm -rf ~', 'rm -rf ~/*', 'rm -rf "$HOME"', 'rm -rf ${HOME}/.claude', 'rm -rf /', 'rm -rf /*', 'rm -rf .', 'rm -rf *', 'rm -rf ./*', 'rm -rf ..',
             'cd .. && rm -rf app', 'cd src; rm -rf ../../app', '(cd src && ls); rm -rf *', 'rm -rf "$NOT_SET/"', 'rm -rf ${NOT_SET}/*', f'rm -rf {W}/$NOT_SET', 'rm -rf "$SET_HERE"', f'X={W}; rm -rf "$X"', 'X=; rm -rf "$X/"',
             f'bash -c "rm -rf {A}"', f'for f in 1; do rm -rf {A}; done', f'find {A} -delete', 'find . -type f -delete', "find . ! -name keep -delete", f'find {A} -exec rm -rf {{}} \\;', f'sudo rm -rf {A}',
             f"""python -c "import shutil; shutil.rmtree('{A}')" """, f'npx rimraf {A}', f'cmd //c "rd /s /q {A}"',
             f'P={A}; cd "$P" && rm -rf *', 'cd ~ && rm -rf *', 'cd && rm -rf *', f'find {W} -mindepth 1 -maxdepth 1 -exec rm -rf {{}} +', f'ls -A {A} | xargs rm -rf', f'find {A} -mindepth 1 -maxdepth 1 | xargs rm -rf',
             f"python - <<'E'\nimport shutil\nshutil.rmtree('{A}')\nE", f"""python -c "import shutil; p='{A}'; shutil.rmtree(p)" """, 'rm -rf $NOT_SET/$NOT_SET2',
             f'ls -A {A} | grep -v .git | xargs rm -rf', f'ls -A {A} | sort | xargs rm -rf', f'ls -d {A}/* | xargs -I % rm -rf %', f'ls -A {A} | xargs -d "\\n" rm -rf',
             f"""python -c "import shutil; from pathlib import Path; p = Path('{A}'); shutil.rmtree(p)" """]
    assert [c for c in wipes if 'rule wipe' not in said(c)] == []
    assert 'no value in this call' in said('rm -rf "$NOT_SET/"')
    ps = [f'Remove-Item -Recurse -Force {A}', f'Remove-Item "{A}\\*" -Recurse', f'rm -r {A}/src,{A}', 'ri -rec -fo .', 'Remove-Item -Recurse "$env:NOT_SET/"', f'$x = "{A}"; Remove-Item $x -Recurse', f'Get-ChildItem {A} | Remove-Item -Recurse -Force',
          f'Get-ChildItem {A} | ForEach-Object {{ Remove-Item $_.FullName -Recurse }}', f'$d="{A}"; cd $d; Remove-Item * -Recurse', f'Remove-Item {A} -Recurse:$true', f'[System.IO.Directory]::Delete("{A}", $true)',
          f'gci {A} -Force -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force', f'gci {A} -Exclude .git | Remove-Item -Recurse -Force', f'gci {A} | Select-Object -ExpandProperty FullName | Remove-Item -Recurse']
    assert [c for c in ps if 'rule wipe' not in said(c, tool='PowerShell')] == []   # ref-ok: the tool's name
    rt = (kit / '.runtime').as_posix()
    work = [f'rm -rf {rt}{x}' for x in ('', '/*', '/work', '/work/', '/work/*', '/work/agents', '/work/agents/*', '/work/{agents,board}', '/{cache,work}', '/work/agents/?*', '/work/agents/[a-z]*', '/work/agents/a*')] + [f'cd {rt}/work && rm -rf *', f'cd {rt}/work/agents; rm -rf ./*']
    assert [c for c in work if 'runs in progress' not in said(c)] == []
    fine = ['rm -rf node_modules', 'rm -rf node_modules/*', 'rm -rf {dist,build,.next}', 'rm -rf ./src/__pycache__', f'rm -rf {A}/node_modules', f'rm -rf {W}/*/node_modules', f'rm -rf {W}/.wts/w1/dist', 'rm -f *', 'rm -f a.txt', 'rm -rf *.log',
            f'rm -rf {rt}/cache/*', f'rm -rf {rt}/work/agents/a', f'rm -rf {rt}/work/agents/a/*', f'rm -rf {rt}/work/agents/a/clone', f'rm -rf {rt}/work/agents/{{a/out,a/x}}', f'cd {rt}/work/agents/a && rm -rf *', f'rm -rf {tmp.as_posix()}/x',
            'T=$(mktemp -d); rm -rf "$T/"', 'for d in a b; do rm -rf "$d/"; done', 'ls | while read -r d; do rm -rf "$d/"; done', 'rm -rf "${NOT_SET:?}/"', 'rm -rf "$NOT_SET"', 'f() { rm -rf "$1/"; }; f x', 'X=dist; rm -rf "$X/"',
            "find . -name '*.pyc' -delete", 'find . -type d -name __pycache__ -exec rm -rf {} +', 'find node_modules -delete', f'echo "rm -rf {A}"', f'git log --grep "rm -rf {A}"', f'git rm -r --cached {A}/src',
            f'python -X utf8 kitlib/crafty/crafty.py wt remove -Worktree {W}/.wts/w1', "python -c \"import shutil; shutil.rmtree('dist')\"", 'npx rimraf dist', 'rmdir src',
            'find . -type l -delete', 'find . -maxdepth 1 -type f -delete', f'rm -rf {rt}/work/agents/revy-3658*', f'rm -rf {rt}/work/agents/*/tmp', 'ls dist | xargs rm -rf', 'git ls-files -o | xargs rm -rf',
            'ls | grep -v src | head -3 | xargs rm -f', 'ls dist | sort | xargs -I % rm -rf dist/%', 'rm -rf "$TMPDIR"/*']
    assert [(c, said(c)) for c in fine if said(c)] == []
    fine = ['Remove-Item -Recurse -Force node_modules', f'Remove-Item {A}/* -Recurse -Include *.pyc', f'Remove-Item -Force {A}/a.txt', '$x = Join-Path $PWD dist; Remove-Item "$x/" -Recurse', 'foreach ($d in $l) { Remove-Item "$d/" -Recurse }']
    assert [(c, said(c, tool='PowerShell')) for c in fine if said(c, tool='PowerShell')] == []   # ref-ok: the tool's name


@pytest.mark.real
def test_a_shared_file_is_written_by_no_agent(tmp_path, monkeypatch, kit_env):
    """A live kit file, a file that holds the rules and a file in a shared main checkout: refused by every way to write them; a read, quoted text and a worktree pass."""
    from _kit import config
    from crafty.lib import guard
    app, wt, kit, home = (tmp_path / n for n in ('app', 'wts/w1', 'kit', 'home'))
    rt = kit / '.runtime'
    for d in (app, wt, kit, home / '.claude', rt):
        d.mkdir(parents=True)
    for d in (app, wt, kit):
        subprocess.run(['git', 'init', '-q', str(d)], check=True, timeout=60)
        (d / 'a.py').write_text('x')
        (d / '.gitignore').write_text('*.log\n' + rt.name)
    (app / 'b.log').write_text('x')
    init = guard._Guard.__init__

    def here(self, hook):
        init(self, hook)
        self.live, self.live_ok, self.uh, self.rt_full, self.ws_root = str(kit), False, str(home), str(rt), str(tmp_path)
        self.main_roots, self.wt_roots, self.tmp_roots, self.write_roots = [str(app)], [str(tmp_path / 'wts')], [], []
    monkeypatch.setattr(guard._Guard, '__init__', here)
    monkeypatch.setattr(config, 'layer_files', lambda kit_=None: [str(kit / n) for n in ('kit.org.json', 'kit.personal.local.json', 'kit.local.json')])
    said = lambda c, tool='Bash', d=app: (lambda r: r[1] if r[0] == 'deny' else '')(guard.judge(c, d, tool))
    A, K, H = app.as_posix(), f'{kit.as_posix()}/a.py', home.as_posix()
    ways = ['echo x > {}', 'echo \\ #a > {}', 'ls;# ((\necho x > {} # ))', 'echo x >> "{}"', 'truncate -s 0 {}', 'dd if=/dev/null of={}', 'install x.py {}', 'ln -sf x.py {}', 'cp x.py {} 2>/dev/null', 'mv x.py {}', 'tee {} < x', 'curl -so {} http://h/x', 'F={}; truncate -s 0 $F',
            'bash -c "truncate -s 0 {}"', 'for i in 1; do echo $i > {}; done', "python -c \"open('{}', 'w').write('')\"", "python - <<'E'\nfrom pathlib import Path\np = Path('{}')\np.write_text('')\nE", "python - <<'E'\nimport shutil\nshutil.copy('x', '{}')\nE",
            "node -e \"require('fs').writeFileSync('{}', '')\"", "node -e \"require('fs').copyFileSync('x', '{}')\"", "cat <<'E' > {}\nx\nE", "cat <<'E' | tee {}\nx\nE", "python - <<'E'\nopen('{}', encoding='utf-8', mode='w')\nE", 'patch {} x.patch',
            "bash x.sh; python - <<'E'\nopen('{}', 'w')\nE", "python -c \"print((open('{}','w').write('')))\""]
    ps = ["'x' > {}", "Set-Content -Value '' {}", "'x' | Set-Content {}", 'Copy-Item x.py {}', 'New-Item -Force {}', "[IO.File]::WriteAllText('{}', 'x')", "[IO.File]::Copy('x','{}',$true)", "@'\nopen('{}', 'w')\n'@ | python -", "@'\nopen('{}', 'w')\n'@ | & 'C:/a b/python.exe' -u -", "@'\nopen('{}', 'w')\n'@ | python 2>&1", "@'\nopen('{}', 'w')\n'@ | python -; ls", "@'\nfs.writeFileSync('{}', '')\n'@ | node -", "(@'\nopen('{}', 'w')\n'@ | python)", "@'\nopen('{}', 'w')\n'@ | python && ls", 'iwr http://h/x -OutFile {}', 'curl.exe -o {} http://h', "python -c \"open('{}', 'w').write('')\""]   # ref-ok: guard input
    for f, why in ((K, 'live kit'), (f'{A}/a.py', 'main checkout'), (f'{A}/.git/hooks/pre-push', 'rule rule-file'), (f'{H}/.gitconfig', 'rule rule-file')):
        ok = (why, 'rule write-place') if f.startswith(H) else (why,)   # a file of the user's home: that rule may answer first
        assert [w for w in ways if not any(x in said(w.format(f)) for x in ok)] + [(w, r) for w in ps if not any(x in (r := said(w.format(f), 'PowerShell')) for x in ok)] == [], f   # ref-ok: the tool's name
    assert 'live kit' in said(f'cp -t {kit.as_posix()} x/a.py') and 'main checkout' in said('git apply x.patch') and 'main checkout' in said('patch -p1 < x.patch')
    for f in (f'{A}/new.txt', f'"{A}/a new.txt"'):   # a new file at the top
        assert [w for w in ('cp x {}', 'cp x {} 2>/dev/null', 'echo x > {}') if 'main checkout' not in said(w.format(f))] == [], f
    assert [c for c in (f'cp -t {A} x/new.txt', f'cp -vt {A} x/a.py', f'cp -t{A} x/a.py') if 'main checkout' not in said(c)] == []
    assert 'main checkout' in said(f'patch -d {A} -p1 < x.patch', d=wt)
    doc = "cd {} && python - <<'E'\nopen('a.py', 'w')\nE"   # judged in the folder the cd names
    assert 'main checkout' in said(doc.format(A), d=wt) and not said(doc.format(wt.as_posix()))
    for f in (f'{A}/.git/config', f'{H}/.claude/settings.json', f'{kit.as_posix()}/kit.local.json', f'{kit.as_posix()}/.git/hooks/pre-push'):
        with pytest.raises(guard._Done) as told:
            guard._Guard({'tool_name': 'Write', 'cwd': A, 'agent_type': 'devy', 'agent_id': 'a', 'tool_input': {'file_path': f, 'content': 'x'}}).run()
        assert 'rule rule-file' in told.value.out or 'the live kit' in told.value.out, (f, told.value.out)
    assert 'rule rule-file' in said(f'rm {kit.as_posix()}/.git/hooks/pre-push') and 'rule rule-file' in said(f"'x' | Set-Content {kit.as_posix()}/.git/hooks/pre-push", 'PowerShell')   # ref-ok: the tool's name
    fine = [f'cat {K}', f'cp {K} {rt.as_posix()}/x.py', "awk '$3 > 100 {print $1}' a.py", "git grep -n '\"a > b.txt\"'", 'echo x > b.log', 'git diff > /dev/null', f'git -C {wt.as_posix()} apply x.patch', f'cd {wt.as_posix()} && patch -p1 < x', 'git apply --check x.patch',
            'if [[ a > a.py ]]; then ls; fi', f'echo x > {wt.as_posix()}/a.py', f"grep -n \"open('{K}', 'w')\" x", f"python -c \"print(open('{K}').read().replace('b', '{K}'))\"", 'ls 2>&1', f'cat {H}/.gitconfig',
            f'patch -d {wt.as_posix()} -p1 < x.patch', f"python - <<'E'\nf = 'a.py'; d = open(f).read(); f = '{wt.as_posix()}/o.txt'; open(f, 'w')\nE", "echo s; awk '$3 > 100' a.py; bash x.sh", 'echo $((3>2))', '[[ $a == 1 && $b > 2 ]]',
            "# don't\nif (( 3 > 2 )); then ls; fi # it's", '# (( 3 > 2 ))\nls', 'echo \\\\ # c > a.py', 'ls  # if (( x > 2 )); then', 'curl -Hfoo a.py', f"cat > {wt.as_posix()}/y.sh <<'E'\necho a > a.py\nE"]
    assert [(c, said(c)) for c in fine if said(c)] == []
    fine = [f'python x.py > {rt.name}\\x.txt', f'python x.py > {rt}\\o.txt', f'Set-Content -Path {wt.as_posix()}/o.txt -Value a.py', f'Tee-Object -FilePath {wt.as_posix()}/o.txt -InputObject a.py']   # ref-ok: guard input
    assert [(c, r) for c in fine if (r := said(c, 'PowerShell'))] == []   # ref-ok: the tool's name


@pytest.mark.real
def test_git_by_its_full_path_and_its_hook_setting(tmp_path):
    """A quoted program path hides no git rule, and git's hooks folder is set by the kit's setup only."""
    git = '"C:/Program Files/Git/cmd/git.exe"'   # hidden-ok: guard input
    bad = [f'{git} push --force origin x', f'{git} stash', f'cd a; {git} stash', f'if true; then {git} stash; fi', f"bash -c '{git} stash'", f'A=1 {git} stash', 'git config core.hooksPath /tmp/x', 'git config --global core.hooksPath x', 'git config --unset core.hooksPath',   # arch-ok: guard input
           "git config 'core.hooksPath' x", 'git -C a config set core.hookspath x', 'git config --remove-section core', 'git -c core.hooksPath=/x commit -m a',
           "git -c 'core.hooksPath=/x' commit -m a", 'git --config-env=core.hooksPath=X commit -m a', 'GIT_CONFIG_KEY_0=core.hooksPath git commit -m a', "python -c \"import os; os.system('git config core.hooksPath x')\""]   # hidden-ok: guard input
    fine = [f'{git} status', 'git config --get core.hooksPath', 'git config core.hooksPath', 'git config get core.hooksPath', 'git config user.name x', 'git grep -n core.hooksPath', 'git grep -c core.hooksPath kitlib', "python -c \"import os; os.system('git config core.hooksPath || echo none')\"", f"echo '{git} stash'"]   # hidden-ok: guard input
    got = judge(tmp_path, [('Bash', c) for c in bad + fine])   # ref-ok: the tool's name
    assert [c for c, r in zip(bad + fine, got) if (r[0] == 'deny') != (c in bad)] == []


@pytest.mark.real
def test_the_msys_prefix_stands_before_a_command(tmp_path):
    """A loop's or if's first command gets the prefix after do / then: before it bash cannot parse the line."""
    if os.name != 'nt':
        pytest.skip('Git Bash only')
    got = judge(tmp_path, [('Bash', 'for i in 1; do aws logs tail /ecs/x; done'), ('Bash', 'if true; then aws logs tail /ecs/x; fi'), ('Bash', 'aws logs tail /ecs/x')])   # ref-ok: the tool's name
    assert ['do MSYS_NO_PATHCONV=1 aws' in got[0][2], 'then MSYS_NO_PATHCONV=1 aws' in got[1][2], 'MSYS_NO_PATHCONV=1 aws' in got[2][2]] == [True] * 3, got


@pytest.fixture
def lines():
    from crafty.lib.guard_unwrap import unwrap
    return lambda c, ps=False, more=False: unwrap(c, ps, 'D:/w', more)


def test_every_wrapper_hands_out_its_command(lines):
    esc = lambda c: c.replace('\\', '\\\\').replace('"', '\\"')
    for cmd in ('rm -rf D:/w/x', 'cp a D:/w/x.py', 'git push --force origin main', 'taskkill /F /IM a.exe'):
        for t in BLOCKS + STRINGS:
            assert cmd in lines(t.format(cmd)).split('\n'), t
            for s in STRINGS[:6]:   # two deep: a block or a string in a string
                assert cmd in lines(s.format(esc(t.format(cmd)))).split('\n'), (s, t)
        for t in ('foreach ($i in 1..2) {{ {} }}', 'if ($true) {{ {} }}', '& {{ {} }}', "bash -c '{}'", "iex '{}'"):   # ref-ok: the PowerShell tool's commands
            assert cmd in lines(t.format(cmd), True).split('\n'), t
        assert cmd in lines('pwsh -EncodedCommand ' + base64.b64encode(cmd.encode('utf-16-le')).decode()).split('\n')   # ref-ok: a typed launcher
        assert cmd in lines("bash -c $'" + ''.join(f'\\x{ord(x):02x}' for x in cmd) + "'").split('\n')


def test_values_folders_and_writes_reach_the_line(lines):
    for c, want in (('for f in a D:/w/x; do rm "$f"; done', 'rm "D:/w/x"'), ('f() { rm "$1"; }; f D:/w/x', 'rm "D:/w/x"'), ('f() { rm "$@"; }; f a D:/w/x', 'rm a D:/w/x'), ("bash -c 'rm $1' _ x", 'rm x'), ('date ->D:/w/x', 'date - > D:/w/x'), ('date >&x.py', 'date > x.py'),
                    ('date &>x.py', 'date > x.py'), ('for f in a; do date; done > x.py', ': > x.py'), ('(cd a; ls); rm x', 'cd "D:/w"'), ('ls | xargs -I% cp % %.b', 'ls | cp $_ $_.b'), ('coproc X { rm x; }', 'rm x'), ('if a; then git\u00a0push b; fi', 'git_push b'), ('env A=1 rm x', 'A=1 ;'), ('for f in a; do cat < x | wc -l; done', 'cat < x | wc -l'), ('for c in "rm x"; do bash -c "$c"; done', 'rm x')):
        assert want in lines(c).split('\n'), c
    assert lines('f() { rm x; }; cd b; f').split('\n') == ['cd b', 'f', 'rm x']   # judged where it is called
    assert lines('trap "rm x" EXIT; cd b').split('\n') == ['cd b', 'rm x']   # and a trap where the call ends
    for c in ('if a; then f() { rm x; }; else f() { :; }; fi; f', 'bash -c "trap \'rm x\' EXIT; cd b"', "f() { cd a; }; g() { rm x; }"):   # a body read twice or never called
        assert 'rm x' in lines(c).split('\n'), c
    for c in ("git commit -m \"$(cat <<'EOF'\nit doesn't (yet\nEOF\n)\"", "X=$(\n  # it's a list\n  ls\n)", 'V=$(case "$1" in a) echo 1;; *) echo 2;; esac)', 'X=$(case "$(uname -s)" in Linux*) echo a;; esac)', "X=$(cat <<\\EOF\nit's (\nEOF\n)", 'X=$(echo case a in b)', 'X=$(echo $(( (n<<2) )))', "X=$(echo $'it\\'s')"):
        assert lines(c + '; rm x').split('\n')[-1] == 'rm x', c   # the end of a substitution is found
    for c in ("$x = @'\nit's (rm\n'@\nif ($x) { Remove-Item a.t }", "<# don't #>\nif ($true) { Remove-Item a.t }", "# don't <#\nif ($true) { Remove-Item a.t }"):   # ref-ok: the PowerShell tool's commands
        assert 'Remove-Item a.t' in lines(c, True).split('\n'), c   # ref-ok: the PowerShell tool's commands
    assert lines("bash -c $'touch a\\x00b\\ud800'") == 'touch a'   # bash ends the text at the NUL
    for c in ('git status && rm x', 'python -X utf8 a.py > o.txt 2>&1', 'echo "for x; do rm y; done"', "git commit -m 'if (rm) {x}'"):   # plain: judged once
        assert lines(c) == '', c


def test_the_second_reading_knows_only_what_is_certain(lines):
    """more: coproc NAME; what may be otherwise is left out."""
    for c in ('coproc N while a; do rm x; done', 'coproc "N" if a; then rm x; fi'):
        assert 'rm x' in lines(c, more=True).split('\n') and 'rm x' not in lines(c).split('\n'), c
    for c in ('coproc a-b while a; do rm x; done', 'coproc $X for i in a; do rm x; done', 'cmd /c "rd/s/q x"', 'X=rm; $X x', '$(echo rm) x', 'echo cm0geA== | base64 -d | bash', 'ls a | xargs -I% rm a/%', 'find . -exec rm a/{} \\;'):   # from cmd on: too many ways to be another command
        assert not re.search(r'(?m)^rm x$|^(rd|del) /|rm a/x$', lines(c, more=True)), c
    for c in ('echo a\\ # ; rm x', 'echo a\\\n# ; rm x', 'echo ${a:- # } ; rm x', "echo $'a\\' # ' ; rm x", 'echo a\u00a0# ; rm x; pwsh -v'):   # the first reading: a # that is a letter to bash   ref-ok: guard input
        assert 'rm x' in lines(c).split('\n'), c
    for c, ps in (('echo a \\\n# ; rm x', False), ('echo a # b\\\n# rm x', False), ("echo 'a\\ # ; rm x'", False), ('pwsh -c "echo a\\ # ; rm x"', False), ("git commit -m 'a\\ # b\nrm x\nc'", False), ("coproc N while a; do echo 'b\nrm x\nc'; done", False), ('echo "a # b\nrm x\n"', True), ('echo a` # "\rrm x\r"', True)):   # ref-ok: guard input
        assert 'rm x' not in lines(c, ps).split('\n') + lines(c, ps, True).split('\n'), c


def test_any_input_is_read_within_the_bounds(lines):
    from crafty.lib import guard_unwrap as u
    deep = 'rm x'
    for _ in range(9):
        deep = 'bash -c "' + deep.replace('\\', '\\\\').replace('"', '\\"') + '"'
    assert lines(deep) == ''   # past a bound: the answer to the typed command stands
    flat = lines('for f in ' + ' '.join(map(str, range(300))) + '; do rm $f; done').split('\n')
    assert 'rm 0' in flat and len(flat) == u.ITEMS
    n = 20000
    chain = 'f0() { rm "$1$1"; }; ' + ' '.join(f'f{i}() {{ f{i - 1} "$1$1"; }};' for i in range(1, 60)) + ' f59 x'
    for c in ('(' * n, '((' * n + ' rm', '$(' * n, '${' * n, '`' * n, '{ ' * n, '[[ ' * n, 'if ' * n, '<<a ' * n, '\n' * n + 'if x', 'a() ' * n, 'eval ' * n, 'X=a$X ' * n, 'X+=a; ' * n + 'eval $X', 'rm x | ' * n + 'time y', 'if a; then b; el' * n, chain,
              'X=' + 'y' * n + '; bash -c "' + '$X' * n + '"', 'for f in ' + 'y' * n + '; do echo ' + '$f ' * n + '; done', 'for a in {1..9}; do ' * n + 'rm x' + '; done' * n, 'cmd /c "for %f in (' + 'a ' * 200 + ') do ' + 'rm %f & ' * n + '"', "bash -c '" + 'rm x; ' * n + "'", 'X=a; $X b;' * n, 'X=a;' + '\n' * n + '$X b;' * n, 'echo "' + '$(' * n, 'find a -exec ' * n, 'base64 -d | ' * n + 'bash'):
        for ps in (False, True):
            t = time.process_time()
            flat = lines(c, ps) + lines(c, ps, True)
            assert time.process_time() - t < 5 and len(flat) <= 2 * u.WORK, c[:40]


def test_the_rules_judge_the_inner_commands(tmp_path, monkeypatch):
    from crafty.lib import guard as g
    monkeypatch.setattr(g, 'write_log', lambda *a, **k: None)

    def run(c, tool='Bash', ok=False):
        x = g._Guard({'tool_name': tool, 'cwd': tmp_path.as_posix(), 'agent_type': 'devy', 'agent_id': 'a', 'tool_input': {'command': c}})
        x.live, x.live_ok = (tmp_path / 'live').as_posix(), ok
        x.live_file = lambda p, base: 'live/' in str(g.resolve(p, base) or '').replace('\\', '/') + '/'
        try:
            x.run()
        except g._Done as d:
            o = json.loads(d.out)['hookSpecificOutput']
            return o.get('permissionDecisionReason', '') if o.get('permissionDecision') == 'deny' else ''
        return ''

    def guard_step(c):
        """Seconds the added step takes."""
        x = g._Guard({'tool_name': 'Bash', 'cwd': tmp_path.as_posix(), 'agent_type': 'devy', 'agent_id': 'a', 'tool_input': {'command': c}})
        x.raw, x.hc_exe, x.hc_noun = c, 'glab|gh', 'mr|pr'
        t = time.process_time()
        try:
            x.check_inner()
        except g._Done:
            pass
        return time.process_time() - t
    live = (tmp_path / 'live').as_posix()
    for cmd in (f'rm -rf {live}/a', f'cp a {live}/a.py', f'touch {live}/a.py', 'git push --force origin main', 'git commit --no-verify -m x', 'git worktree remove ../x', 'taskkill /F /IM a.exe', 'adb kill-server', 'mysql -h db.example -u a'):
        assert run(cmd), cmd
        for t in ('for f in a; do {}; done', 'if true; then {{ {}; }}; fi', 'f() {{ {}; }}; f', 'f() ( {} ); f', 'C="{}"; eval "$C"', 'bash -c "{}"', 'bash -c \'eval "{}"\''):
            assert run(t.format(cmd)), t.format(cmd)
        for b in '\u00a0\v\u3000':   # a letter to bash wherever it stands
            assert run(f'if true; then {cmd}; fi; echo a{b}b') and run(f'X=$(echo {b}# ; {cmd}\n)') and run(f'bash -c "{cmd}"; $(echo {b}# )\n)'), (cmd, ascii(b))   # the last: its first line runs
    glob = f'sed -i s/x/y/ {live}/*.py'   # check_in_place over the live kit: the glob counts as its folder
    assert 'live kit' in run(glob) and not run(glob, ok=True) and not run('sed -i s/x/y/ src/*.py')
    end = 'eval "git push --force origin main"'
    for b in '\u00a0\v\f\x1c\x85\u2028\u3000':   # a letter to bash where a $(...) ends too
        for c in (f'X=$(case a{b}b in *) echo;; esac; {end})', f'X=$(echo a;{b}case x in b); {end}', f'X=$(cat <<E{b}F\n)\nE{b}F\n); {end}', f'X=$(cat <<{b}E\n)\n{b}E\n); {end}', f'X=$(echo {b}# ); {end}'):
            assert run(c), ascii(c)
    t, rx = time.process_time(), re.compile(r'(\w+)\s*(?:=|$)')
    for i in range(400000):   # no guard code: what this machine needs under this load
        rx.match(f'ls -{i}')
    yard = time.process_time() - t
    t = time.process_time()
    run('ls\n' * 6666)   # plain lines, as many as the longest below
    plain = time.process_time() - t
    assert plain < 60 * yard, (plain, yard)   # a guard slow on every command slows the measure below too
    for c in ('if\n' * 6666, 'if\nthen\n' * 2000, '!\n' * 2000, 'if\n' * 6000 + 'then', 'if\n' * 6000 + 'env_y', 'if\r\n' * 6000 + 'env_y', '! ' * 9000 + '; do'):   # 70 s: a run of keywords was read from each of them
        t = time.process_time()
        run(c)
        assert time.process_time() - t < 4 * plain, (c[:9], plain)
    for n, bad in ((20000, True), (120, True), (90, False)):   # 20,000: 360 s, each rule read the run from each of its lines
        for b in ('\r', '\n', '\r\n', '\n '):
            t = time.process_time()
            assert bool(run('echo a' + b * n + 'b')) is bad and time.process_time() - t < 3, (n, ascii(b))
    for c in ('coproc N while a; do git push --force origin main; done', 'echo a\\ # ; git push --force origin main'):
        assert run(c), c
    for c in ("echo a `\n# it's\niex 'git push --force origin main' <# that's #>", "echo a` # it's\niex 'git push --force origin main'", "echo `;# it's\niex 'git push --force origin main'", "iex\r'git push --force origin main'"):   # the second reading costs the first nothing
        assert run(c, 'PowerShell'), c   # ref-ok: the tool name
    for c in ('for f in a b; do cp $f out/; done', 'bash -c "npm run lint > o.txt 2>&1"', 'eval "$(ssh-agent)"', 'if [ -f a ]; then rm a; fi', 'x() { rm -rf build; }; x', 'for f in a; do sleep 9 & P=$!; kill $P; done', 'X=$(case "$(uname -s)" in Linux*) echo a;; esac); rm a.txt', 'X=$(cat <<\\EOF\nit is (\nEOF\n); rm a.txt', 'X=$(echo case a in b); rm a.txt', 'X=$(echo $(( (n<<2) ))); rm a.txt',
              'while read -r l; do echo "$l"; done < a.txt'):
        assert not run(c), c
    for c in ('for f in ' + ' '.join(f'a{i}' for i in range(60)) + '; do X="$X $f"; done', "bash -c '" + 'A="x" ' * 60 + "ls'", 'for f in a; do ' + 'curl (' * 3000 + '; done', "bash -c '" + 'git x; ' * 3000 + "'", 'if a; then ' + 'rm x; ' * 3000 + 'fi'):
        assert guard_step(c) < 5, c[:40]
    asked = []
    monkeypatch.setattr(g.proc, 'git', lambda *a, **k: asked.append(a) or g.proc.ExeResult(1, '', ''))
    guard_step('for b in ' + ' '.join(f'n{i}' for i in range(200)) + '; do git -C ../$b push; git -C $b push; done')
    assert len(asked) <= 60 and not g._git_left   # a git process per line: counted
    for c in ('X=$(printf "git push --force"); eval "$X"', 'base64 -d rm | bash', 'for f in a; do rm x', 'X=$(cat list); eval "$X"; rm a.txt'):   # not in sight or no whole command: the answer to the typed command stands
        assert not run(c), c
    for d in ('live', 'src'):   # main refuses a cd to a missing folder
        (tmp_path / d).mkdir()
    for c in (f'enter() {{ cd {live}; }}\n(enter; ls); touch a.py', 'enter() { cd ..; }\nenter; (cd live; ls); touch a.py', 'build() { (cd src && ls); }\nbuild\nbash -c "cd live; ls"\ntouch a.py',
              'main() { say "build && git push --force origin main is refused"; ls; }\nsay() { echo "$@"; }\nmain', f'main() {{ fmt < {live}/a.py; }}\nfmt() {{ tee "$@"; }}\nmain'):   # a cd inside a called function; a helper after its caller
        assert not run(c), c
    assert run('if a; then f() { git push --force; }; else f() { :; }; fi; f')


@pytest.mark.real
def test_an_odd_blank_ends_a_word_like_a_space(tmp_path):   # it was never stepped over: one call filled the memory (2026-12-24)
    texts = ('echo hi~x', 'git~stash', 'git stash~x', 'git push~--force origin main', 'start~a.md', 'echo a >~x.txt', 'echo a;~git~stash', '~git stash', 'if (1) {~git~stash~}', '$x~=~1;~git stash', 'git status~', 'X=~git push --force origin main')
    calls = [('PowerShell', t) for t in texts] + [('Bash', f'pwsh -c "{t}"') for t in texts if '$' not in t]   # ref-ok: the PowerShell tool's commands

    want = judge(tmp_path, calls)
    assert sum(x[0] == 'deny' for x in want) >= 10
    for blank in '\u00a0\v\f\u2028\u3000':
        assert [[x.replace(blank, ' ') for x in row] for row in judge(tmp_path, calls, blank)] == want, ascii(blank)
    data, letters, comment = judge(tmp_path, [('PowerShell', "$b = @'\nit's a~b\n'@\nkitbag.py note find x"), ('Monitor', 'echo a~b; kitbag.py note find x'), ('PowerShell', 'echo a\x1c# ; git stash')], '\u00a0')   # ref-ok: the PowerShell tool's commands
    assert 'a\u00a0b' in data[2] and 'a\u00a0b' in letters[2]   # a here-string's text and a bash word go out as typed
    assert comment[0] == 'deny'   # U+001C starts no comment: the stash runs


@pytest.mark.real
def test_a_link_an_ignored_folder_or_an_empty_word_hides_no_private_file(tmp_path):   # 2026-12-24: each printed a made-up private file
    from crafty.lib import guard_localenv as gl
    root = tmp_path / 'r'   # no private file at its top: a missed folder shows
    for d in ('far/in', 'c/two/z', 'c/plain', 'r/my src', 'odd one'):
        (tmp_path / d).mkdir(parents=True)
    for f in ('r/a.py', 'r/d/x.py', 'r/e/.env', 'c/.aws/config', 'c/two/a/kube/config', 'c/plain/a.txt', 'c/repo/conf/x.local.json', 'c/repo/a.local.yml', 'r/my dir/.env', 'c/git/cfg/.env', 'odd one/.env'):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text('{"password": "made_up"}\n', encoding='utf-8')
    (tmp_path / 'c/repo/.gitignore').write_text('conf/\n*.local.yml\n', encoding='utf-8')   # rg skips an ignored file, not an ignored folder it is given
    subprocess.run(['git', 'init', '-q', str(tmp_path / 'c/repo')], check=True)
    subprocess.run(['git', 'init', '-q', str(tmp_path / 'c/git')], check=True)
    subprocess.run(['git', '-C', str(tmp_path / 'c/git'), 'add', '-f', '.'], check=True)
    (tmp_path / 'c/git/cfg/.env').write_text('PASSWORD=made_up_2', encoding='utf-8')
    for link, to in (('c/two/z/.kube', 'c/two/a/kube'), ('c/two/a/.kube', 'c/two/a/kube'), ('c/plain/venv', 'c/.aws'), ('r/lnk', 'c/.aws'), ('r/clnk', 'c/repo/conf'), ('far/in/lnk', 'c/.aws'), ('far/in/up', 'far')):
        if os.name == 'nt':
            __import__('_winapi').CreateJunction(str(tmp_path / to), str(tmp_path / link))
        else:
            (tmp_path / link).symlink_to(tmp_path / to, target_is_directory=True)
    run = lambda c, tool='Bash': gl.check_secrets({'raw': c, 'config': {}, 'hook': {'tool_name': tool, 'cwd': root.as_posix()}})
    t = time.process_time()
    ps = ('Get-ChildItem e -Force | ForEach-Object { Get-Content $_.FullName }', 'gci -r -fo e | sls KEY', 'gci e | % { gc $_ }', 'foreach ($f in gci e -Force) { gc $f.FullName }', '$l = gci e -Force; $l | gc', 'gc (gci e -Force)', 'Select-String KEY lnk\\*',
          'Select-String KEY e\\*', 'Get-Content e\\*', 'cd e; gci | gc', 'cd lnk; gc *', '$d = "e"; gci $d | gc', 'gci $d | gc', 'gci | gc; cd d', 'gci -Recurse | sls KEY', '[IO.Directory]::GetFiles("e") | % { [IO.File]::ReadAllText($_) }', 'cp e\\* d', 'dir ..\\r\\e | gc',
          '"e" | % { gci $_ -Force } | gc', '$p = "e\\*"; gc $p', 'gci -Path:e | gc', '$d = "d"; $d = "e"; gci $d | gc', 'cd d; cd ..; ' * 13 + 'gci e | gc')
    assert not [c for c in ps if not run(c, 'PowerShell')]   # ref-ok: the PowerShell tool
    assert not [c for c in ('-NoProfile -Command "gci e -Force | % { gc $_.FullName }"', '"gci e | gc"', '-c gci e \\| gc', "-nop -c 'gci e | gc'") if not run('powershell ' + c)]   # ref-ok: typed launchers
    assert not [c for c in ('powershell -c "gci d | gc"', 'powershell -File a.ps1 "gci e | gc"', "cat > d/a.ps1 <<'E'\ngci e | gc\nE") if run(c)]   # ref-ok: typed launchers
    assert not [c for c in ('gci d -r | sls KEY', 'gci d | % { gc $_.FullName }', 'gci -r | select Name', 'gc a.py', 'gc d\\*.py', '$k = "HKLM:\\Software"; gci $k | select Name; gc a.py', 'Get-Process | sort CPU', 'gci d -r -Filter *.py | gc', 'ls; tasklist | findstr java', 'cd d; cd ..; ' * 13 + 'gc a.py', 'cd e; ls; Copy-Item ../a.py ../d') if run(c, 'PowerShell')]   # ref-ok: the PowerShell tool  # arch-ok: a typed text, nothing runs
    assert not run('git commit -m "guard: powershell can\'t open ' + ' '.join(f'D:\\a{i}' for i in range(40)) + '"')   # 24 backslashes took over 15 s   ref-ok: a message, nothing runs
    assert time.process_time() - t < 9
    (tmp_path / 'c/git/src').mkdir()
    held = ['grep -rn KEY lnk | sort', 'cd lnk; grep -rn KEY . | sort', 'rg KEY lnk', 'find lnk -type f | xargs sort', 'cp -r lnk/. d/new', 'grep -Rn KEY ../far | sort',
            'cd ../c/two/a; grep -r token kube .kube | sort', 'cd ../c/two/a; cp -r kube .kube ../out', 'cd ../c/two; tar chf - .', 'cd ../c/two; cp -rL . ../out', 'cd ../c/two; find . -type f | xargs cat', 'grep -Rn KEY ../c/plain', 'rg -L KEY ../c/plain',
            'rg KEY ../c/repo/conf', 'rg KEY clnk', 'cd ../c/repo/conf; rg KEY .', 'cd clnk; rg KEY', 'rg -L KEY clnk', 'rg -uu KEY clnk', 'rg --no-ignore KEY clnk', 'rg -uu KEY ../c/repo', 'rg --no-ignore KEY ../c/repo', 'rg -uu KEY lnk', 'rg --no-ignore KEY lnk',
            'for t in "a" " "; do grep -r $t d; done | sort', "for t in ''; do grep -r $t d; done | sort",
            'X=$(true); grep -rn $X d | sort', 'find $nope -maxdepth 1 -type f | xargs cat', 'git ls-files $nope | xargs cat', 'cat $(git ls-files $nope)', 'grep.exe -r $(true) d | sort', 'rg -uu -M 200 $(true) d', 'rg -uu -j 4 $(true) d',
            'grep -r -D skip $(true) d | sort', 'grep -r $(echo $(echo $(true))) d | sort',
            'for t in a b; do :; done; unset t; grep -r $t d | sort', 'for t in a b; do read t; grep -r $t d; done | sort', 'echo for t in a b; grep -r $t d | sort', 'grep -r $t d | sort; for t in a b; do :; done',
            'X=a; unset X; grep -r $X d | sort', 'X=a true; grep -r $X d | sort', '(X=a); grep -r $X d | sort',
            'D=d; cat "$D"/../e/.en*', 'cat "$PWD"/e/.e*', 'for f in "e"/.*; do cat "$f"; done', 'R=$(realpath e); cat $R/.env', 'R=`realpath e`; cat "$R"/.e*', 'D=$(dirname e/x); cat $D/.e*', 'D=${X:-e}; cat $D/.e*', 'grep -n KEY $(grep -rl KEY $nope)',   # an open part after a quote; a value from $(..)
            'for s in d e; do cat $s/.e*; done', 'for s in */; do head -3 "$s".e*; done', 'D=$(realpath e); grep -rn KEY $D d', 'cat "my dir"/.e*', 'grep -rn KEY "my dir" d', 'find d "my dir" -type f | xargs cat',
            *('cd ../c/git; ' + c for c in ('cat $(git diff --name-only | grep env)', 'git diff --name-only | grep -v py | xargs cat', "git status | grep modified | awk '{print $2}' | xargs cat", 'git diff --name-status | grep M | cut -f2 | xargs cat', 'git -c diff.renames=false diff --name-only | grep src | xargs cat', "git diff --name-only | grep src | sed s/src/cfg/ | xargs cat", 'cat $(git diff --name-only)', 'for f in $(git diff --name-only); do cat $f; done', 'git diff --name-only | while read f; do cat $f; done', 'git diff --cached --name-status | cut -f2 | xargs cat', 'git status --porcelain | cut -c4- | xargs cat')),
            *('cd ../c/git; ' + c for c in ('git diff --name-only -z | xargs -0 cat', 'git --no-pager diff --name-only | xargs cat', 'git diff --name-only 2>/dev/null | xargs cat', 'git -C . ls-files | xargs cat', '{ git diff --name-only; } | xargs cat', 'git diff --name-only |\n xargs cat', 'cat $(cd . && git diff --name-only)', 'while read f; do cat $f; done < <(git ls-files)', 'echo "$(sort $(git diff --name-only))"', 'git diff --name-only nope..HEAD | xargs cat')),
            'git -C ../c/git diff --name-only | xargs cat', 'cd ../c/git/src && sort "$(git rev-parse --show-toplevel)/cfg/.env"',
            'D=$(realpath .)/e; cat $D/.e*', 'cd ../c/git/src; cat "$(git rev-parse --show-toplevel || pwd)"/cfg/.e*', "ssh box 'cd $(git rev-parse --show-toplevel) && cat .env'",
            *(f'for d in api web; do {c}; done' for c in ('ssh box "cat srv/$d/.env"', 'docker exec box cat $d/.env', 'ln -s e $d; sort $d/.env')), 'for d in ' + ' '.join(f'z{i}' for i in range(17)) + ' e; do sort $d/.env; done',
            'cd ../c/"git" && sort "$(git rev-parse --show-toplevel)/cfg/.env"', 'cd e && sort "$(git rev-parse --show-toplevel 2>/dev/null || pwd)/.env"', "env -C ../c/git sh -c 'sort $(git rev-parse --show-toplevel)/cfg/.env'",
            "oc exec pod -- sh -c 'cat $(git rev-parse --show-toplevel)/.env'", 'D=d; D=e; A=1; B=1; C=1; F=1; unset A B C F; cat $D/.e*; echo $A$B$C$F', "find e -type f -exec sh -c 'sort \"$@\" >&2' _ {} + | wc -l",
            'cat "$(realpath e)"/.e*', 'D="$(cd e && pwd)"; cat "$D"/.e*', 'D=$(realpath .); grep -rn made $D d', 'grep -rn made "$(realpath .)" d',
            'N=`find d -name "*.py" | wc -l`; echo $N; tar cf - $(git rev-parse --show-toplevel)/e | tar xOf -', *(f'N=$({c}); tar cf - $(git rev-parse --show-toplevel)/e | tar xOf -' for c in ('find "my src" -type f | wc -l', 'find d ${x%|*} . -type f | wc -l', 'find "my src" -type f')), 'N=$(find . -type f | wc -l); tar cf - $(git rev-parse --show-toplevel)/e | tar xOf -', 'grep -r $(true) a.py | sort', 'grep -r $(true) d | sort', 'grep -r `true` d | sort', 'grep -r KEY $(true) | sort', 'grep -rn $nope d | sort', 'grep -r -A 3 $(true) d']
    assert not [c for c in held if not run(c)]
    for d in ('clean', 'my repo'):
        (tmp_path / d).mkdir()
        subprocess.run(['git', 'init', '-q', str(tmp_path / d)], check=True)
    (tmp_path / 'my repo/.env').write_text('PASSWORD=made_up', encoding='utf-8')
    top = '"$(git rev-parse --show-toplevel)"'   # the repo of the folder the call goes to, not the one it starts in
    tops = (f'grep -rn KEY {top} | sort', f'find {top} -type f -print0 | xargs -0 awk 1', f'find {top} -type f | while read -r f; do sort "$f"; done')
    assert not [(go, c) for go, cs in (('../c/"git"', (*tops, f'sort {top}/cfg/.env')), ('../my\\ repo', tops)) for c in cs
                if not gl.check_secrets({'raw': f'cd {go} && {c}', 'config': {}, 'hook': {'tool_name': 'Bash', 'cwd': (tmp_path / 'clean').as_posix()}})]
    free = ['find e -type f | wc -l', 'cd ../c/git; cat $(git diff --name-only | grep py)', 'cd ../c/git; git diff --name-only | grep "src/" | while read f; do cat $f; done', 'D=../c/git; cd $D; diff -r "$(git rev-parse --show-toplevel)" src', 'N=$(git ls-files "../odd one" | wc -l); echo $N', 'N=$(find d "../odd one" -type f | wc -l); echo $N', 'N=$(git ls-files $nope | wc -l); echo $N', 'cd ../c/git; [ -z "$(git status --porcelain)" ] && echo clean', 'cd ../c/git; git status --porcelain | wc -l', 'cd ../c/git; if ! [ -z "$(git status -s)" ]; then echo x; fi', 'cd ../c/git; comm -12 <(git diff --name-only | sort) <(git ls-files | sort)', 'cd ../c/git; echo $(git diff --stat); git diff --name-only | sort', 'cd ../c/repo; cat $(git diff --name-only)', 'grep -n KEY -A2 $(grep -rl KEY d)', 'echo "$(git ls-files $nope | wc -l)"', 'for x in a b; do [ -z "$(git ls-files $x)" ] && echo $x; done', 'cat "d"/*.py', 'D=$(realpath d); cat $D/*.py', 'grep -rn KEY $(true) d', 'grep -rn "$nope" d', 'for t in a b; do grep -rn $t d; done', 'for t in "a" "b"; do grep -rn $t d; done', 'grep -rn KEY ../c/plain', 'rg KEY ../c/plain', 'rg KEY ../c/repo', 'cd ../c/repo; rg KEY', 'X=a; grep -rn $X d']
    assert not [c for c in free if run(c)]
    t = time.process_time()
    run('for k in ' + ' '.join(f'"some words {i} here\\|and more"' for i in range(30)) + '; do grep -n -i "$k" a.py; done; grep -rn $k d')   # 13 quoted words took over 35 s
    assert time.process_time() - t < 3


@pytest.mark.real
def test_a_hash_after_a_blank_the_shell_does_not_know_hides_nothing(tmp_path):   # each shell asked with a harmless echo, 2026-12-24
    end = 'taskkill /F /IM a.exe'
    hidden = [('Bash', t.replace('~', b)) for b in '\r\v\f\x1c\x1f\x85\u00a0\u2028\u3000' for t in ('echo a~# ; git stash', f'echo a~# ; {end}', 'for f in a; do echo a~# ; git stash; done', f'bash -c "echo a~# ; {end}"')]
    hidden += [('Bash', f'cmd /c "echo a # & {end}"'), ('Bash', f'pwsh -c "echo a\x1c# ; {end}"'), ('Monitor', 'echo a\u00a0# ; git stash')]   # ref-ok: typed launchers
    hidden += [('PowerShell', t) for t in ('echo a\x1c# ; git stash', f'echo a\x1f# ; {end}', f'if (1) {{ echo a\x1c# ; {end} }}')]   # ref-ok: the PowerShell tool's commands
    hidden += [('Bash', f'bash -c "echo a\u00a0# ; {x}"') for x in ('git push --force origin main', 'adb kill-server', 'git commit --no-verify -m x')] + [('Bash', 'if true; then git stash; fi; echo a\v\u00a0# b')]
    # refused before the second reading, and still: the quote after such a # would hide the next line in that reading alone
    hidden += [(t, f"echo a\x1c# it's\n{end}\necho b # it's") for t in ('Bash', 'PowerShell')] + [('Bash', f"cmd /c \"echo a # ' & x\n{end}\"")]   # ref-ok: the PowerShell tool's commands
    free = [(t, f'echo a{b}# ; git stash ; {end}') for t in ('Bash', 'PowerShell', 'Monitor') for b in ' \t\n'] + [('PowerShell', f'echo a{b}# ; git stash ; {end}') for b in '\u00a0\u3000']   # ref-ok: the PowerShell tool's commands
    free += [('Bash', f'pwsh -c "echo a{b}# ; {x}"') for b in '\u00a0\v\u3000' for x in (end, 'git stash')] + [('Bash', f"cat > work/agents/a/x.ps1 <<'E'\necho a\u00a0# ; {end}\nE\npwsh -File work/agents/a/x.ps1")]   # ref-ok: typed launchers
    free += [('Bash', f"cmd /c \"bash -c 'echo a # ; {end}'\"")]
    free += [('Bash', t) for t in ('echo a\u00a0# b ; ls', "echo 'a\u00a0# b' # ; git stash", f'ls\r\n# ; {end}\r\nls', 'cmd /c "echo a # b"')]
    assert [c for c, x in zip(hidden, judge(tmp_path, hidden)) if x[0] != 'deny'] == []
    assert [c for c, x in zip(free, judge(tmp_path, free)) if x[0] == 'deny'] == []
    from crafty.lib.guard_kill import kill_why   # Monitor's own way: guard_client asks this one alone
    assert kill_why(f'echo a\u00a0# ; {end}') and kill_why(f'cmd /c "echo a # & {end}"') and not kill_why(f'echo a # ; {end}')
    t = time.process_time()
    assert not kill_why('echo kill' + '\u00a0' * 40000 + 'b') and time.process_time() - t < 3   # 11 s: each blank of the run was a start


def test_a_quote_that_opens_nothing_and_a_gate_text_hide_no_command(tmp_path):   # 2026-12-24: a git stash after an apostrophe in a comment ran
    from crafty.lib.guard import judge as ask
    gate = 'python -X utf8 k/crafty.py gate -Dir . -Log o.txt'
    asked = lambda c: ask(c, tmp_path.as_posix())[0] == 'deny'
    for end in ('git stash', 'git stash pop', 'git push --force origin main', 'git worktree remove ../x'):
        for c in (f"# it's\necho 'a '; {end}; echo 'ok'", f"echo it\\'s; {end}; echo it\\'s", f"echo $'it\\'s'; {end}; echo 'x'", f'echo "a" \\" b; {end}; echo \\"', f"ls # don't\n{end}\necho 'x'",
                  f"{gate} -Cmd 'a; {end}'", f'{gate} -NeedGB 2 -Cmd "a && {end}"', f"python k/crafty.py gate '{end}' -Dir .", f"{gate} -cmd='{end}'", f"cd x && {gate} -Cmd 'bash -c \"{end}\"'"):
            assert asked(c), c
    for c in ("# don't git stash\nls", "ls # it's; git stash", 'echo "a \\"b\\"; git stash"', "echo \"it\\'s; git stash\"", "cat <<'E' > o.txt\nit's; git stash\nE", f"{gate} -Cmd 'npm test; ls'", f"{gate} -Cmd 'echo \"a; git stash\"'",
              "python k/x.py gate -Cmd 'git stash list'"):
        assert not asked(c), c


def test_the_second_reading_uses_a_decision_once(tmp_path, monkeypatch):
    from crafty.lib import guard as g, guard_localenv as gl
    used = []
    monkeypatch.setattr(gl.proc, 'kit_cmd', lambda *a, **k: (used.append(a), SimpleNamespace(code=0, err='', out='WORD yes' if len(used) == 1 else 'used'))[1])
    change = 'KIT_DECISION=dec-x aws elasticbeanstalk update-environment --environment-name env-a'
    for tool, cmd in (('Bash', f'{change}; echo a\u00a0# b'), ('PowerShell', f"iex '{change}'; echo a\x1c# b")):   # ref-ok: the PowerShell tool's commands
        used.clear()
        try:
            g._Guard({'tool_name': tool, 'cwd': tmp_path.as_posix(), 'agent_type': 'devy', 'agent_id': 'a', 'tool_input': {'command': cmd}}, True).run()
        except g._Done as d:
            assert '"deny"' not in d.out, d.out
        assert len(used) == 1, cmd


def test_a_judged_command_leaves_no_trace(kit_env, tmp_path, monkeypatch):   # 2026-12-24: a reviewer's probe sent real STOP messages to the board
    from crafty import guard_client
    from crafty.lib import guard as g, guard_localenv as gl, runtimes, supervise_report
    left = []
    trace = lambda name, out=None: lambda *a, **k: (left.append(name), out)[1]
    for mod, name, out, *as_ in ((g, 'write_log', None), (sys.modules['crafty.lib.guard_rules'], 'write_log', None, 'no-task'), (supervise_report, 'send_board_msg', None), (gl.proc, 'kit_cmd', SimpleNamespace(code=0, err='', out='WORD yes')),
                           (runtimes, 'use_runtime', 'leased'), (g.host, 'mr_tracked', False), (g.host, 'invoke', None), (guard_client, 'repeat_why', ('why', 'alert', 'ref'))):
        monkeypatch.setattr(mod, name, trace(*as_ or [name], out))
    monkeypatch.setattr(g.config.conf(), 'tracker_type', 'clickup')   # none: the merge rule ends early
    monkeypatch.setattr(runtimes, 'runtime_names', lambda: ['box'])
    monkeypatch.setattr(runtimes, 'setting', lambda k, d=None: 'mybox' if k.endswith('.match') else d)
    monkeypatch.setattr(g.host, 'host_cli', lambda *a: [{'exe': 'glab', 'noun': 'mr'}])
    calls = ['git stash', 'KIT_DECISION=dec-x aws elasticbeanstalk update-environment --environment-name env-a', 'mybox run', 'KIT_NO_TASK=x glab mr merge 1 -R g/r', 'glab mr merge 1 -R g/r']
    hook = lambda c: {'tool_name': 'Bash', 'cwd': tmp_path.as_posix(), 'agent_type': 'devy', 'agent_id': 'a', 'session_id': 's', 'transcript_path': __file__, 'tool_input': {'command': c}}
    for c in calls:   # a script's own _Guard, session and all
        try:
            g._Guard(hook(c)).run()
        except g._Done:
            pass
    assert [g.judge(c, tmp_path.as_posix())[0] for c in calls[:3]] == ['deny', 'deny', ''] and set(left) <= {'mr_tracked'}   # that one reads the local tracking file
    for c in calls:
        g.guard(json_=json.dumps(hook(c)))
    assert {'write_log', 'no-task', 'send_board_msg', 'repeat_why', 'kit_cmd', 'use_runtime', 'invoke'} <= set(left)   # the hook keeps every one


def test_a_name_in_a_for_list_opens_no_file(monkeypatch):
    """Rule open-file: the names of a bash for list are data in every form; a file at a command's place is still refused."""
    from crafty.lib import guard
    monkeypatch.setenv('KIT_GUARD_OS', 'windows')
    g = guard._Guard({'tool_name': 'Bash', 'tool_input': {'command': 'x'}, 'cwd': '.'})
    g.hl, do = '', '; do wc -l "$f"; done'

    def opens(c):
        g.raw, g.rw_cmd = c, None
        try:
            return g.check_open() or g.rw_cmd
        except guard._Done:
            return 'deny'
    for c in ('a b/X.md', 'a \\\n b/X.md', 'a \\\n b/x.py', '{a,b}/X.md', '$(ls) b/X.md'):
        assert not opens(f'for f in {c}{do}'), c
        assert opens(f'for f in {c}; do b/X.md; done') and opens(f'for f in {c}{do}; b/X.md'), c
    for c in (f'for f in a $(b/X.md){do}', '# ; for f in a \\\nb/X.md\ndo', 'for f in a \\\\\nb/X.md\ndo',   # each runs b/X.md
              "while cat <<'E\\'\nfor f in a \\\nE\\\nb/X.md\ndo break; done", "while cat <<'E'\nfor f in a \\\nE\ndo b/X.md; break; done\ncat <<'E'\nx\nE",
              'for f in $(while : #) a \\\nb/X.md\ndo break; done); do echo $f; done', 'for f in $(case x in x) b/X.md\ndo-x;; esac); do echo $f; done',
              'for f in $(case x in x) while $(:) b/X.md\ndo break; done;; esac); do echo $f; done', "while cat <\\\n<'E\\'\nfor f in a \\\nE\\\nb/X.md\ndo break; done"):
        assert opens(c), c
    for c in ('for f in a \\\nb/X.md\ndo-x', 'echo x | pwsh -c -; for f in a \\\nb/X.md\ndo :; done'):   # no plain list: read word by word   ref-ok: guard input
        assert opens(c), c
    for c in ('while {}; do :; done', 'until {}; do :; done', 'if {}; then :; fi', 'while ! {}; do :; done', 'if a; then :; elif ! {}; then :; fi'):   # a condition runs its file
        assert opens(c.format('b/X.md')) and opens(c.format('X.md')) and opens(c.format('x.py')) and not opens(c.format('grep a b/X.md')), c
    for c in ('for f in $(ls test/case/*.py) \\\n  b/x.py; do echo $f; done', 'for f in $(git ls-files | grep -i case) \\\n  README.md; do echo $f; done',   # a name with case in it
              "bash D:/w/run.sh && git commit -F - <<'E'\nfix: x\n\nif code is 0 it ends\nwhile x.py runs\nE", "bash D:/w/run.sh\npython - <<'E'\nif args.json and files:\n    print(1)\nE", 'if code --version; then :; fi'):   # text, no condition
        assert not opens(c), c
    assert opens(f'x.py; for f in a \\\n b/x.py{do}') == f'python -X utf8 x.py; for f in a \\\n b/x.py{do}'   # the list stays as typed


@pytest.mark.real
def test_text_and_names_a_call_only_holds_refuse_nothing(tmp_path):
    (tmp_path / 'a.md').write_text('x', encoding='utf-8')
    (tmp_path / '.env').write_text('A=1', encoding='utf-8')
    (tmp_path / 'sub/x').mkdir(parents=True)
    (tmp_path / 'sub/x/.env').write_text('A=1', encoding='utf-8')
    (tmp_path / 'x').write_text('x', encoding='utf-8')
    (tmp_path / 'other').mkdir()
    kit, doc = 'python -X utf8 k/bossy.py learn -Skill revy -Text ', "cat > {} <<'E'\nbash -c 'git stash'\nE\n"
    free = ['cp D:/x/{a,b}.py .']
    held = ['{ ./a.md; }', '{a,b}.md', kit + '"$(git stash)"', 'eval ' + kit + "'a; git stash'", 'echo ' + kit + "'a; git stash' | bash", 'git stash'] + [
        doc.format(f) + run for f, run in (('w/s.sh', 'bash w/s.sh'), ('w/s.txt', 'bash w/s.txt'), ('w/s.md', '. w/s.md'), ('w/s.md', 'chmod +x w/s.md; ./w/s.md'))] + [
        "printf 'a\\n' > D:/x.txt", "printf '\\n x > D:/x.txt' | bash"]
    held += [doc.format('w/c.py') + 'python -X utf8 w/c.py', "printf '\\n echo a > D:/x.txt\\n' > w/s.sh; echo it\\'s; bash w/s.sh; echo it\\'s"]
    late, shown = "echo {}'next: bossy.py learn -Text '; git stash pop; echo 'ok'", "printf '\\n echo a > D:/x.txt\\n'"   # what the review of 2026-12-24 got past the first try
    held += [late.format(''), 'cat <<E\nit\'s\nE\n' + late.format(''), 'python -X utf8 w.py -Body "bash -c \'git stash\'"', doc.format('w/c.py').replace('bash -c', 'os.' + 'system("bash -c').replace("stash'", "stash'\")") + 'python -X utf8 w/c.py',
             f'{{ echo a; {shown}; }} | bash', f'{shown} > >(bash)', f'{shown} > w/s.sh; bash w/s.sh', f'{shown} > w/s.sh; chmod +x w/s.sh; ./w/s.sh', f'{shown} > w/s.sh; . w/s.sh',
             ]
    left = ['grep -r A . | head', 'grep -r A.md | head', 'grep -r -f a.md | head', 'grep -r A --exclude-from a.md | head', 'cd other; cd ../sub; grep -r A x | sort', 'ls; cd sub; grep -r A x | sort']
    got = judge(tmp_path, [('Bash', c) for c in free + held])
    assert [c for c, g in zip(left, judge(tmp_path, [('Bash', c) for c in left])) if g[0] == 'deny' or '--exclude=' not in str(g)] == []   # a whole search runs, the .env left out
    assert [c for c, g in zip(free, got) if g[0] == 'deny'] == [] and [c for c, g in zip(held, got[len(free):]) if g[0] != 'deny'] == []


def test_a_long_call_of_many_git_words_is_refused_at_once(tmp_path):   # 2026-12-24: 1000 of them beside a kit script took 50 s
    import time
    from crafty.lib.guard_localenv import private_command
    t0 = time.time()
    assert 'char command' in (private_command('python kitlib/crafty/crafty.py dir; ' + 'git diff ' * 1000, tmp_path.as_posix()) or '')
    assert time.time() - t0 < 5


def test_a_plain_function_named_read_text_is_read_like_open():   # it crashed the check
    from crafty.lib.guard_localenv import _py_opens
    assert [x for _, x in _py_opens("from h import read_text\nprint(read_text('.env'))", 'a.py')] == ['.env']


def test_agent_id_spoof_is_denied(monkeypatch, tmp_path):
    """A subagent that sets CLAUDE_AGENT to another board agent's id is denied; its own id, a test id or the main session pass."""
    from crafty.lib import guard_scripts as gs
    board = tmp_path / 'board'
    board.mkdir()
    for a in ('devy-a', 'devy-b'):
        (board / f'{a}.json').write_text(json.dumps({'agent': a, 'status': 'paused'}), encoding='utf-8')
    monkeypatch.setattr(gs.paths, 'kit_path', lambda n, *x, **k: str(board))
    (tmp_path / 's1' / 'subagents').mkdir(parents=True)
    use = {'type': 'tool_use', 'input': {'command': "export CLAUDE_AGENT='devy-a'; ls"}}
    (tmp_path / 's1' / 'subagents' / 'agent-x1.jsonl').write_text(json.dumps({'message': {'content': [use]}}) + '\n', encoding='utf-8')
    run = lambda cmd, sub='x1': gs.check_agent_id({'raw': cmd, 'hook': {'agent_id': sub, 'transcript_path': str(tmp_path / 's1.jsonl')}})
    assert 'rule agent-id' in run('CLAUDE_AGENT=devy-b python -X utf8 devtools.py cases add T1 c.json --replace')
    assert run('CLAUDE_AGENT=test:T1@r ls') is None   # no board agent
    assert run('CLAUDE_AGENT=devy-b ls', sub='') is None   # the main session
    with monkeypatch.context() as mp:   # its own id: no board read
        mp.setattr(gs, '_ls', pytest.fail)
        assert run('export CLAUDE_AGENT=devy-a; ls') is None
    (board / 'devy-c.json').write_text(json.dumps({'agent': 'devy-c', 'status': 'left'}), encoding='utf-8')
    wf = tmp_path / 's1' / 'subagents' / 'workflows' / 'wf_1'
    wf.mkdir(parents=True)
    (wf / 'agent-x2.jsonl').write_text(json.dumps({'message': {'content': [use]}}) + '\n', encoding='utf-8')
    assert 'rule agent-id' in run('export CLAUDE_AGENT=devy-c && python -X utf8 devtools.py cases add T1 c.json', sub='x2')   # a workflow agent, a left owner
    assert 'rule agent-id' in run('for ag in devy-b; do CLAUDE_AGENT=$ag python -X utf8 devtools.py cases render T1 human; done')   # a computed id
    assert run('ME=devy-a; export CLAUDE_AGENT=$ME; python -X utf8 devtools.py cases add T1 c.json') is None   # its own id through a variable
    told = {'type': 'tool_result', 'content': 'PARALLEL: devy-a runs in session s: you are devy-a-2'}
    with open(tmp_path / 's1' / 'subagents' / 'agent-x1.jsonl', 'a', encoding='utf-8') as fh:   # the same line quoted in a diff names nobody
        fh.write(json.dumps({'message': {'content': [told | {'content': '+    x = \'' + told['content'].replace('-2', '-9')}]}}) + '\n')
    assert 'you are devy-a;' in run('export CLAUDE_AGENT=devy-b; ls')
    with open(tmp_path / 's1' / 'subagents' / 'agent-x1.jsonl', 'a', encoding='utf-8') as fh:
        fh.write(json.dumps({'message': {'content': [told]}}) + '\n')
    assert run('export CLAUDE_AGENT=devy-a-2; python -X utf8 devtools.py cases add T1 c.json') is None   # the id its board join gave it
    assert 'you are devy-a-2' in run('export CLAUDE_AGENT=devy-a; python -X utf8 devtools.py cases add T1 c.json')   # the board's id wins over the first one set
    assert run('python -X utf8 devtools.py cases add T1 c.json -Agent devy-a-2') is None and 'rule agent-id' in run('python -X utf8 devtools.py cases add T1 c.json -Agent devy-b')   # -Agent: the same check
    named = {'type': 'text', 'text': "AGENT NAME: start every shell command with  export CLAUDE_AGENT='review-r1';  - the build gate's"}
    with open(tmp_path / 's1' / 'subagents' / 'agent-x1.jsonl', 'a', encoding='utf-8') as fh:
        fh.write(json.dumps({'message': {'content': [named]}}) + '\n')
    assert run('export CLAUDE_AGENT=review-r1; python -X utf8 devtools.py cases add T1 c.json') is None   # the workflow prompt's name for a review agent
    quoted = {'type': 'tool_result', 'content': "AGENT NAME: start every shell command with  export CLAUDE_AGENT='devy-b';"}
    with open(tmp_path / 's1' / 'subagents' / 'agent-x1.jsonl', 'a', encoding='utf-8') as fh:
        fh.write(json.dumps({'message': {'content': [quoted]}}) + '\n')
    assert 'rule agent-id' in run('export CLAUDE_AGENT=devy-b; python -X utf8 devtools.py cases add T1 c.json')   # quoted tool output names nobody


def test_a_timed_out_deploy_lookup_is_said_as_that(tmp_path, monkeypatch):
    from crafty.lib import guard as g, guard_localenv as gl
    monkeypatch.setattr(gl.proc, 'kit_cmd', lambda *a, **k: SimpleNamespace(code=-1, out='', err='', timed_out=True))
    cmd = 'KIT_DECISION=dec-x aws elasticbeanstalk update-environment --environment-name env-a'
    with pytest.raises(g._Done) as d:
        g._Guard({'tool_name': 'Bash', 'cwd': tmp_path.as_posix(), 'agent_type': 'devy', 'agent_id': 'a', 'tool_input': {'command': cmd}}, True).run()
    assert 'timed out, run again' in d.value.out and '"deny"' in d.value.out


BOSSY = 'python -X utf8 D:/k/kitlib/bossy/bossy.py '


@pytest.mark.parametrize('cmd,no', [
    ('decide record -Gate deploy -Item x -Question "q" -Answer yes -Source chat', 1), ('decide answer -Id dec-a -Answer "A"', 1), ('decide  answer --id=dec-1 --answer yes', 1),
    ('decide rules -Approve all', 1), ('decide rules -Revoke rule-a', 1), ('decide rules -Text "x y"', 1), ("decide record -Item a -Question 'use -Rule or not' -Answer yes", 1),
    ('decide answer -Id dec-1 -Answer "like -Id envfix-1 said"', 1), ('decide ask -Question "may I run bossy.py decide record -Gate x"', 0),
    ('decide record -Rule rule-local-env -Item A', 0), ('decide answer -Id envfix-owl-2 -By kitty-1 -Answer "done: x"', 0), ('decide rules', 0), ('decide rules -Propose', 0),
    ('decide check -Id dec-1', 0), ('decide withdraw -Id dec-1', 0), ('decide record --help', 0), ('decide record -h 2>&1 | head -30', 0), ('start -List', 0),
    ('decide -Action record -Gate deploy -Item x -Answer yes', 1), ('-Json decide "record" -Item x -Answer yes', 1)])
def test_a_crew_agent_writes_no_owner_word(cmd, no):
    """guard rule owner-word: the verbs that write down a person's word are the main session's; a crew agent's own verbs pass, and so does text that names one."""
    from crafty.lib import guard_scripts as gs
    run = lambda c, sub='x1': gs.check_owner_word({'raw': c, 'hook': {'agent_id': sub} if sub else {}})
    assert bool(run(BOSSY + cmd)) == bool(no) and run(BOSSY + cmd, '') is None
    for pre in ('KIT_TRANSCRIPT= ', 'export KIT_TRANSCRIPT=x; ', 'unset KIT_TRANSCRIPT; ', 'env -u KIT_TRANSCRIPT ', 'env -i ', '$env:KIT_TRANSCRIPT = ""; '):   # no name, no refusal by the verb
        assert run(pre + BOSSY + 'decide withdraw -Id dec-1') and run(pre + 'python my.py') and not run(pre + 'ls')
    for c in ('eval "unset KIT_TRANSCRIPT; python my.py"', """echo "it's"; unset KIT_TRANSCRIPT; python my.py; echo "it's\"""", "unset 'KIT_TRANSCRIPT'; python my.py"):   # quoted, still run
        assert run(c), c
    assert not run('KIT_TRANSCRIPT=/c/p/a.jsonl ' + BOSSY + 'compact find -Text x')
    hide = 'unset KIT_TRANSCRIPT; python my.py'
    for c in (f"grep it\\'s x; {hide}; echo it\\'s", f"grep $'it\\'s' x; {hide}; echo 'a'", f"git grep -O'sh -c \"{hide}\"' x", f"rg --pre 'sh -c \"{hide}\"' x", f'{BOSSY}board msg -Text "a"; {hide}', f'{BOSSY}board msg -Text "$({hide})"'):
        assert run(c), c
    for c in (f'{BOSSY}board msg -To coordinator -Text "unset KIT_TRANSCRIPT is refused now"', f'{BOSSY}decide ask -Question "may I unset KIT_TRANSCRIPT"', 'git commit -m "say \\"env -i\\" is refused"; python a.py'):   # only named
        assert not run(c), c
    named = lambda who: run(f"export KIT_TRANSCRIPT='/c/p/s/subagents/agent-{who}.jsonl'; " + BOSSY + 'board show')
    assert not named('x1') and named('x2') and not run('grep -n "env -i" my.py')   # its own name, a text
    assert not run(f'cat > note.txt <<E\n{BOSSY}{cmd}\nE\n') and bool(run(f'bash <<E\n{BOSSY}{cmd}\nE\n')) == bool(no)   # ref-ok: a here-doc a shell reads
    assert not run(f'grep -rn "bossy.py {cmd.split(" -")[0]}" skills')


@pytest.mark.parametrize('cmd,no', [
    ("echo '{}' > DEC/dec-a.json", 1), ('cat x | tee DEC/dec-a.json', 1), ('cp a.json DEC/dec-a.json', 1),
    ('cp /d/k/dec-a.json DEC/', 1), ('mv a.json "DEC"', 1), ('rm -rf DEC', 1), ('cd DEC && echo x > dec-a.json', 1), ('cd DEC; cp /d/k/a.json dec-a.json', 1), ("echo '[]' > STD", 1), ('cp a.json STD', 1),
    ('cp -t DEC a.json', 1), ("cd DEC && printf '%s' '{\"a\": 1}' > 'dec-a.json'", 1), ('ls -t DEC | head -5', 0), ("cd DEC && jq 'select(.n > 1)' *.json", 0), ('pushd DEC; ls; popd; echo x > n.txt', 0),
    ('cp -r DEC /d/k/copy', 0), ('cd DEC && grep -l yes *.json 2>/dev/null', 0), ('cd DEC && cat a.json > /d/k/n.txt', 0), ('grep -c x STD 2>&1', 0),
    ("sed -i 's/no/yes/' DEC/dec-a.json", 1), ("""python -c "open('DEC/dec-a.json','w').write('x')\"""", 1),
    ('cat DEC/dec-a.json', 0), ('cp DEC/dec-a.json /d/k/copy.json', 0), ('grep -c yes DEC/dec-a.json > /d/k/n.txt', 0),
    ("""python -c "print(open('DEC/dec-a.json').read())\"""", 0)])
def test_a_decision_file_is_written_by_its_verbs_only(cmd, no):
    from _kit import paths
    from crafty.lib import guard
    cmd = cmd.replace('DEC', paths.kit_path('decisions').replace('\\', '/')).replace('STD', f"D:/k/.claude/{paths.MAP['stateDir'].strip('/')}/standing-rules.json")
    assert ('decision record is written by its verbs' in str(guard.judge(cmd, 'D:/k', 'Bash'))) == bool(no)
