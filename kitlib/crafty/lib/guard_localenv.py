"""Guard rules deployed-env, large-writes, secrets, full-tests.
deployed-env (K56): no hand change of a deployed env's config or runtime without an owner's decision; large-writes: no bulk
synthetic data, scratch schema on a shared DB, big import, full dump or copied dependency / data tree; secrets: no command reads
the secret store or runs a SQL client with a password or a remote host; full-tests: no wide kit-tests run or whole product suite by an agent.
Usage: imported by crafty.lib.guard (registers its rules at import). Exit codes: none (library).
Sections: L17-26 helpers · L29-71 deployed-env · L73-145 large-writes · L147-269 secrets · L272-307 full-tests"""
import os
import re

from _kit import adapters, proc
from _kit.fmt import ps_num
from _kit.jsonio import env_change_rx
from _kit.params import num as pnum
from _kit.vendors.secret_store import secret_paths


# ---- helpers: guard-scope functions (crafty.lib.guard), params as integers
def _g(name):
    """A guard-scope helper of crafty.lib.guard (imported late: guard_scripts imports _g while guard may still load)."""
    from crafty.lib import guard
    return getattr(guard, name)


def _int(v):
    """[int] / [long] of a param: rounded, 0 when unset."""
    return int(round(pnum(v)))


# ---- deployed-env: hand changes of a deployed env (K56)
_ENV_DOC = re.compile(r'["\'][^"\'\r\n]*[\\/]([\w.-]+)["\']')
_ENV_TGT = re.compile(r'--(?:environment-name|cluster|function-name|service|name|namespace|app)[ =](?P<t1>[^\s;&|"\']+)|\s-n\s+(?P<t2>[^\s;&|"\']+)', re.I)
_ENV_DEC = re.compile(r'\bKIT_DECISION\s*=\s*[\'"]?(?P<d>dec(?:-[a-z0-9]+)*|d-\d{8,}-[\w-]+)\b', re.I)


def check_deployed_env(a, verb=None):
    """Guard adapter checking whether a command alters a deployed env without an owner decision (K56)."""
    # 2026-11-17: a tester's env-option toggle restarted a test env twice; quoted text is data, a -c / -Command payload a command
    env_chg = env_change_rx()
    if not env_chg:
        return None
    raw = str(a.get('raw') or '')
    env_doc = _ENV_DOC.sub(r' \1', _g('strip_docs')(raw))
    env_txt = [_g('strip_data')(env_doc)] + [(m.group(1) or '') + (m.group(2) or '') for m in re.finditer(_g('C_ARG'), env_doc)]
    rx = re.compile(env_chg)
    hit = None
    for et in env_txt:
        em = rx.search(et)
        if em:
            hit = em.group('verb')
            break
    if hit is None:
        return None
    m = _ENV_TGT.search(raw)
    tgt = (m.group('t1') or m.group('t2')) if m else ''
    m = _ENV_DEC.search(raw)
    d_id = m.group('d') if m else None
    ok = False
    if d_id and tgt:
        r = proc.kit_cmd('bossy', 'decide', 'check', '-Id', d_id, '-Gate', 'deploy', '-Item', tgt, '-MaxHours', '12', '-Use',   # param-ok: hang bound
                         '-Agent', 'guard', timeout=60)
        ok = bool(re.match(r'^WORD ', ' '.join(r.out.splitlines()), re.I))
    if not ok:
        verb_txt = re.sub(r'\s+', ' ', hit)
        return (f"kit guard: that changes a deployed env's config or restarts it ({verb_txt}), which restarts it for every run and "
                "tester on it. A feature behind an env switch that is off there is NOT_TESTED (tool-down) plus bossy.py decide ask; never toggle "
                "it. With the owner's yes for this one change: bossy.py decide record -Gate deploy -Item <the env / cluster / function name on "
                "the line> ..., then KIT_DECISION=<decision id> <command> (one use)")
    return None


adapters.register('guard', 'deployed-env', {'check': check_deployed_env})

