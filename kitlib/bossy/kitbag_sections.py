"""kitbag_sections.py (plugin): the "Sections:" map of a file's first 40 lines vs its markers (lint SECTION-*, HEADER-TYPE); a doc's named parts.

  python -X utf8 kitlib/bossy/kitbag.py sections [--fix] [<file> ...]   # each type's generator (SEC_GEN) draws the map
  python -X utf8 kitlib/bossy/kitbag.py sections --show <doc> ["<part>" ...]   # prints only those parts; none named: the parts and their sizes
Exit codes: 0 ok · 1 maps off their markers, --show: no such part · 2 --show: no such doc, or several.
Sections: L9-316 sections
"""

# ---- sections: the "Sections:" map in a file's first 40 lines vs its markers (`<comment> ---- <name>: <what>`; a doc: its headings)
SEC_LINES, SEC_BIG, SEC_WIDTH, SEC_DEFS_MAX = 80, 600, 130, 16   # lines that need a map; lines of a big section (audit WARN); map width; defs a marker-less script maps
SEC_MD_MIN = 3   # a doc's headings below this: its top lines are map enough
# a doc loaded whole at start (always-loaded, agent prompt, skill) or a person's: a map there only adds start tokens
SEC_MD_SKIP = re.compile(r'^(?:CLAUDE|AGENTS|ROUTER|README|LESSONS)\.md$|^(?:agents|rules|notes|assets|docs)/|/SKILL\.md$|\.local\.md$')
SEC_FN = {'.py': r'(?:async\s+)?(?:def|class)\s+(\w+)',
  '.js': r'(?:export\s+)?(?:async\s+)?function\s*\*?\s*(\w+)|(?:export\s+)?const\s+(\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>'}   # column 0 only
SEC_INDIRECT = re.compile(r'Assert-Kit\w+|Get-Command|Invoke-KitVerb')   # a handler looked up by name (an adapter's function)

def sec_files(files):
    """The files a Sections: map is generated for: a SEC_TYPES generator, minus path skips (tests: flat lists found by test name;
    a bundle source: its bundle holds the map; SEC_MD_SKIP docs)."""
    return [f for f in files if osp.splitext(f)[1].lower() in SEC_GEN and not f.startswith('kitlib/tests/') and not BUNDLE_SRC.match(f)
            and not (f.endswith('.md') and SEC_MD_SKIP.search(f))]

def sec_marker_rx(ext):
    return re.escape(SEC_GEN[ext][0]) + r' ---- ([^:·]+):'

def sec_ends(lines, starts):
    """End line of each start: the line before the next start (or the file's last), trailing blank lines trimmed."""
    out = []
    for n, s in enumerate(starts):
        e = starts[n + 1] - 1 if n + 1 < len(starts) else len(lines)
        while e > s and not lines[e - 1].strip():
            e -= 1
        out.append(e)
    return out

def sec_defs_py(lines):
    """[(start, end, name)] of a script's top-level def / class (ast: from its first decorator to its last line)."""
    try:
        tree = py_tree('\n'.join(lines))
    except (SyntaxError, ValueError):
        return []
    return [(min([d.lineno for d in x.decorator_list] + [x.lineno]), x.end_lineno, x.name) for x in tree.body
            if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]

def sec_spans(lines, found):
    """[(start, end, name)] of [(start, name)]."""
    return [(s, e, nm) for (s, nm), e in zip(found, sec_ends(lines, [s for s, _ in found]))]

def sec_own(lines, ext):
    """A script's `<comment> ---- <name>:` markers: [(line, name)]."""
    return [(i + 1, m.group(1).strip()) for i, l in enumerate(lines) if (m := re.match(sec_marker_rx(ext), l))]

def sec_parts_py(lines):
    """A .py file's parts: its markers, else its top-level def / class (ast)."""
    own = sec_own(lines, '.py')
    return sec_spans(lines, own) if own else sec_defs_py(lines)

def sec_parts_js(lines):
    """A JS module's parts: its markers, else its column-0 `function` / arrow const lines."""
    own = sec_own(lines, '.js') or [(i + 1, next(g for g in m.groups() if g)) for i, l in enumerate(lines) if (m := re.match(SEC_FN['.js'], l))]
    return sec_spans(lines, own)

