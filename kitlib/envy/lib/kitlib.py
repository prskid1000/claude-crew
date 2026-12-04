"""envy / phoney _kit stand-ins and crafty/lib/wt_pool.py functions _kit does not hold yet (area core / crafty own the real
ones; switch to them once landed). Names: the former-shell name in snake_case (Get-KitBirdName -> bird_name).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L13 params · L65 lanes · L85 files and logs · L122 leases"""
import datetime, glob, json, os, re
import os.path as osp

from _kit import config, jsonio, log, paths

_PARAM_REG = None


# ---- params: (_kit.params.param: KIT_PARAM_<KEY> > setting <key>[.<ctx>] > pin > learned > default; never raises)
def _param_reg():
    global _PARAM_REG
    if _PARAM_REG is None:
        _PARAM_REG = (jsonio.read_json(osp.join(paths.KITLIB, 'bossy', 'params.registry.json'), {}) or {}).get('params') or {}
    return _PARAM_REG


def param_spec(key):
    """Get-KitParamSpec (the fields envy reads: default, how)."""
    r = _param_reg().get(key)
    if r is None:
        return None
    o = {'how': 'quantile', 'spec': str(r)}
    if isinstance(r, str):
        w = r.split()
        o['how'] = w[0]
        for x in w[1:]:
            k, _, v = x.partition('=')
            o[k] = float(v) if re.fullmatch(r'[\d.]+', v or '') else v
    elif isinstance(r, dict):
        o.update(r)
        if r.get('kind') and r.get('kind') != 'learn':
            o['how'] = 'config'
    return o


def param(key, default=None, context=''):
    """Get-KitParam (hot state: <cache>/params-hot.json, the file _kit keeps); a registered default beats the call's (audit P1)."""
    try:
        reg = (param_spec(key) or {}).get('default')
        default = reg if reg is not None else default
        ev = os.environ.get('KIT_PARAM_' + re.sub(r'\W', '_', key).upper())
        if ev:
            return float(ev)
        for p in [key] + ([f'{key}.{context}'] if context else []):
            c = config.setting(p, None)
            if c is not None and not isinstance(c, (dict, list)):
                return c
        hot = jsonio.read_json(osp.join(paths.kit_path('cache'), 'params-hot.json'), {}) or {}
        pins = hot.get('pins') or {}
        pn = pins.get(f'{key}|{context}') or pins.get(f'{key}|')
        if pn is not None:
            return pn.get('value') if isinstance(pn, dict) else pn
        e = ((hot.get('byKey') or {}).get(key) or {}).get(context or '_') or {}
        if e.get('value') is not None and str(config.setting('params.learning', 'on')) == 'on':
            return float(e['value'])
        return default
    except Exception:
        return default


# ---- lanes: lib/wt_pool.py names, from the crafty port (one copy)
from crafty.lib.wt_pool import BIRDS, bird_name, lane_branch, lane_map, lane_row, lane_slug, pool_label  # noqa: E402,F401


def lane_ids():
    return str(config.setting('localEnv.laneIds', '') or '')


def lane_worktree(lane, checkout, old=False, new=False):
    """Get-KitLaneWorktree: <worktreeRoot>/lane-<slug>-<repo leaf>; an older scheme's path while it still serves."""
    rt = config.conf().worktree_roots[0]
    lf = osp.basename(str(checkout).rstrip('\\/'))
    nw = osp.join(rt, f'lane-{lane_slug(lane)}-{lf}')
    lr = lane_row(lane)
    ow = osp.join(rt, f"lane-{lr['bird']}-{lf}" if lr else f'localenv-{lane}-{lf}')
    if new:
        return nw
    return ow if old or (not osp.exists(nw) and osp.exists(osp.join(ow, '.git'))) else nw


# ---- files and logs: files and logs
def read_json_files(d, pattern='*.json', max_age_hours=0):
    """Read-KitJsonFiles: every JSON object of a folder (broken files skipped)."""
    if not d or not osp.isdir(d):
        return []
    out, old = [], datetime.datetime.now().timestamp() - max_age_hours * 3600
    for f in sorted(glob.glob(osp.join(d, pattern))):
        if not osp.isfile(f) or (max_age_hours and osp.getmtime(f) <= old):
            continue
        o = jsonio.read_json(f)
        if isinstance(o, dict):
            out.append(o)
    return out


