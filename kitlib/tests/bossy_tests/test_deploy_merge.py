"""deploy merge (bossy/lib/deploy_merge.py): the MR title on every path; a resumed, resolved worktree opens its deploy MR. Usage: python -X utf8 kitlib/tests/kit_tests.py --area deploy-merge. Exit codes: pytest's (0 pass, 1 a test failed).
Folder bossy_tests: a kitlib/tests/bossy folder shadows the skills/bossy package under --import-mode=importlib."""

import os

import pytest

from _kit.proc import ExeResult


def _ctx(**kw):
    c = dict(repo='/repo', rc={'name': 'web', 'ci': {'mrPipelines': False}}, dep={'target': 'staging', 'branch': 'staging'}, from_='main',
             to='staging', src='origin/main', pin='', env_name='staging', env_slug='staging', bp='deploy/', dmm='merge',
             dmm_text='a merge commit, squash off', ha={'repo': 'g/web', 'type': 'gitlab'}, mr=True, mrs=[], decision='', agent='', check='',
             history=300, prose_ok='', wait_minutes=0)
    c.update(kw)
    return c


@pytest.fixture(autouse=True)
def shown(request, monkeypatch):
    """The person said yes to the list, but in the tests of the list itself."""
    if 'listed' not in request.fixturenames:
        monkeypatch.setattr('bossy.lib.deploy_merge.unlisted', lambda *a, **k: '')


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


@pytest.mark.parametrize('broken, code', [('', 0), ('checkout', 1), ('add', 1), ('blob', 1)])
def test_a_conflict_counts_as_solved_only_with_the_source_file_staged(kit_env, monkeypatch, tmp_path, capsys, broken, code):
    """N185: a checkout --theirs or add that fails, or leaves another content staged, is UNRESOLVED: never committed with its conflict marks."""
    from bossy.lib import deploy_merge as dm, util
    kit = []

    def git(*a, cwd=None, **k):
        a = tuple(str(x) for x in a)
        if a[0] == broken:
            return ExeResult(128, '', 'fatal: index.lock exists')
        if a[0] == 'merge':
            return ExeResult(1, 'CONFLICT (content): a.py', '')
        if a[0] == 'rev-parse':
            return ExeResult(0, {'origin/staging:a.py': 'old', 'c1:a.py': 'old', 'origin/main:a.py': 'new', ':a.py': 'marks' if broken == 'blob' else 'new'}.get(a[-1], ''), '')
        out = {'worktree': f'worktree {tmp_path}\nbranch refs/heads/deploy/staging', 'diff': 'a.py' if '--diff-filter=U' in a else '',
               'rev-list': 'c1' if '-n' in a else '0' if 'HEAD' in a[-1] else '3'}.get(a[0], '')
        return ExeResult(0, out, '')
    monkeypatch.setattr(util, 'git', git)
    monkeypatch.setattr(util, 'kit_cmd', lambda *a, **k: kit.append(a[1]) or ExeResult(0, '', ''))
    assert dm._branch(_ctx(mr=False)) == code
    out = capsys.readouterr().out
    assert ('UNRESOLVED' in out, bool(kit), 'auto: a.py' in out) == ((True, False, False) if broken else (False, True, True)), out


@pytest.mark.real   # real git: is a merge commit the one git makes itself
def test_the_kits_own_merge_is_started_over_and_a_typed_one_kept(kit_env, origin_clone):
    """N570: an automatic merge whose deploy branch moved since was refused as a person's resolution, until somebody removed the worktree."""
    from bossy.lib import deploy_merge as dm
    from helpers import git
    _, co = origin_clone()
    g = lambda *a: git(co, *a).stdout.strip()   # noqa: E731

    def put(name, text):
        (co / name).write_text(text, encoding='utf-8')
        g('add', name), g('commit', '-q', '-m', f'{name}')
    put('a.txt', 'base'), g('push', '-q', 'origin', 'HEAD:main', 'HEAD:staging')
    put('b.txt', 'main work'), g('push', '-q', 'origin', 'HEAD:main'), g('fetch', '-q', 'origin')
    g('checkout', '-q', '-b', 'deploy/staging', 'origin/staging'), g('merge', '-q', '--no-ff', '-m', 'chore(deploy): main into staging', 'origin/main')
    g('checkout', '-q', '-b', 's', 'origin/staging'), put('c.txt', 'moved'), g('push', '-q', 'origin', 'HEAD:staging'), g('checkout', '-q', 'deploy/staging')
    assert dm.deploy_resolved(str(co), 'deploy/staging', 'origin/main', 'staging') == '' and dm.deploy_reusable(str(co), 'deploy/staging', 'staging')
    (co / 'b.txt').write_text('typed by a person', encoding='utf-8')
    g('add', 'b.txt'), g('commit', '-q', '--amend', '--no-edit')
    assert dm.deploy_resolved(str(co), 'deploy/staging', 'origin/main', 'staging').startswith('REFUSED') and dm.deploy_reusable(str(co), 'deploy/staging', 'staging') == ''


def test_pushed_merge_is_reused_not_refused(kit_env, monkeypatch, tmp_path):
    """A squash-merged deploy (its commit on origin/<br>, not in origin/<to>) is reset, never REFUSED; an unpushed resolution still is."""
    from bossy.lib import deploy_merge as dm, util
    pushed, held, marked = {'v': '0'}, 1, ['origin/staging']

    def git(*a, cwd=None, **k):
        if a[0] == 'merge-base':
            return ExeResult(held, '', '')
        if a[0] == 'diff':
            return ExeResult(2, 'a.py:3: leftover conflict marker' if a[2] in marked else '', '')
        out = {'worktree': f'worktree {tmp_path}\nbranch refs/heads/deploy/staging', 'rev-list': pushed['v'] if 'origin/deploy/staging..HEAD' in a else '1'}.get(a[0], '')
        return ExeResult(0, out, '')
    monkeypatch.setattr(util, 'git', git)
    assert dm.deploy_resolved('/repo', 'deploy/staging', 'origin/main', 'staging') == ''
    assert dm.deploy_reusable('/repo', 'deploy/staging', 'staging') == str(tmp_path)
    pushed['v'] = '1'
    assert dm.deploy_resolved('/repo', 'deploy/staging', 'origin/main', 'staging').startswith('REFUSED')
    assert dm.deploy_reusable('/repo', 'deploy/staging', 'staging') == ''
    held = 0   # the resolution holds both sides now
    assert dm.deploy_resolved('/repo', 'deploy/staging', 'origin/main', 'staging') == str(tmp_path)   # the source has such a line itself
    marked.append('origin/main')   # its own marks (N185)
    assert 'conflict marks left' in dm.deploy_resolved('/repo', 'deploy/staging', 'origin/main', 'staging')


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
    target = {'1': 'main', '2': 'prod'}
    monkeypatch.setattr(dm.khost, 'invoke', lambda verb, a=None, no_memo=False: {'target_branch': target[a['n']]} if a['n'] in target else None)
    read = lambda *m: dm._direct_mrs({'repo': 'g/java'}, {'name': 'java'}, list(m), 'prod')
    assert all('mixes' in read(*m)[1] for m in (('java!1', 'java!2'), ('java!2', 'java!1'), ('web!9', 'java!2'))) and read('java!1') == ({}, '') and 'java!3' in read('java!1', 'java!3')[1]
    monkeypatch.setattr(dm.khost, 'invoke', invoke)
    assert dm._direct_mrs({'repo': 'g/java'}, {'name': 'java'}, ['web!9'], 'prod') == ({}, '')   # another repo's ref is no MR of this checkout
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


