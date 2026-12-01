"""kitbag_settings.py (plugin): the settings catalog and the one settings writer (owner 2026-12-01 "make it editable", "make all
settings one", facets and a control per type).

  python -X utf8 skills/bossy/kitbag.py settings list [--where <facet>=<v>,<v>]... [--q "<words>"] [--group <g>] [--changed] [--kind <k>] [--repo <r>] [--json]
  python -X utf8 skills/bossy/kitbag.py settings facets [--json]   # counts per facet; dead (unread params) and duplicate (two registries) candidates
  python -X utf8 skills/bossy/kitbag.py settings explain <key> [--kind k] [--repo r] [--json]   # each layer's value and the winner (any config key)
  python -X utf8 skills/bossy/kitbag.py settings set <key> <value> [--kind k | --repo r] [--layer personal|machine|org] [--decision <id>] [--why "<text>"]
  python -X utf8 skills/bossy/kitbag.py settings reset <key> [--kind k | --repo r] [--layer personal|machine|org] [--why "<text>"]
  python -X utf8 skills/bossy/kitbag.py settings open           # no server (owner 2026-12-01): prints where to view and change keys

Keys: every entry of steps.registry.json, params.registry.json and kit.example.json (steps.registry.json _facets: maps, ordered,
skip). Facets: audience and kind (_facets rules, lint STEP-META), layer (each layer setting it; the winner), class, state (changed,
week, locked, unused, duplicate, secret, learned, collecting: no measurement yet or under 5 observations; a learned key's doc: rule,
source, window, clamp); a control per type (control_of; an entry's own `control` must fit its type).
set / reset validate (modes, type, range, port, URL, a machine-layer path exists) and refuse class c, an org-locked key and a
secret; a class b key off needs --decision <id> (the owner's own dashboard edit is the owner's word, who owner-ui). Layers: personal
(kit.personal.local.json; the default) | machine (kit.local.json; the default for machine keys and where a key already lives) |
org (org/kit.org.json, committed and pushed to the org repo's origin on gitHost, never a kit remote; person-keyed keys refused).
Each write: a lock, a .bak copy (bak_name; org: git is the backup), the key set in place (order, _readme, indent kept), an atomic
replace, one params-changes line (at, key, ctx, from, to, why, who, via). Learned tunables also: bossy.ps1 param pin|unpin|reset.
Exit codes: 0 ok · 1 refused · 2 usage error.
Sections: L28 catalog · L221 rows · L345 check · L390 write
"""
import datetime, json, os, re, sys
import os.path as osp
from fnmatch import fnmatchcase

# ---- catalog: every key once (step > param > config), its type, facets and control; static (registries + kit.example.json)
SECRET = re.compile(r'(?i)(?:^|\.)(?:token|\w*(?:password|secret|apikey|api_key)\w*)$')   # the last key word: a token count is no secret
EXAMPLE_JSON = 'skills/crafty/kit.example.json'
DURATION = {'ms': 0.001, 's': 1, 'min': 60, 'h': 3600, 'd': 86400}
CONTROLS = {'boolean': {'toggle'}, 'modes': {'toggle', 'segmented', 'dropdown'}, 'number': {'slider', 'number', 'duration', 'port'},
            'list': {'chips', 'order', 'range', 'json'}, 'map': {'map', 'json'}, 'string': {'text', 'template', 'path', 'url'}, 'any': {'json'}}
FACETS = ('audience', 'kind', 'layer', 'class', 'state')
WRITE_LAYERS = ('personal', 'machine', 'org')


def facet_rules(kit=None):
    return (load_json(osp.join(kit or KIT_DIR, STEPS_JSON))[0] or {}).get('_facets') or {}


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f.is_integer() else f


def _placeholder(v):
    """An example value that only shows the shape (<...>, /path/to/..., a map keyed <target>): no default."""
    if isinstance(v, str):
        return bool(re.match(r'^<.*>$|^/path/to/', v))
    if isinstance(v, dict):
        ks = [k for k in v if not k.startswith('_')]
        return bool(ks) and all(_placeholder(k) for k in ks)
    return isinstance(v, list) and bool(v) and all(_placeholder(x) for x in v)


def _base(v):
    return 'map' if isinstance(v, dict) else 'boolean' if isinstance(v, bool) else 'number' if isinstance(v, (int, float)) \
        else 'list' if isinstance(v, list) else 'string' if isinstance(v, str) else 'any'


