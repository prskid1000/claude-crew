"""util (bossy/lib/util.py): the short MR ref; emit into a closed pipe exits 0.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area util. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest


@pytest.mark.parametrize('ref, want', [
    ('https://git.example.com/grp/sub/app/-/merge_requests/7#note_1', 'app!7'), ('HTTPS://git.example.com/grp/app/pull/7', 'app!7'),
    ('https://git.example.com/org/proj/_git/app/pullrequest/7', 'app!7'), (' grp/app!7 ', 'app!7'), ('app!7', 'app!7'),
    ('https://git.example.com/-/project/3/merge_requests/7', 'https://git.example.com/-/project/3/merge_requests/7'), (None, '')])
def test_mr_ref_is_the_short_form(ref, want):
    from bossy.lib import util
    assert util.mr_ref(ref) == want


def test_emit_into_a_closed_pipe_exits_0(monkeypatch):
    """emit into a reader that closed the pipe exits 0 without a traceback."""
    import builtins
    from bossy.lib import util
    monkeypatch.setattr(builtins, 'print', lambda *a, **k: (_ for _ in ()).throw(BrokenPipeError()))
    monkeypatch.setattr(util.os, 'dup2', lambda *a: None)
    with pytest.raises(SystemExit) as e:
        util.emit(['a', 'b'])
    assert e.value.code == 0
