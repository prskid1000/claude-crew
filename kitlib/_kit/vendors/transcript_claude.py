"""Transcript adapter 'claude' (Claude Code agent transcripts): root, last, first, agent-meta; registers itself
when adapters.load('transcript', 'claude') imports it. The tail reader is _kit/status.py transcript_tail.
Usage: imported by _kit.adapters.load (no CLI). Exit codes: none (library).

Sections: L14-36 _tool_what · L39-41 _root · L44-93 _last · L96-99 _text · L102-108 _first · L111-114 _meta"""
import contextlib, glob, itertools, os, re
import os.path as osp

from .. import adapters, jsonio
from ..markdown import s_
from ..status import _mtime, transcript_tail


def _tool_what(u):
    """What a tool call works on (board "Doing"): description, file tail, workflow / skill, search pattern, or masked command."""
    from ..log import mask
    i = u.get('input') or {}

    def pt(p):
        ps = [x for x in re.split(r'[\\/]', s_(p)) if x]
        return f"{ps[-1]} · {'/'.join(ps[:-1][-2:])}" if len(ps) > 1 else s_(p)
    nm = s_(u.get('name'))
    if s_(i.get('description')).strip():
        w = s_(i.get('description'))
    elif i.get('file_path') or i.get('notebook_path'):
        w = f"{nm} {pt(s_(i.get('file_path')) + s_(i.get('notebook_path')))}"
    elif i.get('scriptPath'):
        w = f"{nm} {osp.splitext(osp.basename(s_(i.get('scriptPath'))))[0]}"
    elif i.get('skill'):
        w = f"{nm} {i.get('skill')}"
    elif i.get('pattern'):
        w = f"{nm} {i.get('pattern')}" + (f" in {pt(i.get('path'))}" if i.get('path') else '')
    else:
        w = s_(i.get('command'))
    w = s_(mask(re.sub(r'\s+', ' ', w).strip()))
    return w[:159] + '…' if len(w) > 160 else w


def _root(a, verb):
    from ..config import conf
    return {'dir': os.environ.get('KIT_TRANSCRIPTS') or conf().claude_project_dir, 'filter': '*.jsonl'}


def _last(a, verb):
    from ..log import mask
    seen = {'n': 0}   # up to 3 older assistant records for its one-line text

    def each(o, s):
        if o.get('type') != 'assistant':
            if s['tool']:
                seen['n'] += 1
                return seen['n'] >= 3
            return False
        c = (o.get('message') or {}).get('content')
        c = c if isinstance(c, list) else [c]
        if not s['tool']:
            us = [x for x in c if isinstance(x, dict) and x.get('type') == 'tool_use']
            if not us:
                return False
            u = us[-1]
            s['tool'], s['what'] = s_(u.get('name')), _tool_what(u)
            txs = [x for x in c[:c.index(u) + 1] if isinstance(x, dict) and x.get('type') == 'text']
        else:
            txs = [x for x in c if isinstance(x, dict) and x.get('type') == 'text']
        tx = txs[-1] if txs else {}
        ln = next((x for x in re.split(r'\r?\n', s_(tx.get('text'))) if x.strip()), '').strip()
        if ln:
            ln = s_(mask(ln))
            s['say'] = ln[:159] + '…' if len(ln) > 160 else ln
            return True
        seen['n'] += 1
        return seen['n'] >= 3
    s = transcript_tail(a.get('file'), '"tool_use"|"type":"text"', each)
    if not s:
        return None
    m = re.search(r'"version":"([^"]+)"', s['raw'])
    if m:
        s['version'] = f'claude {m.group(1)}'
    end = ([x for x in re.split(r'\r?\n', s['raw']) if x.strip()] or [''])[-1]
    s['ended'] = bool((re.search(r'"role":"assistant"', end, re.I) and re.search(r'"stop_reason":"end_turn"', end, re.I)) or re.search(r'"toolEndsTurn":true', end, re.I))
    fin = _text(jsonio.loads_or_text(end)) if s['ended'] or '[Request interrupted by user' in end else ''
    s['killed'], s['waits'] = fin.startswith('[Request interrupted by user'), fin.startswith('WAITING:')   # stopped on purpose (TaskStop, Esc); its turn ended on a wait
    s['cut'] = '"isApiErrorMessage":true' in end   # died on a usage limit or an API error
    raw, outs = s['raw'], []
    for m in re.finditer(r'tasks(?:\\\\|/)\w+\.output', raw):   # scan back to the quote: a forward regex backtracks for seconds
        i = max(raw.rfind(ch, 0, m.start()) for ch in '"<> ') + 1
        outs.append(raw[i:m.end()].replace('\\\\', '\\'))
    s['outs'] = list(dict.fromkeys(outs))
    for o in s['outs']:
        t = _mtime(o) if osp.isfile(o) else None
        if t and s['at'] and t > s['at']:
            s['at'] = t
    return s


def _text(o):
    """The text of a user or assistant record."""
    c = ((o if isinstance(o, dict) else {}).get('message') or {}).get('content')
    return s_(c if isinstance(c, str) else '\n'.join(s_(x.get('text')) for x in c or [] if isinstance(x, dict) and x.get('type') == 'text')).strip()


def _first(a, verb):
    """The agent's prompt: the text of its first user record, '' unknown."""
    with contextlib.suppress(OSError), open(s_(a.get('file')), encoding='utf-8', errors='replace') as fh:
        for o in map(jsonio.loads_or_text, itertools.islice(fh, 5)):
            if isinstance(o, dict) and o.get('type') == 'user':
                return _text(o)
    return ''


def _meta(a, verb):
    from ..config import conf
    p = osp.join(glob.escape(os.environ['KIT_TRANSCRIPTS']), '*') if os.environ.get('KIT_TRANSCRIPTS') else osp.join(glob.escape(osp.dirname(conf().claude_project_dir)), '*', '*')
    return next(iter(glob.glob(osp.join(p, 'subagents', 'workflows', '*', f"agent-{a.get('id')}.meta.json"))), None)


adapters.register('transcript', 'claude', {'root': _root, 'last': _last, 'first': _first, 'agent-meta': _meta})
