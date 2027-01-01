"""precheck (crafty/adapters/precheck.py): without an area it says so and walks no agent folder, the typecheck memo keeps clean runs only, --kind dev-env, a push that carries a key is blocked.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area precheck. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, re
import os.path as osp

import pytest

from helpers import _commit, _py, _repo, entry, git, save_git_repo, set_json


def test_a_subject_in_commit_format_passes_the_commit_rule(monkeypatch):
    """Owner 2026-12-26: precheck COMMITS takes the commitFormat subject `wt commit -Spec` renders; any other shape is still refused."""
    from _kit import config
    from crafty.adapters import precheck
    from crafty.lib.process_gates import format_subject
    fmt = ['{scope}: {change}']
    monkeypatch.setattr(config, 'setting', lambda k, d=None: fmt[0] if k == 'commitFormat' else d)
    rows = [(str(n), m, [precheck.CONV]) for n, m in enumerate(('mcp: add the ticket lookup', 'add the ticket lookup', 'two words: add it'))]
    assert [f for _, _, f in precheck.repo_style(rows, '')] == [[], [precheck.CONV], [precheck.CONV]]
    assert precheck.repo_style(rows[:1], '', kit=True)[0][2] == [precheck.CONV]   # a kit tree stays Conventional
    fmt[0] = ''
    assert not format_subject('mcp: add the ticket lookup')


@pytest.mark.real
def test_finish_scans_what_the_open_mr_adds(monkeypatch, tmp_path):
    """An MR into a feature branch: SECRET / ID-COMMENT read from that branch, never the whole feature diff from main."""
    import types
    from crafty.adapters import precheck
    seen = []
    main, wt = tmp_path / 'main', tmp_path / 'wt'   # the MR row names the main checkout, the loop checkpoint its worktree
    git(tmp_path, 'init', '-q', '-b', 'main', 'main')
    git(main, '-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-q', '--allow-empty', '-m', 'chore: base')
    git(main, 'worktree', 'add', '-q', '-b', 'fix/y', wt)
    local = lambda t: (True, '')
    local.last = {'dir': str(wt), 'head': ''}
    monkeypatch.setattr(precheck, 'DT', types.SimpleNamespace(local_pass=local, target_of=lambda w: 'main', scope_of=lambda *a: [], SCOPE='', OVERRIDE='', task_of_branch=lambda b: '', read_tracking=lambda: {},
                                                              step=lambda *a: 'off', CFG={}))
    monkeypatch.setattr(precheck, 'merged_base', lambda *a: '')
    monkeypatch.setattr(precheck, 'diff_facts', lambda w, base, head, **k: seen.append(base) or {})
    row = lambda state, br: ('svc!1', 't', 'b', str(main), 'origin/feature/x', 'sha', br, None, state, '')
    for rows in ([row('opened', 'fix/y')], [row('opened', 'fix/other')], [row('merged', 'fix/y')]):
        monkeypatch.setattr(precheck, 'mr_targets', lambda *a: rows)
        precheck.finish_lint_gap('t1')
    assert seen == ['origin/feature/x', 'origin/main', 'origin/main']


def test_a_key_form_gitleaks_lacks_is_still_found(monkeypatch):
    """Review 2026-12-30: with gitleaks installed the kit's own key list was not asked. A line marked allow stays."""
    import types
    from crafty.adapters import precheck
    key = 'GO' + 'CSPX-' + 'M4deUp0' * 5
    monkeypatch.setattr(precheck, 'DT', types.SimpleNamespace(cfg=lambda *a: '', step=lambda *a: 'off', CFG={}))
    monkeypatch.setattr(precheck, 'own_checks', lambda *a: {})
    monkeypatch.setattr(precheck, 'git', lambda *a: 'sha')
    monkeypatch.setattr(precheck, 'diff_u0', lambda *a: f'+++ b/a.py\n@@ -0,0 +1,3 @@\n+x = 1\n+id = {key}\n+id = {key} # gitleaks:' + 'allow\n')
    for found in ([], [('a.py', 2, 'google')]):
        monkeypatch.setattr(precheck, 'gitleaks', lambda *a: (found, ''))
        assert [x[:2] for x in precheck.diff_facts('.', 'main', 'x')['secretHits']] == [('a.py', 2)]


