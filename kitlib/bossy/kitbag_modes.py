"""kitbag_modes.py (plugin): work modes - named bundles of step settings, a whole flow version each (owner 2026-12-08: "a way to switch
between those modes anytime", "test, manual review, code, test, manual review ... different versions").

  python -X utf8 kitlib/bossy/kitbag.py settings mode list [--json]
  python -X utf8 kitlib/bossy/kitbag.py settings mode show <name> | diff <name> [--json]
  python -X utf8 kitlib/bossy/kitbag.py settings mode use <name> | previous [--gates] [--decision <id>]
  python -X utf8 kitlib/bossy/kitbag.py settings mode save <name> [--doc "<text>"] | delete <name>
  python -X utf8 kitlib/bossy/kitbag.py settings mode interview [--answers <json | file>] [--name <mode>]
  python -X utf8 kitlib/bossy/kitbag.py settings mode run <run>   # STEPS <json>: the run's settings pinned at launch (buildy reload)

Inputs: built-ins BUILT_IN {doc, set}; the user's own personal workModes.saved.<name>. Outputs: kit.personal.local.json
(one locked write: the mode's keys, the active mode's other keys removed, workModes.active / previous), one params-changes line per key.
use refuses (nothing written) an org-locked key, class c, a bad value or flow; deploy.* and class b keys need --gates (a class b off
also --decision, as settings set); a machine-layer (kit.local.json) value of the same key still wins: printed. interview: the setup
question rounds as JSON (the main session asks them with AskUserQuestion), --answers writes them as the user's mode and uses it.
use / previous with a live run (board): its pinned steps (launch -Self record) re-resolve, one LIVE line each.
Exit codes: 0 ok · 1 refused (run: no pinned record) · 2 usage.
Sections: L27 modes · L176 runs · L252 interview
"""
import json, os, sys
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
    return BUILT_IN


def _wm():
    v = _st().raw_layer('personal').get('workModes')
    return v if isinstance(v, dict) else {}


def saved_modes():
    s = _wm().get('saved')
    return s if isinstance(s, dict) else {}


def all_modes():
    return {**builtin_modes(), **{k: {**v, 'own': True} for k, v in saved_modes().items() if isinstance(v, dict) and k not in builtin_modes()}}


def active_mode():
    """The mode last used (personal workModes.active), '' when none."""
    return str(_wm().get('active') or '')


def mode_keys(modes=None):
    """Every key any mode sets (mode save keeps the personal values of these)."""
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


def plan(name, decision=''):
    """-> {changes {key: value | REMOVE}, rows [(key, now, to, gate, shadow)], refused [why]} for using mode name."""
    st, modes = _st(), all_modes()
    m = modes.get(name)
    if m is None:
        return {'refused': [f'{name}: no such mode ({", ".join(sorted(modes))})'], 'changes': {}, 'rows': []}
    want = m.get('set') or {}
    # only what the mode in use wrote is reset (the person's own keys stay); applied survives a delete or a redefined mode
    resid = set(_wm().get('applied') or []) | set((modes.get(active_mode()) or {}).get('set') or {})
    return plan_values({**{k: st.REMOVE for k in resid}, **want}, decision)


def plan_values(want, decision='', restore=False):
    """plan for a {key: value | REMOVE} target (a mode, or use previous's saved values): the same refusals and gates.
    restore: no flow check (the person's own earlier flow passed settings set, which has none)."""
    st = _st()
    cat, mine, mach = st.catalog(), st.raw_layer('personal'), st.raw_layer('machine')
    out = {'changes': {}, 'rows': [], 'refused': []}
    for key in sorted(want):
        to, now = want[key], cfg_at(mine, key)
        if to is not st.REMOVE:
            bad = st.check_value(key, to, decision, 'cli', 'personal') or ('; '.join(flow_problems(to)) if key == 'steps.buildy.flow' and not restore else '')
            if bad:
                out['refused'].append(bad)
                continue
        elif now is not None and (lock := (st.org_config().get('_locks') or {}).get(key)) is not None:
            out['refused'].append(f'{key}: locked by the org ({lock})')
            continue
        if (now if to is st.REMOVE else to) == now and not (to is st.REMOVE and now is not None):
            continue
        out['changes'][key] = to
        base = cfg_at(st.org_config(), key)   # without a personal value the org value applies, else the registry default
        base = (cat.get(key) or {}).get('default') if base is None else base
        moves = (base if to is st.REMOVE else to) != (base if now is None else now)   # a gate only when the applied value moves
        out['rows'].append((key, now, None if to is st.REMOVE else to, _gate(key, cat) and moves, cfg_at(mach, key) is not None))
    return out


def _row_text(r):
    key, now, to, gate, shadow = r
    return (f'{"GATE " if gate else ""}{key}: {json.dumps(now) if now is not None else "default"} -> {json.dumps(to) if to is not None else "default"}'
            + (' (kit.local.json sets it and wins: settings reset ' + key + ' --layer machine)' if shadow else ''))


