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
    monkeypatch.setattr(dm, 'carries_unnamed', lambda *a: '')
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
    monkeypatch.setattr(dm, 'carries_unnamed', lambda *a: '')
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
    assert [(m['source'], m['target']) for m in made] == [('deploy/crit-pick-9', 'crit')] and handed[0]['mrs'] == ['svc!50'] and handed[0]['picks'] == {'svc!50': ['svc!9']}
    for ref in (head, fix):   # live already, as a pick or by ancestry: nothing to pick
        g('push', '-q', 'origin', '-f', f'{ref}:crit')
        assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 0 and 'nothing to pick' in capsys.readouterr().out
    g('checkout', '-q', '-b', 'c', base), put('a.txt', 'l1\nl2\ncrit\nl4\nl5\n', 'crit'), g('push', '-q', 'origin', '-f', 'HEAD:crit')
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 0 and len(made) == 2   # a diverged context line: a clean pick still passes
    put('a.txt', 'l1\nl2\ncrit\nl4\nown\n', 'crit own'), g('push', '-q', 'origin', '-f', 'HEAD:crit')
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 1 and 'does not apply cleanly' in capsys.readouterr().out and len(made) == 2


@pytest.fixture
def riding(kit_env, kit_conf, monkeypatch, capsys, origin_clone):
    """A real repo svc (main, develop, prod) on a fake host: land() merges an MR as the host does, live() is the last green deploy job, stop() asks carries_unnamed."""
    from types import SimpleNamespace as NS
    from _kit import config, jsonio, paths
    from bossy.lib import deploy_merge as dm
    from bossy.lib.decide import decide
    from helpers import git, set_json
    _, co = origin_clone()
    k = NS(co=co, dm=dm, mrs={}, job={'status': 'success'}, down=set(), calls=[], row={'target': 'svc-prod', 'branch': 'prod', 'job': 'ship'})
    g = k.g = lambda *a: git(co, *a).stdout.strip()

    def conf(**d):
        k.row.update(d)
        kit_conf({'repos': [{'name': 'svc', 'checkout': str(co), 'target': 'main', 'deploys': [k.row]}]})

    def commit(msg, files):
        for f, t in files.items():
            (co / f).parent.mkdir(parents=True, exist_ok=True)
            (co / f).unlink() if t is None else (co / f).write_text(t, encoding='utf-8', newline='\n')
        g('add', '-A'), g('commit', '-q', '--allow-empty', '-m', msg)
        return g('rev-parse', 'HEAD')

    def host_has(n, how, **m):
        k.mrs[str(n)] = {'iid': n, 'title': f'part {n}', 'state': 'merged', 'target_branch': g('branch', '--show-current') or 'main', 'how': how, **m}

    def land(n, *files, how='merge', text=''):   # MR n of one commit per files, landed on the line checked out
        line = g('branch', '--show-current')
        base = g('rev-parse', 'HEAD')
        g('checkout', '-q', '-B', f't{n}')
        cs = [commit(f'fix: {n}', f) for f in files]
        g('checkout', '-q', line)
        if how == 'ff':
            g('merge', '-q', '--ff-only', f't{n}')
            host_has(n, how, sha=cs[-1], merge_commit_sha=None, base=base)
        else:
            g('merge', '-q', '--no-ff', f't{n}', '-m', text or f"Merge branch 'b{n}' into '{line}'\n\nSee merge request g/svc!{n}")
            host_has(n, how, sha=cs[-1], merge_commit_sha=g('rev-parse', 'HEAD'), base=base)
        return cs

    def line(name, at='base'):
        g('checkout', '-q', '-B', name, at)

    def live(ref):
        k.runs = g('rev-parse', ref)

    def invoke(verb, a=None, no_memo=False):
        k.calls.append(verb)
        if verb in k.down:
            return None
        m = k.mrs.get(str((a or {}).get('n'))) or {}
        return {'mr.list': [{x: y for x, y in v.items() if x not in ('how', 'base')} for v in k.mrs.values()] if a.get('whole') and a.get('state') == 'merged' else [],
                'mr.get': {**m, 'diff_refs': {'base_sha': m.get('base')}} if m else {'state': 'closed'}, 'ci.jobs': [{'name': 'ship', 'finished_at': '2026-12-24T10:00:00Z', **k.job}],
                'ci.runs': [{'id': 1, 'sha': k.runs, 'updated_at': '2026-12-24T10:00:01Z'}], 'mr.create': {'iid': 50, 'web_url': 'u50'}}.get(verb)

    def word(q, ans='yes', gate='deploy', item='svc-prod', **kw):
        assert decide('record', gate=gate, item=item, question=q, answer=ans, source='chat', **kw) == 0
        return capsys.readouterr().out.split()[1]
    k.rec = lambda i: osp.join(paths.kit_path('decisions', create=True), f'{i}.json')
    k.read = lambda i: jsonio.read_json(k.rec(i))

    def stop(names, src='HEAD', mr='', did=''):   # names: a yes to that list, '' = to nothing named
        k.did = did or word(f"Deploy svc-prod now{': ' if names else ''}{names}?")
        g('push', '-q', '-f', 'origin', '--all')
        return dm.carries_unnamed(k.did, 'svc-prod', config.repo_row('svc'), k.row, str(co), g('rev-parse', src), mr)
    monkeypatch.setattr(dm, '_host_ha', lambda repo, rc: {'repo': 'g/svc', 'type': 'gitlab'})
    monkeypatch.setattr(dm.khost, 'invoke', invoke)
    monkeypatch.setattr(dm.util, 'kit_cmd', lambda s, a: NS(code=decide('check', gate=a[3], item=a[5]), out=capsys.readouterr().out))   # a child has another runtime
    for x in (conf, commit, host_has, land, line, live, word, stop):
        setattr(k, x.__name__, x)
    k.set_json = set_json
    conf()
    line('base', 'main') if g('branch', '--list', 'main') else g('checkout', '-q', '-b', 'base')
    commit('base', {'a.txt': 'one\ntwo\nthree\n', 'app/keep.txt': 'a\nb\nc\n' * 9})
    g('push', '-q', 'origin', 'HEAD:main', 'HEAD:prod')
    g('fetch', '-q', 'origin')
    live('HEAD')
    return k


