"""guard.py: the PreToolUse guard: a deny, a rewrite, a note or nothing per tool call (port of crafty.py Invoke-Guard
L1117-1869). The rule modules (guard_scripts, guard_localenv, runtimes; org rules in adapters/*.py) import the pure helpers below.
Usage: crafty.py guard [-Json <hook input>]   (stdin otherwise)
Exit codes: 0 always (a deny is JSON on stdout)
Sections: L24 helpers · L176 shell parse · L229 ps parse · L435 guard state · L1903 entry"""
import copy, json, os, re, sys, time
import os.path as osp

from _kit import cli, config, host, paths, proc
from _kit.config import uniq as _uniq
from _kit.log import write_log

K = osp.dirname(osp.dirname(osp.abspath(__file__)))   # skills/crafty ($PSScriptRoot)
_KIT_CMD = {'dev': 'kitlib/crafty/crafty.py', 'devtools': 'kitlib/crafty/devtools.py', 'orch': 'kitlib/bossy/bossy.py',
            'qa': 'kitlib/pokey/pokey.py', 'local': 'kitlib/envy/envy.py', 'kitbag': 'kitlib/bossy/kitbag.py'}
# shell text -> command segments; SEG_RX groups: 1 = prefix words, 2 = command word, 3 = rest (use with re.I)
SEG_RX = (r'''(?s)^\s*((?:(?:\w+=(?:"[^"]*"|'[^']*'|[^\s"'])*|do|then|else|elif|time|exec|nohup|env|xargs|timeout|command|sudo|\{|!|\d+[smh]?|-\S+)\s+)*)'''
          r'''("[^"]+"|'[^']+'|[^\s"']+)(.*)$''')
_HD_RX = r'''(?ms)<<-?\s*(['"]?)(\w+)\1([^\n]*)\n(.*?)^\s*\2\s*$'''
_SHELL_C = r'''\b(?:(?:ba|z|da)?sh|pwsh|powershell)(?:\.exe)?\s+(?:-\S+\s+)*?-(?:c|Command)\s+(?:"((?:[^"\\]|\\.)*)"|'([^']*)')'''   # ref-ok: a typed shell -c / -Command payload
_DOC_RX = r'\.(md|txt|jsonl?|html?|log|csv|xml|ya?ml|ini|toml|cfg|conf|sql|pdf|docx?|xlsx?|pptx?|png|jpe?g|gif|svg)$'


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


def _s(v):
    return '' if v is None else str(v)


def is_rooted(p):
    """[IO.Path]::IsPathRooted: Windows \\x, /x, X:...; else /x."""
    p = p or ''
    return bool(re.match(r'^([\\/]|[A-Za-z]:)', p)) if os.name == 'nt' else p.startswith('/')


def drive_path(p):
    """Git Bash /d/x = D:/x on Windows only; elsewhere /d/x is a real path (rule msys-path)."""
    return re.sub(r'^[\\/]([A-Za-z])(?=[\\/]|$)', r'\1:', p or '') if is_win() else (p or '')


def _jp(a, b):
    """Join-Path."""
    return (a or '').rstrip('\\/') + os.sep + (b or '').lstrip('\\/') if a else b


def _full(p):
    """GetFullPath; None on failure."""
    try:
        return osp.abspath(p) if p else None
    except (ValueError, OSError, TypeError):
        return None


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


def _git(*args, timeout=20):
    return proc.git('', *args, timeout=timeout)


def _git_out(*args):
    r = _git(*args)
    return r.out.strip() if r.code == 0 else ''


# ---- shell parse: docs and data stripped, segments
def strip_docs(t):
    """Heredoc bodies (not fed to a shell) and here-strings are data."""
    def hd(m):
        return m.group(0) if re.search(r'\b(ba|z|da)?sh\b|pwsh|powershell', m.group(1), re.I) else m.group(1) + '<<heredoc'   # ref-ok: a heredoc fed to a typed shell
    t = re.sub(r'''(?ms)^([^\n]*?)<<-?\s*(['"]?)(\w+)\2[^\n]*\n.*?^\s*\3\s*$''', hd, t or '')
    return re.sub(r'''(?s)@'\r?\n.*?\r?\n'@|@"\r?\n.*?\r?\n"@''', '""', t)


def strip_data(t, bash=False):
    """strip_docs, then every quoted string emptied; bash: an escaped char outside quotes ('\\'' idiom, \\\\) stays a literal (2026-12-08)."""
    esc = r'''\\[\\"']|''' if bash else ''
    return re.sub(esc + r'''"(?:[^"\\]|\\.)*"|'[^']*\'''', lambda m: m.group(0) if m.group(0)[0] == '\\' else '""', strip_docs(t))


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
        if ch in ('"', "'"):
            quote = ch
            sb.append(ch)
            i += 1
            continue
        if ch == '#' and tool == 'Bash' and (not sb or sb[-1].isspace()):   # a shell comment runs nothing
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


def _ps_parse(text):
    """-> (commands, sets) | None; a command = [(kind, value, text, pos)]; sets = [(var lower, pos, rhs text)]."""
    s = text or ''
    n = len(s)
    cmds, sets = [], []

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
            if c.isspace() or c in ';|&)}<>' or (c == '(' and i > st and first not in '$[') or (c == '{' and i > st and first not in '$@') \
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
            if c in ' \t\r':
                i += 1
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
                    while i < n and s[i] in ' \t':
                        i += 1
                    if i < n and s[i] not in ';|&\n)}':
                        i = read_word(i)[0]
                continue
            if c in '({' or (c in '$@' and s[i + 1:i + 2] == '('):
                start()
                st, j = i, i + (1 if c in '({' else 2)
                i = parse(j, '}' if c == '{' else ')')
                while i < n and not s[i].isspace() and s[i] not in ';|&)}<>(':   # .Member / [i] after a paren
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


def _is_kit_repo(repo, kit=None):
    """True: -Repo names the kit (its path, or its folder name relative to wherever the command runs)."""
    kit = kit or config.conf().kit
    leaf = lambda p: re.split(r'[\\/]', str(p).rstrip('\\/'))[-1].lower()
    return bool(kit) and leaf(repo) == leaf(kit)


def _pool_size(repo):
    """Get-KitPoolSize (lib/wt_pool.py L323)."""
    from crafty.lib import wt_pool
    fn = getattr(wt_pool, 'pool_size', None)
    if fn:
        return int(fn(repo) or 0)
    # _kit gap: wt_pool.pool_size not ported yet
    from _kit import params
    try:
        if osp.exists(repo) and osp.samefile(repo, config.conf().kit):
            return 0
    except OSError:
        pass
    leaf = re.split(r'[\\/]', str(repo).rstrip('\\/'))[-1]
    v = host.repo_conf(leaf, 'poolSize', None)
    try:
        return int(v) if v is not None else int(params.num('pool.size', None, leaf))
    except (TypeError, ValueError):
        return 0


