"""private_files.py: which files hold secrets, their masked view, and one key set without showing the others (owner 2026-12-23).
Tiers (tier()): 'store' the login store (names only: pokey.py user list) · 'values' a file with secrets: .env, keys, credentials, and any
*.local.* / secret-named file whose text holds a secret (unsure counts as one) · '' open to every agent.
CLI: crafty.py env show -File <f | -> [-Key <k>]: every key, plain values, <masked> for the rest (-: stdin, a CLI's JSON or KEY=value)
     crafty.py env set -File <f> -Key <k> -Value <v> | -FromStore <secret name> | -FromFile <f2>: sets or adds one key, prints no value
Who may read a file whole: guard_context.private_reader. Stdlib only at the top: the guard loads this on a private-named file.
Exit codes: 0 ok · 1 REFUSED · 2 usage.
Sections: L13-60 names · L63-137 values · L140-306 view · L309-431 verbs"""
import json
import os
import re

# ---- names: the holders by name, the names whose text decides, the forms anyone reads
MASK = '<masked>'
CODE = r'java|kts?|scala|[mc]?[tj]sx?|pyc?|cs|go|rs|php|rb|swift|dart|vue|sh|ps1|html|s?css|sql|log|class|xml|png|jpe?g|webp|gif|svg|ico|pdf'
PUBLIC = re.compile(rf'(?i)^(?!\.env|credentials\.xml$)(?!.*\.local\.).+\.(?:{CODE}|md)$|\.(?:example|sample|template|dist)$')   # secret_store.py is code, .env.example a form
HOLDER = re.compile(r'(?i)^\.env|\.env$|\.env\.|^\.(netrc|npmrc|pypirc|pgpass|my\.cnf|git-credentials|htpasswd|dockercfg|claude\.json)$|^environ$|'
                    r'\.(pem|key|pfx|p12|jks|keystore)$|^id_(rsa|dsa|ecdsa|ed25519)[a-z0-9_]*$|^credentials(\.(json|xml|csv|txt))?$')
BY_TEXT = re.compile(r'(?i)(^|[._-])local\.\w+$|\.local\.|credential|secret|(^|[._-])tokens?\.json$|mcp[\w.-]*\.json$|^id_[a-z0-9]+$')
FOLDER = re.compile(r'(?i)/\.(aws|kube|docker|ssh|gnupg)/[^/]+$')
MAX_BYTES = 2_000_000


def leaf_of(f):
    """The last name of a path; Windows: a stream or a trailing dot opens the same file."""
    return re.sub(r'(::?\$\w+|[. ]+)$', '', str(f).replace('\\', '/').rsplit('/', 1)[-1])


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
        if kind == 'holder' or kind and holds_secret(p):
            return 'values'
    return ''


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
                 r'(?:^|[-_.])(?:key|dsn|salt|otp|pin|auth|authorization)$|conn(?:ection)?[-_.]?str|stringdata')
