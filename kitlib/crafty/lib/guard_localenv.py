"""Guard rules deployed-env, large-writes, secrets, full-tests.
deployed-env (K56): no hand change of a deployed env's config or runtime without an owner's decision; large-writes: no bulk
synthetic data, scratch schema on a shared DB, big import, full dump or copied dependency / data tree; secrets: no command of an agent but kitty
prints a file with secrets (_kit/private_files.py) or runs a SQL client with a password or a remote host; full-tests: no wide kit-tests run or whole product suite by an agent.
Usage: imported by crafty.lib.guard (registers its rules at import). Exit codes: none (library).
Sections: L20-55 helpers · L58-98 deployed-env · L100-172 large-writes · L174-271 secrets · L274-1734 private files ·
  L1737-1772 full-tests"""
import os
import re
import shlex
import time

from _kit import adapters, private_files, proc
from _kit.fmt import ps_num
from _kit.jsonio import env_change_rx
from _kit.params import num as pnum
from _kit.vendors.secret_store import secret_paths


# ---- helpers: guard-scope functions (crafty.lib.guard), params as integers
def _g(name):
    """A guard-scope helper of crafty.lib.guard (imported late: guard_scripts imports _g while guard may still load)."""
    from crafty.lib import guard
    fn = getattr(guard, name)
    return _timed(fn, name) if _until and name in ('_git', 'drive_path') else fn


class _Slow(Exception):
    """The look at files inside wrappers took its time."""


_INNER_S = 1.5   # param-ok: a hook's work bound; seconds for the private-file rule's second reading (private_inner)
_until = []   # when that reading ends; empty: a typed command, no limit


def _tick():
    """End the second reading once its time is over; the seconds left."""
    if _until and (rest := _until[0] - time.monotonic()) <= 0:
        raise _Slow
    return rest if _until else 0


def _timed(fn, name):
    """fn inside that time."""
    def call(*a, timeout=20, **k):
        rest = _tick()
        out = fn(*a, **k, timeout=min(rest, timeout)) if name == '_git' else fn(*a, **k)
        _tick()
        return out
    return call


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
    rx = re.compile(env_chg)

    def change(text):
        env_doc = _ENV_DOC.sub(r' \1', _g('strip_docs')(text))
        env_txt = [_g('strip_data')(env_doc)] + [(m.group(1) or '') + (m.group(2) or '') for m in re.finditer(_g('C_ARG'), env_doc)]
        return next((em.group('verb') for em in map(rx.search, env_txt) if em), None)
    hit = change(raw)
    if hit is None or a.get('typed') and change(a['typed']):   # typed: judged already, its decision is used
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


# ---- private files: a command that names a private file (.env, keys, *.local.*, the secret store's) runs only in the forms below
# an allow list, never a list of readers: sort, awk, a later pipe stage and bash -c walked past one (revy-2391). A word counts when its
# file exists, so a pattern or a sentence naming .env passes. Names a program computes, and files a script opens itself, are out of reach.
_PRIV_FREE = {'ls', 'dir', 'test', '[', '[[', 'stat', 'du', 'rm', 'rmdir', 'mkdir', 'touch', 'chmod', 'wc', 'echo', 'printf', 'tee', 'cd', 'pushd', 'true', 'realpath', 'basename',
              'dirname', 'get-childitem', 'gci', 'test-path', 'remove-item', 'get-item'}   # print names, sizes or their own words, never the file's text
_PRIV_FILTER = {'grep', 'egrep', 'head', 'tail', 'wc', 'sort', 'uniq', 'cut', 'tr', 'cat', 'out-null'}   # may follow them: names in, names out
_PRIV_GIT = {'status', 'add', 'rm', 'ls-files', 'check-ignore', 'restore'}
# a name reused by another program, or text no split into commands holds: no form is known, every word counts
_PRIV_MIXED = re.compile(r'''<<|\$\(|`|<\(|\bxargs\b|\bparallel\b|-exec|-ok\b|-okdir|\beval\b|\bread\b|\bmapfile\b|\breadarray\b|\$\{?_|!\$|\bsort\b[^;&|\n]*--fi|!!|files0|\(\)|\bfunction\b|\balias\b|'''
                         r'''-pathspec-from|\bprintf\b[^;&|\n]*-v|\$\{\w+:?=|=~''')
_PRIV_CODE_GLOB = re.compile(rf'(?i)\.({private_files.CODE}|md)$')
# a git verb that prints text: a private file written, staged or deleted in the same call would show in it
_PRIV_GITSHOW = re.compile(r'\bgit\b[^;&|\n]*\s(?:diff\b(?![^;&|\n]*\s--(?:stat|shortstat|numstat|name-only|name-status)\b)|show|stash|format-patch|whatchanged|cat-file|archive|log\b[^;&|\n]*\s(?:-\w*[pu]|--(?:patch|unified|word-diff|color-words))|commit\b[^;&|\n]*\s-\w*v)\b')
_PRIV_REDIRECT = r"""(?<![<=\->])(?:\d|&)?>>?\|?[ \t]*(?![&(])((?:"[^"\n]*"|'[^'\n]*'|[^\s;&|<>"'])+)"""
# kit calls: text arguments of the verbs that only store or send them; env show / set, whose output is masked
_KIT_PY = r"""(?:\w+=[^\s;&|<>()'"$`]*\s+)*(?:timeout\s+\d+\s+)?python3?(?:\.exe)?\s+(?:-X\s+utf8\s+)?["']?[\w./:~-]*kitlib/"""
_KIT_ARGS = r"""(?:[ \t]+(?:"[^"$`\\]*"|'[^']*'|[^\s"'`$;&|<>()\\#]+))*"""
_KIT_SAYS = re.compile(rf"""(?:(?<=^)|(?<=[;&|\n]))[ \t]*{_KIT_PY}bossy/(?:kitbag\.py["']?\s+(?:state\s+todo|note\s+(?:save|find))|bossy\.py["']?\s+(?:learn|board\s+msg|decide\s+(?:ask|record)))\b({_KIT_ARGS})""")
_KIT_ENV = re.compile(rf"""(?:(?<=^)|(?<=[;&|\n]))[ \t]*(?:git(?:\s+-C\s+[\w./:~-]+)?\s+show\s+[\w./~^-]+:[\w./-]+\s*\|\s*)?{_KIT_PY}crafty/crafty\.py["']?\s+env\s+(?:show|set)\b({_KIT_ARGS})(?=[ \t]*(?:$|[;&|\n)]|\d?>))""", re.M)
_PRIV_SPLIT = re.compile(r'''[\s'"`=@<>;,()|&{}!+]+|(?<![A-Za-z]):|(?<=[A-Za-z]{2}):|:(?![\\/])''')
_PRIV_URL = re.compile(r'''(?i)\b(?!file:)[a-z][a-z0-9+.-]+://[^\s'"]*''')
_PRIV_TREE = re.compile(r'''(?<![\w.-])(?:rgrep\b|[ef]?grep\b(?=[^;&|\n]{0,4000}\s["']?(?:-[a-zA-Z0-9]*[rR]|-[a-zA-Z0-9]*d\s*["']?rec|--rec|--deref|--di))|git\b[^;&|\n]{0,4000}(?:--no-index|\sarchive\b)|(?<!mr )(?<!\.py )diff\b(?=[^;&|\n]{0,4000}\s(?:(?-i:-[a-zA-Z]*r)|--rec))'''
                        r'''|(?:rg|ag|ack)\b(?=[^;&|\n]{0,4000}\s\S)|tar\b(?=\s+(?-i:(?:-(?!-))?\w*[cru])|[^;&|\n]{0,4000}\s(?:(?-i:-(?!-)\w*[cru]\w*)|--create|--append|--update)\b)|(?:zip|7z|scp)\b(?=[^;&|\n]{0,4000}\s(?:-\w*r|a\s))|rsync\b|(?:cp|copy-item)\b(?=[^;&|\n]{0,4000}\s(?:(?-i:-[a-zA-Z]*[rRa])|--rec|--arch))|robocopy\b|compress-archive\b|findstr\b(?=[^;&|\n]{0,4000}\s/s))[^;&|\n]*''', re.I)
# quoted text first, then what is dropped: a kit call's message and its lint --org-terms file, the key ssh logs in with (used, never printed)
_PRIV_WORDS = re.compile(r'''("(?:[^"\\]|\\.)*"|'[^']*'|\\.)|(?<=\s)(?:-(?:Text|Body|Notes|Title|Why|Reason)\s+(?:"[^"$`]*"|'[^']*')|--org-terms\s+[\w./:~-]+)(?=\s|$)'''
                         r'''|((?:^|[;&|(\n]|\bdo\b)\s*(?:ssh|scp|sftp)\s(?:-[A-Za-z]+(?:\s+[^\s'"-][^\s'";&|]*)?\s+)*?)-i\s+(?:"[^"\s]+"|'[^'\s]+'|[^\s'";&|<>()$`]+)(?=\s)''')
_PRIV_FLOW = re.compile(r'''\bxargs\b(?:\s+-\S+(?:\s+\d+)?)*\s+(\S+)|-(?:exec|ok)(?:dir)?\s+(\S+)|(?:\$\(|`)\s*(?:find|fd|ls|git\s+ls-files)\b|\bsort\b[^;&|\n]*--fi\S*=-|\b(?:read|mapfile|readarray)\b[^\x00]{0,2000}<\s*<\(\s*(?:find|fd|ls|git\s+ls-files)\b|\|\s*(?:while\b[^;\n]*\bread|parallel)\b|\b(?:gci|get-childitem)\b[^;\n]*\|\s*(?:get-content|gc|cat|type|select-string|sls)\b''', re.I)
_PRIV_NODES = 20000   # names one check looks at
_PRIV_SHELL = re.compile(r'''(?i)(?:^|[\s;&|(/\\'"])(?:(?:ba|z|da|k)?sh|eval|cmd|powershell|pwsh|wsl|busybox)(?:\.exe)?(?=\s|$)''')   # ref-ok: shells expand a pattern quoted for them
_PRIV_CD = r'(?<![\w.-])(?:cd|pushd|chdir|sl|set-location|push-location)(?:(?![\w.-])|(?=\.\.))'   # with re.I; cd.. is one word there; ref-ok: typed commands
_PRIV_DOC = re.compile(r'''(?<!<)<<-?\s*(['"]?)(\w+)\1''')


def _private_leaf(f, stores):
    """True for a path that may hold secrets by its name (_kit.private_files.by_name, the login store's names)."""
    _tick()
    return private_files.leaf_of(f).lower() in stores or bool(private_files.by_name(f))


def _holds(f, stores):
    """True for a file that is there and holds secrets: by its name, or by its text."""
    return private_files.leaf_of(f).lower() in stores or bool(private_files.tier(f))


def _glob_form(w):
    """A shell pattern as glob knows it, never narrower: [..] is ?, an extended or nested group is *, {a,b} its words."""
    w = re.sub(r'\[(?:\[:\w+:\]|[^\]\s])+\]', '?', w)
    w = re.sub(r'[?*+@!]\([^()\s]*\)|(?<=/)\{\}', '*', w)   # e/{}: a name xargs or find puts there
    out = [re.sub(r'\{[^{},\s]*\.\.[^{},\s]*\}', '*', w)]
    for _ in range(3):
        m = re.search(r'\{([^{}\s]*,[^{}\s]*)\}', out[0])
        if not m:
            break
        out = [x.replace(m.group(0), s) for x in out for s in m.group(1).split(',')][:64]
    return out


def _pieces(text, shell_globs):
    """[(path-like piece, is a pattern)] of a text: each word as bash reads it and as typed, split where a program may split it (-f<file>, if=<file>, @<file>)."""
    from crafty.lib.guard_shell import bash_words
    seen, out = set(), []

    def put(w, live):
        for v in _glob_form(w) if live and re.search(r'[*?\[{]', w) else [w]:
            whole = set(re.split(r'[\s`;&|()<>{}]+|:[-=+]', v))   # the shell expands whole words: --include=*.json, if=* stay as typed
            for x in {v, v.replace('\\', '/'), re.sub(r'\\(.)', r'\1', v), re.sub(r'\\[nrt0]', ' ', v)}:
                for p in {x, *_PRIV_SPLIT.split(x)}:
                    for q in {p, p.lstrip('-'), re.sub(r'^--?[A-Za-z]', '', p), re.sub(r'^-[A-Za-z]{2,3}', '', p)} if p[:1] == '-' else {p}:
                        pat = live and q in whole and bool(re.search(r'[*?]', q))
                        if q and len(q) < 400 and not (re.search(r'[*?"<>|\n]', q) and not pat) and (q, pat) not in seen:
                            seen.add((q, pat))
                            out.append((q, pat))
    text = re.sub(r'\$\(\([^\n]*?\)\)', lambda m: re.sub(r'(?<=[\w)\s])\*(?=[\w($\s])', ' ', m.group(0)), _PRIV_URL.sub(' ', text))   # $((a * b)) multiplies
    todo = [(text, 0, True)]
    while todo:
        t, deep, live = todo.pop()
        for src in bash_words(t, source=True):
            w = (bash_words(src) or [src])[0]
            quoted, runs = re.match(r'''['"]''', src), re.match(r'"[^"]*(\$\(|`)', src)
            put(w, live and (not quoted or bool(runs)))
            if re.search(r'\s', w) and deep < 3 and w != t:
                todo.append((w, deep + 1, live and (not quoted or bool(runs or shell_globs and (deep == 0 or _PRIV_SHELL.search(t))))))
    for w in re.split(r'''[\s'"]+''', text):   # as typed: quotes no shell pairs (code, a heredoc)
        put(w, False)
    return out


def _with_vars(text):
    """The text with the values its own assignments and this environment give its $NAMEs: one text per combination (16 at most)."""
    vals = {}
    for m in re.finditer(r'''(?<![\w$.-])\$?(\w+)(\+?)=("[^"\n]*"|'[^'\n]*'|[^\s;&|()]*)''', text):
        v, had = m.group(3).strip('\'"'), vals.setdefault(m.group(1), [])
        had += [x + v for x in had[:16]] if m.group(2) else [v]
    for m in re.finditer(r'''(?m)(?:^|[;{(])[ \t]*\$(?:env:)?(\w+)(?:[ \t]+=[ \t]*|=[ \t]+)("[^"\n]*"|'[^'\n]*'|[^\s;&|()]+)''', text):   # ref-ok: a typed `$x = "v"`
        vals.setdefault(m.group(1), []).append(m.group(2).strip('\'"'))
    texts = [text]
    for _ in range(2):   # a value naming another variable
        for n in dict.fromkeys(re.findall(r'\$\{?(?:env:)?(\w+)', texts[0])):
            vs = vals.get(n) or [x.replace('\\', '/') for x in [os.environ.get(n) or ''] if n not in ('_', 'PWD', 'OLDPWD') and x and len(x) < 260 and os.pathsep not in x]
            if vs:
                texts = [re.sub(r'\$(?:env:)?' + n + r'(?!\w)|\$\{(?:env:)?' + n + r'\}', lambda m, v=v: m.group(0) if _assigned(m) else v, t) for t in texts for v in dict.fromkeys(vs)][:16]
    return list(dict.fromkeys(texts))


