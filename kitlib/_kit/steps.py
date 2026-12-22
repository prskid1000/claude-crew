"""steps.py: the one step resolver (owner 2026-12-16: every step one leaf, one key): registry, layers, org locks, kind / repo maps, run pins.
Sections: L10-54 registry · L57-116 resolve · L119-154 read · L157-213 flow
Usage: from _kit.steps import step, step_on, step_gate, off_under, flow_lines (no CLI: kitbag.py flow --steps); workflows: prelude stepOn(k, a) over CONFIG steps (launch.workflow_steps).
Inputs: kitlib/bossy/steps.registry.json; the settings layers (_kit.config.layers). Outputs: values only.
Exit codes: none (library)."""
import functools, json, re
import os.path as osp


# ---- registry: steps.registry.json entries and the old key names they replace
REG_FILE = osp.join('kitlib', 'bossy', 'steps.registry.json')
OFF = ('off', 'none', '', 0, False, None)   # step_on: a leaf with one of these values is skipped


@functools.lru_cache(maxsize=4)
def _file(kit=None):
    try:
        with open(osp.join(kit, REG_FILE) if kit else osp.join(osp.dirname(osp.dirname(osp.abspath(__file__))), 'bossy', 'steps.registry.json'), encoding='utf-8') as fh:   # the code's own registry
            return json.load(fh)
    except (OSError, ValueError):
        return {}


@functools.lru_cache(maxsize=4)
def registry(kit=None):
    """{key: entry} of every registered step (steps.registry.json steps); a family row (one * in its key, kinds {default: [names]})
    becomes one leaf per name with that default."""
    out = {}
    for k, e in (_file(kit).get('steps') or {}).items():
        if '*' in k and isinstance(e.get('kinds'), dict):
            out.update({k.replace('*', n): dict({x: v for x, v in e.items() if x != 'kinds'}, default=d) for d, ns in e['kinds'].items() for n in ns})
        else:
            out[k] = e
    return out


def renames(kit=None):
    """{old key: new key} a layer value moves by (kitbag.py migrate, SET-RENAMED): a step alias of one entry with no aliasMap."""
    al = [e['alias'] for e in registry(kit).values() if e.get('alias')]
    return {e['alias']: k for k, e in registry(kit).items() if str(e.get('alias') or '').startswith('steps.') and not e.get('aliasMap') and al.count(e['alias']) == 1}


def splits(kit=None):
    """{old key: [new keys]} kitbag.py migrate maps through _alias: an old key with an aliasMap or several leaves (docs.testingDocs)."""
    one, out = renames(kit), {}
    for k, e in registry(kit).items():
        if str(e.get('alias') or '').startswith(('steps.', 'docs.')) and e['alias'] not in one:   # naming.tags.<group> also holds data: never split
            out.setdefault(e['alias'], []).append(k)
    return out


def split_value(key, old_value, kit=None):
    """The value leaf key takes from its old key's value (None: no mapping, the leaf keeps its default)."""
    return _alias(registry(kit).get(key) or {}, old_value)


# ---- resolve: one key through org < user < machine, org locks, kind / repo maps, run pins (class b: its decision; class c: fixed)
def _dot(o, path):
    for p in path.split('.'):
        if not isinstance(o, dict) or p not in o:
            return None
        o = o[p]
    return None if o == '' else o


def _alias(e, av):
    """An old key's value in the new key's modes: aliasMap by value, `has:<x>` for a list holding x, `*` for any other value."""
    am = e.get('aliasMap') or {}
    if not am:
        return av
    if isinstance(av, list):
        return next((v for k, v in am.items() if k.startswith('has:') and k[4:] in av), am.get('*'))
    return am.get(av if isinstance(av, str) else json.dumps(av), am.get('*'))