@pytest.mark.real   # real git: what ships is read from the graph
def test_a_deploy_stops_on_all_the_yes_did_not_name(riding, capsys):
    """Each commit between what runs and what ships counts as unnamed until the host, git or deploy pick's record proves it named (dec-deploy-stop)."""
    k, bad = riding, []
    g, land, line, stop, commit = k.g, k.land, k.line, k.stop, k.commit

    def want(case, got, *parts, no=()):   # every case is judged: the first red one hides none
        if not parts and got or [p for p in parts if p not in got] or [p for p in no if p in got.split('All that would')[0]]:
            bad.append((case, got[:400]))

    def fresh(name):
        k.mrs.clear(), line(name)
    fresh('plain')   # GitLab, GitHub or a fork's main: the host says whose commit it is, never the text
    land(5, {'f5': '5\n'})
    want('all named', stop('svc!5'))
    seven = land(7, {'f7': '7\n'}, text='Merge pull request #5 from alice/main')
    want('unnamed, its text says !5', stop('svc!5'), 'also carries: svc!7, part 7', 'All that would go out: svc!7, part 7', no=['svc!5, part'])
    want('both named', stop('svc!5, svc!7'))
    want('its commit named', stop(f'svc!5, commit {seven[0][:8]}'))
    want('a yes to a commit is for that commit', stop(f'commit {seven[0][:8]}'), 'also carries: svc!5, part 5', no=['svc!7, part'])
    want('no list in the yes', stop('all but svc!7'), 'names unclear', 'svc!5, part 5', 'svc!7, part 7')
    hand = commit('fix: by hand\n\nSee merge request g/svc!5', {'h': 'h\n'})
    want('by hand, says !5', stop('svc!5, svc!7'), f'also carries: commit {hand[:8]}, fix: by hand')

    for name, five, other in (('revert', {'a.txt': 'two\n'}, {'a.txt': 'one\ntwo\nthree\n'}), ('rename back', {'a.txt': None, 'b.txt': 'one\ntwo\nthree\n'}, {'b.txt': None, 'a.txt': 'one\ntwo\nthree\n'}),
                              ('partial revert', {'a.txt': 'two\n', 'f': '5\n'}, {'a.txt': 'one\ntwo\nthree\n'})):
        fresh('takes-back')
        land(5, five), land(7, other)
        want(name, stop('svc!5'), 'also carries: svc!7, part 7')
    fresh('gh')
    c5 = commit('Fix (#5)', {'a.txt': 'two\n'})
    k.host_has(5, 'squash', sha='0' * 40, merge_commit_sha=c5)
    want('a squash the host gives as the merge commit', stop('svc!5'))
    rv = commit('Revert "Fix (#5)"', {'a.txt': 'one\ntwo\nthree\n'})
    want('GitHub: a revert by hand', stop('svc!5'), f'commit {rv[:8]}')

    def sync(typed=None, n=0, text=''):   # develop into main
        g('checkout', '-q', 'main'), g('merge', '-q', '--no-ff', '--no-commit', 'develop')
        if typed:
            (k.co / 'hidden').write_text(typed, encoding='utf-8')
        g('add', '-A'), g('commit', '-q', '-m', "Merge branch 'develop' into 'main'" + text)
        if n:
            k.host_has(n, 'merge', sha=g('rev-parse', 'develop'), merge_commit_sha=g('rev-parse', 'HEAD'))
        return g('rev-parse', 'HEAD')[:8]
    for n in (0, 90):
        fresh('main'), line('develop')
        land(5, {'f5': '5\n'})
        m = sync('h\n', n)
        want(f'edits typed into a merge, sync MR {n}', stop('svc!5'), 'svc!90, part 90' if n else f'also carries: commit {m}', m)
        want('that merge named', stop(f'svc!5, commit {m}' + (', svc!90' if n else '')))
        fresh('main'), line('develop')
        five = land(5, {'f5': '5\n'})
        sync(n=n)
        want('a clean sync: a commit of two MRs needs both', stop('svc!5'), *([f'also carries: svc!90, part 90 (commits {five[0][:8]})'] if n else []))
        want('both', stop('svc!5, svc!90'))
        want('only the sync MR', stop('svc!90'), 'also carries: svc!5, part 5')
    fresh('main'), line('develop')
    land(5, {'a.txt': 'five\n'})
    back = commit('revert by hand', {'a.txt': 'one\ntwo\nthree\n'})
    sync(n=90)
    want('a sync MR with a revert by hand', stop('svc!5'), 'svc!90, part 90', back[:8])
    fresh('main'), line('develop')
    land(5, {'f5': '5\n'}), land(24, {'f24': '24\n'}, text="Merge branch 'deploy/fix-ci' into 'develop'")
    sync()
    want('a branch named like a deploy branch', stop('svc!5'), 'also carries: svc!24, part 24')

    fresh('stacked')   # !6's commit rides inside !5's branch; !6 itself landed elsewhere
    land(5, {'f6': '6\n'}, {'f5': '5\n'})
    k.host_has(6, 'ff', sha=g('rev-parse', 't5~1'), merge_commit_sha='f' * 40, base=g('rev-parse', 'base'))
    want('a commit of two MRs', stop('svc!5'), 'also carries: svc!6, part 6')
    want('both named', stop('svc!5, svc!6'))
    k.host_has(6, 'squash', sha=g('rev-parse', 't5~1'), merge_commit_sha=commit('part 6 squashed', {'s6': '6\n'}), base=g('rev-parse', 'base'))
    want('squashed on the line, raw inside the branch of !5', stop('svc!5'), f"also carries: svc!6, part 6 (commits {g('rev-parse', 'HEAD')[:8]}, {g('rev-parse', 't5~1')[:8]})")
    fresh('ffline')
    land(5, {'f5': '5\n'}, {'g5': '5\n'}, how='ff'), land(7, {'f7': '7\n'}, how='ff')
    want('fast-forward line', stop('svc!5'), 'also carries: svc!7, part 7', no=['svc!5, part'])
    want('fast-forward line, both', stop('svc!5, svc!7'))

    k.conf(paths=['app/**'])
    for name, files, stops_ in (('moved out', {'app/keep.txt': None, 'lib/keep.txt': 'a\nb\nc\n' * 9}, True), ('a quoted name', {'app/caf\u00e9.txt': 'x\n'}, True), ('outside', {'lib/x': 'x\n'}, False)):
        fresh('paths')
        land(5, {'app/f5': '5\n'}), land(7, files)
        want(f'deploy paths: {name}', stop('svc!5'), *(['also carries: svc!7, part 7'] if stops_ else []))
    fresh('root'), g('checkout', '-q', '--orphan', 'apart'), g('rm', '-rfq', '.')
    root = commit('a root commit', {'app/r': 'r\n'})
    g('checkout', '-q', 'root'), g('merge', '-q', '--no-ff', '--allow-unrelated-histories', 'apart', '-m', 'in')
    want('a root commit', stop('svc!5'), f'commit {root[:8]}, a root commit')
    k.row.pop('paths'), k.conf()

    fresh('main')   # picks: only deploy pick's own record tells the source
    six, five = land(6, {'f6': '6\n'}), land(5, {'f5': '5\n'})
    line('picks'), g('cherry-pick', '-x', five[0])
    p5 = g('rev-parse', 'HEAD')
    want('a pick by hand', stop('svc!5', mr='50'), 'also carries: svc!50, the MR to merge', p5[:8])
    want('the pick MR named', stop('svc!50', mr='50'))
    k.dm._picks({p5: ['svc!5', 'svc!6'], 'svc!50': ['svc!5', 'svc!6']})
    want('one of its sources named', stop('svc!5', mr='50'), 'svc!50 (picks svc!5, svc!6)')
    want('all named', stop('svc!5, svc!6', mr='50'))
    assert k.dm.say_picks('Deploy svc-prod now: svc!50, svc!5?') == 'Deploy svc-prod now: svc!50 (picks svc!5, svc!6), svc!5?'
    line('squashed')
    both = commit(f'picks\n\n(cherry picked from commit {six[0]})\n(cherry picked from commit {five[0]})', {'f5': '5\n', 'f6': '6\n'})
    want('two picks in one commit', stop('svc!5'), f'also carries: commit {both[:8]}, picks')
    g('checkout', '-q', 'picks'), k.live('picks'), g('push', '-q', '-f', 'origin', 'picks:prod')
    want('live as a pick already: listed all the same', stop('svc!6', 'main'), 'also carries: svc!5, part 5')
    k.live('base')

    # what runs is never the deploy branch: an unnamed MR merged there whose job never went green still ships
    fresh('prod2')
    land(7, {'f7': '7\n'}), g('push', '-q', '-f', 'origin', 'prod2:prod')
    land(5, {'f5': '5\n'})
    want('merged into the deploy branch, never live', stop('svc!5'), 'also carries: svc!7, part 7')
    line('side'), land(5, {'f5': '5\n'})
    want('on the deploy branch only', stop('svc!5'), 'also carries: svc!7, part 7')
    g('push', '-q', '-f', 'origin', 'base:prod')

    # what goes away needs its own word, for a yes that covers all too
    fresh('main')
    land(5, {'f5': '5\n'}), land(7, {'f7': '7\n'}), k.live('HEAD')
    for q in ('svc!5', ''):
        want('a rollback', stop(q, 'HEAD~1'), 'takes back what runs on svc-prod: svc!7, part 7', '-Gate rollback')
    k.word('Roll back svc-prod now?', gate='rollback')
    want('its own word', stop('', 'HEAD~1'))
    want('that word is used', stop('', 'base'), 'served another rollback')
    want('nothing new, nothing gone', stop('svc!5'))

    # not readable is never let through; a yes to everything goes on where only what runs is unknown
    k.live('base')
    for what in ('ci.runs', 'ci.jobs', 'mr.list'):
        k.down = {what}
        want(f'{what} down', stop('svc!5, svc!7'), 'cannot check')
    k.down, k.job = set(), {'status': 'failed'}
    want('no green job', stop('svc!5, svc!7'), 'cannot check', 'which commit runs there')
    capsys.readouterr()
    want('all, what runs unknown', stop(''))
    want('that is said and kept', capsys.readouterr().out + str(k.read(k.did).get('carries')), 'what runs could not be read: list not checked; no deploy recorded', "{'svc>svc-prod>prod': ['what runs")
    from _kit import log
    log.write_log('deploy-log', 'record', {'target': 'svc-prod', 'mrs': ['svc!1'], 'at': '2020-01-01T00:00:00Z'})
    want('all, since the last record', stop(''))
    want('its commits are listed', capsys.readouterr().out, "Merge branch 'b7'")
    k.job = {'status': 'success'}
    want('all: listed and kept', stop(''))
    want('the list', capsys.readouterr().out + str(k.read(k.did).get('carries')), 'covers all that goes out to svc-prod: svc!7, part 7', 'svc!5, part 5', "{'svc>svc-prod>prod': ['svc!7, part 7")
    old = {x: y for x, y in k.read(k.did).items() if x != 'named'}
    want('a record from before the rule', stop('', did=(k.set_json(k.rec('dec-old'), old), 'dec-old')[1]))
    want('no such record', stop('', did='dec-none'), 'cannot check')
    k.set_json(osp.join(k.dm.paths.kit_path('deploys'), 'picks.json'), [])
    want('the record of picks', stop('svc!5, svc!7'), 'cannot check')
    assert not bad, '\n'.join(map(str, bad))