def apply_changes(changes, active, previous, why, decision='', applied=()):
    """One locked write of the personal layer: the keys + workModes.active / previous / applied; a params-changes line per key."""
    st = _st()
    path = st.layer_file('personal')
    olds = st.write_keys(path, {**changes, 'workModes.active': active, 'workModes.previous': previous, 'workModes.applied': sorted(applied or [])})
    for key, to in changes.items():
        kitlog('params-changes', 'change', {'key': key, 'ctx': 'personal', 'from': olds.get(key), 'to': None if to is st.REMOVE else to,
                                            'why': why + (f' decision {decision}' if decision else ''), 'who': os.environ.get('KIT_AGENT') or 'cli', 'via': 'mode'})
    return path


def use(name, gates=False, decision=''):
    """-> (rc, lines). previous = the mode before the last use (one undo, then it toggles)."""
    st, wm = _st(), _wm()
    pv = wm.get('previous') if isinstance(wm.get('previous'), dict) else None
    if name == 'previous' and not pv:
        return 1, ['mode use previous: no earlier mode recorded']
    # use previous: the saved values pass the same locks, value checks and gates as a mode
    p = plan_values({k: (st.REMOVE if v is None else v) for k, v in (pv.get('values') or {}).items()}, decision, restore=True) if name == 'previous' else plan(name, decision)
    if p['refused']:
        return 1, [f'mode {name} refused, nothing written:'] + [f'  {x}' for x in p['refused']]
    gated = [r for r in p['rows'] if r[3]]
    if gated and not gates:
        return 1, [f'mode {name} changes gate keys: run again with --gates (deploy.* / class b), nothing written:'] + [f'  {_row_text(r)}' for r in gated]
    mine = st.raw_layer('personal')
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
    """The personal layer's current values of every mode key and step switch -> workModes.saved.<name>."""
    st = _st()
    if name in builtin_modes() or name == 'previous' or not name.replace('-', '').isalnum():
        return 1, [f'mode save {name}: a built-in or bad name (letters, digits, -)']
    mine = st.raw_layer('personal')
    keys = set(mode_keys()) | {k for k in steps_registry() if cfg_at(mine, k) is not None}
    sets = {k: cfg_at(mine, k) for k in sorted(keys) if cfg_at(mine, k) is not None}
    st.write_keys(st.layer_file('personal'), {f'workModes.saved.{name}': {'doc': doc or f'saved {name}', 'set': sets}})
    return 0, [f'mode {name} saved: {len(sets)} key(s) (settings mode use {name})']


def delete(name):
    st = _st()
    if name not in saved_modes():
        return 1, [f'mode delete {name}: not a saved mode ({", ".join(sorted(saved_modes())) or "none"})']
    st.write_keys(st.layer_file('personal'), {f'workModes.saved.{name}': st.REMOVE})
    return 0, [f'mode {name} deleted' + (' (it stays the active one\'s name until the next use)' if active_mode() == name else '')]


# ---- interview: the setup questions (AskUserQuestion: <= 4 per round, 2-4 options, header <= 12 chars) and what each answer sets
def _q(qid, header, question, options, multi=False):
    return {'id': qid, 'header': header, 'question': question, 'multiSelect': multi,
            'options': [{'label': lb, 'description': d} for lb, d, _ in options]}


