"""The github host + ci vendor on recorded gh answers (gh faked behind _kit.proc.run_exe), the github
tracker, inTest only after a recorded deploy (CLI + Set-TrackerStatus), MR keys.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area host-github. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, re
import os.path as osp

import pytest

from helpers import kitfn


def add_deploy_record(kit, target='test', mrs=None):
    """A recorded deploy (of mrs) in a test kit, the proof `tracker status <id> inTest -Deployed test` needs."""
    from datetime import datetime
    p = osp.join(str(kit), '.state', 'deploys.jsonl')
    os.makedirs(osp.dirname(p), exist_ok=True)
    with open(p, 'a', encoding='utf-8', newline='\n') as fh:
        fh.write(json.dumps({'at': datetime.now().isoformat(timespec='seconds'), 'event': 'record', 'target': target, **({'mrs': mrs} if mrs is not None else {})}) + '\n')

HOST_ANSWERS = [   # (regex on gh's 2nd arg, stdout); the old script's switch -Regex order
    (r'pulls/7/files', '[{"filename":"a.txt"},{"filename":"b.txt","previous_filename":"old.txt"}]'),
    (r'pulls/7$', '{"number":7,"title":"T7","state":"open","head":{"ref":"f/x","sha":"abc"},"base":{"ref":"main"},"mergeable":false,"mergeable_state":"dirty",'
                  '"html_url":"https://github.com/o/r/pull/7"}'),   # every field the gh contract needs (kitlib/tests/contracts.py)
    (r'pulls/8$', '{"number":8,"title":"T8","state":"closed","merged_at":"2026-10-15T10:00:00Z","head":{"ref":"f/y","sha":"y8"},"base":{"ref":"main"},'
                  '"merge_commit_sha":"m8","html_url":"https://github.com/o/r/pull/8"}'),
    (r'pulls/13$', '{"number":13,"title":"T13","state":"open","head":{"ref":"f/w","sha":"w13"},"base":{"ref":"main"},"html_url":"https://github.com/o/r/pull/13"}'),   # read before a merge: a no on its branch holds
    (r'pulls\?state', '[{"number":7,"title":"T7","state":"open","head":{"ref":"f/x","sha":"abc"},"base":{"ref":"main"},"html_url":"https://github.com/o/r/pull/7"},'
                      '{"number":9,"title":"T9","state":"open","head":{"ref":"f/z","sha":"z9"},"base":{"ref":"main"},"html_url":"https://github.com/o/r/pull/9"}]'),
    (r'abc/check-runs', '{"check_runs":[{"status":"completed","conclusion":"success"},{"status":"completed","conclusion":"failure","details_url":"https://github.com/o/r/actions/runs/11/job/3"}]}'),
    (r'zzz/status\?', '{"statuses":[{"state":"pending","context":"jenkins"}]}'),
    (r'/check-runs', '{"total_count":0,"check_runs":[]}'), (r'/status\?', '{"total_count":0,"statuses":[]}'),
    (r'branches/main/protection', '{"allow_force_pushes":{"enabled":false},"allow_deletions":{"enabled":false}}'),
    (r'branches/release/protection', '{"allow_force_pushes":{"enabled":true},"allow_deletions":{"enabled":false}}'),
    (r'compare/', '{"merge_base_commit":{"sha":"base1"},"files":[{"filename":"a.txt"}]}'),
    (r'actions/runs\?', '{"workflow_runs":[{"id":11,"head_sha":"m8","created_at":"2026-10-15T11:00:00Z","conclusion":"success"}]}'),
    (r'actions/runs/11/jobs', '{"jobs":[{"id":3,"name":"deploy-staging","conclusion":"success","completed_at":"2026-10-15T11:05:00Z"}]}'),
]


def _gh_host(args, stdin):
    if '-X PUT' in ' '.join(args):
        return '{}'
    if args[:3] == ['pr', 'merge', '13']:
        return (1, '', 'GraphQL: Pull request is not mergeable')
    p = args[1] if len(args) > 1 else ''
    m = re.search(r'branches/(new|locked)/protection', p)
    if m:
        return (1, '', 'gh: Branch not protected (HTTP 404)' if m.group(1) == 'new' else 'gh: Not Found (HTTP 404)')
    return next((out for rx, out in HOST_ANSWERS if re.search(rx, p)), '{}')


@pytest.fixture
def gh_host(kit_conf, fake_exe, monkeypatch):
    monkeypatch.setenv('KIT_NET_TIMEOUT_SEC', '120')   # a slow fake gh under parallel load must not time out into an empty list
    kit_conf({'gitHostType': 'github'})
    return fake_exe('gh', _gh_host)


def _host_checks(calls):
    api, verb = kitfn('_kit.host', 'api'), kitfn('_kit.host', 'invoke')
    m = api('projects/o%2Fr/merge_requests/7')
    m8 = api('projects/o%2Fr/merge_requests/8')
    c = api('projects/o%2Fr/merge_requests/7/changes')
    b = api('projects/o%2Fr/repository/merge_base?refs[]=abc&refs[]=staging')
    p = list(api('projects/o%2Fr/pipelines?ref=staging&per_page=10'))
    j = list(api(f'projects/o%2Fr/pipelines/{p[0]["id"]}/jobs?per_page=100')) if p else []   # no run: only gh-runs fails, never every case
    lst = list(verb('mr.list', {'repo': 'o/r', 'state': 'opened', 'source_branch': 'f/z'}) or [])
    s = verb('ci.status', {'repo': 'o/r', 'sha': 'zzz'}, no_memo=True)
    pr = {br: verb('branch.protect', {'repo': 'o/r', 'branch': br}, no_memo=True) for br in ('main', 'release', 'new', 'locked')}
    verb('mr.merge', {'repo': 'o/r', 'n': 7, 'method': 'merge'})
    bad = verb('mr.merge', {'repo': 'o/r', 'n': 13, 'method': 'merge'})
    from _kit import host
    return {
        'gh-merge-refused': bad is None and host.LAST_FAILED and 'not mergeable' in host.LAST_ERROR,   # never the open PR
        'gh-mr': m['iid'] == 7 and m['state'] == 'opened' and m['source_branch'] == 'f/x' and bool(m['has_conflicts'])
        and m['head_pipeline']['status'] == 'failed' and str(m['head_pipeline']['id']) == '11',
        'gh-merged': m8['state'] == 'merged' and m8['merge_commit_sha'] == 'm8',
        'gh-changes': len(c['changes']) == 2 and c['changes'][1]['old_path'] == 'old.txt',
        'gh-base': b['id'] == 'base1',
        'gh-runs': bool(p and j) and p[0]['sha'] == 'm8' and j[0]['name'] == 'deploy-staging' and j[0]['status'] == 'success',
        'gh-list-head': len(lst) == 1 and lst[0]['iid'] == 9 and any('pulls?state=open' in x and '&head=o%3Af%2Fz' in x for x in calls),   # the server filters: no page-1 miss
        'gh-status-external': s['status'] == 'pending',
        'gh-protect': pr['main'] == 'ok' and str(pr['release']).startswith('failed: protected but force push') and pr['new'] == 'set'
        and str(pr['locked']).startswith('skip: no admin rights') and any(re.search('PUT repos/o/r/branches/new/protection', x) for x in calls),
        'gh-deploy-merge': len([x for x in calls if x.startswith('gh pr merge 7 -R o/r --merge') and '--squash' not in x]) == 1,
    }


@pytest.mark.parametrize('check', ['gh-mr', 'gh-merged', 'gh-changes', 'gh-base', 'gh-runs', 'gh-list-head', 'gh-status-external',
                                   'gh-protect', 'gh-deploy-merge', 'gh-merge-refused'])
def test_github_host(gh_host, check):
    assert _host_checks(gh_host)[check]


@pytest.mark.parametrize('checks, why', [
    ('{"total_count":1,"check_runs":[{"id":1,"status":"in_progress"}]}', ''), ('{"total_count":1,"check_runs":[{"id":1,"status":"completed","conclusion":"failure"}]}', ''),
    ('{"total_count":1,"check_runs":[{"id":1,"status":"completed","conclusion":"skipped"}]}', 'none is green'),
    ('{"total_count":0,"check_runs":[]}', 'no check result'), ((1, '', 'gh: Server Error (HTTP 500)'), 'could not be read'),
    ('{"total_count":1,"check_runs":[{"id":1,"status":"completed","conclusion":"success"}]}', None)])
def test_auto_merge_waits_for_green_in_the_kit(kit_conf, fake_exe, checks, why):
    """gh pr merge --auto merges at once where no check is required: never used; only green checks bring a merge call, pinned to the head (_mr_merge)."""
    kit_conf({'gitHostType': 'github'})
    pr = '{"number":7,"title":"T","state":"open","head":{"ref":"f/x","sha":"abc"},"base":{"ref":"main"},"html_url":"https://github.com/o/r/pull/7"}'
    late = ['queued' if why is None else 'completed']
    calls = fake_exe('gh', lambda args, stdin: checks if 'check-runs' in args[1] else '{"workflow_runs":[{"id":5,"head_sha":"abc","status":"%s"}]}' % late[0] if 'actions/runs?head_sha=abc' in args[1] else '{"total_count":0,"statuses":[]}' if '/status' in args[1] else pr)
    invoke = kitfn('_kit.host', 'invoke')
    merges = lambda: [c for c in calls if c.startswith('gh pr merge')]
    r = invoke('mr.merge', {'repo': 'o/r', 'n': 7, 'sha': 'abc', 'auto': True})
    if why is None:
        checks = checks.replace('success', 'skipped')   # the first job was skipped, later ones are to come
        assert invoke('ci.status', {'repo': 'o/r', 'sha': 'abc'}, no_memo=True)['status'] == 'running'
        checks = checks.replace('skipped', 'success')
        assert not merges() and r['auto_merge'] == 'kit'   # every registered check is green, a run's later jobs have none yet
        late[0] = 'completed'
        invoke('mr.merge', {'repo': 'o/r', 'n': 7, 'sha': 'abc', 'auto': True})
        assert merges() == ['gh pr merge 7 -R o/r --squash --delete-branch --match-head-commit abc']
        return
    assert not merges() and r['auto_merge'] == 'kit' and why in r['auto_why'] and bool(r['auto_why']) == bool(why)
    assert invoke('mr.merge', {'repo': 'o/r', 'n': 7, 'sha': 'old', 'auto': True}) is None   # another head than the reviewed one
    assert invoke('mr.unauto', {'repo': 'o/r', 'n': 7})['iid'] == 7 and not merges()   # not armed on GitHub: nothing to cancel there


@pytest.mark.parametrize('code,err,down', [(0, '', 0), (1, 'GraphQL: refused', 0), (1, 'read: connection reset by peer', 1)])
def test_unauto_cancels_only_githubs_own_auto_merge(kit_conf, fake_exe, code, err, down):
    """An auto-merge armed on GitHub is cancelled there; a refused cancel, or a refused merge, is a failure the caller sees, a lost one counts as down (_unauto, _mr_merge)."""
    from _kit import host
    kit_conf({'gitHostType': 'github'})
    pr = '{"number":7,"title":"T","state":"open","auto_merge":{"merge_method":"squash"},"head":{"ref":"f/x","sha":"abc"},"base":{"ref":"main"},"html_url":"https://github.com/o/r/pull/7"}'
    calls = fake_exe('gh', lambda args, stdin: (code, '', err) if args[:2] == ['pr', 'merge'] else pr)
    was = host._downs()
    host.invoke('mr.unauto', {'repo': 'o/r', 'n': 7})
    assert [c for c in calls if c.startswith('gh pr merge')] == ['gh pr merge 7 -R o/r --disable-auto'] and bool(host.LAST_FAILED) == bool(code) and host._downs() - was == down
    host.invoke('mr.merge', {'repo': 'o/r', 'n': 7, 'sha': 'abc'})
    assert host._downs() - was == 2 * down


# github tracker on recorded answers (the old script's Expect-Each on an expression: no map name); an unknown call fails
def _fx_tracker(fake_exe, fx):
    log = []

    def gh(args, stdin):
        call = ' '.join(args)
        for flag in ('--input', '--body-file'):
            if flag in args and args.index(flag) + 1 < len(args) and osp.isfile(args[args.index(flag) + 1]):
                with open(args[args.index(flag) + 1], encoding='utf-8') as fh:
                    call += ' ' + fh.read()
        log.append(call)
        for rx, out in fx().items():
            if re.search(rx, call):
                return out
        return (1, '', f'404 no fixture: {call}')
    fake_exe('gh', gh)
    return log


def test_github_tracker_view_status_comment_create_list(kit_conf, fake_exe):
    kit_conf({'tracker': {'type': 'github'}})
    fx = {'assignees,body': '{"number":5,"title":"Bug","state":"OPEN","labels":[{"name":"status:In Progress"}],"body":"Part of #1\\n- [ ] #6"}',
          'view 6 ': '{"number":6,"title":"Sub","state":"CLOSED","labels":[]}', 'view 5 .*state,labels': '{"state":"OPEN","labels":[{"name":"status:In Progress"}]}',
          'view 5 .*json body': '{"body":"x"}', '^label create': '', 'edit 5 -R o/r --remove-label status:In Progress --add-label status:in test': 'ok',
          'comment 5 -R o/r --body-file': 'https://github.com/o/r/issues/5#c1', 'create -R o/r --title New one --assignee Ann Lee --label priority:high': 'https://github.com/o/r/issues/9',
          '^issue edit 5 -R o/r --body-file': 'ok', 'list -R o/r .*--label status:in test': '[{"number":7,"title":"A","assignees":[{"login":"ann"}]}]'}
    _fx_tracker(fake_exe, lambda: fx)
    kitfn('_kit.tracker', 'init')('github')
    v = kitfn('_kit.tracker', 'get_task')('o/r#5')
    kitfn('_kit.tracker', 'set_status')('o/r#5', 'inTest', deployed='deploy-intest')
    kitfn('_kit.tracker', 'add_comment')('o/r#5', 'two words')
    n = kitfn('_kit.tracker', 'new_task')(list_id='o/r', name='New one', description='Problem: p\nGoal: g\nItems: A1\nAcceptance: a\nLinks: l',
                                          parent='o/r#5', assignee='Ann Lee', priority=2)
    lst = list(kitfn('_kit.tracker', 'get_tasks')('o/r', 'inTest'))
    assert v['name'] == 'Bug' and v['status'] == 'In Progress' and v['subtasks'][0]['name'] == 'Sub' and v['subtasks'][0]['status'] == 'closed'
    assert str(v['parent']) == '1' and str(n['id'] if isinstance(n, dict) else n) == '9' and lst[0]['name'] == 'A' and lst[0]['assignees'][0]['id'] == 'ann'


def test_github_tracker_comment_ids_edit_delete_and_move(kit_conf, fake_exe):
    kit_conf({'tracker': {'type': 'github'}})
    fx = {'view 5 -R o/r --json comments': '{"comments":[{"author":{"login":"a"},"createdAt":"2026-01-01T00:00:00Z","body":"old","url":"https://github.com/o/r/issues/5#issuecomment-77"}]}',
          'api -X PATCH repos/o/r/issues/comments/77 .*new words': '{"id":77}', 'api -X DELETE repos/o/r/issues/comments/77': ''}
    log = _fx_tracker(fake_exe, lambda: fx)
    kitfn('_kit.tracker', 'init')('github')
    invoke = kitfn('_kit.adapters', 'invoke')
    c = list(kitfn('_kit.tracker', 'get_comments')('o/r#5'))
    e = invoke('tracker', 'github', 'comment-edit', {'id': 'o/r#5', 'comment': c[0]['id'], 'text': 'new words'})
    x = invoke('tracker', 'github', 'comment-delete', {'id': 'o/r#5', 'comment': c[0]['id']})
    assert str(c[0]['id']) == '77' and 'edited' in str(e) and 'deleted' in str(x) and len(log) == 3
    fx.clear()
    fx.update({'view 5 -R o/r --json body': '{"body":"x\\n- [ ] #6"}', '^issue edit 5 -R o/r --body-file': 'ok', '^issue transfer 8 o/r2 -R o/r': 'https://github.com/o/r2/issues/1'})
    fx.update({f'view {n} -R o/r --json number': '{"number":%d,"title":"t","state":"OPEN","url":"https://github.com/o/r/issues/%d","labels":[],"assignees":[],"body":""}' % (n, n) for n in (6, 8)})
    log.clear()
    move = kitfn('_kit.tracker', 'move_task')
    with pytest.raises(RuntimeError, match='cannot be read, nothing moved'):
        move('o/r#9', parent='o/r#5')
    assert not [x for x in log if x.startswith('issue edit')]
    m1, m2, m3 = move('o/r#8', parent='o/r#5'), move('o/r#6', parent='o/r#5'), move('o/r#8', list_id='o/r2')
    with pytest.raises(Exception, match='task-list line on its parent'):
        move('o/r#8', top=True)
    assert m1 == 'moved #8 under #5' and len([x for x in log if x.startswith('issue edit 5')]) == 1 and m2 == 'moved #6 under #5' and m3.startswith('moved #8 to o/r2')
    fx.clear()   # waits on other/repo#6: that repo's issue id, never this repo's #6
    fx.update({'^api repos/o/r/issues/5/dependencies/blocked_by$': '[]', '^api repos/o/r2/issues/6 --jq .id$': '4242',
               '^api -X POST repos/o/r/issues/5/dependencies/blocked_by -F issue_id=4242$': '{}'})
    assert invoke('tracker', 'github', 'dependencies', {'id': 'o/r#5', 'on': ['o/r2#6']}) == ['o/r2#6']


@pytest.mark.smoke
@pytest.mark.real
def test_tracker_comment_file_is_the_body(run, tmp_path):
    f = tmp_path / 'c.md'
    f.write_text('body text\n', encoding='utf-8')
    r = run('crafty', 'tracker', 'comment', 'o/r#12', '-File', str(f), '-Kind', 'comment-deploy', '-ProseOk', 'x', '-DryRun', env={'KIT_TRACKER_TYPE': 'github'})
    assert 'issue comment 12 -R o/r --body "body text' in r.stdout + r.stderr


def test_ci_parse_url(kit_env):
    invoke = kitfn('_kit.adapters', 'invoke')
    got = []
    for tx in ('job `unit` of [run](https://github.com/o/r/actions/runs/77)', 'https://github.com/o/r/actions/runs/77/job/9'):
        u = invoke('ci', 'github', 'parseUrl', {'text': tx}) or {}
        got.append(f"{u.get('run') or ''}/{u.get('job') or ''}")
    assert ' '.join(got) == '77/ 77/9'


def test_github_natives(kit_conf, fake_exe):
    kit_conf({'gitHostType': 'github'})

    def gh(args, stdin):
        p = args[1] if len(args) > 1 else ''
        if re.search('runs/5/jobs', p):
            return ('{"jobs":[{"id":30,"name":"lint","conclusion":"success"},{"id":31,"name":"unit","conclusion":"timed_out","html_url":"https://github.com/o/r/actions/runs/5/job/31",'
                    '"steps":[{"name":"setup","conclusion":"success"},{"name":"test","conclusion":"timed_out"}]}]}')
        if re.search('check-runs/31/annotations', p):
            return '[{"annotation_level":"warning","path":"a.js","start_line":1,"message":"w"},{"annotation_level":"failure","path":"t/x.test.js","start_line":9,"message":"expected 2"}]'
        if re.search('jobs/31/logs$', p):
            return 'ok\nERROR: from log'
        return '{}'
    fake_exe('gh', gh)
    verb = kitfn('_kit.host', 'invoke')
    f = verb('ci.failure', {'repo': 'o/r', 'id': 5})
    refs = []
    for ref in ('#7', 'GH-8', 'o/r2#9'):
        x = verb('mr.parseRef', {'ref': ref, 'repo': 'o/r'})
        refs.append(f"{x['repo']}!{x['n']}")
    got = '|'.join(str(f.get(k, '')) for k in ('job', 'id', 'reason', 'step', 'url', 'excerpt'))
    assert f'{got}|{",".join(refs)}|{verb("mr.parseRef", {"ref": "#7"}) is None}' == \
        'unit|31|timeout|test|https://github.com/o/r/actions/runs/5/job/31|t/x.test.js:9 expected 2|o/r!7,o/r!8,o/r2!9|True'


# ---- inTest only after a deploy (owner 2026-11-27: "for test" set on merged work): the local tracker (none) through the CLI
INTEST_CONF = {'tracker': {'statuses': {'inTest': ['in test', 'for test']}}, 'repos': [{'name': 'webapp', 'aliases': ['web']}]}
HINT = 'inTest only after a deploy: use promoted for merged work'


@pytest.fixture
def tr(kit, run):
    """tr('status', id, ...) -> CompletedProcess of crafty tracker on the local tracker; tr.new(key, ...) -> a task id at promoted."""
    with open(osp.join(kit, 'skills', 'crafty', 'kit.local.json'), 'w', encoding='utf-8') as fh:
        json.dump(INTEST_CONF, fh)

    def t(*a):
        return run('crafty', 'tracker', *a, env={'KIT_TRACKER_TYPE': 'none'})

    def new(key, name, parent='', promote=True):
        r = t('create', '-Key', key, '-List', 'L1', '-Name', name, '-Description', 'd', *(['-Parent', parent] if parent else []))
        tid = json.loads(r.stdout)['id']
        if promote:
            t('status', tid, 'review')
            t('status', tid, 'promoted')
        return tid
    t.new = new
    t.status = lambda tid: json.loads(t('view', tid, '-Json').stdout)['status']
    t.out = lambda r: r.stdout + r.stderr
    return t


def _track(kit, monkeypatch, task, mrs):
    """Update-KitTaskIndex in the CLI's kit: the task's tracked MRs."""
    from _kit import jsonio, paths
    monkeypatch.setattr(paths, 'KIT_DIR', kit)
    jsonio.update_task_index(task, lambda x: x.update(track={'task': task, 'mrs': mrs}))


@pytest.mark.real
def test_intest_refused_without_deploy(tr):
    it1 = tr.new('qa-fx-tracker-intest', 'T intest')
    raw = tr('status', it1, 'for test')
    outs = [raw, tr('status', it1, 'inTest'), tr('status', it1, 'inTest', '-Deployed', 'deploy-intest'), tr('status', it1, 'inTest', '-Deployed', 'nosuch')]
    assert raw.returncode != 0 and tr.status(it1) == 'promoted' and all(HINT in tr.out(r) for r in outs)


def test_set_tracker_status_internal_proof(kit_conf, monkeypatch):
    kit_conf({**INTEST_CONF, 'tracker': {'type': 'none', **INTEST_CONF['tracker']}})
    new, st = kitfn('_kit.tracker', 'new_task'), kitfn('_kit.tracker', 'set_status')
    n = new(list_id='L1', name='T intest', description='d', new_task='qa-fx-tracker-intest')
    tid = n['id'] if isinstance(n, dict) else n
    st(tid, 'review')
    st(tid, 'promoted')
    with pytest.raises(Exception, match='inTest only after a deploy'):
        st(tid, 'inTest')
    st(tid, 'inTest', deployed='deploy-intest')
    assert kitfn('_kit.tracker', 'get_task')(tid, fresh=True)['status'] == 'in test'
    # -Deployed <target>: a recorded MR closed without merging is not missing, beside at least one a record lists
    from _kit import host, jsonio, log
    from crafty.lib import task_status
    log.write_log('deploy-log', 'record', {'target': 'stage', 'mrs': ['webapp!6']})
    said = {}
    monkeypatch.setattr(host, 'invoke', lambda verb, a, **k: said.get(str(a['n'])))
    for mrs, states, miss in ((['web!5', 'web!6'], {'5': 'closed'}, ''), (['web!5', 'web!6'], {'5': 'opened'}, 'webapp!5'),
                              (['web!5', 'web!6'], {'5': 'merged'}, 'webapp!5'), (['web!5', 'web!6'], {}, 'webapp!5'),   # {}: the host gave no answer
                              (['web!5', 'web!7'], {'5': 'closed', '7': 'closed'}, 'webapp!5, webapp!7'),
                              (['web!5', 'web!7'], {'5': 'closed', '7': 'merged'}, 'webapp!7')):
        jsonio.update_task_index(tid, lambda x: x.update(track={'task': tid, 'mrs': mrs}))
        said.clear()
        said.update({n: {'state': s} for n, s in states.items()})
        if miss:
            with pytest.raises(RuntimeError, match=rf'lists its MR\(s\) {miss}: '):
                task_status.in_test_write(tid, 'inTest', 'inTest', 'stage', '')
        else:
            assert task_status.in_test_write(tid, 'inTest', 'inTest', 'stage', '') == 'inTest'


@pytest.mark.parametrize('rows, want', [
    ([(3, 'fix (CU-T1)', 'x', 'main')], ['web!3']), ([(3, 'fix (CU-T1)', 'x', 'production')], []), ([(3, 'fix', 'fix/CU-T1-a', 'main')], ['web!3']),
    ([(3, 'fix (CU-T2)', 'fix/CU-T1-a', 'main')], []), ([(3, 'fix (CU-T1)', 'x', 'f/side'), (4, 'side', 'f/side', 'main')], ['web!3'])],
    ids=['main', 'production-backport', 'tag-in-branch-only', 'title-names-another', 'side-branch'])
def test_task_merged_mrs_names_what_must_be_live(kit_env, monkeypatch, rows, want):
    """The merged MRs a record (web!1) lacks, none that only production gets; a task with no record: the same."""
    from _kit import config, host
    from bossy.lib import deploys
    from crafty.lib import task_status
    monkeypatch.setattr(config.conf(), 'tracker_repos', ['web'])
    monkeypatch.setattr(config.conf(), 'tracker_tag', 'CU-')
    repo = {'target': 'main', 'deploys': [{'target': 'stage', 'branch': 'main'}, {'target': 'live', 'branch': 'main'}, {'target': 'live', 'branch': 'production'}]}
    monkeypatch.setattr(host, 'repo_conf', lambda r, key='', default=None: repo.get(key, default))
    monkeypatch.setattr(deploys, 'no_test_rx', lambda *a, **k: '^(live)$')

    def invoke(verb, a=None, no_memo=False):   # as a real host: search reads titles, never branch names
        return [{'iid': n, 'title': t, 'source_branch': s, 'target_branch': b} for n, t, s, b in rows if a.get('search', '') in t]
    monkeypatch.setattr(host, 'invoke', invoke)
    assert [task_status.task_merged_mrs('T1', o) for o in ({'mrs': ['web!1']}, None)] == [want, want]


@pytest.mark.parametrize('rows, why', [([{'iid': 9, 'title': 'later (CU-T1)'}], r'web!9 merged with its tag, not in its record'),
                                       ([{'iid': 6, 'title': 'recorded (CU-T1)'}, {'iid': 7, 'title': 'deployed (CU-T1)'}], ''),
                                       (None, 'its merged MRs were not read')], ids=['not-deployed', 'deployed', 'host-down'])
def test_deployed_word_covers_merged_mrs_the_record_lacks(kit_env, monkeypatch, rows, why):
    """tracker status <id> inTest -Deployed: a merged MR with the task's tag that its record lacks needs a deploy record too."""
    from _kit import config, host, jsonio, log
    from crafty.lib import task_status
    monkeypatch.setattr(config.conf(), 'tracker_repos', ['web'])
    monkeypatch.setattr(config.conf(), 'tracker_tag', 'CU-')
    monkeypatch.setattr(host, 'invoke', lambda verb, a=None, **k: rows if verb == 'mr.list' else {})
    log.write_log('deploy-log', 'record', {'target': 'stage', 'mrs': ['web!6', 'web!7']})
    jsonio.update_tracking(lambda t: t['tasks'].update({'T1': {'task': 'T1', 'mrs': ['web!6'], 'done': True}}))
    if why:
        with pytest.raises(RuntimeError, match=why):
            task_status.in_test_write('T1', 'inTest', 'inTest', 'stage', '')
    else:
        assert task_status.in_test_write('T1', 'inTest', 'inTest', 'stage', '') == 'inTest'


