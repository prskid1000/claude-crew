"""notes port: lessons, memory and rule files into notes (migrate, import_repo) and notes out to a product repo's CLAUDE.md and
area files (render) (moved from notes.py; notes re-exports the names). Usage: kitbag.py note migrate|render (kitbag_note.py holds the CLI).
Exit codes: none (library).
Sections: L13-316 migrate · L319-434 render"""
import json, os, re, time
import os.path as osp

from _kit import config, jsonio, net, paths, proc
from _kit.notes import (PHASES, SECRET, SIMILAR, _in, _write, folder, is_worktree, kit_ws, load_all, new_id, overlap, proj_slug, save, state_dir,
                        today, ws_norm)


# ---- migrate: LESSONS.md, the org layer's, lessons-pending.jsonl -> notes (one-shot; goes with the last migration phase)
def _line_days(repo, rel):
    """The author day of each line of a tracked file ([] when git cannot say)."""
    r = proc.git(repo, 'blame', '--line-porcelain', '--', rel)
    return [time.strftime('%Y-%m-%d', time.gmtime(int(x.split()[1]))) for x in r.out.split('\n') if x.startswith('author-time ')] if r.code == 0 else []


def lessons_to_notes(text, days, source, taken):
    """LESSONS.md text -> (notes, lines that are no lesson): '## a, b' = roles, '### Project: p' = project, '- [local|ship] ' = phases, '(n×)' = hits."""
    roles, project, cur, out, dropped, body_on = [], '', None, [], [], False
    for i, ln in enumerate(text.replace('\r', '').split('\n')):
        if ln.startswith('## '):
            roles, project, cur, body_on = [x.strip() for x in ln[3:].split(',') if x.strip()], '', None, True
        elif ln.startswith('### '):
            m = re.match(r'^### Project:\s*(.+?)\s*$', ln, re.I)
            project, cur = (proj_slug(m.group(1)) if m else ''), None
            dropped += [] if m else [ln]
        elif ln.startswith('- ') and roles:
            body = ln[2:].strip()
            mp = re.match(r'^\[([a-z|]+)\]\s+', body, re.I)
            tags = mp.group(1).lower().split('|') if mp else []
            body = body[mp.end():] if mp else body
            mh = re.search(r'\s*\((\d+)\s*[x×]\)\s*$', body)
            body = body[:mh.start()] if mh else body
            dec, day = roles == ['Decisions'], days[i] if i < len(days) else today()
            cur = dict(id=new_id(body, taken), kind='decision' if dec else 'lesson', load='find' if dec else 'start', roles=[] if dec else roles,
                       phases=tags if tags and all(t in PHASES for t in tags) else [], project=project, source=source, status='ok', protect=dec,
                       created=day, updated=day, hits=int(mh.group(1)) if mh else 1, body=body)
            taken.add(cur['id'])
            out.append(cur)
        elif ln[:1] in (' ', '\t') and ln.strip() and cur:
            cur['body'] += ' ' + ln.strip()
        elif ln.strip() and body_on:
            dropped.append(ln)
    return out, dropped


MEMORY_KIND = {'feedback': 'decision', 'user': 'preference', 'project': 'fact', 'reference': 'fact'}   # harness memory type -> note kind


