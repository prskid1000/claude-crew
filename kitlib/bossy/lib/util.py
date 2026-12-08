"""bossy shared helpers (task normalization, item ID extraction) and _kit fallback adapters
(clock, params, leases, status with the '_file' alias); new code imports _kit directly.
Usage: from bossy.lib import util. Exit codes: none (library).
Sections: L19 core · L29 time · L56 files · L87 params · L112 tasks"""
import datetime, json, os, re
import os.path as osp

from _kit import clock, config, jsonio, paths, proc
from _kit.fmt import ps_num as _num   # noqa: F401  (value form: 90 not 90.0)
from _kit.leases import holder_alive, pause_covers   # noqa: F401
from _kit.params import param   # noqa: F401
from _kit.status import read_json_files as _read_json_files
from _kit.tracker import task_tag_rx   # noqa: F401

parse_at = clock.parse   # a stored or ps1-written time -> aware datetime; None when empty or unparsable
minutes_since = clock.minutes_since


# ---- core: a _kit function by name (older callers)
def _core(mod, name):
    """The _kit.<mod> function, or None when missing (its caller's fallback runs); callers move to direct imports."""
    import importlib
    try:
        return getattr(importlib.import_module(f'_kit.{mod}'), name, None)
    except ImportError:
        return None


# ---- time: stored stamps (UTC ISO 'Z') <-> aware datetimes
def now():
    """Return current time from KIT_NOW (test override) or UTC-aware local clock."""
    return clock.now().astimezone(datetime.timezone.utc)


def hhmm(v):
    """([datetime]$x).ToString('HH:mm'): local time."""
    t = parse_at(v)
    return t.astimezone().strftime('%H:%M') if t else ''


def need(target):
    """A function of another area's module, 'pkg.module:function' (naming: the ps1 name minus 'Kit', snake_case);
    not ported yet -> NotImplementedError naming it (the verb fails with that line, as a pending verb)."""
    import importlib
    mod, _, name = target.partition(':')
    try:
        m = importlib.import_module(mod)
        fn = getattr(m, name, None) or getattr(m, re.sub(r'^(get|test|invoke)_', '', name), None)   # ported defs drop the ps1 verb
    except ImportError:
        fn = None
    if fn is None:
        raise NotImplementedError(f'{target} not ported yet')
    return fn


# ---- files: folders of JSON state
def read_json_files(d, pattern='*.json', max_age_hours=0):
    """Read JSON files from a state directory with `_file` path annotation."""
    return [{**o, '_file': o.get('file')} if isinstance(o, dict) else o for o in _read_json_files(d, pattern, max_age_hours)]


def write_state(path, data):
    """Write state atomically for an entry loaded by `read_json_files` (stripping `_file`)."""
    jsonio.write_state(path, {k: v for k, v in data.items() if k != '_file' and not (k == 'file' and v == data.get('_file'))})


def update_entry(path, change):
    """Update-BoardEntry: locked read -> change(entry) -> written unless change returns None. Returns the written entry or None."""
    with jsonio.locked(path):
        if not osp.exists(path):
            return None
        e0 = jsonio.read_json(path)
        if not isinstance(e0, dict):
            return None
        n0 = change(e0)
        if n0 is not None:
            write_state(path, n0)
        return n0


def append_jsonl(path, row):
    os.makedirs(osp.dirname(path), exist_ok=True)
    with open(path, 'a', encoding='utf-8') as fh:
        fh.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n')


# ---- params: resolve numeric param as float
def fparam(key, default=None, context=''):
    """A param as a float; default None = the registry default (was 0.0: every unset key read 0), 0.0 when none."""
    try:
        return float(param(key, default, context))
    except (TypeError, ValueError):
        return float(default or 0)


def active_pause(run):
    """Return newest unresumed pause record covering run."""
    ps = [p for p in read_json_files(paths.kit_path('pauses')) if p.get('state') != 'resumed' and pause_covers(p, run)]
    ps.sort(key=lambda p: parse_at(p.get('at')) or now())
    return ps[-1] if ps else None


def checkpoint(agent, run=''):
    """Read latest checkpoint JSON for agent/run, or None."""
    return jsonio.read_json(paths.checkpoint_file(agent, run))


