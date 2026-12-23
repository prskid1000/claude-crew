"""The ONE kit-test mysqld (kitlib/tests/mysqld.py in Python): one persistent data dir in the main clone's state (kit-tests-db), initialised
once and never deleted, shared by every area, run and worktree; takers go in turn (a machine-wide lock), a take drops the last holder's schemas
and resets binlogs and globals; stopped (data kept) when the run that started it or the last holder ends. server.json keeps the old
harness format (server, port, key, data, holders, owner, lock, starts, strays, baseline) so old and new runs share it.
Usage: `with kit_mysql() as srv:` (srv.port, srv.data, srv.home); the `mysqld` fixture in conftest.py does it per test module.
Exit codes: none (functions only; a failure raises RuntimeError)."""
import contextlib, hashlib, json, os, shutil, socket, subprocess, sys, time
import os.path as osp
from dataclasses import dataclass

import psutil

SRC = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))
OPTS = ['--innodb-redo-log-capacity=8M', '--innodb-doublewrite=OFF', '--innodb-flush-log-at-trx-commit=0', '--performance-schema=OFF',
        '--innodb-max-dirty-pages-pct=90', '--innodb-io-capacity=100']   # writes per start: small redo, lazy flush, no performance schema
LOG = ['--log-bin=binlog', '--server-id=1', '--binlog-row-metadata=FULL', '--sync-binlog=0']   # binlog ROW / FULL (the flashback areas read it)
BASELINE = {'schemas': [], 'sql': ''}   # kept across takes + the SQL that seeds them: none (each area creates and owns its schemas)
SYS_DBS = "'mysql','information_schema','performance_schema','sys'"


@dataclass
class Server:
    port: int
    data: str
    home: str
    holder: str
    _lock: object = None

    def sql(self, q):
        """One statement through the mysql client: stdout lines (-N -B); a failure raises."""
        r = subprocess.run(['mysql', '-h', '127.0.0.1', '-P', str(self.port), '-u', 'root', '--default-character-set=utf8mb4', '-N', '-B', '-e', q],
                           capture_output=True, text=True, encoding='utf-8', env={**os.environ, 'MYSQL_PWD': ''})
        if r.returncode:
            raise RuntimeError(f'mysql: {r.stderr.strip()}')
        return r.stdout.splitlines()


def have_mysqld():
    return bool(shutil.which('mysqld') and shutil.which('mysql'))


def mysql_home(kit=SRC):
    """Get-TestMySqlHome: the main clone's state dir, so every worktree shares it; KIT_TEST_MYSQL_HOME wins (a nested suite inherits it)."""
    if os.environ.get('KIT_TEST_MYSQL_HOME'):
        return os.environ['KIT_TEST_MYSQL_HOME']
    r = subprocess.run(['git', '-C', kit, 'rev-parse', '--path-format=absolute', '--git-common-dir'], capture_output=True, text=True, encoding='utf-8')
    main = r.stdout.strip()
    main = main[:-5] if main.endswith(('/.git', '\\.git')) else ''
    root = main if main and osp.isfile(osp.join(main, 'kitlib', 'crafty', 'kit.example.json')) else kit
    with open(osp.join(kit, 'kitlib', 'crafty', 'kit.example.json'), encoding='utf-8') as fh:
        paths = json.load(fh)['_paths']
    home = osp.join(root, paths['stateDir'], osp.dirname(paths['durable']['kit-tests-db']))   # '<state>/kit-tests/server.json' -> its folder
    os.environ['KIT_TEST_MYSQL_HOME'] = home
    return home


def proc_stamp(pid):
    """Get-TestProcStamp: "<pid>:<start ticks>": a pid reused after a reboot or crash is not the process saved."""
    try:
        return f'{pid}:{int(psutil.Process(pid).create_time() * 1000)}'
    except (psutil.Error, ValueError):
        return None


def stamp_alive(stamp):
    """Test-TestProcStamp: the stamp's process still runs with the same start."""
    try:
        pid, _ = str(stamp).split(':')
        return proc_stamp(int(pid)) == stamp
    except ValueError:
        return False


def port_open(port, timeout=1.0):
    try:
        with socket.create_connection(('127.0.0.1', int(port)), timeout=timeout):
            return True
    except (OSError, TypeError, ValueError):
        return False