STRONG = re.compile(r'(?i)pass|pwd|token|api[-_. ]?key|stringdata|(?:^|[-_.])(?:otp|pin)$')   # everything under such a key is one
WEAK = re.compile(r'(?i)(?:^|[-_.])key$|(?:dir|path|file|field|name|env|url|header)$')   # an id or a pointer more often than a secret: its value decides
COUNT = re.compile(r'(?i)(?:tokens|max|limit|min|ttl|sec|days|size|count|length)$')
PLACEHOLDER = re.compile(r'(?i)^(?:(?:secret|env):[\w./-]+|\$\{[\w.]+:?\}|\$(?:env:)?[a-z_]\w*|%\w+%|<[^>]*>|\{\{[^}]*\}\}|[x*.]{3,}|your[-_ ][a-z _-]*|change[-_ ]?me|todo|none|null|true|false)$')
REFERENCE = re.compile(r'^[$%<{(\[]|^(?:secret|env):')   # what follows an inline pass=: a variable, a form
NAMES = re.compile(r'^(?=[A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASS|PWD))[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+$')   # the name of a variable, not its value
INLINE = re.compile(r'''(?i)(?:pass(?:word|wd)?|pwd|token|secret|api[-_]?key)["']?\s*[=:]\s*["']?([^\s"',;&)]{4,})|authorization["']?\s*[:=]\s*["']?(?:basic|bearer)\s+([^\s"']{6,})|\s-p(?=\S*\d)(?=\S*[A-Za-z])([^\s"'-]\S{5,})|<(?:\w*(?:password|secret|token|apikey))>([^<\s]{3,})</''')
USERINFO = re.compile(r'://[^/\s:@"\']*:([^@\s/"\']+)@')
SHAPES = re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:gh[pousr]_|github_pat_|glpat-|xox[abeprs]-|sk-|sk_live_|rk_live_|pk_|AKIA|ASIA|AIza|NRAK-|ya29\.|eyJ[\w-]{8})[\w.-]{8,}')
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
    if len(v) > 300 or SHAPES.search(v) or _random(v):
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
    if WEAK.search(str(key)) and not re.search(r'(?i)api[-_. ]?key$', str(key)) and plain(v) and not under:
        return False
    if KEY.search(str(key)):
        return not (re.fullmatch(r'\d+', v) and (COUNT.search(str(key)) or not STRONG.search(str(key))))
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
        for v in o:
            yield from _walk(v, key, under)
    else:
        yield key, o, under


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


def text_secret(text, leaf):
    """holds_secret of a text."""
    if leaf.lower().endswith('.json'):
        try:
            return any(is_secret(k, v, u) for k, v, u in _walk(json.loads(text or '{}')))
        except ValueError:
            return True
    if leaks(text):
        return True
    under = []   # (indent, key) of the open secret-named parents
    for ln in text.splitlines():
        m = re.match(r'''^([\s#;*>-]*)(?:export\s+)?["'`]?([A-Za-z_][\w.$ -]{0,60}?)["'`]?\s*[:=]\s*(.*)$''', ln)
        if not m:
            continue
        at = len(m.group(1))
        under = [(i, k) for i, k in under if i < at]
        val = re.sub(r'\s+#.*$', '', m.group(3)).strip().strip('"\'`,')
        if val and is_secret(m.group(2), val, under[-1][1] if under else ''):
            return True
        if not val and KEY.search(m.group(2)):
            under.append((at, m.group(2)))
    return False


def show_value(key, v, under='', strict=True):
    """A value as the view prints it; strict False (a *.local.* JSON): only what makes the file private is masked."""
    if v is None or isinstance(v, bool) or str(v).strip() == '' or str(v).strip().lower() in ('true', 'false', 'null'):
        return v
    return v if (not under and not KEY.search(str(key)) and plain(v) if strict else not is_secret(key, v, under)) else MASK


def _show_json(o, strict, key='', under=''):
    if isinstance(o, dict):
        named, up = _row_name(o), key if KEY.search(key) else under
        return {_key(k): _show_json(v, strict, named if named and k.lower() in ('value', 'val') else str(k), up) for k, v in o.items()}
    if isinstance(o, list):
        return [_show_json(v, strict, key, under) for v in o]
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


