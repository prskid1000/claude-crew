"""decide ask (bossy/lib/decide.py option_parts, _kit/cli.py @whole): an option label keeps its commas, the plan gate (plan_gate) takes only the owner's yes, and a
scope word (item_keys) counts for its task id, branch and MR; list -Ask drops merge asks of done MRs; a repeat ask reuses the earlier record (_repeat).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area decide-ask. Exit codes: pytest's (0 pass, 1 a test failed)."""

import json
import os.path as osp
import re

import pytest

from _kit import cli, jsonio
from bossy.lib import decide, launch, outcomes


def test_show_lists_one_decision(kit_env, monkeypatch, capsys, tmp_path):
    """decide show -Id lists that one decision; an unknown id exits 1; the one record reader (_kit.decisions.records): oldest write first."""
    import os
    rd = tmp_path / 'recs'
    rd.mkdir()
    for i, n in enumerate(('dec-z', 'dec-a', 'bad')):
        (rd / f'{n}.json').write_text('{' if n == 'bad' else json.dumps({'id': n}), encoding='utf-8')
        os.utime(rd / f'{n}.json', (1000 + i, 1000 + i))
    assert [o['id'] for o in decide.decisions.records(str(rd))] == ['dec-z', 'dec-a']   # a broken file skipped
    monkeypatch.setattr(decide.decisions, 'records', lambda d=None:[{'id': 'dec-a', 'status': 'pending'}, {'id': 'dec-b', 'status': 'pending'}])
    assert decide.decide('show', id_='dec-b', json_=True) == 0
    assert [o['id'] for o in json.loads(capsys.readouterr().out)] == ['dec-b']
    assert decide.decide('show', id_='dec-zz') == 1 and 'no decision dec-zz' in capsys.readouterr().out
    rows = [{'id': f'dec-{i}', 'status': 'answered', 'run': 'r1' if i == 0 else 'r2'} for i in range(decide.LIST_MAX + 2)] + [{'id': 'dec-p', 'status': 'pending'}]
    monkeypatch.setattr(decide.decisions, 'records', lambda d=None:rows)
    rows[1].update(item='i1', task='T1')
    for f, want in (({'run': 'r1'}, ['dec-0']), ({'item': 'i1'}, ['dec-1']), ({'task': 'T1'}, ['dec-1'])):   # -Run / -Item / -Task narrow
        assert decide.decide('list', json_=True, **f) == 0 and [o['id'] for o in json.loads(capsys.readouterr().out)] == want
    assert decide.decide('list', task='<task>') == 2 and 'no task id' in capsys.readouterr().out   # a placeholder: no uncapped log
    monkeypatch.setattr(decide.paths, 'kit_path', lambda n, create=False: str(tmp_path))
    assert decide.decide('list', json_=True) == 0   # all of them: counts + a file, never the store on stdout
    side = capsys.readouterr().out
    assert side.startswith(f'{len(rows)} decision(s), 1 pending -> ') and len(json.load(open(side.split(' -> ')[1].split(' (')[0], encoding='utf-8'))) == len(rows)
    monkeypatch.setattr(decide.decisions, 'decision_list', lambda al, style: [o['id'] for o in al])
    assert decide.decide('list') == 0
    out = capsys.readouterr().out
    assert 'dec-1\n' not in out and 'dec-2\n' in out and 'dec-p' in out and '+2 older answered' in out   # the log: newest answered + every pending
    rows[-1]['options'] = [{'key': 'A', 'label': 'x' * 300}]
    rows[-2].update(answer='B', options=[{'key': 'A', 'label': 'y' * 300}, {'key': 'B', 'label': 'b' * 5}])
    monkeypatch.setattr(decide.decisions, 'decision_list', lambda al, style: [len(o.get('question') or '') + sum(len(c['label']) for c in o.get('options') or []) for o in al])
    assert decide.decide('list') == 0 and '\n5\n80\n' in (out := capsys.readouterr().out) and '1 row(s) cut' in out   # a long label: cut; answered: the picked option only
    rows[-1]['question'] = 'q ' * 400
    assert decide.decide('list') == 0 and f'\n5\n{decide.ROW_MAX + 80}\n' in (out := capsys.readouterr().out) and '1 row(s) cut' in out   # a long question: cut
    assert decide.decide('show', id_='dec-p') == 0 and '1100\n' in capsys.readouterr().out   # show: whole


def test_the_owners_question_box_yes_is_a_scope_word_for_what_its_question_names(kit_env, monkeypatch, capsys):
    """Owner 2026-12-26: a plain yes given through AskUserQuestion is the scope word, only for the one question form naming the branch or task
    and every file by its full path; the newest such answer decides."""
    b, f = 'fix/sec-9', 'web/app/Login.ts'
    q = f'May {b} edit {f}?'
    rec = {'source': 'askuser', 'by': 'owner', 'gate': 'other', 'question': 'Today: it fails. ' + q, 'ask': q, 'answer': 'Yes', 'answeredAt': '1'}
    word = lambda files=(f,), branch=b, **kw: decide.askuser_word([{**rec, **kw}], branch, list(files)) is not None
    opts = [{'key': 'A', 'label': 'Yes (Recommended)'}, {'key': 'B', 'label': 'No'}]
    two = f'May {b} edit {f} and web/app/Token.ts?'
    assert word() and word(options=opts, answer='A') and word(ask=None, question=q) and word(gate=None) and word((f, 'web/app/Token.ts'), ask=two)
    asks = [f'Should {b} revert {f}?', f'Keep {b} out of {f}?', f'Is {f} covered by a test on {b}?', f'Move the {f} edit of {b} to its own MR?',
            f'May {b} edit Login.ts?', f'May {b} edit {f} but not web/app/Token.ts?', f'May {b}_old edit {f}?', f'May {b}.1 edit {f}?', f'May hot-{b} edit {f}?',
            f'{b} is done. May fix/pay-3 edit {f}?', f'May {b} edit {f} and deploy it?', f'May we deploy {b}, which edits {f}?']
    assert not [s for s in asks if word(ask=s)]
    assert not word(ask='May fix/pay-3 edit web/app/Login.ts?', question=f'Today: {q} fails. May fix/pay-3 edit {f}?')   # the context is no ask
    refused = [{'source': 'chat'}, {'source': 'coordinator'}, {'by': 'sam'}, {'kind': 'envfix'}, {'options': opts, 'answer': 'B'}, {'answer': 'no'},
               {'answer': 'yes, but only the tests'}, {'options': [{'key': 'A', 'label': 'Revert'}], 'answer': 'yes'},
               {'options': [{'key': 'A', 'label': 'Yes', 'description': 'revert it to main'}], 'answer': 'A'}]
    refused += [{'gate': g} for g in ('deploy', 'merge', 'premerge', 'rollback', 'secret', 'close', 'data', 'proof', 'plan')]
    assert not [kw for kw in refused if word(**kw)]
    assert not word(branch='fix/sec-90') and not word(branch='') and not word(()) and not word((f, 'web/app/Token.ts')) and not word(('api/Login.ts',))
    for later in ({}, {'source': 'chat'}, {'gate': 'scope'}):   # the newer No beats the older yes, however it was recorded
        assert not decide.askuser_word([rec, {**rec, 'answer': 'No', 'answeredAt': '2', **later}], b, [f])
    reads, real = [], decide.jsonio.read_tracking
    monkeypatch.setattr(decide.jsonio, 'read_tracking', lambda *a: reads.append(1) or real(*a))
    assert decide.askuser_word([rec, {**rec, 'ask': 'Ship it?'}] * 5, b, [f]) and len(reads) == 1   # a check once took a minute: one read, not one per record
    monkeypatch.setattr(decide.util, 'task_tag_rx', lambda: r'(?i)\bCU-(?P<id>[a-z0-9]+)')
    login = 'fix/CU-abc12-login'
    ask = lambda name: word(branch=login, ask=f'May {name} edit {f}?')
    assert ask(login) and ask('CU-abc12') and not ask('fix/CU-abc12-other')   # a sibling branch of the task is another branch
    d = decide.paths.kit_path('decisions', create=True)
    jsonio.write_state(osp.join(d, 'dec-q.json'), {'id': 'dec-q', 'status': 'pending', 'kind': 'decision', 'gate': 'other', 'item': 'E3', 'question': q, 'options': opts})
    check = lambda **kw: decide.decide('check', gate='scope', **{'id_': 'dec-q', 'branch': b, 'files': f, **kw})
    answer = lambda a, **kw: decide.decide('answer', id_='dec-q', answer=a, no_publish=True, **kw)
    assert check() == 1   # not answered yet
    assert answer('A', source='askuser') == 0 and check() == 0 and check(files=f + ',web/app/Token.ts') == 1 and check(files='') == 1
    assert answer('B', source='askuser') == 0 and check() == 1
    for a, rc in (('A: Yes (Recommended)', 0), ('A: yes', 0), ('A: yes, but only the tests', 1), ('B: yes', 1), ('C: yes', 1), ('B: No', 1)):   # the box's own text, or a key and a yes
        assert answer(a, source='askuser') == 0 and check() == rc, a
    assert answer('A') == 0 and check() == 1   # a re-answer never inherits the source
    assert answer('A', source='askuser', agent='devy-1') == 0 and check() == 1
    jsonio.write_state(osp.join(d, 'dec-old.json'), {**rec, 'id': 'dec-old', 'status': 'answered', 'answeredAt': '2026-01-01T00:00:00Z'})
    assert answer('B', source='askuser') == 0 and check(id_='dec-old') == 1 and check(id_='', item=b) == 1
    capsys.readouterr()


