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


@pytest.fixture(autouse=True)
def _files_are_words(monkeypatch):
    """These tests write their records as files; that such a file is no word is test_decide_ask.py test_a_record_no_verb_wrote_is_no_word."""
    from _kit import decisions
    monkeypatch.setattr(decisions, 'unlogged', lambda d, kit=None: False)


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
    call('rules', '-Revoke', rid)
    no = call('check', '-Id', did, '-Gate', GATES, '-Item', 'area-a')
    assert no.returncode == 1 and f'took back standing rule {rid}' in _text(no), _text(no)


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
    from _kit import paths
    from _kit.log import append_line
    append_line(osp.join(kit, paths.MAP['stateDir'], 'decisions.jsonl'), json.dumps({**rec, 'event': 'answered'}).encode() + b'\n')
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
        decide('record', gate='deploy', item=item, question=f'Deploy {item}?', answer='yes', source='chat', by='owner', no_publish=True)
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
    rec = lambda ans: decide('record', gate='deploy', item='env-a', question='Deploy env-a?', answer=ans, source='chat', by='owner', no_publish=True)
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
    ask = {'deploy': 'Deploy', 'rollback': 'Roll back'}.get(gate, 'Merge')
    assert (decide.word_kind({'gate': gate, 'answer': ans, 'item': item, 'question': f'{ask} it now?'}) == 'yes') is go
    from crafty.lib import process_gates as pg
    for u in ('https://h/g/svc/-/MERGE_REQUESTS/5', 'https://h/o/p/_git/svc/pullrequest/5'):
        kind = lambda a: decide.word_kind({'gate': 'deploy', 'answer': a, 'item': 'rm-staging', 'question': 'Deploy it now?'})   # noqa: E731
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
    kit_conf({'deploy': {'trigger': 'ask', 'triggers': {'svc-test': 'auto', 'web-test': 'auto'}}, 'repos': [
        {'name': 'svc', 'deploys': [{'target': 'svc-test', 'branch': 't'}, {'target': 'svc-prod', 'branch': 'p', 'production': True}]}, {'name': 'web', 'deploys': [{'target': 'web-test', 'branch': 'a'}]}]})
    dd, now = paths.kit_path('decisions', create=True), datetime.datetime.now(datetime.timezone.utc)

    def put(i, item, answer, h=1, **k):
        at = (now - datetime.timedelta(hours=h)).strftime('%Y-%m-%dT%H:%M:%S.000Z')
        r = {'id': i, 'kind': 'decision', 'status': 'answered', 'gate': 'deploy', 'item': item, 'question': {'deploy': 'Deploy', 'rollback': 'Roll back'}.get(k.get('gate', 'deploy'), 'Merge') + f' {item}?', 'answer': answer, 'by': 'owner', 'source': 'chat', 'at': at, 'answeredAt': at, 'mrs': [], **k}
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
    assert [w.no(''), w.no('', 'svc!5'), w.no('', 'svc!6'), w.no('', env='web-test')] == [True, True, False, False]   # no -Mrs: it cannot be checked
    for i, item, ans, k, lifted in (('dec-b', 'svc-test', 'yes', {'by': 'opsy-1'}, False), ('dec-c', 'svc-test', 'bad idea', {}, False), ('dec-d', 'svc-test', 'yes, svc!6', {}, False),
                                    ('dec-e', 'svc-test', 'yes, svc!5', {}, True), ('dec-f', 'svc!5', 'yes', {}, True)):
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
    w.put('dec-l', 'svc!5', 'yes', 1)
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
    w.put('dec-n', 'svc-prod', 'yes', 3, question='Deploy svc-prod at 18:00 with svc!5?', mrs=['svc!5'])   # asked again for its time: it leaves no MR out
    w.put('dec-y', 'svc-prod', 'yes', 2, question='Deploy svc-prod now?')
    assert left('dec-y', 'svc-prod') == []
    w.put('dec-n', 'svc-prod', 'yes', 3, question='Deploy svc-prod without svc!5?', mrs=['svc!5'])
    assert left('dec-y', 'svc-prod') == ['svc!5']
    w.drop()
    w.put('dec-y', 'svc-prod', 'yes', 1)
    for a, out in (('Yes, lift it and deploy all (Recommended)', False), ('yes, lift the hold and deploy everything', False), ('yes, lift it and deploy all but svc!5', True), ('yes, lift it, not svc!5', True), ('yes, lift it and deploy the small ones', True),
                   ('yes, keep the hold', True), ('no, do not lift it', True), ('yes, lift the hold on svc!6 only', True), ('yes, lift it and deploy this MR', True), ('yes, lift the hold and deploy both', True), ('yes, end it', True)):   # one yes needed four records on 2026-12-31: a yes with no exception leaves nothing out
        w.put('dec-n', 'svc-prod', a, 2, question='Deploy svc-prod now, all of main: the 2 named changes and 1 more?', mrs=['svc!5', 'svc!6'])
        assert ('svc!5' in left('dec-y', 'svc-prod')) is out, a
    w.put('dec-n', 'svc-prod', 'yes, lift it and deploy all', 2, question='Hold svc!5 on svc-prod?', mrs=['svc!5'])
    assert left('dec-y', 'svc-prod') == ['svc!5']
    w.drop()
    w.put('dec-n', 'T-1', 'no', mrs=['svc!5'])   # recorded on the task
    assert w.no('', 'svc!5')
    w.drop()
    from bossy.lib.deploy_supervise import named_list
    ask, pick = 'svc-prod deploy at 19:12 IST: web and/or svc?', 'owner 2026-12-10: Web + svc, all named: web!7196; svc!5, !6'   # what goes, read as left out
    w.put('dec-y', 'svc-prod', 'yes', 2)
    w.put('dec-n', 'svc-prod', pick, 3, question=ask)
    assert left('dec-y', 'svc-prod') == left('dec-y', 'web-test') == [] and w.check('dec-n') != 0 and not named_list({'answer': pick + ' ' * 4000, 'question': ask})   # still no go; too long to look at
    for q, a in ((ask, pick + ' but not svc!8'), (ask, pick + '; svc!8 later'), (ask, 'Web, not all named: svc!5'), (ask, 'svc!5'), (ask, pick + ', no/!7'), (ask, pick + ', not-svc!7'), (ask, pick + ', -svc!7'), ('svc-prod deploy without: web?', pick), ('Hold svc-prod: web?', pick)):
        w.put('dec-n', 'svc-prod', a, 3, question=q)
        assert 'svc!5' in left('dec-y', 'svc-prod'), (q, a)
    for s in (', ', '; ', ' '):   # MRs the answer does not list stay out: its !6 is svc's
        w.put('dec-n', 'svc-prod,web-test', f'Web + svc, all named: svc!5{s}!6', 3, question=ask, mrs=['svc!5', 'svc!8', 'web!6'])
        assert [left('dec-y', e) for e in ('svc-prod', 'web-test')] == [['svc!8'], ['web!6']], s
    w.put('dec-n', 'svc-prod', pick, 3, question=ask)
    w.put('dec-o', 'svc!5', 'no', 4)
    w.put('dec-p', 'svc!6', 'no', 1)
    assert left('dec-y', 'svc-prod') == ['svc!5', 'svc!6']   # a no before or after the list stays
    w.drop('dec-o', 'dec-p')
    for a, out in (('no: web!1; svc!5, !6 and !7', ['!6', '!7', 'svc!5']), ('yes but not !2', ['!2']), ('no: svc!5, !6, both web; web!1', ['!6', 'svc!5']), ('no to web!1, !2, and !3 of svc; svc!9', ['!2', '!3', 'svc!9'])):   # a no: a bare number may be any repo's
        w.put('dec-n', 'svc-prod', a, 1)
        assert sorted(left('dec-y', 'svc-prod')) == out, a


