"""Paths (kitbag.py kit_path): every runtime / durable path by name from kit.example.json _paths.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).

Sections: L26-61 places · L64-98 names · L101-122 files · L125-210 trees"""
import json, os, re
import os.path as osp

from .clock import EPOCH_TICKS, stamp as kit_stamp   # noqa: F401  (stored times: one writer, _kit.clock)

KIT_DIR = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))   # kitlib/_kit/ -> <kit>
SKILLS = osp.join(KIT_DIR, 'skills')   # skill docs + machine files (kit.local.json, targets.local.json)
KITLIB = osp.join(KIT_DIR, 'kitlib')   # the python root: _kit, bossy, crafty, envy, phoney, pokey (+ the data files they read)
with open(osp.join(KITLIB, 'crafty', 'kit.example.json'), encoding='utf-8') as _f:
    MAP = json.load(_f)['_paths']
os.environ.setdefault('GIT_OPTIONAL_LOCKS', '0')   # probes never rewrite the index
for _k, _v in (('maintenance.auto', 'false'), ('core.fsync', 'committed,reference')):   # no auto maintenance per fetch / commit; a commit is on the disk when git returns (loose objects are not by default)
    _n = int(os.environ.get('GIT_CONFIG_COUNT') or 0)
    if _k not in [os.environ.get(f'GIT_CONFIG_KEY_{i}') for i in range(_n)]:   # beside what the caller or an older kit process set
        os.environ.update({f'GIT_CONFIG_KEY_{_n}': _k, f'GIT_CONFIG_VALUE_{_n}': _v, 'GIT_CONFIG_COUNT': str(_n + 1)})
os.environ.setdefault('GIT_TERMINAL_PROMPT', '0')
if not os.environ.get('GIT_HTTP_LOW_SPEED_LIMIT'):   # < 1 KB/s for 30 s = abort
    os.environ.update({'GIT_HTTP_LOW_SPEED_LIMIT': '1000', 'GIT_HTTP_LOW_SPEED_TIME': '30'})
os.environ.setdefault('GIT_SSH_COMMAND', 'ssh -o BatchMode=yes -o ConnectTimeout=15')


# ---- places: runtime and durable kit paths by name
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


def state_dir(kit=None):
    """<kit>/<stateDir>: every durable entry stands below it (the tests send the real kit's to a temp folder here)."""
    return osp.join(kit or KIT_DIR, MAP['stateDir'])


def kit_path(name, create=False, kit=None):
    """Return absolute path for a named runtime or durable kit entry (optionally creating parent dirs)."""
    if name == 'runtime':
        p, is_dir = runtime_dir(kit), True
    elif name in MAP['runtime']:
        rel = MAP['runtime'][name]
        p, is_dir = osp.join(runtime_dir(kit), rel.rstrip('/')), rel.endswith('/')
    elif name in MAP['durable']:
        rel = MAP['durable'][name]
        p, is_dir = osp.join(state_dir(kit), rel.rstrip('/')), rel.endswith('/')
    else:
        raise KeyError(f'kit_path: unknown name {name!r} (see kitlib/crafty/kit.example.json _paths)')
    p = osp.normpath(p)
    if create:
        os.makedirs(p if is_dir else osp.dirname(p), exist_ok=True)
    return p


# ---- names: slugs, hashes, mtime ticks
def slug(text):
    """a lower-case slug for kit-made names (dir, briefs, checkpoints)."""
    return re.sub(r'[^a-z0-9.]+', '-', str(text or '').lower()).strip('-.')


def fnv(s):
    """Compute 8-hex FNV-1a hash of UTF-16LE code units (matching workflow job/step IDs)."""
    h, b = 2166136261, str(s).encode('utf-16-le', 'surrogatepass')   # a lone surrogate (JSON \ud800) is one JS code unit too
    for i in range(0, len(b), 2):
        h = ((h ^ (b[i] | b[i + 1] << 8)) * 16777619) % 4294967296
    return f'{h:08x}'


