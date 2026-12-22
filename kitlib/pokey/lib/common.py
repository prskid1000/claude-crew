"""pokey shared helpers: member access, number text, secrets, kit commands and the crafty task-items / process-gates hooks.
Usage: import from pokey.lib modules (no CLI). Exit codes: none (library).
Sections: L10-16 values · L19-44 secrets · L47-52 kit commands · L55-107 crafty hooks"""
import contextlib, importlib, re, sys

from _kit.config import BIRDS, bird_name   # noqa: F401  (pokey targets imports bird_name from here)
from _kit.jsonio import member as mem   # noqa: F401  (pokey modules import mem from here)


# ---- values: numeric formatting on plain JSON data
def num(v):
    """A double as the former shell prints it: 12.0 -> '12', 12.5 -> '12.5'."""
    if isinstance(v, bool) or v is None:
        return str(v)
    f = float(v)
    return str(int(f)) if f == int(f) else repr(round(f, 10)).rstrip('0').rstrip('.')


# ---- secrets: _kit/vendors/secret_store.py
def _store_mod():
    with contextlib.suppress(ImportError):
        return importlib.import_module('_kit.vendors.secret_store')
    return None


def secret_store():
    """Return configured secrets store backend name (lowercase; 'file' stores directly in logins file)."""
    from _kit.config import setting
    return str(setting('secrets.store', 'file')).lower()


def secret_op(verb, name, value=None):
    """Execute a get/set/delete secret operation via the core secret_store vendor module."""
    m = _store_mod()
    fn = m and getattr(m, {'set': 'set_', 'delete': 'remove'}.get(verb, verb), None)
    if not fn:
        raise NotImplementedError(f'area core: _kit.vendors.secret_store.{verb} (store {secret_store()})')
    return fn(name) if value is None else fn(name, value)


def resolve_secret_ref(v):
    """Resolve-KitSecretRef: 'secret:<name>' -> the stored value, anything else as is."""
    m = re.match(r'^secret:(.+)$', str(v)) if isinstance(v, str) else None
    return secret_op('get', m.group(1)) if m else v


# ---- kit commands: invoke sibling kit CLI tools via _kit.proc
def kit_cmd(skill, *args, timeout=900):
    """Run a kit tool command via _kit.proc.kit_cmd and return (exit_code, non_empty_lines)."""
    from _kit import proc
    r = proc.kit_cmd(skill, *args, timeout=timeout)
    return r.code, [x for x in (r.out + '\n' + r.err).splitlines() if x != '']


# ---- crafty hooks: crafty.lib task_items / process_gates through _kit.tracker.hook (module names here: tests patch them)
def _hook(name):
    from _kit import tracker
    return tracker.hook(name)


def kind_prefix(kind):
    """Prefix label for a tracker issue kind ('[Bug]')."""
    return _hook('kind_prefix')(kind)


def remove_name_key(name):
    """Strip leading '<KEY> ' naming key prefix from a task name."""
    return _hook('remove_name_key')(name)


def process_docs():
    """Process doc specs from config / vocab -> [{key, label, mrLabel, linkRx, headerRx, required}]."""
    return _hook('process_docs')()


def task_doc_link(task):
    """Whether all required process docs are linked in the task description (True, False, None if unreadable)."""
    return _hook('task_doc_link')(task)


def add_qa_parent(parent):
    """Record parent task in cache/qa-parents.json (old entries pruned)."""
    return _hook('add_qa_parent')(parent)


def naming_next(kind, topic='', dir_='', cap=12):
    """Next sequential work-item name -> '<kind>-<words>'."""
    return _hook('new_name')(kind, topic, dir_, cap)


def task_key(task_id):
    """Kit key from task metadata or leading title prefix, or '' if absent."""
    return _hook('task_key')(task_id)


def task_waits_on(tid, tk=None):
    """Task ids this task waits on (task index order.waitsOn and the kit:order block)."""
    r = _hook('task_waits_on')(tid, tk)
    return list((r.get('waitsOn') if isinstance(r, dict) else r) or [])   # crafty returns {waitsOn, wave}


def say(*lines):
    """Write lines to stdout (a verb's output stream)."""
    for x in lines:
        if x is not None:
            print(x)
    sys.stdout.flush()
