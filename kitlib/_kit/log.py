"""kitlog (mask, log_file, who, write_log, read_log, ALL): write/read masked structured JSON lines without raising.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).

Sections: L12-41 patterns · L44-263 named · L266-287 mask, redact · L290-426 log lines"""
import functools, datetime, json, os, re, time
import os.path as osp

from .paths import MAP, kit_path, kit_stamp, main_clone
from .fmt import KEY, KEY_BLOCK, KEY_HINTS


# ---- patterns: the mask rules, each compiled at its first use
class _Rx:
    """re.compile(*a) at its first use: the 35 patterns took 15 ms of every kit command, most of whose lines need none."""
    def __init__(self, *a):
        self.a = a

    def __getattr__(self, n):   # kept on the object: the next call is direct
        v = self.__dict__[n] = getattr(re.compile(*self.a), n)
        return v


LOG = MAP['log']
_MASKS = [(_Rx(p, re.I), re.sub(r'\$(\d)', r'\\g<\1>', r), n) for p, r, *n in LOG['mask']]   # .NET -replace: case-insensitive; n: the words a text needs for it
_MASKS[:0] = [(_Rx(KEY_BLOCK), '[redacted]', ['private key']), (_Rx(KEY), '[redacted]', KEY_HINTS),
              (_Rx(r'((?:\b|(?<=%3F)|(?<=%26))X-(?:Amz|Goog)-(?:Signature|Credential|Security-Token)(?:=|%3D)|(?:[?&;]|\\u0026|%26)(?:sig|signature)(?:=|%3D))[\w%+/=.~-]{16,}', re.I), r'\g<1>[redacted]', ['x-amz-', 'x-goog-', 'sig']),   # a signed storage link
              (_Rx(r'''(\b(?:JSESSIONID|PHPSESSID|ASPSESSIONID\w{0,20}|ASP\.NET_SessionId|connect\.sid|laravel_session|ci_session|_session_id)["']?\s{0,3}[=:]\s{0,3}["']?)[\w%.:+/=~!-]{16,}'''), r'\g<1>[redacted]', ['sess', 'connect.sid']),
              (_Rx(r'(\b(?:sessionid|SESSION|sid)=)[A-Za-z0-9+/=%]{24,}'), r'\g<1>[redacted]', ['sessionid=', 'session=', 'sid='])]   # a session cookie; a kit session id has dashes: it stays
_LATE = [(_Rx(r"""(\b(?:set-)?cookie\\{0,3}["']?\s{0,8}:\s{0,8}\\{0,3}["']?)(?=[\w.%-]{1,80}=)(?:[^"'\\\r\n]|(?<==)"[^"\\\r\n]{0,4000}"(?=[;,\s'\\)&]|$))+""", re.I), r'\g<1>[redacted]', ['cookie'])]   # a cookie header, to its end; _LATE: after the names, whose words these rules hide
_FIELD, _TYPE = r'(?:passw(?:or)?d|pwd|(?<![a-z])(?:pass|pw)(?![a-z]))', r'(?:fill|type|press_?sequentially|send_?keys|set_?value|insert_?text)'
_LATE.append((_Rx(rf"""(\b{_TYPE}\([^\n()]{{0,120}}?{_FIELD}[^\n(),]{{0,40}},\s{{0,8}}\\{{0,3}}["'`]|{_FIELD}[^\n()]{{0,40}}\){{1,2}}(?:\.(?:first|last|nth)\(\d{{0,3}}\))?\.{_TYPE}\(\s{{0,8}}\\{{0,3}}["'`]|"""
                    r"""\b(?:log_?in|sign_?in|authenticate)\([^\n()]{0,80}?["'`]\s{0,8},\s{0,8}\\{0,3}["'`](?![/.#])(?=[^"'`\\\s]{0,60}[\d!@#$%^&*]))[^"'`\\\n]+""", re.I), r'\g<1>[redacted]', ['pass', 'pw', 'login', 'log_in', 'signin', 'sign_in', 'authenticate']))   # fill('#password', 'X'), login('bob', 'X')
