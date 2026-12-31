"""crafty lib/guard_basetools.py check_base_tools: a shell command runs; long reads, diffs and waits are capped (bypass mode) or get one hint;
ending a process, another agent from the shell and a workflow step's endless wait are denied.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area guard-basetools. Exit codes: pytest's (0 pass, 1 a test failed)."""
import importlib
import json
import os
import shutil
import subprocess

import pytest


def told(got):
    """A rule's answer as text: a deny, a hint, the words of a rewrite ('' none)."""
    return got if isinstance(got, str) else (got or {}).get('note') or (got or {}).get('why') or ''


def test_poll_loops_and_long_commands_name_the_background_one_shot(monkeypatch, tmp_path):
    from crafty.lib import guard_basetools as gb   # G1 poll loops, G2 long foreground commands: the hint names the background one-shot
    monkeypatch.setattr(gb, 'in_workflow', lambda hook: False)
    raw = lambda c, **ti: gb.check_base_tools({'raw': c, 'rw': '', 'hook': {'tool_name': 'Bash', 'tool_input': ti, 'cwd': str(tmp_path)}})

    def bt(c, **ti):
        assert not isinstance(raw(c, **ti), str), c   # never a deny
        return told(raw(c, **ti))
    assert 'bossy.py land wait -Branch' in bt('until bossy.py land status | grep -q LANDED; do sleep 20; done')
    assert 'bossy.py land wait' in bt("timeout 3300 bash -c 'until bossy.py land status | grep -q x; do sleep 20; done'", run_in_background=True)   # a verb exists
    assert not bt("timeout 3300 bash -c 'until curl -sf h; do sleep 20; done'", run_in_background=True)   # no verb: the crew form
    assert not bt("timeout 25 bash -c 'until curl -sf h; do sleep 1; done'") and not bt('until test -f o; do sleep 2; done', timeout=20000)   # <= guard.sleepMaxSec
    assert bt("timeout 5 git fetch; bash -c 'until test -f x; do sleep 5; done'") and bt('timeout 5 git fetch && python kit_tests.py --area x')   # another statement's timeout
    assert not bt('git commit -m "while true; do sleep 5; done"') and not bt("timeout 3300 bash -c 'until test -f pipeline.log; do sleep 20; done'", run_in_background=True)
    assert 'run_in_background true' in bt("timeout 90 bash -c 'until grep -q EXIT= o.txt; do sleep 2; done'")
    assert not bt('python kitbag.py state todo add t.md G3 "wait with phoney.py acquire -Lane a"') and bt("bash -c 'python phoney.py acquire -Lane a'")   # quoted prose passes
    for c in ('python -X utf8 kitlib/tests/kit_tests.py --area x', './gradlew build', 'python crafty.py pipes -Mrs a!1 -MaxMinutes 55', 'python phoney.py acquire -Lane a',
              'cd "D:/k" && python kit_tests.py --area x -k "a b"', '"C:/Program Files/py/python.exe" kit_tests.py --area x', 'cmd /C "python crafty.py check -Repo x"',
              'pwsh -command "python crafty.py check -Repo x"', "bash -c  'python kit_tests.py --area x'", 'eval "python kit_tests.py --area x"',   # ref-ok: guard inputs
              'OUT="$(python kit_tests.py --area x)"', 'echo "`./gradlew build`"'):   # a quoted command word, script or substitution still runs
        assert 'run_in_background true and no timeout' in bt(c) and not bt(c, run_in_background=True), c
    assert not bt('git commit -m "run kit_tests.py once"') and not bt('python kit_tests.py --help') and not bt('python kitbag.py flow --impact kitlib/tests/kit_tests.py')
    assert not bt('git diff -- a.py kitlib/tests/kit_tests.py') and not bt('python -m py_compile a.py kitlib/tests/kit_tests.py')   # a path after another .py runs nothing
    assert not bt('python kit_tests.py --ask-full') and not bt('python crafty.py check -h') and bt("bash -c 'python kit_tests.py --area x'") and not bt('python kit_tests.py --area x', timeout=20000)
    def sub(c, mode='bypassPermissions', **ti):   # a subagent's call -> the changed input
        got = gb.check_base_tools({'raw': c, 'rw': '', 'hook': {'tool_name': 'Bash', 'tool_input': ti, 'cwd': str(tmp_path), 'agent_id': 'a1', 'permission_mode': mode}}) or {}
        return 'hint' if 'note' in got else got.get('set') or {}
    for c in ('python kit_tests.py --area x', 'python kit_tests.py --area x > o.txt 2>&1; echo $?', 'python crafty.py pipes -Mrs a!1 -MaxMinutes 55', 'python bossy.py land wait -Branch b', 'python envy.py wait -Id r'):
        assert sub(c) == sub(c, timeout=120000) == {'timeout': 600000} and sub(c, timeout=600000) in ({}, {'timeout': 600000}), c   # its turn stays open; past it the command goes on in the background
        assert sub(c, run_in_background=True) == {} and sub(c, timeout=20000) == {}, c   # its own choice stays
        assert sub(c, 'default') == 'hint' and sub(c, 'default', timeout=600000) == {}, c   # no rewrite there: the hint names the call
    deny = lambda c: told(gb.check_base_tools({'raw': c, 'rw': '', 'hook': {'tool_name': 'Bash', 'tool_input': {}, 'cwd': str(tmp_path), 'agent_id': 'a1'}}))
    for c in ('until bossy.py land status | grep -q x; do sleep 20; done', 'sleep 300'):
        assert 'in the foreground, timeout 600000' in deny(c), c   # the hint names the wait that is woken
    monkeypatch.setattr(gb, 'in_workflow', lambda hook: True)   # a workflow step: foreground slices of the verb; an endless wait is denied, its turn end is its result
    assert raw("timeout 90 bash -c 'until grep -q EXIT= o.txt; do sleep 2; done'") is raw('python kit_tests.py --area x') is None
    for c in ('until test -f x; do sleep 5; done', 'sleep 300', 'tail -f a.log'):
        assert isinstance(raw(c), str) and 'you run as a workflow step' in raw(c), c


@pytest.mark.usefixtures('kit_env')
def test_heavy_kit_pytest_names_the_area(monkeypatch):   # guard log 12-21: 40 kit pytest runs got the product gate hint
    gd = importlib.import_module('crafty.lib.guard')
    monkeypatch.setattr(gd, 'write_log', lambda *a, **k: None)

    def deny(cmd, cwd='D:/r/app'):
        g = gd._Guard({'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': cwd})
        g.raw = g.cmd = cmd   # run() sets them
        try:
            g.check_heavy()
        except gd._Done as e:
            return str(e.out)
        return ''
    assert '--area guard-unwrap' in deny('python -m pytest kitlib/tests/crafty_tests/test_guard_unwrap.py -k pkg')
    assert '--area guard-read' in deny('python -m pytest crafty_tests/test_guard_read.py', 'D:/w/.kit-worktrees/k-.claude/kitlib/tests')   # the kit cwd
    assert 'memory gate' in deny('python -m pytest app/tests/test_render.py', 'D:/w/.kit-worktrees/k-app')   # a product worktree (g-0ce7df37)
    assert 'memory gate' in deny('cd D:/w/.kit-worktrees/k-app && python -m pytest tests/test_render.py', 'D:/w/.claude')   # an agent's reset cwd
    assert 'memory gate' in deny('python -m pytest D:/w/.kit-worktrees/k-app/tests/test_render.py', 'D:/w/.claude')
    assert 'memory gate' in deny('python -m pytest tests/test_orders.py')   # a product run keeps the gate hint
    r = '.runtime'
    assert 'memory gate' in deny(f'python -m pytest D:/w/.claude/{r}/work/agents/revy/r-1/test_repro.py')   # an agent-folder repro is no kit test
    assert 'memory gate' in deny('mvn -q \\\n test')
    assert gd.judge("python -X utf8 D:/w/crafty.py gate -Dir x -Cmd 'npx playwright test' -Log l", 'D:/w')[0] != 'deny'
    for c in ('mvn -q dependency:resolve\ntest -f target', './gradlew tasks\ntest -f x'):   # a light call, then a shell `test`
        assert not deny(c), c


@pytest.mark.usefixtures('kit_env')
def test_one_text_for_a_list_setting_is_a_list_of_one(monkeypatch):   # its letters read as patterns refused `echo hello` for everybody
    from _kit import config
    from crafty.lib import guard
    for v, want in (('sbt test', ['sbt test']), (['a', None, 'b'], ['a', 'b']), ({'a': 1}, []), (None, [])):
        monkeypatch.setattr(config, 'setting', lambda k, d=None, *a, v=v: d if v is None else v)
        assert guard._texts('guard.heavyPatterns') == want


def test_gws_download_without_output_denied():
    """gws files export / delete / alt=media without -o writes download.<ext> into the cwd: denied; -o, --help, --dry-run and quoted text pass."""
    from crafty.lib import guard as gd

    def denied(cmd):
        try:
            gd._Guard({'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': 'D:/w'}).run()
        except gd._Done as e:
            return 'gws: add' in str(e.out)
        return False
    deny = ['gws drive files export --params x', 'gws drive files get --params \'{"fileId":"1","alt":"media"}\'', 'gws.cmd drive files export --params x']
    allow = ['gws drive files export -o D:/w/a.txt', 'gws drive files export --help', 'gws drive files delete --params y --dry-run',
             'gws drive files export --params \'{"q":"a&b"}\' -o out.txt', 'git commit -m "gws drive files export fix"']
    assert [c for c in deny if not denied(c)] == [] and [c for c in allow if denied(c)] == []


