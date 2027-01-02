"""guard.py: the PreToolUse guard: a deny, a rewrite, a note or nothing per tool call.
The rule modules (guard_scripts, guard_basetools, guard_localenv, runtimes; org rules in adapters/*.py) import the pure helpers below.
Usage: crafty.py guard [-Json <hook input>]   (stdin otherwise)
Exit codes: 0 always (a deny is JSON on stdout)
Sections: L31-242 helpers · L245-322 shell parse · L325-551 ps parse · L554-1233 guard state · L1236-1259 entry"""
import copy, inspect, json, os, re, sys, time
import os.path as osp

from _kit import cli, config, host, paths, proc
from _kit.config import uniq as _uniq
from _kit.fmt import text_of as _s
from _kit.log import mask, write_log

K = osp.dirname(osp.dirname(osp.abspath(__file__)))   # skills/crafty ($PSScriptRoot)
_KIT_CMD = {'dev': 'kitlib/crafty/crafty.py', 'devtools': 'kitlib/crafty/devtools.py', 'orch': 'kitlib/bossy/bossy.py',
            'qa': 'kitlib/pokey/pokey.py', 'local': 'kitlib/envy/envy.py', 'kitbag': 'kitlib/bossy/kitbag.py'}
# shell text -> command segments; SEG_RX groups: 1 = prefix words, 2 = command word, 3 = rest (use with re.I)
SEG_RX = (r'''(?s)^\s*((?:(?:\w+=(?:"[^"]*"|'[^']*'|[^\s"'])*|do|then|else|elif|if|while|until|time|exec|nohup|env|xargs|timeout|command|sudo|\{|!|\d+[smh]?|-\S+)\s+)*)'''
          r'''("[^"]+"|'[^']+'|[^\s"']+)(.*)$''')
_HD_RX = r'''(?ms)<<-?\s*\\?(['"]?)(\w[\w.-]*)\1([^\n]*)\n(.*?)^\s*\2\s*$'''
_SHELL_C = r'''\b(?:(?:ba|z|da)?sh|pwsh|powershell)(?:\.exe)?\s+(?:-\S+\s+)*?-(?:c|Command)\s+(?:"((?:[^"\\]|\\.)*)"|'([^']*)')'''   # ref-ok: a typed shell -c / -Command payload
DOC_EXT = r'md|txt|jsonl?|html?|log|csv|xml|ya?ml|ini|toml|cfg|conf|sql|pdf|docx?|xlsx?|pptx?|png|jpe?g|gif|svg'   # data and doc files, never run
_DOC_RX = rf'\.({DOC_EXT})$'
_HS_RX = r'''(?s)@'\r?\n.*?\r?\n'@|@"\r?\n.*?\r?\n"@'''   # ref-ok: matches a typed here-string
QUOTED_RX = r'''"(?:[^"\\]|\\.)*"|'[^']*\''''   # one quoted shell string
C_ARG = r'''(?:^|\s)(?:-c|-Command|/c)\s+(?:"((?:[^"\\]|\\.)*)"|'([^']*)')'''   # a -c / -Command / /c payload after its shell word
CD_WORDS = r'cd|chdir|sl|Set-Location|pushd|Push-Location'   # the commands that change the working folder
GUI_EXE = r'explorer|xdg-open|open|code|code-insiders|notepad|notepad\+\+|wordpad|mspaint|mmc|control|rundll32|mshta|wscript|Invoke-Item|ii'   # ref-ok: opener commands


# ---- helpers: OS, regex, Windows path semantics
def is_win():
    """Git Bash / cmd.exe rules: KIT_GUARD_OS (tests) when set, else this OS."""
    v = os.environ.get('KIT_GUARD_OS')
    return v.lower() == 'windows' if v else os.name == 'nt'


def kit_cmd(name):
    """$KitCmd.<name>: the kit script path with the OS separator."""
    return osp.join(config.conf().kit, *_KIT_CMD[name].split('/'))   # Join-Path: the OS separator throughout


_ADAPTER_FILES = []


def load_guard_adapters():
    """kitlib/crafty/adapters/*.py that register a guard rule (adapters.register('guard', ...)), imported once per process."""
    import glob, importlib.util
    for f in sorted(glob.glob(osp.join(K, 'adapters', '*.py'))):
        if f in _ADAPTER_FILES:
            continue
        _ADAPTER_FILES.append(f)
        with open(f, encoding='utf-8', errors='replace') as fh:
            if not re.search(r'''register\(\s*['"]guard['"]''', fh.read()):
                continue
        spec = importlib.util.spec_from_file_location('kit_guard_adapter_' + osp.splitext(osp.basename(f))[0], f)
        try:
            spec.loader.exec_module(importlib.util.module_from_spec(spec))
        except Exception as e:   # a broken org rule never blocks every tool call
            write_log('calls', 'error', {'error': f'guard adapter {osp.basename(f)}: {type(e).__name__}: {e}'})


def net_rx(rx):
    """.NET named groups and backreferences -> Python."""
    return re.sub(r'\\k<(\w+)>', r'(?P=\1)', re.sub(r'\(\?<([A-Za-z_]\w*)>', r'(?P<\1>', str(rx or '')))


def _texts(key):
    """A setting's list of texts; one text is a list of one (its letters read as patterns refused every command)."""
    v = config.setting(key, []) or []
    return [_s(x) for x in ([v] if isinstance(v, str) else v if isinstance(v, list) else []) if x]


def _rs(p, s, flags=re.I):
    """re.search that treats a bad (config) pattern as no match."""
    try:
        return re.search(p, s or '', flags)
    except re.error:
        return None


def _rm(p, s, flags=re.I):
    try:
        return re.match(p, s or '', flags)
    except re.error:
        return None


def is_rooted(p):
    """[IO.Path]::IsPathRooted: Windows \\x, /x, X:...; else /x."""
    p = p or ''
    return bool(re.match(r'^([\\/]|[A-Za-z]:)', p)) if os.name == 'nt' else p.startswith('/')


def drive_path(p):
    """Git Bash /d/x = D:/x on Windows only; elsewhere /d/x is a real path (rule msys-path)."""
    p = p or ''
    q = re.sub(r'^[\\/]([A-Za-z])(?=[\\/]|$)', r'\1:', p) if is_win() else p
    return q + '/' if len(q) == 2 and q != p else q   # bare /d = the drive root, not d: (that drive's cwd)


def _jp(a, b):
    """Join-Path."""
    return (a or '').rstrip('\\/') + os.sep + (b or '').lstrip('\\/') if a else b


def _full(p):
    """GetFullPath; None on failure."""
    try:
        return osp.abspath(p) if p else None
    except (ValueError, OSError, TypeError):
        return None


def plain_path(p):
    """A Windows path's long spellings as the plain one: //?/D:/x, //localhost/D$/x, x::$DATA."""
    p = re.sub(r'^[\\/]{2}[?.][\\/](?=[A-Za-z]:)', '', p or '')
    p = re.sub(r'(?i)^[\\/]{2}(?:localhost|127\.0\.0\.1)[\\/]([a-z])\$(?=[\\/]|$)', r'\1:', p)
    return re.sub(r'(?i)::\$DATA$', '', p)


def resolve(p, base, meta=r'[$*?<>|`]'):
    """The full path of a typed word: Git Bash /d/x on Windows (drive_path), relative -> base; None: empty, a meta character, no base."""
    p = plain_path(p)   # before the meta check: //?/ holds a ?
    if not p or (meta and re.search(meta, p)):
        return None
    p = drive_path(p)
    if not is_rooted(p):
        if not base:
            return None
        p = _jp(base, p)
    return _full(p)


def _two_args(fn):
    """True: fn needs a second positional argument (a rule registered as fn(a, verb))."""
    try:
        ps = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return sum(p.default is p.empty and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) for p in ps) >= 2


def _rel(root, p):
    """GetRelativePath; None across drives."""
    try:
        return osp.relpath(p, root)
    except (ValueError, TypeError):
        return None


def _parent(p):
    """Split-Path (parent): '' at a root."""
    q = (p or '').rstrip('\\/')
    if not q or re.fullmatch(r'[A-Za-z]:', q):
        return ''
    i = max(q.rfind('\\'), q.rfind('/'))
    if i < 0:
        return ''
    head = q[:i]
    if not head:
        return p[0]
    return head + '\\' if re.fullmatch(r'[A-Za-z]:', head) else head


def _path_root(f):
    d = osp.splitdrive(f or '')[0]
    return d + os.sep if d else (os.sep if (f or '').startswith(('/', '\\')) else '')


def _ieq(a, b):
    return _s(a).lower() == _s(b).lower()


def under(p, root):
    """p is root or inside it (GetRelativePath)."""
    r = _rel(root, p) if p and root else None
    return r is not None and (r == '.' or (not re.match(r'^\.\.([\\/]|$)', r) and not is_rooted(r)))


