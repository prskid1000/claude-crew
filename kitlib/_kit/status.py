"""Status rows: one per agent and workflow run, from files only; no LLM, no network: bossy status /
supervise / board. Transcript adapters: vendors/transcript_claude.py, vendors/transcript_none.py (adapters.load imports them;
transcript_tail here is their reader). Times are naive local datetimes.
Workflow folders are path strings. Each def names its old function.
Sections: L19-51 times · L54-168 workflows · L171-272 files · L275-413 transcripts · L416-518 cells
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import contextlib, datetime, fnmatch, glob, json, os, re, time
import os.path as osp

from . import adapters, clock, paths
from .jsonio import read_json, read_text, write_atomic
from .markdown import s_
from .os_ import memo

_JSON_MEMO = None   # on during one sweep (sweep_memo)
_LIVE = {}          # _live_cached: 15 s per key


# ---- times: datetime reads
def _dt(v):
    """[datetime]$v as a naive local datetime; None when empty or unreadable."""
    if isinstance(v, (int, float)):
        return datetime.datetime.fromtimestamp(v)
    return clock.parse(v, naive=True)


def _now(now=None):
    return _dt(now) or clock.now(naive=True)


def _ctime(p):
    try:
        return datetime.datetime.fromtimestamp(os.stat(p).st_birthtime if hasattr(os.stat_result, 'st_birthtime') else osp.getctime(p))
    except OSError:
        return None


def _mtime(p):
    try:
        return datetime.datetime.fromtimestamp(osp.getmtime(p))
    except OSError:
        return None


def _live_cached(k, fn):
    return memo(_LIVE, k, 15, fn, keep_none=True)


def _stuck_min():
    from .params import param
    return float(param('supervise.stuckMinutes'))


# ---- workflows: runs under <Claude project dir>/<session>/subagents/workflows/<run>
def workflow_dirs(session=''):
    """List active or historical workflow run folders (filtered by session when given)."""
    r = adapters.invoke('transcript', 'claude', 'root') or {}
    out = []
    for root in [r.get('dir')] if r.get('dir') else []:
        for s in sorted(os.listdir(root), key=str.lower) if osp.isdir(root) else []:
            if osp.isdir(osp.join(root, s)) and (not session or s.lower() == session.lower()):
                w = osp.join(root, s, 'subagents', 'workflows')
                out += [osp.join(w, x) for x in (sorted(os.listdir(w), key=str.lower) if osp.isdir(w) else []) if osp.isdir(osp.join(w, x))]
    return out


def workflow_records(d, events=None, launches=None):
    """Match launch records by run ID or workflow folder (including RECORDED fnv entries within 30 min of creation)."""
    name, launches = osp.basename(str(d)).lower(), launches or []
    out = [l for l in launches if s_(l.get('runId')).lower() == name or (l.get('wfDir') and osp.basename(str(l['wfDir'])).lower() == name)]
    m = next((x for x in (re.search(r'RECORDED (\S+) (\S+) \(fnv (\w+)\)', s_((e.get('result') or {}).get('output')))
                          for e in events or [] if e.get('type') == 'result') if x), None)
    if m:
        c = _ctime(d)
        for l in launches:
            at = _dt(l.get('at'))
            if (s_(l.get('fnv')).lower() == m.group(3).lower() and s_(l.get('run')).lower() == m.group(2).lower()
                    and osp.basename(s_(l.get('script'))).lower() == m.group(1).lower() and at and c and abs((at - c).total_seconds()) / 60 <= 30):
                out.append(l)
                break
    return out


def _run_live(d, records):
    """Return True if workflow run has an active holder or recent activity within stuckMinutes."""
    from .leases import holder_alive
    if any(r and holder_alive(r) is True for r in records or []):
        return True
    q = time.time() - 60 * _stuck_min()
    return bool(d) and any(osp.getmtime(f) > q for f in glob.glob(osp.join(glob.escape(str(d)), '*.jsonl')))


def workflow_stop(d, records=None):
    """Determine workflow stop state ('completed', 'session gone', or None if still open)."""
    from .leases import holder_alive
    records = records or []
    if any(r.get('completed') for r in records):
        return 'completed'
    if _run_live(d, records):
        return None
    h = [r for r in records if r.get('holderPid')]
    if h:
        return None if any(holder_alive(r) is not False for r in h) else 'session gone'
    if records:
        return None
    cs, c = claude_starts(), _ctime(d)
    if cs and c and not any(x <= c for x in cs):
        return 'session gone'   # no Claude process found: unknown
    return None


def workflow_last_write(d):
    """Return modification timestamp of newest JSONL write (or directory creation time) in workflow dir."""
    ts = [_mtime(f) for f in glob.glob(osp.join(glob.escape(str(d)), '*.jsonl')) if osp.isfile(f)]
    ts = [t for t in ts if t]
    return max(ts) if ts else _ctime(d)


def recent_workflow_dirs(session='', hours=48, max_=12):
    """Return workflow run folders written within the trailing hours window (newest last)."""
    from .params import num
    cut, slack = _now() - datetime.timedelta(hours=hours), datetime.timedelta(days=num('supervise.workflowDirSlackDays'))
    got = []
    for d in workflow_dirs(session):
        if (_mtime(d) or cut) > cut - slack:   # a folder's mtime lags its newest log append
            lw = workflow_last_write(d)
            if lw and lw > cut:
                got.append((lw, d))
    return [d for _, d in sorted(got, key=lambda x: x[0])][-max_:] if max_ > 0 else []


def _open_steps(events, records=None):
    ev = events or []
    return running_steps([e for e in ev if e.get('type') == 'started'], [e.get('agentId') for e in ev if e.get('type') == 'result'], records)


def run_state(d, records=None, events=None, now=None):
    """Classify workflow run state: ended | paused | stopped | running | stuck | stale."""
    ev, records, now = events or [], records or [], _now(now)
    if any(e.get('type') in ('finished', 'completed', 'done') for e in ev) or any(r.get('completed') for r in records):
        return 'ended'
    if any(r.get('paused') for r in records):
        return 'paused'
    if workflow_stop(d, records):
        return 'stopped'
    lw = workflow_last_write(d)
    q, sm = ((now - lw).total_seconds() / 60 if lw else float('inf')), _stuck_min()
    op = len(_open_steps(ev, records))
    st = [e for e in ev if e.get('type') == 'started']
    if not op and ev and ev[-1].get('type') == 'result' and st and s_(st[-1].get('phase')).lower() == 'learn':
        return 'ended'   # the harness writes no end event: Learn is the last phase
    return 'running' if q < sm else 'stuck' if op and q < 3 * sm else 'stale'


def run_closeable(d, records=None, events=None, now=None):
    """Return True if stale run can be safely closed (no open step/live session or quiet 6x stuckMinutes)."""
    from .leases import holder_alive
    now = _now(now)
    if run_state(d, records, events, now) != 'stale' or _open_steps(events, records):
        return False
    lw = workflow_last_write(d)
    return not any(r and holder_alive(r) is True for r in records or []) or (lw is not None and (now - lw).total_seconds() / 60 >= 6 * _stuck_min())


def claude_starts():
    """Collect start timestamps of running `claude*` processes."""
    from .os_ import proc_starts
    return [datetime.datetime.fromtimestamp(t) for t, name in proc_starts().values() if name.lower().startswith('claude') and t > 0]


# ---- files: JSON folders, sweep memo, journals
def read_json_files(d, filter_='*.json', max_age_hours=0):
    """each file's JSON (a broken one skipped) with 'file' = its path; max_age_hours: written within it.
    During a sweep (sweep_memo) a file is parsed again only when its time or size changed; callers get copies."""
    if not d or not osp.isdir(d):
        return []
    mk = f"{d}|{filter_}{f'|{max_age_hours}' if max_age_hours else ''}"
    was = _JSON_MEMO.get(mk) if _JSON_MEMO is not None else None
    now = {} if _JSON_MEMO is not None else None
    old = time.time() - max_age_hours * 3600 if max_age_hours else None
    out = []
    try:
        with os.scandir(d) as es:   # the listing holds each time and size on Windows: no call per file (the board: 2,500 rows)
            names = sorted(es, key=lambda e: e.name.lower())
    except FileNotFoundError:   # removed since the check; an unreadable folder raises
        return []
    for e in names:
        f = osp.join(d, e.name)
        try:
            if not fnmatch.fnmatch(e.name.lower(), filter_.lower()) or not e.is_file():
                continue
            st = e.stat()
        except OSError:   # removed since the listing (a gate ticket, a board row)
            continue
        if old is not None and st.st_mtime <= old:
            continue
        m = was.get(f) if was else None
        if not (m and m['t'] == st.st_mtime_ns and m['n'] == st.st_size):
            try:
                o = json.loads((read_text(f) or '').strip() or 'null')
            except ValueError:
                continue
            if not o and not isinstance(o, dict):
                continue
            if isinstance(o, dict):
                o['file'] = f
            m = {'t': st.st_mtime_ns, 'n': st.st_size, 'o': o}
        if now is not None:
            now[f] = m
            out.append(dict(m['o']) if isinstance(m['o'], dict) else list(m['o']) if isinstance(m['o'], list) else m['o'])
        else:
            out.append(m['o'])
    if _JSON_MEMO is not None:
        _JSON_MEMO[mk] = now   # only this listing's files: deleted ones drop out
    return out


def sweep_memo():
    """Start memoizing parsed JSON files and the process snapshot (os_.PROC_MEMO) for one supervise sweep; end_sweep_memo() ends it."""
    global _JSON_MEMO
    from . import os_
    _JSON_MEMO = {}
    os_.PROC_MEMO = {}


def end_sweep_memo():
    """Clear per-sweep JSON and process snapshot caches so state never carries across sweeps."""
    global _JSON_MEMO
    from . import os_
    _JSON_MEMO = None
    os_.PROC_MEMO = None


RETRY_RX = r'~retry\d+$|-retry(?=:|$)|@redo\d*$'   # a step's later attempt: verify:T1~retry2, close-retry:T1, ship:A1@redo2


def journal_running(started, done_ids):
    """Get-JournalRunning: started steps with no result and no later start of the same item or label (a retry is the same step)."""
    done = {s_(x).lower() for x in done_ids or []}
    base = lambda l: re.sub(RETRY_RX, '', s_(l))

    def item(label):
        return base(label).split(':', 1)[-1].split('@')[0].lower()
    last_done, last_start = {}, {}
    for i, s in enumerate(started or []):
        if s_(s.get('agentId')).lower() in done:
            last_done[item(s.get('label'))] = i
        last_start[base(s.get('label')).lower()] = i
    return [s for i, s in enumerate(started or []) if s_(s.get('agentId')).lower() not in done and not (last_done.get(item(s.get('label')), -1) > i)
            and last_start.get(base(s.get('label')).lower()) == i]


def step_mark(records, step, d=''):
    """The coordinator's mark on an open step (board leave -Run -Agent <step> -Status stopped | parked): {state, at, why}
    from the run's launch records, else None. The mark names the step's agentId: a later start of the label is a new attempt."""
    for r in records or []:
        m = (r.get('stepMarks') or {}).get(s_(step.get('label'))) if isinstance(r.get('stepMarks'), dict) else None
        if isinstance(m, dict) and s_(m.get('agentId')) == s_(step.get('agentId')):
            return m
    return None


def running_steps(started, done_ids, records=None):
    """journal_running without the steps the coordinator stopped (step_mark state 'stopped')."""
    return [s for s in journal_running(started, done_ids) if (step_mark(records, s) or {}).get('state') != 'stopped']


def label_names(l):
    """LabelNames: a workflow label -> the board names its agent may use (X1, X1-review, review-X1)."""
    p = s_(l).split(':')
    n = p[-1].split('@')[0]
    return [n] + ([f'{n}-{p[0]}', f'{p[0]}-{n}'] if len(p) > 1 else [])


# ---- transcripts: tails, liveness (adapters: vendors/transcript_*.py)
def transcript_tail(file, want, each=None):
    """the last 512 KB, newest line first; each(o, s) returns True when done -> s (None: no file)."""
    if not file or not osp.isfile(file):
        return None
    fp = osp.abspath(file)
    size = osp.getsize(fp)
    with open(fp, 'rb') as fh:
        n = min(size, 512 * 1024)
        fh.seek(size - n)
        raw = fh.read(n).decode('utf-8', errors='replace')
    s = {'file': fp, 'at': _mtime(fp), 'tool': '', 'what': '', 'say': '', 'ended': None, 'killed': False, 'version': '', 'outs': [], 'raw': raw}
    lines = re.split(r'\r?\n', raw)[1 if n < size else 0:]   # the first line of a cut tail is partial
    for line in reversed(lines):
        if not re.search(want, line, re.I):
            continue
        try:
            o = json.loads(line)
        except ValueError:
            o = None
        if o and each and each(o, s):
            break
    return s


def session_start_text(text, hook=None, context=''):
    """SessionStart hook JSON (additionalContext; systemMessage = text); context first; None when empty."""
    al = '\n\n'.join(x for x in (context, text) if x)
    if not al:
        return None
    o = {'hookSpecificOutput': {'hookEventName': 'SessionStart', 'additionalContext': al}}
    if text:
        o['systemMessage'] = text
    return json.dumps(o, ensure_ascii=False, separators=(',', ':'))


def transcript_kind(tool):
    """Resolve transcript parser adapter kind (defaulting to 'claude' unless unset/custom)."""
    return 'claude' if not tool else tool if adapters.load('transcript', tool) else 'none'


_TAILS = {'cache': None, 'dirty': False}   # transcript-tails: a claude transcript's parsed tail by size + write time


def tail_cached(kind, f):
    """The transcript adapter's last-state dict of file f (claude: cached per size + write time), or None."""
    if kind != 'claude' or not f:
        return adapters.invoke('transcript', kind, 'last', {'file': f}) if f else None
    if _TAILS['cache'] is None:
        c = read_json(paths.kit_path('transcript-tails'))
        _TAILS['cache'] = c if isinstance(c, dict) else {}
    if not osp.isfile(f):
        return None
    full = osp.abspath(f)
    st = os.stat(full)
    sig = f'{st.st_size}|{int(st.st_mtime * 10 ** 7) + 621355968000000000}'
    c = _TAILS['cache'].get(full)
    if c and str(c.get('sig')) == sig and 'calls' in c:   # a copy from before the key: read again
        s = {'file': full, 'at': datetime.datetime.fromtimestamp(st.st_mtime), 'tool': str(c.get('tool') or ''), 'what': str(c.get('what') or ''),
             'say': str(c.get('say') or ''), 'ended': bool(c.get('ended')), 'killed': bool(c.get('killed')), 'waits': bool(c.get('waits')), 'cut': bool(c.get('cut')), 'calls': list(c['calls'] or []), 'version': str(c.get('version') or ''), 'outs': list(c.get('outs') or [])}
        for o in s['outs']:
            if osp.exists(o) and datetime.datetime.fromtimestamp(osp.getmtime(o)) > s['at']:
                s['at'] = datetime.datetime.fromtimestamp(osp.getmtime(o))
        return s
    s = adapters.invoke('transcript', 'claude', 'last', {'file': f})
    if not s:
        return None
    _TAILS['cache'][full] = {'sig': sig, 'tool': s.get('tool'), 'what': s.get('what'), 'say': s.get('say'), 'ended': bool(s.get('ended')), 'killed': bool(s.get('killed')), 'waits': bool(s.get('waits')), 'cut': bool(s.get('cut')), 'calls': s.get('calls') or [],
                             'version': s.get('version'), 'outs': list(s.get('outs') or []), 'seen': paths.kit_stamp()}
    _TAILS['dirty'] = True
    return s


