"""decide record -Rule (bossy/lib/decide.py): the standing rule named in steps.dev.localWaiverRule (unset: an approved auto rule that
waives the local proof) is the owner's word of a proof gate,
so /buildy can waive a devy's missing local proof. Usage: python -X utf8 kitlib/tests/kit_tests.py --area decide-rule-word. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime
import json
import os
import os.path as osp
import re

import pytest
from helpers import set_json

GATES = 'merge,scope,other,proof'
ENV = {'USERNAME': 'owner'}   # the clean test env has no user name: decide rules needs one


@pytest.fixture
def waiver(run, kit):
    """The approved rule id, set as the configured waiver rule; call(*args) runs `bossy decide ...`."""
    call = lambda *a: run('bossy', 'decide', *a, env=ENV)
    out = call('rules', '-Text', 'review only: waive the local screen proof of an area, a person checks the screens')
    rid = re.search(r'APPROVED (\S+):', out.stdout + out.stderr).group(1)
    set_json(osp.join(kit, 'skills', 'crafty', 'kit.local.json'), {'steps': {'buildy': {'localWaiverRule': rid}}})
    return rid, call


def _text(r):
    return r.stdout + r.stderr


@pytest.mark.real
def test_rule_record_is_a_word_for_its_area(waiver):
    rid, call = waiver
    rec = call('record', '-Rule', rid, '-Item', 'area-a', '-NoPublish')
    did = re.search(r'RECORDED (\S+) ', _text(rec)).group(1)
    ok = call('check', '-Id', did, '-Gate', GATES, '-Item', 'area-a')
    assert rec.returncode == 0 and ok.returncode == 0 and _text(ok).startswith('WORD ') and f'standing rule {rid}' in _text(ok)


@pytest.mark.parametrize('check', [('-Gate', GATES, '-Item', 'area-b'), ('-Gate', 'merge', '-Item', 'area-a'), ('-Gate', 'deploy', '-Item', 'area-a'),
                                   ('-Item', 'area-a')])
@pytest.mark.real
def test_rule_word_only_for_proof_and_its_item(waiver, check):
    rid, call = waiver
    did = re.search(r'RECORDED (\S+) ', _text(call('record', '-Rule', rid, '-Item', 'area-a', '-NoPublish'))).group(1)
    r = call('check', '-Id', did, *check)
    assert r.returncode == 1 and not _text(r).startswith('WORD ')
    assert '-Gate' in check or 'standing-rule answer under gate proof' in _text(r)   # NO-WORD names the record's gate


@pytest.mark.parametrize('args', [('-Rule', 'rule-nope', '-Item', 'area-a'), ('-Item', 'area-a', '-Gate', 'deploy'), ('-Item', 'area-a', '-Gate', 'scope'),
                                  ('-Item', 'area-a', '-Question', 'Waive the deploy proof for area-a?'), ()])
@pytest.mark.real
def test_rule_record_refuses(waiver, args):
    rid, call = waiver
    r = call('record', *(args if '-Rule' in args else ('-Rule', rid, *args)), '-NoPublish')
    assert r.returncode == 1 and _text(r).startswith('REFUSED decide record: -Rule'), _text(r)


@pytest.mark.real
def test_rule_id_is_a_proof_word_for_its_item(waiver):   # _rule_id_word: a waiver id in a goals doc / buildy localWaiver may name the rule itself
    rid, call = waiver
    one = call('check', '-Id', rid, '-Gate', 'proof', '-Item', 'area-a')
    two = call('check', '-Id', rid, '-Gate', GATES, '-Item', 'area-a')
    ids = {re.match(r'WORD (\S+)', _text(r)).group(1) for r in (one, two) if _text(r).startswith('WORD ')}
    assert one.returncode == 0 and two.returncode == 0 and len(ids) == 1 and f'standing rule {rid}' in _text(one)   # recorded once, then reused
    for bad in (('-Gate', 'merge', '-Item', 'area-a'), ('-Gate', 'proof')):
        r = call('check', '-Id', rid, *bad)
        assert r.returncode == 1 and _text(r).startswith(f'NO-WORD id {rid}: standing rule'), _text(r)


@pytest.mark.real
def test_rule_answer_to_a_plain_ask_is_a_proof_word(waiver, kit):   # dec-local-env-57: the waiver rule answered a no-gate ask; -Gate proof takes it
    rid, call = waiver
    ddir, now = osp.join(kit, '.runtime', 'work', 'decisions'), datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')
    rec = {'id': 'dec-ask-1', 'kind': 'decision', 'status': 'answered', 'item': 'area-a', 'question': 'Local screen tests for area-a? Waive them?', 'answer': f'A: yes (standing rule {rid})',
           'by': f'standing rule {rid}', 'source': 'rule', 'gate': None, 'at': now, 'answeredAt': now}
    set_json(osp.join(ddir, 'dec-ask-1.json'), rec)
    ok = call('check', '-Id', 'dec-ask-1', '-Gate', 'proof', '-Item', 'area-a')
    bad = call('check', '-Id', 'dec-ask-1', '-Gate', 'merge', '-Item', 'area-a')
    noid = call('check', '-Gate', 'proof', '-Item', 'area-a')   # the no -Id route (repro-row gate, noneWordOk)
    assert ok.returncode == 0 and _text(ok).startswith('WORD dec-ask-1') and bad.returncode == 1 and _text(noid).startswith('WORD dec-ask-1'), _text(ok) + _text(bad) + _text(noid)


def test_deploy_word_serves_one_deploy_session(kit_env, kit_conf, capsys):
    """One deploy word covers its env's targets and resumes under new run ids until deploy record; after it, a separate deploy is refused, whoever
    asks; a record naming one repo's MRs ends that repo's part only; the guard's use (one env command) is the whole word."""
    from _kit import paths
    from bossy.lib.decide import decide
    from bossy.lib.deploys import deploy
    kit_conf({'repos': [{'name': n, 'deploys': [{'target': t, 'branch': f'stage/{n}'} for t in ('env-a', 'env-b')]} for n in ('svc', 'web')]})
    set_json(osp.join(paths.kit_path('board', create=True), 'o1.json'), {'agent': 'opsy-1', 'status': 'working'})

    def word(item='env-a'):
        decide('record', gate='deploy', item=item, question=f"Deploy {', '.join(sorted(item.split(',')))} now?", answer='yes', source='chat', by='owner', no_publish=True)
        return re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    did = word()
    use = lambda run, repo='', env='env-a': decide('check', id_=did, gate='deploy', item=env, use=bool(run), agent=run, repo=repo)
    assert [use('opsy-1'), use('opsy-2'), use('')] == [0, 0, 0], capsys.readouterr().out
    deploy('record', env=['env-a'], mrs=['svc!4'])
    assert [use('opsy-1', 'svc'), use('opsy-1', 'web'), use('opsy-1')] == [1, 0, 0]
    deploy('record', env=['env-a'])
    capsys.readouterr()
    for who in ('opsy-1', 'opsy-3', ''):   # opsy-1: the live agent that used it
        assert use(who) == 1 and 'already used' in capsys.readouterr().out
    did = word('env-a,env-b')   # one deploy of each env it names
    assert [use('opsy-1'), use('opsy-1', env='env-b')] == [0, 0]
    deploy('record', env=['env-a'])
    assert [use('opsy-1'), use('opsy-1', env='env-b')] == [1, 0]
    did = word()
    assert [use('guard'), use('guard'), use('opsy-1')] == [0, 1, 1]


def test_run_proof_word_covers_the_runs_tasks(kit_env, kit_conf, capsys):
    """A proof word on a run (its name or its launch task) covers each area task of that run (buildy areaTasks); never another run's."""
    from _kit import paths
    from bossy.lib.decide import decide
    kit_conf({})
    for n, run, at in (('w1', 'buildy-u-w1', {'web': 'S-1'}), ('w2', 'buildy-u-w2', {'api': 'S-2'}), ('o', 'buildy-o', {'api': 'S-9'})):
        with open(osp.join(paths.kit_path('launches', create=True), f'self-{n}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'run': run, 'areaTasks': at, 'args': {'run': run, 'task': 'O-1' if n == 'o' else 'U-1', 'agents': ['plain-string-agent', {'id': next(iter(at)), 'items': 'A1'}]}}, fh)   # a string entry is skipped, never a crash
    decide('record', gate='proof', item='buildy-u-w1', task='U-1', question='Local tests?', answer='waive local tests', source='chat', by='owner', no_publish=True)
    did = re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    assert [decide('check', id_=did, gate='proof', item=t) for t in ('S-1', 'S-2', 'S-9')] == [0, 0, 1]
    capsys.readouterr()
    assert decide('check', gate='proof', item='S-2') == 0 and f'WORD {did} (waives local; proof ' in capsys.readouterr().out and decide('check', gate='merge', item='S-2') == 1
    decide('record', gate='proof', item='S-7', question='Is the local test waived?', answer='yes', source='chat', by='owner', no_publish=True)
    capsys.readouterr()
    assert decide('check', gate='proof', item='S-7') == 0 and ' (proof S-7)' in capsys.readouterr().out   # a word, never marked a waiver
    decide('record', gate='merge', run='buildy-u-w1', item='A1', question='Go?', answer='yes', source='chat', by='owner', no_publish=True)
    assert decide('check', gate='merge', item='S-1') == 1 and decide('check', gate='deploy', item='S-1') == 1   # only a proof word widens


def test_withdrawn_or_negative_deploy_word_is_no_word(kit_env, kit_conf, capsys):
    """A no outranks an older yes, a hold is no word, only a person's withdraw ends a yes, a take-back text is refused; a plan 'no, X' is a choice."""
    from bossy.lib.decide import decide
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'env-a'}]}]})
    rec = lambda ans: decide('record', gate='deploy', item='env-a', question='Deploy env-a now?', answer=ans, source='chat', by='owner', no_publish=True)
    check = lambda **k: decide('check', gate='deploy', item='env-a', **k)
    assert rec('yes') == 0
    yes = re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    assert check() == 0
    assert rec('no stop (owner withdrew dec-deploy-21)') == 1 and 'decide withdraw' in capsys.readouterr().out
    assert rec('hold') == 0 and 'HOLD' in capsys.readouterr().out
    assert check() == 1 and 'a hold, never a word' in capsys.readouterr().out
    assert check(id_=yes) == 1 and 'outranks older words' in capsys.readouterr().out   # the older yes, named: the newer hold beats it
    assert rec('yes, go') == 0
    yes = re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    assert check(id_=yes) == 0 and check() == 0   # a yes after the hold
    capsys.readouterr()
    assert decide('withdraw', id_=yes, agent='devy-3') == 1 and check(id_=yes) == 0   # a take-back is a person's word
    capsys.readouterr()
    assert decide('withdraw', id_=yes) == 0 and 'WITHDRAWN' in capsys.readouterr().out
    assert check(id_=yes) == 1
    decide('record', gate='plan', item='CU-1', question='Split?', answer='no, keep one MR', source='chat', by='owner', no_publish=True)
    plan = re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    assert decide('check', id_=plan) == 0 and 'WORD' in capsys.readouterr().out   # a plan 'no, X' is a choice
    assert decide('nospec', id_=plan) == 2 and decide('nospec', id_=plan, rationale='wording only') == 0 and 'NOSPEC' in capsys.readouterr().out   # a behaviour answer: no spec change, with a reason


