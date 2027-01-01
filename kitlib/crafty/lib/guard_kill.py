"""Guard rule base-tools, class kill: a command, its inline code or the agent's own script it runs may end only a process it started itself
(12-23: a clean-up by the pattern *r.sh* ended another session's test run). Text only: nothing here lists or ends a process.
Usage: from crafty.lib.guard_kill import kill_why, KILL_HOW. Exit codes: none (library).
Sections: L15-70 helpers · L73-765 shell"""
import ast, os, re, tempfile, textwrap, warnings

from _kit import paths
from crafty.lib.guard import CD_WORDS, QUOTED_RX, _HS_RX, drive_path, hash_letters, is_rooted
from crafty.lib.guard_shell import SCRIPT_SCAN_MAX_BYTES, _join_path, bash_words, close_paren, py_code

KILL_HOW = ('TaskStop task_id <your background shell id>; in the call that starts it: <cmd> & P=$!; ...; kill $P; your own container by its name; '   # arch-ok: a hint text, runs none
            "a kit service: its kit verb (envy.py down). Another session's process: leave it, bossy.py board msg -To coordinator -Kind question")


# ---- helpers: what counts as own, the refusal
OWN = '@own@'   # stands for a pid the code itself started
_HINT = re.compile(r'(?i)kill|\bfuser\b|terminate|stop-process|\bspps\b|\bwmic\b|(cim|wmi)(instance|object|method)\b|\br(cim|wmi)\b|\b(docker|podman|nerdctl|wsl)\b|--stop\b|\bshutdown\b|\bnet(\.exe)?\s+stop\b|\.(py|sh|ps1|[cm]?js|bat|cmd)\b|\b(ba|z|da)?sh\s')
_HEREDOC = re.compile(r'(?ms)^([^\n]*?)<<-?\s*\\?([\'"]?)(\w[\w.-]*)\2([^\n]*)\n(.*?)^\s*\3\s*$')
_RED = re.compile(r'(\d*|&)(?:>>?|<)\s*(?:&\d+|[^\s;|&]+)')
_BOX = r'(docker|podman|nerdctl)(?:\.exe)?\s+(?:container\s+)?'
_BOX_LIST = re.compile(_BOX + r'(ps|ls|list)\b', re.I)
_BOX_END = re.compile(_BOX + r'(?:rm|stop|kill|restart|pause)\b', re.I)
_PIPE_END = re.compile(r'[;\n]|&&|\|\||(?<![>|])&(?!>)')   # 2>&1, &> and |& end nothing
_LOOP = re.compile(r'(?:[;\n&|({]|\b(?:do|then|else)\b)\s*(do|done)\b')
_PS_SPANS = re.compile(r'''(?s)("(?:[^"`]|`.)*"|'[^']*')|(`.)|<#.*?(?:#>|\Z)|(?<![^\s;|&(){},])#[^\n]*''')   # ref-ok: PowerShell text: 1 a quoted string (a \ is a letter there), 2 an escaped letter, else a comment
_ARM = r'''\(?(?:"[^"]*"|'[^']*'|[^()\s;|"'])+(?:\s*\|\s*(?:"[^"]*"|'[^']*'|[^()\s;|"'])+)*\)'''   # a case arm's patterns
_READS = re.compile(r"""(?s)[\s({]*(?:(?:then|do|else)\s+)?(?:(?:cat|tee|ls|chmod|git|rm|wc|head|tail|sed|grep|echo|printf|shellcheck|diff|stat|file)\b(?!.*\|\s*(?:\S*/)?(?:(?:ba|z|da)?sh|python\S*|node|ssh)\b)|(?:ba|z|da)?sh\s+-n\b|\S*py\S*\s.*\bpy_compile\b)""")   # a script's name here runs nothing
_LANG = {'py': 'py', 'sh': 'sh', 'ps1': 'ps', 'js': 'js', 'mjs': 'js', 'cjs': 'js', 'bat': 'cmd', 'cmd': 'cmd'}


class _Foreign(Exception):
    """The command ends a process it did not start: what it does."""


def kill_why(text, ps=False, cwd=''):
    """What in this command (inline code and own scripts included) ends a process it did not start; '' when nothing does."""
    if not _HINT.search(text or ''):
        return ''
    try:
        for second in (False, True):   # then with each # that starts no comment as a letter: it only adds a refusal
            call = _Call(cwd)
            call.second = second
            call.run('ps' if ps else 'sh', text.replace('\x01', ''))
            if not call.hashes:
                break
    except _Foreign as e:
        return str(e)
    except RecursionError:   # nested past what can be read: no answer
        return ''
    return ''


def _box_pipe(flat):
    """The container tool whose list is piped into its own rm / stop / kill, a while loop's body included; '' none."""
    at = 0
    while m := _BOX_LIST.search(flat, at):
        end = _PIPE_END.search(flat, m.end())
        at = end.start() if end else len(flat)
        if loop := re.compile(r'\|&?\s*while\b').search(flat, m.end(), at):
            n, at = 0, len(flat)
            for d in _LOOP.finditer(flat, loop.end()):
                n += 1 if d[1] == 'do' else -1
                if n <= 0:
                    at = d.end()
                    break
        pipe = flat.find('|', m.end(), at)
        if pipe > 0 and _BOX_END.search(flat, pipe, at):
            return m[1]
        at = max(at, m.end())
    return ''