# ---- large-writes: bulk data, scratch schemas, big imports, dumps, copied trees
# owner 2026-11-18: a benchmark's 2.1M-row scratch schema on the shared DB wrote ~4 GB to C:; kit scripts run their own SQL
_LW_TRIG = re.compile(r'create|generate_series|range|\bseq\b|executemany|recursive|infile|dump|\bcp\b|copy|robocopy|xcopy|archive|<|\.\.\d', re.I)
_LW_ENVY = re.compile(r'^\s*(&\s*)?(pwsh\s+(-\S+\s+)*)?["\']?[^\s"\']*envy\.py', re.I)   # ref-ok: matches a typed shell launcher
_LW_QEXE = re.compile(r'[\\/](mysql|mariadb|mysqlsh|mysqldump|psql|sqlcmd|mysqladmin)(\.exe)?["\']$', re.I)
_LW_CLIENT = re.compile(r'(?:^|[;&|(]\s*|\n\s*)(?:&\s*)?(?:\w+=\S*\s+)*(mysql|mariadb|psql|sqlcmd|mysqladmin)(\.exe)?(\s|$)', re.I | re.M)
_LW_PORT = re.compile(r'(?:\s-P\s*|--port[= ]|\bpsql\b[^|;&]*\s-p\s*|\bMYSQL_TCP_PORT=)(\d+)', re.I)
# the count bound to its generator; 1ek alone with <= 4 digits before e (a uuid group or a sha is an id, not a count)
_LW_GEN = re.compile(r'\brange\s*\(\s*(?:\d[\d_]*\s*,\s*)?(\d[\d_]*)\s*[,)]|\bgenerate_series\s*\(\s*\d+\s*,\s*(\d+)|\bseq\s+(?:\d+\s+)*(\d+)\b|'
                     r'\bRECURSIVE\b[\s\S]*?\b\w+\s*<=?\s*(\d+)\b|\b\d+\.\.(\d[\d_]*)\b|\b10\s*\*\*\s*(\d)\b|(?<![\w.:/-])(\d{1,4}e\d)(?![\w.:/-])', re.I)
# a generator counts only next to a DB or file write (audit 2026-11-27)
_LW_SINK = re.compile(r'\binsert\b|executemany|(?<![\d&>-])>{1,2}(?!&)\s*[^\s&|]|\b(tee|Out-File|Set-Content|Add-Content)\b|\.write\(|writelines|to_csv|'
                      r'open\([^)]*[\'"][wa]|\bcopy\s+\w+\s+from\b|to_sql|bulk_?(insert|create|write)|\bload\s+data\b|\b(mysql|psql|sqlcmd|mariadb|sqlite3)\b|\.execute\(', re.I)
_LW_COPY = re.compile(r'(\bcp\s+-\w*[rR]|\bCopy-Item\b(?=[^|;&\r\n]*\s-Recurse\b)|\brobocopy\b|\bxcopy\b)[^|;&\r\n]*(node_modules|(?<![\w-])\.m2\b|'
                      r'(?<![\w-])\.gradle\b|\.worktrees|(?<![\w-])\.venv\b|datadir|[\\/]mysql[\\/]data\b|[\\/]mysql-\d[\w.-]*[\\/](data|var)\b)', re.I)
_LW_ARCHIVE = re.compile(r'\bgit\b(?:\s+(?:-[Cc]\s+\S+|--[\w-]+(?:=\S+)?))*\s+archive\b([^|;&<>\r\n]*)', re.I)


