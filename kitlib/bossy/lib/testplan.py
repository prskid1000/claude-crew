"""testplan: predicted test minutes per task for /testy, learned from every finished run (port of lib/testplan.py; owner 2026-11-30).
  plan -Workflow testy (-RunDir <dir> | -Tasks <ids> [-Lane <lane>]) [-Target <env>] [-Model <m>] [-Devices <n>] [-Capacity web=4,api=6] [-Out <file>] [-Json]
  plan -Record -RunDir <dir>    actual against predicted per task into .state/qa-times.jsonl (the next plan learns from it)
Also: launch_plan_lines (launch -Self for testy.js), supervise_flags_plan (TEST OVER P90), plan_days / plan_day_rows (dashboard).
Exit codes: 0 ok · 1 problem · 2 usage.
Sections: L17-261 plan · L264-350 record · L353-419 watch"""
import datetime, glob, json, os, re
import os.path as osp
from typing import Literal

from _kit import config, jsonio, log, params, paths
from bossy.lib import util

KINDS = ('api', 'ui', 'app')


# ---- plan: guide -> checks by kind, history -> minutes per check, pool + order + wall p50 / p90
def lane_kind(lane):
    """Map QA lane name to execution kind ('api', 'ui', or 'app')."""
    k = str(config.setting(f'qa.lanes.{lane}.kind', lane) or '').lower()
    return 'api' if 'api' in k else 'app' if re.search(r'app|phone|android|ios|device|mobile', k) else 'ui'


def plan_guide(file, lane=''):
    """Count checks per kind from testing doc guide (or fallback to lane kind)."""
    if not file or not osp.exists(file):
        return None
    lk, n, hdr = lane_kind(lane), {'api': 0, 'ui': 0, 'app': 0}, ''
    for gl in (jsonio.read_text(file) or '').splitlines():
        if re.match(r'^\s*\|\s*#\s*\|', gl):
            hdr = gl
            continue
        if hdr and re.match(r'^\s*\|\s*[A-Za-z]{0,3}\d+[a-z]?\s*\|', gl):
            kd = ('app' if re.search(r'(?i)phone|device|android|\bios\b|app steps', hdr) else 'api' if re.search(r'(?i)\bapi\b|request|endpoint|curl|http', hdr)
                  else 'ui' if re.search(r'(?i)\bui\b|screen|click|steps', hdr) else lk)
            n[kd] += 1
    t = sum(n.values())
    return {'checks': t, **n} if t else None


def find_guide(id_):
    """Find-KitPlanGuide: the newest qa-run guide whose Tasks row names the task id."""
    root = paths.kit_path('qa-runs')
    gs = sorted(glob.glob(osp.join(root, '*', 'guides', '*.md')), key=osp.getmtime, reverse=True)
    rx = re.compile(rf'(?m)^\|\s*Tasks\s*\|.*\b{re.escape(id_)}\b')
    for g in gs[:401]:
        if rx.search(jsonio.read_text(g) or ''):
            return g
    return None


def ewma(v):
    m = v[0]
    for x in v:
        m += 0.3 * (x - m)
    return m


def _qa_times(days, now=None):
    return list(log.read_log(['qa-times'], (now or util.now()) - datetime.timedelta(days=days)))


def plan_rows(now=None):
    """Load clean historical QA item rows tagged with their dominant test kind."""
    out = []
    for r in _qa_times(util.fparam('plan.historyDays'), now):
        if r.get('event') == 'item' and r.get('clean') and float(r.get('minutes') or 0) > 0 and float(r.get('checks') or 0) > 0:
            a = {k: int(r.get(k) or 0) for k in KINDS}
            r['dom'] = sorted(('ui', 'api', 'app'), key=lambda k: -a[k])[0]
            out.append(r)
    return out


def plan_rates(rows, model):
    """Compute EWMA p50 and p90 minutes-per-check rates by test kind (with sensible defaults)."""
    setup, need, f90, o = util.fparam('plan.setupMinutes'), int(util.fparam('plan.minHistory')), util.fparam('plan.p90Factor'), {}
    for k in KINDS:
        d = util.fparam(f'plan.minPerCheck.{k}')
        rk = sorted([r for r in rows if r.get('dom') == k], key=lambda r: str(r.get('at') or ''))
        pm = [r for r in rk if model and str(r.get('model') or '') == model]
        by_model = len(pm) >= need
        v = [max(0.05, (float(r['minutes']) - setup) / max(1.0, float(r['checks']))) for r in (pm if by_model else rk)]
        if len(v) >= need and v:
            p50 = ewma(v)
            p90 = max(params.quantile(v, 0.9), 1.2 * p50)
            if len(v) < 5:
                p90 = max(p90, f90 * p50)
            o[k] = {'p50': p50, 'p90': p90, 'n': len(v), 'src': f"history n={len(v)}{f', model {model}' if by_model else ''}"}
        else:
            o[k] = {'p50': d, 'p90': d * f90, 'n': len(v), 'src': f'default {util._num(d)} min/check'}
    return o