@pytest.mark.real   # real git and the kit's own merge, pick, tag and run
def test_every_deploy_route_asks_what_the_yes_named(riding, monkeypatch, capsys):
    from types import SimpleNamespace as NS
    from bossy.lib import deploys
    from pokey.lib import deployed
    k, dm = riding, riding.dm
    k.line('main')
    five = k.land(5, {'f5': '5\n'}, how='ff')
    k.g('push', '-q', '-f', 'origin', 'main')
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **kw: ('WORD config (deploy)', ''))
    reached = []
    monkeypatch.setattr(dm, '_branch', lambda c: reached.append(c) or 0)
    yes = lambda q, item='svc-prod': k.word(f'Deploy {item} now{q}?', item=item)   # noqa: E731
    said = lambda code: (code, capsys.readouterr().out)   # noqa: E731
    merge = lambda did, to='svc-prod', **kw: said(dm.deploy_merge(repo=str(k.co), to=to, decision=did, **kw))   # noqa: E731
    assert merge(yes(': svc!5'))[0] == 0 and len(reached) == 1
    c = {**reached[0], 'decision': yes(': svc!5')}
    k.land(7, {'f7': '7\n'}, how='ff'), k.g('push', '-q', '-f', 'origin', 'main')
    assert 'also carries: svc!7' in dm._late_no(c, k.g('rev-parse', 'HEAD'))   # joined while it waited for green
    code, out = merge(yes(': svc!5'))
    assert code == 1 and 'REFUSED deploy merge' in out and 'also carries: svc!7, part 7' in out and len(reached) == 1, out
    assert merge(yes(': svc!5'), commit=five[0])[0] == 0 and merge(yes(''))[0] == 0 and merge(yes(': svc!5, svc!7'))[0] == 0
    n = len(k.calls)
    assert merge('')[0] == 0 and len(k.calls) == n   # the standing word: every merge, no list

    handed = []   # pick: its record explains the new commits of the named MR, and names every MR they belong to
    with monkeypatch.context() as mp:
        mp.setattr(dm, 'deploy_merge', lambda **kw: handed.append(kw) or 0)
        pick = lambda did, m: said(dm.deploy_pick(repo=str(k.co), to='svc-prod', mrs=[m], decision=did))   # noqa: E731
        code, out = pick(yes(': svc!5'), 'svc!7')
        assert code == 1 and '(picks svc!7)' in out and not k.g('ls-remote', 'origin', 'refs/heads/deploy/*'), out
        assert pick(yes(': svc!5'), 'svc!5')[0] == 0 and handed[0]['mrs'] == ['svc!50']
        k.host_has(6, 'ff', sha=five[0], merge_commit_sha=None, base=k.g('rev-parse', 'base'))
        code, out = pick(yes(': svc!5'), 'svc!5')
        assert code == 1 and '(picks svc!5, svc!6)' in out, out
        k.mrs.pop('6')
    head = k.g('rev-parse', 'origin/deploy/svc-prod-pick-5')
    dm._picks({head: ['svc!5']})
    k.mrs['50'] = {'iid': 50, 'state': 'opened', 'sha': head, 'target_branch': 'prod', 'source_branch': 'deploy/svc-prod-pick-5', 'web_url': 'u'}
    with monkeypatch.context() as mp:
        mp.setattr(dm, '_merge_on_green', lambda c, iid, *a: reached.append(iid) or 0)
        assert merge(yes(': svc!5'), mr=True, mrs=['svc!50'], picks={'svc!50': ['svc!5']})[0] == 0 and reached[-1] == '50'
    k.mrs.pop('50')

    k.conf(target='svc-tag', tag='v-{n}')
    k.row.pop('branch'), k.conf()
    k.g('tag', 'v-old', 'base'), k.g('push', '-q', 'origin', 'v-old')
    for push in (False, True):
        code, out = merge(yes(': svc!5', 'svc-tag'), 'svc-tag', push=push)
        assert code == 1 and 'also carries: svc!7' in out and not k.g('tag', '--list', 'v-?????*'), out
    assert merge(yes(': svc!5, svc!7', 'svc-tag'), 'svc-tag', push=True)[0] == 0 and k.g('ls-remote', '--tags', 'origin', 'v-?????*')

    k.row.clear(), k.conf(target='svc-run', command={'deploy': 'x'})
    runs, says = [], ['']
    monkeypatch.setattr(deployed, '_cmd', lambda d, verb, a: says[0] if verb == 'isDeployed' else runs.append(verb) or 'r1' if verb == 'deploy' else '')
    monkeypatch.setattr(deployed, '_head', lambda r, d: k.g('rev-parse', 'origin/main'))
    monkeypatch.setattr(deploys.util, 'kit_cmd', lambda *a, **kw: NS(out='WORD dec-x (deploy svc-run): "yes"', code=0))
    for live, q, want, text in (('', ': svc!5, svc!7', 1, 'cannot check'), (k.runs, ': svc!5', 1, 'also carries: svc!7'), (five[0], ': svc!7', 0, 'DEPLOY svc'), ('', '', 0, 'list not checked')):
        says[0] = live
        runs.clear()
        code, out = said(deploys.deploy_run('svc-run', 'svc', [], yes(q, 'svc-run'), 'opsy-1'))
        assert (code, runs.count('deploy')) == (want, 1 - want) and text in out, (q, out)


