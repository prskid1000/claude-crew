"""guard_client.py: the PreToolUse hook (settings.json): hands the hook input to the warm guard server over a
named pipe (~0.1 s, no interpreter start); no server, busy, a reload or any error -> this call runs the plain guard (crafty.py guard;
same answer), and a server is started for the next call. Read (+ its path notes), Glob, Grep, WebFetch, SQL (mcp__*) and idle-wait rules are
answered here (the first five in guard_context.py, loaded on use). Usage: python -X utf8 <kit>/kitlib/crafty/guard_client.py < hook input.
Exit codes: the guard's (0 its answer · 2 blocked); a guard crash (any other exit, non-JSON stdout) = 2, fail-closed (K67),
logged as guard event crash; no answer before the hook timeout = blocked (retry the call), logged as event timeout (path warm | plain).
KIT_GUARD_WARM=0: always the plain path. KIT_GUARD_BYPASS=1 (owner only, while the guard is fixed): a crash lets the call through.
KIT_GUARD_TIMEOUT_MS, KIT_GUARD_SCAN_MB: tests only. Starts on every tool call: stdlib only at the top, the settings layers on use.
Sections: L25-142 crash · L145-255 plain · L258-343 warm · L346-485 context · L488-642 idle
"""
import json, os, re, sys, time, zlib
import os.path as osp

T0 = time.time()
HERE = osp.dirname(osp.abspath(__file__))
KIT = osp.dirname(osp.dirname(HERE))
DUE = T0 + (float(os.environ.get('KIT_GUARD_TIMEOUT_MS') or 0) or 29300) / 1000   # before settings.json's hook timeout (30 s)
NAME = f"kit-guard-py-{zlib.crc32(KIT.lower().encode('utf-8')):08X}"   # no hashlib (5 ms of every call); -py-: never a guard_server.py pipe (another wire)
INPUT = ''
ENV = {k: v for k, v in os.environ.items() if re.match(r'(?i)^(CLAUDE|KIT)_|^(TEMP|TMP|ANTHROPIC_BASE_URL)$', k)}   # ANTHROPIC_BASE_URL: a local model proxy's tool names
_dying = False
HOOK = None


# ---- crash: block (exit 2, the reason to the agent) or, under KIT_GUARD_BYPASS=1, allow; both logged for supervise
def left():
    return (DUE - time.time()) * 1000


def _exit(code, out='', err=''):
    if out:
        sys.stdout.buffer.write(out.encode('utf-8'))
        sys.stdout.flush()
    if err:
        sys.stderr.buffer.write(err.encode('utf-8'))
        sys.stderr.flush()
    os._exit(code)


def _paths():
    with open(osp.join(HERE, 'kit.example.json'), encoding='utf-8-sig') as h:
        return json.load(h)['_paths']


def guard_log(stream='guard'):
    m = _paths()
    return osp.join(KIT, m['stateDir'], m['durable']['audit'], time.strftime('%Y-%m-%d'), f'{stream}.jsonl')


def log_line(fields, stream='guard'):
    """guard.jsonl in Write-KitLog's line shape; a write error never blocks."""
    try:
        import datetime
        f = guard_log(stream)
        os.makedirs(osp.dirname(f), exist_ok=True)
        rec = {'at': datetime.datetime.now().astimezone().isoformat(timespec='milliseconds'), 'run': os.environ.get('KIT_RUN', ''),
               'agent': os.environ.get('KIT_AGENT', ''), 'script': 'guard_client.py', 'verb': 'guard', **fields}
        with open(f, 'a', encoding='utf-8', newline='\n') as h:
            h.write(json.dumps(rec, ensure_ascii=False, separators=(',', ':')) + '\n')
    except Exception:
        pass


def _kc():
    """The sibling crafty/kit_config.py module; crafty.py and guard_server.py import this file with kitlib first, not this folder."""
    if HERE not in sys.path:
        sys.path.append(HERE)   # appended: stdlib and kitlib win; in-process routes already imported `crafty` (fresh: crafty.py makes itself the package)
    import kit_config
    return kit_config


def param(key):
    """A learned / pinned / default param (crafty/kit_config.py)."""
    return _kc().kit_param(KIT, key)


def param_obs(key, v, r):
    """kitbag.py param_obs's line (_kit.params.add_obs): learned keys only, none under params.learning off; never throws."""
    try:
        kit_config = _kc().kit_config   # first: it puts kitlib (_kit) on sys.path
        from _kit import params as _params
        sp = _params.spec(key) or {'how': 'config'}
        if sp['how'] == 'config' or str((kit_config(KIT).get('params') or {}).get('learning', 'on')) == 'off':
            return
        log_line({'event': 'obs', 'key': key, 'ctx': '', 'v': int(v + 0.5), 'r': r, 'd': _num(sp.get('default') or 0), 'w': 1}, 'params')
    except Exception:
        pass


