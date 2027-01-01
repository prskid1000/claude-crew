"""pokey user + ui login: test logins created via admin API (kit.local.json qa.userRecipes); passwords stay in
targets.local.json and are never printed. Usage: verbs `user`, `ui login` (pokey.py VERBS). Exit codes: 0 ok · 1 crash,
LOGIN-FAIL, REFUSED · 2 usage, NO-USER.
Sections: L17-76 steps · L79-364 user · L367-426 ui login"""
import contextlib, datetime as dt, json, os, re
from typing import Literal

from _kit.host import _list
from _kit.jsonio import read_for_write
from _kit.locks import locked
from pokey.lib import api as api_mod
from pokey.lib.common import secret_op, secret_store
from pokey.lib.targets import (USER_STEP_KEYS, dotted, env_target, expand, lane_base, login_pair, login_tenant, new_test_password, pokey_targets,
                               production_target, resolve_target, save_targets, user_recipe, user_steps)


# ---- steps: one recipe step as the admin
def user_step(step, vars_, target, as_, tenant):
    """Execute one user-recipe API step ({method, path, body | from + set, match, name, save}) and return its parsed response."""
    if step.get('from'):
        src = vars_.get('@' + str(step['from']))
        if src is None:
            raise RuntimeError(f"step from '{step['from']}': no earlier step named so")
        body = json.loads(json.dumps(src))
        body.update(expand(step.get('set') or {}, vars_))
    else:
        body = expand(step['body'], vars_) if step.get('body') is not None else None
    data = json.dumps(body, separators=(',', ':'), ensure_ascii=False) if body is not None else None
    method = str(step.get('method') or 'GET').upper()
    if gap := _gaps(step, vars_):   # an unfilled {x} went out as text: HTTP 400
        raise RuntimeError(f"{method} {step.get('path')}: no value for {', '.join(gap)}: not sent")
    lines, _ = api_mod.call(expand(str(step.get('path') or ''), vars_), method, data, target, as_, tenant, no_exit=True, tenant_given=bool(tenant))
    m = re.match(r'^HTTP (\d+)', str(lines[0]) if lines else '')
    status, text = (int(m.group(1)) if m else 0), '\n'.join(map(str, lines[1:]))
    try:
        ans = json.loads(text)
    except ValueError:
        ans = None
    if step.get('match'):
        if status == 404:
            return None
        pool = (ans if isinstance(ans, list) else [ans]) + ((dotted(ans, 'content') or []) if isinstance(dotted(ans, 'content'), list) else [dotted(ans, 'content')])
        ans = next((x for x in pool if isinstance(x, dict) and str(dotted(x, step['match'])).lower() == str(vars_.get('login')).lower()), None)
    if status < 200 or status >= 300:
        pw = str(vars_.get('password') or '')
        t = re.sub(r'\s+', ' ', text.replace(pw, '[redacted]') if pw else text)
        raise RuntimeError(f"{method} {step.get('path')} -> HTTP {status} {t[:300]}")
    if ans is not None:
        if step.get('name'):
            vars_['@' + str(step['name'])] = ans
        for k, p in (step.get('save') or {}).items():
            v = dotted(ans, p)
            if v is not None or k not in vars_:   # an answer without the field keeps the stored id
                vars_[k] = v
    return ans


def _gaps(step, vars_):
    """The {names} in a step's path, body or set that have no value yet (a body may send a known name as null)."""
    names = lambda v: re.findall(r'\{(\w+)\}', v if isinstance(v, str) else json.dumps(v or {}))
    return list(dict.fromkeys([k for k in names(str(step.get('path') or '')) if vars_.get(k) is None]
                              + [k for f in ('body', 'set') for k in names(step.get(f)) if k not in vars_]))


def _find(steps, vars_, target, as_, tenant):
    """The recipe's find steps (one step or a list) in order -> the last answer; None as soon as one finds nothing."""
    ans = None
    for st in _list(steps):
        ans = user_step(st, vars_, target, as_, tenant)
        if ans is None:
            return None
    return ans


def _utc():
    return dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


# ---- user: create | list | deactivate | forget | auth | reset
def user(action: Literal['create', 'list', 'deactivate', 'forget', 'auth', 'reset'], *, target, name='', role='', as_='', tenant='', run=None, kind='',
         seat: bool = False, path='', web_login='', store_only: bool = False):
    """Create, list, deactivate (-StoreOnly: already off in the app, mark the row), forget (drop a dead login's row), validate test logins,
    or reset one to its stored password, under target qa.userRecipes."""
    from _kit import cli
    try:
        return _user(action, target, name, role, as_, tenant, os.environ.get('KIT_RUN', '') if run is None else run, kind, seat, path, web_login, store_only)
    except (RuntimeError, api_mod.ApiError, api_mod.NoUser, NotImplementedError, ValueError) as e:
        cli.fail('User', str(e))


