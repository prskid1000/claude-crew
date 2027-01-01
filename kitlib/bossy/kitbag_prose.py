"""kitbag_prose.py (plugin): a text vs templates.md "Writing standards" (prose) and docs.<kind>.code (code); kitbag.py words stays the counter.

  python -X utf8 kitlib/bossy/kitbag.py prose --kind <kind> <file | -> [--json] [--target <t>] [--code-only] · prose --kinds
Exit codes: 0 ok · 1 findings · 2 usage error.
Sections: L8-131 prose · L133-333 code
"""

# ---- prose: check a text against templates.md "Writing standards"
REQ_RX = {'link': r'https?://\S+|\b[\w.-]+[!#]\d+\b|\b(?:MR|PR)\s*!?#?\d+',
  'id': r'\b[A-Z][A-Z0-9]*-\d+\b|#\d+\b|\b[A-Z]\d+\b|\b[0-9a-z]{7,}\b|\b[A-Z]{2,}-[A-Za-z0-9]+',   # any tracker tag + id
  'path': r'[\w./-]+\.(?:md|ps1|py|mjs|js|ts|json|java|xml|ya?ml|cs|go|rs|kt|sql|html?)\b(?::\d+)?|<kit>/\S+',
  'cmd': r'`[^`]*\b(?:pwsh|python|node|git|crafty\.py|bossy\.py|pokey\.py|phoney\.py|envy\.py|kitbag\.py|devtools\.py|npm|&)\b[^`]*`',   # ref-ok: a product's shell command in a text is still code
  'evidence': r'\.(?:png|jpe?g|json|log|txt|html?)\b|https?://\S+',
  'expected': r'(?i)\bexpected\b', 'options': r'(?m)^\s*[-*|]?\s*(?:Option\s+)?A(?:[:)]|\s+(?:\||\())', 'recommended': r'(?i)\brecommended\b',
  'verdict': r'\b(?:PASS|FAIL|BLOCKED|PASS_WITH_NOTE|NOT_TESTED)\b', 'today': r'(?m)^[^\w\n]*Today:[^\w\n]*\w',   # owner 2026-11-25: understand first
  'conv': r'^(?:feat|fix|refactor|perf|docs|test|chore|build|ci|style|revert)(?:\([^)]+\))?!?: \S'}

def prose_parts(text):
    """(prose lines without fenced code, sections {name: [lines]}) of a Markdown text."""
    lines, fence = [], False
    text = re.sub(r'\A---\n.*?\n---\n', '', text.replace('\r\n', '\n'), flags=re.S)   # front matter: one-line fields
    text = re.sub(r'\\?<!-- kit:meta -->.*?<!-- /kit:meta -->', '', text, flags=re.S)   # dec-60: the kit table is no prose (out of every cap)
    for l in text.split('\n'):
        if l.lstrip().startswith('```'):
            fence = not fence
            continue
        if not fence:
            lines.append(l)
    secs, cur = {}, None
    for l in lines:
        h = re.match(r'^##\s+(.+?)\s*$', l)
        if h:
            cur = h.group(1)
            secs[cur] = []
        elif cur:
            secs[cur].append(l)
    return lines, secs

NAME_RE = re.compile(r'(?<![^\s(\[,;])(?:\S*[\\/]\S*[\\/]\S*|\S*[\\/]\S*\.\w{1,5}|[\w.-]+\.(?:png|jpe?g|gif|webp|txt|log|json|md|py|ps1|js|mjs|ts|tsx'
                     r'|java|kt|sql|html|csv|xlsx|pdf|ya?ml))(?=[.!?]?(?:[\s)\],;:]|$))')   # paths, file names; and/or, v1.2 stay words


def sentence_words(s):
    """Words of one sentence; a comma-joined list (3+ items of <= 6 words, each a file, id or code span) counts as its longest item
    (tidy-27: 64 refusals); comma-chained prose still counts whole. Paths and file names are no words (an evidence list: testy-staging-14)."""
    n, cnt = 0, lambda p: words(NAME_RE.sub(' ', p))
    for cl in re.split(r'(?<=[;:])\s+', s):
        items = [p for p in re.split(r',\s+', cl) if p.strip()]
        lst = len(items) >= 3 and all(words(p) <= 6 and re.search(r'`|\.\w{2,4}\b|\b[A-Za-z]*\d', p) for p in items)
        n += max(map(cnt, items)) if lst else cnt(cl)
    return n