WAIT_Q = 'wait for the web e2e job before recording and moving tasks to inTest?'
@pytest.mark.parametrize('ans, gate, q, neg', [
    ('no need (owner 2026-12-09): record now, move the DEPLOYED tasks to inTest', 'deploy', WAIT_Q, ''), ('no problem, go', 'merge', '', ''),
    ('no worries', 'deploy', '', ''), ('no issue with it', 'merge', '', ''), ('no wait, record now', 'deploy', WAIT_Q, ''), ('no need to wait', 'deploy', '', ''),
    ('no', 'deploy', '', 'no'), ('no, hold it', 'merge', '', 'no'), ('no need to deploy', 'deploy', WAIT_Q, 'no'), ('no problem, but hold the web part', 'deploy', '', 'no'),
    ('no need', 'rollback', 'Roll back svc-staging?', 'no'), ('no need, already there', 'deploy', 'Deploy web to staging?', 'no'),
    ('no wait, not that one', 'deploy', WAIT_Q, 'no'), ('no problem with the code, do not merge', 'merge', '', 'no'), ('No need - leave it', 'close', WAIT_Q, 'no'),
    ('no need', 'merge', 'Merge it before the release freeze?', 'no'), ('cancel', 'deploy', '', 'no'), ('not today', 'deploy', '', 'no'), ('please hold', 'deploy', '', 'no'),
    ('Please cancel it', 'merge', '', 'no'), ('B: Not now', 'deploy', '', 'no'), ('"abort"', 'deploy', '', 'no'), ('not yet', 'deploy', '', 'wait'), ('please wait', 'deploy', '', 'wait'),
    ('pause', 'deploy', '', 'wait'), ('put it on hold', 'deploy', '', 'wait'), ('yes but not today', 'deploy', '', 'wait'), ('ok, hold it', 'deploy', '', 'wait'),
    ('(B) no', 'deploy', '', 'no'), ('rather not', 'deploy', '', 'wait'), ('n', 'deploy', '', 'wait'), ('Web + all java', 'deploy', '', ''), ("yes, don't hold it", 'deploy', '', ''), ('deploy later', 'deploy', '', 'wait'), ('yes, same image (the dec-1 hold stays for code)', 'deploy', '', ''),
    ('A: yes, both', 'deploy', '', ''), ('please deploy it', 'deploy', '', ''), ("'yes: go", 'deploy', '', ''),
    ('n.', 'deploy', '', 'wait'), ('N!', 'deploy', '', 'wait'), ('n, thanks', 'deploy', '', 'wait'), ('ok, no', 'deploy', '', 'wait'), ('yes, actually no', 'deploy', '', 'wait'), ('yes, wait', 'merge', '', 'wait'),
    ('owner 2026-11-20: hold; finish the site first', 'deploy', '', 'no'), ("don't merge it", 'merge', '', 'no'), ('merge it tomorrow', 'merge', '', 'wait'), ('no roll back', 'rollback', '', 'no'),
    ('yes, hold the others', 'deploy', '', ''), ('yes, keep the rest held', 'deploy', '', ''), ("let's not wait, deploy", 'deploy', '', ''), ('freeze is over, go', 'deploy', '', ''), ('deploy hold-fix branch', 'deploy', '', ''),
    ('yes, hold svc!5, ship the rest', 'deploy', '', ''), ('ok no problem', 'deploy', '', ''), ('merge, do not deploy yet', 'merge', '', ''), ('merge it with empty baselines (the owner sleeps tonight)', 'merge', '', '')])
def test_no_need_phrases_are_a_go(kit_env, ans, gate, q, neg):
    """decide._negative: 'no need / no problem / no wait' phrases are a go unless the rest of the answer holds or refuses."""
    from bossy.lib import decide
    assert decide._negative({'gate': gate, 'answer': ans, 'question': q}) == neg
    assert decide._negative({'gate': 'deploy', 'answer': 'B', 'options': [{'key': 'A', 'label': 'Yes'}, {'key': 'B', 'label': 'Not now'}]}) == 'no'


@pytest.mark.parametrize('ans, gate, item, go', [
    *[(a, 'deploy', 'rm-staging', True) for a in ('y.', 'yess', 'Yes, deploy it now', 'do full staging deployment', "owner 2026-12-18 chat: 'do full staging deployment'", 'yes (owner chat 2026-12-22)',
                                                  'Merge and deploy it', 'Let it deploy', 'Include !9643 (Recommended)', 'Cherry-pick now', 'full staging deployment of rm', 'deploy rm-staging', 'yes, svc!5 and svc!6',
                                                  'yes, pinned at 1a2b3c4d')],
    ('deploy prod', 'deploy', 'rm-production', True), ('deploy orders', 'deploy', 'ordersapi', True), ('merge fix-stop-button', 'merge', 'fix-stop-button', True),
    ('ok, stop', 'merge', 'fix-stop-button', False), ('yes, hold', 'deploy', 'hold-fix', False), ('merge fix-stop', 'merge', 'fix-stop-button', False),   # a branch or task name's words are no names
('merge as is', 'merge', '', True), ('roll back', 'rollback', '', True), ('roll it back', 'rollback', '', True),
    *[(a, 'deploy', 'rm-staging', False) for a in (   # one word off the list: never a go
        'ok, stop', "yes, don't do it", 'yes, cancel it', 'deploy? no', 'deploy (no)', 'deploy is cancelled', 'deploy can wait', "ok, let's wait", 'go away', 'full deployment once all is merged', 'yes but not svc!5',
        'yes, leave svc!5 held', "yes, don't deploy svc!5", 'yes, svc!5 later', "let's not wait, deploy", "don't hold it, deploy", 'no problem', 'yes: Web + all java', 'Web + all java', 'bad idea', 'Option B',
        'web broken, kill it', 'do staging deployment if needed', 'deploy to prod?', 'deploy rm-production', 'yes, hm-staging', 'yes, blocked', 'yes unless red', 'ship it after lunch', 'yes. Actually, scrap that', 'do nothing',
        'ok, only merge it', 'yes, merge only', 'ok merge', 'yes, not!5', 'yes, only cherry-pick', 'yes, just the MR', 'it', '!5', '', 'owner said no: deploy window is closed', 'owner declined: deploy is too risky', 'yes (owner chat: hold it)', 'yes (stop)')],
    ('ok, only merge shipping', 'deploy', 'shipping-prod', False), ('deploy web', 'deploy', 'svc,web', False),   # a name picks one of several
    ('merge? no', 'merge', '', False), ('merge is blocked', 'merge', '', False), ('deploy it', 'merge', '', False), ('A', 'merge', '', False), ('bad idea', 'premerge', '', False),
    ('rollback? no', 'rollback', '', False), ('bad idea', 'rollback', '', False)])
def test_an_answer_is_a_go_only_when_every_word_says_so(kit_env, kit_conf, ans, gate, item, go):
    """One word off the list is no go; an MR URL of any host, in any case, pins the go to its MR."""
    from bossy.lib import decide
    kit_conf({'repos': [{'name': 'ordersapi', 'deploys': [{'target': 'rm-staging'}, {'target': 'rm-production'}, {'target': 'hm-staging'}]}, {'name': 'svc'}, {'name': 'web'}]})
    from bossy.lib.deploy_supervise import fixed_question
    rec = {'gate': gate, 'answer': ans, 'item': item}
    assert (decide.word_kind({**rec, 'question': fixed_question(rec)}) == 'yes') is go
    from crafty.lib import process_gates as pg
    for u in ('https://h/g/svc/-/MERGE_REQUESTS/5', 'https://h/o/p/_git/svc/pullrequest/5'):
        kind = lambda a: decide.word_kind({'gate': 'deploy', 'answer': a, 'item': 'rm-staging', 'question': 'Deploy rm-staging now?'})   # noqa: E731
        assert kind(f'yes {u}') == 'yes' and kind(f'yes but not {u}') != 'yes' and pg.deploy_word_pin({'answer': f'yes {u}'})['mrs'] == ['svc!5']
        assert pg.rec_list({'gate': 'deploy', 'item': u})['refs'] == ['svc!5']
    assert pg.rec_list({'gate': 'deploy', 'item': 'Deploy-svc-prod, svc!5'}) == {'list': ['svc-prod', 'svc!5'], 'refs': ['svc!5']}