def _user(action, target, name, role, as_, tenant, run, kind, seat, path, web_login, store_only=False):
    tf = pokey_targets()
    tg = tf['data'].get('targets') or {}
    t = resolve_target(tg, target)
    if not t and action == 'list':
        lb = lane_base(tg, target)
        et = None if lb else env_target(tg, target)
        if lb or et:
            target = lb['base'] if lb else et
            t = tg[target]
    if not t:
        raise RuntimeError(f"Unknown target '{target}'. Known: {', '.join(tg)} (a lane/env name: use its target; envy.py envs lists lanes)")
    target = next((k for k in tg if tg[k] is t), target)   # its stored spelling: a write under another one makes a second target
    made = t.get('created') if isinstance(t.get('created'), dict) else {}
    if action == 'list':
        for n in (t.get('users') or {}):
            c = made.get(n)
            print(n + (f" · created {c.get('at')} · tenant {c.get('tenant')} · role {c.get('role')}" + (f" · run {c['run']}" if c.get('run') else '')
                       + (f" · deactivated {c['deactivated']}" if c.get('deactivated') else '') if c else ''))
        for n in (k for k in made if k not in (t.get('users') or {})):
            print(f"{n} · deactivated {made[n].get('deactivated')} · tenant {made[n].get('tenant')}")
        return 0
    if not re.fullmatch(r'[_.@A-Za-z0-9-]{1,50}', name or ''):
        print(f'usage: pokey.py user {action} -Target <t> -Name <login: 1-50 of A-Z a-z 0-9 _ . @ -> ...')
        return 2
    if action == 'auth':
        return _auth(tf, t, target, name, path, web_login, tenant)
    if store_only and action != 'deactivate':
        print('usage: -StoreOnly goes with user deactivate')
        return 2
    if action == 'forget':
        return _forget(tf, t, target, name)

    def save(change):   # one writer, under the file lock; never prints a value
        with locked(tf['file']):
            d = read_for_write(tf['file'])
            tt = d.setdefault('targets', {}).setdefault(target, {})
            if not isinstance(tt.get('created'), dict):
                tt['created'] = {}
            if not isinstance(tt.get('users'), dict):
                tt['users'] = {}
            change(tt)
            save_targets(tf['file'], d)

    def off(tt):
        tt['users'].pop(name, None)
        tt['created'].setdefault(name, {'tenant': tenant})['deactivated'] = _utc()

    mk = made.get(name)
    if action == 'deactivate' and (not mk or mk.get('deactivated')):
        print(f"REFUSED user deactivate: '{name}' on {target} was not made by user create or is deactivated already (shared logins are never deactivated)")
        return 1
    if store_only:
        save(off)
        print(f"DEACTIVATED {name} on {target} in the store only: nothing was sent to the app")
        return 0
    rc = user_recipe(target)
    tenant_given = bool(tenant)
    if not tenant:
        tenant = str((made.get(name) or {}).get('tenant') or t.get('defaultTenant') or '')
    local = (t.get('users') or {}).get(name)
    try:   # a secret: ref resolved, as _reset does; a ref gone from the store = no stored password (deactivate never needs it)
        lp = (login_pair(t, name)['u'] if local else []) + [None, None]
    except (LookupError, NotImplementedError):
        lp = [None, None]
    vars_ = {'login': name, 'tenant': tenant, 'run': run, 'role': role, 'password': str(lp[1]) if lp[1] else new_test_password()}
    if mk and not mk.get('deactivated') and str(mk.get('tenant') or '') == tenant:   # else another account's ids
        vars_.update(mk.get('ids') or {})
    vars_['email'] = expand(rc.get('email') or '{login}@example.invalid', vars_)
    if action == 'reset':
        return _reset(rc, t, target, name, as_, tenant, vars_, role or str((made.get(name) or {}).get('role') or ''))

    ro = role or str((made.get(name) or {}).get('role') or '')
    steps = {sn: user_steps(rc, ro, sn) for sn in ('find', 'create', 'deactivate')}

    def ids():
        o = {}
        for st in [x for x in _list(steps['find']) + _list(steps['create']) if x.get('save')]:
            for k in st['save']:
                if vars_.get(k) is not None:
                    o[k] = vars_[k]
        return o

    if action == 'deactivate':
        if not steps['deactivate']:
            raise RuntimeError(f"recipe {rc['name']} has no deactivate steps")
        gone = (mk.get('broken') and not [k for k in (mk.get('ids') or {}) if k] and steps['find']
                and not _find(steps['find'], vars_, target, as_, tenant))
        if not gone:
            if steps['find'] and any(_gaps(st, vars_) for st in _list(steps['deactivate'])) and not _find(steps['find'], vars_, target, as_, tenant):
                raise RuntimeError(f"'{name}' was not found on {target} tenant '{tenant}' and its id is not stored: nothing sent; "
                                   f'off there already: user deactivate -Target {target} -Name {name} -StoreOnly')
            for st in _list(steps['deactivate']):
                user_step(st, vars_, target, as_, tenant)
        save(off)
        print(f"DEACTIVATED {name} on {target} tenant '{tenant}'")
        return 0
    roles = rc.get('roles') or {}
    if not role or role not in roles:
        print(f"usage: -Role <{' | '.join(roles)}> (recipe {rc['name']} roles)")
        return 2
    rk = (roles[role] or {}).get('kinds') if isinstance(roles[role], dict) else None
    if kind and rk and kind not in _list(rk):
        print(f"usage: role {role} logs in on {', '.join(_list(rk))}, not -Kind {kind} (recipe {rc['name']} roles.{role}.kinds)")
        return 2
    if production_target(target, t):
        print(f'REFUSED user create: {target} is a production target (targets.{target}.production / deploy.productionPattern): test logins are never created there')
        return 1
    for k, v in (roles[role] or {}).items():
        if k not in USER_STEP_KEYS:
            vars_[k] = v
    if not steps['create']:
        raise RuntimeError(f"recipe {rc['name']} role {role} has no create steps")
    found = _find(steps['find'], vars_, target, as_, tenant) if steps['find'] else None
    if found and not (local and lp[1]):   # no usable stored password (no entry, or its secret: ref is gone): never overwrite
        raise RuntimeError(f"'{name}' exists on {target} tenant '{tenant}' with no usable password in targets.local.json: pick another -Name")
    state = 'EXISTS' if found else 'CREATED'
    old = made.get(name) or {}
    rec = {'tenant': tenant, 'role': role, 'recipe': rc['name'], 'at': old.get('at') or _utc(), 'run': old.get('run') or run, 'ids': ids()}
    if kind:
        rec['kind'] = kind
    if seat or old.get('seat'):
        rec['seat'] = True
    if not found:
        rec['broken'] = True   # until every create step passed (a killed create is never handed out as a seat)
    old_ref = str(local[1]) if isinstance(local, list) and len(local) > 1 else ''
    keep = old_ref.startswith('secret:') and bool(lp[1])   # a stored ref stays: its secret already holds the password
    pw_ref = old_ref if keep else str(vars_['password'])
    if secret_store() != 'file' and not keep:
        pw_ref = f'secret:targets/{target}/{name}/password'
        secret_op('set', pw_ref[7:], vars_['password'])

    def put(tt):
        tt['users'][name] = [name, pw_ref]
        tt['created'][name] = rec
    if not found or mk:   # an account that was there and stored as shared stays shared: no created row, deactivate refuses it
        save(put)   # the password is stored before the create call
    if not found:
        try:
            for st in _list(steps['create']):
                user_step(st, vars_, target, as_, tenant)
        except Exception:
            try:
                there = _find(steps['find'], vars_, target, as_, tenant) if steps['find'] else None
            except Exception:
                there = None
            if not there:
                def drop(tt):
                    tt['users'].pop(name, None)
                    if local:   # stored before this create: it stays
                        tt['users'][name] = local
                    tt['created'].pop(name, None)
                    if old:
                        tt['created'][name] = old
                if pw_ref.startswith('secret:') and not keep:   # only the secret this create wrote; before the row that names it
                    _drop_secret(pw_ref[7:])
                save(drop)
            else:
                rec['ids'] = ids()
                save(lambda tt: tt['created'].__setitem__(name, rec))
            raise
        rec['ids'] = ids()
        rec.pop('broken', None)
        save(lambda tt: tt['created'].__setitem__(name, rec))
    check = ''
    if rc.get('check'):
        try:
            co, _ = api_mod.call(str(rc['check']), 'GET', None, target, name, tenant, no_exit=True, tenant_given=True)
        except Exception as e:
            co = [f'HTTP 0 {e}']
        check = f' · login check {str(co[0])[:120]}'
        if not str(co[0]).startswith('HTTP 2'):
            state += '-LOGIN-FAIL'
    print(f"{state} {name} (role {role}) on {target} tenant '{tenant}'{check} · password in targets.local.json (not shown): pokey.py api -Target "
          f'{target} -As {name} · ui login -Target {target} -As {name}')
    if not found or mk:   # a shared login that was there: nothing to remove
        print(f"SETUP_CHANGE: test login {name} ({role}) {'reused' if state.startswith('EXISTS') else 'created'} on {target}/{tenant}; remove: "
              f'pokey.py user deactivate -Target {target} -Name {name}')
    return 1 if state.endswith('LOGIN-FAIL') else 0


