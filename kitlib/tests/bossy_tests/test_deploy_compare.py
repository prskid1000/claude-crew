"""deploy compare (bossy/lib/deploy_compare.py): two branches' own commits (cherry-picks present), merges, MRs and tasks; an env branch's pushes and
reached MRs; deploy intest -Env takes them, skips name the blocker, supervise retries due tasks; an MR merged into a feature branch; deploy health. Usage: python -X utf8 kitlib/tests/kit_tests.py --area deploy-compare. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json

import pytest

from _kit.proc import ExeResult
from helpers import git


def _git(d, *a, at='2026-12-14T10:00:00+00:00'):
    env = dict(GIT_AUTHOR_DATE=at, GIT_COMMITTER_DATE=at, GIT_AUTHOR_NAME='Ann', GIT_AUTHOR_EMAIL='a@x', GIT_COMMITTER_NAME='Ann', GIT_COMMITTER_EMAIL='a@x')
    return git(d, *a, env=env).stdout.strip()


def _commit(d, name, at, msg=None):
    (d / name).write_text(name, encoding='utf-8')
    _git(d, 'add', name, at=at)
    _git(d, 'commit', '-q', '-m', msg or f'add {name}', at=at)
    return _git(d, 'rev-parse', 'HEAD')


@pytest.fixture
def repo(kit_env, tmp_path, monkeypatch):
    """main: base, a fix, a feature merge (!5, CU-abc); staging: base, the fix cherry-picked, its own hotfix."""
    from bossy.lib import deploy_compare as dc
    d = tmp_path / 'w'
    d.mkdir()
    _git(d, 'init', '-q', '-b', 'main')
    base = _commit(d, 'base', '2026-12-10T10:00:00+00:00')
    fix = _commit(d, 'fix', '2026-12-14T09:00:00+00:00')
    _git(d, 'checkout', '-q', '-b', 'f/CU-abc-thing')
    _commit(d, 'feat', '2026-12-14T09:30:00+00:00')
    _git(d, 'checkout', '-q', 'main')
    _git(d, 'merge', '-q', '--no-ff', 'f/CU-abc-thing', '-m', "Merge branch 'f/CU-abc-thing' into 'main'\n\nSee merge request g/w!5", at='2026-12-14T10:00:00+00:00')
    _git(d, 'checkout', '-q', '-b', 'staging', base)
    _git(d, 'cherry-pick', fix, at='2026-12-14T11:00:00+00:00')
    hot = _commit(d, 'hot', '2026-12-14T12:00:00+00:00', 'hotfix CU-zz9 on staging')
    _git(d, 'checkout', '-q', 'main')
    monkeypatch.setattr(dc.config, 'repos', lambda kit=None: [{'name': 'w', 'checkout': str(d), 'target': 'main', 'deploys': [{'target': 'stage', 'branch': 'staging'}]}])
    monkeypatch.setattr(dc.host, 'git_fetch', lambda *a, **k: True)
    monkeypatch.setattr(dc.tracker, 'task_tag_rx', lambda: r'CU-(?P<id>[a-z0-9]+)')
    monkeypatch.setattr(dc.tracker, 'get_task', lambda i, fresh=False: {'status': {'abc': 'promoted'}.get(i, 'open')})
    return {'d': d, 'dc': dc, 'base': base, 'hot': hot}


def _host(runs=()):
    def invoke(verb, a=None, no_memo=False):
        return {'mr.list': [], 'mr.get': {'iid': 5, 'title': 'feat: thing', 'source_branch': 'f/CU-abc-thing', 'target_branch': 'main', 'author': {'username': 'bo'}},
                'ci.runs': list(runs)}.get(verb)
    return invoke


def test_compare_two_branches(repo, monkeypatch, capsys):
    """Own commits per side, a cherry-pick counted as present, merges by source, MR + task + status per row."""
    dc = repo['dc']
    monkeypatch.setattr(dc.host, 'invoke', _host())
    assert dc.compare(['w'], 'staging', 'main', [], '2026-12-14', '2026-12-14') == 0
    o = capsys.readouterr().out
    assert 'staging not in main: 1 commit(s), 1 cherry-picked' in o and 'main not in staging: 2 commit(s), 1 cherry-picked' in o
    assert 'merges into: main 1' in o and 'MRs 1' in o and 'tasks 2 (promoted 1, open 1)' in o
    assert '| main only |' in o and 'w!5 | f/CU-abc-thing -> main | bo | abc (promoted)' in o and '| no MR |' in o and 'zz9 (open)' in o
    mr = lambda s, b='', t='gitlab': monkeypatch.setattr(dc.host, 'host_type', lambda *a, **k: t) or dc._msg_mr({'subject': s, 'body': b})   # noqa: E731
    assert mr('Merge branch f', 'See merge request g/w!5') == '5' and mr("Merge pull request 'Fix' (#8) from f into main", t='gitea') == '8'   # host form
    assert mr('Merged PR 9: fix') == '9' and mr('Merge pull request #7 from u/f') == '7'   # fallback: today's texts on any host
    assert not mr('fix totals (#34)')   # none: on GitLab '(#n)' is an issue
    for a in (['w'], 'staging', '', [], '', ''), (['w'], 'a', 'b', [], 'soon', ''):   # usage: exit 2
        with pytest.raises(dc.cli.Stop) as e:
            dc.compare(*a)
        assert e.value.code == 2
    assert dc.compare(['w'], 'staging', 'nope', [], '', '') == 1 and 'ref nope not found' in capsys.readouterr().out
    monkeypatch.setattr(dc.util, 'fparam', lambda *a, **k: -1)   # deadline gone: no MR list, every task status says why; -Json prints the sidecar
    assert dc.compare(['w'], 'staging', 'main', [], '2026-12-14', '2026-12-14', json_=True) == 0
    rep = json.loads(capsys.readouterr().out)['reports'][0]
    assert rep['tasks'] and set(rep['tasks'].values()) == {'(not read: time)'}


def test_env_reach_and_intest(repo, monkeypatch, capsys):
    """Env: the branch's CI runs give the pushes (a reset to main = a deploy outside the kit); intest -Env maps the reached MRs to tasks."""
    dc, d = repo['dc'], repo['d']
    _git(d, 'branch', '-f', 'staging', 'main')   # someone reset staging to main
    runs = [{'sha': repo['hot'], 'created_at': '2026-12-14T12:05:00Z'}, {'sha': _git(d, 'rev-parse', 'main'), 'created_at': '2026-12-15T03:44:00Z'}]
    monkeypatch.setattr(dc.host, 'invoke', _host(runs))
    since = datetime.datetime(2026, 12, 15, tzinfo=datetime.timezone.utc)
    got, lines = dc.reached_mrs(['stage'], since)
    assert got == {'w!5': ['abc']} and '1 push(es), 3 commit(s), 1 MR(s)' in lines[0] and '(ci runs)' in lines[0]
    assert dc.compare([], '', '', ['stage'], '2026-12-15', '', 14, False) == 0
    assert 'reset to main -> ' in capsys.readouterr().out
    monkeypatch.setattr(dc.host, 'invoke', _host(runs[1:]))   # only the reset's run, no reflog: the base is unknown, said so
    got, lines = dc.reached_mrs(['stage'], since)
    assert 'reset or force-push in range is not visible' in lines[0]
    from bossy.lib import deploy_intest
    monkeypatch.setattr(dc, 'reached_mrs', lambda envs, s, u=None: ({'w!5': ['abc']}, ['REACH w staging']))
    monkeypatch.setattr(deploy_intest.tracker, 'me', lambda: None)
    deploy_intest.mark_in_test(env=['stage'], budget_sec=1)   # no kit deploy record: the reached MRs name the tasks
    o = capsys.readouterr().out
    assert 'REACH w staging' in o and 'MAP   w!5 -> abc' in o
    deploy_intest.mark_in_test(env=['stage'], task=['zz9'], budget_sec=1)   # -Task filters: no env sweep
    o = capsys.readouterr().out
    assert 'REACH' not in o and 'abc' not in o
    with monkeypatch.context() as mp:
        mp.setattr(deploy_intest.jsonio, 'read_tracking', lambda *a, **k: {'tasks': {'abc': {'mrs': ['w!5']}}})
        deploy_intest.mark_in_test(from_mrs=['w!5'], task=['zz9'], budget_sec=1)   # -Task filters -Mrs too
    o = capsys.readouterr().out
    assert 'MAP   w!5 -> abc' in o and 'abc' not in o.split('MAP', 1)[-1].split('\n', 1)[-1]
    with monkeypatch.context() as mp:
        mp.setattr(deploy_intest.host, 'invoke', lambda *a, **k: None)
        mp.setattr(deploy_intest.util, 'task_tag_rx', lambda: r'\[(?P<id>\w+)\]')
        deploy_intest.mark_in_test(from_mrs=['w!9'], budget_sec=1)   # a lost read is not "no task"
    assert 'MAP   w!9 -> not read' in capsys.readouterr().out
    monkeypatch.setattr(deploy_intest.tracker, 'me', lambda: 'u1')   # tracker.mineOnly does not apply: a reached task of someone else's is checked and moved
    monkeypatch.setattr(deploy_intest.tracker, 'mine_only', lambda: True)
    monkeypatch.setattr(deploy_intest.tracker, 'get_task', lambda i, fresh=False: {'id': i, 'name': 'x', 'status': 'promoted', 'assignees': []})
    deploy_intest.mark_in_test(env=['stage'], apply=True, budget_sec=1)
    assert 'SKIP  abc  no MRs found' in capsys.readouterr().out   # past the assignee check, at the MR probe


