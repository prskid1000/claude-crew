"""kitbag_settings.py (plugin): the Settings panel and the one settings writer (owner 2026-12-01 "make it editable", "make all
settings one", facets and a control per type).

  python -X utf8 skills/bossy/kitbag.py settings list [--where <facet>=<v>,<v>]... [--q "<words>"] [--group <g>] [--changed] [--kind <k>] [--repo <r>] [--json]
  python -X utf8 skills/bossy/kitbag.py settings facets [--json]   # counts per facet; dead (unread params) and duplicate (two registries) candidates
  python -X utf8 skills/bossy/kitbag.py settings explain <key> [--kind k] [--repo r] [--json]   # each layer's value and the winner (any config key)
  python -X utf8 skills/bossy/kitbag.py settings set <key> <value> [--kind k | --repo r] [--layer personal|machine|org] [--decision <id>] [--why "<text>"]
  python -X utf8 skills/bossy/kitbag.py settings reset <key> [--kind k | --repo r] [--layer personal|machine|org] [--why "<text>"]
  python -X utf8 skills/bossy/kitbag.py settings open           # the owner's panel: serve detached (a running one is replaced), the browser opens it
  python -X utf8 skills/bossy/kitbag.py settings serve [--open]  # the panel server in the foreground: 127.0.0.1, a random port, idle exit settings.idleMinutes
  python -X utf8 skills/bossy/kitbag.py settings page [--out <file>]   # the panel as one static file (read-only: a save shows its command; ui-check)

Keys: every entry of steps.registry.json, params.registry.json and kit.example.json (steps.registry.json _facets: maps, ordered,
skip). Facets: audience and kind (_facets rules, lint STEP-META), layer (each layer setting it; the winner), class, state (changed,
week, locked, unused, duplicate, secret, learned); a control per type (control_of; an entry's own `control` must fit its type).
set / reset validate (modes, type, range, port, URL, a machine-layer path exists) and refuse class c, an org-locked key and a
secret; a class b key off needs --decision <id> (the panel's own click is the owner's word, who owner-ui). Layers: personal
(kit.personal.local.json; the default) | machine (kit.local.json; the default for machine keys and where a key already lives) |
org (org/kit.org.json, committed and pushed to the org repo's origin on gitHost, never a kit remote; person-keyed keys refused).
Each write: a lock, a .bak copy (bak_name; org: git is the backup), the key set in place (order, _readme, indent kept), an atomic
replace, one params-changes line (at, key, ctx, from, to, why, who, via). Learned tunables also: bossy.ps1 param pin|unpin|reset.
Server: Host and Origin checked, a one-time path token -> an HttpOnly SameSite=Lax cookie, JSON-only POST, no CORS.
Exit codes: 0 ok · 1 refused · 2 usage error.
Sections: L30 catalog · L215 rows · L335 check · L380 write · L491 serve · L643 page
"""
import datetime, json, os, re, subprocess, sys, time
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
        how = sp.get('how', '')
        out[key] = {'key': key, 'origin': 'param', 'base': 'number', 'default': _num(sp.get('default')), 'modes': None, 'min': lo, 'max': hi, 'unit': unit,
                    'doc': ('fixed' if how == 'config' else f'learned ({how}) from live observations; a value here pins it') + (f', {unit}' if unit else ''),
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
    code = '\n'.join(read(osp.join(kit, f)) for f in tracked(kit) if f.endswith(('.ps1', '.py', '.mjs', '.js')) and not f.startswith('tests/'))
    dead = {key for key in params if key not in code and not re.search(re.escape(key.rsplit('.', 1)[0]) + r'''\.(?:[{$]|['"]\s*\+)''', code)}
    dup = {}
    for key in set(params) | set(steps):
        srcs = [(n, d) for n, d in (('params', _num(param_spec(params[key]).get('default')) if key in params else None),
                                     ('steps', steps.get(key, {}).get('default')), ('kit.example.json', None if _placeholder(cfg_at(ex, key)) else cfg_at(ex, key))) if d is not None]
        if len(srcs) > 1:
            dup[key] = srcs
    _CAND[kit] = (dead, dup)
    return _CAND[kit]


# ---- rows: each key's value through the layers, its facets, state, control and save layer (panel + settings list)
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
                                 ('duplicate', key in dup), ('secret', secret), ('learned', bool(c.get('learned')))) if on]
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
    for step in (('add', 'kit.org.json'), ('commit', '-m', f'chore(settings): {key} from the settings panel', '--', 'kit.org.json')):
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


# ---- serve: the owner's panel on 127.0.0.1 (one-time path token -> cookie; Host, Origin, cookie, JSON checks; idle exit)
def payload(static=False):
    fr = facet_rules()
    ready = 'static page: read-only' if static else org_ready()
    return {'rows': rows(), 'views': fr.get('views') or {}, 'audiences': fr.get('audiences') or [], 'kinds': fr.get('kinds') or [],
            'org': {'ok': not ready, 'why': ready}, 'static': static, 'at': kit_stamp('display')}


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


def _alive(port, pid):
    import urllib.request
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/ping', timeout=3) as r:
            return json.loads(r.read() or b'{}').get('pid') == pid
    except Exception:
        return False


