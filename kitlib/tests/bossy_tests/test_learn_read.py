"""learn -Read (bossy.lib.learn show_lessons): a headings-only section prints nothing; over the cap, the most-hit lessons + one '(N more' line.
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