def test_answer_on_an_env_fix_record_is_refused(kit_env, monkeypatch, capsys):
    """decide answer on an ENV-FIX record prints REFUSED and exits 1 (2 = usage only)."""
    monkeypatch.setattr(decide, '_get', lambda d, i: {'id': i, 'kind': 'envfix', 'status': 'pending'})
    assert decide.decide('answer', id_='dec-e', answer='A') == 1 and capsys.readouterr().out.startswith('REFUSED decide answer: dec-e is an ENV-FIX')


def test_ask_and_answer_write_wake_rows(kit_env, capsys):   # the coordinator's wake wait brings each ask; an answer wakes the asking agent
    import glob
    from _kit import wake
    assert decide.decide('ask', kind='envfix', agent='devy-1', item='i1', question='The local DB is down: start it?') == 0
    did = capsys.readouterr().out.split()[1]
    assert decide.decide('answer', id_=did, answer='done: started', by='coordinator') == 0
    d = decide.paths.kit_path('decisions', create=True)
    jsonio.write_state(osp.join(d, 'dec-w1.json'), {'id': 'dec-w1', 'status': 'pending', 'kind': 'decision', 'agent': 'devy-1', 'item': 'i2', 'question': 'Blue?'})
    assert decide.decide('withdraw', id_='dec-w1', by='owner', rationale='not needed') == 0
    rows = [json.loads(ln) for f in sorted(glob.glob(f'{wake.wake_dir()}/*.jsonl')) for ln in open(f, encoding='utf-8')]
    assert [(r['agent'], r['source']) for r in rows] == [('coordinator', 'decide-ask'), ('devy-1', 'decide-answer'), ('devy-1', 'decide-answer')]
    assert rows[-1]['text'] == 'dec-w1: withdrawn (not needed)'


def test_a_hold_answer_prints_the_agent_that_fixes_the_mrs(kit_env, capsys, monkeypatch):   # dec-still, dec-still-2: held for hours with no agent on them
    from _kit import jsonio, paths
    jsonio.write_atomic(f"{paths.kit_path('launches', create=True)}/wf_1.json", json.dumps({'at': '2026-12-25T07:00:00Z', 'args': {'run': 'wave-x', 'brief': 'D:/w/wave.md'}}))
    d = paths.kit_path('decisions', create=True)
    for i, ask, ans, held in (('dec-1', 'Still blocking after 2 fix rounds: A.java:5: a value is lost', 'B: hold; keep the old field', True), ('dec-2', 'Still blocking after 1 fix round: x', 'hold; fix it by hand', True),
                              ('dec-3', 'Still blocking after 2 fix rounds: x', 'A', False), ('dec-4', 'Merge now?', 'B', False)):
        jsonio.write_state(f'{d}/{i}.json', {'id': i, 'kind': 'decision', 'run': 'wave-x', 'agent': 'rm-edit', 'item': 'https://h/g/web/-/merge_requests/7', 'ask': ask, 'question': ask, 'status': 'pending',
                                             'options': [{'key': 'A', 'label': 'merge by hand; to Follow-ups (devy: ok)'}, {'key': 'B', 'label': 'hold; fix it by hand (revy: read the "raw" value)'}]}, 2)
        assert decide.decide('answer', id_=i, answer=ans, by='owner') == 0
        calls = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith('Agent(')]
        assert len(calls) == held, i
        if i == 'dec-1':
            call = json.loads(calls[0][6:-1])
            assert call['subagent_type'] == 'devy' and all(x in call['prompt'] for x in ('devy-rm-edit-hand', 'merge_requests/7', 'decide show dec-1', 'D:/w/wave.md', 'A.java:5', '"raw" value', 'keep the old field'))
    from bossy.lib import crash_gate
    monkeypatch.setattr(crash_gate, 'ask_first', lambda agent, run: f'{agent} of {run} waits')   # a crash ask is open: no start line
    assert decide.decide('answer', id_='dec-1', answer='B', by='owner') == 0
    out = capsys.readouterr().out
    assert 'HELD: rm-edit of wave-x waits' in out and 'Agent(' not in out


def test_ask_usage_gap_and_standing_rule_then_publish_and_watch(kit_env, monkeypatch, capsys):
    """ask: no agent or question = usage 2; an ask_gap refusal = 1; a standing rule answers it at once (no wake row).
    publish: no task = usage 2, SKIP / NONE = 1, else 0; watch prints process_gates.watch_decisions' lines."""
    assert decide.decide('ask', question='q?') == 2 and capsys.readouterr().out.startswith('usage: decide ask')
    assert decide.decide('ask', agent='devy-1', item='i1', question='Which?', options=[f'{k}: {k} — x' for k in 'ABCDE'], recommend='E') == 1
    assert 'shows four' in capsys.readouterr().out
    monkeypatch.setattr(outcomes, 'ask_gap', lambda *a: ['REFUSED decide ask: no Today line'])
    assert decide.decide('ask', agent='devy-1', item='i1', question='Merge now?') == 1 and 'no Today line' in capsys.readouterr().out
    monkeypatch.setattr(outcomes, 'ask_gap', lambda *a: None)
    monkeypatch.setattr(outcomes, 'standing_rule_answer', lambda o, rule, ctx: ('A: yes', 'rule-x'))
    monkeypatch.setattr('_kit.wake.post', lambda *a: pytest.fail('a rule-answered ask wakes nobody'))
    assert decide.decide('ask', agent='devy-1', item='i1', question='Waive the screen check?', options=['A: yes — x', 'B: no — y'], recommend='A') == 0
    assert 'ANSWERED by standing rule rule-x: A: yes' in capsys.readouterr().out
    assert decide.decide('publish') == 2 and capsys.readouterr().out.startswith('usage: decide publish')
    for line, rc in (('SKIP T1: no decisions', 1), ('NONE T1', 1), ('SET T1: 2 decision(s)', 0)):
        monkeypatch.setattr(outcomes, 'publish_decisions', lambda t, link, line=line: [line])
        assert decide.decide('publish', task='86abc1234') == rc and line in capsys.readouterr().out
    from crafty.lib import process_gates
    monkeypatch.setattr(process_gates, 'watch_decisions', lambda d, m: [f'WATCH {m} min'])
    assert not decide.decide('watch', max_minutes=5) and 'WATCH 5 min' in capsys.readouterr().out
    monkeypatch.setattr(process_gates, 'watch_decisions', lambda d, m: [])
    assert decide.decide('watch', max_minutes=5) == 1   # no new ask before the time ran out