def resume_brief_file(agent, run=''):
    return re.sub(r'\.json$', '-brief.md', paths.checkpoint_file(agent, run))


# ---- tasks: ids in item lists
def norm_task(t):
    """NormTask: a title -> its tagged id, an MR ref -> '', the tracker tag off; placeholders (<task>, TBD, x) -> ''."""
    s = str(t or '').strip().strip('\'"').strip()
    if re.search(r'\s|!\d+$', s):
        rx = task_tag_rx()
        m = re.search(rx, s, re.I) if rx else None
        s = (m.groupdict().get('id') or '') if m else ''
    tag = config.conf().tracker_tag
    if tag:
        s = re.sub('^' + re.escape(tag), '', s, flags=re.I)
    if re.fullmatch(r'(?i)(0+|-+|x+|none|null|undefined|n/?a|tbd|todo|task|id|task-?id|placeholder|<[^>]*>|\{[^}]*\})?', s):
        return ''
    return s


def mr_ref(m):
    """ConvertTo-MrRef: an MR URL -> '<repo>!<n>'; 'group/repo!n' -> 'repo!n'; else trimmed."""
    s = str(m or '')
    u = re.match(r'^https?://[^/\s]+/(?P<p>[^\s?#]+?)/(?:-/merge_requests|pulls?|pull-requests|pullrequest)/(?P<n>\d+)', s)
    if u:
        return f"{u.group('p').replace('/_git/', '/').split('/')[-1]}!{u.group('n')}"
    return re.sub(r'^[\w./-]+/(?=[\w.-]+!\d+$)', '', s.strip())


def id_alias(i, d):
    """Resolve-KitIdAlias (crafty task-items): dec-12 <-> dec-0012, whichever <id>[.json|.md] exists in d; else i. Local until crafty ports it."""
    try:
        return need('crafty.lib.task_items:resolve_id_alias')(i, d)
    except NotImplementedError:
        pass
    def found(c):
        return any(osp.exists(osp.join(d, c + x)) for x in ('', '.json', '.md'))
    m = re.fullmatch(r'(?P<k>[a-z]+(?:-[a-z]+)*)-0*(?P<n>\d+)', i or '', re.I)
    if not i or not d or found(i) or not m:
        return i
    n = int(m.group('n'))
    padded = m.group('k') + '-' + str(n).zfill(4)   # an old padded id still resolves
    return next((c for c in (f"{m.group('k')}-{n}", padded) if c != i and found(c)), i)


def has(x, xs):
    """Membership: strings compare case-insensitively."""
    lx = str(x).lower() if isinstance(x, str) else x
    return any((str(y).lower() if isinstance(y, str) else y) == lx for y in (xs or []))


def emit(x):
    """Print a ported function's output: a str, lines, or nothing (None)."""
    if x is None:
        return
    try:
        for line in ([x] if isinstance(x, str) else x):
            print(line)
    except BrokenPipeError:   # the reader stopped (| head): done, exit 0 (retro tidy-20: decide list | head)
        import sys
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())   # the exit flush writes nowhere
        sys.exit(0)


def git(*args, cwd=None, timeout=300):
    """git -C <cwd> <args> -> ExeResult (code, out, err); out trimmed."""
    return proc.git(cwd, *args, timeout=timeout)


def kit_cmd(script, args, timeout=900):
    """$KitCmd.<orch|dev|qa|env> <verb> ...: the kit entry run as a child (python), captured -> ExeResult; out holds stdout + stderr."""
    name = {'orch': 'bossy', 'dev': 'crafty', 'qa': 'pokey', 'env': 'envy'}.get(script, script)
    r = proc.kit_cmd(name, *args, timeout=timeout)
    r.out = '\n'.join(x for x in (r.out, r.err) if x)
    return r


def item_tasks(text):
    """Extract alphanumeric task ID tokens (>=5 chars) from an items string."""
    out = []
    for x in re.split(r'[\s,;()]+', str(text or '')):
        n = norm_task(x)
        if n and re.fullmatch(r'(?i)(?=.*\d)(?=.*[a-z])[\w-]{5,}', n) and n not in out:
            out.append(n)
    return out