def _show_lines(text, yaml):
    """KEY=value, ini, properties (yaml False) or YAML lines; a line no rule knows is masked whole."""
    out, quote, more, block, under, name = [], '', False, None, [], {}
    for ln in text.splitlines():
        at = len(ln) - len(ln.lstrip())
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
        if not ln.strip() or re.fullmatch(r'\s*(\[[\w .:-]+\]|---|\.\.\.)\s*', ln):
            out.append(ln)
            continue
        if ln.lstrip()[0] in '#;':
            out.append(_comment(ln))
            continue
        m = re.match(r'''^(\s*(?:-\s+)*)["']?([\w.$/-]+)["']?\s*:(?:\s+(.*))?$''' if yaml else r'^(\s*(?:export\s+)?)([A-Za-z_][\w.-]*)\s*[=:]\s*(.*)$', ln)
        if not m:
            li = re.match(r'^(\s*-\s+)(.*)$', ln) if yaml else None
            val, note, quote = _split_value(li.group(2)) if li else (None, '', '')
            under = [u for u in under if u[0] < at or u[0] == at and li]
            out.append(f"{li.group(1)}{show_value(under[-1][1] if under else '', val) if not quote else MASK}" if li else f'{" " * at}{MASK} (a line of no known form)')
            continue
        pre, key, (val, note, quote) = m.group(1), m.group(2), _split_value(m.group(3) or '')
        at = len(pre)
        under = [u for u in under if u[0] < at]
        name = {i: n for i, n in name.items() if i <= at and not (i == at and '-' in pre)}
        up = next((k for _, k in under if KEY.search(k)), '')
        if yaml and key.lower() in ('name', 'key'):
            name[at] = val
        real = name.get(at, 'secret') if yaml and key.lower() == 'value' else key
        more = not yaml and val.endswith('\\')
        if yaml and re.fullmatch(r'[|>][+-]?\d*[+-]?', val):
            block, val = at, 'secret block'
            real = 'secret'
        elif yaml and not val:
            under.append((at, 'secret' if key == 'data' and re.search(r'(?m)^kind:\s*Secret\b', text) else key))
        shown = MASK if quote or more else show_value(real, val, up)
        out.append(f"{pre}{_key(key)}{': ' if yaml else '='}{shown}{'  ' + _comment(note) if note else ''}".rstrip() if _key(key) != MASK else f'{pre}{MASK}')
    return '\n'.join(out)


def view(text, leaf):
    """The masked view of a text by its file's name ('' name: found from the text)."""
    low = leaf.lower()
    if low.endswith('.json') or not low and text.lstrip()[:1] in ('{', '['):
        try:
            return json.dumps(_show_json(json.loads(text), by_name(leaf or 'x') != 'text'), indent=1, ensure_ascii=False)
        except ValueError:
            return f'{MASK}: no valid JSON'
    if low.endswith(('.yml', '.yaml')):
        return _show_lines(text, True)
    if not low or re.search(r'(?i)^\.env|\.env$|\.env\.|\.(properties|ini|conf|cfg|toml|envars)$|^\.?(npmrc|pypirc|my\.cnf|credentials)$', low):
        return _show_lines(text, False)
    heads = [x if plain(x.strip('# ')) else '#' + MASK for x in text.splitlines() if low.endswith('.md') and re.match(r'#+ ', x)]
    return '\n'.join(heads + [f'{MASK}: {len(text.splitlines())} lines (a {leaf} has no keys to tell its secrets from the rest)'])


def mask_diff(text):
    """A git diff with the changed lines of its private files masked like the view (crafty.py diff: a reviewer sees which keys changed)."""
    out = []
    for part in re.split(r'(?m)^(?=diff --git )', text):
        m = re.match(r'diff --git (?:"?a/.*?"? )"?b/(.*?)"?\r?\n', part)
        kind = by_name(m.group(1)) if m else ''
        head, at, body = part.partition('\n@@')
        if not kind or not at or kind == 'text' and not any(text_secret(x[1:], 'x') for x in body.split('\n')):
            out.append(part)
            continue
        leaf, lines = leaf_of(m.group(1)).lower(), []
        yaml, whole = leaf.endswith(('.yml', '.yaml')), bool(SHAPES.search(body))
        for x in ('@@' + body).split('\n'):
            if x[:2] == '@@':
                lines.append(re.sub(r'^(@@.*?@@).*$', r'\1', x))
            elif not x[1:].strip() or x[:1] == '\\':
                lines.append(x)
            elif whole or kind == 'holder' and not re.search(r'^\.env|\.env$|\.env\.', leaf):
                lines.append(x[:1] + MASK)
            elif kind == 'text':
                lines.append(x if not text_secret(x[1:], 'x') else x[:1] + (re.sub(r'([:=]\s*).*$', lambda k: k.group(1) + MASK, x[1:], count=1) if re.match(r'^\s*["\']?[\w.-]+["\']?\s*[:=]', x[1:]) else MASK))
            else:
                k = re.match(r'^\s*(?:export\s+)?([A-Za-z_][\w.-]*)\s*=', x[1:])
                lines.append(x[:1] + (_show_lines(x[1:], yaml) if x[1:].lstrip()[:1] == '#' or k and _name(k.group(1).replace('_', '-')) else MASK))
        out.append(head + '\n' + '\n'.join(lines))
    return ''.join(out)


