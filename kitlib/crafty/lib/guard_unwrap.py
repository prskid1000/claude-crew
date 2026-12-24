"""guard_unwrap.py: the commands inside loops, blocks, functions and one-line shell strings as plain lines, for the guard's rules (guard.check_inner).
What cannot be read for certain, or is past the work bounds, is left out: the rules' answer to the typed command stands. No disk access.
Usage: from crafty.lib.guard_unwrap import unwrap. Exit codes: none (library).
Sections: L30-129 words · L132-330 lexer · L333-872 reader"""
import base64, re

from crafty.lib.guard import CD_WORDS, _HS_RX, _ps_parse, drive_path, is_rooted
from crafty.lib.guard_shell import close_paren

DEPTH, LINES, ITEMS, WORK, FLAT = 6, 400, 200, 1_000_000, 16_000   # param-ok: a hook's work bounds, not tunables; WORK: characters read, copied or handed on (x 20); FLAT: characters the rules get
_SH, _PS = r'(?:ba|z|da|k)?sh', r'pwsh|powershell'   # ref-ok: typed shell launchers
_LAUNCH = {'env': '-[uCS]', 'command': '', 'exec': '-a', 'builtin': '', 'nohup': '', 'time': '-[fo]', 'sudo': '-[ughp]', 'setsid': '', 'nice': '-n', 'stdbuf': '-[ioe]',
           'winpty': '', 'xargs': '-[nIPLdsEa]', 'timeout': '-[ks]', 'busybox': '', 'coproc': ''}   # word -> its options that take a value
# a call with none of these is plain: the rules read it as it is
WRAP = re.compile(r'''(?i)\b(?=[bcdefiknpstuwxz])(?:for|while|until|if|case|select|function|eval|trap|iex|invoke-expression|foreach(?:-object)?|cmd|''' + '|'.join([_SH, _PS, *_LAUNCH]) + r''')(?:\.exe)?\b(?=["'\s({;|&)<]|$)'''
                  r'''|`|[$<>]\(|\$\{[ \n|]|\w\s*\(\s*\)|(?:^|[;&|\n(){}])[ \t\r]*(?:[!({]|\w+=\S*[ \t]+\w)|(?:[-\d&=*}]>{1,2}|>&|>\||<>)(?!\s*(?:&?\d|&-|/dev/null))''')
# a # the lexer knows as a letter to bash: after an escaped, joined or odd blank, in ${x:- # } or $'..'; a quote that opens nothing: escaped or in a comment (the rules pair it with a later one)
_GLUED = re.compile(r"""\\[ \t\n]\#|\\["']|[^\S \t\n]\#|\$\{[^}\n]{0,200}[ \t]\#|\$'[^\n]{0,200}[ \t]\#|(?<![^\s;&|()])\#[^\n"']*["']""")
_GATE = re.compile(r'''(?i)crafty\.py["']?\s+gate\b''')   # its command text runs on this machine
_KEY = {'then', 'do', 'else', 'elif', 'if', 'while', 'until', '!', '{'}
_END = {'fi', 'done', 'esac', '}'}
_OP = re.compile(r';;&|;;|;&|&&|\|\||\|&|[;|&()\n]')
_RED = re.compile(r'&>>?|(?:\d+|\{\w+\})?(?:>>|>\||>&|<>|<<<|<<-?|<&|>|<)')
_PLAIN = re.compile(r'[\w./:@%+=,~-]+')
_TEXT = re.compile(r'[^"\\$`]+')
_LIVE = re.compile(r'[\\`$<>]')
_ANSI = {'n': '\n', 't': '\t', 'r': '\r', 'a': '', 'b': '', 'e': '', 'E': '', 'f': ' ', 'v': ' '}


# ---- words: one word of a command, ANSI-C text
class _Lost(Exception):
    """The text cannot be read for certain."""


class _Over(Exception):
    """The whole command is past the work bounds, or its folders cannot be followed."""


_left = [0]   # what is left of WORK in this unwrap


def _pay(n):
    """Count n characters of work."""
    _left[0] -= n
    if _left[0] < 0:
        raise _Over


def _close(s, i):
    """close_paren, its walk counted."""
    j = close_paren(s, i)
    _pay((j if j > 0 else len(s)) - i)
    return j


# an odd blank is a letter in a word; before a # the guard's second reading knows it (read so here, a refusal is lost: the text ends in a stray bracket)
_SKIP = re.compile(r"""(?s)\\.|\$?\(\((?:[^()]|\([^()]*\))*\)\)|\$'(?:[^'\\]|\\.)*'|'[^']*'|<<<|<<(-?)[ \t]*(?:\\?([^ \t\r\n;&|<>()'"`$\\]+)|'([^'\n]+)'|"([^"\n]+)")|(?<![^\s;&|()])\#[^\n]*|(?<![^ \t\r\n;&|()])(?:"""
                   r"""case(?=[ \t\r\n]+(?:"(?:[^"\\]|\\.)*"|'[^']*'|\$\([^()]*\)|\$\{[^}\n]{0,200}\}|\$(?![({])|[^ \t\r\n"'$])+[ \t\r\n]+in[ \t\r\n])|esac(?![\w-]))|[\n"()]""")
