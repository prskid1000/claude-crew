"""_kit.params (_kit "params"): specs, clamps, quantiles, sketches, windows, recommendations, resolve order, the learn pass.
Usage: python -X utf8 -m pytest kitlib/tests/core/test_kit_params.py (through crafty.py gate). Exit codes: 0 pass · 1 a test failed."""
import datetime as dt
import json
import os.path as osp

from _kit import params


def _key(how='quantile'):
    return next(k for k in params.keys(learned=True) if (params.spec(k) or {}).get('how') == how and (params.spec(k) or {}).get('default'))


def test_params_spec_clamp_quantile_sketch():
    sp = params.spec(_key())
    assert sp['down'] <= 0.1 and sp['win'] in (7, 14, 60, 90) and params.spec('no.such.key') is None
    assert params.clamp({'unit': '%'}, 60) == [15.0, 100] and params.clamp({'ceil': 9, 'cap': 5}, 2) == [0.5, 5]
    assert params.clamp({'unit': 'ratio'}, 0.5) == [0.125, 1]
    assert params.quantile([3, 1, 2, 9], 0.5) == 2 and params.quantile([], 0.5) is None and params.quantile([1, 9], 0.5, [1, 3]) == 9
    h = {}
    params.add_sketch(h, 10.0)
    params.add_sketch(h, 0, 2)
    (i, w), = [(k, v) for k, v in h.items() if k != 'z']
    assert h['z'] == 2 and abs(params.sketch_value(i) - 10) / 10 < 0.02 and params.sketch_value('z') == 0.0


def test_params_window_history_rec():
    now = dt.datetime(2026, 12, 4, 12, tzinfo=dt.timezone.utc)
    old = [(now - dt.timedelta(days=20)).isoformat(), 5.0, 'ok', 2.0]
    e = {'obs': [old] + [[(now - dt.timedelta(hours=i)).isoformat(), float(i), 'ok'] for i in range(60)]}
    params.update_window(e, now, None)
    assert len(e['obs']) == 50 and sum(sum(b.values()) for b in e['hr'].values()) == 12   # 1 old (w 2) + 10 rolled past 50
    assert all(r[2] == 'ok' for r in params.history(e))
    sp = params.spec(_key())
    obs = [['2026-12-01T00:00:00Z', float(i), 'ok'] for i in range(1, 30)]
    r = params.rec(sp, obs, 60, now)
    assert r['n'] == 24 and r['drift'] and 'p90 x3 (n 24 < 100 for p95)' in r['why']   # former-shell [int] rounds 99.99 -> 100
    t = params.rec(dict(sp, how='quantile'), [['2026-12-01T00:00:00Z', 1.0, 'timeout']] * 9, 60, now)
    assert t['v'] == 60 * (1 + sp['up']) and t['why'] == 'over 10% timed out: step up'
    assert params.rec(dict(sp, how='aimd'), [['2026-12-01T00:00:00Z', 1.0, 'ok']] * 9, 10, now)['v'] == 11.0


def test_params_resolve_order_and_learn(kit_env, monkeypatch):
    k = _key()
    d = params.spec(k)['default']
    st = {'pins': {f'{k}|': {'value': 7}}, 'byKey': {k: {'_': {'value': 3}}}}
    assert params.resolve(k, d, '', st) == (7, 'pin')
    assert params.resolve(k, d, '', {'byKey': st['byKey']}) == (3.0, 'learned')
    monkeypatch.setenv('KIT_PARAM_' + k.replace('.', '_').upper(), '9')
    assert params.resolve(k, d, '', st) == (9.0, 'env')
    monkeypatch.delenv('KIT_PARAM_' + k.replace('.', '_').upper())
    assert params.param(k, None) == d
    monkeypatch.setenv('KIT_NOW', '2026-12-04T10:00:00Z')
    for _ in range(3):
        params.add_obs(k, float(d) * 2, '', 'timeout')
    params.add_trigger('deploy')
    flags = params.learn()
    s = params.read_params()
    e = s['byKey'][k]['_']
    assert isinstance(flags, list) and s['lastPass'] and e['rec'] >= float(d) and e['hold'] and e['spec'] == params.spec(k)['spec']
    assert params.learn(due=True) == []   # a pass under 15 min old: skipped
    assert osp.isfile(osp.join(kit_env, '.runtime', 'cache', 'params-hot.json')) or params.hot()['byKey'] is not None
    cfg = {k.split('.')[0]: {k.split('.', 1)[1]: 1}} if k.count('.') == 1 else {}
    params.remove_learned_keys(cfg)
    assert json.dumps(cfg).count(k.rsplit('.', 1)[-1]) == 0


def test_params_act_obs_and_changes(kit_env, monkeypatch):
    monkeypatch.setenv('KIT_NOW', '2026-12-04T10:00:00Z')
    now = params.now()
    st = {'acts': ['a'], 'actSec': {}, 'lastAct': (now - dt.timedelta(minutes=10)).isoformat(), 'report': {'at': now.isoformat()}, 'nextBeat': 15}
    assert params.add_act_obs(st, ['a', 'b', 'c'], now, {'c': 'open'}, ['done']) == ['b']
    assert st['acts'] == ['a', 'b'] and st['lastAct']
    params.write_change('x.y', '_', None, 5.0, 'test')
    assert params.changes(now - dt.timedelta(hours=1)) == ['SETTINGS: x.y [_] default -> 5 (test)']
