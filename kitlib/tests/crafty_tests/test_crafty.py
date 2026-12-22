"""crafty: crafty.py wt / check / gate / guard adapter notes / pipes / checkpoint, lib helpers (_kit), settings commit.precommitStrict. Usage: python -X utf8 kitlib/tests/kit_tests.py --area crafty. Exit codes: pytest's (0 pass, 1 a test failed).
A verb crafty.py has not landed xfails through helpers.entry; a _kit contract stub through kitfn."""
import datetime, json, os, re, subprocess, sys
import os.path as osp

import pytest

from conftest import copy_kit
from helpers import entry, get_json, git, kitfn, save_git_repo, set_json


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


# ---- guard: a push to a deploy branch
def test_guard_deploy_branch(module_kit, tmp_path):
    od = tmp_path / 'ondeploy'
    git(tmp_path, 'init', '-q', '-b', 'stage/app', str(od))
    local_cfg(module_kit, {'repos': [{'name': 'app', 'target': 'main', 'deploys': [{'target': 'st', 'branch': 'stage/app'}, {'target': 'trunk', 'branch': 'main'}]}]})
    try:
        cmds = ['git push origin HEAD:stage/app', 'git -C x push -u origin HEAD:refs/heads/stage/app', f'git -C "{od}" push origin HEAD', f'git -C "{od}" push',
                'git push origin HEAD:deploy/st-202611101200', 'git push origin HEAD:main', f'git -C "{od}/push/x" status', 'git commit -m "never git push origin HEAD:stage/app"']
        got = [str('is a deploy branch' in crafty(module_kit, 'guard', '-Json', json.dumps({'tool_name': 'Bash', 'cwd': str(od), 'tool_input': {'command': c}})).out)
               for c in cmds]
    finally:
        local_cfg(module_kit, None)
    assert ' '.join(got) == 'True True True True False False False False'


# ---- guard write-place (write_place_why): nothing loose at the runtime or work root
def test_guard_runtime_root_files(module_kit):
    rt = osp.join(module_kit, '.runtime')
    os.makedirs(osp.join(rt, 'work', 'agents'), exist_ok=True)
    calls = [('Bash', {'command': f'echo x > "{rt}/a.log"'}), ('Bash', {'command': f'pytest 2>&1 | tee "{rt}/work/b.txt"'}),
             ('Write', {'file_path': osp.join(rt, 'work', 'c.md'), 'content': 'x'}),
             ('Bash', {'command': f'echo x > "{rt}/work/agents/c9/x.log"'}), ('Write', {'file_path': osp.join(rt, 'work', 'agents', 'c9', 'd.md'), 'content': 'x'}),
             ('Bash', {'command': f'mkdir -p "{rt}/work/agents"'}), ('Bash', {'command': f'mkdir "{rt}/agents"'}),
             ('Bash', {'command': f'cd "{rt}" && echo x > a.log'}), ('Bash', {'command': f'cp a.txt "{rt}/work/e.txt"'}),
             ('Bash', {'command': f'mkdir "{rt}/work/qa-seats"'}),   # agents: a work/ name at the wrong level; qa-seats: a layout name not on disk
             ('Bash', {'command': f'cd "{rt}" && x > summary'}), ('Bash', {'command': f'cd "{rt}" && x | tee -a summary'})]   # a bare redirect target
    got = [str('only kit folders live there' in crafty(module_kit, 'guard', '-Json', json.dumps({'tool_name': t, 'cwd': module_kit, 'tool_input': ti})).out) for t, ti in calls]
    assert ' '.join(got) == 'True True True False False False True True True False True True'


def test_guard_denies_agent_edit_in_main_checkout(module_kit, tmp_path):
    """A crew agent's Edit in a repo's main checkout is denied until it leases a worktree; the main session passes."""
    mc = tmp_path / 'app'
    git(tmp_path, 'init', '-q', '-b', 'main', str(mc))
    (mc / 'a.ts').write_text('x\n')
    local_cfg(module_kit, {'repos': [{'name': 'app', 'checkout': str(mc)}]})
    try:
        hk = lambda aid: {'tool_name': 'Edit', 'cwd': str(mc), 'tool_input': {'file_path': str(mc / 'a.ts'), 'old_string': 'x', 'new_string': 'y'}, **aid}
        got = [str('lease a worktree first' in crafty(module_kit, 'guard', '-Json', json.dumps(hk(a))).out) for a in ({'agent_id': 'a1'}, {})]
    finally:
        local_cfg(module_kit, None)
    assert got == ['True', 'False']


def test_guard_wt_new_of_the_kit_skips_the_pool_rule():
    """The kit repo (.claude, any slash or case) is exempt from the worktree pool rule; other repos are not."""
    from crafty.lib import guard
    assert guard._is_kit_repo('.claude', '/w/.claude') and guard._is_kit_repo('C:\\w\\.claude\\', '/w/.claude') and not guard._is_kit_repo('app', '/w/.claude')


def test_guard_reviewer_impact_no_receipt(module_kit):
    """The guard appends --no-receipt to every flow --impact a revy agent runs, never to other agents' calls."""
    c = 'python -X utf8 kitlib/bossy/kitbag.py flow --impact kitlib/a.py 2>&1 && python -X utf8 kitlib/bossy/kitbag.py flow --impact kitlib/b.py'
    hk = lambda at: json.dumps({'tool_name': 'Bash', 'cwd': module_kit, 'tool_input': {'command': c}, **at})
    got = crafty(module_kit, 'guard', '-Json', hk({'agent_type': 'revy'})).out
    assert 'flow --impact kitlib/a.py --no-receipt 2>&1' in got and 'flow --impact kitlib/b.py --no-receipt' in got
    assert '--no-receipt' not in crafty(module_kit, 'guard', '-Json', hk({'agent_type': 'kitty'})).out