@pytest.mark.real   # real git: what git cherry leaves out is what is tested
def test_a_commit_already_on_the_source_line_needs_no_equal_patch(listed):
    """git cherry lists neither a commit that is on upstream nor a merge commit: the first passes, also a merge; an edited pick and a merge of its own do not."""
    from bossy.lib import deploy_merge as dm
    k = listed
    why = lambda head, up='origin/main': dm._cherry_src(str(k.co), k.g('rev-parse', head), up, 'prod')   # noqa: E731
    k.g('checkout', '-q', '-b', 'side', k.base), k.put('feat: side', c='1\n')
    k.g('checkout', '-q', '-b', 'line', k.six), k.g('merge', '-q', '--no-ff', '-m', 'merge side', 'side'), k.g('push', '-q', 'origin', 'line:main')
    assert why(k.six) == '' and why('line') == ''
    assert f'its commit {k.six[:8]} has no equal patch' in why(k.six, k.five)   # past a pinned word's commit
    assert 'no equal patch' in why(k.six, '1' * 40)   # git failed: no proof
    assert all('unknown' in dm._cherry_src(str(k.co), h, up, 'prod') for h, up in (('', 'origin/main'), (k.six, '')))   # an empty end is HEAD to git, here on main
    k.g('checkout', '-q', '-b', 'edited', k.five), k.put(f'by hand\n\n(cherry picked from commit {k.six})', b='edited\n')
    assert f"its commit {k.g('rev-parse', '--short=8', 'edited')} has no equal patch" in why('edited')   # five before it is on main
    k.g('checkout', '-q', '-b', 'own', k.five), k.g('merge', '-q', '--no-ff', '-m', 'own merge', 'side')
    assert f"its commit {k.g('rev-parse', '--short=8', 'own')} has no equal patch" in why('own')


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
    more = put('b.txt', 'other\n', 'feat: not picked')
    fix = put('a.txt', 'l1\nl2\nl3\nl4\nfix\n', 'fix: the one fix')
    g('push', '-q', 'origin', 'HEAD:main')
    kit_conf({'repos': [{'name': 'svc', 'checkout': str(co), 'target': 'main', 'deploys': [{'target': 'crit', 'branch': 'crit', 'production': True}]}]})
    made, handed = [], []
    monkeypatch.setattr(dm, '_host_ha', lambda repo, rc: {'repo': 'g/svc', 'type': 'gitlab'})
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **k: ('WORD config (deploy crit)', ''))
    reply = {'mr.get': {'state': 'merged', 'target_branch': 'main', 'squash_commit_sha': fix}, 'mr.list': []}
    monkeypatch.setattr(dm.khost, 'invoke', lambda verb, a=None, **k: reply[verb] if verb in reply else made.append(a) or {'iid': 50, 'web_url': 'u50'})
    monkeypatch.setattr(dm, 'deploy_merge', lambda **k: handed.append(k) or 0)
    reply['mr.list'] = None
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 1 and 'open MRs unreadable' in capsys.readouterr().out and not made
    reply['mr.list'] = []
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 0
    head = g('rev-parse', 'origin/deploy/crit-pick-9')
    assert g('log', '-1', '--format=%at %ct', head) == g('log', '-1', '--format=%ct %ct', fix)   # never the clock: the same pick again is the commit the list showed
    assert g('rev-parse', f'{head}^') == g('rev-parse', 'origin/crit') and g('show', f'{head}:a.txt').endswith('l4\nfix') and 'b.txt' not in g('ls-tree', '--name-only', head)
    assert [(m['source'], m['target']) for m in made] == [('deploy/crit-pick-9', 'crit')] and handed[0]['mrs'] == ['svc!50'] and handed[0]['picks'] == {'svc!50': ['svc!9']}
    for ref in (head, fix):   # live already, as a pick or by ancestry: nothing to pick
        g('push', '-q', 'origin', '-f', f'{ref}:crit')
        assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 0 and 'nothing to pick' in capsys.readouterr().out
    g('checkout', '-q', '-b', 'c', base), put('a.txt', 'l1\nl2\ncrit\nl4\nl5\n', 'crit'), g('push', '-q', 'origin', '-f', 'HEAD:crit')
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 0 and len(made) == 2   # a diverged context line: a clean pick still passes
    put('a.txt', 'l1\nl2\ncrit\nl4\nown\n', 'crit own'), g('push', '-q', 'origin', '-f', 'HEAD:crit')
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 1 and 'does not apply cleanly' in capsys.readouterr().out and len(made) == 2
    put('a.txt', 'l1\nl2\nl3\nl4\nl5\n', 'back'), g('push', '-q', 'origin', '-f', 'HEAD:crit')   # the deploy branch moved while the pick MR is open: the MR takes the new pick
    old, reply['mr.list'], n = g('rev-parse', 'origin/deploy/crit-pick-9'), [{'iid': 50, 'source_branch': 'deploy/crit-pick-9'}], len(handed)
    monkeypatch.setattr(dm.time, 'sleep', lambda s: None)
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 1 and 'does not show' in capsys.readouterr().out and len(handed) == n
    new = g('ls-remote', 'origin', 'refs/heads/deploy/crit-pick-9').split()[0]
    assert new != old and g('rev-parse', f'{new}^') == g('rev-parse', 'origin/crit')
    for add in (lambda: put('hand.txt', 'typed', 'by hand'), lambda: g('cherry-pick', '-x', more)):   # a commit typed or picked by hand on the pick branch stays
        g('checkout', '-q', '-B', 'typed', new), add(), g('push', '-q', 'origin', '-f', 'HEAD:deploy/crit-pick-9')
        assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 1 and 'holds other work' in capsys.readouterr().out and g('ls-remote', 'origin', 'refs/heads/deploy/crit-pick-9').split()[0] == g('rev-parse', 'HEAD')
    g('push', '-q', 'origin', '-f', f'{new}:refs/heads/deploy/crit-pick-9')
    reply['mr.get'] = {**reply['mr.get'], 'sha': new}
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 0 and len(handed) == n + 1 and len(made) == 2
    g('push', '-q', 'origin', f'{base}:refs/heads/other')
    monkeypatch.setattr(dm, 'unlisted', lambda did, env, rc, dep, *a, **k: f'asked for {dep}')
    assert dm.deploy_pick(repo=str(co), to='other', mrs=['svc!9']) == 1 and "asked for {'branch': 'other'}" in capsys.readouterr().out   # no row names it: the list still says what joins it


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


