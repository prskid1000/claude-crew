"""kitbag_note.py (plugin): the notes CLI - one fact per file, levels kit < org < project < user < machine, loaded by scope (_kit/notes.py).

  python -X utf8 kitlib/bossy/kitbag.py note inject [--event start] --role <a,b> [--phase code|local|ship] [--project <repos>] [--run <run>[/<area>]]   # step 0 (--run: `when` reads the run's pinned settings)
  python -X utf8 kitlib/bossy/kitbag.py note inject --event start [--workspace <dir>]   # a session outside the kit's workspace (default: the cwd)
  python -X utf8 kitlib/bossy/kitbag.py note save "<fact>" [--role <a,b>; default: the caller's board session type (--session <tok> | KIT_SESSION | found)] [--why <reason>] [--level kit|org|project|user|machine] [--kind <k>] [--load <l>]
         [--phase <a,b>] [--project <p>] [--repos <a,b> --paths <repo-relative globs>] [--id <id>] [--source owner|retro|agent] [--new | --replaces <id>]
         [--protect (owner words)] [--workspace <dir> (a user or machine fact of one folder outside the kit's workspace)]
         [--when <key>=<v>[|<v>],<key>!=<v> (a start note that loads only while the settings hold; values compared as text,
          booleans true|false; * = set; <list>[].<field>: any row's value; a key set nowhere or unreadable: loads)]
  python -X utf8 kitlib/bossy/kitbag.py note find [<words>] | list [--count | --retired]   [--role --level --kind --load --new --all --when <key> --n <rows>]   # find <words>: best 20 rows (--n 0: all)
  python -X utf8 kitlib/bossy/kitbag.py note show <id> [--level <l>] · bump <id> · retire <id> --why "<why>" [--source owner] · promote <id> --to <level> [--level <from>]
  python -X utf8 kitlib/bossy/kitbag.py note tidy [--apply] [--days <n>]   # /learny: MERGE duplicates, list SIMILAR, EXPIRE notes unused <n> days (default 90,
         once shown-tracking covers them); never a protected, rule or decision note
  python -X utf8 kitlib/bossy/kitbag.py note edit <id> [--text --why --kind --load --role --phase --project --repos --paths --area --when | --no-when
         --protect | --no-protect --ok --workspace (with --role: those roles in the kit too)] [--source owner]
  python -X utf8 kitlib/bossy/kitbag.py note why [<id>] [--role <a,b> --phase <p> --project <p>]   # what loads at step 0, what the cap cut
  python -X utf8 kitlib/bossy/kitbag.py note fold (a kit worktree, /learny) · push (the org repo's notes/) · migrate kit|org | memory [<dir>] | repo <spec.json> | rules <file.md>... [--project <p> | --level user] (one-shot; {#id @role,role} items: one note each)
  python -X utf8 kitlib/bossy/kitbag.py note render <repo folder> [--check] [--repo <name>]   # CLAUDE.md (<= 2 KB) + area files from its notes

Kinds: rule, decision, lesson (default), fact, preference. Load: start (default: step 0 of its roles), find (only `note find`), always
(every session: rules/notes/; with roles: their step 0 and the main session's start, never cut), path (a Read or Edit of a matching file, once per agent; a rule: rules/notes/ with paths:). Level without --level: owner words (--source owner) -> user, --project -> project, an org term or vendor
word -> org, --workspace -> user, else kit. Org and project notes live only in the private org repo (`note push`); user and machine notes stay on this
machine; --level kit refuses an org term. A kit note saved on the live clone waits in <state>/notes/pending/ (loaded as [new]) until
/learny folds it. save prints SAVED, DUPLICATE (the old note's hits + 1), SIMILAR, ID-TAKEN, CONFLICT? (opposite wording: refused against owner words, else saved and only the winner loads) or REFUSED (org
term, secret, a rule or decision not from the owner: bossy.py decide ask); a SAVED text a retired note held adds REGRESSION <id> (kitty step 7).
Exit codes: 0 ok · 1 refused, similar or not found · 2 usage.
Sections: L33-167 cli · L170-248 lint
"""
import os
import os.path as osp
import sys

# ---- cli: kitbag.py note <verb>
VALUED = {'--session', '--event', '--role', '--phase', '--project', '--repos', '--paths', '--level', '--kind', '--load', '--id', '--source', '--replaces', '--why', '--text', '--repo', '--area',
          '--workspace', '--when', '--to', '--days', '--run', '--n'}
FIND_ROWS = 20   # note find <words>: the best-scored rows; --n <rows> (0: all)
SWITCHES = {'--new', '--all', '--count', '--retired', '--protect', '--no-protect', '--ok', '--check', '--no-when', '--apply'}


def _list(v):
    return [x.strip() for x in str(v).split(',') if x.strip()] if isinstance(v, str) else []


def _session(given):
    """The caller's board session: --session, KIT_SESSION, else the transcript lookup `board beat` uses ('' when none)."""
    if given or os.environ.get('KIT_SESSION'):
        return given or os.environ['KIT_SESSION']
    try:
        from crafty.lib import supervise_report
        return supervise_report.find_caller_session('note save') or ''
    except Exception:
        return ''


def _note_check(kit):
    """body -> prose problems of the templates.md "Writing standards" note row ([] when the row is absent)."""
    try:
        wk, wb = writing_standards(kit)
    except OSError:
        wk, wb = {}, []
    return (lambda body: prose_check('note', body, wk['note'], wb)) if 'note' in wk else None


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
                               session=_session(s('--session')) if not roles and (s('--load') or 'start') == 'start' else ''))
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
        print('\n'.join([notes.row(n, u) for n in (found[:cap] if cap else found)] + ([f'({len(found) - cap} more, fewer words matched: --n 0 for all)']
                                                                                     if cap and len(found) > cap else [])) or 'no note matches')
        return 0 if found else 1
    if verb == 'why':
        if not args and not roles:
            print('note why [<id>] [--role <a,b>]', file=sys.stderr)
            return 2
        print('\n'.join(notes.why(args[0] if args else '', roles, phase, projects)))
        return 0
    if verb in ('fold', 'push'):
        return done(getattr(notes, verb)())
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
              when=[] if '--no-when' in flags else _list(flags.get('--when')) or None,
              protect=True if '--protect' in flags else False if '--no-protect' in flags else None, status='ok' if '--ok' in flags else None)
    return done(notes.edit(nid, s('--level'), by=by, **ch))


# ---- lint: NOTE-SCHEMA, NOTE-CAP, NOTE-CONFLICT, MODE-TAG, the note prose cap (NOTE-ORG: kitbag.py arch lint, with the org terms)
def mode_tag(k, when):
    """MODE-TAG problems of a note's `when`: a key no registry entry, kit.example.json sample or configuration.md row names, or a value
    outside the registry key's modes (a typo would load the note never or always)."""
    from _kit import notes
    reg, ex = notes._defaults(k.dir)
    doc = k.texts.get('skills/crafty/references/configuration.md') or ''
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
               else 'a kit note with a project or repos' if n['project'] or n['repos'] else notes.when_refused(n['when'], n['load']))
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


COMMANDS = {'note': cmd_note}
ARGS = {'note': (SWITCHES, VALUED, False)}
