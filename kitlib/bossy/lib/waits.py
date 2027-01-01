"""waits: waits past their cap in bossy supervise (lib/waits.py; owner 2026-11-19 "too much waiting"): WAIT OVER CAP (a test lock or
phone lane wait past supervise.stuckMinutes, with its holder), QA SLOW (a QA package past qa.packageMinutes, learned per lane), DEPLOY IDLE,
DEPLOY FAILED, STALLED (a turn ended on a wait nothing wakes), WAKE UNREAD (rows no `wake wait` printed). The build gate, env starts and trains flag on their own.
Usage: hook point supervise-flags (bossy.lib.hooks) calls supervise_flags_waits. Exit codes: none (functions only).
Sections: L13-160 waits · L163-201 flags"""
import glob, json, os, os.path as osp, re
from math import inf

from _kit import gate, host as khost, jsonio, log, paths, status
from bossy.lib import util


# ---- waits: test lock (not the landing queue: its waiters keep working) and phone waits at least cap_min old; QA packages past their learned time
def waits_over_cap(now, cap_min):
    """Identify agents exceeding configured wait time caps -> [{agent, why, min, holder, next}]."""
    out = []
    st = gate.lock_state() or {}
    phones = [p for p in util.read_json_files(paths.kit_path('phones')) if p.get('lane') and p.get('agent') and p.get('agent') != '__stopping__']
    for w in [w for w in st.get('waiting') or [] if not w.get('session')]:
        m = int(util.minutes_since(w.get('at'), now) or 0)
        if m >= cap_min:
            held = ((st.get('held') or {}).get(w.get('lock')) or {}).get('holder') or ''
            out.append({'agent': w.get('holder'), 'why': f"test lock {w.get('lock')}", 'min': m, 'holder': str(held), 'next': 'crafty.py check takes it when its holder ends'})
    fresh = util.fparam('supervise.waitFreshMinutes')
    for f in glob.glob(osp.join(glob.escape(osp.join(paths.kit_path('phones'), 'wait')), '*.json')):
        if (now.timestamp() - osp.getmtime(f)) / 60 >= fresh:
            continue
        w = jsonio.read_json(f)
        if not isinstance(w, dict) or not w.get('since'):
            continue
        m = int(util.minutes_since(w['since'], now) or 0)
        wl = w.get('lanes') or ([w['lane']] if w.get('lane') else [])   # a -Cap wait names every lane that offers it
        wl = wl if isinstance(wl, list) else [wl]
        hs = [f"{p['agent']} ({p['lane']})" for p in phones if not wl or p['lane'] in wl]
        if m >= cap_min:
            cap = w.get('cap')
            why = f"phone {'lane ' + ' / '.join(wl) if wl else 'any lane'}" + (f" (cap {', '.join(cap if isinstance(cap, list) else [cap])})" if cap else '')
            out.append({'agent': w.get('agent'), 'why': why, 'min': m, 'holder': ', '.join(hs), 'next': 'phoney.py acquire hands it the first lane released (phoney.py status)'})
    return out


def qa_slow(now):
    """Detect pokey seats held longer than qa.packageMinutes -> [{agent, kind, min, expect, now}]."""
    board = [b for b in util.read_json_files(paths.kit_path('board')) if b.get('status') != 'left']
    out = []
    for s in [s for s in util.read_json_files(osp.join(paths.kit_path('qa-seats'), 'seats')) if s.get('since') and s.get('kind')]:
        m = int(util.minutes_since(s['since'], now) or 0)
        x = float(util.param('qa.packageMinutes', None, str(s['kind'])) or 0)
        if m < x:
            continue
        bs = sorted([b for b in board if b.get('agent') == str(s.get('lease') or '')], key=lambda b: util.parse_at(b.get('beat')) or now, reverse=True)
        b = bs[0] if bs else None
        out.append({'agent': str(s.get('agent') or ''), 'kind': str(s['kind']), 'min': m, 'expect': int(x),
                    'now': f"{b.get('status')}, beat {util.hhmm(b.get('beat'))}" if b else 'no board row'})
    return out


