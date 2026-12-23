"""decide_rules (bossy/lib/decide_rules.py): ask_gap names the bad option, rule_sensitive, a rule that cannot pick passes on,
the daily rules ask (one a day, 5 items shown whole), revoke and decision edits, the local waiver rules.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area decide-rules. Exit codes: pytest's (0 pass, 1 a test failed)."""
from _kit import decisions
from bossy.lib import decide_rules, outcomes


def test_one_ask_a_day_five_shown_items_revoke_and_decision_edit(kit_env, monkeypatch):
    """standing_rules -Propose: one ask a day with at most 5 items, only items shown whole get its id; revoking an applied practice rule
    retires its note; `<id> = "<words>"` on a decision rule replaces its answer and makes it guidance."""
    import json, os.path as osp
    from _kit import notes, paths
    from bossy.lib import decide_rules, outcomes
    calls = []
    monkeypatch.setattr(decide_rules, '_decide_ask', lambda a: calls.append(a) or ['DECISION d-1'])
    monkeypatch.setattr(decide_rules, 'decision_patterns', lambda: [])
    rs = [{'id': f'rule-p{c}', 'status': 'proposed', 'gate': 'practice', 'text': f'Post the {c} link in every reply', 'scope': 'user', 'roles': ['devy'],
           'n': 3, 'days': 2, 'kind': 'chat', 'askId': ''} for c in 'abcdef'] + [{'id': 'rule-dec', 'status': 'proposed', 'gate': 'proof', 'question': 'waive local?',
                                                                                  'answer': 'yes waive', 'auto': True, 'askId': ''}]
    outcomes.save_standing_rules(rs)
    outcomes.standing_rules(propose=True)
    asked = [r['id'] for r in outcomes.read_standing_rules() if r.get('askId') == 'd-1']
    assert len(calls) == 1 and 0 < len(asked) <= 5 and all(f'{i}:' in calls[0][calls[0].index('-Question') + 1] for i in asked), (asked, calls)
    d = paths.kit_path('decisions', create=True)
    open(osp.join(d, 'd-1.json'), 'w', encoding='utf-8').write(json.dumps({'id': 'd-1', 'item': 'standing-rules', 'status': 'answered', 'at': outcomes._stamp()}))
    outcomes.standing_rules(propose=True)
    assert len(calls) == 1   # one ask a day
    rs = outcomes.read_standing_rules()
    for r in rs:
        r['askId'] = 'd-2' if r['id'] in ('rule-pa', 'rule-dec') else r['askId']
    outcomes.save_standing_rules(rs)
    outcomes.set_standing_rule_answer('d-2', 'C: rule-pa, rule-dec = “no, never waive”', 'owner')
    st = {r['id']: r for r in outcomes.read_standing_rules()}
    assert st['rule-dec']['answer'] == 'no, never waive' and st['rule-dec']['auto'] is False, st['rule-dec']
    nid = st['rule-pa']['applied'].split('/')[1].split(' ')[0]
    assert f'[{nid}]' in notes.start_text(['devy'])
    outcomes.standing_rules(revoke='rule-pa')
    assert notes.get(nid) is None and f'[{nid}]' not in notes.start_text(['devy'])


def test_format_rules_ask_fits_practice_items():
    from bossy.lib import outcomes
    rs = [{'id': f'rule-x{i}', 'gate': 'practice', 'text': 'Post a one-line status per item when it changes, before the owner asks', 'scope': 'user', 'n': 9, 'days': 4}
          for i in range(5)]
    q = outcomes.format_rules_ask(rs)
    assert len(q.split()) <= 70 and 'rule-x0: "Post a one-line status per item when it changes, before the owner asks" (user, 9x/4d)' in q, q
    assert 'next ask: rule-x' in q   # an item is shown whole or waits


def test_ask_gap_names_the_bad_option(tmp_path):
    opts = decisions.choices(['A: waive', 'B: keep the local checks — merge waits for a phone run'], 'A')
    gap = outcomes.ask_gap('decision', 'today: x', 'q?', opts, 'A', '', '', str(tmp_path))
    assert '"A: waive — <its effect>"' in gap and 'B: keep' not in gap