def wall_factor(now=None):
    """Compute EWMA actual-vs-predicted wall-clock multiplier clamped between 0.7 and 2.5."""
    rows = sorted([r for r in _qa_times(60, now) if r.get('event') == 'run' and float(r.get('p50') or 0) > 0 and float(r.get('minutes') or 0) > 0],
                  key=lambda r: str(r.get('at') or ''))
    r = [float(x['minutes']) / float(x['p50']) for x in rows]
    if len(r) < int(util.fparam('plan.minHistory')) or not r:
        return 1.0
    return min(2.5, max(0.7, ewma(r)))


def makespan(mins, pool):
    """Schedule items longest-first onto earliest available parallel slots and return makespan."""
    slot = [0.0] * max(1, pool)
    for m in sorted(mins, reverse=True):
        i = min(range(len(slot)), key=lambda j: (slot[j], j))
        slot[i] += m
    return max(slot)


def plan_capacity(lane, override):
    """Resolve parallel test slot capacity (-Capacity, qa.lanes.<lane>.parallel, free RAM seats, or 5)."""
    for kv in [x for x in re.split(r'[,;]', override or '') if '=' in x]:
        k, _, v = kv.partition('=')
        if k.strip() == lane and v.strip().isdigit() and int(v):
            return int(v)
    cf = int(config.setting(f'qa.lanes.{lane}.parallel', 0) or 0)
    if cf > 0:
        return cf
    try:
        m = re.search(r'CAPACITY \S+ (\d+)', util.kit_cmd('qa', ['seat', 'capacity', '-Kind', lane]).out or '')
        c = int(m.group(1)) if m else 0
    except Exception:
        c = 0
    return c if c > 0 else 5


def _r(x, n=1):
    return round(float(x), n)


