"""Transcript adapter 'claude' (Claude Code agent transcripts): root, last, first, feed, thinks, agent-meta; registers itself
when adapters.load('transcript', 'claude') imports it. The tail reader is _kit/status.py transcript_tail.
Usage: imported by _kit.adapters.load (no CLI). Exit codes: none (library).

Sections: L15-37 _tool_what · L40-42 _root · L45-60 _open_calls · L63-113 _last · L116-119 _text · L122-128 _first ·
  L137-144 _slot · L147-152 _through · L155-200 _feed_line · L203-236 _feed · L239-245 _thinks · L248-251 _meta"""
import contextlib, glob, itertools, os, re
import os.path as osp

from .. import adapters, clock, jsonio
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


def _open_calls(raw):
    """[[tool, start time]] of the newest assistant message's calls that no result answers yet."""
    done, out, mid = set(), [], None
    for ln in reversed(raw.split('\n')):
        if '"tool_result"' in ln:
            done |= set(re.findall(r'"tool_use_id":\s*"([^"]+)"', ln))
            continue
        o = jsonio.loads_or_text(ln) if '"assistant"' in ln else None
        m = o.get('message') if isinstance(o, dict) and o.get('type') == 'assistant' else None
        if not isinstance(m, dict):
            continue
        if mid is not None and m.get('id') != mid:
            break
        mid = m.get('id') or ''
        out += [[s_(x.get('name')), s_(o.get('timestamp'))] for x in m.get('content') or [] if isinstance(x, dict) and x.get('type') == 'tool_use' and x.get('id') not in done]
    return out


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
    s['calls'] = _open_calls(raw)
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


FEED_FIRST = (256 * 1024, 2 * 1024 * 1024)   # bytes of the end read at the first call; more only when they hold no words
FEED_NEXT = 16 * 1024 * 1024   # a later call reads all that is new, one big record too, up to this
FEED_KEEP = 40
FEED_SLOTS = 13   # time slots kept