def test_option_label_keeps_its_comma():
    named = cli.parse(decide.decide, ['ask', '-Options', 'A: waive, merge on CI: yes — x', 'B: keep — y'], 'decide')[1]
    assert decide.option_parts(named['options']) == ['A: waive, merge on CI: yes — x', 'B: keep — y']
    assert decide.option_parts(['A: one — x,B: two — y']) == ['A: one — x', 'B: two — y']   # one shell value: split before '<key>:'
    assert cli.parse(decide.decide, ['list', '-Mrs', 'a,b'], 'decide')[1]['mrs'] == ['a', 'b']   # other lists still split


def test_ask_notes_land_in_the_rendered_contracts_file(tmp_path):
    old, new = tmp_path / 'wave.md.contracts.md', tmp_path / 'wave.contracts.md'
    old.write_text('DECISION dec-a ASKED\n', encoding='utf-8')
    decide._note(str(old), 'DECISION dec-b ASKED')   # the guessed name: its blocks move over once, then every note goes to the rendered file
    assert not old.exists() and new.read_text(encoding='utf-8') == 'DECISION dec-a ASKED\n\nDECISION dec-b ASKED\n'
    assert decide.contracts_path(str(tmp_path / 'wave.contracts.md')) == str(new) and decide.contracts_path('') == ''
    assert decide.contracts_name('b/w.md.contracts.md') == 'b/w.contracts.md'   # board join's pointer: the same name


def test_repeat_ask_reuses_the_earlier_record(kit_env, monkeypatch, capsys):
    """The same ask on the same item: answered -> its answer, pending -> its id; a second scope ask joins the pending one; a merge ask is asked anew."""
    recs = []
    monkeypatch.setattr(decide.decisions, 'records', lambda d=None:[dict(r) for r in recs])
    monkeypatch.setattr(decide, '_save', lambda d, o: recs.__setitem__(slice(None), [r for r in recs if r['id'] != o['id']] + [dict(o)]))
    monkeypatch.setattr(decide, '_pub', lambda *a: None)
    recs += [{'id': 'dec-c2', 'run': 'r1', 'item': 'T1', 'ask': 'Check T1 untested?', 'status': 'answered', 'answer': 'A', 'by': 'owner'},
             {'id': 'dec-s1', 'run': 'r1', 'item': 'A', 'task': 'T1', 'ask': 'Allow a.java outside the area?', 'gate': 'scope', 'status': 'pending', 'mrs': ['web!1']},
             {'id': 'dec-m1', 'run': 'r1', 'item': 'T1', 'ask': 'Merge T1?', 'gate': 'merge', 'status': 'answered', 'answer': 'hold'}]
    assert decide._repeat('d', 'check  T1 untested?', '', 'T1', None, 'r1')['id'] == 'dec-c2' and decide._repeat('d', 'Check T1 untested?', '', 'T2', None, 'r1') is None
    assert decide._repeat('d', 'Check T1 untested?', '', 'T1', None, 'r2') is None   # another run
    assert decide._repeat('d', 'Allow b.java outside the area?', 'T9', 'A', 'scope', 'r1') is None   # agent id A of another task
    s = decide._repeat('d', 'Allow b.java outside the area?', 'T1', 'A', 'scope', 'r1')
    decide._repeat_say('d', s, 'Allow b.java outside the area?', ['web!2'])
    assert s['id'] == 'dec-s1' and 'Also: Allow b.java' in recs[-1]['ask'] and recs[-1]['mrs'] == ['web!1', 'web!2'] and 'dec-s1 pending' in capsys.readouterr().out
    assert decide._repeat('d', 'Merge T1?', '', 'T1', 'merge', 'r1') is None
    may = 'May f/T1 edit {}?'.format
    assert decide._repeat('d', may('c.java'), 'T1', 'A', 'scope', 'r1') is None   # the one question form stays its own: a plain yes to it names its files
    recs[:] = [{'id': 'dec-s2', 'run': 'r1', 'item': 'A', 'task': 'T1', 'ask': may('c.java'), 'gate': 'scope', 'status': 'pending'}]
    assert decide._repeat('d', may('d.java'), 'T1', 'A', 'scope', 'r1') is None and decide._repeat('d', may('c.java'), 'T1', 'A', 'scope', 'r1')['id'] == 'dec-s2'
    recs[:] = [{'id': 'dec-r1', 'run': 'r1', 'item': 'T1', 'ask': 'Skip it?', 'status': 'answered', 'answer': 'A', 'by': 'standing rule rule-x', 'source': 'rule'}]
    for st, again in (('approved', True), ('revoked', False)):   # a rule the owner took back answers no more
        outcomes.save_standing_rules([{'id': 'rule-x', 'status': st}])
        assert bool(decide._repeat('d', 'Skip it?', '', 'T1', None, 'r1')) == again