def _hide(text, lost=None):
    """text through the kit's one mask; lost: what to show when it does not load (None: the text without its bare tokens)."""
    try:
        kit_proc()
        from _kit.private_files import SHAPES   # a bare key id or token form; first: it loads without the paths map
        text = SHAPES.sub('[redacted]', text)
        from _kit import log
        return log.mask(text)
    except Exception:   # noqa: BLE001 - a log line never fails on its mask
        return text if lost is None else lost


def crashed(rc, err, event='crash', path='plain'):
    """Log guard timeout/crash audit event and exit fail-closed (2) or bypass (0) when KIT_GUARD_BYPASS=1."""
    global _dying
    if _dying:
        _exit(2)
    _dying = True   # an error in here: still blocked, never a loop
    key = INPUT
    tool = session = ''
    try:
        j = json.loads(INPUT)
        key = json.dumps([j.get('tool_name'), j.get('tool_input'), j.get('cwd')], separators=(',', ':'), ensure_ascii=False)   # the call, not its ids
        tool, session = str(j.get('tool_name') or ''), str(j.get('session_id') or '')
        if event in ('timeout', 'crash') and session and j.get('tool_use_id') and cache_dir():   # its refusal may be recorded but was never seen (_kit.notes._rows)
            who = re.sub(r'[^\w.-]', '_', f"{session}-{j.get('agent_id') or 'main'}")
            os.makedirs(osp.join(cache_dir(), 'guard-reads'), exist_ok=True)
            with open(osp.join(cache_dir(), 'guard-reads', who + '.notes-lost'), 'a', encoding='utf-8') as f:
                f.write(f"{j['tool_use_id']}\n")
    except Exception:
        pass
    import hashlib
    h = hashlib.sha1(key.encode('utf-8')).hexdigest()[:12]
    why = re.sub(r'\s+', ' ', re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', str(err or ''))).strip()
    why = _hide(why)
    why = re.sub(r'(?i)(bearer|basic|token|passw\w*|secret|api[-_]?key|authoriz\w*|cookie)[^\s=:]*(?:\s*[=:]\s*|\s+)(?:(?:bearer|basic)\s+)?[^\s;]+(?:;\s*[^\s;]+)*;?',
                 r'\1 [redacted]', why)[:160]   # stricter than log.mask (cookies, 'password X'), and all there is when _kit does not load
    bypass = os.environ.get('KIT_GUARD_BYPASS') == '1'
    if event == 'timeout':   # the same input slow a third time: a hang, not load
        try:
            with open(guard_log(), encoding='utf-8', errors='replace') as f:
                if f.read().count(f'"in":"{h}"') > 1:
                    event = 'crash'
        except OSError:
            pass
    log_line({'event': event, 'session': session, 'tool': tool, 'in': h, 'rc': rc, 'letThrough': bypass, 'why': why, 'path': path})
    what = f'kit guard timed out ({why})' if event == 'timeout' else f"kit guard crashed (rc {rc}{': ' + why if why else ''})"
    if bypass:
        _exit(0, json.dumps({'systemMessage': f'{what}; KIT_GUARD_BYPASS=1 let this call through unguarded'}, ensure_ascii=False, separators=(',', ':')) + '\n')
    if event == 'timeout':
        _exit(2, err=f'{what}: this call did not run (fail-safe, the machine is loaded): run the same call again, the warm guard answers in ~0.1 s.\n')
    _exit(2, err=f'{what}: call blocked (fail-closed). Tell the coordinator: a kitty fixes skills/crafty in a worktree; the owner alone may set '
                 'KIT_GUARD_BYPASS=1 for the session meanwhile.\n')


# ---- plain: a deny is exit 0 + JSON (other stdout would read as plain text and allow the call); one guard process per call
def _guard_cmd(server):
    """The server: guard_server.py (its wire); the plain guard: crafty.py guard. Both share this hook's bytecode folder."""
    return [sys.executable, '-X', 'utf8'] + (['-X', f'pycache_prefix={sys.pycache_prefix}'] if sys.pycache_prefix else []) + [osp.join(HERE, 'guard_server.py' if server else 'crafty.py')] + (['-Pipe', NAME] if server else ['guard'])


def noload():
    """The server marks a failed load with the crafty + lib mtimes: True while both are unchanged and the mark is under 5 min old."""
    try:
        mk = osp.join(cache_dir() or '?', f'{NAME}.noload')
        if os.stat(mk).st_mtime < time.time() - 300:
            return False
        with open(mk, encoding='utf-8') as h:
            mark = [float(x) for x in h.read().strip().split(',')]
        from guard_server import noload_ms
        return len(mark) == 2 and all(abs(a - b) <= 1 for a, b in zip(noload_ms(), mark))
    except (OSError, ValueError, IndexError, KeyError, ImportError):
        return False


def answer(s):
    """Return True if stdout response s is empty or valid JSON dict/list."""
    s = str(s or '').strip()
    if not s:
        return True
    try:
        return isinstance(json.loads(s), (dict, list))
    except ValueError:
        return False


def kit_proc():
    """_kit.proc, loaded on the cold path only (its import also hides the window of every later child)."""
    if osp.dirname(HERE) not in sys.path:
        sys.path.append(osp.dirname(HERE))
    from _kit import proc
    return proc


def start_server():
    """A detached server outside this hook's job (a Python child does not die with it), for the next call."""
    import subprocess
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    proc = kit_proc()
    try:
        proc.spawn_hidden(_guard_cmd(True), extra=0x01000000 if os.name == 'nt' and not os.environ.get('KIT_TESTS_RUN') else 0, **kw)   # CREATE_BREAKAWAY_FROM_JOB; a kit test's ends with its run
    except OSError:   # a job without breakaway rights
        proc.spawn_hidden(_guard_cmd(True), **kw)


def _run_capped(cmd, data, timeout):
    """subprocess.run for the cold guard; past the server's memory limit it is ended too (an exit code that blocks the call)."""
    import subprocess
    import threading
    p, over = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE), []

    def cap():
        try:
            import guard_server as gs
            end = time.time() + timeout
            while p.poll() is None and time.time() < end:
                if gs.used_mb(p.pid) > gs.LIMIT_MB:
                    over.append(f'ended past {gs.LIMIT_MB} MB')
                    p.kill()
                time.sleep(0.2)
        except Exception:   # noqa: BLE001 - no cap; a traceback would join the guard's stderr
            pass
    try:
        threading.Thread(target=cap, daemon=True).start()
        out, err = p.communicate(data, timeout=timeout)
    except BaseException:
        p.kill()
        p.wait()   # not communicate(): a grandchild that holds the pipes would keep this call past the hook timeout
        raise
    return subprocess.CompletedProcess(cmd, 1 if over else p.returncode, out, over[0].encode() if over else err)