@pytest.mark.real
def test_intest_allowed_after_recorded_deploy(tr, kit):
    add_deploy_record(kit, 'stage')
    it2 = tr.new('qa-fx-tracker-intest2', 'T intest 2', promote=False)
    forge = tr('status', it2, 'inTest', '-Deployed', ' Deploy-Intest ')
    ok = tr('status', it2, 'inTest', '-Deployed', 'stage')
    assert 'only after a deploy' not in tr.out(ok) and tr.status(it2) == 'in test' and 'only after a deploy' in tr.out(forge)


@pytest.mark.real
def test_intest_needs_every_tracked_mr(tr, kit, monkeypatch):
    add_deploy_record(kit, 'stage')
    it3 = tr.new('qa-fx-tracker-intest3', 'T intest 3')
    _track(kit, monkeypatch, it3, ['web!5', 'web!6'])
    m0 = tr('status', it3, 'inTest', '-Deployed', 'stage')
    add_deploy_record(kit, 'stage', ['web!5'])
    m1 = tr.out(tr('status', it3, 'inTest', '-Deployed', 'stage'))
    add_deploy_record(kit, 'stage', ['grp/web!6'])
    m2 = tr.out(tr('status', it3, 'inTest', '-Deployed', 'stage'))
    assert m0.returncode != 0 and 'lists its MR(s) webapp!5, webapp!6' in tr.out(m0) and 'lists its MR(s) webapp!6' in m1 and 'webapp!5,' not in m1
    assert 'not set' not in m2 and tr.status(it3) == 'in test'


@pytest.mark.real
def test_intest_match_forms(tr, kit, monkeypatch):
    it4 = tr.new('qa-fx-tracker-intest4', 'T intest 4')
    _track(kit, monkeypatch, it4, ['web!5,web!6'])
    add_deploy_record(kit, 'prodx', ['https://git.example.com/grp/webapp/-/merge_requests/5', 'webapp!6'])
    r = tr('status', it4, 'inTest', '-Deployed', 'prodx')
    assert r.returncode == 0 and 'not set' not in tr.out(r) and tr.status(it4) == 'in test'


@pytest.mark.real
def test_raw_board_name_echo(tr):
    it1 = tr.new('qa-fx-tracker-intest', 'T intest')
    assert "'failed testing' -> failedTesting" in tr.out(tr('status', it1, 'failed testing'))


@pytest.mark.real
def test_refused_child_keeps_parent_out(tr):
    ip = tr.new('qa-fx-tracker-intest-p', 'P intest', promote=False)
    ic = tr.new('qa-fx-tracker-intest-c', 'C intest', parent=ip)
    tr('status', ic, 'for test')
    assert tr.status(ip) != 'in test' and tr.status(ic) == 'promoted'
