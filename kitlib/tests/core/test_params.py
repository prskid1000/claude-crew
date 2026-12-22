"""params: _kit.params (registry, load tags, sketches, trigger queue, learn pass, params-changes), bossy.lib.outcomes param verbs
(show, pin), bossy.lib.storage log trim.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area params. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime as dt
import json, os, re
import os.path as osp

import pytest
from helpers import kit_import_path


T = dt.datetime(2026, 3, 1, 8, 0).astimezone()


@pytest.fixture
def pk(kit_conf, monkeypatch):
    """A temp kit with logs.keepDays 30 (the old script harness pin), a clean param memo and the fake clock unset."""
    from _kit import params
    monkeypatch.delenv('KIT_NOW', raising=False)
    kit_conf({'logs': {'keepDays': 30}})
    params._MEMO.clear()
    yield params
    params._MEMO.clear()


def _at(t, monkeypatch):
    from _kit import params
    monkeypatch.setenv('KIT_NOW', t.isoformat())
    params._MEMO.clear()


def _st(t):
    from _kit import paths
    return paths.kit_stamp('stored', t)


def _save(s):
    from _kit import paths
    with open(paths.kit_path('param-state', create=True), 'w', encoding='utf-8') as fh:
        json.dump(s, fh)


def _busy_load():
    """supervise-state load at the real clock: the fake clock (2026-03) is before it, so it is fresh (cpu 91 = busy)."""
    from _kit import paths
    with open(paths.kit_path('supervise-state', create=True), 'w', encoding='utf-8') as fh:
        json.dump({'load': {'at': dt.datetime.now().astimezone().isoformat(), 'availGB': 9.5, 'cpu': 91, 'agents': 2}}, fh)


def _learn(pk, t, monkeypatch, **kw):
    _at(t, monkeypatch)
    return pk.learn(**kw)


def _obs(e):
    return len(e.get('obs') or [])


def test_registry_defaults_and_pins(pk):
    """Registry defaults win over call-site literals; a call default covers only unregistered keys."""
    assert pk.param('supervise.stuckMinutes') == 20
    assert pk.param('logs.keepDays', None, 'signals') == 30
    assert pk.param('no.such.key') is None
    assert pk.spec('net.probePort')['how'] == 'config'
    assert pk.param('supervise.ramCleanupPct') == 85
    k99 = ['learny.windowDays', 'learny.judgeMinutes', 'storage.dbDownRetryMinutes', 'storage.dbFastMinutes',
           'storage.dbSlowMinutes', 'storage.rescueEveryMinutes', 'storage.topCacheMinutes', 'gate.heapMinGB', 'flow.gitTimeoutSec']
    assert [pk.param(k) for k in k99] == [14, 3, 5, 5, 15, 10, 5, 4, 20]
    assert pk.param('similarity.wordOverlap', None, 'regression') == 0.4   # merged similarity key
    assert pk.param('supervise.stuckMinutes', 0) == 20
    assert pk.param('no.such.key', 7) == 7


def test_obs_tags(pk, monkeypatch):
    from _kit.log import read_log
    _busy_load()
    _save({'wakeAt': _st(T - dt.timedelta(minutes=5))})
    _at(T, monkeypatch)
    pk.add_obs('idle.graceMinutes', 12, '', 'ok', 10)
    o = [x for x in read_log(['params'], T - dt.timedelta(days=1)) if x.get('event') == 'obs'][-1]
    assert (o['lb'], o['load']['cpu'], o['wake'], bool(o['host'])) == ('busy', 91, 5, True)
    from bossy.lib import supervise_resources as sr   # a held test browser feeds qa.seatGB its per-holder share; an unheld one nothing
    kids, root = {1: [{'pid': 2, 'ws': 2 ** 30}]}, {'pid': 1, 'ws': 2 ** 30}
    assert [sr.browser_gb(root, kids, {}, n) for n in (0, 1, 2)] == [2, 2, 2]
    seat = [x for x in read_log(['params'], T - dt.timedelta(days=1)) if x.get('key') == 'qa.seatGB']
    assert [(x['v'], x['ctx']) for x in seat] == [(2, 'web'), (1, 'web')]
    kit_import_path('bossy')   # an obs site in code: kitbag's PARAM-NOSRC scan sees each call form (collecting = no site)
    import kitbag
    src = {'kitlib/x/a.py': "params.add_obs('gate.waitMinutes', 1)\nparams.add_obs(f'gate.kindGB.{k}', 1)\n_add_obs('learny.windowDays', 1)\n"
                            "_obs('usage.context.startAim', 1)\nparam_obs('idle.graceMinutes', 1)\nparams.add_elapsed('usage.passSec', 1)\n",
           'kitlib/x/b.py': "def timed(key, a):\n    params.add_elapsed(key, 1)\n\ndef f(kind):\n    key = 'dashboard.collectSec'\n    param_obs(key, 1)\n",
           'kitlib/x/c.py': "kit_cmd('crafty', 'gate', '-NeedKey', 'media.stt.ramGB')\ntimed('flow.gitTreeSec', [])\ndef g(st, x):\n    add_act_obs(st, [])\ng(0, 'pool.size')\n"}   # a wrapper's caller and a local name count; a non-key obs helper does not
    left = set(kitbag.param_unmeasured(texts=src))
    assert not left & {'gate.waitMinutes', 'gate.kindGB.web-build','learny.windowDays', 'usage.context.startAim', 'idle.graceMinutes', 'usage.passSec',
                       'flow.gitTreeSec', 'dashboard.collectSec', 'media.stt.ramGB'} and 'pool.size' in left


def test_window_sketches(pk):
    e = {'obs': []}
    for d in (100, 50, 20, 3):
        pk.update_window(e, T, [_st(T - dt.timedelta(days=d)), 10.0, 'ok', 2.0, 'calm'])
    h = pk.history(e)
    assert (len(e['obs']), len(e['hr']), len(h)) == (1, 2, 2)
    assert abs(h[0][1] - 10) < 0.2 and h[0][3] == 2


def test_learn_pass(pk, monkeypatch):
    from bossy.lib.outcomes import param_verb
    _busy_load()
    m = dt.timedelta(minutes=1)
    for i in range(6):
        _at(T + dt.timedelta(hours=1 + i), monkeypatch)
        pk.add_obs('gate.waitMinutes', 30, 'w', 'ok', 90)
    _learn(pk, T + 420 * m, monkeypatch)
    _at(T + 425 * m, monkeypatch)
    pk.add_trigger('deploy')
    _learn(pk, T + 430 * m, monkeypatch)
    assert pk.read_params()['queue']['gate.waitMinutes|w']['why'] == ['deploy']
    _learn(pk, T + 440 * m, monkeypatch)
    p = pk.read_params()
    w = p['byKey']['gate.waitMinutes']['w']
    assert 'gate.waitMinutes|w' not in p['queue'] and w['cad']['lastTrig'].startswith('deploy ') and w['byLoad']['busy']['n'] == 6
    # show + pin
    sh = ' '.join(param_verb('show', 'gate.waitMinutes'))
    assert re.search(r'cadence 15 min, due \d\d-\d\d \d\d:\d\d, trigger deploy; p90 by load: busy 30', sh), sh
    al = list(param_verb('show'))
    assert '| Trigger | Effect |' in al
    assert len([x for x in al if re.match(r'^track\.mrSpreadMinutes: 30 \(default; collecting: quantile .*src=elapsed.*, window 14 d, clamp 7\.5\.\.120\)', x)]) == 1
    param_verb('pin', 'idle.graceMinutes', '9')
    assert len([x for x in pk.changes(T) if re.match(r'^SETTINGS: idle\.graceMinutes \[_\] default -> 9 \(pin by', x)]) == 1
    # urgent: a 1 d cadence key with a fail trigger is evaluated after 15 min; a frozen key's trigger drains
    s = pk.read_params()
    e = s['byKey']['gate.waitMinutes']['w']
    e['cad'] = {'min': 1440, 'stable': 0, 'due': _st(T + dt.timedelta(days=3))}
    e['evalAt'] = _st(T + 440 * m)
    s['byKey']['gate.waitMinutes']['z'] = {'d': 90, 'obs': [], 'since': _st(T), 'frozen': _st(T + dt.timedelta(days=365))}
    _save(s)
    _at(T + 470 * m, monkeypatch)
    pk.add_obs('gate.waitMinutes', 400, 'w', 'short', 90)
    pk.add_trigger('wake', 'gate.waitMinutes', 'z')
    _learn(pk, T + 480 * m, monkeypatch)
    p = pk.read_params()
    w = p['byKey']['gate.waitMinutes']['w']
    assert pk._dt(w['evalAt']) == T + 480 * m and w['cad']['min'] == 15 and not p['queue']
    # a stale cursor (10 d) restarts 24 h back: the row of 30 h ago stays unread, the cursor lands on the row of 1 h ago
    d10 = T + dt.timedelta(days=10)
    _at(d10, monkeypatch)
    s = pk.read_params()
    s['cursor'], s['lastPass'] = _st(T), None
    _save(s)
    ob = _obs(pk.read_params()['byKey']['gate.waitMinutes']['w'])
    for ago in (30, 1):
        _at(d10 - dt.timedelta(hours=ago), monkeypatch)
        pk.add_obs('gate.waitMinutes', 40, 'w', 'ok', 90)
    _learn(pk, d10, monkeypatch)
    p = pk.read_params()
    assert round((d10 - pk._dt(p['cursor'])).total_seconds() / 3600, 1) == 1
    assert _obs(p['byKey']['gate.waitMinutes']['w']) - ob == 1
    # -MaxRows 2 takes 2 of 3 rows, the next pass the third
    d12 = T + dt.timedelta(days=12)
    s = pk.read_params()
    s['cursor'] = _st(d12 - dt.timedelta(hours=4))
    _save(s)
    ob = _obs(pk.read_params()['byKey']['gate.waitMinutes']['w'])
    for ago in (3, 2, 1):
        _at(d12 - dt.timedelta(hours=ago), monkeypatch)
        pk.add_obs('gate.waitMinutes', 40, 'w', 'ok', 90)
    _learn(pk, d12, monkeypatch, max_rows=2)
    p1 = pk.read_params()
    _learn(pk, d12, monkeypatch, max_rows=2)
    p2 = pk.read_params()
    hrs = lambda p: round((d12 - pk._dt(p['cursor'])).total_seconds() / 3600, 1)   # noqa: E731
    assert (hrs(p1), _obs(p1['byKey']['gate.waitMinutes']['w']) - ob) == (2, 2)
    assert (hrs(p2), _obs(p2['byKey']['gate.waitMinutes']['w']) - ob) == (1, 3)
    # spec()'s default q=.95 written out or left out: the same rule, no relearn; the text follows the registry (tidy-27)
    p2['byKey']['gate.waitMinutes']['w']['spec'] += ' q=.95'
    _save(p2)
    _at(d12 + dt.timedelta(minutes=30), monkeypatch)
    pk.add_obs('gate.waitMinutes', 40, 'w', 'ok', 90)
    _learn(pk, d12 + dt.timedelta(minutes=40), monkeypatch)
    p = pk.read_params()
    assert not [h for h in p.get('history') or [] if 'rule changed' in str((h or {}).get('why'))] and not p['byKey']['gate.waitMinutes']['w']['spec'].endswith('q=.95')


def test_data_driven(pk, monkeypatch):
    from _kit.log import read_log
    n1 = T + dt.timedelta(days=40)
    s = {'byKey': {'budget.stepHours': {'_': {'d': 2, 'obs': [], 'since': _st(T), 'rec': 4, 'live': True}},
                   'gate.kindGB.rust': {'_': {'d': 4, 'obs': [], 'since': _st(T), 'rec': 5, 'value': 5, 'live': True, 'spec': 'peak k=1.15 default=4 unit=GB'}}},
         'queue': {}, 'cursor': None, 'lastPass': None}
    en = {'obs': [], 'd': 3, 'since': _st(T), 'fresh': 9, 'spec': pk.spec('gate.kindGB.native')['spec']}
    for dd in range(70, 0, -1):
        pk.update_window(en, n1, [_st(n1 - dt.timedelta(days=dd)), 1.0, 'ok', 1.0, 'calm'])
    s['byKey']['gate.kindGB.native'] = {'_': en}
    _save(s)
    for i in range(8):
        _at(n1 - dt.timedelta(days=10) + dt.timedelta(hours=i), monkeypatch)
        pk.add_obs('scriptFaults.minHits', 9, '', 'ok', 3)
        _at(n1 - dt.timedelta(hours=i + 1), monkeypatch)
        pk.add_obs('gate.kindGB.go', 0.5, '', 'ok', 2)
    _learn(pk, n1, monkeypatch)
    p = pk.read_params()
    ch = [x for x in read_log(['params-changes'], n1 - dt.timedelta(days=1)) if x.get('key') == 'budget.stepHours'][-1]
    pk.add_elapsed('flow.gitTimeoutSec', 0.01)
    pk.add_elapsed('setup.httpProbeSec', 0.01, failed=True)
    bk = p['byKey']
    assert bk['gate.kindGB.rust']['_']['value'] == 5 and bk['gate.kindGB.native']['_']['rec'] == 2.7
    assert pk.clamp(pk.spec('similarity.wordOverlap'), 0.3) == [0.075, 1]
    el = [f"{x['key']}/{x['r']}" for x in read_log(['params'], n1 - dt.timedelta(days=1)) if x.get('key') in ('flow.gitTimeoutSec', 'setup.httpProbeSec')]
    assert el == ['flow.gitTimeoutSec/ok']
    assert bk['budget.stepHours']['_']['value'] == 2 and pk.clamp(pk.spec('budget.stepHours'), 2) == [1, 2]
    assert ((bk.get('scriptFaults.minHits') or {}).get('_') or {}).get('n') is None
    go = bk['gate.kindGB.go']['_']
    assert re.match(r'structural: .* d of data < its 60 d window', go.get('note') or ''), go
    assert go.get('rec') is None
    assert (ch['data']['win'], ch['data']['src'], ch['data']['clamp']) == (14, 'elapsed', [1, 2])


def test_disk_verdict_trend():
    from bossy.lib import storage
    c = {'minRateGBh': 5, 'factor': 10, 'actHours': 1, 'watchFreeGB': 50, 'actFreeGB': 30, 'scanDropGB': 1, 'trendScans': 4, 'bigFreeGB': 100}

    def run(frees, size, step=60):
        return storage.disk_verdict([{'t': 1000 + i * step, 'free': f, 'size': size} for i, f in enumerate(frees)], c, 0.1)
    spike = [700.0] * 8 + [662.0, 644.0]                  # one 56 GB jump on a roomy drive, 10 scans
    assert run(spike, 950)['level'] == 'OK'
    assert run([90.0] * 9 + [60.0], 300)['level'] == 'OK'                               # one-step burst, tight drive: median step 0
    assert run([60, 54, 48, 42, 36, 30, 24, 40], 300)['rate'] == 0                      # fill then cleanup: rebound cancels it
    assert run([200 - 2 * i for i in range(11)], 700)['level'] == 'OK'                  # roomy: 10 min of fill is not a trend
    assert run([40 - 2 * i for i in range(11)], 300)['anomaly']                         # tight drive, steady fill
    assert run([60, 50, 40], 300, 200)['rate'] == 0                                     # 400 s span but under trendScans samples
    assert run([60.0 - 8 * i for i in range(5)], 300, 231)['rescue']                    # steady fill at the real 231 s beat gap
    assert run([400.0 - 2 * i for i in range(36)], 950)['anomaly']                      # roomy drive, 35 min sustained fill


def test_log_trim_and_wake(pk, monkeypatch):
    from _kit import paths
    from _kit.log import read_log
    from bossy.lib import storage
    n0 = dt.datetime(2026, 10, 30, 10, 0).astimezone()
    sg = paths.kit_path('signals', create=True)
    rows = [('2026-03-10T10:00', 'kitty', 'friction', 'old a'), ('2026-03-11T10:00', 'kitty', 'friction', 'old a'),
            ('2026-04-01T10:00', 'bossy', 'retired', 'kept'), ('2026-10-28T10:00', 'kitty', 'idea', 'new')]
    with open(sg, 'w', encoding='utf-8') as fh:
        fh.writelines(json.dumps({'at': a, 'skill': s, 'kind': k, 'text': x}) + '\n' for a, s, k, x in rows)
    with open(paths.kit_path('last-retro', create=True), 'w', encoding='utf-8') as fh:
        fh.write((n0 - dt.timedelta(days=50)).isoformat())
    with open(sg, 'ab') as hw:   # an appender holds it while the trim rewrites in place
        tr = storage.log_trim(now=n0)
        hw.write(b'{"at":"2026-10-30T09:00","skill":"x","kind":"idea","text":"late"}\n')
    storage.log_trim(now=n0)
    with open(sg, encoding='utf-8') as fh:
        left = [json.loads(x)['text'] for x in fh if x.strip()]
    with open(paths.kit_path('logs-summary'), encoding='utf-8') as fh:
        sm = [json.loads(x) for x in fh if x.strip()]
    assert (tr[0]['rolled'], left, len(sm), sm[0]['stream'], sm[0]['period'], sm[0]['n']) == (2, ['kept', 'new', 'late'], 1, 'signals', '2026-03', 2)
    assert (sm[0]['by']['kitty/friction'], sm[0]['facts'][0], tr[0]['days'], pk._dt(sm[0]['from']).day) == (2, '2x old a', 30, 10)
    hr = dt.datetime.now().astimezone() - dt.timedelta(hours=1)
    look = [o for o in read_log(['params'], hr) if o.get('key') == 'logs.keepDays' and o.get('ctx') == 'signals' and round(o['v']) == 50]
    assert len(look) == 2
    dl = paths.kit_path('decisions-log', create=True)
    with open(dl, 'w', encoding='utf-8') as fh:
        fh.writelines(json.dumps({'at': (n0 - dt.timedelta(hours=h)).isoformat(), 'event': 'ask', 'agent': f'a{h}', 'question': 'q' * 60}) + '\n' for h in (4, 3, 2, 1))
    s = pk.read_params()   # the stream's own learned cap is read (the default 64 MB keeps all)
    s.setdefault('byKey', {})['logs.maxMB'] = {'decisions-log': {'value': 0.0003}}
    _save(s)
    pk._MEMO.clear()
    sz = storage.log_trim(now=n0)
    with open(dl, encoding='utf-8') as fh:
        assert (sz[0]['rolled'], [json.loads(x)['agent'] for x in fh if x.strip()]) == (3, ['a1'])
    assert [o for o in read_log(['params'], hr) if o.get('key') == 'logs.maxMB' and o.get('ctx') == 'decisions-log']
    # a reboot since the last look: one trigger line
    monkeypatch.setattr(pk, '_last_wake', lambda: None)
    w1 = pk.wake_due()
    s = pk.read_params()
    s['boot'] = _st(dt.datetime.now().astimezone() - dt.timedelta(days=3))
    _save(s)
    assert (w1, pk.wake_due()) == (None, 'reboot')
    assert len([o for o in read_log(['params'], hr) if o.get('event') == 'trig' and o.get('why') == 'reboot']) == 1


def test_net_backoff_and_budget(pk, monkeypatch):
    from _kit import net, paths
    from _kit.log import read_log
    from _kit.proc import ExeResult
    from helpers import file_lock_held
    seen, ok = [], [False]

    def exe(e, a=(), timeout=60, **kw):
        seen.append(timeout)
        return ExeResult(0 if ok[0] else -1, '', '', not ok[0])
    monkeypatch.setattr(net, 'run_exe', exe)
    monkeypatch.setattr(net, '_BACKOFF', False)
    monkeypatch.setenv('KIT_NET_TIMEOUT_SEC', '40')
    net.net_exe('gh', ['x'])
    net.net_exe('gh', ['x'])
    ok[0] = True
    net.net_exe('gh', ['x'])
    net.net_exe('gh', ['x'])
    assert seen == [40, 60, 60, 40]
    nb = paths.kit_path('net-budget', create=True)
    if osp.exists(nb):
        os.remove(nb)
    with open(nb + '.lock', 'w') as fh:   # a dead writer's lock file: no live holder
        fh.write('999999')
    for _ in range(24):
        net.net_count()
    assert [net.net_count(retry=True, check=True) for _ in range(4)] == [True, True, True, False]
    assert not file_lock_held(nb)
    ok[0] = False
    assert 'hang retry budget spent' in net.retry(lambda: net.net_exe('gh', ['x']), 3).err
    monkeypatch.delenv('KIT_NET_TIMEOUT_SEC')
    monkeypatch.setenv('KIT_PARAM_NET_TIMEOUTSEC', '30')
    net.net_exe('gh', ['x'])
    net.net_exe('gh', ['x'])
    hr = dt.datetime.now().astimezone() - dt.timedelta(hours=1)
    assert [o['v'] for o in read_log(['params'], hr) if o.get('key') == 'net.timeoutSec' and o.get('r') == 'timeout'] == [30, 30]
    assert seen[-2:] == [45, 45]


def test_transcript_walk_cache_and_session_start(pk, tmp_path, monkeypatch):
    from _kit import decisions, os_, paths, status
    root = tmp_path / 'tx'
    (root / 's1' / 'subagents').mkdir(parents=True)
    (root / 's2').mkdir()
    (root / 's1' / 'subagents' / 'a.jsonl').write_text('x')
    monkeypatch.setattr(status.adapters, 'invoke', lambda *a, **k: {'dir': str(root), 'filter': '*.jsonl'})
    n1 = len(status.live_transcripts(None, 10))
    (root / 's2' / 'subagents').mkdir()
    (root / 's2' / 'subagents' / 'b.jsonl').write_text('x')
    n2 = len(status.live_transcripts(None, 10))   # cached walk: s2 not seen yet
    cf = paths.kit_path('transcript-dirs')
    with open(cf, encoding='utf-8') as fh:
        c = json.load(fh)
    c[str(root)]['at'] = (dt.datetime.now() - dt.timedelta(minutes=2)).isoformat()
    with open(cf, 'w', encoding='utf-8') as fh:
        json.dump(c, fh)
    assert (n1, n2, len(status.live_transcripts(None, 10))) == (1, 1, 2)
    d = root / 'd.jsonl'
    use = {'message': {'model': 'm1', 'usage': {'input_tokens': 1, 'cache_creation_input_tokens': 2, 'cache_read_input_tokens': 3, 'output_tokens': 4}}}
    d.write_text(json.dumps(use) + '\n' + ''.join('{"x":"' + 'y' * 1000 + '"}\n' for _ in range(700)), encoding='utf-8')
    assert os_.spend(str(d))['spend'] == 10
    assert '"additionalContext":"hi"' in status.session_start_text('hi', None)
    assert status.session_start_text('', None) is None
    assert json.dumps(decisions.ask_payload([]), separators=(',', ':')) == '{"ids":[],"questions":[]}'


def test_param_hot(pk, tmp_path, monkeypatch):
    from _kit import paths
    from crafty import kit_config
    (tmp_path / 'kitlib' / 'bossy').mkdir(parents=True)
    (tmp_path / 'kitlib' / 'bossy' / 'params.registry.json').write_text('{"params": {"gate.heapMinGB": "config default=4 unit=GB"}}', encoding='utf-8')
    assert kit_config.kit_param(str(tmp_path), 'gate.heapMinGB') == 4
    monkeypatch.setenv('KIT_PARAM_GATE_HEAPMINGB', '0')   # another kit's read: an env 0 wins over the default, as in _kit.params
    assert kit_config.kit_param(str(tmp_path), 'gate.heapMinGB') == 0
    monkeypatch.delenv('KIT_PARAM_GATE_HEAPMINGB')
    from _kit import config
    got, st = [], tmp_path / '.state' / 'params.json'   # another kit's order: layer pin > param pin > learned > default
    st.parent.mkdir()
    for state, layer in (({'byKey': {'gate.heapMinGB': {'_': {'value': 6}}}}, None), ({'pins': {'gate.heapMinGB|': {'value': 5}}, 'byKey': {'gate.heapMinGB': {'_': {'value': 6}}}}, None),
                         ({'pins': {'gate.heapMinGB|': {'value': 5}}}, {'gate': {'heapMinGB': 7}})):
        st.write_text(json.dumps(state), encoding='utf-8')
        if layer:
            (tmp_path / 'skills' / 'crafty').mkdir(parents=True)
            (tmp_path / 'skills' / 'crafty' / 'kit.local.json').write_text(json.dumps(layer), encoding='utf-8')
        kit_config._MEMO.clear()
        config.reload()
        got.append(kit_config.kit_param(str(tmp_path), 'gate.heapMinGB'))
    monkeypatch.setenv('KIT_PARAM_GATE_HEAPMINGB', 'abc')   # a non-numeric env: the layers decide
    got.append(kit_config.kit_param(str(tmp_path), 'gate.heapMinGB'))
    (tmp_path / 'skills' / 'crafty' / 'kit.local.json').write_text('{"gate": {"heapMinGB": "ten"}}', encoding='utf-8')
    config.reload()
    got.append(kit_config.kit_param(str(tmp_path), 'gate.heapMinGB'))   # a string pin: the registry default
    monkeypatch.delenv('KIT_PARAM_GATE_HEAPMINGB')
    assert got == [6, 5, 7, 7, 4]
    kit_import_path('bossy')   # PARAM-DEFAULT: a literal off the registry default is counted; one equal to it a WARN (drop it)
    import kitbag
    from types import SimpleNamespace
    k = SimpleNamespace(dir=kitbag.KIT_DIR, files=['kitlib/x/a.py'], texts={'kitlib/x/a.py': "param('idle.graceMinutes', 10)\nparam('idle.graceMinutes', 12)\nparam_obs('idle.graceMinutes', 10)\n"})
    bad = []
    kitbag.params_lint(k, lambda c, w, m: bad.append((c, w)))
    assert [w for c, w in bad if c == 'PARAM-DEFAULT'] == ['kitlib/x/a.py:2'] and [w for c, w, m in kitbag.param_restate_warns(k)] == ['kitlib/x/a.py:1']
    sf = paths.kit_path('param-state', create=True)
    hf = osp.join(paths.kit_path('cache', create=True), 'params-hot.json')
    _save({'byKey': {'idle.graceMinutes': {'_': {'value': 4.6, 'obs': [1, 2]}}}})
    assert pk.param('idle.graceMinutes', 10) == 4.6
    with open(hf, encoding='utf-8') as fh:
        assert 'obs' not in fh.read()
    assert kit_config.param_hot(sf, hf)['byKey']['idle.graceMinutes']['_']['value'] == 4.6
    _save({'byKey': {'idle.graceMinutes': {'_': {'value': 5.5, 'obs': [1, 2, 3]}}}})
    assert kit_config.param_hot(sf, hf) is None   # stale copy: a reader falls back to the state
    pk._MEMO.clear()
    assert pk.param('idle.graceMinutes', 10) == 5.5


def test_no_mrs():
    from bossy.lib.supervise_resources import no_mrs
    s = [{'agentId': 'b1', 'label': 'build:W2'}, {'agentId': 'b2', 'label': 'local:W2'}]
    r1 = {'mrs': [], 'worktrees': ['C:\\wt\\w2-web'], 'deferred': [{'id': 'T9'}]}
    rs = [{'agentId': 'b1', 'result': r1}, {'agentId': 'b2', 'result': {'mrs': [{'url': 'u'}]}}]
    tk = {'tasks': {'T9': {'mrs': ['api!4']}}}
    got = [no_mrs(s, rs, 'build:W2', r1, 'not done', tk), no_mrs(s, rs[:1], 'build:W2', r1, 'not done', tk),
           no_mrs(s, rs[:1], 'build:W2', r1, 'not done', {'tasks': {'T9': {'mrs': ['web!5']}}}), no_mrs(s, rs[:1], 'build:W2', r1, 'shipped', tk),
           no_mrs(s, rs[:1], 'build:W2', r1, 'not done', {'tasks': {'T9': {'done': True, 'mrs': ['web!5']}}})]
    assert [bool(x) for x in got] == [False, True, False, False, True]
    r9 = {'mrs': [], 'done': ['T9'], 'worktrees': ['D:/w/x-web']}
    assert no_mrs([], [], 'build:T9', r9, 'not done', tracking={'tasks': {'T9': {'done': False, 'mrs': ['web!12']}}}) is False
    assert no_mrs([], [], 'build:T9', r9, 'not done', tracking={'tasks': {'T9': [{'done': True, 'mrs': ['web!12']}]}}) is True


# ---- merged settings (owner 2026-12-04 "similar settings can be also merged"): each reader keeps its value
def _migrated(tmp_path, kit_conf, layer):
    """The layer written as kit.local.json after kitbag.py migrate's rename (params.registry.json _renamed)."""
    import importlib
    kit_import_path('bossy')
    f = tmp_path / 'layer.json'
    f.write_text(json.dumps(layer), encoding='utf-8')
    moved = importlib.import_module('kitbag').rename_keys(str(f))
    kit_conf(json.loads(f.read_text(encoding='utf-8')))
    return moved