def _drop_secret(ref):
    """Delete a test login's secret; a store that fails names it (never its value), the command goes on."""
    try:
        secret_op('delete', ref)
    except Exception as e:   # noqa: BLE001 (every store fails its own way)
        print(f'WARN the secret {ref} was not deleted ({type(e).__name__}): delete it by hand')


def _forget(tf, t, target, name):
    """user forget: a login's row (users, created, userAuth, its own secret) out of the store; an entry left with nothing else goes too.
    Only a deactivated login, or any on an entry with no app behind it (no api / web URL)."""
    with locked(tf['file']):
        d = read_for_write(tf['file'])
        tt = (d.get('targets') or {}).get(target)
        rows = [k for k in ('users', 'created', 'userAuth') if isinstance(tt, dict) and isinstance(tt.get(k), dict) and name in tt[k]]
        if not rows:
            print(f"NO-USER '{name}' in target {target} (user list -Target {target})")
            return 2
        if (t.get('api') or t.get('web')) and not ((tt.get('created') or {}).get(name) or {}).get('deactivated'):
            print(f"REFUSED user forget: '{name}' on {target} is not deactivated: user deactivate first (a shared login is never forgotten)")
            return 1
        pair = (tt.get('users') or {}).get(name)
        ref = str(pair[1]) if isinstance(pair, list) and len(pair) > 1 else ''
        if not pair and 'created' in rows and secret_store() != 'file':   # deactivate dropped the row that named it
            ref = f'secret:targets/{target}/{name}/password'
        if ref == f'secret:targets/{target}/{name}/password':   # only the secret user create wrote; before the row that names it
            _drop_secret(ref[7:])
        for k in rows:
            tt[k].pop(name)
        empty = not any(tt.values())
        if empty:
            d['targets'].pop(target)
        save_targets(tf['file'], d)
    print(f"FORGOT {name} on {target}: {', '.join(rows)}" + (f'; entry {target} removed (nothing left in it)' if empty else ''))
    return 0


