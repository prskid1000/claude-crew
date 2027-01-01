"""The Liquibase migration adapter (kind migration, name liquibase): registers its verbs with
_kit.adapters (crafty check -Step migrations; envy imports crafty.lib.<tool> on use). Verbs take one dict `a`:
  check {top, dir, since, show} -> exit code (devtools.py lbcheck per master) · discover {e, dirs, registry} -> one set
  pendingSql {e, set, out} / tag / rollback {e, set, tag} -> None | error · resetEdited {e, envRepos, cur, newLayers} -> notes
  missingRoutines {e, schema} · rerunRoutines {e, schema} -> notes · unmerged {e} · historyScopes {e} · appendOnly {file} -> bool
A set: {name, tool, repo, base, changelog, dir, searchPath, schemas, registry, ambiguous}. envy helpers come from envy.lib on use.
Usage: import (no CLI). Exit codes: none (library).
Sections: L17-115 check · L118-278 local env (envy) · L281-397 routines · L400-432 unmerged · L435-448 register
"""
import datetime as dt, hashlib, inspect, json, os, os.path as osp, re

from _kit import adapters, host, paths, proc
from _kit.jsonio import read_json, read_text
from _kit import params


# ---- check: the repo's changelog masters: XML (lbcheck reads them) or, other, the YAML / JSON / SQL ones it cannot (UNRUN)
def _git_lines(d, *a):
    r = proc.git(d, '-c', 'core.quotepath=false', *a)
    return [l for l in r.out.splitlines() if l] if r.code == 0 else []


MASTERS = ('*master.xml', '*master.yaml', '*master.yml', '*master.json', '*master.sql')


def masters(top, other=False):
    """List tracked Liquibase/changelog master files under top (XML by default, or non-XML when other=True)."""
    return [f for f in _git_lines(top, 'ls-files', *MASTERS) if re.search(r'(?i)liquibase|changelog', f) and bool(re.search(r'(?i)\.xml$', f)) != other]


CHANGELOGS = ('*.xml', '*.sql', '*.yaml', '*.yml', '*.json')


def _is_changelog(top, f):
    """A change file on disk: XML with a databaseChangeLog root, formatted SQL, or YAML / JSON / SQL under a liquibase or changelog path."""
    head = (read_text(osp.join(top, f)) or '')[:4000] if osp.isfile(osp.join(top, f)) else None
    if head is None:   # deleted
        return False
    return '<databaseChangeLog' in head if f.lower().endswith('.xml') else bool(re.search(r'(?i)liquibase|changelog', f) or re.match(r'(?i)\ufeff?\s*--\s*liquibase formatted sql', head))


def changed_logs(top, since):
    """The changelogs lbcheck reports: a branch's own past its merge-base with the MR target, else the date window's."""
    try:
        sd = dt.datetime.strptime(since[:8], '%Y%m%d').strftime('%Y-%m-%d')
    except ValueError:
        sd = (dt.datetime.now() - dt.timedelta(days=params.num('migrations.changedSinceDays'))).strftime('%Y-%m-%d')
    gd = (_git_lines(top, 'rev-parse', '--git-dir') or [''])[0]
    rec = osp.join(gd if osp.isabs(gd) else osp.join(top, gd), 'claude-target')   # the worktree's recorded MR target (devtools.target_of)
    tl = read_text(rec).split() if osp.exists(rec) else []
    url = (_git_lines(top, 'remote', 'get-url', 'origin') or [''])[0]
    conf = host.repo_conf(re.sub(r'\.git$', '', url.rstrip('/')), 'target', '') if url else ''   # kit.local.json repos[].target
    refs = [f'origin/{t}' for t in (tl[:1] or [conf] if conf else tl[:1])] + ['origin/HEAD']
    mb = next((x[0] for t in refs if (x := _git_lines(top, 'merge-base', 'HEAD', t))), '')
    # a branch: only the changesets it adds (main's recent ones are another MR's); no target ref: files since the date
    ch = _git_lines(top, 'diff', '--name-only', mb, '--', *CHANGELOGS) if mb else _git_lines(top, 'log', f'--since={sd}', '--name-only', '--pretty=format:', '--', *CHANGELOGS) + _git_lines(top, 'diff', '--name-only', 'HEAD', '--', *CHANGELOGS)
    ch += _git_lines(top, 'ls-files', '--others', '--exclude-standard', '--', *CHANGELOGS)   # a new changelog not added yet
    return [f for f in dict.fromkeys(ch) if _is_changelog(top, f)]