@pytest.fixture
def words(kit_env, kit_conf, monkeypatch):
    """svc-test, web-test auto, svc-prod asked; put(id, item, answer, hours ago, **fields) writes a record, drop() removes the files, check(**k) = decide check's exit code."""
    from types import SimpleNamespace as NS
    from _kit import paths
    from bossy.lib import deploy_merge as dm
    from bossy.lib.decide import decide
    from bossy.lib.deploy_supervise import fixed_question
    kit_conf({'deploy': {'trigger': 'ask', 'triggers': {'svc-test': 'auto', 'web-test': 'auto'}}, 'repos': [
        {'name': 'svc', 'deploys': [{'target': 'svc-test', 'branch': 't'}, {'target': 'svc-prod', 'branch': 'p', 'production': True}]}, {'name': 'web', 'deploys': [{'target': 'web-test', 'branch': 'a'}]}]})
    dd, now = paths.kit_path('decisions', create=True), datetime.datetime.now(datetime.timezone.utc)

    def put(i, item, answer, h=1, **k):
        at = (now - datetime.timedelta(hours=h)).strftime('%Y-%m-%dT%H:%M:%S.000Z')
        r = {'id': i, 'kind': 'decision', 'status': 'answered', 'gate': 'deploy', 'item': item, 'answer': answer, 'by': 'owner', 'source': 'chat', 'at': at, 'answeredAt': at, 'mrs': [], **k}
        r.setdefault('question', fixed_question(r) or f'Go on {item}?')
        set_json(osp.join(dd, f'{i}.json'), r)
        return r

    def drop(*ids):
        for f in os.listdir(dd):
            if f.endswith('.json') and (not ids or f[:-5] in ids):
                os.remove(osp.join(dd, f))
    check = lambda i='', gate='deploy', item='svc-prod', **k: decide('check', id_=i, gate=gate, item=item, **k)   # noqa: E731
    no = lambda word, *m, env='svc-test': bool(dm.pin_refusal(word, list(m), envs=[env])[1])   # noqa: E731
    return NS(put=put, drop=drop, check=check, no=no, decide=decide)


def test_a_no_on_one_mr_is_seen_on_every_route(words, capsys):
    """process_gates.deploy_left_out reads what deploy_no reads: a gate-less ask, an aged-out file, no agent's yes; an unclear answer never lifts a no."""
    from _kit import log
    w = words
    w.put('dec-a', 'svc!5', 'no')
    assert [w.no(''), w.no('', 'svc!5'), w.no('', 'svc!6'), w.no('', env='web-test')] == [False, True, False, False]   # no -Mrs (a full deploy): the code says what ships (deploy_merge.carries_left_out)
    for i, item, ans, k, lifted in (('dec-b', 'svc-test', 'yes', {'by': 'opsy-1'}, False), ('dec-c', 'svc-test', 'bad idea', {}, False), ('dec-d', 'svc-test', 'yes, svc!6', {}, False),
                                    ('dec-e', 'svc-test', 'yes, svc!5', {}, True), ('dec-f', 'svc-test', 'yes', {'mrs': ['svc!5']}, True), ('dec-g', 'svc!5', 'yes', {}, False), ('dec-h', 'svc!5', 'yes, deploy', {}, True)):
        w.put(i, item, ans, 0, **k)
        assert w.no('', 'svc!5') is not lifted, (item, ans)
        w.drop(i)
    w.put('dec-a', 'svc!5', 'no', gate=None, question='Deploy svc!5 now?')
    assert w.no('', 'svc!5')
    w.drop()
    log.write_log('decisions-log', 'answered', w.put('dec-old', 'svc!5', 'no', 24 * 15))
    w.drop()
    assert w.no('', 'svc!5')
    assert w.decide('withdraw', id_='dec-old') == 0 and not w.no('', 'svc!5')
    w.put('dec-y', 'svc-prod', 'yes', 3)
    w.put('dec-n', 'svc-prod', 'yes but not svc!5', 2)
    assert [w.no('dec-y', 'svc!5', env='svc-prod'), w.no('dec-y', 'svc!6', env='svc-prod')] == [True, False]
    w.put('dec-l', 'svc-prod', 'yes', 1, mrs=['svc!5'])
    assert not w.no('dec-y', 'svc!5', env='svc-prod')   # taken back in
    from crafty.lib import process_gates as pg
    w.drop()
    for a in ('yes, hold svc!5, ship the rest', "yes, don't ship svc!5", 'yes, svc!5 on hold', 'yes, leave svc!5 out', 'deploy all but svc!5', 'yes but svc!5 stays out', 'yes, svc!5 later', 'yes; svc!5: no',
              'yes, drop svc!5', 'yes, svc!5 is not ready', 'yes but not svc!6, svc!5'):   # an MR any answer but a yes names stays out
        w.put('dec-n', 'svc-prod', a, 2)
        w.put('dec-y', 'svc-prod', 'yes', 1)
        assert w.no('dec-y', 'svc!5', env='svc-prod'), a
    w.put('dec-n', 'https://x.test/g/svc/-/merge_requests/5', 'no', 2)
    assert w.no('dec-y', 'svc!5', env='svc-prod')
    w.put('dec-n', 'T-1', 'no: svc!5 and !6', 2)   # a bare !6 is of the one repo it names
    assert [x for _, x in pg.deploy_left_out('', ['svc-prod'])] == ['svc!5', 'svc!6'] and pg.deploy_left_out('', ['web-test']) == []
    w.drop()
    left = lambda word, env: [x for _, x in pg.deploy_left_out(word, [env])]   # noqa: E731
    w.put('dec-n', 'svc!5', 'no', 4)
    w.put('dec-y', 'svc-prod', 'yes, svc!6', 3)
    assert left('dec-y', 'svc-prod') == ['svc!5']   # an older no the word does not cover stands
    w.put('dec-y', 'svc-prod', 'yes', 3)
    assert left('dec-y', 'svc-prod') == ['svc!5']   # nor does a plain yes take it back in
    w.put('dec-y', 'svc-prod', 'yes, svc!5', 3)
    assert left('dec-y', 'svc-prod') == []
    w.put('dec-h', 'svc!5', 'ok, hold svc!5', 1)   # about that MR itself: a no
    assert left('dec-y', 'svc-prod') == ['svc!5']
    w.drop()
    w.put('dec-n', 'svc-prod', 'yes but not svc!5', 3)
    w.put('dec-t', 'svc-test,svc!5', 'yes', 2)   # a word for another target
    assert left('', 'svc-prod') == ['svc!5']
    w.drop()
    for a in ('yes but not svc!5', 'deploy all but svc!5', 'yes, everything but svc!5', 'yes, svc!5 later', 'deploy all, but svc!5', 'yes, drop svc!5', 'svc!5 is broken'):   # an ask stored with no gate
        w.put('dec-n', 'svc-prod', a, 3, gate=None, question='Deploy svc-prod now?')
        w.put('dec-y', 'svc-prod', 'yes', 2)
        assert left('dec-y', 'svc-prod') == ['svc!5'], a
    w.put('dec-n', 'svc-prod', 'svc!5', 3, gate=None, question='Which MRs should not ship to svc-prod?')
    assert left('dec-y', 'svc-prod') == ['svc!5']
    w.drop()
    for item, q, m in (('svc-prod', 'Deploy svc-prod at 18:00 with svc!5?', ['svc!5']), ('svc-prod', 'Deploy svc-prod now, svc!5 later?', []), ('svc-prod', 'Deploy svc-prod without svc!5?', []), ('svc-prod', 'Deploy svc-prod now, park svc!5?', []),
                       ('svc-prod', 'Deploy svc-prod now?', ['svc!5']), ('svc!5', 'Deploy svc!5 tomorrow?', []), ('svc!5', 'svc!5 at 18:00?', []), ('svc-prod,svc!5', 'Deploy svc-prod now?', [])):   # no question of the kit's: what it names stays out ..
        w.put('dec-n', item, 'yes', 3, question=q, mrs=m)
        w.put('dec-y', 'svc-prod', 'yes', 2)
        assert left('dec-y', 'svc-prod') == ['svc!5'], q
        w.put('dec-y', 'svc-prod', 'yes', 2, mrs=['svc!5', 'svc!6'])   # .. until one that names it
        assert left('dec-y', 'svc-prod') == [], q
    w.drop('dec-y')
    for q, m, a, k, out in (('Deploy MR svc!5 to svc-prod?', [], 'yes', {}, []), ('Deploy svc-prod?', ['svc!5'], 'yes', {}, []), ('Deploy svc-prod without svc!5?', [], 'yes', {}, ['svc!5']), ('Deploy svc-prod?', ['svc!5', 'svc!6'], 'yes but not svc!5', {}, ['svc!5']),
                            ('Ship what?', [], 'B', {'options': ['A: Deploy all', 'B: Deploy all except svc!5']}, ['svc!5'])):   # a start used it: its batch went out, what it excludes did not
        w.put('dec-n', 'svc-prod', a, 100, question=q, mrs=m, usedAt='2026-01-01T00:00:00Z', usedBy='opsy-1', **k)
        assert left('', 'svc-prod') == out, (q, a)
    w.put('dec-n', 'svc-prod', 'no', 3, mrs=['svc!5', 'svc!6'])
    w.put('dec-y', 'svc-prod', 'yes, only svc!5', 2, mrs=['svc!5', 'svc!6'])
    assert left('dec-y', 'svc-prod') == ['svc!6']   # a narrowed yes takes back in only what it names
    w.drop()
    w.put('dec-y', 'svc-prod,svc!6', 'yes', 2)   # an MR in the item limits the word as -Mrs does
    assert [w.no('dec-y', x, env='svc-prod') for x in ('svc!6', 'svc!7')] == [False, True]
    w.drop()
    w.put('dec-n', 'T-1', 'no', mrs=['svc!5'])   # recorded on the task
    assert w.no('', 'svc!5')