def _auth(tf, t, target, name, path, web_login, tenant):
    """user auth: a stored login's own login endpoints (userAuth.<login>), written under the lock; prints field names only."""
    if not (t.get('users') or {}).get(name):
        print(f"NO-USER '{name}' in target {target} (user list -Target {target})")
        return 2
    if path and not re.match(r'^(/|https?://)', path):
        print(f"usage: user auth -Path '{path}' is not /... or http(s)://... (from Git Bash: MSYS_NO_PATHCONV=1)")
        return 2
    if not (path or web_login or tenant):
        print('usage: pokey.py user auth -Target <t> -Name <login> [-Path <api login path>] [-WebLogin <JSON: path, fields, submit>] [-Tenant <t>]')
        return 2
    with locked(tf['file']):
        d = read_for_write(tf['file'])
        tt = d.setdefault('targets', {}).setdefault(target, {})
        if not isinstance(tt.get('userAuth'), dict):
            tt['userAuth'] = {}
        if not isinstance(tt['userAuth'].get(name), dict):
            tt['userAuth'][name] = {}
        ua = tt['userAuth'][name]
        if path:
            ua['path'] = path
        if tenant:
            ua['tenant'] = tenant
        if web_login:
            ua['webLogin'] = json.loads(web_login)
        save_targets(tf['file'], d)
        keys = list(ua)
    set_ = ', '.join(x for x in ('path' if path else '', 'webLogin' if web_login else '', 'tenant' if tenant else '') if x)
    print(f"AUTH {target} userAuth.{name} set: {set_} (fields now: {', '.join(keys)})")
    return 0