def read_state(home):
    try:
        with open(osp.join(home, 'server.json'), encoding='utf-8-sig') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_state(home, st):
    f = osp.join(home, 'server.json')
    with open(f + '.tmp', 'w', encoding='utf-8') as fh:
        json.dump(st, fh, indent=2)
    os.replace(f + '.tmp', f)


class _FileLock:
    """An exclusive lock on <home>/mysql.lock (msvcrt on Windows, fcntl elsewhere); try() = non-blocking."""
    def __init__(self, path):
        self.path, self.fh = path, None

    def try_take(self):
        fh = open(self.path, 'a+b')
        try:
            if os.name == 'nt':
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self.fh = fh
        return True

    def release(self):
        if not self.fh:
            return
        try:
            if os.name == 'nt':
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh, fcntl.LOCK_UN)
        finally:
            self.fh.close()
            self.fh = None


def enter_lock(home, minutes=30.0, watch_minutes=10.0):
    """Enter-TestMySqlLock: the take is stamped in server.json `lock` {holder, run, at}; a waiter ends a holder whose run is gone and says
    WATCH once when a live run holds it over watch_minutes; held to `minutes` -> RuntimeError."""
    from datetime import datetime
    lock, until, tries, said = _FileLock(osp.join(home, 'mysql.lock')), time.time() + minutes * 60, 0, False
    while True:
        if lock.try_take():
            st = read_state(home)
            me = proc_stamp(os.getpid())
            runner = os.environ.get('KIT_TESTS_RUNNER')
            run = proc_stamp(int(runner)) if runner and runner.isdigit() else None
            st['lock'] = {'holder': me, 'run': run or me, 'at': datetime.now().astimezone().isoformat()}
            with contextlib.suppress(OSError):
                save_state(home, st)   # the stamp only informs waiters
            return lock
        if tries % 10 == 0:
            by = read_state(home).get('lock') or {}
            if by and stamp_alive(by.get('holder')) and not stamp_alive(by.get('run')):
                print(f'WARNING test mysqld lock: holder {by["holder"]} outlived its run {by["run"]}: ended, lock taken over', file=sys.stderr)
                with contextlib.suppress(psutil.Error, ValueError):
                    psutil.Process(int(str(by['holder']).split(':')[0])).kill()
                tries += 1
                continue
            age = 0.0
            with contextlib.suppress(ValueError, KeyError, TypeError):
                age = (datetime.now().astimezone() - datetime.fromisoformat(by['at'])).total_seconds() / 60
            if not said and age > watch_minutes:
                said = True
                print(f'WARNING WATCH test mysqld lock held {int(age)} min by {by.get("holder")} (run {by.get("run")} alive): waiting up to {minutes} min', file=sys.stderr)
        tries += 1
        if time.time() > until:
            raise RuntimeError(f'test mysqld: {home}/mysql.lock held {minutes} min by {(read_state(home).get("lock") or {}).get("holder")}')
        time.sleep(0.5)


def strays(server=''):
    """Get-TestMySqlStrays: a kit-test mysqld that is not the one server (another worktree's old per-area server, a second start): "<pid> <datadir>"."""
    own = int(str(server).split(':')[0]) if str(server)[:1].isdigit() else -1
    out = []
    for p in psutil.process_iter(['pid', 'ppid', 'name', 'cmdline']):
        try:
            if (p.info['name'] or '').lower() not in ('mysqld', 'mysqld.exe', 'mariadbd', 'mariadbd.exe'):
                continue
            cmd = ' '.join(p.info['cmdline'] or [])
            import re
            m = re.search(r'--datadir="?([^" ]+)', cmd)
            if m and re.search(r'([\\/]work[\\/]tests[\\/]mysqld-|[\\/]kit-tests[\\/]mysql\b)', m.group(0)) and p.info['pid'] != own and p.info['ppid'] != own:
                out.append(f'{p.info["pid"]} {m.group(1)}')
        except psutil.Error:
            continue
    return out


