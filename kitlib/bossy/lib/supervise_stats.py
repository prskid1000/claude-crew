"""Supervise stats: history metrics aggregated from kit logs:
the build gate per kind, lease waits per resource, CPU + RAM per lane process, disk writes per owner (flags + the daily budget),
test-run results, flags per hour, agent shell progress, the statistics reset (bossy.py stats), the PARITY next batch and FAULTS flags.
The HTML cards and page assets live in supervise_cards (re-exported here); the page in supervise_resources (`write_supervise_html`).
Usage: imported by bossy.lib.supervise (hooks supervise_flags_faults / _parity / _writes) and bossy.py (verb stats); no CLI of its own.
Exit codes: none (library); verb stats: 0 ok · 2 usage.
Sections: L24-111 helpers · L114-222 gate · L225-299 waits · L302-418 cpu · L421-1402 writes (owner 2026-11-18 ·
  L1405-1458 flags · L1461-1586 shells · L1589-1676 parity + faults · L1679-1698 moved
"""
import datetime, functools, importlib, itertools, json, os, re, time
import os.path as osp

from _kit import clock, config, fmt, jsonio, log, markdown, paths, proc
from _kit.clock import stored as stamp
from _kit.config import uniq as _uniq   # noqa: F401  (supervise_resources reads ss._uniq)
from bossy.lib.util import fparam as param   # a numeric param (registry default, else default or 0)

IS_WIN = os.name == 'nt'
GB = 1024 ** 3
_D = datetime.datetime
_TD = datetime.timedelta


# ---- helpers: params, times, process snapshot
def dt(v):
    """A stored stamp / datetime -> naive local datetime, None when unparsable."""
    return clock.parse(v, naive=True)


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
    """minutes of [s, e] spread over the 24 clock hours from h0 -> add(hour index, minutes)."""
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
    return [o for o in jsonio.read_jsonl(file, contains=pat) if (t := dt(o.get('at'))) and t >= h0]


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
        r['min'] += (e - max(s, h0)).total_seconds() / 60   # as its hour cells; the longest one counts whole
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
        try:
            if not f.endswith('.json') or (now - _D.fromtimestamp(osp.getmtime(fp))).total_seconds() / 60 >= fresh:
                continue
        except OSError:   # taken since the listing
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
    groups += [{'name': str(r['name']), 'pid': [int(num(p)) for p in fmt.as_list(r.get('pid')) if int(num(p)) > 0]} for r in resources
               if r and r.get('name') and any(int(num(p)) > 0 for p in fmt.as_list(r.get('pid'))) and str(r['name']) not in svc]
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
            for gp in fmt.as_list(gr['pid']):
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
            al = max(min(100.0, tot), min(100.0, 100 - 100 * (idle['Cpu'] - num(pa['idle'])) / span / cores))   # never below its own processes
        else:
            al = tot   # an idle counter that fell (reboot, resume): the sum
        if not top:   # no process over the bar: the biggest other one from 1%, so an hour's tooltip names something
            top = [{'n': by_id[i]['Name'], 'pid': i, 'p': round(pct[i], 1), 'o': '', 'c': ''} for i in others if pct[i] >= min(1.0, top_pct)][:1]
        smp = {'at': stamp(now), 's': int(span), 'all': round(al, 1), 'g': g, 'm': m, 'top': top, 'o': round(oth, 1)}
        if idle and pa.get('idle') is not None:
            smp['u'] = round(max(0.0, al - tot), 1)
        samples.append(smp)
    return {'at': stamp(now), 'acc': acc, 'samples': samples, 'svc': list(dict.fromkeys(svc))}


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
    if newest < now - _TD(minutes=param('writes.tracerFreshMinutes')):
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
                    with open(p, 'rb') as fh:
                        raw = fh.read()
                    try:
                        txt = raw.decode('utf-8-sig')
                    except UnicodeDecodeError:   # mysqld reads its ini in the ANSI code page
                        txt = raw.decode('mbcs' if os.name == 'nt' else 'utf-8', 'replace')
                    for il in txt.splitlines():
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


