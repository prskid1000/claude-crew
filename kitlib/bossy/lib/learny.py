"""Learny: the /learny script step (digest + upkeep, run_learny), the retro stamp, signal routing and the issue ledger (one row per
issue group across retros), the run record and the ship job (moved from outcomes.py; outcomes re-exports the names).
Usage: library of bossy.py verb learny (run_learny) and kit_admin upkeep; no CLI of its own. Exit codes: none (library); run_learny
returns the verb's code.
Sections: L21-607 learny · L610-789 the issue ledger · L792-1089 the run record
"""
import contextlib, datetime, glob, json, os, re, subprocess, sys, time
import os.path as osp

from _kit import cli, config, jsonio, locks, log, notes, os_, paths, proc
from _kit.clock import stored as _stamp
from _kit.fmt import value_text as _s
from bossy.lib import util
from bossy.lib.decide_rules import standing_rules
from bossy.lib.outcomes import (
    MIN, _add_obs, _at, _cut, _fl, _fresh, _int, _json_files, _list, _out, outcome_lines, overlap,
    retro_since, signal_groups, update_outcomes, word_set,
)


# ---- learny: /learny script step (digest + upkeep) and retro stamp
def digest_file(folder):
    from crafty.lib import task_items
    return osp.join(folder, f"{task_items.new_name('digest', '', folder)}.md")   # digest, a tie digest-2