# ---- shell: one call's text, its variables, substitutions and nested shells
class _Call:
    """One command text; a nested shell, substitution or script gets a child that shares the folder and the scripts seen."""

    def __init__(self, cwd, up=None):
        self.cwd, self.up = cwd, up
        self.top, self.depth = (up.top, up.depth + 1) if up else (self, 0)
        self.seen = up.seen if up else set()   # script files read or written by this call
        self.subs = up.subs if up else {}   # one table: a nested text keeps the marks it was cut from
        self.binds, self.known, self.text, self.ps = {}, {}, '', None   # ps: the own-pid test of a ps text
        self.second = self.hashes = False   # the top call's: reads hash_letters' text; met a text that differs there
        self.docs = {}   # script name -> (language, body) a heredoc of this call wrote

    def run(self, lang, text):
        """Check a text in its language (sh, cmd, ps, py, js)."""
        if self.depth <= 8:
            if lang in ('sh', 'cmd', 'ps') and (as_letters := hash_letters(text, lang)) != text:
                self.top.hashes = True
                text = as_letters if self.top.second else text
            {'sh': self.shell, 'cmd': self.shell, 'ps': self.ps_text, 'py': self.python, 'js': self.node}[lang](text)

    def child(self, lang, text):
        """Check a nested text."""
        kid = _Call(self.cwd, self)
        kid.run(lang, text)
        return kid

    # -- own pids
    def own(self, word, win=False):
        """True when the shell word is a pid this call started: $!, a variable or file holding it, a job; win: its Windows pid (a Git Bash pid is another number)."""
        if self.ps:
            return self.ps(word)
        w = word.strip('"\'()')
        if w == OWN:
            return True
        if m := re.fullmatch(r'\x01(\d+)\x01', w):
            return self.own_sub(self.subs[int(m[1])], win)
        m = re.fullmatch(r'-?\$(?:\{?(\w+|!|\$|@)(?:\[[@*\w]+\])?(?::?-)?\}?)', w)
        if not m:
            return False
        if m[1] in ('!', '$', 'BASHPID'):
            return not win
        at = self
        while at and m[1] not in at.binds:
            at = at.up
        if not at:
            return False
        if (m[1], win) not in at.known:
            at.known[m[1], win] = False   # while it is resolved: names that only name each other hold no pid
            words = [y for v in at.binds[m[1]] for x in bash_words(v.strip('()')) for y in x.split()]
            words = [x for x in words if x not in ('', '0') and not re.fullmatch(r'\$\{?' + m[1] + r'(\[[@*]\])?\}?', x)]   # P="$P $!"; P=0 first
            at.known[m[1], win] = bool(words) and all(at.own(x, win) for x in words)
        return at.known[m[1], win]

    def own_sub(self, inner, win):
        """True for a $(...) that prints only pids this call started."""
        t = inner.strip()
        if m := re.fullmatch(r'cat\s+"?/proc/([^/\s"]+)/winpid"?(\s+2>\S+)?', t):
            return self.own(m[1])
        if m := re.fullmatch(r"""ps\s+-p\s+(\S+)(?:\s+-o\s+(pid)=|(?:\s+2>\S+)?\s*\|\s*(?:tail\s+\S+(?:\s+\+?\d+)?\s*\|\s*)?awk\s+'[^'$]*\$(\d)[^'$]*')""", t):   # its pid ($1) or winpid ($4), never the parent's
            return (m[3] == '4' if win else m[2] or m[3] == '1') and self.own(m[1])
        if win:
            return False
        if re.fullmatch(r'jobs\s+-\w*p\w*(\s+%?\w+)*(\s*\|\s*(tail|head)(\s+-n)?(\s*-?\d+)?)?', t) or re.search(r'&\s*echo\s+"?\$!"?$', t):
            return True
        if m := re.fullmatch(r'(?:pgrep\s+-P|ps\s+-o\s+pid=\s+--ppid)\s+(\S+)', t):
            return self.own(m[1])
        if m := re.fullmatch(r'(?:cat\s+|<\s*)(\S+)(\s+2>\S+)?', t):   # a pid file this same call wrote
            wrote = re.findall(r'\b(?:echo(?:\s+-[neE]+)*|printf\s+\S+)\s+(\S+)\s*(?:>>?|\|\s*tee(?:\s+-a)?\s)\s*' + re.escape(m[1]) + r'(?=[\s;&|)]|$)', self.top.text)
            return bool(wrote) and all(self.own(x) for x in wrote)
        return False

    # -- the text
    def shell(self, text):
        """Check bash (or cmd) text."""
        self.text = text = text.replace('\r', '')
        docs = []

        def doc(m):
            docs.append((m[1], m[4], m[5] if m[2] else re.sub(r'\\([$`\\])', r'\1', m[5])))
            return m[1] + m[4]
        text = _HEREDOC.sub(doc, text)
        for head, tail, body in docs:
            self.heredoc(head, tail, body)
        text, inner = self.cut_subs(text)
        flat = re.sub(QUOTED_RX, '""', text)
        if box := _box_pipe(flat):
            raise _Foreign(f'{box} ends every container a list prints, other sessions\' too')
        for m in re.finditer(r'''(?:^|[\s;&|({])(\w+)(?:\[[^\]\s]*\])?\+?=(\([^)]*\)|(?:"[^"]*"|'[^']*'|[^\s;&|"'])*)''', text):
            self.binds.setdefault(m[1], []).append(m[2])
        for m in re.finditer(r'\bfor\s+(\w+)\s+in\s+([^;\n]*)', text):
            self.binds.setdefault(m[1], []).append(m[2])
        for m in re.finditer(r'\b(?:read|mapfile|readarray)\s+((?:-\w+\s+)*)([\w \t]+)', flat):
            for name in m[2].split():
                self.binds.setdefault(name, []).append('?')
        for m in re.finditer(r'\bread\s+(?:-r\s+)?(\w+)\s*<\s*([^\s;&|<()]+)', text):   # read P < pidfile: as P=$(cat pidfile)
            if '?' not in self.binds.get(m[1], ()):   # quoted text, a comment: no read of this call
                continue
            n = len(self.subs)
            self.subs[n] = f'cat {m[2]}'
            self.binds[m[1]].remove('?')   # its own one: another read of the name stays unknown
            self.binds[m[1]].append(f'\x01{n}\x01')
        funcs = set(re.findall(r'(?:^|[\s;&])([\w-]+)\s*\(\)\s*\{', flat) + re.findall(r'\bfunction\s+([\w-]+)', flat))
        for m in re.finditer(r'(?:^|[;&|({\n!]|\b(?:then|do|else|if|elif|while|until|time)\b)(?=[ \t]*([\w-]+)[ \t]+([^;&|)\n{(]+))', text) if funcs else ():
            if m[1] in funcs:
                for k, x in enumerate(bash_words(_RED.sub(' ', m[2])), 1):
                    self.binds.setdefault(str(k), []).append(x)
                    self.binds.setdefault('@', []).append(x)
        text = re.sub(QUOTED_RX + r'|((?<![\w$])\w+\+?=)\((?:' + QUOTED_RX + r'|[^()"\'])*\)', lambda m: m[1] or m[0], text)   # an array's words run nothing
        if 'esac' in text:   # nor do a case's patterns
            text = re.sub(r';[;&]&?\s*(?!esac)' + _ARM, ' ;; ', re.sub(r'\bcase\s+(?:"[^"]*"|\S+)\s+in\s+' + _ARM, ' ', text))
        for sub in inner:
            self.child('sh', sub)
        from crafty.lib.guard_basetools import split_shell_statements
        sts = split_shell_statements(text, 'Bash')
        for st in sts:
            for i, c in enumerate(st):
                c = re.sub(r'''^(case\s.*?\sin\s+)?\(?[\w.*?|"'-]+\)\s+(?=\S)''', '', c)   # a case arm
                self.command(bash_words(c), c, st[:i])
        for name in list(self.top.docs):   # run another way: cat s.sh | sh, F=s.sh; sh $F, cp s.sh t.sh; sh t.sh
            if any(name in c for st in sts for c in st if not _READS.match(' | '.join(st))):
                self.script(name)

    def heredoc(self, head, tail, body):
        """A heredoc fed to an interpreter, or written to a script (script() reads it when this call runs it)."""
        if m := re.search(r'''(?:>|\btee\s)\s*["']?([^\s"';|&]+\.(\w+))''', head + ' ' + tail):
            name = re.split(r'[\\/]', m[1])[-1]
            lang = _LANG.get(m[2].lower())
            self.seen.add(self.full(m[1]))   # the file on disk is the old one
            if lang:
                self.top.docs.setdefault(name, []).append((lang, body))
            return
        for part in (re.split(r'[|;&]', head)[-1], *tail.split('|')[1:]):
            w = [re.sub(r'\.exe$', '', re.split(r'[\\/]', x)[-1].lower()) for x in bash_words(_RED.sub(' ', part))]
            at = next((k for k, x in enumerate(w) if re.fullmatch(r'python[\d.]*|py|node|bash|sh|zsh|dash|pwsh|powershell', x)), None)   # ref-ok: interpreters a typed command may feed
            if w[:1] == ['ssh'] and at is None:   # only a login shell reads the text as commands
                w, k = bash_words(_RED.sub(' ', re.sub(QUOTED_RX, 'x', part))), 1
                while k < len(w) and w[k].startswith('-'):
                    k += 2 if re.fullmatch(r'-[bcDEeFIiJLlmOopQRSWw]', w[k]) else 1
                if len(w) <= k + 1:
                    self.child('sh', body)
            elif at is not None and ([x for x in w[at + 1:] if x == '-' or not x.startswith('-') and x != 'utf8'] or ['-'])[0] == '-':
                self.child(_lang_of(w[at]), body)

    def cut_subs(self, text):
        """The text with each live $(...) and `...` as a mark, and what those run."""
        out, i, q, new, dead = [], 0, '', [], False   # dead: a $( never closed: a syntax error, nothing after it runs
        while i < len(text):
            ch = text[i]
            if ch == '\\' and q != "'":
                out.append(text[i:i + 2])
                i += 2
                continue
            if ch in '\'"' and (not q or q == ch):
                q = '' if q else ch
            end = -1
            if q != "'" and ch == '`':
                end = text.find('`', i + 1)
                inner = text[i + 1:end]
            elif q != "'" and text.startswith('$(', i) and not text.startswith('$((', i) and not dead:
                end = close_paren(text, i + 1)
                dead = end < 0
                inner = text[i + 2:end]
            if end > 0:
                n = len(self.subs)
                self.subs[n] = inner
                new.append(inner)
                out.append(f'\x01{n}\x01')
                i = end + 1
                continue
            out.append(ch)
            i += 1
        return ''.join(out), new

    def command(self, w, raw='', before=()):
        """Check one command's words; before: the pipeline's earlier commands."""
        w, fed = bash_words(_RED.sub(' ', raw)) if raw and 'xargs' in w else list(w), False
        while w:
            x = w[0]
            if re.fullmatch(r'do|then|else|elif|if|while|until|function|!|\{|\(|&', x) or re.match(r'\w+\+?=', x) or w[1:2] == ['{']:   # name() { ...
                w.pop(0)
            elif x[:1] in ('(', '{') and len(x) > 1:
                w[0] = x[1:]
            elif x == 'command' and w[1:2] and re.fullmatch(r'-[vV]', w[1]):
                return
            elif re.fullmatch(r'env|command|exec|builtin|nohup|time|setsid|sudo|stdbuf|nice|winpty|watch|xargs|parallel|busybox|start|timeout', x):
                fed = fed or x in ('xargs', 'parallel')
                w.pop(0)
                while w and (w[0].startswith('-') or x == 'env' and re.match(r'\w+=', w[0])):
                    o = w.pop(0)
                    if x == 'xargs' and o[:2] == '-I' and (mark := o[2:] or (w[0] if w else '')):   # the marked word is the list's
                        k = 0 if o[2:] else 1
                        w, raw = w[:k] + [a.replace(mark, '$_listed') for a in w[k:] if a != mark], ''
                    if w and re.fullmatch(_VALUE_OPT.get(x, '(?!)'), o):
                        w.pop(0)
                if x == 'timeout' and w:
                    w.pop(0)
            else:
                break
        if not w:
            return
        lf = re.sub(r'\.exe$', '', re.split(r'[\\/]', w[0])[-1].lower())
        av = [a[:-1] if a.endswith(')') and a.count(')') > a.count('(') else a for a in w[1:]]
        if lf in ('npm', 'pnpm', 'yarn', 'bun') and av[:1] and av[0] in ('exec', 'dlx', 'x'):
            lf, av = 'npx', [a for a in av[1:] if a != '--']
        if lf in ('kill', 'pkill', 'killall', 'skill', 'taskkill', 'tskill'):   # arch-ok: matches agents' commands, runs none
            if self.ps and not re.search(r'[\\/]', w[0]):
                return   # ps_text() read it
            if raw:   # 2>/dev/null is no target
                k = bash_words(_RED.sub(' ', re.sub(r'^[\s({]+', '', raw)))
                av = [a.rstrip(')') for a in k[k.index(w[0]) + 1:]] if w[0] in k else av
            self.kill(lf, [a for a in av if a not in ('}', ')', '')], before if fed else None)
        elif '--help' in av and lf in ('npx', 'pnpx', 'bunx', 'fuser', 'kill-port', 'pskill', 'docker', 'podman', 'nerdctl'):
            return
        elif lf == 'pskill' or lf == 'fuser' and any(re.match(r'-\w*k|--kill', a) for a in av) or lf == 'kill-port' or lf in ('npx', 'pnpx', 'bunx') and any(
                re.match(r'(fkill|kill-port)(-cli)?(@|$)', a) for a in av[:3]):
            raise _Foreign(f'{" ".join([lf, *av])[:60]} ends whoever has that name or port')
        elif why := _stops(lf, av):
            raise _Foreign(why)
        elif lf == 'find' and (at := next((k for k, a in enumerate(av) if re.fullmatch(r'-(exec|ok)(dir)?', a)), None)) is not None:
            self.command(av[at + 1:])
        elif lf == 'wmic':   # arch-ok: matches agents' commands, runs none
            if re.search(r'(?i)\bprocess\b.*\b(delete|terminate)\b', ' '.join(av)):
                raise _Foreign('wmic ends processes by a filter')   # arch-ok: a message
        elif lf in ('docker', 'podman', 'nerdctl', 'docker-compose'):
            self.container(lf, av)
        elif re.fullmatch(CD_WORDS, lf, re.I) and av:
            self.cwd = self.full(next((a for a in av if not a.startswith('-')), '.'))
        elif lf in ('trap', 'eval') and av:
            self.child('sh', av[0] if lf == 'trap' else ' '.join(av))
        elif lf == 'cmd':
            at = next((k for k, a in enumerate(av) if re.fullmatch(r'//?[ckCK]', a)), None)
            if at is not None:
                self.child('cmd', ' '.join(av[at + 1:]))
        elif lf == 'wsl':
            if av[:1] and av[0] in ('--shutdown', '--terminate', '-t', '--unregister'):
                raise _Foreign(f'wsl {av[0]} ends the containers of every session')
            k = 0
            while k < len(av) and av[k].startswith('-'):
                k += 2 if re.fullmatch(r'-d|-u|--(distribution|user|cd|shell-type)', av[k]) else 1
            _Call(self.cwd, self).command(av[k:])
        elif lf == 'ssh':
            k = 0
            while k < len(av) and av[k].startswith('-'):
                k += 2 if re.fullmatch(r'-[bcDEeFIiJLlmOopQRSWw]', av[k]) else 1
            self.child('sh', ' '.join(av[k + 1:]))
        elif lf in ('powershell', 'pwsh'):   # ref-ok: a typed launcher
            k = 0
            while k < len(av) and re.match(r'-\w', av[k]) and not re.fullmatch(r'(?i)-(c|command|f|file)', av[k]):
                k += 2 if re.fullmatch(r'(?i)-(ep|ex\w*|w|windowstyle|version|v|outputformat|o|inputformat|encodedcommand|e|enc|workingdirectory|wd)', av[k]) else 1
            if k < len(av) and av[k].startswith('-'):
                k += 1
            if k < len(av):
                self.script(av[k]) if re.search(r'(?i)\.ps1$', av[k]) else self.child('ps', ' '.join(av[k:]))   # ref-ok: an agent's own script
        elif re.fullmatch(r'python[\d.]*|py|node|deno|bun|bash|sh|zsh|dash|source|\.', lf):
            lang = _lang_of(lf)
            code = py_code([lf, *av]) if lang == 'py' else next(
                (av[k + 1] for k in range(len(av) - 1) if re.fullmatch(r'-\w*c' if lang == 'sh' else r'-e|--eval|-p|--print', av[k])), None)
            if code is not None:
                self.child(lang, code)
            elif lang == 'sh' and '<<<' in raw and av:
                self.child('sh', av[-1])
            elif lang == 'sh' and before and not [a for a in av if not a.startswith('-')]:   # ... | sh: the text it is fed
                src = bash_words(before[-1])
                if src[:1] in (['echo'], ['printf']):
                    self.child('sh', ' '.join(src[1:]))
                elif re.search(r'\b(p?kill|killall|taskkill)\b', ' '.join(before)):   # arch-ok: matches agents' commands, runs none
                    raise _Foreign('kill lines piped into a shell end every pid a list prints, other sessions\' too')
            elif f := next((a for a in av if re.search(r'\.\w+$', a) and not a.startswith('-')), ''):
                if not {'-n', 'py_compile'} & set(av[:av.index(f)]):   # a syntax check runs nothing
                    self.script(f, lang)
        elif re.search(r'\.(sh|ps1|bat|cmd|py)$', w[0], re.I):
            self.script(w[0])

    def kill(self, lf, av, before):
        """kill, pkill, killall, taskkill: only own pids."""
        if lf in ('pkill', 'killall', 'skill'):
            par = next((av[k + 1] for k in range(len(av) - 1) if av[k] in ('-P', '--parent')), '')
            if not (lf == 'pkill' and par and self.own(par)) and not {'-0', '--help', '-V', '--version'} & set(av) and not (lf == 'killall' and av[:1] == ['-l']):
                raise _Foreign(f'{lf} ends every process a name or pattern matches, other sessions\' too')
            return
        if lf in ('taskkill', 'tskill'):   # arch-ok: matches agents' commands, runs none
            flat = [re.sub(r'^//', '/', a).lower() for a in av]
            if '/?' in flat:
                return
            if any(re.match(r'[/-](im|fi)\b', a) for a in flat):
                raise _Foreign(f'{lf} ends every process a name or filter matches, other sessions\' too')
            ids = [av[k + 1] for k in range(len(av) - 1) if re.fullmatch(r'[/-]pid', flat[k])] or [a for a in av if not re.match(r'[/-]', a)]
            if not ids or not all(self.own(x, win=True) for x in ids):
                raise _Foreign(f'{lf} {" ".join(self.show(x) for x in ids)} ends a pid this call did not start')
            return
        if {'-0', '-l', '-L', '--list', '--help'} & set(av) or re.match(r'(-s|-n|--signal) 0\b', ' '.join(av)):
            return
        ids, k, sig = [], 0, False
        while k < len(av):
            if av[k] in ('-s', '-n', '--signal'):
                k, sig = k + 1, True
            elif not re.match(r'-(?!\$)', av[k]) or sig and re.fullmatch(r'-\d+', av[k]):   # after the signal, -N is a process group
                ids.append(av[k])
            else:
                sig = True
            k += 1
        if before is not None and not ids:
            src = before[0].strip() if before else ''
            if not (len(before) == 1 and (self.own_sub(src, False) or re.fullmatch(r'(echo|printf)\s.*', src) and all(self.own(x) for x in bash_words(src)[1:]))):
                raise _Foreign('xargs kill ends every pid a list prints, other sessions\' too')
        bad = [x for x in ids if not x.startswith('%') and not self.own(x)]
        if bad:
            raise _Foreign(f'kill {" ".join(self.show(x) for x in bad)[:80]} ends a pid this call did not start')

    def container(self, lf, av):
        """docker rm / stop / kill of containers a list or filter named."""
        k = 0
        while k < len(av) and av[k].startswith('-'):
            k += 2 if av[k] in ('-H', '--host', '-c', '--context', '-l', '--log-level') else 1
        at = 0 if lf == 'docker-compose' else k + 1 if av[k:k + 1] == ['compose'] else None
        while at is not None and at < len(av) and av[at].startswith('-'):
            at += 2 if av[at] in ('-f', '--file', '-p', '--project-name', '--profile', '--env-file', '--project-directory', '--ansi', '--progress', '--parallel') else 1
        if at is not None and av[at:at + 1] == ['down'] and any(re.match(r'--volumes(?!=false)|-(?!-)\w*v', a) for a in av[at:]):
            raise _Foreign('compose down with its volumes removes data every session on this machine uses')
        if at is None and av[k + 1:k + 2] == ['prune'] and av[k] in ('system', 'volume', 'container') and not {'-h', '--help'} & set(av):
            raise _Foreign(f'{lf} {av[k]} prune removes containers or data of other sessions')
        if av[k:k + 1] == ['container']:
            k += 1
        if av[k:k + 1] and av[k] in ('rm', 'stop', 'kill', 'restart', 'pause') and any(self.listed(a) for a in av[k + 1:]):
            raise _Foreign(f'{lf} {av[k]} ends every container a list prints, other sessions\' too')

    def listed(self, word, seen=None):
        """True when a word comes from a container list."""
        if any(_BOX_LIST.search(self.subs[int(n)]) for n in re.findall(r'\x01(\d+)\x01', word)):
            return True
        seen = set() if seen is None else seen   # each name once: A="$A x" many times stays linear
        for name in re.findall(r'\$\{?(\w+)', word):
            if name not in seen:
                seen.add(name)
                if any(self.listed(v, seen) for v in self.binds.get(name) or ()):
                    return True
        return False

    def show(self, word):
        """The word as typed (a substitution mark written out)."""
        return re.sub(r'\x01(\d+)\x01', lambda m: f'$({self.subs[int(m[1])]})', word)

    def full(self, f):
        """The absolute path of a typed one, / separators."""
        f = re.sub(r'^/tmp(?=/|$)', lambda m: tempfile.gettempdir(), f) if os.name == 'nt' else f   # arch-ok: where Git Bash puts an agent's /tmp
        f = drive_path(f)
        try:
            return os.path.abspath(f if is_rooted(f) else _join_path(self.cwd or os.getcwd(), f)).replace('\\', '/')
        except (OSError, ValueError):
            return f

    def script(self, f, lang=''):
        """An agent's own script file (its work folder, a temp folder); a repo's or the kit's scripts are reviewed code."""
        path = self.full(f)
        if docs := self.top.docs.pop(path.rsplit('/', 1)[-1], None):
            for doc in docs:   # written twice or in two folders: each body
                self.child(*doc)
            return
        own = re.search(r'(?i)/work/(agents|qa-runs)/|/scratchpad/', path) or path.lower().startswith(tempfile.gettempdir().replace('\\', '/').lower() + '/')   # arch-ok: an agent's script there is read
        kit = paths.KIT_DIR.replace('\\', '/').lower() + '/kitlib/'
        if not own or path in self.seen or path.lower().startswith(kit):
            return
        self.seen.add(path)
        try:
            if os.path.getsize(path) > SCRIPT_SCAN_MAX_BYTES:
                return
            with open(path, encoding='utf-8-sig', errors='replace') as fh:
                body = fh.read().replace('\x01', '')
        except (OSError, ValueError):
            return
        lang = _LANG.get(path.rsplit('.', 1)[-1].lower()) or lang
        if lang and _HINT.search(body):
            try:
                self.child(lang, body)
            except _Foreign as e:
                raise _Foreign(f'{os.path.basename(path)}: {e}') from None

    # ---- ps text: names, filters, objects from a process list
    def ps_text(self, text):
        """Check the text of a ps command or script."""
        def hs(m):   # a here-string is data, but not when a shell gets it
            taker = r'(powershell|pwsh|iex|Invoke-Expression)\b'   # ref-ok: a typed launcher
            line = m.string[m.string.rfind('\n', 0, m.start()) + 1:m.start()]
            if re.search(r'(?i)\b' + taker + r'[^|;]*$', line) or re.compile(r'(?i)\s*\|\s*' + taker).match(m.string, m.end()):
                self.child('ps', m[0][2:-2])
            return '""'
        text = re.sub(r'`\r?\n\s*', ' ', re.sub(r'(?i)\$(script|global|local|private):', '$', text))   # one line per command
        self.text = text = re.sub(_HS_RX, hs, text) if re.search(r'''\n['"]@''', text) else text   # none closed: nothing to scan for
        code = _PS_SPANS.sub(lambda m: m[1] or m[2] or ' ', text)   # quotes and comments in one pass: a # inside quotes starts no comment (kit review 2026-12-30)
        flat = _PS_SPANS.sub(lambda m: '""' if m[1] else m[2] or ' ', text)
        binds = {}
        for m in re.finditer(r'(?i)\$(\w+)\s*\+?=\s*([^;\n]+)|\bforeach\s*\(\s*\$(\w+)\s+in\s+([^\n{]+?)\)\s*\{', flat):
            if not re.fullmatch(r'@\(\s*\)|(?i:\$null)', (m[2] or m[4]).strip()):
                binds.setdefault((m[1] or m[3]).lower(), []).append((m[2] or m[4]).strip())

        def own(x, hops=4):
            x = x.strip('"\' ,()')
            m = re.fullmatch(r'(?i)\$(\w+)(\.Id)?', x)
            vals = binds.get(m[1].lower()) if m else None
            return x == OWN or bool(vals) and hops > 0 and all(
                re.match(r'(?i)New-Object\s+(System\.)?Diagnostics\.Process\b|(?:[\w.$]+\s*\|\s*(?:%|ForEach-Object)\s*\{)?\s*\(?\s*Start-Process\b.*\s-PassThru\b|\[[\w.]*Process\]::Start\(', v) or own(v, hops - 1) for v in vals)
        self.ps = own
        for m in re.finditer(r'''(?i)(?:\b(?:iex|Invoke-Expression)\s+(["'])(.*?)\1|(["'])((?:(?!\3).)*)\3\s*\|\s*(?:iex|Invoke-Expression)\b)''', code):
            self.child('ps', m[2] or m[4] or '')
        if re.search(r'''(?i)\b(Start-Process|saps)\s+(-FilePath\s+)?["']?(taskkill|wmic)\b[^;\n]*(/(im|fi)\b|\bdelete\b)''', code):   # arch-ok: matches agents' commands, runs none
            raise _Foreign('taskkill by name or filter ends every process that matches, other sessions\' too')   # arch-ok: a message
        if re.search(r'(?i)\b(Invoke-(Cim|Wmi)Method|icim|iwmi)\b[^;\n]*\bTerminate\b', code):
            raise _Foreign('Terminate on Win32_Process ends every process a filter matches, other sessions\' too')
        if re.search(r'(?i)\b(Remove-(CimInstance|WmiObject)|rcim|rwmi)\b', flat) and re.search(r'(?i)Win32_Process\b', code):
            raise _Foreign('removing a Win32_Process instance ends every process a filter matches, other sessions\' too')
        for m in re.finditer(r'(?i)(\$\w+(?:\.\w+)*|\)|\])\s*\.(Kill|Terminate|CloseMainWindow)\(', flat):
            if not own(m[1]):
                raise _Foreign(f'{m[1]}.{m[2]}() ends a process this call did not start')
        for m in re.finditer(r'(?i)\|\s*(?:%|ForEach-Object|foreach)\s+(?:-MemberName\s+)?(Kill|Terminate|CloseMainWindow)\b', flat):
            src = re.split(r'[;\n{]', flat[:m.start()])[-1].split('|')
            if len(src) > 1 or not own(src[0]):
                raise _Foreign(f'{m[1]} of a pipeline ends processes this call did not start')
        for m in re.finditer(r'(?i)(^|[;|{(&=\n]|\b(?:else|return)\b)\s*(stop-process|spps|kill|taskkill|tskill)(?:\.exe)?(?!\s*=|[\w.:-])([^;|}\n)]*)', flat):   # arch-ok: matches agents' commands, runs none
            av = m[3].replace(',', ' ').split()
            if re.search(r'(?i)\s-WhatIf\b|/\?', m[3]):
                continue
            if re.search(r'(?i)(^|\s)(-(Name|ProcessName|n\w*)\b|//?(im|fi)\b)', m[3]):
                raise _Foreign(f'{m[2]} by name ends every process that matches, other sessions\' too')
            ids, k = [], 0
            while k < len(av):
                if re.fullmatch(r'(?i)-(ErrorAction|ea|ErrorVariable|ev)', av[k]):
                    k += 1
                elif not re.match(r'(?i)-|/', av[k]) and not re.fullmatch(r'[\d*]?>.*|&\d|\$null', av[k]):
                    ids.append(av[k])
                k += 1
            if m[1] == '|' and not ids:
                src = re.split(r'[;\n{]', flat[:m.start()])[-1].split('|')
                ids = src if len(src) == 1 else ['']
            if ids and not all(own(x) for x in ids):
                raise _Foreign(f'{m[2]} {" ".join(ids).strip()[:80]} ends a process this call did not start')
        if box := _box_pipe(flat):
            raise _Foreign(f'{box} ends every container a list prints, other sessions\' too')
        if re.search(r'(?i)' + _BOX + r'(rm|stop|kill|restart|pause)\b[^;|\n]*\(\s*' + _BOX + r'(ps|ls|list)\b', flat):
            raise _Foreign('docker ends every container a list prints, other sessions\' too')
        for m in re.finditer(r'(?i)' + _BOX + r'(?:rm|stop|kill|restart|pause)\b([^;|\n]*)', flat):
            if any(_BOX_LIST.search(v) for name in re.findall(r'\$(\w+)', m[2]) for v in binds.get(name.lower()) or ()):
                raise _Foreign(f'{m[1]} ends every container a list prints, other sessions\' too')
        from crafty.lib.guard_basetools import split_shell_statements
        for st in split_shell_statements(code, 'PowerShell'):   # ref-ok: the tool's name
            for i, c in enumerate(st):
                self.command(bash_words(re.sub(r'\\(?=\w)', '/', c)), '', st[:i])

    # ---- programs: python by its syntax tree, node by its calls
    def python(self, text):
        """Check a Python program."""
        text = textwrap.dedent(text)
        for code in (text, re.sub(r'\$\{?\w+\}?|\$!|\x01\d+\x01', lambda m: 'own_pid' if self.own(m[0]) else '1', text)):   # as typed, then with the shell's values in
            try:
                with warnings.catch_warnings():   # an odd escape is the program's own business
                    warnings.simplefilter('ignore')
                    tree = ast.parse(code)
            except (SyntaxError, ValueError):
                continue   # it does not run either
            return _Py(self, tree).check()

    def node(self, text):
        """Check a node program: a pid typed in or taken from a process list, a shell command that ends by name."""
        ran = re.compile(r"""\b(?:exec|execFile|spawn)(?:Sync)?\(\s*(['"`])(.*?)(?<!\\)\1(?:\s*\+\s*([\w.$]+))?""", re.S)
        lists = any(_PS_LIST.search(m[2]) for m in ran.finditer(text))
        held = set(re.findall(r'\b(\w+)\s*=\s*[\w.$\[\]]*\.pid\b', text))   # const pid = child.pid
        typed = (set(re.findall(r'\b(\w+)\s*=\s*\d+\b', text)) - set(re.findall(r'\b(\w+)\s*=(?![=>])\s*(?![\s\d])', text))   # let pid = 0; pid = start()
                 | set(re.findall(r'\b(\w+)\s*=(?![=>])[^;\n=]*\bargv\b', text))) - held

        def pid(name):   # as in Python: foreign when typed or when the program reads a process list
            name = name.strip()
            return OWN if re.search(r'\.pid\b', name) or name in held or name not in typed and 'argv' not in name and not lists else '$_foreign'
        if re.search(r'\bprocess\.kill\([^;\n,]*\bargv\b', text):
            raise _Foreign('process.kill of a typed pid ends a pid this program did not start')
        for m in re.finditer(r'\bprocess\.kill\(\s*(?:-\s*)?(\d+|[^,()\s]+)\s*(,\s*0\s*\))?', text):
            if not m[2] and (m[1].isdigit() or pid(m[1]) != OWN):
                raise _Foreign(f'process.kill({m[1][:40]}) ends a pid this program did not start')
        for m in re.finditer(r'''\bexec(?:Sync)?\(\s*([A-Za-z_$][\w$]*)\s*[,)]''', text):   # a command held in a name
            for v in re.finditer(rf'''(?<![\w$.]){re.escape(m[1])}\s*=\s*(["'`])(.*?)(?<!\\)\1''', text, re.S):
                self.child('sh', re.sub(r'\$\{([^}]*)\}', lambda x: pid(x[1]), v[2]))
        text = re.sub(r'\b((?:spawn|execFile)(?:Sync)?\(\s*)([A-Za-z_$][\w$]*)(?=\s*,)', lambda m: m[1] + next((v[1] for v in re.finditer(rf'''(?<![\w$.]){re.escape(m[2])}\s*=\s*("[^"]*"|'[^']*'|`[^`]*`)''', text)), m[2]), text)
        for m in ran.finditer(text):
            if m[0].startswith('exec') and not m[0].startswith('execFile'):
                self.child('sh', re.sub(r'\$\{([^}]*)\}', lambda x: pid(x[1]), m[2]) + (pid(m[3]) if m[3] else ''))
        for m in re.finditer(r"""\b(?:spawn|execFile)(?:Sync)?\(\s*(['"`])(.*?)\1\s*,\s*\[(.*?)\]""", text, re.S):
            self.command([m[2], *(re.sub(r"""^['"`]|['"`]$""", '', a.strip()) if re.match(r"""\s*['"`]""", a) else pid(re.sub(r'^\s*String\(|\)\s*$', '', a)) for a in m[3].split(',') if a.strip())])