def test_what_a_deploy_yes_names(kit_env):
    """Only a plain list names; an MR or commit told about in other words is not named, and a yes that speaks of one without listing any covers nothing."""
    from crafty.lib import process_gates as pg
    c = 'commit abcdef12'
    got = lambda q, a='yes', mrs=(), item='svc-prod', **k: pg.named_mrs({'question': q if q[:1] == '=' else f'Deploy svc-prod now: {q}', 'answer': a, 'item': item, 'mrs': list(mrs), 'gate': 'deploy', **k})   # noqa: E731
    for args, want in (
            (('svc!5?',), ['svc!5']), (('svc!5, !6?',), ['svc!5', 'svc!6']), ((f'svc!5 and {c}?',), ['svc!5', c]), ((f'{c}?',), [c]), (('svc!5 - fix login, svc!6 (the total)?',), ['svc!5', 'svc!6']),
            ((f'svc!5, without {c}?',), ['svc!5']), ((f'svc!5, not {c}?',), ['svc!5']), ((f'svc!5? Prod runs {c}.',), ['svc!5']), (('svc!5 (svc!6 waits)?',), ['svc!5']),
            (('all but svc!6?',), ['unclear']), ((f'all, without {c}?',), ['unclear']), (('all except: svc!6?',), ['unclear']), (('everything?',), []),
            (('svc!5?', 'yes, full deploy'), []), (('all?', 'yes, svc!5'), ['svc!5']), (('svc!5, svc!6?', 'yes, only svc!5'), ['svc!5']), (('svc!5, web!7?', 'yes, only !5'), ['svc!5']),
            (('svc!5, svc!6?', 'yes but not svc!6'), ['svc!5']), (('svc!5, svc!6?', 'yes but not !6'), ['svc!5']), (('all?', 'yes, svc!6 can go another day'), ['unclear']),
            ((f'svc!5, {c}?', f'yes, not {c}'), ['svc!5']), ((f'svc!5, {c}?', f'yes, svc!5 and {c}'), ['svc!5', c]), (('all?', 'yes but not svc!6'), []),
            (('svc!5?', 'yes', ['svc!5', 'svc!6']), ['svc!5']), ((f'svc!5, svc!6, {c}?', 'yes', ['!5']), ['svc!5']), (('svc!5?', 'yes', ['svc!7']), ['svc!5']), (('svc!15?', 'yes', ['!5']), ['svc!15']),
            (('svc!5, svc!6?', 'yes', [], 'svc!5'), ['svc!5']), (('all?', 'yes', ['svc!5']), ['svc!5'])):
        assert got(*args) == want, (args, got(*args))
    assert got('=Today: svc!7 waits. Deploy svc-prod now: svc!5?') == ['svc!5'] == got('=x', ask='Deploy svc-prod now: svc!5?')
    assert got('all?', commit='ABCDEF12') == [c]