def _loops(text):
    """The values of a text's for loops as assignments (_with_vars reads them)."""
    return ' '.join(f'{m.group(1)}={v};' for m in re.finditer(r'\bfor\s+(\w+)\s+in\s+([^;\n]*)', text) for v in m.group(2).split()[:16] if re.fullmatch(r'[\w./:-]+', v)) if '$' in text else ''


def _assigned(m):
    """True for a $x that a statement sets (`$x = ..`)."""
    return m.group(0)[:1] == '$' and bool(re.match(r'[ \t]*=(?!=)', m.string[m.end():])) and bool(re.search(r'(?:^|[;{(\n])[ \t]*$', m.string[:m.start()]))


def _free_words(st, i, W, text):
    """The words of a pipeline stage that cannot put a file's text on the screen: None when its program is no known form."""
    leaf = W[0].lower() if W else ''
    if leaf in ('grep', 'egrep', 'fgrep', 'rg', 'ag', 'ack', 'select-string', 'sls'):
        return _grep_pattern(W)
    if not re.fullmatch(r'[\w\[.-]+', leaf) or any(_first(x) not in _PRIV_FILTER for x in st[i + 1:]):
        return None
    if re.search(r'(?<![<=\->])>(?![&(]|\s*/dev/null)', re.sub(_g('QUOTED_RX'), '', st[i])) and _runs(text) and any(re.search(r'[*?]', q) or _private_leaf(q, ()) for x in _words(_no_targets(st[i]))[1:] for q in re.split(r'''[\s'"()|;&<>]+|\\n''', x)):
        return None   # its words land in a file another program reads or runs
    if leaf in ('tee', 'rm', 'cp', 'touch', 'remove-item') and _PRIV_GITSHOW.search(text):
        return None   # a tracked file's change would be shown
    if leaf in _PRIV_FREE - ({'tee'} if '<' in st[i] else set()) or leaf == 'find':
        ok = W[1:]
    elif leaf == 'cp' and len(W) > 2 and all(re.fullmatch(r'-[nfpav]+', x) for x in W[1:] if x[:1] == '-'):
        ops = [x for x in W[1:] if x[:1] != '-']
        alone = not re.search(r'[;&|\n]', re.sub(r'^\s*cd\s+[\w./:~-]+\s*&&', '', text).strip())
        if alone and len(ops) == 2 and private_files.leaf_of(ops[0]) == private_files.leaf_of(ops[1]) and private_files.by_name(ops[1]) == 'holder' and '$' not in ops[1] and not os.path.isdir(ops[1]):
            return ops   # .env to another folder's .env, nothing after it
        return W[-1:]   # written, not read
    elif leaf == 'openssl' and W[1:2] == ['x509'] and '-noout' in W:
        return W[2:]   # a certificate's own fields
    elif leaf == 'curl':
        return [W[k + 1] for k, x in enumerate(W[:-1]) if x in ('--cert', '--key', '--cacert', '-E')]   # used, never printed
    elif (leaf == 'docker-compose' or leaf == 'docker' and W[1:2] == ['compose']) and set(W) & {'up', 'down', 'ps', 'build', 'pull', 'restart', 'stop', 'start', 'logs'} and not set(W) & {'config', 'convert', 'run', 'exec'}:
        return [W[k + 1] for k, x in enumerate(W[:-1]) if x == '--env-file'] + [x for x in W if x[:11] == '--env-file=']
    elif leaf == 'node' and (m := re.match(r'node\0((?:--env-file(?:-if-exists)?[=\0][^\0]+\0)+)(?!-|/(?:dev|proc)/)[^\0]', '\0'.join(_words(re.sub(r'''\d*[<>]+&?\s*(?:"[^"]*"|'[^']*'|(?:\\.|[^\s<>\\])+)''', ' ', st[i]))))):
        return m.group(1).split('\0')[:-1]   # a script file (never one on stdin): it loads them itself
    elif leaf == 'git':
        k = 3 if W[1:2] == ['-C'] else 1
        out = [x for x in W[k:] if re.match(r':(?:[!^]|\(exclude\))', x)]   # left out by git, not read
        if W[k:k + 1] == ['grep']:
            return _grep_pattern(W[k:]) + out
        if W[k:k + 1] == ['diff'] and '--no-index' not in W and all(re.fullmatch(r'--(stat|shortstat|numstat|name-only|name-status|cached|staged)?', x) for x in W[1:] if x[:1] == '-') and re.search(r'\s--(stat|short|num|name)', st[i]):
            return W[k + 1:]
        if W[k:k + 1] == ['log'] and all(re.fullmatch(r'-\d+|-n\d*|--(oneline|stat|name-only|name-status|no-patch|follow|all|(format|pretty|since|until|author|date)=.*)?', x) for x in W[k + 1:] if x[:1] == '-'):
            return W[k + 1:]
        if set(W[k:k + 1]) & {'add', 'commit', 'rm', 'restore'} and _PRIV_GITSHOW.search(text):
            return None   # the staged text could be shown
        if W[k:k + 1] == ['commit'] and all(x in ('-m', '-q', '-qm', '--') for x in W[k + 1:] if x[:1] == '-'):
            return W[k + 1:]
        if not (set(W[k:k + 1]) & _PRIV_GIT and all(re.fullmatch(r'-[AfunqrsC]+|--(cached|exclude-standard|error-unmatch|short|porcelain|ignored|staged|force|all|no-index)?', x) or x in ('-v', '--verbose') and W[k] == 'check-ignore' for x in W[1:] if x[:1] == '-')):
            return out
        ok = W[1:]
    else:
        return None
    text = leaf in ('echo', 'printf')
    return [x for k, x in enumerate(ok) if text or x[:1] != '-' and not (k and leaf != 'git' and re.match(r'--(fi(?!le-type)|ex)[^=]*$', ok[k - 1]))]


def _grep_pattern(W):
    """The pattern operand of a search and what it leaves out: no pattern with -e / -f, whose operands are files; -q alone prints nothing."""
    out = [x for x in W[1:] if re.match(r'--exclude(-dir)?=', x)]
    if W[0].lower() in ('select-string', 'sls') or any(re.match(r'-[a-zA-Z0-9]*[ef]|--(reg|fil|match)', x) for x in W[1:]):
        return out
    if '-q' in W[1:] and all(x == '-q' for x in W[1:] if x[:1] == '-'):
        return W[1:]
    k = next((k for k, x in enumerate(W[1:], 1) if x[:1] != '-' and not (W[k - 1][-1:] in 'ABCmgtTd' and re.fullmatch(r'-[a-zA-Z]+', W[k - 1]))), 0)
    return out + W[k:k + 1] if k else out


def _words(text, typed=False):
    from crafty.lib.guard_shell import bash_words
    return bash_words(text, source=typed)


def _first(stage):
    return (_words(stage) or [''])[0].lower()


def _no_targets(text):
    """The text without its > targets (written, not read); a quoted > is text."""
    return re.sub(r'''("(?:[^"\\]|\\.)*"|'[^']*'|\\.)|(?<![<=\->])(?:\d|&)?>>?\|?[ \t]*(?![&(])(?:"[^"\n]*"|'[^'\n]*'|[^\s;&|<>"'])+''', lambda m: m.group(1) or ' ', text)


def _open_text(text, mixed):
    """The text without the words known to print nothing: the stages of the free forms, search patterns, > targets."""
    from crafty.lib.guard_basetools import split_shell_statements
    from crafty.lib.guard_shell import bash_words
    if mixed or _PRIV_MIXED.search(text):
        return text if mixed or '<<' in text else _no_targets(text)
    out = []
    for st in split_shell_statements(text, 'Bash'):
        st = [re.sub(r'^(?:(?:do|then|else|elif|if|while|until|!|\{|\()\s*(?=\s|\()\s*)+|(?<=\s)[)}]+$', '', x).lstrip('( ') for x in st]
        for i, x in enumerate(st):
            y = _no_targets(x)
            words, keep = bash_words(y, source=True), []
            free = list(_free_words(st, i, bash_words(y), text) or [])
            search = bool(re.search(r'grep|^(?:rg|ag|ack|select-string|sls)$|^git$', _first(x)))
            for w in words:
                v = (bash_words(w) or [''])[0]
                if v in free and not (search and re.search(r'[*?\[{]', re.sub(_g('QUOTED_RX'), '', w))):   # an unquoted pattern the shell expands names files
                    free.remove(v)
                else:
                    keep.append(w)
            out.append(' '.join(keep) if len(keep) < len(words) else y)
    return '\n'.join(out)


def _expand(pattern, left, hidden):
    """The files a shell pattern names; None when it walks past the node cap."""
    import fnmatch
    parts = pattern.replace('\\', '/').split('/')
    at = [parts[0] + '/' if parts[0] else '/'] if len(parts) > 1 else ['']
    for i, part in enumerate(parts[1:] if len(parts) > 1 else parts):
        nxt = []
        for d in at:
            if not re.search(r'[*?]', part):
                nxt.append(os.path.join(d, part))
                continue
            try:
                names = os.listdir(d or '.')
            except OSError:
                continue
            left[0] -= len(names)
            if left[0] < 0:
                return None
            nxt += [os.path.join(d, n) for n in names if (hidden or part[:1] == '.' or n[:1] != '.') and fnmatch.fnmatch(n, part)]
        at = nxt
    return at


def _ignored(f):
    """True for a file git ignores: a plain rg skips it."""
    git = _g('_git')
    return git('-C', os.path.dirname(f), 'check-ignore', '-q', '--', os.path.basename(f)).code == 0


def _tree_private(roots, names, stores, left, deep=True, hidden=True, out=(), skip=None):
    """The first private file under the roots whose name fits one of the patterns ('' none; a tree over the node cap: its folder)."""
    import fnmatch
    code = names and all(_PRIV_CODE_GLOB.search(n) and not n.startswith('.') for n in names)
    for r in roots:
        for d, subs, files in os.walk(r):
            subs[:] = [s for s in subs if deep and s not in ('.git', 'node_modules') and (hidden or s[0] != '.')]
            left[0] -= len(files) + len(subs)
            if left[0] < 0 and code:   # only an x.local.md could hide here
                left[0] = 0
                return ''
            if left[0] < 0:
                return f'a private file under {r} (too many files to check: name a smaller folder)'
            for n in files:
                if (hidden or n[0] != '.') and (not names or any(fnmatch.fnmatch(n.lower(), g.lower()) for g in names)) and not any(fnmatch.fnmatch(n, g) for g in out) and _private_leaf(os.path.join(d, n), stores) and _holds(os.path.join(d, n), stores) and not (skip and skip(os.path.join(d, n))):
                    return os.path.join(d, n).replace('\\', '/')
    return ''


def _docs(text, fn):
    """The text with each heredoc's lines replaced by fn(opener line, its << match, body, the text after it); one pass."""
    lines = text.split('\n')
    if not _PRIV_DOC.search(text):
        return text
    import bisect
    at, out, i = {}, [], 0
    for k, x in enumerate(lines):
        at.setdefault(x.strip(), []).append(k)
    while i < len(lines):
        m = _PRIV_DOC.search(lines[i])
        ends = at.get(m.group(2), []) if m else []
        k = bisect.bisect_right(ends, i)
        if k < len(ends):
            out.append(fn(lines[i], m, '\n'.join(lines[i + 1:ends[k]]), lambda e=ends[k]: '\n'.join(lines[e + 1:])))
            i = ends[k]
        else:
            out.append(lines[i])
        i += 1
    return '\n'.join(out)


def _runs(text):
    """True when a command of the text may run or read a file written before it."""
    from crafty.lib.guard_basetools import split_shell_statements
    return bool(re.search(r'\$\(|`|<\(', text)) or any(_first(x) not in _PRIV_FREE | _PRIV_FILTER | {'git', ''} for st in split_shell_statements(text, 'Bash') for x in st)


def _written(line, m, body, rest):
    """A quoted heredoc a cat writes to a file nothing else in the call names or runs is data: its opener alone is left."""
    last = re.split(r'&&|[;|]', re.sub(_g('QUOTED_RX'), 'q', line[:m.start()] + ' ' + line[m.end():]))[-1]
    to = re.search(r'>\s*(?!/dev/)([^\s<>;&|]+)', last)
    if m.group(1) and to and '<<' not in line[:m.start()] + line[m.end():] and not re.search(r'(?:^|\s)#', line) and re.fullmatch(r'\s*cat\b[^;&|(`$]*', last):
        after = rest()
        if not _runs(after):
            return line[:m.start()] + ' ' + line[m.end():]
    return f'{line}\n{body}\n{m.group(2)}'


def _ansi(m):
    """$'..' as bash reads it, each odd character escaped."""
    s = re.sub(r'\\(x[0-9a-fA-F]{1,2}|[0-7]{1,3}|u[0-9a-fA-F]{1,4}|U[0-9a-fA-F]{1,8}|.)', lambda e: chr(min(int(e.group(1)[1:], 16), 0x10ffff)) if re.match(r'[xuU][0-9a-fA-F]', e.group(1)) else chr(int(e.group(1), 8) % 256) if e.group(1)[0] in '01234567' else e.group(1), m.groupdict().get('a') or m.group(1) or '')
    return re.sub(r'([^\w./:~-])', r'\\\1', s)


def _dropped(m):
    """What _PRIV_WORDS leaves of a match: quoted text and the ssh call stay; a message goes only in a kit script's own statement."""
    if m.group(1) or m.group(2):
        return m.group(1) or m.group(2)
    before = re.split(r'[;&|\n]', re.sub(_g('QUOTED_RX'), 'q', m.string[:m.start()]))[-1]
    return ' ' if re.match(r'\s*(?:\w+=\S*\s+)*(?:timeout\s+\S+\s+)?python3?(?:\.exe)?\s+(?:-X\s+utf8\s+)?[\w./:~$-]*kitlib/\w+/\w+\.py\s', before) else m.group(0)


