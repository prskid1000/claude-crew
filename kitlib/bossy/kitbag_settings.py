"""kitbag_settings.py (plugin): the settings catalog and the one settings writer (owner 2026-12-01 "make it editable", "make all
settings one", facets and a control per type).

  python -X utf8 kitlib/bossy/kitbag.py settings list [--where <facet>=<v>,<v>]... [--q "<words>"] [--group <g>] [--changed] [--kind <k>] [--repo <r>] [--json]
  python -X utf8 kitlib/bossy/kitbag.py settings facets [--json]   # counts per facet; dead (unread params) and duplicate (two registries) candidates
  python -X utf8 kitlib/bossy/kitbag.py settings stale [--json]   # kit-tuned keys untouched 30+ d by cause (learny prep: one digest line + sidecar)
  python -X utf8 kitlib/bossy/kitbag.py settings audit [--json] [--days N] [--at <iso>] [--dry-run]   # class A / B / C / D per key + drift (learny prep, weekly: ledger rows)
  python -X utf8 kitlib/bossy/kitbag.py settings lifecycle [--json]   # delete / merge / inline candidates over the window (plan 5c)
  python -X utf8 kitlib/bossy/kitbag.py settings explain <key> [--kind k] [--repo r] [--json | --full]   # each layer's value (cut at 300 chars) and the winner
  python -X utf8 kitlib/bossy/kitbag.py settings keys [--write]   # skills/crafty/references/settings-keys.md: a row per key (exit 1 stale; lint SET-KEYS)
  python -X utf8 kitlib/bossy/kitbag.py settings check [--json]   # SET-LAYER, SET-MISSPELT, SET-UNDECLARED, SET-NOREAD, SET-RENAMED, SET-NEEDS, SET-FEATURE, SET-DEFAULT, SET-UNIT, SET-VALUE, NAME-LEGACY, NAME-DUP-HELPER (also in kitbag.py lint); an unknown explain key: exit 2 + the nearest
  python -X utf8 kitlib/bossy/kitbag.py settings set <key> <value> [--kind k | --repo r] [--level user|machine|org|project|kit] [--decision <id>] [--why "<text>"]
  python -X utf8 kitlib/bossy/kitbag.py settings reset <key> [--kind k | --repo r] [--level user|machine|org|project|kit] [--why "<text>"]
  python -X utf8 kitlib/bossy/kitbag.py settings unset <key> [--level user|machine|org] [--why "<text>"]   # drop a key no catalog holds (renamed, dead, unknown); a live one: reset
  python -X utf8 kitlib/bossy/kitbag.py settings mode list|show|diff|use|save|delete|interview ...   # work modes (kitbag_modes.py)
  python -X utf8 kitlib/bossy/kitbag.py settings dash --json     # the dashboard's Settings data: rows, facets, controls, the page's edit token, edit statuses
  python -X utf8 kitlib/bossy/kitbag.py settings open           # prints where to edit (the dashboard's URL)

Keys: every entry of steps.registry.json, params.registry.json and kit.example.json (settings.facets.json: maps, ordered,
skip). Facets: audience and kind (settings.facets.json rules, lint STEP-META), layer (each layer setting it; the winner), class, board (hidden: off the dashboard unless changed or class b / c), state (changed: by a person,
week, locked, unused, duplicate, secret, learned, collecting: no measurement yet or under 5 observations; a learned key's doc: rule,
source, window, clamp); a control per type (control_of; an entry's own `control` must fit its type).
set / reset validate (modes, type, range, port, URL, a machine-layer path exists) and refuse class c, an org-locked key and a
secret; a class b key off and a fixed key (settings.facets.json owners) need --decision <id> (the owner's own dashboard edit is the owner's
word, who owner-ui); a personal value looser than a team policy key needs one on every route; an orgOnly key: --level org. Levels: user
(kit.personal.local.json; the default) | machine (kit.local.json; the default for machine keys and where a key already lives) |
org (org/kit.org.json, committed and pushed to the org repo's origin on gitHost, never a kit remote; person-keyed keys refused) |
project (the org file's steps.byRepo.<repo>; needs --repo) | kit (kit.example.json; a kit worktree only, never the live clone).
Each write: a lock, a .bak copy (bak_name; org: git is the backup), the key set in place (order, _readme, indent kept), an atomic
replace, one params-changes line (at, key, ctx, from, to, why, who, via). Learned tunables also: bossy.py param pin|unpin|reset.
Dashboard edits (owner 2026-12-01; server 2026-12-02, dec-dashboard-2/-3): each page build embeds tok = HMAC(.state machine key,
build|exp), 24 h; a Save signs {id, build, exp, tok, body, sig = HMAC(tok, id|body)} and POSTs it to kitbag_serve.py; apply_post
checks token, signature, expiry and replay, applies each edit as the owner's click (via ui) and keeps a status per key (.state
edits.json, with the key).
Exit codes: 0 ok · 1 refused · 2 usage error.
Sections: L54-573 catalog · L576-582 live · L585-642 drift · L645-799 rows · L802-897 check · L900-1262 write · L1265-1284 moved
"""
import contextlib, datetime, json, os, re, sys, time
import os.path as osp
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING

from _kit import clock, steps as kit_steps
from _kit.jsonio import loads_or_text, read_text, write_atomic
from _kit.params import clamp as param_range
from _kit.paths import hash_text
from _kit.proc import run_exe
if TYPE_CHECKING:   # kitbag.py injects these at load (load_plugins); named here for pyright only
    from kitbag import (CONF_DOC, KIT_DIR, ORG_PERSONAL, PARAMS_JSON, PARAM_FIXED, PARAM_WINDOWS, PERSONAL_JSON, STEPS_JSON, bak_name, cfg_at,
                        conf_rows, config_layers, git, kit_path, kit_stamp, kitlog, load_json, local_config_path, locked,
                        main_clone, org_config, org_dir, param_spec, param_unmeasured, plugin, read, resolve_config, settings_explain, step_resolve,
                        steps_registry, tracked)

# ---- catalog: every key once (step > param > config), its type, facets and control; static (registries + kit.example.json)
SECRET = re.compile(r'(?i)(?:^|\.)(?:token|\w*(?:password|secret|apikey|api_key)\w*)$')   # the last key word: a token count is no secret


def is_secret(key, c=None):
    """A step names its secret (steps.dev.precheck.SECRET is a check); other keys: their entry or the name."""
    c = c or {}
    return bool((c.get('entry') or {}).get('secret') or (c.get('origin') != 'step' and SECRET.search(key)))


EXAMPLE_JSON = 'kitlib/crafty/kit.example.json'
DESC_JSON = 'kitlib/bossy/settings.desc.json'   # the Description line of a step or param key where a registry has none (owner 2026-12-02)
KEYS_MD = 'skills/crafty/references/settings-keys.md'   # every key's row, generated (settings keys --write); kept by hand: group intros, config keys' Description (dec-settings-2)
DURATION = {'ms': 0.001, 's': 1, 'min': 60, 'h': 3600, 'd': 86400}
CONTROLS = {'boolean': {'toggle'}, 'modes': {'toggle', 'segmented', 'dropdown'}, 'number': {'slider', 'number', 'duration', 'port'},
            'list': {'chips', 'order', 'range', 'json'}, 'map': {'map', 'json'}, 'string': {'text', 'template', 'path', 'url'}, 'any': {'json'}}
FACETS = ('audience', 'kind', 'layer', 'class', 'owner', 'state')
OWNERS = ('learned', 'derived', 'fixed', 'setup')   # who sets a key (settings.facets.json owners; owner 2026-12-15 dec-settings)
WRITE_LEVELS = ('user', 'machine', 'org', 'project', 'kit')   # notes' level words (notes-design.md section 1); project = org byRepo
SHARED_LEVELS = ('org', 'project', 'kit')   # committed files: no person-keyed key
UNLOCKED_LEVELS = ('org', 'kit')   # an org lock binds the rest (step_resolve drops byRepo values under a lock)
KIT_WRITERS = ('learner', 'setup', 'supervise')   # params-changes who of the kit's own writes: never a person's change


FACETS_JSON = 'kitlib/bossy/settings.facets.json'   # audiences, kinds, rules, views, baselines (out of steps.registry.json: its budget)


def facet_rules(kit=None):
    return load_json(osp.join(kit or KIT_DIR, FACETS_JSON))[0] or {}


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f.is_integer() else f


def param_default(sp):
    """A param spec's default: a number, or 'auto' (its code works the number out)."""
    return 'auto' if sp.get('default') == 'auto' else _num(sp.get('default'))


def _placeholder(v):
    """An example value that only shows the shape (<...>, /path/to/..., a map keyed <target>): no default."""
    if isinstance(v, str):
        return bool(re.match(r'^<.*>$|^/path/to/', v))
    if isinstance(v, dict):
        ks = [k for k in v if not k.startswith('_')]
        return bool(ks) and all(_placeholder(k) for k in ks)
    return isinstance(v, list) and bool(v) and all(_placeholder(x) for x in v)


def _sample(ex, key, v):
    """A value kit.example.json only illustrates (a placeholder, or a key under its _examples list): shown as 'example', never a default."""
    return _placeholder(v) or any(key == e or key.startswith(e + '.') for e in ex.get('_examples') or [])


def _base(v):
    return 'map' if isinstance(v, dict) else 'boolean' if isinstance(v, bool) else 'number' if isinstance(v, (int, float)) \
        else 'list' if isinstance(v, list) else 'string' if isinstance(v, str) else 'any'


def config_doc(key, docs, readme):
    """A config key's doc: the skills/crafty/references/configuration.md row (conf_rows) naming it or its parent, else the nearest _readme; a long shared text
    is cut to the clauses naming the key's last word."""
    best = ''
    for names, text in docs.items():
        for n in re.split(r',\s*', names):
            n = n.strip('` ')
            if n and text and (key == n or key.startswith(n + '.')) and len(n) > len(best.split('\0')[0]):
                best = n + '\0' + text
    if best.split('\0')[0] == key:
        return best.split('\0', 1)[1]
    text = best.split('\0', 1)[1] if best else readme or ''
    last = key.rsplit('.', 1)[-1]
    parts = [p for p in re.split(r';\s+', text) if re.search(r'\b' + re.escape(last) + r'\b', p)]
    return '; '.join(parts) if parts and len(text) > 160 else text


