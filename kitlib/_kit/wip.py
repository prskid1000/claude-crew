"""wip.py: a work unit's uncommitted code: local git snapshots under refs/kit/wip/<unit>/<time> (never pushed, gone with the unit), and the repair
of a worktree a machine stop damaged, when the unit's next agent joins.
Usage: import from an entry or a lib module (no CLI; ctx_hook.py takes the snapshots). Exit codes: none (library).
Sections: L18-99 snapshots · L102-210 repair"""
import datetime, os, re, shutil, time
import os.path as osp

from . import paths, proc, work
from .leases import boot_time

REFS = 'refs/kit/wip/'
KEEP = 5   # snapshots of one unit that stay reachable
BIG = 2 << 20   # bytes: a larger file stays out of a snapshot
ALL, FILES = 10 << 20, 500   # bytes and files of one snapshot: past them the largest stay out (code is small, data is not)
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


def taken(d, unit):
    """The unit's snapshots [(ref, commit, its tree)], oldest first."""
    return [tuple(x.split(' ')) for x in proc.git_out(d, 'for-each-ref', '--sort=refname', '--format=%(refname) %(objectname) %(tree)', f'{REFS}{unit}/').splitlines()]


def _stamp():
    return f'{datetime.datetime.now(datetime.timezone.utc):%Y%m%d%H%M%S}'


def chosen(d, names):
    """The changed files a snapshot takes: no private name in any folder of the path, no large file, the smallest first up to ALL and FILES; a deleted one costs nothing."""
    from .host import secret_named
    out, room = [], ALL
    sized = [(osp.getsize(p) if osp.isfile(p) else 0, f) for f in dict.fromkeys(names) if not osp.isdir(p := osp.join(d, f)) and not any(secret_named(x) for x in f.split('/'))]
    for n, f in sorted(sized)[:FILES]:
        if n > min(BIG, room):
            break
        room -= n
        out.append(f)
    return out


def snapshot(unit, d):
    """Save the uncommitted code of worktree d for the unit -> the new ref, or '' when nothing changed since the last one or a file is damaged."""
    from .host import wip_tree
    files = chosen(d, changed(d) or [])
    there = [f for f in files if osp.isfile(osp.join(d, f))]
    if not changed_since(d, unit, there):
        return ''
    if any(nul_filled(osp.join(d, f)) for f in there):
        return ''   # it would push a clean one out
    tree = wip_tree(d, files)
    head, have = proc.git_out(d, 'rev-parse', '-q', '--verify', 'HEAD'), taken(d, unit)
    if not tree or not head or tree in (proc.git_out(d, 'rev-parse', f'{head}^{{tree}}'), have[-1][2] if have else ''):
        return ''
    sha = proc.git_out(d, 'commit-tree', tree, '-p', head, '-m', f'wip: {unit}')
    ref = f'{REFS}{unit}/{_stamp()}'
    if not sha or proc.git(d, 'update-ref', ref, sha).code:
        return ''
    for r, _, _ in have[:max(0, len(have) + 1 - KEEP)]:
        proc.git(d, 'update-ref', '-d', r)
    return ref


def changed_since(d, unit, files):
    """A changed file is newer than the last snapshot, or there is none: decided without a write."""
    have = taken(d, unit)
    if not files or not have:
        return bool(files)
    at = int(proc.git_out(d, 'log', '-1', '--format=%ct', have[-1][1]) or 0)
    return any(osp.getmtime(osp.join(d, f)) >= at for f in files)


def drop_ended():
    """Delete the snapshots of units that are done or have no record -> how many. An unreadable record keeps its own."""
    n, d = 0, paths.KIT_DIR
    for ref in proc.git_out(d, 'for-each-ref', '--format=%(refname)', REFS).splitlines():
        try:
            rec = work.read(ref[len(REFS):].split('/')[0])
        except (work.Lost, ValueError, OSError):
            continue
        if not rec or rec.get('done'):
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
    return f'; uncommitted code NOT put back, take it from {ref}' if proc.git(d, 'restore', f'--source={sha}', '--worktree', '--', '.').code else f'; uncommitted code put back from {ref}'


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
    lock, idx = osp.join(gd, 'index.lock'), osp.join(gd, 'index')
    if osp.exists(lock) and time.time() - osp.getmtime(lock) > 60 and not _git_runs():
        os.remove(lock)
        out.append(f'REPAIRED {d}: index.lock removed, no git process runs')
    if changed(d) is None and proc.git_out(d, 'rev-parse', '-q', '--verify', 'HEAD') and osp.exists(idx):
        os.replace(idx, idx + '.damaged')
        proc.git(d, 'reset', '-q')
        out.append(f'REPAIRED {d}: index built again from HEAD, files untouched (what was staged shows as changed)')
    return out if changed(d) is not None else out + [f'REPAIR {d}: git still cannot read it: git -C {d} status']


def _write(f, text):
    with open(f + '.new', 'w', encoding='utf-8', newline='\n') as h:
        h.write(text + '\n')
    os.replace(f + '.new', f)   # a worktree's .git file is hidden: Windows refuses to open it for writing


def _git_runs():
    """Any git process on this machine; not known: yes."""
    try:
        import psutil
        return any(str(p.info.get('name') or '').lower() in ('git', 'git.exe') for p in psutil.process_iter(['name']))
    except Exception:
        return True


def _files(d, unit, sign):
    """A NUL-filled file, or one emptied just before the machine stopped, back from the last snapshot that has its text; the damaged one is kept aside."""
    out, boot = [], None
    for f in changed(d) or []:
        p = osp.join(d, f)
        if not osp.isfile(p):
            continue
        if osp.getsize(p) == 0:
            boot = boot or boot_time().timestamp()
            if not sign - 60 * STOP_MIN <= osp.getmtime(p) < boot:
                continue
        elif not nul_filled(p):
            continue
        src = next((s for _, s, _ in reversed(taken(d, unit)) if int(proc.git_out(d, 'cat-file', '-s', f'{s}:{f}') or 0)), '')
        if not src:
            out.append(f'DAMAGED {f}: no snapshot has its text; committed version: git -C {d} show HEAD:{f}')
            continue
        aside = osp.join(paths.kit_path('wip-patches', create=True), re.sub(r'[^\w.-]', '_', f'{unit}~{f}') + f'.{int(time.time())}.damaged')
        shutil.copyfile(p, aside)
        bad = proc.git(d, 'restore', f'--source={src}', '--worktree', '--', f).code
        out.append(f"{'DAMAGED' if bad else 'REPAIRED'} {f}: {'could not be put back' if bad else 'put back'} from snapshot {src[:9]}; the damaged file: {aside}")
    return out