def test_a_bare_yes_to_a_hold_question_is_asked_again(kit_env, kit_conf):
    """'Hold X until the tests pass?' yes = the hold; the answer's own verb, or a question with no hold word, is a go; deploy.answerWords too."""
    from bossy.lib import decide
    kind = lambda gate, q, a: decide.word_kind({'gate': gate, 'answer': a, 'item': 'svc-test', 'question': q})   # noqa: E731
    for own in ({}, {'deploy': {'answerWords': {'yes': ['yes', 'go']}}}):
        kit_conf(own)
        for gate, q in (('deploy', 'Hold svc-test until the tests pass?'), ('deploy', 'Tests are red. Should we wait with svc-test?'), ('merge', 'Hold web!7?'), ('rollback', 'Skip the rollback of svc-test?'),
                        ("deploy", "Don't deploy svc-test today?"), ('deploy', 'Freeze svc-test until Monday?'), ('deploy', 'Should svc-test be held?'), ('deploy', 'Deploy svc-test later?'), ('deploy', 'Is svc-test fine as it is?'),
                        ('deploy', 'Call off the svc-test deploy?'), ('deploy', 'Push the svc-test deploy to Monday?'), ('deploy', 'Deploy svc-test once svc!9 is merged?'), ('deploy', 'Has svc-test been deployed?'), ('deploy', 'Merge svc!5 now?'),
                        ('merge', 'Revert web!7?'), ('merge', 'Is web!7 merged?'), ('rollback', 'Deploy svc-test now?'), ('deploy', '"Hold svc-test until Monday?"'),
                        *(('deploy', x) for x in ('Deploy svc-test at 18:00?', 'Deploy svc-test in two hours?', 'Deploy svc-test before the demo?', 'At six: deploy svc-test?', 'Deploy svc-test on 2 January?', 'Deploy svc-test? The window opens at 18:00.', 'Release notes for svc-test fine?',
                                                  'Release the svc-test lock?', 'Release of svc-test ok?', 'Did the tests pass? Deploy svc-test.', 'Deploy web-test now?',
                                                  'Deploy svc-test, at 18?', 'Deploy svc-test this week?', 'Deploy svc-test, provided the tests pass?', 'Deploy all but svc!5?', 'Release the lease on svc-test?', 'Deploy svc-test, failed?')),   # a time, an event, a noun, another question or target
                        ('merge', 'Merge conflict in web!7: rebase it?'), ('merge', 'Merge web!7 at 18:00?'), ('rollback', 'Rollback plan for svc-test ok?'), ('rollback', 'Roll the date of svc-test back?')):
            assert [kind(gate, q, a) for a in ('yes', 'ok, go')] == ['unclear'] * 2, q
        assert [kind('deploy', 'Hold svc-test?', 'yes, deploy it'), kind('rollback', 'Skip it?', 'roll it back'), kind('deploy', 'Deploy svc-test?', 'yes'), kind('deploy', 'Deploy svc-test now? (you said: "no reason to hold, go")', 'yes')] == ['yes'] * 4


