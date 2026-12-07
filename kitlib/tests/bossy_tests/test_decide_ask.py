"""decide ask (bossy/lib/decide.py option_parts, _kit/cli.py @whole, bossy/lib/outcomes.py ask_gap, rule_sensitive,
standing_rule_answer): an option label keeps its commas, the refusal names the bad option, a 'local' never word stays askable
by a rule, a matching rule that cannot pick passes to the next one, and the plan gate (plan_gate) takes only the owner's yes.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area decide-ask. Exit codes: pytest's (0 pass, 1 a test failed)."""

import json

import pytest

from _kit import cli, decisions
from bossy.lib import decide, launch, outcomes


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


# ---- plan gate (owner 2026-12-07): briefy's summary is confirmed by the owner before /buildy starts
SUM = ('# Plan wave-x\n\n**Result:** feature, 1 area(s), 1 decision(s), 1 NEW (briefy decided, the owner has not seen): T1 D4\n\n'
       '## Areas (merge order)\n1. `api-x` (T1): S1\n\n## Decisions\n- d\n')


@pytest.fixture
def plan(kit_env, tmp_path):
    (tmp_path / 'w.owner.md').write_text(SUM, encoding='utf-8')   # beside the brief: devtools.py render wave-brief
    return {'brief': str(tmp_path / 'w.md'), 'run': 'wave-x', 'agents': [{'id': 'api-x'}]}


def test_plan_gate_off_without_a_summary(kit_env, tmp_path):   # a bugbrief wave, an older brief
    assert outcomes.plan_gate({'brief': str(tmp_path / 'none.md'), 'run': 'r'}, ask=True) == {'state': 'off'}


def test_plan_gate_reads_only_then_asks_once(plan):
    g0 = outcomes.plan_gate(plan)   # launch -Self, supervise: never ask
    assert g0['state'] == 'none' and 'launch -Check' in outcomes.plan_refusal(g0)
    g = outcomes.plan_gate(plan, ask=True)
    assert g['state'] == 'pending' and outcomes.plan_gate(plan, ask=True)['id'] == g['id'] and outcomes.rule_sensitive('plan', 'x')


@pytest.mark.parametrize('answer,by,state', [('A: Start', 'owner', 'ok'), ('start', 'owner', 'ok'), ('A few changes first', 'owner', 'unclear'),
                                             ('B: change the split', 'owner', 'change'), ('A: Start', 'briefy', 'crew')])
def test_plan_gate_takes_only_the_owners_start(plan, answer, by, state):
    decide.decide('answer', id_=outcomes.plan_gate(plan, ask=True)['id'], answer=answer, by=by)
    g = outcomes.plan_gate(plan)
    assert g['state'] == state and bool(outcomes.plan_refusal(g)) == (state != 'ok')


def test_plan_gate_changed_summary_or_area_needs_a_new_yes(plan, tmp_path):
    decide.decide('answer', id_=outcomes.plan_gate(plan, ask=True)['id'], answer='A')
    assert outcomes.plan_gate({**plan, 'agents': [{'id': 'api-x'}, {'id': 'web-y'}]})['state'] == 'areas'   # an area the owner never saw
    (tmp_path / 'w.owner.md').write_text(SUM + '- D5\n', encoding='utf-8')
    assert outcomes.plan_gate(plan)['state'] == 'none' and outcomes.plan_flags([{'script': 'x/buildy.js', 'args': plan}])[0]['cols']['kind'] == 'PLAN UNSEEN'


def test_launch_refuses_without_the_yes_and_check_asks_again(plan, tmp_path, capsys, monkeypatch):
    g = outcomes.plan_gate(plan, ask=True)
    decide.decide('answer', id_=g['id'], answer='B: change the split')
    assert [l for l in outcomes.launch_task_steps({**plan, 'mode': 'resume'}, 'wave-x', '') if 'TASKS REFUSED plan: the owner asked a change' in l]   # resume too
    (tmp_path / 'w.args.json').write_text(json.dumps(plan), encoding='utf-8')
    assert launch.launch(check=True, args_file=str(tmp_path / 'w.args.json')) == 1   # was a TypeError on every -Check
    out = capsys.readouterr().out
    assert '\nOWNER SUMMARY ' in out and '\nPLAN pending: ' in out and outcomes.plan_gate(plan)['id'] != g['id']   # the same summary after B: asked again
    monkeypatch.setattr(outcomes, 'plan_gate', lambda *a, **k: 1 / 0)
    assert 'TASKS REFUSED plan: gate check failed' in outcomes.launch_task_steps({**plan, 'mode': 'resume'}, 'wave-x', '')[0]   # fails closed