# ---- verbs: crafty.py env show | set
def _line_value(leaf, v):
    if leaf.lower().endswith(('.yml', '.yaml')):
        return v if re.fullmatch(r'[A-Za-z][\w./-]*|\d{1,15}', v) and not re.fullmatch(r'(?i)yes|no|on|off|null', v) else json.dumps(v, ensure_ascii=False)
    if leaf.lower().endswith('.properties') or not re.search(r'''[\s#"'$`\\]''', v):
        return v
    return f"'{v}'" if "'" not in v else '"' + re.sub(r'(["\\$`])', r'\\\1', v) + '"'


def with_key(text, leaf, key, value):
    """(the text with one key set, 'set' | 'added'); the other lines stay byte for byte (JSON: its values)."""
    low, nl = leaf.lower(), '\r\n' if '\r\n' in text else '\n'
    if low.endswith('.json'):
        doc = json.loads(text or '{}')
        at, parts = doc, key.split('.')
        for p in parts[:-1]:
            at = at.setdefault(p, {})
        had = parts[-1] in at
        at[parts[-1]] = json.loads(value) if re.fullmatch(r'true|false|null|-?(0|[1-9]\d{0,14})', value) else value
        ind = re.search(r'\n([ \t]+)"', text)
        return json.dumps(doc, indent=ind.group(1) if ind else 2, ensure_ascii=False).replace('\n', nl) + (nl if text.endswith('\n') else ''), 'set' if had else 'added'
    yaml, new, lines, stack = low.endswith(('.yml', '.yaml')), _line_value(leaf, value), text.splitlines(keepends=True), []
    for i, ln in enumerate(lines):
        m = re.match(r'''^(\s*)(export\s+)?["']?([\w.$/-]+)["']?(\s*[:=][ \t]*)(.*?)(\r?\n)?$''', ln)
        if not m or yaml and ':' not in m.group(4):
            continue
        stack = [s for s in stack if s[0] < len(m.group(1))] + [(len(m.group(1)), m.group(3))] if yaml else [(0, m.group(3))]
        if '.'.join(k for _, k in stack) != key:
            continue
        val, note, quote = _split_value(m.group(5))
        if quote or re.fullmatch(r'[|>][+-]?\d*[+-]?', val) or val.endswith('\\') or yaml and not val and i + 1 < len(lines) and re.match(rf'\s{{{len(m.group(1)) + 1},}}\S', lines[i + 1]):
            raise ValueError(f'{key} spans several lines: only a one-line value is set here')
        sep = m.group(4) if not yaml else ': '
        lines[i] = f"{m.group(1)}{m.group(2) or ''}{m.group(3)}{sep}{new}{'  ' + note if note else ''}{m.group(6) or ''}"
        return ''.join(lines), 'set'
    return text + (nl if text and not text.endswith('\n') else '') + f"{key}{': ' if yaml else '='}{new}{nl}", 'added'


