"""crafty: crafty.py check / gate / guard adapter notes / checkpoint, lib helpers (_kit), settings commit.precommitStrict (wt commit / remove / sync / push: test_wt.py). Usage: python -X utf8 kitlib/tests/kit_tests.py --area crafty. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json, os, re, subprocess, sys
import os.path as osp

import pytest

from helpers import _py, entry, get_json, git, kitfn, save_git_repo, set_json


def local_cfg(kit, obj):
    """skills/crafty/kit.local.json of the test kit (None removes it)."""
    p = osp.join(kit, 'skills', 'crafty', 'kit.local.json')
    if obj is None:
        if osp.exists(p):
            os.remove(p)
    else:
        set_json(p, obj)
    return p


def crafty(kit, *a, **kw):
    return entry(kit, 'crafty', *a, **kw)


ASK = """
import json, os, sys
sys.path[:0] = [sys.argv[1], sys.argv[1] + '/crafty']
import guard_server as s
cli, fn = s._guard()
env = {k: v for k, v in os.environ.items() if k.startswith(('CLAUDE_', 'KIT_'))}
for ln in sys.stdin:
    print(json.dumps(s._call(cli, fn, {'env': env, 'input': ln})), flush=True)
"""


@pytest.fixture
def ask(module_kit):
    """ask(hook) -> the guard's output: one process for every question, as the warm guard asks them (a new Python for each took 0.7 s)."""
    from conftest import clean_env
    top = osp.dirname(module_kit)
    p = subprocess.Popen([sys.executable, '-X', 'utf8', '-c', ASK, osp.join(module_kit, 'kitlib').replace('\\', '/')], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf-8', cwd=top, env=clean_env(osp.join(top, 'home')))

    def one(hook):
        p.stdin.write(json.dumps(hook) + '\n')
        p.stdin.flush()
        code, out = json.loads(p.stdout.readline())
        assert code != -1, hook
        return out
    yield one
    p.stdin.close()
    p.wait(20)


# ---- diff: a review diff in parts
def test_diff_parts_keep_every_line_and_stay_under_the_cap(monkeypatch, capsys):
    """crafty diff: small files share a part, a long one goes on at a hunk, a cut line names its length."""
    import types
    from crafty.lib import diff_parts as dp
    f = lambda name, hunks: f'diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n' + ''.join(f'@@ -{h} +{h} @@\n' + f'+{name} {h}\n' * 20 for h in range(hunks))
    text = f('a.py', 1) + f('b.py', 1) + f('big.py', 12) + f('c.py', 1)
    parts = dp.split_parts(text, 1000)
    assert '\n'.join(x for p in parts for _, _, _, ls in p for x in ls) == text.rstrip('\n')
    assert all(sum(len(x) + 1 for _, _, _, ls in p for x in ls) <= 1000 for p in parts)
    assert [s[0] for s in parts[0]] == ['a.py', 'b.py']   # small files share a part
    later = [s for p in parts for s in p if s[0] == 'big.py' and s[1] > 1]
    assert later and all(s[3][0].startswith('@@') for s in later)   # a long file goes on at a hunk
    assert dp.split_parts('', 1000) == []
    long = dp.split_parts('diff --git a/m.js b/m.js\n+' + 'x' * 9000 + '\n', 1000)
    assert long[-1][-1][3][-1].endswith('[line cut: 9001 characters]')
    text = ('diff --git a/a.py b/b.py\nsimilarity index 90%\nrename from a.py\nrename to b.py\nindex 1..2 100644\n--- a/a.py\n+++ b/b.py\n@@ -1,2 +1,2 @@\n--- old\n+++ new\n index x\n'
            'diff --git a/n.py b/n.py\nnew file mode 100644\nindex 0..2\n--- /dev/null\n+++ b/n.py\n@@ -0,0 +1 @@\n+x\n')
    assert dp.short_heads(text) == ('diff --git a/a.py b/b.py\nrename from a.py\nrename to b.py\n@@ -1,2 +1,2 @@\n--- old\n+++ new\n index x\n'
                                    'diff --git a/n.py b/n.py\nnew file mode 100644\n@@ -0,0 +1 @@\n+x\n')   # a hunk's own --- line stays
    assert 'index 1..2 120000\n@@' in dp.short_heads('diff --git a/l b/l\nindex 1..2 120000\n--- a/l\n+++ b/l\n@@ -1 +1 @@\n-a\n+b\n')   # a link's mode is named here only
    sql = 'diff --git a/s.sql b/s.sql\nindex 1..2 100644\n--- a/s.sql\n+++ b/s.sql\n@@ -1 +1 @@\n--- old\n+++ new\n'
    monkeypatch.setattr(dp.proc, 'git', lambda *a, **k: types.SimpleNamespace(code=0, out=sql, err=''))
    assert dp.diff(repo='r', head='h') == 0 and 's.sql +1 -1' in capsys.readouterr().out   # a changed `-- old` line counts


# ---- guard write-place (write_place_why): nothing loose at the runtime or work root
@pytest.mark.real
def test_guard_runtime_root_files(module_kit, ask):
    rt = osp.join(module_kit, '.runtime')
    os.makedirs(osp.join(rt, 'work', 'agents'), exist_ok=True)
    calls = [('Bash', {'command': f'echo x > "{rt}/a.log"'}), ('Bash', {'command': f'x 2>&1 | tee "{rt}/work/b.txt"'}),
             ('Write', {'file_path': osp.join(rt, 'work', 'c.md'), 'content': 'x'}),
             ('Bash', {'command': f'echo x > "{rt}/work/agents/c9/x.log"'}), ('Write', {'file_path': osp.join(rt, 'work', 'agents', 'c9', 'd.md'), 'content': 'x'}),
             ('Bash', {'command': f'mkdir -p "{rt}/work/agents"'}), ('Bash', {'command': f'mkdir "{rt}/agents"'}),
             ('Bash', {'command': f'cd "{rt}" && echo x > a.log'}), ('Bash', {'command': f'cp a.txt "{rt}/work/e.txt"'}),
             ('Bash', {'command': f'mkdir "{rt}/work/qa-seats"'}),   # agents: a work/ name at the wrong level; qa-seats: a layout name not on disk
             ('Bash', {'command': f'cd "{rt}" && x > summary'}), ('Bash', {'command': f'cd "{rt}" && x | tee -a summary'})]   # a bare redirect target
    outs = [ask({'tool_name': t, 'cwd': module_kit, 'tool_input': ti}) for t, ti in calls]
    got = [str('only kit folders live there' in o) for o in outs]
    assert ' '.join(got) == 'True True True False False False True True True False True True' and not any('"deny"' in o for o in outs)   # a hint: each call runs


@pytest.mark.real
def test_guard_denies_agent_edit_in_main_checkout(module_kit, ask, tmp_path):
    """A crew agent's Edit in a repo's main checkout is denied until it leases a worktree; the main session passes."""
    mc = tmp_path / 'app'
    git(tmp_path, 'init', '-q', '-b', 'main', str(mc))
    (mc / 'a.ts').write_text('x\n')
    (tmp_path / 'w').mkdir()
    (tmp_path / 'w' / 'a.ts').write_text('x\n')
    local_cfg(module_kit, {'repos': [{'name': 'app', 'checkout': str(mc)}]})
    try:
        hk = lambda aid: {'tool_name': 'Edit', 'cwd': str(mc), 'tool_input': {'file_path': str(mc / 'a.ts'), 'old_string': 'x', 'new_string': 'y'}, **aid}
        got = [str('lease a worktree first' in crafty(module_kit, 'guard', '-Json', json.dumps(hk(a))).out) for a in ({'agent_id': 'a1'}, {})]
        sh = lambda c: ask({'tool_name': 'Bash', 'cwd': str(mc), 'tool_input': {'command': c}, 'agent_id': 'a1'})
        got += [str('lease a worktree first' in sh(c)) for c in ('sed -i s/x/y/ a.ts', 'cd . && perl -pi -e s/x/y/ a.ts', 'sed -n 1,5p a.ts',
                                                                   "/usr/bin/sed -i s/x/y/ 'a.ts'", 'perl -lpi -e s/x/y/ *.ts', f"sed -i s/x/y/ '{mc}'/*.ts", 'sed -i s/x/y/ {a,b}.ts', 'grep -rl x . | xargs sed -i s/x/y/', "git diff --name-only | grep '\\.ts$' | xargs sed -i s/x/y/", 'grep -rl /api . | xargs sed -i s/x/y/', "sed -i -e's/x*/y/' a.ts",
                                                                   f'cd "{tmp_path}"; cd - && sed -i s/x/y/ a.ts', 'grep -n sed -i a.ts', f'( cd "{tmp_path}"; sed -i s/x/y/ a.ts )',
                                                                   f'grep -rl x "{tmp_path}/w" | xargs sed -i s/x/y/', f"sed -i '1{{s/x*/y/}}' '{tmp_path}'/w/*.ts", 'perl -wMstrict -ne print a.ts',
                                                                   f"sed -i -e s/x/y/ -e 's/x*/y/' '{tmp_path}/w/a.ts'", f'W="{tmp_path}/w"; ls $W/*.ts | xargs sed -i s/x/y/', f'W="{tmp_path}/w"; sed -i s/x/y/ "${{W}}/a.ts"', f"sed -i '' 's/x*/y/' '{tmp_path}/w/a.ts'", f'git diff --name-only $BR | xargs -I{{}} sed -i s/a/b/ {tmp_path}/w/{{}}', f'W="{tmp_path}/w"; grep -rl "it\'s" "$W/src" | xargs sed -i s/a/b/',
              'ls ../wt$N/*.ts | xargs sed -i s/a/b/', "grep -rl '= {}' . | xargs sed -i 's/= {}/= []/'")]
        got += [str('lease a worktree first' in sh(c)) for c in ('cd -- . && sed -i s/x/y/ a.ts', "sed -i --expression='s/x*/y/' a.ts", "grep -rl '${v.x}' . | xargs sed -i s/a/b/",
                                                                    "find . | grep -E 'Foo\\$Bar' | xargs sed -i s/a/b/", 'BR=main; git diff --name-only $BR | xargs sed -i s/a/b/',
                                                                    'cd -P . && sed -i s/a/b/ a.ts', "perl -i -0777pe's/a/b/' a.ts", 'sed -i -ffix.sed a.ts')]
        got += [str('top of a shared main checkout' in sh(c)) for c in ("awk '/x/{c=3} c-->0{print $0}' a.ts", 'echo x > notes', 'echo x > zz{b}.txt')]   # awk code is no path
    finally:
        local_cfg(module_kit, None)
    assert ' '.join(got) == 'True False True True False' + ' True' * 9 + ' False' * 12 + ' True' * 9 + ' False True True'


@pytest.mark.real
def test_guard_keeps_a_main_checkouts_uncommitted_work(tmp_path, monkeypatch):
    """reset --hard, checkout / restore of paths, -f switches, clean -f: refused in a main checkout that would lose work, for any caller; a worktree, a
    scratch repo, a clean checkout and the harmless forms pass (guard_rules check_discard, discards, paths_of)."""
    from _kit import config
    from crafty.lib import guard
    mc, clean, wt, scratch = (tmp_path / n for n in ('app', 'clean', 'wt', 'scratch'))
    for r in (mc, clean, scratch):
        git(tmp_path, 'init', '-q', '-b', 'main', str(r))
        (r / 'a.ts').write_text('x\n')
        (r / 'b.ts').write_text('x\n')
        git(r, 'add', '.')
        git(r, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'c')
    git(clean, 'checkout', '-qb', 'holds')
    (clean / 'new.txt').write_text('h\n')
    git(clean, 'add', '.')
    git(clean, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'h')
    git(clean, 'checkout', '-q', 'main')
    git(mc, 'branch', 'other')
    git(mc, 'worktree', 'add', '-q', '--detach', str(wt))
    for r in (mc, wt, scratch):
        (r / 'a.ts').write_text('y\n')
        (r / 'new.txt').write_text('n\n')
    real, repos = config.value, [{'name': 'app', 'checkout': str(mc)}, {'name': 'clean', 'checkout': str(clean)}]
    monkeypatch.setattr(config, 'value', lambda k, *a, **kw: repos if k == 'repos' else real(k, *a, **kw))
    lose = ['git reset --hard', 'git reset -q --hard HEAD', 'git checkout -- a.ts', 'git checkout .', 'git checkout a.ts', 'git checkout HEAD -- .', 'git checkout -f other',
            'git restore a.ts', 'git restore .', 'git restore --source=HEAD -SW a.ts', 'git switch -f other', 'git switch --discard-changes other', 'git clean -fd',
            'git clean -f new.txt', 'git clean -fd --excl keep', 'git checkout-index -af --prefix=', 'git checkout-index -af --prefix=./', 'cd . && git fetch 2>&1 && git reset --hard other', 'bash -c "git clean -xfd"', 'for f in 1; do git checkout -- .; done',
            'git diff --name-only | xargs git checkout --', 'git checkout -- "$F"']
    lose += ['git rm -f a.ts', 'git rm -rf .', 'git checkout-index -af', 'git read-tree -u --reset HEAD', 'git clean -fde keep', 'git -c clean.requireForce=false clean -d', 'git reset --har',
             'git checkout --forc other', 'git clean --forc -d', 'git clean -fd -enode_modules', 'pushd ../wt; popd; git reset --hard', 'cd "$PWD" && git reset --hard']
    keep = ['git reset', 'git reset --soft HEAD', 'git reset --keep other', 'git reset --merge other', 'git restore --staged a.ts', 'git clean -n', 'git clean -nfd', 'git clean -f b.ts',
            'git checkout other', 'git checkout -b n2', 'git checkout -b n3 other', 'git checkout -', 'git checkout $BR', 'git checkout -- b.ts', 'git restore b.ts',
            'git switch other', 'echo "git reset --hard"', 'git log --grep "reset --hard"',
            'git checkout-index -a -f --prefix=../out/', 'git checkout-index -f b.ts', 'git read-tree -n -u --reset HEAD', 'git rm a.ts', 'git rm --cached -f a.ts', 'git read-tree HEAD']
    said = lambda c, d: (lambda r: r[1] if r[0] == 'deny' else '')(guard.judge(c, d))
    assert [c for c in lose if 'would throw away' not in said(c, mc)] == []
    assert [c for c in keep if said(c, mc)] == []
    assert [(c, d.name) for c in lose for d in (wt, scratch, clean) if said(c.replace('other', 'HEAD'), d)] == []
    back = ['(cd ../app && git status); git reset --hard', '(cd ../app; git log -1); git checkout -- .', 'pushd ../app; popd; git reset --hard']
    assert [c for c in back if said(c, wt)] == []   # a cd inside ( ) or pushed and popped ends there
    away = [f'git -C "{mc}" reset --hard', f"cd '{mc}' && git checkout -- .", f'git -C {mc.as_posix()} clean -fd']
    assert [c for c in away if 'would throw away' not in said(c, tmp_path)] == []
    hk = {'tool_name': 'Bash', 'cwd': str(mc), 'tool_input': {'command': 'git reset --hard'}}   # the main session too
    with pytest.raises(guard._Done) as told:
        guard._Guard(hk).run()
    assert 'would throw away' in told.value.out
    assert all('stash is shared' in said(c, mc) for c in ('git stash drop', 'git stash clear'))
    more = ['git restore -s HEAD a.ts', 'git checkout -p', 'git restore --pathspec-from-file=list', 'git clean -e x -fdq', f'git -c a=b --work-tree "{mc}" reset --hard']
    assert [c for c in more if 'would throw away' not in said(c, mc)] == []
    assert not said('git clean -f -e new.txt', mc) and not said('git clean --exclude=new.txt -f', mc)
    git(mc, 'add', 'a.ts')
    assert 'staged changes' in said('git reset --merge other', mc)
    assert 'staged changes' in said('git rm -f a.ts', mc)
    only = ['git add -A && git reset --hard', 'git add . ; git reset -q --hard HEAD', 'git add new.txt && git checkout -f other',
            'git add new.txt && git reset --merge', 'git add new.txt && git restore -SW .', 'git add new.txt && git restore -s HEAD -SW new.txt',
            'git add :/ && git reset --hard', 'git add -A -- ":!b.ts" && git reset --hard', 'git add new.{txt,md}; git reset --hard']
    git(mc, 'reset', '-q', '--hard')
    assert [c for c in only if 'untracked files' not in said(c, mc)] == []
    assert not said('git reset --hard', mc)
    assert [c for c in ('git add b.ts && git reset --hard', 'git add b.ts; git rm -f b.ts') if said(c, mc)] == []   # new.txt was not added
    (clean / 'new.txt').write_text('n\n')   # untracked: lost only to a commit that holds it
    hit = ['git reset --hard holds', 'git checkout -f holds', 'git switch -f holds', 'git checkout holds -- new.txt', 'git restore --source=holds new.txt']
    assert [c for c in hit if 'untracked files' not in said(c, clean)] == []
    assert not said('git reset --hard', clean) and not said('git checkout holds -- b.ts', clean)


def test_guard_wt_new_of_the_kit_skips_the_pool_rule():
    """The kit repo (.claude, any slash or case) is exempt from the worktree pool rule; other repos are not."""
    from crafty.lib import guard
    assert guard._is_kit_repo('.claude', '/w/.claude') and guard._is_kit_repo('C:\\w\\.claude\\', '/w/.claude') and not guard._is_kit_repo('app', '/w/.claude')


def test_guard_timeout_keeps_prints(tmp_path):
    """timeout <n> python, or a bash file that may start one, runs unbuffered: what it printed before the stop is not lost."""
    from crafty.lib import guard
    ran = lambda c: guard.judge(c, tmp_path)[2]
    assert [ran(c) for c in ('timeout 9 python a.py', 'cd w && timeout 9 bash run.sh a.py 60')] == ['PYTHONUNBUFFERED=1 timeout 9 python a.py', 'cd w && PYTHONUNBUFFERED=1 timeout 9 bash run.sh a.py 60']
    assert [ran(c) for c in ("timeout 9 bash -c 'echo a'", 'timeout 9 node a.js', 'timeout 9 python -u a.py')] == [''] * 3


@pytest.mark.real
def test_guard_reviewer_impact_no_receipt(module_kit):
    """The guard appends --no-receipt to every flow --impact a revy agent runs, never to other agents' calls."""
    c = 'timeout 60 python -X utf8 kitlib/bossy/kitbag.py flow --impact kitlib/a.py 2>&1 && python -X utf8 kitlib/bossy/kitbag.py flow --impact kitlib/b.py'
    hk = lambda at: json.dumps({'tool_name': 'Bash', 'cwd': module_kit, 'tool_input': {'command': c}, **at})
    got = crafty(module_kit, 'guard', '-Json', hk({'agent_type': 'revy'})).out
    assert 'flow --impact kitlib/a.py --no-receipt 2>&1' in got and 'flow --impact kitlib/b.py --no-receipt' in got
    note = json.loads(got)['hookSpecificOutput']['additionalContext']
    assert 'PYTHONUNBUFFERED' not in note and 'ran as' not in note and '--no-receipt' in note   # the reason names the flag: the changed part is left out; the unbuffered variable is not told
    assert '--no-receipt' not in crafty(module_kit, 'guard', '-Json', hk({'agent_type': 'kitty'})).out


# ---- commit gates and settings (wt commit / remove / sync / push: test_wt.py)
def test_commitlint_module_prefix(tmp_path):
    """commitlint_why returns the repo commitlint's rejection for a subject without an allowed module prefix, '' for an accepted one."""
    why = kitfn('crafty.lib.process_gates', 'commitlint_why')
    (tmp_path / 'commitlint.config.js').write_text('module.exports = {};\n')
    b = tmp_path / 'node_modules' / '.bin'
    b.mkdir(parents=True)
    (b / 'fake.py').write_text("import sys\nm = sys.stdin.read()\nprint('x' if m.startswith('a/b: ') else '✖   type must be one of [a/b] [type-enum]')\n"
                               "sys.exit(0 if m.startswith('a/b: ') else 1)\n", encoding='utf-8')
    if os.name == 'nt':
        (b / 'commitlint.cmd').write_text(f'@"{sys.executable}" -X utf8 "%~dp0fake.py"\r\n')
    else:
        (b / 'commitlint').write_text(f'#!/bin/sh\nexec "{sys.executable}" -X utf8 "$(dirname "$0")/fake.py"\n')
        os.chmod(b / 'commitlint', 0o755)
    got = [why(str(tmp_path), m) for m in ('mod: website tools', 'a/b: website tools', 'wip: mod tools')]
    assert "rejects the subject's type (✖ type must be one of [a/b] [type-enum])" in got[0] and got[1:] == ['', '']


@pytest.mark.smoke
@pytest.mark.real
def test_settings_precommit_strict(module_kit):
    kb = lambda *a: entry(module_kit, 'bossy', 'settings', *a, script='kitbag.py')
    a = kb('set', 'commit.precommitStrict', '{"on": false}', '--level', 'user')
    e = kb('explain', 'commit.precommitStrict')
    b = kb('set', 'commit.precommitStrict', '7', '--level', 'user')
    r = kb('reset', 'commit.precommitStrict')
    with open(osp.join(module_kit, 'kitlib', 'crafty', 'kit.example.json'), encoding='utf-8') as fh:
        keys = ','.join(json.load(fh)['commit']['precommitStrict'])
    assert a.returncode == 0 and '{"on": false} from user' in ' '.join(e.out.split()) and b.returncode != 0 and r.returncode == 0 and keys == 'env', (a.out, e.out, b.out, r.out)


@pytest.mark.real
def test_observations_step_hours(module_kit, tmp_path):
    bash_parse = kitfn('crafty.lib.guard_scripts', 'bash_parse')
    s8 = datetime.datetime(2026, 12, 3, 10, 0, 0).astimezone()
    b8 = osp.join(module_kit, '.runtime', 'work', 'board', 'c8.json')
    set_json(b8, {'agent': 'c8', 'joined': (s8 - datetime.timedelta(hours=3)).isoformat(), 'beat': s8.isoformat(), 'status': 'working'})
    for h, step, brief in ((0, 'commit', ''), (3, 'mr', str(tmp_path / 'h8.md')), (4, 'ci', '')):
        if h == 4:
            set_json(b8, {'agent': 'c8', 'joined': (s8 - datetime.timedelta(hours=3)).isoformat(), 'status': 'left'})
        crafty(module_kit, 'checkpoint', '-Agent', 'c8', '-Run', 'r8', '-Step', step, *(['-Brief', brief] if brief else []),
               env={'KIT_NOW': (s8 + datetime.timedelta(hours=h)).isoformat(), 'KIT_PARAM_BUDGET_STEPHOURS': '2'})
    import importlib, time, types
    import _kit.config, _kit.log, _kit.paths
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv('KIT_PARAM_GUARD_BASHPARSEMS', '1')
        mp.delenv('CLAUDE_RUNTIME', raising=False)
        mp.setattr(_kit.paths, 'KIT_DIR', module_kit)
        try:
            _kit.config.reload()
            gsh, ran = importlib.import_module('crafty.lib.guard_shell'), []
            mp.setattr(gsh, 'run_exe', lambda *a, **k: ran.append(1) or time.sleep(0.01) or types.SimpleNamespace(timed_out=True, code=-1, out='', err=''))
            gsh.bash_parse_ahead('echo "x')
            p8 = bash_parse('echo "x')   # the started parse's answer: one run
            rows = list(_kit.log.read_log(['params'], s8 - datetime.timedelta(days=1)))
        finally:
            mp.undo()
            _kit.config.reload()
    obs = ','.join(f"{x['key']}={round(float(x['v']), 1):g}/{x['r']}" for x in rows if x.get('key') == 'budget.stepHours')
    parse = [x['r'] for x in rows if x.get('key') == 'guard.bashParseMs']
    assert obs == 'budget.stepHours=3/ok,budget.stepHours=3/timeout' and parse[-1:] == ['timeout'] and ran == [1], (obs, parse, p8)


# ---- gate / check
def test_check_kit_stack_found_without_stack_file(tmp_path, monkeypatch, capsys):
    """A kit worktree without .claude-stack.json resolves to the kit stack with a pytest test command; repos[].checks none passes."""
    ckf = kitfn('crafty.lib.check', 'check')   # a docs-only repo with no stack: no checks, exit 0
    monkeypatch.setattr('crafty.lib.check.check_repo', lambda d: {'top': str(tmp_path), 'conf': {'name': 'docs', 'checks': 'none'}})
    assert ckf(dir=str(tmp_path), step='build') == 0 and 'no checks' in capsys.readouterr().out
    assert kitfn('crafty.lib.stack', 'stack')(dir=str(tmp_path)) == 0 and 'stack: none' in capsys.readouterr().out
    gs, gm = kitfn('crafty.lib.stack', 'get_stack'), tmp_path / 'gomod'   # stack.presets: the allowed preset names
    import crafty.lib.stack_presets   # noqa: F401  registers core + presets
    gm.mkdir()
    (gm / 'go.mod').write_text('module x\n', encoding='utf-8')
    from _kit import adapters
    monkeypatch.setitem(adapters.ADAPTERS['stack'], 'mylocal', {'detect': lambda a: 'mine' if osp.exists(osp.join(a['dir'], 'mine.txt')) else None})
    for on, want in ((['go'], 'go'), (['presets'], 'go'), (None, 'go'), (['rust'], None), (False, None), ([], None)):   # None: null = unset = all
        monkeypatch.setattr('crafty.lib.stack.effective', lambda on=on: {'stack': {'presets': on}})
        if want:
            assert gs(str(gm))['stack'] == want, on
        else:
            with pytest.raises(LookupError):   # a build file no allowed preset detects
                gs(str(gm))
    monkeypatch.setattr('crafty.lib.stack.effective', lambda: {'stack': {'presets': ['rust']}})
    (gm / '.claude-stack.json').write_text('{"stack": "custom"}', encoding='utf-8')   # ['rust']: the go preset's commands are dropped
    assert all(v is None for v in gs(str(gm))['commands'].values())
    os.remove(str(gm / 'go.mod'))
    os.remove(str(gm / '.claude-stack.json'))
    (gm / 'mine.txt').write_text('x', encoding='utf-8')
    monkeypatch.setattr('crafty.lib.stack.effective', lambda: {'stack': {'presets': ['mylocal']}})
    assert gs(str(gm))['stack'] == 'mine'   # a local adapter by its name
    ks = kitfn('crafty.lib.check', 'kit_stack')
    (tmp_path / 'kitlib' / 'tests').mkdir(parents=True)
    (tmp_path / 'kitlib' / 'tests' / 'pytest.ini').write_text('[pytest]\n')
    hit = ks(str(tmp_path / 'kitlib'))
    assert hit['stack'] == 'kit' and hit['dir'] == str(tmp_path) and '-m pytest' in hit['commands']['test']
    sub = tmp_path / 'kitlib' / 'tests' / 'crafty_tests'   # learny-14: -Tests takes a file, a ::node id, a folder; a wrong path fails
    sub.mkdir()
    (sub / 'test_a.py').write_text('def test_x():\n    pass\n')
    ran = []
    monkeypatch.setattr('crafty.lib.check.check_repo', lambda d: {'top': str(tmp_path), 'conf': {'name': 'kit'}})
    monkeypatch.setattr('crafty.lib.gate.gate', lambda cmd, dir, log: ran.append(cmd) or 0)   # the runner is not under test: the filled command is
    want = {'kitlib/tests/crafty_tests/test_a.py': 'kitlib/tests/crafty_tests/test_a.py', 'kitlib/tests/crafty_tests/test_a.py::test_x': 'test_a.py::test_x',
            'kitlib/tests/crafty_tests': 'kitlib/tests/crafty_tests', 'crafty_tests/test_a.py': 'kitlib/tests/crafty_tests/test_a.py'}
    for t, w in want.items():
        ran.clear()
        ckf(dir=str(tmp_path / 'kitlib'), step='test', tests=t, force=True)
        assert ran and ran[0].rstrip().endswith(w), (t, ran)
    tf, sc = kitfn('crafty.lib.check', 'test_file'), kitfn('crafty.lib.check', 'script_test')   # a bare name; a script unittest sees no case in
    (sub / 'run_it.py').write_text("import unittest\nif __name__ == '__main__':\n    pass\n")
    assert sc(str(sub / 'run_it.py'), True) and not sc(str(sub / 'run_it.py'), False) and not sc(str(sub / 'test_a.py'), True)
    for call, script in (('pytest.main([__file__])', False), ('sys.exit(pytest.main([__file__]))', True)):
        (sub / 'run_it.py').write_text(f"import pytest\nif __name__ == '__main__':\n    {call}\n")
        assert sc(str(sub / 'run_it.py'), True) is script, call
    monkeypatch.setattr('crafty.lib.check._lines', lambda d, *a: ['x/test_b.py', 'y/test_c.py', 'z/test_c.py', 'src/orders.py'])
    assert tf(str(tmp_path), 'orders') == 'orders'
    assert [tf(str(tmp_path), n) for n in ('test_b', 'test_c.py', 'a/test_b.py')] == ['x/test_b.py', 'test_c.py', 'a/test_b.py']
    kept = []   # a failure is kept for the next check, a command the gate refused (no log) is not
    monkeypatch.setattr('crafty.lib.check_stamps.save_stamp', lambda *a: kept.append(a[2]))
    for code, makes_log in ((2, False), (1, True)):
        monkeypatch.setattr('crafty.lib.gate.gate', lambda cmd, dir, log, code=code, makes_log=makes_log: (makes_log and open(log, 'w').close(), code)[1])
        assert ckf(dir=str(tmp_path / 'kitlib'), step='test', tests='crafty_tests/test_a.py', force=True) == code
    assert kept == [1]
    from _kit import cli
    with pytest.raises(cli.Stop, match='no such path'):
        ckf(dir=str(tmp_path / 'kitlib'), step='test', tests='kitlib/nope/test_zz.py')
    pb = kitfn('crafty.lib.check', 'path_builds')   # repos[].builds: a run joins -Step build when its glob matches a change
    conf = {'builds': [{'glob': 'ui/projects/site-*/**', 'run': 'yarn build-site'}, {'glob': 'api/**', 'run': 'mvn x'}, {'glob': 'ui/projects/site-*/**', 'run': 'yarn test:site', 'step': 'test'}]}
    ck = lambda *fs: {'repo': lambda: {'top': str(tmp_path), 'conf': conf}, 'changed': lambda: [str(tmp_path / f) for f in fs]}
    assert pb(ck('ui/projects/site-renderer/a/site-render.css')) == ['yarn build-site'] and pb(ck('ui/src/app.ts')) == []
    assert pb(ck('ui/projects/site-app/a.spec.ts'), 'test') == ['yarn test:site'] and pb(ck('api/a.java'), 'test') == []


@pytest.mark.real
def test_gate_refuses_a_quoted_part_cmd_would_run(module_kit, tmp_path):   # 2026-12-24: a container's sed ran in the live kit
    (tmp_path / 'old.log').write_text('old')
    inner = crafty(module_kit, 'gate', '-Dir', tmp_path, '-Log', 'old.log', '-Cmd', """echo docker run img sh -c 'cd /a; echo x > host.txt; find . -name "*.py" -exec sed -i s/a/b/ {} +'""", env={'CLAUDE_GATE_KEEP_FREE_GB': '0'}).out
    assert not (tmp_path / 'host.txt').exists() and ('refused' in inner) == (os.name == 'nt'), inner
    assert os.name != 'nt' or not (tmp_path / 'old.log').exists()   # an older run's log is no result of this one
    esc = kitfn('crafty.lib.gate', 'cmd_escapes')
    alike = ('a && b; c', r'"D:\x y\mvnw.cmd" -k "p; q" > "D:\l.txt" 2>&1', "jest -t 'a b' | more", 'exit 0 #qa-seat', 'mvn t -Dtest=A#b && b', 'go test -run "^(A|B)$" ./... > "l"',
             """sh -c 'a "b"'""", 'a || b', 'a && b || c', 'jest "src/[[...slug]]/a.ts" 2>&1 && b', 'jest src/[[...slug]]/a.ts && b', '(a && b) > "l" 2>&1', 'a;', 'x -k "p; do y" && b')
    alike += ('cd /d D:\\x && a', 'cd ui && a', 'cd D:/x && a', 'sh -c "cd /a; b" > l', 'a; exit $?', 'time /t & a', './x.sh; a', 'cd /D D:/x && a', '(cd ui && a) > "l" 2>&1', '(cd ui && a) | more', 'a 2>&1; b')
    assert not [c for c in alike if esc(c)]
    other = ('# build & echo H', '#x; echo H', 'echo $[ 5 & 3 ]', 'echo "$["2 & echo H "]"', '[[ b > a ]] && echo Y', '((5 > 3)) && echo Y', 'echo a ^& echo H', 'echo a ^> f',
             'git diff HEAD^ && b', 'echo a || echo b && echo c', 'echo a;echo b', ': a & echo H', ':; echo H', 'false && { echo a; echo H; }', 'while false; do a; b; done',
             'f() { a; b; }', 'cat <(a; b)', 'echo a ># b & c',
             "sh -c 'a; b'", r'sh -c "a \"b; c\" d"', r'find . -exec a {} \; -o b', """grep -E '^"(a|b)"' f""", r"a $'it\'s; b '", r"""a \$'b\' c '; d '""", 'a # b & c',
             'sh -c "$(a "b && c")"', '"`a "b & c "`"', '"${X:-"b; c"}"', 'a\nb', """a 'say "' && b""")
    other += ('function f { a; b; }', 'f ( ) { a; b; }', 'a.b() { a; b; }', '! [[ b > a ]] && c', '! ((5 > 3)) || c', 'time [[ b > a ]]', 'set -e; a; b', 'set -o pipefail; a | b', 'cd /c/x; a', 'cd "$T"; a')
    other += ('a 2>/dev/null; b', 'a > "/tmp/l" 2>&1 && b', "a > 'my l' && b", "cd 'ui'; a", 'cd; a', 'CI=1 a | b', 'export CI=1; a', 'time a; b', '! a || b', 'exec a; b', '. ./e; a', 'mkdir -p x; a', 'git show HEAD^', "jest -t '^a'", 'a "$X" && b',
              '(cd D:/x && a); b', '(a; cd ui) && b', '((cd ui && a) || b) 2>&1; c', '(cd ui; a) || b', 'cd ui & a', 'echo a >& /dev/null; b')
    assert not [c for c in other if not esc(c)]
    assert kitfn('crafty.lib.gate', 'cmd_separators')('cd D:/x; echo "; cd E:/y"') == 'cd /d D:/x & echo "; cd E:/y"'


@pytest.mark.real
def test_gate_runs(module_kit, tmp_path, monkeypatch):
    sd = tmp_path / 'stack-only'
    sd.mkdir()
    (sd / '.claude-stack.json').write_text('{ "stack": "custom", "commands": { "compile": "echo ok" } }')
    (sd / 'env.py').write_text("import os; print('got', os.environ.get('KIT_T_REPO_ENV'))")
    git(sd, 'init', '-q')
    local_cfg(module_kit, {'repos': [{'name': 'stack-only', 'env': {'KIT_T_REPO_ENV': 'from-repos'}}], 'gate': {'startHeapGB': {'gradle': 1}}})   # the heap cap is built in (lib/build_heap.py): a small one never queues
    try:
        env = {'CLAUDE_GATE_KEEP_FREE_GB': '-1000', 'KIT_PARAM_GATE_HEAPMINGB': '1'}   # never waits on this machine's RAM (0: it waits while the RAM left for new starts is under the build's need)
        out = crafty(module_kit, 'gate', '-Dir', sd, '-Cmd', 'echo gradlew build', env=env).out
        long_out = crafty(module_kit, 'gate', '-Dir', sd, '-Log', tmp_path / 'long.log', '-Cmd', 'echo ok ' + 'spec ' * 400, env=env).out
        pos_out = crafty(module_kit, 'gate', 'echo gradlew build', '-Dir', sd, env=env).out   # the command may be positional
        env_out = crafty(module_kit, 'gate', '-Dir', sd, '-Cmd', f'"{sys.executable}" env.py', env=env).out
        hist = osp.join(module_kit, '.runtime', 'work', 'build-gate', 'history.json')
        os.makedirs(osp.dirname(hist), exist_ok=True)   # an echo stores no sample (under 0.2 GB)
        runs = {'other|stack-only': [{'gb': g, 'sec': 1, 'cmd': c} for g, c in ((1, 'x'), (1, 'x'), (5, 'echo same'))]}
        with open(hist, 'w', encoding='utf-8') as fh:
            json.dump(runs, fh)
        same_out, else_out = [crafty(module_kit, 'gate', '-Dir', sd, '-Cmd', c, env=env).out for c in ('echo same', 'echo else')]
    finally:
        local_cfg(module_kit, None)
    assert 'got from-repos' in env_out, env_out   # repos[].env reaches the command
    assert 'needs ~5.8 GB' in same_out and 'needs ~1.1 GB' in else_out, (same_out, else_out)   # a lone peak counts for the command that made it
    assert re.search(r'(?m)^gradlew "-Dorg\.gradle\.jvmargs=-Xmx\d+g .*" build', out), out
    assert re.search(r'(?m)^gradlew "-Dorg\.gradle\.jvmargs=-Xmx\d+g .*" build', pos_out), pos_out
    assert max(map(len, long_out.splitlines())) < 400 and 'spec ' * 399 in (tmp_path / 'long.log').read_text(), long_out   # the echo is cut, the log is whole
    fail_log = tmp_path / 'fail.log'   # a failed run prints the failing test and the log path, not the log
    fail_log.write_text('\n'.join([f'[INFO] build {i}' for i in range(100)] + ['[ERROR] testFoo(com.x.FooTest)  <<< FAILURE!', 'java.lang.AssertionError: expected 1 but was 2']
                                  + [f'[ERROR] at frame {i} error' for i in range(200)] + [f'[INFO] end {i}' for i in range(10)] + ['Tests: 2 failed, 9 passed']))
    digest = kitfn('crafty.lib.check_stamps', 'run_digest')(str(fail_log), 1)
    assert len(digest) <= 35 and sum('at frame' in x for x in digest) <= 10 and str(fail_log) in digest[-1], digest
    assert any('<<< FAILURE' in x for x in digest[:3]) and '[gate] first error:' in digest and 'line 101' in digest[-1] and not any('[INFO]' in x for x in digest) and digest[-2] == 'Tests: 2 failed, 9 passed', digest   # failure lines, the runner's count and the path, no other log line
    for end in (["ModuleNotFoundError: No module named 'x'", 'Ran 1 test in 0.1s', 'FAILED (errors=1)'], ['[ERROR] logged early'] + ['ok'] * 30 + ['Killed']):   # the cause before the verdict, or after the first error
        fail_log.write_text('\n'.join(['ok'] * 30 + end))
        assert {end[0], end[-1]} <= {x.strip() for x in kitfn('crafty.lib.check_stamps', 'run_digest')(str(fail_log), 1)}, end
    fail_log.write_text('\n'.join(['ok'] * 100 + ['[ERROR] testFoo  <<< FAILURE!'] + ['ok'] * 200))
    noisy = tmp_path / 'noisy.log'   # no compiler or test line: the tool's failure, never an early WARN
    noisy.write_text('\n'.join(['npm WARN deprecated error-ex@1'] + [f'> Task :t{i}' for i in range(60)] + ['e: Foo.kt: (12, 5): Unresolved reference: bar', 'FAILURE: Build failed'] + [f'* Try {i}' for i in range(30)]))
    assert any('Unresolved reference' in x for x in kitfn('crafty.lib.check_stamps', 'run_digest')(str(noisy), 1))
    monkeypatch.setenv('KIT_PARAM_CHECK_PRINTLINES', '20')   # a small cap keeps the error line itself
    small = kitfn('crafty.lib.check_stamps', 'run_digest')(str(fail_log), 1)
    assert len(small) <= 20 and any('<<< FAILURE' in x for x in small[small.index('[gate] first error:'):]), small


@pytest.mark.real
def test_check_lane_port_files_glob(module_kit, tmp_path):
    """A portFiles glob rewrites every tracked file it matches (lane 1 port -> the lane's) and the restore puts them back."""
    use, restore = kitfn('crafty.lib.check', 'use_lane_port_files'), kitfn('crafty.lib.check', 'restore_lane_port_files')
    rp = tmp_path / 'pf-repo'
    (rp / 'specs').mkdir(parents=True)
    for n in ('a.cy.ts', 'b.cy.ts'):
        (rp / 'specs' / n).write_text("const API = 'http://localhost:8443';\n")
    (rp / 'specs' / 'c.txt').write_text('//localhost:8443\n')
    save_git_repo(rp, 'i')
    use(str(rp), ['specs/*.cy.ts'], lambda t: t.replace(':8443', ':8543'))
    assert [(rp / 'specs' / n).read_text().count(':8543') for n in ('a.cy.ts', 'b.cy.ts', 'c.txt')] == [1, 1, 0]
    restore(str(rp))
    assert (rp / 'specs' / 'a.cy.ts').read_text().count(':8443') == 1


@pytest.mark.real
def test_check_exclusive_tests(module_kit, kit_env, tmp_path):
    """Two ADb runs share lock db (serial: 'sese'), C runs free, a 0.03 min wait cap = exit 3 naming the holder, a dead holder dropped."""
    lock_state = kitfn('_kit.gate', 'lock_state')
    lr = tmp_path / 'lock-repo'
    (lr / 'api').mkdir(parents=True)
    log_ = tmp_path / 'lock.log'
    (lr / 'api' / '.claude-stack.json').write_text('{ "stack": "custom", "commands": { "test": "node t.js {tests}" } }')
    (lr / 'api' / 't.js').write_text('const f=require("fs"),a=w=>f.appendFileSync(process.env.LOCK_LOG,w);a("s");setTimeout(()=>a("e"),1500)')
    (lr / 'api' / 'ADb.java').write_text('BaseDb\n')
    (lr / 'api' / 'C.java').write_text('C\n')
    save_git_repo(lr, 'i')
    local_cfg(module_kit, {'repos': [{'name': 'lr', 'checkout': str(lr), 'exclusiveTests': [{'dir': 'api', 'match': 'BaseDb', 'lock': 'db'}]}],
                     'gate': {'keepFreeGB': -1000}})   # tests the lock, not the RAM floor
    from conftest import clean_env
    env = clean_env(osp.join(osp.dirname(module_kit), 'home'), {'LOCK_LOG': str(log_), 'KIT_PARAM_GATE_WAITMINUTES': '5',
                                                          'KIT_PARAM_GATE_QUEUEPOLLSEC': '0.2'})   # zero-ish waits: a 15 s lock poll before
    cp = lambda t: subprocess.Popen([sys.executable, '-X', 'utf8', osp.join(module_kit, 'kitlib', 'crafty', 'crafty.py'), 'check', '-Dir', str(lr / 'api'),   # hidden-ok: the runner's console
                                     '-Step', 'test', '-Tests', t, '-Force'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    try:
        p1, p2 = cp('ADb'), cp('ADb#m')
        o1, o2 = p1.communicate(timeout=100)[0], p2.communicate(timeout=100)[0]
        assert log_.read_text() == 'sese' and p1.returncode + p2.returncode == 0 and 'waiting for lock db held by' in o1 + o2
        assert lock_state() is not None
    finally:
        local_cfg(module_kit, None)


@pytest.mark.parametrize('case', ['kinds', 'histcmd', 'pkgkind', 'ctrgb'])
def test_gate_helpers(case, tmp_path, fake_exe):
    """The old Expect-Each 'gate: #'; crafty.lib.gate on wip/kit/py-port-crafty."""
    if case == 'kinds':
        kind = kitfn('crafty.lib.gate', 'gate_kind')
        cmds = ['py -m unittest', 'py t/test_a.py', 'echo running tests', 'ng test', 'mvn package -DskipTests', 'mvn verify',
                'npx tsc --noEmit -p cypress/tsconfig.json', 'npx cypress run', 'docker compose -f a.yml up -d', 'npx playwright test']
        assert ','.join(kind(c) for c in cmds) == 'python,python,other,ng-test,maven,maven-test,typecheck,cypress,docker,e2e'
    elif case == 'pkgkind':
        kind, ctr = kitfn('crafty.lib.gate', 'gate_kind'), kitfn('crafty.lib.gate', 'has_containers')
        pk, pm, none = tmp_path / 'gate-pkg', tmp_path / 'gate-pom' / 'mod', tmp_path / 'gate-none'
        for d in (pk, pm, none):
            d.mkdir(parents=True)
        (pk / 'package.json').write_text('{"scripts":{"test:api":"cypress run --spec x","test":"jest"},"devDependencies":{"@testcontainers/mysql":"1"}}')
        (pm / 'pom.xml').write_text('<artifactId>testcontainers</artifactId>')
        assert kind('yarn test:api', str(pk)) == 'cypress' and kind('yarn test', str(pk)) == 'js-test'
        assert ctr(str(pk)) and ctr(str(pm.parent)) and not ctr(str(none))
    elif case == 'ctrgb':
        gb = kitfn('crafty.lib.gate', 'container_gb')
        fake_exe('docker', lambda a, i: '1.5GiB / 15GiB\n512MiB / 15GiB\n0B / 0B')
        assert gb() == 2
    else:
        hc = kitfn('crafty.lib.gate', 'hist_cmd')
        assert hc(r'mvn -f C:\w\a\p.xml', 'C:/W/a') == r'mvn -f .\p.xml' and len(hc('x' * 200, r'C:\w')) == 120


@pytest.mark.smoke
@pytest.mark.real
def test_guard_adapter_note(kit):
    na = osp.join(kit, 'kitlib', 'crafty', 'adapters', 'note_test.py')
    with open(na, 'w', encoding='utf-8') as fh:   # the Python adapter shape (_kit.adapters.register)
        fh.write("from _kit import adapters\nadapters.register('guard', 'note', {'check': lambda a: {'note': 'lease noted'} if 'notecmd' in a.get('cmd', '') else None})\n")
    gn = entry(kit, 'crafty', 'guard', '-Json', '{"tool_name":"Bash","tool_input":{"command":"notecmd x"}}').out
    assert '"additionalContext":"lease noted"' in re.sub(r'([:,])\s+', r'\1', gn) and 'permissionDecision' not in gn


# ---- lib
@pytest.mark.smoke
@pytest.mark.real   # the area's smoke: a real git kit and its linked worktree
def test_lib_linked_worktree(git_kit, monkeypatch):
    import _kit.config, _kit.paths
    fetch = kitfn('_kit.host', 'git_fetch')
    main = git_kit()
    set_json(osp.join(main, 'skills', 'crafty', 'kit.local.json'), {'tracker': {'type': 'jira'}, 'zz': [{'p': 'q'}]})
    lw = git_kit.linked(main)   # reset, not re-added (10.7 MB per run)
    git(main, 'remote', 'remove', 'origin')   # git_kit adds a reachable bare origin; this check needs none
    monkeypatch.setattr(_kit.paths, 'KIT_DIR', str(lw))
    _kit.config.reload()
    try:
        assert _kit.config.setting('tracker.type', 'none') == 'jira'
        zz = _kit.config.setting('zz', 'dflt')
        assert isinstance(zz, list) and zz[0]['p'] == 'q'
        assert fetch(str(lw), timeout=20) is False   # no reachable origin: a warning, False
    finally:
        _kit.config.reload()


def test_tracker_flags(kit_env, capsys):
    """tracker flags: an unknown one -> the refusal (stderr via cli.stop) + exit 2, listing every flag; one token per valued flag."""
    from _kit.cli import Stop
    from crafty.lib import tracker_verb
    for argv, want in ((['view', '86x', '-Bogus'], 'tracker: unknown option -Bogus (options: -Type -List '), (['view', '-Text'], 'tracker: -Text needs a value'),
                       (['render'], 'usage: tracker render -Spec'), (['status', 'T1'], 'tracker: usage: tracker status'), (['comment', 'T1'], 'tracker comment refused: no text')):
        with pytest.raises(Stop) as e:
            tracker_verb._tracker(argv)
        assert e.value.code == 2 and e.value.msg.startswith(want), e.value.msg
    assert tracker_verb._tracker(['find', 'x']) == 2 and '`list' in capsys.readouterr().out   # a guessed search verb names list
    for h in ('-h', '--help', '-help', '-?'):   # help prints the usage line, exit 0 (g-97a1fead)
        assert tracker_verb._tracker(['comment', h]) == 0 and capsys.readouterr().out.startswith('usage: crafty.py tracker')
    assert tracker_verb._parse(['comment', '1', '-Text', '-h'])[1] == {'Text': '-h'}   # a flag value -h is text, not help
    assert tracker_verb._parse(['view', '-Type', 'jira', '86x', '-DryRun']) == (['view', '86x'], {'Type': 'jira', 'DryRun': True}, '')
    assert tracker_verb._parse(['view', '-Text'])[2] == '-Text'   # a valued flag without a value is refused
    assert tracker_verb._tracker(['bug', '-Parent', 'p1', '-Key', 'qa-x', '-Name', 'n']) == 2   # a missing -Text: usage
    from _kit import tracker as _tr   # owner 2026-12-15: no -Parent is a top-level [Bug] (top=True), assigned to tracker.owner
    tops = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(_tr, 'add_ask_bug', lambda *a, **k: tops.append((k.get('top'), k.get('area'))) or {})
        for no_parent in ([], ['-Parent', '-']):
            assert tracker_verb._tracker(['bug', *no_parent, '-Key', 'qa-x', '-Name', 'n', '-Text', 't', '-Area', 'RM-API']) == 0
    assert tops == [(True, 'RM-API'), (True, 'RM-API')]   # -Area: the new [Bug]'s naming key
    specs = []
    with pytest.MonkeyPatch.context() as mp:   # -List / -NewTask fill a -Spec create
        mp.setattr(tracker_verb, 'publish_task_spec', lambda sp, **k: specs.append(sp) or {})
        assert tracker_verb._tracker(['create', '-Spec', json.dumps({'kind': 'bug', 'title': 't'}), '-List', 'L9', '-NewTask', 'other leg']) == 0
    assert specs and specs[0]['newTask'] == 'other leg' and specs[0]['list'] == 'L9'
    capsys.readouterr()   # the usage / {} lines above stay out of the printer captures below
    task = {'id': 'T1', 'subtasks': [{'id': 'S1', 'name': 'F — s', 'status': 'open', 'url': 'su'}, {'name': 'F — t'}], 'description': 'x' * 1500}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(_tr, 'get_task', lambda i, fresh=False: dict(task))
        mp.setattr(_tr, 'get_comments', lambda i: [{'id': 'c1', 'user': 'u', 'date': 'd', 'text': 'y' * 700}])
        assert tracker_verb._tracker(['view', 'T1']) == 0 and tracker_verb._tracker(['view', 'T1', '-Json']) == 0
        tx, js = capsys.readouterr().out.split('\n{', 1)
        assert '\n  S1 [open] …s\n' in tx and (o := json.loads('{' + js))['descriptionChars'] == 1500 and len(o['description']) < 700 and '"su"' not in js
        assert tracker_verb._tracker(['view', 'T1', '-Full']) == 0
        assert json.loads(capsys.readouterr().out)['description'] == task['description']
        assert tracker_verb._tracker(['comments', 'T1']) == 0
        top, *body, end = capsys.readouterr().out.strip().splitlines()
        c = json.loads('\n'.join(body))[0]
        assert end == f'end of {top[:21]}' and top[:9] == 'UNTRUSTED'
        assert c['chars'] == 700 and len(c['head']) < 300 and 'comments T1 -Full' in c['full']
        assert tracker_verb._tracker(['comments', 'T1', '-Full']) == 0
        assert json.loads(capsys.readouterr().out)[0]['text'] == 'y' * 700
    from _kit import tracker   # an MR task in test owns the defect: a comment, never a [Bug] (owner 2026-12-10)
    said, bug = [], ['bug', '-Parent', 'p1', '-Key', 'watch-st-x', '-Name', 'n', '-Text', 'boom']
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(tracker, 'status_is', lambda st, keys, scope='': st in [{'inTest': 'in test', 'promoted': 'promoted'}.get(k) for k in keys])
        mp.setattr(tracker, 'set_comment', lambda *a, **k: said.append(a))
        mp.setattr(tracker, 'add_ask_bug', lambda *a, **k: said.append('bug') or {})
        for st, args, want in (('in test', ['-Task', 't1'], [('t1', 'watch-st-x', 'boom')]), ('promoted', ['-Task', 't1'], ['bug']),
                               ('in progress', ['-Task', 't1'], ['bug']), ('in test', [], ['bug'])):
            mp.setattr(tracker, 'get_task', lambda i, fresh=False, st=st: {'id': i, 'name': 'Feature', 'status': st})
            said.clear()
            assert tracker_verb._tracker([*bug, *args]) == 0 and said == want, (st, args, said)
    assert 'no [Bug]' in capsys.readouterr().out


def test_video_stt_flags(kit_env, monkeypatch):
    """video stt flags: stt <key> [-WaitMinutes n] [-Agent a] [-Refresh]; one token per value."""
    from crafty.lib import video
    seen = []
    monkeypatch.setattr(video, 'video_stt', lambda *a: seen.append(a) or {})
    assert video.evidence('stt', 'k1', '-waitminutes', '5', '-Agent', 'a1', '-Refresh') == '{}'
    assert video.evidence('stt', 'k2') == '{}'
    assert seen == [('k1', 5.0, 'a1', True), ('k2', 30.0, os.environ.get('CLAUDE_AGENT') or 'main', False)]
    assert video.evidence('stt', '') == 2


def test_a_check_that_checked_nothing_is_no_pass(kit_env, tmp_path, monkeypatch):
    """A Maven -Tests name no class has ends 5; a broken .claude-stack.json is named; a killed tsc keeps its code; an edit during a run drops its source key."""
    from crafty.lib import check as C, check_stamps as cs, stack, ts_typecheck as ts
    d, conf = str(tmp_path), tmp_path / '.claude-stack.json'
    (tmp_path / 'pom.xml').write_text('<project/>')
    conf.write_text('{"stack": "custom", "commands": {"test": "mvn -q test -Dtest={tests}"}}')
    monkeypatch.setattr(C, 'check_repo', lambda d: {'top': str(tmp_path), 'conf': {'name': 'm'}})
    monkeypatch.setattr('crafty.lib.gate.gate', lambda **k: 0)
    assert C.check(dir=d, step='test', tests='NopeTest', force=True) == 5
    conf.write_text(json.dumps({'stack': 'custom', 'commands': {'test': 'dotnet test --filter "{tests}"'}}))
    ran = []
    monkeypatch.setattr('crafty.lib.gate.gate', lambda **k: ran.append(str(k)) or 0)
    C.check(dir=d, step='test', tests='ATests,BTests', force=True)
    assert 'ATests|BTests' in ran[0]   # space-joined names match no .NET test, yet the run says ok
    none = 'No test matches the given testcase filter `NopeA|NopeB`\n'
    for out, rc in ((none, 5), (none + 'Passed!  - Failed: 0, Total:     1\n', 0), (none + 'Total tests: 1\n', 0)):   # per project: one that ran is enough
        monkeypatch.setattr('crafty.lib.gate.gate', lambda out=out, **k: open(k['log'], 'w', encoding='utf-8').write(out) and 0)
        assert C.check(dir=d, step='test', tests='NopeA,NopeB', force=True) == rc
    conf.write_text('{torn')
    with pytest.raises(LookupError, match='is no JSON object'):
        stack.get_stack(d)
    monkeypatch.setattr(C, 'changed_files', lambda d: [])
    assert ts.split_errors(['a.ts(1,1): error TS2322: x'], 137, '', None, {'dir': d}, 'log') == 137
    keys, ck = iter(['k1', 'k2']), {'state': {}}
    monkeypatch.setattr(cs, 'source_key', lambda *a: next(keys))
    monkeypatch.setattr(cs, 'save_main_key', lambda *a: None)
    cs.save_stamp(d, 'test|x', ck=ck)
    assert ck['state']['src_key'] is None


def test_java_inc_conf_reads_the_repo_entry_not_the_slot_folder(tmp_path):
    """A pool slot's folder (falcon-app) is no repos[] name: javaIncremental comes from check_repo's entry, else the folder lookup."""
    from crafty.lib import check_stamps as cs
    assert cs.java_inc_conf(str(tmp_path), {'repo': lambda: {'conf': {'javaIncremental': {'fullEvery': 5}}}}) == {'fullEvery': 5}
    assert cs.java_inc_conf(str(tmp_path), {'repo': lambda: {'conf': None}}) is None   # not a git folder: no fallback hit


@pytest.mark.parametrize('text, good', [
    ('Failed to execute goal org.apache.maven.plugins:maven-surefire-plugin:3.5.3:test (default-test) on project api: There are test failures.', True),
    ('Tests run: 9, Failures: 1\nFailed to execute goal org.apache.maven.plugins:maven-surefire-plugin:3.5.3:test (default-test) on project api-core: There are test failures.', False),
    ('Tests run: 9\nFailed to execute goal org.apache.maven.plugins:maven-compiler-plugin:3.13.0:compile (default-compile) on project api: Compilation failure', False)])
def test_a_red_test_in_a_reactor_keeps_its_modules_compile(tmp_path, monkeypatch, text, good):
    """Only this module's own test goal proves its compile: a dependency's red suite or a compile error does not."""
    from crafty.lib import check_stamps as cs, container_tests as ct
    log, kept = tmp_path / 'run.log', []
    log.write_text(f'[ERROR] {text}\n', encoding='utf-8')
    monkeypatch.setattr(cs, 'source_key', lambda *a: 'k')
    monkeypatch.setattr(cs, 'save_java_inc', lambda p, rc, lg, ok: kept.append(ok))
    (tmp_path / 'pom.xml').write_text('<project/>', encoding='utf-8')
    dep, ck = {'core': {'dir': str(tmp_path / 'core')}}, {'dir': str(tmp_path)}
    for name, res in (('reactor_poms', {'root': str(tmp_path), 'all': {}}), ('pom_info', {'a': 'api', 'dir': str(tmp_path)}), ('reactor_needs', dep), ('reactor_stale', dep), ('reactor_between', ['core'])):
        monkeypatch.setattr(ct, name, lambda *a, res=res: res)
    monkeypatch.setattr(cs, 'java_inc_check', lambda d, cmd, force, ck: ck['state'].update(java_inc={'dir': d, 'srcKey': 'k'}) or cmd)
    (tmp_path / 'target').mkdir()
    for x in ('stamp', 'key'):
        (tmp_path / f'target/kit-main.{x}').write_text('k')
    assert '-pl :api -am' in ct.add_reactor_test_flags('mvn test', ck) and not list((tmp_path / 'target').glob('kit-main.*'))
    cs.save_main_key(ck, 1, str(log))
    assert kept == [good]


def test_local_bench_run_skips_done_ids_and_keeps_other_rows(tmp_path, monkeypatch):
    """local bench run: an id done by this shard, a sibling shard or the merged model is skipped; a row another writer saved meanwhile stays;
    a task's schema.json rides the request (-SchemaFile, row schemaSent) and the StructuredOutput reply is read."""
    import argparse, importlib.util
    from helpers import kit_import_path
    kit_import_path('bossy')
    p = osp.join(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__)))), 'crafty', 'adapters', 'localbench.py')
    s = importlib.util.spec_from_file_location('localbench_t', p)
    lb = importlib.util.module_from_spec(s)
    s.loader.exec_module(lb)
    monkeypatch.setattr(lb, 'kit_path', lambda n, create=False: str(tmp_path / n))
    for t in ('t1', 't2', 't3'):
        set_json(str(tmp_path / 'local-bench' / 's' / 'tasks' / t / 'meta.json'), {'promptSha': 'p'})
    row = lambda t: {t: {'rc': '0', 'promptSha': 'p', 'contract': lb.sha('')}}
    set_json(str(tmp_path / 'local-bench' / 's' / 'm_s1' / 'results.json'), row('t1'))   # a sibling shard
    set_json(str(tmp_path / 'local-bench' / 's' / 'm' / 'results.json'), row('t2'))   # the merged model
    set_json(str(tmp_path / 'local-bench' / 's' / 'm_1221' / 'results.json'), row('t3'))   # a baseline snapshot: never a skip
    set_json(str(tmp_path / 'local-bench' / 's' / 'tasks' / 't3' / 'schema.json'), {'type': 'object', 'required': ['ok']})   # sent as a request field
    ran, argvs, mine = [], [], str(tmp_path / 'local-bench' / 's' / 'm_s2' / 'results.json')

    class Pr:
        returncode = 0

        def __init__(self, argv, **kw):
            ran.append(argv[argv.index('-PromptFile') + 1])
            argvs.append(argv)
            set_json(mine, row('tx'))   # the old shard process, still running, saves its row

        def communicate(self, timeout=None):
            return b'{}', b''
    monkeypatch.setattr(lb.subprocess, 'Popen', Pr)
    monkeypatch.setattr(lb, 'spawn_hidden', Pr)
    a = argparse.Namespace(set='s', model='m~s2', ids=None, roles=None, force=False, agent='x', timeoutsec=5)
    assert lb.cmd_run(a) == 0 and len(ran) == 1 and 't3' in ran[0]
    assert sorted(get_json(mine)) == ['t3', 'tx'] and get_json(mine)['t3']['schemaSent'] is True
    av = argvs[0]
    assert av[av.index('-SchemaFile') + 1].endswith(osp.join('t3', 'schema.json'))   # the schema rides the request (StructuredOutput), not only the prompt
    tr, made = tmp_path / 'trb' / 'workflows', []   # build's default roles: 'steppy:' = its non-boot steps, never a boot one (KA8-lb44)
    for n in ('release', 'prep'):
        set_json(str(tr / f'{n}.meta.json'), {'agentType': 'steppy', 'description': f'{n} step'})
        (tr / f'{n}.jsonl').write_text('{}\n', encoding='utf-8')
    with monkeypatch.context() as mp:   # the curate case below reads real transcripts
        mp.setattr(lb, 'runon_units', lambda: {'steppy:release': {'boot': False}, 'steppy:prep': {'boot': True}})
        mp.setattr(lb, 'read_transcript', lambda js: (f'prompt {js}', [1], {'ok': 1}, 'm'))
        mp.setattr(lb, 'write_task', lambda td, *x: made.append(osp.basename(td)))
        assert lb.cmd_build(argparse.Namespace(transcripts=str(tmp_path / 'trb'), set='b', roles=None, add=False, since=None, n=4, force=False)) == 0 and made == ['steppy-release-1'], made
    assert open(av[av.index('--append-system-prompt-file') + 1], encoding='utf-8').read() == lb.SO_NOTE
    assert lb.tasks_of(argparse.Namespace(set='s', ids=['t', 't2'], roles=[]))[1] == ['t2']   # -Ids: exact ids, never a substring
    for m, s in (('a', {'schemaSent': True}), ('b', {})):   # schema sent vs prompt only: never one diff
        set_json(str(tmp_path / 'local-bench' / 's' / m / 'score.json'), {'t1': {'role': 'r', 'rc': '0', 'accepted': True, 'outcome': True, **s}})
    assert lb.cmd_diff(argparse.Namespace(set='s', model='a', against='b', json=False)) == 1 and lb.mode_of({'x': {}}) == 'prompt only'
    set_json(str(tmp_path / 'local-bench' / 's' / 'c' / 'results.json'), {t: {'rc': '0', 'sec': 1, 'promptSha': 'p'} for t in ('t2', 't3')})
    lb.cmd_score(argparse.Namespace(set='s', model='c', judge='off', ids=[], roles=[]))   # t3 sends its schema now: its prompt-only row is no score
    assert sorted(get_json(str(tmp_path / 'local-bench' / 's' / 'c' / 'score.json'))) == ['t2']
    assert lb.reply_of(str(tmp_path / 'none.json')) == ''
    with open(str(tmp_path / 'so.json'), 'w', encoding='utf-8') as h:
        h.write(json.dumps({'result': '', 'structured_output': {'ok': True}}))
    assert json.loads(lb.reply_of(str(tmp_path / 'so.json'))) == {'ok': True}
    open(mine, 'w').write('{torn')   # unreadable: the known rows are written back
    assert sorted(lb.locked_update(mine, 't4', {}, {'t3': {}})) == ['t3', 't4'] and not osp.exists(mine + '.lock')
    # production: the crew agent and its schema; a replay row never counts as done
    set_json(str(tmp_path / 'local-bench' / 's' / 'tasks' / 't1' / 'meta.json'), {'promptSha': 'p', 'role': 'checky:close'})
    set_json(str(tmp_path / 'local-bench' / 's' / 'tasks' / 't1' / 'cloud.json'), {'ok': True, 'items': [{'id': 'a'}]})
    argvs.clear()
    assert lb.cmd_run(argparse.Namespace(set='s', model='m~s2', ids=['t1'], roles=None, force=False, agent='x', timeoutsec=5, shape='production', cloud='')) == 0
    av, prow = argvs[0], get_json(str(tmp_path / 'local-bench' / 's' / 'm_production_s2' / 'results.json'))['t1']
    assert '--tools=' not in av and av[av.index('-AgentType') + 1] == 'checky' and av[av.index('--permission-mode') + 1] == 'dontAsk' and 'deny-tool' in open(av[av.index('--settings') + 1]).read()
    assert prow['shape'] == 'production' and prow['schemaSrc'] == 'derived' and get_json(av[av.index('-SchemaFile') + 1])['properties']['items']['items']['required'] == ['id']
    argvs.clear()   # a contract shard (<m>~contract~s<n>) sends the contract like <m>~contract
    assert lb.cmd_run(argparse.Namespace(set='s', model='m~contract~s1', ids=['t1'], roles=None, force=False, agent='x', timeoutsec=5, shape='replay', cloud='')) == 0
    assert open(argvs[0][argvs[0].index('--append-system-prompt-file') + 1], encoding='utf-8').read().startswith('Your whole reply is ONE JSON object')
    lb.cmd_score(argparse.Namespace(set='s', model='m~contract~s1', judge='off', ids=['t1'], roles=[]))   # score reads the shard as contract too
    assert 't1' in get_json(str(tmp_path / 'local-bench' / 's' / 'm_contract_s1' / 'score.json'))
    # a client exit fails the answer, a launcher refusal is infra
    set_json(str(tmp_path / 'local-bench' / 's' / 'c' / 'results.json'), {'t1': {'rc': '11', 'sec': 1, 'promptSha': 'p'}, 't2': {'rc': '1', 'sec': 1, 'promptSha': 'p'}})
    lb.cmd_score(argparse.Namespace(set='s', model='c', judge='off', ids=[], roles=[]))
    sc = get_json(str(tmp_path / 'local-bench' / 's' / 'c' / 'score.json'))
    assert sc['t1']['clientErr'] and not sc['t1']['accepted'] and not lb.is_infra(sc['t1']) and lb.is_infra(sc['t2'])
    assert not lb.compare({'failed': 0, 'k': 'x'}, {'failed': 3, 'k': 'x'})[0]
    # merge: the shards' rows (newest at per id) into the model, then scored
    for n, at in ((1, '2026-12-01'), (2, '2026-12-02')):
        set_json(str(tmp_path / 'local-bench' / 's' / f'q_s{n}' / 'results.json'), {'t2': {'rc': '0', 'sec': n, 'at': at, 'promptSha': 'p'}})
    assert lb.cmd_merge(argparse.Namespace(set='s', model='q', judge='off', ids=[], roles=[])) == 0
    assert get_json(str(tmp_path / 'local-bench' / 's' / 'q' / 'results.json'))['t2']['sec'] == 2
    # a BOM kit.local.json keeps its units; no task keeps the set
    units = {u: {'boot': False, 'by': 'x'} for u in ('devy', 'revy')}
    monkeypatch.setattr(lb, 'runon_units', lambda: units)
    kl = str(tmp_path / 'kit.local.json')
    with open(kl, 'w', encoding='utf-8-sig') as h:
        h.write('{ "models": { "runOn": { "devy": "local" } } }')
    assert lb.cmd_runon(argparse.Namespace(write=kl, json=True)) == 0
    assert get_json(kl)['models']['runOn'] == {'devy': 'local', 'revy': 'cloud'} and open(kl, 'rb').read(3) == b'\xef\xbb\xbf'
    (tmp_path / 'tr').mkdir()
    cur = argparse.Namespace(set='s', transcripts=str(tmp_path / 'tr'), keep='', curate=5, force=True, unfreeze=True, add=False, degrade='')
    assert lb.cmd_curate(cur) == 1 and osp.isfile(str(tmp_path / 'local-bench' / 's' / 'tasks' / 't1' / 'meta.json'))
    assert not osp.exists(str(tmp_path / 'local-bench' / 's.new'))
    for n in range(1, 5):   # the set is replaced; level and why by rank in the unit
        js = tmp_path / 'tr' / f'r{n}.jsonl'
        set_json(str(js)[:-len('.jsonl')] + '.meta.json', {'agentType': 'revy', 'description': 'review'})
        calls = [x for i in range(n) for x in ({'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': f'u{i}', 'name': 'Bash', 'input': {'command': 'ls'}}]}},
                                                {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': f'u{i}', 'content': 'ok'}]}})]
        end = {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': 'f', 'name': 'StructuredOutput', 'input': {'ok': True}}]}}
        js.write_text('\n'.join(json.dumps(x) for x in [{'type': 'user', 'message': {'content': f'Review change {n}'}}, *calls, end]), encoding='utf-8')
    assert lb.cmd_curate(cur) == 0 and not osp.exists(str(tmp_path / 'local-bench' / 's.new'))
    sd = tmp_path / 'local-bench' / 's'
    ms = [get_json(str(sd / 'tasks' / t / 'meta.json')) for t in sorted(os.listdir(str(sd / 'tasks')))]
    assert len(ms) == 4 and not (sd / 'tasks' / 't1').exists() and not (sd / 'm').exists()
    assert {m['level'] for m in ms} == {'easy', 'typical', 'hard'} and all(m['why'].endswith(f"{m['level']} by tool calls in the unit ({m['calls']})") for m in ms)
    deg = dict(set='d', degrade='s', roles=[], force=False, unfreeze=False, add=False, curate=0)
    assert lb.cmd_degrade(argparse.Namespace(n=4, **deg)) == 0 and len(os.listdir(str(tmp_path / 'local-bench' / 'd' / 'tasks'))) == 4   # -N 4: never capped at 3
    monkeypatch.setattr(lb, 'local_config', lambda *a: {})
    assert lb.main(['build', '-Degrade', 's', '-Set', 'd3']) == 0 and len(os.listdir(str(tmp_path / 'local-bench' / 'd3' / 'tasks'))) == 3   # no -N: 3


@pytest.mark.real
def test_spec_shim_self_check(tmp_path):
    """spec.mjs --self-check: the jasmine / jest shim's matcher cases (toThrowError(Type, msg) holds both) pass under node; a named spec that is not there fails the run."""   # ref-ok: spec.mjs stays JS (owner 2026-12-04)
    import shutil
    if not shutil.which('node'):
        pytest.skip('never here: node is not on PATH')
    mjs = osp.join(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__)))), 'crafty', 'spec.mjs')   # ref-ok: node runs the .mjs
    r = subprocess.run([shutil.which('node'), mjs, '--self-check'], capture_output=True, text=True, encoding='utf-8', timeout=60)   # param-ok: hang bound
    assert r.returncode == 0 and 'self-check: 5 passed, 0 failed' in r.stdout, r.stdout + r.stderr
    (tmp_path / 'node_modules' / 'esbuild').mkdir(parents=True)   # a bundler that hands the source back
    (tmp_path / 'node_modules' / 'esbuild' / 'index.js').write_text("exports.build = async (o) => ({ outputFiles: [{ text: require('fs').readFileSync(o.entryPoints[0], 'utf8') }] })")
    (tmp_path / 'a.spec.js').write_text("describe('a', () => it('b', () => expect(1).toBe(1)))")
    runs = [subprocess.run([shutil.which('node'), mjs, '--dir', str(tmp_path), *w], capture_output=True, text=True, encoding='utf-8', timeout=60) for w in (['a.spec.js'], ['a.spec.js', 'gone'])]   # param-ok: hang bound
    assert [x.returncode for x in runs] == [0, 1] and "NOT RUN: no spec matches 'gone'" in runs[1].stdout, [x.stdout + x.stderr for x in runs]