def test_merge_wait_fresh(pk, tmp_path, kit_conf):
    from bossy.lib import util
    from _kit import params
    assert (util.fparam('supervise.waitFreshMinutes'), params.num('supervise.waitFreshMinutes')) == (3, 3)   # pool / phone default 3
    assert _migrated(tmp_path, kit_conf, {'pool': {'waitFreshMinutes': 7}}) == [('pool.waitFreshMinutes', 'supervise.waitFreshMinutes')]
    assert (util.fparam('supervise.waitFreshMinutes'), params.num('supervise.waitFreshMinutes')) == (7, 7)


def test_merge_word_overlap(pk, tmp_path, kit_conf):
    from bossy.lib import util
    old = {'topic': 0.5, 'sameChoice': 0.8, 'ruleMatch': 0.5, 'cause': 0.3, 'group': 0.3, 'regression': 0.4}   # the six old registry defaults
    assert {u: util.fparam('similarity.wordOverlap', None, u) for u in old} == old
    _migrated(tmp_path, kit_conf, {'decide': {'ruleMatch': 0.6, 'patternMin': 3}, 'tidy': {'groupSimilarity': 0.25}})
    assert (util.fparam('similarity.wordOverlap', None, 'ruleMatch'), util.fparam('similarity.wordOverlap', None, 'group'),
            util.fparam('similarity.wordOverlap', None, 'topic'), pk.param('decide.minMatches')) == (0.6, 0.25, 0.5, 3)