def test_each_file_outside_the_area_counts_by_its_own_yes(kit_env, monkeypatch, capsys):
    """One commit with two files, each asked alone and answered yes: no single word names both, so it was refused."""
    monkeypatch.setattr(decide.decisions, 'caller', lambda *a: {'agent': '', 'session': 'x'})

    def ask(file, a, gate='scope'):
        assert decide.decide('ask', run='r1', agent='devy-1', item='fix/b1', gate=gate, context='today: the area ends there', question=f'May fix/b1 edit {file}?',
                             options=['A: Yes \u2014 the file is edited', 'B: No \u2014 the file stays as it is'], recommend='A', no_publish=True) == 0
        i = re.findall(r'^DECISION (\S+)', capsys.readouterr().out, re.M)[-1]
        assert decide.decide('answer', id_=i, answer=a, source='askuser', no_publish=True) == 0
        capsys.readouterr()
        return i

    def check(files, **kw):
        code = decide.decide('check', gate='scope', item='fix/b1', branch='fix/b1', files=files, **kw)
        return code, capsys.readouterr().out
    c, d = ask('c.java', 'A'), ask('d.java', 'A: Yes (Recommended)')
    code, out = check('c.java,d.java')
    assert code == 0 and out.startswith('WORD ') and c in out and d in out and 'NO-WORD' not in out
    code, out = check('c.java,e.java')
    assert code == 1 and out.startswith('NO-WORD') and len(out.splitlines()) == 1   # one file nobody was asked about
    assert check('c.java,d.java', id_=c)[0] == 1 and check('c.java,d.java', use=True, agent='devy-1')[0] == 1   # one word each
    ask('e.java', 'B')
    assert check('c.java,e.java')[0] == 1 and check('c.java,d.java')[0] == 0
    ask('c.java and f.java', 'B')
    assert check('c.java,d.java')[0] == 1 and check('d.java')[0] == 0   # the newer no takes c.java back
    g = ask('g.java', 'A', gate='')
    assert check('g.java', id_=g)[0] == 0   # asked with no -Gate: read as the gate checked, still the logged answer
    assert decide.decide('record', gate='scope', item='fix/b1', question='May fix/b1 leave its area?', answer='yes', source='chat', no_publish=True) == 0
    capsys.readouterr()
    word = check('h.java')[0]
    ask('h.java', 'B', gate='other')
    assert (word, check('h.java')[0], check('i.java')[0]) == (0, 1, 0)   # a later no asked under another gate takes that file back
    folder = decide.paths.kit_path('decisions')
    jsonio.write_state(osp.join(folder, 'copy.json'), {**decide._get(folder, g), 'gate': 'scope', 'item': 'fix/b2', 'ask': 'May fix/b2 edit z.java?', 'answeredAt': (decide.util.now() - decide.datetime.timedelta(hours=1)).isoformat()})
    capsys.readouterr()
    assert decide.decide('check', gate='scope', item='fix/b2', branch='fix/b2', files='z.java') == 1   # a hand-made file with a logged id is no word
    assert 'does not match the decisions log' in capsys.readouterr().out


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
    decide.decide('record', gate='plan', item='T9', question='Split T9?', answer='yes', source='chat', by='owner', no_publish=True)   # no start word
    decide.decide('record', gate='plan', item='wave', question='Start wave?', answer='yes', source='chat', by='coordinator', no_publish=True)   # crew
    assert outcomes.plan_gate({**plan, 'agents': [{'id': 'api-x', 'task': 'T9'}]})['state'] == 'pending'
    rec = decide.decide('record', gate='plan', item='T9', question='Start /buildy on T9?', answer='do it all', source='chat', by='owner', no_publish=True)
    g2 = outcomes.plan_gate({**plan, 'agents': [{'id': 'api-x', 'task': 'T9'}]}, ask=True)   # the owner's start word recorded first: ok, the open ask closed
    assert g2['state'] == 'ok' and g2['id'] != g['id'] and outcomes.plan_gate({**plan, 'agents': [{'id': 'api-x', 'task': 'T9'}]})['state'] == 'ok', (rec, g2)
    decide.decide('record', gate='plan', item='T9', question='Start /buildy on T9?', answer='hold', source='chat', by='owner', no_publish=True)
    assert outcomes.plan_gate({**plan, 'agents': [{'id': 'api-x', 'task': 'T9'}]})['state'] == 'none'   # a newer no wins over the older start word
    rec = lambda it, ans: decide.decide('record', gate='plan', item=it, question=f'Start /buildy on {it}?', answer=ans, source='chat', by='owner', no_publish=True)
    one, two = {**plan, 'agents': [{'id': 'api-x', 'task': 'T9'}]}, {**plan, 'agents': [{'id': 'api-x', 'task': 'T9'}, {'id': 'api-x', 'task': 'T7'}]}
    rec('T7', 'hold'), rec('T9', 'do it all')
    assert outcomes.plan_gate(one)['state'] == 'ok' and outcomes.plan_gate(two)['state'] == 'none'   # T7's hold beats T9's newer go
    for no in ('do not start yet', 'A few changes first', 'yes but change area X first', "ok, can’t start it yet", 'yes, cancel that', 'ok cannot start today'):
        rec('T9', no)
        assert outcomes.plan_gate(one)['state'] == 'none', no   # no plain go
    rec('wave-x', 'go')
    assert outcomes.plan_gate(two)['state'] == 'ok'   # a go on the run clears its tasks' older holds


@pytest.mark.parametrize('answer,by,state', [('A: Start', 'owner', 'ok'), ('start', 'owner', 'ok'), ('A few changes first', 'owner', 'unclear'),
                                             ('A: Start, but not yet', 'owner', 'unclear'), ("Start: owner 2026-12-10 'do it all'", 'owner', 'ok'),
                                             ('A: Start (not yet)', 'owner', 'unclear'), ("start? I don't think it's ready", 'owner', 'unclear'),
                                             ('A: Start, no changes', 'owner', 'ok'), ('A: Start (owner AskUserQuestion 2026-12-14; told: Pause / Turn on in row menu, ...)', 'owner', 'ok'),
                                             ('A: Start (but not HM)', 'owner', 'unclear'), ('A: Start (owner AskUserQuestion 2026-12-14: but not HM)', 'owner', 'unclear'), ('A: yes, start once the T9 merge lands, after lunch', 'owner', 'ok'), ('A: yes, start after the freeze', 'owner', 'ok'), ('A: only after I approve the contracts', 'owner', 'unclear'), ('A: show me the contracts first', 'owner', 'unclear'), ('A: Start until I say so', 'owner', 'unclear'), ('B: change the split', 'owner', 'change'),('A: Start', 'briefy', 'crew'),
                                             ('A: yes. Owner chat 2026-12-14 17:53 IST, verbatim: "yess but lets build tomorrow not today igues", plan files unchanged', 'owner', 'unclear'),   # yes-but-later holds (dec-reworded-but B)
                                             ('A: yes. Owner chat 2026-12-14 17:53 IST, verbatim: "yess"', 'owner', 'ok'),
                                             ('A: yes, but change the split. Owner chat 2026-12-14 17:53 IST, verbatim: "yes"', 'owner', 'unclear'),
                                             ('A: yes. Owner chat 2026-12-14 17:53 IST, verbatim: "yes but change the split first"', 'owner', 'unclear'),
                                             ('A: yes. Owner chat 2026-12-14 17:53 IST, verbatim: “yes but not HM”', 'owner', 'unclear'),
                                             ('A: yes. Owner chat 2026-12-14 17:53 IST, but change the split, verbatim: "yes"', 'owner', 'unclear'),
                                             ('A: yes. Owner chat 2026-12-14 17:53 IST, verbatim: "no, hold"', 'owner', 'unclear'),
                                             ('A: yes, start after midnight: the owner said so', 'coordinator', 'crew')])
def test_plan_gate_takes_only_the_owners_start(plan, answer, by, state):
    decide.decide('answer', id_=outcomes.plan_gate(plan, ask=True)['id'], answer=answer, by=by)
    g = outcomes.plan_gate(plan)
    assert g['state'] == state and bool(outcomes.plan_refusal(g)) == (state != 'ok')
    if state != 'ok':   # the refusal opens a new ask: the line says why the answer was not taken
        g2 = outcomes.plan_gate(plan, ask=True)
        assert g2['state'] == 'pending' and f"{g['id']} (" in outcomes.plan_refusal(g2) and 'was not taken' in outcomes.plan_refusal(g2)


def test_plan_gate_resumed_area_reuses_the_start_yes(plan):   # same summary text, run name + area suffix: no new ask
    decide.decide('answer', id_=outcomes.plan_gate(plan, ask=True)['id'], answer='A')
    one = {**plan, 'run': 'wave-x-api', 'mode': 'resume'}
    assert outcomes.plan_gate(one, ask=True)['state'] == 'ok' and outcomes.plan_gate({**plan, 'run': 'other-x'})['state'] == 'none'
    decide.decide('record', gate='plan', item='wave-x', question='Start wave-x?', answer='hold', source='chat', by='owner', no_publish=True)
    assert outcomes.plan_gate(one)['state'] == 'held'   # the wave's later no reaches its resumed area


def test_plan_gate_changed_summary_or_area_needs_a_new_yes(plan, tmp_path):
    decide.decide('answer', id_=outcomes.plan_gate(plan, ask=True)['id'], answer='A')
    decide.decide('record', gate='plan', item='wave-x', question='Start wave-x?', answer='hold', source='chat', by='owner', no_publish=True)
    g = outcomes.plan_gate(plan, ask=True)
    assert g['state'] == 'held' and 'decide record -Gate plan' in outcomes.plan_refusal(g)   # a hold recorded after the summary's yes wins
    assert outcomes.plan_gate({**plan, 'agents': [{'id': 'api-x'}, {'id': 'web-y'}]})['state'] == 'areas'   # an area the owner never saw
    (tmp_path / 'w.owner.md').write_text(SUM + '- D5\n', encoding='utf-8')
    assert outcomes.plan_gate(plan)['state'] == 'none' and outcomes.plan_flags([{'script': 'x/buildy.js', 'args': plan}])[0]['cols']['kind'] == 'PLAN UNSEEN'
    decide.decide('record', gate='plan', item='wave-x', question='Start wave-x?', answer='go', source='chat', by='owner', no_publish=True)
    assert outcomes.plan_gate(plan)['state'] == 'ok'   # the owner's later go clears the hold


