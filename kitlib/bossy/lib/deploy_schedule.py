"""deploy_schedule: bossy.py deploy schedule / watch (lib/deploys.py "schedule"). The deploy's shape (single | parallel | serial |
staggered | mixed) from p50 / p90 live-moment history (start to the deploy job done, never the whole pipeline; host + deploy-log timing), edges (role, deploys[].after, -After / -Strict, breaking
migrations), deploy.schedule limits; saved deploys/schedule-<env>.json; PATTERN: past producer / consumer start offsets vs the mode. watch: one bounded poll loop, returns on the deploy job's end: START · DONE · FAILED (dependents held) · WAIT · RUNNING / NO JOB (manual or absent job: returns, never the whole pipeline); pipeline + job ids.
Usage: from bossy.lib import deploy_schedule (deploys.deploy calls schedule / watch). Exit codes: 0 ok · 1 still running / REFUSED · 2 usage.
Sections: L15-106 timing · L109-205 shape · L208-268 migrations · L271-326 pattern · L329-479 schedule · L482-742 watch"""
import datetime, functools, glob, json, os.path as osp, re, sys, time

from _kit import cli, clock, config, host, jsonio, locks, log, params, paths
from bossy.lib import util
from bossy.lib.deploys import canon_mr

_ls = functools.partial(config.to_list, drop_blank=True)


# ---- timing: past runs of a deploy row
offset = util.parse_at   # a host or log time -> aware datetime; None when unreadable


def minutes(a, b):
    x, y = offset(a), offset(b)
    return round((y - x).total_seconds() / 60, 1) if x and y else None


def _iso(v):
    t = offset(v)
    return t.isoformat() if t else ''


def run_split(project, run, row):
    """Split a CI run into total (start -> the deploy job done = live; the whole pipeline when the row has no job or it is not green), pipeline, build (last non-deploy job before live) and deploy minutes."""
    pipe = minutes(run.get('created_at'), run.get('updated_at'))
    rx = str(config.setting('deploy.schedule.deployJobRx', '(?i)deploy|release|rollout'))
    try:
        got = host.invoke('ci.jobs', {'repo': project, 'id': run.get('id')})
        jobs, ok = [j for j in got or [] if j], got is not None   # None: not read, never cached as final
    except Exception:
        jobs, ok = [], False
    st, end = host.deploy_job(jobs, row.get('job'))
    late = [] if host.host_type() == 'github' else [j for j in jobs if (minutes(run.get('created_at'), j.get('created_at')) or 0) > 1 and (not end or str(j.get('created_at')) < str(end))]   # GitLab makes a run's jobs with the run
    again = int(run.get('run_attempt') or 1) > 1 or bool(late)   # a job played again: its hours since the first try are no deploy time
    t0 = min([str(j['created_at']) for j in late] or [str(run.get('run_started_at') or run.get('created_at') or '')]) if again else run.get('created_at')
    tot = minutes(t0, end) if st == 'success' and end else None
    tot = (minutes(t0, run.get('updated_at')) if again else pipe) if tot is None else tot
    stop = offset(end) if st == 'success' and end else None
    ends = sorted(t for t in (offset(j.get('finished_at')) for j in jobs if j.get('finished_at')
                              and (not host.job_like(j.get('name'), row.get('job')) if row.get('job') else not re.search(rx, f"{j.get('name')} {j.get('stage')}"))) if t and (not stop or t <= stop))
    b = minutes(run.get('created_at'), ends[-1]) if ends and len(jobs) > 1 and not again else None
    return {'at': _iso(run.get('created_at')), 'sha': str(run.get('sha') or ''), 'total': tot, 'live': st, 'pipeline': pipe, 'build': b, 'deploy': round(tot - b, 1) if b is not None and tot is not None else None,
            **({'again': True} if again else {}),
            **({'v': 3} if ok and (st == 'success' or host.ci_state(str(run.get('status'))) in ('success', 'failed', 'canceled')) else {})}   # v 3: total = live moment, a repeat marked (older cached rows: recomputed)


def history(repo, row, runs=None):
    """Fetch green deploy-branch CI runs from host (cached) merged with local timing records, newest first."""
    runs = runs or int(util.fparam('deploy.schedule.historyRuns'))
    out, seen = [], set()
    from pokey.lib import deployed
    if row.get('branch') and deployed.deploy_kind(row) in ('ci-job', 'branch-mr'):
        cf = osp.join(paths.kit_path('cache', create=True), 'deploy-timings.json')
        cache = jsonio.read_json(cf) if osp.exists(cf) else None
        cache = cache if isinstance(cache, dict) else {}
        p, was = host.host_project(repo, raw=True), dict(cache)
        try:
            want = ('success', 'failed', 'running') if row.get('job') else ('success',)   # a deploy job set: live never waits for e2e
            rs = [r for r in (host.invoke('ci.runs', {'repo': p, 'ref': row['branch'], 'per_page': 2 * runs}) or []) if r and host.ci_state(str(r.get('status'))) in want][:runs]
        except Exception:
            rs = []
        for r in rs:
            key = f"{repo}|{row['branch']}|{row.get('job')}|{r.get('id')}"
            if (cache.get(key) or {}).get('v') != 3:
                cache[key] = run_split(p, r, row)
            x = cache[key]
            if x.get('total') is not None and (not row.get('job') or x.get('live') == 'success'):
                if not x.get('again'):
                    out.append({**x, 'at': _iso(x.get('at')), 'src': 'host'})
                seen.add(str(x.get('sha')))
        if cache != was:
            keep = dict(sorted(cache.items(), key=lambda kv: offset(kv[1].get('at')) or clock.MIN, reverse=True)[:500])
            try:
                jsonio.write_atomic(cf, json.dumps(keep, separators=(',', ':')))
            except OSError:
                pass
    since = util.now() - datetime.timedelta(days=util.fparam('deploy.schedule.historyDays'))
    ci = deployed.deploy_kind(row) in ('ci-job', 'branch-mr')
    for t in log.read_log(['deploy-log'], since):   # a hand-marked finish times the person, not the deploy; no CI: only deploy run's own clock
        if t.get('measured') is False or (not ci and not t.get('measured')) or (ci and row.get('job') and t.get('live') != 'job'):   # a job row's old line timed the whole pipeline, not the live moment
            continue
        if t.get('event') == 'timing' and str(t.get('repo')) == repo and str(t.get('target')) == str(row.get('target')) and t.get('status') == 'success' and str(t.get('sha')) not in seen:
            out.append({'at': _iso(t.get('at')), 'sha': str(t.get('sha')), 'total': t.get('totalMin'), 'build': t.get('buildMin'), 'deploy': t.get('deployMin'), 'src': 'log'})
    out.sort(key=lambda x: offset(x['at']) or clock.MIN, reverse=True)
    return out[:runs]