def fixed_words(kind, text):
    """Words of a rendered kind's text no writer chose, out of its (all) cap: its formats.json fixed text (title, text blocks, headings,
    list empties, table heads; placeholders stay counted) and links (a spec URL line)."""
    d = plugin('docs').doc_def(kind)
    if not d:
        return 0   # not a formats.json kind: its cap counts every word
    lab, temps = d.get('labels') or {}, [d.get('title') or '']
    for b in d.get('blocks') or []:
        temps += [b.get(k) or '' for k in ('text', 'title', 'empty') if isinstance(b.get(k), str)]
        cols = lab.get(str(b.get('columnsFrom') or '').removeprefix('labels.')) or []
        temps += ['| ' + ' | '.join(cols) + ' |'] if b.get('type') == 'table' and cols else []
    n, text = len(re.findall(r'https?://\S+', text)), re.sub(r'\n(?=[^\n#|*-])', ' ', text)   # a wrapped paragraph: one line
    for t in temps:
        lit = re.split(r'\{\{.*?\}\}', t)
        if not lit[0].split():   # no leading fixed text: no anchor (a lazy group at every start backtracks)
            continue
        m = re.search('([^\n]*?)'.join(r'\s+'.join(re.escape(w) for w in p.split()) for p in lit), text)
        if m:
            n += max(0, words(m.group(0)) - sum(words(g) for g in m.groups()))
            text = text[:m.start()] + ' ' + text[m.end():]   # matched once: a shared literal is never subtracted twice
    return n

def commit_rx():   # commitStyle: conventional | free | <regex>
    st = local_config(KIT_DIR, 'kit.local.json').get('commitStyle') or 'conventional'
    return REQ_RX['conv'] if st == 'conventional' else r'\S' if st == 'free' else st

def locale_terms():   # locale.proseTerms: {expected, recommended, ...: regex} for non-English texts
    return (local_config(KIT_DIR, 'kit.local.json').get('locale') or {}).get('proseTerms') or {}

def prose_check(kind, text, spec, banned):
    """Findings (strings) for one produced text of one kind."""
    out = []
    lines, secs = prose_parts(text)
    body = [l for l in lines if l.strip()]
    flat = '\n'.join(lines)
    own = {(m.group(1).replace('_', ' '), m.group(3)) for t in spec['limits'].replace(';', ' ').split() if (m := re.match(r'^([A-Z][\w ()/-]*?):(\d+)(\w+)$', t))}   # a section's own cap beats each:
    for tok in spec['limits'].replace(';', ' ').split():
        m = re.match(r'^(?:(each|first|prose|[A-Z][\w ()/-]*?):)?(\d+)(w|t|l|ch|sw|b)$', tok)
        if not m:
            continue
        scope, n, u = (m.group(1) or '').replace('_', ' ') or None, int(m.group(2)), m.group(3)
        targets = {'(all)': body} if not scope else {'(first line)': body[:1]} if scope == 'first' else {k: v for k, v in secs.items() if (k, u) not in own} if scope == 'each' else {'(prose)': [l for l in body if not re.match(r'\s*(?:\|.*\||!\[.*\))\s*$', l)]} if scope == 'prose' else {scope: secs.get(scope, [])}   # prose: no table rows (cells have own caps), no image lines
        for name, ls in targets.items():
            txt = '\n'.join(ls)
            v = {'w': lambda: words(txt) - (fixed_words(kind, txt) if name == '(all)' else 0), 't': lambda: tokens(txt), 'l': lambda: len([l for l in ls if l.strip()]),
             'b': lambda: len([l for l in ls if re.match(r'^(?:[-*]|\d+\.)\s', l)])}.get(u, lambda: 0)()
            if v > n:
                out.append(f"{name}: {v} {dict(w='words', t='tokens', l='lines', b='bullets')[u]} (max {n})")
            elif u == 'ch':
                for i, l in enumerate(ls, 1):
                    if len(l) > n and not l.lstrip().startswith('|') and not re.search(r'https?://', l) and not re.fullmatch(r'\s*(?:\*\*[^*]+\*\*\s*)?`[^`]+`\s*', l):   # a lone command cannot wrap
                        out.append(f'{name}: line {i} is {len(l)} chars (max {n}): {l[:60]}...')   # every one: a fix per run cost 9 runs (2026-12-02)
            elif u == 'sw':
                prose = re.sub(r'(?m)^\s*\|.*$', '', txt)
                cells = [re.sub(r'!?\[[^\]]*\]\([^)]*\)|\bfile:|`[^`]*`|<br>', ' ', c) for l in txt.split('\n') if l.lstrip().startswith('|')
                         for c in l.strip().strip('|').split('|')]   # table docs: each cell's sentences; links, images not words
                for s in re.split(r'(?<=[.!?])\s+|\s+[|·]\s+|\n', prose) + [x for c in cells for x in re.split(r'(?<=[.!?])\s+|\s+·\s+', c)]:   # ' · ' joins two rendered fields (tidy-29)
                    if (sn := sentence_words(s)) > n:
                        out.append(f'{name}: a sentence of {sn} words (max {n}): {s.strip()[:60]}...')
    out += section_gaps(spec, secs)
    for r in spec['required']:
        rx = commit_rx() if r == 'conv' else (locale_terms().get(r) or REQ_RX.get(r))
        if rx and not re.search(rx, text if r != 'conv' else (body[0] if body else ''), re.M):
            out.append(f'required fact missing: {r}')
    unquoted = re.sub(r'`[^`\n]*`', ' ', flat)   # a backticked app text is evidence, never our filler
    for b in banned:
        mm = re.search(b, unquoted, re.I | re.M)
        if mm:
            out.append(f'filler: "{mm.group(0).strip()}"')
    if kind.startswith('testing-'):   # a tester never reconfigures or restarts a deployed env (it restarts it for every run on it)
        mm = env_change_rx().search(flat)
        if mm:
            out.append(f'env change "{mm.group(0).strip()[:60]}": a tester never toggles env config or restarts a deployed env; a feature whose '
                       'env switch is off there is NOT_TESTED (tool-down) + bossy.py decide ask')
    if re.match(r'(task|comment)-|decisions$', kind):   # tracker texts: a reader has no access to this machine
        mm = LOCAL_PATH_RX.search(re.sub(r'https?://\S+', ' ', flat))
        if mm:
            out.append(f'local path "{mm.group(0).strip()}": link the doc / MR URL instead, or leave it out')
    return out + code_findings(kind, text)

