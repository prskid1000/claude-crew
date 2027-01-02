"""Guard rules deployed-env, large-writes, secrets, full-tests.
deployed-env (K56): no hand change of a deployed env's config or runtime without an owner's decision; large-writes: no bulk
synthetic data, scratch schema on a shared DB, big import, full dump or copied dependency / data tree; secrets: no command of an agent but kitty
prints a file with secrets (_kit/private_files.py) or runs a SQL client with a password or a remote host; full-tests: no wide kit-tests run or whole product suite by an agent.
Usage: imported by crafty.lib.guard (registers its rules at import). Exit codes: none (library).
Sections: L21-30 helpers · L33-75 deployed-env · L77-175 large-writes · L177-370 secrets · L373-410 private files ·
  L413-546 path words · L549-2246 private reads · L2249-2284 full-tests"""
import functools
import os
import re
import shlex
import tempfile

from _kit import adapters, private_files, proc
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
    rx = re.compile(env_chg)

    def change(text):
        env_doc = _ENV_DOC.sub(r' \1', _g('strip_docs')(text))
        env_txt = [_g('strip_data')(env_doc)] + [(m.group(1) or '') + (m.group(2) or '') for m in re.finditer(_g('C_ARG'), env_doc)]
        return next((em.group('verb') for em in map(rx.search, env_txt) if em), None)
    hit = change(raw)
    if hit is None or any(map(change, a.get('typed') or ())):   # typed: judged already, its decision is used
        return None
    m = _ENV_TGT.search(raw)
    tgt = (m.group('t1') or m.group('t2')) if m else ''
    m = _ENV_DEC.search(raw)
    d_id = m.group('d') if m else None
    ok = False
    if d_id and tgt and not (a.get('hook') or {}).get('judge'):   # judged only: the check would use the decision
        r = proc.kit_cmd('bossy', 'decide', 'check', '-Id', d_id, '-Gate', 'deploy', '-Item', tgt, '-MaxHours', '12', '-Use',   # param-ok: hang bound
                         '-Agent', 'guard', timeout=60)
        if getattr(r, 'timed_out', False):
            return f'kit guard: {proc.LOOKUP_TIMED_OUT}'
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
                     r'\bRECURSIVE\b[\s\S]*?\b\w+\s*<=?\s*(\d+)\b|\b\d+\.\.(\d[\d_]*)\b|\b10\s*\*\*\s*(\d)\b|(?<![\w.:/-])(?<! / )(\d{1,4}e\d)(?![\w.:/-])', re.I)
# a generator counts only next to a write (audit 2026-11-27): into a DB it is refused, into a file it runs with a note
_LW_SINK = re.compile(r'\binsert\s+(?:\w+\s+){0,3}into\b|\binsert\s+[`\"\[]?\w[\w.`\"\]]*\s*(?:\([^()]*\)\s*)?(?:values|select)\b|\binsert_?(?:one|many)\(|\binsert\((?!\s*[^{}\[\],()]+,)|executemany|\bcopy\s+\w+\s+from\b|to_sql|bulk_?(insert|create|write)|\bload\s+data\b|\b(mysql|psql|sqlcmd|mariadb|sqlite3)\b|\.execute\(', re.I)
_LW_FILE = re.compile(r'(?<![\d&>-])>{1,2}(?!&)\s*[^\s&|]|\b(tee|Out-File|Set-Content|Add-Content)\b|\.write(?:_text|_bytes)?\(|writelines|to_csv|open\([^)]*[\'"][wa]', re.I)
_LW_COPY = re.compile(r'(\bcp\s+-\w*[rR]|\bCopy-Item\b(?=[^|;&\r\n]*\s-Recurse\b)|\brobocopy\b|\bxcopy\b)[^|;&\r\n]*(node_modules|(?<![\w-])\.m2\b|'
                      r'(?<![\w-])\.gradle\b|\.worktrees|(?<![\w-])\.venv\b|datadir|[\\/]mysql[\\/]data\b|[\\/]mysql-\d[\w.-]*[\\/](data|var)\b)', re.I)
_LW_ARCHIVE = re.compile(r'\bgit\b(?:\s+(?:-[Cc]\s+\S+|--[\w-]+(?:=\S+)?))*\s+archive\b([^|;&<>\r\n]*)', re.I)


def _lw_data(text):
    """The command without the text it only holds: a quoted-delimiter here-doc written into a .md / .txt file the call does not name again, and, in a
    call with no pipe, redirect, substitution or shell, the quoted words of echo, printf, a search and git commit / log."""
    def doc(m):
        rest = text[:m.start()] + text[m.end():]
        return m.group(0) if m.group(2).rpartition('/')[2] in rest or re.search(r'(?<![\w.-])(?:(?:ba|z|da|k)?sh|eval|source|cmd|powershell|pwsh|xargs)(?![\w-])|(?:^|[;&|\n])\s*\.\s', rest) else m.group(1)   # ref-ok: what runs a file
    text = re.sub(r"""(?ms)^([ \t]*cat[ \t]*>>?[ \t]*([\w./:~-]+\.(?:md|txt))[ \t]*<<-?[ \t]*(['"])(\w+)\3)[ \t]*\r?\n.*?^[ \t]*\4[ \t]*\r?$""", doc, text)
    if re.search(r'[|<>`]|\$\(|(?<![\w.-])(?:(?:ba|z|da)?sh|eval|source|cmd|powershell|pwsh|ssh|wsl)(?![\w-])', text):   # ref-ok: what runs quoted text
        return text
    if re.search(r'#|\\["\']|\$\'', text):   # a comment's or an escaped quote pairs with no other: where a string ends is not sure
        return text
    out, head = [], ''
    for t in re.findall(r""""(?:[^"\\]|\\.)*"|'[^']*'|[;&\n]+|[^"';&\n]+|.""", text, re.S):
        if t[0] in ';&\n':
            head = ''
        elif t[0] not in '"\'':
            head = head or t
        elif re.match(r'\s*(?:echo|printf|grep|rg|git\s+(?:-C\s+\S+\s+)?(?:grep|commit|log))\b', head):
            t = '""'
        out.append(t)
    return ''.join(out)


def check_large_writes(a, verb=None):
    """Guard adapter blocking bulk row generation past data.maxRows, scratch schemas, big imports, dumps, or tree copies."""
    lw = str(a.get('raw') or '')
    # cheap first: no trigger word, no rule; a lone envy.py call (its own SQL) passes
    if not lw or not _LW_TRIG.search(lw) or (_LW_ENVY.search(lw) and not re.search(r'[;&|]', lw)):
        return None
    lw = _lw_data(lw)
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
        why = f'a row generator past data.maxRows ({lw_rows}) into a DB'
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
    if gen_hit and _LW_FILE.search(lw):
        return {'note': f'kit guard: a generator past data.maxRows ({lw_rows}) next to a file write: keep the file under data.maxMB ({ps_num(lw_mb, text=True)} MB) and drop it after (rule large-writes)'}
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
_TOKEN_PRINT = re.compile(r'(?:^|[;&|(`\n{=]|\$\()\s*(?:&\s*)?(?:(?:\w+=\S*|timeout\s+\S+|command|exec|sudo|env|winpty|time|nohup|xargs|do|then|else|if|while|until|!)\s+)*(?:[^\s;&|"\']*[\\/])?(?:(?:gh|glab)(?:\.exe)?\s+auth\s+(?:token\b|status\b[^;&|\n]*\s(?:--show-token\b|-t\b))'
                          r'|git(?:\.exe)?\s+credential(?:-[\w-]+)?\s+(?:fill|get)\b|gws(?:\.exe)?\s+auth\s+export\b)')
# a command whose output is environment values: a dump of the variables, a container's or a compose file's filled-in ones
_AT = _TOKEN_PRINT.pattern.split(r'(?:(?:gh|glab)')[0]   # a command's start, as for the token printers
_ENV_DUMP = re.compile(r'(?:' + _AT.replace(r'[;&|(`\n{=]', r'[;&|(`\n]|\{(?=\s)')   # ${env}, X=env, --type=set start no command
                       + r'(?:(?:docker|podman)(?:\.exe)?\s+(?:compose\s+)?exec\s+(?:-(?:[uwe]|-user|-workdir|-env|-env-file|-index)\s+(?!-)\S+\s+|-\S+\s+)*[^\s;&|-]\S*\s+)?'
                       r'(?:(?:printenv|env|set|export\s+-p|declare\s+-[px]+)(?:\s+-0|\s+--null)?(?=[ \t]*(?:$|[\n;&|)`}]|\d?>|(?<=[ \t])#))(?![ \t]*[1&]?>[ \t]*/dev/null\b)'
                       r'(?![ \t]*\|[ \t]*(?:(?:sort(?:[ \t]+-[fru]+)?[ \t]*\|[ \t]*)?(?:e?grep|findstr)(?!(?:\\\||[^|;&\n>)`#]|(?<![ \t])#)*(?:(?i:token|secret|pass|pwd|key|cred|auth)|[ \t]-[\w-]*[vz]))(?:[ \t]+-[abceg-uw-y]+)*[ \t]+["\']?\^?[A-Za-z_]{2}|wc[ \t]+-l\b|(?:sort[ \t]*\|[ \t]*)?cut[ \t]+-d ?["\']?=["\']?[ \t]+-f ?1(?![\d,-]|[^|;&\n]*--c)))'
                       r'|printenv(?:\s+-\S+)*\s+(?!(?:OLD)?PWD\b)\w*(?i:token|secret|passw|_pwd|key|cred|auth|cookie|dsn)\w*(?!\w|[ \t]*(?:[1&]?>[ \t]*/dev/null\b|\|[ \t]*wc[ \t]+-[lcw]\b)))|'
                       + _AT + r'(?i:get-childitem|gci|ls|dir)\s+(?i:env):\\?(?=[ \t]*(?:$|[\n;&|)])))')
# env | <filter> that leaves names, a count, or the variables asked for by name: a quoted list of names (a wildcard only after two letters) with no word of a secret, and nothing after it
_ENV_FILTER = re.compile(r"""\|[ \t]*(?:sort(?:[ \t]+-[fru]+)?[ \t]*\|[ \t]*)?(?:(?:(?:e?grep|findstr)(?:[ \t]+-[abceg-uw-yEFGP]+)*[ \t]+(["'])(?![^"'\n]*(?i:token|secret|pass|pwd|key|cred|auth))"""
                         r"""\^?\(?\^?[A-Za-z_]{2}(?:[\w=-]| (?=[A-Za-z_]{2})|\$(?=\\{0,2}\||\)|["'])|\.\*|\[[^\]"'\n]*\][*+]?|\)|\\{0,2}\|\^?[A-Za-z_]{2})*\1|"""
                         r"""sed[ \t]+(?:-e[ \t]+)?(["'])s/=\.\*\$?/[^/&\\"'$`\n]*/g?\2|awk[ \t]+-F[ \t]*(["']?)=\3[ \t]+(["'])\{[ \t]*print[ \t]+\\?\$1[ \t]*\}\4|"""
                         r"""cut[ \t]+-f ?1[ \t]+-d ?(["']?)=\5|wc[ \t]+-[lcw])(?=[ \t]*(?:$|[\n;&|)`}#]|\d?>))|e?grep[ \t]+-(?=[a-dg-ln-zE]*[cq])[a-zE]+(?=[ \t]))""")
_ENV_STAGE = re.compile(r"""\|[ \t]*(?:e?grep|findstr)(?!(?:"[^"\n]*"|'[^'\n]*'|[^|\n"'])*[ \t]-(?:\w*[ozP]|-(?:only|null|perl)))(?=[ \t])(?:[^|;&\n<>()`$"'#\\]|"(?:[^"\n$`\\]|\\[^"\n$`\\])*"|'[^'\n]*')*(?:\|[ \t]*sort(?:[ \t]+-[fru]+)?[ \t]*)?(?=\|[ \t]*(?:wc[ \t]+-[lcw]|cut[ \t]+(?:-d ?(["']?)=\1[ \t]+-f ?1|-f ?1[ \t]+-d ?(["']?)=\2)|sed[ \t]+(["'])s/=\.\*\$?/[^/&\\"'$`\n]*/g?\3|awk[ \t]+-F[ \t]*(["']?)=\4[ \t]+(["'])\{[ \t]*print[ \t]+\\?\$1[ \t]*\}\5)[ \t]*(?:$|[\n;&|)`}])|(?<=[ \t])[1&]?>[ \t]*/dev/null\b)""")   # env | grep TOKEN | cut -d= -f1: names or a count
_SHELL_C = re.compile(r'''\b(?:ba|z|da)?sh(?:\.exe)?["']?\s+(?:-\S+\s+)*?-\w*c\s+(?:"((?:[^"\\]|\\[\s\S])*)"|'([^']*)'|(\w+))''')
_SHELL_QUOTED = re.compile(r'''\w+(?:\.exe)?["']\s+-''')   # "C:/../bash.exe" -c: the path ends its quotes
_DOCKER_ENV = re.compile(_AT + r'(?:docker|podman)(?:\.exe)?\s+(?:(compose(?:\s+-[^\s;&|]+(?:\s+[^\s;&|-][^\s;&|]*)?)*?\s+(?:config|convert))|(?:(?:container|service)\s+)?inspect)(?=[\s;&|)`]|$)([^;&|\n]*)|'
                         + _AT + r'docker-compose(?:\.exe)?(?:\s+-[^\s;&|]+(?:\s+[^\s;&|-][^\s;&|]*)?)*?\s+(?:config|convert)(?=[\s;&|)`]|$)([^;&|\n]*)')
_NAMES_ONLY = re.compile(r'(?:^|\s)(?:--(?:services|volumes|images|profiles|networks|hash|quiet)\b|-q\b)')


# $( .. ) or a backtick pair: a command of its own, in a quoted text too
_SUBST = re.compile(r'(?<!\\)(?:\$\(((?:[^()]|\((?:[^()]|\([^()]*\))*\))*)\)|`((?:[^`\\]|\\.)*)`)')
# an escaped quote or backslash (not \bash, C:\bin\bash), a comment, a quoted text: where a word shell -c is not a command
_QUOTE_OR_COMMENT = re.compile(r'''\\[\\"']|(?:(?<=\s)|^)#[^\n]*|"(?:[^"\\]|\\.)*"|'[^']*\'''', re.S | re.M)


_EMPTY_TEST = re.compile(r'(?:^|[;&|(\n!\'"]|\b(?:if|elif|while|until|then|do|else)[ \t])[ \t]*(?:\[\[?|test)[ \t]+(?:![ \t]+)?(-[nz][ \t]+)?"$')   # [ -n ", [ ", test -z ": a test where a command starts
# a whole emptiness test of a command's output: [ -n "$(..)" ], [ "$(..)" != "" ], quoted for a shell string too; not with a > in it
_TESTED = re.compile(r'''((?:^|[;&|(\n!'"]|\b(?:if|elif|while|until|then|do|else)[ \t])[ \t]*(?:\[\[?|test)[ \t]+(?:![ \t]+)?(?:-[nz][ \t]+\\?"|\\?"(?=(?:\\?\$\((?:[^()>]|\((?:[^()>]|\([^()>]*\))*\))*\)|\\?`[^`>]*`)\\?"[ \t]*(?:\]|!?==?[ \t]|[;&\n]|$))))(?:\\?\$\((?:[^()>]|\((?:[^()>]|\([^()>]*\))*\))*\)|\\?`[^`>]*`)(?=\\?")''')

_TESTED_BARE = re.compile(r'''((?:^|[;&|(\n!]|\b(?:if|elif|while|until|then|do|else)[ \t])[ \t]*\[\[[ \t]+(?:![ \t]+)?(?:-[nz][ \t]+)?)\$\((?:[^()>]|\((?:[^()>]|\([^()>]*\))*\))*\)(?=[ \t]+\]\])''')   # [[ -n $(..) ]]: no quotes needed
# set -x, bash -x: the trace shows what a test tests
_XTRACE = re.compile(r'\bset[ \t]+(?:-\w+[ \t]+)*(?:-\w*x|-o[ \t]+xtrace\b)|\b(?:ba|z|da)?sh(?:\.exe)?[ \t]+(?:-\S+[ \t]+)*-\w*x')


def _untested(typed, tests=(_TESTED, _TESTED_BARE)):
    """The command without what prints nothing: the commands whose output is only tested for emptiness, and 2>/dev/null."""
    t = re.sub(r'(?<=[ \t])2>[ \t]*/dev/null(?![\w/.])', '', typed)
    if _XTRACE.search(t):
        return t
    for rx in tests:
        t = rx.sub(lambda m: m[0] if re.search(r'\btee\b', m[0]) else m[1] + 'x', t)
    return t


