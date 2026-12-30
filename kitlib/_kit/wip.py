"""wip.py: a work unit's uncommitted code: local git snapshots under refs/kit/wip/<unit>/<worktree>/<time> (never pushed, gone with the unit), and the
repair of a worktree a machine stop damaged, when the unit's next agent joins.
Usage: import from an entry or a lib module (no CLI; ctx_hook.py takes the snapshots). Exit codes: none (library).
Sections: L20-126 snapshots · L129-268 repair"""
import contextlib, datetime, os, re, shutil, time, zlib
import os.path as osp

from . import paths, proc, work
from .leases import boot_time

REFS = 'refs/kit/wip/'
KEEP = 5   # snapshots of one worktree of a unit that stay reachable
OLD_DAYS = 30   # past it a unit nobody ended keeps only its newest one
BIG = 2 << 20   # bytes: a larger file stays out of a snapshot
ALL, FILES = 10 << 20, 500   # bytes and files of one snapshot: past them the largest stay out (code is small, data is not)
LOGIN = re.compile(r'(?i)\.kdbx$|^_netrc$|^(?:cookies|login data)$|^(?:auth|cookies|logins?|passwords?|keys|storage[-_]?state)(?:[-_.]\w+)*\.(?:json|txt|csv|ya?ml|sqlite|db)$')   # login stores by name
STOP_MIN = 10   # minutes before its agent's last sign of life: a file left empty since then, before the machine started, counts as damaged


# ---- snapshots: the uncommitted code as a commit on HEAD, in this repo only
def changed(d):
    """The files of worktree d with uncommitted changes, new ones too (a deleted one is not there); None when git cannot tell."""
    r = proc.git(d, '--no-optional-locks', 'status', '--porcelain', '-z', '-uall', '--no-renames')
    return None if r.code else [x[3:] for x in str(r.out or '').split('\0') if len(x) > 3 and x[:2] != 'AD']   # AD: staged new, then deleted


def nul_filled(f):
    """A file of only NUL bytes: the disk had its size when the machine stopped, not its text."""
    with open(f, 'rb') as h:
        got = False
        while b := h.read(1 << 16):
            if b.strip(b'\0'):
                return False
            got = True
    return got


def _refs(d, unit):
    """The ref folder of one worktree of the unit: two of them never mix."""
    return f'{REFS}{unit}/{zlib.crc32(osp.normcase(osp.abspath(d)).encode()):08x}/'


def taken(d, unit):
    """The snapshots of this worktree of the unit [(ref, commit, its tree)], oldest first."""
    return [tuple(x.split(' ')) for x in proc.git_out(d, 'for-each-ref', '--sort=refname', '--format=%(refname) %(objectname) %(tree)', _refs(d, unit)).splitlines()]


def _stamp():
    return f'{datetime.datetime.now(datetime.timezone.utc):%Y%m%d%H%M%S}'


def _private(d, f):
    """Not for a snapshot: a private name in any part of the path, a data file that holds a key, or a place outside the worktree (a junction)."""
    from .host import secret_named
    from .private_files import PUBLIC, SHAPES, by_name
    parts, p, root = f.split('/'), osp.join(d, f), osp.join(osp.realpath(d), '')
    try:   # one no program may read now must not cost the others their snapshot
        with open(p, 'rb') if osp.isfile(p) else contextlib.nullcontext():
            pass
    except OSError:
        return True
    if any(secret_named(x, words=False) or LOGIN.search(x) or by_name('/' + '/'.join(parts[:i + 1])) for i, x in enumerate(parts)) or not osp.realpath(p).startswith(root):
        return True
    if PUBLIC.search(parts[-1]) or not osp.isfile(p) or osp.getsize(p) > BIG:
        return False
    with open(p, encoding='utf-8', errors='replace') as h:
        return bool(SHAPES.search(h.read(BIG)))


def chosen(d, names):
    """The changed files a snapshot takes: no private one, no large one, the smallest first up to ALL and FILES; a deleted one costs nothing."""
    out, room = [], ALL
    sized = [(osp.getsize(p) if osp.isfile(p) else 0, f) for f in dict.fromkeys(names) if not osp.isdir(p := osp.join(d, f)) and not _private(d, f)]
    for n, f in sorted(sized)[:FILES]:
        if n > min(BIG, room):
            break
        room -= n
        out.append(f)
    return out


