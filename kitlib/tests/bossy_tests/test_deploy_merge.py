"""deploy merge (bossy/lib/deploy_merge.py): the MR title on every path; a resumed, resolved worktree opens its deploy MR. Usage: python -X utf8 kitlib/tests/kit_tests.py --area deploy-merge. Exit codes: pytest's (0 pass, 1 a test failed).
Folder bossy_tests: a kitlib/tests/bossy folder shadows the skills/bossy package under --import-mode=importlib."""

import pytest

from _kit.proc import ExeResult


def _ctx(**kw):
    c = dict(repo='/repo', rc={'name': 'web', 'ci': {'mrPipelines': False}}, dep={'target': 'staging', 'branch': 'staging'}, from_='main',
             to='staging', src='origin/main', pin='', env_name='staging', env_slug='staging', bp='deploy/', dmm='merge',
             dmm_text='a merge commit, squash off', ha={'repo': 'g/web', 'type': 'gitlab'}, mr=True, mrs=[], decision='', agent='', check='',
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
    """A resumed, resolved deploy worktree opens its deploy MR under the default title."""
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


def test_merge_reuses_its_clean_worktree(kit_env, monkeypatch, tmp_path):
    """An earlier merge's clean worktree on the deploy branch is reset, never checked out anew; dirty or own commits: not reused."""
    from bossy.lib import deploy_merge as dm, util
    seen, state = [], {'status': '', 'own': '0'}

    def git(*a, cwd=None, **k):
        seen.append(a)
        out = {'worktree': f'worktree {tmp_path}\nbranch refs/heads/deploy/staging', 'status': state['status'], 'rev-list': state['own']}.get(a[0], '')
        return ExeResult(0, out, '')
    monkeypatch.setattr(util, 'git', git)
    monkeypatch.setattr(util, 'kit_cmd', lambda *a, **k: seen.append(('kit_cmd',) + tuple(a[1])) or ExeResult(0, '', ''))
    assert dm.deploy_reusable('/repo', 'deploy/staging', 'staging') == str(tmp_path)
    assert dm._branch(_ctx(mr=False)) == 0   # ahead 0: nothing to merge, the worktree stays
    assert not [x for x in seen if x[0] == 'kit_cmd'] and ('reset', '-q', '--hard', 'origin/staging') in seen
    state['status'] = ' M a.py'
    assert dm.deploy_reusable('/repo', 'deploy/staging', 'staging') == ''
    state.update(status='', own='2')
    assert dm.deploy_reusable('/repo', 'deploy/staging', 'staging') == ''


def test_pushed_merge_is_reused_not_refused(kit_env, monkeypatch, tmp_path):
    """A squash-merged deploy (its commit on origin/<br>, not in origin/<to>) is reset, never REFUSED; an unpushed resolution still is."""
    from bossy.lib import deploy_merge as dm, util
    pushed = {'v': '0'}

    def git(*a, cwd=None, **k):
        if a[0] == 'merge-base':
            return ExeResult(1, '', '')
        out = {'worktree': f'worktree {tmp_path}\nbranch refs/heads/deploy/staging', 'rev-list': pushed['v'] if 'origin/deploy/staging..HEAD' in a else '1'}.get(a[0], '')
        return ExeResult(0, out, '')
    monkeypatch.setattr(util, 'git', git)
    assert dm.deploy_resolved('/repo', 'deploy/staging', 'origin/main', 'staging') == ''
    assert dm.deploy_reusable('/repo', 'deploy/staging', 'staging') == str(tmp_path)
    pushed['v'] = '1'
    assert dm.deploy_resolved('/repo', 'deploy/staging', 'origin/main', 'staging').startswith('REFUSED')
    assert dm.deploy_reusable('/repo', 'deploy/staging', 'staging') == ''


def test_config_refusals_exit_1(kit_env, kit_conf, capsys, tmp_path, monkeypatch):
    """A config or state refusal prints REFUSED <verb> and exits 1 (2 = usage only): deploy merge without a deploys[].branch, a schedule with nothing to deploy."""
    from bossy.lib import deploy_merge as dm, deploy_schedule as ds
    kit_conf({'repos': [{'name': 'svc', 'checkout': str(tmp_path), 'deploys': [{'target': 'env-a', 'awsStack': 'stack-a'}]}]})
    assert dm.deploy_merge(repo=str(tmp_path), to='env-a') == 1 and capsys.readouterr().out.startswith('REFUSED deploy merge: deploys[] target env-a has no branch')
    assert ds.schedule(['env-a'], [], [], [], [], '', '') == 1 and 'REFUSED deploy schedule: nothing for an agent' in capsys.readouterr().out
    assert ds.schedule(['env-a'], [], [], [], [], '', 'dec-nope') == 1 and 'REFUSED deploy schedule: decision dec-nope not found' in capsys.readouterr().out
    # deploy run / merge with no -Decision: only the standing auto word is checked (decide check, no -Id); production needs its own key
    from types import SimpleNamespace as NS
    from bossy.lib import deploys
    kit_conf({'deploy': {'triggers': {'svc': 'auto'}}, 'repos': [{'name': 'svc', 'deploys': [{'target': 'svc-a', 'branch': 'a'}, {'target': 'svc-p', 'production': True, 'branch': 'p'}]}]})
    seen = []
    monkeypatch.setattr(deploys.util, 'kit_cmd', lambda s, a, **k: seen.append(a) or NS(out='NO-WORD deploy', code=1))
    assert [deploys.deploy_run(t, '', [], '', '') for t in ('svc-a', 'svc-p')] == [1, 1] and 'REFUSED deploy run -To svc-p' in capsys.readouterr().out
    assert [dm.deploy_merge(repo='/r', to=t, from_='main') for t in ('svc-a', 'svc-p')] == [1, 1] and 'REFUSED deploy merge -To svc-p' in capsys.readouterr().out
    assert dm.deploy_pick(repo='/r', to='svc-p', mrs=['svc!9'], from_='main') == 1 and 'REFUSED deploy pick -To svc-p' in capsys.readouterr().out
    assert ds.schedule(['svc-a'], [], [], [], [], '', '') == 1 and 'REFUSED deploy schedule: no person' in capsys.readouterr().out   # auto, held
    chk = ['decide', 'check', '-Gate', 'deploy', '-Item', 'svc-a']
    assert seen == [chk, *[chk + ['-Repo', 'svc']] * 2, chk]
    monkeypatch.setattr(deploys.util, 'kit_cmd', lambda s, a, **k: NS(out='', code=1))
    assert dm.deploy_word('svc-a', 'dec-x')[0] == '' and dm.deploy_word('svc-a', 'dec-x')[1]   # no output: never a word
    # one refusal text per cause on every route: an MR outside the pin, a pin with no -Mrs; an alias of a covered MR passes
    kit_conf({'repos': [{'name': 'svc', 'aliases': ['s'], 'checkout': str(tmp_path), 'deploys': [{'target': 'env-a', 'branch': 'a'}]}]})
    monkeypatch.setattr(deploys.util, 'kit_cmd', lambda s, a, **k: NS(out='WORD d', code=0))
    monkeypatch.setattr(dm, 'decision_pin', lambda i: {'pinned': True, 'mrs': ['svc!4']})
    routes = (lambda m: deploys.deploy_run('env-a', '', m, 'd', ''), lambda m: ds.schedule(['env-a'], m, [], [], [], '', 'd'),
              lambda m: dm.deploy_merge(repo=str(tmp_path), to='env-a', from_='main', mrs=m, decision='d'))
    for go in routes:
        for m, why in ((['svc!5'], 'word d does not cover svc!5 (its pin: svc!4)'), ([], 'word d is pinned to MRs (svc!4); pass -Mrs')):
            assert go(m) == 1 and why in capsys.readouterr().out, (m, why)
    assert dm.pin_refusal('d', ['s!4'])[1] == ''
    from crafty.lib import process_gates as pg
    assert [pg.deploy_pin_covers({'not': ['svc!5']}, m) for m in ('svc!5', '!5', '!6')] == [False, False, True]   # a bare ref may be the excluded MR
    with monkeypatch.context() as mp:   # no -Decision: the person's word the auto check picked limits run, merge and pick; a -Decision with no -Agent is used all the same
        used = []
        mp.setattr('bossy.lib.deploy_supervise.auto_word', lambda e: True)
        mp.setattr(dm, 'decision_pin', lambda i: {'pinned': True, 'not': ['svc!5'], 'mrs': []} if i == 'dec-9' else {})
        mp.setattr(deploys.util, 'kit_cmd', lambda s, a, **k: used.append('-Use' in a) or NS(out='WORD dec-9 (deploy env-a): "yes but not svc!5"', code=0))
        for go in (lambda: deploys.deploy_run('env-a', '', ['svc!5'], '', ''), lambda: dm.deploy_merge(repo=str(tmp_path), to='env-a', from_='main', mrs=['svc!5']),
                   lambda: dm.deploy_pick(repo=str(tmp_path), to='env-a', mrs=['svc!5'], from_='main')):
            assert go() == 1 and 'word dec-9 does not cover svc!5' in capsys.readouterr().out
        assert not any(used) and dm.deploy_word('env-a', 'dec-8', use=True)[0] and used[-1]
    sent = []   # the agent goes to decide check only with a -Decision (its spent word must not outrank a recorded no), never from pick's pre-check
    monkeypatch.setattr(deploys.util, 'kit_cmd', lambda s, a, **k: sent.append('-Agent' in a) or NS(out='NO-WORD d', code=1))
    monkeypatch.setattr('bossy.lib.deploy_supervise.auto_word', lambda e: 'auto')
    monkeypatch.setattr(dm, 'decision_pin', lambda i: {})
    for d, want in (('', [False] * 5), ('d', [True, True, False])):   # '': merge and pick read the picked word's pin first
        sent.clear()
        assert [deploys.deploy_run('env-a', '', ['svc!4'], d, 'o-1'), dm.deploy_merge(repo=str(tmp_path), to='env-a', from_='main', mrs=['svc!4'], decision=d, agent='o-1'),
                dm.deploy_pick(repo=str(tmp_path), to='env-a', mrs=['svc!4'], from_='main', decision=d, agent='o-1')] == [1] * 3 and sent == want
    # deploys[].inTest: a production target deploy intest probes; plan, triggers and words still see production
    import re
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'crit', 'production': True, 'inTest': True}, {'target': 'prod', 'production': True}]}]})
    assert deploys.intest_targets() == {'crit'} and re.search(deploys.no_test_rx(), 'crit') and re.search(deploys.no_test_rx(True), 'crit')
    assert not re.search(deploys.no_test_rx(intest=True), 'crit') and re.search(deploys.no_test_rx(intest=True), 'prod')


