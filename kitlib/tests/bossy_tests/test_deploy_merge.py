"""deploy merge (bossy/lib/deploy_merge.py): the MR title on every path; a resumed, resolved worktree opens its deploy MR. Usage: python -X utf8 kitlib/tests/kit_tests.py --area deploy-merge. Exit codes: pytest's (0 pass, 1 a test failed).
Folder bossy_tests: a kitlib/tests/bossy folder shadows the skills/bossy package under --import-mode=importlib."""

import os.path as osp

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
    monkeypatch.setattr(dm.khost, 'invoke', lambda verb, a=None, no_memo=False: None)   # the open deploy MRs not read: never a second branch
    capsys.readouterr()
    assert dm.deploy_merge(repo='/repo', to='prod', from_='main', mr=True, decision='d') == 1 and 'open deploy MRs unreadable' in capsys.readouterr().out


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
    assert [(m['source'], m['target']) for m in made] == [('deploy/crit-pick-9', 'crit')] and handed[0]['mrs'] == ['svc!50'] and handed[0]['picks'] == {'svc!50': ['svc!9']} and handed[0]['came'] == {fix: '9'}
    for ref in (head, fix):   # live already, as a pick or by ancestry: nothing to pick
        g('push', '-q', 'origin', '-f', f'{ref}:crit')
        assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 0 and 'nothing to pick' in capsys.readouterr().out
    g('checkout', '-q', '-b', 'c', base), put('a.txt', 'l1\nl2\ncrit\nl4\nl5\n', 'crit'), g('push', '-q', 'origin', '-f', 'HEAD:crit')
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 0 and len(made) == 2   # a diverged context line: a clean pick still passes
    put('a.txt', 'l1\nl2\ncrit\nl4\nown\n', 'crit own'), g('push', '-q', 'origin', '-f', 'HEAD:crit')
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 1 and 'does not apply cleanly' in capsys.readouterr().out and len(made) == 2