def stale_line(stl, sidecar, dry_run, py):
    """plan P6 (owner: counts + sidecar, never a key list): one digest line of counts per cause, the keys in a sidecar tsv, one kitty
    to-do item per fixable cause (once per code); [] when no key is stale."""
    labels, hit = stl.get('labels') or {}, {c: k for c, k in (stl.get('causes') or {}).items() if k}
    if not hit:
        return []
    word = lambda c: (labels.get(c) or [c, ''])[0]
    if not dry_run:
        with open(sidecar, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(''.join(f'{word(c)}\t{k}\n' for c, ks in hit.items() for k in ks))
        td = osp.join(paths.kit_path('agents', create=True), 'kitty', 'kit-settings-stale.md')
        os.makedirs(osp.dirname(td), exist_ok=True)
        have = ''.join(jsonio.read_text(x) or '' for x in (td, td[:-3] + '.done.md') if osp.isfile(x))   # a long list's done rows sit in the archive
        for c, ks in hit.items():
            if (labels.get(c) or ['', ''])[1] and f' stale-{c} · ' not in have:
                py(['state', 'todo', 'add', td, f'stale-{c}', f'{len(ks)} kit-tuned key(s), {word(c)}: {labels[c][1]}', sidecar])
    return [f"stale settings (30 d): {' · '.join(f'{word(c)} {len(k)}' for c, k in hit.items())} -> {sidecar}"]


def _mr_repo(m):
    """The repo leaf of an MR ref (shop-web!12, org/shop-api#3) or MR / PR URL ('' = none)."""
    x = re.match(r'^([\w./-]+?)[!#]\d+$', util.mr_ref(_s(m)))
    return x.group(1).rsplit('/', 1)[-1] if x else ''


def _step_sig(admin, err, res):
    """One failed step's type: its error line folded (kitbag faults); a kit status line (PENDING <id> ..., NO-WORD id <id> ...) = its word."""
    wl = next((x.strip() for x in err.splitlines() if res == 'wait' and re.match(r'\s*WAITING\b', x)), '')   # a wait slice after a preamble line
    ln = wl or admin.fault_line(err) or next((x.strip() for x in err.splitlines() if x.strip() and not admin.FAULT_HEAD.match(x.strip()) and not x.strip().startswith('NOTE:')), '')   # NOTE: = an info line (track: registering under <task>)
    if not ln:
        return 'no result: the run ended or stopped first' if res == 'stopped' else 'no output'
    s = re.sub(r'^(&:\s*)+', '', re.sub(r'\[(\d+|<n>)(;(\d+|<n>))*m', '', admin.fault_norm(ln)))   # a shell's '&:' prefix and colour codes
    m = re.match(r'(PENDING|DECISION|ANSWERED|NO-WORD|WORD)\b', s)   # kit decide status words: their id is the variable part
    if m:
        return m.group(1)
    return s[:90]


def _fault_admin():
    """The kitbag faults plugin (fault_class, fault_norm, FAULT_GUARD)."""
    if osp.join(paths.KITLIB, 'bossy') not in sys.path:
        sys.path.append(osp.join(paths.KITLIB, 'bossy'))
    import kitbag   # plugin() binds kitbag's names into kitbag_faults (as _kit.decisions does for docs)
    return kitbag.plugin('faults')


def _owned_class(cls, prev):
    """A fault class SCRIPT-FAULTS owns (kitbag.py faults next): any class but the unclassed exit and an accepted one."""
    return bool(cls) and cls != 'exit' and not _s(prev).startswith('accepted')


def rank_weight(n, agents=1, runs=1):
    """An issue group's judge-queue weight: hits x agents x runs (plan T7 Route), each at least 1."""
    return max(1, int(n or 0)) * max(1, int(agents or 0)) * max(1, int(runs or 0))


# failure causes fixed in the kit (owner 2026-12-25): (step type, the step's error, fixed at (UTC), by). A fix of a failed step adds its row.
STEP_FIXES = ((r'close', r'\bpatch\b.{0,30}refus|refus.{0,30}\bpatch\b|unknown row key|truncated copy|another finalize of|did not finish|[Pp]atch applied', '2026-12-25T14:00', 'kitty-failsteps 25 Dec'),
              (r'track', r'needs a real -Task|did not finish|No result yet|in the background', '2026-12-25T14:00', 'kitty-failsteps 25 Dec'),
              (r'', r"can't open file .*kitlib", '2026-12-25T14:00', 'kitty-failsteps 25 Dec'),
              (r'record-args', r'^(MISMATCH|MISSING)', '2026-12-21T06:00', 'cb5879eb7 21 Dec'),
              (r'followups|track', r'is no MR', '2026-12-21T06:00', 'ca0640036 21 Dec'),
              (r'release|order', r'(?s)^Not run.*relayed', '2026-12-22T09:45', '2db33c22f 22 Dec'))


def _fix_mark(hits):
    """hits [(step type, error, at)] of one failure type -> '' (no known fix), 'fixed <by>' or '<n> since the fix <by>'."""
    rows = [next((f for f in STEP_FIXES if re.match(f'(?:{f[0]})' if f[0] else '', typ) and re.search(f[1], err)), None) for typ, err, _ in hits]
    if not all(rows):
        return ''
    since = sum(1 for (_, _, at), f in zip(hits, rows) if at[:16] >= f[2])
    by = ', '.join(dict.fromkeys(f[3] for f in rows))
    return f'{since} since the fix ({by})' if since else f'fixed ({by})'


def step_failure_groups(runs, since=MIN, admin=None, denies=()):
    """Failed, stopped, waited and retried workflow steps (usage runs) grouped by failure type (owner 2026-12-05): [{result, sig, n, kinds,
    roles, repos, example, action, owner}], most first. sig: the error line folded as kitbag faults does; a failed step whose agent hit
    guard denies (rows by agentId): its most common deny; action: a kit fix item or a lesson; a classed fault: owner `faults`
    (SCRIPT-FAULTS, never judged here); a passed retry's first try is result `retried` (friction, its `retried` error).
    admin: the kitbag faults plugin (None: loaded here)."""
    admin = admin or _fault_admin()
    dmap = {}
    for d in denies or []:
        if _s(d.get('agentId')):
            dmap.setdefault(_s(d.get('agentId')), []).append(admin.fault_norm(_s(d.get('why'))))
    gs = {}
    for r in runs or []:
        rr = {x for x in map(_mr_repo, _list(r.get('mrAll'))) if x}
        for s in r.get('steps') or []:
            res, err = _s(s.get('result')), _s(s.get('err'))
            if res in ('pass', 'wait') and s.get('retried'):
                res, err = 'retried', _s(s.get('retried'))
            if res not in ('fail', 'stopped', 'wait', 'retried') or (_at(s.get('at')) or MIN) <= since:
                continue
            role = _s(s.get('role')) or '-'
            # an agent's summary or an error naming a deny: its denies explain it; a tool error of its own keeps its class
            dn = dmap.get(_s(s.get('aid'))) if res in ('fail', 'retried') and (role != 'steppy' or re.search(r'kit guard|PreToolUse|denied', err)) else None
            agent = res in ('fail', 'retried') and role != 'steppy' and bool(err) and not dn   # an agent's own summary: no shared wording, so its role and step kind
            sig = (f"guard deny: {max(set(dn), key=dn.count)[:90]}" if dn else
                   f"{role} {re.sub(r'-retry$', '', _s(s.get('type')))}: the agent's summary" if agent else _step_sig(admin, err, res))
            g = gs.setdefault((res, sig), {'result': res, 'sig': sig, 'n': 0, 'kinds': {}, 'roles': {}, 'repos': {}, 'ex': None, 'err': err, 'agent': agent, 'deny': bool(dn), 'refs': [], 'aids': set(), 'runs': set(), 'hits': []})
            g['hits'].append((_s(s.get('type')), err, _s(s.get('at'))))
            g['aids'].add(_s(s.get('aid')) or role)
            g['runs'].add(_s(r.get('run')))
            rp = ','.join(sorted({x for x in map(_mr_repo, _list(s.get('mrAll'))) if x} or rr)) or '-'
            for k, v in (('kinds', _s(s.get('type')) or '-'), ('roles', role), ('repos', rp)):
                g[k][v] = g[k].get(v, 0) + 1
            g['n'] += 1
            g['refs'].append(f"{_s(r.get('run'))} {_s(s.get('label'))}")
            if not g['ex'] or _s(s.get('at')) > _s(g['ex'][1].get('at')):
                g['ex'], g['err'] = (r, s), err
    out = []
    for g in sorted(gs.values(), key=lambda g: -rank_weight(g['n'], len(g['aids']), len(g['runs']))):   # the heaviest first: a section cap keeps them
        r, s = g.pop('ex')
        err, agent, deny, refs = g.pop('err'), g.pop('agent'), g.pop('deny'), g.pop('refs')
        fixed = _fix_mark(g.pop('hits'))
        g['w'] = rank_weight(g['n'], len(g.pop('aids')), len(g.pop('runs')))
        cls, prev, gsince = ('', '', '') if agent or deny else admin.fault_class('', err)[:3]   # a raw tool error, not an agent's summary of one
        role = max(g['roles'], key=g['roles'].get)
        wf = {'test': 'workflows/testy.js', 'build': 'workflows/buildy.js', 'kit': 'workflows/learny.js'}.get(_s(r.get('kind')), 'its workflow')
        g['owner'] = 'faults' if _owned_class(cls, prev) and g['result'] != 'wait' else ''
        if g['result'] == 'wait' and g['sig'].startswith('WAITING'):   # a kit wait slice (outcomes.py STEP_NOT_FAILED): the step runs it again
            act = 'none: a wait slice, run again'
        elif g['result'] == 'wait':
            act = 'lesson: waits on an owner answer; the same ask 3+ times -> a standing rule (bossy.py decide rules)'
        elif deny:
            act = f'kit fix item when the deny caused it: what the agents ran that the guard denies (a {wf} prompt, a moved path, or the guard rule)'
        elif g['owner']:   # one fault owner: SCRIPT-FAULTS ships the guard or tightens a leaking one
            act = f"SCRIPT-FAULTS: class {cls}{' leaks past its guard' if prev.startswith(admin.FAULT_GUARD) and gsince and _s(s.get('at'))[:10] >= gsince else ''} (kitbag.py faults next)"
        elif g['result'] == 'retried':
            act = f'friction: passed on a retry; a script, prompt or guard that prevents the first failure -> kit fix item ({wf}), else a lesson'
        elif role == 'steppy':
            act = f'kit fix item: the step command or prompt in {wf}'
        elif g['result'] == 'stopped':
            act = f'kit fix item: the resume / handoff path in {wf}'
        else:
            act = f'lesson: bossy.py learn -Skill {role} (the agent judged it; a script can check it -> kit fix item)'
        if fixed:
            g['fixed'] = fixed
            if fixed.startswith('fixed'):
                g['owner'], act = '', f'none: {fixed}'
        top = lambda d: ' '.join(f'{k} {v}' for k, v in sorted(d.items(), key=lambda kv: -kv[1])[:4])
        more = [x for x in refs if x != f"{_s(r.get('run'))} {_s(s.get('label'))}"]
        out.append(dict(g, kinds=top(g['kinds']), roles=top(g['roles']), repos=top(g['repos']), action=act, at=_s(s.get('at')),
                        example=f"{_s(r.get('run'))} {_s(s.get('label'))} {_s(s.get('at'))[:16]}{': ' + _cut(err, 90) if agent or deny else ''}"
                        + (f" (+{len(more)}: {', '.join(more[:3])}{' ...' if len(more) > 3 else ''})" if more else '')))
    return out


@cli.aliases(prep_run=['Run'])
def run_learny(action='', at='', dry_run=False, json_=False, prep_run='', detach=False, judged='', part='', dir_='', agent='', session='', items='', file='', worker=False):
    """Run `bossy.py learny prep | done | part | ship` (old verb: tidy), print its lines, and return the exit code."""
    if (action in ('done', 'part', 'ship') or action == 'prep' and not dry_run) and not paths.same(live := paths.main_clone(), paths.KIT_DIR):   # a worktree's own record, ledger and to-dos are empty (g-cc8d1ba2)
        print(f'REFUSED learny {action}: this is a kit worktree\'s bossy.py; same flags on the live one: python -X utf8 "{osp.join(live, "kitlib", "bossy", "bossy.py")}" learny {action}')
        return 1
    if dry_run and action in ('part', 'ship'):
        cli.no_preview(f'learny {action}', 'prep, done')
    if action == 'done':
        return learny_done(at, judged, prep_run, dry_run)
    if action == 'part':
        return learny_part(prep_run, part, dir_, agent, session, items, file)
    if action == 'ship':
        return learny_ship(prep_run, worker)
    if action != 'prep':
        print('usage: learny prep [-DryRun] [-Json] [-Detach -Run <run>] | learny done -At <time> [-Judged <retro.json>] [-Run <run>] [-DryRun]'
              ' | learny part -Run <run> -Part commit -Dir <wt> -Agent <id> -Session <s> [-Items <code,...>] | learny part -Run <run> -Part review -File <findings.json> | learny ship -Run <run>')
        return 2
    if prep_run and not re.match(r'^[\w.-]+$', prep_run):
        print('usage: learny prep -Detach -Run <run> (letters, digits, . _ -)')
        return 2
    pf = osp.join(paths.kit_path('retros', create=True), f'prep-{prep_run}') if prep_run else ''   # <run>.json: the result line
    if detach:   # a workflow step: prep takes 2-4 min, one call is capped (guard.fgTimeoutMaxSec)
        if not prep_run:
            print('usage: learny prep -Detach -Run <run>')
            return 2
        lk = osp.join(paths.kit_path('retros'), 'prep.lock')   # one prep at a time, any run

        def holder():
            lo = jsonio.read_json(lk)
            return lo if isinstance(lo, dict) and lo.get('pid') and proc.pid_alive(lo['pid'], lo.get('start') or None) else None
        if not osp.exists(pf + '.json') and not holder():
            a = [proc.python_exe(), '-X', 'utf8', osp.join(paths.KITLIB, 'bossy', 'bossy.py'), 'learny', 'prep', '-Json', '-Run', prep_run] + (['-DryRun'] if dry_run else [])
            pp = proc.spawn_hidden(a, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            jsonio.write_atomic(lk, jsonio.compact({'pid': pp.pid, 'start': proc.pid_start(pp.pid), 'run': prep_run}))
        until = time.time() + util.fparam('guard.fgTimeoutMaxSec') - 30   # returns under the cap: the step reruns it
        while not osp.exists(pf + '.json') and holder() and time.time() < until:
            time.sleep(2)   # poll-ok: a local file, bounded under the cap; param-ok: settle pause
        if osp.exists(pf + '.json'):
            print((jsonio.read_text(pf + '.json') or '').strip())
            return 0
        lh = holder()
        lr = _s((jsonio.read_json(lk) or {}).get('run')) if osp.exists(lk) else ''
        if lh or (lr and lr != prep_run):   # another run's prep ended: the next call starts this one
            print(f"WAIT learny prep {lh.get('run') if lh else prep_run} running: run the same command again")
            return 0
        cli.stop(f'learny prep {prep_run} ended without a result: run bossy.py learny prep by hand (its error: bossy.py audit -Since 1h -Last 5000)', 1)
    t0 = util.now()
    since = retro_since()
    win_days = util.fparam('learny.windowDays')
    frm = since if since > t0 - datetime.timedelta(days=win_days) else t0 - datetime.timedelta(days=win_days)
    if not dry_run and since > MIN:   # how far back this prep needs: the last retro's age
        try:
            _add_obs('learny.windowDays', (t0 - since).total_seconds() / 86400)
        except Exception:
            pass
    steps = []
    kitbag = osp.join(paths.KITLIB, 'bossy', 'kitbag.py')

    def run(name, body):
        s0, st = time.time(), 'ok'
        try:
            o = []
            for x in body() or []:
                x = f"{x.get('level')} {x.get('what')}" if isinstance(x, dict) and x.get('what') else _s(x)
                if x.strip():
                    o.append(x)
        except Exception as ex:
            st, o = 'failed', [str(ex)]
        if o and o[0].startswith('skip:'):
            st = 'skip'
        steps.append({'step': name, 'state': st, 'sec': round(time.time() - s0, 1), 'out': o[-12:]})

    def py(a):
        r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', kitbag] + a, timeout=600)   # param-ok: hang bound
        o = ((r.out or '') + (r.err or '')).splitlines()
        if r.code:
            raise RuntimeError(f"kitbag {' '.join(a[:2])} rc {r.code}: {o[-1] if o else ''}")
        return o

    # upkeep (param learn, cleanup + worktree prune, live-clone pull, lint) runs in every supervise sweep on its own dues, never here (owner 2026-12-10)
    from bossy.lib import kit_admin, supervise_resources, usage
    uk = jsonio.read_json(_upkeep_file()) or {}   # the sweep's last live-clone check and kit lint
    run('live clone', lambda: [_s(uk.get('live')) or 'skip: no sweep upkeep yet (bossy.py upkeep)'])
    run('outcomes', lambda: ['skip: dry run'] if dry_run else [f'{update_outcomes()} new row(s)'])
    from bossy.lib import practice
    prac = []   # plan P3: proposed practice rules join the one ask learny route sends
    run('practice', lambda: prac.extend(practice.prep(dry_run)) or prac[:1])
    try:
        pn = [x for x in py(['parity', 'next', '--n', '0']) if not x.startswith('parity next:')]   # every open gap and fallback (owner 2026-12-05)
    except Exception:
        pn = []
    try:
        sl = py(['settings', 'lifecycle'])   # plan 5c: settings to delete, merge or inline; merge / inline need the owner's yes
    except Exception:
        sl = []
    try:   # reference docs citing files or classes their repo no longer has: a signal, never a failure
        rds = [x for x in py(['doc', 'stale']) if x.startswith(('STALE', 'SKIP'))]
    except Exception:
        rds = []
    try:
        stl = json.loads((py(['settings', 'stale', '--json']) or ['{}'])[-1])   # plan P6: kit-tuned keys untouched 30+ d, by cause
    except Exception:
        stl = {}
    try:   # plan T5 d: the settings audit, once per learny.settingsAuditDays (a skip: {'skip'})
        sau = json.loads((py(['settings', 'audit', '--json', '--days', _s(util.fparam('learny.settingsAuditDays')), '--at', t0.isoformat()] +(['--dry-run'] if dry_run else [])) or ['{}'])[-1])
    except Exception as ex:
        sau = {'skip': f'failed ({_cut(ex, 100)})'}
    sig = list(jsonio.read_jsonl(paths.kit_path('signals')))
    try:   # usage runs: failed steps (below) and the steps' deviations, friction signals
        u_runs = (usage.read_usage_result() or {}).get('runs')
    except Exception:
        u_runs = []
    new = [x for x in sig if x.get('kind') != 'retired' and (_at(x.get('at')) or MIN) > since] + step_deviations(u_runs, since)
    notes_all = notes.load_all()   # a matched note: `note bump <id>`
    settled = settled_signals(new, sig)
    new = [x for x in new if id(x) not in settled]
    lessons = [{'skill': r, 'text': f"[{n['id']}] {n['body']}"} for n in notes_all if n['kind'] == 'lesson' for r in n['roles']]
    groups = signal_groups(new, lessons)
    for g in groups:
        g['w'] = rank_weight(g['n'], g['agents'], g['runs'])
    groups.sort(key=lambda g: -g['w'])
    back = regressions(new, sig)
    lg = [r for r in log.read_log(None, frm) if (_at(r.get('at')) or MIN) > since]
    by = lambda s, ev: [r for r in lg if r.get('stream') == s and re.search(ev, _s(r.get('event')))]
    deny = by('guard', '^deny$')
    errs = [r for r in lg if r.get('stream') == 'calls' and _s(r.get('rc')) != '3' and (r.get('event') == 'error' or _s(r.get('rc')) == '2' or (r.get('event') == 'end' and r.get('error')))]
    adm = _fault_admin()
    dag = {}   # a deny signature -> the agents it hit (its queue weight)
    for x in deny:
        dag.setdefault(adm.fault_norm(_s(x.get('why'))), set()).add(_s(x.get('agentId')))
    err_tx = lambda x: _cut(x.get('error'), 90) if x.get('error') else f"exit {_s(x.get('rc'))}, message on stderr only (not a crash)"
    bld = by('builds', '^end$')
    env_f = by('env', 'fail')
    runs = sorted([r for r in _json_files('launches', 'self-*.json') if r.get('at') and (_at(r['at']) or MIN) > since], key=lambda r: _at(r['at']))
    b_runs = sorted([r for r in _list(usage.board_runs(since, all_=True, no_label=True)) if (_at(r.get('started')) or MIN) > since], key=lambda r: _at(r.get('started')))   # runs outside a workflow
    qd = paths.kit_path('qa-runs')
    qa = [osp.join(qd, x) for x in sorted(os.listdir(qd)) if osp.isdir(osp.join(qd, x)) and osp.getmtime(osp.join(qd, x)) > since.timestamp()] if osp.isdir(qd) else []
    m = re.search(r'(\d+) problem', ' '.join(_list(uk.get('lint'))))
    lp = int(m.group(1)) if m else 0
    file = digest_file(paths.kit_path('retros', create=True))
    prev, side = last_digest_sections(osp.dirname(file), since), {}
    oc_t = f"Outcomes, {int(util.fparam('outcomes.days'))} days (worst areas, most fix rounds, repeat causes: lesson or rule candidates)"
    oc = outcome_lines()
    oc_new = [x for x in oc if x not in set(prev.get(oc_t) or [])]   # a cause the last judged digest showed is no new work
    failed = [s for s in steps if s['state'] == 'failed']
    pend = [n for n in notes_all if n['pending']]
    try:   # workflow steps that failed, stopped, waited or passed on a retry, by type (owner 2026-12-05)
        fg = step_failure_groups(u_runs, since, adm, deny)
    except Exception as ex:
        fg = [{'result': 'fail', 'sig': f'step grouping failed: {_cut(ex, 100)}', 'n': 0, 'kinds': '', 'roles': '', 'repos': '', 'example': '', 'action': 'kit fix item: learny.py step_failure_groups'}]
    fg_own, fg = [g for g in fg if g.get('owner')], [g for g in fg if not g.get('owner')]
    sa_rows = _list(sau.get('found'))   # each line under the cap carries gid's ledger prefix; file names only: an edit above it is no new line
    sa_k = lambda r: r['kind'].replace('doc-b', 'doc') + ' ' + r['key']   # one ledger id per doc finding, either class
    sa_l = [f"{'[' + ledger_id('setting', sa_k(r)) + '] ' if i < 20 else ''}{r['kind']} {r['key']} {','.join(sorted({w.split(':')[0] for w in _s(r.get('where')).split(',') if w}))}".rstrip() for i, r in enumerate(sa_rows)]
    work = len(new) + len(deny) + len(errs) + len(back) + lp + len(failed) + len([x for x in oc_new if x.startswith('cause ')]) + len(pend) + len([g for g in fg if g['result'] != 'wait' and g['n']]) \
        + len([x for x in sa_l if x not in set(prev.get(SETTINGS_AUDIT_T) or [])])   # owner waits and settings findings a judged digest showed are no work
    mn = util.fparam('learny.judgeMinutes')
    def hit(g):
        refs = f" refs {','.join(_s(r) for r in g['refs'])}" if g['refs'] else ''
        les = f" -> lesson ({_s(g['score'])}): {_cut(g['lesson'], 90)}" if g.get('lesson') else ''
        return f"{_cut(g['text'])}{refs}{les}"

    def tally(items, key, show=None):   # [(key, n, shown, newest at)], most first; shown: the first item's text
        cnt = {}
        for x in items:
            c = cnt.setdefault(key(x), [0, (show or key)(x), ''])
            c[0], c[2] = c[0] + 1, max(c[2], _s(x.get('at')))
        return [(k, *v) for k, v in sorted(cnt.items(), key=lambda kv: -kv[1][0])]
    top = lambda items, key: [f'{n}x {k}' for k, n, _, _ in tally(items, key)]
    led = []   # the issue ledger: every line the judge sees (under its section cap) carries its issue group id (ledger_merge)

    def gid(src, key, sig, n, at, i, cap, w=0):
        if i >= cap:
            return ''
        led.append({'src': src, 'key': _s(key), 'sig': _s(sig), 'n': n, 'at': at, 'w': w or rank_weight(n)})
        return f'[{ledger_id(src, _s(key))}] '
    gkey = lambda g: g['key'] or f"{g['skill']} {' '.join(sorted(word_set(g['text'])))}"
    d = []

    def part(title, lines, cap=30, delta=False):   # delta: a section not cut at the last retro (repeats across digests)
        side[title] = [_s(x) for x in lines or []]
        d.extend(digest_part(title, side[title], prev.get(title) if delta else None, cap, file))
    d.append(f"# learny digest {t0.astimezone().strftime('%Y-%m-%d %H:%M')}")
    since_tx = f"never; logs from {frm.astimezone().strftime('%Y-%m-%d')}" if since == MIN else since.astimezone().strftime('%Y-%m-%d %H:%M')
    d.append(f'Since the last retro ({since_tx}): '
             f'{len(new)} signal(s), {len(deny)} guard block(s), {len(errs)} script error(s), {len(runs) + len(b_runs)} run(s) ({len(b_runs)} outside a workflow), {len(qa)} QA run(s).'
             + (' Outcomes, parity, settings and upkeep show only lines new since the last judged digest; every line: the .json beside this file.' if prev else ''))
    part('Signal groups (2+ = lesson candidate; a matched lesson = bump it)',
         [f"{gid('signal', gkey(g), g['text'], g['n'], g['at'], i, i + 1, g['w'])}{g['n']}x {g['skill']} [{g['kinds']}] {hit(g)}" for i, g in enumerate(x for x in groups if x['n'] >= 2)], len(groups))
    part('Pending notes (note fold, with the next fix branch)', [f"{','.join(p['roles'])}: [{p['id']}] {_cut(p['body'])}" for p in pend])
    part('Single signals', [f"{gid('signal', gkey(g), g['text'], 1, g['at'], i, i + 1, g['w'])}{g['skill']} [{g['kinds']}] {hit(g)}"
                            for i, g in enumerate(single_order(x for x in groups if x['n'] < 2))], SINGLES)   # past the cap: open in the ledger, so in the next digest
    part('Closed by script (fixed later)', [f"{_s(k)}: {_cut(t)}" for t, k in settled.values()], 5)
    part('Retired lessons seen again (regression candidates)', back, 10)
    part(oc_t, oc, delta=True)
    part('Practice: candidates, probes, drift (no LLM; counts: the Upkeep line "practice")', prac[1] if len(prac) > 1 else [], 5, delta=True)
    part('Parity open cells (every gap without n/a, every fallback not accepted; a parity kitty closes them: supervise PARITY)', pn, delta=True)
    part('Settings lifecycle (delete: kitty applies in the retro; merge / inline: one batched decide ask to the owner)', sl, delta=True)
    part('Reference docs: stale citations (kitbag.py doc stale; fix the doc in the org repo)', rds, 20, delta=True)
    for i, r in enumerate(sa_rows):   # the ledger rows of the lines below
        gid('setting', sa_k(r), r['kind'] + ' ' + r['key'], 1, r['at'], i, 20)
    part(SETTINGS_AUDIT_T, sa_l, 20, delta=True)
    part('Guard blocks', [f"{gid('deny', k, s, n, a, i, 10, rank_weight(n, len(dag.get(k, ()))))}{n}x {s}" for i, (k, n, s, a) in enumerate(tally(deny, lambda x: adm.fault_norm(_s(x.get('why'))), lambda x: _cut(x.get('why'), 110)))], 10)
    part('Wasted round trips per agent (guard denies)', _s(supervise_resources.wasted_trips(deny, [], len(deny))).split(', ') if deny else [], 10)
    part('Script errors (crash or usage)', [f"{gid('error', k, s, n, a, i, 10)}{n}x {s}" for i, (k, n, s, a) in enumerate(tally(
        errs, lambda x: adm.fault_norm(f"{_s(x.get('script'))} {_s(x.get('verb'))}: {_s(x.get('error'))}"), lambda x: f"{_s(x.get('script'))} {_s(x.get('verb'))}: {err_tx(x)}"))], 10)
    part('Failed / stopped / waited / retried workflow steps by type (count · signature · step kinds · roles · repos · newest · one action)',
         [f"{gid('step', g['result'] + ' ' + g['sig'], g['sig'], g['n'], g.get('at', ''), i, 20, g.get('w')) if g['result'] != 'wait' else ''}{g['n']}x {g['result']} · {g['sig']} · {g['kinds']} · {g['roles']} · repo {g['repos']} · e.g. {g['example']} -> {g['action']}"
          for i, g in enumerate(fg)], 20)
    rows = ledger_merge(led, t0, dry_run)
    if not dry_run:
        close_known({ledger_id('signal', gkey(g)): g for g in groups}, rows)
    seen = {ledger_id(x['src'], x['key']) for x in led}
    part('Hit again after a verdict (regression candidates)', [f"[{i}] {rows[i]['sig']} (was {rows[i]['again']})" for i in sorted(seen) if rows[i].get('again') and rows[i].get('status') == 'open'], 10)
    part('Open groups from earlier digests (not judged yet; judge one by its id)',
         [f"[{r['id']}] {r['src']} {_s(r.get('n'))}x {r['sig']} (last {_s(r.get('last'))[:10]})" for r in sorted(rows.values(), key=lambda r: _s(r.get('last')), reverse=True)
          if r.get('status') == 'open' and r['id'] not in seen], 40)
    bk = {}
    for b in bld:
        bk.setdefault(_s(b.get('kind')), []).append(b)
    bl = []
    for kname, g in bk.items():
        q = sorted(_fl(x.get('sec')) for x in g)
        ws = [_fl(x.get('waitSec')) for x in g if x.get('waitSec') is not None]
        pk = [_fl(x.get('peakGB')) for x in g if x.get('peakGB') is not None]
        bl.append(f"{kname}: {len(g)}, {len([x for x in g if _s(x.get('code')) != '0'])} failed, p50 {_s(q[(len(q) - 1) // 2])} s, max {_s(q[-1])} s, wait max {_s(max(ws)) if ws else ''} s, peak max {_s(max(pk)) if pk else ''} GB")
    part('Builds per kind (gate)', bl)
    part('Local env failures', top(env_f, lambda x: f"{_s(x.get('event'))} {_s(x.get('env'))} {_s(x.get('service'))}".strip()), 8)
    from crafty.lib import process_gates
    part('Runs since', [f"{r.get('run')} ({osp.basename(_s(r.get('script')))}) spent {_int(r.get('spent'))} of {_int(r.get('cap'))}" for r in reversed(runs)]
         + [f"{r.get('run')} ({r.get('kind')}, {_s(r.get('agents'))} agent(s), no workflow) spent {_s(r.get('spend'))}" for r in reversed(b_runs)]
         + [f"QA {osp.basename(x)}{_s(process_gates.qa_run_gap(x))}" for x in reversed(qa)], 40)
    audit = _list(kit_admin.health_lines_audit())   # the audit lines only (area bossy)
    lint_l = f"lint (supervise sweep, {_s(uk.get('at'))}): {_cut(' | '.join(_list(uk.get('lint'))), 400)}" if uk else 'lint: not run yet (the supervise sweep runs it every lint.sweepHours)'
    try:
        stale = stale_line(stl, file[:-3] + '-stale.tsv', dry_run, py)
    except (OSError, ValueError, KeyError, TypeError) as ex:   # the digest still writes
        stale = [f'stale settings: skipped ({ex})']
    stale.append(f"settings audit: {sau['skip']}" if sau.get('skip') else f"settings audit: {' · '.join(f'{c} {n}' for c, n in (sau.get('counts') or {}).items())}, {len(_list(sau.get('found')))} finding(s)")
    part('Upkeep (no LLM)', [f"{s['step']}: {s['state']}{': ' + _cut(' | '.join(s['out']), 400) if s['out'] else ''}" for s in steps] + [lint_l] + audit + stale, delta=True)
    with open(file, 'w', encoding='utf-8', newline='') as fh:   # learny_route ranks it into the judge queue
        fh.write('\n'.join(d) + '\n')
    if not dry_run:   # every line of every section, for the next digest's delta and the judge's lookups
        jsonio.write_atomic(re.sub(r'\.md$', '.json', file), jsonio.compact({'at': _stamp(t0), 'sections': side}))
    stamped = not work and not dry_run and not failed
    if stamped:   # nothing to judge
        _capture(lambda: run_learny('done', at=_stamp(t0)))
    o = {'digest': file, 'at': _stamp(t0), 'work': work, 'minutes': util._num(mn), 'stamped': stamped, 'parity': [x.split(':')[0] for x in pn], 'pending': len(pend),
         'faults': sum(g['n'] for g in fg_own), 'settled': len(settled), 'sec': round((util.now() - t0).total_seconds(), 1), 'failed': [f"{x['step']} {_cut(' '.join(x['out']), 90)}" for x in failed],
         'behind': next((x for x in steps[0]['out'] if x.startswith('BEHIND')), ''),
         'ledger': ' · '.join(f"{sum(r.get('status') == k for r in rows.values())} {k}" for k in ('open', 'judged', 'fixed'))}
    if pf:   # -Detach reads it
        o.update(learny_route(prep_run, o, rows, dry_run))
        if not o['lines'] and not stamped and not dry_run and not failed:   # the script closed every group
            _capture(lambda: run_learny('done', at=_stamp(t0)))
            o['stamped'] = True
        jsonio.write_atomic(pf + '.json', jsonio.compact(o))
    if json_:
        print(jsonio.compact(o))
        return 0
    _out([f'DIGEST {file}', f"AT {o['at']}", f"WORK {work}{'; nothing to judge: last retro stamped' if stamped else ''}", f'MINUTES {_s(mn)}']
         + [f"  {x['step']} {x['state']} {_s(x['sec'])}s" for x in steps])
    return 0


def _capture(fn):
    """A verb body's printed lines (the ps1 captured a function's output)."""
    import contextlib, io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn()
    return [x for x in buf.getvalue().splitlines() if x]


def digest_part(title, lines, old=None, cap=30, file=''):
    """One digest section: its count, then only the lines the last judged digest did not show, at most cap, then
    '<n> more' naming the sidecar that holds every line; no lines: nothing."""
    if not lines:
        return []
    seen = set(old or [])
    ch = [x for x in lines if x not in seen]
    same = len(lines) - len(ch)
    more = [f"- {len(ch) - cap} more: {osp.basename(re.sub(r'\.md$', '.json', file)) or 'the sidecar'}"] if len(ch) > cap else []
    return ['', f"## {title} ({len(lines)}{f', {same} unchanged' if same else ''})"] + [f'- {x}' for x in ch[:cap]] + more


SETTINGS_AUDIT_T = 'Settings audit (weekly; each fix: `kitbag.py settings audit --dry-run`; board = kit-tuned key shown, new / moved = confirm its class, doc / doc-b = a person doc names a kit-tuned / an off-dashboard person key)'
def _drop_empty(kept):
    """Digest lines without the section headers (and the blank line before each) that no longer head a '- ' line."""
    return [x for j, x in enumerate(kept) if not (x.startswith('## ') and (j + 1 >= len(kept) or not kept[j + 1].startswith('- ')))
            and not (x == '' and j + 1 < len(kept) and kept[j + 1].startswith('## ') and (j + 2 >= len(kept) or not kept[j + 2].startswith('- ')))]


def route_queue(d, rows):
    """Digest lines -> the judge queue: a line whose group a verdict already covers (ledger judged or fixed, not hit again) drops;
    in each section the id lines go heaviest first (ledger w: hits x agents x runs), the other lines keep their order after them.
    -> (lines, dropped count)."""
    out, body, drop = [], [], 0

    def flush():
        key = lambda ix: (0, -_int((rows.get(ix[2]) or {}).get('w')), ix[0]) if ix[2] else (1, 0, ix[0])
        out.extend(x for _, x, _ in sorted(body, key=key))
        body.clear()
    for i, x in enumerate(d):
        m = re.match(r'- \[(g-[0-9a-f]{8})\] ', x)
        if m and (rows.get(m.group(1)) or {}).get('status') in ('judged', 'fixed'):
            drop += 1
            continue
        if x.startswith('- '):
            body.append((i, x, m.group(1) if m else ''))
            continue
        flush()
        out.append(x)
    flush()
    return _drop_empty(out), drop


QUEUE_SKIP = ('Closed by script', 'Pending notes', 'Practice', 'Parity', 'Wasted round trips', 'Runs since')   # sections with no verdict to give


def learny_route(run, o, rows, dry_run=False):
    """prep's last part (no LLM): proposed standing and practice rules -> the one batched owner ask (decide rules -Propose: one a day, at
    most 5); the digest's lines without a verdict -> <digest>-queue.md, heaviest first; a cut run's unlanded branch -> adopt. Note folding rides
    with a fix branch; learny.foldMin pending notes open one alone. -> {queue, lines, dropped, fold, ask, adopt}"""
    d, sec = [], ''
    for x in (jsonio.read_text(o['digest']) or '').splitlines():
        sec = x[3:] if x.startswith('## ') else sec
        if not sec.startswith(QUEUE_SKIP):
            d.append(x)
    d, drop = ([], 0) if o['stamped'] else route_queue(d, rows)
    n, q = len([x for x in d if x.startswith(('- [g-', '- cause '))]), o['digest'][:-3] + '-queue.md'   # builds, upkeep and outcome totals alone open no judge
    if n:
        with open(q, 'w', encoding='utf-8', newline='') as fh:
            fh.write('\n'.join(d) + '\n')
    old = open_run(run)
    adopt = {'run': old['run'], **{k: old['place'][k] for k in ('worktree', 'branch')}, 'items': old['owed'], 'why': _s(old['now'].get('why')),
             'findings': len(old['findings'])} if old else None
    if not dry_run:
        part_write(run, 'prep', q if n else o['digest'], adopts=old['run'] if old else '')
    return {'queue': q if n else '', 'lines': n, 'dropped': drop, 'fold': o['pending'] >= util.fparam('learny.foldMin'),
            'ask': '' if dry_run else ' '.join(_capture(lambda: standing_rules(propose=True))), 'adopt': adopt}


def last_digest_sections(folder, since):
    """Sections of the newest digest sidecar a retro judged (its at <= the last retro stamp): {title: [lines]}."""
    if since <= MIN:
        return {}
    for f in sorted(glob.glob(osp.join(glob.escape(folder), 'digest*.json')), key=osp.getmtime, reverse=True):
        j = jsonio.read_json(f)
        t = _at(j.get('at')) if isinstance(j, dict) else None
        if t and t <= since:
            return j.get('sections') or {}
    return {}


def _upkeep_file():
    return osp.join(paths.kit_path('retros', create=True), 'upkeep.json')


def upkeep_due():
    """'lint': the last upkeep is older than lint.sweepHours; 'pull': only its live-clone pull was held, retried each sweep; '' = none due
    (cleanup -IfDue and param learn keep their own sweep dues)."""
    uk = jsonio.read_json(_upkeep_file()) or {}
    t = _at(_s(uk.get('at')))
    return 'lint' if not t or (util.now() - t).total_seconds() / 3600 >= util.fparam('lint.sweepHours') else 'pull' if _behind(uk.get('live')) else ''


def _behind(live):
    """The live clone's pull is still open: held, or it failed."""
    return any(x in _s(live) for x in ('not pulled', 'pull failed', 'fetch failed'))


def upkeep_alarms():
    """WATCH lines from the upkeep file, read each sweep until clean: a failed live-clone pull, a kit lint that found problems or did not finish."""
    uk = jsonio.read_json(_upkeep_file()) or {}
    live = _s(uk.get('live'))
    out = [f'live clone: {live}'] if 'pull failed' in live or 'fetch failed' in live else []
    if uk.get('rc') is not None:
        said = next((_s(x) for x in uk.get('lint') or [] if str(x).startswith('kitbag lint:')), '')
        n = re.search(r'(\d+) problem', said)
        if not n:
            out.append(f"kitbag lint did not finish: exit {uk['rc']}")
        elif int(n[1]):
            out.append(said)
    return [f'WATCH background upkeep: {x}' for x in out]


def upkeep(dry_run=False, no_pull=False, pull_only=False):
    """`bossy.py upkeep [-NoPull | -PullOnly]`: the live clone's lag (pulled when no run is live; -NoPull: a stop) and kit lint ->
    <retros>/upkeep.json (learny prep reads both); it holds no lease or lane, so it runs while agents work (owner 2026-12-10)."""
    live = live_clone_lag('', dry_run, no_pull)
    if pull_only:   # the lint fields stay as the last full upkeep wrote them
        if not dry_run:
            jsonio.write_atomic(_upkeep_file(), jsonio.compact(dict(jsonio.read_json(_upkeep_file()) or {}, live=live)))
        _out([f'live clone: {live}'])
        return 0
    r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(paths.KITLIB, 'bossy', 'kitbag.py'), 'lint', '--warn', '--no-flow'], timeout=600)   # param-ok: hang bound
    l = ((r.out or '') + (r.err or '')).splitlines()
    o = {'at': _stamp(util.now()), 'rc': r.code, 'live': live, 'lint': [x for x in l if x.startswith('kitbag lint:')] + [x for x in l if not x.startswith('kitbag lint:')][:10]}
    if not dry_run:
        jsonio.write_atomic(_upkeep_file(), jsonio.compact(o))
    _out(o['lint'][:1] or [f'kitbag lint: exit {r.code}'])
    return 0