def _slot(st, t, n=0, bad=0):
    """The time slot of epoch t: {n (steps), bad (failed ones), at, end (epoch s), step, said (its last words, raw)}; the oldest leave."""
    k = int(t // st['slot'])
    x = st['acts'].setdefault(k, {'n': 0, 'bad': 0, 'at': t, 'end': t, 'step': '', 'said': ''})
    x.update(n=x['n'] + n, bad=x['bad'] + bad, at=min(x['at'], t), end=max(x['end'], t))
    for old in sorted(st['acts'])[:-FEED_SLOTS]:
        del st['acts'][old]
    return x


def _through(st, since, t, step):
    """A call that ran from since to t was work in each slot it touched, with the step's words where the slot has none."""
    for k in range(max(int(since // st['slot']), int(t // st['slot']) - FEED_SLOTS + 1), int(t // st['slot']) + 1):
        x = _slot(st, max(since, k * st['slot']))
        x['end'] = max(x['end'], min(t, (k + 1) * st['slot'] - 1))
        x['step'] = x['step'] or step


def _feed_line(st, o):
    m = o.get('message') or {}
    if o.get('type') not in ('user', 'assistant') or not isinstance(m, dict):
        return
    c, at = m.get('content'), s_(o.get('timestamp'))
    c = c if isinstance(c, list) else [{'type': 'text', 'text': s_(c)}]
    st.update(at=at or st['at'], end=None)   # any later record: it goes on
    t = clock.parse(at) if st['slot'] and at else None
    t = t.timestamp() if t else 0
    if t:
        st['from'] = st['from'] or t
        _slot(st, t)
    if o['type'] == 'user':
        for b in c:
            if isinstance(b, dict) and b.get('type') == 'tool_result':
                i = s_(b.get('tool_use_id'))
                since, step = st['tools'].pop(i, None), st['calls'].pop(i, '')
                since = clock.parse(since) if since and t else None
                if since:
                    _through(st, since.timestamp(), t, step)
                if t and b.get('is_error'):
                    _slot(st, t, bad=1)
        if o.get('toolEndsTurn') or '[Request interrupted by user' in _text(o):
            st['end'] = {'at': at, 'text': st['said'] if o.get('toolEndsTurn') else '', 'killed': not o.get('toolEndsTurn')}
        return
    for b in c:
        if not isinstance(b, dict):
            continue
        kind = {'thinking': 'thought', 'text': 'text', 'tool_use': 'step'}.get(b.get('type'))
        i = b.get('input') if isinstance(b.get('input'), dict) else {}
        words = s_(b.get('thinking') if kind == 'thought' else b.get('text') if kind == 'text' else i.get('description')).strip()
        if kind == 'step':
            st['tools'][s_(b.get('id'))] = at
            st['calls'][s_(b.get('id'))] = words
            if t:
                _slot(st, t, n=1)
            if b.get('name') == 'StructuredOutput':
                st['said'] = jsonio.compact(i)
        if kind and words:
            st['items'][kind] = [*st['items'].get(kind, []), {'at': at, 'text': words}][-FEED_KEEP:]
            if t:
                _slot(st, t)['step' if kind == 'step' else 'said'] = words
    if m.get('stop_reason') == 'end_turn' or o.get('isApiErrorMessage'):
        st['tools'].clear()
        st['calls'].clear()
        st['end'] = {'at': at, 'text': _text(o), 'killed': bool(o.get('isApiErrorMessage'))}


def _feed(a, verb):
    """What a transcript says since the last call, only its new bytes read: a['state'] ({} at first, kept by the caller) gets items
    {thought, text, step: [{at, text}]}, tools {id of a call still running: since}, at (the last record), end {at, text, killed} | None.
    a['slot'] (seconds) counts the work per time slot too: acts {slot number: _slot}, from (the first record read), whole (read from its start)."""
    f, st = s_(a.get('file')), a['state']
    size = osp.getsize(f)
    if not st or size < st['pos']:
        st.clear()
        st.update(pos=0, items={}, tools={}, calls={}, at='', end=None, said='', slot=a.get('slot') or 0, acts={}, whole=True)
        st['from'] = 0
    if size == st['pos']:
        return st
    first = not st['pos']
    for back in FEED_FIRST if first else (FEED_NEXT,):
        pos = max(st['pos'], size - back)
        if pos > st['pos'] and not first:   # a gap: the results of open calls may be in it
            st['tools'].clear()
            st['calls'].clear()
        if first:   # a second, longer look counts from the start
            st.update(acts={}, whole=pos == 0)
            st['from'] = 0
        with open(f, 'rb') as fh:
            fh.seek(pos)
            raw = fh.read(size - pos)
        cut = raw.rfind(b'\n') + 1   # a line still being written waits for the next call
        lines = raw[:cut].split(b'\n')
        for ln in lines[1:] if pos > st['pos'] else lines:
            o = jsonio.loads_or_text(ln.decode('utf-8', 'replace'))
            if isinstance(o, dict):
                _feed_line(st, o)
        if st['pos'] or st['items'] or pos == 0:
            break
    st['pos'] = pos + cut
    return st


def _thinks(a, verb):
    """True / False: Claude Code stores the words of a thought (showThinkingSummaries; the kit's local settings win)."""
    from ..paths import KIT_DIR
    on = False
    for f in (osp.expanduser('~/.claude/settings.json'), osp.join(KIT_DIR, 'settings.json'), osp.join(KIT_DIR, 'settings.local.json')):
        on = (jsonio.read_json(f) or {}).get('showThinkingSummaries', on)
    return bool(on)


def _meta(a, verb):
    from ..config import conf
    p = osp.join(glob.escape(os.environ['KIT_TRANSCRIPTS']), '*') if os.environ.get('KIT_TRANSCRIPTS') else osp.join(glob.escape(osp.dirname(conf().claude_project_dir)), '*', '*')
    return next(iter(glob.glob(osp.join(p, 'subagents', 'workflows', '*', f"agent-{a.get('id')}.meta.json"))), None)


adapters.register('transcript', 'claude', {'root': _root, 'last': _last, 'first': _first, 'feed': _feed, 'thinks': _thinks, 'agent-meta': _meta})
