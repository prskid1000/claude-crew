"""web_login.py: the web login of a browser.py session (port of lib/web_login.py). Usage: through browser.py. Exit codes: none.
web-login-types: webLogin.type form (path, fields, submit, rememberMeLabel) | sso-steps (steps: goto, fill {sel: val}, click, wait
sel|ms, waitUrl) | script (a .py whose main(page=, user=, pass_=, tenant=, target=, totp=) logs in) | storageState (file: cookies,
origins); {user} {pass} {tenant} {totp} fill the values; {totp} from users[as][2]. Targets resolve as pokey.py Resolve-PokeyTarget
(pokey/lib/targets.py). h = browser.py's helpers {nav, step, apply_state, on_login, fill, here}.

Sections: L14-20 totp · L23-31 resolve_secret · L34-77 login · L80-82 resolve_target · L85-89 web_login_of"""
import base64, hashlib, hmac, importlib.util, json, os.path as osp, re, struct, time

from pokey.lib import targets as _targets
from pokey.lib.common import resolve_secret_ref


def totp(secret, at=None):
    """RFC 6238 (30 s, 6 digits)."""
    s = re.sub(r'[^A-Z2-7]', '', str(secret).upper())
    key = base64.b32decode(s + '=' * (-len(s) % 8))
    h = hmac.new(key, struct.pack('>Q', int((time.time() if at is None else at / 1000) // 30)), hashlib.sha1).digest()
    o = h[19] & 15
    return f'{(struct.unpack(">I", h[o:o + 4])[0] & 0x7fffffff) % 1000000:06d}'


def resolve_secret(v):
    """A secret:<name> value (users, profiles; any secrets.store) through the kit's secret store; a plain value passes through."""
    try:
        r = resolve_secret_ref(v)
    except Exception as e:
        raise RuntimeError(f'secret {str(v)[7:]}: not resolved ({str(e).splitlines()[0][:200] if str(e) else type(e).__name__})') from e
    if isinstance(v, str) and v.startswith('secret:') and not r:
        raise RuntimeError(f'secret {v[7:]}: not resolved (empty)')
    return r


def login(page, t, tenant, as_, h):
    """The login of user as_ (users[as_] = [login, password, totp seed]; a profile: its login, store secret, fields.tenant) -> tenant."""
    lg = t['webLogin']
    typ = lg.get('type') or 'form'
    pf = (t.get('profiles') or {}).get(as_) or {}
    pu = re.match(r'^targets/[^/]+/([^/]+)/password$', pf.get('secret') or '')
    users = t.get('users') or {}
    row = users.get(as_) or (pu and users.get(pu.group(1))) or []
    user0, pass0, otp = (list(row) + [None, None, None])[:3]
    user = pf.get('login') or user0
    if not user:
        raise RuntimeError(f'no user "{as_}" in this target')
    pw = resolve_secret(f"secret:{pf['secret']}" if pf.get('secret') and not pu else pass0)
    code = totp(resolve_secret(otp)) if otp else ''
    if (pf.get('fields') or {}).get('tenant') and not tenant:
        tenant = pf['fields']['tenant']

    def f(s):
        return h['fill'](s, user, pw, tenant).replace('{totp}', code or '')
    if typ == 'storageState':
        with open(osp.join(h['here'], lg['file']), encoding='utf-8') as fh:
            h['apply_state'](page, json.load(fh))
        h['nav'](page, t['web'] + '/', 'networkidle')
    elif typ == 'script':
        sp = importlib.util.spec_from_file_location('kit_web_login_script', osp.join(h['here'], lg['script']))
        mod = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(mod)
        mod.main(page=page, user=user, pass_=pw, tenant=tenant, target=t, totp=code)
    elif typ in ('sso-steps', 'form'):
        h['nav'](page, t['web'] + (lg.get('path') or '/'), 'networkidle')
        if not h['on_login'](page, t):
            return tenant   # logged in: never log out
        if typ == 'sso-steps':
            for s in lg.get('steps') or []:
                h['step'](page, s, f)
        else:
            h['step'](page, {'fill': lg.get('fields') or {}}, f)
            if lg.get('rememberMeLabel'):
                page.evaluate("""(lb) => { const c = [...document.querySelectorAll('label')].find((e) => e.innerText.trim().toLowerCase()
                  === lb.toLowerCase())?.querySelector('[type=checkbox]'); c?.checked || c?.click() }""", lg['rememberMeLabel'])
            h['step'](page, {'click': lg.get('submit')}, f)
    else:
        raise RuntimeError(f'webLogin.type {typ}: form | sso-steps | script | storageState')
    return tenant


def resolve_target(name, targets):
    """A target by name: an entry with its own URLs as is; a lane name = the base target on that lane's ports (targets.py)."""
    return _targets.resolve_target(targets, name)


def web_login_of(t, as_):
    """userAuth.<as>.webLogin over webLogin: a login's own web login page and fields (a super admin's), as pokey api for auth."""
    if not t.get('webLogin'):
        return t.get('webLogin')
    return {**t['webLogin'], **(((t.get('userAuth') or {}).get(as_) or {}).get('webLogin') or {})}


# registry (parity.json login): the web surface (browser.py login()) reads users, profiles and secret:<name> refs (resolve_secret)
ADAPTERS = {'login': {}}
ADAPTERS['login']['web'] = {'users': True, 'profiles': True, 'secretRefs': resolve_secret}
ADAPTERS['login']['api'] = ADAPTERS['login']['app'] = {'users': True, 'secretRefs': True, 'profiles': True}   # api / app logins: users, secret refs, profiles (pokey targets)
