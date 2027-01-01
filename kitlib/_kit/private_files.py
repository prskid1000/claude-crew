"""private_files.py: which files hold secrets, their masked view, and one key set without showing the others (owner 2026-12-23).
Tiers (tier()): 'store' the login store (names only: pokey.py user list) · 'values' a file with secrets: .env, keys, credentials, and any
*.local.* / secret-named file whose text holds a secret (unsure counts as one) · '' open to every agent.
CLI: crafty.py env show -File <f | -> [-Key <k>]: every key, plain values, <masked> for the rest (-: stdin, a CLI's JSON or KEY=value)
     crafty.py env set -File <f> -Key <k> -Value <v> | -FromStore <secret name> | -FromFile <f2>: sets or adds one key, prints no value
     crafty.py env drop -File <f> -Lines <a-b> -Agent <id> [-Seen <stamp>]: comment lines of an env file in your own worktree: shown masked, then deleted
Who may read a file whole: guard_context.private_reader. Stdlib only at the top: the guard loads this on a private-named file.
Exit codes: 0 ok · 1 REFUSED · 2 usage.
Sections: L16-79 names · L82-180 values · L183-388 view · L391-685 verbs"""
import json
import os
import re

from .fmt import KEY as KEY_FORM, KEY_BLOCK

# ---- names: the holders by name, the names whose text decides, the forms anyone reads
MASK = '<masked>'
CODE = r'java|kts?|scala|[mc]?[tj]sx?|pyc?|cs|go|rs|php|rb|swift|dart|vue|sh|ps1|html|s?css|sql|log|class|xml|png|jpe?g|webp|gif|svg|ico|pdf'
PUBLIC = re.compile(rf'(?i)^(?!\.env|(?:client[-_.]?)?(?:secrets?|credentials?)\.xml$)(?!.*\.local\.).+\.(?:{CODE}|md)$|\.(?:example|sample|template|dist)$')   # secret_store.py is code, .env.example a form
HOLDER = re.compile(r'(?i)^\.env|\.env$|\.env\.|^\.(netrc|npmrc|pypirc|pgpass|my\.cnf|git-credentials|htpasswd|dockercfg|claude\.json)$|^environ$|'
                    r'\.(pem|key|pfx|p12|p8|ppk|jks|keystore)$|\.key\.\d+\.tmp$|^id_(rsa|dsa|ecdsa|ed25519)[a-z0-9_]*$|'
                    r'^(?:client[-_.]?)?(?:secrets?|credentials?)(?:\.(?:json|ya?ml|toml|ini|txt|properties|conf|cfg|csv|xml))?$')
BY_TEXT = re.compile(r'(?i)(^|[._-])local\.\w+$|\.local\.|credential|secret|(?<!design)(?:^|[._-])tokens?\.json$|mcp[\w.-]*\.json$|^id_[a-z0-9]+$')
FOLDER = re.compile(r'(?i)/\.(aws|kube|docker|ssh|gnupg)/.+$|/(?:glab-cli|GitHub CLI|\.config/gh)/[^/]*\.ya?ml$|/\.m2/settings(?:-security)?\.xml$')   # the last two: CLI login files
MAX_BYTES = 2_000_000
# HOLDER, BY_TEXT and FOLDER again as the globs a search leaves out (never narrower than by_name; a case in the guard's test keeps them so)
SKIP_NAMES = ('.env*', '*.env', '*.env.*', '.netrc', '.npmrc', '.pypirc', '.pgpass', '.my.cnf', '.git-credentials', '.htpasswd', '.dockercfg', '.claude.json', 'environ',
              '*.pem', '*.key', '*.key.*.tmp', '*.pfx', '*.p12', '*.p8', '*.ppk', '*.jks', '*.keystore', 'id_*', '*secret*', '*credential*', '*.local.*', 'local.*', '*_local.*',
              '*-local.*', 'token.json', 'tokens.json', '*.token.json', '*.tokens.json', '*_token.json', '*_tokens.json', '*-token.json', '*-tokens.json', '*mcp*.json', '*.*.tmp')
SKIP_FOLDERS = ('.aws', '.kube', '.docker', '.ssh', '.gnupg', '.m2', 'gh', 'glab-cli', 'GitHub CLI')


def leaf_of(f):
    """The last name of a path; Windows: a stream or a trailing dot opens the same file; jsonio.write_atomic's temp file: the file it is for."""
    return re.sub(r'(?i)\.\d+\.tmp$', '', re.sub(r'(::?\$\w+|[. ]+)$', '', str(f).replace('\\', '/').rsplit('/', 1)[-1]))


def by_name(f):
    """'holder' (secrets by its name) | 'text' (its text decides) | ''."""
    p, leaf = str(f).replace('\\', '/'), leaf_of(f)
    if FOLDER.search(p) and not re.search(r'(?i)^known_hosts|\.pub$', leaf):
        return 'holder'
    if PUBLIC.search(leaf):
        return ''
    return 'holder' if HOLDER.search(leaf) else 'text' if BY_TEXT.search(leaf) else ''


def tier(f, stores=()):
    """'store' | 'values' | '' (open) of a file; stores: guard_context.secret_paths() (lowercase '/' paths or tails)."""
    for p in dict.fromkeys((str(f), os.path.realpath(f))):
        low = os.path.normpath(p).replace('\\', '/').lower()
        low = low[:len(low) - len(low.rsplit('/', 1)[-1])] + leaf_of(low)
        if any(low == s or low.endswith('/' + s) for s in stores):
            return 'store'
        kind = by_name(p)
        if kind == 'holder' and not _public_certs(p) or kind == 'text' and holds_secret(p):
            return 'values'
    return ''


