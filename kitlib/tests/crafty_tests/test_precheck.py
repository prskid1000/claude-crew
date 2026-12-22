"""precheck (crafty/adapters/precheck.py): the brief scope reads paths by branch or task, the typecheck memo keeps clean runs only, --kind dev-env.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area precheck. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, re, subprocess, time
import os.path as osp

import pytest

from helpers import _py, git, save_git_repo, set_json


@pytest.mark.real
def test_precheck_brief_scope_reads_paths_by_branch_or_task(kit, tmp_path):
    """brief_scope takes paths from wave briefs by branch, branches[], an area sub-task's row (spec code + parent) or the task / branch task id; no match gives []."""
    import importlib.util
    (tmp_path / 'b1').mkdir()
    (tmp_path / 'b1' / 'w.args.json').write_text(json.dumps({'agents': [{'branch': 'f/x', 'paths': ['a/**']}, {'branches': ['f/y'], 'paths': ['b/**']}]}), encoding='utf-8')
    sp = importlib.util.spec_from_file_location('precheck_t', osp.join(kit, 'kitlib', 'crafty', 'adapters', 'precheck.py'))
    pc = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(pc)
    (tmp_path / 'b1' / 'v.args.json').write_text(json.dumps({'agents': [{'tasks': ['T7'], 'paths': ['c/**']}]}), encoding='utf-8')
    bs = lambda *a: pc.brief_scope(a[0], str(tmp_path), *a[1:])
    assert bs('f/y') == ['b/**'] and bs('f/z') == [] and bs('') == [] and bs('f/z', 'T7') == ['c/**']
    (tmp_path / 'b1' / 'u.args.json').write_text(json.dumps({'agents': [{'id': 'a1', 'task': 'P1', 'paths': ['p1/**']}, {'id': 'a2', 'task': 'P1', 'paths': ['p2/**']}]}), encoding='utf-8')
    from types import SimpleNamespace as NS
    pc.DT = NS(task_of_branch=lambda b: (re.match(r'f/CU-(\w+)-', b) or [0, ''])[1], task_file=lambda t: t,
               state_read=lambda t: {'S2': {'spec': {'code': 'a2', 'parent': 'P1'}}}.get(t))
    assert bs('f/CU-S2-x', 'P1') == ['p2/**'] and bs('f/CU-T7-x') == ['c/**'] and bs('f/CU-S3-x', 'P1') == ['p1/**']
    (tmp_path / 'b1' / 't.args.json').write_text(json.dumps({'agents': [{'id': 'a3', 'task': 'P1', 'paths': ['p3/**']}]}), encoding='utf-8')
    os.utime(tmp_path / 'b1' / 't.args.json', (time.time() + 60, time.time() + 60))   # the newest brief
    assert bs('f/CU-S2-x', 'P1') == ['p2/**'] and bs('f/CU-S3-x', 'P1') == ['p3/**']   # an older brief's area row beats a newer parent row
    repo, wt = tmp_path / 'r', tmp_path / 'w'   # no --dir: the branch's worktree holds the scope lease, not the main checkout
    for a in (['init', '-q', '-b', 'main', str(repo)], ['-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'x'],
              ['-C', str(repo), 'worktree', 'add', '-q', '-b', 'f/x', str(wt)]):
        subprocess.run(['git', *a], check=True)
    assert osp.samefile(pc.branch_wt(str(repo), 'f/x'), wt) and pc.branch_wt(str(repo), 'f/none') == ''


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
