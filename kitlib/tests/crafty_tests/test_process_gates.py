"""process gates (crafty/lib/process_gates.py): steps policy gates, the mergeability wait's backoff, raw merges held. Usage: python -X utf8 kitlib/tests/kit_tests.py --area process-gates. Exit codes: pytest's (0 pass, 1 a test failed)."""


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


def test_merge_into_a_live_deploy_branch_needs_the_owners_word(kit_conf, monkeypatch):
    """A branch that deploys production / critical: host mr.merge raises HELD without decide check's merge word on that MR; staging, main and a deploy MR pass."""
    import types
    import pytest
    from _kit import host, proc, stops
    from crafty.lib import process_gates as pg
    kit_conf({'deploy': {'productionPattern': '(?i)prod|critical'}, 'repos': [{'name': 'api', 'target': 'main', 'deploys': [
        {'target': t, 'branch': f'{t}/b'} for t in ('staging', 'critical', 'production')]}, {'name': 'lib'}]})
    assert pg.live_targets('grp/api') == ['critical', 'production'] and pg.live_targets('grp/api', 'staging/b') == [] == pg.live_targets('lib')
    for url in ('git@h:grp/api.git', 'https://h/grp/api.git', 'grp%2Fapi.git'):   # glab -R takes a URL too
        assert pg.live_targets(url) == ['critical', 'production'], url
    asked, word, target = [], [1], ['critical/b']
    monkeypatch.setattr(proc, 'run_exe', lambda exe, args, **k: asked.append(args[3:]) or types.SimpleNamespace(code=word[0]))
    monkeypatch.setattr(host, 'invoke', lambda verb, a=None, **k: {'target_branch': target[0]})
    merge = lambda **more: pg.assert_merge_allowed({'repo': 'grp/api', 'n': '7', 'sha': 'abc1234', **more})
    for target[0] in ('critical/b', ''):   # an unreadable target never passes
        with pytest.raises(stops.Stopped, match='HELD api!7'):
            merge()
    assert asked == [['decide', 'check', '-Gate', 'merge', '-Mrs', 'api!7', '-Commit', 'abc1234']]
    merge(deployMr=True)
    for target[0] in ('staging/b', 'main'):
        merge()
    word[0], target[0] = 0, 'production/b'
    merge()
    word[0], url = 1, ['https://h/grp/api/-/merge_requests/7']
    monkeypatch.setattr(host, 'invoke', lambda verb, a=None, **k: {'target_branch': 'critical/b', 'web_url': url[0]})
    for repo in ('123', 'grp%2Fapi'):   # no spelling of the project passes the gate
        with pytest.raises(stops.Stopped, match='HELD api!7'):
            merge(repo=repo)
    url[0] = ''
    with pytest.raises(stops.Stopped, match='repo cannot be read'):
        merge(repo='123')
    merge(repo='grp/other')   # readable and not configured
    monkeypatch.setattr(pg, 'repo_mr_only', lambda repo, cfg=None: repo == 'grp/other')
    with pytest.raises(RuntimeError, match='MR only'):
        merge(repo='grp/other')
    monkeypatch.setattr(pg, 'any_live', lambda *a: False)   # no live branch: a numeric id still names the held repo
    monkeypatch.setattr(pg, 'some_repo_mr_only', lambda *a: True)
    url[0] = 'https://h/grp/other/-/merge_requests/7'
    with pytest.raises(RuntimeError, match='MR only'):
        merge(repo='123')
    monkeypatch.setattr(pg, 'some_repo_mr_only', lambda *a: False)
    kit_conf({'holdMerge': ['web'], 'repos': [{'name': 'web'}, {'name': 'lib'}]})   # holdMerge alone
    url[0] = 'https://h/grp/web/-/merge_requests/7'
    for repo in ('grp/web', '123'):
        with pytest.raises(stops.Stopped, match='holdMerge'):
            merge(repo=repo)
    merge(repo='grp/lib'), merge(repo='grp/web', deployMr=True)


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
    import json, os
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
    # `bossy.py start` with the consumer alone: its resume brief (a resume of a resume too) belongs to the original's wave
    for i, was in enumerate((str(brief), str(tmp_path / 'z0.resume.md'))):
        (tmp_path / f'z{i}.resume.md').write_text(f'**Result:** mode resume; the original brief `{was}` wins where this differs.', encoding='utf-8')
        (rec / f'z{i}.json').write_text(json.dumps({'args': {'brief': str(tmp_path / f'z{i}.resume.md'), 'agents': [{'id': 'cart', 'task': 'T1', 'note': 'this area merges after pay-api'}]}}), encoding='utf-8')
        os.utime(rec / f'z{i}.json', (4e9 + i, 4e9 + i))
        b, _, order = pg.stated_run('T1')
        assert b == str(brief) and 'pay-api' in order['cart'], (b, order)


