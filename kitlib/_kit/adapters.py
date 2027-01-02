"""Adapters (registry dispatch, capability checks; kitlib/crafty/parity.json): kind -> name -> verb -> fn(a, verb).
A vendor module (kitlib/_kit/vendors/<kind>_<name>.py) calls register() at import; load() imports the ones config selects.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).

Sections: L14-15 Unsupported · L18-19 register · L27-43 load · L52-54 is_read · L57-61 _unit · L64-92 invoke ·
  L98-110 add_api_call · L113-121 ttl_get · L124-144 ttl_put · L150-153 _ttl_file · L156-158 _ttl_min · L161-171 has_cap"""
import contextlib, importlib, json, os, re, threading, time

from .config import setting

ADAPTERS = {}


class Unsupported(Exception):
    """UNSUPPORTED <kind>/<name>/<verb>: the adapter declares caps and lacks this verb."""


def register(kind, name, verbs):
    ADAPTERS.setdefault(kind, {})[name] = verbs


# kind -> vendor module candidates, first that registers the name wins ({k}: kind, {n}: name, {b}: name's first word; - -> _)
_MODS = {'git-host': ('host_{n}',), 'ci': ('host_{n}', 'ci_{n}'), 'secret-store': ('secret_store',),
         'tracker': ('tracker_{n}', 'host_{n}', 'tracker_{b}', 'tracker_local')}


def load(kind, name):
    """Import the vendor module registering kind / name once (default kitlib/_kit/vendors/<kind>_<name>.py, hyphens as _;
    _MODS: git-host / ci in host_<name>.py, ...); False when none registers it."""
    if not name or name in ADAPTERS.get(kind, {}):
        return bool(name)
    n = re.sub(r'[^a-z0-9]', '_', str(name).lower())
    for m in _MODS.get(kind, ('{k}_{n}',)):
        m = m.format(k=re.sub(r'[^a-z0-9]', '_', kind.lower()), n=n, b=n.split('_')[0])
        try:
            importlib.import_module(f'_kit.vendors.{m}')
        except ModuleNotFoundError as e:
            if e.name != f'_kit.vendors.{m}':
                raise   # a vendor's own missing import is a real error
            continue
        if name in ADAPTERS.get(kind, {}):
            return True
    return False


# kinds that write outside the machine -> the verbs a stop lets through: its reads, and taking a scheduled merge back; any other verb is a write
READS = {'tracker': ('view', 'url', 'statuses', 'comments', 'images', 'files', 'image', 'list', 'updated', 'owner', 'dependencies', 'parseUrl', 'me', 'search'),
         'git-host': ('mr.get', 'mr.list', 'mr.changes', 'mr.url', 'mr.parseRef', 'whoami', 'repo.base', 'repo.commit', 'repo.compare', 'mr.unauto'),
         'ci': ('runs', 'jobs', 'log', 'status', 'config', 'failure', 'parseUrl'), 'deploy-kind': ('isDeployed', 'lastDeploy', 'isRunning', 'plan')}


def is_read(kind, verb, a=None):
    """True when this call only reads: `dependencies` with links in `on` or `off` sets them."""
    return verb in READS.get(kind, (verb,)) and not (verb == 'dependencies' and ((a or {}).get('on') or (a or {}).get('off')))


def _unit(kind, a):
    """What names the unit of a write (stops.unit_of): the task, or the MR and its source branch."""
    if kind == 'tracker':
        return {'task': [a.get('key'), a.get('id'), a.get('parent')]}
    return {'mr': f"{a['repo']}!{a['n']}" if a.get('repo') and a.get('n') else '', 'branch': a.get('source') or a.get('source_branch') or ''}


def invoke(kind, name, verb, a=None):
    """Dispatch registered adapter verb (or '*' fallback); raises on unknown adapter or missing capability."""
    load(kind, name)
    ad = ADAPTERS.get(kind, {}).get(name)
    if not ad and name:
        raise LookupError(f'{kind} {name}: no such adapter (kitlib/crafty/parity.json)')
    f = (ad or {}).get(verb) or (ad or {}).get('*')
    if not f and ad and ad.get('caps'):
        raise Unsupported(f'UNSUPPORTED {kind}/{name}/{verb} (check has_cap first, kitlib/crafty/parity.json)')
    if not f:
        import logging
        logging.warning('%s (%s): no adapter or verb %s (kitlib/crafty/parity.json)', kind, name, verb)
        return None
    add_api_call(kind, verb, a)
    if is_read(kind, verb, a):
        v = f(a or {}, verb)
    else:   # a write: refused while the owner's stop covers its task, MR or branch
        from .stops import acting
        with acting(f'{kind} {verb}', **_unit(kind, a or {})):
            v = f(a or {}, verb)
    if verb in ('mr.merge', 'status', 'comment', 'comment-edit'):   # the practice ledger (plan P1 C2): kit merges and tracker writes
        with contextlib.suppress(Exception):
            from .practice_ledger import adapter_action
            adapter_action(kind, verb, a, v)
    elif os.environ.get('KIT_API_LEDGER'):   # a supervise beat's reads feed the practice poller (plan P2 C3); tap checks the beat is live
        with contextlib.suppress(Exception):
            from .practice_ledger import tap
            tap(kind, verb, a, v)
    return v