def deploy_idle(now, min_):
    """Detect scheduled deploy targets whose pipeline finished >=min_ ago without a follow-up deploy record."""
    import datetime
    recs = [r for r in log.read_log(['deploy-log'], now - datetime.timedelta(days=2)) if r.get('event') == 'record']   # param-ok: lookback over one deploy cycle
    from bossy.lib import board
    ops = [b for b in util.read_json_files(paths.kit_path('board')) if b.get('status') != 'left' and str(b.get('type')) == 'opsy'
           and not (status.tail_cached('claude', str(b.get('transcript') or '')) or {}).get('killed')]   # one stopped on purpose watches nothing
    cut = max((b for b in util.read_json_files(paths.kit_path('board')) if str(b.get('type')) == 'opsy'), key=lambda b: str(b.get('beat') or ''), default={})
    to = lambda bs: '; '.join(board.send_to(b.get('agent'), str(b.get('transcript') or '')) for b in bs) or 'SendMessage no live opsy'
    calls, out = 0, []

    def ran(i):
        try:
            return khost.invoke('ci.runs', {'repo': khost.host_project(i.get('repo'), raw=True), 'ref': i['branch'], 'per_page': 10}, no_memo=True) or []
        except Exception:   # noqa: BLE001 (an unreadable host: unknown, skipped)
            return []
    plans = glob.glob(osp.join(glob.escape(paths.kit_path('deploys')), 'schedule-*.json'))
    every = [x for f in plans if isinstance(p := jsonio.read_json(f), dict) for x in p.get('items') or []]
    for f in plans:
        if (now.timestamp() - osp.getmtime(f)) / 3600 >= 24:
            continue
        doc = jsonio.read_json(f)
        if not isinstance(doc, dict):
            continue
        for i in [i for i in doc.get('items') or [] if i.get('status') in ('running', 'success', 'failed')]:
            fin, st, got = None, '', None
            if i['status'] != 'running':
                fin = util.parse_at(i.get('finishedAt'))
            elif i.get('sha') and i.get('branch') and (i.get('kind') in ('ci-job', 'branch-mr') or i.get('notLive')) and calls < 4:   # notLive: watch saw it green, not deployed
                calls += 1
                got = ran(i)
                r = next((r for r in got if r and str(r.get('sha') or '').startswith(str(i['sha']))), None)
                st = khost.ci_state(str(r.get('status'))) if r else ''
                if st in ('success', 'failed', 'canceled'):
                    fin = util.parse_at(r.get('updated_at'))
            if not fin:
                continue
            m = int((now - fin).total_seconds() / 60)
            if m < min_ or (m >= 1440 and not (i['status'] == 'running' and i.get('notLive'))) or any(str(r.get('target')) == str(i.get('target')) and (util.parse_at(r.get('at')) or fin) >= fin for r in recs):
                continue   # m >= 1440: a day-old finish is an earlier batch's (12-12: a touched old plan flagged hm-staging)
            if (st or i['status']) in ('failed', 'canceled'):   # retried since, by another item or on the host?
                if any(x.get('target') == i.get('target') and x.get('repo') == i.get('repo') and x.get('status') in ('running', 'success') and (util.parse_at(x.get('startedAt')) or fin) > fin for x in every):
                    continue
                if got is None and i.get('branch') and i.get('kind') in ('ci-job', 'branch-mr') and calls < 4:
                    calls += 1
                    got = ran(i)
                new = sorted(((at, khost.ci_state(str(r.get('status')))) for r in got or [] if r and khost.ci_word(str(r.get('status'))) not in ('manual', 'skipped')
                              and (at := util.parse_at(r.get('updated_at'))) and at > fin), reverse=True)
                if any(s in ('running', 'pending') for _, s in new):
                    continue
                if new and new[0][1] == 'success':   # the newest one decides
                    st, m = 'success', int((now - new[0][0]).total_seconds() / 60)
                    if m < min_:
                        continue
            bad = (st or i['status']) if (st or i['status']) in ('failed', 'canceled') else ''
            mine = [b for b in ops if not bad or (util.parse_at(b.get('joined')) or fin) <= fin]   # one that came after the failure did not run it
            out.append({'agent': ', '.join(str(b.get('agent')) for b in mine) or 'no live opsy', 'to': to(mine), 'name': str(i.get('name')), 'target': str(i.get('target')), 'min': m, 'gate': {'agent': cut.get('agent'), 'run': cut.get('run')},
                        'notLive': str(i.get('notLive') or '') if st == 'success' else '', 'failed': bad, 'since': util.hhmm(fin)})
    return out