def serve(open_page=False, on_ready=None, idle=None):
    """The panel server; on_ready(port, token) (tests) or the browser at /open/<token> (--open). Returns at idle exit."""
    import http.server, secrets, threading, webbrowser
    from urllib.parse import parse_qs, urlparse
    idle = idle if idle is not None else kit_param('settings.idleMinutes') * 60
    token, sess, used, seen = secrets.token_urlsafe(32), secrets.token_urlsafe(32), [False], [time.time()]

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype='application/json', extra=()):
            b = body.encode('utf-8') if isinstance(body, str) else json.dumps(body, ensure_ascii=False, default=str).encode('utf-8')
            self.send_response(code)
            for h, v in (('Content-Type', f'{ctype}; charset=utf-8'), ('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff'),
                         ('X-Frame-Options', 'DENY'), ('Referrer-Policy', 'no-referrer'), ('Content-Length', str(len(b)))) + tuple(extra):
                self.send_header(h, v)
            self.end_headers()
            self.wfile.write(b)

        def _host(self):
            port = self.server.server_address[1]
            return self.headers.get('Host', '') in (f'127.0.0.1:{port}', f'localhost:{port}')   # DNS rebinding

        def _authed(self):
            got = re.search(r'(?:^|;\s*)kit_settings=([\w-]+)', self.headers.get('Cookie', ''))
            return bool(got) and secrets.compare_digest(got.group(1), sess)

        def do_GET(self):
            seen[0] = time.time()
            u = urlparse(self.path)
            if not self._host():
                return self._send(403, {'error': 'host'})
            if u.path == '/ping':
                return self._send(200, {'pid': os.getpid()})
            if u.path.startswith('/open/'):
                if used[0] or not secrets.compare_digest(u.path[6:], token):
                    return self._send(403, '<p>This link was used already: run <code>kitbag.py settings open</code> again.</p>', 'text/html')
                used[0] = True
                # Lax: the dashboard's link works; POST still needs Origin + JSON
                return self._send(303, '', 'text/plain', (('Location', '/'), ('Set-Cookie', f'kit_settings={sess}; HttpOnly; SameSite=Lax; Path=/')))
            if not self._authed():
                return self._send(403, '<p>Open the panel with <code>python -X utf8 skills/bossy/kitbag.py settings open</code>.</p>', 'text/html')
            if u.path == '/':
                return self._send(200, page_html(None), 'text/html')
            if u.path == '/rows':
                return self._send(200, payload())
            if u.path == '/explain':
                key = (parse_qs(u.query).get('key') or [''])[0]
                return self._send(200, {'text': explain_text(key) if key else ''})
            self._send(404, {'error': 'not found'})

        def do_POST(self):
            seen[0] = time.time()
            port = self.server.server_address[1]
            bad = 'host' if not self._host() else 'origin' if self.headers.get('Origin') not in (f'http://127.0.0.1:{port}', f'http://localhost:{port}') \
                else 'session' if not self._authed() else 'content-type' if not str(self.headers.get('Content-Type', '')).startswith('application/json') \
                else 'not found' if self.path != '/set' else ''
            if bad:
                return self._send(403, {'error': bad, 'msg': f'refused: {bad}'})
            try:
                q = json.loads(self.rfile.read(min(int(self.headers.get('Content-Length') or 0), 262144)) or b'{}')
            except ValueError:
                return self._send(400, {'msg': 'not JSON'})
            try:
                rc, msg, old = set_setting(str(q.get('key') or ''), q.get('value'), q.get('kind'), q.get('repo'), q.get('layer') or None, '', str(q.get('why') or ''),
                                           'ui', bool(q.get('reset')))
            except Exception as x:   # an answer, never a dropped request
                return self._send(500, {'msg': f'{type(x).__name__}: {x}'[:300]})
            self._send(200 if rc == 0 else 409, {'msg': msg, 'old': old, 'layer': q.get('layer')})

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    port, lock = srv.server_address[1], kit_path('settings-serve', create=True)
    with open(lock, 'w', encoding='utf-8') as fh:
        json.dump({'pid': os.getpid(), 'port': port, 'at': kit_stamp()}, fh)

    def idle_exit():
        while time.time() - seen[0] < idle:
            time.sleep(2)
        srv.shutdown()
    threading.Thread(target=idle_exit, daemon=True).start()
    print(f'settings serve: http://127.0.0.1:{port}/ (idle exit {int(idle // 60)} min; the one-time link went to the browser)', flush=True)
    if on_ready:
        on_ready(port, token)
    if open_page:   # --open: the owner asked for the panel
        webbrowser.open(f'http://127.0.0.1:{port}/open/{token}')
    try:
        srv.serve_forever(poll_interval=0.5)
    finally:
        srv.server_close()
        try:
            if json.load(open(lock, encoding='utf-8')).get('pid') == os.getpid():
                os.remove(lock)
        except (OSError, ValueError):
            pass
    return 0