def stop_server(st):
    """Stop-TestMySqlServer: a clean shutdown (data kept), else the whole tree; only the saved process."""
    if not stamp_alive(st.get('server')):
        return
    try:
        p = psutil.Process(int(str(st['server']).split(':')[0]))
    except psutil.Error:
        return
    if 'mysqld' not in p.name().lower():
        return
    if st.get('port') and port_open(st['port']):
        with contextlib.suppress(subprocess.TimeoutExpired):   # mysqladmin waits on the pid file: a server gone mid-shutdown hung a train 45 min
            subprocess.run(['mysqladmin', '-h', '127.0.0.1', '-P', str(st['port']), '-u', 'root', 'shutdown'], capture_output=True, env={**os.environ, 'MYSQL_PWD': ''}, timeout=60)
    try:
        p.wait(60)
    except psutil.TimeoutExpired:
        kill_tree(p)


def kill_tree(p):
    for c in p.children(recursive=True):
        with contextlib.suppress(psutil.Error):
            c.kill()
    with contextlib.suppress(psutil.Error):
        p.kill()
        p.wait(10)


def start_kit_mysql():
    """Start-TestMySql: the lock, a live server reused (or started on the one data dir), the baseline reset; returns a Server holding the lock."""
    exe = shutil.which('mysqld')
    if not exe:
        raise RuntimeError('Start-TestMySql: mysqld not on PATH')
    home = mysql_home()
    os.makedirs(home, exist_ok=True)
    lock = enter_lock(home)
    try:
        data, opts = osp.join(home, 'mysql'), OPTS + LOG
        key = hashlib.sha1(f'{osp.getmtime(exe)} {" ".join(opts)}'.encode()).hexdigest()[:12]
        runner = os.environ.get('KIT_TESTS_RUNNER')
        holder = proc_stamp(int(runner) if runner and runner.isdigit() else os.getpid())
        st = read_state(home)
        others = [h for h in (st.get('holders') or []) if h and h != holder and stamp_alive(h)]
        up = False
        if stamp_alive(st.get('server')):
            for _ in range(3):   # 3 port probes before a restart (a busy machine missed one 1 s probe)
                if port_open(st.get('port')):
                    up = True
                    break
                time.sleep(2)
        if not (up and (st.get('key') == key or others)):
            stop_server(st)
            if not osp.exists(osp.join(data, 'mysql.ibd')):   # once; never deleted after (a new build or option starts on the same data)
                subprocess.run([exe, '--no-defaults', '--initialize-insecure', f'--datadir={data}', '--skip-log-bin', *OPTS], capture_output=True)
                if not osp.exists(osp.join(data, 'mysql.ibd')):
                    raise RuntimeError(f'Start-TestMySql: mysqld --initialize-insecure failed in {data} (a partial dir: remove it by hand)')
            with socket.socket() as s:
                s.bind(('127.0.0.1', 0))
                port = s.getsockname()[1]
            tmp = osp.join(home, 'tmp')   # its own tmpdir: the starting area's temp is deleted when that area ends, the server outlives it
            os.makedirs(tmp, exist_ok=True)
            args = [exe, '--no-defaults', f'--datadir={data}', f'--tmpdir={tmp}', f'--port={port}', '--bind-address=127.0.0.1', '--mysqlx=OFF', *opts]
            base = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == 'nt' else 0
            extras = (getattr(subprocess, 'CREATE_BREAKAWAY_FROM_JOB', 0), 0) if os.name == 'nt' else (0,)
            for extra in dict.fromkeys(extras):
                try:
                    proc = subprocess.Popen(args, cwd=home, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=base | extra,
                                            env={k: v for k, v in os.environ.items() if k != 'KIT_TESTS_RUN'})   # it outlives the run: no child of its test slot
                    break
                except PermissionError:
                    if not extra:
                        raise
            for _ in range(60):
                if port_open(port):
                    break
                time.sleep(1)
            st = {'server': proc_stamp(proc.pid), 'port': port, 'key': key, 'data': data, 'holders': others, 'owner': holder, 'lock': st.get('lock'),
                  'starts': ([x for x in (st.get('starts') or []) + [holder] if x and ':' in str(x)])[-20:]}
            save_state(home, st)
            if not port_open(port):
                stop_server(st)
                raise RuntimeError(f'Start-TestMySql: mysqld not listening on {port} after 60 s')
        st['holders'] = sorted(set(others + [holder]))
        stray = strays(st.get('server'))
        if stray:
            st['strays'] = (list(st.get('strays') or []) + [f'{holder} {x}' for x in stray])[-50:]
        save_state(home, st)
        srv = Server(port=st['port'], data=data, home=home, holder=holder, _lock=lock)
        _reset_baseline(srv, st)
        return srv
    except BaseException:
        lock.release()
        raise