def test_launch_refuses_without_the_yes_and_check_asks_again(plan, tmp_path, capsys, monkeypatch):
    g = outcomes.plan_gate(plan, ask=True)
    decide.decide('answer', id_=g['id'], answer='B: change the split')
    assert [l for l in outcomes.launch_task_steps({**plan, 'mode': 'resume'}, 'wave-x', '') if 'TASKS REFUSED plan: the owner asked a change' in l]   # resume too
    (tmp_path / 'w.args.json').write_text(json.dumps(plan), encoding='utf-8')
    assert launch.launch(check=True, args_file=str(tmp_path / 'w.args.json')) == 1   # -Check reads the args file
    out = capsys.readouterr().out
    assert '\nOWNER SUMMARY ' in out and '\nPLAN pending: ' in out and outcomes.plan_gate(plan)['id'] != g['id']   # the same summary after B: asked again
    rs = {'mode': 'resume', 'agents': ['devy-x']}   # a resume names agents as strings: no task, never a crash
    outcomes.start_failed_tasks(rs, 'wave-x'), outcomes.new_area_tasks(rs, 'wave-x', '')
    assert not [l for l in outcomes.test_launch_tasks(rs)[0] if 'devy-x' in l]
    from _kit import tracker
    monkeypatch.setattr(tracker, 'get_task', lambda i: None)
    ns = [l for l in outcomes.test_launch_tasks({'agents': [{'id': 'a', 'task': 'T-1'}, {'id': 'b', 'task': 'T-2'}]})[0] if l.startswith('NO SPEC')]
    assert len(ns) == 1 and ns[0].startswith('NO SPEC T-1, T-2: built from')   # one line for every task with no spec
    from _kit import proc
    from crafty.lib import wt_pool
    src, tst = 'api/src/main/java/x/ask', 'api/src/test/java/x/ask'
    files, asked = [f'{src}/PlanParser.java', f'{src}/[userId].tsx', f'{src}/Other.java', f'{tst}/PlanParserTest.java', f'{tst}/TextChoicesTest.java', f'{tst}/QuietTest.java', 'api/src/test/java/x/far/FarTest.java'], []
    uses = [f for f in files if not f.endswith('QuietTest.java')]
    monkeypatch.setattr(wt_pool, 'repo_dirs', lambda: ['r'])
    monkeypatch.setattr(proc, 'git_out', lambda d, verb, *a: '\n'.join(files if verb == 'ls-tree' else asked.append(a[1]) or [f'{a[-1]}:{f}' for f in uses]))
    area = {'id': 'ask', 'specIds': ['S1'], 'paths': [f'{src}/PlanParser.java', f'{src}/*.tsx', f'{tst}/PlanParser*Test.java']}
    got = outcomes.old_test_lines({'agents': [area, {**area, 'id': 'no-spec', 'specIds': []}, {**area, 'id': 'whole', 'paths': ['api/src/*/java/x/ask/**']}]})
    assert len(got) == 1 and got[0].startswith('OLD TESTS ask: 1 outside its paths use its classes: TextChoicesTest.java.')
    assert asked[0] == r'PlanParser|\[userId\]'   # names, not patterns
    monkeypatch.setattr(outcomes, 'plan_gate', lambda *a, **k: 1 / 0)
    assert 'TASKS REFUSED plan: gate check failed' in outcomes.launch_task_steps({**plan, 'mode': 'resume'}, 'wave-x', '')[0]   # fails closed


@pytest.fixture
def scope_rec(kit_conf, capsys):
    """Tasks T-7 (svc!12) and T-8 (svc!13) tracked, branches tagged T-<n>; rec(item) records a scope word and returns its id."""
    from _kit import jsonio
    import re
    kit_conf({'tracker': {'branchRx': r'(?i)(?P<id>T-\d+)'}})
    jsonio.update_tracking(lambda t: t['tasks'].update({'T-7': {'task': 'T-7', 'mrs': ['svc!12', 'svc!20']}, 'T-8': {'task': 'T-8', 'mrs': ['svc!13', 'svc!20']}}))

    def rec(item):
        decide.decide('record', gate='scope', item=item, question='Allow X.java?', answer='yes', source='chat', no_publish=True)
        return re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    return rec


def test_scope_word_counts_for_task_branch_and_mr(scope_rec, capsys):
    """A scope word on a task id, its branch or its MR counts for the other two, never for another task's (an MR under two tasks is no hop)."""
    import re
    chk = lambda did, **k: decide.decide('check', id_=did, gate='scope', max_hours=720, **k)
    a, b = scope_rec('T-7'), scope_rec('https://h/g/svc/-/merge_requests/13')
    assert [chk(a, item='f/T-7-fix-x'), chk(a, mrs=['svc!12']), chk(a, item='https://h/g/svc/-/merge_requests/12')] == [0, 0, 0]
    assert [chk(a, item=u) for u in ('HTTPS://H/G/SVC/-/MERGE_REQUESTS/12', 'https://h/o/p/_git/svc/pullrequest/12')] == [0, 0]
    assert [chk(a, item='f/T-8-other'), chk(a, mrs=['svc!13']), chk(a, item='T-8')] == [1, 1, 1]
    assert [chk(b, item='T-8'), chk(b, item='f/T-8-other'), chk(b, item='T-7')] == [0, 0, 1]
    def other(ans, **k):   # an owner answer under another gate (dec-today-2): its scopeId links the scope word; a bare yes / no under that gate is none
        decide.decide('record', gate='other', item='T-7', question='Allow the files outside the area?', answer=ans, source='chat', no_publish=True)
        i = re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
        if k:
            from _kit import jsonio, paths
            import os.path as osp
            f = osp.join(paths.kit_path('decisions'), i + '.json')
            jsonio.write_state(f, {**jsonio.read_json(f), **k}, 2)
        return i
    linked, bare, no = other('A: allow', scopeId=a), other('yes'), other('No')
    assert [chk(linked, item='T-7'), chk(bare, item='T-7'), chk(no, item='T-7')] == [0, 1, 1]


@pytest.mark.parametrize('answer,linked', [('A: {did} (owner scope word)', True), ('A', True), ('B', False)])
def test_scope_answer_links_the_existing_word(scope_rec, capsys, answer, linked):
    """A scope ask links the owner's word already on the MR: named (even when the label quotes "No merge."), or unnamed on a
    non-deny pick; a split pick links none."""
    from _kit import jsonio, paths
    import os.path as osp
    did = scope_rec('https://h/g/svc/-/merge_requests/12')
    ask = {'id': 'dec-ask-1', 'kind': 'decision', 'status': 'pending', 'item': 'f/T-7-fix-x', 'agent': 'nobody', 'run': 'r',
           'question': 'Files outside the area paths: record the scope word?', 'options': [{'key': 'A', 'label': 'merge by hand (devy: No merge.)'
           if '{did}' in answer else 'record the scope word'}, {'key': 'B', 'label': 'split it into its own MR'}]}
    jsonio.write_state(osp.join(paths.kit_path('decisions'), 'dec-ask-1.json'), ask, 2)
    assert decide.decide('answer', id_='dec-ask-1', answer=answer.format(did=did), no_publish=True) == 0
    out, rec = capsys.readouterr().out, jsonio.read_json(osp.join(paths.kit_path('decisions'), 'dec-ask-1.json'))
    assert (f'SCOPE WORD {did} ' in out, rec.get('scopeId') == did) == (linked, linked)


