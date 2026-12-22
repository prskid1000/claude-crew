"""practice (plan P3, P4): the miner (agents' observed notes as evidence), probes, the daily batched ask, apply, the rejected memory.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area practice. Exit codes: pytest's (0 pass, 1 a test failed)."""
import time


def _turns(pc, rows):
    for day, text in rows:
        pc.append('events', {**pc.turn_row(text), 'at': f'2026-12-{day}T09:00:00.000Z'})


def _now():
    from _kit import clock
    return clock.parse('2026-12-14T10:00:00Z').timestamp()


def test_mine_needs_repeats_on_two_days_and_keeps_the_when(kit_env):
    """Status asks on 2+ days -> a status-push candidate; one instruction on 3 days -> chat with its `when`; the same count in one day: none;
    a person's hand merges on 3 days (org) and a redo of the kit's on 2 (kit) -> their candidates."""
    from bossy.lib import practice, practice_capture as pc
    _turns(pc, [(11, 'progress?'), (12, 'any progress?'), (13, 'status of the tasks?'),
                (11, 'urgent client bug: raise the MR first, a human tester checks it'), (12, 'urgent client bug, MR first then human tester'),
                (13, 'client bug urgent: MR first and human tester please'),
                (13, 'rename the dashboard tiles'), (13, 'rename the dashboard tiles now'), (13, 'rename dashboard tiles again')])
    for day, redo in ((11, None), (12, None), (13, None), (12, True), (13, True), (13, True)):
        pc.append('world', {'at': f'2026-12-{day}T08:00:00Z', 'k': 'merge', 'id': f'web!{day}{int(bool(redo))}', 'redo': redo})
    c = {x['kind'] + ':' + x['scope']: x for x in practice.mine(_now(), least=3, topic=0.3)}
    assert c['status:user']['n'] == 3 and c['status:user']['roles'] == ['bossy'], c
    chat = c['chat:user']
    assert chat['when'] == ['bug', 'client', 'urgent'] and chat['days'] == 3 and {'devy', 'checky'} <= set(chat['roles']), chat
    assert 'dashboard' not in str(c)   # one day only
    assert c['person:org']['n'] == 3 and c['person:kit']['n'] == 3 and 'redid' in c['person:kit']['text'], c
    _turns(pc, [(13, 'urgent client bug: MR first, human tester')])   # more repeats never make its own words generic
    from bossy.lib import learn   # plan C4: an agent's observed note backs a candidate, never makes one alone
    learn.learn(skill='devy', kind='observed', text='the owner merged the MR first, then a human tester checked it')
    learn.learn(skill='opsy', kind='observed', text='a colleague restarts the api lane every morning')
    learn.learn(skill='devy', kind='observed', text='a colleague pushes tags by hand, the kit could offer it')   # the template's words back nothing
    got = practice.mine(_now(), least=3, topic=0.3)
    chat = next(x for x in got if x['kind'] == 'chat')
    assert chat['n'] == 4 and chat['obs'] == 1 and chat['ev'][-1].startswith('devy saw: the owner merged') and 'lane' not in str(got), chat
    assert not any(x.get('obs') for x in got if x['kind'] == 'person') and not [s for s in learn._signals(learn.paths.kit_path('signals')) if s.get('kind') == 'observed']


def test_backfill_takes_owner_turns_once(kit_env, tmp_path):
    """Transcripts -> owner turns before the first stored event; a workflow session, a tool result, a sidechain and injected text are no
    owner turn; a marker row makes the next call a no-op."""
    import json
    from bossy.lib import practice, practice_capture as pc
    pc.append('events', {'at': '2026-12-13T00:00:00Z', 't': ['instruction'], 'x': 'live turn'})
    line = lambda text, **x: json.dumps({'type': 'user', 'timestamp': '2026-12-12T09:00:00Z', 'message': {'content': text}, **x}, separators=(',', ':'))   # compact, as the harness writes
    (tmp_path / 'own.jsonl').write_text('\n'.join([line('<command-name>x</command-name>'), line('merge web first, password=hunter2x'),
                                                  line([{'type': 'tool_result', 'content': 'out'}]), line('agent', isSidechain=True)]), encoding='utf-8')
    (tmp_path / 'wf.jsonl').write_text(line('[Workflow harness] step 1'), encoding='utf-8')
    assert practice.backfill(_now(), [str(tmp_path)]) == 1 and practice.backfill(_now(), [str(tmp_path)]) is None
    got = [r for r in pc.read('events') if r.get('b') == 1 and 'x' in r]
    assert [r['x'] for r in got] == ['merge web first, password=[redacted]'] and got[0]['at'].startswith('2026-12-12'), got


def test_probe_sets_the_mode_only_when_no_target_agrees(monkeypatch):
    from bossy.lib import deploy_schedule, practice
    monkeypatch.setattr(deploy_schedule, 'patterns', lambda t: (_ for _ in ()).throw(OSError('host down')) if t == 'x' else [{'state': 'agrees', 'line': 'PATTERN'}])
    assert [(p['target'], p['state']) for p in practice.probes(['x', 'y'])] == [('x', 'too little data'), ('y', 'agrees')]
    d = {'probe': 'deploy shape', 'state': 'differs', 'seen': 'producer first', 'mode': 'parallel', 'offsets': [20, 25, 30], 'counts': {'producer first': 3}}
    one = practice.probe_cands([dict(d, target='a')])
    assert one[0]['setting'] == {'key': 'deploy.schedule.mode', 'value': 'auto'}, one
    two = practice.probe_cands([dict(d, target='a'), {'probe': 'deploy shape', 'target': 'b', 'state': 'agrees', 'seen': 'together', 'mode': 'parallel'}])
    assert len(two) == 1 and 'setting' not in two[0] and 'Deploys to a start producer first' in two[0]['text'], two