def _lang_of(exe):
    """The language an interpreter runs."""
    return 'py' if exe.lower().startswith('py') else 'js' if re.match(r'(?i)node|deno|bun', exe) else 'ps' if re.match(r'(?i)pwsh|powershell', exe) else 'sh'   # ref-ok: a typed launcher


_PS_LIST = re.compile(r'(?i)\b(tasklist|pgrep|pidof|lsof|fuser|netstat|wmic|Get-Process|Win32_Process|ps\s+-?[aefuxw]+)\b')   # arch-ok: matches a program's text, runs none
_SHELL_CALLS = {'run', 'Popen', 'call', 'check_call', 'check_output', 'system', 'popen', 'getoutput', 'getstatusoutput', 'create_subprocess_exec', 'create_subprocess_shell'}


_VALUE_OPT = {'xargs': r'-[nIPLdsEa]|--(max-args|max-procs|max-chars|delimiter|arg-file)', 'timeout': r'-[ks]|--(signal|kill-after)',
              'sudo': r'-[ugh]|--(user|group|host)', 'nice': r'-n|--adjustment', 'env': r'-[uC]|--(unset|chdir)', 'watch': r'-n|--interval', 'stdbuf': r'-[ioe]'}


def _stops(lf, av):
    """Why a shared tool's own stop command ends what other agents use; '' when it does not."""
    words, k = [], 0
    while lf == 'redis-cli' and k < len(av):   # its first word that is no option is the server command
        if not av[k].startswith('-'):
            words = [av[k].lower()]
            break
        k += 2 if re.fullmatch(r'-[hpanurs]|--(user|pass)', av[k]) else 1
    if re.fullmatch(r'gradlew?(\.bat)?|mvnd(\.cmd)?', lf) and '--stop' in av:
        return f'{lf} --stop ends the build daemons of every agent (your own build: --no-daemon)'
    if words == ['shutdown'] or lf == 'mysqladmin' and 'shutdown' in av:
        return f'{lf} shutdown ends a server other agents use'
    if lf in ('pm2', 'tmux') and av[:1] == [{'pm2': 'kill', 'tmux': 'kill-server'}[lf]] or lf == 'net' and av[:1] == ['stop']:
        return f'{lf} {av[0]} ends what other agents use'
    return ''