def test_a_no_on_a_scope_record_is_a_hold(kit_env, capsys):
    decide.decide('record', gate='scope', item='f/T-7-x', question='Allow X.java?', answer='No', source='chat', no_publish=True)
    did = capsys.readouterr().out.split('RECORDED ')[1].split()[0]
    assert decide.decide('check', id_=did, gate='scope') == 1 and 'a hold' in capsys.readouterr().out
    assert decide.decide('check', gate='scope', item='f/T-7-x') == 1
    capsys.readouterr()
    decide.decide('record', gate='scope', item='f/T-9-x', question='Hold it first?', answer='Hold it (Recommended)', source='chat', no_publish=True)
    assert decide.decide('check', gate='scope', item='f/T-9-x') == 0   # a hold pick is a choice
    for item, ans, rc in (('f/T-3-x', 'Not allowed', 1), ('f/T-4-x', 'cannot', 1), ('f/T-5-x', 'No split: keep it in this MR', 0),
                          ('f/T-11-x', 'don’t', 1), ('f/T-12-x', 'can’t', 1), ('f/T-13-x', 'can not', 1), ('f/T-14-x', 'not approved', 1),
                          ('f/T-15-x', 'No split it into its own MR', 1), ('f/T-16-x', 'yes, no problem', 0), ('f/T-17-x', 'No split needed', 0),
                          ('f/T-18-x', 'No splitting needed', 0), ('f/T-19-x', 'No split this time', 0)):
        decide.decide('record', gate='scope', item=item, question='Allow X.java?', answer=ans, source='chat', no_publish=True)
        assert decide.decide('check', gate='scope', item=item) == rc, ans
    decide.decide('record', gate='scope', item='f/T-6-x', question='May f/T-6-x edit a.ts?', answer='yes', source='chat', no_publish=True)
    decide.decide('record', gate='scope', item='f/T-6-x', question='May f/T-6-x edit d.ts?', answer='No', source='chat', no_publish=True)
    assert decide.decide('check', gate='scope', item='f/T-6-x', branch='f/T-6-x', files='a.ts') == 0   # a No about another file
    ask = {'id': 'dec-ask-3', 'kind': 'decision', 'status': 'pending', 'gate': 'scope', 'item': 'f/T-7-x', 'agent': 'nobody', 'run': 'r', 'question': 'May f/T-7-x edit z.ts?', 'options': []}
    from _kit import jsonio, paths
    import os.path as osp
    jsonio.write_state(osp.join(paths.kit_path('decisions'), 'dec-ask-3.json'), ask, 2)
    decide.decide('answer', id_='dec-ask-3', answer='yes', no_publish=True)   # a new yes is not lost to the No on record
    assert decide.decide('check', gate='scope', item='f/T-7-x', branch='f/T-7-x', files='z.ts') == 0


@pytest.mark.parametrize('question,answer,word', [('May f/T-7-x edit a/b.ts, c.ts?', 'Yes', True), ('May f/T-7-x edit a/b.ts, c.ts?', 'yes, but only b', False),
                                                  ('Files outside the area: allow them?', 'yes', False), ('May f/OTHER-9 edit a/b.ts, c.ts?', 'yes', False)])
def test_a_scope_answer_words_only_the_files_its_question_names(kit_env, capsys, question, answer, word):
    """Owner 2026-12-26: `decide answer` gives a scope word only to the one question form, and only for the files it names."""
    from _kit import jsonio, paths
    import os.path as osp
    ask = {'id': 'dec-ask-2', 'kind': 'decision', 'status': 'pending', 'gate': 'scope', 'item': 'f/T-7-x', 'agent': 'nobody', 'run': 'r', 'question': question, 'options': []}
    jsonio.write_state(osp.join(paths.kit_path('decisions'), 'dec-ask-2.json'), ask, 2)
    decide.decide('answer', id_='dec-ask-2', answer=answer, no_publish=True)
    assert ('no scope word' not in capsys.readouterr().out) == word
    chk = lambda f: decide.decide('check', gate='scope', item='f/T-7-x', branch='f/T-7-x', files=f)
    assert [chk('a/b.ts'), chk('a/b.ts,c.ts'), chk('a/b.ts,d.ts')] == ([0, 0, 1] if word else [1, 1, 1])


def test_ask_list_leaves_out_merge_asks_of_done_mrs(kit_env, capsys, monkeypatch):
    """decide list -Ask: a merge / hold ask whose MRs are all merged or closed is left out; an open MR or a deploy ask stays."""
    from _kit import jsonio, paths
    from bossy.lib.track import _Track
    import os.path as osp
    monkeypatch.setattr(_Track, '_mr_state', staticmethod(lambda r: {'svc!1': 'merged', 'svc!2': 'closed'}.get(r, 'opened')))
    for i, item, q in (('dec-m1', 'https://h/g/svc/-/Merge_Requests/1 https://h/o/p/_git/svc/pullrequest/2', 'Merge or hold?'), ('dec-m2', 'svc!1 svc!3', 'Merge or hold?'),
                       ('dec-m3', 'svc!1', 'Merged MRs outside the area: allow them into the next deploy?'), ('dec-m4', 'svc!1', 'Merge stops: one card or two?')):
        ops = [{'key': 'A', 'label': 'one card'}, {'key': 'B', 'label': 'two'}] if i == 'dec-m4' else [{'key': 'A', 'label': 'A: merge by hand'}, {'key': 'B', 'label': 'hold'}]
        jsonio.write_state(osp.join(paths.kit_path('decisions', create=True), f'{i}.json'), {'id': i, 'kind': 'decision', 'status': 'pending', 'blocking': True,
                                                                                            'item': item, 'question': q, 'options': ops}, 2)
    assert decide.decide('list', ask=True, json_=True) == 0
    out = capsys.readouterr()
    assert sorted(json.loads(out.out)['ids']) == ['dec-m2', 'dec-m3', 'dec-m4'] and 'left out: dec-m1 ' in out.err


def test_wait_on_several_ids_returns_at_the_first_answer(tmp_path, capsys):
    for i, st in (('dec-a', 'pending'), ('dec-b', 'answered')):
        (tmp_path / f'{i}.json').write_text(json.dumps({'id': i, 'status': st, 'answer': 'B'}), encoding='utf-8')
    wait = lambda *i: (decide._wait(str(tmp_path), {'id': '', 'ids': {x: {'b': 'dec-b'}.get(x, x) for x in i}, 'max_minutes': 0}), capsys.readouterr().out.splitlines())   # noqa: E731
    assert wait('dec-a', 'dec-b', 'dec-x') == (0, ['PENDING dec-a (no answer within 0 min; wait again)', 'ANSWERED dec-b: B', 'no decision dec-x'])
    assert wait('b') == (0, ['ANSWERED b: B'])   # printed as asked, not as the record names it
    (tmp_path / 'dec-w.json').write_text(json.dumps({'id': 'dec-w', 'status': 'withdrawn', 'withdrawnBy': 'owner', 'withdrawnWhy': 'not needed'}), encoding='utf-8')
    rc, out = wait('dec-w')
    assert rc == 1 and out[0].startswith('WITHDRAWN dec-w by owner: not needed. No answer comes')
    assert wait('dec-a', 'dec-x')[0] == 1 and wait('dec-x') == (1, ['no decision dec-x'])


def test_wait_unreadable_record_pending_then_fails_fast(tmp_path, capsys):
    """decide wait: an unreadable record is PENDING while fresh; after 5 s it fails as 'does not parse'."""
    import os
    f = tmp_path / 'dec-x.json'
    f.write_text('{')
    assert decide._wait(str(tmp_path), {'id': 'dec-x', 'max_minutes': 0}) == 1 and capsys.readouterr().out.startswith('PENDING dec-x')
    os.utime(f, (1, 1))   # unreadable over 5 s: corrupt, not mid-replace
    assert decide._wait(str(tmp_path), {'id': 'dec-x', 'max_minutes': 0}) == 1 and 'dec-x.json does not parse' in capsys.readouterr().out


