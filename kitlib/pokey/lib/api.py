"""pokey api: call a target API as a test user (users, login + refresh, auth kinds login/none/token/query/basic/cookie/command +
local api-auth adapters, client certs, test traffic mark, evidence JSON). Usage: verb `api` (pokey.py VERBS); call() runs in process.
Exit codes: 0 ok · 1 HTTP >= 400 / no answer / crash · 2 NO-USER, usage.
Sections: L16-103 auth · L106-470 call · L473-527 verb"""
import base64, contextlib, datetime as dt, http.cookiejar, json, os, os.path as osp, re, ssl, sys, time, urllib.error, urllib.parse, urllib.request

from _kit import cli, log, net, params, paths
from _kit.jsonio import read_text, write_atomic
from _kit.net import split_command
from _kit.os_ import test_mark
from _kit.proc import run_exe
from pokey.lib.common import mem
from pokey.lib.targets import (api_user, bird_name, env_pins, lane_target, login_pair, login_tenant, pokey_targets, production_target,
                               resolve_target, targets_file)

# ---- auth: presets under the target's own auth fields; the token in a login answer
PRESETS = {'oauth2': {'type': 'login', 'contentType': 'form', 'tokenField': 'access_token', 'refreshField': 'refresh_token'},
           'oidc': {'type': 'login', 'tokenField': 'id_token'}}
SIGNER_SEC = 120   # param-ok: hang bound of an auth.cmd signer, both forms
# a secret-named query or form parameter's value: redacted in saved evidence (body strings and the request URL)
SECRET_PARAM = re.compile(r'(?i)((?:^|[?&])[^=&\s?/]*(?:pass(?:word)?|passwd|pwd|token|secret|key|sig(?:nature)?|authorization|cookie|credentials?)'
                          r'(?:[-_]?(?:confirm|confirmation|hash|id))?=)[^&\s]*')   # the name ends in a secret word: consignmentNo, keyword stay


class ApiError(Exception):
    """Error raised by API helpers ('Api FAILED: <msg>', exit 1)."""


class NoUser(Exception):
    """NO-USER: printed, exit 2 (in process: raised to the caller)."""


def resolve_auth(a):
    """Resolve-ApiAuth: auth.preset's fields, then the target's non-empty auth fields."""
    o, pn = {}, str((a or {}).get('preset') or '')
    if pn:
        if pn not in PRESETS:
            raise ApiError(f"auth.preset '{pn}' unknown (built in: {', '.join(sorted(PRESETS))})")
        o.update(PRESETS[pn])
    o.update({k: v for k, v in (a or {}).items() if v is not None and str(v) != ''})
    return o


def login_token(a, content):
    """Get-ApiLoginToken: auth.tokenField, else api.tokenFields in order; a bare string answer is the token."""
    from _kit.config import setting
    try:
        j = json.loads(content)
    except (ValueError, TypeError):
        s = str(content or '').strip()
        return s if s and not re.search(r'[\s<{]', s) else None
    if isinstance(j, str):
        return j
    fields = [str(a['tokenField'])] if a.get('tokenField') else [x for x in (setting('api.tokenFields', []) or []) if x]
    if not fields:
        keys = ', '.join(list(j)[:12]) if isinstance(j, dict) else ''
        raise ApiError('the login answer is JSON but no token field is set: targets.local.json auth.tokenField or auth.preset '
                       f"({', '.join(sorted(PRESETS))}), or kit.local.json api.tokenFields (answer fields: {keys})")
    for f in fields:
        v = j
        for k in f.split('.'):
            v = mem(v, k)
        if v:
            return str(v)
    return None