_SAID = re.compile(r'(?i)\b(waiting|i.ll wait|monitor(ing)?|(will|i.ll) (follow|watch|check back|report back|resume)|once (it|the|they|both)\b.{0,40}\b(finish|complete|done)|wakes? me)\b')
_BG = re.compile(r'background with ID: (\w+)|background \(ID: (\w+)\)|<task-id>(\w+)</task-id>.{0,400}?<status>(\w+)</status>|Monitor started \(task (\w+)(?:, expires in ([\dhms ]+))?')


def stalled_waits(now, min_):
    """Detect agents stalled waiting after all their background tasks completed -> [{agent, min, said}]."""
    out = []
    for b in [b for b in util.read_json_files(paths.kit_path('board')) if b.get('status') != 'left' and b.get('transcript')]:
        t = str(b['transcript'])
        if not osp.isfile(t) or (m := int((now.timestamp() - osp.getmtime(t)) / 60)) < min_:
            continue
        with open(t, 'rb') as fh:
            fh.seek(max(0, os.fstat(fh.fileno()).st_size - 262144))
            tail = fh.read().decode('utf-8', 'replace')
        last = ([x for x in tail.split('\n') if '"type":"assistant"' in x] or [''])[-1]
        try:
            o = json.loads(last)
        except ValueError:
            continue
        content = ((o or {}).get('message') or {}).get('content') or []
        if not isinstance(content, list) or any(c.get('type') == 'tool_use' for c in content if isinstance(c, dict)):
            continue   # mid-tool or unreadable: not a stalled end
        said = ' '.join(c.get('text', '') for c in content if isinstance(c, dict) and c.get('type') == 'text').strip()
        if not _SAID.search(said):
            continue
        on = {}
        with open(t, encoding='utf-8', errors='replace') as fh:
            for line in fh:
                for h in _BG.finditer(line):
                    if h.group(4):
                        if re.fullmatch(r'completed|failed|killed|stopped|timeout|expired|error', h.group(4)):
                            on.pop(h.group(3), None)
                    elif h.group(5):   # a Monitor may log no end status: its expiry ends it
                        at = re.search(r'"timestamp":\s*"([^"]+)"', line)
                        sec = sum(int(n) * {'h': 3600, 'm': 60, 's': 1}[u] for n, u in re.findall(r'(\d+)([hms])', h.group(6) or ''))
                        on[h.group(5)] = ((at and util.parse_at(at.group(1))) or now).timestamp() + sec if sec else inf
                    else:
                        on[h.group(1) or h.group(2)] = inf
        if any(end > now.timestamp() for end in on.values()):
            continue
        out.append({'agent': str(b.get('agent')), 'transcript': t, 'min': m, 'said': said[:160] + ' …' if len(said) > 160 else said})
    return out


