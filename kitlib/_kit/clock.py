"""Time (_kit.clock): the one clock (now, KIT_NOW), parser, stored stamps, -Since text, ages and .NET ticks.
Aware local datetimes; naive=True gives the naive local form (the legacy scripts' [datetime]) for callers that compare naive values.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).

Sections: L16-46 parse · L49-52 now · L55-64 stamp · L67-69 stored · L72-75 epoch · L78-81 minutes_since · L84-96 since ·
  L99-108 net_ticks"""
import datetime as dt
import os, re

UTC = dt.timezone.utc
MIN = dt.datetime.min.replace(tzinfo=UTC)   # the sort key of a missing time: compares with every parse() result
EPOCH_TICKS = 621355968000000000   # .NET ticks at 1970-01-01 UTC
_FORMS = ('%m/%d/%Y %H:%M:%S', '%m/%d/%Y %I:%M:%S %p', '%Y-%m-%d %H:%M')   # ps1 culture text, display stamps


def parse(v, naive=False):
    """A stored stamp, ISO text ('Z', 7-digit .NET fraction), ps1 culture text or datetime -> aware datetime (naive input = local);
    None when empty or unparsable. naive: the local time without tzinfo."""
    if v is None or v == '':
        return None
    if isinstance(v, dt.datetime):
        t = v
    else:
        s = re.sub(r'(\.\d{6})\d+', r'\1', str(v).strip().replace('Z', '+00:00'))
        if not s:
            return None
        try:
            t = dt.datetime.fromisoformat(s)
        except ValueError:
            t = None
            for f in _FORMS:
                try:
                    t = dt.datetime.strptime(s, f)
                    break
                except ValueError:
                    pass
            if t is None:
                return None
    if t.tzinfo is None:
        if naive:
            return t   # already local: no round trip (Windows astimezone() raises OSError before 1970)
        try:
            t = t.astimezone()
        except (OSError, OverflowError):
            t = t.replace(tzinfo=dt.datetime.now().astimezone().tzinfo)
    return t.astimezone().replace(tzinfo=None) if naive else t


def now(naive=False):
    """Return current time from KIT_NOW (test clock override) or local clock, aware (or naive if naive=True)."""
    t = parse(os.environ.get('KIT_NOW')) or dt.datetime.now().astimezone()
    return t.astimezone().replace(tzinfo=None) if naive else t


def stamp(kind='stored', t=None):
    """A time (datetime or epoch seconds; default now()) as the stored stamp (UTC ISO ms 'Z'), a UTC file stamp, a UTC day stamp, or
    local 'YYYY-MM-DD HH:MM'."""
    t = dt.datetime.fromtimestamp(t, UTC) if isinstance(t, (int, float)) and not isinstance(t, bool) else t or now()
    if t.tzinfo is None:
        t = t.astimezone()
    u = t.astimezone(UTC)
    if kind == 'stored':
        return u.strftime('%Y-%m-%dT%H:%M:%S.') + f'{u.microsecond // 1000:03d}Z'
    return {'file': u.strftime('%Y%m%d-%H%M%S'), 'day': u.strftime('%Y%m%d'), 'display': t.astimezone().strftime('%Y-%m-%d %H:%M')}[kind]


def stored(t=None):
    """A time (datetime or epoch seconds; default now()) as the stored stamp: UTC ISO with ms and 'Z'."""
    return stamp('stored', t)


def epoch(s):
    """A stored stamp (ISO, Z or offset) -> epoch seconds; 0.0 when unreadable."""
    t = parse(s)
    return t.timestamp() if t else 0.0


def minutes_since(v, at=None, missing=None):
    """Minutes from v to at (default now); missing (None, or inf for 'treat as very old') when v is empty or unparsable."""
    t = parse(v)
    return missing if t is None else ((at or now()) - t).total_seconds() / 60


def since(text, at=None):
    """-Since text -> aware cutoff: '<n>' days, '<n>m' / '<n>h' / '<n>d' back from at (default now()), else a date or time;
    '' -> None; anything else raises ValueError (the verb exits 2)."""
    s = str(text or '').strip()
    if not s:
        return None
    m = re.fullmatch(r'(\d{1,5})([mhd]?)', s)   # 8 digits: a compact date
    if m:
        return (at or now()) - dt.timedelta(minutes=int(m[1]) * {'m': 1, 'h': 60}.get(m[2], 1440))
    t = parse(s)
    if t is None:
        raise ValueError(f"-Since {s!r}: <n>m, <n>h, <n>d or a date")
    return t


def net_ticks(v):
    """A time (datetime, stamp text or epoch seconds) as .NET UTC ticks (100 ns since 0001-01-01); 0 when empty or unreadable."""
    try:
        t = dt.datetime.fromtimestamp(v, UTC) if isinstance(v, (int, float)) and not isinstance(v, bool) else parse(v)
        if t is None:
            return 0
        d = t.astimezone(UTC) - dt.datetime(1, 1, 1, tzinfo=UTC)
        return (d.days * 86400 + d.seconds) * 10 ** 7 + d.microseconds * 10
    except (ValueError, TypeError, OverflowError, OSError):
        return 0
