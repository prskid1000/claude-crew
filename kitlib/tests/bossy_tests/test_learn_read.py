"""learn -Read (bossy.lib.learn show_lessons): a headings-only section prints nothing; over the cap, the most-hit lessons + one '(N more' line;
a live-clone lesson waits in lessons-pending (shown) until -Fold writes it from a worktree; -Fixed -Ref marks signals fixed, tidy prep lists the unfixed friction / failure rest.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area learn-read. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os.path as osp


def _lessons(kit, body):
    with open(osp.join(kit, 'LESSONS.md'), 'w', encoding='utf-8') as fh:
        fh.write('# Lessons\n\n' + body)


def test_headings_only_prints_nothing(kit_env):
    from bossy.lib import learn
    _lessons(kit_env, '## kitty\n### Project: x\n\n## devy\n- a lesson (2x)\n')
    assert learn.show_lessons('kitty', max_=5) == []


def test_cap_keeps_most_hit(kit_env):
    from bossy.lib import learn
    _lessons(kit_env, '## kitty\n' + ''.join(f'- lesson {i} ({i}x)\n' for i in range(1, 8)))
    out = learn.show_lessons('kitty', max_=5)
    assert len(out) == 1, out
    lines = out[0].split('\n')
    assert lines[0] == '## kitty' and [x for x in lines if x.startswith('- ')] == [f'- lesson {i} ({i}x)' for i in range(3, 8)], lines
    assert lines[-1] == '(2 more, fewest hits: learn -Read -Skill kitty -Max 99)', lines


def test_live_clone_lesson_waits_pending_then_folds(kit_env, monkeypatch):
    from bossy.lib import learn
    _lessons(kit_env, '## kitty\n- old -> keep (why) (2x)\n')
    sig = osp.join(kit_env, 'sig.jsonl')
    assert learn._admin(sig, 'kitty', 'new -> do it (cost)', '', '', '', '', 40) == 0
    assert 'new -> do' not in open(osp.join(kit_env, 'LESSONS.md'), encoding='utf-8').read()   # the live clone stays clean
    assert any('- new -> do it (cost)' in x and 'pending' in x for x in learn.show_lessons('kitty', max_=5))
    assert learn._fold(sig) == 2   # never folds into the live clone
    monkeypatch.setattr(learn.paths, 'main_clone', lambda kit=None: kit_env)
    with open(osp.join(kit_env, '.git'), 'w', encoding='utf-8') as fh:
        fh.write('gitdir: x\n')   # a worktree checkout
    assert learn._fold(sig) == 0 and learn._fold(sig) == 0 and len(learn.pending()) == 1   # stays pending until origin/main has it
    assert open(osp.join(kit_env, 'LESSONS.md'), encoding='utf-8').read().count('- new -> do it (cost)') == 1   # a rerun adds no duplicate
    assert not any('pending' in x for x in learn.show_lessons('kitty', max_=5))   # in LESSONS.md now: shown once, from there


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
