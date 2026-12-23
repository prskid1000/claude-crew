"""kitbag_parity.py (plugin): every adapter x its family's verbs: native / fallback / gap (lint PARITY; kitlib/crafty/parity.json).

  python -X utf8 kitlib/bossy/kitbag.py parity [--all: the whole matrix] [--json] | parity next [--n 3; 0 = all]   # next: cells to close first
Exit codes: 0 ok · 1 parity problems.
Sections: L8-347 parity
"""

# ---- parity: every adapter x its family's verbs (kit-admin.md "Parity", kitlib/crafty/parity.json)
# a registration: Register-KitAdapter <kind> <name> <@{...} | $var[.Clone()]> (ps1) or ADAPTERS['<kind>']['<name>'] = {...} (py)
AD_REG = re.compile(r"""\bregister\(\s*['"]([\w-]+)['"],\s*['"]([\w-]+)['"],\s*|ADAPTERS(?:\[['"]([\w-]+)['"]\]|\.setdefault\(['"]([\w-]+)['"],\s*\{\}\))\[['"]([\w-]+)['"]\]\s*=""")
AD_KEY = re.compile(r"""(['"]?)([\w.*-]+)\1\s*(=(?!=)|:)""")   # a key of an adapter's hashtable / dict
AD_DELEGATE = re.compile(r"""\$KitAdapters(?:\.([\w-]+)|\[['"]([\w-]+)['"]\])(?:\.([\w-]+)|\[['"]([\w-]+)['"]\])""")   # '*' = another adapter's verbs
ktext = lambda k, rel: k.texts.get(rel) or read(osp.join(k.dir, rel))   # settings.json: not in every k.texts
AD_EXT, AD_COMMENT = ('.py',), r'(?m)^[ \t]*(#|//).*$'   # adapters.register(kind, name, {...}) or ADAPTERS['<kind>']['<name>'] = {...} (lib/browser.py)
kebab = lambda v: re.sub('([A-Z])', r'-\1', v).lower()   # cap commentEdit = verb comment-edit
# a verb whose whole body only refuses: { [param(..)] throw 'UNSUPPORTED ..' | '..not supported' } (ps1), lambda ..: sys.exit / raise (py)
AD_STUB = re.compile(r"""(?:\{\s*(?:param\([^)]*\)\s*;?\s*)?throw|lambda[^:\n]*:\s*(?:sys\.exit|raise\s+\w+)\()\s*\(?\s*[f$]?['"][^'"\n]*(?:UNSUPPORTED|not supported)[^\n]*""", re.I)
AD_ROUTERS = {'Invoke-HostVerb': ('git-host', {'ci.': 'ci'})}   # a dispatcher whose family is computed, not literal: (family, {verb prefix: family})

def adapter_calls(k):
    """{family: {verb: 'file:line'}} of every literal verb or cap the kit's code dispatches (owner 2026-11-24: cells from code, not
    only parity.json): Invoke-KitAdapter <fam> <name> <verb>, Test-KitCap <fam> <name> <cap>, any function that forwards $Verb /
    $Cap to them (found, never listed: __TrA, __TrCan), AD_ROUTERS, and Python `<var> = ADAPTERS['<fam>']...` then <var>['<verb>']
    / .get('<verb>') within 15 lines."""
    out, texts = {}, {f: re.sub(AD_COMMENT, '', t) for f, t in k.texts.items() if re.match(r'(skills|kitlib(?!/tests/)|workflows)/', f) and f.endswith(AD_EXT)
                      and '.local.' not in f and '/kitbag' not in f}
    def add(fam, v, f, t, i):
        if fam and re.match(r'^[A-Za-z][\w.-]*$', v or ''):
            out.setdefault(fam, {}).setdefault(v, f'{f}:{t.count(chr(10), 0, i) + 1}')
    fwd = {}   # forwarding function -> its family (a literal family, the verb or cap passed through)
    for f, t in texts.items():
        for m in re.finditer(r"""(?:Invoke-KitAdapter|Test-KitCap)\s+'?([\w-]+)'?\s+\S+\s+\$(?:Verb|Cap)\b""", t):
            fn = list(re.finditer(r'(?m)^\s*function\s+([\w-]+)', t[:m.start()]))
            if fn:
                fwd[fn[-1].group(1)] = (m.group(1), {})
    for f, t in texts.items():
        for m in re.finditer(r"""(?:Invoke-KitAdapter|Test-KitCap)\s+'([\w-]+)'\s+\S+\s+'?([A-Za-z][\w.-]*)'?|(?:Invoke-KitAdapter|Test-KitCap)\s+([a-z][\w-]*)\s+\S+\s+'?([A-Za-z][\w.-]*)'?""", t):
            add(m.group(1) or m.group(3), m.group(2) or m.group(4), f, t, m.start())
        for fn, (fam, pre) in {**fwd, **AD_ROUTERS}.items():
            for m in re.finditer(r"""(?<![\w$-])%s\s+'?([A-Za-z][\w.-]*)'?""" % re.escape(fn), t):
                p = next((x for x in pre if m.group(1).startswith(x)), None)
                add(pre[p] if p else fam, m.group(1)[len(p):] if p else m.group(1), f, t, m.start())
        if f.endswith('.py'):
            for m in re.finditer(r"""(?:(\w+)\s*=|for\s+\w+\s*,\s*(\w+)\s+in)\s*(?:\w+\.)?ADAPTERS\[['"]([\w-]+)['"]\]""", t):
                var, win = m.group(1) or m.group(2), t[m.end():m.end() + 15 * 120]
                for c in re.finditer(r"""(?<![\w.])\(?%s(?:\s+or\s+\{\}\))?(?:\[['"]([\w-]+)['"]\]|\.get\(['"]([\w-]+)['"]\))""" % re.escape(var), win):
                    add(m.group(3), c.group(1) or c.group(2), f, t, m.end() + c.start())
    return out