def test_a_bare_yes_to_the_question_the_kit_asks_is_a_go(kit_env, kit_conf, capsys):
    """Each question the kit itself words, and an env option change (its item is no deploy target), on both of its routes."""
    from bossy.lib import decide
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'svc-test'}]}, {'name': 'web'}]})
    go = lambda gate, item, q, a='yes': decide.word_kind({'gate': gate, 'answer': a, 'item': item, 'question': q}) == 'yes'   # noqa: E731
    for gate, item in (('deploy', 'svc-test'), ('merge', 'web!7'), ('merge', 'fix/stop-button'), ('rollback', 'svc-test'), ('deploy', 'eb-env-a')):
        rec = {'id': 'dec-u', 'gate': gate, 'item': item, 'answer': 'I said "wait", then go'}
        ask = decide.confirm_text(rec).split('names it all ("')[1].split('", with its MRs')[0]
        assert go(gate, item, f'{ask} (you said "I said \'wait\', then go")'), ask
        assert '-Source askuser|chat -Answer yes' in decide.confirm_text(rec) and not decide._yes_gap(ask, gate, item), ask
    assert not decide._yes_gap('Which merge strategy for the docs?', '', 'T-1') and 'rollback go' in decide._yes_gap('Can we roll back svc-test after lunch?', '', 'svc-test')
    assert not decide._yes_gap('Deploy svc-test now? Rollback: redeploy the previous tag.', '', 'svc-test')
    assert not [q for q in ('The merge broke CI. Roll back svc-test now?', 'The merge is in. Deploy svc-test now?', 'The deploy is done. Merge svc-test now?', 'The merge is in. Can we deploy svc-test after lunch?') if decide._yes_gap(q, '', 'svc-test')]
    capsys.readouterr()
    assert decide.decide('ask', agent='devy-1', item='web!7', gate='merge', context='today: it waits', question='May the changes merge to main?',
                         options=['A: yes, merge — they go in', 'B: no — they wait'], recommend='A') == 0
    assert 'ask instead: "Merge web!7 now?"' in capsys.readouterr().out
    assert go('deploy', 'svc-test', 'Deploy the waiting batch to svc-test?') and go('deploy', 'svc-test', 'OK to merge and deploy svc-test?')
    for q in ('Deploy MR svc!5 to svc-test?', 'Deploy `svc-test` now?', 'Deploy main to svc-test?', 'Deploy svc-test\nMRs: svc!5, svc!6\nOK?', 'Deploy svc-test? It takes 5 minutes.', 'Release svc!5 (driver save fix) to svc-test?', 'Deploy the save fix to svc-test?', 'Deploy svc-test (3 MRs in the batch)?', 'Full deploy of svc-test?', 'Tests are green. Deploy svc-test?', 'Deploy svc-test now? You said: "at 18:00"'):
        assert go('deploy', 'svc-test', q), q
    assert go('merge', 'web!7', 'Merge web!7 into main?') and go('rollback', 'svc-test', 'Roll svc-test back to the previous version?') and go('deploy', 'svc-test', 'Deploy svc-test at 18:00?', 'yes, deploy')
    assert go('deploy', 'deploy-svc-test', 'Deploy svc-test now?') and not [x for x in ('deploy-svc-test', 'Deploy-svc-test') if go('deploy', x, 'Restart it?')] and not go('deploy', 'https://x.test/g/svc/-/merge_requests/5', 'Restart it?')   # no option items
    from bossy.lib.deploy_supervise import _own_names, asks_now, is_go, option_item
    assert asks_now('', 'deploy', 'svc-test') and asks_now('Deploy svc-test and web?', 'deploy', 'svc-test,web') and not asks_now('Deploy svc-test and web-test?', 'deploy', 'svc-test')   # no question; each item it covers; one it does not
    assert _own_names(['svc-test']) == {'svc', 'test'} and _own_names(['svc-test', 'web']) == set() and _own_names(['fix-stop']) == set()
    assert is_go('deploy svc', item='svc-test') and not is_go('deploy svc', item='svc-test,web') and option_item('eb-env-a') and not option_item('deploy-svc-test,eb-env-a')
    assert go('merge', 'web!7', 'Merge MR web!7?') and not go('merge', 'web!7', 'Merge web!8?') and not go('merge', 'web!7', 'Merge web!7 and svc!5?') and go('rollback', 'svc-test', 'Rollback of svc-test?')
    assert go('deploy', 'eb-env-a', 'Disable logging on eb-env-a?') and not go('deploy', 'eb-env-a', 'Turn FEATURE_X on for eb-env-b?')
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'svc-test'}, {'target': 'svc-prod'}]}, {'name': 'web', 'deploys': [{'target': 'web-test'}]}]})
    for item, q in (('svc-prod', 'Deploy svc to test?'), ('svc-prod', 'Deploy it to web?'), ('svc-test,svc-prod', 'Deploy svc-test?'), ('svc', 'Deploy svc-test?')):   # another env, a part of the item
        assert not go('deploy', item, q), (item, q)
    assert go('deploy', 'svc-prod', 'Deploy svc to production?') and go('deploy', 'svc-test,svc-prod', 'Deploy svc-test and svc-prod?')
    assert go('deploy', 'eb-env-a', 'Turn FEATURE_X on for eb-env-a?') and not go('deploy', 'svc-test', 'Turn FEATURE_X on for svc-test?')
    assert not go('deploy', 'eb-env-a', 'Is FEATURE_X on in eb-env-a already?') and not go('deploy', 'eb-env-a', 'Avoid the X change on eb-env-a?')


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
    held = lambda: (deploy_holds({'ready': ['svc-test (1 MR(s))'], 'mrsOf': {'svc-test': ['svc!1']}, 'held': None}).get('svc-test') or {}).get('state')   # noqa: E731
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
    log.write_log('decisions-log', 'answered', w.put('dec-now', 'svc-test', 'no', 24 * 15, question='Deploy now?'))
    w.drop()
    assert w.check(item='svc-test') == 1
    w.put('dec-now', 'web-test', 'yes', question='Deploy now?')   # another target
    assert w.check(item='svc-test') == 1
    for k in ({'status': 'pending'}, {'by': 'opsy-1'}):   # asked again and still open, or an agent's yes
        w.put('dec-now', 'svc-test', 'yes', question='Deploy now?', **k)
        assert w.check(item='svc-test') == 1, k
    yes = w.put('dec-now', 'svc-test', 'yes', question='Deploy now?')   # the file alone, by hand: the log still says No
    assert w.check(item='svc-test') == 1
    log.write_log('decisions-log', 'answered', yes)   # its answer corrected by the verb
    assert w.check(item='svc-test') == 0