GO_Q = [   # (gate, item, the kit's own question, other fields of the record)
    ('deploy', 'svc-prod', 'Deploy svc-prod now?', {}), ('deploy', 'Deploy-svc-prod'.lower(), 'Deploy svc-prod now?', {}), ('deploy', 'svc-prod', 'Deploy svc-prod now: svc!5, svc!12?', {'mrs': ['svc!12', 'g/svc!5']}),
    ('deploy', 'svc-prod,https://x.test/g/svc/-/merge_requests/5', 'Deploy svc-prod now: svc!5?', {}), ('deploy', 'svc-prod,svc-test', 'Deploy svc-prod, svc-test now?', {}), ('deploy', 'svc', 'Deploy svc-prod, svc-test now?', {}),
    ('deploy', 'eb-env-a', 'Change FEATURE_X=on on eb-env-a now?', {}), ('deploy', 'svc-prod', ' Deploy svc-prod now? ', {'options': [{'key': 'A', 'label': 'Yes', 'description': ''}, {'key': 'B', 'label': 'No', 'description': ''}]}),
    ('merge', 'web!7', 'Merge web!7 now?', {}), ('premerge', 'web!7,svc!5', 'Merge svc!5, web!7 now?', {}), ('rollback', 'svc-prod', 'Roll back svc-prod to 1a2b3c4 now?', {'commit': '1a2b3c4'}), ('rollback', 'svc-prod', 'Roll back svc-prod to v1.2.3 now?', {'commit': 'v1.2.3'}),
    ('deploy', 'svc-prod', 'Deploy svc-prod at 1a2b3c4d now: svc!5?', {'commit': '1a2b3c4d', 'mrs': ['svc!5']}), ('merge', 'merge-bot!7', 'Merge merge-bot!7 now?', {}),
    ('merge', 'https://h.test/a/web/-/merge_requests/7', 'Merge web!7 now?', {'mrs': ['a/web!7']}), ('merge', 'web!7', 'Merge web!7 now?', {'mrs': ['a/web!7']})]
ASK_AGAIN = {   # what the reviews of the word lists let through or argued about, 2026-12-23: each is asked once more
    ('deploy', 'svc-prod'): """|Deploy it?|Deploy?|Deploy svc-prod?|Deploy svc-prod now|deploy it now?|Deploy web-prod now?|Deploy svc-test now?|Deploy svc-prod, svc-test now?|Deploy svc-prod now: svc!5?|Deploy svc-prod now? svc!5 follows later.
Deploy svc-prod now?\nOnly after QA.|Hold on. Deploy svc-prod now?|Deploy svc-prod now, svc!5 at 18:00?|Deploy svc-prod now, svc!5 on Dec 26?|Deploy svc-prod now, svc!5 provided QA passes?|Deploy svc-prod now and park svc!5?|Deploy svc-prod now and unmerge svc!5?
Deploy svc-prod now, reject svc!5?|Deploy all MRs bar svc!5 to svc-prod?|Deploy all MRs beside svc!5 to svc-prod?|Deploy only svc!5 to svc-prod?|Deploy svc-prod now, omitting svc!5?|Deploy it? On staging.|Deploy it? Staging, I mean.|Release the lock to fix svc-prod?|Release of svc-prod ok?
Release the hold to fix svc-prod?|Release the branch protection on svc-prod?|Release notes for svc-prod fine?|Deploy plan for svc-prod?|Deploy svc to staging?|Deploy to staging?|Deploy to UAT?|Deploy main to web?|Deploy production now?
Deploy svc to production now?|Deploy svc-prod at 18:00?|Deploy svc-prod, at 18?|Deploy svc-prod in two hours?|Deploy svc-prod this week?|Deploy svc-prod as scheduled?|Deploy svc-prod once svc!9 is merged?|Deploy svc-prod, failed?|Deploy svc-prod (staging only)?
Deploy svc-prod now? It is running a migration.|Deploy svc-prod now? You said: "at 18:00"|Did the tests pass? Deploy svc-prod.|Merge svc!5 now?|Hold svc-prod until Monday?|Don't deploy svc-prod today?|Is svc-prod fine as it is?|Restart it?|Change X on svc-prod now?
Deploy the waiting batch to svc-prod?|Deploy MR svc!5 to svc-prod?|OK to merge and deploy svc-prod?|Full deploy of svc-prod?""",
    ('deploy', 'svc-test,svc-prod'): 'Deploy svc-test now?|Deploy svc to staging?|Deploy svc to test?|Deploy both?', ('deploy', 'svc'): 'Deploy svc-test now?|Deploy svc now?', ('deploy', 'svc-prod,T-1'): 'Deploy svc-prod now?|Deploy svc-prod,T-1 now?',
    ('deploy', 'svc-prod,svc!5'): 'Deploy svc-prod now?|Deploy svc-prod now: svc!6?|Deploy svc-prod now: svc!5, svc!6?', ('deploy', 'svc!5'): 'Deploy svc!5 now?|Deploy svc!5 tomorrow?|Release svc!5 from the batch?|Restart it?',
    ('deploy', 'Deploy-svc-prod'): 'Restart it?', ('deploy', 'eb-env-a'): 'Restart eb-env-a and eb-env-b?|Turn FEATURE_X on, eb-env-b?|Change X on eb-env-a now?|Change X=1 on eb-env-b now?|Change X=1 on eb-env-a now, Y=2 later?|Change <KEY=value> on eb-env-a now?|Deploy eb-env-a now?',
    ('merge', 'web!7'): 'Merge web!8 now?|Merge web!7?|Merge !7 now?|Merge web!7, svc!5 now?|Merge web!7 at 18:00?|Merge web!7 into main now?|Merge 3 MRs?|Merge all MRs?|Merge main into web!7?|Merge conflict in web!7: rebase it?|Revert web!7?|Deploy web!7 now?',
    ('merge', 'web!7,svc!5'): 'Merge web!7 now?|Merge both?', ('merge', 'fix/login'): 'Merge fix/login now?', ('merge', 'web!7,T-1'): 'Merge web!7 now?', ('merge', 'a/web!7,b/web!7'): 'Merge web!7 now?',
    ('rollback', 'svc-prod'): 'Roll back svc-prod now?|Roll back svc-prod to <sha or version> now?|Revert commit 1a2b3c4 on svc-prod?|Roll back the DB on svc-prod?|Roll back to staging?|Rollback plan for svc-prod ok?|Deploy svc-prod now?'}


def test_a_bare_yes_is_a_go_only_to_the_kits_own_question(kit_env, kit_conf, capsys):
    """The whole question is the one fixed_question writes for the record; the gate's own verb goes whatever was asked; the ask to repeat is that question."""
    from bossy.lib import decide
    from bossy.lib.deploy_supervise import fixed_question
    kind = lambda gate, item, q, a='yes', **k: decide.word_kind({'gate': gate, 'answer': a, 'item': item, 'question': q, **k})   # noqa: E731
    say = {'deploy': 'yes, deploy', 'rollback': 'yes, roll back'}
    repos = [{'name': 'svc', 'deploys': [{'target': 'svc-test', 'branch': 'staging/acme'}, {'target': 'svc-prod', 'branch': 'main'}]}, {'name': 'web', 'deploys': [{'target': 'web-prod'}]}, {'name': 'merge-bot'}]
    for own in ({}, {'deploy': {'answerWords': {'yes': ['yes', 'ok, go']}}}):
        kit_conf({'repos': repos, **own})
        for gate, item, q, k in GO_Q:
            assert [kind(gate, item, q, a, **k) for a in ('yes', 'ok, go', 'no', 'yes, wait')] == ['yes', 'yes', 'no', 'wait'], q
            assert 'Change' in q or fixed_question({'gate': gate, 'item': item, **k}) == q.strip()
            assert f'"{q.strip()}"' in decide.confirm_text({'gate': gate, 'item': item, 'answer': 'hm', **k}) or 'Change' in q
        for (gate, item), qs in ASK_AGAIN.items():
            for q in re.split(r'[|\n](?!Only)', qs):
                assert [kind(gate, item, q, a) for a in ('yes', 'ok, go')] == ['unclear'] * 2 and kind(gate, item, q, say.get(gate, 'yes, merge')) == 'yes', (item, q)
    for k in ({'mrs': ['svc!5']}, {'commit': '1a2b3c4d'},{'mrs': ['!5']}, {'mrs': ['later']}, {'options': ['A: Yes — svc!5 tomorrow', 'B: No']}, {'options': ['A: Yes, tonight', 'B: Yes']}):   # what the record holds and the question does not say
        assert kind('deploy', 'svc-prod', 'Deploy svc-prod now?', **k) == 'unclear', k
    for item, m in (('a/web!7', 'b/web!7'), ('https://h.test/a/web/-/merge_requests/7', 'b/web!7'), ('https://h.test/a/web/-/merge_requests/7', 'https://h2.test/a/web/-/merge_requests/7'), ('a/web!7', 'ba/web!7')):   # two MRs, one short name
        assert kind('merge', item, 'Merge web!7 now?', mrs=[m]) == 'unclear' and not fixed_question({'gate': 'merge', 'item': item, 'mrs': [m]}), (item, m)
    ask = lambda **k: decide.decide('ask', agent='opsy-1', no_publish=True, **k)   # noqa: E731
    assert ask(gate='deploy', item='svc-prod', mrs=['svc!6,svc!5']) == 0
    did = re.search(r'DECISION (\S+) pending', capsys.readouterr().out).group(1)
    assert decide.decide('answer', id_=did, answer='A', no_publish=True) == 0 and 'CONFIRM' not in capsys.readouterr().out and decide.decide('check', id_=did, gate='deploy', item='svc-prod') == 0
    assert 'pin: svc!5, svc!6 only | question: Deploy svc-prod now: svc!5, svc!6?' in capsys.readouterr().out
    assert ask(gate='rollback', item='svc-prod') == 2   # no version: nothing to ask yet
    assert decide.decide('record', gate='deploy', item='svc-prod', answer='yes', source='chat', no_publish=True) == 2 and 'the question to ask: Deploy svc-prod now?' in capsys.readouterr().out