def test_merge_waits_until_mergeable(kit_env, monkeypatch, capsys):
    """A fresh deploy MR is merged only once the host has computed mergeability."""
    from bossy.lib import deploy_merge as dm
    from crafty.lib import process_gates as pg
    reads, calls = iter(['checking', 'unchecked', 'mergeable']), []

    def invoke(verb, a=None, no_memo=False):
        calls.append(verb)
        if verb == 'mr.merge':
            return {'state': 'merged', 'merge_commit_sha': 'abcdef12'} if calls.count('mr.get') == 3 else {'state': 'opened'}
        return {'state': 'opened', 'sha': 's', 'detailed_merge_status': next(reads)}
    monkeypatch.setattr(dm.khost, 'invoke', invoke)
    monkeypatch.setattr(pg, 'wait_backoff', lambda *a: None)
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **k: ('WORD config', ''))
    assert dm._merge_on_green(_ctx(wait_minutes=1), 7, 'u', {}, 0) == 0
    assert calls == ['mr.get'] * 3 + ['mr.merge'] and 'merged deploy MR u' in capsys.readouterr().out


def test_one_word_merges_one_deploy_mr(kit_env, monkeypatch, capsys):
    """A word's row keeps its deploy MR: that MR resumes, a second one is refused before the push and at the merge until the first is closed; a
    no given during the wait for green stops the merge; a tag is one deploy too."""
    from helpers import set_json
    from _kit import paths
    from bossy.lib import deploy_merge as dm, util
    set_json(f"{paths.kit_path('decisions', create=True)}/dec-1.json", {'id': 'dec-1', 'status': 'answered', 'gate': 'deploy', 'item': 'staging', 'answer': 'yes'})
    st, calls, word = {'7': 'opened', '8': 'opened'}, [], ['']

    def invoke(verb, a=None, no_memo=False):
        calls.append((verb, str(a.get('n') or '')))
        if verb == 'mr.merge':
            st[str(a['n'])] = 'merged'
        return {'state': st[str(a['n'])], 'sha': 's', 'detailed_merge_status': 'mergeable'}
    monkeypatch.setattr(dm.khost, 'invoke', invoke)
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **k: ('', word[0]) if word[0] else ('WORD d', ''))
    monkeypatch.setattr(util, 'git', lambda *a, **k: calls.append(a) or ExeResult(0, 'abc1234', ''))
    go = lambda iid: dm._merge_on_green(_ctx(decision='dec-1', wait_minutes=1), iid, 'u', {}, 0)
    word[0] = 'dec-2 answered no'
    assert go(7) == 1 and 'dec-2 answered no' in capsys.readouterr().out and st['7'] == 'opened'
    word[0] = ''
    assert go(8) == 1 and 'already serves web -> staging (!7)' in capsys.readouterr().out   # !7 is open: finish that one
    assert go(7) == 0 and go(7) == 0 and [c for c in calls if c[0] == 'mr.merge'] == [('mr.merge', '7')]   # merged, then resumed: merged already
    calls.clear()
    assert go(8) == 1 and dm._open_mr(_ctx(decision='dec-1'), '/wt', 'deploy/staging', '', '3') == 1 and not [c for c in calls if c[0] in ('mr.merge', 'push')]
    assert dm._open_mr(_ctx(decision='dec-gone'), '/wt', 'deploy/staging', '', '3') == 1 and 'unreadable' in capsys.readouterr().out
    st['7'] = 'closed'   # never went out
    assert go(8) == 0
    tag = lambda t: dm._tag('/repo', {'tag': t}, 'main', 'origin/main', 'live', True, dict(repo='/repo', rc={'name': 'web'}, env_name='live', to='', decision='dec-1', ha={}))
    assert [tag('v1'), tag('v1'), tag('v2')] == [0, 0, 1] and 'v2 not pushed' in capsys.readouterr().out