def test_a_newer_no_beats_a_merge_word(words):
    w = words
    m = lambda i, item, ans, h, **k: w.put(i, item, ans, h, gate='merge', question=f'Merge {item}?', **k)   # noqa: E731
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
        w.put('dec-y', item, 'yes', 3, gate=gate)
        w.put('dec-u', item, 'Web + all java', gate=gate)
        capsys.readouterr()
        assert w.check('dec-u', gate, item) == 1 and 'Ask the person ONCE' in capsys.readouterr().out, gate
        assert w.check('dec-y', gate, item) == 1 and 'dec-u answered' in capsys.readouterr().out, gate   # an older yes is no way round it
        w.put('dec-c', item, 'yes', 0, gate=gate)
        assert w.check('dec-c', gate, item) == 0, gate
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
        set_json(osp.join(ddir, f'{i}.json'), {'id': i, 'kind': 'decision', 'status': 'answered', 'gate': 'deploy', 'item': item, 'question': f'Deploy {item}?', 'answer': answer,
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
        r = {'id': i, 'status': 'answered', 'gate': 'deploy', 'item': item, 'question': f'Deploy {item}?', 'answer': answer, 'by': 'owner', 'answeredAt': ago(h), **k}
        set_json(osp.join(ddir, f'{i}.json'), r)
        return r
    put('dec-y', 'svc-prod', 'yes', 3)
    no = lambda word, *m: dm.pin_refusal(word, list(m), envs=['svc-prod'])[1]
    for item, ans in (('svc!5', 'no'), ('svc-prod', 'yes but not svc!5')):
        put('dec-n', item, ans, 1)
        assert 'dec-n' in no('dec-y', 'svc!5') and 'dec-n' in no('dec-y') and 'dec-n' in no('', 'svc!5') and not no('dec-y', 'svc!6'), (item, ans)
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
        decide('record', gate='deploy', item=env, question=f'Deploy {env}?', answer='yes, only svc!1', source='chat', by='owner', no_publish=True)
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


def test_a_deploy_list_asks_the_host_about_its_mrs_side_by_side(kit_env, kit_conf, monkeypatch):
    """One by one, 8 MRs took 18 of a beat's 24 s: each ask here waits until the other one runs too."""
    import threading
    from crafty.lib import process_gates
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'env-a', 'branch': 'b'}]}]})
    both = threading.Barrier(2, timeout=5)

    def ask(op, a=None, **k):
        both.wait()
        return {'merge_commit_sha': f"c{a['n']}", 'merged_at': '2026-01-02T10:00:00Z'}
    monkeypatch.setattr(process_gates.host, 'invoke', ask)
    d = {'list': {'id': 'list-1a', 'rows': {'svc>env-a>b': {'heads': ['c1'], 'new': [['c1', 't', '']], 'mrs': ['svc!9']}}}}
    assert process_gates.deploy_listed(d, ['svc!1', 'svc!2']) == ['svc!1']
    assert process_gates.format_word_pin(d, ['svc!1', 'svc!2']).endswith('list-1a: svc!2: a new deploy list and yes')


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
    decide('record', gate='deploy', item='env-a', question='Deploy env-a?', answer='yes, deploy now', source='chat', by='owner', no_publish=True)
    capsys.readouterr()
    assert deploy_holds({'ask': ['env-a: svc!1']})['env-a']['state'] == 'go'   # a yes after a wait ends it