def _kit_text(raw):
    """The command without what kit calls only name: the quoted texts of a todo, note, learn or message (naming is not reading), the files of
    crafty.py env show / set (masked output). Only in a call that starts a statement, outside quotes and heredocs, with nothing renamed."""
    raw = str(raw or '')
    if 'kitlib' not in raw or re.search(r'\b(?:python3?|timeout|git)\s*\(\s*\)|\b(?:function|alias)\b|\$\{?_(?!\w)', raw):   # $_: the last argument
        return raw

    def named(m, rx):
        before = m.string[:m.start()]
        if '<<' in before or re.search(r"""['"`\\]|\$\(""", re.sub(_g('QUOTED_RX'), '', before)):
            return m.group(0)
        if rx is _KIT_ENV:
            return ' kit-env ' + ' '.join(x for x in _words(m.group(1)) if re.fullmatch(r'-\w+', x))
        return m.group(0)[:m.start(1) - m.start()] + re.sub(r""""[^"]*\s[^"]*"|'[^']*\s[^']*'""", 'text', m.group(1))
    for rx in (_KIT_SAYS, _KIT_ENV):
        raw = rx.sub(lambda m, rx=rx: named(m, rx), raw)
    return raw


def _py_docs(text):
    """The text with $' split in the body of a quoted heredoc that feeds python or node: no shell reads it there (a regex's '\\.env$')."""
    def body(line, m, body, rest):
        if m.group(1) and re.fullmatch(r"""\s*(?:cd\s+[\w./:~-]+\s*(?:&&|;)\s*)?(?:\w+=[\w./:-]*\s+)*(?:python3?|node)(?:\.exe)?(?:\s+-X\s+utf8|\s+-u)*(?:\s+-)?\s*""", line[:m.start()]) \
                and re.fullmatch(r'[\w\s./:~=&;|-]*', text[:text.index(line)]):
            body = body.replace("$'", "$ '")
        return f'{line}\n{body}\n{m.group(2)}'
    return _docs(text, body)