QUESTIONS = [
    [('plan', 'Spec', 'When should a spec be written before code?', [
        ('Never (today)', 'code from the brief; briefy only on request', {'steps.buildy.spec': 'current'}),
        ('Big changes', 'features, migrations, cross-repo work', {'steps.buildy.spec': 'by-size'}),
        ('Always', 'spec-driven: a spec and design before every coding task', {'steps.buildy.spec': 'spec-first'})], False),
     ('tests', 'Tests', 'Tests first or after the code?', [
         ('After (today)', 'tests with or after the code', {'steps.buildy.tests': 'after'}),
         ('TDD', 'failing tests first, shown red, then code to green, then refactor', {'steps.buildy.tests': 'test-first'}),
         ('BDD', 'Given/When/Then scenarios in a spec first, tests from them, then code', {'steps.buildy.tests': 'bdd', 'steps.buildy.spec': 'spec-first'})], False),
     ('review', 'Review', 'How do agent review findings act?', [
         ('Blocking (today)', 'blocking findings get fix rounds before merge', {'steps.buildy.review': 'blocking'}),
         ('Advisory', 'findings go to the MR Follow-ups, no fix round', {'steps.buildy.review': 'advisory'})], False),
     ('person', 'You step in', 'Where do you step in before merge?', [
         ('Nowhere (today)', 'autonomous: agents run every phase', {}),
         ('Review MRs', 'code-review: you review after the agent review; changes -> a fix round', {'flow': 'review:person'}),
         ('Test branch', 'qa-gated: you test the branch after the local loop', {'flow': 'local:person'})], True)],
    [('ci', 'CI', 'CI and review order?', [
        ('Together (today)', 'pipelines run while the agent reviews', {'steps.pipeline.ci': 'with-review'}),
        ('CI first', 'a green pipeline before review', {'steps.pipeline.ci': 'before-review'})], False),
     ('merge', 'Merge', 'Who merges?', [
         ('Agents (today)', 'after review, CI and the local loop', {'steps.buildy.merge': 'auto'}),
         ('A person', 'agents raise MRs only', {'steps.buildy.merge': 'mr-only'})], False),
     ('deploy', 'Deploy', 'What starts a deploy?', [
         ('Your word (today)', 'a person says deploy <env>; nobody asks', {'deploy.trigger': 'owner'}),
         ('Batched ask', 'one ask per env when merged work waits', {'deploy.trigger': 'ask'})], False),
     ('tracker', 'Tracker', 'Which tracker statuses do agents set?', [
         ('All (today)', 'in progress, review, promoted, failed, closed', {'steps.tracker.inProgress': 'on', 'steps.tracker.review': 'on', 'steps.tracker.failedReview': 'on'}),
         ('Milestones', 'promoted, failed testing, closed only', {'steps.tracker.inProgress': 'off', 'steps.tracker.review': 'off', 'steps.tracker.failedReview': 'off'})], False)],
    [('schedules', 'Schedules', 'Which schedules should run?', [
        ('OS task', 'keeps the dashboard and sweeps alive (bossy.py heartbeat install)', {'next': 'python -X utf8 <kit>/kitlib/bossy/bossy.py heartbeat install'}),
        ('Heartbeat cron', 'this session checks on live runs (bossy.py health prints the CronCreate call)', {'next': 'python -X utf8 <kit>/kitlib/bossy/bossy.py health (then its CronCreate call)'}),
        ('Nightly watch', 'a nightly error sweep of deployed envs (ROUTER R16)', {'next': 'coordinator: start the nightly watchy sweep timer (ROUTER R16)'})], True),
     ('custom', 'Own steps', 'Add your own steps before or after a phase?', [
         ('No (today)', 'the kit\'s steps only', {}),
         ('Yes', 'name them next: settings set steps.custom.<phase>.pre|post', {'next': "python -X utf8 <kit>/kitlib/bossy/kitbag.py settings set steps.custom.<phase>.<pre|post> '[{\"name\": \"<n>\", \"run\": \"<command>\", \"blocking\": true}]'"})], False)],
]


def questions():
    return {'rounds': [[_q(i, h, q, o, mu) for i, h, q, o, mu in rnd] for rnd in QUESTIONS],
            'answers': '{"<id>": "<label>" | ["<label>", ...]} -> bossy.py setup -Interview -Answers <json | file>'}


def answers_to_set(ans):
    """-> (set {key: value}, next [step], unknown [why]); flow person phases join the default flow in their place."""
    sets, nxt, bad, person = {}, [], [], []
    for rnd in QUESTIONS:
        for qid, _, _, opts, _ in rnd:
            if qid not in ans:
                continue
            for lb in ans[qid] if isinstance(ans[qid], list) else [ans[qid]]:
                o = next((o for o in opts if o[0] == lb), None)
                if o is None:
                    bad.append(f'{qid}: {lb!r} is no option ({", ".join(x[0] for x in opts)})')
                    continue
                for k, v in o[2].items():
                    person += [v] if k == 'flow' else []
                    nxt += [v] if k == 'next' else []
                    if k not in ('flow', 'next'):
                        sets[k] = v
    if person:
        f = list(PHASES)
        for p in ('local:person', 'review:person'):
            if p in person:
                f.insert(f.index(p.split(':')[0]) + 1, p)
        sets['steps.buildy.flow'] = f
    return sets, nxt, bad


def interview(raw, name='mine'):
    """Answers JSON (text or a file) -> the user's mode <name>, used at once (the person's own answers: gate keys pass)."""
    try:
        ans = json.loads(open(raw, encoding='utf-8').read() if osp.isfile(raw) else raw)
    except (OSError, ValueError) as e:
        return 2, [f'interview --answers: not JSON ({e})']
    sets, nxt, bad = answers_to_set(ans if isinstance(ans, dict) else {})
    if bad:
        return 1, ['interview refused, nothing written:'] + [f'  {b}' for b in bad]
    st = _st()   # every answer is kept, a kit-default one too: an org value must not override the person's choice
    if name in builtin_modes() or name == 'previous' or not name.replace('-', '').isalnum():
        return 1, [f'interview --name {name}: a built-in or bad name (letters, digits, -)']
    st.write_keys(st.layer_file('personal'), {f'workModes.saved.{name}': {'doc': 'from the setup interview', 'set': sets}})
    rc, lines = use(name, gates=True)
    return rc, lines + [f'next: {n}' for n in nxt]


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
        if '--answers' not in rest:
            print(json.dumps(questions(), indent=1, ensure_ascii=False))
            return 0
        rc, lines = interview(opt('--answers'), opt('--name', 'mine'))
    else:
        print(__doc__.split('\n\n')[1], file=sys.stderr)
        return 2
    print('\n'.join(lines), file=sys.stderr if rc else sys.stdout)
    return rc


ARGS = {'settings': ({'--gates'}, {'--answers', '--doc', '--name'}, False)}