_CAT = {}   # kit -> (its input files' (mtime_ns, size), catalog): one build per edit, not one per row


def catalog(kit=None):
    """{key: {key, origin step|param|config, base, default, example, modes, min, max, unit, doc, desc, group, class, entry, learned}};
    built again only when a registry, the example, the desc / facets file or configuration.md moves (callers never change it)."""
    kit = kit or KIT_DIR
    stamp = []
    for f in (STEPS_JSON, PARAMS_JSON, FACETS_JSON, DESC_JSON, EXAMPLE_JSON, CONF_DOC, KEYS_MD):
        try:
            st = os.stat(osp.join(kit, f))
            stamp.append((st.st_mtime_ns, st.st_size))
        except OSError:
            stamp.append(None)
    hit = _CAT.get(kit)
    if not hit or hit[0] != stamp:
        hit = _CAT[kit] = (stamp, _catalog(kit))
    return hit[1]


def _catalog(kit):
    reg = {'steps': kit_steps.registry(kit)}   # family rows (docs.*.code) expanded to their leaves
    fr = facet_rules(kit)
    dj = load_json(osp.join(kit, DESC_JSON))[0] or {}
    pdesc = dj.get('desc') or {}   # the plain line where a registry has none (a param's doc is its rule)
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
        top = param_range(sp, d)[1]   # the learner's range; the owner's own value may sit outside it
        clamp = f'{_num(sp.get("floor")) if sp.get("floor") else _num(round(d / 4, 3))}..{_num(top)}{" (owner cap)" if sp.get("cap") else ""}'
        out[key] = {'key': key, 'origin': 'param', 'base': 'number', 'default': param_default(sp), 'modes': None, 'min': lo, 'max': hi, 'unit': unit,
                    'doc': (f'owner-set ({sp.get("tier", "fixed")})' if how == 'config' else f'learned: rule {how} {rule}'.rstrip() + f'; source {sp.get("src", "-")}; '
                            f'window {_num(sp.get("win")) or PARAM_WINDOWS.get(sp.get("tier"), 90)} d ({sp.get("tier", "-")}); clamp {clamp}; a value here pins it') + (f', {unit}' if unit else ''),
                    'group': key.split('.')[0], 'class': 'a', 'entry': {}, 'learned': how != 'config', 'needs': [], 'reads': [], 'desc': pdesc.get(key, ''), 'spec': sp}
    ex = load_json(osp.join(kit, EXAMPLE_JSON))[0] or {}
    docs, maps, skip = conf_rows(kit), set(fr.get('maps') or []), set(fr.get('skip') or [])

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
                v = cfg_at(ex.get('_defaults') or {}, key) if v is None else v   # a null sample (setup copies none): its code default, typed
                doc = config_doc(key, docs, rd)
                pdf = out[key]['default'] if key in out and out[key]['origin'] == 'param' else None   # a sample map over a param: the param's default is what code reads (qa.seatGB 1.5, not null)
                smp = _sample(ex, key, v)
                out[key] = {'key': key, 'origin': 'config', 'base': _base(v), 'default': pdf if smp else v, 'example': v if smp else None,
                            'modes': None, 'min': None, 'max': None, 'unit': '', 'doc': doc, 'group': key.split('.')[0], 'class': 'a',
                            'entry': {}, 'needs': [], 'reads': [], 'desc': (out.get(key) or {}).get('desc') or doc or pdesc.get(key, ''),
                            **{x: out[key][x] for x in ('spec', 'learned') if x in (out.get(key) or {})}}   # a map over a param keeps its learning
                if out[key]['base'] == 'any':   # an empty default: its type is declared (facets emptyTypes), else a text
                    out[key]['base'], *out[key]['also'] = (fr.get('emptyTypes') or {}).get(key, 'string').split('|')
    walk(ex, '', '')
    walk(ex.get('_defaults') or {}, '', '')   # a key only _defaults holds (media): a code default, no sample setup copies
    fam = family_rows(pdesc, {k for k, c in out.items() if c['base'] == 'map'})
    cdesc = keys_doc(kit)[1]
    for c in out.values():   # a config key's KEYS_MD row, else the desc file (written from the code that reads it); else a step's doc
        own = (cdesc.get(c['key']) if c['origin'] == 'config' else '') or desc_line(pdesc, c['key'], fam)
        c['desc'] = own or c.get('desc') or c['entry'].get('desc') or c['doc']
        c['desc_own'] = bool(own or c['entry'].get('desc'))   # a doc fallback is no description (lint)
        c['owner'] = owner_of(c, fr)
        if c['base'] == 'map':
            c['desc_entry'] = pdesc.get(c['key'] + '.*', '')
    return out


KEYS_HEAD = ('# Settings keys\n'
             'GENERATED by `kitbag.py settings keys --write` from the registries, `kit.example.json` and `settings.desc.json` (lint SET-KEYS).\n'
             'Written here by hand: a group\'s text under its heading and the Description of a config key (`kit.example.json`); every\n'
             'other cell is regenerated. Groups: configuration.md "Configuration". One key: `kitbag.py settings explain <key>`.')


def _cells(line):
    """A table row's cells; `\\|` is a pipe inside a cell."""
    return [x.replace('\\|', '|').strip() for x in re.split(r'(?<!\\)\|', line.strip()[1:-1])]


def keys_doc(kit=None):
    """({group: its text}, {key: Description}): the hand-written parts of KEYS_MD the generator keeps."""
    intros, descs, g = {}, {}, None
    for line in (read(osp.join(kit or KIT_DIR, KEYS_MD)) or '').replace('\r\n', '\n').split('\n'):
        if line.startswith('## '):
            g = line[3:].strip()
        elif g and line.startswith('| `') and len(c := _cells(line)) == 4 and c[3]:
            descs[c[0].strip('`')] = c[3]
        elif g and not line.startswith(('| `', '| Key |', '|---')):   # a group's text: blank lines and its own tables kept
            intros.setdefault(g, []).append(line)
    return {g: t for g, v in intros.items() if (t := '\n'.join(v).strip('\n'))}, descs


def render_keys(kit=None):
    """KEYS_MD as it should be: a section per group (its kept text), a row per key: Key | Default | Type | Description."""
    kit = kit or KIT_DIR
    cat, (intros, descs) = catalog(kit), keys_doc(kit)
    pdesc = (load_json(osp.join(kit, DESC_JSON))[0] or {}).get('desc') or {}   # a config key's line left there moves into its row (lint names the leftover)
    esc = lambda s: str(s).replace('\n', ' ').replace('|', '\\|')
    groups = {}
    for k in sorted(cat, key=str.lower):
        groups.setdefault(cat[k]['group'] or k.split('.')[0], []).append(cat[k])
    out = [KEYS_HEAD]
    for g in sorted(groups, key=str.lower):
        out += ['', f'## {g}'] + ([intros[g]] if intros.get(g) else []) + ['| Key | Default | Type | Description |', '|---|---|---|---|']
        for c in groups[g]:
            d = c['default'] if c['default'] is not None else c.get('example')
            dv = '' if is_secret(c['key'], c) or d is None else json.dumps(d, ensure_ascii=False)
            dv = dv if len(dv) <= 60 else dv[:59] + '…'
            typ = '/'.join(map(str, c['modes'])) if c['modes'] else ' '.join(x for x in (c['base'], c['unit']) if x)
            desc = (descs.get(c['key']) or pdesc.get(c['key'], '')) if c['origin'] == 'config' else c['desc']
            out.append(f'| `{c["key"]}` | {esc(dv)} | {esc(typ)} | {esc(desc)} |')
    body = '\n'.join(out) + '\n'
    return plugin('sections').sec_check(KEYS_MD, body)[1] or body   # its Sections: map, as the pre-commit hook writes it


def keys_stale(kit=None):
    """'' or why KEYS_MD differs from render_keys (lint SET-KEYS)."""
    kit = kit or KIT_DIR
    have = (read(osp.join(kit, KEYS_MD)) or '').replace('\r\n', '\n')
    return '' if have == render_keys(kit) else f'{KEYS_MD}: ' + ('missing' if not have else 'stale') + ': python -X utf8 kitlib/bossy/kitbag.py settings keys --write'


def judged(c):
    """SET-NOREAD's exemption: the key's own desc line (desc_own, family rows too) says 'judgement: <why>'; a doc or _readme fallback never does."""
    return bool(c.get('desc_own')) and 'judgement:' in str(c.get('desc') or '')


def map_entry(key, cat=None):
    """(map key, entry) when key is one entry of a map-valued setting (budget.estimate.devy), else None."""
    cat = cat if cat is not None else catalog()
    if key in cat:
        return None
    for i in range(key.count('.'), 0, -1):
        head, entry = key.rsplit('.', i)[0], key[len(key.rsplit('.', i)[0]) + 1:]
        if (cat.get(head) or {}).get('base') == 'map':
            return head, entry
    return None


def facets_of(c, fr):
    """(audience, kind): the entry's own, else the first _facets rule (a glob, or its parent for a `x.*` rule); kind '' -> unit, key word, type."""
    e, key = c.get('entry') or {}, c['key']
    hit = next((r for r in fr.get('rules') or [] if fnmatchcase(key, r[0]) or (r[0].endswith('.*') and key == r[0][:-2])), None)
    kind = e.get('kind') if e.get('kind') in (fr.get('kinds') or []) else (hit[2] if hit and len(hit) > 2 else '') \
        or (fr.get('kindByUnit') or {}).get(c.get('unit') or '') \
        or next((k for rx, k in fr.get('kindByWord') or [] if re.search(rx, key.rsplit('.', 1)[-1])), '') \
        or {'boolean': 'flag', 'number': 'limit', 'modes': 'policy'}.get(c['base'], 'policy')
    return e.get('audience') or (hit[1] if hit else ''), kind