def test_prep_counts_candidates_and_probes_and_writes_only_when_not_dry(kit_env, monkeypatch):
    """prep -> (count line, detail lines): a dry run mines and probes only; a real one backfills, applies, proposes and keeps the probes."""
    import json, os
    from bossy.lib import practice
    cand = {'kind': 'chat', 'n': 3, 'days': 2, 'scope': 'user', 'roles': ['devy'], 'when': ['bug'], 'text': 'MR first'}
    monkeypatch.setattr(practice, 'mine', lambda now=None, least=None, topic=None: [dict(cand)])
    monkeypatch.setattr(practice, 'probes', lambda targets: [{'target': 'staging', 'state': 'agrees', 'line': 'PATTERN staging', 'extra': 1}])
    monkeypatch.setattr(practice, 'probe_cands', lambda pr: [])
    called = []
    for fn, ret in (('backfill', 2), ('apply', ['pr-1: user/n1 (start)']), ('propose', (['c1'], ['pr-0']))):
        monkeypatch.setattr(practice, fn, lambda *a, fn=fn, ret=ret: called.append(fn) or ret)
    head, det = practice.prep(dry_run=True)
    assert head.endswith('0 new to the ask, 0 proposed, 0 approved, 0 rejected; probes staging agrees') and not called
    assert det == ['chat 3x/2d [user; devy; when bug] MR first', 'PATTERN staging'] and not os.path.exists(practice._probe_file())
    head, det = practice.prep()
    assert called == ['backfill', 'apply', 'propose'] and ' (2 backfilled)' in head and '1 new to the ask' in head
    assert det[0].startswith('WATCH practice drift pr-0') and det[-1] == 'applied pr-1: user/n1 (start)'
    assert json.load(open(practice._probe_file(), encoding='utf-8')) == [{'target': 'staging', 'state': 'agrees', 'seen': None, 'expect': None, 'mode': None, 'counts': None, 'offsets': None}]


def test_propose_once_a_day_answer_edit_reject_apply_and_drift(kit_env):
    """At most ASK_MAX new a day, none again the same day; the owner's answer approves (with an edit) or rejects; approved -> a note the
    role loads at step 0; rejected -> never proposed again; an applied rule corrected twice later -> proposed again."""
    from _kit import notes
    from bossy.lib import outcomes, practice
    cands = [{'kind': 'chat', 'key': f'chat:k{i}', 'text': f'Post the MR link {w} in every reply', 'n': 3, 'days': 2, 'scope': 'user', 'roles': ['devy'],
              'when': [], 'words': [w + 'alpha', w + 'bravo', w + 'delta'], 'ev': []} for i, w in enumerate(('first', 'only', 'always', 'twice', 'once', 'never'))]
    added, back = practice.propose(cands)
    assert len(added) == practice.ASK_MAX and back == []
    assert practice.propose(cands[5:]) == ([], [])   # the same day: nothing new
    rs = [r for r in outcomes.read_standing_rules() if r.get('gate') == 'practice']
    for r in rs:
        r['askId'] = 'd-1'
    outcomes.save_standing_rules(rs)
    keep, drop = rs[0]['id'], rs[1]['id']
    out = outcomes.set_standing_rule_answer('d-1', f'C: {keep} = "Post the MR link in every reply"', 'owner')
    st = {r['id']: r for r in outcomes.read_standing_rules()}
    assert st[keep]['status'] == 'approved' and st[drop]['status'] == 'rejected', st
    assert st[keep]['applied'].startswith('user/') and st[keep]['loaded'] is True and out and keep in out[0], (st[keep], out)
    assert '[' + st[keep]['applied'].split('/')[1].split(' ')[0] + ']' in notes.start_text(['devy'])
    added, _ = practice.propose(cands[:2], now=time.time() + 86400)   # the next day
    assert added == []   # approved and rejected ones never come back
    from bossy.lib import practice_capture as pc
    for day in (12, 13):
        pc.append('events', {'at': f'2099-12-{day}T09:00:00Z', 't': ['correction'], 'x': 'no, firstalpha firstbravo firstdelta is wrong'})
    _, back = practice.propose([])
    assert back == [keep] and next(r for r in outcomes.read_standing_rules() if r['id'] == keep)['text'].startswith('Still right? ')
    rs = outcomes.read_standing_rules()
    for r in rs:
        r['askId'] = 'd-2' if r['id'] == keep else r.get('askId')
    outcomes.save_standing_rules(rs)
    nid = st[keep]['applied'].split('/')[1].split(' ')[0]
    outcomes.set_standing_rule_answer('d-2', 'B: approve none', 'owner')   # no on the recheck: its note goes
    assert notes.get(nid) is None and f'[{nid}]' not in notes.start_text(['devy'])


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