def memory_note(text, folder_name, workspace, source, home=''):
    """One harness memory file -> (note, refusal): '_global' reference -> machine, other '_global' -> user, a project folder -> user with its
    workspace; feedback = owner words: a protected decision (step 0 in its workspace, else note find); facts and preferences: note find."""
    m = re.match(r'^---\r?\n(.*?)\r?\n---[ \t]*\r?\n?(.*)$', text or '', re.S)
    if not m:
        return None, 'no front matter'
    fm = dict(re.findall(r'(?m)^\s*(name|description|type|updated):\s*(.*?)\s*$', m.group(1)))
    desc, body = fm.get('description', '').strip('"\''), m.group(2).replace('\r', '').strip()
    body = (desc + '\n' + body).strip() if desc and desc not in body else body
    if SECRET.search(body):
        return None, 'secret: the secret store, never a note'
    if folder_name != '_global' and not workspace:
        return None, f'no folder for {folder_name}/ in MEMORY.md (<!-- notes in {folder_name}/: <path> -->)'
    kind = MEMORY_KIND.get(fm.get('type', ''), 'fact')
    day = (fm.get('updated') or today())[:10]
    nid = re.sub(r'[^a-z0-9-]+', '-', fm.get('name', '').lower()).strip('-')[:49]
    own = folder_name != '_global' and not (home + '/').startswith(ws_norm(workspace) + '/')   # a role-less protected start note loading in the
    # kit's workspace would sit in every kit role's step-0 cap (START-BUDGET): there it is note find
    return dict(id=nid or new_id(body, set()), kind=kind, load='start' if kind == 'decision' and own else 'find', roles=[], phases=[], project='', source=source,
                status='ok', protect=kind == 'decision', created=day, updated=day, hits=1, body=body,
                level='machine' if folder_name == '_global' and fm.get('type') == 'reference' else 'user',
                workspace=workspace.replace('\\', '/') if folder_name != '_global' else ''), ''


def migrate_memory(src, kit=None):
    """(rc, message): the harness memory folder (MEMORY.md + <folder>/*.md) -> user and machine notes; counts per folder, refusals named."""
    if not osp.isfile(osp.join(src, 'MEMORY.md')):
        return 2, f'note migrate memory: no MEMORY.md in {src}'
    wss = dict(re.findall(r'<!--\s*notes in ([^/\s]+)/:\s*(.+?)\s*-->', jsonio.read_text(osp.join(src, 'MEMORY.md')) or ''))
    old, home = {n['id']: n for n in load_all(kit)}, kit_ws(kit)
    out, tot = [], [0, 0, 0, 0]   # in, notes, already there, refused
    for fo in sorted(x for x in os.listdir(src) if osp.isdir(osp.join(src, x))):
        files = sorted(f for f in os.listdir(osp.join(src, fo)) if f.endswith('.md'))
        got, refused, by = 0, [], {}
        for f in files:
            n, why = memory_note(jsonio.read_text(osp.join(src, fo, f)) or '', fo, wss.get(fo, ''), 'migrated:memory', home)
            if not n:
                refused.append(f'{fo}/{f}: {why}')
                continue
            by[n['level']] = by.get(n['level'], 0) + 1
            o = old.get(n['id'])
            if any(x['level'] == n['level'] and x['body'].strip() == n['body'].strip() for x in old.values()):   # migrated before (maybe renamed)
                tot[2] += 1
                continue
            if o:   # another note holds the id: never overwrite or shadow it
                n['id'] = new_id(n['body'], set(old))
            old[n['id']] = dict(n)
            _write(osp.join(folder(n.pop('level'), '', kit)[0], n['id'] + '.md'), n)
            got += 1
        tot = [tot[0] + len(files), tot[1] + got, tot[2], tot[3] + len(refused)]
        out.append(f"{fo}/ -> {', '.join(f'{lv} {c}' for lv, c in sorted(by.items()))}" + (f' (workspace {wss[fo]})' if fo in wss and fo != '_global' else '')
                   + f': {len(files)} in, {got} notes' + ''.join(f'\n  refused: {r}' for r in refused))
    drop = tot[0] - tot[1] - tot[2] - tot[3]
    out.append(f'memory: {tot[0]} in, {tot[1]} notes, {tot[2]} already there, {tot[3]} refused, {drop} dropped')
    return (1 if drop else 0), '\n'.join(out)


RULE_ITEM = re.compile(r'\s*\{#([a-z0-9][a-z0-9-]*)((?:\s+@[\w.-]+(?:,[\w.-]+)*)?)\}')   # {#id} or {#id @role,role}: one rule of a rule file


