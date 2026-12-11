"""learn -Fixed -Ref (bossy.lib.learn): marks signals fixed, learny prep lists the unfixed friction / failure rest; a fixed text seen again is a regression.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area learn-signals. Exit codes: pytest's (0 pass, 1 a test failed)."""


def test_fixed_ref_marks_signals_and_tidy_lists_the_rest(kit_env):
    from bossy.lib import learn, outcomes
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
