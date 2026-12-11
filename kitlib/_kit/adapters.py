"""Adapters (registry dispatch, capability checks; kitlib/crafty/parity.json): kind -> name -> verb -> fn(a, verb).
A vendor module (kitlib/_kit/vendors/<kind>_<name>.py) calls register() at import; load() imports the ones config selects.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).

Sections: L13-14 Unsupported · L17-18 register · L26-42 load · L45-67 invoke · L70-76 add_api_call · L79-89 has_cap"""
import contextlib, importlib, logging, os, re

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
        logging.warning('%s (%s): no adapter or verb %s (kitlib/crafty/parity.json)', kind, name, verb)
        return None
    add_api_call(kind, verb)
    v = f(a or {}, verb)
    if verb in ('mr.merge', 'status', 'comment', 'comment-edit'):   # the practice ledger (plan P1 C2): kit merges and tracker writes
        with contextlib.suppress(Exception):
            from bossy.lib.practice_capture import adapter_action
            adapter_action(kind, verb, a, v)
    elif os.environ.get('KIT_API_LEDGER'):   # a supervise beat's reads feed the practice poller (plan P2 C3); tap checks the beat is live
        with contextlib.suppress(Exception):
            from bossy.lib.practice_capture import tap
            tap(kind, verb, a, v)
    return v


def add_api_call(kind, verb):
    """One line in a supervise beat's ledger (KIT_API_LEDGER: process_gates.api_beat_flag counts it); never fails the call."""
    ld = os.environ.get('KIT_API_LEDGER')
    if not ld or kind not in ('git-host', 'ci', 'tracker') or verb in ('url', 'mr.url', 'parseUrl', 'mr.parseRef') or not os.path.exists(ld):
        return   # local verbs; a beat already over (a detached child outlives it): no orphan ledger
    with contextlib.suppress(OSError), open(ld, 'a', encoding='utf-8') as h:
        h.write(f"{kind} {verb} {os.environ.get('KIT_API_WHO') or 'script'}\n")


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