def rule_items(text):
    """([(id, roles, body)], the lines that stay): a list item or a `##` section whose first line holds {#id [@roles]} is one rule (its
    continuation lines joined, the marker cut); headings, tables and loose text stay in the file."""
    items, keep, cur = [], [], None
    for ln in text.split('\n'):
        m = RULE_ITEM.search(ln) if ln.startswith(('- ', '## ')) else None
        if m:
            head = RULE_ITEM.sub('', ln, count=1)
            cur = [m.group(1), [r for r in m.group(2).replace('@', '').strip().split(',') if r], [head[2:] if ln.startswith('- ') else f'**{head[3:].strip()}**:'],
                   ln.startswith('## ')]
            items.append(cur)
        elif cur and cur[3] and not re.match(r'#{1,2} ', ln):   # a section's text and ### parts, its lines kept (a table stays a table)
            cur[2].append(ln.rstrip())
        elif cur and ln.strip() and ln[:1] in (' ', '\t'):   # an item's indented lines
            cur[2].append(ln.strip())
        else:
            cur = None
            keep.append(ln)
    sep = lambda rest: '\n' if rest.startswith('|') else ' '   # a section that opens with a table: the table on its own lines
    return [(i, r, (b[0] + sep('\n'.join(b[1:]).strip()) + '\n'.join(b[1:]).strip()) if sec else ' '.join(b)) for i, r, b, sec in items], keep


def migrate_rules(files, project='', kit=None, level=''):
    """(rc, message): harness rule files (org layer rules/<f>.md; a path: any rule file) -> protected rule notes: each {#id [@roles]} item one
    note (the rest of the file stays; nothing left but headings: removed), a file without one: one note (id = file name, the body whole);
    path with the paths: globs (all `**/*<repo>/**`: repos), else always (with roles: their step 0, bound); level: project with <project>,
    else <level> (org, user); an id taken at that level, or a {#id} outside an item or section, is refused before any write."""
    k, out, got = kit or paths.KIT_DIR, [], 0
    lv = 'project' if project else level or 'org'
    if lv not in ('org', 'project', 'user'):
        return 2, 'note migrate rules: --level org | user (--project <p>: project)'
    taken = {n['id'] for n in load_all(kit) if n['level'] == lv}   # a higher level's note only shadows the new one
    src = [f if osp.isabs(f) else osp.join(config.org_dir(k), 'rules', f) for f in files]
    parsed, ids = {}, []
    for f in src:   # every check before the first write: a refusal keeps every file
        text = (jsonio.read_text(f) or '').replace('\r', '') if f.endswith('.md') and osp.isfile(f) else None
        m = re.match(r'^---\n(.*?)\n---[ \t]*\n?(.*)$', text or '', re.S)
        gl = re.findall(r'(?m)^\s*-\s*["\']?([^"\'\n]+?)["\']?\s*$', m.group(1)) if m else []
        if text is not None and not (m and re.search(r'(?m)^paths:', m.group(1)) and not gl):   # paths: only as a block list (- "glob")
            items, keep = rule_items(m.group(2) if m else text)
            parsed[f] = (text, m, gl, items, keep)
            ids += [i for i, _, _ in items] or [osp.splitext(osp.basename(f))[0]]
    stray = lambda f: parsed[f][3] and len(RULE_ITEM.findall(parsed[f][1].group(2) if parsed[f][1] else parsed[f][0])) > len(parsed[f][3])
    bad = [f for f in src if f not in parsed or stray(f) or any(i in taken or ids.count(i) > 1 for i in [x for x, _, _ in parsed[f][3]] or [osp.splitext(osp.basename(f))[0]])]
    if not src or bad:
        return 2, (f"note migrate rules <file.md>... [--project <p> | --level user]: {', '.join(bad) or 'no file'} missing, not .md, paths: not a block list, "
                   f'a {{#id}} outside a list item or ## section, or an id taken at {lv}')
    for f in src:
        text, m, gl, items, keep = parsed[f]
        repos = [re.match(r'^\*\*/\*?([\w.-]+)/\*\*$', g) for g in gl]
        day, base = today(), osp.basename(f)
        for nid, roles, body in items or [(osp.splitext(base)[0], [], (m.group(2) if m else text).strip())]:
            n = dict(id=nid, kind='rule', load='path' if gl else 'always', roles=roles, phases=[], repos=[r.group(1) for r in repos] if gl and all(repos) else [],
                     paths=[] if gl and all(repos) else gl, project=proj_slug(project), source=f'migrated:rules/{base}', status='ok', protect=True,
                     created=day, updated=day, hits=1, body=body)
            _write(osp.join(folder(lv, project, k)[0], nid + '.md'), n)
            got += 1
            out.append(f"rules/{base} -> {lv}/{nid} ({n['load']}; roles {','.join(roles) or '-'}; repos {n['repos'] or '-'}; paths {n['paths'] or '-'})")
        if items and any(x.strip() and not x.startswith('#') for x in keep):
            jsonio.write_atomic(f, (text[:m.start(2)] if m else '') + '\n'.join(keep).strip() + '\n')
            out.append(f'rules/{base}: kept without its rules (text outside them)')
        else:
            os.remove(f)
    return 0, '\n'.join(out + [f'rules: {got} in, {got} notes, 0 dropped'])


