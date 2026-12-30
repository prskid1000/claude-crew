"""Values as text and shapes: num_text, first_line, as_dict, as_list, tokens; "$x" as the legacy shell kit printed it, ConvertTo-Json (its layout).
Floats as text, two flavours: show_text '.15g' for display (0.1+0.2 -> 0.3), exact_text repr for values read back (0.30000000000000004).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).

Sections: L29-84 small values · L87-137 value text · L140-212 dates and JSON"""
import datetime, re

from . import clock

# the forms of a key that is one whatever word stands beside it; one list for the log mask, notes, private_files and precheck
KEYS = (   # (name, how it starts, the fewest characters that follow in a real one; 0: ordinary names start so too, hidden in a text but no finding)
    ('AWS key', r'(?:AKIA|ASIA)(?=[0-9A-Z]{12})', 16), ('GitHub token', r'gh[pousr]_', 36), ('GitHub token', r'github_pat_', 36),
    ('GitLab token', r'gl(?:agent|cbt|dt|ffct|ft|imt|oas|pat|ptt|rt|rtr|soat|wt)-|GR1348941', 20),
    ('Slack token', r'xox[a-z]-|xapp-', 10), ('webhook address', r'hooks\.slack\.com/(?:\w+/)+|discord(?:app)?\.com/api/webhooks/\d+/', 16),
    ('Atlassian token', r'AT(?:ATT|CTT|STT)3|ATBB(?=[A-Za-z0-9]{20})', 20), ('Google API key', r'AIza', 35), ('Google token', r'GOCSPX-|ya29\.|1//0(?=[\w-]{20})', 20),
    ('Stripe key', r'[sr]k_(?:live|test)_|whsec_', 16), ('npm token', r'npm_(?=[A-Za-z0-9]{20})', 36), ('New Relic key', r'NRAK-', 20),
    ('AI key', r'sk-(?:ant|proj|svcacct|admin|or-v1)-|sk-(?=[A-Za-z0-9]{40})', 20),
    ('SendGrid key', r'SG\.(?=[\w-]{16,}\.[\w-]{20})', 16),
    ('Twilio key', r'SK(?=[0-9a-f]{32}\b)', 32), ('Stripe client secret', r'(?:pi|seti)_[A-Za-z0-9]{10,40}_secret_', 16),
    ('ClickUp token', r'pk_\d+_(?=[0-9A-Z]{20})', 20), ('', r'sk-|pk_', 0))
KEY_HINTS = ('akia', 'asia', 'gh', 'github', 'gl', 'gr1348941', 'xox', 'xapp-', 'slack', 'discord', 'atatt', 'atctt', 'atstt', 'atbb', 'aiza', 'gocspx', 'ya29', '1//0', 'k_', 'k-', 'whsec', 'npm_', 'sg.', 'sk', '_secret_')   # a text without one of these, in lower case, has no key
KEY = rf"(?:\b|(?<=\\[nrt])|(?<=%[0-9A-Fa-f]{{2}})|(?<=\\u[0-9a-f]{{4}})|(?<=\[\dm)|(?<=\[\d\dm)|(?<=;\d\dm))(?:{'|'.join(s for _, s, _ in KEYS)})[\w-]{{8,}}(?:\.[\w-]+)*"   # after \n, %3D, \u003d and a colour code too
KEY_SURE = '|'.join(rf'\b(?:{s})[\w-]{{{n},}}' for _, s, n in KEYS if n)
_BLOCK = r'[A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?'
KEY_BLOCK = (rf'-----BEGIN {_BLOCK}(?:-----(?:(?=(?:\s|\\+[nr]|["\',+]){{0,20}}(?:[A-Za-z0-9+/=]{{16}}|[A-Z][\w-]{{1,30}}: ))(?s:.{{0,16000}}?)-----END {_BLOCK}-----'
                 r'''|(?:(?:\s|\\+[nr]|["',+]){0,20}[A-Za-z0-9+/=]{16,})*))?''')   # to its END line when key text follows; one cut short: as far as its lines go


# ---- small values: numbers, first lines, dicts, lists
def ps_num(x, text=False, digits=0):
    """A number as the legacy kit printed it, 90 not 90.0. Value form (text=False): int when integral, else float, a non-number as
    given. Text form: None '', bool 'True', a number str(int) or repr (digits > 0: '{:.<digits>g}'), else str(x)."""
    if text and (x is None or isinstance(x, bool)):
        return '' if x is None else str(x)
    try:
        f = float(x)
    except (TypeError, ValueError):
        return str(x) if text else x
    if not text:
        return int(f) if f.is_integer() else f
    return str(int(f)) if f.is_integer() else (f'{f:.{digits}g}' if digits else repr(f))


def num_text(v):
    """A number as text (12, not 12.0); anything else str(v)."""
    return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)


def text_of(v):
    """A value as text: None '', else str(v) (True 'True', 2.0 '2.0')."""
    return '' if v is None else str(v)


def first_line(v):
    """The first line of a value's text (an exception's message head); None ''."""
    return '' if v is None else str(v).partition('\n')[0].rstrip('\r')


def as_dict(v):
    """A value as a dict: a dict as it is, anything else {} (a JSON field read before .get)."""
    return v if isinstance(v, dict) else {}


def as_list(v, drop_empty=False):
    """A value as a list: None [], a list as it is, a tuple or set as a list, any other value [value] (a field that is one item or
    many). drop_empty: a new list without falsy items (an empty dict stays: it is a value)."""
    v = [] if v is None else v if isinstance(v, list) else list(v) if isinstance(v, (tuple, set)) else [v]
    return [x for x in v if x or isinstance(x, dict)] if drop_empty else v