def auth_headers(kind, a, u, tok, method, uri, body, fill):
    """Get-ApiAuthHeaders (basic, cookie + CSRF, command signer) and the core kinds' header."""
    h = {}
    if kind == 'basic':
        h['Authorization'] = 'Basic ' + base64.b64encode(f'{u[0]}:{u[1]}'.encode()).decode()
    elif kind == 'cookie':
        h['Cookie'] = tok
        cc = a.get('csrfCookie')
        m = cc and re.search(f'(?:^|; ){re.escape(cc)}=([^;]+)', tok or '')
        if m:
            h[a.get('csrfHeader') or 'X-XSRF-TOKEN'] = urllib.parse.unquote(m.group(1))
    elif kind == 'command':
        line, env = str(a.get('cmd') or ''), {**os.environ, 'KIT_API_BODY': body or ''}
        hung = ApiError(f'auth.cmd signer gave no headers within {SIGNER_SEC} s (a hung signer): run it by hand')
        if re.search(r'[|><&^]', line):  # a pipe or redirect in the signer itself: the shell, as pokey.py does
            sl = fill(line).replace('{method}', method.upper()).replace('{url}', uri)   # run_exe kills the tree: a grandchild holding the pipe too
            r = (run_exe(os.environ.get('COMSPEC') or 'cmd.exe', raw=f'/d /s /c "{sl}"', timeout=SIGNER_SEC, env=env) if os.name == 'nt'
                 else run_exe('/bin/sh', ['-c', sl], timeout=SIGNER_SEC, env=env))
            if r.timed_out:
                raise hung
            out = r.out
        else:  # argv, no shell: a URL's & or | stays one argument; {user} {pass} {tenant} ... are kept for fill, per token
            keep = {k: '{' + k + '}' for k in re.findall(r'\{(\w+)\}', line)}
            argv = [fill(t) for t in split_command(line, {**keep, 'method': method.upper(), 'url': uri})]
            r = run_exe(argv[0], argv[1:], timeout=SIGNER_SEC, env=env) if argv else None
            if r and r.timed_out:
                raise hung
            out = r.out if r else ''
        for ln in (out or '').splitlines():
            m = re.match(r'^\s*([\w-]+)\s*:\s*(.*)$', ln)
            if m:
                h[m.group(1)] = m.group(2)
    elif kind not in ('none', 'query'):
        n, _, v = str(a.get('header') or 'Authorization: Bearer {token}').partition(':')
        h[n.strip()] = v.strip().replace('{token}', tok or '')
    return h


# ---- call: one HTTP request; text answers are str, others bytes
def _tls(a):
    """auth.cert (PFX) -> an SSL context with the client certificate, else None."""
    if not a.get('cert'):
        return None
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, pkcs12
    with open(str(a['cert']), 'rb') as fh:
        key, cert, _ = pkcs12.load_key_and_certificates(fh.read(), str(a.get('certPass') or '').encode() or None)
    tmp = osp.join(paths.kit_path('tokens', create=True), f'cert-{os.getpid()}.pem')
    with open(tmp, 'wb') as fh:
        fh.write(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()) + cert.public_bytes(Encoding.PEM))
    try:
        ctx = ssl.create_default_context()
        ctx.load_cert_chain(tmp)
    finally:
        os.remove(tmp)
    return ctx


_TEXT = re.compile(r'(?i)^text/|json|xml|javascript|x-www-form-urlencoded|^$')


def _hmap(pairs):
    sk = log.LOG['secretKey']
    m = {}
    for k, v in pairs:
        lk = str(k).lower()
        val = '[redacted]' if re.search(sk, str(k), re.I) or re.search('(?i)cookie', str(k)) else str(v)
        m[lk] = f'{m[lk]}, {val}' if lk in m and m[lk] != '[redacted]' else val
    return m


class HttpsCookies(http.cookiejar.DefaultCookiePolicy):
    """A cookie an https answer set goes to https only, marked Secure or not: a redirect of the login to http takes no session along."""
    def set_ok(self, cookie, request):
        cookie.secure = cookie.secure or request.type == 'https'
        return super().set_ok(cookie, request)


def send_http(method, uri, headers, body, ctype, timeout, ctx=None, handlers=(), ua=None):
    """-> (status, content str | bytes, content-type, header map); no answer: (0, 'ERR <msg>', '', {})."""
    h = dict(headers)
    if ua and not any(k.lower() == 'user-agent' for k in h):
        h['User-Agent'] = ua
    data = body.encode('utf-8') if isinstance(body, str) else body
    if data is not None and not any(k.lower() == 'content-type' for k in h):
        h['Content-Type'] = ctype
    req = urllib.request.Request(uri, data=data, headers=h, method=method.upper())
    try:
        r = net.open_url(req, timeout, ctx, handlers)
    except urllib.error.HTTPError as e:
        r = e
    except Exception as e:   # no answer (DNS, refused, timeout, TLS)
        return 0, f'ERR {getattr(e, "reason", None) or e}', '', {}
    raw = r.read() or b''
    ct = r.headers.get('Content-Type') or ''
    content = raw.decode('utf-8', 'replace') if _TEXT.search(ct.split(';')[0].strip()) else raw
    return int(getattr(r, 'status', None) or r.code), content, ct, _hmap(r.headers.items())