def test_cherry_pick_mr_on_the_deploy_branch_merges_as_is(kit_env, monkeypatch, capsys):
    """-Mrs targeting the deploy branch itself: every commit needs an equal patch on the source line (a trailer is no proof), at or before a commit-pinned word; the head must not move."""
    from bossy.lib import deploy_merge as dm, util
    from crafty.lib import process_gates as pg
    st = {'cherry': {'origin/main': '- h1', 'aaaaaaa1': '- h1'}, 'sha': 'h1', 'merged': []}

    def git(*a, cwd=None, **k):
        out = {'rev-list': 'h1', 'cherry': st['cherry'].get(a[1], ''), 'rev-parse': 'aaaaaaa1', 'remote': 'https://h/g/java.git'}.get(a[0], '')
        return ExeResult(0, out, '')

    def invoke(verb, a=None, no_memo=False):
        if verb == 'mr.merge':
            st['merged'].append(a['sha'])
            return {'state': 'merged', 'merge_commit_sha': 'abcdef12'}
        return {'state': 'opened', 'sha': st['sha'], 'target_branch': 'prod', 'source_branch': 'pick', 'web_url': 'u', 'detailed_merge_status': 'mergeable'}
    cfg = {'repos': [{'name': 'java', 'checkout': '/repo', 'ci': {'mrPipelines': False}, 'deploys': [{'target': 'prod', 'branch': 'prod'}]}]}
    monkeypatch.setattr(util, 'git', git)
    monkeypatch.setattr(dm.khost, 'invoke', invoke)
    monkeypatch.setattr(dm.config, 'value', lambda k, d=None, *a: cfg.get(k, d))
    monkeypatch.setattr(dm, '_host_ha', lambda repo, rc: {'repo': 'g/java', 'type': 'gitlab'})
    monkeypatch.setattr(dm, 'decision_pin', lambda i: {'pinned': True, 'mrs': ['java!9']})
    monkeypatch.setattr(pg, 'deploy_pin_covers', lambda wp, m: True)
    monkeypatch.setattr(util, 'kit_cmd', lambda *a, **k: ExeResult(0, 'WORD ok', ''))
    monkeypatch.setattr(pg, 'deploy_row', lambda *a: '')
    go = lambda **k: dm.deploy_merge(repo='/repo', to='prod', from_='main', mr=True, mrs=['java!9'], decision='d', **k)
    assert go() == 0 and st['merged'] == ['h1']
    assert dm._direct_mrs({'repo': 'g/java'}, {'name': 'java'}, ['web!9'], 'prod') == ({}, False)   # another repo's ref is no MR of this checkout
    assert go(check='x') == 1 and st['merged'] == ['h1']   # -Check has no worktree on this route
    monkeypatch.setattr(dm, 'decision_pin', lambda i: {'pinned': True, 'mrs': ['java!9'], 'commit': 'p1'})
    st['cherry']['aaaaaaa1'] = '+ h1'   # a pick not at or before the word's commit
    assert go() == 1 and st['merged'] == ['h1'] and 'pinned at p1' in capsys.readouterr().out
    monkeypatch.setattr(dm, 'decision_pin', lambda i: {'pinned': True, 'mrs': ['java!9']})
    st['cherry']['origin/main'] = '+ h1'   # no equal patch (a forged trailer proves nothing): refused
    assert go() == 1 and st['merged'] == ['h1'] and 'no equal patch' in capsys.readouterr().out
    cfg['repos'][0]['deploys'][0]['branch'] = 'deploy-prod'   # no -Commit, no -Mrs: the source line's head merges
    monkeypatch.setattr(dm, 'decision_pin', lambda i: {})
    monkeypatch.setattr(dm, '_branch', lambda c: 7 if (c['src'], c['pin']) == ('origin/main', '') else 1)
    assert dm.deploy_merge(repo='/repo', to='prod', from_='main', decision='d') == 7