def _reset_baseline(srv, st):
    """Back to the baseline for this area: the last holder's sessions, its schemas, binlogs from 000001, globals; consistency checked."""
    kills = [r for r in srv.sql("SELECT CONCAT('KILL ', id, ';') FROM information_schema.processlist WHERE id <> CONNECTION_ID() AND user <> 'event_scheduler'") if r.startswith('KILL ')]
    for k in kills:   # a session gone meanwhile (1094): fine
        with contextlib.suppress(RuntimeError):
            srv.sql(k)
    base = hashlib.sha1(json.dumps(BASELINE, separators=(',', ':')).encode()).hexdigest()[:12]
    reseed = st.get('baseline') != base
    dbs = [d for d in srv.sql(f'SELECT schema_name FROM information_schema.schemata WHERE schema_name NOT IN ({SYS_DBS})') if d and (reseed or d not in BASELINE['schemas'])]
    known = set(srv.sql('SELECT schema_name FROM information_schema.schemata'))
    for d in os.listdir(srv.data):   # an empty schema folder no schema owns (a killed CREATE DATABASE): ERROR 3678 on its next create
        p = osp.join(srv.data, d)
        if osp.isdir(p) and not d.startswith('#') and d not in known and not os.listdir(p):
            os.rmdir(p)
    for d in dbs:
        srv.sql(f'DROP DATABASE `{d}`')
    if reseed and BASELINE['sql']:
        srv.sql(BASELINE['sql'])
    srv.sql('RESET MASTER')
    srv.sql('SET GLOBAL max_execution_time = DEFAULT, slow_query_log = DEFAULT')
    if reseed:
        st['baseline'] = base
        save_state(srv.home, st)
    now = ','.join(srv.sql(f'SELECT schema_name FROM information_schema.schemata WHERE schema_name NOT IN ({SYS_DBS}) ORDER BY 1'))
    logs = len(srv.sql('SHOW BINARY LOGS'))
    if now != ','.join(sorted(BASELINE['schemas'])) or logs != 1:
        raise RuntimeError(f"Start-TestMySql: not at the baseline after the reset (schemas '{now}', {logs} binlog(s))")


def stop_kit_mysql(srv):
    """Stop-TestMySql: the area is done: the lock goes to the next area; the holder leaves (the server stops when it was the last or the owner)."""
    if not srv:
        return
    try:
        if srv.holder == proc_stamp(os.getpid()):
            exit_holder(srv.home, os.getpid(), locked=True)
    finally:
        srv._lock.release()


def exit_holder(home, holder_pid, locked=False, wait_minutes=2.0):
    """Exit-TestMySqlHolder: a run holding the server ends: it stops (data kept) when no live run holds it; {starts, strays} of this holder."""
    none = {'starts': 0, 'strays': []}
    if not osp.exists(osp.join(home, 'server.json')):
        return none
    peek, me0 = read_state(home), proc_stamp(holder_pid)
    live = [h for h in (peek.get('holders') or []) if h and stamp_alive(h)]
    if not locked and me0 not in (peek.get('holders') or []) and str(peek.get('owner')) != str(me0) and live:
        return none   # neither holds nor started it, other live runs on it: nothing to do
    lock = None
    if not locked:
        try:
            lock = enter_lock(home, wait_minutes, 1)   # a run's end waits 2 min, not 30; the next take prunes our dead stamp
        except RuntimeError as e:
            print(f'WARNING {e}: left as is, the next run prunes this holder', file=sys.stderr)
            return none
    try:
        me, st = proc_stamp(holder_pid), read_state(home)
        st['holders'] = [h for h in (st.get('holders') or []) if h and h != me and stamp_alive(h)]
        if not st['holders'] or (me and str(st.get('owner')) == str(me)):   # the run that started it stops it
            stop_server(st)
            st['server'], st['owner'] = None, None
        save_state(home, st)
        return {'starts': sum(1 for x in (st.get('starts') or []) if x == me), 'strays': [s for s in (st.get('strays') or []) if str(s).startswith(f'{me} ')]}
    finally:
        if lock:
            lock.release()


@contextlib.contextmanager
def kit_mysql():
    srv = start_kit_mysql()
    try:
        yield srv
    finally:
        stop_kit_mysql(srv)