def family_rows(pdesc, maps):
    """The desc file's family rows (docs.*.code): a key with * that is no <map>.* entry line; longest first."""
    return sorted((g for g in pdesc if '*' in g and not (g.endswith('.*') and g[:-2] in maps)), key=len, reverse=True)


def desc_line(pdesc, key, fam):
    """A key's own desc line, else its longest family row with {entry} = the part the * stands for; '' = none."""
    if pdesc.get(key):
        return pdesc[key]
    g = next((g for g in fam if fnmatchcase(key, g)), '')
    head, _, tail = g.partition('*')
    return pdesc[g].replace('{entry}', key[len(head):len(key) - len(tail)]) if g else ''


def owner_of(c, fr):
    """learned (a learning spec) | derived | fixed | setup: the exact key in settings.facets.json owners, else its longest glob; '' = none (STEP-META)."""
    if c.get('learned'):
        return 'learned'
    key, best = c['key'], ('', -1)
    for o, globs in (fr.get('owners') or {}).items():
        for g in globs if isinstance(globs, list) else []:
            n = 999 if g == key else len(g) if fnmatchcase(key, g) else -1
            best = (o, n) if n > best[1] else best
    return best[0]


def _team_match(key, globs):
    return any(fnmatchcase(key, g) or key.startswith(g + '.') for g in globs or [])   # a map's entry too


def team_rules(kit=None):
    """settings.facets.json team: {policy: [globs], orgOnly: [globs]} (read once per kit: setup asks it per option key)."""
    k = kit or KIT_DIR
    if k not in _TEAM:
        _TEAM[k] = facet_rules(k).get('team') or {}
    return _TEAM[k]


_TEAM = {}


def team_problem(key, value, layer, decision):
    """'' or why a personal (user / machine) write breaks a team rule: an orgOnly key while an org layer exists; a team policy value looser
    than the team's (org, else default; modes: later = looser, a map: any other value) without --decision (owner dec-may-personal)."""
    fr = team_rules()
    if layer not in ('user', 'machine') or value is None or any(key == p or key.startswith(p + '.') for p in ORG_PERSONAL):
        return ''
    org = org_config()
    if not org:   # no org layer: the person's value is the team's
        return ''
    if _team_match(key, fr.get('orgOnly')):
        return f'{key}: a team setting (team orgOnly): --level org (the org repo), never a personal value'
    if decision or not _team_match(key, fr.get('policy')):
        return ''
    cat = catalog()
    c, me = cat.get(key) or {}, map_entry(key, cat)
    team = cfg_at(org, key)
    if team is None:
        team = _at(cat[me[0]]['default'] or {}, me[1].split('.')) if me else c.get('default')
    if team is None:   # the team never set it: only an off-ish value loosens it
        return f'{key}: a personal {json.dumps(value)} turns off a team policy: needs --decision <id> (owner dec-may-personal)' if value in (False, 'off', 'none', 0) else ''
    md = [str(m) for m in c.get('modes') or []]
    looser = (md.index(str(value)) > md.index(str(team))) if str(value) in md and str(team) in md else value != team
    return f'{key}: a personal {json.dumps(value)} loosens the team policy {json.dumps(team)}: needs --decision <id> (owner dec-may-personal; bossy.py decide ask)' if looser else ''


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


DESC_STOP = set('a an the of to in on for and or is it its by at as be from this that per one each when how what which'.split())


def desc_problems(c):
    """The Description column (owner 2026-12-02 "tell what each does"): a line that says more than its key name; a number says what
    raising or lowering it does (a port, an address, does not); a map says what one entry does ({entry} in its <map>.* line)."""
    key, d = c['key'], str(c.get('desc') or '').strip()
    where = f'{KEYS_MD} row' if c.get('origin') == 'config' else f'{DESC_JSON} desc'
    if not d or not c.get('desc_own', True):
        return [f'{key}: no description: one line, what it does and its unit ({where})']
    if len(d) > 200:
        return [f'{key}: description over 200 chars: one line ({where})']
    kw = {w.lower() for w in re.findall(r'[A-Z]?[a-z]+|\d+', key)}
    own = [w for w in re.findall(r'[a-z]+', re.sub(r'\([^)]*\)\s*$', '', d.lower())) if w not in kw and w not in DESC_STOP]
    out = [f'{key}: description "{d[:60]}" only restates the key: say what it controls ({where})'] if len(own) < 4 else []
    if re.search(r'(?i)changes nothing|has no effect|no (script|code|step) (reads|uses)', d):   # owner 2026-12-03 "settings reduced?": a dead setting goes
        out.append(f'{key}: its description says it does nothing: remove the setting (registry, desc, docs) or wire it ({where})')
    if c['base'] == 'number' and not re.search(r'(?i)port$', key) and not re.search(r'(?i)\b(higher|lower|more|fewer|less|longer|shorter|raise|larger|smaller)\b|\b0 (=|means|turns|is)', d):
        out.append(f'{key}: a number\'s description says what raising or lowering it does ({where})')
    if not learn_text(c):
        out.append(f'{key}: no "How it\'s learned" line: its {PARAMS_JSON} spec needs how quantile|peak|ewma|aimd and src {"|".join(LEARN_SRC)}')
    if c['base'] == 'map' and '{entry}' not in str(c.get('desc_entry') or ''):
        out.append(f'{key}: a map needs "{key}.*": what one entry does, with {{entry}} ({where})')
    return out


LEARN_SRC = {'elapsed': 'measured run times (a timeout counts as too short)', 'gap': 'measured time between the events it paces',
             'age': 'the age of the oldest record a read needed', 'peak': 'measured peak sizes', 'count': 'counted amounts',
             'share': 'measured shares', 'spend': 'tokens actually spent'}
LAYER_WORDS = {'default': 'the kit default', 'user': 'your user layer', 'machine': 'this machine\'s layer', 'org': 'the org layer'}


def learn_text(c, layer='default'):
    """Format learned parameter rationale string for settings catalog from params.registry.json spec and learner logic."""
    sp = c.get('spec') or {}
    if not c.get('learned') or sp.get('how') == 'config':
        why = PARAM_FIXED.get(sp.get('fixed') or '')
        return f'Fixed: set by hand (not learned{": " + why if why else ""}); now from {LAYER_WORDS.get(layer, layer)}'
    how, src, n = sp.get('how'), sp.get('src'), lambda x, d: _num(sp.get(x, d))
    q, k, d, unit = n('q', .95), n('k', 1.5), _num(sp.get('default')) or 0, sp.get('unit', '')
    if src not in LEARN_SRC or how not in ('quantile', 'peak', 'ewma', 'aimd'):
        return ''
    if c.get('key') in _nosrc():   # no param_obs site: the rule below never runs
        return f'Not learning yet: no code measures {LEARN_SRC[src]}; its default is used (rule when it does: {how})'
    safe_up = sp.get('safe', 'up') != 'down'
    method = {'quantile': f'p{_num(round(100 * q))} of {LEARN_SRC[src]} × {k}' + (f' (p90 × {_num(2 * k)} under {round(5 / (1 - q))} samples)' if q > .9 else ''),
              'peak': f'p95 of {LEARN_SRC[src]} (7-day half-life) × {k}; an out-of-memory sets at least 1.2 × that peak',
              'ewma': f'moving average of {LEARN_SRC[src]} + {k} × their spread',
              'aimd': f'+10% after {n("min", 5)} failure-free runs; a failure {"doubles" if safe_up else "halves"} it'}[how]
    win = n('win', PARAM_WINDOWS.get(sp.get('tier'), 90))
    top = param_range(sp, d)[1]
    lo = n('floor', 0) or _num(round(d / 4, 3))
    up, down = _num(round(100 * n('up', .25))), _num(round(100 * min(.1, n('down', .1))))
    rng = f'never below {lo} or above {_num(top)}{" (owner cap)" if sp.get("cap") else ""} {unit}'.rstrip() if d else 'never below ¼ or above 4 × its default'
    return '; '.join(x for x in (
        f'Learned: {method}', ('' if how == 'aimd' else 'grows when they grow, shrinks when they drop; ') + rng,
        f'last {win} d, {n("min", 5)}+ samples' + (', shrinks only on a full window' if sp.get('tier') == 'structural' else ''),
        f'{"+" if safe_up else "−"}{up}% / {"−" if safe_up else "+"}{down}% a day at most; ' + ('rises when over 10% of calls time out; a hang never raises it' if sp.get('class') == 'timeout' else f'a failure {"raises" if safe_up else "lowers"} it at once'),
        'shadow until within 20% of actual (10+ checks)' if sp.get('gate') == 'accuracy' else '',
        'used after the shadow days at confidence 0.5+; over 2 × default needs the owner') if x)


def meta_problems(kit):
    """STEP-META: every key has a known audience and kind; rules and views name known facets; an entry's control fits its type."""
    fr, out = facet_rules(kit), []
    aud, kinds = set(fr.get('audiences') or []), set(fr.get('kinds') or [])
    if not fr:
        return [f'{FACETS_JSON}: no facets (audiences, kinds, rules)']
    for r in fr.get('rules') or []:
        if len(r) != 3 or r[1] not in aud or (r[2] and r[2] not in kinds):
            out.append(f'_facets rule {json.dumps(r)}: [glob, audience, kind or ""] from audiences / kinds')
    out += [f'{FACETS_JSON} owners "{o}": one of {", ".join(OWNERS[1:])} (learned comes from a params.registry.json spec)'
            for o in fr.get('owners') or {} if o not in OWNERS[1:]]
    for name, v in (fr.get('views') or {}).items():
        if set(v) - set(FACETS) - {'q'}:
            out.append(f'_facets view "{name}": facets are {", ".join(FACETS)}, q')
    cat = catalog(kit)
    for c in cat.values():
        out += desc_problems(c)
        a, k = facets_of(c, fr)
        if a not in aud:
            out.append(f'{c["key"]}: no audience (an _facets rule or the entry\'s own audience)')
        if k not in kinds:
            out.append(f'{c["key"]}: kind "{k}" is not one of _facets kinds')
        if not c['owner']:
            out.append(f'{c["key"]}: no owner ({" | ".join(OWNERS[1:])}): add it to {FACETS_JSON} owners (nobody edits settings files)')
        ctl = (c.get('entry') or {}).get('control')
        if ctl and ctl not in CONTROLS.get(c['base'], set()):
            out.append(f'{c["key"]}: control {ctl} does not fit its type {c["base"]} ({", ".join(sorted(CONTROLS.get(c["base"], [])))})')
    out += [f'{DESC_JSON} desc.{x}: not a setting (or <map>.* of a map, or a family row with one * a key matches)' for x in (load_json(osp.join(kit, DESC_JSON))[0] or {}).get('desc') or {}
            if x not in cat and not (x.endswith('.*') and (cat.get(x[:-2]) or {}).get('base') == 'map')
            and not (x.count('*') == 1 and any(fnmatchcase(k, x) for k in cat))]   # {entry} is the one * part
    out += [f'{DESC_JSON} desc.{x}: a config key: its Description is its {KEYS_MD} row (settings keys --write moves it; then drop this line)'
            for x in (load_json(osp.join(kit, DESC_JSON))[0] or {}).get('desc') or {} if (cat.get(x) or {}).get('origin') == 'config']
    return out + guard_deadline_problems(kit)