def config_doc(key, docs, readme):
    """A config key's doc: the docs/reference/configuration.md row (_doc) naming it or its parent, else the nearest _readme; a long shared text
    is cut to the clauses naming the key's last word."""
    best = ''
    for names, text in docs.items():
        for n in re.split(r',\s*', names):
            n = n.strip('` ')
            if n and (key == n or key.startswith(n + '.')) and len(n) > len(best.split('\0')[0]):
                best = n + '\0' + text
    if best.split('\0')[0] == key:
        return best.split('\0', 1)[1]
    text = best.split('\0', 1)[1] if best else readme or ''
    last = key.rsplit('.', 1)[-1]
    parts = [p for p in re.split(r';\s+', text) if re.search(r'\b' + re.escape(last) + r'\b', p)]
    return '; '.join(parts) if parts and len(text) > 160 else text


def catalog(kit=None):
    """{key: {key, origin step|param|config, base, default, example, modes, min, max, unit, doc, group, class, entry, learned}}."""
    kit = kit or KIT_DIR
    reg = load_json(osp.join(kit, STEPS_JSON))[0] or {}
    fr = reg.get('_facets') or {}
    out = {}
    for key, e in (reg.get('steps') or {}).items():
        out[key] = {'key': key, 'origin': 'step', 'base': 'modes' if e.get('modes') else e.get('type') or 'any', 'default': e.get('default'),
                    'modes': e.get('modes'), 'min': e.get('min'), 'max': e.get('max'), 'unit': e.get('unit', ''), 'doc': e.get('doc', ''),
                    'group': e.get('group', ''), 'class': e.get('class') or 'a', 'entry': e, 'needs': e.get('needs') or [], 'reads': e.get('reads') or []}
    for key, s in ((load_json(osp.join(kit, PARAMS_JSON))[0] or {}).get('params') or {}).items():
        if key in out:
            continue
        sp, unit = param_spec(s), param_spec(s).get('unit', '')
        lo, hi = _num(sp.get('floor')), _num(sp.get('ceil'))
        if unit in ('ratio', 'share'):
            lo, hi = 0 if lo is None else lo, 1 if hi is None else hi
        elif unit == '%':
            lo, hi = 0 if lo is None else lo, 100 if hi is None else hi
        how, d = sp.get('how', ''), _num(sp.get('default')) or 0
        rule = ' '.join(f'{x}={sp[x]}' for x in ('q', 'k', 'up', 'down', 'min', 'safe') if x in sp)
        # the learner's range (lib.ps1 Get-KitParamClamp); the owner's own value may sit outside it
        top = _num(sp.get('ceil')) or (min(100, 4 * d) if unit == '%' else 1 if d <= 1 and (unit in ('ratio', 'share') or sp.get('src') == 'share') else 4 * d)
        top = min(top, _num(sp['cap'])) if sp.get('cap') else top
        clamp = f'{_num(sp.get("floor")) if sp.get("floor") else _num(round(d / 4, 3))}..{_num(top)}{" (owner cap)" if sp.get("cap") else ""}'
        out[key] = {'key': key, 'origin': 'param', 'base': 'number', 'default': _num(sp.get('default')), 'modes': None, 'min': lo, 'max': hi, 'unit': unit,
                    'doc': (f'owner-set ({sp.get("tier", "fixed")})' if how == 'config' else f'learned: rule {how} {rule}'.rstrip() + f'; source {sp.get("src", "-")}; '
                            f'window {_num(sp.get("win")) or PARAM_WINDOWS.get(sp.get("tier"), 90)} d ({sp.get("tier", "-")}); clamp {clamp}; a value here pins it') + (f', {unit}' if unit else ''),
                    'group': key.split('.')[0], 'class': 'a', 'entry': {}, 'learned': how != 'config', 'needs': [], 'reads': []}
    ex = load_json(osp.join(kit, EXAMPLE_JSON))[0] or {}
    docs, maps, skip = ex.get('_doc') or {}, set(fr.get('maps') or []), set(fr.get('skip') or [])

    def walk(o, path, readme):
        for k, v in o.items():
            key = f'{path}.{k}' if path else k
            if k.startswith('_') or key in skip or (isinstance(v, dict) and v and all(x.startswith('_') for x in v)):   # docs only: defaults in a registry
                continue
            rd = (v.get('_readme') if isinstance(v, dict) else None) or readme
            if isinstance(v, dict) and [x for x in v if not x.startswith('_')] and key not in maps:
                walk(v, key, rd)
            elif key not in out or (isinstance(v, dict) and out[key]['origin'] == 'param'):   # a per-target map over a param (deploy.minIntervalHours)
                v = {x: y for x, y in v.items() if not x.startswith('_')} if isinstance(v, dict) else v
                out[key] = {'key': key, 'origin': 'config', 'base': _base(v), 'default': None if _placeholder(v) else v, 'example': v if _placeholder(v) else None,
                            'modes': None, 'min': None, 'max': None, 'unit': '', 'doc': config_doc(key, docs, rd), 'group': key.split('.')[0], 'class': 'a',
                            'entry': {}, 'needs': [], 'reads': []}
    walk(ex, '', '')
    return out


