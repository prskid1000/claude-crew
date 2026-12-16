"""kitbag_modes.py (plugin): work modes - named bundles of step settings, a whole flow version each (owner 2026-12-08: "a way to switch
between those modes anytime", "test, manual review, code, test, manual review ... different versions").

  python -X utf8 kitlib/bossy/kitbag.py settings mode list [--json]
  python -X utf8 kitlib/bossy/kitbag.py settings mode show <name> | diff <name> [--json]
  python -X utf8 kitlib/bossy/kitbag.py settings mode use <name> | previous [--gates] [--decision <id>]
  python -X utf8 kitlib/bossy/kitbag.py settings mode save <name> [--doc "<text>"] | delete <name>
  python -X utf8 kitlib/bossy/kitbag.py settings mode interview [--answers <json | file>] [--change] [--plan [--json] | --apply] [--decision <id>]
  python -X utf8 kitlib/bossy/kitbag.py settings mode run <run>   # STEPS <json>: the run's settings pinned at launch (buildy reload)

Inputs: built-ins BUILT_IN {doc, set} + FEATURES.md "Modes" presets; the user level's workModes.saved.<name>. Outputs:
kit.personal.local.json (one locked write: the mode's keys, the active mode's other keys removed, workModes.active / previous /
roles), one params-changes line per key.
use refuses (nothing written) an org-locked key, class c, a bad value or flow; deploy.* and class b keys need --gates (a class b off
also --decision, as settings set); a machine-layer (kit.local.json) value of the same key still wins: printed. interview (SETUP.md
"Interview"): who / roles / mode, then FEATURES.md setup groups (adaptive), areas and rows as AskUserQuestion rounds (JSON, <= 4); --plan prints the summary
(SETUP.md "Summary"), --apply writes it per layer (org, personal, machine); --change asks set keys too.
use / previous with a live run (board): its pinned steps (launch -Self record) re-resolve, one LIVE line each.
Exit codes: 0 ok · 1 refused (run: no pinned record; apply: open questions or a refusal) · 2 usage.
Sections: L29-185 modes · L188-261 runs · L264-361 setup · L364-703 groups
"""
import json, os, re, sys
import os.path as osp
from typing import TYPE_CHECKING

if TYPE_CHECKING:   # kitbag.py injects these at load (load_plugins); named here for pyright only
    from kitbag import cfg_at, kitlog, plugin, steps_registry

# ---- modes: built-ins, plan, use, save
PHASES = ('code', 'local', 'review', 'merge')   # agent phases, in the order buildy runs them today
PERSON = ('local', 'review')   # phases a person can take (a hand-off before merge)
# the built-in modes, one standard practice each (owner 2026-12-08: "standard modes + custom"); autonomous = the active
# mode's keys removed (today's flow; the person's own keys stay)
BUILT_IN = {
    'autonomous': {'doc': "autonomous (today's default): agents code, test, review and merge", 'set': {}},
    'tdd': {'doc': 'test-driven development: failing tests first (red), then code to green, then refactor', 'set': {'steps.buildy.tests': 'test-first'}},
    'bdd': {'doc': 'behaviour-driven development: a spec of Given/When/Then scenarios first, tests from them (red), then code',
            'set': {'steps.buildy.spec': 'spec-first', 'steps.buildy.tests': 'bdd'}},
    'spec-driven': {'doc': 'spec-driven development: a spec and design before code, tests after the code', 'set': {'steps.buildy.spec': 'spec-first'}},
    'code-review': {'doc': 'pull-request flow: a person reviews the MRs before merge; agents never merge',
                    'set': {'steps.buildy.flow': ['code', 'local', 'review', 'review:person', 'merge'], 'steps.buildy.merge': 'mr-only'}},
    'qa-gated': {'doc': 'QA-gated: a person tests the branch by hand before review, then review and merge',
                 'set': {'steps.buildy.flow': ['code', 'local', 'local:person', 'review', 'merge']}},
}


def _st():
    return plugin('settings')


def builtin_modes():
    """BUILT_IN + the FEATURES.md "Modes" presets (each row's Modes value); an org-locked key is left out: a mode never loosens a lock."""
    st = _st()
    try:
        rows, meta, locks = st.feature_rows(), st.feature_meta(), st.org_config().get('_locks') or {}
    except Exception:   # an unreadable doc or org layer: the standard practices still work
        return BUILT_IN
    out = dict(BUILT_IN)
    for name, means in meta['modes'].items():
        old = BUILT_IN.get(name) or {'doc': f'{name}: {means}', 'set': {}}
        out[name] = {**old, 'set': {**old['set'], **{r['key']: r['modes'][name] for r in rows if name in r['modes'] and r['key'] not in locks}}}
    return out


def _wm():
    v = _st().raw_layer('user').get('workModes')
    return v if isinstance(v, dict) else {}


def saved_modes():
    s = _wm().get('saved')
    return s if isinstance(s, dict) else {}


def all_modes():
    return {**builtin_modes(), **{k: {**v, 'own': True} for k, v in saved_modes().items() if isinstance(v, dict) and k not in builtin_modes()}}


def active_mode():
    """The mode last used (user workModes.active), '' when none."""
    return str(_wm().get('active') or '')


def mode_keys(modes=None):
    """Every key any mode sets (mode save keeps the user values of these)."""
    return sorted({k for m in (modes or all_modes()).values() for k in (m.get('set') or {})})


