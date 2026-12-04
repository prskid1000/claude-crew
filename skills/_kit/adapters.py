"""Adapters (Register-/Invoke-KitAdapter, Test-KitCap; docs/reference/adapters.md): kind -> name -> verb -> fn(a, verb).
A vendor module (skills/_kit/vendors/<kind>_<name>.py) calls register() at import; load() imports the ones config selects.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import importlib, logging, re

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
    """Import the vendor module registering kind / name once (default skills/_kit/vendors/<kind>_<name>.py, hyphens as _;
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
    """Invoke-KitAdapter: the verb's fn (or '*'); unknown adapter raises, a caps adapter lacking the verb raises Unsupported,
    else a warning and None."""
    load(kind, name)
    ad = ADAPTERS.get(kind, {}).get(name)
    if not ad and name:
        raise LookupError(f'{kind} {name}: no such adapter (docs/reference/adapters.md)')
    f = (ad or {}).get(verb) or (ad or {}).get('*')
    if not f and ad and ad.get('caps'):
        raise Unsupported(f'UNSUPPORTED {kind}/{name}/{verb} (check has_cap first, docs/reference/adapters.md)')
    if not f:
        logging.warning('%s (%s): no adapter or verb %s (docs/reference/adapters.md)', kind, name, verb)
        return None
    return f(a or {}, verb)


def has_cap(kind, name, cap):
    """Test-KitCap: config <kind>.caps.<cap> false -> off; else the adapter's caps entry; else its kebab verb exists."""
    load(kind, name)
    ad = ADAPTERS.get(kind, {}).get(name)
    if not ad or setting(f'{kind}.caps.{cap}', True) is False:
        return False
    c = ad.get('caps')
    c = c() if callable(c) else c
    if isinstance(c, dict) and cap in c:
        return bool(c[cap])
    return re.sub(r'([A-Z])', r'-\1', cap).lower() in ad