def timing(repo, row, runs=None):
    """Compute p50, p90, and fastest duration stats from a row's deploy history (n=0 when none)."""
    h = history(repo, row, runs)

    def q(f, p):
        v = [float(x[f]) for x in h if x.get(f) is not None]
        return params.quantile(v, p) if v else None
    tot = [float(x['total']) for x in h if x.get('total') is not None]
    srcs = {}
    for x in h:
        srcs[x['src']] = srcs.get(x['src'], 0) + 1
    return {'n': len(tot), 'p50': q('total', 0.5), 'p90': q('total', 0.9), 'min': min(tot) if tot else None, 'build': q('build', 0.5), 'deploy': q('deploy', 0.5),
            'basis': f"{len(tot)} run(s): {', '.join(f'{v} {k}' for k, v in srcs.items())}" if tot else 'no history'}


# ---- shape: gates, predicted start / finish, stages
def shape(items, mode='auto', max_parallel=0, margin=2.0):
    """Annotate deploy schedule items in place with gates, predicted start, and expected finish times."""
    names = [i['name'] for i in items]
    by = {i['name']: i for i in items}
    why = []
    for i in items:
        i['strict'] = [x for x in i['strict'] if x in names and x != i['name']]
        if mode == 'parallel':
            why += [f"{i['name']} with {x} (mode parallel, {'migrations unknown' if 'unknown' in str((i.get('why') or {}).get(x, '')) else 'no breaking migration'}): "
                    f"a breaking contract or migration -> -Strict {i['name']}={x}" for x in i['after'] if x in names and x != i['name'] and x not in i['strict']]
        i['after'] = [] if mode == 'parallel' else [x for x in i['after'] if x in names and x != i['name'] and x not in i['strict']]
    order, left = [], list(items)
    while left:
        ln = {x['name'] for x in left}
        nx = next((c for c in left if not [d for d in c['after'] + c['strict'] if d in ln]), None)
        if not nx:
            nx = left[0]
            why.append(f"cycle among {', '.join(x['name'] for x in left)}: input order")
        order.append(nx)
        left.remove(nx)
    prev = None
    for i in order:
        i['gates'], s, unk = [], 0.0, False
        deps = [{'on': x, 'k': 'left'} for x in i['after']] + [{'on': x, 'k': 'strict'} for x in i['strict']]
        if mode == 'serial' and prev:   # serial order; a strict producer stays a gate (a skipped middle item never lifts it)
            deps = [{'on': prev['name'], 'k': 'strict' if prev['name'] in i['strict'] else 'live'}] + [{'on': x, 'k': 'strict'} for x in i['strict'] if x != prev['name']]
        for e in deps:
            d = by[e['on']]
            lead = round(i['p50'] - margin, 1) if e['k'] == 'left' and i['p50'] is not None else None
            span = d['p50']
            if e['k'] == 'left' and (lead is None or lead <= 0 or span is None):
                e['k'] = 'live'
            i['gates'].append({'on': e['on'], 'kind': e['k'], 'lead': lead if e['k'] == 'left' else None})
            if d.get('start') is None or d.get('finish') is None:
                unk = True
            else:   # strict waits for the producer's success, never its predicted clock
                s = max(s, max(d['start'], d['start'] + span - lead) if e['k'] == 'left' else d['finish'])
            reason = (i.get('why') or {}).get(e['on'])
            rs = f"{i['name']} after {e['on']}{f' ({reason})' if reason else ''}: "
            if e['k'] == 'live':
                txt = 'serial mode' if mode == 'serial' else 'no timing history: starts once it is live' if span is None or i['p50'] is None else 'starts once it is live'
            elif e['k'] == 'left':
                txt = f"starts when {e['on']} has <= {_f(lead)} min left (p50 {_f(d['p50'])} / {_f(i['p50'])}, margin {_f(margin)}): finishes at or just after it"
            else:
                txt = f"strict: starts only when {e['on']}'s deploy succeeded (its p50 {_f(d['p50'])} / p90 {_f(d['p90'])} only predicts): never live before it"
            why.append(rs + txt)
        for _ in range(len(items)):
            if unk:
                break
            on = [x for x in order if x is not i and x.get('start') is not None and (x.get('finish') is None or (x['start'] <= s and x['finish'] > s)) and order.index(x) < order.index(i)]
            lk = [x for x in on if i.get('lock') and x.get('lock') == i['lock']]
            full = max_parallel > 0 and len(on) >= max_parallel
            if not lk and not full:
                break
            bl = sorted(lk or on, key=lambda x: float('inf') if x.get('finish') is None else x['finish'])[0]
            hold_by = f"lock {i['lock']} (one at a time)" if lk else f'maxParallel {max_parallel}'
            why.append(f"{i['name']} waits for {bl['name']}: {hold_by}")
            if bl.get('finish') is None:
                unk = True
            else:
                s = bl['finish']
        dep_on = {e['on'] for e in deps}
        i['start'] = None if unk or [x for x in order if x is not i and x['name'] in dep_on and x.get('start') is None] else round(s, 1)
        i['finish'] = round(i['start'] + i['p50'], 1) if i['start'] is not None and i['p50'] is not None else None
        prev = i
    stages, end_at = [], -1.0
    for i in sorted(order, key=lambda x: (x.get('start') is None, x.get('start') or 0)):
        fe = float('inf') if i.get('finish') is None else i['finish']
        if i.get('start') is not None and stages and i['start'] < end_at:
            stages[-1].append(i['name'])
            end_at = max(end_at, fe)
        else:
            stages.append([i['name']])
            end_at = fe
    sh = ('single' if len(order) <= 1 else 'serial' if len(stages) == len(order) else 'parallel' if len(stages) == 1 and not [x for x in order if x.get('start') != 0]
          else 'staggered' if len(stages) == 1 else 'mixed')
    fin = [x.get('finish') for x in order]
    p50s = [x.get('p50') for x in order]
    return {'shape': sh, 'mode': mode, 'stages': stages, 'finish': max(fin) if None not in fin and fin else None,
            'serial': sum(p50s) if None not in p50s else None, 'why': why, 'items': order}


def gate_ok(gate, dep, now):
    """Check whether dependency deploy is live or finishes before predicted lead time (waiting past p90)."""
    if dep.get('status') in ('success', 'skipped'):
        return {'ok': True, 'text': f"{dep['name']} is {'live' if dep['status'] == 'success' else 'skipped'}"}
    if dep.get('status') != 'running' or gate['kind'] != 'left':   # strict (or an older plan's left90): its deploy job succeeded
        return {'ok': False, 'text': f"waits for {dep['name']} live ({dep.get('status')}){' (strict)' if gate['kind'] not in ('live', 'left') else ''}"}
    el = minutes(dep.get('startedAt'), now)
    span = dep.get('p50')
    if el is not None and span is not None and el > span:
        span = dep.get('p90')
    if el is None or span is None or el > span:
        return {'ok': False, 'text': f"REPLAN {dep['name']} runs {el} min, past its p90 {dep.get('p90')}: waits for it live"}
    rem = round(span - el, 1)
    return {'ok': rem <= gate['lead'], 'text': f"{dep['name']} has ~{rem} min left (start at <= {gate['lead']})"}


