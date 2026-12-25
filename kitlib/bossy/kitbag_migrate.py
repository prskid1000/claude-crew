"""kitbag_migrate.py (plugin): the one-time config and install migrations (kitbag.py migrate; .githooks/post-merge runs it after a pull).

  python -X utf8 kitlib/bossy/kitbag.py migrate   # retired install records out, renamed keys, configVersion
Exit codes: 0 ok · 1 a step failed.
Sections: L8-291 migrate
"""

# ---- migrate: one-time cleanup of the retired local-install path (2026-11-14); .githooks/post-merge runs it after a pull
BLOCK_LINE = re.compile(r'^# kitbag (\w+) (\S+)$')   # `# kitbag <marker> <part>` ... `# kitbag <marker> end` blocks in .git/info/exclude

def retire_ports(kit):
    """One-time (owner 2026-11-27: Claude Code only): the workspace copies the retired port deploy wrote, by its manifest
    <state>/ports-deployed.json: a file whose sha256 still matches goes, an edited one is kept and named; then its skill
    links, the emptied folders and the manifest. [what it did]."""
    import hashlib
    pm, out = osp.join(kit, '.state', 'ports-deployed.json'), []
    if osp.basename(osp.normpath(kit)) != '.claude' or not osp.isfile(pm):
        return out
    ws = osp.dirname(osp.normpath(osp.abspath(kit)))
    files = (load_json(pm)[0] or {}).get('files') or {}
    tops = sorted({r.split('/')[0] for r in files if '/' in r and r.startswith('.')} | {'.agents'})   # the port folders it wrote
    for rel, sha in sorted(files.items()):
        p = osp.normpath(osp.join(ws, rel))
        if osp.commonpath([ws, p]) != ws or not osp.isfile(p):
            continue
        with open(p, 'rb') as fh:
            same = hashlib.sha256(fh.read()).hexdigest() == sha
        if same:
            os.remove(p)
            out.append(f'<workspace>/{rel}: removed (retired port)')
        else:
            out.append(f'<workspace>/{rel}: kept (edited since the deploy): delete it by hand')
    sk = osp.join(ws, '.agents', 'skills')
    for n in (os.listdir(sk) if osp.isdir(sk) else []):
        q = osp.join(sk, n)
        if osp.islink(q) or osp.realpath(q) != osp.abspath(q):   # a link or junction only: never the skill it points to
            os.rmdir(q) if os.name == 'nt' else os.unlink(q)
    for top in tops:
        for r, _, _ in sorted(os.walk(osp.join(ws, top)), key=lambda x: -len(x[0])):
            with contextlib.suppress(OSError):
                os.rmdir(r)
    os.remove(pm)
    return out + ['ports-deployed.json: removed']

def unload_standing_rules(kit):
    """The approved rules no longer load in every session (owner dec-move-2): their old rules/ file goes, the store stays."""
    from bossy.lib import decide_rules
    return ['rules/standing-rules.local.md: removed (rules stay in force: bossy.py decide rules)'] if decide_rules.drop_rules_md() else []

def stamp_standing_rules(kit):
    """Standing rules approved before they were keyed to a person: this kit's person (owner 2026-12-01: never a teammate's kit)."""
    p = kit_path('standing-rules')
    d = state_read(p) or {}
    rules = d.get('rules') or []
    todo = [r for r in rules if isinstance(r, dict) and not r.get('person')]
    if not todo:
        return []
    from bossy.lib.outcomes import person_id   # O9: the id rule checks read (a kit.local-only owner stamped another id)
    me = person_id()
    for r in todo:
        r['person'] = me
    state_write(p, {'rules': rules})
    return [f'standing rules: {len(todo)} keyed to this kit\'s person']

def shelve_pauses(kit):
    """Resumed pauses (stops took their place, 2026-12-23) into <state>/pauses/resumed: each tool call's stop check read them all. An open one stays."""
    d, n = kit_path('pauses'), 0
    for f in sorted(os.listdir(d)) if osp.isdir(d) else []:
        if f.endswith('.json') and (load_json(osp.join(d, f))[0] or {}).get('state') == 'resumed':
            os.makedirs(osp.join(d, 'resumed'), exist_ok=True)
            os.replace(osp.join(d, f), osp.join(d, 'resumed', f))
            n += 1
    return [f'pauses: {n} resumed one(s) moved to pauses/resumed'] if n else []