def check_large_writes(a, verb=None):
    """Guard adapter blocking bulk row generation past data.maxRows, scratch schemas, big imports, dumps, or tree copies."""
    lw = str(a.get('raw') or '')
    # cheap first: no trigger word, no rule; a lone envy.py call (its own SQL) passes
    if not lw or not _LW_TRIG.search(lw) or (_LW_ENVY.search(lw) and not re.search(r'[;&|]', lw)):
        return None
    lw_rows = _int('data.maxRows')
    lw_mb = pnum('data.maxMB')

    def big(f):
        f = f.strip('"\'')
        return os.path.isfile(f) and os.path.getsize(f) > lw_mb * 1024 * 1024
    lw_bare = re.sub(_g('QUOTED_RX'), lambda q: (lambda m: m.group(1) if m else '""')(_LW_QEXE.search(q.group(0))), lw)
    m = _LW_PORT.search(lw)
    lw_port = int(m.group(1)) if m else 0
    shared = [3306, 5432, 1433]
    envs = ((a.get('config') or {}).get('localEnv') or {}).get('envs') or {}
    for ev in (envs.values() if isinstance(envs, dict) else []):
        for s in ((ev or {}).get('services') or []) if isinstance(ev, dict) else []:
            if isinstance(s, dict) and s.get('external') and s.get('port'):
                shared.append(int(s['port']))
    gen_hit = 0
    for gm in _LW_GEN.finditer(lw):
        vals = []
        for i in range(1, 8):
            if gm.group(i) is not None:
                v = gm.group(i).replace('_', '').lower()
                vals.append(10 ** int(v) if i == 6 else int(v.split('e')[0]) * 10 ** int(v.split('e')[1]) if i == 7 else int(v))   # 5e4: mantissa x 10**exp
        if [v for v in vals if v > lw_rows]:
            gen_hit += 1
    why = None
    if gen_hit and _LW_SINK.search(lw):
        why = f'a row generator past data.maxRows ({lw_rows}) into a DB or file'
    elif (((re.search(r'\bCREATE\s+(DATABASE|SCHEMA)\b', lw, re.I) and _LW_CLIENT.search(lw_bare))
           or re.search(r'\bmysqladmin\b[^|;&\r\n]*\bcreate\b', lw, re.I)) and (not lw_port or lw_port in shared)):
        why = f"a scratch schema on a shared DB server (port {lw_port if lw_port else 'default'})"
    elif ((lm := re.search(r'\bLOAD\s+DATA\s+(?:LOCAL\s+)?INFILE\s+(\S+)', lw, re.I) or re.search(r'\b(?:mysql|psql)\b[^|;&<\r\n]*<\s*(\S+)', lw, re.I))
          and big(lm.group(1))):
        why = f'a load or import of a file past data.maxMB ({ps_num(lw_mb, text=True)} MB)'
    elif re.search(r'\bmysqldump\b[^|;&\r\n]*(--all-databases|\s-A\b)|\bpg_dumpall\b', lw, re.I):
        why = 'a full dump'
    elif _LW_COPY.search(lw):
        why = 'a recursive copy of a dependency, worktree or data tree (link or move it)'
    elif (am := _LW_ARCHIVE.search(lw)) and len([w for w in re.split(r'\s+', re.sub(r'(?i)\s(-o|--output|--prefix|--remote|--format)(\s+|=)\S+', ' ', am.group(1)))
                                              if w and not w.startswith('-')]) == 1:
        why = ('a whole-repo export (git archive without a path: a review export wrote 323 MB; read the ref with git show <ref>:<path> / git diff, '
               'or a crafty.py wt worktree)')
    if why:
        return (f'kit guard: that writes large data ({why}). No large writes (AGENTS.md): performance questions -> EXPLAIN / query plans, index '
                'checks, the fixtures, the read-only replica; data you add stays under data.maxRows / data.maxMB, on the kit-test or a leased lane '
                'DB, dropped at the run\'s end. A needed exception: bossy.py decide ask (the owner runs it).')
    return None


adapters.register('guard', 'large-writes', {'check': check_large_writes})

# ---- secrets: test logins (owner 2026-11-19: QA agents printed passwords): no command reads the secret store
# a password literal next to a login in an agent work file (2026-11-24: a setup script held QA users' password); the .NET
# variable-width lookbehind (?<=[{,]\s*["']) is checked in code (_pw_hit)
_PW = re.compile(r'(pass(word)?|passwd|pwd|pw)\b["\']?\s*[:=]\s*["\'](?![{<$])(?!(pass(word)?|passwd|pwd|fail(ed)?|ok|skip(ped)?|text|hidden|string|'
                 r'secret|true|false|null)["\'])[^"\'\s]{4,}["\']', re.I)
_PW_LB = re.compile(r'[{,]\s*["\']\Z')


def _pw_hit(text):
    """The password-literal regex: (?:(?<=[{,]\\s*["'])|(?<!["'\\w])) before a key, then a quoted value."""
    pos = 0
    while True:
        m = _PW.search(text, pos)
        if not m:
            return False
        s = m.start()
        if s == 0 or not re.match(r'["\'\w]', text[s - 1]) or _PW_LB.search(text, 0, s):
            return True
        pos = s + 1


def login_literal(path, text):
    """A work/agents file with a password literal next to a login -> the deny text, else ''."""
    path, text = str(path or ''), str(text or '')
    # a browser's --user-data-dir is no login (retro tidy-6); a key or a form word / verdict value is no secret (audit 2026-11-27)
    if (not re.search(r'[\\/]work[\\/]agents[\\/]', path, re.I)
            or not re.search(r'\b(login|user(name)?|email)\b', re.sub(r'(?i)\buser-data-dir\b', '', text), re.I) or not _pw_hit(text)):
        return ''
    return (f"kit guard: {path} holds a password literal next to a login; test logins live only in the secret store ({', '.join(secret_paths())}). "
            "New login: pokey.py user create -Target <t> -Name <login> -Role <role>; use it: b.session(target=..., as_=...) / pokey.py api -As <login>; "
            "a script: targetOf('<t>').users['<login>'][1]")