@pytest.fixture
def listed(kit_env, kit_conf, monkeypatch, capsys, origin_clone):
    """svc with one deploy branch prod (at its first commit) in a real repo; .put a commit, .ask the word check, .yes to the list last printed."""
    import re
    from types import SimpleNamespace as NS
    from bossy.lib import deploy_merge as dm
    from bossy.lib.decide import decide
    from helpers import git
    _, co = origin_clone()
    k = NS(co=co, out='', row={'target': 'svc-prod', 'branch': 'prod', 'job': 'ship', 'paths': ['app/**']}, g=lambda *a: git(co, *a).stdout.strip())

    def put(msg, **files):
        for f, t in files.items():
            (co / f).write_text(t, encoding='utf-8')
        k.g('add', '-A'), k.g('commit', '-q', '--allow-empty', '-m', msg)
        return k.g('rev-parse', 'HEAD')

    def ask(src='HEAD', did='dec-1', **kw):
        k.g('push', '-q', '-f', 'origin', '--all')
        why = dm.unlisted(did, 'svc-prod', rc, k.row, str(co), k.g('rev-parse', src), **kw)
        k.out = capsys.readouterr().out
        return why

    def yes(answer='yes', **kw):
        code = decide('record', gate='deploy', item='svc-prod', answer=answer, source='chat', list_=re.findall(r'list-[0-9a-f]{12}', k.out)[-1], **kw)
        out = capsys.readouterr().out
        return out.split()[1] if code == 0 else out
    kit_conf({'repos': [{'name': 'svc', 'checkout': str(co), 'target': 'main', 'deploys': [k.row]}]})
    from _kit import config
    rc = config.repo_row('svc')
    k.put, k.ask, k.yes = put, ask, yes
    monkeypatch.setattr(dm, '_host_ha', lambda repo, rc: {'repo': 'g/svc', 'type': 'gitlab'})
    monkeypatch.setattr(dm.khost, 'invoke', lambda verb, a=None, **kw: [{'iid': 5, 'merge_commit_sha': k.five}] if verb == 'mr.list' else {'iid': 5, 'merge_commit_sha': k.five})
    k.base = put('base', a='1\n')
    k.g('push', '-q', 'origin', 'HEAD:prod'), k.g('branch', 'prod')
    k.five, k.six = put('fix: five', a='2\n'), put('by hand', b='1\n')
    return k


@pytest.mark.real   # real git: the range is what is tested
def test_a_yes_covers_only_the_list_it_was_shown_with(listed):
    """Every commit is listed, in or out of the row's paths; a yes without the list, one that limits it or one to another list stops; none is called checked."""
    k = listed
    assert 'given without one' in k.ask(mrs=['svc!5'])
    assert 'list not checked: compare by hand with what runs there\nknown: 2 commits join the deploy branch' in k.out and f'{k.five[:8]} fix: five | svc!5 | .\n' in k.out and f'{k.six[:8]} by hand | MR unknown | . | NOT NAMED' in k.out
    assert all('REFUSED' in k.yes(**a) for a in ({'answer': 'yes, only the login fix'}, {'answer': 'yes, only #5'}, {'mrs': ['svc!5']}, {'question': 'Deploy svc-prod now: only svc!5?'}))
    did = k.yes('yes, deploy it')
    assert k.ask(did=did) == k.ask(did=did, early=True) == '' and k.out == ''
    k.g('checkout', '-q', '-b', 'm', 'prod'), k.g('merge', '-q', '--no-ff', '-m', 'the deploy merge', 'main')   # what the MR ships: the listed two, nothing typed into it
    assert k.ask(did=did) == ''
    (k.co / 'c').write_text('typed\n', encoding='utf-8')
    k.g('add', '-A'), k.g('commit', '-q', '--amend', '--no-edit')
    assert 'differs' in k.ask(did=did) and 'the deploy merge' in k.out
    k.g('checkout', '-q', 'main'), k.put('joined later', b='2\n')
    assert 'differs' in k.ask(did=did) and 'differs' in k.ask(did=did, early=True) and 'known: 3 commits' in k.out
    k.g('branch', '-f', 'prod', k.five)   # another deploy went out since the yes
    assert 'differs' in k.ask('HEAD~1', did=did) and 'known: 1 commits' in k.out
    k.row.pop('branch')   # nothing to compare with: said so, no commit is claimed
    assert k.ask() and 'list not checked: compare by hand' in k.out and 'known:' not in k.out
    from bossy.lib import deploy_merge as dm
    from pokey.lib.deployed import _head
    assert len({dm._list_row('svc-prod', {'name': 'svc'}, d, '', '')['key'] for d in ({'laneApk': True}, {'ssh': {'deployCmd': 'x'}})}) == 2   # two rows of one repo and env: each its own list
    assert [_head({'checkout': str(k.co)}, {'branch': 'prod', **d}) for d in ({}, {'laneApk': True})] == [k.g('rev-parse', 'origin/prod'), k.g('rev-parse', 'HEAD')]