def save_tail_cache():
    """a day unseen or a gone file dropped; written only when changed."""
    if not _TAILS['dirty'] or _TAILS['cache'] is None:
        return
    old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
    for k in list(_TAILS['cache']):
        seen = clock.parse(_TAILS['cache'][k].get('seen'))
        if not seen or seen < old or not osp.exists(k):
            _TAILS['cache'].pop(k)
    with contextlib.suppress(Exception):
        write_atomic(paths.kit_path('transcript-tails', create=True), json.dumps(_TAILS['cache'], separators=(',', ':')))
        _TAILS['dirty'] = False


def last_activity(tx, entry=None, tool=''):
    """Return newest board heartbeat or transcript/task-output mtime, or None."""
    t = None
    if tx and osp.isfile(tx):
        fp = osp.abspath(tx)
        t = _live_cached(f'tx:{fp}', lambda: tail_cached(transcript_kind(tool), tx))
    ts = [d for d in (_dt(x) for x in ((t or {}).get('at'), (entry or {}).get('beat'))) if d is not None]
    return max(ts) if ts else None


def set_status_state(r, now=None, stuck_min=0):
    """Classify agent row state (STOPPED | FINISHED | WAITING | ACTIVE | STUCK) updating row dict -> row."""
    now, last = _now(now), _dt(r.get('last'))
    s = ('STOPPED' if r.get('stopped') else 'FINISHED' if r.get('done') else 'WAITING' if r.get('wait')
         else 'ACTIVE' if last and (now - last).total_seconds() / 60 < stuck_min else 'STUCK')
    rc = 'bossy.py start -List' + (f" -Run {r['run']}" if r.get('run') else '')
    r['state'] = s
    r['since'] = {'ACTIVE': r.get('started'), 'WAITING': r.get('waitAt'), 'STUCK': r.get('last')}.get(s, r.get('ended'))
    r['next'] = {'WAITING': r.get('waitNext'), 'STUCK': f'read its transcript tail; {rc}', 'STOPPED': rc}.get(s, r.get('next'))
    return r