_SEC_READ = re.compile(r'(^|[\s;|&(`])(cat|type|more|less|head|tail|sed|awk|jq|bat|strings|xxd|od|base64|cp|copy|Copy-Item|cpi|Get-Content|gc|Import-Csv|'
                       r'scp|curl)(\.exe)?\s|open\(|readFile|ReadAll(Text|Lines|Bytes)|json\.load', re.I)
# a commit message is text, not a read (2026-11-21); no escapes inside: unstripped text is checked (a safe deny)
_SEC_MSG = [
    (re.compile(r'(-m|--message|-Message)(=|\s*)"\$\(cat\s+<<-?\s*\'(\w+)\'\r?\n[\s\S]*?\r?\n\s*\3\s*\r?\n?\s*\)"', re.I), r'\1 MSG'),
    (re.compile(r'(-F|--file)(=|\s+)-\s+<<-?\s*\'(\w+)\'\r?\n[\s\S]*?\r?\n\s*\3(?=\s*(\r?\n|$))', re.I), r'\1 - MSG'),
    (re.compile(r'(-m|--message|-Message)\s+@\'\r?\n[\s\S]*?\r?\n\'@', re.I), r'\1 MSG'),
    (re.compile(r'(-m|--message|-Message)(=|\s+)\'[^\']*\'', re.I), r'\1 MSG'),
    (re.compile(r'(-m|--message|-Message)(=|\s+)"[^"$`\\]*"', re.I), r'\1 MSG'),
]


# owner 2026-12-22: staging / prod queries ran mysql -p<password> -h <remote>: a SQL client with a password on its command line or a
# non-local host is denied; remote SQL goes through the read-only SQL MCP tool (envy and kit scripts pass MYSQL_PWD in the child env)
_SQL_LAUNCH = (r'\w+=\S*\s+|(?:timeout\s+\S+|nohup|sudo|exec|command|time|winpty|wsl|start(?:-process)?|cmd(?:\.exe)?\s+/[ck]|(?:env|xargs)(?:\s+-\S+)*|'
               r'ssh(?:\s+-\S+)*\s+\S+|docker\s+(?:exec|run)(?:\s+-\S+)*\s+\S+|kubectl\s+exec\s[^;&|\n]*?--)\s+')
_SQL_CLI = re.compile(r'(?:^|[;&|(`\n]\s*)(?:&\s*)?(?:' + _SQL_LAUNCH + r')*(?:\S*[\\/])?(mysql\w*|mariadb(?:-\w+)?|psql|pg_dump(?:all)?|pg_restore|sqlcmd)'
                      r'(?:\.exe)?(?=\s|$)([^;&|\n]*)', re.I)
_SQL_PWVAR = r'\b(MYSQL_PWD|PGPASSWORD|SQLCMDPASSWORD)=(?!["\']{2}|\s|$)'   # an empty value is no password
_SQL_PWSET = re.compile(r'(?:\bexport\s+|\$env:|\bset\s+)(MYSQL_PWD|PGPASSWORD|SQLCMDPASSWORD)\s*=\s*(?!["\']{2}|\s|$)', re.I)
# case-sensitive: mysql -p and sqlcmd -P are passwords, mysql -P and psql -p ports, sqlcmd -h headers
# mysql takes any unique option prefix: --ho=x is --host, --pass=x --password
_SQL_PW = {'my': re.compile(r'\s(-p\S|--pas(?:s|sw|swo|swor|sword)?=)|\w:[^@\s/]+@'), 'pg': re.compile(r'\w:[^@\s/]+@|\bpassword=\S'), 'ms': re.compile(r'\s-P\s*\S')}
# mysqlsh user@host (never @@var); sqlcmd -S tcp:host,port or host\instance; psql host= / a URI
_SQL_HOST = {'my': re.compile(r'\s(?:-h\s*|--ho(?:st?)?[= ]\s*)([^\s:]+)|\s[\w.%-]+(?::[^@\s]*)?@([\w.-]+)'), 'ms': re.compile(r'\s-S\s*(\S+)'),
             'pg': re.compile(r'\s(?:-h\s*|--host[= ]\s*)([^\s:]+)|\bhost=([^\s]+)|://(?:[^@/\s]*@)?([^/:\s?]+)')}
