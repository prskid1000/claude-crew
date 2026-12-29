"""kitbag_note.py (plugin): the notes CLI - one fact per file, levels kit < org < project < user < machine, loaded by scope (_kit/notes.py).

  python -X utf8 kitlib/bossy/kitbag.py note inject [--event start] --role <a,b> [--phase code|local|ship] [--project <repos>] [--run <run>[/<area>]]   # step 0 (--run: `when` reads the run's pinned settings)
  python -X utf8 kitlib/bossy/kitbag.py note inject --event start [--workspace <dir>]   # a session outside the kit's workspace (default: the cwd)
  python -X utf8 kitlib/bossy/kitbag.py note save "<fact>" [--role <a,b>; default: the caller's board session type (--session <tok> | KIT_SESSION | found)] [--why <reason>] [--level kit|org|project|user|machine] [--kind <k>] [--load <l>]
         [--phase <a,b>] [--project <p>] [--repos <a,b> --paths <repo-relative globs>] [--id <id>] [--source owner|retro|agent] [--new | --replaces <id>[,<id>] (retired in the same step)]
         [--protect (owner words)] [--workspace <dir> (a user or machine fact of one folder outside the kit's workspace)]
         [--load cue --cues '<regex>,!<regex>,task:<regex>'] [--short "<step-0 line>"]
         [--when <key>=<v>[|<v>],<key>!=<v> (a start note that loads only while the settings hold; values compared as text,
          booleans true|false; * = set; <list>[].<field>: any row's value; a key set nowhere or unreadable: loads)]
  python -X utf8 kitlib/bossy/kitbag.py note find [<words>] | list [--count | --retired]   [--role --level --kind --load --new --all --when <key> --n <rows>]   # find <words>: best 10 rows (--n 0: all)
  python -X utf8 kitlib/bossy/kitbag.py note show <id> [--level <l>] · bump <id> · retire <id> --why "<why>" [--source owner] · promote <id> --to <level> [--level <from>]
  python -X utf8 kitlib/bossy/kitbag.py note tidy [--apply] [--days <n>]   # /learny: MERGE duplicates, list SIMILAR, EXPIRE notes unused <n> days (default 90,
         once shown-tracking covers them); never a protected, rule or decision note
  python -X utf8 kitlib/bossy/kitbag.py note edit <id> [--text --why --kind --load --role --phase --project --repos --paths --area --cues --short --when | --no-when
         --protect | --no-protect --ok --workspace (with --role: those roles in the kit too)] [--source owner]
  python -X utf8 kitlib/bossy/kitbag.py note why [<id>] [--role <a,b> --phase <p> --project <p>]   # what loads at step 0, what the cap cut
  python -X utf8 kitlib/bossy/kitbag.py note fold (a kit worktree, /learny) · push [--task <id>] (the org repo's notes/; --task: as an MR) · migrate kit|org | memory [<dir>] | repo <spec.json> | rules <file.md>... [--project <p> | --level user] (one-shot; {#id @role,role} items: one note each)
  python -X utf8 kitlib/bossy/kitbag.py note render <repo folder> [--check] [--repo <name>]   # CLAUDE.md (<= 2 KB) + area files from its notes

Kinds: rule, decision, lesson (default), fact, preference. Load: start (default: step 0 of its roles), find (only `note find`), always
(every session: rules/notes/; with roles: their step 0 and the main session's start, never cut), path (a Read or Edit of a matching file, once per agent; a rule: rules/notes/ with paths:),
cue (--cues, comma list of regexes, once per agent: `<rx>` a Bash command, `!<rx>` that command is refused once with the note (a rule that must be
read before it), `task:<rx>` a word of a subagent's prompt, a call's input, a brief or tracker text; --paths too). --short: the line step 0 prints instead of the whole note. Level without --level: owner words (--source owner) -> user, --project -> project, an org term or vendor
word -> org, --workspace -> user, else kit. Org and project notes live only in the private org repo (`note push`); user and machine notes stay on this
machine; --level kit refuses an org term. A kit note saved on the live clone waits in <state>/notes/pending/ (loaded as [new]) until
/learny folds it. save prints SAVED, DUPLICATE (the old note's hits + 1), SIMILAR (near, or the same with another value), LIKE (the nearest others, after a save), ID-TAKEN, CONFLICT? (opposite wording: refused against owner words, else saved and only the winner loads) or REFUSED (org
term, secret, a rule or decision not from the owner: bossy.py decide ask); a SAVED text a retired note held adds REGRESSION <id> (kitty step 7).
Exit codes: 0 ok · 1 refused, similar or not found · 2 usage.
Sections: L37-180 cli · L183-259 lint · L262-359 start-doc shape (errors since WP0b, owner dec-kit-rewrite)
"""
import os
import os.path as osp
import re
import sys

