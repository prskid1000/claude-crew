"""process gates (crafty/lib/process_gates.py): steps policy gates, the mergeability wait's backoff. Usage: python -X utf8 kitlib/tests/kit_tests.py --area process-gates. Exit codes: pytest's (0 pass, 1 a test failed)."""


def test_process_gate_reads_steps_policy_gates(monkeypatch):
    """steps.policy.gates.<gate> is read; the old process.gates is no longer."""
    from _kit import config
    from crafty.lib import process_gates as pg
    ly = {'org': {'steps': {'policy': {'gates': {'merge': 'builtin:none-such'}}}, 'process': {'gates': {'merge': 'builtin:old'}}}, 'user': {}, 'machine': {}}
    monkeypatch.setattr(config, 'layers', lambda kit=None: list(ly.items()))
    monkeypatch.setattr(pg, 'get_step', lambda *a, **k: 'block')
    config.reload()   # effective() is cached per process: an earlier test's layers would win
    try:
        assert pg.process_gate('merge')['how'] == 'builtin:none-such'
    finally:
        config.reload()   # the faked layers never leak into the next test


def test_process_gate_takes_a_callers_config():
    """devtools.py's mode, how and builtins win over the config; a hook gets its arguments as written and no callables on stdin."""
    import sys
    from crafty.lib import process_gates as pg
    own = {'mine': {'finish': lambda p: (False, 'gap')}}
    assert pg.process_gate('finish', {}, 'block', 'builtin:mine', own) == {'ok': False, 'why': 'gap', 'how': 'builtin:mine'}
    assert pg.process_gate('finish', {}, 'warn', 'builtin:mine', own)['ok'] and 'no such built-in' in pg.process_gate('merge', {}, 'block', 'builtin:mine', own)['why']
    hook = f'"{sys.executable}" -c "import sys; print(sys.argv[1], sys.stdin.read()); sys.exit(1)" {{task}}'
    r = pg.process_gate('merge', {'task': 'T-1', 'cb': print}, 'block', hook, {})
    assert not r['ok'] and r['why'] == '{task} {"task":"T-1","gate":"merge"}'


def test_wait_backoff_takes_a_datetime_end(monkeypatch):
    """wait_backoff takes the end as a datetime or an epoch float; each sleep stays bounded."""
    import datetime, time
    from crafty.lib import process_gates as pg
    slept = []
    monkeypatch.setattr(time, 'sleep', slept.append)
    monkeypatch.setattr(pg.params, 'num', lambda k, *a, **kw: 300)
    end = time.time() + 5
    pg.wait_backoff({}, 'a', 30, datetime.datetime.fromtimestamp(end))
    pg.wait_backoff({}, 'a', 30, end)
    assert len(slept) == 2 and all(1 <= s <= 6 for s in slept)