def git_common(d):
    """The git common dir above d (GIT_CEILING_DIRECTORIES respected); None outside a repo."""
    ceil = [x.replace('\\', '/').rstrip('/').lower() for x in os.environ.get('GIT_CEILING_DIRECTORIES', '').split(os.pathsep) if x]
    for _ in range(256):   # a path has fewer levels than this
        if not d:
            break
        if d.replace('\\', '/').lower() in ceil:
            return None
        g = _jp(d, '.git')
        if osp.isdir(g):
            return _full(g)
        if osp.isfile(g):
            try:
                with open(g, encoding='utf-8', errors='replace') as fh:
                    m = re.search(r'gitdir:\s*(.+?)\s*$', fh.read(), re.I)
            except OSError:
                m = None
            if m:
                return _full(re.sub(r'[\\/]worktrees[\\/][^\\/]+[\\/]?$', '', m.group(1), flags=re.I))
        nd = _parent(d)
        if nd == d:
            break
        d = nd
    return None


class _Spent(Exception):
    """check_inner used up its git calls."""


_git_left = []   # check_inner alone: the git calls left, the time they end; empty: no limit


_git_seen = {'on': False}   # one hook call's git answers: the plain and the strict look ask the same questions (a third of the git time)


def _git_exe():
    """Git for Windows' own git.exe, not the cmd or bin wrapper that starts it (twice the time)."""
    g = proc.which('git') or 'git'
    own = osp.join(osp.dirname(osp.dirname(g)), 'mingw64', 'bin', 'git.exe')
    return own if os.name == 'nt' and osp.isfile(own) else g


def _git(*args, timeout=20):
    if args in _git_seen:
        return _git_seen[args]
    if _git_left:
        _git_left[0] -= 1
        timeout = min(timeout, _git_left[1] - time.monotonic())
        if _git_left[0] < 0 or timeout <= 0:
            raise _Spent
    r = proc.run_exe(_git_exe(), args, timeout=timeout)
    if _git_left and r.timed_out:
        raise _Spent
    if _git_seen['on'] and not r.timed_out:
        _git_seen[args] = r
    return r


def _git_out(*args):
    r = _git(*args)
    return r.out.strip() if r.code == 0 else ''


# ---- shell parse: docs and data stripped, segments
# a script file is run: a shell, source or eval word, ./x, a path or a variable as the command
_RUNS_FILE = re.compile(r'''(?im)(?:^|[\s;&|({`"'/\\])(?:(?:ba|z|da|k)?sh|pwsh|powershell|cmd|source|eval|exec|xargs|start)(?:-[\d.]+)?(?:\.exe)?["']?(?=\s|$)|(?:^|[;&|({`]|\b(?:do|then|else|sudo|env|nohup|time|timeout\s+\S+)\s)\s*(?:\.\s|["']?(?:~|\$(?!\()|[^\s"';&|<>()=]*[\\/][^\s;&|]*|[^\s"';&|<>()=]+\.(?:sh|bash|zsh|ps1|bat|cmd)\b))''')   # ref-ok: shells that run a script file


_LOOKS = re.compile(r'''(?m)(^|[;&|][ \t]*)(?:chmod|ls|cat|wc|head|tail|git[ \t]+add|echo|sed[ \t]+-n|bash[ \t]+-n)\b(?![^\n]*\|)[^;&|\n<>$`(]*(?=[;&\n]|$)''')   # a command that only looks at a file


def strip_docs(t):
    """Heredoc bodies (not fed to a shell) and here-strings are data."""
    def hd(m):
        if re.search(r'(?<![\w.-])(?:(?:ba|z|da)?sh|pwsh|powershell)(?:\.exe)?(?![\w.-])', m.group(1), re.I):   # ref-ok: a heredoc fed to a typed shell
            return m.group(0)
        line = m.group(0).split('\n', 1)[0]
        if not re.search(r'\b(?:ba|z|da)?sh\b|pwsh|powershell|\.(?:bat|cmd|ps1)\b', line, re.I):   # ref-ok: no script is written
            return m.group(1) + '<<heredoc'
        rest = '\n'.join((m.string[:m.start()], line, m.string[m.end():]))   # the heredoc's own line can run it: cat > a.sh <<'E'; bash a.sh
        to = re.search(r'''(?:>\|?|\btee(?:\s+-a)?\s)\s*["']?(?:[^\s"';|&<>]*[\\/])?([^\s"';|&<>\\/]+\.(?:sh|bash|zsh|ksh|ps1|bat|cmd))\b''', m.group(1), re.I)
        left = to and _LOOKS.sub(r'\1', rest.replace(to.group(0), '', 1))
        named = to and (to.group(1).lower() in left.lower().replace('""', '') or re.search(r'(?:^|\s)[^\s;&|]*/[^\s;&|/]*[*?]', left))   # FOO=1 ./a.sh, if ./a.sh, bash<a.sh: any use but a look
        return m.group(0) if named or _RUNS_FILE.search(rest) else m.group(1) + '<<heredoc'
    t = re.sub(r'''(?ms)^([^\n]*?)<<-?\s*\\?(['"]?)(\w[\w.-]*)\2[^\n]*\n.*?^\s*\3\s*$''', hd, t or '')
    return re.sub(_HS_RX, '""', t)


def strip_data(t, bash=False):
    """strip_docs, then every quoted string emptied; bash: an escaped char outside quotes ('\\'' idiom, \\\\) stays a literal (2026-12-08)."""
    esc = r'''\\[\\"']|''' if bash else ''
    return re.sub(esc + QUOTED_RX, lambda m: m.group(0) if m.group(0)[0] == '\\' else '""', strip_docs(t))


def hash_letters(text, lang):
    """Shell text with dots for each # that is a letter there and the odd blanks before it, letters too (cmd: each #): the text after it runs.
    Each shell asked 2026-12-24: bash knows space, tab and newline only, PowerShell more, none U+001C to U+001F; text that names another shell: those alone."""   # ref-ok: which shell reads what
    other = lang == 'ps' or re.search(r'(?i)\b(pwsh|powershell)\b|\.ps1\b' + (r'|\b(ba|z|da)?sh\b' if lang == 'cmd' else ''), text)   # ref-ok: typed launchers
    return re.sub(r'(?<![\x1c-\x1f])[\x1c-\x1f]+#' if other else '#' if lang == 'cmd' else r'(?<![^\S \t\n])[^\S \t\n]+#', lambda m: '.' * len(m[0]), text)


def split_command_segments(text, tool):
    """Shell text -> command segments (quote- and comment-aware)."""
    segs, sb, quote, i, text = [], [], '', 0, text or ''
    n = len(text)
    while i < n:
        ch = text[i]
        if quote:
            if ch == '\\' and quote == '"' and tool == 'Bash' and i + 1 < n:
                sb.append(ch)
                i += 1
                ch = text[i]
            elif ch == quote:
                quote = ''
            sb.append(ch)
            i += 1
            continue
        if ch == '\\' and tool == 'Bash' and text[i + 1:i + 2] and text[i + 1] in '()"\';|&`':   # \( of a find, \' outside quotes: a letter
            sb.append(text[i:i + 2])
            i += 2
            continue
        if ch in ('"', "'"):
            quote = ch
            sb.append(ch)
            i += 1
            continue
        if ch == '#' and tool == 'Bash' and (not sb or sb[-1].isspace() and (i - 1 - len(text[:i - 1].rstrip('\\'))) % 2 == 0):   # a shell comment runs nothing
            nl = text.find('\n', i)
            i = n if nl < 0 else nl
            continue
        if ch in ';|&\n()' or (tool == 'Bash' and ch == '`'):
            segs.append(''.join(sb))
            sb = []
            if ch == ')' and i + 1 < n and re.match(r'[/\\.\w-]', text[i + 1], re.I):   # $(x)/a.md: data
                sb.append('_=')
            i += 1
            continue
        sb.append(ch)
        i += 1
    segs.append(''.join(sb))
    return segs


# ---- ps parse: a small PowerShell tokenizer for the AST checks (no Python twin of the PS Parser)  ref-ok: the PowerShell tool's commands
# Approximations: commands inside "..." ($(...) in a string) are not seen; a script block / paren / $( ) is parsed for its
# own commands; '<', an unclosed quote or bracket = a parse error (None); compound assignments (+=) are not variables.
_PS_KW = {'if', 'elseif', 'else', 'foreach', 'for', 'while', 'do', 'until', 'switch', 'try', 'catch', 'finally', 'trap', 'function',
          'filter', 'param', 'begin', 'process', 'end', 'return', 'throw', 'exit', 'break', 'continue', 'class', 'enum'}


class _Bad(Exception):
    pass


def _ps_blank(c):
    """True: a blank to the PowerShell parser (ref-ok: the tool's commands); U+001C to U+001F are letters there."""
    return c.isspace() and not '\x1c' <= c <= '\x1f'