def test_fetch_by_name_only_for_origin_branches(repo, monkeypatch):
    """A sha, a tag or a deleted branch in the list failed the whole fetch: the other branch was compared as last fetched."""
    dc, d, got = repo['dc'], repo['d'], []
    monkeypatch.setattr(dc.host, 'git_fetch', lambda r, refs=(): got.append(list(refs)) or refs != ['main', 'staging'])
    for b in ('main', 'staging'):
        _git(d, 'update-ref', f'refs/remotes/origin/{b}', b)
    for names in (('main', ''), ('main', repo['hot'][:9]), ('main', 'staging')):   # the last: gone on origin, its old copy here
        dc.fetch(str(d), *names)
    assert got == [['main', ''], [], ['main', 'staging'], []]


def test_intest_skip_names_the_track_blocker():
    from bossy.lib.deploy_intest import track_blocker
    trk = {'tasks': {'A': {'mrs': ['w!1'], 'holdPromotion': 'deferred G1'}, 'B': {'mrs': []}, 'C': {'mrs': ['w!2', 'j!3']},
                     'D': {'mrs': ['w!4'], 'routes': [{'to': 'run-x'}], 'routedMrs': []}}}
    assert 'promotion held: deferred G1' in track_blocker('A', trk) and 'no MRs tracked' in track_blocker('B', trk)
    assert 'open MR(s): w!2, j!3' in track_blocker('C', trk) and 'routed to run-x, no fix MR yet' in track_blocker('D', trk)
    assert 'not tracked' in track_blocker('Z', trk)
    assert "it follows its 1 open subtask(s): S1 'open'" in track_blocker('C', trk, 'Open', [{'id': 'S1', 'status': 'open'}])   # not 'promotion pending'