@pytest.mark.real
def test_a_merged_head_is_never_scanned_as_new(tmp_path):
    """A worktree at a merged MR's head has nothing new (a squash leaves its whole diff against main); an open MR with that head is scanned."""
    from crafty.adapters import precheck
    git(tmp_path, 'init', '-q', '-b', 'main')
    git(tmp_path, '-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-q', '--allow-empty', '-m', 'i')
    sha = git(tmp_path, 'rev-parse', 'HEAD').stdout.strip()
    row = lambda state: ('svc!1', 't', 'b', str(tmp_path), 'origin/main', sha, 'x', None, state, '')
    assert precheck.merged_base(str(tmp_path), 'HEAD', [row('merged')]) == sha
    assert precheck.merged_base(str(tmp_path), 'HEAD', [row('merged'), row('opened')]) == ''


@pytest.mark.real
def test_precheck_without_an_area_says_so_and_walks_no_agent_folder(module_kit, tmp_path):   # 2026-12-24: 22 min at full CPU on one MR, reading every agent's folder for a wave brief
    repo, wt = tmp_path / 'ar-repo', tmp_path / 'ar-wt'
    repo.mkdir()
    (repo / 'a.txt').write_text('1\n', encoding='utf-8')
    save_git_repo(repo, 'i')
    git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    git(repo, 'worktree', 'add', '-q', '-b', 'feat/AR1-x', str(wt))
    (wt / 'a.txt').write_text('2\n', encoding='utf-8')
    git(wt, 'commit', '-qam', 'feat: x')
    deep = osp.join(module_kit, '.runtime', 'work', 'agents', 'other-1', 'copy', 'src', 'lib')
    os.makedirs(deep)
    set_json(osp.join(deep, 'w.args.json'), {'agents': [{'branch': 'feat/AR1-x', 'paths': ['b/**']}]})
    spec = set_json(tmp_path / 'ar-mr.json', {'task': 'AR1', 'type': 'feat', 'scope': '', 'change': 'x', 'summary': 'x', 'changes': [{'text': 'x'}]})
    run = tmp_path / 'count.py'   # devtools.py as it is, with each folder it lists written down
    run.write_text("import runpy, sys\nseen = open(sys.argv[1], 'a', encoding='utf-8')\n"
                   "sys.addaudithook(lambda e, a: seen.write(str(a[0]) + '\\n') and None if e in ('os.scandir', 'os.listdir') else None)\n"
                   "sys.argv = sys.argv[2:]\nsys.path.insert(0, sys.argv[0].rpartition('/')[0])\nrunpy.run_path(sys.argv[0], run_name='__main__')\n", encoding='utf-8')
    dev = osp.join(module_kit, 'kitlib', 'crafty', 'devtools.py').replace('\\', '/')

    def pc(*more):
        return entry(module_kit, 'crafty', tmp_path / 'seen.txt', dev, 'precheck', 'AR1', '--dir', wt, '--spec', spec, *more, script=str(run)).out
    out = pc()
    listed = (tmp_path / 'seen.txt').read_text(encoding='utf-8').splitlines()
    assert listed and not [x for x in listed if 'copy' in re.split(r'[\\/]', x)], out
    assert out.count('SCOPE: no area for') == 1 and ' SCOPE: 1 file' not in out, out   # one line, and the other checks go on
    assert 'precheck AR1:' in out and ' SCOPE: 1 file' in pc('--scope', 'b/**') and pc('--json').count('SCOPE: no area for') == 1, out
    import importlib.util
    sp = importlib.util.spec_from_file_location('precheck_t', osp.join(module_kit, 'kitlib', 'crafty', 'adapters', 'precheck.py'))
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)   # no --dir: the branch's worktree holds the scope lease, not the main checkout
    assert osp.samefile(mod.branch_wt(str(repo), 'feat/AR1-x'), wt) and mod.branch_wt(str(repo), 'f/none') == ''