def test_style_never_refuses(tmp_path):   # owner 2026-12-27: grep, find, cat, ls, sed, chain and inline length run; a diff gets its cap or hint
    from crafty.lib import guard_basetools as gs
    hook = {'tool_name': 'Bash', 'cwd': tmp_path.as_posix()}
    long_code = "python - <<'E'\n" + 'x = 1\n' * 60 + 'E'
    for c in ('ls -dR q q/*x* 2>&1', 'find q -name "*.py" | xargs grep -l fault', "sed -i 's/a/b/' a.py", "sed -n '/^R/,/^E/p' q/d.sh", 'cat q/x.md', 'grep -rn x .', '; '.join(['mkdir q'] * 30), long_code,
              'git log', 'curl -s https://example.com', 'node -e "1"'):
        for tool in ('Bash', 'PowerShell'):
            assert gs.check_base_tools({'raw': c, 'rw': '', 'hook': {**hook, 'tool_name': tool}}) is None, c
    gd = [gs.check_base_tools({'raw': c, 'rw': '', 'hook': hook}) for c in (
        'git -C r diff origin/main...HEAD', 'git show abc:src/a.ts', 'git diff --stat origin/main...HEAD', 'git diff x -- a.py', 'git diff x | head -50', 'git diff', 'git show abc', 'git -C "D:/my dir" show abc', 'git show -n 3', 'git -C r --no-pager show abc')]
    assert 'crafty.py diff -Repo r -Base origin/main -Head HEAD (' in gd[0]['note'] and "git grep -n '<pattern>' abc -- src/a.ts" in gd[1]['note'] and not any(gd[2:5])   # a hint, never a deny
    assert 'git diff --stat, then' in gd[5]['note'] and 'crafty.py diff -Repo . -Head abc (' in gd[6]['note']   # uncommitted work: no parts
    assert "-Repo 'D:/my dir' -Head abc (" in gd[7]['note'] and not any('crafty.py diff' in x['note'] for x in gd[8:])   # 3 is a count, no ref; -Repo cannot carry --no-pager


def test_a_long_diff_runs_cut(tmp_path, monkeypatch):
    from crafty.lib import guard_basetools as gb, guard_scripts as gs
    run = lambda c, mode='bypassPermissions': gs.check_base_tools({'raw': c, 'rw': '', 'hook': {'tool_name': 'Bash', 'cwd': tmp_path.as_posix(), 'permission_mode': mode}}) or ''
    real_int = gs._int
    monkeypatch.setattr(gb, '_int', lambda k: 5400 if k == 'usage.context.bigResultTokens' else real_int(k))   # the cap follows the big-result line: 200 lines
    gd = [run(c) for c in ('cd r && git diff origin/main...HEAD;', "git show a -- '*.ts'; git status", 'git diff a...b # all')] + [run('git diff a...b', 'default')]
    assert gd[0]['rewrite'] == 'cd r && git diff origin/main...HEAD | head -n 200 | head -c 18900' and gd[0]['why'].count('\n') == 0 and 'kit guard: first 200 lines / 18900 chars shown; the rest: ' in gd[0]['why'] and gd[0]['why'].endswith('(base-tool bigdiff)')   # lines and chars, one line
    assert run("git diff a; git show b -- '*.ts'; git show c")['why'].count('(base-tool bigdiff)') == 1   # one hint a call
    mid = run('git diff a...b; git push; git diff c...d')
    assert '| head -n 200' in mid['rewrite'] and 'chars shown; the rest: ' in mid['why'] and '-Head d' in mid['why']   # a cut is always told
    assert gd[1]['rewrite'] == "{ git show a -- '*.ts'; git status\n} | head -n 200 | head -c 18900"   # not last: the whole call (revy 12-23)
    assert 'more: one diff per call' in run('git -C r diff a...b -- x.py; git -C r diff a...b -- y.ts | cut -c1-400')['why']
    assert 'rewrite' not in run('git -C r diff a...b -- x.py; git -C r push') and 'rewrite' not in run('git diff a...b -- x.py; cd r; git status')   # a changing step, a later cd: never grouped
    assert run('cd r && git diff a...b -- x.py; git status')['rewrite'] == 'cd r && { git diff a...b -- x.py; git status\n} | head -n 200 | head -c 18900'   # a first cd still moves the shell
    assert run('git -C r diff a...b -- x.py; git -C r push; git -C r diff b -- y.py')['rewrite'].endswith('y.py | head -n 200 | head -c 18900')   # the last statement still capped
    assert all('rewrite' not in x and 'note' in x for x in gd[2:])   # a comment, a prompting mode: the hint alone
    nf = run('git -C r diff a...b -- x.py y.ts')   # named files: capped, no up-front hint
    assert nf['rewrite'] == 'git -C r diff a...b -- x.py y.ts | head -n 200 | head -c 18900' and 'sed -n 201,400p' in nf['why']
    assert not run('git -C r diff a...b -- x.py', 'default')   # named files outside bypass mode: untouched
    lim = [run('git diff a...b | ' + t) for t in ('head -n 50', 'tail -200', 'sed -n 1,200p', 'grep x', 'head -n 300', 'cat', 'tail -n +2', 'head -n -5')]
    assert [bool(x) for x in lim] == [False] * 4 + [True] * 4, lim   # CTX-2: a limiter counts when it keeps <= the cap's lines
    wp = run('git -C r show a -- x.py | sed -n 15,300p')   # a pipe past the cap: capped (revy 12-22: 5.6-7.1k-token results), a note outside bypass mode
    assert wp['rewrite'] == 'git -C r show a -- x.py | sed -n 15,300p | head -n 200 | head -c 18900' and 'sed -n 201,400p' in wp['why'] and not run('git diff a...b | git apply')   # a consumer pipe: untouched
    for c in ('{ cd s; git status; }', 'true && ! cd s; git status', 'cd'):   # a later cd in any form moves the shell: never behind a pipe
        assert 'rewrite' not in run(f'cd r && git diff a...b -- x.py; {c}'), c
    assert 'rewrite' not in run('cd "$X" && git diff a...b -- x.py; git status')   # a cd that may fail
    assert 'run it alone' in run('cd r && git diff a...b; git log -n 3 --oneline')['why']   # what the shared cap may drop is told
    assert run('git log nosuchref')['rewrite'].endswith(' | head -c 18900; (r=${PIPESTATUS[0]}; [ $r = 141 ] || exit $r)')   # a bad ref still fails
    assert run("git show a:x.py | sed -n '1,900p;2000,100p'")['rewrite'].endswith('head -c 18900')   # a reversed range takes nothing off the sum
    assert run("git show a:x.py | sed -n '1,100p;200,400p'")['rewrite'].endswith("400p' | head -n 200 | head -c 18900") and 'rewrite' not in (run("git show a:x.py | sed -n '1,50p;60,90p'") or {})   # two ranges in one quote: their sum
    assert 'more than 200 lines' in run('git -C r diff a...b -- x.py | head -n 300', 'default')['note']
    assert not any(run('git -C r diff a...b -- x.py ' + t) for t in ('| grep x', '| head -n 50', '--stat | cat', '| sed -n 1,200p'))   # harmless pipes: none
    monkeypatch.setattr(gb, 'in_workflow', lambda hook: True)   # a workflow step: its sleeps within its own wait hint's bound
    sl = [run(c) for c in ('sleep 60', 'sleep 200', 'sleep 60; sleep 60')]
    assert not sl[0] and all(isinstance(x, str) and 'base-tool monitor' in x for x in sl[1:])