def _stores():
    from .vendors.secret_store import secret_file, secret_paths
    return [os.path.normpath(x).replace('\\', '/').strip('/').lower() for x in [*secret_paths(), secret_file()]]


def _from_file(f, key):
    """One key's raw value of an env file, YAML or JSON (flat or dotted), None when it is not there."""
    text, leaf = _text(f), leaf_of(f)
    if leaf.lower().endswith('.json'):
        at = json.loads(text)
        for p in key.split('.'):
            at = at.get(p) if isinstance(at, dict) else None
        return None if at is None or isinstance(at, (dict, list)) else str(at)
    for ln in text.splitlines():
        if m := re.match(rf'^\s*(?:export\s+)?{re.escape(key)}\s*[=:]\s*(.*)$', ln):
            return _split_value(m.group(1))[0]
    return None


def env_(do='', *, file='', key='', value=None, from_store='', from_file=''):
    """crafty.py env: the masked view of a file with secrets, or one key set without showing the others."""
    import sys
    given = [x for x in (value, from_store or None, from_file or None) if x is not None]
    if do not in ('show', 'set') or not file or do == 'set' and (not key or len(given) != 1):
        print('usage: crafty.py env show -File <f | -> [-Key <k>] | env set -File <f> -Key <k> -Value <v> | -FromStore <secret name> | -FromFile <f2>')
        return 2

    def refused(why):
        print(f'REFUSED env {do}: {why}')
        return 1
    leaf = '' if file == '-' else leaf_of(file)
    if any(tier(f, _stores()) == 'store' for f in (file, from_file) if f and f != '-'):
        return refused('the login store is never shown or edited here; names: pokey.py user list -Target <t>; use a login: pokey.py api -As <login>, b.session(as_=...), pokey.py ui login; '
                       'a value into an env file: env set -FromStore <name>')
    try:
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
        with locked(file):
            text = _text(file) if os.path.exists(file) else ''
            new, how = with_key(text, leaf, key, str(value))
            if copied and not (KEY.search(key.rsplit('.', 1)[-1]) and by_name(file) and (by_name(file) == 'holder' or text_secret(new, leaf))):
                return refused('a copied secret goes only into a private file (.env, *.local.*) under a key that says so (..._PASSWORD, ..._TOKEN, ..._KEY): else the next reader sees it')
            tmp = f'{file}.{os.getpid()}.env'   # a holder's name: the half-written copy is as private
            with open(tmp, 'w', encoding='utf-8', newline='') as h:
                h.write(new)
            os.replace(tmp, file)
    except LookupError as e:
        return refused(str(e).strip('\'"'))
    except (OSError, ValueError, AttributeError, TypeError) as e:   # AttributeError, TypeError: a dotted key through a JSON value that is no map
        return refused(f'{file}: {e if isinstance(e, ValueError) and not isinstance(e, (json.JSONDecodeError, UnicodeError)) else type(e).__name__}')
    print(f'{how} {key} in {file} (value not shown); its template (.env.example) gets the same key with an empty value')
    return 0


def _show_key(text, leaf, key):
    """One key's state: absent (exit 1), empty, set (its plain value or masked): read from the view, so it shows no more than that."""
    shown, last = view(text, leaf), key.rsplit('.', 1)[-1]
    if leaf.lower().endswith('.json') or not leaf and text.lstrip()[:1] in ('{', '['):
        hit = [(k, v) for k, v, _ in _walk(json.loads(shown)) if k in (key, last)] if not shown.startswith(MASK) else []
    else:
        hit = [(m.group(1), m.group(2)) for m in re.finditer(r'(?m)^[ \t-]*(?:export\s+)?([A-Za-z_][\w.-]*)[ \t]*[=:][ \t]*(.*)$', shown) if m.group(1) in (key, last)]
    for k, v in hit:
        print(f"{k}: {'empty' if v in (None, '') else f'set ({v})'}")
    if not hit:
        print(f'{key}: not there')
    return 0 if hit else 1