def plain(start):
    """Execute the cold-start `crafty.py guard` fallback path (optionally starting the warm server first)."""
    import subprocess
    kit_proc()   # no window for the cold guard
    if start and (noload() or left() < 1500):
        start = False   # a crafty that did not load: no server per call until it changes (K67r)
    if start and os.environ.get('KIT_GUARD_WARM') != '0':
        try:
            start_server()
        except Exception:
            pass
    ms = left() - 200
    if ms < 1000:
        crashed('timeout', f'no time left for a cold guard ({int(left())} ms)', 'timeout')
    p0 = time.time()
    slow, r, err = False, None, None
    try:
        r = _run_capped(_guard_cmd(False), INPUT.encode('utf-8'), ms / 1000)
    except subprocess.TimeoutExpired:
        slow = True
    except OSError as e:
        err = e
    pv = (time.time() - p0) * 1000
    censored = slow and pv >= 0.9 * param('guard.plainMs')   # as Add-KitParamElapsed: a short cutoff and a fast crash say nothing
    if censored or (r is not None and r.returncode in (0, 2)):
        param_obs('guard.plainMs', pv, 'timeout' if censored else 'ok')
    if slow:
        crashed('timeout', f'no answer in {int(ms)} ms', 'timeout')
    if err is not None:
        crashed(getattr(err, 'errno', None) or 'spawn', str(err))
    out, er = r.stdout.decode('utf-8', 'replace'), r.stderr.decode('utf-8', 'replace')
    if r.returncode not in (0, 2) or (r.returncode == 0 and not answer(out)):
        crashed(r.returncode, er or out)
    _exit(r.returncode, out, er)


# ---- warm: ask the server pipe; busy, absent or odd -> the plain path
def address():
    """guard_server.py address(NAME): its one rule (a sibling: stdlib at its top); Windows: the pipe name, no import on the hot path."""
    if os.name == 'nt':
        return rf'\\.\pipe\{NAME}'
    if osp.dirname(HERE) not in sys.path:
        sys.path.append(osp.dirname(HERE))   # off Windows: _kit.paths for the socket
    from guard_server import address as server_address
    return server_address(NAME)


