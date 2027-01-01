"""JSON + state io (locked state read/write, atomic writes, JSON lines, and task index updates).
Sections: L10-31 once · L34-302 io · L305-373 state · L376-485 tracking
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import contextlib, json, os, re, sys, time
import os.path as osp

from .locks import locked
from .paths import kit_stamp, task_file

# ---- once: one command that only reads (kitbag.py lint) reads each thing once
_HELD = None   # {key: value} while a held() block runs


@contextlib.contextmanager
def held():
    """In this block once() makes each value one time; its callers share it and never change it. Nothing is kept after the block."""
    global _HELD
    was, _HELD = _HELD, {} if _HELD is None else _HELD
    try:
        yield
    finally:
        _HELD = was


def once(key, make):
    """make(), run once per held() block and key; outside a block: each time."""
    if _HELD is None:
        return make()
    if key not in _HELD:
        _HELD[key] = make()
    return _HELD[key]


# ---- io: text, JSON, JSON lines, atomic writes

def read_text(path):
    """the text, None when missing; a file that is not UTF-8 is read with replacement chars (never raises)."""
    def read(errors='strict'):
        with open(path, encoding='utf-8-sig', errors=errors) as fh:
            return fh.read()
    try:
        return unheld(read, path)
    except UnicodeDecodeError:
        return unheld(lambda: read('replace'), path)
    except (OSError, TypeError):
        return None


def loads_or_text(s):
    """JSON text -> its value; text that is not JSON as given."""
    try:
        return json.loads(s)
    except ValueError:
        return s


def read_json(path, default=None):
    """Any JSON value; default when missing or invalid."""
    t = read_text(path)
    try:
        return default if t is None else json.loads(t)
    except ValueError:
        return default


def json_default(o):
    """JSON of what json cannot write: dates as ISO 8601 (ConvertTo-Json does), sets as lists, the rest as text."""
    import datetime
    if isinstance(o, (datetime.datetime, datetime.date)):
        return o.isoformat()
    if isinstance(o, (set, frozenset, tuple)):
        return list(o)
    return str(o)


def _utf8(text):
    """JSON text with each lone surrogate, which no UTF-8 file holds, as its \\u escape."""
    import re
    return re.sub('[\ud800-\udfff]', lambda m: f'\\u{ord(m[0]):04x}', text)


def dumps(data):
    """The kit's file JSON: indent 2, UTF-8 kept (ConvertTo-Json -Depth 32 layout differs; readers parse, never diff)."""
    return _utf8(json.dumps(data, indent=2, ensure_ascii=False, default=json_default))


def compact(o):
    """One-line JSON (log lines, JSONL rows, page data): no spaces, UTF-8 kept, dates as ISO text."""
    return _utf8(json.dumps(o, ensure_ascii=False, separators=(',', ':'), default=json_default))


def member(d, k, default=None):
    """d[k], the key matched case-insensitively when not exact (a former-shell member lookup); default when d is no dict or has no k."""
    if not isinstance(d, dict):
        return default
    if k in d:
        return d[k]
    return next((v for x, v in d.items() if str(x).lower() == str(k).lower()), default)


def read_jsonl(path, contains=None, since=None):
    """The object rows of a JSON-lines file, streamed (none when missing); a torn, non-JSON or non-object line skipped. contains: only lines
    holding that text (checked before parsing); since: rows whose `at` is at or after it (naive = local time; no readable `at`: skipped)."""
    if since is not None:
        from .clock import parse
        since, raw = parse(since), since
        if since is None:   # an unread since never means every row
            raise ValueError(f'read_jsonl since: no time: {raw!r}')
    try:
        fh = open(path, encoding='utf-8-sig', errors='replace')
    except (OSError, TypeError):
        return
    with fh:
        for line in fh:
            if contains and contains not in line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if isinstance(o, dict) and (since is None or ((at := parse(o.get('at'))) is not None and at >= since)):
                yield o