def migrate(what, kit=None, src=''):
    """(rc, message): 'kit' = <kit>/LESSONS.md -> <kit>/notes/ (a kit worktree); 'org' = the org layer's LESSONS.md and the pending lessons;
    'memory' = the harness memory folder <src> (default ~/.claude/memory)."""
    k = kit or paths.KIT_DIR
    if what == 'memory':
        return migrate_memory(src or osp.join(osp.expanduser('~'), '.claude', 'memory'), k)
    taken, out = {n['id'] for n in load_all(k)}, []
    if what == 'kit':
        if not is_worktree(k):
            return 2, 'note migrate kit: run it from a kit worktree'
        jobs = [(k, 'LESSONS.md', osp.join(k, 'notes'), 'migrated:LESSONS.md')]
    elif what == 'org':
        org = config.org_dir(k)
        jobs = [(org, 'LESSONS.md', '', 'migrated:org/LESSONS.md')]   # '': org, a '### Project:' block -> project
    else:
        return 2, 'note migrate kit | org | memory [<dir>]'
    for repo, rel, dest, source in jobs:
        src = osp.join(repo, rel)
        if not osp.isfile(src):
            out.append(f'{src}: absent, nothing to migrate')
            continue
        notes, dropped = lessons_to_notes(jsonio.read_text(src) or '', _line_days(repo, rel), source, taken)
        for n in notes:
            _write(osp.join(dest or folder('project' if n['project'] else 'org', n['project'], k)[0], n['id'] + '.md'), n)
        for f in (src, src + '.lock'):
            if osp.isfile(f):
                os.remove(f)
        proj = sum(1 for n in notes if n['project'])
        out.append(f'{rel} ({what}): {len(notes)} in, {len(notes)} notes ({proj} project), {len(dropped)} dropped' + ''.join(f'\n  dropped: {d[:120]}' for d in dropped))
    pf = osp.join(osp.dirname(state_dir(k)), 'lessons-pending.jsonl')
    if what == 'org' and osp.isfile(pf):
        rows = [json.loads(x) for x in (jsonio.read_text(pf) or '').split('\n') if x.strip().startswith('{')]
        res = [save(re.sub(r'^-\s*', '', p['lesson'].strip()), roles=[p['skill']], project=p.get('project') or '', source='agent', new=True, kit=k) for p in rows]
        os.remove(pf)
        out.append(f'lessons-pending.jsonl: {len(rows)} in, {sum(1 for rc, _ in res if rc == 0)} notes' + ''.join(f'\n  refused: {m}' for rc, m in res if rc))
    return 0, '\n'.join(out)