def test_plan(items, target='', model='', devices=0, capacity=''):
    """Generate QA execution plan dict (including summary 'line') for items [{code, lane, guideFile, model}]."""
    rows, setup, dc, tasks, cache = plan_rows(), util.fparam('plan.setupMinutes'), int(util.fparam('plan.defaultChecks')), [], {}
    lanes_cfg = config.setting('qa.lanes', None) or {'web': 1}
    need = int(util.fparam('plan.minHistory'))
    for it in items:
        lane = str(it.get('lane') or '') or next(iter(lanes_cfg), '')
        mo = str(it.get('model') or '') or model
        if mo not in cache:
            cache[mo] = plan_rates(rows, mo)
        rt = cache[mo]
        g = plan_guide(str(it.get('guideFile') or ''), lane)
        unk = not g
        if unk:
            g = {'checks': dc, 'api': 0, 'ui': 0, 'app': 0}
            g[lane_kind(lane)] = dc
        p50 = setup + sum(int(g[k]) * rt[k]['p50'] for k in KINDS)
        p90 = setup + sum(int(g[k]) * rt[k]['p90'] for k in KINDS)
        uses = [k for k in KINDS if int(g[k])]
        tasks.append({'code': str(it.get('code') or ''), 'lane': lane, 'model': mo, 'checks': int(g['checks']), 'api': int(g['api']), 'ui': int(g['ui']),
                      'app': int(g['app']), 'needs': ['phone'] if int(g['app']) > 0 else [], 'p50': _r(p50), 'p90': _r(p90),
                      'basis': f'no doc: {dc} checks assumed' if unk else '; '.join(f"{k} {rt[k]['src']}" for k in uses),
                      'defaults': [k for k in uses if rt[k]['n'] < need]})
    factor, max_pool = wall_factor(), int(util.fparam('plan.maxPool'))
    pool, w50, w90, d50, d90, order = {}, 0.0, 0.0, 0.0, 0.0, []
    groups = {}
    for t in tasks:
        groups.setdefault(t['lane'], []).append(t)
    # lane-bound lanes (phones: one task per device) first, then the lanes with the most minutes; inside a lane the longest task first
    for ln, grp in sorted(groups.items(), key=lambda kv: (0 if config.setting(f'qa.lanes.{kv[0]}.devices', None) else 1, -sum(t['p50'] for t in kv[1]))):
        dev = bool(config.setting(f'qa.lanes.{ln}.devices', None))
        pl = max(1, min(len(grp), devices)) if dev else max(1, min(len(grp), max_pool, plan_capacity(ln, capacity)))
        pool[ln] = pl
        order += [t['code'] for t in sorted(grp, key=lambda t: -t['p50'])]
        m50, m90 = makespan([t['p50'] for t in grp], pl), makespan([t['p90'] for t in grp], pl)
        if dev:   # device lanes run in turn (testy.js), the rest in parallel
            d50, d90 = d50 + m50, d90 + m90
        else:
            w50, w90 = max(w50, m50), max(w90, m90)
    w50, w90 = max(w50, d50), max(w90, d90)
    w50 = _r(w50 * factor)
    w90 = _r(max(w90 * factor, w50))
    mp = util.fparam('plan.marginPct')
    budget = int(-(-(w90 + max(util.fparam('plan.marginFloorMinutes'), w90 * mp / 100)) // 1))
    dflt = list(dict.fromkeys(k for t in tasks for k in t['defaults']))
    basis = (f'history {len(rows)} items' if len(rows) >= need and not dflt else f"history {len(rows)} items, defaults for {', '.join(dflt)} (too few past checks)" if rows
             else f"defaults (no history): conservative minutes per check, p90 x{util._num(util.fparam('plan.p90Factor'))}")
    lev = ['API-first: an API call answers a check where the doc allows it, the screen only for what the call cannot show',
           'one login session per tester: sign in once, reuse the context for every check']
    ph = [t['code'] for t in tasks if 'phone' in t['needs']]   # a phone check never ends NOT_TESTED while a lane can boot
    if ph and str(config.setting('devices.type', 'none')) != 'none':
        lev.append(f"phone lane needed by {', '.join(ph)}: the lead runs phoney.py acquire (about {util._num(config.setting('devices.phoneGB', 4.5))} GB a lane, RAM gate) and boots one before any NOT_TESTED; NOT_TESTED phone-only only after a failed boot or for hardware the emulator lacks")
    pools = [f'{k} x{v}' for k, v in pool.items()]
    if any(v > 1 for v in pool.values()):
        lev.append(f"parallel testers: {', '.join(pools)} (free RAM and seats; max {max_pool} a lane)")
    o = {'workflow': 'testy', 'target': target, 'at': paths.kit_stamp(), 'basis': basis, 'wallFactor': round(factor, 2), 'tasks': tasks, 'order': order, 'pool': pool,
         'wallP50': w50, 'wallP90': w90, 'marginPct': mp, 'budgetMin': budget, 'levers': lev}
    o['line'] = (f"PLAN testy{f' {target}' if target else ''} · {len(tasks)} task(s) · pool {' '.join(pools)} · order {' '.join(order)} · wall p50 {int(round(w50))} min, "
                 f"p90 {int(round(w90))} min · budget {budget} min (p90 + margin, not a fixed cap) · basis: {basis}")
    return o


def plan_items(run_dir, tasks, lane, only=()):
    """Load latest guide metadata for run.json items (-RunDir) or explicit task IDs."""
    if run_dir:
        rj = jsonio.read_json(osp.join(run_dir, 'run.json'))
        if not isinstance(rj, dict):
            return []
        return [{'code': x.get('code'), 'lane': x.get('lane'), 'guideFile': x.get('guideFile'), 'model': x.get('model')}
                for x in rj.get('items') or [] if x and (not only or x.get('code') in only)]
    return [{'code': t, 'lane': lane, 'guideFile': find_guide(t), 'model': ''} for t in tasks]


def _dump(p):
    return json.dumps(p, ensure_ascii=False, indent=2)


def launch_plan_lines(a, run_dir):
    """Write plan.json for `launch -Self` and return PLAN JSON + summary lines."""
    try:
        if not run_dir or not osp.exists(osp.join(run_dir, 'run.json')):
            return []
        it = plan_items(run_dir, [], '', [x for x in a.get('only') or [] if x])
        if not it:
            return []
        cap = ','.join(f"{re.sub(r'Parallel$', '', k)}={a[k]}" for k in a if re.fullmatch(r'\w+Parallel', k) and int(a[k] or 0) > 0)
        p = test_plan(it, str(a.get('target') or ''), str(config.setting('models.test', '') or ''), len(a.get('lanes') or []), cap)
        with open(osp.join(run_dir, 'plan.json'), 'w', encoding='utf-8', newline='') as fh:
            fh.write(_dump(p))
        c = {k: p[k] for k in ('order', 'pool', 'wallP50', 'wallP90', 'budgetMin', 'basis')}
        c['levers'] = p['levers'][:2]
        c['tasks'] = [{k: t[k] for k in ('code', 'checks', 'p50', 'p90')} for t in p['tasks']]
        return [f"PLAN {json.dumps(c, ensure_ascii=False, separators=(',', ':'))}", p['line']]   # the relay stays short: only what testy.js reads
    except Exception:
        return []


def plan(*, workflow: Literal['testy'] = 'testy', run_dir='', tasks: list = None, lane='', target='', model='', devices: int = 0, capacity='', out='',
         record=False, json_=False):
    """Build and display predicted QA run plan (`bossy.py plan`)."""
    if record:
        if not run_dir:
            print('usage: plan -Record -RunDir <dir>')
            return 2
        return plan_record(run_dir)
    ids = config.split_list(tasks or [])
    if not run_dir and not ids:
        print('usage: plan -Workflow testy (-RunDir <dir> | -Tasks <ids>) [-Target <env>] [-Model <m>] [-Devices <n>] [-Capacity web=4] [-Out <file>] [-Json] | -Record -RunDir <dir>')
        return 2
    it = plan_items(run_dir, ids, lane)
    if not it:
        print('plan: no items (run.json has none, or no task ids)')
        return 1
    p = test_plan(it, target, model, devices, capacity)
    out = out or (osp.join(run_dir, 'plan.json') if run_dir else '')
    if out:
        with open(out, 'w', encoding='utf-8', newline='') as fh:
            fh.write(_dump(p))
    if json_:
        print(_dump(p))
        return 0
    print(p['line'])
    for t in p['tasks']:
        nd = f" needs {','.join(t['needs'])}" if t['needs'] else ''
        print(f"  {t['code']} [{t['lane']}] {t['checks']} checks (api {t['api']} ui {t['ui']} app {t['app']}){nd}: p50 {util._num(t['p50'])} p90 {util._num(t['p90'])} min; {t['basis']}")
    for x in p['levers']:
        print(f'  lever: {x}')
    return 0


# ---- record: actual minutes per task against the prediction -> .state/qa-times.jsonl
def item_times(d, run_start):
    """Compute elapsed minutes from item workspace creation to final results write."""
    rs = [osp.join(d, x) for x in ('results.json', 'results-retry.json') if osp.isfile(osp.join(d, x))]
    if not rs:
        return None
    end = max(osp.getmtime(x) for x in rs)
    b = [osp.getctime(e.path) for e in os.scandir(d) if e.is_dir()] or [osp.getctime(d)]
    st = min(b)
    if run_start and st < run_start:
        st = run_start
    return {'start': st, 'end': end, 'minutes': round((end - st) / 60, 1)}


def item_obs(g, minutes, pt, clean):
    """Record observed item duration back into plan EWMA parameters."""
    params.add_obs('plan.defaultChecks', float(g['checks']))
    if not clean or not int(g['checks']):
        return
    dom = sorted(('ui', 'api', 'app'), key=lambda k: -int(g[k]))[0]
    params.add_obs(f'plan.minPerCheck.{dom}', max(0.05, (minutes - util.fparam('plan.setupMinutes')) / int(g['checks'])))
    if pt and float(pt.get('p50') or 0) > 0:
        params.add_obs('plan.p90Factor', minutes / float(pt['p50']))


def plan_record(run_dir):
    """Append predicted vs actual duration record to testplan history."""
    rj = jsonio.read_json(osp.join(run_dir, 'run.json'))
    if not isinstance(rj, dict):
        print('plan -Record: no run.json')
        return 1
    run = osp.basename(osp.normpath(run_dir))
    pj = jsonio.read_json(osp.join(run_dir, 'plan.json'))
    pj = pj if isinstance(pj, dict) else None
    t = util.parse_at(rj.get('started'))
    rs = t.timestamp() if t else None
    ls = sorted([x.timestamp() for x in (util.parse_at(o.get('at')) for o in util.read_json_files(paths.kit_path('launches'), 'self-*.json')
                                          if str(o.get('run') or '') == run or re.fullmatch(re.escape(run) + r'-w.*', str(o.get('run') or ''))) if x], reverse=True)
    if ls and (not rs or ls[0] > rs):   # this launch: an item an earlier launch started counts from here
        rs = ls[0]
    done = {r.get('code') for r in _qa_times(util.fparam('plan.historyDays')) if str(r.get('qaRun') or '') == run and r.get('event') == 'item'}
    max_min, n, last, mins = util.fparam('plan.maxItemMinutes'), 0, None, 0.0
    for it in rj.get('items') or []:
        code = str((it or {}).get('code') or '')
        d = osp.join(run_dir, code)
        if not osp.exists(d) or code in done:
            continue
        tm = item_times(d, rs)
        if not tm or tm['minutes'] <= 0 or tm['minutes'] > max_min:
            continue
        res = jsonio.read_json(osp.join(d, 'results.json')) or {}
        cks = [c for c in (res.get('checks') or []) if c] if isinstance(res, dict) else []
        nt, tot = len([c for c in cks if c.get('result') == 'NOT_TESTED']), len(cks)
        g = plan_guide(str(it.get('guideFile') or ''), str(it.get('lane') or ''))
        pt = next((x for x in (pj or {}).get('tasks') or [] if str(x.get('code')) == code), None)
        if not g:
            if not tot:
                continue
            g = {'checks': tot, 'api': 0, 'ui': 0, 'app': 0}
            g[lane_kind(str(it.get('lane') or ''))] = tot
        clean = tot > 0 and nt / tot <= 0.25
        log.write_log('qa-times', 'item', {'qaRun': run, 'code': code, 'lane': str(it.get('lane') or ''), 'model': str((pt or it).get('model') or ''),
                                           'checks': int(g['checks']), 'api': int(g['api']), 'ui': int(g['ui']), 'app': int(g['app']), 'minutes': tm['minutes'],
                                           'p50': float(pt['p50']) if pt else None, 'p90': float(pt['p90']) if pt else None, 'notTested': nt, 'clean': clean})
        n, mins = n + 1, mins + tm['minutes']
        last = tm['end'] if not last or tm['end'] > last else last
        try:
            item_obs(g, tm['minutes'], pt, clean)
        except Exception:
            pass
    if n and rs and last:
        wall = round((last - rs) / 60, 1)
        if 0 < wall <= 2 * max_min:
            wf = float((pj or {}).get('wallFactor') or 0)
            log.write_log('qa-times', 'run', {'qaRun': run, 'tasks': n, 'minutes': wall, 'taskMinutes': round(mins, 1),
                                              'p50': float(pj.get('wallP50') or 0) / (wf if wf > 0 else 1.0) if pj else None,
                                              'p90': float(pj.get('wallP90') or 0) if pj else None,
                                              'pool': json.dumps(pj.get('pool'), separators=(',', ':')) if pj else ''})
            p90 = float((pj or {}).get('wallP90') or 0)
            if p90 > 0:   # the overrun past p90 the margin must cover
                try:
                    params.add_obs('plan.marginPct', max(0.0, 100 * (wall - p90) / p90))
                except Exception:
                    pass
    tail = f"; wall predicted p50 {util._num(pj.get('wallP50'))} p90 {util._num(pj.get('wallP90'))} min" if pj else '; no plan.json: nothing to compare'
    print(f'plan recorded: {run} {n} task(s), {util._num(round(mins, 1))} task-minutes{tail}')
    return 0


# ---- watch: a task past its own p90 -> supervise WATCH; the dashboard rows
def plan_overrun(now):
    """Detect started active QA items exceeding their p90 duration estimate (quiet under plan.quietMinutes)."""
    nt, quiet_max = now.timestamp(), util.fparam('plan.quietMinutes')
    for pf in glob.glob(osp.join(paths.kit_path('qa-runs'), '*', 'plan.json')):
        if (nt - osp.getmtime(pf)) / 3600 >= 12:
            continue
        pj = jsonio.read_json(pf)
        if not isinstance(pj, dict):
            continue
        for t in [x for x in pj.get('tasks') or [] if x and float(x.get('p90') or 0) > 0]:
            d = osp.join(osp.dirname(pf), str(t.get('code')))
            if not osp.isdir(d):
                continue
            anyd = [osp.getctime(e.path) for e in os.scandir(d) if e.is_dir()]
            if not anyd or osp.exists(osp.join(d, 'results.json')):   # not started, or its result is written
                continue
            files = [osp.join(r, f) for r, _, fs in os.walk(d) for f in fs]
            if not files:
                continue
            m, quiet = int(round((nt - min(anyd)) / 60)), int(round((nt - max(osp.getmtime(f) for f in files)) / 60))
            if m > float(t['p90']) and quiet < quiet_max:
                yield {'run': osp.basename(osp.dirname(pf)), 'code': str(t['code']), 'min': m, 'p50': float(t.get('p50') or 0), 'p90': float(t['p90']),
                       'basis': str(t.get('basis') or '')}


def supervise_flags_plan(auto_fix=False, at=None):
    """Emit TEST OVER P90 WATCH supervise flags for overdue QA items."""
    out = []
    for o in plan_overrun(at or util.now().astimezone()):
        out.append({'level': 'WATCH', 'what': f"TEST OVER P90: {o['run']}/{o['code']} {o['min']} min, planned p50 {util._num(o['p50'])} / p90 {util._num(o['p90'])} min ({o['basis']})",
                    'kind': 'TEST OVER P90', 'who': f"qa-{o['code']}", 'age': f"{o['min']} min", 'problem': 'past its own p90',
                    'action': "Read the tester's last evidence file and board status: waiting on a seat or env -> its holder releases; stuck on one check -> a lead note (lead-notes.md) to skip it NOT_TESTED with its cause; near its budget it hands off"})
    return out


def plan_days(now=None, days=7):
    """Aggregate predicted vs actual test minutes per local date."""
    now = (now or util.now()).astimezone()
    start = datetime.datetime.combine(now.date() - datetime.timedelta(days=days - 1), datetime.time()).astimezone()
    rows = [r for r in log.read_log(['qa-times'], start) if r.get('event') == 'item' and float(r.get('p50') or 0) > 0 and float(r.get('minutes') or 0) > 0]
    ds = []
    for i in range(days - 1, -1, -1):
        dk = (now.date() - datetime.timedelta(days=i)).isoformat()
        r = [x for x in rows if (util.parse_at(x.get('at')) or now).astimezone().date().isoformat() == dk]
        err = round(100 * sum(abs(float(x['minutes']) - float(x['p50'])) / float(x['minutes']) for x in r) / len(r)) if r else 0
        ds.append({'day': dk, 'n': len(r), 'pred': round(sum(float(x['p50']) for x in r), 1), 'actual': round(sum(float(x['minutes']) for x in r), 1),
                   'err': err, 'over': len([x for x in r if float(x['minutes']) > float(x.get('p90') or 0)])})
    return {'days': ds, 'n': len(rows)}


def plan_day_rows(plan_, es=None):
    """Render HTML table rows for dashboard Test time plan section."""
    if not plan_ or not plan_.get('n'):
        return []
    es = es or (lambda s: s)
    ds = [d for d in plan_.get('days') or [] if d]
    dn = float(sum(d['n'] for d in ds))
    err = round(sum(float(d['err']) * d['n'] for d in ds) / dn) if dn else 0   # per task, not per day
    ov = int(sum(d['over'] for d in ds))
    out = [{'hd': 'Test time plan', 'g': 'qa', 'cn': plan_['n'], 'ex': es(f'predicted p50 against actual minutes per task: mean error {err}%, {ov} task(s) past their p90')}]
    for kn, label, cls in (('pred', 'predicted min', ''), ('actual', 'actual min', 'ws'), ('err', 'error %', 'fh l-watch')):
        v = [float(d.get(kn) or 0) for d in ds]
        out.append({'n': label, 'mk': f'plan-{kn}-day', 'cls': cls, 'd': [str(d['day']) for d in ds], 'v': v, 't': str(err) if kn == 'err' else str(int(round(sum(v)))),
                    'title': f'Test minutes per task, {label} per day (.state/qa-times.jsonl, written by bossy.py plan -Record); error % = mean |actual - predicted| / actual: falls as history grows',
                    'tips': [f"{d['n']} task(s): predicted {util._num(d['pred'])} min, actual {util._num(d['actual'])} min, error {d['err']}%, past p90: {d['over']}" for d in ds]})
    return out