# ---- code: docs.<kind>.code none | ref | block (owner 2026-12-01: code lives in the repo or a linked file, never in tracker or MR text)
CODE_LINE = re.compile(r'^\s*(?:(?:SELECT\s.+\sFROM|INSERT\s+INTO|UPDATE\s+\S+\s+SET|DELETE\s+FROM|ALTER\s+TABLE|CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|INDEX|VIEW|FUNCTION|PROCEDURE|TRIGGER)|DROP\s+(?:TABLE|INDEX|VIEW)|TRUNCATE\s+TABLE)\b'
                       r'|.*[=(){}\[\]].*;\s*$|[{}\])]+[;,)]*\s*$|(?:def|class|function|import|return|if|for|while|const|let|var|public|private)\b.*(?:[({;=]|\)\s*:)\s*$'
                       r'|(?:\t| {4,})(?![ \t]*(?:[-*+]|\d+[.)])\s).*[=;(){}<>])')
CODE_MAX = {'none': 1, 'ref': 3}   # code-looking lines that refuse a text (3+ under ref; owner 2026-12-01)


def code_of(kind, target=None):
    """A text's code value: docs.<kind>.code, else docs.<target>.code (tracker, mr, chat, dashboard, gdoc, file), else block."""
    reg = steps_registry()
    for k in (kind, str(kind or '').split('-')[0], target):   # runbook-<name> -> runbook
        if k and f'docs.{k}.code' in reg:
            return step(f'docs.{k}.code')
    return 'block'


