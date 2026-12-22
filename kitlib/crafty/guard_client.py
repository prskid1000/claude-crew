"""guard_client.py: the PreToolUse hook (settings.json): hands the hook input to the warm guard server over a
named pipe (~0.1 s, no interpreter start); no server, busy, a reload or any error -> this call runs the plain guard (crafty.py guard;
same answer), and a server is started for the next call. Read (+ its path notes), Glob, Grep, WebFetch, SQL (mcp__*) and idle-wait rules are
answered here. Usage: python -X utf8 <kit>/kitlib/crafty/guard_client.py < hook input.
Exit codes: the guard's (0 its answer · 2 blocked); a guard crash (any other exit, non-JSON stdout) = 2, fail-closed (K67),
logged as guard event crash; no answer before the hook timeout = blocked (retry the call), logged as event timeout (path warm | plain).
KIT_GUARD_WARM=0: always the plain path. KIT_GUARD_BYPASS=1 (owner only, while the guard is fixed): a crash lets the call through.
KIT_GUARD_TIMEOUT_MS, KIT_GUARD_SCAN_MB: tests only. Starts on every tool call: stdlib only at the top, the settings layers on use.
Sections: L25-123 crash · L126-209 plain · L212-279 warm · L282-892 context · L895-1029 idle
"""
import hashlib, json, os, re, sys, time
import os.path as osp

T0 = time.time()
HERE = osp.dirname(osp.abspath(__file__))
KIT = osp.dirname(osp.dirname(HERE))
DUE = T0 + (float(os.environ.get('KIT_GUARD_TIMEOUT_MS') or 0) or 29300) / 1000   # before settings.json's hook timeout (30 s)
NAME = 'kit-guard-py-' + hashlib.sha1(KIT.lower().encode('utf-8')).hexdigest()[:12].upper()   # -py-: never a guard_server.py pipe (another wire)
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
    except Exception:
        pass
    h = hashlib.sha1(key.encode('utf-8')).hexdigest()[:12]
    why = re.sub(r'\s+', ' ', re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', str(err or ''))).strip()
    why = re.sub(r'(?i)(bearer|basic|token|passw\w*|secret|api[-_]?key|authoriz\w*|cookie)[^\s=:]*(?:\s*[=:]\s*|\s+)(?:(?:bearer|basic)\s+)?[^\s;]+(?:;\s*[^\s;]+)*;?',
                 r'\1 [redacted]', why)[:160]   # Write-KitLog masks; this line skips it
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
        proc.spawn_hidden(_guard_cmd(True), extra=0x01000000 if os.name == 'nt' else 0, **kw)   # CREATE_BREAKAWAY_FROM_JOB
    except OSError:   # a job without breakaway rights
        proc.spawn_hidden(_guard_cmd(True), **kw)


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
        r = subprocess.run(_guard_cmd(False), input=INPUT.encode('utf-8'), capture_output=True, timeout=ms / 1000)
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


def _talk(res):
    """One request on guard_server.py's wire (multiprocessing.connection, one UTF-8 JSON message each way): res['line'] = the
    reply, else res['err'] = 'ENOENT' | 'CLOSED' | 'BUSY'."""
    from multiprocessing.connection import Client
    try:
        c = Client(address())
    except (FileNotFoundError, ConnectionRefusedError):   # no server, or a dead one's socket
        res['err'] = 'ENOENT'
        return
    except OSError:
        res['err'] = 'BUSY'   # all instances busy or between two calls: retry
        return
    except Exception:   # noqa: BLE001
        res['err'] = 'ERROR'
        return
    try:
        c.send_bytes(json.dumps({'env': ENV, 'input': INPUT}, ensure_ascii=False).encode('utf-8'))
        res['line'] = c.recv_bytes().decode('utf-8', 'replace')   # the caller's join() bounds the time
    except (EOFError, OSError):
        res['err'] = 'CLOSED'   # the server ended with this call queued (kit changed, a failed request)
    except Exception:   # noqa: BLE001 - any other wire error: the plain guard answers, never a crash block
        res['err'] = 'ERROR'
    finally:
        try:
            c.close()
        except OSError:
            pass


def ask(tries):
    """Query the warm guard pipe with bounded wait/retries, falling back to plain() when unavailable or busy."""
    import threading
    # a slow or queued server: the plain way only while a cold guard (guard.plainMs, learned) still fits before the hook timeout
    pm = param('guard.plainMs')
    fits = left() - pm > 1000
    res = {}
    t = threading.Thread(target=_talk, args=(res,), daemon=True)
    t.start()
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


# ---- context: Read and SQL calls answered here (owner 2026-11-22: big whole-file Reads and wide SQL results filled agents' context):
# a Read of a text file over guard.readMaxLines lines, guard.readMaxKB or usage.context.bigResultTokens, the usage.context.rereadWatch-th whole Read of one file; a SELECT * over 10 rows or a
# row SELECT without LIMIT <= guard.sqlMaxRows (aggregates, SHOW, DESCRIBE, EXPLAIN pass; a LIMIT x columns past bigResultTokens / 8 cells: a hint). Pins: kit.local.json guard.<key>.
def deny_json(why):
    """The PreToolUse deny answer (every guard: crafty guard, this client, bossy guard-sendmessage)."""
    return json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny', 'permissionDecisionReason': why}},
                      ensure_ascii=False, separators=(',', ':'))