def guard_deadline_problems(kit):
    """The guard client's own deadline (guard_client.py DUE ms) ends before settings.json's hook timeout for it (KA5 H19)."""
    txt = read_text(osp.join(kit, 'kitlib', 'crafty', 'guard_client.py')) or ''
    ms = re.search(r"KIT_GUARD_TIMEOUT_MS'\) or 0\) or (\d+)\)", txt)
    hooks = [h for v in ((load_json(osp.join(kit, 'settings.json'))[0] or {}).get('hooks') or {}).values() for g in v or [] for h in g.get('hooks') or []]
    sec = min([float(h['timeout']) for h in hooks if 'guard_client.py' in json.dumps(h) and h.get('timeout')] or [0]) or None
    if not ms or not sec:
        return ['settings.json / guard_client.py: no guard hook timeout or client deadline found (KIT_GUARD_TIMEOUT_MS default)'] if txt else []
    return [] if int(ms.group(1)) <= sec * 1000 - 500 else [f'kitlib/crafty/guard_client.py: deadline {ms.group(1)} ms is not 500 ms under the settings.json guard hook timeout {sec:g} s (interpreter start): lower it']


def lint_hook(k, problems, flags):
    """Lint hook checking config catalog, param defaults, and unused/unregistered settings."""
    for p in meta_problems(k.dir):
        problems.append(('STEP-META', STEPS_JSON, p))
    if (why := keys_stale(k.dir)):
        problems.append(('SET-KEYS', KEYS_MD, why))
    found, und = plugin('settings_check').settings_check(k.dir)
    base = facet_rules(k.dir).get('undeclared')
    if '--ratchet' in flags and base is not None and len(und) < int(base):   # the count may only fall
        p = osp.join(k.dir, FACETS_JSON)
        t = re.sub(r'("undeclared":\s*)\d+', lambda m: m.group(1) + str(len(und)), read(p), count=1)
        with open(p, 'w', encoding='utf-8', newline='') as fh:
            fh.write(t)
        print(f'kitbag lint --ratchet: {FACETS_JSON} undeclared {base} -> {len(und)}')
    problems.extend(found)


_CAND = {}


_SRC = {}   # path -> ((mtime_ns, size), text): settings check reads each code file once per process, again only after a change


def src_of(kit, f):
    """A tracked file's text (read), cached until its mtime or size moves."""
    p = osp.join(kit, f)
    try:
        st = os.stat(p)
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        return read(p)
    hit = _SRC.get(p)
    if not hit or hit[0] != key:
        hit = _SRC[p] = (key, read(p))
    return hit[1]


def candidates(kit=None):
    """(dead, dup): params no tracked code names (literal or a built family key), keys with a default in two registries."""
    kit = kit or KIT_DIR
    if kit in _CAND:
        return _CAND[kit]
    params = (load_json(osp.join(kit, PARAMS_JSON))[0] or {}).get('params') or {}
    steps = kit_steps.registry(kit)
    ex = load_json(osp.join(kit, EXAMPLE_JSON))[0] or {}
    texts = {f: src_of(kit, f) for f in tracked(kit) if f.endswith(('.py', '.js')) and (not f.startswith('kitlib/tests/') or f == 'kitlib/tests/kit_tests.py')}   # the runner reads kitTests.* (audit P7)
    code = '\n'.join(texts.values())
    was = kit_path('cache', kit=kit) + '/settings-scan.json'   # the dashboard asks every sweep, the code changes once a landing
    key = hash_text('\n'.join([code, *texts, json.dumps(params)]), 'SHA1')
    got = load_json(was)[0] or {}
    if got.get('key') != key:
        got = {'key': key, 'nosrc': sorted(param_unmeasured(texts=texts)) if texts else [],   # no file list (not a git clone): no "not learning" claim
               'fams': sorted({m.group(1) for f, t in texts.items() if f.endswith('.py') and not f.startswith('kitlib/tests/')
                               for m in OBS_SITE.finditer(t or '') if m.group(2) in '${'}),   # one site feeds many keys: gate.kindGB.<kind>
               'dead': [key for key in params if key not in code and not re.search(re.escape(key.rsplit('.', 1)[0]) + r'''\.(?:[{$]|['"]\s*\+)''', code)]}
        with contextlib.suppress(OSError):
            write_atomic(was, json.dumps(got))
    dead, _CAND[kit + '|nosrc'], _CAND[kit + '|fams'] = (set(got[x]) for x in ('dead', 'nosrc', 'fams'))
    dup = {}
    for key in set(params) | set(steps):
        srcs = [(n, d) for n, d in (('params', _num(param_spec(params[key]).get('default')) if key in params else None),
                                     ('steps', steps.get(key, {}).get('default')), ('kit.example.json', None if _sample(ex, key, cfg_at(ex, key)) else cfg_at(ex, key))) if d is not None]
        if len(srcs) > 1:
            dup[key] = srcs
    _CAND[kit] = (dead, dup)
    return _CAND[kit]


def _nosrc(kit=None):
    """Learned keys no code observes (candidates' code scan, run here when not yet): the same answer whatever ran first."""
    kit = kit or KIT_DIR
    if kit + '|nosrc' not in _CAND:
        candidates(kit)
    return _CAND[kit + '|nosrc']


# ---- live: the live clone's learned state and the stamp reader (lifecycle, stale, audit: kitbag_settings_lifecycle.py)
def live_path(name, create=False):
    """A .state entry of the live clone: a kit worktree reads and writes the main clone's learned state (one store per machine)."""
    return kit_path(name, create=create, kit=main_clone(KIT_DIR))


_when = clock.parse   # an ISO stamp -> aware datetime (naive: local); None when unreadable


# ---- drift: personal (user / machine) values vs the team (supervise, owner 2026-12-15 plan A P2-P3)
def drift(auto_fix=False):
    """[{level, what, action}]: a personal value equal to the one below it (org / user, else the learned value or default) pins the key
    against the team's next change: class a -> reset when auto_fix (a learned key's pin: the learner owns it again), class b / c -> ACT
    ask; a team rule broken (orgOnly; teamPolicy looser without a decision in its params-changes line) -> ACT."""
    cat, org, reg = catalog(), org_config(), steps_registry()
    pall = load_json(live_path('param-state'))[0] or {}
    pst, learn_on = pall.get('byKey') or {}, str(cfg_at(resolve_config(config_layers(KIT_DIR)), 'params.learning') or 'on') == 'on'
    decided, f = {}, live_path('params-changes')   # (key, ctx) -> the value a decision kept (every line, not only the newest)
    for line in read(f).split('\n'):   # a missing file: ''
        e = loads_or_text(line)
        if isinstance(e, dict) and 'decision ' in str(e.get('why') or ''):
            decided[(e.get('key'), e.get('ctx'))] = e.get('to')
    user, mach, out = raw_layer('user'), raw_layer('machine'), []
    out += [{'level': 'WATCH', 'what': f'SETTINGS RENAMED: the org layer sets {p}, now {n} (readers alias it)', 'action': f'kitbag.py settings set {n} <its value> --level org'}
            for p, n in plugin('settings_check').renamed_keys().items() if cfg_at(org, p) is not None]
    for layer in ('user', 'machine'):
        raw = user if layer == 'user' else mach
        for key in [k for k in cat if cfg_at(raw, k) is not None and cat[k]['owner'] != 'derived']:   # derived: its script writes it
            c, v = cat[key], cfg_at(raw, key)
            u2, m2 = (_drop(user, key), mach) if layer == 'user' else (user, _drop(mach, key))
            if c['origin'] == 'step':   # the effective value with and without the personal copy (aliases, byKind too)
                v, below = (step_resolve(key, reg, m, {'org': org, 'user': u})['value'] for m, u in ((mach, user), (m2, u2)))
            else:
                below = next((x for x in (cfg_at(m2, key), cfg_at(u2, key), cfg_at(org, key)) if x is not None), None)
                if below is None and c.get('learned'):   # per-context learning: never judged here
                    below = _DIFF if any(k2 != '_' and (e or {}).get('value') is not None for k2, e in (pst.get(key) or {}).items()) \
                        else _learned_now(key, c['default'], pall, learn_on)[0]
                below = c['default'] if below is None else below
            cls = (reg.get(key) or {}).get('class') or 'a'
            if decided.get((key, layer), _DIFF) == cfg_at(raw, key):   # an owner word kept it
                continue
            if v == below:
                if auto_fix and cls == 'a':
                    rc, msg, _ = set_setting(key, None, layer=layer, why='supervise: the same value as the team (drift)', via='supervise', reset=True)
                    out.append({'level': 'INFO', 'what': f'auto-fixed settings drift: {msg}' if not rc else f'settings drift {key}: reset refused: {msg}'})
                    continue
                out.append({'level': 'ACT' if cls != 'a' else 'WATCH', 'what': f'SETTINGS DRIFT: {key} {json.dumps(v)} in your {layer} layer repeats the team value: a team change will not reach you',
                            'action': f'ask the owner (class {cls}): keep it, or kitbag.py settings reset {key} --level {layer}'})
                continue
            why = team_problem(key, cfg_at(raw, key), layer, '')
            if why:
                out.append({'level': 'ACT', 'what': f'SETTINGS OVERRIDE: {why}',
                            'action': f'kitbag.py settings reset {key} --level {layer} (a team value: set it --level org)' if 'orgOnly' in why else
                            f'bossy.py decide ask (keep the personal value?), then kitbag.py settings set {key} <value> --level {layer} --decision <id>; or settings reset {key} --level {layer}'})
    return out