def live_transcripts(now=None, minutes=0, kind='claude'):
    """Find agent transcript files updated within minutes (session-folder scan cached 60 s)."""
    from .jsonio import read_json, write_atomic
    from .paths import kit_path, kit_stamp
    now = _now(now)
    r = adapters.invoke('transcript', 'claude' if kind == '*' else kind, 'root')
    if not r or not r.get('dir') or not osp.exists(r['dir']):
        return []
    cf = kit_path('transcript-dirs', create=True)
    c = read_json(cf, {}) or {}
    c = c if isinstance(c, dict) else {}
    hit = c.get(r['dir'])
    at = _dt(hit.get('at')) if isinstance(hit, dict) else None
    if at and 0 <= (_now() - at).total_seconds() < 60:
        dirs = list(hit.get('dirs') or [])
    else:
        dirs = [p for p in glob.glob(osp.join(glob.escape(r['dir']), r.get('sub') or osp.join('*', 'subagents'))) if osp.isdir(p)]
        c[r['dir']] = {'at': kit_stamp(), 'dirs': dirs}
        try:
            write_atomic(cf, json.dumps(c, ensure_ascii=False, separators=(',', ':')))
        except OSError:
            pass
    cut = (now - datetime.timedelta(minutes=minutes)).timestamp()
    out = []
    for sd in dirs:
        for n in sorted(os.listdir(sd), key=str.lower) if osp.isdir(sd) else []:
            f = osp.join(sd, n)
            if fnmatch.fnmatch(n.lower(), r.get('filter', '*').lower()) and osp.isfile(f) and osp.getmtime(f) > cut:
                out.append(f)
    return out