def facets_of(c, fr):
    """(audience, kind): the entry's own, else the first _facets rule (a glob, or its parent for a `x.*` rule); kind '' -> unit, key word, type."""
    e, key = c.get('entry') or {}, c['key']
    hit = next((r for r in fr.get('rules') or [] if fnmatchcase(key, r[0]) or (r[0].endswith('.*') and key == r[0][:-2])), None)
    kind = e.get('kind') if e.get('kind') in (fr.get('kinds') or []) else (hit[2] if hit and len(hit) > 2 else '') \
        or (fr.get('kindByUnit') or {}).get(c.get('unit') or '') \
        or next((k for rx, k in fr.get('kindByWord') or [] if re.search(rx, key.rsplit('.', 1)[-1])), '') \
        or {'boolean': 'flag', 'number': 'limit', 'modes': 'policy'}.get(c['base'], 'policy')
    return e.get('audience') or (hit[1] if hit else ''), kind


def control_of(c, fr, kind='', value=None):
    """The editor for a key's type and range (owner 2026-12-01 "controls"); an entry's own `control` wins (lint: it must fit the type)."""
    b, key, d = c['base'], c['key'], c['default'] if c.get('default') not in (None, [], {}) else c.get('example') or value
    if (c.get('entry') or {}).get('control'):
        return c['entry']['control']
    if b == 'boolean' or (b == 'modes' and sorted(map(str, c['modes'])) == ['off', 'on']):
        return 'toggle'
    if b == 'modes':
        return 'segmented' if len(c['modes']) <= 4 else 'dropdown'
    if b == 'number':
        return 'port' if re.search(r'(?i)port$', key) else 'duration' if c.get('unit') in DURATION else \
            'slider' if c.get('min') is not None and c.get('max') is not None else 'number'
    if b == 'list':
        d = d or []
        return 'json' if any(isinstance(x, (dict, list)) for x in d) else 'order' if key in (fr.get('ordered') or []) else \
            'range' if len(d) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in d) else 'chips'
    if b == 'map':
        return 'map'
    if b == 'string':
        s = str(d or '')
        fs = re.search(r'(?i)(path|dir|root)s?$', key) or re.match(r'([A-Za-z]:)?[\\/]|~', s)   # a file system path (not a host or an id)
        return 'url' if re.match(r'https?://', s) else 'template' if re.search(r'\{\{?[\w.#-]+\}?\}', s) else 'path' if kind == 'path' and fs else 'text'
    return 'json'


def meta_problems(kit):
    """STEP-META: every key has a known audience and kind; rules and views name known facets; an entry's control fits its type."""
    fr, out = facet_rules(kit), []
    aud, kinds = set(fr.get('audiences') or []), set(fr.get('kinds') or [])
    if not fr:
        return [f'{STEPS_JSON}: no _facets (audiences, kinds, rules)']
    for r in fr.get('rules') or []:
        if len(r) != 3 or r[1] not in aud or (r[2] and r[2] not in kinds):
            out.append(f'_facets rule {json.dumps(r)}: [glob, audience, kind or ""] from audiences / kinds')
    for name, v in (fr.get('views') or {}).items():
        if set(v) - set(FACETS) - {'q'}:
            out.append(f'_facets view "{name}": facets are {", ".join(FACETS)}, q')
    for c in catalog(kit).values():
        a, k = facets_of(c, fr)
        if a not in aud:
            out.append(f'{c["key"]}: no audience (an _facets rule or the entry\'s own audience)')
        if k not in kinds:
            out.append(f'{c["key"]}: kind "{k}" is not one of _facets kinds')
        ctl = (c.get('entry') or {}).get('control')
        if ctl and ctl not in CONTROLS.get(c['base'], set()):
            out.append(f'{c["key"]}: control {ctl} does not fit its type {c["base"]} ({", ".join(sorted(CONTROLS.get(c["base"], [])))})')
    return out


def lint_hook(k, problems, flags):
    for p in meta_problems(k.dir):
        problems.append(('STEP-META', STEPS_JSON, p))