def sec_parts_md(lines):
    """A doc's parts: its `#` / `##` headings below the title, outside code fences (name up to ` (` or `:`)."""
    out, fence = [], ''
    for i, l in enumerate(lines):
        if (fm := re.match(r'\s{0,3}(`{3,}|~{3,})', l)) and (not fence or fm.group(1).startswith(fence)):   # ``` / ~~~, closed by its own kind
            fence = '' if fence else fm.group(1)
            continue
        if i and not fence and (m := re.match(r'#{1,2} (.+)', l)):
            out.append((i + 1, re.split(r' \(|:', m.group(1).replace(' · ', ', ').replace('·', ','))[0].strip()))
    return sec_spans(lines, out)

# the header registry: type -> (comment prefix, parts parser); sec_render draws the map, sec_check detects drift. A tracked type in
# neither dict: lint HEADER-TYPE. Skips say why a map does not help there.
SEC_GEN = {'.py': ('#', sec_parts_py), '.js': ('//', sec_parts_js), '.mjs': ('//', sec_parts_js), '.md': ('', sec_parts_md)}   # ref-ok: spec module is tracked
SEC_SKIP = {'.json': 'data, no comments: Grep the key (a registry reader loads one entry)', '.yml': 'CI config under SEC_LINES',
            '.html': 'page template: html() fills it', '.ini': 'test config under SEC_LINES', '': 'plumbing (LICENSE, dotfiles, .githooks/*): PLUMBING-CAP keeps it short'}

def sec_marks(lines, ext):
    """[(start, end, name)] of a file's parts by its type's parser."""
    return SEC_GEN[ext][1](lines)

def sec_parse(lines):
    """(first, last index, prefix, [(start, name)], tail) of the map; a continuation line ends the previous with ' ·' or starts with L<n>."""
    for i, l in enumerate(lines[:40]):
        m = re.match(r'((?:#|//)?\s*)Sections:(.*)$', l)
        if not m:
            continue
        pre, body, j = m.group(1), m.group(2), i
        def strip(s):
            return s[len(pre):] if s.startswith(pre) else s
        while j + 1 < len(lines) and (body.rstrip().endswith('·') or re.match(r'\s*L\d+(?:-\d+)? \S', strip(lines[j + 1]))):
            j += 1
            body += ' ' + strip(lines[j]).strip()
        tail = (q.group(0) if (q := re.search(r'\s*("""|\'\'\'|#>)\s*$', body)) else '')   # a docstring / comment closer on the map line stays (retro tidy-3)
        ents = [x.strip() for x in re.split(r'·|\s(?=L\d+(?:-\d+)? )', body[:len(body) - len(tail)]) if x.strip()]
        return i, j, pre, [(int(e.group(1)), e.group(2)) if (e := re.match(r'L(\d+)(?:-\d+)? (.+)$', x)) else (0, x) for x in ents], tail
    return None

def sec_part(lines, name):
    """(start, end) line indexes of a doc's part: `top` (all above its second heading), a heading by its first words, a `**Name**` block
    or list item, an item id (`- D1.`), a table row (`| E5 |`); None: no such part. A fenced `# ` line is no heading."""
    fence, heads, free, nm = '', [], [], re.escape(name.lstrip('# ')) + r'(?!\w)'
    for i, l in enumerate(lines):
        if (fm := re.match(r'\s*(`{3,}|~{3,})', l)) and (not fence or fm.group(1).startswith(fence)):
            fence = '' if fence else fm.group(1)
        elif not fence:
            free.append(i)
            if m := re.match(r'(#+) (.+)', l):
                heads.append((i, len(m.group(1)), m.group(2)))
    if name == 'top':
        return 0, heads[1][0] if len(heads) > 1 else len(lines)
    if hit := next((h for rx in (nm + r'\s*$', nm, r'.* / ' + nm) for h in heads if re.match(rx, h[2])), None):   # exact, first words, `doc / qa`
        return hit[0], next((i for i, lv, _ in heads if i > hit[0] and lv <= hit[1]), len(lines))
    for rx in (rf'(\s*)((?:[-*] |\d+\. )?)\*\*{nm}', rf'(\s*)(- ){nm}\.', rf'()()\|\s*{nm}\s*\|'):
        for i in free:
            if m := re.match(rx, lines[i]):
                if rx.startswith('()'):
                    return i, i + 1
                end = (lambda x, n=len(m.group(1)): x.strip() and len(x) - len(x.lstrip()) <= n) if m.group(2) else (lambda x: x.startswith(('#', '**')))
                return i, next((j for j in free if j > i and end(lines[j])), len(lines))
    return None