# ---- cells: the status table (Claude Code wraps cells only at spaces and draws cards when a word does not fit)
def _to16(s):
    """Astral chars as surrogate pairs: lengths and cuts count UTF-16 units like .NET strings."""
    return ''.join(c if ord(c) < 0x10000 else chr(0xD800 + ((ord(c) - 0x10000) >> 10)) + chr(0xDC00 + ((ord(c) - 0x10000) & 0x3FF)) for c in s)


def _from16(s):
    return s.encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'replace')


def _hi(ch):
    return '\ud800' <= ch <= '\udbff'


def cell(text, max_=12, exact=False):
    """words over max_ chars split at - _ . : , ; / \\ = or camelCase, then hard; pipes escaped."""
    t = re.sub(r'[\r\n]+', ' ', s_(text))
    if not exact:
        t = re.sub(r'\b20\d\d-\d\d-\d\d-(?=\S)', '', re.sub(r'\bwf_([0-9a-f]{8})[0-9a-f-]*', r'\1', t, flags=re.I))
    t = _to16(re.sub(r'(\\*)\|', lambda m: m.group(1) * 2 + '\\|', t))   # escaped before the split; never split inside \|
    out = []
    for w in [x for x in re.split(r'\s+', t) if x]:
        if len(w) <= max_ or re.match(r'^-[A-Za-z]+$', w):   # a split -Parameter is a broken command
            out.append(w)
            continue
        cur = ''
        for p in re.split(r'(?<=[-_.:,;/\\=])(?!\\*\|)(?=.)|(?<=[a-z])(?=[A-Z])', w):
            if cur and len(cur + p) > max_:
                out.append(cur)
                cur = ''
            cur += p
            while len(cur) > max_:
                c = max_
                while c > 1 and cur[c - 1] == '\\' and re.match(r'^\\*\|', cur[c:]):
                    c -= 1
                if c > 1 and _hi(cur[c - 1]):
                    c -= 1   # never half an emoji
                out.append(cur[:c])
                cur = cur[c:]
        if cur:
            out.append(cur)
    return _from16(' '.join(out))