def test_a_yes_covers_only_what_its_question_named(words, capsys, monkeypatch):
    """A bare yes goes no further than the kit's question: its version, its MRs (fewer when the answer names some), its option value; and each question
    the kit prints, with the command printed beside it, ends in a word for every target it names."""
    from types import SimpleNamespace as NS
    from bossy.lib import decide, deploy_merge as dm, deploys
    from bossy.lib.deploys import deploy
    from crafty.lib import guard_localenv as gl, process_gates as pg
    w, said = words, lambda: capsys.readouterr().out
    monkeypatch.setattr(deploys, 'mr_target_branch', lambda r, fx=None: 'main')
    for asked, used, ok in (('v1.2.3', 'v1.2.3', True), ('v1.2.3', 'v1.2.30', False), ('v1.2.3', 'v1.2.3-rc1', False), ('7', '7abcdef', False), ('7', '7', True), ('1a2b3c4', '1a2b3c4d5e', True), ('1a2b3c4d5e', '1a2b3c4', True), ('1a2b3c4', '1a2b3c5', False)):
        w.put('dec-r', 'svc-prod', 'yes', gate='rollback', commit=asked)
        assert (w.check('dec-r', 'rollback', commit=used) == 0) is ok, (asked, used)
    assert w.check('dec-r', 'rollback') == 1 and 'pass -Commit' in said()   # which version goes unseen
    w.drop()
    for item, m, ask, ok in (('web!7', [], 'web!7', True), ('web!7', [], 'web!7,web!8', False), ('web!7', ['svc!5'], 'web!7', True), ('web!7', ['svc!5'], 'web!7,svc!5', True)):
        w.put('dec-m', item, 'yes', gate='merge', mrs=m)
        assert (w.check('dec-m', 'merge', ask) == 0) is ok, (item, m, ask)
    w.drop()
    for a, five, six in (('yes', True, True), ('yes, svc!5 only', True, False), ('just svc!5, go', True, False), ('yes, svc!5', True, False), ('yes, deploy !5', True, False), ('yes, include svc!9', True, True), ('yes, only svc!9', False, False), ('yes, svc!9', False, False)):
        w.put('dec-y', 'svc-prod', a, mrs=['svc!5', 'svc!6'])
        assert [not w.no('dec-y', x, env='svc-prod') and w.check('dec-y', item='svc-prod') == 0 for x in ('svc!5', 'svc!6')] == [five, six], a
        assert ('svc!6' in [x for _, x in pg.deploy_left_out('dec-y', ['svc-prod'])]) is not six, a   # not taken: it stays out
    w.drop()
    w.put('dec-n', 'svc-prod', 'yes but not svc!5', 3)
    w.put('dec-y', 'svc!5', 'yes, deploy', 1, question='Deploy svc!5 to svc-test?')   # a yes for the other env
    assert [x for _, x in pg.deploy_left_out('', ['svc-prod'])] == ['svc!5'] and not pg.deploy_left_out('', ['svc-test'])
    w.drop()
    w.put('dec-n', 'svc!5', 'no', 1, question='Deploy svc!5 to svc-test?')   # a no is not narrowed
    assert [x for _, x in pg.deploy_left_out('', ['svc-prod'])] == ['svc!5']
    w.drop()
    put = lambda item, q, **k: w.decide('record', gate=k.pop('gate', 'deploy'), item=item, question=q, answer='yes', source='chat', by='owner', no_publish=True, **k)   # noqa: E731
    assert put('a/web!7', 'Merge web!7 now?', gate='merge', mrs=['b/web!7']) == 1 and put('svc-prod', 'Deploy svc-prod at main now?', commit='main') == 1 and put('eb-a,eb-b', 'Change X=1 on eb-a,eb-b now?') == 1
    w.put('dec-m', 'a/web!7', 'yes', gate='merge')
    assert [w.check('dec-m', 'merge', x) for x in ('a/web!7', 'web!7', 'b/web!7')] == [0, 0, 1]
    w.put('dec-y', 'svc-prod', 'yes')
    assert [w.check('dec-y', item=x) for x in ('svc-prod', 'svc-prod,web-test')] == [0, 1]
    w.drop()
    w.put('dec-y', 'svc-prod', 'A', options=['A: Deploy only svc!5', 'B: Deploy svc!5 and svc!6', 'C: No'])   # a key: its label's MRs
    assert [w.no('dec-y', x, env='svc-prod') for x in ('svc!5', 'svc!6')] == [False, True]
    w.drop()
    w.put('dec-o', 'eb-env-a', 'yes', question='Change X=1 on eb-env-a now?')
    rec = lambda note: deploy('record', env=['eb-env-a'], decision='dec-o', note=note)   # noqa: E731
    monkeypatch.setattr(gl, 'env_change_rx', lambda: r'(?P<verb>update-environment)')
    monkeypatch.setattr(gl.proc, 'kit_cmd', lambda *x, **k: (capsys.readouterr(), w.decide('check', id_=x[4], gate=x[6], item=x[8], use='-Use' in x, agent='guard'), NS(out=capsys.readouterr().out, err='', code=0))[2])
    opt = 'KIT_DECISION=dec-o aws elasticbeanstalk update-environment --environment-name eb-env-a --option-settings Namespace=aws:env,OptionName=%s,Value=%s'
    run = lambda c: gl.check_deployed_env({'raw': c})   # noqa: E731
    for c, why in ((opt % ('X', '2'), 'does not set X=1'), (opt % ('X', '10'), 'does not set X=1'), (opt % ('X', '1') + ' Namespace=aws:env,OptionName=Y,Value=1', 'also sets Y'), (opt % ('Y', '1'), 'does not set X=1'),
                   (opt % ('X', '1') + ' --version-label b9', 'also passes --version-label'), (opt % ('X', '1') + ' && ' + opt % ('X', '1'), 'more than one change'), (opt % ('X', '10') + ' --region 1', 'does not set X=1')):
        assert why in (run(c) or ''), c   # refused before the use: the word stays good
    for i, q, ok in (('dec-p', 'Deploy svc-prod now?', False), ('dec-q', 'Change X=1 on svc-prod now?', True)):   # neither yes stands for the other
        w.drop()
        w.put(i, 'svc-prod', 'yes', question=q)
        assert (dm.deploy_word('svc-prod', i)[0] != '') is not ok and (w.check(item='svc-prod') == 0) is not ok, q
        assert (run((opt % ('X', '1')).replace('eb-env-a', 'svc-prod').replace('dec-o', i)) is None) is ok, q
    w.drop()
    for v in ('a,b', 'a==', 'https://x.test/?a=1&b=2', ''):
        w.put('dec-o', 'eb-env-a', 'yes', question=f'Change X={v} on eb-env-a now?')
        assert decide.word_kind(decide.decisions.records()[0]) == 'yes' and gl._other_change(opt % ('X', v), f'X={v}', 'eb-env-a') == '', v
    w.put('dec-o', 'eb-env-a', 'yes', question='Change X=1 on eb-env-a now?')
    assert rec('Y=2') == 1 and rec('X=1, Y=2') == 1 and run(opt % ('X', '1')) is None and rec('X=1') == 0
    w.drop()
    ask = lambda **k: decide.decide('ask', agent='opsy-1', no_publish=True, **k)   # noqa: E731
    for k, text, checks in (({'item': 'svc'}, 'Deploy svc-prod, svc-test now?', ('svc-prod', 'svc-test')), ({'item': 'prod', 'mrs': ['svc!5']}, 'Deploy svc-prod now: svc!5?', ('svc-prod',)), ({'item': 'svc-prod', 'commit': '1a2b3c4d'}, 'Deploy svc-prod at 1a2b3c4d now?', ('svc-prod',)),
                            ({'item': 'eb-env-a', 'question': 'Change X=1 on eb-env-a now?'}, 'Change X=1 on eb-env-a now?', ('eb-env-a',))):
        said()
        assert ask(gate='deploy', **k) == 0
        did = re.search(r'DECISION (\S+) pending', said()).group(1)
        assert decide.decide('answer', id_=did, answer='A', no_publish=True) == 0 and [w.check(did, item=t) for t in checks] == [0] * len(checks) and f'question: {text}' in said(), k
    assert ask(gate='merge', item='web!7') == 0 and 'BESIDE IT, for the person: web!7 goes into main' in said()
    o = next(x for x in decide.decisions.records() if x.get('beside'))
    assert o['question'] == 'Merge web!7 now?' and decide.decisions.request_data(o)['options'][0]['tradeoff'] == 'web!7 goes into main' and decide.decisions.ask_payload([o])['questions'][0]['options'][0]['description'] == 'web!7 goes into main'
    assert decide._merge_ask_moot(o, lambda r: 'merged') and not decide._merge_ask_moot(o, lambda r: 'opened')
    w.drop()
    for gate, item, k, checks in (('deploy', 'svc-prod', {}, ('svc-prod',)), ('deploy', 'svc', {}, ('svc-prod', 'svc-test')), ('deploy', 'svc-prod,svc!5', {}, ('svc-prod',)), ('rollback', 'svc-prod', {'commit': 'v1.2.3'}, ('svc-prod',)), ('merge', 'web!7', {}, ('web!7',)),
                                  ('merge', 'T-1', {'mrs': ['web!7']}, ('web!7',))):   # what CONFIRM prints is what decide record takes
        text = decide.confirm_text(w.put('dec-u', item, 'fine by me', 2, gate=gate, question='Shall we?', **k))
        q, f = re.search(r'exactly "([^"]+)"', text).group(1), dict(re.findall(r'-(Gate|Item|Mrs|Commit) ([^\s\]\[<]+)', text))
        said()
        assert decide.decide('record', gate=f['Gate'], item=f['Item'], mrs=[f['Mrs']] if 'Mrs' in f else [], commit=f.get('Commit', ''), question=q, answer='yes', source='chat', by='owner', no_publish=True) == 0 and 'CONFIRM' not in said(), text
        assert [w.check('', gate, t, commit=f.get('Commit', '')) for t in checks] == [0] * len(checks), (text, said())
        w.drop()
    assert 'svc!5, svc!6, named by the old question, stay out' in decide.confirm_text({'id': 'd', 'gate': 'deploy', 'item': 'svc-prod', 'answer': 'yes', 'question': 'Deploy svc-prod now? It carries svc!5 and svc!6.'})
    put = lambda gate, item, a: w.decide('record', gate=gate, item=item, question='Deploy it?', answer=a, source='chat', by='owner', no_publish=True)   # noqa: E731
    assert [put('deploy', 'all', 'yes, deploy'), put('deploy', 'prod', 'yes, deploy'), put('deploy', 'prod', 'no'), put('rollback', 'svc', 'yes, roll back')] == [1, 1, 0, 1]   # a group holds, it never deploys
    w.drop()
    for item, k in (('svc-prod web-test', {}), ('svc-prod now', {}), ('svc', {}), ('Merge-web!7', {'gate': 'merge'}), ('!7', {'gate': 'merge'})):   # a late no, however its item is written
        w.put('dec-y', *(('web!7', 'yes', 3) if k else ('svc-prod', 'yes', 3)), **k)
        assert w.decide('record', gate=k.get('gate', 'deploy'), item=item, question='Go?', answer='no', source='chat', by='owner', no_publish=True) == 0
        assert w.check('dec-y', k.get('gate', 'deploy'), 'web!7' if k else 'svc-prod') == 1, item
        w.drop()