SPLIT_INSTALLS = (('skills/pokey/node_modules', 'kitlib/pokey/node_modules'), ('skills/pokey/package-lock.json', 'kitlib/pokey/package-lock.json'))

def move_split_installs(kit):
    """The skill split (code -> kitlib/): untracked installs follow their package.json; a held folder (Windows lock) waits for the next run."""
    done = []
    for old, new in SPLIT_INSTALLS:
        src, dst = osp.join(kit, *old.split('/')), osp.join(kit, *new.split('/'))
        if osp.lexists(src) and not osp.lexists(dst) and osp.isdir(osp.dirname(dst)):
            try:
                os.replace(src, dst)
                done.append(f'{old} -> {new}')
            except OSError as e:
                print(f'kitbag migrate: {old} not moved ({e.strerror}): runs again after the next pull', file=sys.stderr)
    return done

def cmd_migrate(a):
    """kitbag.py migrate: drops the retired install blocks from .git/info/exclude (shared by every worktree), deletes the
    files they listed that git no longer tracks (never a kit.local.json localOnly path), the install-use stamps
    (<state>/extras-used) and this kit's kit.local.json key named after the blocks' marker; the retired port copies
    (retire_ports). Idempotent; silent when done."""
    kit, done = KIT_DIR, []
    done += move_split_installs(kit)
    done += retire_ports(kit)
    done += stamp_standing_rules(kit)
    done += unload_standing_rules(kit)
    done += shelve_pauses(kit)
    rc, ex, _ = git(kit, 'rev-parse', '--path-format=absolute', '--git-path', 'info/exclude', timeout=20)   # param-ok: hang bound
    lines = read(ex).split('\n') if rc == 0 and ex and osp.isfile(ex) else []
    keep, listed, markers, inside = [], [], set(), False
    for line in lines:
        m = BLOCK_LINE.match(line.strip())
        if m:
            markers.add(m.group(1))
            inside = m.group(2) != 'end'
            continue
        if inside and line.strip():
            listed.append(line.strip().lstrip('/'))
            continue
        inside = False
        keep.append(line)
    cfg_path = osp.join(kit, 'skills', 'crafty', 'kit.local.json')   # layer-ok: migrate rewrites the machine layer file
    cfg, cfg_err = load_json(cfg_path) if osp.isfile(cfg_path) else ({}, None)
    rc_ls, ls, _ = git(kit, 'ls-files')
    if listed and (rc_ls or not ls.strip() or cfg_err or not isinstance(cfg, dict)):   # never guess what is tracked or local-only
        print('kitbag migrate: git ls-files or kit.local.json unreadable: nothing changed (run it again)', file=sys.stderr)
        return 1
    cfg = cfg if isinstance(cfg, dict) else {}
    local = [str(p).replace('\\', '/').strip('/') for p in (cfg.get('localOnly') or [])]
    now, root = set(ls.split('\n')), osp.abspath(kit)
    for rel in sorted(set(listed)):
        path = osp.abspath(osp.join(kit, rel))
        if rel in now or any(rel == p or rel.startswith(p + '/') or fnmatch.fnmatch(rel, p) for p in local) or \
           osp.commonpath([root, path]) != root or not osp.isfile(path):
            continue
        os.remove(osp.join(kit, rel))
        d = osp.dirname(osp.join(kit, rel))
        while osp.normcase(d) != osp.normcase(kit) and osp.isdir(d) and not os.listdir(d):
            os.rmdir(d)
            d = osp.dirname(d)
        done.append(f'{rel}: removed (no longer part of the kit)')
    stamps = osp.join(kit, MAP.get('stateDir', '.state'), 'extras-used')
    if osp.isdir(stamps):
        shutil.rmtree(stamps, ignore_errors=True)
        done.append(f'{osp.relpath(stamps, kit)}: removed')
    keys = [k for k in (x[:-1] + 'ies' if x.endswith('y') else x + 's' for x in sorted(markers)) if k in cfg]   # the list named after a marker
    if keys:
        for key in keys:
            cfg.pop(key)
            done.append(f'skills/crafty/kit.local.json: key "{key}" removed')
        jsonio.rewrite_json(cfg_path, cfg)
    if markers:   # last: a failed step above leaves the blocks for the next run
        with open(ex + '.tmp', 'w', encoding='utf-8', newline='\n') as fh:
            fh.write('\n'.join(keep).rstrip('\n') + '\n')
        os.replace(ex + '.tmp', ex)
        done.insert(0, f'.git/info/exclude: {len(listed)} install line(s) dropped')
    if osp.isfile(cfg_path):
        bad, added = migrate_config(cfg_path)
        if bad:
            print(f'kitbag migrate: {bad}: configVersion unchanged (run it again)', file=sys.stderr)
            return 1
        done += [f'skills/crafty/kit.local.json: "{k}" set to the pre-{CONFIG_VERSION} default' for k in added]
    for fname in ('kit.local.json', PERSONAL_JSON):
        p = local_config_path(kit, fname)
        done += [f'{fname}: "{o}" renamed to "{n}"' for o, n in (rename_keys(p) if p and osp.isfile(p) else [])]
    for x in done:
        print(f'kitbag migrate: {x}')
    return 0