_GAP = r"""(?>(?:\\{1,4}n|["',\\`]|//|(?>[ \t]+)|(?<=[,\\`])\r?\n){1,12})"""   # between two words of a call: blanks, quotes, a list's comma, a continued line
_LATE.append((_Rx(rf"""((?:(?<![\w.])env{_GAP}set\b(?={_GAP}--?[a-z]|(?:[^;|&\n]|(?<=[,\\`])\n|(?<=[,\\`]\r)\n){{0,600}}?\s[\\"']{{0,4}}--?(?:file|key|val?(?:ue?)?|from(?:store|file))\b)|\bcrafty(?:\.py)?{_GAP}env\b(?={_GAP}(?:-|set\b))(?!{_GAP}(?:show|set)\b))"""
                          r"""(?=(?:[^;|&\n]|\n(?=\s*-)|(?<=[,\\`])\n|(?<=[,\\`]\r)\n){0,600}?(?<![\w-])--?(?:do|f(?:i(?:le?)?)?|from\w*|k(?:ey?)?|v(?:a\w*|l\w*)?)(?![\w-]))"""
                          r"""(?>(?:\s+-(?:f(?:i(?:le?)?)?|k(?:ey?)?|from(?:[sf]\w*)?)(?:[ \t]+|:)(?:"(?:[a-z]:)?[^"\\:=]*"|'(?:[a-z]:)?[^':=]*'|(?:[a-z]:)?[\w./@~%<>\\][\w./@~%<>\\-]*)(?=[\s"'\\;|&)]|$))*))"""
                          r"""(?![^\S\n]*(?:$|(?!&[\w./\\])[;|&)](?![;|&)]*\s*-)|\n(?!\s*-))|\\{0,3}["']\s*(?:$|[;|&)}\]\n]|,\s*\\{0,3}["']\w+\\{0,3}["']\s*:))(\s+(?:--?val(?:ue)?[\s:=]+)?)?.+""", re.I | re.S),
               r'\g<1>\g<2>[redacted]', ['env']))   # crafty.py env set: only -File X, -Key X, -From... X stay; from any other word on all is hidden, however it is quoted
_LATE.append((_Rx(r"""((?:\b|(?<=\\[nrt])|(?<=\\u[0-9a-f]{4})|(?<=\[\dm)|(?<=\[\d\dm))curl\b(?:[^\n|;&]|&(?!&)|[;|](?=\s?(?:charset=|q=|type=|boundary=|filename=|%\{))|(?<=[\\`^])\n|(?<=[\\`^]\r)\n){0,400}?\s-[a-z]{1,6}u[ \t]{0,3}(?!\d{1,5}:\d{1,5}(?!\S))(?:(\\{0,3}["'])[^\s:"']{0,80}|(?:[^\s:"'\\]|\\(?!["'])){0,80}):(?!//))(?(2)[^\n]+?(?=(?<!\\)\2|\n|$)|(?:(\\{0,3}["'])[^\n]+?(?=(?<!\\)\3|\n|$)|(?:[^\s"'|;&<>)\\]|\\[ &|;<>()]|\\(?!["'])|\\?["'](?=\w))+))""", re.I), r'\g<1>[redacted]', ['curl']))   # last: it could hide the env of env set
CALL = {'script': '', 'verb': '', 'who': None}   # the running verb (cli.run_verb sets it): every line carries script + verb
ALL = datetime.datetime(2000, 1, 1, tzinfo=datetime.timezone.utc)   # read_log since: every row (datetime.min overflows west of UTC)