# ---- wt commit / remove / sync (CLAUDE_WT_ROOT = <tmp>/git/wt)
@pytest.fixture(scope='module')
def outer(tmp_path_factory):
    r = tmp_path_factory.mktemp('git')
    (r / 'outer' / 'inner').mkdir(parents=True)
    git(r / 'outer', 'init', '-q', '-b', 'main')
    git(r / 'outer', '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'init')
    (r / 'outer' / 'stray.txt').write_text('x\n')
    (r / 'outer' / 'inner' / 'a.txt').write_text('y\n')
    return r


def wt(module_kit, r, *a, **kw):
    return crafty(module_kit, 'wt', *a, env={'CLAUDE_WT_ROOT': str(r / 'wt')}, **kw)


def test_wt_commit_subfolder(module_kit, outer):
    p = wt(module_kit, outer, 'commit', '-Dir', outer / 'outer' / 'inner', '-Message', 'm')
    assert p.returncode != 0 and 'not the top of a git worktree' in re.sub(r'\s+', ' ', p.out)
    assert not git(outer / 'outer', 'diff', '--cached', '--name-only').stdout.strip()


def test_wt_commit_message_file(module_kit, outer):
    (outer / 'msg.txt').write_text('feat: from file\n')
    p = wt(module_kit, outer, 'commit', '-MessageFile', outer / 'msg.txt', cwd=outer / 'outer')
    assert p.returncode == 0 and git(outer / 'outer', 'log', '-1', '--format=%s').stdout.strip() == 'feat: from file'


def test_wt_commit_prose(module_kit, outer):
    o = outer / 'outer'
    (o / 'z.txt').write_text('z\n')
    lm = 'feat: ' + 'long subject ' * 8
    p = wt(module_kit, outer, 'commit', '-Dir', o, '-Message', lm)
    subj = git(o, 'log', '-1', '--format=%s').stdout.strip()
    pk = wt(module_kit, outer, 'commit', '-Dir', o, '-Message', lm, '-ProseOk', 'test').returncode
    (o / 'w.txt').write_text('w\n')
    pk += wt(module_kit, outer, 'commit', '-Dir', o, '-Message', 'wip: ' + 'pause ' * 20).returncode
    pk += wt(module_kit, outer, 'commit', '-Dir', o, '-Message', 'chore: deploy marker', '-AllowEmpty').returncode
    assert p.returncode == 1 and re.search(r'(?s)commit refused: \d+ prose.*line 1 is \d+ chars', p.stderr) and subj == 'feat: from file' and pk == 0
    assert git(o, 'log', '-3', '--format=%s').stdout.splitlines()[2] == lm.strip()


def test_wt_commit_kit_prep(tmp_path):
    """A kit/* commit regenerates what the hook would (Sections maps) on fully staged files only, then writes the impact receipt."""
    import importlib
    wt = importlib.import_module('crafty.lib.wt')
    d = tmp_path / 'kit'
    (d / 'kitlib' / 'bossy').mkdir(parents=True)
    (d / 'kitlib' / 'bossy' / 'kitbag.py').write_text("import sys\nif sys.argv[1] == 'sections':\n    [open(f, 'a').write('# map\\n') for f in sys.argv[3:]]\n"
                                                     "else:\n    open('ran.txt', 'a').write(' '.join(sys.argv[1:]) + '\\n')\n")
    git(d, 'init', '-q', '-b', 'kit/x')
    (d / 'a.py').write_text('a = 1\n')
    (d / 'b.py').write_text('b = 1\n')
    git(d, 'add', 'a.py', 'b.py')
    (d / 'b.py').write_text('b = 1\nb = 2\n')   # b: staged in part
    wt.kit_prep(str(d))
    staged = git(d, 'diff', '--cached', '--name-only').stdout.split()
    assert git(d, 'show', ':a.py').stdout.endswith('# map\n') and git(d, 'show', ':b.py').stdout == 'b = 1\n' and 'a.py' in staged
    assert 'flow --impact-diff' in (d / 'ran.txt').read_text()


def test_wt_commit_paths(module_kit, outer):
    o = outer / 'outer'
    (o / 'g1.txt').write_text('g1\n')
    (o / 'g2.txt').write_text('g2\n')
    g1 = wt(module_kit, outer, 'commit', '-Dir', o, '-Message', 'chore: group one', '-Paths', 'g1.txt')
    gc = g1.returncode
    assert re.search(r'new file\(s\) left unstaged: .*g2\.txt', g1.stderr)
    assert gc == 0 and git(o, 'show', '--name-only', '--format=', 'HEAD').stdout.strip() == 'g1.txt'
    assert re.search(r'\?\? g2\.txt', git(o, 'status', '--porcelain', 'g2.txt').stdout)
    wt(module_kit, outer, 'commit', '-Dir', o, '-Message', 'chore: group two', '-Paths', 'g2.txt')
    (o / 'g1.txt').write_text('g1  \n')
    (o / 'g2.txt').write_text('g2 \n')
    fmt = wt(module_kit, outer, 'commit', '-Dir', o, '-Message', 'chore: reformat', '-Paths', 'g1.txt,g2.txt')   # a formatter's whole-file hunks warn
    assert fmt.returncode == 0 and '2 whitespace-only hunk(s) outnumber the 0 real one(s)' in fmt.stderr


@pytest.mark.real
def test_wt_commit_exact_pick(module_kit, outer, tmp_path):
    """-ExactPick: no -Decision, no word or a word for another item refused; a staged patch unlike the source's (text, binary) refused; a
    -Conflicts file passes only on the same added lines, none removed; a pick is re-committed (amend) or made fresh with hooks off, the
    source's message + trailer, the -U0 patch-id equal."""
    p = tmp_path / 'pk'
    git(tmp_path, 'init', '-q', '-b', 'main', str(p))
    (p / 'a.txt').write_text('a\n', newline='\n')
    (p / 'm.xml').write_text('<m>\n</m>\n', newline='\n')
    (p / 'm.sql').write_text('-- note\nx\n', newline='\n')
    save_git_repo(p, 'chore: base')
    git(p, 'checkout', '-q', '-b', 'src')
    (p / 'a.txt').write_text('a\nwhen(x).thenReturn(true);\n', newline='\n')
    (p / 'm.xml').write_text('<m>\n<s1/>\n<s2/>\n</m>\n', newline='\n')
    (p / 'm.sql').write_text('-- note\nx\ny\n', newline='\n')
    (p / 'b.bin').write_bytes(b'\x00\x01')
    save_git_repo(p, 'fix: the source\n✅marker')
    s = git(p, 'rev-parse', 'HEAD').stdout.strip()
    git(p, 'checkout', '-q', '-b', 'pick', 'main')
    (p / 'a.txt').write_text('a\nwhen(x).thenReturn(\n  true\n);\n', newline='\n')   # a formatter hook's rewrap
    (p / 'm.xml').write_text('<m>\n<s2/>\n<s1/>\n</m>\n', newline='\n')   # conflict resolved, lines swapped
    (p / 'm.sql').write_text('x\ny\n', newline='\n')   # conflict resolved, a '-- ' line dropped
    (p / 'b.bin').write_bytes(b'\x00\x02')
    save_git_repo(p, f'fix: the source\n\n(cherry picked from commit {s})\n\nmarker again')
    hk = tmp_path / 'hk'
    hk.mkdir()
    (hk / 'pre-commit').write_text('#!/bin/sh\nexit 1\n', newline='\n')
    git(p, 'config', 'core.hooksPath', str(hk))
    word = lambda item: re.search(r'RECORDED (\S+)', entry(module_kit, 'bossy', 'decide', 'record', '-Gate', 'other', '-Item', item, '-Question', 'skip hooks once?',
                                                              '-Answer', 'yes, once', '-Source', 'askuser', '-By', 'owner').out)[1]
    did = word('pick')
    run = lambda *a: wt(module_kit, outer, 'commit', '-Dir', p, '-ExactPick', s, *a)
    nod, noword = run(), run('-Decision', 'dec-none-1')
    bad = run('-Decision', did)
    git(p, 'checkout', '-q', s, '--', 'a.txt', 'b.bin')
    noconf, sqlrm = run('-Decision', did), run('-Decision', did, '-Conflicts', 'm.xml,m.sql')
    git(p, 'checkout', '-q', s, '--', 'm.sql')
    ok = run('-Decision', did, '-Conflicts', 'm.xml')
    pid = lambda c: subprocess.run(['git', '-C', str(p), 'patch-id', '--stable'], input=git(p, 'show', '-U0', '--format=', c).stdout,
                                   capture_output=True, text=True).stdout.split()[:1]
    assert nod.returncode and '-Decision' in nod.out and noword.returncode and 'is no owner word' in noword.out
    assert bad.returncode and re.search(r'4 file\(s\) differ .*a\.txt, b\.bin, m\.sql, m\.xml', bad.out)
    assert noconf.returncode and 'differ from the source\'s -U0 patch: m.sql, m.xml.' in noconf.out and sqlrm.returncode and 'patch: m.sql.' in sqlrm.out
    assert ok.returncode == 0, ok.out
    assert git(p, 'rev-list', '--count', 'main..pick').stdout.strip() == '1'
    assert git(p, 'log', '-1', '--format=%B').stdout.strip() == f'fix: the source\n✅marker\n\n(cherry picked from commit {s})'
    git(p, 'checkout', '-q', s, '--', 'm.xml')
    assert run('-Decision', did).returncode == 0 and pid('HEAD') == pid(s)
    git(p, 'checkout', '-q', '-b', 'pick2', 'main')   # a fresh pick: a new commit, the word must name it
    git(p, 'cherry-pick', '--no-commit', s)
    other = run('-Decision', did)
    local_cfg(module_kit, {'repos': [{'name': 'pk', 'checkout': str(p), 'commitStyle': '^api: .{20,}'}]})   # the source's own subject passes, a new one is checked
    try:
        did2 = word(s)
        restyled = run('-Decision', did2, '-Message', 'fix: a new subject')
        fresh = run('-Decision', did2)
    finally:
        local_cfg(module_kit, None)
    assert restyled.returncode and 'misses repos[].commitStyle' in restyled.out
    assert other.returncode and 'is no owner word for pick2' in other.out and fresh.returncode == 0, fresh.out
    assert git(p, 'rev-list', '--count', 'main..pick2').stdout.strip() == '1' and pid('pick2') == pid(s)


def test_wt_commit_secret_and_env(module_kit, outer):
    o = outer / 'outer'
    (o / 'sk.txt').write_text('aws = ' + 'AKIA' + 'ABCDEFGHIJKLMNOP\n')   # split: the kit's own secret scan reads this file
    s = wt(module_kit, outer, 'commit', '-Dir', o, '-Message', 'chore: add the aws settings', '-Paths', 'sk.txt')
    os.remove(o / 'sk.txt')
    git(o, 'reset', '-q', '--', 'sk.txt', check=False)
    hk = o / '.git' / 'hooks' / 'pre-commit'
    hk.parent.mkdir(parents=True, exist_ok=True)
    hk.write_text(f'#!/bin/sh\necho "$KIT_T_STRICT" > \'{outer.as_posix()}/strict.txt\'', newline='\n')
    local_cfg(module_kit, {'commit': {'env': {'KIT_T_STRICT': '1'}}})
    (o / 'e.txt').write_text('e\n')
    try:
        ec = wt(module_kit, outer, 'commit', '-Dir', o, '-Message', 'chore: env for the hooks', '-Paths', 'e.txt').returncode
    finally:
        local_cfg(module_kit, None)
        os.remove(hk)
    so = ' '.join(s.out.split())
    assert s.returncode == 1 and re.search(r'SECRET: 1 added line.*sk\.txt:1 (AWS key|gitleaks aws)', so) and 'AKIAABCD' not in so
    assert git(o, 'log', '-1', '--format=%s').stdout.strip() == 'chore: env for the hooks' and ec == 0
    assert (outer / 'strict.txt').read_text().strip() == '1'


def test_commitlint_module_prefix(tmp_path):
    """commitlint_why returns the repo commitlint's rejection for a subject without an allowed module prefix, '' for an accepted one."""
    why = kitfn('crafty.lib.process_gates', 'commitlint_why', 'crafty')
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


def test_precommit_strict(module_kit, outer, monkeypatch):
    line = kitfn('crafty.lib.process_gates', 'precommit_strict_line', 'crafty')
    flag = kitfn('crafty.lib.process_gates', 'supervise_flags_precommit_strict', 'crafty')
    o = outer / 'outer'
    hk = o / '.git' / 'hooks' / 'pre-commit'
    hk.write_text(f'#!/bin/sh\necho "[$KIT_T_PS]" >> \'{outer.as_posix()}/ps.txt\'', newline='\n')
    import _kit.config, _kit.paths
    psl = []
    monkeypatch.setattr(_kit.paths, 'KIT_DIR', str(module_kit))   # the in-process line / flag read the test kit's config and cache
    try:
        for pt in ('kit-no-such-tool-9', 'git'):
            local_cfg(module_kit, {'commit': {'precommitStrict': {'env': 'KIT_T_PS', 'needs': [{'tool': pt, 'install': 'get it'}]}}})
            _kit.config.reload()
            psl.append(f"{line() or ''} {(list(flag()) or [{}])[0].get('level', '')}")
            (o / 'p.txt').write_text(f'p{pt}\n')
            wt(module_kit, outer, 'commit', '-Dir', o, '-Message', f'chore: strict gate {pt}', '-Paths', 'p.txt')
    finally:
        local_cfg(module_kit, None)
        _kit.config.reload()
        os.remove(hk)
    pss = (outer / 'ps.txt').read_text().splitlines()
    assert re.search('PRECOMMIT-STRICT off: kit-no-such-tool-9 does not run.*install: get it', psl[0]) and psl[0].endswith('ACT')
    assert psl[1].strip() == '' and pss[:2] == ['[0]', '[1]']   # a missing tool: 0, the hook skips it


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


@pytest.fixture(scope='module')
def worktrees(module_kit, outer):
    """a, ab, c-1, c-2 worktrees of outer under <git>/wt, branched from a commit that tracks stray.txt (alone or after the commit checks)."""
    git(outer / 'outer', 'add', '-A')
    git(outer / 'outer', '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'worktrees base')
    for n in ('a', 'ab', 'c-1', 'c-2'):
        git(outer / 'outer', 'worktree', 'add', '-q', '-b', n, str(outer / 'wt' / f'{n}-outer'), check=False)
    return outer


def test_wt_remove_name(module_kit, worktrees, monkeypatch):
    r = worktrees
    bad = [wt(module_kit, r, 'remove', *a, '-Force', cwd=r / 'outer').returncode for a in ([], ['-Dir', r / 'outer'], ['-Name', 'zz'], ['-Name', 'c'])]
    code = wt(module_kit, r, 'remove', '-Name', 'a', cwd=r / 'outer').returncode
    assert 0 not in bad and code == 0 and not (r / 'wt' / 'a-outer').exists()
    assert all((r / 'wt' / f'{n}-outer').exists() for n in ('ab', 'c-1', 'c-2')) and (r / 'outer' / '.git').exists()
    from _kit import paths
    monkeypatch.delenv('CLAUDE_RUNTIME', raising=False)   # the child's runtime: <kit>/.runtime
    beat = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')   # _remove: a live_claims row refuses all but its own session
    set_json(osp.join(paths.kit_path('board', create=True, kit=str(module_kit)), 'k9-s.json'),
             {'agent': 'k9', 'session': 'k9-s', 'run': 'kitty-9', 'status': 'working', 'beat': beat, 'joined': beat, 'worktrees': [str(r / 'wt' / 'c-2-outer')]})
    other, own = (wt(module_kit, r, 'remove', '-Dir', r / 'wt' / 'c-2-outer', *a, cwd=r / 'outer') for a in ([], ['-Session', 'k9-s']))
    assert other.returncode and 'claimed by live board agent k9' in ' '.join(other.out.split()) and own.returncode == 0 and not (r / 'wt' / 'c-2-outer').exists(), (other.out, own.out)
    from _kit.proc import holder   # the child's host process is ours (python and shells are skipped): alone on it = its own, shared = -Session only
    hp = holder()
    for n in ('h1', 'h2'):
        git(r / 'outer', 'worktree', 'add', '-q', '-b', n, str(r / 'wt' / n), check=False)
    bd = paths.kit_path('board', kit=str(module_kit))
    set_json(osp.join(bd, 'k9-s.json'), dict(hp, agent='k9', session='k9-s', status='working', beat=beat, joined=beat, worktrees=[str(r / 'wt' / 'h1')]))
    solo = wt(module_kit, r, 'remove', '-Dir', r / 'wt' / 'h1', cwd=r / 'outer')
    set_json(osp.join(bd, 'k8-s.json'), dict(hp, agent='k8', session='k8-s', status='working', beat=beat, joined=beat, worktrees=[str(r / 'wt' / 'h2')]))
    set_json(osp.join(bd, 'k9-s.json'), dict(hp, agent='k9', session='k9-s', status='working', beat=beat, joined=beat, worktrees=[]))
    shared, take = (wt(module_kit, r, 'remove', '-Dir', r / 'wt' / 'h2', *a, cwd=r / 'outer') for a in ([], ['-Takeover']))
    assert (solo.returncode == 0) == bool(hp['holderPid']) and shared.returncode and 'agent k8' in ' '.join(shared.out.split()) and take.returncode == 0, (solo.out, shared.out, take.out)


def test_wt_remove_unexpanded(module_kit, worktrees):
    p = wt(module_kit, worktrees, 'remove', '-Dir', f'{worktrees}/$n')
    assert p.returncode and re.search(r'unexpanded variable \(\$n\)', p.out)


def _git_dir(w):
    return git(w, 'rev-parse', '--absolute-git-dir').stdout.strip()


def test_wt_remove_corrupt_index(module_kit, worktrees):
    r = worktrees
    for n in ('ci', 'cu'):
        w = r / 'wt' / n
        git(r / 'outer', 'worktree', 'add', '-q', '-b', n, str(w), check=False)
        with open(osp.join(_git_dir(w), 'index'), 'wb') as fh:
            fh.write(bytes(64))
    (r / 'wt' / 'cu' / 'u.txt').write_text('u\n')
    ci, cu = (wt(module_kit, r, 'remove', '-Dir', r / 'wt' / n) for n in ('ci', 'cu'))
    assert 'rebuilt the corrupt index' in ci.out and ci.returncode == 0 and not (r / 'wt' / 'ci').exists()
    assert 'u.txt' in cu.out and cu.returncode >= 1 and (r / 'wt' / 'cu' / 'u.txt').exists()


def test_wt_remove_why_sync(module_kit, worktrees):
    r = worktrees
    w = r / 'wt' / 'ab-outer'
    git(r / 'outer', 'worktree', 'lock', str(r / 'wt' / 'c-1-outer'))
    with open(osp.join(_git_dir(w), 'claude-target'), 'w') as fh:
        fh.write('main\n')
    (w / 'stray.txt').write_text('y\n')
    ws = ' '.join(wt(module_kit, r, *a).out for a in (['remove', '-Dir', r / 'wt' / 'c-1-outer', '-Force'], ['sync', '-Dir', w], ['sync', '-Dir', r / 'wt']))
    ws = re.sub(r'\s*\r?\n\s*\|?\s*', ' ', ws)
    assert re.search('remove failed.*locked', ws) and re.search('ab-outer fetch', ws) and re.search('holds worktrees.*-outer', ws), ws   # edits never stop a sync: they ride the rebase


def test_wt_sync_regenerate(module_kit, tmp_path):
    g, bare = tmp_path / 'gen', tmp_path / 'fix.git'
    git(tmp_path, 'init', '-q', '--bare', str(bare))
    git(tmp_path, 'clone', '-q', str(bare), str(g), check=False)
    (g / '.gitattributes').write_text('gen.bin binary\n')
    (g / 'gen.bin').write_text('base\n')
    save_git_repo(g, 'base')
    git(g, 'push', '-q', 'origin', 'HEAD:main')
    git(g, 'checkout', '-q', '-b', 'f')
    (g / 'gen.bin').write_text('mine\n')
    (g / 'a.txt').write_text('a\n')
    save_git_repo(g, 'mine')
    (g / 'gen.bin').write_text('m2\n')
    save_git_repo(g, 'stamp')
    git(g, 'push', '-q', 'origin', 'f')
    git(g, 'checkout', '-q', 'main')
    (g / 'gen.bin').write_text('theirs\n')
    save_git_repo(g, 'theirs')
    git(g, 'push', '-q', 'origin', 'main')
    git(g, 'checkout', '-q', 'f')
    (g / '.git' / 'claude-target').write_text('main\n')
    sy = []
    try:
        for cmd in ('node -e process.exit(3)', 'node -e "require(\'fs\').writeFileSync(\'gen.bin\', \'regen {mr} {target}\')"'):
            local_cfg(module_kit, {'repos': [{'name': 'fix', 'regenerate': [{'path': '*.bin', 'run': cmd}]}]})
            p = crafty(module_kit, 'wt', 'sync', '-Dir', g, '-Mrs', '!7')   # kitlib/crafty/lib/wt.py _sync hands -Mrs to sync_generated
            sy.append(f"{p.out} rc={p.returncode} mid={(g / '.git' / 'rebase-merge').exists()}")
            git(g, 'rebase', '--abort', check=False)
    finally:
        local_cfg(module_kit, None)
    assert re.search('(?s)regenerate failed.*REBASE CONFLICT.*rc=1 mid=True', sy[0]) and re.search(r'(?s)regenerated gen\.bin.*pushed f.*rc=0', sy[1])
    assert (g / 'gen.bin').read_text().strip() == 'regen 7 main' and git(g, 'rev-list', '--count', 'origin/main..origin/f').stdout.strip() == '1'
    assert 'a.txt' in git(g, 'show', '--stat', '--format=', 'origin/f').stdout


def test_wt_usage_pipes_checkpoint(module_kit, outer, tmp_path):
    wm = wt(module_kit, outer, 'commit', '-Dir', outer / 'outer').out
    local_cfg(module_kit, {'repos': [{'name': 'shop', 'checkout': str(outer / 'outer')}]})
    try:
        wn = [wt(module_kit, outer, 'new', '-Repo', rn, '-Branch', 'b9', '-Target', 'main', '-Name', 'n9').out for rn in ('nosuch', 'shop')]
    finally:
        local_cfg(module_kit, None)
    pu = crafty(module_kit, 'pipes', cwd=tmp_path, env={'GIT_CEILING_DIRECTORIES': str(tmp_path.parent)})   # a temp dir inside a wt worktree would find its branch
    crafty(module_kit, 'checkpoint', '-Agent', 'c9', '-Step', 'build')
    cr = get_json(osp.join(module_kit, '.runtime', 'work', 'agents', 'c9', 'resume-adhoc-c9.json'))
    from pathlib import Path   # calls is a dated audit stream: <state>/audit/<day>/calls.jsonl
    calls = [json.loads(x) for f in sorted(Path(module_kit, '.state', 'audit').glob('*/calls.jsonl')) for x in open(f, encoding='utf-8') if '"pipes"' in x]
    assert '-MessageFile <file>' in wm and 'no repo nosuch' in wn[0] and 'no repo' not in wn[1]
    assert pu.returncode == 2 and 'Usage: pipes -Mrs' in pu.out and 'Usage: pipes' in str(calls[-1].get('error')) and cr['run'] == 'adhoc-c9'


def test_observations_step_hours(module_kit, tmp_path):
    bash_parse = kitfn('crafty.lib.guard', 'bash_parse', 'crafty')
    s8 = datetime.datetime(2026, 12, 3, 10, 0, 0).astimezone()
    b8 = osp.join(module_kit, '.state', 'board', 'c8.json')
    set_json(b8, {'agent': 'c8', 'joined': (s8 - datetime.timedelta(hours=3)).isoformat(), 'beat': s8.isoformat(), 'status': 'working'})
    for h, step, brief in ((0, 'commit', ''), (3, 'mr', str(tmp_path / 'h8.md')), (4, 'ci', '')):
        if h == 4:
            set_json(b8, {'agent': 'c8', 'joined': (s8 - datetime.timedelta(hours=3)).isoformat(), 'status': 'left'})
        crafty(module_kit, 'checkpoint', '-Agent', 'c8', '-Run', 'r8', '-Step', step, *(['-Brief', brief] if brief else []),
               env={'KIT_NOW': (s8 + datetime.timedelta(hours=h)).isoformat(), 'KIT_PARAM_BUDGET_STEPHOURS': '2'})
    os.environ['KIT_PARAM_GUARD_BASHPARSEMS'] = '1'
    try:
        p8 = bash_parse('echo "x')
    finally:
        os.environ.pop('KIT_PARAM_GUARD_BASHPARSEMS')
    rows = [json.loads(x) for x in open(osp.join(module_kit, '.runtime', 'logs', 'params.jsonl'), encoding='utf-8')]
    obs = ','.join(f"{x['key']}={round(float(x['v']), 1):g}/{x['r']}" for x in rows if x.get('key') in ('budget.stepHours', 'guard.bashParseMs'))
    assert re.fullmatch(r'budget\.stepHours=3/ok,budget\.stepHours=3/timeout,guard\.bashParseMs=[\d.]+/timeout', obs) and not p8, obs


# ---- gate / check
def test_check_kit_stack_found_without_stack_file(tmp_path, monkeypatch, capsys):
    """A kit worktree without .claude-stack.json resolves to the kit stack with a pytest test command; repos[].checks none passes."""
    ckf = kitfn('crafty.lib.check', 'check', 'crafty')   # a docs-only repo with no stack: no checks, exit 0
    monkeypatch.setattr('crafty.lib.check.check_repo', lambda d: {'top': str(tmp_path), 'conf': {'name': 'docs', 'checks': 'none'}})
    assert ckf(dir=str(tmp_path), step='build') == 0 and 'no checks' in capsys.readouterr().out
    assert kitfn('crafty.lib.stack', 'stack', 'crafty')(dir=str(tmp_path)) == 0 and 'stack: none' in capsys.readouterr().out
    gs, gm = kitfn('crafty.lib.stack', 'get_stack', 'crafty'), tmp_path / 'gomod'   # stack.presets: the allowed preset names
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
    ks = kitfn('crafty.lib.check', 'kit_stack', 'crafty')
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
    from _kit import cli
    with pytest.raises(cli.Stop, match='no such path'):
        ckf(dir=str(tmp_path / 'kitlib'), step='test', tests='kitlib/nope/test_zz.py')
    pb = kitfn('crafty.lib.check', 'path_builds', 'crafty')   # repos[].builds: a run joins -Step build when its glob matches a change
    conf = {'builds': [{'glob': 'ui/projects/site-*/**', 'run': 'yarn build-site'}, {'glob': 'api/**', 'run': 'mvn x'}]}
    ck = lambda *fs: {'repo': lambda: {'top': str(tmp_path), 'conf': conf}, 'changed': lambda: [str(tmp_path / f) for f in fs]}
    assert pb(ck('ui/projects/site-renderer/a/site-render.css')) == ['yarn build-site'] and pb(ck('ui/src/app.ts')) == []


def test_gate_runs(module_kit, tmp_path, monkeypatch):
    sd = tmp_path / 'stack-only'
    sd.mkdir()
    (sd / '.claude-stack.json').write_text('{ "stack": "custom", "commands": { "compile": "echo ok" } }')
    local_cfg(module_kit, {'gate': {'startHeapGB': {'gradle': 1}}})   # the heap cap is built in (lib/build_heap.py): a small one never queues
    try:
        env = {'CLAUDE_GATE_KEEP_FREE_GB': '0', 'KIT_PARAM_GATE_HEAPMINGB': '1'}   # never waits on this machine's RAM
        out = crafty(module_kit, 'gate', '-Dir', sd, '-Cmd', 'echo gradlew build', env=env).out
        long_out = crafty(module_kit, 'gate', '-Dir', sd, '-Log', tmp_path / 'long.log', '-Cmd', 'echo ok ' + 'spec ' * 400, env=env).out
        pos_out = crafty(module_kit, 'gate', 'echo gradlew build', '-Dir', sd, env=env).out   # the command may be positional
    finally:
        local_cfg(module_kit, None)
    assert re.search(r'(?m)^gradlew "-Dorg\.gradle\.jvmargs=-Xmx\d+g .*" build', out), out
    assert re.search(r'(?m)^gradlew "-Dorg\.gradle\.jvmargs=-Xmx\d+g .*" build', pos_out), pos_out
    assert max(map(len, long_out.splitlines())) < 400 and 'spec ' * 399 in (tmp_path / 'long.log').read_text(), long_out   # the echo is cut, the log is whole
    fail_log = tmp_path / 'fail.log'   # a failed run prints the failing test, the first error with context, the tail and the path: never the whole log
    fail_log.write_text('\n'.join([f'[INFO] build {i}' for i in range(100)] + ['[ERROR] testFoo(com.x.FooTest)  <<< FAILURE!', 'java.lang.AssertionError: expected 1 but was 2']
                                  + [f'[ERROR] at frame {i} error' for i in range(200)] + [f'[INFO] end {i}' for i in range(10)]))
    digest = kitfn('crafty.lib.check_stamps', 'run_digest', 'crafty')(str(fail_log), 1)
    assert len(digest) <= 35 and sum('at frame' in x for x in digest) <= 10 and str(fail_log) in digest[-1], digest
    assert any('<<< FAILURE' in x for x in digest[:3]) and '[gate] first error:' in digest and 'line 101' in digest[-1], digest
    noisy = tmp_path / 'noisy.log'   # no compiler or test line: the tool's failure, never an early WARN
    noisy.write_text('\n'.join(['npm WARN deprecated error-ex@1'] + [f'> Task :t{i}' for i in range(60)] + ['e: Foo.kt: (12, 5): Unresolved reference: bar', 'FAILURE: Build failed'] + [f'* Try {i}' for i in range(30)]))
    assert any('Unresolved reference' in x for x in kitfn('crafty.lib.check_stamps', 'run_digest', 'crafty')(str(noisy), 1))
    monkeypatch.setenv('KIT_PARAM_CHECK_PRINTLINES', '20')   # a small cap keeps the error line itself
    small = kitfn('crafty.lib.check_stamps', 'run_digest', 'crafty')(str(fail_log), 1)
    assert len(small) <= 20 and any('<<< FAILURE' in x for x in small[small.index('[gate] first error:'):]), small


def test_check_lane_port_files_glob(module_kit, tmp_path):
    """A portFiles glob rewrites every tracked file it matches (lane 1 port -> the lane's) and the restore puts them back."""
    use, restore = kitfn('crafty.lib.check', 'use_lane_port_files', 'crafty'), kitfn('crafty.lib.check', 'restore_lane_port_files', 'crafty')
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


def test_check_exclusive_tests(module_kit, tmp_path):
    """Two ADb runs share lock db (serial: 'sese'), C runs free, a 0.03 min wait cap = exit 3 naming the holder, a dead holder dropped."""
    lock_state = kitfn('_kit.gate', 'lock_state', 'core')
    lr = tmp_path / 'lock-repo'
    (lr / 'api').mkdir(parents=True)
    log_ = tmp_path / 'lock.log'
    (lr / 'api' / '.claude-stack.json').write_text('{ "stack": "custom", "commands": { "test": "node t.js {tests}" } }')
    (lr / 'api' / 't.js').write_text('const f=require("fs"),a=w=>f.appendFileSync(process.env.LOCK_LOG,w);a("s");setTimeout(()=>a("e"),1500)')
    (lr / 'api' / 'ADb.java').write_text('BaseDb\n')
    (lr / 'api' / 'C.java').write_text('C\n')
    save_git_repo(lr, 'i')
    local_cfg(module_kit, {'repos': [{'name': 'lr', 'checkout': str(lr), 'exclusiveTests': [{'dir': 'api', 'match': 'BaseDb', 'lock': 'db'}]}],
                     'gate': {'keepFreeGB': 0}})   # the lock is under test, not the RAM floor: a busy machine must not queue it past the timeout
    from conftest import clean_env
    env = clean_env(osp.join(osp.dirname(module_kit), 'home'), {'LOCK_LOG': str(log_), 'KIT_PARAM_GATE_WAITMINUTES': '5',
                                                          'KIT_PARAM_GATE_QUEUEPOLLSEC': '0.2'})   # zero-ish waits: a 15 s lock poll before
    cp = lambda t: subprocess.Popen([sys.executable, '-X', 'utf8', osp.join(module_kit, 'kitlib', 'crafty', 'crafty.py'), 'check', '-Dir', str(lr / 'api'),   # hidden-ok: the runner's console
                                     '-Step', 'test', '-Tests', t, '-Force'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    try:
        p1, p2 = cp('ADb'), cp('ADb#m')
        o1, o2 = p1.communicate(timeout=100)[0], p2.communicate(timeout=100)[0]
        if 'not ported yet' in o1:
            pytest.xfail('awaiting crafty porter: crafty.py check')
        assert log_.read_text() == 'sese' and p1.returncode + p2.returncode == 0 and 'waiting for lock db held by' in o1 + o2
        assert lock_state() is not None
    finally:
        local_cfg(module_kit, None)


@pytest.mark.parametrize('case', ['cache', 'commit', 'kinds', 'histcmd', 'pkgkind', 'ctrgb'])
def test_gate_helpers(case, tmp_path, fake_exe):
    """The old Expect-Each 'gate: #'; crafty.lib.gate on wip/kit/py-port-crafty."""
    if case == 'kinds':
        kind = kitfn('crafty.lib.gate', 'gate_kind', 'crafty')
        cmds = ['py -m unittest', 'py t/test_a.py', 'echo running tests', 'ng test', 'mvn package -DskipTests', 'mvn verify',
                'npx tsc --noEmit -p cypress/tsconfig.json', 'npx cypress run', 'docker compose -f a.yml up -d', 'npx playwright test']
        assert ','.join(kind(c) for c in cmds) == 'python,python,other,ng-test,maven,maven-test,typecheck,cypress,docker,e2e'
    elif case == 'pkgkind':
        kind, ctr = kitfn('crafty.lib.gate', 'gate_kind', 'crafty'), kitfn('crafty.lib.gate', 'has_containers', 'crafty')
        pk, pm, none = tmp_path / 'gate-pkg', tmp_path / 'gate-pom' / 'mod', tmp_path / 'gate-none'
        for d in (pk, pm, none):
            d.mkdir(parents=True)
        (pk / 'package.json').write_text('{"scripts":{"test:api":"cypress run --spec x","test":"jest"},"devDependencies":{"@testcontainers/mysql":"1"}}')
        (pm / 'pom.xml').write_text('<artifactId>testcontainers</artifactId>')
        assert kind('yarn test:api', str(pk)) == 'cypress' and kind('yarn test', str(pk)) == 'js-test'
        assert ctr(str(pk)) and ctr(str(pm.parent)) and not ctr(str(none))
    elif case == 'ctrgb':
        gb = kitfn('crafty.lib.gate', 'container_gb', 'crafty')
        fake_exe('docker', lambda a, i: '1.5GiB / 15GiB\n512MiB / 15GiB\n0B / 0B')
        assert gb() == 2
    elif case == 'histcmd':
        hc = kitfn('crafty.lib.gate', 'hist_cmd', 'crafty')
        assert hc(r'mvn -f C:\w\a\p.xml', 'C:/W/a') == r'mvn -f .\p.xml' and len(hc('x' * 200, r'C:\w')) == 120
    else:
        av = kitfn('_kit.gate', 'gate_avail_gb', 'core')
        if case == 'cache':
            assert av({'AvailGB': 13.6, 'CacheGB': 21, 'TotalGB': 64, 'CommitGB': 0}) == pytest.approx(24.1)   # sys_mem() always has all four keys
        else:   # commit over gate.commitRatio (0.95) x RAM counts as used
            assert av({'AvailGB': 13.6, 'CacheGB': 21, 'TotalGB': 64, 'CommitGB': 70.8}) == pytest.approx(14.1)
            assert av({'AvailGB': 13.6, 'CacheGB': 21, 'TotalGB': 64, 'CommitGB': 40}) == pytest.approx(24.1)


@pytest.mark.real
def test_guard_adapter_note(tmp_path):
    k = copy_kit(str(tmp_path / '.claude'), ['skills/', 'kitlib/', 'AGENTS.md'], store=os.environ.get('KIT_TESTS_STORE'))   # .py linked: 7 MB less per run
    os.makedirs(tmp_path / 'home', exist_ok=True)
    na = osp.join(k, 'kitlib', 'crafty', 'adapters', 'note_test.py')
    with open(na, 'w', encoding='utf-8') as fh:   # the Python adapter shape (_kit.adapters.register), loaded by kitlib/crafty/lib/guard.py load_guard_adapters
        fh.write("from _kit import adapters\nadapters.register('guard', 'note', {'check': lambda a: {'note': 'lease noted'} if 'notecmd' in a.get('cmd', '') else None})\n")
    gn = entry(k, 'crafty', 'guard', '-Json', '{"tool_name":"Bash","tool_input":{"command":"notecmd x"}}').out
    assert '"additionalContext":"lease noted"' in re.sub(r'([:,])\s+', r'\1', gn) and 'permissionDecision' not in gn


# ---- lib
@pytest.mark.real   # the area's smoke: a real git kit and its linked worktree
def test_lib_linked_worktree(git_kit, monkeypatch):
    import _kit.config, _kit.paths
    fetch = kitfn('_kit.host', 'git_fetch', 'core')
    main = git_kit()
    set_json(osp.join(main, 'skills', 'crafty', 'kit.local.json'), {'tracker': {'type': 'jira'}, 'zz': [{'p': 'q'}]})
    lw = git_kit.linked(main)   # the slot's one linked worktree, reset (a fresh `worktree add` wrote 10.7 MB per run)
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


def test_wt_push_refuses_behind(module_kit, tmp_path):
    """wt push (kitlib/crafty/lib/wt.py _push): BEHIND n until wt sync; a branch rebased after its first push goes with --force-with-lease."""
    g, bare = tmp_path / 'p', tmp_path / 'p.git'
    git(tmp_path, 'init', '-q', '--bare', str(bare))
    git(tmp_path, 'clone', '-q', str(bare), str(g), check=False)
    (g / 'a.txt').write_text('a\n')
    save_git_repo(g, 'base')
    git(g, 'push', '-q', 'origin', 'HEAD:main')
    git(g, 'checkout', '-q', '-b', 'f')
    (g / 'f.txt').write_text('f\n')
    save_git_repo(g, 'mine')
    (g / '.git' / 'claude-target').write_text('main\n')
    out = []
    for n in range(2):
        git(g, 'checkout', '-q', '-B', 'tmp', 'origin/main')
        (g / f'm{n}.txt').write_text('m\n')
        save_git_repo(g, f'theirs {n}')
        git(g, 'push', '-q', 'origin', 'HEAD:main')
        git(g, 'checkout', '-q', 'f')
        p = crafty(module_kit, 'wt', 'push', '-Dir', g)
        out.append(f'{p.returncode} {p.out}')
        crafty(module_kit, 'wt', 'sync', '-Dir', g)
        out.append(str(crafty(module_kit, 'wt', 'push', '-Dir', g).returncode))
    assert re.search('^1 .*BEHIND 1: .*wt sync -Dir', out[0], re.S) and out[1] == out[3] == '0' and out[2].startswith('1 ')
    assert git(g, 'rev-parse', 'origin/f').stdout == git(g, 'rev-parse', 'f').stdout
    from types import SimpleNamespace as NS   # wt sync caps the commits it replays (SYNC_MAX_COMMITS): over it refused with no rebase, at it still synced
    from crafty.lib import wt as W
    (g / 'm9.txt').write_text('m\n')
    git(g, 'checkout', '-q', '-B', 'tmp', 'origin/main')
    save_git_repo(g, 'theirs 9')
    git(g, 'push', '-q', 'origin', 'HEAD:main')
    git(g, 'checkout', '-q', 'f')
    head0 = git(g, 'rev-parse', 'HEAD').stdout
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(W, 'SYNC_MAX_COMMITS', 0)
        with pytest.raises(W.WtError, match=r'wt sync refused: 1 commits'):
            W._sync(NS(dir=str(g), agent='', mrs=''))
        assert git(g, 'rev-parse', 'HEAD').stdout == head0
        mp.setattr(W, 'SYNC_MAX_COMMITS', 1)
        (g / 'm0.txt').write_text('mine\n')   # a tracked edit rides along (patch, never stash): no WIP commit lint could refuse
        W._sync(NS(dir=str(g), agent='', mrs=''))
        assert git(g, 'rev-parse', 'HEAD').stdout != head0 and (g / 'm0.txt').read_text() == 'mine\n' and 'm0.txt' in git(g, 'diff', '--cached', '--name-only').stdout
        W.set_meta(str(g), 'carry', 'old.patch')
        with pytest.raises(W.WtError, match='earlier carry old.patch'):   # a carry not restored is never overwritten
            W._sync(NS(dir=str(g), agent='', mrs=''))


def test_new_task_key_product_name(kit_env):
    """A product given by name (-Product shop) maps to its naming.products code; a code stays as is."""
    from crafty.lib import task_items as ti
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ti, 'setting', lambda k, d=None: {'WS': 'Web Shop', 'BL': 'Blog'} if k == 'naming.products' else d)
        assert ti.new_task_key('x', '', 'web shop-PRC', True) == 'WS-PRC-000'
        assert ti.new_task_key('x', '', 'BL-PRC', True) == 'BL-PRC-000'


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
    with pytest.MonkeyPatch.context() as mp:   # -List / -NewTask on the command line fill a -Spec create (the duplicate override reaches new_task)
        mp.setattr(tracker_verb, 'publish_task_spec', lambda sp, **k: specs.append(sp) or {})
        assert tracker_verb._tracker(['create', '-Spec', json.dumps({'kind': 'bug', 'title': 't'}), '-List', 'L9', '-NewTask', 'other leg']) == 0
    assert specs and specs[0]['newTask'] == 'other leg' and specs[0]['list'] == 'L9'
    capsys.readouterr()   # the usage / {} lines above stay out of the printer captures below
    task = {'id': 'T1', 'name': 'Feature', 'status': 'open', 'url': 'u', 'assignees': ['a'],
            'subtasks': [{'id': 'S1', 'name': 's', 'status': 'open', 'url': 'su'}], 'description': 'x' * 1500}
    with pytest.MonkeyPatch.context() as mp:   # summary-first printers: view / comments default to a summary, -Full the whole payload
        mp.setattr(_tr, 'get_task', lambda i, fresh=False: dict(task))
        mp.setattr(_tr, 'get_comments', lambda i: [{'id': 'c1', 'user': 'u', 'date': 'd', 'text': 'y' * 700}])
        assert tracker_verb._tracker(['view', 'T1']) == 0
        o = json.loads(capsys.readouterr().out)
        assert o['descriptionChars'] == 1500 and len(o['description']) < 700 and o['subtasks'][0].get('url') is None and '-Full' in o['full']
        assert tracker_verb._tracker(['view', 'T1', '-Full']) == 0
        assert json.loads(capsys.readouterr().out)['description'] == task['description']
        assert tracker_verb._tracker(['comments', 'T1']) == 0
        c = json.loads(capsys.readouterr().out)[0]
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


def test_java_inc_conf_reads_the_repo_entry_not_the_slot_folder(tmp_path):
    """A pool slot's folder (falcon-app) is no repos[] name: javaIncremental comes from check_repo's entry, else the folder lookup."""
    from crafty.lib import check_stamps as cs
    assert cs.java_inc_conf(str(tmp_path), {'repo': lambda: {'conf': {'javaIncremental': {'fullEvery': 5}}}}) == {'fullEvery': 5}
    assert cs.java_inc_conf(str(tmp_path), {'repo': lambda: {'conf': None}}) is None   # not a git folder: no fallback hit


def test_java_inc_plan_an_input_the_last_build_used_is_no_change(tmp_path):
    """An uncommitted .proto or deletion the last good build compiled is no clean compile again (a full build per check, 12-17)."""
    from crafty.lib import container_tests as ct
    w = str(tmp_path)
    for f, body in (('pom.xml', '<project/>'), ('src/main/proto/x.proto', 'a'), ('src/main/java/A.java', 'class A {}'), ('src/main/java/B.java', 'class B {}')):
        os.makedirs(osp.dirname(osp.join(w, f)) or w, exist_ok=True)
        open(osp.join(w, f), 'w', encoding='utf-8').write(body)
    for c in (['init', '-q'], ['add', '-A'], ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'x']):
        subprocess.run(['git', '-C', w, *c], check=True)
    os.makedirs(osp.join(w, 'target/classes'))
    open(osp.join(w, 'target/classes/A.class'), 'w').write('')
    open(osp.join(w, 'src/main/proto/x.proto'), 'w', encoding='utf-8').write('b')
    os.remove(osp.join(w, 'src/main/java/B.java'))
    head = subprocess.run(['git', '-C', w, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    pb = subprocess.run(['git', '-C', w, 'hash-object', 'src/main/proto/x.proto'], capture_output=True, text=True).stdout.strip()
    o = {'fullEvery': 9, 'alwaysWith': '', 'maxFiles': 99}
    def plan(sums):   # each from a good last build: classes there, no pending full run
        open(osp.join(w, 'target/classes/A.class'), 'w').write('')
        if osp.exists(osp.join(w, 'target/javainc-full.pending')):
            os.remove(osp.join(w, 'target/javainc-full.pending'))
        return ct.java_inc_plan(w, w, 'mvn test', o, {'sha': head, 'sums': sums}, '')
    assert plan({'src/main/proto/x.proto': pb, 'src/main/java/B.java': '-'})['mode'] == 'incremental'
    assert plan({'src/main/java/B.java': '-'})['why'] == 'build input changed: src/main/proto/x.proto'
    assert plan({'src/main/proto/x.proto': pb})['why'] == '1 deleted source(s)'   # deleted since the last build: a change
    subprocess.run(['git', '-C', w, 'checkout', '-q', '--', 'src/main/proto/x.proto'], check=True)   # used edited, now reverted
    assert plan({'src/main/proto/x.proto': pb, 'src/main/java/B.java': '-'})['why'] == 'build input changed: src/main/proto/x.proto'


def test_reactor_between_keeps_a_changed_module_whatever_its_slashes():
    """A module named by a layer's changed files (backslash dir) still joins the reactor beside the walk's mixed-slash dir."""
    from crafty.lib import container_tests as ct
    need = {'core': {'dir': osp.join('wt', 'common/core'), 'deps': []}, 'api': {'dir': osp.join('wt', 'api'), 'deps': ['g|core']}}
    assert sorted(ct.reactor_between(need, {'core': {'dir': osp.join('wt', 'common', 'core')}})) == ['api', 'core']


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
    open(mine, 'w').write('{torn')   # an unreadable file: the rows this run knows are written back, never a one-row file
    assert sorted(lb.locked_update(mine, 't4', {}, {'t3': {}})) == ['t3', 't4'] and not osp.exists(mine + '.lock')
    # -Shape production: the crew agent with its tools (refused by the deny-tool hook), the step's own schema, stored apart; a replay row never counts as done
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
    # score: a client exit (11-13) fails the answer, a launcher refusal is infra; a count that differs fails the decision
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
    # runon -Write on a BOM kit.local.json keeps its units; build -Curate that finds no task keeps the set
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
    for n in range(1, 5):   # 4 revy runs with 1-4 tool calls: the set is replaced; level and why by rank in the unit, written once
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


def test_spec_shim_self_check():
    """spec.mjs --self-check: the jasmine / jest shim's matcher cases (toThrowError(Type, msg) holds both) pass under node."""   # ref-ok: spec.mjs stays JS (owner 2026-12-04)
    import shutil
    if not shutil.which('node'):
        pytest.skip('node is not on PATH')
    mjs = osp.join(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__)))), 'crafty', 'spec.mjs')   # ref-ok: node runs the .mjs
    r =subprocess.run([shutil.which('node'), mjs, '--self-check'], capture_output=True, text=True, encoding='utf-8', timeout=60)   # param-ok: hang bound
    assert r.returncode == 0 and 'self-check: 4 passed, 0 failed' in r.stdout, r.stdout + r.stderr