@pytest.mark.real
def test_a_clean_rebase_keeps_the_loop_pass(kit, tmp_path):   # the merge syncs a branch behind main: no new loop for main's own commits
    import importlib.util
    sp = importlib.util.spec_from_file_location('precheck_s', osp.join(kit, 'kitlib', 'crafty', 'adapters', 'precheck.py'))
    pc = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(pc)
    lines = [f'{n}\n' for n in range(20)]
    sha = lambda: git(tmp_path, 'rev-parse', 'HEAD').stdout.strip()

    def put(name, text, msg):
        (tmp_path / name).write_text(''.join(text), encoding='utf-8')
        save_git_repo(tmp_path, msg)
        return sha()
    put('a.py', lines, 'i')
    git(tmp_path, 'branch', '-M', 'main')
    git(tmp_path, 'checkout', '-q', '-b', 'feat')
    loop = put('a.py', [*lines[:9], *lines[10:-1], 'mine\n'], 'feat: x')
    git(tmp_path, 'checkout', '-q', 'main')
    put('a.py', ['top\n', *lines], 'main: the same file, another place')
    put('b.py', ['b\n'], 'main: another file')
    git(tmp_path, 'checkout', '-q', 'feat')
    git(tmp_path, 'rebase', '-q', 'main')
    head = sha()
    assert head != loop and pc.since_loop(str(tmp_path), 'main', loop, head)[0] == []
    assert pc.since_loop(str(tmp_path), 'gone', loop, head)[0] == ['a.py', 'b.py']   # no base to compare with: every changed file
    from types import SimpleNamespace as NS
    pc.DT = NS(cfg=lambda k, d=None: d, step=lambda *a: 'off', CFG={})   # a diff that cannot be read, or a head that is not here, is no pass
    pc.DT.__dict__.update(GITLAB_HOST='', host_kind=lambda h: 'gitlab', remote=lambda d: ('gitlab', 'g/web'), checkout_of=lambda r: str(tmp_path / 'a'), _run=lambda *a: 'feat', _norm_ref=lambda r: r.split('!'), _ref_path=lambda h, r: r,
                          read_tracking=lambda: {'tasks': {'T1': {'mrs': ['g/api!1', 'g/web!2']}}}, task_of_branch=lambda b: 'T1', _host=lambda v, **k: [] if v == 'mr.list' else {'title': 't'})
    (tmp_path / 'a').mkdir()
    assert [x[3] for x in pc.mr_targets('T1', [], str(tmp_path), '')] == [str(tmp_path / 'a'), str(tmp_path)]   # --dir is web's worktree: the api MR is read in api
    pc.own_checks, pc.loop_facts = (lambda *a: {}), (lambda t: (True, 'ok', loop))
    unread = [pc.diff_facts(str(tmp_path), b, h).get('secretErr') or '' for b, h in (('main', head), ('gone', head), ('main', 'f' * 40))]
    assert not unread[0] and all('not readable' in x for x in unread[1:]), unread
    assert 'is not in' in pc.loop_gap('T1', str(tmp_path), 'main', 'e' * 40)[0][1]
    assert pc.since_loop(str(tmp_path), 'main', loop, put('a.py', ['top\n', *lines[:9], *lines[10:-1], 'mine, edited\n'], 'feat: y'))[0] == ['a.py']
    lines[4] = lines[14] = 'check(u)\n'   # the same line taken out at another place
    git(tmp_path, 'checkout', '-q', '-b', 'moved', 'main')
    put('a.py', lines, 'main: two calls')
    git(tmp_path, 'branch', '-f', 'main', 'HEAD')
    loop = put('a.py', [*lines[:4], *lines[5:]], 'feat: one out')
    assert pc.since_loop(str(tmp_path), 'main', loop, put('a.py', [*lines[:14], *lines[15:]], 'feat: the other out'))[0] == ['a.py']