def test_a_newer_no_beats_the_standing_auto_word(words, capsys, monkeypatch):
    """A no on an auto target stops the auto word and an older yes, on the check, the deploy routes and the due flag, until a newer yes."""
    from bossy.lib import deploy_merge as dm
    from bossy.lib.deploy_supervise import deploy_holds
    from types import SimpleNamespace as NS
    w = words

    def child(s, a, **k):   # the decide check child, in this process
        capsys.readouterr()
        code = w.check(a[a.index('-Id') + 1] if '-Id' in a else '', item=a[a.index('-Item') + 1])
        return NS(out=capsys.readouterr().out, code=code)
    monkeypatch.setattr(dm.util, 'kit_cmd', child)
    held = lambda: (deploy_holds({'ready': ['svc-test (1 MR(s))'], 'mrsOf': {'svc-test': ['svc!1']}}).get('svc-test') or {}).get('state')   # noqa: E731
    auto = lambda word='': [w.check(word, item='svc-test'), bool(dm.deploy_word('svc-test', word)[1]), held()]   # noqa: E731
    say = lambda q, a: w.decide('record', gate='deploy', item='svc-test', question=q, answer=a, source='chat', by='owner', no_publish=True)   # noqa: E731
    assert auto() == [0, False, None]   # the rule alone deploys
    say('Deploy svc-test?', 'no - dont deploy anything to test')
    assert auto() == [1, True, 'held'] and w.check(item='web-test') == 0   # another auto target goes on
    w.put('dec-y', 'svc-test', 'yes', 2)
    assert auto('dec-y') == [1, True, 'held'] and auto() == [1, True, 'held']   # an older yes with it
    say('Deploy svc-test now?', 'yes')
    assert auto()[:2] == [0, False] and held() != 'held'


def test_an_option_key_reads_as_its_label(kit_env):
    from bossy.lib import decide
    assert [decide._negative({'gate': 'deploy', 'answer': a, 'options': [{'key': 'B', 'label': 'Not now'}]}) for a in ('Option B', 'B please', 'b, thanks')] == ['no'] * 3


def test_a_reused_id_does_not_hide_an_aged_no(words):
    from _kit import log
    w = words
    log.write_log('decisions-log', 'answered', w.put('dec-now', 'svc-test', 'no', 24 * 15, question='Deploy svc-test now?'))
    w.drop()
    assert w.check(item='svc-test') == 1
    w.put('dec-now', 'web-test', 'yes', question='Deploy svc-test now?')   # another target
    assert w.check(item='svc-test') == 1
    for k in ({'status': 'pending'}, {'by': 'opsy-1'}):   # asked again and still open, or an agent's yes
        w.put('dec-now', 'svc-test', 'yes', question='Deploy svc-test now?', **k)
        assert w.check(item='svc-test') == 1, k
    w.put('dec-now', 'svc-test', 'yes', question='Deploy svc-test now?')   # its answer corrected
    assert w.check(item='svc-test') == 0


def test_a_newer_no_beats_a_merge_word(words):
    w = words
    m = lambda i, item, ans, h, **k: w.put(i, item, ans, h, gate='merge', question=f'Merge {item} now?', **k)   # noqa: E731
    for item, k, held in (('web!7', {}, 1), ('web', {}, 1), ('svc!1,web!7', {}, 1), ('all', {}, 1), ('', {'mrs': ['web!7']}, 1), ('web!8', {}, 0), ('svc', {}, 0)):
        for ans in ('no', 'bad idea'):
            w.drop()
            m('dec-y', 'web!7', 'yes', 3)
            m('dec-n', item, ans, 1, **k)
            assert [w.check('dec-y', 'merge', 'web!7'), w.check('', 'merge', 'web!7')] == [held] * 2, (item, ans)
    m('dec-n', 'web!7', 'no', 4)
    assert w.check('dec-y', 'merge', 'web!7') == 0   # the yes is newer
    m('dec-n', 'web', 'yes but not web!7', 1)
    assert w.check('dec-y', 'merge', 'web!7') == 1
    w.drop('dec-n')
    m('dec-y', 'web!7,web!8', 'yes but not web!8', 3)
    assert [w.check('dec-y', 'merge', x) for x in ('web!7', 'web!8')] == [1, 1]   # asked once more
    m('dec-y', 'web!7', 'ok, hold web!7', 3)
    assert w.check('dec-y', 'merge', 'web!7') == 1
    m('dec-y', 'web!7', 'yes', 3)
    w.put('dec-g', 'web', 'no', gate=None, question='Merge the two config files into one now?')   # no merge ask
    m('dec-u', 'web!7', 'bad idea', 2)
    m('dec-c', 'web!7', 'yes', 1)
    assert w.check('dec-y', 'merge', 'web!7') == 0   # the unclear answer was confirmed