def test_local_never_word_is_no_block():
    assert not outcomes.rule_sensitive('proof', 'Waive the screen checks; two cases fail on the local tenant as before?')
    assert outcomes.rule_sensitive('proof', 'Backfill the tenant rows?') and outcomes.rule_sensitive('merge', 'x')
    for q in ('Ship the local customer-visible label change?', 'Run the non-local tenant reset?', 'Run the local deploy?'):
        assert outcomes.rule_sensitive('proof', q), q


def test_rule_that_cannot_pick_passes_to_the_next(kit_env, monkeypatch):
    q = 'Waive the local screen checks and merge on unit proof with a person checking the screens on staging?'
    words = sorted(outcomes.topic_words(q))
    rules = [{'id': 'r-best', 'status': 'approved', 'auto': True, 'gate': 'proof', 'words': words, 'question': q, 'answer': 'Yes, waive all'},
             {'id': 'r-pick', 'status': 'approved', 'auto': True, 'gate': 'proof', 'words': words[:-1], 'question': q, 'answer': 'yes',
              'pick': '(?i)^(yes|waive|A:)'}]
    monkeypatch.setattr(decide_rules, 'read_standing_rules', lambda: [dict(r) for r in rules])
    monkeypatch.setattr(decide_rules, 'save_standing_rules', lambda r: None)
    monkeypatch.setattr(decide_rules, 'person_id', lambda: '')
    ask = {'kind': 'decision', 'gate': 'proof', 'question': q,
           'options': decisions.choices(['A: waive per standing rule — merge on unit proof', 'B: keep the local screen checks — merge waits'], 'A')}
    assert outcomes.standing_rule_answer(ask) == ('A: waive per standing rule (standing rule r-pick)', 'r-pick')
    rules.pop()
    assert outcomes.standing_rule_answer(ask) is None   # no rule picks: the owner is asked


def test_rules_reach_a_step_through_ask_not_a_rules_file(kit_env, monkeypatch):
    """The store writes no rules/ file and removes the old one; an ask on a guidance rule's topic prints it as GUIDANCE, never as the answer."""
    import os.path as osp
    from _kit import paths
    monkeypatch.setattr(decide_rules, 'person_id', lambda: 'me')
    q = 'Deploy the merged label change to the staging host tonight?'
    old = osp.join(paths.KIT_DIR, 'rules', 'standing-rules.local.md')
    __import__('os').makedirs(osp.dirname(old), exist_ok=True)
    open(old, 'w', encoding='utf-8').write('old')
    outcomes.save_standing_rules([
        {'id': 'rule-guide', 'status': 'approved', 'auto': False, 'person': 'me', 'question': q, 'answer': 'Allow it', 'words': sorted(outcomes.topic_words(q))},
        {'id': 'rule-words', 'status': 'approved', 'auto': False, 'person': 'me', 'text': 'Deploy the merged label change to the staging host tonight', 'words': []},
        {'id': 'rule-gone', 'status': 'revoked', 'auto': False, 'person': 'me', 'question': q, 'answer': 'x', 'words': sorted(outcomes.topic_words(q))},
        {'id': 'rule-other', 'status': 'approved', 'auto': False, 'person': 'you', 'question': q, 'answer': 'x', 'words': sorted(outcomes.topic_words(q))}])
    assert not osp.exists(old) and len(outcomes.read_standing_rules()) == 4
    ask = {'kind': 'decision', 'gate': '', 'question': q, 'options': decisions.choices(['A: yes', 'B: no'], 'A')}
    said = outcomes.guidance_lines(ask)
    assert outcomes.standing_rule_answer(ask) is None and [x.split()[1] for x in said] == ['rule-guide', 'rule-words'] and 'Allow it' in said[0], said
    assert outcomes.guidance_lines({**ask, 'question': 'Which colour should the hero title use?'}) == []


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