# ---- migrations: breaking | additive | '' between the deploy branch's tree and the source's
_BRK = (r"(?i)\b(dropColumn|dropTable|dropView|renameColumn|renameTable|renameView|modifyDataType|addNotNullConstraint|mergeColumns|dropPrimaryKey|"
        r"dropForeignKeyConstraint)\b|\bDROP\s+(TABLE|COLUMN|VIEW|FOREIGN|CONSTRAINT)\b|\bRENAME\s+(TABLE|COLUMN|TO)\b|\bRENAME\s+\w+\s+TO\b|"
        r"\bALTER\s+TABLE\b.*\b(DROP|MODIFY|CHANGE)\b|^\s*(MODIFY|CHANGE|RENAME|ALTER\s+COLUMN)\s+\S|^\s*DROP\s+(?!INDEX\b)\S|\bALTER\s+COLUMN\b.*\bTYPE\b|"
        r"\bSET\s+NOT\s+NULL\b|\bTRUNCATE\b|\bDELETE\s+FROM\b|^\s*<delete\b|^\s*-\s*delete:")


def migration_kind(checkout, branch, src):
    """Inspect MR files for migration tool changes -> {kind, files, hit, note}."""
    def res(k, f, h, n):
        return {'kind': k, 'files': list(f), 'hit': h, 'note': n}
    if not checkout or not branch or not src or not osp.exists(checkout):
        return res('', [], '', '')
    host.git_fetch(checkout, 30, [x for x in (branch, src[7:] if src.startswith('origin/') else '') if x])
    if not src.startswith('origin/') and util.git('cat-file', '-e', f'{src}^{{commit}}', cwd=checkout).code:
        return res('', [], '', f'pin {src} not in this checkout')
    rng = [f'origin/{branch}', src]
    path_rx = str(config.setting('deploy.schedule.migrationPathRx', r'(?i)(^|/)(db|migrations?|changelogs?)(/|\.|$)|changelog[^/]*\.(xml|ya?ml|sql|json)$'))
    r = util.git('-c', 'core.quotepath=off', 'diff', '--no-renames', '--name-only', '--diff-filter=AM', *rng, cwd=checkout)
    if r.code:
        return res('', [], '', f"git diff {' '.join(rng)} failed")
    r1 = util.git('-c', 'core.quotepath=off', 'diff', '--no-renames', '--name-only', '--diff-filter=AM', f'origin/{branch}...{src}', cwd=checkout)
    if r1.code:
        return res('', [], '', f'git diff origin/{branch}...{src} failed')
    src1 = r1.out.splitlines()
    fs = [f for f in r.out.splitlines() if re.search(path_rx, f) and not re.search(r'(^|/)U\d+[_.]', f) and f in src1]
    if not fs:
        return res('', [], '', '')
    unk = [f for f in fs if not re.search(r'\.(xml|ya?ml|sql|json)$', f)]
    if unk:
        return res('breaking', fs, f'{unk[0]} (not read: code)', '')
    brk = str(config.setting('deploy.schedule.breakingMigrationRx', _BRK))
    in_rb, rb_ind, hit = False, -1, ''
    got = [util.git('-c', 'core.quotepath=off', 'diff', '--no-renames', '-U0', *rng, '--', *fs[i:i + 100], cwd=checkout) for i in range(0, len(fs), 100)]   # Windows caps a command line
    for l in '\n'.join(g.out for g in got).splitlines():
        if l.startswith('+++ '):
            in_rb, rb_ind = False, -1
            continue
        if not l.startswith('+'):
            continue
        t = l[1:]
        ind = len(t) - len(t.lstrip())
        if rb_ind >= 0 and t.strip() and (ind < rb_ind or (ind == rb_ind and not t.lstrip().startswith('-'))):
            rb_ind = -1
        if re.match(r'^\s*-?\s*rollback:\s*$', t):
            rb_ind = ind
            continue
        if re.search(r'(?i)<rollback\b', t) and not re.search(r'(?i)</rollback>|/>\s*$', t):
            in_rb = True
            continue
        if in_rb:
            if re.search(r'(?i)</rollback>', t):
                in_rb = False
            continue
        if rb_ind >= 0 or re.match(r'^\s*--\s*rollback\b', t) or re.search(r'(?i)<rollback\b', t):
            continue
        if not hit and re.search(brk, t):
            hit = t.strip()
    if not hit and any(g.code for g in got):
        return res('', fs, '', f'git diff of {len(fs)} migration file(s) failed')
    return res('breaking' if hit else 'additive', fs, hit, '')


# ---- pattern: how a target's producer / consumer pipelines really started vs deploy.schedule.mode (the owner changes the rule)
EXPECT = {'parallel': 'together', 'auto': 'producer first', 'serial': 'producer first'}


def starts(repo, row, runs):
    """Start times of a row's recent deploy-branch pipelines, person- or kit-started (skipped and canceled ones left out)."""
    try:
        rs = host.invoke('ci.runs', {'repo': host.host_project(repo, raw=True), 'ref': row['branch'], 'per_page': runs}) or []
    except Exception:
        rs = []
    return [t for t in (offset(r.get('created_at')) for r in rs if r and host.ci_state(str(r.get('status'))) not in ('none', 'canceled')) if t]


def start_pattern(prod, cons, mode, window=None, together=None, least=3):
    """Pair consumer and producer starts one to one, nearest first, within <window> min (deploy.schedule.pairWindowMinutes: further apart = separate deploys;
    within deploy.schedule.togetherMinutes a person started them at once) -> offsets (consumer - producer), counts, seen vs the mode's expected."""
    window = util.fparam('deploy.schedule.pairWindowMinutes') if window is None else window
    together = util.fparam('deploy.schedule.togetherMinutes') if together is None else together
    offs, used_c, used_p = [], set(), set()
    for d, ci, pi in sorted((abs((c - p).total_seconds()), ci, pi) for ci, c in enumerate(cons) for pi, p in enumerate(prod)):
        if d <= window * 60 and ci not in used_c and pi not in used_p:
            used_c.add(ci)
            used_p.add(pi)
            offs.append(round((cons[ci] - prod[pi]).total_seconds() / 60, 1))
    n = {'together': len([o for o in offs if abs(o) <= together]), 'producer first': len([o for o in offs if o > together]), 'consumer first': len([o for o in offs if o < -together])}
    expect = EXPECT.get(mode, 'producer first')
    return {'offsets': offs, 'counts': n, 'alone': len(cons) - len(used_c) + len(prod) - len(used_p),
            'seen': max(n, key=n.get) if offs else '', 'expect': expect, 'state': 'too little data' if len(offs) < least else 'differs' if n[expect] * 2 < len(offs) else 'agrees'}