# ---- cli: kitbag.py note <verb>
VALUED = {'--session', '--event', '--role', '--phase', '--project', '--repos', '--paths', '--level', '--kind', '--load', '--id', '--source', '--replaces', '--why', '--text', '--repo', '--area',
          '--workspace', '--when', '--to', '--days', '--run', '--n', '--cues', '--short', '--task'}
FIND_ROWS = 10   # note find <words>: the best-scored rows; --n <rows> (0: all)
SWITCHES = {'--new', '--all', '--count', '--retired', '--protect', '--no-protect', '--ok', '--check', '--no-when', '--apply'}


def _list(v):
    from _kit import notes
    return [x.strip() for x in notes.COMMA.split(v) if x.strip()] if isinstance(v, str) else []


def _session(given):
    """The caller's board session: --session, KIT_SESSION, else the transcript lookup `board beat` uses ('' when none)."""
    if given or os.environ.get('KIT_SESSION'):
        return given or os.environ['KIT_SESSION']
    try:
        from bossy.lib import supervise_report
        return supervise_report.find_caller_session('note save') or ''
    except Exception:
        return ''


def _note_check(kit):
    """body -> prose problems of the templates.md "Writing standards" note row ([] when the row is absent)."""
    try:
        wk, wb = writing_standards(kit)
    except OSError:
        wk, wb = {}, []
    return (lambda body: plugin('prose').prose_check('note', body, wk['note'], wb)) if 'note' in wk else None