_CAND = {}


def candidates(kit=None):
    """(dead, dup): params no tracked code names (literal or a built family key), keys with a default in two registries."""
    kit = kit or KIT_DIR
    if kit in _CAND:
        return _CAND[kit]
    params = (load_json(osp.join(kit, PARAMS_JSON))[0] or {}).get('params') or {}
    steps = (load_json(osp.join(kit, STEPS_JSON))[0] or {}).get('steps') or {}
    ex = load_json(osp.join(kit, EXAMPLE_JSON))[0] or {}
    texts = {f: read(osp.join(kit, f)) for f in tracked(kit) if f.endswith(('.ps1', '.py', '.mjs', '.js')) and not f.startswith('tests/')}
    code = '\n'.join(texts.values())
    _CAND[kit + '|nosrc'] = set(param_unmeasured(texts=texts))
    dead = {key for key in params if key not in code and not re.search(re.escape(key.rsplit('.', 1)[0]) + r'''\.(?:[{$]|['"]\s*\+)''', code)}
    dup = {}
    for key in set(params) | set(steps):
        srcs = [(n, d) for n, d in (('params', _num(param_spec(params[key]).get('default')) if key in params else None),
                                     ('steps', steps.get(key, {}).get('default')), ('kit.example.json', None if _placeholder(cfg_at(ex, key)) else cfg_at(ex, key))) if d is not None]
        if len(srcs) > 1:
            dup[key] = srcs
    _CAND[kit] = (dead, dup)
    return _CAND[kit]


# ---- rows: each key's value through the layers, its facets, state, control and save layer (dashboard + settings list)
def layer_file(layer, kit=None):
    """The file a layer writes: machine = kit.local.json, personal = kit.personal.local.json (main clone's), org = org/kit.org.json."""
    if layer == 'org':
        return osp.join(org_dir(kit or KIT_DIR), 'kit.org.json')
    name = 'kit.local.json' if layer == 'machine' else PERSONAL_JSON
    return local_config_path(kit or KIT_DIR, name) or osp.join(main_clone(kit or KIT_DIR), 'skills', 'crafty', name)


def raw_layer(layer):
    p = layer_file(layer)
    return (load_json(p)[0] or {}) if osp.isfile(p) else {}


def resolve(key, kind=None, repos=()):
    return step_resolve(key, steps_registry(), raw_layer('machine'), {'kind': kind, 'repos': list(repos), 'org': org_config(), 'personal': raw_layer('personal')})


def last_changes():
    """key -> its last params-changes line (at, who, from, to)."""
    out, f = {}, log_file('params-changes')
    if osp.isfile(f):
        for line in open(f, encoding='utf-8', errors='replace'):
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get('key'):
                out[e['key']] = {x: e.get(x) for x in ('at', 'who', 'from', 'to', 'ctx')}
    return out


def changed_since(days, last=None):
    since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    out = set()
    for key, e in (last if last is not None else last_changes()).items():
        try:
            if datetime.datetime.fromisoformat(str(e.get('at')).replace('Z', '+00:00')) >= since:
                out.add(key)
        except ValueError:
            continue
    return out


def _sets(key, ly, alias=None):
    """The layers that set a key, byKind / byRepo maps too."""
    got = [n for n, c in ly if cfg_at(c, key) is not None or (alias and cfg_at(c, alias) is not None)]
    for _, c in ly:
        for m in ('byKind', 'byRepo'):
            if any(isinstance(v, dict) and key in v for v in (cfg_at(c, f'steps.{m}') or {}).values()):
                got.append(m)
    return list(dict.fromkeys(got))