_STARTS = re.compile(r'(?:^|[;&|()\n`]|(?<![\w-])(?:then|do|else|elif|if|while|until|!|\{))[ \t\r\n]*$')


def _sub_end(s, i):
    """The index of the ) that closes the $( whose ( is at i: comments, heredoc bodies and case patterns are no brackets; -1 none."""
    n, quote, docs, case, at = 0, [], [], [], i
    while m := _SKIP.search(s, at):
        t, at = m[0], m.end()
        if quote and quote[-1] == n:   # inside "...": only $( opens
            if t == '"':
                quote.pop()
            elif t == '(' and s[m.start() - 1] == '$':
                n += 1
            elif t[0] != '\\':
                _pay(len(t) // 8)
                at = m.start() + 1
        elif t == '"':
            quote.append(n)
        elif t == '(':
            n += 1
        elif t == ')':
            if case and case[-1] == n:   # a pattern's )
                continue
            n -= 1
            if not n:
                _pay(at - i)
                return m.start()
        elif t in ('case', 'esac'):
            if _STARTS.search(s[max(0, m.start() - 12):m.start()]):
                if t == 'case':
                    case.append(n)
                elif case:
                    case.pop()
        elif end := m[2] or m[3] or m[4]:
            docs.append((m[1], end))
        elif t == '\n':
            for tab, end in docs:
                _pay((len(s) - at) // 8)
                d = re.compile(r'(?m)^' + (r'\t*' if tab else '') + re.escape(end) + r'[ \t]*$').search(s, at)
                at = d.end() if d else len(s)
            docs = []
    _pay(len(s) - i)
    return -1


class _Word:
    __slots__ = ('raw', 'val')

    def __init__(self, raw, val):
        self.raw, self.val = raw, val

    def line(self):
        """The word as a rule reads it: without needless quotes, and no quote inside a quoted word (the rules pair them)."""
        if _PLAIN.fullmatch(self.val):
            return self.val
        if not re.search(r'[\'"]', self.val):
            return self.raw
        q = "'" if self.raw[0] == "'" else '"'
        return q + re.sub(r'[\'"\\]', ' ', self.val) + q


def _ansi(t):
    """The text of a $'...' body."""
    def one(m):
        e = m[1]
        if e[0] in 'xuU':
            return chr(int(e[1:], 16)) if len(e) > 1 and int(e[1:], 16) < 0x110000 else m[0]
        if e[0] in '01234567':
            return chr(int(e, 8) & 255)
        return _ANSI.get(e, e)
    return re.sub(r'(?s)\\(x[0-9a-fA-F]{1,2}|u[0-9a-fA-F]{1,4}|U[0-9a-fA-F]{1,8}|[0-7]{1,3}|.)', one, t).split('\0')[0]


# ---- lexer: bash text -> words, operators, redirects; a substitution's text goes to subs, $_ stands in its word
class _Lex:
    def __init__(self, text):
        self.s, self.subs, self.toks, self.docs = text.replace('\r\n', '\n'), [], [], []
        self.i, n = 0, len(self.s)
        _pay(n)
        while self.i < n:
            self.step()
        self.heredocs()

    def step(self):
        """Read one token."""
        s, i = self.s, self.i
        ch = s[i]
        if ch in ' \t\r':
            self.i += 1
        elif s.startswith('\\\n', i):
            self.i += 2
        elif ch == '#':
            nl = s.find('\n', i)
            self.i = len(s) if nl < 0 else nl
        elif (m := _RED.match(s, i)) and not s.startswith(('<(', '>('), i):
            self.i = m.end()
            fd = re.match(r'\d*|\{\w+\}', m[0])[0] if m[0][0] in '{0123456789' else ''
            op = m[0][len(fd):]
            while self.i < len(s) and s[self.i] in ' \t':
                self.i += 1
            w = self.word()
            if op in ('<<', '<<-'):
                tok = ['doc', w.val, w.raw == w.val, op == '<<-', '']
                self.docs.append(tok)
                self.toks.append(tok)
            else:
                self.toks.append(['red', op, w, fd])
        elif m := _OP.match(s, i):
            if m[0] == '(' and s.startswith('((', i) and self.at_start():
                j = _close(s, i + 1)
                if j > 0 and s[j + 1:j + 2] == ')':   # ((arithmetic))
                    self.inner(s[i + 2:j])
                    self.toks.append(['w', _Word(':', ':')])
                    self.i = j + 2
                    return
            self.toks.append(['op', m[0]])
            self.i = m.end()
            if m[0] == '\n':
                self.heredocs()
        else:
            w = self.word()
            _pay((len(s) - i) // 8 if w.raw == '[[' else 1)
            if w.raw == '[[' and (m := re.compile(r'\s\]\](?=[\s;&|)]|$)').search(s, self.i)):   # [[ a > b ]]: a test, no redirect
                self.inner(s[self.i:m.start()])
                self.i = m.end()
                w = _Word(':', ':')
            self.toks.append(['w', w])

    def at_start(self):
        """The next token starts a command (or follows for)."""
        return not self.toks or self.toks[-1][0] == 'op' or self.toks[-1][0] == 'w' and self.toks[-1][1].raw in _KEY | {'for'}

    def heredocs(self):
        """The bodies of the heredocs opened on the line that ended."""
        for tok in self.docs:
            _pay((len(self.s) - self.i) // 8)
            m = re.compile(r'(?m)^' + (r'\t*' if tok[3] else '') + re.escape(tok[1]) + r'[ \t]*$').search(self.s, self.i)
            tok[4], self.i = self.s[self.i:m.start() if m else len(self.s)], min(m.end() + 1, len(self.s)) if m else len(self.s)
            if tok[2]:   # an unquoted word: its $(...) run
                self.inner(tok[4])
        if self.docs and self.toks[-1] != ['op', '\n']:
            self.toks.append(['op', '\n'])
        self.docs = []

    def inner(self, text):
        """The substitutions of a text that runs nothing else."""
        i = 0
        while m := _LIVE.search(text, i):
            i = m.start()
            if text[i] == '\\':
                i += 2
            elif text[i] == '`' or text.startswith(('$(', '<(', '>('), i):
                i = self.sub(text, i)
            else:
                i += 1

    def sub(self, s, i):
        """Keep the command text of the substitution at i; the index after it."""
        if s[i] == '`':
            j = i + 1
            while j < len(s) and s[j] != '`':
                j += 2 if s[j] == '\\' else 1
            if j >= len(s):
                raise _Lost
            self.subs.append(re.sub(r'\\([`$\\])', r'\1', s[i + 1:j]))
            return j + 1
        j = (_close if s.startswith('$((', i) else _sub_end)(s, i + 1)
        if j < 0:
            raise _Lost
        if s.startswith('$((', i) and s[j - 1] == ')':
            self.inner(s[i + 3:j - 1])
        else:
            self.subs.append(s[i + 2:j])
        return j + 1

    def brace(self, s, i):
        """The index after the ${...} at i."""
        j, n = i + 2, len(s)
        while j < n and s[j] != '}':
            if s[j] == '\\':
                j += 2
            elif s[j] == "'" and (k := s.find("'", j + 1)) > 0:
                j = k + 1
            elif s[j] == '`' or s.startswith('$(', j):
                j = self.sub(s, j)
            else:
                j = self.brace(s, j) if s.startswith('${', j) else j + 1
        if j >= n:
            raise _Lost
        if re.match(r'\$\{[ \n|]', s[i:i + 3]):   # ${ command; }
            self.subs.append(s[i + 3:j])
        return j + 1

    def word(self):
        """Read one word at self.i."""
        s, n, at = self.s, len(self.s), self.i
        raw, val, i = [], [], at

        def put(r, v=None):
            raw.append(r)
            val.append(r if v is None else v)
        while i < n:
            if m := _PLAIN.match(s, i):
                put(m[0])
                i = m.end()
                continue
            ch = s[i]
            if ch == "'" or s.startswith("$'", i):
                ansi = ch == '$'
                j = i + 1 + ansi
                while j < n and s[j] != "'":
                    j += 2 if ansi and s[j] == '\\' else 1
                if j >= n:
                    raise _Lost
                t = s[i + 1 + ansi:j]
                t = _ansi(t) if ansi else t
                put("'" + t.replace("'", ' ') + "'" if ansi else s[i:j + 1], t)
                i = j + 1
            elif ch == '"' or s.startswith('$"', i):
                i += 1 + (ch == '$')
                r, v = ['"'], []
                while i < n and s[i] != '"':
                    if m := _TEXT.match(s, i):
                        r.append(m[0])
                        v.append(m[0])
                        i = m.end()
                    elif s[i] == '\\' and i + 1 < n:
                        r.append(s[i:i + 2])
                        v.append(s[i + 1] if s[i + 1] in '"\\$`' else '' if s[i + 1] == '\n' else s[i:i + 2])
                        i += 2
                    elif s[i] == '`' or s.startswith('$(', i):
                        i = self.sub(s, i)
                        r.append('$_')
                        v.append('$_')
                    else:
                        j = self.brace(s, i) if s.startswith('${', i) else i + 1
                        r.append(s[i:j])
                        v.append(s[i:j])
                        i = j
                if i >= n:
                    raise _Lost
                put(''.join(r) + '"', ''.join(v))
                i += 1
            elif ch == '\\':
                if s.startswith('\\\n', i):
                    i += 2
                    continue
                put(s[i:i + 2], s[i + 1:i + 2])
                i += 2
            elif ch == '`' or s.startswith(('$(', '<(', '>('), i):
                i = self.sub(s, i)
                put('$_')
            elif s.startswith('${', i):
                j = self.brace(s, i)
                put(s[i:j])
                i = j
            elif ch == '(' and i > at and s[i - 1] in '=?*+@!':   # a=(words), an extglob
                j = _close(s, i)
                if j < 0:
                    raise _Lost
                self.inner(s[i + 1:j])
                put('$_')
                i = j + 1
            elif ch in ' \t\r\n;|&<>()':
                break
            else:   # an odd blank is a letter to bash, never a blank to the rules
                put('_' if ch.isspace() else ch, ch)
                i += 1
        if i == at and i < n and s[i] not in ')\n':   # an operator where a word must stand
            raise _Lost
        self.i = i
        return _Word(''.join(raw), ''.join(val))


# ---- reader: tokens -> plain lines
def _fill(line, name, value):
    """line with $name / ${name} (not in single quotes) replaced."""
    _pay(len(line) + line.count('$') * len(value))
    rx = r'\$(?:' + re.escape(name) + r'(?!\w)|\{' + re.escape(name) + r'\})'
    return re.sub(r"'[^']*'|" + rx + r'|"(?:[^"\\]|\\.)*"', lambda m: m[0] if m[0][0] == "'" else re.sub(rx, lambda _m: re.sub('[\'"]', '', value) if m[0][0] == '"' else value, m[0]), line, flags=re.S)


class _Reader:
    def __init__(self, cwd, up=None):
        self.cwd, self.depth = cwd, up.depth + 1 if up else 0
        self.vars, self.funcs = (dict(up.vars), dict(up.funcs)) if up else ({}, {})   # name -> value list or None / body lines
        self.top = up.top if up else self
        self.toks, self.i, self.inside, self.late = [], 0, 0, []   # late: the traps of this text
        if not up:
            self.more = self.used = False   # more: the second reading; used: it read something the first left out
            self.changed, self.soft, self.idle = False, False, {}   # soft: only a launcher or X=y before a command; idle: functions not called

    # -- texts
    def text(self, text, lang='sh', scope=True):
        """The plain lines of a nested text; scope: a cd in it ends with it."""
        _pay(len(self.vars) + len(self.funcs))
        kid = _Reader(self.cwd, self)
        if kid.depth > DEPTH:
            return []
        try:
            out = {'sh': kid.shell, 'ps': kid.ps, 'cmd': kid.cmd}[lang](text)
        except _Lost:
            return []
        if scope:
            out += kid.late
        else:
            self.late += kid.late
        if not scope:
            self.cwd, self.vars, self.funcs = kid.cwd, kid.vars, kid.funcs
        elif kid.cwd != self.cwd:
            out.append(self.back(self.cwd))
        return out

    @staticmethod
    def back(cwd):
        """The line that returns to the folder before a subshell; $_: a folder the rules cannot know."""
        return f'cd "{cwd}"' if cwd else 'cd "$_"'

    def add(self, out, lines):
        """Append lines within the bound of one call."""
        lines = lines[:max(0, LINES - len(out))]
        _pay(20 * sum(map(len, lines)))
        out += lines

    def shell(self, text):
        """bash text -> lines."""
        lex = _Lex(text)
        self.toks, self.i = lex.toks, 0
        out = []
        for sub in lex.subs:
            self.top.changed = True
            self.add(out, self.text(sub))
        self.add(out, self.steps())
        if self.i < len(self.toks):
            raise _Lost
        return out

    # -- the grammar
    def peek(self):
        """The next token's kind and text."""
        if self.i >= len(self.toks):
            return '', ''
        t = self.toks[self.i]
        return t[0], t[1].raw if t[0] == 'w' else t[1]

    def block(self, ends=None):
        """The lines of a list inside a wrapper."""
        self.inside += 1
        out = self.steps(ends or ())
        self.inside -= 1
        return out

    def steps(self, ends=()):
        """Lines up to an end word at a command's start, a ) or ;; or the end."""
        out, pipe, join = [], [], False   # join: the next command reads the line before it
        while self.i < len(self.toks):
            kind, t = self.peek()
            if kind == 'op' and t == '(':
                self.i, was = self.i + 1, self.cwd
                body = self.block()
                self.eat(')')
                if self.cwd != was:
                    body.append(self.back(was))
                    self.cwd = was
                self.add(out, body + self.tail())
            elif kind == 'op' and (t == ')' or t[:2] in (';;', ';&')):
                return out
            elif kind == 'op':
                self.i += 1
                if t not in ('|', '|&'):
                    pipe, join = [], False
                continue
            elif kind == 'w' and t in ends:
                return out
            elif kind == 'w' and t in _END | {'then', 'do', 'else', 'elif'}:
                raise _Lost
            elif kind == 'w' and t in ('if', 'while', 'until', '{', 'for', 'select', 'case', 'function'):
                self.top.changed = True
                self.i += 1
                self.add(out, getattr(self, {'if': 'if_', '{': 'brace', 'for': 'for_', 'select': 'for_', 'case': 'case_', 'function': 'func'}.get(t, 'loop'))())
            elif kind == 'w' and t in ('!', 'time', 'coproc'):
                self.top.changed = True
                self.i += 1
                if t == 'coproc' and self.peek()[0] == 'w' and (not self.top.more or re.fullmatch(r'[A-Za-z_]\w*', self.toks[self.i][1].val)) and [x[1] if x[0] == 'op' else x[1].raw for x in self.toks[self.i + 1:self.i + 2] if x[0] in ('op', 'w')] in [[x] for x in ('{', '(', *(('if', 'while', 'until', 'for', 'case', 'select') if self.top.more else ()))]:
                    self.i += 1   # its name
                    self.top.used = True
                continue
            elif [x[:2] for x in self.toks[self.i + 1:self.i + 3]] == [['op', '('], ['op', ')']]:
                self.add(out, self.func())
            else:
                new = self.simple(pipe)
                if join and len(new) == 1 and out:
                    both = f'{out[-1]} | {new[0]}'
                    _pay(len(both))
                    out[-1] = both
                else:
                    self.add(out, new)
                join = len(new) == 1
                continue
            pipe, join = [], False
        return out

    def eat(self, want):
        """Step over the token that must come now."""
        if self.peek()[1] != want:
            raise _Lost
        self.top.changed = True
        self.i += 1

    def tail(self):
        """The redirects after a block, as writes of their own."""
        out = []
        while self.peek()[0] in ('red', 'doc'):
            t = self.toks[self.i]
            self.i += 1
            if t[0] == 'red' and (w := self.target(t)):
                out.append(f': {w}')
        return out

    def target(self, t):
        """'> file' or '< file' for a redirect of a file, else ''."""
        if t[1] == '<':
            return f'< {t[2].line()}'
        return '' if t[1] in ('<&', '<<<') or t[1] == '>&' and re.fullmatch(r'\d*-?', t[2].val) else f'> {t[2].line()}'

    def brace(self):
        """{ list; }"""
        out = self.block(('}',))
        self.eat('}')
        return out + self.tail()

    def if_(self):
        """if list; then list; [elif ...] [else list;] fi"""
        out = self.block(('then',))
        self.eat('then')
        out += self.block(('elif', 'else', 'fi'))
        if self.peek()[1] == 'elif':
            self.i += 1
            return out + self.if_()
        if self.peek()[1] == 'else':
            self.i += 1
            out += self.block(('fi',))
        self.eat('fi')
        return out + self.tail()

    def body(self):
        """do list; done, or { list; } after a for."""
        while self.peek() in (('op', ';'), ('op', '\n')):
            self.i += 1
        if self.peek()[1] == '{':
            self.i += 1
            return self.brace()
        self.eat('do')
        out = self.block(('done',))
        self.eat('done')
        return out + self.tail()

    def loop(self):
        """while / until list; do list; done"""
        return self.block(('do',)) + self.body()

    def for_(self):
        """for name [in words]; do list; done: the body once per plain word."""
        if self.peek()[0] != 'w':
            raise _Lost
        name = self.toks[self.i][1].raw
        self.i += 1
        items = None
        if name == ':':   # for ((...))
            return self.body()
        while self.peek() == ('op', '\n'):
            self.i += 1
        if self.peek() == ('w', 'in'):
            self.i, items = self.i + 1, []
            while self.peek()[0] == 'w':
                items.append(self.toks[self.i][1])
                self.i += 1
        vals = list(dict.fromkeys(w.val for w in items or [] if '$' not in w.raw and '`' not in w.raw))
        self.vars[name] = vals
        out = self.body()
        if not vals or not any(_fill(x, name, '') != x for x in out):
            return out
        return [_fill(x, name, v) for v in vals[:max(1, min(ITEMS, LINES // len(out)))] for x in out]

    def case_(self):
        """case word in (a|b) list;; esac"""
        self.i += 1
        while self.peek() == ('op', '\n'):
            self.i += 1
        self.eat('in')
        out = []
        while True:
            while self.peek() == ('op', '\n'):
                self.i += 1
            if self.peek() == ('w', 'esac'):
                break
            if self.peek() == ('op', '('):
                self.i += 1
            while self.peek()[0] == 'w' or self.peek() == ('op', '|'):
                self.i += 1
            self.eat(')')
            out += self.block(('esac',))
            if self.peek()[0] == 'op':
                if self.peek()[1] == ')':
                    raise _Lost
                self.i += 1
        self.eat('esac')
        return out + self.tail()

    def func(self):
        """name() body / function name body: its lines once here, again per call with that call's words."""
        name = self.peek()[1]
        self.i += 1
        if self.peek() == ('op', '('):
            self.i += 1
            self.eat(')')
        while self.peek() == ('op', '\n'):
            self.i += 1
        self.top.changed = True
        was, t = self.cwd, self.peek()
        self.i += 1
        if t == ('op', '('):
            out = self.block()
            self.eat(')')
            out += self.tail()
        elif t[0] == 'w' and t[1] in ('{', 'if', 'while', 'until', 'for', 'case'):
            out = getattr(self, {'{': 'brace', 'if': 'if_', 'for': 'for_', 'case': 'case_'}.get(t[1], 'loop'))()
        elif t == ('w', ':'):
            out = []
        else:
            raise _Lost
        self.funcs[name], self.cwd = list(out), was
        idle = self.top.idle
        if name in idle:   # defined twice, the first never called: which one runs is not known
            idle[name, len(idle)] = idle[name]
        idle[name] = self.funcs[name]
        return []

    # -- one command
    def simple(self, pipe):
        """One command with its redirects and the pipe it stands in -> lines."""
        words, reds, docs, fed = [], [], [], None
        while self.peek()[0] in ('w', 'red', 'doc'):
            t = self.toks[self.i]
            self.i += 1
            if t[0] == 'w':
                words.append(t[1])
            elif t[0] == 'doc':
                docs.append(t[4])
            elif t[1] == '<<<':
                docs.append(t[2].val)
            elif to := self.target(t):
                reds.append(to)
        if docs:
            fed = docs[-1]
        elif pipe:
            fed = pipe[-1]
        was, self.top.changed = self.top.changed, False
        out = self.command(words, reds, fed)
        self.top.changed |= was
        said = [w.val for w in words[1:] if not w.val.startswith('-')] if words and words[0].val in ('echo', 'printf') else None
        pipe.append(' '.join(said) if said is not None else docs[-1] if docs and words and words[0].val == 'cat' else None)
        return out

    def command(self, words, reds=(), fed=None):
        """Lines of one command: its assignments, what its launchers start, what a shell word is told to run."""
        _pay(20 + len(words))
        out, sets, words = [], [], list(words)
        while words and (m := re.match(r'(\w+)(?:\[[^\]]*\])?\+?=', words[0].raw)):
            w = words.pop(0)
            sets.append(w)
            v = w.val[len(m[0]):]
            self.vars[m[1]] = None if '$' in v or m[1] in self.vars or m[0].endswith('+=') else [v]
        line = lambda ws: ' '.join([*(w.line() for w in ws), *reds])
        if sets:
            self.top.soft |= bool(words)
            out += [f'{w.line()} ;' for w in sets]   # closed: a run of open ones costs the merge rule 2 ** n tries
        launched = False
        while words and (opt := _LAUNCH.get(words[0].val.lower())) is not None:
            name, words, launched = words[0].val.lower(), words[1:], True
            while words and (words[0].val.startswith('-') or name == 'env' and re.match(r'\w+=', words[0].val)):
                w = words.pop(0)
                o = w.val
                if o[0] != '-':
                    out.append(f'{w.line()} ;')
                if o in ('-v', '-V') and name == 'command':
                    return out
                if name == 'env' and re.match(r'-S|--split-string', o):
                    return out + self.nest(words.pop(0) if o in ('-S', '--split-string') and words else _Word(o[2:], o[2:]))
                mark = o[2:] if name == 'xargs' and o[:2] == '-I' else ''
                if opt and words and re.fullmatch(opt, o):
                    mark = words.pop(0).val if o == '-I' else ''
                if mark:
                    _pay(sum(len(w.raw) + 20 for w in words))
                    words = [_Word(w.raw.replace(mark, '$_'), w.val.replace(mark, '$_')) for w in words]
            if name == 'timeout' and words:
                words.pop(0)
        self.top.soft |= launched
        if not words:
            return out if not reds else out + [line([_Word(':', ':')])]
        return out + self.launch(words, line, fed)

    def launch(self, words, line, fed):
        """The lines of a command word and its arguments."""
        lf = re.sub(r'\.exe$', '', re.split(r'[\\/]', words[0].val)[-1].lower())
        av = words[1:]
        if lf in ('eval', 'invoke-expression', 'iex'):
            if lf != 'eval' and av and av[0].val.lower() == '-command':
                av = av[1:]
            joined = _Word(' '.join(w.raw for w in av), ' '.join(w.val for w in av))
            return self.nest(joined, 'sh' if lf == 'eval' else 'ps', scope=False)
        if lf == 'trap' and av:
            body = self.nest(av[0])
            if self.inside:   # where it ends is not known
                return ['cd "$_"', *body, self.back(self.cwd)]
            self.late += body
            return []
        if re.fullmatch(_SH, lf):
            return self.shell_word(words, line, fed)
        if re.fullmatch(_PS, lf):
            return self.ps_word(words, line, fed)
        if lf == 'cmd':
            k = next((k for k, w in enumerate(av) if re.match(r'(?i)//?[ck]', w.val)), None)
            if k is None:
                return [line(words)]
            return self.nest(_Word('', ' '.join([av[k].val.lstrip('/')[1:], *(f'"{w.val}"' if ' ' in w.val and k + 2 < len(av) else w.val for w in av[k + 1:])]).strip()), 'cmd')
        if re.fullmatch(CD_WORDS, lf, re.I):
            to = next((w.val for w in av if not w.val.startswith('-')), '')
            to = drive_path(to)
            self.cwd = None if not to or re.search(r'[$~*?]', to) else to if is_rooted(to) else f'{self.cwd.rstrip("/")}/{to}' if self.cwd else None
            return [line(words)]
        out = [line(words)]
        k = next((k for k, w in enumerate(av[:-1]) if re.search(r'(?:^|[\\/])crafty\.py$', w.val) and av[k + 1].val.lower() == 'gate'), None)
        if k is not None:   # the gate runs its -Cmd (or a bare word) in -Dir; what cmd.exe would split otherwise it refuses itself
            opts = [(re.match(r'(?i)--?([a-z]+)(?:[:=](.*))?$', w.val, re.S), w) for w in av[k + 2:]]
            texts, to, was = [], None, self.cwd
            for (before, _), (m, w) in zip([(None, None), *opts], opts):
                name, val = (m[1], m[2]) if m else (before[1] if before and before[2] is None else 'cmd', w.val)
                if val is not None and 'cmd'.startswith(name.lower()):
                    texts.append(_Word(val, val))
                elif val is not None and 'dir'.startswith(name.lower()):
                    to = _Word(f'"{val}"', val)
            out += self.launch([_Word('cd', 'cd'), to], line, None) if to else []
            for t in texts:
                out += self.nest(t)
            if to:
                self.cwd = was
                out.append(self.back(was))
        if lf == 'find':
            k = 0
            while k < len(av):
                if re.fullmatch(r'-(?:exec|ok)(?:dir)?', av[k].val):
                    end = next((j for j in range(k + 1, len(av)) if av[j].val in (';', '+')), len(av))
                    self.top.changed = True
                    out += self.command([_Word(w.raw.replace('{}', '$_'), w.val.replace('{}', '$_')) for w in av[k + 1:end]])
                    k = end
                k += 1
        if words[0].val in self.funcs:
            self.top.idle.pop(words[0].val, None)
            body = self.called(self.funcs[words[0].val], av, True)
            if any(re.match(rf'(?:{CD_WORDS})\b', x) for x in body):   # the folder of all that follows is not certain
                raise _Over
            out += body
        return out

    def called(self, lines, av, every=False):
        """A function's lines, or a -c text's, with the call's words for $1, $@."""
        out, args = [], ' '.join(w.line() for w in av)
        for x in lines:
            y = _fill(_fill(re.sub(r'"\$(?:@|\{@\})"', '$@', x), '@', args), '*', args)
            for k, w in enumerate(av[:9], 1):
                y = _fill(y, str(k), w.line())
            if every or y != x:
                out.append(y)
        return out

    def nest(self, word, lang='sh', scope=True):
        """The lines of a one-line shell text; a variable in it is filled when the call sets it to plain text."""
        self.top.changed = True
        texts = [word.val]
        for name in dict.fromkeys(re.findall(r'\$\{?(\w+)', word.val)):
            vals = self.vars.get(name)
            if vals and len(vals) * len(texts) <= ITEMS:
                rx = r'\$(?:' + name + r'(?!\w)|\{' + name + r'\})'
                _pay(sum(len(t) * len(vals) + t.count('$') * sum(map(len, vals)) for t in texts))
                texts = [re.sub(rx, lambda _m, v=v: v, t) for t in texts for v in vals]
        out = []
        for t in texts:
            self.add(out, self.text(t, lang, scope))
        return out

    def shell_word(self, words, line, fed):
        """bash [options] -c text [words] / a script / the text it is fed."""
        k, said = 1, False
        while k < len(words) and re.match(r'[-+]\w|--', words[k].val):
            o = words[k].val
            said |= bool(re.match(r'-\w*c', o))
            k += 2 if re.fullmatch(r'[-+]\w*[oO]|--(?:rcfile|init-file)', o) else 1
        if said:
            if k >= len(words):
                return []
            out = self.nest(words[k])
            return out + self.called(out, words[k + 2:])
        if k < len(words) and words[k].val not in ('-', '/dev/stdin'):   # a script file
            return [line(words)]
        return [line(words)] + self.fed(fed, 'sh')

    def fed(self, fed, lang):
        """The text on a shell's input: a heredoc, a here-string, an echo; other output is not in sight."""
        if fed is None:
            return []
        self.top.changed = True
        return self.nest(_Word(fed, fed), lang)

    def ps_word(self, words, line, fed):
        """pwsh / powershell -Command text, -EncodedCommand, a fed text."""   # ref-ok: a typed launcher
        k = 1
        while k < len(words) and words[k].val[:1] in ('-', '/'):
            o = words[k].val[1:].lower()
            if re.fullmatch(r'c|co\w*|commandwithargs|cwa', o):
                rest = words[k + 1:]
                if [w.val for w in rest] == ['-']:
                    break
                return self.nest(_Word('', ' '.join(w.val for w in rest)), 'ps')
            if re.fullmatch(r'e|ec|en\w*', o):
                try:
                    code = base64.b64decode(words[k + 1].val, validate=True).decode('utf-16-le')
                except (IndexError, ValueError):
                    raise _Lost from None
                return self.nest(_Word(code, code), 'ps')
            if re.fullmatch(r'f|fi\w*', o):
                return [line(words)]
            k += 2 if re.fullmatch(r'ep|ex\w*|w|wi\w*|v\w*|o|ou\w*|i|in\w*|wd|wo\w*|config\w*|settings\w*|cus\w*', o) else 1
        if k < len(words) and words[k].val != '-' and not re.search(r'(?i)\.ps1$', words[k].val):   # ref-ok: a script name
            return self.nest(_Word('', ' '.join(w.val for w in words[k:])), 'ps')
        return [line(words)] + self.fed(fed, 'ps')

    # -- PowerShell and cmd texts   ref-ok: the tool's commands
    def ps(self, text):
        """PowerShell text -> a line per command."""   # ref-ok: the PowerShell tool's commands
        _pay(len(text))
        text = re.sub(_HS_RX, lambda m: "'" + m[0][2:-2].strip('\r\n').replace("'", "''") + "'", text)
        text = re.sub(r"""(?s)`.|'[^']*(?:'|\Z)|"(?:[^"`]|`.)*(?:"|\Z)|<#.*?(?:#>|\Z)|(?<![^\s;{}()|&])#[^\n]*""", lambda m: ' ' if m[0][0] in '<#' else m[0], text)
        p = _ps_parse(text)
        if p is None:
            raise _Lost
        for name, _pos, rhs in p[1]:
            m = re.fullmatch(r'''\s*(?:'([^']*)'|"([^"$`]*)")\s*''', rhs)
            self.vars[name] = [m[1] if m[1] is not None else m[2]] if m and name not in self.vars else None
        out = []
        for c in p[0]:
            ws = []
            for kind, v, t, _pos in c:
                v = '$_' if kind == 'expr' and t[:1] in '({' or t[:2] in ('$(', '@(', '@{') else v
                v = v.replace('\\', '/')
                ws.append(_Word(v if _PLAIN.fullmatch(v) or kind != 'str' else '"' + v.replace('"', "'") + '"', v))
            self.add(out, self.command(ws))
        for m in re.finditer(r'(?<![\d&*=-])>>?\s*([^\s>&|;)}]+)', re.sub(r'''"[^"\s]*"|'[^'\s]*\'''', lambda m: m[0][1:-1], text)):
            out.append(': > ' + m[1].replace('\\', '/'))
        return out

    def cmd(self, text):
        """cmd.exe text -> a line per command."""
        _pay(len(text))
        out, items = [], None
        for part in re.findall(r'''(?:"[^"]*"|\^.|[^"&|\n^])+''', text):
            part = re.sub(r'\^(.)', r'\1', part).replace('\\', '/').strip(' \t()@')
            while m := re.match(r'''(?i)(?:for\s+(?:/\w+\s+)*(?:"[^"]*"\s+)?%%?(\w)\s+in\s*\(([^)]*)\)\s*do|if\s+(?:/i\s+)?(?:not\s+)?(?:(?:exist|errorlevel|defined)\s+(?:"[^"]*"|\S+)|(?:"[^"]*"|[^\s=]+)\s*(?:==|\s(?:equ|neq|lss|leq|gtr|geq)\s)\s*(?:"[^"]*"|\S+))|else|call|start(?:\s+"[^"]*")?(?:\s+/\w+)*)(?=[\s(]|$)\s*''', part):
                part = part[m.end():].lstrip(' \t(@')
                if m[1]:
                    items = (m[1], m[2].split())
                    for q in re.findall(r"'([^']*)'", m[2]):
                        self.add(out, self.text(q, 'cmd'))
            for v in items[1] if items and len(items[1]) <= ITEMS else [None]:
                _pay(len(part) + (part.count('%') * len(v) if v else 0))
                t = re.sub(r'%%?(?:~\w*)?' + items[0], lambda _m, v=v: v, part) if v else part
                ws = [_Word(x, x.strip('"')) for x in re.findall(r'''(?:"[^"]*"|[^\s"<>])+|\d?>>?(?:&\d)?|<''', t)]
                reds, k = [], 0
                while k < len(ws):
                    if re.fullmatch(r'\d?>>?', ws[k].raw) and k + 1 < len(ws):
                        reds.append(f'> {ws[k + 1].line()}')
                        del ws[k:k + 2]
                    else:
                        k += 1
                if ws or reds:
                    self.add(out, self.command(ws, reds))
        return out


def unwrap(text, ps=False, cwd='', more=False):
    """The plain lines of a command, without the characters no path, process or answer can hold (NUL, a lone surrogate); empty when it holds
    no wrapper or cannot be read. more: a second reading that knows coproc NAME while, empty when none stands here; it has its own work bound,
    so what the first reading gives is never lost to it."""
    text = text or ''
    wrapped, glued = WRAP.search(text) or _GATE.search(text), not ps and _GLUED.search(text)
    if not ('coproc' in text if more else wrapped or glued):
        return ''
    _left[0] = WORK
    r = _Reader((cwd or '').replace('\\', '/'))
    r.more = more
    try:
        out = r.ps(text) if ps else r.shell(text)
        out += r.late   # in the folder the call ends in
        for body in r.idle.values():
            out += ['cd "$_"', *body]
    except (_Lost, _Over, RecursionError):
        return ''
    if not r.used if more else not ps and not (r.changed or r.soft or glued) and not re.search(r'[-\d&=*}]>|>&|>\||<>', text):
        return ''
    if more or not wrapped:   # a newline inside a line stands in a quoted word: no command starts there
        out = [x.replace('\n', ' ') for x in out]
    out = out if any(re.match(rf'(?:{CD_WORDS})\b', x) for x in out) else list(dict.fromkeys(out))
    size = 0
    return re.sub('[\0\ud800-\udfff]', '', '\n'.join(x for x in out if (size := size + len(x) + 1) <= FLAT))
