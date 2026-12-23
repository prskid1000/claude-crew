"""kit_config.py: the kit's settings layers for hooks and pokey (SETUP.md "Org layer").
Usage: import kit_config (sys.path holds <kit>/kitlib/crafty; adds <kit>/kitlib for _kit), then kit_config.kit_param(kit, key).
kit_config(kit) = org (person-keyed settings dropped) < personal < machine, org _locks win (_kit.config, one home);
kit_param(kit, key) = _kit.params.param without context (_kit.params.resolve: KIT_PARAM_<KEY>, a layer pin, a param pin, learned, else the registry default).
Light imports only (hooks run it on every tool call). Exit codes: none (a module).

Sections: L20-22 kit_config · L25-35 test_mark · L38-45 param_hot · L51-54 _once · L57-87 kit_param"""
import json, os, re, sys
import os.path as osp

if osp.dirname(osp.dirname(osp.abspath(__file__))) not in sys.path:   # a hook imports this as a sibling: _kit lives in skills/
    sys.path.append(osp.dirname(osp.dirname(osp.abspath(__file__))))
from _kit import config as _config, paths as _paths
from _kit.jsonio import read_json


cfg_at = _config.cfg_at


def kit_config(kit):
    """The merged settings of a kit (a copy: callers may change it)."""
    return json.loads(json.dumps(_config.effective(osp.normpath(kit))))


def test_mark(cfg):
    """testTraffic (owner 2026-12-02): every kit request names its sender <run>/<agent> in the User-Agent (browsers, API) and a header
    (API only: a custom header in a browser forces CORS preflights). None when testTraffic.mark is false."""
    m = (cfg or {}).get('testTraffic') or {}
    if m.get('mark') is False:
        return None
    from _kit.os_ import agent_id   # here, not at the top: hooks import this file on every tool call
    ident = '/'.join(x for x in (os.environ.get('KIT_RUN'), agent_id()) if x) or 'main'
    ident = re.sub(r'[^\w./-]', '-', ident)
    header = m.get('header') or ''
    return {'header': header if re.fullmatch(r'[A-Za-z0-9-]+', header) else 'X-Kit-Test', 'id': ident, 'ua': f" {m.get('userAgent') or 'kit-test'} ({ident})"}


def param_hot(sf, hf):
    """_kit.params.hot: the small copy of the param state when built from the state as it is now (src = .NET ticks | size)."""
    try:
        st = os.stat(sf)
        h = read_json(hf, {})
        return h if h.get('src') == f'{st.st_mtime_ns // 100 + 621355968000000000}|{st.st_size}' else None
    except OSError:
        return None


_MEMO = {}


def _once(k, make):
    if k not in _MEMO:
        _MEMO[k] = make()
    return _MEMO[k]


def kit_param(kit, key):
    """_kit.params.param for a kit path: this kit's through it; another kit (tests, a worktree): _kit.params.resolve over that kit's
    layers, param state and registry default."""
    from _kit import params as _params
    if osp.normcase(osp.normpath(kit)) == osp.normcase(osp.normpath(_paths.KIT_DIR)):
        return _params.param(key)
    p = _paths.MAP
    sf = osp.join(kit, p.get('stateDir') or '.state', (p.get('durable') or {}).get('param-state') or 'params.json')
    hot = _once(f'hot|{sf}', lambda: param_hot(sf, osp.join(kit, p.get('runtimeDir') or '.runtime', (p.get('runtime') or {}).get('cache') or 'cache/', 'params-hot.json')))

    def raw_text():
        try:
            with open(sf, encoding='utf-8') as h:
                return h.read()
        except OSError:
            return ''
    raw = '' if hot else _once(f'raw|{sf}', raw_text)

    def parse_raw():
        try:
            return json.loads(raw)
        except ValueError:
            return {}
    st = hot or (_once(sf, parse_raw) if f'"{key}' in raw else {})   # a stale hot file: parse the ~1.6 MB state only for a key it names
    rf = osp.join(kit, 'kitlib', 'bossy', 'params.registry.json')
    m = re.search(r'default=(\d+(?:\.\d+)?)', str((_once(rf, lambda: read_json(rf, {})).get('params') or {}).get(key) or ''))
    d = (float(m[1]) if '.' in m[1] else int(m[1])) if m else 0
    v = _params.resolve(key, d, '', st, osp.normpath(kit))[0]
    if not isinstance(v, (int, float)) or isinstance(v, bool):   # a string / null pin: the registry default
        v = d
    return int(v) if isinstance(v, float) and v.is_integer() else v