def doc_sections(text):
    """Markdown -> [(title, body)]: front matter dropped; one section per '## ' and per '### ' ('<h2> > <h3>'), never split inside a code
    fence; the text before the first '## ' is title ''; a heading-only '## ' joins its first '### '."""
    t = re.sub(r'^---\n.*?\n---[ \t]*\n', '', (text or '').replace('\r\n', '\n'), count=1, flags=re.S)
    secs, h2, fence = [['', []]], '', False
    for ln in t.split('\n'):
        fence = fence != ln.lstrip().startswith('```')
        m = None if fence or ln.lstrip().startswith('```') else re.match(r'^(#{2,3}) (.+?)\s*$', ln)
        if m:
            h2 = m.group(2) if m.group(1) == '##' else h2
            secs.append([m.group(2) if m.group(1) == '##' else f'{h2}{SEP}{m.group(2)}', [ln]])
        else:
            secs[-1][1].append(ln)
    out = []
    for title, lines in secs:
        body = re.sub(r'(\n\s*-{3,}\s*)+$', '', '\n'.join(lines).strip()).strip()
        if out and title.startswith(out[-1][0] + SEP) and out[-1][1].count('\n') == 0 and out[-1][1].startswith('## '):
            out[-1] = (title, out[-1][1] + '\n\n' + body)
        elif body and body != '---':
            out.append((title, body))
    return out


SEP = ' > '   # '<h2> > <h3>' in a section title


def _spec_area(title, sections, default):
    """The area a section maps to: the longest matching key ('<h2>' covers its '<h2> > <h3>'), else the file's default."""
    keys = [k for k in sections if title == k or title.startswith(k + SEP)]
    return sections[max(keys, key=len)] if keys else default