def lb_check(top, ms, since, d='', show=False):
    """Run `devtools.py lbcheck` across changelog masters (respecting subdir d and optional show-only mode)."""
    from _kit.proc import python_exe, run_exe
    logs = changed_logs(top, since)
    env = {**os.environ, 'LBCHECK_CHANGED': '|'.join(logs)}
    mine = [osp.abspath(osp.join(top, m)) for m in ms]
    if d:
        pre = osp.abspath(d).rstrip('\\/').lower() + os.sep
        mine = [m for m in mine if m.lower().startswith(pre)] or mine
        if len(mine) < len(ms):   # another folder's master is not asked here
            logs = [f for f in logs if osp.abspath(osp.join(top, f)).lower().startswith(pre)]
    rc, out, unseen = 0, [], {f.lower() for f in logs}
    dev = osp.join(paths.KIT_DIR, 'kitlib', 'crafty', 'devtools.py')
    for full in mine:
        a = ['-X', 'utf8', dev, 'lbcheck', full, since]
        if show:
            out.append(' '.join([python_exe()] + a))
            continue
        print(f'[check] liquibase: {full} (files since {since})', flush=True)
        r = run_exe(python_exe(), a, timeout=1800, env=env)   # param-ok: hang bound
        no = {l[7:] for l in (r.out or '').splitlines() if l.startswith('UNSEEN ')}
        print('\n'.join(x for x in ('\n'.join(l for l in (r.out or '').splitlines() if not l.startswith('UNSEEN ')), r.err) if x), flush=True)
        rc, unseen = r.code or rc, unseen & no
    if show:
        return out
    unread = masters(top, True)   # YAML / SQL masters: may hold the include
    for f in logs:
        if f.lower() in unseen and re.search(r'(?i)\.xml$', f) or f.lower() in unseen and re.match(r'(?i)\ufeff?\s*--\s*liquibase formatted', read_text(osp.join(top, f)) or ''):
            print(f'[check] {f}: not included by any master ({", ".join(ms)}): its changes never run: add its include' + (f' (or {unread[0]} includes it: not read)' if unread else ''))
            rc = rc or (0 if unread else 1)
        elif not re.search(r'(?i)\.xml$', f):
            print(f'[check] {f}: changed, not checked (lbcheck reads XML only): read it by hand')
    return rc


def repo_check(a, _verb=None):
    """Invoke-LiquibaseRepoCheck: other tools' files and YAML / SQL masters = UNRUN (exit 5 when nothing else ran)."""
    top = a['top']
    ms = masters(top)
    tool = [f for f in _git_lines(top, 'ls-files') if re.search(r'(?i)(^|/)(migrations?|migrate|flyway|alembic|prisma)/(.+/)?[^/]+\.(sql|py|[cm]?[jt]s|rb|php|exs?|cs|go|java|kt)$', f)
            and not re.search(r'(?i)liquibase|changelog|__init__\.py$|\.Designer\.cs$|ModelSnapshot\.cs$', f)]
    other = masters(top, True) + ([f"{len(tool)} migration file(s) of another tool ({', '.join(tool[:3])}{', ...' if len(tool) > 3 else ''})"] if tool else [])
    if other:
        print(f"[check] migrations UNRUN: {', '.join(other)} has no kit check: set kit.local.json repos[].migrations.check (its validate / dry run); say 'migrations unrun' in the MR.")
    if not ms:
        if other:
            return 5
        print('[check] no migrations in this repo - nothing to check')
        return 0
    if a.get('show'):
        for l in lb_check(top, ms, a.get('since') or '', a.get('dir') or '', True):
            print(l)
        return 0
    rc = lb_check(top, ms, a.get('since') or '', a.get('dir') or '')
    return 5 if not rc and other else rc


# ---- local env (envy): the Liquibase CLI per set and schema
def master_files(d):
    """Get-LiquibaseMasterFiles: every changelog master under d (git-tracked), full paths."""
    if not d or not osp.exists(d):
        return []
    return [osp.abspath(osp.join(d, f)) for f in _git_lines(d, 'ls-files', *MASTERS) if re.search(r'(?i)liquibase|changelog', f)]