@pytest.mark.real
def test_a_yes_to_a_list_takes_its_mrs_back_in(listed, capsys):
    """One record is enough: the yes to a list covers each MR on it, one a person left out before is marked there; a later no, or an MR off the list, stays out."""
    import re
    from bossy.lib.decide import decide
    from crafty.lib import process_gates as pg
    k = listed

    def say(answer, item='svc-prod', **kw):
        assert decide('record', gate='deploy', item=item, question='Deploy svc-prod now?', answer=answer, source='chat', **kw) == 0
        out = capsys.readouterr().out
        return re.search(r'RECORDED (\S+)', out)[1], out
    left = lambda: sorted(x for _, x in pg.deploy_left_out('', ['svc-prod']))   # noqa: E731
    no, out = say('yes but not svc!5, svc!9')
    assert left() == ['svc!5', 'svc!9'] and 'STOPS LATER: 2 MR(s) stay left out of svc-prod: svc!' in out
    plain, out = say('yes')
    assert left() == ['svc!5', 'svc!9'] and 'STOPS LATER: 2 MR(s)' in out and 'bossy.py deploy list -Env svc-prod' in out   # said at once, not at deploy merge
    k.ask()
    assert f'{k.five[:8]} fix: five | svc!5 | . | LEFT OUT by {no}' in k.out and 'by hand | MR unknown | .\n' in k.out
    shown = k.out
    did = k.yes('Yes, deploy')
    assert left() == ['svc!9'] and k.ask(did=did) == ''   # not on the list: still out
    say('no', item='svc!5')
    assert left() == ['svc!5', 'svc!9']
    k.out = shown
    k.yes('yes')   # to the list printed before that no: it never showed svc!5 as left out
    assert left() == ['svc!5', 'svc!9']
    k.ask()
    k.yes('yes')
    assert left() == ['svc!9']
    say('yes but not !5')   # a bare number: the list marks it and one yes ends it too
    k.ask()
    assert 'LEFT OUT by' in k.out and k.yes('yes') and left() == ['svc!9']
    say('no', item='svc!5')
    from bossy.lib import deploy_merge as dm
    with pytest.MonkeyPatch.context() as m:
        for bad in ('no access', {'error': 'x'}, ['x', None], None):   # the host answers with something else, or not at all
            m.setattr(dm.khost, 'invoke', (lambda verb, a=None, bad=bad, **kw: bad) if bad else lambda *a, **kw: 1 / 0)
            k.ask()
            assert f'{k.five[:8]} fix: five | MR unknown' in k.out and k.yes('yes') and left() == ['svc!5', 'svc!9'], bad
        asked = []
        m.setattr(dm.khost, 'invoke', lambda verb, a=None, **kw: asked.append((verb, a.get('n'))) or ([{'iid': 5, 'merge_commit_sha': k.five}] if verb == 'mr.list' else {}))
        k.ask()
        assert asked == [('mr.list', None), ('mr.get', '9')]   # svc!5 is in the first answer: not asked again


@pytest.mark.real   # real git: what would ship is read from it
def test_a_plain_yes_leaves_an_auto_target_no_worse_than_no_answer(listed, kit_conf, monkeypatch, capsys, tmp_path):
    """A target deploy.triggers deploys with no ask needs no list for a plain yes: the auto word covers it, the yes itself no commit; a limit or a no still stops."""
    import contextlib
    import io
    import json
    import os
    import re
    from types import SimpleNamespace
    from bossy.lib import deploys
    from bossy.lib.decide import decide
    k = listed

    def check(script, a, **kw):   # decide check on this test's records, not in a child
        with contextlib.redirect_stdout(io.StringIO()) as f:
            code = decide('check', gate='deploy', **{x[1:].lower(): y for x, y in zip(a[2::2], a[3::2]) if x in ('-Item', '-Repo')})
        return SimpleNamespace(code=code, out=f.getvalue())
    monkeypatch.setattr(deploys.util, 'kit_cmd', check)

    def say(answer, question='Deploy svc-prod now?', item='svc-prod', **kw):
        assert decide('record', gate='deploy', item=item, question=question, answer=answer, source='askuser', **kw) == 0
        out = capsys.readouterr().out
        return re.search(r'RECORDED (\S+)', out)[1], out
    did, out = say('Yes, deploy (Recommended)')
    assert 'given without one' in k.ask(did=did) and 'refuse this yes' in out and 'bossy.py deploy list -Env svc-prod' in out
    kit_conf({'deploy': {'triggers': {'svc-prod': 'auto'}}, 'repos': [{'name': 'svc', 'checkout': str(k.co), 'target': 'main', 'deploys': [k.row]}]})
    did, out = say('Yes, deploy (Recommended)')
    assert k.ask(did=did) == '' and 'deploy.triggers' in k.out and 'refuse this yes' not in out
    for a, q, kw in (('yes, only the login fix', 'Deploy svc-prod now?', {}), ('yes', 'Deploy svc-prod now: only the login fix?', {}), ('yes', 'Deploy svc-prod now?', {'mrs': ['svc!5']}), ('yes, tonight', 'Deploy svc-prod now?', {}),
                     *((a, 'Deploy svc-prod now?', {}) for a in ('yes, deploy this MR', 'yes, deploy the MR', 'yes, both', 'yes, deploy them', 'yes, cherry-pick')),
                     ('yes, deploy', 'Deploy svc-prod now?', {'item': 'svc-prod,svc!5'}), ('yes, deploy', 'Deploy TK-12 now?', {'item': 'svc-prod,TK-12'})):
        did, out = say(a, q, **kw)
        assert 'given without one' in k.ask(did=did) and ('no list' in out or a == 'yes, tonight' or 'only' in a + q), (a, q, kw, out)
    did, _ = say('yes')
    assert k.ask(did=did) == ''
    # a run cut under the auto word: its child may still run, so neither no answer nor a yes to no list starts it again; a yes to its list does
    from pokey.lib import deployed
    row, rf, sha = {'target': 'svc-prod', 'branch': 'prod', 'ssh': {'deployCmd': 'x'}}, tmp_path / 'running.json', k.g('rev-parse', 'origin/prod')
    k.ask()
    listed_yes = k.yes('yes')

    def start(word):
        rf.write_text(json.dumps({'word': 'config', 'at': '2026-12-31T10:00:00', 'agent': 'a', 'commit': sha, 'pid': 0}), encoding='utf-8')
        me = {'word': word or 'config', 'agent': 'opsy-1', 'repo': 'svc', 'target': 'svc-prod', 'mrs': [], 'commit': sha, 'at': '2026-12-31T11:00:00', 'pid': os.getpid()}
        return deploys._claim_run(str(rf), row, me, word)
    with monkeypatch.context() as m:
        m.setattr(deployed, 'run_deploy_kind', lambda d, verb, a=None: False if verb == 'isRunning' else {})
        assert 'was cut' in start('') and 'was cut' in start(did) and 'was cut' not in start(listed_yes)
    say('no')
    assert 'given without one' in k.ask(did=did)   # with no answer to point at, that no stops it too


@pytest.mark.real   # real git: a shallow or stale checkout
def test_a_list_that_cannot_be_read_says_so_and_stops(listed):
    k = listed
    from bossy.lib import deploy_merge as dm
    k.ask()
    did = k.yes()
    assert k.ask(did=did) == ''
    with pytest.MonkeyPatch.context() as m:
        m.setattr(dm, '_commits', lambda *a: 1 / 0)
        assert k.ask(did=did) and 'reading failed' in k.out and 'no yes can cover this' in k.out
    for name in ('shallow', 'info/grafts'):   # history cut in this checkout: git would leave commits out without a word
        f = k.co / '.git' / name
        f.parent.mkdir(exist_ok=True), f.write_text(k.g('rev-parse', 'HEAD') + '\n')
        assert k.ask(did=did) and 'the checkout is shallow' in k.out and 'no yes can cover this' in k.out, name
        f.unlink()
    assert k.ask(did=did) == ''
    k.g('remote', 'set-url', 'origin', str(k.co / 'gone'))
    assert dm.unlisted(did, 'svc-prod', {'name': 'svc'}, k.row, str(k.co), 'HEAD')