CREW = 'C:/p/D--w/5e55-1/subagents/workflows/wf_1/agent-a1b2.jsonl'
MAIN = 'C:/p/D--w/5e55-1.jsonl'


def test_only_the_main_session_writes_down_a_persons_word(kit_env, monkeypatch, capsys):
    """Kit review 2026-12-30: any agent could record or answer as the owner, and the record did not show who. A crew agent keeps its own answers: a rule's, an ENV-FIX,
    taking back its open question; each record names the session and agent that wrote it."""
    from _kit import paths
    from bossy.lib import decide_rules, start
    dd = paths.kit_path('decisions', create=True)
    rec = lambda i: jsonio.read_json(osp.join(dd, f'{i}.json')) or {}
    say = lambda: capsys.readouterr().out
    def ask(i, **k):
        jsonio.write_state(osp.join(dd, f'{i}.json'), {'id': i, 'kind': 'decision', 'status': 'pending', 'item': 'A1', 'agent': 'nobody', 'run': 'r', 'question': 'Which?', 'options': [], **k}, 2)
    word = dict(item='svc-x', question='Deploy svc-x now?', answer='yes', source='chat', no_publish=True)
    for tx, by in ((CREW, {'session': '5e55-1', 'agent': 'agent-a1b2'}), (MAIN, {'session': '5e55-1', 'agent': ''}), ('', {'session': 'unknown', 'agent': ''})):
        monkeypatch.setenv('KIT_TRANSCRIPT', tx)
        ask('dec-a'), ask('dec-own'), ask('envfix-a', kind='envfix')
        crew = tx == CREW
        for gate in ('deploy', 'merge', 'scope'):
            assert decide.decide('record', gate=gate, **word) == int(crew), gate
            out = say()
            assert ('crew agent' in out) == crew and (crew or rec(out.split('RECORDED ')[1].split()[0])['recordedBy'] == by), out
        assert decide.decide('answer', id_='dec-a', answer='A', no_publish=True) == int(crew) and rec('dec-a')['status'] == ('pending' if crew else 'answered')
        assert decide.decide('answer', id_='envfix-a', answer='done: port freed', by='kitty-1', no_publish=True) == 0 and rec('envfix-a')['recordedBy'] == by
        assert decide.decide('withdraw', id_='dec-own') == 0 and rec('dec-own')['recordedBy'] == by   # still open: its own question
        ask('dec-other', askedBy={'session': '5e55-1', 'agent': 'agent-ff'}), ask('dec-plan', gate='plan')
        assert decide.decide('withdraw', id_='dec-other') == int(crew)   # another agent's question
        assert decide.decide('answer', id_='dec-plan', answer='superseded by a newer summary', by='briefy-1', no_publish=True) == 0
        assert decide.decide('rules', text='Keep it short') == int(crew) and decide.decide('rules', approve='rule-x') == decide.decide('rules', revoke='rule-x') == 1
        assert (say().count('crew agent') == 5) == crew
        assert not crew or start.start(ask='dec-a', pick='all') == 1 and 'crew agent' in say()
    monkeypatch.setenv('KIT_TRANSCRIPT', CREW)
    assert decide.decide('withdraw', id_='dec-a') == 1 and rec('dec-a')['status'] == 'answered'
    ask('envfix-b', kind='envfix')
    for said, ok in (('api up again', False), ('A', False), ('cannot: the port is taken', True), ('done: port freed', True)):   # the run reads its first word
        assert (decide.decide('answer', id_='envfix-b', answer=said, by='kitty-1', no_publish=True) == 0) == ok and ok != ("'cannot: <why>'" in say()), said
    assert decide.decide('answer', id_='envfix-b', answer='done: yes', no_publish=True) == 1 and 'who fixed it' in say()   # no name: it would read as a person's
    assert decide.decide('ask', kind='envfix', gate='merge', question='Port taken?', item='A1', agent='devy-1', run='r', no_publish=True) == 1 and 'takes no -Gate' in say()
    assert [r.get('recordedBy', {}).get('session') for r in decide_rules.read_standing_rules()] == ['5e55-1', 'unknown']


def test_repeat_used_and_full_suite_words(kit_env, capsys, monkeypatch):
    import os
    from _kit import paths
    from bossy.lib import kit_admin
    monkeypatch.setattr(paths, 'main_clone', lambda *a, **k: paths.KIT_DIR)
    monkeypatch.setattr(kit_admin, 'main_path', lambda *a, **k: paths.kit_path(*a))
    dd = paths.kit_path('decisions', create=True)
    said = lambda *a, **k: (decide.decide(*a, **k), capsys.readouterr().out)
    ask = lambda agent, item: said('ask', agent=agent, item=item, run='r', task='86abc', question='Keep it?', context='today: it stays; a run asks', options=['A: Yes, keep — the page stays for every user', 'B: No, drop — users lose the page today'], recommend='A', no_publish=True)[1]
    first = ask('devy-1', 'BILL-1').split('DECISION ')[1].split()[0]
    assert 'asked before' not in ask('devy-2', 'BILL-2')   # another item: its own question
    assert 'asked before' in ask('devy-3', 'BILL-1') and jsonio.read_json(osp.join(dd, f'{first}.json'))['also'] == ['devy-3']
    assert said('answer', id_=first, answer='yes', no_publish=True)[0] == 0
    for agent in ('devy-1', 'devy-3'):
        from _kit import wake
        assert any(f.startswith(f'{agent}.') and first in open(osp.join(wake.wake_dir(), f), encoding='utf-8').read() for f in os.listdir(wake.wake_dir())), agent
    f = osp.join(dd, f'{first}.json')
    jsonio.write_state(f, {**jsonio.read_json(f), 'usedAt': '2027-01-01T00:00:00Z', 'usedBy': 'opsy-1'}, 2)
    code, out = said('answer', id_=first, answer='yes', no_publish=True)
    assert code == 1 and 'already used' in out and 'decide record' in out
    rec = said('record', gate='other', item='full-suite', question='May the full suite run now?', answer='yes', source='chat', no_publish=True)[1].split('RECORDED ')[1].split()[0]
    f = osp.join(dd, f'{rec}.json')
    base = jsonio.read_json(f)
    from _kit import log
    for word, ok in (('yes', True), ('later', False), ('never', False), ('wait until tonight', False), ('only the bossy tests', False), ('do not run it', False),
                     ('Yes, run it', True), ('yes please', True), ('yes, go ahead', True), ('Yes, run the full suite', True), ('yes, later', False), ('yes, run only bossy', False)):
        r = {**base, 'answer': word}
        jsonio.write_state(f, r, 2)
        log.write_log('decisions-log', 'answered', r)
        assert decide.full_suite_word(rec) == kit_admin.impact_ok_answered(rec) == ok, word