def write_atomic(path, text, volatile=None):
    """temp + replace in one folder; same text: no write (an old file's time is touched after 5 min);
    volatile=<regex>: only that part changed -> only the file time moves."""
    import re
    p = osp.abspath(path)
    with contextlib.suppress(OSError, ValueError):   # unreadable (not UTF-8): written
        if osp.isfile(p) and osp.getsize(p) < 64 << 20:   # 8 MB let the 9 MB usage.cold.json be rewritten every pass (0.98 GB a day, 2026-12-07)
            with open(p, encoding='utf-8', newline='') as fh:
                old = fh.read()
            if old == text or (volatile and re.sub(volatile, '', old) == re.sub(volatile, '', text)):
                if old != text or time.time() - osp.getmtime(p) > 300:
                    os.utime(p)
                return
    os.makedirs(osp.dirname(p), exist_ok=True)
    tmp = f'{p}.{os.getpid()}.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8', newline='') as fh:
            if os.name != 'nt' and osp.isfile(p):   # a file of logins stays its owner's
                with contextlib.suppress(OSError):
                    os.fchmod(fh.fileno(), os.stat(p).st_mode & 0o777)
            fh.write(text)
    except BaseException:   # a half file never stays: its text may be a login
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise
    for i in range(41):
        try:
            os.replace(tmp, p)
            return
        except OSError as e:
            if getattr(e, 'winerror', None) == 87 or e.errno == 22:   # rename refused by the file system: copy over, not atomic
                import shutil
                try:
                    shutil.copyfile(tmp, p)
                finally:
                    os.remove(tmp)
                return
            if not isinstance(e, PermissionError):
                os.remove(tmp)
                raise
            if i == 40:   # a reader holds it (Windows): retried
                os.remove(tmp)
                raise
            time.sleep(0.05)


def unheld(do, path):
    """do() reads path, tried again for 0.1 s while its replacement is under way (Windows refuses the open for some ms, 73 at most measured); a missing file raises at once."""
    return _unheld(do, 20, 0.005) if not osp.isdir(path) else do()


def _unheld(do, tries=40, gap=0.05):
    """do(), tried again for 2 s while another process holds the file (Windows: a reader, a scanner); a missing file raises at once."""
    for i in range(tries + 1):
        try:
            return do()
        except PermissionError:
            if i == tries:
                raise
            time.sleep(gap)


def _sync(path, how):
    fd = _unheld(lambda: os.open(path, how))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _flushed(path, text):
    """text on the disk at path: temp, flush, rename, flush. A refused rename raises (no copy over: a cut copy is half a file)."""
    tmp = path + '.tmp'   # one name: the caller holds the lock, a cut write's rest is written over
    with open(tmp, 'w', encoding='utf-8', newline='') as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    _unheld(lambda: os.replace(tmp, path))
    _sync(*((path, os.O_RDWR) if os.name == 'nt' else (osp.dirname(path), os.O_RDONLY)))   # the rename: Windows flushes it with the file, POSIX with its folder


def _hashed(data):
    from .paths import hash_text
    return hash_text(json.dumps(data, sort_keys=True, ensure_ascii=False), 'SHA1')


def _safe_one(path):
    """(data, exists) of one safe file; data None when it is missing, cut or changed by hand. One that cannot be opened raises: read as
    missing it would be a first start."""
    def load():
        with open(path, 'rb') as fh:
            return fh.read()
    try:
        o = json.loads(_unheld(load).decode('utf-8'))
    except FileNotFoundError:
        return None, False
    except ValueError:   # not JSON, not UTF-8 or NUL-filled
        return None, True
    h = o.pop('hash', None) if isinstance(o, dict) else None
    return (o if h and h == _hashed(o) else None), True


def read_safe(path):
    """A write_safe file -> (data, state): 'ok' · 'new' no file yet · 'bak' the version before (main missing or broken) · 'lost' broken, no
    copy. A caller never takes 'bak' or 'lost' for a first start. A file that cannot be opened raises."""
    path = osp.abspath(path)
    d, there = _safe_one(path)
    if d is not None:
        return d, 'ok'
    b, copy = _safe_one(path + '.bak')
    return (b, 'bak') if b is not None else (None, 'lost' if there or copy else 'new')


