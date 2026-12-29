"""_kit.cli after the skeleton review: string annotations, Optional, comma lists, printed returns, ON_ERROR, *args-only verbs,
former-shell flag names and the ' Usage:' suffix of a binding error; machine_level refuses other levels.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area cli. Exit codes: pytest's (0 pass, 1 a test failed)."""
from __future__ import annotations

from typing import Literal, Optional

import pytest

from _kit import cli


def verb_a(sub: Literal['join', 'show'] = '', *, count: Optional[int] = None, mrs: list | None = None, auto_fix: bool = False):
    return [f'{sub}|{count!r}|{mrs!r}|{auto_fix}']


def test_cli_string_annotations_optional_lists_and_print(capsys):
    assert cli.run_verb('x.py', 'a', verb_a, ['JOIN', '-Count', '3', '-Mrs', 'a,b', 'c', '-AutoFix']) == 0
    assert capsys.readouterr().out == "join|3|['a', 'b', 'c']|True\n"
    assert cli.run_verb('x.py', 'a', verb_a, ['-Count', 'x']) == 2
    assert "parameter 'Count'" in capsys.readouterr().err
    assert cli.flag('auto_fix') == 'AutoFix' and cli.flag('run_') == 'Run'


def test_cli_varargs_on_error_and_usage_line(capsys, monkeypatch):
    def shells(*rest):
        return ' '.join(rest)
    assert cli.run_verb('x.py', 'shells', shells, ['-Any', 'thing']) == 0 and capsys.readouterr().out == '-Any thing\n'
    seen = []
    monkeypatch.setattr(cli, 'ON_ERROR', seen.append)

    def boom():
        raise RuntimeError('bad')
    assert cli.run_verb('x.py', 'boom', boom, []) == 1 and isinstance(seen[0], RuntimeError)
    assert 'boom FAILED: RuntimeError: bad' in capsys.readouterr().err

    def need(sub: Literal['go', 'stop'], *, agent):
        return 0
    assert cli.run_verb('x.py', 'need', need, [], usage='x.py <verb>\n  need go|stop -Agent <a>  does it\n') == 2
    err = capsys.readouterr().err
    assert 'missing -Sub, -Agent. Verbs: go, stop. Usage: need go|stop -Agent <a>  does it' in err


def test_closed_stdout_reader_is_no_crash_other_oserror_is(capsys, monkeypatch):
    import types
    def cut():
        raise BrokenPipeError(32, 'Broken pipe')

    def stamp():
        raise OSError(22, 'Invalid argument')   # e.g. astimezone of a pre-epoch stamp: stdout still writes
    assert cli.run_verb('x.py', 'cut', cut, []) == 1 and 'cut FAILED: BrokenPipeError' in capsys.readouterr().err   # stdout still writes: a real failure
    assert cli.run_verb('x.py', 'stamp', stamp, []) == 1 and 'stamp FAILED: OSError' in capsys.readouterr().err
    with monkeypatch.context() as m:
        m.setattr(cli.sys, 'stdout', types.SimpleNamespace(flush=lambda: None, fileno=lambda: -1))   # empty buffer: the flush passes
        for e in (OSError(22, 'Invalid argument'), BrokenPipeError(32, 'Broken pipe')):
            assert cli.pipe_closed(e, printing=True) and not cli.pipe_closed(e)
        assert not cli.pipe_closed(OSError(28, 'No space left'), printing=True)
        def gone(*a, **k):
            raise OSError(22, 'Invalid argument')
        m.setattr(cli, 'print', gone, raising=False)
        assert cli.run_verb('x.py', 'rows', lambda: ['a', 'b'], []) == 0
    monkeypatch.setattr(cli.sys, 'stdout', types.SimpleNamespace(flush=lambda: (_ for _ in ()).throw(OSError(22, 'Invalid argument')), fileno=lambda: -1))   # the reader is gone
    rows = []
    monkeypatch.setattr(cli.log, 'write_log', lambda *a: rows.append(a))
    assert cli.run_verb('x.py', 'cut', cut, []) == 0
    assert [r[2] for r in rows if r[1] == 'end'][-1].get('error') is None


def test_dispatch_help_lists_verbs_only_when_usage_names_none(capsys):
    verbs = {'go': 'm:f', 'old': 'pending:a'}
    assert cli.dispatch('x.py', verbs, ['--help'], 'x.py: does it\n\ngo on reading\n') == 0
    assert capsys.readouterr().out.endswith('Verbs: go\n')   # pending verbs left out; a prose line is no verb line
    cli.dispatch('x.py', verbs, ['--help'], 'x.py: does it\n  go -A\n')
    assert 'Verbs:' not in capsys.readouterr().out
    for h in ('-Help', '-H', 'HELP'):
        assert cli.dispatch('x.py', verbs, [h], 'x.py: does it\n  go -A\n') == 0
    for h in ('-Help', '-H'):   # help in any case, never 'unknown parameter'
        assert cli.run_verb('x.py', 'a', verb_a, [h]) == 0


def test_machine_level_refuses_other_levels():
    from _kit import cli
    cli.machine_level('', 'log')
    cli.machine_level('Machine', 'artefact')
    with pytest.raises(cli.Stop) as x:
        cli.machine_level('org', 'log')
    assert x.value.code == 2 and 'machine only' in x.value.msg

def test_a_changing_verb_without_a_preview_refuses_dry_run(kit_env, monkeypatch):
    """Refused before the verb's first step; one with a preview, or that only reads, goes on."""
    from bossy.lib import learny
    from crafty.lib import wt
    from envy.lib import verbs
    from pokey.lib import seat
    ran = []

    def first_step(*a, **k):
        ran.append(1)
        raise cli.Stop('it went on')
    for mod, name in ((wt, 'SimpleNamespace'), (seat, 'Seats'), (verbs, '_localenv'), *((learny, f) for f in ('learny_done', 'learny_part', 'learny_ship', 'retro_since'))):
        monkeypatch.setattr(mod, name, first_step)
    table = [(learny.run_learny, 'part ship', 'prep done', {}), (wt.wt, 'new sync commit push release remove', 'lease pool sweep', {}), (seat.seat, 'acquire release', 'cleanup status', {}),
             (verbs.localenv, 'mark seed teardown deploy drop refresh use release up unhold restart down promote task sql dbtemp priority', 'restore lanes cleanup tenant status', {}),
             (verbs.localenv, '', 'drop', {'stale': True}), (verbs.localenv, 'doctor', '', {'fix': True}), (verbs.localenv, '', 'doctor', {})]
    for fn, refused, goes_on, more in table:
        for action in (refused + ' ' + goes_on).split():
            ran.clear()
            with pytest.raises(cli.Stop) as e:
                fn(action, dry_run=True, **more)
            assert (e.value.code, 'nothing changed' in e.value.msg, bool(ran)) == ((2, True, False) if action in refused.split() else (2, False, True)), (fn.__name__, action)