def flow_problems(flow):
    """[why] for a steps.buildy.flow value the buildy runner cannot run yet (design: .runtime work note; next: free agent order)."""
    if not isinstance(flow, list) or not all(isinstance(x, str) for x in flow):
        return ['steps.buildy.flow: a list of "<phase>" / "<phase>:person"']
    out, agents = [], [x for x in flow if ':' not in x]
    for x in flow:
        ph, _, who = x.partition(':')
        if ph not in PHASES or who not in ('', 'person') or (who and ph not in PERSON):
            out.append(f'{x}: unknown (phases {", ".join(PHASES)}; :person on {", ".join(PERSON)})')
    if agents != list(PHASES):
        out.append(f'agent phases {agents}: run now only as {list(PHASES)} (other orders: next)')
    for x in [x for x in flow if x.endswith(':person') and x.split(':')[0] in PHASES]:
        i, ph = flow.index(x), x.split(':')[0]
        if ph in flow and flow.index(ph) > i or 'merge' in flow and flow.index('merge') < i:
            out.append(f'{x}: after its agent phase {ph}, before merge')
    return out


def _gate(key, cat):
    return key.startswith('deploy.') or (cat.get(key) or {}).get('class') == 'b'


def plan(name, decision='', via='cli'):
    """-> {changes {key: value | REMOVE}, rows [(key, now, to, gate, shadow)], refused [why]} for using mode name."""
    st, modes = _st(), all_modes()
    m = modes.get(name)
    if m is None:
        return {'refused': [f'{name}: no such mode ({", ".join(sorted(modes))})'], 'changes': {}, 'rows': []}
    want = m.get('set') or {}
    # only what the mode in use wrote is reset (the person's own keys stay); applied survives a delete or a redefined mode
    resid = set(_wm().get('applied') or []) | set((modes.get(active_mode()) or {}).get('set') or {})
    return plan_values({**{k: st.REMOVE for k in resid}, **want}, decision, via=via)


def plan_values(want, decision='', restore=False, via='cli'):
    """plan for a {key: value | REMOVE} target (a mode, or use previous's saved values): the same refusals and gates.
    restore: no flow check (the person's own earlier flow passed settings set, which has none). via ui: the person's own word."""
    st = _st()
    cat, mine, mach = st.catalog(), st.raw_layer('user'), st.raw_layer('machine')
    out = {'changes': {}, 'rows': [], 'refused': []}
    for key in sorted(want):
        to, now = want[key], cfg_at(mine, key)
        if to is not st.REMOVE:
            bad = st.check_value(key, to, decision, via, 'user') or ('; '.join(flow_problems(to)) if key == 'steps.buildy.flow' and not restore else '')
            if bad:
                out['refused'].append(bad)
                continue
        elif now is not None and (lock := (st.org_config().get('_locks') or {}).get(key)) is not None:
            out['refused'].append(f'{key}: locked by the org ({lock})')
            continue
        if (now if to is st.REMOVE else to) == now and not (to is st.REMOVE and now is not None):
            continue
        out['changes'][key] = to
        base = cfg_at(st.org_config(), key)   # without a user value the org value applies, else the registry default
        base = (cat.get(key) or {}).get('default') if base is None else base
        moves = (base if to is st.REMOVE else to) != (base if now is None else now)   # a gate only when the applied value moves
        out['rows'].append((key, now, None if to is st.REMOVE else to, _gate(key, cat) and moves, cfg_at(mach, key) is not None))
    return out


def _row_text(r):
    key, now, to, gate, shadow = r
    return (f'{"GATE " if gate else ""}{key}: {json.dumps(now) if now is not None else "default"} -> {json.dumps(to) if to is not None else "default"}'
            + (' (kit.local.json sets it and wins: settings reset ' + key + ' --level machine)' if shadow else ''))


def apply_changes(changes, active, previous, why, decision='', applied=()):
    """One locked write of the user layer: the keys + workModes.active / previous / applied; a params-changes line per key."""
    st = _st()
    path = st.layer_file('user')
    olds = st.write_keys(path, {**changes, 'workModes.active': active, 'workModes.previous': previous, 'workModes.applied': sorted(applied or [])})
    for key, to in changes.items():
        kitlog('params-changes', 'change', {'key': key, 'ctx': 'user', 'from': olds.get(key), 'to': None if to is st.REMOVE else to,
                                            'why': why + (f' decision {decision}' if decision else ''), 'who': os.environ.get('KIT_AGENT') or 'cli', 'via': 'mode'})
    return path


def use(name, gates=False, decision='', via='cli'):
    """-> (rc, lines). previous = the mode before the last use (one undo, then it toggles)."""
    st, wm = _st(), _wm()
    pv = wm.get('previous') if isinstance(wm.get('previous'), dict) else None
    if name == 'previous' and not pv:
        return 1, ['mode use previous: no earlier mode recorded']
    # use previous: the saved values pass the same locks, value checks and gates as a mode
    p = plan_values({k: (st.REMOVE if v is None else v) for k, v in (pv.get('values') or {}).items()}, decision, restore=True, via=via) if name == 'previous' else plan(name, decision, via)
    if p['refused']:
        return 1, [f'mode {name} refused, nothing written:'] + [f'  {x}' for x in p['refused']]
    gated = [r for r in p['rows'] if r[3]]
    if gated and not gates:
        return 1, [f'mode {name} changes gate keys: run again with --gates (deploy.* / class b), nothing written:'] + [f'  {_row_text(r)}' for r in gated]
    mine = st.raw_layer('user')
    prev = {'from': active_mode(), 'applied': wm.get('applied') or [], 'values': {k: cfg_at(mine, k) for k in p['changes']}}
    if name == 'previous':
        path = apply_changes(p['changes'], pv.get('from') or '', prev, f'mode use previous ({active_mode()} -> {pv.get("from") or "none"})', decision, pv.get('applied'))
        return 0, [f'mode: back to {pv.get("from") or "the settings before any mode"} ({len(p["changes"])} key(s)) in {osp.basename(path)}'] + repin_live()
    path = apply_changes(p['changes'], name, prev, f'mode use {name}', decision, (all_modes()[name].get('set') or {}).keys())
    return 0, [f'mode {name}: {len(p["changes"])} key(s) in {osp.basename(path)} (undo: settings mode use previous)'] + [f'  {_row_text(r)}' for r in p['rows']] + repin_live()