def rows(group=None, changed=False, kind=None, repos=(), dead_check=True):
    """[{key, value, default, source, layer, layers, class, group, audience, kind, state, control, target, locked, secret, doc, ...}]."""
    fr, cat, reg = facet_rules(), catalog(), steps_registry()
    ly = config_layers(KIT_DIR)
    lyd, eff = dict(ly), resolve_config(ly)
    locks = lyd['org'].get('_locks') or {}
    last = last_changes()
    week = changed_since(7, last)
    dead, dup = candidates() if dead_check else (set(), {})
    pst = (load_json(kit_path('param-state'))[0] or {}).get('byKey') or {}
    # learning: collecting = a learned key no code observes yet, or no context with enough observations
    collecting = _CAND.get(KIT_DIR + '|nosrc', set()) | {x for x, c in cat.items() if c.get('learned') and
                                            not any((e or {}).get('n', 0) >= 5 for e in (pst.get(x) or {}).values())}
    out = []
    for key, c in cat.items():
        if group and not str(c['group']).lower().startswith(group.lower()):
            continue
        lock = locks.get(key)
        if c['origin'] == 'step':
            r = step_resolve(key, reg, lyd['machine'], {'kind': kind, 'repos': list(repos), 'org': lyd['org'], 'personal': lyd['personal']})
            value, src, cls = r['value'], r['source'], r['class']
        else:
            sets = [n for n, v in ly if cfg_at(v, key) is not None]
            value, cls = cfg_at(eff, key) if sets else None, 'a'
            value = c['default'] if value is None else value
            src = f'org (locked: {lock})' if lock and 'org' in sets else sets[-1] if sets and not lock else 'default'
        if changed and src == 'default':
            continue
        head = src.split(' ')[0]
        layer = {'kind': 'byKind', 'repo': 'byRepo', 'clamp': 'default'}.get(head, head)
        secret = bool(c['entry'].get('secret') or SECRET.search(key))
        aud, knd = facets_of(c, fr)
        state = [s for s, on in (('changed', layer != 'default'), ('week', key in week), ('locked', bool(lock)), ('unused', key in dead),
                                 ('duplicate', key in dup), ('secret', secret), ('learned', bool(c.get('learned'))), ('collecting', key in collecting)) if on]
        odd = value is not None and c['base'] in ('list', 'map', 'number', 'boolean', 'string') and _base(value) != c['base']   # holdMerge: true over a list
        ctl = 'locked' if cls == 'c' or lock or secret else 'json' if odd else control_of(c, fr, knd, value)
        out.append({'key': key, 'value': ('(set)' if value not in (None, '') else '') if secret else value, 'default': c['default'], 'example': c.get('example'),
                    'source': src, 'layer': layer, 'layers': _sets(key, ly, c['entry'].get('alias')) or ['default'], 'class': cls, 'group': c['group'],
                    'origin': c['origin'], 'base': c['base'], 'modes': c['modes'], 'min': c['min'], 'max': c['max'], 'unit': c['unit'],
                    'audience': aud, 'kind': knd, 'state': state, 'control': ctl, 'doc': c['doc'], 'off': (c['entry'].get('off') or {}).get('say', ''),
                    'locked': lock or ('class c (fixed)' if cls == 'c' else 'a secret: never shown or written here' if secret else ''), 'secret': secret,
                    'target': layer if layer in ('personal', 'machine') else 'machine' if aud == 'machine' else 'personal',
                    'last': last.get(key), 'needs': c['needs'], 'reads': c['reads'], 'dup': dup.get(key)})
    return out


def match(row, want):
    """AND across facets, OR within one (layer: any layer that sets it); q: every word in key, doc or value."""
    for fc, vals in want.items():
        vals = [v for v in vals if v]
        if not vals:
            continue
        if fc == 'q':
            hay = f'{row["key"]} {row.get("doc", "")} {json.dumps(row.get("value"))}'.lower()
            if not all(w.lower() in hay for v in vals for w in v.split()):
                return False
        elif not set(vals) & set(row['layers'] if fc == 'layer' else row['state'] if fc == 'state' else [str(row.get(fc))]):
            return False
    return True


def facet_counts(rs):
    out = {f: {} for f in FACETS}
    for r in rs:
        for f in FACETS:
            for v in r['layers'] if f == 'layer' else r['state'] if f == 'state' else [str(r[f])]:
                out[f][v] = out[f].get(v, 0) + 1
    return out