# ---- named: a value after a secret name, whatever stands before or after the word in the name
NAMES = r'passw(?:or)?d?|passphrase|pwd|secret|token|credential|(?:api|access|private)[-_ ]?key'
_HINTS = ('passw', 'passph', 'pwd', 'secret', 'token', 'credential', 'key', 'auth')   # a text without one has no name
_NAME = _Rx(rf"""({NAMES}|auth)([\w-]{{0,40}})(?:(\\{{0,3}}["']?\]?[ \t]{{0,8}}(?::(?!:)|=(?![=~>]))(?:\*\*)?[ \t]{{0,8}})|[ \t]{{1,40}})""", re.I)
_LEAD = _Rx(r'[\w-]*')   # on the text before the name, reversed
_OPTION = _Rx(r'--?(?:[a-z][a-z-]*|[A-Z][a-z]+)?(?=[\s=]|$)')
_SCHEME = _Rx(r'(?:(?:bearer|basic|digest|token|negotiate|apikey)[ \t]+(?=[^\s-]))?', re.I)
_VALUE = _Rx(r"""(?:"(?:[^"\\]|\\.){0,4000}"|'[^']{0,4000}')+|(\\{1,3}["']).{0,4000}?\1|"""
                    r"""(?:[^\s"'\\&;,|]|\\(?!["'])|["'](?=\w)|[,|](?![\s,|"']|[\w.-]{1,40}["']?[=:]|$))+""", re.S)
_ABOUT = set('count usage used limit max min budget cap total size len length type kind mode method name names url uri endpoint host file files path paths '
             'dir folder store field fields param params rx regex pattern policy rule rules check checks status expiry expires at ttl ref stdin env var '
             'source provider scope scopes user error enabled required cost price rate table mask manager service mismatch sha findings scan'.split())   # such a name tells about a secret
_COUNTED = _Rx(r'(?:^|[-_])(?:max|min|input|output|in|out|total|cached?|read|write|creation|num|n|prompt|completion|per|avg|used|context)[-_]?$', re.I)
_NUMBER = _Rx(r'\W*\d[\d.,_]*(?:[kmb%]|tok\w*)?(?:[/+x>.-]+\d[\d.,_]*[kmb%]?)*\W*', re.I)
_NOTHING = _Rx(r'(?:true|false|none|null|nil|undefined)?[.,)\]}]*', re.I)
_STATE = _Rx(_NOTHING.pattern + r'|(?:ok|pass(?:ed)?|fail(?:ed|s)?|skip(?:ped)?|error|missing|yes|no|on|off|required|optional|done|checked|valid|invalid|'
                    r'expired|absent|present|needed|empty|hidden|masked|string|str|number|int|boolean|bool|include|omit|inherit|same-origin)[.,)\]}]*', re.I)
_PATH = _Rx(r'(?:[A-Za-z]:[\\/]|\.{1,2}[\\/]|~[\\/]).*|/[a-z][a-z0-9_.-]*(?:/[a-z0-9_.-]+)+', re.S)
_KINDS = _Rx(r'basic|bearer|digest|oauth\d?|jwt|ldap|key|password|token|login|plain|ntlm|saml|oidc|sspi|cli|gh|\d{3}', re.I)
_SWITCH = _Rx(r'--?(?:no|with|without|show|use|skip|has|is|need|check|reset|test|list|get|print|require)-', re.I)
_SHORT = _Rx(r'(?<=\s)(?:-p(?!(?:ort|rotocol|rint|arallel)(?:[^\w-]|$))[ \t]*|(-u[ \t]*|--?user[ \t=]+)(["\']?)([\w.@$\\\[][^\s:"\']*)(["\']?):)(?=[^\s<>|&;)])')
_SPACED = _Rx(r'\b(?:mongo|sshpass|(?:docker|podman)\s+login)', re.I)   # -p X with a space is a password
_URL = _Rx(r'(?:https?|wss?|s?ftps?|rediss?|postgres(?:ql)?|mysql|mariadb|mongodb|amqps?|mqtts?|nats|ldaps?|ssh|git|file|tcp|unix|s3)', re.I)
_LOGIN = _Rx(r'\b(?:mysql|mariadb|mongo|sshpass|(?:docker|podman)\s+login)', re.I)