def cmd_note(a):
    """CLI handler for the notes store: inject, save, find, list, show, edit, bump, retire, promote, why, fold, tidy, push, migrate, render."""
    from _kit import notes
    flags, rest = parse_opts(a, VALUED)
    verb, args = (rest[0] if rest else ''), rest[1:]
    s = lambda k: flags[k] if isinstance(flags.get(k), str) else ''
    roles, phase, projects, by = _list(flags.get('--role')), s('--phase'), _list(flags.get('--project')), s('--source').split(':')[0] or 'agent'

    def done(res):
        print(res[1], file=sys.stderr if res[0] == 2 else sys.stdout)
        if res[0] == 0 and verb in ('save', 'edit', 'retire', 'promote', 'tidy'):
            notes.view()   # an always note or a path rule reaches new sessions through rules/notes/
        return res[0]
    if verb == 'inject':
        ws = '' if roles else s('--workspace') or os.getcwd()   # an agent: the kit's workspace; no role: a session in another folder
        outside = bool(ws) and not (notes.ws_norm(ws) + '/').startswith(notes.kit_ws() + '/')
        if (s('--event') or 'start') != 'start' or not (roles or outside):   # start is the default event
            print('note inject [--event start] --role <a,b> [--phase <p>] [--project <repos>] · outside the kit workspace: no --role', file=sys.stderr)
            return 2
        from _kit.steps import step_on
        if not step_on('steps.notes.inject'):   # off: agents start with no notes (save, retire and path notes still run)
            print('note inject: steps.notes.inject off: no notes', file=sys.stderr)
            return 0
        over = plugin('modes').run_over(s('--run')) if s('--run') else None   # a workflow agent: the run's pinned settings
        if s('--run') and over is None:
            print(f'note inject --run {s("--run")}: no launch record with pinned settings, live settings apply', file=sys.stderr)
        txt = notes.inject_start(roles, phase, projects, ws=ws, over=over)
        notes.mark_shown(notes.re.findall(r'(?m)^- \[([a-z0-9-]+)\]', txt))   # expiry: a note step 0 shows is in use
        print(txt)
        return 0
    if verb == 'save':
        return done(notes.save(' '.join(args), roles, s('--level'), s('--kind') or 'lesson', s('--load') or 'start', _list(flags.get('--phase')),
                               s('--project'), s('--why'), s('--id'), s('--source') or 'agent', '--new' in flags, s('--replaces'),
                               check=_note_check(KIT_DIR), repos=_list(flags.get('--repos')), globs_=_list(flags.get('--paths')),
                               protect='--protect' in flags, workspace=s('--workspace'), when=_list(flags.get('--when')),
                               session=_session(s('--session')) if not roles and (s('--load') or 'start') == 'start' else '',
                               cues=_list(flags.get('--cues')), short=s('--short')))
    if verb in ('find', 'list'):
        if '--retired' in flags:
            print('\n'.join(x for x in notes.retired()[-50:] if all(w.lower() in x.lower() for w in args)) or 'no retired notes')
            return 0
        found = notes.find(' '.join(args), roles, s('--level'), s('--kind'), s('--load'), 'new' if '--new' in flags else '', '--all' in flags, when=s('--when'))
        if '--count' in flags:
            for lv in notes.LEVELS:
                per = [n for n in found if n['level'] == lv]
                print(f"{lv:<8}{len(per):>4}  " + ' · '.join(f"{ld} {sum(1 for n in per if n['load'] == ld)}" for ld in notes.LOADS))
            return 0
        if verb == 'find' and args:
            notes.mark_shown([n['id'] for n in found[:10]])   # expiry: a find note someone looked up is in use
        u = notes.use()
        cap = int(s('--n')) if s('--n').isdigit() else FIND_ROWS if verb == 'find' and args else 0   # any word matches: 98 rows, 5k tokens (usage -Context 12-19)
        gone = [f"retired: {x}" for x in notes.retired(ids=args)] if verb == 'find' and args else []   # a dropped note is still found by its id
        print('\n'.join(gone + [notes.row(n, u) for n in (found[:cap] if cap else found)] + ([f'({len(found) - cap} more, lower rank: --n 0 for all)']
                                                                                     if cap and len(found) > cap else [])) or 'no note matches')
        return 0 if found or gone else 1
    if verb == 'why':
        if not args and not roles:
            print('note why [<id>] [--role <a,b>]', file=sys.stderr)
            return 2
        print('\n'.join(notes.why(args[0] if args else '', roles, phase, projects)))
        return 0
    if verb == 'fold':
        return done(notes.fold())
    if verb == 'push':
        if '--task' in flags and not (s('--task') or '').strip():   # an unset variable never means the direct push
            print('note push: --task needs a task id', file=sys.stderr)
            return 2
        return done(notes.push(task=s('--task')))
    if verb == 'tidy':
        days = s('--days')
        if days and not days.isdigit():
            print('note tidy [--apply] [--days <n>]', file=sys.stderr)
            return 2
        return done(notes.tidy(int(days or 0), '--apply' in flags))
    if verb == 'migrate' and args[:1] == ['repo']:
        return done(notes.import_repo(args[1] if len(args) > 1 else '', KIT_DIR))
    if verb == 'migrate' and args[:1] == ['rules']:
        return done(notes.migrate_rules(args[1:], s('--project'), KIT_DIR, s('--level')))
    if verb == 'migrate':
        return done(notes.migrate(args[0] if args else '', src=args[1] if len(args) > 1 else ''))
    if verb == 'render':
        if not args:
            print('note render <repo folder> [--check] [--repo <name>]', file=sys.stderr)
            return 2
        return done(notes.render_repo(args[0], '--check' in flags, s('--repo'), KIT_DIR))
    if verb not in ('show', 'edit', 'bump', 'retire', 'promote') or not args:
        print(__doc__, file=sys.stderr)
        return 2
    nid = args[0]
    if verb == 'show':
        n = notes.get(nid, s('--level'))
        if not n:
            print(f'no note {nid}')
            return 1
        print('\n'.join(notes.why(nid)) + '\n' + notes.render(n).rstrip())
        return 0
    if verb == 'bump':
        h = notes.bump(nid)
        print(f'{nid} hits {h}' if h else f'no note {nid}')
        return 0 if h else 1
    if verb == 'retire':
        return done(notes.retire(nid, s('--why'), s('--level'), by=by))
    if verb == 'promote':
        return done(notes.promote(nid, s('--to'), s('--level'), by=by))
    ch = dict(text=s('--text'), why=s('--why'), kind=s('--kind') or None, load=s('--load') or None, roles=roles or None,
              phases=_list(flags.get('--phase')) or None, project=s('--project') or None, area=notes.proj_slug(s('--area')) if '--area' in flags else None,
              repos=_list(flags.get('--repos')) or None, paths=_list(flags.get('--paths')) or None,
              workspace=osp.abspath(s('--workspace')).replace('\\', '/') if s('--workspace') else None,
              cues=_list(flags.get('--cues')) or None, short=s('--short') or None,
              when=[] if '--no-when' in flags else _list(flags.get('--when')) or None,
              protect=True if '--protect' in flags else False if '--no-protect' in flags else None, status='ok' if '--ok' in flags else None)
    return done(notes.edit(nid, s('--level'), by=by, **ch))


