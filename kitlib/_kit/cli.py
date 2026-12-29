"""Entry CLI (_kit.cli.run_verb, stop): -Flag style flags on Python functions with structured exit codes.

A verb is a function; its parameters are the flags: `def board(sub: Literal['join', 'show'] = '', *, agent='', run='', claims: bool = False,
mrs: list = None)` takes `board join -Agent a -Run r -Claims -Mrs a,b`. Matching: case-insensitive, `_` ignored (auto_fix = -AutoFix),
aliases (@aliases), a unique prefix; `-X:v` inline; bool = switch (`-X:$false`, `-X false`); list = every value up to the next flag, split on ',' (@whole: kept whole);
a scalar given several words joins them with ' '; `-Run '-hm-1121'` (inner dash or digit, no such flag) is a value; `--` ends flags.
Exit codes: 0 ok · 1 crash ('<verb> FAILED: ...') · 2 usage (unknown / ambiguous / missing flag, bad set value, stop()) · a verb's int.
Each call logs calls start / end {pid, args | rc, ms, error} (quiet verbs: none).
Sections: L19-79 verbs · L82-242 parse · L245-375 run · L378-405 dispatch"""
import contextlib, importlib, inspect, os, re, sys, time, types, typing

from . import log
from .wake import post_verb

PENDING = 'pending'   # VERBS value 'pending:<area>': not ported yet -> exit 2 with the area that owns it
ON_ERROR = None       # $KitVerbOnError: an entry's fn(exc) run after a crash is logged, before 'FAILED' (e.g. a lease release)


# ---- verbs: refusals and decorators
class Stop(Exception):
    def __init__(self, msg, code=2, usage=False):
        super().__init__(msg)
        self.msg, self.code, self.usage = msg, code, usage   # usage: a binding error (adds ' Usage: <its line>')


def since(text, at=None):
    """clock.since for a verb's -Since: bad text stops it with the one usage line, exit 2."""
    from . import clock
    try:
        return clock.since(text, at)
    except ValueError as e:
        stop(str(e))


def stop(msg, code=2):
    """Raise Stop to refuse/exit cleanly with stderr message, calls log entry, and exit code."""
    raise Stop(msg, code)


def no_preview(verb, others):
    """Refuse -DryRun for a verb without a preview, before it changes anything: taken in silence, `wt remove -DryRun` removed the worktree."""
    stop(f'{verb} has no -DryRun: nothing changed (a preview: {others}); without -DryRun it runs for real')


MACHINE_ONLY = {'artefact': 'a run belongs to a machine; the shared record is the tracker / MR',
                'log': 'logs stay on this machine; an org roll-up is an owner-asked later step'}


def machine_level(level, what):
    """-Level on an artefact or log verb (notes-design.md section 1 matrix): validation only; any level but machine -> exit 2."""
    if level and str(level).lower() != 'machine':
        raise Stop(f'-Level {level}: machine only ({MACHINE_ONLY[what]})', 2, usage=True)


def fail(fn, msg):
    """Raise `<Fn> FAILED: <msg>` with exit code 1 cleanly without Python traceback framing."""
    raise Stop(f'{fn} FAILED: {msg}', 1)


def aliases(**names):
    """@aliases(run_id=['Id']): extra flag names per parameter."""
    def wrap(fn):
        fn.__kit_aliases__ = {k: [a.lower() for a in v] for k, v in names.items()}
        return fn
    return wrap


def whole(*names):
    """@whole('options'): these list flags keep each value whole (a label may hold a comma); others split on ','."""
    def wrap(fn):
        fn.__kit_whole__ = set(names)
        return fn
    return wrap


def quiet(fn):
    """No calls lines (guards: their denials log themselves; shells)."""
    fn.__kit_quiet__ = True
    return fn


# ---- parse: bind CLI tokens into positional + named arguments
def _norm(s):
    return s.replace('_', '').replace('-', '').lower()


def flag(name):
    """A parameter's -Flag name: auto_fix -> AutoFix (messages name flags this way)."""
    return ''.join(w[:1].upper() + w[1:] for w in name.strip('_').split('_'))