def limit_words(text, max_, tail='…'):
    """at most max_ words; cut: the first max_-1 words + tail."""
    ws = [w for w in re.split(r'\s+', s_(text)) if w]
    return ' '.join(ws) if len(ws) <= max_ else f"{' '.join(ws[:max(0, max_ - 1)])} {tail}"


def limit_cell(text, max_=80):
    """a cell over max_ chars cut at a clause end, else a word + ' …'; a kit script by its name."""
    t = re.sub(r'(?:&\s*|\bpython3?(?:\.exe)?\s+-X\s+utf8\s+)\S*[\\/](\w+\.py)\b', r'\1', re.sub(r'\s+', ' ', s_(text)), flags=re.I).strip()
    t16 = _to16(t)
    if max_ <= 0 or len(t16) <= max_:
        return t
    c = t16[:max_]
    cl = [m for m in re.finditer(r'[;:.](?=\s)|\s\(', c) if m.start() >= 12]
    if cl:
        return _from16(t16[:cl[-1].start()].rstrip())
    c = t16[:max(0, max_ - 2)]
    if c and _hi(c[-1]):
        c = c[:-1]
    sp = c.rfind(' ')
    return f"{_from16(c[:sp if sp > 0 else len(c)].rstrip(' ,;:-'))} …"