# ---- lint: NOTE-SCHEMA, NOTE-CAP, NOTE-CONFLICT, MODE-TAG, the note prose cap (NOTE-ORG: kitbag.py arch lint, with the org terms)
def mode_tag(k, when):
    """MODE-TAG problems of a note's `when`: a key no registry entry, kit.example.json sample or configuration.md row names, or a value
    outside the registry key's modes (a typo would load the note never or always)."""
    from _kit import notes
    reg, ex = notes._defaults(k.dir)
    doc = (k.texts.get('skills/crafty/references/configuration.md') or '') + (k.texts.get('skills/crafty/references/settings-keys.md') or '')
    out = []
    for c in when or []:
        key, _, vals = notes.when_parse(c) or ('', False, [])
        e, base = (reg.get(key) if isinstance(reg.get(key), dict) else None), key.split('[].')[0]   # repos[].localTest: the list must exist
        if key and not e and notes.config.cfg_at(ex, base) is None and f'`{base}`' not in doc:
            out.append(f'when {c}: {key} is no setting (steps.registry.json, kit.example.json, configuration.md)')
        modes = [str(m).lower() for m in (e or {}).get('modes') or (['true', 'false'] if (e or {}).get('type') == 'boolean' else [])]
        bad = [v for v in vals if modes and v != '*' and v not in modes]
        if bad:
            out.append(f"when {c}: {', '.join(bad)} is not a value of {key} ({' | '.join(modes)})")
        if (e or {}).get('type') == 'map' and vals != ['*']:
            out.append(f'when {c}: {key} is a map: only =* / !=* (set / unset)')
    return out



