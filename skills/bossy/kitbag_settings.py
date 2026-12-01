"""kitbag_settings.py (plugin): the one settings writer (owner 2026-12-01 "make it editable", "make all settings one").

  python -X utf8 skills/bossy/kitbag.py settings list [--group <g>] [--changed] [--kind <k>] [--repo <r>] [--json]   # every registered key: value, default, source, class
  python -X utf8 skills/bossy/kitbag.py settings explain <key> [--kind k] [--repo r] [--json]   # each layer's value and the winner (any config key)
  python -X utf8 skills/bossy/kitbag.py settings set <key> <value> [--kind k | --repo r] [--layer machine|personal] [--decision <id>] [--why "<text>"] [--via cli|ui]
  python -X utf8 skills/bossy/kitbag.py settings reset <key> [--kind k | --repo r] [--layer machine|personal] [--why "<text>"] [--via cli|ui]

Keys: skills/bossy/steps.registry.json. set / reset validate (modes, type, range), refuse class c, an org-locked key and a secret,
and need --decision <id> to turn a class b key off (--via ui: the owner's own click counts as the word, who owner-ui). They write
kit.local.json (machine, default) or kit.personal.local.json (personal) under a lock: a .bak-<stamp> copy, the key set in place
(key order, _readme and indent kept), an atomic replace; one params-changes line (at, key, ctx, from, to, why, who, via).
Learned tunables stay with bossy.ps1 param pin|unpin|reset (same log). Exit codes: 0 ok · 1 refused · 2 usage error.
Sections: L18 read · L71 write
"""
import datetime, json, os, re, sys
import os.path as osp

# ---- read: the registry view the panel and the CLI share
SECRET = re.compile(r'(?i)token|password|secret|apikey|api_key')


def layer_file(layer, kit=None):
    """The file a layer writes: machine = skills/crafty/kit.local.json, personal = skills/crafty/kit.personal.local.json (main clone's)."""
    name = 'kit.local.json' if layer == 'machine' else PERSONAL_JSON
    return local_config_path(kit or KIT_DIR, name) or osp.join(main_clone(kit or KIT_DIR), 'skills', 'crafty', name)


def raw_layer(layer):
    p = layer_file(layer)
    return (load_json(p)[0] or {}) if osp.isfile(p) else {}


def resolve(key, kind=None, repos=()):
    return step_resolve(key, steps_registry(), raw_layer('machine'), {'kind': kind, 'repos': list(repos), 'org': org_config(), 'personal': raw_layer('personal')})


def rows(group=None, changed=False, kind=None, repos=()):
    """[{key, value, default, source, class, group, modes|type, doc, locked, secret}] for the panel and settings list."""
    out = []
    for key, e in steps_registry().items():
        if group and not str(e.get('group', '')).lower().startswith(group.lower()):
            continue
        r = resolve(key, kind, repos)
        if changed and r['source'] == 'default':
            continue
        out.append({'key': key, 'value': r['value'], 'default': e.get('default'), 'source': r['source'], 'class': r['class'], 'group': e.get('group', ''),
                    **({'modes': e['modes']} if e.get('modes') else {'type': e.get('type'), 'min': e.get('min'), 'max': e.get('max')}),
                    'doc': e.get('doc', ''), 'off': (e.get('off') or {}).get('say', ''), 'locked': 'locked' in r['source'], 'secret': bool(e.get('secret') or SECRET.search(key))})
    return out


def check_value(key, value, decision='', via='cli'):
    """'' when the write is allowed, else why not (class c, org lock, secret, invalid, class b off without a word)."""
    reg = steps_registry()
    e = reg.get(key)
    if not e:
        return f'{key}: not a registered setting ({STEPS_JSON}; kitbag.py settings list)'
    if e.get('class') == 'c':
        return f'{key}: class c (fixed): {e.get("doc", "")}'
    if e.get('secret') or SECRET.search(key):
        return f'{key}: a secret: never written here'
    if 'locked' in resolve(key)['source']:
        return f'{key}: {resolve(key)["source"]} (org/kit.org.json _locks)'
    if value is not None and step_resolve(key, {key: e}, {}, {'run': {'steps': {key: value}, 'stepsDecision': 'x'}})['refused']:
        return f'{key}: {json.dumps(value)} is not ' + (f'one of {"|".join(map(str, e["modes"]))}' if e.get('modes') else f'a {e.get("type")} in {e.get("min", "-")}..{e.get("max", "-")}')
    if e.get('class') == 'b' and value == 'off' and not decision and via != 'ui':
        return f'{key}: class b off needs --decision <id> (an owner word: bossy.ps1 decide ask); off means: {(e.get("off") or {}).get("say", "")}'
    return ''


# ---- write: lock, backup, set in place, atomic replace, one log line
def _indent(text):
    m = re.search(r'\n( +)"', text)
    return len(m.group(1)) if m else 1