def repeat_why(why, raw, session, agent, cache):
    """The deny repeat counter of every guard (<cache>/guard-repeats.txt): the same call, or one rule guard.repeatStop times in a row
    within guard.repeatWindowSec, leads with a STOP line (tidy-12: 919 repeats in one session); a repeat leads with the deny's e.g. rewrite (tidy-24).
    Returns (why, alert, ref): alert = the coordinator's board text at the 5th call in a row by a subagent, else ''."""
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
    rule, now = hashlib.md5((tag.group(0) if tag else re.sub(r'\d+', 'N', why[:60])).encode('utf-8')).hexdigest().upper()[:8], int(time.time())
    stop, win = int(param('guard.repeatStop')), param('guard.repeatWindowSec')
    rr = 1 + int(mf[4]) if len(mf) > 5 and mf[3] == rule and now - int(mf[5]) < win else 1   # in a row, within the window
    keep = [x for x in old if not x.startswith(f'{rk} ')][-200:] + [f'{rk} {rh} {rn} {rule} {rr} {now}']
    os.makedirs(cache, exist_ok=True)
    with open(rf, 'w', encoding='utf-8', newline='') as fh:
        fh.write(''.join(x + os.linesep for x in keep))
    eg = re.search(r'\be\.g\.\s+(.+?)(?=\s+\((?:base-tool|script-fault|rule) [\w-]+)', why)
    instead = f'send exactly this instead: {eg.group(1)}' if eg else ''
    if rn >= stop or rr >= stop:
        m = re.search(r'\buse (.+?), e\.g\.', why, re.I)
        use = m.group(1) if m else 'another tool or command (the reason below)'
        seen = f'this exact call was denied {rn} times' if rn >= stop else f'this rule denied {rr} of your calls in a row within {win / 60:g} min, reworded or not'
        why = f'kit guard STOP: {seen} and never passes: do not send another like it; {instead or f"use {use}"}. {why}'
    elif instead and (rn >= 2 or rr >= 2):
        why = f'kit guard: denied again; {instead}. {why}'
    alert = ''
    if rr == 5 and agent:   # once per streak: the coordinator steps in (the main session is the coordinator)
        alert = (f"guard: agent {agent} (session {session}) sent 5 calls in a row that {tag.group(0)[1:] if tag else 'one rule'} denies; "
                 f'stop it or give it the rewrite: {why[:600]}')
    return why, alert, f'guard-{rule}'


def deny(why):
    """A deny here is logged and counted like crafty guard's (bossy audit, supervise WATCH, repeat STOP); test runs (no session_id) are not."""
    hi = HOOK if isinstance(HOOK, dict) else {}
    ti = hi.get('tool_input') or {}
    cmd = next((ti[k] for k in ('file_path', 'query', 'sql', 'statement', 'command', 'pattern', 'url') if ti.get(k) is not None), None)
    if cmd is None:
        cmd = f"timeout_ms {ti['timeout_ms']}" if ti.get('timeout_ms') is not None else ''
    cmd = re.sub(r'[\r\n\t]+', ' // ', str(cmd))[:2000]
    if hi.get('session_id'):
        log_line({'event': 'deny', 'session': str(hi['session_id']), 'agentId': str(hi.get('agent_id') or ''), 'tool': str(hi.get('tool_name') or ''), 'why': why, 'cmd': cmd})
        try:
            cache = cache_dir()
            why, alert, ref = repeat_why(why, cmd, str(hi['session_id']), str(hi.get('agent_id') or ''), cache) if cache else (why, '', '')
            if alert:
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


def seen_lines(who, ext, key, rec=None):
    """One agent's read log (guard-reads/<who><ext>): its prior lines whose part before a tab equals key; rec (when given) appended; a new session prunes (48 h)."""
    cache = cache_dir()
    if not cache:
        return []
    log = osp.join(cache, 'guard-reads', re.sub(r'[^\w.-]', '_', who) + ext)
    try:
        with open(log, encoding='utf-8') as h:
            seen = h.read()
    except OSError:
        seen = ''
    if not seen:
        for d in ('guard-reads', 'shot-view'):
            try:
                for x in os.listdir(osp.join(cache, d)):
                    fx = osp.join(cache, d, x)
                    if os.stat(fx).st_mtime < time.time() - 172800:
                        os.unlink(fx)
            except OSError:
                pass
    if rec is not None:
        try:
            os.makedirs(osp.dirname(log), exist_ok=True)
            with open(log, 'a', encoding='utf-8', newline='\n') as h:
                h.write(rec + '\n')
        except OSError:
            pass
    return [x for x in seen.split('\n') if x.split('\t', 1)[0] == key]


REWRITE = {}   # image_rule: the Read's file_path becomes its smaller copy


def read_out(j, note):
    """The Read hook's stdout: the note as context; a rewritten Read (REWRITE) also allowed with its updated input (the kit's own cache copy: no prompt in any mode)."""
    if not note:
        return ''
    out = {'hookEventName': 'PreToolUse', 'additionalContext': note}
    if REWRITE:
        out.update(permissionDecision='allow', permissionDecisionReason=note, updatedInput=dict(j.get('tool_input') or {}, **REWRITE))
    return json.dumps({'hookSpecificOutput': out}, ensure_ascii=False, separators=(',', ':')) + '\n'