def live_clone_lag(run='', dry_run=False, paused=False):
    """Commits the live clone lags origin/main; pulled (fast-forward) when no stop holds it, no other run is live (launch.pullWhileLive: even then) and no tracked file changed."""
    kit = paths.KIT_DIR
    git = lambda *a, t=60: proc.run_exe('git', ['-C', kit, *a], timeout=t)   # param-ok: hang bound
    top = _s(git('rev-parse', '--show-toplevel').out).strip()
    if not top or osp.normcase(osp.abspath(top)) != osp.normcase(osp.abspath(kit)):   # a test kit inside the clone's runtime: never the parent repo
        return 'not a clone, lag unknown'
    if git('fetch', '-q', 'origin', 'main', t=120).code:
        return 'fetch failed, lag unknown'
    n = proc.behind(kit, 'origin/main', timeout=60)   # param-ok: hang bound
    if not n:
        return 'current' if n == 0 else 'lag unknown'
    live = [l for l in _json_files('launches', 'self-*.json', 48) if not l.get('completed') and _s(l.get('run')) != run and util.holder_alive(l) is True]
    why = ('dry run' if dry_run else 'a stop holds auto-fixes' if paused else f'{len(live)} other run(s) live' if live and not config.setting('launch.pullWhileLive', False)
           else 'tracked changes in the live clone' if _s(git('status', '--porcelain', '--untracked-files=no').out).strip() else '')
    if why:
        return f'BEHIND {n}: not pulled ({why})'
    r = git('pull', '-q', '--ff-only', t=120)
    return f'BEHIND {n}: pulled' if not r.code else f"BEHIND {n}: pull failed: {_cut(r.err or r.out, 120)}"