def search_path(master):
    """Get-LiquibaseSearchPath: the nearest 'resources' folder above, else the master's folder."""
    d = p = osp.dirname(master)
    while p and osp.dirname(p) and osp.dirname(p) != p:
        if osp.basename(p).lower() == 'resources':
            return p
        p = osp.dirname(p)
    return d


def lb_cmd(master, sp, jdbc, user, verb):
    """Get-LiquibaseCmd: the command line (None: no master or no CLI); the password from LIQUIBASE_COMMAND_PASSWORD."""
    from _kit.proc import which
    exe = 'liquibase'
    if not master or not osp.exists(master) or not which(exe):
        return None
    sp = sp or search_path(master)
    rel = osp.relpath(master, sp).replace('\\', '/')
    return f'{exe} --search-path="{sp}" --changelog-file="{rel}" --url="{jdbc}" --username="{user}" {verb}'


def _envy():
    from envy.lib import code, config, db, db_engines, db_presets
    return code, config, db, db_engines, db_presets


def schemas(e):
    """LiquibaseSchemas: the env scopes holding a DATABASECHANGELOG table."""
    _, _, db, _, dp = _envy()
    ins = ', '.join("'" + s.replace("'", "''") + "'" for s in db.env_schemas(e))
    if not ins:
        return []
    return [r[0] for r in dp.db_sql(e, f"SELECT TABLE_SCHEMA FROM information_schema.TABLES WHERE LOWER(TABLE_NAME) = 'databasechangelog' AND TABLE_SCHEMA IN ({ins}) ORDER BY 1") or []]


def env_liquibase(e, s, scs, verb, out=''):
    """Invoke-EnvLiquibase: one set's changelog on each schema in order; out: the first schema's stdout to that file -> None or the error."""
    _, config, db, _, _ = _envy()
    dbc = config.get_env_cfg(e).get('db') or {}
    v = config.env_vars(e, {})
    if dbc.get('passwordEnv') and v.get(str(dbc['passwordEnv'])):
        v['LIQUIBASE_COMMAND_PASSWORD'] = v[str(dbc['passwordEnv'])]
    done = []
    for sc in scs:
        cmd = lb_cmd(s.get('changelog'), s.get('searchPath'), str(dbc.get('jdbc') or '').replace('{schema}', sc), str(dbc.get('user') or ''), verb)
        if not cmd:
            return f"liquibase: changelog {s.get('changelog')} missing or no liquibase CLI on PATH"
        log = config.log_file(e, 'db')
        with open(log, 'a', encoding='utf-8') as f:
            f.write(f"== {config.now()} liquibase {verb} ({sc}, set {s.get('name')})\n")
        code_ = db.run_shell(cmd + (f' > "{out}"' if out else ''), log, v, 1800)
        if code_:
            part = f"; PARTLY: already done on {', '.join(done)}" if done else ''
            return f"liquibase {verb} on {sc} failed ({db.get_shell_why(code_)}): {' | '.join(db.SHELL_OUT[-3:])}{part}"
        out = ''
        done.append(sc)
    return None


def discovered_set(a, _verb=None):
    """Get-LiquibaseDiscoveredSet: one set over every master the env's service folders hold; several -> ambiguous."""
    e = a['e']
    m = list(dict.fromkeys(f for x in a.get('dirs') or [] for f in master_files(x.get('dir'))))
    if not m:
        return []
    base = next((x for x in a.get('dirs') or [] if osp.abspath(m[0]).lower().startswith(osp.abspath(x['dir']).rstrip('\\/').lower() + os.sep)), {})   # D:/src/api is no prefix of D:/src/api-v2
    sc = schemas(e)
    return {'name': 'default', 'tool': 'liquibase', 'repo': base.get('repo'), 'base': base.get('dir'), 'changelog': m[0], 'dir': None,
            'searchPath': search_path(m[0]), 'schemas': sc, 'registry': bool(a.get('registry') and a['registry'] in sc),
            'ambiguous': [osp.basename(x) for x in m] if len(m) > 1 else [], 'masters': m}