def _str_end(t, x, py):
    """Index of the closing quote of the string opening at t[x]: py / js backslash escapes; ps1 '..' literal, "..." with ` and ""
    escapes and $( ) code inside (nested strings), @' / @" here-strings to their '@ / "@ line."""
    q = t[x]
    if not py and t[x - 1:x] == '@' and t[x + 1:x + 2] in '\r\n':
        e = t.find('\n' + q + '@', x)
        return e + 1 if e >= 0 else len(t)
    x += 1
    while x < len(t):
        c = t[x]
        if (py and c == '\\') or (not py and q == '"' and c == '`'):
            x += 1
        elif c == q and not py and t[x + 1:x + 2] == q:
            x += 1
        elif c == q:
            return x
        elif not py and q == '"' and t[x:x + 2] == '$(':
            x, d = x + 2, 1
            while x < len(t) and d:
                d += {'(': 1, ')': -1}.get(t[x], 0)
                x = (_str_end(t, x, py) if t[x] in '\'"' else x) + 1
            x -= 1
        x += 1
    return x

def _braced(t, i, py=False):
    """t from its first { at or after i to the matching }; braces in strings and trailing comments skipped (a regex '@\\{' in a
    string broke the match, retro tidy-6)."""
    j, d, x = t.find('{', i), 0, t.find('{', i)
    while 0 <= x < len(t):
        c = t[x]
        if c in '\'"':
            x = _str_end(t, x, py)
        elif not py and t[x:x + 2] == '<#':   # a ps1 block comment
            e = t.find('#>', x + 2)
            x = e + 1 if e >= 0 else len(t)
        elif (c == '#' or (py and t[x:x + 2] == '//')) and t[x - 1:x] in ' \t\n':
            x = (t.find('\n', x) + 1 or len(t)) - 1
        else:
            d += {'{': 1, '}': -1}.get(c, 0)
            if not d:
                return t[j:x + 1]
        x += 1
    return t[j:] if j >= 0 else ''

PY_VAR = r'(?:dict\(\s*)?([A-Za-z_]\w*)\b(?!\s*\()'   # register(kind, name, VERBS) / dict(VERBS, caps=...): a named dict


def _py_var_code(t, name, before, depth=0):
    """The dict `name` holds before offset `before` (NAME = {...}; NAME = dict(OTHER, ...) follows OTHER), plus later NAME['key'] = sets."""
    defs = list(re.finditer(r'(?m)^[ \t]*' + name + r'\s*=\s*', t[:before]))
    if not defs or depth > 3:
        return ''
    d = defs[-1]
    c = None if t[d.end():d.end() + 1] == '{' else re.match(PY_VAR, t[d.end():])
    base = _py_var_code(t, c.group(1), d.start(), depth + 1) if c else _braced(t, d.end(), True)
    sets = re.findall(r"""\b%s\[['"]([\w.-]+)['"]\]""" % re.escape(name), t[d.end():before])
    return base[:-1] + ''.join(f", '{x}': None" for x in sets) + '}' if sets and base.endswith('}') else base