def _public_certs(f):
    """True for a .pem of certificates and # lines only (certifi's cacert.pem): no key, open to every agent."""
    try:
        t = _text(f) if str(f).lower().endswith('.pem') else ''
    except (OSError, ValueError):
        return False
    rest, n = re.subn(r'-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----', '', t)
    return n > 0 and all(x[:1] in ('', '#') for x in rest.splitlines()) and not SHAPES.search(rest) and not INLINE.search(rest)


def _text(f):
    """A file's text; ValueError when it is too large or no UTF-8 text."""
    if os.path.getsize(f) > MAX_BYTES:
        raise ValueError('too large')
    with open(f, encoding='utf-8-sig', newline='') as h:
        t = h.read()
    if '\0' in t:
        raise ValueError('binary')
    return t


# ---- values: what looks like a secret; what is plain enough to show
KEY = re.compile(r'(?i)(?<!by)pass(?!ed|es\b|ing|age|ive|through|port|criteria)|pwd|secret|token|credential|bearer|cookie|webhook|(?:api|private|access|signing|encrypt\w*|licen[cs]e|master|client|shared|auth|account)[-_. ]?key|'
                 r'(?:^|[-_.])(?:key|dsn|salt|otp|pin|auth|authorization)$|conn(?:ection)?[-_.]?str|stringdata|pswd|passes$|(?:^|[-_.])(?:hmac|creds?)$|pw(?![a-z])|(?<![a-z])psk(?![a-z])|mnemonic|seed[-_. ]?(?:phrase|words)|(?:access|auth|recovery|backup)[-_]?codes?$|jwt[-_]?key')
STRONG = re.compile(r'(?i)pass|pwd|token|api[-_. ]?key|stringdata|(?:^|[-_.])(?:otp|pin)$')   # everything under such a key is one
WEAK = re.compile(r'(?i)(?<!api)(?<!secret)(?<!private)(?<!access)(?<!encryption)(?<!signing)(?<!master)(?<!client)(?<!shared)(?<!auth)[-_.]key$|^key$|(?:dir|path|file|field|name|env|url|header)$')   # an id or a pointer more often than a secret: its value decides
COUNT = re.compile(r'(?i)(?:tokens|max|limit|min|ttl|sec|days|size|count|length)$')
PLACEHOLDER = re.compile(r'(?i)^(?:(?:secret|env):[\w./-]+|\$\{[\w.]+:?\}|\$(?:env:)?[a-z_]\w*|%\w+%|<[^>]*>|\{\{[^}]*\}\}|[x*.]{3,}|your[-_ ][a-z _-]*|change[-_ ]?me|todo|none|null|true|false)$')
REFERENCE = re.compile(r'^[$%<{(\[]|^(?:secret|env):')   # what follows an inline pass=: a variable, a form
NAMES = re.compile(r'^(?=[A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASS|PWD))[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+$')   # the name of a variable, not its value
INLINE = re.compile(r'''(?i)(?:pass(?:word|wd)?|pwd|token|secret|api[-_]?key)["']?\s*[=:]\s*["']?([^\s"',;&)]{4,})|authorization["']?\s*[:=]\s*["']?(?:basic|bearer)\s+([^\s"']{6,})|\s-p(?=\S*\d)(?=\S*[A-Za-z])([^\s"'-]\S{5,})|<(?:\w*(?:password|secret|token|apikey))>([^<\s]{3,})</''')
USERINFO = re.compile(r'://[^/\s:@"\']*:([^@\s/"\']+)@')
SHAPES = re.compile(rf'{KEY_BLOCK}|{KEY_FORM}|\beyJ[\w-]{{8}}[\w.-]{{8,}}')
_WORDY = re.compile(r'[a-z]{0,20}|[A-Z]{0,20}|[A-Z]?[a-z]{2,20}(?:[A-Z][a-z]{2,20}){0,5}|\d{1,5}|v\d{1,3}')
_PIECE = re.compile(rf'{_WORDY.pattern}|[A-Za-z][a-z]{{0,12}}\d{{1,2}}')


def _random(s):
    """A long mixed run that reads as a generated value."""
    return any(len(x) >= 32 and re.fullmatch(r'[0-9a-fA-F]+', x) or len(x) >= 20 and re.search('[a-z]', x) and re.search('[A-Z]', x) and len(re.findall(r'\d', x)) > 2
               for x in re.findall(r'[A-Za-z0-9+=]{20,}|[A-Za-z0-9+/]{40,}', s))


def _name(s):
    """One host, path or version part made of words and short numbers."""
    parts = re.split(r'[-._]+', s)
    return all(re.fullmatch(_PIECE if len(parts) > 1 else _WORDY, x) for x in parts)


def plain(v):
    """True when a value under a harmless key can be shown: a flag, number, word, host, path, URL without user info. Unsure: False."""
    v = str(v).strip()
    words = re.split(r'[\s,;]+', v)
    if len(v) > 300 or SHAPES.search(v) or _random(v) or re.search(r'(?:^|[\s,;])-p[A-Za-z]\S{3,}', v) or any(map(_flagged, words, words[1:])):
        return False
    if re.fullmatch(r'-?\d{1,5}(\.\d{1,3})?\s?(ms|s|m|h|d|kb|mb|gb|%)?', v, re.I):
        return True
    if m := re.fullmatch(r'(?:jdbc:)?[a-z][a-z0-9+.-]*://([^/?#\s]*)([^?#\s]*)', v, re.I):
        return '@' not in m.group(1) and all(_name(x) for x in re.split(r'[:,]', m.group(1))) and all(_name(x) for x in m.group(2).split('/'))
    return all(_name(x) for w in re.split(r'[\s,;]+', v) for x in re.split(r'[\\/]|:(?=[\\/]|\d+$)', re.sub(r'^[~*.]+(?=[\\/])', '', w)))


