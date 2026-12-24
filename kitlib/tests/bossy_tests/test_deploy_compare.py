"""deploy compare (bossy/lib/deploy_compare.py): two branches' own commits (cherry-picks present), merges, MRs and tasks; an env branch's pushes and
reached MRs; deploy intest -Env takes them, skips name the blocker, supervise retries due tasks. Usage: python -X utf8 kitlib/tests/kit_tests.py --area deploy-compare. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json

import pytest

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
    monkeypatch.setattr(deploy_intest.tracker, 'me', lambda: 'u1')   # tracker.mineOnly does not apply: a reached task of someone else's is checked and moved
    monkeypatch.setattr(deploy_intest.tracker, 'mine_only', lambda: True)
    monkeypatch.setattr(deploy_intest.tracker, 'get_task', lambda i, fresh=False: {'id': i, 'name': 'x', 'status': 'promoted', 'assignees': []})
    deploy_intest.mark_in_test(env=['stage'], apply=True, budget_sec=1)
    assert 'SKIP  abc  no MRs found' in capsys.readouterr().out   # past the assignee check, at the MR probe


def test_intest_moves_a_promoted_task_only_on_its_own_proof(kit_env, monkeypatch, capsys):
    """Promoted: own recorded or linked MRs, a subtask's parent's merged MRs, a parent's subtasks; everything else stays, one line says why."""
    from _kit import config, jsonio, paths, tracker
    from bossy.lib import deploy_intest as di
    from crafty.lib import task_status
    P, url = 'promoted', 'https://git.example.com/grp/w/-/merge_requests/'
    live, shut, wait = ('DEPLOYED', 'on stage'), ('NOT-MERGED', 'closed'), ('NOT-DEPLOYED', 'not on stage yet')
    #        MR: its probe row; w!9 is cut off, docs! has no deploys, w!6 is tagged for task ZZ, w!7 went to a branch nothing takes
    rows = {'w!1': live, 'w!2': shut, 'w!3': wait, 'w!4': ('NOT-MERGED', 'opened'), 'w!5': live, 'w!6': live, 'docs!1': ('N/A', 'n/a: no deploys'), 'docs!2': ('N/A', 'n/a: no deploys'),
            'w!7': ('N/A', 'n/a for stage: merged into dev, not main'), 'w!8': ('UNKNOWN', 'git host did not answer'), 'w!9': live}
    before, after, newest = '2026-12-20T09:00:00', '2026-12-24T09:00:00', '2026-12-26T09:00:00'
    #       id: (status, parent, record, description, comments, the start of its line)
    T = {'rec': (P, '', ['w!1', 'w!2'], '', [], 'MARK  rec  would set in test (w!1 on stage)'),   # beside a closed duplicate (12-24: three tasks)
         'link': (P, '', [], url + '1 replaces w!2', [], 'MARK  link '),
         'docs': (P, '', ['w!1', 'docs!1'], '', [], 'MARK  docs '),
         'shut': (P, '', ['w!2'], '', [], 'WAIT  shut  no proof: none of w!2 is merged'),
         'open': (P, '', ['w!1', 'w!4'], '', [], 'WAIT  open  w!4 not merged (opened)'),
         'odoc': (P, '', ['w!1', 'docs!2'], '', [], 'WAIT  odoc  docs!2 not merged (opened)'),   # 'n/a' is said before its state is read
         'ndoc': (P, '', ['docs!1'], '', [], 'MARK  ndoc  would set in test (docs!1 n/a on every test target)'),   # ships nowhere by its kind: as before
         'ldoc': (P, '', [], 'see docs!1', [], 'WAIT  ldoc  no proof: '), 'sdoc': (P, '', ['docs!1'], '', [(after, 'more to do')], 'WAIT  sdoc  a person commented after the merge'),
         'dev': (P, '', ['w!1', 'w!7'], '', [], 'WAIT  dev  w!7 not live on: '),
         'unk': (P, '', ['w!8'], '', [], 'WAIT  unk  w!8 not live on: stage (UNKNOWN'),
         'more': (P, '', ['w!1'], 'then w!3', [], 'WAIT  more  w!3 not live on: stage (NOT-DEPLOYED'),   # 1 of 2 recorded
         'mopen': (P, '', ['w!1'], 'see w!4', [], 'MARK  mopen '),
         'alone': (P, '', ['w!2'], 'see w!1', [], 'WAIT  alone  no proof: none of w!2'),   # a mentioned MR never proves it
         'other': (P, '', [], 'like w!6', [], 'WAIT  other  no proof: '),
         'fixed': (P, '', [], '', [(after, 'already fixed on main by abcdef1234')], 'SKIP  fixed  no MRs found'),
         'none': (P, '', [], '', [], 'SKIP  none  no MRs found'),
         'said': (P, '', ['w!1'], '', [(after, 'great, thanks')], f'WAIT  said  a person commented after the merge ({after[:16]}): look, then move by hand: crafty.py tracker status said inTest -Deployed stage'),
         'old': (P, '', ['w!1'], '', [(before, 'Not done: part 2')], 'MARK  old '),
         'late': (P, '', ['w!1'], 'and w!5', [(after, 'part 2 is missing')], 'WAIT  late  a person commented after the merge'),   # w!5 merged later, only mentioned
         'kit': (P, '', ['w!1'], '', [(after, 'kit result')], 'MARK  kit '),
         'both': (P, '', ['w!3', 'w!9'], '', [], 'WAIT  both  not checked: w!9 '),
         'cut': (P, '', ['w!1'], 'w!9', [], 'WAIT  cut  not checked: w!9 '),
         'unread': (P, '', ['w!1'], '', None, 'WAIT  unread  not checked: '),
         'hold': (P, '', ['w!1'], '', [], 'KEPT  hold  promotion held: part 2'),
         'A': ('closed', '', ['w!2', 'w!4'], 'w!1', [], ''), 'A1': (P, 'A', [], '', [], 'MARK  A1  would set in test (by its parent A: w!1 on stage)'),
         'A2': (P, 'A', ['w!3'], '', [], 'WAIT  A2  w!3 not live'), 'B': ('closed', '', ['w!1', 'w!3'], '', [], ''), 'B1': (P, 'B', [], '', [], 'WAIT  B1  by its parent B: w!3 not live'),
         'C': ('closed', '', ['w!1'], '', [(after, 'C1 is not done')], ''), 'C1': (P, 'C', [], '', [], 'WAIT  C1  by its parent C: a person commented after the merge'),
         'D': ('closed', '', ['w!1'], '', [], ''), 'D1': (P, 'D', [], '', [], 'MARK  D1  would set in test (by its parent D: w!1 on stage)'),   # a parent's hold keeps only the parent
         'H': (P, '', ['w!1'], '', [], 'KEPT  H  promotion held: deferred items'), 'H1': (P, 'H', ['w!2', 'w!1'], '', [], 'MARK  H1 '), 'H2': ('in test', 'H', [], '', [], ''),
         'O': ('closed', '', ['w!6'], '', [], ''), 'O1': (P, 'O', [], '', [], 'WAIT  O1  by its parent O: no proof: '),   # the parent's MR is another subtask's
         'E': (P, '', [], '', [], 'MARK  E  would set in test (every subtask in test or closed)'), 'E1': ('in test', 'E', [], '', [], ''), 'E2': ('closed', 'E', [], '', [], ''),
         'F': (P, '', [], '', [], "KEPT  F  would keep it: not set to inTest: it follows its 1 open subtask(s), not in test: F1 'blocked'"), 'F1': ('blocked', 'F', [], '', [], ''),
         'G': (P, '', ['w!3'], '', [], 'WAIT  G  w!3 not live'), 'G1': ('in test', 'G', [], '', [], '')}
    st = {k: v[0] for k, v in T.items()}

    class _Child:
        def __init__(self, skill, args):
            self.err, self.ask = [], args[2].split(',')
            self.out = [json.dumps({'mr': m, 'state': rows[m][0], 'detail': rows[m][1], 'target': '' if m[0] == 'd' else 'stage', 'source': 'f/T-ZZ-x' if m == 'w!6' else 'f/x',
                                    **({'mergedAt': f"{'2026-12-25' if m == 'w!5' else '2026-12-22'}T10:00:00+00:00"} if rows[m][0] == 'DEPLOYED' else {})}) for m in sorted(self.ask, key=lambda m: m == 'w!9')]

        def wait(self, cap):
            return 'w!9' not in self.ask

    def host(verb, a=None, **k):
        return {'mr.list': []}.get(verb, {'state': 'opened' if (a or {}).get('n') == '2' else 'merged', 'merged_at': '2026-12-22T10:00:00Z'})
    monkeypatch.setattr(di, 'Child', _Child)
    monkeypatch.setattr(di, 'no_test_rx', lambda *a, **k: '^(prod)$')   # as a config with a production target
    monkeypatch.setattr(config, 'repos', lambda kit=None: [{'name': 'w', 'deploys': [{'target': 'stage', 'branch': 'stage'}]}, {'name': 'docs'}])
    monkeypatch.setattr(di.host, 'invoke', host)
    monkeypatch.setattr(di.util, 'task_tag_rx', lambda: r'T-(?P<id>\w+?)-')
    subs = lambda i: [{'id': k, 'status': st[k]} for k, v in T.items() if v[1] == i]
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'id': i, 'name': 'x', 'status': st[i], 'parent': T[i][1], 'description': T[i][3], 'subtasks': subs(i)})
    monkeypatch.setattr(tracker, 'get_comments', lambda i: [{'id': f'{i}{n}', 'date': d, 'text': t} for n, (d, t) in enumerate(T[i][4])])   # None: the read fails
    asked = []
    monkeypatch.setattr(tracker, 'get_tasks', lambda l='', s='', mine=None, everywhere=False: asked.append(everywhere) or [{'id': k, 'name': 'x'} for k in st if st[k] == P])
    holds = {'hold': 'part 2', 'D': 'later', 'H': 'deferred items'}
    jsonio.update_tracking(lambda t: t['tasks'].update({k: {'task': k, 'mrs': v[2], **({'holdPromotion': holds[k]} if k in holds else {})} for k, v in T.items() if v[2]}))
    jsonio.update_task_index('kit', lambda x: x['comments'].update(result='kit0'))
    di.mark_in_test(budget_sec=0)   # the sweep: the whole tracker's promoted tasks, subtasks too
    o = capsys.readouterr().out.splitlines()
    assert asked[0] is True
    off = []
    for k, v in T.items():
        got = [x for x in o if x.split()[1:2] == [k] and x.split()[0] in ('MARK', 'WAIT', 'KEPT', 'SKIP', 'ERROR')]
        if not ((len(got) == 1 and got[0].startswith(v[5])) if st[k] == P else not got):
            off.append((k, v[5], got))
    assert not off, off
    both = next(x for x in o if x.startswith('WAIT  both'))
    assert 'w!3 not live on: stage' in both   # a timeout never hides the other reason
    capsys.readouterr()
    di.mark_in_test(task=['rec', 'old'], budget_sec=1e-9)   # no time: said, never moved
    assert not [x for x in capsys.readouterr().out.splitlines() if x.startswith('SKIP')]
    # the real status write: a promoted parent never moves by its subtasks alone, a replayed write proves nothing; proven, it moves
    monkeypatch.setattr(tracker, '_set_status_raw', lambda i, s, scope='': st.__setitem__(i, tracker.resolve_status(s)) or 'ok')
    st['E1'] = P
    tracker.set_status('E1', 'inTest', '', 'deploy-intest')
    assert st['E1'] == 'in test' and st['E'] == P
    assert task_status.sync_tracker_parent(parent_id='G') is None and st['G'] == P
    assert task_status.send_queued_status('G', 'inTest').startswith('dropped: G') and st['G'] == P
    di.mark_in_test(apply=True, task=['E', 'G'], budget_sec=0)
    assert st['E'] == 'in test' and st['G'] == P and 'MARKED  E ' in capsys.readouterr().out
    di.mark_in_test(apply=True, task=['H', 'H1'], budget_sec=0)   # 12-24: the last subtask moves, its held parent stays
    di.mark_in_test(apply=True, task=['H'], budget_sec=0)
    assert st['H1'] == 'in test' and st['H'] == P
    st.update(E='blocked')   # on hold: as before, it follows its subtasks
    assert task_status.sync_tracker_parent(parent_id='E') and st['E'] == 'in test'
    # the merged MRs tagged with the exact id; a list that was not read is no 'none'
    facts, lst = di._Facts({}, P), [{'iid': 1, 'title': 't-AB: x'}, {'iid': 2, 'source_branch': 'f/T-abc'}, {'iid': 3, 'title': 'xT-ab'}]
    facts.conf = type('C', (), {'tracker_tag': 'T-', 'tracker_repos': ['w']})
    monkeypatch.setattr(di.host, 'invoke', lambda *a, **k: lst)
    assert facts._listed('ab') == ['w!1']
    lst = None
    with pytest.raises(RuntimeError, match='the merged MRs of ab in w were not read'):
        facts._listed('ab')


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
    sw = SimpleNamespace(within=lambda n: n != 'deploy plan', bounded=lambda s, a: calls.append(a) or (lines if '-Task' in a else []))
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
    deploy_supervise.supervise_flags_deploys(auto_fix=True, sw=sw)   # inside both intervals: nothing runs
    assert len(calls) == 2