_PLAIN = _Rx(rf"""({NAMES}|pass|pw)(\\{{0,3}}["']?[ \t]{{1,40}}=\[redacted\][ \t]{{1,8}}|(?:\\{{0,3}}["']|`|\*\*)?\]?[ \t]{{0,40}}(?:=>|[:=](?![=:>]))(?:\*\*)?[ \t]{{0,8}}|\\{{0,3}}["'][ \t]{{0,4}},(?:\r?\n|\\{{1,3}}n)?[ \t]{{0,40}}(?=\\{{0,3}}["'])|(?:`|\*\*)?[ \t]{{1,8}}(?:is:?[ \t]{{1,8}})?)(\\{{0,3}}["'`])?(?=[^\s"'`])""", re.I)   # pw: X, --pass X, password => X, password is X, ["--password","X"]; a rule before it hides the > of =>
_SPOKEN = ('password', 'passwd', 'passphrase', 'pw')   # password X, with no sign between: a token, a key and pwd stand before other words
_RUN = _Rx(r"""(?:[^\s"'`\\]|\\(?![nrt"'`])|\\?["'`](?=\w))+""")
_ORDINARY = _Rx(r'^\d+(?:[/.:x-]\d+)+$|^v\d+\.\d|^\d{4}-\d\d-\d\d(?:T|$)|^[0-9a-f]+$|^[^!@#$%^&*()+?=]*\.(?:[a-z]\w{0,4}|[A-Z]{1,5})$|^-[\w=/.:-]*$|^\.(?:[\w.-]*$|\.?[/\\])|^[\w.+-]+@[\w.-]+\.[a-z]{2,6}$')
_RESULT = _Rx(r'/|^[a-z_]+=|::|_should_|^[(<&|\[]|[,|].*[,|]|^(?:[A-Z]+[\W_]+)?[A-Z]+\d+[\W_]+\d+[\W_]')   # what stands after pass: in a test report
_REF = _Rx(r'^[a-z]{1,8}[-_!#]?\d+(?:-|$)|^[A-Za-z]{1,8}[-_]?\d+(?:-|$)')   # step2, T3-login, repo!123
_SIBLINGS = ('name', 'id', 'label', 'key', 'selector', 'field', 'element', 'placeholder')
_RECORD = _Rx(r"""(?:\bvalue|(?<=[:=])\[redacted\])\\{0,3}["']?\s{0,4}:\s{0,4}(\\{0,3}["'])(.{1,4000}?(?=(?<!\\)\1|\Z)|.{4000}[^"']*)""", re.I | re.S)
_LABEL = _Rx(rf"""\b(?:{'|'.join(_SIBLINGS)})\\{{0,3}}["']?\s{{0,4}}:\s{{0,4}}\\{{0,3}}["'](.{{1,120}}?)(?:\\{{0,3}}["'](?:\s|\\{{1,3}}[nrt]){{0,60}}(?=,|$)|(?<=[:=])(?=\[redacted\]|$))""", re.I | re.S)
_FIELD_WORD = re.compile(r'(?>\([^()]{0,40}\)|[\W_]|field|input|text ?box|box)+$', re.I)
_PASS = _Rx(r'(?:.*[\W_])?(?i:pass|pw)|.*[a-z](?:Pass|Pw)', re.S)


def _is_secret(lead, word, tail, sep, val):
    """True: val is a secret by its name (lead + word + tail); sep '' = an option with a space after it."""
    low, bare, colon = word.lower(), val.strip('\\"\''), ':' in sep
    if (_STATE if colon or low == 'auth' else _NOTHING).fullmatch(bare) or sep and _PATH.fullmatch(bare) or low == 'pwd' and lead.lower().endswith('old'):
        return False
    if colon and re.match(r'(?i)(?:test|should)[-_]', lead):   # a test name and its result
        return False
    many = tail[:1] in ('s', 'S') and not tail[1:2].islower()
    rest = tail[1:] if many else tail
    if rest[:1].isalpha() and rest[:1].isupper() == word[-1].isupper() and not re.match(r'(?i)(?:key|value|hash|text|base)|orization$', rest):
        return False   # the word goes on: author, tokenizer, secretary
    last = (re.findall(r'[A-Z]?[a-z]+|[A-Z]+', rest) or [''])[-1].lower()
    if last in _ABOUT or (many or low == 'token' and (_COUNTED.search(lead) or last in ('in', 'out', 'left', 'saved', 'cached'))) and len(bare) < 40 and _NUMBER.fullmatch(bare):
        return False
    if low == 'auth':
        if last not in ('', 'orization', 'key', 'pass', 'header', 'data', 'code', 'value', 'string', 'hash') or _KINDS.fullmatch(bare):
            return False
        return not colon or val != bare or len(bare) > 7 and bool(re.search(r'[\d:]', bare))   # auth: see the list
    if many and (colon or low == 'token' and not lead and word.islower()) and val == bare:   # secrets: see the list, tokens: {n}
        return len(bare) > 7 and bool(re.search(r'\d', bare) and re.search(r'(?i)[a-z]', bare)) if low == 'token' else not re.fullmatch(r'[A-Za-z-]+[.,)]?', bare)
    return True