def is_secret(key, v, under=''):
    """True when a literal value under this key (and its parents) is a secret: the tier test (a reference, flag or count is none)."""
    v = '' if v is None or isinstance(v, bool) else str(v).strip()
    if not v or PLACEHOLDER.search(v) or NAMES.fullmatch(v):
        return False
    if WEAK.search(str(key)) and plain(v) and not under:
        return False
    if KEY.search(str(key)):
        return not (re.fullmatch(r'\d+', v) and COUNT.search(str(key)))
    if under and (STRONG.search(under) or not plain(v)):
        return True
    return leaks(v)


def leaks(v):
    """True when a text holds a secret whatever its key: a key block, a known token form, a URL's password, pass=..., a generated run."""
    found = [next(g for g in m.groups() if g) for m in INLINE.finditer(v)] + USERINFO.findall(v)
    return bool(SHAPES.search(v)) or _random(v) or any(not REFERENCE.search(x) and not PLACEHOLDER.search(x) and not NAMES.fullmatch(x) for x in found)


def _walk(o, key='', under=''):
    """(key, value, the secret-named parent) of every leaf; {name: X, value: Y} rows count as X = Y."""
    if isinstance(o, dict):
        named = _row_name(o)
        for k, v in o.items():
            yield from _walk(v, named if named and k.lower() in ('value', 'val') else str(k), key if KEY.search(key) else under)
    elif isinstance(o, list):
        for k, v in _items(o, key):
            yield from _walk(v, k, under)
    else:
        yield key, o, under


def _items(o, key):
    """(key, item) of a list; the word after a '--password' is its value."""
    last = ''
    for v in o:
        yield (isinstance(v, str) and _flagged(last, v) or key), v
        last = v if isinstance(v, str) else ''


def _flagged(last, v):
    """The key of the word after a flag: the flag when it names a secret, 'password' after a bare -p (a port, path or package is none), else ''."""
    if re.fullmatch(r'(?:--?|/)[\w.-]+:?', last) and KEY.search(last):
        return last
    return 'password' if last == '-p' and not re.fullmatch(r'[\d.:]+|(?:@[\w.-]+|[\w.:-]*)[/\\].*|-.*', v) else ''


def _parent(key, val, yaml=True):
    """The key whose children the next lines hold ('' none): no value, an anchor or tag alone, a { or [ left open."""
    if not val or yaml and re.fullmatch(r'[&!]\S*(?:\s+[&!]\S*)*\s*', val):
        return key
    is_open = yaml and sum(map(val.count, '{[')) > sum(map(val.count, '}]'))
    return ('secret' if KEY.search(val) else key) if is_open else ''


def _row_name(o):
    return next((str(v) for k, v in o.items() if k.lower() in ('name', 'key', 'optionname', 'parametername') and isinstance(v, str)), '')


# ---- view: every key, plain values, the rest masked
def holds_secret(f):
    """True when a file's text holds a secret; a file that is not there holds none, one that cannot be read counts as one."""
    try:
        text = _text(f)
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    return text_secret(text, leaf_of(f))


def _format(leaf):
    """'json' | 'yaml' | 'env' (KEY=value, ini, toml, properties) | 'md' | '' of a file's name."""
    low = leaf.lower()
    return 'json' if low.endswith('.json') else 'yaml' if low.endswith(('.yml', '.yaml')) else 'md' if low.endswith('.md') else 'env' if re.search(
        r'^\.env|\.env$|\.env\.|\.(properties|ini|conf|cfg|toml)$|^\.?(npmrc|pypirc|my\.cnf|credentials)$', low) else ''


SECTION = re.compile(r'\s*\[+([^\[\]]+)\]+\s*(?:[#;].*)?')
KIND_SECRET = re.compile(r'(?m)^\s*(?:-\s+)?kind:\s*Secret\b')
SAYS = re.compile(r"""(?i)(?:pass(?:word|wd|phrase)?|pwd|pw|token|secret|api[-_ ]?key|credentials?)\w*["']?\s*(?:\b(?:is|are)\b|[:=])\s*["']?([^\s"']{3,})|(?:password|passwd|secret|token)\s+["'`]([^\s"'`]{3,})""")


def text_secret(text, leaf):
    """holds_secret of a text: unsure counts as one."""
    kind = _format(leaf)
    if kind == 'json':
        try:
            return any(is_secret(k, v, u) for k, v, u in _walk(json.loads(text or '{}')))
        except ValueError:
            return True
    if leaks(text) or KIND_SECRET.search(text) or not kind and KEY.search(text):   # a form no reader here knows: the word is enough
        return True
    if kind == 'md':
        said = [next(g for g in m.groups() if g) for m in SAYS.finditer(re.sub(r'\*+', '', text))]
        return any(not REFERENCE.search(x) for x in said) or any(KEY.search(a) and '|' in a and re.fullmatch(r'[\s|:-]*-[\s|:-]*', b) for a, b in zip(text.splitlines(), text.splitlines()[1:]))
    under, name, flag = [], '', ''   # (indent, key) of the open secret-named parents; the last name: of a name / value row
    for ln in text.splitlines():
        if s := SECTION.fullmatch(ln):
            under = [(-1, s.group(1))] if KEY.search(s.group(1)) else []
            continue
        m = re.match(r"""^([\s#;*>-]*)(?:export\s+)?["'`]?([A-Za-z_][\w.$ -]{0,60}?)["'`]?\s*[:=]\s*(.*)$""", ln) or leaf.lower().endswith('.properties') and re.match(r'^(\s*)([\w.-]+)\s+(\S.*)$', ln)
        if not m:
            li = re.match(r'^\s*-\s+(.*)$', ln)
            last, flag = flag, li.group(1).strip('"\'') if li else ''
            if (last := _flagged(last, flag)) and is_secret(last, flag):
                return True
            if li and under and is_secret(under[-1][1], li.group(1).strip('"\''), under[-1][1]):
                return True
            continue
        at = len(m.group(1))
        under = [(i, k) for i, k in under if i < at]
        val = re.sub(r'\s+#.*$', '', m.group(3)).strip().strip('"\'`,')
        name = val if m.group(2).lower() in ('name', 'key') else name
        if val and is_secret(name if m.group(2).lower() == 'value' else m.group(2), val, under[-1][1] if under else ''):
            return True
        if KEY.search(up := _parent(m.group(2), val, kind == 'yaml')):
            under.append((at, up))
    return False