_KW_LINES = re.compile(r'(?m)^(?:[ \t]*(?:do|then|else|if|while|until|!)[ \t]*\r?\n)+')


def _env_print(cmd, raw, lifted=False):
    """The deny text of a command that prints environment values, else ''. lifted: unwrapped text (guard_unwrap): its $( .. ) stand on lines of their own, its quotes are gone."""
    if not re.search(r'(?i)env|set|export|declare|docker|podman', f'{cmd} {raw}'):   # every pattern below needs one; they are slow on a long run of keywords
        return ''
    cmd, raw = (_untested(t, (_TESTED_BARE,)) for t in (cmd, raw))   # errors thrown away change no output, [[ -n $(..) ]] prints nothing
    bare = re.sub(_g('_HS_RX'), ' ', re.sub(_g('_HD_RX'), lambda h: ' ' + h.group(3) + '\n', raw))   # a here-doc note runs nothing; its opening line does
    cmd, raw, bare = (_KW_LINES.sub('!\n', t) for t in (cmd, raw, bare))   # after the here-docs: an end line may be a keyword
    code = _QUOTE_OR_COMMENT.sub(lambda q: ' ' * len(q.group(0)) if q.group(0)[0] == '#' else q.group(0), bare)
    if re.search(r'\besac\b', code):   # same length: the ) of a case label closes no $( .. )
        code = re.sub(r'(;;|\bin\b)(\s*\(?[\w|*.-]+)\)', lambda q: q.group(1) + ' ' * (len(q.group(2)) - 1) + '; ', code)
    subst = [] if lifted else list(_SUBST.finditer(_QUOTE_OR_COMMENT.sub(lambda q: ' ' * len(q.group(0)) if q.group(0)[0] == "'" else q.group(0), code)))   # '$(x)' runs nothing; a quoted word inside $( .. ) stays
    for m in subst:
        if (t := _EMPTY_TEST.search(code[max(0, m.start() - 60):m.start()])) and (t.group(1) or re.match(r'"[ \t]*(?:\]|!?==?[ \t]|[;&\n]|$)', code[m.end():m.end() + 20])) and not re.search(r'>|\btee\b', m.group(0)):
            continue   # [ -n "$(..)" ]: only whether it is empty
        if why := _env_print(_g('strip_data')(x := code[slice(*m.span(m.lastindex or 0))]), x):
            return why
    outer = bare
    for m in reversed(subst):   # judged above: its quotes must not open or close the outer ones
        outer = outer[:m.start()] + '_' * len(m.group(0)) + outer[m.end():]
    mask = _QUOTE_OR_COMMENT.sub(lambda q: q.group(0)[0] + '_' * (len(q.group(0)) - 1), outer)
    for m in filter(None, (_SHELL_C.match(outer, s.start()) for s in re.finditer(r'\b(?:ba|z|da)?sh(?=[.\s"\'])', outer) if mask[s.start()] != '_' or outer[s.start() - 1:s.start()] in ('/', '\\') and _SHELL_QUOTED.match(outer, s.start()))):   # sh -c '..': judged as its own command, not where it is quoted text
        if (why := _env_print(_g('strip_data')(x := re.sub(r'\\(["\\$`])', r'\1', m.group(1)) if m.group(1) else next(filter(None, m.groups()), '')), x)):
            return why
    label = lambda t: re.sub(r'(;;|\bin\b)\s*\(?[\w|*.-]+\)', r'\1; ', t) if re.search(r'\besac\b', t) else t   # a case label runs nothing
    typed = lambda t: re.sub(r'''(["'])(?:(?!\1).)*\1''', '""', re.sub(r"""(["'])(\^?\w+=?|=)\1""", r'\2', _ENV_FILTER.sub('| wc -l ', _ENV_STAGE.sub('', label(t)))))   # env | grep '^KIT_': a quoted name judged as typed
    hit = bool(_ENV_DUMP.search(label(cmd))) and (not raw or bool(_ENV_DUMP.search(typed(raw))))
    hit = hit or 'printenv' in bare and any(re.search(r'printenv\s+(?:-\S+\s+)*\w', m.group(0)) for m in _ENV_DUMP.finditer(typed(_QUOTE_OR_COMMENT.sub(lambda q: q.group(0) if re.fullmatch(r'''\\.|(["'])\w+\1''', q.group(0)) else '""', bare))))   # printenv 'NAME': cmd holds no quoted name
    for m in _DOCKER_ENV.finditer(cmd):
        if re.search(r'(?<![\d&])1?>[ \t]*/dev/null\b', m.group(2) or m.group(3) or ''):   # only whether it exists or is valid
            continue
        if m.group(2) is not None and not m.group(1):   # inspect: a format naming other fields passes
            f = re.findall(r"""(?:--format|-f)(?:=|\s*)(?:'([^']*)'|"([^"]*)"|(\{\{\S*))""", raw)
            hit = hit or not f or any(re.search(r'\.Config\b(?!\.(?:Image|Labels|ExposedPorts)\b)|\.Spec\b|\.Env\b|\{\{-?\s*(?:json\s+)?\.\s*-?\}\}|^json$', next(filter(None, x), '')) for x in f)
        else:
            hit = hit or not _NAMES_ONLY.search((m.group(2) if m.group(1) else m.group(3)) or '')
    return ('kit guard: this prints environment values, login tokens among them: only the coordinator and kitty see them (rule private-file). One plain variable: printenv NAME; '
            'names: env | cut -d= -f1; some: env | grep KIT_; a container: docker inspect -f "{{.State.Status}}" <name>; compose: config --services') if hit else ''


_SQL_CLI = ([a + b for a in ('^', r'[;&|(`\n]\s*') for b in (r'&\s*', '')],   # run_matches: a command's start, its launch words, the client and its arguments
            {0: [(r'\w+=\S*\s+', 0), (r'(?:timeout\s+\S+|nohup|sudo|exec|command|time|winpty|wsl|start(?:-process)?|cmd(?:\.exe)?\s+/[ck])\s+', 0),
                 (r'(?:env|xargs)(?=\s)', 'options'), (r'(?:ssh|docker\s+(?:exec|run))(?=\s)', 'host'), (r'kubectl\s+exec\s', 'pod')],
             'options': [(r'\s+-\S+', 'options'), (r'\s+', 0)], 'host': [(r'\s+-\S+', 'host'), (r'\s+\S+\s+', 0)],
             'pod': [(r'[^;&|\n]*?--(?=\s)', 'pod --')], 'pod --': [(r'\s+', 0), ('', 'pod')]},
            r'(?:\S*[\\/])?(mysql\w*|mariadb(?:-\w+)?|psql|pg_dump(?:all)?|pg_restore|sqlcmd|mongosh|mongo|redis-cli)(?:\.exe)?(?=\s|$)([^;&|\n]*)')
_SQL_PWVAR = r'\b(MYSQL_PWD|PGPASSWORD|SQLCMDPASSWORD)=(?!["\']{2}|\s|$)'   # an empty value is no password
_SQL_PWSET = re.compile(r'(?:\bexport\s+|\$env:|\bset\s+)(MYSQL_PWD|PGPASSWORD|SQLCMDPASSWORD)\s*=\s*(?!["\']{2}|\s|$)', re.I)
# case-sensitive: mysql -p and sqlcmd -P are passwords, mysql -P and psql -p ports, sqlcmd -h headers
# mysql takes any unique option prefix: --ho=x is --host, --pass=x --password
_SQL_PW = {'no': re.compile(r'(?!)'), 'my': re.compile(r'\s(-p\S|--pas(?:s|sw|swo|swor|sword)?=)|\w:[^@\s/]+@'), 'pg': re.compile(r'\w:[^@\s/]+@|\bpassword=\S'), 'ms': re.compile(r'\s-P\s*\S')}
# mysqlsh user@host (never @@var); sqlcmd -S tcp:host,port or host\instance; psql host= / a URI
_SQL_HOST = {'no': re.compile(r'\s(?:-h\s*(?!elp\b)|--host[=\s]\s*)([^\s:=-][^\s:]*)|^\s+(?:(?!--(?:pattern|eval|file)\s|-f\s)-\S+\s+)*["\x27]?([\w-]+(?:\.[\w-]+)+(?=:\d|/[\w-]*(?:[\s?"\x27]|$)))|\b(?:mongodb(?:\+srv)?|rediss?)://(?:[^@/\s]*@)?([^/:\s?,]+)'), 'my': re.compile(r'\s(?:-h\s*|--ho(?:st?)?[= ]\s*)([^\s:]+)|\s[\w.%-]+(?::[^@\s]*)?@([\w.-]+)'), 'ms': re.compile(r'\s-S\s*(\S+)'),
             'pg': re.compile(r'\s(?:-h\s*|--host[= ]\s*)([^\s:]+)|\bhost=([^\s]+)|://(?:[^@/\s]*@)?([^/:\s?]+)')}
_SQL_HOSTVAR = re.compile(r'\b(?:PGHOST|MYSQL_HOST)\s*=\s*([^\s;]+)', re.I)
_SQL_LOGIN = re.compile(r'\s--login-p(?:a(?:th?)?)?[= ]\s*([^\s;&|]+)')   # a saved mysql login: its host and password are out of sight
_SQL_PAYLOAD = re.compile(r'\b(?:(?:bash|sh|zsh|pwsh|powershell)(?:\.exe)?\s+(?:-\S+\s+)*?-(?:c|Command)|ssh\b[^"\'\n;&|]*?)\s(["\'])(.*?)\1', re.I | re.S)   # ref-ok: matches typed shell launchers


def _sql_cli(a, depth=0):
    """A SQL client with a password on its command line or a non-local host -> the deny text, else None."""
    from crafty.lib import guard   # noqa: F401  first: guard_rules cannot load before it
    from crafty.lib.guard_rules import run_matches
    raw = re.sub(_g('_HS_RX'), ' ', re.sub(_g('_HD_RX'), ' ', str(a.get('raw') or '')))   # here-doc bodies are data
    for p in _SQL_PAYLOAD.finditer(raw) if depth < 2 else ():   # bash -c "..." / ssh host "...": the payload is a command
        if why := _sql_cli({**a, 'raw': p.group(2)}, depth + 1):
            return why
    # a quoted word or key=value list is its text (-p'x', -h "db", "host=db password=x"); other quoted text is data (a message naming mysql)
    bare = re.sub(_g('QUOTED_RX'), lambda q: (m.group(1) if (m := _LW_QEXE.search(q.group(0))) else q.group(0)[1:-1]
                                     if re.fullmatch(r'.(?:[^\s;&|]*|\w+=[^\s;&|]*(?:\s+\w+=[^\s;&|]*)*\s*).', q.group(0)) else '""'), raw)
    le = (a.get('config') or {}).get('localEnv') or {}
    envs = list((le.get('envs') or {}).values()) if isinstance(le.get('envs'), dict) else []
    local = {str(((ev or {}).get('db') or {}).get('host') or '').lower() for ev in envs + [le.get('defaults')] if isinstance(ev, dict)} - {''}
    names = {str(k).lower() for k in le.get('envs') or {}} if isinstance(le.get('envs'), dict) else set()   # a saved login named after a local env
    for at, m in run_matches(bare, *_SQL_CLI, re.I):
        cli, call = m.group(1).lower(), bare[at:m.end()]
        kind, args = 'no' if cli.startswith(('mongo', 'redis')) else 'ms' if cli == 'sqlcmd' else 'pg' if cli.startswith(('psql', 'pg_')) else 'my', ' ' + m.group(2)
        why = None
        if re.search(_SQL_PWVAR, call, re.I) or _SQL_PWSET.search(raw) or _SQL_PW[kind].search(args):
            why = 'a password on the command line'
        else:
            hosts = [next(g for g in hm.groups() if g) for hm in _SQL_HOST[kind].finditer(args)] + _SQL_HOSTVAR.findall(call)
            lp = _SQL_LOGIN.search(args) if kind == 'my' else None
            if lp and not hosts and lp.group(1).lower() not in names:   # a typed host wins over the saved one
                why = f'saved login --login-path={lp.group(1)} (its host is not on the line)'
            if kind == 'no' and re.search(r'\b(?:docker|podman|kubectl)\s', call, re.I):   # in a container: a name with no dot is a service beside it
                hosts = [h for h in hosts if '.' in h]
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
# kit calls: text arguments of the verbs that only store or send them; env show / set / drop, whose output is masked
_KIT_PY = r"""(?:\w+=[^\s;&|<>()'"$`]*\s+)*(?:timeout\s+\d+\s+)?python3?(?:\.exe)?\s+(?:-X\s+utf8\s+)?["']?[\w./:~-]*kitlib/"""
_KIT_ARGS = r"""(?:[ \t]+(?:"[^"$`\\]*"|'[^']*'|[^\s"'`$;&|<>()\\#]+))*"""
_KIT_SAYS = re.compile(rf"""(?:(?<=^)|(?<=[;&|\n]))[ \t]*{_KIT_PY}bossy/(?:kitbag\.py["']?\s+(?:state\s+todo|note\s+(?:save|find))|bossy\.py["']?\s+(?:learn|board\s+msg|decide\s+(?:ask|record)))\b({_KIT_ARGS})""")
_KIT_ENV = re.compile(rf"""(?:(?<=^)|(?<=[;&|\n]))[ \t]*(?:git(?:\s+-C\s+[\w./:~-]+)?\s+show\s+[\w./~^-]+:[\w./-]+\s*\|\s*)?{_KIT_PY}crafty/crafty\.py["']?\s+env\s+(?:show|set|drop)\b({_KIT_ARGS})(?=[ \t]*(?:$|[;&|\n)]|\d?>))""", re.M)
_PRIV_SPLIT = re.compile(r'''[\s'"`=@<>;,()|&{}!+]+|(?<![A-Za-z]):|(?<=[A-Za-z]{2}):|:(?![\\/])''')
_PRIV_URL = re.compile(r'''(?i)\b(?!file:)[a-z][a-z0-9+.-]+://[^\s'"]*''')
_PRIV_TREE = re.compile(r'''(?<![\w.-])(?:rgrep\b|[ef]?grep\b(?=[^;&|\n]{0,4000}\s["']?(?:-[a-zA-Z0-9]*[rR]|-[a-zA-Z0-9]*d\s*["']?rec|--rec|--deref|--di))|git\b[^;&|\n]{0,4000}(?:--no-index|\sarchive\b)|(?<!mr )(?<!\.py )diff\b(?!-tree\s[^;&|<>()`$\n]*--name-only[^;&|<>()`$\n]*(?:[;&\n](?![^\x00]*\b(?:cat-file|xargs)\b)|\Z))(?=[^;&|\n]{0,4000}\s(?:(?-i:-[a-zA-Z]*r)|--rec))'''
                        r'''|(?:rg|ag|ack)\b(?=[^;&|\n]{0,4000}\s\S)|tar\b(?=\s+(?-i:(?:-(?!-))?\w*[cru])|[^;&|\n]{0,4000}\s(?:(?-i:-(?!-)\w*[cru]\w*)|--create|--append|--update)\b)|(?:zip|7z|scp)\b(?=[^;&|\n]{0,4000}\s(?:-\w*r|a\s))|rsync\b|cp\b(?=[^;&|\n]{0,4000}\s(?:(?-i:-[a-zA-Z]*[rRa])|--rec|--arch))|copy-item\b(?=[^;&|\n]{0,4000}\s-r(?:e(?:c(?:u(?:r(?:se?)?)?)?)?)?(?![a-z]))|robocopy\b|compress-archive\b|findstr\b(?=[^;&|\n]{0,4000}\s/s))[^;&|\n]*''', re.I)
# quoted text first, then what is dropped: a kit call's message and its lint --org-terms file, the key ssh logs in with (used, never printed)
_PRIV_WORDS = re.compile(r'''("(?:[^"\\]|\\.)*"|'[^']*'|\\.)|(?<=\s)(?:-(?:Text|Body|Notes|Title|Why|Reason)\s+(?:"[^"$`]*"|'[^']*')|--org-terms\s+[\w./:~-]+)(?=\s|$)'''
                         r'''|((?:^|[;&|(\n]|\bdo\b)\s*(?:ssh|scp|sftp)\s(?:-[A-Za-z]+(?:\s+[^\s'"-][^\s'";&|]*)?\s+)*?)-i\s+(?:"[^"\s]+"|'[^'\s]+'|[^\s'";&|<>()$`]+)(?=\s)''')