def test_an_unclear_answer_is_handed_back_once(words, capsys):
    """Neither yes nor no: no go on any word gate until one confirmation, no hold on record; one in use serves its deploy; a waiver check does not ask for a merge."""
    w = words
    for gate, item in (('deploy', 'svc-prod'), ('merge', 'web!7'), ('rollback', 'svc-prod')):
        w.drop()
        w.put('dec-y', item, 'yes', 3, gate=gate, commit='1a2b3c4')
        w.put('dec-u', item, 'Web + all java', gate=gate)
        capsys.readouterr()
        assert w.check('dec-u', gate, item) == 1 and 'Ask the person ONCE' in capsys.readouterr().out, gate
        assert w.check('dec-y', gate, item) == 1 and 'dec-u answered' in capsys.readouterr().out, gate   # an older yes is no way round it
        w.put('dec-c', item, 'yes', 0, gate=gate, commit='1a2b3c4')
        assert w.check('dec-c', gate, item, commit='1a2b3c4') == 0, gate
    w.drop()
    w.put('dec-u', 'svc-test', 'Web + all java', 30)
    assert w.check(item='svc-test') == 1   # the auto word waits for it too
    w.put('dec-c', 'svc-test', 'yes', 20)
    assert w.check(item='svc-test') == 0
    w.put('dec-u', 'svc-prod', 'Web + all java', 3)
    w.put('dec-c', 'svc-prod', 'yes', 2, usedAt=w.put('x', '', '', 1)['at'], usedBy='deploy record')
    assert w.check() == 1   # the confirming yes is used up: the answer it confirmed is no second word
    w.drop()
    w.put('dec-u', 'svc-prod', 'Web + all java', usedAt=w.put('x', '', '', 0.5)['at'], usedBy='opsy-1', usedFor=['svc-prod'])
    w.drop('x')
    assert w.check('dec-u', agent='opsy-1') == 0
    w.put('dec-w', 'web!7', 'waive the local tests', gate='merge')
    assert [w.check('dec-w', 'merge,scope,other,proof', 'web!7'), w.check('dec-w', 'merge', 'web!7')] == [0, 1]
    w.put('dec-w', 'web!7', "don't test it, just review", gate='merge', question='Waive the local tests?')
    assert w.check('dec-w', 'merge,scope,other,proof', 'web!7') == 0
    for a in ('wait', 'do not waive it', 'never'):
        w.put('dec-v', 'web!7', a, 0.5, gate='merge')
        assert w.check('dec-w', 'merge,scope,other,proof', 'web!7') == 1, a
    capsys.readouterr()
    assert w.decide('record', gate='deploy', item='svc-prod', question='Which?', answer='Web + all java', source='chat', no_publish=True) == 0
    out = capsys.readouterr().out
    assert 'CONFIRM dec-' in out and 'HOLD' not in out


def test_a_no_beats_an_older_yes_wherever_it_was_given(kit_env, kit_conf, capsys):
    """process_gates.deploy_no: a no on the env, its repo (ask + answer), a group, or one whose file aged out beats an older yes (with -Id, a used one
    too) and the auto word; another target's no does not; an unreadable record refuses; decide withdraw ends an aged one."""
    from _kit import jsonio, paths
    from bossy.lib.decide import decide
    from bossy.lib.deploy_supervise import deploy_holds
    kit_conf({'deploy': {'trigger': 'ask', 'triggers': {'svc-test': 'auto'}}, 'repos': [{'name': 'pycode', 'aliases': ['py'], 'deploys': [{'target': 'svc-test'}]},
                                                                                       {'name': 'web', 'deploys': [{'target': 'web-test'}, {'target': 'svc-app-test'}]}]})
    ddir = paths.kit_path('decisions', create=True)
    now = datetime.datetime.now(datetime.timezone.utc)
    ago = lambda h: (now - datetime.timedelta(hours=h)).strftime('%Y-%m-%dT%H:%M:%S.000Z')

    def put(i, item, answer, h, **k):
        set_json(osp.join(ddir, f'{i}.json'), {'id': i, 'kind': 'decision', 'status': 'answered', 'gate': 'deploy', 'item': item, 'question': f'Deploy {item} now?', 'answer': answer,
                                               'by': 'owner', 'source': 'chat', 'at': ago(h), 'answeredAt': ago(h), 'mrs': [], **k})
    check = lambda **k: decide('check', gate='deploy', item='svc-test', **k)
    for item, held in (('svc-test', 1), ('pycode', 1), ('py', 1), ('svc', 1), ('test', 1), ('all', 1), ('web-test', 0), ('web', 0), ('svc-app-test', 0)):
        put('dec-no', item, 'no', 1)
        put('dec-yes', 'svc-test', 'yes', 3, usedAt=ago(0), usedBy='opsy-1', usedFor=['svc-test'])   # written after the no
        assert [check(id_='dec-yes'), check()] == [held] * 2, (item, capsys.readouterr().out)
        jsonio.write_state(osp.join(ddir, 'dec-yes.json'), {'id': 'dec-yes', 'status': 'withdrawn', 'gate': 'deploy'}, 2)
        assert check() == held, (item, capsys.readouterr().out)   # the auto word
    put('dec-ask', 'svc-test', 'no', 0, gate=None)   # an ask stored with no gate: no go when named, and it beats an older yes
    put('dec-yes', 'svc-test', 'yes', 1)
    assert [check(id_='dec-ask'), check(id_='dec-yes'), check()] == [1, 1, 1], capsys.readouterr().out
    os.remove(osp.join(ddir, 'dec-ask.json'))
    put('dec-ask', '', 'no', 0, gate=None, question='Ship svc-test now?')
    assert check(id_='dec-yes') == 1
    put('dec-ask', 'svc-test', 'no change needed', 0, gate=None, by='coordinator', kind='envfix', question='Fix the env, then deploy?')
    assert check(id_='dec-yes') == 0, capsys.readouterr().out   # an env fix is no deploy answer
    os.remove(osp.join(ddir, 'dec-ask.json'))
    put('dec-yes', 'svc-test', 'yes', 0)
    put('dec-no', 'pycode', 'no', 1)
    assert check(id_='dec-yes') == 0 and check() == 0   # a yes after it
    for f in ('dec-no', 'dec-yes'):
        os.remove(osp.join(ddir, f'{f}.json'))
    from _kit import log
    log.write_log('decisions-log', 'answered', {'id': 'dec-old', 'gate': 'deploy', 'item': 'pycode', 'question': 'Deploy?', 'answer': 'no', 'answeredAt': ago(2)})
    capsys.readouterr()
    assert check() == 1 and 'dec-old answered no' in capsys.readouterr().out
    assert deploy_holds({'ask': ['svc-test: pycode!1', 'web-test: web!1']}).keys() == {'svc-test'}
    assert decide('withdraw', id_='dec-old') == 0 and check() == 0
    put('dec-yes', 'svc-test', 'yes', 1)
    with open(osp.join(ddir, 'dec-torn.json'), 'wb') as fh:
        fh.write(b'\0' * 80)
    capsys.readouterr()
    assert [check(id_='dec-yes'), check()] == [1, 1] and 'unreadable decision record' in capsys.readouterr().out


def test_deploy_word_scope_by_group_mr_and_row(kit_env, kit_conf, capsys):
    """Group names across spellings; a no or an exclusion on one MR; two rows of a repo in one env; a refused rollback; deploy.hold; a torn no withdrawn."""
    from _kit import log, paths
    from bossy.lib import deploy_merge as dm
    from bossy.lib.decide import decide
    from crafty.lib import process_gates as pg
    kit_conf({'deploy': {'hold': ['web_live'], 'triggers': {'web_live': 'auto'}}, 'repos': [
        {'name': 'svc', 'deploys': [{'target': 'svc-prod'}]}, {'name': 'web', 'deploys': [{'target': 'web_live', 'branch': 'a'}, {'target': 'web_live', 'branch': 'b'}]}]})
    assert [pg.deploy_covers(x, t) for x, t in (('production', 'svc-prod'), ('live', 'web_live'), ('web_live', 'svc-prod'), ('-', 'svc-prod'))] == [True, True, False, False]
    assert dm.deploy_word('web_live', '') == ('', 'web_live is held by config: deploy.hold')
    ddir = paths.kit_path('decisions', create=True)
    now = datetime.datetime.now(datetime.timezone.utc)
    ago = lambda h: (now - datetime.timedelta(hours=h)).strftime('%Y-%m-%dT%H:%M:%S.000Z')

    def put(i, item, answer, h, **k):
        r = {'id': i, 'status': 'answered', 'gate': 'deploy', 'item': item, 'question': f'Deploy {item} now?', 'answer': answer, 'by': 'owner', 'answeredAt': ago(h), **k}
        set_json(osp.join(ddir, f'{i}.json'), r)
        return r
    put('dec-y', 'svc-prod', 'yes', 3)
    no = lambda word, *m: dm.pin_refusal(word, list(m), envs=['svc-prod'])[1]
    for item, ans in (('svc!5', 'no'), ('svc-prod', 'yes but not svc!5')):
        put('dec-n', item, ans, 1)
        assert 'dec-n' in no('dec-y', 'svc!5') and not no('dec-y') and 'dec-n' in no('', 'svc!5') and not no('dec-y', 'svc!6'), (item, ans)
        put('dec-z', 'svc-prod', 'yes, svc!5', 0)
        assert not no('dec-z', 'svc!5') and not no('', 'svc!5')   # a newer yes for it
        os.remove(osp.join(ddir, 'dec-z.json'))
    put('dec-n', 'web_live', 'yes but not svc!5', 1)
    assert not no('dec-y', 'svc!5')   # another env's exclusion
    os.remove(osp.join(ddir, 'dec-n.json'))
    used = put('dec-w', 'web_live', 'yes', 2, usedAt=ago(1), usedBy='o', usedFor=['web_live'], rows={'web>web_live>a': ['4']})
    log.write_log('deploy-log', 'record', {'target': 'web_live', 'mrs': ['web!4']})
    assert pg.deploy_session_open(used, ['web_live'], 'web') and not pg.deploy_session_open({**used, 'rows': {}}, ['web_live'], 'web')
    used = put('dec-y', 'svc-prod', 'yes', 2, usedAt=ago(1), usedBy='o', usedFor=['svc-prod'])
    for item, ans, open_ in (('svc-prod', 'no, keep it', True), ('svc', 'yes', False)):
        put('dec-rb', item, ans, 0, gate='rollback')
        assert pg.deploy_session_open(used, ['svc-prod'], 'svc') is open_
    log.write_log('decisions-log', 'answered', put('dec-torn', 'svc-prod', 'no', 0))
    with open(osp.join(ddir, 'dec-torn.json'), 'wb') as fh:
        fh.write(b'\0' * 80)
    assert decide('withdraw', id_='dec-torn') == 0 and json.load(open(osp.join(ddir, 'dec-torn.json'), encoding='utf-8'))['item'] == 'svc-prod', capsys.readouterr().out