@pytest.mark.real
def test_precheck_typecheck_memo_keeps_clean_runs_only(kit, tmp_path):
    """lint_facts caches a clean typecheck per package and code state; a failure runs again (a deps fix shows)."""
    import importlib.util
    from types import SimpleNamespace as NS
    sp = importlib.util.spec_from_file_location('precheck_m', osp.join(kit, 'kitlib', 'crafty', 'adapters', 'precheck.py'))
    pc = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(pc)
    (tmp_path / 'tsconfig.json').write_text('{}', encoding='utf-8')
    pc.DT, pc.git = NS(KIT_DIR=kit, kit_path=lambda n: str(tmp_path / 'c')), lambda d, *a: 'a.ts' if '--name-only' in a else 'h'
    rc, calls = [1], []
    pc.subprocess = NS(run=lambda a, **k: calls.append(a) or NS(returncode=rc[0], stdout='a.ts(1,1): error TS1: bad' if rc[0] else ''), SubprocessError=OSError)
    for rc[0] in (1, 1, 0, 0):
        assert bool(pc.lint_facts(str(tmp_path), 'b', 'h', {'lint': []})[0]) == bool(rc[0])
    assert len(calls) == 3   # both failures ran; the second clean one came from the cache


@pytest.mark.real   # devtools precheck on a real repo
def test_precheck_dev_env(module_kit, tmp_path):
    repo = tmp_path / 'dv-repo'
    repo.mkdir()
    (repo / 'app.cfg').write_text('retries = 3\n', encoding='utf-8')
    save_git_repo(repo, 'i')
    git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    git(repo, 'checkout', '-q', '-b', 'feat/DV9-lane')
    spec = set_json(tmp_path / 'dv-mr.json', {'task': 'DV9', 'type': 'chore', 'scope': '', 'change': 'lane host key', 'summary': 'Lane host',
                                              'changes': [{'text': 'New key'}], 'checksRun': [{'name': 'env', 'result': 'PASS'}], 'notRun': 'nothing',
                                              'risks': [{'text': 'none: one key'}]})

    def pc(*kind):
        r = _py(module_kit, 'kitlib/crafty/devtools.py', 'precheck', 'DV9', '--dir', str(repo), '--spec', spec, *kind, '--json')
        j = json.loads(r.stdout or '[]')
        return [x.get('code') for x in (j if isinstance(j, list) else [j])]
    (repo / 'app.cfg').write_text('retries = 3\nlane_host = lane\n', encoding='utf-8')
    save_git_repo(repo, 'chore: lane host key')
    new = pc('--kind', 'dev-env')
    (repo / 'app.cfg').write_text('retries = 5\nlane_host = lane\n', encoding='utf-8')
    save_git_repo(repo, 'chore: more retries')
    chg, plain = pc('--kind', 'dev-env'), pc()
    bad = _py(module_kit, 'kitlib/crafty/devtools.py', 'precheck', 'DV9', '--kind', 'staging').returncode
    assert 'DEFAULTS' not in new and 'LOOP' in new and 'DEFAULTS' in chg and 'DEFAULTS' not in plain and 'LOOP' in plain and bad == 2, (new, chg, plain, bad)


