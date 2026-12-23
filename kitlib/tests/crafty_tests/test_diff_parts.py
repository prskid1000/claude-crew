"""crafty diff (crafty/lib/diff_parts.py): parts under the cap that together hold every diff line once.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area diff-parts. Exit codes: pytest's (0 pass, 1 a test failed)."""
from crafty.lib import diff_parts as dp


def test_parts_keep_every_line_and_stay_under_the_cap():
    f = lambda name, hunks: f'diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n' + ''.join(f'@@ -{h} +{h} @@\n' + f'+{name} {h}\n' * 20 for h in range(hunks))
    text = f('a.py', 1) + f('b.py', 1) + f('big.py', 12) + f('c.py', 1)
    parts = dp.split_parts(text, 1000)
    assert '\n'.join(x for p in parts for _, _, _, ls in p for x in ls) == text.rstrip('\n')
    assert all(sum(len(x) + 1 for _, _, _, ls in p for x in ls) <= 1000 for p in parts)
    assert [s[0] for s in parts[0]] == ['a.py', 'b.py']   # small files share a part
    later = [s for p in parts for s in p if s[0] == 'big.py' and s[1] > 1]
    assert later and all(s[3][0].startswith('@@') for s in later)   # a long file goes on at a hunk
    assert dp.split_parts('', 1000) == []
    long = dp.split_parts('diff --git a/m.js b/m.js\n+' + 'x' * 9000 + '\n', 1000)
    assert long[-1][-1][3][-1].endswith('[line cut: 9001 characters]')