def _unopt(a):
    """Optional[X] / X | None -> X."""
    if typing.get_origin(a) in (typing.Union, getattr(types, 'UnionType', typing.Union)):
        rest = [x for x in typing.get_args(a) if x is not type(None)]
        return rest[0] if len(rest) == 1 else a
    return a


def _sig(fn):
    """The signature with real annotations (a module with `from __future__ import annotations` has strings) and Optional unwrapped."""
    try:
        sig = inspect.signature(fn, eval_str=True)
    except (NameError, TypeError, SyntaxError):
        sig = inspect.signature(fn)
    return sig.replace(parameters=[p.replace(annotation=_unopt(p.annotation)) for p in sig.parameters.values()])


def _kind(p):
    a = p.annotation
    if a is bool or (p.default is False and a is inspect.Parameter.empty):
        return 'switch'
    if a in (list, tuple) or typing.get_origin(a) in (list, tuple):
        return 'list'
    return 'scalar'


def _convert(p, v, verb):
    a = p.annotation
    if typing.get_origin(a) is typing.Literal:
        opts = typing.get_args(a)
        hit = next((o for o in opts if str(o).lower() == str(v).lower()), None)
        if hit is None:
            why = (f'{verb}: Cannot validate argument on parameter \'{flag(p.name)}\'. The argument "{v}" does not belong to the set '
                   f'"{",".join(map(str, opts))}" specified by the ValidateSet attribute. Supply an argument that is in the set and then try the command again.')
            rv = [o for o in opts if o in ('list', 'show', 'view', 'status')]
            if v in ('show', 'view', 'get', 'ls', 'read', 'info', 'status') and rv:
                why += f' Did you mean: {rv[0]}?'
            raise Stop(why, usage=True)
        return hit
    if a is int or a is float:
        try:
            return a(v)
        except ValueError:
            raise Stop(f'{verb}: Cannot process argument transformation on parameter \'{flag(p.name)}\'. Cannot convert value "{v}" to type '
                       f'"System.{"Int32" if a is int else "Double"}".', usage=True) from None
    return v


def call_args(tokens):
    """ConvertTo-KitArgs: masked, a secret-named flag's value [redacted], a token over 120 chars / the line over 500 cut with '...'."""
    def cut(s, n):
        return s[:n - 3] + '...' if len(s) > n else s
    out, hide = [], False
    for x in tokens:
        s = str(log.mask(re.sub(r'\s+', ' ', str(x))))
        out.append('[redacted]' if hide else cut(s, 120))
        hide = s.startswith('-') and bool(re.search(log.LOG['secretKey'], s))
    return cut(str(log.mask(' '.join(out))), 500)


def _plain(x):
    """No value inside the word: COLOR=x, COLOR:x have one, D:/x has none."""
    return re.fullmatch(r'(?:[A-Za-z]:(?=[\\/]))?[^:=]*', x)


def safe_tokens(fn, tokens):
    """The tokens for a log. A verb with __kit_secret__ shows its first word and its known options with one word each; all else is [redacted]."""
    secret, out, show, bare = getattr(fn, '__kit_secret__', ()), [], True, False
    if not secret:
        return tokens
    known = [_norm(n) for n in _sig(fn).parameters]
    for x in map(str, tokens):
        m = re.fullmatch(r'-([A-Za-z][\w-]*)(?::(.*))?', x)
        hit = [k for k in known if m and k.startswith(_norm(m.group(1)))]
        if hit:
            hide = bare or any(k in secret for k in hit)   # bare: -Value -key X, the value may be X
            out.append(f'-{m.group(1)}:[redacted]' if m.group(2) and (hide or not _plain(m.group(2))) else x)
            show, bare = not hide and not m.group(2), hide and not m.group(2)
        else:
            out.append(x if show and _plain(x) else '[redacted]')
            show = bare = False
    return out