# ---- runs: a run's settings pinned at launch (launch -Self record `steps`: {_: run-wide, by: {area: own}})
def run_record(run, wf=''):
    """-> (file, record) of the run's newest open self launch record holding pinned steps (wf: that workflow's); ('', {}) when none."""
    d, recs = kit_path('launches'), []
    for n in (os.listdir(d) if osp.isdir(d) else []):
        f = osp.join(d, n)
        r = load_json(f)[0] if n.startswith(f'self-{wf}') and n.endswith('.json') else None
        if isinstance(r, dict) and r.get('run') == run and isinstance(r.get('steps'), dict) and not r.get('completed'):
            recs.append((str(r.get('at') or ''), f, r))   # launch time: launch -Done and a re-pin rewrite files (mtime lies)
    return max(recs, key=lambda x: x[0])[1:] if recs else ('', {})


def run_over(spec):
    """'<run>[/<area>]' -> {key: value} the run pinned (the area's own values win); None without a record (live settings apply)."""
    run, _, area = str(spec).partition('/')
    st = run_record(run)[1].get('steps')
    return None if not st else {**(st.get('_') or {}), **((st.get('by') or {}).get(area) or {})}


def repin_live():
    """After a mode use: each live run (board) re-resolves its pinned steps from the new layers -> LIVE lines (owner decision 2 = A:
    agents spawned from now get them, a running agent keeps its own; buildy's gates reload once, at its first Review)."""
    from _kit import jsonio
    from bossy.lib.usage import workflow_steps
    out = []
    for run in sorted(board_live('run')):
        try:
            f, rec = run_record(run)
            if not f:
                continue
            new = {k: v for k, v in workflow_steps(rec.get('args'), osp.basename(str(rec.get('script') or ''))).items() if k != 'refused'}
            old = rec['steps']
            moved = sorted(k for k in set(new['_']) | set(old.get('_') or {}) if new['_'].get(k) != (old.get('_') or {}).get(k))
            if not moved and new.get('by') == old.get('by'):
                continue
            with jsonio.locked(f):   # launch -Done stamps completed under the same lock
                cur = jsonio.read_json(f) or {}
                if cur.get('completed'):
                    continue
                jsonio.write_state(f, {**cur, 'steps': new})
        except Exception as e:   # the mode is written: one run's re-pin failing must not hide that
            out.append(f'LIVE {run}: re-pin failed ({type(e).__name__}: {e}); it keeps its launch values')
            continue
        out.append(f'LIVE {run}: {", ".join(moved) or "area values"} change for agents it spawns from now; its gates only before its first Review')
    return out


def cmd_run(spec):
    """settings mode run <run>: buildy's pinned steps as a STEPS line + SUM <fnv> (buildy checks the relayed line, as record-args)."""
    from _kit import paths
    st = run_record(str(spec).partition('/')[0], 'buildy-')[1].get('steps')
    s = json.dumps(st or {}, ensure_ascii=True, separators=(',', ':'))
    print(f'STEPS {s}\nSUM {paths.fnv(s)}')
    return 0 if st else 1


def save(name, doc=''):
    """The user layer's current values of every mode key and step switch -> workModes.saved.<name>."""
    st = _st()
    if name in builtin_modes() or name == 'previous' or not name.replace('-', '').isalnum():
        return 1, [f'mode save {name}: a built-in or bad name (letters, digits, -)']
    mine = st.raw_layer('user')
    keys = set(mode_keys()) | {k for k in steps_registry() if cfg_at(mine, k) is not None}
    sets = {k: cfg_at(mine, k) for k in sorted(keys) if cfg_at(mine, k) is not None}
    st.write_keys(st.layer_file('user'), {f'workModes.saved.{name}': {'doc': doc or f'saved {name}', 'set': sets}})
    return 0, [f'mode {name} saved: {len(sets)} key(s) (settings mode use {name})']


def delete(name):
    st = _st()
    if name not in saved_modes():
        return 1, [f'mode delete {name}: not a saved mode ({", ".join(sorted(saved_modes())) or "none"})']
    st.write_keys(st.layer_file('user'), {f'workModes.saved.{name}': st.REMOVE})
    return 0, [f'mode {name} deleted' + (' (it stays the active one\'s name until the next use)' if active_mode() == name else '')]


# ---- setup: the interview, its plan and apply, read from FEATURES.md at run time (owner 2026-12-09: "if we change feature md it
# should automatically follow"); the coordinator asks the questions (AskUserQuestion: <= 4 a round, 2-4 options), SETUP.md "Interview"
WHO = {'owner': ('first install of a new org: org, personal and machine settings', ('org', 'user', 'machine')),
       'teammate': ('joining an org whose layer exists: personal and machine settings', ('user', 'machine')),
       'recover': ('an agent repairing an install: detected machine values, no questions', ('machine',))}
