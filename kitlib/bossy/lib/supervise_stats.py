"""Supervise stats: history metrics aggregated from kit logs:
the build gate per kind, lease waits per resource, CPU + RAM per lane process, disk writes per owner (flags + the daily budget),
test-run results, flags per hour, agent shell progress, the statistics reset (bossy.py stats), the PARITY next batch and FAULTS flags.
The HTML cards / drawer / popover renderers live in supervise_resources (`write_supervise_html`).
Usage: imported by bossy.lib.supervise (hooks supervise_flags_faults / _parity / _writes) and bossy.py (verb stats); no CLI of its own.
Exit codes: none (library); verb stats: 0 ok · 2 usage.
Sections: L24-128 helpers · L131-239 gate · L242-327 waits · L330-450 cpu · L453-1332 writes (owner 2026-11-18 ·
  L1335-1388 flags · L1391-1544 shells · L1547-1628 parity + faults · L1631-3546 cards · L3549-3831 page assets
"""
import datetime, html, itertools, json, os, re, sys, time
import os.path as osp

from _kit import config, fmt, jsonio, log, paths, proc
from _kit.clock import stored as stamp
from _kit.config import uniq as _uniq
from bossy.lib.util import fparam as param   # a numeric param (registry default, else default or 0)

IS_WIN = os.name == 'nt'
GB = 1024 ** 3
_D = datetime.datetime
_TD = datetime.timedelta


# ---- helpers: params, times, process snapshot
def dt(v):
    """A stored stamp / datetime -> naive local datetime, None when unparsable."""
    if v is None or v == '':
        return None
    if isinstance(v, _D):
        return v.astimezone().replace(tzinfo=None) if v.tzinfo else v
    try:
        d = _D.fromisoformat(str(v).strip().replace('Z', '+00:00'))
    except ValueError:
        return None
    return d.astimezone().replace(tzinfo=None) if d.tzinfo else d


def hour0(now):
    """The first of the 24 clock hours ending in now's hour."""
    return now.replace(minute=0, second=0, microsecond=0) - _TD(hours=23)   # param-ok: 24 hourly rows


def num(v, d=0.0):
    """Coerce a value to float, returning default `d` on conversion failure."""
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def mask(s):
    """Mask sensitive text before writing to logs or UI output."""
    return log.mask(s) if s else s