# Changed defaults: a kit.local.json older than a version gets, once, the value that reproduced the old default for each key it
# does not set; a new one (setup -WriteLocal: kit.example.json) starts at CONFIG_VERSION. Only kit-shaped rows ship here; an org's
# own old values (hosts, branch names, stack, tracker patterns) go in the git-ignored LEGACY_LOCAL next to kit.local.json.
CONFIG_VERSION = 5
# legacy-defaults:start
LEGACY_DEFAULTS = {   # version -> {dotted key -> the default before it} (skills/crafty/references/configuration.md has today's)
    2: {
        'process.gates': {'promote': 'builtin:testingDocs', 'merge': 'builtin:testingDocs', 'finish': 'builtin:testingDocs', 'mrBody': 'builtin:testingDocs', 'bugFix': 'builtin:reproRow'},
        'mr.footer': '\U0001f916 Generated with [Claude Code](https://claude.com/claude-code)',
        'deploy.ssh.manager': 'systemd',
        'deploy.ssh.sudo': True,
        'api.tokenFields': ['access_token'],
        'localEnv.defaultService': 'api',
        'localEnv.defaults.db.cascadeGuard': True,
    },
    3: {
        'tests.fallbackRunner': 'spec',
        'build.mavenOffline': True,
    },
    4: {
        'budget.agentCap.devy': 0,
    },
    5: {   # owner 2026-12-02: cloud handoff 400k for every role
        'budget.agentCap.default': 0,
        'budget.agentCap.devy': 200000,
    },
}
# legacy-defaults:end
LEGACY_LOCAL = 'migrate.legacy.local.json'   # {"<version>": {"<dotted key>": value}}: merged over LEGACY_DEFAULTS

def legacy_rows(path, since):
    """[(dotted, value)] of every version above `since`: LEGACY_DEFAULTS, then the org's LEGACY_LOCAL beside `path` (error, rows)."""
    rows = {}
    extra, err = load_json(osp.join(osp.dirname(path), LEGACY_LOCAL)) if osp.isfile(osp.join(osp.dirname(path), LEGACY_LOCAL)) else ({}, None)
    if err or not isinstance(extra, dict):
        return f'{LEGACY_LOCAL} unreadable', []
    for ver in sorted({int(v) for v in list(LEGACY_DEFAULTS) + [x for x in extra if str(x).isdigit()]}):
        if since < ver <= CONFIG_VERSION:
            for k, v in {**(LEGACY_DEFAULTS.get(ver) or {}), **(extra.get(str(ver)) if isinstance(extra.get(str(ver)), dict) else {})}.items():
                rows.setdefault(k, v)   # a key two versions changed: the oldest default is the file's
    return None, list(rows.items())