def test_target_trigger_key_auto_and_its_holds(kit_env, kit_conf, capsys):
    """Owner 2026-12-08: deploy.triggers auto beats deploy.trigger ask for its targets; a shared target stays ask; a recorded hold beats auto."""
    from bossy.lib.decide import decide
    kit_conf({'deploy': {'trigger': 'ask', 'triggers': {'svc': 'auto'}},
              'repos': [{'name': 'svc', 'deploys': [{'target': 'solo'}, {'target': 'shared'}]}, {'name': 'web', 'deploys': [{'target': 'shared'}, {'target': 'askenv'}]}]})
    assert decide('check', gate='deploy', item='solo') == 0 and 'WORD config' in capsys.readouterr().out
    assert decide('check', gate='deploy', mrs=['g/svc!5']) == 1   # svc also deploys to the ask target shared
    # a word pinned to svc!1 never shadows auto; on an ask target the pin stays
    for env in ('solo', 'askenv'):
        decide('record', gate='deploy', item=env, question=f'Deploy {env} now?', answer='yes, only svc!1', source='chat', by='owner', no_publish=True)
    capsys.readouterr()
    assert decide('check', gate='deploy', item='solo') == 0 and 'WORD config' in capsys.readouterr().out
    assert decide('check', gate='deploy', item='solo', mrs=['g/svc!1']) == 0 and capsys.readouterr().out.startswith('WORD dec-')
    assert decide('check', gate='deploy', item='askenv') == 0 and 'pin: ' in capsys.readouterr().out
    decide('record', gate='deploy', item='solo', question='Deploy solo?', answer='yes but not svc!2', source='chat', by='owner', no_publish=True)
    capsys.readouterr()
    assert decide('check', gate='deploy', item='solo') == 1 and 'Ask the person ONCE' in capsys.readouterr().out   # an exclusion is no plain yes: asked once
    decide('record', gate='deploy', item='solo', question='Deploy solo?', answer='hold', source='chat', by='owner', no_publish=True)
    capsys.readouterr()
    assert decide('check', gate='deploy', item='solo') == 1 and 'WORD config' not in capsys.readouterr().out
    kit_conf({'deploy': {'trigger': 'ask', 'triggers': {'svc': 'auto'}}, 'repos': [{'name': 'svc', 'deploys': [{'target': 'svc-p', 'production': True}]}]})
    assert decide('check', gate='deploy', mrs=['g/svc!7']) == 1   # a repo key never covers production (supervise auto_word: same rule)


def test_deploy_holds_register_a_wait_and_a_hold_word(kit_env, kit_conf, capsys):
    """deploy_holds reads the decision log twice (withdrawn ids, then answers): an owner's wait or hold on an ask target shows as a hold."""
    from bossy.lib.decide import decide
    from bossy.lib.deploy_supervise import deploy_holds
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'env-a'}, {'target': 'env-b'}]}]})
    for env, ans in (('env-a', 'wait'), ('env-b', 'hold')):
        decide('record', gate='deploy', item=env, question=f'Deploy {env}?', answer=ans, source='chat', by='owner', no_publish=True)
    capsys.readouterr()
    got = deploy_holds({'ask': ['env-a: svc!1', 'env-b: svc!2']})
    assert got['env-a']['state'] in ('waiting', 'due') and got['env-b']['state'] == 'held'


def test_deploy_word_on_a_target_stem_is_refused(kit_env, kit_conf, capsys):
    """decide record -Gate deploy -Item svc (repo / stem): refused naming svc-staging and svc-prod (production marked); an env outside
    repos[].deploys passes (env-option words)."""
    from bossy.lib.decide import decide
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'svc-staging'}, {'target': 'svc-prod', 'production': True}]}]})
    rec = lambda item: decide('record', gate='deploy', item=item, question='Deploy?', answer='yes', source='chat', by='owner', no_publish=True)
    assert rec('svc') == 1
    out = capsys.readouterr().out
    assert 'svc-staging' in out and 'svc-prod (production: its own named word)' in out
    assert rec('svc-staging') == 0 and rec('eb-env-a') == 0
    capsys.readouterr()
    assert decide('record', gate='test', item='t-1', answer='yes', source='chat', no_publish=True) == 2   # faults 2026-12-14: an unknown gate, no -Question
    out = capsys.readouterr().out
    assert out.startswith('usage: decide record') and '-Gate test (one of deploy|' in out and '-Question' in out.splitlines()[1]
    assert decide('record', gate='other', task='t-1', question='Close t-1?', answer='yes', source='chat', no_publish=True) == 0   # -Task alone names the item
    capsys.readouterr()
    assert decide('record', gate='deploy', task='t-1', question='Deploy?', answer='yes', source='chat', no_publish=True) == 2   # a deploy word names its target, never a task
    assert '-Item' in capsys.readouterr().out.splitlines()[1]


def test_env_option_change_records_against_its_word(kit_env, kit_conf, capsys):
    """deploy record -Env <env outside repos[].deploys> -Decision <its word> -Note: recorded and the word spent; another word or no note: refused."""
    from bossy.lib.decide import decide
    from bossy.lib.deploys import deploy
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'svc-staging'}]}]})
    decide('record', gate='deploy', item='eb-env-a', question='Change AI_ENGINE=genie on eb-env-a now?', answer='yes', source='chat', by='owner', no_publish=True)
    did = re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    assert deploy('record', env=['eb-env-a'], decision=did) == 1 and '-Note' in capsys.readouterr().out
    assert deploy('record', env=['eb-env-b'], decision=did, note='X=1') == 1
    assert deploy('record', env=['eb-env-a'], decision=did, note='AI_ENGINE=genie') == 0
    assert decide('check', id_=did, gate='deploy', item='eb-env-a', use=True, agent='opsy-9') == 1 and 'already used' in capsys.readouterr().out
    assert deploy('record', env=['eb-env-a'], decision=did, note='Y=2') == 1 and 'a new word' in capsys.readouterr().out
    decide('record', gate='deploy', item='eb-env-a', question='Set Z=3 on eb-env-a?', answer='no', source='chat', by='owner', no_publish=True)
    no = re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    assert deploy('record', env=['eb-env-a'], decision=no, note='Z=3') == 1 and 'no go' in capsys.readouterr().out
    assert decide('record', gate='deploy', item='eb-env-a', question='Deploy eb-env-a?', answer='yes, deploy', source='coordinator', no_publish=True) == 1   # a person's gate
    assert decide('record', gate='other', item='eb-env-a', question='Which order?', answer='a first', source='coordinator', agent='devy-x', no_publish=True) == 1   # an agent as the coordinator
    assert 'REFUSED' in capsys.readouterr().out
    decide('record', gate='other', item='eb-env-a', question='Which order?', answer='a first', source='coordinator', no_publish=True)
    own = re.search(r'RECORDED (\S+) .* by coordinator via coordinator', capsys.readouterr().out).group(1)   # the coordinator's own choice
    assert decide('check', id_=own, gate='other', item='eb-env-a') == 1 and 'no person' in capsys.readouterr().out


@pytest.mark.smoke
@pytest.mark.real
def test_failed_deploy_run_leaves_the_word_unused(run, kit):
    """deploy run of a target that fails before deploying (an awsStack row with no template) does not spend the word."""
    set_json(osp.join(kit, 'skills', 'crafty', 'kit.local.json'), {'repos': [{'name': 'svc', 'deploys': [{'target': 'env-b', 'awsStack': 'stack-b'}]}]})
    call = lambda *a: run('bossy', 'decide', *a, env=ENV)
    rec = call('record', '-Gate', 'deploy', '-Item', 'env-b', '-Question', 'Deploy env-b now?', '-Answer', 'yes', '-Source', 'chat', '-By', 'owner', '-NoPublish')
    did = re.search(r'RECORDED (\S+) ', _text(rec)).group(1)
    dr = run('bossy', 'deploy', 'run', '-To', 'env-b', '-Decision', did, '-Agent', 'opsy-1', env=ENV)
    assert 'FAILED svc -> env-b' in _text(dr), _text(dr)
    run('bossy', 'deploy', 'record', '-Env', 'env-b', env=ENV)   # a used word's session would end here
    later = call('check', '-Id', did, '-Gate', 'deploy', '-Item', 'env-b', '-Use', '-Agent', 'opsy-9')
    assert later.returncode == 0, _text(later)


@pytest.mark.smoke
@pytest.mark.real
def test_unconfigured_rule_is_refused(run, kit):
    call = lambda *a: run('bossy', 'decide', *a, env=ENV)
    rid = re.search(r'APPROVED (\S+):', _text(call('rules', '-Text', 'another rule: waive the local screen proof'))).group(1)
    r = call('record', '-Rule', rid, '-Item', 'area-a', '-NoPublish')
    assert r.returncode == 1 and 'RECORDED' not in _text(r)