_SQL_HOSTVAR = re.compile(r'\b(?:PGHOST|MYSQL_HOST)\s*=\s*([^\s;]+)', re.I)
_SQL_LOGIN = re.compile(r'\s--login-p(?:a(?:th?)?)?[= ]\s*([^\s;&|]+)')   # a saved mysql login: its host and password are out of sight
_SQL_PAYLOAD = re.compile(r'\b(?:(?:bash|sh|zsh|pwsh|powershell)(?:\.exe)?\s+(?:-\S+\s+)*?-(?:c|Command)|ssh\b[^"\'\n;&|]*?)\s(["\'])(.*?)\1', re.I | re.S)   # ref-ok: matches typed shell launchers


def _sql_cli(a, depth=0):
    """A SQL client with a password on its command line or a non-local host -> the deny text, else None."""
    raw = re.sub(_g('_HS_RX'), ' ', re.sub(_g('_HD_RX'), ' ', str(a.get('raw') or '')))   # here-doc bodies are data
    for p in _SQL_PAYLOAD.finditer(raw) if depth < 2 else ():   # bash -c "..." / ssh host "...": the payload is a command
        if why := _sql_cli({**a, 'raw': p.group(2)}, depth + 1):
            return why
    # a quoted word or key=value list is its text (-p'x', -h "db", "host=db password=x"); other quoted text is data (a message naming mysql)
    bare = re.sub(_g('QUOTED_RX'), lambda q: (m.group(1) if (m := _LW_QEXE.search(q.group(0))) else q.group(0)[1:-1]
                                     if re.fullmatch(r'.(?:[^\s;&|]*|(?:\w+=[^\s;&|]*\s*)+).', q.group(0)) else '""'), raw)
    le = (a.get('config') or {}).get('localEnv') or {}
    envs = list((le.get('envs') or {}).values()) if isinstance(le.get('envs'), dict) else []
    local = {str(((ev or {}).get('db') or {}).get('host') or '').lower() for ev in envs + [le.get('defaults')] if isinstance(ev, dict)} - {''}
    names = {str(k).lower() for k in le.get('envs') or {}} if isinstance(le.get('envs'), dict) else set()   # a saved login named after a local env
    for m in _SQL_CLI.finditer(bare):
        cli = m.group(1).lower()
        kind, args = 'ms' if cli == 'sqlcmd' else 'pg' if cli.startswith(('psql', 'pg_')) else 'my', ' ' + m.group(2)
        why = None
        if re.search(_SQL_PWVAR, m.group(0), re.I) or _SQL_PWSET.search(raw) or _SQL_PW[kind].search(args):
            why = 'a password on the command line'
        else:
            hosts = [next(g for g in hm.groups() if g) for hm in _SQL_HOST[kind].finditer(args)] + _SQL_HOSTVAR.findall(m.group(0))
            lp = _SQL_LOGIN.search(args) if kind == 'my' else None
            if lp and not hosts and lp.group(1).lower() not in names:   # a typed host wins over the saved one
                why = f'saved login --login-path={lp.group(1)} (its host is not on the line)'
            for h in hosts:
                h = re.split(r'[\\,]', re.sub(r'^(?:tcp|np|lpc):', '', h.lower()))[0]   # sqlcmd tcp:host,port and host\instance
                if not (re.fullmatch(r'localhost|127(\.\d+){3}|::1|\[::1\]|\.|\(local\)|\(localdb\)|host\.docker\.internal|/\S*', h) or h in local):   # /: a socket
                    why = f'host {h} (not the local env)'
                    break
        if why:
            from crafty.lib.guard_basetools import base_tool   # lazy: guard_scripts imports this module
            return (f'kit guard: {cli} with {why}: staging, production and other remote databases are queried only through {base_tool("SQL")}; '
                    'the local env: that tool\'s local target, or envy.py sql -Fix for one lane DML (coordinator, kitty, datay). Never type a DB password.')
    return None