def pattern_lines(target, mode=''):
    """PATTERN lines of a target's producer -> consumer pairs (deploys[].after, repos[].role): its last historyRuns starts vs the mode."""
    return [p['line'] for p in patterns(target, mode)]


def patterns(target, mode=''):
    """Each producer -> consumer pair's start_pattern + mode + its PATTERN line (practice.probes reads the state)."""
    mode = mode or str(config.setting('deploy.schedule.mode', 'auto') or 'auto')
    rows = [(rp, d) for rp in config.repos() for d in _ls(rp.get('deploys')) if str(d.get('target')) == target and d.get('branch')]
    runs, out = 2 * int(util.fparam('deploy.schedule.historyRuns')), []
    pair_m, together_m = util.fparam('deploy.schedule.pairWindowMinutes'), util.fparam('deploy.schedule.togetherMinutes')
    for c, p in [(c, p) for c in rows for p in rows if c is not p and (p[0]['name'] in _ls(c[1].get('after')) or (c[0].get('role') == 'consumer' and p[0].get('role') == 'producer'))]:
        cn, pn = str(c[0]['name']), str(p[0]['name'])
        ps, cs = starts(pn, p[1], runs), starts(cn, c[1], runs)
        lo = max(min(ps), min(cs)) - datetime.timedelta(minutes=pair_m) if ps and cs else None   # the span both fetches cover
        r = start_pattern([x for x in ps if not lo or x >= lo], [x for x in cs if not lo or x >= lo], mode)
        if not r['offsets'] and not r['alone']:
            continue
        med = lambda xs: _f(params.quantile(xs, 0.5)) if xs else '?'
        k = r['counts']
        tail = {'differs': "DIFFERS from history: propose a rule change (bossy.py decide ask: deploy.schedule.mode); never changed silently",
                'agrees': 'agrees', 'too little data': 'too little data'}[r['state']]
        out.append(dict(r, mode=mode, line=f"PATTERN {target} {cn} vs {pn}: last {len(r['offsets'])} paired start(s): {k['together']} together (<= {util._num(together_m)} min), "
                        f"{k['producer first']} {pn} first (median +{med([o for o in r['offsets'] if o > together_m])} min), {k['consumer first']} {cn} first, {r['alone']} alone · "
                        f"mode {mode} expects {r['expect'].replace('producer', pn).replace('consumer', cn)}: {tail}"))
    return out


# ---- schedule: items of the envs -> the shape, saved for deploy watch
def _f(v):
    """A number as text: whole floats without '.0' (6.0 -> 6); None -> '?'."""
    return '?' if v is None else f'{v:g}' if isinstance(v, float) else str(v)


def manual_why(d):
    """Why only a person deploys this deploys[] row ('' = an agent can): its kind has no deploy verb, or it would only wait for a person."""
    from pokey.lib import deployed
    kd = deployed.deploy_kind(d)
    if kd in ('ci-job', 'branch-mr', 'tag') or ((d.get('command') or {}).get('deploy') and kd != 'command'):
        return ''
    if kd == 'manual' or (kd == 'awsStack' and not d.get('template')) or (kd == 'ssh' and not (d.get('ssh') or {}).get('deployCmd') and not d.get('branch')):
        return f"deploy kind {kd}{', no deploys[].template' if kd == 'awsStack' else ', no deploys[].ssh.deployCmd' if kd == 'ssh' else ''}"
    from _kit import adapters
    return '' if kd and adapters.has_cap('deploy-kind', kd, 'deploy') else f"deploy kind {kd or 'none'} has no deploy verb"


def up_to_date(rp, d):
    """Why a row has nothing to deploy ('' = it has or unknown): its deploy branch holds the source, or the source's newest commit
    is older than the row's last recorded deploy (kind lastDeploy, deploy-log timing success / record naming the repo)."""
    co, src, br = str(rp.get('checkout') or ''), str((_ls(d.get('from')) or [rp.get('target') or ''])[0]), str(d.get('branch') or '')
    if not co or not src or not osp.isdir(co):
        return ''
    from pokey.lib import deployed
    branchy = br and deployed.deploy_kind(d) in ('ci-job', 'branch-mr')
    if util.git('fetch', '-q', 'origin', src, *([br] if branchy else []), cwd=co).code:
        return ''   # a failed fetch never says up to date
    if branchy:
        r = util.git('rev-list', '--count', f'origin/{br}..origin/{src}', cwd=co)
        return f'origin/{br} already holds origin/{src}' if not r.code and r.out.strip() == '0' else ''
    r = util.git('log', '-1', '--format=%cI', f'origin/{src}', cwd=co)
    head = offset(r.out.strip()) if not r.code else None
    last = [offset(l.get('at')) for l in log.read_log(['deploy-log'], log.ALL) if l.get('target') == d.get('target') and (
        (l.get('event') == 'timing' and l.get('repo') == rp.get('name') and l.get('status') == 'success')
        or (l.get('event') == 'record' and any(canon_mr(util.mr_ref(m)).split('!')[0].split('/')[-1] == rp.get('name') for m in _ls(l.get('mrs')))))]
    try:
        ld = deployed.run_deploy_kind(d, 'lastDeploy', {'repo': host.host_project(rp['name'], raw=True), 'name': str(rp['name'])}) or {}
        last.append(offset(ld.get('at')) if isinstance(ld, dict) else None)
    except Exception:
        pass
    last = max([x for x in last if x], default=None)
    return f"no commits on {src} since its last deploy {last.astimezone().strftime('%Y-%m-%d %H:%M')}" if head and last and head <= last else ''