def resolve(key, reg, conf, ctx=None):
    """{value, source, class, refused, trace, replacement} of one key (steps.registry.json _readme)."""
    e, ctx = (reg or {}).get(key), ctx or {}
    if not e:
        return {'value': None, 'source': 'unregistered', 'class': '', 'refused': False, 'replacement': ''}
    cls, val, src, refused = e.get('class') or 'a', e.get('default'), 'default', False
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    ok = lambda v: (v in e['modes'] and not isinstance(v, bool)) if e.get('modes') else (num(v) and e.get('min', v) <= v <= e.get('max', v)) if e.get('type') == 'number' \
        else isinstance(v, bool) if e.get('type') == 'boolean' else isinstance(v, {'list': list, 'map': dict, 'string': str}.get(e.get('type'), object)) and v is not None
    locks = (ctx.get('org') or {}).get('_locks') or {}
    lock = locks.get(key) or (e.get('alias') and locks.get(e['alias']))   # an org lock on the key or its old name: later layers cannot override it
    layers = [(n, c) for n, c in (('org', ctx.get('org')), ('user', ctx.get('user')), ('machine', conf)) if c and not (lock and n != 'org')]
    trace = []
    for n, c in layers:
        if e.get('alias') and (av := _dot(c, e['alias'])) is not None:
            mv = _alias(e, av)
            trace.append((f'{n} alias', av))
            if ok(mv):
                val, src = mv, f'{n} alias {e["alias"]}'
        if (cv := _dot(c, key)) is not None:
            trace.append((n, cv))
            if ok(cv):
                val, src = cv, n
    names = [key] + ([e['alias']] if e.get('alias') and not e.get('aliasMap') else [])   # a byKind / byRepo row under the old name counts
    by = lambda m, x: next((v for _, c in reversed(layers) for n in names if (v := ((_dot(c, f'steps.{m}') or {}).get(x) or {}).get(n)) is not None), None)
    if not lock and ctx.get('kind') and ok(kv := by('byKind', ctx['kind'])):
        val, src = kv, f'kind {ctx["kind"]}'
    rv = [(r, by('byRepo', r)) for r in ([] if lock else ctx.get('repos') or [])]
    if rv := [(r, v) for r, v in rv if ok(v)]:
        rank = (lambda v: e['modes'].index(v)) if e.get('modes') else (lambda v: v) if e.get('strict') == 'min' else (lambda v: -v) if num(rv[0][1]) else (lambda v: 0)
        r, val = min(rv, key=lambda x: rank(x[1])); src = f'repo {r}'
    run = ctx.get('run') or {}
    if (sv := (run.get('steps') or {}).get(key)) is not None:
        if cls == 'c' or lock or (cls == 'b' and not run.get('stepsDecision')) or not ok(sv):
            refused = True
        else:
            val, src = sv, 'run'
    if cls == 'c' and val != e.get('default'):
        val, src = e.get('default'), 'clamp (class c)'
    return {'value': val, 'source': src + (f' (locked: {lock})' if lock and src.startswith('org') else ''), 'class': cls, 'refused': refused, 'trace': trace,
            'replacement': ((e.get('off') or {}).get('say') or '') if val == 'off' else ''}


# ---- read: step (value), step_on (runs?), step_gate (block | warn | off)
def step(key, kind='', repos=(), run=None, info=False, cfg=None, kit=None):
    """A step key's value through every layer; cfg: a caller's own config dict as the only layer (tests, a passed config), except
    an org lock (on the key or its old name): the org layer still holds it, every route."""
    if cfg is None:
        from .config import layers
        ly = dict(layers(kit))
        conf, org, user = ly.get('machine'), ly.get('org') or None, ly.get('user') or None
    else:
        from .config import org_dir, read_org_config
        o = read_org_config(org_dir(kit))
        conf, org, user = cfg, (o if isinstance(o, dict) and o.get('_locks') else None), None
    r = resolve(key, registry(kit), conf, {'kind': kind, 'repos': list(repos or []), 'run': run, 'org': org, 'user': user})
    return r if info else r['value']


def step_on(key, **ctx):
    """True when the leaf runs: its value is not off / none / 0 (an unregistered key: off, so a typo never turns a step on)."""
    v = step(key, **ctx)
    return not (v in OFF or v == [] or v == {})


