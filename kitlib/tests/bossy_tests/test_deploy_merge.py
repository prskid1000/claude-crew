"""deploy merge (bossy/lib/deploy_merge.py): the MR title on every path; a resumed, resolved worktree opens its deploy MR (2026-12-04:
lib/deploy_merge.py crashed on the unset template there and the MR was opened by hand). Usage: python -X utf8 kitlib/tests/kit_tests.py --area deploy-merge. Exit codes: pytest's (0 pass, 1 a test failed).
Folder bossy_tests: a kitlib/tests/bossy folder shadows the skills/bossy package under --import-mode=importlib."""
import pytest

from _kit.proc import ExeResult

pytestmark = pytest.mark.bossy


def _ctx(**kw):
    c = dict(repo='/repo', rc={'name': 'web', 'ci': {'mrPipelines': False}}, dep={'target': 'staging', 'branch': 'staging'}, from_='main',
             to='staging', src='origin/main', pin='', env_name='staging', env_slug='staging', bp='deploy/', dmm='merge',
             dmm_text='a merge commit, squash off', ha={'repo': 'g/web', 'type': 'gitlab'}, mr=True, mrs=[], decision='', check='',
             history=300, prose_ok='', wait_minutes=0)
    c.update(kw)
    return c


def test_title_without_template(kit_env):
    from bossy.lib import deploy_merge as dm
    assert dm.mr_title({}, 'main', 'staging', 'staging') == 'chore(deploy): main into staging (staging)'
    assert dm.mr_title({'commitTemplate': 'merge {from} into {to}'}, 'main', 'prod', 'live') == 'main into prod (live)'


def test_prose_ok_is_its_own_flag(kit_env):
    from bossy.lib import deploy_merge as dm
    a = dm.commit_args('/wt', 'chore(deploy): merge main into staging', 'long deploy body')
    assert a[a.index('-Message') + 1] == 'chore(deploy): merge main into staging'
    assert a[a.index('-ProseOk') + 1] == 'long deploy body'
    assert '-ProseOk' not in dm.commit_args('/wt', 'x')


def test_resume_opens_the_mr(kit_env, monkeypatch, capsys):
    from bossy.lib import deploy_merge as dm, util
    calls = []

    def invoke(verb, a=None, no_memo=False):
        calls.append((verb, dict(a or {})))
        return {'mr.create': {'iid': 7045, 'web_url': 'https://h/g/web/-/merge_requests/7045'}, 'mr.get': {'state': 'merged'}}.get(verb)
    monkeypatch.setattr(dm, 'deploy_resolved', lambda *a: '/wt')
    monkeypatch.setattr(util, 'git', lambda *a, **k: ExeResult(0, '3', ''))
    monkeypatch.setattr(dm.khost, 'invoke', invoke)
    assert dm._branch(_ctx()) == 0
    made = [a for v, a in calls if v == 'mr.create']
    assert made and made[0]['title'] == 'chore(deploy): main into staging (staging)' and made[0]['source'] == 'deploy/staging'
    out = capsys.readouterr().out
    assert 'resumed' in out and 'deploy MR: https://h/g/web/-/merge_requests/7045' in out


def test_schedule_manual_target_gates_nothing(kit_env, kit_conf, capsys):
    """deploy schedule: a target only a person deploys (awsStack, no template) is left out on a MANUAL line and never gates its consumer."""
    import json
    from bossy.lib import deploy_schedule as ds
    kit_conf({'repos': [{'name': 'svc', 'role': 'producer', 'deploys': [{'target': 'env-a', 'awsStack': 'stack-a'}]},
                        {'name': 'web', 'role': 'consumer', 'deploys': [{'target': 'env-a', 'branch': 'stage'}]}]})
    ds.schedule(['env-a'], [], [], [], [], '', '', json_=True)
    doc = json.loads(capsys.readouterr().out)
    assert [(i['name'], i['gates']) for i in doc['items']] == [('web', [])] and [(x['name'], x['manual']) for x in doc['leftOut']] == [('svc', True)]
    assert ds.manual_why({'target': 'env-a', 'awsStack': 'stack-a', 'template': 'stack.yml'}) == ''


def test_watch_skip_lifts_the_gate(kit_env, capsys):
    """deploy watch -Finished <name>=skipped -Note <why>: its consumer starts; recorded as skipped, never success."""
    import json, os.path as osp
    from _kit import jsonio, paths
    from bossy.lib import deploy_schedule as ds
    f = osp.join(paths.kit_path('deploys', create=True), 'schedule-env-a.json')
    item = {'target': 'env-a', 'kind': 'ci-job', 'branch': 'stage', 'checkout': '', 'mrs': [], 'status': 'pending', 'gates': []}
    jsonio.write_atomic(f, json.dumps({'envs': ['env-a'], 'decision': '', 'pin': '', 'maxParallel': 0, 'items': [
        {**item, 'name': 'svc', 'repo': 'svc', 'kind': 'awsStack', 'branch': ''}, {**item, 'name': 'web', 'repo': 'web', 'gates': [{'on': 'svc', 'kind': 'live', 'lead': None}]}]}))
    assert ds.watch(['env-a'], [], ['svc=skipped'], 0) == 2
    ds.watch(['env-a'], [], ['svc=skipped'], 0, note='no change since the last deploy')
    assert 'START web -> env-a' in capsys.readouterr().out
    assert [i['status'] for i in jsonio.read_json(f)['items']] == ['skipped', 'pending']


def test_merge_commit_prose_passes():
    """kitbag.py prose: a long git merge subject (kind merge-commit) and the rendered conflict commit (kind commit) both pass."""
    import os.path as osp, subprocess, sys
    kb = [sys.executable, '-X', 'utf8', osp.join(osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))), 'kitlib', 'bossy', 'kitbag.py')]
    run = lambda a, s: subprocess.run(kb + a, input=s, capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert run(['prose', '--kind', 'merge-commit', '-'], "Merge branch 'feature/long-branch-name-for-testing' into deploy/staging-longer-name").returncode == 0
    body = run(['doc', 'render', 'merge-commit', '--set', 'from=master', '--set', 'to=rm-staging-mobile-support-example-org-2', '--set', 'conflicts=true'], None)
    r = run(['prose', '--kind', 'commit', '-'], body.stdout)
    assert body.returncode == 0 and r.returncode == 0, r.stdout + r.stderr