_DIFF = object()   # equal to no value


def _drop(d, key):
    """A copy of layer d without the dotted key."""
    d, parts = json.loads(json.dumps(d)), key.split('.')
    node = _at(d, parts[:-1]) if len(parts) > 1 else d
    if isinstance(node, dict):
        node.pop(parts[-1], None)
    return d


# ---- rows: each key's value through the layers, its facets, state, control and save layer (dashboard + settings list)
def layer_file(layer, kit=None):
    """The file a level writes: machine = kit.local.json, user = kit.personal.local.json (main clone's), org / project = org/kit.org.json,
    kit = kit.example.json."""
    if layer in ('org', 'project'):
        return osp.join(org_dir(kit or KIT_DIR), 'kit.org.json')
    if layer == 'kit':
        return osp.join(kit or KIT_DIR, EXAMPLE_JSON)
    name = 'kit.local.json' if layer == 'machine' else PERSONAL_JSON
    return local_config_path(kit or KIT_DIR, name) or osp.join(main_clone(kit or KIT_DIR), 'skills', 'crafty', name)   # local files stay under skills/


def raw_layer(layer):
    p = layer_file(layer)
    return (load_json(p)[0] or {}) if osp.isfile(p) else {}


def resolve(key, kind=None, repos=()):
    return step_resolve(key, steps_registry(), raw_layer('machine'), {'kind': kind, 'repos': list(repos), 'org': org_config(), 'user': raw_layer('user')})


def last_changes(f=None):
    """key -> its last params-changes line (at, who, from, to, ctx; person = the newest line a person wrote); f: default the live clone's."""
    out, f = {}, f or live_path('params-changes')
    for line in read(f).split('\n'):   # a missing file: ''
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get('key'):
            row = {x: e.get(x) for x in ('at', 'who', 'from', 'to', 'ctx', 'why')}
            if row['ctx'] == 'personal':   # rows before the level rename (2026-12-08): read, never rewritten
                row['ctx'] = 'user'
            person = (dict(row) if row['who'] not in (None, '', *KIT_WRITERS)   # setup rewrites the machine value; a learner line does not
                      else None if row['who'] == 'setup' else (out.get(e['key']) or {}).get('person'))
            out[e['key']] = dict(row, person=person) if person else row
    return out


def changed_since(days, last=None):
    """The keys whose last change (last_changes) is within the last `days` days."""
    since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    out = set()
    for key, e in (last if last is not None else last_changes()).items():
        if (t := _when(e.get('at'))) and t >= since:
            out.add(key)
    return out


def _sets(key, ly, alias=None):
    """The layers that set a key, byKind / byRepo maps too."""
    got = [n for n, c in ly if cfg_at(c, key) is not None or (alias and cfg_at(c, alias) is not None)]
    for _, c in ly:
        for m in ('byKind', 'byRepo'):
            if any(isinstance(v, dict) and key in v for v in (cfg_at(c, f'steps.{m}') or {}).values()):
                got.append(m)
    return list(dict.fromkeys(got))


def _learned_now(key, dflt, st, learn_on=True):
    """Resolve unpinned learned parameter value (no context) -> (value, 'pinned' | 'learned' | 'default')."""
    env = os.environ.get('KIT_PARAM_' + re.sub(r'\W', '_', key).upper())
    pin = ((st.get('pins') or {}).get(key + '|') or {}).get('value')
    lv = (((st.get('byKey') or {}).get(key) or {}).get('_') or {}).get('value')
    for v, why in ((env, 'pinned'), (pin, 'pinned'), (lv if learn_on else None, 'learned')):
        if _num(v) is not None and (why == 'pinned' or _num(v) != _num(dflt)):
            return _num(v), why
    return dflt, 'default'


def rows(group=None, changed=False, kind=None, repos=()):
    """[{key, value, default, source, layer, layers, class, owner, group, audience, kind, state, control, target, locked, secret, doc, ...}]."""
    fr, cat, reg = facet_rules(), catalog(), steps_registry()
    ly = config_layers(KIT_DIR)
    lyd, eff = dict(ly), resolve_config(ly)
    locks = lyd['org'].get('_locks') or {}
    last = last_changes()
    week = changed_since(7, last)
    dead, dup = candidates()   # its code scan also feeds collecting and the learn text: always needed
    pall = load_json(live_path('param-state'))[0] or {}
    pst, learn_on = pall.get('byKey') or {}, str(cfg_at(eff, 'params.learning') or 'on') == 'on'
    # learning: collecting = a learned key no code observes yet, or no context with enough observations
    collecting = _nosrc() | {x for x, c in cat.items() if c.get('learned') and
                                            not any((e or {}).get('n', 0) >= 5 for e in (pst.get(x) or {}).values())}
    out = []
    for key, c in cat.items():
        if group and not str(c['group']).lower().startswith(group.lower()):
            continue
        lock = locks.get(key)
        if c['origin'] == 'step':
            r = step_resolve(key, reg, lyd['machine'], {'kind': kind, 'repos': list(repos), 'org': lyd['org'], 'user': lyd['user']})
            value, src, cls = r['value'], r['source'], r['class']
        else:
            sets = [n for n, v in ly if cfg_at(v, key) is not None]
            value, cls = cfg_at(eff, key) if sets else None, 'a'
            value = c['default'] if value is None else value
            src = f'org (locked: {lock})' if lock and 'org' in sets else sets[-1] if sets and not lock else 'default'
            if c.get('learned') and not sets:   # what _kit.params.param returns: a param pin, else the learned value (was: the registry default)
                value, src = _learned_now(key, value, pall, learn_on)
        if changed and src == 'default':
            continue
        head = src.split(' ')[0]
        layer = {'kind': 'byKind', 'repo': 'byRepo', 'clamp': 'default'}.get(head, head)
        secret = is_secret(key, c)
        aud, knd = facets_of(c, fr)
        state = [s for s, on in (('changed', person_changed(layer, last.get(key))), ('week', key in week), ('locked', bool(lock)), ('unused', key in dead),
                                 ('duplicate', key in dup), ('secret', secret), ('learned', bool(c.get('learned'))), ('collecting', key in collecting)) if on]
        odd = value is not None and c['base'] in ('list', 'map', 'number', 'boolean', 'string') and _base(value) != c['base']   # holdMerge: true over a list
        ctl = 'locked' if cls == 'c' or lock or secret else 'json' if odd else control_of(c, fr, knd, value)
        out.append({'key': key, 'value': ('(set)' if value not in (None, '') else '') if secret else value, 'default': c['default'], 'example': c.get('example'),
                    'source': src, 'layer': layer, 'layers': _sets(key, ly, c['entry'].get('alias')) or ['default'], 'class': cls, 'owner': c['owner'], 'group': c['group'],
                    'origin': c['origin'], 'base': c['base'], 'modes': c['modes'], 'min': c['min'], 'max': c['max'], 'unit': c['unit'],
                    'audience': aud, 'kind': knd, 'state': state, 'control': ctl, 'doc': c['doc'], 'desc': c['desc'], 'desc_entry': c.get('desc_entry', ''), 'learn': learn_text(c, layer), 'off': (c['entry'].get('off') or {}).get('say', ''),
                    'locked': lock or ('class c (fixed)' if cls == 'c' else 'a secret: never shown or written here' if secret else ''), 'secret': secret,
                    'target': layer if layer in ('user', 'machine') else 'machine' if aud == 'machine' else 'user',
                    'last': last.get(key), 'needs': c['needs'], 'reads': c['reads'], 'dup': dup.get(key), 'board': board_of(c, fr)})
    return out


def person_changed(layer, last=None):
    """A person set it: a person's layer, or the machine layer whose last change line is no learner's or setup's (who)."""
    last = last or {}
    return layer not in ('default', 'learned') and (layer != 'machine' or (last.get('person') or last).get('who') not in (None, '', *KIT_WRITERS))


def board_of(c, fr):
    """'hidden' | 'shown' (owner 2026-12-10): the step entry's board, a param spec's board=, else hidden for a kit-tuned (learned) key or
    one in _facets.board.hidden (config keys), else shown."""
    return c['entry'].get('board') or (c.get('spec') or {}).get('board') or \
        ('hidden' if c.get('learned') or c['key'] in ((fr.get('board') or {}).get('hidden') or []) else 'shown')


def match(row, want):
    """AND across facets, OR within one (layer: any layer that sets it); q: every word in key, doc or value."""
    for fc, vals in want.items():
        vals = [v for v in vals if v]
        if not vals:
            continue
        if fc == 'q':
            hay = f'{row["key"]} {row.get("desc", "")} {row.get("doc", "")} {json.dumps(row.get("value"))}'.lower()
            if not all(w.lower() in hay for v in vals for w in v.split()):
                return False
        elif not set(vals) & set(row['layers'] if fc == 'layer' else row['state'] if fc == 'state' else [str(row.get(fc))]):
            return False
    return True


def facet_counts(rs):
    """{facet: {value: rows}} over FACETS (audience, kind, layer, class, owner, state)."""
    out = {f: {} for f in FACETS}
    for r in rs:
        for f in FACETS:
            for v in r['layers'] if f == 'layer' else r['state'] if f == 'state' else [str(r[f])]:
                out[f][v] = out[f].get(v, 0) + 1
    return out


# ---- check: is this write allowed (registry, type, range, layer)
def _fixed_problem(key, c, layer, decision, via):
    """A fixed key (owner fixed) is the kit's default: a layer value needs an owner word (--decision; the owner's dashboard edit is one)."""
    return '' if c.get('owner') != 'fixed' or layer == 'kit' or decision or via == 'ui' else \
        f'{key}: a fixed kit default (owner fixed): overriding it needs --decision <id> (bossy.py decide ask)'