# ---- check: is this write allowed (registry, type, range, layer)
def check_value(key, value, decision='', via='cli', layer='machine'):
    """'' when the write is allowed, else why not (unknown, class c, org lock, secret, invalid, class b off without a word)."""
    c = catalog().get(key)
    if not c:
        return f'{key}: not a setting (kitbag.py settings list; {STEPS_JSON}, {PARAMS_JSON}, {EXAMPLE_JSON})'
    e = c['entry']
    if c['class'] == 'c':
        return f'{key}: class c (fixed): {c["doc"]}'
    if e.get('secret') or SECRET.search(key):
        return f'{key}: a secret: never written here'
    if layer == 'org' and any(key == p or key.startswith(p + '.') for p in ORG_PERSONAL):
        return f'{key}: person-keyed: never from the org layer (personal or machine)'
    if layer != 'org' and (lock := (org_config().get('_locks') or {}).get(key)) is not None:
        return f'{key}: locked by the org ({lock}; org/kit.org.json _locks)'
    if value is None:
        return ''
    num = isinstance(value, (int, float)) and not isinstance(value, bool)
    if c['origin'] == 'step':
        if step_resolve(key, {key: e}, {}, {'run': {'steps': {key: value}, 'stepsDecision': 'x'}})['refused']:
            return f'{key}: {json.dumps(value)} is not ' + (f'one of {"|".join(map(str, e["modes"]))}' if e.get('modes') else f'a {e.get("type")} in {e.get("min", "-")}..{e.get("max", "-")}')
        if c['class'] == 'b' and value == 'off' and not decision and via != 'ui':
            return f'{key}: class b off needs --decision <id> (an owner word: bossy.ps1 decide ask); off means: {(e.get("off") or {}).get("say", "")}'
        return ''
    if c['base'] == 'number':
        if not num or value != value:
            return f'{key}: {json.dumps(value)} is not a number'
        if re.search(r'(?i)port$', key) and not (isinstance(value, int) and 1 <= value <= 65535):
            return f'{key}: a port is a whole number 1..65535'
        if (c['min'] is not None and value < c['min']) or (c['max'] is not None and value > c['max']) or (c['min'] is None and c['default'] is not None and c['default'] >= 0 and value < 0):
            return f'{key}: {value} is outside {c["min"] if c["min"] is not None else 0}..{c["max"] if c["max"] is not None else "-"}'
        return ''
    if c['base'] != 'any' and _base(value) not in (c['base'], _base(cfg_at(resolve_config(config_layers(KIT_DIR)), key))):   # or the shape in use (holdMerge: true)
        return f'{key}: {json.dumps(value)[:60]} is a {_base(value)}, the key takes a {c["base"]}'
    fr = facet_rules()
    ctl = control_of(c, fr, facets_of(c, fr)[1])
    if ctl == 'url' and value and not re.match(r'https?://\S+$', value):
        return f'{key}: {value!r} is not an http(s) URL'
    if ctl == 'path' and layer == 'machine':
        for p in value if isinstance(value, list) else [value]:
            if isinstance(p, str) and p and not re.search(r'[<>{}*]', p) and not osp.exists(p):
                return f'{key}: {p} does not exist on this machine'
    return ''


# ---- write: lock, backup, set in place, atomic replace, one log line; org: commit + push to the org repo
def _indent(text):
    m = re.search(r'\n( +)"', text)
    return len(m.group(1)) if m else 1


def write_key(path, dotted, value, remove=False, backup=True):
    """Set (or remove) one dotted key in a JSON file, other keys and their order untouched; -> the old value."""
    with locked(path):
        text = open(path, encoding='utf-8-sig').read() if osp.isfile(path) else '{}\n'   # a BOM (PowerShell 5) reads like load_json
        data = json.loads(text or '{}')
        parts, cur = dotted.split('.'), data
        for p in parts[:-1]:
            if not isinstance(cur.get(p), dict):
                if remove:
                    return None
                cur[p] = {}
            cur = cur[p]
        old = cur.get(parts[-1])
        if remove:
            cur.pop(parts[-1], None)
        else:
            cur[parts[-1]] = value
        if osp.isfile(path) and backup:
            with open(bak_name(path), 'w', encoding='utf-8', newline='') as fh:
                fh.write(text)
        nl = '\r\n' if '\r\n' in text else '\n'
        tmp = f'{path}.tmp-{os.getpid()}'
        os.makedirs(osp.dirname(path) or '.', exist_ok=True)
        with open(tmp, 'w', encoding='utf-8', newline='') as fh:
            fh.write(json.dumps(data, indent=_indent(text), ensure_ascii=False).replace('\n', nl) + nl)
        os.replace(tmp, path)
        return old


def _repo_id(u):
    """host/owner/repo of a remote URL (https, ssh or scp form) for comparing remotes."""
    u = re.sub(r'^\w+://', '', u.strip()).split('@')[-1].replace(':', '/', 1)
    return re.sub(r'(\.git)?/*$', '', u).lower()


def org_ready():
    """'' when the org layer can be written (a git clone with an origin on gitHost, not a kit remote), else why not."""
    d = org_dir(KIT_DIR)
    if not osp.isdir(osp.join(d, '.git')):
        return f'org layer: {d} is no git clone (bossy.ps1 setup clones org.repo; SETUP.md "Org layer")'
    rc, url, _ = git(d, 'remote', 'get-url', 'origin', timeout=20)
    if rc or not url.strip():
        return 'org layer: the org repo has no origin remote'
    rc, kv, _ = git(main_clone(KIT_DIR), 'remote', '-v', timeout=20)
    if _repo_id(url) in {_repo_id(ln.split()[1]) for ln in kv.splitlines() if len(ln.split()) > 1}:
        return 'org layer: its origin is a kit remote (the kit is public): never pushed there'
    host = str(resolve_config(config_layers(KIT_DIR)).get('gitHost') or '')
    if host and not re.search(r'[@/.]' + re.escape(host.split('://')[-1].strip('/')) + r'[:/]', url.strip()):
        return 'org layer: the org repo\'s origin is not on gitHost (org settings go only to the org\'s own git host)'
    return ''


