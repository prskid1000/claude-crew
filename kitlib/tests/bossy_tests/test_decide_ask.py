"""decide ask (bossy/lib/decide.py option_parts, _kit/cli.py @whole, bossy/lib/outcomes.py ask_gap, rule_sensitive,
standing_rule_answer): an option label keeps its commas, the refusal names the bad option, a 'local' never word stays askable
by a rule, a matching rule that cannot pick passes to the next one, and the plan gate (plan_gate) takes only the owner's yes.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area decide-ask. Exit codes: pytest's (0 pass, 1 a test failed)."""

from _kit import cli, decisions
from bossy.lib import decide, outcomes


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


def test_plan_gate_needs_the_owners_yes_per_summary(kit_env, tmp_path, capsys):   # owner 2026-12-07: briefy's plan is confirmed before /buildy
    a, own = {'brief': str(tmp_path / 'w.md'), 'run': 'wave-x', 'agents': []}, tmp_path / 'w.owner.md'
    assert outcomes.plan_gate(a, ask=True) == {'state': 'off'}   # no briefy summary (a bugbrief wave): no gate
    own.write_text('# Plan wave-x\n\n**Result:** feature, 1 area(s), 1 decision(s), 1 NEW (briefy decided, the owner has not seen): T1 D4\n\n', encoding='utf-8')
    g = outcomes.plan_gate(a, ask=True)
    assert g['state'] == 'pending' and outcomes.plan_refusal(g).startswith(f"TASKS REFUSED plan: DECISION {g['id']} pending")
    assert outcomes.plan_gate(a, ask=True)['id'] == g['id'] and outcomes.rule_sensitive('plan', 'x')   # asked once; no rule answers it
    old = own.read_text(encoding='utf-8')
    own.write_text(old + '- D5 added\n', encoding='utf-8')
    g2 = outcomes.plan_gate(a, ask=True)
    assert g2['state'] == 'pending' and g2['id'] != g['id']   # a changed summary: a new ask, the old one closed
    own.write_text(old, encoding='utf-8')
    assert outcomes.plan_gate(a)['state'] == 'crew'   # closed by briefy: an agent's answer is no yes
    own.write_text(old + '- D5 added\n', encoding='utf-8')
    decide.decide('answer', id_=g2['id'], answer='B: change the split')
    assert outcomes.plan_gate(a)['state'] == 'change' and 'rule-change' in outcomes.plan_refusal(outcomes.plan_gate(a))
    assert outcomes.plan_flags([{'script': 'x/buildy.js', 'args': a}])[0]['cols']['kind'] == 'PLAN UNSEEN'
    import json
    from bossy.lib import launch
    (tmp_path / 'w.args.json').write_text(json.dumps(a), encoding='utf-8')
    assert launch.launch(check=True, args_file=str(tmp_path / 'w.args.json')) == 1   # -Check: the summary block + the refusal (was a TypeError)
    out = capsys.readouterr().out
    assert '\nOWNER SUMMARY ' in out and '\n**Result:** feature, 1 area(s)' in out and '\nPLAN change: ' in out and '\nTASKS REFUSED plan: the owner asked a change' in out