def show_value(key, v, under='', strict=True):
    """A value as the view prints it; strict False (a *.local.* JSON): only what makes the file private is masked."""
    if v is None or isinstance(v, bool) or str(v).strip() == '' or str(v).strip().lower() in ('true', 'false', 'null'):
        return v
    return v if (not under and not KEY.search(str(key)) and not re.search(r'(?i)(?:^|[-_.])seed$', str(key)) and plain(v) if strict else not is_secret(key, v, under)) else MASK


def _show_json(o, strict, key='', under=''):
    if isinstance(o, dict):
        named, up = _row_name(o), key if KEY.search(key) else under
        return {_key(k): _show_json(v, strict, named if named and k.lower() in ('value', 'val') else str(k), up) for k, v in o.items()}
    if isinstance(o, list):
        return [_show_json(v, strict, k, under) for k, v in _items(o, key)]
    return show_value(key, o, under, strict)


def _key(k):
    """A key as shown: a generated-looking or odd one is a value in the wrong place."""
    k = str(k)
    return MASK if len(k) > 160 or _random(k) or SHAPES.search(k) or not re.fullmatch(r'[\w.$/ @:\[\]*()-]+', k) or '@' in k[1:] else k


def _comment(t):
    """A comment's text: a commented-out setting as one, a note's plain words."""
    if m := re.match(r'^([#;\s]*)([A-Za-z_][\w.-]*)\s*([=:])\s*(.*)$', t):
        return f'{m.group(1)}{_key(m.group(2))}{m.group(3)}{show_value(m.group(2), m.group(4))}'
    if KEY.search(t):
        return re.match(r'^[#;\s]*', t).group(0) + MASK
    return ''.join(x if re.fullmatch(r'\s*|[#;=*-]+', x) or plain(x.strip('.,:;()"\'!?')) else MASK for x in re.split(r'(\s+)', t))


def _split_value(rest):
    """(value, its trailing comment, the quote left open)."""
    rest = rest.strip()
    if rest[:1] in ('"', "'"):
        q = rest[0]
        m = re.match(rf'{q}((?:[^{q}\\]|\\.)*){q}\s*(#.*)?$', rest)
        return (m.group(1), m.group(2) or '', '') if m else (rest, '', '' if len(rest) > 1 and rest.count(q) % 2 == 0 else q)
    m = re.match(r'^(.*?)(?:\s+(#.*))?$', rest)
    return m.group(1), m.group(2) or '', ''


def _show_lines(text, yaml, props=False, sure=True):
    """KEY=value, ini, properties (yaml False) or YAML lines; a line no rule knows is masked whole. sure False: an ini kind, which _reading does not know."""
    out, quote, more, block, under, name, flag = [], '', False, None, [], {}, ''
    odd, on = (0, ()) if yaml or not sure else _reading(text, props)[1:]   # from odd on a line may be part of a value
    for no, ln in enumerate(text.splitlines(), 1):
        at = len(ln) - len(ln.lstrip())
        if odd and no >= odd:
            k = re.match(r'^\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=(.*)', ln)
            out.append(f'{k.group(1)}={MASK if k.group(2).strip() else ""}' if k and all(_name(p) for p in k.group(1).split('_')) else MASK if ln.strip() else ln)
            continue
        if no in on:
            continue
        quote, more = (quote, more) if yaml or not sure else ('', False)   # _reading knows which lines go on
        if quote:   # a value that goes on: a key block, a wrapped token
            quote = '' if quote in ln.replace('\\' + quote, '') else quote
            continue
        if more:
            more = ln.rstrip().endswith('\\')
            continue
        if block is not None:
            if not ln.strip() or at > block:
                continue
            block = None
        if (s := SECTION.fullmatch(ln)) or not ln.strip() or ln.strip() in ('---', '...'):
            under = ([(-1, s.group(1))] if KEY.search(s.group(1)) else []) if s and not yaml else under
            out.append((ln[:ln.rindex(']') + 1] if s else ln) if not s or _key(s.group(1)) != MASK and not yaml else MASK)
            continue
        if ln.lstrip()[0] in '#;':
            out.append(_comment(ln))
            continue
        m = re.match(r'''^(\s*(?:-\s+)*)["']?([\w.$/-]+)["']?\s*:(?:\s+(.*))?$''' if yaml else r'^(\s*(?:export\s+)?)([A-Za-z_][\w.-]*)\s*[=:]\s*(.*)$', ln)
        if not m:
            li = re.match(r'^(\s*-\s+)(.*)$', ln) if yaml else None
            val, note, quote = _split_value(li.group(2)) if li else (None, '', '')
            under = [u for u in under if u[0] < at or u[0] == at and li]
            last, flag = _flagged(flag, val or ''), val or ''
            out.append(f"{li.group(1)}{show_value(last or (under[-1][1] if under else ''), val) if not quote else MASK}" if li else f'{" " * at}{MASK} (a line of no known form)')
            continue
        pre, key, (val, note, quote) = m.group(1), m.group(2), _split_value(m.group(3) or '')
        flag = ''
        if yaml and val[:1] == '#':
            val, note = '', val
        at = len(pre)
        under = [u for u in under if u[0] < at]
        name = {i: n for i, n in name.items() if i <= at and not (i == at and '-' in pre)}
        up = next((k for _, k in under if KEY.search(k)), '')
        if yaml and key.lower() in ('name', 'key'):
            name[at] = val
        real = name.get(at, 'secret') if yaml and key.lower() == 'value' else key
        more = not yaml and val.endswith('\\')
        if yaml and re.fullmatch(r'(?:[&!]\S*\s+)*[|>][+-]?\d*[+-]?', val):
            block, val = at, 'secret block'
            real = 'secret'
        elif yaml and (inner := _parent(key, val)):
            under.append((at, 'secret' if key == 'data' and KIND_SECRET.search(text) else inner))
        shown = MASK if quote or more else show_value(real, val, up)
        note = note and ('  # ' + MASK if shown == MASK else '  ' + _comment(note))   # "was <the old one>"
        out.append(f"{pre}{_key(key)}{': ' if yaml else '='}{shown}{note}".rstrip() if _key(key) != MASK else f'{pre}{MASK}')
    return '\n'.join(out)