def _ext(rhead, ctype, b):
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", str(rhead.get('content-disposition') or ''))
    ext = (re.match(r'\.[A-Za-z0-9]{1,10}', osp.splitext(m.group(1))[1]) or [''])[0] if m else ''   # an encoded-word name ends '.png?=' (Errno 22)
    if not ext:
        ext = next((e for rx, e in (('png', '.png'), ('jpe?g', '.jpg'), ('pdf', '.pdf'), ('zip', '.zip'), ('csv', '.csv'), ('sheet|excel', '.xlsx'))
                    if re.search(rx, ctype or '', re.I)), '')
    if not ext:
        hx = b[:4].hex().upper()
        ext = next((e for p, e in (('25504446', '.pdf'), ('89504E47', '.png'), ('FFD8FF', '.jpg'), ('504B0304', '.zip')) if hx.startswith(p)), '')
        if not ext:
            try:
                if ctype and 'octet-stream' not in ctype:
                    raise ValueError
                b.decode('utf-8', 'strict')
                ext = '.txt'
            except ValueError:
                ext = '.bin'
    return ext


def _safe_name(s):
    return re.sub(r'[^\w.\-]', '_', s)


def login_file(target, tenant, as_):
    """Where one user's login is kept between calls; .key: a private file by its name, so no agent's read or search shows it (_kit/private_files.py)."""
    d = paths.kit_path('tokens', create=True)
    for n in os.listdir(d):
        if n.endswith('.txt'):   # saved before .key: any agent could print it
            with contextlib.suppress(OSError):
                os.remove(osp.join(d, n))
    return osp.join(d, _safe_name(f'{target}-{tenant}-{as_}.key'))


def clear_login_hold(target, as_, tenants):
    """Drop a login's refused marks for exactly these tenants (names hold '-': never a prefix match); pokey user reset."""
    for tn in {str(x or '') for x in tenants}:
        f = login_file(target, tn, as_) + '.refused'
        if osp.isfile(f):
            os.remove(f)