def _top_keys(b, py=False):
    """{key: its value is code} at brace depth 1 of an adapter's hashtable / dict (scriptblock bodies, nested tables, strings and
    comments skipped); `$var.<key> = ...` lines after it count too."""
    out, d, i, last = {}, 0, 0, ''
    while i < len(b):
        c = b[i]
        if d == 1 and last in ('{', ';', ',', '\n') and (m := AD_KEY.match(b, i)) and (not py or (m.group(1) and m.group(3) == ':')):   # py: 'key': only (lambda a, v: is no key)
            nx = b[m.end():m.end() + 40].lstrip()
            out[m.group(2)] = nx[:1] == '{' if m.group(3) == '=' else bool(re.match(r'lambda|[A-Za-z_]', nx))
            i, last = m.end(), '='
            continue
        if not py and b[i:i + 2] == '<#':   # a ps1 block comment
            e = b.find('#>', i + 2)
            i = e + 2 if e >= 0 else len(b)
            continue
        if c == '#' and (d == 1 or b[i - 1:i] in ' \t\n'):   # a trailing comment (an apostrophe in it is no string)
            i = b.find('\n', i) if '\n' in b[i:] else len(b)
            continue
        if c in '\'"':   # a string at any depth: a brace in it is no code (retro tidy-6: '@\{')
            i, last = _str_end(b, i, py) + 1, c
            continue
        d += (c == '{') - (c == '}')
        if c not in ' \t\r':
            last = c
        i += 1
    out.update({x: False for x in re.findall(r'\$\w+\.(\w+)\s*=', b)})
    return out

def _ad_regs(k):
    """[(file, text without comment lines, [registration match])] of the tracked kitlib code that registers an adapter."""
    rows = [(f, re.sub(AD_COMMENT, '', t)) for f, t in k.texts.items() if f.startswith('kitlib/') and not f.startswith('kitlib/tests/') and f.endswith(AD_EXT) and '.local.' not in f]
    return [(f, t, regs) for f, t in rows if (regs := list(AD_REG.finditer(t)))]

def adapter_code(k, kind):
    """{name: (code, file)} of every registration of `kind` in the kit's tracked kitlib/**/*.py (local overlays and
    comment lines excluded)."""
    out = {}
    for f, t, regs in jsonio.once(('ad_regs', id(k)), lambda: _ad_regs(k)):
        for m in regs:
            kn, n = (m.group(1), m.group(2)) if m.group(1) else (m.group(3) or m.group(4), m.group(5))
            if kn != kind:
                continue
            v = re.match(PY_VAR, t[m.end():])
            b = _py_var_code(t, v.group(1), m.start()) if v else _braced(t, m.end(), True)
            dc = re.match(r"""\{\s*\w+\s*:\s*(\w+)\s+for\s+\w+\s+in\s+(\w+)(?:\s+if\s+\w+\s+not\s+in\s+\(([^)]*)\))?\s*\}$""", b)
            if dc:   # {v: FN for v in NAMES [if v not in (...)]}: the keys of the NAMES literal
                lst = re.search(r'(?m)^%s\s*=\s*[(\[]([^)\]]*)' % dc.group(2), t)
                skip = set(re.findall(r"""['"]([\w.-]+)['"]""", dc.group(3) or ''))
                b = '{' + ', '.join(f"'{x}': {dc.group(1)}" for x in re.findall(r"""['"]([\w.-]+)['"]""", lst.group(1) if lst else '') if x not in skip) + '}'
            out[n] = (out.get(n, ('', f))[0] + b, f)
    return out

def adapter_kinds(k):
    """Every adapter kind the kit's code registers."""
    return {kn for f, t in k.texts.items() if f.startswith('kitlib/') and not f.startswith('kitlib/tests/') and f.endswith(AD_EXT) and '.local.' not in f
            for m in AD_REG.finditer(re.sub(AD_COMMENT, '', t)) for kn in [m.group(1) or m.group(3) or m.group(4)]}

def _gap_keys(gaps):
    """'a,b/v1,v2' keys -> {(name, verb): (key, why)}."""
    out = {}
    for key, why in (gaps or {}).items():
        ns, _, vs = key.partition('/')
        out.update({(n.strip(), v.strip()): (key, why) for n in ns.split(',') for v in vs.split(',')})
    return out