_WORDS = {'guard.layout': ('warn', 'block'), 'models.mode': ('cloud', 'local', 'mixed')}   # a string key that takes only these


def value_problem(key, value, top=None, entry=None):
    """What the key's name says of a value, '' = nothing: a Pct is at most 100 (no own max), a Rx / Pattern compiles; its catalog entry: the type of a
    key with an empty default."""
    num = isinstance(value, (int, float)) and not isinstance(value, bool)
    if key in _WORDS and str(value).lower() not in _WORDS[key]:
        return f'{key}: {value!r} is not one of {"|".join(_WORDS[key])}'
    if num and key.endswith('Pct') and top is None and value > 100:
        return f'{key}: {value} is a percentage, at most 100'
    if value is not None and not num and (entry or {}).get('base') == 'number' and 'also' not in entry and (isinstance(value, bool) or value != entry['default']) and not entry['modes']:
        return f'{key}: {json.dumps(value)[:60]} is not a number'
    if value is not None and 'also' in (entry or {}) and _base(value) not in (entry['base'], *entry['also']):
        return f'{key}: {json.dumps(value)[:60]} is a {_base(value)}, the key takes a {" or ".join([entry["base"], *entry["also"]])}'
    if re.search(r'(Rx|Patterns?)$', key):
        for p in value.values() if isinstance(value, dict) else value if isinstance(value, list) else [value]:
            if isinstance(p, str):
                try:
                    re.compile(p)
                except re.error as x:
                    return f'{key}: {p!r} is not a regex: {x}'
    return ''


def check_value(key, value, decision='', via='cli', layer='machine'):
    """'' when the write is allowed, else why not (unknown, class c, org lock, secret, invalid, class b off without a word)."""
    cat = catalog()
    c, me = cat.get(key), map_entry(key, cat)
    if me:   # one entry of a map: the map's checks, then the entry's own type (its default's, else a sibling's)
        bad = check_value(me[0], None, decision, via, layer)
        if not bad and layer not in UNLOCKED_LEVELS and (lock := (org_config().get('_locks') or {}).get(key)) is not None:
            bad = f'{key}: locked by the org ({lock}; org/kit.org.json _locks)'
        bad = bad or (value is not None and (_fixed_problem(key, cat[me[0]], layer, decision, via) or team_problem(key, value, layer, decision)))
        if bad or value is None or is_secret(key):   # a map child names its own secret, a step map's too
            return bad or (f'{key}: a secret: never written here' if is_secret(key) else '')
        m, path = cat[me[0]]['default'] or cfg_at(resolve_config(config_layers(KIT_DIR)), me[0]) or {}, me[1].split('.')
        up = _at(m, path[:-1])   # a nested entry: its own map
        like = _at(m, path) if _at(m, path) is not None else next(iter(up.values()), None) if isinstance(up, dict) and up else None
        like = 0 if like is None and cat[me[0]].get('spec') else like   # a map over a param (deploy.minIntervalHours.<env>): a number
        if like is not None and _base(value) != _base(like) and not ('also' in cat[me[0]] and _at(m, path) is None):   # a map of fields (masking, localEnv.defaults): a sibling sets no type
            return f'{key}: {json.dumps(value)[:60]} is a {_base(value)}, its entries take a {_base(like)}'
        num = _base(value) == 'number'
        return f'{key}: {value} is not a number >= 0' if num and (value != value or (isinstance(like, (int, float)) and like >= 0 and value < 0)) else ''
    if not c:
        return f'{key}: not a setting (kitbag.py settings list; {STEPS_JSON}, {PARAMS_JSON}, {EXAMPLE_JSON})'
    e = c['entry']
    if c['class'] == 'c':
        return f'{key}: class c (fixed): {c["doc"]}'
    if is_secret(key, c):
        return f'{key}: a secret: never written here'
    if layer in SHARED_LEVELS and any(key == p or key.startswith(p + '.') for p in ORG_PERSONAL):
        return f'{key}: person-keyed: never from the {layer} level (user or machine)'
    if layer not in UNLOCKED_LEVELS and (lock := (org_config().get('_locks') or {}).get(key)) is not None:
        return f'{key}: locked by the org ({lock}; org/kit.org.json _locks)'
    if value is None:
        return ''
    if (bad := _fixed_problem(key, c, layer, decision, via) or team_problem(key, value, layer, decision)):
        return bad
    num = isinstance(value, (int, float)) and not isinstance(value, bool)
    if bad := value_problem(key, value, c['max'], c):
        return bad
    if c['origin'] == 'step':
        if step_resolve(key, {key: e}, {}, {'run': {'steps': {key: value}, 'stepsDecision': 'x'}})['refused']:
            return f'{key}: {json.dumps(value)} is not ' + (f'one of {"|".join(map(str, e["modes"]))}' if e.get('modes') else f'a {e.get("type")} in {e.get("min", "-")}..{e.get("max", "-")}')
        if c['class'] == 'b' and value == 'off' and not decision and via != 'ui':
            return f'{key}: class b off needs --decision <id> (an owner word: bossy.py decide ask); off means: {(e.get("off") or {}).get("say", "")}'
        return ''
    if c['base'] == 'number':
        if value == c['default'] == 'auto':
            return ''
        if not num or value != value:
            return f'{key}: {json.dumps(value)} is not a number'
        if re.search(r'(?i)port$', key) and not (isinstance(value, int) and 1 <= value <= 65535):
            return f'{key}: a port is a whole number 1..65535'
        if (c['min'] is not None and value < c['min']) or (c['max'] is not None and value > c['max']) or (c['min'] is None and c['default'] is not None and c['default'] >= 0 and value < 0):
            return f'{key}: {value} is outside {c["min"] if c["min"] is not None else 0}..{c["max"] if c["max"] is not None else "-"}'
        return ''
    if c['base'] != 'any' and _base(value) not in (c['base'], *c.get('also', ()), _base(cfg_at(resolve_config(config_layers(KIT_DIR)), key))):   # or the shape in use (holdMerge: true)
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


REMOVE = object()   # write_keys: drop this key


def write_key(path, dotted, value, remove=False, backup=True):
    """Set (or remove) one dotted key in a JSON file, other keys and their order untouched; -> the old value."""
    return write_keys(path, {dotted: REMOVE if remove else value}, backup)[dotted]


def write_keys(path, changes, backup=True):
    """Set (value) or remove (REMOVE) dotted keys in one locked write: one .bak, one atomic replace (a work mode); -> {key: old value}."""
    with locked(path):
        text = '{}\n'
        if osp.isfile(path):
            with open(path, encoding='utf-8-sig') as fh:   # a BOM (an old Windows editor) reads like load_json
                text = fh.read()
        data, olds, touched = json.loads(text or '{}'), {}, False
        for dotted, value in changes.items():
            parts, cur, remove = dotted.split('.'), data, value is REMOVE
            for p in parts[:-1]:
                if not isinstance(cur.get(p), dict):
                    if remove:
                        cur = None
                        break
                    cur[p] = {}
                cur = cur[p]
            olds[dotted] = cur.get(parts[-1]) if cur is not None else None
            if cur is None:   # a removal under a missing parent: nothing to write
                continue
            touched = True
            if remove:
                cur.pop(parts[-1], None)
                for i in range(len(parts) - 1, 0, -1):   # no empty parent left behind: it would read as "set"
                    if _at(data, parts[:i]) == {}:
                        _at(data, parts[:i - 1]).pop(parts[i - 1]) if i > 1 else data.pop(parts[0])
            else:
                cur[parts[-1]] = value
        if not touched:
            return olds
        if osp.isfile(path) and backup:
            with open(bak_name(path), 'w', encoding='utf-8', newline='') as fh:
                fh.write(text)
        nl = '\r\n' if '\r\n' in text else '\n'
        write_atomic(path, json.dumps(data, indent=_indent(text), ensure_ascii=False).replace('\n', nl) + nl)
        return olds


def _repo_id(u):
    """host/owner/repo of a remote URL (https, ssh or scp form) for comparing remotes."""
    u = re.sub(r'^\w+://', '', u.strip()).split('@')[-1].replace(':', '/', 1)
    return re.sub(r'(\.git)?/*$', '', u).lower()


def org_ready():
    """'' when the org layer can be written (a git clone with an origin on gitHost, not a kit remote), else why not."""
    d = org_dir(KIT_DIR)
    if not osp.isdir(osp.join(d, '.git')):
        return f'org layer: {d} is no git clone (bossy.py setup clones org.repo; SETUP.md "Org layer")'
    rc, url, _ = git(d, 'remote', 'get-url', 'origin', timeout=20)   # param-ok: hang bound
    if rc or not url.strip():
        return 'org layer: the org repo has no origin remote'
    rc, kv, _ = git(main_clone(KIT_DIR), 'remote', '-v', timeout=20)   # param-ok: hang bound
    if _repo_id(url) in {_repo_id(ln.split()[1]) for ln in kv.splitlines() if len(ln.split()) > 1}:
        return 'org layer: its origin is a kit remote (the kit is public): never pushed there'
    host = str(resolve_config(config_layers(KIT_DIR)).get('gitHost') or '')
    if host and not re.search(r'[@/.]' + re.escape(host.split('://')[-1].strip('/')) + r'[:/]', url.strip()):
        return 'org layer: the org repo\'s origin is not on gitHost (org settings go only to the org\'s own git host)'
    return ''