def parse(fn, tokens, verb):
    """Bind CLI tokens to (positional, named) per fn's signature, raising usage Stop on errors."""
    sig = _sig(fn)
    own = {n: p for n, p in sig.parameters.items() if p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)}
    if not own:   # no parameters (only *args): every token is passed as is
        if tokens and str(tokens[0]).lower() in ('--help', '-h', '-?', '-help'):
            raise Stop(None, 0)
        return list(tokens), {}
    al = getattr(fn, '__kit_aliases__', {})
    named, pos, i = {}, [], 0
    while i < len(tokens):
        t = str(tokens[i])
        if t == '--':
            pos += tokens[i + 1:]
            break
        if t.lower() in ('--help', '-?') or (t.lower() in ('-h', '-help') and not any(_norm(n) == t.lstrip('-').lower() for n in own)):
            raise Stop(None, 0)
        if re.match(r'^--\w', t):
            raise Stop(f'{verb}: unknown option {t} (parameters take one dash; --help prints the usage)')
        m = re.match(r'^-([A-Za-z][\w-]*)(?::(.*))?$', t)
        if not m:
            pos.append(tokens[i])
            i += 1
            continue
        n, inline = m.group(1), m.group(2)
        hit = [k for k in own if _norm(k) == _norm(n)] or [k for k in own if n.lower() in al.get(k, [])] or [k for k in own if _norm(k).startswith(_norm(n))]
        if len(hit) != 1:
            raise Stop(f"{verb}: unknown or ambiguous parameter -{n} (valid: {' '.join('-' + flag(k) for k in own)})")
        p, kind = own[hit[0]], _kind(own[hit[0]])
        i += 1
        if inline == '':
            inline = None
        if kind == 'switch':
            if inline is None and i < len(tokens) and re.fullmatch(r'(?i)true|false', str(tokens[i])):
                inline = str(tokens[i])
                i += 1
            named[p.name] = True if inline is None else not re.fullmatch(r'(?i)\$?false|0', inline)
            continue
        vals = [] if inline is None else [inline]
        if inline is None and i < len(tokens):
            mm = re.match(r'^-([A-Za-z][\w-]*[\d-][\w-]*)$', str(tokens[i]))
            if mm and not any(_norm(k).startswith(_norm(mm.group(1))) or mm.group(1).lower() in al.get(k, []) for k in own):
                vals.append(tokens[i])
                i += 1
        while i < len(tokens) and str(tokens[i]) != '--' and not re.match(r'^-[A-Za-z][\w-]*(:.*)?$', str(tokens[i])):
            vals.append(tokens[i])
            i += 1
        if kind == 'list':   # -Mrs a,b and -Mrs a b alike
            cut = p.name not in getattr(fn, '__kit_whole__', ())
            named[p.name] = [x.strip() for v in vals for x in (str(v).split(',') if isinstance(v, str) and cut else [v]) if not isinstance(x, str) or x.strip()]
        else:
            named[p.name] = _convert(p, ' '.join(map(str, vals)) if vals else '', verb)
    slots = [p for p in own.values() if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) and p.name not in named]
    args, extra = [], list(pos)
    for p in slots:
        if not extra:
            break
        args.append(_convert(p, extra.pop(0), verb))
    if extra and not any(p.kind == p.VAR_POSITIONAL for p in sig.parameters.values()):
        raise Stop(f"{verb}: A positional parameter cannot be found that accepts argument '{extra[0]}': name it (valid: {' '.join('-' + flag(k) for k in own)})")
    args += extra
    miss = [flag(p.name) for p in own.values() if p.default is p.empty and p.name not in named and p not in slots[:len(args)]]
    if miss:
        first = next((p for p in own.values() if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)), None)
        vs = typing.get_args(first.annotation) if first and typing.get_origin(first.annotation) is typing.Literal else ()
        raise Stop(f"{verb}: missing -{', -'.join(miss)}." + (f" Verbs: {', '.join(map(str, vs))}." if vs else ''), usage=True)
    return args, named