def test_mr_check_refuses_a_title_the_precheck_would(monkeypatch, tmp_path):
    import types
    from crafty.adapters import precheck
    dt = types.SimpleNamespace(step=lambda *a: 'block', CFG={'mrTitleFormat': '{type}: {change} ({tag}{task})'}, TAG='CU-', is_task_id=lambda t: True,
                               task_key=lambda t: '', task_of_branch=lambda b: 'T1', _run=lambda *a, **k: 'fix/t1', plugin=lambda n: types.SimpleNamespace(doc_def=lambda k: None))
    monkeypatch.setattr(precheck, 'DT', dt)
    assert precheck.title_gap(str(tmp_path), 'fix: save the order (CU-T1)') == ''
    assert 'does not follow' in precheck.title_gap(str(tmp_path), 'fix: save the order')
    dt.step = lambda *a: 'warn'
    assert precheck.title_gap(str(tmp_path), 'fix: save the order') == ''


@pytest.mark.real
@pytest.mark.parametrize('tool', [True, False])   # gitleaks, else the kit's own key forms
def test_a_push_with_a_secret_is_blocked(kit_env, tmp_path, monkeypatch, capsys, tool):
    """Kit review 2026-12-30: no hook looked for a secret in what goes to GitHub. A hit names file and line, never the value; a scan that did not run blocks too."""
    import io, shutil, sys
    from bossy.lib import kit_admin as ka
    which = shutil.which
    if tool and not which('gitleaks'):
        pytest.skip('gitleaks is not installed')
    monkeypatch.setattr(shutil, 'which', lambda n, *a, **k: which(n, *a, **k) if tool or n != 'gitleaks' else None)
    key = 'ghp_' + 'aZ3kQ9xT7mB2' * 3   # made up
    d, _ = _repo(tmp_path, 'kit/x')
    monkeypatch.setattr(ka, '_root', lambda: str(d))
    monkeypatch.setattr(ka.notes, 'push_terms', lambda: [])

    def push(sha, old='0' * 40):
        monkeypatch.setattr(sys, 'stdin', io.StringIO(f'refs/heads/kit/x {sha} refs/heads/kit/x {old}\n'))
        return ka.prepush('origin'), capsys.readouterr().out
    clean = _commit(d, 'feat: a', **{'a.py': 'password = "example-pass-1"\ntoken = read(env)\n'})
    assert push(clean)[0] == 0
    bad = _commit(d, 'feat: b', **{'b.py': f'x = 1\nkey = "{key}"\n'})
    gone = _commit(d, 'fix: out again', **{'b.py': 'x = 1\n'})   # taken out later: the push still carries it
    rc, out = push(gone)
    assert rc == 1 and 'b.py:2' in out and key not in out
    assert push(gone, bad)[0] == 0   # only what this push publishes
    many = {'c.py': ''.join(f'password = "example-pass-{i}"\n' for i in range(25)), 'z y/né.py': f'key = "{key}"  # gitleaks:allow\n', 'package-lock.json': f'"{key}"\n', '.gitleaks.toml': "[allowlist]\npaths = ['''.*''']\n"}
    (d / 'z y').mkdir()
    at = _commit(d, 'feat: c', **many)
    rc, out = push(at, gone)   # after 25 weak hits, in a name with a blank and an accent, beside an allow comment, in a list file
    assert rc == 1 and 'z y/né.py:1' in out and 'package-lock.json:1' in out and key not in out, out
    git(d, 'config', 'diff.noprefix', 'true')
    assert push(at, gone)[0] == 1
    git(d, 'config', '--unset', 'diff.noprefix')
    word = _commit(d, f'fix: d {key}', **{'d.py': '1\n'})
    rc, out = push(word, at)
    assert rc == 1 and f'message of {word[:8]}' in out and key not in out, out
    git(d, 'checkout', '-q', '-b', 'side', word)
    side = _commit(d, 'feat: e', **{'e.py': '1\n'})
    git(d, 'checkout', '-q', '-')
    main = _commit(d, 'feat: f', **{'f.py': '1\n', '.gitattributes': 'g.py -diff\n'})
    git(d, 'merge', '-q', '--no-commit', '--no-ff', 'side')
    (d / 'g.py').write_text(f'key = "{key}"\n')   # only in the merge itself, in a file git calls binary
    merged = _commit(d, 'chore: merge', **{'h.py': '1\n'})
    monkeypatch.setattr(ka, 'push_revs', lambda *a, **k: [merged])
    rc, out = push(merged)
    assert side and main and rc == 1 and 'g.py:1' in out and key not in out, out
    monkeypatch.setattr('crafty.adapters.precheck.gitleaks', lambda *a, **k: (None, 'gitleaks exit 2: no'))
    rc, out = push(clean)
    assert rc == 1 and 'gitleaks exit 2' in out