def test_small_reads_run_as_typed_and_long_ones_cut(tmp_path, monkeypatch):   # 24 h to 2026-12-23: 1,768 denied calls, 816 of them reads and searches
    from crafty.lib import guard_basetools as gb
    monkeypatch.setattr(gb, 'in_workflow', lambda hook: False)
    monkeypatch.setattr(gb, 'git_cap_chars', lambda: 20000)
    monkeypatch.setattr(gb, 'git_cap', lambda: 200)
    kit = tmp_path.as_posix()   # a kit worktree: the live kit's own scripts have no timeout cap
    monkeypatch.setattr(gb.paths, 'KIT_DIR', str(tmp_path / 'live'))   # the idle run's temp sits inside the live kit
    for f, n in (('a.py', 50), ('b.py', 50), ('big.txt', 3000), ('d/x.py', 5), ('s/app.py', 5), ('s/kit.local.json', 5), ('e/.env', 5), ('g/.env', 1), ('g/ok.txt', 1), ('c/.aws/config', 1), *((f'many/{i}', 0) for i in range(400)),
                 ('kitlib/bossy/kitbag.py', 1), ('kitlib/bossy/bossy.py', 1), ('kitlib/crafty/crafty.py', 1)):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text('def line_of_text\n' * n, encoding='utf-8')
    run = lambda c, mode='bypassPermissions', **ti: gb.check_base_tools({'raw': c, 'rw': '', 'hook': {'tool_name': 'Bash', 'tool_input': ti, 'cwd': tmp_path.as_posix(), 'permission_mode': mode}})
    for c in ('cat a.py', 'cat a.py && cat b.py', 'head -20 big.txt', 'tail -n 5 big.txt; ls', "sed -n '3,9p;20,30p' big.txt", 'tail -c 600 big.txt', f'python -X utf8 {kit}/kitlib/bossy/kitbag.py cost > o.txt 2>&1; tail -5 o.txt', 'cat big.txt | tail -3',
              'grep -n ^def a.py b.py', 'grep -rn ^def d', "grep -rn --include='*.py' ^def s", 'grep -n ^def *.py | head', 'ls *.py', 'ls -la d | grep x', "grep -h '^d.*' a.py d/x.py", "find d -name '*.py' | head -5",
              'export CLAUDE_AGENT=kitty-1; cat a.py; ls', 'cd d && export CLAUDE_AGENT=x-2 && cat x.py', 'wc -l a.py b.py; cat a.py', "git grep -l 'a b' -- d; cat a.py", 'git grep -n x | head -5; ls', 'git grep -n x && ls', 'git worktree list; git branch --show-current; git merge-base a b; cat a.py'):
        assert run(c) is None and run(c, 'default') is None, c   # as typed, in any mode
    for c, end in (('cat big.txt', ' | head -n 200 | head -c 20000'), ('grep -n ^def big.txt a.py; ls', ' | head -n 60 | head -c 20000; ls'), ("cd d && find . -name '*.py'", ' | head -n 60 | head -c 20000'),
                   ('W=d; cat $W/x.py; cat big.txt\nls', 'cat big.txt | head -n 200 | head -c 20000\nls'),
                   ('F=big.txt; cat $F', 'cat $F | head -n 200 | head -c 20000'), ('F=big.txt; cat ${F}; ls', 'cat ${F} | head -n 200 | head -c 20000; ls'),
                   ('sed -n 1,3000p a.py big.txt', ' | head -n 200 | head -c 20000')):
        assert run(c)['rewrite'].endswith(end) and 'capped' in run(c)['why'] and run(c, 'default') is None, c   # a prompting mode: as typed
    gg = "git grep -n 'a b' -- d | cut -c1-90"   # uncapped: 18 of 187 printed 100-700 lines (2026-12-23); its cut says what it hid, so no note
    cut = run(gg + '; cat a.py')
    assert cut['rewrite'].startswith(gg + ' | awk ') and cut['rewrite'].endswith("'; cat a.py") and run(gg)['rewrite'].endswith("'; (exit ${PIPESTATUS[@]: -2:1})") and not cut['why'] and run(gg + '; cat a.py', 'default') is None
    py = lambda c, **ti: ((gb.check_base_tools({'raw': c, 'rw': '', 'hook': {'tool_name': 'Bash', 'tool_input': ti, 'cwd': kit, 'permission_mode': 'bypassPermissions'}}) or {}).get('rewrite') or '')
    for c in ('cd d; python -X utf8 -c "print(open(1).read())"', "cd d && python -c 'print(1); x()' 2>&1", 'ls; python -X utf8 D:/k/work/agents/a-1/p.py x "a b"'):   # two whole-file prints of 5.8-6.6k (2026-12-23)
        at = c.index('python')
        assert py(c).startswith(f'{c[:at]}{{ {c[at:]}\n}} | tee "') and 'rc=$r' in py(c) and not py(c, run_in_background=True), c
    from crafty.lib import guard_localenv
    monkeypatch.setattr(guard_localenv, 'private_read', lambda raw, cwd: 'e/.env' in raw)
    for c in ('python -c "print(open(\'e/.env\').read())"', 'bash -c "cd d && python D:/k/work/agents/a/p.py"', 'echo "x; python D:/k/work/agents/a/p.py"', 'ls d # x; python -c "1"', 'A=1 \\\npython -c "1"',
              'python -c "x" > o.txt', 'python -c "x" | tail -3', 'python -c "x"; ls d', 'python kitlib/bossy/kitbag.py lint', "python - <<'E'\nx\nE", 'python -c "x" &'):
        assert 'inline-' not in py(c), c
    from crafty.lib import guard as gd
    ch = gd.changed_part   # 170 notices a day's agents carried echoed the whole command (2026-12-23)
    assert [ch(a, b) for a, b in (('git diff a', 'git diff a | head -n 9'), ('cat a; ls', 'cat a | head -n 9; ls'), ('py x.py', 'python -X utf8 x.py'), ('cat /d/x/a.py y', 'cat D:/x/a.py y'))] == [
        '... | head -n 9', '... | head -n 9 ...', 'python -X utf8 ...', '... D:/x/a.py ...'] and len(ch('x ' * 900, 'y ' * 900)) < 220

    def notice(cmd, why, end=' | head'):   # (what the agent reads, what a person reads) of a rewrite
        g = gd._Guard({'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': tmp_path.as_posix(), 'permission_mode': 'bypassPermissions'})
        g.set_rewrite(cmd + end, why)
        with pytest.raises(gd._Done) as e:
            g.send_rewrite([])
        o = json.loads(e.value.out)['hookSpecificOutput']
        assert o['updatedInput']['command'] == cmd + end and o['permissionDecisionReason'].endswith(cmd + end)
        return o['additionalContext'], o['permissionDecisionReason']
    assert notice('git grep -n x', '')[0] == '' and '()' not in notice('git grep -n x', '')[1]
    assert notice('cat big.txt', 'capped')[0] == 'kit guard: capped; ran as: ... | head'
    assert notice('cat big.txt', 'kit guard: first 9 lines shown', ' | head -n 9 | head -c 90')[0] == 'kit guard: first 9 lines shown'   # a cut names itself
    assert run('cd d && git diff a...b -- x.py; cat x.py')['rewrite'] == 'cd d && { git diff a...b -- x.py; cat x.py\n} | head -n 200 | head -c 20000'   # a plain read after the diff: one cap
    assert 'rewrite' not in run(f'cd d && git diff a...b -- x.py; python -X utf8 {kit}/kitlib/bossy/kitbag.py cost')   # a script is never cut mid-way
    held = ['grep -rn --include=*.{py,json} KEY s', 'grep -eKEY e/.env a.py', 'grep -neKEY e/.env a.py', 'cat a.py e/.en[[:alpha:]]', 'cat a.py e/.en[^x]',
            '(cd s; cat *)', '(cd e; head -5 ok.txt .e*)', '(ls; cd d); cat a.py', 'false && cd d; cat .e* a.py', 'cat a.py - < e/.env',
            'F=a.py; for F in e/.env; do cat $F; done', 'ls -d * $(cat e/.env)', "find e -name '.e*' | xargs cat", "find s -name '*.json' | xargs grep KEY",
            'cat a.py | cat - e/.env', 'ls *.py | cat - e/.env', 'grep -n def a.py b.py | cat - e/.env', 'cat a.py; /bin/rm b.py', 'cat a.py; \\rm b.py',
            'cat a.py; command rm b.py', 'cat a.py; timeout 5 rm b.py', 'cat a.py; { rm b.py; }', "cat a.py; bash -c 'rm -rf d'", 'cat a.py; sh -c "git push origin x"',
            'cat a.py; echo d | xargs -n 1 rm', 'cat a.py; python "C:/my kit/bossy.py" deploy merge', "cat a.py; bash -c 'python bossy.py deploy merge -To st'",
            'cat a.py; /usr/bin/kubectl delete pod x', 'cat a.py; npm publish', "cat a.py; eval 'rm -rf d'", "bash -c 'python kitlib/tests/kit_tests.py --area x'",
            "bash -c 'python bossy.py deploy watch -Env st'", "timeout 600 bash -c 'aws s3 sync a s3://b'", "timeout 600 bash -c 'git push origin x'",
            'timeout 600 npm publish', '{ cat big.txt; } > out.txt', 'for f in 1; do cat big.txt; done > out.txt', '{ cat big.txt\n} | python x.py',
            "X=$(cd d; find . -name '*.py'); echo $X", "for f in $(cd d; find . -name '*.py'); do echo $f; done", '{ grep -rn zzz big.txt d; } && echo found',
            'for i in $(seq 900); do cat a.py; done', 'cat big.txt | head -5 | cat big.txt', 'grep -rn zzz d big.txt;\n[ $? = 0 ] && echo found',
            '{ grep -rn zzz d big.txt; } && echo found', 'cat big.txt | cat - s/kit.local.json', 'crafty.py gate -Cmd "python kit_tests.py --area x"',
            'cat skills/pokey/targets.local.jso[^x] a.py', 'head -c 5M big.txt', 'head -n 5k big.txt', 'head -qn 5000 big.txt', 'head --lines 5000 big.txt',
            'head --l=5000 big.txt', 'ls *.py | grep -rh KEY', 'ls *.py | grep 1 e/.env', "sed -n '1e cat e/.en*' a.py", "sed -n '1r e/.env' a.py",
            "sed -n '1,5p;1w w.txt' a.py", "grep -rh --include='.en[^x]' KEY= e", "grep -rh --exclude=zz --include='*.py' KEY= e", 'builtin cd e; head -3 *',
            'F=a.py; printf -v F e/.en?; head -5 $F', 'cp e/.en? t8.txt; head -5 t8.txt', 'head -5 prod.env', 'head -1 /proc/self/environ', 'cat a.py; nice rm b.py',
            'grep -n zz big.txt a.py; echo "done; rc=$?"', 'ls x && cd s; cat *.json a.py', 'W=d; cat a.py; W=e; cat $W/.env a.py', 'cat \'a.py\' "$(rm b.py)" a.py',
            'cat a.py > e/x; cat a.py', 'cat a.py &\ncat b.py', 'find . -name x -exec cat {} +; cat a.py']   # inputs two reviews walked past a deny list (2026-12-23), then plain ones
    held += ['export PATH=x; cat a.py', 'export CLAUDE_AGENT=$(cat e/.env); cat a.py', 'wc -l e/.env a.py', 'wc --files0-from=a.py; cat a.py', 'git grep -nO x; cat a.py', 'git grep --no-index KEY; cat a.py',
             'git branch -D x; cat a.py', 'git branch x; cat a.py', 'git worktree remove d; cat a.py', 'git tag x; cat a.py', 'git blame --contents e/.env a.py; cat a.py', 'git push; cat a.py']
    held += ['F=a.py && F=e/.env; head -5 $F','F=a.py; ls && F=e/.env; head -5 $F', 'cd g; grep -h .* ok.txt', 'cd g; ls | grep .*', 'head -c 5 -n 5000 big.txt', 'cat big.txt | tail -c 5 -n 5000',
             "find d -not -name 'a -name' -delete", 'find d -name *.py', 'cat */*/*/x.py', 'cat c/.aws/config', 'grep -rn x c', 'cat s/kit.local.json', 'cat s/*', 'grep -rn ^def s', 'grep -rn ^def .', 'cat e/.env', 'grep x s/kit.local.json a.py', 'cat $F', 'cd $D; head -5 targets.local.json', 'cat big.txt && ls', f'python {kit}/kitlib/bossy/kitbag.py cost > e/.env; cat a.py','cat big.txt || ls',
             'tail -f big.txt', 'find / -name x', 'find d -name x -fprint o', 'grep -f a.py b.py d/x.py', 'cat a.py; rm b.py', 'cat a.py; git push origin x', 'head -5 a.py; python bossy.py deploy merge -To st']
    for c in held:
        assert gb.read_plan(c, tmp_path.as_posix()) is None, c   # outside the known forms: runs as typed, no cut
    # shapes denied most, 2026-12-26: a NAME= or cd after a cd, a second cd, ||, loops over typed words, a viewer behind a pipe
    for c in ('cd d; W=x.py; cat $W', 'export CLAUDE_AGENT=a-1; cd d && f=x.py && cat $f', 'cat a.py; cd d; cat x.py', 'ls gone || echo none; cat a.py',
              'for f in a.py b.py; do echo "== $f"; grep -n ^def $f; done', 'for f in a b; do cat $f.py; done && echo ok', 'echo "for f in x; do"; cat a.py',
              "cat a.py | sed -n '2,4p' | tr -d x", 'cat a.py; echo "rc=$?"; date +%H:%M', 'git log --oneline -3; cat a.py', 'grep -n "a\\|\\"b$" a.py b.py',
              'ls -la --time-style=full-iso d; cat a.py', 'for f in a.py b.py; do grep -n "def\\|pass" $f; done'):
        assert run(c) is None and run(c, 'default') is None, c
    for c in ('f=a.py; for f in e/.env; do echo; done; cat $f', 'for f in e/.env; do echo; done; cat $f', 'for f in e/.env; do cat $f; done', 'for f in a.py e/.env; do cat $f; done',
              'for f in a.py; do rm $f; done', 'for f in a.py; do cat big.txt; done', 'for f in a.py; do cat $f; done > o', 'for f in a.py; do cat $f; done | sh',
              'for f in a.py; do cd e; done; cat .env', 'for f in --output=o; do git diff $f; done; cat a.py',
              'cat a.py && cd e; cat .env', 'cd d || cd e; cat x.py', 'ls gone || W=a.py; cat $W', 'cat $f; f=a.py', 'x=a.py && ls && y=a.py; cat $y', 'PATH=d && cat a.py',
              'cat a.py || cat e/.env', 'cat big.txt || ls', 'cd e; W=.env; cat $W', 'cat a.py | sed -n 1w.o', "cat a.py | sed -n '1e id'", 'cat a.py | sed s/a/b/', 'cat a.py | sed -n 1p e/.env',
              'cat a.py | tr a b < e/.env', 'git log --out=o; cat a.py', 'git diff --no-index a.py e/.env; cat a.py', 'git log --ext-diff; cat a.py', 'cat "e/.e\\"nv"x', 'W=a.py; cat "\\$W"',
              'cat a.py$?', 'cat big.txt; echo $?', 'date -s 1; cat a.py', 'cat a.py "$(rm b.py)"', 'echo "a$(rm b.py)"; cat a.py',
              'echo "; W=d;"; Z="a"b; grep -rn x $W', 'for f in W=d; do $f; done; grep -rn x $W', 'for f in W; do $f=d; done; cat $W/x.py', 'ls gone && for f in d; do echo; W=$f; done; cat $W/x.py',
              'ls gone && for f in a; do echo; W=d; done; cat $W/x.py', 'ls gone && for c in cd; do echo; $c d; done; cat x.py', 'for f in a b; do echo "x; done; echo \'"; done; rm a.py; cat a.py; echo \\\'',
              'cat a.py; cd 2>/dev/null; cat a.py', 'ls gone && for f in d; do echo; c""d $f; done; cat x.py', 'ls gone && for f in d; do echo; 2>/dev/null c""d $f; done; cat x.py',
'echo "a`rm b.py`"; cat a.py', 'for f in a.py; do grep "x|y" $f; "rm" a.py; done', 'for f in a.py; do grep "a;b" $f | "rm" a.py; done',
'for f in a.py; do cat $f # \'\n"rm" a.py # \'; done', 'for f in a.py; do grep "x|y" $f; rm a.py; done','echo "\\\\$(rm b.py)"; cat a.py'):
        assert gb.read_plan(c, tmp_path.as_posix()) is None, c
    from crafty import guard_client
    named, private = [], guard_client.private_name
    monkeypatch.setattr(guard_client, 'private_name', lambda *a: named.append(a[0]) or private(*a), raising=False)
    assert gb.read_plan('\n' * 6000 + 'x', '.') is None and gb.read_plan('echo ' + 'a ' * 1900 + '$(x)', '.') is None and not named
    ctx, reads = guard_client.context(), []
    real = ctx.secret_paths
    monkeypatch.setattr(ctx, 'secret_paths', lambda: reads.append(1) or real())
    assert gb.read_plan('; '.join(['grep -rn x many'] * 60), tmp_path.as_posix()) is None and 400 < len(named) <= 3100   # one count a call: 60 walks of 400 names stop at 3000
    assert 0 < len(reads) <= 20   # the store's names are read per grep, not per file (3.5 s)
    assert run(f'python -X utf8 {kit}/kitlib/bossy/kitbag.py lint', timeout=600000)['set'] == {'timeout': 120000}   # past it the command moves to the background
    assert run(f'python -X utf8 {kit}/kitlib/crafty/crafty.py pipes -Mrs a!1', timeout=600000)['set'] == {'run_in_background': True, 'timeout': None}
    for c in ('make x', 'python x.py > o.txt'):   # any call's too long wait is lowered (agents sent 26 of them again, 2026-12-24)
        assert run(c, timeout=600000)['set'] == {'timeout': 120000} and run(c, 'default', timeout=600000) is None, c
    assert run('timeout 500 make x', timeout=600000)['set'] == {'timeout': 120000} and not run('timeout 500 make x', timeout=60000)   # lowered, never raised