def product_tests(f):
    """The label 'product tests in <agent>/<folder>' of a write in work/agents/<agent>/<folder>, else ''. Kit work stays the kit's: a kitty or revy
    folder, a file at an agent folder's top, a kit copy or pytest temp in the folder, a folder already gone."""
    top = paths.kit_path('agents')
    root = osp.normpath(top).replace('/', '\\') + '\\'
    ps = [p for p in f[len(root):].split('\\') if p] if f.lower().startswith(root.lower()) else []
    if len(ps) < 2 or re.match(r'(?i)(kitty|revy)(-|$)', ps[0]) or not osp.isdir(osp.join(top, *ps[:2])):
        return ''
    from bossy.lib import release_cleanup
    if any(release_cleanup._SCRATCH_TREE.match(ps[i - 1]) or osp.isdir(osp.join(top, *ps[:i], 'kitlib', '_kit')) for i in range(3, len(ps) + 1)):
        return ''   # the written path runs through a kit copy or pytest temp, however deep
    return '' if release_cleanup.scratch_trees(osp.join(top, *ps[:2]), 1) else f'product tests in {ps[0]}/{ps[1]}'


@functools.lru_cache(maxsize=4096)
def product_builds(f):
    """The label 'product builds in <worktree>' of a write to a git-ignored folder (build output) of a product worktree, else ''. The kit's stay: the sources
    it checks out, dependency copies (node_modules, .venv), a kit worktree, a folder already gone."""
    for top in config.conf().worktree_roots or []:
        root = osp.normpath(top).replace('/', '\\') + '\\'
        ps = [p for p in f[len(root):].split('\\') if p] if f.lower().startswith(root.lower()) else []
        wt = osp.join(top, *ps[:1])
        if len(ps) > 1 and not {'node_modules', '.venv', 'venv'} & set(ps) and osp.isdir(wt) and not osp.isdir(osp.join(wt, 'kitlib', '_kit')):
            return f'product builds in {ps[0]}' if proc.git(wt, 'check-ignore', '-q', '--', '/'.join(ps[1:]) + '/', timeout=20).code == 0 else ''   # param-ok: hang bound
    return ''


PRODUCT = ('product tests', 'product builds')   # rows outside the kit's day budget, never outside the hour's flag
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
    by_exe, tests = {}, {}
    for r in rows:
        if not re.search(_DB_RX, str(r.get('c') or '')):
            by_exe.setdefault(write_exe('', str(r.get('c') or '')).lower(), []).append(r)
    for w in tracer.get('rows') or []:
        if not (w['t'] > s1 and w['t'] <= e1):
            continue
        gb = num(w['mb']) / 1024
        f = str(w.get('f') or '')
        if f not in tests:
            tests[f] = product_tests(f) or product_builds(f)
        if tests[f]:   # one row per folder whoever wrote it, not the kit's
            out[tests[f]] = out.get(tests[f], 0.0) + gb
            out['@new'][tests[f]] = 0
            continue
        hit = next((r for r in kd if write_folder_in(w['f'], list(r['f']))), None) if w.get('f') else None
        if hit:
            out[str(hit['n'])] += gb
            continue
        rs = by_exe.get(str(w['p']).lower())
        # NTFS metadata is charged to whoever flushed the volume's log, not to who changed the files (one fsync took 294 MB of another process's churn): nobody's
        if re.match(r'^(System|Idle|Registry)$', str(w['p'])) or not rs or re.match(_META_RX, str(w.get('f') or '')):
            cl = write_class(w, dirs)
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
        out.append({'n': n0, 'a': a0, 'g': num(w.get('g')), 'c': str(w.get('c') or ''), 'k': k0, 'f': [x for x in fmt.as_list(w.get('f')) if x]})
    return out


