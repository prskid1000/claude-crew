"""decide record -Rule (bossy/lib/decide.py): the standing rule named in steps.dev.localWaiverRule (unset: an approved auto rule that
waives the local proof) is the owner's word of a proof gate,
so /buildy can waive a devy's missing local proof. Usage: python -X utf8 kitlib/tests/kit_tests.py --area decide-rule-word. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime
import json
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


def test_workflow_config_names_the_rule(kit_env, kit_conf, monkeypatch):
    from bossy.lib import decide, decide_rules, launch, outcomes
    kit_conf({'steps': {'buildy': {'localWaiverRule': 'rule-x'}}})
    assert launch.workflow_config({}, 'buildy.js').get('localWaiverRule') == 'rule-x' and 'localWaiverRule' not in launch.workflow_config({}, 'testy.js')
    assert [launch.workflow_config({}, 'testy.js')[k] for k in ('prepareWaitSec', 'prepareRuns')] == [600, 10]   # qa.prepare* defaults
    # key unset: approved auto rules that waive the local proof
    rules = [{'id': 'rule-env', 'status': 'approved', 'auto': True, 'question': 'Local env / screen tests today?', 'answer': 'waive local tests, merge on unit tests + review'},
             {'id': 'rule-guide', 'status': 'approved', 'auto': False, 'question': 'waive local loop', 'answer': 'yes'},
             {'id': 'rule-deploy', 'status': 'approved', 'auto': True, 'question': 'Waive the local check and deploy to prod?', 'answer': 'yes'},
             {'id': 'rule-css', 'status': 'approved', 'auto': True, 'question': 'Custom CSS size?', 'answer': '1,500 characters'},
             {'id': 'rule-no', 'status': 'approved', 'auto': True, 'gate': 'proof', 'question': 'Waive the local proof for B-T2?', 'answer': 'No, run it locally'},
             {'id': 'rule-prod', 'status': 'approved', 'auto': True, 'question': 'Waive the local loop?', 'answer': 'yes, also on prod'},
             {'id': 'rule-scope', 'status': 'approved', 'auto': True, 'gate': 'scope', 'question': 'Allow a local helper file outside the area?', 'answer': 'yes, waive it'},
             {'id': 'rule-other', 'status': 'approved', 'auto': True, 'person': 'someone@x', 'question': 'Waive the local loop?', 'answer': 'yes'}]
    monkeypatch.setattr(decide_rules, 'read_standing_rules', lambda: rules)
    monkeypatch.setattr(decide_rules, 'person_id', lambda: 'owner')
    kit_conf({})
    assert outcomes.local_waiver_rules() == ['rule-env'] and launch.workflow_config({}, 'buildy.js').get('localWaiverRule') == 'rule-env'
    rec = lambda rid: decide._rule_fill({'rule': rid, 'gate': '', 'item': 'B-T1', 'question': ''})
    assert rec('rule-env') == '' and all(rec(x).startswith('REFUSED') for x in ('rule-css', 'rule-deploy', 'rule-no', 'rule-prod', 'rule-scope', 'rule-other'))
    kit_conf({'steps': {'buildy': {'localWaiverRule': 'rule-css, rule-guide'}}})   # a named list wins
    assert outcomes.local_waiver_rules() == ['rule-css', 'rule-guide'] and rec('rule-env').startswith('REFUSED') and rec('rule-guide') == ''


def test_deploy_word_serves_one_deploy_session(kit_env, kit_conf, capsys):
    """One deploy word covers its env's targets and resumes under new run ids until deploy record; after it, a separate deploy is refused."""
    from bossy.lib.decide import decide
    from bossy.lib.deploys import deploy
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'env-a', 'branch': 'stage/svc'}]}]})
    decide('record', gate='deploy', item='env-a', question='Deploy env-a?', answer='yes', source='chat', by='owner', no_publish=True)
    did = re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    use = lambda run: decide('check', id_=did, gate='deploy', item='env-a', use=bool(run), agent=run)
    assert [use('opsy-1'), use('opsy-2'), use('')] == [0, 0, 0], capsys.readouterr().out
    deploy('record', env=['env-a'])
    assert use('opsy-3') == 1 and 'already used' in capsys.readouterr().out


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
    assert decide('check', gate='proof', item='S-2') == 0 and decide('check', gate='merge', item='S-2') == 1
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
    assert check(id_=yes) == 0   # the yes itself, named: still answered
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
    ('no need', 'merge', 'Merge it before the release freeze?', 'no')])
def test_no_need_phrases_are_a_go(kit_env, ans, gate, q, neg):
    """decide._negative: 'no need / no problem / no wait' phrases are a go unless the rest of the answer holds or refuses."""
    from bossy.lib import decide
    assert decide._negative({'gate': gate, 'answer': ans, 'question': q}) == neg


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
    assert decide('check', gate='deploy', item='solo') == 0 and '; not svc!2 only' in capsys.readouterr().out   # an exclusion stays the limit
    decide('record', gate='deploy', item='solo', question='Deploy solo?', answer='hold', source='chat', by='owner', no_publish=True)
    capsys.readouterr()
    assert decide('check', gate='deploy', item='solo') == 1 and 'WORD config' not in capsys.readouterr().out
    kit_conf({'deploy': {'trigger': 'ask', 'triggers': {'svc': 'auto'}}, 'repos': [{'name': 'svc', 'deploys': [{'target': 'svc-p', 'production': True}]}]})
    assert decide('check', gate='deploy', mrs=['g/svc!7']) == 1   # a repo key never covers production (supervise auto_word: same rule)


def test_deploy_holds_register_a_wait_and_a_hold_word(kit_env, kit_conf, capsys):
    """deploy_holds reads the decision log twice (withdrawn ids, then answers): an owner's wait or hold on an ask target shows as a hold."""
    from bossy.lib.decide import decide
    from bossy.lib.deploys import deploy_holds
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
    rec = call('record', '-Gate', 'deploy', '-Item', 'env-b', '-Question', 'Deploy env-b?', '-Answer', 'yes', '-Source', 'chat', '-By', 'owner', '-NoPublish')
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
