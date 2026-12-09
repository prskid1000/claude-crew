"""Locks (_kit.locks.locked, lock_held, machine_lock): machine-wide named mutexes and lock files.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).

Sections: L10-18 _lock_byte · L21-28 lock_paths · L31-37 locked · L40-85 _locked_file · L88-90 lock_held · L93-108 held_file ·
  L111-121 try_lock · L124-137 try_hold · L140-166 machine_lock"""
import contextlib, os, re, sys, time
import os.path as osp


def _lock_byte(fd, on=True):
    """Lock (or unlock) byte 0 of an open lock file, never blocking; OSError when another process holds it."""
    if os.name == 'nt':
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK if on else msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.lockf(fd, (fcntl.LOCK_EX | fcntl.LOCK_NB) if on else fcntl.LOCK_UN, 1, 0)


def lock_paths(path):
    """(new, old) lock files of a data file: the main clone's file-locks/<sha1 of its path>-<name>.lock, and `<path>.lock` beside it.
    Both are held until an idle kit (kitty-friction todo lock-move-2): a pre-move holder takes only the old one."""
    import hashlib
    from .paths import kit_path, main_clone
    ap = osp.normcase(osp.abspath(path))
    key = hashlib.sha1(ap.encode('utf-8')).hexdigest()[:12]
    return osp.join(kit_path('file-locks', kit=main_clone()), f'{key}-{osp.basename(ap)}.lock'), path + '.lock'


@contextlib.contextmanager
def locked(path, stale=120):
    """Exclusive byte-0 advisory file lock context manager on both lock_paths(path), new first (one order: no deadlock)
    (OS-released on holder exit; raises TimeoutError after stale + 10 s per file; macOS uses atomic O_CREAT|O_EXCL takeover)."""
    new, old = lock_paths(path)
    with _locked_file(path, new, stale), _locked_file(path, old, stale):
        yield


@contextlib.contextmanager
def _locked_file(path, lock, stale):
    """Hold one lock file of `path` (see locked)."""
    fd, end = None, time.time() + stale + 10
    os.makedirs(osp.dirname(osp.abspath(lock)), exist_ok=True)
    if sys.platform == 'darwin':
        while fd is None:
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                with contextlib.suppress(OSError):
                    if time.time() - osp.getmtime(lock) > stale:
                        os.remove(lock)
                        continue
                if time.time() > end:
                    raise TimeoutError(f'could not lock {path} within {stale + 10} s ({lock} is held)') from None
                time.sleep(0.1)
        try:
            yield
        finally:
            os.close(fd)
            with contextlib.suppress(OSError):
                os.remove(lock)
        return
    while fd is None:
        try:
            fd = os.open(lock, os.O_RDWR | os.O_CREAT)
            _lock_byte(fd)
            if os.name != 'nt' and os.fstat(fd).st_ino != os.stat(lock).st_ino:   # pruned while we waited: lock the new file
                raise OSError('lock file replaced')
        except OSError:   # held, or a pre-change holder (share none) refuses the open
            if fd is not None:
                os.close(fd)
                fd = None
            if time.time() > end:
                raise TimeoutError(f'could not lock {path} within {stale + 10} s ({lock} is held)') from None
            time.sleep(0.1)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            _lock_byte(fd, False)
        os.close(fd)
        if os.name == 'nt' and not osp.exists(path):   # its file went: the lock too
            with contextlib.suppress(OSError):
                os.remove(lock)


def lock_held(path):
    """Return True if another process currently holds either advisory lock of `path` (lock_paths)."""
    return any(held_file(x) for x in lock_paths(path))


def held_file(lock):
    """True when another process holds the lock file."""
    if not osp.exists(lock):
        return False
    try:
        fd = os.open(lock, os.O_RDWR)
    except OSError:
        return True
    try:
        _lock_byte(fd)
        _lock_byte(fd, False)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def try_lock(path, stale=None):
    """One create-new attempt on the lock file path -> its open fd (the caller closes it and removes the file), None when taken.
    stale (s): a lock file older than that is removed first."""
    if stale is not None:
        with contextlib.suppress(OSError):
            if time.time() - os.stat(path).st_mtime > stale:
                os.unlink(path)
    try:
        return os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except OSError:
        return None


def try_hold(path):
    """A non-blocking hold on the lock file path (byte 0; macOS: create-new) -> fd, None when another process holds it."""
    if sys.platform == 'darwin':
        return try_lock(path)
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT)
    except OSError:
        return None
    try:
        _lock_byte(fd)
        return fd
    except OSError:
        os.close(fd)
        return None


@contextlib.contextmanager
def machine_lock(name, timeout=None, path=None, label='mutex'):
    """A machine-wide lock held inside the with block. Windows: the named mutex `name` as given (Global\\<x>: legacy holders take the
    same one); elsewhere locked(path) (default: <runtime>/locks/<name>). timeout (s): TimeoutError when not taken."""
    if os.name != 'nt':
        if not path:
            from .paths import kit_path
            path = osp.join(kit_path('runtime'), 'locks', re.sub(r'[^\w.-]', '_', name))
        with locked(path, stale=timeout or 120):
            yield
        return
    import ctypes
    k32 = ctypes.windll.kernel32 if os.name == 'nt' else None   # the other OSes returned above
    k32.CreateMutexW.restype = ctypes.c_void_p
    h = k32.CreateMutexW(None, False, name)
    if not h:
        raise OSError(f'{label} {name}: CreateMutexW failed ({k32.GetLastError()})')
    try:
        rc = k32.WaitForSingleObject(ctypes.c_void_p(h), 0xFFFFFFFF if timeout is None else int(timeout * 1000))
        if rc not in (0, 0x80):   # signaled / abandoned (a dead holder) = ours
            raise TimeoutError(f'{label} {name} not taken within {timeout} s')
        try:
            yield
        finally:
            k32.ReleaseMutex(ctypes.c_void_p(h))
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))