def _ps_parse(text, odd=None):
    """-> (commands, sets) | None; a command = [(kind, value, text, pos)]; sets = [(var lower, pos, rhs text)]. odd: a list, filled with the
    index of each blank between words that is no space, tab or CR."""
    s = text or ''
    n = len(s)
    cmds, sets = [], []

    def skip(i, ends):
        """The index after the blanks at i: all that read_word stops at, or the scan never moves on."""
        while i < n and _ps_blank(s[i]) and s[i] not in ends:
            if odd is not None and s[i] not in ' \t\r':
                odd.append(i)
            i += 1
        return i

    def read_word(i):
        st, vals, depth, first = i, [], 0, s[i]
        if first == '=':
            return i + 1, 'str', '='
        quoted = False
        while i < n:
            c = s[i]
            if c == "'":
                k = i + 1
                while True:
                    k = s.find("'", k)
                    if k < 0:
                        raise _Bad
                    if s[k + 1:k + 2] == "'":
                        k += 2
                        continue
                    break
                vals.append(s[i + 1:k].replace("''", "'"))
                quoted, i = True, k + 1
                continue
            if c == '"':
                j, buf = i + 1, []
                while True:
                    if j >= n:
                        raise _Bad
                    ch = s[j]
                    if ch == '`' and j + 1 < n:
                        buf.append(s[j + 1])
                        j += 2
                        continue
                    if ch == '"':
                        if s[j + 1:j + 2] == '"':
                            buf.append('"')
                            j += 2
                            continue
                        break
                    buf.append(ch)
                    j += 1
                vals.append(''.join(buf))
                quoted, i = True, j + 1
                continue
            if c == '`':
                vals.append(s[i + 1] if i + 1 < n and s[i + 1] != '\n' else '')
                i += 2
                continue
            if depth:
                if c in '([{':
                    depth += 1
                elif c in ')]}':
                    depth -= 1
                vals.append(c)
                i += 1
                continue
            if _ps_blank(c) or c in ';|&)}<>' or (c == '(' and i > st and first not in '$[') or (c == '{' and i > st and first not in '$@') \
                    or (c == '=' and first == '$' and i > st):
                break
            if c in '([{':
                depth += 1
            vals.append(c)
            i += 1
        if depth:
            raise _Bad
        t = s[st:i]
        if first in '$[@' and not quoted:
            return i, 'expr', t
        if first == '-' and not quoted and re.match(r'^--?[A-Za-z_?]', t):
            return i, 'param', t
        return i, 'str', ''.join(vals) if quoted else t

    def parse(i, close):
        cur = {'idx': None, 'el': [], 'call': False}

        def start():
            if cur['idx'] is None:
                cmds.append(None)
                cur['idx'] = len(cmds) - 1

        def flush():
            el, idx, call = cur['el'], cur['idx'], cur['call']
            cur.update(idx=None, el=[], call=False)
            if idx is None:
                return
            if el and el[0][0] == 'str' and el[0][2] == '.' and len(el) > 1:   # dot-source
                el, call = el[1:], True
            if len(el) > 1 and el[0][0] == 'expr' and re.fullmatch(r'\$[\w:]+', el[0][2]) and el[1][2] == '=':
                rest = el[2:]
                if rest:
                    sets.append((el[0][2][1:].lower(), el[0][3], s[rest[0][3]:rest[-1][3] + len(rest[-1][2])]))
                el = rest if rest and rest[0][0] == 'str' and rest[0][2][:1] not in '\'"' and not re.fullmatch(r'[\d.]+', rest[0][2]) else []
            if not el:
                return
            f = el[0]
            if not call and (f[0] in ('expr', 'param') or f[2][:1] in '\'"' or re.fullmatch(r'[\d.]+', f[2]) or f[2].lower() in _PS_KW):
                return
            cmds[idx] = el

        while i < n:
            c = s[i]
            if c != '\n' and _ps_blank(c):
                i = skip(i, '\n')
                continue
            if c == '`' and s[i + 1:i + 2] in ('\n', '\r'):
                i += 3 if s[i + 1:i + 3] == '\r\n' else 2
                continue
            if c == '#':
                nl = s.find('\n', i)
                i = n if nl < 0 else nl
                continue
            if c in ';\n':
                flush()
                i += 1
                continue
            if c == '|':
                flush()
                i += 2 if s[i + 1:i + 2] == '|' else 1
                continue
            if c == '&':
                if s[i + 1:i + 2] == '&':
                    flush()
                    i += 2
                elif not cur['el']:
                    cur['call'] = True
                    i += 1
                else:
                    flush()
                    i += 1
                continue
            if close and c == close:
                flush()
                return i + 1
            if c in ')}' or c == '<':
                raise _Bad
            rd = re.match(r'(?:\d|\*)?>>?(&\d)?', s[i:])
            if rd and (c == '>' or rd.group(0) != c):
                i += len(rd.group(0))
                if not rd.group(1):
                    i = skip(i, '\r\n')
                    if i < n and s[i] not in ';|&\n)}':
                        i = read_word(i)[0]
                continue
            if c in '({' or (c in '$@' and s[i + 1:i + 2] == '('):
                start()
                st, j = i, i + (1 if c in '({' else 2)
                i = parse(j, '}' if c == '{' else ')')
                while i < n and not _ps_blank(s[i]) and s[i] not in ';|&)}<>(':   # .Member / [i] after a paren
                    i += 1
                cur['el'].append(('expr', s[st:i], s[st:i], st))
                continue
            start()
            st = i
            i, kind, val = read_word(i)
            cur['el'].append((kind, val, s[st:i], st))
        if close:
            raise _Bad
        flush()
        return i

    try:
        parse(0, None)
    except (_Bad, RecursionError):
        return None
    return [c for c in cmds if c], sets


def ps_commands(text):
    """PowerShell tool text (ref-ok: the tool's commands) -> commands, each a list of (kind 'str'|'param'|'expr', value, text); None = a parse error."""
    p = _ps_parse(text)
    return None if p is None else [[(k, v, t) for k, v, t, _ in c] for c in p[0]]


def _plain_blanks(text):
    """PowerShell tool text (ref-ok: the tool's commands) with a space for each odd blank between words: many rules know space and tab only."""
    odd, out = [], list(text)
    if re.search(r'[^\S \t\r\n]', text):
        _ps_parse(re.sub(_HS_RX, lambda m: "'" + 'x' * (len(m[0]) - 2) + "'", text), odd)   # a here-string is data, whatever quotes it holds
    for i in odd:
        out[i] = ' '
    return ''.join(out)


def _ps_const(e):
    """A StringConstantExpressionAst (not an expandable "..$x.." string)."""
    return e[0] == 'str' and not (e[2][:1] == '"' and '$' in e[2])


def _ps_val(e):
    return e[1] if e[0] == 'str' else e[2].strip('\'"')


def _ps_param(e, rx):
    return e[0] == 'param' and re.match(rx, e[2].lstrip('-').rstrip(':'), re.I)


def _quoted_strings(t):
    """The quoted string values in a command text (the AST's non-bare string constants)."""
    return [m.group(1).replace("''", "'") if m.group(1) is not None else m.group(2) for m in re.finditer(r''''((?:[^']|'')*)'|"((?:[^"`]|`.)*)"''', t or '')]


# ---- guard state: one call's input, paths and answers (guard_server keeps the process: nothing carries over)
class _Done(Exception):
    def __init__(self, out):
        super().__init__('guard answered')
        self.out = out


def _j(o):
    return json.dumps(o, ensure_ascii=False, separators=(',', ':'))


def deny_hook(h, tool, why, raw):
    """A deny of any kit guard rule (this guard, bossy guard-sendmessage): logged, counted (guard_client.repeat_why), the hook JSON."""
    from crafty import guard_client as gc
    if h.get('session_id'):   # test runs must not raise a guard WATCH
        one = re.sub(r'[\r\n\t]+', ' // ', mask(raw))   # masked before the cut: it may take a value's name away
        if len(one) > 2000:
            one = one[:1000] + ' /*...*/ ' + one[-1000:]
        write_log('guard', 'deny', {'session': _s(h.get('session_id')), 'agentId': _s(h.get('agent_id')), 'agentType': _s(h.get('agent_type')), 'tool': tool, 'why': why, 'cmd': one})
        try:
            why, alert, ref = gc.repeat_why(why, raw, _s(h.get('session_id')), _s(h.get('agent_id')), paths.kit_path('cache', create=True))
            if alert and osp.isfile(_s(h.get('transcript_path'))):   # as guard_client.deny: a probe's made-up session rings nobody
                from crafty.lib import supervise_report
                supervise_report.send_board_msg('guard', 'coordinator', alert, 'rule', ref)
        except Exception as e:   # the counter never blocks a deny
            write_log('calls', 'error', {'error': f'guard repeat counter: {type(e).__name__}: {e}'})
    return gc.deny_json(why)


def _is_kit_repo(repo, kit=None):
    """True: -Repo names the kit (its path, or its folder name relative to wherever the command runs)."""
    kit = kit or config.conf().kit
    leaf = lambda p: re.split(r'[\\/]', str(p).rstrip('\\/'))[-1].lower()
    return bool(kit) and leaf(repo) == leaf(kit)


def _pool_size(repo):
    """The repo's worktree pool size (0: no pool, the kit itself)."""
    from crafty.lib import wt_pool
    return int(wt_pool.pool_size(repo) or 0)


from crafty.lib.guard_rules import _CommandRules, _FileRules, text_out   # noqa: E402  imports this module's helpers above