class _Py:
    """Where a Python program's killed processes come from: a process list, a typed number, or its own start."""

    def __init__(self, call, tree):
        self.call, self.tree, self.busy = call, tree, set()
        self.up = {kid: n for n in ast.walk(tree) for kid in ast.iter_child_nodes(n)}
        self.calls = {}   # function name -> its calls
        self.binds = {}   # (scope node, name) -> the values bound to it
        self.funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.os = {'os'} | {a.asname for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names if a.name == 'os' and a.asname}
        self.kills = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == 'os' for a in n.names if a.name in ('kill', 'killpg')}
        for n in ast.walk(tree):
            if isinstance(n, ast.Assign):
                for t in n.targets:
                    self.bind(n, t, n.value)
            elif isinstance(n, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and n.value is not None:
                self.bind(n, n.target, n.value)
            elif isinstance(n, (ast.For, ast.AsyncFor)):
                self.bind(n, n.target, n.iter)
            elif isinstance(n, ast.withitem) and n.optional_vars is not None:
                self.bind(n, n.optional_vars, n.context_expr)
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ('append', 'add', 'extend', 'update') and n.args:
                self.bind(n, n.func.value, n.args[0])

    def above(self, n):
        """The nodes around n, innermost first."""
        for _ in self.up:
            n = self.up.get(n)
            if n is None:
                return
            yield n

    def scope(self, n):
        """The function (or module) a node runs in."""
        return next((x for x in self.above(n) if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.Module))), None)

    def bind(self, at, target, value):
        """Record the names a target binds."""
        index = {id(x) for s in ast.walk(target) if isinstance(s, ast.Subscript) for x in ast.walk(s.slice)}   # done[pid] = 1 binds done
        for t in ast.walk(target):
            if isinstance(t, ast.Name) and id(t) not in index:
                self.binds.setdefault((self.scope(at), t.id), []).append(value)

    def values(self, name):
        """The values a used name may hold: its comprehension's or loop's own, else its function's, else the module's."""
        for n in self.above(name):
            if isinstance(n, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
                if hit := [g.iter for g in n.generators if any(isinstance(t, ast.Name) and t.id == name.id for t in ast.walk(g.target))]:
                    return hit
            elif isinstance(n, (ast.For, ast.AsyncFor)) and any(isinstance(t, ast.Name) and t.id == name.id for t in ast.walk(n.target)):
                return [n.iter]
            elif (n, name.id) in self.binds:
                return self.binds[n, name.id]
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and name.id in (args := [a.arg for a in (*n.args.posonlyargs, *n.args.args, *n.args.kwonlyargs)]):
                return self.given(n, name.id, args.index(name.id))   # a parameter: what its callers give
        return []

    def given(self, fn, arg, at):
        """The values the program's calls of fn give one parameter."""
        if fn.name not in self.calls:
            self.calls[fn.name] = [c for c in ast.walk(self.tree) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == fn.name]
        return [v for c in self.calls[fn.name] for v in ([k.value for k in c.keywords if k.arg == arg] or c.args[at:at + 1])]

    def listed(self, e):
        """True when an expression comes from a list of the machine's processes."""
        if id(e) in self.busy:
            return False
        top = not self.busy   # a node is visited once per question: chained reassignments stay linear
        self.busy.add(id(e))
        try:
            if isinstance(e, ast.Call):
                leaf = _leaf(e.func)
                if leaf == 'Popen':
                    return False   # its own child, whatever its arguments
                if leaf in ('process_iter', 'pids', 'parent', 'parents', 'net_connections', 'Win32_Process') or leaf in _SHELL_CALLS and any(
                        isinstance(c, ast.Constant) and isinstance(c.value, str) and _PS_LIST.search(c.value) for a in e.args for c in ast.walk(a)):
                    return True
                if leaf == 'Process' and e.args and self.foreign(e.args[0]):
                    return True
                if isinstance(e.func, ast.Name) and e.func.id in self.funcs and any(
                        r.value is not None and self.listed(r.value) for r in ast.walk(self.funcs[e.func.id]) if isinstance(r, (ast.Return, ast.Yield))):
                    return True
            if isinstance(e, ast.Name):
                return any(self.listed(v) for v in self.values(e))
            return any(self.listed(k) for k in ast.iter_child_nodes(e) if isinstance(k, (ast.expr, ast.comprehension, ast.keyword)))
        finally:
            if top:
                self.busy.clear()

    def typed(self, e, hops=40, seen=None):
        """True for a pid written as a number or taken from the command line."""
        seen = set() if seen is None else seen
        if id(e) in seen:
            return False
        seen.add(id(e))
        if isinstance(e, ast.Constant):
            return isinstance(e.value, int) and e.value > 0 or isinstance(e.value, str) and e.value.isdigit()
        if isinstance(e, (ast.Tuple, ast.List, ast.Set)):
            return any(self.typed(x, hops, seen) for x in e.elts)
        if isinstance(e, ast.Call) and _leaf(e.func) in ('int', 'str') and e.args:
            return self.typed(e.args[0], hops, seen)
        if isinstance(e, ast.Call) and _leaf(e.func) == 'OpenProcess' and len(e.args) > 2:
            return self.typed(e.args[2], hops, seen)
        if isinstance(e, (ast.BoolOp, ast.IfExp)):
            return any(self.typed(x, hops, seen) for x in (e.values if isinstance(e, ast.BoolOp) else (e.body, e.orelse)))
        if any(isinstance(n, ast.Call) and _leaf(n.func) == 'Popen' for n in ast.walk(e)):
            return False   # its own child, whatever its arguments
        if any(isinstance(n, ast.Attribute) and n.attr == 'argv' for n in ast.walk(e)):
            return True
        return isinstance(e, ast.Name) and hops > 0 and any(self.typed(v, hops - 1, seen) for v in self.values(e))

    def foreign(self, e):
        """True for a pid this program did not start."""
        return self.typed(e) or self.listed(e)

    def words(self, e):
        """A command argument as shell text: constants as written, an own value as OWN, a foreign one as a variable."""
        if isinstance(e, ast.Constant):
            return str(e.value)
        if isinstance(e, ast.JoinedStr):
            return ''.join(self.words(v) for v in e.values)
        if isinstance(e, ast.FormattedValue):
            return self.words(e.value)
        if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Add):
            return self.words(e.left) + self.words(e.right)
        if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Mod):
            return re.sub(r'%[sd]', lambda m: self.words(e.right), self.words(e.left))
        if isinstance(e, ast.Call) and _leaf(e.func) in ('str', 'int') and e.args:
            return self.words(e.args[0])
        return '$_foreign' if self.foreign(e) else OWN

    def parts(self, a):
        """A command's word expressions, or a text to split into them: [..], (..), [..] + [..], 'text'.split(), shlex.split('text'); None for another form."""
        if isinstance(a, (ast.List, ast.Tuple)):
            return [x for x in a.elts if not isinstance(x, ast.Starred)]
        if isinstance(a, ast.BinOp) and isinstance(a.op, ast.Add):
            sides = [self.parts(self.one(x)) for x in (a.left, a.right)]
            return None if None in sides else sides[0] + sides[1]
        if isinstance(a, ast.Call) and _leaf(a.func) == 'split':
            text = self.one(a.func.value if isinstance(a.func, ast.Attribute) and not (isinstance(a.func.value, ast.Name) and a.func.value.id == 'shlex') else a.args[0] if a.args else a)
            return [ast.Constant(x) for x in text.value.split()] if isinstance(text, ast.Constant) and isinstance(text.value, str) else None
        return None

    def one(self, a):
        """The value of a name that has one, else the expression."""
        return v[0] if isinstance(a, ast.Name) and len(v := self.values(a)) == 1 else a

    def check(self):
        """Raise on the first call that ends a foreign process."""
        for n in ast.walk(self.tree):
            if not isinstance(n, ast.Call):
                continue
            leaf = _leaf(n.func)
            on_os = isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name) and n.func.value.id in self.os
            if leaf in ('killpg', 'stop_process', 'kill_tree', 'TerminateProcess') or leaf == 'kill' and on_os or isinstance(n.func, ast.Name) and leaf in self.kills:
                probe = len(n.args) > 1 and isinstance(sig := self.one(n.args[1]), ast.Constant) and sig.value == 0
                if n.args and not probe and self.foreign(n.args[0]):
                    raise _Foreign(f'python {leaf}({ast.unparse(n.args[0])[:60]}) ends a pid this program did not start')
            elif leaf.lower() in ('kill', 'terminate', 'send_signal') and isinstance(n.func, ast.Attribute):
                if self.listed(n.func.value):
                    raise _Foreign(f'python {ast.unparse(n.func)[:60]}() ends processes from a list, other sessions\' too')
            elif leaf in _SHELL_CALLS and (args := n.args or [k.value for k in n.keywords if k.arg == 'args']):
                a = self.one(args[0])
                if isinstance(a, ast.Call) and _leaf(a.func) == 'split' and isinstance(a.func, ast.Attribute):
                    own = isinstance(a.func.value, ast.Name) and a.func.value.id == 'shlex'
                    a = self.one(a.args[0] if own and a.args else a.func.value)
                if (parts := self.parts(a)) is not None or leaf == 'create_subprocess_exec':
                    self.call.command([self.words(x) for x in (args if parts is None else parts) if not isinstance(x, ast.Starred)])
                elif isinstance(a, (ast.Constant, ast.JoinedStr, ast.BinOp)):
                    self.call.child('sh', self.words(a))


def _leaf(f):
    """The last name of a called expression."""
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ''