def import_repo(spec, kit=None):
    """(rc, message): a product repo's agent docs (CLAUDE.md, docs/agents/*.md, .cursor/rules/*.mdc) -> project notes, one per section.
    spec: {project, repo (folder), ref (a git repo's docs come from it after a fetch; default origin/HEAD), areas: {<area>: {paths: [globs]}}, files: [{file, area, sections: {<title>: <area> | '-'}}]}; area 'core'
    loads always (the generated CLAUDE.md), an area with paths loads by path (.cursor/rules/<area>.mdc), else find (docs/agents/<area>.md)."""
    spec = jsonio.read_json(spec) if isinstance(spec, str) else spec
    if not isinstance(spec, dict):
        return 2, 'note migrate repo <spec.json>: a JSON object (notes.import_repo holds its shape)'
    k, project, repo = kit or paths.KIT_DIR, proj_slug(spec.get('project')), spec.get('repo') or ''
    areas, name = spec.get('areas') or {}, repo_name(repo) if osp.isdir(repo) else ''
    if not project or not name:
        return 2, 'note migrate repo: the spec needs project and an existing repo folder'
    if any(proj_slug(a) != a or a in ('core', '-') for a in areas):   # an area name becomes a file name
        return 2, f"note migrate repo: area names are slugs (a-z 0-9 . -): {sorted(a for a in areas if proj_slug(a) != a or a in ('core', '-'))}"
    dest, mine, files, texts = folder('project', project, k)[0], f'migrated:{name}/', [], {}
    ref, read = spec.get('ref') or 'origin/HEAD', lambda rel: jsonio.read_text(osp.join(repo, rel))
    if osp.exists(osp.join(repo, '.git')):   # the main line's docs, never a feature branch's checkout
        got = proc.git(repo, 'fetch', '--quiet', timeout=net.net_timeout())   # a product repo: the general bucket, never the kit's fast org-repo 'git' one
        if got.code != 0:
            return 2, f'note migrate repo: fetch failed in {repo}, nothing imported (old docs would pass for new): {(got.err or got.out or "").strip()[:200]}'
        if proc.git(repo, 'rev-parse', '--verify', '--quiet', ref + '^{commit}').code != 0:
            return 2, f"note migrate repo: {ref} does not resolve in {repo} (set spec.ref, or git remote set-head origin -a)"
        read = lambda rel: (lambda r: r.out if r.code == 0 else None)(proc.git(repo, 'show', f'{ref}:{rel}'))
    for f in spec.get('files') or []:   # every check before the first delete: a refused rerun keeps the earlier import
        rel = in_repo(repo, f.get('file'))
        if not rel:
            return 2, f"note migrate repo: file {f.get('file')!r} must be a path inside the repo"
        if not rel.endswith(('.md', '.mdc')):
            return 2, f'note migrate repo: {rel}: only agent docs (.md, .mdc) are imported'
        texts[rel] = read(rel)
        if texts[rel] is None or is_generated(texts[rel]):
            return 2, f'note migrate repo: {rel} is missing or generated (import reads hand-written docs only)'
        bad = [a for a in [f.get('area') or 'core', *(f.get('sections') or {}).values()] if a not in ('core', '-') and a not in areas]
        if bad:
            return 2, f"note migrate repo: {rel} maps to area {bad[0]}, not in the spec's areas"
        files.append(dict(f, file=rel))
    old = [n for n in load_all(k) if n['level'] == 'project' and str(n.get('source')).startswith(mine)]   # a rerun replaces them
    taken, seq, notes, out = {n['id'] for n in load_all(k)} - {n['id'] for n in old}, {}, [], []
    moved = {f['file']: f".cursor/rules/{f['area']}.mdc" if (areas.get(f['area']) or {}).get('paths') else f"docs/agents/{f['area']}.md"
             for f in files if f.get('area', 'core') not in ('core', '-')}   # a link to an imported file follows its notes
    for f in files:
        secs = doc_sections(texts[f['file']])
        fm = re.match(r'^---\r?\n(.*?)\r?\n---', texts[f['file']], re.S)
        pinned = bool(fm and re.search(r'(?m)^alwaysApply:\s*true\s*$', fm.group(1)))   # an .mdc Cursor always applies stays so
        dropped = []
        for title, body in secs:
            area = _spec_area(title, f.get('sections') or {}, f.get('area') or 'core')
            if area == '-':
                dropped.append(title or '(preamble)')
                continue
            seq[area] = seq.get(area, 0) + 1
            globs = (areas.get(area) or {}).get('paths') or []
            base = f"{name}-{area}-{seq[area]}-" + '-'.join(re.findall(r'[a-z0-9]+', (title.split(SEP)[-1] or 'intro').lower()))
            nid = base[:49].strip('-')
            nid = new_id(nid, taken) if nid in taken else nid
            taken.add(nid)
            for was, now in moved.items():
                body = body.replace(was, now) if was != now else body
            notes.append(dict(id=nid, kind='fact' if area != 'core' and not globs else 'rule', load='always' if area == 'core' or pinned else 'path' if globs else 'find',
                              roles=[], phases=[], repos=[name], paths=list(globs), area='' if area == 'core' else area, project=project,
                              source=f"migrated:{name}/{f['file']}", status='ok', protect=False, created=today(), updated=today(), hits=1, body=body))
        out.append(f"{f['file']}: {len(secs)} in, {len(secs) - len(dropped)} notes, {len(dropped)} dropped" + (f" ({'; '.join(dropped)})" if dropped else ''))
    for n in old:
        os.remove(n['path'])
    for n in notes:
        _write(osp.join(dest, n['id'] + '.md'), n)
    near = [f"  similar {a['id']} ~ {b['id']} ({overlap(a['body'], b['body']):.2f})" for i, a in enumerate(notes) for b in notes[i + 1:]
            if overlap(a['body'], b['body']) >= SIMILAR]
    return 0, '\n'.join(out + [f'{name}: {len(notes)} notes in {dest} (commit: kitbag.py note push)'] + near)


# ---- render: a product repo's agent files from its project notes (one-way, deterministic; devy commits them, kitty never touches a product repo)
RENDER_CAP = 2048   # bytes of the generated CLAUDE.md (OC-7): repo-wide rules only, area facts in their own files
GENERATED = 'GENERATED from kit notes'


def in_repo(repo, rel):
    """rel as a normalised repo-relative path when it names a file inside repo, else '' (rooted, drive, '..' and escapes refused)."""
    rel = osp.normpath(str(rel or '')).replace('\\', '/')
    if rel in ('', '.') or rel.startswith('/') or ':' in rel:
        return ''
    root, full = osp.realpath(repo), osp.realpath(osp.join(repo, rel))
    try:
        return rel if osp.normcase(osp.commonpath([root, full])) == osp.normcase(root) else ''
    except ValueError:   # another drive
        return ''


