"""Session history (owner 2026-12-04): per Claude Code session of this kit's project folders, active time, resumes, turns, tokens,
compactions, agents spawned, tool calls and cost, read from its transcript for the dashboard's folded Sessions > History block.
Heavy tier only (write_supervise_html); incremental: a per-transcript cache keyed by size + mtime, only new whole lines parsed.
No message bodies kept: titles (the transcript's ai-title, else the first owner prompt) cut to 80 chars.
Usage: from bossy.lib import session_history as sh; sh.history(now[, dirs, starts]) -> {at, days, sessions, totals}
Exit codes: none (library).
Sections: L14 parse · L179 rows"""
import datetime, glob, json, os, re
import os.path as osp

from _kit import jsonio, paths
from bossy.lib.util import fparam, parse_at

# ---- parse: transcript lines -> one session record
V = 1   # cache record version: a change re-reads every transcript
_TS = re.compile(r'"timestamp":"([^"]+)"')
_VER = re.compile(r'"version":"([^"]+)"')
_TOOL = re.compile(r'"type":"tool_use","id":"[^"]*","name":"([^"]+)"')
_MID = re.compile(r'"id":"(msg_[^"]+)"')
_MODEL = re.compile(r'"model":"([^"]+)"')
_TITLE = re.compile(r'"aiTitle":"((?:[^"\\]|\\.)*)"')
_NUM = [re.compile(rf'"{k}":(\d+)') for k in ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens', 'ephemeral_1h_input_tokens')]
SWEEP_BYTES = 64 * 2 ** 20   # parse budget per sweep: a huge first read spreads over sweeps


def _enc(p):
    return re.sub(r'[^A-Za-z0-9]', '-', osp.abspath(p).rstrip('\\/'))


def project_dirs(root=None):
    """This kit's transcript folders: the kit's own and its workspace's (the folder Claude Code started in); never agent scratch dirs."""
    base = root or osp.join(osp.expanduser('~'), '.claude', 'projects')
    names = {_enc(paths.KIT_DIR), _enc(osp.dirname(paths.KIT_DIR.rstrip('\\/')))}
    try:   # the transcript adapter's root (config: claude project dir) names the session folder from any worktree too
        from bossy.lib import usage
        tr = usage.transcript_root()
        if tr:
            names.add(osp.basename(tr.rstrip('\\/')))
    except Exception:
        pass
    return [osp.join(base, n) for n in sorted(names) if osp.isdir(osp.join(base, n))]


def _new():
    return {'v': V, 'off': 0, 'size': 0, 'mt': 0.0, 'ai': '', 'fp': '', 'ver': '', 'lt': 0.0, 'st': 0.0, 'long': 0.0, 'act': 0.0,
            'turns': 0, 'comp': 0, 'agents': 0, 'tools': {}, 'tok': {}, 'lastId': '', 'lastU': [0] * 5, 'segs': [], 'd': {}, 'h': {}}


def _day(t):
    return datetime.datetime.fromtimestamp(t).strftime('%Y-%m-%d')


def _prompt(ln):
    """The first owner prompt's first 80 chars (no tags, no body kept beyond the title)."""
    try:
        c = (json.loads(ln).get('message') or {}).get('content')
    except ValueError:
        return ''
    if isinstance(c, list):
        c = ' '.join(x.get('text') or '' for x in c if isinstance(x, dict) and x.get('type') == 'text')
    s = re.sub(r'\s+', ' ', str(c or '')).strip()
    return '' if not s or s.startswith('<') else s[:80]


def _line(rec, ln, gap):
    if '"type":"ai-title"' in ln:
        m = _TITLE.search(ln)
        if m:
            try:
                rec['ai'] = json.loads(f'"{m.group(1)}"')[:80]
            except ValueError:
                pass
        return
    m = _TS.search(ln)
    is_a, is_u = '"type":"assistant"' in ln, '"type":"user"' in ln
    if not m or not (is_a or is_u):
        return
    at = parse_at(m.group(1))
    if not at:
        return
    t, dk = at.timestamp(), _day(at.timestamp())
    day = rec['d'].setdefault(dk, [0.0, 0, 0])   # [active s, tokens, turns]
    vm = _VER.search(ln)
    if not rec['segs'] or (vm and rec['ver'] and vm.group(1) != rec['ver']):   # a new CLI process (version change) = a resume
        rec['segs'].append([t, t])
    rec['segs'][-1][1] = max(rec['segs'][-1][1], t)
    if vm:
        rec['ver'] = vm.group(1)
    dt = t - rec['lt'] if rec['lt'] else -1
    if 0 < dt <= gap:   # active: gaps over idle.beatMinutes are not counted
        rec['act'] += dt
        day[0] += dt
        hk = datetime.datetime.fromtimestamp(t).strftime('%Y-%m-%d %H')
        rec['h'][hk] = rec['h'].get(hk, 0.0) + dt
        rec['long'] = max(rec['long'], t - rec['st'])
    elif dt < 0 or dt > gap:
        rec['st'] = t
    rec['lt'] = max(rec['lt'], t)
    if is_u:
        if '"isCompactSummary":true' in ln:
            rec['comp'] += 1
        elif '"tool_result"' not in ln and '"isMeta":true' not in ln:
            rec['turns'] += 1
            day[2] += 1
            if not rec['fp']:
                rec['fp'] = _prompt(ln)
        return
    for name in _TOOL.findall(ln):
        rec['tools'][name] = rec['tools'].get(name, 0) + 1
        rec['agents'] += name in ('Agent', 'Task')
    if '"usage"' not in ln:
        return
    mm, md = _MID.search(ln), _MODEL.search(ln)
    mid = mm.group(1) if mm else ''
    model = md.group(1) if md and md.group(1) != '<synthetic>' else (rec.get('model') or '')
    rec['model'] = model
    uu = [int(x.group(1)) if (x := rx.search(ln)) else 0 for rx in _NUM]
    prev = rec['lastU'] if mid and mid == rec['lastId'] else [0] * 5   # one message streams over lines: count its last usage once
    dv = [uu[i] - prev[i] for i in range(5)]
    tv = rec['tok'].setdefault(model, [0] * 5)
    for i in range(5):
        tv[i] += dv[i]
    day[1] += sum(dv[:4])
    rec['lastId'], rec['lastU'] = mid, uu


def scan_file(path, rec, left, gap):
    """One transcript: rec advanced over its new whole lines; unchanged size + mtime: no read. left = [bytes] (shared budget)."""
    try:
        size, mt = osp.getsize(path), osp.getmtime(path)
    except OSError:
        return rec
    if not rec or rec.get('v') != V or rec.get('off', 0) > size:
        rec = _new()
    if rec['size'] == size and rec['mt'] == mt and rec['off'] == size:
        return rec
    n = int(min(size - rec['off'], max(0, left[0])))
    if n > 0:
        with open(path, 'rb') as fh:
            fh.seek(rec['off'])
            b = fh.read(n)
        end = b.rfind(b'\n')
        if end >= 0:
            left[0] -= end + 1
            rec['off'] += end + 1
            for ln in b[:end].decode('utf-8', 'replace').split('\n'):
                _line(rec, ln, gap)
    rec['size'], rec['mt'] = size, mt
    cut = _day(datetime.datetime.now().timestamp() - 15 * 86400)
    rec['d'] = {k: v for k, v in rec['d'].items() if k >= cut}
    rec['h'] = {k: v for k, v in rec['h'].items() if k >= _day(datetime.datetime.now().timestamp() - 2 * 86400)}
    return rec


def _split(segs, s):
    """A recorded process start (live-sessions holderStart) inside a stretch splits it: one more resume."""
    for i, (a, b) in enumerate(segs):
        if a + 60 < s <= b:
            segs[i:i + 1] = [[a, s], [s, b]]
            return


def _cost(tok):
    from bossy.lib import usage
    c, unpriced = 0.0, False
    for model, v in tok.items():
        x = usage.usage_cost(v, model)
        if x is None:
            unpriced = unpriced or any(v)
        else:
            c += x
    return None if unpriced and not c else round(c, 2)


def _iso(t):
    return datetime.datetime.fromtimestamp(t).astimezone().isoformat(timespec='seconds')


# ---- rows: session summaries and the history the page reads
def summary(sid, rec, folder='', starts=()):
    """One session row of the page (numbers only, the title)."""
    segs = [list(x) for x in rec['segs']]
    for s in starts or ():
        _split(segs, s)
    tok = [sum(v[i] for v in rec['tok'].values()) for i in range(5)]
    turns = rec['turns']
    tools = sorted(rec['tools'].items(), key=lambda kv: -kv[1])
    return {'id': sid, 'title': rec['ai'] or rec['fp'] or sid[:8], 'dir': folder, 'resumes': max(0, len(segs) - 1),
            'active': round(rec['act']), 'longest': round(rec['long']), 'turns': turns,
            'perTurn': round(rec['act'] / turns) if turns else None,
            'tok': {'out': tok[1], 'in': tok[0], 'cr': tok[2], 'cw': tok[3]}, 'perTurnTok': round(sum(tok[:4]) / turns) if turns else None,
            'compactions': rec['comp'], 'agents': rec['agents'], 'tools': sum(rec['tools'].values()), 'top': [list(x) for x in tools[:3]],
            'first': _iso(segs[0][0]) if segs else '', 'last': _iso(rec['lt']) if rec['lt'] else '', 'cost': _cost(rec['tok']),
            'segs': [[_iso(a), _iso(b), round(b - a)] for a, b in segs],
            'days': {k: [round(v[0] / 60, 1), v[1], v[2]] for k, v in rec['d'].items()},
            'hours': {k: round(v / 60, 1) for k, v in rec['h'].items()}, 'partial': rec['off'] < rec['size']}


def history(now=None, dirs=None, starts=None, cache_file=None, days=14, budget=SWEEP_BYTES):
    """The page data: sessions active in the last `days` days (newest first), the day keys, totals. starts: {session id: [epoch s]}."""
    now = now or datetime.datetime.now().astimezone()
    cf = cache_file or osp.join(paths.kit_path('cache', create=True), 'session-history.json')
    cache = jsonio.read_json(cf, {}) or {}
    cache = cache if isinstance(cache, dict) else {}
    gap = fparam('idle.beatMinutes') * 60
    files = [f for d in (project_dirs() if dirs is None else dirs) for f in glob.glob(osp.join(glob.escape(d), '*.jsonl'))]
    cut = now.timestamp() - days * 86400
    files = [f for f in files if osp.getmtime(f) >= cut]
    files.sort(key=lambda f: osp.getsize(f) - int((cache.get(f) or {}).get('off') or 0))   # least unread first: one huge file never starves the rest
    left, out, keep = [budget], [], {}
    for f in files:
        rec = scan_file(f, cache.get(f), left, gap)
        keep[f] = rec
        if rec['lt'] >= cut and rec['act'] >= 60:   # under a minute active (one-shot headless calls): noise, not a session
            sid = osp.splitext(osp.basename(f))[0]
            out.append(summary(sid, rec, osp.basename(osp.dirname(f)), (starts or {}).get(sid)))
    jsonio.write_atomic(cf, json.dumps(keep, separators=(',', ':')))
    out.sort(key=lambda s: s['last'], reverse=True)
    dk = [(now - datetime.timedelta(days=i)).strftime('%Y-%m-%d') for i in range(days - 1, -1, -1)]
    tot = {k: sum(s[k] for s in out) for k in ('resumes', 'active', 'turns', 'compactions', 'agents', 'tools')}
    tot.update({k: sum(s['tok'][k] for s in out) for k in ('out', 'in', 'cr', 'cw')})
    tot['cost'] = round(sum(s['cost'] or 0 for s in out), 2)
    return {'at': now.isoformat(timespec='seconds'), 'days': dk, 'sessions': out, 'totals': tot}