def step_deviations(runs, since=MIN):
    """Each deviation a workflow step reported (its schema's `deviations`, usage step `dev`) -> a friction signal (source workflow)."""
    return [{'skill': _s(s.get('role')) or 'agent', 'kind': 'friction', 'text': _s(d), 'ref': f"{_s(r.get('run'))}/{_s(s.get('label'))}", 'at': s.get('at'), 'source': 'workflow'}
            for r in runs or [] for s in r.get('steps') or [] if (_at(s.get('at')) or MIN) > since for d in _list(s.get('dev'))]


# ---- the issue ledger: one row per issue group across retros: open | judged (its retro + verdict) | fixed (its sha)
LEDGER_ID = r'\bg-[0-9a-f]{8}\b'
LEDGER_VERDICT = {'applied': 'applied', 'proposed': 'fix', 'rejected': 'reject'}   # retro.json list -> the verdict of a group it names


def ledger_id(src, key):
    return f"g-{paths.fnv(f'{src}|{key}')}"


def ledger_read():
    rows = {}
    f = paths.kit_path('retro-ledger')
    for r in jsonio.read_jsonl(f):
        if r.get('id'):
            rows[r['id']] = r
    return rows


def ledger_write(rows):
    """The ledger, rows not hit for logs.keepDays dropped; written only on a change (write_atomic)."""
    cut = _stamp(util.now() - datetime.timedelta(days=util.fparam('logs.keepDays')))
    jsonio.write_atomic(paths.kit_path('retro-ledger', create=True), ''.join(jsonio.compact(r) + '\n' for r in rows.values() if _s(r.get('last')) >= cut))


