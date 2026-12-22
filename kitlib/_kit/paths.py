"""Paths (kitbag.py kit_path): every runtime / durable path by name from kit.example.json _paths.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).

Sections: L24-32 kit_stamp · L35-46 runtime_dir · L49-64 kit_path · L67-69 slug · L72-77 fnv · L80-83 hash_text ·
  L86-88 task_id_ok · L91-93 task_file · L96-106 checkpoint_file · L109-123 common_dir · L126-130 main_clone ·
  L133-135 wt_kit_root"""
import datetime, json, os, re
import os.path as osp

KIT_DIR = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))   # kitlib/_kit/ -> <kit>
SKILLS = osp.join(KIT_DIR, 'skills')   # skill docs + machine files (kit.local.json, targets.local.json)
KITLIB = osp.join(KIT_DIR, 'kitlib')   # the python root: _kit, bossy, crafty, envy, phoney, pokey (+ the data files they read)
with open(osp.join(KITLIB, 'crafty', 'kit.example.json'), encoding='utf-8') as _f:
    MAP = json.load(_f)['_paths']
os.environ.setdefault('GIT_OPTIONAL_LOCKS', '0')   # probes never rewrite the index
if not os.environ.get('GIT_CONFIG_COUNT'):   # no auto maintenance per fetch / commit
    os.environ.update({'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'maintenance.auto', 'GIT_CONFIG_VALUE_0': 'false'})
os.environ.setdefault('GIT_TERMINAL_PROMPT', '0')
if not os.environ.get('GIT_HTTP_LOW_SPEED_LIMIT'):   # < 1 KB/s for 30 s = abort
    os.environ.update({'GIT_HTTP_LOW_SPEED_LIMIT': '1000', 'GIT_HTTP_LOW_SPEED_TIME': '30'})
os.environ.setdefault('GIT_SSH_COMMAND', 'ssh -o BatchMode=yes -o ConnectTimeout=15')


def kit_stamp(kind='stored', t=None):
    """Format timestamp as stored UTC ISO ms ('Z'), UTC filename stamp, day stamp, or local HH:MM display."""
    t = t or datetime.datetime.now(datetime.timezone.utc)
    if t.tzinfo is None:
        t = t.astimezone()
    u = t.astimezone(datetime.timezone.utc)
    if kind == 'stored':
        return u.strftime('%Y-%m-%dT%H:%M:%S.') + f'{u.microsecond // 1000:03d}Z'
    return {'file': u.strftime('%Y%m%d-%H%M%S'), 'day': u.strftime('%Y%m%d'), 'display': t.astimezone().strftime('%Y-%m-%d %H:%M')}[kind]


def runtime_dir(kit=None):
    """Resolve kit runtime directory (CLAUDE_RUNTIME env override, else <kit>/<runtimeDir>)."""
    k = osp.normpath(kit or KIT_DIR)
    rt = os.environ.get('CLAUDE_RUNTIME') or MAP['runtimeDir']
    if osp.isabs(rt):
        p = rt
    else:
        p = osp.join(osp.dirname(k) if re.split(r'[\\/]', rt)[0] == osp.basename(k) else k, rt)
    p = osp.normpath(p)
    if p in ('/', '\\') or re.fullmatch(r'[A-Za-z]:[\\/]?', p):
        raise ValueError(f'runtime_dir: bad runtime {p!r}')
    return p


def kit_path(name, create=False, kit=None):
    """Return absolute path for a named runtime or durable kit entry (optionally creating parent dirs)."""
    if name == 'runtime':
        p, is_dir = runtime_dir(kit), True
    elif name in MAP['runtime']:
        rel = MAP['runtime'][name]
        p, is_dir = osp.join(runtime_dir(kit), rel.rstrip('/')), rel.endswith('/')
    elif name in MAP['durable']:
        rel = MAP['durable'][name]
        p, is_dir = osp.join(kit or KIT_DIR, MAP['stateDir'], rel.rstrip('/')), rel.endswith('/')
    else:
        raise KeyError(f'kit_path: unknown name {name!r} (see kitlib/crafty/kit.example.json _paths)')
    p = osp.normpath(p)
    if create:
        os.makedirs(p if is_dir else osp.dirname(p), exist_ok=True)
    return p


def slug(text):
    """ConvertTo-KitSlug: kit-made names (dir, briefs, checkpoints)."""
    return re.sub(r'[^a-z0-9.]+', '-', str(text or '').lower()).strip('-.')


def fnv(s):
    """Compute 8-hex FNV-1a hash of UTF-16LE code units (matching workflow job/step IDs)."""
    h, b = 2166136261, str(s).encode('utf-16-le', 'surrogatepass')   # a lone surrogate (JSON \ud800) is one JS code unit too
    for i in range(0, len(b), 2):
        h = ((h ^ (b[i] | b[i + 1] << 8)) * 16777619) % 4294967296
    return f'{h:08x}'


def hash_text(text, algorithm='SHA256'):
    """Compute uppercase hex digest (MD5 | SHA1 | SHA256) of UTF-8 text."""
    import hashlib
    return hashlib.new(algorithm.lower(), str(text or '').encode('utf-8')).hexdigest().upper()


def task_id_ok(task):
    """Return True if value looks like a task ID rather than a flag name or blank string."""
    return bool(re.match(r'^[^-\s]', str(task or '')))


def task_file(task):
    """Return path to `.state/tasks/<id>.json`."""
    return osp.join(kit_path('tasks'), re.sub(r'[^\w.-]', '_', str(task)) + '.json')


def checkpoint_file(agent, run='', write=False):
    """Return path to `agents/<agent>/resume-<run>.json` checkpoint file."""
    from .jsonio import read_state
    d = osp.join(kit_path('agents'), slug(agent))
    rf = osp.join(d, f'resume-{slug(run)}.json') if run else None
    if rf and (osp.exists(rf) or (write and str((read_state(osp.join(d, 'resume.json')) or {}).get('run') or '') != run)):
        return rf
    if run or write:
        return osp.join(d, 'resume.json')
    files = sorted((osp.join(d, n) for n in (os.listdir(d) if osp.isdir(d) else []) if n.startswith('resume') and n.endswith('.json')), key=osp.getmtime, reverse=True)
    return (files + [osp.join(d, 'resume.json')])[0]


def common_dir(d):
    """Resolve git common directory for a checkout from `.git` without spawning git (None if not a repo)."""
    dot = osp.join(d, '.git')
    try:
        if osp.isdir(dot):
            return osp.abspath(dot)
        with open(dot, encoding='utf-8') as fh:
            gd = osp.join(d, re.sub(r'^gitdir:\s*', '', fh.read()).strip())
        cd = osp.join(gd, 'commondir')
        if osp.isfile(cd):
            with open(cd, encoding='utf-8') as fh:
                return osp.abspath(osp.join(gd, fh.read().strip()))
        return osp.abspath(gd) if osp.isfile(osp.join(gd, 'HEAD')) else None
    except OSError:
        return None


def main_clone(kit=None):
    """The main clone of a kit worktree (its git-ignored local files live there); the kit itself otherwise."""
    k = kit or KIT_DIR
    cd = common_dir(k) if osp.isfile(osp.join(k, '.git')) else None
    return osp.dirname(cd) if cd else k


def wt_kit_root(kit=None):
    """Return `<workspace>/.kit-worktrees` root for kit worktrees."""
    return osp.join(osp.dirname(main_clone(kit)), '.kit-worktrees')