def changed_part(old, new):
    """The part of a rewritten command that differs, from a word's start, its middle cut past 200 chars (the agent has the rest: it typed it)."""
    a = osp.commonprefix([old, new])
    a = len(a) if new[len(a):len(a) + 1].isspace() else a.rfind(' ') + 1
    b = len(osp.commonprefix([old[a:][::-1], new[a:][::-1]]))
    b -= len(re.match(r'[\w./:\\-]*', new[len(new) - b:]).group())   # to the word's end
    mid = new[a:len(new) - b].strip()
    return ('... ' if a else '') + (mid if len(mid) <= 200 else f'{mid[:80]} ... {mid[-110:]}') + (' ...' if b else '')


class _Guard(_FileRules, _CommandRules):
    def __init__(self, hook, hooked=False):
        # hooked: the real hook's call. Any other (a script judging a command) leaves no trace: no log, count, board text, runtime lease or used decision
        self.in_ = hook if hooked else {**{k: v for k, v in hook.items() if k != 'session_id'}, 'judge': True}
        ti = hook.get('tool_input')
        self.ti = ti if isinstance(ti, dict) else {}
        self.tool = _s(hook.get('tool_name'))
        self.cmd = str(self.ti.get('command')) if self.ti.get('command') else ''
        if _ieq(self.tool, 'PowerShell'):   # ref-ok: the Claude Code tool name; Bash and Monitor run bash, where these are letters
            self.cmd = _plain_blanks(self.cmd)
        self.cmd_in = self.cmd
        self.raw = self.typed = None   # typed: the command as sent, while raw holds its inner commands or its second reading
        self.second, self.judged, self.waived = False, [], set()   # judged: the texts whose decision is used; waived: the no-task reasons logged
        self.rw_cmd, self.rw_why, self.rw_set, self.rw_prefix = None, [], {}, ''
        self.layout_note, self.cues = None, ''   # cues: the command's notes, a Monitor's answer shows them
        self.mr_seen, self.mr_end = {}, [0.0]   # check_push's MR lookups of this call, all readings: (folder, branch) -> (refusal, note); when their time is up
        self.off = []
        self.win = is_win()
        self.kc = config.effective() or {}
        self.conf = config.conf()
        self.kit_root = paths.KIT_DIR
        self.protected_rx = host.protected_branches(rx=True, any_=r'\S+')
        lg = git_common(_parent(_parent(K)))
        self.live = _parent(lg) if lg else None
        self.here = _s(hook.get('cwd')) or os.getcwd()
        self.live_ok = os.environ.get('KIT_LIVE_EDIT') == '1' or bool(re.search(r'''(^|[\s;])(\$env:)?KIT_LIVE_EDIT\s*=\s*['"]?1''', self.cmd, re.I))
        self.tn = 'Bash' if _ieq(self.tool, 'Bash') else 'PowerShell'   # ref-ok: the Claude Code tool name
        rt = paths.runtime_dir()
        self.rt_full = _full(rt).rstrip('\\/')
        self.rt_leaf = osp.basename(self.rt_full)
        self.ws_root = _parent(self.live if self.live else self.kit_root)
        self.state_dir = paths.MAP['stateDir'].strip('/\\')
        self.uh = osp.expanduser('~')
        self.main_roots = [_full(_s(r.get('checkout'))).rstrip('\\/') for r in (config.value('repos', []) or [])
                           if isinstance(r, dict) and r.get('checkout')]
        import tempfile
        tmp0 = ('/tmp', os.environ.get('TEMP'), os.environ.get('TMP'), tempfile.gettempdir() + os.sep)   # arch-ok: guard deny list
        self.tmp_roots = _uniq([y.rstrip('\\/') for x in tmp0 if x for y in (x, osp.realpath(x) if osp.isdir(x) else x)])   # real paths too (macOS /tmp = /private/tmp)
        wr = [self.ws_root, self.kit_root, rt, osp.dirname(paths.kit_path('tracking')), self.conf.repos_root] + list(self.conf.worktree_roots or []) \
            + self.main_roots + self.tmp_roots \
            + [re.sub(r'^~(?=[\\/]|$)', lambda m: self.uh, _s(x)) for x in _texts('guard.writeRoots')] \
            + [self.uh + '/.claude', self.uh + '/Downloads']
        self.write_roots = _uniq([f for f in ((_full(_s(x)) or '').rstrip('\\/') for x in wr if x) if f])
        self.wt_roots = [(_full(_s(x)) or '').rstrip('\\/') for x in (self.conf.worktree_roots or []) if x]
        self.place_fix = (f"agent files go under python -X utf8 {kit_cmd('dev')} dir -Agent <id> [-Item <task>] [-Name <file>] (work/agents/<id>/), evidence "
                          'under dir -Kind evidence -Item <task>; an owner-asked place: guard.writeRoots (rule write-place)')
        self.live_why = 'the live kit runs every agent: edit your kit worktree (crafty.py wt) and push; the coordinator pulls'

    # ---- answers: deny, rewrite, notes
    def deny(self, why):
        """Record a guard deny event to audit log and print JSON deny payload to stdout."""
        raise _Done(deny_hook(self.in_, self.tool, why, _s(self.typed or self.raw)))

    def set_rewrite(self, to, why):
        """A fix the guard knows exactly: the command runs rewritten (updatedInput); later rules still check the original."""
        cur = self.rw_cmd if self.rw_cmd is not None else self.cmd_in
        if to and not _ieq(to, cur):
            self.rw_cmd = to
            self.rw_why.append(why)

    def kit_command(self, text):
        """Every command of the line runs a kit script (cd, export, filters aside): its rewrite needs no prompt."""
        kr = (_full(self.kit_root) or '').replace('\\', '/').rstrip('/') + '/'
        base, kit = self.here, 0
        if re.search(r'\$\(|`|[<>]\(', strip_docs(text)):   # a substitution runs inside double quotes too
            return False
        safe = r'^(MSYS_NO_PATHCONV|MSYS2_ARG_CONV_EXCL|KIT_\w+|CLAUDE_\w+)='   # never PATH, PYTHON*, NODE_OPTIONS: they pick what runs
        for seg in split_command_segments(strip_docs(text), self.tn):
            m = re.match(SEG_RX, seg, re.I)
            if re.match(r'^\s*\d*\s*>?\s*$', seg) or not m:   # 2>&1 leaves '2>' and '1'
                continue
            pre = [x for x in re.split(r'\s+', m.group(1).strip()) if x]
            w0 = m.group(2).strip('\'"')
            rest = [x for x in re.split(r'\s+', m.group(3).strip()) if x]
            leaf = re.sub(r'\.exe$', '', re.sub(r'^.*[\\/]', '', w0).lower())
            if re.search(r'>\s*(?!/dev/null|\$null)[^\s&|]', seg, re.I):   # writes a file: the person's rules decide
                return False
            if any(not re.search(safe + r'|^(nohup|timeout|time|\d+[smh]?|-[\w-]+)$', x, re.I) for x in pre):
                return False
            if re.match(r'^\w+=', w0):
                if not re.search(safe, w0, re.I):
                    return False
                continue
            if leaf == 'export':
                if any(not re.search(safe, x, re.I) for x in rest):
                    return False
                continue
            if re.match(rf'^({CD_WORDS})$', leaf, re.I):
                to = self.guard_path(rest[0].strip('\'"'), base) if rest else None
                if to:
                    base = to
                continue
            if re.match(r'^(echo|printf|cat|ls|head|tail|grep|wc|cut|true|sleep|select-object|select-string|out-string|write-output|write-host)$', leaf):
                continue
            sp = None
            if re.search(r'\.(ps1|py|mjs)$', leaf):
                sp = w0
            elif re.match(r'^(pwsh|powershell|python[\d.]*|py|node)$', leaf):   # ref-ok: interpreters a typed command may start
                ri = 0
                while ri < len(rest) and rest[ri].startswith('-'):
                    if not re.match(r'^-(X|W|NoProfile|NonInteractive|NoLogo|ExecutionPolicy|File|u|B|I)$', rest[ri], re.I):   # --require, -e: code from elsewhere
                        return False
                    ri += 2 if re.match(r'^-(X|W|ExecutionPolicy)$', rest[ri]) else 1
                if ri < len(rest):
                    sp = rest[ri].strip('\'"')
            fp = self.guard_path(sp, base) if sp else None
            if not sp or not re.search(r'\.(ps1|py|mjs)$', sp, re.I) or not fp or \
                    not re.match('(?i)^' + re.escape(kr) + '(skills|kitlib|tests|workflows)/', fp.replace('\\', '/')):   # tracked kit scripts only
                return False
            kit += 1
        return kit > 0

    def caller_export(self, cmd, free):
        """What runs for cmd: with an empty input in front when it holds a < (the caller closes the input of every other call itself: a bare `cat > f` beside a heredoc waited for ever, 2026-12-30), and with its caller named."""
        shut = 'exec </dev/null; ' if free and self.tn == 'Bash' and '<' in cmd else ''
        return shut + self.caller_named(cmd, free)

    def caller_named(self, cmd, free):
        """cmd with the caller's transcript in front when it runs a kit entry script, else cmd; an inherited one is overwritten. A crew agent's: before any script or inline
        code, which may call the kit itself (_kit.decisions.caller). Not free (a person may be asked): as typed, since only an 'allow' can carry the change and it would skip the prompt."""
        runs = r'\b(bossy|crafty|kitbag)\.py\b' + (r'|(?i:\b(?:python[\d.]*|py|node|pwsh|powershell|(?:ba|z)?sh)\b|(?:^|[;&|(])\s*\.{0,2}/)' if _s(self.in_.get('agent_id')) else '')   # ref-ok: shells it may start
        if not free or 'transcript_path' not in self.in_ or not re.search(runs, cmd):
            return cmd
        from bossy.ctx_hook import transcript_of
        tx, sh = transcript_of(self.in_), self.tn == 'Bash' or _ieq(self.tool, 'Monitor')   # Monitor runs bash
        if not tx and _s(self.in_.get('agent_id')) and (main := _s(self.in_.get('transcript_path'))):   # its file is not there: named all the same, never as the main session
            tx = f"{re.sub(r'(?i)[.]jsonl$', '', main)}/subagents/agent-{self.in_['agent_id']}.jsonl"
        if re.search(r"['\r\n]", tx) or (not sh and re.match(r'(?is)(?:\s|<#(?:(?!#>).)*#>|#(?!requires)[^\n]*(?:\n|$))*(?:param\b|using\b|#requires|\[)', cmd)):   # ref-ok: PowerShell takes these only as the first line
            return cmd
        return f"{'export ' if sh else '$env:'}KIT_TRANSCRIPT='{tx}'; {cmd}"

    def gws_download(self, raw):
        """The deny text of a gws download that names no file, or a bare name from the kit root; else ''. Split into words, no long regex."""
        if 'files' not in raw or 'gws' not in raw.lower() and '$' not in raw:
            return ''
        from crafty.lib.guard_basetools import split_shell_statements
        from crafty.lib.guard_localenv import _words
        here = self.here
        for x in (y for st in split_shell_statements(re.sub(r'\\(?=\w)', '/', raw), 'Bash') for x in st for y in (x, *re.split(r'[$<]\(|`', x)[1:])):   # nested $( ) and <( ) too
            W = _words(x) if 'files' in x or 'cd ' in x else []
            while W and (W[0] in ('(', '{', 'then', 'do', 'else', 'if', '!', 'timeout', 'time', '&') or re.match(r'\w+=|\d+[smh]?$', W[0])):
                W = W[1:]
            if not W:
                continue
            if W[0] == 'cd' and len(W) > 1:
                here = resolve(W[1], here) or here
                continue
            if not re.match(r'(?i)(?:.*[\\/])?gws(?:\.exe|\.cmd)?$|\$\{?\w+\}?$', W[0].lstrip('(')) or 'files' not in W or W[0].lstrip('(')[:1] == '$' and 'drive' not in W:
                continue
            k = W.index('files')
            if not (' '.join(W[k + 1:k + 2]).lower() in ('export', 'delete') or re.search(r'''["']alt["']\s*:\s*["']media''', x)) or {'-h', '--help', '--dry-run'} & set(W):
                continue
            out = next((W[i + 1] if w in ('-o', '--output') and i + 1 < len(W) else w.partition('=')[2] for i, w in enumerate(W) if w.split('=')[0] in ('-o', '--output')), '')
            bare = out and not re.search(r'[\\/$%:~]', out) and any(r and osp.normcase(osp.abspath(here)) == osp.normcase(osp.abspath(r)) for r in (self.kit_root, self.live))
            if not out or bare:
                return 'gws: add -o <path from crafty.py dir -Agent <id> -Name <file>> (else download.<ext> lands in the working folder; a bare name in the kit root lands there)'
        return ''

    def send_rewrite(self, notes):
        """Emit Hook rewritten-command response if rewrite changed command text."""
        same = self.rw_cmd is None or self.rw_cmd == self.cmd_in
        h = self.in_
        bypass = _ieq(h.get('permission_mode'), 'by' + 'passPermissions')
        if same and not self.rw_set and not self.rw_prefix:   # a rewrite that changes nothing is not one
            if (to := self.caller_export(self.cmd_in, bypass)) != self.cmd_in:
                raise _Done(_j({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'allow', 'permissionDecisionReason': 'kit guard: the call names its agent to the kit script, its input is empty',
                                                       'updatedInput': dict(self.ti, command=to), **({'additionalContext': '\n'.join(notes)} if notes else {})}}))
            return
        said = '; '.join(x for x in _uniq(self.rw_why) if x)
        why = said if same else f"kit guard rewrote your command{f' ({said})' if said else ''}; it ran as: {self.rw_cmd}"   # whole in the log and a person's prompt
        note = re.sub(r'(?:; )?PYTHONUNBUFFERED=1 set: [^()]*\(script-fault timeout-silent\)', '', said).removeprefix('; ')   # the unbuffered variable asks nothing of the agent; none: the cut reports itself
        if note and not same:   # a cut is named in the reason
            part = changed_part(self.cmd_in, self.rw_cmd)
            note = 'kit guard: ' + note.replace('kit guard: ', '') + ('' if re.search(r'\| head -c |PYTHONUNBUFFERED=1 ', part) else f'; ran as: {part}')
        if h.get('session_id'):
            write_log('guard', 'rewrite', {'session': _s(h.get('session_id')), 'agentId': _s(h.get('agent_id')), 'tool': self.tool, 'why': why,
                                           'cmd': re.sub(r'[\r\n\t]+', ' // ', self.cmd_in)})
        ti = copy.deepcopy(self.ti)
        ti['command'] = self.cmd_in if same else self.rw_cmd   # its other fields (description, timeout) kept unless a rule set them
        ti = {k: v for k, v in dict(ti, **self.rw_set).items() if v is not None}
        # owner 2026-11-30: a kit command runs rewritten with no prompt in any mode; other commands: the person sees the rewrite
        dec = 'allow' if bypass or self.kit_command(ti['command']) else 'ask'
        ti['command'] = self.rw_prefix + ti['command']   # last: a later rewrite, built from the typed text, cannot drop it
        if dec == 'allow':
            ti['command'] = self.caller_export(ti['command'], True)
        raise _Done(_j({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': dec, 'permissionDecisionReason': why,
                                               'updatedInput': ti, 'additionalContext': '\n'.join(x for x in [note] + list(notes) if x)}}))

    # ---- paths: live clone, runtime kinds, write places
    def in_live(self, p, base):
        """p's path relative to the live kit checkout when inside it (never .git), else None."""
        if not self.live or not (f := resolve(p, base)):
            return None
        rel = _rel(self.live, f)
        if rel is not None and not re.match(r'^\.\.([\\/]|$)|^\.git([\\/]|$)', rel, re.I) and not is_rooted(rel):
            return rel

    def live_ignored(self, rel):
        """A git-ignored own worktree; git in .runtime hits the live clone."""
        ab = _jp(self.live, rel)
        if not osp.isdir(ab):
            return False
        top = _git_out('-C', ab, 'rev-parse', '--show-toplevel')
        if not top or _ieq(_full(top).rstrip('\\/'), _full(self.live).rstrip('\\/')):
            return False
        return _git('-C', self.live, 'check-ignore', '-q', '--', rel).code == 0

    def live_file(self, p, base):
        """True: p is a tracked (not git-ignored) file of the live kit outside its runtime and state folders."""
        own = '^(' + re.escape(self.rt_leaf) + '|' + re.escape(self.state_dir) + r')([\\/]|$)'
        rel = self.in_live(p, base)
        if rel and rel != '.' and not re.match(own, rel, re.I):
            return _git('-C', self.live, 'check-ignore', '-q', '--', rel).code == 1
        return False

    def full_of(self, p, base):
        """Resolve literal relative path p against base inside the kit, rejecting shell metacharacters."""
        f = resolve(p, base, r'[$%~*?<>|`]')
        return f.rstrip('\\/') if f else None

    def runtime_kind(self, tok, base):
        """.runtime path kind: kit (<kit>'s, $var, ~), stray (<= 2 folders deep, no kit), other."""
        f = self.full_of(tok, base)
        if not f or under(f, self.rt_full):
            return 'kit'
        up = _parent(f)
        r = _rel(self.ws_root, up)
        if under(up, self.ws_root) and len([x for x in re.split(r'[\\/]', r or '') if x != '.']) <= 2 and not osp.exists(_jp(up, 'kitlib/crafty/crafty.py')):
            return 'stray'
        return 'other'

    def runtime_kinds(self, seg, base):
        """Yield kit runtime store kinds mutated by command segment seg."""
        nn = seg.replace('\\', '/')
        if self.win:
            nn = re.sub(r'(?<![\w:])/([A-Za-z])/', r'\1:/', nn)
        out = []
        if re.search(re.escape(self.rt_full.replace('\\', '/')) + r'''(?=[/'"\s;|)]|$)''', nn, re.I):   # a kit path with spaces
            out.append('kit')
        for m in re.finditer(r'''(?i)(?<![\w.-])[^\s'"=]*(?<![\w.-])''' + re.escape(self.rt_leaf) + r'''(?=[\\/'"\s;|)]|$)''', seg):
            out.append(self.runtime_kind(m.group(0), base))
        return out

    def main_scratch(self, p, base):
        """Scratch at a shared main checkout's top (repos[].checkout)."""
        full = resolve(p, base) if self.main_roots else None
        return bool(full) and _parent(full).lower() in [x.lower() for x in self.main_roots] and not osp.exists(full)

    def stray_write(self, p, base):
        """Files at a drive root or outside every root."""
        if not p or re.search(r'[$%*?<>|`]|^[A-Za-z]:(?![\\/]|$)|^(nul|-)$|^[\\/]dev[\\/](null|stderr|stdout|tty)$', p, re.I):
            return None
        # Windows "/x" outside Git Bash = the cwd drive's root (2026-11-22: a test wrote D:\one.txt); in Git Bash, the Git install dir
        drive_rel = self.win and bool(re.match(r'^[\\/](?![\\/]|[A-Za-z]([\\/]|$))', p))
        if drive_rel and (_ieq(self.tool, 'Bash') or not base):
            return None
        p = re.sub(r'^~(?=[\\/]|$)', lambda m: self.uh, p)
        if drive_rel:
            p = _path_root(_full(base)).rstrip('\\/') + p
        f = resolve(p, base, None)
        if not f:
            return None
        r0 = _path_root(f)
        if len(f) > len(r0):
            f = f.rstrip('\\/')
        par = osp.dirname(f) if len(f) > len(r0) else None
        if any(under(f, wr) for wr in self.write_roots):
            return None
        if not par or _ieq(par, r0):
            return 'writes at a drive root'
        if not osp.exists(f) and not git_common(par):
            return 'is a new file outside the workspace and every repo'
        return None

    def hint(self, text):
        """A line the agent reads next to the call that runs (each once)."""
        self.layout_note = '\n'.join(_uniq([*(self.layout_note or '').split('\n'), text])).strip()

    def main_checkout_why(self, p, base):
        """The refusal of an agent's edit of a file in a repo's main checkout (no worktree of it), else None."""
        mf = self.full_of(p, base) if _s(self.in_.get('agent_id')) else None
        if mf and not any(under(mf, w) for w in self.wt_roots) and (mr := next((r for r in self.main_roots if under(mf, r)), None)):
            return f'is in the main checkout {mr}: lease a worktree first (crafty.py wt lease) and edit there'

    def rule_file_why(self, p, base):
        """The refusal of an agent's write of a file that holds the safety rules (git hooks and config, the user's Claude settings, the kit's settings layers), else None."""
        if not _s(self.in_.get('agent_id')) or not re.search(r'(?i)hooks|config|settings|\.json', _s(p)):
            return None
        f = self.full_of(re.sub(r'^~(?=[\\/])', lambda m: self.uh, p), base)
        if not f or any(under(f, x) for x in [self.rt_full, *self.tmp_roots] if x):
            return None
        n, home = f.replace('\\', '/').lower(), _full(self.uh).replace('\\', '/').lower()
        from crafty import guard_client
        layer = any(_ieq(f, _full(x)) for x in config.layer_files(self.live or None))
        if re.search(r'/\.git/(?:hooks/|config$)', n) or n.startswith(home) and re.fullmatch(r'/(?:\.claude/settings[\w.-]*\.json|\.gitconfig|\.config/git/config)', n[len(home):]) \
                or self.live and _ieq(f, _jp(self.live, 'settings.local.json')):
            return "holds rules every session runs under: only the owner changes it; needed: bossy.py board msg -To coordinator -Kind question (rule rule-file)"
        if layer and not guard_client.private_reader(self.in_):   # a kitty sets up a kit: not every value has a verb
            return 'holds the kit settings: they change through kitbag.py settings set <key> <value>, or ask the coordinator (rule rule-file)'

    def write_place_why(self, p, base, bare=False):
        """The refusal of a write in a main checkout or outside the workspace, else None; an odd place inside the workspace: a hint (owner 2026-12-27).
        bare: a shell's bare word (no / or .): no drive-root check."""
        odd = f'is a {self.rt_leaf} outside the kit (a relative path from the wrong folder)' if 'stray' in self.runtime_kinds(f' {p}', base) else None
        if self.main_scratch(p, base):
            return 'is a new file at the top of a shared main checkout'
        # a crew agent edits in a leased worktree, never a main checkout (lesson 2026-12-05: edits made before the lease)
        if self.tool in ('Edit', 'Write', 'MultiEdit', 'NotebookEdit') and (why := self.main_checkout_why(p, base)):
            return why
        # only worktrees and slots live in a worktree root (2026-11-27: ~30 scratch scripts and 3 stray folders in .kit-worktrees)
        wf = self.full_of(p, base)
        if wf:
            for wr in self.wt_roots:
                if not under(wf, wr) or _ieq(wf, wr):
                    continue
                top = _jp(wr, re.split(r'[\\/]', _rel(wr, wf))[0])
                if _ieq(top, wf) and not osp.isdir(wf):
                    odd = f'is a loose file in the worktree root {wr} (only worktrees live there)'
                if not _ieq(top, wf) and not osp.exists(_jp(top, '.git')):
                    odd = f'is in {top}, a folder of the worktree root that is no worktree'
            # only layout folders live at the runtime and work roots (2026-12-04: ~60 agent logs there, no owner, never swept)
            par, rmap = _parent(wf), paths.MAP.get('runtime') or {}
            wk, segs = _s(rmap.get('work') or 'work/').strip('/'), [_s(v).strip('/').split('/') for v in rmap.values()]
            ok = {s[0].lower() for s in segs} if _ieq(par, self.rt_full) else \
                {s[1].lower() for s in segs if len(s) > 1 and _ieq(s[0], wk)} if _ieq(par, _jp(self.rt_full, wk)) else None
            if not bare and ok is not None and not osp.isdir(wf) and osp.basename(wf).lower() not in ok:
                odd = f'is no kit place at {par} (only kit folders live there)'
        why = None if bare else self.stray_write(p, base)
        if odd and not why:
            self.hint(f'kit guard: {p} {odd}: {self.place_fix}')
        return why

    def off_layout(self, p, base):
        """Runtime / state writes need a _paths name (guard.layout)."""
        p = resolve(p, base)
        if not p:
            return []
        out = []
        for root, kind in ((paths.runtime_dir(), 'runtime'), (osp.dirname(paths.kit_path('tracking')), 'durable')):
            rel = _rel(root, p)
            if rel is None:
                continue
            rel = rel.replace('\\', '/')
            if re.match(r'^\.\.(/|$)|^\.$', rel) or is_rooted(rel):
                continue
            vals = [_s(v).rstrip('/') for v in (paths.MAP.get(kind) or {}).values()]
            if not [v for v in vals if _ieq(rel, v) or (v.lower() not in ('work', 'cache', 'logs') and rel.startswith(f'{v}/'))]:
                out.append(f'{kind}/{rel}')
        return out

    def layout_check(self):
        """Verify live kit layout invariant before running write guards."""
        if not self.off:
            return
        lw = f"kit layout: {', '.join(_uniq(self.off))} is no kit place: {self.place_fix}"
        if _ieq(config.setting('guard.layout', 'warn'), 'block'):
            self.raw = f"{self.tool} {' '.join(self.off)}"
            self.deny(lw)
        if self.in_.get('session_id'):
            write_log('guard', 'warn', {'session': _s(self.in_.get('session_id')), 'tool': self.tool, 'why': lw})
        self.hint(lw)

    def path_notes(self):
        """The edited file's path notes (_kit.notes.inject_path; a Read: guard_client.path_notes); never blocks an edit."""
        f, sid = _s(self.ti.get('file_path') or self.ti.get('notebook_path')), _s(self.in_.get('session_id'))
        if not f or not sid:
            return ''
        try:
            from _kit import notes
            return notes.inject_path(f, f"{sid}-{_s(self.in_.get('agent_id')) or 'main'}", _s(self.in_.get('agent_type')))
        except Exception:
            return ''

    def cue_notes(self):
        """The notes this command calls for (_kit.notes.inject_cue), once per agent; one marked ! refuses the command once: read first."""
        sid = _s(self.in_.get('session_id'))
        if not sid:
            return ''
        try:
            from _kit import notes
            who = f"{sid}-{_s(self.in_.get('agent_id')) or 'main'}"
            notes.add_roles(who, self.raw)
            txt, hard = notes.inject_cue(self.raw, who, _s(self.in_.get('agent_type')), call=_s(self.in_.get('tool_use_id')), runs=text_out(self.raw) if self.tool == 'Bash' else '')
        except Exception:
            return ''
        if hard:
            from crafty import guard_client   # no repeat count: the resend is wanted
            write_log('guard', 'cue', {'session': sid, 'agentId': _s(self.in_.get('agent_id')), 'tool': self.tool, 'cmd': self.raw[:300]})
            raise _Done(guard_client.deny_json(f'kit guard: read this first, then send the same command again if it still fits.\n{txt}'))
        return txt

    def guard_path(self, word, base):
        """Normalize word as a file path inside base for guard rule checks."""
        if not word or re.search(r'[$*?<>|`]', word):
            return None
        return resolve(re.sub(r'^~(?=[\\/]|$)', lambda m: self.uh, word), base, None)

    # ---- adapters: rule modules last (script-faults after bans): notes only follow commands that run
    def run_adapters(self):
        """Evaluate registered `guard` adapters (deployed-env, large-writes, secrets, full-tests, etc.)."""
        from _kit import adapters
        for mod in ('crafty.lib.guard_scripts', 'crafty.lib.guard_basetools', 'crafty.lib.guard_localenv', 'crafty.lib.runtimes', 'bossy.lib.guard_sendmessage'):
            try:
                __import__(mod)
            except ImportError:
                pass
        load_guard_adapters()
        rules = adapters.ADAPTERS.get('guard', {}) or {}
        ad_raw = self.rw_cmd if self.rw_cmd is not None else self.raw
        ad_cmd = strip_data(self.rw_cmd) if self.rw_cmd is not None else self.cmd
        notes = []
        if self.tn == 'Bash' and 'script-faults' in rules:   # ref-ok: the Claude Code tool name
            from crafty.lib import guard_shell
            guard_shell.bash_parse_ahead(ad_raw)
        from _kit.steps import step as kit_step
        for name in sorted(rules, key=lambda k: k == 'script-faults'):
            check = (rules[name] or {}).get('check')
            if not check or kit_step(f'steps.guard.{name}', cfg=self.kc if isinstance(self.kc, dict) else {}) == 'off':   # a rule's leaf (class c rules never go off)
                continue
            a = {'cmd': ad_cmd, 'raw': ad_raw, 'config': self.kc, 'hook': self.in_, 'rw': self.rw_cmd if self.rw_cmd is not None else self.cmd_in, 'typed': self.judged}
            why = check(a, None) if _two_args(check) else check(a)   # runtimes registered fn(a, verb)
            if isinstance(why, dict):
                if why.get('prefix'):
                    # the second reading rewrites nothing: a search only it sees has no leave-outs, so it stays refused
                    if self.second and any(f not in self.rw_prefix for f in re.findall(r'function \w+ ', why['prefix'])):
                        self.deny('kit guard: this search, inside a loop or block, would show a file with secrets: only the coordinator and kitty read it (rule private-file): name a smaller folder')
                    self.rw_prefix = why['prefix']
                    self.rw_why = _uniq(self.rw_why + [why.get('why')])
                elif why.get('note'):
                    notes.append(why['note'])
                elif why.get('rewrite') or why.get('set'):
                    self.set_rewrite(why.get('rewrite'), why.get('why'))
                    if why.get('set'):
                        self.rw_set.update(why['set'])
                        self.rw_why = _uniq(self.rw_why + [why.get('why')])
            elif why:
                self.deny(str(why))
        return notes

    # ---- run: the rules in their fixed order
    def run(self):
        """Run all guard checks in sequence for the captured hook invocation."""
        self.check_edits()
        if not self.cmd:
            self.layout_check()
            ctx = '\n'.join(x for x in (self.layout_note, self.path_notes()) if x)
            if ctx:
                raise _Done(_j({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'additionalContext': ctx}}))
            return None
        if re.search(r'(?:(?:\r\n|\r(?!\n)|\n)[^\S\r\n]*){100}', self.cmd):   # param-ok: every rule reads such a run from each of its lines, 20,000 take minutes; logged calls have 80 at most
            self.deny('kit guard: over 100 empty lines or carriage returns in a row: take them out and send the command again')
        # quoted text and heredocs are data
        self.raw = self.cmd
        self.cmd = strip_data(self.cmd)
        self.host_clis = host.host_cli()
        self.hc_exe = '|'.join(_uniq([re.escape(_s(c.get('exe'))) for c in self.host_clis if c.get('exe')]))
        self.hc_noun = '|'.join(_uniq([re.escape(_s(c.get('noun'))) for c in self.host_clis if c.get('noun')]))
        self.hl = "GUI windows on the owner's screen are not allowed (headless rule)."
        self.raw = self.bare_git(self.raw)
        self.cmd = strip_data(self.raw)
        self.check_deletes()
        self.check_git()
        self.check_msys()
        # a reviewer's flow --impact never writes the author's branch receipt, the commit gate's input (lesson 2026-12-06)
        cur = self.rw_cmd if self.rw_cmd is not None else self.cmd_in
        if _ieq(_s(self.in_.get('agent_type')), 'revy'):   # each flow call, up to its redirect or the next command
            to = re.sub(r'kitbag\.py\S*\s+flow\b[^;&|\r\n]*?--impact[^;&|\r\n]*?(?=\s+\d?>|\s*[;&|\r\n]|$)',
                        lambda m: m.group(0) if '--no-receipt' in m.group(0) else m.group(0) + ' --no-receipt', cur)
            self.set_rewrite(to, '--no-receipt added: a reviewer\'s impact query writes no receipt (rule review-receipt)')
        # Git for Windows opens help in the owner's browser
        if self.win and re.search(r'(?m)(^|[;&|({\n]|\$\()\s*(\S*[\\/])?git(\.exe)?\s+((-C|-c)\s+\S+\s+)*(help\s+(?!-[ag]\b)\S|[\w-]+\s+([^|;&\r\n]*\s)?--help\b)', self.cmd, re.I):
            self.deny("git help <cmd> / git <cmd> --help opens the manual in the owner's browser on Windows: use git <cmd> -h (usage in the terminal)")
        self.check_adb()
        # gws writes download.<ext> into the cwd without -o (a testing doc landed in the kit root twice)
        if why := self.gws_download(self.raw):
            self.deny(why)
        if self.in_.get('agent_id') and any(not re.search(r'(?i)\s--?agent\b|\s(?:-h|--?help|-\?)(?=\s|$)', m.group(1)) for m in re.finditer(
                r'''(?m)(?:^|[;&|(]\s*)(?:(?:\w+=[^\s"';&|]*|timeout\s+\S+|then|do)\s+)*python\S*\s+(?:-X\s*utf8\s+|-u\s+)*(?:"[^"\r\n]*envy\.py"|'[^'\r\n]*envy\.py'|[^\s"';&|]*envy\.py)\s+'''
                r'''(?:localenv\s+|-Env\s+\S+\s+)?use\b((?:\\\r?\n|'[^']*'|"[^"]*"|[^|;&\r\n'"])*)''', self.raw)):
            self.deny('kit guard: envy.py use from a subagent needs -Agent <your id>: without it the lease is "main"\'s, never reclaimed, and the release train waits on it')
        ds = self.find_drive_search(self.raw, self.tn)
        if ds:
            self.deny(f'kit guard: that {ds[0]} searches a whole drive ({ds[1]}): it runs for hours at full CPU and outlives you (an orphaned find / starved every '
                      'local-env start). Search a scoped path: the Glob / Grep tools on the repo, the kit or ~/.claude (e.g. Glob **/SKILL.md in ~/.claude/skills), '
                      'or name the folder (find <repo> -name x).')
        if self.hc_exe and re.search(r'(?m)(^|[;&|({\n]|\$\()\s*(\S*[\\/])?(' + self.hc_exe + r')(\.exe)?\s+'
                                     r'(browse\b(?![^|;&\r\n]*\s(-n|--no-browser)\b)|(?!(run|workflow)\s)[^|;&\r\n]*\s(--web|-w)(?=[\s=;|&)]|$))', self.cmd, re.I):
            self.deny(f"the git-host CLI's --web, -w and browse open the owner's browser: read it in the terminal (its view verb, --json). {self.hl}")
        self.check_merges()
        self.check_open()
        self.check_hooks()
        self.check_push()
        self.check_live_writes()
        self.check_heavy()
        bg = self.bg_note()
        notes = self.run_adapters()
        self.check_inner()
        if self.second:
            return None
        self.check_wide_search()
        self.check_hash()
        self.layout_check()
        self.cues = self.cue_notes()
        notes = [x for x in notes + [self.layout_note, *(v[1] for v in self.mr_seen.values()), bg, self.cues] if x]
        self.send_rewrite(notes)
        if notes:
            raise _Done(_j({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'additionalContext': '\n'.join(notes)}}))
        return None

    def bare_git(self, text):
        """text with a quoted full path of git or a git-host CLI at a command's start cut to its name: a rule reads quoted text as data.
        PowerShell: Start-Process git as the git call it starts."""   # ref-ok: the shell whose launcher it is
        if _ieq(self.tool, 'PowerShell'):   # ref-ok: the tool name
            text = re.sub(r'''(?i)\b(?:Start-Process|saps)\s+(?:-FilePath\s+)?["']?git(?:\.exe)?["']?(?=\s)(?:\s+-(?:ArgumentList|Args)\b)?([^;|\n]*)''',
                          lambda m: 'git ' + re.sub(r'''["',@()]+''', ' ', m[1]), text)
        if not re.search(r'''(?i)[\\/](?:git|''' + (self.hc_exe or 'git') + r''')(?:\.exe)?["']''', text):
            return text
        return re.sub(r'''(?im)((?:^|[;&|({!]|\b(?:do|then|else|if|elif|while|until|time|env|command|exec|nohup|sudo)\b|\s\w+=\S*|^\w+=\S*)\s*)(["'])[^"'\n]*[\\/]((?:git|'''
                      + (self.hc_exe or 'git') + r''')(?:\.exe)?)\2(?=\s|$)''', r'\1\3', text)

    def check_adb(self):
        """No adb kill-server."""
        if re.search(r'\badb(\.exe)?\b[^|;&]*\bkill-server\b', self.cmd, re.I):
            self.deny('Never adb kill-server: it drops every lane other agents test on. Reconnect your phone only (adb -s <serial> ...) or ask the lead (phoney.py avd reset).')

    def check_hooks(self):
        """No commit or push past the hooks."""
        if re.search(r'--no-verify|core\.hooksPath=|GIT_CONFIG_KEY_\d+=.?core\.hooksPath|kit-no-hooks|HUSKY=0|SKIP_HOOKS', self.cmd, re.I) or self.sets_hooks_path() or \
                re.search(r'\bgit\b[^|;&\r\n]*(?<![\w./-])commit(?![\w./-])[^|;&\r\n]*\s-[a-zA-Z]*n[a-zA-Z]*(?=\s|$)', self.cmd, re.I):
            self.deny(f"Hooks must run: commit with {kit_cmd('dev')} wt commit; fix what the hook reports. A pick a formatter hook rewraps, with the owner's word: wt commit -ExactPick <source sha> -Decision <id>.")

    def sets_hooks_path(self):
        """True for a git config that sets or drops core.hooksPath, in a repo or for the whole laptop; reading it is free."""
        if not re.search(r'(?i)hookspath|(?:remove|rename)-section', self.raw):
            return False
        if any('--get' not in m[0] for m in re.finditer(r'''(?i)\b(?:system|popen|run|call|check_call|check_output|getoutput|(?:exec|spawn|execFile)(?:Sync)?)\([^\n]*?\bgit\b[^\n]*?\bconfig\b[^\n]*?core\.hookspath['"]?[\s,]+(?!\d?[|&;<>])['"]?[^\s'"\])]''', self.raw)):
            return True   # inline Python or Node
        for w, *_ in self.shell_commands():
            if not (w and re.fullmatch(r'(?i)(?:.*[\\/])?git(?:\.exe)?', w[0])):
                continue
            pre = w[:next((k for k, x in enumerate(w) if k and x[:1] != '-' and w[k - 1] not in ('-c', '-C', '--config-env', '--git-dir', '--work-tree', '--namespace')), len(w))]   # git's own options: a -c after the verb is the verb's (git grep -c)
            if any(re.match(r'(?i)core\.hookspath(?:=|$)', y) for x, y in zip(pre, pre[1:]) if x in ('-c', '--config-env')) or any(re.match(r'(?i)--config-env=core\.hookspath=', x) for x in pre):
                return True
            if 'config' not in w:
                continue
            a = w[w.index('config') + 1:]
            if {'--remove-section', '--rename-section', 'remove-section', 'rename-section'} & set(a) and 'core' in a:
                return True
            at = next((k for k, x in enumerate(a) if x.lower() == 'core.hookspath'), None)
            if at is not None and not {'get', '--get', '--get-all', '--get-regexp'} & set(a) and ({'unset', '--unset', '--unset-all'} & set(a) or [x for x in a[at + 1:] if x[:1] != '-']):
                return True
        return False

    def check_inner(self):
        """The delete, git, merge, push, hook, live-write, kill, deploy and SQL rules once more, over the commands inside loops, blocks,
        functions and one-line shell strings (guard_unwrap). It only adds a refusal: what main's pass left (command, notes) is put back;
        for text that cannot be read, and out of git calls or time, its answer stands."""
        from crafty.lib import guard_unwrap
        first = guard_unwrap.unwrap(self.raw, self.tn != 'Bash', self.here)
        for flat in (first, guard_unwrap.unwrap(self.raw, self.tn != 'Bash', self.here, more=True)):
            if flat:
                self.judge_flat(flat)

    def judge_flat(self, flat):
        """check_inner's rules over one reading's lines; what the pass before left is put back."""
        was, sent = (self.raw, self.cmd, self.off, self.layout_note), self.typed
        self.judged = [*self.judged, self.raw]
        flat = self.bare_git(flat)
        self.typed, self.raw, self.cmd, self.off = sent or self.raw, flat, strip_data(flat), []
        _git_left[:] = [60, time.monotonic() + 5]
        try:
            self.judge_lines(flat)
        except _Spent:
            pass
        finally:
            _git_left.clear()
            self.raw, self.cmd, self.off, self.layout_note = was
            self.judged.append(flat)
            self.typed = sent

    def check_hash(self):
        """Every rule once more over the command with the # that starts no comment as a letter (hash_letters). It only adds a refusal:
        the first reading's answer stands, so a quote after such a # hides nothing that was refused before."""
        text = hash_letters(self.cmd_in, 'ps' if _ieq(self.tool, 'PowerShell') else 'sh')   # ref-ok: the Claude Code tool name
        if text != self.cmd_in:
            x = _Guard(dict(self.in_, tool_input=dict(self.ti, command=text)), True)   # in_ says already who calls
            x.typed, x.second, x.judged, x.waived, x.rw_prefix = self.cmd_in, True, [self.cmd_in, *self.judged], self.waived, self.rw_prefix
            x.mr_seen, x.mr_end = self.mr_seen, self.mr_end
            x.run()

    def judge_lines(self, flat):
        """check_inner's rules over its lines: those that ask no git first, the one that uses up a decision last."""
        from crafty.lib import guard_basetools as gb, guard_localenv as gl
        a = {'cmd': self.cmd, 'raw': flat, 'config': self.kc, 'hook': self.in_, 'rw': flat, 'typed': self.judged}
        self.check_adb()
        self.check_hooks()
        if why := gl._sql_cli(a):
            self.deny(why)
        shown = gl._untested(sent := self.typed or flat)
        if shown == sent:
            shown = flat
        else:   # unwrapped once more: its lines lose a repeated command, their order and the 2 of 2>
            from crafty.lib import guard_unwrap
            shown = '\n'.join(filter(None, (guard_unwrap.unwrap(shown, self.tn != 'Bash', self.here, more=m) for m in (False, True)))) or shown
        bare = strip_data(shown)
        if (gl._TOKEN_PRINT.search(self.cmd) or gl._env_print(bare, shown, lifted=True)) and (why := gl.check_secrets(dict(a, cmd=self.cmd + '\n' + bare if gl._TOKEN_PRINT.search(self.cmd) else bare, raw=''))):   # bash -c "gh auth token"
            self.deny(why)
        kills = '\n'.join(re.findall(r'(?im)^(?:p?kill|killall|taskkill|stop-process)(?:\.exe)?\s[^$%\n]*$', flat))   # arch-ok: matches agents' commands; $P, %1: the typed text shows whose it is
        if kills and gb.base_mode('kill') == 'on' and (why := gb.kill_why(kills, self.tn != 'Bash', self.here)):
            self.deny(f'kit guard: {why}: {gb.KILL_HOW} (base-tool kill)')
        for check in (self.check_merges, self.check_deletes, self.check_live_writes, self.check_git, self.check_push):
            check()
        if why := gl.check_deployed_env(a):
            self.deny(str(why))
        self.check_heavy()   # a build in a shell string needs the gate too


