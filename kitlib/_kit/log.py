"""kitlog (mask, log_file, who, write_log, read_log, ALL): write/read masked structured JSON lines without raising.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).

Sections: L19-31 mask · L34-43 redact · L46-55 log_file · L58-64 claim_holds · L67-97 who · L100-115 write_log ·
  L121-141 _append_nt · L144-157 append_line · L160-176 read_log"""
import datetime, json, os, re, time
import os.path as osp

from .paths import MAP, kit_path, kit_stamp, main_clone
from .private_files import AWS_ID

LOG = MAP['log']
_MASKS = [(re.compile(p, re.I), re.sub(r'\$(\d)', r'\\g<\1>', r)) for p, r in LOG['mask']]   # .NET -replace: case-insensitive
_MASKS.append((re.compile(rf'\b{AWS_ID}[0-9A-Z]{{12,}}'), '[redacted]'))   # the key alphabet only: ASIA-PACIFIC is a word
CALL = {'script': '', 'verb': '', 'who': None}   # the running verb (cli.run_verb sets it): every line carries script + verb
ALL = datetime.datetime(2000, 1, 1, tzinfo=datetime.timezone.utc)   # read_log since: every row (datetime.min overflows west of UTC)


def mask(v, d=0):
    """Recursively redact secret-named dict keys and apply mask regexes to strings up to depth 5."""
    if isinstance(v, str):
        for rx, r in _MASKS:
            v = rx.sub(r, v)
        return v
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, dict) and d < 5:
        return {str(k): '[redacted]' if re.search(LOG['secretKey'], str(k)) else mask(x, d + 1) for k, x in v.items()}
    if isinstance(v, (list, tuple)) and d < 5:
        return [mask(x, d + 1) for x in v]
    return mask(str(v))


def redact(v):
    """Evidence kept readable: values under secret-named keys and secret-shaped text -> [redacted]; emails, empty values and
    numbers stay (mask, for log lines, hides emails and every value of such a key)."""
    if isinstance(v, dict):
        return {k: '[redacted]' if re.search(LOG['secretKey'], str(k)) and x not in (None, '') else redact(x) for k, x in v.items()}
    if isinstance(v, list):
        return [redact(x) for x in v]
    for rx, r in _MASKS if isinstance(v, str) else ():
        v = rx.sub(r, v) if 'redacted' in r else v
    return v


def log_file(stream, day=None, create=False):
    """Return path to durable log stream file or `<audit>/<yyyy-MM-dd>/<stream>.jsonl`."""
    if stream not in LOG['streams']:
        raise KeyError(f'kitlog: unknown stream {stream!r} (kit.example.json _paths.log.streams)')
    if stream in MAP['durable']:
        return kit_path(stream, create, kit=main_clone() if stream == 'params-changes' else None)   # one log per machine: settings reads the live clone's
    p = osp.join(kit_path('audit'), (day or datetime.date.today()).isoformat(), stream + '.jsonl')
    if create:
        os.makedirs(osp.dirname(p), exist_ok=True)
    return p


def claim_holds(claim, folder):
    """True: folder is at or in the claimed worktree. A relative claim holds nothing (it would be read against this caller's cwd), nor does the
    main checkout or a folder above it: every agent's shell starts there."""
    if not osp.isabs(str(claim or '')) or not folder:
        return False
    c, d, main = (osp.normcase(osp.abspath(str(x))).rstrip('\\/') + os.sep for x in (claim, folder, main_clone()))
    return d.startswith(c) and not main.startswith(c)


