"""crafty lib/guard_unwrap.py unwrap and guard.check_inner: a refused command stays refused inside a loop, a block, a function or a one-line shell
string, a free one stays free, and text that cannot be read for certain is refused when it holds a word of those rules.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area guard-unwrap. Exit codes: pytest's (0 pass, 1 a test failed)."""
import base64
import json

import pytest

BLOCKS = ('for f in a; do {}; done', 'for f in a b\ndo\n  {}\ndone', 'for ((i=0;i<2;i++)); do {}; done', 'while true; do {}; done', 'until {}; do :; done', 'ls | while read -r f; do {}; done',
          'if true; then {}; fi', 'if false; then :; elif {}; then :; else :; fi', 'case x in\n  (a|b) echo ")";;\n  *) {} ;;\nesac', '{{ {}; }}', '( {} )', 'f() {{ {}; }}; f', 'function f {{ {}; }}; f',
          'X=$({})', 'echo "a `{}`"', '! {}', 'time {{ {}; }}', "# it's\nfor f in a; do {} & done", 'bash <<E\n{}\nE', 'if [[ a > b ]]; then echo "it\'s"; {}; fi')
STRINGS = ('bash -c "{}"', 'sh -lc "{}"', 'timeout 60 bash -o pipefail -c "{}"', 'A=1 /usr/bin/bash -c "{}"', 'eval "{}"', 'echo "{}" | bash', 'bash <<< "{}"', 'C="{}"; bash -c "$C"', 'cmd //c "{}"', 'cmd /c "if exist a ({})"', 'pwsh -NoProfile -Command "{}"')   # ref-ok: typed launchers


@pytest.fixture
def lines():
    from crafty.lib.guard_unwrap import unwrap
    return lambda c, ps=False: unwrap(c, ps, 'D:/w')


def test_every_wrapper_hands_out_its_command(lines):
    esc = lambda c: c.replace('\\', '\\\\').replace('"', '\\"')
    for cmd in ('rm -rf D:/w/x', 'cp a D:/w/x.py', 'git push --force origin main', 'taskkill /F /IM a.exe'):
        for t in BLOCKS + STRINGS:
            assert cmd in lines(t.format(cmd))[0].split('\n'), t
            for s in STRINGS[:6]:   # two deep: a block or a string in a string
                assert cmd in lines(s.format(esc(t.format(cmd))))[0].split('\n'), (s, t)
        for t in ('foreach ($i in 1..2) {{ {} }}', 'if ($true) {{ {} }}', '& {{ {} }}', "bash -c '{}'", "iex '{}'"):   # ref-ok: the PowerShell tool's commands
            assert cmd in lines(t.format(cmd), True)[0].split('\n'), t
        assert cmd in lines('pwsh -EncodedCommand ' + base64.b64encode(cmd.encode('utf-16-le')).decode())[0].split('\n')   # ref-ok: a typed launcher
        assert cmd in lines("bash -c $'" + ''.join(f'\\x{ord(x):02x}' for x in cmd) + "'")[0].split('\n')


def test_values_folders_and_writes_reach_the_line(lines):
    for c, want in (('for f in a D:/w/x; do rm "$f"; done', 'rm "D:/w/x"'), ('f() { rm "$1"; }; f D:/w/x', 'rm "D:/w/x"'), ("bash -c 'rm $1' _ x", 'rm x'), ('date ->D:/w/x', 'date - > D:/w/x'), ('date >&x.py', 'date > x.py'),
                    ('date &>x.py', 'date > x.py'), ('for f in a; do date; done > x.py', ': > x.py'), ('(cd a; ls); rm x', 'cd "D:/w"'), ('for f in a; do cat < x | wc -l; done', 'cat < x | wc -l'), ('for c in "rm x"; do bash -c "$c"; done', 'rm x')):
        assert want in lines(c)[0].split('\n'), c
    for c in ('git status && rm x', 'python -X utf8 a.py > o.txt 2>&1', 'echo "for x; do rm y; done"', "git commit -m 'if (rm) {x}'"):   # plain: judged once
        assert lines(c) == ('', []), c


def test_a_text_out_of_sight_is_handed_back(lines):
    for c in ('X=$(printf "rm -rf x"); eval "$X"', 'base64 -d rm | bash', 'for f in a; do rm x', "bash -c 'rm \"x'"):
        assert any('rm' in x for x in lines(c)[1]), c