def image_rule(f, who, again=False):
    """A screenshot costs ~2k tokens per read: its browser.viewScale copy first, never the same unchanged image twice in a session;
    again (limit set): the full image, one more look at an unchanged one (3 checky agents re-read one 3-5x with limit: 1, supervise 2026-12-09)."""
    cache = cache_dir()
    if not cache:
        return
    try:
        mt = os.stat(f).st_mtime * 1000
    except OSError:
        return
    rf = osp.abspath(f).lower()
    view = osp.join(cache, 'shot-view', hashlib.sha1(rf.encode('utf-8')).hexdigest()[:10] + '-' + re.sub(r'\.\w+$', '', re.sub(r'^.*[\\/]', '', f)) + '.jpg')   # ui_checks view_copy: same key
    if rf != view.lower() and not again:
        try:
            if os.stat(view).st_mtime * 1000 >= mt - 5000:
                vk = f'{osp.abspath(view).lower()}|{int(os.stat(view).st_mtime * 1000 + 0.5)}'   # the copy is counted like an image read: never the same one again
                if who and seen_lines(who, '.txt', vk):
                    deny(f'kit guard: you already read this screen ({view}) in this session (unchanged; its image is in your context): use what you saw or noted (crafty.py checkpoint -Notes)')
                if who:
                    seen_lines(who, '.txt', vk, vk)
                REWRITE['file_path'] = view   # runs as the smaller copy: a deny cost 51 retries in 2 h (bossy audit 2026-12-14)
                return f'kit guard: ran as the smaller copy {view} (browser.viewScale, ~40% fewer image tokens); the full image (small text): the same Read with limit: 1'
        except OSError:
            pass
    key = f'{rf}|{int(mt + 0.5)}'
    n = len(seen_lines(who, '.txt', key)) if who else 0
    if n > int(again):
        deny(f'kit guard: you already read {f} {n}x in this session (unchanged; its image is in your context): use what you saw or noted (crafty.py checkpoint -Notes)'
             + ('' if again else '; to look again (after a compaction, a detail): Read it with limit: 1, once'))
    if who:
        seen_lines(who, '.txt', key, key)


SECRET_WAYS = ("Instead: names + tenants: pokey.py user list -Target <t> · a call: pokey.py api -Target <t> -As <login> -Method GET -Path '/...' · "
               "a browser: b.session(target=..., as_=...) · an app: pokey.py ui login -Target <t> -As <login> · none fits: pokey.py user create -Target <t> "
               "-Name <login> -Role <role> · keys: kitbag.py audit config")   # rule secrets: lib/guard_localenv.py imports it


def secret_paths():
    """_kit.vendors.secret_store.secret_paths() without the vendor imports: targets.local.json + secrets.<store>.paths, as
    lowercase '/' paths (a relative one: also under the kit, and any folder's tail); unreadable settings: targets.local.json alone."""
    ps = ['skills/pokey/targets.local.json']
    try:
        kc = _kc()
        cfg_at, cfg = kc.cfg_at, kc.kit_config(KIT)
        more = cfg_at(cfg, f"secrets.{str(cfg_at(cfg, 'secrets.store') or 'file').lower()}.paths") or []
        ps += [more] if isinstance(more, str) else list(more)
    except Exception:   # noqa: BLE001 - the default file stays denied
        pass
    ps = [osp.expanduser(str(x)) for x in ps if x]
    ps += [osp.join(KIT, x) for x in ps if not osp.isabs(x)]   # '../keys.json': next to the kit
    return [p for p in dict.fromkeys(osp.normpath(x).replace('\\', '/').strip('/').lower() for x in ps) if p not in ('', '.') and not p.startswith('../')]


def _num(s):
    try:
        v = float(s)
    except ValueError:
        return 0
    return int(v) if v.is_integer() else v


def _js(n):
    return str(int(n)) if isinstance(n, float) and n.is_integer() else str(n)


def _scan_range(f, size, frm, upto, cap=0):
    """(lines, bytes, fit, big) of a range, long lines in full (Read returns them whole: a 41-line range of 35 KB cost 8.9k tokens); fit: its
    leading lines within cap bytes, big: the first line alone over it (0 none); past KIT_GUARD_SCAN_MB scanned: sized by the mean line seen, fit None."""
    n, by, lb, lines, seen, done, fit, big = 1, 0, 0, 0, 0, False, 0, 0
    scan_max = (float(os.environ.get('KIT_GUARD_SCAN_MB') or 0) or 64) * 1024 * 1024
    with open(f, 'rb') as h:
        while not done and seen < scan_max:
            buf = h.read(1 << 20)
            if not buf:
                break
            i = 0
            while i < len(buf):
                j = buf.find(b'\n', i)
                seg = (j if j >= 0 else len(buf) - 1) - i + 1
                if n >= frm:
                    lb += seg
                    if j >= 0:
                        lines += 1
                        by += lb
                        if cap and not big and lb + 8 > cap:
                            big = n
                        if cap and fit == lines - 1 and by + 8 * lines <= cap:
                            fit = lines
                        lb = 0
                if j < 0:
                    break
                n += 1
                i = j + 1
                if n >= upto:
                    done = True
                    break
            seen += len(buf)
    if not done and seen < size:
        lines = upto - frm
        by, lb, fit = round(lines * seen / n), 0, None
    return lines, by + lb, fit, big