def test_supervise_intest_retries_due_tasks_by_name(kit_env):
    """supervise: due tasks run deploy intest by name (the sweep cursor may hold them); a waiting one stays due; LIVE / ERROR: ACT."""
    from types import SimpleNamespace
    from _kit import jsonio, paths
    from bossy.lib import deploy_supervise
    from crafty.lib import task_items
    jsonio.update_tracking(lambda t: t['tasks'].update({'T1': {'task': 'T1', 'inTestDue': paths.kit_stamp()}, 'T2': {'task': 'T2'}}))
    task_items.complete_status_write('T2', 'promoted', 'ok', {}, '')   # its promote makes it due (a test run starts no child)
    calls, lines = [], ['WAIT  T1  w!1 not live on: stage | x', "LIVE  O1  status 'Open', every MR live on stage, not promoted", 'ERROR T2  could not set status: 500',
                        'ERROR T3  tracker view failed: 503', "HELD  H1  status 'blocked': open subtask(s) not in test: S4 'promoted' | x"]   # on hold: WATCH each round
    done = []   # what a job finished between two runs says
    sw = SimpleNamespace(within=lambda n: n != 'deploy plan', bounded=lambda s, a, start=True: (calls.append(a) or (lines if '-Task' in a else [])) if start else done if start is None else [])
    deploy_supervise.supervise_flags_deploys(auto_fix=True, sw=sw)   # one job a round: the overdue sweep first; its lines name no due task
    assert calls == [['deploy', 'intest', '-Apply']] and jsonio.read_tracking()['tasks']['T2'].get('inTestDue')
    res = deploy_supervise.supervise_flags_deploys(auto_fix=True, sw=sw)
    assert calls[1:] == [['deploy', 'intest', '-Apply', '-Task', 'T1,T2']]
    acts = [r['what'] for r in res if r.get('level') == 'ACT']
    assert acts == ["LIVE NOT IN TEST O1: status 'Open', every MR live on stage, not promoted", 'LIVE NOT IN TEST T2: every MR live, still promoted: could not set status: 500']
    watch = [r['what'] for r in res if r.get('level') == 'WATCH']
    assert 'STATUS T3: tracker view failed: 503' in watch   # a read error proves nothing live
    assert any(w.startswith("ON HOLD H1: status 'blocked'") for w in watch)
    tk = jsonio.read_tracking()['tasks']
    assert tk['T1'].get('inTestDue') and tk['T2'].get('inTestDue')   # T1 waits on its deploy; T2's error makes it due again
    done.append('HELD  H2  late line')
    res = deploy_supervise.supervise_flags_deploys(auto_fix=True, sw=sw)   # inside both intervals: nothing runs, the finished job is read
    assert len(calls) == 2 and 'ON HOLD H2: late line' in [r.get('what') for r in res], res
    import datetime
    jsonio.set_task_fields('T2', {'inTestDue': (datetime.datetime.now().astimezone() + datetime.timedelta(minutes=3)).isoformat()})
    done[:] = ['SKIP  T1  x', 'SKIP  T2  x']
    import os.path as osp
    job = osp.join(paths.kit_path('background', create=True), paths.slug('bossy.py deploy intest') + '.json')
    jsonio.write_atomic(job, '{"at": "%s"}' % datetime.datetime.now().astimezone().isoformat())   # the finished job began before T2 fell due
    swf = osp.join(paths.kit_path('deploys'), 'intest-sweep.json')
    jsonio.write_atomic(swf, json.dumps({**jsonio.read_json(swf), 'dueAt': (datetime.datetime.now().astimezone() + datetime.timedelta(minutes=5)).isoformat()}))   # a start refused since: the job still ran
    deploy_supervise.supervise_flags_deploys(auto_fix=True, sw=sw)
    tk = jsonio.read_tracking()['tasks']
    assert not tk['T1'].get('inTestDue') and tk['T2'].get('inTestDue')   # due after that job began: it says nothing about it