@pytest.mark.real   # real git: the pick applies or refuses a patch on the deploy tip
def test_pick_makes_the_cherry_pick_mr(kit_env, kit_conf, monkeypatch, capsys, origin_clone):
    """deploy pick: a merged main-line MR's squash commit lands on the deploy branch tip (no worktree), pushed as deploy/<env>-pick-<iid>,
    the MR into the deploy branch opened and handed to deploy merge's cherry-pick path; a commit that does not apply is refused, nothing pushed."""
    from bossy.lib import deploy_merge as dm
    from helpers import git
    _, co = origin_clone()
    g = lambda *a: git(co, *a).stdout.strip()   # noqa: E731

    def put(name, text, msg):
        (co / name).write_text(text, encoding='utf-8')
        g('add', name), g('commit', '-q', '-m', msg)
        return g('rev-parse', 'HEAD')
    base = put('a.txt', 'l1\nl2\nl3\nl4\nl5\n', 'base')
    g('push', '-q', 'origin', 'HEAD:main', 'HEAD:crit')
    put('b.txt', 'other\n', 'feat: not picked')
    fix = put('a.txt', 'l1\nl2\nl3\nl4\nfix\n', 'fix: the one fix')
    g('push', '-q', 'origin', 'HEAD:main')
    kit_conf({'repos': [{'name': 'svc', 'checkout': str(co), 'target': 'main', 'deploys': [{'target': 'crit', 'branch': 'crit', 'production': True}]}]})
    made, handed = [], []
    monkeypatch.setattr(dm, '_host_ha', lambda repo, rc: {'repo': 'g/svc', 'type': 'gitlab'})
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **k: ('WORD config (deploy crit)', ''))
    reply = {'mr.get': {'state': 'merged', 'target_branch': 'main', 'squash_commit_sha': fix}, 'mr.list': []}
    monkeypatch.setattr(dm.khost, 'invoke', lambda verb, a=None, **k: reply[verb] if verb in reply else made.append(a) or {'iid': 50, 'web_url': 'u50'})
    monkeypatch.setattr(dm, 'deploy_merge', lambda **k: handed.append(k) or 0)
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 0
    head = g('rev-parse', 'origin/deploy/crit-pick-9')
    assert g('rev-parse', f'{head}^') == g('rev-parse', 'origin/crit') and g('show', f'{head}:a.txt').endswith('l4\nfix') and 'b.txt' not in g('ls-tree', '--name-only', head)
    assert [(m['source'], m['target']) for m in made] == [('deploy/crit-pick-9', 'crit')] and handed[0]['mrs'] == ['svc!50'] and handed[0]['picks'] == {'svc!50': ['svc!9']}
    for ref in (head, fix):   # live already, as a pick or by ancestry: nothing to pick
        g('push', '-q', 'origin', '-f', f'{ref}:crit')
        assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 0 and 'nothing to pick' in capsys.readouterr().out
    g('checkout', '-q', '-b', 'c', base), put('a.txt', 'l1\nl2\ncrit\nl4\nl5\n', 'crit'), g('push', '-q', 'origin', '-f', 'HEAD:crit')
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 0 and len(made) == 2   # a diverged context line: a clean pick still passes
    put('a.txt', 'l1\nl2\ncrit\nl4\nown\n', 'crit own'), g('push', '-q', 'origin', '-f', 'HEAD:crit')
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 1 and 'does not apply cleanly' in capsys.readouterr().out and len(made) == 2


