"""learn -Fixed -Ref (bossy.lib.learn): marks signals fixed, learny prep lists the unfixed friction / failure rest; a fixed text seen again is a regression.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area learn-signals. Exit codes: pytest's (0 pass, 1 a test failed)."""


def test_fixed_ref_marks_signals_and_tidy_lists_the_rest(kit_env, monkeypatch, capsys):
    from bossy.lib import learn, outcomes
    assert learn.learn(skill='watchy', kind='surprise', text='x') == 2 and '-Kind friction' in capsys.readouterr().out   # a guessed kind names the real one
    tick = iter(range(1, 1000))   # distinct stamps: wall-clock signals can land in one millisecond
    monkeypatch.setattr(learn.log, 'kit_stamp', lambda *a, **k: f'2026-12-05T10:00:00.{next(tick):03d}Z')
    f = learn.paths.kit_path('signals', create=True)
    for k, t in (('friction', 'land slot lapsed while waiting'), ('failure', 'wt lease crashed on a new branch'), ('win', 'fast land')):
        learn.learn(skill='kitty', kind=k, text=t)
    assert learn.learn(skill='kitty', fixed='slot lapsed', ref='abc123') == 0
    assert learn.learn(skill='kitty', fixed='slot lapsed', ref='abc123') == 1   # already fixed: nothing open holds it
    sig = learn._signals(f)
    left = outcomes.unfixed_signals([s for s in sig if s.get('kind') != 'retired'], sig)
    assert [s['text'] for s in left] == ['wt lease crashed on a new branch'], left
    assert outcomes.regressions([s for s in sig if s.get('kind') != 'retired'], sig) == []   # its own pre-fix signal is no regression
    learn.learn(skill='kitty', kind='friction', text='land slot lapsed while waiting again')
    sig = learn._signals(f)
    assert len(outcomes.regressions([s for s in sig if s.get('text', '').endswith('again')], sig)) == 1
    learn.learn(skill='kitty', kind='friction', text='wt lease crashed')
    assert learn.learn(skill='kitty', fixed='crashed', ref='def456') == 1   # two open signals hold it: listed, none retired
    assert len(learn._signals(f)) == len(sig) + 1
    assert learn.learn(skill='kitty', fixed='wt lease crashed', ref='def456') == 0   # the exact text wins over the longer one
    assert [s['text'] for s in learn._signals(f)[-1:]] == ['wt lease crashed']
    # retro due: a few signals are not enough alone; learny.dueSteps failed steps or a finished run with one are
    st = lambda n: [{'steps': [{'result': 'fail', 'at': '2026-12-05T10:00'}] * n}]
    assert outcomes.retro_due(runs=st(9)) is None and outcomes.retro_due(run_finished=True, runs=[])
    assert '10 failed step(s)' in outcomes.retro_due(runs=st(10))


def test_ledger_groups_judged_fixed_and_reopened(kit_env):
    """Differently worded signals naming one path (a step's deviation too) form one group; the ledger keeps it open
    until learny done -Judged names it, learn -Fixed <g-id> fixes it, a later hit reopens it."""
    from bossy.lib import learn, outcomes
    t = lambda h: outcomes._at(f'2026-12-05T{h}:00Z')
    runs = [{'run': 't-1', 'steps': [{'role': 'checky', 'label': 'close:T1', 'at': '2026-12-05T10:00', 'dev': ['D:/k/skills/tool/tool.py missing -> ran kitlib/tool/tool.py']}]}]
    sig = [{'skill': 'kitty', 'text': f'{w} skills\\tool\\tool.py'} for w in ('old path in', 'prompt names', 'not found:', 'stale')] + outcomes.step_deviations(runs)
    g = outcomes.signal_groups(sig + [{'skill': 'kitty', 'text': 'land slot lapsed'}], [], 0.3)
    assert [x['n'] for x in g] == [5, 1] and g[0]['key'] == 'skills/tool/tool.py' and g[0]['skill'] == 'kitty,checky' and outcomes.signal_key('bossy.py learn -Show') == 'bossy.py learn'
    assert (g[0]['agents'], g[0]['runs']) == (2, 1)   # its queue weight: hits x agents x runs (a deviation's run from its ref)
    it = [{'src': 'signal', 'key': g[0]['key'], 'sig': g[0]['text'], 'n': 5}, {'src': 'deny', 'key': 'x', 'sig': 'x', 'n': 1}]
    rows = outcomes.ledger_merge(it, t(10))
    a, b = it[0]['id'], it[1]['id']
    assert {r['status'] for r in rows.values()} == {'open'} and a == outcomes.ledger_id('signal', 'skills/tool/tool.py')
    rj = learn.paths.kit_path('retros', create=True) + '/r-1.json'
    learn.jsonio.write_atomic(rj, f'{{"proposed": [{{"proposal": "fix the path [{a}]", "edit": "e"}}], "rejected": []}}')
    assert outcomes.run_learny('done', at='2026-12-05T10:00Z', judged=f'{rj},{rj[:-5]}-bossy.json', prep_run='r-1') == 0   # an area judge's file missing
    assert outcomes.ledger_read()[a]['verdict'] == 'fix' and outcomes.ledger_read()[b]['status'] == 'open'   # unjudged: stays open
    since = outcomes.retro_since()   # an area report missing alone stamps: its groups stay open in the ledger
    assert since > outcomes.MIN and outcomes.run_learny('done', at='2026-12-06T10:00Z', judged=f'{rj[:-5]}-gone.json,{rj}') == 0
    assert outcomes.retro_since() == since   # the kit judge's report missing: no stamp, its lines come back
    q, dropped = outcomes.route_queue(['# h', '', '## S (2)', f'- [{a}] judged', f'- [{b}] open', '', '## T (1)', f'- [{a}] again'], outcomes.ledger_read())
    assert (q, dropped) == (['# h', '', '## S (2)', f'- [{b}] open'], 2)   # a judged group is not queued again; an emptied section drops
    learn.jsonio.write_atomic(f'{rj[:-5]}-bossy.json', f'{{"rejected": [{{"signal": "[{b}]", "why": "w"}}]}}')
    assert outcomes.run_learny('done', at='2026-12-05T10:00Z', judged=f'{rj},{rj[:-5]}-bossy.json') == 0 and outcomes.ledger_read()[b]['verdict'] == 'reject'
    assert outcomes.retro_since() > outcomes.MIN   # every report there: stamped
    assert learn.learn(fixed=a, ref='abc123') == 0 and outcomes.ledger_read()[a]['status'] == 'fixed' and learn.learn(fixed='g-00000000', ref='x') == 1
    assert outcomes.run_learny('done', at='2026-12-05T10:00Z', judged=rj) == 0 and outcomes.ledger_read()[a]['ref'] == 'fixed abc123'   # Close after Land keeps a shipped fix
    later = outcomes.util.now() + outcomes.datetime.timedelta(minutes=1)
    assert outcomes.ledger_merge([dict(it[0], at='2026-12-05T11:00:00Z')], later)[a]['status'] == 'fixed'   # a hit from before the fix: no regression
    assert outcomes.ledger_merge(it[:1], later)[a]['again'] == 'fixed abc123'   # hit after its fix: open again