# ---- run: one verb between its calls lines
def pipe_closed(e, printing=False):
    """True when e is a write to a stdout whose reader is gone (Windows: OSError 22, not BrokenPipeError); stdout then goes to the null device.
    printing: e came out of a print(), so no flush probe (the flush after a failed print can pass with an empty buffer)."""
    if not (isinstance(e, BrokenPipeError) or (isinstance(e, OSError) and e.errno == 22 and e.filename is None)):
        return False
    if not printing:
        try:
            sys.stdout.flush()   # still writable: the error came from elsewhere (a child's stdin, a socket, a bad timestamp), a real crash
            return False
        except (OSError, ValueError):
            pass
    with contextlib.suppress(Exception):
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return True


def put(lines):
    """Print ready-made lines (no generator: its own OSError 22 would read as a closed pipe); False when the reader is gone (| head)."""
    try:
        for x in lines:
            print(x)
        print(end='', flush=True)
    except OSError as e:
        if not pipe_closed(e, printing=True):
            raise
        return False
    return True


_PHASES = None


def clock_phase(script, verb, named):
    """'<script> <verb>[:<-Step>]' in crafty/vocab.json clockPhases -> {phase, task?} (bossy/lib/task_clock.py reads the rows); None = no clock row."""
    global _PHASES
    import os.path as osp, subprocess
    from . import jsonio, paths, tracker
    if _PHASES is None:
        _PHASES = (jsonio.read_json(osp.join(paths.KITLIB, 'crafty', 'vocab.json'), {}) or {}).get('clockPhases') or {}
    named = {k.lower().replace('_', ''): v for k, v in (named or {}).items()}
    key, step = f'{script} {verb}', str(named.get('step') or '').lower()
    ph = ((_PHASES.get(f'{key}:{step}') if step else None) or _PHASES.get(key)) if _PHASES else None
    if not ph:
        return None
    tk, br = str(named.get('task') or ''), str(named.get('branch') or '')
    d = str(named.get('dir') or named.get('worktree') or '')
    if not tk and not br and d and osp.exists(d):
        try:
            br = subprocess.run(['git', '-C', d, 'branch', '--show-current'], capture_output=True, text=True, timeout=10).stdout.strip()   # param-ok: hang bound
        except (OSError, subprocess.SubprocessError):
            br = ''
    rx = tracker.task_tag_rx() if not tk and br else ''
    m = re.search(rx, br, re.I) if rx else None
    if m:
        tk = m.groupdict().get('id') or m.group(0)
    return {'phase': str(ph), **({'task': tk} if tk else {})}