def write_key(path, dotted, value, remove=False):
    """Set (or remove) one dotted key in a JSON file, other keys and their order untouched; -> the old value."""
    with locked(path):
        text = open(path, encoding='utf-8').read() if osp.isfile(path) else '{}\n'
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
        if osp.isfile(path):
            stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
            with open(f'{path}.bak-{stamp}', 'w', encoding='utf-8', newline='') as fh:
                fh.write(text)
        nl = '\r\n' if '\r\n' in text else '\n'
        tmp = f'{path}.tmp-{os.getpid()}'
        with open(tmp, 'w', encoding='utf-8', newline='') as fh:
            fh.write(json.dumps(data, indent=_indent(text), ensure_ascii=False).replace('\n', nl) + nl)
        os.replace(tmp, path)
        return old


def set_setting(key, value, kind=None, repo=None, layer='machine', decision='', why='', via='cli', reset=False):
    """The one writer: validate, write the layer file at the key (or steps.byKind / byRepo), log. -> (0, msg) | (1, why)."""
    if layer not in ('machine', 'personal'):
        return 1, f'--layer {layer}: machine | personal (org: the org repo, kitty-org)'
    bad = check_value(key, None if reset else value, decision, via)
    if bad:
        return 1, bad
    path = layer_file(layer)
    at = f'steps.byKind.{kind}.{key}' if kind else f'steps.byRepo.{repo}.{key}' if repo else key
    if kind or repo:   # a dotted key inside byKind / byRepo: one map entry, not a path
        data = (load_json(path)[0] or {}) if osp.isfile(path) else {}
        m = (((data.get('steps') or {}).get('byKind' if kind else 'byRepo') or {}).get(kind or repo) or {})
        old = m.get(key)
        m = {k: v for k, v in m.items() if k != key} if reset else {**m, key: value}
        write_key(path, f'steps.{"byKind" if kind else "byRepo"}.{kind or repo}', m)
    else:
        old = write_key(path, key, value, remove=reset)
    who = 'owner-ui' if via == 'ui' else (os.environ.get('KIT_AGENT') or 'cli')
    kitlog('params-changes', 'change', {'key': key, 'ctx': (f'kind {kind}' if kind else f'repo {repo}' if repo else layer), 'from': old, 'to': None if reset else value,
                                        'why': why or (f'decision {decision}' if decision else ''), 'who': who, 'via': via})
    return 0, f'{key}{f" ({at})" if at != key else ""}: {json.dumps(old)} -> {"default" if reset else json.dumps(value)} in {osp.basename(path)}'


# ---- command
def _val(s):
    try:
        return json.loads(s)
    except ValueError:
        return s


def cmd_settings(argv):
    verb, rest = (argv[0], argv[1:]) if argv else ('', [])
    opt = lambda n, d=None: rest[rest.index(n) + 1] if n in rest and rest.index(n) + 1 < len(rest) else d
    repos = [rest[i + 1] for i, x in enumerate(rest) if x == '--repo' and i + 1 < len(rest)]
    pos = [x for i, x in enumerate(rest) if not x.startswith('--') and (i == 0 or not rest[i - 1].startswith('--') or rest[i - 1] in ('--changed', '--json'))]
    if verb == 'list':
        rs = rows(opt('--group'), '--changed' in rest, opt('--kind'), repos)
        if '--json' in rest:
            print(json.dumps(rs, ensure_ascii=False))
        else:
            for r in rs:
                print(f'{r["key"]} = {json.dumps(r["value"])} ({r["source"]}; class {r["class"]}{"; default " + json.dumps(r["default"]) if r["source"] != "default" else ""})')
        return 0
    if verb == 'explain' and pos:
        key = pos[0]
        if key not in steps_registry():   # any config key: kit default < org < personal < machine, org _locks (kitbag.py settings_explain)
            r = settings_explain(key, KIT_DIR)
            if '--json' in rest:
                print(json.dumps(r, indent=1))
                return 0
            print(f"{key}: {json.dumps(r['value'])} from {r['winner']}" + (f" (org lock: {r['locked']})" if r['locked'] else ''))
            for x in r['layers']:
                print(f"  {x['layer']}: {'-' if x['value'] is None else json.dumps(x['value'])}")
            return 0
        r = resolve(key, opt('--kind'), repos)
        print(f'{key} (class {r["class"]}): {json.dumps(r["value"])} from {r["source"]}')
        print(f'  default: {json.dumps(steps_registry()[key].get("default"))}')
        for n, v in r['trace']:
            print(f'  {n}: {json.dumps(v)}')
        if r['replacement']:
            print(f'  off means: {r["replacement"]}')
        return 0
    if verb in ('set', 'reset') and pos and (verb == 'reset' or len(pos) > 1):
        rc, msg = set_setting(pos[0], None if verb == 'reset' else _val(pos[1]), opt('--kind'), repos[0] if repos else None, opt('--layer', 'machine'),
                              opt('--decision', ''), opt('--why', ''), opt('--via', 'cli'), verb == 'reset')
        print(msg, file=sys.stderr if rc else sys.stdout)
        return rc
    print(__doc__.split('\n\n')[1], file=sys.stderr)
    return 2


COMMANDS = {'settings': cmd_settings}
ARGS = {'settings': ({'--changed', '--json'}, {'--group', '--kind', '--repo', '--layer', '--decision', '--why', '--via'}, False)}
