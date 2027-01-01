"""wt: crafty.py wt commit / remove / sync / push / new (kitlib/crafty/lib/wt.py; sync_generated in wt_pool.py), precommitStrict on commit, the pipes and checkpoint usage lines.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area wt. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json, os, re, subprocess
import os.path as osp

import pytest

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


# CLAUDE_WT_ROOT = <tmp>/git/wt
@pytest.fixture(scope='module')
def outer(tmp_path_factory):
    r = tmp_path_factory.mktemp('git')
    (r / 'outer' / 'inner').mkdir(parents=True)
    git(r / 'outer', 'init', '-q', '-b', 'main')
    git(r / 'outer', 'commit', '-q', '--allow-empty', '-m', 'init')
    (r / 'outer' / 'stray.txt').write_text('x\n')
    (r / 'outer' / 'inner' / 'a.txt').write_text('y\n')
    return r


def wt(module_kit, r, *a, **kw):
    return crafty(module_kit, 'wt', *a, env={'CLAUDE_WT_ROOT': str(r / 'wt')}, **kw)


@pytest.mark.real
def test_an_eol_lf_repo_checkout_writes_lf_and_no_config(tmp_path, monkeypatch):
    pool = kitfn('crafty.lib.wt_pool', 'eol_git')
    monkeypatch.setitem(pool.__globals__, 'host', type('H', (), {'repo_conf': staticmethod(lambda repo, key, default=None: 'lf' if key == 'eol' else default)}))
    main, slot = tmp_path / 'app', tmp_path / 'slot'
    main.mkdir()
    git(main, 'init', '-q', '-b', 'main')
    git(main, 'config', 'core.autocrlf', 'true')
    (main / 'a.ts').write_bytes(b'one\ntwo\n')
    git(main, 'add', 'a.ts')
    git(main, 'commit', '-q', '-m', 'a')
    conf = (main / '.git' / 'config').read_bytes()
    git(main, *pool(str(main)), 'worktree', 'add', '-q', '--detach', str(slot), 'main')
    assert (slot / 'a.ts').read_bytes() == b'one\ntwo\n' and (main / '.git' / 'config').read_bytes() == conf


@pytest.mark.real
def test_wt_commit_subfolder(module_kit, outer):
    p = wt(module_kit, outer, 'commit', '-Dir', outer / 'outer' / 'inner', '-Message', 'm')
    assert p.returncode != 0 and 'not the top of a git worktree' in re.sub(r'\s+', ' ', p.out)
    assert not git(outer / 'outer', 'diff', '--cached', '--name-only').stdout.strip()


@pytest.mark.real
def test_wt_commit_message_file(module_kit, outer, tmp_path):
    (outer / 'msg.txt').write_text('feat: from file\n')
    p = wt(module_kit, outer, 'commit', '-MessageFile', outer / 'msg.txt', cwd=outer / 'outer')
    assert p.returncode == 0 and git(outer / 'outer', 'log', '-1', '--format=%s').stdout.strip() == 'feat: from file'
    sp, pr, kt = tmp_path / 'c.json', tmp_path / 'pr', tmp_path / 'kt'   # -Spec: an org commitFormat shapes a product commit; a kit tree keeps <type>(<scope>)
    sp.write_text(json.dumps({'type': 'fix', 'scope': 'wt', 'change': 'keep the type'}))
    (kt / 'kitlib' / 'bossy').mkdir(parents=True)
    (kt / 'kitlib' / 'bossy' / 'kitbag.py').write_text('')
    pr.mkdir()
    local_cfg(module_kit, {'commitFormat': '{scope}: {change}'})
    try:
        said = []
        for d in (pr, kt):
            git(d, 'init', '-q', '-b', 'main')
            (d / 's.txt').write_text('s\n')
            r = wt(module_kit, outer, 'commit', '-Dir', d, '-Spec', sp)
            said.append(r.stdout + r.stderr)
        assert 'missing: conv' not in said[0]   # the checker takes the subject the kit itself rendered
    finally:
        local_cfg(module_kit, None)
    assert [git(d, 'log', '-1', '--format=%s').stdout.strip() for d in (pr, kt)] == ['wt: keep the type', 'fix(wt): keep the type']


@pytest.mark.real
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
    assert p.returncode == 1 and re.search(r'(?s)line 1 is \d+ chars.*commit refused: \d+ prose', p.stderr) and subj == 'feat: from file' and pk == 0
    assert git(o, 'log', '-3', '--format=%s').stdout.splitlines()[2] == lm.strip()
    tm = osp.join(module_kit, 'skills', 'crafty', 'references', 'templates.md')   # unread: no check judged the message
    was = tm + '.was'
    (o / 'unjudged.txt').write_text('u\n')
    if osp.exists(tm):
        os.replace(tm, was)
    try:
        p = wt(module_kit, outer, 'commit', '-Dir', o, '-Message', 'feat: short')
    finally:
        if osp.exists(was):
            os.replace(was, tm)
        git(o, 'reset', '-q')
        os.remove(o / 'unjudged.txt')
    assert p.returncode == 1 and 'nothing was judged, run it again' in p.stderr and '-ProseOk' not in p.stderr, p.stderr


@pytest.mark.real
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


@pytest.mark.real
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
    git(o, 'rm', '-q', 'g1.txt')   # git add refuses a git rm'd name: the group is committed all the same
    (o / 'g2.txt').write_text('g2 again\n')
    assert wt(module_kit, outer, 'commit', '-Dir', o, '-Message', 'chore: one out', '-Paths', 'g1.txt,g2.txt').returncode == 0
    assert git(o, 'show', '--name-only', '--format=', 'HEAD').stdout.split() == ['g1.txt', 'g2.txt']
    (o / 'g2.txt').write_text('staged\n')
    git(o, 'add', 'g2.txt')
    (o / 'g3').mkdir()
    git(o / 'g3', 'init', '-q')   # a repo with no commit: git add -A stops there and stages nothing
    bad = wt(module_kit, outer, 'commit', '-Dir', o, '-Message', 'chore: half')
    assert bad.returncode and 'git add failed, nothing committed' in bad.out + bad.stderr and git(o, 'log', '-1', '--format=%s').stdout.strip() == 'chore: one out'
    (o / 'g3').rename(o.parent / 'g3')
    with open(o / '.git' / 'info' / 'exclude', 'a') as fh:   # an exclude that names a git-ignored folder: git add stages all and still exits 1
        fh.write('\nign/\n')
    (o / 'ign').mkdir()
    (o / 'ign' / 'x.txt').write_text('x\n')
    (o / 'g2.txt').write_text('beside it\n')
    from crafty.lib import wt as W
    skip = [':(exclude,glob)ign/**']
    assert W.git(str(o), 'add', '-A', '--', '.', *skip).code == 1 and W._all_staged(str(o), skip)
    git(o, 'reset', '-q')
    assert not W._all_staged(str(o), skip)
    git(o, 'checkout', '-q', '--', 'g2.txt')


def test_a_cut_commit_is_repeated_with_its_flags():
    from argparse import Namespace
    from crafty.lib.wt import _again
    o = Namespace(**dict.fromkeys(('spec', 'scope_ok', 'prose_ok', 'exact_pick', 'decision', 'conflicts', 'next', 'message'), ''), message_file='m.txt', no_stage=False, allow_empty=True)
    assert _again(o, ['a.py', 'b c.py'], 'fix: it\n\n- why') == ' -Paths "a.py,b c.py" -MessageFile "m.txt" -AllowEmpty (fix: it)'


@pytest.mark.smoke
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


@pytest.mark.real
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


@pytest.mark.real
def test_precommit_strict(module_kit, outer, monkeypatch):
    line = kitfn('crafty.lib.process_gates', 'precommit_strict_line')
    flag = kitfn('crafty.lib.process_gates', 'supervise_flags_precommit_strict')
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


@pytest.fixture(scope='module')
def worktrees(module_kit, outer):
    """a, ab, c-1, c-2 worktrees of outer under <git>/wt, branched from a commit that tracks stray.txt (alone or after the commit checks)."""
    git(outer / 'outer', 'add', '-A')
    git(outer / 'outer', 'commit', '-q', '--allow-empty', '-m', 'worktrees base')
    for n in ('a', 'ab', 'c-1', 'c-2'):
        git(outer / 'outer', 'worktree', 'add', '-q', '-b', n, str(outer / 'wt' / f'{n}-outer'), check=False)
    return outer


@pytest.mark.real
def test_wt_remove_name(module_kit, worktrees, monkeypatch):
    r = worktrees
    bad = [wt(module_kit, r, 'remove', *a, '-Force', cwd=r / 'outer').returncode for a in ([], ['-Dir', r / 'outer'], ['-Name', 'zz'], ['-Name', 'c'])]
    code = wt(module_kit, r, 'remove', '-Name', 'a', cwd=r / 'outer').returncode
    assert 0 not in bad and code == 0 and not (r / 'wt' / 'a-outer').exists()
    assert all((r / 'wt' / f'{n}-outer').exists() for n in ('ab', 'c-1', 'c-2')) and (r / 'outer' / '.git').exists()
    from pathlib import Path
    ix = Path((r / 'wt' / 'ab-outer' / '.git').read_text().split(':', 1)[1].strip()) / 'index'
    kept = ix.read_bytes()
    ix.write_bytes(b'no index')
    blind = wt(module_kit, r, 'remove', '-Name', 'ab', cwd=r / 'outer')
    assert blind.returncode and 'git gave no status' in ' '.join(blind.out.split()) and (r / 'wt' / 'ab-outer').exists()
    ix.write_bytes(kept)
    from _kit import paths
    monkeypatch.delenv('CLAUDE_RUNTIME', raising=False)   # the child's runtime: <kit>/.runtime
    beat = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')   # _remove: a live_claims row refuses all but its own session
    set_json(osp.join(paths.kit_path('board', create=True, kit=str(module_kit)), 'k9-s.json'),
             {'agent': 'k9', 'session': 'k9-s', 'run': 'kitty-9', 'status': 'working', 'beat': beat, 'joined': beat, 'worktrees': [str(r / 'wt' / 'c-2-outer')]})
    other, own = (wt(module_kit, r, 'remove', '-Dir', r / 'wt' / 'c-2-outer', *a, cwd=r / 'outer') for a in ([], ['-Session', 'k9-s']))
    assert other.returncode and 'claimed by live board agent k9' in ' '.join(other.out.split()) and own.returncode == 0 and not (r / 'wt' / 'c-2-outer').exists(), (other.out, own.out)
    from _kit.proc import holder   # a shared host process: -Session only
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
    if hp['holderPid']:   # a row guessed crashed holds while its session's process runs
        git(r / 'outer', 'worktree', 'add', '-q', '-b', 'h3', str(r / 'wt' / 'h3'), check=False)
        set_json(osp.join(bd, 'k7-s.json'), dict(hp, agent='k7', session='k7-s', status='left', crashed=beat, beat=beat, joined=beat, worktrees=[str(r / 'wt' / 'h3')]))
        quiet, mine = (wt(module_kit, r, 'remove', '-Dir', r / 'wt' / 'h3', *a, cwd=r / 'outer') for a in ([], ['-Session', 'k7-s']))
        assert quiet.returncode and 'agent k7' in ' '.join(quiet.out.split()) and mine.returncode == 0, (quiet.out, mine.out)
    left = r / 'wt' / 'half'   # a folder no repo lists: its claim holds it too
    left.mkdir()
    set_json(osp.join(bd, 'k6-s.json'), {'agent': 'k6', 'session': 'k6-s', 'status': 'working', 'beat': beat, 'joined': beat, 'worktrees': [str(left)]})
    other = wt(module_kit, r, 'remove', '-Dir', left, cwd=r / 'outer')
    assert other.returncode and 'agent k6' in ' '.join(other.out.split()) and left.exists(), other.out
    own = wt(module_kit, r, 'remove', '-Dir', left, '-Session', 'k6-s', cwd=r / 'outer')
    assert own.returncode == 0 and not left.exists(), own.out


@pytest.mark.real
def test_wt_remove_unexpanded(module_kit, worktrees):
    p = wt(module_kit, worktrees, 'remove', '-Dir', f'{worktrees}/$n')
    assert p.returncode and re.search(r'unexpanded variable \(\$n\)', p.out)


def _git_dir(w):
    return git(w, 'rev-parse', '--absolute-git-dir').stdout.strip()


@pytest.mark.real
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


@pytest.mark.real
def test_wt_remove_keeps_a_loose_commit(module_kit, worktrees):
    r, d = worktrees, worktrees / 'wt' / 'loose'
    git(r / 'outer', 'worktree', 'add', '-q', '--detach', str(d), 'HEAD')
    git(d, 'commit', '-q', '--allow-empty', '-m', 'loose')
    sha = git(d, 'rev-parse', 'HEAD').stdout.strip()
    p = wt(module_kit, r, 'remove', '-Dir', d, '-Force')
    assert p.returncode == 0 and not d.exists() and f'refs/kit/tips/loose-{sha[:12]}' in p.out
    assert git(r / 'outer', 'rev-parse', f'refs/kit/tips/loose-{sha[:12]}').stdout.strip() == sha
    from crafty.lib import wt_pool as P
    new = r / 'unborn'
    git(r, 'init', '-q', str(new))
    assert P.keep_tip(str(new), 'x') == ''   # no commit yet: nothing to keep, nothing to refuse
    (new / '.git' / 'HEAD').write_text('a' * 40 + '\n')
    with pytest.raises(P.WtError):   # a loose commit git cannot read is not "nothing lost"
        P.keep_tip(str(new), 'x')


@pytest.mark.real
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


@pytest.mark.real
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


@pytest.mark.real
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


@pytest.mark.real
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
    from types import SimpleNamespace as NS   # over sync.maxCommits: refused, at it: synced
    from crafty.lib import wt as W
    o3 = tmp_path / 'o3'   # another's commit on the branch: refused, never overwritten
    git(tmp_path, 'clone', '-q', '-b', 'f', str(bare), str(o3))
    (o3 / 'x.txt').write_text('x\n')
    save_git_repo(o3, 'theirs on f')
    git(o3, 'push', '-q', 'origin', 'f')
    (g / 'f.txt').write_text('f2\n')
    save_git_repo(g, 'mine 2')
    assert crafty(module_kit, 'wt', 'push', '-Dir', g).returncode and git(bare, 'log', '-1', '--format=%s', 'f').stdout.strip() == 'theirs on f'
    git(g, 'fetch', '-q')   # the branch cut anew: refused until its owner has looked (the two resets), then it pushes
    git(g, 'checkout', '-q', '-B', 'f', 'origin/main')
    git(g, 'cherry-pick', '-x', 'origin/main..origin/f')
    seen, mine = (git(g, 'rev-parse', r).stdout.strip() for r in ('origin/f', 'HEAD'))
    no = crafty(module_kit, 'wt', 'push', '-Dir', g)
    assert no.returncode and all(w in no.out + no.stderr for w in (f'HEAD..{seen[:12]}', f'reset --keep {seen[:12]}', f'reset --keep {mine[:12]}')), no.out + no.stderr
    git(g, 'reset', '-q', '--keep', seen)
    git(g, 'reset', '-q', '--keep', mine)
    assert crafty(module_kit, 'wt', 'push', '-Dir', g).returncode == 0 and git(bare, 'rev-parse', 'f').stdout == git(g, 'rev-parse', 'f').stdout
    git(g, 'reset', '-q', '--hard', 'HEAD~1')
    with pytest.MonkeyPatch.context() as mp:   # git cannot count: refused, never pushed as up to date
        mp.setattr(W, 'behind', lambda *a: None)
        with pytest.raises(W.WtError, match='cannot compare'):
            W._push(NS(dir=str(g), agent=''))
    (g / 'm9.txt').write_text('m\n')
    git(g, 'checkout', '-q', '-B', 'tmp', 'origin/main')
    save_git_repo(g, 'theirs 9')
    git(g, 'push', '-q', 'origin', 'HEAD:main')
    git(g, 'checkout', '-q', 'f')
    head0 = git(g, 'rev-parse', 'HEAD').stdout
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv('KIT_PARAM_SYNC_MAXCOMMITS', '0')
        with pytest.raises(W.WtError, match=r'wt sync refused: 1 commits'):
            W._sync(NS(dir=str(g), agent='', mrs=''))
        assert git(g, 'rev-parse', 'HEAD').stdout == head0
        mp.setenv('KIT_PARAM_SYNC_MAXCOMMITS', '1')
        (g / 'm0.txt').write_text('mine\n')   # a tracked edit rides along (patch, never stash): no WIP commit lint could refuse
        W._sync(NS(dir=str(g), agent='', mrs=''))
        assert git(g, 'rev-parse', 'HEAD').stdout != head0 and (g / 'm0.txt').read_text() == 'mine\n' and 'm0.txt' in git(g, 'diff', '--cached', '--name-only').stdout
        W.set_meta(str(g), 'carry', 'old.patch')
        with pytest.raises(W.WtError, match='earlier carry old.patch'):   # a carry not restored is never overwritten
            W._sync(NS(dir=str(g), agent='', mrs=''))
        (g / 'm0.txt').write_text('of the first\n')   # edits put aside on f, then the slot is on another branch: they never land there, and their patch stays
        git(g, 'add', '-u')
        pf = W.P.save_wip_patch(str(g), 'f', 'wt sync')[1]
        W.set_meta(str(g), 'carry', pf)
        git(g, 'checkout', '-q', '-b', 'next', 'origin/main')
        was = (g / 'm0.txt').read_text()
        W._sync(NS(dir=str(g), agent='', mrs=''))
        assert (g / 'm0.txt').read_text() == was and osp.exists(pf) and not W.meta(str(g), 'carry')
        W.set_meta(str(g), 'carry', pf)
        (g / 'm0.txt').write_text('of the next\n')   # nor do they block the next agent's own edits
        W._sync(NS(dir=str(g), agent='', mrs=''))
        assert (g / 'm0.txt').read_text() == 'of the next\n' and osp.exists(pf)
        git(g, 'checkout', '-q', '-f', 'f')
        W.set_meta(str(g), 'carry', pf)
        W._sync(NS(dir=str(g), agent='', mrs=''))   # back on their own branch: restored
        assert (g / 'm0.txt').read_text() == 'of the first\n' and not osp.exists(pf)
        W.P.del_meta(str(g), 'carry')   # a carry that clashed: refused while its markers remain, never re-applied
        W.set_meta(str(g), 'carry-clash', 'c.patch')
        (g / 'm0.txt').write_text('<<<<<<< a\nx\n=======\ny\n>>>>>>> b\n')
        with pytest.raises(W.WtError, match='clashed on the last sync'):
            W._sync(NS(dir=str(g), agent='', mrs=''))
        (g / 'm0.txt').write_text('fixed\n')
        W._sync(NS(dir=str(g), agent='', mrs=''))   # markers fixed: the record goes, the sync carries the edit
        assert not ''.join(W.meta(str(g), 'carry-clash')).strip() and (g / 'm0.txt').read_text() == 'fixed\n'
        o2 = tmp_path / 'o2'   # upstream edits the carried file: a real 3-way clash records the kept patch
        git(tmp_path, 'clone', '-q', str(bare), str(o2), check=False)
        git(o2, 'checkout', '-q', '-B', 'w', 'origin/main')
        (o2 / 'm0.txt').write_text('theirs\n')
        save_git_repo(o2, 'theirs m0')
        git(o2, 'push', '-q', 'origin', 'HEAD:main')
        assert W._sync(NS(dir=str(g), agent='', mrs='')) == 1
        assert osp.exists(''.join(W.meta(str(g), 'carry-clash')).strip())


@pytest.mark.real
def test_wt_commit_takes_only_a_scope_word_the_mr_gate_takes(module_kit, outer, tmp_path):
    r = tmp_path / 'app'
    git(tmp_path, 'init', '-q', '-b', 'feat/x', str(r))
    git(r, 'commit', '-q', '--allow-empty', '-m', 'init')
    (r / '.git' / 'claude-scope').write_text('a/**\n')
    (r / 'b.txt').write_text('b\n')

    def word(item):
        p = entry(module_kit, 'bossy', 'decide', 'record', '-Gate', 'scope', '-Item', item, '-Question', 'q', '-Answer', 'yes', '-Source', 'chat', '-NoPublish')
        return re.search(r'dec-[\w-]+', p.out)[0]
    commit = lambda i: wt(module_kit, outer, 'commit', '-Dir', r, '-Message', 'feat: b', '-ScopeOk', i)
    other = word('S34')   # filed on a spec item: the MR gate refuses it
    p = commit(other)
    assert p.returncode != 0 and f'{other} does not count for feat/x' in re.sub(r'\s+', ' ', p.out), p.out
    p = commit(word('feat/x'))
    assert p.returncode == 0, p.out


@pytest.mark.real
def test_wt_commit_refused_or_undone_leaves_no_trace(module_kit, outer, tmp_path):
    """A commit a hook refuses leaves the untracked files untracked and what the caller staged staged; one a hook undid is a failure, never exit 0;
    a message of several lines is one commit."""
    r = tmp_path / 'left'
    git(tmp_path, 'init', '-q', '-b', 'main', str(r))
    (r / 'a.txt').write_text('a\n')
    save_git_repo(r, 'chore: base')
    hk = tmp_path / 'hooks'
    hk.mkdir()
    git(r, 'config', 'core.hooksPath', str(hk))
    (r / 'mine.txt').write_text('m\n')
    git(r, 'add', 'mine.txt')
    (r / 'a.txt').write_text('a2\n')
    (r / 'old').mkdir()
    (r / 'old' / 'left [1] \u00e9.txt').write_text('l\n')
    state = lambda: git(r, '-c', 'core.quotepath=false', 'status', '--porcelain', '-uall').stdout.splitlines()
    new = [x for x in state() if x[:2] in ('??', 'A ')]
    (hk / 'pre-commit').write_text('#!/bin/sh\nexit 1\n', newline='\n')
    (hk / 'pre-commit').chmod(0o755)
    commit = lambda *a: wt(module_kit, outer, 'commit', '-Dir', r, *a, '-Message', 'fix: two lines\n\n- the body')
    for a in ((), ('-Paths', 'a.txt,old')):
        p = commit(*a)
        assert p.returncode and [x for x in state() if x[:2] in ('??', 'A ')] == new, p.out
    (hk / 'pre-commit').unlink()
    (hk / 'post-commit').write_text('#!/bin/sh\ngit reset -q --soft HEAD~1\n', newline='\n')
    (hk / 'post-commit').chmod(0o755)
    p = commit()
    assert p.returncode and 'git commit exited 0 and HEAD is still' in p.out + p.stderr
    (hk / 'post-commit').unlink()
    assert commit().returncode == 0 and git(r, 'log', '-1', '--format=%B').stdout.strip() == 'fix: two lines\n\n- the body' and not state()


def test_wt_a_timed_out_lookup_is_no_missing_word(monkeypatch):
    from types import SimpleNamespace as NS
    from crafty.lib import wt as W
    monkeypatch.setattr(W, 'kit_cmd', lambda *a, **k: NS(code=-1, out='', err='', timed_out=True))
    with pytest.raises(W.WtError, match='timed out, run again'):
        W._decide('-Gate', 'scope')