def _exchange(msg):
    """One request and its reply on guard_server.py's wire (multiprocessing.connection: one message each way)."""
    if os.name != 'nt':
        from multiprocessing.connection import Client
        with Client(address()) as c:
            c.send_bytes(msg)
            return c.recv_bytes()
    import _winapi as w   # the same pipe calls without multiprocessing's import (socket, pickle, subprocess: ~10 ms of every call)
    for n in range(30):
        try:
            h = w.CreateFile(address(), w.GENERIC_READ | w.GENERIC_WRITE, 0, w.NULL, w.OPEN_EXISTING, 0, w.NULL)
            break
        except OSError as e:
            if e.winerror != w.ERROR_PIPE_BUSY or n == 29:
                raise
            try:
                w.WaitNamedPipe(address(), 1000)   # every instance taken: queue on, the caller's join() bounds the time
            except OSError as e2:
                if e2.winerror != w.ERROR_SEM_TIMEOUT:
                    raise
    try:
        w.SetNamedPipeHandleState(h, w.PIPE_READMODE_MESSAGE, None, None)
        w.WriteFile(h, msg)
        out, more = b'', w.ERROR_MORE_DATA
        while more == w.ERROR_MORE_DATA:   # flow: ends with the message; the caller's join() bounds the time
            part, more = w.ReadFile(h, 65536)
            out += part
        return out
    finally:
        w.CloseHandle(h)


def _talk(res):
    """res['line'] = the server's reply, else res['err'] = 'ENOENT' | 'CLOSED' | 'BUSY' | 'ERROR'; the caller's join() bounds the time."""
    try:
        res['line'] = _exchange(json.dumps({'env': ENV, 'input': INPUT}, ensure_ascii=False).encode('utf-8')).decode('utf-8', 'replace')
    except (FileNotFoundError, ConnectionRefusedError):   # no server, or a dead one's socket
        res['err'] = 'ENOENT'
    except (EOFError, ConnectionError):
        res['err'] = 'CLOSED'   # the server ended with this call queued (kit changed, a failed request)
    except OSError:
        res['err'] = 'BUSY'   # all instances busy or between two calls: retry
    except Exception:   # noqa: BLE001 - any other wire error: the plain guard answers, never a crash block
        res['err'] = 'ERROR'


def ask(tries):
    """Query the warm guard pipe with bounded wait/retries, falling back to plain() when unavailable or busy."""
    import threading
    res = {}
    t = threading.Thread(target=_talk, args=(res,), daemon=True)
    t.start()
    t.join(min(1, max(1, left()) / 4000))   # the usual answer comes in ~10 ms: no settings import (40 ms) before it
    if t.is_alive():   # a slow or queued server: the plain way only while a cold guard (guard.plainMs, learned) still fits before the hook timeout
        pm = param('guard.plainMs')
        fits = left() - pm > 1000
        t.join(max(1, left() - pm if fits else left()) / 1000)   # wall clock: a queued connect never runs past the hook timeout
    if t.is_alive():
        if fits:
            plain(False)
        crashed('timeout', f'no answer from the warm guard in {int((time.time() - T0) * 1000)} ms', 'timeout', 'warm')
    if 'err' in res:
        if tries > 0:
            time.sleep(param('guard.clientRetryMs') / 1000)
            return ask(tries - 1)
        plain(res['err'] in ('ENOENT', 'CLOSED'))   # still no server after the retries: start one
    try:
        r = json.loads(res['line'])
    except ValueError:
        plain(False)
    if not isinstance(r, dict) or r.get('reload') or not isinstance(r.get('code'), int):
        plain(True)
    if r['code'] not in (0, 2) or (r['code'] == 0 and not answer(r.get('out'))):
        plain(False)   # the plain path decides what a crash is
    _exit(r['code'], (r['out'] + '\n') if r.get('out') else '')


# ---- context: Read and SQL calls answered in guard_context.py; the deny, its counter and the Read answer here (owner 2026-11-22: big whole-file Reads and wide SQL results filled agents' context):
# a Read of a text file over guard.readMaxLines lines, guard.readMaxKB or usage.context.bigResultTokens, the usage.context.rereadWatch-th whole Read of one file; a SELECT * over 10 rows or a
# row SELECT without LIMIT <= guard.sqlMaxRows (aggregates, SHOW, DESCRIBE, EXPLAIN pass; a LIMIT x columns past bigResultTokens / 8 cells: a hint). Pins: kit.local.json guard.<key>.
def deny_json(why):
    """The PreToolUse deny answer (every guard: crafty guard, this client, bossy guard-sendmessage)."""
    return json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny', 'permissionDecisionReason': why}},
                      ensure_ascii=False, separators=(',', ':'))