def update_write_stats(prior, now, procs, owners=(), disk=None, tracer=None, dirs=()):
    """Update disk write stats -> `{at, acc, samples, hour, flags, redo}`."""
    prior = prior if isinstance(prior, dict) else {}
    os_root = r'(?i)^(System|Idle|smss|csrss|wininit|winlogon|services|svchost|explorer|userinit|init|systemd|launchd)(\.exe)?$'

    def key(p):
        c = p.get('Created')
        return f"{p['Id']}|{clock.net_ticks(c) if c else ''}"   # .NET UTC ticks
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
    for i, s in enumerate(samples):   # rows stored under the flushing process, some as the kit's: nobody's too, their closed hours rebuilt
        ws = [dict(w, n=m[1], k=0, c='') if (m := re.match(r'^(NTFS metadata [A-Z]:) · ', str(w.get('n')))) else w for w in s.get('w') or [] if w]
        if ws != [w for w in s.get('w') or [] if w]:
            samples[i] = dict(s, w=ws)
            redo.append(samples[i])
    if tracer:
        # a flush belongs to every sample its interval (previous flush, this flush] overlaps, by overlap seconds
        cut = now - _TD(seconds=3)   # a flush under 3 s old may still be half written: next sweep; param-ok: flush slack
        t_rows = [r for r in tracer.get('rows') or [] if r.get('t') and r['t'] <= cut]
        t_new = tracer['newest'] if len(t_rows) == len(tracer.get('rows') or []) else max([r['t'] for r in t_rows], default=_D.min)
        ft = sorted({_sec0(t) for t in list(tracer.get('flushes') or []) + [r['t'] for r in t_rows] if t and t <= cut})
        gaps = sorted((ft[i] - ft[i - 1]).total_seconds() for i in range(1, len(ft)))
        gap = fmt.lower_median(gaps) or 0.0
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
        pt = h['label'].startswith(tuple(f'{x} in ' for x in PRODUCT))
        if not (he and h['gb'] >= soft and (not now_s or h['label'] in cur) and (h['k'] or not h['est']) and (pt or h['tag'] != 'tracer')):
            continue
        lv = 'ACT' if (h['k'] or pt) and h['gb'] >= hard else 'WATCH'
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
        for p in (fmt.as_list(r.get('pid')) if r.get('pid') else [lsn.get(str(x)) for x in fmt.as_list(r.get('port'))]):
            if p:
                by = str(r.get('by') or '')
                out.append({'pid': int(num(p)), 'label': str(r.get('name')), 'tag': re.sub(r'\s*\(.*$', '', by).strip() if not re.match(r'^(no lease|free|parked)', by) else None})
    for r in shells:
        for p in fmt.as_list(r.get('pid')) if r and r.get('pid') else []:
            out.append({'pid': int(num(p)), 'label': str(r.get('owner') or 'unknown agent'), 'tag': 'shell'})
    for r in cpu_groups():
        for p in fmt.as_list(r.get('pid')) if r.get('pid') else []:
            out.append({'pid': int(num(p)), 'label': f"lane {r.get('name')}", 'tag': ''})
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
    cands = [t - _TD(seconds=num(s.get('s'))) for s in ((prior or {}).get('samples') or []) if (t := dt(s.get('at'))) and int(num(s.get('t'))) < 2 and not s.get('x')]
    cands.append(dt((prior or {}).get('at')) or now - _TD(hours=1))
    since = sorted(c for c in cands if c)[0]
    try:
        trc = read_write_tracer(write_tracer_conf(), now, max(since, now - _TD(days=1)))
    except Exception:
        trc = None   # a locked or odd file: no tracer this beat
    w = update_write_stats(prior, now, write_procs(), owners, disk_written(), trc, kit_dirs())
    jsonio.write_atomic(cf, json.dumps({'at': w['at'], 'acc': w['acc'], 'samples': w['samples'], 'hour': w['hour']}, ensure_ascii=False, separators=(',', ':'), default=str))
    err = []
    try:
        update_write_history(paths.kit_path('disk-writes'), w['samples'], now, w['redo'])   # the card's 7 / 30 days
    except Exception as e:
        err.append(f'write history: {type(e).__name__}: {e}')
    try:
        bf = write_budget_flag(write_view(w['samples'], list(jsonio.read_jsonl(paths.kit_path('disk-writes'))), now))
    except Exception as e:
        bf = None
        err.append(f'budget flag: {type(e).__name__}: {e}')
    return list(w['flags']) + ([bf] if bf else []) + [{'level': 'WATCH', 'kind': 'WRITES', 'what': f'disk writes {x}', 'action': 'Fix kitlib/bossy/lib/supervise_stats.py (supervise_flags_writes).'} for x in err]