_LEDGER = threading.Lock()   # a Windows append is a seek, then a write: threads overwrite each other


def add_api_call(kind, verb, a=None):
    """One line in a supervise beat's ledger (KIT_API_LEDGER: process_gates.api_beat_flag counts it); never fails the call."""
    ld = os.environ.get('KIT_API_LEDGER')
    if not ld or kind not in ('git-host', 'ci', 'tracker') or verb in ('url', 'mr.url', 'parseUrl', 'mr.parseRef') or not os.path.exists(ld):
        return   # local verbs; a beat already over (a detached child outlives it): no orphan ledger
    more = ''
    if kind != 'tracker' and isinstance(a, dict):   # a host read: its MR (or ref) and the asking verb
        from .log import CALL
        k = next((k for k in ('n', 'ref', 'id', 'source_branch', 'target_branch', 'sha') if a.get(k)), '')
        what = f'!{a[k]}' if k == 'n' else f' {k}={a[k]}' if k else ''
        more = f"\t{a.get('repo') or ''}{what}\t{CALL.get('script')} {CALL.get('verb')}"
    with _LEDGER, contextlib.suppress(OSError), open(ld, 'a', encoding='utf-8') as h:
        h.write(f"{kind} {verb} {os.environ.get('KIT_API_WHO') or 'script'}{more}\n")


def ttl_get(name, after=0.0):
    """A read an earlier supervise beat kept (<cache>/api-memo/ttl/<name>, younger than supervise.apiCacheMinutes and than after);
    None outside a beat (KIT_API_LEDGER), at 0 or missing. A kit write removes it with the beat copies (api-memo/*/<name>)."""
    f = _ttl_file(name)
    with contextlib.suppress(OSError, ValueError):
        if f and time.time() - os.path.getmtime(f) < 60 * _ttl_min() and os.path.getmtime(f) > after:
            with open(f, encoding='utf-8') as h:
                return json.load(h)
    return None


def ttl_put(name, v, at=None):
    """Keep a read for the next beats (ttl_get); never fails the call. A beat's first put drops expired copies (the folder stays
    fresh while supervise runs, so the 1 h folder sweep never takes it). at: its mtime (the read's start, ttl_get's after clock)."""
    f, tmp = _ttl_file(name), f'{_ttl_file(name)}.{os.getpid()}.tmp'
    try:
        if f and _ttl_min() > 0:
            os.makedirs(os.path.dirname(f), exist_ok=True)
            if not _TTL_PRUNED.get(os.environ.get('KIT_API_LEDGER')):
                _TTL_PRUNED[os.environ.get('KIT_API_LEDGER')] = True
                for o in os.scandir(os.path.dirname(f)):
                    with contextlib.suppress(OSError):
                        if time.time() - o.stat().st_mtime > 60 * _ttl_min() + 600:   # + 10 min: another process's tmp in flight
                            os.remove(o.path)
            with open(tmp, 'w', encoding='utf-8') as h:
                json.dump(v, h, default=str)
            os.replace(tmp, f)
            if at:
                os.utime(f, (at, at))
    except (OSError, TypeError, ValueError):
        with contextlib.suppress(OSError):
            os.remove(tmp)


_TTL_PRUNED = {}   # ledger -> pruned (once per beat per process)


def _ttl_file(name):
    from .paths import kit_path
    ld = os.environ.get('KIT_API_LEDGER')
    return os.path.join(kit_path('cache'), 'api-memo', 'ttl', name) if ld and os.path.exists(ld) else ''   # an ended beat's child: none


def _ttl_min():
    from .params import num
    return num('supervise.apiCacheMinutes')


def has_cap(kind, name, cap):
    """Check capability flag from `<kind>.caps.<cap>`, adapter caps metadata, or registered verb existence."""
    load(kind, name)
    ad = ADAPTERS.get(kind, {}).get(name)
    if not ad or setting(f'{kind}.caps.{cap}', True) is False:
        return False
    c = ad.get('caps')
    c = c() if callable(c) else c
    if isinstance(c, dict) and cap in c:
        return bool(c[cap])
    return re.sub(r'([A-Z])', r'-\1', cap).lower() in ad