def test_any_input_is_read_within_the_bounds(lines):
    import time
    from crafty.lib import guard_unwrap as u
    deep = 'rm x'
    for _ in range(9):
        deep = 'bash -c "' + deep.replace('\\', '\\\\').replace('"', '\\"') + '"'
    assert lines(deep) == ('', [])   # past a bound: the answer to the typed command stands
    flat = lines('for f in ' + ' '.join(map(str, range(300))) + '; do rm $f; done')[0].split('\n')
    assert 'rm 0' in flat and len(flat) == u.ITEMS
    n = 20000
    chain = 'f0() { rm "$1$1"; }; ' + ' '.join(f'f{i}() {{ f{i - 1} "$1$1"; }};' for i in range(1, 60)) + ' f59 x'
    for c in ('(' * n, '((' * n + ' rm', '$(' * n, '${' * n, '`' * n, '{ ' * n, '[[ ' * n, 'if ' * n, '<<a ' * n, '\n' * n + 'if x', 'a() ' * n, 'eval ' * n, 'X=a$X ' * n, 'X+=a; ' * n + 'eval $X', 'rm x | ' * n + 'time y', 'if a; then b; el' * n, chain,
              'X=' + 'y' * n + '; bash -c "' + '$X' * n + '"', 'for f in ' + 'y' * n + '; do echo ' + '$f ' * n + '; done', 'for a in {1..9}; do ' * n + 'rm x' + '; done' * n, 'cmd /c "for %f in (' + 'a ' * 200 + ') do ' + 'rm %f & ' * n + '"', "bash -c '" + 'rm x; ' * n + "'"):
        for ps in (False, True):
            t = time.process_time()
            flat = lines(c, ps)[0]
            assert time.process_time() - t < 5 and len(flat) <= u.WORK, c[:40]


def test_the_rules_judge_the_inner_commands(tmp_path, monkeypatch):
    from crafty.lib import guard as g
    monkeypatch.setattr(g, 'write_log', lambda *a, **k: None)

    def run(c, tool='Bash'):
        x = g._Guard({'tool_name': tool, 'cwd': tmp_path.as_posix(), 'agent_type': 'devy', 'agent_id': 'a', 'tool_input': {'command': c}})
        x.live, x.live_ok = (tmp_path / 'live').as_posix(), False
        x.live_file = lambda p, base: 'live/' in str(g.resolve(p, base) or '').replace('\\', '/') + '/'
        try:
            x.run()
        except g._Done as d:
            o = json.loads(d.out)['hookSpecificOutput']
            return o.get('permissionDecisionReason', '') if o.get('permissionDecision') == 'deny' else ''
        return ''
    live = (tmp_path / 'live').as_posix()
    (tmp_path / '.env').write_text('K=made-up\n', encoding='utf-8')
    for cmd in (f'rm -rf {live}/a', f'cp a {live}/a.py', f'touch {live}/a.py', 'cp .env x', 'git push --force origin main', 'git commit --no-verify -m x', 'git worktree remove ../x', 'taskkill /F /IM a.exe', 'adb kill-server', 'mysql -h db.example -u a'):
        assert run(cmd), cmd
        for t in ('for f in a; do {}; done', 'if true; then {{ {}; }}; fi', 'f() {{ {}; }}; f', 'bash -c "{}"', 'bash -c \'eval "{}"\''):
            assert run(t.format(cmd)), t.format(cmd)
    for c in ('for f in a b; do cp $f out/; done', 'bash -c "npm run lint > o.txt 2>&1"', 'eval "$(ssh-agent)"', 'if [ -f a ]; then rm a; fi', 'x() { rm -rf build; }; x', 'while read -r l; do echo "$l"; done < a.txt'):
        assert not run(c), c
    assert 'rule wrapped' in run('X=$(printf "git push --force"); eval "$X"')


def test_the_second_look_at_files_ends_in_time(tmp_path, monkeypatch):
    from crafty.lib import guard, guard_localenv as gl
    (tmp_path / '.env').write_text('K=made-up\n', encoding='utf-8')
    read, cwd = 'cp .env x', tmp_path.as_posix()
    assert gl.private_inner(read, cwd)
    monkeypatch.setattr(gl, '_INNER_S', 0)
    assert gl.private_inner(read, cwd) is None and gl.private_command(read, cwd)   # out of time: only the second reading gives way
    monkeypatch.setattr(gl, '_INNER_S', 60)
    monkeypatch.setattr(gl, '_PRIV_NODES', 1)
    for i in range(3):
        (tmp_path / f'{i}.txt').write_text('', encoding='utf-8')
    assert 'too many' in gl.private_command('grep -r x .', cwd) and gl.private_inner('grep -r x .', cwd) is None