def is_generated(text):
    """The file is render's: its first line is the marker, or an .mdc's front matter carries it (never a mention further down)."""
    t = (text or '').replace('\r\n', '\n')
    return t.startswith(f'<!-- {GENERATED}') or (t.startswith('---\n') and f'({GENERATED})\n' in t.split('\n---\n', 1)[0])


def area_of(n):
    """The area a repo note renders in: its own, else none for an always note (CLAUDE.md), else 'notes' (never dropped)."""
    return proj_slug(n.get('area')) or ('' if n['load'] == 'always' else 'notes')   # a hand-edited area never builds a path


def repo_name(repo):
    """A product repo's name as notes' repos hold it: its origin's name (a worktree keeps it), else the folder name."""
    from _kit import host
    o = host.origin(repo) if osp.exists(osp.join(repo, '.git')) else None   # never an enclosing repo's origin
    return proj_slug((o or {}).get('name') or osp.basename(osp.abspath(repo)))


def repo_notes(name, kit=None):
    """Project notes of repo <name> (its repos, or a project named after it) that load always / path / find, by area and id (numbers
    in an id sort as numbers: an import's section 10 follows 9)."""
    return sorted((n for n in load_all(kit) if n['level'] == 'project' and n['body'] and n['load'] != 'start'
                   and (_in(name, n.get('repos') or []) or n['project'] == name)),
                  key=lambda n: (area_of(n), [(0, int(t), '') if t.isdigit() else (1, 0, t) for t in re.split(r'(\d+)', n['id'])]))


def render_files(name, kit=None):
    """{repo-relative path: text} from the project notes of repo <name> that load always / path / find (start notes are kit lessons, not
    repo docs); notes sort by area and id, so the same notes give the same bytes. CLAUDE.md = always notes without an area + one line per area file."""
    mine = repo_notes(name, kit)
    mark = f'<!-- {GENERATED}: change a note (kitbag.py note find <words>, note edit <id>), then kitbag.py note render; a hand edit is drift -->'
    core = [n['body'] for n in mine if not area_of(n)]
    files, index = {}, []
    for area in sorted({area_of(n) for n in mine} - {''}):
        ns = [n for n in mine if area_of(n) == area]
        globs = list(dict.fromkeys(g for n in ns for g in (n.get('paths') or [])))
        body = '\n\n'.join(n['body'] for n in ns) + '\n'
        if globs or any(n['load'] == 'always' for n in ns):
            rel = f'.cursor/rules/{area}.mdc'
            files[rel] = (f'---\ndescription: {name} {area} ({GENERATED})\nglobs: {json.dumps(globs)}\n'
                          f"alwaysApply: {'true' if any(n['load'] == 'always' for n in ns) else 'false'}\n---\n{mark}\n\n{body}")
        else:
            rel = f'docs/agents/{area}.md'
            files[rel] = f'{mark}\n# {name}: {area}\n\n{body}'
        seen = {}
        for t in (n['body'].split('\n')[0].lstrip('#').strip() for n in ns if n['body'].startswith('#')):
            seen.setdefault(t.lower(), t)
        titles = ', '.join(seen.values())
        index.append(f'- `{rel}`' + (f': {titles[:90].rsplit(",", 1)[0] + ", ..." if len(titles) > 90 else titles}' if titles else ''))
    if core or index:
        head = '' if core and core[0].startswith('# ') else f'# {name}\n\n'
        files['CLAUDE.md'] = f'{mark}\n{head}' + '\n\n'.join(core + (['## Read on demand\n' + '\n'.join(index)] if index else [])) + '\n'
    return files


