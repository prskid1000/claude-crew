"""secret_store (port of kitlib/_kit/vendors/secret_store.py; kitlib/crafty/parity.json): test logins and keys by name
`<scope>/<target>/<user>/<field>`; a value stays in memory: never printed, logged or written to a run dir. secrets.store: file
(default: skills/pokey/targets.local.json, names targets/<t>/<user>/login|password), env (KIT_SECRET_<NAME>; read-only), keychain
(the OS store), command (secrets.command.<verb> CLI lines). caps: write, list, rotate. A config value `secret:<name>` resolves
through the store (resolve_ref). Guard: secret_paths(). Registers secret-store/file|env|keychain|command at import.
Sections: L16-72 store · L75-136 file · L139-146 env · L149-245 keychain · L248-278 command
Usage: from _kit.vendors import secret_store (no CLI). Exit codes: none (a missing secret raises)."""
import json, os, re, shutil
import os.path as osp

from .. import adapters, paths
from ..config import conf, setting
from ..host import _s


# ---- store: the configured backend, the verbs callers use
def store():
    """Return configured secrets.store backend name (default 'file')."""
    return _s(setting('secrets.store', 'file')).lower()


def get(name):
    """Retrieve stored secret by name, raising LookupError if absent."""
    s = store()
    v = adapters.invoke('secret-store', s, 'get', {'name': name})
    if v is None or _s(v) == '':
        raise LookupError(f'secret {name}: not in store {s} (names: pokey.py user list)')
    return _s(v)


def set_(name, value):
    """Store secret value cleanly -> 'stored <name> (store <s>, value not shown)'."""
    s = store()
    if not adapters.has_cap('secret-store', s, 'write'):
        raise adapters.Unsupported(f'UNSUPPORTED secret-store/{s}/set: store {name} in {s} by hand')
    adapters.invoke('secret-store', s, 'set', {'name': name, 'value': value})
    return f'stored {name} (store {s}, value not shown)'


def remove(name):
    """Delete named secret if backend supports write capability."""
    s = store()
    if adapters.has_cap('secret-store', s, 'write'):
        adapters.invoke('secret-store', s, 'delete', {'name': name})


def names(prefix=''):
    """List stored secret names matching optional prefix (never returns secret values)."""
    s = store()
    if adapters.has_cap('secret-store', s, 'list'):
        return [x for x in (adapters.invoke('secret-store', s, 'list', {'prefix': prefix}) or []) if _s(x).startswith(prefix)]
    return None


def resolve_ref(v):
    """'secret:<name>' -> the value; else v."""
    m = re.match(r'^secret:(.+)$', _s(v))
    return get(m.group(1)) if m else v


def secret_paths():
    """Return protected secret file paths blocked by read guard (targets.local.json + secrets.<store>.paths; guard_client.py mirrors it)."""
    more = setting(f'secrets.{store()}.paths', []) or []
    return list(dict.fromkeys(x for x in ['skills/pokey/targets.local.json'] + ([more] if isinstance(more, str) else list(more)) if x))


def secret_file():
    """Locate `targets.local.json` file in kit checkout or main clone next to kit config."""
    f = osp.join(paths.SKILLS, 'pokey', 'targets.local.json')
    if osp.exists(f):
        return f
    return osp.join(osp.dirname(osp.dirname(osp.dirname(conf().config_file))), 'skills', 'pokey', 'targets.local.json')


# ---- file: targets/<t>/<user>/login|password in targets.local.json (users.<user> = [login, password])
def _file_name(name):
    m = re.match(r'^targets/(?P<t>[^/]+)/(?P<u>[^/]+)/(?P<f>login|password)$', _s(name))
    if not m:
        raise ValueError(f'secret-store file: name {name} is not targets/<target>/<user>/login|password')
    return m


def _read(f):
    with open(f, encoding='utf-8-sig') as fh:
        return json.load(fh)


def _write(f, d):
    from ..jsonio import write_atomic
    write_atomic(osp.realpath(f), json.dumps(d, indent=2, ensure_ascii=False))   # every login at once or none; a link stays one


def _file_get(a, v):
    m, f = _file_name(a.get('name')), secret_file()
    if not osp.exists(f):
        return None
    u = (((_read(f).get('targets') or {}).get(m['t']) or {}).get('users') or {}).get(m['u'])
    u = u if isinstance(u, list) else ([u] if u is not None else [])
    return u[int(m['f'] == 'password')] if len(u) >= 2 else None