def write_budget_flag(view):
    """Raise an ACT flag if today's kit-owned disk writes exceed writes.kitBudgetGBPerDay."""
    bud = param('writes.kitBudgetGBPerDay')
    td = (view.get('days') or [None])[0]
    if bud <= 0 or not td or num(td.get('k')) < bud:
        return None
    top = sorted((r for r in list(view.get('rows') or []) + list(view.get('more') or []) if r and r.get('k') and r['n'] not in ('whole machine', 'kit-owned', 'others') and num(r.get('day')) > 0),
                 key=lambda r: -num(r['day']))[:3]
    tops = ', '.join(f"{r['n']}{f' ({r['a']})' if r.get('a') else ''} {_g(r['day'])} GB" for r in top)
    out = {x: sum(num(r.get('day')) for r in list(view.get('rows') or []) + list(view.get('more') or []) if r and str(r.get('n')).startswith(f'{x} in ')) for x in PRODUCT}
    tops += '; not counted: ' + ', '.join(f'{x} {_g(round(v, 1))} GB' for x, v in out.items() if v >= 0.1) if max(out.values()) >= 0.1 else ''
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
    """{at, d?, m, k, o: the top owners (10 MB+) and every other one over 0.1 GB}."""
    o = {}
    for nm in [k for i, k in enumerate(sorted(bucket['o'], key=lambda k: -num(bucket['o'][k]))) if num(bucket['o'][k]) >= (0.01 if i < top else 0.1)]:   # the cut ones all counted as 'others'
        o[nm] = round(num(bucket['o'][nm]), 2)
    r = {'at': at.astimezone().isoformat()}
    if day:
        r['d'] = 1
    r.update(m=round(num(bucket['m']), 3), k=round(num(bucket['k']), 3), o=o)
    return r