def schedule(envs, mrs, repo_names, after, strict, mode, decision, json_=False):
    """Compute and display scheduled deploy plan across target environments and waves."""
    mode = mode or str(config.setting('deploy.schedule.mode', 'auto') or 'auto')
    if mode not in ('auto', 'parallel', 'serial'):
        cli.stop(f'deploy schedule: mode {mode} unknown (auto | parallel | serial)')
    from bossy.lib.deploy_merge import deploy_word, pin_refusal
    from bossy.lib.deploy_supervise import auto_word
    sp, why = pin_refusal(decision, mrs, envs=[t for t in envs if decision or auto_word(t)])
    why = why or next((w for t in envs if decision or auto_word(t) for w in [deploy_word(t, decision)[1]] if w), '')   # no word at all: a plan only
    if why:
        print(f'REFUSED deploy schedule: {why}; nothing scheduled')
        return 1
    mr_of = {}
    for m in mrs:
        c = canon_mr(util.mr_ref(m))
        mr_of.setdefault(c.split('!')[0].split('/')[-1], []).append(c)
    want = list(dict.fromkeys(list(mr_of) + [host.repo_name(x) for x in repo_names]))
    edges = {}
    for v, k in [(x, 'after') for x in after] + [(x, 'strict') for x in strict]:
        c, _, p = str(v).partition('=')
        if not p:
            print(f'deploy schedule: -{k} takes <consumer>=<producer> ({v})')
            return 2
        edges[f'{host.repo_name(c)}|{host.repo_name(p)}'] = k
    items, left_out = [], []   # left out: manual (a person deploys it, it gates nothing) or up to date (nothing to deploy)
    from pokey.lib import deployed
    for rp in config.repos():
        if want and str(rp.get('name')) not in want:
            continue
        for d in [d for d in _ls(rp.get('deploys')) if str(d.get('target')) in envs]:
            nm = f"{rp['name']}@{d['target']}" if len(envs) > 1 else str(rp['name'])
            mw, uw = manual_why(d), '' if mr_of.get(str(rp['name'])) else up_to_date(rp, d)
            if mw or uw:
                left_out.append({'name': nm, 'target': str(d['target']), 'manual': not uw, 'why': uw or mw})
                continue
            t = timing(str(rp['name']), d)
            items.append({'name': nm, 'repo': str(rp['name']), 'target': str(d['target']),
                          'branch': str(d.get('branch') or ''), 'from': str((_ls(d.get('from')) or [rp.get('target') or ''])[0]), 'checkout': str(rp.get('checkout') or ''),
                          'kind': deployed.deploy_kind(d), 'role': str(rp.get('role') or ''), 'rowAfter': _ls(d.get('after')), 'lock': str(d.get('lock') or ''),
                          'mrs': mr_of.get(str(rp['name']), []), 'n': t['n'], 'p50': t['p50'], 'p90': t['p90'], 'min': t['min'], 'build': t['build'], 'deploy': t['deploy'],
                          'basis': t['basis'], 'job': str(d.get('job') or ''), 'after': [], 'strict': [], 'why': {}, 'status': 'pending'})
    lo_lines = [f"{'MANUAL, owner' if x['manual'] else 'UP-TO-DATE'} {x['name']} -> {x['target']}: {x['why']}"
                f"{'; a person deploys it, then deploy record; it gates no agent target' if x['manual'] else '; left out'}" for x in left_out]
    if not items:
        print('\n'.join(lo_lines + [f"REFUSED deploy schedule: nothing for an agent to deploy to {', '.join(envs)}{' for ' + ', '.join(want) if want else ''}; check repos[].deploys targets"]))
        return 1
    for i in items:
        for j in [j for j in items if j is not i and j['target'] == i['target']]:
            k = edges.get(f"{i['repo']}|{j['repo']}")
            if k == 'strict':
                i['strict'].append(j['name'])
                i['why'][j['name']] = '-Strict'
            elif k:
                i['after'].append(j['name'])
                i['why'][j['name']] = '-After'
            elif j['repo'] in i['rowAfter']:
                i['after'].append(j['name'])
                i['why'][j['name']] = 'deploys[].after'
            elif i['role'] == 'consumer' and j['role'] == 'producer':
                i['after'].append(j['name'])
                i['why'][j['name']] = 'repos[].role producer -> consumer'
    for j in [j for j in items if any(j['name'] in i['after'] for i in items)]:
        mk = migration_kind(j['checkout'], j['branch'], sp.get('commit') or (f"origin/{j['from']}" if j['from'] else ''))
        for i in [i for i in items if j['name'] in i['after']]:
            if mk['kind'] == 'breaking':
                i['after'] = [x for x in i['after'] if x != j['name']]
                i['strict'].append(j['name'])
                i['why'][j['name']] = f"breaking migration: {mk['hit']}"
            elif mk['kind']:
                i['why'][j['name']] = i['why'].get(j['name'], '') + f"; additive migrations ({len(mk['files'])} file(s)): not strict"
            elif mk['note']:
                i['why'][j['name']] = i['why'].get(j['name'], '') + f"; migrations unknown ({mk['note']}): -Strict when breaking"
    mp = int(util.fparam('deploy.schedule.maxParallel'))
    sh = shape(items, mode, mp, util.fparam('deploy.schedule.marginMinutes'))
    f = osp.join(paths.kit_path('deploys', create=True), f"schedule-{paths.slug('-'.join(envs))}.json")
    old = jsonio.read_json(f) if osp.exists(f) else None
    busy = [x['name'] for x in _ls((old or {}).get('items')) if x.get('status') == 'running']
    if busy:
        print(f"deploy schedule: {', '.join(busy)} still running in {osp.basename(f)}: deploy watch -Env {','.join(envs)} until they finish (a new schedule would drop their state)")
        return 1
    doc = {'envs': envs, 'at': paths.kit_stamp(), 'decision': decision, 'pin': str(sp.get('commit') or ''), 'maxParallel': mp, 'leftOut': left_out, **sh}
    jsonio.write_atomic(f, json.dumps(doc, separators=(',', ':'), default=str))
    if json_:
        print(json.dumps(doc, indent=2, default=str))
        return
    fin = f"+{_f(sh['finish'])} min" if sh['finish'] is not None else 'unknown (no history for a gated target)'
    sv = f" (serial +{_f(sh['serial'])}, saves {_f(round(sh['serial'] - sh['finish'], 1))})" if sh['serial'] is not None and sh['finish'] is not None and sh['serial'] > sh['finish'] else ''
    print(f"SHAPE {sh['shape']} (mode {mode}): {', then '.join(' + '.join(s) for s in sh['stages'])} · predicted finish {fin}{sv}")
    for i in sh['items']:
        g = [f"{x['on']} has <= {_f(x['lead'])} min left" if x['kind'] == 'left' else f"{x['on']} live{'' if x['kind'] == 'live' else ' (strict)'}" for x in i['gates']]
        st = 'now' if i['start'] == 0 and not g else f"+{_f(i['start'])}" if i['start'] is not None else 'on its gate'
        b = ''.join(busy_line(i, {})).lstrip('; ') if st == 'now' else ''
        st = 'when its host is free' if b.startswith('HOST BUSY') else st
        bd = f" (build {_f(i['build'])}, deploy {_f(i['deploy'])})" if i['build'] is not None else ''
        print(f"  {i['name']} -> {i['target']}: start {st} · finish {'+' + _f(i['finish']) if i['finish'] is not None else '?'} · p50 {_f(i['p50'])} / p90 {_f(i['p90'])} min{bd} · basis {i['basis']}"
              f"{' · gate: ' + ', '.join(g) if g else ''}{' · lock ' + i['lock'] if i['lock'] else ''}")
        if b:
            print(f'    {b}')
    for w in lo_lines:
        print(f'  {w}')
    for w in sh['why']:
        print(f'WHY  {w}')
    for t in envs:
        for w in pattern_lines(t, mode):
            print(w)
    print(f"Next: deploy each 'start now' target (deploy merge / deploy run), then bossy.py deploy watch -Env {','.join(envs)} -Started <name>=<merge sha>,.. in the background: one loop polls them all, prints START / DONE / FAILED / HOST BUSY and ends itself (schedule {osp.basename(f)})")