def who(named=None):
    """Resolve caller {run, agent, task} metadata from verb flags, board session entry, or KIT_* env vars."""
    n = {str(k).lower(): v for k, v in (named or {}).items()}
    w = {'run': str(n.get('run') or ''), 'agent': str(n.get('agent') or ''), 'task': str(n.get('task') or '')}
    bd, b = kit_path('board'), None
    if n.get('session'):
        try:
            with open(osp.join(bd, f"{n['session']}.json"), encoding='utf-8-sig') as fh:
                b = json.load(fh)
        except (OSError, ValueError):
            b = None
    d = str(n.get('dir') or n.get('worktree') or '')
    if not b and not w['agent'] and d and osp.isdir(bd):
        for name in os.listdir(bd):
            p = osp.join(bd, name)
            if not name.endswith('.json') or time.time() - osp.getmtime(p) > 86400:
                continue
            try:
                with open(p, encoding='utf-8-sig') as fh:
                    e = json.load(fh)
            except (OSError, ValueError):
                continue
            if e.get('status') != 'left' and any(claim_holds(x, d) for x in e.get('worktrees') or []):
                b = e
                break
    if b:
        w['agent'] = w['agent'] or str(b.get('agent') or '')
        w['run'] = w['run'] or str(b.get('run') or '')
    w['agent'] = w['agent'] or os.environ.get('KIT_AGENT', '')
    w['run'] = w['run'] or os.environ.get('KIT_RUN', '')
    return w


def write_log(stream, event='', fields=None, who_=None):
    """{at, run?, agent?, task?, script, verb, event?, **fields} compact, appended (retried); never raises."""
    try:
        f = mask(fields) if isinstance(fields, dict) else {'data': mask(fields)} if fields else {}   # never a lost line
        w = who_ or CALL.get('who') or who()
        o = {'at': f.get('at') or kit_stamp()}
        o.update({k: w[k] for k in ('run', 'agent', 'task') if w.get(k)})
        o.update(script=CALL.get('script', ''), verb=CALL.get('verb', ''))
        if event:
            o['event'] = event
        o.update(f)
        from .jsonio import compact
        line = (compact(o) + '\n').encode('utf-8')
        append_line(log_file(stream, create=True), line)
    except Exception:
        pass


_K32 = []


def _append_nt(p, data):
    """Windows: a handle with append-only access, so the OS puts each write at the end in one step."""
    import ctypes
    from ctypes import wintypes as wt
    if os.name == 'nt' and not _K32:   # other OSes: append_line's O_APPEND branch
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
        k.CreateFileW.restype = wt.HANDLE
        k.WriteFile.argtypes = [wt.HANDLE, ctypes.c_char_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
        k.CloseHandle.argtypes = [wt.HANDLE]
        _K32.append(k)
    k = _K32[0]
    h = k.CreateFileW(p, 0x4, 0x7, None, 4, 0x80, None)   # FILE_APPEND_DATA, share read / write / delete, OPEN_ALWAYS, normal
    if h is None or h == ctypes.c_void_p(-1).value:
        raise PermissionError(ctypes.get_last_error(), 'append open failed', p)
    try:
        n = wt.DWORD()
        if not k.WriteFile(h, data, len(data), ctypes.byref(n), None) or n.value != len(data):
            raise OSError(ctypes.get_last_error(), 'append write failed', p)
    finally:
        k.CloseHandle(h)


def append_line(p, data, tries=40):
    """Append one encoded line whole: concurrent writers never tear it (the C runtime's O_APPEND seeks, then writes: two writers at once
    overwrote each other's line ends, calls.jsonl 2026-12-10); a sharing clash is retried."""
    for i in range(tries):
        try:
            if os.name == 'nt':
                return _append_nt(p, data)
            with open(p, 'ab', buffering=0) as fh:   # POSIX O_APPEND: one write lands whole
                fh.write(data)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.025)


def read_log(streams=None, since=None):
    """dicts with 'stream' added, at >= since (default 24 h ago; ALL: every row); bad lines skipped."""
    from .jsonio import read_jsonl
    since = since or datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
    if since.tzinfo is None:
        since = since.astimezone()
    for s in streams or LOG['streams']:
        if s in MAP['durable']:
            files = [log_file(s)]
        else:
            ad = kit_path('audit')
            day = since.astimezone().date().isoformat()
            files = [osp.join(ad, x, s + '.jsonl') for x in sorted(os.listdir(ad)) if x >= day] if osp.isdir(ad) else []
        for f in files:
            for o in read_jsonl(f, since=since):
                o['stream'] = s
                yield o