def adapter_matrix(k, fam, a, bad=None):
    """{name: {verb: native | config | fallback | gap | MISSING}} of one family ({} when its `parity` says why it is not walked);
    bad() gets each PARITY problem. Each verb, cap and fallback key of every adapter: native, else the family's fallback (same
    outcome), else a declared gap; capKeys: a cap read from its own keys (supportsMarks = $true, a sizes block)."""
    bad = bad or (lambda *x: None)
    if a.get('parity'):
        return {}
    verbs, caps, fb, ck = a.get('verbs', '').split(), a.get('caps', '').split(), a.get('fallback') or {}, a.get('capKeys') or {}
    gaps, used, code, out, delegates = _gap_keys(a.get('gaps')), set(), adapter_code(k, fam), {}, {}
    allv = list(dict.fromkeys(verbs + caps + [x for x in fb if not x.startswith('_')] + [v for _, v in gaps]))
    if not hasattr(k, 'ad_calls'):
        k.ad_calls = adapter_calls(k)
    known = set(allv) | {kebab(x) for x in allv}
    for v, at in (k.ad_calls.get(fam) or {}).items():   # a verb code calls that no list names: a cell on every adapter
        if v not in known:
            bad('PARITY', at.rsplit(':', 1)[0], f'{fam}: verb {v} is called ({at}) but in no family list: add it to adapters.{fam} verbs (required) or caps (optional) in {PARITY_JSON}')
            allv.append(v)
    names = a.get('names', '').split() + a.get('vendors', '').split()
    for n in sorted(set(code) - set(names)):   # registered in code, not declared: walked too, so its missing cells show
        bad('PARITY', code[n][1], f'{fam}/{n}: registered in code, but {PARITY_JSON} adapters.{fam} names / vendors do not list it: add it')
        names.append(n)
    for n in names:
        if n not in code:
            bad('PARITY', PARITY_JSON, f'{fam}/{n}: registered, but no Register-KitAdapter / ADAPTERS entry registers it')
            continue
        b, f = code[n]
        cm = re.search(r"""['"]caps['"]\s*:\s*""", b)
        lit = bool(cm) and b[cm.end():cm.end() + 1] == '{'   # 'caps': {...} literal; else a function (what the org's commands configure)
        ct = _braced(b, cm.end(), True) if lit else (re.match(r'[\w.]*', b[cm.end():]).group(0) or 'fn' if cm else '')
        cs = dict((x, y == 'True') for x, y in re.findall(r"""['"](\w+)['"]\s*:\s*(True|False)""", ct)) if lit else None
        body = b.replace(ct, '') if lit else b
        tops = _top_keys(body, True)
        star = '*' in tops
        dl = AD_DELEGATE.search(body) if star else None
        if dl and (dl.group(1) or dl.group(2)) == fam:
            delegates[n] = dl.group(3) or dl.group(4)
        has = lambda v: v in tops
        def state(v):
            if v in ck:   # bool keys: the last assignment wins (a Clone's override); others: present
                vals = [re.findall(rf"""['"]{re.escape(x)}['"]\s*:\s*(True|False)\b""", b) or ([None] if has(x) else []) for x in ck[v].split()]
                return 'native' if any(x and (x[-1] in (None, 'True')) for x in vals) else None
            if cs is not None and v in cs:
                return 'native' if cs[v] else None
            if ct and cs is None and v in caps:
                return 'config'   # a caps scriptblock: what the org's commands configure
            if has(v) or has(kebab(v)):
                return None if any(AD_STUB.match(body, m.end()) for x in (v, kebab(v))
                                   for m in re.finditer(r"""(['"]?)%s\1\s*[=:]\s*""" % re.escape(x), body)) else 'native'   # throws UNSUPPORTED only: no verb
            return ('config' if re.search(r'\brun_command\b|\b_cmd\b', body) else 'native') if star else None
        row = {}
        for v in allv:
            s = state(v)
            if s and (n, v) in gaps and n in delegates:   # a delegate's row is its target's: its own gap entry says why for it
                used.add(gaps[(n, v)][0])
            elif s and (n, v) in gaps:
                bad('PARITY', PARITY_JSON, f'{fam}/{n}/{v}: declared gap "{gaps[(n, v)][0]}", but the adapter has it now: drop it')
            if not s and (n, v) in gaps:
                s = 'gap'; used.add(gaps[(n, v)][0])
            elif not s:
                s = 'fallback' if v in fb else 'MISSING'
            if s == 'MISSING':
                bad('PARITY', f, f'{fam}/{n}/{v}: {"a required verb" if v in verbs else "an optional verb"} with no native code, '
                    f'fallback or declared gap: add the verb, or a fallback / gaps entry in {PARITY_JSON} adapters.{fam} (kit-admin.md "Parity")')
            row[v] = s
        known = set(allv) | {kebab(x) for x in allv} | {x for v in ck.values() for x in v.split()} | {'*', 'caps'}
        for x in sorted({x for x, code in tops.items() if code} - known):
            bad('PARITY', f, f'{fam}/{n}: verb {x} is in no family list: add it to adapters.{fam} verbs (every adapter) or fallback (optional) in {PARITY_JSON}, then check every sibling')
        out[n] = row
    for n, to in delegates.items():   # '*' -> another adapter: its row (jira-server = jira)
        if to in out:
            out[n] = dict(out[to])
    for v in [x for x in fb if not x.startswith('_')]:   # a declaration the code no longer needs is stale
        if out and not any(r.get(v) in ('fallback', 'gap') for r in out.values()):   # a gap's adapter runs the fallback too
            bad('PARITY', PARITY_JSON, f'{fam}: fallback "{v}" is used by no adapter (each is native or config now): drop it')
    for key in sorted({x[0] for x in gaps.values()} - used):
        if not any(gaps[g][0] == key and g[0] in out and out[g[0]].get(g[1]) != 'gap' for g in gaps):
            bad('PARITY', PARITY_JSON, f'{fam}: gaps "{key}" names no adapter or verb of the family: fix or drop it')
    for (n, v), (key, why) in _gap_keys(a.get('accepted')).items():   # a by-design fallback: its reason, and a cell still open
        if out.get(n, {}).get(v) not in ('fallback', 'gap'):
            bad('PARITY', PARITY_JSON, f'{fam}: accepted "{key}": {n}/{v} is {out.get(n, {}).get(v) or "no cell"}, no fallback: drop it')
        elif not why.strip():
            bad('PARITY', PARITY_JSON, f'{fam}: accepted "{key}" has no reason: say why the fallback is the design')
    return out