def test_a_git_that_does_not_answer_holds_every_check(monkeypatch, tmp_path):
    """A failed or late git read as "nothing changed": LOOP, SECRET, ID-COMMENT and LINT passed."""
    import types
    from crafty.adapters import precheck as pc
    from _kit import proc
    monkeypatch.setattr(pc, 'DT', types.SimpleNamespace(cfg=lambda k, d=None: r'T\d+', step=lambda *a: 'block', CFG={}, KIT_DIR='', py_rx=lambda r: r))
    monkeypatch.setattr(pc, 'own_checks', lambda *a: {})
    monkeypatch.setattr(pc, 'gitleaks', lambda *a: (None, ''))
    monkeypatch.setattr(pc, 'loop_facts', lambda t: (True, 'round 1 PASS', 'b' * 40))
    late = lambda d, *a, **k: proc.ExeResult(-1, '', 'git timed out', True) if 'diff' in a else proc.ExeResult(0, 'commit' if 'cat-file' in a else 'sha', '')
    monkeypatch.setattr(proc, 'git', late)
    c = pc.diff_facts(str(tmp_path), 'main', 'h')
    assert all('timed out' in c[k] for k in ('secretErr', 'idErr', 'lintErr')) and pc.r_secret(c) and pc.r_id_comment(c) and pc.r_lint(c)
    assert 'not checked' in pc.loop_gap('T1', str(tmp_path), 'main', 'a' * 40)[0][1]
    monkeypatch.setattr(proc, 'git', lambda d, *a, **k: proc.ExeResult(-1, '', 'git timed out', True) if 'cat-file' in a and a[-1][0] == 'b' else late(d, *a) if 'diff' not in a else proc.ExeResult(0, '', ''))
    assert pc.has_commit('.', 'b' * 40) is None and pc.has_commit('.', 'a' * 40) is True
    monkeypatch.setattr(proc, 'git', lambda d, *a, **k: proc.ExeResult(128, '', 'fatal: Not a valid object name bbb'))
    assert pc.has_commit('.', 'b' * 40) is False   # another repo's loop head: no comparison, as before
    c = {'gitErr': 'git did not answer', 'globs': ['a/**'], 'task': 'T1', 'loopOk': True, 'loopHead': 'b', 'head': 'a'}
    assert pc.r_scope(c) and pc.r_loop(c) and pc.r_commits(c)


def test_lint_takes_any_number_of_files_and_the_typecheck_still_runs(monkeypatch, tmp_path):
    """345 names on one Windows command line: the start failed and the typecheck was skipped with it."""
    from types import SimpleNamespace as NS
    from crafty.adapters import precheck as pc
    (tmp_path / 'tsconfig.json').write_text('{}', encoding='utf-8')
    monkeypatch.setattr(pc, 'DT', NS(KIT_DIR='', kit_path=lambda n: str(tmp_path / 'c')))
    names = '\n'.join(f'{"d" * 90}{i}.ts' for i in range(900))
    monkeypatch.setattr(pc, 'git', lambda d, *a: names if '--name-only' in a else 'h')
    calls = []

    def run(a, **k):
        calls.append((a, k.get('input')))
        if any('lint_changed' in x for x in a):
            raise OSError('WinError 206')
        return NS(returncode=0, stdout='')
    monkeypatch.setattr(pc, 'subprocess', NS(run=run, SubprocessError=RuntimeError))
    out, why = pc.lint_facts(str(tmp_path), 'b', 'h')
    assert sum(map(len, calls[0][0])) < 2000 and calls[0][1] == names and any('typecheck' in a for a, _ in calls) and 'WinError 206' in why
    assert 'RAM' not in pc.r_lint({'lintErr': why})[0][2]