def code_findings(kind, text, target=None):
    """'code <value> ...' findings: a fenced block (none, ref), code-looking lines (SQL, `;` ends, braces, deep indents: none 1+, ref 3+),
    an inline span over 80 chars (ref) or holding code (none). An owner's 'paste it' passes one post (callers: -CodeOk / --code-ok)."""
    val = code_of(kind, target)
    if val not in CODE_MAX:
        return []
    t = re.sub(r'<!--.*?-->', '', str(text or '').replace('\r\n', '\n'), flags=re.S)
    where, hint = f'{kind}{"/" + target if target else ""}', 'attach it (crafty.py tracker attach <task> <file>) and link'
    dg = re.compile(r'(?ms)^\s*(```|~~~)\s*(?:mermaid|dot|graphviz)\b.*?^\s*\1[^\n]*$')   # docs.diagram: raw only where the target renders it
    raw = step('docs.diagram') == 'source' or ((target == 'mr' or kind.startswith('mr-')) and re.search(r'gitlab|github', ' '.join(str(local_config(KIT_DIR, 'kit.local.json').get(x) or '') for x in ('gitHostType', 'gitHost'))) is not None)   # layer-ok: local_config merges the layers
    out = [] if raw or not dg.search(t) else [f'code {val} ({where}): a diagram source: render it (kitbag.py doc diagram <file>), attach the image and link it']
    t = dg.sub('', t)
    out += [f'code {val} ({where}): a fenced code block: {hint}'] if re.search(r'(?m)^\s*(```|~~~)', t) else []
    rows = re.sub(r'(?ms)^\s*(```|~~~).*?^\s*\1[^\n]*$', '', t).split('\n')   # table cells: one line each
    lines = [l for l in rows if not l.lstrip().startswith('|')] + [c.strip() for l in rows if l.lstrip().startswith('|') for c in l.strip().strip('|').split('|')]
    n = sum(1 for l in lines if CODE_LINE.match(re.sub(r'`[^`]*`', lambda m: m.group(0) if val == 'none' else 'x', l)))
    if n >= CODE_MAX[val]:
        out.append(f'code {val} ({where}): {n} code-looking line(s) (SQL, `;` ends, braces, deep indents): {hint}')
    for sp in re.findall(r'`([^`\n]+)`', '\n'.join(lines)):
        codey = CODE_LINE.match(sp) or re.search(r'[;{}=$]|^\s*(?:&|pwsh|python|node|git|npm|npx|curl|java|mvn|gradle|docker)\b', sp)   # a quoted sentence is no code; ref-ok: a product's shell command is code
        if (len(sp) > 80 and codey) or (val == 'none' and CODE_LINE.match(sp)):
            out.append(f'code {val} ({where}): inline `{sp[:40]}`: {f"{len(sp)} chars (names, one-line commands <= 80)" if len(sp) > 80 else "a statement, not a name"}: {hint}')
    return out

def prose_fit(kind, text, kit=None):
    """A text whose `##` sections hold more bullets than their cap (`each:Nb`, `<Section>:Nb`): the bullets past the cap are joined
    to the last allowed one with '; ' (every fact kept, nothing cut), so the generator's call is not refused for the count alone
    (2026-11-26: 724 of 2755 `devtools.py mr` calls were refused, bullet counts the most frequent finding). Any other finding stays prose_check's."""
    try:
        lim = (writing_standards(kit or KIT_DIR)[0].get(kind) or {}).get('limits', '')
    except OSError:
        return text
    caps = {m.group(1).replace('_', ' '): int(m.group(2)) for t in lim.replace(';', ' ').split() if (m := re.match(r'^(each|[A-Z][\w ()/-]*?):(\d+)b$', t))}
    out, sec, n, fence, joined, at = [], None, 0, False, {}, None   # at: the last line of the last allowed bullet, None once a block follows it
    for l in text.replace('\r\n', '\n').split('\n'):
        if l.lstrip().startswith('```'):
            fence = not fence
        h = None if fence else re.match(r'^##\s+(.+?)\s*$', l)
        if h:
            sec, n, at = h.group(1), 0, None
        cap = caps.get(sec, caps.get('each')) if sec else None
        b = None if fence or not cap else re.match(r'^(?:[-*]|\d+\.)\s+(.*)$', l)
        if b:
            n += 1
        if b and n > cap and at is not None:
            out[at] = out[at].rstrip().rstrip(';.') + '; ' + b.group(1).strip()
            joined[sec] = n
            continue
        out.append(l)
        if b or (at is not None and l[:1] in (' ', '\t') and l.strip()):   # a bullet, or its indented continuation
            at = len(out) - 1
        elif l.strip():   # a fence, table, text line: nothing is joined past it
            at = None
    if not joined:
        return text
    for s, total in joined.items():
        print(f'[prose] {kind} fitted: {s} {total} bullets -> {caps.get(s, caps.get("each"))} (the rest joined to the last one; nothing cut)', file=sys.stderr)
    return '\n'.join(out)

NA_BARE = re.compile(r'(?i)^\s*(?:[-*]\s*)?(?:none|n/?a|-|—|tbd|todo|nothing)\.?\s*$')