def private_read(raw, cwd):
    """The private file a command could print (its path), '' when none: every word of every stage, redirect and quoted script."""
    text = _docs(re.sub(r'\\\r?\n', '', str(raw or '')).replace('\r\n', '\n'), _written)
    text = _py_docs(text)
    stores = {re.split(r'[\\/]', p.rstrip('\\/'))[-1].lower() for p in secret_paths()}
    quotes = r"""("(?:[^"\\]|\\.)*"|(?<!\$)'[^']*')|(\$')"""
    left, mixed = [_PRIV_NODES], "$'" in text and bool(re.search(r'(?:^|\s)#|<<', text) or any(m.group(2) for m in re.finditer(quotes, text)))
    if not mixed and not re.search(r'\b(?:ssh|scp|sftp|python3?|timeout)\s*\(\s*\)|\b(?:function|alias)\b', text):   # a freed name redefined
        head, sep, rest = text.partition('<<')
        text = _PRIV_WORDS.sub(_dropped, head) + sep + rest
    text = re.sub(r'\$PWD\b|\$\{PWD\}|\$\(pwd\)|`pwd`', '.', re.sub(r'(?<![\w./])~[-+](?=/)', '$OLDPWD', text))
    ansi = r"\$'((?:[^'\\]|\\.)*)'"
    both = dict.fromkeys((re.sub(ansi, _ansi, text) if mixed else text, re.sub(r'''("(?:[^"\\]|\\.)*"|(?<!\$)'[^']*')|''' + ansi.replace('((', '(?P<a>(', 1), lambda m: m.group(1) or _ansi(m), text)))
    texts = list(dict.fromkeys(re.sub(r'\$\{\w+(?:%|#|/)[^{}\n]*\}', '$_x', t) for x in both for t in _with_vars(x.replace('$"', '"'))))   # ${x%%:*}: a value no one knows here
    for t in texts:
        if hit := _private_in(t, os.path.abspath(cwd), stores, left, mixed, 5000 // len(texts)):
            return hit
    return ''


def _private_in(text, cwd, stores, left, mixed, most):
    drive, rooted = _g('drive_path'), _g('is_rooted')
    docs, asked = [], cwd

    def program(line, m, body, rest):   # a program on stdin: its words count, its * is no pattern
        if _PRIV_SHELL.search(line) or not m.group(1) and re.search(r'\$\(|`', body):
            return f'{line}\n{body}\n{m.group(2)}'
        docs.append(body)
        return _no_targets(line) if re.match(r'\s*(?:cat|tee)\b[^;&|`$]*$', line) else line
    text = _docs(text, program)
    if (m := re.search(r'''\bgit\b[^;&|\n]*\s(?:show|cat-file|diff|log)\b[^;&|\n]*?\s["']?[^\s:"']*:([^\s"';&|]+)''', text)) and '!' not in m.group(0) and _private_leaf(m.group(1), stores):
        return m.group(1)
    shell, whole = bool(_PRIV_SHELL.search(text)), '\n'.join([text, *docs])   # a regex's \.env is no /.env
    body = [(p, False) for p, _ in _pieces('\n'.join(docs), False)] if docs else []
    every = _pieces(text, shell) + body
    opened = _open_text(text, mixed)
    words = every if opened == text else _pieces(opened, shell) + body
    if _PRIV_GITSHOW.search(text):   # a tracked file written here shows in the diff
        words = words + [(p, False) for t in re.findall(_PRIV_REDIRECT, text) for p, _ in _pieces(t, False)]
    if len(every) > most:
        if any(pat for _, pat in words) or _PRIV_TREE.search(text) or _PRIV_FLOW.search(text):
            return 'a private file a pattern or folder here may hold (too many words to check: split the command)'
        cwd = ''   # too long to look up each word: names alone decide

    def host(p):
        return re.match(r'[\\/]{2}', p)   # a network path: never asked, its name decides

    def full(p, base):
        p = drive(os.path.expanduser(p) if p[:1] == '~' else p)
        return p if rooted(p) else os.path.join(base, p)
    bases = [cwd or os.getcwd()] + ([os.path.expanduser('~')] if re.search(r'''(?m)\bcd\s*($|[;&|])''', text) else [])
    for p, pat in every if cwd else ():
        p = p.split('$')[0].rpartition('/')[0] if '$' in p else p
        if len(bases) < 16 and p not in ('', '.', '/', '\\', './') and not host(p):   # a lone \\ is no drive root
            for b in bases[:]:
                for d in ((_expand(full(p, b), left, False) or [])[:16] if pat and re.search(_PRIV_CD, text, re.I) else [full(p, b)]):
                    if os.path.isdir(d) and (d := os.path.abspath(d)) not in bases:
                        bases.append(d)
    if (m := re.match(r'''\s*cd\s+("[^"$`]+"|[^\s;&|"'$`]+)\s*(?:&&|;|\n)''', text)) and len(re.findall(_PRIV_CD + r'|\bpopd\b|\bpop-location\b', text, re.I)) == 1 and '..' not in text[m.end():] and os.path.isdir(d := full(m.group(1).strip('"'), cwd)):
        bases = [os.path.abspath(d)] + [b for b in bases if b not in (cwd, os.path.abspath(d))]   # a leading cd to a folder that is here: the session's own folder is left
    lost = re.search(r'''(?:\b(?:cd|pushd|chdir|sl|set-location|push-location)|\s-C|--directory|--chdir)[\s=]+["']?(?:[^\s;&|"']*[$`%]|-(?=[\s;&|]|$))''', text, re.I) or not cwd or len(bases) >= 16   # the folder is not known: a private name is enough

    def real(f):
        try:
            return not host(f) and os.path.isfile(f) and (_private_leaf(f, stores) or _private_leaf(os.path.realpath(f), stores)) and _holds(f, stores)
        except (OSError, ValueError):
            return False
    for p, pat in words:
        if pat:
            if not re.search(r'[\w.*?]', p):
                continue
            leaf = p.replace('\\', '/').rsplit('/', 1)[-1]
            if '$' in p or lost:
                import fnmatch
                if leaf[:1] == '.' and any(fnmatch.fnmatch(x, leaf) for x in ('.env', '.netrc', '.npmrc')):
                    return p
            if '$' in p or host(p):
                continue
            if '**' in p and 'globstar' in text:
                return f'a private file {p} may match (a ** pattern is not checked: name the folder)'
            for b in bases:
                hits = _expand(full(p, b), left, bool(re.search(r'dotglob|\{\}', text)))
                if hits is None:
                    return f'a private file {p} may match (too many files to check: name a smaller folder)'
                if hit := next((h for h in hits if real(h)), ''):
                    return hit.replace('\\', '/')
            continue
        named = _private_leaf(p, stores)
        if named and (re.search(r'\$[\w{(@*?!#-]', p) or re.search(r'(?:^|[;&|\n])\s*(?:mv|ln|rsync|tar|cp)\s', text) and not os.path.exists(full(p, bases[0])) or '%' in p or lost or host(p) or os.name == 'nt' and p in whole and re.match(r'/(?![A-Za-z](/|$))', p)) and re.search(r'\.\w|environ$', p.rsplit('/', 1)[-1]):
            return p   # an unknown folder, a Git Bash root
        if (cwd or named) and (hit := next((f for b in bases if real(f := full(p, b))), '')):
            return hit.replace('\\', '/')
    def folders(part):
        src, free = _words(part, True), _grep_pattern(_words(part)) if re.match(r'(?i)[ef]?grep$|rg$|ag$|ack$', _first(part)) else []
        for w in src[1:]:
            if (v := (_words(w) or [''])[0]) in free and len(src) > 2:
                free.remove(v)
                src.remove(w)
        if re.match(r'(?i)(?:cp|scp|rsync|robocopy|copy-item)$', _first(part)) and len(src) > 2:
            src = [w for w in src if w[:1] != '-'][:-1]   # its last word is written
        part = ' '.join(src)
        ps = [x for x in _pieces(part, True) if '$' not in x[0] and not host(x[0]) and (x[0].strip('/\\') or x[0] == '/' and '/' in _words(part))]
        dirs = [os.path.abspath(d) for p, pat in ps for b in bases for d in ((_expand(full(p, b), left, False) or []) if pat else [full(p, b)]) if os.path.isdir(d)]
        return list(dict.fromkeys(dirs or ([] if len([w for w in _words(part)[1:] if w[:1] != '-']) > 1 else bases)))   # a folder that is not here (a remote host's)
    scripts = [text] + ([m.group(0)[1:-1] for m in re.finditer(_g('QUOTED_RX'), text)] if shell else [])
    for part in (re.sub(_g('QUOTED_RX'), lambda q: 'x' if re.search(r'[\s;&|]', q.group(0)) else q.group(0), s) for s in scripts):
        for m in _PRIV_TREE.finditer(part):
            names = [x for w in re.findall(r'''--include[= ]["']?([^\s"']+)|\s(?:-g|--i?glob)[= ]*["']?([^\s"'!]+)''', m.group(0)) for x in _glob_form((w[0] or w[1]).replace('\\', ''))]
            pattern = r'''\s(?:-(?!-)\w*[ef]\s*|--(?:regexp|file)[= ]\s*)(?:"[^"]*"|'[^']*'|\S+)'''
            if re.match(r'(?i)(?:rg|ag|ack)\b', m.group(0)) and re.search(r'(?<!\|)\|\s*$', part[:m.start()]) \
                    and len([w for w in _words(re.sub(pattern, ' ', m.group(0)))[1:] if w[:1] != '-']) < (1 if re.search(pattern, m.group(0)) else 2):
                continue   # a pattern alone: it reads the pipe
            searched = re.match(r'(?i)(?:rg|ag|ack)\b', m.group(0)) and not re.search(r'\s(?:-(?!-)\w*[u.]|--hidden|--no-ignore|--unrestricted|(?:-g|--i?glob)[= ]*["\']?[^\s"\'!])', m.group(0))   # a -g that names files, hidden and ignored files stay out
            if hit := _tree_private(folders(m.group(0)), names, stores, left, hidden=not searched, out=re.findall(r'''--exclude[= ]["']?([^\s"']+)''', m.group(0)), skip=_ignored if searched else None):
                return hit
        lists = list(re.finditer(r'(?<![\w./-])(?:find|fd|ls|gci|get-childitem|git\s+ls-files)\b[^;|\n)]*', part, re.I))
        ends = [m.end() for m in _PRIV_FLOW.finditer(part) if (m.group(1) or m.group(2) or '?').lower() not in _PRIV_FREE]
        for m in dict.fromkeys(x for e in ends for x in [*[y for y in lists if y.start() < e][-1:], *[y for y in lists if part[:y.start()].rstrip()[-1:] in ('(', '`')]] or lists[:1]):
            names = [x for w in re.findall(r'''(?<!-not )(?<!! )-i?name\s+["']?([^\s"']+)''', m.group(0)) for x in _glob_form(w.replace('\\', ''))]
            if re.search(r'\s-o\s', m.group(0)) and len(names) < 2:
                names = []   # find x -name a -o -type f
            ls = m.group(0).lower().startswith(('ls', 'g')) and not m.group(0).startswith('git')
            if hit := _tree_private(folders(re.split(r'\s-(?:exec|ok|i?name|type)', m.group(0))[0]), names, stores, left, not ls or bool(re.search(r'\s-(\w*R|r)', m.group(0))), not ls or bool(re.search(r'(?i)\s-(\w*a|force)', m.group(0)))):
                return hit
    at, odd = _cd_folders(text, cwd or os.getcwd(), bases[0], full, left)
    moving = bool(_moving(whole) or _MV_CODE.search(whole))
    there = [asked, *bases] if odd or not cwd else at   # a folder not known here: each one the text names
    codes = [re.sub(r'\\(["\\$`])', r'\1', m.group(0)[1:-1]) if m.group(0)[0] == '"' else m.group(0)[1:-1] for m in re.finditer(_g('QUOTED_RX'), text)] if moving and re.search(r'(?i)\b(?:py|python[\d.]*|node|perl|ruby|php|deno|bun|pwsh|powershell|[gmn]?awk)(?:\.exe)?\b', text) else []   # ref-ok: typed commands
    runs = shell or re.search(r'(?:^|[;&|\n])\s*(?:(?:source|\.|make|at|crontab|ssh)\s|[\w~.-]*/[\w./-]+)', text)
    for s in (*(docs if runs else ()), *re.findall(r'[<>]\(([^()]*)\)', text)) if moving else ():   # a script a heredoc writes, <(..)
        if hit := _moves(s, there, full, stores, left):
            return hit
    for c in dict.fromkeys([*codes, *docs, *([text] if '::' in text else [])]) if moving else ():
        if hit := _code_moves(c, os.path.join(asked, 'x'), [asked, *(b for b in bases if b != asked)], full, stores, left):
            return hit
    plain = lambda s: re.sub(r'\\(["\\$])', r'\1', s)
    nested = [plain(s) for s in scripts[1:]]
    for _ in range(3):   # bash -c in bash -c
        scripts += nested
        nested = [plain(m.group(0)[1:-1]) for s in nested[:40] for m in re.finditer(_g('QUOTED_RX'), s)]
    for s in dict.fromkeys([*scripts, *re.findall(r'\$\(([^()]*)\)|`([^`]*)`', text)]):
        s = s if isinstance(s, str) else ''.join(s)
        if hit := moving and _moves(s, there, full, stores, left) or _git_grep(s, at, full, stores, odd or not cwd) or _git_patch(s, at, full, stores, odd or not cwd):
            return hit
    return ''


_GG_FLAGS = re.compile(r'-[iwEFPGnhHclLoqWp]+|-[ABCm]?\d+|--(?:ignore-case|word-regexp|extended-regexp|basic-regexp|perl-regexp|fixed-strings|line-number|column|count|files-with-matches|name-only|only-matching|heading|break|cached|full-name|show-function|function-context|text|quiet|(?:no-)?color(?:=\w+)?|(?:max-depth|max-count|context|after-context|before-context|threads)=\d+)')
_PRIV_SLOW = 'a private file (git did not answer in time: name a folder)'
_GG_KIND = re.compile(r'--(?:ignore-case|word-regexp|extended-regexp|basic-regexp|perl-regexp|fixed-strings)')


def _cd_folders(text, cwd, first, full, left):
    """(the folders a command of the text may run in: its own and each one a cd, --chdir or git folder names; True when one is not known
    here). first: where the text's git runs when a leading cd left cwd."""
    if (top := r'\$\(git rev-parse --show-toplevel\)') and re.search(top, text):
        at = _g('_git')('-C', first, 'rev-parse', '--show-toplevel')
        text = re.sub(top, lambda m: at.out.strip() if not at.code else m.group(0), text)
    out, lost = [first], False
    for m in re.finditer(rf"""(?:{_PRIV_CD}|--chdir|--git-dir|--work-tree|\bGIT_(?:DIR|WORK_TREE))((?:[ \t]+-(?:[A-Za-z]\w*|-))*)(?:[ \t]*[=:][ \t]*|[ \t]+|(?=[;&|)\n.]|$))("[^"]*"|'[^']*'|[^\s;&|()"']*)""", text, re.I):
        to = m.group(2).strip('"\'') or '~'
        if to == '-':
            continue   # back to one of these
        if re.search(r'[$`%]', to) or len(out) > 32:
            lost = True
            continue
        there = os.path.abspath(full(to, cwd)) == first
        made = bool(re.search(r'(?i)\b(?:mkdir|md|new-item|install|init)\b', text[:m.start()]))   # a new folder is not there yet: a cd .. from it counts
        for b in out[:]:
            for d in _expand(full(to, b), left, False) or [] if re.search(r'[*?]', to) else [full(to, b)]:
                d = os.path.abspath(os.path.dirname(d) if os.path.basename(d) == '.git' else d)
                there = there or os.path.isdir(d)
                if d not in out and (made or os.path.isdir(d)):
                    out.append(d)
        lost = lost or not there and bool(re.search(r'(?i)\b(?:clone|worktree|wt|mv|cp|ln|tar|unzip|move-item|copy-item)\b', text[:m.start()]))   # this call fills it
    return out, lost


def _git_grep(text, bases, full, stores, lost=False):
    """The tracked private file a git grep of the text would print a line of: git itself is asked; an option or commit it does not know counts as a match."""
    from crafty.lib.guard_basetools import split_shell_statements
    git = _g('_git')
    for st in (x for s in split_shell_statements(text, 'Bash') for x in s if re.search(r'\bgit\b', x)):
        W = _words(_no_targets(st))
        if any(re.match(r'(?is)(?:alias\.[^=]*|GIT_CONFIG_VALUE_\d+)=(?:.*[^\w-])?(?:grep|(?:diff|show)\b(?!.*\s(?:--(?:\w*stat|name-only|name-status|quiet|no-patch)|-s)\b)|log\b.*\s-p)\b', x) for x in W) or any(re.match(r'(?i)alias\.', a) and re.search(r'(?<![\w-])(?:grep|(?:diff|show)\b(?!.*\s(?:--(?:\w*stat|name-only|name-status|quiet|no-patch)|-s)\b)|log\b.*\s-p)\b', b) for a, b in zip(W, W[1:])):
            return 'a private file a git alias may print (use the git command itself)'
        if 'grep' not in W or not any(re.fullmatch(r'(?:.*[\\/])?git(?:\.exe)?', w) for w in W[:W.index('grep')]):
            continue
        k = W.index('grep')
        end = W.index('--', k) if '--' in W[k:] else len(W)
        A, spec, pats, ops, odd = W[k + 1:end], W[end + 1:], [], [], any(x.lower().startswith('grep.') for x in W[:k])
        while A:
            x = A.pop(0)
            if re.fullmatch(r'-[a-zA-Z]*e', x) and A:
                pats.append(A.pop(0))
                x = x[:-1]
            elif x[:2] == '-e':
                pats.append(x[2:])
                continue
            elif re.fullmatch(r'-[a-zA-Z]*[ABCm]|--(?:max-depth|max-count|context|after-context|before-context|threads)', x) and A:
                A.pop(0)
                x = re.sub('[ABCm]$', '', x) if x[:2] != '--' else '-'
            if x[:1] != '-':
                ops.append(x)
            elif x != '-':
                odd = odd or not _GG_FLAGS.fullmatch(x)
        flags = [f'-{c}' for c in 'iwEFPG' if any(re.match(r'-(?!-)\w', x) and c in x.split('e')[0] for x in W[k + 1:end])] + [x for x in W[k + 1:end] if _GG_KIND.fullmatch(x)]
        if not pats:
            pats, ops = ops[:1], ops[1:]
        odd = odd or not pats or any(re.search(r'\$[\w{(]|`', p) for p in pats)
        if 'xargs' in W[:k] or any(re.search(r'[$`]', x) for x in ops):
            return 'a private file an old commit may hold (name the commits)'
        given, at = spec, [W[i + 1] for i, x in enumerate(W[:k]) if x == '-C']
        if (lost or any(re.search(r'[$`]', c) for c in at)) and not (given and all(_PRIV_CODE_GLOB.search(x) for x in given)):
            return 'a private file in a folder not known here (name the folder)'
        for b in bases:
            for c in at:
                b = full(c, b)
            revs = ops if end < len(W) else [x for x in ops if re.fullmatch(r'[^:*?\s][^*?\s]*', x) and not os.path.exists(full(x, b))]   # looked up where git runs
            spec = [] if any('$' in x for x in given) else given + [x for x in ops if x not in revs]
            if loose := [x for x in W[k + 1:end] if re.match(r'--(?:no-in|unt)', x)]:   # files git does not track
                every = any(x[:7] == '--no-in' for x in loose) or any(x[:7] == '--no-ex' for x in W[k + 1:end])
                if hit := _tree_private([b], [], stores, [_PRIV_NODES], skip=None if every else _ignored):
                    return hit
            query = ['grep', '-l', '-z', '--full-name', *flags, *(y for p in pats for y in ('-e', p))]
            if revs:   # an old commit may hold one that is gone here
                got = git('-C', b, *(['grep', '-l', '-z', '--full-name', '-e', ''] if odd else query), *revs, '--', *spec)
                if got.code < 0:
                    return _PRIV_SLOW
                hits = [f for f in (got.out or '').split('\0') if f and _private_leaf(f.rsplit(':', 1)[-1], stores)]
                for n, f in enumerate(hits):
                    leaf = private_files.leaf_of(f)
                    if n > 20 or leaf.lower() in stores or private_files.by_name(f.rsplit(':', 1)[-1]) != 'text' or (old := git('-C', b, 'show', f)).code or private_files.text_secret(old.out or '', leaf):
                        return f
                continue
            top, held = _tracked(git, b, spec, stores)
            if held is None:
                return _PRIV_SLOW
            if held and (odd or git('-C', top, *query, '--', *held[:200]).code != 1 or len(held) > 200):   # 1: no match; an error counts as one
                return f'{top}/{held[0]}'
    return ''


# a git command that prints a patch: git is asked for the names in it first
_GP_PATCH = re.compile(r'-[abwRzWms]*[puc][abwRzWmspuc]*|-U\d*|--(?:patch|un|cc$|dd$|bin|wo|color-w|remerge)[\w-]*(?:=.*)?')
_GP_SHORT = re.compile(r'-s|-X.*|--(?:stat|shortstat|numstat|name-only|name-status|summary|compact-summary|quiet|no-patch|raw|dirstat|cumulative)(?:=.*)?')
# left out of the question: what writes a file, runs a program, or changes how the names come back
_GP_DROP = re.compile(r'-[MC]|-[abwRzWmpuc]*s[abwRzWmspuc]*|-[MC]\d.*|--(?:ou\w*=.*|ext-diff|textconv|check|name-status|name-only|no-patch|quiet|graph|oneline|find-(?:renames|copies)\S*|(?:line-prefix|color|format|pretty)(?:=.*)?|diff-filter=.*[RC].*)')
_GP_BINARY = re.compile(r'(?i)\.(?:p12|pfx|jks|keystore)$')   # 'Binary files differ', unless --text or --binary
_GP_LOG = {'log', 'whatchanged', 'reflog', 'format-patch', 'range-diff'}
_GP_PICK = {'add', 'checkout', 'restore', 'reset', 'commit', 'stash', 'status'}   # with -p (status, commit --dry-run: -v) they print the hunks


def _patch_query(verb, A):
    """(the git arguments that name the files of the patch `git <verb> <A>` prints, its paths); None when it prints none."""
    end = A.index('--') if '--' in A else len(A)
    A, spec = A[:end], A[end + 1:]
    flags = [x for x in A if x[:1] == '-']
    patch = any(_GP_PATCH.fullmatch(x) for x in flags)
    if verb == 'difftool':   # -x cat prints both sides
        verb, A = 'diff', [x for k, x in enumerate(A) if not re.match(r'-[xtyg]|--(?:ext|tool|no-prompt|prompt|gui|dir-diff)', x) and A[k - 1:k] not in (['-x'], ['-t'], ['--extcmd'], ['--tool'])]
        flags, patch = [], True
    if verb == 'stash' and A[:1] in (['show'], ['list']):
        verb, A = ('stash', A[1:]) if A[0] == 'show' else ('log', ['-g', '-m', '--first-parent', *A[1:], 'refs/stash'])
        if not patch:
            return None
    elif verb in _GP_PICK:
        rx = r'-\w*v\w*|--verbose' if verb == 'status' or verb == 'commit' and ('--dry-run' in A or not any(re.match(r'-[a-zA-Z]*[mFC]|--(?:mess|file|reuse|no-edit)', x) for x in flags)) else r'-\w*p\w*|--patch'
        if not any(re.fullmatch(rx, x) for x in flags):
            return None
        return ['diff', '--name-only', '-z', next((x[9:] for x in flags if x[:9] == '--source='), 'HEAD'), *(x for x in A if x[:1] != '-' and verb not in ('commit', 'stash'))], spec
    elif verb in ('diff', 'show'):
        if '--no-index' in A or not patch and any(_GP_SHORT.fullmatch(x) for x in flags):
            return None
    elif not (verb in ('format-patch', 'range-diff') or patch and (verb in _GP_LOG or verb in ('diff-tree', 'diff-index', 'diff-files'))):
        return None
    if verb in ('format-patch', 'range-diff'):
        ops, count = [x for x in A if x[:1] != '-'], [x for x in A if re.fullmatch(r'-\d+', x)]
        if verb == 'range-diff' and len(ops) == 3:
            ops[0] = '^' + ops[0]
        elif len(ops) == 1 and '..' not in ops[0] and not count:
            ops = [f'{ops[0]}..HEAD']
        verb, A = 'log', count + ops
    if verb == 'show':   # <commit>:<file> is a file's text, no patch (_private_in looks at its name)
        ops = [x for x in A if x[:1] != '-']
        A = [x for x in A if not re.match(r'[^:-][^:]*:', x)]
        if ops and not [x for x in A if x[:1] != '-']:
            return None
    A = [x for k, x in enumerate(A) if not _GP_DROP.fullmatch(x) and x != '--output' and A[k - 1:k] != ['--output']]
    return [*(['stash', 'show'] if verb == 'stash' else [verb]), '--name-only', '-z', *(['--no-renames'] if '--follow' not in A else []),
            *(['--format='] if verb in _GP_LOG | {'show'} else ['-r'] if verb == 'diff-tree' else []), *A], spec


def _patch_secret(git, b, query, spec, leaves):
    """True when the patch shows a file of these names (their text decides) that holds a secret on either side: both whole texts."""
    query = [x for x in query if x not in ('--name-only', '-z') and not re.match(r'-U|--(?:un|wo|color-w)', x)]
    at = 2 if query[0] == 'stash' else 1
    got = git('-C', b, *query[:at], '--no-ext-diff', '--no-textconv', '--no-color', '-p', '-U1000000', *query[at:], *(['--', *spec] if spec else []), timeout=8)
    if got.code not in (0, 1):
        return True
    for part in re.split(r'(?m)^(?=diff --)', got.out or ''):
        head, body = part.partition('\n@@')[::2]
        if body and (leaf := next((x for x in leaves if x in head), '')):
            if not head.startswith('diff --git'):
                return True   # a merge's combined patch
            lines = body.split('\n')[1:]
            if any(private_files.text_secret('\n'.join(x[1:] for x in lines if x[:1] in (' ', side)), leaf) for side in '-+'):
                return True
    return False


def _moved(verb, A):
    """What an earlier git command of the call changes for a later patch: ('work', its paths, untracked too) | ('ref', commits); None for no change."""
    end = A.index('--') if '--' in A else len(A)
    ops, flags = [x for x in A[:end] if x[:1] != '-'], ' '.join(x for x in A if x[:1] == '-')
    if verb == 'add':
        return 'work', [] if re.search(r'(?:^| )(?:-\w*[Au]|--all|--update)', flags) else ops + A[end + 1:], True
    if verb == 'commit':
        return 'work', [] if re.search(r'(?:^| )(?:-[a-zA-Z]*a|--all)', flags) else ['--cached'], False
    if verb == 'stash' and A[:1] not in (['show'], ['list'], ['drop']):
        return 'work', [], False
    if verb in ('checkout', 'switch', 'merge', 'cherry-pick', 'reset', 'rebase', 'revert'):
        return 'ref', ops, False
    return None


def _git_patch(text, bases, full, stores, lost=False):
    """The private file whose lines a git diff, show, log -p or stash show -p of the text would print: git names the files of that patch."""
    from crafty.lib.guard_basetools import split_shell_statements
    if not re.search(r'\bgit\b', text):
        return ''
    git, asked, moved, until = _g('_git'), set(), [], time.monotonic() + 10   # one limit for all questions: the hook has 30 s
    known = r'git (?:merge-base|rev-parse)(?: [\w./@^~-]+)+'
    text = re.sub(rf'`({known})`', r'$(\1)', text)
    text = re.sub(rf'(?<!["\w$.])((?:\$\({known}\))[\w./@^~-]*)', r'"\1"', text)   # one word

    def names(b, query, spec):
        """(the private names of the patch, git's exit code); None for them when git did not answer in time."""
        got = git('-C', b, *query, *(['--', *spec] if spec else []), timeout=max(0.1, min(8, until - time.monotonic())))
        return (None if got.code < 0 else [f for f in _private_names((got.out or '').replace('\n', '\0'), stores) if whole or not _GP_BINARY.search(f)] if got.code in (0, 1) else []), got.code
    loops = _loops(re.sub(r'\bin\s[^;\n]*[$`][^;\n]*', 'in ', text))   # a list a program computes has no values here
    for st in (x for t in (_with_vars(f'{loops}\n{text}') if loops else [text]) for s in split_shell_statements(t, 'Bash') for x in s if re.search(r'\bgit\b', x)):
        while st.count(')') > st.count('(') and st.rstrip()[-1:] == ')':   # (cd x && git diff)
            st = st.rstrip()[:-1]
        W = _words(re.sub(r"""("(?:[^"\\]|\\.)*"|'[^']*'|\\.)|\d*[<>]+&?\s*(?:"[^"\n]*"|'[^'\n]*'|[^\s<>|;&"'()]+)""", lambda m: m.group(1) or ' ', _no_targets(st)))
        k = next((k for k, w in enumerate(W) if re.fullmatch(r'(?:.*[\\/])?git(?:\.exe)?', w.lstrip('({'))), len(W))
        first = next((w.lower() for w in W[:k] if not re.match(r'\w+=', w)), 'xargs')
        if first.lstrip('({') and first not in _CL_SKIP | {'find', 'fd', 'watch', 'winpty', 'parallel', 'setsid'}:
            continue   # a sentence, another program's words
        fed, at, k = 'xargs' in W[:k] or '--stdin' in W[k:], [], k + 1
        if any(re.match(r'-(?:exec|ok)', w) for w in W[:k]):
            W = [w for w in W if w not in ('\\', ';', '+', '\\;')]
            fed = fed or '{}' in W[k:]
        shows = any(re.fullmatch(r'(?i)stash\.showpatch=(?:true|1|yes|on)', w) for w in W[k:])
        while k < len(W) and W[k][:1] == '-':
            if W[k] == '-C':
                at += W[k + 1:k + 2]
            k += 2 if W[k] in ('-C', '-c', '--git-dir', '--work-tree', '--namespace', '--config-env') else 1
        if k >= len(W):
            continue
        A = W[k + 1:] + (['-p'] if shows and W[k:k + 2] == ['stash', 'show'] else [])
        fed = fed or W[k] == 'fast-export' or W[k] == 'archive' and not any(re.match(r'-o|--ou', x) for x in A)
        tree = W[k] == 'archive'
        query = (['log'], A[A.index('--') + 1:] if '--' in A else [x for x in A if x[:1] != '-'][1:] if tree else []) if W[k] in ('fast-export', 'archive') and fed else _patch_query(W[k], A)
        if not query:
            if change := _moved(W[k], A):
                moved.append(change)
            continue
        (query, spec), whole = query, any(re.fullmatch(r'-\w*a\w*|--text|--bin\w*', w) for w in A)
        spec = [re.sub(r'\$\([^()]*\)|`[^`]*`|\$\{[^{}]*\}|\$\w+', '*', x) for x in spec]   # a path not known here: any that fits
        if tree and lost:
            continue   # tar -C $D: _PRIV_TREE looks at the folders
        if (lost or any(re.search(r'[$`]', c) for c in at)) and not (spec and all(_PRIV_CODE_GLOB.search(x) for x in spec)):
            return 'a private file in a folder not known here (name the folder)'
        for b in bases:
            for c in at:
                b = full(c, b)
            if not os.path.isdir(b) or (b, len(moved), *query, '--', *spec) in asked:
                continue
            asked.add((b, len(moved), *query, '--', *spec))
            if fed:   # commits a pipe names, a whole history: any tracked one counts
                top, held = _tracked(git, b, spec, stores)
                if held is None:
                    return _PRIV_SLOW
                if hit := next((f for f in held if whole or not _GP_BINARY.search(f)), ''):
                    return f'{top}/{hit} (name the commits)'
                continue
            ask = [re.sub(rf'\$\(({known})\)', lambda m: git('-C', b, *m.group(1).split()[1:]).out.strip() or m.group(0), x) for x in query]
            if any(re.search(r'[$`]', x) for x in ask):
                continue   # a commit computed at run time: out of reach, like a computed name
            for kind, refs, new in moved:   # what an earlier command of the call commits, stages or checks out is not there yet
                if kind == 'work':
                    cached = [x for x in refs if x == '--cached']
                    paths = [x for x in refs if x != '--cached']
                    held, _ = names(b, ['diff', '--name-only', '-z', '--no-renames', *cached, 'HEAD'], paths)
                    if new and held is not None:
                        held = held + (names(b, ['ls-files', '-z', '-o', '--exclude-standard', '--full-name'], paths)[0] or [])
                    if held and spec:
                        own = (names(b, ['diff', '--name-only', '-z', '--no-renames', 'HEAD'], spec)[0] or []) + (names(b, ['ls-files', '-z', '-o', '--exclude-standard', '--full-name'], spec)[0] or [])
                        held = [f for f in held if f in own]
                    if held is None or held:
                        return held[0] if held else _PRIV_SLOW
                for r in refs if kind == 'ref' else ():
                    if re.search(r'[$`]', r) or ask[0] in ('diff', 'stash') and 'HEAD' not in ' '.join(ask):
                        continue
                    there = [re.sub(r'\bHEAD\b', r, x) for x in ask] if 'HEAD' in ' '.join(ask) else [*ask, r]
                    if held := names(b, there, spec)[0]:
                        return held[0]
            here = spec
            if ask[0] == 'diff' and not any(x[:1] != '-' or x in ('--cached', '--staged', '--merge-base') for x in ask[1:]):   # the working tree: a look at each file took 0.6 s
                got = git('-C', b, 'ls-files', '-z', '--full-name', '--', *spec)
                held = _private_names(got.out, stores)
                if not got.code and not held:
                    continue
                here = [f':(top,literal){f}' for f in held] if not got.code and len(held) < 200 else spec
            wide = [x for j, x in enumerate(ask) if not re.match(r'-[SG]|--pickaxe', x) and ask[j - 1] not in ('-S', '-G')]   # -S reads every blob: only for the names found
            held, code = names(b, wide, here)
            exact = [f':(top,literal){f}' for f in held or []]
            narrow = exact and len(exact) <= 200 and ask[0] != 'stash' and not any(x[:10] == '--relative' for x in ask)
            if held and wide != ask and narrow:
                held, code = names(b, ask, exact)
            if held is None:
                return _PRIV_SLOW
            if code == 129 and (left := _tracked(git, b, spec, stores)[1]):   # a form git does not take from here
                return left[0]
            by_text = []
            for f in held:
                if private_files.leaf_of(f).lower() in stores or private_files.by_name(f) != 'text':
                    return f
                by_text.append(f)
            if by_text and _patch_secret(git, b, ask, [f':(top,literal){f}' for f in by_text] if narrow else spec, [private_files.leaf_of(f) for f in by_text]):
                return by_text[0]
    return ''


_GP_CODE = re.compile(rf'(?i)[\w/-]+\.(?!xml$)(?:{private_files.CODE}|md)')   # one dot, a code file: never private (30,000 names took 0.1 s)


def _private_names(out, stores):
    """The private names of a git ls-files -z."""
    return [f for f in (out or '').split('\0') if f and not _GP_CODE.fullmatch(f) and _private_leaf(f, stores)]


def _tracked(git, b, spec, stores):
    """(the repo's top, the tracked private files of a folder: None when git did not answer)."""
    got = git('-C', b, 'ls-files', '-z', '--full-name', '--', *spec)
    if got.code < 0:
        return '', None
    held = _private_names(got.out, stores) if not got.code else []
    top = git('-C', b, 'rev-parse', '--show-toplevel').out.strip() if held else ''
    return top, [f for f in held if _holds(os.path.join(top, f), stores) or not os.path.exists(os.path.join(top, f))]


# a folder with a private file under another name (`mv e z; grep -rh KEY z`): refused at that step, the new name is never followed. A private file
# named in such a command is refused by private_read's words; here its folder counts. What a form does not tell counts as moved.
_MV_LAST = set('mv move move-item mi ln link cp copy cpi copy-item xcopy robocopy rsync install'.split())   # the last word is the new name  # ref-ok: typed commands
_MV_ALL = set('ren rename rename-item rni mklink junction subst mount tar bsdtar zip 7z 7za 7zr rar jar cpio pax makecab compress-archive'.split())   # arch-ok: typed commands
_MV_PACK = set('tar bsdtar zip 7z compress-archive'.split())   # _PRIV_TREE looks at their folders
_MV_SLASH = set('move ren rename copy xcopy robocopy mklink subst'.split())   # /E is a flag, no folder; arch-ok: typed commands
_MV_VERBS = _MV_LAST | _MV_ALL
_MV_GIT = {'archive', 'mv', 'worktree', 'stash', 'clone', 'checkout-index'}
_MV_ANY = re.compile(r'(?i)(?<![\w.])(?:' + '|'.join(sorted(_MV_VERBS)) + r')(?![\w-])|\bgit\b[^;&|\n]*\s(?:' + '|'.join(sorted(_MV_GIT)) + r')\b|junction|symboliclink|hardlink|\.(?:move|copy)to\(')
_MV_CODE = re.compile(r'(?i)\.move\(|\btarfile\b|\b(?:renames?(?:sync)?|copy_?tree|cp_?r|cpsync|copyfile(?:sync)?|copy2|sym_?link\w*|hard_?link\w*|linksync|make_archive|createfromdirectory)\b|\bos\.(?:replace|link)\b|'
                      r'\.replace\([^,()]*(?:\([^()]*\))?\)|\b(?:shutil|fs|file|directory|fileutils)\]?(?:\.|::)\s*(?:move|mv|copy|cp)\b')
_MV_QUOTES = re.compile(r"""["'\\^]""")   # m\v, "mv"
_MV_SAID = re.compile(r"""(?i)["'\s/](?:""" + '|'.join(sorted(_MV_VERBS)) + r""")(?:\.exe)?["'\s]|["'\s]git["'\s]""")   # a program that may run one
_MV_CALLS = set('copy_tree rename renames move copytree copy copy2 copyfile symlink link make_archive renameSync cpSync cp copyFileSync symlinkSync linkSync'.split())
_MV_FED = {'move-item', 'mi', 'copy-item', 'cpi', 'rename-item', 'rni', 'compress-archive', 'cpio', 'pax', 'zip'}   # they take the names a pipe gives them
_MV_HOSTS = {'flock', 'ionice', 'doas', 'strace', 'taskset', 'unbuffer', 'chrt', 'fakeroot', 'unshare', 'chroot', 'find', 'fd', 'docker', 'podman', 'kubectl', 'busybox', 'xargs', '{}'}   # they run the program they are given
_MV_NODES = 3000   # names one look below a moved folder takes, the nearest first


def _moving(t):
    """True when a text names a command that moves, copies, links or packs: as typed, or without its quotes and a printf's \\n."""
    return bool(_MV_ANY.search(t) or _MV_ANY.search(_MV_QUOTES.sub('', t.replace('\\n', '\n'))))


def _mv_leaf(w):
    return re.sub(r'\.(?:exe|cmd|bat)$', '', re.split(r'[\\/]', w.strip('(){}$`;"\''))[-1].lower())


def _private_under(d, stores, left, every=False):
    """The private files in or below a folder: the known places first, then (every: also) its nearest names (never a network folder, never past the cap)."""
    if re.match(r'[\\/]{2}', str(d)) or re.match(r'[\\/]{2}', os.path.realpath(d)):   # its name first: asking a network path for its real one takes seconds
        return []
    low, home = os.path.abspath(d).replace('\\', '/').rstrip('/'), os.path.expanduser('~').replace('\\', '/')
    if private_files.by_name(f'{low}/x') == 'holder':
        return [low]   # .ssh and the like
    known = [p for p in (*(x if _g('is_rooted')(x) else f'{low}/{x}' for x in secret_paths()), *(f'{home}/{x}' for x in ('.aws', '.kube', '.docker', '.ssh', '.gnupg')))
             if p.lower().startswith(low.lower() + '/') and os.path.exists(p)]
    todo, cap = [low + '/'], [_MV_NODES]
    while todo and (every or not known) and cap[0] > 0 and left[0] > 0:
        here = todo.pop(0)
        try:
            with os.scandir(here) as names:
                for e in names:
                    cap[0] -= 1
                    left[0] -= 1
                    if cap[0] < 0:
                        break
                    if e.is_dir():
                        if e.name not in ('.git', 'node_modules') and not e.is_junction() and not e.is_symlink():
                            todo.append(f'{here}{e.name}/')
                    elif _private_leaf(here + e.name, stores) and _holds(here + e.name, stores):
                        known.append(here + e.name)
        except OSError:
            continue
    return known


def _mv_sources(W, k):
    """The words of a move, copy, link or archive command (its verb at k) that are not known to be its new name."""
    verb, A = _mv_leaf(W[k]), W[k + 1:]
    A = A[:next((i for i, a in enumerate(A) if a in (';', '\\;', '+')), len(A))]
    ps = '-' in verb or verb in ('mi', 'cpi', 'move', 'copy')
    named = re.compile(r'(?i)-(?:des?\w*|d|newname)' if ps else r'-[a-zA-Z]*t|--t[a-z-]*')
    ops, to, i = [], False, 0
    while i < len(A):
        if named.fullmatch(A[i]):
            to, i = True, i + 2
            continue
        to = to or bool(re.match(r'(?i)-dest\w*:' if ps else r'--t[a-z-]*=|-t.', A[i]))
        if ps and (m := re.match(r'(?i)-(?!des?|newname)\w+:(.+)', A[i])):
            ops.append(m.group(1))
        if A[i][:1] != '-' and not (verb in _MV_SLASH and re.fullmatch(r'/{1,2}\w{1,4}(?::\S*)?', A[i])):
            ops.append(A[i])
        i += 1
    return ops if to or verb not in _MV_LAST or len(ops) < 2 else ops[:-1]


def _mv_folder(words, bases, full, stores, left, names=()):
    """The first private file in a folder the words name ('' none); names: only below a folder of such a name (find -name)."""
    import fnmatch
    for w in dict.fromkeys(re.sub(r'^[\\/]{2}[?.][\\/](?=[A-Za-z]:)', '', x) for w in words for v in (w, *w.split(',')) if v for x in _glob_form(v)):
        if re.search(r'[$`\0"<>|\n]', w) or len(w) > 400 or re.match(r'[\\/]{2}', w):
            if re.match(r'[\\/]{2}', w) and private_files.by_name(w.rstrip('\\/') + '/x') == 'holder':
                return w
            continue
        for b in bases:
            for d in _expand(full(w, b), left, False) or [] if re.search(r'[*?]', w) else [full(w, b)]:
                if os.path.isdir(d):
                    if left[0] <= 0:
                        return f'a private file under {d} (too many files to check: name fewer folders)'
                    for f in _private_under(d, stores, left, bool(names)):
                        if not names or any(fnmatch.fnmatch(x, n) for x in f[len(os.path.abspath(d)):].split('/') for n in names):
                            return f.replace('\\', '/')
    return ''


def _moves(text, bases, full, stores, left):
    """The private file a shell text's move, copy, link or archive of a folder would put under another name, '' for none."""
    from crafty.lib.guard_basetools import split_shell_statements
    if not _moving(text):
        return ''
    text = re.sub(r'\$\{IFS\}|\$IFS\b', ' ', text)
    text = re.sub(r'(?m)((?:^|[;&|])\s*)\{([^{}\s]+,[^{}\s]*)\}', lambda m: m.group(1) + m.group(2).replace(',', ' '), text)   # {mv,e,z}
    look = lambda ws, at=bases, names=(): _mv_folder(ws, at, full, stores, left, names)
    for m in re.finditer(r'(?i)\(([^()]*)\)\.(?:move|copy)to\(', text):   # (Get-Item e).MoveTo('z')
        if hit := look(_words(m.group(1))):
            return hit
    sts = split_shell_statements(text, 'Bash')
    for st in sts:
        for i, x in enumerate(st):
            if not _moving(x) or not (W := _stage(x)):
                continue
            prog = _mv_leaf(W[0])
            if prog == 'trap' or prog in ('echo', 'printf') and any(_PRIV_SHELL.search(y) for y in st[i + 1:]):
                if hit := _moves(' '.join(W[1:]).replace('\\n', '\n'), bases, full, stores, left):
                    return hit
                continue
            if prog == 'git':
                if hit := _git_moves(W, look, bases, full, stores):
                    return hit
                continue
            if prog in ('new-item', 'ni') and re.search(r'(?i)junction|link', x):
                k = 0
            elif prog in _MV_VERBS:
                k = 0
            elif prog in _MV_HOSTS or prog in _CL_RUN - {'npx', 'bunx', 'pnpx', 'npm', 'pnpm', 'yarn', 'bun', 'ssh'} or W[0][:1] in '$`-':
                k = next((k for k, w in enumerate(W) if k and _mv_leaf(w) in _MV_VERBS - {'install', 'link'}), -1)
            else:
                continue
            if k < 0 or prog in ('tar', 'bsdtar') and not re.search(r"""\s["']?(?:-(?!-)\w*|(?<=tar )\w*)[cru]\w*["']?\s|--(?:create|append|update)""", x) or prog in _MV_PACK and _PRIV_TREE.search(x):
                continue   # an unpacking; what _PRIV_TREE looks at
            src = _mv_sources(W, k)
            if prog == 'ln' and len(W) > 2:
                src += [os.path.join(os.path.dirname(W[-1]), w) for w in src if w[:1] == '.'] + [os.path.join(W[-1], w) for w in src if w[:1] == '.']
            odd = any(re.search(r'[$`]|%\w+%|\{\}', w) for w in src)
            bare = [w.strip('$`()') for w in src if odd]   # $(echo e)
            if hit := look([*src, *bare, *(w.partition(' ')[2] for w in bare), *(p for w in bare for p, _ in _pieces(w, True))]):
                return hit
            names_in = set(re.findall(r'\$\{?(?:env:)?([A-Za-z_]\w*)', ' '.join(src)))
            open_src = re.search(r'\b(?:read|mapfile|readarray|set|source|eval)\b|\(\)', text) or re.search(r'\$[@*\d{(]*[@*\d]|\{\}', ' '.join(src))
            feeds = lambda y: open_src or any(re.search(rf'\b{n}\b', y) for n in names_in)
            fed = i and ('xargs' in x or prog in _MV_HOSTS or prog in _MV_FED or prog == 'while') or prog in ('find', 'fd')
            for y in (*(st[:i + 1] if fed or odd else ()), *(y for s in sts if s is not st for y in s if odd and feeds(' | '.join(s)))):
                V = _stage(y) or ['']
                first = _mv_leaf(V[0])
                if y is x and first not in ('find', 'fd') or first in ('cd', 'pushd', 'mkdir', 'rm', 'rmdir', 'test', '[', '[[', 'touch', 'chmod'):
                    continue
                names = re.findall(r"""-i?name\s+["']?([^\s"']+)""", y) if first in ('find', 'fd') else []
                cut = re.split(r'\s-(?:exec|ok|i?name|type|maxdepth|mindepth)', y)[0] if first in ('find', 'fd') else y
                ws = [p for p, _ in _pieces(cut, True)]
                if hit := look([w for w in ws if w[:1] != '-'], names=names):
                    return hit
    return ''


def _git_moves(W, look, bases, full, stores):
    """The private file a git mv, worktree move, stash of a path, local clone or checkout-index --prefix would put under another name."""
    at, k = [], 1
    while k < len(W) and W[k][:1] == '-':
        at += W[k + 1:k + 2] if W[k] == '-C' else []
        k += 2 if W[k] in ('-C', '-c', '--git-dir', '--work-tree', '--namespace', '--config-env') else 1
    verb, A = W[k] if k < len(W) else '', W[k + 1:]
    ops, git = [a for a in A if a[:1] != '-'], _g('_git')
    here = [os.path.abspath(b) for b in bases]
    for c in at:
        here = [full(c, b) for b in here]
    if any(re.match(r'(?i)alias\.', w) for w in W[1:k]):
        return look([*(p for w in W[1:k] for p in w.split()), *ops], here)   # a verb renamed in the call
    if verb == 'mv' or verb == 'worktree' and ops[:1] == ['move']:
        return look(ops[:-1] if verb == 'mv' else ops[1:2], here)
    if verb == 'stash' and (not ops or ops == ['push']) and (m := [a for a in A if re.match(r'-[a-z]*[ua]|--(?:incl|all)', a)]):
        if any(re.match(r'-[a-z]*a|--all', a) for a in m):
            return look(['.'], here)
        for b in here:
            got = git('-C', b, 'ls-files', '-z', '-o', '--exclude-standard')
            if got.code < 0 or (held := _private_names(got.out, stores)):
                return _PRIV_SLOW if got.code < 0 else f'{b}/{held[0]}'
    if verb == 'stash' and ops[:1] in (['push'], ['save']) or verb == 'stash' and '--' in A:
        ops = ops[1:] if ops[:1] in (['push'], ['save']) else ops
        if any(re.match(r'-\w*[ua]|--(?:incl|all)', a) for a in A) and (hit := look(ops, here)):
            return hit
        asked = [(b, ops) for b in here] if ops else []
    elif verb == 'clone':
        ops = [re.sub(r'(?i)^file://(?:localhost)?(?:/(?=[a-z]:))?', '', o) for o in ops]
        asked = [(full(o, b), []) for o in ops if not re.search(r'://|^[\w.-]+@|[$`]', o) for b in here]
    elif verb == 'archive' and not any(a[:8] == '--remote' for a in A):
        ops = [a for v, a in zip(['', *A], A) if a[:1] != '-' and v not in ('-o', '--output')]
        asked = [(b, [o for o in ops if os.path.exists(full(o, b))]) for b in here]
    elif verb == 'checkout-index' and any(a[:8] == '--prefix' for a in A):
        asked = [(b, ops) for b in here]
    else:
        return ''
    for b, spec in asked:
        if os.path.isdir(b) and not re.match(r'[\\/]{2}', b):
            top, held = _tracked(git, b, spec, stores)
            if held is None or held:
                return f'{top}/{held[0]}' if held else _PRIV_SLOW
    return ''


def _code_moves(code, path, bases, full, stores, left):
    """The private file a program's rename, move, copytree, link or archive call, or the shell command it runs, puts under another name."""
    for m in list(_CL_CODE.finditer(code))[:200] if _MV_SAID.search(code) else ():
        said = ' '.join(a or b for a, b in re.findall(r""""([^"\n]{0,400})"|'([^'\n]{0,400})'""", code[m.end():m.end() + 600].split(')')[0]))
        if hit := _moves(said, bases, full, stores, left):
            return hit
    if _MV_SAID.search(code) and re.search(r'(?i)\b(?:run|popen|call|check_\w+|system|exec\w*|spawn\w*)\b', code):
        for line in [x for x in code.split('\n') if _MV_SAID.search(x)][:200]:
            said = ' '.join(a or b for a, b in re.findall(r'''"([^"\n]{0,400})"|'([^'\n]{0,400})\'''', line))
            if hit := _moves(said, bases, full, stores, left):
                return hit
    bases = [*bases, *(full(d, b) for d in re.findall(r'chdir\(\s*["\']([^"\'\n]+)', code)[:8] for b in bases)]
    if not _MV_CODE.search(code):
        return ''
    calls = _py_opens(code, path, True)
    if calls is None:   # not Python: the texts next to the call, for a variable every text of a one-line script
        near = [code[m.start():m.start() + 300].split('\n')[0].split(';')[0] for m in _MV_CODE.finditer(code)]
        sets = {m.group(1): m.group(2) for m in _SR_SET.finditer(code)}
        near += [sets[w] for x in near[:200] for w in re.findall(r'[A-Za-z_]\w*', x) if w in sets]
        calls = [(0, m.group(0)[1:-1]) for x in dict.fromkeys(near) for m in re.finditer(_SR_STR, x)] or [(0, m.group(0)[1:-1]) for m in re.finditer(_SR_STR, code) if len(code) < 2000]
    return _mv_folder([x for _, x in calls if x.strip('\\/')], bases, full, stores, left)


# a script file that opens a private file by a literal path (revy-2441: json.load(open('<kit>/../kit.local.json')) in a probe)
_SR_STR = r'''"[^"\n]*"|'[^'\n]*'|`[^`]*`'''
_SR_JS = re.compile(rf'''(?:\b(?:readFile(?:Sync)?|createReadStream|openSync|(?:copyFile|cp|rename)(?:Sync)?|require|import)\s*\(|\bfrom\b|\bimport\b|\bpath\s*:)\s*((?:{_SR_STR}|[\w.$+\s]|\((?:{_SR_STR}|[^()"'`])*\))+)''')
_SR_SET = re.compile(rf'''\b(?:const|let|var)\s+(\w+)\s*=\s*((?:{_SR_STR}|[\w.$+ ]|\((?:{_SR_STR}|[^()"'`])*\))+)''')


def _py_opens(code, path, moves=False):
    """[(line, file)] each open or read call of a Python text whose path is literal: names set from literals, a helper's arguments, joined parts, __file__.
    moves: what the source of each rename, move, copytree, link and archive call reaches instead (a listed folder: the folder); None: no Python."""
    import ast
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None if moves else []
    sets, defs, memo, left = {}, {}, {}, [20000]

    def bind(t, v):
        if isinstance(t, (ast.Tuple, ast.List)):
            for k, x in enumerate(t.elts):
                bind(x, v.elts[k] if isinstance(v, (ast.Tuple, ast.List)) and len(v.elts) == len(t.elts) else v)
        elif isinstance(t, (ast.Name, ast.Attribute)) and v is not None:
            sets.setdefault(getattr(t, 'id', getattr(t, 'attr', '')), []).append(v)
    for n in nodes:
        if isinstance(n, ast.Assign):
            for t in n.targets:
                bind(t, n.value)
        elif isinstance(n, (ast.AnnAssign, ast.NamedExpr)):
            bind(n.target, n.value)
        elif isinstance(n, (ast.For, ast.comprehension)):
            bind(n.target, n.iter)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = [a.arg for a in [*n.args.posonlyargs, *n.args.args]]
            defs[n.name] = args
            for a, v in [*zip(args[::-1], n.args.defaults[::-1]), *((a.arg, v) for a, v in zip(n.args.kwonlyargs, n.args.kw_defaults) if v)]:
                sets.setdefault(a, []).append(v)
    for n in nodes:   # load('<path>') of a helper in this file
        if isinstance(n, ast.Call) and (args := defs.get(getattr(n.func, 'attr', getattr(n.func, 'id', '')))):
            args = args[1:] if args[0] in ('self', 'cls') else args
            for a, v in [*zip(args, n.args), *((k.arg, k.value) for k in n.keywords if k.arg)]:
                sets.setdefault(a, []).append(v)

    def name(x):   # each name once: no blow-up, and a chain of names may be long
        if x == '__file__':
            return [path]
        if x not in memo:
            memo[x] = []
            memo[x] = list(dict.fromkeys(t for v in sets.get(x, [])[:50] for t in texts(v)))[:50]
        return memo[x]

    def texts(n, deep=0):
        left[0] -= 1
        if deep > 30 or n is None or left[0] < 0:
            return []
        go = lambda *xs: [t for x in xs[:50] for t in texts(x, deep + 1)][:50]
        if isinstance(n, ast.Constant):
            return [n.value] if isinstance(n.value, str) else [n.value.decode('utf-8', 'replace')] if isinstance(n.value, bytes) else []
        if isinstance(n, ast.Name):
            return name(n.id)
        if isinstance(n, (ast.Tuple, ast.List, ast.Set)):
            return go(*n.elts)
        if isinstance(n, ast.Dict):
            return go(*n.values)
        if isinstance(n, ast.IfExp):
            return go(n.body, n.orelse)
        if isinstance(n, ast.BoolOp):
            return go(*n.values)
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Div)):
            return joined([n.left, n.right], '/' if isinstance(n.op, ast.Div) else '', deep)
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod):
            return [re.sub(r'%\w', lambda m: v, t) for t in go(n.left) for v in go(n.right)][:50]
        if isinstance(n, ast.JoinedStr):
            return joined([v.value if isinstance(v, ast.FormattedValue) else v for v in n.values], '', deep)
        if isinstance(n, ast.Subscript):
            if getattr(n.value, 'attr', '') == 'parents':
                up = n.slice.value + 1 if isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, int) else 1
                return ['/'.join(re.split(r'[\\/]', x)[:-up]) for x in go(n.value.value)] if 0 < up < 20 else []
            return go(n.value)
        if isinstance(n, ast.Attribute):
            return [os.path.dirname(x) for x in go(n.value)] if n.attr == 'parent' else name(n.attr)
        if isinstance(n, ast.Call):
            leaf = getattr(n.func, 'attr', getattr(n.func, 'id', ''))
            own = getattr(n.func, 'value', None)
            if leaf in ('getcwd', 'cwd') and not n.args:
                return ['.']
            if leaf in ('join', 'joinpath', 'Path', 'PurePath'):
                return joined([*([own] if leaf == 'joinpath' else []), *n.args], '/', deep) if n.args else []
            if leaf in ('resolve', 'absolute', 'expanduser') and not n.args:
                return go(own)
            if leaf in ('str', 'abspath', 'realpath', 'normpath', 'expanduser', 'fspath') and len(n.args) == 1 or leaf in ('enumerate', 'sorted', 'list', 'tuple') and n.args:
                return go(n.args[0])
            if leaf == 'dirname' and len(n.args) == 1:
                return [os.path.dirname(x) for x in go(n.args[0])]
            if leaf == 'with_name' and n.args:
                return [os.path.join(os.path.dirname(a), b) for a in go(own) for b in go(n.args[0])][:50]
            if leaf == 'format' and n.args:
                return [re.sub(r'\{\w*\}', lambda m: v, t) for t in go(own) for v in go(n.args[0])][:50]
            if leaf in ('get', 'getenv') and len(n.args) == 2:
                return go(n.args[1])
        return []

    def joined(parts, sep, deep):
        out = ['']
        for k, p in enumerate(parts):
            vals = texts(p, deep + 1)
            out = [(os.path.join(a, b) if k else b) if sep else a + b for a in out for b in vals if len(a) + len(b) < 4000][:50]
        return out

    def reach(n, seen):
        """The folders an expression lists and the texts it joins, through the names set in this file."""
        got = []
        for x in ast.walk(n) if n is not None and len(seen) < 50 else ():
            left[0] -= 1
            if left[0] < 0 or len(got) > 200:
                break
            if isinstance(x, ast.Constant) and isinstance(x.value, str) and re.search(r'\w', x.value):
                got.append(x.value)
            elif isinstance(x, ast.Name) and x.id not in seen:
                seen.add(x.id)
                got += [t for v in sets.get(x.id, [])[:20] for t in reach(v, seen)]
            elif isinstance(x, ast.Call) and getattr(x.func, 'attr', getattr(x.func, 'id', '')) in ('listdir', 'scandir', 'walk', 'iterdir', 'glob', 'rglob'):
                listed = x.args[0] if x.args and x.func.__class__ is ast.Attribute and getattr(x.func.value, 'id', '') in ('os', 'glob') else getattr(x.func, 'value', None)
                got += texts(listed) if listed is not None else []
                got += ['.'] if not x.args and not texts(listed) and getattr(x.func.value if isinstance(x.func, ast.Attribute) else None, 'id', '') == 'os' else []
        return got[:200]
    alias = {}
    for n in nodes if moves else ():   # from os import rename as r · f = os.rename
        if isinstance(n, ast.ImportFrom):
            alias.update({a.asname: a.name for a in n.names if a.asname and a.name in _MV_CALLS})
        elif isinstance(n, ast.Assign) and isinstance(n.value, ast.Attribute) and n.value.attr in _MV_CALLS:
            alias.update({t.id: n.value.attr for t in n.targets if isinstance(t, ast.Name)})
    out = []
    for n in nodes:
        if not isinstance(n, ast.Call):
            continue
        leaf = getattr(n.func, 'attr', getattr(n.func, 'id', ''))
        base = getattr(getattr(n.func, 'value', None), 'id', '')
        if moves:
            own = getattr(n.func, 'value', None)
            if isinstance(n.func, ast.Call) and getattr(n.func.func, 'id', '') == 'getattr' and len(n.func.args) > 1:
                leaf = getattr(n.func.args[1], 'value', '')   # getattr(os, 'rename')(..)
            leaf = alias.get(leaf, leaf) if own is None else leaf
            if leaf == 'add' and n.args and 'tarfile' in code:
                out += [(n.lineno, t) for t in texts(n.args[0]) or reach(n.args[0], set())]
            if leaf == 'symlink' and len(n.args) > 1:   # read from the link's own folder
                out += [(n.lineno, os.path.normpath(os.path.join(os.path.dirname(t), s))) for s in texts(n.args[0]) for t in texts(n.args[1])]
            if leaf in ('symlink_to', 'hardlink_to') or leaf in _MV_CALLS and (n.args or n.keywords) or leaf == 'replace' and (base == 'os' or own is not None and len(n.args) == 1):
                src = n.args[0] if n.args and (own is None or base in ('os', 'shutil', 'fs') or len(n.args) > 1 or leaf[-3:] == '_to') else next((k.value for k in n.keywords if k.arg == 'src'), own)
                for x in [*n.args[2:], *(k.value for k in n.keywords if k.arg in ('root_dir', 'base_dir'))] or [ast.Constant('.')] if leaf == 'make_archive' else [src]:
                    out += [(n.lineno, t) for t in dict.fromkeys(texts(x) or reach(x, set()))]
            continue
        if leaf in ('read_text', 'read_bytes') or leaf == 'open' and isinstance(n.func, ast.Attribute) and base not in ('io', 'codecs', 'os', 'gzip'):
            src, mode = n.func.value, n.args[:1]
        elif leaf in ('open', 'copy', 'copy2', 'copyfile', 'move', 'rename', 'dotenv_values', 'load_dotenv', 'FileIO', 'getlines', 'input', 'read', 'read_json', 'read_csv') and (n.args or n.keywords):
            src, mode = n.args[0] if n.args else next((k.value for k in n.keywords if k.arg in ('file', 'dotenv_path')), None), n.args[1:2]
        else:
            continue
        mode = next((k.value for k in n.keywords if k.arg == 'mode'), mode[0] if mode and leaf == 'open' else None)
        if isinstance(mode, ast.Constant) and re.match(r'[wax]b?t?$', str(mode.value)):
            continue   # written, not read
        out += [(n.lineno, x) for x in texts(src)]
    return out