_PRIV_FLOW = re.compile(r'''\bxargs\b(?:\s+-\S+(?:\s+\d+)?)*\s+(\S+)|-(?:exec|ok)(?:dir)?\s+(\S+)|(?:\$\(|`)\s*(?:find|fd|ls|git\s+ls-files)\b|\bsort\b[^;&|\n]*--fi\S*=-|\b(?:read|mapfile|readarray)\b[^\x00]{0,2000}<\s*<\(\s*(?:find|fd|ls|git\s+ls-files)\b|\|\s*(?:while\b[^;\n]*\bread|parallel)\b|\b(?:gci|get-childitem)\b[^;\n]*\|\s*(?:get-content|gc|cat|type|select-string|sls)\b''', re.I)
_GIT_NAMES = re.compile(r'\bgit\b[^;&|\n)`]*')
_GIT_OWN = r'(?:\s+(?:-[cC]\s+\S+|--no-pager|-P|--no-optional-locks))*'
_GIT_LISTS = re.compile(r'''git(?:\.exe)?''' + _GIT_OWN + r'''\s+(?:status\b|ls-files\b|(?:diff|show|log|whatchanged|diff-\w+)\b.*\s--name-(?:only|status)\b)''')   # its output is a list of changed files
_UNKNOWN_DIR = re.compile(r'''\$\((?:[^()]|\([^()]*\))*\)(?=["']?/)|`[^`]*`(?=["']?/)''')
_HERE = re.compile(r'''\b(?:realpath|readlink|cd|pwd)\b[^;&|)]*?(?:\s\.(?=[\s)/;&|]|$)|\s-P|\bdirname)''')
_PRIV_NODES = 20000   # names one check looks at
_PRIV_AGENT = r"""(?:\s*export\s+CLAUDE_AGENT=(?:'[\w.:-]*'|"[\w.:-]*"|[\w.:-]*)[ \t]*(?:;|&&|\n))*"""   # the line an agent's call opens with: it moves no folder
_PRIV_SHELL = re.compile(r'''(?i)(?:^|[\s;&|(/\\'"])(?:(?:ba|z|da|k)?sh|eval|cmd|powershell|pwsh|wsl|busybox)(?:\.exe)?(?=\s|$)''')   # ref-ok: shells expand a pattern quoted for them
_PRIV_CD = r'(?<![\w.%-])(?:cd|pushd|chdir|sl|set-location|push-location)(?:(?![\w.-])|(?=\.\.))'   # with re.I; cd.. is one word there; ref-ok: typed commands
_GREP_PLAIN = re.compile(r'-[rRnHhiIlLowcsaxvEFGPT]+|--(?:include|exclude|exclude-dir|colou?r)=.*|--(?:recursive|line-number|ignore-case|no-messages|colou?r)')   # options that take no word of their own
_PRIV_DOC = re.compile(r'''(?<!<)<<-?\s*\\?(['"]?)(\w[\w.-]*)\1''')


# ---- path words: the one reading of a folder word (cd, git -C, a fetch's source) as Windows and as Git Bash take it
_BARE = re.compile(r"""(?<![^\s;&|(){}])(?:[\w.-]|"[\w.-]*"|'[\w.-]*'|\\[A-Za-z_])+(?=[\s;&|()<>=+]|$)""")
_BARE_WORDS = {'cd', 'pushd', 'chdir', 'sl', 'set-location', 'push-location', 'git', 'export', 'home', 'oldpwd', 'cdpath', 'git_dir', 'git_work_tree', '--git-dir', '--work-tree', '--chdir', 'clone', 'fetch', 'pull', 'remote', 'worktree', 'submodule'}
_CD_VARS = re.compile(r"""(?<![\w$])(HOME|OLDPWD|CDPATH)\+?=("[^"\n]*"|'[^'\n]*'|[^\s;&|()<>]*)""")   # what cd, cd - and ~ read
_FILLS = re.compile(r'(?i)\b(?:clone|worktree|submodule|wt|mv|cp|ln|tar|unzip|move-item|copy-item)\b')   # an earlier word that may fill a folder
_GONE = re.compile(r'(?:^|(?<=[;&|({\n])|\b(?:then|do|else)\b)[ \t]*(rm|rmdir|mv)[ \t]+([^;&|\n]+)')   # what an earlier command took away


def _taken(verb, args):
    """The words an rm, rmdir or mv takes away: no option, redirect or comment, and not the folder mv puts them in."""
    args = re.sub(r'(?<!\S)#.*|(?:(?<!\S)\d+)?(?:>>?|<)(?!\()[ \t]*[^\s<>]*', '', args)
    rest = re.sub(r'(?<!\S)(?:-\w*t[ \t]*|--target-directory[ \t=]+)\S+', '', args) if verb == 'mv' else args
    out = [w for w in _words(rest) if w[:1] != '-']
    return out[:-1] if verb == 'mv' and rest == args and len(out) > 1 else out


def _bare(text):
    """The text with its command words as bash reads them: c"d" is cd, g\\it is git; on Windows GIT.EXE runs git too."""
    def word(m):
        w = re.sub(r"""["'\\]""", '', m.group(0))
        if os.name == 'nt' and re.fullmatch(r'(?i)git(\.exe)?', w):
            return 'git'
        return w if w.lower() in _BARE_WORDS else m.group(0)
    return _BARE.sub(word, text)


def _bash_place(word, base):
    """Where Git Bash goes for a path word from base; 'git:/..' for a place of its own (/, /usr): no folder here, but a later cd starts there."""
    def posix(p):
        return re.sub(r'^([A-Za-z]):', lambda m: '/' + m.group(1).lower(), p.removeprefix('git:').replace('\\', '/'))
    if os.name != 'nt' or re.match(r'[\\/]{2}(?![\\/])', word):
        return os.path.normpath(os.path.join(base, word))
    p, cwd = posix(word), posix(base).split('/')
    at = []
    for s in (p if p[:1] == '/' else '/'.join(cwd) + '/' + p).split('/'):   # one step at a time: /proc/<pid>/cwd is a link to here
        if s == '..':
            del at[-1:]
        elif s not in ('', '.'):
            at.append(s)
        if len(at) == 3 and at[0] == 'proc' and at[2] == 'cwd':
            at = [x for x in cwd if x not in ('', 'git:')]
        elif at in (['cygdrive'], ['proc', 'cygdrive']) or len(at) == 3 and at[0] == 'proc' and at[2] == 'root':
            at = []
    p = '/' + '/'.join(at)
    if m := re.match(r'/tmp(?=/|$)', p):   # arch-ok: where Git Bash's own /tmp is
        return os.path.normpath(tempfile.gettempdir() + p[m.end():])   # arch-ok: where Git Bash's own /tmp is
    m = re.match(r'/([A-Za-z])(?=/|$)', p)
    return os.path.normpath(f'{m.group(1).upper()}:/{p[3:]}') if m else 'git:' + p


@functools.lru_cache(maxsize=16)
def _given(text):
    """{HOME | OLDPWD | CDPATH: the values the text gives it}; cached: every path word of a long command asks."""
    out = {}
    for n, v in _CD_VARS.findall(text):
        out.setdefault(n, []).append(v.strip('"\''))
    for n in re.findall(r'''(?:^|[;&|\n({]|\b(?:do|then|else|while|until|if)\b)[ \t]*(?:IFS=\S*[ \t]+)?(?:read|printf[ \t]+-v|for)\b(?:"[^"\n]*"|'[^'\n]*'|[^;&|\n"'])*?[ \t](HOME|OLDPWD|CDPATH)\b''', text):
        out.setdefault(n, []).append('$_x')
    return out


def _places(word, base, full, left, text=''):
    """(the folders a folder word may name from base, True when one of them is not known here); text: its own HOME, OLDPWD and CDPATH."""
    given = _given(text)
    words = given.get('OLDPWD', []) if word == '-' else [word]
    if re.match(r'~[-+](?=/|$)', word):
        words = [v + word[2:] for v in given.get('OLDPWD', [])] if word[1] == '-' else ['.' + word[2:]]
    if '\\' in word:
        words = words + [re.sub(r'\\(.)', r'\1', word)]
    if word == '~' or word[:2] == '~/':
        words = words + [v + word[1:] for v in given.get('HOME', [])]
    elif not re.match(r'[\\/.]|[A-Za-z]:|-$', word):
        words = words + [f'{d}/{word}' for v in given.get('CDPATH', []) for d in re.findall(r'(?:[A-Za-z]:)?[^:]+', v)]
    out, unknown = {}, False
    for w in words[:16]:
        if re.search(r'[$`%]', w):
            unknown = True
            continue
        for g in [w] * ('[' in w) + _glob_form(w) if re.search(r'[*?\[{]', w) else [w]:
            there = _bash_place(os.path.expanduser(g) if g[:1] == '~' else g, base)
            for x in [there] if base.startswith('git:') else [full(g, base), there]:
                if x.startswith('git:'):
                    out.setdefault(x, x)
                    continue
                hits = _expand(x, left, False) if re.search(r'[*?]', x) else [x]
                unknown = unknown or hits is None
                for d in map(os.path.abspath, hits or []):
                    out.setdefault(os.path.normcase(d), d)
    return list(out.values())[:32], unknown


def _git_at(bases, words, full, left, text, seen=None):
    """(the folders `git -C <words>` runs in from each base, True when one is not known here); seen: the check's own lookups, each made once."""
    at, unknown, seen = list(bases), False, {} if seen is None else seen
    for c in words:
        nxt = []
        for b in at:
            if (b, c) not in seen:
                seen[b, c] = _places(c, b, full, left, text)
            found, lost = seen[b, c]
            nxt, unknown = nxt + found, unknown or lost
        at = list(dict.fromkeys(nxt))[:64]
    return [d for d in at if not d.startswith('git:')], unknown


_FETCH_VALUE = {'--depth', '--deepen', '--shallow-since', '--shallow-exclude', '-j', '--jobs', '-o', '--server-option', '--upload-pack', '--refmap', '--negotiation-tip', '-s', '--strategy', '-X', '--strategy-option'}


def _fetched(text, bases, full, left):
    """True when a git fetch, pull or remote add of the text reads another folder of this machine: what it brings is not here yet."""
    from crafty.lib.guard_basetools import split_shell_statements
    if not re.search(r'\b(?:fetch|pull|remote)\b', text):   # config remote.x.url too
        return False
    here = os.path.normcase(bases[0])
    for st in (x for s in split_shell_statements(text, 'Bash') for x in s if re.search(r'\bgit\b', x)):
        W = _words(_no_targets(st))
        k = next((i + 1 for i, x in enumerate(W) if re.search(r'(?:^|/)git(?:\.exe)?$', x)), len(W))
        given = [m.group(1) for x in W for m in [re.match(r'(?i)(?:remote\..+\.url=|url\.(?=.+\.insteadof=))(.+?)(?:\.insteadof=.*)?$', x)] if m]
        moves = []
        while k < len(W) and W[k][:1] == '-':
            moves += W[k + 1:k + 2] if W[k] == '-C' else []
            k += 2 if W[k] in ('-C', '-c', '--git-dir', '--work-tree', '--namespace') else 1
        verb, args = ''.join(W[k:k + 1]), W[k + 1:]
        ops = [x for i, x in enumerate(args) if x[:1] != '-' and not (i and (args[i - 1] in _FETCH_VALUE or verb == 'remote' and args[i - 1] in ('-t', '-m')))]
        if verb == 'remote':
            ops = ops[2:] if ops[:1] in (['add'], ['set-url']) else []
        elif verb == 'config':
            ops = [y for x, y in zip(ops, ops[1:]) if re.fullmatch(r'remote\..+\.url', x)]
        else:
            ops = ops[:None if '--multiple' in args else 1] if verb in ('fetch', 'pull') else []
        ops = [re.sub(r'^file://(?:/(?=[A-Za-z]:))?', '', x) for x in ops + given]
        if any(os.path.exists(d) and os.path.normcase(d) != here for x in ops[:8] for b in (_git_at(bases[:4], moves, full, left, text)[0] if moves else bases[:4]) for d in _places(x, b, full, left, text)[0]):
            return True
    return False


# ---- private reads: which files a command of the text would show
def _private_leaf(f, stores):
    """True for a path that may hold secrets by its name (_kit.private_files.by_name, the login store's names)."""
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


def _pieces(text, shell_globs, wide=False):
    """[(path-like piece, is a pattern)] of a text: each word as bash reads it and as typed, split where a program may split it (-f<file>, if=<file>, @<file>)."""
    from crafty.lib.guard_shell import bash_words
    seen, out = set(), []

    def put(w, live):
        for v in _glob_form(w) if live and re.search(r'[*?\[{]', w) else [w]:
            whole = ({v} if wide else set()) | set(re.split(r'[\s`;&|()<>{}]+|:[-=+]', v))   # the shell expands whole words: --include=*.json, if=* stay as typed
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
            put(w, live and (not quoted or bool(runs) or wide and bool(re.search(r'[*?\[{]', re.sub(_g('QUOTED_RX'), '', src)))))   # "$d"/*: its open part is a pattern
            if re.search(r'\s', w) and deep < 3 and w != t:
                todo.append((w, deep + 1, live and (not quoted or bool(runs or shell_globs and (deep == 0 or _PRIV_SHELL.search(t))))))
    for w in re.split(r'''[\s'"]+''', text):   # as typed: quotes no shell pairs (code, a heredoc)
        put(w, False)
    return out


def _cleared(text):
    """The names a text unsets or reads anew: any of them may be empty."""
    return {n for w in re.findall(r'\b(?:unset|read|mapfile|readarray|printf\s+-v)\b([^;&|\n]*)', text) for n in re.findall(r'\w+', w)}


def _with_vars(text, wide=False):
    """The text with the values its own assignments and this environment give its $NAMEs: one text per combination (16 at most)."""
    vals = {}
    for m in re.finditer(r'''(?<![\w$.-])\$?(\w+)(\+?)=("[^"\n]*"|'[^'\n]*'|[^\s;&|()]*)''', text):
        v, had = m.group(3).strip('\'"'), vals.setdefault(m.group(1), [])
        if wide and (v[-1:] == '$' and text[m.end():m.end() + 1] == '(' or '`' in v):
            rest = re.match(r'\((?:[^()]|\([^()]*\))*\)([^\s;&|()"\']*)', text[m.end():])
            v = '$_x' + (rest.group(1) if rest else '')   # x=$(..): a value no one knows here
        elif k := re.match(r'"?(?:\$\(|`)(git (?:merge-base|rev-parse)(?: [\w./@^~-]+)+)[)`]', text[m.start(3):]):   # a commit: judged as written in place
            q = m.group(3)[:1] == '"'   # what stands after it in the word stays (a folder under it)
            tail = re.match(r'[^"\n]*' if q else r'''[^\s;&|()"']*''', text[m.start(3) + k.end():]).group(0)
            v = f'$({k.group(1)}){tail}'
        had += [x + v for x in had[:16]] if m.group(2) else [v]
    for m in re.finditer(r'''(?m)(?:^|[;{(])[ \t]*\$(?:env:)?(\w+)(?:[ \t]+=[ \t]*|=[ \t]+)("[^"\n]*"|'[^'\n]*'|[^\s;&|()]+)''', text):   # ref-ok: a typed `$x = "v"`
        vals.setdefault(m.group(1), []).append(m.group(2).strip('\'"'))
    once = re.findall(r'''(?:^|[;&|\n])[ \t]*(\w+)=[^\s;&|()"'$`]*[ \t]+(?!\w+=)[^\s;&|#]''', text) + re.findall(r'\([ \t]*(\w+)=[^()]*\)', text)   # set for one command, or in a subshell
    empty = (_cleared(text) | set(once)) & set(vals) if wide else ()
    loops = {}   # r=sub; for r in conf; do git -C $r: the loop's values, as texts of their own so the 16 above keep their place
    for m in re.finditer(r'\bfor\s+(\w+)\s+in\s+([^;\n]*)[;\n]\s*do\b', text):
        n = r'\$\{?' + m.group(1) + r'\b'
        if m.group(1) in vals and re.search(r'(?:\b(?:git|cd|pushd)\b[^;&|\n]*|=["\']?)' + n + '|' + n + r'\}?["\']?/', text):
            loops.setdefault(m.group(1), []).extend('$_x' if re.search(r'[$`]', w) else w.strip('\'"') for w in m.group(2).split()[:16])
    sets = [{n: v + [''] * (n in gone) for n, v in vals.items()} for gone in ([(), empty] if empty else [()])]
    return list(dict.fromkeys(t for v in sets + ([{**vals, **loops}] if loops else []) for t in _combined(text, v)))