# ---- flags: supervise rows
def supervise_flags_waits(auto_fix=False, at=None):
    """Collect supervise wait-related WATCH/ACT flag rows -> [{level, what, kind, who, age, problem, action}]."""
    from bossy.lib import board
    at = at or util.now()
    cap = util.fparam('supervise.stuckMinutes')
    out = []
    for d in deploy_idle(at, util.fparam('supervise.deployIdleMinutes')):
        if d['notLive']:   # green pipeline, the target lacks the commit: watch again, never record it
            out.append({'level': 'ACT', 'what': f"DEPLOY IDLE: {d['name']} -> {d['target']} pipeline green {d['min']} min ago, not live: {d['notLive']} (agent: {d['agent']})",
                        'kind': 'DEPLOY IDLE', 'who': d['agent'], 'age': f"{d['min']} min", 'problem': 'pipeline green, the commit is not on the target',
                        'action': f"{d['to']}: bossy.py deploy watch -Env {d['target']} (as one background command); still NOT LIVE: read the deploy job's log or the host, no deploy record until live"})
            continue
        if d.get('failed'):
            out.append({'level': 'ACT', 'what': f"DEPLOY FAILED: {d['name']} -> {d['target']} {d['failed']} since {d['since']}, no deploy record since (agent: {d['agent']})",
                        'kind': 'DEPLOY FAILED', 'who': d['agent'], 'age': f"{d['min']} min", 'problem': f"the deploy {d['failed']}, no retry seen",
                        'action': f"{d['to']}: read the deploy's job log, then retry it or roll back on its deploy word; no deploy record before it is live{'; no live opsy: respawn opsy (kind deploy, resume)' if d['agent'] == 'no live opsy' else ''}", 'gate': d.get('gate') or {}})
            continue
        out.append({'level': 'ACT', 'what': f"DEPLOY IDLE: {d['name']} -> {d['target']} finished {d['min']} min ago, no deploy record (agent: {d['agent']})",
                    'kind': 'DEPLOY IDLE', 'who': d['agent'], 'age': f"{d['min']} min", 'problem': 'verify / record / intest not run',
                    'action': f"{d['to']}: bossy.py deploy watch -Env {d['target']} (as one background command), then opsy steps 5-7{'; no live opsy: respawn opsy (kind deploy, resume)' if d['agent'] == 'no live opsy' else ''}", 'gate': d.get('gate') or {}})
    for s in stalled_waits(at, util.fparam('supervise.stalledMinutes')):
        out.append({'level': 'ACT', 'what': f"STALLED: {s['agent']} ended its turn waiting {s['min']} min ago with nothing to wake it: {s['said']}", 'kind': 'STALLED',
                    'who': s['agent'], 'age': f"{s['min']} min", 'problem': 'a wait with no live background command or monitor',
                    'action': f"{board.send_to(s['agent'], s['transcript'])}: your wait has no waker: rerun the wait as one background command whose exit wakes you (deploy watch, crafty.py pipes), or go on"})
    from bossy.lib import wake
    if n := wake.unread():
        out.append({'level': 'ACT', 'what': f"WAKE UNREAD: {len(n)} message(s) to the coordinator that no wait printed, the oldest: {str(n[0].get('text') or n[0].get('source'))[:140]}", 'kind': 'WAKE',
                    'who': 'coordinator', 'age': f"{int((at.timestamp() - float(n[0].get('ts') or 0)) / 60)} min", 'problem': 'no wake wait runs, or it hangs',
                    'action': 'stop a background `bossy.py wake wait` that still runs (TaskStop), then start it again (skills/bossy/SKILL.md E1): it prints them'})
    for w in waits_over_cap(at, cap):
        out.append({'level': 'WATCH', 'what': f"WAIT OVER CAP: {w['agent']} waits {w['min']} min (cap {util._num(cap)}) for {w['why']}, held by {w['holder']}", 'kind': 'WAIT',
                    'who': w['agent'], 'age': f"{w['min']} min", 'problem': w['why'],
                    'action': f"{w['next']}; the holder releases right after its last use (bossy.py release -Agent <holder>); a dead holder: the server's sweep reclaims it after idle.graceMinutes"})
    for q in qa_slow(at):
        out.append({'level': 'WATCH', 'what': f"QA SLOW: {q['agent']} ({q['kind']}) {q['min']} min, learned {q['expect']} min; now: {q['now']}", 'kind': 'QA SLOW',
                    'who': q['agent'], 'age': f"{q['min']} min", 'problem': q['now'],
                    'action': 'Read its transcript tail: waiting on a lane / env -> its holder releases; a hang -> restart that step; near its budget it hands off with the checks left'})
    return out
