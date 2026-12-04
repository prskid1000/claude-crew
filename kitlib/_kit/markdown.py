"""Markdown and text helpers: links, plain text, tables, word overlap.
Each def names its old function.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import re

TIDY_COMMON = set('that this with from then when what they have were been into only also than after which there does fixed'.split(' '))   # $KitTidyCommon


def s_(v):
    """A value as text: None -> '', a list -> its items joined by ' '."""
    if v is None:
        return ''
    if isinstance(v, (list, tuple)):
        return ' '.join(s_(x) for x in v)
    return str(v)


def md_link(url, text='open'):
    """Format-KitMdLink: a web link as [text](url); anything else as is."""
    return f'[{text}]({url})' if re.match(r'^https?://\S+$', s_(url), re.I) else s_(url)


def md_to_plain(text):
    """ConvertTo-KitPlainText: for tracker fields that show text as typed."""
    t = re.sub(r'\[([^\]\n]+)\]\((https?://[^)\s]+)\)', lambda m: m.group(2) if m.group(1) == m.group(2) else f'{m.group(1)} ({m.group(2)})', s_(text))
    return re.sub(r'`([^`\n]+)`', r'\1', re.sub(r'\*\*([^*\n]+)\*\*', r'\1', t, flags=re.I))


def from_markdown(text):
    """ConvertFrom-KitMarkdown: blocks for rich-text trackers: {type: table, rows} (only with a |---| rule) | item | para."""
    lines, out, i = s_(text).replace('\r', '').split('\n'), [], 0
    while i < len(lines):
        t = lines[i].strip()
        if not t:
            i += 1
            continue
        if re.match(r'^\|.*\|$', t) and i + 1 < len(lines) and re.match(r'^\|(\s*:?-+:?\s*\|)+$', lines[i + 1].strip()):
            rows, j = [], i
            while j < len(lines) and re.match(r'^\|.*\|$', lines[j].strip()):
                if j != i + 1:
                    r = lines[j].strip()
                    rows.append([c.replace('\\|', '|').strip() for c in re.split(r'(?<!\\)\|', r[1:-1])])
                j += 1
            out.append({'type': 'table', 'rows': rows})
            i = j
            continue
        m = re.match(r'^[-*+]\s+(?P<s>.*)$', t)
        out.append({'type': 'item', 'text': m.group('s')} if m else {'type': 'para', 'text': t})
        i += 1
    return out


def md_inline(text):
    """ConvertFrom-KitMdInline: runs {text, mark: '' | bold | code | link (+url) | br}, adjacent plain text joined."""
    runs = []
    for m in re.finditer(r'\*\*(?P<b>[^*\n]+)\*\*|`(?P<c>[^`\n]+)`|\[(?P<lt>[^\]\n]+)\]\((?P<lu>https?://[^)\s]+)\)|(?P<br><br\s*/?>)|(?P<t>[^*`\[<]+|.)', s_(text)):
        if m.group('b') is not None:
            run = {'text': m.group('b'), 'mark': 'bold'}
        elif m.group('c') is not None:
            run = {'text': m.group('c'), 'mark': 'code'}
        elif m.group('lt') is not None:
            run = {'text': m.group('lt'), 'mark': 'link', 'url': m.group('lu')}
        elif m.group('br') is not None:
            run = {'text': '', 'mark': 'br'}
        else:
            run = {'text': m.group(0), 'mark': ''}
        if not run['mark'] and runs and not runs[-1]['mark']:
            runs[-1]['text'] += run['text']
        else:
            runs.append(run)
    return runs


def md_table(head, rows):
    """Format-KitMdTable: head + rule + one line per row (rows: lists of cells), lines joined by newline."""
    out = [f"| {' | '.join(s_(h) for h in head)} |", '|' + '---|' * len(head)]
    for r in rows or []:
        out.append(f"| {' | '.join(md_cell(c) for c in (r if isinstance(r, (list, tuple)) else [r]))} |")
    return '\n'.join(out)


def md_cell(text):
    """Get-KitMdCell: one markdown table cell: one line, pipes escaped, empty -> —."""
    return re.sub(r'[\r\n]+', ' ', s_(text)).replace('|', '\\|').strip() or '—'


def letters(text):
    """ConvertTo-KitLetters: letters and digits only, lower case (trackers re-render markdown)."""
    return ''.join(c for c in s_(text) if c.isalnum()).lower()


def head_text(text, heading):
    """Test-KitHeadText: the text's first line is the heading (letters only)."""
    return letters(re.split(r'\r?\n', s_(text).strip())[0]) == letters(heading)


def word_set(text):
    """Get-KitWordSet: words of 4+ chars, lower case, without the common ones."""
    return {w for w in re.findall(r'[a-z][a-z0-9_-]{3,}', s_(text).lower()) if w not in TIDY_COMMON}


def overlap(a, b):
    """Get-KitOverlap: Jaccard of two word sets (0 when one is empty)."""
    if not a or not b:
        return 0
    i = sum(1 for w in a if w in b)
    return i / (len(a) + len(b) - i)


def format_doc(kind=None, data=None, many=None):
    """Format-KitDoc: kitbag.py doc batch renders skills/bossy/assets/formats.json (kind -> definition); many -> [texts], else one text."""
    import contextlib, json, os, os.path as osp
    from . import os_, paths, proc
    jobs = many if many else [{'kind': kind, 'data': data}]
    tmp = os_.new_temp_file('.json')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(jobs, f, separators=(',', ':'))
    try:
        r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(paths.KITLIB, 'bossy', 'kitbag.py'), 'doc', 'batch', '--data', tmp], timeout=120)
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)
    if r.code or not r.out:
        raise RuntimeError(f"doc {','.join(j['kind'] for j in jobs)}: kitbag.py doc batch exit {r.code}: {(r.err or '').strip().splitlines()[-1:] or ''}")
    txt = json.loads(r.out)
    txt = txt if isinstance(txt, list) else [txt]
    return [str(t) for t in txt] if many else str(txt[0])