def snapshot(unit, d):
    """Save the uncommitted code of worktree d for the unit -> the new ref, or '' when it is as in the last one or a file is damaged."""
    from .host import wip_tree
    files, have = chosen(d, changed(d) or []), taken(d, unit)
    nul = [f for f in files if osp.isfile(osp.join(d, f)) and nul_filled(osp.join(d, f))]
    if any(_size(d, rev, f) for f in nul for rev in ('HEAD', *(s for _, s, _ in have))):
        return ''   # its text was there before: this one would push a clean snapshot out
    files = [f for f in files if f not in nul]
    head = proc.git_out(d, 'rev-parse', '-q', '--verify', 'HEAD')
    tree = wip_tree(d, files) if files and head else ''
    if not tree or tree == proc.git_out(d, 'rev-parse', f'{head}^{{tree}}') or sorted(chosen(d, files)) != sorted(files):   # a file grew or became a folder meanwhile
        return ''
    if have and tree == have[-1][2] and head == proc.git_out(d, 'rev-parse', f'{have[-1][1]}^'):
        return ''
    sha = proc.git_out(d, 'commit-tree', tree, '-p', head, '-m', f'wip: {unit}')
    ref = _refs(d, unit) + _stamp()
    if not sha or proc.git(d, 'update-ref', ref, sha).code:
        return ''
    for r, _, _ in have[:max(0, len(have) + 1 - KEEP)]:
        proc.git(d, 'update-ref', '-d', r)
    return ref


def _size(d, rev, f):
    """Bytes of file f in a commit, 0 when it is not there."""
    return int(proc.git_out(d, 'cat-file', '-s', f'{rev}:{f}') or 0)


def drop_ended():
    """Delete the snapshots of units that are done or have no record, and all but the newest of an open or unreadable unit past OLD_DAYS -> how many."""
    n, d = 0, paths.KIT_DIR
    if not osp.isdir(osp.join(d, '.git')):   # another worktree or a copy: its records are not those of these refs
        return 0
    old = f'{datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=OLD_DAYS):%Y%m%d%H%M%S}'
    refs = proc.git_out(d, 'for-each-ref', '--sort=refname', '--format=%(refname)', REFS).splitlines()
    for ref, after in zip(refs, [*refs[1:], '']):
        try:
            rec = work.read(ref[len(REFS):].split('/')[0])
            ended = not rec or bool(rec.get('done'))
        except (work.Lost, ValueError, OSError):
            ended = False
        at = ref.rsplit('/', 1)
        if ended or (at[1] < old and after.rsplit('/', 1)[0] == at[0]):
            n += not proc.git(d, 'update-ref', '-d', ref).code
    return n


# ---- repair: the unit's worktree as its next agent can use it; one line per repair
def repair(rec):
    """Mend the place of a unit: its folder, git data and damaged files. No file that holds text is changed."""
    p = rec.get('place') or {}
    d, b = p.get('worktree') or '', p.get('branch') or ''
    if not d or not b or not osp.basename(d).endswith('-.claude'):   # the kit's own worktrees: the only ones a unit has today
        return []
    out = []
    if not osp.isdir(d):
        at = next((x.splitlines()[0][9:] for x in proc.git_out(paths.KIT_DIR, 'worktree', 'list', '--porcelain').split('\n\n') if f'branch refs/heads/{b}' in x.splitlines()), '')
        if at and osp.isdir(at):
            return [f'REPAIR {d} is gone and its branch {b} is checked out in {at}: go on there or ask the coordinator']
        r = proc.git(paths.KIT_DIR, 'worktree', 'add', '-f', d, b)
        if r.code:
            return [f"REPAIR {d} was gone and could not be made again: {(str(r.err or r.out or '').strip().splitlines() or ['git failed'])[-1]}"]
        return [f'REPAIRED {d}: was gone, made again from {b}' + _put_back(d, rec['unit'])]
    out += _git_data(d, b)
    return out + _files(d, rec['unit'], _last_sign(rec))


def _last_sign(rec):
    """When the unit's last agent still wrote: its transcript, else the record (epoch seconds)."""
    from .clock import parse
    tx, at = str((rec.get('last') or {}).get('transcript') or ''), parse(rec.get('updated'))
    return max(osp.getmtime(tx) if osp.isfile(tx) else 0, at.timestamp() if at else 0)


def _put_back(d, unit):
    """The last snapshot's code into a tree made again, when nothing was committed since -> text for its line."""
    have = taken(d, unit)
    if not have:
        return '; no snapshot of uncommitted code'
    ref, sha, _ = have[-1]
    if proc.git_out(d, 'rev-parse', f'{sha}^') != proc.git_out(d, 'rev-parse', 'HEAD'):
        return f'; the snapshot {ref} is older than its last commit: git -C {d} diff {sha}^ {sha}'
    return f'; uncommitted code NOT put back, take it from {ref}' if proc.git(d, 'restore', f'--source={sha}', '--worktree', '--', '.').code else f'; uncommitted code put back from {ref} (not in it: private files, files over {BIG >> 20} MB, those past the size cap, any another program held then: an older snapshot may have those)'


def _read(f):
    try:
        with open(f, encoding='utf-8') as h:
            return h.read().strip()
    except (OSError, ValueError):
        return ''