def _file_set(a, v):
    from ..locks import locked
    m, f = _file_name(a.get('name')), secret_file()
    with locked(f):
        d = _read(f) if osp.exists(f) else {}
        tt = d.setdefault('targets', {}).setdefault(m['t'], {})
        us = tt.setdefault('users', {})
        u = list(us.get(m['u']) or []) if isinstance(us.get(m['u']), list) else []
        if len(u) < 2:
            u = [m['u'], '']
        u[int(m['f'] == 'password')] = a.get('value')
        us[m['u']] = u
        _write(f, d)


def _file_delete(a, v):
    from ..locks import locked
    m, f = _file_name(a.get('name')), secret_file()
    if not osp.exists(f):
        return
    with locked(f):
        d = _read(f)
        (((d.get('targets') or {}).get(m['t']) or {}).get('users') or {}).pop(m['u'], None)
        _write(f, d)


def _file_list(a, v):
    f = secret_file()
    if not osp.exists(f):
        return []
    d = _read(f)
    return [f'targets/{t}/{u}/{fl}' for t, tv in (d.get('targets') or {}).items() for u in ((tv or {}).get('users') or {}) for fl in ('login', 'password')]


adapters.register('secret-store', 'file', {'caps': {'write': True, 'list': True, 'rotate': True}, 'get': _file_get, 'set': _file_set, 'delete': _file_delete, 'list': _file_list})


# ---- env: KIT_SECRET_<NAME> (read-only: the environment comes from the owner's shell or CI)
def _env_name(name):
    return 'KIT_SECRET_' + re.sub(r'[^A-Za-z0-9]', '_', _s(name)).upper()


adapters.register('secret-store', 'env', {'caps': {'write': False, 'list': True, 'rotate': False},
                                          'get': lambda a, v: os.environ.get(_env_name(a.get('name'))),
                                          'list': lambda a, v: [k[11:].lower().replace('_', '/') for k in os.environ if k.upper().startswith('KIT_SECRET_')]})


# ---- keychain: the OS store, service = the name (Windows Credential Manager, macOS Keychain, libsecret)
def _cred(op, target='', value=''):
    """_kit/os_.py cred*: a Windows generic credential (UTF-8 blob, user 'kit'); read -> str | None, write / delete -> bool,
    list -> names. Windows only."""
    if os.name != 'nt':
        raise OSError('Windows Credential Manager: Windows only')
    import ctypes
    from ctypes import wintypes

    class CRED(ctypes.Structure):
        _fields_ = [('Flags', wintypes.DWORD), ('Type', wintypes.DWORD), ('TargetName', wintypes.LPWSTR), ('Comment', wintypes.LPWSTR),
                    ('LastWritten', wintypes.FILETIME), ('CredentialBlobSize', wintypes.DWORD), ('CredentialBlob', ctypes.POINTER(ctypes.c_ubyte)),
                    ('Persist', wintypes.DWORD), ('AttributeCount', wintypes.DWORD), ('Attributes', ctypes.c_void_p), ('TargetAlias', wintypes.LPWSTR),
                    ('UserName', wintypes.LPWSTR)]
    adv = ctypes.WinDLL('advapi32', use_last_error=True) if os.name == 'nt' else None   # the lint wants the check on the line
    p = ctypes.POINTER(CRED)()
    if op == 'read':
        if not adv.CredReadW(target, 1, 0, ctypes.byref(p)):
            return None
        try:
            return bytes(p.contents.CredentialBlob[:p.contents.CredentialBlobSize]).decode('utf-8')
        finally:
            adv.CredFree(p)
    if op == 'write':
        b = value.encode('utf-8')
        buf = (ctypes.c_ubyte * max(1, len(b))).from_buffer_copy(b or b'\0')
        c = CRED(Type=1, TargetName=target, CredentialBlobSize=len(b), CredentialBlob=ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)), Persist=2, UserName='kit')
        return bool(adv.CredWriteW(ctypes.byref(c), 0))
    if op == 'delete':
        return bool(adv.CredDeleteW(target, 1, 0))
    n, pp = wintypes.DWORD(), ctypes.POINTER(ctypes.POINTER(CRED))()
    if not adv.CredEnumerateW(None, 0, ctypes.byref(n), ctypes.byref(pp)):
        return []
    try:
        return [pp[i].contents.TargetName for i in range(n.value) if pp[i].contents.Type == 1 and pp[i].contents.UserName == 'kit']
    finally:
        adv.CredFree(pp)