def section_gaps(spec, secs):
    """A doc's `##` sections vs its kind's format (templates.md "Writing standards"): every one present, in order, never empty or a
    bare 'none' (A3: `n/a — <why>` when it does not apply); a name ending in `?` is optional: left out when empty, in order when there."""
    raw, out = re.findall(r'##\s+([^,#]+?)\s*(?:,|$)', spec['format']), []
    if not raw:
        return out
    want, opt = [w.rstrip('?').strip() for w in raw], {w.rstrip('?').strip() for w in raw if w.endswith('?')}
    have = list(secs)
    missing = [w for w in want if w not in have and w not in opt]
    if missing:
        out.append(f'missing sections: {", ".join("## " + w for w in missing)} (format: {spec["format"]})')
    order = [w for w in have if w in want]
    if not missing and order != [w for w in want if w in have]:
        out.append(f'sections out of order: {" > ".join(order)} (format: {" > ".join(want)})')
    for w in [w for w in want if w in secs]:
        body = [l for l in secs[w] if l.strip()]
        if not body or (len(body) == 1 and NA_BARE.match(body[0])):
            out.append(f'section ## {w} is {"empty" if not body else repr(body[0].strip())}: write it, or `n/a — <why it does not apply>`')
    return out


def env_change_rx():
    """A deployed-env change in a testing doc: a command of crafty/vocab.json envChangeCommands (the guard's list), or words that tell
    a tester to set / toggle an env variable, option or app setting, or to set an UPPER_CASE switch."""
    cmds = (load_json(osp.join(KIT_DIR, 'kitlib', 'crafty', 'vocab.json'))[0] or {}).get('envChangeCommands') or []
    cmds = cmds + [c for c in kit_config.to_list((local_config(KIT_DIR, 'kit.local.json').get('guard') or {}).get('envChangeCommands')) if c and isinstance(c, str)]   # the guard's org additions
    words_rx = (r'(?i:\b(?:set|toggle|flip|enable|disable|turn\s+(?:on|off)|change|update|add|remove)\b[^.\n|]{0,60}?\b(?:env(?:ironment)?[ -]'
                r'var(?:iable)?s?|option[ -]settings?|(?:environment|server|container|pod|lambda|beanstalk)[ -](?:config(?:uration)?|propert(?:y|ies)))\b)'
                r'|(?i:\b(?:set|toggle|flip|enable|disable|turn\s+(?:on|off))\s+)`?[A-Z][A-Z0-9]*_[A-Z0-9_]+`?\s*(?:=|(?i:\bto\b|\bon\b))')
    return re.compile('|'.join([words_rx] + [f'(?i:{c})' for c in cmds]))

LOCAL_PATH_RX = re.compile(r'(?<![\w/.-])(?:[A-Za-z]:[\\/]|\\\\\w|~[\\/]|/(?:home|Users)/[\w.-]+/|/(?:tmp|mnt)/[\w.-]+/[\w.-]+|\.{1,2}[\\/]|\.(?:runtime|state|claude|claude-runtime)[\\/])\S*')

def result_notes(obj, at=''):
    """(field path, note) for every note string in a QA run JSON (results / run / bugs; any depth); a list entry by its id."""
    if isinstance(obj, dict):
        for k_, v in obj.items():
            if k_ in ('note', 'notes', 'finding', 'observed', 'what_was_done') and isinstance(v, str):
                yield f'{at}.{k_}'.lstrip('.'), v
            else:
                yield from result_notes(v, f'{at}.{k_}')
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from result_notes(v, f'{at}[{v.get("id") or v.get("code") or i if isinstance(v, dict) else i}]')