class _Guard:
    def __init__(self, hook):
        self.in_ = hook
        ti = hook.get('tool_input')
        self.ti = ti if isinstance(ti, dict) else {}
        self.tool = _s(hook.get('tool_name'))
        self.cmd = str(self.ti.get('command')) if self.ti.get('command') else ''
        self.cmd_in = self.cmd
        self.raw = None
        self.rw_cmd, self.rw_why = None, []
        self.layout_note = None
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
        self.tmp_roots = _uniq([x.rstrip('\\/') for x in ('/tmp', os.environ.get('TEMP'), os.environ.get('TMP'), tempfile.gettempdir() + os.sep) if x])   # arch-ok: guard deny list
        wr = [self.ws_root, self.kit_root, rt, osp.dirname(paths.kit_path('tracking')), self.conf.repos_root] + list(self.conf.worktree_roots or []) \
            + self.main_roots + self.tmp_roots \
            + [re.sub(r'^~(?=[\\/]|$)', lambda m: self.uh, _s(x)) for x in (config.setting('guard.writeRoots', []) or [])] \
            + [self.uh + '/.claude', self.uh + '/Downloads']
        self.write_roots = _uniq([f for f in ((_full(_s(x)) or '').rstrip('\\/') for x in wr if x) if f])
        self.wt_roots = [(_full(_s(x)) or '').rstrip('\\/') for x in (self.conf.worktree_roots or []) if x]
        self.place_fix = (f"agent files go under python -X utf8 {kit_cmd('dev')} dir -Agent <id> [-Item <task>] [-Name <file>] (work/agents/<id>/), evidence "
                          'under dir -Kind evidence -Item <task>; an owner-asked place: guard.writeRoots (rule write-place)')
        self.live_why = 'the live kit runs every agent: edit your kit worktree (crafty.py wt) and push; the coordinator pulls'

    # ---- answers: deny, rewrite, notes
    def deny(self, why):
        """Record a guard deny event to audit log and print JSON deny payload to stdout."""
        h = self.in_
        raw = _s(self.raw)
        if h.get('session_id'):   # test runs must not raise a guard WATCH
            one = re.sub(r'[\r\n\t]+', ' // ', raw)
            if len(one) > 2000:
                one = one[:1000] + ' /*...*/ ' + one[-1000:]
            write_log('guard', 'deny', {'session': _s(h.get('session_id')), 'agentId': _s(h.get('agent_id')), 'tool': self.tool, 'why': why, 'cmd': one})
            # the same call denied a 3rd time by one agent: a STOP line naming the allowed tool (tidy-12: 919 repeats in one session)
            try:
                rf = osp.join(paths.kit_path('cache', create=True), 'guard-repeats.txt')
                rk = f"{_s(h.get('session_id'))}/{_s(h.get('agent_id'))}"
                rh = paths.hash_text(f'{why}\n{raw}', 'MD5')[:12]
                try:
                    with open(rf, encoding='utf-8') as fh:
                        old = fh.read().splitlines()
                except OSError:
                    old = []
                mine = [x for x in old if x.startswith(f'{rk} ')]
                mine = mine[-1] if mine else None
                mf = mine.split(' ') if mine else []
                rn = 1 + int(mf[2]) if mf and mf[1] == rh else 1
                # the same rule back to back with reworded calls (tidy-19: 2446 denials in one session): STOP at the 3rd too
                tag = re.search(r'\((base-tool|script-fault|rule) [\w-]+', why)
                rule, now = paths.hash_text(tag.group(0) if tag else re.sub(r'\d+', 'N', why[:60]), 'MD5')[:8], int(time.time())
                rr = 1 + int(mf[4]) if len(mf) > 5 and mf[3] == rule and now - int(mf[5]) < 300 else 1   # in a row, within 5 min
                keep = [x for x in old if not x.startswith(f'{rk} ')][-200:] + [f'{rk} {rh} {rn} {rule} {rr} {now}']
                with open(rf, 'w', encoding='utf-8', newline='') as fh:
                    fh.write(''.join(x + os.linesep for x in keep))
                if rn >= 3 or rr >= 3:
                    m = re.search(r'\buse (.+?), e\.g\.', why, re.I)
                    use = m.group(1) if m else 'another tool or command (the reason below)'
                    seen = f'this exact call was denied {rn} times' if rn >= 3 else f'this rule denied {rr} of your calls in a row within 5 min, reworded or not'
                    why = f'kit guard STOP: {seen} and never passes: do not send another like it; use {use}. {why}'
            except Exception:
                pass
        raise _Done(_j({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny', 'permissionDecisionReason': why}}))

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
            if re.match(r'^(cd|pushd|set-location)$', leaf):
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

    def send_rewrite(self, notes):
        """Emit Hook rewritten-command response if rewrite changed command text."""
        if self.rw_cmd is None or self.rw_cmd == self.cmd_in:   # a rewrite that changes nothing is not one
            return
        h = self.in_
        why = f"kit guard rewrote your command ({'; '.join(_uniq(self.rw_why))}); it ran as: {self.rw_cmd}"
        if h.get('session_id'):
            write_log('guard', 'rewrite', {'session': _s(h.get('session_id')), 'agentId': _s(h.get('agent_id')), 'tool': self.tool, 'why': why,
                                           'cmd': re.sub(r'[\r\n\t]+', ' // ', self.cmd_in)})
        ti = copy.deepcopy(self.ti)
        ti['command'] = self.rw_cmd   # its other fields (description, timeout) kept
        # owner 2026-11-30: a kit command runs rewritten with no prompt in any mode; other commands: the person sees the rewrite
        dec = 'allow' if _ieq(h.get('permission_mode'), 'by' + 'passPermissions') or self.kit_command(self.rw_cmd) else 'ask'
        raise _Done(_j({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': dec, 'permissionDecisionReason': why,
                                               'updatedInput': ti, 'additionalContext': '\n'.join(x for x in [why] + list(notes) if x)}}))

    # ---- paths: live clone, runtime kinds, write places
    def in_live(self, p, base):
        """Return True if path p resolves inside the live kit checkout."""
        if not self.live or not p or re.search(r'[$*?<>|`]', p):
            return None
        if not is_rooted(p):
            if not base:
                return None
            p = _jp(base, p)
        rel = _rel(self.live, _full(drive_path(p)))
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
        """Return True if p targets the live kit's writable runtime/state areas or external files."""
        own = '^(' + re.escape(self.rt_leaf) + '|' + re.escape(self.state_dir) + r')([\\/]|$)'
        rel = self.in_live(p, base)
        if rel and rel != '.' and not re.match(own, rel, re.I):
            return _git('-C', self.live, 'check-ignore', '-q', '--', rel).code == 1
        return False

    def crlf_kit_file(self, p, base):
        """Git Bash sed -i rewrites tracked CRLF kit files LF."""
        if not p or re.search(r'[$*?<>|`]', p):
            return None
        if not is_rooted(p):
            if not base:
                return None
            p = _jp(base, p)
        p = _full(drive_path(p))
        if not p or not osp.isfile(p):
            return None
        top = _git_out('-C', _parent(p), 'rev-parse', '--show-toplevel')
        if not top or not osp.exists(_jp(top, 'kitlib/crafty/crafty.py')):
            return None
        if _git('-C', top, 'ls-files', '--error-unmatch', '--', p).code != 0:
            return None
        try:
            with open(p, 'rb') as fh:
                return p if b'\r\n' in fh.read() else None
        except OSError:
            return None

    def full_of(self, p, base):
        """Resolve literal relative path p against base inside the kit, rejecting shell metacharacters."""
        if not p or re.search(r'[$%~*?<>|`]', p):
            return None
        p = drive_path(p)
        if not is_rooted(p):
            if not base:
                return None
            p = _jp(base, p)
        f = _full(p)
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
        if not p or not self.main_roots or re.search(r'[$*?<>|`]', p):
            return False
        p = re.sub(r'^/([A-Za-z])/', r'\1:/', p)
        if not is_rooted(p):
            if not base:
                return False
            p = _jp(base, p)
        full = _full(p)
        return bool(full) and _parent(full).lower() in [x.lower() for x in self.main_roots] and not osp.exists(full)

    def stray_write(self, p, base):
        """Files at a drive root or outside every root."""
        if not p or re.search(r'[$%*?<>|`]|^[A-Za-z]:(?![\\/]|$)|^(nul|-)$|^[\\/]dev[\\/](null|stderr|stdout|tty)$', p, re.I):
            return None
        # Windows "/x" outside Git Bash = the cwd drive's root (2026-11-22: a test wrote D:\one.txt); in Git Bash, the Git install dir
        drive_rel = self.win and bool(re.match(r'^[\\/](?![\\/]|[A-Za-z]([\\/]|$))', p))
        if drive_rel and (_ieq(self.tool, 'Bash') or not base):
            return None
        p = drive_path(re.sub(r'^~(?=[\\/]|$)', lambda m: self.uh, p))
        if drive_rel:
            p = _path_root(_full(base)).rstrip('\\/') + p
        if not is_rooted(p):
            if not base:
                return None
            p = _jp(base, p)
        f = _full(p)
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

    def write_place_why(self, p, base, bare=False):
        """'' / None = a fine place; bare: a shell's bare word (no / or .): no drive-root check."""
        if 'stray' in self.runtime_kinds(f' {p}', base):
            return f'is a {self.rt_leaf} outside the kit (a relative path from the wrong folder)'
        if self.main_scratch(p, base):
            return 'is a new file at the top of a shared main checkout'
        # a crew agent edits in a leased worktree, never a main checkout (lesson 2026-12-05: edits made before the lease)
        mf = self.full_of(p, base) if _s(self.in_.get('agent_id')) and self.tool in ('Edit', 'Write', 'MultiEdit', 'NotebookEdit') else None
        if mf and not any(under(mf, w) for w in self.wt_roots) and (mr := next((r for r in self.main_roots if under(mf, r)), None)):
            return f'is in the main checkout {mr}: lease a worktree first (crafty.py wt lease) and edit there'
        # only worktrees and slots live in a worktree root (2026-11-27: ~30 scratch scripts and 3 stray folders in .kit-worktrees)
        wf = self.full_of(p, base)
        if wf:
            for wr in self.wt_roots:
                if not under(wf, wr) or _ieq(wf, wr):
                    continue
                top = _jp(wr, re.split(r'[\\/]', _rel(wr, wf))[0])
                if _ieq(top, wf) and not osp.isdir(wf):
                    return f'is a loose file in the worktree root {wr} (only worktrees live there)'
                if not _ieq(top, wf) and not osp.exists(_jp(top, '.git')):
                    return f'is in {top}, a folder of the worktree root that is no worktree'
            # only layout folders live at the runtime and work roots (2026-12-04: ~60 agent logs there, no owner, never swept)
            par, rmap = _parent(wf), paths.MAP.get('runtime') or {}
            wk, segs = _s(rmap.get('work') or 'work/').strip('/'), [_s(v).strip('/').split('/') for v in rmap.values()]
            ok = {s[0].lower() for s in segs} if _ieq(par, self.rt_full) else \
                {s[1].lower() for s in segs if len(s) > 1 and _ieq(s[0], wk)} if _ieq(par, _jp(self.rt_full, wk)) else None
            if not bare and ok is not None and not osp.isdir(wf) and osp.basename(wf).lower() not in ok:
                return f'is no kit place at {par} (only kit folders live there)'
        if not bare:
            return self.stray_write(p, base)
        return None

    def off_layout(self, p, base):
        """Runtime / state writes need a _paths name (guard.layout)."""
        if not p or re.search(r'[$*?<>|`]', p):
            return []
        if not is_rooted(p):
            if not base:
                return []
            p = _jp(base, p)
        p = _full(drive_path(p))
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
        self.layout_note = lw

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

    def guard_path(self, word, base):
        """Normalize word as a file path inside base for guard rule checks."""
        if not word or re.search(r'[$*?<>|`]', word):
            return None
        p = drive_path(re.sub(r'^~(?=[\\/]|$)', lambda m: self.uh, word))
        if not is_rooted(p):
            if not base:
                return None
            p = _jp(base, p)
        return _full(p)

    # ---- edits: file tools (live clone, task state, crash switch, write place, logins)
    def check_edits(self):
        """Enforce write/edit guard rules for live kit files, tracked config files, and script checks."""
        ti, edits = self.ti, [self.ti.get('file_path'), self.ti.get('notebook_path')]
        edits_s = [_s(e) for e in edits]
        for e in edits_s:
            if e and not self.live_ok and self.live_file(e, self.here):
                self.raw = f'{self.tool} {e}'
                self.deny(self.live_why)
        # rule state-edit: task state (tasks/<id>.json) changes only through its verbs (2026-12-03: a waiver hand-dropped from a check)
        sd = re.escape(self.state_dir)
        task_rx = r'''(?i)(^|[\\/\s'"])''' + sd + r'''[\\/]tasks[\\/][^\\/\s'"]+\.json'''
        task_why = (f"kit guard: task state is written by its verbs, never by hand: a stale field: python -X utf8 {K.replace(chr(92), '/')}/devtools.py "
                    'cases clear <task> <id|-> --field <f> (--undo restores); results: cases result / add --replace (rule state-edit)')
        if self.tool.lower() in ('edit', 'write', 'multiedit', 'notebookedit'):
            for e in edits_s:
                if e and re.search(task_rx, f' {e}'):
                    self.raw = f'{self.tool} {e}'
                    self.deny(task_why)
        task_sd = sd + r'[\\/]tasks[\\/]'
        task_to = (r'''(?i)(>>?|\btee(\s+-a)?|Set-Content|Out-File|Add-Content)\s*(-\w+\s+)*['"]?[^\s'"|;&]*''' + task_sd +
                   r'''|\b(cp|mv|Copy-Item|Move-Item)\b[^;&|]*\s['"]?[^\s'"|;&]*''' + task_sd + r'''[^\s'"|;&]*['"]?\s*($|[;&|])''')   # a copy or move INTO it
        if re.search(task_rx, self.cmd) and (re.search(task_to, self.cmd) or
                                             re.search(r'''(?i)\bsed\s+(-\w+\s+)*-i|\bperl\s+-p?i|json\.dump\(|write_text|WriteAllText|open\([^)]*,\s*['"][wa]''', self.cmd)):
            self.raw = self.cmd
            self.deny(task_why)
        # the crash switch: the owner's (K67); a commit or search is no write
        gbn = 'KIT_GUARD_BY' + 'PASS'
        new_s = ' '.join(_s(x.get('new_string')) for x in (ti.get('edits') or []) if isinstance(x, dict))
        bpw = r'(?i)\bsetx\b|SetEnvironmentVariable|\breg(\.exe)?\s+add\b|(New|Set)-ItemProperty|(>|\btee\b|\bsed\s+-i|Set-Content|Add-Content|Out-File).*(settings[\w.-]*\.json|\.bashrc|\$PROFILE)'
        if re.search(gbn, f"{self.cmd} {_s(ti.get('content'))} {_s(ti.get('new_string'))} {new_s}", re.I):
            segs = re.findall(r'''(?:"(?:[^"\\]|\\.)*"|'[^']*'|[^;&|\r\n])+''', re.sub(r'\\\r?\n|`\r?\n', ' ', self.cmd))
            if any(re.search(r'settings[\w.-]*\.json$', e, re.I) for e in edits_s if e) or \
                    [x for x in segs if re.search(bpw, x) and not (re.match(r'^\s*(git\b.*\b(commit|tag)\b|grep|rg|Select-String)\b', x, re.I) and not re.search(r'\$\(|`|<\(', x))]:
                self.raw = f"{self.tool} {' '.join(edits_s)} {self.cmd}"
                self.deny(f'kit guard: {gbn} (lets guard crashes through) is set by the owner only')
        # rule write-place: an agent's file outlives it, or another agent takes it, anywhere but its kit place
        for e in edits_s:
            pw = self.write_place_why(e, self.here) if e else None
            if pw:
                self.raw = f'{self.tool} {e}'
                self.deny(f'kit guard: {e} {pw}: {self.place_fix}')
        # shared temp body / desc files got swapped between agents
        tmp_rx = (r'''(?i)(?:^|[\s'"=<>(,@])(?:''' + '|'.join([re.escape(x) for x in self.tmp_roots] + [r'\$env:(?:TEMP|TMP)', '%(?:TEMP|TMP)%', r'\$\{?TMPDIR\}?'])
                  + r''')[\\/](?P<f>[^\s'"\\/;|&)]*(?:body|desc|comment|summary|message|msg)[^\s'"\\/;|&)]*)(?=$|[\s'";|&)])''')
        hits = [m.group('f') for m in (re.search(tmp_rx, x) for x in [f' {e}' for e in edits_s if e] + ([self.cmd] if self.cmd else [])) if m]
        if hits:
            self.raw = f'{self.tool} {hits[0]}'
            self.deny(f'kit guard: {hits[0]} is in the shared temp root (other agents use the same names): {self.place_fix}')
        login, script_edit = _rule_fn('crafty.lib.guard_localenv', 'login_literal'), _rule_fn('crafty.lib.guard_scripts', 'script_edit')
        text = f"{_s(ti.get('content'))} {_s(ti.get('new_string'))} {new_s}"
        for e in edits_s:
            if not e:
                continue
            pw = (login(e, text) if login else None) or (script_edit(e, ti) if script_edit else None)
            if pw:
                self.raw = f'{self.tool} {e}'
                self.deny(pw)
        # a shell write (heredoc, echo redirect, tee, Set-/Add-Content, Out-File) gets the same check (2026-11-24: a heredoc slipped past)
        if login:
            for m in re.finditer(r'''(?i)(?:>>?|\btee(?:\s+-a)?|\b(?:Set-Content|Add-Content|Out-File)\b(?:\s+-(?:Path|FilePath|LiteralPath))?)\s*["']?([^\s"'`;|&<>()]+)''', self.cmd):
                pth = m.group(1)
                if self.here and not re.match(r'^([\\/]|[A-Za-z]:)', pth):
                    pth = _jp(self.here, pth)
                pw = login(pth, self.cmd)
                if pw:
                    self.raw = f'{self.tool} {pth}'
                    self.deny(pw)
            # any writing command naming a work/agents path (cd + relative, a variable, python / node writes)
            if re.search(r'(?i)>|\btee\b|Tee-Object|Set-Content|Add-Content|Out-File|WriteAll|\.write\(|writeFile|open\(', self.cmd):
                for m in re.finditer(r'''[^\s"'`;|&<>()=]*[\\/]work[\\/]agents[\\/][^\s"'`;|&<>()]*''', self.cmd):
                    pw = login(m.group(0), self.cmd)
                    if pw:
                        self.raw = f'{self.tool} {m.group(0)}'
                        self.deny(pw)
        for e in edits_s:
            if e:
                self.off += self.off_layout(e, self.here)

    # ---- deletes: durable state, work/ in flight, written places
    def active_work(self):
        """work/ holds in-flight runs."""
        if os.environ.get('KIT_GUARD_SELFTEST_ACTIVE') == '1':
            return ['work/selftest']
        out, cut = [], time.time() - 3 * 3600
        for nm in ('board', 'phones', 'waves', 'qa-runs', 'qa-seats'):
            try:
                d = paths.kit_path(nm)
            except KeyError:
                continue
            if not osp.exists(d):
                continue
            items = [d] if osp.isfile(d) else []
            if osp.isdir(d):
                for x in os.scandir(d):
                    items.append(x.path)
                    if x.is_dir():
                        items += [y.path for y in os.scandir(x.path)]
            if any(osp.getmtime(x) > cut for x in items if osp.exists(x)):
                out.append(f'work/{nm}')
        return out

    @staticmethod
    def delete_segments(t):
        """Strip quoted arguments from shell text so delete-command scanning inspects command targets."""
        def q(m):
            v = (m.group(1) or '') + (m.group(2) or '')
            if re.match(r'^\s*([A-Za-z]:[\\/]|[\\/~$]|\.{1,2}[\\/])', v, re.I) or re.search(r'\brmtree\b|Directory\]::Delete|Remove-Item|rimraf', v, re.I):
                return ' ' + re.sub(r'[;|&\r\n]', ' ', v) + ' '
            return '""'
        t = re.sub(r'''"((?:[^"\\]|\\.)*)"|'([^']*)\'''', q, strip_docs(t))
        return [x for x in re.split(r'\r?\n|;|&&|\|\||\|', t) if x.strip()]

    def check_deletes(self):
        """Deny destructive deletes against kit dirs, dependency stores, DB dirs, or protected files."""
        raw, end = self.raw, r'''['"]?(\s|;|\||\)|$)'''
        cd_rx = r'^\s*(cd|Set-Location|sl|pushd|Push-Location)\s+(?P<to>.*?)\s*$'
        seg_base = self.here
        if os.environ.get('KIT_ALLOW_RUNTIME_DELETE') != '1':
            del_word = r'(Remove-Item|(^|[\s;|&(`])(rm|rmdir|rd|del)(\s|$)|rimraf|shutil\.rmtree|Directory\]::Delete)'   # a command word only
            in_rt, rt, sd = False, '(' + re.escape(self.rt_leaf) + ')', re.escape(self.state_dir)
            for seg in self.delete_segments(raw):
                m = re.match(cd_rx, seg, re.I)
                if m:
                    to = m.group('to').strip('\'"')
                    in_rt = bool(re.search(rt + r'([\\/]+work)?[\\/]*\s*$', seg, re.I)) and 'kit' in self.runtime_kinds(seg, seg_base)
                    seg_base = self.full_of(to, seg_base) or None
                    continue
                if not re.search(del_word, seg, re.I):
                    continue
                if re.search('(' + sd + r'([\\/][\w.-]+)*|tracking\.local\.json|learning\.local\.(jsonl|stamp)|tracker-none\.local)' + end, seg, re.I):
                    self.deny('That is durable local kit state (task tracking, learning signals): never delete it; the lead (coordinator) may.')
                # cleanup, or one named file (not recursive): no wipe of work/
                if re.search(r'''bossy\.py["']?\s+cleanup''', seg, re.I) or (
                        not re.search(r'\s-[fvidR]*[rR][fvidR]*(\s|$)', seg) and not re.search(r'(?i)-Recurse|rmtree|(^|\s)(rmdir|rd)\s|\*', seg)
                        and re.search(r'work[\\/]+[\w-]+\.\w{1,8}' + end, seg, re.I)):
                    continue
                if (re.search(rt + r'([\\/]+work([\\/]+[\w.-]+)?)?[\\/]*' + end, seg, re.I) and 'kit' in self.runtime_kinds(seg, seg_base)) or \
                        (in_rt and re.search(r'''\s['"]?(\.[\\/])?(work([\\/]+[\w.-]+)?|\*|\.)[\\/]*['"]?(\s|$)''', seg, re.I)):
                    act = self.active_work()
                    if act:
                        self.deny(f"The runtime's work/ holds runs in progress ({', '.join(act)} written < 3 h ago): do not delete it. cache/ and logs/ may go; "
                                  'bossy.py cleanup prunes old work; a wipe is for the lead (coordinator).')
        seg_base = self.here
        for seg in self.delete_segments(raw):
            m = re.match(cd_rx, seg, re.I)
            if m:
                seg_base = self.full_of(m.group('to').strip('\'"'), seg_base)
                continue
            # only written paths; reads pass
            wrote = [x.group('t') for x in re.finditer(r'(?<![\d&>])>{1,2}(?!&)\s*(?P<t>\S+)', seg)]
            redir = set(wrote)   # a redirect's or tee's target is a file, bare word or not (2026-12-05: `> summary` left a stray at the runtime root)
            if re.search(r'(^|[\s(`])(cp|mv|Copy-Item|Move-Item)\s', seg, re.I):
                wrote.append(re.split(r'\s+', seg.rstrip())[-1])
            m = re.search(r'(^|[\s(`])(?P<v>mkdir|md|New-Item|ni|touch|tee|Out-File|Set-Content|Add-Content)\s+(?P<a>.*)$', seg, re.I)
            if m:
                args = [x for x in re.split(r'\s+', m.group('a')) if x and not x.startswith('-')]
                wrote += args
                redir.update(args if m.group('v').lower() == 'tee' else [])
            wrote += [x.group('t') for x in re.finditer(r'(?i)::(Write|Append)All\w*\(\s*(?P<t>[^,\s)]+)', seg)]
            # git init <dir> / git clone <url> <dir> make a repo there (no -C: a relative dir is the cwd's)
            git_dest = []
            m = re.search(r'(^|[\s(`])git(\.exe)?\s+(-c\s+\S+\s+)*(?P<v>init|clone)\s+(?P<a>.*)$', seg, re.I)
            if m and not re.search(r'\s-C\s', seg):
                verb, pos, skip = m.group('v'), [], False
                for gt in [x for x in re.split(r'\s+', m.group('a')) if x]:
                    if skip:
                        skip = False
                    elif re.match(r'^(-[bocju]|--(branch|origin|depth|reference|template|config|separate-git-dir|jobs|filter|upload-pack|object-format|shallow-since)|\d*>{1,2}|&>)$', gt, re.I):
                        skip = True
                    elif not re.match(r'^-|^\d*>|^&>', gt):
                        pos.append(gt)
                if pos and (verb.lower() == 'init' or len(pos) >= 2) and not re.search(r'://|^[\w.-]+@[\w.-]+:', pos[-1], re.I):
                    git_dest = [pos[-1]]
                    wrote += git_dest
            for x in _uniq(wrote):
                pw = self.write_place_why(x.strip('\'"'), seg_base, bare=not re.search(r'[\\/.]', x) and x not in redir and x.lower() not in [g.lower() for g in git_dest])
                if pw:
                    self.deny(f'kit guard: {x} {pw}: {self.place_fix}')

    # ---- git: worktrees, MR branches, stash, task branches
    def check_git(self):
        """Validate git operations (branch switches, resets, worktree bypasses, direct main edits)."""
        raw, dev = self.raw, kit_cmd('dev')
        # a bare remove leaves junction skeletons no repo lists, and the branch
        if re.search(r'''(?m)(^|[;&|(\n])\s*(\S*[\\/])?git(\.exe)?\s+((-C|-c)\s+("[^"]*"|\S+)\s+)*worktree\s+remove\b''', raw, re.I):
            self.deny(f'kit guard: use python -X utf8 {dev} wt remove -Dir <worktree>: it unlinks shared folders first, prunes and deletes the branch once nothing is lost '
                      '(a bare git worktree remove leaves junctions behind)')
        # disk writes (owner 2026-12-01, rule-minimal): agents work in permanent pool slots
        lease = f'python -X utf8 {dev} wt lease -Repo <repo> -Branch <branch> -Agent <your id> (a permanent pool slot, reset in place)'
        if re.search(r'''(?m)(^|[;&|(\n])\s*(\S*[\\/])?git(\.exe)?\s+((-C|-c)\s+("[^"]*"|\S+)\s+)*worktree\s+add\b(?![^;&|\n]*--detach)''', raw, re.I):
            self.deny(f"kit guard: no new worktrees by hand: {lease}; a permanent tree on purpose: crafty.py wt new ... -Override '<why>'")
        for wm in re.finditer(r'''(?m)crafty\.py['"]?\s+wt\s+new\b(?P<a>[^;&|\n]*)''', raw):
            a = wm.group('a')
            if re.search(r'-Override\b', a, re.I):
                continue
            m = re.search(r'''-Repo\s+(?P<r>"[^"]+"|'[^']+'|\S+)''', a, re.I)
            r = m.group('r').strip('\'"') if m else ''
            if not r or re.search(r'[$<{]', r):   # a variable or placeholder: unknown repo
                continue
            if _is_kit_repo(r):   # the kit has no pool (wt lease refuses it): `-Repo .claude` from the workspace is the kit
                continue
            if _pool_size(r) > 0:
                self.deny(f"kit guard: {r} has a worktree pool: {lease.replace('<repo>', r)}; a permanent tree on purpose: add -Override '<why>'")
        # an MR fetched into a local branch (mr8520) outlives its reader
        if re.search(r'(?m)(^|[;&|(\n])\s*(\S*[\\/])?git(\.exe)?\s+((-C|-c)\s+\S+\s+)*fetch\b[^;&|\n]*\b(merge-requests|pull)/\d+/head:(?!refs/remotes/)\S', raw, re.I) or \
                (self.hc_exe and re.search(r'(?m)(^|[;&|(\n])\s*(\S*[\\/])?(' + self.hc_exe + r')(\.exe)?\s+(' + self.hc_noun + r')\s+checkout\b', raw, re.I)):
            self.deny('kit guard: that makes a local branch from an MR, which outlives you: git fetch origin merge-requests/<n>/head (GitHub: pull/<n>/head), '
                      'then read FETCH_HEAD (git diff origin/<target>...FETCH_HEAD); to change it: crafty.py wt new')
        if self.git_stash(raw, self.tn):
            self.deny('git stash is shared across worktrees (another agent can pop it): make a WIP commit (crafty.py wt commit -Message "wip: ...")')
        # hand-made task branches skip the prior-work gate of wt lease / new
        from _kit import tracker
        trx = net_rx(tracker.task_tag_rx())
        m = trx and re.search(r'(?m)(^|[;&|(\n])\s*(\S*[\\/])?git(\.exe)?\s+((-C|-c)\s+\S+\s+)*(checkout\s+(-\S+\s+)*-[bB]|switch\s+(-\S+\s+)*-[cC]|'
                              r'worktree\s+add\s+(\S+\s+)*?-[bB]|branch(\s+-[fct]\S*)*)\s+(?P<br>[^\s;|&]+)', raw, re.I)
        if m:
            br = m.group('br')
            mm = _rs(trx, br)
            if mm:
                try:
                    tracker.assert_prior(mm.groupdict().get('id'), '', f'git branch {br}', '')
                except Exception as e:
                    self.deny(f"kit guard: {re.sub('-Override', 'crafty.py wt lease -Override', str(e), flags=re.I)}")

    def git_stash(self, text, tool, depth=0):
        """Detect risky `git stash` usage inside shell/script invocations."""
        if depth > 3:
            return False

        def stash_args(words):
            i = 0
            while i < len(words):
                w = words[i]
                if w in ('-C', '-c', '--git-dir', '--work-tree', '--namespace'):
                    i += 2
                    continue
                if w.startswith('-'):
                    i += 1
                    continue
                return w.lower() == 'stash' and (words[i + 1] if i + 1 < len(words) else '').lower() not in ('list', 'show')   # read-only verbs
            return False
        if tool != 'Bash':
            cas = ps_commands(text)
            if cas is not None:
                for ca in cas:
                    words = [v if k == 'str' else t for k, v, t in ca]
                    if not words:
                        continue
                    rest = words[1:]
                    if re.search(r'(^|[\\/])git(\.exe)?$', words[0], re.I):
                        if stash_args(rest):
                            return True
                        continue
                    if re.search(r'(^|[\\/])(pwsh|powershell|(ba|z|da)?sh|cmd)(\.exe)?$', words[0], re.I):   # ref-ok: typed shell launchers
                        fl = next((i for i, x in enumerate(rest) if re.match(r'^(-c|-Command|/c)$', x, re.I)), -1)
                        if 0 <= fl < len(rest) - 1:
                            inner = ' '.join(rest[fl + 1:])
                            if self.git_stash(inner, 'PowerShell' if re.search('pwsh|powershell', words[0], re.I) else 'Bash', depth + 1):   # ref-ok: typed shell launchers
                                return True
                return False
        for m in re.finditer(_SHELL_C, text):
            if self.git_stash((m.group(1) or '') + (m.group(2) or ''), 'PowerShell' if re.match('^(pwsh|powershell)', m.group(0), re.I) else 'Bash', depth + 1):   # ref-ok: typed shell launchers
                return True
        t = re.sub(r'(?m)(^|\s)#.*$', r'\1', strip_data(text))
        return bool(re.search(r'(?m)(^|[;&|({`\n]|\$\()\s*(\w+=\S*\s+)*(\S*[\\/])?git(\.exe)?\s+((-C|-c|--git-dir|--work-tree|--namespace)\s+\S+\s+|-\S+\s+)*stash\b(?!\s+(list|show)\b)', t, re.I))

    # ---- msys: Git Bash /d/x reaches Windows programs as \d\x; MSYS skips strings, JSON, env, code
    def find_msys(self, text, tool, depth=0):
        """Reject direct MSYS/Git-Bash absolute paths in Windows tool invocations that rewrite arguments."""
        if depth > 3:
            return None
        drive = r'''(?<![\w.:/~\\})\]])/(?P<d>[a-zA-Z])/(?P<r>[\w.$-][^\s'"`;|&<>(){}\[\],]*)'''
        if tool == 'Bash':   # a heredoc body is its opener's data
            text = re.sub(_HD_RX, lambda h: "<<doc '" + re.sub(r"['\r\n]", ' ', h.group(4)) + "'" + h.group(3), text)
        for seg in split_command_segments(text, tool):
            m = re.match(SEG_RX, seg, re.I)
            if not m:
                continue
            pre, rest, leaf = m.group(1), m.group(3), re.sub(r'^.*[\\/]', '', m.group(2).strip('\'"'))
            if re.match(r'^((ba|z|da)?sh|pwsh|powershell|cmd)(\.exe)?$', leaf, re.I):   # ref-ok: typed shell launchers
                it = 'PowerShell' if re.match('^(pwsh|powershell)', leaf, re.I) else 'Bash'   # ref-ok: typed shell launchers
                for im in re.finditer(r'''(?:^|\s)(?:-c|-Command|/c)\s+(?:"((?:[^"\\]|\\.)*)"|'([^']*)')''', rest):
                    hit = self.find_msys((im.group(1) or '') + (im.group(2) or ''), it, depth + 1)
                    if hit:
                        return hit
                continue
            chk = re.sub(r'''(?<![\w"'])\d*(?:>>?|<)\s*[^\s;|&]+''', ' ', f'{pre} {rest}')
            if re.match(r'^curl(\.exe)?$', leaf, re.I):   # curl: only file options and @file are paths
                chk = ' ' + ' '.join(x.group('f') for x in re.finditer(r'''(?:(?<=\s)(?:-[a-zA-Z]*[oTK]|--output|--upload-file|--config)(?:\s+|=)?|@)['"]?(?P<f>/[^\s'"]+)''', chk))
            if re.match(r'^(node|python[\d.]*|py|java|mvn|mvnw|mvnd|npx|adb|ffmpeg|curl)(\.exe|\.cmd)?$', leaf, re.I):
                dm = re.search(drive, chk, re.I)
                if dm:
                    return [re.sub(r'\.(exe|cmd)$', '', leaf, flags=re.I), dm.group(0), f"{dm.group('d').upper()}:/{dm.group('r')}"]
        return None

    def check_msys(self):
        """rule msys-path: the command runs with D:/x for each Git Bash /d/x a Windows program would read as \\d\\x; unfixable -> deny."""
        mp = self.find_msys(self.raw, self.tn) if self.win else None
        if not mp:
            return
        to, n = (self.rw_cmd if self.rw_cmd is not None else self.cmd_in), 0
        # the same path in a message or echo text (data) would change too: then the deny with the fix, never a silent edit of the text
        while mp and n < 8:
            n += 1
            if re.search(r'''(?:-m|--message|-Message|\becho|\bprintf|Write-(?:Output|Host))\s+(?:"[^"]*|'[^']*)''' + re.escape(mp[1]), to, re.I):
                break
            fix = mp[2]
            to = re.sub(r'(?<![\w.:/~\\})\]])' + re.escape(mp[1]) + r'''(?![^\s'"`;|&<>(){}\[\],])''', lambda _m: fix, to)
            mp = self.find_msys(to, self.tn)
        if mp:
            back = mp[1].replace('/', '\\')
            self.deny(f'kit guard: {mp[0]} gets the Git Bash path {mp[1]}, which a Windows program reads as {back} on the current drive (a stray tree). '
                      f'Use {mp[2]}: Windows paths (D:/... or D:\\..., or the crafty.py dir output) in arguments, JSON, env vars and code (rule msys-path).')
        self.set_rewrite(to, 'Git Bash /x/... paths for a Windows program became X:/... (rule msys-path)')

    # ---- drive search: a whole-drive search outlives its agent at full CPU (an orphaned find starved local-env starts)
    def find_drive_search(self, text, tool, depth=0):
        """Deny broad root/drive-wide find/grep scans outside scoped directories."""
        if depth > 3:
            return None
        root_rx = r'^(/+(\.\.?/*)*\*?|/+(mnt/|cygdrive/)?[a-zA-Z]/*(\.\.?/*)*\*?|[a-zA-Z]:[\\/]*|[a-zA-Z]:[\\/]+[^\\/]*[*?][^\\/]*|\\+)$'
        if tool == 'Bash':
            text = re.sub(_HD_RX, lambda h: '<<doc' + h.group(3), text)
        at_root = False   # cd / then find . = the drive
        wrx = r'''"[^"]*"|'[^']*'|\S+'''
        for seg in split_command_segments(text, tool):
            m = re.match(SEG_RX, seg, re.I)
            if not m:
                continue
            rest = m.group(3)
            leaf = re.sub(r'\.(exe|cmd)$', '', re.sub(r'^.*[\\/]', '', m.group(2).strip('\'"')), flags=re.I).lower()
            if re.match(r'^(cd|pushd|chdir|sl|set-location)$', leaf):
                ws = [x.strip('\'"') for x in re.findall(wrx, rest)]
                ws = [x for x in ws if not x.startswith('-') and not (tool.lower() == 'cmd' and re.match(r'^/\w$', x))]
                at_root = bool(re.match(root_rx, ws[0] if ws else '', re.I))
                continue
            if re.match(r'^((ba|z|da)?sh|pwsh|powershell)$', leaf):   # ref-ok: typed shell launchers
                it = 'PowerShell' if re.match('^(pwsh|powershell)', leaf) else 'Bash'   # ref-ok: typed shell launchers
                for im in re.finditer(r'''(?:^|\s)(?:-c|-Command)\s+(?:"((?:[^"\\]|\\.)*)"|'([^']*)')''', rest):
                    hit = self.find_drive_search((im.group(1) or '') + (im.group(2) or ''), it, depth + 1)
                    if hit:
                        return hit
                continue
            words = [x.strip('\'"') for x in re.findall(wrx, rest)]
            if leaf == 'cmd':
                ci = next((i for i, w in enumerate(words) if re.match(r'^/+[ck]$', w, re.I)), -1)
                if ci >= 0:
                    hit = self.find_drive_search(' '.join(words[ci + 1:]), 'cmd', depth + 1)
                    if hit:
                        return hit
                continue
            pths, scan = [], True
            if leaf == 'find':   # paths come before the first expression word
                i = 0
                while i < len(words) and re.fullmatch(r'-([HLP]|O\d|D)', words[i]):
                    i += 1 + int(words[i].lower() == '-d')
                while i < len(words) and not re.match(r'^(-|\\?\(|!)', words[i]):
                    pths.append(words[i])
                    i += 1
                while i < len(words):   # -exec grep -r x / runs a search of its own
                    if not re.match(r'^-(exec|execdir|ok|okdir)$', words[i], re.I):
                        i += 1
                        continue
                    sub = []
                    i += 1
                    while i < len(words) and not re.match(r'^(\\?;|\+|\\)$', words[i]):
                        sub.append(words[i])
                        i += 1
                    hit = self.find_drive_search(' '.join(sub), 'Bash', depth + 1)
                    if hit:
                        return hit
                    i += 1
            elif re.match(r'^([ef]?grep|rg|ag|ack|fd)$', leaf):   # pattern first unless -e / -f / --files
                if 'grep' in leaf and not any(re.fullmatch(r'-[a-zA-Z]*[rR][a-zA-Z]*|--(dereference-)?recursive|--directories=recurse', w) for w in words):
                    continue
                pos, given, i = [], False, 0
                while i < len(words):
                    w = words[i]
                    if re.fullmatch(r'-[ef]|--regexp|--file|--files', w):
                        given = True
                    if re.fullmatch(r'-[efgtTmABCMjd]|--(regexp|file|glob|iglob|type|type-not|max-count|max-depth|context|before-context|after-context|include|exclude|'
                                    r'exclude-dir|include-dir|max-columns|max-filesize|threads|sort|sortr|colors|engine|replace)', w):
                        i += 2
                        continue
                    if not w.startswith('-'):
                        pos.append(w)
                    i += 1
                pths = pos if given else pos[1:]
            elif re.match(r'^(ls|dir|gci|get-childitem)$', leaf):
                rec = len([w for w in words if re.fullmatch(r'-[a-zA-Z]*R[a-zA-Z]*|--recursive', w) or re.match(r'^(/s|-rec\w*)$', w, re.I) or (tool != 'Bash' and re.match(r'^-r$', w, re.I))])
                scan = rec > 0
                if rec:
                    i = 0
                    while i < len(words):
                        if re.match(r'^-(filter|include|exclude|depth|attributes)$', words[i], re.I):
                            i += 1
                        elif not words[i].startswith('-'):
                            pths.append(words[i])
                        i += 1
            elif leaf == 'where':
                ri = next((i for i, w in enumerate(words) if re.match(r'^/r$', w, re.I)), -1)
                scan = ri >= 0
                if scan and ri + 1 < len(words):
                    pths = [words[ri + 1]]
            else:
                scan = False
            if at_root and scan:
                rel = ([p for p in pths if re.match(r'^(\.[\\/]*|\*)$', p)] + (['.'] if not pths else []) or [None])[0]
                if rel:
                    return [leaf, f'{rel} after cd to a drive root']
            root = next((p for p in pths if re.match(root_rx, p, re.I)), None)
            if root:
                return [leaf, root]
        return None

    # ---- merges: REST merges, MR create / merge need a task
    def check_merges(self):
        """Enforce MR-only / holdMerge rules and prevent unauthorized agent merges."""
        raw, cmd = self.raw, self.cmd
        from crafty.lib import process_gates
        held = process_gates.mr_only()
        mr_only = ('kit guard: MR only (kit.local.json steps.buildy.merge: mr-only): agents raise MRs and never merge them (CLI, REST or KIT_NO_TASK); leave the task '
                   'at review with the MR link commented, a person reviews and merges it (bossy.py track run then promotes the task).')
        # a REST merge (glab / gh api, curl) is a merge too; other HTTP clients are a known gap
        rm = re.search(r'''(?im)(?:^|[;&|({]|\$\()\s*(?:&\s*)?(?:\w+=\S*\s+)*(?:\S*[\\/])?(?:glab|gh|curl)(?:\.exe)?\s[^|;\n]*?(?:projects/(?P<p>[^/\s'"]+)/merge_requests|'''
                       r'''repos/(?P<o>[^/\s'"]+)/(?P<r>[^/\s'"]+)/pulls|merge_requests|pulls)/[^/\s'"]+/merge(?![\w-])[^|;\n]*''', strip_docs(raw)) if held else None
        if rm and not re.search(r'''(?i)(?:-X\s*|--method[\s=]+|--request[\s=]+)['"]?GET\b''', rm.group(0)):
            self.deny(mr_only)
        if not self.hc_exe:
            return
        # raw MR create / merge skips track add (KIT_NO_TASK=<reason>)
        mr_rx = (r'''(?m)(?:^|[;&|({\n]|\$\()\s*(?:&\s*)?(?:\w+=(?:"[^"]*"|'[^']*'|\S*)\s+)*(?:\S*[\\/])?(?P<tool>''' + self.hc_exe +
                 r')(?:\.exe)?\s+(?:' + self.hc_noun + r')\s+(?P<verb>create|new|merge)\b')
        no_tr = _ieq(self.conf.tracker_type, 'none')   # no tracker: only the mr-only check runs
        if not ((not no_tr or held) and re.search(mr_rx, cmd, re.I)):
            return

        def blank(m):
            return re.sub(r'[^\r\n]', ' ', m.group(0))
        mr_j = re.sub(r'[\\`](?=\r?\n)\r?\n', lambda m: ' ' * len(m.group(0)), raw)   # same-length copies: joined, data blanked
        mr_m = re.sub(r'''(?ms)<<-?\s*(['"]?)(\w+)\1[^\n]*\n.*?^\s*\2\s*$''', blank, mr_j)
        mr_m = re.sub(r'''(?s)@'\r?\n.*?\r?\n'@|@"\r?\n.*?\r?\n"@''', blank, mr_m)
        mr_m = re.sub(r'''"(?:[^"\\]|\\.)*"|'[^']*\'''', lambda m: m.group(0)[0] + ' ' * (len(m.group(0)) - 2) + m.group(0)[0], mr_m)
        no_task = os.environ.get('KIT_NO_TASK') or ''
        if not no_task:
            em = re.search(r'(?:^|[\s;(])(?:\$env:)?KIT_NO_TASK\s*=\s*', mr_m)
            vm = em and re.match(r'''(?:"([^"]+)"|'([^']+)'|([^\s;'"]+))''', mr_j[em.end():])
            if vm:
                no_task = (vm.group(1) or '') + (vm.group(2) or '') + (vm.group(3) or '')
        if no_task:
            write_log('guard', 'no-task', {'session': _s(self.in_.get('session_id')), 'reason': no_task, 'cmd': raw[:300]})
        if no_task and not held:   # KIT_NO_TASK: only the mr-only check runs
            return
        from _kit import tracker
        tag_rx = net_rx(tracker.task_tag_rx())
        tag = f'{self.conf.tracker_tag}<id>' if self.conf.tracker_tag else f'a task id ({tag_rx})'
        esc = 'no task at all: KIT_NO_TASK=<reason> <command> (logged)'
        clis = self.host_clis

        def names(k):
            return _uniq([x for c in clis for x in (c.get(k) or [])])
        for mm in re.finditer(mr_rx, mr_m):
            ws, tool = _cli_words(mr_j, mm.end()), mm.group('tool')
            gd = self.here   # last cd before it, else the hook's cwd
            for cm in re.finditer(r'''\b(?:cd|chdir|sl|Set-Location|pushd|Push-Location)\s+(?:-(?:Literal)?Path\s+)?(?:"([^"]+)"|'([^']+)'|([^\s;|&]+))''', raw[:mm.start()]):
                cx = drive_path((cm.group(1) or '') + (cm.group(2) or '') + (cm.group(3) or ''))
                gd = cx if is_rooted(cx) else (_jp(gd, cx) if gd else None)
            if mm.group('verb').lower() != 'merge':
                if no_task or no_tr or not tag_rx:
                    continue
                src = _opt_val(ws, names('source'))
                if not src and gd:
                    src = _git_out('-C', gd, 'branch', '--show-current')
                origin = re.sub(r'.*[/:]', '', re.sub(r'\.git$', '', _git_out('-C', gd, 'remote', 'get-url', 'origin'), flags=re.I)) if gd else ''
                if host.deploy_mr(origin, _s(src), _opt_val(ws, names('target'))):   # a deploy MR: no task
                    continue
                if not _rs(tag_rx, f"{_s(_opt_val(ws, names('title')))} {_s(src)}"):
                    self.deny(f"kit guard: this MR names no tracker task ({tag} in neither its title nor its source branch '{_s(src)}'): the owner never sees it on "
                              f"the task. Open it with python -X utf8 {kit_cmd('devtools')} mr <wt> '<title>' <body.md> from a branch with {tag}, or put {tag} "
                              f'in the title; {esc}.')
                continue
            hc = next((c for c in clis if _ieq(c.get('exe'), tool)), {})
            if hc.get('noAuto') and hc['noAuto'].lower() in [w.lower() for w in ws]:
                continue
            valued, target, j = list(hc.get('valued') or []), None, 0
            while j < len(ws):
                if ws[j] in valued:
                    j += 2
                    continue
                if ws[j].startswith('-'):
                    j += 1
                    continue
                target = ws[j]
                break
            repo, n = _opt_val(ws, ['-R', '--repo']), None
            u = host.mr_url_parts(_s(target))
            if u:
                repo, n = u['repo'], u['n']
            else:
                tm = re.match(r'^!?(\d+)$', _s(target))
                n = tm.group(1) if tm else None
            if not n and not no_task:
                self.deny(f"kit guard: {tool} {_s(hc.get('noun'))} merge needs the MR number (merge <iid>), so the guard can check that a task tracks it; {esc}.")
            if not repo and gd:
                om = re.match(r'^(?:\w+://(?:[^@/]+@)?[^/]+/|[^@]+@[^:]+:)(?P<p>.+?)(?:\.git)?/?$', _git_out('-C', gd, 'remote', 'get-url', 'origin'), re.I)
                if om:
                    repo = re.sub('/_git/', '/', om.group('p'), flags=re.I)
            if held:
                self.deny(mr_only)
            if no_task or no_tr:
                continue
            if not host.mr_tracked(_s(repo), n):
                h = None
                if repo:
                    try:
                        h = host.invoke('mr.get', {'repo': _s(repo), 'n': n})
                    except Exception:
                        h = None
                if isinstance(h, dict) and host.deploy_mr(_s(repo), _s(h.get('source_branch')), _s(h.get('target_branch'))):   # a deploy MR: no task
                    continue
                leaf = _s(repo).split('/')[-1] if repo else '<repo>'
                self.deny(f"kit guard: {leaf}!{n} is in no task's tracking: the owner never sees it on the task and it is never promoted. First python -X utf8 "
                          f"{kit_cmd('orch')} track add -Task <id> -Mrs '{leaf}!{n}' (the task its fix belongs to, or a new one), then merge; {esc}.")

    # ---- open-file: a script / doc run directly opens its associated app
    def open_doc(self, text, tool):
        """Detect shell commands reading documentation or code files directly instead of scoped tools."""
        de, se = 'md|txt|jsonl?|html?|log|csv|xml|ya?ml|png|jpe?g|gif|svg|pdf|docx?|xlsx?|pptx?', r'pyw?|[cm]?js|ts'
        doc, scr = rf'\.({de})$', rf'\.({se})$'
        gui = r'^(explorer|xdg-open|open|code|code-insiders|notepad|notepad\+\+|wordpad|mspaint|mmc|control|rundll32|mshta|wscript|Invoke-Item|ii)(\.exe)?$'
        info = r'(^|\s)(--version|-v|--list-extensions|--help|-h|--status)(\s|$)'
        # a & <script> call: the rest is arguments
        text = re.sub(r'''(?m)(^|[;{]|&&)\s*&\s+('[^']+\.ps1'|"[^"]+\.ps1"|[^\s;'"]+\.ps1)(\s.*)?$''', r'\1', text)   # ref-ok: a typed & <script> call
        if tool != 'Bash':
            cas = ps_commands(text)
            if cas is not None:
                for el in cas:
                    w0 = _ps_val(el[0])
                    leaf = re.sub(r'^.*[\\/]', '', w0)
                    if el[0][0] == 'str':
                        if re.search(scr, w0, re.I):
                            return 'script'
                        if re.search(doc, w0, re.I):
                            return 'doc'
                    rest = ' '.join(_ps_val(e) for e in el[1:])
                    if re.search(gui, leaf, re.I) and not (re.match('^code', leaf, re.I) and re.search(info, rest, re.I)):
                        return 'doc'
                    if re.match(r'^(pwsh|powershell)(\.exe)?$', leaf, re.I):   # ref-ok: typed shell launchers
                        pm = re.search(r'(?is)(^|\s)-(c|Command)\s+(.+)$', rest)
                        inner = pm and self.open_doc(pm.group(3), 'PowerShell')   # ref-ok: the tool name
                        if inner:
                            return inner
                    if re.match(r'^cmd(\.exe)?$', leaf, re.I) and re.search(rf'(?i)[/-][ck]\s+(start\s+(""\s+)?)?\S+\.({se})(\s|$)', rest):
                        return 'script'
                    if re.match(r'^cmd(\.exe)?$', leaf, re.I) and re.search(r'(?i)[/-][ck]\s+start\b', rest):
                        return 'doc'
                    # only the opened target counts
                    fp = next((i for i, e in enumerate(el) if _ps_param(e, r'^(FilePath|Path|LiteralPath)$')), -1)
                    tg = el[fp + 1] if 0 < fp < len(el) - 1 else next((e for e in el[1:] if e[0] != 'param'), None)
                    if re.match(r'^(Start-Process|start|saps)$', w0, re.I) and tg:
                        tv = _ps_val(tg)
                        if re.search(scr, tv, re.I):
                            return 'script'
                        if re.search(rf'{doc}|^https?://|^\.{{1,2}}[\\/]?$', tv, re.I) or (
                                re.search(gui, re.sub(r'^.*[\\/]', '', tv), re.I) and not re.search(r'(?i)-WindowStyle\s+Hidden', rest)):
                            return 'doc'
                return None
        for nm in re.finditer(_SHELL_C, text):
            inner = self.open_doc((nm.group(1) or '') + (nm.group(2) or ''), 'PowerShell' if re.match('^(pwsh|powershell)', nm.group(0), re.I) else 'Bash')   # ref-ok: typed shell launchers
            if inner:
                return inner
        # command position only; ${v}, a=(...), X=path, > path are data
        t = re.sub(r'\$\{[^}\s]*\}', '$v', strip_data(text, tool == 'Bash'))
        t = re.sub(r'(?m)\bcode(-insiders)?(\.exe)?(?=\s+(--version|-v|--list-extensions|--help|-h|--status)(\s|$))', 'codeinfo', t)
        sep = r'(?m)(^|[;|{\r\n]|(?<!=)\(|&&)\s*((do|then|else|elif)\s+)?(\w+=(?:\$\([^)]*\)|\([^)]*\)|[^\s(])*\s+)*'
        fe = r'(\s|;|\||\)|$)'

        def has(p):
            return re.search(sep + p, t, re.I)
        if has(r'((&|\.)\s+)?[^\s;|&<>=]+\.(' + se + ')' + fe) or has(r'(start|Start-Process|saps|cmd(\.exe)?\s+[/-]+[ck](\s+start(\s+"")?)?)\s+[^\s;|&<>]+\.(' + se + ')' + fe):
            return 'script'
        if has(r'((&|\.)\s+)?[^\s;|&<>=]+\.(' + de + ')' + fe) or \
                has(r'(\S*[\\/])?(explorer|xdg-open|open|code|code-insiders|notepad|notepad\+\+|wordpad|mspaint|mmc|control|rundll32|mshta|wscript|Invoke-Item|ii)(\.exe)?' + fe) or \
                has(r'(\S*[\\/])?cmd(\.exe)?\s+[/-]+[ck]\s+start' + fe) or (tool == 'Bash' and has('(start)' + fe)) or \
                has(r'(Start-Process|start|saps)\s+(-\w+\s+)*([^\s;|&<>]+\.(' + de + r')|https?://\S+|\.{1,2}[\\/]?)' + fe):
            return 'doc'
        return None

    def script_rewrite(self, text):
        """Each script in command position run through its interpreter ('' = none); the rest of the line stays."""
        rw_rx = (r'''(?m)(?P<lead>(?:^|&&|\|\||[;&|(])\s*(?:\w+=[^\s;&|]*\s+)*)(?:[&.]\s+)?(?P<q>['"]?)(?P<s>[^\s'";|&<>()]+\.(?P<x>ps1|py|m?js))(?P=q)'''
                 r'(?=[\s;|&)]|$)')
        qs = list(re.finditer(r'''"(?:[^"\\]|\\.)*"|'[^']*\'''', text))

        def rep(m):
            si = m.start('s')
            if [q for q in qs if q.start() < si < q.end() and q.group(0) != m.group('q') + m.group('s') + m.group('q')]:   # inside quoted text: data
                return m.group(0)
            ext = m.group('x').lower()
            if ext == 'ps1' and self.tn != 'Bash':   # that tool runs its own scripts in place
                return m.group(0)
            interp = 'pwsh -NoProfile -File' if ext == 'ps1' else ('python -X utf8' if ext == 'py' else 'node')   # ref-ok: the fix for an agent's own script
            return f"{m.group('lead')}{interp} {m.group('q')}{m.group('s')}{m.group('q')}"
        out = re.sub(rw_rx, rep, text)
        if _ieq(out, text):
            return ''
        if self.tn == 'Bash':   # $env:X= in Bash sets nothing
            out = re.sub(r'(?m)(^|[;&|(]\s*)\$env:(\w+)\s*=', r'\1export \2=', out)
        return out

    def runs_file(self, word, base, tool):
        """Resolve an explicit path token to check whether a shell command executes an existing agent/kit script."""
        if not re.search(r'[\\/]|^[A-Za-z]:', word or '') or re.match(r'^\w+=', word):   # a bare name is a command lookup; X=path is data
            return None
        if re.search(_DOC_RX, word, re.I) or (tool == 'Bash' and re.search(r'\.(pyw?|ps[dm]?1|[cm]?js|ts)$', word, re.I)):
            return word
        p = self.guard_path(word, base)
        if not p:
            return None
        if osp.isdir(p):
            return word if tool != 'Bash' else None   # Bash: "Is a directory"
        if not osp.isfile(p):
            return None
        ext = osp.splitext(p)[1].lstrip('.').lower()
        if ext in ('exe', 'com', 'bat', 'cmd'):
            return None
        if tool == 'Bash':
            if ext in ('sh', 'bash'):
                return None
            try:
                with open(p, 'rb') as fh:
                    magic = fh.read(4).decode('latin-1')
            except OSError:
                magic = ''
            if re.match('^(#!|MZ|\x7fELF)', magic, re.I):   # #! script (gradlew, .bin/tsc) or a native binary
                return None
        elif ext == 'ps1':
            return None
        elif not ext:   # the PowerShell tool picks the runnable sibling  # ref-ok: the tool's lookup
            par, leaf = osp.dirname(p), osp.basename(p).lower()
            try:
                sib = [x for x in os.listdir(par) if x.lower().startswith(leaf + '.') and osp.splitext(x)[1].lower() in ('.ps1', '.cmd', '.bat', '.exe') and osp.isfile(osp.join(par, x))]   # ref-ok: the tool's lookup order
            except OSError:
                sib = []
            if sib:
                return None
        return word

    def find_runs_file(self, text, tool, base):
        """Inspect command segments and invoked scripts to ensure script checks run safely."""
        cd_rx = r'^(cd|pushd|Set-Location|Push-Location|sl|chdir)$'
        parsed = _ps_parse(text) if tool != 'Bash' else None
        if parsed is None:
            calls = re.sub(r'''\b(\w+)\(\s*(['"])[^'"\r\n;&|]*\2''', r'\1(_', re.sub(r'\\\r?\n', ' ', strip_docs(text)))   # open('x.json') in nested code: an argument (2026-12-08)
            for seg in split_command_segments(calls, tool):   # a \-continued line is one command
                m = re.match(SEG_RX, seg, re.I)
                if not m:
                    continue
                w0, rest = m.group(2).strip('\'"'), m.group(3).strip()
                am = re.match(r'''^(?:-\S+\s+)*("[^"]+"|'[^']+'|[^\s"']+)''', rest)
                arg = am.group(1).strip('\'"') if am else None
                if re.match(cd_rx, w0, re.I):
                    to = self.guard_path(arg, base)
                    if to:
                        base = to
                    continue
                hit = self.runs_file(w0, base, tool)
                if hit:
                    return hit
                if re.match(r'^(start|Start-Process|saps)$', w0, re.I) and arg:
                    hit = self.runs_file(arg, base, 'PowerShell')   # ref-ok: the tool name
                    if hit:
                        return hit
            return None
        # the other tool: the parse knows what runs; a variable: its last assigned quoted string (approximation of the AST's $sets)
        cmds, sets = parsed

        def runs_via(e, b):
            if e[0] == 'str':
                return self.runs_file(e[1], b, tool)
            strs = None
            if e[2].startswith('('):   # (Join-Path $k 'a.md')
                strs = _quoted_strings(e[2])
            elif re.fullmatch(r'\$[\w:]+', e[2]):
                hit = [x for x in sets if x[0] == e[2][1:].lower() and x[1] < e[3]]
                strs = _quoted_strings(hit[-1][2]) if hit else None
            if strs and re.search(_DOC_RX, strs[-1], re.I):
                return f'{e[2]} ({strs[-1]})'
            return None
        for el in cmds:
            w0 = el[0][1] if _ps_const(el[0]) else ''
            args1 = [e for e in el[1:] if e[0] != 'param']
            if re.match(cd_rx, w0, re.I) and args1 and _ps_const(args1[0]):
                to = self.guard_path(args1[0][1], base)
                if to:
                    base = to
                continue
            hit = runs_via(el[0], base)
            if hit:
                return hit
            if re.match(r'^(start|Start-Process|saps)$', w0, re.I) and args1:
                fp = next((i for i, e in enumerate(el) if _ps_param(e, r'^(FilePath|Path|LiteralPath)$')), -1)
                hit = runs_via(el[fp + 1] if 0 < fp < len(el) - 1 else args1[0], base)
                if hit:
                    return hit
        return None

    def check_open(self):
        """rule open-file: a file opened by its association starts a desktop app; a script in command position runs rewritten."""
        raw, tn = self.raw, self.tn
        # a heredoc fed to a shell's -Command - is that shell's text, where a script call runs in place (50+ false blocks)
        bodies, bash_text = [], raw
        if tn == 'Bash':
            for hd in list(re.finditer(r'''(?ms)^(?P<open>[^\r\n]*(?<!<)<<(?!<)-?\s*(?P<q>['"]?)(?P<tag>\w+)(?P=q)[^\r\n]*)\r?\n(?P<body>.*?)\r?\n[ \t]*(?P=tag)[ \t]*(?=\r?\n|$)''', raw)):
                if re.search(r'\b(pwsh|powershell)(\.exe)?\s.*-(c|Command)\s+-(\s|$)', hd.group('open'), re.I):   # ref-ok: typed shell launchers
                    bodies.append(hd.group('body'))
                    bash_text = bash_text.replace(hd.group(0), hd.group('open'))
        od = self.open_doc(bash_text, tn)
        for pb in bodies:
            if not od:
                od = self.open_doc(pb, 'PowerShell')   # ref-ok: the tool name
        read_it = f'use the Read tool (offset / limit; Get-Content or cat in a script); run a script through its interpreter (python -X utf8, node). {self.hl}'
        rf = None
        if not od:
            rf = self.find_runs_file(bash_text, tn, self.here)
            for pb in bodies:
                if not rf:
                    rf = self.find_runs_file(pb, 'PowerShell', self.here)   # ref-ok: the tool name
        if not self.win:   # no file association off Windows: a script runs by its #! line or fails (open / xdg-open still count)
            od = None if od == 'script' else od
            rf = None
        if (od == 'script' or re.search(r'\.(ps1|py|mjs|cjs|js)$', _s(rf), re.I)) and not bodies:
            fix = self.script_rewrite(self.rw_cmd if self.rw_cmd is not None else raw)
            if fix and not self.open_doc(fix, tn) and not self.find_runs_file(fix, tn, self.here):
                self.set_rewrite(fix, 'a script file runs through its interpreter, not its desktop app (rule open-file)')
                od, rf = None, None
        if od or rf:
            self.deny(f"kit guard: {rf if rf else 'that'} opens by file association: Windows starts its default desktop app (a window on the owner's screen), "
                      f'not your terminal: {read_it} (rule open-file)')

    # ---- push: per git push / branch / update-ref, in the folder it runs in
    def check_push(self):
        """Enforce branch/push safety rules (direct push to main, missing worktree checks, force push)."""
        raw, kc = self.raw, self.kc
        deploy_br = sorted(_uniq([d.get('branch') for r in (kc.get('repos') or []) if isinstance(r, dict)
                                  for d in ((r.get('deploys') or []) if isinstance(r.get('deploys'), list) else [r.get('deploys')]) if isinstance(d, dict)
                                  if d.get('branch') and d.get('branch').lower() not in [x.lower() for x in host.main_lines(r.get('name'))]], ci=True))
        if not re.search(r'\bgit\b[^|;&]*\b(push|branch|update-ref)\b', self.cmd, re.I):
            return
        # one-word quotes are refs or dirs; other quoted text is data
        push_text = strip_data(re.sub(r'''"([^"\s;|&]*)"|'([^'\s;|&]*)\'''', lambda m: (m.group(1) or '') + (m.group(2) or ''), strip_docs(raw)))
        kit_git = git_common(_parent(_parent(K)))
        kit_main = r'^\+?(?:[^:\s]*:)?(?:refs/(?:heads|remotes/[^/\s]+)/|origin/)?(' + re.escape(_s(kc.get('kitBranch')) or 'main') + ')$'
        org_dir = self.conf.org_dir
        for gm in re.finditer(r'\bgit\b[^|;&\r\n]*?\s(?P<v>push|branch|update-ref)(?=\s|$)[^|;&\r\n]*', push_text):   # the verb as a word, not a path part
            gv, verb = gm.group(0), gm.group('v')
            cd_to = list(re.finditer(r'\b(?:cd|chdir|sl|Set-Location|pushd|Push-Location)\s+(?:-(?:Literal)?Path\s+)?([^\s;|&]+)', push_text[:gm.start()]))
            cm = re.search(r'''\s-C\s+("[^"]+"|'[^']+'|\S+)''', gv, re.I)
            git_dir = cm.group(1).strip('"\'') if cm else (cd_to[-1].group(1) if cd_to else self.here)
            git_dir = drive_path(git_dir)
            if not is_rooted(git_dir):
                git_dir = _jp(self.here, git_dir)
            gc = git_common(git_dir)
            in_kit = bool(kit_git) and _ieq(gc, kit_git)
            if not in_kit and org_dir and osp.exists(_jp(org_dir, '.git')):   # the org layer repo: kit rules (main fast-forward only)
                in_kit = _ieq(gc, git_common(org_dir))
            if not in_kit and kit_git:
                og_top = _git_out('-C', git_dir, 'rev-parse', '--show-toplevel')
                if og_top and _ieq(osp.basename(og_top.rstrip('\\/')), 'org'):
                    og_up = _full(_parent(og_top))
                    og_up_top = _git_out('-C', og_up, 'rev-parse', '--show-toplevel')
                    in_kit = bool(og_up_top) and _ieq(_full(og_up_top), og_up) and _ieq(git_common(og_up), kit_git)
                    if in_kit:   # and its origin is the org layer: org.repo, else a kit remote's <url>-org
                        def og_norm(u):
                            return re.sub(r'(\.git)?/?$', '', re.sub(r'//[^/@\s]+@', '//', _s(u).strip()))
                        want = [_s((kc.get('org') or {}).get('repo')) if isinstance(kc.get('org'), dict) else '']
                        for rn in _git_out('-C', og_up, 'remote').splitlines():
                            r = og_norm(_git_out('-C', og_up, 'remote', 'get-url', rn.strip()))
                            if r:
                                want.append(f'{r}-org')
                        want = [og_norm(x).lower() for x in want if x]
                        in_kit = og_norm(_git_out('-C', og_top, 'remote', 'get-url', 'origin')).lower() in want
            g_tk = gv.split()
            main_hit = next((m.group(1) for m in (re.match(kit_main, t, re.I) for t in g_tk) if m), None)
            why = None
            protected = f'{main_hit}: a protected kit branch: fast-forward pushes only (rebase on origin first); never force-push, delete or move it'
            if verb != 'push':
                if in_kit and ((verb == 'branch' and main_hit and re.search(r'\s(-[a-zA-Z]*[dDfMm][a-zA-Z]*|--delete|--force|--move)(?=\s|$)', gv, re.I))
                               or (verb == 'update-ref' and main_hit)):
                    why = protected
            else:
                force = re.search(r'(--force(?![-\w])|\s-[a-zA-Z]*f[a-zA-Z]*(?=\s|$)|\s\+[^\s+])', gv, re.I)
                tail = re.sub(r'\s(-o|--push-option|--repo)\s+\S+', ' ', re.sub(r'^.*?\spush(?=\s|$)', '', gv, flags=re.I), flags=re.I)
                push_tk = [re.sub('[\'"]', '', x) for x in tail.split() if not x.startswith('-')]
                dst = [re.sub(r'^refs/heads/', '', re.sub(r'^\+', '', x.split(':')[-1]), flags=re.I) for x in push_tk[1:]]
                wide = re.search(r'\s--(all|mirror)(?=\s|$)', gv, re.I)
                if not wide and (not dst or 'head' in [d.lower() for d in dst]) and not (re.search(r'\s--tags(?=\s|$)', gv, re.I) and not dst):
                    dst.append(_git_out('-C', git_dir, 'branch', '--show-current'))   # no refspec or HEAD: the checked-out branch
                prot = '--all / --mirror' if wide else (next((d for d in dst if _rm(f'^({self.protected_rx})$', d)), None) if self.protected_rx else None)
                deploy_hit = next((d for d in dst if d.lower() in [b.lower() for b in deploy_br]), None)
                if in_kit and (re.search(r'--mirror|--prune', gv, re.I) or (main_hit and (re.search(r'--force|--delete|\s-[a-zA-Z]*[fd][a-zA-Z]*(?=\s|$)', gv, re.I)
                                                                                         or [t for t in g_tk if re.match(r'^[+:]', t) and re.search(kit_main, t, re.I)]))):
                    why = f"{main_hit or 'main'}: a protected kit branch: fast-forward pushes only (rebase on origin first); never force-push, delete or move it"
                elif force or (re.search('--force', gv, re.I) and prot):
                    why = 'never force-push a shared branch; on yours: --force-with-lease after crafty.py wt sync'
                elif deploy_hit:
                    why = (f'{deploy_hit} is a deploy branch (kit.local.json repos[].deploys): it changes only through a deploy MR, never a push: '
                           'bossy.py deploy merge -Repo <checkout> -To <env> -Mr')
                elif not in_kit and prot:
                    why = f'a protected branch ({prot}; protectedBranchesBase): merged MRs only; push your branch, open an MR'
            if why:
                self.deny(f'kit guard: push refused: {why} (rule push).')

    # ---- live writes: shell writes into the live clone or off the layout
    def check_live_writes(self):
        """Block shell commands writing directly inside the live kit checkout outside runtime dirs."""
        cur = self.here
        raw_joined = re.sub(r"(?<!\\)'\\''", '', self.raw)   # Bash 'it'\''s': one quoted word (2026-12-08: a results patch note read as shell words); $'a\'\'' stays
        text = strip_data(re.sub(r'''"([^"\s;|&>]*)"|'([^'\s;|&>]*)\'''', lambda m: (m.group(1) or '') + (m.group(2) or ''), strip_docs(raw_joined)))
        rm_rx = r'^(Remove-Item|ri|rm|del|erase|rmdir|rd)$'
        for seg in re.split(r'\r?\n|;|&&|\|\||\|', text):
            tk = seg.split()
            if not tk:
                continue
            w = re.sub(r'^&$', '', tk[0])
            if not w and len(tk) > 1:
                tk = tk[1:]
                w = tk[0]
            pa = [x for x in tk[1:] if not x.startswith('-')]
            if re.match(r'^(cd|chdir|sl|Set-Location|pushd|Push-Location)$', w, re.I):
                cur = (pa[0] if is_rooted(pa[0]) else (_jp(cur, pa[0]) if cur and '$' not in pa[0] else None)) if pa else None
                continue
            hits = [m.group(1) for m in re.finditer(r'(?<![\d&*=-])>>?\s*([^\s>&]+)', seg)]
            if re.search(r'(^|[\\/])git(\.exe)?$', w, re.I):
                gd, i = cur, 1
                while i < len(tk):
                    if tk[i].lower() == '-c':   # case-insensitive: -C lands here too
                        i += 1
                        x = tk[i] if i < len(tk) else ''
                        gd = x if is_rooted(x) else (_jp(gd, x) if gd else None)
                        i += 1
                        continue
                    if tk[i].startswith('-'):
                        i += 1
                        continue
                    if not self.live_ok and re.match(r'^(checkout|switch|apply|am|commit|reset|restore|merge|rebase|cherry-pick|revert|rm|mv|clean)$', tk[i], re.I) \
                            and not re.search(r'\s(-n|--dry-run|--check|-h|--help)(\s|$)', seg, re.I):
                        gr = self.in_live(gd, '')
                        if gr and (gr == '.' or not self.live_ignored(gr)):
                            self.deny(self.live_why)
                    break
            elif re.match(r'^(Copy-Item|cpi|cp|copy)$', w, re.I):
                hits += pa[-1:]
            elif re.match(r'^(Set-Content|sc|Add-Content|ac|Out-File|Clear-Content|clc|Remove-Item|ri|rm|del|erase|rmdir|rd|Move-Item|mi|mv|move|Rename-Item|rni|ren|'
                          r'New-Item|ni|tee|Tee-Object|touch)$', w, re.I) or (w.lower() == 'sed' and re.search(r'\s(-i|--in-place)', seg, re.I)):
                hits += pa[(1 if w.lower() == 'sed' else 0):]
            for h in hits:
                if re.search(r'[\\/]|\.\w{1,8}$', h, re.I):
                    if not self.live_ok and self.live_file(h, cur):
                        self.deny(self.live_why)
                    if not re.match(rm_rx, w, re.I):
                        self.off += self.off_layout(h, cur)
            if re.search(r'(^|[\\/])sed(\.exe)?$', w, re.I) and [t for t in tk if re.match(r'^(-[a-zA-Z]*i\S*|--in-place\S*)$', t, re.I)]:
                for h in pa:
                    cf = self.crlf_kit_file(h, cur)
                    if cf:
                        self.deny(f'sed -i rewrites {cf} (a tracked CRLF kit file) to LF: use the Edit tool')

    # ---- heavy: builds, tests, e2e through the memory gate; background shells
    def check_heavy(self):
        """Redirect heavy builds/tests through `crafty gate` instead of raw un-gated execution."""
        cmd, raw, dev = self.cmd, self.raw, kit_cmd('dev')
        gated = re.search(r'''crafty\.py["']?\s+(gate|check)\b|phoney\.py["']?\s+build\b|gate\.ps1|check\.ps1|app-build\.ps1''', cmd, re.I)   # ref-ok: gated wrapper names an agent may type
        # pytest / docker at a command's start (a grep or a message is no run): quoted tool paths unwrapped, quotes emptied, wrappers skipped
        hv = re.sub(r'''"(?:[^"\\]|\\.)*"|'[^']*\'''', '""', re.sub(r'"[^"]*[\\/]((?:python[\d.]*|py|pytest|docker(?:-compose)?)(?:\.exe)?)"', r'\1', strip_docs(raw)))
        at = r'(^|[;&|(\n]|\bthen\b|\bdo\b)\s*(&\s*)?((\w+=\S*|sudo|env|time|nohup|exec|setsid|timeout\s+\S+)\s+)*(\S*[\\/])?'
        heavy = re.search(r'''(^|[\s;&|('"])(\.[\\/])?(mvn|mvnd|mvnw(\.cmd)?)(\s[^|;&]*)?\s(compile|test|package|install|verify)\b''', cmd, re.I) or \
            re.search(r'gradlew(\.bat)?(\s[^|;&]*)?\s(assemble\w*|build|test\w*|bundle\w*|lint\w*)\b', cmd, re.I) or \
            re.search(r'''(^|[\s;&|('"])msbuild(\.exe)?(\s|$)''', cmd, re.I) or \
            re.search(r'\b(ng\s+(build|test)|dotnet\s+(build|test|publish)|cargo\s+(build|test)|npx\s+(jest|vitest|tsc)\b|npm\s+(run\s+)?(build|test)\b|yarn\s+(build|test)\b|'
                      r'(pnpm|bun)\s+(run\s+)?(build|test)\b)', cmd, re.I) or \
            (re.search(at + r'((uv|poetry|pipenv|hatch|pdm)\s+run\s+)?(pytest|py\.test|(py|python[\d.]*)(\.exe)?(\s+-\S+(\s+(?!-)[^\s;&|]+)?)*?\s+-m\s+pytest)(\.exe)?(?=\s|$|[;&|)])', hv, re.I)
             and not re.search(r'pytest[^|;&\n]*\s(--version|--help|-h|--collect-only|--co)\b', hv, re.I)) or \
            (re.search(at + r'(docker(\.exe)?\s+(--?\w[\w-]*(\s+(?!-)[^\s;&|]+)?\s+)*(compose\s+(-\S+(\s+(?!-)[^\s;&|]+)?\s+)*(build|run|up)|build|run|(buildx|image|container)\s+(build|run))|'
                       r'docker-compose(\.exe)?\s+(-\S+(\s+(?!-)[^\s;&|]+)?\s+)*(build|run|up))\b', hv, re.I) and not re.search(r'docker[^|;&\n]*\s(--help|-h)\b', hv, re.I)) or \
            [p for p in (config.setting('guard.heavyPatterns', []) or []) if p and _rs(net_rx(p), cmd)]   # a stack's own heavy commands (bazel build, sbt test, ...)
        # e2e only via check -Step e2e (else the whole suite); guard.e2ePatterns: more e2e runners
        e2e = (r'\b(cypress\s+run|playwright\s+test)\b|\b(npm|yarn|pnpm|bun)\s+(run\s+)?(e2e|cypress|playwright)\b(?![:-](open|verify|install|lint)\b)'
               r'(?!\s+(install|verify|info|cache|open|codegen|show-report)\b)') + ''.join(f'|(?:{net_rx(p)})' for p in (config.setting('guard.e2ePatterns', []) or []) if p)
        if [x for x in re.split(r'\r?\n|;|&&|\|\||\|', cmd) if _rs(e2e, x) and not re.search(r'''crafty\.py["']?\s+check\b''', x, re.I)]:
            self.deny(f"e2e runs go through python -X utf8 {dev} check -Dir <module> -Step e2e: only the specs related to the change (the whole suite: -AllTests, on the owner's word).")
        # gate + build tool, no -Log: whole log in context (11k-token reads)
        gm = re.search(r'''-Cmd\s+("[^"]*"|'[^']*'|\S+)''', raw, re.I)
        if re.search(r'''crafty\.py["']?\s+gate\b''', cmd, re.I) and not re.search(r'\s-Log\s', cmd, re.I) and gm and '>' not in gm.group(1) and \
                re.search(r'''(^|[\s"'\\/.])(mvnw?|mvnd|gradlew?|pytest|jest|vitest)(\.cmd|\.bat)?(\s|$)|\b(dotnet|ng)\s+(test|build)\b|\b(npm|yarn|pnpm)\s+(run\s+)?(test|build)\b''', gm.group(1), re.I):
            self.deny('crafty.py gate + a build / test tool needs -Log <file>: it prints a digest + first failures, not the whole log.')
        if heavy and not gated:
            self.deny(f"Heavy builds/tests go through the memory gate: python -X utf8 {dev} check -Dir <module> [-Step test -Tests X | -Step build], else crafty.py gate -Dir <dir> "
                      "-Cmd '<cmd>' -Log <crafty.py dir file> (prints a digest, not the whole log).")

    def bg_note(self):
        """Background shells: endless waits / stdin reads hang for hours."""
        bg = self.ti.get('run_in_background')
        if not (bg is True or _ieq(bg, 'true')):
            return None
        raw, why = self.raw, []
        m = re.search(r'(?s)\b(until|while)\b[^;{\n]*(;\s*do\b(?:(?!\bdone\b).)*?\bsleep\b|\{[^}]*?\bStart-Sleep\b)', raw, re.I)
        if m and not re.search(r'\$SECONDS|\s-(lt|le|gt|ge)\s|\(\(.*[<>].*\)\)', m.group(0), re.I) and not re.search(r'\btimeout\s+\d+\s+(ba|z)?sh\s+-c', raw, re.I):
            why.append('a sleep loop with no max count or timeout')
        if re.search(r'(?m)(^\s*|[;&(]\s*)cat\s*(>\s*\S+\s*)?($|[;&|)])', raw, re.I):
            why.append('cat with no file reads stdin')
        if re.search(r'\bpython\d*(\.exe)?\s+-(\s|$)', raw, re.I) and not re.search(r'\bpython\d*(\.exe)?\s+-\s*<|\|\s*python', raw, re.I):
            why.append('python - reads its script from stdin')
        if why:
            return (f"kit guard: this background shell may never end ({'; '.join(why)}): bound it (timeout <s> <cmd>, a loop counter), no stdin reads; "
                    'supervise flags hung shells (Shells table)')
        return None

    # ---- adapters: rule modules last (script-faults after bans): notes only follow commands that run
    def run_adapters(self):
        """Evaluate registered `guard` adapters (deployed-env, large-writes, secrets, full-tests, etc.)."""
        from _kit import adapters
        for mod in ('crafty.lib.guard_scripts', 'crafty.lib.guard_localenv', 'crafty.lib.runtimes', 'bossy.lib.guard_sendmessage'):
            try:
                __import__(mod)
            except ImportError:
                pass
        load_guard_adapters()
        rules = adapters.ADAPTERS.get('guard', {}) or {}
        ad_raw = self.rw_cmd if self.rw_cmd is not None else self.raw
        ad_cmd = strip_data(self.rw_cmd) if self.rw_cmd is not None else self.cmd
        notes = []
        for name in sorted(rules, key=lambda k: k == 'script-faults'):
            check = (rules[name] or {}).get('check')
            if not check:
                continue
            a = {'cmd': ad_cmd, 'raw': ad_raw, 'config': self.kc, 'hook': self.in_, 'rw': self.rw_cmd if self.rw_cmd is not None else self.cmd_in}
            try:
                why = check(a)
            except TypeError:   # runtimes registered fn(a, verb)
                why = check(a, None)
            if isinstance(why, dict):
                if why.get('note'):
                    notes.append(why['note'])
                elif why.get('rewrite'):
                    self.set_rewrite(why['rewrite'], why.get('why'))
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
        # quoted text and heredocs are data
        self.raw = self.cmd
        self.cmd = strip_data(self.cmd)
        self.host_clis = host.host_cli()
        self.hc_exe = '|'.join(_uniq([re.escape(_s(c.get('exe'))) for c in self.host_clis if c.get('exe')]))
        self.hc_noun = '|'.join(_uniq([re.escape(_s(c.get('noun'))) for c in self.host_clis if c.get('noun')]))
        self.hl = "GUI windows on the owner's screen are not allowed (headless rule)."
        self.check_deletes()
        self.check_git()
        self.check_msys()
        # a reviewer's flow --impact never writes the author's branch receipt, the commit gate's input (lesson 2026-12-06)
        cur = self.rw_cmd if self.rw_cmd is not None else self.cmd_in
        if _ieq(_s(self.in_.get('agent_type')), 'revy'):   # each flow call, up to its redirect or the next command
            to = re.sub(r'kitbag\.py\S*\s+flow\b[^;&|\r\n]*?--impact[^;&|\r\n]*?(?=\s+\d?>|\s*[;&|\r\n]|$)',
                        lambda m: m.group(0) if '--no-receipt' in m.group(0) else m.group(0) + ' --no-receipt', cur)
            self.set_rewrite(to, 'a reviewer\'s impact query writes no receipt (rule review-receipt)')
        # Git for Windows opens help in the owner's browser
        if self.win and re.search(r'(?m)(^|[;&|({\n]|\$\()\s*(\S*[\\/])?git(\.exe)?\s+((-C|-c)\s+\S+\s+)*(help\s+(?!-[ag]\b)\S|[\w-]+\s+([^|;&\r\n]*\s)?--help\b)', self.cmd, re.I):
            self.deny("git help <cmd> / git <cmd> --help opens the manual in the owner's browser on Windows: use git <cmd> -h (usage in the terminal)")
        if re.search(r'\badb(\.exe)?\b[^|;&]*\bkill-server\b', self.cmd, re.I):
            self.deny('Never adb kill-server: it drops every lane other agents test on. Reconnect your phone only (adb -s <serial> ...) or ask the lead (phoney.py avd reset).')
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
        if re.search(r'--no-verify|core\.hooksPath=(/dev/null|nul\b|\s|$)|HUSKY=0|SKIP_HOOKS', self.cmd, re.I) or \
                re.search(r'\bgit\b[^|;&\r\n]*\bcommit\b[^|;&\r\n]*\s-[a-zA-Z]*n[a-zA-Z]*(?=\s|$)', self.cmd, re.I):
            self.deny(f"Hooks must run: commit with {kit_cmd('dev')} wt commit; fix what the hook reports.")
        self.check_push()
        self.check_live_writes()
        self.check_heavy()
        bg = self.bg_note()
        notes = self.run_adapters()
        self.layout_check()
        notes = [x for x in notes + [self.layout_note, bg] if x]
        self.send_rewrite(notes)
        if notes:
            raise _Done(_j({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'additionalContext': '\n'.join(notes)}}))
        return None


def _cli_words(t, i):
    """Words from i to an unquoted ; | & ) or line end."""
    ws, sb, q, has = [], [], '', False
    while i < len(t):
        ch = t[i]
        i += 1
        if q:
            if ch == q:
                q = ''
            else:
                sb.append(ch)
            continue
        if ch in ('"', "'"):
            q, has = ch, True
            continue
        if ch in ';|&)\n\r':
            break
        if ch.isspace():
            if sb or has:
                ws.append(''.join(sb))
                sb, has = [], False
            continue
        sb.append(ch)
    if sb or has:
        ws.append(''.join(sb))
    return ws


def _opt_val(ws, names):
    for j, w in enumerate(ws):
        for n in names:
            if w == n and j + 1 < len(ws):
                return ws[j + 1]
            if w.startswith(f'{n}='):
                return w[len(n) + 1:]
    return None


def _rule_fn(mod, name):
    """A rule module's function, or None (not ported / not importable)."""
    try:
        return getattr(__import__(mod, fromlist=[name]), name, None)
    except ImportError:
        return None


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
    try:
        _Guard(hook if isinstance(hook, dict) else {}).run()
    except _Done as d:
        print(d.out)
    return 0