def org_push(key):
    """Commit and push the org layer's kit.org.json for key: '' | why the commit failed (the file put back) | why the push failed."""
    d = org_dir(KIT_DIR)
    ce = (resolve_config(config_layers(KIT_DIR)).get('commit') or {}).get('env') or {}
    env = {**os.environ, **{str(k): str(v) for k, v in (ce.items() if isinstance(ce, dict) else ())}}   # commit.env: the repo's hooks see it; this process keeps its own
    try:   # commit.precommitStrict: on only while its tools run (crafty/lib/process_gates.py precommit_strict writes this)
        st = load_json(osp.join(kit_path('cache'), 'precommit-strict.json'))[0] or {}
        if st.get('on') and st.get('var'):
            env[str(st['var'])] = '1'
    except (OSError, ValueError, AttributeError):
        pass
    for step in (('add', 'kit.org.json'), ('commit', '-m', f'chore(settings): {key} from the owner\'s settings edit', '--', 'kit.org.json')):
        r = run_exe('git', ['-C', d, *step], timeout=60, env=env)   # param-ok: hang bound
        if r.code:   # never a live, uncommitted org value
            git(d, 'reset', '-q', '--', 'kit.org.json', timeout=20)   # param-ok: hang bound
            git(d, 'checkout', '--', 'kit.org.json', timeout=20)   # param-ok: hang bound
            return f'org commit failed: {r.err.strip()[:200]}'
    from _kit import stops
    r = stops.push(d, 'origin', 'HEAD', timeout=90, env=env, run='owner-settings')   # param-ok: hang bound; the owner's own edit, no task's
    return '' if r.code == 0 else f'committed in the org repo, push failed ({r.err.strip()[:160]}): git -C {d} push origin HEAD'


def default_layer(key):
    """Where a save goes without --level: the layer already holding the key (machine, user), else machine for a machine key, else user."""
    for n in ('machine', 'user'):
        if cfg_at(raw_layer(n), key) is not None:
            return n
    cat = catalog()
    c = cat.get(key) or cat.get((map_entry(key, cat) or ('',))[0])   # a map entry: its map's audience
    return 'machine' if c and facets_of(c, facet_rules())[0] == 'machine' else 'user'


def org_pull():
    """'' when the org repo fast-forwards to its origin, else why not (an org-layer write goes on a synced file)."""
    if git(org_dir(KIT_DIR), 'pull', '-q', '--ff-only', timeout=90)[0]:   # param-ok: hang bound
        return 'org layer: git pull --ff-only failed in the org repo (behind or diverged): sync it first'
    return ''


def who_of(via):
    """The params-changes who of a write: owner-ui (the page), a kit writer by name, else the agent (KIT_AGENT) or cli."""
    return 'owner-ui' if via == 'ui' else via if via in KIT_WRITERS else (os.environ.get('KIT_AGENT') or 'cli')


def _unread(key, value, kind, repo, layer):
    """'' or why a byKind / byRepo value of a gate would change nothing. steps.dev.local: the workflow reads it per kind and repo, both ways.
    The other gates: no check reads a kind, a repo's own counts only where stricter than the team's (an org write: the org's, not the saver's)."""
    if not (kind or repo) or not re.fullmatch(r'steps\.dev\.(merge|proof|precheck\..+)', key):
        return ''
    if kind:
        return f'{key}: no check reads it per kind, the value changes nothing: set it without --kind'
    shared = {'cfg': raw_layer('org') or {}} if layer in ('org', 'project') else {}
    modes, team = (catalog().get(key) or {}).get('modes') or [], str(kit_steps.step(key, kit=KIT_DIR, **shared))
    if value in modes and team in modes and modes.index(value) > modes.index(team):   # modes: strictest first
        return f"{key}: a repository's own {value} never lifts the team's {team}: nothing would change"
    return ''


def set_setting(key, value, kind=None, repo=None, layer=None, decision='', why='', via='cli', reset=False):
    """The one writer: validate, write the level's file at the key (or steps.byKind / byRepo), log. -> (0, msg, old) | (1|2, why, None)."""
    layer = layer or default_layer(key)
    if layer not in WRITE_LEVELS:
        return 2, f'--level {layer}: {" | ".join(WRITE_LEVELS)}', None
    if layer == 'project' and (not repo or kind):
        return 2, '--level project: needs --repo <repo> and no --kind (the org file\'s steps.byRepo.<repo>)', None
    if layer == 'kit' and (kind or repo or (catalog().get(key) or {}).get('origin') in ('step', 'param')):
        return 2, f'--level kit: {key} takes no byKind / byRepo and a step or param default lives in {STEPS_JSON} / {PARAMS_JSON}: edit the registry', None
    if layer == 'kit' and osp.normcase(osp.abspath(main_clone(KIT_DIR))) == osp.normcase(osp.abspath(KIT_DIR)):
        return 1, '--level kit: the live clone is read-only: set it in a kit worktree (kitlib/crafty/kit.example.json), then land it', None
    bad = check_value(key, None if reset else value, decision, via, layer) or ('' if reset else _unread(key, value, kind, repo, layer))
    bad = bad or (org_ready() if layer in ('org', 'project') else '')
    bad = bad or (org_pull() if layer in ('org', 'project') else '')
    if bad:
        return 1, bad, None
    path = layer_file(layer)
    at = f'steps.byKind.{kind}.{key}' if kind else f'steps.byRepo.{repo}.{key}' if repo else key
    if kind or repo:   # a dotted key inside byKind / byRepo: one map entry, not a path
        data = (load_json(path)[0] or {}) if osp.isfile(path) else {}
        m = (((data.get('steps') or {}).get('byKind' if kind else 'byRepo') or {}).get(kind or repo) or {})
        old = m.get(key)
        m = {k: v for k, v in m.items() if k != key} if reset else {**m, key: value}
        write_key(path, f'steps.{"byKind" if kind else "byRepo"}.{kind or repo}', m, backup=layer not in SHARED_LEVELS)
    elif (me := map_entry(key)) and isinstance(dm := catalog()[me[0]]['default'], dict) and dm:
        # readers take the whole map from the layers (no kit default merged): a layer never holds a partial map
        others = [c for n, c in config_layers(KIT_DIR) if n != layer and cfg_at(c, me[0]) is not None]
        mine = cfg_at(raw_layer(layer), me[0])
        full = json.loads(json.dumps(mine if isinstance(mine, dict) else {} if others else dm))
        path_e = me[1].split('.')
        node = _at(full, path_e[:-1])
        if not isinstance(node, dict):
            return 1, f'{key}: {".".join(path_e[:-1])} is not a map in {me[0]}', None
        old, de = node.get(path_e[-1]), _at(dm, path_e)
        if reset and (de is None or others):
            node.pop(path_e[-1], None)
        else:
            node[path_e[-1]] = de if reset else value
        write_key(path, me[0], full, remove=(full == dm and not others) or full == {}, backup=layer not in SHARED_LEVELS)
    else:
        old = write_key(path, key, value, remove=reset, backup=layer not in SHARED_LEVELS)
    note = org_push(key) if layer in ('org', 'project') else ''
    if note.startswith('org commit failed'):   # the file is put back: no change to log
        return 1, note, None
    kitlog('params-changes', 'change', {'key': key, 'ctx': (f'kind {kind}' if kind else f'repo {repo}' if repo else layer), 'from': old, 'to': None if reset else value,
                                        'why': '; '.join(x for x in (why, f'decision {decision}' if decision else '') if x), 'who': who_of(via), 'via': via})
    order = ('kit', 'org', 'user', 'machine')   # last wins; project always has a repo: no shadow
    over = [n for n in order if n not in (layer, 'kit')] if reset else order[order.index(layer) + 1:] if layer in order else []   # a reset: a lower level counts too
    shadow = '' if kind or repo else next((n for n in reversed(over) if cfg_at(raw_layer(n), key) is not None), '')
    msg = f'{key}{f" ({at})" if at != key else ""}: {json.dumps(old)} -> {"default" if reset else json.dumps(value)} in {osp.basename(path)}'
    return 0, msg + (f'; {shadow} ({osp.basename(layer_file(shadow))}) still sets it and wins' if shadow and not (kind or repo) else '') + (f'; {note}' if note else ''), old


def unset_setting(key, layer=None, why='', via='cli'):
    """Drop a key that is no live setting (a renamed old name, a dead or unknown key) from one layer; a live one: reset (validated)."""
    cat = catalog()
    if key in cat or (key not in plugin('settings_check').renamed_keys() and plugin('settings_check').unknown_key(key) is None):   # a section, a map entry or a key code reads stays; a renamed or unnamed one is dead
        return 1, f'{key}: a live setting or section: kitbag.py settings reset {key} (validated)', None
    held = [n for n in ('org', 'user', 'machine') if cfg_at(raw_layer(n), key) is not None]
    layer = layer or (held[0] if len(held) == 1 else '')
    if not layer:
        return (2, f'{key}: set in {", ".join(held)}: name one with --level', None) if held else (0, f'{key}: set in no layer', None)
    if layer not in ('org', 'user', 'machine'):
        return 2, f'--level {layer}: unset takes user | machine | org', None
    if layer not in held:
        return 0, f'{key}: not set in {layer}', None
    bad = (org_ready() or org_pull()) if layer == 'org' else ''
    if bad:
        return 1, bad, None
    old = write_key(layer_file(layer), key, None, remove=True, backup=layer not in SHARED_LEVELS)
    note = org_push(key) if layer == 'org' else ''
    if note.startswith('org commit failed'):   # the file is put back: no change to log
        return 1, f'{key}: {note}', None
    kitlog('params-changes', 'change', {'key': key, 'ctx': layer, 'from': old, 'to': None, 'why': why or 'unset: no live setting', 'who': os.environ.get('KIT_AGENT') or via, 'via': via})
    return 0, f'{key}: removed from {osp.basename(layer_file(layer))}' + (f'; {note}' if note else ''), old


def _at(o, path):
    """The value at a path of names (a name may hold a dot), else None."""
    for x in path:
        o = o.get(x) if isinstance(o, dict) else None
    return o