def render_repo(repo, check=False, name='', kit=None):
    """(rc, message): write the repo's generated files (stale generated ones go) or, with check, list the drift; rc 1 = drift or CLAUDE.md
    over RENDER_CAP (nothing written)."""
    if not osp.isdir(repo):
        return 2, f'note render: no folder {repo}'
    project = proj_slug(name) or repo_name(repo)
    want = render_files(project, kit)
    size = len(want['CLAUDE.md'].encode('utf-8')) if 'CLAUDE.md' in want else 0
    if size > RENDER_CAP:
        return 1, (f'note render {project}: CLAUDE.md would be {size} B (cap {RENDER_CAP}): move a core note to an area '
                   f'(kitbag.py note edit <id> --area <area> --load path), then render again')
    on = lambda r: jsonio.read_text(osp.join(repo, r))
    old = ['CLAUDE.md'] + [f'{d}/{x}' for d, ext in (('.cursor/rules', '.mdc'), ('docs/agents', '.md')) if osp.isdir(osp.join(repo, d))
           for x in sorted(os.listdir(osp.join(repo, d))) if x.endswith(ext)]
    src = {str(n.get('source')).split('/', 1)[1] for n in repo_notes(project, kit) if str(n.get('source')).startswith(f'migrated:{project}/')}
    src = {r for r in (in_repo(repo, x) for x in src) if r.endswith(('.md', '.mdc')) and not r.startswith('.git/')}   # only agent docs inside the repo
    fold = lambda p: p.replace('\\', '/').lower()   # stale only: a fold match keeps a file (Windows and macOS ignore case)
    keep, places = {fold(w) for w in want}, {fold(o) for o in old}   # places: render's own (CLAUDE.md, .cursor/rules/*.mdc, docs/agents/*.md)
    stale = sorted({r for r in old if fold(r) not in keep and is_generated(on(r))}
                   | {r for r in src if fold(r) not in keep and fold(r) in places and osp.isfile(osp.join(repo, r))})   # imported, its notes render elsewhere
    kept = sorted(r for r in src if fold(r) not in places and osp.isfile(osp.join(repo, r)))   # an imported README, AGENTS.md: never removed
    diff = [r for r, txt in sorted(want.items()) if (on(r) or '').replace('\r\n', '\n') != txt]
    same = lambda a, b: osp.exists(osp.join(repo, b)) and osp.samefile(osp.join(repo, a), osp.join(repo, b))   # one file on disk, whatever its case
    foreign = [r for r in diff if on(r) is not None and not any(same(r, s) for s in src) and not is_generated(on(r))]
    outside = [r for r in diff + stale if in_repo(repo, r) != r]   # a junctioned .cursor / docs folder pointing out of the repo
    if outside:
        return 1, f"note render {project}: {', '.join(outside)} resolves outside the repo, nothing written"
    if not want and not stale:
        return 0, f'note render {project}: no always / path / find notes for this repo, nothing to render'
    if foreign and not check:
        return 1, f"note render {project}: {', '.join(foreign)} is hand-written: import it first (kitbag.py note migrate repo), nothing written"
    if check:
        rows = ([f'DRIFT {r} ({"missing" if on(r) is None else "hand-written: import it first" if r in foreign else "differs"})' for r in diff]
                + [f'DRIFT {r} (stale: its notes render elsewhere)' for r in stale])
        return (1, '\n'.join(rows + [f'note render {project}: {len(rows)} file(s) drift: kitbag.py note render {repo}'])) if rows else \
               (0, f'note render {project}: {len(want)} file(s) match the notes (CLAUDE.md {size} B)')
    for r in diff:
        os.makedirs(osp.dirname(osp.join(repo, r)) or repo, exist_ok=True)
        with open(osp.join(repo, r), 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(want[r])
    for r in stale:
        os.remove(osp.join(repo, r))
    return 0, '\n'.join([f'WROTE {r}' for r in diff] + [f'REMOVED {r}' for r in stale] + [f'KEPT {r}: imported, not a render file; remove only its imported sections by hand' for r in kept] +
                        [f'note render {project}: {len(diff)} written, {len(stale)} removed, {len(want) - len(diff)} unchanged (CLAUDE.md {size} B)'])