def _combined(text, vals):
    texts = [text]
    for _ in range(2):   # a value naming another variable
        for n in dict.fromkeys(re.findall(r'\$\{?(?:env:)?(\w+)', texts[0])):
            vs = vals.get(n) or [x.replace('\\', '/') for x in [os.environ.get(n) or ''] if n not in ('_', 'PWD', 'OLDPWD') and x and len(x) < 260 and os.pathsep not in x]
            if vs:
                texts = [re.sub(r'\$(?:env:)?' + n + r'(?!\w)|\$\{(?:env:)?' + n + r'\}', lambda m, v=v: m.group(0) if _assigned(m) else v, t) for t in texts for v in dict.fromkeys(vs)][:16]
    return texts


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
    left_out = [x for x in W if re.match(r':(?:[!^]|\(exclude\))', x)] if leaf == 'git' and not re.search(r'(?i)literal[-_]pathspecs', text) else []   # git never reads them, whatever program its output goes to
    if not re.fullmatch(r'[\w\[.-]+', leaf) or any(_first(x) not in _PRIV_FILTER for x in st[i + 1:]):
        return left_out or None
    if re.search(r'(?<![<=\->])>(?![&(]|\s*/dev/null)', re.sub(_g('QUOTED_RX'), '', st[i])) and _runs(text) and any(re.search(r'[*?]', q) or _private_leaf(q, ()) for x in _words(_no_targets(st[i]))[1:] for q in re.split(r'''[\s'"()|;&<>]+|\\n''', x)):
        return None   # its words land in a file another program reads or runs
    if leaf in ('tee', 'rm', 'cp', 'touch', 'remove-item') and _PRIV_GITSHOW.search(text):
        return None   # a tracked file's change would be shown
    if leaf in _PRIV_FREE - ({'tee'} if '<' in st[i] else set()) or leaf == 'find':
        ok = W[1:]
    elif leaf == 'cp' and len(W) > 2 and all(re.fullmatch(r'-[nfpav]+', x) for x in W[1:] if x[:1] == '-'):
        ops = [x for x in W[1:] if x[:1] != '-']
        alone = not re.search(r'[;&|\n]', re.sub(r'^\s*cd\s+[\w./:~-]+\s*&&', '', text).strip())
        if alone and len(ops) == 2 and private_files.by_name(ops[1]) == 'holder' and '$' not in ops[1] and not os.path.isdir(ops[1]):
            return ops   # .env to another .env, nothing after it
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


def _tree_private(roots, names, stores, left, deep=True, hidden=True, out=(), skip=None, wide=False, follow=True):
    """The first private file under the roots whose name fits one of the patterns ('' none; a tree over the node cap: its folder).
    wide: links are followed (follow False: only the folder it is given), their targets' names count, an ignored folder given to rg is read."""
    import fnmatch
    rooted_out = {}
    code, seen = names and all(_PRIV_CODE_GLOB.search(n) and not n.startswith('.') for n in names), set()
    for r in roots:
        for d, subs, files in os.walk(r, followlinks=wide):
            real = os.path.realpath(d) if wide else d   # a link to ~/.kube: its target's name counts too
            key = (real, wide and bool(private_files.by_name(os.path.join(d, 'x'))))   # .kube -> kube: seen as kube is not seen as .kube
            if wide and key in seen:   # a link back up, or a folder named twice
                subs[:] = []
                continue
            seen.add(key)
            if wide and not follow:
                subs[:] = [s for s in subs if not (os.path.islink(os.path.join(d, s)) or getattr(os.path, 'isjunction', lambda p: False)(os.path.join(d, s)))]
            subs[:] = [s for s in subs if deep and s not in ('.git', 'node_modules') and (hidden or s[0] != '.')]
            left[0] -= len(files) + len(subs)
            if left[0] < 0 and code:   # only an x.local.md could hide here
                left[0] = 0
                return ''
            if left[0] < 0:
                return f'a private file under {r} (too many files to check: name a smaller folder)'
            for n in files:
                if (hidden or n[0] != '.') and (not names or any(fnmatch.fnmatch(n.lower(), g.lower()) for g in names)) and not any(fnmatch.fnmatch(n, g) for g in out):
                    f = os.path.join(d, n)
                    if any(_private_leaf(x, stores) and _holds(x, stores) for x in ({f, os.path.join(real, n), os.path.realpath(f) if os.path.islink(f) else f} if wide else [f])) and not (skip and (not wide or os.path.normcase(real) == os.path.normcase(os.path.normpath(os.path.join(os.path.realpath(r), os.path.relpath(d, r)))) and not (rooted_out[r] if r in rooted_out else rooted_out.setdefault(r, skip(os.path.join(os.path.realpath(r), '.'))))) and skip(f)):   # its target's repo ignores nothing here; rg reads an ignored folder it is given
                        return f.replace('\\', '/')
    return ''


_MAY_VANISH = re.compile(r'''("(?:[^"\\]|\\.)*"|'[^']*'|\\.)|\$\((?:[^()]|\([^()]*\))*(?:\)|$)|`[^`]*(?:`|$)|\$\(.*|\$\{[^{}]*\}|\$(?:\w+|[@*!]|(?=\s|$))''')


def _no_folder(part, text):
    """True when a search's unquoted $(..), `..` or $x may be empty and leave it no folder: it then reads the one it runs in."""
    item = r'''"[^"$`\n]*"|'[^'\n]*'|[^\s;"'$`]+'''
    loops = {m.group(1) for m in re.finditer(r'(?:^|[;&|(\n]|\bdo\b|\bthen\b)\s*for\s+(\w+)\s+in((?:[ \t]+(?:' + item + r'))+)[ \t]*[;\n]', text)
             if all(w.strip('"\' \t') for w in re.findall(item, m.group(2))) and not re.search(r'\$\{?' + m.group(1) + r'\b', text[:m.start()])}
    loops -= set(re.findall(r'\b(\w+)\+?=', text)) | _cleared(text)   # never empty
    marked = _MAY_VANISH.sub(lambda m: m.group(1) or ('x' if m.group(0).strip('${}') in loops else '\x01'), part)
    if '\x01' not in marked:
        return False
    W, n = [w for w in _words(re.sub(r'\d*[<>]+&?\s*\S*', ' ', marked)) if w.strip('\x01')], 0
    W[0] = re.sub(r'(?i)\.exe$', '', W[0])
    if W[0].lower() == 'git' and 'ls-files' in W:
        W = W[W.index('ls-files'):]
    if W[0].lower() == 'find':   # its folders end at the first test
        W = W[:next((k for k, w in enumerate(W) if k and w[:1] == '-' and w not in ('-H', '-L', '-P')), len(W))]
    valued = r'-\w*[ABCMmdtTgefjE]|--[\w-]+' if W[0].lower() == 'rg' else r'-\w*[ABCDmdtTgef]|--[\w-]+'
    for k, w in enumerate(W[1:]):
        n += w[:1] != '-' and bool(w.strip('\x01')) and not (k and re.fullmatch(valued, W[k]))   # an option's value is no folder
    pattern = re.match(r'(?i)(?:[ref]?grep|rg|ag|ack|fd)$', W[0]) and not any(re.match(r'-(?!-)\w*[ef]|--(?:reg|fil)', w) for w in W[1:])
    return n < (2 if pattern else 1)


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
    crafty.py env show / set / drop (masked output). Only in a call that starts a statement, outside quotes and heredocs, with nothing renamed."""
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


# the line makes or drops a grep / rg of its own, or hands a text to another shell (a here-doc, a pipe into bash): the functions skip_private
# adds would not be the ones that run
_PRIV_MORE = re.compile(r'\bos\.(?:system|popen)\b|\bsubprocess\b|\bchild_process\b|\bsource\s|(?:^|[;&|(\n])\s*\.{1,2}[\s/]|\bkit_(?:git|grep|rg)\b|\bunset\b|\beval\b')
_PRIV_OWN = re.compile(r'<<|\|\s*(?:[\w./-]*/)?(?:ba|z|da)?sh\b|\bfunction\s+(?:[ef]?grep|rg|git)\b|(?<![\w./-])(?:[ef]?grep|rg|git)\s*\(\s*\)|\b(?:unset|alias|declare|typeset)\b[^;\n|&]*\b(?:[ef]?grep|rg|git)\b')


def _own(raw):
    """True = skip_private's functions might not be the ones that run. A word inside a search's own arguments is what is searched for, no command."""
    def fed(line, m, body, rest):   # lines no shell reads and that name no search: a program's own text
        return line if _PRIV_SHELL.search(line) or _PRIV_OWN.search(line[:m.start()] + line[m.end():]) or re.search(r'(?<![\w-])(?:[ef]?grep|rg)(?![\w-])', body) else line[:m.start()] + line[m.end():]
    return _PRIV_OWN.search(_docs(raw, fed)) or _PRIV_MORE.search(re.sub(r'(?:^|(?<=[;&|\n]))\s*(?:[ef]?grep|rg)\s+(?![\s=])[^;&|\n$`<>()]*', ' ', raw))


def _skippable(part, m, roots):
    """'grep' / 'rg' when this search can run with the private files left out: the command word itself (a shell function reaches it), follows no link,
    starts in no key folder."""
    name = re.match(r'(?:[ef]?grep|rg)\b', m.group(0))
    if not name or not re.search(r'(?:^|[;&|\n({!]|\b(?:do|then|else|if|while)\s)\s*(?:\w+=[^\s;&|]*\s+)*$', part[:m.start()]):
        return ''
    name = 'rg' if name.group(0) == 'rg' else 'grep'
    if re.search(r'\s(?:-(?!-)\w*' + ('L' if name == 'rg' else 'R') + r'|--follow|--deref)', m.group(0)) \
            or any(private_files.FOLDER.search(r.replace('\\', '/').rstrip('/') + '/x') for r in roots):
        return ''
    return name


def skip_private(names):
    """The line(s) before a command that make grep / rg shell functions that add, after the caller's own options (the last glob wins), the leave-out of every private file."""
    stores = [re.split(r'[\\/]', p.rstrip('\\/'))[-1] for p in secret_paths()]
    ci = lambda g: ''.join(f'[{c.lower()}{c.upper()}]' if c.isalpha() else f'[{c}]' if c in '[]?' else c for c in g)
    pat = lambda g: re.sub(r'[^\w.*/-]', r'\\\g<0>', g.lower())   # a case pattern: * stays
    keys = '|'.join(f'*/{pat(d)}/*' for d in [*private_files.SKIP_FOLDERS, *stores])
    held = '|'.join(pat(g) for g in [*private_files.SKIP_NAMES, *stores])
    # what no leave-out reaches is looked at as it runs: a start folder under a key folder (a link, a $var), a file the search is handed
    # the first word without a dash is the pattern, not a file, unless -e / -f / -- says otherwise
    look = ('p=1; for x in "$@"; do case "$x" in --|-[ef]*|-[!-]*[ef]*|--[rf]*) p=;; esac; done; '
            'for x in "$@"; do case "$p:$x" in 1:-*) ;; 1:*) p=; continue;; esac; [ -e "$x" ] && e+=("$x"); done; while IFS= read -r x; do y=${x,,}; b=; case "$y/" in ' + keys + ') b=1;; esac; '
            'if [ -f "$x" ]; then case "${y##*/}" in ' + held + ') b=1;; esac; fi; '
            '[ "$b" ] && { echo "kit guard: not searched, $x is left out of searches (it may hold secrets, rule private-file): search without it" >&2; return 2; }; '
            'done < <(command realpath -- . "${e[@]}" 2>/dev/null); [ "$y" ] || { echo "kit guard: realpath did not run: not searched" >&2; return 2; }; ')
    out = []
    if 'git' in names:   # git grep: the leave-outs are paths of the repo it runs in, any commit; the first twice as below
        skip = ' '.join(f"':(top,exclude,icase,glob)**/{g}'" for g in [private_files.SKIP_NAMES[0], *private_files.SKIP_NAMES, *stores, *(f'{d}/**' for d in [*private_files.SKIP_FOLDERS, *stores])])
        out.append('declare -F git >/dev/null && eval "kit_$(declare -f git)" || function kit_git { command git "$@"; }; '
                   f'function git {{ local g=() q=() p= v= b= x y k=({skip}); for x in "$@"; do if [ "$v" ]; then v=; else case "$x" in -C|-c|--git-dir|--work-tree|--namespace|--config-env|--attr-source) v=1;; '
                   '--lit*|--nog*) b=1;; -*) ;; grep) v=grep; break;; *) break;; esac; fi; g+=("$x"); done; [ "$v" = grep ] || { kit_git "$@"; return; }; '
                   'y=$(kit_git "${g[@]}" rev-parse --show-toplevel 2>/dev/null); [ "$y" ] || b=1; for x in "$y" "$@"; do y=${x,,}; case "/${y//:///}/" in ' + keys + ') b=1;; esac; done; '
                   'p=1 q=(); for x in "${@:${#g[@]}+2}"; do case "$x" in -[ef]*|-[!-]*[ef]*) p=;; esac; done; '
                   'for x in "${@:${#g[@]}+2}"; do case "$p:$x" in *:-*) ;; 1:*) p=;; *) q+=("$x" "$x^{}");; esac; done; '
                   'while IFS= read -r x; do case "$x" in blob|tree) b=1;; esac; done < <(printf "%s\\n" "${q[@]}" | kit_git "${g[@]}" cat-file --batch-check="%(objecttype)" 2>/dev/null); '   # a blob or tree id has no path a leave-out matches
                   '[ "$b" ] && { echo "kit guard: git grep did not run: a file or tree id (name commits, folders after --), a folder that is no repo or that may hold secrets, or a pathspec option (rule private-file): name the repo with -C" >&2; return 2; }; '
                   '(unset GIT_LITERAL_PATHSPECS GIT_GLOB_PATHSPECS GIT_NOGLOB_PATHSPECS GIT_ICASE_PATHSPECS; kit_git "$@" "${k[@]}"); }; ')
    for name in sorted({*names} - {'git'}):
        if name == 'rg':
            flags = [f'--iglob=!{g}' for g in [*private_files.SKIP_NAMES, *stores]] + [f'--iglob=!**/{d}/**' for d in [*private_files.SKIP_FOLDERS, *stores]]
        else:
            flags = [f'--exclude={ci(g)}' for g in [*private_files.SKIP_NAMES, *stores]] + [f'--exclude-dir={ci(d)}' for d in [*private_files.SKIP_FOLDERS, *stores]]
        # the first twice: an option left open at the end of the line takes one as its value
        skip = ' '.join("'" + f.replace("'", "'\\''") + "'" for f in [flags[0], *flags])
        # the shell's own function of that name stays the one that runs (an agent shell's rg is one, with no rg binary on PATH)
        out.append(f'declare -F {name} >/dev/null && eval "kit_$(declare -f {name})" || function kit_{name} {{ command {name} "$@"; }}; '
                   f'function {name} {{ local a=() s= k=({skip}) e=() x y= b p; ' + look + f'for x in "$@"; do [ "$x" = -- ] && [ -z "$s" ] && a+=("${{k[@]}}") s=1; a+=("$x"); done; '
                   f'[ "$s" ] || a+=("${{k[@]}}"); (unset POSIXLY_CORRECT; kit_{name} "${{a[@]}}"); }}; ')
    # egrep / fgrep are grep under another word
    if 'grep' in names:
        out.append('function egrep { grep -E "$@"; }; function fgrep { grep -F "$@"; }; ')
    return ''.join(out)