def repeat_why(why, raw, session, agent, cache):
    """The deny repeat counter of every guard (<cache>/guard-repeats.txt): the same call, or one rule guard.repeatStop times in a row
    within guard.repeatWindowSec, leads with a STOP line (tidy-12: 919 repeats in one session); a repeat leads with the deny's e.g. rewrite (tidy-24).
    Returns (why, alert, ref): alert = the coordinator's board text, once a streak, when a subagent goes on after the rewrite: its 5th call in a row
    or later, not one sent together with the last (parallel calls of one message: no answer read between them); else ''."""
    import hashlib
    rf = osp.join(cache, 'guard-repeats.txt')
    rk = f'{session}/{agent}'
    rh = hashlib.md5(f'{why}\n{raw}'.encode('utf-8')).hexdigest().upper()[:12]   # _kit.paths.hash_text's shape
    try:
        with open(rf, encoding='utf-8') as fh:
            old = fh.read().splitlines()
    except OSError:
        old = []
    mine = [x for x in old if x.startswith(f'{rk} ')]
    mf = mine[-1].split(' ') if mine else []
    rn = 1 + int(mf[2]) if mf and mf[1] == rh else 1
    # the same rule back to back with reworded calls (tidy-19: 2446 denials in one session)
    tag = re.search(r'\((base-tool|script-fault|rule) [\w-]+', why)
    rule, now = hashlib.md5((tag.group(0) if tag else re.sub(r'\d+', 'N', why[:60])).encode('utf-8')).hexdigest().upper()[:8], round(time.time(), 1)
    stop, win = int(param('guard.repeatStop')), param('guard.repeatWindowSec')
    rr = 1 + int(mf[4]) if len(mf) > 5 and mf[3] == rule and now - float(mf[5]) < win else 1   # in a row, within the window
    rang = rr > 1 and mf[6:] == ['rang']
    ring = bool(agent) and rr >= 5 and not rang and now - float(mf[5]) >= 1.5   # param-ok: one message's calls come under 1 s apart, an answer to a deny takes 2 s
    keep = [x for x in old if not x.startswith(f'{rk} ')][-200:] + [f"{rk} {rh} {rn} {rule} {rr} {now}{' rang' if rang or ring else ''}"]
    os.makedirs(cache, exist_ok=True)
    with open(rf, 'w', encoding='utf-8', newline='') as fh:
        fh.write(''.join(x + os.linesep for x in keep))
    eg = re.search(r'\be\.g\.\s+(.+?)(?=\s+\((?:base-tool|script-fault|rule) [\w-]+)', why)
    instead = f'send exactly this instead: {eg.group(1)}' if eg else ''
    if rn >= stop or rr >= stop:
        m = re.search(r'\buse (.+?), e\.g\.', why, re.I)
        use = m.group(1) if m else 'another tool or command (the reason below)'
        seen = f'this exact call was denied {rn} times' if rn >= stop else f'this rule denied {rr} of your calls in a row within {win / 60:g} min, reworded or not'
        why = f'kit guard STOP: {seen} and never passes: do not send another like it; {instead or f"use {use}"}. {"" if eg else why}'.rstrip()
    elif instead and (rn >= 2 or rr >= 2):
        why = f'kit guard: denied again; {instead}.'
    alert = ''
    if ring:   # the coordinator steps in (the main session is the coordinator)
        alert = (f"guard: agent {agent} (session {session}) sent {rr} calls in a row that {tag.group(0)[1:] if tag else 'one rule'} denies, the last after it "
                 f'got the rewrite; stop it or give it the rewrite: {why[:600]}')
    return why, alert, f'guard-{rule}'