def _named(v):
    """The values after secret names -> [redacted], the names kept. Each name is looked at once, in a bounded window."""
    out, at, pos = [], 0, 0
    while m := _NAME.search(v, pos):
        pos, start = m.end(1), m.end()
        word, tail, sep = m.group(1), m.group(2), m.group(3) or ''
        lead = _LEAD.match(v[max(0, m.start() - 120):m.start()][::-1]).group()[::-1]
        if not sep and (not lead.startswith('-') or _SWITCH.match(lead) or v[start:start + 1] in tuple('<>|&;)') or _OPTION.match(v, start)):
            continue
        if sep and (word.lower() != 'auth' or '=' in sep or tail.lower().startswith('orization')):
            start = _SCHEME.match(v, start).end()
        val = _VALUE.match(v, start, start + 512) or _VALUE.match(v, start)   # judged by its start: a long value is not read for each name in it
        if not val or start == m.end() and not _is_secret(lead, word, tail, sep, val.group()):
            continue
        if not sep and val.group() in ('flag', 'option', 'or', 'and', 'is'):
            continue
        val = _VALUE.match(v, start)
        out += v[at:start], '[redacted]'
        at = pos = val.end()
    return ''.join(out) + v[at:] if out else v


def _short(v):
    """mysql -pX, sshpass -p X, curl -u user:X: -p holds a password only for some programs."""
    out, at, seen, login, spaced = [], 0, 0, False, False
    for m in _SHORT.finditer(v):
        *cut, part = re.split(r'[|;&\n]', v[seen:m.start()])
        login, spaced, seen = bool(_LOGIN.search(part)) or login and not cut, bool(_SPACED.search(part)) or spaced and not cut, m.start()
        q, gap = m.group(2) and not m.group(4) and m.group(2), v[m.end() - 1] in ' \t'
        val = q and re.compile(rf'[^{q}\n]+(?={q})').match(v, m.end()) or _VALUE.match(v, m.end())
        if m.start() < at or not val:
            continue
        if m.group(1):
            if m.group(3).isdigit() and re.fullmatch(r'\d{1,5}', val.group()) or len(m.group(3)) == 1 and val.group()[0] in '/\\' or val.group().startswith('//') and _URL.fullmatch(m.group(3)):   # uid:gid, D:/x, a url
                continue
        elif not (login and (spaced or not gap or v[m.end()] in '"\'')) or gap and v[m.end()] in '-/\\' or re.fullmatch(r'\d+:\d+(?:/\w+)?', val.group()):
            continue
        out += v[at:m.end()], '[redacted]'
        at = val.end()
    return ''.join(out) + v[at:] if out else v


def _looks(val, named=True):
    """True: val can be a password. named: a sure name stands before it, so all but a word, number, id, path, date, size, version, file
    or variable counts; else (pass: X, password X) it is judged by its shape too."""
    end = val[len(val.rstrip('.:?!=')):]
    val = val.rstrip('.:?!=')
    lower, upper, digit = (bool(re.search(p, val)) for p in ('[a-z]', '[A-Z]', r'\d'))
    sign = bool(re.search(r'[!@#$%^&*]', val)) or '!' in end and digit
    bang = '!' in end and digit
    if len(val) < 6 or val[0] == '/' or val[0] in '$%~#' and not (bang or re.match(r'.[^({]*[!@#^&*]', val)) or len(val.split()) > (4 if named else 1) or _PATH.fullmatch(val) or not bang and _ORDINARY.search(val):
        return False
    if named:
        return (lower or upper) and (digit or sign)
    return lower + upper + digit + sign > 2 and not _RESULT.search(val) and ('!' in end or not _REF.search(val))