def adapter_lint(k, man, bad):
    """PARITY: every adapter family (kit-admin.md "Parity")."""
    fams = man.get('adapters') or {}
    for fam, a in fams.items():
        if isinstance(a, dict):
            adapter_matrix(k, fam, a, bad)
            for key, why in (a.get('gaps') or {}).items():   # a gap is open work unless the tool cannot have it (owner 2026-12-05)
                if not why.startswith('n/a: '):
                    bad('PARITY', PARITY_JSON, f'{fam}: gaps "{key}" is open: close it natively or with a fallback, else "n/a: <why>" where the tool cannot have it')
                elif not NA_GAP.match(why) and any(n.strip() != 'none' for n in key.partition('/')[0].split(',')):
                    bad('PARITY', PARITY_JSON, f'{fam}: gaps "{key}" is n/a without the tool\'s doc link: "n/a: https://<the tool\'s doc> <why>"')
    for kind in sorted(adapter_kinds(k) - set(fams)):
        bad('PARITY', PARITY_JSON, f'family {kind}: the code registers it, {PARITY_JSON} adapters has no entry: add it (or "parity": why it is not walked)')

NA_GAP = re.compile(r'^n/a: https?://\S+')   # a gap the tool itself cannot close (its doc says so): kept, never in parity next

def _org_adapters(cfg, spec):
    """Adapter names kit.local.json picks for a family's config spec ('tracker.type', 'localEnv db.engine', 'repos[].deploys[] (kind)'):
    every string under the spec's last word whose path holds its other words."""
    words, out = re.findall(r'\w+', spec), set()
    def walk(o, path):
        for key, v in (o.items() if isinstance(o, dict) else enumerate(o) if isinstance(o, list) else ()):
            if key == words[-1] and isinstance(v, str) and all(w in path for w in words[:-1]):
                out.add(v.lower())
            walk(v, path + [key])
    walk(cfg, [])
    return out