LAYER_NAME = {'org': 'org', 'user': 'personal', 'machine': 'machine'}
OFFISH = (None, False, 'off', 'none', 'false', [], {})
CLIS = ('git', 'glab', 'gh', 'docker', 'podman', 'adb', 'node', 'java', 'mvn', 'jq', 'ffmpeg')
ROUND = 4


def _fmt(v):
    return 'unset' if v is None else json.dumps(v) if isinstance(v, bool) else '[' + ', '.join(map(str, v)) + ']' if isinstance(v, list) else json.dumps(v) if isinstance(v, dict) else str(v)


def _label(x):
    return re.sub(r'\s*\([^)]*\)\s*$', '', str(x)).strip()   # "semi-auto (Recommended)" -> semi-auto


def _q(qid, header, question, options, multi=False):
    return {'id': qid, 'header': header[:12], 'question': question, 'multiSelect': multi,
            'options': [{'label': lb, 'description': d} for lb, d in options[:ROUND]]}


def _cur(key):
    """(the value the layers give, the layer that sets it: machine / user / org, else 'default')."""
    st = _st()
    for layer, data in (('machine', st.raw_layer('machine')), ('user', st.raw_layer('user')), ('org', st.org_config())):
        if cfg_at(data, key) is not None:
            return cfg_at(data, key), layer
    return (st.catalog().get(key) or {}).get('default'), 'default'


def detect_who():
    """teammate when the org layer holds settings, else owner (a new org)."""
    return 'teammate' if {k for k in _st().org_config() if k != '_locks'} else 'owner'


def detect():
    """-> ({key: value} seen on this machine instead of asked, [CLIs on PATH])."""
    import shutil
    clis = [c for c in CLIS if shutil.which(c)]
    from _kit.host import host_kind
    kind = host_kind(cfg_at(_st().resolve_config(_st().config_layers(_st().KIT_DIR)), 'gitHost'))
    out = {'gitHostType': kind} if kind else {}
    if 'adb' in clis or os.environ.get('ANDROID_HOME'):
        out['devices.type'] = 'android'
    elif sys.platform == 'darwin' and shutil.which('xcrun'):
        out['devices.type'] = 'ios'
    return out, clis


def _via(who):
    """ui (the person's own answer, as a dashboard edit: a class b off passes) only in a person's session; recover or a spawned
    agent (KIT_AGENT / CLAUDE_AGENT set) is cli: a class b off needs --decision, as settings set."""
    return 'cli' if who == 'recover' or os.environ.get('KIT_AGENT') or os.environ.get('CLAUDE_AGENT') else 'ui'


def person_items():
    """setup -Check's quick MISSING / MANUAL rows (logins, local files, wiring): what still needs a person."""
    try:
        try:
            from bossy.lib.setup_check import setup_items
        except ImportError:   # run as kitbag.py: `bossy` is bossy.py, lib/ sits beside it
            from lib.setup_check import setup_items
        return [f'{i.get("id", "")}: {i["what"]}' + (f' ({i["fix"]})' if i.get('fix') else '') for i in setup_items([0, 1, 3, 4], quick=True)
                if i.get('status') in ('MISSING', 'MANUAL')]
    except Exception as e:   # the plan still shows; the person runs setup -Check
        return [f'bossy.py setup -Check (its quick read failed: {type(e).__name__})']


def _basics(ans, change):
    """-> (who, roles, mode, [open basic questions]): who first, then roles and mode (kept from the personal layer unless change)."""
    meta, wm = _st().feature_meta(), _wm()
    who, qs = _label(ans.get('who') or ''), []
    if who not in WHO:
        dw = detect_who()
        qs.append(_q('who', 'Who', 'Who is setting up the kit?', [(f'{w} (Recommended)' if w == dw else w, d) for w, (d, _) in
                                                                   sorted(WHO.items(), key=lambda x: x[0] != dw)]))
    roles = [_label(x) for x in (ans['roles'] if isinstance(ans.get('roles'), list) else [ans['roles']])] if ans.get('roles') else []
    roles = roles or ([] if change else [x for x in wm.get('roles') or [] if x in meta['roles']])
    if not roles and who != 'recover':
        qs.append(_q('roles', 'Role', 'What will you use the kit for? (pick all that fit)', list(meta['roles'].items()), True))
    mode = _label(ans.get('mode') or '') or ('' if change else active_mode() if active_mode() in all_modes() else '')
    if not mode and who != 'recover':
        now = active_mode() if active_mode() in meta['modes'] else 'autonomous'
        qs.append(_q('mode', 'Mode', 'How much do you approve yourself?', [(f'{m} (Recommended)' if m == now else m, d) for m, d in
                                                                         sorted(meta['modes'].items(), key=lambda x: x[0] != now)]))
    return who, roles, mode, qs


def _askable(who, roles, change):
    """FEATURES.md rows this person may set: their layers, their roles, a choice of literal values, not org-locked, unset unless change,
    not set by a setup group or decided by the kit (SETUP.md "Setup groups")."""
    locks, grouped = _st().org_config().get('_locks') or {}, {k for g in _st().setup_groups() for o in g['options'] for k in o['sets']}
    return [r for r in _st().feature_rows() if len(r['keys']) == 1 and '<' not in r['key'] and r['layer'] in WHO[who][1]
            and len(r['options']) >= 2 and ('all' in r['roles'] or set(r['roles']) & set(roles)) and r['key'] not in locks
            and r['key'] not in grouped and (change or _cur(r['key'])[1] == 'default')]