def read_rule(ti, who=''):
    """Enforce read limits on secret files, duplicate screenshot reads, oversized kit scripts, and token budgets."""
    f = str(ti.get('file_path') or '')
    # the secret store's files: settings.json's deny covers Claude Code's Read of targets.local.json; this covers every file and CLI
    forms = {re.sub(r'(::\$\w+|[. ]+)$', '', osp.normpath(x)).replace('\\', '/').lower() for x in ((f, osp.realpath(f)) if f else ())}   # Windows aliases, links
    if any(x == p or x.endswith('/' + p) for x in forms for p in secret_paths()):
        deny(f'kit guard: {f} holds test logins and secrets (secrets.store): never read or print it. {SECRET_WAYS}')
    if f and re.search(r'(?i)\.(png|jpe?g|webp)$', f):
        note = image_rule(f, who, ti.get('limit') is not None)
        if note:
            return note
    if not f or ti.get('pages') or re.search(r'(?i)\.(png|jpe?g|gif|webp|bmp|ico|svg|pdf|ipynb)$', f):
        return None
    max_l, max_kb, max_t = param('guard.readMaxLines'), param('guard.readMaxKB'), param('usage.context.bigResultTokens')
    kb = lines = nbytes = big = 0
    fit_n = None
    bpt = 3 if f.lower().endswith('.json') else 4   # JSON tokenizes at ~3 bytes a token (a 22 KB spec.json Read cost 8.3k tokens)
    cap_b = min(max_t * bpt if max_t else 1e12, max_kb * 1024 if max_kb else 1e12)
    ranged = ti.get('offset') is not None or ti.get('limit') is not None
    try:
        frm = max(1, int(float(ti.get('offset') or 1)))
        upto = frm + (int(float(ti.get('limit') or 0)) if ti.get('limit') is not None else 2000)   # no limit: the Read tool's 2000 lines
    except (TypeError, ValueError):
        frm, upto = 1, 2001
    rf = osp.abspath(f)
    # a kit script is run, not read (owner 2026-11-26): the live kit's only (a kit worktree's copy is kitty's and revy's work)
    whole = ti.get('limit') is None and frm <= 1   # offset 1 with no limit reads it all
    if whole and rf.lower().startswith(KIT.lower() + os.sep) and re.match(r'(?i)^(skills|kitlib|workflows|scripts)[\\/](?!.*node_modules[\\/]).*\.(ps1|py|m?js)$', rf[len(KIT) + 1:]):
        cap = param('guard.kitScriptLines')
        try:
            with open(f, 'rb') as h:
                n = h.read().count(b'\n')
        except OSError:
            return None
        if cap and n > cap:
            deny(f'kit guard: {f} is a kit script ({n} lines): run it, never read it whole: its top 40 lines (Read limit 40) hold the usage, the verbs '
                 'and the Sections: map; then only the section you need (offset / limit)')
    try:
        st = os.stat(f)
        if not osp.isfile(f):
            return None
        if not ranged:
            nbytes, kb = st.st_size, int(st.st_size / 1024 + 0.5)
            if not (max_kb and kb > max_kb):   # size first: a huge log is never read here
                with open(f, 'rb') as h:
                    lines = h.read().count(b'\n')
        else:
            lines, nbytes, fit_n, big = _scan_range(f, st.st_size, frm, upto, int(cap_b))
            kb = int(nbytes / 1024 + 0.5)
    except OSError:
        return None
    tok = int((nbytes + 8 * lines) / bpt + 0.5)   # lib/usage.py's sizing: text + a line-number prefix per line, / bytes per token
    fit = int(min(max_l or 1e9, cap_b // (nbytes / lines + 8) if fit_n is None else fit_n)) if ranged and lines and nbytes else 0
    if (max_l and lines > max_l) or (max_kb and kb > max_kb) or (max_t and tok > max_t):
        rng = f' lines {frm}-{frm + lines - 1}' if ranged else ''
        long_line = f'line {big} alone is over the cap (Read returns it whole): Grep -o a pattern on it, or kitbag.py shape for a JSON'
        how = (f'Read offset {frm} with limit {fit} or less' + (f'; {long_line}' if big else '')) if fit else long_line if big else f'kitbag.py shape {f} prints its tree, then Grep the key you need or Read a range (a task spec: devtools.py spec show <task> --rules | --ids S1 | --part <name>)' if f.lower().endswith('.json') else "read its section map (top 40 lines; a .md without one: Grep '^#' for its headings) then the range you need (offset / limit)"
        deny(f"kit guard: {f}{rng} is {f'{lines} lines / ' if lines else ''}{kb} KB / ~{tok} tokens (cap {_js(max_l)} lines / {_js(max_kb)} KB / {_js(max_t)} tokens: "
             f'usage.context.bigResultTokens, skills/crew/SKILL.md "File inspection"): {how}; note what you need from it once (crafty.py checkpoint -Notes; a lasting fact: kitbag.py note save)')
    hint, top = None, b''   # a whole Read of a mapped file (owner 2026-12-08: lazy loading): one line, never a block
    if whole and lines > 40:
        try:
            with open(f, 'rb') as h:
                top = b''.join(h.readline() for _ in range(40))
        except OSError:
            pass
    if re.search(rb'(?m)^(?:#|//)?\s*Sections: L\d+(?:-\d+)? ', top):
        hint = f'kit guard: {f} has a Sections: map in its top lines: next time Read only the section you need (offset / limit)'
    # whole re-reads: a note one read before usage.context.rereadWatch, a deny from it (notes alone left 4 agents at 3+ re-reads, supervise 2026-12-06);
    # an open-ended Read (no limit) counts per offset: offset 1 is whole (checky polled task .output files with offset 1, supervise 2026-12-09)
    rr_w = param('usage.context.rereadWatch')
    if (ranged and ti.get('limit') is not None) or not who or not rr_w:
        return hint
    rr_w = max(3, int(rr_w))   # learned value: a deny never before the 3rd whole read (the note needs the read before)
    key, what = rf.lower() + (f'@{frm}' if frm > 1 else ''), 'whole Read' if frm <= 1 else f'Read from line {frm}'
    prev = seen_lines(who, '.whole.txt', key)
    n, seen_n = len(prev) + 1, ([int(x.split('\t')[1]) for x in prev if re.match(r'^[^\t]*\t\d+$', x)] or [None])[-1]
    if n >= rr_w:
        at = f'Read offset {frm + seen_n} (the lines after your last read; {lines} now)' if seen_n is not None else f'Read only its new lines (offset / limit; {lines} now)'
        deny(f'kit guard: {what} {n} of {f} by you (Reads with a limit are not counted): a growing log or task output: {at}, or wait on it with Monitor; '
             'any other file: use the facts you noted (crafty.py checkpoint -Notes) or Read the range you need (offset / limit)')
    seen_lines(who, '.whole.txt', key, f'{key}\t{lines}')
    if n > 1 and n >= rr_w - 1:
        return (f'kit guard: {what} {n} of {f} by you ({lines} lines now; whole Read {_js(rr_w)} is denied): a growing log: next time Read offset {frm + lines} '
                'or Monitor; another file: note its facts once (crafty.py checkpoint -Notes), then ranges')
    return hint


def path_notes(f, who, agent_type):
    """The path notes of a Read (_kit.notes.inject_path); the notes index lists none (or no index yet): no import, ~1 ms; never blocks a Read."""
    try:
        with open(osp.join(cache_dir() or '?', 'notes-index.json'), encoding='utf-8') as h:
            if not f or not who or not json.load(h).get('path'):
                return ''
        sys.path.insert(0, osp.dirname(HERE))
        from _kit import notes
        return notes.inject_path(f, who, str(agent_type or ''), KIT)
    except Exception:
        return ''


def _blank(t):
    """Paren bodies blanked (same length): the top level only (subqueries, CTE bodies return no rows to the agent)."""
    d, o = 0, []
    for ch in t:
        if ch == ')':
            d -= 1
        o.append(' ' if d > 0 else ch)
        if ch == '(':
            d += 1
    return ''.join(o)


def sql_rule(ti):
    """Block un-limited SQL SELECT queries or wide SELECT * queries exceeding guard.sqlMaxRows."""
    q0 = str(ti.get('query') or ti.get('sql') or ti.get('statement') or '')
    if not q0.strip():
        return
    q1 = re.sub(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`", 'x', q0)
    q1 = re.sub(r'--[^\n]*|#[^\n]*|/\*[\s\S]*?\*/', ' ', q1).strip()
    sh = re.match(r'(?i)^show\s+(?:full\s+)?(databases|schemas|tables)\b(.*)$', q1, re.S)   # a bare tenant list was ~12k tokens (223 calls to 12-17)
    if sh and not re.search(r'(?i)\b(like|where)\b', sh.group(2)):
        deny(f"kit guard: SHOW {sh.group(1).upper()} lists every one: filter it, e.g. SHOW {sh.group(1).upper()} LIKE '%<part>%'")
    if not re.match(r'(?i)^\(?\s*(select|with)\b', q1):
        return
    base = q1
    m = _blank(base)
    if not re.sub(r'[()\s;]', '', m):   # the whole query in parens
        base = re.sub(r'^\(\s*|\s*\)\s*;?\s*$', '', q1)
        m = _blank(base)
    q, mx = re.sub(r'\(\s*\)', '()', m), param('guard.sqlMaxRows')
    lim = re.search(r'(?i)\blimit\s+(?:\d+\s*,\s*)?(\d+)\s*(?:offset\s+\d+\s*)?(?:for\s+update\s*|lock\s+in\s+share\s+mode\s*)?;?\s*$', q)
    star = int(param('guard.sqlStarRows'))
    if re.search(r'(?i)\bselect\s+(?:distinct\s+)?(?:[\w]+\.)?\*', q) and not (lim and int(lim.group(1)) <= star):
        deny(f'kit guard: SELECT * pulls every column into your context: name the columns you need (DESCRIBE <table> first), or look at a few rows with LIMIT <= {star}')
    sels = list(re.finditer(r'(?is)\bselect\s+(?:distinct\s+)?([\s\S]*?)\bfrom\b', m))
    s0, s1 = sels[-1].span(1) if sels else (0, -1)
    items, tops, at = [], [], s0
    for i in range(s0, s1 + 1):
        if i == s1 or m[i] == ',':
            items.append(base[at:i])
            tops.append(m[at:i])   # paren bodies blanked: SUM(EXISTS(SELECT ..)) stays one aggregate
            at = i + 1
    if lim:
        if mx and int(lim.group(1)) > mx:
            deny(f'kit guard: LIMIT {lim.group(1)} is over {_js(mx)} rows (guard.sqlMaxRows): aggregate (COUNT, GROUP BY) or page with a smaller LIMIT')
        cap = int(param('usage.context.bigResultTokens') or 0) // 8   # ~8 tokens a cell: rows x columns past it is a result over the big-result line
        if cap and int(lim.group(1)) * max(1, len(items)) > cap:
            return f'kit guard: LIMIT {lim.group(1)} x {len(items)} columns is ~{int(lim.group(1)) * len(items) * 8} tokens (usage.context.bigResultTokens): fewer columns or a smaller LIMIT, or aggregate'
        return None
    if not sels or not mx:
        return None   # no FROM: one row; guard.sqlMaxRows 0: no row cap
    agg = r'(?i)\b(count|sum|min|max|avg|group_concat|bit_and|bit_or|std|stddev\w*|variance|var_(pop|samp))\s*\('
    if all(re.search(agg, t) or (re.search(agg, x) and not re.search(r'(?i)\bselect\b', x)) for x, t in zip(items, tops)) and not re.search(r'(?i)\bgroup\s+by\b', q):
        return   # every item an aggregate and no GROUP BY: one row
    deny(f'kit guard: a row query without LIMIT can fill your context: add LIMIT <= {_js(mx)} (guard.sqlMaxRows), or aggregate (COUNT, GROUP BY ... LIMIT)')


def glob_rule(ti, cwd=''):
    """Deny a Glob matching guard.globMaxHits+ runtime files (from the tree, inside it, or recursive from a folder above it): up to
    100 long paths, 6-11k tokens a call (usage -Context 12-15..12-21); a small folder lists whole (guard log 12-21: 21 denied **/* of item folders)."""
    segs = str(ti.get('pattern') or '').replace('\\', '/').split('/')
    i = next((n for n, s in enumerate(segs) if re.search(r'[*?[{]', s)), len(segs))   # the literal folders before the first wildcard
    lit = '/'.join(segs[:i])
    folder = osp.normpath(lit if osp.isabs(lit) else osp.join(str(ti.get('path') or cwd or os.getcwd()), lit)).replace('\\', '/')
    tail = '/'.join(segs[i:])
    if not tail:
        return None
    if osp.dirname(HERE) not in sys.path:
        sys.path.append(osp.dirname(HERE))
    from _kit.paths import runtime_dir
    rt, at = osp.join(osp.normcase(runtime_dir()), ''), osp.join(osp.normcase(osp.abspath(folder)), '')   # a drive root keeps one separator
    above = '**' in tail and rt.startswith(at) and not at.startswith(rt)
    repos = _child_repos(folder) if '**' in tail and re.search(r'[*?[{]', tail.split('/')[-1]) and not at.startswith(rt) else []   # **/<exact name>: one path a repo
    if len(repos) >= 2:   # a folder above several repos: up to 100 paths, 7-9k tokens (usage -Context 12-21: the workspace root)
        deny(f'kit guard: Glob {tail} over {folder} walks {len(repos)} repos (~8k tokens): Glob in one, e.g. Glob pattern "{tail}" path {folder}/{repos[0]} '
             f"(repos: {', '.join(repos[:6])})")
    if above:
        import fnmatch
        down = _fold(osp.relpath(rt[:-1], folder).replace('\\', '/')).split('/')
        lead = lambda a: [_fold(s) for s in a.split('/')[:next((n for n, s in enumerate(a.split('/')) if '**' in s), None)] if s]   # up to the first segment holding ** (.r**/ is * there)
        if not any(all(fnmatch.fnmatchcase(d, s) for d, s in zip(down, lead(a))) for a in _brace_alts(tail)):
            return None   # its fixed lead (repo-*/**) never enters the runtime tree: no runtime hit, no walk
    if at.startswith(rt) or above:
        rel = _fold(osp.relpath(folder, rt).replace('\\', '/')) if not above else ''
        rel = '' if rel == '.' else rel
        idx = None if rel.count('/') >= 2 else _runtime_index(rt[:-1], _index_stale(rt[:-1], rel))   # 3+ deep or no fresh index: the live walk
        bound = _index_bound(idx, rel, tail) if idx is not None else None   # an upper bound: index names its last part matches
        cap = glob_max_hits()
        if bound is not None and sum(bound.values()) < cap:
            return None
        exact = bound is not None and re.fullmatch(r'(\*\*/)+[^/]+', tail) and not rel   # **/<name part> over the whole tree: the bound is the count
        hits = bound if exact else _runtime_hits(folder, tail, rt[:-1] if above else folder)
        if hits is None or sum(hits.values()) >= cap:   # out of time with a 60+ bound: refused, never let through
            src = hits if hits is not None else bound
            top = ', '.join(f'{k} ({n})' for k, n in src.most_common(3)) if src else 'a tree too big to count in time'
            nameless = not re.search(r'[\w-]', re.sub(r'\.[\w{},]+$', '', tail.split('/')[-1]))
            fix = (f'that count is the overview: Glob one folder named there with a name part, e.g. Glob pattern "**/*<name>*.json" path {folder}/<folder>'
                   if nameless else 'narrow the folder (your own: crafty.py dir -Agent <id>) or the name part')
            deny(f'kit guard: Glob {tail} over {folder} matches {"up to " if hits is None else ""}{cap}+ runtime files (most under {top}; ~8k tokens): {fix}')


def glob_max_hits():
    """guard.globMaxHits: the Glob tool lists up to 100 paths; 60 long runtime paths are ~5k tokens (usage -Context 12-18..12-21)."""
    return int(param('guard.globMaxHits'))


def grep_rule(j):
    """A content Grep with no head_limit runs capped at guard.grepMaxLines (the tool's own default is 250; the tool prints its pagination line
    when cut). Lines past 60 were 18M token-calls in 2 days; capped calls paged again in 1% of cases (kitty-ctxcut-4). head_limit 0: all lines."""
    ti = j.get('tool_input') or {}
    if ti.get('output_mode') != 'content' or ti.get('head_limit') is not None:
        return ''
    p = osp.normpath(osp.abspath(str(ti.get('path') or j.get('cwd') or os.getcwd()))).replace('\\', '/').lower()
    ws = osp.normpath(osp.dirname(KIT)).replace('\\', '/').lower().rstrip('/') + '/'
    if not (p + '/').startswith(ws) or any(p == s or p.endswith('/' + s) for s in secret_paths()):
        return ''   # outside the workspace or a secret file: the allow would skip its permission prompt or deny rule
    cap = int(param('guard.grepMaxLines'))
    if cap <= 0:
        return ''
    return json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'allow', 'permissionDecisionReason': f'guard.grepMaxLines {cap}',
                                              'updatedInput': dict(ti, head_limit=cap)}}, ensure_ascii=False, separators=(',', ':')) + '\n'

RAW_MD_HOSTS = r'(?:code|docs)\.claude\.com|docs\.anthropic\.com'   # hosts whose .md pages WebFetch passes through whole (usage -Context 12-22); others run the prompt


def fetch_rule(j):
    """A WebFetch of a Markdown or text page (.md, .mdx, .txt) on a host serving raw Markdown comes back whole, its prompt not applied (docs pages: 6-12k tokens,
    usage -Context 12-22): the first ask per url by an agent with Bash is denied with the file route (curl -o, Grep the headings, Read the range); the same ask again passes."""
    url = str((j.get('tool_input') or {}).get('url') or '')
    m = re.match(r'(?i)^https?://(?:' + RAW_MD_HOSTS + r')(?::\d+)?/[^?#\s]*?([^/?#\s]+\.(?:md|mdx|txt))(?:[?#]|$)', url)
    at = str(j.get('agent_type') or '')
    if not m or not j.get('session_id') or not re.fullmatch(r'[\w-]*', at) or not cache_dir():   # no read log: a deny could never turn into a pass
        return
    if at:   # a built-in agent without a kit file, or a kit agent without Bash: nothing cheaper to offer
        try:
            with open(osp.join(KIT, 'agents', f'{at}.md'), encoding='utf-8') as h:
                if not re.search(r'(?m)^tools:.*\bBash\b', h.read(2000)):
                    return
        except OSError:
            return
    who = f"{j['session_id']}-{j.get('agent_id') or 'main'}"
    if seen_lines(who, '.fetch.txt', url, url):
        return
    deny(f'kit guard: {url} is a Markdown / text page: WebFetch returns it whole and ignores your prompt (docs pages 6-12k tokens). Read only the section: '
         f'curl -s {url} -o <dir>/{m.group(1)} (<dir>: crafty.py dir -Agent <your RUN-ID, main in the main session>, written with forward slashes), Grep pattern "^#" -n on that file for its headings, then Read '
         'that heading\'s range (offset / limit). Asking the same WebFetch again passes')
# guard.globIndexSec: one ~1.4 s runtime name index walk per 10 min serves every Glob (review 12-21: a walk per Glob, load-dependent).
# Its gap: files added 5+ levels deep within that age (a folder 3+ deep walks live; _index_stale reads 3 levels).


def _child_repos(folder):
    """The child folders holding a .git, when folder itself is in no repo (a workspace root); [] inside a repo or unreadable."""
    if _in_repo(folder):
        return []
    try:
        with os.scandir(folder) as it:
            return sorted(e.name for e in it if e.is_dir(follow_symlinks=False) and osp.exists(osp.join(e.path, '.git')))
    except OSError:
        return []


def _in_repo(folder):
    up = folder
    while not osp.exists(osp.join(up, '.git')):
        if osp.dirname(up) == up:
            return False
        up = osp.dirname(up)
    return True


def _fold(p):
    return p.lower() if os.name == 'nt' else p   # Windows paths match in any case


def _brace_alts(s):
    m = re.search(r'\{([^{}]*)\}', s)
    return [y for a in m.group(1).split(',') for y in _brace_alts(s[:m.start()] + a + s[m.end():])] if m else [s]


def _index_stale(rt, rel):
    """A folder on the Glob's path, or below it to 3 levels deep in the tree, changed after the index was written: files it has not seen."""
    try:
        t = osp.getmtime(osp.join(cache_dir() or '?', 'glob-index.json')) + 1   # +1: its own write in cache/
        parts = [p for p in rel.split('/') if p]
        if any(osp.getmtime(osp.join(rt, *parts[:i])) > t for i in range(len(parts) + 1)):
            return True
        todo = [(osp.join(rt, *parts), len(parts))]   # the folders below it, to 3 deep in the tree (the index keys): new files there
        while todo:
            d, depth = todo.pop()
            with os.scandir(d) as it:
                for e in it:
                    if depth < 3 and e.is_dir(follow_symlinks=False):
                        if e.stat().st_mtime > t:
                            return True
                        todo.append((e.path, depth + 1))
        return False
    except OSError:
        return False   # no index yet: _runtime_index builds it


def _runtime_index(rt, fresh=False):
    """{first three runtime folders ('.' = its top files; Windows: lowercase): {lowercase file name: count}}, rebuilt when older than
    guard.globIndexSec or fresh (a folder on the Glob's path changed), one process at a time (lock); None: another process rebuilds it
    and the old one is stale or missing (the caller walks live)."""
    cache = cache_dir()
    if not cache:
        return None   # no cache folder: the caller walks live
    f = osp.join(cache, 'glob-index.json')
    old = None
    try:
        young = time.time() - osp.getmtime(f) < param('guard.globIndexSec') and not fresh
        with open(f, encoding='utf-8') as h:
            old = json.load(h)
        if young:
            return old
        old = None   # stale: never a bound
    except (OSError, ValueError):
        pass
    lock = f + '.lock'
    try:
        if osp.isfile(lock) and time.time() - osp.getmtime(lock) > 30:
            os.remove(lock)   # a rebuild that died
        os.makedirs(osp.dirname(f), exist_ok=True)
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except OSError:
        return old   # another process rebuilds it
    try:
        idx = {}
        for root, dirs, files in os.walk(rt):
            d = idx.setdefault(_fold('/'.join(osp.relpath(root, rt).replace('\\', '/').split('/')[:3])), {})
            for n in files:
                d[n.lower()] = d.get(n.lower(), 0) + 1
        with open(f'{f}.{os.getpid()}.tmp', 'w', encoding='utf-8') as h:
            json.dump(idx, h, separators=(',', ':'))
        os.replace(f'{f}.{os.getpid()}.tmp', f)
        return idx
    except OSError:
        return old
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


def _index_bound(idx, rel, tail):
    """Counter(index key: files whose name matches tail's last part) under rel ('': the whole tree, else at most 2 deep): >= the real hits."""
    import fnmatch
    from collections import Counter
    rx = re.compile('|'.join(fnmatch.translate(a.split('/')[-1].lower()) for a in set(_brace_alts(tail))))
    out = Counter()
    for k, names in idx.items():
        if not rel or k == rel or k.startswith(rel + '/'):
            n = sum(c for name, c in names.items() if rx.match(name))
            if n:
                out[k] = n
    return out


def _runtime_hits(folder, tail, base, secs=1.5):   # the live runtime tree (220k files) walks in ~1.3 s
    """Counter(first folder under base: files under base that Glob tail from folder matches), up to guard.globMaxHits within secs;
    None: out of time or no translate (no guess)."""
    import glob
    from collections import Counter
    if not hasattr(glob, 'translate'):
        return None
    rx = [re.compile(glob.translate(a, recursive=True, include_hidden=True), re.I if os.name == 'nt' else 0) for a in set(_brace_alts(tail))]
    deep, hits, t0, cap = '**' in tail, Counter(), time.monotonic(), glob_max_hits()
    for root, dirs, files in os.walk(base):
        if time.monotonic() - t0 > secs:
            return None
        rel = osp.relpath(root, folder).replace('\\', '/')
        rel = '' if rel == '.' else rel + '/'
        if not deep and rel.count('/') >= tail.count('/'):
            dirs[:] = []
        for f in files:
            if any(r.match(rel + f) for r in rx):
                hits[osp.relpath(root, base).replace('\\', '/').split('/')[0]] += 1
                if sum(hits.values()) >= cap:
                    return hits
    return hits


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
            'turn idle. Monitor only for a stream you act on per line (grep --line-buffered){cap}. skills/crew/SKILL.md "Waits"')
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


def warm_rule(tn, ti, sub):
    """Monitor on a one-shot wait (every session): denied. Subagents: the warm cap (the main session writes its cache with a 1 h life)."""
    if tn == 'Monitor' and re.search(ONE_SHOT_RX, str(ti.get('command') or '')) and not in_workflow(sub):   # G3: one notification = a background command
        deny(f'kit guard: a Monitor on a one-shot wait polls a turn per event; {WAIT_HOW.format(cap="")}')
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
        who = f"{j['session_id']}-{j.get('agent_id') or 'main'}" if j.get('session_id') else ''
        note = '\n'.join(x for x in (read_rule(j.get('tool_input') or {}, who), path_notes((j.get('tool_input') or {}).get('file_path'), who, j.get('agent_type'))) if x)
        _exit(0, read_out(j, note))
    if tn == 'Glob':
        _exit(0, glob_rule(j.get('tool_input') or {}, str(j.get('cwd') or '')) or '')
    if tn == 'Grep':
        _exit(0, grep_rule(j))
    if tn == 'WebFetch':
        fetch_rule(j)
        _exit(0)
    warm_rule(tn, j.get('tool_input') or {}, j.get('agent_id'))
    if tn == 'Monitor':
        _exit(0)
    if tn.startswith('mcp__'):
        _exit(0, read_out(j, sql_rule(j.get('tool_input') or {})))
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