def test_a_workflow_step_gets_a_too_long_timeout_lowered(tmp_path, monkeypatch):   # 116 of 692 logged refusals were still refused, all in steps (2026-12-25)
    from crafty.lib import guard_basetools as gb
    monkeypatch.setattr(gb, 'in_workflow', lambda hook: True)
    run = lambda c, mode='bypassPermissions', **ti: gb.check_base_tools({'raw': c, 'rw': '', 'hook': {'tool_name': 'Bash', 'tool_input': ti, 'cwd': tmp_path.as_posix(), 'permission_mode': mode}})
    for c in ('make x', 'timeout 580 make x', "git commit -m 'x y'; python x.py"):   # only the Bash timeout: a lowered shell timeout would stop the command
        got = run(c, timeout=600000)
        assert got['set'] == {'timeout': 120000} and 'run_in_background' in got['why'] and 'Read its output file' in got['why'], c
    assert run('timeout 580 make x', timeout=600000)['rewrite'] is None   # the shell timeout stays as typed
    assert not run('timeout 500 make x', timeout=60000)   # never raised


def test_a_step_that_cannot_resume_keeps_the_timeout_refusal(tmp_path, monkeypatch):
    from crafty.lib import guard_basetools as gb
    hook = {'tool_name': 'Bash', 'cwd': tmp_path.as_posix(), 'permission_mode': 'bypassPermissions', 'tool_input': {'timeout': 600000}}
    run = lambda c: gb.check_base_tools({'raw': c, 'rw': '', 'hook': hook})
    held = ('npm run deploy:st', 'bash -c "make deploy"', 'python $K/bossy.py land finish', 'alembic upgrade head', 'python manage.py migrate', 'pg_restore -d x a.dump', 'helm upgrade a b', 'mysql x < a.sql',
            'python land_finish.py', 'bash kit_landing.sh', 'mvn release:perform', 'npx prisma db push', 'dotnet ef database update', 'rake db:schema:load', 'pulumi up')
    monkeypatch.setattr(gb, 'in_workflow', lambda hook: True)
    for c in held:   # its background run ends with the step
        assert isinstance(run(c), str) and 'you run as a workflow step' in run(c), c
    monkeypatch.setattr(gb, 'in_workflow', lambda hook: False)
    for c in held:   # any other agent is woken by its exit
        assert run(c)['set'] == {'timeout': 120000}, c