def ledger_merge(items, at, dry_run=False):
    """items [{src, key, sig, n, at}] -> each gets its ledger `id`; a new key opens a row, a judged or fixed one hit after its verdict
    (at: the newest hit, else the prep time) reopens (`again`: its old verdict) unless still_closed; n = the newest digest's count. -> the rows."""
    rows, t, todo = ledger_read(), _stamp(at), ' '.join(open_todos())
    for it in items:
        i = it['id'] = ledger_id(it['src'], it['key'])
        r = rows.get(i)
        if not r:
            rows[i] = {'id': i, 'src': it['src'], 'sig': _cut(it['sig'], 160), 'status': 'open', 'n': it['n'], 'w': it.get('w') or rank_weight(it['n']), 'first': t, 'last': t}
            continue
        hit_at = _at(it.get('at'))
        if r.get('status') != 'open' and not still_closed(r, it['n'], todo) and (_stamp(hit_at) if hit_at else t) > _s(r.get('judgedAt') or r.get('last')):
            r.update(status='open', again=_s(r.get('ref') or r.get('verdict')))
        r.update(n=it['n'], w=it.get('w') or rank_weight(it['n']), last=t)
    if not dry_run:
        ledger_write(rows)
    return rows


def open_todos():
    """The open items of the kitty to-do lists (<agents>/kitty/kit-*.md)."""
    td = osp.join(paths.kit_path('agents'), 'kitty')
    return [l.strip() for f in sorted(glob.glob(osp.join(glob.escape(td), 'kit-*.md'))) for l in (jsonio.read_text(f) or '').split('\n') if re.match(r'^\s*[-*] \[ \]', l)]