def _js_opens(code, path):
    """[(line, file)] each read, require or import of a Node text whose path is made of literals, __dirname and names set from them."""
    code = re.sub(rf'({_SR_STR})|//[^\n]*|/\*.*?\*/', lambda m: m.group(1) or '\n' * m.group(0).count('\n'), code, flags=re.S)   # no comments
    here, sets = os.path.dirname(path).replace('\\', '/'), {}

    def value(x):
        out = []
        for w in re.findall(rf'{_SR_STR}|[\w.$]+', x):
            if w[0] in '"\'`':
                out.append(re.sub(r'\$\{([\w.]+)\}', lambda m: value(m.group(1))[1], w[1:-1]))
            elif w in ('__dirname', 'import.meta.dirname', 'import.meta.url'):
                out.append(here if w[-3:] != 'url' else '')
            elif w in sets:
                out.append(sets[w])
        return ''.join(out), '/'.join(x for x in out if x)
    for m in _SR_SET.finditer(code):
        sets[m.group(1)] = value(m.group(2))[1][:400]
    return [(code.count('\n', 0, m.start(1)) + 1, y) for m in _SR_JS.finditer(code) for v in dict.fromkeys(value(m.group(1))) if v for y in (v, v + '.json')]


def _script_read(raw, cwd):
    """(script, line, private file) for a python or node script of a command that opens one by a literal path; a script git tracks loads its own settings."""
    from crafty.lib.guard_basetools import split_shell_statements
    if not re.search(r'(?i)\.(?:py|[cm]?js)\b', raw):
        return None
    stores = {re.split(r'[\\/]', p.rstrip('\\/'))[-1].lower() for p in secret_paths()}

    def full(p, base):
        p = _g('drive_path')(os.path.expanduser(p) if p[:1] == '~' else p)
        return p if _g('is_rooted')(p) else os.path.join(base, p)
    from crafty.guard_client import KIT
    kit = os.path.abspath(KIT).replace('\\', '/').lower()
    own = re.compile(rf'{re.escape(kit)}/kitlib/|{re.escape(os.path.dirname(kit))}/\.kit-worktrees/[^/]+/kitlib/')   # the kit's scripts: large, read by review
    seen = set()
    texts = _with_vars(raw)
    texts += [m.group(0)[1:-1] for t in texts if _PRIV_SHELL.search(t) for m in re.finditer(_g('QUOTED_RX'), t)]   # bash -c "python q.py"
    for t in dict.fromkeys(texts):
        folders = None
        for W in (_words(_no_targets(x)) for st in split_shell_statements(t, 'Bash') for x in st if re.search(r'(?i)\b(?:py|python[\d.]*|node)(?:\.exe)?["\']?\s', x)):
            k = next((k for k, w in enumerate(W) if re.fullmatch(r'(?i)(?:.*[\\/])?(?:py|python[\d.]*|node)(?:\.exe)?', w)), len(W)) + 1
            while k < len(W) and W[k][:1] == '-' and W[k] not in ('-c', '-m', '-e', '-p', '-'):
                k += 2 if W[k] in ('-X', '-W', '-r') else 1
            if W[k:k + 1] == ['-m'] and W[k + 1:k + 2] and W[k + 1] in ('cProfile', 'profile', 'pdb', 'trace', 'runpy'):
                k = next((j for j in range(k + 2, len(W)) if W[j][-3:].lower() == '.py'), len(W))
            elif W[k:k + 1] == ['-']:
                k += 1 + (W[k + 1:k + 2] == ['<'])
            if k >= len(W) or not re.search(r'(?i)\.(?:py|[cm]?js)$', W[k]):
                continue
            folders = folders or _cd_folders(t, cwd, cwd, full, [_PRIV_NODES])[0]
            for f in dict.fromkeys(os.path.abspath(full(W[k], b)) for b in folders):
                if f in seen or re.match(r'[\\/]{2}', f) or own.match(f.replace('\\', '/').lower()) or not os.path.isfile(f) or os.path.getsize(f) > 400_000:
                    continue
                seen.add(f)
                try:
                    with open(f, encoding='utf-8-sig', errors='replace') as h:
                        code = h.read()
                except OSError:
                    continue   # python cannot read it either
                js = f[-2:].lower() == 'js'
                own_text = lambda: _g('_git')('-C', os.path.dirname(f), 'ls-files', '--error-unmatch', '--', os.path.basename(f)).code == 0
                if (m := _MV_CODE.search(code) or _MV_SAID.search(code)) and (hit := _code_moves(code, f, folders, full, stores, [_PRIV_NODES])) and not own_text():
                    return f.replace('\\', '/'), code.count('\n', 0, m.start()) + 1, hit
                if not any(2 < len(x) < 300 and (_private_leaf(x, stores) or js and _private_leaf(x + '.json', stores)) for x in set(re.split(r'''["'`\n]''', code))):
                    continue   # most scripts end here: no literal with such a name
                opens = _js_opens(code, f) if js else _py_opens(code, f)
                for line, p in dict.fromkeys(opens):
                    for x in dict.fromkeys(full(p, b) for b in [*([os.path.dirname(f)] if js else []), *folders]):
                        if _private_leaf(x, stores) and not re.match(r'[\\/]{2}', x) and os.path.isfile(x) and _holds(x, stores):
                            if own_text():
                                opens = ()
                                break
                            return f.replace('\\', '/'), line, os.path.normpath(x).replace('\\', '/')
                    if not opens:
                        break   # a tracked script: git is asked once
    return None