def test_every_route_asks_for_the_list(kit_env, kit_conf, monkeypatch, capsys, tmp_path):
    """merge (first check and right before the merge), tag, run: each stops on unlisted's answer, before the word is used."""
    from bossy.lib import deploy_merge as dm, deploys, util
    rows = [{'target': 'a', 'branch': 'a'}, {'target': 't', 'tag': 'v{n}'}, {'target': 's', 'branch': 's', 'ssh': {'deployCmd': 'x'}}]
    kit_conf({'repos': [{'name': 'web', 'checkout': str(tmp_path), 'target': 'main', 'deploys': rows}]})
    used = []
    monkeypatch.setattr(dm, 'unlisted', lambda *a, **k: 'NOT SHOWN')
    monkeypatch.setattr(dm, 'decision_pin', lambda i: {})
    monkeypatch.setattr(dm, 'carries_left_out', lambda *a, **k: '')
    monkeypatch.setattr(util, 'git', lambda *a, **k: ExeResult(0, '', ''))
    monkeypatch.setattr(util, 'kit_cmd', lambda s, a, **k: used.append('-Use' in a) or ExeResult(0, 'WORD d', ''))
    monkeypatch.setattr(dm.khost, 'invoke', lambda verb, a=None, **k: used.append(verb == 'mr.merge') or {'state': 'opened', 'sha': 's', 'detailed_merge_status': 'mergeable'})
    monkeypatch.setattr('pokey.lib.deployed.run_deploy_kind', lambda d, verb, a=None: used.append(verb == 'deploy'))
    monkeypatch.setattr('crafty.lib.process_gates.deploy_row', lambda *a, **k: '')
    for go in (lambda: dm.deploy_merge(repo=str(tmp_path), to='a', from_='main', decision='d'), lambda: dm.deploy_merge(repo=str(tmp_path), to='t', from_='main', decision='d', push=True),
               lambda: deploys.deploy_run('s', '', [], 'd', ''), lambda: dm._merge_on_green(_ctx(decision='d'), 7, 'u', {}, 0)):
        assert go() == 1 and 'NOT SHOWN' in capsys.readouterr().out
    assert used and not any(used)
    monkeypatch.setattr(dm, 'unlisted', lambda did, env, rc, dep, *a, **k: f'asked for {dep}')
    assert dm.deploy_merge(repo=str(tmp_path), to='other', from_='main', decision='d') == 1 and "asked for {'branch': 'other'}" in capsys.readouterr().out   # no row names it


@pytest.mark.real   # real git: the deploy branch at the merge
def test_a_push_to_the_deploy_branch_at_the_merge_is_refused_or_told(listed, monkeypatch, capsys):
    """The merge call pins only the MR's head: a push to the deploy branch after the last check is refused, one during the call itself is told."""
    from _kit import config
    from bossy.lib import deploy_merge as dm
    k, sent, late, how = listed, [], [lambda: None, lambda: None], ['merge', False]
    k.ask()
    did, first = k.yes(), k.g('rev-parse', 'origin/prod')
    k.g('checkout', '-q', '-b', 'dep', first), k.g('merge', '-q', '--no-ff', '-m', 'the deploy merge', 'main')
    head = k.g('rev-parse', 'HEAD')

    def push():
        k.g('checkout', '-q', '-B', 'oth', 'origin/prod'), (k.co / f'hand{len(sent)}').write_text('x', encoding='utf-8'), k.g('add', '-A'), k.g('commit', '-q', '-m', 'by hand on prod'), k.g('push', '-q', 'origin', 'oth:prod')

    def invoke(verb, a=None, **kw):
        if verb == 'mr.merge':
            late[1]()
            k.g('fetch', '-q', 'origin'), k.g('checkout', '-q', '-B', 'host', 'origin/prod')
            if how[0] == 'rebase' and not how[1]:
                k.g('checkout', '-q', '-B', 'host', head), k.g('rebase', '-q', 'origin/prod'), k.g('push', '-q', 'origin', 'host:prod')
                return {'state': 'merged', 'sha': head}
            k.g('merge', '-q', '--no-ff', '-m', 'merge MR', head), how[1] and k.g('push', '-q', 'origin', 'host:prod')
            sent.append(k.g('rev-parse', 'HEAD'))
            return {'state': 'merged', 'merge_commit_sha': sent[-1]}
        return {'iid': 9, 'state': 'opened', 'sha': head, 'detailed_merge_status': 'mergeable', 'head_pipeline': {'status': 'success'}} if verb == 'mr.get' else []
    monkeypatch.setattr(dm.khost, 'invoke', invoke)
    monkeypatch.setattr(dm, '_row', lambda *a, **kw: '')
    monkeypatch.setattr(dm, 'carries_left_out', lambda *a, **kw: '')
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **kw: ('WORD', ''))
    monkeypatch.setattr(dm, 'stopped_inside', lambda *a, **kw: late[0]() or '')   # the last thing asked before the merge
    go = lambda: (dm._merge_on_green(_ctx(repo=str(k.co), env_name='svc-prod', decision=did, rc=config.repo_row('svc'), dep=k.row, to='prod', dmm=how[0]), 9, 'u', None, ''), capsys.readouterr().out)   # noqa: E731
    r, out = go()
    assert r == 0 and len(sent) == 1 and 'NOT IN THE LIST' not in out
    late[1] = push
    r, out = go()
    assert r == 0 and len(sent) == 2 and 'NOT IN THE LIST: prod moved during the merge' in out
    from pokey.lib import deployed   # deploy run starts the merge as a child: it passes the warning on
    monkeypatch.setattr(deployed, 'kit_cmd', lambda *a: (0, out.splitlines()))
    assert deployed._merge({'repo': {'name': 'svc'}, 'd': k.row}).startswith('NOT IN THE LIST: prod moved')
    k.g('push', '-q', '-f', 'origin', f'{first}:prod'), k.g('fetch', '-q', 'origin')
    late[:] = [push, lambda: None]
    r, out = go()
    assert r == 1 and len(sent) == 2 and f'prod is no longer at the {first[:8]} of the list' in out
    how[0] = 'rebase'   # a host may set the commits anew, drop one that is there already, or make a merge commit: a push meanwhile is told each time, and only then
    k.g('checkout', '-q', '-B', 'oth', first), k.g('cherry-pick', k.five)
    k.g('commit', '-q', '--amend', '-m', 'five, picked before')
    picked = k.g('rev-parse', 'HEAD')
    for base, host_merges, push_now in [(b, h, p) for b in (first, picked) for h in (False, True) for p in (None, push)]:
        k.g('push', '-q', '-f', 'origin', f'{base}:prod'), k.g('fetch', '-q', 'origin')
        monkeypatch.setattr(dm, '_shown', lambda *a, base=base: {'heads': [head, base]})
        late[:], how[1] = [lambda: None, push_now or (lambda: None)], host_merges
        r, out = go()
        assert r == 0 and ('NOT IN THE LIST' in out) is bool(push_now), (base == first, host_merges, out)