def change_set_blocks(text):
    """Get-ChangeSetBlocks: "<author>:<id>" -> body, whitespace collapsed (XML and formatted SQL)."""
    sets = {}
    for m in re.finditer(r'(?s)<changeSet\b(?P<a>[^>]*?)(?:/>|>(?P<b>.*?)</changeSet>)', text or ''):
        i = re.search(r'\bid\s*=\s*"(?P<v>[^"]*)"', m.group('a'))
        au = re.search(r'\bauthor\s*=\s*"(?P<v>[^"]*)"', m.group('a'))
        if i and i.group('v'):
            sets[f"{au.group('v') if au else ''}:{i.group('v')}"] = re.sub(r'\s+', ' ', re.sub(r'>\s+<', '><', m.group(0))).strip()
    for p in re.split(r'(?im)^(?=--\s*changeset\s)', text or ''):
        m = re.match(r'(?i)^--\s*changeset\s+(?P<au>[^:\s]+):(?P<id>\S+)', p)
        if m:
            sets[f"{m.group('au')}:{m.group('id')}"] = re.sub(r'\s+', ' ', p).strip()
    return sets


def edited_change_sets(old, new, merged):
    """Get-EditedChangeSets: changeSets whose text differs between two builds and the target does not hold yet."""
    o, n, t = change_set_blocks(old), change_set_blocks(new), change_set_blocks(merged)
    return [dict(zip(('author', 'id'), k.split(':', 1))) for k in sorted(n) if k in o and o[k] != n[k] and k not in t]


def _show(wt, ref):
    r = proc.git(wt, 'show', ref)
    return r.out if r.code == 0 else ''


def reset_edited(e, env_repos, cur, new_layers):
    """Reset-LiquibaseEdited: a rebuilt layer edited an applied changeSet: MD5SUM NULL (recomputed next run) -> notes."""
    code, config, _, eng, dp = _envy()
    mig_rx = config.MIG_PATTERN   # envy.lib.config (origin/wip/kit/py-port-envs)
    notes = []
    for rn, layers in (new_layers or {}).items():
        wt, tgt = env_repos[rn]['wt'], f"origin/{env_repos[rn]['target']}"
        for l in [x for x in layers or [] if x.get('migrations')]:
            prev = next((p for p in (cur or {}).get(rn) or [] if p.get('branch') == l.get('branch') and p.get('sha') and p['sha'] != l.get('sha')), None)
            if not prev:
                continue
            for f in [x for x in _git_lines(wt, 'diff', '--name-only', prev['sha'], l['sha']) if re.search(mig_rx, x) or x.endswith('.sql')]:
                ids = edited_change_sets(_show(wt, f"{prev['sha']}:{f}"), _show(wt, f"{l['sha']}:{f}"), _show(wt, f'{tgt}:{f}'))
                if not ids:
                    continue
                leaf = osp.basename(f)
                like = '%/' + re.sub(r'([\\%_])', r'\\\1', leaf)
                try:
                    scs = list(dict.fromkeys(s for ms in code.resolve_mig_sets(e) for s in ms.get('schemas') or [] if s))
                except Exception:
                    scs = []
                bad = []
                for sc in scs or schemas(e):
                    try:
                        for c in ids:
                            dp.db_sql(e, f"UPDATE {eng.sql_id(sc, dp.get_db_engine_name(e))}.DATABASECHANGELOG SET MD5SUM = NULL WHERE ID = {eng.sql_q(c['id'])} AND AUTHOR = {eng.sql_q(c['author'])} "
                                                f"AND (FILENAME = {eng.sql_q(leaf)} OR FILENAME LIKE {eng.sql_q(like)})")
                    except Exception as x:
                        bad.append(f"{sc} ({str(x).splitlines()[0] if str(x) else ''})")
                fail = f"; FAILED on {', '.join(bad)}" if bad else ''
                notes.append(f"{rn} {l.get('branch')}: changeSet(s) {', '.join(c['author'] + ':' + c['id'] for c in ids)} of {leaf} changed since the last build (unmerged): "
                             f'MD5SUM reset; the edited DDL is NOT re-applied (restore -Release, or a new changeSet, when its effect changed){fail}')
    return notes