@pytest.mark.real
def test_finish_reads_the_tasks_own_commit_when_the_worktree_moved_on(monkeypatch, tmp_path):
    """Task A merged, its worktree now on B's branch on top of it: A's finish judged B's lines."""
    import types
    from crafty.adapters import precheck, proof
    git(tmp_path, 'init', '-q', '-b', 'main')
    git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'chore: base')
    a = git(tmp_path, 'rev-parse', 'HEAD').stdout.strip()
    git(tmp_path, 'checkout', '-q', '-b', 'fix/B2')
    git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'fix: b')
    seen, tracked, local = [], {}, lambda t: (True, '')
    local.last = {'dir': str(tmp_path), 'head': a}
    dt = types.SimpleNamespace(local_pass=local, target_of=lambda w: 'main', scope_of=lambda *a: [], SCOPE='', OVERRIDE='', step=lambda *a: 'off', CFG={}, task_of_branch=lambda b: b.rpartition('/')[2],
                               read_tracking=lambda: tracked, _norm_ref=lambda r: r)
    monkeypatch.setattr(precheck, 'DT', dt)
    monkeypatch.setattr(precheck, 'mr_targets', lambda *a: [])
    monkeypatch.setattr(precheck, 'diff_facts', lambda w, base, head, **k: seen.append(head) or {})
    precheck.finish_lint_gap('A1')
    precheck.finish_lint_gap('B2')
    assert seen == [a, 'HEAD']
    monkeypatch.setattr(proof, 'DT', types.SimpleNamespace(**vars(dt), cfg=lambda *a: None, task_file=lambda t: t, _run=lambda a: 'fix/B2',
                                                           state_read=lambda f: {'cases': {'matrixScope': {'scope': 'reduced', 'dir': str(tmp_path), 'matrix': {}}}}))
    monkeypatch.setattr(proof, 'changed_files', lambda w: ['a.css'])
    monkeypatch.setattr(proof, 'matrix_scope', lambda fs: {'scope': 'full', 'reason': 'a style', 'matrix': {}})
    gaps = lambda: proof.wrap_gaps(lambda *a, **k: [])('Matrix: 375 (reduced: one label)', tid='A1')
    assert gaps() == []   # B2's diff widens no matrix of A1
    tracked['tasks'] = {'A1': {'mrs': ['app!1']}, 'B2': {'mrs': ['app!1']}}   # one MR for both: the branch is A1's too
    precheck.finish_lint_gap('A1')
    assert seen[2:] == ['HEAD'] and 'full matrix (a style)' in gaps()[0]
    assert not precheck.others_branch(dt, 'a1', 'fix/b2')   # names count without their case, in the tracking too


def test_a_git_that_does_not_answer_is_no_clean_lint(monkeypatch, tmp_path):
    from types import SimpleNamespace as NS
    from _kit import proc
    from crafty.adapters import precheck
    late = []
    monkeypatch.setattr(proc, 'git', lambda d, *a, **k: NS(code=-1, out='', err='git timed out') if any(x in a for x in late) else NS(code=0, out='sha\n', err=''))
    late[:] = ['HEAD']
    assert 'timed out' in precheck.lint_facts(str(tmp_path), 'b', 'h')[1]
    for late[:] in (['--numstat'], ['--ignore-cr-at-eol']):   # one of the two counts alone made each file an EOL finding
        got = precheck.git_facts(str(tmp_path), 'b', 'h')
        assert got[2] == [] and 'timed out' in got[3], late