# ---- explain
def deploy_trigger_clash(key):
    """deploy.trigger beside deploy.triggers keys: the winner per target (owner 2026-12-08: the more specific key wins; config.deploy_trigger)."""
    if key not in ('deploy.trigger', 'deploy.triggers'):
        return []
    t, ts = settings_explain('deploy.trigger', KIT_DIR), settings_explain('deploy.triggers', KIT_DIR)
    if not isinstance(ts['value'], dict) or not ts['value']:
        return []
    from _kit import config
    each, repos = {}, [r for r in config.value('repos', [], KIT_DIR) or [] if isinstance(r, dict)]
    for tg in dict.fromkeys(d.get('target') for r in repos for d in (r.get('deploys') or []) if isinstance(d, dict) and d.get('target')):
        each.setdefault(config.deploy_trigger(tg, KIT_DIR), []).append(tg)
    glob = str(t['value'] or 'owner').lower()
    return [f"  winner per target (deploy plan, supervise, decide check): {k} {', '.join(v)}"
            f" ({'deploy.trigger, ' + t['winner'] if k == glob else 'deploy.triggers, ' + ts['winner'] + ': the target key beats deploy.trigger'})"
            for k, v in sorted(each.items())]


def explain_text(key, kind=None, repos=(), full=False):
    """Render human-readable explanation block for a config or parameter key; a value over 300 chars is cut (full=True: whole)."""
    if is_secret(key, catalog().get(key)):
        return f'{key}: a secret: never shown here'
    if key not in steps_registry():
        r = settings_explain(key, KIT_DIR)
        cut = lambda v: s if len(s := json.dumps(v)) <= 300 or full else f'{s[:300]}... (+{len(s) - 300} chars, more: --full)'   # repos printed 18k chars (12-21)
        return '\n'.join([f"{key}: {cut(r['value'])} from {r['winner']}" + (f" (org lock: {r['locked']})" if r['locked'] else '')] +
                         [f"  {x['layer']}: {'-' if x['value'] is None else cut(x['value'])}" for x in r['layers']] +
                         ([f"  example (kit.example.json, not a default): {cut(r['example'])}"] if r.get('example') is not None else []) +
                         deploy_trigger_clash(key))
    r = resolve(key, kind, repos)
    return '\n'.join([f'{key} (class {r["class"]}): {json.dumps(r["value"])} from {r["source"]}', f'  default: {json.dumps(steps_registry()[key].get("default"))}'] +
                     [f'  {n}: {json.dumps(v)}' for n, v in r['trace']] + ([f'  off means: {r["replacement"]}'] if r['replacement'] else []))


# ---- command
def cmd_settings(argv):
    """CLI handler for `kitbag.py settings <verb>` (the verbs in this module's docstring)."""
    verb, rest = (argv[0], argv[1:]) if argv else ('', [])
    opt = lambda n, d=None: rest[rest.index(n) + 1] if n in rest and rest.index(n) + 1 < len(rest) else d
    many = lambda n: [rest[i + 1] for i, x in enumerate(rest) if x == n and i + 1 < len(rest)]
    repos = many('--repo')
    pos = [x for i, x in enumerate(rest) if not x.startswith('--') and (i == 0 or not rest[i - 1].startswith('--') or rest[i - 1] in ('--changed', '--json', '--full'))]
    if verb == 'list':
        want = {'q': many('--q')}
        for w in many('--where'):
            f, _, v = w.partition('=')
            if f not in FACETS:
                print(f'--where {w}: a facet of {", ".join(FACETS)}', file=sys.stderr)
                return 2
            want[f] = want.get(f, []) + v.split(',')
        rs = [r for r in rows(opt('--group'), '--changed' in rest, opt('--kind'), repos) if match(r, want)]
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
    if verb == 'keys':   # KEYS_MD: --write regenerates it; else exit 1 when stale
        if '--write' in rest:
            write_atomic(osp.join(KIT_DIR, KEYS_MD), render_keys())
        why = keys_stale()
        print(why or f'{KEYS_MD}: up to date ({len(catalog())} keys)')
        return 1 if why else 0
    if verb == 'check':
        found, und = plugin('settings_check').settings_check()
        if '--json' in rest:
            print(json.dumps({'problems': [{'code': c, 'where': w, 'problem': m} for c, w, m in found], 'undeclared': und, 'baseline': facet_rules().get('undeclared')}, indent=1))
        else:
            for c, w, m in found:
                print(f'{c} {w}: {m}')
            print(f'settings check: {len(found)} problem(s); {len(und)} key(s) read outside the catalog (baseline {facet_rules().get("undeclared")}): ' + ', '.join(f'{k} ({w})' for k, w in sorted(und.items())))
        return 1 if found else 0
    if verb == 'lifecycle':
        lc = plugin('settings_lifecycle').lifecycle()
        if '--json' in rest:
            print(json.dumps(lc, indent=1))
            return 0
        print(f'settings lifecycle (window {lc["window"]}): {len(lc["delete"])} delete, {len(lc["merge"])} merge, {len(lc["inline"])} inline')
        print('\n'.join([f'delete {k}: no code reads it -> drop its registry, sample and desc rows; a layer value: a _renamed tombstone' for k in lc['delete']]
                        + [f'merge {a} + {b}: same type, unit and default -> one key (or a per-use map), _renamed for the other' for a, b in lc['merge']]
                        + [f'inline {k}: never set or changed over the window -> a constant at its reader' for k in lc['inline'][:30]]
                        + ([f'... {len(lc["inline"]) - 30} more inline (--json)'] if len(lc['inline']) > 30 else [])))
        return 0
    if verb == 'stale':   # learny prep: --json; by hand: one count line per cause
        lf = plugin('settings_lifecycle')
        st = lf.stale()
        if st is None:
            print(f"settings stale: no param state at {live_path('param-state')}: cannot judge", file=sys.stderr)
            return 1
        print(json.dumps({'causes': st, 'labels': lf.STALE_CAUSES}) if '--json' in rest else '\n'.join(f'{lf.STALE_CAUSES[c][0]}: {len(k)}' for c, k in st.items()))
        return 0
    if verb == 'audit':   # learny prep: --json --days <learny.settingsAuditDays>; by hand: the counts and one line per finding
        lf = plugin('settings_lifecycle')
        au = lf.audit(_num(opt('--days')) or 0, '--dry-run' in rest, _when(opt('--at')) if opt('--at') else None)   # learny prep's t0: first-seen <= judgedAt
        print(json.dumps(au) if '--json' in rest else au.get('skip') or '\n'.join(
            [' · '.join(f'{c} {n}' for c, n in au['counts'].items())] + [f"{r['kind']} {r['key']} {r['where']}".rstrip() + f": {lf.AUDIT_KINDS[r['kind']]}" for r in au['found']]))
        return 0
    if verb == 'explain' and pos:
        near = plugin('settings_check').unknown_key(pos[0]) if all(cfg_at(v, pos[0]) is None for _, v in config_layers(KIT_DIR)) else None
        if near is not None:
            print(f'{pos[0]}: not a setting, nearest: {near or "none"}', file=sys.stderr)
            return 2
        if '--json' in rest and pos[0] not in steps_registry():
            print(json.dumps(settings_explain(pos[0], KIT_DIR), indent=1))
            return 0
        print(explain_text(pos[0], opt('--kind'), repos, '--full' in rest))
        return 0
    if verb in ('set', 'reset') and pos and (verb == 'reset' or len(pos) > 1):
        rc, msg, _ = set_setting(pos[0], None if verb == 'reset' else loads_or_text(pos[1]), opt('--kind'), repos[0] if repos else None, opt('--level'),
                                 opt('--decision', ''), opt('--why', ''), 'cli', verb == 'reset')   # ui = the panel's own click only
        print(msg, file=sys.stderr if rc else sys.stdout)
        return rc
    if verb == 'unset' and pos:
        rc, msg, _ = unset_setting(pos[0], opt('--level'), opt('--why', ''))
        print(msg, file=sys.stderr if rc else sys.stdout)
        return rc
    if verb == 'mode':   # work modes: kitbag_modes.py
        return plugin('modes').cmd_mode(rest)
    if verb == 'dash':
        print(json.dumps(plugin('settings_edits').dash_payload(), ensure_ascii=False, default=str))
        return 0
    if verb == 'open':
        url = plugin('serve').server_url()
        print(f'settings: edit in the dashboard\'s Settings section at {url} (click a value, Save: applied at once)' if url else
              'settings: the dashboard server is down: the kit starts it on its next tick (health, the OS timer); or kitbag.py settings set <key> <value>')
        return 0
    print(__doc__.split('\n\n')[1], file=sys.stderr)
    return 2


COMMANDS = {'settings': cmd_settings}
ARGS = {'settings': ({'--changed', '--json', '--dry-run', '--full', '--write'},{'--group', '--kind', '--repo', '--level', '--decision', '--why', '--where', '--q', '--days', '--at'}, False)}


# ---- moved: the parts moved to their own plugins, read through plugin('<name>') or this module's re-export
_MOVED = {
    'settings_check': ('COND', 'ENVY_OPT', 'FALLBACK_READ', 'FEATURES_MD', 'FEATURE_LITERAL', 'FEATURE_WORD', 'KEY_READS', 'LAYER_OPEN', 'LAYER_READERS', 'LEGACY_NAME',
                       'MODE_DESC', 'NEEDS', 'NOREAD_SKIP', 'UNIT_ODD', '_build_reader_index', '_code_files', '_code_text', '_dist', '_js_blank', 'code_reads',
                       'default_drift', 'dup_helpers', 'feature_meta', 'feature_problems', 'feature_rows', 'feature_value', 'group_problems', 'is_feature', 'is_known',
                       'key_readers', 'known_keys', 'legacy_names', 'md_table', 'nearest_key', 'needs_problems', 'reader_code', 'renamed_keys', 'settings_check',
                       'setup_groups', 'unit_spellings', 'unknown_key'),
    'settings_edits': ('_edit_bad', '_edit_secret', '_edits_state', '_hmac', '_save_edits_state', '_spent', 'apply_doc_edits', 'apply_post', 'check_edit_file',
                       'check_edits_doc', 'dash_payload', 'edit_token', 'map_rows'),
    'settings_lifecycle': ('AUDIT_DOCS', 'AUDIT_KINDS', 'STALE_CAUSES', 'UNIT_WORDS', '_words', 'audit', 'audit_pick', 'lifecycle', 'lifecycle_pick', 'param_history',
                           'stale', 'stale_pick'),
}


def __getattr__(name):
    """old plugin('settings').<name> callers of the moved names keep working (kitbag_serve apply_post, tests)."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(plugin(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