def view(text, leaf):
    """The masked view of a text by its file's name ('' name: found from the text)."""
    low = leaf.lower()
    if low.endswith('.json') or not low and text.lstrip()[:1] in ('{', '['):
        try:
            return json.dumps(_show_json(json.loads(text), by_name(leaf or 'x') != 'text'), indent=1, ensure_ascii=False)
        except ValueError:
            return f'{MASK}: no valid JSON'
    if _format(low) == 'yaml' or not low and re.search(r'(?m)^\s*(?:-\s+)?[\w.-]+:(?:\s|$)', text) and not re.search(r'(?m)^(?:export\s+)?[A-Za-z_]\w*=', text):
        return _show_lines(text, True)
    if not low or _format(low) == 'env':
        return _show_lines(text, False, low.endswith('.properties'), not re.search(r'(?<!^\.env)\.(ini|conf|cfg|toml)$|^\.?(pypirc|my\.cnf|credentials)$', low))
    heads = [x if plain(x.strip('# ')) else '#' + MASK for x in text.splitlines() if low.endswith('.md') and re.match(r'#+ ', x)]
    return '\n'.join(heads + [f'{MASK}: {len(text.splitlines())} lines (a {leaf} has no keys to tell its secrets from the rest)'])


def mask_diff(text, secret=lambda names: True):
    """A git diff with its private files masked: .env lines like the view, any other one's key names alone (its parents are out of the hunk).
    secret(names): whether a file whose text decides holds secrets on either side (crafty.py diff: both whole texts)."""
    out = []
    for part in re.split(r'(?m)^(?=diff --git )', text):
        head, at, body = part.partition('\n@@')
        names = {re.sub(r'^"|"$', '', x.strip()) for m in re.finditer(r'(?m)^(?:--- (?:"?a/)?|\+\+\+ (?:"?b/)?|rename (?:from|to) |copy (?:from|to) )(.*)$', head) for x in m.groups()} - {'/dev/null'}
        kinds = {by_name(n) for n in names}
        if not at or not (kinds - {''}) or 'holder' not in kinds and not secret(names):
            out.append(part)
            continue
        env, lines = all(re.search(r'(?i)^\.env|\.env$|\.env\.', leaf_of(n)) for n in names) and not SHAPES.search(body), []
        for x in ('@@' + body).split('\n'):
            k = re.match(r"""^(\s*(?:-\s+)?(?:export\s+)?["']?([A-Za-z_][\w.-]*)["']?\s*[=:])""", x[1:])
            known = k and all(_name(p) for p in k.group(2).split('_'))
            if x[:2] == '@@':
                lines.append(re.sub(r'^(@@.*?@@).*$', r'\1', x))
            elif not x[1:].strip() or x[:1] == '\\':
                lines.append(x)
            elif env and (known or x[1:].lstrip()[:1] == '#'):
                lines.append(x[:1] + _show_lines(x[1:], False))
            else:
                lines.append(x[:1] + (f'{k.group(1)} {MASK}' if known else MASK))
        out.append(head + '\n' + '\n'.join(lines))
    return ''.join(out)


# ---- verbs: crafty.py env show | set | drop
def _line_value(leaf, v, old=''):
    """A value as its format writes it; old: what stood there (a quoted YAML text stays one)."""
    if _format(leaf) == 'yaml':
        flag = v in ('true', 'false') and old in ('', 'true', 'false')
        bare = flag or re.fullmatch(r'0|[1-9]\d{0,14}', v) or re.fullmatch(r'-?\d+\.\d+', v) and re.fullmatch(r'-?\d+\.\d+', old) or re.fullmatch(r'[A-Za-z][\w./-]*', v) and not re.fullmatch(r'(?i)y|n|yes|no|on|off|null|true|false', v)
        return v if bare and old[:1] not in ('"', "'") else json.dumps(v, ensure_ascii=False)
    if leaf.lower().endswith('.properties'):
        return re.sub(r'^(?=[ \t])', r'\\', v.replace('\\', '\\\\'))
    if not re.search(r"""[\s#"'$`\\;&|<>()*?!~]""", v):
        return v
    return f"'{v}'" if "'" not in v else '"' + re.sub(r'(["\\$`])', r'\\\1', v) + '"'