def file_key(f):
    """ConvertTo-LiquibaseFileKey: lower case, '/' separators, no classpath: prefix or leading '/'."""
    return re.sub(r'(?i)^classpath\*?:', '', str(f).replace('\\', '/')).lstrip('/').lower()


def _roots(ms):
    if len(ms.get('masters') or []) > 1:
        return list(dict.fromkeys(search_path(m) for m in ms['masters']))
    if ms.get('searchPath'):
        return [ms['searchPath']]
    if ms.get('changelog'):
        return [search_path(ms['changelog'])]
    return [ms['dir']] if ms.get('dir') else []


def _files(root):
    for r, _, fs in os.walk(root):
        for f in fs:
            if re.search(r'(?i)\.(xml|sql|ya?ml)$', f):
                yield osp.join(r, f)


# ---- routines: a schema's executed changeSet files create routines it lacks
RC = r'(?i)\bCREATE\s+(?:DEFINER\s*=\s*\S+\s+)?(?:PROCEDURE|FUNCTION)\s+(?:IF\s+NOT\s+EXISTS\s+)?`?(\w+)`?\s*\('
RD = r'(?i)\bDROP\s+(?:PROCEDURE|FUNCTION)\s+(?:IF\s+EXISTS\s+)?`?(\w+)'
RO = r'(?is)^\s*(?:<!\[CDATA\[)?\s*(?:DROP\s+(?:PROCEDURE|FUNCTION)\s+(?:IF\s+EXISTS\s+)?`?\w+`?\s*;?\s*)*(?:CREATE\s+(?:DEFINER\s*=\s*\S+\s+)?(?:PROCEDURE|FUNCTION)\b.*)?(?:\]\]>)?\s*$'


def _parse_root(root):
    """One root's routine files: file key -> {create, drop, by: routine -> {key, creates, drops, only}}; cached per last commit."""
    ver = hashlib.sha256(inspect.getsource(_parse_root).encode()).hexdigest()[:12].upper()
    sha = ''.join(_git_lines(root, 'log', '-1', '--format=%H', '--', '.')).strip()
    if sha and _git_lines(root, 'status', '--porcelain', '--', '.'):
        sha = ''
    cf = osp.join(paths.kit_path('cache', create=True), f"liquibase-routines-{paths.hash_text(osp.abspath(root).lower(), 'SHA256')[:12]}.json")
    if sha:
        j = read_json(cf)
        if isinstance(j, dict) and j.get('key') == f'{ver}|{sha}':
            return j.get('made') or {}
    mine = {}
    for f in _files(root):
        t = read_text(f) or ''
        if not re.search(r'(?i)\b(PROCEDURE|FUNCTION)\b', t):
            continue
        t = re.sub(r'(?is)<rollback>.*?</rollback>|--rollback[^\n]*', '', t)
        last = {}   # in file order: a backfill procedure created, called, then dropped is no routine the schema keeps
        for m in re.finditer(r'(?i)\b(CREATE)\s+(?:DEFINER\s*=\s*\S+\s+)?(?:PROCEDURE|FUNCTION)\s+(?:IF\s+NOT\s+EXISTS\s+)?`?(\w+)`?\s*\(|\bDROP\s+(?:PROCEDURE|FUNCTION)\s+(?:IF\s+EXISTS\s+)?`?(\w+)', t):
            if m.group(1):
                last.pop(m.group(2).lower(), None)
                last[m.group(2).lower()] = 'c'
            else:
                last.pop(m.group(3).lower(), None)
                last[m.group(3).lower()] = 'd'
        by = {}
        for b in re.finditer(r'(?is)<changeSet\b([^>]*)>(.*?)</changeSet>', t):
            i = re.search(r'\bid\s*=\s*"([^"]*)"', b.group(1))
            au = re.search(r'\bauthor\s*=\s*"([^"]*)"', b.group(1))
            cr = [x.lower() for x in re.findall(RC, b.group(2))]
            if not i or not cr:
                continue
            rest = re.sub(r'(?is)<comment>.*?</comment>|<validCheckSum>.*?</validCheckSum>|<preConditions\b.*?</preConditions>', '', b.group(2))
            rest = re.sub(r'(?is)<(sql|createProcedure)\b[^>]*>(.*?)</\1>', lambda x: '' if re.search(RO, x.group(2)) else x.group(0), rest)
            cs = {'key': f"{au.group(1) if au else ''}:{i.group(1)}", 'creates': cr, 'drops': [x.lower() for x in re.findall(RD, b.group(2))], 'only': not rest.strip()}
            for n in cr:
                by[n] = cs
        c = [k for k, v in last.items() if v == 'c']
        d = [k for k, v in last.items() if v == 'd']
        if c or d:
            mine[file_key(osp.relpath(f, root))] = {'create': c, 'drop': d, 'by': by}
    if sha:
        try:
            with open(cf, 'w', encoding='utf-8') as h:
                json.dump({'key': f'{ver}|{sha}', 'root': root, 'made': mine}, h)
        except OSError:
            pass
    return mine