def private_read(raw, cwd, wide=False, skips=None):
    """The private file a command could print (its path), '' when none: every word of every stage, redirect and quoted script.
    wide: the stricter look (links, words that may be empty or unknown, git's own lists); it only adds to the plain one (private_command)."""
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
    texts = list(dict.fromkeys(re.sub(r'\$\{\w+(?:%|#|/)[^{}\n]*\}', '$_x', t) for x in both for t in _with_vars(x.replace('$"', '"'), wide)))   # ${x%%:*}: a value no one knows here
    for t in texts:
        if hit := _private_in(t, os.path.abspath(cwd), stores, left, mixed, 5000 // len(texts), wide, skips):
            return hit
    return ''


_PARENT = re.compile(r'(?<![\w.])\.\.(?![\w.])|\$\w+\.\.(?=[/\\\s\x22\x27;&|)]|$)')   # two dots as a path part ($d../x too), not main..HEAD, $base...HEAD


# commands that only read, start no other program and run in the folder the shell is in; the git verbs of that kind
_LOOKS = frozenset('cd grep egrep fgrep rg git ls cat head tail sort uniq wc cut tr echo printf true false test [ [[ ]] sed find date pwd basename dirname diff stat file jq column comm nl tac sleep read done fi :'.split())
_GIT_LOOKS = frozenset('log show grep diff status branch rev-parse ls-files ls-tree merge-base for-each-ref rev-list describe tag blame cat-file shortlog name-rev reflog'.split())
_SED_LOOKS = re.compile(r"""\bsed\s+(?:-[nEr]+\s+)*(?:(['"]?)(?:\d+(?:,(?:\d+|\$))?p;?\s*)+\1|(['"])s([/|#,])(?:(?!\3)[^'"\\$`\n]|\\.)*\3(?:(?!\3)[^'"\\$`\n]|\\.)*\3[gI0-9]*\2)(?=[\s;|)]|$)""")   # its e runs a program


def _only_looks(text, holds):
    """True when every command of the text is one of _LOOKS in plain words. Asked instead of a list of the ways into another folder, which three reviews found too short."""
    if re.search(r"\$'|<<|`", text) or len(re.findall(r'\bsed\b', text)) != len(_SED_LOOKS.findall(text)):
        return False
    bad = []

    def quoted(m):   # left to right, as the shell reads them: \x, "..", '..'
        if m[0][0] == '\\':
            return '_e_'
        bad.extend(x for x in ('$(', '@P}') if x in m[0])
        return '-_q_' if m[0][1:2] == '-' else '_q_'
    bare = re.sub(r"""(?s)\\.|"(?:[^"\\]|\\.)*"|'[^']*'""", quoted, text)
    bare = re.sub(r'\d?[<>]&[\d-]*|&>>?', ' > ', bare)
    if bad or re.search(r"""["'\\]|\$\{[^}]*@|\$\(\s*(?:printf|echo)\b|(?<!\S)\{(?=\S)|(?:^|\s)#|(?<!&)&(?!&)""", bare):
        return False
    for seg in re.split(r'&&|\|\|?|[;\n()]|(?<!\S)[{}!](?!\S)', bare):
        w = re.sub(r'\$$', '', seg).split()
        while w and w[0] in ('if', 'then', 'else', 'elif', 'do', 'while', 'until', 'time'):
            w.pop(0)
        if w[:1] == ['for'] and w[2:3] == ['in']:
            continue
        if w[:1] == ['timeout'] and re.fullmatch(r'\d+[smh]?', ''.join(w[1:2])):
            w = w[2:]
        if w and re.fullmatch(r'(?:[a-z_]\w*|[A-Z]\w?)=\S*', w[0]) and len(w) == 1 or not w:
            continue
        if w[0] not in _LOOKS or w[0] not in ('grep', 'egrep', 'fgrep') and any(re.match(r'-[^=]*_[qe]_', x) for x in w):
            return False
        if w[0] == 'find' and any(re.match(r'-(?:exec|ok)', x) or x[:1] in '$_' for x in w[2:] if x != '_q_' and not x.startswith('_e_')) \
                or w[0] in ('rg', 'sort') and any(re.match(r'--(?:pre|host|comp)|\$', x) for x in w[1:]):
            return False
        if w[0] == 'sed' and any(x[:1] in '-$' and not re.fullmatch(r'-[nErsz]+', x) for x in w[1:]) \
                or w[0] in ('test', '[', '[[', 'printf') and any(re.fullmatch(r'-(?:v|eq|ne|lt|le|gt|ge)', x) for x in w[1:]):
            return False
        if w[0] == 'git':
            i = 1
            while i < len(w) and w[i][:1] == '-':
                if w[i] == '-C' and re.fullmatch(r'(?:[A-Za-z]:)?/[\w./:+-]*', ''.join(w[i + 1:i + 2])) and not holds(w[i + 1]):
                    i += 1
                elif w[i] != '--no-pager':
                    return False
                i += 1
            if ''.join(w[i:i + 1]) not in _GIT_LOOKS or any(re.match(r'-O|--(?:open|ext|textconv|output)', x) for x in w[i:]):
                return False
    return True


def _stays_out(text, cwd, bases, full, left):
    """True when no command of the text, run after a cd to another folder, goes back to cwd. One cd, no '..', no env -C: as ever. More: every command only looks
    (_only_looks), and each later cd names in plain words a folder that is here and neither is cwd nor holds it."""
    moves = list(re.finditer(_PRIV_CD + r"""(?:[ \t]+("[^"$`\n]+"|'[^'$`\n]+'|[^\s;&|()"'$`*?\[{~\\-][^\s;&|()"'$`*?\[{\\]*)(?=\s*(?:[;&|)\n]|$)))?""", text, re.I))
    if not moves and '..' not in text and not re.search(r'(?i)\bpopd\b|\bpop-location\b|(?<![\w.=-])(?:(?<!venv )(?<!virtualenv )(?<!run -n )(?<!run )(?<!set )(?<!--rm )(?<!vercel )(?<!\.py )(?<!use )|(?=env["\']?(?:\s+[^\s;&|]+){0,40}?\s+["\'\\]*(?:-(?-i:[A-Za-z0-9]*[CS])|--[cs])))env(?:\.exe)?["\']?(?:\s+(?:-|-[i0v]+|-u\s*\w+|--unset[=\s]\w+|--ignore-environment)(?=\s))*\s+(?!(?:-|-[i0v]+|-u\s*\w+|--unset[=\s]\w+|--ignore-environment)(?:\s|$))["\'\\]*-', text):
        return True
    if any(_PARENT.search(w) and re.search(r'[$`*?\[{\\~)]', w) for w in text.split()) or re.search(r'(?i)\bpopd\b|\bpop-location\b|\bOLDPWD\b|\bCDPATH\b|~[-+]', text) or len(moves) > 8:
        return False
    home = os.path.normcase(os.path.abspath(cwd)) + os.sep
    holds = lambda p: home.startswith(os.path.normcase(os.path.abspath(p)).rstrip(os.sep) + os.sep)
    if not _only_looks(text, lambda p: holds(full(p, cwd))):
        return False
    for w in {x for t in (text, re.sub(r"""["'\\]""", '', text)) for x in re.split(r"""[\s;&|()"'=<>,{}]+""", t) if '..' in x or re.match(r'(?:[A-Za-z]:)?/\w', x)}:   # the session's folder, or one that holds it, as a path
        if any(holds(full(w, b)) for b in bases if b != cwd):
            return False
    for m in moves:
        found, unknown = _places(m.group(1).strip('"\''), cwd, full, left, text) if m.group(1) else ([], True)
        near = [d for b in bases for d in _places(m.group(1).strip('"\''), b, full, left, text)[0]] if m.group(1) else []
        if unknown or not any(map(os.path.isdir, near)) or any(map(holds, found + near)):
            return False
    return True


def _heads(text):
    """The text with each quoted string that holds a separator blanked (one that runs commands stays), then the quotes dropped: where a command starts."""
    out = re.sub(r"""(?s)"((?:\\.|[^"\\])*)"|'([^']*)'""", lambda m: m[0] if re.search(r'\$\(|`', m[0]) or not re.search(r'[\s;&|(=]', m[0]) else ' _ ', text)
    return re.sub(r"""["'\\]""", '', out)


def _private_in(text, cwd, stores, left, mixed, most, wide, skips=None):
    drive, rooted = _g('drive_path'), _g('is_rooted')
    docs = []

    def program(line, m, body, rest):   # a program on stdin: its words count, its * is no pattern
        if _PRIV_SHELL.search(line) or not m.group(1) and re.search(r'\$\(|`', body):
            return f'{line}\n{body}\n{m.group(2)}'
        to = re.search(r"""(?<![<\d])>\s*["']?([\w./~-]+)""", line)
        if to and re.search(rf"""(?:(?<![\w.-])(?:(?:ba|z|da)?sh|source|\.)[ \t]+(?:-\S+[ \t]+)*["']?(?:\./)?|(?<![\w.-])\./){re.escape(to.group(1).removeprefix('./'))}(?![\w.-])""", rest()):
            return f'{line}\n{body}\n{m.group(2)}'
        docs.append(body)
        return _no_targets(line) if re.match(r'\s*(?:cat|tee)\b[^;&|`$]*$', line) else line
    text = _docs(text, program)
    if (m := re.search(r'''\bgit\b[^;&|\n]*\s(?:show|cat-file|diff|log)\b[^;&|\n]*?\s["']?[^\s:"']*:([^\s"';&|]+)''', text)) and '!' not in m.group(0) and _private_leaf(m.group(1), stores):
        return m.group(1)
    shell, whole = bool(_PRIV_SHELL.search(text)), '\n'.join([text, *docs])   # a regex's \.env is no /.env
    body = [(p, False) for p, _ in _pieces('\n'.join(docs), False)] if docs else []
    every = _pieces(text, shell, wide) + body
    opened = _open_text(text, mixed)
    words = every if opened == text else _pieces(opened, shell, wide) + body
    under = _UNKNOWN_DIR.sub('$_x', opened) if wide else opened
    if under != opened:
        words = words + [x for x in _pieces(under, shell, wide) if x[1]]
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
    parents = [(os.path.dirname(p), False) for p, pat in every if '/' in p and not pat and '$' not in p] if wide and (re.search(r'\bdirname\b|\$_x', text) or under != opened) else []
    for p, pat in every + parents if cwd else ():
        p = p.split('$')[0].rpartition('/')[0] if '$' in p else p
        if len(bases) < 16 and p not in ('', '.', '/', '\\', './') and not host(p):   # a lone \\ is no drive root
            for b in bases[:]:
                for d in ((_expand(full(p, b), left, False) or [])[:16] if pat and re.search(_PRIV_CD, text, re.I) else [full(p, b)]):
                    if os.path.isdir(d) and (d := os.path.abspath(d)) not in bases:
                        bases.append(d)
    if (m := re.match(_PRIV_AGENT + r'''\s*cd\s+("[^"$`]+"|[^\s;&|"'$`]+)\s*(?:&&|;|\n)''', text)) and os.path.isdir(d := full(m.group(1).strip('"'), cwd)) and os.path.normcase(_bash_place(m.group(1).strip('"'), cwd)) == os.path.normcase(os.path.abspath(d)) and _stays_out(text[m.end():], cwd, bases, full, left):
        bases = [os.path.abspath(d)] + [b for b in bases if b not in (cwd, os.path.abspath(d))]   # a leading cd to a folder that is here: the session's own folder is left
    lost = re.search(r'''(?:(?<![\w%])(?:cd|pushd|chdir|sl|set-location|push-location)|\s-C|--directory|--chdir)[\s=]+["']?(?:[^\s;&|"']*[$`%]|-(?=[\s;&|]|$))''', text, re.I) or not cwd or len(bases) >= 16   # the folder is not known: a private name is enough

    bare, extra = _bare(text), []
    at, odd = _cd_folders(bare, cwd or os.getcwd(), bases[0], full, left, extra)
    skip = [os.path.normcase(os.path.abspath(tempfile.gettempdir())), *map(os.path.normcase, bases)]   # not /tmp itself: too large to search, everyone's scratch; arch-ok: where Git Bash's own /tmp is
    bases += [d for d in dict.fromkeys(extra) if cwd and os.path.isdir(d) and os.path.normcase(d) not in skip]

    words = words + [(v + p[1:], pat) for p, pat in words if p[:2] == '~/' for v in _given(bare).get('HOME', [])]   # HOME=x; cat ~/.env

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
            if wide and '$' in p:   # an unknown folder: any the text names, in a loop over a pattern any one level down (for d in */; do cat $d*)
                tail, each = re.sub(r'^\$(?:\{[^{}/]*\}|\w*)', '', p[p.rindex('$'):]), re.search(r'\bfor\s+\w+\s+in\b[^;\n]*[*?]|\bread\b', text)
                p = f'*/{tail.lstrip("/")}' if each and tail else tail[1:] if tail[:1] == '/' else p
            if not p or '$' in p or host(p):
                continue
            if '**' in p and 'globstar' in text:
                return f'a private file {p} may match (a ** pattern is not checked: name the folder)'
            for b in bases:
                hits = _expand(full(p, b), left, bool(re.search(r'dotglob|\{\}', text)))
                if hits is None and p.startswith(('--include=', '--exclude=')):
                    continue   # a name filter, never a file: the tree look covers what it picks
                if hits is None:
                    return f'a private file {p} may match (too many files to check: name a smaller folder)'
                if hit := next((h for h in hits if real(h)), ''):
                    return hit.replace('\\', '/')
            continue
        named = _private_leaf(p, stores)
        if named and (re.search(r'\$[\w{(@*?!#-]', p) or re.search(r'(?:^|[;&|\n])\s*(?:mv|ln|rsync|tar|cp)\s', text) and not os.path.exists(full(p, bases[0])) or '%' in p or lost or host(p) or os.name == 'nt' and p in whole and re.match(r'/(?![A-Za-z](/|$))', p)) and re.search(r'\.\w|environ$', p.rsplit('/', 1)[-1]):
            return p   # an unknown folder, a Git Bash root
        if (cwd or named) and (hit := next((f for b in [*bases, *extra] if real(f := full(p, b))), '')):   # a name in full: a folder too large to search is looked at too
            return hit.replace('\\', '/')
    def files_only(w):
        """True for a word that names files alone: one file, or a * ? pattern whose every match is one."""
        at = {full(w, b) for b in bases}
        if len(at) != 1 or re.search('dotglob|GLOBIGNORE', text) or '**' in w or '{' in w or '[' in w:
            return False
        hits = _expand(*at, left, False) if re.search(r'[*?]', w) else list(at)
        return bool(hits) and all(os.path.isfile(h) for h in hits)

    def folders(part):
        part = re.sub(r'''("(?:[^"\\]|\\.)*"|'[^']*'|\\.)|\s#.*''', lambda m: m.group(1) or '', _no_targets(part))   # the file of 2>/dev/null and a comment's word are no folder it names
        src, free = _words(part, True), _grep_pattern(_words(part)) if re.match(r'(?i)[ef]?grep$|rg$|ag$|ack$', _first(part)) else []
        before, typed = len(src), part
        for w in src[1:]:
            if (v := (_words(w) or [''])[0]) in free and len(src) > 2:
                free.remove(v)
                src.remove(w)
        cut = len(src) < before   # its pattern is out: one word left is its file
        if re.match(r'(?i)(?:cp|scp|rsync|robocopy|copy-item)$', _first(part)) and len(src) > 2:
            src = [w for w in src if w[:1] != '-'][:-1]   # its last word is written
        own = wide and (not re.match(r'(?i)[ef]?grep\b', part) or any(re.match(r'-(?!-)\w*[rRd]|--(?:rec|deref|di)', w) for w in _words(_MAY_VANISH.sub(lambda m: m.group(1) or 'x', part))[1:]))   # not the -r of its $(grep -r ..): with no file it reads stdin
        gone, odd, part = own and _no_folder(part, text), own and any('$' in w or '`' in w for w in src[1:]), ' '.join(src)
        ps = [x for x in _pieces(part, True) if '$' not in x[0] and not host(x[0]) and (x[0].strip('/\\') or x[0] == '/' and '/' in _words(part))]
        dirs = [os.path.abspath(d) for p, pat in ps for b in bases for d in ((_expand(full(p, b), left, False) or []) if pat else [full(p, b)]) if os.path.isdir(d)]
        named = [w for w in _words(part)[1:] if not _GREP_PLAIN.fullmatch(w)]
        if cut and not re.search(r'[<$`]', typed) and not re.search(r'\b(?:xargs|parallel)\b|\$\{?[@*]|\[[@*]\]', text) and not gone and not lost and named and all(files_only(w) for w in named):
            return []   # grep -rn <pattern> <files>: it walks no folder; after a cd the name may be a folder there
        return list(dict.fromkeys(dirs + bases if gone else dirs + (bases if _HERE.search(text) else bases[1:]) if odd and dirs else dirs or ([] if len([w for w in _words(part)[1:] if w[:1] != '-']) > 1 else bases)))   # a folder that is not here (a remote host's)
    scripts = [text] + ([m.group(0)[1:-1] for m in re.finditer(_g('QUOTED_RX'), text)] if shell else []) + [x for x in re.findall(r'\$\(([^()]*)\)', text) if wide and re.search(r'^\s*(?:[ef]?grep|rg)\b.*[$`]', x)]
    plainly = lambda q: 'x' if re.search(r'[\s;&|]', q.group(0)) else q.group(0)
    openly = lambda q: '"$_x"' if re.match(r'"[^"]*(?:\$\(|`)', q.group(0)) and 'show-toplevel' not in q.group(0) and not re.search(r'[;&|\n]', q.group(0)) else 'x' if re.search(r'[;&|\n]', q.group(0)) or re.search(r'\s', q.group(0)) and not any(os.path.isdir(full(q.group(0)[1:-1], b)) for b in bases) else q.group(0)   # an open word stays one, a folder with a blank counts
    for depth, part in enumerate(re.sub(_g('QUOTED_RX'), openly if wide else plainly, s) for s in scripts):
        for m in _PRIV_TREE.finditer(part):
            names = [x for w in re.findall(r'''--include[= ]["']?([^\s"']+)|\s(?:-g|--i?glob)[= ]*["']?([^\s"'!]+)''', m.group(0)) for x in _glob_form((w[0] or w[1]).replace('\\', ''))]
            names = [x.rstrip('/').rsplit('/', 1)[-1] for x in names]   # -g '**/.env' picks .env files
            pattern = r'''\s(?:-(?!-)\w*[ef]\s*|--(?:regexp|file)[= ]\s*)(?:"[^"]*"|'[^']*'|\S+)'''
            if re.match(r'(?i)(?:rg|ag|ack)\b', m.group(0)) and re.search(r'(?<!\|)\|\s*$', part[:m.start()]) \
                    and len([w for w in _words(re.sub(pattern, ' ', m.group(0)))[1:] if w[:1] != '-']) < (1 if re.search(pattern, m.group(0)) else 2):
                continue   # a pattern alone: it reads the pipe
            searched = re.match(r'(?i)(?:rg|ag|ack)\b', m.group(0)) and not re.search(r'\s(?:-(?!-)\w*[u.]|--hidden|--no-ignore|--unrestricted|(?:-g|--i?glob)[= ]*["\']?[^\s"\'!])', m.group(0))   # a -g that names files, hidden and ignored files stay out
            roots = folders(m.group(0))
            if hit := _tree_private(roots, names, stores, left, hidden=not searched, out=re.findall(r'''--exclude[= ]["']?([^\s"']+)''', m.group(0)), skip=_ignored if searched else None, wide=wide,
                                      follow=not re.match(r'(?i)(?:rg|[ef]?grep)\b', m.group(0)) or bool(re.search(r'\s(?:-(?!-)\w*' + ('L' if m.group(0)[:2].lower() == 'rg' else 'R') + r'|--follow|--deref)', m.group(0)))):
                if skips is None or depth or not (name := _skippable(part, m, roots)):
                    return hit
                skips.add(name)
        lists = list(re.finditer(r'(?<![\w./-])(?:find|fd|ls|gci|get-childitem|git\s+ls-files)\b[^;|\n)]*', part, re.I))
        ends = [m.end() for m in _PRIV_FLOW.finditer(part) if (m.group(1) or m.group(2) or '?').lower() not in _PRIV_FREE]
        for m in dict.fromkeys(x for e in ends for x in [*[y for y in lists if y.start() < e][-1:], *[y for y in lists if part[:y.start()].rstrip()[-1:] in ('(', '`')]] or lists[:1]):
            names = [x for w in re.findall(r'''(?<!-not )(?<!! )-i?name\s+["']?([^\s"']+)''', m.group(0)) for x in _glob_form(w.replace('\\', ''))]
            if re.search(r'\s-o\s', m.group(0)) and len(names) < 2:
                names = []   # find x -name a -o -type f
            if wide and not re.search(r'\s-(?:exec|ok|fprint|fls)|(?<!2)>(?!\s*/dev/null|&)', m.group(0)) and (re.match(r'\|\s*wc\b', part[m.end():]) or part[m.end():m.end() + 1] == ')' and re.search(r'\[\s+-[nz]\s+"?\$\($', part[:m.start()])):
                continue   # only counted, or tested for any: the plain look has judged it
            ls = m.group(0).lower().startswith(('ls', 'g')) and not m.group(0).startswith('git')
            if hit := _tree_private(folders(re.split(r'\s-(?:exec|ok|i?name|type)', m.group(0))[0]), names, stores, left, not ls or bool(re.search(r'\s-(\w*R|r)', m.group(0))), not ls or bool(re.search(r'(?i)\s-(\w*a|force)', m.group(0))), wide=wide):
                return hit
    if wide and (hit := _git_names(bare, at, full, stores, left)):
        return hit
    plain = lambda s: re.sub(r'\\(["\\$])', r'\1', s)
    nested = [plain(s) for s in scripts[1:]]
    for _ in range(3):   # bash -c in bash -c
        scripts += nested
        nested = [plain(m.group(0)[1:-1]) for s in nested[:40] for m in re.finditer(_g('QUOTED_RX'), s)]
    typed = not shell and not re.search(r'(?s)(?i:\bgit\.exe)|\b(?!git\b)(?i:git)\b.*\bgrep\b', re.sub(r'''["'\\]''', '', text)) and not re.search(r'(?:^|[;&|(\n{!=]|\bxargs\b[^;&|\n]*\s)\s*(?!git\b)(?i:git)\b', _heads(text)) and not any(re.search(r"'[^']*`[^']*\bgit\b[^']*'", t) for t in (text, re.sub(r'["\\]', '', text))) and not re.search(r'\bgit\b', re.sub(r"""["'\\]""", '', ''.join(re.findall(r'(?s)\\`(.*)\\`', text))))   # git is the word a shell function reaches; not from the backticks of a quoted program
    if any(_fetched(s, at, full, left) for s in dict.fromkeys([bare, *(_bare(s) for s in scripts[1:41])])):
        odd = 'a private file a fetched commit may hold (fetch in a call of its own, then search)'
    for s in dict.fromkeys([*scripts, *re.findall(r'\$\(([^()]*)\)|`([^`]*)`', text)]):
        s = _bare(s if isinstance(s, str) else ''.join(s))
        for x in (s, _git_fed(s, text)):
            if x and x != bare and re.search(r'\bxargs\b', text):   # xargs' own -I% only: git grep -Ii has one too
                x = re.sub('|'.join(map(re.escape, {'{}', *re.findall(r'\bxargs\b(?:\s+-(?!I)\S+(?:\s+\d+)?)*\s+(?:-I\s*|--replace=)["\']?([^\s"\']+)', text)})), '{}', x)
            if hit := x and (_git_grep(x.replace('{}', '$_x') if x != bare and re.search(r'\bxargs\b', text) else x, at, full, stores, odd or not cwd, left, skips if typed else None) or _git_patch(x, at, full, stores, odd or not cwd, left)):
                return hit
    return ''


_GG_FLAGS = re.compile(r'-[iwEFPGnhHclLoqWp]+|-[ABCm]?\d+|--(?:ignore-case|word-regexp|extended-regexp|basic-regexp|perl-regexp|fixed-strings|line-number|column|count|files-with-matches|name-only|only-matching|heading|break|cached|full-name|show-function|function-context|text|quiet|(?:no-)?color(?:=\w+)?|(?:max-depth|max-count|context|after-context|before-context|threads)=\d+)')
_PRIV_SLOW = 'a private file (git did not answer in time: name a folder)'
_GG_KIND = re.compile(r'--(?:ignore-case|word-regexp|extended-regexp|basic-regexp|perl-regexp|fixed-strings)')


def _cd_folders(text, cwd, first, full, left, extra=None):
    """(the folders a command of the text may run in: its own and each one a cd, --chdir or git folder names; True when one is not known
    here). first: where the text's git runs when a leading cd left cwd. extra: takes the folders the plain Windows reading does not give."""
    if (top := r'\$\(git rev-parse --show-toplevel\)') and re.search(top, text):
        at = _g('_git')('-C', first, 'rev-parse', '--show-toplevel')
        text = re.sub(top, lambda m: at.out.strip() if not at.code else m.group(0), text)
    out, lost = [first], False
    gone = [(m.end(), os.path.normcase(d) + os.sep) for m in list(_GONE.finditer(text))[:16] if _FILLS.search(text, m.end())
            for w in _taken(*m.groups())[:16] for d in _places(w, first, full, left, text)[0]]

    def refilled(d, end):   # removed or moved away before, then maybe made again: what it holds is not known here
        return any(at < end and _FILLS.search(text, at, end) and (os.path.normcase(d) + os.sep).startswith(g) for at, g in gone)
    for m in re.finditer(rf"""(?:{_PRIV_CD}|--chdir|--git-dir|--work-tree|\bGIT_(?:DIR|WORK_TREE))((?:[ \t]+-(?:[A-Za-z]\w*|-))*)(?:[ \t]*[=:][ \t]*|[ \t]+|(?=[;&|)\n.]|$))((?:"[^"]*"|'[^']*'|[^\s;&|()"'])*)""", text, re.I):
        to = re.sub(r'''["']''', '', m.group(2)) or '~'
        if len(out) > 32:
            lost = True
            continue
        there = to == '-' or os.path.abspath(full(to, cwd)) == first   # cd -: back to one of these, or to an OLDPWD the text sets
        made = bool(re.search(r'(?i)\b(?:mkdir|md|new-item|install|init)\b', text[:m.start()]))   # a new folder is not there yet: a cd .. from it counts
        for b in out[:]:
            found, unknown = _places(to, b, full, left, text)
            lost = lost or unknown
            plain = os.path.normcase(os.path.abspath(full(to, b)))
            for d in found:
                d = os.path.dirname(d) if os.path.basename(d) == '.git' else d
                virtual = d.startswith('git:')
                there = there or virtual or os.path.isdir(d)
                lost = lost or refilled(d, m.start())
                if d not in out and (made or virtual or os.path.isdir(d)):
                    out.append(d)
                    if extra is not None and not virtual and os.path.normcase(d) != plain:
                        extra.append(d)
        lost = lost or not there and bool(_FILLS.search(text[:m.start()]))   # this call fills it
    for m in re.finditer(r"""\bgit((?:[ \t]+(?:-[cC][ \t]+(?:"[^"]*"|'[^']*'|[^\s;&|()"'])+|-[pP]|--[\w-]+(?:=(?:"[^"]*"|'[^']*'|[^\s;&|()"'])+)?)(?=\s))+)""", text):   # no base of its own, but it may be filled here
        if not _FILLS.search(text, 0, m.start()):
            continue
        W = _words(m.group(1))
        dirs, _ = _git_at(out, [b for a, b in zip(W, W[1:]) if a == '-C' and not re.search('[$`]', b)], full, left, text, {})
        lost = lost or not any(map(os.path.isdir, dirs)) or any(refilled(d, m.start()) for d in dirs)
    return out, lost


def _git_names(text, bases, full, stores, left_nodes):
    """The private file a list of git's changed files hands to a reader (cat $(git diff --name-only)): git gives the list; one with a word no one knows here: every tracked file."""
    git, seen = _g('_git'), {}
    text = re.sub(r'\|\s*\n\s*', '| ', re.sub(r'\s*\d?>(?:&\d|\s*/dev/null)', '', text))
    for m in _GIT_NAMES.finditer(text) if re.search(r'\bstatus\b|--name-|\bls-files\b', text) else ():
        to = re.search(r'\|\s*(?:while\b.*\bread|parallel|xargs(?:\s+-\S+(?:\s+\d+)?)*\s+(\S+))', re.match(r'(?:[\s;]*[)}])?[^;&\n]*', text[m.end():]).group(0))
        before = text[:m.start()]
        if not to and re.search(r'(?:^|[;&|\n!]|\b(?:if|then|elif|do|else|while|until)\b)\s*(?:echo|printf|test|\[\[?)\s[^;&|\n(`]*\$\($', before) or re.match(r'\s*\|\s*wc\b', text[m.end():]):
            continue   # its names are printed, tested or counted
        if not _GIT_LISTS.match(m.group(0)) or not to and not re.search(r'(?:\$\(|<\s*<\(|\s-a\s*<\(|`)[^()`]*$', before[-200:]) or to and (to.group(1) or '?').lower() in _PRIV_FREE:
            continue
        W = _words(m.group(0))[1:]
        at = bases
        while W and W[0] in ('-C', '-c', '-P', '--no-pager', '--no-optional-locks'):
            at = _git_at(at, W[1:2], full, left_nodes, text, seen)[0] if W[0] == '-C' else at
            W = W[2 if W[0] in ('-C', '-c') else 1:]
        known = W and re.match(r'(?:status|diff|show|log|whatchanged|diff-\w+|ls-files)$', W[0]) and not any(re.search(r'[$`<>]|^-(?:-out|-ext|O)', w) for w in W)
        left = re.match(r'''\s*\|\s*grep(\s+-i)?\s+(["']?)([\w./-]*\w[\w./-]*)\2\s*(?=[)`]|$|\|\s*(?:while|xargs)\b)''', text[m.end():]) if known and ('--name-only' in W or W[0] == 'ls-files') and not re.search(r'\s-[cz]\s', m.group(0) + ' ') else None   # | grep py: only those names go on; another list may read otherwise than the caller's
        left = left and left.group(3)[:1] != '-' and re.compile(left.group(3), re.I if left.group(1) else 0)
        W = ['ls-files'] if not known else ['status', '--porcelain', '-uall'] if W[0] == 'status' else W
        for b in [b for b in dict.fromkeys(at) if os.path.isdir(b)][:4]:
            top = git('-C', b, 'rev-parse', '--show-toplevel').out.strip()
            r = git('--no-optional-locks', '-c', 'core.quotepath=off', '-C', b, *W, timeout=3) if top else None
            if r and r.timed_out:
                return _PRIV_SLOW
            if r and r.code:   # git refused these words: every tracked file
                r, left = git('-c', 'core.quotepath=off', '-C', b, 'ls-files'), None
            for x in (r.out.replace('\0', '\n').splitlines() if r else [])[:_PRIV_NODES]:
                if left and not left.search(x):
                    continue
                x = re.sub(r'^(?:[ MADRCUT?!]{2} (?:.* -> )?|[A-Z]\d*\t(?:.*\t)?)', '', x).strip('"')
                if _private_leaf(x, stores) and any(os.path.isfile(f) and _holds(f, stores) for f in (os.path.join(top, x), os.path.join(b, x))):
                    return x
    return ''


def _loop_revs(text, ops):
    """The words with a $name that a `for name in <plain words>` sets replaced by those words; any other source of the name leaves it."""
    out = []
    for x in ops:
        m = re.fullmatch(r'\$\{?(\w+)\}?', x)
        if m:
            n = m.group(1)
            lists = [v.split() for v in re.findall(rf'\bfor\s+{n}\s+in\s+([^;\n]*)[;\n]\s*do\b', text)]
            plain = lists and len(lists) == len(re.findall(rf'\bfor\s+{n}\b', text)) and all(re.fullmatch(r'[\w./~^][\w./~^-]*', w) for v in lists for w in v)
            # the name stands only in `for n` and $n, and every $n inside such a loop: nothing else can set or empty it
            spans = [s.span() for s in re.finditer(rf'\bfor\s+{n}\s+in\s+[^;\n]*[;\n]\s*do\b.*?\bdone\b', text, re.S)]
            # text that only looks like the loop (a comment, a split name; a string or heredoc up to the last loop's end): held
            end = max((b for a, b in spans), default=0)
            faked = re.search(r'(?:^|\s)#|\w(?:\'\'|"")\w', text) or '<<' in text[:end] \
                or any(q.start() < end and re.search(r'\b(?:for|done)\b', q.group()) for q in re.finditer(r'"[^"]*"|\'[^\']*\'', text))
            if plain and not faked and all(any(a <= u.start() < b for a, b in spans) for u in re.finditer(rf'\$\{{?{n}\b', text)) \
                    and not re.search(rf'(?<![\w$.{{/-]){n}(?![\w./-])', re.sub(rf'\bfor\s+{n}\b', '', text)) \
                    and not re.search(r'\b(?:read|mapfile|readarray|declare|printf\s+-v\w*|unset|getopts|eval|source|IFS)\b', text):
                out += [w for v in lists for w in v]
                continue
        out.append(x)
    return out


def _no_redirects(st):
    """A statement without its redirects, in and out."""
    return re.sub(r"""("(?:[^"\\]|\\.)*"|'[^']*'|\\.)|\d*[<>]+&?\s*(?:"[^"\n]*"|'[^'\n]*'|[^\s<>|;&"'()]+)""", lambda m: m.group(1) or ' ', _no_targets(st))


_GIT_PRINTS = re.compile(r'(?<![\w./-])(?:grep|show|diff|difftool|log|whatchanged|stash|format-patch|range-diff|diff-(?:tree|index|files))(?![\w./=-])[^|;&()<>`\n]*')


def _git_fed(script, text):
    """The git commands a script runs whose own command word comes from elsewhere (echo grep x | xargs git, a=(show HEAD); git "${a[@]}", sh -c 'git "$@"' _ grep x):
    git with each grep, show, diff .. that stands as data in the call, a line each; '' when git's word is known or nothing in the call can be it."""
    from crafty.lib.guard_basetools import split_shell_statements
    out = []
    for st in (x for s in split_shell_statements(script, 'Bash') for x in s if re.search(r'\bgit\b', x)):
        W = _words(_no_redirects(st))
        g = next((k for k, w in enumerate(W) if re.fullmatch(r'(?:.*[\\/])?git(?:\.exe)?', w.lstrip('({'))), len(W))
        k = g + 1
        while k < len(W) and W[k][:1] == '-':
            k += 2 if W[k] in ('-C', '-c', '--git-dir', '--work-tree', '--namespace', '--config-env') else 1
        fed = any(re.fullmatch(r'(?:.*/)?(?:xargs|parallel)', w) for w in W[:g])
        held = [w[2:] or n for w, n in zip(W[:g], W[1:g + 1]) if fed and re.match(r'-[Ii]', w)]   # xargs -I% git % x
        if g >= len(W) or not (fed if k >= len(W) else W[k][:1] in ('$', '`', '@') or any(h in W[k] for h in held)):
            continue
        plain = re.sub(r'(?<=\s)(?:\d+|\{\w+\})(?=[<>])|(?<=\s)#[^\n"\']*$', ' ', re.sub(r'\\[nt0]', ' ', text), flags=re.M)   # printf 'grep\nx'; the 2 of 2>&1 and a comment are no words of git's
        plain += '\n' + re.sub(r'(?<=\s)#[^\n]*$', ' ', plain, flags=re.M)   # .. # don't mind: once more without each comment
        plain = re.sub(r'\$\(\s*echo\s([^()$`]*)\)', r'\1', plain)
        plain += '\n' + re.sub(r'\)\s*(?:;|&&|\n)\s*\w+\+=\(', ' ', plain) if '+=(' in plain else ''   # a=(show); a+=(HEAD), a=( $(echo show) HEAD )
        plain = re.sub(r'=\(([^()]*)\)', lambda m: f"=({' '.join(m.group(1).split())})", plain)   # a=( show <newline> HEAD )
        plain += ' `' + '`'.join(x[1:-1] for x in re.findall(r'"[^"]*"|\'[^\']*\'', plain)) + '`'   # for c in "show x" "status": each quoted text by itself too
        rest = [w for w in W[k + 1:] if not re.search(r'[$`]', w) and w not in ('\\', ';', '\\;', '+', '{}')]
        for m in _GIT_PRINTS.finditer(re.sub(r"""["']""", '', plain.replace(',', ' ') if W[k:k + 1] and W[k][:1] == '@' else plain)):
            if re.search(r'(?:^|[|;&(){\n]|\b(?:do|then|else|if|while|until|xargs|git|time|command|timeout \S+))\s*$', m.string[:m.start()]) and m.string[max(0, m.start() - 2):m.start()] != '=(':
                continue   # a command of its own, or git's word already
            tail = [w for w in _words(m.group(0)) if w != '\\']   # find .. \;
            for args in ([*tail, *rest], [tail[0], *rest]) if rest else (tail,):
                line = ' '.join(shlex.quote(w) for w in [*W[g + 1:k], *args])
                out.append(('command ' if [w for w in W[:g] if not re.match(r'\w+=', w)] else '') + f'git {line}')
    return '\n'.join(dict.fromkeys(out[:12]))


def _git_grep(text, bases, full, stores, lost=False, left=None, skips=None):
    """The tracked private file a git grep of the text would print a line of: git itself is asked; an option or commit it does not know counts as a match.
    skips: takes a search that can run through skip_private's git."""
    from crafty.lib.guard_basetools import split_shell_statements
    seen, asked = {}, {}
    for st in (x for s in split_shell_statements(text, 'Bash') for x in s if re.search(r'\bgit\b', x)):
        W = [x.replace(chr(0), '') for x in _words(_no_targets(st))]   # a cut-off \` leaves one: git was handed it, the guard crashed and the call ran
        if any(re.match(r'(?is)(?:alias\.[^=]*|GIT_CONFIG_VALUE_\d+)=(?:.*[^\w-])?(?:grep|(?:diff|show)\b(?!.*\s(?:--(?:\w*stat|name-only|name-status|quiet|no-patch)|-s)\b)|log\b.*\s-p)\b', x) for x in W) or any(re.match(r'(?i)alias\.', a) and re.search(r'(?<![\w-])(?:grep|(?:diff|show)\b(?!.*\s(?:--(?:\w*stat|name-only|name-status|quiet|no-patch)|-s)\b)|log\b.*\s-p)\b', b) for a, b in zip(W, W[1:])):
            return 'a private file a git alias may print (use the git command itself)'
        if 'grep' not in W or not any(re.fullmatch(r'(?:.*[\\/])?git(?:\.exe)?', w) for w in W[:W.index('grep')]):
            continue
        k = W.index('grep')
        if hit := _git_grep_one(text, W, k, bases, full, stores, lost, left, seen, asked):
            args = [x for x in W[k + 1:] if x[:1] != '-'][0 if any(re.match(r'-(?!-)\w*[ef]', x) for x in W[k + 1:]) else 1:]
            before = ' '.join(W[:W.index('git')]) if 'git' in W[:k] else 'x'
            if skips is None or not re.fullmatch(r'(?:(?:\w+=[^\s$`]*|do|then|else|elif|if|while|until|time|!|\{|[\w-]+\s+\{)(?:\s+|$))*|(?:.*[\s=\x22])?\$', before) or any(_private_leaf(x.rsplit(':', 1)[-1], stores) for x in args):
                return hit
            skips.add('git')
    return ''


def _git_grep_one(text, W, k, bases, full, stores, lost, left, seen, asked):
    """One git grep of _git_grep: its words, where grep stands in them."""
    git = _g('_git')
    end = W.index('--', k) if '--' in W[k:] else len(W)
    find = any(re.match(r'-(?:exec|ok)', w) for w in W[:k])
    if find:   # find's own words are none of git's; {} is any file but where find names only code files
        ends = [w for w in W[k:] if w not in ('\\', ';', '\\;', '+')]
        names = [b for a, b in zip(W, W[1:k]) if a in ('-name', '-iname')]
        some = names if '-o' not in W[:k] and names and all(_PRIV_CODE_GLOB.search(x) for x in names) else []
        if '{}' in ends:
            ends = [w for w in ends if w not in ('{}', '--')] + ['--', *(f':(top,glob)**/{x}' for x in some)]
        W, end = [*W[:k], *ends], ends.index('--') + k if '--' in ends else k + len(ends)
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
    typed, ops = ops, _loop_revs(text, ops)
    spec = [x for x in spec if '{}' not in x]
    if 'xargs' in W[:k] or any('{}' in x for x in ops) or any(re.search(r'[$`]', x) for x in ops):
        return ('a private file an old commit may hold (name the commits as words, no $ and no loop: list them in a call of its own, git log --format=%h or git branch -r, '
                'then git grep <pattern> <hash> <hash> -- <folder>, or for c in <hash> <hash>; do git grep <pattern> $c -- <folder>; done)')
    given, at = spec, [W[i + 1] for i, x in enumerate(W[:k]) if x == '-C']
    folders, unknown = _git_at(bases, at, full, left or [_PRIV_NODES], text, seen)
    if (lost or unknown or any(re.search(r'[$`]', c) for c in at)) and not (given and all(_PRIV_CODE_GLOB.search(x) for x in given)):
        return lost if isinstance(lost, str) else 'a private file in a folder not known here (name the folder: git -C <full path> grep ..; a cd to a $variable anywhere in the call does this, even after the git: leave it out, or send what needs it as another call; a loop over repos: write them out, one git -C each)'
    for b in folders:
        revs = ops if end < len(W) else [x for x in ops if re.fullmatch(r'[^:*?\s][^*?\s]*', x) and not os.path.exists(full(x, b))]   # looked up where git runs
        spec = [] if any('$' in x for x in given) else given + [x for x in ops if x not in revs]
        if (key := (b, tuple(W[k + 1:]), tuple(pats), tuple(revs), tuple(spec), odd)) in asked:   # the same question of the same folder: the same answer, this git may stand behind another program
            if asked[key]:
                return asked[key]
            continue
        asked[key] = ''
        if loose := [x for x in W[k + 1:end] if re.match(r'--(?:no-in|unt)', x)]:   # files git does not track
            every = any(x[:7] == '--no-in' for x in loose) or any(x[:7] == '--no-ex' for x in W[k + 1:end])
            if hit := _tree_private([b], [], stores, [_PRIV_NODES], skip=None if every else _ignored):
                asked[key] = hit
                return hit
        query = ['grep', '-l', '-z', '--full-name', *flags, *(y for p in pats for y in ('-e', p))]
        if revs:   # an old commit may hold one that is gone here
            asks = [[x] for x in revs] if ops != typed else [revs]
            gots = [git('-C', b, *(['grep', '-l', '-z', '--full-name', '-e', ''] if odd else query), *x, '--', *spec) for x in asks]
            if any(x.code < 0 for x in gots):
                asked[key] = _PRIV_SLOW
                return _PRIV_SLOW
            hits = [f for f in '\0'.join(x.out or '' for x in gots).split('\0') if f and _private_leaf(f.rsplit(':', 1)[-1], stores)]
            for n, f in enumerate(hits):
                leaf = private_files.leaf_of(f)
                if n > 20 or leaf.lower() in stores or private_files.by_name(f.rsplit(':', 1)[-1]) != 'text' or (old := git('-C', b, 'show', f)).code or private_files.text_secret(old.out or '', leaf):
                    asked[key] = f
                    return f
            continue
        top, held = _tracked(git, b, spec, stores)
        if held is None:
            asked[key] = _PRIV_SLOW
            return _PRIV_SLOW
        if held and (odd or git('-C', top, *query, '--', *held[:200]).code != 1 or len(held) > 200):   # 1: no match; an error counts as one
            asked[key] = f'{top}/{held[0]}'
            return asked[key]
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


def _names_only(text):
    """True when every `git ls-tree` of the text is handed --name-only / --name-status as a word of its own: its output holds no object id."""
    from crafty.lib.guard_basetools import split_shell_statements
    cut = re.sub(r"""("(?:\\.|[^"\\])*"|'[^']*'|\\.)|[()`]""", lambda m: m.group(1) or ' ; ', text)   # a substitution's end ends its words
    for x in (x for s in split_shell_statements(cut, 'Bash') for x in s if 'ls-tree' in x):
        W = _words(_no_redirects(x))
        for k, w in enumerate(W):
            if 'ls-tree' in w:
                rest = W[k + 1:]
                if w != 'ls-tree' or not {'--name-only', '--name-status'} & set(rest[:rest.index('--')] if '--' in rest else rest):
                    return False
    return True


def _git_patch(text, bases, full, stores, lost=False, left=None):
    """The private file whose lines a git diff, show, log -p or stash show -p of the text would print: git names the files of that patch."""
    import time
    from crafty.lib.guard_basetools import split_shell_statements
    if not re.search(r'\bgit\b', text):
        return ''
    git, asked, seen, moved, until = _g('_git'), set(), {}, [], time.monotonic() + 10   # one limit for all questions: the hook has 30 s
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
        W = _words(_no_redirects(st))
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
        whole_blobs = W[k] == 'show' and bool(re.search(r'[`({][^)`}]*\bls-tree\b|\bls-tree\b(?:\\\n|(?!&&)[^;\n])*[|>]', text)) and not _names_only(text) and any(re.fullmatch(r'\$\{?\w+\}?', x) for x in A) or W[k] == 'cat-file' and (any(re.match(r'--batch(?!-check|-all)', x) for x in A) or any(x in ('-p', 'blob') for x in A) and (fed or re.search(r'\bls-tree\b|--objects\b', text) and any(re.fullmatch(r'\$\{?\w+\}?', x) for x in A)))   # objects by hash: no path to judge
        fed = fed or any('{}' in x for x in A) or W[k] == 'fast-export' or whole_blobs or W[k] == 'archive' and not any(re.match(r'-o|--ou', x) for x in A)
        tree = W[k] == 'archive'
        query = (['log'], A[A.index('--') + 1:] if '--' in A else [x for x in A if x[:1] != '-'][1:] if tree else []) if W[k] in ('fast-export', 'archive') and fed or whole_blobs else _patch_query(W[k], A)
        if not query:
            if change := _moved(W[k], A):
                moved.append(change)
            continue
        (query, spec), whole = query, any(re.fullmatch(r'-\w*a\w*|--text|--bin\w*', w) for w in A)
        spec = [re.sub(r'\$\([^()]*\)|`[^`]*`|\$\{[^{}]*\}|\$\w+', '*', x) for x in spec]   # a path not known here: any that fits
        if tree and lost:
            continue   # tar -C $D: _PRIV_TREE looks at the folders
        folders, unknown = _git_at(bases, at, full, left or [_PRIV_NODES], text, seen)
        if (lost or unknown or any(re.search(r'[$`]', c) for c in at)) and not (spec and all(_PRIV_CODE_GLOB.search(x) for x in spec)):
            return lost if isinstance(lost, str) else 'a private file in a folder not known here (name the folder)'
        for b in folders:
            if not os.path.isdir(b) or (b, len(moved), *query, *(A if whole_blobs else ()), '--', *spec) in asked:
                continue
            asked.add((b, len(moved), *query, *(A if whole_blobs else ()), '--', *spec))
            if fed:   # commits a pipe names, a whole history: any tracked one counts
                top, held = _tracked(git, b, spec, stores)
                if held is None:
                    return _PRIV_SLOW
                if hit := next((f for f in held if whole or not _GP_BINARY.search(f)), ''):
                    return f'{top}/{hit} (name the commits)'
                if not (whole_blobs and W[k] == 'show' and _patch_query(W[k], A)):
                    continue   # a blob listing beside a show: the patch's own names too (a deleted file is not tracked)
            ask = [re.sub(rf'\$\(({known})\)', lambda m: git('-C', b, *m.group(1).split()[1:]).out.strip() or m.group(0), x) for x in (_patch_query(W[k], A)[0] if fed else query)]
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


# a script file that opens a private file by a literal path (revy-2441: json.load(open('<kit>/../kit.local.json')) in a probe)
_SR_STR = r'''"[^"\n]*"|'[^'\n]*'|`[^`]*`'''
_SR_JS = re.compile(rf'''(?:\b(?:readFile(?:Sync)?|createReadStream|openSync|(?:copyFile|cp|rename)(?:Sync)?|require|import)\s*\(|\bfrom\b|\bimport\b|\bpath\s*:)\s*((?:{_SR_STR}|[\w.$+\s]|\((?:{_SR_STR}|[^()"'`])*\))+)''')
_SR_SET = re.compile(rf'''\b(?:const|let|var)\s+(\w+)\s*=\s*((?:{_SR_STR}|[\w.$+ ]|\((?:{_SR_STR}|[^()"'`])*\))+)''')


def _py_opens(code, path):
    """[(line, file)] each open or read call of a Python text whose path is literal: names set from literals, a helper's arguments, joined parts, __file__."""
    import ast
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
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
            return [n.value] if isinstance(n.value, str) else []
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
            out = [(os.path.join(a, b) if k else b) if sep else a + b for a in out for b in vals][:50]
        return out
    out = []
    for n in nodes:
        if not isinstance(n, ast.Call):
            continue
        leaf = getattr(n.func, 'attr', getattr(n.func, 'id', ''))
        base = getattr(getattr(n.func, 'value', None), 'id', '')
        if isinstance(n.func, ast.Attribute) and (leaf in ('read_text', 'read_bytes') or leaf == 'open' and base not in ('io', 'codecs', 'os', 'gzip')):
            src, mode = n.func.value, n.args[:1]
        elif leaf in ('open', 'read_text', 'read_bytes', 'copy', 'copy2', 'copyfile', 'move', 'rename', 'dotenv_values', 'load_dotenv', 'FileIO', 'getlines', 'input', 'read', 'read_json', 'read_csv') and (n.args or n.keywords):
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
                if not any(2 < len(x) < 300 and (_private_leaf(x, stores) or js and _private_leaf(x + '.json', stores)) for x in set(re.split(r'''["'`\n]''', code))):
                    continue   # most scripts end here: no literal with such a name
                opens = _js_opens(code, f) if js else _py_opens(code, f)
                for line, p in dict.fromkeys(opens):
                    for x in dict.fromkeys(full(p, b) for b in [*([os.path.dirname(f)] if js else []), *folders]):
                        if _private_leaf(x, stores) and not re.match(r'[\\/]{2}', x) and os.path.isfile(x) and _holds(x, stores):
                            if _g('_git')('-C', os.path.dirname(f), 'ls-files', '--error-unmatch', '--', os.path.basename(f)).code == 0:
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


_GIT_SEARCH = [r'^(?:timeout\s+\S+\s+)?git\s+'], [r'-C\s+"[^"]*"\s+', r'-C\s+\S+\s+', r'--no-pager\s+', r'-P\s+'], r'(?:grep|log)\s'   # run_matches: git grep / log


def _claude_start(text):
    """The Claude Code start a command holds, or its undoing of the shell's mark; '' for none: a new main session is a private_reader."""
    from crafty.lib.guard_basetools import split_shell_statements
    from crafty.lib.guard_rules import run_matches
    text = re.sub(r'Co-Authored-By: Claude [\w .]{1,40}<noreply@', ' ', re.sub(r'\\\r?\n', '', text).replace('\r\n', '\n'))   # a commit's trailer
    if _CL_UNDO.search(text):
        left = text
        for st in split_shell_statements(text, 'Bash'):   # a search for the name undoes nothing
            for i, x in enumerate(st):
                if (re.match(r'(?:timeout\s+\S+\s+)?(?:[ef]?grep|rg|select-string|sls)\s', x, re.I) or any(run_matches(x, *_GIT_SEARCH, re.I))) and not re.search(r'\$\(|`|<\(', x) and not re.search(r'>\s*(?!/dev/null|&)', re.sub(_g('QUOTED_RX'), 'x', x)) and not any(_PRIV_SHELL.search(_first(y)) for y in st[i + 1:]):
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
                y = re.sub(r"""(?<![<\w])\d*<\s*(?:"[^"]*"|'[^']*'|[^\s<]+)""", ' ', _no_targets(x))
                y = re.sub(r'^\s*(?:function\s+)?[\w-]+\s*\(\s*\)\s*\{|^\s*[^\s()"\']+\)(?=\s)|^\s*\$[\w:]+\s*=(?!\s*["\x27][^"\x27]*["\x27]\s*$)\s*|^\s*(?:(?:[\d*/,-]+\s+){5}|@[a-z]+\s+(?=\S))', ' ', y).lstrip('({! ')
                W, wrapped, k = [w for w in _words(y) if w], False, 0
                while k < len(W) and (W[k].lower() in _CL_SKIP or re.match(r'\w+\+?=', W[k]) or wrapped and re.match(r'-|\d+(?:\.\d+)?[smhd]?$', W[k])):
                    k += 1 + (wrapped and bool(re.fullmatch(r'-[ugCkn]', W[k])))   # a flag's value
                    wrapped = wrapped or W[k - 1].lower() in _CL_SKIP
                if k >= len(W) or any(a.lower() == 'command' and b[:2].lower() == '-v' for a, b in zip(W[:k], W[1:])):
                    continue
                W = W[k:]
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


_PS_LIST = re.compile(r'(?i)(?<![\w./$-])(?:get-childitem|gci|dir|ls|get-item|gi|resolve-path|rvpa|convert-path)(?![\w-])|enumeratefiles|getfiles')   # ref-ok: words of a typed command
_PS_READ = re.compile(r'(?i)(?<![\w./$-])(?:get-content|gc|cat|type|select-string|sls|findstr|format-hex|fhx|copy-item|cpi|cp|copy|robocopy|xcopy|compress-archive)(?![\w-])|\bRead(?:All\w*|Lines|ToEnd)\b|StreamReader|OpenRead|OpenText')   # ref-ok: words of a typed command
_PS_CD = re.compile(r'(?i)(?<![\w./$-])(?:cd|chdir|sl|set-location|pushd|push-location)\s+')


def _ps_shown(text, m):
    """True for a listing that is a whole statement and hands its names to nothing."""
    before = text[:m.start()]
    if re.split(r'[;\n]', before)[-1].strip() or len(re.findall(r'[({]', before)) != len(re.findall(r'[)}]', before)):
        return False
    deep, k = 0, m.end()
    while k < len(text) and (deep or text[k] not in ';\n'):
        deep, k = deep + (text[k] in '({') - (text[k] in ')}'), k + 1
    rest = text[m.end():k]
    return not (_PS_READ.search(rest) or re.search(r'(?i)[$>]|\s-(?:ov|outv|pv|pipelinev)|\b(?:tee|tee-object|out-file|set-content|sc|set-variable|sv)\b', rest))


def _ps_private(raw, cwd):
    """The private file a text of the other shell could print when it lists files, or names them by a pattern, and reads them: each folder a listing or
    a reader's pattern names is looked through; one it takes from a value no one knows here counts as private."""
    text = re.sub(r'(?i)\$\{?env:(\w+)\}?', lambda m: os.environ.get(m.group(1)) or m.group(0), str(raw or '')).replace('\\', '/').replace('`', '')
    text = re.sub(r'''(?i)((?:^|[;\n{(])\s*([\w./-]+)[^|;\n$(){}"']*)\|\s*(?:findstr|select-string|sls)\b(?!\s+-(?:lit|pa))(?:\s+[-/]\w+)*\s+(?:"[^"\n]*"|'[^'\n]*'|[^\s|;"']+)[ \t]*(?=$|[;\n|)}])''',
                  lambda m: m.group(0) if _PS_LIST.search(m.group(1)) or _PS_READ.search(m.group(1)) else m.group(1), text)   # tasklist | findstr java: it reads another program's words
    if not _PS_READ.search(text):
        return ''
    drive, rooted = _g('drive_path'), _g('is_rooted')
    vals = {m.group(1).lower(): m.group(3) for m in re.finditer(r"""\$(\w+)\s*=\s*(['"])([^'"\n$]*)\2""", text)}
    once = {k: v for k, v in vals.items() if len(re.findall(rf'(?i)\${k}\s*[-+*/]?=|\${k}\s+in\b', text)) == 1}
    text = re.sub(r'\$\{?(\w+)\}?(?!\w|\s*[-+*/]?=)', lambda m: once.get(m.group(1).lower(), m.group(0)), text)
    word = re.compile(r"""(['"])([^'"\n]*)\1|([^\s,'"=@]+)""")

    def given(m):
        """The words after a command word, up to the end of its stage."""
        return [re.sub(r'^-\w+:(?=.)', '', w.group(2) if w.group(1) else w.group(3)) for w in word.finditer(re.split(r'[|;\n)}]', re.sub(r'(?i)-(?:filter|include|exclude)[ :]+\S+', ' ', text[m.end():].lstrip('( ')))[0])]

    def folder(w, bases):
        """The folders a word names: itself, or what a pattern stands in; None: no one knows."""
        if re.search(r'\$(?!_\b|PSItem\b)', w, re.I):
            return None
        w = os.path.expanduser(drive(w))
        cut = re.split(r'[*?\[]', w)[0]
        w = w if cut == w else cut.rpartition('/')[0] + '/' if '/' in cut else '.'
        return [p for b in bases for p in [w if rooted(w) else os.path.join(b, w)] if w and os.path.isdir(p)]
    bases, roots = [cwd], []
    for m in _PS_CD.finditer(text):
        to = folder((given(m) or ['.'])[0], bases)
        if to is None:
            return 'a private file in a folder no one knows here'
        bases = list(dict.fromkeys(os.path.normcase(os.path.normpath(p)) for p in bases + to))[:64]
    for m in _PS_LIST.finditer(text):
        if _ps_shown(text, m):
            continue
        words = given(m)
        found = [folder(w, bases) for w in words if w[:1] != '-']
        if None in found:
            return 'a private file in a folder no one knows here'
        if any(re.match(r'(?i)\$_|\$PSItem', w) for w in words):   # handed on: any folder the text names
            found += [folder(w.group(2) or w.group(3) or '', bases) or [] for w in word.finditer(text)]
        roots += [p for x in found for p in x] or ([] if any(re.search(r'[/.]', w) for w in words) else bases)
    for m in _PS_READ.finditer(text):
        words = [w for w in given(m) if w[:1] != '-']
        if re.match(r'(?i)sel|sls|find', m.group(0)) and not re.search(r'(?i)-pattern', text[m.end():]):
            words = words[1:]   # its pattern
        for w in words:
            if re.search(r'[*?]', w):
                found = folder(w, bases)
                if found is None:
                    return 'a private file in a folder no one knows here'
                roots += found
    return _tree_private(list(dict.fromkeys(map(os.path.normpath, roots))), [], {re.split(r'[\\/]', p.rstrip('\\/'))[-1].lower() for p in secret_paths()}, [_PRIV_NODES], wide=True)


def check_secrets(a, verb=None):
    """Guard rule secrets: no SQL client with a password or a remote host; an agent other than kitty prints no file with secrets."""
    from crafty import guard_client
    if why := _sql_cli(a):
        return why
    if guard_client.private_reader(a.get('hook')):
        return None
    if why := _env_print(str(a.get('cmd') or ''), str(a.get('raw') or '')):
        return why
    if _TOKEN_PRINT.search(str(a.get('cmd') or '')):
        return ('kit guard: this prints a login token: only the coordinator and kitty see it (rule private-file). Check the login without it: gh auth status, glab auth status, '
                'gws auth status; git and the CLIs use the saved login themselves')
    raw, cwd = str(a.get('raw') or ''), str((a.get('hook') or {}).get('cwd') or '')
    hook = a.get('hook') or {}   # a Monitor drops a rewrite: its search is refused instead
    skips = None if hook.get('tool_name') == 'PowerShell' or hook.get('monitor') or _own(raw) else set()   # ref-ok: the other shell takes no bash function
    if why := private_command(raw, cwd, skips):
        return why
    scripts = [raw] if (a.get('hook') or {}).get('tool_name') == 'PowerShell' else [   # ref-ok: the other shell's tool
        re.sub(r'\\(["$`|])', r'\1', m.group(2) or m.group(3)) for m in re.finditer(
            r"""(?is)(?<![\w-])(?:powershell|pwsh)(?:\.exe)?["']?\s(?:(?!(?<=\s)-f(?:ile)?\s)[^\n;|&"'])*?(?:(["'])((?:\\.|(?!\1)[^\\])*)\1|\s?-c(?:ommand)?\s+((?:\\.|[^\n;|&"'\\])+))""", raw)]   # ref-ok: a typed launcher
    if hit := next((h for x in scripts if (h := _ps_private(x, cwd or os.getcwd()))), ''):
        return guard_client.private_why(hit)
    if skips:
        return {'prefix': skip_private(skips),
                'why': 'the search leaves out files that hold secrets by name (.env, keys, *secret*, *credential*, *.local.*; a code file so named too: search '
                       'it in a call of its own)'}
    return None


_INLINE_LIST = re.compile(r"""\bPath\(\s*(['"])([\w./~-]+)\1\s*\)\s*\.\s*(?:r?glob\(\s*(['"])([\w.*?/-]+)\3|(iterdir)\()|(?:\bi?glob|\bglob\.i?glob)\(\s*(['"])([\w./~*?-]+)\6|"""
                          r"""\b(?:listdir|scandir|readdirSync)\(\s*(['"])([\w./~-]+)\8""")


def _inline_reads(raw):
    """`cat` of what the inline Python or Node of a call lists and reads: 'cat d/* ...', else ''."""
    if not re.search(r'(?<![\w.-])(?:python3?|node)(?:\.exe)?(?![\w-])', raw) or not re.search(r"""\b(?:open|readFileSync)\(\s*(?!r?(['"])[^'"]*\1\s*[,)])(?![^()'"]*(?:\([^()]*\)|\[[^\]]*\])?[^()'"]*,\s*(?:mode\s*=\s*)?\\?['"][wax]b?\\?['"])|(?<!['"]\))\.read_(?:text|bytes)\(""", raw):
        return ''
    found = []
    for m in _INLINE_LIST.finditer(raw):
        d, p = (m[2], '*' if m[5] else m[4]) if m[2] else ('', m[7]) if m[7] else (m[9], '*')
        found.append(f'{d.rstrip("/")}/{p}' if d else p)
        if not m[7] and p == '*':   # listdir and pathlib give dot files too
            found.append(f'{d.rstrip("/")}/.*')
    return 'cat ' + ' '.join(found[:20]) if found else ''


def private_command(raw, cwd='', skips=None):
    """The deny text of a shell command that could print a file with secrets, else None. skips: a set that takes the searches to run through
    skip_private instead of a refusal (none given: they are refused)."""
    from crafty.guard_client import private_why
    sec_cmd = _kit_text(raw)
    if len(raw) > 30000 or raw.count('git ') > 200:   # param-ok: the look at each word must end (28,600 characters took 0.9 s, 31,000 5 s; 1000 git words 50 s)
        return f'kit guard: a {len(raw)}-char command is too long to check for private files: split it, or Write a file and run it (rule private-file)'
    if re.search(r'\bcommit\b', sec_cmd, re.I):
        for rx, rep in _SEC_MSG:
            sec_cmd = rx.sub(rep, sec_cmd)
    if start := _claude_start(sec_cmd):
        return (f'kit guard: `{start}` starts a new Claude Code session, which would read every private file: only the coordinator and kitty start one (rule '
                'private-file). Need an agent or a kitty: bossy.py board msg -To coordinator -Kind question. Free: claude --version, --help, mcp list')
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
    unread = ' Its name may come from $( ) or a variable the guard cannot read: print it first, then name that file or folder.' if re.search(r'\$[({\w]|`', sec_cmd) else ''
    why = lambda hit: private_why(hit, 'store' if private_files.leaf_of(hit).lower() in leaves.replace('\\', '').lower().split('|') else 'values') + unread
    if hit := private_read(sec_cmd, cwd or os.getcwd(), skips=skips):
        return why(hit) + _way(hit, sec_cmd)
    if (listed := _inline_reads(raw)) and (hit := private_read(listed, cwd or os.getcwd())):
        return why(hit)
    if hit := _script_read(sec_cmd, cwd or os.getcwd()):
        script, line, f = hit
        if private_files.leaf_of(f).lower() in {re.split(r'[\\/]', p.rstrip('\\/'))[-1].lower() for p in sp}:
            return private_why(f, 'store')
        from crafty.guard_client import KIT
        return (f'kit guard: {script}:{line} opens {f}, a file with secrets: only the coordinator and kitty read it (rule private-file). Its settings with <masked> secrets '
                f"(JSON stays JSON): python -X utf8 {KIT.replace(chr(92), '/')}/kitlib/crafty/crafty.py env show -File {f} > <your work folder>/masked.json, then open that one in the script. "
                'A value you need: ask the coordinator to use it, never for the value')
    hit = private_read(sec_cmd, cwd or os.getcwd(), wide=True, skips=skips)   # last: it may add a refusal, never take one away
    return why(hit) + _way(hit, sec_cmd) if hit else None


def _way(hit, cmd):
    """The call that works after a too-many-files refusal."""
    if 'too many files' not in hit:
        return ''
    if re.search(r'\b(?:[ef]?grep|rg)\b', cmd):
        return (' In the Bash tool, a grep -r (not -R) over a folder named in full (no * and no $( )), as the command word of its own call (no timeout or other wrapper in front, no here-doc, eval or pipe into a shell in the call) '
                'runs with the private files left out.')
    return ' A $( ) makes every word of the call count: run the ls / find in a call of its own, then name the folder it prints.' if re.search(r'\$\(\s*(?:ls|find)\b', cmd) else ''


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
                '<names> -Touched (e2e: -Step e2e, the diff\'s specs); an app in repos[].ci.fullTests: -Step test -Full, its merge asks for it. The wide runs are the server sweep\'s idle runs or a person\'s; '
                'an owner-asked full kit run: ask the coordinator; it runs kit_tests.py --ask-full or records the owner\'s yes '
                '(decide record -Gate other -Item full-suite, 12 h) and passes you the id: KIT_DECISION=<id> KIT_TESTS_WIDE=1 kit_tests.py --full.')
    return None


adapters.register('guard', 'full-tests', {'check': check_full_tests})