def still_closed(r, n, todo):
    """A judged group hit again needs no new judge: its to-do item is open, or it was rejected or noted and its hits have not doubled since
    (5 groups rejected as by design were judged again in learny-14, 15 and 16)."""
    return r.get('status') == 'judged' and (r['id'] in todo or r.get('verdict') != 'fix' and _int(n) < 2 * max(1, _int(r.get('jn') or r.get('n'))))


SINGLES = 100   # single signals one judge queue lists


def single_order(groups):
    """Single signals for the judge: what hurt first, then review catches, wins last; the newest first in each."""
    late = {'defect-missed': 1, 'false-positive': 1, 'win': 2}
    return sorted(sorted(groups, key=lambda g: _s(g['at']), reverse=True), key=lambda g: late.get(g['kinds'], 0))


def close_known(by_id, rows):
    """New groups no judge needs: a single win (a repeat reopens it), and one its closest lesson covers (that note bumped; a
    failure, or a note at 3 hits or more, stays queued: the lesson does not hold, a rule or a fix?). -> the count closed"""
    n = 0
    for i, g in by_id.items():
        m = re.match(r'\[([\w.-]+)\]', _s(g.get('lesson')))
        r = rows.get(i)
        if not r or r['status'] != 'open' or r.get('again'):
            continue
        v = ('applied', f'note {m.group(1)}') if m and 0 < notes.bump(m.group(1)) < 3 and 'failure' not in g['kinds'] else ('reject', 'a single win') if not m and g['n'] < 2 and g['kinds'] == 'win' else None
        if v:
            r.update(status='judged', verdict=v[0], ref=v[1], jn=g['n'], judgedAt=_stamp(util.now()))
            n += 1
    if n:
        ledger_write(rows)
    return n


def ledger_judge(file, retro, at):
    """`learny done -Judged <retro.json>`: each group id an applied / proposed / rejected entry names -> judged with that verdict;
    the rest stay open. -> the count marked."""
    j = jsonio.read_json(file)
    if not isinstance(j, dict):
        return 0
    rows, n, seen = ledger_read(), 0, set()
    for k, v in LEDGER_VERDICT.items():
        for e in _list(j.get(k)):
            for i in re.findall(LEDGER_ID, json.dumps(e)):
                if i in rows and i not in seen:   # the first verdict of one file wins: a later entry only refers to the group
                    seen.add(i)
                    if rows[i].get('status') == 'fixed' and _s(rows[i].get('judgedAt')) >= _stamp(at):
                        continue   # shipped after this prep
                    rows[i].pop('again', None)
                    rows[i].pop('ref', None)   # the newest verdict is what a later hit reports
                    rows[i].update(status='judged', retro=retro, verdict=v, judgedAt=_stamp(at), jn=rows[i].get('n'))
                    n += 1
    if n:
        ledger_write(rows)
    return n


def ledger_fix(gid, ref):
    """`learn -Fixed <g-id> -Ref <sha>`: that group fixed in kit; False = no such group."""
    rows = ledger_read()
    if gid not in rows:
        return False
    rows[gid].pop('again', None)
    rows[gid].update(status='fixed', ref=f'fixed {ref}', judgedAt=_stamp(util.now()))
    ledger_write(rows)
    return True


def regressions(new, sig):
    """New signals like a retired one and seen after it (its own pre-fix signal is no regression) -> digest lines."""
    retired = [{'skill': x.get('skill'), 'text': x.get('text'), 'words': word_set(x.get('text')), 'at': _at(x.get('at')) or MIN} for x in sig
               if x.get('kind') == 'retired' and not _s(x.get('ref')).startswith(('merged into', 'expired'))]   # a merge or expiry was no fix (notes.UPKEEP)
    reg_sim, back = util.fparam('similarity.wordOverlap', None, 'regression'), []
    for x in new:
        w = word_set(x.get('text'))
        r = next((r for r in retired if x.get('skill') in str(r['skill']).split(',') and r['at'] < (_at(x.get('at')) or MIN) and overlap(r['words'], w) >= reg_sim), None)
        if r:
            back.append(f"{x.get('skill')}: {_cut(x.get('text'), 100)} <- retired: {_cut(r['text'], 100)}")
    return back


def settled_signals(new, sig):
    """Signals no judge needs: their exact text fixed later (`learn -Fixed <text> -Ref`; a merge or expiry is no fix) -> {id(signal): (text, reference)}.
    A group on the to-do list keeps its g-id there (still_closed): alike words alone close nothing."""
    done = {_s(x.get('text')): (_at(x.get('at')) or MIN, _s(x.get('ref'))) for x in sig if x.get('kind') == 'retired' and not _s(x.get('ref')).startswith(('merged into', 'expired'))}
    out = {}
    for x in new:
        t = _s(x.get('text'))
        at, ref = done.get(t) or (MIN, '')
        if at > (_at(x.get('at')) or MIN):
            out[id(x)] = (t, ref)
    return out


def orphan_qa_items(hours=48):
    """Get-OrphanQaItems: QA run items with results but no finalize / held, not worked by a live launch or this session's board rows."""
    from bossy.lib import sessions
    live = set()
    for l in _json_files('launches'):
        if not l.get('completed') and util.holder_alive(l) is not False:
            rd = _s(l.get('runDir') or ((l.get('args') or {}).get('runDir') if isinstance(l.get('args'), dict) else ''))
            if rd:
                live.add(osp.basename(rd))
    rows, rh = None, util.fparam('board.rowHours')
    qd = paths.kit_path('qa-runs')
    cut = time.time() - hours * 3600
    out = []
    for name in sorted(os.listdir(qd)) if osp.isdir(qd) else []:
        dd = osp.join(qd, name)
        if not osp.isdir(dd) or osp.getmtime(dd) <= cut or name in live:
            continue
        codes, fails = [], []
        rj = jsonio.read_json(osp.join(dd, 'run.json')) or {}
        for it in _list(rj.get('items') if isinstance(rj, dict) else None):
            c = _s(it.get('code'))
            idir = osp.join(dd, c)
            if not c or not osp.exists(osp.join(idir, 'results.json')) or osp.exists(osp.join(idir, 'finalize.json')) or osp.exists(osp.join(idir, 'held.json')):
                continue
            codes.append(c)
            res = jsonio.read_json(osp.join(idir, 'results.json')) or {}
            if any(x.get('result') == 'FAIL' and not x.get('verify') for x in _list(res.get('checks'))):
                fails.append(c)
        if not codes:
            continue
        if rows is None:   # agents a live session runs without a workflow: its own = still worked; another's = owned there
            rows = [r for r in _json_files('board', '*.json', rh) if r.get('status') not in ('left', 'crashed') and r.get('run') and r.get('beat')
                    and _fresh(r['beat'], rh * 60) and util.holder_alive(r) is True]
        wk = [r for r in rows if _s(r.get('run')) in (name, _s(rj.get('name')))]
        if any(sessions.is_mine(r) for r in wk):
            continue
        out.append({'run': name, 'dir': dd, 'codes': codes, 'fails': fails, 'owner': sessions.session_label(wk[0]) if wk else None})
    return out


# ---- the run record: <retros>/<run>-state.json, each finished part written by the verb that did it (field names: the kit-wide work record)
SLICE = 30   # s a waiting verb keeps free under guard.fgTimeoutMaxSec


def state_file(run):
    return osp.join(paths.kit_path('retros', create=True), f'{run}-state.json')


def part_write(run, part='', key='', result=None, **fields):
    """fields and one finished part {part, proof, result, at} -> the run's record. -> the record"""
    f = state_file(run)
    with locks.locked(f):
        s = jsonio.read_json(f) or {'unit': f'{run}.learny', 'run': run, 'kind': 'retro', 'type': 'kitty', 'claim': {}, 'place': {}, 'now': {}, 'parts': [], 'findings': [], 'effects': [], 'owed': []}
        s.update(fields)
        if part:
            proof = {'kind': 'input' if part in ('prep', 'judge') else 'sha', 'key': key}
            s['parts'] = [p for p in s['parts'] if p['part'] != part] + [{'part': part, 'proof': proof, 'result': result, 'at': _stamp(util.now())}]
        jsonio.write_state(f, s)
    return s


def part_of(s, part):
    return next((p for p in s.get('parts') or [] if p.get('part') == part), None)