def test_a_deploy_run_ships_the_commit_it_was_checked_at(kit_env, kit_conf, monkeypatch, capsys, tmp_path):
    """A push after the check: the command, the ssh command and the stack template still get the checked commit; a lane APK is built from exactly that commit or not at all."""
    from types import SimpleNamespace as NS
    from bossy.lib import deploy_merge as dm, deploys
    from pokey.lib import deployed
    old, new = 'a' * 40, 'b' * 40
    head, sent, tip, dirty = [old], [], [new], ['']

    def checked(did, env, rc, dep, repo, src, **k):
        src()
        head[0] = new   # pushed and fetched right after the check
        return ''
    monkeypatch.setattr(dm, 'unlisted', checked)
    monkeypatch.setattr(dm, 'decision_pin', lambda i: {})
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **k: ('WORD d', ''))
    monkeypatch.setattr('crafty.lib.process_gates.deploy_row', lambda *a, **k: '')
    monkeypatch.setattr(deployed, '_head', lambda r, d: head[0])
    monkeypatch.setattr(deployed, '_cmd', lambda d, verb, a: sent.append(a['sha']) or 'ok' if verb == 'deploy' else 'no')
    monkeypatch.setattr(deployed, 'bounded_ssh', lambda a, s: sent.append(__import__('base64').b64decode(a[-1].split()[1]).decode()) or ['KIT_DEPLOY_OK'] if 'base64' in a[-1] else [])
    monkeypatch.setattr(deployed, '_git', lambda d, *a, **k: sent.append(a[-1]) or NS(code=1, out='') if a[0] == 'show' else NS(code=0, out=dirty[0] if a[0] == 'status' else tip[0] if a[1] == '--verify' else 'main'))
    built = []
    monkeypatch.setattr(deployed, 'kit_cmd', lambda *a: built.append(a) or (0, ['ok']))
    for row in ({'command': {'deploy': 'x {sha}'}}, {'probe': 'x', 'command': {'deploy': 'x {sha}'}}, {'ssh': {'host': 'h', 'deployCmd': 'go {sha}'}}, {'awsStack': 's', 'template': 't.yml'}):
        head[0] = old
        sent.clear()
        kit_conf({'repos': [{'name': 'svc', 'checkout': str(tmp_path), 'deploys': [{'target': 'x', **row}]}]})
        deploys.deploy_run('x', '', [], 'd', '')
        assert sent and all(old in x and new not in x for x in sent), (row, sent, capsys.readouterr().out)
    head[0] = old
    kit_conf({'repos': [{'name': 'svc', 'checkout': str(tmp_path), 'deploys': [{'target': 'x', 'laneApk': True}]}]})
    assert deploys.deploy_run('x', '', [], 'd', '') == 1 and 'the checkout is not exactly the checked' in capsys.readouterr().out and not built
    monkeypatch.setattr(dm, 'unlisted', lambda did, env, rc, dep, repo, src, **k: src() and '')
    for tip[0], dirty[0] in ((old, ''), ('', ''), (new, ' M x')):   # behind its branch, no such branch, uncommitted files
        assert deploys.deploy_run('x', '', [], 'd', '') == 1 and 'newest commit of origin/main, or has uncommitted' in capsys.readouterr().out and not built
    dirty[0] = ''
    for stamp in (new[:9], new, old[:9], ''):
        monkeypatch.setattr(deployed, 'lane_apk', lambda d, stamp=stamp: {'commit': stamp})
        head[0] = new
        assert deploys.deploy_run('x', '', [], 'd', '') == (0 if stamp and new.startswith(stamp) else 1), stamp
        assert built.pop()[-1] == '-NoUpdate'   # never updated after the check
    monkeypatch.setattr(deployed, 'lane_apk', lambda d: {'commit': new})
    monkeypatch.setattr(deployed, 'kit_cmd', lambda *a: dirty.insert(0, ' M x') or (0, ['ok']))   # another agent changes the checkout while it compiles
    assert deploys.deploy_run('x', '', [], 'd', '') == 1 and 'the checkout changed meanwhile' in capsys.readouterr().out
    monkeypatch.setattr(deployed, 'kit_cmd', lambda *a: built.append(a) or (0, ['ok']))
    tip[0] = old   # the auto word shows no list: the build updates the checkout itself, as ever
    assert deploys.deploy_run('x', '', [], '', '') == 0 and '-NoUpdate' not in built.pop()


def test_two_picks_on_one_yes_are_refused(kit_env, monkeypatch, capsys):
    """Each merge moves the branch the next one's list was made on."""
    from bossy.lib import deploy_merge as dm, util
    monkeypatch.setattr(util, 'git', lambda *a, **k: ExeResult(0, 'abc1234', ''))
    monkeypatch.setattr(dm, '_target', lambda *a: ({'name': 'web'}, {'target': 'prod', 'branch': 'prod'}, 'main'))
    monkeypatch.setattr(dm, '_host_ha', lambda *a: {})
    monkeypatch.setattr(dm, '_direct_mrs', lambda *a: ({'8': {'sha': 'h8'}, '9': {'sha': 'h9'}}, ''))
    monkeypatch.setattr(dm, '_cherry_src', lambda *a: '')
    monkeypatch.setattr(dm, 'pin_refusal', lambda *a: ({}, ''))
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **k: pytest.fail('the word was used'))
    assert dm.deploy_merge(repo='/r', to='prod', mr=True, mrs=['web!8', 'web!9'], decision='d') == 1 and 'one MR to prod per deploy' in capsys.readouterr().out


def test_a_timed_out_word_lookup_is_no_refusal_and_drops_no_pin(monkeypatch):
    from types import SimpleNamespace as NS
    from _kit import cli, proc
    from bossy.lib import deploy_merge as dm
    monkeypatch.setattr(dm.util, 'kit_cmd', lambda *a, **k: NS(out='', code=-1, timed_out=True))
    monkeypatch.setattr(dm.config, 'setting', lambda k, d=None: d)
    monkeypatch.setattr('bossy.lib.deploy_supervise.auto_word', lambda e: True)
    assert dm.deploy_word('env-a', '') == ('', proc.LOOKUP_TIMED_OUT)
    with pytest.raises(cli.Stop):
        dm.pin_word('env-a', '')