def test_a_yes_to_a_deploy_list_covers_only_its_mrs(kit_env, kit_conf, monkeypatch, capsys):
    """An MR merged after a yes to a deploy list belongs to the next ask; a row whose commits name no MR proves nothing."""
    from bossy.lib.decide import decide
    from bossy.lib.deploy_supervise import deploy_holds
    from bossy.lib import track, util
    from crafty.lib import process_gates
    from pokey.lib import deployed
    from _kit import jsonio, paths
    kit_conf({'repos': [{'name': n, 'deploys': [{'target': 'env-a', 'branch': 'b'}]} for n in ('svc', 'web', 'py', 'lib')]})
    monkeypatch.setattr(deployed, 'local_ancestor', lambda co, s, at: (s, at) == ('c5', 'c0'))
    rows = {'svc>env-a>b': {'heads': ['c1', 'c0'], 'new': [['c1', 't', ''], ['c7', 'an older MR, no ref', '']], 'mrs': ['svc!1']},
            'web>env-a>b': {'heads': ['?'], 'new': [], 'mrs': []}, 'lib>env-a>b': {'heads': ['c9'], 'new': [], 'mrs': []}}   # lib: no commit to ship was listed
    mrs = {'7': ('c7', '2026-01-02T10:00:00Z'), '5': ('c5', '2026-01-02T10:00:00Z'), '2': ('c2', '2099-01-02T10:00:00Z')}
    monkeypatch.setattr(process_gates.host, 'invoke', lambda op, a=None, **k: {'merge_commit_sha': mrs[a['n']][0], 'merged_at': mrs[a['n']][1]} if op == 'mr.get' and a['n'] in mrs else None)
    jsonio.write_atomic(osp.join(paths.kit_path('deploys', create=True), 'list-ab12.json'), json.dumps({'id': 'list-ab12', 'env': 'env-a', 'rows': rows}))
    assert decide('record', gate='deploy', item='env-a', answer='yes', source='chat', by='owner', list_='list-ab12', no_publish=True) == 0
    go = lambda *m: deploy_holds({'ask': [f"env-a: {len(m)} MR(s) ({', '.join(m)})"], 'mrsOf': {'env-a': list(m)}}).get('env-a') or {}
    assert go('svc!2') == {} == go('py!1')   # merged later, or a repo the list does not hold: asked again
    assert [go('svc!1', 'svc!2')[k] for k in ('state', 'cov', 'out')] == ['go', ['svc!1'], ['svc!2']]
    assert go('svc!1')['out'] == go('web!5')['out'] == go('svc!7')['out'] == go('lib!7')['out'] == [] and go('lib!2') == {}   # lib!2: merged after the yes
    assert go('svc!5').get('out') == []   # on the deploy branch when the list was made, its deploy failed: it goes out with this one
    assert go('svc!9') == {} and go('lib!9').get('out') == []   # the host did not answer: only a row that names its MRs proves one is missing
    capsys.readouterr()
    assert [decide('check', gate='deploy', item='env-a', mrs=[m]) for m in ('svc!1', 'svc!2')] == [0, 0]
    said = capsys.readouterr().out.splitlines()
    assert 'NOT ON ITS LIST' not in said[0] and 'NOT ON ITS LIST list-ab12: svc!2' in said[-1]
    w = lambda **k: process_gates.format_word_pin({'list': {'id': 'list-ab12', 'rows': rows}, **k}, ['svc!2'])
    assert w(mode='full', answer='yes, full') == ' | NOT ON ITS LIST list-ab12: svc!2: a new deploy list and yes | mode: full'
    assert w(answer='yes, not svc!3').endswith('not svc!3 only') and 'NOT ON ITS LIST' in w(answer='yes, not svc!3')
    assert process_gates.deploy_list_covers({'list': 'list-1a'}, 'svc!2')   # an old record: the list's name only
    decide('record', gate='deploy', item='env-a', question='Deploy env-a?', answer='yes', source='chat', by='owner', no_publish=True)   # given to no list
    monkeypatch.setattr(track, 'known_merged', lambda m: {'svc!1': util.parse_at('2026-01-02T10:00:00Z'), 'svc!2': util.parse_at('2099-01-02T10:00:00Z')}.get(m))
    assert go('svc!2') == {} and (go('svc!1', 'svc!2', 'svc!3')['cov'], go('svc!1')['out']) == (['svc!1', 'svc!3'], [])   # merged when: not known, as before
    decide('record', gate='deploy', item='env-a', question='Deploy env-a?', answer='yes', mrs=['svc!1'], source='chat', by='owner', no_publish=True)
    assert [go('svc!1', 'svc!3')[k] for k in ('cov', 'out')] == [['svc!1'], ['svc!3']]   # a yes pinned to one MR