def write_safe(path, data):
    """A dict that must outlive a power cut, with its hash; the version before stays as a flushed copy in <path>.bak. The caller holds
    locked(path); unchanged data: no write. After a cut at any point read_safe gives the old or the new version;
    after an OSError the new one may already be in place: read again before acting."""
    path = osp.abspath(path)
    data = json.loads(dumps({k: v for k, v in data.items() if k != 'hash'}))
    old, state = read_safe(path)
    if state == 'ok' and old == data:
        return
    d = osp.dirname(path)
    if not osp.isdir(d):
        os.makedirs(d, exist_ok=True)
        if os.name != 'nt':   # the new folder's own entry
            _sync(osp.dirname(d), os.O_RDONLY)
    if state == 'ok':   # a broken main never replaces the good copy
        _flushed(path + '.bak', dumps({**old, 'hash': _hashed(old)}))
    _flushed(path, dumps({**data, 'hash': _hashed(data)}))


def rewrite_json(path, data):
    """A hand-kept JSON file (a layer file) rewritten in its own indent (2 when none shows), UTF-8 kept, one closing newline."""
    m = re.search(r'\n( *)"', read_text(path) or '')
    write_atomic(path, json.dumps(data, indent=len(m.group(1)) if m else 2, ensure_ascii=False) + '\n')


_TYPES = {'object': dict, 'array': list, 'string': str, 'boolean': bool, 'number': (int, float), 'integer': int, 'null': type(None)}


def schema_errors(obj, sch, where='$'):
    """Problems of obj against a JSON Schema subset (kit formats, workflow step schemas): type (or a list of types; a bool is no
    number), enum, const, anyOf / oneOf, required, properties, additionalProperties false, items, min / max items, length, pattern."""
    import re
    if not isinstance(sch, dict):
        return []
    ts = sch.get('type')
    ts = ts if isinstance(ts, list) else [ts] if ts else []
    if ts and not any(t in _TYPES and isinstance(obj, _TYPES[t]) and not (t in ('number', 'integer') and isinstance(obj, bool)) for t in ts):
        return [f'{where}: expected {"|".join(map(str, ts))}, got {type(obj).__name__}']
    out = [f'{where}: {json.dumps(obj, ensure_ascii=False)[:60]} not one of {sch["enum"]}'] if 'enum' in sch and obj not in sch['enum'] else []
    if 'const' in sch and obj != sch['const']:
        out.append(f'{where}: not {sch["const"]!r}')
    for k in ('anyOf', 'oneOf'):
        if isinstance(sch.get(k), list) and sch[k] and all(schema_errors(obj, s, where) for s in sch[k]):
            out.append(f'{where}: matches none of {k}')
    if isinstance(obj, dict):
        out += [f'{where}: missing field "{r}"' for r in sch.get('required', []) if r not in obj]
        props = sch.get('properties') or {}
        for key, v in obj.items():
            if key in props:
                out += schema_errors(v, props[key], f'{where}.{key}')
            elif sch.get('additionalProperties') is False:
                out.append(f'{where}: unknown field "{key}"')
    if isinstance(obj, list):
        for i, v in enumerate(obj if isinstance(sch.get('items'), dict) else []):
            out += schema_errors(v, sch['items'], f'{where}[{i}]')
        if len(obj) < sch.get('minItems', 0) or len(obj) > sch.get('maxItems', len(obj)):
            out.append(f'{where}: {len(obj)} items (min {sch.get("minItems", 0)}, max {sch.get("maxItems", "-")})')
    if isinstance(obj, str):
        if 'pattern' in sch and not re.search(sch['pattern'], obj, re.S):
            out.append(f'{where}: does not match {sch["pattern"]}')
        if len(obj) < sch.get('minLength', 0):
            out.append(f'{where}: shorter than {sch["minLength"]}')
        if 'maxLength' in sch and len(obj) > sch['maxLength']:
            out.append(f'{where}: {len(obj)} chars (max {sch["maxLength"]})')
    return out