def judge(command, cwd, tool='Bash', agent_type='devy', **tool_input):
    """What the guard answers an agent's command, for scripts and reviews: (deny / allow / ask or '', the reason, the rewritten command or ''). Nothing runs, no trace is left. A ! note's refusal (once per agent) is not in it."""
    try:
        _Guard({'tool_name': tool, 'cwd': str(cwd), 'agent_type': agent_type, 'agent_id': 'a', 'permission_mode': 'by' + 'passPermissions', 'tool_input': {'command': command, **tool_input}}).run()
    except _Done as d:
        o = json.loads(d.out)['hookSpecificOutput']
        return o.get('permissionDecision', ''), o.get('permissionDecisionReason') or o.get('additionalContext') or '', (o.get('updatedInput') or {}).get('command', '')
    return '', '', ''


# ---- entry: crafty.py guard
@cli.quiet
def guard(*, json_=''):
    """PreToolUse hook: the hook input (-Json or stdin) -> a deny / rewrite / note JSON on stdout, or nothing."""
    text = json_ or ('' if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read())
    if not str(text).strip():
        return 0
    try:
        hook = json.loads(text)
    except ValueError:
        one = re.sub(r'[\r\n\t]+', ' ', str(text))[:300]
        write_log('guard', 'deny', {'why': 'malformed hook input', 'cmd': one})
        print(_j({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                         'permissionDecisionReason': 'kit guard: hook input not JSON (logged: bossy.py audit); retry'}}))
        return 0
    _git_seen['on'] = True
    try:
        _Guard(hook if isinstance(hook, dict) else {}, True).run()
    except _Done as d:
        print(d.out)
    finally:
        _git_seen.clear()
        _git_seen['on'] = False
    return 0
