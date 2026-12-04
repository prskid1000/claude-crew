"""decide ask (bossy/lib/decide.py option_parts, _kit/cli.py @whole, bossy/lib/outcomes.py ask_gap, rule_sensitive,
standing_rule_answer): an option label keeps its commas, the refusal names the bad option, a 'local' never word stays askable
by a rule, and a matching rule that cannot pick passes to the next one.
Usage: python -X utf8 -m pytest kitlib/tests/bossy_tests/test_decide_ask.py. Exit codes: pytest's (0 pass, 1 a test failed)."""
import sys
import os.path as osp

SKILLS = osp.join(osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))), 'kitlib')
sys.path.insert(0, SKILLS)
from _kit import cli, decisions  # noqa: E402
from bossy.lib import decide, outcomes  # noqa: E402


def test_option_label_keeps_its_comma():
    named = cli.parse(decide.decide, ['ask', '-Options', 'A: waive, merge on CI: yes — x', 'B: keep — y'], 'decide')[1]
    assert decide.option_parts(named['options']) == ['A: waive, merge on CI: yes — x', 'B: keep — y']
    assert decide.option_parts(['A: one — x,B: two — y']) == ['A: one — x', 'B: two — y']   # one shell value: split before '<key>:'
    assert cli.parse(decide.decide, ['list', '-Mrs', 'a,b'], 'decide')[1]['mrs'] == ['a', 'b']   # other lists still split


def test_ask_gap_names_the_bad_option(tmp_path):
    opts = decisions.choices(['A: waive', 'B: keep the local checks — merge waits for a phone run'], 'A')
    gap = outcomes.ask_gap('decision', 'today: x', 'q?', opts, 'A', '', '', str(tmp_path))
    assert '(no effect: "A: waive")' in gap and 'B: keep' not in gap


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
    monkeypatch.setattr(outcomes, 'read_standing_rules', lambda: [dict(r) for r in rules])
    monkeypatch.setattr(outcomes, 'save_standing_rules', lambda r: None)
    monkeypatch.setattr(outcomes, 'person_id', lambda: '')
    ask = {'kind': 'decision', 'gate': 'proof', 'question': q,
           'options': decisions.choices(['A: waive per standing rule — merge on unit proof', 'B: keep the local screen checks — merge waits'], 'A')}
    assert outcomes.standing_rule_answer(ask) == ('A: waive per standing rule (standing rule r-pick)', 'r-pick')
    rules.pop()
    assert outcomes.standing_rule_answer(ask) is None   # no rule picks: the owner is asked