# ---- state: state files, task index
def read_state(path):
    """a state file's dict; None when missing or not an object (never raises; a bad file logs calls state-bad)."""
    t = read_text(path) if path else None
    if t is None or not t.strip():
        return None
    try:
        o = json.loads(t)
    except ValueError as e:
        from .log import write_log
        write_log('calls', 'state-bad', {'file': path, 'error': str(e)})
        return None
    return o if isinstance(o, dict) else None


def read_for_write(path):
    """The dict of a state file about to be written again ({} = no file). One that another program keeps from being read raises
    (never replaced by an empty one); one that holds no JSON object is kept as <path>.bad first."""
    def read():
        with open(path, encoding='utf-8-sig', errors='replace') as fh:
            return fh.read()
    try:
        t = unheld(read, path)
    except FileNotFoundError:
        return {}
    try:
        o = json.loads(t)
    except ValueError:
        o = None
    if isinstance(o, dict):
        return o
    if t.strip('\0 \t\r\n'):
        from .log import write_log
        write_atomic(path + '.bad', t)
        write_log('calls', 'state-bad', {'file': path, 'kept': path + '.bad'})
    return {}


def write_state(path, data, version=1):
    """schemaVersion, updated, holder {agent (the running verb's who), session, pid, pidStart, holderPid,
    holderStart}; atomic. Only the stamp and holder would change: no write (a beat, check or join that changed nothing; owner 2026-12-09)."""
    from .log import CALL
    from .proc import holder, pid_start
    data = dict(data)
    old = read_state(path) if path and osp.isfile(path) else None
    same = lambda o: {k: v for k, v in o.items() if k not in ('updated', 'holder')}   # noqa: E731
    if old is not None and same(old) == same({**data, 'schemaVersion': version}):
        return old
    data.update(schemaVersion=version, updated=kit_stamp(), holder={'agent': str((CALL.get('who') or {}).get('agent') or ''), 'session': os.environ.get('KIT_SESSION', ''),
                                                                   'pid': os.getpid(), 'pidStart': pid_start(os.getpid()), **holder()})
    write_atomic(path, dumps(data))
    return data


def update_task_index(task, change, folder=None):
    """change(x) on .state/tasks/<id>.json under its lock; docs / comments dicts and envRuns list ensured;
    folder: another tasks/ dir."""
    if not task or task.startswith('-') or task[0].isspace():
        raise ValueError(f"not a task id: '{task}' (a flag where the task id goes?)")
    f = osp.join(folder, re.sub(r'[^\w.-]', '_', task) + '.json') if folder else task_file(task)
    os.makedirs(osp.dirname(f), exist_ok=True)
    with locked(f):
        x = read_for_write(f) or {'task': task}
        for k in ('docs', 'comments'):
            if not isinstance(x.get(k), dict):
                x[k] = {}
        x['envRuns'] = [r for r in (x.get('envRuns') or []) if r]
        change(x)
        return write_state(f, x)


# ---- tracking: tracked tasks (.state/tasks, automerge.json)
def bak_name(file):
    """Rotate `<file>.bak.prev` and return `<file>.bak` path for safe backup writes."""
    if osp.isfile(file + '.bak'):
        os.replace(file + '.bak', file + '.bak.prev')
    return file + '.bak'


_TRACKS = {}   # task file -> ((its time, size), its task id, its track as JSON): a save reads 1,000 files, all but one unchanged


def _track_of(e, strict):
    """(task id, track) of one task file of the listing; ('', None) without one. An unreadable file is asked again each time."""
    st = e.stat()
    hit, sig = _TRACKS.get(e.path), (st.st_mtime_ns, st.st_size)
    if not hit or hit[0] != sig:
        x = read_state(e.path)
        if not x:
            if strict and not osp.exists(e.path + '.bak'):
                import logging, shutil
                shutil.copyfile(e.path, bak_name(e.path))
                logging.warning('tracking: %s unreadable (copy kept)', e.path)
            return '', None
        ok = isinstance(x.get('track'), dict) and x.get('task')
        hit = (sig, x['task'], json.dumps(x['track'])) if ok else (sig, '', 'null')
        if time.time_ns() - st.st_mtime_ns > 2_000_000_000:   # a file just written may change again in the same clock tick, at the same size
            _TRACKS[e.path] = hit
    return hit[1], json.loads(hit[2])