_ESCAPE = _Rx(r'\\(?:[nrt]|u[0-9a-fA-F]{4})|\[\d[\d;]{0,12}m')   # JSON's \n and \u0027, a colour code


def _opt(v, at):
    """The name's start before at; in JSON text the n of an escaped line end is not part of it."""
    return _LEAD.match(_ESCAPE.split(v[max(0, at - 40):at])[-1][::-1]).group()[::-1]


def _plain(v):
    """A password after a short name (pw, pass), an arrow, in a sentence or in a list's text. Runs after all other rules, on their output: it only hides more."""
    out, at, pos = [], 0, 0
    while m := _PLAIN.search(v, pos):
        pos, (word, sep, quote) = m.end(1), m.groups()
        lead, low, said = _opt(v, m.start()), word.lower(), sep.strip(' \t"\'\\]`*')
        option = lead[:1] == '-'
        if lead[-1:].isalnum() and not (lead[-1].islower() and word[0].isupper()) or option and _SWITCH.match(lead):   # bypass
            continue
        if said == ',' and not option or said in (':', '=') and low not in ('pass', 'pw') or not said and not option and (lead or low not in _SPOKEN):   # _named has judged it; a case id and PASS X
            continue
        if said == ':' and v[max(0, m.start() - 4):m.start()] == '--- ':   # go test: --- PASS: TestX
            continue
        rx = re.compile(rf'[^\n]*?(?=(?<!\\){re.escape(quote)}|\n|$)') if quote else _RUN
        val = rx.match(v, m.end(), m.end() + 256)   # judged by its start
        if val and _looks(val.group(), option or bool(said) and (bool(quote) or low != 'pass')):
            out += v[at:val.start()], '[redacted]'
            at = pos = rx.match(v, m.end()).end()
    return ''.join(out) + v[at:] if out else v


def _of_record(names, x):
    """True: a form record's name (or its id, label ...) says that its value x is a secret."""
    if _STATE.fullmatch(x):
        return False
    names = [_FIELD_WORD.sub('', n[:200]) for n in names]
    x = x.lstrip(' \t\r\n<>;&|,"\'\\`~=')[:500] or 'x'   # a value _named reads whatever sign it starts with
    x = re.sub('[&;|]', 'x', x)
    return any(_PASS.fullmatch(n) and not re.fullmatch(r'\d{1,4}%?(?:\s?(?:/|of)\s?\d{1,4})?', x) or _named(f'{n}={x}') != f'{n}={_named(x)}' for n in names)


def _records(v):
    """{"name": "password", "value": X} as text, in any order."""
    out, at = [], 0
    for m in _RECORD.finditer(v):
        before, after = v[max(0, m.start() - 400):m.start()], v[m.end():m.end() + 400]
        before, after = (re.sub(r'\{[^{}]*\}', '', x) for x in (before, after))   # an object inside the record
        near = before[before.rfind('{') + 1:], after.split('}')[0]
        if _of_record((n for part in near for n in _LABEL.findall(part)), m.group(2)):
            out += v[at:m.start(2)], '[redacted]'
            at = m.end(2)
    return ''.join(out) + v[at:] if out else v


def _rules(rules, v, low, mail):
    for rx, r, need in rules:
        if mail or 'redacted' in r:
            for n in need:   # no any(): most lines have no word, a generator each doubled the time
                if n in low:
                    v = rx.sub(r, v)
                    break
    return v


def _text(v, mail=True):
    """A string through every rule; a rule runs only on a text with a word it needs (most lines have none: a fast search)."""
    low = v.lower()
    v = _rules(_MASKS, v, low, mail)
    for n in _HINTS:
        if n in low:
            v = _named(v)
            break
    v = _rules(_LATE, _short(v) if '-p' in v or '-u' in v else v, low, mail)
    if 'value' in low:
        v = _records(v)
    for n in ('pass', 'pw', *_HINTS):
        if n in low:
            return _plain(v)
    return v


@functools.lru_cache(4096)
def _key(k):
    return bool(re.search(LOG['secretKey'], k)), any(n in k.lower() for n in _HINTS)