def test_raw_merge_on_a_held_repo_denied(monkeypatch):
    """holdMerge (a repo list) holds a raw glab mr merge and a REST merge of that repo, KIT_NO_TASK too; another repo passes."""
    import importlib, types
    gd = importlib.import_module('crafty.lib.guard')
    pg = importlib.import_module('crafty.lib.process_gates')
    monkeypatch.setattr(pg, 'mr_only', lambda cfg=None: False)
    monkeypatch.setattr(pg.config, 'repos', lambda kit=None: [])   # not this machine's repo rows
    monkeypatch.setattr(pg, 'setting', lambda k, d=None: ['web'] if k == 'holdMerge' else d)
    logged = []
    monkeypatch.setattr(importlib.import_module('crafty.lib.guard_rules'), 'write_log', lambda *a, **k: logged.append(a))

    def why(cmd, tool='Bash'):
        g = gd._Guard({'tool_name': tool, 'tool_input': {'command': cmd}, 'cwd': ''}, True)
        g.raw, g.cmd, g.here, g.conf = cmd, gd.strip_data(cmd), '', types.SimpleNamespace(tracker_type='none', tracker_tag='')
        g.host_clis, g.hc_exe, g.hc_noun = [{'exe': 'glab', 'noun': 'mr'}], 'glab', 'mr'
        out = ''
        for g.second, g.raw in ((False, cmd), (True, cmd.replace('=x', '=..'))):   # two readings of one call
            try:
                g.check_merges()
            except gd._Done as e:
                out = str(e.out)
        return out
    for c in ('glab mr merge 12 -R grp/web', 'KIT_NO_TASK=x glab mr merge 12 -R grp/web', 'glab api -X PUT projects/grp%2Fweb/merge_requests/12/merge',
              'glab mr merge 12', 'glab api -X PUT projects/:id/merge_requests/12/merge', 'gh api -X PUT repos/{owner}/{repo}/pulls/12/merge',
              'python crafty.py host mr.merge grp/web!12', 'python crafty.py host mr.merge {"repo": "grp/web", "n": 12}'):   # no readable repo: held too
        assert 'holdMerge' in why(c), c
    assert 'names no repo' in why('glab mr merge 12 -R $R') and 'names no repo' in why('python crafty.py host mr.merge @x.json')
    raw = 'python crafty.py host mr.merge '
    for c in (raw + '"{\\"repo\\":\\"$R\\",\\"n\\":12}"', raw.replace('host ', 'host \\\n') + 'grp/web!12', raw + '{"title": "x, repo api", "repo": "grp\\/web", "n": 12}',
              raw + '{"title": "x, repo: grp/lib", "repo": "grp/web", "n": 12}'):
        assert why(c), c
    assert why(raw + '{"repo": "grp/api", "n": 12, "title": "x, repo web"}') == why(raw + '{"Repo": "grp/api", "n": 12}') == ''
    logged.clear()
    assert why('KIT_NO_TASK=x glab mr merge 12 -R grp/web') and [x[1] for x in logged] == ['no-task']
    for c in ('glab mr merge 12 -R grp/api', 'python crafty.py host mr.merge grp/api!12', 'glab api projects/grp%2Fweb/merge_requests/12/merge -X GET'):
        assert why(c) == '', c
    with monkeypatch.context() as m:   # no MR pipeline: only devtools.py merge reads the local proof
        row = {'name': 'api', 'ci': {'mrPipelines': False}}
        m.setattr(pg.config, 'repos', lambda kit=None: [row])
        assert 'get no pipeline' in why('python crafty.py host mr.merge grp/api!12')
        assert 'get no pipeline' in why('glab mr merge 12 -R grp/api') and 'get no pipeline' in why('glab api -X PUT projects/grp%2Fapi/merge_requests/12/merge')
        assert why('glab mr merge 12 -R grp/lib') == ''
        for c in ('glab mr merge 12 -R $R', 'glab api -X PUT projects/77/merge_requests/12/merge'):
            assert 'names no repo' in why(c), c
        row['localTest'] = 'none'
        assert why('glab mr merge 12 -R grp/api') == ''
    monkeypatch.setattr(pg, 'live_targets', lambda r, b=None: ['shop-critical'] if str(r).endswith('api') else [])   # a live deploy branch: only devtools.py merge reads the target
    monkeypatch.setattr(pg, 'any_live', lambda: True)
    for c in ('glab mr merge 12 -R grp/api', 'glab mr accept 12 -R grp/api'):
        assert 'deploys to customers' in why(c), c
    for c in ('glab api projects/123/merge_requests/7/merge -X PUT', 'cd /nowhere && glab api projects/:id/merge_requests/7/merge -X PUT', 'glab mr merge 7 -R 123', 'glab mr merge 7 -R "$R"'):
        monkeypatch.setattr(pg, 'setting', lambda k, d=None: d)   # no holdMerge: the live branch alone denies
        assert 'names no repo the guard can read' in why(c), c
    assert why('glab mr merge 12 -R grp/lib') == ''
    live, ok = 'glab api -X PUT projects/grp%2Fapi/merge_requests/7/merge', 'glab api -X PUT projects/grp%2Flib/merge_requests/7/merge'
    for c in (f'{live} && glab api user -X GET', f'{ok}; {live}', f'glab api projects/grp%2Flib/merge_requests/7/merge -X GET; {live}',
              'glab mr -R grp/api merge 7', 'glab mr --repo grp/api accept 7', 'glab -R grp/api mr merge 7', 'glab mr merge 7 -Rgrp/api'):
        assert 'deploys to customers' in why(c), c
    at = 'projects/grp%2Fapi/merge_requests/7/merge'
    for c in (f'glab api -X PUT \\\n  {at}', f'curl -s -X PUT \\\n  -H "A: b" \\\n  https://h/api/v4/{at}', f'glab api -X PUT -f m="a && b" {at}',
              f'curl -X PUT -d "m=a; b" https://h/api/v4/{at}', f'bash -c "glab api user -X GET && {live}"',
              f'# merge `web`\n{live}', f'glab api -X PUT -f m="Fix\n\nCo: b" {at}', f"curl -X PUT -d '{{\n \"squash\": true\n}}' https://h/api/v4/{at}"):
        assert 'deploys to customers' in why(c), c
    assert 'deploys to customers' in why(f'cd C:\\x\\web\\\n{live}', 'PowerShell')   # a trailing backslash continues nothing there  # ref-ok: a typed command
    assert why(f'{ok} && glab api user -X GET') == why('glab mr -R grp/lib merge 7') == ''