@pytest.mark.parametrize('kind', ['gitlab', 'github'])
def test_a_list_asked_whole_never_ends_early(kit_env, monkeypatch, kind):
    """mr.list / ci.runs with whole: every row, or no answer: a page of rows that are filtered out, a short page and a repeated row go on; an error page and the page limit fail."""
    import importlib
    import re
    from _kit import host
    v = importlib.import_module(f'_kit.vendors.host_{kind}')
    pr = lambda n, merged=True, at='2026-12-20T00:00:00Z': {'number': n, 'iid': n, 'state': 'merged' if kind == 'gitlab' else 'closed', 'merged_at': at if merged else None, 'updated_at': at, 'created_at': at, 'id': n}   # noqa: E731
    pages, asked = {}, []

    def api(path):
        asked.append(path)
        pg = int((re.search(r'[?&]page=(\d+)', path) or [0, 1])[1])
        got = pages(pg) if callable(pages) else pages.get(pg, [])
        if got is None:
            host._fail('502')
        return {'workflow_runs': got} if '/actions/runs' in path else got
    monkeypatch.setattr(v, 'gh_api' if kind == 'github' else 'gp', (lambda path, **k: api(path)) if kind == 'github' else (lambda a, rest, *x, **k: api(rest)))
    monkeypatch.setattr(host, 'ci_type', lambda *a: kind)
    ask = lambda verb='mr.list', **k: (lambda r: r if r is None else sorted(x.get('iid') or x.get('id') for x in r))(   # noqa: E731
        host.invoke(verb, {'repo': 'g/svc', 'type': kind, 'state': 'merged', 'updated_after': '2026-12-01T00:00:00Z', 'whole': True, **k}, no_memo=True))
    full = lambda a, merged=True: [pr(n, merged) for n in range(a, a + 100)]   # noqa: E731
    if kind == 'github':   # GitLab filters on the server: no such page there
        pages = {1: full(1, merged=False), 2: [pr(500)]}
        assert ask() == [500]
        pages = {1: [*full(1)[:99], pr(100, at='2026-11-01T00:00:00Z')], 2: None}   # sorted by update: nothing newer follows, no second call
        assert len(ask()) == 99
    pages = {1: full(1), 2: full(100), 3: [pr(500)]}   # 100 twice: a row moved while it paged
    assert ask() == [*range(1, 200), 500]
    pages = {1: [pr(1)], 2: [pr(2)]}   # a server that gives fewer rows than asked for
    assert ask() == [1, 2]
    for n in (1, 2):
        pages = {1: full(1), n: None}
        assert ask() is None
    pages = lambda pg: full(pg * 100)   # noqa: E731 (no end)
    assert ask() is None
    pages, asked[:] = {1: full(1), 2: [pr(500, at='2026-10-01T00:00:00Z')], 3: None}, []
    runs = ask('ci.runs', ref='prod', per_page=100)
    assert 'order_by=updated_at' in asked[0] if kind == 'gitlab' else runs == [*range(1, 101), 500]