# ---- watch: the saved schedule's started pipelines polled in one bounded loop
def busy_line(i, seen):
    """(HOST BUSY line, '') while the item's host has live work, ('', note) when its busy check cannot say; asked again each deploy.restartRecheckSec."""
    from bossy.lib import deploys
    at, said = seen.get(i['name'], (0, ('', '')))
    if time.time() < at:
        return said
    d = next((x for x in _ls((config.repo_row(i['repo']) or {}).get('deploys')) if x.get('target') == i['target']), {})
    st, text = deploys.host_busy(d)
    at = time.time() + util.fparam('deploy.restartRecheckSec')
    said = (f"HOST BUSY {i['target']}, retry {time.strftime('%H:%M', time.localtime(at))}: live work on {d['ssh']['host']} ({text})" if st == 'busy' else '',
            f'; {text}: look at the host first (opsy step 3)' if st == 'unknown' else '')
    seen[i['name']] = (at, said)
    return said


def release(items, name):
    """The items held behind `name` (and behind them) wait again: its deploy turned out live."""
    by, free, done = {x.get('name'): x for x in items}, [name], []
    while free:
        n = free.pop()
        for x in items:
            gs = _ls(x.get('gates'))
            if x.get('status') == 'held' and any(g.get('on') == n for g in gs) and not any(
                    (by.get(g.get('on')) or {}).get('status') in ('failed', 'held') for g in gs):   # another failed producer still holds it
                x['status'] = 'pending'
                free.append(x.get('name'))
                done.append(x.get('name'))
    return done


def mark_run(target, repo, started, ok):
    """deploy run (no CI run to poll, e.g. ssh) finished: its open schedule items (or one watch closed from its branch pipeline) take the run's own start, end and result; watch records the timing."""
    def _at(p):   # the plan's own `at` (a touched old plan keeps its age); mtime only when it has none
        t = util.parse_at((jsonio.read_json(p) or {}).get('at'))
        return t.timestamp() if t else osp.getmtime(p)
    fs = sorted(glob.glob(osp.join(glob.escape(paths.kit_path('deploys', create=True)), 'schedule-*.json')), key=_at, reverse=True)
    t0 = util.parse_at(started)
    near = lambda i: bool(t0 and util.parse_at(i.get('finishedAt')) and abs((util.parse_at(i['finishedAt']) - t0).total_seconds()) < 6 * 3600)   # this run's pipeline row, never an old one
    for f in fs:   # one plan owns this run: a running item, else a pending one of the newest plan (an old plan never flips)
        with locks.locked(f):
            doc = jsonio.read_json(f) or {}
            its = [i for i in _ls(doc.get('items')) if i.get('target') == target and i.get('repo') == repo
                   and (i.get('status') == 'running' or (i.get('status') == 'pending' and f == fs[0]) or (i.get('byPipeline') and i.get('status') in ('success', 'failed') and near(i)))
                   and not (i.get('branch') and i.get('kind') in ('ci-job', 'branch-mr'))]
            for i in its:
                i.pop('byPipeline', None)
                i.update(status='success' if ok else 'failed', startedAt=started, finishedAt=paths.kit_stamp(), recorded=False, measured=True)
                if ok:   # its pipeline failed but the deploy is live: what it held waits again
                    release(_ls(doc.get('items')), i.get('name'))
            if its:
                jsonio.write_atomic(f, json.dumps(doc, separators=(',', ':'), default=str))
                return


def _ids(i):
    """', pipeline <id>, job <name> <ids>' of a polled item ('' before its pipeline shows): the ids opsy reports and a person opens."""
    if not i.get('pipeline'):
        return ''
    js = ', '.join(str(x) for x in _ls(i.get('jobIds')))
    return f", pipeline {i['pipeline']}" + (f", job {i['job']} {js or '(not seen)'}" if i.get('job') else '')