# ---- groups: setup's one plain question per intent group, its option sets many keys (owner 2026-12-15: "group them ... for each group
# ask user question then set based on it"; "number of questions you should decide based on previous group answer")
def _mine(g, roles):
    return g['name'] != 'kit' and (not g['roles'] or 'all' in g['roles'] or bool(set(g['roles']) & set(roles)))


def chosen_groups(ans, roles):
    """{group: (option, how)}: answered (group:<name>), else implied by a settled option (fixpoint, the first claim wins)."""
    gs = {g['name']: g for g in _st().setup_groups() if _mine(g, roles)}
    out = {n: (_label(ans[f'group:{n}']), 'answer') for n in gs if ans.get(f'group:{n}')}
    for _ in gs:   # each pass settles one more group at least, else stops
        n0 = len(out)
        for n, (lb, _) in list(out.items()):
            o = next((x for x in gs[n]['options'] if x['label'] == lb), None)
            for t, v in (o or {}).get('implies', {}).items():
                if t in gs and t not in out:
                    out[t] = (v, f'implied by {n}')
        if len(out) == n0:
            break
    return out


def _detail_label(r, text):
    """A Detail answer -> the row's label: 'none' empties it; 'later' / 'keep ...' writes nothing (None); a list row splits names."""
    t = str(text if not isinstance(text, list) else ', '.join(map(str, text))).strip()   # typed names keep a trailing "(...)"
    if _label(t) == 'later' or t.startswith('keep '):
        return None
    lst = any(isinstance(o, list) for o in r['options']) or isinstance(r['default'], list)
    if _label(t) == 'none':
        return '[]' if lst else 'unset'
    if t.lower() in ('all', 'true') and True in r['options']:   # holdMerge true: every repo
        return 'true'
    return '[' + ', '.join(x for x in re.split(r'[\s,;]+', t) if x) + ']' if lst else t


def _org_only(key):
    """Merge and deploy gates (settings.desc.json team orgOnly): a group sets them only at a person's own org layer."""
    return _st()._team_match(key, _st().team_rules().get('orgOnly'))


def expand(ans, roles, mode='', who='owner'):
    """The answers with each settled group's keys added as row answers (a key answered itself wins; a Detail answer beats its option;
    the mode's value beats an implied one; an org-only gate outside the person's layers stays as the org set it)."""
    rows, gs = {k: r for r in _st().feature_rows() for k in r['keys']}, {g['name']: g for g in _st().setup_groups()}
    out, preset = dict(ans), (all_modes().get(mode) or {}).get('set') or {}
    mine = lambda k: not _org_only(k) or (rows.get(k) or {}).get('layer') in WHO.get(who, WHO['owner'])[1]
    for k, v in ans.items():
        if k.startswith('detail:') and k[7:] in rows and mine(k[7:]) and (lb := _detail_label(rows[k[7:]], v)) is not None:
            out.setdefault(k[7:], lb)
    for n, (lb, how) in chosen_groups(ans, roles).items():
        o = next((x for x in gs[n]['options'] if x['label'] == lb), None)
        for k, v in (o or {}).get('sets', {}).items():
            if (how == 'answer' or k not in preset) and mine(k):
                out.setdefault(k, _fmt(v))
    return out


def _holds_atom(atom, mode, roles, chosen, val):
    lhs, op, v = atom
    if lhs == 'mode':
        hit = mode == v
    elif lhs == 'role':
        hit = v in roles or 'lead' in roles and v != 'lead'
    elif lhs in chosen:
        hit = chosen[lhs][0] == v
    else:
        return _holds((lhs, op, _st().feature_value(v)), val(lhs))
    return hit if op != '!=' else not hit


def group_questions(ans, who, roles, mode, change):
    """The open group questions, in FEATURES.md order: a group is asked when its roles match, an Ask if atom holds (none: always) and no
    Skip if atom does; an atom on an unsettled group holds it back; a settled option with a Detail asks that key next."""
    gs = [g for g in _st().setup_groups() if _mine(g, roles)]
    names, chosen = {g['name'] for g in gs}, chosen_groups(ans, roles)
    eff, preset = expand(ans, roles, mode, who), (all_modes().get(mode) or {}).get('set') or {}
    rows, locks = {k: r for r in _st().feature_rows() for k in r['keys']}, _st().org_config().get('_locks') or {}
    val = lambda k: _row_value(rows[k], eff[k]) if k in eff and k in rows else preset.get(k, _cur(k)[0])
    qs, skipped = [], set(names) ^ {g['name'] for g in _st().setup_groups()}   # another role's group: never settled, its atoms are false
    for g in gs:
        n = g['name']
        if n in chosen:
            o = next((x for x in g['options'] if x['label'] == chosen[n][0]), {})
            if (d := o.get('detail')) and f'detail:{d}' not in ans and d in rows and d not in locks and (not _org_only(d) or rows[d]['layer'] in WHO[who][1]):
                now = _cur(d)[0]
                qs.append(_q(f'detail:{d}', d.split('.')[-1], f'{rows[d]["effect"]} ({d}): which? Type the names (Other), comma separated',
                             [('none', 'nothing listed'), (f'keep {_fmt(now)}' if now not in OFFISH else 'later', 'now' if now not in OFFISH else 'tell the coordinator later')]))
            continue
        conds = g['askIf'] + g['skipIf']
        if any(c[0] in names and c[0] not in chosen and c[0] not in skipped for c in conds):   # its parent group is still open
            continue
        hold = lambda c: False if c[0] in skipped else _holds_atom(c, mode, roles, chosen, val)   # a skipped parent: its atoms are false
        if (g['askIf'] and not any(map(hold, g['askIf']))) or any(map(hold, g['skipIf'])):
            skipped.add(n)
            continue
        keys = {k for o in g['options'] for k in o['sets'] if not _org_only(k) or (rows.get(k) or {}).get('layer') in WHO[who][1]}
        if not keys or keys <= set(locks) or (not change and keys and all(k in ans for k in keys)):
            skipped.add(n)
            continue
        now = lambda o: all(_cur(k)[0] == v for k, v in o['sets'].items())
        mine = lambda o: any(k in preset for k in o['sets']) and all(preset.get(k, v) == v for k, v in o['sets'].items())
        order = sorted(g['options'], key=lambda o: (not mine(o), not now(o)))
        tag = lambda o: ', '.join([t for t, on in (('your mode', mine(o)), ('now', now(o))) if on] +
                                  [' '.join(f'{k.split(".")[-1]} {_fmt(v)}' for k, v in o['sets'].items())])
        qs.append(_q(f'group:{n}', n, g['question'], [(o['label'] + (' (Recommended)' if i == 0 else ''), tag(o)[:150]) for i, o in enumerate(order)]))
    return qs