def test_the_deployed_check_and_plan_follow_the_branch_that_carried_an_mr(kit_env, kit_conf, monkeypatch):
    """N287: an MR merged into a feature branch is n/a while that branch waits; once it is on the line, the commit that carried it is looked for on each target."""
    from bossy.lib import deploys
    from pokey.lib import deployed
    kit_conf({'gitHostGroup': 'g', 'repos': [{'name': 'w', 'target': 'main', 'deploys': [{'target': 'stage', 'branch': 'stage', 'from': ['main'], 'job': 'dep'}]}]})
    ups, looked = [], []
    mr = {'iid': 5, 'state': 'merged', 'target_branch': 'feat/base', 'source_branch': 'x', 'merged_at': '2026-01-02T10:00:00Z', 'merge_commit_sha': 'a' * 40}
    monkeypatch.setattr(deployed.host, 'invoke', lambda v, a=None, **k: {'mr.get': mr, 'mr.list': ups, 'repo.base': {'id': 'b' * 40}, 'repo.commit': {'id': 'e' * 40}}.get(v))
    monkeypatch.setattr(deployed, 'run_deploy_kind', lambda d, v, ka: looked.append(ka['ctx'].sha) or ka['ctx'].row(d, 'NOT-DEPLOYED', 'not on stage yet'))
    assert [r['state'] for r in deployed.deployed_rows(['w!5'])] == ['N/A'] and not looked
    monkeypatch.setattr(deployed.host, 'on_line', lambda *a, read=deployed.host.on_line, **k: down[0] if down else read(*a, **k))
    down = [None]   # the host did not say: no answer, never n/a
    assert [r['state'] for r in deployed.deployed_rows(['w!5'])] == ['UNKNOWN'] and deploys.mr_target_branch('w!5') is None
    down.clear()
    assert deploys.mr_target_branch('w!5') == 'feat/base' and deploys.waits_line('w!5').endswith('waits for feat/base to reach main')
    ups.append({'iid': 7, 'source_branch': 'feat/base', 'target_branch': 'main', 'merged_at': '2026-01-03T10:00:00Z', 'merge_commit_sha': 'c' * 40})
    rows = deployed.deployed_rows(['w!5'])
    assert [(r['state'], r['branch'], r['mergedAt'][:10]) for r in rows] == [('NOT-DEPLOYED', 'main', '2026-01-02')] and looked == ['c' * 40]
    assert deploys.mr_target_branch('w!5') == 'main' and deploys.waits_line('w!5') == ''