def org_push(key):
    d = org_dir(KIT_DIR)
    for step in (('add', 'kit.org.json'), ('commit', '-m', f'chore(settings): {key} from the owner\'s settings edit', '--', 'kit.org.json')):
        rc, _, err = git(d, *step, timeout=60)
        if rc:   # never a live, uncommitted org value
            git(d, 'reset', '-q', '--', 'kit.org.json', timeout=20)
            git(d, 'checkout', '--', 'kit.org.json', timeout=20)
            return f'org commit failed: {err.strip()[:200]}'
    rc, _, err = git(d, 'push', 'origin', 'HEAD', timeout=90)
    return '' if rc == 0 else f'committed in the org repo, push failed ({err.strip()[:160]}): git -C {d} push origin HEAD'


def default_layer(key):
    """Where a save goes without --layer: the layer already holding the key (machine, personal), else machine for a machine key, else personal."""
    for n in ('machine', 'personal'):
        if cfg_at(raw_layer(n), key) is not None:
            return n
    c = catalog().get(key)
    return 'machine' if c and facets_of(c, facet_rules())[0] == 'machine' else 'personal'


def set_setting(key, value, kind=None, repo=None, layer=None, decision='', why='', via='cli', reset=False):
    """The one writer: validate, write the layer file at the key (or steps.byKind / byRepo), log. -> (0, msg, old) | (1, why, None)."""
    layer = layer or default_layer(key)
    if layer not in WRITE_LAYERS:
        return 1, f'--layer {layer}: {" | ".join(WRITE_LAYERS)}', None
    bad = check_value(key, None if reset else value, decision, via, layer) or (org_ready() if layer == 'org' else '')
    if not bad and layer == 'org' and git(org_dir(KIT_DIR), 'pull', '-q', '--ff-only', timeout=90)[0]:
        bad = 'org layer: git pull --ff-only failed in the org repo (behind or diverged): sync it first'
    if bad:
        return 1, bad, None
    path = layer_file(layer)
    at = f'steps.byKind.{kind}.{key}' if kind else f'steps.byRepo.{repo}.{key}' if repo else key
    if kind or repo:   # a dotted key inside byKind / byRepo: one map entry, not a path
        data = (load_json(path)[0] or {}) if osp.isfile(path) else {}
        m = (((data.get('steps') or {}).get('byKind' if kind else 'byRepo') or {}).get(kind or repo) or {})
        old = m.get(key)
        m = {k: v for k, v in m.items() if k != key} if reset else {**m, key: value}
        write_key(path, f'steps.{"byKind" if kind else "byRepo"}.{kind or repo}', m, backup=layer != 'org')
    else:
        old = write_key(path, key, value, remove=reset, backup=layer != 'org')
    who = 'owner-ui' if via == 'ui' else (os.environ.get('KIT_AGENT') or 'cli')
    kitlog('params-changes', 'change', {'key': key, 'ctx': (f'kind {kind}' if kind else f'repo {repo}' if repo else layer), 'from': old, 'to': None if reset else value,
                                        'why': why or (f'decision {decision}' if decision else ''), 'who': who, 'via': via})
    note = org_push(key) if layer == 'org' else ''
    if note.startswith('org commit failed'):
        return 1, note, None
    order = ('org', 'personal', 'machine')   # last wins
    shadow = next((n for n in reversed(order[order.index(layer) + 1:]) if cfg_at(raw_layer(n), key) is not None), '')
    msg = f'{key}{f" ({at})" if at != key else ""}: {json.dumps(old)} -> {"default" if reset else json.dumps(value)} in {osp.basename(path)}'
    return 0, msg + (f'; {shadow} ({osp.basename(layer_file(shadow))}) still sets it and wins' if shadow and not (kind or repo) else '') + (f'; {note}' if note else ''), old