def _holds(need, value):
    k, op, v = need
    return value not in OFFISH if not op else (value == v) == (op == '=')


def _row_value(r, label):
    lb = _label(label)
    return next((o for o in r['options'] if _fmt(o) == lb), _st().feature_value(lb))


def setup_questions(ans, change=False):
    """-> (who, roles, mode, [open questions in order]): basics; then the setup groups (adaptive: earlier answers settle, skip or open
    them); then per area Keep / Review (Review first for an owner or lead); then each row of a reviewed area once its Needs hold (a
    parent row of that area answered first, a false parent skips the row)."""
    who, roles, mode, qs = _basics(ans, change)
    if qs or who == 'recover' or (_wm().get('roles') and not change):   # set up before: only the answers given (a later change)
        return who, roles, mode, qs
    qs += group_questions(ans, who, roles, mode, change)
    rows, preset = _askable(who, roles, change), (builtin_modes().get(mode) or {}).get('set') or {}
    size = {a: [r['key'] for r in rows if r['area'] == a] for a in dict.fromkeys(r['area'] for r in rows)}
    deep = not change and (who == 'owner' or 'lead' in roles)   # a first setup by the owner or a lead: fine-tune (owner 2026-12-15)
    for a, n in size.items():
        if f'area:{a}' not in ans and len(n) > 1:   # one switch: asked as itself
            ab = [('Keep', 'change one later: tell the coordinator'), ('Review', ', '.join(n[:5]) + (' ...' if len(n) > 5 else ''))]
            qs.append(_q(f'area:{a}', a.split(' ')[0], f'{a}: keep the defaults and your mode\'s values ({len(n)} switch(es)), or go through each?',
                         [(lb + (' (Recommended)' if i == 0 else ''), d) for i, (lb, d) in enumerate(ab[::-1] if deep else ab)]))
    ask = {r['key'] for r in rows if _label(ans.get(f'area:{r["area"]}', '')) == 'Review' or len(size[r['area']]) == 1}
    got = {r['key']: _row_value(r, ans[r['key']]) for r in rows if r['key'] in ans and r['key'] in ask}
    for r in rows:
        if r['key'] not in ask or r['key'] in ans:
            continue
        if any(k in ask and k not in got for k, _, _ in r['needs']):   # its parent is still open
            continue
        if not all(_holds(n, got[n[0]] if n[0] in got else preset.get(n[0], _cur(n[0])[0])) for n in r['needs']):
            continue
        now, dflt, rec = _cur(r['key'])[0], r['default'], preset.get(r['key'], _cur(r['key'])[0])
        order = sorted(r['options'], key=lambda o: (o != rec, o != now, o != dflt))
        tag = lambda o: ', '.join(t for t, on in (('your mode', r['key'] in preset and o == preset[r['key']]), ('now', o == now), ('kit default', o == dflt)) if on)
        qs.append(_q(r['key'], r['key'].split('.')[-1], f'{r["effect"]} ({r["key"]})?',
                     [(_fmt(o) + (' (Recommended)' if i == 0 else ''), tag(o)) for i, o in enumerate(order)]))
    return who, roles, mode, qs


