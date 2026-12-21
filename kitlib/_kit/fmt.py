"""Values as the legacy shell kit printed them: "$x" of a number or value, ConvertTo-Json (the legacy layout).
Flavours stay per caller until a golden run shows what the legacy script printed (0.1+0.2: digits=15 -> 0.3, repr -> 0.30000000000000004).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).

Sections: L10-21 ps_num · L24-26 num_text · L29-31 text_of · L34-44 value_text · L47-62 ps_str · L68-83 fmt_dt ·
  L86-101 json_str · L104-117 json_date · L120-146 json_text"""
import datetime, re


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


def fmt_dt(v):
    """[datetime] of a value ConvertFrom-Json parsed: 'Z' stays UTC (shown as UTC), an offset becomes naive local time."""
    if isinstance(v, datetime.datetime):
        return v
    m = _ISO.match(str(v or ''))
    if not m:
        try:
            return datetime.datetime.fromisoformat(str(v))
        except (TypeError, ValueError):
            return None
    t = datetime.datetime.fromisoformat(m.group(1) + (m.group(2) or '')[:7])
    if m.group(3) == 'Z':
        return t.replace(tzinfo=datetime.timezone.utc)
    if m.group(3):
        return datetime.datetime.fromisoformat(m.group(1) + (m.group(2) or '')[:7] + m.group(3)).astimezone().replace(tzinfo=None)
    return t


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