def _q(s):
    return '"' + re.sub(r'(["\\])', r'\\\1', s) + '"'


def _kc_get(a, v):
    from ..net import net_exe
    if os.name == 'nt':
        return _cred('read', a.get('name'))
    r = net_exe('security', ['find-generic-password', '-s', a.get('name'), '-w']) if shutil.which('security') else net_exe('secret-tool', ['lookup', 'service', a.get('name')])
    return r.out.strip() if not r.code else None


def _kc_set(a, v):
    from ..proc import run_exe
    val = _s(a.get('value'))
    if re.search(r'[\r\n]', val):
        raise ValueError('secret-store keychain: a value with a line break is refused (it would end the security -i command)')
    if os.name == 'nt':
        if not _cred('write', a.get('name'), val):
            raise OSError(f"secret-store keychain: write {a.get('name')} failed")
        return None
    if shutil.which('security'):
        r = run_exe('security', ['-i'], 30, stdin=f"add-generic-password -U -a kit -s {_q(a.get('name'))} -w {_q(val)}\n")
    else:
        r = run_exe('secret-tool', ['store', f"--label={a.get('name')}", 'service', a.get('name'), 'account', 'kit'], 30, stdin=val)
    if r.code or re.search('error', _s(r.err)):
        raise OSError(f"secret-store keychain: write {a.get('name')} failed: {(_s(r.err).split(chr(10)) or [''])[0]}")
    return None


def _kc_delete(a, v):
    from ..proc import run_exe
    if os.name == 'nt':
        _cred('delete', a.get('name'))
    elif shutil.which('security'):
        run_exe('security', ['delete-generic-password', '-s', a.get('name')], 30)
    else:
        run_exe('secret-tool', ['clear', 'service', a.get('name')], 30)


def _kc_list(a, v):
    """Names of the kit's own items (account kit), never values."""
    from ..net import net_exe
    if os.name == 'nt':
        return _cred('list')
    if shutil.which('security'):
        r = net_exe('security', ['dump-keychain'])
        out = []
        for part in re.split(r'(?m)^class: ', _s(r.out)):
            m = re.search(r'"svce"<blob>="([^"]*)"', part)
            if '"acct"<blob>="kit"' in part and m:
                out.append(m.group(1))
        return out
    r = net_exe('secret-tool', ['search', '--all', 'account', 'kit'])
    return re.findall(r'(?m)^attribute\.service = (.+?)\r?$', _s(r.out))


adapters.register('secret-store', 'keychain', {'caps': {'write': True, 'list': True, 'rotate': True}, 'get': _kc_get, 'set': _kc_set, 'delete': _kc_delete, 'list': _kc_list})


# ---- command: secrets.command.get|set|list|delete CLI lines ({name}, {prefix}); set reads env KIT_SECRET_VALUE (never argv)
def _cmd_caps():
    c = setting('secrets.command', None) or {}
    c = c if isinstance(c, dict) else {}
    return {'write': bool(c.get('set')), 'list': bool(c.get('list')), 'rotate': bool(c.get('set'))}


def _cmd(a, v):
    from ..net import net_exe, split_command
    line = _s((setting('secrets.command', None) or {}).get(v) if isinstance(setting('secrets.command', None), dict) else '')
    if not line:
        raise adapters.Unsupported(f'UNSUPPORTED secret-store/command/{v}: no secrets.command.{v}')
    t = split_command(line, {'name': a.get('name'), 'prefix': a.get('prefix')})
    if v == 'set':
        os.environ['KIT_SECRET_VALUE'] = _s(a.get('value'))
    else:
        os.environ.pop('KIT_SECRET_VALUE', None)
    try:
        r = net_exe(t[0], t[1:])
    finally:
        os.environ.pop('KIT_SECRET_VALUE', None)
    if r.code:
        raise OSError(f"secret-store command {v} failed (exit {r.code}): {(_s(r.err).split(chr(10)) or [''])[0]}")
    if v == 'list':
        return [x.strip() for x in re.split(r'\r?\n', _s(r.out)) if x.strip()]
    if v == 'get':
        return _s(r.out).rstrip('\r\n')
    return None


adapters.register('secret-store', 'command', {'caps': _cmd_caps, '*': _cmd})