def test_deploy_health_needs_the_api_status(kit_env, kit_conf, monkeypatch, capsys):   # deploy health: a page 2xx, an API its status, none: n/a, no row or URL fails
    from bossy.lib import deploys
    from pokey.lib import deployed
    api = {'url': 'https://api.example/health', 'status': 'UP'}
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'a', 'branch': 'b', 'health': api}, {'target': 'c', 'branch': 'b'}]},
                        {'name': 'web', 'deploys': [{'target': 'a', 'branch': 'b', 'health': 'https://web.example/'}, {'target': 'n', 'branch': 'b', 'health': 'none: no server'},
                                                    {'target': 'p', 'laneApk': True}, {'target': 'q', 'kind': 'laneApk'}]}]})
    for answer, code, word in (((200, '{"status": "UP"}'), 0, 'OK a svc'), ((200, '{"status": "DOWN"}'), 1, 'FAIL a svc'), ((200, '<html>'), 1, 'FAIL a svc'),
                               ((503, ''), 1, 'FAIL a web'), ((0, 'timed out'), 1, 'FAIL a web')):
        monkeypatch.setattr(deployed, 'http_get', lambda u, answer=answer: answer)
        assert deploys.deploy_health(['a']) == code and f'HEALTH {word}' in capsys.readouterr().out, answer
    assert [deploys.deploy_health([t]) for t in 'npq'] == [0, 0, 0]
    assert [deploys.deploy_health([t]) for t in ('c', 'zz')] == [1, 1] and capsys.readouterr().out.count('never a rollback') == 2