def _lines_of(text, leaf):
    """(line number, its match (indent, export, key, separator, value, line end), dotted path) of each key line outside a quoted value."""
    yaml, stack, quote = _format(leaf) == 'yaml', [], ''
    for i, ln in enumerate(text.splitlines(keepends=True)):
        if quote:
            quote = '' if quote in ln else quote
            continue
        m = re.match(r"""^(\s*)(export\s+)?["']?([\w.$/-]+)["']?(\s*[:=][ \t]*)(.*?)(\r?\n)?$""", ln)
        if not m or yaml and ':' not in m.group(4):
            continue
        quote = '' if leaf.lower().endswith('.properties') else _split_value(m.group(5))[2]
        stack = [s for s in stack if s[0] < len(m.group(1))] + [(len(m.group(1)), m.group(3))] if yaml else [(0, m.group(3))]
        yield i, m, '.'.join(k for _, k in stack)


def with_key(text, leaf, key, value, literal=False):
    """(the text with one key set, 'set' | 'added'); the other lines stay byte for byte (JSON: its values); literal: a copied value stays text."""
    nl, kind = '\r\n' if '\r\n' in text else '\n', _format(leaf)
    if kind == 'json':
        doc = json.loads(text or '{}')
        at, parts = doc, [key] if key in doc else key.split('.')
        for p in parts[:-1]:
            at = at.setdefault(p, {})
        had, old = parts[-1] in at, at.get(parts[-1])
        at[parts[-1]] = json.loads(value) if not literal and not isinstance(old, str) and re.fullmatch(r'true|false|null|-?(0|[1-9]\d{0,14})' + (r'(\.\d+)?' if isinstance(old, float) else ''), value) else value
        ind = re.search(r'\n([ \t]+)"', text)
        return json.dumps(doc, indent=ind.group(1) if ind else 2, ensure_ascii=False).replace('\n', nl) + (nl if text.endswith('\n') else ''), 'set' if had else 'added'
    lines, rows = text.splitlines(keepends=True), list(_lines_of(text, leaf))
    hit = [(i, m) for i, m, path in rows if path == key]
    if hit:
        i, m = hit[0] if kind == 'yaml' else hit[-1]   # a shell uses the last
        val, note, quote = (m.group(5), '', '') if leaf.lower().endswith('.properties') else _split_value(m.group(5))
        if quote or val.endswith('\\') or kind == 'yaml' and (re.match(r'[|>&*!{\[]', val) or any(p.startswith(key + '.') for _, _, p in rows)):
            raise ValueError(f'{key} is no plain one-line value: only such a one is set here')
        sep = ': ' if kind == 'yaml' else m.group(4)
        lines[i] = f"{m.group(1)}{m.group(2) or ''}{m.group(3)}{sep}{_line_value(leaf, value, m.group(5))}{'  ' + note if note else ''}{m.group(6) or ''}"
        return ''.join(lines), 'set'
    text += nl if text and not text.endswith('\n') else ''
    if kind != 'yaml':
        return f'{text}{key}={_line_value(leaf, value)}{nl}', 'added'
    lines, parts = text.splitlines(keepends=True), key.split('.')
    up = max(((n, i, m) for n in range(1, len(parts)) for i, m, p in rows if p == '.'.join(parts[:n])), key=lambda x: x[0], default=None)
    n, i, pad = (up[0], up[1] + 1, len(up[2].group(1))) if up else (0, len(lines), -2)
    under = next((x for x in (re.match(r'( *)[^\s#]', y) for y in lines[i:]) if x), None) if up else None
    if up and (up[2].group(5)[:1] not in ('', '#') or under and lines[i:] and under.string.lstrip()[:2] in ('- ', '-\n') and len(under.group(1)) >= pad):
        raise ValueError(f"{'.'.join(parts[:n])} is no plain map: set {key} by hand")
    if re.search(r'(?ms)^[^\s#-].*?^---', text):   # a new line would land in one document (a profile) only
        raise ValueError(f'a YAML file of several documents: add {key} by hand')
    pad = len(under.group(1)) if under and len(under.group(1)) > pad else pad + 2
    new = [f"{' ' * (pad + 2 * d)}{p}:{'' if d < len(parts) - n - 1 else ' ' + _line_value(leaf, value)}{nl}" for d, p in enumerate(parts[n:])]
    return ''.join(lines[:i] + new + lines[i:]), 'added'


def _stores():
    from .vendors.secret_store import secret_file, secret_paths
    return [os.path.normpath(x).replace('\\', '/').strip('/').lower() for x in [*secret_paths(), secret_file()]]


def _from_file(f, key):
    """One key's value of an env, properties, YAML or JSON file (flat or dotted), None when it is not there."""
    text, leaf = _text(f), leaf_of(f)
    if _format(leaf) == 'json':
        at = json.loads(text)
        for p in [key] if isinstance(at, dict) and key in at else key.split('.'):
            at = at.get(p) if isinstance(at, dict) else None
        return None if at is None or isinstance(at, (dict, list)) else str(at)
    got = [m.group(5) for _, m, path in _lines_of(text, leaf) if path == key]
    if not got:
        return None
    if leaf.lower().endswith('.properties'):
        return re.sub(r'\\(.)', r'\1', got[-1])
    val, _, quote = _split_value(got[-1])
    if quote or re.match(r'[|>&*]', val) and _format(leaf) == 'yaml':
        raise ValueError(f'{key} is no plain one-line value')
    return re.sub(r'\\(["\\$`])', r'\1', val) if got[-1][:1] == '"' else val


def _bom(file):
    with open(file, 'rb') as h:
        return h.read(3) == b'\xef\xbb\xbf'