def lease_log(event, kind, name, lease=None, reason=''):
    """Write-KitLeaseLog: leases.jsonl acquire / release / reclaim rows (newest half kept past 1 MB); never raises."""
    lease = lease or {}
    reason = reason or os.environ.get('KIT_LEASE_REASON', '')
    if event == 'release' and reason.startswith('reclaim'):
        event = 'reclaim'
    f = {'kind': kind, 'name': name, 'branch': str(lease.get('branch') or ''), 'agent': str(lease.get('agent') or ''),
         'session': str(lease.get('session') or ''), 'holder': str(lease.get('holder') or ''), 'run': str(lease.get('run') or ''),
         'since': str(lease.get('at') or lease.get('since') or ''), 'seen': str(lease.get('seen') or ''), 'reason': reason,
         'by': (log.CALL.get('who') or {}).get('agent') or os.environ.get('KIT_AGENT', '')}
    log.write_log('leases', event, {k: v for k, v in f.items() if v})
    try:
        lf = log.log_file('leases')
        if osp.getsize(lf) > 1 << 20:
            with jsonio.locked(lf):
                with open(lf, encoding='utf-8') as fh:
                    ls = fh.read().splitlines()
                jsonio.write_atomic(lf, '\n'.join(ls[-(len(ls) // 2):]) + '\n')
    except Exception:
        pass


# ---- leases: (_kit L532-611; core's _kit.leases takes over: board msg sent with these signatures)
def _ago_min(at):
    try:
        t = datetime.datetime.fromisoformat(str(at).replace('Z', '+00:00'))
        t = t if t.tzinfo else t.astimezone()
        return (datetime.datetime.now(datetime.timezone.utc) - t).total_seconds() / 60
    except (TypeError, ValueError):
        return None


ago_min = _ago_min   # minutes since an ISO stamp (None when unparsable)


def new_kit_lease(agent, session='', owner_minutes=0, process_id=0):
    """New-KitLease -> {agent, session, at, holderPid, holderStart[, run][, owner, until][, pid, pidStart]}."""
    from _kit import proc
    l = {'agent': agent, 'session': session, 'at': paths.kit_stamp(), **proc.holder()}
    rn = (log.CALL.get('who') or {}).get('run') or os.environ.get('KIT_RUN', '')
    if rn:
        l['run'] = rn
    if owner_minutes:
        l['owner'] = True
        l['until'] = paths.kit_stamp('stored', datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=owner_minutes))
    if process_id:
        l['pid'], l['pidStart'] = process_id, proc.pid_start(process_id)
    return l


def agent_busy(agent):
    """Test-KitAgentBusy: a gated build / test or a browser session of the agent runs."""
    from _kit import proc
    if not agent:
        return False
    gl = paths.kit_path('build-gate')
    rows = read_json_files(gl) + read_json_files(osp.join(gl, 'queue'))
    if any(str(r.get('owner')) == agent and proc.pid_alive(r.get('pid'), r.get('start')) for r in rows):
        return True
    return any(proc.pid_alive(r.get('pid'), r.get('start')) for r in read_json_files(osp.join(paths.kit_path('agents'), agent), 'busy-*.json'))


def kit_live(l):
    """Test-KitLive (stand-in: transcript activity read as the board entry's file time)."""
    from _kit import proc
    a = str(l.get('agent') or '')
    bm = float(param('idle.beatMinutes') or 20)
    if l.get('owner') or (l.get('until') and not a and not l.get('holderPid')):
        m = _ago_min(l.get('until'))
        return m is not None and m < 0
    if l.get('pid') and proc.pid_alive(l['pid'], l.get('pidStart')):
        return True
    gl = paths.kit_path('build-gate')
    if a and any(r.get('owner') == a and proc.pid_alive(r.get('pid'), r.get('start')) for r in read_json_files(gl)):
        return True
    bd = paths.kit_path('board')
    rows = []
    for f in glob.glob(osp.join(bd, '*.json')):
        b = jsonio.read_json(f)
        if not isinstance(b, dict):
            continue
        hit = b.get('session') == l['session'] if l.get('session') else ((b.get('agent') and (b.get('agent') in (a, l.get('holder')) or (a and str(b.get('agent')).startswith(a + '@'))))
                                                                          or (l.get('holder') and b.get('session') == l.get('holder')))
        if hit:
            rows.append((b, (datetime.datetime.now().timestamp() - osp.getmtime(f)) / 60))
    if any(b.get('status') != 'left' and (age < bm or (b.get('pid') and proc.pid_alive(b['pid'], b.get('pidStart')))) for b, age in rows):
        return True
    if l.get('session'):
        return False
    if rows and not any(b.get('status') != 'left' and age < 3 * bm for b, age in rows):
        return False
    return bool(l.get('holderPid')) and proc.pid_alive(l['holderPid'], l.get('holderStart'))


def update_kit_lease(l):
    """Update-KitLease: True while the holder lives (seen stamped once a minute); dead: the grace runs, False past it."""
    now = paths.kit_stamp()
    if kit_live(l):
        if not l.get('seen') or (_ago_min(l['seen']) or 0) >= 1:
            l['seen'] = now
        if l.get('graceLeft') is not None:
            l['graceLeft'] = l['graceMin'] = l['released'] = None
        return True
    if l.get('owner') or (l.get('until') and not l.get('agent') and not l.get('holderPid')):
        return False
    if not l.get('seen'):
        l['seen'] = now
    if l.get('graceMin') is None:
        l['graceMin'] = float(param('idle.graceMinutes', 10) or 10)
    left = float(l['graceMin']) - (_ago_min(l['seen']) or 0)
    l['graceLeft'] = max(0, int(-(-left // 1)))
    if left <= 0 and l.get('agent') and not l.get('released'):
        l['released'] = True
    return left > 0


def compress(o):
    """ConvertTo-Json -Compress (one line)."""
    return json.dumps(o, ensure_ascii=False, separators=(',', ':'), default=str)


def warn(msg):
    """Write-Warning: 'WARNING: <msg>' on stderr."""
    import sys
    print(f'WARNING: {msg}', file=sys.stderr)