def names(v, cap=6, what='area(s)'):
    """A short list as 'a,b'; over cap names only their count: '31 area(s)'."""
    return ','.join(v) if len(v) <= cap else f'{len(v)} {what}'


def lower_median(v):
    """The lower median of numbers (the middle one, the lower of the two middles); None when empty."""
    s = sorted(v)
    return s[(len(s) - 1) // 2] if s else None


def tokens(text):
    """Token estimate of a text: (UTF-8 bytes + 3) // 4, rounded up (the budget's unit)."""
    return (len(str(text or '').encode('utf-8')) + 3) // 4


# ---- value text: any value for display or read back
def value_text(v):
    """A value as text: None '', True 'True', 2.0 '2' (no exponent bound, unlike ps_str), a list or tuple space-joined."""
    if v is None:
        return ''
    if isinstance(v, bool):
        return 'True' if v else 'False'
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else str(v)
    if isinstance(v, (list, tuple)):
        return ' '.join(value_text(x) for x in v)
    return str(v)


def show_text(v, exp='e', float_text=lambda f: format(f, '.15g')):
    """A value for display: a float '.15g' (0.1+0.2 -> 0.3, 7.0 -> 7); None '', True 'True', a list or tuple space-joined; exp: the exponent letter."""
    if v is None:
        return ''
    if isinstance(v, bool):
        return 'True' if v else 'False'
    if isinstance(v, float):
        return float_text(v).replace('e', exp)
    if isinstance(v, (list, tuple)):
        return ' '.join(show_text(x, exp, float_text) for x in v)
    return str(v)


def exact_text(v, exp='e'):
    """A value read back: a float repr (0.30000000000000004), integral below 1e15 as int (7.0 -> 7); else as show_text."""
    return show_text(v, exp, lambda f: str(int(f)) if f.is_integer() and abs(f) < 1e15 else repr(f))


def ps_str(v):
    """"$v" as the legacy kit printed it: None '', True 'True', 3.0 '3', NaN, 1E+20 exponents, a list space-joined."""
    if v is None:
        return ''
    if isinstance(v, bool):
        return 'True' if v else 'False'
    if isinstance(v, float):
        if v != v:
            return 'NaN'
        if v.is_integer() and abs(v) < 1e15:
            return str(int(v))
        r = repr(v)
        return re.sub(r'e([+-])0*(\d+)', lambda m: f'E{m.group(1)}{m.group(2).zfill(2)}', r) if 'e' in r else r
    if isinstance(v, (list, tuple)):
        return ' '.join(ps_str(x) for x in v)
    return str(v)


_ISO = re.compile(r'^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)?$')


# ---- dates and JSON: the legacy layout
def fmt_dt(v):
    """[datetime] of a value ConvertFrom-Json parsed: 'Z' stays UTC (shown as UTC), an offset becomes naive local time, no zone stays naive."""
    if isinstance(v, datetime.datetime):
        return v
    m = _ISO.match(str(v or ''))
    if m and m.group(3) == 'Z':
        t = clock.parse(v)
        return t and t.astimezone(datetime.timezone.utc)
    return clock.parse(v, naive=True)


def json_str(s):
    """A JSON string literal as ConvertTo-Json escapes it (\\u0085, \\u2028, \\u2029 escaped; other non-ASCII kept)."""
    out = []
    for ch in s:
        o = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == '\\':
            out.append('\\\\')
        elif ch in '\b\t\n\f\r':
            out.append({'\b': '\\b', '\t': '\\t', '\n': '\\n', '\f': '\\f', '\r': '\\r'}[ch])
        elif o < 0x20 or ch in '\u0085\u2028\u2029':
            out.append('\\u%04x' % o)
        else:
            out.append(ch)
    return '"' + ''.join(out) + '"'


def json_date(s):
    """A date string as ConvertTo-Json writes the DateTime ConvertFrom-Json made of it (yyyy-MM-ddTHH:mm:ss.FFFFFFFK)."""
    m = _ISO.match(s)
    if not m:
        return s
    t = fmt_dt(s)
    fr = (t.strftime('%f') + '0').rstrip('0')
    body = t.strftime('%Y-%m-%dT%H:%M:%S') + ('.' + fr if fr else '')
    if m.group(3) == 'Z':
        return body + 'Z'
    if m.group(3):
        off = t.astimezone().strftime('%z')
        return body + off[:3] + ':' + off[3:]
    return body


def json_text(v, compress=False, lvl=0):
    """ConvertTo-Json (the legacy Newtonsoft layout: 2-space indent, '"k": v', [] and {} empty, doubles with .0)."""
    if v is None:
        return 'null'
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v != v or v in (float('inf'), float('-inf')):   # bare nan / inf is invalid JSON
            return 'null'
        r = repr(v).replace('e', 'E')
        return r if ('.' in r or 'E' in r) else r + '.0'
    if isinstance(v, str):
        return json_str(json_date(v))
    if isinstance(v, (datetime.datetime, datetime.date)):
        return json_str(v.isoformat())
    pad, end, sep, nl = ('', '', ':', '') if compress else ('  ' * (lvl + 1), '  ' * lvl, ': ', '\n')
    if isinstance(v, dict):
        if not v:
            return '{}'
        return '{' + nl + (',' + nl).join(f'{pad}{json_str(str(k))}{sep}{json_text(x, compress, lvl + 1)}' for k, x in v.items()) + nl + end + '}'
    if isinstance(v, (list, tuple, set)):
        if not v:
            return '[]'
        return '[' + nl + (',' + nl).join(pad + json_text(x, compress, lvl + 1) for x in v) + nl + end + ']'
    return json_str(str(v))