def test_what_runs_is_the_last_green_deploy_job(kit_env, monkeypatch):
    """live_commit: a deploy job run again on an old pipeline counts from its own finish; a failed job, no job or an unread run says nothing."""
    from pokey.lib import deployed
    at = lambda m: f'2026-12-24T10:{m:02}:00Z'   # noqa: E731
    runs = [{'id': 3, 'sha': 'c3', 'updated_at': at(30)}, {'id': 2, 'sha': 'c2', 'updated_at': at(20)}, {'id': 1, 'sha': 'c1', 'updated_at': at(40)}]
    jobs = {3: [{'name': 'ship', 'status': 'failed'}], 2: [{'name': 'ship', 'status': 'success', 'finished_at': at(19)}], 1: [{'name': 'ship', 'status': 'success', 'finished_at': at(39)}]}
    monkeypatch.setattr(deployed.host, 'invoke', lambda verb, a=None, **k: runs if verb == 'ci.runs' else jobs[a['id']])
    row = {'target': 't', 'branch': 'prod', 'job': 'ship'}
    live = lambda **k: deployed.live_commit({'name': 'svc'}, {**row, **k})   # noqa: E731
    assert live() == 'c1' and live(job='') == '' and live(job='other') == ''
    runs[2]['updated_at'] = at(5)
    jobs[1][0]['finished_at'] = at(4)
    assert live() == 'c2'
    jobs[3] = [{'name': 'ship', 'status': 'failed'}] * 100   # a full page of jobs: the deploy job may be on the next one
    assert live() == ''
    jobs[3] = None
    assert live() == ''
    jobs.update(dict.fromkeys(range(10, 110), []))
    old, runs[:] = runs[:], [{'id': n, 'sha': 'x', 'updated_at': at(50)} for n in range(10, 110)]   # a full page and none of it older than the last green job
    assert live() == ''
    runs[:] = [*runs[:98], {**old[1], 'updated_at': at(20)}, {'id': 10, 'sha': 'x', 'updated_at': at(1)}]
    assert live() == 'c2'
    from types import SimpleNamespace
    monkeypatch.setattr(deployed, '_git', lambda *a, **k: SimpleNamespace(out='\n'.join(f'v-{n}' for n in range(21))))
    assert live(branch='', tag='v-{n}') == ''   # more tags than it asks for: an old one may have run again
    monkeypatch.setattr(deployed, '_ssh_last', lambda a, v: {'commit': 'abc1234'})
    assert live(ssh={'host': 'h'}) == 'abc1234'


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