def sec_doc(arg):
    """The path of a doc given as a path, from the kit folder, or by its last parts (`kit-admin.md`, `crafty/SKILL.md`); a wrong folder:
    the one doc with that file name; else the list that matches."""
    arg = arg.replace('\\', '/').removeprefix('<kit>/')
    if p := next((p for p in (osp.join(KIT_DIR, arg), osp.abspath(arg)) if osp.isfile(p)), None):
        return p
    docs = [f for f in counted_files(KIT_DIR) if f.endswith('.md')]
    hits = [f for f in docs if f.endswith('/' + arg)]
    if not hits and not osp.isabs(arg) and osp.basename(arg) not in ('AGENTS.md', 'CLAUDE.md', 'README.md'):   # every repo has these
        hits = [f for f in docs if osp.basename(f) == osp.basename(arg)]   # agents guess the skill folder (227 refusals: bossy/references/templates.md)
    return osp.join(KIT_DIR, hits[0]) if len(hits) == 1 else hits

def sec_show(doc, names):
    """kitbag.py sections --show: the named parts of a doc, so a pointer to a section never costs the whole file."""
    p = sec_doc(doc)
    if not isinstance(p, str):
        print(f"kitbag sections --show: {doc}: {'several docs: ' + ', '.join(p) if p else 'no such doc'}", file=sys.stderr)
        return 2
    asked = doc.replace('\\', '/').removeprefix('<kit>/').removeprefix('./')
    if not osp.normpath(p).replace('\\', '/').endswith('/' + asked) and not osp.isfile(doc):   # the file-name fallback is said, never silent
        print(f"kitbag sections --show: {doc}: no such doc; showing {osp.relpath(p, KIT_DIR).replace(osp.sep, '/')}", file=sys.stderr)
    lines = read(p).replace('\r', '').split('\n')
    spans = [(n, sec_part(lines, n)) for n in names]
    out = []
    for _, s in spans:
        if s and not any(a <= s[0] and s[1] <= b for a, b in out):   # a part inside one already printed
            out.append(s)
    if out:
        print('\n\n'.join('\n'.join(lines[a:b]).rstrip() for a, b in out))
    lost = [n for n, s in spans if not s]
    if lost or not names:
        have = ' · '.join(f"{nm} {tokens(chr(10).join(lines[s - 1:e]))}t" for s, e, nm in sec_parts_md(lines))
        print(f"{osp.basename(p)}: {'no part ' + ', '.join(lost) + '; ' if lost else ''}parts: top · {have}")
    return 1 if lost else 0

def sec_insert(f, ext, lines):
    """lines with an empty `Sections:` placeholder where the fixer writes a new map, or None: a doc under its title (front matter:
    none); a script in its module docstring before the closer, else after its leading comment lines."""
    if ext == '.md':
        if lines[0] == '---':   # front matter: a map line would break it
            return None
        at = 1 if lines[0].startswith('# ') else 0
        return lines[:at] + ['Sections:'] + ([''] if lines[at:at + 1] != [''] else []) + lines[at:]
    doc = None
    if ext == '.py':
        with contextlib.suppress(SyntaxError, ValueError):
            body = ast.parse('\n'.join(lines)).body
            if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], 'value', None), ast.Constant) and isinstance(body[0].value.value, str):
                doc = body[0].end_lineno - 1
    q, close = (lines[doc].rstrip()[-3:], lines[doc].rstrip()[:-3]) if doc is not None else ('', '')
    if doc is not None and doc <= 37 and q in ('"""', "'''"):   # else: a comment map above the code
        if close.strip():   # text before the closer stays on its line
            return lines[:doc] + [close, '', 'Sections:' + q] + lines[doc + 1:]
        return lines[:doc] + ([''] if lines[doc - 1].strip() else []) + ['Sections:' + q] + lines[doc + 1:]
    cm = SEC_GEN[ext][0]
    at = next((n for n, l in enumerate(lines) if not (l.startswith(cm) or l.startswith('#!'))), len(lines))
    return None if at > 38 else lines[:at] + [cm + ' Sections:'] + lines[at:]

def sec_render(pre, ents, tail=''):
    """The Sections: block of [(start, end, name)]: `L<start>-<end> <name>` (a one-line part: `L<start>`), wrapped at SEC_WIDTH."""
    out = [pre + 'Sections:']
    for n, (ln, end, name) in enumerate(ents):
        item = (f'L{ln}-{end} {name}' if end and end > ln else f'L{ln} {name}') + (' ·' if n + 1 < len(ents) else '')
        if len(out[-1]) + 1 + len(item) > SEC_WIDTH and out[-1] != out[0][:len(pre) + 9]:
            out.append(pre + '  ' + item)
        else:
            out[-1] += ' ' + item
    out[-1] += tail
    return out