def missing_routines(e, schema=''):
    """Get-LiquibaseMissingRoutines -> [{schema, history, names, files, changeSets, kept}] per set (schema: that one only)."""
    code, _, _, eng, dp = _envy()
    out = []
    for ms in [x for x in code.resolve_mig_sets(e) if x.get('tool') == 'liquibase']:
        made = {}
        for root in [r for r in _roots(ms) if r and osp.exists(r)]:
            made.update(_parse_root(root))
        if not made:
            continue

        def find(fn):
            k = file_key(fn)
            if k in made:
                return made[k]
            hit = [x for x in made if k.endswith('/' + x) or x.endswith('/' + k)]   # absolute or shorter recorded paths
            return made[hit[0]] if len(hit) == 1 else None
        for s in [x for x in ms.get('schemas') or [] if not schema or x == schema]:
            want, frm = {}, {}
            for r in dp.db_sql(e, f"SELECT FILENAME, MAX(ORDEREXECUTED) o FROM {eng.sql_id(s, dp.get_db_engine_name(e))}.DATABASECHANGELOG WHERE EXECTYPE IN ('EXECUTED', 'RERAN') GROUP BY FILENAME ORDER BY o") or []:
                m = find(str(r[0]))
                if not m:
                    continue
                for n in m['create']:
                    want[n], frm[n] = str(r[0]), m['by'].get(n)
                for n in m['drop']:
                    want.pop(n, None)
            have = {str(r[0]) for r in dp.db_sql(e, "SELECT LOWER(ROUTINE_NAME) FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA = " + eng.sql_q(s)) or []}
            gone = [n for n in want if n not in have]
            css, keep = {}, {}   # a changeSet re-runs whole: only one holding nothing but routine DDL, each routine it creates missing or dropped first
            for n in gone:
                x = frm.get(n)
                if not x:
                    keep[n] = 'no XML changeSet creates it'
                    continue
                busy = [c for c in x['creates'] if c not in gone and c not in x['drops']]
                if not x['only']:
                    keep[n] = f"{x['key']} holds more than routine DDL"
                elif busy:
                    keep[n] = f"{x['key']} also creates {', '.join(busy)} (present)"
                else:
                    au, i = x['key'].split(':', 1)
                    css[f"{want[n]}|{x['key']}"] = {'file': want[n], 'author': au, 'id': i}
            if gone:
                out.append({'schema': s, 'history': 'DATABASECHANGELOG', 'names': gone, 'files': list(dict.fromkeys(want[n] for n in gone)), 'changeSets': list(css.values()), 'kept': keep})
    return out


def rerun_routines(e, schema=''):
    """Reset-LiquibaseMissingRoutines: the history rows of the changeSets that create missing routines deleted -> notes."""
    _, _, _, eng, dp = _envy()
    notes = []
    for g in missing_routines(e, schema):
        notes += [f"routine {n} missing in {g['schema']}: its history row kept ({w}): create it by hand or with a new changeSet" for n, w in g['kept'].items()]
        w = [f"(FILENAME = {eng.sql_q(c['file'])} AND AUTHOR = {eng.sql_q(c['author'])} AND ID = {eng.sql_q(c['id'])})" for c in g['changeSets']]
        if not w:
            continue
        dp.db_sql(e, f"DELETE FROM {eng.sql_id(g['schema'], dp.get_db_engine_name(e))}.DATABASECHANGELOG WHERE {' OR '.join(w)}")
        notes.append(f"routines {', '.join(n for n in g['names'] if n not in g['kept'])} missing in {g['schema']}: {len(w)} changeSet row(s) deleted from DATABASECHANGELOG; "
                     'the next migration run creates them')
    return notes