def lint_hook(k, problems, flags):
    """Lint hook: every tracked kit note has the note shape, fits the prose cap, and no role matches more start notes than the cap."""
    from _kit import notes
    check, per = _note_check(k.dir), {}
    for f in sorted(x for x in k.repo_files if x.startswith('notes/')):
        n = notes.parse(read(osp.join(k.dir, f)))
        bad = ('no front matter with an id' if not n else f"id {n['id']} is not the file name" if f != f"notes/{n['id']}.md"
               else f"kind {n['kind']}" if n['kind'] not in notes.KINDS else f"load {n['load']}" if n['load'] not in notes.LOADS
               else 'a start note without roles' if n['load'] == 'start' and not n['roles'] else 'a path note without paths' if n['load'] == 'path' and not n['paths']
               else 'a kit note with a project or repos' if n['project'] or n['repos'] else notes.when_refused(n['when'], n['load']) or notes.cues_bad(n))
        if bad:
            problems.append(('NOTE-SCHEMA', f, f'{bad}: kitbag.py note save / edit write the shape'))
            continue
        problems.extend(('MODE-TAG', f, w) for w in mode_tag(k, n['when']))
        if n['conflicts']:
            problems.append(('NOTE-CONFLICT', f, f"says the opposite of {', '.join(n['conflicts'])}: retire the wrong one (note retire <id> --why ...; owner words win)"))
        problems.extend(('PROSE', f, f'note: {p_}') for p_ in (check(n['body']) if check else []))
        for r in n['roles'] if n['load'] == 'start' else []:
            per[r] = per.get(r, 0) + 1
    for f in sorted(x for x in k.files if x.endswith('.md')):   # `<!-- when -->` blocks: ROUTER.md only (health renders them)
        tags, text = notes.re.findall(r'<!-- when ([^>]+?) -->', k.texts.get(f) or ''), k.texts.get(f) or ''
        if tags and f != 'ROUTER.md':
            problems.append(('MODE-TAG', f, 'a when block outside ROUTER.md (only health renders them): mode-only text -> kitbag.py note save --when'))
        elif tags and len(tags) != text.count('<!-- /when -->'):
            problems.append(('MODE-TAG', f, f"{len(tags)} when blocks, {text.count('<!-- /when -->')} closing markers"))
        elif tags:
            problems.extend(('MODE-TAG', f, w) for t in tags for w in mode_tag(k, [c.strip() for c in t.split(',')]))
    for r, c in sorted(per.items()):
        if c > notes.ROLE_CAP:
            problems.append(('NOTE-CAP', f'notes/ (role {r})', f'{c} start notes (cap {notes.ROLE_CAP}): retire the least-hit ones '
                             f'(kitbag.py note list --role {r} --load start --level kit, note retire <id> --why ...)'))
    problems.extend(doc_warns(k))
    problems.extend(compact_warns(k))


START_DOC = ('AGENTS.md', 'agents/', 'skills/')   # skills/: SKILL.md only; ROUTER.md: mode-only text in `when` blocks (MODE-TAG)


def warn_hook(k):
    """MODE-UNTAGGED (WARN): a start-loaded line names a registry key with one of its non-default values, or a map key (set = a mode):
    mode-only text belongs in a `--when` note."""
    import re
    from _kit import notes
    reg = notes._defaults(k.dir)[0]
    pairs = [(key, str(m)) for key, e in reg.items() if isinstance(e, dict) for m in e.get('modes') or [] if m != e.get('default')]
    maps = [key for key, e in reg.items() if isinstance(e, dict) and e.get('type') == 'map']
    out = []
    for f in sorted(x for x in k.files if x.startswith(START_DOC) and x.endswith('.md') and (not x.startswith('skills/') or x.endswith('/SKILL.md'))):
        for i, ln in enumerate((k.texts.get(f) or '').splitlines(), 1):
            hit = next((f'{key}: {m}' for key, m in pairs if key in ln and re.search(rf'(?<![\w-]){re.escape(m)}(?![\w-])', ln)), '') or \
                next((f'{key} (set)' for key in maps if f'`{key}`' in ln), '')
            if hit:
                out.append(('MODE-UNTAGGED', f'{f}:{i}', f'names {hit} (not the default): mode-only text -> a note (kitbag.py note save --when)'))
    return out