@pytest.mark.real   # real git: what ships is read from the merge graph
def test_a_deploy_stops_on_an_mr_the_yes_did_not_name(kit_env, kit_conf, monkeypatch, capsys, origin_clone):
    """A yes that named MRs (in the question, the answer or -Mrs) ships only those: merge, pick, tag and run stop and list every MR that would go out. A yes that names
    none, a full deploy, the auto word and a record from before the rule cover all; a merge of a main line is opened up, a cherry-pick is the MR it came from."""
    from types import SimpleNamespace as NS
    from _kit import jsonio, paths
    from bossy.lib import deploy_merge as dm, deploys
    from bossy.lib.decide import decide
    from helpers import git
    from pokey.lib import deployed
    _, co = origin_clone()
    g = lambda *a: git(co, *a).stdout.strip()   # noqa: E731

    def land(n):   # an MR as the host lands it: its squash commit, then a merge commit that names it
        g('checkout', '-q', '-b', f'b{n}')
        (co / f'f{n}.txt').write_text(f'{n}\n', encoding='utf-8')
        g('add', '-A'), g('commit', '-q', '-m', f'fix: part {n}')
        sq = g('rev-parse', 'HEAD')
        g('checkout', '-q', 'work'), g('merge', '-q', '--no-ff', f'b{n}', '-m', f"Merge branch 'b{n}' into 'main'", '-m', f'fix: part {n}', '-m', f'See merge request g/svc!{n}')
        g('push', '-q', 'origin', 'HEAD:main')
        return sq
    g('checkout', '-q', '-b', 'work')
    (co / 'a.txt').write_text('a\n', encoding='utf-8')
    g('add', '-A'), g('commit', '-q', '-m', 'base'), g('tag', 'v-base'), g('push', '-q', 'origin', 'HEAD:main', 'HEAD:prod', 'v-base')
    base, six, five = g('rev-parse', 'HEAD'), land(6), land(5)
    rows = [{'target': 'svc-prod', 'branch': 'prod'}, {'target': 'svc-tag', 'tag': 'v-{n}'}, {'target': 'svc-run', 'command': {'deploy': 'x'}}]
    kit_conf({'repos': [{'name': 'svc', 'checkout': str(co), 'target': 'main', 'deploys': rows}]})

    def word(q, ans='yes', env='svc-prod', **k):
        assert decide('record', gate='deploy', item=env, question=q, answer=ans, source='chat', **k) == 0
        return capsys.readouterr().out.split()[1]
    rec = lambda i: osp.join(paths.kit_path('decisions', create=True), f'{i}.json')   # noqa: E731
    named = lambda *a, **k: jsonio.read_json(rec(word(*a, **k))).get('named')   # noqa: E731
    assert named('Deploy svc-prod now: svc!5?') == ['svc!5'] and named('Deploy svc-prod now?', 'yes, svc!5') == ['svc!5'] and named('Deploy svc-prod now?', mrs=['svc!5']) == ['svc!5']
    assert named('Deploy svc-prod: svc!5, svc!6?', 'yes, only svc!5') == ['svc!5'] and named('Deploy svc-prod: svc!5, svc!6?') == ['svc!5', 'svc!6']
    assert named('Deploy svc-prod: svc!5, svc!6?', mrs=['svc!5']) == ['svc!5'] == named('Deploy svc-prod: svc!5?', mrs=['svc!5', 'svc!6'])   # -Mrs limits the question, never adds to it
    assert not named('Deploy svc-prod now?') and not named('Deploy svc-prod now: svc!5?', 'yes, full deploy')
    from crafty.lib import process_gates
    assert process_gates.named_mrs({'answer': 'yes but not svc!6', 'question': 'Deploy svc-prod: svc!5, svc!6?'}) == ['svc!5']
    assert process_gates.named_mrs({'answer': 'yes but not !6', 'question': 'Deploy svc-prod: svc!5, svc!6?'}) == ['svc!5']
    asked = dict(id='dec-ask', kind='decision', status='pending', gate='deploy', item='svc-prod', question='Today: svc!7 waits. Deploy svc-prod now: svc!5?', ask='Deploy svc-prod now: svc!5?')
    jsonio.write_state(rec('dec-ask'), asked, 2)
    assert decide('answer', id_='dec-ask', answer='yes') == 0 and jsonio.read_json(rec('dec-ask'))['named'] == ['svc!5']

    monkeypatch.setattr(dm, '_host_ha', lambda repo, rc: {'repo': 'g/svc', 'type': 'gitlab'})
    monkeypatch.setattr(dm.khost, 'host_type', lambda *a, **k: 'gitlab')
    monkeypatch.setattr(deploys.host, 'host_project', lambda r, raw=False: f'g/{r}')
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **k: ('WORD config (deploy)', ''))
    reached = []
    monkeypatch.setattr(dm, '_branch', lambda c: reached.append(c) or 0)

    def merge(did, **k):
        reached.clear(), capsys.readouterr()
        return dm.deploy_merge(repo=str(co), to='svc-prod', decision=did, **k), len(reached), capsys.readouterr().out
    one = word('Deploy svc-prod now: svc!5?')
    code, n, out = merge(one, mrs=['svc!5'])
    assert (code, n) == (1, 0) and 'also carries svc!6 (' in out and 'All that would go out: svc!5, svc!6.' in out, out
    old = word('Deploy svc-prod now: svc!5?')   # recorded before the rule: no names kept, read as it was
    jsonio.write_state(rec(old), {k: v for k, v in jsonio.read_json(rec(old)).items() if k != 'named'}, 2)
    for did in (word('Deploy svc-prod now?'), word('Deploy svc-prod now: svc!5, svc!6?'), old, ''):
        got = merge(did)
        assert got[:2] == (0, 1), (did, got)
    assert merge(word('Deploy svc-prod now: svc!6?'), commit=g('rev-parse', 'origin/main^1'))[:2] == (0, 1)   # a commit without the unnamed one

    # right before the merge: the deploy MR's head (main merged into the deploy branch, no MR named) is opened up; svc!7 joined since
    seven = land(7)
    g('checkout', '-q', '-b', 'dep', 'origin/prod'), g('merge', '-q', '--no-ff', 'origin/main', '-m', 'chore(deploy): merge main into prod')
    both = word('Deploy svc-prod now: svc!5, svc!6?')
    ctx = _ctx(repo=str(co), rc=deploys.config.repo_row('svc'), dep=rows[0], to='prod', env_name='svc-prod', decision=both)
    assert 'also carries svc!7 (' in dm._late_no(ctx, g('rev-parse', 'HEAD'))
    assert not dm._late_no({**ctx, 'decision': word('Deploy svc-prod now: svc!5, svc!6, svc!7?')}, g('rev-parse', 'HEAD'))

    # pick: only the named MR; a pick MR that also holds another MR's commit stops too
    assert dm.deploy_pick(repo=str(co), to='svc-prod', mrs=['svc!5', 'svc!7'], decision=one) == 1 and 'also carries svc!7.' in capsys.readouterr().out
    g('checkout', '-q', '-b', 'pick', 'origin/prod'), g('cherry-pick', '-x', five)
    at = lambda mr='svc!50': dm.carries_unnamed(one, 'svc-prod', ctx['rc'], str(co), g('rev-parse', 'HEAD'), 'origin/prod', rows[0], (), mr)   # noqa: E731
    assert at() == ''
    g('cherry-pick', '-x', seven)
    assert 'also carries svc!7 (' in at() and at('svc!5') == ''   # the last: the yes named the pick MR itself

    # live already as a cherry-pick: listed all the same, never judged by its content
    g('checkout', '-q', '-b', 'crit', 'origin/prod'), g('cherry-pick', '-x', six), g('cherry-pick', '-x', seven), g('push', '-q', 'origin', 'HEAD:prod')
    code, n, out = merge(one)
    assert (code, n) == (1, 0) and 'All that would go out: svc!7, svc!5, svc!6.' in out, out

    # tag: from the last pushed tag; run: from the commit the target runs, unknown = no start
    tag = lambda did, push: (dm.deploy_merge(repo=str(co), to='svc-tag', decision=did, push=push), capsys.readouterr().out)   # noqa: E731
    for push in (False, True):
        code, out = tag(word('Deploy svc-tag now: svc!5?', env='svc-tag'), push)
        assert code == 1 and 'All that would go out: svc!7, svc!5, svc!6.' in out, out
    code, out = tag(word('Deploy svc-tag now?', env='svc-tag'), True)
    assert code == 0 and 'pushed v-' in out, out
    runs, last = [], {}
    monkeypatch.setattr(deployed, 'run_deploy_kind', lambda d, verb, a=None: last.get('v') if verb == 'lastDeploy' else None)
    monkeypatch.setattr(deployed, 'cmd_deploy', lambda a: runs.append(1) or {'id': 'r1'})
    monkeypatch.setattr(deploys.adapters, 'has_cap', lambda *a: False)
    monkeypatch.setattr(deployed, 'deploy_kind', lambda d: 'probe')
    monkeypatch.setattr(deployed, '_head', lambda r, d: g('rev-parse', 'origin/main'))
    monkeypatch.setattr(deploys.util, 'kit_cmd', lambda *a, **k: NS(out='WORD dec-x (deploy svc-run): "yes"', code=0))
    at_, one_run = '2026-12-24T10:00:00Z', 'Deploy svc-run now: svc!5?'
    for says, q, want, text in ((None, one_run, 1, 'what is live now cannot be read'), ({'at': at_, 'commit': base}, one_run, 1, 'also carries svc!7 ('),
                                ({'at': at_, 'commit': g('rev-parse', 'origin/main^1^1')}, 'Deploy svc-run now: svc!5, svc!7?', 0, 'DEPLOY svc'), (None, 'Deploy svc-run now?', 0, 'DEPLOY svc'),
                                ({'at': '2099-01-01T00:00:00Z'}, one_run, 1, 'what is live now cannot be read')):   # the last: the target gives a time, no commit
        last['v'] = says
        runs.clear()
        code = deploys.deploy_run('svc-run', 'svc', [], word(q, env='svc-run'), 'opsy-1')
        out = capsys.readouterr().out
        assert (code, len(runs)) == (want, 1 - want) and text in out, (q, says, out)

    # other shapes of a main line: an MR landed with its own commits, a commit by hand, a sync from another main line, a row with paths
    def commit(name):
        (co / name).write_text(name, encoding='utf-8')
        g('add', '-A'), g('commit', '-q', '-m', f'fix: {name}')
        return g('rev-parse', 'HEAD')

    def picked(q, *shas):
        g('checkout', '-q', '--detach', 'origin/prod')
        for s in shas:
            g('cherry-pick', '-x', s)
        return dm.carries_unnamed(word(q), 'svc-prod', ctx['rc'], str(co), g('rev-parse', 'HEAD'), 'origin/prod', rows[0], (), 'svc!50')
    g('checkout', '-q', '-b', 'b8', 'work')
    eight = commit('8a'), commit('8b')
    g('checkout', '-q', 'work'), g('merge', '-q', '--no-ff', 'b8', '-m', "Merge branch 'b8' into 'main'", '-m', 'See merge request g/svc!8')
    hand = commit('by-hand')
    land(9)
    assert picked('Deploy svc-prod now: svc!8?', *eight) == ''
    assert ', no MR found (fix: by-hand)' in picked('Deploy svc-prod now: svc!9?', hand)   # no MR brought it: never the next one on the line
    eleven = dict(decision=word('Deploy svc-prod now: svc!11?'), heads={'50': g('rev-parse', 'HEAD')})   # a line whose commits name no MR: deploy pick knows the source
    assert 'no MR found' in dm._late_no({**ctx, **eleven}, eleven['heads']['50']) and not dm._late_no({**ctx, **eleven, 'came': {hand: '11'}}, eleven['heads']['50'])
    g('checkout', '-q', '--detach', 'origin/prod'), g('cherry-pick', '-x', eight[0])
    assert picked('Deploy svc-prod now: svc!8?', g('rev-parse', 'HEAD')) == ''   # a pick of a pick
    code, n, out = merge(word('Deploy svc-prod now: svc!5, svc!6, svc!7, svc!8, svc!9?'))
    assert (code, n) == (1, 0) and f'also carries commit {hand[:8]}, no MR found (fix: by-hand).' in out, out
    assert merge(word(f'Deploy svc-prod now: svc!5, svc!6, svc!7, svc!8, svc!9, commit {hand[:8]}?'))[:2] == (0, 1)   # the new question names it
    from bossy.lib.deploy_plan import riding_mrs
    refs = lambda *a, **k: sorted(x['mr'] for x in riding_mrs('svc', str(co), *a, set(), **k))   # noqa: E731
    assert refs('', 'origin/main', live=base, dep={'paths': ['f5.txt']}) == ['svc!5']

    def onto(n, text, of):   # MR n sets x.txt on the line checked out
        at_line = g('branch', '--show-current')
        g('checkout', '-q', '-b', f't{n}')
        (co / 'x.txt').write_text(text, encoding='utf-8')
        g('add', '-A'), g('commit', '-q', '-m', f'x is {text}')
        g('checkout', '-q', at_line), g('merge', '-q', '--no-ff', f't{n}', '-m', f"Merge branch '{of}' into 'main'", '-m', f'See merge request g/svc!{n}')
        return g('rev-parse', 'HEAD')
    g('checkout', '-q', '-b', 'rv', base)
    live = onto(20, 'one', 't20')
    ships = lambda q: dm.carries_unnamed(word(q), 'svc-prod', ctx['rc'], str(co), g('rev-parse', 'HEAD'), live, rows[0])   # noqa: E731
    onto(21, 'two', 't21'), onto(22, 'one', 't22')
    assert 'also carries svc!22.' in ships('Deploy svc-prod now: svc!21?').replace(' (Merge branch \'t22\' into \'main\')', '')   # it takes the named one back: not 'live already'
    onto(23, 'three', 'main'), onto(24, 'four', 'deploy/fix-ci')   # a fork's main, a branch named like a deploy branch
    out = ships('Deploy svc-prod now: svc!21, svc!22?')
    assert 'All that would go out: svc!24, svc!23, svc!22, svc!21, commit ' in out and out.count('no MR found') == 2, out
    g('checkout', '-q', '-b', 'm2', base), g('merge', '-q', '--no-ff', 'origin/main', '-m', "Merge branch 'main' into 'm2'", '-m', 'See merge request g/svc!90')
    g('push', '-q', 'origin', 'm2', f'{base}:refs/heads/two')
    g('fetch', '-q', 'origin')
    two = {'name': 'svc', 'checkout': str(co), 'target': 'm2', 'deploys': [{'target': 'svc-two', 'branch': 'two'}]}
    for row in ({**two, 'deploys': [*two['deploys'], {'target': 'svc-prod', 'branch': 'prod', 'from': ['main']}]}, {**two, 'targets': [{'branch': 'main'}]}):   # main is known by another row, or as a main line
        kit_conf({'repos': [row]})
        assert refs('two', 'origin/m2') == ['svc!5', 'svc!6', 'svc!7', 'svc!8', 'svc!9', 'svc!90']   # svc!90 too: it brings the commit by hand