@pytest.mark.real
def test_a_left_out_mr_goes_out_only_when_git_proves_it_is_not_in(kit_env, monkeypatch, origin_clone):
    """carries_left_out: each shape of svc!5 in main (p = the deploy branch) -> 'out' it ships without it, 'in' the code has it (a revert counts only by its sha), 'held' neither can be proven and the refusal says why."""
    from bossy.lib import deploy_merge as dm
    from crafty.lib import process_gates as pg
    from helpers import git
    _, co = origin_clone()
    g, mr = lambda *a: git(co, *a).stdout.strip(), {}   # noqa: E731
    put = lambda name, text, msg='x': ((co / name).write_text(text, encoding='utf-8'), g('add', '-A'), g('commit', '-q', '-m', msg), g('rev-parse', 'HEAD'))[3]   # noqa: E731
    cut = lambda msg, *names: (g('rm', '-q', *names), g('commit', '-q', '-m', msg))   # noqa: E731
    base = put('a.txt', ''.join(f'l{i}\n' for i in range(30)), 'base')
    monkeypatch.setattr(pg, 'deploy_left_out', lambda d, envs: [({'id': 'dec-n', 'answer': 'no', 'item': 'svc!5'}, 'svc!5')])
    monkeypatch.setattr(dm, '_host_ha', lambda repo, rc: {'repo': 'g/svc', 'type': 'gitlab'})
    monkeypatch.setattr(dm.khost, 'invoke', lambda v, a=None, **k: dict(mr))

    def five(text='five\n', name='five.txt', **k):   # svc!5 squashed into the branch checked out
        b, c = g('rev-parse', 'HEAD'), put(name, text, 'feat: five (!5)')
        mr.clear(), mr.update({'state': 'merged', 'squash_commit_sha': c, 'sha': c, 'target_branch': g('rev-parse', '--abbrev-ref', 'HEAD'), 'diff_refs': {'base_sha': b}, **k})
        return c

    def stacked(*then, more=''):   # svc!5 merged into feat, feat squashed into main as svc!9
        g('checkout', '-q', '-B', 'feat'), five()
        if more:
            put('five.txt', more)
        g('checkout', '-q', 'main'), g('merge', '-q', '--squash', 'feat'), g('commit', '-q', '-m', 'feat: nine (!9)')
        for t in then:
            t()
    back = lambda: g('revert', '--no-edit', 'HEAD')   # noqa: E731
    undo, edit = lambda n=5, repo='g/svc': cut(f'Revert\n\nThis reverts merge request {repo}!{n}', 'five.txt'), lambda: put('five.txt', 'five!\n')   # noqa: E731
    again = lambda: put('five.txt', 'five\n', 'Reapply\n\nThis reverts merge request g/svc!6')   # noqa: E731

    def open_mr(here):   # svc!5 not merged, main merged into it; here: its commits are in this clone
        g('checkout', '-q', '-B', 'feat'), five(), g('checkout', '-q', 'main'), put('k.txt', 'k\n'), g('checkout', '-q', 'feat'), g('merge', '-q', '--no-edit', 'main')
        mr.update(state='opened', squash_commit_sha=None, sha=g('rev-parse', 'HEAD') if here else 'b' * 40, target_branch='main' if here else 'dev', diff_refs=None if here else {'base_sha': 'c' * 40})
        g('checkout', '-q', 'main')

    def picked(whole):   # a pick of svc!5 is on p; whole: all of it
        c = five('five\nsix\n')
        g('checkout', '-q', 'p'), g('cherry-pick', '-x', c) if whole else put('five.txt', 'five\n', f'half\n\n(cherry picked from commit {c})'), g('checkout', '-q', 'main')

    def live_then(*steps):   # svc!5 went live; then these on p
        five(), g('checkout', '-q', 'p'), g('merge', '-q', '--no-ff', '--no-edit', 'main')
        for t in steps:
            t()
        g('checkout', '-q', 'main')

    def dropped():   # p merged main and took svc!5 out in that merge commit
        five(), g('checkout', '-q', 'p'), g('merge', '-q', '--no-ff', '--no-commit', 'main'), cut('deploy without five', '-f', 'five.txt'), g('checkout', '-q', 'main')
    bad = []
    for name, steps, want in (
            ('merged', (five,), 'in'), ('merged, edited', (five, edit), 'in'), ('reverted by its MR text', (five, undo), 'in'), ('reverted by its sha', (five, back), 'out'), ('reverted by its sha, back by hand in other words', (five, back, lambda: put('five.txt', 'five\nmore\n')), 'held'),
            ('reverted, that revert reverted by MR text', (five, undo, again), 'in'), ('the same, then edited', (five, undo, again, edit), 'in'),
            ('reverted by its sha, back, taken out by hand', (five, back, again, lambda: cut('tidy', 'five.txt')), 'held'),
            ('reverted twice by sha, edited', (five, back, back, edit), 'in'),
            ("another repo's !5 named", (five, lambda: undo(repo='g/web')), 'in'), ("another repo's !5 named, edited", (five, lambda: put('q.txt', 'q', 'chore: sync\n\nThis reverts merge request g/web!5'), edit), 'in'),
            ('another file edited after the revert', (five, back, lambda: put('q.txt', 'q')), 'out'), ('taken out by hand', (five, lambda: cut('tidy', 'five.txt')), 'in'),
            ('squashed in through feat', (stacked,), 'in'), ('squashed in through feat, edited', (lambda: stacked(edit),), 'held'), ('squashed in with a later edit of feat', (lambda: stacked(more='five!\n'),), 'held'),
            ('squashed in through feat, renamed and edited', (lambda: stacked(lambda: (g('mv', 'five.txt', 'n.txt'), put('n.txt', 'other\n'))),), 'held'),
            ('open, its commit nowhere here', (lambda: open_mr(False),), 'out'), ('open, main merged into it', (lambda: open_mr(True),), 'out'),
            ('open, main changed its line', (lambda: (g('checkout', '-q', '-B', 'feat'), five('main5\n', 'a.txt', state='opened', squash_commit_sha=None), g('checkout', '-q', 'main'), put('a.txt', 'other\n')),), 'held'),
            ('a file name git quotes', (lambda: (g('checkout', '-q', '-B', 'feat'), five(name='\u017c.txt'), g('checkout', '-q', 'main'), put('\u017c.txt', 'six\n')),), 'held'),
            ('landed on feat as it is, its base unknown', (lambda: (g('checkout', '-q', '-B', 'feat'), five(squash_commit_sha=None, diff_refs={'base_sha': 'c' * 40}), g('checkout', '-q', 'main')),), 'held'),
            ('merged into a branch this clone lacks', (lambda: (five(), g('reset', '-q', '--hard', base), mr.update(squash_commit_sha='a' * 40, target_branch='feat')),), 'held'),
            ('live as a whole pick', (lambda: picked(True),), 'in'), ('live as half a pick', (lambda: picked(False),), 'in'),
            ('live', (live_then, edit), 'out'), ('live by a merge that left it out, edited', (dropped, edit), 'in'), ('live by a merge that left it out, another file edited', (dropped, lambda: put('q.txt', 'q')), 'out'), ('live, taken out there only', (lambda: live_then(undo), edit), 'in'),
            ('live, its revert live too, back through main', (lambda: live_then(), undo, lambda: (g('checkout', '-q', 'p'), g('merge', '-q', '--no-ff', '--no-edit', 'main'), g('checkout', '-q', 'main')), again), 'in')):
        g('checkout', '-q', '-B', 'main', base), g('branch', '-f', 'p', base)
        for s in steps:
            s()
        g('push', '-q', '-f', 'origin', 'main', 'p'), g('fetch', '-q', 'origin')
        got = dm.carries_left_out('dec-y', 'svc-prod', {'name': 'svc'}, str(co), 'origin/main', 'p', 'main')
        if (is_ := 'out' if not got else 'held' if 'carries it is unknown (' in got else 'in' if 'carries it' in got else got) != want:
            bad.append((name, want, is_))
    assert not bad, '\n'.join(map(str, bad))