@pytest.mark.real   # real bash: the exit codes of a pipeline are what is tested
def test_a_busy_check_that_failed_is_not_idle():
    """N606: a missing program or a typing mistake in ssh.busy gave no output, which counted as 'nothing runs' and the restart cut live work."""
    import os, shutil, subprocess
    from bossy.lib import deploys
    git = shutil.which('git') or ''
    bash = next(b for b in (os.path.join(os.path.dirname(os.path.dirname(git)), 'bin', 'bash.exe'), shutil.which('bash')) if b and os.path.isfile(b))
    for busy, want in (("echo 'a b' | grep -E '[a] b'", 'BUSY=1\nLIVE=a b'), ("echo x | grep '[y]'", 'RESTART'), ("echo x | grep y | grep -v z", 'RESTART'), ('false', 'RESTART'), ('true', 'RESTART'),
                       ('nosuchprog -eo args | grep y', 'CHECKFAIL=127 1'), ('false | grep y', 'CHECKFAIL=1 1'), ('nosuchprog', 'CHECKFAIL=127'), ("echo x | grep -E '('", 'CHECKFAIL=0 2'),
                       ("echo 'x", 'CHECKFAIL='), ('exit 0', 'RESTART'), ('exit 3', 'CHECKFAIL=3'),
                       ("sh -c 'echo denied >&2; exit 1'", 'CHECKFAIL=1'), ("tr '\\0' ' ' </proc/$PPID/cmdline | grep nothing", 'RESTART')):
        r = subprocess.run([bash], input=(deploys.busy_check(busy) + '\necho RESTART\n').encode(), capture_output=True, timeout=60)   # on stdin, as deploy_restart_ssh sends it
        r.stdout = r.stdout.decode()
        assert r.stdout.strip().startswith(want) and ('RESTART' in r.stdout) == (want == 'RESTART'), (busy, r.stdout, r.stderr)


@pytest.mark.parametrize('down,said,code,then', [(False, 'merge REFUSED by the host: 405', 1, 'opened'), (True, 'merge UNKNOWN', 1, 'opened'),
                                                 ('merge', 'merge UNKNOWN: the host did not answer (405)', 1, 'opened'),   # the reads after it work
                                                 (False, 'merge commit abc', 0, 'merged')])
def test_a_merge_call_that_failed_is_named(kit_env, monkeypatch, capsys, down, said, code, then):
    """N55: a refusal stops at once; a lost network says nothing about the merge."""
    from bossy.lib import deploy_merge as dm
    from crafty.lib import process_gates as pg
    calls = []

    def invoke(verb, a=None, no_memo=False):
        calls.append(verb)
        if verb == 'mr.merge' or down is True and 'mr.merge' in calls:
            dm.khost._fail('405', down)
            return None
        dm.khost.LAST_ERROR = ''
        return {'state': then if 'mr.merge' in calls else 'opened', 'sha': 's', 'merge_commit_sha': 'abc', 'detailed_merge_status': 'mergeable'}
    monkeypatch.setattr(dm.khost, 'invoke', invoke)
    monkeypatch.setattr(pg, 'wait_backoff', lambda *a: None)
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **k: ('WORD config', ''))
    monkeypatch.setattr(dm.time, 'sleep', lambda s: None)
    assert dm._merge_on_green(_ctx(wait_minutes=1), 7, 'u', {}, 0) == code
    assert said in capsys.readouterr().out and len(calls) == (32 if down else 3)


def test_a_merge_found_done_names_its_commit_and_the_watch(kit_env, monkeypatch, capsys):
    """N573."""
    from bossy.lib import deploy_merge as dm
    monkeypatch.setattr(dm.khost, 'invoke', lambda *a, **k: {'state': 'merged', 'merge_commit_sha': 'abcdef1234'})
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **k: ('WORD config', ''))
    assert dm._merge_on_green(_ctx(wait_minutes=1, rc={'name': 'web'}), 7, 'u', {}, 0) == 0
    out = capsys.readouterr().out
    assert 'merge commit abcdef12' in out and 'pipes -Repo web -Branch staging -Sha abcdef12' in out


@pytest.mark.parametrize('answer,day', [('wait until tomorrow 09:00', '2026-12-31'), ('wait until Monday', '2027-01-04'), ('hold till 2027-02-03', '2027-02-03'),
                                        ('wait 20 min', None)])
def test_the_day_a_wait_names(answer, day):
    """N56 (said on Wednesday 2026-12-30)."""
    import datetime
    from bossy.lib import deploy_supervise as ds
    assert str(ds.wait_day(answer, datetime.date(2026, 12, 30))) == str(day)


@pytest.mark.parametrize('text', ['A-1 and B-2', 'A-1, B-2', 'A-1 & B-2', 'A-1, and B-2'])
def test_a_hold_until_tasks_reads_and(text):
    """N537."""
    from bossy.lib import deploy_supervise as ds
    assert ds.deploy_condition(f'hold until tasks {text} merged')['keys'] == ['A-1', 'B-2']


def test_an_unread_fetch_is_never_up_to_date(kit_env, tmp_path, monkeypatch):
    """N53."""
    from types import SimpleNamespace as NS
    from bossy.lib import deploy_schedule as s
    up = lambda lost: monkeypatch.setattr(s.util, 'git', lambda *a, **k: NS(code=int(a[0] == lost), out='0', err='')) or s.up_to_date(
        {'checkout': str(tmp_path), 'name': 'web'}, {'kind': 'branch-mr', 'branch': 'stage', 'from': 'main'})
    assert 'already holds' in up('') and up('fetch') == ''


def test_a_later_run_of_an_older_deploy_job_is_what_is_live(kit_env, tmp_path, monkeypatch):
    """N290: a rollback by running an older pipeline's deploy job again."""
    from _kit import host, proc
    from bossy.lib import deploys
    from _kit.proc import ExeResult
    jobs = {1: '2026-12-30T10:00:00Z', 2: '2026-12-30T12:00:00Z'}
    monkeypatch.setattr(host, 'merged_since', lambda *a: {'7': {'iid': 7, 'sha': 'c7'}})
    monkeypatch.setattr(host, 'git_fetch', lambda *a: None)
    monkeypatch.setattr(host, 'invoke', lambda verb, a: [{'id': 1, 'sha': 'new'}, {'id': 2, 'sha': 'old'}] if verb == 'ci.runs'
                        else [{'name': 'ship', 'status': 'success', 'finished_at': jobs[a['id']]}])
    asked = []
    monkeypatch.setattr(proc, 'git', lambda d, *a, **k: asked.append(a) or ExeResult(0, 'c7 commit 9\n' if a[0] == 'cat-file' else 'c7', ''))
    repo = {'name': 'svc', 'checkout': str(tmp_path), 'deploys': [{'target': 'env-s', 'branch': 'stage', 'job': 'ship'}]}
    assert deploys.deployed_by_ancestry(['svc!7'], [repo], ['env-s']) == {} and ('rev-list', '--stdin', '^old') in asked
    monkeypatch.setattr(host, 'invoke', lambda verb, a: [{'id': 1, 'sha': 'new'}, {'id': 2, 'sha': 'old'}] if verb == 'ci.runs'
                        else None if a['id'] == 2 else [{'name': 'ship', 'status': 'success', 'finished_at': jobs[1]}])
    asked.clear()   # a run whose jobs are not read: what is live is unknown
    assert deploys.deployed_by_ancestry(['svc!7'], [repo], ['env-s']) == {} and not [a for a in asked if a[0] == 'rev-list']