def _hidden(k, x):
    secret, hint = _key(k)
    return secret or isinstance(x, str) and bool(_PASS.fullmatch(k) and _looks(x) or hint and not _STATE.fullmatch(x) and _named(f'{k}={x}') != f'{k}=' + _named(x))


def _record(o):
    """{'name': 'password', 'value': X}: the value hidden."""
    at = next((k for k in ('value', 'Value') if isinstance(o.get(k), (str, int))), None)
    if at is None or not _of_record((x for k, x in o.items() if isinstance(x, str) and str(k).lower() in _SIBLINGS), str(o[at])):
        return o
    return {**o, at: '[redacted]'}


def _items(v, each):
    """A list through each; the item after a secret option (['--password', X]) is hidden."""
    env, bare = 'env' in v and 'set' in v, lambda x: x.lstrip('<>|&;) \t\r\n')
    return ['[redacted]' if isinstance(o, str) and isinstance(x, str) and x[:1] != '-' and re.fullmatch(r'--?[\w-]+', o)
            and (env and re.fullmatch(r'(?i)--?v(?:al?|alue?)?', o) or _PASS.fullmatch(o) and not _SWITCH.match(o) and _looks(x) or _named(f'{o} {bare(x)}') != f'{o} {_named(bare(x))}') else each(x) for o, x in zip([None, *v], v)]


# ---- mask, redact: the kit's one mask, for log lines and for kept evidence
def mask(v, d=0):
    """Recursively redact secret-named dict keys and apply mask regexes to strings up to depth 5."""
    if isinstance(v, str):
        return _text(v)
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, dict) and d < 5:
        return {str(k): '[redacted]' if _hidden(str(k), x) else mask(x, d + 1) for k, x in _record(v).items()}
    if isinstance(v, (list, tuple)) and d < 5:
        return _items(v, lambda x: mask(x, d + 1))
    return mask(str(v))


def redact(v):
    """Evidence kept readable: values under secret-named keys and secret-shaped text -> [redacted]; emails, empty values and
    numbers stay (mask, for log lines, hides emails and every value of such a key)."""
    if isinstance(v, dict):
        return {k: '[redacted]' if x not in (None, '') and _hidden(str(k), x) else redact(x) for k, x in _record(v).items()}
    if isinstance(v, list):
        return _items(v, redact)
    return _text(v, mail=False) if isinstance(v, str) else v


# ---- log lines: the file of a stream, who wrote, append, read
def log_file(stream, day=None, create=False):
    """Return path to durable log stream file or `<audit>/<yyyy-MM-dd>/<stream>.jsonl`."""
    if stream not in LOG['streams']:
        raise KeyError(f'kitlog: unknown stream {stream!r} (kit.example.json _paths.log.streams)')
    if stream in MAP['durable']:
        return kit_path(stream, create, kit=main_clone() if stream == 'params-changes' else None)   # one log per machine: settings reads the live clone's
    p = osp.join(kit_path('audit'), (day or datetime.date.today()).isoformat(), stream + '.jsonl')
    if create:
        os.makedirs(osp.dirname(p), exist_ok=True)
    return p


def claim_holds(claim, folder):
    """True: folder is at or in the claimed worktree. A relative claim holds nothing (it would be read against this caller's cwd), nor does the
    main checkout or a folder above it: every agent's shell starts there."""
    if not osp.isabs(str(claim or '')) or not folder:
        return False
    c, d, main = (osp.normcase(osp.abspath(str(x))).rstrip('\\/') + os.sep for x in (claim, folder, main_clone()))
    return d.startswith(c) and not main.startswith(c)