def watch(envs, started, finished, wait_minutes, json_=False, note=''):
    """Poll scheduled deploy targets until live or skipped (`-Finished <name>=skipped -Note <why>`)."""
    f = osp.join(paths.kit_path('deploys', create=True), f"schedule-{paths.slug('-'.join(envs))}.json")
    doc = jsonio.read_json(f) if osp.exists(f) else None
    if not doc:
        print(f"deploy watch: no schedule for {', '.join(envs)}: run bossy.py deploy schedule -Env {','.join(envs)} first")
        return 2
    by = {i['name']: i for i in doc['items']}
    ci = ('ci-job', 'branch-mr')
    polled = lambda i: bool(i.get('branch')) and (i.get('kind') in ci or bool(i.get('sha')))   # tidy-27: an ssh row merged to its branch: its pipeline
    again = set()   # items a new -Started sha restarted
    for v0, run_ in [(x, True) for x in started] + [(x, False) for x in finished]:
        n, _, v = str(v0).partition('=')
        tg = [x for x in doc['items'] if x.get('target') == n]   # tidy-27: the target name maps to its one schedule item
        i = by.get(n) or (tg[0] if len(tg) == 1 else None)
        if not i:
            names = ', '.join(f"{x['name']} ({x.get('target')})" for x in doc['items'])
            print(f"deploy watch: {n} is no schedule item or target with one item ({names})")
            return 2
        if run_ and not v.strip() and i.get('branch') and i.get('kind') in ci:
            print(f'deploy watch: -Started {n} needs =<merge sha> (a CI target is matched by its sha)')
            return 2
        if not run_ and v not in ('success', 'failed', 'skipped'):
            print(f'deploy watch: -Finished {n}={v}: use success, failed or skipped (-Note <why>)')
            return 2
        if v == 'skipped' and not run_ and not note.strip():
            print(f'deploy watch: -Finished {n}=skipped needs -Note <why> (recorded, never a deploy)')
            return 2
        if run_:
            was, v1 = i.get('status'), v.strip()
            same = bool(v1 and i.get('sha')) and (str(i['sha']).startswith(v1) or v1.startswith(str(i['sha'])))
            if was == 'pending' or (was != 'running' and not (same and was == 'success')) or (v1 and i.get('sha') and not same):   # a finished item restarts unless its sha ran (12-11: an old success kept)
                for k in ('run', 'recorded', 'finishedAt', 'measured', 'byPipeline', 'notLive', 'post', 'noJob', 'pipeline', 'jobIds'):
                    i.pop(k, None)
                i.update(status='running', sha=v, startedAt=paths.kit_stamp())
                if was != 'pending':
                    again.update([i['name']] + (release(doc['items'], i['name']) if was == 'failed' else []))   # what its failure held waits on the new run's gates
            elif i.get('status') == 'running' and v.strip() and not i.get('sha'):
                i['sha'] = v   # a merge sha given later: its branch pipeline is polled
        elif v == 'skipped':
            i.update(status='skipped', finishedAt=paths.kit_stamp(), skipReason=note, recorded=True)
            log.write_log('deploy-log', 'skip', {'target': i['target'], 'repo': i['repo'], 'reason': note})
        else:   # a hand mark: its clock is when someone typed it, never a timing sample
            i.update(status=v, finishedAt=paths.kit_stamp(), recorded=False, measured=False)
        if not run_ and v != 'failed':   # repaired by hand or left out: what its failure held waits again
            again.update(release(doc['items'], i['name']))
    out, end, bk, pz = [], time.time() + wait_minutes * 60, {}, ''

    def held(bad):
        for x in doc['items']:
            if x.get('status') == 'pending' and any(g['on'] == bad for g in x.get('gates') or []):
                x['status'] = 'held'
                out.append(f"HELD {x['name']}: its producer {bad} failed (never started past it)")
                held(x['name'])
    go, polls, looked = [], 0, {}
    from crafty.lib import process_gates
    from pokey.lib import deployed
    while polls == 0 or time.time() <= end:   # do-while: one poll even at -WaitMinutes 0
        polls += 1
        for i in [i for i in doc['items'] if i.get('status') == 'running' and polled(i)]:
            p = host.host_project(i['repo'], raw=True)
            try:
                rs = [r for r in (host.invoke('ci.runs', {'repo': p, 'ref': i['branch'], 'per_page': 10, **({'sha': i['sha']} if len(str(i.get('sha') or '')) == 40 else {})}, no_memo=True) or []) if r and (not i.get('sha') or str(r.get('sha')).startswith(str(i['sha'])))]
            except Exception:
                rs = []
            r = rs[0] if rs else None
            st, fin = host.ci_state(str(r.get('status'))) if r else 'pending', ''
            if r and str(r.get('id')) != str(i.get('pipeline')):
                i['pipeline'] = r.get('id')
                i.pop('jobIds', None)   # the old pipeline's
                print(f"watch {i['name']}: pipeline {r.get('id')} {r.get('web_url') or ''}".rstrip(), file=sys.stderr)
            if r and i.get('job'):   # live = the deploy job done: post-deploy test jobs (e2e) never gate DONE, verify or record
                try:
                    n = host._downs()
                    jobs = host.invoke('ci.jobs', {'repo': p, 'id': r.get('id')}, no_memo=True)
                    if jobs is None and host._downs() != n:   # lost on the network: asked again next poll
                        i.pop('noJob', None)
                        continue
                    jobs = jobs or []   # refused, or a CI without a job list: the pipeline and commit_live decide
                    js, fin = host.deploy_job(jobs, i['job'])
                except Exception:
                    jobs, js = [], 'none'
                mine = [j for j in jobs if isinstance(j, dict) and host.job_like(j.get('name'), i['job'])]
                i['jobIds'] = [j.get('id') for j in mine]
                manual = [j for j in mine if host.ci_word(str(j.get('status'))) == 'manual']
                if js == 'none' and st not in ('failed', 'canceled') and (manual or (jobs and not mine and st == 'success')):   # never timed by the post-deploy tests
                    seen = ', '.join(f"{j.get('id')} {j.get('status')}" for j in mine) or 'jobs: ' + ', '.join(str(j.get('name')) for j in jobs[:8] if isinstance(j, dict))
                    i['noJob'] = f"job {i['job']} {'not started' if mine else 'not in it'} ({seen})"
                    continue
                i.pop('noJob', None)
                if js in ('success', 'failed') and (js == 'success' or st not in ('success', 'failed', 'canceled')):
                    if st != 'success' and js == 'success':
                        i['post'] = st   # the rest of the pipeline: reported apart
                    st = js
            if st == 'success' and i.get('sha'):   # a green pipeline is no deploy: the target's own check must hold the commit (12-11: 3 false DONEs)
                lv, why = deployed.commit_live(i['repo'], i['target'], i['sha'])
                if lv not in ('DEPLOYED', 'CANNOT'):   # CANNOT: a kind with no commit check keeps its pipeline result
                    if i.get('notLive') != why:
                        print(f"watch {i['name']}: pipeline green, {str(i['sha'])[:8]} not live ({lv}: {why})", file=sys.stderr)
                    i['notLive'] = why
                    continue
                i.pop('notLive', None)
            if st in ('success', 'failed', 'canceled'):
                i.update(status='success' if st == 'success' else 'failed', finishedAt=_iso(fin or r.get('updated_at')), run=r, recorded=False,
                         **({} if i.get('kind') in ci else {'byPipeline': True}))   # an ssh row: its deploy run still sets the result
        for i in [i for i in doc['items'] if i.get('status') in ('success', 'failed') and i.get('recorded') is False]:
            sp = run_split(host.host_project(i['repo'], raw=True), i['run'], {'job': i.get('job')}) if i.get('run') else {'total': minutes(i.get('startedAt'), i.get('finishedAt'))}
            tot = sp['total'] if i.get('run') and sp.get('total') is not None else minutes(i.get('startedAt'), i.get('finishedAt'))
            ms = not sp.get('again') and (bool(i.get('run')) or i.get('measured') is not False)
            log.write_log('deploy-log', 'timing', {'target': i['target'], 'repo': i['repo'], 'sha': i.get('sha'), 'status': i['status'], 'startedAt': i.get('startedAt'),
                                                   'totalMin': tot, 'live': 'job' if not i.get('run') or sp.get('live') == 'success' else 'pipeline', 'buildMin': sp.get('build'), 'deployMin': sp.get('deploy'), 'predictedMin': i.get('p50'), 'p90Min': i.get('p90'), 'measured': ms})
            i['recorded'], i['actual'] = True, tot
            i.pop('run', None)
            if i['status'] == 'success' and tot is not None and ms:
                try:
                    params.add_obs('deploy.pipelineWaitMinutes', float(tot))
                    if i.get('p50') is not None:
                        params.add_obs('deploy.schedule.marginMinutes', max(0.0, float(tot) - float(i['p50'])))
                except Exception:
                    pass
            vs = (f"predicted {_f(i['p50'])}, p90 {_f(i['p90'])}: {'slower than p90' if tot > i['p90'] else 'faster' if tot < i['p50'] else 'on time'}"
                  if i.get('p50') is not None and i.get('p90') is not None and tot is not None else 'no prediction')
            ids = _ids(i)
            if i['status'] == 'success':
                out.append(f"DONE {i['name']} -> {i['target']} in {_f(tot)} min ({vs}{ids}): verify it now (opsy step 5){'; pipeline ' + str(i['post']) + ' after the deploy job: post-deploy tests reported apart, never waited' if i.get('post') else ''}; the others go on")
            else:
                what, busy = f"{f' after {_f(tot)} min' if tot else ''}{f' ({ids[2:]})' if ids else ''}", busy_line(i, looked)[0]
                out.append(f"{busy}; {i['name']} failed{what}: its job's log says it gave up on the busy host: run it again at that time, then deploy watch -Started {i['name']}=<sha>; "
                           "any other cause: opsy step 6 for this target only; the others go on" if busy else
                           f"FAILED {i['name']} -> {i['target']}{what}: opsy step 6 for this target only; the others go on")
                held(i['name'])
        run_l, go, held_up = [i for i in doc['items'] if i.get('status') == 'running'], [], {}
        for i in [i for i in doc['items'] if i.get('status') == 'pending']:
            res = [gate_ok(g, by[g['on']], util.now()) for g in i.get('gates') or []]
            lk = [x for x in run_l + go if i.get('lock') and x.get('lock') == i['lock']]
            full = (doc.get('maxParallel') or 0) > 0 and len(run_l) + len(go) >= doc['maxParallel']
            i['wait'] = '; '.join([r['text'] for r in res] + ([f"lock {i['lock']} held by {lk[0]['name']}"] if lk else []) + ([f"maxParallel {doc['maxParallel']}"] if full else []))
            if not [r for r in res if not r['ok']] and not lk and not full:
                busy, note = busy_line(i, looked)
                if busy:
                    held_up[i['name']] = busy
                else:
                    i['wait'] += note
                    go.append(i)
        pq = ' '.join(f"{x['name']} {x.get('status')}" for x in doc['items'])
        if pq != pz:
            print(f"watch {time.strftime('%H:%M:%S')} {pq}", file=sys.stderr)
            pz = pq
        live = [x for x in run_l if polled(x)]
        if go or out or time.time() > end or (live or not held_up) and all(x.get('noJob') for x in live):
            break
        process_gates.wait_backoff(bk, pq, 30, end)   # epoch seconds (a datetime crashed it: datetime minus float)
    for i in go:
        how = (f"merge -Repo {i['checkout']} -To {i['target']} -Mr{' -Commit ' + doc['pin'] if doc.get('pin') else ''}" if i.get('kind') in ci else f"run -To {i['target']} -Repo {i['repo']}")
        out.append(f"START {i['name']} -> {i['target']} now ({i.get('wait') or 'no gate'}): bossy.py deploy {how}{' -Mrs ' + ','.join(i['mrs']) if i.get('mrs') else ''}"
                   f"{' -Decision ' + doc['decision'] if doc.get('decision') else ''}; then deploy watch -Env {','.join(envs)} -Started {i['name']}=<merge sha>")
    for i in [i for i in doc['items'] if i.get('status') == 'pending' and i not in go]:
        out.append(f"{held_up[i['name']]}; {i['name']} not started: deploy watch again" if i['name'] in held_up else f"WAIT {i['name']}: {i.get('wait')}")
    for i in [i for i in doc['items'] if i.get('status') == 'running' and i.get('notLive')]:
        out.append(f"NOT LIVE {i['name']} -> {i['target']}: pipeline green, {str(i['sha'])[:8]} not deployed ({i['notLive']}): deploy watch again (same -Env)")
    for i in [i for i in doc['items'] if i.get('status') == 'running' and polled(i) and not i.get('notLive')]:
        out.append(f"NO JOB {i['name']} -> {i['target']}: pipeline {i.get('pipeline')}, {i['noJob']}: a person plays a manual job or fixes deploys[].job, then deploy watch again; "
                   f"deployed another way: deploy watch -Finished {i['name']}=success|failed" if i.get('noJob') else
                   f"RUNNING {i['name']} -> {i['target']}: {_ids(i)[2:] or 'no pipeline for ' + str(i.get('sha') or '')[:8] + ' yet'}: deploy watch again (same -Env)")
    for i in [i for i in doc['items'] if i.get('status') == 'running' and not polled(i)]:
        via = f"merged to {i['branch']}: deploy watch -Started {i['name']}=<merge sha> polls its pipeline; " if i.get('branch') else ''
        out.append(f"RUNNING {i['name']}: no CI run to poll ({i.get('kind')}): {via}bossy.py deploy run marks it done with its own clock; deployed another way: deploy watch -Finished {i['name']}=success|failed (no timing sample)")
    rank = {'pending': 0, 'running': 1, 'success': 2, 'failed': 2, 'held': 2, 'skipped': 2}
    with locks.locked(f):
        disk = jsonio.read_json(f) or {}
        for d in _ls(disk.get('items')):
            mine = by.get(d.get('name'))
            ran = d.get('measured') is True and not d.get('byPipeline') and bool(mine and mine.get('byPipeline'))   # deploy run's own result (mark_run) wins
            was = mine.get('status') if mine else None
            if mine and mine.get('name') in again:
                continue   # restarted here on a new sha (or freed by it): the old run's state on disk is no newer state
            if mine and (ran or rank.get(str(d.get('status')), 0) > rank.get(str(mine.get('status')), 0)):
                mine.update(d)
                if ran:
                    mine.pop('byPipeline', None)
                    if mine.get('status') == 'success' and was == 'failed':   # the live run frees what this watch held on its failed pipeline
                        fr = release(doc['items'], mine.get('name'))
                        out[:] = [l for l in out if not l.startswith((f"FAILED {mine['name']} ", f"HOST BUSY {mine['target']},") + tuple(f'HELD {x}:' for x in fr))]
                        out.append(f"DONE {mine['name']} -> {mine['target']}: its deploy run succeeded (its pipeline failed); {', '.join(fr) or 'nothing'} waits again")
        new = json.dumps(doc, separators=(',', ':'), default=str)
        if new != json.dumps(disk, separators=(',', ':'), default=str):   # write only on a real change (owner 12-09)
            jsonio.write_atomic(f, new)
    cnt = {}
    for x in doc['items']:
        cnt[x.get('status')] = cnt.get(x.get('status'), 0) + 1
    open_ = [x for x in doc['items'] if x.get('status') in ('pending', 'running')]
    if json_:
        print(json.dumps({'done': not open_, 'lines': out, 'items': [{'name': x['name'], 'status': x.get('status'), 'actual': x.get('actual'), 'p50': x.get('p50'), 'pipeline': x.get('pipeline'), 'jobIds': x.get('jobIds')} for x in doc['items']]}, separators=(',', ':')))
        return 1 if open_ else 0
    for l in out:
        print(l)
    print(f"watch: {', '.join(f'{v} {k}' for k, v in cnt.items())}{' · Next: act on the lines above, then deploy watch again (same -Env)' if open_ else ' · held: deploy the failed one again (-Started <name>=<sha>) or mark it -Finished <name>=success|skipped' if cnt.get('held') else ' · all finished'}")
    return 1 if open_ else 0