def test_the_head_checked_before_the_merge_is_the_one_compared(kit_env, monkeypatch):
    from bossy.lib import deploy_merge as dm
    calls, got = [], []
    monkeypatch.setattr(dm.khost, 'invoke', lambda verb, a=None, **k: calls.append(verb) or (
        {'state': 'merged', 'sha': 'rewritten'} if verb == 'mr.merge' else {'state': 'opened', 'sha': 's', 'detailed_merge_status': 'mergeable'}))
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **k: ('WORD config', ''))
    monkeypatch.setattr(dm, '_after_merge', lambda c, url, done, *a: got.append(done['sha']) or 0)
    assert dm._merge_on_green(_ctx(wait_minutes=1), 7, 'u', {}, 0) == 0 and got == ['s']


def test_a_merge_that_failed_on_the_network_is_asked_about_again(kit_env, monkeypatch, capsys):
    """The host counted no outage, the words are the network's: never REFUSED while the merge may have landed."""
    from bossy.lib import deploy_merge as dm
    from crafty.lib import process_gates as pg
    calls = []

    def invoke(verb, a=None, no_memo=False):
        calls.append(verb)
        if verb == 'mr.merge':
            dm.khost._fail('gh pr merge 7: TLS handshake timeout', False)
            return None
        return {'state': 'merged' if calls.count('mr.get') > 2 else 'opened', 'sha': 's', 'merge_commit_sha': 'abc', 'detailed_merge_status': 'mergeable'}
    monkeypatch.setattr(dm.khost, 'invoke', invoke)
    monkeypatch.setattr(pg, 'wait_backoff', lambda *a: None)
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **k: ('WORD config', ''))
    monkeypatch.setattr(dm.time, 'sleep', lambda s: None)
    assert dm._merge_on_green(_ctx(wait_minutes=1), 7, 'u', {}, 0) == 0
    out = capsys.readouterr().out
    assert 'merge commit abc' in out and 'REFUSED' not in out


@pytest.mark.real   # real git: what a cut or a self-solved merge leaves behind
def test_a_cut_merge_and_the_kits_own_conflict_choice_are_started_over(kit_env, monkeypatch, origin_clone):
    """N570: a run cut mid-merge left a dirty folder, and a merge with the kit's own conflict choice read as a person's resolution."""
    from bossy.lib import deploy_merge as dm, util
    from helpers import git
    _, co = origin_clone()
    g = lambda *a: git(co, *a).stdout.strip()   # noqa: E731

    def put(name, text):
        (co / name).write_text(text, encoding='utf-8')
        g('add', name), g('commit', '-q', '-m', f'{name} {text}')
    put('a.txt', 'base'), g('push', '-q', 'origin', 'HEAD:main', 'HEAD:staging'), g('fetch', '-q', 'origin')
    g('checkout', '-q', '-b', 'm', 'origin/main'), put('b.txt', 'old'), put('b.txt', 'new'), g('push', '-q', 'origin', 'HEAD:main')
    g('checkout', '-q', '-b', 'deploy/staging', 'origin/staging'), put('b.txt', 'old'), g('push', '-q', 'origin', 'HEAD:staging'), g('fetch', '-q', 'origin')
    cut = [True]

    def kit_cmd(tool, args):
        if args[:2] == ['wt', 'commit']:
            if cut:
                raise KeyboardInterrupt
            g('commit', '-q', '-m', 'merge')
        return ExeResult(1 if args[0] == 'check' else 0, '', '')
    monkeypatch.setattr(util, 'kit_cmd', kit_cmd)
    c = _ctx(repo=str(co), mr=False, history='50', check='x', src='origin/main')
    with pytest.raises(KeyboardInterrupt):
        dm._branch(c)
    mark, reusable = co / '.git' / 'kit-automerge', lambda: dm.deploy_reusable(str(co), 'deploy/staging', 'staging')
    mine = mark.read_text(encoding='utf-8').split()
    for other in (f'merging {os.getppid()} {mine[2]}', f'merging {mine[1]} {"0" * 40}'):   # a live run's merge, a moved head
        mark.write_text(other, encoding='utf-8')
        assert not reusable(), other
    mark.write_text(' '.join(mine), encoding='utf-8')
    (co / 'b.txt').write_text('solved by hand', encoding='utf-8')
    lock = co / '.git' / 'index.lock'
    lock.write_text('', encoding='utf-8')
    assert not reusable()   # its files cannot be kept: never reset
    lock.unlink()
    assert g('status', '--porcelain') and reusable()
    assert g('show', g('for-each-ref', '--format=%(refname)', 'refs/kit') + ':b.txt') == 'solved by hand'
    cut.clear()
    assert dm._branch(c) == 1   # the kit took main's b.txt itself, then the check failed
    g('checkout', '-q', '-b', 's', 'origin/staging'), put('c.txt', 'moved'), g('push', '-q', 'origin', 'HEAD:staging'), g('checkout', '-q', 'deploy/staging')
    assert dm.deploy_resolved(str(co), 'deploy/staging', 'origin/main', 'staging') == '' and dm.deploy_reusable(str(co), 'deploy/staging', 'staging')
    made = mark.read_text(encoding='utf-8')
    (co / 'b.txt').write_text('typed', encoding='utf-8')
    g('add', 'b.txt'), g('commit', '-q', '--amend', '--no-edit')
    assert mark.read_text(encoding='utf-8') == made and not reusable()   # the note names another commit
    g('reset', '-q', '--hard', 'origin/staging'), g('checkout', '-q', 'm'), put('a.txt', 'main side'), g('push', '-q', 'origin', 'HEAD:main')
    g('checkout', '-q', '-b', 't', 'origin/staging'), put('a.txt', 'staging side'), g('push', '-q', 'origin', 'HEAD:staging'), g('checkout', '-q', 'deploy/staging')
    g('fetch', '-q', 'origin')
    assert dm._branch(c) == 1 and not mark.exists() and not reusable()   # UNRESOLVED: a person's to finish
