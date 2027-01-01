"""learny (bossy/lib/learny.py): failed / stopped / waited steps grouped by type (step_failure_groups); which step results count as failed
(bossy/lib/usage.py step_outcome, retried_ok, merge_folders, launch_keys): probes and passed retries are no failure;
the digest file, its parts, the route queue; the run record, the ship job; the live clone pull and upkeep due.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area learny. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json
import os.path as osp

import pytest

from bossy.lib import outcomes


def test_the_first_verdict_of_one_judged_file_wins(kit_env, tmp_path):
    from bossy.lib import learny, outcomes
    it = [{'src': 'signal', 'key': k, 'sig': k, 'n': 2} for k in ('one', 'two')]
    outcomes.ledger_merge(it, outcomes._at('2026-12-05T10:00Z'))
    a, b = it[0]['id'], it[1]['id']
    rj = tmp_path / 'r.json'
    rj.write_text(json.dumps({'applied': [{'edit': f'x [{a}]'}], 'rejected': [{'why': f'not like [{a}]', 'signal': f'[{b}]'}]}), encoding='utf-8')
    assert learny.ledger_judge(str(rj), 'r', outcomes._at('2026-12-06T10:00Z')) == 2
    assert [outcomes.ledger_read()[i]['verdict'] for i in (a, b)] == [learny.LEDGER_VERDICT['applied'], learny.LEDGER_VERDICT['rejected']]


def test_a_should_fix_of_an_earlier_head_survives_the_next_review(kit_env, tmp_path):
    from bossy.lib import learny
    fj = tmp_path / 'f.json'
    for sha, found in (('a' * 40, [{'file': 'f', 'severity': 'should-fix', 'problem': 'p', 'fix': 'x'}]), ('b' * 40, [])):
        learny.part_write('learny-9', 'commit', sha, 1)
        fj.write_text(json.dumps({'sha': sha, 'findings': found}), encoding='utf-8')
        assert learny.learny_part('learny-9', 'review', '', '', '', '', str(fj)) == 0
    learny._owe_findings(learny.jsonio.read_json(learny.state_file('learny-9')), 'b' * 40)
    assert [x.split(' · ')[0].split()[-1] for x in learny.open_todos()] == ['learny-9-aaaaaaa-f1']


def test_a_run_that_adopts_a_branch_takes_its_open_findings(kit_env, monkeypatch):
    from bossy.lib import learny
    learny.part_write('learny-9', 'commit', 'a' * 40, 1)
    learny.part_write('learny-9', 'review', 'a' * 40, 1, findings=[{'id': 'f1', 'sha': 'a' * 40, 'state': 'open', 'severity': 'should-fix'}])
    learny.part_write('learny-8', 'prep', 'q', adopts='learny-9')
    said = {'rev-parse HEAD': 'c' * 40, 'rev-parse --abbrev-ref HEAD': 'kit/x', 'rev-list --count origin/main..HEAD': '1'}
    monkeypatch.setattr(learny.proc, 'run_exe', lambda exe, a=(), **k: type('R', (), {'out': said.get(' '.join(a[2:]), '')})())
    assert learny.learny_part('learny-8', 'commit', 'w', 'kitty-1', 's', '', '') == 0
    assert [x['id'] for x in learny.jsonio.read_json(learny.state_file('learny-8'))['findings']] == ['f1']


def _st(res, typ, role, err='', at='2026-12-05T10:00', mrs=()):
    return {'result': res, 'type': typ, 'label': f'{typ}:a', 'role': role, 'err': err, 'at': at, 'mrAll': list(mrs)}


def test_step_failure_groups_types_and_actions():
    term = "The term 'D:/k/tools/run.cmd' is not recognized as a name of a cmdlet, function, script file, or executable program."
    runs = [{'run': 'b-1', 'kind': 'build', 'mrAll': ['shop-web!7'], 'steps': [
        _st('wait', 'decide', 'steppy', 'PENDING dec-a-1 (no answer within 9 min; wait again)'),
        _st('wait', 'decide', 'steppy', 'PENDING dec-b (no answer within 9 min; wait again)', at='2026-12-05T11:00'),
        _st('fail', 'release', 'steppy', 'Exit code 1\n&: ' + term),
        _st('fail', 'track', 'steppy', term, mrs=['https://gitlab.com/g/shop-api/-/merge_requests/3']),
        _st('fail', 'close', 'checky', 'T1 not published: results.json does not exist.'),
        _st('fail', 'close-retry', 'checky', 'Nothing was published for T1.'),
        _st('stopped', 'handoff', 'devy'),
        _st('pass', 'build', 'devy'),
        _st('fail', 'order', 'steppy', 'x', at='2026-11-01T00:00')]}]   # before since: out
    gs = {(g['result'], g['sig']): g for g in outcomes.step_failure_groups(runs, outcomes._at('2026-12-01T00:00Z'))}
    assert len(gs) == 4 and gs[('wait', 'PENDING')]['n'] == 2 and gs[('wait', 'PENDING')]['action'].startswith('lesson:')
    t = next(g for (r, s), g in gs.items() if 'is not recognized' in s)
    assert t['n'] == 2 and t['kinds'] == 'release 1 track 1' and t['repos'] == 'shop-web 1 shop-api 1' and t['action'].startswith('SCRIPT-FAULTS: class not-found')
    c = gs[('fail', "checky close: the agent's summary")]   # an agent's prose: one type per role and step kind (a retry folds in)
    assert c['n'] == 2 and c['action'].startswith('lesson: bossy.py learn -Skill checky') and 'Nothing was published' not in c['sig']
    assert gs[('stopped', 'no result: the run ended or stopped first')]['action'] == 'kit fix item: the resume / handoff path in workflows/buildy.js'
    two = [{'run': 'b-2', 'steps': [_st('fail', 'check', 'steppy', 'FAILED: kit-tests area red'), _st('fail', 'check', 'steppy', 'FAILED: shop-api build broke')]}]
    assert len(outcomes.step_failure_groups(two)) == 2   # only kit decide words fold to one type
    assert list(gs.values())[0]['n'] >= list(gs.values())[-1]['n'] and outcomes._mr_repo('org/shop-app#12') == 'shop-app'
    from bossy.lib import learny
    assert [learny._mr_repo(x) for x in ('org/shop-api#3', 'https://h/o/p/_git/web/pullrequest/3')] == ['shop-api', 'web']
    # agents' own summaries sharing one guard deny (by agentId) -> one deny group, a kit fix; a classed tool error -> SCRIPT-FAULTS owns it
    dn = [{'agentId': f'a{i}', 'why': f'kit guard: skills/tool/tool.py moved to kitlib/tool/tool.py ({i} calls)'} for i in range(3)]
    j = [{'run': 't-3', 'kind': 'test', 'steps': [dict(_st('fail', 'close', 'checky', f'T{i} not finished, in my words {i}'), aid=f'a{i}', label=f'close:T{i}') for i in range(3)]
          + [dict(_st('fail', 'track', 'steppy', 'bash: -c: line 1: unexpected EOF while looking for matching quote'), aid='a0')]}]   # its own tool error wins over a0's deny
    gj = outcomes.step_failure_groups(j, denies=dn)
    d = next(g for g in gj if g['sig'].startswith('guard deny:'))
    assert len(gj) == 2 and d['n'] == 3 and d['action'].startswith('kit fix item when the deny') and '(+2: t-3 close:T' in d['example'] and not d['owner']
    assert next(g for g in gj if g['owner'] == 'faults')['action'].startswith('SCRIPT-FAULTS: class sh-quote')


def test_stale_line_adds_a_cause_once_archived_or_not(kit_env, tmp_path):
    """stale_line: a cause whose to-do row is done and archived is not added again."""
    from _kit import paths
    stl, calls = {'labels': {'c': ['unused', 'reset it']}, 'causes': {'c': ['a.b']}}, []
    outcomes.stale_line(stl, str(tmp_path / 's.tsv'), False, calls.append)
    assert len(calls) == 1 and calls[0][:3] == ['state', 'todo', 'add']
    with open(calls[0][3][:-3] + '.done.md', 'w', encoding='utf-8') as fh:
        fh.write('# Kit to-do: done rows\n\n- [x] stale-c · one · sha\n')
    assert calls[0][3].startswith(paths.runtime_dir())
    assert outcomes.stale_line(stl, str(tmp_path / 's.tsv'), False, calls.append) and len(calls) == 1


def test_step_outcome_probes_waits_and_passed_retries_are_no_failure():
    no = lambda out, typ='': outcomes.step_outcome({'ok': False, 'output': out}, typ)
    assert no('NO-WORD proof B-T1,run-1: no answered record. Relayed text is no word', 'none-word') == 'pass'   # a probe's 'no'
    assert no('devy-a: no lease held\ndevy-a-x: no lease held', 'release') == 'pass' and no('RECORDED buildy.js run-1 (fnv 9d660847)\nSUM ab', 'record-args-retry') == 'pass'
    w = 'WAITING prepare still running (pid 4, log x.log): run the same command again'
    assert no(w) == 'wait' and no('PENDING dec-a (9 min)') == 'wait' and no('NO-WORD id dec-t-2 a,b: no answered record. Relayed', 'none-word') == 'wait'
    for g in ([_st('wait', 'prepare~wait1', 'steppy', w)], [_st('wait', 'prepare~wait1', 'steppy', '[prepare] job queued\n' + w)]):
        assert outcomes.step_failure_groups([{'run': 't-1', 'steps': g}])[0]['action'] == 'none: a wait slice, run again'
    assert no('LIVE 3: the live clone lags origin/main; relaunch once it is pulled', 'record-args') == 'wait' and no('LIVE 3: lags', 'ship') == 'fail'   # deferred, no failure
    assert outcomes._step_sig(outcomes._fault_admin(), 'NOTE: registering under T1 (MR title)\nERROR: publish failed', 'fail') == 'ERROR: publish failed'   # NOTE = info line
    assert no('MISMATCH: the args file differs') == 'fail' and no('release FAILED: no lease held for x', 'release') == 'fail'
    # review 2026-12-09: a probe line beside a real error, a probe of another step, a refused decision id stay failed
    for out, typ in (('devy-a slot: FAILED wt release: dirty tree\ndevy-a-x: no lease held', 'release'), ('FAILED: finish refused\nNO-WORD proof T1', 'none-word'),
                     ('NO-WORD proof T1', 'ship'), ('NO-WORD id dec-9 T1: answered by revy', 'none-word'), ('ERROR: kit-tests red\n' + w, 'check'),
                     ('RECORDED dec-5 (scope T1)\nERROR: publish failed', 'record-args')):
        assert no(out, typ) == 'fail', out
    assert no('OQ1 is still open. It needs the owner answer on dec-run-planner.', 'spike') == 'wait' and no('OQ1 open, no decision', 'spike') == 'fail'
    assert no('1. answered (A)\n2. open: the owner decides on dec-scope-2', 'spike') == 'wait'   # every line answered or waiting on a decision
    assert no('1. not answered: Read denied on the brief path (brief cites dec-scope-1)', 'spike') == 'fail'
    assert outcomes.step_outcome({'ok': False, 'error': 'x', 'output': 'NO-WORD a'}, 'none-word') == 'fail' and outcomes.step_outcome({'ok': True}) == 'empty'
    assert no('REFUSED debate start: run r-1 had its debate (debate-still-4); 1 per run unless the owner asks', 'debate-start') == 'pass' and no('REFUSED debate start: no such run', 'debate-start') == 'fail'
    assert no('Q1: answered by the owner in dec-a.\nQ3 (logins): OPEN, owner only; asked as dec-login-ask (pending).\nFindings are in the brief.', 'spike') == 'wait'   # 12-25 replay
    assert no('Q1 (reports) is open: the owner has to save the file.\nThis blocks R5.', 'spike') == 'wait'
    for out in ('Q1: not answered: Read denied on the brief path.\nQ2: OPEN, the owner decides', 'ERROR: could not open the brief: the file owner denied access',
                'REFUSED: guard\nQ2: OPEN, owner only', 'Q1: unanswered, the tool timed out.\nQ2: OPEN, owner only', 'Q1: OPEN, needs more code reading\nQ2: OPEN, owner only'):
        assert no(out, 'spike') == 'fail', out
    rs = [{'label': 'close:T1', 'result': 'fail', 'err': 'T1 not published'}, {'label': 'close-retry:T1', 'result': 'pass'},
          {'label': 'close:T2', 'result': 'fail', 'err': 'e'}, {'label': 'close-retry:T2', 'result': 'fail', 'err': 'e'}, {'label': 'close:T3', 'result': 'pass'},
          {'label': 'ship:A1', 'result': 'fail'}, {'label': 'ship:A1@redo2', 'result': 'pass'}, {'label': 'test:T4', 'result': 'fail'}, {'label': 'test:T4~retry1', 'result': 'pass'}]
    assert [s['result'] for s in outcomes.retried_ok(rs)] == ['pass', 'pass', 'fail', 'fail', 'pass', 'pass', 'pass', 'pass', 'pass'] and rs[0]['err'] == ''
    assert rs[0]['retried'] == 'T1 not published' and rs[5]['retried'] == 'fail' and 'retried' not in rs[2]   # the first try's error stays
    lp = outcomes.retried_ok([{'label': 'decide:B1', 'result': 'fail', 'err': 'kit guard crashed'}, {'label': 'decide:B1', 'result': 'wait'}])   # a wait slice ran on
    assert lp[0]['result'] == 'wait' and lp[0]['retried'] == 'kit guard crashed'
    row = lambda i, ss: {'run': 'r', 'id': i, 'label': 'r', 'topic': '', 'mandate': [], 'qaName': '', 'tasks': [], 'mrAll': [], 'kind': 'test', 'started': i, 'status': 'ended',
                         'state': 'ended', 'lastAt': i, 'at': i, 'steps': ss}
    m = outcomes.merge_folders([row('1', [{'label': 'close:T4', 'result': 'fail', 'err': 'e'}]), row('2', [{'label': 'close:T4', 'result': 'pass'}])])   # resumed: a later folder's pass
    assert [s['result'] for s in m['steps']] == ['pass', 'pass'] and m['resumed'] == 1
    f = lambda i, at, lk, rs='': dict(row(i, []), started=at, _lk=lk, _rs=rs)   # a reused run name: one row per launch, its resumes join it
    gl = outcomes.run_launches([f('wf_new', '2026-12-18T10:07', ['self-b']), f('wf_old', '2026-12-14T15:48', ['self-a']), f('wf_res', '2026-12-15T21:04', ['self-a']),
                             f('wf_mid', '2026-12-16T01:00', ['self-c']), f('wf_brief', '2026-12-16T02:00', [], 'wf_old')])
    assert [[r['id'] for r in x] for x in gl] == [['wf_old', 'wf_res', 'wf_brief'], ['wf_mid'], ['wf_new']] and all('_lk' not in r for x in gl for r in x)
    import datetime as dt
    wc, lr = dt.datetime(2026, 12, 14, 15, 48).astimezone(), [{'_file': 'self-x', 'fnv': 'AB', 'run': 'R', 'at': '2026-12-14T15:40:00'}]
    assert outcomes.launch_keys(lr, 'r', 'ab', wc) == ['self-x'] and outcomes.launch_keys([dict(lr[0], at='2026-12-18T10:07:00')], 'r', 'ab', wc) == []   # rewritten by a later launch
    g = outcomes.step_failure_groups([{'run': 't-2', 'steps': [dict(rs[0], role='checky', type='close', at='2026-12-05T10:00')]}])
    hit = lambda t, err, at: outcomes.step_failure_groups([{'run': 'r', 'steps': [{'label': t, 'type': t, 'role': 'steppy', 'result': 'fail', 'err': err, 'at': at}]}])[0]
    old = hit('record-args', 'MISMATCH: the args file differs', '2026-12-21T05:44:00Z')   # fixed causes are marked, a later hit is counted
    assert old['fixed'].startswith('fixed (cb5879eb7') and old['action'].startswith('none: fixed') and hit('record-args', 'MISMATCH: x', '2026-12-22T00:00:00Z')['fixed'].startswith('1 since the fix')
    assert 'fixed' not in hit('record-args', 'no answer', '2026-12-21T05:44:00Z') and 'fixed' not in hit('close', 'finalize: tracker 500', '2026-12-21T05:44:00Z')
    assert len(g) == 1 and g[0]['result'] == 'retried' and g[0]['action'].startswith('friction:') and outcomes.failed_steps(outcomes.MIN, [{'steps': [dict(s, at='2026-12-05T10:00') for s in rs]}]) == 5


def test_digest_file_lands_in_the_given_folder(kit_env, tmp_path):
    """The learny digest is a .md file named digest, in the folder passed in."""
    import datetime
    first = outcomes.digest_file(str(tmp_path))
    assert osp.dirname(first) == str(tmp_path) and first.endswith('.md') and 'digest' in osp.basename(first)
    # a section: its count, only lines the last judged digest did not show, '<n> more' naming the sidecar
    p = outcomes.digest_part('T', ['a', 'b', 'c', 'd'], ['a'], 2, first)
    assert p == ['', '## T (4, 1 unchanged)', '- b', '- c', f"- 1 more: {osp.basename(first)[:-3]}.json"] and outcomes.digest_part('T', []) == []
    side = first[:-3] + '.json'
    with open(side, 'w', encoding='utf-8') as fh:
        json.dump({'at': '2026-12-05T10:00:00+00:00', 'sections': {'T': ['a']}}, fh)
    at = outcomes._at('2026-12-05T10:00:00+00:00')
    assert outcomes.last_digest_sections(str(tmp_path), at) == {'T': ['a']} and outcomes.last_digest_sections(str(tmp_path), at - datetime.timedelta(minutes=1)) == {}
    # the judge queue ranks each section's id lines by weight (hits x agents x runs), the other lines after them
    rows = {'g-00000001': {'status': 'open', 'w': outcomes.rank_weight(2)}, 'g-00000002': {'status': 'open', 'w': outcomes.rank_weight(2, 3, 2)}}
    assert outcomes.route_queue(['## S (3)', '- [g-00000001] a', '- note x', '- [g-00000002] b', '- 1 more: s.json'], rows) == (['## S (3)', '- [g-00000002] b', '- [g-00000001] a', '- note x', '- 1 more: s.json'], 0)


@pytest.mark.real
def test_run_record_commit_review_ship(kit_env, tmp_path, monkeypatch, capsys):
    """learny part records the commit and the review; learny ship refuses an unreviewed HEAD, boards on green tests and marks the shipped group,
    keeps a red run open; the next run adopts a cut one."""
    import os
    import subprocess
    import types
    from bossy.lib import learny
    wt = tmp_path / 'wt'
    git = lambda *a: subprocess.run(['git', '-C', str(wt), *a], check=True, capture_output=True, text=True).stdout.strip()
    wt.mkdir()
    git('init', '-q', '-b', 'main')
    git('config', 'user.email', 'a@b.c')
    git('config', 'user.name', 'a')
    commit = lambda n: ((wt / 'f').write_text(n), git('add', '-A'), git('commit', '-qm', n), git('rev-parse', 'HEAD'))[-1]
    commit('base')
    git('update-ref', 'refs/remotes/origin/main', 'HEAD')
    git('checkout', '-qb', 'kit/learny-5')
    go = lambda *a, **k: (learny.run_learny(*a, prep_run=k.pop('run', 'learny-5'), **k), capsys.readouterr().out)
    kw = dict(part='commit', dir_=str(wt), agent='kitty-5', session='S')
    assert go('part', **kw)[0] == 2 and go('ship')[0] == 2   # before prep, before a commit
    learny.part_write('learny-5', 'prep', 'q.md')
    assert 'nothing ahead' in go('part', **kw)[1]
    sha = commit('one')
    row = {'src': 'signal', 'key': 'k', 'sig': 's', 'n': 1}
    learny.ledger_merge([row], learny.util.now())
    learny._todo_rows('learny-5', [{'proposal': 'fix · it', 'edit': f"e [{row['id']}]"}])
    first = {'proposal': 'fix · it', 'edit': f"e [{row['id']}]"}
    assert learny._todo_rows('learny-5', [{'proposal': 'x', 'edit': 'y'}, first]) == ['TODO learny-5-p2 x', 'TODO learny-5-p1 fix · it'] and len(learny.open_todos()) == 2   # a rerun keeps each row's item, whatever the order
    more = dict(first, edit=first['edit'] + ' [g-0000000b]')   # the judge adds a group to a row: the same item, both ids
    assert learny._todo_rows('learny-5', [more]) == ['TODO learny-5-p1 fix · it'] and len(learny.open_todos()) == 2 and any(row['id'] in x and 'g-0000000b' in x for x in learny.open_todos())
    learny._todo('done', learny.todo_file('learny-5-p2'), 'learny-5-p2')
    assert go('part', **dict(kw, part='work'))[0] == 0 and 'no commit part' in go('part', part='review')[1]
    assert go('part', items='learny-5-p1', **kw)[0] == 0 and 'no review' in go('ship')[1]
    fj = tmp_path / 'f.json'
    fj.write_text(json.dumps({'sha': 'f' * 9, 'findings': []}), encoding='utf-8')
    assert 'it read fffffffff' in go('part', part='review', file=str(fj))[1]   # findings on another commit
    fj.write_text(json.dumps({'sha': sha[:9], 'findings': [{'file': 'f', 'severity': 'nit', 'problem': 'p', 'fix': 'x'}]}), encoding='utf-8')
    assert go('part', part='review', file=str(fj))[0] == 0 and learny.jsonio.read_json(learny.state_file('learny-5'))['findings'][0]['sha'] == sha
    commit('two')
    assert 'not the recorded commit' in go('ship')[1] and go('part', **kw)[0] == 0
    assert f'the last one read {sha[:9]}' in go('ship')[1]   # a fix after the review: it needs a review of its own
    for sev, says in (('blocking', 'holds a blocking finding'), ('should-fix', '')):
        found = [{'file': 'f', 'severity': v, 'problem': 'p', 'fix': 'x'} for v in (sev, 'nit')]
        fj.write_text(json.dumps({'sha': git('rev-parse', 'HEAD'), 'findings': found}), encoding='utf-8')
        assert go('part', part='review', file=str(fj))[0] == 0 and (not says or says in go('ship')[1])
    real, code = learny.proc.run_exe, [1]
    head = ['']   # the branch in the main clone: the test kit may sit inside a real one
    fake = lambda exe, a=(), **k: types.SimpleNamespace(code=0, out=head[0], err='') if '--verify' in a else (types.SimpleNamespace(code=code[0], out='FAILED test_x' if code[0] else '', err='') if 'kit_tests.py' in ' '.join(a) or 'board' in a else real(exe, a, **k))
    monkeypatch.setattr(learny.proc, 'run_exe', fake)
    monkeypatch.setattr(learny.os_, 'start_detached', lambda *a, **k: (learny.run_learny('ship', prep_run='learny-5', worker=True), os.getpid())[1])   # the job ends before its pid is recorded
    rc, tx = go('ship')
    assert rc == 1 and tx.startswith('RED kit_tests exit 1') and 'FAILED test_x' in tx and 'land-job-kit-learny-5.log' in tx and learny.open_todos()
    done, cap, job = learny.os_.start_detached, learny.util.fparam, learny._ship_run
    monkeypatch.setattr(learny.util, 'fparam', lambda k, *a, **o: 30 if k == 'guard.fgTimeoutMaxSec' else cap(k, *a, **o))
    monkeypatch.setattr(learny.os_, 'start_detached', lambda *a, **k: os.getpid())   # a job still at work
    rc, tx = go('ship')
    assert rc == 3 and tx.startswith('WAIT') and 'a ship job tests this branch' in go('part', **kw)[1]
    learny.part_write('learny-5', effects=[])
    monkeypatch.setattr(learny.os_, 'start_detached', lambda *a, **k: -1)   # a job that died
    rc, tx = go('ship')
    assert rc == 1 and 'ended without a result' in tx
    monkeypatch.setattr(learny.util, 'fparam', cap)
    monkeypatch.setattr(learny.os_, 'start_detached', done)
    monkeypatch.setattr(learny, '_ship_run', lambda *a: 1 / 0)
    msgs = []
    monkeypatch.setattr(learny.proc, 'run_exe', lambda exe, a=(), **k: (msgs.append(list(a)) if 'msg' in a else None) or fake(exe, a, **k))
    assert 'RED ship job crashed' in go('ship')[1] and [m[m.index('-Kind') + 1] for m in msgs] == ['red']   # its caller may be gone: this rings
    monkeypatch.setattr(learny.proc, 'run_exe', fake)
    monkeypatch.setattr(learny, '_ship_run', job)
    f = learny.state_file('learny-5')
    assert learny.open_run('learny-6') is None   # written a moment ago: its agent may still be at work
    os.utime(f, (1, 1))
    assert learny.open_run('learny-6')['run'] == 'learny-5' and learny.open_run('learny-5') is None
    learny.part_write('learny-7', 'prep', 'q', adopts='learny-5')
    assert learny.open_run('learny-6') is None   # another run at work took it
    os.remove(learny.state_file('learny-7'))
    code[0] = 0
    monkeypatch.setattr(learny, '_head', lambda w, n=iter([sha2 := git('rev-parse', 'HEAD'), sha2, 'moved']): next(n))
    assert 'HEAD moved' in go('ship')[1]   # tested one commit, HEAD is another: never boarded
    monkeypatch.setattr(learny, '_head', lambda w: sha2)
    from bossy.lib import land_train
    says, asked = ['LAND NOT READY b: 1 org term(s) in its commits:\n  abc1234 zork\nRemove them' + ' x' * 100], []
    monkeypatch.setattr(land_train, 'land_board', lambda *a, sha='': (asked.append((*a, sha)), print('TRAIN line'), print(says[0]))[0])
    assert go('ship') == (1, 'NOT READY LAND NOT READY b: 1 org term(s) in its commits: | abc1234 zork | Remove them' + ' x' * 100 + '\n') and learny.open_todos()   # refused: the whole reason, no marks
    from _kit import work
    from bossy.lib import board
    at, ended = {'run': 'learny-5', 'status': 'left', 'paused': 1}, []   # N587: units its agents left open, another run's, one still at work
    monkeypatch.setattr(board, 'rows', lambda: [{**at, 'agent': 'a'}, {**at, 'agent': 'b', 'run': 'learny-4'}, {**at, 'agent': 'c', 'paused': ''}, {**at, 'agent': 'd', 'status': 'active'}])
    monkeypatch.setattr(work, 'end', lambda e, done=False: ended.append((e['agent'], done)))
    says[0] = 'LAND BOARDED #1 b on a STOPPED train'
    rc, tx = go('ship')
    assert ended == [('a', True)]
    assert asked[-1] == ('kitty-5', 'S', str(wt), 'kit/learny-5', [], False, sha2)   # boards the tested commit or nothing
    assert rc == 0 and tx.startswith('LAND BOARDED') and learny.ledger_read()[row['id']]['status'] == 'fixed'
    left = learny.open_todos()   # boarded with a should-fix finding open: it is owed, not lost
    owe = f'learny-5-{sha2[:7]}-f1'
    assert len(left) == 1 and f'{owe} · f: p Fix: x' in left[0]   # the nit is not owed
    rec = learny.jsonio.read_json(f)
    os.remove(learny.todo_file(owe))
    learny.part_write('learny-5', owed=[])
    assert go('ship')[0] == 0 and owe in ''.join(learny.open_todos())   # the job died after its record, nothing else owed
    learny.part_write('learny-5', owed=rec['owed'])
    learny._owe_findings({**rec, 'findings': [dict(rec['findings'][-2], sha='b' * 40, id='f1')]}, 'b' * 40)
    assert len(learny.open_todos()) == 2   # a later review's f1 is its own item
    for code_ in (owe, 'learny-5-bbbbbbb-f1'):
        learny._todo('done', learny.todo_file(code_), code_)
    os.utime(f, (1, 1))
    train = {}
    monkeypatch.setattr(land_train, 'train_state', lambda fn=None: train)
    assert learny.open_run('learny-6') is None   # boarded: nothing to go on with
    train['trains'] = [{'branches': [{'branch': 'kit/learny-5', 'result': 'BOUNCED', 'why': 'red x'}]}]
    assert learny.open_run('learny-6')['now']['why'] == 'BOUNCED red x'
    n = []
    monkeypatch.setattr(learny.os_, 'start_detached', lambda *a, **k: (n.append(k.get('stdout')), done(*a, **k))[1])
    assert go('ship')[0] == 0 and n == [subprocess.DEVNULL]   # bounced: tested and boarded again, never the old line; the job's own pid on every OS
    train['trains'], head[0], landed = [], 'abc', [False]   # its row scrolled out of the train file
    monkeypatch.setattr(land_train, 'on_main', lambda e, *a, **k: landed[0])
    assert learny.bounced('kit/learny-5') == 'BOUNCED (no train result kept)'
    landed[0] = True
    assert learny.bounced('kit/learny-5') is None   # landed, its commits rewritten by the train
    learny.part_write('learny-8', 'work', 'x', now={'next': 'commit', 'why': 'cut'}, place={'worktree': str(wt), 'branch': 'kit/learny-8'})
    os.utime(learny.state_file('learny-8'), (1, 1))
    assert learny.open_run('learny-9')['run'] == 'learny-8'   # commits without a commit part: gone on with
    git('update-ref', 'refs/remotes/origin/main', 'HEAD')
    assert learny.open_run('learny-9') is None   # an empty branch: nothing to go on with
    learny.part_write('learny-8', 'commit', sha, now={'next': 'none', 'why': 'went on in learny-9'}, place={})
    assert 'went on in learny-9' in go('ship', run='learny-8')[1]   # adopted: a verb line, no traceback
    monkeypatch.setattr(learny, '_head', lambda w: '')
    assert go('ship')[0] == 0   # landed, its worktree gone: still boarded, no refusal


def test_live_clone_pull_and_upkeep_due(kit_env, monkeypatch):
    """The sweep's upkeep pulls a lagging live clone only when no stop holds it, no other run is live and no tracked file changed;
    it is due by lint.sweepHours."""
    import datetime, types
    from bossy.lib import learny
    st, calls, live = {'rev-list': '2', 'status': '', 'rev-parse': ''}, [], []
    monkeypatch.setattr(outcomes.proc, 'run_exe', lambda exe, a, timeout=0, **k: calls.append(a[2]) or types.SimpleNamespace(code=0, out=st.get(a[2], ''), err=''))
    monkeypatch.setattr(learny, '_json_files', lambda *a: live)
    monkeypatch.setattr(outcomes.util, 'holder_alive', lambda l: True)
    assert outcomes.live_clone_lag('t1') == 'not a clone, lag unknown' and 'fetch' not in calls   # a test kit inside a clone: never its parent repo
    st['rev-parse'] = outcomes.paths.KIT_DIR
    assert outcomes.live_clone_lag('t1') == 'BEHIND 2: pulled' and calls[-1] == 'pull'
    live.append({'run': 'b1'})
    assert outcomes.live_clone_lag('t1') == 'BEHIND 2: not pulled (1 other run(s) live)' and outcomes.live_clone_lag('b1') == 'BEHIND 2: pulled'
    real = outcomes.config.setting
    monkeypatch.setattr(outcomes.config, 'setting', lambda k, d=None: True if k == 'launch.pullWhileLive' else real(k, d))   # dec-pull-landed: pull with runs live
    assert outcomes.live_clone_lag('t1') == 'BEHIND 2: pulled'
    st['status'] = ' M kitlib/x.py'
    assert outcomes.live_clone_lag('t1') == 'BEHIND 2: not pulled (tracked changes in the live clone)' and outcomes.live_clone_lag('t1', paused=True).endswith('(a stop holds auto-fixes)')
    st['status'] = ''
    monkeypatch.setattr(outcomes.config, 'setting', real)
    live.clear()
    st['status'] = ' M kitlib/x.py'
    assert outcomes.live_clone_lag('t1') == 'BEHIND 2: not pulled (tracked changes in the live clone)'
    st['status'] = ''
    assert outcomes.live_clone_lag('', paused=True) == 'BEHIND 2: not pulled (a stop holds auto-fixes)'
    from _kit import jsonio
    for lag, due in (('BEHIND 2: pull failed: no', 'pull'), ('fetch failed, lag unknown', 'pull'), ('current', '')):   # N241: a failed pull is tried again
        jsonio.write_atomic(learny._upkeep_file(), jsonio.compact({'at': learny._stamp(learny.util.now()), 'live': lag}))
        assert learny.upkeep_due() == due, lag
    from bossy.lib import supervise
    got, advice = [], []
    sw = types.SimpleNamespace(within=lambda *a: False, auto_fix=False, flag=lambda *a, **k: got.append(a[1]) or advice.append(a[2]))
    for doc, said in (({'rc': 0, 'live': 'BEHIND 2: pull failed: no', 'lint': ['kitbag lint: 3 problem(s) in k']}, ['upkeep: live clone: BEHIND 2: pull failed: no', 'upkeep: kitbag lint: 3 problem(s) in k']),
                      ({'rc': 1, 'live': 'current', 'lint': ['Traceback']}, ['upkeep: kitbag lint did not finish: exit 1']),
                      ({'rc': 0, 'live': 'BEHIND 2: pulled', 'lint': ['kitbag lint: 0 problem(s) in k']}, [])):   # N241: flagged each sweep until it is clean
        jsonio.write_atomic(learny._upkeep_file(), jsonio.compact(doc))
        got.clear()
        supervise.sec_tracker_checks(sw)
        assert [g for g in got if 'upkeep' in g] == [f'background {x}' for x in said], doc
    assert advice and all('bossy.py upkeep' in x for x in advice), advice
    outcomes.upkeep(no_pull=True)   # the sweep's upkeep: lag + lint into the file learny prep reads
    assert (outcomes.jsonio.read_json(outcomes._upkeep_file()) or {}).get('live') == 'BEHIND 2: not pulled (a stop holds auto-fixes)'
    st['rev-list'] = '0'
    assert outcomes.live_clone_lag('t1') == 'current'
    now = outcomes.util.now()
    for age, lag, due in ((7, '', 'lint'), (1, '', ''), (1, 'BEHIND 2: not pulled (1 other run(s) live)', 'pull')):   # a held pull retries each sweep
        outcomes.jsonio.write_atomic(outcomes._upkeep_file(), json.dumps({'at': (now - datetime.timedelta(hours=age)).isoformat(), 'live': lag, 'lint': ['kitbag lint: 0']}))
        assert outcomes.upkeep_due() == due
    st['rev-list'] = '2'
    outcomes.upkeep(pull_only=True)
    assert (outcomes.jsonio.read_json(outcomes._upkeep_file()) or {}) == {'at': (now - datetime.timedelta(hours=1)).isoformat(), 'live': 'BEHIND 2: pulled', 'lint': ['kitbag lint: 0']}


@pytest.mark.real
def test_a_kit_worktree_is_sent_to_the_live_clones_learny(tmp_path, monkeypatch, capsys):
    import subprocess
    from _kit import paths
    from bossy.lib import learny
    run = lambda *a: subprocess.run(['git', *a], check=True, capture_output=True, cwd=str(tmp_path))
    run('init', '-q', '-b', 'main', 'main')
    run('-C', 'main', '-c', 'user.email=a@b.c', '-c', 'user.name=a', 'commit', '-q', '--allow-empty', '-m', 'base')
    run('-C', 'main', 'worktree', 'add', '-q', str(tmp_path / 'wt'), '-b', 'kit/x')
    monkeypatch.setattr(paths, 'KIT_DIR', str(tmp_path / 'wt'))
    for verb in ('prep', 'done', 'part', 'ship'):
        assert learny.run_learny(verb, prep_run='r') == 1
        out = capsys.readouterr().out
        assert f'REFUSED learny {verb}' in out and osp.join('main', 'kitlib', 'bossy', 'bossy.py') in out, out
