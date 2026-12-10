"""Time (_kit.clock.now, parse, kit_stamp): canonical clock, parser, and timestamp formatter.
Aware local datetimes; naive=True gives the naive local form (the legacy scripts' [datetime]) for callers that compare naive values.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import datetime as dt
import os, re

from .paths import kit_stamp as stamp   # noqa: F401  (the one writer of stored times)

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
    t = t if t.tzinfo else t.astimezone()
    return t.astimezone().replace(tzinfo=None) if naive else t


def stored(t=None):
    """A time (default now) as the stored stamp: UTC ISO with ms and 'Z'."""
    return stamp('stored', t)


def epoch(s):
    """A stored stamp (ISO, Z or offset) -> epoch seconds; 0.0 when unreadable."""
    try:
        d = dt.datetime.fromisoformat(str(s).replace('Z', '+00:00'))
        return (d if d.tzinfo else d.astimezone()).timestamp()
    except ValueError:
        return 0.0


def now(naive=False):
    """Return current time from KIT_NOW (test clock override) or local clock, aware (or naive if naive=True)."""
    t = parse(os.environ.get('KIT_NOW')) or dt.datetime.now().astimezone()
    return t.astimezone().replace(tzinfo=None) if naive else t


def minutes_since(v, at=None):
    """Minutes from v to at (default now); None when v is empty or unparsable."""
    t = parse(v)
    return None if t is None else ((at or now()) - t).total_seconds() / 60