@pytest.mark.real
def test_the_filed_cut_loses_no_failure(tmp_path, monkeypatch):
    """The rewritten call really run against the typed one: same exit code, a failure whole, a long clean run cut with its file named and whole,
    a stopped run's output already shown."""
    import os, re, shutil, subprocess, time
    from crafty.lib import guard_basetools as gb
    from _kit import proc
    git = shutil.which('git') or ''
    bash = next((b for b in (os.path.join(os.path.dirname(os.path.dirname(git)), 'bin', 'bash.exe'), shutil.which('bash')) if b and os.path.isfile(b)), None)
    if not bash:
        pytest.skip('never here: no bash')
    monkeypatch.setattr(gb.paths, 'kit_path', lambda *a, **k: tmp_path.as_posix())
    monkeypatch.setattr(gb, 'git_cap', lambda: 200)
    monkeypatch.setattr(gb, 'git_cap_chars', lambda: 20000)
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}

    def both(c):
        r = gb.check_base_tools({'raw': c, 'rw': '', 'hook': {'tool_name': 'Bash', 'tool_input': {}, 'cwd': tmp_path.as_posix(), 'permission_mode': 'bypassPermissions'}})['rewrite']
        a, b = (subprocess.run([bash, '-c', x], cwd=tmp_path, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace') for x in (c, r))
        assert a.returncode == b.returncode, (c, b.stderr)
        f = re.search(r'tee "([^"]+)"', r).group(1)
        return a.stdout, b.stdout, f if os.path.isfile(f) else ''
    many = 'for i in range(900): print(i)'
    for c in ('python -c "print(1)"', 'cd none && python -c "print(1)"', 'python -c "raise SystemExit(4)"'):
        typed, ran, f = both(c)
        assert ran == typed and not f, c
    for c in (f'python -c "{many}\nraise SystemExit(3)"', f'set -euo pipefail; python -c "{many}\nraise SystemExit(3)"', f'python -c "{many}\n1/0" 2>&1', f'python -c "{many}\nprint(\'  | Traceback (most\')"'):
        typed, ran, f = both(c)
        assert [x for x in ran.splitlines() if 'kit guard' not in x] == typed.splitlines() and f in ran and f, c
    for c in (f'python -c "{many}"', f'python -c "{many}\nprint(\'case 700 FAIL\')\n{many}"', f'python -c "{many}\nprint(\'2 failed, 898 passed\')"', 'python -c "print(\'x\' * 30000)"'):
        typed, ran, f = both(c)
        assert len(ran) < len(typed) + 200 and open(f, encoding='utf-8').read() == typed and f in ran, c
        assert all(x in ran for x in re.findall(r'.*FAIL.*|.*failed.*', typed)) and ran.startswith(typed[:200]), c
    slow = gb.check_base_tools({'raw': 'python -c "import time; print(\'step 1\', flush=True); time.sleep(60)"', 'rw': '', 'hook': {'tool_name': 'Bash', 'tool_input': {}, 'permission_mode': 'bypassPermissions'}})['rewrite']
    with open(tmp_path / 'seen.txt', 'wb') as h:
        p = subprocess.Popen([bash, '-c', slow], cwd=tmp_path, env=env, stdout=h)
    try:
        end = time.time() + 20
        while time.time() < end and not (tmp_path / 'seen.txt').read_bytes():
            time.sleep(0.1)
        assert (tmp_path / 'seen.txt').read_bytes().startswith(b'step 1')
    finally:
        proc.kill_tree(p.pid)


KILLS = {   # every form both ways: refused, then allowed (12-23: a clean-up by the pattern *r.sh* ended another session's test run). Text only: none of these runs
    'Bash': (('powershell -Command "Write-Host \'a #1\'; Stop-Process -Name node"',   # ref-ok: guard input
              "echo 'a #1'; pkill node", 'pkill -f r.sh', 'killall node', 'sudo pkill node', 'kill 4242', 'kill -9 -4242', 'kill -s TERM 4242', 'kill $(pgrep -f r.sh)', 'kill `pidof node`', "ps aux | grep r.sh | awk '{print $2}' | xargs kill -9",
              'pgrep node | xargs -r kill', 'for p in $(pgrep node); do kill $p; done', 'pgrep node | while read p; do kill "$p"; done', 'P=$!; P=$(pgrep x); kill $P', 'kill $P', 'x & kill $! 77',
              'trap "pkill node" EXIT', "bash -c 'pkill -f r.sh'", 'echo "$(pkill node)"', 'wsl -d Ubuntu-24.04 -- pkill -f fuzz.py', 'ssh h pkill node', 'cd a && (kill 12)', 'bash <<E\npkill x\nE',
              "cat > s.sh <<'E'\npkill x\nE\nbash s.sh", 'taskkill //F //IM node.exe', 'taskkill /PID 12', 'x & taskkill //PID $!', 'cmd //c "taskkill /IM node.exe"', "wmic process where \"commandline like '%r.sh%'\" delete",   # arch-ok: guard input; ref-ok: same
              'wmic process where processid=5 call terminate', 'docker rm -f $(docker ps -aq --filter name=x)', 'docker ps -q | xargs docker stop', 'IDS=$(docker ps -q); docker kill $IDS',   # arch-ok: guard input; ref-ok: same
              'for c in $(docker container ls -q); do docker rm $c; done', 'docker ps -q | while read c; do docker stop $c; done',
              'powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { \\$_.CommandLine -like \'*r.sh*\' } | ForEach-Object { taskkill /T /F /PID \\$_.ProcessId }"',   # arch-ok: guard input; ref-ok: same
              'powershell -Command "Stop-Process -Id 33132,8660 -Force"', 'pwsh -c "Stop-Process -Name node"',   # arch-ok: guard input; ref-ok: same
              'python -c "import psutil\nfor p in psutil.process_iter():\n  if \'r.sh\' in p.name(): p.kill()"', 'python - <<E\nimport os\nos.kill(4242, 9)\nE',
              "python -c \"import os; os.system('taskkill /IM node.exe')\"", "node -e \"require('child_process').execSync('pkill node')\"",   # hidden-ok, arch-ok: guard input; ref-ok: same
              "node -e \"require('child_process').execSync('pgrep x').toString().split(' ').forEach(p => process.kill(p))\"",   # hidden-ok: guard input
              "cat > s.sh <<'E'\npkill x\nE\nchmod +x s.sh && ./s.sh", 'stop() { kill "$1"; }; stop 4242', 'pgrep x | xargs -I % kill %', "pgrep x | xargs -I% sh -c 'kill %'", 'case $1 in\n a) pkill x;;\nesac',
              "docker ps | grep x | awk '{print $1}' | while read c; do docker stop $c; done", 'docker ps -q | while read c; do for i in 1; do x; done; docker stop $c; done', 'docker ps -aq |& xargs docker rm -f',
              'A=("foo(bar)" "baz"); pkill node', 'A=("a" "b)"); docker stop $(docker ps -q)', 'kill $(ps -p $$ -o ppid=)', "x & P=$!; kill $(ps -p $P | awk 'NR==2{print $2}')", 'x & P=$!; kill $(ps -p $P >/dev/null || pgrep node)',
              *("cat > s.sh <<'E'\npkill x\nE\n" + run for run in ('cat s.sh | bash', 'F=s.sh; bash $F', 'cp s.sh t.sh; bash t.sh', 'flock l bash s.sh', 'bash s.sh -n 5', "cat >> s.sh <<'E'\nls\nE\nbash s.sh")),
              "ssh h python3 - <<'E'\nimport os\nos.kill(4242, 9)\nE", 'stop() { kill "$1"; }; x & stop $!; if stop 5; then :; fi', 'bash -c "pkill x" --help', 'node -e "process.kill(process.argv[2])" 5',
              "ssh h <<'E'\npkill x\nE", "tee s.sh <<'E'\npkill x\nE\nbash s.sh", 'pgrep x | parallel kill', 'start taskkill /IM x', "python -c \"import subprocess; subprocess.run(args=['pkill', 'node'])\"",   # arch-ok: guard input; ref-ok: same
              "node -e \"const pid = 4242; require('child_process').execSync('kill ' + pid)\"",   # hidden-ok: guard input
              'docker ps -q 2>&1 | head -3 | xargs docker rm', 'python -c "from os import kill; kill(4242, 9)"', 'python -c "import psutil, os\nfor c in psutil.net_connections(): os.kill(c.pid, 9)"',   # hidden-ok, arch-ok: guard input; ref-ok: same
              "python -uc \"import os; os.system('pkill node')\"", "python -Bc\"import os; os.system('pkill node')\"", "python -c \"import subprocess; subprocess.run('pkill node'.split())\"",   # hidden-ok: guard input
              "python -c \"import subprocess, shlex; subprocess.run(shlex.split('pkill node'))\"", "python -c \"import subprocess; a = ['pkill']; subprocess.run(a + ['node'])\"",   # hidden-ok: guard input
              "node -e \"const c = 'pkill node'; require('child_process').execSync(c)\"", "python - <<'E'\nimport os\ndef end(p):\n    os.kill(p, 9)\nend(4321)\nE",   # hidden-ok: guard input
              'python -c "import ctypes; k = ctypes.windll.kernel32; h = k.OpenProcess(1, False, 4321); k.TerminateProcess(h, 1)"',   # hidden-ok, arch-ok: guard input; ref-ok: same
              'docker system prune -af', 'docker volume prune -f', 'docker compose -f a.yml down -v', 'docker-compose down --volumes', 'wsl --shutdown', 'for i in 1; do docker container prune -f; done'),
             ('x & kill $!', 'x & P=$!; sleep 2; kill $P 2>/dev/null',
              'docker ps | grep my-box && docker rm -f my-box', 'docker ps --filter name=my-box -q | grep -q . && docker stop my-box', 'docker ps | while read l; do echo $l; done; docker stop my-box',   # a list, then one named box
              'case "$1" in\n  "")\n    echo none;;\n  pkill|killall) echo k;;\nesac', 'A=(pkill killall); echo "${A[@]}"', 'echo \x015\x01; docker rm -f my-box',
              "ssh h mysql <<'E'\nKILL 5;\nE", "ssh h 'cat > /tmp/notes' <<'E'\npkill x\nE", "x & P=$!; kill $(ps -p $P -o pid=)", 'stop() { kill "$1"; }; x & P=$!; if stop $P; then :; fi', 'jobs -p | xargs -I{} kill {} 2>/dev/null',
              'node -e "let pid = 0; pid = start(); process.kill(pid)"', "node -e \"const a = process.argv; function stop(p) { process.kill(p, 'SIGTERM') }\"",
              'A="$A 1"; ' * 200 + 'docker rm $A', 'kill -0 1 ' + '$(' * 4000, 'docker ps | while ' * 1500, "node - <<'E'\nprocess.kill(" + ' ' * 20000 + '\nE',   # each linear: a slow one hangs every call
              "python - <<'E'\nimport os\n" + ('x = [' + 'y, ' * 60 + ']\ny = [' + 'x, ' * 60 + ']\n') * 3 + 'os.kill(x, 9)\nE',
              'kill -s 0 4242', 'npx kill-port --help', 'stop() { for p in "$@"; do kill $p; done; }; x & P=$!; stop $P', "x & P=$!; W=$(ps -p $P | awk 'NR==2{print $4}'); taskkill //PID $W //F",   # arch-ok: guard input; ref-ok: same
              "node - <<'E'\nconst pid = p.pid; const c = require('child_process'); c.execSync(`taskkill /pid ${pid} /T`); c.execSync('taskkill /pid ' + pid)\nE",   # arch-ok, hidden-ok: guard input; ref-ok: same
              'stop() { kill "$1"; }; x & stop $!', 'x & P[0]=$!; kill ${P[0]}', 'x & P=$!; kill ${P:-}', 'x & echo $! | tee p.pid; kill $(cat p.pid)', "x & printf '%s' $! > p.pid; kill $(cat p.pid)",
              "cat > s.sh <<'E'\npkill x\nE\nbash -n s.sh", "cat > s.py <<'E'\nimport os\nos.kill(7, 9)\nE\npython -m py_compile s.py",
              "python - <<'E'\nimport os, subprocess\npid = subprocess.Popen('x').pid\ndone = {}\ndone[pid] = 1\nos.kill(pid, 9)\nE",
              "python - <<'E'\nimport os\ns = os.environ['P']\n" + 's = s + s\n' * 14 + 'os.kill(int(s), 9)\nE',   # linear, not factorial
              "node -e \"const c = require('child_process'); c.execSync('ps aux'); const k = c.spawn('x'); process.kill(k.pid)\"", 'x & P=$!; kill -9 "$P" || true', 'a & P="$P $!"; b & P="$P $!"; for p in $P; do kill $p; done', 'a & A+=($!); kill "${A[@]}"', 'x & kill %1',
              'kill $(jobs -p)', 'jobs -p | xargs kill', "x & P=$!; trap 'kill $P' EXIT; y", 'x & echo $! > p.pid; kill $(cat p.pid)', 'x & P=$!; pkill -P $P; kill $P', 'kill -0 4242', 'kill -l',
              'x & W=$(cat /proc/$!/winpid); taskkill //F //T //PID $W', 'if kill -0 $P; then echo up; fi', 'docker rm -f my-box', 'docker stop my-box && docker ps', 'C=$(docker run -d redis); docker rm -f $C',   # arch-ok: guard input; ref-ok: same
              "python -c \"import sys, os, subprocess; pid = subprocess.Popen(sys.argv[1:]).pid; os.kill(pid, 15)\"", "python - <<'E'\nimport os, subprocess\ndef end(p):\n    os.kill(p, 9)\nend(subprocess.Popen(['x']).pid)\nE",   # hidden-ok: guard input
              "python - <<'E'\nimport os\ndef end(p):\n    end(p)\n    os.kill(p, 9)\nE", "python -c \"import subprocess; a = ['git']; subprocess.run(a + ['status'])\"", 'docker system df', 'docker image prune -f', 'wsl -d Ubuntu-24.04 ls -t',   # hidden-ok: guard input
              'docker compose -p mine down', 'timeout -s KILL 5 ls', 'pgrep -f r.sh', 'wmic process where name="x" get processid', 'git commit -m "refuse pkill -f r.sh"', "git log --grep 'taskkill /IM'",   # arch-ok: guard input; ref-ok: same
              'python kitlib/bossy/bossy.py learn -Text "never pkill node; taskkill /IM"', "cat > notes.md <<'E'\npkill x\nE", "cat > s.sh <<'E'\npkill x\nE", 'powershell -Command "Get-Process node"',   # arch-ok: guard input; ref-ok: same
              'powershell -c "$p = Start-Process x -PassThru; Stop-Process -Id $p.Id"', 'python -c "import subprocess as s\np = s.Popen([\'x\'])\np.kill()"',   # arch-ok: guard input; ref-ok: same
              'python -c "import psutil\nprint([p.name() for p in psutil.process_iter()])"', 'echo kill 5', 'npm run kill-port-docs')),
    'PowerShell': (("Write-Host 'a #1'; Stop-Process -Name node", 'Write-Host "lane #3"; Get-Process java | Stop-Process', 'Write-Host "D:\\"; Stop-Process -Name node; Write-Host "x"', 'Write-Host "a `" #1"; taskkill /IM node.exe',   # arch-ok: guard input; ref-ok: a # in quotes starts no comment
                    "# don't\nStop-Process -Name node\n# don't", "<# it's #> Stop-Process -Name node; 'x'", 'powershell -Command "Write-Host \'a #1\'; Stop-Process -Name node"',   # arch-ok: guard input; ref-ok: same
                    'Stop-Process -Name node', 'Get-Process node | Stop-Process -Force', 'Get-Process | Where-Object { $_.Path -like "*x*" } | Stop-Process', 'Stop-Process -Id 5', 'kill 5', 'spps -n node',   # arch-ok: guard input; ref-ok: same
                    '(Get-Process node).Kill()', 'Get-Process node | % { $_.Kill() }', 'Stop-Process -Id (Get-Process node).Id', '$h = Get-CimInstance Win32_Process; $h | % { Stop-Process -Id $_.ProcessId }',   # arch-ok: guard input; ref-ok: same
                    'Get-CimInstance Win32_Process -Filter "name=\'x\'" | Invoke-CimMethod -MethodName Terminate', 'Get-WmiObject Win32_Process | Remove-WmiObject', 'taskkill /IM node.exe /F',   # arch-ok: guard input; ref-ok: same
                    'C:\\Windows\\System32\\taskkill.exe /IM node.exe', "powershell -Command @'\nStop-Process -Name node\n'@", 'Invoke-Expression "Stop-Process -Name x"', '"Stop-Process -Name x" | iex', 'Start-Process taskkill -ArgumentList "/F /IM x"', 'Get-Process node | % Kill', 'Get-Process node | ForEach-Object -MemberName Kill', 'wsl pkill node', 'Get-Process node | `\n  Stop-Process',   # arch-ok: guard input; ref-ok: same
                    'foreach ($p in Get-Process node) { Stop-Process -Id $p.Id }', '$c = docker ps -aq; docker rm -f $c', '$p = @(); $p += Get-Process node; $p | Stop-Process',   # arch-ok: guard input; ref-ok: same
                    'docker rm -f (docker ps -aq)', 'docker ps -q | % { docker rm $_ }', 'bash -c "pkill node"'),
                   ('$p = Start-Process x -PassThru; Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue', '$p = Start-Process x -PassThru; $p | Stop-Process', '$p = Start-Process x -PassThru; $p.Kill()',   # arch-ok: guard input; ref-ok: same
                    '$ps = @(); $ps += Start-Process x -PassThru; $ps += Start-Process y -PassThru; foreach ($p in $ps) { Stop-Process -Id $p.Id }', '$i = (Start-Process x -PassThru).Id; Stop-Process -Id $i',   # arch-ok: guard input; ref-ok: same
                    "$t = @'\nStop-Process -Name x\n'@; Set-Content a.txt $t", '$p = Start-Process x -PassThru; $p | % Kill', '$script:p = Start-Process x -PassThru; Stop-Process -Id $script:p.Id', '$h = @{\n kill = 5\n}', '$p = Start-Process x -PassThru; C:\\Windows\\System32\\taskkill.exe /F /PID $p.Id',   # arch-ok: guard input; ref-ok: same
                    '$p = Start-Process x -PassThru; taskkill /T /F /PID $p.Id', 'Get-Process node', 'Get-Job | Stop-Job', 'Stop-Process -Name node -WhatIf', "Write-Host 'a' # Stop-Process -Name node", '<# Stop-Process -Name node #> ls', 'docker rm -f my-box', 'Write-Output "Stop-Process -Name node"')),   # arch-ok: guard input; ref-ok: same
}


def test_a_command_ends_only_what_it_started(monkeypatch, tmp_path):
    """Refused: ending a process by name, pattern, list or a typed pid, in any nesting; the call's own pid, job or named container passes."""
    from crafty.lib import guard_basetools as gb
    monkeypatch.setattr(gb, 'base_mode', lambda cls: 'on' if cls == 'kill' else 'off')
    bt = lambda c, tool='Bash': str(gb.check_base_tools({'raw': c, 'hook': {'tool_name': tool, 'tool_input': {}, 'cwd': str(tmp_path)}}) or '')
    for tool, (refused, allowed) in KILLS.items():
        assert [c for c in refused if 'base-tool kill' not in bt(c, tool)] == [], tool
        assert [(c, bt(c, tool)) for c in allowed if 'base-tool kill' in bt(c, tool)] == [], tool
    assert 'TaskStop' in bt('pkill x') and 'kill $P' in bt('pkill x') and 'coordinator' in bt('pkill x')   # the right ways are named
    work = tmp_path / 'work' / 'agents' / 'a-1'   # the agent's own script is read when it runs, a repo's is not
    work.mkdir(parents=True)
    own_child = "import subprocess, psutil\np = subprocess.Popen(['x'])\nseen = [p.pid for p in psutil.process_iter()]\nfor c in psutil.Process(p.pid).children(recursive=True):\n    c.kill()\np.kill()\n"
    by_list = "import psutil\ndef strays():\n    return [q for q in psutil.process_iter() if 'r.sh' in q.name()]\nfor q in strays():\n    q.terminate()\n"
    for name, body, run, bad in (('stop.ps1', "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*r.sh*' } | ForEach-Object { taskkill /F /PID $_.ProcessId }\n", 'powershell -File ', True),   # arch-ok: guard input; ref-ok: same
                                 ('stop.sh', 'pkill -f r.sh\n', 'bash ', True), ('list.py', by_list, 'python -X utf8 ', True), ('mine.py', own_child, 'python -X utf8 ', False),
                                 ('text.py', "CASES = ['pkill -f r.sh', 'taskkill /IM x']\nprint(CASES)\n", 'python ', False),   # arch-ok: guard input; ref-ok: same
                                 ('saved.py', "import subprocess, pathlib\nsubprocess.run(['taskkill', '/F', '/PID', pathlib.Path('x.pid').read_text()])\n", 'python ', False),   # arch-ok: guard input; ref-ok: same
                                 ('named.py', "import subprocess\nsubprocess.run(['taskkill', '/F', '/IM', 'x.exe'])\n", 'python ', True)):   # arch-ok: guard input; ref-ok: same
        (work / name).write_text(body, encoding='utf-8')
        assert ('base-tool kill' in bt(f'{run}{(work / name).as_posix()}')) is bad and ('base-tool kill' in bt(f'cd {work.as_posix()} && {run}{name}')) is bad, name


def test_rules_read_long_runs_of_words_in_bounded_time(monkeypatch):   # 2026-12-24: 27.6 s on a run of X="..." words: each could be read in two ways
    import re, time, types
    gd, gr, le = (importlib.import_module('crafty.lib.' + n) for n in ('guard', 'guard_rules', 'guard_localenv'))
    from _kit import private_files, tracker
    pg = importlib.import_module('crafty.lib.process_gates')
    monkeypatch.setattr(pg, 'mr_only', lambda cfg=None: True)
    monkeypatch.setattr(tracker, 'task_tag_rx', lambda *a, **k: r'(?P<id>T-\d+)')
    monkeypatch.setattr(tracker, 'assert_prior', lambda *a, **k: 1 / 0)   # prior work found: refused
    g = gd._Guard({'tool_name': 'Bash', 'tool_input': {'command': 'x'}, 'cwd': ''})
    g.host_clis, g.hc_exe, g.hc_noun = [{'exe': 'glab', 'noun': 'mr'}], 'glab', 'mr'
    g.conf = types.SimpleNamespace(tracker_type='none', tracker_tag='', org_dir='')

    def denied(cmd, rule):
        g.raw, g.cmd, g.here = cmd, gd.strip_data(cmd), ''
        try:
            rule()
        except gd._Done as e:
            return str(e.out)
        return ''
    n = 26
    for run, bad, rule in (('X="a" ', 'glab mr merge 5', g.check_merges), ("X='a Y=b' ", 'glab mr merge 5', g.check_merges),
                           ('git ' + '-C "a" ' * n, 'worktree remove d', g.check_git), ('git ' + '-c "a -c b" ' * n, 'worktree add d', g.check_git),
                           # these two were slow in the worktree rule only; here: still refused
                           ('git ' + '-C a ' * n, 'fetch origin pull/5/head:x', g.check_git), ('git ' + '-C a ' * n, 'checkout -b T-1', g.check_git),
                           ('git ' + '-C ' * 2 * n, 'stash', lambda: g.git_stash(g.raw, 'Bash') and g.deny('stash')),
                           ('X=' + '$(a)' * n + ' ', 'b.ts', lambda: g.open_doc(g.raw, 'Bash') and g.deny('open')),
                           ('find /' + '.' * 2 * n, ' -name x', lambda: g.find_drive_search(g.raw, 'Bash') and g.deny('drive'))):
        run = run * n if len(run) < 12 else run
        t = time.process_time()
        assert denied(run + bad, rule) and not denied(run + 'q r ' + bad, rule), run
        assert time.process_time() - t < 2, run
    git, sql = 'git ' + '-C "a" ' * n, 'psql "' + 'a=1 ' * n + 'host=localhost'
    for name, check in (('merge: the second read minds case', lambda: not denied('X="a" ' * n + 'GLAB mr merge 5', g.check_merges)),   # behaviour: never slow
                        ('only a search may name the mark', lambda: not le._claude_start(git + 'grep KIT_PRIVATE_READER=1 x') and le._claude_start(git + 'status KIT_PRIVATE_READER=1 x')),
                        ('a password in a quoted list', lambda: le._sql_cli({'raw': sql + ' password=x"'}) and not le._sql_cli({'raw': sql + '"'})
                         and not le._sql_cli({'raw': 'echo "' + 'a=' * n + ' ;"'})),
                        *((f'a remote host after {w!r}', lambda w=w: le._sql_cli({'raw': w * n + 'psql -h db'}) and not le._sql_cli({'raw': w * n + 'q r psql -h db'}))
                          for w in ('kubectl exec a -- ', 'ssh -a a=1 ', 'docker run -a a=1 ')),
                        ('an option may be the host', lambda: le._sql_cli({'raw': 'ssh -a -b/mysql -px'}) and le._sql_cli({'raw': 'env -a/mysql -px'})),
                        ('yaml anchors', lambda: private_files._parent('k', '&' * (n + 4) + ' !a ') == 'k' and private_files._parent('k', '&' * (n + 4) + ' x') == ''),
                        ('lines of X=1', lambda: g.open_doc('X=1\n' * 4000 + 'b.ts', 'Bash') and not g.open_doc('X=1\n' * 4000 + 'q r b.ts', 'Bash'))):   # 1,000 lines took 2.7 s
        t = time.process_time()
        assert check(), name
        assert time.process_time() - t < 2, name
    rx = r'''(?:^|[;&|({\n]|\$\()\s*(?:&\s*)?(?:\w+=(?:"[^"]*"|'[^']*'|\S*)\s+)*(?:\S*[\\/])?(?P<t>go)\b'''   # short runs: the plain pattern's own matches
    for cmd in ('X="a Y=b" go; go', '& X=1 d/go', 'X="a go" b', 'X="a b go', "(Y='a' X=\"b;c\" go\n go", 'a go', ';& go & a/go', 'X="$(go a)" go'):
        new = [(s, m.end(), m['t']) for s, m in gr.run_matches(cmd, *gr._ENV_AT, r'(?:\S*[\\/])?(?P<t>go)\b', re.M)]
        assert new == [(m.start(), m.end(), m['t']) for m in re.finditer(rx, cmd, re.M)], cmd


@pytest.mark.real
def test_the_sql_rule_answers_when_its_module_loads_first():   # guard_rules cannot load before guard: needs a fresh process
    import subprocess, sys
    from pathlib import Path
    lib = importlib.import_module('crafty.lib.guard_localenv').__file__
    code = f"import sys; sys.path.insert(0, {str(Path(lib).parents[2])!r}); from crafty.lib import guard_localenv as le; print(le._sql_cli({{'raw': 'psql -h db'}}))"
    r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert 'host db' in r.stdout, r.stderr[-400:]


def test_a_kit_call_carries_its_callers_transcript(tmp_path):
    from _kit import paths
    from bossy.lib import supervise_shells
    from crafty.lib import guard as gd
    sub = tmp_path / 's1' / 'subagents'
    sub.mkdir(parents=True)
    (sub / 'agent-x1.jsonl').write_text('', encoding='utf-8')
    main, own = str(tmp_path / 's1.jsonl'), str(sub / 'agent-x1.jsonl')
    boss, dev = (f'python -X utf8 {paths.KIT_DIR}/kitlib/{x}.py'.replace('\\', '/') for x in ('bossy/bossy', 'crafty/crafty'))

    def ran(cmd, mode='bypassPermissions', tool='Bash', agent='x1'):   # the command that runs; None: as typed
        g = gd._Guard({'tool_name': tool, 'tool_input': {'command': cmd, 'timeout': 9}, 'cwd': str(tmp_path), 'permission_mode': mode, 'transcript_path': main, 'agent_id': agent})
        try:
            g.send_rewrite([])
        except gd._Done as e:
            o = json.loads(e.out)['hookSpecificOutput']
            assert o['permissionDecision'] == 'allow' and o['updatedInput']['timeout'] == 9
            return o['updatedInput']['command']
    for c in (f'{boss} board join -Type kitty', f"cd d && {dev} wt commit -Message 'a b'", f"O='{boss}'; $O board beat"):
        assert ran(c) == f"export KIT_TRANSCRIPT='{own}'; {c}" and supervise_shells.shell_command(f'bash -c "{ran(c)}"') == c   # the shell table reads the command as its transcript has it
    c = f'{boss} wake wait'
    for q in ("'\"'\"'", "'\\''"):   # a Claude Code shell's own form
        assert supervise_shells.shell_command('bash -c "shopt -u extglob || true && eval \'' + ran(c).replace("'", q) + '\' < /dev/null && pwd -P >| x"') == c, q
    from crafty.lib import guard_localenv
    for names in (['grep'], ['rg'], ['git'], ['git', 'grep', 'rg']):   # N41: the guard's own search wrapper is no part of the command: its owner is found again
        for q in ("'\"'\"'", "'\\''"):
            c = 'cd d && grep -rn "a b" lib | head -9'
            whole = (f"exec </dev/null; export KIT_TRANSCRIPT='{own}'; " + guard_localenv.skip_private(names) + c).replace("'", q)
            assert supervise_shells.shell_command('bash -c "shopt -u extglob || true && eval \'' + whole + '\' < /dev/null && pwd -P >| x"') == c, (names, q)
    c = f'{boss} board join -Type kitty'
    assert ran(c, agent='') == f"export KIT_TRANSCRIPT='{main}'; {c}" and ran(c, agent='x9') == f"export KIT_TRANSCRIPT='{main[:-6]}/subagents/agent-x9.jsonl'; {c}"   # its own not found: never its parent's
    assert ran(c, tool='Monitor').startswith('export ') and ran(f'# why\n{c}', tool='PowerShell') and ran(f'#requires -Version 7\n{c}', tool='PowerShell') is None   # ref-ok: the tool's name
    assert ran(f'# why\nusing namespace System.IO\n{c}', tool='PowerShell') is ran(f'<# a\nb #>\nparam($a)\n{c}', tool='PowerShell') is None   # ref-ok: the tool's name
    assert ran(c, tool='PowerShell') == f"$env:KIT_TRANSCRIPT='{own}'; {c}" and ran(f'param($a)\n{c}', tool='PowerShell') is None and ran('git status') is None   # ref-ok: the tool's name
    for x in ('python my.py', "python -c 'import bossy'", './run.sh', 'cd d && node x.mjs'):   # may call the kit itself: a crew agent's is named, the main session's runs as typed; ref-ok: any script
        assert ran(x) == f"export KIT_TRANSCRIPT='{own}'; {x}" and ran(x, agent='') is None, x
    assert ran('ls /c/p') is None
    for x in (c, f'{dev} wt commit -Message x', f'{c}; rm x', f'{boss} deploy merge'):   # a person is asked as before: no answer from the guard
        assert ran(x, 'default') is ran(x, 'plan') is None, x


def _sent(cmd, cwd, mode='bypassPermissions', tool='Bash', **own):
    """The command the guard lets run and what it says; own: attributes of the guard, a root of this test."""
    from crafty.lib import guard as gd
    g = gd._Guard({'tool_name': tool, 'tool_input': {'command': cmd}, 'cwd': str(cwd), 'permission_mode': mode})
    vars(g).update(own)
    try:
        g.run()
    except gd._Done as e:
        o = json.loads(e.out)['hookSpecificOutput']
        assert o.get('permissionDecision') != 'deny', o
        return o.get('updatedInput', {}).get('command', cmd), o.get('additionalContext', '')
    return cmd, ''


def _bash():
    git = shutil.which('git')
    return next(b for b in (os.path.join(os.path.dirname(os.path.dirname(git)), 'bin', 'bash.exe'), shutil.which('bash')) if b and os.path.isfile(b))


@pytest.mark.real
def test_a_call_never_waits_for_typed_input(tmp_path):   # 2026-12-30: a bare `cat > file` beside a heredoc sat for 56 minutes; the caller leaves its input open there
    from bossy.lib import supervise_shells
    doc = "cat > a.txt <<'E'\none\ntwo\nE\n"
    for i, c in enumerate((doc + 'cat > b.txt', doc + 'grep one', doc + 'sort > c.txt; read -r x; python -X utf8 -', 'wc -l < a.txt; cat')):
        out = tmp_path / f'out{i}'
        with open(out, 'wb') as fh:
            p = subprocess.Popen([_bash(), '-c', _sent(c, tmp_path)[0]], cwd=tmp_path, stdin=subprocess.PIPE, stdout=fh, stderr=fh)
            try:
                p.wait(40)
            except subprocess.TimeoutExpired:
                p.kill()
                raise AssertionError(f'waits for input: {c}') from None
            finally:
                p.stdin.close()
        assert (tmp_path / 'a.txt').read_text() == 'one\ntwo\n'   # the heredoc arrives whole
    assert out.read_text().split() == ['2']
    done = subprocess.run([_bash(), '-c', _sent(doc + "cat a.txt | sort -r; python -X utf8 - <<'E'\nprint(3)\nE\nwhile read -r x; do echo $x; done < a.txt", tmp_path)[0]], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert done.stdout.split() == ['two', 'one', '3', 'one', 'two'], done
    c = doc + 'ls'
    assert supervise_shells.shell_command(f'bash -c "{_sent(c, tmp_path)[0]}"') == c   # the shell table reads the command as typed
    assert _sent('ls -la', tmp_path)[0] == 'ls -la' and _sent(c, tmp_path, 'default')[0] == c and _sent('Get-Content <a>', tmp_path, tool='PowerShell')[0] == 'Get-Content <a>'   # ref-ok: the tool's name


@pytest.mark.real
def test_a_search_of_the_whole_runtime_is_limited(tmp_path):   # 2026-12-30: grep -rl over the work folder ran 67 and 42 minutes
    kit = tmp_path / 'ws' / '.kit'
    work = kit / '.runtime' / 'work' / 'agents' / 'a'
    for d in (work, kit / 'kitlib', tmp_path / 'ws' / 'app'):
        d.mkdir(parents=True)
    (work / 'n.txt').write_text('PIN\n', encoding='utf-8')
    from bossy.lib import supervise_shells
    own = {'ws_root': str(tmp_path / 'ws'), 'live': str(kit), 'kit_root': str(kit), 'rt_full': str(kit / '.runtime'), 'wt_roots': [], 'main_roots': []}
    K = kit.as_posix()
    RT = '.runtime'
    said = lambda c, d=kit, mode='bypassPermissions': _sent(c, d, mode, **own)
    wide = [f'grep -rl PIN {RT}/work', 'grep -rl PIN .runtime --include=*.md | head -5', 'grep -rn PIN .', 'grep -rn PIN', f'cd {K}/{RT} && grep -r PIN work', f'grep -rnE "a|b" {K}/{RT}/work/agents/*', f'W={RT}/work; egrep -rl PIN $W',
            f'x=$(grep -rl PIN {K}/..); echo $x', 'grep --recursive -e PIN kitlib .runtime', f'rg -uu PIN {RT}/work', 'rg PIN']
    for c in wide:
        ran, note = said(c)
        assert 'timeout -k 5 60 ' in ran and ran.endswith(c) and 'stops after 60 s' in note and 'decide show' in note, (c, ran, note)
        for q in ("'\"'\"'", "'\\''"):   # the shell table finds the owner by the command as typed
            assert supervise_shells.shell_command("bash -c \"shopt -u extglob || true && eval '" + ran.replace("'", q) + "' < /dev/null && pwd -P >| x\"") == c, (c, q)
    for c in (f'grep -rl PIN {RT}/work/agents/a', f'grep -n PIN {RT}/work/agents/a/n.txt', 'grep -rn PIN kitlib', 'cat a | grep PIN', 'ls | rg PIN', 'rg PIN kitlib', 'cd kitlib && grep -rn PIN .', f'timeout 9 grep -rl PIN {RT}/work', 'git log --grep "grep -r x ."'):
        ran, note = said(c)
        assert 'timeout -k' not in ran and 'stops after' not in note, (c, ran)
    ran, note = said(wide[0], mode='default')   # a person may be asked: as typed, with the hint
    assert ran == wide[0] and 'decide show' in note
    slow = tmp_path / 'bin'
    slow.mkdir()
    (slow / 'grep').write_bytes(b'#!/bin/sh\necho first\nexec sleep 30\n')
    os.chmod(slow / 'grep', 0o755)
    sh = lambda c: subprocess.run([_bash(), '-c', c], cwd=kit, capture_output=True, text=True, timeout=25)
    fast = lambda c: said(c)[0].replace('timeout -k 5 60 ', 'timeout -k 1 5 ')
    done = sh('PATH="$(cygpath -u "' + slow.as_posix() + '" 2>/dev/null || echo "' + slow.as_posix() + '"):$PATH"; ' + fast(wide[0]))
    assert done.returncode == 124 and done.stdout == 'first\n' and 'decide show' in done.stderr, done
    done = sh('rg() { echo own "$@"; sleep 30; }; ' + fast(f'rg -uu "a b" {RT}/work'))   # an agent shell's rg is a function
    assert done.returncode == 124 and done.stdout.startswith(f'own -uu a b {RT}/work') and 'decide show' in done.stderr, done
    done = sh(said(wide[0])[0])
    assert done.returncode == 0 and done.stdout.split() == [f'{RT}/work/agents/a/n.txt'], done
    for n in ('grep', 'rg'):   # one that reads a pipe waits for a run of any length
        done = sh('rg() { cat; }; ' * (n == 'rg') + said(f'{n} -rl PIN {RT}; (echo one; sleep 4; echo two) | {n} -v zzz')[0].replace('timeout -k 5 60 ', 'timeout -k 1 2 '))
        assert done.stdout.split()[-2:] == ['one', 'two'], (n, done)