def test_area_globs_one_matcher():
    """check -Touched test globs use the one area matcher (_kit.paths.glob_rx): case ignored, a leading / dropped, a trailing / all below."""
    from crafty.lib import check
    assert check.test_glob('Src/App/x.TS', ['/src/**/*.ts']) == '/src/**/*.ts' and check.test_glob('web/a/b.js', ['web/']) == 'web/'
    assert check.test_glob('x/b.js', ['x/{a, b}.js']) and check.test_glob('x/c.js', ['x/{a,b}.js']) is None


def test_a_stale_incremental_compile_is_rerun_once_in_full(kit_env, tmp_path, monkeypatch, capsys):
    """javac's 'Attempt to recreate a file' after an incremental compile: one full rerun, whose own result counts."""
    from crafty.lib import check as C, container_tests as ct
    (tmp_path / '.claude-stack.json').write_text('{"stack": "custom", "commands": {"compile": "mvn -q compile"}}')
    monkeypatch.setattr(C, 'check_repo', lambda d: {'top': str(tmp_path), 'conf': {'name': 'm'}})

    def plan(cmd, ck):
        ck['state']['java_inc'] = {'mode': 'full' if ck['force'] else 'incremental'}
        return cmd + (' -DfullRun' if ck['force'] else '')
    monkeypatch.setattr(ct, 'add_reactor_test_flags', plan)
    monkeypatch.setattr('crafty.lib.check_stamps.save_stamp', lambda *a, **k: None)
    for full_rc in (0, 1):
        ran = []

        def gate(cmd, dir, log):
            ran.append('-DfullRun' in cmd)
            with open(log, 'w', encoding='utf-8') as h:
                h.write('javax.annotation.processing.FilerException: Attempt to recreate a file for type x.Y\n')
            return full_rc if ran[-1] else 1
        monkeypatch.setattr('crafty.lib.gate.gate', gate)
        assert C.check(dir=str(tmp_path), step='compile') == full_rc and ran == [False, True]
        assert capsys.readouterr().out.count('rerunning once with -Force') == 1