# the start of a Claude Code session. The lock is the variable: every agent shell carries KIT_PRIVATE_READER=0 (kit_admin.mark_shells), so a session
# started from it, in whatever words, reads no private file. This rule refuses undoing it and answers the usual forms before they run.
_CL_SKIP = set('env command exec nohup time timeout sudo nice stdbuf xargs builtin do then else elif if while until ! { } ( )'.split())   # what follows them is the program
_CL_RUN = set('npx bunx pnpx npm pnpm yarn bun start cmd powershell pwsh wsl eval coproc case start-job start-process saps invoke-command iex invoke-expression tmux screen script trap fish bash sh zsh dash ksh '   # ref-ok: typed commands
              'systemctl source . setsid winpty parallel call watch su ssh alias '
              'register-scheduledtask new-scheduledtaskaction systemd-run wm''ic wt at crontab sch''tasks'.split())   # they run the words or text they are given; the last line's start it outside the shell, without the mark
_CL_FREE = re.compile(r'(?i)(?:--version|-v|--help|-h|(?:mcp|plugin) list|auth status|doctor|update)(?:\s|$)')
_CL_CODE = re.compile(r"""(?i)\b(?:run|popen|call|check_\w+|system|startfile|get(?:status)?output|spawn\w*|exec(?!ut)\w*|\w+_subprocess_\w+)\(""")
_CL_UNDO = re.compile(r"""(?i)KIT_PRIVATE_READER["']?\s*=(?!=|["']?0)|(?:\bunset|\s-u|--unset|\bremove-item|\bexport\s+-n|\b(?:declare|typeset)\s+\+x)[^;&|\n]*KIT_PRIVATE_READER|\benv\s+(?:-\S+\s+)*(?:-i|--ignore-env\w*)\s[^\n]*(?<![\w.])claude(?!\w)""")