def compress_write_rows(rows, now):
    """hour rows of the last statsDays kept, older ones one day row per date (top 8), over writes.keepDays dropped."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    cut, drop = today - _TD(days=param('supervise.statsDays')), today - _TD(days=param('writes.keepDays'))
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
    hist = list(jsonio.read_jsonl(file))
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
        keep = [r for r in hist if r.get('d') or not (t := dt(r.get('at'))) or _hk(t) not in again]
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
    sd = param('supervise.statsDays')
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
    dsmp, dhr = [], {}
    dw = drive_writes([(today - _TD(days=i)).strftime('%Y-%m-%d') for i in range(30)], dsmp)
    if dw:   # writes.drives: the machine's row = the drives' own counters; a day or hour no drive covers keeps the process sum
        add_write_hours([s for s in dsmp if h0 < dt(s['at']) <= now], dhr)
        m_line = [dhr[k]['m'] if k in dhr else val(hm.get(k), '*m') for k in hk24]
        from_ = now - _TD(hours=1)
        got = [s for s in dsmp if from_ < dt(s['at']) <= now]
        if got:
            now60['*m'] = sum(s['m'] * min(1.0, (dt(s['at']) - from_).total_seconds() / s['s']) for s in got)
        rows[0] = mk('whole machine', '*m', '', m_line, now60['*m'], 0, 0, 0)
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
        oh = [rows[0]['h'][i] - sum(val(hm.get(hk24[i]), n) for n in tops) for i in range(24)]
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
    """a lease holder text -> {h: holder(s), b: branch, g: ' (grace ..)'}."""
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


LAYERS = ('', '_', 'user', 'machine', 'org', 'kit', 'personal')   # a change line's ctx that is no scope (personal: before the level rename)


def hide_secret(key, v):
    """A logged value with each secret-named part as '(set)' (a whole map's change holds its entries)."""
    from bossy.kitbag_settings import SECRET
    if v not in (None, '') and SECRET.search(key) and not key.startswith(('steps.policy.', 'steps.dev.precheck.', 'steps.guard.')):   # a step's mode is no secret
        return '(set)'
    if isinstance(v, dict):
        return {x: hide_secret(f'{key}.{x}', y) for x, y in v.items()}
    return [hide_secret(key, y) for y in v] if isinstance(v, list) else v


def param_days(now, days=7, top=16):
    """Every value (key + scope; a layer is no scope) the change log changed in the last `days`, the latest first; the latest `top` of a key
    group carry their days (the tile's table), the rest their last change only."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    frm = today - _TD(days=days - 1)
    rs = [r for r in list(jsonio.read_jsonl(log.log_file('params-changes')))[-5000:] if r.get('key') and dt(r.get('at')) and frm <= dt(r['at']) <= now]
    groups = {}
    for r in rs:
        groups.setdefault(f"{r['key']}|{'' if str(r.get('ctx') or '') in LAYERS else r['ctx']}", []).append(r)
    out = []
    for k, g in groups.items():
        g.sort(key=lambda r: dt(r['at']))
        k0, c0 = (k.split('|', 1) + [''])[:2]
        dl = []
        for i in range(days):
            inn = [r for r in g if dt(r['at']).date() == (frm + _TD(days=i)).date()]
            dl.append({'f': inn[0].get('from'), 't': inn[-1].get('to'), 'c': len(inn)} if inn else None)
        out.append({'key': k0, 'ctx': c0, 'n': len(g), 'cur': g[-1].get('to'), 'lf': g[-1].get('from'), 'last': stamp(dt(g[-1]['at'])), 'why': str(g[-1].get('why') or ''), 'days': dl})
    for r in out:
        r.update({k: hide_secret(r['key'], r[k]) for k in ('cur', 'lf')})
        for x in [x for x in r['days'] if x]:
            x.update({k: hide_secret(r['key'], x[k]) for k in ('f', 't')})
    out, seen = sorted(out, key=lambda r: dt(r['last']), reverse=True), {}
    for r in out:
        g = r['key'].split('.')[0]
        seen[g] = seen.get(g, 0) + 1
        if seen[g] > top:
            r['days'] = None
    return out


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


def drive_writes(days, samples=None):
    """Read per-drive write GB totals from the configured CSV log; samples: a list that gets each row as {at, s, m} (add_write_hours)."""
    import csv as csvm
    c = config.setting('writes.drives', None) or {}
    f = str(c.get('csv') or '') if isinstance(c, dict) else ''
    out = {}
    if not f or not osp.exists(f):
        return out
    col = lambda k, d: str(c.get(k) or '') or d
    tc, dc, gc, nm = col('time', 'Time'), col('drive', 'Drive'), col('gb', 'WriteGB'), c.get('names') or {}
    want, was = set(days), {}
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
        t = dt(tv) if samples is not None else None
        if t:   # a row covers the time since the drive's row before it; the first one, or one after a stop (over 2 h), 10 min
            sec = (t - was[lb]).total_seconds() if lb in was else 0
            was[lb] = t
            samples.append({'at': tv, 's': sec if 0 < sec <= 7200 else 600.0, 'm': g})
    return out


# ---- flags: distinct ACT / WATCH / FIXED flags per clock hour, 24 h: [{h: yyyyMMddHH, f: [{l, k = kind, y = key, t = text}]}]
def flag_kind(what, kind=''):
    """Return the category kind for a supervise flag cell."""
    try:
        from bossy.lib import supervise_report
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
    """'Output is being written to: <path>' in the tool_result line of that tool_use id."""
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
    return {'bytes': st.st_size, 'ticks': clock.net_ticks(st.st_mtime), 'at': _D.fromtimestamp(st.st_mtime), 'last': last}


def proc_sample(ids):
    """Sample CPU seconds and cumulative IO bytes for the specified PIDs."""
    ids1 = list(dict.fromkeys(int(i) for i in ids))
    if not ids1:
        return []
    try:
        import psutil
    except ImportError:
        return []
    out = []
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


def tree_delta(trees, sampler, gap_seconds):
    """CPU + IO growth of each tree between two samples gap_seconds apart -> {key: {cpu, io, ioTotal, pct}}."""
    res = {}
    ids = [int(i) for v in trees.values() for i in fmt.as_list(v)]
    if not ids:
        return res
    sa = {int(x['Id']): x for x in sampler(ids) if x}
    if gap_seconds > 0:
        time.sleep(gap_seconds)
    sb = {int(x['Id']): x for x in sampler(ids) if x}
    for k, v in trees.items():
        dc, di, tot, hit = 0.0, 0.0, None, False
        for i in fmt.as_list(v):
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


def shells(*, json_: bool = False, gap_seconds: float = 2):
    """Inspect live and recently ended agent background shells (read-only)."""
    from bossy.lib import supervise_resources as sr
    sst = jsonio.read_json(paths.kit_path('supervise-state'), {}) or {}
    now0 = _D.now()
    sw = sr.shell_sweep(sst, now0, gap_seconds=gap_seconds, read_only=True, sample_all=True)
    n0 = clock.net_ticks(now0)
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
        print(markdown.md_table(['PID', 'Owner', 'Age min', 'State', 'CPU now', 'CPU s', 'IO MB', 'Quiet min', 'Output', 'Command', 'Last line'],
                        [[r.get('pid'), c(r.get('owner'), 30), r.get('age'), r.get('state'), f"{r['cpuNow']}%" if r.get('cpuNow') is not None else '—', r.get('cpu'),
                          r['ioMB'] if r.get('ioMB') is not None else '—', r.get('quiet'), f"{r['outKB']} KB, {r.get('outAge')} min ago" if r.get('outKB') is not None else '—',
                          c(r.get('short'), 60), c(r.get('last'), 80)] for r in rs]))
    if ended:
        print('')
        print(f"ended (last {_g(param('supervise.finishedMinutes'))} min):")
        print(markdown.md_table(['Owner', 'Ended min ago', 'Command', 'Last line'],
                        [[c(e['owner'], 30), f"{e['endedMin']}{' (killed)' if e['killed'] else ''}", c(e['short'], 60), c(e['last'], 80)] for e in ended]))
    for fl in flags:
        print(f"{fl.get('level')} · {fl.get('what')} -> {fl.get('action')}")
    return 0


# ---- parity + faults: the catch-up ACTs (a kitbag next count, cached), off while a matching kitty is live
def _board(sw):
    b = getattr(sw, 'board_active', None) if sw is not None else None
    return b if b is not None else json_dir(paths.kit_path('board'))


def kitty_on(board, rx):
    """Return True if a live kitty session (beat within supervise.kittyLiveHours), or an open landing of one that left, matches `rx`."""
    from bossy.lib import land_jobs
    hrs = param('supervise.kittyLiveHours')
    now = _D.now()
    return any(b.get('status') != 'left' and dt(b.get('beat')) and (now - dt(b['beat'])).total_seconds() / 3600 < hrs and
               (b.get('type') == 'kitty' or re.match(r'(?i)^kitty', str(b.get('agent') or ''))) and re.search(rx, f"{b.get('run') or ''} {b.get('subject') or ''}", re.I)
               for b in [*board, *({**j, 'subject': j.get('branch'), 'status': '', 'beat': now.isoformat()} for j in land_jobs.jobs('open'))] if b)


def _kitbag(*args, timeout=120):
    return proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(config.conf().kit, 'kitlib', 'bossy', 'kitbag.py'), *args], timeout)


def _no_count(name, verb):   # a scan that failed is no "nothing open"
    return {'level': 'WATCH', 'what': f'{name}: the scan did not run (no count in its output)', 'action': f'Run kitbag.py {verb} and fix its error.'}


def supervise_flags_parity(auto_fix=False, sw=None):
    """Supervise hook: raise ACT when steps.watch.parity is on, parity cells remain open, and no parity kitty is live."""
    from _kit import steps
    if not steps.step_on('steps.watch.parity') or kitty_on(_board(sw), 'parity'):
        return []
    kit = config.conf().kit
    pj = osp.join(kit, 'kitlib', 'crafty', 'parity.json')
    cf = osp.join(paths.kit_path('cache', create=True), 'parity-next.json')
    head = proc.run_exe('git', ['-C', kit, 'rev-parse', 'HEAD'], 30).out.strip()
    key = f"{head}|{clock.net_ticks(osp.getmtime(pj)) if osp.exists(pj) else ''}"
    c = jsonio.read_json(cf)
    if isinstance(c, dict) and c.get('key') == key:
        n = int(num(c.get('n')))
    else:
        m = re.search(r'parity next: (\d+) open', str(_kitbag('parity', 'next', '--n', '0').out or ''))
        if not m:
            return [_no_count('PARITY', 'parity next --n 0')]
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
    nt = clock.net_ticks(time.time())   # .NET UTC ticks: the ps1 writer's cache stays readable
    kit = config.conf().kit
    head = proc.run_exe('git', ['-C', kit, 'rev-parse', 'HEAD'], 30).out.strip()
    if isinstance(c, dict) and c.get('ticks') and c.get('head') == head and (nt - int(c['ticks'])) / 6e8 < param('scriptFaults.scanMinutes'):
        n, top = int(num(c.get('n'))), str(c.get('top') or '')
    else:
        out = str(_kitbag('faults', 'next', '--n', '1', timeout=240).out or '')   # param-ok: hang bound
        m = re.search(r'faults next: (\d+) open', out)
        if not m:
            return [_no_count('SCRIPT-FAULTS', 'faults next --n 1')]
        n, top = int(m.group(1)), re.sub(r' · .*$', '', re.split(r'\r?\n', out)[0])
        jsonio.write_atomic(cf, json.dumps({'ticks': nt, 'head': head, 'n': n, 'top': top}, separators=(',', ':')))
    lag = proc.run_exe('git', ['-C', kit, 'rev-list', '--count', 'HEAD..origin/main', '--', 'kitlib/bossy/kitbag_faults.py', 'kitlib/bossy/kitbag_faults.json'], 30).out.strip() if n else ''
    if lag.isdigit() and int(lag):   # its open items may be closed there (kitty-script-9: 6 of 6 were); a git error: ACT as before
        return [{'level': 'WATCH', 'what': f"SCRIPT-FAULTS held: the live clone lags origin/main by {lag} commit(s) on its fault table ({n} open may be closed there)",
                 'action': 'Pull the live clone (git -C <kit> pull --ff-only) when nothing runs; the next tick rescans.'}]
    if n:
        return [{'level': 'ACT', 'what': f"SCRIPT-FAULTS: {n} open recurring failure(s) of agents' commands, no fault kitty live (top: {top})",
                 'action': 'Spawn ONE kitty (kind fix, subject script-faults, low priority): kitbag.py faults next --n 5; per class a guard (crafty lib/guard_scripts.py), helper, lint or doc line, its prevention + since in the kitbag_faults.json classes, a test each, bossy.py learn; push (bossy K1).'}]
    return []


def silent_run(name, silent_hours, quiet, now):
    """Flag runs silent supervise.silentRunHours+ with unfinished agents (emits WATCH once via quiet state)."""
    if silent_hours < param('supervise.silentRunHours'):
        quiet.pop(name, None)   # alive again: a later silence flags anew
        return {'skip': False, 'flag': None}
    flag = None
    if name not in quiet:
        quiet[name] = stamp(now)
        flag = {'level': 'WATCH', 'what': f'run {name} silent ' + (f'{int(silent_hours / 24)} days' if silent_hours >= 48 else f'{int(silent_hours)} h') + ' with unfinished agents',
                'action': f'Resume it (bossy.py start -List -Run {name}) or let it go: this flag does not repeat'}
    return {'skip': True, 'flag': flag}


# ---- moved: cards and page assets now in supervise_cards.py, loaded on first use (no import cycle)
_MOVED = {
    'bossy.lib.supervise_cards': (
        'MAP_PAGE', 'MAP_TOP', 'OP_KINDS', 'OP_TOP', 'POPOVER_JS_BODY', 'REPO_PICK', 'STATS_CSS', 'STATS_JS', 'UNATTR',
        'UNATTR_TIP', '_ENC', '_ENC_RX', '_ICONS', '_LC', '_MACH', '_div', '_fixed', '_group',
        '_in', '_ix', '_keys', '_max0', '_sum', 'agent_label', 'compact_num', 'day_heat', 'day_pick', 'disk_day_rows',
        'enc', 'flag_heat', 'fnum', 'format_icon', 'format_metric_heat', 'heat_busy', 'heat_cell',
        'heat_cells', 'heat_count', 'heat_rows', 'hour_head', 'iso_o', 'label_case', 'lane_id', 'machine_top',
        'map_rollup', 'n1', 'no_record', 'popover_js', 'proc_kind', 'ps', 'qa_day_rows', 'repo_day_rows', 'res_heat',
        'rnd', 'runs_timeline', 'shell_cmds', 'shown_name', 'sp_sum', 'stack_bar', 'tiles'
    ),
}


def __getattr__(name):
    """old `supervise_stats.<name>` callers of the moved names keep working."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