def sec_verbs(ext, lines):
    """[(verb, its dispatch code, line)]: COMMANDS or `cmd == '<verb>':` arms (py)."""
    arms = []
    if ext == '.py':
        for i, l in enumerate(lines):
            if l.startswith('COMMANDS = {'):
                return [(v, h, i + 1) for v, h in re.findall(r"'([\w-]+)': (\w+)", l)]
        arms = [(i, m.group(1)) for i, l in enumerate(lines) if (m := re.match(r"\s+(?:el)?if cmd == '([\w-]+)':", l))]
    return [(v, '\n'.join(lines[i:arms[n + 1][0] if n + 1 < len(arms) else len(lines)]), i + 1) for n, (i, v) in enumerate(arms) if v]

def sec_check(f, text):
    """([(code, where, problem)], text with a current map or None) of one script or doc: lint SECTION-MAP, SECTION-UNMAPPED."""
    ext = osp.splitext(f)[1].lower()
    if text.startswith(BOM := chr(0xFEFF)):   # BOM: maps and ast work on the text after it; the fix keeps it first
        probs, fixed = sec_check(f, text[1:])
        return probs, fixed and BOM + fixed
    nl, doc = '\r\n' if '\r\n' in text else '\n', ext == '.md'
    if ext not in SEC_GEN:
        return [], None
    lines = [x.rstrip('\r') for x in text.split('\n')]   # mixed endings: read like lint, written with the main one
    mp = sec_parse(lines)
    if not mp and len(lines) - (lines[-1] == '') < SEC_LINES:
        return [], None
    marks = sec_marks(lines, ext)
    if doc and not mp and len(marks) < SEC_MD_MIN:
        return [], None
    if not marks:
        return [('SECTION-MAP', f, '"Sections:" line but no `#` / `##` headings: drop the line' if doc else
                 f'no section markers or top-level functions: a `{SEC_GEN[ext][0]} ---- <name>: <what>` line opens each part (kit-admin.md "Shapes")')], None
    if not doc and len(marks) > SEC_DEFS_MAX and not sec_own(lines, ext):
        return [('SECTION-MAP', f, f'{len(marks)} top-level functions (> {SEC_DEFS_MAX}): group them with `{SEC_GEN[ext][0]} ---- <name>: <what>` markers (kit-admin.md "Shapes")')], None
    if not mp:   # the fixer writes it (a doc: under the title, a blank line before the text; a script: in its header)
        placed = sec_insert(f, ext, lines)
        if placed is None:
            return ([] if doc else [('SECTION-MAP', f, 'no "Sections:" line in the first 40 lines and no header to hold one: add a docstring / top comment')]), None
        inner, fixed = sec_check(f, nl.join(placed))
        return ([('SECTION-MAP', f, 'no "Sections:" line -> kitbag.py sections --fix')] if fixed else inner), fixed
    i, j, pre, have, tail = mp
    dup = [(ln, nm) for n, (ln, _, nm) in enumerate(marks) if nm in [x for _, _, x in marks[:n]]]
    if dup:
        return [('SECTION-MAP', f'{f}:{ln}', f'section name "{nm}" repeats: rename one marker') for ln, nm in dup], None
    at, named = {nm: ln for ln, nm in have}, {nm for _, _, nm in marks}
    probs = [('SECTION-UNMAPPED', f'{f}:{ln}', f'section "{nm}" is missing from the Sections: map -> kitbag.py sections --fix')
             for ln, _, nm in marks if nm not in at]
    probs += [('SECTION-MAP', f, f'L{at[nm]} {nm} is off: it starts at L{ln} -> kitbag.py sections --fix')
              for ln, _, nm in marks if nm in at and at[nm] != ln]
    probs += [('SECTION-MAP', f, f'map entry "{(f"L{ln} " if ln else "") + nm}" has no part -> kitbag.py sections --fix')
              for ln, nm in have if nm not in named]
    rows = n = j - i + 1
    def moved(x):
        return x + rows - n if x > j + 1 else x
    for _ in range(4):   # the map's own length shifts every line below it
        want = sec_render(pre, [(moved(s), moved(e), nm) for s, e, nm in marks], tail)
        if len(want) == rows:
            break
        rows = len(want)
    legacy = sec_render(pre, [(s, 0, nm) for s, _, nm in marks], tail)   # a start-only map (before end lines): valid; --fix and pre-commit upgrade it
    if want != lines[i:j + 1] and legacy != lines[i:j + 1] and not probs:
        probs.append(('SECTION-MAP', f, 'the map differs from its parts (end lines, order, wrapping) -> kitbag.py sections --fix'))
    fns = {}
    for ln, l in enumerate([] if doc else lines, 1):
        if m := re.match(SEC_FN.get(ext, SEC_FN['.js']), l):
            fns.setdefault(next(g for g in m.groups() if g), ln)
    probs += [('SECTION-UNMAPPED', f'{f}:{ln}', f'{nm} sits before the first section marker: move it into a section or add a marker above it')
              for nm, ln in fns.items() if ln < marks[0][0]]
    for verb, body, ln in sec_verbs(ext, lines):
        if not SEC_INDIRECT.search(body) and not any(re.search(r'(?<![\w-])' + re.escape(fn) + r'(?![\w-])', body) for fn in fns):
            probs.append(('SECTION-UNMAPPED', f'{f}:{ln}', f'verb "{verb}" calls no function of this file: give it a handler in a section'))
    return probs, (nl.join(lines[:i] + want + lines[j + 1:]) if want != lines[i:j + 1] else None)