def ship_job(s):
    """The run's live ship job without a result yet (`now.sha`: only the job writes it), or None."""
    return None if (s.get('now') or {}).get('sha') else next((e for e in s.get('effects') or [] if e.get('key') == 'ship' and proc.pid_alive(e.get('pid'), e.get('start') or None)), None)


def _empty(s):
    """A run without a commit part whose worktree holds no commit and no edit."""
    git = lambda *a: _s(proc.run_exe('git', ['-C', s['place']['worktree'], *a], timeout=60).out).strip()   # param-ok: hang bound
    return not part_of(s, 'commit') and not git('status', '--porcelain') and git('rev-list', '--count', 'origin/main..HEAD') == '0'


def open_run(run):
    """The newest other run whose branch never landed (not boarded, or the train bounced it), its worktree still there and nothing at work on
    it: no ship job, an hour quiet, adopted by no other run at work."""
    d = paths.kit_path('retros', create=True)
    recs = [(jsonio.read_json(f) or {}, time.time() - osp.getmtime(f) <= 3600)   # param-ok: longer than any step between two writes
            for f in sorted(glob.glob(osp.join(glob.escape(d), '*-state.json')), key=osp.getmtime, reverse=True)]
    busy = {s.get('run') for s, fresh in recs if fresh or ship_job(s)}
    taken = {s.get('adopts') for s, _ in recs if s.get('run') in busy and s.get('run') != run}
    for s, _ in recs:
        pl, now = s.get('place') or {}, s.get('now') or {}
        if s.get('run') not in {run} | busy | taken and osp.isdir(_s(pl.get('worktree'))) and not _empty(s):
            why = bounced(pl['branch']) if now.get('next') == 'none' else _s(now.get('why'))
            if why is not None:
                return dict(s, now=dict(now, why=why))
    return None


def bounced(branch):
    """The train's why when its newest result for a branch is BOUNCED and it is not boarded again; else None."""
    from bossy.lib import land_train
    s = land_train.train_state()
    if branch in {e.get('branch') for e in s.get('boarded') or []}:
        return None
    x = next((x for t in reversed(s.get('trains') or []) for x in t.get('branches') or [] if x.get('branch') == branch), {})
    if not x:   # the train file keeps its last 20 trains, hours only: ask git
        root = land_train.main_root()
        h = _s(proc.run_exe('git', ['-C', root, 'rev-parse', '-q', '--verify', f'refs/heads/{branch}'], timeout=60).out).strip()   # param-ok: hang bound
        return 'BOUNCED (no train result kept)' if h and not land_train.on_main({'head': h}, root) else None
    return f"BOUNCED {_s(x.get('why'))}" if x.get('result') == 'BOUNCED' else None


def _head(wt):
    return _s(proc.run_exe('git', ['-C', wt, 'rev-parse', 'HEAD'], timeout=60).out).strip()   # param-ok: hang bound


def learny_part(run, part, wt, agent, session, items, file):
    """`learny part -Run <run> -Part commit -Dir <wt> -Agent <id> -Session <s> [-Items <to-do codes>]`: the clean HEAD is the run's commit (an
    adopted run's items join; its record closes). `-Part work`: the same flags right after `wt new`, so a cut run's edits are found again.
    `-Part review -File <json>`: {sha, findings} of the recorded commit, no other."""
    s = jsonio.read_json(state_file(run)) if run else None
    if not s or part not in ('work', 'commit', 'review'):
        print('usage: learny part -Run <run> -Part work | commit | review (after learny prep -Run <run>)')
        return 2
    if part == 'review':
        j, c = jsonio.read_json(file), part_of(s, 'commit')
        if not isinstance(j, dict) or not isinstance(j.get('findings'), list) or not c:
            print(f'REFUSED learny part review: {"no commit part" if not c else f"{file} holds no findings list"}')
            return 1
        sha, saw = c['proof']['key'], _s(j.get('sha'))
        if len(saw) < 7 or not sha.startswith(saw):
            print(f"REFUSED learny part review: it read {saw[:9] or 'no sha'}, the commit is {sha[:9]}: review that one")
            return 1
        part_write(run, 'review', sha, len(j['findings']), findings=[*(x for x in s['findings'] if x.get('sha') != sha and x.get('state') == 'open'),   # an earlier head's stay owed
                                                       *({'id': f'f{i + 1}', 'sha': sha, 'state': 'open', **x} for i, x in enumerate(j['findings']))])
        print(f"PART review {sha[:9]}: {len(j['findings'])} finding(s)")
        return 0
    git = lambda *a: _s(proc.run_exe('git', ['-C', wt, *a], timeout=60).out).strip()   # param-ok: hang bound
    sha, br = git('rev-parse', 'HEAD'), git('rev-parse', '--abbrev-ref', 'HEAD')
    why = ('-Dir, -Agent and -Session are needed' if not (wt and agent and session) else 'no kit/* branch' if not br.startswith('kit/') else 'a ship job tests this branch: learny ship until it ends' if ship_job(s)
           else '' if part == 'work' else 'uncommitted changes: crafty.py wt commit first' if git('status', '--porcelain', '-uno')
           else 'nothing ahead of origin/main' if git('rev-list', '--count', 'origin/main..HEAD') in ('', '0') else '')
    if why:
        print(f'REFUSED learny part {part}: {why}')
        return 1
    place = {'worktree': osp.abspath(wt), 'branch': br, 'base': 'origin/main'}
    if part == 'work':
        part_write(run, 'work', sha, br, claim={'n': 1, 'agent': agent, 'session': session}, place=place, now={'next': 'commit', 'why': 'cut before its commit'})
        print(f'PART work {br}')
        return 0
    old = jsonio.read_json(state_file(s['adopts'])) if s.get('adopts') else None
    owed = list(dict.fromkeys([x.strip() for x in items.split(',') if x.strip()] + s['owed'] + ((old or {}).get('owed') or [])))
    part_write(run, 'commit', sha, br, owed=owed, findings=s['findings'] or [x for x in (old or {}).get('findings') or [] if x.get('state') == 'open'], claim={'n': 1, 'agent': agent, 'session': session}, place=place,
               now={'next': 'review', 'why': ''}, effects=[])   # the old commit's job has its result
    if old:
        part_write(s['adopts'], now={'next': 'none', 'why': f'went on in {run}'}, owed=[], place={})
    print(f"PART commit {sha[:9]} {br}: {len(owed)} item(s)")
    return 0


def learny_done(at, judged, run, dry_run=False):
    """`learny done -At <time> [-Judged <retro.json>] [-Run <run>]`: the groups retro.json names are marked, each `proposed` entry becomes a to-do
    item <run>-p<n>, `rest: <why>` rejects the single signals it does not name; then the retro is stamped. A queue id without a verdict: listed,
    exit 1, no stamp. No retro.json: no stamp (its lines come back)."""
    t = _at(at)
    if not t:
        print('usage: learny done -At <time> [-Judged <retro.json>] [-Run <run>]')
        return 2
    if judged and not dry_run:
        j = jsonio.read_json(judged)
        if not isinstance(j, dict):
            print(f'last retro kept: {osp.basename(judged)} missing or not JSON')
            return 1
        run = run or osp.splitext(osp.basename(judged))[0]
        rows, q = ledger_read(), (part_of(jsonio.read_json(state_file(run)) or {}, 'prep') or {}).get('proof', {}).get('key', '')
        want = dict.fromkeys(re.findall(r'^- \[(g-[0-9a-f]{8})\]', jsonio.read_text(q) or '', re.M)) if q else {}
        named = set(re.findall(LEDGER_ID, json.dumps([j.get(k) for k in LEDGER_VERDICT])))
        left = [i for i in want if i not in named]
        rest = [i for i in left if j.get('rest') and i in rows and rows[i]['src'] == 'signal' and _int(rows[i].get('n')) < 2 and not rows[i].get('again')]
        if rest:
            j['rejected'] = _list(j.get('rejected')) + [{'signal': f"{len(rest)} single signal(s): {' '.join(f'[{i}]' for i in rest)}", 'why': _s(j.pop('rest'))}]
            jsonio.write_atomic(judged, json.dumps(j, ensure_ascii=False, indent=1) + '\n')
        for x in _todo_rows(run, _list(j.get('proposed'))):
            print(x)
        print(f'ledger: {ledger_judge(judged, run, t)} group(s) judged')
        if miss := [i for i in left if i not in rest]:
            print(f"NO VERDICT for {len(miss)} group(s): add each to {osp.basename(judged)}, then run this again: {' '.join(miss)}")
            return 1
        part_write(run, 'judge', q)
    if not dry_run:
        m = paths.kit_path('last-retro', create=True)
        jsonio.write_atomic(m, _stamp(t) + '\n')
    print(f"last retro = {t.astimezone().strftime('%Y-%m-%dT%H:%M:%S')}")
    return 0


def _todo(*a):
    """kitbag.py state todo in this process -> its line, or the reason it refused."""
    _fault_admin()   # kitbag on sys.path
    import kitbag
    try:
        return ' '.join(_capture(lambda: kitbag.todo_cmd(list(a))))
    except SystemExit as e:
        return _s(e).split('\n')[0]


def todo_file(code):
    return osp.join(paths.kit_path('agents', create=True), 'kitty', f"kit-{re.sub(r'-(p[0-9]+|[0-9a-f]{7}-f[0-9]+)$', '', code)}.md")