def hash_text(text, algorithm='SHA256', n=0):
    """Compute uppercase hex digest (MD5 | SHA1 | SHA256) of UTF-8 text; n > 0: its first n characters (a short id)."""
    b = str(text or '').encode('utf-8')
    try:   # every tool call's stop check hashes one small file: hashlib loads OpenSSL (6 ms), its built-in SHA1 nothing
        from _sha1 import sha1
    except ImportError:
        sha1 = None
    if sha1 and algorithm.upper() == 'SHA1':
        h = sha1(b).hexdigest().upper()
    else:
        import hashlib
        h = hashlib.new(algorithm.lower(), b).hexdigest().upper()
    return h[:n] if n > 0 else h


def file_ticks(path):
    """A file's mtime as .NET UTC ticks (exact, from st_mtime_ns); None when it is missing."""
    try:
        return os.stat(path).st_mtime_ns // 100 + EPOCH_TICKS
    except (OSError, TypeError, ValueError):
        return None


# ---- files: task and checkpoint files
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


# ---- trees: git dirs, kit clones, path compare, globs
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


def full(p):
    """A path to compare: absolute, no trailing slash ('' for none); same() adds the case rule."""
    if p is None or p == '':
        return ''
    return osp.abspath(str(p)).rstrip('\\/')


def same(a, b):
    """True when a and b name one place (absolute, trailing slash and, on Windows, case ignored); False when either is empty."""
    return bool(a) and bool(b) and osp.normcase(full(a)) == osp.normcase(full(b))


def walk_up(d, stop=None):
    """d and each parent folder, nearest first, up to stop (included; same() compare) or the drive root."""
    x = osp.abspath(str(d)) if d else ''
    x = x if osp.dirname(x) == x else x.rstrip('\\/')   # a drive root keeps its slash (D: alone is drive-relative)
    while x:
        yield x
        up = osp.dirname(x)
        if (stop and same(x, stop)) or not up or up == x:
            return
        x = up


def is_kit_tree(d):
    """True when d is a kit checkout (main clone or worktree): it holds kitlib/bossy/kitbag.py."""
    return bool(d) and osp.isfile(osp.join(d, 'kitlib', 'bossy', 'kitbag.py'))


def find_browser():
    """The kit's one list of a local Chrome / Edge / Chromium (report pdf, mermaid, pokey); CHROME_PATH first; '' = none."""
    import shutil
    env = [os.environ.get(v) for v in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA')]
    pf = [x for x in env if x] or (['C:/Program Files', 'C:/Program Files (x86)'] if os.name == 'nt' else [])
    win = [osp.join(x, *y) for y in (('Google', 'Chrome', 'Application', 'chrome.exe'), ('Microsoft', 'Edge', 'Application', 'msedge.exe')) for x in pf]   # Chrome first
    mac = [r + f'/Applications/{a}.app/Contents/MacOS/{a}' for a in ('Google Chrome', 'Microsoft Edge', 'Chromium') for r in ('', osp.expanduser('~'))]
    nix = ['/opt/google/chrome/chrome', '/opt/microsoft/msedge/msedge', '/snap/bin/chromium']
    names = [shutil.which(n) for n in ('chrome', 'google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', 'microsoft-edge',
                                       'microsoft-edge-stable', 'msedge')]
    return next((b for b in [os.environ.get('CHROME_PATH'), *win, *mac, *nix, *names] if b and osp.isfile(b)), '')


def glob_rx(g, ci=False):
    """** any folders, * ? in one name, {a,b} (spaces after a comma ignored), a trailing / all below -> an anchored regex text;
    ci: case ignored (a '(?i)' prefix)."""
    g = re.sub(r'^\./', '', str(g).strip().replace('\\', '/'))
    if g.endswith('/'):
        g += '**'

    def part(s):
        return ''.join({'**/': '(?:.*/)?', '**': '.*', '*': '[^/]*', '?': '[^/]'}.get(t, re.escape(t)) for t in re.split(r'(\*\*/?|\*|\?)', s))
    bits = []
    for b in re.split(r'(\{[^{}]*\})', g):
        m = re.fullmatch(r'\{(.*)\}', b)
        bits.append('(?:' + '|'.join(part(x.strip()) for x in m.group(1).split(',')) + ')' if m else part(b))
    return ('(?i)' if ci else '') + '^' + ''.join(bits) + r'\Z'