def who(named=None):
    """Resolve caller {run, agent, task} metadata from verb flags, board session entry, or KIT_* env vars."""
    n = {str(k).lower(): v for k, v in (named or {}).items()}
    w = {'run': str(n.get('run') or ''), 'agent': str(n.get('agent') or ''), 'task': str(n.get('task') or '')}
    bd, b = kit_path('board'), None
    if n.get('session'):
        try:
            with open(osp.join(bd, f"{n['session']}.json"), encoding='utf-8-sig') as fh:
                b = json.load(fh)
        except (OSError, ValueError):
            b = None
    d = str(n.get('dir') or n.get('worktree') or '')
    if not b and not w['agent'] and d and osp.isdir(bd):
        for name in os.listdir(bd):
            p = osp.join(bd, name)
            if not name.endswith('.json'):
                continue
            try:
                if time.time() - osp.getmtime(p) > 86400:
                    continue
                with open(p, encoding='utf-8-sig') as fh:
                    e = json.load(fh)
            except (OSError, ValueError):
                continue
            if e.get('status') != 'left' and any(claim_holds(x, d) for x in e.get('worktrees') or []):
                b = e
                break
    if b:
        w['agent'] = w['agent'] or str(b.get('agent') or '')
        w['run'] = w['run'] or str(b.get('run') or '')
    w['agent'] = w['agent'] or os.environ.get('KIT_AGENT', '')
    w['run'] = w['run'] or os.environ.get('KIT_RUN', '')
    return w


def write_log(stream, event='', fields=None, who_=None):
    """{at, run?, agent?, task?, script, verb, event?, **fields} compact, appended (retried); never raises."""
    try:
        f = mask(fields) if isinstance(fields, dict) else {'data': mask(fields)} if fields else {}   # never a lost line
        w = who_ or CALL.get('who') or who()
        o = {'at': f.get('at') or kit_stamp()}
        o.update({k: w[k] for k in ('run', 'agent', 'task') if w.get(k)})
        o.update(script=CALL.get('script', ''), verb=CALL.get('verb', ''))
        if event:
            o['event'] = event
        o.update(f)
        from .jsonio import compact
        line = (compact(o) + '\n').encode('utf-8')
        append_line(log_file(stream, create=True), line)
    except Exception:
        pass


_K32 = []


def _append_nt(p, data):
    """Windows: a handle with append-only access, so the OS puts each write at the end in one step."""
    import ctypes
    from ctypes import wintypes as wt
    if os.name == 'nt' and not _K32:   # other OSes: append_line's O_APPEND branch
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
        k.CreateFileW.restype = wt.HANDLE
        k.WriteFile.argtypes = [wt.HANDLE, ctypes.c_char_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
        k.CloseHandle.argtypes = [wt.HANDLE]
        _K32.append(k)
    k = _K32[0]
    h = k.CreateFileW(p, 0x4, 0x7, None, 4, 0x80, None)   # FILE_APPEND_DATA, share read / write / delete, OPEN_ALWAYS, normal
    if h is None or h == ctypes.c_void_p(-1).value:
        raise PermissionError(ctypes.get_last_error(), 'append open failed', p)
    try:
        n = wt.DWORD()
        if not k.WriteFile(h, data, len(data), ctypes.byref(n), None) or n.value != len(data):
            raise OSError(ctypes.get_last_error(), 'append write failed', p)
    finally:
        k.CloseHandle(h)


def append_line(p, data, tries=40):
    """Append one encoded line whole: concurrent writers never tear it (the C runtime's O_APPEND seeks, then writes: two writers at once
    overwrote each other's line ends, calls.jsonl 2026-12-10); a sharing clash is retried."""
    for i in range(tries):
        try:
            if os.name == 'nt':
                return _append_nt(p, data)
            with open(p, 'ab', buffering=0) as fh:   # POSIX O_APPEND: one write lands whole
                fh.write(data)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.025)


def read_log(streams=None, since=None):
    """List of dicts with 'stream' added, at >= since (a time, or the last n hours; default 24; ALL: every row); bad lines skipped."""
    from .jsonio import read_jsonl
    if not isinstance(since, datetime.datetime):
        since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=since or 24)
    if since.tzinfo is None:
        since = since.astimezone()
    out = []
    for s in streams or LOG['streams']:
        if s in MAP['durable']:
            files = [log_file(s)]
        else:
            ad = kit_path('audit')
            day = since.astimezone().date().isoformat()
            files = [osp.join(ad, x, s + '.jsonl') for x in sorted(os.listdir(ad)) if x >= day] if osp.isdir(ad) else []
        for f in files:
            for o in read_jsonl(f, since=since):
                o['stream'] = s
                out.append(o)
    return out   # a list: a caller's len() or [-1] works