def check_secrets(a, verb=None):
    """Guard rule secrets: no command reads or prints the secret store's files, or runs a SQL client with a password or a remote host."""
    if why := _sql_cli(a):
        return why
    sec_cmd = str(a.get('raw') or '')
    if re.search(r'\bcommit\b', sec_cmd, re.I):
        for rx, rep in _SEC_MSG:
            sec_cmd = rx.sub(rep, sec_cmd)
    sp = secret_paths()
    leaves = '|'.join(re.escape(re.split(r'[\\/]', p.rstrip('\\/'))[-1]) for p in sp)
    if not leaves:
        return None
    sec_leaf = re.compile(f'({leaves})', re.I)
    sec_path = re.compile(f'[\\/]({leaves})', re.I)
    for part in re.split(r'[;&|\r\n]+', sec_cmd):
        if sec_leaf.search(part) and (_SEC_READ.search(part) or (
                re.search(r'\b(grep|egrep|rg|findstr|Select-String|sls)\b', part, re.I) and sec_path.search(part))):
            from crafty.guard_client import SECRET_WAYS   # one text for both guards (the client stays stdlib-only)
            return f"kit guard: {', '.join(sp)} holds test logins and secrets (secrets.store): never read or print it. {SECRET_WAYS}"
    return None


adapters.register('guard', 'secrets', {'check': check_secrets})


# ---- full-tests: rule-full-near (owner 2026-12-01 "dont allow full test run"): an agent runs its change's areas and named tests
def check_full_tests(a, verb=None):
    """Guard rule full-tests: no wide kit-tests run or whole product suite by an agent (the idle runs or a person's)."""
    if not str((a.get('hook') or {}).get('agent_id') or ''):
        return None   # the main session: a person's word runs there
    ft = str(a.get('cmd') or '')   # quoted text dropped: a message naming the flags is no run
    m = re.search(r'\s--?Area[:=\s]+([\w-]+(?:\s*,\s*[\w-]+)*)', ft, re.I)
    areas = [x for x in re.split(r'\s*,\s*', m.group(1)) if x] if m else []
    has_all = any(x.lower() == 'all' for x in areas)
    why = None
    if m := re.search(r'(?:\$env:|\b(?:set|export)\s+|^|[;&|(]\s*)(KIT_TESTS_(?:WIDE|FULL)|KIT_E2E_ALL)\s*=', ft, re.I):
        why = f"it sets {m.group(1)} (the idle runs' marker)"
    elif re.search(r'kit_tests\.py', ft, re.I) and re.search(r'\s--ask-full\b', ft, re.I):
        why = "kit_tests.py --ask-full is the owner's ask: the coordinator runs it"
    elif re.search(r'kit_tests\.py', ft, re.I) and (m := re.search(r'\s--?(Full|Set)\b', ft, re.I)):
        why = f'kit_tests.py --{m.group(1).lower()} runs most of the suite'
    elif re.search(r'kit_tests\.py', ft, re.I) and (has_all or len(areas) > _int('kitTests.maxAreas')):
        why = f"kit_tests.py --area with {'all' if has_all else f'{len(areas)} areas (over kitTests.maxAreas)'}"
    elif re.search(r'crafty\.py["\']?\s+check\b', ft, re.I) and re.search(r'\s-AllTests\b', ft, re.I):
        why = 'crafty.py check -AllTests runs the whole product suite'
    elif re.search(r'bossy\.py["\']?\s+decide\s+record\b', ft, re.I) and re.search(r'full-suite', ft, re.I):
        return "kit guard (rule-full-near): a full-suite yes is the coordinator's record of a person's word, never an agent's"
    if why and re.search(r'kit_tests\.py', ft, re.I) and not re.search(r'\s-AllTests\b', ft, re.I) \
            and (m := re.search(r'''\bKIT_DECISION\s*=\s*['"]?([\w.-]+)''', ft)):
        from bossy.lib import decide
        why = None if decide.full_suite_word(m.group(1)) else why   # the owner said yes to this full kit run
    if why:
        return (f'kit guard (rule-full-near): {why}; agents never run a full or near-full suite. Kit: python -X utf8 kitlib/tests/kit_tests.py (no '
                '-Area: the areas kitbag.py flow --impact-diff picks for your change); product: crafty.py check -Dir <module> -Step test -Tests '
                '<names> -Touched (e2e: -Step e2e, the diff\'s specs). The wide runs are the server sweep\'s idle runs or a person\'s; '
                'an owner-asked full kit run: ask the coordinator; it runs kit_tests.py --ask-full or records the owner\'s yes '
                '(decide record -Gate other -Item full-suite, 12 h) and passes you the id: KIT_DECISION=<id> KIT_TESTS_WIDE=1 kit_tests.py --full.')
    return None


adapters.register('guard', 'full-tests', {'check': check_full_tests})