# ---- explain
def explain_text(key, kind=None, repos=()):
    if ((catalog().get(key) or {}).get('entry') or {}).get('secret') or SECRET.search(key):
        return f'{key}: a secret: never shown here'
    if key not in steps_registry():
        r = settings_explain(key, KIT_DIR)
        return '\n'.join([f"{key}: {json.dumps(r['value'])} from {r['winner']}" + (f" (org lock: {r['locked']})" if r['locked'] else '')] +
                         [f"  {x['layer']}: {'-' if x['value'] is None else json.dumps(x['value'])}" for x in r['layers']])
    r = resolve(key, kind, repos)
    return '\n'.join([f'{key} (class {r["class"]}): {json.dumps(r["value"])} from {r["source"]}', f'  default: {json.dumps(steps_registry()[key].get("default"))}'] +
                     [f'  {n}: {json.dumps(v)}' for n, v in r['trace']] + ([f'  off means: {r["replacement"]}'] if r['replacement'] else []))


# ---- command
def _val(s):
    try:
        return json.loads(s)
    except ValueError:
        return s


def cmd_settings(argv):
    verb, rest = (argv[0], argv[1:]) if argv else ('', [])
    opt = lambda n, d=None: rest[rest.index(n) + 1] if n in rest and rest.index(n) + 1 < len(rest) else d
    many = lambda n: [rest[i + 1] for i, x in enumerate(rest) if x == n and i + 1 < len(rest)]
    repos = many('--repo')
    pos = [x for i, x in enumerate(rest) if not x.startswith('--') and (i == 0 or not rest[i - 1].startswith('--') or rest[i - 1] in ('--changed', '--json'))]
    if verb == 'list':
        want = {'q': many('--q')}
        for w in many('--where'):
            f, _, v = w.partition('=')
            if f not in FACETS:
                print(f'--where {w}: a facet of {", ".join(FACETS)}', file=sys.stderr)
                return 2
            want[f] = want.get(f, []) + v.split(',')
        rs = [r for r in rows(opt('--group'), '--changed' in rest, opt('--kind'), repos, dead_check=any(f == 'state' for f in want)) if match(r, want)]
        if '--json' in rest:
            print(json.dumps(rs, ensure_ascii=False, default=str))
        else:
            for r in rs:
                print(f'{r["key"]} = {json.dumps(r["value"])} ({r["source"]}; class {r["class"]}; {r["audience"]}/{r["kind"]}'
                      f'{"; default " + json.dumps(r["default"]) if r["source"] != "default" else ""})')
        return 0
    if verb == 'facets':
        rs = rows()
        dead, dup = candidates()
        rep = {'keys': len(rs), 'counts': facet_counts(rs), 'dead': sorted(dead), 'duplicate': {k: v for k, v in sorted(dup.items())}}
        if '--json' in rest:
            print(json.dumps(rep, indent=1, default=str))
            return 0
        print(f'{rep["keys"]} keys')
        for f, cs in rep['counts'].items():
            print(f'{f}: ' + ' · '.join(f'{v} {n}' for v, n in sorted(cs.items(), key=lambda x: -x[1])))
        print(f'dead candidates ({len(dead)}; no tracked code names them; list, never delete): ' + (', '.join(sorted(dead)) or 'none'))
        print(f'duplicate candidates ({len(dup)}; a default in two registries): ' + (', '.join(f'{k} ({", ".join(f"{n} {json.dumps(d)}" for n, d in v)})' for k, v in sorted(dup.items())) or 'none'))
        return 0
    if verb == 'explain' and pos:
        if '--json' in rest and pos[0] not in steps_registry():
            print(json.dumps(settings_explain(pos[0], KIT_DIR), indent=1))
            return 0
        print(explain_text(pos[0], opt('--kind'), repos))
        return 0
    if verb in ('set', 'reset') and pos and (verb == 'reset' or len(pos) > 1):
        rc, msg, _ = set_setting(pos[0], None if verb == 'reset' else _val(pos[1]), opt('--kind'), repos[0] if repos else None, opt('--layer'),
                                 opt('--decision', ''), opt('--why', ''), 'cli', verb == 'reset')   # ui = the panel's own click only
        print(msg, file=sys.stderr if rc else sys.stdout)
        return rc
    if verb == 'open':
        print('settings: no server; view keys in the dashboard\'s Settings section (supervise-report.html); change one: kitbag.py settings set <key> <value>')
        return 0
    print(__doc__.split('\n\n')[1], file=sys.stderr)
    return 2


COMMANDS = {'settings': cmd_settings}
ARGS = {'settings': ({'--changed', '--json'}, {'--group', '--kind', '--repo', '--layer', '--decision', '--why', '--where', '--q'}, False)}