def read_tracking(strict=False):
    """{tasks: {id: track}, automerge: {ref: ...}} from .state/tasks/*.json + automerge.json; a legacy
    tracking.json is read until the first write migrates it. strict: an unreadable file is copied aside (tracking.json: raises)."""
    import logging, shutil
    from .paths import kit_path
    t, f = {'tasks': {}, 'automerge': {}}, kit_path('tracking')
    if osp.isfile(f):
        try:
            old = json.loads(read_text(f) or '')
            for s in ('tasks', 'automerge'):
                if isinstance(old.get(s), dict):
                    t[s].update(old[s])
        except (ValueError, AttributeError) as e:
            m = f'tracking: {f} is not valid JSON ({e})'
            if strict:
                shutil.copyfile(f, bak_name(f))
                raise ValueError(f'{m} - fix or remove it; not writing') from None
            logging.warning(m)
    es = []
    with contextlib.suppress(FileNotFoundError), os.scandir(kit_path('tasks')) as it:
        es = [e for e in it if e.name.endswith('.json') and not e.name.startswith('.')]
    for e in es:
        with contextlib.suppress(FileNotFoundError):   # this one was removed since the listing
            task, tr = _track_of(e, strict)
            if task:
                t['tasks'][task] = tr
    am = (read_state(kit_path('automerge')) or {}).get('refs')
    if isinstance(am, dict):
        t['automerge'].update(am)
    return t


def update_tracking(change):
    """change(t) on read_tracking() under one lock; changed tracks go to each task's index file, removed
    ones drop their 'track' (docs and comments stay); automerge.json rewritten when changed; a legacy tracking.json is deleted."""
    from .paths import kit_path
    lk, f = osp.join(kit_path('tasks', create=True), '_tracking'), kit_path('tracking')
    with locked(lk):
        t = read_tracking(strict=True)
        was = {k: json.dumps(v, sort_keys=True, default=str) for k, v in t['tasks'].items()}
        am0, move = json.dumps(t['automerge'], sort_keys=True, default=str), osp.isfile(f)
        change(t)
        for k, tr in list(t['tasks'].items()):
            if move or was.get(k) != json.dumps(tr, sort_keys=True, default=str):
                update_task_index(k, lambda x, tr=tr: x.__setitem__('track', tr))
        for k in [k for k in was if k not in t['tasks']]:
            update_task_index(k, lambda x: x.pop('track', None))
        if move or am0 != json.dumps(t['automerge'], sort_keys=True, default=str):
            write_state(kit_path('automerge'), {'refs': t['automerge']})
        if move:
            os.remove(f)


def remove_gone_task(task, err):
    """Drop deleted tracker task state when tracker.task_gone(err) (not on auth or network errors), returning True if removed."""
    from .log import write_log
    from .tracker import task_gone
    if not task_gone(err):
        return False

    def drop(t):
        write_log('calls', 'task-gone', {'task': task, 'error': str(err), 'entry': t['tasks'].get(task)})
        t['tasks'].pop(task, None)
    update_tracking(drop)
    return True


def set_task_fields(task, fields):
    """Update track fields on an existing tracked task record (no-op if untracked)."""
    update_tracking(lambda t: t['tasks'][task].update(fields) if t['tasks'].get(task) else None)


def env_change_rx():
    """Build combined regex of deployed-env mutation commands from vocab and guard config ('' if none)."""
    from .config import setting, to_list, vocab
    alts = [c for c in to_list(vocab().get('envChangeCommands')) + to_list(setting('guard.envChangeCommands', None)) if c and isinstance(c, str)]   # one text = one command, not its letters
    if not alts:
        return ''
    return (r'(?m)(?:^|[;&|(\n{]|\$\(|\b(?:sudo|env|time|exec|xargs|nohup|call|start)\s)\s*(?:[\w:]+=\S*\s+)*(?:[^\s;&|]*[\\/])?'
            f'(?P<verb>(?:{"|".join(alts)}))')