def step_gate(key, **ctx):
    """A gate leaf's mode: block | warn | off (an on / off leaf: on = block)."""
    v = step(key, **ctx)
    return v if v in ('block', 'warn') else 'off' if (v in OFF or v == []) else 'block'


def off_under(family, **ctx):
    """The leaves of one family (steps.docs.) that step_on skips, as their last name part: ('testing-doc', 'goals')."""
    return tuple(k[len(family):] for k in registry(ctx.get('kit')) if k.startswith(family) and not step_on(k, **ctx))


def reload():
    _file.cache_clear()
    registry.cache_clear()


# ---- flow: the dev / test sequence rendered from the stage leaves' values (kitbag.py flow --steps, note inject, start_context)
FLOWS = ('dev', 'test')


def _shown(v):
    """A value as label text; a map grouped by value, a group over 3 keys as its count (one line stays short)."""
    if isinstance(v, dict):
        by = {}
        for k, x in v.items():
            by.setdefault(str(x), []).append(str(k))
        return ', '.join(f"{', '.join(ks) if len(ks) <= 3 else len(ks)} {x}" for x, ks in by.items())
    return 'all' if v is True else (', '.join(map(str, v)) if len(v) <= 3 else str(len(v))) if isinstance(v, list) else str(v)


def _fill(label, val):
    """A label with `{key}` values; a `[...]` part drops when a key in it is empty, off or unset."""
    def part(m):
        vals = [val(k) for k in re.findall(r'\{([\w.-]+)\}', m.group(1))]
        return '' if any(v in OFF or v == [] or v == {} for v in vals) else re.sub(r'\{([\w.-]+)\}', lambda x: _shown(val(x.group(1))), m.group(1))
    return re.sub(r'\{([\w.-]+)\}', lambda x: _shown(val(x.group(1))), re.sub(r'\[([^\[\]]*)\]', part, label))


def flow_line(flow, repos=(), over=None, kit=None):
    """`FLOW <flow>: a -> b -> ...`: each stage (registry flow / order / label, _flow) labelled by its value through every layer
    (over: a run's pins or a mode's values win); a label per value ('' drops the stage), or one text shown unless the value is off
    (a fixed stage has none); a `_drops` value drops the stages it names."""
    from .config import setting
    from .config import layers
    src = kit if registry(kit) else None   # a kit folder without the registry (a test fixture): the code's own, the kit's layers
    reg, over, ly, fl = registry(src), over or {}, dict(layers(kit)), _file(src).get('_flow') or {}
    ctx = {'repos': list(repos or ()), 'org': ly.get('org') or None, 'user': ly.get('user') or None,
           'run': {'steps': {k: v for k, v in over.items() if k in reg}, 'stepsDecision': True}}   # over as run pins: class c, org locks still hold
    val = lambda k: resolve(k, reg, ly.get('machine'), ctx)['value'] if k in reg else over[k] if k in over else setting(k, (fl.get(k) or {}).get('default'), kit)
    rows = sorted([(e['order'], k, e) for k, e in {**reg, **fl}.items() if isinstance(e, dict) and e.get('flow') == flow], key=lambda r: r[0])
    parts, drop = [], set()
    for _, key, e in rows:
        lb, v = e['label'], val(key)
        if key in drop:
            continue
        if isinstance(lb, str):
            text = '' if v is not None and (v in OFF or v == 'none') else lb
        else:
            text = lb.get(v if isinstance(v, str) else json.dumps(v), lb.get('*', ''))
            drop |= set((lb.get('_drops') or {}).get(v) or [])
            text += lb.get('_more', '') if text else ''
        if text:
            parts.append(_fill(text, val))
    return f'FLOW {flow}: ' + ' -> '.join(parts)


def flow_lines(flows=FLOWS, repos=(), over=None, kit=None):
    """The FLOW line per flow, then `FLOW <flow> repo <r>: ...` for each repo whose byRepo values change it."""
    out = []
    for fl in flows:
        base = flow_line(fl, (), over, kit)
        out += [base] + [f'FLOW {fl} repo {r}: ' + own.split(': ', 1)[1] for r in repos or () if (own := flow_line(fl, (r,), over, kit)) != base]
    return out