def sec_sizes(f, text):
    """[(line, name, lines)] of each section over SEC_BIG lines (audit WARN SECTION-BIG)."""
    ext = osp.splitext(f)[1].lower()
    return [(s, nm, e - s + 1) for s, e, nm in (sec_marks(text.split('\n'), ext) if ext in SEC_GEN else []) if e - s + 1 > SEC_BIG]

def sec_main_as_is(kit):
    """Tracked files of a kit worktree its branch leaves as origin/main holds them (no diff, staged or not); empty set off a worktree
    or without origin/main."""
    if not osp.isfile(osp.join(kit, '.git')):
        return set()
    g = ['git', '-C', kit, '-c', 'core.quotepath=false']
    rc, out, _ = run(g + ['diff', '--name-only', 'origin/main...HEAD'])   # the branch's commits, never what only main changed
    rc2, wd, _ = run(g + ['diff', '--name-only', 'HEAD']) if not rc else (1, '', '')
    rc3, tracked, _ = run(g + ['ls-files']) if not (rc or rc2) else (1, '', '')
    return set() if rc or rc2 or rc3 else set(tracked.splitlines()) - set(out.splitlines()) - set(wd.splitlines())


def cmd_sections(a):
    """kitbag.py sections [--fix] [<file> ...]: the Sections: map of each file (default: every counted file with a SEC_GEN generator); --fix rewrites it.
    sections --show <doc> ["<part>" ...]: those parts of a doc (none: its parts and sizes)."""
    flags, rest = parse_opts(a)
    if '--show' in flags:
        if not rest:
            print(cmd_sections.__doc__, file=sys.stderr)
            return 2
        return sec_show(rest[0], rest[1:])
    left = 0
    keep = sec_main_as_is(KIT_DIR) if '--fix' in flags and not rest else set()
    if keep:   # tidy-23: a fresh worktree rewrote 11 files the branch never touched
        print(f'kitbag sections: {len(keep)} file(s) the branch did not change left as main holds them (name a file to fix it)')
    for p in [osp.abspath(x) for x in rest] or [osp.join(KIT_DIR, f) for f in sec_files(counted_files(KIT_DIR)) if f not in keep]:
        rel = (osp.relpath(p, KIT_DIR) if osp.splitdrive(p)[0].lower() == osp.splitdrive(KIT_DIR)[0].lower() else p).replace('\\', '/')
        if not sec_files([rel]):
            continue
        if not osp.isfile(p):
            print(f'kitbag sections: no such file {p}', file=sys.stderr)
            left += 1
            continue
        text = read(p, raw=True)
        probs, fixed = sec_check(rel, text)
        if fixed and '--fix' in flags:
            with open(p, 'w', encoding='utf-8', newline='') as fh:
                fh.write(fixed)
            print(f'fixed {rel}')
            probs = sec_check(rel, fixed)[0]
        for c, w, m in probs:
            print(f'{c:16} {w}: {m}')
        left += len(probs)
    return 1 if left else 0

COMMANDS = {'sections': cmd_sections}