def _claude_word(w):
    """'claude' for a word naming the client's program, 'package' for its npm package, else ''."""
    if re.search(r'(?i)(?:^|[\\/@=])claude-code(?:@[\w.^~-]+)?(?:$|[\\/])', w):
        return 'package'
    return 'claude' if re.fullmatch(r'(?i)claude(?:\.(?:exe|cmd|bat|ps1))?', re.split(r'[\\/]', w.strip('(){};\'"'))[-1]) else ''


def _kit_client(W):
    """True for a crafty.py local call that starts a client the kit does not lock: the kit starts one with -PromptFile without the right to private
    files (KIT_PRIVATE_READER=0), a client flag of the caller's own could undo it."""
    k = next((k for k, w in enumerate(W[:-1]) if re.search(r'(?i)(?:^|[\\/])crafty\.py$', w) and W[k + 1].lower() == 'local'), -1)
    A = [w.lower() for w in W[k + 2:]] if k >= 0 else []
    if not A or A[0] in ('status', 'bench', 'resolve', 'run', 'smoke') or A == ['-h']:
        return False
    ends = [*A[1:], '-']
    shown = any(a == '-print' and b[:1] == '-' for a, b in zip(A, ends))
    prompt = any(re.fullmatch(r'-prompt_?file', a) and b[:1] not in '-$' for a, b in zip(A, ends))
    return any(a[:2] == '--' for a in A) or not (shown or prompt)