def setup_plan(ans, change=False):
    """-> {who, roles, mode, was, rows [{key, area, old, new, effect, layer, how}], locked, detected, clis, person, next, writes {layer: {key: value}}}."""
    st = _st()
    who, roles, mode, open_qs = setup_questions(ans, change)
    who = who if who in WHO else detect_who()
    ans = expand(ans, roles, mode, who)   # a group's option = its keys' answers
    kit = [k for g in st.setup_groups() if g['name'] == 'kit' for o in g['options'] for k in o['sets']]
    rows = {k: r for r in st.feature_rows() for k in r['keys']}   # a row may name several keys (steps.docs.*)
    want = {}   # key -> (new, layer, how)
    was, via = active_mode(), _via(who)
    mp = plan(mode, '', via) if mode and (mode != was or change) else {'rows': [], 'refused': []}
    set_by_mode = {k for k, *_ in mp['rows']} | set((all_modes().get(mode) or {}).get('set') or {})
    for key, _, to, _, _ in mp['rows']:   # a removed key falls back to machine, org, then the default
        below = next((v for v in (cfg_at(st.raw_layer('machine'), key), cfg_at(st.org_config(), key)) if v is not None), (st.catalog().get(key) or {}).get('default'))
        want[key] = (to if to is not None else below, 'user', 'mode')
    found, clis = detect()
    for key, v in found.items():
        r = rows.get(key)
        if r and _cur(key)[1] == 'default' and r['layer'] in WHO[who][1] and v != _cur(key)[0]:
            want[key] = (v, r['layer'], 'detected')
    locks = st.org_config().get('_locks') or {}
    # an answer to a set key too ("turn off X"); a row outside your layers or a key your mode sets: personal (written after the
    # mode, so it wins); a locked one: LOCKED
    mode_val = {k: v for k, (v, _, how) in want.items() if how == 'mode'}
    for key, r in rows.items():
        if key in ans and '<' not in key and r['layer'] != 'kit' and key not in locks:
            mine = key in set_by_mode or r['layer'] not in WHO[who][1]
            want[key] = (_row_value(r, ans[key]), 'user' if mine else r['layer'], 'answer')
    out, writes = [], {}
    for key, (new, layer, how) in want.items():
        old = _cur(key)[0]
        if how == 'answer' and key in mode_val and new == mode_val[key]:
            how = 'mode'   # the answer is the mode's value: use() writes it
        if new == old and not (how == 'answer' and key in mode_val):   # an answer over the mode's new value is written and shown
            continue
        r = rows.get(key) or {'area': 'other', 'effect': ''}
        out.append({'key': key, 'area': r['area'], 'old': old, 'new': new, 'effect': r['effect'], 'layer': layer, 'how': how})
        if how != 'mode':
            writes.setdefault(layer, {})[key] = new
    pos = {k: i for i, k in enumerate(rows)}
    out.sort(key=lambda x: pos.get(x['key'], len(pos)))   # FEATURES.md order: areas and rows as the doc lists them
    if roles and roles != (_wm().get('roles') or []):
        writes.setdefault('user', {})['workModes.roles'] = roles
    locked = [{'key': k, 'value': _cur(k)[0], 'why': locks[k]} for k, r in rows.items() if k in locks
              and ('all' in r['roles'] or set(r['roles']) & set(roles) or mode in r['modes'])]
    person = person_items()
    if writes.get('org') and (bad := st.org_ready()):
        person.append(f'org layer: {bad} (SETUP.md "Org layer"), then apply again')
    return {'who': who, 'roles': roles, 'roles_was': _wm().get('roles') or [], 'mode': mode, 'was': was, 'rows': out, 'locked': locked, 'detected': found, 'clis': clis,
            'kit': [k for k in kit if k not in want], 'groups': {n: f'{o}' + ('' if how == 'answer' else f' ({how})') for n, (o, how) in chosen_groups(ans, roles).items()},
            'person': person, 'pending': len(open_qs), 'writes': writes, 'refused': mp['refused'],
            'next': ['bossy.py setup -Check until MISSING is 0', 'bossy.py health (the heartbeat CronCreate call)',
                     'later changes: tell the coordinator ("switch me to semi-auto", "testing only today", "turn off <switch>")']}


def _state(old, new):
    return 'ON' if old in OFFISH and new not in OFFISH else 'OFF' if new in OFFISH and old not in OFFISH else 'SET'


def plan_text(p):
    """The SETUP.md "Summary" format: who / roles / mode, changes per FEATURES.md area, locked, detected, needs a person, next, confirm."""
    mode = f'{p["mode"]}' + (f' (was {p["was"] or "none"})' if p['mode'] and p['mode'] != p['was'] else '') if p['mode'] else p['was'] or 'none'
    roles = ', '.join(p['roles']) or 'none'
    roles += f' (was {", ".join(p["roles_was"]) or "none"})' if p['roles'] and p['roles'] != p['roles_was'] else ''
    lines = [f'SETUP PLAN · who {p["who"]} · roles {roles} · mode {mode}']
    if p.get('groups'):
        lines.append('Groups: ' + ' · '.join(f'{n} {o}' for n, o in p['groups'].items()))
    for area in dict.fromkeys(r['area'] for r in p['rows']):
        lines.append(area)
        lines += [f'  {_state(r["old"], r["new"]):3} {r["key"]}  {_fmt(r["old"])} -> {_fmt(r["new"])} · {r["effect"]} · {LAYER_NAME[r["layer"]]}'
                  + (f' ({r["how"]})' if r['how'] != 'answer' else '') for r in p['rows'] if r['area'] == area]
    if not p['rows']:
        lines.append('no switch changes')
    lines += [f'  LOCKED {x["key"]} {_fmt(x["value"])} · org lock: {x["why"]}' for x in p['locked']]
    lines += [f'  REFUSED {x}' for x in p['refused']]
    if p.get('kit'):
        lines.append(f'Kit decides: {len(p["kit"])} switch(es) keep the layers\' value (settings explain <key>): ' + ', '.join(p['kit'][:6]) + (' ...' if len(p['kit']) > 6 else ''))
    det = {r['key'] for r in p['rows'] if r['how'] == 'detected'}
    lines.append('Detected: ' + ' · '.join([f'{k} {_fmt(v)}' + ('' if k in det else ' (already set)') for k, v in p['detected'].items()]
                                           + [f'CLIs {", ".join(p["clis"]) or "none"}']))
    lines.append('Needs a person: ' + ('; '.join(p['person']) or 'nothing'))
    lines.append('Next: ' + '; '.join(p['next']))
    return lines + ['Confirm: Apply / Change']