def parity_next(k, man, cfg):
    """[(rank key, fam, name, verb, state, line)] of the cells to close next (owner 2026-11-24): adapters the org's config picks first,
    then the verbs kit code uses most (no use: last), then the cheapest (most sibling adapters native: a pattern to copy). Skipped: native / config
    cells, `none` adapters (no tool to call), `n/a: <why>` gaps and `accepted` (by-design) fallbacks."""
    fams = {f: a for f, a in (man.get('adapters') or {}).items() if isinstance(a, dict)}
    org = {f: _org_adapters(cfg, a.get('config', '')) for f, a in fams.items()}
    if 'host' in org.get('ci', set()) or not org.get('ci'):   # ci.type host (the default) = the git host's vendor
        org['ci'] = (org.get('ci', set()) - {'host'}) | org.get('git-host', set())
    code = {f: re.sub(AD_COMMENT, '', t) for f, t in k.texts.items() if re.match(r'(skills|kitlib(?!/tests/)|workflows)/', f) and f.endswith(AD_EXT + ('.js',)) and '.local.' not in f and '/kitbag' not in f}
    out = []
    for fam, a in fams.items():
        rows, gaps, ok = adapter_matrix(k, fam, a), _gap_keys(a.get('gaps')), _gap_keys(a.get('accepted'))
        near = [t for t in code.values() if re.search(r"""['"]%s['"]""" % re.escape(fam), t)]
        for n, row in rows.items():
            for v, s in row.items():
                why = gaps.get((n, v), ('', a.get('fallback', {}).get(v, '')))[1]
                if s not in ('fallback', 'gap') or n == 'none' or (s == 'gap' and why.startswith('n/a: ')) or (n, v) in ok:
                    continue
                if '.' in v:   # a dotted git-host verb is its own name: 'mr.parseRef'
                    uses = sum(len(re.findall(r"""['"]%s['"]""" % re.escape(v), t)) for t in code.values())
                else:   # a quoted verb or -Cap / -Verb argument in code that names the family; a compared value ($d.kind -eq 'create') is no call
                    forms = '|'.join(map(re.escape, {v, kebab(v)}))
                    uses = sum(len(re.findall(r"""['"](?:%s)['"]|-(?:Cap|Verb)\s+(?:%s)\b""" % (forms, forms), t))
                               - len(re.findall(r"""(?:-c?(?:eq|ne|in|notin)|[=!]=)\s*['"](?:%s)['"]""" % forms, t)) for t in near)
                sib = sorted(x for x, r in rows.items() if r.get(v) == 'native' and x != 'none')
                mine = n in org.get(fam, ())
                out.append(((not uses, not mine, -uses, -len(sib), fam, n, v), fam, n, v, s,   # a verb no code calls: last
                            f'{fam}/{n}/{v}: {s} -> native{" · org uses it" if mine else ""} · {uses} code use(s) · native in '
                            f'{len(sib)}/{len(rows)}{" (" + " ".join(sib[:4]) + ")" if sib else ""} · now: {why or "-"}'))
    return sorted(out)

def cmd_parity(a):
    """parity [--all] [--json] | parity next [--n 3]: the problems and gaps; --all: the family x adapter x verb matrix (kitlib/crafty/parity.json);
    next: the cells to close first (kit-admin.md "Parity")."""
    k = load(KIT_DIR)
    probs, man = [], manifest(KIT_DIR)
    if 'next' in a:
        flags, _ = parse_opts(a, ('--n',))
        cells = parity_next(k, man, local_config(KIT_DIR, 'kit.local.json'))
        for c in cells[:int(flags.get('--n') or 3) or None]:   # --n 0: every open cell (learny prep)
            print(c[5])
        print(f'parity next: {len(cells)} open cell(s) (fallback or gap; n/a gaps, accepted fallbacks and none adapters excluded)')
        return 0
    fams = {f: adapter_matrix(k, f, a) for f, a in (man.get('adapters') or {}).items() if isinstance(a, dict)}
    adapter_lint(k, man, lambda *x: probs.append(x))
    if '--json' in a:
        print(json.dumps({'adapters': fams,
                          'problems': [f'{c} {w}: {m}' for c, w, m in probs]}, indent=1))
        return 1 if probs else 0
    rep = Report('parity', every='--all' in a)
    for fam, rows in fams.items():
        rep.keep(f'{fam}: {len(rows)} adapter(s)')
        for n, row in rows.items():
            odd = [f'{v}={s}' for v, s in row.items() if s != 'native']
            rep.keep(f'  {n:<14} {"all native" if not odd else " ".join(odd)}')
    cells = [s for rows in fams.values() for row in rows.values() for s in row.values()]
    rep.say(f'parity: {len(probs)} problem(s) in {len(fams)} families, {cells.count("fallback")} fallback and {cells.count("gap")} gap cell(s) (parity next: the open ones)'
            + ''.join(f'\n  {c} {w}: {m}' for c, w, m in probs))
    rep.end()
    return 1 if probs else 0

COMMANDS = {'parity': cmd_parity}