def call(path, method='GET', body=None, target=None, as_='', tenant=None, save=None, out_dir=None, headers=None,
         content_type='application/json', timeout_sec=180, anonymous=False, no_exit=False, tenant_given=False):
    """Execute an API call against target and return (lines, rc); when no_exit=True, NO-USER raises NoUser."""
    out_dir = re.sub(r'^/([A-Za-z])/', r'\1:/', out_dir or '') or None
    save = re.sub(r'^/([A-Za-z])/', r'\1:/', save or '') or None
    if save and re.search(r'[\x00-\x1f]', save):
        raise ApiError(f"-Save '{re.sub(r'[\x00-\x1f]', '?', save)}' holds a control character (shown as ?): an escape like \\b or \\a in the "
                       "caller's string; pass a plain name such as CODE-T1_01_post")
    save_in = save
    if save and re.match(r'^([A-Za-z]:[\\/]|\\\\).*[^\\/]$', save):
        if out_dir:
            raise ApiError(f"-Save '{save}' is a full path and -OutDir is set too: give the folder once")
        out_dir, save = osp.dirname(save), osp.basename(save)
    if save:
        save = re.sub(r'(?i)\.json$', '', save)
    if save_in and not re.fullmatch(r'[^\\/:*?"<>|]+', save or ''):
        raise ApiError(f"-Save '{save_in}' is not a file name (none of \\ / : * ? \" < > |, not empty): a name, or a full file path; the folder goes in -OutDir")
    if out_dir and not osp.isabs(out_dir):
        raise ApiError(f"-OutDir must be an absolute folder path, got '{out_dir}' (a variable holding an object?)")
    m = re.match(r'^[A-Za-z]:[\\/].*?[\\/]Git[\\/](?P<rest>.*)$', path)
    if m:   # undo Git Bash's '/api/x' -> Git path rewrite
        p0, path = path, '/' + m.group('rest').replace('\\', '/')
        log.write_log('calls', 'msys-path', {'from': p0, 'to': path})
    cfg_file = targets_file()
    if not osp.isfile(cfg_file):
        raise ApiError(f'Missing {cfg_file} - run bossy.py setup -WriteLocal, then fill it in')
    cfg = pokey_targets()['data']
    tg = cfg.get('targets') or {}
    target = target or cfg.get('default')
    pin = env_pins()
    if pin and target not in pin:
        raise ApiError(f"target '{target}' is not this QA run's target ({', '.join(pin)}): a run tests only its own env (run.json target / alsoTargets)")
    t = resolve_target(tg, target)
    lines = []
    m = re.match(r'^(?P<b>.+?)(?P<k>\d+)$', target or '')
    if not t and m and mem(tg, f"{m.group('b')}-{bird_name(int(m.group('k'))).lower()}"):
        nk = f"{m.group('b')}-{bird_name(int(m.group('k'))).lower()}"
        print(f"WARNING: old lane target '{target}': use {nk}", file=sys.stderr)
        target, t = nk, resolve_target(tg, nk)
    if not t:
        t = lane_target(tg, target)
    if not t:
        hint = ' (a local env lane <target>-<bird>: its base target must point at lane 1 ports; envy.py envs)' if re.search(r'\d$|-[a-z]+$', target or '') else ''
        raise ApiError(f"Unknown target '{target}'. Known: {', '.join(tg)}{hint}")
    t = dict(t)
    a = resolve_auth(t.get('auth'))
    kind = str(a.get('type') or '') or 'login'
    if anonymous:
        if as_:
            raise ApiError('-Anonymous sends no login: drop -As')
        kind = 'none'
    users = t.get('users') or {}
    if not as_ and kind != 'none':
        who0 = api_user(t)
        if who0 is None:
            nu = (f"NO-USER target {target} has several users and none is chosen (not retried): pass -As <user>, or set targets.local.json "
                  f"targets.{target}.defaultUser or kit.local.json api.defaultUser. Known: {', '.join(users)}")
            if no_exit:
                raise NoUser(nu)
            return [nu], 2
        as_ = who0
    lp = login_pair(t, as_)
    u, pf = lp['u'] + [None, None], lp['pf']
    pf_fields = {}
    if pf:
        if pf.get('auth'):
            t['userAuth'] = {as_: pf['auth']}
        pf_fields = {fk: str(fv) for fk, fv in (pf.get('fields') or {}).items() if fk != 'tenant'}
    if not mem(users, as_) and not pf and kind != 'none':
        holders = [n for n, v in tg.items() if n != target and mem((v or {}).get('users'), as_)]
        nu = (f"NO-USER '{as_}' in target {target} (not retried: add it to targets.local.json or use another -As). Known: {', '.join(users)}"
              + (f". '{as_}' is in target(s) {', '.join(holders)}: -Target {holders[0]} -As {as_}" if holders else ''))
        if no_exit:
            raise NoUser(nu)
        return [nu], 2
    ua = mem(t.get('userAuth'), as_)
    if ua:
        a = resolve_auth({**a, **{k: v for k, v in ua.items() if k not in ('tenant', 'webLogin') and v is not None}})
        kind = str(a.get('type') or '') or 'login'
    tenant = login_tenant(t, as_, tenant if tenant_given else '')   # the one chain ui login uses too
    base = str(t.get('api') or '').replace('{tenant}', tenant).rstrip('/')
    for fk, fv in pf_fields.items():
        base = base.replace('{' + fk + '}', fv)
    uri = path if re.match(r'^https?://', path, re.I) else base + path
    if kind != 'none' and re.match(r'^https?://', uri, re.I):   # its login goes only to an address the target names, on every auth kind
        def fold(x):
            for fk, fv in {'tenant': tenant, **pf_fields}.items():
                x = x.replace('{' + fk + '}', fv)
            return x.lower()
        if not any(net.same_place(fold(h), uri) for h in re.findall(r'https?://[^/"\\\s?#]+', json.dumps(t), re.I)):
            raise ApiError(f"{urllib.parse.urlsplit(uri).netloc} is not an address of target '{target}': the login of {as_} is not sent there (a path of its api, or a target of its own)")
    core_kinds = ('login', 'none', 'token', 'query')
    if kind not in core_kinds and kind not in ('basic', 'cookie', 'command'):
        from _kit import adapters
        if adapters.load('api-auth', kind):
            bp = {'Method': method, 'Path': path, 'Body': body, 'Target': target, 'As': as_, 'Tenant': tenant, 'Save': save, 'OutDir': out_dir,
                  'Headers': headers or {}, 'ContentType': content_type, 'TimeoutSec': timeout_sec}
            r = adapters.invoke('api-auth', kind, 'invoke', bp)
            return ([str(x) for x in r] if isinstance(r, list) else [str(r)] if r is not None else []), 0
        raise ApiError(f"target '{target}' auth.type '{kind}' unknown: {', '.join(core_kinds)}, basic, cookie, command")
    if not t.get('api') and not re.match(r'^https?://', path, re.I):
        raise ApiError(f"target '{target}' has no api URL (web-only: use browser.py)")
    if kind == 'query':
        uri += ('&' if '?' in uri else '?') + f"{a.get('param')}={urllib.parse.quote(str(u[1] or ''), safe='')}"
    ctx = _tls(a)

    def fill(s):
        fs = str(s or '').replace('{user}', str(u[0] or '')).replace('{pass}', str(u[1] or '')).replace('{tenant}', tenant)
        for fk, fv in pf_fields.items():
            fs = fs.replace('{' + fk + '}', fv)
        return fs

    cache = login_file(target, tenant, as_)
    fail_mark = cache + '.refused'
    who = f"LOGIN-FAIL target={target} tenant='{tenant}' user={as_}"
    reset_hint = '' if production_target(target, t) else (f'; store right but the server differs (a local lane DB): ENV-FIX, the fixer runs '
                                                         f'pokey.py user reset -Target {target} -Name {as_}')
    st = {'rt': None, 'sent': {}}
    mark = test_mark()

    def login(refresh=False):
        fm = osp.getmtime(fail_mark) if osp.isfile(fail_mark) else None
        if not refresh and fm and fm > osp.getmtime(cfg_file) and (time.time() - fm) / 60 < float(params.param('api.loginHoldMinutes') or 0):
            raise ApiError(f"{who}: not retried, refused at {dt.datetime.fromtimestamp(fm).strftime('%H:%M')} ({read_text(fail_mark)}); fix "
                           f'targets.local.json targets.{target}.users.{as_}, then retry (api.loginHoldMinutes){reset_hint}')
        b = {k: fill(v) if isinstance(v, str) else v for k, v in (a.get('body') or {}).items()}
        if refresh:
            cid = b.get('client_id')
            b = {'grant_type': 'refresh_token', 'refresh_token': st['rt'], **({'client_id': cid} if cid else {})}
        lu = fill(a.get('path') if re.match(r'^https?://', str(a.get('path') or '')) else base + str(a.get('path') or ''))
        form = a.get('contentType') == 'form' or refresh
        jar = http.cookiejar.CookieJar(HttpsCookies())
        hd = dict(mark['headers']) if mark else {}
        data = urllib.parse.urlencode({k: '' if v is None else v for k, v in b.items()}) if form else json.dumps(b)
        code, content, _, _ = send_http('POST', lu, hd, data, 'application/x-www-form-urlencoded' if form else 'application/json', params.num('api.loginTimeoutSec'), ctx, [urllib.request.HTTPCookieProcessor(jar)],
                                   ua=mark['ua'] if mark else None)
        if code == 0 or code >= 400:
            msg = re.sub(r'\s+', ' ', str(content or ''))
            if u[1]:   # a server may repeat the request
                msg = msg.replace(str(u[1]), '[redacted]')
            msg = log.redact(msg)
            if refresh or code not in (401, 403):
                raise ApiError(f'{lu}: HTTP {code} {msg[:300]}')
            if code == 401:
                with open(fail_mark, 'w', encoding='utf-8') as fh:
                    fh.write(f'HTTP {code}')
            raise ApiError(f'{who}: login refused (HTTP {code}): check targets.local.json targets.{target}.users.{as_} (password; the '
                           f"user's tenant: -Tenant) and auth.path{reset_hint}. {msg[:200]}")
        if kind == 'cookie':
            tok = '; '.join(f'{c.name}={c.value}' for c in jar)
        else:
            tok = login_token(a, content)
            if a.get('refreshField'):
                try:
                    nrt = json.loads(content)
                except (ValueError, TypeError):   # a bare token answer holds no refresh token
                    nrt = None
                for k in str(a['refreshField']).split('.'):
                    nrt = mem(nrt, k)
                if nrt:
                    st['rt'] = nrt
        if not tok:
            tf = f" (auth.tokenField {a['tokenField']})" if a.get('tokenField') else ''
            raise ApiError(f'login to {target} as {as_} returned no token{tf}')
        if fm:
            try:
                params.add_obs('api.loginHoldMinutes', (time.time() - fm) / 60)
            except Exception:
                pass
        if osp.isfile(fail_mark):
            os.remove(fail_mark)
        write_atomic(cache, f"{tok}\n{st['rt'] or ''}")   # calls side by side read it: never half a token
        return tok

    tok, is_login = None, kind in ('login', 'cookie')
    if is_login:
        if osp.isfile(cache) and osp.getmtime(cache) >= osp.getmtime(cfg_file):   # the account behind the name may have changed since
            parts = (read_text(cache) or '').splitlines() + ['', '']
            tok, st['rt'] = parts[0], parts[1] or None
        if not str(tok or '').strip():
            tok = login()
    elif kind == 'token':
        tok = a.get('token') or str(u[1] or '')

    def do_call(tk):
        h = auth_headers(kind, a, u, tk, method, uri, body, fill)
        if mark:
            h.update(mark['headers'])
        h.update(headers or {})
        if tenant and t.get('tenantHeader'):
            h[t['tenantHeader']] = tenant
        st['sent'] = h
        return send_http(method, uri, h, body, content_type, timeout_sec, ctx=ctx, ua=mark['ua'] if mark else None)

    t0 = time.monotonic()
    res = do_call(tok)
    if res[0] == 401 and is_login:   # token expired: once more
        if st['rt']:
            try:
                tok = login(refresh=True)
            except ApiError:
                tok = login()
        else:
            tok = login()
        t0 = time.monotonic()
        res = do_call(tok)
    ms = int((time.monotonic() - t0) * 1000)
    status, content, ctype, rhead = res
    if isinstance(content, bytes):
        bts, content = content, f'[binary {len(content)} bytes, {ctype}]'
        if save and not bts:
            content += ' (empty: no .body file)'
        elif save:
            bdir = out_dir or paths.kit_path('evidence')
            os.makedirs(bdir, exist_ok=True)
            bf = osp.join(bdir, f'{save}.body{_ext(rhead, ctype, bts)}')
            with open(bf, 'wb') as fh:
                fh.write(bts)
            content += f' saved to {bf}'
    if save:
        out_dir = out_dir or paths.kit_path('evidence')
        os.makedirs(out_dir, exist_ok=True)
        sk = log.LOG['secretKey']
        raw_urls = []   # a signed URL the saved file redacts (S3 resultUrl): printed once, else unusable for the download

        def redact(o):
            if isinstance(o, dict):
                return {k: '[redacted]' if re.search(sk, str(k), re.I) else redact(v) for k, v in o.items()}
            if isinstance(o, list):
                return [redact(x) for x in o]
            if isinstance(o, str):
                was = o
                o = SECRET_PARAM.sub(r'\1[redacted]', o)
                if len(str(u[1] or '')) >= 8:
                    o = o.replace(str(u[1]), '[redacted]')
                if o != was and re.match(r'https?://\S+$', was) and str(u[1] or '\0') not in was:
                    raw_urls.append(was)
            return o

        parse = lambda s: save_body(s, redact)
        m = re.match(r'^([A-Za-z0-9]+)-([A-Za-z]*\d+)', save)
        doc = {'meta': {'code': m.group(1) if m else '', 'check': m.group(2) if m else '', 'target': target, 'tenant': tenant, 'user': str(u[0] or ''),
                        'at': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'durationMs': ms, 'tool': 'pokey.py api'},
               'request': {'method': method.upper(), 'url': SECRET_PARAM.sub(r'\1[redacted]', uri),
                           'headers': {k: '[redacted]' if re.search(sk, k, re.I) else v for k, v in st['sent'].items()}, 'body': parse(body)},
               'response': {'status': status, 'headers': rhead or {'content-type': ctype}, 'body': parse(content)}}
        write_atomic(osp.join(out_dir, f'{save}.json'), json.dumps(doc, indent=2, ensure_ascii=False))
    lines += [f'HTTP {status}'] + ([] if content is None else [content])
    lines += [f'URL {x} (signed; redacted in {save}.json)' for x in dict.fromkeys(raw_urls if save else [])]
    return lines, (1 if not status or int(status) >= 400 else 0)