def test_a_repos_own_gate_mode_counts_only_when_stricter():
    """N612: a precheck value saved for one repository was never read."""
    from crafty.lib import process_gates as pg
    cfg = lambda team, own: {'repos': [{'name': 'web', 'aliases': ['w']}], 'steps': {'dev': {'precheck': {'LINT': team}}, 'byRepo': {'w': {'steps.dev.precheck.LINT': own}}}}
    ask = lambda team, own, repo='grp/web': pg.repo_step('steps.dev.precheck.LINT', repo, cfg(team, own))
    assert [ask('warn', 'block'), ask('block', 'off'), ask('off', 'warn'), ask('warn', 'block', 'grp/api'), ask('warn', 'block', '')] == ['block', 'block', 'warn', 'warn', 'warn']


def test_a_beat_ledger_names_the_merge_request_and_verb_of_a_host_read(kit_env, monkeypatch):
    """A host read logs repo!MR (or its key) and the asking verb; a beat over the cap keeps its ledger."""
    from _kit import adapters, log, params, paths
    from crafty.lib import process_gates as pg
    adapters.register('git-host', 'apifake2', {'mr.get': lambda a, v: {'iid': a.get('n')}})
    monkeypatch.setattr(params, 'num', lambda k, d=None, c='': {'supervise.apiCallsPerBeat': 2}.get(k, d))
    monkeypatch.setattr(params, 'add_obs', lambda *a, **k: None)
    for k in ('KIT_API_LEDGER', 'KIT_API_BEAT', 'KIT_API_WHO'):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setitem(log.CALL, 'script', 'pokey.py')
    monkeypatch.setitem(log.CALL, 'verb', 'deployed')
    for n, over in ((3, True), (1, False)):
        pg.start_api_beat()
        for i in range(n):
            adapters.invoke('git-host', 'apifake2', 'mr.get', {'repo': 'web', 'n': 7 + i})
        adapters.invoke('git-host', 'apifake2', 'mr.get', {'repo': 'web', 'id': 5})
        assert [c.split('\t')[1:] for c in pg.api_calls()[::n]] == [['web!7', 'pokey.py deployed'], ['web id=5', 'pokey.py deployed']]
        assert (pg.api_beat_flag() is not None) is over and len(pg.API_TOP) == 1   # one caller, whatever it read
    with open(paths.kit_path('cache') + '/api-over-budget.txt', encoding='utf-8') as fh:
        assert fh.read().count('web!') == 3
