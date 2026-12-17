"""kitbag_scaffold.py (plugin): add, rename or remove a kit part with its registry entry, Router / Events row and a test stub;
bundle a workflow from its source modules; rewrite script references per the Python port map.

  python -X utf8 kitlib/bossy/kitbag.py new agent|skill|workflow|rule|event|config-key <name> [--crew <agent>] [--skill <skill>]
  python -X utf8 kitlib/bossy/kitbag.py new adapter <kind> <name> · new adr <title>
  python -X utf8 kitlib/bossy/kitbag.py rename agent|skill|workflow|rule|event|config-key <old> <new> · remove <kind> <name>
  python -X utf8 kitlib/bossy/kitbag.py bundle [--check]   # workflows/<name>.js from workflows/<name>/*.js; every workflow's shared section from workflows/_shared/prelude.js; an alias from its target
  python -X utf8 kitlib/bossy/kitbag.py refs --dry-run [--ref <rev,...>]|--apply [--root <repo>] [--path <f,...>] [--map <json>] [--json]   # kitlib/bossy/py-port-map.json; lint REF-LEGACY

kitbag.py loads it and shares its own names (read, manifest, section, port).
Exit codes: 0 ok · 1 references left after rename / remove, refs unmapped or a target missing · 2 usage error.
Sections: L26-77 helpers · L79-248 new · L250-269 shared · L271-390 rename · L392-449 remove · L452-543 bundle · L545-734 refs ·
  L736-866 port lint (audit S6)
"""
import contextlib, datetime, difflib, fnmatch, io, json, os, re, shutil, sys
import os.path as osp

from _kit import proc
from typing import TYPE_CHECKING
if TYPE_CHECKING:   # kitbag.py injects these at load (load_plugins); named here for pyright only
    from kitbag import (BUNDLE_SRC, CONF_DOC, KIT_DIR, PARITY_JSON, PATHS_JSON, PLUGINS, TEXT_EXT, _sub_file, cfg_at, defaultdict, load_json,
                        local_config, manifest, old_name_rx, parse_opts, read, role_tools, sec_check, section, set_tools_line, tracked)

TODO = 'TODO(new)'