def notes_fit(path, evdir, code):
    """results.json rows whose `observed` / `what_was_done` break the result-note cap (words, one line): the field keeps its first
    words (<= the report's sentence cap too) + ' … (full text: <file>)', the whole text becomes that evidence file. -> 'FIT ...' lines."""
    ws = writing_standards(KIT_DIR)[0]
    lim, sw = (ws.get('result-note') or {}).get('limits', ''), re.search(r'(\d+)sw\b', (ws.get('qa-report') or {}).get('limits', ''))
    m, one = re.search(r'(?<![\w:])(\d+)w\b', lim), bool(re.search(r'(?<![\w:])1l\b', lim))
    cap = min(int(m.group(1)), int(sw.group(1)) if sw else 99) if m else 0
    data, out = json.loads(read(path)), []
    rid_of = lambda c: re.sub(r'[^A-Za-z0-9-]', '', str(c.get('id') or '')) if isinstance(c, dict) else ''
    ids = [rid_of(c) for c in (data.get('checks') or [])] if isinstance(data, dict) else []
    for c in (data.get('checks') or []) if m and isinstance(data, dict) else []:
        for fld, what in (('observed', '90_full-observed'), ('what_was_done', '91_full-steps')):
            t = c.get(fld) if isinstance(c, dict) else None
            if not isinstance(t, str) or (words(t) <= int(m.group(1)) and not (one and '\n' in t.strip())):
                continue
            rid = rid_of(c)
            name = f'{code}-{rid}_{what}.txt'
            if not rid or ids.count(rid) > 1:   # no file of its own: left to the prose stop
                continue
            tail, keep = f' … (full text: {name})', []
            for w in t.split():
                if words(' '.join(keep + [w]) + tail) > cap:
                    break
                keep.append(w)
            os.makedirs(evdir, exist_ok=True)
            with open(osp.join(evdir, name), 'w', encoding='utf-8', newline='\n') as f:
                f.write(f"{c.get('id')} — {c.get('screen') or ''}: {fld} in full\n\n{t}\n")
            c[fld] = ' '.join(keep) + tail
            ev = c.get('evidence')
            c['evidence'] = [e for e in ([ev] if isinstance(ev, str) else list(ev or [])) if e != name] + [name]
            out.append(f'FIT {osp.basename(path)} checks[{c.get("id")}].{fld}: {words(t)} words -> {words(c[fld])}, the full text in {name} (nothing cut)')
    if out:
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    return out

def cmd_prose(a):
    """kitbag.py prose --kind <kind> <file | -> [--json] [--target <t>] [--code-only] | --kinds [--json]; result-note <results.json> --fit <evidence dir> --code <CODE>: notes_fit first.
    --drop <regex>: findings the caller ignores, left out before the exit code. --target (tracker, mr, ...): the code rule of an unlisted kind; --code-only: docs.<kind>.code findings alone (the code-rule assert)."""
    kinds, banned = writing_standards(KIT_DIR)
    flags, files = parse_opts(a, PROSE_VALUED)
    if '--kinds' in flags:
        if '--json' in flags:   # {kind: limits} for outside callers (pokey finalize reads _kit.docs in-process)
            print(json.dumps({name: spec['limits'] for name, spec in kinds.items()}))
            return 0
        for name, spec in kinds.items():
            print(f'{name:17} {spec["limits"]:32} {spec["purpose"]}')
        return 0
    kind = flags.get('--kind', '')
    kind = kind if kind in kinds else next((k for k in kinds if '<' in k and re.fullmatch('.+'.join(map(re.escape, re.split(r'<[^>]+>', k))), kind)), kind)   # watch-<env>: watch-staging
    if files and ('--code-only' in flags or (kind not in kinds and flags.get('--target'))):
        found = code_findings(kind, sys.stdin.read() if files[0] == '-' else read(files[0]), flags.get('--target'))
        print(json.dumps({'kind': kind, 'file': files[0], 'findings': found}) if '--json' in flags else '\n'.join(f'PROSE {kind} {files[0]}: {f}' for f in found))
        return 1 if found else 0
    if kind not in kinds or not files:
        miss = ('--kind missing' if not kind else f'--kind {kind!r} unknown') if kind not in kinds else 'file missing'
        import difflib
        near = difflib.get_close_matches(kind, list(kinds), 1, 0.5) if kind and kind not in kinds else []
        print(f'kitbag prose: {miss}{f" (nearest: {near[0]})" if near else ""}; use --kind <{"|".join(kinds)}> <file | -> [--json]', file=sys.stderr)
        return 2
    src = files[0]
    if kind == 'result-note' and src.endswith('.json') and flags.get('--fit'):
        print('\n'.join(notes_fit(src, flags['--fit'], flags.get('--code', ''))))
    text = sys.stdin.read() if src == '-' else read(src)
    if kind == 'result-note' and src.endswith('.json'):
        found = []
        for at, n in result_notes(json.loads(text)):
            found += [f'{osp.basename(src)} {at} "{n[:50]}": {f}' for f in prose_check(kind, n, kinds[kind], banned)]
    else:
        found = prose_check(kind, text, kinds[kind], banned)
    if flags.get('--drop'):
        found = [f for f in found if not re.search(flags['--drop'], str(f), re.I)]
    if '--json' in flags:
        print(json.dumps({'kind': kind, 'file': src, 'findings': found}))
    else:
        for f in found:
            print(f'PROSE {kind} {src}: {f}')
    return 1 if found else 0