@pytest.mark.real   # real git: the shapes that once passed in silence
def test_what_the_deploy_check_cannot_name_stops_it(kit_env, kit_conf, monkeypatch, capsys, origin_clone):
    """Each change a yes did not name is listed: an MR by its number, whatever its content does to what is live, and a commit no MR is known for by its sha."""
    from _kit import config
    from bossy.lib import deploy_merge as dm
    from bossy.lib.decide import decide
    from bossy.lib.deploy_supervise import deploy_word_kind
    from crafty.lib import process_gates as pg
    from helpers import git
    _, co = origin_clone()
    g = lambda *a: git(co, *a).stdout.strip()   # noqa: E731
    rows = [{'target': 'svc-prod', 'branch': 'prod'}]
    kit_conf({'repos': [{'name': 'svc', 'checkout': str(co), 'target': 'main', 'targets': [{'branch': 'develop'}], 'deploys': rows}]})
    monkeypatch.setattr(dm.khost, 'host_type', lambda *a, **k: 'gitlab')
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **k: ('WORD dec-x (deploy)', ''))

    def commit(msg, **files):   # a name with __ for its dot; None: the file goes
        for f, t in files.items():
            p = co / f.replace('__', '.')
            p.unlink() if t is None else p.write_text(t, encoding='utf-8')
        g('add', '-A'), g('commit', '-q', '-m', msg)
        return g('rev-parse', 'HEAD')

    def land(n, of='', **files):   # MR n on the line checked out
        line = g('branch', '--show-current')
        g('checkout', '-q', '-B', f't{n}')
        c = commit(f'part {n}', **files)
        g('checkout', '-q', line), g('merge', '-q', '--no-ff', f't{n}', '-m', f"Merge branch '{of or f't{n}'}' into '{line}'", '-m', f'See merge request g/svc!{n}')
        return c

    def line(name, at):
        g('checkout', '-q', '-B', name, at)

    def word(q, **k):
        assert decide('record', gate='deploy', item='svc-prod', question=q, answer='yes', source='chat', **k) == 0
        return capsys.readouterr().out.split()[1]

    def stop(names, live, **k):
        return dm.carries_unnamed(word(f'Deploy svc-prod now: {names}?'), 'svc-prod', config.repo_row('svc'), str(co), g('rev-parse', 'HEAD'), live, rows[0], **k)
    bad, body = [], 'one\ntwo\nthree\n'

    def want(case, got, *parts):   # every case is judged: the first red one hides none
        if not all(p in got for p in parts) or not parts and got:
            bad.append((case, got[:300]))
    g('checkout', '-q', '-b', 'start')
    base = commit('base', a__txt=body)
    g('push', '-q', 'origin', 'HEAD:main', 'HEAD:prod', 'HEAD:develop')

    line('rename', base)
    land(5, a__txt=None, b__txt=body), land(7, b__txt=None, a__txt=body)
    want('an unnamed MR renames the named file back', stop('svc!5', base), 'also carries svc!7 (')

    line('rebased', base)   # an MR landed as two commits, the second takes a line of the first back
    commit('part 1\n\nSee merge request g/svc!6', c__txt='new\n', d__txt='debug\n'), commit('part 2\n\nSee merge request g/svc!6', d__txt=None)
    land(5, e__txt='e\n')
    want('a two-commit MR undone in part', stop('svc!5', base), 'also carries svc!6 (')

    line('develop', base)   # a branch named like a deploy branch, into a second main line
    odd = land(24, 'deploy/fix-ci', f__txt='f\n')
    line('main', base)
    land(5, e__txt='e\n'), g('merge', '-q', '--no-ff', 'develop', '-m', "Merge branch 'develop' into 'main'")
    want('a fix branch deploy/.. into another main line', stop('svc!5', base), 'svc!24', f'commit {odd[:8]}, no MR found (part 24)')
    want('it is named', stop('svc!5, svc!24', base))

    line('sync', base)   # a sync MR brings the named MR and its revert by hand
    line('other', base)
    land(5, a__txt='five\n'), g('branch', '-f', 'five')
    back = commit('revert by hand', a__txt=body)
    g('checkout', '-q', 'sync'), g('merge', '-q', '--no-ff', 'other', '-m', "Merge branch 'main' into 'sync'", '-m', 'See merge request g/svc!90')
    want('a sync MR with a revert by hand', stop('svc!5', base), 'svc!90', f'commit {back[:8]}, no MR found')

    line('src', base)
    six, five = land(6, h__txt='h\n'), land(5, i__txt='i\n')
    g('push', '-q', '-f', 'origin', 'HEAD:main')
    line('squashed', base)   # two picks in one commit
    both = commit(f'picks\n\n(cherry picked from commit {six})\n(cherry picked from commit {five})', h__txt='h\n', i__txt='i\n')
    want('one commit of two picks', stop('svc!5', base), f'commit {both[:8]}, no MR found')
    want('the new question names the commit', stop(f'svc!5, commit {both[:8]}', base))
    line('two', base)
    commit('both by hand\n\nSee merge request g/svc!5\nSee merge request g/svc!6', h__txt='h\n')
    want('one commit that names two MRs', stop('svc!5', base), 'also carries svc!6 (')
    line('again', base), g('cherry-pick', '-x', five)
    first = g('rev-parse', 'HEAD')
    line('again2', base), g('cherry-pick', '-x', first)
    want('a pick of a pick', stop('svc!5', base))

    # the answer: -Mrs only narrows, a bare ref belongs to the repo named before it, a question with a commit is still a plain yes
    names = lambda q, **k: str(pg.named_mrs({'answer': 'yes', 'question': q, **k}))   # noqa: E731
    want('a bare -Mrs', names('Deploy svc-prod: svc!5, svc!6?', mrs=['!5']).replace("['svc!5']", ''))
    want('a bare ref in the question', names('Deploy svc-prod: svc!5, !6, web!7?').replace("['svc!5', 'svc!6', 'web!7']", ''))
    want('-Mrs leaves out the commit too', names('Deploy svc-prod: svc!5, svc!6, commit abcdef12?', mrs=['svc!5']).replace("['svc!5']", ''))
    want('a yes to a question with a commit', deploy_word_kind('yes', 'Deploy svc-prod now: svc!5, commit abcdef12?', item='svc-prod').replace('yes', ''))

    # deploy pick's source map reaches both checks of deploy merge
    line('byhand', base)
    hand = commit('by hand', j__txt='j\n')
    line('pick50', base), g('cherry-pick', '-x', hand)
    head, seen = g('rev-parse', 'HEAD'), []
    monkeypatch.setattr(dm, '_host_ha', lambda repo, rc: {'repo': 'g/svc', 'type': 'gitlab'})
    monkeypatch.setattr(dm, '_direct_mrs', lambda *a: ({'50': {'sha': head, 'source_branch': 'pick50'}}, False))
    monkeypatch.setattr(dm, '_cherry_src', lambda *a: '')
    monkeypatch.setattr(dm, '_merge_on_green', lambda c, *a: seen.append(dm._late_no(c, head)) or 0)
    did = word('Deploy svc-prod now: svc!11?')
    dm.deploy_merge(repo=str(co), to='svc-prod', from_='main', mr=True, mrs=['svc!50'], decision=did, picks={'svc!50': ['svc!11']}, came={hand: '11'})
    want('came reaches deploy merge and the late check', str(seen).replace("['']", '') + capsys.readouterr().out.partition('REFUSED')[2])
    assert not bad, '\n'.join(f'{c}: {o}' for c, o in bad)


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