def open_panel():
    """settings open: a running server (lock + /ping) is stopped, a new one starts detached with --open; -> its URL."""
    import signal
    lock = kit_path('settings-serve')
    old = (load_json(lock)[0] or {}) if osp.isfile(lock) else {}
    if old.get('port') and _alive(old['port'], old.get('pid')):
        os.kill(int(old['pid']), signal.SIGTERM)
    cmd = [sys.executable, '-X', 'utf8', osp.join(KIT_DIR, 'skills', 'bossy', 'kitbag.py'), 'settings', 'serve', '--open']
    # no console window (CREATE_NO_WINDOW), outlives this shell (new group, away from its job)
    kw = {'creationflags': 0x08000000 | 0x00000200 | 0x01000000} if os.name == 'nt' else {'start_new_session': True}
    io = {'stdin': subprocess.DEVNULL, 'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL, 'cwd': KIT_DIR}
    try:
        p = subprocess.Popen(cmd, **kw, **io)
    except OSError:   # the job forbids breakaway
        p = subprocess.Popen(cmd, **({'creationflags': 0x08000000 | 0x00000200} if os.name == 'nt' else kw), **io)
    for _ in range(40):
        cur = (load_json(lock)[0] or {}) if osp.isfile(lock) else {}
        if cur.get('pid') == p.pid and _alive(cur.get('port'), p.pid):
            print(f'settings: http://127.0.0.1:{cur["port"]}/ opened in the browser (one-time link; idle exit {int(kit_param("settings.idleMinutes"))} min)')
            return 0
        time.sleep(0.25)
    print('settings open: the server did not start (run kitbag.py settings serve --open to see why)', file=sys.stderr)
    return 1


# ---- page: one self-contained file (inline CSS / JS, no request leaves it); live = the server's, static = rows embedded, read-only
PAGE = r'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Kit settings</title><style>
:root{--bg:#f4f7f4;--sf:#fff;--sf2:#eaefea;--fg:#1a221a;--mt:#5e6c5e;--ln:#d5dfd5;--sage:#647c64;--sage2:#79a86a;--act:#a8443d;--watch:#8a7530;--slate:#5e7f8c;--plum:#8f7a98;--sel:#79a86a26;--mono:ui-monospace,SFMono-Regular,Consolas,monospace}
@media(prefers-color-scheme:dark){:root{--bg:#0c0c0c;--sf:#161b16;--sf2:#212a21;--fg:#d8dee9;--mt:#8a948a;--ln:#2e3a2e;--sage:#79a86a;--sage2:#9fd48c;--act:#dc9089;--watch:#e0ce8a;--slate:#7f9caa;--plum:#a993b0;--sel:#79a86a30}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:13px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
button,input,select,textarea{font:inherit;color:inherit}:focus-visible{outline:2px solid var(--slate);outline-offset:2px}
header{position:sticky;top:0;z-index:5;display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;padding:10px 16px;background:var(--sf);border-bottom:1px solid var(--ln)}
h1{font-size:16px;margin:0;font-weight:600}.n{color:var(--mt);font-size:12px}
#q{flex:1 1 260px;min-width:180px;max-width:520px;padding:6px 10px;border:1px solid var(--ln);border-radius:8px;background:var(--bg)}
.lay{display:flex;gap:6px;align-items:center}.lay select{padding:4px 6px;border:1px solid var(--ln);border-radius:6px;background:var(--sf)}
.wrap{display:grid;grid-template-columns:250px minmax(0,1fr);gap:16px;padding:14px 16px;align-items:start}
aside{position:sticky;top:64px;display:flex;flex-direction:column;gap:10px}
fieldset{border:1px solid var(--ln);border-radius:10px;padding:6px 8px 8px;margin:0;background:var(--sf)}legend{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--mt);padding:0 4px}
.chip{display:inline-flex;gap:5px;align-items:center;margin:2px;padding:2px 9px;border:1px solid var(--ln);border-radius:999px;background:var(--bg);cursor:pointer;font-size:12px}
.chip[aria-pressed=true]{background:var(--sage2);border-color:var(--sage);color:#102010}.chip[aria-pressed=true] .n{color:#203020}.chip:disabled{opacity:.45;cursor:default}
.tools{display:flex;flex-wrap:wrap;gap:6px}.btn{padding:4px 10px;border:1px solid var(--ln);border-radius:6px;background:var(--sf);cursor:pointer;font-size:12px}
.btn.pri{background:var(--sage);border-color:var(--sage);color:#fff}.btn:disabled{opacity:.5;cursor:default}
details.g{background:var(--sf);border:1px solid var(--ln);border-radius:10px;margin:0 0 12px}details.g>summary{cursor:pointer;padding:9px 12px;font-weight:600;font-size:14px;list-style:none;display:flex;gap:8px;align-items:baseline}
details>summary::before{content:"";width:7px;height:7px;border-right:2px solid var(--mt);border-bottom:2px solid var(--mt);transform:rotate(-45deg);display:inline-block;margin-right:4px;transition:transform .12s}
details[open]>summary::before{transform:rotate(45deg)}details.k{margin:0 12px 8px;border-top:1px solid var(--ln)}details.k>summary{cursor:pointer;padding:7px 2px;font-size:12px;color:var(--mt);text-transform:uppercase;letter-spacing:.05em;list-style:none}
.row{display:grid;grid-template-columns:minmax(220px,1.15fr) minmax(220px,1fr) auto;gap:6px 14px;padding:8px 4px;border-top:1px solid var(--ln);align-items:start}
.row.dirty{background:var(--sel);border-radius:6px}.key{font:12px var(--mono);overflow-wrap:anywhere}.doc{color:var(--mt);font-size:12px;overflow-wrap:anywhere}
.badge{display:inline-block;font-size:11px;padding:0 6px;border-radius:6px;border:1px solid var(--ln);margin-left:4px;white-space:nowrap}
.b-default{color:var(--mt)}.b-personal{border-color:var(--sage2)}.b-machine{border-color:var(--slate)}.b-org{border-color:var(--plum)}.b-byKind,.b-byRepo,.b-run{border-color:var(--watch)}
.st{font-size:11px;color:var(--mt);margin-left:4px}.st.locked,.st.secret{color:var(--plum)}.st.unused,.st.duplicate{color:var(--watch)}
.meta{font-size:11px;color:var(--mt);margin-top:2px;overflow-wrap:anywhere}
.ac{display:flex;flex-wrap:wrap;gap:4px;justify-content:flex-end;align-items:center;min-width:150px}.to{font-size:11px;color:var(--mt)}
.err{color:var(--act);font-size:12px;min-height:0}.err:empty{display:none}
input.f,select.f,textarea.f{padding:4px 7px;border:1px solid var(--ln);border-radius:6px;background:var(--bg);max-width:100%}input.f[aria-invalid=true],textarea.f[aria-invalid=true]{border-color:var(--act)}
textarea.f{width:100%;font:12px var(--mono);min-height:52px;resize:vertical}input.num{width:9em}.u{color:var(--mt);font-size:12px;margin-left:4px}
.tg{display:inline-flex;align-items:center;gap:8px;border:0;background:none;cursor:pointer;padding:2px 0}.tg .tr{width:34px;height:18px;border-radius:9px;background:var(--ln);position:relative;transition:background .15s}
.tg .tr::after{content:"";position:absolute;top:2px;left:2px;width:14px;height:14px;border-radius:50%;background:var(--sf);box-shadow:0 1px 2px #0004;transition:left .15s}.tg[aria-checked=true] .tr{background:var(--sage2)}.tg[aria-checked=true] .tr::after{left:18px}
.seg{display:inline-flex;flex-wrap:wrap;border:1px solid var(--ln);border-radius:7px;overflow:hidden}.seg button{border:0;border-right:1px solid var(--ln);background:var(--sf);padding:3px 10px;cursor:pointer;font-size:12px}
.seg button:last-child{border-right:0}.seg button[aria-checked=true]{background:var(--sage);color:#fff}
.sl{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.sl input[type=range]{flex:1 1 140px;accent-color:var(--sage)}
.chips{display:flex;flex-wrap:wrap;gap:4px;align-items:center}.it{display:inline-flex;align-items:center;gap:3px;padding:1px 4px 1px 8px;border:1px solid var(--ln);border-radius:999px;background:var(--bg);font-size:12px;overflow-wrap:anywhere}
.x{border:0;background:none;cursor:pointer;color:var(--mt);padding:0 3px;font-size:13px;line-height:1}.add{width:10em}
ol.ord{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:3px}ol.ord li{display:flex;align-items:center;gap:6px;padding:2px 6px;border:1px solid var(--ln);border-radius:6px;background:var(--bg)}
ol.ord li.drag{opacity:.5}.hd{cursor:grab;color:var(--mt);user-select:none}.t{flex:1;overflow-wrap:anywhere}
details.mx>summary{cursor:pointer;font-size:12px;color:var(--mt);padding:2px 0;list-style:none}table.map{border-collapse:collapse;width:100%}table.map td{padding:2px 3px;vertical-align:top}table.map input{width:100%}
.ro{display:inline-flex;gap:6px;align-items:flex-start;color:var(--mt);overflow-wrap:anywhere}.ro svg{flex:none;margin-top:2px}
.pv{font:12px var(--mono);color:var(--mt);margin-top:3px;overflow-wrap:anywhere}.pv mark{background:var(--sel);color:var(--fg);border-radius:3px;padding:0 2px}
.ex{grid-column:1/-1;background:var(--sf2);border-radius:6px;padding:6px 10px;font:12px var(--mono);white-space:pre-wrap;overflow-wrap:anywhere}
#toasts{position:fixed;right:16px;bottom:16px;display:flex;flex-direction:column;gap:8px;z-index:9;max-width:min(520px,calc(100vw - 32px))}
.toast{background:var(--sf);border:1px solid var(--ln);border-left:4px solid var(--sage2);border-radius:8px;padding:8px 10px;box-shadow:0 4px 16px #0002;display:flex;gap:10px;align-items:flex-start;overflow-wrap:anywhere}
.toast.bad{border-left-color:var(--act)}.toast code{font:11px var(--mono)}.empty{padding:30px;text-align:center;color:var(--mt)}
@media(max-width:900px){header{position:static}.wrap{grid-template-columns:1fr}aside{position:static}.row{grid-template-columns:1fr}.ac{justify-content:flex-start}}
</style></head><body>
<header><h1>Kit settings</h1><input id=q type=search placeholder="Search key, description, value" aria-label="Search settings">
<span class=n id=cnt></span><span class=lay><label for=layer class=n>Save to</label><select id=layer><option value=auto>each key's layer</option><option value=personal>personal</option><option value=machine>machine</option><option value=org>org (org repo)</option></select></span>
<span class=tools><button class=btn data-a=open>Expand all</button><button class=btn data-a=close>Collapse all</button></span><span class=n id=mode></span></header>
<div class=wrap><aside aria-label="Filters"><fieldset><legend>Views</legend><div id=views></div><div class=tools style="margin-top:6px"><input class="f add" id=vname placeholder="view name" aria-label="Name for this view"><button class=btn data-a=saveview>Save view</button><button class=btn data-a=clear>Clear filters</button></div></fieldset><div id=facets></div></aside>
<main id=list aria-live=polite></main></div><div id=toasts role=status aria-live=polite></div>
<script>
const DATA=/*DATA*/null;
const F=['audience','kind','layer','class','state'],DUR={ms:.001,s:1,min:60,h:3600,d:86400},$=s=>document.querySelector(s);
const E=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const J=v=>JSON.stringify(v),LOCK='<svg width="12" height="12" viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M4 7V5a4 4 0 0 1 8 0v2h1v8H3V7zm2 0h4V5a2 2 0 0 0-4 0z"/></svg>';
let R=[],M={},W=Object.fromEntries(F.map(f=>[f,new Set()])),SHUT=new Set(JSON.parse(localStorage.kitSetShut||'[]')),busy=true,ID=0,PEND={};   // PEND: unsaved edits, kept across redraws
const UV=()=>JSON.parse(localStorage.kitSetViews||'{}');
const qs=new URLSearchParams(location.search);F.forEach(f=>(qs.get(f)||'').split(',').filter(Boolean).forEach(v=>W[f].add(v)));$('#q').value=qs.get('q')||'';
const vals=(r,f)=>f==='layer'?r.layers:f==='state'?r.state:[String(r[f])];
const ok=(r,skip)=>F.every(f=>f===skip||!W[f].size||vals(r,f).some(v=>W[f].has(v)))&&$('#q').value.toLowerCase().split(/\s+/).every(w=>!w||(r.key+' '+r.doc+' '+J(r.value)).toLowerCase().includes(w));
async function api(p,b){let r;try{r=await fetch(p,{method:b?'POST':'GET',credentials:'same-origin',headers:b?{'Content-Type':'application/json'}:{},body:b?J(b):undefined})}
 catch(e){return [0,{msg:'server not reachable: python -X utf8 skills/bossy/kitbag.py settings open',error:'offline'}]}let j={};try{j=await r.json()}catch(e){}return [r.status,j]}
function keep(){const p=new URLSearchParams();F.forEach(f=>W[f].size&&p.set(f,[...W[f]].join(',')));$('#q').value&&p.set('q',$('#q').value);history.replaceState(null,'',location.pathname+(p.toString()?'?'+p:''))}
function facets(){let o='';for(const f of F){const vs=[...new Set(R.flatMap(r=>vals(r,f)))].sort();o+=`<fieldset><legend>${f}</legend>`+vs.map(v=>{const n=R.filter(r=>ok(r,f)&&vals(r,f).includes(v)).length;
 return `<button class=chip aria-pressed=${W[f].has(v)} data-f="${f}" data-v="${E(v)}" ${n||W[f].has(v)?'':'disabled'}>${E(v)} <span class=n>${n}</span></button>`}).join('')+'</fieldset>'}$('#facets').innerHTML=o;
 const all={...(M.views||{}),...UV()};$('#views').innerHTML=Object.keys(all).map(n=>`<button class=chip aria-pressed=false data-view="${E(n)}">${E(n)}</button>`).join('')}
// controls: one per type (control_of); each wrapper .c[data-c] reads back with read()
function lockv(r){return `<span class=ro>${LOCK}<span>${E(r.secret?r.value||'(unset)':J(r.value))}<br><span class=n>${E(r.locked)}</span></span></span>`}
function ctl(r){const v=r.key in PEND?PEND[r.key]:r.value??r.default,id='c'+(++ID),c=r.control;
 if(c==='locked')return lockv(r);
 if(c==='toggle'){const on=r.modes?v==='on':!!v;return `<div class=c data-c=toggle><button type=button class=tg role=switch aria-checked=${on} data-a=toggle aria-label="${E(r.key)}"><span class=tr></span><span>${on?'on':'off'}</span></button></div>`}
 if(c==='segmented')return `<div class=c data-c=segmented><div class=seg role=radiogroup aria-label="${E(r.key)}">${r.modes.map(m=>`<button type=button role=radio aria-checked=${J(m)===J(v)} data-a=seg data-m="${E(J(m))}">${E(m)}</button>`).join('')}</div></div>`;
 if(c==='dropdown')return `<div class=c data-c=dropdown><input class=f list=${id} value="${E(v)}" aria-label="${E(r.key)}"><datalist id=${id}>${r.modes.map(m=>`<option value="${E(m)}">`).join('')}</datalist></div>`;
 if(c==='slider'){const st=(r.max-r.min)<=1?.01:(r.max-r.min)<=20?1:Math.pow(10,Math.floor(Math.log10((r.max-r.min)/100)));
  return `<div class="c sl" data-c=slider><input type=range min=${r.min} max=${r.max} step=${st} value="${E(v)}" list=${id} aria-label="${E(r.key)}"><datalist id=${id}><option value=${r.min}><option value="${E(r.default)}"><option value=${r.max}></datalist><input class="f num" type=number step=any min=${r.min} max=${r.max} value="${E(v)}" aria-label="${E(r.key)} value"><span class=u>${E(r.unit)}</span></div>`}
 if(c==='duration')return `<div class=c data-c=duration data-u="${E(r.unit)}" data-p="${E(r.unit)}"><input class="f num" type=number step=any min=0 value="${E(v)}" aria-label="${E(r.key)}"><select class=f aria-label="${E(r.key)} unit">${Object.keys(DUR).map(u=>`<option${u===r.unit?' selected':''}>${u}</option>`).join('')}</select></div>`;
 if(c==='number'||c==='port')return `<div class=c data-c=${c}><input class="f num" type=number step=${c==='port'?1:'any'} ${c==='port'?'min=1 max=65535':''} value="${E(v)}" aria-label="${E(r.key)}"><span class=u>${E(r.unit)}</span></div>`;
 if(c==='range'){const a=v||[];return `<div class="c sl" data-c=range><input class="f num" type=number step=any value="${E(a[0])}" aria-label="${E(r.key)} from"><span class=u>to</span><input class="f num" type=number step=any value="${E(a[1])}" aria-label="${E(r.key)} to"></div>`}
 if(c==='chips')return `<div class="c chips" data-c=chips>${(v||[]).map(x=>`<span class=it data-v="${E(J(x))}"><span>${E(x)}</span><button class=x data-a=rm aria-label="remove ${E(x)}">&times;</button></span>`).join('')}<input class="f add" placeholder="add, Enter" aria-label="add to ${E(r.key)}"></div>`;
 if(c==='order')return `<div class=c data-c=order><ol class=ord>${(v||[]).map(x=>`<li draggable=true data-v="${E(J(x))}"><span class=hd aria-hidden=true>&#8942;&#8942;</span><span class=t>${E(x)}</span><button class=x data-a=up aria-label="move ${E(x)} up">&uarr;</button><button class=x data-a=dn aria-label="move ${E(x)} down">&darr;</button><button class=x data-a=rm aria-label="remove ${E(x)}">&times;</button></li>`).join('')}</ol><input class="f add" placeholder="add, Enter" aria-label="add to ${E(r.key)}"></div>`;
 if(c==='map'){const o=v&&typeof v==='object'?v:{},es=Object.entries(o),tb=`<table class=map><tbody>${es.map(([a,b])=>mrow(a,b)).join('')}</tbody></table>`;   // a long map folds: models.runOn has 100+ units
  return `<div class=c data-c=map>${es.length>10?`<details class=mx><summary>${es.length} entries</summary>${tb}</details>`:tb}<button class=btn data-a=addrow>Add entry</button></div>`}
 if(c==='template')return `<div class=c data-c=template><textarea class=f rows=2 aria-label="${E(r.key)}">${E(v)}</textarea><div class=pv>${pv(v)}</div></div>`;
 if(c==='json')return `<div class=c data-c=json><textarea class=f rows=${Math.min(10,Math.max(2,J(v??null).length/60|0))} aria-label="${E(r.key)}">${E(JSON.stringify(v??null,null,1))}</textarea></div>`;
 return `<div class=c data-c=${c}><input class=f style="width:100%" value="${E(v)}" placeholder="${E(r.example??'')}" aria-label="${E(r.key)}"></div>`}
const mrow=(a,b)=>`<tr><td><input class=f value="${E(a)}" aria-label=key></td><td><input class=f value="${E(typeof b==='string'&&parse(b)===b?b:J(b))}" aria-label=value></td><td><button class=x data-a=rmrow aria-label="remove ${E(a)}">&times;</button></td></tr>`;
const pv=t=>E(t).replace(/\{\{?([\w.#-]+)\}?\}/g,'<mark>$1</mark>');
function parse(s){s=s.trim();if(/^(-?\d|\[|\{|"|true$|false$|null$)/.test(s)){try{return JSON.parse(s)}catch(e){}}return s}
function read(r,el){const c=el.dataset.c,i=el.querySelector('input,textarea');
 if(c==='toggle'){const on=el.querySelector('.tg').getAttribute('aria-checked')==='true';return r.modes?(on?'on':'off'):on}
 if(c==='segmented')return JSON.parse(el.querySelector('[aria-checked=true]')?.dataset.m??'null');
 if(c==='dropdown'||c==='text'||c==='path'||c==='url'||c==='template')return i.value;
 if(c==='slider'||c==='number'||c==='port'){const n=el.querySelector('input[type=number]');return n.value===''?null:Number(n.value)}
 if(c==='duration'){if(i.value==='')return null;const n=Number(i.value),u=el.querySelector('select').value;return Math.round(n*DUR[u]/DUR[el.dataset.u]*1000)/1000}
 if(c==='range')return [...el.querySelectorAll('input')].map(x=>Number(x.value));
 if(c==='chips'||c==='order')return [...el.querySelectorAll('[data-v]')].map(x=>JSON.parse(x.dataset.v));
 if(c==='map'){const o={};el.querySelectorAll('tr').forEach(t=>{const [a,b]=t.querySelectorAll('input');if(a.value.trim())o[a.value.trim()]=parse(b.value)});return o}
 if(c==='json')return JSON.parse(i.value)}
function check(r,v){if(r.modes&&!r.modes.some(m=>J(m)===J(v)))return `one of ${r.modes.join(' | ')}`;
 if(r.base==='number'){if(v===null||!Number.isFinite(v))return 'a number';if(r.control==='port'&&!(Number.isInteger(v)&&v>=1&&v<=65535))return 'a port: a whole number 1..65535';
  if(r.min!=null&&v<r.min)return `at least ${r.min}`;if(r.max!=null&&v>r.max)return `at most ${r.max}`;if(r.default>=0&&v<0)return 'not below 0'}
 if(r.control==='url'&&v&&!/^https?:\/\/\S+$/.test(v))return 'an http(s) URL';return ''}
const rowOf=k=>R.find(r=>r.key===k),cmd=(k,v,layer,reset)=>`python -X utf8 skills/bossy/kitbag.py settings ${reset?'reset':'set'} ${k}${reset?'':' '+JSON.stringify(J(v))} --layer ${layer}`;
function target(r){const s=$('#layer').value;return s==='auto'?r.target:s}
function rowHtml(r){const st=r.state.filter(s=>s!=='changed').map(s=>`<span class="st ${s}">${s==='week'?'changed this week':s}</span>`).join('');
 const last=r.last?` · changed ${E(String(r.last.at).slice(0,16).replace('T',' '))} by ${E(r.last.who||'?')}`:'',dup=r.dup?` · also in ${r.dup.map(d=>E(d[0])+' '+E(J(d[1]))).join(', ')}`:'';
 const rw=r.control!=='locked',def=r.layer!=='default'&&rw;
 return `<div class=row data-k="${E(r.key)}"><div><span class=key>${E(r.key)}</span><span class="badge b-${E(r.layer)}" title="${E(r.source)}">${E(r.layer)}</span><span class=st>class ${E(r.class)}</span>${st}
 <div class=doc>${E(r.doc)}${r.off?` <span class=n>off: ${E(r.off)}</span>`:''}</div><div class=meta>default ${E(r.default===null?'unset':J(r.default))}${last}${dup}</div></div>
 <div>${ctl(r)}<div class=err role=alert></div></div><div class=ac>${rw?`<button class="btn pri" data-a=save hidden>Save</button><button class=btn data-a=revert hidden>Revert</button><span class=to hidden></span>`:''}${def?`<button class=btn data-a=reset title="remove it from ${E(r.layer)}">Reset</button>`:''}<button class=btn data-a=more aria-expanded=false>Details</button></div><div class=ex hidden></div></div>`}
function draw(){keep();facets();ID=0;const rs=R.filter(r=>ok(r)),by={};rs.forEach(r=>((by[r.audience]??={})[r.kind]??=[]).push(r));$('#cnt').textContent=`${rs.length} of ${R.length} keys`;
 $('#list').innerHTML=rs.length?Object.keys(by).sort().map(a=>{const n=Object.values(by[a]).flat().length;return `<details class=g data-g="${E(a)}" ${SHUT.has(a)?'':'open'}><summary>${E(a)} <span class=n>${n}</span></summary>`+
  Object.keys(by[a]).sort().map(k=>`<details class=k data-g="${E(a+'/'+k)}" ${SHUT.has(a+'/'+k)?'':'open'}><summary>${E(k)} <span class=n>${by[a][k].length}</span></summary>${by[a][k].map(rowHtml).join('')}</details>`).join('')+'</details>'}).join(''):'<p class=empty>No key matches these filters.</p>';document.querySelectorAll('.row').forEach(x=>x.dataset.k in PEND&&dirty(x));busy=false}
function toast(html,bad,undo){const t=document.createElement('div');t.className='toast'+(bad?' bad':'');t.innerHTML=`<div>${html}</div>`;if(undo){const b=document.createElement('button');b.className='btn';b.textContent='Undo';b.onclick=()=>{t.remove();undo()};t.append(b)}
 const x=document.createElement('button');x.className='x';x.setAttribute('aria-label','dismiss');x.innerHTML='&times;';x.onclick=()=>t.remove();t.append(x);$('#toasts').append(t);setTimeout(()=>t.remove(),bad?16000:9000)}
async function load(){if(DATA){R=DATA.rows;M=DATA;$('#mode').textContent=`static page (${DATA.at}): read-only, a save shows its command`;$('#layer').querySelector('[value=org]').disabled=true;return draw()}
 try{const [s,j]=await api('/rows');if(s!==200)throw j.error||s;R=j.rows;M=j;const o=$('#layer').querySelector('[value=org]');o.disabled=!j.org.ok;o.title=j.org.why||'';$('#mode').textContent='';draw()}
 catch(e){busy=false;$('#list').innerHTML=`<p class=empty>Server not reachable (${E(e)}): python -X utf8 skills/bossy/kitbag.py settings open</p>`}}
async function save(r,v,reset,undoable){const layer=reset&&['personal','machine','org'].includes(r.layer)?r.layer:target(r);
 if(DATA){toast(`Run: <code>${E(cmd(r.key,v,layer,reset))}</code>`);return false}
 const [s,j]=await api('/set',{key:r.key,value:reset?null:v,reset,layer});if(s!==200){toast(E(j.msg||j.error||s),true);const er=document.querySelector(`.row[data-k="${CSS.escape(r.key)}"] .err`);if(er)er.textContent=j.msg||'';return false}
 delete PEND[r.key];toast(E(j.msg),false,undoable?()=>save({...r,layer,target:layer},j.old,j.old===null||j.old===undefined,false):null);const y=scrollY;await load();scrollTo(0,y);return true}
function dirty(rowEl){const r=rowOf(rowEl.dataset.k),el=rowEl.querySelector('.c');if(!el)return;let v,err='';try{v=read(r,el);err=check(r,v)}catch(e){err='not valid JSON: '+e.message}
 const d=err||J(v)!==J(r.value??r.default);if(d&&!err)PEND[r.key]=v;else if(!d)delete PEND[r.key];rowEl.classList.toggle('dirty',!!d);rowEl.querySelector('.err').textContent=err;el.querySelectorAll('input,textarea').forEach(i=>i.setAttribute('aria-invalid',!!err));
 rowEl.querySelectorAll('[data-a=save],[data-a=revert],.to').forEach(b=>b.hidden=!d);const s=rowEl.querySelector('[data-a=save]');if(s)s.disabled=!!err;const to=rowEl.querySelector('.to');if(to)to.textContent='to '+target(r)}
document.addEventListener('click',async e=>{const b=e.target.closest('[data-a],[data-f],[data-view]');if(!b)return;const d=b.dataset,rowEl=b.closest('.row'),r=rowEl&&rowOf(rowEl.dataset.k);
 if(d.f){W[d.f].has(d.v)?W[d.f].delete(d.v):W[d.f].add(d.v);return draw()}
 if(d.view!==undefined){const v={...(M.views||{}),...UV()}[d.view]||{};F.forEach(f=>W[f]=new Set(v[f]||[]));$('#q').value=(v.q||[]).join(' ');return draw()}
 const a=d.a;if(a==='clear'){F.forEach(f=>W[f].clear());$('#q').value='';return draw()}
 if(a==='saveview'){const n=$('#vname').value.trim();if(!n)return $('#vname').focus();const u=UV();u[n]=Object.fromEntries(F.filter(f=>W[f].size).map(f=>[f,[...W[f]]]));if($('#q').value)u[n].q=[$('#q').value];localStorage.kitSetViews=J(u);$('#vname').value='';return facets()}
 if(a==='open'||a==='close'){document.querySelectorAll('details').forEach(x=>x.open=a==='open');SHUT=a==='open'?new Set():new Set([...document.querySelectorAll('details')].map(x=>x.dataset.g));localStorage.kitSetShut=J([...SHUT]);return}
 if(!r)return;const el=rowEl.querySelector('.c');
 if(a==='toggle'){const on=b.getAttribute('aria-checked')!=='true';b.setAttribute('aria-checked',on);b.lastElementChild.textContent=on?'on':'off';const v=read(r,el);if(!await save(r,v,false,true)){b.setAttribute('aria-checked',!on);b.lastElementChild.textContent=on?'off':'on'}return}
 if(a==='seg'){b.parentElement.querySelectorAll('button').forEach(x=>x.setAttribute('aria-checked',x===b));return dirty(rowEl)}
 if(a==='rm'){b.closest('[data-v]').remove();return dirty(rowEl)}
 if(a==='up'||a==='dn'){const li=b.closest('li');a==='up'?li.previousElementSibling?.before(li):li.nextElementSibling?.after(li);b.focus();return dirty(rowEl)}
 if(a==='addrow'){el.querySelector('details')?.setAttribute('open','');el.querySelector('tbody').insertAdjacentHTML('beforeend',mrow('',''));el.querySelector('tr:last-child input').focus();return dirty(rowEl)}
 if(a==='rmrow'){b.closest('tr').remove();return dirty(rowEl)}
 if(a==='revert'){delete PEND[r.key];const t=document.createElement('div');t.innerHTML=ctl(r);el.replaceWith(t.firstElementChild);return dirty(rowEl)}
 if(a==='save'){let v;try{v=read(r,el)}catch(x){return}return save(r,v,false,true)}
 if(a==='reset')return save(r,null,true,true);
 if(a==='more'){const x=rowEl.querySelector('.ex'),open=x.hidden;x.hidden=!open;b.setAttribute('aria-expanded',open);if(!open)return;
  const deps=(r.reads.length?`read by: ${r.reads.join(', ')}\n`:'')+(r.needs.length?`needs: ${r.needs.join(', ')}\n`:'')+`layers setting it: ${r.layers.join(', ')} · winner ${r.source}\nsave goes to: ${target(r)}`;
  x.textContent=deps+'\n…';const t=DATA?`explain: python -X utf8 skills/bossy/kitbag.py settings explain ${r.key}`:(await api('/explain?key='+encodeURIComponent(r.key)))[1].text;x.textContent=deps+'\n\n'+(t||'')}});
document.addEventListener('input',e=>{const rowEl=e.target.closest('.row');if(e.target.id==='q')return draw();if(!rowEl)return;const el=e.target.closest('.c');
 if(el?.dataset.c==='slider'){const o=el.querySelector(e.target.type==='range'?'input[type=number]':'input[type=range]');o.value=e.target.value}
 if(el?.dataset.c==='template')el.querySelector('.pv').innerHTML=pv(e.target.value);dirty(rowEl)});
document.addEventListener('change',e=>{const rowEl=e.target.closest('.row'),el=e.target.closest('.c');if(e.target.id==='layer')return document.querySelectorAll('.row.dirty').forEach(dirty);
 if(el?.dataset.c==='duration'&&e.target.tagName==='SELECT'){const n=el.querySelector('input');if(n.value!=='')n.value=Math.round(Number(n.value)*DUR[el.dataset.p]/DUR[e.target.value]*1000)/1000;el.dataset.p=e.target.value}if(rowEl)dirty(rowEl)});
document.addEventListener('keydown',e=>{if(e.key!=='Enter'||!e.target.classList.contains('add'))return;const el=e.target.closest('.c'),t=e.target.value.trim(),r=rowOf(e.target.closest('.row').dataset.k);if(!el||!t)return;e.preventDefault();
 const v=J((r.default||r.value||[]).some(x=>typeof x!=='string')?parse(t):t);
 if(el.dataset.c==='order')el.querySelector('ol').insertAdjacentHTML('beforeend',`<li draggable=true data-v="${E(v)}"><span class=hd aria-hidden=true>&#8942;&#8942;</span><span class=t>${E(t)}</span><button class=x data-a=up aria-label="move up">&uarr;</button><button class=x data-a=dn aria-label="move down">&darr;</button><button class=x data-a=rm aria-label="remove">&times;</button></li>`);
 else e.target.insertAdjacentHTML('beforebegin',`<span class=it data-v="${E(v)}"><span>${E(t)}</span><button class=x data-a=rm aria-label="remove ${E(t)}">&times;</button></span>`);e.target.value='';dirty(e.target.closest('.row'))});
let drag=null;document.addEventListener('dragstart',e=>{drag=e.target.closest('ol.ord li');drag?.classList.add('drag')});document.addEventListener('dragend',()=>{drag?.classList.remove('drag');const rw=drag?.closest('.row');drag=null;if(rw)dirty(rw)});
document.addEventListener('dragover',e=>{const li=e.target.closest('ol.ord li');if(!drag||!li||li===drag||li.parentElement!==drag.parentElement)return;e.preventDefault();const r=li.getBoundingClientRect();(e.clientY<r.top+r.height/2)?li.before(drag):li.after(drag)});
document.addEventListener('toggle',e=>{const g=e.target.dataset?.g;if(!g)return;e.target.open?SHUT.delete(g):SHUT.add(g);localStorage.kitSetShut=J([...SHUT])},true);
window.uiBusy=()=>busy;load();
</script></body></html>'''


def page_html(data):
    """The page; data (payload(static=True)) embeds the rows: </ escaped so no value can end the script."""
    return PAGE.replace('/*DATA*/null', json.dumps(data, ensure_ascii=False, default=str).replace('</', '<\\/') if data else 'null', 1)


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
    pos = [x for i, x in enumerate(rest) if not x.startswith('--') and (i == 0 or not rest[i - 1].startswith('--') or rest[i - 1] in ('--changed', '--json', '--open'))]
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
    if verb == 'serve':
        return serve('--open' in rest)
    if verb == 'open':
        return open_panel()
    if verb == 'page':
        out = opt('--out') or osp.join(osp.dirname(kit_path('settings-serve', create=True)), 'settings-panel.html')
        with open(out, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(page_html(payload(static=True)))
        print(out)
        return 0
    print(__doc__.split('\n\n')[1], file=sys.stderr)
    return 2


COMMANDS = {'settings': cmd_settings}
ARGS = {'settings': ({'--changed', '--json', '--open'}, {'--group', '--kind', '--repo', '--layer', '--decision', '--why', '--where', '--q', '--out'}, False)}