def rename_keys(path):
    """[(old, new)] moved in a layer file: a merged setting's old name (params.registry.json _renamed, step leaf aliases) -> its new one; a set new key wins."""
    from _kit import steps as kit_steps
    cfg, err = load_json(path)
    ren = {**kit_steps.renames(KIT_DIR), **((load_json(osp.join(KIT_DIR, PARAMS_JSON))[0] or {}).get('_renamed') or {})}
    if err or not isinstance(cfg, dict) or not ren:
        return []
    moved = []
    for old, new in ren.items():
        *op, ol = old.split('.')
        par = _dot(cfg, '.'.join(op)) if op else cfg
        *np_, nl = new.split('.')
        if not isinstance(par, dict) or ol not in par or not all(isinstance(_dot(cfg, '.'.join(np_[:i + 1])), (dict, type(None))) for i in range(len(np_))):
            continue   # nothing to move, or a scalar where the new key's object is due: left for SET-RENAMED
        if _dot(cfg, new) is not None and _dot(cfg, new) != par[ol]:
            continue   # both set, different: never dropped; SET-RENAMED stays
        v, cur = par.pop(ol), cfg
        for part in np_:
            cur = cur.setdefault(part, {})
        cur.setdefault(nl, v)
        for i in range(len(op), 0, -1):   # an emptied old section goes too
            up = _dot(cfg, '.'.join(op[:i - 1])) if i > 1 else cfg
            if isinstance(up, dict) and up.get(op[i - 1]) == {}:
                up.pop(op[i - 1])
        moved.append((old, new))
    for old, news in kit_steps.splits(KIT_DIR).items():   # one old key -> each leaf's mapped value (docs.testingDocs -> steps.docs.*)
        *op, ol = old.split('.')
        par = _dot(cfg, '.'.join(op)) if op else cfg
        if not isinstance(par, dict) or par.get(ol) is None:
            continue
        got = [(n, v) for n in news if _dot(cfg, n) is None and (v := kit_steps.split_value(n, par[ol], KIT_DIR)) is not None]
        if any(not isinstance(_dot(cfg, '.'.join(n.split('.')[:i + 1])), (dict, type(None))) for n, _ in got for i in range(n.count('.'))):
            continue   # a scalar where a leaf's object is due: left for SET-RENAMED
        par.pop(ol)
        for n, v in got:
            *np_, nl = n.split('.')
            cur = cfg
            for part in np_:
                cur = cur.setdefault(part, {})
            cur[nl] = v
        for i in range(len(op), 0, -1):
            up = _dot(cfg, '.'.join(op[:i - 1])) if i > 1 else cfg
            if isinstance(up, dict) and up.get(op[i - 1]) == {}:
                up.pop(op[i - 1])
        moved.append((old, ', '.join(f'{n}={json.dumps(v)}' for n, v in got) or 'the defaults'))
    if moved:
        jsonio.rewrite_json(path, cfg)
    return moved

def migrate_config(path):
    """(error, [dotted keys added]): the legacy rows of each version above the file's configVersion; keys it sets win."""
    cfg, err = load_json(path)
    if err or not isinstance(cfg, dict):
        return f'{osp.basename(path)} unreadable', []
    since = int(cfg.get('configVersion') or 1)
    if since >= CONFIG_VERSION:
        return None, []
    err, rows = legacy_rows(path, since)
    if err:
        return err, []
    added = []
    for dotted, value in rows:
        if dotted.split('.')[0] in ('localEnv', 'masking') and 'localEnv' not in cfg:   # no local env: nothing used them
            continue
        cur, parts = cfg, dotted.split('.')
        for part in parts[:-1]:
            if not isinstance(cur.get(part), dict):
                if part in cur:   # a scalar where an object is due: the clone's own choice, left alone
                    cur = None
                    break
                cur[part] = {}
            cur = cur[part]
        if cur is None:
            continue
        if parts[-1] not in cur:
            cur[parts[-1]] = value
            added.append(dotted)
        elif isinstance(value, dict) and isinstance(cur[parts[-1]], dict) and dotted not in USER_MAPS:   # a partial object: its missing fields
            for k, v in value.items():
                if k not in cur[parts[-1]]:
                    cur[parts[-1]][k] = v
                    added.append(f'{dotted}.{k}')
    cfg['configVersion'] = CONFIG_VERSION
    jsonio.rewrite_json(path, cfg)
    return None, added

COMMANDS = {'migrate': cmd_migrate}
