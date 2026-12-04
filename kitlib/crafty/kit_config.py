"""kit_config.py: the kit's settings layers for hooks and pokey (port of kit_config.py; SETUP.md "Org layer").
Usage: import kit_config (sys.path holds <kit>/skills/crafty; it adds <kit>/skills for _kit), then kit_config.kit_param(kit, key).
kit_config(kit) = org (person-keyed settings dropped) < personal < machine, org _locks win (_kit.config, one home);
kit_param(kit, key) = _kit.params.param without context: KIT_PARAM_<KEY>, a layer pin, a param pin, learned, else the registry default.
Light imports only (hooks run it on every tool call). Exit codes: none (a module).
"""
import json, os, re, sys
import os.path as osp

if osp.dirname(osp.dirname(osp.abspath(__file__))) not in sys.path:   # a hook imports this as a sibling: _kit lives in skills/
    sys.path.append(osp.dirname(osp.dirname(osp.abspath(__file__))))
from _kit import config as _config, paths as _paths


def _read_json(f):
    try:
        with open(f, encoding='utf-8-sig') as h:
            return json.load(h)
    except (OSError, ValueError):
        return {}


def main_kit(kit):
    """A worktree (.git is a file): the main clone; else the kit itself."""
    return _paths.main_clone(kit)


merge_cfg = _config.merge_config
cfg_at = _config.cfg_at


def org_config(kit):
    return _config.read_org_config(_config.org_dir(kit)) or {}


def kit_config(kit):
    """The merged settings of a kit (a copy: callers may change it)."""
    return json.loads(json.dumps(_config.effective(osp.normpath(kit))))


def test_mark(cfg):
    """testTraffic (owner 2026-12-02): every kit request names its sender <run>/<agent> in the User-Agent (browsers, API) and a header
    (API only: a custom header in a browser forces CORS preflights). None when testTraffic.mark is false."""
    m = (cfg or {}).get('testTraffic') or {}
    if m.get('mark') is False:
        return None
    ident = '/'.join(x for x in (os.environ.get('KIT_RUN'), os.environ.get('CLAUDE_AGENT') or os.environ.get('KIT_AGENT')) if x) or 'main'
    ident = re.sub(r'[^\w./-]', '-', ident)
    header = m.get('header') or ''
    return {'header': header if re.fullmatch(r'[A-Za-z0-9-]+', header) else 'X-Kit-Test', 'id': ident, 'ua': f" {m.get('userAgent') or 'kit-test'} ({ident})"}


def kit_pin(kit, key):
    v = cfg_at(kit_config(kit), key)
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def param_hot(sf, hf):
    """_kit.params.hot: the small copy of the param state when built from the state as it is now (src = .NET ticks | size)."""
    try:
        st = os.stat(sf)
        h = _read_json(hf)
        return h if h.get('src') == f'{st.st_mtime_ns // 100 + 621355968000000000}|{st.st_size}' else None
    except OSError:
        return None


_MEMO = {}


def _once(k, make):
    if k not in _MEMO:
        _MEMO[k] = make()
    return _MEMO[k]


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def kit_param(kit, key):
    try:   # this kit: _kit.params.param (Get-KitParam); another kit path (tests, a worktree): the local read below
        from _kit import params as _params, paths as _kp
        if osp.normcase(osp.normpath(kit)) == osp.normcase(osp.normpath(_kp.KIT_DIR)):
            return _params.param(key)
    except (ImportError, NotImplementedError):
        pass
    try:
        env = float(os.environ.get('KIT_PARAM_' + re.sub(r'\W', '_', key).upper()) or 0)
    except ValueError:
        env = 0
    if env:
        return int(env) if env.is_integer() else env
    cfg = _once(f'cfg|{kit}', lambda: _config.effective(osp.normpath(kit)))
    pin = cfg_at(cfg, key)
    if _num(pin):
        return pin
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
    v = ((st.get('pins') or {}).get(f'{key}|') or {}).get('value')
    if v is None and str((cfg.get('params') or {}).get('learning', 'on')) != 'off':
        v = (((st.get('byKey') or {}).get(key) or {}).get('_') or {}).get('value')
    if _num(v):
        return v
    rf = osp.join(kit, 'kitlib', 'bossy', 'params.registry.json')
    m = re.search(r'default=([\d.]+)', str((_once(rf, lambda: _read_json(rf)).get('params') or {}).get(key) or ''))
    try:
        return float(m.group(1)) if m and '.' in m.group(1) else int(m.group(1)) if m else 0
    except ValueError:
        return 0
