"""kitlog (Protect-KitValue, Get-KitWho, Write-/Read-KitLog): one masked JSON line per event, never raises.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import datetime, json, os, re, time
import os.path as osp

from .paths import MAP, kit_path, kit_stamp

LOG = MAP['log']
_MASKS = [(re.compile(p, re.I), re.sub(r'\$(\d)', r'\\g<\1>', r)) for p, r in LOG['mask']]   # .NET -replace: case-insensitive
CALL = {'script': '', 'verb': '', 'who': None}   # the running verb (cli.run_verb sets it): every line carries script + verb


def mask(v, d=0):
    """Protect-KitValue: secret-named keys -> [redacted], strings through the mask patterns (5 levels)."""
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


def log_file(stream, day=None, create=False):
    """Get-KitLogFile: a durable stream's own file, else <audit>/<yyyy-MM-dd>/<stream>.jsonl."""
    if stream not in LOG['streams']:
        raise KeyError(f'kitlog: unknown stream {stream!r} (kit.example.json _paths.log.streams)')
    if stream in MAP['durable']:
        return kit_path(stream, create)
    p = osp.join(kit_path('audit'), (day or datetime.date.today()).isoformat(), stream + '.jsonl')
    if create:
        os.makedirs(osp.dirname(p), exist_ok=True)
    return p


def who(named=None):
    """Get-KitWho: run / agent / task from the verb's -Run -Agent -Task, else the board entry (-Session, or one claiming -Dir /
    -Worktree), else KIT_AGENT / KIT_RUN."""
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
        d = osp.normcase(osp.abspath(d)).rstrip('\\/')
        for name in os.listdir(bd):
            p = osp.join(bd, name)
            if not name.endswith('.json') or time.time() - osp.getmtime(p) > 86400:
                continue
            try:
                with open(p, encoding='utf-8-sig') as fh:
                    e = json.load(fh)
            except (OSError, ValueError):
                continue
            if e.get('status') != 'left' and any(x and d.startswith(osp.normcase(osp.abspath(x)).rstrip('\\/')) for x in e.get('worktrees') or []):
                b = e
                break
    if b:
        w['agent'] = w['agent'] or str(b.get('agent') or '')
        w['run'] = w['run'] or str(b.get('run') or '')
    w['agent'] = w['agent'] or os.environ.get('KIT_AGENT', '')
    w['run'] = w['run'] or os.environ.get('KIT_RUN', '')
    return w


def write_log(stream, event='', fields=None, who_=None):
    """Write-KitLog: {at, run?, agent?, task?, script, verb, event?, **fields} compact, appended (retried); never raises."""
    try:
        f = mask(fields) if isinstance(fields, dict) else {'data': mask(fields)} if fields else {}   # never a lost line
        w = who_ or CALL.get('who') or who()
        o = {'at': f.get('at') or kit_stamp()}
        o.update({k: w[k] for k in ('run', 'agent', 'task') if w.get(k)})
        o.update(script=CALL.get('script', ''), verb=CALL.get('verb', ''))
        if event:
            o['event'] = event
        o.update(f)
        from .jsonio import json_default
        line = (json.dumps(o, ensure_ascii=False, separators=(',', ':'), default=json_default) + '\n').encode('utf-8')
        p = log_file(stream, create=True)
        for _ in range(40):
            try:
                with open(p, 'ab', buffering=0) as fh:   # one write: concurrent writers never interleave a line
                    fh.write(line)
                break
            except PermissionError:
                time.sleep(0.025)
    except Exception:
        pass


def read_log(streams=None, since=None):
    """Read-KitLog: dicts with 'stream' added, at >= since (default 24 h ago); bad lines skipped."""
    since = since or datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
    if since.tzinfo is None:
        since = since.astimezone()
    for s in streams or LOG['streams']:
        if s in MAP['durable']:
            files = [kit_path(s)]
        else:
            ad = kit_path('audit')
            day = since.astimezone().date().isoformat()
            files = [osp.join(ad, x, s + '.jsonl') for x in sorted(os.listdir(ad)) if x >= day] if osp.isdir(ad) else []
        for f in files:
            if not osp.isfile(f):
                continue
            with open(f, encoding='utf-8', errors='replace') as fh:
                for line in fh:
                    try:
                        o = json.loads(line)
                        at = datetime.datetime.fromisoformat(str(o['at']).replace('Z', '+00:00'))
                    except (ValueError, KeyError, TypeError):
                        continue
                    if (at if at.tzinfo else at.astimezone()) >= since:
                        o['stream'] = s
                        yield o
