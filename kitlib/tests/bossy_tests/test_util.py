"""util (bossy/lib/util.py): emit into a closed pipe exits 0.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area util. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest


def test_emit_into_a_closed_pipe_exits_0(monkeypatch):
    """emit into a reader that closed the pipe exits 0 without a traceback."""
    import builtins
    from bossy.lib import util
    monkeypatch.setattr(builtins, 'print', lambda *a, **k: (_ for _ in ()).throw(BrokenPipeError()))
    monkeypatch.setattr(util.os, 'dup2', lambda *a: None)
    with pytest.raises(SystemExit) as e:
        util.emit(['a', 'b'])
    assert e.value.code == 0