def status_table(rows, now=None, versions=None, cap=0):
    """the markdown table, worst states first (lines joined by newline)."""
    out = ['| Agent | Task / run | State | Since | Last progress | Next |', '|---|---|---|---|---|---|']
    out += [f"| {c['agent']} | {c['task']} | {c['state']} | {c['since']} | {c['last']} | {c['next']} |" for c in status_cells(rows, now, cap)]
    if versions:
        out.append(f"transcripts read: {', '.join(sorted(s_(v) for v in versions.values()))}")
    return '\n'.join(out)


def status_cells(rows, now=None, cap=0):
    """Format supervise status table row cells truncated and pipe-escaped per formats/supervise-report.json."""
    now, rows = _now(now), rows or []

    def cut(t):
        return cell(limit_cell(t, cap))

    def hm(t):
        d = _dt(t)
        return d.strftime('%H:%M') if d else '—'
    rank = {'STUCK': 0, 'STOPPED': 1, 'WAITING': 2, 'ACTIVE': 3, 'FINISHED': 4}
    out = []
    for r in sorted(rows, key=lambda r: (rank.get(r.get('state'), -1), s_(r.get('name')).lower())):
        st, last = r.get('state'), _dt(r.get('last'))
        left = r.get('left')
        steps = f" ({left} step{'s' if left != 1 else ''} left)" if left else ''
        sc = (f'ACTIVE{steps}' if st == 'ACTIVE'
              else f"STOPPED: {pz.group(1) or 'by the owner'}" if st == 'WAITING' and (pz := re.match(r'(?:stopped by the owner|owner pause|paused)(?:: )?(.*)', s_(r.get('wait'))))
              else f"WAITING: {s_(r.get('wait'))}" if st == 'WAITING' else f"FINISHED: {s_(r.get('done'))}" if st == 'FINISHED'
              else f"STUCK ({f'{int(round((now - last).total_seconds() / 60))} min' if last else 'no progress seen'})" if st == 'STUCK'
              else f"STOPPED ({s_(r.get('stopped'))})")
        out.append({'agent': cut(r.get('name')), 'task': cut(r.get('task')), 'state': cut(sc), 'since': hm(r.get('since')),
                    'next': cut(r.get('next')) if r.get('next') else '—',
                    'last': hm(r.get('last')) + (' ' + limit_cell(cell(r.get('doing')), cap - 6 if cap else 0) if r.get('doing') else '')})
    if not rows:
        out.append({'agent': '—', 'task': 'nothing running', 'state': '—', 'since': '—', 'last': '—', 'next': '—'})
    return out