def test_env_option_change_records_against_its_word(kit_env, kit_conf, capsys):
    """deploy record -Env <env outside repos[].deploys> -Decision <its word> -Note: recorded and the word spent; another word or no note: refused."""
    from bossy.lib.decide import decide
    from bossy.lib.deploys import deploy
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'svc-staging'}]}]})
    decide('record', gate='deploy', item='eb-env-a', question='Set AI_ENGINE=genie on eb-env-a?', answer='yes', source='chat', by='owner', no_publish=True)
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
    shown = _text(run('bossy', 'deploy', 'list', '-Env', 'env-b', env=ENV))
    assert 'list not checked: the repo has no checkout here' in shown
    rec = call('record', '-Gate', 'deploy', '-Item', 'env-b', '-Answer', 'yes', '-List', re.search(r'(?m)^list-\w+', shown)[0], '-Source', 'chat', '-By', 'owner', '-NoPublish')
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


@pytest.mark.parametrize('word', ['wait until 15:00', 'wait until tomorrow 09:00', 'wait until Monday'])
def test_a_timed_wait_ends(words, word):
    import datetime
    from bossy.lib import util
    from bossy.lib.deploy_supervise import deploy_holds
    words.decide('record', gate='deploy', item='svc-test', question='Deploy svc-test?', answer=word, source='chat', by='owner', no_publish=True)
    at = lambda days: (deploy_holds({'ready': ['svc-test (1 MR(s))']}, now=util.now() + datetime.timedelta(days=days)).get('svc-test') or {}).get('state')
    assert (at(0), at(8)) == ('waiting', 'due')