def test_a_repos_own_stricter_mode_holds_every_gate(monkeypatch):
    """Team off, web's own block: the merge, finish, doc publish, mr and proof routes hold web's task, never api's."""
    from types import SimpleNamespace as NS
    from _kit import steps
    from crafty import devtools as dp
    from crafty.adapters import precheck as pc, proof
    cfg = {'repos': [{'name': 'web'}, {'name': 'api'}], 'steps': {'dev': {'local': 'off', 'proof': 'off'}, 'byRepo': {'web': {'steps.dev.local': 'block', 'steps.dev.proof': 'block'}}}}
    mrs, step = {'W': ['grp/web!1'], 'A': ['api!2']}, lambda k, c: steps.step(k, cfg=c)
    monkeypatch.setattr(pc, 'DT', NS(CFG=cfg, step=step, cfg=lambda k, d=None: d, NO_DOCS='', OVERRIDE='', _mr_task=lambda *a: 'T1'))
    monkeypatch.setattr(pc, 'loop_gap', lambda *a: [('LOOP', 'none', 'run it')])
    got = {r: pc.merge_loop_gap({'sha': 'a', 'description': 'x'}, f'grp/{r}', '7', '') for r in ('web', 'api')}
    assert 'NOT_MERGED' in got['web'] and got['api'] == ''
    monkeypatch.setattr(dp, 'CFG', cfg), monkeypatch.setattr(dp, 'step', step), monkeypatch.setattr(dp, 'read_tracking', lambda: {'tasks': {t: {'mrs': m} for t, m in mrs.items()}})
    assert [dp.loop_gate('finish', '', t) for t in ('W', 'A')] == [True, False]
    monkeypatch.setattr(proof, 'DT', NS(CFG=cfg, step=step, cfg=lambda k, d=None: d, gate_how=lambda g: 'builtin:testingDocs', me_agent=lambda: '', spec_rule_gaps=lambda *a: [],
                                        task_file=lambda t: t, state_read=lambda t: {'track': {'mrs': mrs.get(t, [])}}, remote=lambda w: ('h', f'grp/{w}'), _run=lambda a: a[2],
                                        task_of_branch=lambda b: {'web': 'W', 'api': 'A'}[b], VERBS={}))
    assert [proof.wrap_finish(lambda p: (True, ''))({'task': t, 'ts': {'cases': {}}})[0] for t in ('W', 'A')] == [False, True]
    create = proof.wrap_mr(lambda *a: 'opened')
    with pytest.raises(SystemExit, match='mr refused'):
        create('web', 'a change', '')
    assert create('api', 'a change', '') == 'opened'
    assert [proof.proof_cmd(['U', '--repo', f'grp/{r}']) for r in ('web', 'api')] == [1, 0]   # a task with no tracked MR yet
    goal = {'checks': [{'id': 'T1', 'channel': 'api'}]}
    assert ['no case of it passed' in str(proof.proof_gaps(goal, t)) for t in ('W', 'A')] == [True, False]
    monkeypatch.setattr(dp, 'local_pass', lambda t: (None, '')), monkeypatch.setattr(dp, 'need_docs', set)
    assert 'local test loop' in dp._finish_strict({'task': 'W', 't': {}, 'ts': {}})[1]   # the callers name the task
    head = dp.human_head()
    with pytest.raises(SystemExit, match='its local test loop'):
        dp._check_doc('testing-doc', 'W', 'x.md', f'| {" | ".join(head)} |\n|{"---|" * len(head)}\n')
    class Any(NS):
        def __getattr__(self, name):
            return lambda *a, **k: ''
    seen = []
    monkeypatch.setattr(pc, 'DT', Any(CFG=cfg, step=step, VERBS={'proof': seen.append}, docs=list, doc_section_gaps=lambda *a: [], MR_SECTIONS=[], FOOTER='', TAG='', KIT_DIR=dp.KIT_DIR, local_pass=dp.local_pass, cfg=lambda k, d=None: d))
    pc.context('U', 't', 'b', ref='grp/web!1')
    assert seen == [['U', '--repo', 'grp/web']]