# ---- helpers: manifest edits, stubs
def _edit_manifest(kit, change):
    p = osp.join(kit, PATHS_JSON)
    raw = read(p)
    old = json.loads(raw).get('_manifest') or {}
    new = json.loads(json.dumps(old))
    change(new)
    at = raw.index('"_manifest": {')
    for key in [x for x in new if new[x] != old.get(x)]:   # changed keys only, one line each: the hand layout stays
        m = re.compile(r'\n(\s*)"' + re.escape(key) + r'": ').search(raw, at)
        if m:
            end = json.JSONDecoder().raw_decode(raw, m.end())[1]
            raw = raw[:m.end()] + json.dumps(new[key], ensure_ascii=False) + raw[end:]
        else:
            m = re.compile(r'\n(\s*)"renamed": ').search(raw, at)
            raw = raw[:m.start()] + f'\n{m.group(1)}"{key}": {json.dumps(new[key], ensure_ascii=False)},' + raw[m.start():]
    with open(p, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(raw)

def _write_new(kit, rel, text):
    p = osp.join(kit, rel)
    if osp.exists(p):
        sys.exit(f'kitbag new: {rel} already exists')
    os.makedirs(osp.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)
    print(f'wrote {rel}')

def _router_stub(kit, target, cond):
    """A Router row stub before the last row (ROUTER.md "More rows", checked before the catch-all 'direct' row); returns its id."""
    rid = {}

    def fn(t):
        sec = section(t, 'Router') or ''
        rows = [l for l in sec.split('\n') if re.match(r'^\|\s*R\d+\s*\|', l)]
        n = max(int(re.match(r'^\|\s*R(\d+)', l).group(1)) for l in rows) + 1
        rid['id'] = f'R{n}'
        new = f'| R{n} | {cond} | {target} | — |'
        return t.replace(rows[-1], new + '\n' + rows[-1], 1)
    _sub_file(kit, 'ROUTER.md', fn)
    _edit_manifest(kit, lambda m: m.setdefault('router', []).insert(len(m.get('router', [])) - 1, rid['id']))
    return rid['id']

TEST_MARK = '# ---- scaffolded parts (kitbag.py new appends a test stub per part here; replace each with a real check)'

def _test_stub(kit, what):
    def fn(t):
        line = f"  Expect '{what}: {TODO} a real check' ($false)   # {TODO}\n"
        if TEST_MARK in t:
            return t.replace(TEST_MARK + '\n', TEST_MARK + '\n' + line, 1)
        return t.rstrip('\n') + '\n' + TEST_MARK + '\n' + line
    _sub_file(kit, 'kitlib/tests/kit_tests.py', fn)

# ---- new: a part from its template
def cmd_new(a):
    """kitbag.py new agent|skill|workflow|rule|event|config-key <name> [--crew <agent>] [--skill <skill>] | new adapter <kind> <name> | new adr <title>"""
    kit = KIT_DIR
    if len(a) < 2:
        print(cmd_new.__doc__, file=sys.stderr)
        return 2
    kind, name = a[0], a[1]
    if kind == 'adr':   # a decision record: one kit note (kind decision, read through `note find`), the title is free text
        title, day = ' '.join(a[1:]).strip(), f'{datetime.date.today():%Y-%m-%d}'
        nid = re.sub(r'[^a-z0-9]+', '-', f'{day} {title}'.lower()).strip('-')[:49].strip('-')
        os.makedirs(osp.join(kit, 'notes'), exist_ok=True)
        with open(osp.join(kit, 'notes', f'{nid}.md'), 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(f'---\nid: {nid}\nkind: decision\nload: find\nsource: owner\nprotect: true\ncreated: {day}\nupdated: {day}\nhits: 1\n---\n'
                     f'{day} {title}: context {TODO} · decision {TODO} · consequences {TODO}\n')
        print(f'notes/{nid}.md: {title}: fill every {TODO}')
        return 0
    opt = lambda n, d='': a[a.index(n) + 1] if n in a and a.index(n) + 1 < len(a) else d
    if not re.match(r'^[a-z][a-z0-9-]*(\.[a-zA-Z0-9]+)*$', name):
        sys.exit(f'kitbag new: "{name}" is not a kebab-case name')
    if kind == 'agent':
        skill = opt('--skill', 'crafty')
        _write_new(kit, f'agents/{name}.md', f'''---
name: {name}
description: "{TODO}: what it does. Spawned by {TODO}: which workflow or the coordinator. Precondition: {TODO}. Loads {skill} first. Not for: {TODO}."
model: sonnet
---

`<kit>` = the workspace's `.claude` folder (the directory the session started in holds it).

**Character:** traits: {TODO} · bias: {TODO} · catchphrase: "{TODO}" · never: {TODO}.

**Kind** (the prompt names it): {TODO}.

**Load first:** `<kit>/skills/{skill}/SKILL.md` and follow its steps (step 0 prints your lessons).

Non-negotiables:
- Board first (`bossy.py board join -Type {name} ...`; it lists every live agent on this machine); a file, task, env or seat someone
  else holds -> `board msg` the holder; a disagreement -> /buildy `disputes`, a debate (`bossy.py debate start`) or `board msg`; `leave` at the end.
- {TODO}: the limits of this job.
- A prompt that starts with `STEP:` is one mechanical workflow step: do exactly that; skip Load first, the board and the report shape.

Finish with the report your task asks for (crafty templates.md "Final reports").

**Self-improvement:**
`python -X utf8 <kit>/kitlib/bossy/bossy.py learn -Skill {name} -Kind <kind> -Text "<what happened + what fixed it>" [-Ref <id>]`
''')
        ch = {'traits': TODO, 'bias': TODO, 'catchphrase': TODO, 'never': TODO}
        _edit_manifest(kit, lambda m: m.setdefault('agents', {}).__setitem__(name, {'job': TODO, 'kinds': [], 'roles': [], 'skill': skill, 'tools': 'crew', 'usedIn': [], 'cant': TODO, 'character': ch}))
        ap = osp.join(kit, 'agents', f'{name}.md')   # the crew allowlist (owner 2026-11-24): a new role starts with toolSets.crew
        with open(ap, encoding='utf-8', newline='') as fh:
            at = fh.read()
        with open(ap, 'w', encoding='utf-8', newline='') as fh:
            fh.write(set_tools_line(at, role_tools(name, kit)))
        rid = _router_stub(kit, f'`{name}` agent', f'{TODO}: the conditions that route to {name}')
        _test_stub(kit, f'agent {name}')
    elif kind == 'skill':
        _write_new(kit, f'skills/{name}/SKILL.md', f'''---
name: {name}
description: "Load when: {TODO}. Not when: {TODO} -> <sibling skill>."
---

**Load when** (all must hold): {TODO}.
**Not when:** {TODO} -> `<sibling>`.
**Hands off to:** {TODO}.
**Files** (every file in this folder; read or run each only at its step):

| File | Read / run at |
|---|---|

## Steps
0. `kitbag.py note inject --role {name}`.
1. **{TODO}:** action -> result.

**Rules**
- {TODO}

**Learn:** `bossy.py learn -Skill {name} -Kind <kind> -Text "<what + fix>"`.
''')
        _edit_manifest(kit, lambda m: m.setdefault('skills', []).append(name) or m['skills'].sort())
        rid = _router_stub(kit, f'`{name}`', f'{TODO}: the conditions that load {name}')
        _test_stub(kit, f'skill {name}')
    elif kind == 'workflow':
        crew = opt('--crew', 'devy')
        cond = f'{TODO}: the conditions that launch /{name}'
        _write_new(kit, f'workflows/{name}.js', f'''export const meta = {{
  name: '{name}',
  description: '{TODO}: what the run does',
  whenToUse: '{cond}',
  phases: [
    {{ title: 'Run', detail: '{TODO}: what the phase does' }},
  ],
}}

/*
args = {{ kitDir: '<abs path of .claude>', mandate: ['<the owner words, verbatim>'] }}   // every arg with its default ({TODO})
Returns {{ ok, summary }}.
*/
const A = args || {{}}
const KIT = (A.kitDir || '.claude').replace(/[\\\\/]+$/, '')
const PATHS = '\\nKit commands run in Bash as written (python -X utf8 <script>.py <verb>).'
const OK_SCHEMA = {{ type: 'object', properties: {{ ok: {{ type: 'boolean' }}, summary: {{ type: 'string' }} }}, required: ['ok', 'summary'] }}
phase('Run')
const r = await agent(`{TODO}: the prompt (kit: ${{KIT}}).${{PATHS}}`, {{ label: 'run', phase: 'Run', schema: OK_SCHEMA, agentType: '{crew}' }})
return r || {{ ok: false, summary: 'the agent returned nothing' }}
''')
        rid = _router_stub(kit, f'`/{name}`', cond)
        _edit_manifest(kit, lambda m: m.setdefault('workflows', {}).__setitem__(name, {'covers': TODO, 'crew': [crew], 'router': rid}))
        _test_stub(kit, f'workflow {name}')
    elif kind == 'rule':
        _write_new(kit, f'rules/{name}.md', f'---\npaths: ["{TODO}: the files this rule is for"]\n---\n# {name}\n- {TODO}: one short hard rule per line\n')
        _test_stub(kit, f'rule {name}')
    elif kind == 'event':
        ids = {}

        def fn(t):
            rows = re.findall(r'^\|\s*E(\d+)\s*\|.*$', section(t, 'Events') or '', re.M)
            n = max(int(x) for x in rows) + 1
            ids['id'] = f'E{n}'
            last = [l for l in t.split('\n') if re.match(r'^\|\s*E\d+\s*\|', l)][-1]
            return t.replace(last, last + f'\n| E{n} | {TODO}: {name} | {TODO}: the action |', 1)
        _sub_file(kit, 'skills/bossy/SKILL.md', fn)
        _edit_manifest(kit, lambda m: m.setdefault('events', []).append(ids['id']))
        _test_stub(kit, f'event {ids["id"]} {name}')
    elif kind == 'config-key':
        def addkey(d):
            cur = d
            parts = name.split('.')
            for x in parts[:-1]:
                cur = cur.setdefault(x, {})
                if not isinstance(cur, dict):
                    sys.exit(f'kitbag new: {x} in {name} is not an object')
            if parts[-1] in cur:
                sys.exit(f'kitbag new: {name} already exists (its default stays)')
            cur[parts[-1]] = f'{TODO}: the default'
        p = osp.join(kit, PATHS_JSON)
        d = json.loads(read(p))
        addkey(d)
        man, pth = d.pop('_manifest', None), d.pop('_paths', None)
        d['_manifest'], d['_paths'] = man, pth
        with open(p, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(json.dumps(d, indent=2, ensure_ascii=False) + '\n')

        def fn(t):
            sec = section(t, 'Configuration') or ''
            last = [l for l in sec.split('\n') if l.startswith('| `')][-1]
            return t.replace(last, last + f'\n| `{name}` | {TODO} | {TODO}: what it changes (today\'s behaviour is the default) |', 1)
        _sub_file(kit, CONF_DOC, fn)
        _test_stub(kit, f'config key {name}')
    elif kind == 'adapter':   # new adapter <kind> <name>: every verb stubbed, before adapter-end:<kind>
        ak, name, man = name, (a[2] if len(a) > 2 else ''), manifest(kit).get('adapters') or {}
        ad = man.get(ak)
        if not ad or not re.match(r'^[a-z][a-z0-9-]*$', name):
            sys.exit(f'kitbag new adapter <kind> <name>: kinds {sorted(x for x in man if x[0] != "_")}')
        end = f'# adapter-end:{ak}'   # every adapter file is Python
        body = '\n'.join(f"  '{v}': lambda a: _todo('{v}')," for v in ad['verbs'].split())
        blk = f"# adapter:{ak}/{name}: {TODO} what it talks to\n" + f"ADAPTERS.setdefault('{ak}', {{}})['{name}'] = {{" + f"\n{body}\n}}\n"
        _sub_file(kit, ad['file'], lambda t: t.replace(end, blk + end, 1) if end in t else t.rstrip('\n') + '\n' + blk)
        def add_name(t):   # parity.json is json.dumps(indent=2) shaped: a load / dump round trip keeps it
            reg = json.loads(t); fam = reg['adapters'][ak]
            fam['names'] = f"{fam.get('names', '')} {name}".strip()
            return json.dumps(reg, indent=2, ensure_ascii=False) + '\n'
        _sub_file(kit, PARITY_JSON, add_name)
        _test_stub(kit, f'adapter {ak}/{name} against a recorded API fixture')
    else:
        print(cmd_new.__doc__, file=sys.stderr)
        return 2
    _regen(kit)
    print(f'{kind} {name}: fill every {TODO}, then kitbag.py tools --write, lint (0 problems), kitlib/tests/kit_tests.py')
    return 0

# ---- shared: regenerate, find references
def _regen(kit):
    """After new / rename / remove: agents' Character / tools lines follow the registry at once."""
    with contextlib.redirect_stdout(io.StringIO()):
        PLUGINS.get('tools', lambda a: 0)(['--write'])   # kitbag_admin.py, when present

def _references(kit, word, skip=()):
    rx = old_name_rx(word)
    hits = []
    for f in tracked(kit):
        if f in skip or not (f.lower().endswith(TEXT_EXT) or '.' not in osp.basename(f)):
            continue
        t = read(osp.join(kit, f))
        if f == PATHS_JSON:
            t = re.sub(r'"renamed":\s*\{[^}]*\}', '', t)
        for m in rx.finditer(t):
            hits.append(f'{f}:{t.count(chr(10), 0, m.start()) + 1}')
    return hits

PART_PATH = {'agent': 'agents/{}.md', 'skill': 'skills/{}', 'workflow': 'workflows/{}.js', 'rule': 'rules/{}.md'}

# ---- rename: ids and names
def _rename_id(kit, kind, old, new):
    """rename event E<n> E<m> | config-key a.b.old a.b.new (same parent): the row / key, the registry and every reference."""
    if kind == 'event':
        if not (re.fullmatch(r'E\d+', old) and re.fullmatch(r'E\d+', new)):
            sys.exit('kitbag rename event: ids look like E5')
        man = manifest(kit) or {}
        if old not in man.get('events', []) or new in man.get('events', []):
            sys.exit(f'kitbag rename event: {old} must be registered and {new} free')
        _edit_manifest(kit, lambda m: m.__setitem__('events', [new if x == old else x for x in m.get('events', [])]))
    else:
        po, pn = old.split('.'), new.split('.')
        if po[:-1] != pn[:-1]:
            sys.exit('kitbag rename config-key: same parent only (a.b.old -> a.b.new)')

        def leaf(path):   # parse + rename in memory; both files parse before either is written
            d = json.loads(read(path))
            cur = d
            for x in po[:-1]:
                cur = cur.get(x) if isinstance(cur, dict) else None
            if not isinstance(cur, dict) or po[-1] not in cur or pn[-1] in cur:
                return None
            items = [(pn[-1] if x == po[-1] else x, v) for x, v in cur.items()]   # same place in the file
            cur.clear()
            cur.update(items)
            return d
        ex, loc = osp.join(kit, PATHS_JSON), osp.join(kit, PATHS_JSON.replace('example', 'local'))
        done = [(p, leaf(p)) for p in (ex, loc) if osp.exists(p)]
        if not done or done[0][1] is None:
            sys.exit(f'kitbag rename config-key: {old} must exist in {PATHS_JSON} and {new} must not')
        for p, d in done:
            if d is not None:
                with open(p, 'w', encoding='utf-8', newline='\n') as fh:
                    fh.write(json.dumps(d, indent=2, ensure_ascii=False) + '\n')
                if p == loc:
                    print(f'migrated {osp.basename(loc)}: {old} -> {new}')
        for ln in proc.git(kit, 'grep', '-n', '-w', po[-1], '--', '*.py', '*.js').out.splitlines()[:20]:
            if old not in ln:
                print(f'WARN nested read? {ln[:160]} (renamed only dotted {old}: check by hand)')
    rx = re.compile(r'(?<![\w.-])' + re.escape(old) + r'(?![\w-]|\.\w)')
    for f in tracked(kit):
        p = osp.join(kit, f)
        if f == PATHS_JSON or not f.lower().endswith(TEXT_EXT) or not osp.isfile(p):
            continue
        with open(p, encoding='utf-8', errors='replace', newline='') as fh:
            raw = fh.read()
        t2 = rx.sub(new, raw)
        if t2 != raw:
            with open(p, 'w', encoding='utf-8', newline='') as fh:
                fh.write(t2)
            print(f'updated {f}')
    _regen(kit)
    print(f'renamed {kind} {old} -> {new}')
    return 0

NAME_RX = re.compile(r'^[A-Za-z0-9][\w.-]*$')   # an empty or path-like name would match whole folders (remove skill '')

def bad_names(names):
    return [n for n in names if not NAME_RX.match(n)]

def cmd_rename(a):
    """kitbag.py rename agent|skill|workflow|rule|event|config-key <old> <new>: moves the part, rewrites every reference, updates
    the manifest (a part's old -> new joins _manifest.renamed; a config key also moves in kit.local.json), regenerates the agents' generated lines."""
    kit = KIT_DIR
    if bad_names(a[1:3]):
        sys.exit(f'kitbag rename: not a part name: {bad_names(a[1:3])}')
    if len(a) >= 3 and a[0] in ('event', 'config-key'):
        return _rename_id(kit, *a[:3])
    if len(a) < 3 or a[0] not in PART_PATH:
        print(cmd_rename.__doc__, file=sys.stderr)
        return 2
    kind, old, new = a[0], a[1], a[2]
    src, dst = PART_PATH[kind].format(old), PART_PATH[kind].format(new)
    if not osp.exists(osp.join(kit, src)) or osp.exists(osp.join(kit, dst)):
        sys.exit(f'kitbag rename: {src} must exist and {dst} must not')
    r = proc.git(kit, 'mv', src, dst)
    if r.code:   # a part not committed yet (just made by new): a plain move
        try:
            shutil.move(osp.join(kit, src), osp.join(kit, dst))
        except OSError as x:
            sys.exit(f'kitbag rename: {src} -> {dst} failed: {r.err.strip()} / {x}')
    rx = old_name_rx(old)
    for f in tracked(kit):
        if not (f.lower().endswith(TEXT_EXT) or '.' not in osp.basename(f)) or not osp.isfile(osp.join(kit, f)):
            continue
        if f == PATHS_JSON:
            continue   # manifest edited below (renamed map keeps the old name)
        p = osp.join(kit, f)
        with open(p, encoding='utf-8', errors='replace', newline='') as fh:
            raw = fh.read()
        t2 = rx.sub(lambda mt: mt.group(1) + new + mt.group(2), raw)   # keep joined prefix / suffix (last-<old>, <old>s)
        if t2 != raw:
            with open(p, 'w', encoding='utf-8', newline='') as fh:
                fh.write(t2)
            print(f'updated {f}')

    def m(man):
        sect = {'agent': 'agents', 'workflow': 'workflows'}.get(kind)
        if sect and old in (man.get(sect) or {}):
            man[sect] = {(new if x == old else x): v for x, v in man[sect].items()}
        if kind == 'skill':
            man['skills'] = sorted(new if x == old else x for x in man.get('skills', []))
        for w in (man.get('workflows') or {}).values():
            w['crew'] = [new if x == old else x for x in w.get('crew', [])]
        for ag in (man.get('agents') or {}).values():
            if ag.get('skill') == old:
                ag['skill'] = new
            ag['usedIn'] = [(f'/{new}' if x == f'/{old}' else x) for x in ag.get('usedIn', [])]
        ren = man.setdefault('renamed', {})
        for x, y in list(ren.items()):
            if y == old:
                ren[x] = new
        ren[old] = new
    _edit_manifest(kit, m)
    if kind == 'agent':
        _sub_file(kit, dst, lambda t: re.sub(r'^name: .*$', f'name: {new}', t, count=1, flags=re.M))
    _regen(kit)
    left = _references(kit, old)
    print(f'renamed {kind} {old} -> {new}' + (f'; references left: {", ".join(left[:10])}' if left else '; no reference left'))
    return 1 if left else 0

# ---- remove: a part and its rows
def cmd_remove(a):
    """kitbag.py remove agent|skill|workflow|rule|event|config-key <name>: deletes the part, its registry entry and its Router /
    Events row; lists every reference left (exit 1 until none)."""
    kit = KIT_DIR
    if len(a) < 2:
        print(cmd_remove.__doc__, file=sys.stderr)
        return 2
    if bad_names(a[1:2]):
        sys.exit(f'kitbag remove: not a part name: {bad_names(a[1:2])}')
    kind, name = a[0], a[1]
    if kind in PART_PATH:
        r = proc.git(kit, 'rm', '-rqf', PART_PATH[kind].format(name))
        if r.code:   # not committed yet: delete it from disk
            p = osp.join(kit, PART_PATH[kind].format(name))
            if not osp.exists(p):
                sys.exit(f'kitbag remove: {r.err.strip()}')
            shutil.rmtree(p) if osp.isdir(p) else os.remove(p)
        target = {'agent': f'`{name}`', 'skill': f'`{name}`', 'workflow': f'`/{name}`', 'rule': None}[kind]
        gone = []
        if target:
            def fn(t):
                for l in t.split('\n'):
                    if re.match(r'^\|\s*R\d+\s*\|', l) and target in l.split('|')[3]:
                        gone.append(l.split('|')[1].strip())
                        t = t.replace(l + '\n', '', 1)
                return t
            _sub_file(kit, 'ROUTER.md', fn)

        def m(man):
            man.get('agents', {}).pop(name, None) if kind == 'agent' else None
            man.get('workflows', {}).pop(name, None) if kind == 'workflow' else None
            if kind == 'skill':
                man['skills'] = [x for x in man.get('skills', []) if x != name]
            man['router'] = [x for x in man.get('router', []) if x not in gone]
        _edit_manifest(kit, m)
    elif kind == 'event':
        _sub_file(kit, 'skills/bossy/SKILL.md', lambda t: re.sub(r'^\|\s*' + re.escape(name) + r'\s*\|.*\n', '', t, count=1, flags=re.M))
        _edit_manifest(kit, lambda man: man.__setitem__('events', [x for x in man.get('events', []) if x != name]))
    elif kind == 'config-key':
        p = osp.join(kit, PATHS_JSON)
        d = json.loads(read(p))
        cur = d
        for x in name.split('.')[:-1]:
            cur = cur.get(x) if isinstance(cur, dict) else None
        if not isinstance(cur, dict) or name.split('.')[-1] not in cur:
            sys.exit(f'kitbag remove: no config key {name} in {PATHS_JSON}')
        cur.pop(name.split('.')[-1])
        with open(p, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(json.dumps(d, indent=2, ensure_ascii=False) + '\n')
        _sub_file(kit, CONF_DOC, lambda t: re.sub(r'^\| `' + re.escape(name) + r'` \|.*\n', '', t, count=1, flags=re.M))
    else:
        print(cmd_remove.__doc__, file=sys.stderr)
        return 2
    _regen(kit)
    left = _references(kit, name.split('.')[-1] if kind == 'config-key' else name)
    print(f'removed {kind} {name}' + (f'; references left (fix them): {", ".join(left[:12])}' if left else '; no reference left'))
    return 1 if left else 0


# ---- bundle: a workflow from its source modules + the shared helpers (Claude Code runs one self-contained script: meta first, no imports)
BUNDLE_NOTE = '// GENERATED by kitbag.py bundle from {}/*.js (p1, p2, ... order; p1 holds meta, exported here): edit those, then run it (lint BUNDLE-STALE)'
SHARED = 'workflows/_shared/prelude.js'   # helpers every workflow shares: a bundle carries them after its note, a one-file workflow in its shared section
SHARED_SEC = re.compile(r'^// ---- shared:.*\n(?:(?!// ---- ).*(?:\n|\Z))*', re.M)   # a one-file workflow's shared section: up to the next section marker
SHARED_MARKS = re.compile(r'(?m)^// ---- ')   # the prelude holds one (its first line): a second would end the section early and grow every refill

def bundle_sources(kit, files=None):
    """{workflows/<name>.js: [its sources in natural name order]; a one-file workflow with a shared section: []} (files: the kit's
    files, else git's tracked + untracked, not ignored)."""
    if files is None:   # lint's set: an ignored *.local.js or scratch file never lands in the published bundle
        files = proc.git(kit, 'ls-files', '-co', '--exclude-standard', '--', 'workflows').out.split('\n')
    out, natural = {}, lambda f: [int(x) if x.isdigit() else x for x in re.split(r'(\d+)', f)]   # p2 before p10
    for f in sorted((x for x in files if BUNDLE_SRC.match(x)), key=natural):
        out.setdefault(f'workflows/{BUNDLE_SRC.match(f).group(1)}.js', []).append(f)
    for f in files:
        if re.match(r'workflows/[\w-]+\.js$', f) and f not in out and osp.isfile(osp.join(kit, f)) and SHARED_SEC.search(read(osp.join(kit, f), raw=True).replace('\r\n', '\n')):
            out[f] = []
    return out

def bundle_text(kit, rel, srcs):
    """The bundle: the meta source, the GENERATED note, a Sections map (sec_check), the shared helpers, then the other sources as they
    are; a one-file workflow (no srcs): its text with the shared section refilled."""
    sp = osp.join(kit, SHARED)
    shared = read(sp, raw=True).replace('\r\n', '\n').rstrip('\n') + '\n' if osp.isfile(sp) else ''
    if not srcs:
        raw = [read(osp.join(kit, rel), raw=True)]
        text = raw[0].replace('\r\n', '\n')
        text = SHARED_SEC.sub(lambda m: shared, text, count=1) if len(SHARED_MARKS.findall(shared)) == 1 else text
    else:
        raw = [read(osp.join(kit, s), raw=True) for s in srcs]
        parts = [p.replace('\r\n', '\n') for p in raw]   # one line ending for the whole bundle: p1's (sec_check rejoins with CRLF if any line has it)
        parts[0] = re.sub(r'\A(?:export )?const meta\b', 'export const meta', parts[0])   # p1 holds `const meta`: no source registers as a workflow
        text = ''.join(p if p.endswith('\n') else p + '\n' for p in parts[:1]) + BUNDLE_NOTE.format(rel[:-3]) + '\n// Sections:\n' + shared + \
            ''.join(p if p.endswith('\n') else p + '\n' for p in parts[1:])
    probs, fixed = sec_check(rel, text)
    out = fixed if fixed and (srcs or probs) else text   # a one-file workflow's valid start-only map stays (pre-commit upgrades it)
    return out.replace('\n', '\r\n') if '\r\n' in raw[0] else out

def workflow_aliases(kit):
    """{workflows/<old>.js: workflows/<name>.js} from _manifest.workflows.<name>.aliases (an owner-kept old name, never routed)."""
    wf = (manifest(kit) or {}).get('workflows') or {}
    return {f'workflows/{a}.js': f'workflows/{w}.js' for w, m in wf.items() for a in (m or {}).get('aliases') or []}

def alias_text(kit, rel, target):
    """An alias: its target's text under the old name and a short meta (one routed entry); the same code, so the old path runs it."""
    text = read(osp.join(kit, target), raw=True)
    old, new = osp.basename(rel)[:-3], osp.basename(target)[:-3]
    head, sep, body = text.partition('\n}\n')
    for key, val in (('name', old), ('description', f'Old name of /{new}: the same run (kitbag.py bundle copies {target})'),
                     ('whenToUse', f'Only a caller of the old name /{old}; else /{new}')):
        head, n = re.subn(rf"(?m)^\s*{key}: '.*',$", f" {key}: '{val}',", head, count=1)
        if not n:   # a silent miss would ship a second workflow named like its target
            raise SystemExit(f'kitbag bundle: {target} meta has no one-line {key}: the alias {rel} cannot be built')
    body = body.replace(f'-Script {new}.js', f'-Script {old}.js')   # the alias records its own file name: launch pairs records by it
    probs, fixed = sec_check(rel, head + sep + body)
    return fixed if probs and fixed else head + sep + body

def bundle_stale(kit, files=None):
    """[(bundle, why)] whose text is not what its sources (and the shared helpers) make; an alias: not its target's copy."""
    sp = osp.join(kit, SHARED)
    n = len(SHARED_MARKS.findall(read(sp, raw=True))) if osp.isfile(sp) else 1
    out = [] if n == 1 else [(SHARED, f'holds {n} `// ---- ` section markers: exactly one, its first line')]
    als = workflow_aliases(kit)
    for rel, srcs in bundle_sources(kit, files).items():
        have = read(osp.join(kit, rel), raw=True) if osp.isfile(osp.join(kit, rel)) else None
        if rel not in als and have != bundle_text(kit, rel, srcs):
            out.append((rel, 'missing' if have is None else f'differs from its {len(srcs)} sources' if srcs else f'its shared section differs from {SHARED}'))
    for rel, target in als.items():
        have = read(osp.join(kit, rel), raw=True) if osp.isfile(osp.join(kit, rel)) else None
        if osp.isfile(osp.join(kit, target)) and have != alias_text(kit, rel, target):
            out.append((rel, 'missing' if have is None else f'differs from its target {target}'))
    return out

def cmd_bundle(a):
    """bundle [--check]: write each workflows/<name>.js from workflows/<name>/*.js, then each alias (_manifest.workflows.<name>.aliases) from
    its target; --check only lists stale ones (exit 1)."""
    kit = KIT_DIR
    if '--check' in a:
        stale = bundle_stale(kit)
        for rel, why in stale:
            print(f'STALE {rel}: {why} -> kitbag.py bundle')
        return 1 if stale else 0
    als = workflow_aliases(kit)
    for rel, srcs in [(r, s) for r, s in bundle_sources(kit).items() if r not in als] + [(r, None) for r in als]:   # aliases after their targets
        if srcs is None and not osp.isfile(osp.join(kit, als[rel])):
            continue
        text, p = bundle_text(kit, rel, srcs) if srcs is not None else alias_text(kit, rel, als[rel]), osp.join(kit, rel)
        if not osp.isfile(p) or read(p, raw=True) != text:
            with open(p, 'w', encoding='utf-8', newline='') as fh:
                fh.write(text)
            print(f'copied {als[rel]} to its alias {rel}' if srcs is None else f'bundled {rel} from {len(srcs)} sources' if srcs else f'refilled the shared section of {rel}')
    return 0

# ---- refs: the Python port's reference map (kitlib/bossy/py-port-map.json): rewrite old launchers and script paths
REF_MAP = 'kitlib/bossy/py-port-map.json'


def _ref_kind(f):
    if f == 'settings.json' or f.startswith('.githooks/'):
        return 'hooks'
    return {'.md': 'md', '.json': 'json', '.js': 'js', '.py': 'py'}.get(osp.splitext(f)[1].lower(), 'other')


def _ref_rules(kit, m):
    """(launchers, path rules, flag rules, tests rule, legacy rx, allow rxs) compiled from the map."""
    lau = [(re.compile(r['rx']), r['to'], r.get('files')) for r in m.get('launchers', [])]
    paths = []
    for src, tgt in sorted((m.get('files') or {}).items(), key=lambda x: -len(x[0])):
        parts = src.split('/')
        alts = [r'[/\\]+'.join(re.escape(p) for p in parts[i:]) for i in range(len(parts))]
        same = next((j for j, (x, y) in enumerate(zip(parts, (tgt or '').split('/'))) if x != y), 0)   # shared leading folders
        paths.append((re.compile(r'(?<![\w.-])(?:' + '|'.join(f'({a})' for a in alts) + r')(?![\w-])'), src, tgt, same))
    flg = [(re.compile(r'(?<![\w-])(' + re.escape(osp.basename(t)) + r'''['"]?)((?:[ \t]+-[A-Za-z]\w*(?:[ \t]+(?!-)[^\s`'"|;)]+)?)*)'''), fl)
           for t, fl in (m.get('flags') or {}).items()]
    tst = m.get('tests') or {}
    return lau, paths, flg, (re.compile(tst['rx']), tst['to']) if tst.get('rx') else None, re.compile(m['legacy']), [(re.compile(a['rx']), a.get('files')) for a in m.get('allow', [])]


def _ref_test_target(kit, name, to, have=None):
    """An old test area file -> its pytest file (the marker = the kitlib/tests folder that holds it); None when none does."""
    base = 'test_' + name.replace('-', '_') + '.py'
    root = osp.join(kit, 'kitlib', 'tests')
    if have is not None:
        hit = next((f.split('/')[2] for f in sorted(have) if re.fullmatch(r'kitlib/tests/[^/]+/' + re.escape(base), f)), None)
    else:
        hit = next((d for d in sorted(os.listdir(root)) if osp.isfile(osp.join(root, d, base))), None) if osp.isdir(root) else None
    return to.format(marker=hit, name=name.replace('-', '_')) if hit else None


def ref_rewrite(kit, m, rel, text, rules=None, have=None):
    """(new text, missing targets) of one file: launchers, then paths, flags, tests (kitlib/bossy/py-port-map.json).
    have: the file set targets are checked against (--ref trees), else this kit's files. A line with ref-ok: stays as it is."""
    rules = rules or _ref_rules(kit, m)
    if 'ref-ok:' in text:
        parts, missing = re.split(r'([^\n]*ref-ok:[^\n]*)', text), set()
        for i in range(0, len(parts), 2):   # odd parts are the kept lines
            parts[i], miss = ref_rewrite(kit, m, rel, parts[i], rules, have)
            missing |= miss
        return ''.join(parts), missing
    lau, paths, flg, tst, _, _ = rules
    missing = set()
    for rx, to, only in lau:
        if not only or any(fnmatch.fnmatch(rel, g) for g in only):
            text = rx.sub(to, text)
    for rx, src, tgt, n in paths:
        if tgt is None:
            continue

        def one(mt, tgt=tgt, same=n):
            i = next(j for j, g in enumerate(mt.groups()) if g is not None)   # the match starts at source folder i
            s = re.search(r'[/\\]+', mt.group(0))
            if not (tgt in have if have is not None else osp.isfile(osp.join(kit, tgt))):
                missing.add(tgt)
            return (s.group(0) if s else '/').join(tgt.split('/')[min(i, same):])   # from the same folder on, else from where they differ
        text = rx.sub(one, text)
    for rx, fl in flg:
        low = {k.lower(): v for k, v in fl.items()}
        text = rx.sub(lambda mt: mt.group(1) + re.sub(r'(?<=\s)-([A-Za-z]\w*)', lambda f: low.get('-' + f.group(1).lower(), f.group(0)), mt.group(2)), text)
    if tst:
        def area(mt):
            t = _ref_test_target(kit, mt.group(1), tst[1], have)
            if t is None:
                missing.add(f'kitlib/tests/*/test_{mt.group(1).replace("-", "_")}.py')
                return mt.group(0)
            return t
        text = tst[0].sub(area, text)
    return text, missing


def ref_files(root, m, local=False):
    """Tracked text files of root the map rewrites (not the sources the switch deletes, not the map);
    local: also the git-ignored ones (*.local.*, localOnly paths) and a nested repo's files (the org layer org/)."""
    fs = list(tracked(root))
    if local:
        ign = proc.git(root, 'ls-files', '-o', '-i', '--exclude-standard', '--directory').out.splitlines()
        for f in ign:
            if f.startswith(('.runtime/', '.state/', '.git/')) or 'node_modules' in f:   # runtime output and history: never rewritten
                continue
            if f.endswith('/') and osp.exists(osp.join(root, f, '.git')):
                fs += [f + x for x in tracked(osp.join(root, f))]
            elif f.endswith('/'):   # an ignored folder (skills/databases): its own files
                fs += [f + x for x in sorted(os.listdir(osp.join(root, f))) if osp.isfile(osp.join(root, f, x))]
            else:
                fs.append(f)
    return [f for f in dict.fromkeys(fs) if (f.lower().endswith(TEXT_EXT) or f.startswith('.githooks/') or f in ('.gitignore', '.gitattributes') or f.endswith('.svg'))
            and not any(fnmatch.fnmatch(osp.basename(f), g) or fnmatch.fnmatch(f, g) for g in m.get('skip', []))]


def ref_legacy(rel, text, rules):
    """[(line no, line)] of legacy mentions (the map's legacy rx) no allow rule (of this file) covers."""
    leg = rules[4]
    allow = [a for a, only in rules[5] if not only or any(fnmatch.fnmatch(rel, g) for g in only)]
    return [(n, ln) for n, ln in enumerate(text.split('\n'), 1) if leg.search(ln) and not any(a.search(ln) for a in allow)]


def cmd_refs(a):
    """refs --dry-run [--ref <rev,...>] | --apply [--local] [--root <repo>] [--path <file,...>] [--map <json>] [--json]: rewrite the old launchers
    and script paths per the map; prints per file kind the changed lines and files, then UNMAPPED <file>:<line> (what is left) and
    MISSING <target> (checked in this kit, or in the union of the --ref trees). --dry-run also reads the git-ignored files (*.local.*,
    localOnly paths, the org layer's repo); --apply rewrites them only with --local (never pushed: the org layer commits its own).
    --apply refuses (exit 1) while a mapped target is missing from this kit. Exit codes: 0 nothing unmapped · 1 unmapped or missing · 2 usage."""
    flags, _ = parse_opts(a, ('--root', '--path', '--map', '--ref'))
    if ('--apply' in flags) == ('--dry-run' in flags) or ('--apply' in flags and '--ref' in flags):
        print(cmd_refs.__doc__, file=sys.stderr)
        return 2
    kit = KIT_DIR
    mp = flags.get('--map') or osp.join(kit, REF_MAP)
    if not osp.isfile(mp):
        print(f'kitbag refs: no map at {mp}', file=sys.stderr)
        return 2
    m = json.loads(read(mp))
    rules = _ref_rules(kit, m)
    root = flags.get('--root') or kit
    files = [osp.abspath(p) for p in flags['--path'].split(',')] if flags.get('--path') else ref_files(root, m, '--apply' not in flags or '--local' in flags)
    kinds, unmapped, missing, edits = defaultdict(lambda: [0, 0, 0]), [], set(), []
    hints = {osp.basename(s): h for s, h in (m.get('hints') or {}).items()}
    have = {f for r in flags['--ref'].split(',') for f in proc.git(kit, 'ls-tree', '-r', '--name-only', r).out.splitlines()} if flags.get('--ref') else None
    pub = set(tracked(root))   # a git-ignored file's lines are never printed (a *.local.* value may be a secret)
    for f in files:
        p = f if osp.isabs(f) else osp.join(root, f)
        rel = osp.relpath(p, root).replace('\\', '/')
        if not osp.isfile(p):
            continue
        raw = read(p, raw=True)
        new, miss = ref_rewrite(kit, m, rel, raw, rules, have)
        missing |= miss
        k = kinds[_ref_kind(rel)]
        if new != raw:
            ol, nl = raw.replace('\r', '').split('\n'), new.replace('\r', '').split('\n')
            ops = [o for o in difflib.SequenceMatcher(None, ol, nl, autojunk=False).get_opcodes() if o[0] != 'equal']
            ch = [(i1 + 1, '\n'.join(ol[i1:i2]), '\n'.join(nl[j1:j2])) for _, i1, i2, j1, j2 in ops]
            k[0] += sum(max(i2 - i1, j2 - j1) for _, i1, i2, j1, j2 in ops)
            k[1] += 1
            edits.append({'file': rel, 'lines': [{'line': i, 'old': o if rel in pub else '', 'new': n if rel in pub else ''} for i, o, n in ch]})
        left = ref_legacy(rel, new.replace('\r', ''), rules)
        k[2] += len(left)
        unmapped += [{'file': rel, 'line': n, 'text': ln.strip()[:200] if rel in pub else '(git-ignored: open the file)', 'kind': _ref_kind(rel),
                      'hint': next((h for b, h in hints.items() if b in ln), '')} for n, ln in left]
    blocked = '--apply' in flags and missing
    if '--apply' in flags and not blocked:
        for e in edits:
            p = osp.join(root, e['file'])
            new, _ = ref_rewrite(kit, m, e['file'], read(p, raw=True), rules)
            with open(p, 'w', encoding='utf-8', newline='') as fh:
                fh.write(new)
    if '--json' in flags:
        print(json.dumps({'kinds': {k: dict(zip(('lines', 'files', 'unmapped'), v)) for k, v in sorted(kinds.items())}, 'edits': edits,
                          'unmapped': unmapped, 'missing': sorted(missing), 'applied': '--apply' in flags and not blocked}, indent=1, ensure_ascii=False))
    else:
        for k, (ln, nf, un) in sorted(kinds.items()):
            print(f'{k:6} {ln:5} line(s) in {nf:4} file(s) {"rewritten" if "--apply" in flags and not blocked else "to rewrite"}; {un} unmapped')
        for u in unmapped:
            print(f'UNMAPPED {u["file"]}:{u["line"]}: {u["text"]}' + (f'  -> {u["hint"]}' if u['hint'] else ''))
        for t in sorted(missing):
            print(f'MISSING {t} (a mapped target not in this kit' + ('; nothing written)' if blocked else ')'))
    return 1 if unmapped or missing else 0


def _ref_on(kit):
    """lint.refLegacy: the layers' value, else kit.example.json's (false until the switch commit)."""
    v = cfg_at(local_config(kit, 'kit.local.json'), 'lint.refLegacy')
    return bool(cfg_at(load_json(osp.join(kit, PATHS_JSON))[0] or {}, 'lint.refLegacy') if v is None else v)


def lint_hook(k, problems, flags):
    """BUNDLE-STALE: a generated workflow that differs from its sources (an edit in the bundle is lost at the next bundle).
    AMP-PY: a printed "& <script>" hint. REF-LEGACY (lint.refLegacy on): a .ps1 / .mjs / pwsh / PowerShell mention no py-port-map allow rule covers."""
    problems += [('BUNDLE-STALE', rel, f'{why}: edit workflows/<name>/*.js or {SHARED}, then kitbag.py bundle') for rel, why in bundle_stale(k.dir, getattr(k, 'files', None))]   # a caller may pass only dir
    if _ref_on(k.dir) and osp.isfile(osp.join(k.dir, REF_MAP)):
        m = json.loads(read(osp.join(k.dir, REF_MAP)))
        rules = _ref_rules(k.dir, m)
        for f in ref_files(k.dir, m):
            problems += [('REF-LEGACY', f'{f}:{n}', f'{ln.strip()[:120]}: kitbag.py refs --apply, or rewrite it (a deliberate one: ref-ok: <why> on the line)')
                         for n, ln in ref_legacy(f, read(osp.join(k.dir, f)), rules)]
    problems += port_lint(k.dir)
    problems += amp_lint(k.dir)
    for rel in bundle_sources(k.dir, getattr(k, 'files', None)):   # a top-level function / var declared twice passes node --check (sloppy script) but fails when the bundle runs as a module
        p = osp.join(k.dir, rel)
        names = TOP_DECL.findall(read(p)) if osp.isfile(p) else []
        problems += [('WF-DUP-DECL', rel, f'`{n}` declared {names.count(n)}x at top level (let / const / function): rename or drop one') for n in sorted({x for x in names if names.count(x) > 1})]


TOP_DECL = re.compile(r'(?m)^(?:export )?(?:let|const|var|(?:async )?function\*?)\s+(\w+)')   # column-0 declarations of a workflow bundle

# ---- port lint (audit S6): the run-time shapes the port left behind and REF-LEGACY cannot see
NODE_PY = re.compile(r'''(?:['"]node(?:\.exe)?['"]\s*,[^\]\n]*|\bnode\s+(?:-e\s+)?\S*)\.py\b|\bimport\(\s*[^)\n]*\.py['"`]''')   # node running a .py
WF_SHELL = re.compile(r'\$env:\w+\s*=|\bTest-Path\b')   # a Windows-shell form in a workflow step: steps run in Bash


def _entry_verbs(text):
    """{verb: target} of an entry's VERBS table in statement order (assignments, update(), VERBS[v] = ..., a {v: X for v in (...)})."""
    import ast
    out = {}
    lit = lambda n: n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None
    for st in ast.parse(text).body:
        v = getattr(st, 'value', None)
        tg = (getattr(st, 'targets', None) or [None])[0]
        if isinstance(tg, ast.Name) and tg.id == 'VERBS' and isinstance(v, ast.DictComp) and isinstance(v.generators[0].iter, ast.Tuple):
            out.update({lit(e): lit(v.value) for e in v.generators[0].iter.elts})
        elif isinstance(tg, ast.Subscript) and getattr(tg.value, 'id', '') == 'VERBS':
            out[lit(tg.slice)] = lit(v)
        elif isinstance(v, ast.Call) and (isinstance(tg, ast.Name) and tg.id == 'VERBS' or getattr(getattr(v.func, 'value', None), 'id', '') == 'VERBS'):
            for a in v.args:
                out.update({lit(x): lit(y) for x, y in zip(a.keys, a.values)} if isinstance(a, ast.Dict) else {})
            out.update({kw.arg: lit(kw.value) for kw in v.keywords})
        elif isinstance(tg, ast.Name) and tg.id == 'VERBS' and isinstance(v, ast.Dict):
            out.update({lit(x): lit(y) for x, y in zip(v.keys, v.values)})
    return out


def port_lint(kit, files=None):
    """PORT-NODE-PY node runs a .py (argv or import()); WF-SHELL a Windows-shell form in workflow step text with no Bash form on the line;
    VERB-PENDING an entry verb still 'pending:<area>' (exit 2 for every caller; flow takes it as a real verb)."""
    out = []
    for f in files if files is not None else tracked(kit):
        if not f.endswith(('.py', '.js')) or f.startswith('kitlib/tests/'):   # tests name processes and fixtures
            continue
        text = read(osp.join(kit, f))
        for n, ln in enumerate(text.split('\n'), 1):
            if NODE_PY.search(ln) and 'ref-ok:' not in ln:
                out.append(('PORT-NODE-PY', f'{f}:{n}', f'{ln.strip()[:100]}: node cannot run a .py -> [python_exe(), "-X", "utf8", <file>]'))
            if f.startswith('workflows/') and WF_SHELL.search(ln) and 'Bash:' not in ln:
                out.append(('WF-SHELL', f'{f}:{n}', f'{ln.strip()[:100]}: a Bash step fails on it -> VAR=x cmd, [ -f x ], or add "(Bash: ...)"'))
        if re.fullmatch(r'kitlib/(\w+)/\1\.py', f) and 'VERBS' in text:
            try:
                verbs = _entry_verbs(text)
            except (SyntaxError, AttributeError, IndexError):
                continue
            out += [('VERB-PENDING', f, f'{v}: {t} -> port it or drop the verb') for v, t in sorted(verbs.items()) if str(t).startswith('pending:')]
        if f.startswith('kitlib/') and not f.startswith('kitlib/tests/') and f.endswith('.py'):
            out += port_targets(kit, f, text)
    return out


PORT_LIT = re.compile(r'''['"]((?:_kit|bossy|crafty|pokey|phoney|envy|reversy)(?:\.\w+)+):([a-z_]\w*)['"]''')
PORT_MOD = r'''((?:_kit|bossy|crafty|pokey|phoney|envy|reversy)(?:\.\w+)+)'''
PORT_CONST = re.compile(rf'''^\s*([A-Za-z_]\w*)\s*=\s*['"]{PORT_MOD}['"]\s*(?:#[^\n]*)?$''', re.M)   # module-level or local; a trailing comment allowed
PORT_FSTR = re.compile(r'''f['"]\{([A-Za-z_]\w*)\}:([a-z_]\w*)['"]''')
PORT_LOOP = re.compile(rf'''f['"]{PORT_MOD}:\{{(\w+)\}}['"]\)?\s*\)?\s*for\s+(\w+)\s+in\s+\(([^)]*)\)''')   # f'm:{x}' for x in ('a', 'b')
PORT_WRAP = re.compile(rf'''^def\s+(\w+)\((\w+)\):(?:\n[^\n]*){{1,3}}?need\(f['"]{PORT_MOD}:\{{\2\}}['"]\)''', re.M)   # def _pg(name): ...need(f'm:{name}')
_PORT_NAMES = {}


def _module_names(kit, mod):
    """Top-level names a kitlib/ module defines (defs, classes, assignments, imports); None: no such file."""
    if mod not in _PORT_NAMES:
        p = osp.join(kit, 'kitlib', *mod.split('.')) + '.py'
        names = None
        if osp.isfile(p):
            import ast
            names = set()
            for n in ast.parse(read(p)).body:
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    names.add(n.name)
                elif isinstance(n, (ast.Assign, ast.AnnAssign)):
                    names |= {t.id for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)}
                elif isinstance(n, (ast.Import, ast.ImportFrom)):
                    names |= {(a.asname or a.name).split('.')[0] for a in n.names}
        _PORT_NAMES[mod] = names
    return _PORT_NAMES[mod]


def port_targets(kit, f, text):
    """PORT-TARGET: a 'pkg.mod:fn' lookup (util.need, _opt, hooks) whose module has no such name: it raises 'not ported yet' at run time."""
    seen, out = {}, []
    for c, m in PORT_CONST.findall(text):
        seen.setdefault(c, set()).add(m)
    consts = {c: next(iter(ms)) for c, ms in seen.items() if len(ms) == 1}   # one name for two modules: unknown, skipped
    wraps = {w: re.compile(rf'''(?<![\w.]){re.escape(w)}\(['"]([a-z_]\w*)['"]\)''') for w, _, _ in PORT_WRAP.findall(text)}
    wrap_mod = {w: m for w, _, m in PORT_WRAP.findall(text)}
    for n, ln in enumerate(text.split('\n'), 1):
        if 'ref-ok:' in ln:
            continue
        hits = PORT_LIT.findall(ln) + [(consts[c], x) for c, x in PORT_FSTR.findall(ln) if c in consts]
        hits += [(m, x.strip().strip('\'"')) for m, v, lv, xs in PORT_LOOP.findall(ln) if v == lv for x in xs.split(',') if x.strip()]
        hits += [(wrap_mod[w], x) for w, rx in wraps.items() for x in rx.findall(ln)]
        for mod, name in hits:
            names = _module_names(kit, mod)
            if names is not None and name not in names:   # exact: only util.need also tries the name without get_ / test_
                out.append(('PORT-TARGET', f'{f}:{n}', f'{mod}:{name} is not defined there -> point it at the ported name'))
    return out


AMP_HINT = re.compile(r'(?<!&)&\s+[\'"]?(?:\{[^}]*\}|\S+\.py\b)')   # "& '{orch}' verb" in a printed hint: a Bash syntax error ("&&" is no hint)


def amp_lint(kit, files=None):
    """AMP-PY (audit S1): a Python string that tells an agent the PowerShell call form of a script (a deliberate one: ref-ok: <why> on its line)."""
    import ast
    out = []
    for f in files if files is not None else tracked(kit):
        if not (f.endswith('.py') and f.startswith('kitlib/') and not f.startswith('kitlib/tests/')):
            continue
        text = read(osp.join(kit, f))
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        lines = text.split('\n')
        for nd in ast.walk(tree):
            if isinstance(nd, ast.JoinedStr):
                s = ''.join(p.value if isinstance(p, ast.Constant) else '{x}' for p in nd.values)
            elif isinstance(nd, ast.Constant) and isinstance(nd.value, str):
                s = nd.value
            else:
                continue
            m = AMP_HINT.search(s)
            if m and 'ref-ok:' not in '\n'.join(lines[nd.lineno - 1:nd.end_lineno]):
                out.append(('AMP-PY', f'{f}:{nd.lineno}', f'"{m.group(0)}": print python -X utf8 <path> (every shell runs it)'))
    return out


COMMANDS = {'new': cmd_new, 'rename': cmd_rename, 'remove': cmd_remove, 'bundle': cmd_bundle, 'refs': cmd_refs}
ARGS = {'new': (set(), {'--crew', '--skill'}, False), 'rename': (set(), set(), False), 'remove': (set(), set(), False), 'bundle': ({'--check'}, set(), False),
        'refs': ({'--apply', '--dry-run', '--json', '--local'}, {'--root', '--path', '--map', '--ref'}, False)}