def setup_apply(ans, change=False, decision=''):
    """Write the plan: roles, the mode (settings mode use), then each answer at its layer (settings set); all checked first, nothing
    written on a refusal. A person's answer in their session is their word (via ui); recover writes as cli. -> (rc, lines)."""
    st, p = _st(), setup_plan(ans, change)
    if p['pending']:
        return 1, [f'setup apply: {p["pending"]} question(s) still open, nothing written (interview --answers <file>)']
    via = _via(p['who'])
    mp = plan(p['mode'], decision, via) if p['mode'] and (p['mode'] != p['was'] or change) else {'refused': []}
    bad = mp['refused'] + [b for layer, kv in p['writes'].items() for k, v in kv.items() if not k.startswith('workModes.')
                           and (b := st.check_value(k, v, decision, via, layer))]
    bad += [x for x in p['person'] if x.startswith('org layer:')]
    if bad:
        return 1, ['setup apply refused, nothing written:'] + [f'  {b}' for b in bad]
    out, n = plan_text(p)[:-1], {}

    def write(layer):
        for k, v in p['writes'].get(layer, {}).items():
            if not k.startswith('workModes.'):
                rc, msg, _ = st.set_setting(k, v, layer=layer, decision=decision, why='setup interview', via=via)
                if rc:
                    return out + [f'setup apply stopped at {k} ({LAYER_NAME[layer]}): {msg}; {", ".join(n) or "nothing"} written, rerun to finish']
                n[layer] = n.get(layer, 0) + 1
        return None
    if (stop := write('org')):   # org first: its pull / push is the only write that can fail after the checks
        return 1, stop
    if 'workModes.roles' in p['writes'].get('user', {}):
        st.write_keys(st.layer_file('user'), {'workModes.roles': p['writes']['user']['workModes.roles']})
    if mp.get('changes') is not None:
        rc, lines = use(p['mode'], True, decision, via)
        if rc:
            return rc, lines
        n['user'] = len(mp['changes'])
    for layer in ('user', 'machine'):
        if (stop := write(layer)):
            return 1, stop
    return 0, out + [f'applied {LAYER_NAME[ly]}: {c} key(s) in {osp.basename(st.layer_file(ly))}' for ly, c in n.items()] + (
        [] if n else ['applied: nothing changed'])


def interview(raw='', change=False, mode='questions', decision='', js=False):
    """questions: the next round as JSON (<= 4, in order); plan: the summary lines; apply: write. raw = answers JSON text or file."""
    try:
        ans = json.loads(open(raw, encoding='utf-8').read() if raw and osp.isfile(raw) else raw or '{}')
    except (OSError, ValueError) as e:
        return 2, [f'interview --answers: not JSON ({e})']
    ans = ans if isinstance(ans, dict) else {}
    if mode == 'apply':
        return setup_apply(ans, change, decision)
    if mode == 'plan':
        p = setup_plan(ans, change)
        return 0, [json.dumps(p, ensure_ascii=False, default=str)] if js else plan_text(p)
    who, roles, md, qs = setup_questions(ans, change)
    return 0, [json.dumps({'who': who, 'roles': roles, 'mode': md, 'pending': len(qs), 'questions': qs[:ROUND],
                           'then': 'add the answers {"<id>": "<label>" | [labels]} and rerun; pending 0: --plan, the person confirms, --apply'},
                          indent=1, ensure_ascii=False)]


def cmd_mode(rest):
    opt = lambda n, d='': rest[rest.index(n) + 1] if n in rest and rest.index(n) + 1 < len(rest) else d
    pos = [x for i, x in enumerate(rest) if not x.startswith('--') and (i == 0 or rest[i - 1] in ('--gates', '--json') or not rest[i - 1].startswith('--'))]
    verb, name = (pos + ['', ''])[:2]
    js = '--json' in rest
    if verb == 'list':
        ms, act = all_modes(), active_mode()
        if js:
            print(json.dumps({'active': act, 'modes': ms}, ensure_ascii=False))
            return 0
        for n, m in ms.items():
            print(f'{"* " if n == act else "  "}{n}{" (yours)" if m.get("own") else ""}: {m.get("doc", "")} ({len(m.get("set") or {})} key(s))')
        print(f'active: {act or "none (no mode used)"}')
        return 0
    if verb in ('show', 'diff') and name:
        m = all_modes().get(name)
        if m is None:
            print(f'{name}: no such mode ({", ".join(sorted(all_modes()))})', file=sys.stderr)
            return 1
        if verb == 'show':
            print(json.dumps(m, indent=1, ensure_ascii=False))
            return 0
        p = plan(name, opt('--decision'))
        if js:
            print(json.dumps({'changes': [dict(zip(('key', 'now', 'to', 'gate', 'shadowed'), r)) for r in p['rows']], 'refused': p['refused']}, ensure_ascii=False))
        else:
            print('\n'.join([_row_text(r) for r in p['rows']] + [f'REFUSED {x}' for x in p['refused']]) or f'mode {name}: no change')
        return 1 if p['refused'] else 0
    if verb == 'run' and name:
        return cmd_run(name)
    if verb == 'use' and name:
        rc, lines = use(name, '--gates' in rest, opt('--decision'))
    elif verb == 'save' and name:
        rc, lines = save(name, opt('--doc'))
    elif verb == 'delete' and name:
        rc, lines = delete(name)
    elif verb == 'interview':
        rc, lines = interview(opt('--answers'), '--change' in rest, 'apply' if '--apply' in rest else 'plan' if '--plan' in rest else 'questions',
                              opt('--decision'), js)
    else:
        print(__doc__.split('\n\n')[1], file=sys.stderr)
        return 2
    print('\n'.join(lines), file=sys.stderr if rc else sys.stdout)
    return rc


ARGS = {'settings': ({'--gates', '--change', '--plan', '--apply'}, {'--answers', '--doc', '--name'}, False)}