def _todo_rows(run, proposed):
    """Each fix verdict -> a to-do item <run>-p<n>; the same text again keeps its item, whatever the row order. -> the lines printed"""
    out, f = [], todo_file(f'{run}-p1')
    os.makedirs(osp.dirname(f), exist_ok=True)
    key = lambda d: ' '.join(re.sub(rf'[\[(]*{LEDGER_ID}[\])]*[,;]?', ' ', d).split())   # the text without its group ids
    rows = re.findall(rf'^- \[.\] ({re.escape(run)}-p[0-9]+) · ([^·\n]*) · ', jsonio.read_text(f) or '', re.M)
    have, last = {key(d): c for c, d in rows}, max([int(c.rsplit('-p', 1)[1]) for c, _ in rows] or [0])
    for e in proposed:
        tx = e if isinstance(e, dict) else {'proposal': e}
        ids = ' '.join(dict.fromkeys(re.findall(LEDGER_ID, json.dumps(e)))) or run
        desc = re.sub(r'\s*[·\s]\s*', ' ', f"{_s(tx.get('proposal'))}: {_s(tx.get('edit'))}").strip()
        k = key(desc)
        if k not in have:
            last += 1
            have[k] = f'{run}-p{last}'
            _todo('add', f, have[k], desc, ids)
        else:   # the same fix, maybe more groups named: its item takes them
            text = jsonio.read_text(f) or ''
            line = re.search(rf'^- \[.\] {re.escape(have[k])} · .*$', text, re.M).group(0)
            ids = ' '.join(dict.fromkeys(re.findall(LEDGER_ID, f'{line} {json.dumps(e)}'))) or run
            jsonio.write_atomic(f, text.replace(line, f'{line[:5]} {have[k]} · {desc} · {ids}', 1))
        code = have[k]
        out.append(f"TODO {code} {_cut(tx.get('proposal'), 80)}")
    return out


def learny_ship(run, worker=False):
    """`learny ship -Run <run>`: the reviewed branch's picked tests, then land board, in one background job that outlives the caller; prints its
    end (BOARDED: exit 0; RED or NOT READY: 1, fix, commit, `learny part -Part commit`, its review, again) or WAIT (3: run it again; the job boards alone)."""
    s = jsonio.read_json(state_file(run)) if run else None
    c, r = part_of(s or {}, 'commit'), part_of(s or {}, 'review')
    if not c:
        print('usage: learny ship -Run <run> (after learny part -Part commit)')
        return 2
    if not worker and s['now'].get('next') == 'none' and s['now'].get('sha') == c['proof']['key']:   # boarded; the train may have landed it and its worktree gone
        why = bounced(s['place']['branch'])
        if why is None:
            if any(f' {x} ' in f'{ln} ' for ln in open_todos() for x in s['owed']):   # the job died before its marks
                _ship_marks(s, c['proof']['key'])
            _owe_findings(s, c['proof']['key'])   # the job may have died with nothing else owed; a listed code is refused
            print(s['now']['why'])
            return 0
        with locks.locked(state_file(run) + '.start'):   # a second caller never wipes the job the first one started
            old, s = s['now'], jsonio.read_json(state_file(run)) or s
            if s['now'] == old:
                s = part_write(run, effects=[], now={'next': 'ship', 'why': why})   # bounced: tested and boarded again
    if not s['place'].get('worktree'):   # another run adopted the branch
        print(f"REFUSED learny ship: {_s(s['now'].get('why'))}: nothing left to ship here")
        return 1
    wt, head = s['place']['worktree'], _head(s['place']['worktree'])
    if not worker and c['proof']['key'] != head and ship_job(s):
        print('WAIT learny ship: HEAD moved under the running job, which ends NOT READY: run it again, then learny part -Part commit')
        return 3
    seen = r and r['proof']['key']   # as land finish: a review of the very sha that lands, nothing blocking open in it
    if why := 'HEAD is not the recorded commit: learny part -Part commit' if c['proof']['key'] != head else f"no review of {head[:9]} ({f'the last one read {seen[:9]}' if seen else 'none yet'}): learny part -Part review" if seen != head \
            else 'its review holds a blocking finding: fix it, learny part -Part commit, then a review of the fix' if any(x.get('severity') == 'blocking' and x.get('sha') == head for x in s['findings']) else '':
        print(f'REFUSED learny ship: {why}')
        return 1
    if worker:
        try:
            nxt, why = _ship_run(s, head)
        except Exception as e:   # its output goes nowhere: the record and a message say it
            nxt, why = 'fix', f'RED ship job crashed: {_cut(repr(e), 300)}'
        s = part_write(run, 'land' if nxt == 'none' else '', head, why, now={'next': nxt, 'why': why, 'sha': head})
        if nxt == 'none':
            _ship_marks(s, head)
        else:   # its caller may be gone
            proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(paths.KITLIB, 'bossy', 'bossy.py'), 'board', 'msg', '-From', s['claim']['agent'], '-To', 'coordinator', '-Kind', 'red',
                                             '-Text', f"learny {run}: {s['place']['branch']} is not boarded: {_cut(why, 300)}. Its ship step repairs it; ended: the next /learny goes on with it"], timeout=60)   # param-ok: hang bound
        return 0
    until = time.time() + util.fparam('guard.fgTimeoutMaxSec') - SLICE
    with locks.locked(state_file(run) + '.start'):   # one caller starts the job
        s = jsonio.read_json(state_file(run)) or s
        if not ship_job(s) and s['now'].get('sha') != head:
            part_write(run, now={'next': 'ship', 'why': ''})   # before the start: the job's own result is never overwritten
            pid = os_.start_detached(proc.python_exe(), ['-X', 'utf8', osp.join(paths.KITLIB, 'bossy', 'bossy.py'), 'learny', 'ship', '-Run', run, '-Worker'],
                                     stdout=subprocess.DEVNULL, breakaway=True)   # outlives its caller; a stdout: the pid is the job's own on POSIX too
            s = part_write(run, effects=[{'key': 'ship', 'state': 'intent', 'pid': pid, 'start': proc.pid_start(pid), 'at': _stamp(util.now())}])
    while s['now'].get('sha') != head and ship_job(s) and time.time() < until:
        time.sleep(2)   # poll-ok: a local file, bounded under the cap; param-ok: settle pause
        s = jsonio.read_json(state_file(run)) or s
    if s['now'].get('sha') != head:
        live = ship_job(s)
        part_write(run, at=_stamp(util.now()))   # the record stays fresh: no other run adopts it
        print('WAIT learny ship: tests or their queue still running; it boards alone when green' if live else 'RED learny ship: its job ended without a result: run it again')
        return 3 if live else 1
    print(s['now']['why'])
    if s['now']['next'] == 'none':
        return 0
    with locks.locked(state_file(run) + '.start'):
        if (jsonio.read_json(state_file(run)) or {}).get('now') == s['now']:   # read once: the next call tests again, also while the old job still sends its message
            part_write(run, effects=[], now={'next': 'ship', 'why': s['now']['why']})
    return 1


def _ship_run(s, sha):
    """The ship job: land finish's test run on the committed HEAD, then land board of that very commit. -> (none | fix, why)"""
    from bossy.lib import land_jobs as lj
    pl, cl = s['place'], s['claim']
    code, tx = lj._kit_tests({'dir': pl['worktree'], 'branch': pl['branch']})
    if code:
        return 'fix', f"RED kit_tests exit {code} on {sha[:9]}: {lj._lines(tx)} (log {lj.tests_log(pl['branch'])})"
    if _head(pl['worktree']) != sha:
        return 'fix', f'NOT READY HEAD moved from {sha[:9]} during the tests: learny part -Part commit, then learny ship'
    if why := lj.lt.board_session_refusal(cl['agent'], cl['session']):
        return 'fix', f'NOT READY {why}'
    out = _capture(lambda: lj.lt.land_board(cl['agent'], cl['session'], pl['worktree'], pl['branch'], [], False, sha=sha))
    line = next((x for x in out if x.startswith('LAND BOARDED')), '')   # also on a stopped train (exit 3)
    return ('none', line) if line else ('fix', f"NOT READY {lj.board_why(chr(10).join(out))}")


def _ship_marks(s, sha):
    """A boarded branch: its to-do items done, their groups fixed. `owed` stays in the record: a bounced branch boards again."""
    for code in s['owed']:
        m = re.search(rf'^- \[.\] {re.escape(code)} · .*$', jsonio.read_text(todo_file(code)) or '', re.M)
        for g in dict.fromkeys(re.findall(LEDGER_ID, m.group(0) if m else '')):
            ledger_fix(g, sha[:9])
        _todo('done', todo_file(code), code)
    _owe_findings(s, sha)
    from _kit import work
    from bossy.lib import board
    for e in board.rows():   # its judge and ship agents left with their unit open (the branch was not boarded yet): finished now
        if e.get('run') in (s['run'], s.get('adopts') or s['run']) and e.get('status') == 'left' and e.get('paused'):
            work.end(e, done=True)


def _owe_findings(s, sha):
    """The open should-fix findings of the boarded sha and of earlier heads -> to-do items; safe to repeat. The finding's sha is in the code: each review numbers from f1."""
    for x in s['findings']:   # boarded with them: only a blocking finding holds the ship, the rest is owed (learny-19 lost 2 should-fix)
        if x.get('state') == 'open' and x.get('severity') == 'should-fix':
            code = f"{s['run']}-{str(x.get('sha') or sha)[:7]}-{x['id']}"
            text = ' '.join(f"{x.get('file', '')}:{x.get('line', '')} {x.get('problem', '')} Fix: {x.get('fix', '')}".split()).replace('·', ';')
            _todo('add', todo_file(code), code, text, sha[:9])