def test_ancestry_sees_an_older_deploy_job_run_again(kit_env, tmp_path, monkeypatch):
    """A rollback in the CI host: the run whose deploy job finished last is the live one, not the newest run."""
    from _kit import host, proc
    from bossy.lib import deploys
    ranged = []
    runs = [{'id': 2, 'sha': 'dep2'}, {'id': 1, 'sha': 'dep1'}]
    done = {2: '2027-01-01T10:00:00Z', 1: '2027-01-01T11:00:00Z'}
    monkeypatch.setattr(host, 'merged_since', lambda p, after, *a: {'7': {'iid': 7, 'sha': 'c7'}})
    monkeypatch.setattr(host, 'git_fetch', lambda *a: None)
    monkeypatch.setattr(host, 'invoke', lambda verb, a: runs if verb == 'ci.runs' else [{'name': 'ship', 'status': 'success', 'finished_at': done[a['id']]}])

    def git(d, *a, **k):
        if a[0] == 'rev-list':
            ranged.append(a[-1])
        return ExeResult(0, 'c7 commit 9\n' if a[0] == 'cat-file' else 'c7\n', '')
    monkeypatch.setattr(proc, 'git', git)
    repo = {'name': 'svc', 'checkout': str(tmp_path), 'deploys': [{'target': 'env-s', 'branch': 'stage', 'job': 'ship'}]}
    assert list(deploys.deployed_by_ancestry(['svc!7'], [repo], ['env-s'])) == [] and ranged == ['^dep1']
    monkeypatch.setattr(host, 'invoke', lambda verb, a: runs if verb == 'ci.runs' else None if a['id'] == 1 else [{'name': 'ship', 'status': 'success', 'finished_at': done[2]}])
    assert list(deploys.deployed_by_ancestry(['svc!7'], [repo], ['env-s'])) == [] and ranged == ['^dep1']   # the rollback's jobs not read: nothing claimed


def test_a_finished_intest_jobs_alarms_are_held_until_a_brief_prints_them(kit_env, kit_conf):
    """N448: the job's lines come back once, up to an hour apart, so each alarm they raise is marked one-time."""
    import os, os.path as osp
    from types import SimpleNamespace
    from _kit import paths
    from bossy.lib import deploy_supervise
    kit_conf({})
    said = ['HELD T9 waits for a person', 'STALE T8 every MR live', 'WATCH x timed out', 'ERROR T7 could not set status: x', 'LIVE T6 every MR live', 'WAIT T5 not checked']
    sw = SimpleNamespace(within=lambda n: n == 'deploy checks', bounded=lambda *a, **k: said, state={'once': {}})
    res = deploy_supervise.supervise_flags_deploys(auto_fix=True, sw=sw)
    assert [r.get('once') for r in res if r.get('what')] == [True] * 6, res
    sw.state['once'] = {'LIVE NOT IN TEST T7: x': {}, 'ON HOLD T9: y': {}}
    said = ['MARKED T7 in test (stage)']
    os.remove(osp.join(paths.kit_path('deploys'), 'intest-sweep.json'))   # the sweep is due again
    deploy_supervise.supervise_flags_deploys(auto_fix=True, sw=sw)
    assert list(sw.state['once']) == ['ON HOLD T9: y']   # moved since: its held alarm goes


def test_a_fresh_plan_job_is_read_without_starting_another(kit_env):
    """N597: a plan read while its job is still fresh starts no second one; an old one plans again."""
    from types import SimpleNamespace
    from _kit import jsonio, paths
    from bossy.lib import deploy_supervise
    pc, starts = paths.kit_path('deploys', create=True) + '/plan-cache.json', []
    sw = SimpleNamespace(within=lambda n: n == 'deploy plan', bounded=lambda s, a, start=True: starts.append(start) or ['[]'])
    ago = lambda m: (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=m)).isoformat()
    for asked in (5, 500):
        was = ago(asked)
        jsonio.write_atomic(pc, json.dumps({'at': ago(600), 'asked': was}))
        deploy_supervise.supervise_flags_deploys(sw=sw)
        got = jsonio.read_json(pc)
        assert got['at'] == was and (got['asked'] == was) is (asked == 5), got
    assert starts == [False, True], starts
    sw.bounded = lambda s, a, start=True: ['WATCH background deploy plan failed: OSError']
    was = ago(5)
    jsonio.write_atomic(pc, json.dumps({'at': ago(600), 'asked': was}))
    deploy_supervise.supervise_flags_deploys(sw=sw)
    assert jsonio.read_json(pc)['asked'] != was   # it was started again
