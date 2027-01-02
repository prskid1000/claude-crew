"""decide_rules (bossy/lib/decide_rules.py): ask_gap names the bad option, rule_sensitive, a rule that cannot pick passes on,
the daily rules ask (one a day, 5 items shown whole), revoke and decision edits, the local waiver rules.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area decide-rules. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest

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


@pytest.mark.parametrize('answer, yes, no', [
    *[(a, 'abc', '') for a in ('A', 'A: approve all', 'approve all', 'all', 'yes', 'ok', 'approve', 'go ahead', 'sure', 'Yes, approve all.', 'ok please')],
    *[(a, '', 'abc') for a in ('B', 'B: approve none', 'none', 'no', 'reject all', 'do not approve all')],
    *[(a, 'bc', 'a') for a in ('approve all, not rule-a', 'approve all but not rule-a', 'all except rule-a', 'yes, but not rule-a', 'approve all not rule-a', 'A, without rule-a', 'reject rule-a, approve the rest',
                               'rule-a: no, rule-b: yes, rule-c: yes', 'leave rule-a out, the others ok')],
    *[(a, 'a', 'bc') for a in ('C: rule-a', 'rule-a', 'approve rule-a', 'only rule-a', 'rule-a: yes', 'C: rule-a = "no, never waive"', 'no, only approve rule-a', 'approve rule-a, reject the rest')],
    *[(a, 'bc', 'a') for a in ('all but rule-a', 'approve all but rule-a', 'approve all but the rule rule-a', 'approve all but not rule-a')], ('everything but rule-a and rule-b', 'c', 'ab'),
    *[(a, '', '') for a in ('yes?', 'approve all but rule-a ok', 'all but rule-a yes', 'approve all, but rule-a is fine', 'approve all?', 'is rule-a ok?', 'not sure', 'not all', 'not only rule-a', 'rule-a no rule-b yes', 'approve all, rule-a', 'approve all but only rule-a')],
    *[(a, 'ab', 'c') for a in ('C: rule-a, rule-b', 'approve rule-a and rule-b')],
    ('reject rule-a', '', 'a'), ('rule-a: no, rule-b: yes', 'b', 'a'), ('reject rule-a and rule-b', '', 'ab'),
    *[(a, '', '') for a in ('not now', 'later', '', 'rule-a, rule-b: no', 'rule-a: no, rule-b', 'approve rule-a, not rule-a', 'approve all if tests pass', 'why rule-a?', 'none except rule-a')]])
def test_each_rule_gets_the_verdict_the_answer_gives_it(answer, yes, no):
    from bossy.lib.decide_rules import rule_verdicts
    assert rule_verdicts(answer, ['rule-a', 'rule-b', 'rule-c']) == {**{f'rule-{x}': True for x in yes}, **{f'rule-{x}': False for x in no}}


def test_a_rule_with_no_clear_verdict_is_asked_again(kit_env):
    from bossy.lib import outcomes
    outcomes.save_standing_rules([{'id': i, 'status': 'proposed', 'gate': 'proof', 'question': 'q', 'answer': 'a', 'askId': 'd-1'} for i in ('rule-a', 'rule-a-2')])
    said = outcomes.set_standing_rule_answer('d-1', 'reject rule-a-2', 'owner')
    st = {r['id']: (r['status'], r['askId']) for r in outcomes.read_standing_rules()}
    assert st == {'rule-a': ('proposed', ''), 'rule-a-2': ('rejected', 'd-1')} and len(said) == 1 and 'rule-a:' in said[0]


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
    rules = [{'id': 'r-best', 'status': 'approved', 'approvedAt': '2026-01-01T00:00:00Z', 'auto': True, 'gate': 'proof', 'words': words, 'question': q, 'answer': 'Yes, waive all'},
             {'id': 'r-pick', 'status': 'approved', 'approvedAt': '2026-01-01T00:00:00Z', 'auto': True, 'gate': 'proof', 'words': words[:-1], 'question': q, 'answer': 'yes',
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
        {'id': 'rule-guide', 'status': 'approved', 'approvedAt': '2026-01-01T00:00:00Z', 'auto': False, 'person': 'me', 'question': q, 'answer': 'Allow it', 'words': sorted(outcomes.topic_words(q))},
        {'id': 'rule-words', 'status': 'approved', 'approvedAt': '2026-01-01T00:00:00Z', 'auto': False, 'person': 'me', 'text': 'Deploy the merged label change to the staging host tonight', 'words': []},
        {'id': 'rule-gone', 'status': 'revoked', 'auto': False, 'person': 'me', 'question': q, 'answer': 'x', 'words': sorted(outcomes.topic_words(q))},
        {'id': 'rule-other', 'status': 'approved', 'approvedAt': '2026-01-01T00:00:00Z', 'auto': False, 'person': 'you', 'question': q, 'answer': 'x', 'words': sorted(outcomes.topic_words(q))}])
    assert not osp.exists(old) and len(outcomes.read_standing_rules()) == 4
    ask = {'kind': 'decision', 'gate': '', 'question': q, 'options': decisions.choices(['A: yes', 'B: no'], 'A')}
    said = outcomes.guidance_lines(ask)
    assert outcomes.standing_rule_answer(ask) is None and [x.split()[1] for x in said] == ['rule-guide', 'rule-words'] and 'Allow it' in said[0], said
    assert outcomes.guidance_lines({**ask, 'question': 'Which colour should the hero title use?'}) == []
    # a rule approved from now on counts only with its approval line in the decisions log: a file written by hand has none
    hand = {'id': 'rule-hand', 'status': 'approved', 'approvedAt': '2027-02-01T00:00:00Z', 'auto': False, 'person': 'me', 'text': 'Deploy the merged label change to the staging host tonight', 'words': []}
    outcomes.save_standing_rules([hand])
    named = lambda: [x.split()[1] for x in outcomes.guidance_lines(ask)]
    assert named() == []
    for verb, want in (('approve', ['rule-hand']), ('revoke', []), ('approve', ['rule-hand'])):
        assert outcomes.standing_rules(**{verb: 'rule-hand'}) == 0
        outcomes.save_standing_rules([{**hand, 'status': 'approved'}])   # flipped back by hand: the newest line decides
        assert named() == want, verb


def test_a_rule_with_an_end_stops_there(kit_env, monkeypatch, capsys):
    text = 'Until Friday deploy the label change to the staging host'
    assert outcomes.standing_rules(text=text) == 1 and '-Until' in capsys.readouterr().out and not outcomes.read_standing_rules()
    assert outcomes.standing_rules(text=text, until='Friday') == 2
    monkeypatch.setenv('KIT_NOW', '2027-03-01T09:00:00')
    monkeypatch.setattr(decide_rules, 'RULE_LOG_FROM', '2026-01-01')
    assert outcomes.standing_rules(text=text, until='2027-13-45') == 2 and outcomes.standing_rules(text=text, until='2020-01-01') == 2
    assert outcomes.standing_rules(text='Till Friday skip the mail') == 1 and not outcomes.read_standing_rules()
    assert outcomes.standing_rules(text=text, until='2027-03-05') == 0
    ask = {'kind': 'decision', 'question': 'Deploy the label change to the staging host?'}
    monkeypatch.setenv('KIT_NOW', '2027-03-05T20:00:00')
    got = outcomes.guidance_lines(ask)
    assert len(got) == 1 and 'word of 20' in got[0], got
    capsys.readouterr()
    outcomes.standing_rules()
    assert '| until 2027-03-05' in capsys.readouterr().out
    monkeypatch.setenv('KIT_NOW', '2027-03-06T08:00:00')
    assert outcomes.guidance_lines(ask) == []
    rule = outcomes.read_standing_rules()[0]
    outcomes.save_standing_rules([{k: v for k, v in rule.items() if k != 'until'}])   # the end taken off by hand
    assert outcomes.guidance_lines(ask) == []
    capsys.readouterr()
    outcomes.standing_rules()
    assert '-Approve ' + rule['id'] in capsys.readouterr().out
    assert outcomes.standing_rules(text='Never merge until the pipeline is green') == 0
    assert outcomes.standing_rules(text='Hold the rename until decided') == 0
    assert outcomes.standing_rules(approve=rule['id'], until='2020-01-01') == 2
    outcomes.save_standing_rules([{**rule, 'until': '2027-03-05'}])
    assert outcomes.standing_rules(approve=rule['id']) == 1 and '-Until' in capsys.readouterr().out   # ended: a new last day first
    assert outcomes.standing_rules(approve=rule['id'], until='2027-04-01') == 0 and outcomes.guidance_lines(ask)


WEB, T, RUN = 'Waive the local tests for the web and the app?', 'Waive the local test of T1 and T2?', [{'key': 'A', 'label': 'Run it'}, {'key': 'B', 'label': 'Waive it'}]
Q, C, OPTS = 'Waive the local test for X?', 'Colour?', [{'key': 'A', 'label': 'No, run the local test'}, {'key': 'B', 'label': 'Yes, waive it'}]


@pytest.mark.parametrize('want, q, a, opts', [
    (True, C, 'waive local', ()), (True, Q, 'yes', ()), (True, 'Should we waive the local test?', 'yes', ()),
    (True, 'Review-only finish: waive the local proof?', 'A: yes, waive', ()), (True, 'Waive the local loop?', 'review-only', ()),
    (True, 'Local tests?', 'review-only', ()), (True, Q, 'no need to test', ()), (True, Q, 'no problem', ()), (True, 'waive local loop', 'yes', ()),
    (True, 'Local tests?', 'Yes, waive local tests', ()), (True, Q, 'dont test anything just review, right?', ()), (True, Q, 'waived', ()), (True, Q, 'yeah', ()),
    (True, Q, 'go', ()), (True, Q, 'fine', ()), (True, Q, 'A: Skip', ()), (True, Q, 'A: Waive it, merge on CI if green', ()),
    (True, 'Do you waive the local test for X?', 'yes', ()), (True, 'The lane cannot start, so waive the local test for X?', 'do it', ()),
    (True, "'Waive the local test for X?'", "'yes, waive the local test'", ()), (True, Q, 'B', OPTS), (True, Q, 'A: Yes, waive (standing rule rule-review-only)', ()),
    (True, Q, 'yes, merge', ()), (True, Q, 'A: Waive it, check on staging after deploy', ()), (True, Q, 'yes, test it on staging', ()), (True, Q, 'yes, no need', ()),
    (True, Q, "yes, don't test it", ()), (True, Q, 'A: Yes, waive - no lane free', ()), (True, Q, 'yes, a person checks after deploy', ()),
    (True, Q, 'yes, not needed', ()), (True, C, "let's waive the local test", ()), (True, C, "the lane isn't working, waive the local test", ()),
    (True, C, 'waive local tests, run them on staging', ()), (True, Q, 'do it', ()), (True, Q, 'A', [{'key': 'A', 'label': 'yes'}]), (True, T, 'waive T1 and T2', ()),
    (True, Q, 'yes, no need to wait', ()), (True, 'Website X: local env / screen tests?', 'for website ones no need to test locally, directly deploy', ()),
    (True, 'Local screen tests today?', 'A: Waive', ()), (True, C, 'skip local tests', ()),
    # a label, a key or a word that says no yes; other goals than the asked ones; a yes to another question
    (False, Q, 'A', ()), (False, Q, 'A: Test on staging', ()), (False, Q, 'A', [{'key': 'A', 'label': 'Test on staging'}]), (False, Q, 'A: merge on review + CI', ()),
    (False, Q, 'no need to wait', ()), (False, Q, 'default', ()), (False, Q, 'thanks', ()), (False, Q, 'merge it', ()), (False, Q, 'A: waive T1', ()),
    (False, T, 'waive T1', ()), (False, 'Run the local test?', 'do it', ()), (False, 'Run the local test? Waive the local test?', 'do it', ()),
    (False, Q, 'yes, continue with the local test', ()), (False, Q, 'yes, merge after the test', ()), (False, C, "don't skip local tests", ()),
    (False, C, "don't test locally yet", ()), (False, C, 'no need to test locally, the lane will do it', ()), (False, C, 'no need to test local settings page', ()),
    (False, 'Waive the local settings review?', 'yes', ()), (False, 'Waive the local delivery charge?', 'yes', ()), (False, Q, 'yes, merge after you check it', ()),
    (False, Q, 'yes, merge with screens', ()), (False, Q, 'yes, provided a person tests it', ()), (False, Q, 'waive it for web', ()), (False, Q, 'waive it partly', ()),
    (False, Q, 'waive it, check it on the lane', ()), (False, Q, 'waive it provided the lane is down', ()), (False, Q, 'waive the CI', ()), (False, Q, 'skip review', ()),
    (False, T, 'waive t1', ()), (False, T, 'for T1 no need to test locally', ()), (False, T, 'yes, merge T1', ()), (False, T, 'waive T1 and test T2', ()),
    (False, 'Waive the local test or wait for a lane?', 'yes', ()), (False, 'Merge X? Waive the local test?', 'yes, merge', ()), (False, C, 'no need to test locally, use the emulator', ()),
    (False, Q, 'A: only T1', RUN[::-1]), (False, Q, 'B: web only', RUN), (False, Q, 'B: no', RUN), (False, Q, 'yes (web only)', ()), (False, Q, 'yes (but run the phone check first)', ()),
    (False, T, 'yes (only T1)', ()), (False, T, 'for T1, waive the local test', ()), (False, T, 'T2 needs proof, waive the local test', ()), (False, Q, 'do the web part; waive the local test', ()),
    (False, WEB, 'waive it for the web', ()), (False, WEB, 'waive the app', ()), (True, WEB, 'waive it', ()), (False, Q, 'yes, CI + screens', ()), (False, Q, 'yes, a person tests it now', ()), (False, Q, 'yes, unit + screen tests', ()),
    (False, Q, 'waive it, merge on lane proof', ()), (False, Q, 'yes "but run it first"', ()), (False, Q, 'yes', ['Run it', 'Waive']), (True, Q, 'yes (standing rule rule-x)', ()),
    (True, 'Local env / screen tests today?', 'we want to stop testing part for today, just write code in one go... for all remaining ones (dec-x): waive local tests, merge on CI', ()),
    (False, Q, 'waive it test it', ()), (False, Q, 'yes, continue checking', ()), (False, Q, 'no need, do it', ()), (False, Q, 'waive it 👎', ()), (True, Q, 'yes, not needed, do it', ()),
    (False, Q, 'yes (owner: run it first)', ()), (False, Q, 'waive it (owner: web only)', ()), (False, Q, 'no need to test X on staging', ()), (False, Q, "don't run unit tests", ()),
    (False, T, 'waive T1 + test T2', ()), (False, T, 'waive "T1"', ()), (False, WEB, 'waive the "web" tests', ()), (False, Q, 'for all remaining but X: waive the local test', ()),
    (False, 'Waive the local test for X, a person checks the screens on staging?', 'waive the person check', ()), (False, Q, 'A', [{'key': 'A', 'label': 'Proceed'}, RUN[1]]),
    (False, Q, 'yes', {'A': 'Run it'}), (False, 'Waive the local test for X vs wait?', 'yes', ()), (False, Q, 'Ian: waive it', ()), (False, Q, "don't test it on staging", ()),
    (False, Q, 'A: ok', RUN), (False, Q, 'ok', RUN), (True, Q, 'B: ok', RUN), (True, Q + ' Not sure? The default is A.', 'yes', ()),
    (True, Q, 'Yes, waive and continue', ()), (True, Q, 'needed today: waive local tests, merge on unit tests + review + CI', ()),
    # a question that asks for no waiver; an answer that is a question, a negation, a quote, a condition, another choice or unknown words
    (False, 'Is the local test waived?', 'A', ()), (False, 'Was a local waiver given?', 'yes', ()), (False, 'Did the owner waive the local test?', 'yes', ()),
    (False, C, 'is the local test waived?', ()), (False, C, 'should we waive the local test?', ()), (False, Q, 'not waived', ()),
    (False, C, 'do not waive the local test', ()), (False, C, 'never waive local', ()), (False, C, 'he wrote "waive the local test"', ()),
    (False, Q, 'he wrote "waive the local test"', ()), (False, C, "he wrote 'waive the local test'", ()), (False, C, 'do not, ever, waive the local test', ()),
    (False, C, "don't waive local", ()), (False, 'Do not waive the local test?', 'yes', ()), (False, Q, 'yes?', ()),
    (False, Q, 'yes, but run the phone check first', ()), (False, Q, 'B', ()), (False, Q, 'no', ()), (False, Q, 'A: run it locally', ()), (False, Q, 'waive?', ()),
    (False, C, 'if CI is green, waive the local test', ()), (False, 'Owner: waive local tests. Which colour?', 'A', ()),
    (False, 'He asked "waive the local test?" Which colour?', 'yes', ()), (False, Q, '', ()), (False, Q, 'keep it', ()),
    (False, Q, 'yes. Do not waive the local test', ()), (False, C, 'waive the local test: no', ()), (False, Q, "don't test it on staging, run local", ()),
    (False, C, 'the local waive is not given', ()), (False, Q, 'yes, run it', ()), (False, Q, 'A. Run it', ()), (False, Q, 'yes, test it locally', ()),
    (False, Q, 'ok, wait for me', ()), (False, Q, 'sure, once CI is green', ()), (False, Q, 'ok no', ()), (False, Q, 'yes. Run the local test first.', ()),
    (False, Q, "don't run it yet", ()), (False, 'Did we waive the local test?', 'yes', ()), (False, 'Is it wrong to waive the local test?', 'yes', ()),
    (False, 'Remove the rule to waive the local test?', 'yes', ()), (False, 'Waive the staging check and keep the local test?', 'yes', ()),
    (False, 'Local test for X: run it now, waive it?', 'A', ()), (False, C, 'it is forbidden to waive the local test', ()),
    (False, C, 'Stop trying to waive the local test', ()), (False, C, 'waive the staging test and run the local test', ()), (False, Q, 'A\nB', ()),
    (False, Q, 'waive review, run local', ()), (False, C, 'waive review, run local', ()), (False, C, 'avoid: waive local', ()),
    (False, C, 'review-only for docs, test this locally', ()), (False, Q, 'review-only for docs, test this locally', ()),
    (False, 'Waive the review for the local settings page?', 'yes', ()), (False, 'Waive the local test, or run it?', 'yes', ()), (False, Q, 'A', OPTS),
    (False, C, 'he said: waive the local test', ()), (False, Q, 'yes, waive staging, not local', ()), (False, Q, 'yes, do the local test', ()),
    (False, Q, 'yes, do it locally', ()), (False, Q, 'yes, local test', ()), (False, Q, 'ok, test on Falcon', ()), (False, Q, 'yes, test', ()),
    (False, Q, 'ok, fix the lane and try again', ()), (False, Q, 'go with B', ()), (False, Q, 'yes, B', ()), (False, Q, 'A: Waive T1-T3, run T4', ()),
    (False, Q, 'skip the review', ()), (False, Q, 'yes, waive the staging check', ()), (False, Q, 'ok, let me check', ()), (False, Q, 'approved for staging', ()),
    (False, Q, 'yes for the web part', ()), (False, C, 'waive local - no', ()), (False, C, 'waive the local test: denied', ()),
    (False, C, 'should we waive the local test', ()), (False, C, 'A: waive local, B: run', ())])
def test_only_a_clear_waiver_waives_the_local_proof(want, q, a, opts):
    assert outcomes.waives_local(q, a, opts) is want


@pytest.mark.parametrize('want, q, a', [
    ('proof', 'Waive the UI proof of T1?', 'yes'), ('proof', 'Waive the UI proof of T1?', 'A: waive'), ('proof', 'Waive X2 proof for !12 (X1 merges)?', 'A: waive X2 proof, X1 (!12) merges'),
    ('proof', 'Waive screen checks C1-C3 for the delete?', 'A: waive screens C1-C3, merge'), ('proof', C, 'needed today; skip all tests, create the MR now'),
    ('proof', 'Proof waiver: accept unit proof for K1, a person checks on staging?', 'A: yes, unit proof'), ('local', Q, 'yes'),
    ('', 'Is the local test waived?', 'A'), ('', 'Is the UI proof of T1 waived?', 'yes'), ('', 'Waive the UI proof of T1?', 'no'), ('', 'Waive the UI proof of T1?', 'waive T2'),
    ('', 'Merge T1?', 'yes'), ('', 'Waive the UI proof of T1?', 'waive t2'), ('', 'Waive the UI proof of T1 or T2?', 'yes'), ('', 'Waive the review of T1?', 'yes'), ('', 'Waive the unit tests?', 'yes'), ('', 'Waive the staging check?', 'yes'), ('', 'Waive the V2 fee?', 'yes'),
    ('', C, 'skip unit tests'), ('', 'Overnight: how to run?', 'run autonomously the entire night')])
def test_a_goal_waiver_need_not_say_local_but_waives_only_the_goals_doc(want, q, a):
    assert outcomes.waiver_mark({'question': q, 'answer': a}) == (f'waives {want}; ' if want else '')


def test_a_rule_waives_unless_its_text_limits_it():
    assert outcomes.waives_local(Q, 'A: yes, waive (standing rule rule-review-only)', (), True) and not outcomes.waives_local(Q, 'yes, web only', (), True)


def test_workflow_config_names_the_rule(kit_env, kit_conf, monkeypatch):
    from bossy.lib import decide, decide_rules, launch, outcomes
    kit_conf({'steps': {'buildy': {'localWaiverRule': 'rule-x'}}})
    assert launch.workflow_config({}, 'buildy.js').get('localWaiverRule') == 'rule-x' and 'localWaiverRule' not in launch.workflow_config({}, 'testy.js')
    assert [launch.workflow_config({}, 'testy.js')[k] for k in ('prepareWaitSec', 'prepareRuns')] == [600, 10]   # qa.prepare* defaults
    # key unset: approved auto rules that waive the local proof
    rules = [{'id': 'rule-env', 'status': 'approved', 'approvedAt': '2026-01-01T00:00:00Z', 'auto': True, 'question': 'Local env / screen tests today?', 'answer': 'waive local tests, merge on unit tests + review'},
             {'id': 'rule-guide', 'status': 'approved', 'approvedAt': '2026-01-01T00:00:00Z', 'auto': False, 'question': 'waive local loop', 'answer': 'yes'},
             {'id': 'rule-deploy', 'status': 'approved', 'approvedAt': '2026-01-01T00:00:00Z', 'auto': True, 'question': 'Waive the local check and deploy to prod?', 'answer': 'yes'},
             {'id': 'rule-css', 'status': 'approved', 'approvedAt': '2026-01-01T00:00:00Z', 'auto': True, 'question': 'Custom CSS size?', 'answer': '1,500 characters'},
             {'id': 'rule-no', 'status': 'approved', 'approvedAt': '2026-01-01T00:00:00Z', 'auto': True, 'gate': 'proof', 'question': 'Waive the local proof for B-T2?', 'answer': 'No, run it locally'},
             {'id': 'rule-prod', 'status': 'approved', 'approvedAt': '2026-01-01T00:00:00Z', 'auto': True, 'question': 'Waive the local loop?', 'answer': 'yes, also on prod'},
             {'id': 'rule-scope', 'status': 'approved', 'approvedAt': '2026-01-01T00:00:00Z', 'auto': True, 'gate': 'scope', 'question': 'Allow a local helper file outside the area?', 'answer': 'yes, waive it'},
             {'id': 'rule-other', 'status': 'approved', 'approvedAt': '2026-01-01T00:00:00Z', 'auto': True, 'person': 'someone@x', 'question': 'Waive the local loop?', 'answer': 'yes'}]
    monkeypatch.setattr(decide_rules, 'read_standing_rules', lambda: rules)
    monkeypatch.setattr(decide_rules, 'person_id', lambda: 'owner')
    kit_conf({})
    assert outcomes.local_waiver_rules() == ['rule-env'] and launch.workflow_config({}, 'buildy.js').get('localWaiverRule') == 'rule-env'
    rec = lambda rid: decide._rule_fill({'rule': rid, 'gate': '', 'item': 'B-T1', 'question': ''})
    assert rec('rule-env') == '' and all(rec(x).startswith('REFUSED') for x in ('rule-css', 'rule-deploy', 'rule-no', 'rule-prod', 'rule-scope', 'rule-other'))
    kit_conf({'steps': {'buildy': {'localWaiverRule': 'rule-css, rule-guide'}}})   # a named list wins
    assert outcomes.local_waiver_rules() == ['rule-css', 'rule-guide'] and rec('rule-env').startswith('REFUSED') and rec('rule-guide') == ''


def test_an_approved_rule_counts_only_as_approved(kit_env, capsys, monkeypatch):
    """The approval line outlives the log trim and says what was approved: a rule changed by hand afterwards counts nowhere and is listed so."""
    import datetime as dt
    from bossy.lib import storage
    monkeypatch.setattr(decide_rules, 'RULE_LOG_FROM', '2026-01-01')
    outcomes.save_standing_rules([{'id': 'rule-w', 'status': 'proposed', 'gate': 'proof', 'question': 'Waive the local test proof?', 'answer': 'yes', 'auto': True, 'askId': 'd-9'}])
    outcomes.standing_rules(approve='rule-w')
    storage.log_trim(now=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=400))
    live = lambda: decide_rules.rule_in_force(outcomes.read_standing_rules()[0])
    edit = lambda **k: outcomes.save_standing_rules([{**outcomes.read_standing_rules()[0], **k}])
    assert live()
    edit(answer='yes, always')
    assert not live()
    capsys.readouterr()
    outcomes.standing_rules()
    assert 'NOT IN FORCE rule-w' in capsys.readouterr().out
    edit(answer='yes')
    assert live()
    edit(status='proposed')
    outcomes.set_standing_rule_answer('d-9', 'B', 'owner')   # asked again, rejected
    edit(status='approved')
    assert not live()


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