def _git_data(d, b):
    """The worktree's HEAD and index when git cannot read them, and a lock no process holds."""
    out, gd = [], ''
    m = re.fullmatch(r'gitdir: (.+)', _read(osp.join(d, '.git')))
    root = osp.join(proc.git_out(paths.KIT_DIR, 'rev-parse', '--path-format=absolute', '--git-common-dir'), 'worktrees')
    if m and osp.isdir(m[1]):
        gd = m[1]
    elif osp.isdir(root):   # its link file is damaged: the git side names the folder too
        same = lambda x: osp.normcase(osp.abspath(osp.dirname(x)))
        gd = next((osp.join(root, n) for n in os.listdir(root) if (at := _read(osp.join(root, n, 'gitdir'))) and same(at) == osp.normcase(osp.abspath(d))), '')
        if gd:
            _write(osp.join(d, '.git'), f'gitdir: {gd}')
            out.append(f'REPAIRED {d}: its .git link')
    if not gd:
        return out + [f'REPAIR {d}: no git data found; its files are untouched: copy them to a new worktree of {b}']
    if not re.fullmatch(r'ref: refs/\S+|[0-9a-f]{40,64}', _read(osp.join(gd, 'HEAD'))):
        _write(osp.join(gd, 'HEAD'), f'ref: refs/heads/{b}')
        out.append(f'REPAIRED {d}: HEAD set to {b}')
    idx = osp.join(gd, 'index')
    if unlock(gd):
        out.append(f'REPAIRED {d}: index.lock removed, no git process runs')
    bad = proc.git(d, '--no-optional-locks', 'ls-files', '--stage')   # only an index git names as bad: a slow git is no damage
    named = bad.code > 0 and re.search(r'\bindex\b|bad signature', str(bad.err)) and 'open failed' not in str(bad.err)   # open failed: another program holds it
    if (named or not osp.exists(idx)) and proc.git_out(d, 'rev-parse', '-q', '--verify', 'HEAD'):
        if osp.exists(idx):
            os.replace(idx, idx + '.damaged')
        if proc.git(d, 'reset', '-q').code:
            return out + [f'REPAIR {d}: its index is gone and could not be built again; commit nothing before: git -C {d} reset -q']
        out.append(f'REPAIRED {d}: index built again from HEAD, files untouched (what was staged shows as changed)')
    return out if changed(d) is not None else out + [f'REPAIR {d}: git still cannot read it: git -C {d} status']


def _write(f, text):
    with open(f + '.new', 'w', encoding='utf-8', newline='\n') as h:
        h.write(text + '\n')
    os.replace(f + '.new', f)   # a worktree's .git file is hidden: Windows refuses to open it for writing


def unlock(gd, d=''):
    """True: the index.lock a killed git left in this git folder is gone: over a minute old, no git process runs (d: none that names this worktree)."""
    lock = osp.join(gd, 'index.lock')
    try:
        if time.time() - osp.getmtime(lock) <= 60 or _git_runs(d):
            return False
        os.remove(lock)
        return True
    except OSError:   # none there, or a program holds it
        return False


def _git_runs(d=''):
    """Any git process on this machine (d: that runs in this folder or names it in its command); not known: yes."""
    norm = lambda x: str(x).replace('\\', '/').lower()
    try:
        import psutil

        def here(p):
            try:
                return norm(d) in norm(' '.join(p.info.get('cmdline') or [])) or f'{norm(p.cwd())}/'.startswith(f'{norm(d)}/')
            except psutil.NoSuchProcess:   # ended since the listing
                return False
        return any(str(p.info.get('name') or '').lower() in ('git', 'git.exe') and (not d or here(p)) for p in psutil.process_iter(['name', 'cmdline'] if d else ['name']))
    except Exception:
        return True


def _files(d, unit, sign):
    """The damaged files of the worktree, each on its own: one that cannot be read or written stops no other."""
    out = []
    for f in changed(d) or []:
        try:
            out += _file(d, unit, sign, f)
        except OSError as e:
            out.append(f'REPAIR {f} not checked: {e}')
    return out


def _file(d, unit, sign, f):
    """A NUL-filled file, or one emptied just before the machine stopped, back from the last snapshot that has its text; the damaged one is kept aside."""
    p = osp.join(d, f)
    if not osp.isfile(p):
        return []
    if empty := osp.getsize(p) == 0:
        if not sign - 60 * STOP_MIN <= osp.getmtime(p) < boot_time().timestamp():
            return []
    elif not nul_filled(p):
        return []
    src, old = next((s for _, s, _ in reversed(taken(d, unit)) if _size(d, s, f)), ''), _size(d, 'HEAD', f)
    if not src:
        return [] if empty and not old else [f'DAMAGED {f}: no snapshot has its text' + (f'; committed version: git -C {d} show HEAD:{f}' if old else '')]
    aside = osp.join(paths.kit_path('wip-patches', create=True), re.sub(r'[^\w.-]', '_', f'{unit}~{f}') + f'.{int(time.time())}.damaged')
    shutil.copyfile(p, aside)
    bad = proc.git(d, 'restore', f'--source={src}', '--worktree', '--', f':(top,literal){f}').code
    return [f"{'DAMAGED' if bad else 'REPAIRED'} {f}: {'could not be put back' if bad else 'put back'} from snapshot {src[:9]}; the damaged file: {aside}"]