def deny(why):
    """A deny here is logged and counted like crafty guard's (bossy audit, supervise WATCH, repeat STOP); test runs (no session_id) are not."""
    hi = HOOK if isinstance(HOOK, dict) else {}
    ti = hi.get('tool_input') or {}
    cmd = next((ti[k] for k in ('file_path', 'query', 'sql', 'statement', 'command', 'pattern', 'url') if ti.get(k) is not None), None)
    if cmd is None:
        cmd = f"timeout_ms {ti['timeout_ms']}" if ti.get('timeout_ms') is not None else ''
    cmd = re.sub(r'[\r\n\t]+', ' // ', str(cmd))
    if hi.get('session_id'):
        log_line({'event': 'deny', 'session': str(hi['session_id']), 'agentId': str(hi.get('agent_id') or ''), 'agentType': str(hi.get('agent_type') or ''), 'tool': str(hi.get('tool_name') or ''), 'why': _hide(why, ''), 'cmd': _hide(cmd, '')[:2000]})
        try:
            cache = cache_dir()
            why, alert, ref = repeat_why(why, cmd[:2000], str(hi['session_id']), str(hi.get('agent_id') or ''), cache) if cache else (why, '', '')
            if alert and osp.isfile(str(hi.get('transcript_path') or '')):   # a probe's made-up session has none: it rings nobody
                import subprocess
                kit_proc().spawn_hidden([sys.executable, '-X', 'utf8', osp.join(KIT, 'kitlib', 'bossy', 'bossy.py'), 'board', 'msg', '-From', 'guard', '-To', 'coordinator',
                                         '-Kind', 'rule', '-Ref', ref, '-Text', alert], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:   # noqa: BLE001 - the counter never blocks a deny
            pass
    _exit(0, deny_json(why) + '\n')


def cache_dir():
    """The runtime cache folder (_kit.paths kit_path: CLAUDE_RUNTIME wins, as guard_server.py), '' if the paths map cannot be read."""
    try:
        if osp.dirname(HERE) not in sys.path:
            sys.path.append(osp.dirname(HERE))
        from _kit.paths import kit_path
        return kit_path('cache')
    except Exception:   # noqa: BLE001
        return ''


REWRITE = {}   # image_rule: the Read's file_path becomes its smaller copy; read_rule: its limit the largest allowed


def bypass():
    """True in bypass mode: only there a Read may run rewritten (its allow would skip a permission prompt in any other mode)."""
    return isinstance(HOOK, dict) and str(HOOK.get('permission_mode') or '').lower() == 'bypasspermissions'


def read_out(j, note):
    """The Read hook's stdout: the note as context; a rewritten Read (REWRITE) also allowed with its updated input (the kit's own cache copy: no prompt in any mode)."""
    if not note:
        return ''
    out = {'hookEventName': 'PreToolUse', 'additionalContext': note}
    if REWRITE:
        out.update(permissionDecision='allow', permissionDecisionReason=note, updatedInput=dict(j.get('tool_input') or {}, **REWRITE))
    return json.dumps({'hookSpecificOutput': out}, ensure_ascii=False, separators=(',', ':')) + '\n'


def _num(s):
    try:
        v = float(s)
    except ValueError:
        return 0
    return int(v) if v.is_integer() else v


def _js(n):
    return str(int(n)) if isinstance(n, float) and n.is_integer() else str(n)


_CTX = None


def context():
    """guard_context.py (the Read, image, SQL, Glob, Grep and WebFetch rules) run once in a module bound to this client as its `gc`: run as
    __main__, an `import guard_client` there would load a second copy with its own HOOK, REWRITE and test patches."""
    global _CTX
    if _CTX is None:
        import types
        from importlib.machinery import SourceFileLoader
        f = osp.join(HERE, 'guard_context.py')
        m = types.ModuleType('guard_context')
        m.__file__ = f
        exec(SourceFileLoader('guard_context', f).get_code('guard_context'), m.__dict__)   # its .pyc is cached; this script compiles on every call
        m.gc = sys.modules[__name__]
        _CTX = m
    return _CTX


def __getattr__(name):
    """guard_client.<a guard_context name> (tests, crafty.lib.guard's path_notes, guard_localenv's SECRET_WAYS) resolves in context()."""
    if name.startswith('__'):
        raise AttributeError(name)
    return getattr(context(), name)


# ---- idle: an idle wait over the 5 min prompt-cache life re-writes the whole context on the next call (owner 2026-11-27)
def in_workflow(sub, tp=None):
    """A workflow step agent: its turn end is its final result, so a Monitor notice never reaches it (2026-12-03); its meta file
    sits in subagents/workflows or one folder below (guard_basetools.in_workflow calls this)."""
    tp = str((HOOK or {}).get('transcript_path') or '') if tp is None else tp
    if not sub or not tp:
        return False
    wd = osp.join(re.sub(r'\.jsonl$', '', re.sub(r'[\\/]subagents[\\/].*$', '', tp, flags=re.I), flags=re.I), 'subagents', 'workflows')
    name = f'agent-{sub}.meta.json'.lower()

    def ls(d):
        try:
            return list(os.scandir(d))
        except OSError:
            return []
    for d in [wd] + [e.path for e in ls(wd) if e.is_dir()]:
        for f in (e.path for e in ls(d) if e.name.lower() == name):
            try:
                with open(f, encoding='utf-8-sig') as h:
                    if json.load(h).get('inWorkflowRun') is not False:
                        return True
            except (OSError, ValueError, AttributeError):
                pass
    return False


def wf_wait_sec(fg_max):
    """A workflow step's foreground wait slice: guard.fgTimeoutMaxSec less 30 s, at least 10 (both guards' deny texts)."""
    return max(10, (fg_max or 120) - 30)


WAIT_HOW = ('a long wait is one background command whose exit wakes you: Bash run_in_background true, no timeout (a kit wait verb: bossy.py '
            'land wait, deploy watch, crafty.py pipes -MaxMinutes 55, crafty.py tracker wait, decide wait, envy wait, phoney.py acquire, kit_tests.py; else the command itself), then end your '
            'turn idle; a subagent runs a kit wait verb in the foreground instead. Monitor only for a stream you act on per line (grep --line-buffered){cap}. skills/crew/SKILL.md "Waits"')
ONE_SHOT_RX = (r'(?i)\buntil\b|\bwhile\b[^;]*;[^;]*\bsleep\b|\b(?:land\s+(?:status|wait)|decide\s+(?:watch|wait)|deploy\s+watch|pipes\b|tracker\s+wait|'
               r'wake\s+wait|envy\.py\s+wait|phoney\.py\S*\s+acquire|kit_tests\.py)')


def agent_ttl_sec(agent_type):
    """An agent file whose front matter sets cacheTtl: 1h (dec-set-prompt: TTL per agent) -> 3300 s of warm cap, else 0."""
    if not re.fullmatch(r'[\w-]{1,40}', str(agent_type or '')):
        return 0
    try:
        with open(osp.join(KIT, 'agents', f'{agent_type}.md'), encoding='utf-8') as fh:
            head = fh.read(3000)
    except OSError:
        return 0
    return 3300 if re.search(r'(?m)^\s*cacheTtl:\s*["\']?1h\b', head.split('\n---', 1)[0]) else 0


WAKE_LOOP_RX = r'(?i)\bwake\s+wait\b(?=[^;|&\n]*\s-Loop\b)'   # the coordinator's one stream of wake rows: a line per event, no one-shot


def warm_rule(tn, ti, sub):
    """Monitor on a one-shot wait (every session): denied. Subagents: the warm cap (the main session writes its cache with a 1 h life)."""
    if tn == 'Monitor' and re.search(ONE_SHOT_RX, str(ti.get('command') or '') if sub else re.sub(WAKE_LOOP_RX, '', str(ti.get('command') or ''))) and not in_workflow(sub):   # G3: one notification = a background command
        deny(f'kit guard: a Monitor on a one-shot wait polls a turn per event; {WAIT_HOW.format(cap="")}')
    if tn != 'Monitor' and 'sleep' not in str(ti.get('command') or '').lower():   # nothing below matches: no settings import (40 ms)
        return
    w = param('guard.warmSec') if sub else 0
    if not w:
        return
    if tn == 'Monitor' or re.search(r'(?i)\bsleep\b', str(ti.get('command') or '')):   # only on a wait: one agent-file read
        w = max(float(w), min(1800 if tn == 'Monitor' else 3300, agent_ttl_sec((HOOK or {}).get('agent_type'))))   # Monitor's own deadline: 30 min
    w = _js(w)
    fg = _js(wf_wait_sec(param('guard.fgTimeoutMaxSec')))
    wf_how = (f"you run as a workflow step: ending your turn ends the step with your result as it stands, so a Monitor notice never reaches you. Wait in the "
              f"foreground: a kit wait (decide wait, envy wait), or Bash timeout {fg} bash -c 'until <done>; do sleep 2; done', then Read"
              f" the background command's output file; repeat "
              f"until it exits, then finish the step")
    how = [WAIT_HOW.format(cap=f', timeout_ms <= {_js(float(w) * 1000)} (guard.warmSec: the subagent cache life)')]

    def wf():   # read only on a deny path
        if in_workflow(sub):
            how[0] = wf_how
        return how[0] == wf_how
    if tn == 'Monitor' and wf():
        deny(f'kit guard: {wf_how}')
    tmo = ti.get('timeout_ms')
    if tn == 'Monitor' and float(300000 if tmo is None else tmo) > float(w) * 1000:
        deny(f'kit guard: a Monitor over {w} s outlives your prompt cache (guard.warmSec); a Monitor is no wait: {how[0]}')
    if tn == 'Monitor' and re.match(r'^\s*sleep\s+\d+\s*(;\s*echo\b[^;|&]*)?$', str(ti.get('command') or '')):   # site-fixes-63ym
        deny(f'kit guard: a sleep-only Monitor is no wait (Monitor returns at once). {how[0]}')
    if tn in ('Bash', 'PowerShell') and ti.get('run_in_background') is not True:
        code = re.sub(r'(?ms)<<-?\s*([\'"]?)(\w+)\1[^\n]*\n[\s\S]*?^\s*\2\s*$', '', str(ti.get('command') or ''))
        code = re.sub(r'"(?:\\.|[^"\\])*"|\'[^\']*\'', '""', code)   # heredocs and quoted text are data
        s = 0
        for m in re.finditer(r'(?i)(?:^|[\s;&|(])(?:sleep\s+(\d+(?:\.\d+)?)([smh]?)(?![\w.])|Start-Sleep\s+(?:-s\w*\s+)?(\d+)\b|Start-Sleep\s+-m\w*\s+(\d+))', code):
            v = float(m.group(4)) / 1000 if m.group(4) else float(m.group(3)) if m.group(3) else float(m.group(1)) * {'m': 60, 'h': 3600}.get(m.group(2).lower(), 1)
            s = max(s, v)
        if s > float(w):
            wf()
            deny(f'kit guard: sleep {_js(s)} in the foreground is a poll: {how[0]}')


# ---- main
def main():
    """PreToolUse hook entry point routing Read, Glob, Grep, WebFetch, Monitor, SQL, and warm/plain guard checks."""
    global INPUT, HOOK
    try:
        INPUT = sys.stdin.buffer.read().decode('utf-8')
    except Exception as e:
        crashed('stdin', e)
    if not INPUT.strip():
        _exit(0)
    try:
        HOOK = json.loads(INPUT)
    except ValueError:
        HOOK = None
    j = HOOK if isinstance(HOOK, dict) else {}
    tn = str(j.get('tool_name') or '')
    if tn == 'Read':
        cx = context()
        who = f"{j['session_id']}-{j.get('agent_id') or 'main'}" if j.get('session_id') else ''
        ti, seen = cx.private_rule(j)
        note = '\n'.join(x for x in (seen, cx.read_rule(ti, who), cx.path_notes((j.get('tool_input') or {}).get('file_path'), who, j.get('agent_type'))) if x)
        _exit(0, read_out(j, note))
    if tn == 'Glob':
        _exit(0, context().glob_rule(j.get('tool_input') or {}, str(j.get('cwd') or '')) or '')
    if tn == 'Grep':
        _exit(0, context().grep_rule(j))
    if tn in ('Agent', 'Task'):   # a kitty reads every private file: no other agent starts one
        if str((j.get('tool_input') or {}).get('subagent_type') or '').strip().lower() == 'kitty' and not context().private_reader(j):
            deny('kit guard: only the coordinator and a kitty start a kitty (rule private-file). Kit work or a value you need: bossy.py board msg -To coordinator -Kind question -Text "<what and why>", then go on')
        _exit(0)
    if tn == 'WebFetch':
        context().fetch_rule(j)
        _exit(0)
    warm_rule(tn, j.get('tool_input') or {}, j.get('agent_id'))
    if tn == 'Monitor':
        kit_proc()   # its command runs in a shell too
        from crafty.lib.guard_basetools import KILL_HOW, base_mode, kill_why
        if base_mode('kill') == 'on' and (killed := kill_why(str((j.get('tool_input') or {}).get('command') or ''), cwd=str(j.get('cwd') or ''))):
            deny(f'kit guard: {killed}: {KILL_HOW} (base-tool kill)')
        if not context().private_reader(j):   # its command runs in a shell and prints here
            kit_proc()
            from crafty.lib.guard_localenv import private_command
            if why := private_command(str((j.get('tool_input') or {}).get('command') or ''), str(j.get('cwd') or '')):
                deny(why)
        _exit(0)
    if tn.startswith('mcp__'):
        _exit(0, read_out(j, context().sql_rule(j.get('tool_input') or {})))
    if os.environ.get('KIT_GUARD_WARM') == '0':
        plain(False)
    ask(2)


if __name__ == '__main__':
    try:
        main()
    except SystemExit:
        raise
    except BaseException as e:   # a crash of this client: blocked, never failed open
        import traceback
        crashed('python', ''.join(traceback.format_exception(e))[-600:])