@pytest.mark.parametrize('word,state', [('wait until tomorrow. Owner chat {d} {n} IST', 'waiting'), ('wait until Monday (owner chat {d} {n})', 'waiting'),
                                        ('wait until the boss is back (owner chat {d} {n})', 'unclear'), ('wait until {d}', 'unclear'), ('wait until 3:30pm', 'waiting'),
                                        ('wait (owner chat {d} {n}) until Monday', 'waiting'), ('wait (owner chat {d} {n}), until {t}', 'waiting'),
                                        ('Owner chat {d} {n} - wait until tomorrow', 'waiting'), ('wait, owner said {f} 09:00', 'waiting'), ('wait, owner said {l}', 'waiting'), ('wait, owner said {p}', 'waiting'),
                                        ('wait until Monday. Owner chat {d} at {n}', 'waiting'), ('wait until Monday. Owner chat {d}, {n}', 'waiting'),
                                        ('wait until Monday (owner chat {l})', 'waiting'), ('wait, owner said {i}', 'waiting'),
                                        ('wait until 15:00, owner said {f}', 'waiting')])
def test_a_wait_the_kit_cannot_time_asks(words, word, state):
    """The date of a source note is no day of the wait; an 'until' nobody can time is one confirmation, never a silent hold or an early end."""
    import datetime
    from bossy.lib import util
    from bossy.lib.deploy_supervise import deploy_holds, wait_clock
    now = util.now()
    la = now.astimezone()
    end = la.replace(hour=23, minute=58, second=59)   # a minute is left for a later time today
    later = min(la + datetime.timedelta(hours=3), end + datetime.timedelta(seconds=1))
    words.decide('record', gate='deploy', item='svc-test', question='Deploy svc-test?', answer=word.format(d=la.date(), n=f'{la:%H:%M}', l=f'{later:%Y-%m-%d %H:%M}', i=f'{later:%Y-%m-%dT%H:%M}', p=f'{later:%Y-%m-%d %I:%M %p}', f=la.date() + datetime.timedelta(days=4), t=f'{la + datetime.timedelta(hours=3):%H:%M}'), source='chat', by='owner', no_publish=True)
    hold = lambda now: deploy_holds({'ready': ['svc-test (1 MR(s))']}, now=now).get('svc-test') or {}
    at = lambda now: hold(now).get('state')
    assert at(now if '3:30pm' in word else max(now, min(now + datetime.timedelta(minutes=25), end))) == state   # past deploy.waitRetryMinutes: not the fallback; never past midnight
    if '15:00, owner' in word:   # a clock alone keeps the note's later day
        assert f"{hold(now)['retry'].astimezone():%Y-%m-%d %H:%M}" == f'{la.date() + datetime.timedelta(days=4)} 15:00'
    if 'Monday' in word:
        assert hold(now)['retry'].astimezone().strftime('%a %H:%M') == 'Mon 00:00'   # the time of the note is not Monday's
    if '3:30pm' in word:
        rt = la.replace(hour=15, minute=30, second=0, microsecond=0)
        rt += datetime.timedelta(days=int(rt <= la))
        assert (at(rt - datetime.timedelta(seconds=1)), at(rt)) == ('waiting', 'due')
    assert [wait_clock(x) for x in ('3 pm', '12:05 a.m.', '09:00', '20 min', '9.05 pm', '9.10pm', '21:05 pm', '15:10 pm', '00:10 am', '3-4pm')] == [
        (15, 0), (0, 5), (9, 0), None, (21, 5), (21, 10), (21, 5), (15, 10), (0, 10), (16, 0)]