def test_manual_pipeline_stops_without_a_mergeability_wait(kit_env, monkeypatch, capsys):
    from bossy.lib import deploy_merge as dm
    calls = []

    def invoke(verb, a=None, no_memo=False):
        calls.append(verb)
        return {'state': 'opened', 'sha': 's', 'detailed_merge_status': 'checking', 'head_pipeline': {'status': 'manual'}}
    monkeypatch.setattr(dm.khost, 'invoke', invoke)
    assert dm._merge_on_green(_ctx(wait_minutes=1, rc={'name': 'web', 'ci': {}}), 7, 'u', {}, 0) == 1
    assert calls == ['mr.get'] and 'pipeline manual: not merged' in capsys.readouterr().out


def test_merge_commit_prose_passes(kitbag, monkeypatch, capsys):
    """kitbag.py prose: a long git merge subject (kind merge-commit) and the rendered conflict commit (kind commit) both pass."""
    import io
    monkeypatch.setattr('sys.stdin', io.StringIO("Merge branch 'feature/long-branch-name-for-testing' into deploy/staging-longer-name"))
    assert kitbag.cmd_prose(['--kind', 'merge-commit', '-']) == 0
    rc = kitbag.plugin('docs').cmd_doc(['render', 'merge-commit', '--set', 'from=master', '--set', 'to=falcon-staging-mobile-support-shop-app', '--set', 'conflicts=true'])
    monkeypatch.setattr('sys.stdin', io.StringIO(capsys.readouterr().out))
    assert not rc and kitbag.cmd_prose(['--kind', 'commit', '-']) == 0, capsys.readouterr().out