def test_a_record_no_verb_wrote_is_no_word(kit_env, capsys, monkeypatch):
    """A decision file made or changed by hand has no line in the decisions log: decide check takes no yes from it, a no still holds."""
    from _kit import decisions, paths
    dd = paths.kit_path('decisions', create=True)
    chk = lambda i: (decide.decide('check', id_=i, gate='deploy', item='svc-x'), capsys.readouterr().out)
    decide.decide('record', gate='deploy', item='svc-x', question='Deploy svc-x now?', answer='yes', source='chat', no_publish=True)
    i = capsys.readouterr().out.split('RECORDED ')[1].split()[0]
    assert chk(i)[0] == 0
    real = jsonio.read_json(osp.join(dd, f'{i}.json'))
    jsonio.write_state(osp.join(dd, 'dec-forged.json'), {**real, 'id': 'dec-forged'}, 2)
    code, out = chk('dec-forged')
    assert code == 1 and 'does not match the decisions log' in out
    jsonio.write_state(osp.join(dd, f'{i}.json'), {**real, 'item': 'svc-prod'}, 2)
    assert decide.decide('check', id_=i, gate='deploy', item='svc-prod') == 1
    for k, v in (('ask', 'Deploy svc-y now?'), ('question', 'Deploy svc-y now?'), ('files', ['z.java']), ('options', [{'key': 'A', 'label': 'z'}]), ('source', 'rule'), ('branches', ['b']), ('task', 'T-9'), ('list', ['svc-z']), ('commit', 'f' * 40), ('supersedes', 'dec-z'), ('noGate', True), ('kind', 'scope')):
        assert decisions.no_word({**real, k: v}), k   # the words he answered were changed
    jsonio.write_state(osp.join(dd, f'{i}.json'), real, 2)
    decide.decide('record', gate='deploy', item='svc-x', question='Deploy svc-x now?', answer='no', source='chat', no_publish=True)
    n = capsys.readouterr().out.split('RECORDED ')[1].split()[0]
    said_no = jsonio.read_json(osp.join(dd, f'{n}.json'))
    jsonio.write_state(osp.join(dd, f'{n}.json'), {**said_no, 'answer': 'yes'}, 2)   # the log still holds his No
    assert decide.decide('check', gate='deploy', item='svc-x') == 1
    assert decide.decide('check', id_=i, gate='deploy', item='svc-x') == 1   # the older yes by its id
    jsonio.write_state(osp.join(dd, f'{n}.json'), {**said_no, 'answer': 'yes', 'answeredAt': '2030-01-01T00:00:00Z'}, 2)
    assert decide.decide('check', gate='deploy', item='svc-x') == 1   # its time changed too
    capsys.readouterr()
    jsonio.write_state(osp.join(dd, f'{n}.json'), said_no, 2)
    decide.decide('withdraw', id_=n), capsys.readouterr()   # his No taken back: a removed file alone leaves it standing (the log holds it)
    assert chk(i)[0] == 0 and not decisions.no_word(real) and decisions.no_word({**real, 'kind': 'envfix'})
    decide.decide('withdraw', id_=i), capsys.readouterr()
    jsonio.write_state(osp.join(dd, f'{i}.json'), real, 2)   # a yes taken back, its old file put back
    assert chk(i)[0] == 1 and decisions.no_word(real)
    from bossy.lib import kit_admin   # the other readers of a yes
    monkeypatch.setattr(paths, 'main_clone', lambda *a, **k: paths.KIT_DIR)
    monkeypatch.setattr(kit_admin, 'main_path', lambda *a, **k: paths.kit_path(*a))
    decide.decide('record', gate='other', item='full-suite', question='May the full suite run now?', answer='yes', source='chat', no_publish=True)
    w = next(r for r in decisions.records(dd) if r.get('item') == 'full-suite')
    for rec, ok in ((w, True), ({**w, 'kind': 'envfix'}, False), ({**w, 'by': 'owner2'}, False)):
        jsonio.write_state(osp.join(dd, f"{w['id']}.json"), rec, 2)
        assert decide.full_suite_word(w['id']) == kit_admin.impact_ok_answered(w['id']) == ok, rec


def test_the_plan_gate_takes_no_hand_made_yes(plan):
    from _kit import decisions, paths
    dd = paths.kit_path('decisions', create=True)
    decide.decide('answer', id_=outcomes.plan_gate(plan, ask=True)['id'], answer='A: Start')   # the summary's yes
    go = {**plan, 'run': 'wave-y'}
    decide.decide('record', gate='plan', item='wave-y', question='Start wave-y?', answer='go', source='chat', by='owner', no_publish=True)   # a start word
    for a, item in ((plan, 'wave-x plan '), (go, 'wave-y')):
        w = next(r for r in decisions.records(dd) if str(r.get('item')).startswith(item))
        for rec, ok in ((w, True), ({**w, 'kind': 'envfix'}, False), ({**w, 'answeredAt': '2026-12-01T10:00:00'}, False)):
            jsonio.write_state(osp.join(dd, f"{w['id']}.json"), rec, 2)
            assert (outcomes.plan_gate(a)['state'] == 'ok') == ok, rec


def test_a_no_after_the_scope_yes_ends_its_copy(kit_env, capsys):
    """Kit review 2026-12-30: the yes was copied into a second record; a later No, or a withdraw, changed only the first, and the file stayed allowed for 30 days."""
    from _kit import jsonio, paths
    dd = paths.kit_path('decisions', create=True)
    rec = lambda i: jsonio.read_json(osp.join(dd, f'{i}.json')) or {}
    q = 'May f/T-7-x edit a/b.ts?'
    ask = {'kind': 'decision', 'status': 'pending', 'item': 'f/T-7-x', 'agent': 'nobody', 'run': 'r', 'question': q, 'options': [{'key': 'A', 'label': 'Yes'}, {'key': 'B', 'label': 'No, leave it (outside its area)'}]}
    chk = lambda i: decide.decide('check', id_=i, gate='scope', item='f/T-7-x', files='a/b.ts', max_hours=720)
    for n, end in enumerate(('B: No, leave it', 'withdraw')):
        i = f'dec-ask-{n}'
        jsonio.write_state(osp.join(dd, f'{i}.json'), {'id': i, **ask}, 2)
        decide.decide('answer', id_=i, answer='A', source='askuser', no_publish=True)
        copy = rec(i)['scopeId']
        assert chk(copy) == 0 and chk(i) == 0
        capsys.readouterr()
        if end == 'withdraw':
            decide.decide('withdraw', id_=i)
        else:
            decide.decide('answer', id_=i, answer=end, source='askuser', no_publish=True)
        assert copy in capsys.readouterr().out   # the agent holds that id: say that it ended
        assert rec(copy)['status'] == 'withdrawn' and 'scopeId' not in rec(i)
        assert chk(copy) == 1 and chk(i) == 1 and decide.decide('check', gate='scope', item='f/T-7-x', files='a/b.ts', max_hours=720) == 1
        capsys.readouterr()
    i, copy = 'dec-ask-old', 'dec-copy-old'   # written before this rule: the copy is judged by its first record
    jsonio.write_state(osp.join(dd, f'{i}.json'), {'id': i, **ask}, 2)
    decide.decide('answer', id_=i, answer='A', source='askuser', no_publish=True)
    kept = rec(rec(i)['scopeId'])
    decide.decide('answer', id_=i, answer='B: No, leave it', source='askuser', no_publish=True)
    decide._save(dd, {**kept, 'id': copy})
    assert chk(copy) == 1 and i in capsys.readouterr().out


def test_a_later_no_beats_the_linked_scope_word(scope_rec, capsys):
    """A question that only linked an earlier word (-Id names that word): his No to the same file there ends the word for that file."""
    from _kit import jsonio, paths
    did = scope_rec('T-7')
    chk = lambda f: decide.decide('check', id_=did, gate='scope', item='T-7', files=f, max_hours=720)
    assert chk('a/b.ts') == 0
    jsonio.write_state(osp.join(paths.kit_path('decisions'), 'dec-ask-9.json'), {'id': 'dec-ask-9', 'kind': 'decision', 'status': 'pending', 'item': 'T-7', 'gate': 'scope', 'agent': 'nobody', 'run': 'r',
                                                                              'question': 'May T-7 edit a/b.ts?', 'options': []}, 2)
    decide.decide('answer', id_='dec-ask-9', answer='No', source='chat', no_publish=True)
    assert chk('a/b.ts') == 1 and chk('c/d.ts') == 0