def split_hours(h0, s, e, add):
    """Split-KitHours: minutes of [s, e] spread over the 24 clock hours from h0 -> add(hour index, minutes)."""
    for hi in range(max(0, int((s - h0).total_seconds() // 3600)), min(23, int((e - h0).total_seconds() // 3600)) + 1):
        hs = h0 + _TD(hours=hi)
        ov = (min(e, hs + _TD(hours=1)) - max(s, hs)).total_seconds() / 60
        if ov > 0:
            add(hi, ov)


_SNAP = {'at': 0.0, 'rows': None}


def sweep_procs():
    """Return one process snapshot per sweep (_kit.os_.PROC_MEMO during a sweep, else 30 s cache): [{Id, ParentId, Name, CommandLine, Created, Cpu, WorkingSet}]."""
    from _kit import os_
    if os_.PROC_MEMO is None and _SNAP['rows'] is not None and time.time() - _SNAP['at'] < 30:
        return _SNAP['rows']
    rows = []
    try:
        for p in os_.sys_procs():
            rows.append({'Id': p['Id'], 'ParentId': p.get('ParentId') or 0, 'Name': (p.get('Name') or '').removesuffix('.exe'),
                         'CommandLine': p.get('CommandLine') or '', 'Created': p.get('Created'),
                         'Cpu': p.get('Cpu'), 'WorkingSet': int(p.get('WorkingSet') or 0)})
    except Exception:
        rows = []
    if os_.PROC_MEMO is None:
        _SNAP.update(at=time.time(), rows=rows)
    return rows


def agent_cli(p):
    """Return True if a process record is an agent CLI process (claude or node running claude-code)."""
    n, c = str(p.get('Name') or ''), str(p.get('CommandLine') or '')
    return bool(re.match(r'(?i)^claude(\.exe(\.old\.\d+\.\d+)?)?$', n) or (re.match(r'(?i)^node(\.exe)?$', n) and re.search(r'(?i)claude-code|@anthropic-ai[\\/]claude|[\\/]claude(\.exe|\.js|\.mjs)?(\s|"|$)', c)))   # ref-ok: the agent CLI's own file names


def stats_cutoff():
    """Return the statistics reset timestamp from usage.py, or datetime.min when unset."""
    try:
        from bossy.lib import usage
        return dt(usage.stats_cutoff()) or _D.min
    except Exception:
        return _D.min


def kit_dirs():
    c = config.conf()
    return [x for x in [c.kit] + list(c.worktree_roots or []) if x]


def cpu_groups():
    from bossy.lib import hooks
    return [g for g in hooks.run('cpu_groups') if isinstance(g, dict)]


def gate_ledger():
    """Return the build-gate ledger folder path."""
    try:
        from _kit import gate
        return gate.gate_ledger()
    except Exception:
        return paths.kit_path('build-gate')


def json_dir(d, skip=()):
    """Read all non-empty JSON object files in directory `d`, skipping filenames in `skip`."""
    out = []
    for f in sorted(os.listdir(d)) if osp.isdir(d) else []:
        if f.endswith('.json') and f not in skip:
            o = jsonio.read_json(osp.join(d, f))
            if o:
                out.append(o)
    return out


# ---- gate: the build gate per kind, 24 h
GATE_BUILTIN = [('maven test', '^maven-test$'), ('maven build', '^maven$'), ('web build', '^(web-build|rn-bundle)$'), ('typecheck / lint', '^(typecheck|tsc-lint)$'),
                ('js tests', '^(js-test|ng-test)$'), ('python', '^python$'), ('cypress / e2e', '^(e2e|cypress)$'), ('docker', '^docker$'),
                ('android', '^(android-build|android-test|gradle)$'), ('emulator', '^emulator$')]
_GATE_LABELS = []
SEAT_RX = r'(^|[\\/])qa-seats$'   # a QA seat lease goes through the gate ledger but is no build


def gate_group(kind, who):
    """Map a build kind to its gate card group via gate.labels or built-in presets."""
    if re.search('localenv-', who or '', re.I):
        return 'env deploy'
    if not _GATE_LABELS:
        gl = config.setting('gate.labels', None)
        _GATE_LABELS.extend([(k, str(v)) for k, v in (gl.items() if isinstance(gl, dict) else []) if not k.startswith('_') and v] + GATE_BUILTIN)
    for name, rx in _GATE_LABELS:
        if name and re.search(rx, kind or '', re.I):
            return name
    return (kind or '').strip() or 'other'


def builds_by_owner(ends):
    """Count today's completed builds per owner (excluding QA seats), sorted descending."""
    by = {}
    for x in ends:
        if not x or not x.get('owner') or re.search(SEAT_RX, str(x.get('project') or '')):
            continue
        r = by.setdefault(str(x['owner']), {'name': str(x['owner']), 'n': 0, 'min': 0.0, 'failed': 0})
        r['n'] += 1
        r['min'] += num(x.get('sec')) / 60
        if int(num(x.get('code'))):
            r['failed'] += 1
    rows = [{'name': r['name'], 'n': r['n'], 'min': round(r['min']), 'failed': r['failed']} for r in by.values()]
    return sorted(rows, key=lambda r: (-r['n'], -r['min']))


def gate_stats(now=None, resources=(), stats_from=None):
    """Compute gate group stats, hourly heatmap, lanes, emulators, and browsers."""
    now = now or _D.now()
    stats_from = stats_from or _D.min
    h0 = hour0(now)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    led = gate_ledger()

    def at(v):
        t = dt(v)
        return t if t and t >= stats_from else None
    run = [x for x in json_dir(led, ('history.json',)) if x.get('pid') and not re.search(SEAT_RX, str(x.get('dir') or '')) and proc.pid_alive(x['pid'], x.get('start') or None)]
    que = json_dir(osp.join(led, 'queue'))
    ends = [x for x in log.read_log(['builds'], h0) if x.get('event') == 'end' and not re.search(SEAT_RX, str(x.get('project') or '')) and at(x.get('at'))]
    g = {}

    def row(n):
        return g.setdefault(n, {'name': n, 'running': 0, 'queued': 0, 'done': 0, 'waits': [], 'ram': 0.0, 'peakGB': 0.0, 'minToday': 0.0, 'failed': 0, 'who': [],
                                'hours': [[0, 0.0, 0.0] for _ in range(24)]})

    def busy(r, s1, e1):
        def add(hi, ov):
            r['hours'][hi][1] += ov
        split_hours(h0, s1, e1, add)
    for x in ends:
        r = row(gate_group(str(x.get('kind') or ''), f"{x.get('owner') or ''} {x.get('project') or ''}"))
        e1 = at(x.get('at'))
        s1 = e1 - _TD(seconds=num(x.get('sec')))
        wm = num(x.get('waitSec')) / 60
        if e1 >= today:
            r['done'] += 1
            r['waits'].append(wm)
            r['minToday'] += num(x.get('sec')) / 60
            if int(num(x.get('code'))):
                r['failed'] += 1
            if x.get('owner') and str(x['owner']) not in r['who']:
                r['who'].append(str(x['owner']))
        busy(r, s1, e1)
        hi = int((e1 - h0).total_seconds() // 3600)
        if 0 <= hi <= 23:
            r['hours'][hi][0] += 1
            r['hours'][hi][2] = max(r['hours'][hi][2], wm)
    for x in log.read_log(['builds'], today):
        if x.get('event') == 'start' and not re.search(SEAT_RX, str(x.get('project') or '')) and at(x.get('at')):
            r = row(gate_group(str(x.get('kind') or ''), f"{x.get('owner') or ''} {x.get('project') or ''}"))
            r['peakGB'] = max(r['peakGB'], num(x.get('needGB')))
    for x in run:
        r = row(gate_group(str(x.get('kind') or ''), f"{x.get('owner') or ''} {x.get('dir') or ''}"))
        r['running'] += 1
        r['ram'] += num(x.get('need'))
        if x.get('owner') and str(x['owner']) not in r['who']:
            r['who'].append(str(x['owner']))
        s1 = dt(x.get('started'))
        if s1 and s1 < stats_from:
            s1 = stats_from   # a build running since before the reset: busy from the reset on
        if s1:
            busy(r, s1, now)
    for x in que:
        row(gate_group(str(x.get('kind') or ''), str(x.get('owner') or '')))['queued'] += 1
    rows = [{'name': r['name'], 'running': r['running'], 'queued': r['queued'], 'done': r['done'], 'ram': round(r['ram'], 1), 'peakGB': round(r['peakGB'], 1),
             'min': round(r['minToday']), 'failed': r['failed'], 'owners': list(r['who']),
             'waitAvg': round(sum(r['waits']) / len(r['waits']), 1) if r['waits'] else 0, 'waitMax': round(max(r['waits']), 1) if r['waits'] else 0,
             'hours': [[int(h[0]), round(h[1], 1), round(h[2], 1)] for h in r['hours']]} for r in g.values()]
    rows.sort(key=lambda r: -(r['running'] * 1000 + r['queued'] * 100 + r['done']))
    owners = builds_by_owner([x for x in ends if at(x.get('at')) >= today])
    sw = jsonio.read_json(osp.join(config.conf().kit, 'skills', 'phoney', 'swarm.config.json'), {}) or {}
    lanes = [x for x in (sw.get('lanes') or []) if isinstance(x, dict)]
    br = [r for r in resources if str(r.get('name') or '').startswith('browser ')]
    return {'h0': stamp(h0), 'running': len(run), 'queued': len(que), 'today': int(sum(r['done'] for r in rows)), 'waitMax': float(max([r['waitMax'] for r in rows] + [0])),
            'ram': round(sum(num(x.get('need')) for x in run), 1), 'rows': rows, 'owners': owners,
            'lanes': len(lanes), 'leased': sum(1 for x in lanes if x.get('name') and osp.exists(osp.join(paths.kit_path('phones'), f"{x['name']}.json"))),
            'emulators': sum(1 for r in resources if str(r.get('name') or '').startswith('phone ')),
            'browsers': len(br), 'browserGB': round(sum(num(r.get('gb')) for r in br), 1)}


# ---- waits: minutes agents waited for a lease, per resource and clock hour (24 h); waits under 30 s are no wait
def _grep_json(file, pat, h0):
    """The lines of file holding pat, parsed, at >= h0 (only the lines that matter are parsed)."""
    out = []
    if not osp.isfile(file):
        return out
    with open(file, encoding='utf-8', errors='replace') as fh:
        for ln in fh:
            if pat not in ln:
                continue
            try:
                o = json.loads(ln)
            except ValueError:
                continue
            t = dt(o.get('at'))
            if t and t >= h0:
                out.append(o)
    return out


def lease_waits(now=None, stats_from=None):
    """Aggregate resource lease waits across the last 24 hours plus currently open waits."""
    now = now or _D.now()
    stats_from = stats_from or _D.min
    h0 = hour0(now)
    rows = {}

    def add(res, s, e, who):
        s, e = dt(s), dt(e)
        if s is None or e is None:
            return
        if s < stats_from:
            s = stats_from
        if (e - s).total_seconds() / 60 < 0.5 or e < h0:
            return
        r = rows.setdefault(res, {'name': res, 'n': 0, 'min': 0.0, 'max': 0.0, 'hours': [[0, 0.0, 0.0, ''] for _ in range(24)]})
        wm = (e - s).total_seconds() / 60
        r['n'] += 1
        r['min'] += wm
        r['max'] = max(r['max'], wm)

        def addh(hi, ov):
            r['hours'][hi][1] += ov
        split_hours(h0, s, e, addh)
        c = r['hours'][min(23, int((e - h0).total_seconds() // 3600))]
        c[0] += 1
        c[2] = max(c[2], wm)
        if who and f', {who},' not in f', {c[3]},':
            c[3] = ', '.join(x for x in (c[3], who) if x)
    days = sorted({h0.date(), now.date()})
    for x in _grep_json(log.log_file('leases'), '"event":"acquire"', h0):
        if not x.get('since') or str(x.get('kind')) in ('build', 'env', 'env-layer'):
            continue
        k = str(x.get('kind') or '')
        nm = 'browser seats' if k == 'tab' else f"phone {x.get('name')}" if k == 'lane' else f"{k} {x.get('name')}"
        add(nm, x.get('since'), x.get('at'), str(x.get('agent') or ''))
    for d in days:
        ad = osp.join(paths.kit_path('audit'), d.isoformat())
        for x in _grep_json(osp.join(ad, 'builds.jsonl'), '"event":"start"', h0):
            if num(x.get('waitSec')) >= 30:
                add('build gate', dt(x['at']) - _TD(seconds=num(x.get('waitSec'))), x['at'], str(x.get('owner') or ''))
        for x in _grep_json(osp.join(ad, 'env.jsonl'), '"event":"lease-wait"', h0):
            for sv in (x.get('services') or []):
                add(f"{x.get('env')} · {sv}", dt(x['at']) - _TD(minutes=num(x.get('min'))), x['at'], f"train ({', '.join(str(h) for h in (x.get('holders') or []))})")
    for q in json_dir(osp.join(gate_ledger(), 'queue')):   # still waiting: up to now
        if q.get('since') and proc.pid_alive(q.get('pid'), q.get('start') or None):
            add('build gate', q['since'], now, str(q.get('owner') or ''))
    try:
        from _kit import gate
        for w in (gate.lock_state() or {}).get('waiting') or []:
            if w.get('at'):
                add(f"lock {w.get('lock')}", w['at'], now, str(w.get('holder') or ''))
    except Exception:
        pass
    wd = osp.join(paths.kit_path('phones'), 'wait')
    fresh = param('supervise.waitFreshMinutes')
    for f in sorted(os.listdir(wd)) if osp.isdir(wd) else []:
        fp = osp.join(wd, f)
        if not f.endswith('.json') or (now - _D.fromtimestamp(osp.getmtime(fp))).total_seconds() / 60 >= fresh:
            continue
        w = jsonio.read_json(fp)
        if isinstance(w, dict):
            add(f"phone {w.get('lane') or 'any lane'}", w.get('since'), now, str(w.get('agent') or ''))
    out = [{'name': r['name'], 'n': r['n'], 'min': round(r['min'], 1), 'max': round(r['max'], 1),
            'hours': [[int(h[0]), round(h[1], 1), round(h[2], 1), str(h[3])] for h in r['hours']]} for r in sorted(rows.values(), key=lambda r: -r['min'])]
    return {'h0': stamp(h0), 'rows': out}


# ---- cpu: CPU % per lane process tree, agent sessions, kit scripts and the top other processes, from one snapshot per sweep
def update_cpu_stats(prior, now=None, shells=(), resources=(), dirs=None):
    """Compute a CPU sample `{at, s, all, g, m, top, o, u?}` per sweep against the prior snapshot (60 s..2 h apart; 24 h retained)."""
    now = dt(now) or _D.now()   # naive local like the stamps and process starts (the sweep passes an aware time)
    prior = prior if isinstance(prior, dict) else {}
    dirs = kit_dirs() if dirs is None else dirs
    all0 = [p for p in sweep_procs() if p.get('Cpu') is not None]
    idle = next((p for p in all0 if p['Id'] == 0 or re.match(r'^(System )?Idle', p['Name'])), None)
    procs = [p for p in all0 if p['Id'] > 0 and not re.match(r'^(System )?Idle', p['Name'])]
    if not procs:
        return prior   # no CPU seconds on this platform

    def key(p):
        return f"{p['Id']}|{int(p['Created'].timestamp() * 1e7) if p.get('Created') else ''}"
    acc = {key(p): round(p['Cpu'], 1) for p in procs if p['Cpu'] >= 1}
    if idle:
        acc['idle'] = float(idle['Cpu'])
    samples = [s for s in (prior.get('samples') or []) if s and dt(s.get('at')) and now - _TD(days=1) <= dt(s['at']) < now]
    prev_at = dt(prior.get('at'))
    span = (now - prev_at).total_seconds() if prev_at else 0
    groups = cpu_groups()   # pid 0: configured, not running
    svc = [str(g['name']) for g in groups if g.get('name')]
    groups += [{'name': str(r['name']), 'pid': [int(p) for p in _list(r.get('pid')) if int(num(p)) > 0]} for r in resources
               if r and r.get('name') and any(int(num(p)) > 0 for p in _list(r.get('pid'))) and str(r['name']) not in svc]
    if 60 <= span <= 7200:   # an older snapshot gives a long average: no sample
        cores = max(1, os.cpu_count() or 1)
        pa = prior.get('acc') or {}
        pct, by_id, kids = {}, {}, {}
        for p in procs:
            by_id[p['Id']] = p
            kids.setdefault(p['ParentId'], []).append(p['Id'])
            was = pa.get(key(p))
            base = float(was) if was is not None else 0.0 if p.get('Created') and prev_at and p['Created'] > prev_at else None
            if base is not None:
                v = 100 * (p['Cpu'] - base) / span / cores
                if v > 0.05:
                    pct[p['Id']] = v

        def tree(i0):
            seen, todo = set(), [i0]
            while todo:
                i = todo.pop(0)
                if i in seen or i not in by_id:
                    continue
                seen.add(i)
                todo += [c for c in kids.get(i, []) if c != i]
            return seen
        in_g, g, m = set(), {}, {}
        for gr in (x for x in groups if x.get('name') and x.get('pid')):
            ids = set()
            for gp in _list(gr['pid']):
                ids |= tree(int(num(gp)))
            in_g |= ids
            g[str(gr['name'])] = round(sum(pct.get(i, 0) for i in ids), 1)
            m[str(gr['name'])] = round(sum(num(by_id[i].get('WorkingSet')) for i in ids) / GB, 2)
        sh = {int(s['pid']): str(s.get('owner') or '') for s in shells if s.get('pid')}
        kd = [str(d).replace('/', '\\').rstrip('\\') + '\\' for d in dirs if d]

        def cls(i):
            kit = False
            for _ in range(16):
                if i not in by_id:
                    break
                q = by_id[i]
                if i in sh or agent_cli(q):
                    return 'agent sessions'
                if not kit:
                    qc = str(q.get('CommandLine') or '').replace('/', '\\').lower()
                    kit = any(k.lower() in qc for k in kd)
                up = by_id.get(q['ParentId'])
                if not up or up['Id'] == i or (up.get('Created') and q.get('Created') and up['Created'] > q['Created']):
                    break   # a reused parent id starts after its child
                i = up['Id']
            return 'kit scripts' if kit else ''
        oth, ks, km = 0.0, {}, {}
        for p in procs:
            if p['Id'] in in_g:
                continue
            c1 = cls(p['Id'])
            if c1:
                in_g.add(p['Id'])
                ks[c1] = ks.get(c1, 0.0) + pct.get(p['Id'], 0.0)
                km[c1] = km.get(c1, 0.0) + num(p.get('WorkingSet')) / GB
            else:
                oth += pct.get(p['Id'], 0.0)
        for c1 in ('agent sessions', 'kit scripts'):
            if c1 in ks:
                g[c1], m[c1] = round(ks[c1], 1), round(km[c1], 2)
        top_pct = param('supervise.topProcPct')

        def owner(i):
            for _ in range(12):
                if i not in by_id:
                    break
                if sh.get(i):
                    return sh[i]
                i = by_id[i]['ParentId']
            return ''

        def cmd(p):
            if not p.get('CommandLine'):
                return ''
            return mask(re.sub(r'\s+', ' ', p['CommandLine']))[:160]
        others = sorted((i for i in pct if i not in in_g), key=lambda i: -pct[i])
        top = [{'n': by_id[i]['Name'], 'pid': i, 'p': round(pct[i], 1), 'o': owner(i), 'c': cmd(by_id[i])} for i in others if pct[i] >= top_pct][:5]
        tot = sum(pct.values())
        if idle and pa.get('idle') is not None and idle['Cpu'] >= num(pa['idle']):
            al = max(0.0, min(100.0, 100 - 100 * (idle['Cpu'] - num(pa['idle'])) / span / cores))
        else:
            al = tot   # an idle counter that fell (reboot, resume): the sum
        if not top:   # no process over the bar: the biggest other one from 1%, so an hour's tooltip names something
            top = [{'n': by_id[i]['Name'], 'pid': i, 'p': round(pct[i], 1), 'o': '', 'c': ''} for i in others if pct[i] >= min(1.0, top_pct)][:1]
        smp = {'at': stamp(now), 's': int(span), 'all': round(al, 1), 'g': g, 'm': m, 'top': top, 'o': round(oth, 1)}
        if idle and pa.get('idle') is not None:
            smp['u'] = round(max(0.0, al - tot), 1)
        samples.append(smp)
    return {'at': stamp(now), 'acc': acc, 'samples': samples, 'svc': list(dict.fromkeys(svc))}


def _list(v):
    return [] if v is None else list(v) if isinstance(v, (list, tuple, set)) else [v]


# ---- writes (owner 2026-11-18: no work that writes huge data): bytes written per process since the last beat, per owner over the
# last hour; est. = the process's share of all process I/O x the disks' real writes; a tracer (writes.tracer) replaces every estimate
def write_procs():
    """Return sweep processes augmented with cumulative write bytes (Windows only)."""
    if not IS_WIN:
        return []
    try:
        import psutil
    except ImportError:
        return []
    out = []
    for p in sweep_procs():
        try:
            out.append({**p, 'Write': float(psutil.Process(p['Id']).io_counters().write_bytes)})
        except Exception:
            continue
    return out


def disk_written():
    """Return total bytes written across physical disks since boot, or None if unavailable."""
    if not IS_WIN:
        return None
    try:
        import psutil
        return float(sum(d.write_bytes for d in psutil.disk_io_counters(perdisk=True).values()))
    except Exception:
        return None


def write_tracer_conf():
    """Read disk-write tracer configuration (`writes.tracer`)."""
    c = config.setting('writes.tracer', None)

    def v(k, d):
        x = str(c.get(k) or '') if isinstance(c, dict) else ''
        return x or d
    return {'csv': v('csv', str(config.setting('writes.tracerCsv', '') or '')), 'time': v('time', 'Time'), 'kind': v('kind', 'Kind'), 'process': v('process', 'Process'),
            'folder': v('folder', 'Folder'), 'file': v('file', 'TopFile'), 'mb': v('mb', 'WriteMB'), 'disk': v('disk', 'disk')}


_CELL = re.compile(r'(?:^|,)(?:"((?:[^"]|"")*)"|([^,]*))')


def _cells(line):
    return [m.group(1).replace('""', '"') if m.group(1) is not None else m.group(2) for m in _CELL.finditer(line)]


def _sec0(t):
    return t.replace(microsecond=0)


def read_write_tracer(conf, now, since=None):
    """Read tracer disk writes in `(since, now]` -> `{oldest, newest, rows [{t, p, f, x, mb}], flushes}`, or None."""
    since = since or now - _TD(hours=1)
    if isinstance(conf, str):
        cf = write_tracer_conf()
        cf['csv'] = conf
        conf = cf
    if not conf.get('csv') or not osp.isfile(conf['csv']):
        return None
    with open(conf['csv'], encoding='utf-8-sig', errors='replace') as fh:   # the tracer appends meanwhile
        ln = [x for x in fh.read().splitlines() if x]
    if len(ln) < 2:
        return None
    hd = [c.strip() for c in _cells(ln[0])]
    ix = {k: next((i for i, h in enumerate(hd) if h.lower() == str(conf[k]).lower()), -1) for k in ('time', 'kind', 'process', 'folder', 'file', 'mb')}
    if ix['time'] < 0 or ix['process'] < 0 or ix['mb'] < 0:
        return None
    newest, oldest, rows, fl = _D.min, _D.max, [], set()
    end = len(ln) - 1
    while end >= 1:   # appended in time order: parsed from the end in chunks until one starts at or before since
        lo = _D.max
        for line in ln[max(1, end - 249):end + 1]:
            v = _cells(line)
            if len(v) <= ix['time']:
                continue
            t = dt(v[ix['time']].replace('/', '-')) if v[ix['time']] else None
            if t is None:
                continue
            newest, oldest, lo = max(newest, t), min(oldest, t), min(lo, t)
            fl.add(_sec0(t))
            if t <= since or t > now or (ix['kind'] >= 0 and str(v[ix['kind']] if ix['kind'] < len(v) else '').lower() != str(conf['disk']).lower()):
                continue
            try:
                mb = float(v[ix['mb']])
            except (ValueError, IndexError):
                continue   # a half-written last line
            f = re.sub(r'[\\/]+\.\.\.$', '', v[ix['folder']]).replace('/', '\\') if 0 <= ix['folder'] < len(v) else ''
            rows.append({'t': t, 'p': re.sub(r'(?i)\.exe$', '', v[ix['process']]), 'f': f, 'x': v[ix['file']] if 0 <= ix['file'] < len(v) else '', 'mb': mb})
        if lo <= since:
            break
        end -= 250
    if newest < now - _TD(minutes=param('writes.tracerFreshMinutes', 20)):
        return None
    return {'oldest': oldest, 'newest': newest, 'rows': rows, 'flushes': sorted(fl)}


def write_exe(name, cmd):
    """Return the lower-case executable stem for a command line."""
    m = re.match(r'^(?:"(?:[^"]*[\\/])?(?P<x>[^"\\/]+?)(?:\.exe)?"|(?:\S*[\\/])?(?P<y>[^\s\\/]+?)(?:\.exe)?(?:\s|$))', cmd or '', re.I)
    if m:
        return m.group('x') or m.group('y')
    return re.sub(r'(?i)\.exe$', '', name or '')


_NICE = {'msedge': 'Edge', 'chrome': 'Chrome', 'brave': 'Brave', 'firefox': 'Firefox', 'slack': 'Slack', 'code': 'VS Code', 'ms-teams': 'Teams', 'onedrive': 'OneDrive'}


def write_label(name, cmd):
    """Format a short writer label for a process (browser + CDP port, DB server + data dir, or runtime + target)."""
    cmd = cmd or ''
    b = write_exe(name, cmd)

    def leaf(p):
        return [x for x in re.split(r'[\\/]', str(p).strip('"\'')) if x]
    nm = _NICE.get(b.lower(), b)
    m = re.search(r'--remote-debugging-port=(\d+)', cmd, re.I)
    if m:
        return f'{nm} (CDP {m.group(1)})'
    m = re.search(r'--datadir[= ](?:"(?P<d>[^"]+)"|(?P<e>\S+))', cmd, re.I)
    if m:
        ps = leaf(m.group('d') or m.group('e'))
        lf = ps[-2] if len(ps) > 1 and re.match(r'(?i)^(data|datadir|db|my|mysql|pg|pgdata)$', ps[-1]) else ps[-1] if ps else ''
        return f'{nm} · {lf}'
    m = re.search(r'np[mx]-cli\.js"?\s+(?:-\S+\s+)*(?:run\s+)?(?P<p>[^\s"-]\S*)', cmd, re.I)
    if m:
        return f"{'npx' if 'npx-cli' in cmd else 'npm'} · {m.group('p')}"
    if not re.match(r'(?i)^(node|python\d*|pythonw|py|pwsh|powershell|bash|sh|cmd|java|javaw|dotnet|ruby|php)$', b):   # ref-ok: interpreter process names
        return nm
    m = re.search(r'-jar\s+(?:"(?P<j>[^"]+)"|(?P<k>\S+))', cmd, re.I)
    if m:
        return f"{nm} · {re.sub(r'(?i)\.jar$', '', leaf(m.group('j') or m.group('k'))[-1])}"
    m = re.search(r'(?P<s>[^\s"\\/]+\.(?:m?js|cjs|ts|py|ps1|sh|rb|php|dll))\b', cmd, re.I)
    if m:
        return f"{nm} · {m.group('s')}"
    m = re.search(r'\s-m\s+(?P<m>[\w.]+)', cmd, re.I)
    if m:
        return f"{nm} · {m.group('m')}"
    m = re.search(r'\s(?:[a-z_]\w*\.)+(?P<c>[A-Z]\w*)(\s|$)', cmd)
    if m:
        return f"{nm} · {m.group('c')}"
    return nm


def write_dirs(cmd):
    """Extract up to 3 non-root directory paths referenced in a command line."""
    cmd = cmd or ''
    for o in ('datadir', 'defaults-file'):
        m = re.search(rf'--{o}[= ](?:"(?P<d>[^"]+)"|(?P<e>\S+))', cmd, re.I)
        if m:
            p = (m.group('d') or m.group('e')).replace('/', '\\')
            dd = None
            if o != 'datadir' and osp.isfile(p):
                try:
                    with open(p, encoding='utf-8', errors='replace') as fh:
                        for il in fh:
                            im = re.match(r'^\s*datadir\s*=\s*"?([^"]+?)"?\s*$', il, re.I)
                            if im:
                                dd = im.group(1).replace('/', '\\')
                except OSError:
                    pass
            d = p.rstrip('\\') if o == 'datadir' else dd.rstrip('\\') if dd else osp.dirname(p)
            return [d] if len(d.split('\\')) >= 3 else []
    rest = re.sub(r'^\s*("[^"]*"|\S+)', '', cmd)
    ps = []
    for m in re.finditer(r'(?<![\w])[A-Za-z]:[\\/][^"\s]*', rest):
        p = re.sub(r'[\\,;]+$', '', m.group(0).replace('/', '\\'))
        ps.append(osp.dirname(p) if re.search(r'\.\w{1,5}$', p) else p)
    return list(dict.fromkeys(p for p in ps if len(p.split('\\')) >= 3))[:3]


def write_folder_in(folder, dirs):
    """Return True if a path matches a configured folder or truncated tracer folder prefix."""
    fb = folder.rstrip('\\') + '\\'
    for d in dirs:
        db = d.rstrip('\\') + '\\'
        if fb.lower().startswith(db.lower()) or (len(folder.split('\\')) >= 4 and db.lower().startswith(fb.lower())):
            return True
    return False


_META_RX = r'^[A-Za-z]:\\\$(Mft|MftMirr|LogFile|BitMap|Secure|Extend|UsnJrnl)'   # NTFS metadata files


def write_class(w, dirs):
    """Classify an unmatched write path into [class_label, kit_owned]."""
    f = str(w.get('f') or '')
    if re.match(_META_RX, f):
        return [f'NTFS metadata {f[:2].upper()}', 0]
    if re.search(r'(?i)\\(pagefile|swapfile|hiberfil)\.sys$', f):
        return ['pagefile', 0]
    if re.search(r'(?i)\\System Volume Information(\\|$)', f):
        return ['restore points', 0]
    ds = [str(d).replace('/', '\\').rstrip('\\') for d in dirs if d]
    hit = next((d for d in ds if f and write_folder_in(f, [d])), None)
    if hit:   # which kit folder (its last two parts) the unowned writes landed in; in the kit itself its sub-folder (12-10: 7.5 of 10.4 GB were the kit-tests temp runs)
        ps = [p for p in f[len(hit):].split('\\') if p]
        sub = [] if not ds or hit != ds[0] else list(itertools.takewhile(lambda p: not re.search(r'\d{6}', p), ps[:3 if ps[1:2] == ['tmp'] else 2]))   # 2 parts (no run / agent rows), 3 in tmp
        return [f"kit files · {' / '.join(hit.split(chr(92))[-2:])}{' · ' + '/'.join(sub) if sub else ''}", 1]
    if re.search(r'(?i)\.(vhdx?|qcow2|vmdk)$', str(w.get('x') or '')) or re.search(r'(?i)\.avd$', f):
        return ['VM disks', 0]
    return [f"{w.get('p')} · tracer", 0]


_DB_RX = r'--(?:datadir|defaults-file)[= ]'


def tracer_share(tracer, s1, e1, rows, dirs=()):
    """Compute per-label disk write GB shares from tracer CSV rows in `(s1, e1]`."""
    out = {'@new': {}}
    for r in rows:
        out[str(r['n'])] = 0.0
    kd = [r for r in rows if (int(num(r.get('k'))) or re.search(_DB_RX, str(r.get('c') or ''))) and r.get('f')]
    by_exe = {}
    for r in rows:
        if not re.search(_DB_RX, str(r.get('c') or '')):
            by_exe.setdefault(write_exe('', str(r.get('c') or '')).lower(), []).append(r)
    for w in tracer.get('rows') or []:
        if not (w['t'] > s1 and w['t'] <= e1):
            continue
        gb = num(w['mb']) / 1024
        hit = next((r for r in kd if write_folder_in(w['f'], list(r['f']))), None) if w.get('f') else None
        if hit:
            out[str(hit['n'])] += gb
            continue
        rs = by_exe.get(str(w['p']).lower())
        meta = rs and re.match(_META_RX, str(w.get('f') or ''))
        if re.match(r'^(System|Idle|Registry)$', str(w['p'])) or not rs or meta:
            cl = write_class(w, dirs)
            if meta:   # one row per runtime: a pipe-heavy script's I/O share took the whole runtime's file-churn bookkeeping (a pytest run, 1.3 GB an hour)
                cl = [f"{cl[0]} · {w['p']}", int(any(int(num(r.get('k'))) for r in rs))]
            out[cl[0]] = out.get(cl[0], 0.0) + gb
            out['@new'][cl[0]] = cl[1]
            continue
        tot = sum(num(r.get('g')) for r in rs)
        for r in rs:
            out[str(r['n'])] += gb * (num(r.get('g')) / tot if tot > 0 else 1.0 / len(rs))
    return out


def write_rows(s):
    """Return write sample owner rows with normalized kit-ownership tags."""
    out = []
    for w in (s.get('w') or []) if isinstance(s, dict) else []:
        if not w:
            continue
        n0, a0 = str(w.get('n') or ''), str(w.get('a') or '')
        k0 = int(num(w.get('k')))
        if w.get('k') is None:
            k0 = 1
            m1, m2, m3 = re.match(r'^(?P<p>\S+) pid \d+$', n0), re.match(r'^(?P<a>.+) shell$', n0), re.match(r'^(?P<a>[^()]*?)\s*\((?P<r>[^()]+)\)$', n0)
            if m1:
                n0, k0 = write_label(m1.group('p'), str(w.get('c') or '')), 0
            elif m2:
                n0, a0 = m2.group('a'), 'shell'
            elif m3:
                n0, a0 = m3.group('r'), m3.group('a').split(',')[0].strip()
            else:
                n0 = 'kit resources'   # several holders in one label: the old join bug
        out.append({'n': n0, 'a': a0, 'g': num(w.get('g')), 'c': str(w.get('c') or ''), 'k': k0, 'f': [x for x in _list(w.get('f')) if x]})
    return out


def update_write_stats(prior, now, procs, owners=(), disk=None, tracer=None, dirs=()):
    """Update disk write stats -> `{at, acc, samples, hour, flags, redo}`."""
    prior = prior if isinstance(prior, dict) else {}
    os_root = r'(?i)^(System|Idle|smss|csrss|wininit|winlogon|services|svchost|explorer|userinit|init|systemd|launchd)(\.exe)?$'

    def key(p):
        c = p.get('Created')
        return f"{p['Id']}|{int((c.astimezone().timestamp() + 62135596800) * 1e7) if c else ''}"   # .NET UTC ticks
    by_id, acc = {}, {}
    for p in procs:
        if p and p.get('Write') is not None:
            by_id[int(p['Id'])] = p
            acc[key(p)] = float(p['Write'])
    if disk is not None:
        acc['disk'] = float(disk)
    own = {}
    for o in owners:
        if o and int(num(o.get('pid'))) > 0 and o.get('label'):
            own.setdefault(int(o['pid']), o)

    def kit_of(pp):
        qc = str(pp.get('CommandLine') or '').replace('/', '\\')
        for d in dirs:
            if d and (str(d).replace('/', '\\').rstrip('\\') + '\\').lower() in qc.lower():
                return {'pid': int(pp['Id']), 'label': write_label(str(pp.get('Name') or ''), qc), 'tag': 'kit'}
        return None

    def owner_of(p):
        q, km = p, None
        for _ in range(16):
            if int(q['Id']) in own:
                return own[int(q['Id'])]
            km = km or kit_of(q)
            up = by_id.get(int(q.get('ParentId') or 0))
            if not up or up['Id'] == q['Id'] or re.match(os_root, str(up.get('Name') or '')) or (up.get('Created') and q.get('Created') and up['Created'] > q['Created']):
                break
            q = up
        return km or f"pid {q['Id']}"
    samples = [s for s in (prior.get('samples') or []) if s and dt(s.get('at')) and now - _TD(days=1) <= dt(s['at']) < now]
    prev_at = dt(prior.get('at'))
    span = (now - prev_at).total_seconds() if prev_at else 0
    pacc = prior.get('acc') or {}
    if 0 < span <= 7200:   # an older snapshot: no sample (its deltas span hours)
        gb, top, mach = {}, {}, 0.0
        for p in by_id.values():
            if int(p['Id']) <= 4:
                continue   # Idle / System: the cache flush of every process again
            was = pacc.get(key(p))
            d = float(p['Write']) - num(was) if was is not None else float(p['Write']) if p.get('Created') and prev_at and p['Created'] > prev_at else 0
            if d <= 0:
                continue
            mach += d / GB
            ow = owner_of(p)
            ok = ow if isinstance(ow, str) else f"kit {ow['pid']}"
            gb[ok] = gb.get(ok, 0.0) + d / GB
            if ok not in top or d > top[ok]['b']:
                top[ok] = {'b': d, 'p': p, 'o': ow}
        rw = {}   # one row per label
        for ok in gb:
            t = top[ok]
            cl = mask(re.sub(r'\s+', ' ', str(t['p'].get('CommandLine') or t['p'].get('Name') or '')))
            kit = not isinstance(t['o'], str)
            lb = str(t['o']['label']) if kit else write_label(str(t['p'].get('Name') or ''), cl)
            r = rw.setdefault(lb, {'a': str(t['o'].get('tag') or '') if kit else '', 'g': 0.0, 'b': 0.0, 'c': '', 'k': int(kit), 'f': []})
            r['g'] += gb[ok]
            if t['b'] > r['b']:
                r['b'], r['c'], r['f'] = t['b'], cl[:120], write_dirs(cl)
        was_d = pacc.get('disk')
        dg = (float(disk) - num(was_d)) / GB if disk is not None and was_d is not None and float(disk) >= num(was_d) else None
        f = 1.0 if dg is None else min(1.0, dg / mach) if mach > 0 else 0.0
        smp = {'at': stamp(now), 's': int(span), 'm': round(dg if dg is not None else mach, 3)}
        if dg is not None:
            smp['e'] = 1
        ws = []
        for lb, r in rw.items():
            if r['g'] * f < 0.001:
                continue
            o1 = {'n': lb, 'a': r['a'], 'g': round(r['g'] * f, 3), 'c': r['c'], 'k': r['k']}
            if (r['k'] or re.search(r'--(datadir|defaults-file)[= ]', r['c'])) and r['f']:
                o1['f'] = r['f']
            ws.append(o1)
        smp['w'] = ws
        samples.append(smp)
    redo = []
    if tracer:
        # a flush belongs to every sample its interval (previous flush, this flush] overlaps, by overlap seconds
        cut = now - _TD(seconds=3)   # a flush under 3 s old may still be half written: next sweep; param-ok: flush slack
        t_rows = [r for r in tracer.get('rows') or [] if r.get('t') and r['t'] <= cut]
        t_new = tracer['newest'] if len(t_rows) == len(tracer.get('rows') or []) else max([r['t'] for r in t_rows], default=_D.min)
        ft = sorted({_sec0(t) for t in list(tracer.get('flushes') or []) + [r['t'] for r in t_rows] if t and t <= cut})
        gaps = sorted((ft[i] - ft[i - 1]).total_seconds() for i in range(1, len(ft)))
        gap = gaps[(len(gaps) - 1) // 2] if gaps else 0.0   # the median
        part, meta, cover = {}, {}, set()
        groups = {}
        for r in t_rows:
            groups.setdefault(_sec0(r['t']), []).append(r)
        for f1, grp in sorted(groups.items()):
            fi = ft.index(f1) if f1 in ft else -1
            f0 = ft[fi - 1] if fi > 0 else f1 - _TD(seconds=gap)
            if gap > 0 and (f1 - f0).total_seconds() > 1.5 * gap:
                f0 = f1 - _TD(seconds=1.5 * gap)   # the tracer was down: its first flush is no hour long
            f1 = f1 + _TD(seconds=1)
            if f0 >= f1 - _TD(seconds=1):
                f0 = f1 - _TD(seconds=2)   # param-ok: clock slack
            cand = []
            for s in samples:
                e1 = dt(s['at'])
                s1 = e1 - _TD(seconds=max(1.0, num(s.get('s'))))
                ov = (min(e1, f1) - max(s1, f0)).total_seconds()
                if ov > 0:
                    cand.append({'s': s, 'ov': ov})
            tot = sum(c['ov'] for c in cand)
            if tot <= 0:
                continue
            tot = max(tot, (f1 - f0).total_seconds() - 1)   # seconds no sample saw are nobody's
            un = {}
            for cn in cand:
                for r in write_rows(cn['s']):
                    if r['a'] == 'tracer':
                        continue
                    u0 = un.get(r['n'])
                    if not u0:
                        un[r['n']] = dict(r)
                    else:
                        u0['g'] += r['g']
                        if r['k']:
                            u0['k'] = 1
                        if not u0['f']:
                            u0['f'] = list(r['f'])
                        if not u0['c']:
                            u0['c'] = r['c']
            sh = tracer_share({'rows': grp}, _D.min, _D.max, list(un.values()), dirs)
            for cn in cand:
                sk = str(cn['s']['at'])
                cover.add(sk)
                if int(num(cn['s'].get('t'))) >= 2 or cn['s'].get('x'):
                    continue
                part.setdefault(sk, {})
                meta.setdefault(sk, {})
                for lb in (k for k in sh if k != '@new' and sh[k] > 0):
                    part[sk][lb] = part[sk].get(lb, 0.0) + sh[lb] * cn['ov'] / tot
                    if lb not in meta[sk]:   # a = tracer: a folder class, never a flag
                        meta[sk][lb] = un[lb] if lb in un else {'n': lb, 'a': 'tracer', 'c': '', 'k': int(sh['@new'].get(lb, 0)), 'f': []}
        out = []
        for s in samples:
            sk = str(s['at'])
            if int(num(s.get('t'))) >= 2 or s.get('x') or dt(s['at']) > t_new:
                out.append(s)   # its last flush is not written yet: est. until it is
                continue
            if sk not in cover:   # no flush covers it: est. for good (x); t = 1 (old shared): kept (t = 2)
                s = dict(s)
                s['t' if s.get('t') else 'x'] = 2 if s.get('t') else 1
                out.append(s)
                continue
            s2 = {k: v for k, v in s.items() if k != 'w'}
            s2['t'] = 2
            ks = sorted((k for k in part.get(sk, {}) if part[sk][k] >= 0.001), key=lambda k: (str(meta[sk][k].get('a')) == 'tracer', k))
            ws = []
            for k in ks:
                r = meta[sk][k]
                o1 = {'n': k, 'a': r.get('a'), 'g': round(part[sk][k], 3), 'c': r.get('c'), 'k': int(num(r.get('k')))}
                if r.get('f'):
                    o1['f'] = list(r['f'])
                ws.append(o1)
            s2['w'] = ws
            if str(s['at']) != stamp(now):
                redo.append(s2)
            out.append(s2)
        samples = out
    hr, last, hd, he, est, kk = {}, {}, 0.0, False, {}, {}
    cov = now - _TD(hours=1)   # each sample by the part of its window inside the hour not counted yet
    for s in sorted((s for s in samples if dt(s['at']) > now - _TD(hours=1) and (s.get('e') or s.get('t'))), key=lambda s: dt(s['at'])):
        e1 = dt(s['at'])
        sec = max(1.0, num(s.get('s')))
        fr = max(0.0, (e1 - max(e1 - _TD(seconds=sec), cov)).total_seconds() / sec)
        if e1 > cov:
            cov = e1
        if fr <= 0:
            continue
        he = True
        hd += fr * num(s.get('m'))
        for r in write_rows(s):
            rn = r['n']
            hr[rn] = hr.get(rn, 0.0) + fr * r['g']
            last[rn] = r
            if r['k']:
                kk[rn] = r['a']
            if not s.get('t'):
                est[rn] = est.get(rn, 0.0) + fr * r['g']
    hour = sorted(({'label': k, 'tag': kk[k] if k in kk else str(last[k]['a']), 'gb': round(min(hr[k], hd) if hd > 0 else hr[k], 2), 'cmd': str(last[k]['c']),
                    'k': int(k in kk), 'est': int(est.get(k, 0) > 0 and est.get(k, 0) >= 0.5 * hr[k])} for k in hr), key=lambda h: -h['gb'])
    soft, hard = param('writes.softGBPerHour'), param('writes.hardGBPerHour')
    k_top = [h['gb'] for h in hour if h['k']]
    if he and k_top:
        try:
            from _kit import params
            params.add_obs('writes.softGBPerHour', max(k_top))   # the top kit-owned writer's hour, once a sweep
        except Exception:
            pass
    now_s = next((s for s in samples if str(s['at']) == stamp(now)), None)
    cur = [r['n'] for s in samples[-2:] for r in write_rows(s)]
    flags = []
    for h in hour:
        if not (he and h['gb'] >= soft and (not now_s or h['label'] in cur) and (h['k'] or not h['est']) and h['tag'] != 'tracer'):
            continue
        lv = 'ACT' if h['k'] and h['gb'] >= hard else 'WATCH'
        who = f"{h['label']}{f' ({h['tag']})' if h['tag'] else ''}"
        what = (f"WRITES {who}: {'est. ' if h['est'] else ''}{_g(h['gb'])} GB to disk in the last hour (all disks {_g(round(hd, 2))} GB; soft {_g(soft)} / hard {_g(hard)} GB"
                f"{'' if h['k'] else '; not kit-owned'}); top: {write_label('', h['cmd'])}")
        what = re.sub(f'; top: {re.escape(h["label"])}$', '', what)
        act = ('Check whether it is a one-off (a burst already over, a false positive) before acting; still writing: stop it, then ' if lv == 'ACT' else '') + \
            'tell its owner: no bulk data, dumps, tree copies, reinstalls or big captures (AGENTS.md); links / moves, small fixtures, read-only checks.'
        flags.append({'level': lv, 'kind': 'WRITES', 'who': who, 'what': what, 'action': act})
    return {'at': stamp(now), 'acc': acc, 'samples': samples, 'hour': hour, 'flags': flags, 'redo': redo}


def _g(v):
    """A number as text, whole floats without '.0' (2.0 -> 2, 0.5 -> 0.5)."""
    v = float(v)
    return str(int(v)) if v == int(v) else repr(round(v, 6)).rstrip('0').rstrip('.')


def write_owners(res, shells=()):
    """Resolve current write owners from resource leases, agent shells, and wt pool lanes."""
    rs = [r for r in res if r]
    lsn = {}
    if any(not r.get('pid') and r.get('port') for r in rs):
        try:
            from _kit import os_
            tcp = os_.tcp_rows()
        except Exception:
            tcp = []
            try:
                import psutil
                tcp = [{'LocalPort': c.laddr.port, 'RemotePort': c.raddr.port if c.raddr else 0, 'OwningProcess': c.pid} for c in psutil.net_connections('tcp') if c.status == 'LISTEN']
            except Exception:
                pass
        for c in tcp:
            if int(num(c.get('RemotePort', c.get('remotePort')))) == 0 and c.get('OwningProcess', c.get('pid')):
                lsn[str(c.get('LocalPort', c.get('port')))] = int(c.get('OwningProcess', c.get('pid')))
    out = []
    for r in rs:
        for p in (_list(r.get('pid')) if r.get('pid') else [lsn.get(str(x)) for x in _list(r.get('port'))]):
            if p:
                by = str(r.get('by') or '')
                out.append({'pid': int(p), 'label': str(r.get('name')), 'tag': re.sub(r'\s*\(.*$', '', by).strip() if not re.match(r'^(no lease|free|parked)', by) else None})
    for r in shells:
        for p in _list(r.get('pid')) if r and r.get('pid') else []:
            out.append({'pid': int(p), 'label': str(r.get('owner') or 'unknown agent'), 'tag': 'shell'})
    for r in cpu_groups():
        for p in _list(r.get('pid')) if r.get('pid') else []:
            out.append({'pid': int(p), 'label': f"lane {r.get('name')}", 'tag': ''})
    return out


def supervise_flags_writes(auto_fix=False, sw=None):
    """Supervise hook: update cached disk write sweep and return WRITES flags plus daily budget ACT."""
    cf = osp.join(paths.kit_path('cache', create=True), 'supervise-writes.json')
    if not IS_WIN:
        if not osp.exists(cf):
            jsonio.write_atomic(cf, '{}')
            return [{'info': 'disk writes per agent: no per-process I/O counters on this OS (Windows only)'}]
        return []
    prior = jsonio.read_json(cf)
    st = getattr(sw, 'state', None) or {}
    owners = write_owners(list(getattr(sw, 'res', None) or st.get('_res') or []), list(getattr(sw, 'shells', None) or []))
    now = _D.now()
    cands = [dt(s['at']) - _TD(seconds=num(s.get('s'))) for s in ((prior or {}).get('samples') or []) if s.get('at') and int(num(s.get('t'))) < 2 and not s.get('x')]
    cands.append(dt((prior or {}).get('at')) or now - _TD(hours=1))
    since = sorted(c for c in cands if c)[0]
    try:
        trc = read_write_tracer(write_tracer_conf(), now, max(since, now - _TD(days=1)))
    except Exception:
        trc = None   # a locked or odd file: no tracer this beat
    w = update_write_stats(prior, now, write_procs(), owners, disk_written(), trc, kit_dirs())
    jsonio.write_atomic(cf, json.dumps({'at': w['at'], 'acc': w['acc'], 'samples': w['samples'], 'hour': w['hour']}, ensure_ascii=False, separators=(',', ':'), default=str))
    try:
        update_write_history(paths.kit_path('disk-writes'), w['samples'], now, w['redo'])   # the card's 7 / 30 days
    except Exception:
        pass
    try:
        bf = write_budget_flag(write_view(w['samples'], read_jsonl(paths.kit_path('disk-writes')), now))
    except Exception:
        bf = None
    return list(w['flags']) + ([bf] if bf else [])


def read_jsonl(f):
    """Read valid JSON objects from each line of a `.jsonl` file."""
    out = []
    if osp.isfile(f):
        with open(f, encoding='utf-8', errors='replace') as fh:
            for ln in fh:
                try:
                    out.append(json.loads(ln))
                except ValueError:
                    pass
    return out


def write_budget_flag(view):
    """Raise an ACT flag if today's kit-owned disk writes exceed writes.kitBudgetGBPerDay."""
    bud = param('writes.kitBudgetGBPerDay')
    td = (view.get('days') or [None])[0]
    if bud <= 0 or not td or num(td.get('k')) < bud:
        return None
    top = sorted((r for r in list(view.get('rows') or []) + list(view.get('more') or []) if r and r.get('k') and r['n'] not in ('whole machine', 'kit-owned', 'others') and num(r.get('day')) > 0),
                 key=lambda r: -num(r['day']))[:3]
    tops = ', '.join(f"{r['n']}{f' ({r['a']})' if r.get('a') else ''} {_g(r['day'])} GB" for r in top)
    return {'level': 'ACT', 'kind': 'WRITES', 'who': 'kit today',
            'what': f"WRITE BUDGET: the kit wrote {_g(round(num(td['k']), 1))} GB today (budget writes.kitBudgetGBPerDay {_g(bud)} GB; all writers {_g(round(num(td.get('m')), 1))} GB); top: {tops}",
            'action': 'Find the writer (Disk rows, Writes metric): a full rebuild, clean, reinstall, tree copy or restore loop; stop or fix it (pool slots, incremental builds, linked deps), then tell its owner.'}


def _hk(h):
    return h.strftime('%Y%m%d%H')


def add_write_hours(samples, into):
    """Distribute a write sample's GB across spanned clock hours in `into`."""
    for s in samples:
        if not s or not s.get('at'):
            continue
        e1 = dt(s['at'])
        s1 = e1 - _TD(seconds=max(1.0, num(s.get('s'))))
        span = (e1 - s1).total_seconds()
        ws = write_rows(s)
        m = num(s['m']) if s.get('m') is not None else sum(r['g'] for r in ws)
        kg = sum(r['g'] for r in ws if r['k'])
        h = s1.replace(minute=0, second=0, microsecond=0)
        while h < e1:
            f = (min(e1, h + _TD(hours=1)) - max(s1, h)).total_seconds() / span
            if f > 0:
                bk = into.setdefault(_hk(h), {'m': 0.0, 'k': 0.0, 'o': {}, 't': {}})
                bk['m'] += m * f
                bk['k'] += kg * f
                for r in ws:
                    bk['o'][r['n']] = bk['o'].get(r['n'], 0.0) + r['g'] * f
                    if r['a']:
                        bk['t'][r['n']] = r['a']
            h += _TD(hours=1)


def write_row(at, bucket, top=6, day=False):
    """ConvertTo-KitWriteRow: {at, d?, m, k, o: top owners (10 MB+)}."""
    o = {}
    for nm in sorted((k for k in bucket['o'] if num(bucket['o'][k]) >= 0.01), key=lambda k: -num(bucket['o'][k]))[:top]:
        o[nm] = round(num(bucket['o'][nm]), 2)
    r = {'at': at.astimezone().isoformat()}
    if day:
        r['d'] = 1
    r.update(m=round(num(bucket['m']), 3), k=round(num(bucket['k']), 3), o=o)
    return r


def compress_write_rows(rows, now):
    """Compress-KitWriteRows: hour rows of the last statsDays kept, older ones one day row per date (top 8), over writes.keepDays dropped."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    cut, drop = today - _TD(days=param('supervise.statsDays', 7)), today - _TD(days=param('writes.keepDays', 35))
    days, keep = {}, []
    for r in sorted((r for r in rows if r and r.get('at') and dt(r['at'])), key=lambda r: dt(r['at'])):
        t = dt(r['at'])
        if t < drop:
            continue
        if not r.get('d') and t >= cut:
            keep.append(r)
            continue
        bk = days.setdefault(t.replace(hour=0, minute=0, second=0, microsecond=0), {'m': 0.0, 'k': 0.0, 'o': {}})
        bk['m'] += num(r.get('m'))
        bk['k'] += num(r.get('k'))
        for k, v in (r.get('o') or {}).items():
            bk['o'][k] = bk['o'].get(k, 0.0) + num(v)
    return [write_row(d, b, 8, True) for d, b in days.items()] + keep


def update_write_history(file, samples, now, redo=()):
    """Append closed clock hours since the last write-history row and compact new days."""
    hist = read_jsonl(file)
    last = hist[-1] if hist else None
    last_at = dt((last or {}).get('at')) or _D.min
    cur = now.replace(minute=0, second=0, microsecond=0)
    hs = {}
    add_write_hours(samples, hs)

    def h_at(k):
        return _D.strptime(k, '%Y%m%d%H')
    new = [write_row(h_at(k), hs[k]) for k in sorted(hs) if last_at < h_at(k) < cur]
    firsts = sorted(dt(s['at']) - _TD(seconds=num(s.get('s'))) for s in samples if s and s.get('at'))
    first = firsts[0] if firsts else None
    again = set()
    for s in redo:
        if not s or not s.get('at'):
            continue
        e1 = dt(s['at'])
        s1 = e1 - _TD(seconds=num(s.get('s')))
        h = s1.replace(minute=0, second=0, microsecond=0)
        while h < e1:
            if first and first <= h < cur and h <= last_at and _hk(h) in hs:
                again.add(_hk(h))
            h += _TD(hours=1)
    if not new and not again:
        return

    def line(r):
        return json.dumps(r, ensure_ascii=False, separators=(',', ':'))
    if again or (last and last_at.date() != now.date()):
        keep = [r for r in hist if r.get('d') or _hk(dt(r['at'])) not in again]
        rows = compress_write_rows(keep + [write_row(h_at(k), hs[k]) for k in sorted(again)] + new, now)
        jsonio.write_atomic(file, '\n'.join(line(r) for r in rows) + '\n')
    else:
        os.makedirs(osp.dirname(file), exist_ok=True)
        with open(file, 'a', encoding='utf-8', newline='\n') as fh:
            fh.write(''.join(line(r) + '\n' for r in new))


def write_view(samples, hist, now, top=8):
    """Compute dashboard disk-write card summary (24 h per owner, 7x24 heatmap, now/peak/avg/day/d7/d30)."""
    live, hm, dm = {}, {}, {}
    add_write_hours(samples, live)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)

    def add(tbl, k0, bk):
        x = tbl.setdefault(k0, {'m': 0.0, 'k': 0.0, 'o': {}})
        x['m'] += num(bk['m'])
        x['k'] += num(bk['k'])
        for nm, v in bk['o'].items():
            x['o'][nm] = x['o'].get(nm, 0.0) + num(v)
    for r in hist:
        if not r or not r.get('at') or not dt(r['at']):
            continue
        t = dt(r['at'])
        bk = {'m': num(r.get('m')), 'k': num(r.get('k')), 'o': {k: num(v) for k, v in (r.get('o') or {}).items()}}
        if r.get('d'):
            add(dm, t.strftime('%Y-%m-%d'), bk)
        else:
            hm[_hk(t)] = bk
    for hk, v in live.items():
        hm.setdefault(hk, v)   # history wins for the hours it closed
    for hk, v in hm.items():
        add(dm, f'{hk[:4]}-{hk[4:6]}-{hk[6:8]}', v)
    tags = {}
    for hk in sorted(live):
        tags.update(live[hk]['t'])
    cmds, now60 = {}, {'*m': 0.0, '*k': 0.0}
    for s in samples:
        if not s or not s.get('at'):
            continue
        ws = write_rows(s)
        for r in ws:
            cmds[r['n']] = r['c']
        if dt(s['at']) > now - _TD(hours=1):
            fr = min(1.0, (dt(s['at']) - (now - _TD(hours=1))).total_seconds() / max(1.0, num(s.get('s'))))
            now60['*m'] += fr * (num(s['m']) if s.get('m') is not None else sum(r['g'] for r in ws))
            for r in ws:
                now60[r['n']] = now60.get(r['n'], 0.0) + fr * r['g']
                if r['k']:
                    now60['*k'] += fr * r['g']

    def val(bk, nm):
        return 0.0 if not bk else num(bk['m']) if nm == '*m' else num(bk['k']) if nm == '*k' else num(bk['o'].get(nm))

    def sum_d(nm, n):
        return sum(val(dm.get((today - _TD(days=i)).strftime('%Y-%m-%d')), nm) for i in range(n))
    kit_n = {r['n'] for s in samples if s for r in write_rows(s) if r['k']} | {n for d in dm.values() for n in d['o'] if n.startswith('kit files')}
    sd = param('supervise.statsDays', 7)
    names = list(dict.fromkeys(nm for d in dm if _D.strptime(d, '%Y-%m-%d') > today - _TD(days=sd) for nm in dm[d]['o']))
    names = [n for n in names if n in kit_n or sum_d(n, 7) >= 0.05]
    tops = sorted(names, key=lambda n: (-sum_d(n, 7), n))[:top]
    h0 = hour0(now)
    hk24 = [_hk(h0 + _TD(hours=i)) for i in range(24)]

    def mk(label, nm, tag, hours, nw, d1, d7, d30):
        hs0 = [round(max(0.0, num(h)), 3) for h in hours]
        n3 = round(max(0.0, num(nw)), 3)
        return {'n': label, 'a': tag, 'k': int(nm in kit_n), 'c': str(cmds.get(nm, '')), 'h': hs0, 'now': n3, 'peak': float(max(hs0 + [n3])), 'avg': round(sum(hs0) / 24, 3),
                'day': round(max(0.0, d1), 2), 'd7': round(max(0.0, d7), 2), 'd30': round(max(0.0, d30), 2)}

    def line(nm):
        return [val(hm.get(k), nm) for k in hk24]
    rows = [mk('whole machine', '*m', '', line('*m'), now60['*m'], sum_d('*m', 1), sum_d('*m', 7), sum_d('*m', 30)),
            mk('kit-owned', '*k', 'resources · shells · lanes', line('*k'), now60['*k'], sum_d('*k', 1), sum_d('*k', 7), sum_d('*k', 30))]
    dw = drive_writes([(today - _TD(days=i)).strftime('%Y-%m-%d') for i in range(30)])
    if dw:   # writes.drives: the machine's totals = the drives' own counters; a day no drive covers keeps the process sum
        def sum_w(n):
            v = 0.0
            for i in range(n):
                dk = (today - _TD(days=i)).strftime('%Y-%m-%d')
                hit = [x for x in dw.values() if dk in x]
                v += sum(num(x[dk]) for x in hit) if hit else val(dm.get(dk), '*m')
            return round(v, 2)
        rows[0].update(day=sum_w(1), d7=sum_w(7), d30=sum_w(30), src='drives')
    rows += [mk(n, n, str(tags.get(n, '')), line(n), now60.get(n, 0.0), sum_d(n, 1), sum_d(n, 7), sum_d(n, 30)) for n in tops]
    if tops:   # others = the machine minus the shown owners
        oh = [val(hm.get(hk24[i]), '*m') - sum(val(hm.get(hk24[i]), n) for n in tops) for i in range(24)]
        rows.append(mk('others', '', '', oh, now60['*m'] - sum(now60.get(n, 0.0) for n in tops), rows[0]['day'] - sum(sum_d(n, 1) for n in tops),
                       rows[0]['d7'] - sum(sum_d(n, 7) for n in tops), rows[0]['d30'] - sum(sum_d(n, 30) for n in tops)))
    days = []
    for i in range(7):   # an hour: [machine GB, kit GB, top writer, sampled 1/0]
        d0 = today - _TD(days=i)
        hp = []
        for hh in range(24):
            bk = hm.get(_hk(d0 + _TD(hours=hh)))
            tw = max(bk['o'].items(), key=lambda kv: kv[1])[0] if bk and bk['o'] else ''
            hp.append([round(val(bk, '*m'), 3), round(val(bk, '*k'), 3), tw, int(bool(bk))])
        dk = d0.strftime('%Y-%m-%d')
        days.append({'d': dk, 'h': hp, 'm': round(val(dm.get(dk), '*m'), 2), 'k': round(val(dm.get(dk), '*k'), 2)})
    more = [mk(n, n, str(tags.get(n, '')), line(n), now60.get(n, 0.0), sum_d(n, 1), sum_d(n, 7), sum_d(n, 30)) for n in names if n not in tops]
    ats = sorted(stamp(dt(s['at'])) for s in samples if s and s.get('at'))
    live_s = [s for s in samples if s][-4:]
    return {'at': stamp(now), 'last': ats[-1] if ats else None, 'h0': stamp(h0), 'src': 'tracer' if any(s.get('t') for s in live_s) else 'est',
            'rows': rows, 'more': more, 'days': days}


# ---- data helpers of the page (the HTML card renderers, popover JS / CSS and bands stay with the page generator port)
def heat_shade(f):
    """Map a 0..1 share to a heatmap cell shade percentage."""
    return int(round(25 + 75 * min(1.0, f) ** 0.5)) if f > 0 else 0


def heat_num(v):
    """Format heatmap numbers: 0/None blank, <10 one decimal, otherwise integer."""
    if v is None or num(v) <= 0:
        return ''
    d = num(v)
    return f'{max(0.1, round(d, 1)):.1f}'.rstrip('0').rstrip('.') if d < 9.95 else str(int(round(d)))


_HOLDER = {}


def holder_task(holder):
    """Resolve task id(s) associated with a lease holder label."""
    c = _HOLDER
    if 'qa' not in c:
        qd = paths.kit_path('qa-runs')
        ds = sorted((osp.join(qd, x) for x in os.listdir(qd) if osp.isdir(osp.join(qd, x))), key=osp.getmtime, reverse=True)[:8] if osp.isdir(qd) else []
        c['qa'] = [i for i in ((jsonio.read_json(osp.join(d, 'index.json'), {}) or {}).get('items') for d in ds) if i]
    if 'board' not in c:
        c['board'] = [b for b in json_dir(paths.kit_path('board')) if b.get('status') not in ('left', 'crashed')]
    out = []
    for i in (x.strip() for x in re.split(r'[,;]', holder or '')):
        if not i or i in ('parked', 'no lease'):
            continue
        t = ''
        m = re.match(r'^(?:(?:test|verify):)?(?P<q>T\d+)(?:@\S+)?$', i)
        if m:
            it = next((x.get(m.group('q')) for x in c['qa'] if isinstance(x, dict) and x.get(m.group('q'))), None)
            if it:
                t = f"QA {m.group('q')} · {it.get('pubKey') or (it.get('tasks') or [''])[0]}"
        if not t:
            pm = re.match(r'^pid-(?P<n>\d+)$', i)
            pn = int(pm.group('n')) if pm else 0
            b = next((b for b in c['board'] if b.get('agent') == i or (pn and (b.get('pid') == pn or b.get('holderPid') == pn))), None)
            if b:
                t = str(b.get('items') or '').strip() or str(b.get('run') or '')
        if t and t not in out:
            out.append(t)
    return '; '.join(out)


def split_holder(by):
    """Split-KitHolder: a lease holder text -> {h: holder(s), b: branch, g: ' (grace ..)'}."""
    by0, br, gr = str(by or '').strip(), '', ''
    m = re.match(r'^(?P<r>.*?)\s*(?P<g>\(grace [^()]*\))$', by0)
    if m:
        by0, gr = m.group('r'), f" {m.group('g')}"
    m = re.match(r'^(?P<h>.*?)\s*\((?P<b>[^()\s]+)\)$', by0)
    m2 = re.match(r'^parked: (?P<b>\S+)$', by0)
    if m:
        by0, br = m.group('h'), m.group('b')
    elif m2:
        by0, br = 'parked', m2.group('b')
    return {'h': by0, 'b': br, 'g': gr}


def param_days(now, days=7, top=16):
    """Return recent learned parameter changes across the requested window of days."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    frm = today - _TD(days=days - 1)
    rs = [r for r in read_jsonl(paths.kit_path('params-changes'))[-5000:] if r.get('key') and dt(r.get('at')) and frm <= dt(r['at']) <= now]
    groups = {}
    for r in rs:
        groups.setdefault(f"{r['key']}|{ {'_': '', 'personal': 'user'}.get(str(r.get('ctx')), r.get('ctx'))}", []).append(r)   # personal: rows before the level rename
    out = []
    for k, g in groups.items():
        g.sort(key=lambda r: dt(r['at']))
        k0, c0 = (k.split('|', 1) + [''])[:2]
        dl = []
        for i in range(days):
            inn = [r for r in g if dt(r['at']).date() == (frm + _TD(days=i)).date()]
            dl.append({'f': inn[0].get('from'), 't': inn[-1].get('to'), 'c': len(inn)} if inn else None)
        out.append({'key': k0, 'ctx': c0, 'n': len(g), 'cur': g[-1].get('to'), 'lf': g[-1].get('from'), 'last': stamp(dt(g[-1]['at'])), 'why': str(g[-1].get('why') or ''), 'days': dl})
    return sorted(out, key=lambda r: dt(r['last']), reverse=True)[:top]


_ACR = {'api': 'API', 'qa': 'QA', 'ui': 'UI', 'cpu': 'CPU', 'ram': 'RAM', 'ci': 'CI', 'mr': 'MR', 'mrs': 'MRs', 'tsv': 'TSV', 'js': 'JS'}
_LABEL_IDS = set()


def format_label(text, humanize=False):
    """Sentence-case display label unless the first token is a known id, unit, camelCase token, digit, or punctuation."""
    if not _LABEL_IDS:
        mf = (jsonio.read_json(osp.join(config.conf().kit, 'kitlib', 'crafty', 'kit.example.json'), {}) or {}).get('_manifest') or {}
        _LABEL_IDS.update(x.lower() for x in list((mf.get('agents') or {}).keys()) + list((mf.get('workflows') or {}).keys()) +
                          ['coordinator', 'fork', 'general-purpose', 'workflow', 'min', 'h', 's', 'd', 'ms', 'gb', 'mb', 'kb', 'k', 'x', 'tok'])
    m = re.match(r'^(\s*)([^\s,;:()]+)(.*)$', text or '', re.S)
    if not m:
        return text
    w, rest = m.group(2), m.group(3)
    if humanize and re.match(r'^[a-z]+(?:[A-Z][a-z0-9]*)+$', w):
        wp = [_ACR.get(x, x) for x in re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', w).lower().split(' ')]
        w, rest = wp[0], ' ' + ' '.join(wp[1:]) + rest
    elif not re.match(r'^[a-z]', w) or re.search(r'[-._/|:@#\\·\d]|&#', w) or re.search(r'[a-z][A-Z]', w) or w.lower() in _LABEL_IDS:
        return text
    up = _ACR.get(w.lower()) or (w[0].upper() + w[1:] if re.match(r'^[a-z]', w) else w)
    return f'{m.group(1)}{up}{rest}'


# ---- flags: distinct ACT / WATCH / FIXED flags per clock hour, 24 h: [{h: yyyyMMddHH, f: [{l, k = kind, y = key, t = text}]}]
def flag_kind(what, kind=''):
    """Return the category kind for a supervise flag cell."""
    try:
        from crafty.lib import supervise_report
        return str(supervise_report.flag_cells({'what': what, 'kind': kind}).get('kind') or '').strip()
    except Exception:
        pass
    if kind:
        return str(kind).strip()
    m = re.match(r'^([A-Z]{3,}(?:[ -](?:[A-Z]{3,}|MR|PR))*):?\s+(.+)$', what or '')
    return m.group(1) if m else ''


def flag_hour(h):
    """Bucket supervise flag counts by hour."""
    try:
        return _D.strptime(str(h), '%Y%m%d%H')
    except ValueError:
        return _D.min


def update_flag_hours(prior, now, flags):
    """Append this hour's distinct flags (max 120/hour) and prune hours older than 24 h."""
    from bossy.lib import supervise_tick as tk
    now = dt(now)   # flag_hour() is naive local: an aware sweep time raised TypeError
    now = now or _D.now()
    hk = _hk(now)
    h0 = hour0(now)
    prior = [b for b in (prior or []) if b]
    old = [b for b in prior if str(b.get('h')) != hk and flag_hour(b.get('h')) >= h0]
    cur = next((b for b in prior if str(b.get('h')) == hk), None)
    seen, fs = set(), []
    for x in (cur or {}).get('f') or []:
        if x:
            seen.add(f"{x.get('l')}|{x.get('y')}")
            fs.append(x)
    for x in flags or []:
        if not x:
            continue
        w, lv = str(x.get('what') or ''), str(x.get('level') or '')
        if lv == 'INFO':
            if not w.startswith('auto-fixed:'):
                continue
            lv, w = 'FIXED', re.sub(r'^auto-fixed:\s*', '', w)
        elif lv not in ('ACT', 'WATCH'):
            continue
        y = tk.flag_key(w)
        if f'{lv}|{y}' in seen or len(fs) >= 120:
            continue
        seen.add(f'{lv}|{y}')
        kd = flag_kind(w, x.get('kind') or '')
        fs.append({'l': lv, 'k': kd or 'other', 'y': y, 't': w[:200]})
    return old + [{'h': hk, 'f': fs}]


# ---- shells: progress of agents' background shells (the sweep: supervise_resources.shell_sweep)
def read_file_tail(path, n):
    """Read up to the last `n` bytes of a potentially locked or actively appended file (returns '' if unreadable)."""
    try:
        with open(path, 'rb') as fh:
            fh.seek(0, 2)
            sz = fh.tell()
            fh.seek(max(0, sz - n))
            return fh.read(n).decode('utf-8', errors='replace')
    except OSError:
        return ''


def find_shell_output_path(text, tool_use_id):
    """Find-KitShellOutputPath: 'Output is being written to: <path>' in the tool_result line of that tool_use id."""
    if not tool_use_id or not text:
        return ''
    i = text.find(f'"tool_use_id":"{tool_use_id}"')
    if i < 0:
        return ''
    s0 = text.rfind('\n', 0, i) + 1
    e = text.find('\n', i)
    e = len(text) if e < 0 else e
    m = re.search(r'Output is being written to: ((?:[^"\\]|\\\\)+?\.output)', text[s0:e])
    return m.group(1).replace('\\\\', '\\') if m else ''


def shell_output(path):
    """Read shell log size, last modification time, and ANSI-stripped masked last non-empty line (160 chars)."""
    if not path or not osp.isfile(path):
        return None
    tail = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', read_file_tail(path, 4096))
    lines = [x for x in re.split(r'\r?\n|\r', tail) if x.strip()]
    last = mask((lines[-1] if lines else '').strip()) or ''
    if len(last) > 160:
        last = last[:159] + '…'
    st = os.stat(path)
    return {'bytes': st.st_size, 'ticks': int((st.st_mtime + 62135596800) * 1e7), 'at': _D.fromtimestamp(st.st_mtime), 'last': last}


def proc_sample(ids, ps_lines=None):
    """Sample CPU seconds and cumulative IO bytes for the specified PIDs."""
    ids1 = list(dict.fromkeys(int(i) for i in ids))
    if not ids1:
        return []
    out = []
    if ps_lines is None:
        try:
            import psutil
        except ImportError:
            return out
        for i in ids1:
            try:
                p = psutil.Process(i)
                ct = p.cpu_times()
                try:
                    io = p.io_counters()
                    iob = float(getattr(io, 'read_chars', io.read_bytes) + getattr(io, 'write_chars', io.write_bytes))   # Windows: transfer counts; Linux: rchar + wchar
                except Exception:
                    iob = None
                out.append({'Id': i, 'Cpu': ct.user + ct.system, 'Io': iob})
            except Exception:
                continue
        return out
    for ln in ps_lines:
        m = re.match(r'^\s*(\d+)\s+(?:(\d+)-)?([\d:.]+)', ln)
        if not m:
            continue
        sec = 0.0
        for part in m.group(3).split(':'):
            sec = 60 * sec + float(part)
        sec += 86400.0 * int(m.group(2) or 0)   # [dd-][hh:]mm:ss
        io = None
        try:
            with open(f'/proc/{m.group(1)}/io') as fh:
                im = re.search(r'(?m)^rchar:\s*(\d+)[\s\S]*?^wchar:\s*(\d+)', fh.read())
                io = float(im.group(1)) + float(im.group(2)) if im else None
        except OSError:
            pass
        out.append({'Id': int(m.group(1)), 'Cpu': sec, 'Io': io})
    return out


def tree_delta(trees, sampler, gap_seconds):
    """Measure-KitTreeDelta: CPU + IO growth of each tree between two samples gap_seconds apart -> {key: {cpu, io, ioTotal, pct}}."""
    res = {}
    ids = [int(i) for v in trees.values() for i in _list(v)]
    if not ids:
        return res
    sa = {int(x['Id']): x for x in sampler(ids) if x}
    if gap_seconds > 0:
        time.sleep(gap_seconds)
    sb = {int(x['Id']): x for x in sampler(ids) if x}
    for k, v in trees.items():
        dc, di, tot, hit = 0.0, 0.0, None, False
        for i in _list(v):
            x0, x1 = sa.get(int(i)), sb.get(int(i))
            if not x0 or not x1:
                continue
            hit = True
            dc += max(0.0, num(x1['Cpu']) - num(x0['Cpu']))
            if x0.get('Io') is not None and x1.get('Io') is not None:
                di += max(0.0, num(x1['Io']) - num(x0['Io']))
                tot = (tot or 0.0) + num(x1['Io'])
        if hit:
            res[k] = {'cpu': dc, 'io': di, 'ioTotal': tot, 'pct': int(round(100 * dc / gap_seconds)) if gap_seconds > 0 else 0}
    return res


def _md_table(cols, rows):
    """Render rows as a Markdown table with escaped pipe characters."""
    try:
        from _kit import markdown
        return markdown.md_table(cols, rows)
    except Exception:
        esc = lambda v: str('' if v is None else v).replace('|', '\\|')
        return '\n'.join(['| ' + ' | '.join(cols) + ' |', '|' + '---|' * len(cols)] + ['| ' + ' | '.join(esc(c) for c in r) + ' |' for r in rows])


def shells(*, json_: bool = False, gap_seconds: float = 2):
    """Inspect live and recently ended agent background shells (read-only)."""
    from bossy.lib import supervise_resources as sr
    sst = jsonio.read_json(paths.kit_path('supervise-state'), {}) or {}
    now0 = _D.now()
    sw = sr.shell_sweep(sst, now0, gap_seconds=gap_seconds, read_only=True, sample_all=True)
    n0 = int((now0.timestamp() + 62135596800) * 1e7)
    ended = sorted((v for v in ((sst.get('shells') or {}).values()) if isinstance(v, dict) and v.get('ended')), key=lambda v: -int(v['ended']))
    ended = [{'owner': str(v.get('owner') or ''), 'short': str(v.get('short') or ''), 'endedMin': round((n0 - int(v['ended'])) / 6e8), 'killed': bool(v.get('killed')),
              'last': str(v.get('last') or '')} for v in ended]
    rows, flags = list(sw.get('rows') or []), list(sw.get('flags') or [])
    if json_:
        print(json.dumps({'at': stamp(now0), 'live': rows, 'ended': ended, 'flags': flags}, ensure_ascii=False, indent=2, default=str))
        return 0
    if not rows and not ended:
        print('shells: none running')
        return 0

    def c(t, m):
        t1 = re.sub(r'\s+', ' ', str(t or '')).strip()
        return t1[:m - 1] + '…' if len(t1) > m else t1
    if rows:
        rs = sorted(rows, key=lambda r: (r.get('state') == 'running', -num(r.get('age'))))
        print(_md_table(['PID', 'Owner', 'Age min', 'State', 'CPU now', 'CPU s', 'IO MB', 'Quiet min', 'Output', 'Command', 'Last line'],
                        [[r.get('pid'), c(r.get('owner'), 30), r.get('age'), r.get('state'), f"{r['cpuNow']}%" if r.get('cpuNow') is not None else '—', r.get('cpu'),
                          r['ioMB'] if r.get('ioMB') is not None else '—', r.get('quiet'), f"{r['outKB']} KB, {r.get('outAge')} min ago" if r.get('outKB') is not None else '—',
                          c(r.get('short'), 60), c(r.get('last'), 80)] for r in rs]))
    if ended:
        print('')
        print(f"ended (last {_g(param('supervise.finishedMinutes', 30))} min):")
        print(_md_table(['Owner', 'Ended min ago', 'Command', 'Last line'],
                        [[c(e['owner'], 30), f"{e['endedMin']}{' (killed)' if e['killed'] else ''}", c(e['short'], 60), c(e['last'], 80)] for e in ended]))
    for fl in flags:
        print(f"{fl.get('level')} · {fl.get('what')} -> {fl.get('action')}")
    return 0


# ---- parity + faults: the catch-up ACTs (a kitbag next count, cached), off while a matching kitty is live
def _board(sw):
    b = getattr(sw, 'board_active', None) if sw is not None else None
    return b if b is not None else json_dir(paths.kit_path('board'))


def kitty_on(board, rx):
    """Return True if a live kitty session (beat within supervise.kittyLiveHours) matches `rx`."""
    hrs = param('supervise.kittyLiveHours', 6)
    now = _D.now()
    return any(b.get('status') != 'left' and dt(b.get('beat')) and (now - dt(b['beat'])).total_seconds() / 3600 < hrs and
               (b.get('type') == 'kitty' or re.match(r'(?i)^kitty', str(b.get('agent') or ''))) and re.search(rx, f"{b.get('run') or ''} {b.get('subject') or ''}", re.I)
               for b in board if b)


def _kitbag(*args, timeout=120):
    return proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(config.conf().kit, 'kitlib', 'bossy', 'kitbag.py'), *args], timeout)


def supervise_flags_parity(auto_fix=False, sw=None):
    """Supervise hook: raise ACT when steps.flags.parity is on, parity cells remain open, and no parity kitty is live."""
    if str(config.setting('steps.flags.parity', 'off') or 'off') != 'on' or kitty_on(_board(sw), 'parity'):
        return []
    kit = config.conf().kit
    pj = osp.join(kit, 'kitlib', 'crafty', 'parity.json')
    cf = osp.join(paths.kit_path('cache', create=True), 'parity-next.json')
    head = proc.run_exe('git', ['-C', kit, 'rev-parse', 'HEAD'], 30).out.strip()
    key = f"{head}|{int((osp.getmtime(pj) + 62135596800) * 1e7) if osp.exists(pj) else ''}"
    c = jsonio.read_json(cf)
    if isinstance(c, dict) and c.get('key') == key:
        n = int(num(c.get('n')))
    else:
        m = re.search(r'parity next: (\d+) open', str(_kitbag('parity', 'next', '--n', '0').out or ''))
        if not m:
            return []
        n = int(m.group(1))
        jsonio.write_atomic(cf, json.dumps({'key': key, 'n': n}, separators=(',', ':')))
    if n:
        return [{'level': 'ACT', 'what': f'PARITY next batch: {n} open cell(s), no parity kitty live',
                 'action': 'Spawn ONE kitty (kind build, subject parity, low priority): kitbag.py parity next --n 5, close those cells, a test each, push (bossy K1).'}]
    return []


def supervise_flags_faults(auto_fix=False, sw=None):
    """Supervise hook: raise ACT when open script faults exist and no script-fault kitty is live (cached scan)."""
    if kitty_on(_board(sw), 'script-?fault'):
        return []
    cf = osp.join(paths.kit_path('cache', create=True), 'faults-next.json')
    c = jsonio.read_json(cf)
    nt = int((time.time() + 62135596800) * 1e7)   # .NET UTC ticks: the ps1 writer's cache stays readable
    kit = config.conf().kit
    head = proc.run_exe('git', ['-C', kit, 'rev-parse', 'HEAD'], 30).out.strip()
    if isinstance(c, dict) and c.get('ticks') and c.get('head') == head and (nt - int(c['ticks'])) / 6e8 < param('scriptFaults.scanMinutes'):
        n, top = int(num(c.get('n'))), str(c.get('top') or '')
    else:
        out = str(_kitbag('faults', 'next', '--n', '1', timeout=240).out or '')   # param-ok: hang bound
        m = re.search(r'faults next: (\d+) open', out)
        if not m:
            return []
        n, top = int(m.group(1)), re.sub(r' · .*$', '', re.split(r'\r?\n', out)[0])
        jsonio.write_atomic(cf, json.dumps({'ticks': nt, 'head': head, 'n': n, 'top': top}, separators=(',', ':')))
    lag = proc.run_exe('git', ['-C', kit, 'rev-list', '--count', 'HEAD..origin/main', '--', 'kitlib/bossy/kitbag_admin.py'], 30).out.strip() if n else ''
    if lag.isdigit() and int(lag):   # its open items may be closed there (kitty-script-9: 6 of 6 were); a git error: ACT as before
        return [{'level': 'WATCH', 'what': f"SCRIPT-FAULTS held: the live clone lags origin/main by {lag} commit(s) on its fault table ({n} open may be closed there)",
                 'action': 'Pull the live clone (git -C <kit> pull --ff-only) when nothing runs; the next tick rescans.'}]
    if n:
        return [{'level': 'ACT', 'what': f"SCRIPT-FAULTS: {n} open recurring failure(s) of agents' commands, no fault kitty live (top: {top})",
                 'action': 'Spawn ONE kitty (kind fix, subject script-faults, low priority): kitbag.py faults next --n 5; per class a guard (crafty lib/guard_scripts.py), helper, lint or doc line, its prevention + since in kitbag_admin.py FAULT_CLASSES, a test each, bossy.py learn; push (bossy K1).'}]
    return []


def silent_run(name, silent_hours, quiet, now):
    """Flag runs silent 2+ days with unfinished agents (emits WATCH once via quiet state)."""
    if silent_hours < 48:
        quiet.pop(name, None)   # alive again: a later silence flags anew
        return {'skip': False, 'flag': None}
    flag = None
    if name not in quiet:
        quiet[name] = stamp(now)
        flag = {'level': 'WATCH', 'what': f'run {name} silent {int(silent_hours / 24)} days with unfinished agents',
                'action': f'Resume it (bossy.py recover -RunId {name}) or let it go: this flag does not repeat'}
    return {'skip': True, 'flag': flag}


# ---- cards: render inside supervise_resources.format_supervise_html with its helpers h (h.e, h.n1, h.at, h.st, h.j, h.fold, h.icv ...:
# the ps1's dynamic scope); every heatmap: hour_head over heat_cells rows, rows through heat_rows (idle rows folded), the card through h.fold
_ENC = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}
_IC = 'en'


ps = fmt.ps_str   # "$v" as the legacy kit printed it


def enc(x):
    """[Net.WebUtility]::HtmlEncode("$x"): & < > " ' and chars 160-255 / beyond the BMP as &#n;."""
    return _ENC_RX.sub(lambda m: _ENC.get(m.group()) or f'&#{ord(m.group())};', ps(x))   # one regex pass, not a per-char join (~1.4 s a render)


_ENC_RX = re.compile('[&<>"\'\u00a0-\u00ff\U00010000-\U0010ffff]')


def fnum(x, fmt='0.#'):
    """([double]$x).ToString('0.#' | '0.##' | '0'): half away from zero on the exact value, no trailing zeros."""
    import decimal
    nd = len(fmt.split('.')[1]) if '.' in fmt else 0
    q = decimal.Decimal(num(x)).quantize(decimal.Decimal(1).scaleb(-nd), rounding=decimal.ROUND_HALF_UP)
    s = format(q, 'f')
    if '.' in s:
        s = s.rstrip('0').rstrip('.')
    return '0' if s in ('-0', '') else s


def n1(x):
    return fnum(x)


def rnd(x, nd=0):
    """[math]::Round(x[, nd]): to even."""
    r = round(num(x), nd)
    return int(r) if nd == 0 else r


def iso_o(t):
    """A local datetime's ToString('o'): 7 fraction digits and the local offset."""
    a = t.astimezone() if t.tzinfo is None else t
    off = a.strftime('%z')
    return t.strftime('%Y-%m-%dT%H:%M:%S.') + f'{t.microsecond:06d}0' + f'{off[:3]}:{off[3:]}'


def hour_head(h0, clock=False):
    """Format hour-of-day header labels every 6 hours, ending with 'now' unless rendered in clock mode."""
    out = []
    for hi in range(23 if clock else 18):
        t = h0 + _TD(hours=hi)
        if t.hour % 6 == 0:
            out.append(f"<b style='grid-column:{hi + 1}/span {min(3, 24 - hi)}'>{t.strftime('%H')}</b>")
    if not clock:
        out.append("<b class=nw style='grid-column:21/span 4'>now</b>")
    return ''.join(out)


def drive_writes(days):
    """Read per-drive write GB totals from the configured CSV log."""
    import csv as csvm
    c = config.setting('writes.drives', None) or {}
    f = str(c.get('csv') or '') if isinstance(c, dict) else ''
    out = {}
    if not f or not osp.exists(f):
        return out
    col = lambda k, d: str(c.get(k) or '') or d
    tc, dc, gc, nm = col('time', 'Time'), col('drive', 'Drive'), col('gb', 'WriteGB'), c.get('names') or {}
    want = set(days)
    with open(f, encoding='utf-8-sig', errors='replace', newline='') as fh:   # the sampler appends meanwhile
        rows = list(csvm.DictReader(fh))
    for r in rows:
        tv = str(r.get(tc) or '')
        m = re.match(r'^\d{4}-\d\d-\d\d', tv)
        dd = m.group(0) if m else (dt(tv).strftime('%Y-%m-%d') if dt(tv) else '')
        if dd not in want:
            continue
        dv = str(r.get(dc) or '')
        lb = str(nm.get(dv) or '') or dv
        try:
            g = float(str(r.get(gc) or ''))
        except ValueError:
            continue
        out.setdefault(lb, {})
        out[lb][dd] = out[lb].get(dd, 0.0) + g
    return out


def _sum(vs):
    return sum(num(v) for v in vs if v is not None)


def disk_day_rows(h, w, drives=(), ddays=()):
    """Build the Disk heatmap row group for Trends (writers, per-drive writes, and free space)."""
    e = enc
    w = w or {}
    drv = [d for d in drives or [] if d and any(x is not None for x in d.get('free') or [])]
    ds = [d for d in w.get('days') or [] if d]
    if not ds and not drv:
        return []
    drop_gb = num(param('writes.freeDropWarnGB'))
    gbt = lambda v: f'{rnd(num(v) * 1024)} MB' if num(v) < 1 else f'{n1(v)} GB'
    fgb = lambda v: str(rnd(v)) if num(v) >= 100 else n1(v)
    by_d = {dt(dy.get('d')).strftime('%Y-%m-%d'): dy for dy in ds if dt(dy.get('d'))}
    dk = sorted(set(x for x in list(ddays) + list(by_d) if x))
    last = dt(w.get('last')) if w.get('last') else None
    wv, wsb, wtp = [], [], []
    for d in dk:
        dy = by_d.get(d)
        cov = bool(dy) and any(round(num((x or [0, 0, 0, 0])[3] if len(x or []) > 3 else 0)) or num((x or [0])[0]) > 0 for x in dy.get('h') or [])
        if not cov:   # a day no sample covered: no value, never 0
            wv.append(None)
            wsb.append('')
            wtp.append('no samples')
            continue
        kp = rnd(100 * min(1.0, num(dy.get('k')) / num(dy.get('m')))) if num(dy.get('m')) > 0 else 0
        hs = list(dy.get('h') or [])
        top = sorted([{'h': i, 'm': num(hv[0]), 'w': ps(hv[2] if len(hv) > 2 else '')} for i, hv in enumerate(hs) if hv and num(hv[0]) > 0], key=lambda x: -x['m'])[:3]
        wv.append(num(dy.get('m')))
        wsb.append(f'linear-gradient(90deg,var(--k3) 0% {kp}%,var(--slate) {kp}% 100%)')
        tops = ', '.join(f"{x['h']:02d}:00 {gbt(x['m'])}{f' ({x['w']})' if x['w'] else ''}" for x in top)
        wtp.append(f"{gbt(dy.get('m'))} written, {gbt(dy.get('k'))} kit-owned ({kp}%){f' · top hours: {tops}' if top else ''}")
    rows = [{'n': 'Writers GB', 'mk': 'disk-written-day', 'd': dk, 'v': wv, 'sb': wsb, 'tips': wtp, 'fmt': n1, 't': n1(_sum(wv)),
             'title': "GB the writing processes wrote per day (write tracer, else est. process I/O; the drives' own totals: the drive rows); the bar: kit-owned share; 7 d: sum"}]
    dw = drive_writes(dk)
    for lb in sorted(dw):
        dv = [round(dw[lb][d], 1) if d in dw[lb] else None for d in dk]
        rows.append({'n': f'{lb} written GB', 'mk': f'disk-drive-{lb}', 'd': dk, 'v': dv, 'fmt': n1, 't': n1(_sum(dv)),
                     'title': f"GB drive {lb} really wrote per day (writes.drives: the drive's own counter, exact); 7 d: sum",
                     'tips': ['no drive sample that day' if x is None else f'{n1(x)} GB written by {lb} (drive counter)' for x in dv]})
    dl = list(ddays)
    for dv in drv:
        fr = [(dv['free'][dl.index(d)] if dl.index(d) < len(dv['free']) else None) if d in dl else None for d in dk]
        frv = [num(x) for x in fr if x is not None]
        lo = min(frv) if frv else 0.0
        dd = [num(fr[i]) - num(fr[i - 1]) if i and fr[i] is not None and fr[i - 1] is not None else None for i in range(len(dk))]
        nm = re.sub(r'^disk ', '', ps(dv.get('n')))
        tx = [(fgb(fr[i]) + (('▼' if dd[i] < 0 else '▲') + n1(abs(dd[i])) if dd[i] is not None and abs(dd[i]) >= 0.05 else '')) if fr[i] is not None else '' for i in range(len(dk))]
        tips = []
        for i in range(len(dk)):
            if fr[i] is None:
                tips.append('no free-space sample that day')
                continue
            ch = f", {'down' if dd[i] < 0 else 'up'} {n1(abs(dd[i]))} GB vs the day before" if dd[i] is not None else ''
            tips.append(f"{n1(fr[i])} GB free{ch}{' · the lowest of the week' if num(fr[i]) <= lo else ''}")
        rows.append({'n': f'{nm} free', 'mk': f"disk-free-{ps(dv.get('n'))}", 'd': dk, 'v': fr, 'keep': True, 't': fgb(dv.get('fnow')),
                     'title': f"{ps(dv.get('n'))}: free GB at the day's last sample; ▼ / ▲ = change vs the day before, amber = a drop of {n1(drop_gb)} GB or more; 7 d: free now",
                     'tx': tx, 'dt': ['warn' if dd[i] is not None and -dd[i] >= drop_gb else '' for i in range(len(dk))], 'tips': tips})
    tot = _sum(d.get('m') for d in ds)
    tot_k = _sum(d.get('k') for d in ds)
    stale = last and (h.at - last).total_seconds() / 60 > 2 * num(param('supervise.heartbeatMinutes'))
    fn = ' · '.join(f"{re.sub(r'^disk ', '', ps(x.get('n')))} {fgb(x.get('fnow'))} GB" for x in drv)
    d_tot = _sum(v for lb in dw for v in dw[lb].values() if v is not None) if dw else None   # the drives' own counters: the tile's source too
    sm = ((f"{gbt(d_tot)} written by the drives in 7 days · writers traced {gbt(tot)}" if d_tot else f"{gbt(tot)} written in 7 days")
          + f" (kit {gbt(tot_k)}, {rnd(100 * tot_k / tot) if tot > 0 else 0}% of the traced)" + (f' · free now {fn}' if drv else '')
          + (f" · no samples since {last.strftime('%H:%M')}" if stale else ''))
    kv = [num(by_d[x].get('k')) if wv[i] is not None else None for i, x in enumerate(dk)]   # kit-owned GB, the days with a written value
    return [{'hd': 'Disk', 'g': 'disk', 'ex': e(sm), 'pick': [{'l': 'GB written', 'mk': ['disk-drive-'] if dw else ['disk-written-day'], 'fmt': n1}, {'l': 'kit GB', 'd': dk, 'v': kv, 'fmt': n1}]}] + rows


def heat_cell(a, text, tip, now, b=-1, btext=''):
    """Render a single heatmap cell shaded by `--a` (or split top/bottom `--a`/`--b` when `b >= 0`)."""
    hc = lambda s: ' hi' if s >= 55 else ''
    a, b = int(a), int(b)
    if not now and a <= 0 and not text and b <= 0 and not btext:
        return '<i></i>'   # an idle hour: a bare cell, no tooltip (page weight)
    if b < 0:
        cl = f"{'nw' if now else ''}{hc(a)}".strip()
        ca = f" class='{cl}'" if ' ' in cl else (f' class={cl}' if cl else '')
        return f"<i{ca} style='--a:{a}%' title='{enc(tip)}'>{enc(text)}</i>"
    return f"<i{' class=nw' if now else ''} style='--a:{a}%;--b:{b}%' title='{enc(tip)}'><span class='t{hc(a)}'>{enc(text)}</span><span class='u{hc(b)}'>{enc(btext)}</span></i>"


def heat_cells(hours, h0, aria, tip, cell=None, cls='', now_at=23):
    """Render a 24-cell hourly heatmap strip with `now_at` highlighted."""
    hs = list(hours or [])
    out = []
    for hi in range(24):
        hv = list(hs[hi]) if hi < len(hs) and isinstance(hs[hi], (list, tuple)) else ([hs[hi]] if hi < len(hs) else [0, 0, 0, ''])
        cv = list(cell(hv)) if cell else [heat_shade(num(hv[1] if len(hv) > 1 else 0) / 60), heat_num(hv[1] if len(hv) > 1 else None)]
        tp = f"{(h0 + _TD(hours=hi)).strftime('%H:00')}{' (now)' if hi == now_at else ''} · {tip(hv)}"
        if len(cv) >= 4:
            out.append(heat_cell(cv[0], ps(cv[1]), tp, hi == now_at, cv[2], ps(cv[3])))
        else:
            out.append(heat_cell(cv[0], ps(cv[1]), tp, hi == now_at))
    return f"<span class='gs hm{f' {cls}' if cls else ''}' role=img aria-label='{enc(aria)}'>{''.join(out)}</span>"


def heat_busy(hours, busy=None, last=12):
    """Return True if any of the last 12 heatmap cells contain nonzero data."""
    busy = busy or (lambda c: num((c if isinstance(c, (list, tuple)) else [c])[0] if (c if isinstance(c, (list, tuple)) else [c]) else 0) > 0)
    hs = list(hours or [])
    return any(busy(hs[i]) for i in range(max(0, len(hs) - last), len(hs)))


def heat_rows(rows, what='rows', span='12 h'):
    """Render busy heatmap rows openly and collapse idle rows into one expandable summary."""
    rs = [r for r in rows or [] if r]
    on = [r for r in rs if r.get('busy')]
    off = [r for r in rs if not r.get('busy')]
    s = ''.join(r['html'] for r in on)
    if off:
        s += f"<button type=button class=gkx data-k='{enc(what)}' aria-expanded=false>{len(off)} idle {enc(what)} · no data in {span}</button><div class=gki>{''.join(r['html'] for r in off)}</div>"
    return s


def heat_count(rows):
    rs = [r for r in rows or [] if r]
    return f"{len([r for r in rs if r.get('busy')])} of {len(rs)} busy"


def compact_num(v):
    """Format large counts compactly (`12k`, `3.4M`, `1.2B`, `4.9k`, or standard heat_num below 1k)."""
    if v is None:
        return ''
    d = num(v)
    if d >= 999.95e6:
        return fnum(d / 1e9) + 'B'
    if d >= 999.5e3:
        return fnum(d / 1e6) + 'M'
    if d >= 1e4:
        return f'{rnd(d / 1e3)}k'
    if d >= 999.5:
        return fnum(d / 1e3) + 'k'
    return heat_num(d)


def _ix(v, i):
    v = v if isinstance(v, (list, tuple)) else ([] if v is None else [v])
    return v[i] if i < len(v) else None


def day_heat(rows, dates, what, tot_label='7 d'):
    """Render the multi-day Trends heatmap grid with collapsible row groups and per-group idle row folding."""
    nd = len(dates or [])
    if not nd:
        return ''
    cn = f"style='--n:{nd}'"

    def dl(i):
        if i == nd - 1:
            return 'today'
        t = dt(dates[i])
        return t.strftime('%a %d') if t else ps(dates[i])
    head = (f"<div class='gk gh'><span class=gn>{enc(what)}</span><span class='gs0 hrs dy' {cn} aria-hidden=true>"
            + ''.join(f"<b{' class=nw' if i == nd - 1 else ''}>{dl(i)}</b>" for i in range(nd)) + f"</span><span class=gc><small>{enc(tot_label)}</small></span></div>")
    us = None
    rs = []
    for r in [r for r in rows or [] if r]:
        if r.get('hd'):
            rs.append({'hd': r})
            continue
        vs = [_ix(r.get('v'), i) for i in range(nd)]
        mx = max(1e-9, max([num(v) for v in vs if v is not None] + [0]))
        if r.get('sk') and us is None:
            from bossy.lib import usage as us
        cells = []
        tx = ''
        for i in range(nd):
            v = vs[i]
            fmt = r.get('fmt')
            if r.get('tx'):
                tx = ps(_ix(r['tx'], i))
            elif v is None or (num(v) == 0 and not r.get('zero')):
                tx = ''
            else:
                tx = ps(fmt(v)) if fmt else compact_num(v)
            tp = f"{dates[i]}{' (today)' if i == nd - 1 else ''} · {r.get('n')}: " + (ps(_ix(r['tips'], i)) if r.get('tips') else ('no data' if v is None else (tx or '0')))
            nw = ' nw' if i == nd - 1 else ''
            if r.get('sb') and v is not None and ps(_ix(r['sb'], i)):   # sb: a stacked bar per day
                a0 = heat_shade(num(v) / mx)
                cells.append(f"<i class='sdc{' hi' if a0 >= 55 else ''}{nw}' style='--a:{a0}%;--sb:{_ix(r['sb'], i)}' title='{enc(tp)}'>{enc(fmt(v) if fmt else compact_num(v))}</i>")
                continue
            if r.get('sk') and v is not None:   # a split row: one number = the sum of the 4 parts, the parts a stacked bar under it
                sp4 = us.split_parts(_ix(r.get('so'), i), r['sk'])
                if sp4.get('ok'):
                    vt = _sum(p.get('v') for p in sp4['p4'])
                    a0 = heat_shade(vt / mx)
                    cv = {'out': '--slate', 'in': '--k2', 'cw': '--k3', 'cr': '--k4'}
                    acc, stops = 0.0, []
                    for p in sp4['p4']:
                        a1 = acc
                        acc += 100 * max(0.0, num(p.get('v'))) / vt if vt > 0 else 0
                        stops.append(f"var({cv.get(p.get('k'), '')}) {ps(round(a1, 2))}% {ps(round(acc, 2))}%")
                    txt = (fmt(vt) if fmt else compact_num(vt)) if vt > 0 else ''
                    cells.append(f"<i class='sdc{' hi' if a0 >= 55 else ''}{nw}' style='--a:{a0}%;--sb:linear-gradient(90deg,{','.join(stops)})' title='{enc(tp)}'>{enc(txt)}</i>")
                    continue
            sh = int(num(_ix(r['sh'], i))) if r.get('sh') else (0 if v is None else heat_shade(num(v) / mx))
            c = heat_cell(sh, tx, tp, i == nd - 1 and not (r.get('quiet') and v is None))   # quiet: an idle today is not outlined
            if r.get('dd') and ps(_ix(r['dd'], i)):
                c = re.sub('^<i', f"<i data-d={_ix(r['dd'], i)}", c)
            if r.get('dt') and ps(_ix(r['dt'], i)):
                c = re.sub('^<i', f"<i data-t={_ix(r['dt'], i)}", c)
            if r.get('fv') and tx and ps(_ix(r['fv'], i)):
                c = re.sub('^<i', lambda m: f"<i tabindex=0 role=button data-ft='{enc(r.get('ft'))}' data-fv='{enc(_ix(r['fv'], i))}'", c)
            cells.append(c)
        busy = bool(r.get('keep')) or any(v is not None and num(v) > 0 for v in vs)
        now = None   # today-only: its value in the group line, no grid row, until a 2nd day has data
        if not r.get('keep') and nd > 1 and vs[nd - 1] is not None and not any(v is not None for v in vs[:nd - 1]):
            now = {'tx': f"{r.get('n')} {tx}" if tx else None}
        sub = f"<small>{r['subh']}</small>" if r.get('subh') else (f"<small>{enc(r['sub'])}</small>" if r.get('sub') else '')
        mk = f""" data-mk='{re.sub(r"[^\w.:-]", "-", ps(r["mk"]))}'""" if r.get('mk') else ''
        cls = f" {r['cls']}" if r.get('cls') else ''
        rs.append({'busy': busy, 'n': ps(r.get('n')), 't': ps(r.get('t')), 'now': now, 'mk': ps(r.get('mk')), 'vs': vs, 'so': r.get('so'),
                   'html': (f"<div class={"'gk gl0'" if r.get('gl') else 'gk'}{mk}><span class=gn{f" title='{enc(r['title'])}'" if r.get('title') else ''}{' translate=no' if r.get('id') else ''}>{enc(r.get('n'))}{sub}</span>"
                            f"<span class='gs hm dy{cls}{' sbr' if r.get('sk') or r.get('sb') else ''}' {cn} role=img aria-label='{enc(f'{ps(r.get('n'))} per day, {nd} days')}'>{''.join(cells)}</span>"
                            f"<span class='gc{' z' if ps(r.get('t')) in ('', '0', '—') else ''}'>{enc(ps(r.get('t')))}</span></div>")})
    segs = [{'hd': None, 'rows': []}]
    for x in rs:
        if x.get('hd'):
            segs.append({'hd': x['hd'], 'rows': []})
        else:
            segs[-1]['rows'].append(x)
    body = []
    for sg in segs:
        if not sg['hd']:
            body.append(heat_rows(sg['rows'], 'rows', f'{nd} days'))
            continue
        h0 = sg['hd']
        hr = heat_rows([x for x in sg['rows'] if not x.get('now')], 'rows', f'{nd} days')
        now_tx = [x['now']['tx'] for x in sg['rows'] if x.get('now') and x['now'].get('tx')]
        sm = ps(h0['ex']) if h0.get('ex') else enc(' · '.join(f"{x['n']} {x['t']}" for x in [x for x in sg['rows'] if x.get('busy') and not x.get('now') and x['t'] not in ('', '—')][:3]))
        if now_tx:
            sm = f"{f'{sm} · ' if sm else ''}now: {enc(' · '.join(now_tx))}"
        gcn = f"<span class=gcn>{enc(h0.get('cn'))}</span>" if ps(h0.get('cn')) != '' else ''
        g_id = re.sub(r'[^\w-]', '-', ps(h0.get('g')))
        pk = day_pick(h0.get('pick'), sg['rows'], dates)
        if not pk:
            body.append(f"<div class=rgg data-g='dg-{g_id}'><div class='gk rgh dgh'><button type=button class=rgb aria-expanded=true><span class=gn0>{enc(h0.get('hd'))}</span>{gcn}{f'<span class=fsm>{sm}</span>' if sm else ''}</button></div>{hr}</div>")
            continue
        # two totals per day, folded or open (owner 2026-12-06): top / bottom line as the Runs cells; the long line: the name's hover tip
        (l1, v1, f1, t1), (l2, v2, f2, t2) = pk
        m1, m2 = max([1e-9] + [num(v) for v in v1 if v is not None]), max([1e-9] + [num(v) for v in v2 if v is not None])
        why = lambda lb, v, f: f'{lb} {f(v)}' if v is not None else f'{lb}: no record that day'   # the popover: a title row, then a value row each
        cells = ''.join(heat_cell(heat_shade(num(v1[i]) / m1) if v1[i] else 0, f1(v1[i]) if v1[i] else '', f"{dates[i]}{' (today)' if i == nd - 1 else ''} · "
                                  f"{ps(h0.get('hd'))}\n{why(l1, v1[i], f1)}\n{why(l2, v2[i], f2)}", i == nd - 1,
                                  heat_shade(num(v2[i]) / m2) if v2[i] else 0, f2(v2[i]) if v2[i] else '') for i in range(nd))
        tip = re.sub('<[^>]+>', '', html.unescape(sm)) if sm else ''
        body.append(f"<div class=rgg data-g='dg-{g_id}'><div class='gk rgh dgh'><span class=gn{f' title={chr(39)}{enc(tip)}{chr(39)}' if tip else ''}><button type=button class=rgb aria-expanded=true>"
                    f"<span class=gn0>{enc(h0.get('hd'))}</span>{gcn}<small>{enc(l1)} / {enc(l2)}</small></button></span>"
                    f"<span class='gs hm dy sp' {cn} role=img aria-label='{enc(f'{ps(h0.get("hd"))}: {l1} over {l2} per day, {nd} days')}'>{cells}</span>"
                    f"<span class='gc gc2' title='{enc(f'{tot_label}: {l1} {t1} · {l2} {t2}')}'><b>{enc(t1)}</b><small>{enc(t2)}</small></span></div>{hr}</div>")
    return f"<div class='gks w1 dyh'>{head}{''.join(body)}</div>"


def day_pick(pick, rows, dates):
    """A Per day group's two totals (owner 2026-12-06): pick = 2 x {l: label, mk: [row data-mk, a prefix ends with '-'] | d + v: dates and
    values, part: 'out' (a split row's output tokens), agg: 'sum' (default) | 'peak' (a snapshot), fmt}; rows: the group's rows ({mk, vs, so}).
    -> [(label, per-day values, fmt, 7 d text)] x 2, None when a pick has no data."""
    if not pick or len(pick) != 2:
        return None
    out = []
    for p in pick:
        fm = p.get('fmt') or compact_num
        if p.get('v') is not None:
            ix = {ps(d): i for i, d in enumerate(p.get('d') or dates)}
            vs = [_ix(p['v'], ix[ps(d)]) if ps(d) in ix else None for d in dates]
        else:
            hit = [r for r in rows if any(r['mk'] == k or (k.endswith('-') and r['mk'].startswith(k)) for k in p.get('mk') or [])]
            if not hit:
                return None
            vs = []
            for i in range(len(dates)):
                if p.get('part'):
                    from bossy.lib import usage as us
                    xs = [sum(num(q.get('v')) for q in sp4['p4'] if q.get('k') == p['part']) for r in hit for sp4 in [us.split_parts(_ix(r.get('so'), i), 'tokens')] if sp4.get('ok')]
                else:
                    xs = [num(_ix(r['vs'], i)) for r in hit if _ix(r['vs'], i) is not None]
                vs.append(sum(xs) if xs else None)
        have = [num(v) for v in vs if v is not None]
        tot = (max(have) if p.get('agg') == 'peak' else sum(have)) if have else None
        out.append((ps(p.get('l')), vs, fm, fm(tot) if tot is not None else '—'))
    return out


def tiles(ts):
    """Render summary stat tiles `{v, u, l, t, tip, mk}` with sentence-case captions and tooltips."""
    out = []
    for t in [t for t in ts or [] if t]:
        v = ps(t.get('v'))
        tip = t.get('tip') or f"{t.get('l')}: {v}{ps(t.get('u'))}"
        out.append(f"<div class='tl{f' {t['t']}' if t.get('t') else ''}{' z' if re.match(r'^(0|—)( |$)', v) else ''}'{f' data-mk={t['mk']}' if t.get('mk') else ''} title='{enc(format_label(tip))}'>"
                   f"<b>{enc(v)}{f'<small>{enc(t['u'])}</small>' if t.get('u') else ''}</b><span>{enc(format_label(t.get('l')))}</span></div>")
    return f"<div class=tls>{''.join(out)}</div>"


def stack_bar(parts, mx, aria, unit='GB'):
    """Render one proportional stacked bar with legend."""
    pp = [p for p in parts or [] if p and num(p.get('v')) > 0]
    if mx <= 0 or not pp:
        return ''
    bar = ''.join(f"<i class={p['c']} style='width:{n1(100 * min(mx, num(p['v'])) / mx)}%' title='{enc(f'{p['l']}: {n1(p['v'])} {unit}')}'></i>" for p in pp)
    leg = ''.join(f"<span><i class={p['c']}></i>{enc(p['l'])} <b>{n1(p['v'])}</b> {unit}</span>" for p in pp)
    return f"<div class=skb><span class=skw role=img aria-label='{enc(aria)}'>{bar}</span><span class=skl>{leg}</span></div>"


def machine_top(h, gs, nw, mem_pct, mem_free, total_gb, floor):
    """Render Machine section summary tiles and RAM breakdown stacked bar."""
    gs, nw, j, st = gs or {}, nw or {}, h.j or {}, h.st or {}
    fr0 = min(num(total_gb), num(mem_free))
    fa = max(0.0, fr0 - floor)
    pr = min(fa, num(gs.get('ram')))
    fm = lambda v: '—' if v is None else n1(v)
    ram_bar = stack_bar([{'v': num(total_gb) - fr0, 'l': 'used', 'c': 'sk-u'}, {'v': pr, 'l': 'promised to builds', 'c': 'sk-p'},
                         {'v': fa - pr, 'l': 'free above the floor', 'c': 'sk-f'}, {'v': min(fr0, floor), 'l': 'floor (kept free)', 'c': 'sk-r'}],
                        num(total_gb), f'RAM of {n1(total_gb)} GB') if total_gb and mem_free is not None else ''
    gq = round(num(gs.get('queued'))) if gs else round(num(nw.get('gq')))
    gw = num(gs.get('waitMax')) if gs else num(nw.get('gw'))


    def opt(fn):
        try:
            return fn()
        except Exception:   # no models config: no tile
            return None
    from crafty.lib import local_model
    from _kit import test_slots
    lms, roc, tsl = opt(local_model.local_model_seats), opt(local_model.run_on_counts), opt(test_slots.status)
    mp = num(mem_pct) if mem_pct is not None else None
    ts = [{'v': fm(mem_pct), 'u': '%', 'l': 'RAM used', 't': 'act' if mp is not None and mp >= 90 else ('watch' if mp is not None and mp >= 75 else None)},
          {'v': round(num(gs.get('running'))) if gs else fm(nw.get('gr')), 'l': 'builds running'}, {'v': gq, 'l': 'builds queued', 't': 'watch' if gq >= 6 else None},
          {'v': round(num(gs.get('today'))), 'l': 'builds today'} if gs else None, {'v': n1(gw), 'u': ' min', 'l': 'longest gate wait', 't': 'act' if gw >= 30 else None},
          {'v': f"{fm(nw.get('seats'))} / {fm(nw.get('seatsMax'))}", 'l': 'QA seats'} if nw.get('seatsMax') is not None else None]
    if lms:
        hl = lms.get('holders') or []
        ts.append({'v': f"{ps(lms.get('used'))} / {ps(lms.get('max'))}", 'l': f"local model seats · {ps(lms.get('mode'))}", 't': 'watch' if num(lms.get('used')) >= num(lms.get('max')) else None,
                   'tip': f"local model seats: clients on the local model server now (crafty.py local, lease local-model) of models.local.maxConcurrent {ps(lms.get('max'))}; mode {ps(lms.get('mode'))} (models.mode; KIT_MODEL_MODE in a session crafty.py local started){': ' + ', '.join(hl) if hl else ''}"})
    if tsl:
        rows = [f"slot {r['slot']} {r['kind']} {ps(r['branch'] or r['holder'])} tree {ps(r['tree'])} {ps(r['ageMin'])} min" + (f" (runner gone, freed in {r['graceLeft']} min)" if r['graceLeft'] is not None else '')
                for r in tsl['rows']]
        q = tsl['queued']
        ts.append({'v': f"{tsl['used']} / {tsl['max']}", 'l': 'kit test slots' + (f' · {q} queued' if q else ''), 't': 'watch' if q else None,
                   'tip': f"kit test slots (kitTests.slots; _kit/test_slots.py): one kit_tests.py worker each, the land train first{': ' + '; '.join(rows) if rows else ''}"})
    if roc:
        fb = roc.get('fallbacks')
        ts.append({'v': f"{ps(roc.get('local'))} / {ps(roc.get('cloud'))}", 'l': f"runOn local / cloud{f' · {ps(fb)} fallbacks 24 h' if fb else ''}", 't': 'watch' if fb else None,
                   'tip': f"models.runOn units (crafty.py local status): {ps(roc.get('local'))} on the local model, {ps(roc.get('cloud'))} on the cloud (models.mode {ps(roc.get('mode'))}); local runs that fell back to the cloud in 24 h: {ps(fb)}{f', last {ps(roc.get('last'))}' if roc.get('last') else ''}"})
    ts += [{'v': f"{ps(gs.get('leased'))} / {ps(gs.get('lanes'))}", 'l': 'phone lanes leased'} if gs.get('lanes') else None,
           {'v': gs.get('emulators'), 'l': 'emulators running'} if gs.get('emulators') else None,
           {'v': gs.get('browsers'), 'l': f"test browsers · {n1(gs.get('browserGB'))} GB"} if gs.get('browsers') else None]
    ag_b = [ps(b.get('agent')) for b in j.get('boardLive') or [] if b] if j.get('boardLive') is not None else None   # an empty board: 0
    ag_n = len(ag_b) if ag_b is not None else len([a for a in j.get('agents') or [] if a and not re.search(r'\(workflow\)$', ps(a.get('name'))) and not re.match(r'^(FINISHED|STOPPED|CRASHED)', ps(a.get('state')))])
    ag_cap = round(num(param('supervise.manyAgents')))
    cpu = st.get('cpu') or {}
    svc = [s for s in cpu.get('svc') or [] if s]
    up = [ps(r.get('name')) for r in j.get('resources') or [] if r and r.get('kind') == 'env']
    grp = {}
    for s in svc:
        grp.setdefault(ps(s).split(' · ')[0], []).append(s)
    lanes = [f"{k} {len([x for x in g if x in up])}/{len(g)}" for k, g in grp.items()]
    cs = [s for s in cpu.get('samples') or [] if s and s.get('all') is not None]
    cpu0 = num(cs[-1]['all']) if cs else None
    cpu_pk = max(num(s['all']) for s in cs) if cs else None
    wr = st.get('writes') or {}
    wm = next((r for r in wr.get('rows') or [] if r and r.get('n') == 'whole machine'), None)
    wt = sorted([r for r in list(wr.get('rows') or []) + list(wr.get('more') or []) if r and r.get('n') not in ('whole machine', 'kit-owned', 'others') and num(r.get('day')) > 0], key=lambda r: -num(r.get('day')))
    wt = wt[0] if wt else None
    src = "writes.drives: the drives' own counters" if wm and wm.get('src') == 'drives' else f"disk-write monitor, {ps(wr.get('src'))}"
    ts += [{'v': f'{ag_n} / {ag_cap}', 'l': 'agents live', 't': 'watch' if ag_n >= ag_cap else None,
            'tip': f"agents live: {ag_n} now ({(f'working on the board (board show)' + (': ' + ', '.join(ag_b) if ag_b else '')) if ag_b is not None else 'the status rows'}) of supervise.manyAgents {ag_cap} (the heartbeat speeds up at it; lane stops under memory pressure: localEnv.pressureStopsPerHour)"},
           {'v': f"{len([s for s in svc if s in up])} / {len(svc)}", 'l': 'lane services up', 'tip': f"lane services up: running now (Resources rows) of the configured ones (CPU stats svc): {' · '.join(lanes)}"} if svc else None,
           {'v': rnd(cpu0), 'u': '%', 'l': f'CPU now · 24 h peak {rnd(cpu_pk)}%', 't': 'act' if cpu0 >= 90 else ('watch' if cpu0 >= 75 else None),
            'tip': f"CPU now / 24 h peak: the machine's CPU % per sweep sample (CPU stats, {len(cs)} samples in 24 h)"} if cs else None,
           {'v': n1(wm.get('day')), 'u': ' GB', 'l': 'disk written today', 'tip': f"disk written today: the whole machine ({src}){f'; top writer {ps(wt.get('n'))} {n1(wt.get('day'))} GB' if wt else ''}"} if wm else None]
    return f'{tiles(ts)}{ram_bar}'


def _fixed(x, nd):
    """([double]$x).ToString('0.00'): half away from zero, zeros kept."""
    import decimal
    return format(decimal.Decimal(num(x)).quantize(decimal.Decimal(1).scaleb(-nd), rounding=decimal.ROUND_HALF_UP), 'f')


def _div(a, b):
    """[double]a / [double]b: x/0 = Infinity, 0/0 = NaN (a shade of NaN is 0), never a ZeroDivisionError."""
    a, b = num(a), num(b)
    return a / b if b else (float('nan') if a == 0 else float('inf') * (1 if a > 0 else -1))


def _keys(o):
    return list(o.keys()) if isinstance(o, dict) else []


def _max0(vs):
    """(@($l) + 0 | Measure-Object -Maximum).Maximum."""
    return max([num(v) for v in vs if v is not None] + [0.0])


def lane_id(name):
    """ConvertTo-KitLaneId (crafty wt-pool): an old lane id -> today's."""
    from crafty.lib import wt_pool
    return wt_pool.lane_id(name)


def shown_name(kind, name, topic='', role=''):
    """Normalize a display label via `kitbag.name_shown`."""
    if not name:
        return ''
    bd = osp.join(paths.KITLIB, 'bossy')
    if bd not in sys.path:
        sys.path.append(bd)
    import kitbag
    return kitbag.name_shown(kind, name, topic, (), role)


def _flag_cells(f, fill=False):
    from crafty.lib import supervise_report
    return supervise_report.flag_cells(f, fill)


_ICONS = {'run': "<path fill=currentColor stroke=none d='M5 3.2v9.6L12.8 8z'/>",
          'queue': "<path fill=none d='M4.5 2h7M4.5 14h7M5.5 2v1.8c0 2 5 2.4 5 4.2s-5 2.2-5 4.2V14M10.5 2v1.8c0 2-5 2.4-5 4.2s5 2.2 5 4.2V14'/>",
          'today': "<path fill=none d='M3 8.6l3.2 3.1L13 4.6'/>", 'wait': "<circle fill=none cx=8 cy=8 r=6 /><path fill=none d='M8 4.6V8l2.3 1.6'/>",
          'stuck': "<path fill=none d='M8 2.2l6.3 11.3H1.7zM8 6.6v3.2M8 11.6v.1'/>",
          'ram': "<rect fill=none x=4 y=4 width=8 height=8 rx=1.2 /><path fill=none d='M6 1.6V4M10 1.6V4M6 12v2.4M10 12v2.4M1.6 6H4M1.6 10H4M12 6h2.4M12 10h2.4'/>"}


def format_icon(name, label=None):
    """Return an inline SVG icon with `<title>` tooltip using `currentColor`."""
    if name not in _ICONS:
        raise ValueError(f"format_icon: unknown icon '{name}'")
    lb = enc(name if label is None else label)
    return f"<svg class='ic i-{name} hit' viewBox='0 0 16 16' role=img aria-label='{lb}'><title>{lb}</title>{_ICONS[name]}</svg>"


_LC = r"\bclass=(?:'[^']*\b(?:gn0?|chip|hk|hc|k|tgn|bl|gcn|fsm|kleg|bdg|rk|knr)\b|(?:gn0?|chip|hk|hc|k|tgn|bl|gcn|fsm|kleg|bdg|rk|knr)\b)"


def label_case(page):
    """ConvertTo-KitLabelCase: label elements' first text node in sentence case; ids (translate=no), values, cells, tooltips stay."""
    def one(m):
        tg, at = m.group('tag'), m.group('at')
        if re.search(r'\btranslate=no\b', at, re.I):
            return m.group(0)
        pre = page[m.start() - 4:m.start()] if m.start() >= 4 else ''
        if tg in ('span', 'div', 'p', 'a', 'li') and not re.search(_LC, at, re.I) and not (tg == 'span' and not at and pre == '</b>'):
            return m.group(0)
        if tg == 'b':   # a column head only inside a .gs0 head row
            back = page[max(0, m.start() - 800):m.start()]
            if back.rfind("class='gs0") <= back.rfind('</span>'):
                return m.group(0)
        if tg == 'small' and not re.search(r'>$', pre):
            return m.group(0)
        old = m.group('t')
        new = format_label(old, humanize=bool(re.search(r'\bclass=tgn\b', at, re.I)))
        if new == old:
            return m.group(0)
        return f"<{tg}{at.replace(f"title='{old.strip()}'", f"title='{new.strip()}'")}>{new}"
    s = re.sub(r'<(?P<tag>th|button|summary|h[1-4]|li|small|b|span|div|p|a)(?P<at>(?:\s[^>]*)?)>(?P<t>\s*[a-z][^<>]*)', one, page)
    return re.sub(r'(<i\b[^>]*></i>)(\s*[a-z][^<>]*)', lambda m: m.group(1) + format_label(m.group(2)), s, flags=re.I)   # a key after its swatch


def flag_heat(h, fh):
    """Render ACT / WATCH / FIXED hourly flag heatmaps with per-kind sub-rows."""
    h0 = hour0(h.at)
    xs = []
    for b in [b for b in fh or [] if b]:
        hi = int((flag_hour(b.get('h')) - h0).total_seconds() // 3600) if flag_hour(b.get('h')) != _D.min else -1
        if hi < 0 or hi > 23:
            continue
        for x in [x for x in b.get('f') or [] if x]:
            k = ps(x.get('k'))
            if k in ('', 'other'):
                k = flag_kind(ps(x.get('t'))) or 'other'
            xs.append({'hi': hi, 'l': ps(x.get('l')), 'k': k, 'y': ps(x.get('y')), 't': ps(x.get('t'))})
    if not xs:
        return h.fold('flagmap', 'Flags · 24 h', 0, '', tag='h4', cls='sub st fhm')
    cnt = {}
    for x in xs:
        cnt[f"{x['l']}|{x['hi']}"] = cnt.get(f"{x['l']}|{x['hi']}", 0) + 1
    mx = max(1, max(cnt.values()))

    def cut(t):
        return t[:119].rstrip() + '…' if len(t) > 120 else t

    def mk(label, st, lvl, sub):
        lc = lvl.lower()
        hours = []
        for hi in range(24):
            inn = [x for x in st if x['hi'] == hi]
            hours.append([len(inn), _uniq([x['t'] for x in inn])])
        tot = len(_uniq([x['y'] for x in st]))

        def tip(hv):
            tx = [t for t in hv[1] if t]
            return f"{rnd(hv[0])} {label}" + (f": {' | '.join(cut(t) for t in tx[:6])}{f' +{len(tx) - 6} more' if len(tx) > 6 else ''}" if tx else '')
        cells = heat_cells(hours, h0, f'{label}, flags per hour, last 24 h', tip, lambda hv: [heat_shade(hv[0] / mx), str(hv[0]) if hv[0] else ''], f'fh l-{lc}')
        return {'busy': heat_busy(hours), 'html': f"<div class='gk l-{lc}{' fk' if sub else ' gl0'}'><span class=gn title='{enc(f'{label}: {tot} distinct flag(s) in 24 h')}'>{enc(label)}</span>"
                + cells + f"<span class='gc{' z' if not tot else ''}'>{tot}</span></div>"}
    rows = []
    for lvl in ('ACT', 'WATCH', 'FIXED'):
        ls = [x for x in xs if x['l'] == lvl]
        rows.append(mk(lvl, ls, lvl, False))
        gs = {}
        for x in ls:
            gs.setdefault(x['k'], []).append(x)
        for k in sorted(gs, key=lambda k: (-len(_uniq([x['y'] for x in gs[k]])), k.lower())):
            rows.append(mk(k, gs[k], lvl, True))
    head = f"<div class='gk gh'><span class=gn>level · kind · hour</span><span class='gs0 hrs' aria-hidden=true>{hour_head(h0)}</span><span class=gc><small>24 h</small></span></div>"
    from bossy.lib.usage import legend
    return h.fold('flagmap', 'Flags · 24 h', f"{len(_uniq([f'{x['l']}|{x['y']}' for x in xs]))} flags",
                  f"<div class='gks w1' data-mk=flags-hour>{head}{heat_rows(rows, 'rows')}</div>{legend('cell = flags / hour · red ACT · amber WATCH · green FIXED', 'a cell = distinct flags raised that hour, shaded by count · outlined = now · tap a cell for the texts')}",
                  open=any(r['busy'] for r in rows), tag='h4', cls='sub st fhm')


def qa_day_rows(h, qa):
    """Build the 'Test checks' heatmap row group for Trends."""
    qa = qa or {}
    ds = [d for d in qa.get('days') or [] if d]
    kinds = [('pass', 'pass', 'ws'), ('fail', 'fail', 'fh l-act'), ('nt', 'not tested', 'fh l-watch'), ('oos', 'out of scope', '')]
    sm = {k[0]: sum(rnd(d.get(k[0])) for d in ds) for k in kinds}
    n = sm['pass'] + sm['fail'] + sm['nt'] + sm['oos']
    if not n:
        return []
    ins = sm['pass'] + sm['fail'] + sm['nt']
    pct = f"{rnd(100 * sm['pass'] / ins)}% pass" if ins else '— pass'
    cz = [f'{k} {rnd(v)}' for k, v in sorted(((k, v) for k, v in (qa.get('causes') or {}).items() if rnd(v)), key=lambda kv: -rnd(kv[1]))]
    runs_of = lambda d: ', '.join(f"{ps(r.get('run'))} ({ps(r.get('items'))} item(s))" for r in d.get('runs') or [] if r)
    out = [{'hd': 'Test checks', 'g': 'qa', 'cn': n, 'ex': enc(f"{pct}{f' · not tested: {' · '.join(cz)}' if cz else ''}")}]
    for kn, lb, cls in kinds:
        out.append({'n': lb, 'mk': f'qa-{kn}-day', 'cls': cls, 'd': [ps(d.get('day')) for d in ds], 'v': [num(d.get(kn)) for d in ds], 't': str(sm[kn]),
                    'title': f'QA checks {lb} per day (results.json of the test runs); 7 d: sum',
                    'tips': [f"{rnd(d.get(kn))} {lb}{f' · runs: {runs_of(d)}' if d.get('runs') else ''}" for d in ds]})
    return out


def flag_table(h, flags, fixed, notes):
    """Render deduplicated ACT / WATCH flag table (with counts) and folded fixes/notes rows."""
    from bossy.lib.supervise_tick import flag_key
    dash = '<span class=m>—</span>'
    grp = {}
    for f in [f for f in flags or [] if f and f.get('level') in ('ACT', 'WATCH')]:
        fc = _flag_cells(f, True)
        grp.setdefault(f"{f.get('level')}|{ps(fc.get('kind'))}|{flag_key(ps(fc.get('problem')))}", []).append({'f': f, 'c': fc})
    gl = sorted(grp.values(), key=lambda g: {'ACT': 0, 'WATCH': 1}.get(ps(g[0]['f'].get('level')), 2))
    txt = lambda t: h.long(ps(t)) if ps(t).strip() else dash
    rows = []
    for g in gl:
        f0 = g[0]
        lv = ps(f0['f'].get('level'))
        who = _uniq([w for w in (ps(x['c'].get('who')).strip() for x in g) if w])
        c = f0['c']
        rows.append(f"<tr class='f fr {lv}'><td><span class='chip lv {lv}'>{lv}</span>{f'<span class=fxn title={chr(39)}seen {len(g)} times this sweep{chr(39)}>x{len(g)}</span>' if len(g) > 1 else ''}</td>"
                    f"<td>{txt(c.get('kind'))}</td><td>{txt(', '.join(who))}</td><td>{txt(c.get('problem'))}</td><td>{txt(c.get('action'))}</td><td>{h.min_ago(c.get('age')) if ps(c.get('age')).strip() else dash}</td></tr>")
    fixed, notes = [x for x in fixed or [] if x is not None], [x for x in notes or [] if x is not None]
    fx = [f"<tr class='f fxr'><td><span class='chip fxd'>FIXED</span></td><td colspan=5>{enc(re.sub(r'^auto-fixed:\s*', '', ps(x.get('what')), flags=re.I))}</td></tr>" for x in fixed] + \
         [f"<tr class='f fxr'><td><span class='chip fnt'>NOTE</span></td><td colspan=5>{enc(x)}</td></tr>" for x in notes]
    sm = ' · '.join(x for x in [f'{len(fixed)} auto-fixed this sweep' if fixed else '', f'{len(notes)} note(s)' if notes else ''] if x)
    return ("<div class=tw><table class=flt><colgroup><col class=c-lv><col class=c-k><col class=c-w><col><col class=c-n><col class=c-a></colgroup><thead><tr><th>Level</th><th>Kind</th><th>Who</th><th>Problem</th><th>Next step</th><th>Age</th></tr></thead>"
            f"<tbody>{''.join(rows) if rows else '<tr><td colspan=6 class=m>All clear: no ACT or WATCH flag.</td></tr>'}</tbody>"
            + (f"<tbody><tr><td colspan=6><button type=button class=fxb data-tg=fx-rows aria-expanded=false>{enc(sm)}</button></td></tr></tbody><tbody id=fx-rows hidden>{''.join(fx)}</tbody>" if fx else '') + '</table></div>')


def agent_label(sub):
    """Format an agent display label via `name_shown` (`<role>-<topic> · <area>`)."""
    return shown_name('agent', ps(sub.get('n')), re.sub(r'^area-', '', ps(sub.get('ar')).strip(), flags=re.I), ps(sub.get('sub')).lower())


def format_metric_heat(rows, cols, what, mk, groups=()):
    """Render rows against named metric columns scaled by per-column peaks (supporting split columns and column groups)."""
    from bossy.lib import usage as us
    nc, rs = len(cols), [r for r in rows or [] if r]
    g0, gi = {}, 0
    for g in groups or []:
        if gi:
            g0[gi] = True
        gi += int(g[1])
    gs, gb = 0, []
    for g in groups or []:
        gb.append(f"<b{' data-g0' if gs else ''} style='grid-column:span {int(g[1])}'>{enc(g[0])}</b>")
        gs += int(g[1])
    g_head = f"<div class='gk gh mgr'><span class=gn></span><span class='gs0 hrs dy mgh' STYLE aria-hidden=true>{''.join(gb)}</span></div>" if groups else ''
    ck = [next((ps(_ix(r.get('sk'), ci)) for r in rs if ps(_ix(r.get('sk'), ci))), '') for ci in range(nc)]
    if any(ck):
        gt = ' '.join({'': 'minmax(48px,1fr)', 'time': 'minmax(190px,2.2fr)'}.get(k, 'minmax(260px,3fr)') for k in ck)
        cn = f"style='--n:{nc};--gt:{gt};--xw:{sum({'': 0, 'time': 142}.get(k, 212) for k in ck)}px'"
    else:
        cn = f"style='--n:{nc}'"
    mx = [max(1e-9, _max0(_ix(r.get('v'), ci) for r in rs)) for ci in range(nc)]
    pkc = [us.split_peaks([_ix(r.get('so'), ci) for r in rs], ck[ci]) if ck[ci] else None for ci in range(nc)]
    out = []
    for r in rs:
        cells = []
        for ci in range(nc):
            v, tn = _ix(r.get('v'), ci), ps(_ix(r.get('tone'), ci))
            tip = _ix(r.get('tips'), ci)
            so = _ix(r.get('so'), ci)
            if ps(_ix(r.get('sk'), ci)) and so:
                sc = us.split_cell(so, ps(_ix(r.get('sk'), ci)), f"{ps(r.get('n'))} · {cols[ci]}\n{ps(tip) if tip else us.split_tip(so)}", pkc[ci], heat=True)
                cells.append(re.sub('^<i', '<i data-g0', sc) if g0.get(ci) else sc)
                continue
            c = heat_cell(0 if v is None else heat_shade(num(v) / mx[ci]), ps(_ix(r.get('tx'), ci)), f"{ps(r.get('n'))} · {cols[ci]}: {ps(tip) if tip else ps(_ix(r.get('tx'), ci))}", False)
            if tn:
                c = re.sub('^<i', f'<i data-t={tn}', c)
            cells.append(re.sub('^<i', '<i data-g0', c) if g0.get(ci) else c)
        kr = ' kr' if any(x for x in (r.get('sk') or [])) else ''
        ttl = f" title='{enc(r['title'])}'" if r.get('title') else ''
        sub = f"<small>{enc(r['sub'])}</small>" if r.get('sub') else ''
        aria = enc(f"{ps(r.get('n'))}: {', '.join(cols)}")
        out.append({'busy': any(num(x) > 0 for x in (r.get('v') or [])),
                    'html': f"<div class=gk><span class=gn{ttl}{' translate=no' if r.get('id') else ''}>{enc(r.get('n'))}{sub}</span>"
                            f"<span class='gs hm dy mh{kr}' {cn} role=img aria-label='{aria}'>{''.join(cells)}</span></div>"})

    def hl(ci):
        x = enc(format_label(cols[ci]))
        return re.sub(r'(\w{7})(\w{4,})', r'\1&#173;\2', x) if g_head else x
    heads = ''.join(f"<b{' data-g0' if g0.get(ci) else ''}>{hl(ci)}{us.split_head(ck[ci]) if ck[ci] else ''}</b>" for ci in range(nc))
    return (f"<div class='tw mhw'><div class='gks w0 dyh' {cn} data-mk={re.sub(r'[^\w.:-]', '-', mk)}>{g_head.replace('STYLE', cn)}<div class='gk gh'><span class=gn>{enc(what)}</span>"
            f"<span class='gs0 hrs dy' {cn} aria-hidden=true>{heads}</span></div>{heat_rows(out, 'rows', '7 days')}</div></div>")


REPO_PICK = [{'l': 'branches', 'mk': ['branches-day'], 'agg': 'peak'}, {'l': 'worktrees', 'mk': ['worktrees-day'], 'agg': 'peak'}]   # end-of-day snapshots; 7 d: peak


def repo_day_rows(h, repos, sync, live, dates, total=()):
    """Build the Repos heatmap row group for Trends (branches and worktrees per day)."""
    sy = {ps(s.get('repo')): s for s in sync or [] if s and s.get('repo')}
    nd = len(dates)
    rr = sorted([r for r in (repos or {}).get('repos') or [] if r and r.get('repo') and rnd(r.get('branches')) + rnd(r.get('worktrees'))],
                key=lambda r: (-rnd(r.get('branches')), -rnd(r.get('worktrees'))))
    if not rr:
        return [{'hd': 'Repos', 'g': 'repos', 'pick': REPO_PICK}] + list(total or [])
    last = {}
    for x in [x for x in live or [] if x and x.get('rp') and x.get('at')]:
        t = dt(x['at'])
        last[t.strftime('%Y-%m-%d') if t else ''] = x['rp']
    sy_max = 3 * num(param('sync.everyMinutes'))
    sm = [0, 0, 0, 0, 0]
    rows = []
    for r in rr:
        s = sy.get(ps(r.get('repo')))
        sy_at = dt(s.get('at')) if s else None
        old = bool(s) and (not sy_at or (h.at - sy_at).total_seconds() / 60 > sy_max)
        dl = [x for x in (s or {}).get('dirty') or [] if x] if not old else []
        vl = [x for x in (s or {}).get('diverged') or [] if x] if not old else []
        nb, nw, kp = rnd(r.get('branches')), rnd(r.get('worktrees')), rnd(r.get('kept'))
        for i, v in enumerate((nb, nw, kp, len(dl), len(vl))):
            sm[i] += v
        hv = []
        for i in range(nd):
            if i == nd - 1:
                hv.append([nb, nw])
                continue
            p = (last.get(dates[i]) or {}).get(ps(r.get('repo'))) if isinstance(last.get(dates[i]), dict) else None
            hv.append([rnd(_ix(p, 0)), rnd(_ix(p, 1))] if p is not None else None)
        tn = 'act' if vl else ('warn' if dl else '')

        def tip(i):
            h1 = hv[i]
            if h1 is None:
                return 'no sample'
            t = f'{h1[0]} branches · {h1[1]} worktrees'
            if i == nd - 1:
                t += f" · kept {kp} (unpushed, open or dirty: cleanup keeps it){chr(10) + 'dirty: ' + '; '.join(ps(x) for x in dl) if dl else ''}{chr(10) + 'diverged: ' + '; '.join(ps(x) for x in vl) if vl else ''}"
            return t
        sync_t = f" · last sync {sy_at.strftime('%m-%d %H:%M') if sy_at else 'unknown'}" if old else ''
        rows.append({'n': ps(r.get('repo')), 'id': True, 'mk': f"repo-day-{ps(r.get('repo'))}", 'cls': 'ws', 't': f'{nb}/{nw}',
                     'title': f"{ps(r.get('repo'))}: branches / worktrees per day (the day's last sample; today: the last sync)",
                     'subh': f"kept {kp}{f' · <span class=rdw>dirty {len(dl)}</span>' if dl else ''}{f' · <span class=rdv>diverged {len(vl)}</span>' if vl else ''}{sync_t}",
                     'v': [float(x[0]) if x is not None else None for x in hv], 'tx': [f'{x[0]}/{x[1]}' if x is not None else '' for x in hv],
                     'dt': [tn if i == nd - 1 else '' for i in range(nd)], 'tips': [tip(i) for i in range(nd)]})
    ra = dt((repos or {}).get('at'))
    asof = f" · as of {ra.strftime('%H:%M' if ra.date() == h.at.date() else '%m-%d %H:%M')}" if ra else ''
    return [{'hd': 'Repos', 'g': 'repos', 'cn': len(rr), 'pick': REPO_PICK, 'ex': enc(f"{sm[0]} branches · {sm[1]} worktrees · {sm[2]} kept{f' · {sm[3]} dirty' if sm[3] else ''}{f' · {sm[4]} diverged' if sm[4] else ''}{asof}")}] + list(total or []) + rows


UNATTR = 'Unattributed CPU'   # CPU sample 'u': machine CPU minus the summed per-process CPU (owner 2026-12-06: short title + tip)
UNATTR_TIP = ('Machine CPU no process scan could attribute: processes that ended between sweeps, kernel time, '
              'protected processes (antivirus). Normal: under ~10%.')
_MACH = ('whole machine', 'kit-owned', 'agent sessions', 'kit scripts', UNATTR)
OP_TOP = 5   # Other processes: rows per kind before one "N more · by CPU" row (owner 2026-12-05)
OP_KINDS = (('op-av', 'Antivirus / OS', r'msmpeng|mssense|nissrv|mpdefender\w*|securityhealth\w*|smartscreen|svchost|system|idle|registry|memcompression|memory compression'
             r'|csrss|lsass|services|wininit|winlogon|dwm|explorer|search\w*|wmiprvse|runtimebroker|tiworker|trustedinstaller|msiexec|compattelrunner|audiodg|spoolsv'
             r'|sihost|taskhostw|ctfmon|fontdrvhost|wudfhost|\w*experiencehost|textinputhost|applicationframehost|backgroundtaskhost|conhost|dllhost|lockapp|wlanext'
             r'|onedrive|widgets|crossdeviceservice|usocoreworker|mousocoreworker|sgrmbroker|smss|lsaiso'),
            ('op-br', 'Browsers', r'chrome|msedge|msedgewebview2|firefox|brave|opera|vivaldi|iexplore|chromium|headless_shell'),
            ('op-ide', 'IDEs / editors', r'code|code - insiders|cursor|windsurf|idea64|pycharm64|webstorm64|rider64|goland64|clion64|datagrip64|studio64|devenv'
             r'|sublime_text|notepad\+\+|zed|eclipse|nvim|vim|emacs|fleet'),
            ('op-oth', 'Other', r''))


def proc_kind(name):
    """Other processes sub-group of one process name ('MsMpEng.exe' -> 'op-av'); none matches -> 'op-oth'."""
    n = re.sub(r'\.exe$', '', ps(name).strip().lower())
    return next((k for k, _, rx in OP_KINDS if rx and re.fullmatch(rx, n)), 'op-oth')


def res_heat(h, cpu, resources, live, total_gb, mem_now_gb=None, writes=None, waits=None, gate=None, head_html=''):
    """Render the Resources 24 h heatmap with metric toggles (CPU · RAM | Writes GB | Waits min | Builds min)."""
    from bossy.lib.usage import legend
    at, cpu, writes, waits, gate = h.at, cpu or {}, writes or {}, waits or {}, gate or {}
    h0 = hour0(at)

    def hr_of(x):
        t = dt(x)
        return int((t - h0).total_seconds() // 3600) if t else -1
    hot_pct, hot_sec = num(param('supervise.hotCpuPct')), num(param('supervise.hotCpuSec'))
    hot = lambda v, s: num(v) > hot_pct and rnd(s) >= hot_sec
    ss = [s for s in cpu.get('samples') or [] if s and 0 <= hr_of(s.get('at')) <= 23]
    last = ss[-1] if ss else None
    syn_c, syn_r = {}, {}
    ls = [x for x in live or [] if x and x.get('at') and 0 <= hr_of(x['at']) <= 23 and dt(x['at']) < at]
    res_rows = {}

    def row(n):
        n = lane_id(n)
        if n not in res_rows:
            res_rows[n] = {'n': n, 'c': [[] for _ in range(24)], 'r': [[] for _ in range(24)], 't': [[] for _ in range(24)], 'by': [[] for _ in range(24)],
                           'cv': [], 'cw': [[0.0, 0.0] for _ in range(24)], 'ws': [0.0, 0.0]}
        return res_rows[n]
    mach = row('whole machine')
    ss_sec = 0.0

    def add_c(w, smp, v):
        e1 = dt(smp.get('at'))
        sec = max(1.0, num(smp.get('s')))
        w['cv'].append(v)
        w['ws'][0] += v * sec
        w['ws'][1] += sec

        def add(hx, ov):
            w['c'][hx].append(v)
            w['cw'][hx][0] += v * ov
            w['cw'][hx][1] += ov
        split_hours(h0, e1 - _TD(seconds=sec), e1, add)
    for s in ss:
        hi = hr_of(s['at'])
        ss_sec += max(1.0, num(s.get('s')))
        add_c(mach, s, num(s.get('all')))
        g, m = s.get('g') or {}, s.get('m') or {}
        for nm in _keys(g):
            add_c(row(ps(nm)), s, num(g[nm]))
        for nm in _keys(m):
            row(ps(nm))['t'][hi].append(num(m[nm]))
        kc, km = sum(num(g[k]) for k in _keys(g)), sum(num(m[k]) for k in _keys(m))
        kr = row('kit-owned')
        add_c(kr, s, kc)
        kr['t'][hi].append(km)
        oc = num(s['o']) if s.get('o') is not None else max(0.0, num(s.get('all')) - kc)
        add_c(row('other processes'), s, oc)
        if s.get('u') is not None:
            add_c(row(UNATTR), s, num(s['u']))
        if s is last:
            syn_c = {'kit-owned': kc, 'other processes': oc}
            if s.get('u') is not None:
                syn_c[UNATTR] = num(s['u'])
            syn_r = {'kit-owned': km}
    op_pk = {}   # other processes the sweeps listed (supervise.topProcPct+): peak % per name -> a row each, top OP_TOP per kind
    for s in ss:
        for t in [t for t in s.get('top') or [] if t and ps(t.get('n')).strip()]:
            op_pk[ps(t['n']).strip()] = max(op_pk.get(ps(t['n']).strip(), 0.0), num(t.get('p')))
    op_lane = {}
    for kd, kl, _ in OP_KINDS:
        ns = sorted((n for n in op_pk if proc_kind(n) == kd), key=lambda n: -op_pk[n])
        for i, n in enumerate(ns):
            op_lane[n] = (n if i < OP_TOP else f'{kl} · {len(ns) - OP_TOP} more · by CPU', kd)
    for s in ss:
        acc = {}
        for t in [t for t in s.get('top') or [] if t and ps(t.get('n')).strip() in op_lane]:
            ln0, kd = op_lane[ps(t['n']).strip()]
            acc[(ln0, kd)] = acc.get((ln0, kd), 0.0) + num(t.get('p'))
        for (ln0, kd), v in acc.items():
            w = row(ln0)
            w['grp'] = kd
            add_c(w, s, v)
    for x in ls:
        hi = hr_of(x['at'])
        if x.get('mem') is not None and total_gb:
            mach['r'][hi].append(total_gb * num(x['mem']) / 100)
        rs0 = x.get('res') or {}
        for nm in _keys(rs0):
            v = rs0[nm] or {}
            w = row(ps(nm))
            w['r'][hi].append(num(v.get('gb')))
            if ps(v.get('by')).strip():
                w['by'][hi].append(ps(v.get('by')).strip())
    avg = lambda l: sum(l) / len(l) if l else None
    if 'kit-owned' in res_rows:
        kr, orw = res_rows['kit-owned'], res_rows['other processes']
        for hi in range(24):
            if mach['r'][hi] and kr['t'][hi]:
                orw['t'][hi].append(max(0.0, avg(mach['r'][hi]) - avg(kr['t'][hi])))
        if mem_now_gb is not None and syn_r:
            syn_r['other processes'] = max(0.0, num(mem_now_gb) - syn_r['kit-owned'])
    for nm in [x for x in cpu.get('svc') or [] if x]:
        row(ps(nm))
    cur = {}
    for r0 in [r for r in resources or [] if r and r.get('name')]:
        cur[lane_id(ps(r0['name']))] = r0
        w = row(ps(r0['name']))
        w['r'][23].append(num(r0.get('gb')))
        if ps(r0.get('by')).strip():
            w['by'][23].append(ps(r0.get('by')).strip())
    if mem_now_gb is not None:
        mach['r'][23].append(num(mem_now_gb))
    wall = [x for x in list(writes.get('rows') or []) + list(writes.get('more') or []) if x and x.get('n')]
    wv = {}
    for x in wall:   # an old and a bird lane id on one row: summed, peak of the sum
        wk0 = lane_id(ps(x['n']))
        w0 = wv.get(wk0)
        if not w0:
            wv[wk0] = x
            continue
        wh0 = [num(_ix(w0.get('h'), i)) + num(_ix(x.get('h'), i)) for i in range(24)]
        wv[wk0] = {'n': wk0, 'a': ps(w0.get('a')), 'c': ps(w0.get('c')), 'h': wh0, 'now': num(w0.get('now')) + num(x.get('now')), 'peak': _max0(wh0),
                   'avg': num(w0.get('avg')) + num(x.get('avg')), 'day': num(w0.get('day')) + num(x.get('day')), 'd7': num(w0.get('d7')) + num(x.get('d7'))}
    wm, wk = wv.get('whole machine'), wv.get('kit-owned')
    if wm and wk:
        oh = [max(0.0, num(_ix(wm.get('h'), i)) - num(_ix(wk.get('h'), i))) for i in range(24)]
        dif = lambda f: max(0.0, num(wm.get(f)) - num(wk.get(f)))
        otop = [f"{ps(x['n'])} {n1(x.get('d7'))} GB" for x in sorted([x for x in wall if ps(x['n']) not in ('whole machine', 'kit-owned', 'others') and not x.get('a')
                                                                     and lane_id(ps(x['n'])) not in res_rows and not re.match('^lane ', ps(x['n']), re.I)], key=lambda x: -num(x.get('d7')))[:3]]
        wv['other processes'] = {'n': 'other processes', 'a': '', 'c': f"7 days: {', '.join(otop)}", 'h': oh, 'now': dif('now'), 'peak': _max0(oh), 'avg': sum(oh) / 24, 'day': dif('day'), 'd7': dif('d7')}
        row('kit-owned')
        row('other processes')
    for k0 in list(wv):
        if ps(wv[k0].get('a')) == 'shell' or re.match('^(lane|disk) ', k0, re.I):
            row(k0)
    qv = {}
    for x in [x for x in waits.get('rows') or [] if x and x.get('name')]:
        qk0 = lane_id(ps(x['name']))
        q0 = qv.get(qk0)
        qv[qk0] = x if not q0 else {'name': qk0, 'n': rnd(q0.get('n')) + rnd(x.get('n')), 'min': num(q0.get('min')) + num(x.get('min')), 'max': max(num(q0.get('max')), num(x.get('max'))),
                                     'hours': list(x.get('hours') or []) if rnd(x.get('n')) > rnd(q0.get('n')) else list(q0.get('hours') or [])}
        row(ps(x['name']))
    gv = lambda v: '0' if num(v) <= 0 else (_fixed(v, 2) if num(v) < 0.095 else n1(v))
    ram_of = lambda w, hi: w['r'][hi] if w['r'][hi] else w['t'][hi]
    ram_top = max(0.1, _max0([_max0(ram_of(w, hi)) for w in res_rows.values() if w is not mach for hi in range(24)]))
    top_in = {}
    for s in ss:
        hi = hr_of(s['at'])
        for t in [t for t in s.get('top') or [] if t]:
            k0 = f"{hi}|{ps(t.get('n'))}"
            if k0 not in top_in or num(t.get('p')) > top_in[k0]['p']:
                top_in[k0] = {'h': hi, 'n': ps(t.get('n')), 'p': num(t.get('p'))}
    rows = []
    for w in [mach] + sorted((w for w in res_rows.values() if w is not mach), key=lambda w: w['n'].lower()):
        nm, is_m = w['n'], w is mach
        scale = total_gb if is_m and total_gb else ram_top
        hours = []
        for hi in range(24):
            rv = ram_of(w, hi)
            tops = ', '.join(f"{t['n']} {n1(t['p'])}%" for t in sorted((t for t in top_in.values() if t['h'] == hi), key=lambda t: -t['p'])[:3]) if is_m else ''
            hours.append([len(w['c'][hi]) + len(rv), w['cw'][hi][0] / w['cw'][hi][1] if w['cw'][hi][1] > 0 else None, _max0(w['c'][hi]), avg(rv), ', '.join(_uniq(w['by'][hi])), tops, scale])
        has_c = bool(w['cv'])
        c_now = None
        if has_c and last:
            c_now = num(last.get('all')) if is_m else (syn_c[nm] if nm in syn_c else num((last.get('g') or {}).get(nm)))
        c_pk = _max0(w['cv'])
        c_avg = w['ws'][0] / ss_sec if has_c and ss_sec > 0 else None
        lm = (last or {}).get('m') or {}
        r_now = mem_now_gb if is_m else (syn_r[nm] if nm in syn_r else (num(cur[nm].get('gb')) if nm in cur else (num(lm.get(nm)) if last and isinstance(lm, dict) and lm.get(nm) is not None else None)))
        r_all = [v for hi in range(24) for v in ram_of(w, hi)]
        r_pk = max(num(r_now), _max0(r_all))
        has_r = bool(r_all) or r_now is not None
        r0 = cur.get(nm)
        by = ps(r0.get('by')).strip() if r0 else ''
        hp = split_holder(by)
        sub = '' if not r0 else ('shared · always on' if r0.get('shared') else (f"{hp['h']}{hp['g']}" if hp['h'] not in ('', 'no lease') else f"no live holder{hp['g']}"))
        bt = ' · '.join(x for x in (hp['b'], holder_task(hp['h'])) if x) if r0 and not r0.get('shared') else ''
        vals = [n1(c_now) if has_c else '—', n1(c_pk) if has_c else '—', n1(c_avg) if has_c else '—', n1(r_now) if r_now is not None else '—', n1(r_pk) if has_r else '—']
        tone = 'hot' if has_c and last and hot(c_now, last.get('s')) else ('warn' if c_pk > 80 else '')
        wr, qr = wv.get(nm), qv.get(nm)
        if not sub and wr and ps(wr.get('a')):
            sub = ps(wr.get('a'))
        wh = [[num(x)] for x in (wr.get('h') or [])] if wr else []
        wvals = [gv(wr.get(k)) for k in ('now', 'peak', 'avg', 'day', 'd7')] if wr else ['—'] * 5
        qvals = [str(rnd(qr.get('n'))), n1(qr.get('min')), n1(qr.get('max')), '', ''] if qr else ['—', '—', '—', '', '']
        is_disk = bool(re.match('^disk ', nm, re.I))
        gm = re.match(r'^(build|slot|phone|browser|lock|lane)\b', nm, re.I)
        op_lbl = next((lb for k, lb, _ in OP_KINDS if w.get('grp') == k), '')
        gk = ('op' if nm == 'other processes' or w.get('grp') in {k for k, _, _ in OP_KINDS}
              else 'machine' if nm in _MACH or (wr and is_disk)
              else 'shared' if r0 and r0.get('shared') else 'shell' if wr and ps(wr.get('a')) == 'shell'
              else re.sub('^lane$', 'env', gm.group(1), flags=re.I) if gm else 'env' if '·' in nm else 'other')
        if not sub and op_lbl:
            sub = op_lbl
        has = is_m or is_disk or any(rnd(hv[0]) for hv in hours) or any(x[0] > 0 for x in wh) or bool(qr and rnd(qr.get('n')))
        busy = (is_m or bool(r0) or heat_busy(hours, lambda c: num(c[1]) >= 0.1 or num(c[3]) > 0, 24) or bool(wr and num(wr.get('day')) > 0) or bool(qr and rnd(qr.get('n'))))
        rows.append({'nm': nm, 'grp': gk, 'subk': w.get('grp') or '', 'has': has, 'busy': busy, 'dk': ps((wr or {}).get('tone')) if is_disk else None, 'tone': tone,
                     'orphan': bool(r0) and not r0.get('shared') and bool(re.search(r'^$|\(grace|^no lease$', by, re.I)), 'sub': sub, 'bt': bt, 'vals': vals, 'hours': hours,
                     'wh': wh, 'wvals': wvals, 'wc': ps((wr or {}).get('c')), 'qh': list(qr.get('hours') or []) if qr else [], 'qvals': qvals, 'cv': list(w['cv']), 'r_raw': r_all, 'r_now': r_now, 'c_now': c_now, 'c_avg': c_avg})
    mach_ord = {'whole machine': 0, 'kit-owned': 1, 'agent sessions': 2, 'kit scripts': 3, UNATTR: 4}
    op_ord = {k: i for i, (k, _, _) in enumerate(OP_KINDS)}
    rows.sort(key=lambda r: (0 if r['grp'] == 'machine' else 1,
                             mach_ord.get(r['nm'], 5 if re.match('^disk ', r['nm'], re.I) else 6),
                             op_ord.get(r.get('subk'), 9) if r['grp'] == 'op' else 0,
                             r['nm'].lower()))
    op_tot = next((r for r in rows if r['nm'] == 'other processes'), None)
    rows = [r for r in rows if r['nm'] != 'other processes']
    cols = ['now %', 'peak %', 'avg %', 'now GB', 'peak GB']
    mc = [('c', cols), ('w', ['now', 'peak', 'avg', 'today', '7 d']), ('q', ['waits', 'min', 'longest', '', '']), ('b', ['today', 'build-min', 'failed', 'wait avg', 'wait peak'])]
    head = (f"<div class='gk gh'><span class=gn>resource · holder · hour</span><span class='gs0 hrs' aria-hidden=true>{hour_head(h0)}</span>"
            + ''.join(f"<span class=gc data-mv={m[0]}><small>{cn}</small></span>" for m in mc for cn in m[1]) + '</div>')
    soft, hard = num(param('writes.softGBPerHour')), num(param('writes.hardGBPerHour'))
    wmx = lambda rs: max(hard, _max0([x[0] for r in rs for x in r['wh']]))
    wsc_m, wsc_o = wmx([r for r in rows if r['grp'] == 'machine']), wmx([r for r in rows if r['grp'] != 'machine'])
    dnum = lambda s: num(s.replace('—', '0') or 0)
    no_tip = lambda x: x in ('—', '')   # a no-data cell: its tip would only repeat the row and column

    def fmt_row_bits(nm, r, wsc, is_disk=False, sub_t=''):
        v = r['vals']
        ttl = (f"{nm}{f' · {sub_t}' if sub_t else ''}: " + (f'{UNATTR_TIP} ' if nm == UNATTR else '')
               + (f"{r['wc']} · Writes GB: what it filled per hour" if r.get('grp') == 'machine' and is_disk else
                  (f'CPU now {v[0]}% · 24 h peak {v[1]}% · avg {v[2]}% · ' if v[0] != '—' else 'CPU not sampled: not running, or no process tree of its own (lease, slot, lock, external) · '))
               + (f'RAM now {v[3]} GB · 24 h peak {v[4]} GB' if v[3] != '—' else ('RAM: not running now' if not is_disk else '')))

        def tip_c(hv, nm=nm):
            if len(hv) > 7:   # a lease group: held, no process
                return f'{nm} · {hv[7]} held{f": {hv[4]}" if ps(hv[4]) else ""} (a lease has no process of its own: no CPU / RAM)'
            if not hv[0]:
                return f'{nm} · no sample'
            parts = [x for x in (f'CPU avg {n1(hv[1])}% · peak {n1(hv[2])}%' if hv[1] is not None else '', f"RAM {f'{n1(hv[3])} GB' if hv[3] is not None else '—'}") if x]
            return f"{nm} · {' · '.join(parts)}{f' · {hv[4]}' if ps(hv[4]) else ''}{f' · top: {hv[5]}' if ps(hv[5]) else ''}"
        c_cells = heat_cells(r['hours'], h0, f'{nm}, CPU % and RAM GB per hour, last 24 h', tip_c,
                             lambda hv: ([heat_shade(min(1.0, hv[7] / 4)), str(hv[7]) if hv[7] else '', 0, ''] if len(hv) > 7 else
                                         [heat_shade(num(hv[1]) / 100), heat_num(hv[1]), heat_shade(_div(hv[3], hv[6])), heat_num(hv[3])]), 'sp')
        w_cells = heat_cells(r['wh'], h0, f'{nm}, GB written per hour, last 24 h',
                             lambda hv, nm=nm, wc=r.get('wc', ''), d=is_disk: f"{nm} · {gv(hv[0])} GB {'filled (free space dropped)' if d else 'written'}{f' · {wc}' if wc else ''}",
                             lambda hv, wsc=wsc: [heat_shade(_div(hv[0], wsc)), heat_num(hv[0])], 'ws')
        q_cells = heat_cells(r['qh'], h0, f'{nm}, minutes waited per hour, last 24 h',
                             lambda hv: f"{rnd(hv[0])} waits · {n1(_ix(hv, 1))} min · longest {n1(_ix(hv, 2))} min{f' · {_ix(hv, 3)}' if ps(_ix(hv, 3)) else ''}")
        na_t = f" title='{enc(f'{nm}: a lease has no process of its own, so no CPU / RAM; {r.get("lease")} held now (the hour cells: held per hour)')}'"
        cv_sp = ''.join(f"<span class='gc{' z' if v[ci] in ('0', '—', 'n/a') else ''}' data-mv=c" + (na_t if v[ci] == 'n/a' else '' if no_tip(v[ci]) else f" title='{enc(f'{nm}: {re.sub(r' (%|GB)$', '', cols[ci])} {'CPU' if ci < 3 else 'RAM'} {v[ci]} {'%' if ci < 3 else 'GB'}')}'") + f">{v[ci]}</span>" for ci in range(5))

        def wcls(ci, r=r):
            z = ' z' if r['wvals'][ci] in ('0', '—') else ''
            if ci == 0 and r.get('grp') != 'machine' and dnum(r['wvals'][0]) >= hard:
                return z + ' hot'
            if ci == 0 and r.get('grp') != 'machine' and dnum(r['wvals'][0]) >= soft:
                return z + ' warn'
            return z
        wv_sp = ''.join(f"<span class='gc{wcls(ci)}' data-mv=w" + ('' if no_tip(r['wvals'][ci]) else f" title='{enc(f'{nm}: {mc[1][1][ci]} {r['wvals'][ci]} GB')}'") + f">{r['wvals'][ci]}</span>" for ci in range(5))
        qv_sp = ''.join(f"<span class='gc{' z' if r['qvals'][ci] in ('0', '—', '') else ''}' data-mv=q>{r['qvals'][ci]}</span>" for ci in range(5))
        return ttl, c_cells, w_cells, q_cells, cv_sp, wv_sp, qv_sp

    lane, sub_prev, items = '', '', []
    for r in rows:
        nm = r['nm']
        ln = r.get('subk') or nm.split(' · ')[0] if r['grp'] == 'op' else nm.split(' · ')[0]
        first = r['grp'] != 'machine' and ln != (sub_prev if r['grp'] == 'op' else lane)
        if r['grp'] == 'op':
            sub_prev = ln
        else:
            lane = ln
        wsc = wsc_m if r['grp'] == 'machine' else wsc_o
        is_disk = bool(re.match('^disk ', nm, re.I))
        wn = 0 if r['grp'] == 'machine' else dnum(r['wvals'][0])
        ttl, c_cells, w_cells, q_cells, cv_sp, wv_sp, qv_sp = fmt_row_bits(nm, r, wsc, is_disk, r['sub'])
        cls = f"gk{' gl0' if first else ''}{f' {r['tone']}' if r['tone'] else ''}{' orphan' if r['orphan'] else ''}{f' {r['dk']}' if r['dk'] else ''}"
        html = (f"<div{' data-mv=w' if is_disk else ''} class='{cls}'><span class=gn title='{enc(ttl)}'>{enc(nm)}{f'<small>{enc(r['sub'])}</small>' if r['sub'] else ''}"
                f"{f'<small class=bt>{enc(r['bt'])}</small>' if r['bt'] else ''}</span>"
                + re.sub('^<span ', '<span data-mv=c ', c_cells) + re.sub('^<span ', '<span data-mv=w ', w_cells) + re.sub('^<span ', '<span data-mv=q ', q_cells)
                + cv_sp + wv_sp + qv_sp + '</div>')
        items.append({'dk': r['dk'], 'busy': r['busy'] and r['has'], 'has': r['has'], 'grp': r['grp'], 'tone': r['tone'], 'orphan': r['orphan'],
                      'wl': 2 if wn >= hard else (1 if wn >= soft else 0), 'ql': dnum(r['qvals'][2]) >= 30, 'html': html, 'raw': r})
    op_tip = f" title='{enc(f'''processes listed when one used {ps(param('supervise.topProcPct'))}%+ of the machine between two sweeps (none: the sweep's biggest from 1%); top {OP_TOP} by peak CPU, the rest summed''')}'"
    lg = legend("<i class='lgk c'></i>CPU % <i class='lgk r'></i>RAM · dashed = no holder",
                f'top half = avg CPU % of the machine ({os.cpu_count()} cores), bottom half = avg RAM (full = the biggest peak, {n1(ram_top)} GB; the machine: its {n1(total_gb)} GB) · outlined = now · tap a cell for both values, holders and (machine row) the top other processes · dashed = no live holder (released after idle.graceMinutes)')
    gl = {'machine': 'machine', 'build': 'builds', 'slot': 'worktree slots', 'shell': 'agent shells', 'env': 'env services',
          'browser': 'browser tabs', 'phone': 'phones · emulators', 'lock': 'locks', 'shared': 'shared', 'other': 'other', 'op': 'other processes'}
    gh0 = dt(gate.get('h0')) or h0
    kinds, kinds_raw = [], []
    for kr in [k for k in gate.get('rows') or [] if k]:
        kn = ps(kr.get('name'))
        kv = [str(rnd(kr.get('done'))), str(rnd(kr.get('min'))), str(rnd(kr.get('failed'))), n1(kr.get('waitAvg')), n1(kr.get('waitMax'))]
        who = _uniq([ps(x) for x in kr.get('owners') or [] if x])
        k_idle = not any(rnd(_ix(x, 0)) + num(_ix(x, 1)) > 0 for x in kr.get('hours') or []) and not (rnd(kr.get('running')) + rnd(kr.get('queued')))
        ram = f" · {n1(kr['ram'])} GB RAM now" if num(kr.get('ram')) else (f" · up to {n1(kr['peakGB'])} GB RAM" if num(kr.get('peakGB')) else '')
        kt = enc(f"{kn}: {rnd(kr.get('running'))} running · {rnd(kr.get('queued'))} queued · {kv[0]} today · {kv[1]} build-min · {kv[2]} failed · wait avg {kv[3]} / peak {kv[4]} min{ram}")
        chips = f"<span class=och>{''.join(f'<span class=chip title={chr(39)}{enc(x)}{chr(39)}>{enc(re.sub(r' · .*$', '', shown_name('agent', x)))}</span>' for x in who)}</span>" if who else ''
        kc = heat_cells(kr.get('hours'), gh0, f'{kn}, builds per hour, last 24 h', lambda hv, kn=kn: f'{kn} · {rnd(hv[0])} builds · {n1(_ix(hv, 1))} build-min · max wait {n1(_ix(hv, 2))} min')
        ksp = ''.join("<span class=gc data-mv=b><span class='chip s-stuck'>" + kv[2] + '</span></span>' if ci == 2 and kv[2] != '0' else f"<span class='gc{' z' if kv[ci] == '0' else ''}' data-mv=b>{kv[ci]}</span>" for ci in range(5))
        kinds.append({'busy': not k_idle, 'html': f"<div class='gk mb'><span class=gn title='{kt}'>{enc(kn)}{chips}</span>" + re.sub('^<span ', '<span data-mv=b ', kc) + ksp + '</div>'})
        kinds_raw.append(kr)

    def grp_rollup_cells(gk0, gn, gi, kb_rows):
        wm_r = next((x['raw'] for x in gi if x['raw']['nm'] == 'whole machine'), None) if gk0 == 'machine' else None
        if gk0 == 'machine' and wm_r is None:
            return ''
        if wm_r is not None:   # the Machine group: its Whole machine row (the other rows are parts of it)
            agg = wm_r
        elif gk0 == 'op' and op_tot is not None:
            agg = dict(op_tot, wc=op_tot.get('wc', ''))
        else:
            raws = [x['raw'] for x in gi]
            hrs, r_now_s, c_now_s, c_avg_s = [], 0.0, 0.0, 0.0
            any_rn = any_cn = any_ca = False
            g_scale = total_gb if total_gb else ram_top
            for hi in range(24):
                mh = [rr['hours'][hi] for rr in raws]
                n_s = sum(hv[0] for hv in mh)
                cs = [hv[1] for hv in mh if hv[1] is not None]
                pks = [hv[2] for hv in mh if hv[1] is not None]
                rs = [hv[3] for hv in mh if hv[3] is not None]
                hrs.append([n_s, sum(cs) if cs else None, sum(pks) if pks else 0.0, sum(rs) if rs else None, '', '', g_scale])
            for rr in raws:
                if rr['c_now'] is not None:
                    any_cn = True
                    c_now_s += num(rr['c_now'])
                if rr['c_avg'] is not None:
                    any_ca = True
                    c_avg_s += num(rr['c_avg'])
                if rr['r_now'] is not None:
                    any_rn = True
                    r_now_s += num(rr['r_now'])
            any_cpk = any_ca or any_cn or any(hv[1] is not None for hv in hrs)
            c_pk_s = max(c_now_s if any_cn else 0.0, _max0([hv[2] for hv in hrs]))
            r_hr_vals = [hv[3] for hv in hrs if hv[3] is not None]
            any_r = any_rn or bool(r_hr_vals) or any(rr['vals'][4] != '—' for rr in raws)
            r_pk_s = max(r_now_s if any_rn else 0.0, _max0(r_hr_vals), sum(num(rr['vals'][4].replace('—', '0')) for rr in raws) if not r_hr_vals else 0.0)
            wh_list = [rr['wh'] for rr in raws if rr['wh']]
            w_hrs = [[sum(num(_ix(wh[hi], 0)) for wh in wh_list)] for hi in range(24)] if wh_list else []
            wvals = [gv(sum(dnum(rr['wvals'][ci]) for rr in raws if rr['wvals'][ci] != '—')) if any(rr['wvals'][ci] != '—' for rr in raws) else '—' for ci in range(5)]
            if w_hrs:
                wvals[1] = gv(_max0([x[0] for x in w_hrs]))
                wvals[2] = gv(sum(x[0] for x in w_hrs) / 24)
            qh_list = [rr['qh'] for rr in raws if rr['qh']]
            q_hrs = [[sum(rnd(_ix(_ix(qh, hi), 0)) for qh in qh_list), sum(num(_ix(_ix(qh, hi), 1)) for qh in qh_list), _max0(num(_ix(_ix(qh, hi), 2)) for qh in qh_list), ''] for hi in range(24)] if qh_list else []
            has_q = any(rr['qvals'][0] != '—' for rr in raws)
            qvals = [str(sum(rnd(dnum(rr['qvals'][0])) for rr in raws if rr['qvals'][0] != '—')),
                     n1(sum(dnum(rr['qvals'][1]) for rr in raws if rr['qvals'][1] != '—')),
                     n1(_max0(dnum(rr['qvals'][2]) for rr in raws if rr['qvals'][2] != '—')), '', ''] if has_q else ['—', '—', '—', '', '']
            c_hr = [hv[1] for hv in hrs if hv[1] is not None]
            if not any_ca and c_hr:
                c_avg_s, any_ca = sum(c_hr) / 24, True   # no row's own average: the hours' (an idle hour = 0)
            if gk0 in ('slot', 'lock') and not any_cpk and not any_r:   # a lease has no process: a cell = how many were held that hour
                for hi in range(24):
                    hs_ = _uniq([x for rr in raws for x in ps(rr['hours'][hi][4]).split(', ') if x])
                    hrs[hi][4], hrs[hi][7:] = ', '.join(hs_), [len(hs_)]
                held = sum(1 for rr in raws if ps(rr['hours'][23][4]))
                agg = {'grp': gk0, 'hours': hrs, 'wh': w_hrs, 'wvals': wvals, 'wc': '', 'qh': q_hrs, 'qvals': qvals, 'lease': held, 'vals': ['n/a'] * 5}
            else:   # nothing running now but a history: now = 0, not unknown
                agg = {'grp': gk0, 'hours': hrs, 'wh': w_hrs, 'wvals': wvals, 'wc': '', 'qh': q_hrs, 'qvals': qvals,
                       'vals': [n1(c_now_s) if any_cn or any_cpk else '—', n1(c_pk_s) if any_cpk else '—', n1(c_avg_s) if any_ca else '—',
                                n1(r_now_s) if any_rn or any_r else '—', n1(r_pk_s) if any_r else '—']}
        cells_h = ''
        if gi or (gk0 == 'op' and op_tot is not None):
            _, cc, wc, qc, cv, wv_h, qv_h = fmt_row_bits(gn, agg, wsc_m if wm_r is not None else wsc_o, False)
            cells_h = re.sub('^<span ', '<span data-mv=c ', cc) + re.sub('^<span ', '<span data-mv=w ', wc) + re.sub('^<span ', '<span data-mv=q ', qc) + cv + wv_h + qv_h
        b_cells_h = ''
        if kb_rows:
            b_hrs = [[sum(rnd(_ix(_ix(kr.get('hours'), hi), 0)) for kr in kb_rows),
                      sum(num(_ix(_ix(kr.get('hours'), hi), 1)) for kr in kb_rows),
                      _max0(num(_ix(_ix(kr.get('hours'), hi), 2)) for kr in kb_rows)] for hi in range(24)]
            b_dn = sum(rnd(kr.get('done')) for kr in kb_rows)
            b_mn = sum(rnd(kr.get('min')) for kr in kb_rows)
            b_fl = sum(rnd(kr.get('failed')) for kr in kb_rows)
            b_wa = [num(kr.get('waitAvg')) for kr in kb_rows if rnd(kr.get('done')) > 0]
            b_kv = [str(b_dn), str(b_mn), str(b_fl), n1(sum(b_wa) / len(b_wa)) if b_wa else '0', n1(_max0(num(kr.get('waitMax')) for kr in kb_rows))]
            bkc = heat_cells(b_hrs, gh0, f'{gn}, builds per hour, last 24 h', lambda hv, gn=gn: f'{gn} · {rnd(hv[0])} builds · {n1(_ix(hv, 1))} build-min · max wait {n1(_ix(hv, 2))} min')
            bksp = ''.join("<span class=gc data-mv=b><span class='chip s-stuck'>" + b_kv[2] + '</span></span>' if ci == 2 and b_kv[2] != '0' else f"<span class='gc{' z' if b_kv[ci] == '0' else ''}' data-mv=b>{b_kv[ci]}</span>" for ci in range(5))
            b_cells_h = re.sub('^<span ', '<span data-mv=b ', bkc) + bksp
        return cells_h + b_cells_h

    groups = []
    for gk0, gn in gl.items():
        gi = [x for x in items if x['grp'] == gk0]
        kb = kinds if gk0 == 'build' else []
        kbr = kinds_raw if gk0 == 'build' else []
        if not gi and not kb and not (gk0 == 'op' and op_tot is not None):
            continue
        op = gk0 == 'machine'
        orph = len([x for x in gi if x['orphan']])
        wst = (('s-stuck', 'CPU over 80%') if any(x['tone'] == 'hot' for x in gi) else ('s-stuck', 'disk filling') if any(x['dk'] == 'hot' for x in gi)
               else ('s-oth', 'disk low') if any(x['dk'] == 'warn' for x in gi) else ('s-stuck', f'writes over {n1(hard)} GB/h') if any(x['wl'] >= 2 for x in gi)
               else ('s-oth', f'writes over {n1(soft)} GB/h') if any(x['wl'] >= 1 for x in gi) else ('s-oth', 'waits of 30+ min') if any(x['ql'] for x in gi)
               else ('s-oth', f'{orph} no live holder') if orph else ('s-oth', 'CPU peak over 80%') if any(x['tone'] == 'warn' for x in gi) else None)
        hr_g = heat_rows([{'busy': (x['busy'] or x['grp'] == 'machine') and x['has'], 'html': x['html']} for x in gi], 'rows', '24 h')
        hr_k = heat_rows(kb, 'kinds', '24 h').replace('class=gkx ', "class='gkx mb' ")
        cnt_html = (f"<span class='gcn gcn-c'>{len(gi) if gi else (1 if op_tot is not None else 0)}</span><span class='gcn gcn-b'>{len(kb)} kinds</span>"
                    if kb and gi else f"<span class=gcn>{len(gi) if gi else f'{len(kb)} kinds'}</span>")
        rgh_extra = grp_rollup_cells(gk0, gn, gi, kbr)
        groups.append(f"<div class='rgg{'' if op else ' cl'}{' hb' if kb else ''}{'' if gi else ' ob'}' data-g='rg-{gk0}'><div class='gk rgh{'' if rgh_extra else ' rgh-f'}{' dup' if op and rgh_extra else ''}'><span class=gn><button type=button class=rgb aria-expanded={'true' if op else 'false'}>"
                      f"<span class=gn0{op_tip if gk0 == 'op' else ''}>{gn}</span>{cnt_html}{f'<span class={chr(39)}chip {wst[0]}{chr(39)}>{wst[1]}</span>' if wst else ''}</button></span>{rgh_extra}</div>{hr_g}{hr_k}</div>")
    w_est = ' est.' if ps(writes.get('src')) != 'tracer' else ''
    tabs = "<div class=rgt role=group aria-label='metric'>" + ''.join(f"<button type=button data-m={k} aria-pressed={'true' if k == 'c' else 'false'}>{t}</button>"
                                                                       for k, t in (('c', 'CPU · RAM'), ('w', f'Writes GB{w_est}'), ('q', 'Waits min'), ('b', 'Builds min'))) + '</div>'
    leg_w = re.sub('^<div class=hk>', '<div class=hk data-mv=w>', legend(f'cell = GB{w_est} / hour · amber > {n1(soft)} · red > {n1(hard)}',
                   f'a cell ={w_est} GB written to disk in that clock hour (kit-owned processes by the resource, shell or lane that started them) · now = the last 60 min: amber over {n1(soft)}, red over {n1(hard)} GB (WATCH / ACT) · other processes: its top 3 in the tooltip · a disk row: GB its free space dropped'))
    leg_q = re.sub('^<div class=hk>', '<div class=hk data-mv=q>', legend('cell = wait min / hour', 'a cell = minutes agents waited for that resource in the hour · tap a cell for waits and who'))
    leg_b = (re.sub('^<div class=hk>', '<div class=hk data-mv=b>', legend('cell = build min / hour', 'a cell = busy build minutes in that hour (the build gate per kind) · tap a cell for builds and waits'))
             if kinds else '<div class=hk data-mv=b>no gated build in 24 h</div>')
    inner = (f"<div class=rgx data-m=c>{head_html}{tabs}<div class='gks w5 cpg rsh' data-mk=res-hour>{head}{''.join(groups)}</div>"
             f"{re.sub('^<div class=hk>', '<div class=hk data-mv=c>', lg)}{leg_w}{leg_q}{leg_b}</div>")
    return h.fold('res24', 'Resources · 24 h', heat_count(items), inner, open=True, tag='h4', cls=f"sub st cpu{' hot' if last and hot(last.get('all'), last.get('s')) else ''}")


def _group(xs, key):
    """Group-Object: groups in first-seen order, keys compared case-insensitively, the name = the first key seen."""
    out, ix = [], {}
    for x in xs:
        k = ps(key(x))
        if k.lower() not in ix:
            ix[k.lower()] = len(out)
            out.append((k, []))
        out[ix[k.lower()]][1].append(x)
    return out


def _in(v, xs):
    """Membership on strings, case-insensitive."""
    v = ps(v).lower()
    return any(ps(x).lower() == v for x in xs)


MAP_TOP = 3   # Runs map: commands per Kit / Other group before one summed "N more" row (page weight: the section file is re-sent on change)
MAP_PAGE = 20   # Runs map: rows one "N more" row opens (owner 2026-12-06: expand paged by 20)


def sp_sum(ss):
    """A record summed over parts: tokens, cost, minutes and hours added, the split by type, the largest context (usage.join_context);
    the time split only when every part has one."""
    from bossy.lib import usage as us
    ss = [s for s in ss or [] if s]
    c4 = t6 = None
    hsum = {}
    for s in ss:
        if s.get('cs') is not None:
            c4 = [num(_ix(c4, i)) + num(_ix(s['cs'], i)) for i in range(4)]
        if s.get('tm') is not None:
            t6 = [num(_ix(t6, i)) + num(_ix(s['tm'], i)) for i in range(6)]
        for k, v in (s.get('hrs') or {}).items():
            hsum[str(k)] = [num(_ix(hsum.get(str(k)), i)) + num(_ix(v, i)) for i in range(8)]
    tm_h = sum(1 for s in ss if s.get('tm') is not None)
    sm = lambda k: float(sum(num(s.get(k)) for s in ss))
    sk = lambda k: sm(k) if all(s.get(k) is not None for s in ss) else None   # a type split one part lacks: the total only
    return {'tok': sm('tok'), 'cost': sm('cost') if any(s.get('cost') is not None for s in ss) else None, 'in': sk('in'), 'out': sk('out'), 'cr': sk('cr'), 'cw': sk('cw'),
            'cs': c4, 'cx': us.join_context([s.get('cx') for s in ss]), 'tm': t6 if ss and tm_h == len(ss) else None, 'tmN': tm_h, 'tmAll': len(ss), 'min': sm('min'),
            'hrs': {k: hsum[k] for k in sorted(hsum)} if hsum else None}


def map_rollup(nodes):
    """A summing row of the Runs map (a session, "Workflows", "Agents", "N more"; owner 2026-12-06): per hour its rows' minutes added,
    tokens, cost, time and wall added, the highest context peak; 'c': per hour the rows active (a summing row's own 'c', else 1).
    nodes = [{'m': [24 minutes], 'sp': record or None, 'wall': minutes, 'c': [24 counts] or absent}]."""
    sps = [n['sp'] for n in nodes if n.get('sp')]
    sp = sp_sum(sps) if sps else None
    wall = float(sum(num(n.get('wall')) for n in nodes))
    if sp:
        sp['wall'] = wall
    cnt = lambda n, i: int(num(_ix(n['c'], i))) if n.get('c') else int(num(_ix(n.get('m'), i)) > 0)
    return {'m': [float(sum(num(_ix(n.get('m'), i)) for n in nodes)) for i in range(24)], 'sp': sp, 'wall': wall,
            'c': [sum(cnt(n, i) for n in nodes) for i in range(24)]}


def shell_cmds(shell_maps, keys):
    """Shell calls of one Shells row over the axis keys: {'kit': {label: 24 x [min, in, out, calls, CPU-busy min, sampled calls, their
    wall min]}, 'other': {...}} (session_history keys 'kit|label' / 'other|label')."""
    out = {'kit': {}, 'other': {}}
    for sh in shell_maps:
        for i, k in enumerate(keys):
            for key, x in ((sh or {}).get(k) or {}).items():
                g, _, lb = key.partition('|')
                c = out['kit' if g == 'kit' else 'other'].setdefault(lb or g, [[0.0] * 7 for _ in range(24)])[i]
                for n, v in enumerate(list(x)[:7] if isinstance(x, (list, tuple)) else []):
                    c[n] += num(v)
    return out


def no_record(sb, usage_at=None):
    """Why a board agent's row has no usage record, and where its time comes from (owner 2026-12-07: the exact reason, never a guess)."""
    who, tool, tf = ps(sb.get('n')) or 'the agent', ps(sb.get('tool')), ps(sb.get('tf'))
    src = 'time: board joined -> this sweep (still running)' if sb.get('live') else 'time: board joined -> last beat'
    if not tf:
        try:
            from _kit import status
            blind = bool(tool) and status.transcript_kind(tool) == 'none'
        except Exception:
            blind = False
        if blind:
            return f"no usage record: {who} joined the board from tool '{tool}', which has no transcript reader, so its tokens cannot be counted · {src}"
        return f"no usage record: no transcript was matched to {who}'s board session {ps(sb.get('bs')) or '(unnamed)'} (no transcript the sweep read holds its join line) · {src}"
    ua = dt(usage_at) if usage_at else None
    leaf, as_of = tf.replace('\\', '/').rsplit('/', 1)[-1], f" of {ua.strftime('%m-%d %H:%M')}" if ua else ''
    return f"no usage record: {who}'s transcript {leaf} is not in the usage pass{as_of} (bossy.py budget -Usage reads it) · {src}"


def runs_timeline(h, runs, agents, pages, usage_at=None, usage_agents=(), hx=None, sessions=(), shells=(), coord=()):
    """Render the Runs x Hour timeline heatmap grouped by day -> session -> Own turns / Workflows -> agents and shells."""
    import urllib.parse
    from bossy.lib import usage as us
    e, when, st_cls, is_fin, at = h.e, h.when, h.st_cls, h.is_fin, h.at
    t_of = lambda x: dt(x) if x else None
    lst = lambda v: list(v) if isinstance(v, (list, tuple)) else ([] if v is None else [v])

    def hrs(spans, h0, hm=None):   # [sample, minutes, that hour's 8 split values or None] per clock hour from h0 inside the spans
        out = []
        for hi in range(24):
            a0 = h0 + _TD(hours=hi)
            a1 = a0 + _TD(hours=1)
            m = 0.0
            for sp in [x for x in spans or [] if x]:
                s0, s1 = max(sp[0], a0), min(sp[1], a1)
                if s1 > s0:
                    m += (s1 - s0).total_seconds() / 60
            out.append([int(m > 0), min(60.0, m), hm.get(a0.strftime('%Y-%m-%d %H')) if hm else None])
        return out

    def sp_of(ss, base=None):   # split sums of steps (an agent row) or a run's own; tm only when every step has one
        sm = sp_sum(ss)
        if not base:
            return sm
        return {'tok': base.get('tok'), 'cost': base.get('cost'), 'in': base.get('in'), 'out': base.get('out'), 'cr': base.get('cr'), 'cw': base.get('cw'), 'cs': base.get('cs'),
                'cx': base.get('cx'), 'tm': base.get('tm') if sm['tm'] is not None else None, 'tmN': sm['tmN'], 'tmAll': sm['tmAll'], 'wall': base.get('wall'), 'hrs': sm['hrs']}
    code = lambda n: ps(n).split(' ')[0].split('@')[0]
    try:
        from bossy.lib import supervise as sv
        fin_ids = list(sv.finished_runs())
    except Exception:
        fin_ids = []
    try:
        lim_ids = [x for u in us.usage_limits(24) or [] for x in lst(u.get('runs'))]
    except Exception:
        lim_ids = []
    by_run = {}
    for a in [x for x in agents or [] if x]:
        rn = '' if ps(a.get('run')).lower() in ('', 'solo') else ps(a.get('run'))
        by_run.setdefault(rn, []).append(a)
    # a STUCK row with no sign of life for idle.graceMinutes is no running agent; a STOPPED / CRASHED row neither
    grace_m = num(param('idle.graceMinutes'))

    def is_dead(a):
        if not re.match('^STUCK', ps(a.get('state')), re.I):
            return False
        lt = t_of(a.get('last'))
        return bool(lt) and (at - lt).total_seconds() / 60 >= grace_m
    is_off = lambda a: is_fin(a) or is_dead(a) or bool(re.match('^(STOPPED|CRASHED)', ps(a.get('state')), re.I))
    is_wf = lambda a: bool(re.search(r'\(workflow\)$', ps(a.get('name')), re.I))

    def ag_sub(a):   # its span: joined (started) -> ended / last beat
        s1 = t_of(a.get('started') or a.get('since') or a.get('last'))
        dead, fin = is_dead(a), is_off(a)
        if not s1 and not fin:
            s1 = at
        if not fin:
            e1 = at
        else:
            ts = sorted(t for t in (t_of(a.get(k)) for k in ('ended', 'last', 'since')) if t)
            e1 = ts[-1] if ts else None
        if s1 and e1 and e1 < s1:
            e1 = s1
        m = re.search(r'\(([\w-]+)\)', ps(a.get('name')))
        tip = f"{ps(a.get('name'))}: {ps(a.get('state'))}" + ''.join(f' · {pre}{ps(a.get(k))}' for k, pre in (('doing', ''), ('next', 'next: '), ('budget', '')) if ps(a.get(k)).strip())
        return {'tf': ps(a.get('tx')), 'tool': ps(a.get('tool')), 'bs': ps(a.get('bs') or a.get('session')), 'ps': ps(a.get('ps')), 'n': code(a.get('name')), 'sub': m.group(1) if m else None, 'ar': ps(a.get('area')),
                'st': 'STUCK' if dead else 'finished' if fin else re.sub(r'\s.*', '', ps(a.get('state'))), 'live': not fin, 'since': None if fin else a.get('since'),
                'spans': [[s1, e1]] if s1 and e1 else [], 'tip': tip, 'tok': None, 'sp': None}
    items, seen = [], set()
    new_id = {}   # the run's newest folder (a resumed run's older folder ended)
    for r in [x for x in runs or [] if x]:
        k0 = ps(r.get('run'))
        if not new_id.get(k0) or ps(r.get('started')) > new_id[k0][1]:
            new_id[k0] = [ps(r.get('id')), ps(r.get('started'))]
    wf_run = {}   # a workflow's board run name can differ from its usage name: its "(workflow)" status row names the workflow id
    for a in [x for x in agents or [] if x and is_wf(x)]:
        m = re.search(r'\b(wf_[\w-]+)', ps(a.get('task')))
        if m:
            wf_run[m.group(1)] = ps(a.get('run'))
    on_ag = lambda ag: [a for a in ag if a and not is_off(a) and not is_wf(a)]
    step_key = lambda s: code(ps(s.get('label')).split(':', 1)[1]) if ':' in ps(s.get('label')) else ps(s.get('label'))

    def merge_sp(sp):   # a run's hours: the union of its steps' spans
        o = []
        for p in sorted([x for x in sp if x], key=lambda x: x[0]):
            if o and p[0] <= o[-1][1]:
                if p[1] > o[-1][1]:
                    o[-1] = [o[-1][0], p[1]]
            else:
                o.append([p[0], p[1]])
        return o

    def step_subs(steps):   # a run's agent rows: its steps grouped by step label
        subs = []
        for gn, g in _group([s for s in steps or [] if s and s.get('at')], step_key):
            res = _uniq([ps(s.get('result')) for s in g])
            spans = []
            for s in g:
                t1 = t_of(s.get('at'))
                if t1:
                    spans.append([t1 - _TD(minutes=num(s.get('min'))), t1])
            subs.append({'n': gn, 'sub': ', '.join(_uniq([ps(s.get('role')) for s in g if ps(s.get('role'))])),
                         'st': 'running' if _in('running', res) else 'failed' if _in('fail', res) or _in('stuck', res) else '', 'live': _in('running', res), 'spans': spans,
                         'tip': f"{gn}: " + ' · '.join(f"{ps(s.get('label'))} {ps(s.get('result'))} {rnd(s.get('min'))} min" for s in g),
                         'tok': float(sum(num(s.get('tok')) for s in g)), 'sp': sp_of(g)})
        return subs

    def day_parts(it, steps):   # an ended run over several days: a row per day with that day's steps (Per day counts each on its day)
        ax0 = hour0(at)
        dk_ = lambda s: '~' if t_of(s['at']) > ax0 else t_of(s['at']).strftime('%Y-%m-%d')   # '~': the 24 h axis (Today)
        parts = sorted(_group([s for s in steps or [] if s and t_of(s.get('at'))], dk_), key=lambda g: g[0])
        if len(parts) < 2:
            return [it]
        out, rest, done_w = [], dict(it['sp'] or {}), 0.0
        for i, (k, ss) in enumerate(parts):
            sp = sp_of(ss)
            if i < len(parts) - 1:
                for f in ('tok', 'cost', 'in', 'out', 'cr', 'cw'):
                    if rest.get(f) is not None and sp.get(f) is not None:
                        rest[f] = max(0.0, num(rest[f]) - num(sp[f]))
                if rest.get('cs') and sp.get('cs'):
                    rest['cs'] = [max(0.0, num(_ix(rest['cs'], j)) - num(_ix(sp['cs'], j))) for j in range(4)]
            sb = step_subs(ss)
            act = merge_sp([p for x in sb for p in x['spans']])
            wall = float(sum(num(s.get('min')) for s in ss))
            if i < len(parts) - 1:
                done_w += wall
            else:   # the last day: the run's own totals less the days before (a step-less token or minute stays with it)
                wall = max(0.0, num(it.get('wall')) - done_w) if it.get('wall') is not None else wall
                sp = dict(rest, wall=wall, hrs=sp.get('hrs'), tm=sp.get('tm'), tmN=sp.get('tmN'), tmAll=sp.get('tmAll'))
            out.append(dict(it, id=it['id'] if i == len(parts) - 1 else f"{it['id']}@{k}", s=act[0][0] if act else it['s'], e=act[-1][1] if act else it['e'], subs=sb,
                            act=act, sp=sp, tok=sp.get('tok'), cost=sp.get('cost'), wall=rnd(wall),
                            oc=' '.join(_uniq([ps(s.get('result')) for s in ss if ps(s.get('result'))]))))
        return out[::-1]   # the run's own id first: its agents' transcripts and shells join it
    for r in [x for x in runs or [] if x]:
        r_names = _uniq([n for n in [ps(r.get('run'))] + [wf_run.get(ps(i)) for i in lst(r.get('ids')) + [r.get('id')]] if n])
        r_ag = [a for n in r_names for a in by_run.get(n, [])]
        wf_end = any(is_wf(a) and is_fin(a) for a in r_ag)
        done = _in(r.get('id'), fin_ids)
        live = not done and ((ps(r.get('status')).lower() == 'running' and not wf_end) or (bool(on_ag(r_ag)) and (new_id.get(ps(r.get('run'))) or [None])[0] == ps(r.get('id'))))
        lim = _in(r.get('id'), lim_ids)
        e0 = at if live else t_of(r.get('at'))
        s0 = t_of(r.get('started')) or e0
        if not s0 or not e0:
            continue
        seen.update(r_names)
        seen.add(ps(r.get('id')))
        subs = step_subs(r.get('steps'))
        if live:
            for a in on_ag(r_ag):
                as_ = ag_sub(a)
                hit = next((x for x in subs if ps(x['n']).lower() == ps(as_['n']).lower()), None)
                if hit:
                    hit.update(st=as_['st'], live=True, tip=f"{hit['tip']} · {as_['tip']}")
                else:
                    subs.append(as_)
        # one name: the run's topic in full, else its shown label; the id: the title's tooltip
        roles = ps(r.get('roles'))
        items.append({'id': ps(r.get('id')), 'run': ps(r.get('run')),
                      'label': ps(r.get('topic')).strip() if ps(r.get('topic')).strip() else ps(r.get('label')) if ps(r.get('label')).strip() else ps(r.get('run')),
                      'mandate': ps(r.get('mandate')), 'kind': ps(r['kind']) if r.get('kind') else 'test' if re.search('checky', roles, re.I) else 'kit' if re.match('kitty', roles, re.I) else 'build',
                      'live': live, 'state': 'limit' if lim and not live else ps(r.get('state')), 'lastAt': r.get('lastAt'), 'act': merge_sp([sp for x in subs for sp in x['spans']]),
                      's': s0, 'e': e0, 'tok': r.get('tok'), 'cost': r.get('cost'), 'wall': r.get('wall'), 'sp': sp_of(r.get('steps'), r),
                      'oc': ' '.join(_uniq([ps(s.get('result')) for s in r.get('steps') or [] if s and ps(s.get('result'))])), 'subs': subs,
                      'wfs': [ps(i) for i in lst(r.get('ids')) + [r.get('id')] if i], 'tfs': [ps(a.get('tx')) for a in r_ag if a.get('tx')], 'names': [code(a.get('name')) for a in r_ag]})
        if not live:
            items[-1:] = day_parts(items[-1], r.get('steps'))
    # board-only agents: tokens from their own transcript (usage agentSteps), matched by path, else by file name
    tx_key = lambda p: ps(p).lower().replace('\\', '/')
    ax_path, ax_leaf = {}, {}
    for x in [x for x in usage_agents or [] if x and x.get('tf')]:
        ax_path[tx_key(x['tf'])] = x
        ax_leaf[tx_key(x['tf']).rsplit('/', 1)[-1]] = x
    # proof only: a board agent belongs to a workflow run by the run it joined with or its transcript in workflows/<run id>
    wf_ids = {ps(i) for r in runs or [] if r for i in lst(r.get('ids')) + [r.get('id')] if i}
    wf_dir = lambda tf: (re.search(r'[\\/]workflows[\\/]([^\\/]+)[\\/]', ps(tf)) or [None, None])[1]
    for rn in [k for k in by_run if k not in seen]:
        al = [sb for sb in (ag_sub(a) for a in by_run[rn]) if sb['spans'] and wf_dir(sb['tf']) not in wf_ids]
        if not al:
            continue
        # a named run: one row; no run name: one 'Other' row per day (live ones: one), its agents under it
        for subs in ([al] if rn else [g for _, g in _group(al, lambda x: 'live' if x['live'] else x['spans'][0][1].strftime('%Y-%m-%d'))]):
            o_key = 'live' if any(x['live'] for x in subs) else subs[0]['spans'][0][1].strftime('%Y-%m-%d')
            own = []
            for sb in subs:
                kx = tx_key(sb['tf'])
                x = (ax_path.get(kx) or ax_leaf.get(kx.rsplit('/', 1)[-1])) if kx else None
                if not x:
                    sb['why'] = no_record(sb, usage_at)
                else:
                    sb['sp'], sb['tok'] = sp_of([x]), num(x.get('tok'))
                    xt = t_of(x.get('at'))
                    if xt and x.get('min') is not None and sb['spans']:
                        x0, sp0 = xt - _TD(minutes=num(x['min'])), sb['spans'][0]
                        sb['spans'] = [[min(x0, sp0[0]), xt if not sb['live'] and xt > sp0[1] else sp0[1]]]
                    own.append(x)
            lv = any(x['live'] for x in subs)   # a live row that joined after the sweep began ends at its start: 0 min, never -1
            s0 = min(x['spans'][0][0] for x in subs)
            e0 = max(at, s0) if lv else max(x['spans'][0][1] for x in subs)
            rsp = sp_of(own) if own else None
            tp0 = ps(us.run_shown_row(rn, us.board_run_topic(by_run[rn]) or '')[2]).strip() if rn else ''
            u_sub = _uniq([x['sub'] for x in subs if x['sub'] is not None])
            items.append({'id': f'board-{rn}' if rn else f'board-other-{o_key}', 'run': rn, 'label': (tp0 or rn) if rn else 'Other', 'grp': None if rn else 'agents',
                          'kind': ps(subs[0]['sub']) if len(u_sub) == 1 else 'agents', 'live': lv, 'act': merge_sp([p for x in subs for p in x['spans']]),   # its agents' hours, not first join -> last beat
                          'state': 'limit' if not lv and any(_in(wf_dir(x['tf']), lim_ids) for x in subs if wf_dir(x['tf'])) else None,
                          's': s0, 'e': e0, 'tok': (rsp or {}).get('tok'), 'cost': (rsp or {}).get('cost'), 'wall': rnd((e0 - s0).total_seconds() / 60), 'sp': rsp, 'oc': '', 'subs': subs,
                          'why': '' if rsp else '\n'.join(_uniq([x['why'] for x in subs if x.get('why')])), 'names': [x['n'] for x in subs]})

    # the tree (owner 2026-12-06, session first): Day -> Session (the rollup of all below, each token once) -> Own turns (its Shells) ·
    # Workflows -> run -> Agents -> agent -> its Shells · Agents (the session's own Agent-tool agents) -> agent -> its Shells; runs of no
    # known session under "No session". Each command sits under one agent or the session's own turns; build / test / kit: chips + a filter.
    from bossy.lib.session_history import cmd_group, cmd_label
    hx = hx or {}
    h_ax = at.replace(hour=0, minute=0, second=0, microsecond=0) + _TD(hours=at.hour - 23)
    ax_keys = [(h_ax + _TD(hours=i)).strftime('%Y-%m-%d %H') for i in range(24)]

    def hour_spans(mins, live_end=None, keys=None):   # {hour key: minutes} on the axis (or an older day's keys) -> spans (a cell = those minutes)
        out = []
        for k in keys or ax_keys:
            m = num(mins.get(k))
            if m > 0:
                a0 = _D.strptime(k, '%Y-%m-%d %H').replace(tzinfo=at.tzinfo)
                out.append([a0, live_end if live_end and k == ax_keys[-1] else a0 + _TD(minutes=min(60.0, m))])
        return out

    def rec_of(xs, model, keys=None):   # session / agent transcripts -> the columns' record over the axis or keys (tokens per hour priced by the main model)
        hrs_, t4, tm, mins = {}, [0] * 4, [0.0] * 6, {}
        has_tm = any(x.get('tmh') is not None for x in xs)
        for x in xs:
            for k in keys or ax_keys:
                m, v = num((x.get('hours') or {}).get(k)), (x.get('hourTok') or {}).get(k)
                if m:
                    mins[k] = num(mins.get(k)) + m
                if isinstance(v, list) and any(v):
                    c4 = us.usage_cost_split(list(v[:4]) + [0], model) or [0.0] * 4
                    hrs_[k] = [num(_ix(hrs_.get(k), i)) + num(_ix(v, i)) for i in range(4)] + [num(_ix(hrs_.get(k), 4 + i)) + c4[i] for i in range(4)]
                    t4 = [t4[i] + num(_ix(v, i)) for i in range(4)]
                th = (x.get('tmh') or {}).get(k)
                if th:
                    tm = [tm[i] + num(_ix(th, i)) for i in range(6)]
        cs = [sum(num(_ix(v, 4 + i)) for v in hrs_.values()) for i in range(4)] if hrs_ and us.usage_cost_split([1, 1, 1, 1, 0], model) else None
        return {'tok': float(sum(t4)), 'in': t4[0], 'out': t4[1], 'cr': t4[2], 'cw': t4[3], 'cs': cs, 'cost': sum(cs) if cs else None,
                'tm': [round(x, 1) for x in tm] if has_tm else None, 'min': round(sum(mins.values()), 1), 'hrs': hrs_ or None}, mins
    hx_ag = [x for x in hx.get('agents') or [] if x]
    wf_sess = dict(hx.get('wfSess') or {}, **{ps(a.get('wf')): ps(a.get('parent')) for a in hx_ag if a.get('wf') and a.get('parent')})
    tf_sess = {}
    for a in hx_ag:
        if a.get('parent') and a.get('tf'):
            tf_sess.setdefault(tx_key(a['tf']), ps(a['parent']))
            tf_sess.setdefault(tx_key(a['tf']).rsplit('/', 1)[-1], ps(a['parent']))
    sess_tf = lambda t: tf_sess.get(tx_key(t)) or tf_sess.get(tx_key(t).rsplit('/', 1)[-1]) or ''
    known_tf = {tx_key(sb.get('tf')) for it in items for sb in it['subs'] if sb.get('tf')}
    for it in [x for x in items if not x.get('wfs')]:   # a board agent with no transcript (its join's SESSION line cut): its session's one agent of that role alive at its join
        for sb in [x for x in it['subs'] if not x.get('tf') and x.get('ps') and x['spans']]:
            j0 = sb['spans'][0][0]
            hit = [a for a in hx_ag if ps(a.get('parent')) == sb['ps'] and ps(a.get('role')) == ps(sb.get('sub')) and not a.get('wf') and tx_key(a.get('tf')) not in known_tf
                   and t_of(a.get('first')) and t_of(a.get('last')) and t_of(a['first']) - _TD(minutes=2) <= j0 <= t_of(a['last'])]   # param-ok: clock slack
            if len(hit) == 1:
                ar, _ = rec_of(hit, hit[0].get('model') or '')
                sb.update(tf=ps(hit[0]['tf']), sp=ar, tok=ar['tok'], why='')
                known_tf.add(tx_key(hit[0]['tf']))
        if not it.get('sp') and any(sb.get('sp') for sb in it['subs']):
            it['sp'] = sp_sum([sb['sp'] for sb in it['subs'] if sb.get('sp')])
            it['tok'], it['cost'] = it['sp']['tok'], it['sp']['cost']
            if all(sb.get('sp') for sb in it['subs']):   # a partial total keeps the reason for the rest
                it['why'] = ''
    wf_item, tx_item, nm_item = {}, {}, {}
    for it in items:
        wfs = it.pop('wfs', None) or []
        it['wf'] = bool(wfs)
        for w in wfs:
            wf_item.setdefault(w, it)
        tfs = [t for t in (it.pop('tfs', None) or []) + [ps(sb.get('tf')) for sb in it['subs']] if t]
        for t in tfs:
            tx_item.setdefault(tx_key(t), it)
            tx_item.setdefault(tx_key(t).rsplit('/', 1)[-1], it)
        for n in it.pop('names', None) or []:
            nm_item.setdefault(ps(n).lower(), it)
        it['sess'] = (next((wf_sess[w] for w in wfs if wf_sess.get(w)), '') or next((sess_tf(t) for t in tfs if sess_tf(t)), '')
                      or next((sb['ps'] for sb in it['subs'] if sb.get('ps')), ''))   # a board agent's session: usage.board_run_agents 'ps'
    loose = {}
    for a in hx_ag:   # an agent's shell calls on its own row: a workflow step group (by its step label), a board agent (by transcript)
        k = tx_key(a.get('tf'))
        it = wf_item.get(ps(a.get('wf'))) or tx_item.get(k) or tx_item.get(k.rsplit('/', 1)[-1])
        if it is None:
            loose.setdefault(ps(a.get('parent')), []).append(a)
            continue
        if a.get('wf'):
            key = step_key({'label': a.get('desc')}).lower()
            sb = next((x for x in it['subs'] if ps(x['n']).lower() == key), None) or next(
                (x for x in it['subs'] if len(ps(a.get('desc'))) >= 40 and len(key) >= 8 and ps(x['n']).lower().startswith(key)), None)   # desc: 40 chars
        else:
            sb = next((x for x in it['subs'] if x.get('tf') and tx_key(x['tf']).rsplit('/', 1)[-1] == k.rsplit('/', 1)[-1]), None)
            if sb is not None and ps(a.get('desc')).strip():
                sb['task'] = ps(a['desc']).strip()   # a board agent's task: the Agent tool's description
        if sb is None:   # a transcript with no step or board row: its own agent row (time only; its tokens are in the run's)
            _, am = rec_of([a], a.get('model') or '')
            key = (step_key({'label': a.get('desc')}) if a.get('wf') else '') or ps(a.get('role')) or 'agent'
            sb = {'tf': ps(a.get('tf')), 'n': key, 'sub': ps(a.get('role')) or None, 'ar': '', 'st': '' if a.get('done') else 'running', 'live': not a.get('done'),
                  'since': None, 'spans': hour_spans(am), 'tip': f"{key} · {ps(a.get('desc'))} · no step record\ntranscript {ps(a.get('tf'))}", 'tok': None, 'sp': None}
            it['subs'].append(sb)
        sb.setdefault('sh', []).append(a.get('shells') or {})
    lv_by = {ps(s.get('session')): s for s in sessions or [] if s and s.get('session')}
    ss_all = [s for s in hx.get('sessions') or [] if s and not s.get('hidden') and s.get('kind', 'interactive') in ('coordinator', 'interactive', 'heartbeat')]
    part_of = {}
    for s in ss_all:   # the launch transcript a resume replaced within minutes of the live process start: the same session, one row
        f0, l0 = t_of(s.get('first')), t_of(s.get('last'))
        if s['id'] in lv_by or not (f0 and l0):   # a live session is never another's launch transcript
            continue
        near = [(abs((f0 - st0).total_seconds()), sid) for sid, lv in lv_by.items() for st0 in [t_of(lv.get('started'))]
                if st0 and abs((f0 - st0).total_seconds()) <= 600 and (l0 - st0).total_seconds() <= 300]
        if not near and s.get('kind') == 'heartbeat':   # a heartbeat fired as Claude Code started: the session /resume opened in that process next
            near = [(abs((st0 - f0).total_seconds()), o['id']) for o in ss_all if o.get('kind') != 'heartbeat' and o.get('dir') == s.get('dir')
                    for g in o.get('segs') or [] for st0 in [t_of(_ix(g, 0))] if st0 and -60 <= (st0 - f0).total_seconds() <= 600]
            near = near if len({x[1] for x in near}) == 1 else []   # two candidates: unknown, its own row
        if near:
            part_of[s['id']] = min(near)[1]   # the nearest start only
    sgrp = {}
    for s in ss_all:
        root = part_of.get(s['id'], s['id'])
        sgrp.setdefault(part_of.get(root, root), []).append(s)   # a heartbeat folded into a launch transcript: that one's group
    cx_by = {ps(c.get('session')): c.get('cx') for c in coord or [] if c and c.get('session')}
    s_meta = {}   # session id (any part) -> its group id, name, kind, title
    me_it = None
    for sid, parts in sgrp.items():
        lv = lv_by.get(sid) or {}
        head = next((p for p in parts if p['id'] == sid), parts[0])
        hd_t = ps(head.get('title')).strip()
        name = ps(lv.get('name')) or (f'{sid[:8]} · {hd_t[:40]}' if hd_t and hd_t != sid[:8] else sid[:8])   # an ended session: its id + first prompt (owner 2026-12-09)
        ids = _uniq([sid] + [p['id'] for p in parts])
        model = next((p.get('model') for p in parts if p.get('model')), '')
        ttl = (f"{' · '.join(_uniq([ps(p.get('title')) for p in parts if p.get('title')]))}\nsession {', '.join(ids)}"
               + (f"\nproject folder {ps(head.get('dir'))}" if head.get('dir') else ''))
        for i in ids:
            s_meta[i] = {'sid': sid, 'name': name, 'kind': ps(head.get('kind')) or 'interactive', 'ttl': ttl}
        own, mins = rec_of(parts, model)
        own['cx'] = next((cx_by[i] for i in ids if cx_by.get(i)), None)
        subs = []
        for a in [a for i in ids for a in loose.get(i, [])]:
            ar, am = rec_of([a], a.get('model') or model)
            if not am and not ar['tok'] and not a.get('shells'):
                continue
            nm = ps(a.get('role')) or 'agent'
            subs.append({'tf': ps(a.get('tf')), 'n': nm, 'lb': ps(a.get('desc')) or nm, 'sub': nm, 'ar': '', 'st': '' if a.get('done') else 'running', 'live': not a.get('done'),
                         'since': None, 'spans': hour_spans(am), 'tip': f"{nm} · {ps(a.get('desc'))} · no run on the board\ntranscript {ps(a.get('tf'))}", 'tok': ar['tok'], 'sp': ar,
                         'sh': [a.get('shells') or {}]})
        act = hour_spans(mins, at if lv else None)
        sh = [p.get('shells') or {} for p in parts]
        if act or lv or subs or any(k in ax_keys for sh_x in sh for k in sh_x):   # shell calls of older days only: their day rows (an empty row on the axis start)
            s0 = t_of(lv.get('started')) if lv else None
            s0 = max(s0, h_ax) if s0 else (act[0][0] if act else h_ax)
            e0 = at if lv else max(([act[-1][1]] if act else [s0]) + [p[1] for x in subs for p in x['spans']])
            it = {'id': f'sess-{sid[:8]}', 'run': name, 'label': name, 'mandate': ttl, 'kind': 'session', 'grp': 'sessions', 'live': bool(lv), 'state': None, 'lastAt': None,
                  'act': act, 's': s0, 'e': e0, 'tok': own['tok'], 'cost': own['cost'], 'wall': rnd(sum(num(v) for v in mins.values())), 'sp': own, 'oc': '', 'subs': subs,
                  'sh': sh, 'sid': sid, 'sess': sid}
            items.append(it)
            nm_item.setdefault(name.lower(), it)
            if lv.get('me') or (lv and not me_it):
                me_it = it
        for p in parts:   # older days: a row per day of the session's own turns (the day before the axis: only its hours before it)
            for d, dv in (p.get('days') or {}).items():
                d0 = _D.strptime(d, '%Y-%m-%d').replace(tzinfo=at.tzinfo) if at.tzinfo else _D.strptime(d, '%Y-%m-%d')
                if d0.date() >= at.date() or (at - d0).days > 7:
                    continue
                ov = [k for k in ax_keys if k.startswith(d)]
                m_d = num(_ix(dv, 0)) - sum(num((p.get('hours') or {}).get(k)) for k in ov)
                t_d = num(_ix(dv, 1)) - sum((lambda v: sum(num(x) for x in v) if isinstance(v, list) else num(v))((p.get('hourTok') or {}).get(k)) for k in ov)   # a pre-V4 report: ints
                tmd = (p.get('tmd') or {}).get(d)
                tm_d = [num(_ix(tmd, i)) - sum(num(_ix((p.get('tmh') or {}).get(k), i)) for k in ov) for i in range(6)] if tmd else None
                if m_d <= 0 and t_d <= 0:
                    continue
                e1 = min(at, d0 + _TD(hours=23, minutes=59))   # param-ok: end of the day
                kd = [k for k in (f'{d} {i:02d}' for i in range(24)) if k not in ov]   # its clock hours (session_history keeps 8 days of them)
                dr, dm = rec_of([p], model, kd)
                full = dr['tok'] >= 0.99 * t_d > 0   # every token of the day has its hour: its cost and type split too
                items.append({'id': f"sess-{p['id'][:8]}-{d}", 'run': name, 'label': name, 'mandate': ttl, 'kind': 'session', 'grp': 'sessions', 'live': False, 'state': None,
                              'lastAt': None, 'act': hour_spans(dm, keys=kd), 's': d0, 'e': e1, 'tok': t_d, 'cost': dr['cost'] if full else None, 'wall': round(m_d, 1), 'oc': '',
                              'subs': [], 'sid': sid, 'sess': sid, 'olb': 'Heartbeat turns' if p.get('kind') == 'heartbeat' else '',
                              'sp': dict({k: dr[k] for k in ('in', 'out', 'cr', 'cw', 'cs', 'cost')} if full else {}, tok=t_d, min=round(m_d, 1), tm=tm_d, tmN=1 if tm_d else 0,
                                         tmAll=1, wall=round(m_d, 1), hrs=dr['hrs'])})
    for c in [x for x in shells or [] if x]:   # a live shell: a chip on its command's row, under its agent or its session's own turns
        ow = ps(c.get('owner')).lower()
        it = nm_item.get(ow)
        tg = None
        if it is not None:
            tg = next((sb for sb in it['subs'] if ow and (ps(sb.get('n')).lower() == ow or ow.endswith('-' + ps(sb.get('n')).lower()))), None)
            tg = tg or (it if it.get('grp') == 'sessions' else next((sb for sb in it['subs'] if sb.get('live')), None))
        tg = tg or me_it
        if tg is not None:
            tg.setdefault('chips', []).append(dict(c, lb=cmd_label(ps(c.get('cmd'))), g=cmd_group(ps(c.get('cmd')), ps(c.get('dir')))))

    def chip_of(c):   # a live shell's chip (hover: PID, state, command, progress)
        st = ps(c.get('state')) or 'running'
        tip = f"PID {ps(c.get('pid'))} · {st} · {ps(c.get('age'))} min · {ps(c.get('owner'))}" + (f" · {ps(c.get('dir'))}" if c.get('dir') else '') + f"\n{ps(c.get('cmd'))}"
        tip += ''.join(f'\n{x}' for x in (f"› {ps(c.get('last'))}" if ps(c.get('last')).strip() else '', f"CPU {ps(c['cpuNow'])}%" if c.get('cpuNow') is not None else '',
                                          f"quiet {ps(c['quiet'])} min" if c.get('quiet') else '', f"next: {ps(c.get('next'))}" if ps(c.get('next')).strip() else '') if x)
        return f"<span class='chip {'s-act' if st == 'running' else 's-oth'}' title='{e(tip)}'>{e(st.lower())} {e(ps(c.get('age')))}m</span>"

    def shells_html(it, h0, now_at, gid, lv):   # one Shells row -> Kit / Other (by the program's resolved path) -> commands, the Runs cells and columns
        keys = [(h0 + _TD(hours=i)).strftime('%Y-%m-%d %H') for i in range(24)]
        cm = shell_cmds(it.get('sh') or [], keys)
        chips = {}
        for c in it.get('chips') or []:
            o = 'other' if c['g'] == 'kit' else 'kit'
            if c['lb'] not in cm[c['g']] and c['lb'] in cm[o]:
                c['g'] = o   # the same command counted in the other group (a live shell's cwd is unknown)
            chips.setdefault((c['g'], c['lb']), []).append(c)
            cm[c['g']].setdefault(c['lb'], [[0.0] * 7 for _ in range(24)])
        if not any(cm.values()):
            return ''
        sum7 = lambda rows: [[sum(r[i][j] for r in rows) for j in range(7)] for i in range(24)]

        def line(cls, lb, c24, chp, tip, l1, btn=False, small=''):
            t7 = [sum(c[j] for c in c24) for j in range(7)]
            tm = [0.0, 0.0, 0.0, 0.0, round(t7[4], 1), round(max(0.0, t7[6] - t7[4]), 1)] if t7[5] else None
            o = {'tok': t7[1] + t7[2], 'in': t7[2], 'out': t7[1], 'cr': None, 'cw': None, 'cost': None, 'tm': tm, 'tmN': 1 if tm else 0, 'tmAll': 1, 'wall': round(t7[0], 1), 'cx': None}
            tip = f"{tip}: {int(t7[3])} calls" + (f' · CPU sampled on {int(t7[5])}' if t7[5] else ' · no CPU sample')
            hv = [[int(c[0] > 0), min(60.0, c[0]), None] for c in c24]   # minutes only: a call's tokens are estimates (the columns)
            nm = f"<button type=button class=rtg aria-expanded=false>{e(lb)}</button>" if btn else f'<span translate=no>{e(lb)}</span>'
            return (f"<div class='gk {cls}{' rgh rr' if btn else ''} f' style='--lv:{l1}'><span class=gn title='{e(tip)}'>{nm}{f'<small>{small}</small>' if small else ''}"
                    f"{''.join(chip_of(c) for c in chp)}</span>{cells(lb, hv, False, h0, now_at)}{vcol(o, us.split_tip(o), o['wall'])}</div>")
        grp_h, all_c, n_live = [], [], 0
        for g, gl in (('kit', 'Kit scripts'), ('other', 'Other programs')):
            rows = sorted(cm[g].items(), key=lambda kv: (not chips.get((g, kv[0])), -sum(c[0] for c in kv[1]), -sum(c[3] for c in kv[1])))
            if not rows:
                continue
            keep = max(MAP_TOP, sum(1 for lb, _ in rows if chips.get((g, lb))))
            shown, rest = (rows, []) if len(rows) <= keep + 1 else (rows[:keep], rows[keep:])
            body = ''.join(line('sh3', lb, c, chips.get((g, lb), []), lb, lv + 2) for lb, c in shown)
            if rest:
                body += line('sh3', f'{len(rest)} more commands', sum7([c for _, c in rest]), [], f"summed: {', '.join(lb for lb, _ in rest[:12])}", lv + 2)
            gc = sum7([c for _, c in rows])
            all_c.append(gc)
            nl = sum(len(v) for (g2, _), v in chips.items() if g2 == g)
            n_live += nl
            grp_h.append(f"<div class='rgg cl' data-g='{gid}-{g}'>{line('sh2', gl, gc, [], gl, lv + 1, True, f'{len(rows)} commands' + (f' · {nl} live' if nl else ''))}{body}</div>")
        n_cmd = sum(len(v) for v in cm.values())
        sm = f'{n_cmd} commands' + (f' · {n_live} live' if n_live else '')
        return f"<div class='rgg cl' data-g='{gid}'>{line('sh1', 'Shells', sum7(all_c), [], 'Shells', lv, True, sm)}{''.join(grp_h)}</div>"

    def vcol(o, tip, wall, s1=None, why=''):   # tokens · cost and time: one split cell each; no transcript: its elapsed time, no tokens
        if not o:
            ua = dt(usage_at) if usage_at else None
            cnt = bool(ua and s1 and ua < s1)
            ttl = 'tokens are counted when the usage pass reaches this run' if cnt else e(why) or 'no usage record: the agent started outside a workflow and no transcript of it was found (another tool, or not read yet)'
            txt = f"Counting… (usage as of {ua.strftime('%H:%M')})" if cnt else 'No usage record'
            return f"{us.context_cell(None)}<span class='gc z' title='{ttl}'>{txt}</span><span class=gc>{f'{rnd(wall)} min' if wall is not None else '—'}</span>"
        return (f"{us.context_cell(o.get('cx'), tip.split(chr(10))[0])}{us.split_cell(o, 'tc', tip)}"
                f"{us.split_cell(o, 'time', us.split_tip({k: o.get(k) for k in ('tm', 'tmN', 'tmAll', 'min', 'wall')}))}")

    def cells(nm, hv0, has_t, h0, now_at, cnt=None):   # an hour cell: minutes active (lower) under that hour's output tokens (upper; the row's peak)
        pk = max(1.0, _max0(num(_ix(hv[2], 1)) for hv in hv0))
        if cnt is not None:
            hv0 = [list(hv[:3]) + [int(num(_ix(cnt, i)))] for i, hv in enumerate(hv0)]

        def mins(hv):   # a summing row: its rows' minutes added (parallel agents pass 60 per hour; owner 2026-12-07)
            if cnt is None:   # the name ends the title line: its numbers stay out of it
                return f'{ps(nm)}\n{rnd(hv[1])} min active'
            return f'{ps(nm)}\n{rnd(hv[1])} agent-min · {_ix(hv, 3) or 0} runs + agents'
        if not has_t:
            return re.sub(r"<i style='--a:0%' title='[^']*'></i>", '<i></i>', heat_cells(
                hv0, h0, f'{ps(nm)}, minutes active per hour', lambda hv: mins(hv) + '\nno token record for this row (no usage record)', None, 'rn', now_at))

        def tip(hv):
            s = mins(hv)
            if hv[2] is None:
                s += '\nno token record for this hour (no model call in it was read)'
            else:
                t8 = list(hv[2])
                s += '\n' + us.split_tip({'in': _ix(t8, 0), 'out': _ix(t8, 1), 'cr': _ix(t8, 2), 'cw': _ix(t8, 3), 'cs': t8[4:8], 'tok': 1})
            return s

        def cell(hv):
            o1 = num(_ix(hv[2], 1))
            return [heat_shade(o1 / pk) if o1 > 0 else 0, compact_num(o1) if o1 > 0 else '', heat_shade(num(hv[1]) / 60), heat_num(hv[1])]
        return re.sub(r"<i style='--a:0%;--b:0%' title='[^']*'><span class='t'></span><span class='u'></span></i>", '<i></i>',
                      heat_cells(hv0, h0, f'{ps(nm)}, output tokens over minutes active per hour', tip, cell, 'sp rs', now_at))

    def head(h0, clock=False):
        return (f"<div class='gk gh'><span class=gn>session · run · agent · hour</span><span class='gs0 hrs' aria-hidden=true>{hour_head(h0, clock)}</span>"
                "<span class='gc cxc'><small>context peak</small></span><span class=gc><small>tokens · cost</small></span><span class=gc><small>time</small></span></div>")

    def kind_key(k):
        k = ps(k)
        for rx, v in (('^(kit|kitty)$', 'kit'), ('^(test|checky)$', 'test'), ('^(learny|tidy)$', 'learny'), ('^(deploy|opsy)$', 'deploy'), ('^(build|devy|briefy)$', 'build')):
            if re.search(rx, k, re.I):
                return v
        return 'agents'
    mins_of = lambda spans, h0: [hv[1] for hv in hrs(spans, h0)]
    tok_of = lambda n: num((n.get('sp') or {}).get('tok'))
    oc_join = lambda ns: ' '.join(_uniq([o for n in ns for o in ps(n.get('oc')).split(' ') if o]))
    link = lambda it, txt: f"<a class=rk href='supervise-runs/{urllib.parse.quote(it['id'], safe='-_.~')}.html' data-dw='{e('Run ' + ps(it['label']))}'>{txt}</a>"

    def st_chip(st):
        k = 'ACTIVE' if re.search('run|act', st, re.I) else 'STUCK' if re.search('fail|stuck', st, re.I) else st
        return f"<span class='chip {st_cls(k)}'>{e(st)}</span>"

    def agent_node(sb, h0, gid, task='', pg=None, full=True):   # an agent: its step group, board row or transcript; its Shells under it (today only)
        task = sb.get('task') or task
        lb = sb.get('lb') or (f"{ps(sb['n'])} · {task}" if task and ps(task) != ps(sb['n']) else agent_label(sb))
        role = ps(sb.get('sub')).split(',')[0].strip()
        sh = sb if full and (sb.get('sh') or sb.get('chips')) else None   # a row that opens: no link on its toggle (its run's Steps link)
        return {'gid': gid, 'lb': link(pg, e(lb)) if pg and not sh else e(lb), 'txt': lb, 'tip': sb['tip'], 'live': sb.get('live'), 'm': mins_of(sb['spans'], h0), 'sp': sb.get('sp'), 'why': sb.get('why'),
                'wall': rnd(sum((p[1] - p[0]).total_seconds() for p in sb['spans']) / 60) if sb['spans'] else None,
                'chips': (f"<span class='chip k-{e(role)}'>{e(role)}</span>" if role else '') + (st_chip(sb['st']) if sb.get('st') else ''),
                'small': f"<small>{when(sb.get('since'))}</small>" if sb.get('since') else '', 'shells': sh}

    def grp_node(gid, lb, noun, kids, tip, oc='', open_=False, small=''):   # a summing row over its rows (counted once: map_rollup)
        r = map_rollup(kids)
        n_live = sum(1 for k in kids if k.get('live'))
        return {'gid': gid, 'lb': e(lb), 'txt': lb, 'tip': tip, 'live': bool(n_live), 'm': r['m'], 'c': r['c'], 'sp': r['sp'], 'wall': r['wall'], 'grp': True, 'kids': kids, 'noun': noun,
                'why': '\n'.join(_uniq([y for k in kids for y in ps(k.get('why')).split('\n') if y])[:4]), 'oc': oc, 'open': open_, 'small': small or f"<small>{len(kids)} {noun}{f' · {n_live} running' if n_live else ''}</small>"}

    def run_node(it, h0, full=True):   # a workflow run or a board run: kind chip, state, its agents (older days: on its steps page)
        pg = it['id'] in (pages or ())
        kd = kind_key(it['kind'])
        tl = ps(it['label'])
        lb = tl if not it['run'] or ps(it['run']).lower() in tl.lower() else f"{ps(it['run'])} · {tl}"
        stc = ''
        if it['live']:
            stc = "<span class='chip s-act'>running</span>"
        elif it.get('state') == 'limit':
            stc = "<span class='chip s-oth'>stopped (usage limit)</span>"
        elif _in(it.get('state'), ('paused', 'stale')):
            la = dt(it.get('lastAt'))
            stc = (f"<span class='chip s-oth' title='{e('last write ' + (la.strftime('%m-%d %H:%M') if la else '?'))}'>"
                   f"{'paused' if ps(it['state']).lower() == 'paused' else 'stale · no end record'}</span>")
        gid = f"rr-{it['id']}"
        task = '' if it['wf'] else tl
        ag = [agent_node(sb, h0, f"{gid}-a{i}", task, it if pg else None) for i, sb in enumerate(x for x in it['subs'] if x)] if full else []
        s = it['s']
        small = (f"<small title='{s.strftime('%Y-%m-%d %H:%M')}'>started {s.strftime('%H:%M' if s.date() == at.date() else '%m-%d %H:%M')}</small>") if it['live'] else ''
        rsp = [x for x in it.get('act') or [] if x] or [[it['s'], it['e']]]
        oc = ' '.join(_uniq([o for o in ps(it['oc']).split(' ') if o] + [f'k-{kd}']))
        n = {'gid': gid, 'lb': e(lb), 'txt': lb, 'tip': f"{lb} · {ps(it['id'])}" + (f"\n{it['mandate']}" if it.get('mandate') else ''), 'live': it['live'], 'm': mins_of(rsp, h0),
             'sp': it.get('sp'), 'wall': it.get('wall'), 's1': s, 'oc': oc, 'small': small, 'why': it.get('why'),
             'chips': f"<span class='chip k-{e(kd)}'>{e(kd)}</span>{stc}{link(it, 'steps') if pg else ''}"}
        if ag:
            n['kids'] = [grp_node(f'{gid}-ag', 'Agents', 'agents', ag, f'{lb}: its agents (a workflow step group or a board row each)')]
        return n

    def sess_node(sid, its, h0, d_id, full):   # a session: its own turns, workflows and agents; the row = all of them, each once
        sm = s_meta.get(sid) or {'name': sid[:8] if sid else 'No session', 'kind': '', 'ttl': f'session {sid}' if sid else 'runs of no known session'}
        own = [x for x in its if x.get('grp') == 'sessions']
        wf = [run_node(x, h0, full) for x in its if x.get('grp') != 'sessions' and (x['wf'] or not sid)]
        ag = [dict(agent_node(sb, h0, f"rr-{x['id']}-a{i}", '' if x.get('grp') == 'sessions' else ps(x['label']), None, full),
                   oc=f"k-{'agents' if x.get('grp') == 'sessions' else kind_key(x['kind'])}")   # a board run's agent keeps its run's kind
              for x in its if x.get('grp') == 'sessions' or (not x['wf'] and sid) for i, sb in enumerate(y for y in x['subs'] if y)]
        own_n = [{'gid': f"rr-{x['id']}-own", 'lb': x.get('olb') or 'Own turns', 'txt': x.get('olb') or 'Own turns', 'tip': f"{sm['name']}: its own turns (main model)\n{x['mandate']}", 'live': x['live'],
                  'm': mins_of([p for p in x.get('act') or [] if p], h0), 'sp': x.get('sp'), 'wall': x.get('wall'), 'shells': x if full and (x.get('sh') or x.get('chips')) else None}
                 for x in own]
        kids = list(own_n)
        if wf:
            kids.append(grp_node(f'rs-{d_id}-{sid[:8]}-wf' if sid else f'rs-{d_id}-none-wf', 'Workflows', 'runs', wf, 'workflow runs started from this session', oc_join(wf)))
        if ag:
            kids.append(grp_node(f'rs-{d_id}-{sid[:8]}-ag', 'Agents', 'agents', ag, 'Agent-tool agents this session started (no workflow)', oc_join(ag)))
        if not sid:
            return grp_node(f'rs-{d_id}-none', 'No session', 'runs', wf, sm['ttl'], oc_join(wf))
        n = grp_node(f"rr-sess-{sid[:8]}" + ('' if any(x['id'] == f'sess-{sid[:8]}' for x in own) else f'-{d_id}'), sm['name'], '', own_n + wf + ag, sm['ttl'],
                     oc_join(kids), small='<small>' + ' · '.join(f'{c} {w}' for c, w in ((len(wf), 'runs'), (len(ag) + sum(len(w['kids'][0]['kids']) for w in wf if w.get('kids')), 'agents')) if c) + '</small>')
        n.update(kids=kids, ordered=True, chips=f"<span class='chip k-session'>{e(sm['kind'] or 'session')}</span>")
        return n

    def cols(n, h0, now_at):   # a row's hour cells, context peak, tokens · cost and time (a day row: its sessions summed, each token once)
        sp = n.get('sp')
        hk = (sp or {}).get('hrs') or {}
        hv0 = [[int(m > 0), m, hk.get((h0 + _TD(hours=i)).strftime('%Y-%m-%d %H'))] for i, m in enumerate(n['m'])]
        vc = (vcol(sp, us.split_tip(sp, n['txt']), n.get('wall'), n.get('s1'), ps(n.get('why'))) if sp or not n.get('grp') else
              f"{us.context_cell(None)}<span class='gc z' title='{e(n.get('why')) or 'none of these runs has a usage record: each ran outside a workflow and no transcript of it was found (another tool, or not read yet); time: their elapsed minutes'}"
              f"'>No usage record</span><span class=gc>{rnd(n.get('wall'))} min</span>")
        return f"{cells(n['txt'], hv0, bool(hk), h0, now_at, n.get('c') if n.get('grp') else None)}{vc}"

    def render(n, h0, now_at, lv):
        if n.get('more') is not None:   # the next page at this level
            body = kids_html(n['more'], h0, now_at, lv, n['gid'], n['noun'], MAP_PAGE)
        else:
            body = kids_html(n['kids'], h0, now_at, lv + 1, n['gid'], n.get('noun') or 'rows', MAP_TOP, n.get('ordered')) if n.get('kids') else ''
            body += shells_html(n['shells'], h0, now_at, f"{n['gid']}-sh", lv + 1) if n.get('shells') else ''
        nm = f"<button type=button class=rtg aria-expanded={'true' if n.get('open') else 'false'}>{n['lb']}</button>" if body else n['lb']
        oc = f" data-oc='{e(n['oc'])}'" if n.get('oc') else ''
        row = (f"<div class='gk{' rgh' if body else ''} rr f' style='--lv:{lv}'{'' if body else oc}><span class=gn title='{e(n['tip'])}'>{nm}{n.get('chips') or ''}{n.get('small') or ''}</span>"
               f"{cols(n, h0, now_at)}</div>")
        return f"<div class='rgg{'' if n.get('open') else ' cl'}' data-g='{e(n['gid'])}'{oc}>{row}{body}</div>" if body else row

    def kids_html(nodes, h0, now_at, lv, gid, noun, first, ordered=False):   # running first, then tokens; the rest: one summed "N more" row
        nodes = list(nodes) if ordered else sorted(nodes, key=lambda n: (not n.get('live'), -tok_of(n)))
        keep = len(nodes) if ordered else max(first, sum(1 for n in nodes if n.get('live')))
        if len(nodes) <= keep + 1:
            return ''.join(render(n, h0, now_at, lv) for n in nodes)
        rest = nodes[keep:]
        r = map_rollup(rest)
        mg = f'{gid}-m{keep}'
        more = {'gid': mg, 'lb': e(f'{len(rest)} more {noun} · by tokens'), 'txt': f'{len(rest)} more {noun}', 'm': r['m'], 'c': r['c'], 'sp': r['sp'], 'wall': r['wall'], 'grp': True,
                'tip': f"summed: {', '.join(ps(x['txt']) for x in rest[:12])}{' …' if len(rest) > 12 else ''}", 'more': rest, 'noun': noun, 'oc': oc_join(rest)}
        return ''.join(render(n, h0, now_at, lv) for n in nodes[:keep]) + render(more, h0, now_at, lv)
    if not items:
        return '<p class=empty>No run in 7 days.</p>'
    h_l = h_ax
    # Today: the last 24 h; a session's own day row (its hours before the axis) stays on its day
    day_of = lambda x: (x['s'] if re.search(r'-\d{4}-\d\d-\d\d$', x['id']) and x.get('grp') == 'sessions' else at if x['live'] or x['e'] > h_ax else x['e']).strftime('%Y-%m-%d')
    day_g, kinds = [], {}
    for dn, dg in sorted(_group(items, day_of), key=lambda g: g[0], reverse=True):
        d0 = _D.strptime(dn, '%Y-%m-%d')
        td = dn == at.strftime('%Y-%m-%d')
        h_d, n_d = (h_l, 23) if td else (d0, -1)   # today: the last 24 h (now at the right); older days: their clock day
        by_s = _group(dg, lambda x: (s_meta.get(ps(x.get('sess'))) or {}).get('sid') or ps(x.get('sess')))
        roots = [sess_node(sid, xs, h_d, dn, td) for sid, xs in by_s]
        for x in dg:   # a run over several days: one run
            if x.get('grp') != 'sessions':
                kinds.setdefault(kind_key(x['kind']), set()).add(x['id'].split('@')[0])
        roots.sort(key=lambda n: (n['txt'] == 'No session', not n.get('live'), -tok_of(n)))
        r = map_rollup(roots)
        busy = [hi == n_d or r['m'][hi] > 0 for hi in range(24)]   # owner 2026-12-05: idle hours narrow
        hg = f" style='--hg:{' '.join('minmax(0,1fr)' if b else 'minmax(0,.3fr)' for b in busy)}'"
        n_run = sum(1 for x in dg if x['live'] and not x.get('grp'))   # a run: not a session's own row, not the run-less agents' "Other" (the header counts runs)
        n_ses = sum(1 for n in roots if n['txt'] != 'No session')
        d_lb = 'Today' if td else d0.strftime('%a %d %b')   # the day row: its sessions summed in the same columns, folded or open (owner 2026-12-06)
        d_n = {'txt': d_lb, 'm': r['m'], 'c': r['c'], 'sp': r['sp'], 'wall': r['wall'], 'grp': True}
        day_g.append(f"<div class='rgg rdg{'' if td else ' cl'}' data-g='rd-{dn}' data-oc='{e(oc_join(roots))}' data-fk='d{dn}'{hg}><div class='gk rgh rdh'><span class=gn>"
                     f"<button type=button class=rgb aria-expanded={'true' if td else 'false'}><span class=gn0>{d_lb}</span><span class=gcn>{n_ses} sessions"
                     f"{f' · {n_run} runs running' if n_run else ''}</span></button></span>{cols(d_n, h_d, n_d)}</div>"
                     f"{head(h_d, clock=not td)}{''.join(render(n, h_d, n_d, 0) for n in roots)}</div>")
    u_old = ''
    ua = dt(usage_at) if usage_at else None
    if ua and (at - ua).total_seconds() / 60 > 2 * num(param('supervise.heartbeatMinutes')):
        u_old = (f"<div class=u-note><span class='chip warn'>Stale usage</span>"
                 f"<span><b>Tokens &amp; steps</b> as of <b>{ua.strftime('%m-%d %H:%M')}</b> · running state from this sweep</span>"
                 f"<code class='cp u-cmd' title='Click to copy'>bossy.py budget -Usage</code></div>")
    flt = ''.join(f"<button type=button class='tgk ocb' data-oc=k-{k} aria-pressed=false title='show only {k} rows'>{k} · {len(kinds[k])} runs</button>"
                  for k in ('build', 'test', 'learny', 'kit', 'deploy', 'agents') if kinds.get(k))
    leg = us.legend(f'Cell: output / minutes · {us.split_legend()} · Context: {us.context_legend()}',
                    'a day -> its sessions (a main chat session: its own turns, the workflow runs and the agents it started; the session row adds them up, each token once) '
                    '-> a run -> its agents -> an agent\'s Shells (Kit scripts / Other programs -> commands); runs of no known session: No session · a cell = minutes active in that '
                    'clock hour (sage, lower part) under its output tokens (slate, upper part, shaded by the row\'s peak; hover: the hour\'s tokens and cost by type); a summing row adds '
                    'its rows\' minutes (agent-min: parallel agents pass 60 per hour) · tokens · cost and time: a tile per type and the total · context peak: the largest context of one model call (bossy.py usage -Context) · '
                    '"N more · by tokens": the rest summed, tap for the next 20 · kind chips filter the runs · a command: minutes running per hour, est. tokens (bytes / 4), time: '
                    'tools = CPU-busy, waiting = the rest of the sampled calls · narrow column: an idle hour · — = never recorded')
    return f"{u_old}{f'<div class=tgc>{flt}</div>' if flt else ''}<div class='gks w2 rtl' data-mk=runs-hour>{''.join(day_g)}</div>{leg}"


# ---- page assets: verbatim (byte-equal pages)
# card CSS
STATS_CSS = (
    '@media(min-width:700px){.gks.w1{grid-template-columns:minmax(0,max-content) minmax(120px,1fr) max-content}.gks.w3{grid-template-columns:minmax(0,max-content) minmax(120px,1fr) repeat(3,max-content)}'
    '.gks.w5{grid-template-columns:minmax(0,max-content) minmax(120px,1fr) repeat(5,max-content)}}:is(.gks.w1,.gks.w3,.gks.w5) .gn{white-space:normal;overflow-wrap:anywhere;max-width:260px}'
    '@media(max-width:699px){.gks.w1 .gk{grid-template-columns:minmax(0,1fr)}.gks.w3 .gk{grid-template-columns:repeat(3,minmax(0,1fr))}.gks.w5 .gk{grid-template-columns:repeat(5,minmax(0,1fr))}}'
    '.gks .gn small{color:var(--mt);font-weight:500;font-size:11px;margin-left:6px}.rsh .gk.orphan>.gn{color:color-mix(in srgb,var(--watch) 55%,var(--fg))}'
    '.rsh .gk.orphan>.gs{outline:1px dashed color-mix(in srgb,var(--watch) 60%,var(--ln));outline-offset:1px}.hm.ws:not(.sp) i{background:color-mix(in srgb,var(--sage2) var(--a),var(--sf2))}'
    '.hm.sbr i.sdc{background:var(--sb) left bottom/100% 3px no-repeat,color-mix(in srgb,var(--sage2) var(--a),var(--sf2))}.hm.dy,.hrs.dy{grid-template-columns:repeat(var(--n),minmax(0,1fr))}'
    '.dyh .hm.dy{height:20px}.dyh .hm.dy i{line-height:20px;font-size:10.5px}.hm.dy i[data-ft]{cursor:pointer}.hrs.dy b{text-align:center;white-space:normal}.dyh .gk.gl0>*{border-top:1px solid var(--ln);padding-top:2px}'
    '.dyh .gk.gl0>.hm.dy{height:23px}.cpg{margin-top:6px}:is(.cpg,.fhm) .gk.gl0>*{border-top:1px solid var(--ln);padding-top:2px}.gks .gc small{color:var(--mt);font-weight:500}'
    '.cpg .gk.hot>.gn,.cpg .gk.hot>.gc:nth-last-child(15){color:color-mix(in srgb,var(--act) 60%,var(--fg));font-weight:650}.cpg .gk.warn>.gn{color:color-mix(in srgb,var(--watch) 55%,var(--fg))}'
    '.hm i.hi,.hm i>.hi{color:var(--hmt,var(--fg))}.hm.sp{height:26px}.hm.sp i{display:grid;grid-template-rows:1fr 1fr;font-size:9.5px;line-height:13px;'
    'background:linear-gradient(color-mix(in srgb,var(--slate) var(--a),var(--sf2)) 0 50%,color-mix(in srgb,var(--sage2) var(--b),var(--sf2)) 50% 100%)}.hm.sp i>span{overflow:hidden}.hm.fh{height:17px}'
    '.hm.fh i{line-height:17px}.hm.fh.l-act i{background:color-mix(in srgb,var(--act) var(--a),var(--sf2))}.hm.fh.l-watch i{background:color-mix(in srgb,var(--watch) var(--a),var(--sf2))}'
    '.hm.fh.l-fixed i{background:color-mix(in srgb,var(--sage2) var(--a),var(--sf2))}.hm.fh.l-mr i{background:color-mix(in srgb,var(--sage) var(--a),var(--sf2))}.dyh .hm.dy.pd{height:auto;min-height:20px}'
    '.dyh .hm.pd i{display:flex;align-items:center;justify-content:center;line-height:12px;padding:2px 1px;white-space:normal;overflow-wrap:break-word;font-size:10px}'
    ':is(.hm.pd i[data-d=up],.lgk.pu){background:color-mix(in srgb,var(--slate) 45%,var(--sf2))}:is(.hm.pd i[data-d=dn],.lgk.pw){background:color-mix(in srgb,var(--plum) 45%,var(--sf2))}'
    '.hm.pd i:is([data-d=rs],[data-d=ch]){background:var(--sf2);outline:1px dashed var(--mt);outline-offset:-1px}.hm.pd i[data-d=rs]{color:var(--mt)}.pdk .gc{white-space:nowrap}'
    '.fhm .gk.gl0>.hm.fh{height:20px}.fhm .gk.fk>.gn{padding-left:12px;font-weight:500;color:var(--mt)}.fhm .gk.l-act:not(.fk)>.gn{color:color-mix(in srgb,var(--act) 60%,var(--fg))}'
    '.fhm .gk.l-watch:not(.fk)>.gn{color:color-mix(in srgb,var(--watch) 55%,var(--fg))}.fhm .gk.l-fixed:not(.fk)>.gn{color:var(--sage2)}.gkx{grid-column:1/-1;justify-self:start;background:none;border:0;'
    'padding:2px 0;color:var(--mt);font:inherit;cursor:pointer}.gkx::before{content:"\\25B8  "}.gkx[aria-expanded=true]::before{content:"\\25BE  "}.gkx small{font-size:inherit}.gki{display:none}'
    '.gks.gio>.gki{display:contents}.lgk{display:inline-block;width:8px;height:8px;border-radius:2px;margin:0 3px 0 6px;vertical-align:-1px}.lgk:first-child{margin-left:0}.lgk.c{background:var(--slate)}'
    '.lgk.r{background:var(--sage2)}.rsh .gn small.bt{display:block;margin-left:0}.rgg.gio>.gki{display:contents}.rgg.cl>:is(.gkx,.gki){display:none}'
    '.rgx[data-m=b] .gkx:not(.mb),.rgx:not([data-m=b]) .gkx.mb{display:none}.och{display:inline-flex;flex-wrap:wrap;gap:3px;margin-left:6px;vertical-align:1px}.och .chip{font-size:10.5px;padding:0 6px;'
    'font-weight:500}'
    ".rgx:not([data-m=b]) .gcn-b,.rgx[data-m=b] .gcn-c,.rgx:not([data-m=b]) [data-mv=b],.rgx:not([data-m=b]) .gk.mb,.rgx:not([data-m=b]) .rgg.ob,.rgx[data-m=b] [data-mv=c],.rgx[data-m=b] [data-mv=w],.rgx[data-m=b] [data-mv=q],.rgx[data-m=b] .rgg:not(.hb),.rgx[data-m=b] .rgg .gk:not(.rgh):not(.mb){display:none}"
    '.rgx[data-m=b] .rgg.hb.cl>.gk.mb{display:contents}button.tl{display:block;border:0;font:inherit;color:inherit;text-align:left;cursor:pointer}.tl.ocb b{margin-left:0}'
    'button.tl[aria-pressed=true]{box-shadow:inset 0 0 0 1.5px var(--sage2)}.tl span i{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:4px}.tls{display:flex;flex-wrap:wrap;gap:6px;'
    'margin:2px 0 6px}.tl{background:var(--sf2);border-radius:6px;padding:4px 10px;min-width:76px}.tl b{display:block;font-size:16px;font-weight:650;font-variant-numeric:tabular-nums}'
    '.tl b small{font-size:11px;color:var(--mt);font-weight:500;margin-left:2px}.tl span{font-size:11px;color:var(--mt)}.tl.act b{color:color-mix(in srgb,var(--act) 60%,var(--fg))}'
    '.tl.watch b{color:color-mix(in srgb,var(--watch) 55%,var(--fg))}.skb{margin:2px 0 6px}.skw{display:flex;height:14px;border-radius:4px;overflow:hidden;background:var(--sf2)}.skw i{display:block}'
    '.sk-u{background:var(--slate)}.sk-p{background:color-mix(in srgb,var(--watch) 55%,var(--sf2))}.sk-f{background:var(--sage2)}.sk-r{background:color-mix(in srgb,var(--mt) 35%,var(--sf2))}'
    '.skl{display:flex;flex-wrap:wrap;gap:2px 14px;font-size:11px;color:var(--mt);margin-top:3px}.skl i{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:4px}.skl b{color:var(--fg);'
    'font-weight:600}.mtw{margin:4px 0 6px}.mtb{font-size:12px;border-collapse:collapse}.mtb th{color:var(--mt);font-weight:500;padding:2px 10px;text-align:right}.mtb td{padding:2px 10px;'
    'border-top:1px solid var(--ln);text-align:right;font-variant-numeric:tabular-nums}.mtb th:first-child,.mtb td:first-child{text-align:left;overflow-wrap:anywhere}'
    '.rgx[data-m=c] [data-mv=w],.rgx[data-m=c] [data-mv=q],.rgx[data-m=w] [data-mv=c],.rgx[data-m=w] [data-mv=q],.rgx[data-m=q] [data-mv=c],.rgx[data-m=q] [data-mv=w]{display:none}.rgg{display:contents}'
    ".rgg.cl>.gk:not(.rgh){display:none}.rgh>*{border-top:1px solid var(--ln);padding-top:4px}.rgh>.hm{box-sizing:content-box}.dyh .hm.dy.sp{height:26px}.dyh .hm.dy.sp i{line-height:13px;font-size:9.5px}"
    ".rgg:not(.cl)>.rgh.dup>:not(.gn){visibility:hidden}.gc2{display:flex;flex-direction:column;align-items:flex-end;line-height:13px}.gc2 small{font-size:10.5px;color:var(--mt)}.rgh>.rgb,.rgh.rgh-f>.gn{grid-column:1/-1}.rgh>.gn{display:flex;align-items:center}.rgb{all:unset;box-sizing:border-box;cursor:pointer;display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 10px;"
    "width:100%}.rgb::before{content:\"\\25B8\";color:var(--mt)}.rgg:not(.cl) .rgb::before{content:\"\\25BE\"}.rgb .gn0{font-weight:650}.rgb .gcn{color:var(--mt)}"
    '.rgb:focus-visible{outline:2px solid var(--sage);outline-offset:2px}.rgt{display:flex;flex-wrap:wrap;gap:4px;margin:2px 0 4px}.rgt button{all:unset;cursor:pointer;padding:1px 9px;'
    'border:1px solid var(--ln);border-radius:10px;font-size:11.5px;color:var(--mt)}.rgt button[aria-pressed=true]{background:var(--sf2);color:var(--fg);border-color:var(--sage2)}'
    '.rgt button:focus-visible{outline:2px solid var(--sage)}.rsh .gc.hot{color:color-mix(in srgb,var(--act) 60%,var(--fg));font-weight:650}'
    '.rsh .gc.warn{color:color-mix(in srgb,var(--watch) 55%,var(--fg));font-weight:650}.lcp>.ya{z-index:1}.tgc{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:0 0 6px}'
    '.tgc input{flex:0 1 220px;min-width:140px;font:inherit;font-size:12px;padding:3px 8px;border:1px solid var(--ln);border-radius:6px;background:var(--sf2);color:var(--fg)}.tgk{all:unset;cursor:pointer;'
    'padding:2px 10px;border:1px solid var(--ln);border-radius:10px;font-size:11.5px;color:var(--mt)}.tgk:hover{color:var(--fg)}.tgk:focus-visible{outline:2px solid var(--sage)}'
    '.tgk[aria-pressed=true]{border-color:var(--sage2);background:color-mix(in srgb,var(--sage2) 22%,var(--sf2))}.tgs{display:grid;grid-template-columns:repeat(auto-fill,minmax(136px,1fr));'
    'grid-auto-flow:row dense;gap:4px}.tgb{all:unset;box-sizing:border-box;display:flex;flex-direction:column;gap:2px;min-width:0;padding:4px 8px 6px;border:1px solid var(--ln);border-radius:6px;'
    'background:var(--sf2);cursor:pointer}.tgb:hover{border-color:var(--mt)}.tgb:focus-visible{outline:2px solid var(--sage);outline-offset:1px}.tgb[aria-expanded=true]{border-color:var(--sage2);'
    'background:color-mix(in srgb,var(--sage2) 18%,var(--sf2))}.tgh{display:flex;align-items:baseline;gap:6px;min-width:0}.tgh::before{content:"\\25B8";color:var(--mt);font-size:10px}'
    '.tgb[aria-expanded=true] .tgh::before{content:"\\25BE";color:var(--fg)}.tgn{flex:1 1 auto;min-width:0;overflow-wrap:break-word;font-weight:600;font-size:12px}.tgh small{color:var(--mt);font-size:11px;'
    'font-variant-numeric:tabular-nums}.tgm{min-height:16px;line-height:16px}.bdg{display:inline-block;padding:0 6px;border-radius:8px;font-size:10.5px;line-height:15px;font-weight:600;'
    'background:color-mix(in srgb,var(--sage2) 32%,var(--sf2));color:var(--fg)}.tgx{display:flex;gap:1px;height:5px;border-radius:2px;overflow:hidden}.tgx i{display:block;flex:0 1 0;min-width:2px}'
    '.tgx .pl,.lgk.pl{background:var(--sage2)}.tgx .ps,.lgk.ps{background:var(--plum)}.tgx .pc,.lgk.pc{background:var(--slate)}.tgx .pd,.lgk.pd{background:color-mix(in srgb,var(--mt) 40%,transparent)}'
    '.tgp{display:none;grid-column:1/-1;border:1px solid var(--sage2);border-radius:6px;background:var(--sf);padding:4px 8px 6px}.tgp.on,.tgs.all .tgp,.flq .tgs .tgp{display:block}'
    '.tgs.all .tgb,.flq .tgs .tgb{display:none}.tgs .tgp[hidden],.tgs .tgp.sx,.tgs.ch .tgb:not(.c7g),.tgs.ch .tgp:not(.c7g),.tgs.ch tbody tr:not(.c7),.tkt tr.sx{display:none}.tph{display:flex;'
    'align-items:center;gap:8px;margin-bottom:2px}.tph b{font-size:12.5px}.tph small{color:var(--mt)}.tpx{all:unset;margin-left:auto;cursor:pointer;padding:0 8px;border-radius:4px;font-size:15px;'
    'line-height:20px;color:var(--mt)}.tpx:hover{color:var(--fg);background:var(--sf2)}.tpx:focus-visible{outline:2px solid var(--sage)}.tgs.all .tpx,.flq .tpx{display:none}.tkt{width:100%;'
    'table-layout:fixed;font-size:11.5px}.tkt th{padding:0}.tks{all:unset;cursor:pointer;display:block;padding:2px 6px;font-weight:600}.tks:focus-visible{outline:2px solid var(--sage)}'
    '.tkt th[aria-sort=ascending] .tks::after{content:" \\25B4"}.tkt th[aria-sort=descending] .tks::after{content:" \\25BE"}.tkt td{padding:2px 6px;overflow-wrap:anywhere}'
    '.tkt td.tv{font-variant-numeric:tabular-nums;font-weight:600}.tkt td.tds{color:var(--mt);font-size:11px}.tkt tr.thd>td{border-top:1px solid var(--ln)}.tkt tr.thd td.tv{color:var(--mt);font-weight:400}'
    '.tkt tr.c7>td:first-child{box-shadow:inset 2px 0 0 var(--sage2)}.cmk{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--sage2);margin-right:5px;vertical-align:1px}'
    '.tkt td .lgk{margin:0 5px 0 0}.tkt td.tve{cursor:pointer;border-radius:4px}.tkt td.tve:hover,.tkt td.tve:focus-visible{background:var(--sf2);outline:1px dashed var(--sage);outline-offset:-1px}'
    '.tkt tr.ed>td{background:var(--sf2)}.tkt tr.sedr>td{background:var(--sf2);padding:6px 8px 8px;border-bottom:1px solid var(--ln)}.sed{display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px}'
    '.sc{display:inline-flex;flex-wrap:wrap;align-items:center;gap:4px;min-width:0;max-width:100%}.sbt{display:inline-flex;flex-wrap:wrap;align-items:center;gap:4px}.su{font-size:11px;color:var(--mt);'
    'overflow-wrap:anywhere}.sf{font:inherit;font-size:12px;padding:2px 6px;border:1px solid var(--ln);border-radius:6px;background:var(--sf);color:var(--fg);max-width:100%}.sn{width:8em}'
    '.sw{width:min(440px,100%)}textarea.sw{font-family:ui-monospace,Consolas,monospace;font-size:11.5px}.sadd{width:9em}.tgk.spr{background:var(--sage);border-color:var(--sage);color:var(--bg);'
    'font-weight:600}.serr{color:var(--act);font-size:12px;font-weight:600}.serr:empty{display:none}.stg{all:unset;cursor:pointer;display:inline-flex;align-items:center;gap:6px;font-size:12px}'
    '.str{width:30px;height:16px;border-radius:8px;background:var(--ln);position:relative}.str::after{content:"";position:absolute;top:2px;left:2px;width:12px;height:12px;border-radius:50%;'
    'background:var(--sf);box-shadow:0 1px 2px #0004}.stg[aria-checked=true] .str{background:var(--sage2)}.stg[aria-checked=true] .str::after{left:16px}.stg:focus-visible{outline:2px solid var(--sage)}'
    '.sseg{display:inline-flex;flex-wrap:wrap;border:1px solid var(--ln);border-radius:6px;overflow:hidden}.sseg button{all:unset;cursor:pointer;padding:2px 9px;font-size:12px;'
    'border-right:1px solid var(--ln)}.sseg button:last-child{border-right:0}.sseg button[aria-checked=true]{background:var(--sage);color:var(--bg);font-weight:600}'
    '.sseg button:focus-visible{outline:2px solid var(--slate);outline-offset:-2px}.schs{display:inline-flex;flex-wrap:wrap;gap:4px;align-items:center}.sch{display:inline-flex;align-items:center;gap:2px;'
    'padding:0 3px 0 8px;border:1px solid var(--ln);border-radius:10px;font-size:11.5px;overflow-wrap:anywhere}.scx{all:unset;cursor:pointer;color:var(--mt);padding:0 3px}.sst{display:inline-block;'
    'margin-left:6px;font-size:10.5px;font-weight:400;padding:0 5px;border-radius:6px;border:1px solid var(--ln);overflow-wrap:anywhere}.sst.sr{border-color:var(--act)}.sst.sa{border-color:var(--sage2)}'
    '.slk{display:inline-block;width:7px;height:7px;margin-right:5px;border:1.5px solid var(--plum);border-radius:2px;vertical-align:0}.tgc>#tgq,.tgc>.tgk{box-sizing:border-box;height:30px;min-height:30px;'
    'padding-top:0;padding-bottom:0;display:inline-flex;align-items:center}.tgc>.tgk{padding:0 11px}.tgst{margin-left:auto;display:flex;flex-wrap:wrap;gap:5px}.tgst .pill{font-size:11px;padding:3px 9px;'
    'border-radius:9px;background:var(--sf2);border:1px solid var(--ln);color:var(--mt);font-variant-numeric:tabular-nums}.sfc{display:grid;grid-template-columns:7.5em 1fr;gap:5px 10px;align-items:start;'
    'margin:2px 0 8px;padding:8px 10px;border:1px solid var(--ln);border-radius:10px;background:var(--sf2)}.sfr{display:contents}.sfl{font-size:10.5px;font-weight:600;color:var(--ga,var(--mt));'
    'text-transform:uppercase;letter-spacing:.06em;padding-top:5px;border-left:3px solid var(--ga,var(--ln));padding-left:7px}.sfv{display:flex;flex-wrap:wrap;gap:4px}.sfr[data-g=ly]{--ga:var(--slate)}'
    '.sfr[data-g=a]{--ga:var(--plum)}.sfr[data-g=kd]{--ga:var(--k3)}.sfr[data-g=c]{--ga:var(--watch)}.sfr[data-g=s]{--ga:var(--sage2)}.sfr:last-child .sfl{border:0}.sfv .tgk{display:inline-flex;'
    'align-items:center;gap:5px;transition:background .12s,border-color .12s,color .12s;overflow-wrap:anywhere}.sfv .tgk:hover{border-color:var(--ga,var(--sage));'
    'background:color-mix(in srgb,var(--ga,var(--sage)) 12%,transparent)}.sfv small{font-size:10px;padding:0 5px;border-radius:7px;background:color-mix(in srgb,var(--mt) 18%,transparent);color:var(--mt);'
    'font-variant-numeric:tabular-nums}.tgk[data-sf][aria-pressed=true]{background:var(--ga,var(--sage2));border-color:var(--ga,var(--sage));color:var(--bg);font-weight:600}'
    '.tgk[data-sf][aria-pressed=true]::before{content:"\\2713"}.tgk[data-sf][aria-pressed=true] small{background:color-mix(in srgb,var(--bg) 30%,transparent);color:var(--bg)}.tgk[hidden]{display:none}'
    '.tgk.sfx{border-style:dashed;color:var(--act)}.tgk.sfx:hover{border-color:var(--act)}@media(max-width:560px){.sfc{grid-template-columns:1fr}.sfl{padding-top:2px}.tgst{margin-left:0}}'
    '.tsv{margin-left:auto;border:1px solid var(--ln);cursor:pointer;font:inherit;font-size:11px;font-weight:600}summary:has(>.tsv)::after{margin-left:0}@media(pointer:fine){summary>.tsv{min-height:24px;'
    'padding:1px 10px}}.tat>summary{cursor:pointer;color:var(--mt);font-size:12px;margin-top:8px}.tat .mtb{min-width:720px}'
    '@media(max-width:699px){details.sub details.sub>.bd,details.sub .st>.bd{padding-left:4px;padding-right:4px}.hrs.dy b{white-space:normal;overflow-wrap:anywhere;font-size:9.5px}.mtb{font-size:11px;'
    'width:100%}.mtb th{font-size:9.5px;text-transform:none;letter-spacing:0;overflow-wrap:anywhere}.mtb :is(th,td){padding:2px 3px}}dialog.drw{position:fixed;inset:0 0 0 auto;margin:0;height:100dvh;'
    'max-height:none;width:min(1100px,94vw);max-width:none;padding:0;border:0;border-left:1px solid var(--ln);background:var(--bg);color:var(--fg)}dialog.drw[open]{display:flex;flex-direction:column}'
    'dialog.drw::backdrop{background:rgba(0,0,0,.35)}.dwh{display:flex;align-items:center;gap:8px;padding:6px 12px;border-bottom:1px solid var(--ln)}.dwh b{flex:1;font-size:13px;overflow-wrap:anywhere}'
    '.drw iframe{flex:1;border:0;width:100%;background:var(--bg)}.nod{font-size:10.5px;color:var(--mt);padding:10px 0;text-align:center}.cpt{margin-top:6px}.cpo{display:grid;'
    'grid-template-columns:minmax(0,1fr) max-content max-content;gap:2px 12px;font-size:12px;padding:2px 0;border-top:1px solid var(--ln)}.cpo .cn0{overflow-wrap:anywhere}.cpo small{color:var(--mt)}'
    '.cpo.hot .gc{color:color-mix(in srgb,var(--act) 60%,var(--fg));font-weight:650}.flt{width:100%;table-layout:fixed}.flt col.c-lv{width:84px}.flt col.c-k{width:12%}.flt col.c-w{width:13%}'
    '.flt col.c-n{width:30%}.flt col.c-a{width:112px}.flt td{vertical-align:top;overflow-wrap:anywhere}.flt tr.ACT>td:first-child{box-shadow:inset 3px 0 var(--act)}'
    '.flt tr.WATCH>td:first-child{box-shadow:inset 3px 0 var(--watch)}.fxn{margin-left:4px;font-size:11px;color:var(--mt)}.chip.fxd{color:color-mix(in srgb,var(--sage2) 70%,var(--fg))}.fxb{all:unset;'
    'cursor:pointer;color:var(--mt);font-size:12px}.fxb::before{content:"\\25B8  "}.fxb[aria-expanded=true]::before{content:"\\25BE  "}.fxr>td{color:var(--mt);font-size:12px}#fl-hist{margin-top:8px}'
    '@media(max-width:699px){.flt thead,.flt colgroup{display:none}.tw>table.flt tr{display:flex!important;flex-wrap:wrap;gap:2px 8px;padding:6px 0;border-top:1px solid var(--ln)}.tw>table.flt td{border:0;'
    'padding:0;flex:0 1 auto}.tw>table.flt td:nth-child(n+4),.tw>table.flt td[colspan]{flex-basis:100%}.tw>table.flt td::before{display:none}.mhw .gks.w0{grid-template-columns:minmax(0,1fr)}'
    '.gks.w0 .gk{grid-template-columns:minmax(0,1fr)}}.rtl .gn{max-width:380px}.rtl .rr>.gn{display:flex;flex-wrap:wrap;gap:2px 6px;align-items:baseline;white-space:normal;overflow-wrap:anywhere;min-width:0}.rtg{all:unset;'
    'cursor:pointer;font-weight:600;overflow-wrap:anywhere;flex:0 1 auto;min-width:0}.rtl .rr>.gn>:not(:is(.rtg,.rk)){flex:none}.rtl .rr>.gn>.rk{min-width:0}.rtg::before{content:"\\25B8 ";color:var(--mt)}'
    '.rgg:not(.cl)>.rr .rtg::before{content:"\\25BE "}.rtl .gk.ag>.gn{padding-left:16px;white-space:normal;overflow-wrap:anywhere}.rtl .gk.ag .chip{margin-left:6px}:is(.rdg,.rkg).cl>.rgg{display:none}'
    '.rkh .gn small{font-weight:500}.rtl .rkg>.rgg>.rr>.gn{padding-left:16px}.rtl .rkg .gk.ag>.gn{padding-left:32px}.hm.rn i{--a:0%;background:color-mix(in srgb,var(--sage2) var(--a),var(--sf2))}'
    '.rtl .rgg.cl>.rgg{display:none}.rtl .rdg[style] :is(.hm,.hrs){grid-template-columns:var(--hg)}.rtl .gk.sh1>.gn{padding-left:16px}.rtl .gk.sh2>.gn{padding-left:28px}'
    '.rtl .gk.sh3>.gn{padding-left:40px;font-weight:500}.rtl .rkg .gk.sh1>.gn{padding-left:32px}.rtl .rkg .gk.sh2>.gn{padding-left:44px}.rtl .rkg .gk.sh3>.gn{padding-left:56px}'
    '.rtl .gk.sh2 .rtg{font-weight:500}.rtl .rk{font-size:11px}.gks.w0{grid-template-columns:minmax(0,max-content) minmax(160px,1fr)}.mhw .gks.w0{min-width:calc(var(--n) * 50px + 172px + var(--xw,0px))}'
    '.mhw .hm.dy,.mhw .hrs.dy{grid-template-columns:var(--gt,repeat(var(--n),minmax(48px,1fr)))}:is(.hm.mh,.hm.dy) i[data-t=warn]{background:color-mix(in srgb,var(--watch) 60%,var(--sf2))}'
    ':is(.hm.mh,.hm.dy) i[data-t=act]{background:color-mix(in srgb,var(--act) 60%,var(--sf2))}.gn small .rdw{color:color-mix(in srgb,var(--watch) 70%,var(--fg));font-weight:650}'
    '.gn small .rdv{color:color-mix(in srgb,var(--act) 70%,var(--fg));font-weight:650}.dyh .dgh>.rgb{margin-top:4px}.mgh b{border-bottom:2px solid var(--sage2);text-align:center;font-weight:650;'
    'color:var(--fg);padding-bottom:1px}.mhw [data-g0]{margin-left:6px}.tl.few{opacity:.6}.tls{align-items:stretch}.tl{min-height:46px;width:136px;display:flex;flex-direction:column;'
    'justify-content:space-between}@media(min-width:1100px){.tls{flex-wrap:nowrap}.tls>.tl{flex:1 1 0;width:auto;min-width:0}}.tl.z b{color:color-mix(in srgb,var(--mt) 70%,var(--bg))}'
    '.tl b{line-height:20px;white-space:nowrap}.tl span{display:block;line-height:14px;overflow-wrap:break-word}.fsm{margin-left:8px;font-size:12px;font-weight:400;color:var(--mt);overflow-wrap:anywhere}'
    '.cxc{display:flex;flex-direction:column;align-items:stretch;gap:2px;width:76px;text-align:right}[data-mk=spend-role] .gs0.dy b{white-space:normal;overflow-wrap:anywhere;line-height:12px}'
    '.cxc b{text-align:right;font-size:11px;font-weight:600;line-height:13px;color:var(--fg)}.cxb{display:flex;height:6px;gap:1px;border-radius:2px;overflow:hidden;background:var(--sf2)}'
    '.cxb i{display:block;flex:0 1 0;min-width:2px}:root{--x-ki:var(--plum);--x-ti:var(--sage2);--x-cd:var(--slate);--x-kd:var(--k3);--x-bt:var(--watch);--x-ot:var(--k4);--x-wd:var(--k2);'
    '--x-mo:var(--sage)}.x-ki{background:var(--x-ki)}.x-ti{background:var(--x-ti)}.x-cd{background:var(--x-cd)}.x-kd{background:var(--x-kd)}.x-bt{background:var(--x-bt)}.x-ot{background:var(--x-ot)}'
    '.x-wd{background:var(--x-wd)}.x-mo{background:var(--x-mo)}.k-out,.k-wk,.k-to,.k-tw{--kc:var(--slate)}.k-to,.k-in{--kx:.85}.k-in,.k-mo{--kc:var(--k2)}.k-cw{--kc:var(--k3);--kx:.75}'
    ':is(.k-cr,.k-ca,.k-wa){--kc:var(--k4);--kx:.55}.k-tot{--kc:var(--sage)}.lgk[class*=k-]{background:var(--kc)}.kleg{white-space:normal}.hki{cursor:help;color:var(--mt);font-size:13px;line-height:1;'
    'margin-left:2px}.hki:focus-visible{outline:2px solid var(--sage);border-radius:50%}@media(min-width:700px){.gks.w2{grid-template-columns:minmax(0,max-content) minmax(144px,1fr) repeat(2,max-content)}'
    '.gks.w2 .gk{column-gap:12px}}@media(min-width:1100px){.gks.w2{grid-template-columns:minmax(0,max-content) minmax(144px,1fr) repeat(3,max-content)}}@media(max-width:1099px){.gks.w2 .cxc{display:none}}'
    '@media(max-width:699px){.gks.w2 .gk{grid-template-columns:repeat(2,minmax(0,1fr))}}.ks,.kst{container-type:inline-size}.ks{display:block;width:290px;max-width:100%}.ks.kd-time{width:200px}'
    'td>.ks{margin-left:auto}.kr4{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);gap:2px}.kq{--a:50%;display:flex;flex-direction:column;align-items:flex-end;justify-content:center;'
    'min-width:0;padding:1px 4px 1px 5px;border-radius:3px;background:color-mix(in srgb,var(--kc) calc(var(--a) * var(--kx,1) * var(--kcap)),var(--sf2));box-shadow:inset 2px 0 var(--kc);color:var(--fg);'
    'font-size:10.5px;font-weight:500;line-height:13px;white-space:nowrap}.kq small{font-size:9px;font-weight:400;line-height:11px}.kq.kt{--kx:1;font-weight:650}.ks .kq.kt{--a:75%}'
    '.kr4>.kq.k2,.kb{display:none}.kb{height:4px;margin-top:2px;gap:1px;border-radius:2px;overflow:hidden}.kb i{display:block;flex:0 1 0;min-width:2px;background:var(--kc)}'
    '@container (max-width:259.98px){:not(.kd-time)>.kr4>.kq.k4{display:none}:not(.kd-time)>.kr4>.kq.k2{display:flex}}@container (max-width:189.98px){.kd-time>.kr4>.kq.k4{display:none}'
    '.kd-time>.kr4>.kq.k2{display:flex}}@container (max-width:189.98px){:not(.kd-time)>.kr4>.kq:not(.kt){display:none}:not(.kd-time)>.kb{display:flex}}'
    '@container (max-width:129.98px){.kd-time>.kr4>.kq:not(.kt){display:none}.kd-time>.kb{display:flex}}.ks.k0,.kst.k0{container-type:normal}.ks.k0{display:inline-flex;width:auto;flex-direction:column;'
    'align-items:flex-end;text-align:right}:is(.ks,.kst).k0 b{display:block;font-weight:500;font-size:11px;line-height:13px;white-space:nowrap}.knr{display:block;font-size:9.5px;color:var(--mt);'
    'white-space:nowrap}:is(.gks .gk,.gks .gk.gl0)>.hm.kr{height:auto;align-items:stretch}@media(max-width:1599px){.hm.rs i>.t{font-size:0}}.hm.kr i.kst{display:block;background:var(--sf2);padding:1px 0;'
    'line-height:normal;overflow:hidden;text-align:right}.hm.kr i.kst.k0{display:grid;align-content:center;text-align:center}.kst .knr{white-space:normal;line-height:11px}.hm.rs i{--a:0%;--b:0%}'
    '.ru>.rh .ks{margin-left:6px}.kh{display:block;margin-top:2px}.hrs.dy .kh .kq,.kh .kq.kt{--a:0%;color:var(--mt);font-size:9px;font-weight:500;align-items:center;white-space:nowrap;overflow:hidden}'
    '.rtl .gk.gk[style*="--lv"]>.gn{padding-left:calc(var(--lv) * 12px)}'
    '.sup-bar,.u-note{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;padding:7px 11px;margin:0 0 8px;border-radius:8px;border:1px solid var(--ln);font-size:12px;line-height:1.4;color:var(--mt)}'
    '.sup-bar{background:var(--sf2);border-left:3px solid var(--slate)}.sup-bar.coord{border-left-color:var(--sage2)}.sup-id{display:inline-flex;align-items:center;gap:7px}'
    '.sup-id b{color:var(--fg);font-weight:650}.sup-dot{width:7px;height:7px;border-radius:50%;flex:none;background:var(--slate);'
    'box-shadow:0 0 0 3px color-mix(in srgb,var(--slate) 22%,transparent)}.sup-bar.coord .sup-dot{background:var(--sage2);'
    'box-shadow:0 0 0 3px color-mix(in srgb,var(--sage2) 22%,transparent)}.sup-kv{display:inline-flex;flex-wrap:wrap;align-items:center;gap:4px 12px;margin-left:auto}'
    '.sup-kv>span{display:inline-flex;align-items:baseline;gap:5px;white-space:nowrap}.sup-k{font-size:10.5px;text-transform:uppercase;letter-spacing:.05em;color:var(--mt);opacity:.85}'
    '.sup-v,.sup-kv b{color:var(--fg);font-weight:550}.u-note{background:color-mix(in srgb,var(--watch) 7%,var(--sf2));'
    'border-color:color-mix(in srgb,var(--watch) 32%,var(--ln));border-left:3px solid var(--watch)}.u-note b{color:var(--fg);font-weight:600}'
    '.u-note .u-cmd{margin-left:auto;padding:2px 8px;border-radius:6px;background:var(--sf);border:1px solid var(--ln);font-size:11px;transition:border-color .15s,color .15s}'
    '.u-note .u-cmd:hover{border-color:var(--sage)}@media(max-width:759px){.sup-kv,.u-note .u-cmd{margin-left:0}}'
    + ''.join(f'[data-ocf=k-{k}] #sec-runs [data-oc]:not(.ocb):not([data-oc~=k-{k}]){{display:none}}' for k in ('build', 'test', 'learny', 'kit', 'deploy', 'agents'))
)

# card JS: idle-row folds, the in-page drawer
STATS_JS = (
    '(function(){var d=document;'
    "function gxk(b){var s=b.parentNode.closest('.rgg[data-g],details[id]'),bs=[].filter.call((s||d).querySelectorAll('.gkx'),function(z){return z.parentNode.closest('.rgg[data-g],details[id]')==s});"
    "return'kc-gx-'+(s?s.dataset.g||s.id:'')+'-'+(b.dataset.k||bs.indexOf(b))}function gxs(b,o){b.parentNode.classList.toggle('gio',o);b.setAttribute('aria-expanded',o)}"
    "d.querySelectorAll('.gkx').forEach(function(b){try{var v=localStorage.getItem(gxk(b));if(v!==null)gxs(b,v=='1')}catch(e){}});d.addEventListener('click',function(x){var b=x.target.closest('.gkx');"
    "if(!b)return;var o=!b.parentNode.classList.contains('gio');gxs(b,o);try{localStorage.setItem(gxk(b),o?'1':'0')}catch(e){}});function jx(){try{return JSON.parse(localStorage.getItem('kc-dx'))||{}}"
    'catch(e){return{}}}function dxs(){var n={};'
    "return[].map.call(d.querySelectorAll('details:not(.sec)'),function(s){var p=s.parentElement&&s.parentElement.closest('[id],[data-g]'),m=s.querySelector(':scope>summary'),k=(p?p.id||p.dataset.g:'')+'|'+(m?m.textContent.trim().slice(0,80):'');"
    "n[k]=(n[k]||0)+1;return[s,k+'|'+n[k]]})}var dx=jx();dxs().forEach(function(z){var s=z[0],k=z[1],m=s.querySelector(':scope>summary');if(k in dx)s.open=dx[k];"
    "if(m)m.addEventListener('click',function(){setTimeout(function(){delete s.dataset.fo;var o=jx(),ks={};dxs().forEach(function(y){ks[y[1]]=1});for(var q in o)if(!ks[q])delete o[q];o[k]=s.open;"
    "try{localStorage.setItem('kc-dx',JSON.stringify(o))}catch(e){}})})});d.addEventListener('click',function(x){var b=x.target.closest('.spx');if(!b)return;"
    "b.setAttribute('aria-expanded',b.closest('tbody').classList.toggle('op'))});var dw=d.createElement('dialog');dw.className='drw';dw.setAttribute('aria-label','Linked page');"
    'dw.innerHTML=\'<div class=dwh><b></b><button type=button class=ib aria-label="Close (Esc)" title="Close (Esc)">&#10005;</button></div><iframe title="Linked page"></iframe>\';d.body.appendChild(dw);'
    "var fr=dw.querySelector('iframe');d.addEventListener('click',function(x){var a=x.target.closest('a[data-dw]');if(!a)return;x.preventDefault();"
    "dw.querySelector('b').textContent=a.dataset.dw||a.textContent;fr.src=a.getAttribute('href');dw.showModal()});dw.querySelector('button').onclick=function(){dw.close()};"
    "dw.addEventListener('click',function(x){if(x.target==dw)dw.close()});dw.addEventListener('close',function(){fr.src='about:blank'});function rp(r,m){r.dataset.m=m;"
    "r.querySelectorAll('.rgt button').forEach(function(z){z.setAttribute('aria-pressed',z.dataset.m==m)})}function rf(g,c){g.classList.toggle('cl',c);var b=g.querySelector('.rgb');"
    "if(b)b.setAttribute('aria-expanded',!c)}d.addEventListener('click',function(x){var b=x.target.closest('.rgb'),t=x.target.closest('.rgt button'),g,c;if(b){g=b.closest('.rgg');"
    "c=!g.classList.contains('cl');rf(g,c);try{localStorage.setItem('kc-'+g.dataset.g,c?'1':'0')}catch(e){}}else if(t){rp(t.closest('.rgx'),t.dataset.m);try{localStorage.setItem('kc-rm',t.dataset.m)}"
    "catch(e){}}});d.addEventListener('click',function(x){var b=x.target.closest('[data-tg]');if(!b)return;x.preventDefault();var t=d.getElementById(b.dataset.tg);if(!t)return;t.hidden=!t.hidden;"
    "b.setAttribute('aria-expanded',!t.hidden);try{localStorage.setItem('kc-tg-'+t.id,t.hidden?'0':'1')}catch(e){}});"
    "d.querySelectorAll('[data-tg]').forEach(function(b){var t=d.getElementById(b.dataset.tg),v=null;try{v=localStorage.getItem('kc-tg-'+b.dataset.tg)}catch(e){}if(t&&v!==null){t.hidden=v!='1';"
    "b.setAttribute('aria-expanded',v=='1')}});d.addEventListener('click',function(x){var b=x.target.closest('.rtg');if(!b)return;var g=b.closest('.rgg'),c=!g.classList.contains('cl');"
    "g.classList.toggle('cl',c);b.setAttribute('aria-expanded',!c);try{localStorage.setItem('kc-'+g.dataset.g,c?'1':'0')}catch(e){}});"
    "try{d.querySelectorAll('.rgg[data-g]').forEach(function(g){var v=localStorage.getItem('kc-'+g.dataset.g);if(v!==null)rf(g,v=='1')});var m=localStorage.getItem('kc-rm');"
    "if(m)d.querySelectorAll('.rgx').forEach(function(r){rp(r,m)})}catch(e){}d.querySelectorAll('.rtg').forEach(function(b){b.setAttribute('aria-expanded',!b.closest('.rgg').classList.contains('cl'))})})()"
)

# popover CSS
POPOVER_CSS = (
    '#tip{position:fixed;z-index:20;left:0;top:0;width:max-content;max-width:min(420px,calc(100vw - 16px));padding:9px 11px;border-radius:10px;background:var(--pop);color:var(--fg);'
    'border:1px solid var(--ln);box-shadow:0 10px 30px rgba(0,0,0,.22),0 2px 6px rgba(0,0,0,.1);font-size:12px;line-height:1.4;text-align:left;font-variant-numeric:tabular-nums;pointer-events:none;'
    'overflow:auto;overflow-wrap:break-word;overscroll-behavior:contain}#tip.pin{pointer-events:auto;border-color:color-mix(in srgb,var(--sage) 55%,var(--ln))}#tip.one{padding:5px 9px}'
    '#tip>*+*{margin-top:7px}#tip>.tp-px+*{margin-top:3px}#tip p{margin:0}#tip .tp-pt{display:flex;flex-wrap:wrap;align-items:baseline;gap:1px 8px}#tip .tp-pt b{font-size:12.5px;font-weight:650}'
    '#tip.one .tp-pt b{font-weight:500}#tip .tp-pt span{color:var(--mt);font-size:11.5px}#tip .tp-ps{display:grid;grid-template-columns:repeat(auto-fit,minmax(84px,1fr));gap:5px}'
    '#tip .tp-ps>div{background:color-mix(in srgb,var(--fg) 6%,transparent);border-radius:7px;padding:4px 8px;min-width:0}#tip .tp-ps b{display:block;font-size:15px;font-weight:620;line-height:1.25;'
    'white-space:nowrap}#tip .tp-ps b small{font-size:11px;color:var(--mt);font-weight:500}#tip .tp-ps span{display:block;font-size:10.5px;color:var(--mt)}#tip .tp-ps em{display:block;font-style:normal;'
    'font-size:10px;line-height:1.3;color:var(--mt);white-space:pre-line}#tip .tp-pm,#tip .tp-ph,#tip .tp-pmo{color:var(--mt);font-size:11px}#tip .tp-ph{border-top:1px solid var(--ln);padding-top:5px}'
    '#tip .tp-px{font-size:11px;font-weight:600;color:var(--mt)}#tip .tp-pb{display:flex;gap:1px;height:6px;border-radius:3px;overflow:hidden;background:var(--sf2)}#tip .tp-pb i{display:block;'
    'min-width:2px}#tip table{width:100%;border-collapse:collapse;font-size:11.5px}#tip th{font-size:10.5px;font-weight:600;text-transform:none;letter-spacing:0;color:var(--mt);padding:0 4px 2px;'
    'border-bottom:1px solid var(--ln)}#tip td{padding:1px 4px;border:0;overflow-wrap:normal;white-space:nowrap}#tip td:first-child{white-space:normal;padding-left:0}#tip .n{text-align:right}'
    '#tip tr.tp-z td{opacity:.5}#tip tr.tp-tt td{font-weight:600;border-top:1px solid var(--ln)}#tip .tp-sw{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:6px}'
    '#tip ul{list-style:none;margin:0;padding:0;display:grid;gap:3px}#tip li{display:flex;gap:6px;align-items:baseline;min-width:0}#tip .tp-pl li:not(.tp-pc):not(.tp-pmo)::before{content:"";flex:none;'
    'width:4px;height:4px;border-radius:50%;background:var(--sage);transform:translateY(-2px)}#tip code{flex:1;min-width:0;font:11px/1.35 ui-monospace,Consolas,monospace;overflow-wrap:anywhere}'
    '#tip .tp-pk{flex:none;font-size:10px;font-weight:600;padding:0 5px;border-radius:4px;background:var(--sf2);color:var(--mt)}#tip .tp-pz{flex:none;margin-left:auto;font-weight:600;padding-left:6px}'
    '#tip .tp-pn i{flex:none;width:14px;height:14px;border-radius:50%;font:700 10px/14px sans-serif;text-align:center;font-style:normal;color:var(--pop);background:var(--watch)}'
    '#tip .tp-pn i.tp-in{background:var(--slate)}#tip dl{display:grid;grid-template-columns:auto minmax(0,1fr);gap:1px 10px;margin:0}#tip dt{color:var(--mt)}#tip dd{margin:0}'
    '.gs[tabindex]:focus-visible,.gc[tabindex]:focus-visible,.kst[tabindex]:focus-visible{outline:2px solid var(--sage);outline-offset:2px;border-radius:4px}.gs>.tp-kf{outline:2px solid var(--fg);'
    'outline-offset:-2px}#tip.wide{width:min(400px,calc(100vw - 16px))}.gs .tp-nf{font-size:0!important}'
)

def popover_js():
    """Return popover JS assigning `window.KC_SW` swatches and popover behavior."""
    from bossy.lib.usage import CTX_CATS
    sw = {str(c[1]): f'var(--x-{c[0]})' for c in CTX_CATS if c}
    return f"window.KC_SW={json.dumps(sw, separators=(',', ':'), ensure_ascii=False)};" + POPOVER_JS_BODY


# popover JS body appended after window.KC_SW line
POPOVER_JS_BODY = (
    "(function(){var d=document,SW=window.KC_SW||{};if(d.getElementById('tip'))return;\r\nvar tp=d.createElement('div');tp.id='tip';tp.setAttribute('role','tooltip');tp.hidden=true;d.body.appendChild(tp);"
    "\r\nvar cur=null,pin=false,pt='mouse',PAL=['var(--sage)','var(--slate)','var(--plum)','var(--watch)','var(--k2)','var(--k3)','var(--k4)'];"
    '\r\nvar ROW=/^([^·:]*[A-Za-z][^·:]*?) ([<>~]?[$£€]?-?\\d[\\d.,]*(?:[kMGT]B?|%)?)(?: (min|h|s|ms|GB|MB|KB|tokens|x))?(?: \\((\\d+(?:\\.\\d+)?%)\\))?(?: · ([^·]+))?$/,\r\nTILE=/^((?:.*?\\s)?)([<>~]?[$£€]?-?\\d[\\d.,]*(?:[kMGT]B?|%)?)(?:\\s?(min|h|s|ms|GB|MB|KB|tokens|x)\\b)?(.*)$/,\r\nTOOL=/^(Bash|PowerShell|Read|Write|Edit|MultiEdit|Grep|Glob|WebFetch|WebSearch|Task|Agent|NotebookRead|StructuredOutput|run_command|view_file|read_file|exec_command)\\b\\s*(.*)$/,\r\nSIZE=/^(.*\\S)\\s+([\\d.]+[kM]?)$/,CMD=/(^|\\s)(--?[A-Za-z]|[A-Za-z]:[\\\\\\/]|\\$\\(|&&|\\|\\s|;'
    '\\s)|\\.(ps1|py|mjs|js|exe|jsonl?|md|txt|java|ts|sh)\\b|\\/[\\w.-]+\\//,\r\nNOTE=/^(waste|warnings?|notes?|why|risks?|problems?|cause|errors?): (.+)$/i,HINT=/^(click|tap|press|enter|keys?)\\b/i,KV=/^([a-z][\\w .\\/+-]{0,26}'
    '): (.+)$/i,\r\nCL=/^(.{1,48}?): (.+)$/;\r\nfunction E(t,c,x){var e=d.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e}\r\nfunction cap(s){s=String(s);return/^[a-z]{3,}'
    "( |$)/.test(s)?s.charAt(0).toUpperCase()+s.slice(1):s}\r\nfunction sw(n){return SW[String(n).toLowerCase()]}\r\nfunction item(s,mono){var li=E('li'),m=TOOL.exec(s),z;if(m){z=SIZE.exec(m[2]);"
    "li.className='tp-pc';li.appendChild(E('span','tp-pk',m[1]));if(z||m[2])li.appendChild(E('code',null,z?z[1]:m[2]));if(z)li.appendChild(E('span','tp-pz',z[2]));return li}"
    "\r\n  if(mono||CMD.test(s)){li.className='tp-pc';li.appendChild(E('code',null,s))}else li.appendChild(E('span',null,s));return li}\r\nfunction list(cl,it,max){var ul=E('ul',cl);"
    "it.slice(0,max).forEach(function(s){ul.appendChild(item(s))});if(it.length>max)ul.appendChild(E('li','tp-pmo','+'+(it.length-max)+' more'));return ul}\r\nfunction tiles(ps){var g=E('div','tp-ps');"
    "ps.slice(0,4).forEach(function(p){var m=TILE.exec(p),c=E('div'),v,lb,dt='',q;if(!m)m=[p,p,'','',''];v=E('b',null,m[2]);if(m[3])v.appendChild(E('small',null,' '+m[3]));c.appendChild(v);"
    "\r\n  lb=(m[1]+' '+m[4]).replace(/\\s+/g,' ').trim();q=/\\s*\\(([^()]{14,})\\)\\s*$/.exec(lb);if(q){dt=q[1];lb=lb.slice(0,q.index).trim()}c.appendChild(E('span',null,cap(lb)));"
    "if(dt){c.appendChild(E('em',null,dt.replace(/, /g,String.fromCharCode(10))));g.classList.add('tp-dt')}g.appendChild(c)});return g}"
    "\r\nfunction table(rows,hd){var cols=hd?hd.replace(/:$/,'').split(' · '):[],P=rows.some(function(r){return r[4]}),X=rows.some(function(r){return r[5]}),S=rows.some(function(r){return sw(r[1])}"
    "),f=d.createDocumentFragment(),t=E('table','tp-ptb'),tr,tb,b;\r\n  if(P){b=E('div','tp-pb');rows.forEach(function(r,i){var w=parseFloat(r[4]),s;if(w>0){s=E('i');s.style.flexGrow=w;"
    "s.style.background=sw(r[1])||PAL[i%PAL.length];b.appendChild(s)}});f.appendChild(b)}\r\n  if(cols.length){tr=E('tr');tr.appendChild(E('th'));tr.appendChild(E('th','n',cap(cols[0])));"
    "if(P)tr.appendChild(E('th','n','%'));if(X)tr.appendChild(E('th','n',cap(cols[1]||'')));t.appendChild(E('thead')).appendChild(tr)}\r\n  tb=t.appendChild(E('tbody'));"
    "rows.slice(0,12).forEach(function(r,i){var n=E('td'),c=sw(r[1]),k;tr=E('tr');if(S||P){k=E('i','tp-sw');k.style.background=c||(P?PAL[i%PAL.length]:'transparent');n.appendChild(k)}"
    "n.appendChild(d.createTextNode(cap(r[1])));tr.appendChild(n);\r\n    tr.appendChild(E('td','n',r[2]+(r[3]?' '+r[3]:'')));if(P)tr.appendChild(E('td','n',r[4]||''));"
    "if(X)tr.appendChild(E('td','n',r[5]||''));if(/^total\\b/i.test(r[1]))tr.className='tp-tt';else if(!/[1-9]/.test(r[2]+(r[5]||'')))tr.className='tp-z';tb.appendChild(tr)});\r\n  f.appendChild(t);"
    "if(rows.length>12)f.appendChild(E('div','tp-pmo','+'+(rows.length-12)+' more'));return f}\r\nfunction notes(k,it){var f=d.createDocumentFragment(),ul=E('ul','tp-pn'),w=!/^(notes?|why)$/i.test(k);"
    "f.appendChild(E('div','tp-px',cap(k.toLowerCase())));it.slice(0,6).forEach(function(s){var li=E('li');li.appendChild(E('i',w?'':'tp-in',w?'!':'i'));li.appendChild(E('span',null,s));ul.appendChild(li)}"
    ");if(it.length>6)ul.appendChild(E('li','tp-pmo','+'+(it.length-6)+' more'));f.appendChild(ul);return f}\r\nfunction tl(ps){return ps.length>=3&&ps.every(function(p){return/\\d/.test(p)&&p.length<=110})}"
    '\r\n// plain tip text -> title row (line 1: what · scope), stat tiles (the first line of 3+ numbers), breakdown tables ("<name> <value> (<pct>) · <extra>" lines,\r\n// an optional "<cols>:" header), "<header>:" + item lines, waste / note lines, " | " lists, long " · " lines as facts, click hints\r\nfunction rd(s){var L=s.replace(/\\r/g,\'\').split(\'\\n\').map(function(z){return z.trim()}'
    ").filter(Boolean),t0,ps,ti=[],c,hint='',tlu=false,i=0,m,j,hd,rows,it,pp,dl;tp.textContent='';tp.className='';if(!L.length)return;\r\n  t0=L[0];ps=t0.split(' · ');\r\n  if(!tl(ps)||/^(\\d\\d:00|\\d{4}-\\d\\d-\\d\\d)( |$)/.test(t0)){L.shift();   // a cell's hour or day opens its title, never stat tiles\r\n"
    "if(t0.length>70||ps.length>3){while(ps.length>1&&ti.length<3&&ps[0].length<=32&&ps[0].indexOf(': ')<0)ti.push(ps.shift());if(!ti.length){if(ps.length>1&&ps[0].length<=90)ti=[ps.shift()];"
    "else if((c=CL.exec(t0))){ti=[c[1]];ps=[c[2]]}else{ti=[t0];ps=[]}}if(ps.length)L.unshift(ps.join(' · '))}else ti=ps;\r\n    c=E('div','tp-pt');c.appendChild(E('b',null,ti[0]));"
    "if(ti.length>1)c.appendChild(E('span',null,ti.slice(1).join(' · ')));tp.appendChild(c)}\r\n  if(!L.length){tp.classList.add('one');return}\r\n  for(var n0=0;i<L.length&&n0<400;n0++){var l=L[i];hd=null;"
    'j=i;if(/:$/.test(l)&&l.length<=80){hd=l;j=i+1}rows=[];\r\n    while(j<L.length&&L[j].length<=200&&(m=ROW.exec(L[j]))&&m[1].length<=40&&!TOOL.test(m[1])&&!CMD.test(m[1])){rows.push(m);j++}'
    "\r\n    if(rows.length>=2||(hd&&rows.length)){if(hd&&hd.split(' · ').length<2&&!rows.some(function(r){return r[4]}))tp.appendChild(E('div','tp-px',cap(hd.slice(0,-1))));"
    "tp.appendChild(table(rows,hd&&(hd.split(' · ').length>1||rows.some(function(r){return r[4]}))?hd:null));i=j;continue}\r\n    if(hd){it=[];j=i+1;"
    "while(j<L.length&&!/:$/.test(L[j])&&!NOTE.test(L[j])&&!HINT.test(L[j]))it.push(L[j++]);if(it.length){tp.appendChild(E('div','tp-px',cap(hd.slice(0,-1))));tp.appendChild(list('tp-pl',it,6));i=j;"
    "continue}}\r\n    if((m=NOTE.exec(l))){tp.appendChild(notes(m[1],m[2].split(' · ')));i++;continue}\r\n    if(HINT.test(l)){hint=l;i++;continue}\r\n    ps=l.split(' · ');if(!tlu&&tl(ps)){tlu=true;"
    "c=tiles(ps);if(c.classList.contains('tp-dt'))tp.classList.add('wide');tp.appendChild(c);if(ps.length>4)tp.appendChild(E('div','tp-pm',ps.slice(4).join(' · ')));i++;continue}\r\n    pp=l.split(' | ');"
    "if(pp.length>=2){if((c=CL.exec(pp[0]))){tp.appendChild(E('div','tp-px',c[1]));pp[0]=c[2]}tp.appendChild(list('tp-pl',pp,6));i++;continue}"
    "\r\n    if(l.length>90&&ps.length>=2){if((c=CL.exec(ps[0]))&&!CMD.test(c[1])){tp.appendChild(E('div','tp-px',cap(c[1])));ps[0]=c[2]}tp.appendChild(list('tp-pl',ps,8));i++;continue}"
    "\r\n    if(KV.test(l)&&!/:$/.test(l)&&!/^https?:/i.test(l)){dl=E('dl');do{m=KV.exec(L[i]);dl.appendChild(E('dt',null,cap(m[1])));dl.appendChild(E('dd',null,m[2]));i++}"
    "while(i<L.length&&KV.test(L[i])&&!NOTE.test(L[i])&&!HINT.test(L[i])&&!/:$/.test(L[i]));tp.appendChild(dl);continue}\r\n    tp.appendChild(E('p',null,l));i++}"
    "\r\n  if(hint)tp.appendChild(E('div','tp-ph',hint))}\r\nfunction render(s){try{rd(s)}catch(e){tp.textContent='';tp.className='';tp.appendChild(E('p',null,s))}}"
    "\r\n// an idle heat cell (bare, no title: page weight; owner 2026-12-07): its hour or day from a sibling's tip, and why it is empty"
    "\r\nfunction idle(c){var g=c.parentNode,cs=[].slice.call(g.children),x=cs.indexOf(c),dy=g.classList.contains('dy'),o=g.closest('.rdg,.gks'),s='.hm'+(dy?'.dy':':not(.dy)')+'>i',i,k,m,w='',q;"
    "\r\n  if(o)cs=cs.concat([].slice.call(o.querySelectorAll(s+'[title],'+s+'[data-tip]')));   // an all-idle row: a row on the same axis (its day group or table) tells the hour"
    "\r\n  for(i=0;i<cs.length&&!w;i++){q=cs[i].parentNode;if(q.children.length!=g.children.length)continue;"
    "m=(dy?/^(\\d{4})-(\\d\\d)-(\\d\\d)/:/^(\\d\\d):00/).exec(cs[i].dataset.tip||cs[i].getAttribute('title')||'');if(!m)continue;k=[].indexOf.call(q.children,cs[i]);"
    "if(dy){q=new Date(+m[1],m[2]-1,+m[3]+x-k);w=q.getFullYear()+'-'+('0'+(q.getMonth()+1)).slice(-2)+'-'+('0'+q.getDate()).slice(-2)}else w=('0'+((+m[1]+x-k)%24+24)%24).slice(-2)+':00'}"
    "\r\n  c.dataset.tip=(w?w+' · ':'')+(g.getAttribute('aria-label')||'').split(/,| per day/)[0]+'\\n'+(dy?'0 or no record that day':'idle: nothing recorded in this hour')}"
    '\r\n// the holder of a tip: data-tip, else a title moved to data-tip (no native tooltip next to the popover; an empty element keeps its name)\r\nfunction src(n){for(;n&&n.nodeType==1&&n!==d.body;'
    "n=n.parentNode){if(n===tp)return null;var g=n.parentNode;if(n.tagName=='I'&&!n.firstChild&&!n.dataset.tip&&!n.hasAttribute('title')&&g.classList.contains('hm')&&!g.classList.contains('mh')&&g.hasAttribute('aria-label'))idle(n);var t=n.tagName!='IFRAME'&&n.getAttribute('title'),st=!t&&n.namespaceURI!=d.documentElement.namespaceURI&&n.querySelector(':scope>title');if(st){t=st.textContent;"
    "st.remove()}if(t){if(!n.hasAttribute('aria-label')&&!n.textContent.trim())n.setAttribute('aria-label',t.split('\\n')[0]);n.dataset.tip=t;n.removeAttribute('title');if(cur===n)render(t);return n}"
    'if(n.dataset&&n.dataset.tip)return n}return null}\r\n// below the holder, else above, else the side with more room (scrolls inside when pinned); a chart column: beside it;'
    ' always in the viewport\r\nfunction place(el){var b=el.getBoundingClientRect(),W=d.documentElement.clientWidth,H=innerHeight,g=8,w,h,l,t,lo,hi;if(!b.width&&!b.height){hide();return}'
    "tp.style.maxHeight='';tp.style.left='0px';tp.style.top='0px';w=tp.offsetWidth;h=tp.offsetHeight;\r\n  if(el.classList.contains('col')){l=b.right+10;if(l+w>W-g)l=b.left-w-10;t=b.top+b.height/2-h/2}"
    "\r\n  else{l=b.left+b.width/2-w/2;lo=H-b.bottom-g-6;hi=b.top-g-6;if(h<=lo)t=b.bottom+6;else if(h<=hi)t=b.top-h-6;else if(lo>=hi){t=b.bottom+6;tp.style.maxHeight=Math.max(120,lo)+'px'}"
    "else{tp.style.maxHeight=Math.max(120,hi)+'px';t=g}}\r\n  h=tp.offsetHeight;tp.style.left=Math.max(g,Math.min(W-w-g,l))+'px';tp.style.top=Math.max(g,Math.min(H-h-g,t))+'px'}"
    "\r\nfunction show(el,p){if(!el||!el.dataset.tip){hide();return}if(cur!==el){if(cur)cur.removeAttribute('aria-describedby');render(el.dataset.tip);cur=el;el.setAttribute('aria-describedby','tip')}"
    "pin=!!p;tp.classList.toggle('pin',pin);tp.hidden=false;place(el)}\r\nfunction hide(){if(cur)cur.removeAttribute('aria-describedby');cur=null;pin=false;tp.hidden=true}"
    "\r\n// a heat row: one tab stop, arrows move the focused hour (.tp-kf) and its popover\r\nfunction hc(g,k){var cs=[].filter.call(g.children,function(c){return c.dataset.tip||c.hasAttribute('title')}),x;"
    "if(!cs.length)return null;x=cs.indexOf(g.querySelector(':scope>.tp-kf'));if(x<0)x=cs.length-1;"
    "x=k=='Home'?0:k=='End'?cs.length-1:Math.max(0,Math.min(cs.length-1,x+(k=='ArrowLeft'?-1:k=='ArrowRight'?1:0)));\r\n  cs.forEach(function(c){c.classList.remove('tp-kf')});cs[x].classList.add('tp-kf');"
    "return src(cs[x])}\r\nfunction kb(){d.querySelectorAll('.gs:not([tabindex])').forEach(function(g){if(g.querySelector(':scope>[title],:scope>[data-tip]'))g.tabIndex=0});"
    "d.querySelectorAll('.gc[title]:not([tabindex]),.kst[title]:not([tabindex])').forEach(function(e){e.tabIndex=0})}"
    "\r\n// a heat cell's number wider than the cell: hidden, never clipped (the popover holds it); again on resize and when a fold opens\r\nfunction fit(rt){var o=[];rt=rt||d;"
    "rt.querySelectorAll('.gs .tp-nf').forEach(function(s){s.classList.remove('tp-nf')});rt.querySelectorAll('.gs>i').forEach(function(c){var ss=c.children.length?c.children:[c];for(var k=0;k<ss.length;"
    "k++)if(ss[k].textContent&&ss[k].scrollWidth>ss[k].clientWidth+1)o.push(ss[k])});o.forEach(function(s){s.classList.add('tp-nf')})}\r\nvar fq=0;function fl(x){var t=x&&x.type=='toggle'?x.target:null;"
    "if(t){if(t.open)requestAnimationFrame(function(){fit(t)});return}if(!fq)fq=requestAnimationFrame(function(){fq=0;fit()})}\r\nkb();window.kcKb=kb;fit();d.addEventListener('toggle',fl,true);\r\nvar pdt=0,pde=null;"
    "d.addEventListener('pointerdown',function(x){pt=x.pointerType||'mouse';pdt=Date.now();pde=x.target},true);\r\nd.addEventListener('mouseover',function(x){if(pin||tp.contains(x.target))return;"
    "var el=src(x.target);if(el)show(el);else hide()});\r\nd.addEventListener('focusin',function(x){var e=x.target;if(tp.contains(e))return;"
    "if(e.classList&&e.classList.contains('gs')){if(!(Date.now()-pdt<600&&pde&&e.contains(pde)))show(hc(e,''));return}var el=src(e);if(el)show(el);else if(!pin)hide()});"
    "\r\nd.addEventListener('focusout',function(x){var e=x.target;if(e.classList&&e.classList.contains('gs'))e.querySelectorAll('.tp-kf').forEach(function(c){c.classList.remove('tp-kf')});if(!pin)hide()});"
    "\r\nd.addEventListener('keydown',function(x){var e=x.target;if(x.key=='Escape'){hide();return}"
    "if(e.classList&&e.classList.contains('gs')&&/^(ArrowLeft|ArrowRight|Home|End)$/.test(x.key)){x.preventDefault();show(hc(e,x.key))}},true);"
    "\r\nd.addEventListener('click',function(x){if(tp.contains(x.target))return;var el=src(x.target),ia=x.target.closest('a,button,input,select,label,[data-ft],.gkx,.ocb'),sm=x.target.closest('summary');"
    "\r\n  if(el&&!ia&&(!sm||pt!='mouse')){if(sm)x.preventDefault();if(pin&&cur===el)hide();else show(el,1);return}if(pin)hide()},true);"
    "\r\naddEventListener('scroll',function(x){if(x.target===tp||tp.contains(x.target)||tp.hidden)return;if(pin&&cur&&cur.isConnected)place(cur);else hide()},true);"
    "\r\naddEventListener('resize',function(){fl();if(pin&&cur&&cur.isConnected)place(cur);else hide()});window.kcTipOff=hide})();"
)