def test_renamed_learned_state(pk, monkeypatch, kit_conf):
    """A renamed key keeps its learned value and pins: the learn pass moves byKey / pins rows from the old name (_renamed); a layer
    migrate has not moved yet still sets it by the old key."""
    _save({'byKey': {'usage.passSeconds': {'_': {'value': 360.0}}}, 'pins': {'deploy.sshTimeoutSeconds|': {'value': 60}}})
    _learn(pk, T, monkeypatch)
    pk._MEMO.clear()
    assert (pk.param('usage.passSec'), pk.param('deploy.sshTimeoutSec')) == (360.0, 60)
    kit_conf({'retro': {'dueDenies': 7, 'dueSteps': 9}, 'learny': {'dueSteps': 4}})
    assert (pk.param('learny.dueDenies'), pk.param('learny.dueSteps')) == (7, 4)   # the new key wins over an old one


def test_merge_deploy_keep_hours(pk, tmp_path, kit_conf, monkeypatch):
    assert (pk.param('deploy.keepHours', None, 'deployed'), pk.param('deploy.keepHours', None, 'plan')) == (6, 0.25)
    _migrated(tmp_path, kit_conf, {'deploy': {'deployedKeepHours': 4, 'planKeepHours': 0.5}})
    assert (pk.param('deploy.keepHours', None, 'deployed'), pk.param('deploy.keepHours', None, 'plan')) == (4, 0.5)
    monkeypatch.setenv('KIT_PARAM_DEPLOY_KEEPHOURS', '0.5')   # deploys.py plan run: the plan value for the DEPLOYED reader
    assert pk.param('deploy.keepHours', None, 'deployed') == 0.5