# ---- unmerged: applied changeSets the set's changelog files lack, per schema (envy baseline promotion)
def unmerged(e):
    """Get-LiquibaseUnmerged -> [{schema, set, count, sample}]."""
    code, _, _, eng, dp = _envy()
    out = []
    for ms in [x for x in code.resolve_mig_sets(e) if x.get('tool') == 'liquibase']:
        have = set()
        for root in [r for r in _roots(ms) if r and osp.exists(r)]:
            for f in _files(root):
                t = read_text(f) or ''
                if not re.search(r'(?i)changeset', t):
                    continue
                names = [osp.basename(f)] + [re.split(r'[\\/]', m.strip())[-1] for m in re.findall(r'''logicalFilePath\s*[=:]\s*["']?([^"'\r\n>]+)''', t)]
                keys = list(change_set_blocks(t)) + [f"{m.group('au')}:{m.group('id')}" for m in re.finditer(
                    r'''(?m)^\s*-?\s*changeSet:\s*\r?\n\s*id:\s*["']?(?P<id>[^"'\r\n]+?)["']?\s*\r?\n\s*author:\s*["']?(?P<au>[^"'\r\n]+?)["']?\s*$''', t)]
                have |= {f'{k}@{n}'.lower() for k in keys for n in names}
        for s in [x for x in ms.get('schemas') or [] if x] or schemas(e):   # a set naming no scope: every scope with a history table
            miss = [f"{r[0]}:{r[1]}@{file_key(str(r[2])).split('/')[-1]}" for r in dp.db_sql(e, f'SELECT AUTHOR, ID, FILENAME FROM {eng.sql_id(s, dp.get_db_engine_name(e))}.DATABASECHANGELOG') or []]
            miss = [x for x in miss if x.lower() not in have]
            if miss:
                out.append({'schema': s, 'set': str(ms.get('name') or ''), 'count': len(miss), 'sample': miss[:3]})
    return out


def append_only(f):
    """Test-LiquibaseAppendOnly: a changelog master whose every conflict line is an include, a comment or blank."""
    if not re.search(r'(?i)master\.(xml|ya?ml)$', osp.basename(f)) or not re.search(r'(?i)liquibase|changelog', f) or not osp.exists(f):
        return False
    bl = re.findall(r'(?s)<<<<<<< [^\r\n]*\r?\n(.*?)>>>>>>> ', read_text(f) or '')
    if not bl:
        return False
    ok = r'(?i)^\s*$|^(=======|\|{7}( .*)?)$|^\s*<include(All)?\s[^>]*/>\s*$|^\s*<!--.*-->\s*$|^\s*-\s*include(All)?:\s*$|^\s*(file|path|relativeToChangelogFile):'
    return not [l for b in bl for l in re.split(r'\r?\n', b) if not re.search(ok, l)]


# ---- register: kind migration, name liquibase (adapters.invoke calls fn(a, verb); check.py calls check(a))
adapters.register('migration', 'liquibase', {
    'appendOnly': lambda a, _verb=None: append_only(a['file']),
    'check': repo_check,
    'discover': discovered_set,
    'pendingSql': lambda a, _verb=None: env_liquibase(a['e'], a['set'], (a['set'].get('schemas') or [])[:1], 'update-sql', a.get('out') or ''),
    'tag': lambda a, _verb=None: env_liquibase(a['e'], a['set'], a['set'].get('schemas') or [], f"tag --tag={a['tag']}"),
    'rollback': lambda a, _verb=None: env_liquibase(a['e'], a['set'], a['set'].get('schemas') or [], f"rollback --tag={a['tag']}"),
    'resetEdited': lambda a, _verb=None: reset_edited(a['e'], a['envRepos'], a['cur'], a['newLayers']),
    'missingRoutines': lambda a, _verb=None: missing_routines(a['e'], a.get('schema') or ''),
    'rerunRoutines': lambda a, _verb=None: rerun_routines(a['e'], a.get('schema') or ''),
    'historyScopes': lambda a, _verb=None: schemas(a['e']),
    'unmerged': lambda a, _verb=None: unmerged(a['e']),
})