def _reset(rc, t, target, name, as_, tenant, vars_, role):
    """user reset: the recipe's reset steps set a stored login's server password to its stored one (a lane DB made apart from the store)."""
    lp = login_pair(t, name)['u'] + [None, None]
    if not lp[1]:
        print(f"NO-USER '{name}' has no stored password in target {target} (user list -Target {target})")
        return 2
    if production_target(target, t):
        print(f'REFUSED user reset: {target} is a production target: stored passwords are never pushed there')
        return 1
    steps = _list(user_steps(rc, role, 'reset'))
    if not steps:
        raise RuntimeError(f"recipe {rc['name']} has no reset steps (qa.userRecipes.<r>.reset: set the user's password to {{password}})")
    rr = (rc.get('roles') or {}).get(role)
    for k, v in (rr.items() if isinstance(rr, dict) else ()):
        if k not in USER_STEP_KEYS:
            vars_.setdefault(k, v)
    vars_.update({'login': str(lp[0] or name), 'password': str(lp[1])})
    vars_['email'] = expand(rc.get('email') or '{login}@example.invalid', vars_)
    for st in steps:
        user_step(st, vars_, target, as_, tenant)
    ua = (t.get('userAuth') or {}).get(name)
    api_mod.clear_login_hold(target, name, (tenant, t.get('defaultTenant'), (ua if isinstance(ua, dict) else {}).get('tenant')))
    print(f"RESET {name} on {target} tenant '{tenant}': server password = the stored one (not shown) · pokey.py api -Target {target} -As {name}")
    return 0


# ---- ui login: type a stored login into the app's login screen (qa.userRecipes.<r>.app.steps); the password never reaches stdout
def ui_login(target, as_, serial='', tenant=''):
    """Type stored target user credentials into the mobile app login screen per qa.userRecipes.<r>.app.steps (never logs password)."""
    from _kit.config import setting
    from pokey.lib.ui import ui_call
    if serial:
        os.environ['ANDROID_SERIAL'] = serial
    tf = pokey_targets()
    tg = tf['data'].get('targets') or {}
    t = resolve_target(tg, target)
    if not t:
        raise RuntimeError(f"Unknown target '{target}'. Known: {', '.join(tg)}")
    lp = login_pair(t, as_)
    u = lp['u'] + [None, None]
    if not u[0]:
        print(f"NO-USER '{as_}' in target {target}: pokey.py user list -Target {target}, or user create")
        return 2
    tenant = login_tenant(t, as_, tenant)
    app = user_recipe(target).get('app') or {}
    if not app.get('steps'):
        raise RuntimeError(f"kit.local.json qa.userRecipes entry for '{target}' has no app.steps ([{{ into: <resource-id>, text: '{{user}}' | "
                           "'{pass}' | '{tenant}', optional }, { key: <keycode> }, { tap: <resource-id> }, { wait: <text> }])")
    vars_ = {'user': str(u[0]), 'pass': str(u[1] or ''), 'tenant': tenant}
    android = setting('devices.type', 'none') != 'ios'
    from bossy.lib.screens import login_mark
    mark = login_mark(os.environ.get('ANDROID_SERIAL') or '')   # while it stands the dashboard takes no picture of this phone
    os.makedirs(os.path.dirname(mark), exist_ok=True)
    open(mark, 'w').close()
    try:
        _type_login(_list(app['steps']), vars_, android, ui_call)
    finally:
        with contextlib.suppress(FileNotFoundError):   # another sign-in with no serial shares the mark
            os.remove(mark)
    ser = os.environ.get('ANDROID_SERIAL')
    print(f"LOGIN typed for {as_} on {target} tenant '{tenant}'" + (f' ({ser})' if ser else ''))
    return 0


def _type_login(steps, vars_, android, ui_call):
    """The recipe's steps on the phone: into (type, never logged when it holds the password), key, tap, wait."""
    for s in steps:
        if s.get('into'):
            if s.get('optional') and not any(re.search(f"#\\S*{re.escape(str(s['into']))}$", x) for x in ui_call('dump')):
                print(f"skipped #{s['into']} (not on screen)")
                continue
            for x in ui_call('tapid', str(s['into'])):
                print(x)
            if android:
                ui_call('clear')
            ui_call('type', expand(str(s.get('text') or ''), vars_))
            print(f"typed #{s['into']}" + (' (hidden)' if '{pass}' in str(s.get('text') or '') else ''))
        elif s.get('key'):
            for x in ui_call('key', str(s['key'])):
                print(x)
        elif s.get('tap'):
            for x in ui_call('tapid', str(s['tap'])):
                print(x)
        elif s.get('wait'):
            for x in ui_call('wait', str(s['wait']), str(s.get('seconds') or '30')):
                print(x)