def _put(file, text, bom):
    """Write a private file in one step, its half-written copy as private."""
    tmp = f'{file}.{os.getpid()}.env'   # a holder's name
    try:
        with open(tmp, 'w', encoding='utf-8-sig' if bom else 'utf-8', newline='') as h:
            h.write(text)
        os.replace(tmp, file)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _own(file, agent):
    """'' when the file stands in a worktree the agent holds (its live board row; a pool slot: its lease too), else why not."""
    import glob
    from .jsonio import read_json
    from .log import claim_holds
    from .paths import kit_path
    if not agent or any(os.environ.get(k) not in (None, '', agent) for k in ('KIT_AGENT', 'CLAUDE_AGENT')):
        return 'name yourself: -Agent <id>'
    rows = [read_json(f) or {} for f in glob.glob(os.path.join(glob.escape(kit_path('board')), '*.json'))]
    tops = [w for r in rows if r.get('agent') == agent and r.get('status') != 'left' for w in r.get('worktrees') or [] if claim_holds(w, file)]
    leased = [read_json(os.path.join(kit_path('wt-slots'), os.path.basename(os.path.normpath(w)) + '.json')) or {} for w in tops]
    if not tops or any(x.get('agent') and (x['agent'] != agent or x.get('parked')) for x in leased):
        return f'{file} is in no worktree that {agent} holds: comment lines go only from your own one'
    return ''


_SURE = re.compile(r'''"(?:[^"\\]|\\[^"\\])*"(?:\s+#.*|\s*)|'(?:[^'\\]|\\[^'\\])*'(?:\s+#.*|\s*)|(?!["'`]|.*(?:<<|\$\(|\$\{[^}]*$)|(?:[&!]\S*\s+)*[|>][+-]?\d*[+-]?\s*(?:#.*)?$)[^"'`]*(?:"[^"\\]*"[^"'`]*)*(?:\s#.*)?''')   # a value that ends on its line


def _reading(text, props):
    """(numbers from 1 of an env text's comment lines, the first line whose value this reader is not sure of or 0, the lines that go on from the one
    before): a # line after the unsure one may be part of a value, so it is no comment. props: a .properties text, where a quote means nothing."""
    if re.search('[\x0b\x0c\x1c-\x1e\x85\u2028\u2029]|\r(?!\n|\\Z)', text):   # splitlines breaks there, a reader of the file does not
        return set(), 1, set()
    out, on, quote, more = set(), set(), '', False
    for i, ln in enumerate(text.splitlines(), 1):
        t = ln.strip()
        if quote:
            on.add(i)
            if quote in ln:
                if not re.fullmatch(rf'[^{quote}\\]*{quote}(?:\s+#.*|\s*)', ln):
                    return out, i, on
                quote = ''
        elif more:
            on.add(i)
            more = t.endswith('\\')
        elif t[:1] == '#' or props and t[:1] == '!':
            out.add(i)
        elif props:
            more = t.endswith('\\')
        elif t and t[0] != ';' and not re.fullmatch(r'''\[+[^\[\]"'`$<]+\]+\s*(?:[#;][^"'`<$=]*)?|[a-z][a-z0-9_-]*|set [+-]a|export\s+\w+|(?://[^\s"'`$]+:|@[\w.-]+:)[\w.-]+=[^\s"'`$\\]*''', t):
            m = re.match(r'(?:export\s+)?[A-Za-z_][\w.-]*\s*[=:](?:\s+#.*|\s*(.*))$', t)
            v = (m.group(1) or '') if m else '`'
            if _SURE.fullmatch(v) and not t.endswith('\\'):
                continue
            if not re.fullmatch(r'''"[^"\\]*|'[^'\\]*''', v):
                return out, i, on
            quote = v[0]
    return out, 0, on


def _drop(file, lines, seen, agent):
    """env drop: '' done, else why it is refused. The first call shows the lines masked with the file's stamp, the second one with that stamp deletes them."""
    from .locks import locked
    leaf, m = leaf_of(file), re.fullmatch(r'(\d+)(?:-(\d+))?', lines)
    if not m:
        return '-Lines is <a-b>, the first and the last line'
    props = leaf.lower().endswith('.properties')
    if not props and (not re.search(r'(?i)^\.env|\.env$|\.env\.', leaf) or _format(leaf) != 'env' or leaf.lower() == '.envrc'):
        return f'{leaf} is no env or properties file'
    if why := _own(file, agent):
        return why
    with locked(file):
        a, b = int(m[1]), int(m[2] or m[1])
        now = lambda st: f'{a}-{b}.{st.st_size}.{st.st_mtime_ns}'   # these lines of this text alone
        stamp, text = now(os.stat(file)), _text(file)
        rows = text.splitlines(keepends=True)
        if not 1 <= a <= b <= len(rows):
            return f'lines {lines}: the file has {len(rows)}'
        if other := sorted(set(range(a, b + 1)) - _reading(text, props)[0]):
            return f'line {other[0]} is no comment, or stands after a value that may hold it: only whole comment lines go'
        if seen and seen != stamp or now(os.stat(file)) != stamp:
            return 'these are not the lines you saw, or the file changed since: run it again without -Seen'
        if seen:
            _put(file, ''.join(rows[:a - 1] + rows[b:]), _bom(file))
            print(f'dropped line {a}-{b} of {file}')
            return ''
    for i in range(a, b + 1):
        print(f'{i}: {_comment(rows[i - 1].rstrip())}')
    print(f'nothing deleted yet. To delete these lines: the same call with -Seen {stamp}')
    return ''