def run_verb(script, verb, fn, tokens, usage=''):
    """Parse CLI tokens, log calls start/end events, execute verb handler fn, and return exit code."""
    tokens = list(tokens)
    sub = bool(tokens) and bool(re.match(r'(?i)^[a-z][\w-]*$', str(tokens[0])))
    log.CALL.update(script=script, verb=f'{verb} {tokens[0]}'.lower() if sub else verb.lower())
    logon, t0, rc, why = not getattr(fn, '__kit_quiet__', False), time.time(), 1, None
    try:
        args, named = parse(fn, tokens, verb)
    except Stop as e:
        if e.msg is None:
            print(usage)
            return 0
        msg = e.msg
        use = re.search(rf'(?m)^\s+{re.escape(verb.lower())}\b[^\r\n]*', usage or '') if e.usage else None
        if use:
            msg += f' Usage: {use.group(0).strip()}'
        msg += getattr(fn, '__kit_stop_note__', lambda t: '')(tokens)   # a verb's own ending (pokey api: nothing saved)
        if getattr(fn, '__kit_secret__', ()):   # the message may quote the value
            msg = (f"{verb}: arguments not understood (not shown: one may be the value). Valid: {' '.join('-' + flag(k) for k in _sig(fn).parameters)}; "
                   f"a value that starts with -: -{flag(fn.__kit_secret__[0])}:'<value>'")
        if logon:
            log.CALL['who'] = log.who()
            log.write_log('calls', 'end', {'pid': os.getpid(), 'rc': 2, 'ms': int((time.time() - t0) * 1000), 'error': msg})
        print(msg, file=sys.stderr)
        return 2
    log.CALL['who'] = log.who(named) if logon else None   # quiet verbs (hooks): who() only when a line is written
    clock = None
    if logon:
        log.write_log('calls', 'start', {'pid': os.getpid(), 'args': call_args(safe_tokens(fn, tokens)[int(sub):])})
        with contextlib.suppress(Exception):   # the task clock never fails a verb
            clock = clock_phase(script, log.CALL['verb'], named)
        if clock:
            log.write_log('clock', 'start', clock)
    try:
        log.CALL.pop('why', None)
        r = fn(*args, **named)
        rc = r if isinstance(r, int) and not isinstance(r, bool) else 0
        why = log.CALL.pop('why', None)   # a verb that returns non-zero says why here
        if isinstance(r, (str, bool)):   # a returned value is printed
            put([r])
        elif isinstance(r, (list, tuple)):
            put(r)
    except Stop as e:
        rc, why = e.code, e.msg
        print(e.msg, file=sys.stderr)
    except SystemExit as e:
        rc = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        if e.code is not None and not isinstance(e.code, int):
            why = str(e.code)
            print(why, file=sys.stderr)
    except KeyboardInterrupt:
        rc, why = 130, 'interrupted'
    except Exception as e:
        if pipe_closed(e):   # a reader that stopped early (| head): not a crash
            rc = 0   # no `why`: an ended call with one is listed as a script error
        else:
            import traceback   # only on a crash: hooks start fast
            at = traceback.extract_tb(e.__traceback__)[-1]
            why = f'{type(e).__name__}: {e} (at {os.path.basename(at.filename)}:{at.lineno})'
            log.write_log('calls', 'error', {'error': why})
            if ON_ERROR:
                with contextlib.suppress(Exception):
                    ON_ERROR(e)
            print(f'{verb} FAILED: {why}', file=sys.stderr)
            rc = 1
    finally:
        if logon:
            if clock:
                log.write_log('clock', 'end', {**clock, 'rc': rc})
            log.write_log('calls', 'end', {'pid': os.getpid(), 'rc': rc, 'ms': int((time.time() - t0) * 1000), **({'error': why[:300]} if why else {})})
        post_verb(script, log.CALL['verb'], rc)   # a wait verb's end wakes its agent (crew SKILL "Waits")
    return rc


# ---- dispatch: the entry main
def resolve(target):
    """'pkg.module:function' -> the function (imported on use: a verb loads only its own modules)."""
    if callable(target):
        return target
    mod, _, name = target.partition(':')
    return getattr(importlib.import_module(mod), name)


def dispatch(script, verbs, argv, usage):
    """The entry's main: '' / help -> usage (exit 2 / 0); 'pending:<area>' -> exit 2 naming the area; else run_verb."""
    with contextlib.suppress(AttributeError, ValueError):
        getattr(sys.stdout, 'reconfigure')(encoding='utf-8')
        getattr(sys.stderr, 'reconfigure')(encoding='utf-8')
    verb = argv[0] if argv else ''
    if not verb or verb.lower() in ('--help', '-h', '-?', '-help', 'help'):
        print(usage.strip('\n'))
        if not any(re.search(rf'(?m)^[ \t]+{re.escape(v)}\b', usage) for v in verbs):   # a docstring with no verb lines (audit C2)
            print(f"Verbs: {', '.join(sorted(v for v, t in verbs.items() if not str(t).startswith(PENDING + ':')))}")
        return 0 if verb else 2
    target = verbs.get(verb.lower())
    if target is None:
        print(f"{script}: unknown verb '{verb}' (verbs: {', '.join(sorted(verbs))})", file=sys.stderr)
        return 2
    if isinstance(target, str) and target.startswith(PENDING + ':'):
        print(f'{script} {verb}: not ported yet (porter area {target.split(":", 1)[1]})', file=sys.stderr)
        return 2
    return run_verb(script, verb, resolve(target), argv[1:], usage)