def _stage(x):
    """A stage's words from its program on: no redirects, wrappers, assignments or function head; [] for none (or a `command -v` look)."""
    y = re.sub(r"""(?<![<\w])\d*<\s*(?:"[^"]*"|'[^']*'|[^\s<]+)""", ' ', _no_targets(x))
    y = re.sub(r'^\s*(?:function\s+)?[\w-]+\s*\(\s*\)\s*\{|^\s*[^\s()"\']+\)(?=\s)|^\s*\$[\w:]+\s*=(?!\s*["\x27][^"\x27]*["\x27]\s*$)\s*|^\s*(?:(?:[\d*/,-]+\s+){5}|@[a-z]+\s+(?=\S))', ' ', y).lstrip('({! ')
    W, wrapped, k = [w for w in _words(y) if w], False, 0
    while k < len(W) and (W[k].lower() in _CL_SKIP or re.match(r'\w+\+?=', W[k]) or wrapped and re.match(r'-|\d+(?:\.\d+)?[smhd]?$', W[k])):
        k += 1 + (wrapped and bool(re.fullmatch(r'-[ugCkn]', W[k])))   # a flag's value
        wrapped = wrapped or W[k - 1].lower() in _CL_SKIP
    return [] if any(a.lower() == 'command' and b[:2].lower() == '-v' for a, b in zip(W[:k], W[1:])) else W[k:]


def _claude_start(text):
    """The Claude Code start a command holds, or its undoing of the shell's mark; '' for none: a new main session is a private_reader."""
    from crafty.lib.guard_basetools import split_shell_statements
    text = re.sub(r'Co-Authored-By: Claude [\w .]{1,40}<noreply@', ' ', re.sub(r'\\\r?\n', '', text).replace('\r\n', '\n'))   # a commit's trailer
    if _CL_UNDO.search(text):
        left = text
        for st in split_shell_statements(text, 'Bash'):   # a search for the name undoes nothing
            for i, x in enumerate(st):
                if re.match(r'(?:timeout\s+\S+\s+)?(?:[ef]?grep|rg|select-string|sls|git\s+(?:(?:-C\s+(?:"[^"]*"|\S+)|--no-pager|-P)\s+)*(?:grep|log))\s', x, re.I) and not re.search(r'\$\(|`|<\(', x) and not re.search(r'>\s*(?!/dev/null|&)', re.sub(_g('QUOTED_RX'), 'x', x)) and not any(_PRIV_SHELL.search(_first(y)) for y in st[i + 1:]):
                    left = left.replace(x, ' ')
        if m := _CL_UNDO.search(left):
            return m.group(0)[:80]
    bare = lambda t: re.sub(r"""["'\\`^]""", '', t).lower()
    codes, scripts = [], []

    def body(line, m, inner, rest):   # a heredoc: a shell's script, a program's code, or a file a shell runs later in the call
        to = re.search(r'>\s*["\']?(?:[^\s<>;&|"\']*[\\/])?([^\s<>;&|"\'\\/]+)', line)
        if _PRIV_SHELL.search(line) or re.search(r'(?:^|[;&|])\s*(?:sudo\s+(?:-\S+\s+)*)?(?:at|batch|crontab|ssh)\s', line) or to and to.group(1) in rest() and _PRIV_SHELL.search(rest()):
            scripts.append(inner)
        elif re.search(r'(?i)\b(?:python3?|py|node|perl|ruby)\b', line):
            codes.append(inner)
        return line
    text = _docs(text, body)
    loops = _loops(text)
    todo = [(t, 0) for x in (f'{loops}\n{text}' if loops else text, *scripts) for t in _with_vars(x)]
    todo = [(re.sub(r"""["']?(?:\$\(|`)\s*(?:which|where|type\s+-[pP]|command\s+-v)\s+claude\s*[)`]["']?""", 'claude', t), n) for t, n in todo if re.search(r'claude|crafty\.py', bare(t))]
    seen = set()
    while todo or codes:
        while codes:   # a program's own start of it: the words a run, system or spawn call holds
            c = codes.pop()
            for m in list(_CL_CODE.finditer(c))[:200] if 'claude' in c.lower() else ():
                todo.append((' '.join(a or b for a, b in re.findall(r""""([^"\n]{0,400})"|'([^'\n]{0,400})'""", c[m.end():m.end() + 600].split(')')[0])), 1))
        if not todo:
            break
        t, deep = todo.pop()
        if t in seen or deep > 4 or len(seen) > 200:
            continue
        seen.add(t)
        todo += [(m.group(1) or m.group(2), deep + 1) for m in re.finditer(r'[$<>]\(([^()]*)\)|`([^`]*)`', t) if 'claude' in bare(m.group(0))]
        for st in split_shell_statements(t, 'Bash'):
            for i, x in enumerate(st):
                if not re.search(r'claude|crafty\.py', bare(x)):
                    continue
                if not (W := _stage(x)):
                    continue
                if _kit_client(W):
                    return ' '.join(W[-4:])[:80]
                prog = re.sub(r'(?i)\.(?:exe|cmd|bat)$', '', re.split(r'[\\/]', W[0])[-1]).lower()
                if prog == 'sch''tasks' and not any(re.fullmatch(r'(?i)/{1,2}(?:create|change|run)', w) for w in W):
                    continue   # a look at a task, or its end
                quoted = [(_words(m.group(0)) or [''])[0] for m in re.finditer(_g('QUOTED_RX'), x)]
                if names := {'tmux': 'stnL', 'screen': 'Srxt'}.get(prog):   # a session or window named claude
                    out = [j for j, w in enumerate(W) if j and re.fullmatch(f'-[a-zA-Z]*[{names}]', W[j - 1])]
                    quoted = [q for q in quoted if q not in [W[j] for j in out]]
                    W = [w for j, w in enumerate(W) if j not in out]
                fed = any(_PRIV_SHELL.search(w := (_words(s) or [''])[0]) or w in ('at', 'crontab') for s in st[i + 1:])   # a later stage runs what it prints
                if re.fullmatch(r'python[\d.]*|py|node|perl|ruby', prog):
                    codes += quoted
                    A = [w for w in W[1:] if w[:1] != '-'][:1] if prog == 'node' else []
                    W = [w for w in A if _claude_word(w)] and W[1:]
                elif prog in ('npm', 'pnpm', 'yarn', 'bun', 'npx', 'bunx', 'pnpx'):
                    A = [w for v, w in zip([''] + W, W[1:]) if w[:1] != '-' and W[W.index(w) - 1] not in ('-p', '--package')]
                    A = A[1:] if A[:1] and A[0].lower() in ('exec', 'x', 'dlx', 'run') else A
                    W = W[W.index(A[0]):] if A and _claude_word(A[0]) else []
                elif prog in ('bash', 'sh', 'zsh', 'source', '.', 'powershell', 'pwsh') and any(re.search(r'(?i)\.(?:sh|ps1)$', w) for w in W[1:4]):   # ref-ok: typed commands
                    W = []   # a script file: the words are its own
                elif prog in ('docker', 'podman'):   # what it runs in a container
                    k = 1
                    while k < len(W) and W[k][:1] == '-':
                        k += 2 if re.fullmatch(r'-[Hcl]|--(?:context|host|config|log-level)', W[k]) else 1
                    k = k + 1 if W[k:k + 1] == ['exec'] else k + 2 if W[k:k + 2] in (['compose', 'exec'], ['container', 'exec']) else len(W)
                    while k < len(W) and W[k][:1] == '-':
                        k += 2 if re.fullmatch(r'-[a-zA-Z]*[euw]|--(?:env|user|workdir|env-file|index|detach-keys)', W[k]) else 1
                    todo.append((shlex.join(W[k + 1:]), deep + 1))
                    W = []
                elif prog == 'find':
                    W = next((W[j + 1:] for j, w in enumerate(W) if re.match(r'-(?:exec|ok)', w)), [])
                elif prog == 'git':
                    todo += [(w.split('!', 1)[1], deep + 1) for w in W if '!' in w and 'claude' in w.lower() and w[:7] != ':!']
                    W = []
                elif not (prog in _CL_RUN or fed or _claude_word(W[0])):
                    continue
                if W and (prog in _CL_RUN or fed) or prog in ('npx', 'npm'):
                    todo += [(q, deep + 1) for q in quoted if 'claude' in bare(q) and re.search(r'\s', q)]
                if any(w.lower() in ('where', 'which', 'pgrep') and _claude_word(W[-1]) for w in W[:-1]) or 'systemctl' in W and not re.search(r'(?:^| )(?:re|try-re|reload-or-re)?start |(?:^| )enable ', ' '.join(W)):
                    continue   # a look at a service named claude
                if 'systemctl' in W:
                    W = [re.sub(r'\.service$', '', w) for w in W]
                for j, w in enumerate(W):
                    kind = _claude_word(w.split('=', 1)[1] if prog == 'alias' and '=' in w else w)
                    if j and re.search(r'\s', w) and not re.search(r'(?i)^(?:[a-z]:|[/~.\\&$])|\.(?:exe|cmd|bat|ps1)$', w):
                        continue   # a text (todo reads it as a command), no path
                    if kind and not (kind == 'package' and any(_claude_word(v) == 'claude' for v in W[j + 1:])):   # npx -p <package> claude
                        if not _CL_FREE.match(' '.join(W[j + 1:])):
                            return ' '.join(W[j:j + 4])[:80]
                        break
    return ''


def check_secrets(a, verb=None):
    """Guard rule secrets: no SQL client with a password or a remote host; an agent other than kitty prints no file with secrets."""
    from crafty import guard_client
    if why := _sql_cli(a):
        return why
    if guard_client.private_reader(a.get('hook')):
        return None
    return (private_inner if a.get('typed') else private_command)(str(a.get('raw') or ''), str((a.get('hook') or {}).get('cwd') or ''))


def private_inner(raw, cwd=''):
    """private_command for the lines inside wrappers; None when they need too much time or too many files: its answer to the typed command stands."""
    _until[:] = [time.monotonic() + _INNER_S]
    try:
        why = private_command(raw, cwd, True)
    except _Slow:
        return None
    finally:
        _until.clear()
    return None if why and re.search(r'\((?:too many|git did not answer)', why) else why


def private_command(raw, cwd='', inner=False):
    """The deny text of a shell command that could print a file with secrets, else None."""
    from crafty.guard_client import private_why
    sec_cmd, most = _kit_text(raw), _int('guard.cmdMaxChars')
    if most and len(raw) > most and not inner and not re.search(r'kitlib[\\/]\w+[\\/]\w+\.py', raw):   # before the look at each word (31,000 characters took 5 s)
        return f'kit guard: a {len(raw)}-char command (cap {most}: guard.cmdMaxChars): one call per step; long code: Write a file, run it (base-tool chain)'
    if re.search(r'\bcommit\b', sec_cmd, re.I):
        for rx, rep in _SEC_MSG:
            sec_cmd = rx.sub(rep, sec_cmd)
    if start := _claude_start(sec_cmd):
        return (f'kit guard: `{start}` starts a new Claude Code session, which would read every private file: only the coordinator and kitty start one (rule '
                'private-file). Need an agent or a kitty: bossy.py board msg -To coordinator. Free: claude --version, --help, mcp list')
    sp = secret_paths()
    leaves = '|'.join(re.escape(re.split(r'[\\/]', p.rstrip('\\/'))[-1]) for p in sp)
    if not leaves:
        return None
    sec_leaf = re.compile(f'({leaves})', re.I)
    sec_path = re.compile(f'[\\/]({leaves})', re.I)
    for part in re.split(r'[;&|\r\n]+', sec_cmd):
        if sec_leaf.search(part) and (_SEC_READ.search(part) or (
                re.search(r'\b(grep|egrep|rg|findstr|Select-String|sls)\b', part, re.I) and sec_path.search(part))):
            return private_why(', '.join(sp), 'store')
    if re.search(r'\benv\s+set\b', raw) and ' kit-env ' in sec_cmd:   # the file it writes may not be there yet
        rest = re.sub(r' kit-env [^;&|\n]*', ' ', sec_cmd)
        if _PRIV_TREE.search(rest) or _PRIV_GITSHOW.search(rest) or any(pat and not (_PRIV_CODE_GLOB.search(p) and not private_files.leaf_of(p).startswith('.')) or private_files.by_name(p) for t in _with_vars(rest) for p, pat in _pieces(_open_text(t, False), True)):
            return private_why('the file env set writes in this call')
    if hit := private_read(sec_cmd, cwd or os.getcwd()):
        return private_why(hit, 'store' if private_files.leaf_of(hit).lower() in leaves.replace('\\', '').lower().split('|') else 'values')
    if hit := _script_read(sec_cmd, cwd or os.getcwd()):
        script, line, f = hit
        if private_files.leaf_of(f).lower() in {re.split(r'[\\/]', p.rstrip('\\/'))[-1].lower() for p in sp}:
            return private_why(f, 'store')
        from crafty.guard_client import KIT
        return (f'kit guard: {script}:{line} opens or moves {f}, a file with secrets: only the coordinator and kitty read it (rule private-file). Its settings with <masked> secrets '
                f"(JSON stays JSON): python -X utf8 {KIT.replace(chr(92), '/')}/kitlib/crafty/crafty.py env show -File {f} > <your work folder>/masked.json, then open that one in the script. "
                'A value you need: ask the coordinator to use it, never for the value')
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
