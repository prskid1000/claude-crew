"""local model (crafty/lib/local_model.py): a local run falls back to the cloud on every failure; one probe per window for every caller.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area local-model. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json
import os
import os.path as osp

import pytest


def test_local_run_falls_back_to_the_cloud_on_every_failure(kit_env, tmp_path, monkeypatch):
    """crafty local run (the local-model seat lease): down, no seat, slow, a reply the schema cannot take: exit 3 FALLBACK, logged;
    one ackable WATCH (no overflow); no schema: never starts; the probe runs before the RAM check; seat waits are learned."""
    from _kit import cli
    from _kit.proc import ExeResult
    from crafty.lib import local_model as lm, video
    logged, real_state = [], video.local_ai_state
    monkeypatch.setattr(lm, 'resolve_run_on', lambda u: {'unit': u, 'on': 'local', 'why': 'models.runOn', 'mode': 'mixed'})
    monkeypatch.setattr(lm, 'add_run_on_fallback', lambda u, w, kind='fallback', **k: kind == 'fallback' and logged.append(w))
    jf, job = str(tmp_path / 'job.json'), {'unit': 'steppy:ci', 'agentType': 'steppy', 'prompt': 'STEP: x', 'schema': {'type': 'object', 'properties': {'ok': {'type': 'boolean'}}, 'required': ['ok', 'output']}}

    def run(res, dl=0, jb=None):   # the job's files go with each run: written again
        with open(jf, 'w', encoding='utf-8') as h:
            h.write(json.dumps(job if jb is None else jb))
        seen['n'] = 0
        monkeypatch.setattr(lm, 'kit_cmd', lambda *a, **k: seen.update(a=a, n=seen['n'] + 1) or res)
        try:
            return lm._run_job(jf, '', dl, 'a1')
        except cli.Stop as e:
            return (e.code, e.msg)
    seen = {}
    assert run(None, jb=[1]) == (3, 'FALLBACK cloud: ? the job file is no JSON object') and not osp.exists(jf)   # a bad job file: cloud, removed
    with pytest.raises(cli.Stop) as gone:
        lm._run_job(str(tmp_path / 'none.json'), '', 0, 'a1')
    assert gone.value.code == 3 and gone.value.msg.startswith('FALLBACK cloud: ?') and len(logged) == 2
    logged.clear()   # the launcher cases below count their own fallbacks
    down = run(ExeResult(1, 'REFUSED local claude: no local model server at http://localhost:1 (refused)', ''))
    assert down[0] == 3 and down[1].startswith('FALLBACK cloud: steppy:ci launcher exit 1')
    assert run(ExeResult(3, 'OVERFLOW cloud: local model seats full (1/1: b) -> run this step on the cloud', ''))[1].startswith('FALLBACK cloud: ')
    assert run(ExeResult(124, '', '', True))[1].startswith('FALLBACK cloud (started): steppy:ci no answer in 540 s')
    half = run(ExeResult(0, json.dumps({'result': '{"ok": "true", "output": "x"}'}), ''))   # every schema rule, not only the required keys
    assert half[0] == 3 and 'schema invalid: $.ok: expected boolean' in half[1] and half[1].startswith('FALLBACK cloud (started)')
    assert 'no JSON answer (sorry)' in run(ExeResult(0, json.dumps({'result': 'sorry'}), ''))[1]
    rep = run(ExeResult(0, json.dumps({'structured_output': {'ok': True, 'output': 'done'}}), ''))
    assert rep.split(' ', 2)[:2] == ['REPLY', lm.paths.fnv(rep.split(' ', 2)[2])] and json.loads(rep.split(' ', 2)[2]) == {'ok': True, 'output': 'done'} and not osp.exists(jf)
    run(ExeResult(3, 'QUEUED: seats full after 1 min -> rerun', ''), 360)
    a = list(seen['a'])
    assert float(a[a.index('-WaitMinutes') + 1]) == 1.0 and '-SchemaFile' in a and '-DeadlineSec' in a   # (360 - 300) / 60: the answer keeps 5 min
    assert len(logged) == 6 and logged[-1].startswith('launcher exit 3: QUEUED')
    cut = run(ExeResult(0, json.dumps({'result': '', 'stop_reason': 'max_tokens', 'num_turns': 4}), ''))   # out of tokens: a failed answer, the cloud redoes it
    assert cut[1].startswith('FALLBACK cloud (started): steppy:ci token limit')
    blip = run(ExeResult(11, json.dumps({'is_error': True, 'num_turns': 1, 'result': 'API Error: 400 bad'}), ''))   # refused before any tool: once more, then not started
    assert seen['n'] == 2 and blip[1].startswith('FALLBACK cloud: steppy:ci client exit 11')
    monkeypatch.setenv('KIT_SMOKE_NONCE', '')
    monkeypatch.setattr(lm, 'kit_cmd', lambda *a, **k: ExeResult(0, json.dumps({'structured_output': {'ok': True, 'output': os.environ['KIT_SMOKE_NONCE']}}), ''))
    assert lm._smoke('a1').startswith('SMOKE ok')   # the shell value came back: Bash ran in a step with a schema
    monkeypatch.setattr(lm, 'kit_cmd', lambda *a, **k: ExeResult(0, json.dumps({'structured_output': {'ok': True, 'output': 'guess'}}), ''))
    with pytest.raises(cli.Stop, match='SMOKE failed: the answer lacks the shell value'):
        lm._smoke('a1')
    del logged[6:]
    monkeypatch.setattr(lm, 'run_on_fallbacks', lambda h=24.0: [{'why': w} for w in logged])
    fl = video.local_fallback_flag()
    assert len(fl) == 1 and fl[0]['level'] == 'WATCH' and '6 runOn step(s)' in fl[0]['what'] and 'Kinds: broken reply, seat wait, seats full, server down, too slow.' in fl[0]['action']
    from crafty.lib.supervise_report import flag_key
    monkeypatch.setattr(lm, 'run_on_fallbacks', lambda h=24.0: [{'why': logged[1]}])
    assert flag_key(video.local_fallback_flag()[0]['what']) == flag_key(fl[0]['what'])   # other count and kinds: one ack holds
    monkeypatch.setattr(lm, 'run_on_fallbacks', lambda h=24.0: [])
    assert video.local_fallback_flag() == []
    monkeypatch.setattr(lm, 'run_on_fallbacks', lambda h=24.0: [{'why': logged[0]}])
    monkeypatch.setattr(lm, 'local_model_seats', lambda: {'mode': 'mixed', 'max': 1, 'used': 0, 'waiting': 0, 'holders': []})
    monkeypatch.setattr(video, 'local_ai_state', lambda n: {'leases': [], 'waiting': []})
    monkeypatch.setattr(video, 'local_ai_file', lambda n: str(tmp_path / f'{n}.json'))
    assert [x['level'] for x in video.supervise_guard_local_ai() if isinstance(x, dict)] == ['WATCH']   # once a sweep
    # no schema: never free-text local, and no fallback logged
    assert run(None, jb={'unit': 'steppy:ci', 'agentType': 'steppy', 'prompt': 'STEP: x'})[1].startswith('FALLBACK cloud: steppy:ci has no schema') and len(logged) == 6
    pf = str(tmp_path / 'p.md')
    open(pf, 'w').write('x')
    monkeypatch.setattr(lm, 'resolve_local_model_exe', lambda c, cfg: 'claude.exe')
    monkeypatch.setattr(lm, 'local_model_served', lambda cfg, tok: {'up': False, 'ids': [], 'error': 'refused'})
    monkeypatch.setattr(lm, 'local_model_ram', lambda *a: (_ for _ in ()).throw(AssertionError('RAM before the probe')))
    st = lambda at, sf, w=-1: lm._start('claude', [], {**lm.local_model_config(), 'overflow': 'cloud', 'defaultModel': 'm', 'forbidden': []}, '', '', False, False, False, pf, sf, at, 'a1', '', w)
    with pytest.raises(cli.Stop, match='no local model server'):
        st('', '')
    with pytest.raises(cli.Stop, match='without -SchemaFile'):   # a crew agent never runs free-text local
        st('revy', '')
    monkeypatch.setattr(lm, 'local_model_served', lambda cfg, tok: {'up': True, 'ids': ['m'], 'error': ''})
    monkeypatch.setattr(lm, 'local_model_ram', lambda *a: {'ok': True})
    monkeypatch.setattr(lm, 'local_model_ctx', lambda *a: 0)
    waits, learned, envs = [], [], []
    monkeypatch.setattr(lm, 'use_local_ai', lambda *a, **k: waits.append(k['wait_minutes']) or k['wait_minutes'] == 1)
    monkeypatch.setattr(lm.params, 'add_elapsed', lambda k, s, **kw: learned.append(k))
    monkeypatch.setattr(lm, 'model_mode', lambda: 'mixed')
    with pytest.raises(cli.Stop, match='OVERFLOW cloud'):   # overflow cloud waits briefly (0.5 min), whatever -WaitMinutes says
        st('', '', 4)
    monkeypatch.setattr(lm, 'model_mode', lambda: 'local')
    monkeypatch.setattr(lm, 'remove_local_ai', lambda n: None)
    monkeypatch.setattr(lm.subprocess, 'Popen', lambda *a, **k: envs.append(k['env']) or type('P', (), {'returncode': 0, 'pid': 1, 'communicate': lambda s, i=None, timeout=None: ('', '')})())
    assert st('', '', 1) == 0 and waits == [0.5, 1] and envs[0]['KIT_PRIVATE_READER'] == '0' and learned == ['models.local.queueMinutes', 'models.local.answerSec']   # any role may start it: no reader; a capped wait that got a seat, the answer time: learned
    monkeypatch.setattr(lm, 'use_local_ai', lambda *a, **k: True)
    assert st('', '', 0) == 0 and learned == ['models.local.queueMinutes', 'models.local.answerSec']   # -WaitMinutes 0 (bench) is never learned
    monkeypatch.setattr(video, 'local_ai_state', real_state)   # one seat pool for every caller (steps, agents, bench): 6 at once on 5 seats
    monkeypatch.setattr(lm, 'use_local_ai', video.use_local_ai)
    got = [video.use_local_ai('local-model', agent=f'a{i}', wait_minutes=0, max_=5) for i in range(5)]
    monkeypatch.setattr(lm, 'model_mode', lambda: 'mixed')
    with pytest.raises(cli.Stop, match=r'OVERFLOW cloud: local model seats full \(5/5'):   # the 6th: the cloud, said
        lm._start('claude', [], {**lm.local_model_config(), 'overflow': 'cloud', 'defaultModel': 'm', 'forbidden': [], 'maxConcurrent': 5}, '', '', False, False, False, pf, '', '', 'a6', '', 0)
    assert got == [True] * 5 and len(real_state('local-model')['leases']) == 5
    video.remove_local_ai('local-model')
    pc, cf = osp.join(lm.paths.kit_path('cache'), 'local-probe.json'), lm.local_model_config()   # a real request's server failure marks the probe down
    monkeypatch.setattr(lm, '_get', lambda *a: (_ for _ in ()).throw(AssertionError('probed')))
    for res in (ExeResult(124, '', '', True), ExeResult(11, '', 'connect ECONNREFUSED 127.0.0.1:1235')):
        os.path.exists(pc) and os.remove(pc)
        run(res, jb={'unit': 'steppy:ci', 'agentType': 'steppy', 'prompt': 'STEP: x', 'schema': {'type': 'object'}})
        assert lm.probe(cf, '')['up'] is False   # read from the cache: no probe
    sf = lambda r: lm.server_failed(json.dumps({'is_error': True, 'api_error_status': None, 'result': r}), '')   # captured result-line shapes
    assert not sf('the connect() pool leaks') and not sf('API Error: 400 {"type":"error","error":{"status":400}}')
    assert not sf('API Error: {"type":"error","error":{"type":"upstream_error","status":500,"message":"Failed to parse tool call arguments"}}')
    assert sf('API Error: Connection error.') and sf('API Error: Request timed out.') and sf('API Error: {"type":"error","error":{"type":"upstream_error","status":503}}')


def test_local_probe_is_one_per_window_for_every_caller(kit_env, monkeypatch):
    """20 parallel callers in one window: 1 probe of /v1/models; down: no probe inside its window (doubled on a repeat);
    a failed real request marks it down; status forces one."""
    import threading, time
    from crafty.lib import local_model as lm
    gets, up = [], [True]

    def get(url, tok):
        gets.append(url)
        if not up[0]:
            raise OSError('refused')
        return {'data': [{'id': 'm'}]} if url.endswith('/v1/models') else {}
    monkeypatch.setattr(lm, '_get', get)
    cfg = {**lm.local_model_config(), 'baseUrl': 'http://probe.test'}
    ts = [threading.Thread(target=lm.local_model_served, args=(cfg, '')) for _ in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sum(u.endswith('/v1/models') for u in gets) == 1 and lm.local_model_ctx(cfg, '', 'm') == 0 and len(gets) == 3
    lm.mark_down(cfg, 'ECONNREFUSED')
    assert lm.local_model_served(cfg, '') == {'up': False, 'ids': [], 'error': 'request failed: ECONNREFUSED'} and len(gets) == 3
    up[0] = False
    assert not lm.local_model_served(cfg, '', force=True)['up'] and len(gets) == 4   # status: fresh
    c = lm.probe(cfg, '')
    assert c['downs'] == 2 and c['until'] - time.time() > lm.params.num('models.local.probeDownSec') * 1.5 and len(gets) == 4
    # the dashboard tile: its failed probe is never cached, a model not alive is not loaded, the seats also in mode cloud
    pc = osp.join(lm.paths.kit_path('cache'), 'local-probe.json')
    os.remove(pc)
    assert not lm.probe(cfg, '', watch=True)['up'] and not osp.exists(pc)
    monkeypatch.setattr(lm, 'probe', lambda *a, **k: {'up': True, 'active': {'alive': False, 'active_model': 'm'}})
    assert lm.local_model_server() == {'up': True, 'model': '', 'error': ''}
    with monkeypatch.context() as mp:
        mp.setattr(lm, 'model_mode', lambda: 'cloud')
        assert lm.local_model_seats() is None and lm.local_model_seats(idle=True)['used'] == 0
    # one request's context: a slot's share (conversation_ctx, else the window over total_slots)
    monkeypatch.setattr(lm, 'probe', lambda *a, **k: {'active': {'active_model': 'm', 'ctx_size': 1000000, 'conversation_ctx': 125000}})
    assert lm.local_model_ctx(cfg, '', 'm') == 125000
    monkeypatch.setattr(lm, 'probe', lambda *a, **k: {'props': {'n_ctx': 800, 'total_slots': 8}})
    assert lm.local_model_ctx(cfg, '', 'm') == 100
    # the child env: a User-Agent naming the kit merged with other header lines, the config's mode kept, background calls pinned
    monkeypatch.setenv('ANTHROPIC_CUSTOM_HEADERS', 'User-Agent: me')
    ev = lm.local_model_env('claude', {**cfg, 'env': {'ANTHROPIC_CUSTOM_HEADERS': 'X-A: 1'}}, '', 'm')
    assert ev['ANTHROPIC_CUSTOM_HEADERS'].split('\n') == ['User-Agent: me kit-local', 'X-A: 1'] and 'KIT_MODEL_MODE' not in ev and ev['ANTHROPIC_SMALL_FAST_MODEL'] == 'm'
    os.makedirs(osp.join(lm.paths.KIT_DIR, 'agents'), exist_ok=True)
    with open(osp.join(lm.paths.KIT_DIR, 'agents', 'checky.md'), 'w', encoding='utf-8') as h:
        h.write('---\ntools: Bash, Agent, Monitor\n---\nx')
    assert json.loads(lm.local_model_agent_json('checky', lm.DROP_TOOLS))['checky']['tools'] == ['Bash', 'StructuredOutput']   # a subagent would hold no seat
    # runOn local takes effect only on production-shape evidence
    ro = {'a:x': 'local', 'a:y': {'on': 'local', 'evidence': {'s': {'shape': 'replay', 'qualifies': True, 'n': 50}}},
          'a:z': {'on': 'local', 'evidence': {'s': {'shape': 'production', 'qualifies': True, 'n': 12}}}}
    monkeypatch.setattr(lm, 'setting', lambda k, d=None: {'models.runOn': ro, 'models.mode': 'mixed'}.get(k, d))
    monkeypatch.delenv('KIT_MODEL_MODE', raising=False)
    assert [lm.resolve_run_on(u)['on'] for u in ro] == ['cloud', 'cloud', 'local'] and 'no production-shape' in lm.resolve_run_on('a:x')['why']
    assert lm.resolve_run_on('a:unlisted')['on'] == 'cloud'   # an unlisted unit needs no row (K5)