# ---- start-doc shape (errors since WP0b, owner dec-kit-rewrite): FLOW-LITERAL, AGENT-BLOCK, SKILL-NAME, DUP-FACT
FLOW_RUN, DUP_WORDS = 3, 8   # stages in one `->` chain that restate the FLOW line; words in a sentence two start docs repeat
AGENT_BLOCKS = (('**Kind**',), ('**Load first:**',), ('## Steps', '## Rules'), ('**Finish:**',))   # the `kitbag.py new agent` stub's order


def compact_warns(k):
    """COMPACT-PIECE: the Compact instructions of CLAUDE.md and the agent files, their kinds and step keys against compact.json (lib/compact.py lint)."""
    if 'kitlib/bossy/compact.json' not in k.files:
        return []
    from bossy.lib import compact
    return [('COMPACT-PIECE', f, why) for f, why in compact.lint(k.dir)]


def _start_files(k):
    return sorted(f for f in k.files if f in ('AGENTS.md', 'ROUTER.md') or (f.endswith('.md') and (f.startswith('agents/') or (f.startswith('skills/') and f.endswith('/SKILL.md')))))


def _body(text):
    """(text without front matter, its first line number)."""
    m = re.match(r'---\r?\n.*?\r?\n---\r?\n', text, re.S)
    return (text[m.end():], text[:m.end()].count('\n') + 1) if m else (text, 1)


def _flow_terms(k):
    """Stage words of every flow label (steps.registry.json label, _flow): 'local loop', 'local', 'goals doc', 'goals', 'review' ..."""
    from _kit import jsonio
    reg = jsonio.read_json(osp.join(k.dir, 'kitlib', 'bossy', 'steps.registry.json'), {}) or {}
    labels = [e['label'] for e in list((reg.get('steps') or {}).values()) + list((reg.get('_flow') or {}).values()) if isinstance(e, dict) and e.get('label')]
    texts = [t for lb in labels for t in ([lb] if isinstance(lb, str) else [v for x, v in lb.items() if not x.startswith('_') and isinstance(v, str)])]
    heads = {re.split(r'[(\[,]', p)[0].strip().lower() for t in texts for p in t.split('->') if p.strip()}
    return sorted({h for h in heads if h} | {h.split()[0] for h in heads if h}, key=len, reverse=True)


def _literal_keys(k):
    """[(key, default text)]: number keys (params.registry.json, steps number leaves) and mode leaves with a default other than on / off."""
    from _kit import jsonio, notes
    reg = notes._defaults(k.dir)[0]
    pr = (jsonio.read_json(osp.join(k.dir, 'kitlib', 'bossy', 'params.registry.json'), {}) or {}).get('params') or {}
    out = [(key, str(e['default'])) for key, e in reg.items() if isinstance(e, dict) and (e.get('type') == 'number' or e.get('modes'))
           and str(e.get('default')) not in ('on', 'off', 'True', 'False', '', 'None')]
    out += [(key, m.group(1).rstrip('0').rstrip('.') if '.' in m.group(1) else m.group(1)) for key, s in pr.items() if (m := re.search(r'\bdefault=([\d.]+)', str(s)))]
    return out