def env_(do='', *, file='', key='', value=None, from_store='', from_file='', lines='', seen='', agent=''):
    """crafty.py env: the masked view of a file with secrets, one key set without showing the others, or comment lines deleted."""
    import sys
    given = [x for x in (value, from_store or None, from_file or None) if x is not None]
    if do not in ('show', 'set', 'drop') or not file or do == 'set' and (not key or len(given) != 1) or do == 'drop' and (not lines or key or given):
        print('usage: crafty.py env show -File <f | -> [-Key <k>] | env set -File <f> -Key <k> -Value <v> | -FromStore <secret name> | -FromFile <f2> | env drop -File <f> -Lines <a-b> -Agent <id> [-Seen <stamp>]')
        return 2

    def refused(why):
        print(f'REFUSED env {do}: {why}')
        return 1
    leaf = '' if file == '-' else leaf_of(file)
    if any(tier(f, _stores()) == 'store' for f in (file, from_file) if f and f != '-'):
        return refused('the login store is never shown or edited here; names: pokey.py user list -Target <t>; use a login: pokey.py api -As <login>, b.session(as_=...), pokey.py ui login; '
                       'a value into an env file: env set -FromStore <name>')
    try:
        if do == 'drop':
            why = _drop(os.path.realpath(file), lines, seen, agent)
            return refused(why) if why else 0
        text = sys.stdin.read() if file == '-' else _text(file) if do == 'show' or os.path.exists(file) else ''
        if do == 'show':
            if not key:
                print(view(text, leaf))
                return 0
            return _show_key(text, leaf, key)
        if file == '-' or not re.fullmatch(r'[A-Za-z_][\w.-]*', key):
            return refused('-File is a file, -Key a name of letters, digits, _ . -')
        if not re.search(r'(?i)^\.env|\.env$|\.(properties|json|ya?ml)$', leaf):
            return refused(f'{leaf} is no env, properties, JSON or YAML file')
        copied = bool(from_store or from_file)
        if from_store:
            from .vendors.secret_store import get
            value = get(from_store)
        elif from_file:
            value = _from_file(from_file, key)
            if value is None:
                return refused(f'{key} is not in {from_file}')
        if re.search(r'[\r\n]', str(value)):
            return refused('a value with a line break')
        from .locks import locked
        file = os.path.realpath(file)   # a link stays one
        with locked(file):
            text = _text(file) if os.path.exists(file) else ''
            bom = bool(text) and _bom(file)
            new, how = with_key(text, leaf, key, str(value), copied)
            shown = view(new, leaf)
            if copied and not (KEY.search(key.rsplit('.', 1)[-1]) and by_name(file) and (by_name(file) == 'holder' or text_secret(new, leaf)) and view(with_key(text, leaf, key, 'Zq9' + os.urandom(12).hex(), True)[0], leaf) == shown):
                return refused('a copied secret goes only into a private file (.env, *.local.*) under a key that says so (..._PASSWORD, ..._TOKEN, ..._KEY): else the next reader sees it')
            _put(file, new, bom)
    except LookupError as e:
        return refused(str(e).strip('\'"'))
    except (OSError, ValueError, AttributeError, TypeError) as e:   # AttributeError, TypeError: a dotted key through a JSON value that is no map
        return refused(f'{file}: {e if isinstance(e, ValueError) and not isinstance(e, (json.JSONDecodeError, UnicodeError)) else type(e).__name__}')
    print(f'{how} {key} in {file} (value not shown)' + ('; its .env.example gets the same key, empty' if how == 'added' and leaf.startswith('.env') else ''))
    return 0


env_.__kit_secret__ = ('value',)   # never in a log (cli.safe_tokens)


def _json_paths(o, at=''):
    """(dotted path, value) of every leaf; a list adds no step; {name: X, value: Y} rows count as X = Y."""
    if isinstance(o, dict):
        named = _row_name(o)
        for k, v in o.items():
            yield from _json_paths(v, '.'.join(x for x in (at, str(named) if named and k.lower() in ('value', 'val') else str(k)) if x))
    elif isinstance(o, list):
        for v in o:
            yield from _json_paths(v, at)
    else:
        yield at, o


def _line_paths(shown, leaf=''):
    """(dotted path, value) of every key line: a 'key:' without a value holds the deeper lines below it, an ini / toml [section] all lines to the next one."""
    open_ = []   # (indent, path)
    head = '(?!)()' if re.search(r'(?i)\.ya?ml$', leaf) else r'\[+([^\[\]\n]+)\]+[ \t]*(?:[#;].*)?\r?$'
    for m in re.finditer(r'''(?m)^[ \t]*''' + head + r'''|^([ \t]*(?:-[ \t]+)*)(?:export[ \t]+)?["']?([A-Za-z_][\w.-]*)["']?[ \t]*([=:])[ \t]*(.*?)[ \t\r]*$''', shown):
        if m.group(1):
            open_ = [(-1, '.'.join(re.findall(r'[\w-]+', m.group(1))))]
            continue
        at = len(m.group(2))
        while open_ and open_[-1][0] >= at:
            open_.pop()
        path = (open_[-1][1] + '.' if open_ else '') + m.group(3)
        yield path, m.group(5)
        if m.group(4) == ':' and re.fullmatch(r'(?:[&!]\S+(?:[ \t]+|$))*(?:#.*)?', m.group(5)):
            open_.append((at, path))


def _show_key(text, leaf, key):
    """One key's state: absent (exit 1), empty, set (its plain value or masked): read from the view, so it shows no more than that.
    A dotted key is the whole path; a bare one is found at the end of any path, each shown whole."""
    shown = view(text, leaf)
    if leaf.lower().endswith('.json') or not leaf and text.lstrip()[:1] in ('{', '['):
        rows = list(_json_paths(json.loads(shown))) if not shown.startswith(MASK) else []
    else:
        rows = list(_line_paths(shown, leaf))
    hit = [(k, v) for k, v in rows if k == key or '.' not in key and k.endswith('.' + key)]
    for k, v in hit:
        print(f"{k}: {'empty' if v in (None, '') else f'set ({v})'}")
    if not hit:
        print(f'{key}: not there')
    return 0 if hit else 1
