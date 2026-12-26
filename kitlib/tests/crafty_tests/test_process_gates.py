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


CONTRACTS = """| Field | Producer | Consumers | Merge / deploy order |
|---|---|---|---|
| POST /pay | pay-api | cart, cart-docs | api first |
| logo | logo | cart | independent |
| banner | cart | logo | after logo |
"""


def test_stated_order_reads_args_contracts_and_the_brief():
    """The merge order: dependsOn, producer before consumers in a contracts row (never an 'independent' one), a 'Merge:' line, 'merges after'; no cycle."""
    from crafty.lib.process_gates import stated_order as so
    ids = ['cart', 'cart-docs', 'pay-api', 'logo', 'signup']
    assert so(ids, {'cart': ['signup', 'elsewhere']}, {}) == {'cart': ['signup'], 'cart-docs': [], 'pay-api': [], 'logo': [], 'signup': []}
    assert so(ids, {}, {}, '', CONTRACTS) == {'cart': ['pay-api', 'logo'], 'cart-docs': ['pay-api'], 'pay-api': [], 'logo': [], 'signup': []}
    assert so(ids, {}, {}, '**Merge order:** `signup`, then pay-api, logo; then cart.\nThe rest is free.') == \
        {'cart': ['signup', 'pay-api', 'logo'], 'cart-docs': [], 'pay-api': ['signup'], 'logo': ['signup'], 'signup': []}
    assert so(ids, {}, {'cart': 'reads the new field; merges after pay-api'})['cart'] == ['pay-api']
    assert so(ids, {'pay-api': ['cart']}, {}, 'cart merges after pay-api')['cart'] == []   # the args said the other way round first
    assert so(ids, {}, {}, 'Merge conflicts: see pay-api. The cart page shows a logo.') == {i: [] for i in ids}
    assert so([], {}, {}, 'Merge: a, then b') == {}
    row = '| Field | Producer | Consumers | Merge / deploy order |\n|---|---|---|---|\n| x | pay-api | cart | {} |\n'
    for cell, want in (('cart first', 0), ('consumer first, then producer', 0), ('cart before pay-api', 0), ('cart, then pay-api', 0), ('pay-api first', 1), ('producer, then consumers', 1), ('', 1), ('any order', None),
                       ('Merge: cart, then pay-api', 0), ('cart can go first', None), ('not cart first', None), ('api first', 1),
                       ('pay-api merges first, cart reads it', 1), ('pay-api, then cart once green', 1), ('pay-api must be live before cart deploys', 1)):
        o = so(ids, {}, {}, '', row.format(cell))   # a removal needs its consumer first: the cell's words, not the default
        assert (o['cart'], o['pay-api']) == (([], []) if want is None else (['pay-api'], []) if want else ([], ['cart'])), cell
    o = so(ids, {}, {}, 'Start: all at once, logo when\nsignup is merged. Merge: signup, then logo, pay-api, then cart; inside an\narea the api first.')   # mid-paragraph
    assert o == {'cart': ['signup', 'logo', 'pay-api'], 'cart-docs': [], 'pay-api': ['signup'], 'logo': ['signup'], 'signup': []}
    o = so(ids, {'cart': ['pay-api']}, {}, '', row.format('pay-api before cart').replace('| cart |', '| cart, cart-docs |'))   # a known edge never drops the row's second consumer
    assert (o['cart'], o['cart-docs']) == (['pay-api'], ['pay-api'])
    assert so(ids, {}, {}, '* **Merge:** pay-api, then cart\n* logo describes signup') == {**{i: [] for i in ids}, 'cart': ['pay-api']}
    for text, note in (('Merge: cart not before pay-api.', ''), ('Merge: any order; cart is tested before pay-api', ''), ('', 'after pay-api merge conflicts were seen, rebase'),
                       ('Ask before merge: the cart owner checks logo, then the pay-api team deploys.', '')):   # prose is no order
        assert so(ids, {}, {'cart': note}, text) == {i: [] for i in ids}, text or note
    o = so(ids, {}, {}, '- Merge: pay-api (new field), then cart\n- logo describes the db\n- merge order: logo first, then signup, cart-docs last')
    assert o == {'cart': ['pay-api'], 'cart-docs': ['logo', 'signup'], 'pay-api': [], 'logo': [], 'signup': ['logo']}


def test_stated_run_follows_the_runs_own_record(kit_env, monkeypatch, tmp_path):
    """The areas, their tasks and the order come from the run's records: its brief and contracts file, resumed areas included, a spike left out;
    each area's own task counts, the subtask a run made for it (areaTasks, whichever record has it) beats that."""
    import json
    from bossy.lib import outcomes
    from crafty.lib import process_gates as pg
    monkeypatch.setattr(outcomes, 'tracked_ids', lambda: [])
    monkeypatch.setattr(outcomes, 'agent_tasks', lambda a, known: [a['task']] if a.get('task') else [])
    brief = tmp_path / 'wave.md'
    brief.write_text('Merge: spike, then pay-api, then cart.', encoding='utf-8')
    (tmp_path / 'wave.contracts.md').write_text(CONTRACTS, encoding='utf-8')
    rec = tmp_path / 'launches'
    rec.mkdir()
    ag = [{'id': 'cart'}, {'id': 'pay-api'}, {'id': 'logo'}, {'id': 'spike', 'kind': 'spike'}]
    own = [{'id': 'web', 'task': 'S1', 'dependsOn': ['api']}, {'id': 'api', 'task': 'S2'}]
    for n, r in {'r1': {'areaTasks': {'cart': 'T1', 'pay-api': 'T2', 'logo': 'T3', 'spike': 'T4'}, 'args': {'brief': str(brief), 'task': 'P1', 'agents': ag}},
                 'r2': {'args': {'brief': str(brief), 'task': 'P1', 'agents': ag[:1]}},   # its copy or a resumed run: no areaTasks
                 'r3': {'areaTasks': {'x': 'T9'}, 'args': 'cut'},
                 'r4': {'args': {'brief': str(tmp_path / 'gone.md'), 'agents': own}}}.items():   # a task per area: no areaTasks at all
        (rec / f'{n}.json').write_text(json.dumps(r), encoding='utf-8')
    monkeypatch.setattr(pg.paths, 'kit_path', lambda n, *a, **k: str(tmp_path / n))
    b, tasks, order = pg.stated_run('T1')
    assert b == str(brief) and tasks == {'cart': ['T1'], 'pay-api': ['T2'], 'logo': ['T3'], 'spike': ['T4']}
    assert order == {'cart': ['pay-api', 'logo'], 'pay-api': [], 'logo': []}
    assert pg.stated_run('S1')[1:] == ({'web': ['S1'], 'api': ['S2']}, {'web': ['api'], 'api': []})
    assert pg.stated_run('T9') == pg.stated_run('') == ('', {}, {})