def doc_warns(k):
    """FLOW-LITERAL: a start doc restates the flow (FLOW_RUN stages chained by `->`) or a key beside its literal value (ROUTER.md:
    outside `when` blocks); AGENT-BLOCK: an agent file's blocks off the stub's order; SKILL-NAME: a SKILL.md front-matter name or
    `-Skill` that is not its folder / a manifest or linked org skill name; DUP-FACT: a sentence of DUP_WORDS+ words in two start docs (one owner, a pointer)."""
    from _kit import notes
    terms = _flow_terms(k)
    term_rx = re.compile(r'(?i)(?<![\w-])(?:' + '|'.join(re.escape(t) for t in terms) + r')(?![\w])') if terms else None
    keys, man = _literal_keys(k), notes._defaults(k.dir)[1].get('_manifest') or {}
    linked = {n for n in getattr(k, 'org_skills', []) if f'skills/{n}' in k.local_only}   # org skills setup links into skills/: no manifest row
    names = set(man.get('skills') or []) | set(man.get('agents') or {}) | linked
    out, seen = [], {}
    for f in _start_files(k):
        text = k.texts.get(f) or ''
        body, first = _body(notes.WHEN_BLOCK.sub(lambda m: '\n' * m.group(0).count('\n'), text) if f == 'ROUTER.md' else text)
        lines = body.splitlines()
        for i, ln in enumerate(lines, first):
            segs = ln.split('->')
            run = best = 0
            for s in segs:
                run = run + 1 if term_rx and term_rx.match(s.strip(' `*_')) else 0   # a segment that starts with a stage
                best = max(best, run)
            if len(segs) > 2 and best >= FLOW_RUN:
                out.append(('FLOW-LITERAL', f'{f}:{i}', f'{best} flow stages chained: the FLOW line renders them (kitbag.py flow --steps dev|test); name a stage or its key'))
            near = lambda key, v: re.search(rf'{re.escape(key)}`?\s*[:=]\s*`?{re.escape(v)}(?![\w-])|(?<![\w.-]){re.escape(v)}(?![\w-])(?:\s+\w+)?\s*\(`{re.escape(key)}', ln)   # the value beside its key
            hit = next(((key, v) for key, v in keys if key in ln and near(key, v)), None)
            if hit:
                out.append(('FLOW-LITERAL', f'{f}:{i}', f'names {hit[0]} with its value {hit[1]}: name the key only (its value varies by layer and mode)'))
        if f.startswith('agents/'):
            at = [min([body.find(x) for x in alts if x in body] or [-1]) for alts in AGENT_BLOCKS]
            miss = [' / '.join(alts) for alts, p in zip(AGENT_BLOCKS, at) if p < 0]
            if miss or at != sorted(at):
                out.append(('AGENT-BLOCK', f, (f"no {', '.join(miss)}" if miss else 'blocks out of order') + ': **Kind**, **Load first:**, ## Steps / ## Rules, **Finish:** in that order (kitbag.py new agent stub)'))
        if f.startswith('skills/'):
            folder, nm = f.split('/')[1], re.search(r'(?m)^name:\s*(\S+)', text[:text.find('\n---', 4)] if text.startswith('---') else '')
            if not nm or nm.group(1) != folder or folder not in names:
                out.append(('SKILL-NAME', f, f"front-matter name {nm.group(1) if nm else '(none)'}: the folder {folder}" + ('' if folder in names else ', and _manifest.skills names it')))
            for m in re.finditer(r'-Skill ([\w-]+)', text):
                if m.group(1) not in names | {folder}:
                    out.append(('SKILL-NAME', f'{f}:{text.count(chr(10), 0, m.start()) + 1}', f'-Skill {m.group(1)}: no skill or agent of that name (the folder: {folder})'))
        no_code = re.sub(r'```.*?```', lambda m: '\n' * m.group(0).count('\n'), body, flags=re.S)
        for i, ln in enumerate(no_code.splitlines(), first):
            for s in [] if ln.startswith('**Files**') else re.split(r'(?<=[.;!?])\s+', ln.strip(' -|#>*0123456789.')):
                norm = ' '.join(re.sub(r'[^a-z0-9<>/.-]+', ' ', s.lower()).split()).strip(' .')
                if len(norm.split()) >= DUP_WORDS:
                    seen.setdefault(norm, {}).setdefault(f, i)
    for norm, at in seen.items():
        if len(at) > 1:
            (f0, l0), rest = sorted(at.items())[0], sorted(at)[1:]
            out.append(('DUP-FACT', f'{f0}:{l0}', f"\"{norm[:70]}...\" also in {', '.join(rest)}: one owner file, a pointer (<file> \"<heading>\") elsewhere"))
    return out


COMMANDS = {'note': cmd_note}
ARGS = {'note': (SWITCHES, VALUED, False)}