def save_body(s, redact=lambda o: o):
    """A body as the -Save file keeps it: JSON whole up to 4 MB (a cut JSON text never parses: faults 2026-12-21 json-input), other text
    up to 200 KB, else {_truncated, text}."""
    if not s:
        return None
    if len(s.encode('utf-8', 'replace')) <= 4 * 1024 * 1024:   # bytes, as the guard's 4 MB walk cap counts them
        try:
            return redact(json.loads(s))
        except ValueError:
            pass
    return {'_truncated': True, 'text': redact(s[:200 * 1024])} if len(s) > 200 * 1024 else redact(s)


# ---- verb: api -Target <t> -As <user> -Method <M> -Path '/...' (or api <M> '/...')
def _unsaved(save):
    """The end of a failure line when the call stopped before an answer: a later step opening the -Save file finds none, or an old one."""
    return f"; NOTHING SAVED for -Save '{save}' (a file of that name is from an earlier call)" if save else ''


def api(path: str = '', path_after_method: str = '', *, method='GET', body='', target='', as_='', tenant='', save='', out_dir='',
        content_type='application/json', timeout_sec: int = 180, anonymous: bool = False):
    """Run `api` CLI verb: print 'HTTP <status>' and response body; exit 1 on HTTP >= 400 or error, 2 on NO-USER."""
    if not path:   # the usage with a -Path example, not a bare 'missing -Path' (retro digests: 92 hits)
        got = ' '.join(f'{k}={str(v)[:40]}' for k, v in (('method', method), ('target', target), ('as', as_), ('save', save)) if v and v != 'GET') + (f' body=<{len(body)} chars>' if body else '')
        cli.stop("usage: pokey.py api -Target <t> -As <user> -Method <M> -Path '/...' (or api <M> '/...'; -Uri / -Url / -Endpoint = -Path) [-Body <json | @file>] "
                 "[-ContentType <type>] [-Tenant <t>] [-Save <name | full path> -OutDir <abs dir>] [-TimeoutSec <s>] [-Anonymous]"
                 + (f"; received without a path: {got}" if got else '') + _unsaved(save))
    if path_after_method and re.fullmatch(r'GET|POST|PUT|PATCH|DELETE|HEAD', path):
        method, path = path, path_after_method
    elif path_after_method:
        cli.fail('Api', f"a second positional '{path_after_method}': use -Method <M> -Path '/...'" + _unsaved(save))
    if body.startswith('@') and (osp.isfile(re.sub(r'^/([A-Za-z])/', r'\1:/', body[1:])) or re.search(r'[\\/]|\.json$', body)):   # -Body @<file>: a body over the Windows 32k command line (faults 2026-12-08: WinError 206)
        bf = re.sub(r'^/([A-Za-z])/', r'\1:/', body[1:])
        if not osp.isfile(bf):
            cli.fail('Api', f'-Body @{bf}: no such file{_unsaved(save)}')
    else:
        bf = ''
    try:
        if bf:
            with open(bf, encoding='utf-8-sig') as fh:
                body = fh.read()
        lines, rc = call(path, method, body or None, target or None, as_, tenant or None, save or None, out_dir or None, None, content_type,
                         timeout_sec, anonymous, tenant_given=bool(tenant))
    except ApiError as e:
        cli.fail('Api', str(e) + _unsaved(save))
    except Exception:   # a crash (an answer that stalls mid-body, a missing cert): run_verb prints the error
        if save:
            print(f'Api{_unsaved(save)}', file=sys.stderr)
        raise
    if rc == 2:
        log.CALL['why'] = lines[0]   # the calls log keeps it: NO-USER goes to stdout
    if rc == 2 and save:   # NO-USER goes to stdout, which a chained read often sends to /dev/null
        print(f'NO-USER{_unsaved(save)}', file=sys.stderr)
    cli.put(lines)   # output piped to head: stops printing, keeps rc and the record below
    if not rc and method.upper() not in ('GET', 'HEAD'):   # the practice ledger (plan P1 C2): API writes, path without its query
        from bossy.lib.practice_capture import record_action
        record_action('api', [], m=method.upper(), p=path.split('?')[0][:120], t=target)
    return rc


def _stop_note(tokens):
    """cli.run_verb's flag errors stop before api() runs: the same ending, -Save read from the raw tokens."""
    t = [str(x) for x in tokens]
    return _unsaved(next((x.split(':', 1)[1] if ':' in x else ''.join(t[i + 1:i + 2]) for i, x in enumerate(t) if re.match(r'(?i)-save(:|$)', x)), ''))


api.__kit_stop_note__ = _stop_note
api.__kit_aliases__ = {'path': ['uri', 'url', 'endpoint'], 'timeout_sec': ['timeoutseconds']}
