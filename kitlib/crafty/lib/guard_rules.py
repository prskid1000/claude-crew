"""guard_rules.py: the guard's rule groups as _Guard mixins, moved from guard.py (it imports them back): file rules (edits,
deletes, git, msys, drive search), command rules (merges, open-file, push, live writes, heavy) and their command-word helpers.
Usage: imported by crafty.lib.guard only, once its helpers exist (never first: the import is circular). Exit codes: none (library).
Sections: L17-158 helpers · L161-843 file rules · L846-1641 command rules"""
import glob, itertools, os, re, time
import os.path as osp

from _kit import host, jsonio, params, paths, stops
from _kit.log import who, write_log
from crafty.lib.guard_shell import bash_words, py_code
from crafty.lib.guard import (   # the helpers guard.py defines above its import of this module
    C_ARG, CD_WORDS, DOC_EXT, GUI_EXE, K, QUOTED_RX, SEG_RX, _DOC_RX, _HD_RX, _HS_RX, _SHELL_C, _full, _git_out, _ieq, _is_kit_repo, _jp, _parent, _pool_size, _ps_const, _ps_param, _ps_parse,
    _git, _git_left, _ps_val, _quoted_strings, _rm, _rs, _s, _rel, _texts, _uniq, drive_path, git_common, is_rooted, kit_cmd, net_rx, ps_commands, resolve, split_command_segments,
    strip_data, strip_docs, under)


# ---- helpers: command words, rule modules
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


def run_matches(text, heads, items, tail, flags=0):
    """re.finditer of (head)(item)*(tail) as (start, tail match), for items one text fits in two ways (X="a": quoted or a bare word; a regex tries 2^n).
    Same options in the same order; a place that failed once fails again, so it is tried once. heads, items: patterns in order, each ending in blanks.
    An item with several ends (ssh -a b: which word is the host) comes in steps, {step: [(pattern, next step)]}; the tail follows step 0 only."""
    steps = items if isinstance(items, dict) else {0: [(i, 0) for i in items]}
    steps = {k: [(re.compile(i, flags), to) for i, to in reversed(v)] for k, v in steps.items()}
    heads, tail = [re.compile(h, flags) for h in heads], re.compile(tail, flags)
    failed, at = set(), 0
    for s in re.finditer('(?=' + '|'.join(h.pattern for h in heads) + ')', text, flags):
        if s.start() < at:
            continue   # inside the match before
        for m in filter(None, (h.match(text, s.start()) for h in heads)):
            todo, hit = [(m.end(), 0)], None
            while todo and not hit:
                p, k = todo.pop()
                if k is None:   # no longer run of items matched: the tail right here
                    hit = tail.match(text, p)
                elif (p, k) not in failed:
                    failed.add((p, k))
                    todo += ([] if k else [(p, None)]) + [(n.end(), to) for i, to in steps[k] if (n := i.match(text, p))]
            if hit:
                yield s.start(), hit
                at = hit.end()
                break


_FOR_LIST = re.compile(r'''(?:^|[;&|({\n]|\b(?:do|then|else)\b)[ \t]*for[ \t]+\w+[ \t]+in(?=[ \t])'''
                       r'''((?:\$\((?![^()`'"\\\n#]*\bcase[ \t][^()`'"\\\n#]*[ \t]in[ \t])[^()`'"\\\n#]*\)|\$(?!\()|[\w./:*?~{}@%+=^,!\[\] \t-]|\\\n){1,1500})(?=[;\n][ \t\n]*do(?=[ \t\n(]|$))''')
_THEN = re.compile(r'(?:^|[;&|\n)}])\s*(?:then|do)(?![\w-])')   # a condition runs only with its then / do


def for_names(text):
    """[(start, end)] of the plain words in each bash 'for x in ...' list: names, never commands; a $(...) between them runs, so it is left out.
    None after a # on the line, from the first heredoc's line on or beside another shell: there a \\ at the line end may join nothing."""
    out = []
    if hd := re.search(r'<(?:\\\n)*<', text):
        text = text[:text.rfind('\n', 0, hd.start()) + 1]
    if re.search(r'(?i)pwsh|powershell|\bcmd\b', text):   # ref-ok: typed shell launchers
        return out
    for m in _FOR_LIST.finditer(text):
        at, end = m.span(1)
        if '#' in text[text.rfind('\n', 0, at) + 1:at]:
            continue
        for c in re.finditer(r'\$\([^)]*\)', m[1]):
            out.append((at, m.start(1) + c.start()))
            at = m.start(1) + c.end()
        out.append((at, end))
    return out


def no_for_names(text):
    """text with those names out: what is left at a command position is a command."""
    for a, b in reversed(for_names(text)):
        text = f'{text[:a]} _ {text[b:]}'
    return text


_GIT_AT = [r'(?:^|[;&|(\n])\s*(?:\S*[\\/])?git(?:\.exe)?\s+'], [r'-C\s+"[^"]*"\s+', r'-C\s+\S+\s+']   # git and its -C / -c words; with re.I (-C|-c) would read each in two ways
_ENV_AT = [a + b for a in ('^', r'(?:[;&|({\n]|\$\()') for b in (r'\s*&\s*', r'\s*')], [r'\w+="[^"]*"\s+', r"\w+='[^']*'\s+", r'\w+=\S*\s+']   # a command's start and its X=... words


_TOK = re.compile(r'''(?s)(?:"(?:\\.|[^"\\])*"|'[^']*'|\\.|[^\s"'<>\\])+|>>?|<+|["'\\]''')   # shell words and redirect signs
_DOC = re.compile(r'''(?ms)^([^\n]*?)<<-?\s*(['"]?)(\w+)\2([^\n]*)\n(.*?)^\s*\3\s*$''')
_PS_DOC = re.compile(r'''(?ms)@(['"])[ \t]*\r?\n((?:(?!^\1@|@\1[ \t]*\r?$).)*)^\1@[ \t]*\|\s*(?:&[ \t]*)?(?:"(?:[^"\n]*[\\/])?(?:python[\d.]*|py|node)(?:\.exe)?"|'(?:[^'\n]*[\\/])?(?:python[\d.]*|py|node)(?:\.exe)?'|(?:[^\s;|&"']*[\\/])?(?:python[\d.]*|py|node)(?:\.exe)?)(?:[ \t]+(?:-[XW][ \t]+[\w:=]+|-[\w-][\w.:=-]*))*[ \t]*(?:-(?=[\s;|&)},]|$)|(?=[\r\n;|&)}#]|\d?>|\Z))''')
_MATH = re.compile(r'''("(?:\\.|[^"\\])*"|'[^']*'|\\(?:[ \t]#|.)|(?<![^\s;&|()])#[^\n]*)|\(\((?:[^()]|\([^()]*\))*\)\)|\[\[\s[^\n]*?\s\]\]''')   # a > in them compares; a quoted text (group 1) stays


def _runs_text(t):
    """True when a call prints a text and starts a shell or a script too: the text may run, so its > counts."""
    return bool(re.search(r'\b(?:printf|echo)\b', t) and re.search(r'(?:^|[\s;&|(])(?:(?:ba|z|da)?sh\b|\.\s|\./)', t))


def _code_writes(code):
    """The paths a Python or Node text writes to: written in the call, or a name bound to a text."""
    path = r'''(?:(?:\b\w+\.)?Path\(\s*)?(?:[rRfF]{0,2}(["'])(?P<p>[^"'\n]+)\1|(?<!\w)(?P<n>[A-Za-z_]\w*))\s*\)?'''
    out = []
    for m in (x for rx in (r'\bopen\(\s*' + path + r'''\s*,(?:[^()\n]*,)?\s*(?:mode\s*=\s*)?["'][rbt]*[wax+]''', path + r'''\.(?:write_(?:text|bytes)|open\(\s*["'][wax])''', r'\b(?:writeFile|appendFile|truncate)(?:Sync)?\(\s*' + path,
                           r'''(?:\b(?:shutil|os|fs)|\brequire\(\s*["'](?:node:)?fs["']\s*\))(?:\.promises)?\.(?:copy|copy2|copyfile|copyFile|copyFileSync|cp|cpSync|move|replace|rename|renameSync)\(''' r'[^,()\n]+,\s*(?:dst\s*=\s*)?' + path) for x in re.finditer(rx, code)):
        out += [m['p']] if m['p'] else [x[1] for x in re.findall(rf'''\b{m['n']}\s*=\s*(?:(?:\w+\.)?Path\(\s*)?[rR]?(["'])([^"'\n]+)\1''', code[:m.start()])[-1:]]
    return [x for x in out if is_rooted(x)] if re.search(r'\bchdir\(', code) else out


_WORD = r"""(?:"(?:[^"\\$`]|\\.)*"|'[^']*'|[^\s;&|"'<>$`(){}]+)"""
_KIT_TEXT = re.compile(rf"""(\b(?:bossy|kitbag|crafty)\.py["']?(?:[ \t]+{_WORD})*?[ \t]+(?:-(?:Text|Why|Reason|Notes|Body|Title)|todo[ \t]+(?:add|done)[ \t]+\S+[ \t]+\S+)[ \t]+)("(?:[^"\\$`]|\\.)*"|'[^']*')""")   # a kit verb's text operand


def text_out(text):
    """For the ! notes only (they refuse once), never for a block. A Bash call without the text it only stores (a kit verb's operand); whole when a command in it might run such text or a quote's place is in doubt."""
    if re.search(r"""\$\(|`|[<>]\(|<<|#|\$'""", text):
        return text
    at = {m.start() for m in re.finditer(r"""(?s)\\.|"(?:[^"\\]|\\.)*"|'[^']*'""", text)}   # where a quoted word starts: never at a closing quote
    t = _KIT_TEXT.sub(lambda m: m.group(1) + '""' if m.start(2) in at else m.group(0), text)
    parts = [re.sub(r'^\s*(?:for\s+\w+\s+in\b.*|(?:do|done)\b\s*)', '', p).strip() for p in re.split(r'[;&|\n]+', re.sub(r'\d*>&\d', '', t))]
    safe = r'(?:cd|echo|printf|cat|head|tail|wc|ls|mkdir)(?:\s|$)|(?:python3?|py)\s+(?:-X\s+utf8\s+)?[^\s-]\S*\.py(?:["\']?\s|["\']?$)'   # never runs a text it is given
    return t if all(re.match(safe, p) for p in parts if p) else text


def _rule_fn(mod, name):
    """A rule module's function, or None (not ported / not importable)."""
    try:
        return getattr(__import__(mod, fromlist=[name]), name, None)
    except ImportError:
        return None


# ---- file rules: edits, deletes, git, msys, drive search
class _FileRules:
    # ---- edits: file tools (live clone, task state, crash switch, write place, logins)
    def held_by_another(self, p):
        """The hint for a subagent's Write / Edit into the work folder or worktree of another board row, else ''. Its own rows: by its transcript."""
        aid, f = _s(self.in_.get('agent_id')), (resolve(p, self.here) or '').replace('\\', '/').lower()
        if not aid or not f:
            return ''
        rows = [r for x in glob.glob(osp.join(self.rt_full, 'work', 'board', '*.json')) if isinstance(r := jsonio.read_json(x), dict) and r.get('agent')]
        mine = {r['agent'] for r in rows if f'agent-{aid}' in _s(r.get('transcript'))}
        under = lambda d: f.startswith(_s(d).replace('\\', '/').rstrip('/').lower() + '/')
        held = lambda r: [osp.join(self.rt_full, 'work', 'agents', r['agent']), *(r.get('worktrees') if isinstance(r.get('worktrees'), list) else [])]
        if not mine or any(under(d) for r in rows if r['agent'] in mine for d in held(r)):
            return ''
        other = next((r['agent'] for r in rows if r['agent'] not in mine and any(under(d) for d in held(r) if d)), '')
        return f'kit guard: {p} is in the work folder or worktree of {other} (board row): write yours (crafty.py dir -Agent <id>), or ask it: bossy.py board msg (rule write-place)' if other else ''

    def check_edits(self):
        """Enforce write/edit guard rules for live kit files, tracked config files, and script checks."""
        ti, edits = self.ti, [self.ti.get('file_path'), self.ti.get('notebook_path')]
        edits_s = [_s(e) for e in edits]
        for e in edits_s:
            if e and not self.live_ok and self.live_file(e, self.here):
                self.raw = f'{self.tool} {e}'
                self.deny(self.live_why)
            if e and (why := self.rule_file_why(e, self.here)):
                self.raw = f'{self.tool} {e}'
                self.deny(f'kit guard: {e} {why}')
        # rule state-edit: task state (tasks/<id>.json) changes only through its verbs (2026-12-03: a waiver hand-dropped from a check)
        sd = re.escape(self.state_dir)
        task_rx = r'''(?i)(^|[\\/\s'"])''' + sd + r'''[\\/]tasks[\\/][^\\/\s'"]+\.json'''
        task_why = (f"kit guard: task state is written by its verbs, never by hand: a stale field: python -X utf8 {K.replace(chr(92), '/')}/devtools.py "
                    'cases clear <task> <id|-> --field <f> (--undo restores); a row: cases drop <task> <id>; results: cases result / add --replace (rule state-edit)')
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
        # rule state-edit: a board row is written by the board verbs (N519)
        if self.in_.get('agent_id') and self.tool.lower() in ('edit', 'write', 'multiedit', 'notebookedit') \
                and (e := next((x for x in edits_s if x and re.search(rf'(?i){re.escape(self.rt_leaf)}[\\/]work[\\/]board[\\/][^\\/]+\.json$', x)), '')):
            self.raw = f'{self.tool} {e}'
            self.deny('kit guard: a board row is written by its verbs: bossy.py board join | beat | leave (rule state-edit)')
        if self.tool.lower() in ('edit', 'write', 'multiedit', 'notebookedit'):
            for e in filter(None, edits_s):
                if why := self.held_by_another(e):
                    self.hint(why)
        # rule state-edit too: a decision record and the decisions log are a person's word; decide check reads them (kit review 2026-12-30: a yes could be written by hand)
        dec_rx = r'(?:work[\\/]decisions[\\/][^\\/\s\'"|;&]*\.json|' + sd + r'[\\/](?:decisions\.jsonl|standing-rules\.json))\b'
        dec_why = ("kit guard: a decision record is written by its verbs, never by hand: the main session runs bossy.py decide record | answer | withdraw | rules; "
                   'an agent asks: bossy.py decide ask (rule state-edit)')
        if self.tool.lower() in ('edit', 'write', 'multiedit', 'notebookedit') and (e := next((x for x in edits_s if x and re.search(rf'(?i)(?:^|[\\/]){dec_rx}$', x)), '')):
            self.raw = f'{self.tool} {e}'
            self.deny(dec_why)
        dec_dir = r'work[\\/]decisions(?=[\\/]|[\'"\s|;&]|$)'
        if re.search(rf'(?i){dec_rx}|{dec_dir}', self.cmd):
            inside = False
            for seg in split_command_segments(strip_docs(self.cmd), self.tn):
                if re.match(r'\s*\(?\s*(?:cd|pushd|Set-Location)\s', seg, re.I):
                    inside = bool(re.search(rf"""(?i){dec_dir}[\\/]?['"]?\s*$""", seg))
                    continue
                if re.match(r'\s*(?:popd|Pop-Location)\b', seg, re.I):
                    inside = False
                bare = re.sub(r"""'[^']*'|"[^"]*["]""", lambda q: "''" if re.search(r'[\s(]', q[0]) else q[0], seg)   # a > in a quoted program writes nothing
                writes = r'(?:cp|mv|install|ln|rm|Copy-Item|Move-Item|Remove-Item)\b'
                if re.search(rf"""(?i)^\s*(?:rm|Remove-Item)\b.*{dec_dir}|^\s*{writes}.*\s['"]?[^\s'"]*{dec_dir}[^\s'"]*['"]?\s*$|\bof=['"]?\S*{dec_dir}|^\s*(?:cp|mv|install|ln)\b.*\s(?:-t|--target-directory)[=\s]*['"]?[^\s'"]*{dec_dir}|^\s*(?:curl|wget|jq|sort|Copy-Item|Move-Item)\b.*\s(?:-o|-O|--output|-Destination)[=\s]*['"]?[^\s'"]*{dec_dir}""", seg, re.S) \
                        or inside and re.search(rf"""(?i)(?<![<\d&])>>?\s*['"]?(?![&/~]|[a-z]:|\$)[\w.-]|\btee\b|^\s*{writes}|^\s*(?:sed|perl)\s+(?:-\w+\s+)*-\w*i""", bare):
                    self.raw = self.cmd
                    self.deny(dec_why)
                if re.search(rf"""(?i)(?:>>?|\btee\b(?:\s+-a)?|\b(?:Set-Content|Out-File|Add-Content)\b)\s*(?:-\w+\s+)*['"]?[^\s'"|;&<>]*{dec_rx}|^\s*(?:cp|mv|Copy-Item|Move-Item)\b.*{dec_rx}['"]?\s*$|^\s*(?:sed\s+(?:-\w+\s+)*-i|perl\s+-\w*i).*{dec_rx}""", seg, re.S):
                    self.raw = self.cmd
                    self.deny(dec_why)
            if re.search(rf"""(?is)\bopen\(\s*r?f?['"][^'"]*{dec_rx}['"]\s*,\s*['"][wa]|{dec_rx}['"]\s*\)?\s*\.write_(?:text|bytes)\(""", self.cmd):
                self.raw = self.cmd
                self.deny(dec_why)
        # the crash switch: the owner's; a commit or search is no write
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
        # rule private-file: an edit shows and needs the text; a file that is not there yet is free
        from crafty import guard_client
        for e in edits_s:
            if e and not guard_client.private_reader(self.in_) and osp.exists(f := guard_client._at(e, self.here)) and (tier := guard_client.private_tier(f)):
                self.raw = f'{self.tool} {e}'
                self.deny(guard_client.private_why(e, tier))
        # shared temp body / desc files got swapped between agents
        tmp_rx = (r'''(?i)(?:^|[\s'"=<>(,@])(?:''' + '|'.join([re.escape(x) for x in self.tmp_roots] + [r'\$env:(?:TEMP|TMP)', '%(?:TEMP|TMP)%', r'\$\{?TMPDIR\}?'])
                  + r''')[\\/](?P<f>[^\s'"\\/;|&)]*(?:body|desc|comment|summary|message|msg)[^\s'"\\/;|&)]*)(?=$|[\s'";|&)])''')
        hits = [m.group('f') for m in (re.search(tmp_rx, x) for x in [f' {e}' for e in edits_s if e] + ([self.cmd] if self.cmd else [])) if m]
        if hits:
            self.hint(f'kit guard: {hits[0]} is in the shared temp root (other agents use the same names): {self.place_fix}')
        login, script_edit = _rule_fn('crafty.lib.guard_localenv', 'login_literal'), _rule_fn('crafty.lib.guard_basetools', 'script_edit')
        text = f"{_s(ti.get('content'))} {_s(ti.get('new_string'))} {new_s}"
        for e in edits_s:
            if not e:
                continue
            pw = login(e, text) if login else None
            if pw:
                self.raw = f'{self.tool} {e}'
                self.deny(pw)
            if script_edit and (pw := script_edit(e, ti)):
                self.hint(pw)
        # a shell write (heredoc, echo redirect, tee, Set-/Add-Content, Out-File) gets the same check (2026-11-24: a heredoc slipped past)
        if login:
            for m in re.finditer(r'''(?i)(?:>>?|\btee(?:\s+-a)?|\b(?:Set-Content|Add-Content|Out-File)\b(?:\s+-(?:Path|FilePath|LiteralPath))?)\s*["']?([^\s"'`;|&<>()]+)''', self.cmd):
                pth = m.group(1)
                if self.here and not is_rooted(pth):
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
        out, cut = [], time.time() - params.num('guard.activeWorkHours') * 3600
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
        runs = _runs_text(t)   # a > in quotes writes nothing, but in a printed text that may run
        def q(m):
            v = (m.group(1) or '') + (m.group(2) or '')
            if re.match(r'^\s*([A-Za-z]:[\\/]|[\\/~$]|\.{1,2}[\\/])', v, re.I) or re.search(r'\brmtree\b|Directory\]::Delete|Remove-Item|rimraf', v, re.I):
                printed = runs and re.search(r'\b(?:printf|echo)\b[^;|&\n]*$', m.string[:m.start()])
                return ' ' + re.sub(r'[;|&\r\n]' if printed else r'[;|&<>\r\n]', ' ', v) + ' '
            return '""'
        t = re.sub(r'''"((?:[^"\\]|\\.)*)"|'([^']*)\'''', q, strip_docs(t))
        return [x for x in re.split(r'\r?\n|;|&&|\|\||\|', t) if x.strip()]

    def check_in_place(self):
        """An agent's sed -i / perl -i in a main checkout or the live kit: the command word only; a glob or a piped list counts as its folder."""
        base = old = self.here
        words, now = [], ''
        for seg in split_command_segments(strip_docs(self.raw), self.tn) if self.in_.get('agent_id') else []:
            m = re.match(r'\s*(?:(?:then|do|else|elif|if|while|until|!|\{|command|sudo|nohup|time|exec|env|xargs(?:\s+-\S+(?:\s+(?:\d+|\{\}))?)*|\w+=\S*)\s+)*', seg)
            was, now = now, seg[m.end():]
            before, words = words, [re.sub('["\']', '', x) for x in re.findall(r"""(?:"(?:\\.|[^"\\])*"|'[^']*'|[^\s"'])+""", seg[m.end():], re.S)]
            if len(words) > 1 and re.match(rf'^({CD_WORDS})$', words[0], re.I):
                to = next((x for x in words[1:] if x == '-' or not x.startswith('-')), words[1])
                base, old = old if to == '-' else self.full_of(to, base), base
            if not (words and re.match(r'(?i)^\\?(?:.*[\\/])?(?:sed|perl)(?:\.exe)?$', words[0]) and re.search(
                    r'\s(?:-(?:(?![IMmdDef])[A-Za-z0-9])*i|--in-place)', re.sub(QUOTED_RX, '""', seg[m.end():]))):
                continue
            code = [y for x, y in zip(words, words[1:]) if re.match(r'-\w*[ef]$|--(expression|file)$', x)] or [x for x in words[1:] if re.match(r'-[A-Za-z0-9]*?[ef].|--(expression|file)=', x)] or[x for x in words[1:] if x and not x.startswith('-')][:1]
            names = [x for x in words[1:] if x and x not in code and x != '{}' and not x.startswith('-')]
            # the names come from the command before: its full paths, else this folder; a $ quoted or escaped is no variable, git's argument no folder
            if 'xargs' in m[0] and not any('{}' in x and x != '{}' for x in names) and (before[:1] == ['git'] and '-C' not in before or not re.search(r'(?<!\\)\$[\w{(]', re.sub(r'''"(?:\\.|[^"\\])*"|'[^']*\'''', lambda q: q[0] if q[0][0] == '"' else '', was))):
                names += [x + '/*' for x in before if re.match('[A-Za-z]:', drive_path(x)) or (is_rooted(x) and osp.exists(x))] or ['*']
            for x in names:
                at = re.split(r'[*?\[]|(?<!\$)\{', x)[0]
                f = _jp(osp.dirname(at) or '.', '_') if at != x else x
                if at != x or osp.isfile(self.full_of(x, base) or ''):
                    if why := self.main_checkout_why(f, base) or (at != x and not self.live_ok and self.live_file(f, base) and self.live_why):
                        self.deny(f'kit guard: {x} {why} (rule write-place)')

    def write_targets(self):
        """Each file a Bash command of the text writes: (how, the word, its folder); how: to (a redirect, tee), copy, over (an existing file), code (inline Python or Node), tree (a patch)."""
        docs = []

        def opener(m):   # a heredoc's body goes, the rest of its first line stays
            if re.search(r'(?:^|[\s/\\])(?:(?:ba|z|da)?sh|pwsh|powershell)(?:\.exe)?(?=\s|$)', re.split(r'[;&|]', m[1])[-1], re.I):   # ref-ok: a shell's name
                return m[0]
            docs.append(m[5])
            return f'{m[1]} <<kitdoc{len(docs) - 1} {m[4]}'
        for m in _PS_DOC.finditer(self.raw) if self.tn != 'Bash' else ():   # a here-string piped into Python or Node is its program
            yield from (('code', x, self.here) for x in _code_writes(m[2]))
        for w, _, base, seg in self.shell_commands(_MATH.sub(lambda m: re.sub(r'[()[\]>]', ' ', m[1]) if (m[1] or '')[:1] == '#' else m[1] or '0', _DOC.sub(opener, self.raw)) if self.tn == 'Bash' else None):
            if self.tn != 'Bash' and not (w and re.search(r'(?i)(?:^|[\\/])(?:git|python[\d.]*|py|node|curl|wget|patch)(?:\.exe)?$', w[0])):
                continue   # check_live_writes reads the cmdlets
            raw = _TOK.findall(seg)
            for op, to in zip(raw, raw[1:]):
                if re.fullmatch(r'\d*>>?', op) and to[0] not in '<>' and w[:1] != ['[[']:
                    yield 'to', ''.join(bash_words(to)) if self.tn == 'Bash' else re.sub('["\']', '', to), base
            if not w:
                continue
            leaf, a = re.sub(r'(?i)^.*[\\/]|\.exe$', '', w[0]).lower(), w[1:]
            if re.fullmatch(r'python[\d.]*|py|node', leaf):
                yield from (('code', x, base) for n in re.findall(r'<<kitdoc(\d+)', seg) for x in _code_writes(docs[int(n)]))
            if leaf in ('cp', 'mv', 'install', 'ln'):   # -tDIR, -vt DIR
                a = [y for x in a for y in (re.sub(r'^-([abdfHilLnpPrRsuvxZ]*)t(.*)$', r'-\1\n-t\n\2', x).strip('\n').split('\n') if x[:2] != '--' else [x]) if y != '-']
            if leaf == 'tee':
                yield from (('to', x, base) for x in a if x[:1] != '-')
            elif leaf in ('cp', 'mv', 'install', 'ln') and not {'-d', '--directory', '--help'} & set(a if leaf == 'install' else ()):
                took = {k + 1 for k, x in enumerate(a) if x in ('-t', '--target-directory', '-S', '--suffix', *(('-m', '-o', '-g', '--mode', '--owner', '--group') if leaf == 'install' else ()))}
                names = [x for k, x in enumerate(a) if x[:1] != '-' and k not in took]
                into = next((a[k] for k in took if k < len(a) and a[k - 1] in ('-t', '--target-directory')), None) or next((x.split('=', 1)[1] for x in a if x.startswith('--target-directory=')), None)
                if into is None and names:
                    into = names.pop() if len(names) > 1 else '.' if leaf == 'ln' else None
                    if into and into != '.' and not into.endswith('/') and not osp.isdir(self.full_of(into, base) or ''):
                        yield 'copy', into, base
                        continue
                if into:
                    yield from (('copy', f"{into.rstrip('/')}/{osp.basename(x)}", base) for x in names)
            elif leaf == 'dd':
                yield from (('over', x[3:], base) for x in a if x.startswith('of='))
            elif leaf == 'truncate':
                yield from (('over', x, base) for k, x in enumerate(a) if x[:1] != '-' and (not k or a[k - 1] not in ('-s', '--size', '-r', '--reference')))
            elif leaf in ('curl', 'wget', 'sort'):
                for k, x in enumerate(a):
                    if m := re.match(r'(?:--output(?:-document)?=|-' + {'curl': '[aBfgGiIjJkLnNpqsSvZ#0-6]*o', 'wget': '[bcdFHmNqrSvx]*O', 'sort': '[bcCdfghiMmnRrsuVz]*o'}[leaf] + r'|--output(?:-document)?$)(.*)', x) if x[:2] != '--' or x.startswith('--output') else None:
                        yield 'over', m[1] or (a[k + 1] if k + 1 < len(a) else '-'), base
            elif leaf == 'patch' and not {'--dry-run', '--help', '--version'} & set(a):
                took = {k + 1 for k, x in enumerate(a) if x in ('-d', '--directory', '-i', '--input', '-o', '--output', '-p', '--strip', '-r', '-F', '-B', '-z', '-D', '-V', '-Y')}
                to = next((a[k] for k in took if k < len(a) and a[k - 1] in ('-d', '--directory')), None) or next((m[1] for x in a if (m := re.match(r'(?:--directory=|-d)(.+)', x))), None)
                base = self.full_of(to, base) if to else base
                out = next((a[k] for k in took if k < len(a) and a[k - 1] in ('-o', '--output')), None) or next((x for k, x in enumerate(a) if x[:1] != '-' and k not in took), None)
                yield ('over', out, base) if out else ('tree', '_', base)
            elif leaf == 'git' and 'apply' in a and not {'--check', '--stat', '--numstat', '--summary', '--cached', '-h'} & set(a[a.index('apply'):]):
                pre = a[:a.index('apply')]
                if all(x[:1] == '-' or k and pre[k - 1] in ('-C', '-c') for k, x in enumerate(pre)):
                    for k, x in enumerate(pre):
                        base = self.full_of(pre[k + 1], base) if x == '-C' and k + 1 < len(pre) else base
                    yield 'tree', '_', base
            elif re.fullmatch(r'python[\d.]*|py', leaf) and (code := py_code(bash_words(seg))):
                yield from (('code', x, base) for x in _code_writes(code))
            elif leaf == 'node' and re.search(r'\s(?:-e|--eval|-p|--print)\s', seg):
                yield from (('code', x, base) for x in _code_writes(seg))

    def check_writes(self):
        """A Bash command that writes over a live kit file, a file that holds the rules, or a file of a shared main checkout (its text may be another's, uncommitted)."""
        for how, x, base in list(self.write_targets()):
            for p in self.filled(x) or [x]:
                if not self.live_ok and self.live_file(p, base):
                    self.deny(self.live_why)
                if why := self.rule_file_why(p, base):
                    self.deny(f'kit guard: {p} {why}')
                f = self.full_of(p, base)
                if f and (why := self.main_checkout_why(p, base)) and (how == 'tree' or osp.isfile(f) and _git('-C', osp.dirname(f), 'check-ignore', '-q', '--', f).code == 1):
                    self.deny(f"kit guard: {'this patch' if how == 'tree' else p} {why} (rule write-place)")
                if how in ('to', 'copy') and (why := self.write_place_why(p, base, bare=how == 'copy' and not re.search(r'[\\/.]', p))):
                    self.deny(f'kit guard: {p} {why}: {self.place_fix}')

    def wiped(self, w, seg):
        """The folder words a command deletes with all they hold; [] for any other command."""
        while w and re.match(r'(?i)(?:.*[\\/])?(?:npx|bunx|pnpx)(?:\.cmd)?$|-', w[0]):
            w = w[1:]
        if w and self.tn != 'Bash' and re.match(r'(?i)(?:foreach(?:-object)?|%)(?:$|\{)', w[0]) and '{' in ' '.join(w):   # its block, run on each name
            w = ' '.join(w).split('{', 1)[1].rstrip('} ').split()
        leaf = re.sub(r'(?i)^.*[\\/]|\.(exe|cmd)$', '', w[0]).lower() if w else ''
        if leaf in ('python', 'python3', 'py', 'node'):
            seg += self.raw if '<<' in seg else ''   # a program typed as a heredoc
            return [x[1] for x in re.findall(r"""\b(?:rmtree|rmSync|rimraf)\(\s*(?:\w+\.)?(?:Path\(\s*)?[rR]?\\?(["'])(.+?)\\?\1""", seg)] + [
                y for n in re.findall(r'\b(?:rmtree|rmSync|rimraf)\(\s*(\w+)\s*[,)]', seg) for _, y in re.findall(rf"""\b{n}\s*=\s*(?:\w+\.)?(?:Path\(\s*)?[rR]?\\?(["'])(.+?)\\?\1""", seg)]
        if leaf == 'find':
            at = next((i for i, x in enumerate(w) if i and re.match(r'-(?![LHP]$|O\d$)|!', x)), len(w))
            tests = re.sub(r'\s(?:!|-not)\s+-\w+\s+\S+', '', ' ' + ' '.join(w[at:]))   # all but some: still nearly all
            narrow = re.search(r'\s-(?:i?name|i?path|i?wholename|i?regex|[acm]min|[acm]time|newer\w*|size|empty|user|perm|links|inum|samefile|lname)\b|\s-type\s+[lpsbc]\b', tests) or re.search(r'\s-maxdepth\b', tests) and (
                re.search(r'\s-type\s+f\b', tests) or not re.search(r'\s-(?:exec|execdir|ok)\s+(?:\S*/)?rm\s+(?:-\S+\s+)*-(?:-r|\w*[rR])', tests))   # rm -r takes what is below too
            return [] if narrow or not re.search(r'\s-delete\b|\s-(?:exec|execdir|ok)\s+(?:\S*/)?rm\s', tests) else [x for x in w[1:at] if x[:1] != '-'] or ['.']
        if leaf not in ('rm', 'remove-item', 'ri', 'del', 'erase', 'rd', 'rmdir', 'rimraf'):
            return []
        ps, cut = leaf in ('remove-item', 'ri') or self.tn != 'Bash', w.index('--') if '--' in w else len(w)
        opts = [x for x in w[1:cut] if re.match(r'-.|//?[sqf]$', x, re.I)]
        if leaf != 'rimraf' and not any(re.match(r'(?i)//?s$' if x[0] == '/' else r'(?i)-r(?:e\w*)?(?::\$?true)?$' if ps else r'-(?!-)\w*[rR]|--r', x) for x in opts) \
                or ps and any(re.match(r'(?i)-(?:i|fi)\w*$', x) for x in opts):   # -Include, -Filter: some files only
            return []
        got = [y for x in w[1:cut] if x not in opts for y in (x.split(',') if ps else [x]) if y] + w[cut + 1:]
        return got or ['|']   # its names come from the command before

    def piped(self, w):
        """The folder words a listing hands to the delete after it; [] when it names some files only, or is no listing."""
        leaf = re.sub(r'(?i)^.*[\\/]|\.exe$', '', w[0]).lower() if w else ''
        if leaf == 'find':
            return self.wiped([*w, '-exec', 'rm', '-r', '{}'], '')
        if leaf not in ('ls', 'dir', 'gci', 'get-childitem', 'gi', 'get-item', 'echo', 'printf') or any(re.match(r'(?i)-(?:i|fi)\w*$', x) for x in w[1:] if self.tn != 'Bash'):
            return []
        w = [x for i, x in enumerate(w) if self.tn == 'Bash' or not (i and re.match(r'(?i)-(?:exc\w*|ea|errora\w*|depth)$', w[i - 1]))]   # an option's value is no folder
        return [x for x in w[1:] if x[:1] != '-'] or ([] if leaf in ('echo', 'printf') else ['.'])

    def passes_on(self, w, seg):
        """A filter that hands on nearly all it reads: sort, uniq, grep -v, Where-Object -ne, Select-Object -ExpandProperty."""
        names = [x for x in w[1:] if x[:1] != '-']
        if self.tn == 'Bash':
            return bool(w) and (w[0] in ('sort', 'uniq', 'tac') and not names or w[0] in ('grep', 'egrep') and len(names) < 2 and any(re.match(r'-\w*v|--invert', x) for x in w[1:]))
        return bool(w) and bool(re.match(r'(?i)(?:where(?:-object)?|\?)$', w[0]) and re.search(r'(?i)\s-(?:ne|not\w+)\s', seg) and not re.search(r'(?i)\s-(?:and|c?eq|c?like|c?match|in|lt|le|gt|ge)\s', seg)
                                or re.match(r'(?i)select(?:-object)?$', w[0]) and re.search(r'(?i)\s-exp\w*\s', seg) and not re.search(r'(?i)\s-(?:first|last|skip|index)\w*\s', seg))

    def filled(self, word):
        """What a word can be, its variables filled in: the call's own text for them, else the environment's, else nothing, since each call is a new shell. [] = not known here."""
        text, out = f'{self.typed or ""}\n{self.raw}', [word]
        for v in dict.fromkeys(re.findall(r'\$(?:env:)?\w+|\$\{\w+\}', word, re.I)):
            n = re.sub(r'(?i)^\$(?:env:)?|[{}$]', '', v)
            sets = re.findall(rf"""(?<![\w$-]){n}=("[^"]*"|'[^']*'|[^\s;&|"']*)""" if self.tn == 'Bash' else rf"""(?i)\$(?:env:)?{n}\s*=\s*("[^"]*"|'[^']*'|[^\s;|]+)""", text)
            if re.match(r'\d|_$', n) or re.search(r'(?:^|[\s;&|])(?:source|\.|eval)\s', text) or any(re.search(r'[$`(]', x) for x in sets):
                return []
            if not sets and re.search(rf'(?<![\w$])(?<!\$\{{){n}\b' if self.tn == 'Bash' else rf'(?i)\${n}\s*(?:\bin\b|[,)])', text):   # read, for, a parameter
                return []
            vals = [x.strip('"\'') for x in sets] or [self.uh if n == 'HOME' else os.environ.get(n) or (self.tmp_roots[-1] if n == 'TMPDIR' and self.tmp_roots else '')]
            out = [re.sub(re.escape(v) + ('' if v[-1] == '}' else r'(?!\w)'), lambda _: y, x) for x in out for y in dict.fromkeys(vals)][:16]
        return [x for x in out if not re.search(r'[$`]', x)]

    def check_wipe(self):
        """Deny a recursive delete that takes a drive, the home folder, the workspace, a checkout or the worktrees' folder with it, and one of the runtime's work/
        while runs are in progress; `X/*` and `X/.` are X, {a,b} is each of them, "$X/" with no value is /. A folder inside a checkout passes, a scratch repo too."""
        if not re.search(r'(?i)\b(?:rm|remove-item|ri|del|erase|rd|rmdir|rimraf|rmtree|rmsync)\b|\]::delete\b|\s-delete\b', self.raw):
            return
        from crafty.lib.guard_localenv import _glob_form
        kept = [_full(x) for x in [self.ws_root, self.live, self.kit_root, self.conf.org_dir, self.uh, self.uh + '/.claude', *self.main_roots, *self.wt_roots] if x]
        spare = [self.rt_full, *self.tmp_roots]   # clones there are scratch

        def checkout(f):
            return osp.exists(_jp(f, '.git')) and any(under(f, r) for r in kept) and not any(under(f, r) for r in spare)

        before = []
        for w, pre, base, seg in self.shell_commands():
            if mark := re.search(r'''\bxargs\b.*?\s-I\s*["']?([^\s"'{]+)''', pre):
                w = [x.replace(mark[1], '{}') for x in w]
            words, last, before = self.wiped(w, seg), before, before if self.passes_on(w, seg) else w
            if words and re.fullmatch(r'\||\{\}|\$_(?:\.FullName)?', words[0], re.I):
                words = self.piped(last) if 'xargs' in pre or self.tn != 'Bash' else []
            if last and '$true' in seg.lower() and re.search(r'(?i)directory\]::delete$', last[-1]):
                words = [w[0].split(',')[0]]
            for word in words:
                for x in (y for v in self.filled(word) for y in _glob_form(v)):
                    p = re.sub(r'(?:(?:^|(?<=[\\/]))(?:\.?\*+|\.\?\*|\.)[\\/]*)+$', '', x) or ('.' if x else '')
                    p = re.sub(r'^~(?=[\\/]|$)', lambda _: self.uh, p)
                    at = _full('/') if re.fullmatch(r'[\\/]+', p) else resolve(p, base, None)
                    for f in itertools.islice(glob.iglob(at), 200) if at and re.search(r'[*?]', at) else [at] if at else []:
                        f = f.rstrip('\\/') or f
                        f = f + os.sep if f[-1:] == ':' else f
                        rel = re.split(r'[\\/]', _rel(self.rt_full, f) or '..')
                        if rel[0] != '..' and (rel == ['.'] or rel[0] == 'work' and (len(rel) < 3 or len(rel) == 3 and rel[1] == 'agents' and re.match(r'\w{0,2}[*?]', osp.basename(at)))) and os.environ.get('KIT_ALLOW_RUNTIME_DELETE') != '1' and (act := self.active_work()):
                            self.deny(f"The runtime's work/ holds runs in progress ({', '.join(act)} written < {params.num('guard.activeWorkHours'):g} h ago): do not delete {word}. "
                                      'Your own folder (work/agents/<id>), cache/ and logs/ may go; bossy.py cleanup prunes old work; a wipe is for the lead (coordinator).')
                        if osp.dirname(f) == f or any(under(k, f) for k in kept) or checkout(f) or osp.basename(f) == '.git' and checkout(osp.dirname(f)):
                            why = f' ({word}: its variable has no value in this call)' if '$' in word and x != word and not re.sub(r'\$(?:env:)?\w+|\$\{\w+\}|[\\/.*]', '', word) and not re.sub(r'[\\/.*]', '', x) else ''
                            self.deny(f'kit guard: this deletes {f} with all it holds{why}, with no way back. What works: name the folder inside it (node_modules, a build folder, your work folder), '
                                      f"write \"${{X:?}}/\" for a variable; a worktree: {kit_cmd('dev')} wt remove. A whole repo or root is the owner's to delete, in their own terminal (rule wipe).")

    def check_deletes(self):
        """Deny destructive deletes against kit dirs, dependency stores, DB dirs, or protected files."""
        self.check_in_place()
        self.check_writes()
        self.check_wipe()
        raw, end = self.raw, r'''['"]?(\s|;|\||\)|$)'''
        cd_rx = rf'^\s*({CD_WORDS})\s+(?P<to>.*?)\s*$'
        seg_base = self.here
        if os.environ.get('KIT_ALLOW_RUNTIME_DELETE') != '1':
            del_word = r'(Remove-Item|(^|[\s;|&(`])(rm|rmdir|rd|del|ri|erase)(\s|$)|rimraf|shutil\.rmtree|Directory\]::Delete)'   # a command word only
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
                        self.deny(f"The runtime's work/ holds runs in progress ({', '.join(act)} written < {params.num('guard.activeWorkHours'):g} h ago): do not delete it. cache/ and logs/ may go; "
                                  'bossy.py cleanup prunes old work; a wipe is for the lead (coordinator).')
        seg_base = self.here
        for seg in self.delete_segments(raw):
            m = re.match(cd_rx, seg, re.I)
            if m:
                seg_base = self.full_of(m.group('to').strip('\'"'), seg_base)
                continue
            # only written paths; reads pass
            wrote = [] if self.tn == 'Bash' and not _runs_text(raw) else [x.group('t') for x in re.finditer(r'(?<![\d&>])>{1,2}(?!&)\s*(?P<t>(?:\$\{|[^\s{])+(?!\S)|[^\s{]*\{[^\s{}]*\}[^\s{}]*[./\\][^\s{}]*(?!\S))', seg)]   # 0{print $1}: awk code, no path
            redir = set(wrote)   # a redirect's or tee's target is a file, bare word or not (2026-12-05: `> summary` left a stray at the runtime root)
            if self.tn != 'Bash' and re.search(r'(^|[\s(`])(cp|mv|Copy-Item|Move-Item)\s', seg, re.I):
                wrote.append(re.split(r'\s+', seg.rstrip())[-1])
            m = re.search(r'(^|[\s(`])(?P<v>mkdir|md|New-Item|ni|touch|tee|Out-File|Set-Content|Add-Content)\s+(?P<a>.*)$', seg, re.I)
            if m and not (self.tn == 'Bash' and m.group('v').lower() == 'tee'):   # check_writes read it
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
        if any(run_matches(raw, *_GIT_AT, r'worktree\s+remove\b', re.I | re.M)):
            self.deny(f'kit guard: use python -X utf8 {dev} wt remove -Dir <worktree>: it unlinks shared folders first, prunes and deletes the branch once nothing is lost '
                      '(a bare git worktree remove leaves junctions behind)')
        # disk writes (owner 2026-12-01, rule-minimal): agents work in permanent pool slots
        lease = f'python -X utf8 {dev} wt lease -Repo <repo> -Branch <branch> -Agent <your id> (a permanent pool slot, reset in place)'
        if any(run_matches(raw, *_GIT_AT, r'worktree\s+add\b(?![^;&|\n]*--detach)', re.I | re.M)):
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
        if re.search(r'(?m)(^|[;&|(\n])\s*(\S*[\\/])?git(\.exe)?\s+(-C\s+\S+\s+)*fetch\b[^;&|\n]*\b(merge-requests|pull)/\d+/head:(?!refs/remotes/)\S', raw, re.I) or \
                (self.hc_exe and re.search(r'(?m)(^|[;&|(\n])\s*(\S*[\\/])?(' + self.hc_exe + r')(\.exe)?\s+(' + self.hc_noun + r')\s+checkout\b', raw, re.I)):
            self.deny('kit guard: that makes a local branch from an MR, which outlives you: git fetch origin merge-requests/<n>/head (GitHub: pull/<n>/head), '
                      'then read FETCH_HEAD (git diff origin/<target>...FETCH_HEAD); to change it: crafty.py wt new')
        if self.git_stash(raw, self.tn):
            self.deny('git stash is shared across worktrees (another agent can pop it): make a WIP commit (crafty.py wt commit -Message "wip: ...")')
        # hand-made task branches skip the prior-work gate of wt lease / new
        from _kit import tracker
        trx = net_rx(tracker.task_tag_rx())
        m = trx and re.search(r'(?m)(^|[;&|(\n])\s*(\S*[\\/])?git(\.exe)?\s+(-C\s+\S+\s+)*(checkout\s+(-\S+\s+)*-[bB]|switch\s+(-\S+\s+)*-[cC]|'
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
        return bool(re.search(r'(?m)(^|[;&|({`\n]|\$\()\s*(\w+=\S*\s+)*(\S*[\\/])?git(\.exe)?\s+((-C|--git-dir|--work-tree|--namespace)\s+((?!-\S)\S+\s+)?|(?!(-C|--git-dir|--work-tree|--namespace)\s)-\S+\s+)*stash\b(?!\s+(list|show)\b)', t, re.I))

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
                for im in re.finditer(C_ARG, rest):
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
        root_rx = r'^(/+(\./*)*\*?|/+(mnt/|cygdrive/)?[a-zA-Z]/*(\./*)*\*?|[a-zA-Z]:[\\/]*|[a-zA-Z]:[\\/]+[^\\/]*[*?][^\\/]*|\\+)$'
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
            if re.match(rf'^({CD_WORDS})$', leaf, re.I):
                ws = [x.strip('\'"') for x in re.findall(wrx, rest)]
                ws = [x for x in ws if not x.startswith('-') and not (tool.lower() == 'cmd' and re.match(r'^/\w$', x))]
                at_root = bool(re.match(root_rx, ws[0] if ws else '', re.I))
                continue
            if re.match(r'^((ba|z|da)?sh|pwsh|powershell)$', leaf):   # ref-ok: typed shell launchers
                it = 'PowerShell' if re.match('^(pwsh|powershell)', leaf) else 'Bash'   # ref-ok: typed shell launchers
                for im in re.finditer(C_ARG, rest):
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


# ---- command rules: merges, open-file, push, live writes, heavy
class _CommandRules:
    # ---- merges: REST merges, MR create / merge need a task
    def check_merges(self):
        """Enforce MR-only / holdMerge rules and prevent unauthorized agent merges."""
        raw, cmd = self.raw, self.cmd
        from crafty.lib import process_gates
        held = process_gates.mr_only()
        live = process_gates.any_live()

        def cwd_at(text, at):   # the last cd before a command, else the hook's cwd
            gd = self.here
            for cm in re.finditer(rf'''\b(?:{CD_WORDS})\s+(?:-(?:Literal)?Path\s+)?(?:"([^"]+)"|'([^']+)'|([^\s;|&]+))''', text[:at]):
                cx = drive_path((cm.group(1) or '') + (cm.group(2) or '') + (cm.group(3) or ''))
                gd = cx if is_rooted(cx) else (_jp(gd, cx) if gd else None)
            return gd
        hold_set = held or live or process_gates.some_repo_mr_only() or process_gates.no_pipeline_repo() or bool(process_gates.setting('holdMerge', None))   # holdMerge: true, a repo or a list (merge_held decides per repo)
        mr_only = ('kit guard: MR only (kit.local.json steps.dev.merge: mr-only): agents raise MRs and never merge them (CLI, REST or KIT_NO_TASK); leave the task '
                   'at review with the MR link commented, a person reviews and merges it (bossy.py track run then promotes the task).')

        def hold_why(repo, here):
            if held:
                return mr_only
            repo = _s(repo)
            unread = bool(re.search(r'\$|`|^\d+$|^%', repo))   # a shell variable or numeric id: a project the guard cannot read
            if not repo or re.match(r'^(?::\w+|\{\w+\}(?:/\{\w+\})?|\d+)$', repo):   # a placeholder or numeric id: the cwd's repo
                om = re.match(r'^(?:\w+://(?:[^@/]+@)?[^/]+/|[^@]+@[^:]+:)(?P<p>.+?)(?:\.git)?/?$', _git_out('-C', here, 'remote', 'get-url', 'origin'),
                              re.I) if here else None
                repo = om.group('p') if om else ''
            if not repo and isinstance(process_gates.setting('holdMerge', None), list):
                return ('kit guard: this merge names no repo the guard can read while holdMerge holds some: name it (-R <group/repo>) or ask '
                        'through bossy.py decide ask.')
            if not process_gates.merge_held(repo):
                envs = process_gates.live_targets(repo) if repo else []
                if (live or process_gates.setting('holdMerge', None) or process_gates.some_repo_mr_only() or process_gates.no_pipeline_repo()) and not envs and (unread or not repo):
                    return ('kit guard: this merge names no repo the guard can read while some repos hold merges, get no MR pipeline or deploy to customers on merge: name it '
                            f"(-R <group/repo>) or merge through python -X utf8 {kit_cmd('devtools')} merge <wt> <iid>.")
                return (f"kit guard: {_s(repo)} has branches whose merge deploys to customers ({', '.join(envs)}): merge through python -X utf8 "
                        f"{kit_cmd('devtools')} merge <wt> <iid>, which reads the target and asks for the owner's word.") if envs else (
                    f"kit guard: merge requests of {_s(repo)} get no pipeline (repos[].ci.mrPipelines false), its local build and test are the gate: merge through "
                    f"python -X utf8 {kit_cmd('devtools')} merge <wt> <iid>, which reads them.") if repo and process_gates.no_pipeline_repo(repo) else None
            return (f"kit guard: {_s(repo) or 'this repo'} is held (holdMerge, or steps.dev.merge mr-only for this repo): its merges need a person's yes (CLI, REST or KIT_NO_TASK); leave the MR "
                    'open with its link on the task and ask through bossy.py decide ask.')
        # a REST merge (glab / gh api, curl) is a merge too; other HTTP clients are a known gap
        join = r'\\\r?\n' if self.tn == 'Bash' or _ieq(self.tool, 'Monitor') else r'`\r?\n'   # the shell's own continuation
        docless = re.sub(join, '  ', strip_docs(raw)) if hold_set else ''
        # a quoted ; | & or line end must not end a call; the unmasked reading still judges calls inside bash -c ".."
        masked = re.sub(QUOTED_RX, lambda m: re.sub(r'[|;&\r\n]', '_', m.group(0)), docless)
        rx = (r'''(?im)(?:^|[;&|({]|\$\()\s*(?:&\s*)?(?:\w+=\S*\s+)*(?:\S*[\\/])?(?:glab|gh|curl)(?:\.exe)?\s(?:(?!&&)[^|;\n])*?(?:projects/(?P<p>[^/\s'"]+)/merge_requests|'''
                       r'''repos/(?P<o>[^/\s'"]+)/(?P<r>[^/\s'"]+)/pulls|merge_requests|pulls)/[^/\s'"]+/merge(?![\w-])(?:(?!&&)[^|;\n])*''')
        from urllib.parse import unquote
        rms = [m for t in dict.fromkeys((docless, masked)) for m in re.finditer(rx, t)] if hold_set else ()
        for rm in rms:   # every call of the line: another's GET waives nothing
            if re.search(r'''(?i)(?:-X\s*|--method[\s=]+|--request[\s=]+)['"]?GET\b''', rm.group(0)):
                continue
            why = hold_why(unquote(rm.group('p') or '') or (f"{rm.group('o')}/{rm.group('r')}" if rm.group('o') else ''), cwd_at(rm.string, rm.start()))
            if why:
                self.deny(why)
        for w, _, base, _ in self.shell_commands(re.sub(join, ' ', raw)) if hold_set else ():   # the kit's own raw merge verb: devtools merge reads the holds and the local proof, this one does not
            k = next((k for k, x in enumerate(w) if re.search(r'(?i)(?:^|[\\/])(?:crafty|devtools)\.py$', x)), None)
            if k is None or [x.lower() for x in w[k + 1:k + 3]] != ['host', 'mr.merge']:
                continue
            x = unquote(' '.join(w[k + 3:]).replace('\\', ''))
            u, m = host.mr_url_parts(x), re.match(r'([A-Za-z][\w./-]*)(?:!|\s+)\d+\b', x)
            named = re.findall(r'(?i)[{,]\s*`?repo`?\s*:\s*`?([^\s,}`]+)', x) if x[:1] == '{' else [u['repo'] if u else m[1] if m else '' if re.match(r'!?\d+\b', x) else '$']
            for repo in named or ['$']:   # each one: a text value may hold ", repo: x" too; @file: no repo the guard can read
                if why := hold_why(repo, base):
                    self.deny(why)
        if not self.hc_exe:
            return
        # raw MR create / merge skips track add (KIT_NO_TASK=<reason>)
        flags = r'''(?:(?:-R|--repo)(?:\s+|=)?(?:"[^"]*"|'[^']*'|\S+)\s+)*'''   # glab mr -R <repo> merge
        mr_rx = r'(?:\S*[\\/])?(?P<tool>' + self.hc_exe + r')(?:\.exe)?\s+(?P<pre>)' + flags + r'(?:' + self.hc_noun + r')\s+' + flags + r'(?P<verb>create|new|merge|accept)\b'
        no_tr = _ieq(self.conf.tracker_type, 'none')   # no tracker: only the mr-only check runs
        if not ((not no_tr or hold_set) and any(run_matches(cmd, *_ENV_AT, mr_rx, re.I | re.M))):
            return

        def blank(m):
            return re.sub(r'[^\r\n]', ' ', m.group(0))
        mr_j = re.sub(r'[\\`](?=\r?\n)\r?\n', lambda m: ' ' * len(m.group(0)), raw)   # same-length copies: joined, data blanked
        mr_m = re.sub(_HS_RX, blank, re.sub(_HD_RX, blank, mr_j))
        mr_m = re.sub(QUOTED_RX, lambda m: m.group(0)[0] + ' ' * (len(m.group(0)) - 2) + m.group(0)[0], mr_m)
        no_task = os.environ.get('KIT_NO_TASK') or ''
        if not no_task:
            em = re.search(r'(?:^|[\s;(])(?:\$env:)?KIT_NO_TASK\s*=\s*', mr_m)
            vm = em and re.match(r'''(?:"([^"]+)"|'([^']+)'|([^\s;'"]+))''', mr_j[em.end():])
            if vm:
                no_task = (vm.group(1) or '') + (vm.group(2) or '') + (vm.group(3) or '')
        if no_task and not self.waived and not self.in_.get('judge'):   # logged once a call: the second reading may spell the reason another way
            self.waived.add(no_task)
            write_log('guard', 'no-task', {'session': _s(self.in_.get('session_id')), 'reason': no_task, 'cmd': raw[:300]})
        if no_task and not hold_set:   # KIT_NO_TASK: only the merge-hold check runs
            return
        from _kit import tracker
        tag_rx = net_rx(tracker.task_tag_rx())
        tag = f'{self.conf.tracker_tag}<id>' if self.conf.tracker_tag else f'a task id ({tag_rx})'
        esc = 'no task at all: KIT_NO_TASK=<reason> <command> (logged)'
        clis = self.host_clis

        def names(k):
            return _uniq([x for c in clis for x in (c.get(k) or [])])
        for mr_at, mm in run_matches(mr_m, *_ENV_AT, mr_rx, re.M):
            ws, tool = _cli_words(mr_j, mm.end()), mm.group('tool')
            gd = cwd_at(raw, mr_at)
            if mm.group('verb').lower() not in ('merge', 'accept'):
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
            cw = _cli_words(mr_j, mm.start('pre'))
            if re.match(r'(?:[ \t]|\\\r?\n)*(?:\d+(?:[ \t]|\\\r?\n)+)?(?:--help|-h)(?=\s*(?:2>&1\s*)?(?:[|;&\r\n]|$))', mr_j[mm.end():]):   # the help call alone
                continue
            repo, n = _opt_val(cw, ['-R', '--repo']) or next((w[2:].lstrip('=') for w in cw if re.match(r'-R.', w)), None), None
            u = host.mr_url_parts(_s(target))
            if u:
                repo, n = u['repo'], u['n']
            else:
                tm = re.match(r'^!?(\d+)$', _s(target))
                n = tm.group(1) if tm else None
            if not n and not no_task and not no_tr:
                self.deny(f"kit guard: {tool} {_s(hc.get('noun'))} merge needs the MR number (merge <iid>), so the guard can check that a task tracks it; {esc}.")
            if not repo and gd:
                om = re.match(r'^(?:\w+://(?:[^@/]+@)?[^/]+/|[^@]+@[^:]+:)(?P<p>.+?)(?:\.git)?/?$', _git_out('-C', gd, 'remote', 'get-url', 'origin'), re.I)
                if om:
                    repo = re.sub('/_git/', '/', om.group('p'), flags=re.I)
            if hold_set and (why := hold_why(repo, gd)):
                self.deny(why)
            if no_task or no_tr:
                continue
            if not host.mr_tracked(_s(repo), n):
                h = None
                if repo and not self.in_.get('judge'):   # judged only: no request, refused as an MR no task tracks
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
        de, se = DOC_EXT, r'pyw?|[cm]?js|ts'
        de_run = 'md|txt|jsonl?|html?|log|csv|xml|ya?ml|png|jpe?g|gif|svg|pdf|docx?|xlsx?|pptx?'   # a sourced .conf / .ini / .sql runs, not opens
        doc, scr = _DOC_RX, rf'\.({se})$'
        gui = rf'^({GUI_EXE})(\.exe)?$'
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
        t = re.sub(r'(?m)\bcode(-insiders)?(\.exe)?(?=\s+(--version|-v|--list-extensions|--help|-h|--status)([\s;&|)]|$))', 'codeinfo', t)
        sep = [h + r'\s*' for h in ('^', r'(?:[;|' + (r'\r\n]|\{(?=\s)' if tool == 'Bash' else r'{\r\n]') + r'|(?<!=)\(|&&)')], [r'(?:do|then|else|elif|!' + ('|if|while|until' if _THEN.search(t) else '') + r')\s+', r'\w+=(?:\$\([^)]*\)|\([^)]*\)|(?!\$\()[^\s(])*\s+']
        fe = r'(\s|;|\||\)|$)'

        def has(p):
            return any(run_matches(t, *sep, p, re.I | re.M))
        if has(r'((&|\.)\s+)?[^\s;|&<>=]+\.(' + se + ')' + fe) or has(r'(start|Start-Process|saps|cmd(\.exe)?\s+[/-]+[ck](\s+start(\s+"")?)?)\s+[^\s;|&<>]+\.(' + se + ')' + fe):
            return 'script'
        if has(r'((&|\.)\s+)?[^\s;|&<>=]+\.(' + de_run + ')' + fe) or \
                has(rf'(\S*[\\/])?({GUI_EXE})(\.exe)?' + fe) or \
                has(r'(\S*[\\/])?cmd(\.exe)?\s+[/-]+[ck]\s+start' + fe) or (tool == 'Bash' and has('(start)' + fe)) or \
                has(r'(Start-Process|start|saps)\s+(-\w+\s+)*([^\s;|&<>]+\.(' + de + r')|https?://\S+|\.{1,2}[\\/]?)' + fe):
            return 'doc'
        return None

    def script_rewrite(self, text):
        """Each script in command position run through its interpreter ('' = none); the rest of the line stays."""
        rw_rx = (r'''(?m)(?P<lead>(?:^|&&|\|\||[;&|(])\s*(?:\w+=[^\s;&|]*\s+)*)(?:[&.]\s+)?(?P<q>['"]?)(?P<s>[^\s'";|&<>()]+\.(?P<x>ps1|py|m?js))(?P=q)'''
                 r'(?=[\s;|&)]|$)')
        qs, names = list(re.finditer(QUOTED_RX, text)), for_names(text) if self.tn == 'Bash' else []

        def rep(m):
            si = m.start('s')
            if any(a <= si < b for a, b in names) or [q for q in qs if q.start() < si < q.end() and q.group(0) != m.group('q') + m.group('s') + m.group('q')]:   # inside quoted text: data
                return m.group(0)
            ext = m.group('x').lower()
            if ext == 'ps1' and self.tn != 'Bash':   # that tool runs its own scripts in place
                return m.group(0)
            interp = 'pwsh -NoProfile -File' if ext == 'ps1' else ('python -X utf8' if ext == 'py' else 'node')   # ref-ok: the fix for an agent's own script
            moved = re.search(rf'(^\s*|[;&|(]\s*)({CD_WORDS}|popd|Pop-Location)\b', text[:m.start()], re.I)   # cwd unknown after a cd: no kit guess
            ks = (_rule_fn('crafty.lib.guard_shell', 'bare_kit_script') or (lambda *a: ''))(m.group('s'), '' if moved else self.here) if ext == 'py' else ''   # a bare kit script name: its kitlib path
            return f"{m.group('lead')}{interp} {ks or m.group('q') + m.group('s') + m.group('q')}"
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
        cd_rx = rf'^({CD_WORDS})$'
        parsed = _ps_parse(text) if tool != 'Bash' else None
        if parsed is None:
            calls = re.sub(r'''\b(\w+)\(\s*(['"])[^'"\r\n;&|]*\2''', r'\1(_', re.sub(r'\\\r?\n', ' ', strip_docs(text)))   # open('x.json') in nested code: an argument (2026-12-08)
            calls = re.sub(r'(?<![<>=\d&])[<>]\((?=[^()#]*\))', '$(', calls)   # <( ) and >( ): a file name, what they run judged like $( )
            inner = re.findall(r'\$\(((?![^()]*\bcase\b)[^()#]*)\)', calls)   # $(git rev-parse HEAD) parts no command (it may be empty: the next word can be one); what it runs is judged after it
            calls = '\n'.join([re.sub(r'\$\((?![^()]*\bcase\b)[^()#]*\)', '', calls), *inner])
            then = _THEN.search(calls)
            for seg in split_command_segments(calls, tool):   # a \-continued line is one command
                m = re.match(SEG_RX, seg, re.I)
                if not m or not then and re.match(r'(?i)\s*(?:if|while|until)\s', m.group(1)):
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
        plain = no_for_names if tn == 'Bash' else str
        bash_text = plain(bash_text)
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
        if (od == 'script' or re.search(r'\.(ps1|py|mjs|cjs|js)$', _s(rf), re.I)) and not bodies and not self.in_.get('monitor'):   # a Monitor runs as typed
            fix = self.script_rewrite(self.rw_cmd if self.rw_cmd is not None else raw)
            if fix and not self.open_doc(plain(fix), tn) and not self.find_runs_file(plain(fix), tn, self.here):
                self.set_rewrite(fix, 'a script file runs through its interpreter, not its desktop app (rule open-file)')
                od, rf = None, None
        if od or rf:
            self.deny(f"kit guard: {rf if rf else 'that'} opens by file association: Windows starts its default desktop app (a window on the owner's screen), "
                      f'not your terminal: {read_it} (rule open-file)')

    # ---- push: per git push / branch / update-ref, in the folder it runs in
    def check_push(self):
        """Enforce branch/push safety rules (direct push to main, missing worktree checks, force push)."""
        raw, kc = self.raw, self.kc
        if not re.search(r'\bgit\b[^|;&]*\b(push|branch|update-ref)\b', self.cmd, re.I):
            return
        deploy_br = sorted(_uniq([d.get('branch') for r in (kc.get('repos') or []) if isinstance(r, dict)
                                  for d in ((r.get('deploys') or []) if isinstance(r.get('deploys'), list) else [r.get('deploys')]) if isinstance(d, dict)
                                  if d.get('branch') and d.get('branch').lower() not in [x.lower() for x in host.main_lines(r.get('name'))]], ci=True))
        # one-word quotes are refs or dirs; other quoted text is data
        push_text = strip_data(re.sub(r'''"([^"\s;|&]*)"|'([^'\s;|&]*)\'''', lambda m: (m.group(1) or '') + (m.group(2) or ''), strip_docs(raw)))
        kit_git = git_common(_parent(_parent(K)))
        kit_main = r'^\+?(?:[^:\s]*:)?(?:refs/(?:heads|remotes/[^/\s]+)/|origin/)?(' + re.escape(_s(kc.get('kitBranch')) or 'main') + ')$'
        org_dir = self.conf.org_dir
        for gm in re.finditer(r'\bgit\b[^|;&\r\n]*?\s(?P<v>push|branch|update-ref)(?=\s|$)[^|;&\r\n]*', push_text):   # the verb as a word, not a path part
            gv, verb = gm.group(0), gm.group('v')
            cd_to = list(re.finditer(rf'\b(?:{CD_WORDS})\s+(?:-(?:Literal)?Path\s+)?([^\s;|&]+)', push_text[:gm.start()], re.I))
            cm = re.search(r'''\s-C\s+("[^"]+"|'[^']+'|\S+)''', gv)   # case-sensitive: git -c k=v is a setting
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
                           'bossy.py deploy merge -Repo <checkout> -To <env> -Mr -Decision <id> (no id: the deploy.triggers auto word only)')
                elif not in_kit and prot:
                    why = f'a protected branch ({prot}; protectedBranchesBase): merged MRs only; push your branch, open an MR'
                elif stops.stops():   # typed by hand: the same answer as crafty.py wt push
                    me = who({'dir': git_dir})
                    s = stops.stop_for(branches=dst, run=me.get('run'), agent=me.get('agent'))
                    why = stops.refusal(s) if s else None
                if not why and not wide and not main_hit and not (kit_git and _ieq(gc, kit_git)) and (not push_tk or push_tk[0] == 'origin') \
                        and not re.search(r'\s(--delete|-d|--tags)(?=\s|$)', gv):   # the kit lands by the train, never an MR
                    gone = {re.sub(r'^refs/heads/', '', t.lstrip('+')[1:]) for t in push_tk[1:] if t.lstrip('+').startswith(':')}   # :br deletes
                    why = next((x for x in (self.merged_branch(git_dir, b) for b in dst if b and b.lower() != 'head' and b not in gone) if x), None)
            if why:
                self.deny(f'kit guard: push refused: {why} (rule push).')

    def merged_branch(self, d, br):
        """The refusal of a push to a branch whose newest MR is merged, else ''. Each branch is looked up once a call and all of them
        share guard.mrStateSec (the warm server answers every session in turn); past it or on a failed lookup the push goes on with a note."""
        k = (_s(d).lower(), br)
        if k not in self.mr_seen:
            t0 = time.monotonic()
            self.mr_end[0] = self.mr_end[0] or time.monotonic() + float(params.param('guard.mrStateSec'))
            left = self.mr_end[0] - time.monotonic()
            self.mr_seen[k] = host.merged_branch_push(d, br, left) if left > 0.5 else ('', f'MR state of {br} not checked (lookup time used up): pushing unchecked')
            if _git_left:
                _git_left[1] += time.monotonic() - t0   # the host's time never uses up git's: the rules after it still run
        return self.mr_seen[k][0]

    # ---- live writes: shell writes into the live clone or off the layout
    def check_live_writes(self):
        """Block shell commands writing directly inside the live kit checkout outside runtime dirs."""
        cur = self.here
        raw_joined = re.sub(r"(?<!\\)'\\''", '', self.raw)   # Bash 'it'\''s': one quoted word (2026-12-08: a results patch note read as shell words); $'a\'\'' stays
        text = strip_data(re.sub(r'''"([^"\s;|&>]*)"|'([^'\s;|&>]*)\'''', lambda m: (m.group(1) or '') + (m.group(2) or ''), re.sub(r'''(?i)(\s-(?:Value|InputObject))[ \t]+(?:\'\'|"")(?=\s|$)''', r'\1:_', strip_docs(raw_joined))))
        rm_rx = r'^(Remove-Item|ri|rm|del|erase|rmdir|rd)$'
        segs = re.split(r'\r?\n|;|&&|\|\||\|', text)
        if self.tn != 'Bash':   # what a block runs, beside the whole: ${x} and "{a}" part no command
            segs += [x for s in segs if re.search('[{}]', s) for x in re.split('[{}]', s)]
        for seg in segs:
            tk = seg.split()
            if not tk:
                continue
            w = re.sub(r'^&$', '', tk[0])
            if not w and len(tk) > 1:
                tk = tk[1:]
                w = tk[0]
            pa = [x for k, x in enumerate(tk) if k and not x.startswith('-') and not re.match(r'(?i)-(?:Value|InputObject|ItemType|Encoding)$', tk[k - 1])]
            if re.match(rf'^({CD_WORDS})$', w, re.I):
                cur = (pa[0] if is_rooted(pa[0]) else (_jp(cur, pa[0]) if cur and '$' not in pa[0] else None)) if pa else None
                continue
            hits = [m.group(1) for m in re.finditer(r'(?<![\d&*=-])>>?\s*([^\s>&]+)', seg)]
            if re.search(r'(^|[\\/])git(\.exe)?$', w, re.I):
                gd, i = cur, 1
                while i < len(tk):
                    if tk[i] == '-c':   # git -c k=v: a setting, not a folder
                        i += 2
                        continue
                    if tk[i] == '-C':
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
            if self.tn != 'Bash':
                hits += [m[1] or m[2] for m in re.finditer(r'''(?i)\bIO\.File\]::(?:(?:Write|Append)\w*\(|(?:Copy|Move)\([^,()\n]+,)\s*["']?([^"',)]+)|\s-OutFile[\s:]+["']?([^\s"']+)''', seg)]
            for h in hits:
                if re.search(r'[\\/]|\.\w{1,8}$', h, re.I):
                    if not self.live_ok and self.live_file(h, cur):
                        self.deny(self.live_why)
                    if why := self.rule_file_why(h, cur):
                        self.deny(f'kit guard: {h} {why}')
                    f = self.full_of(h, cur) if self.tn != 'Bash' and not re.match(rm_rx, w, re.I) else None
                    if f and osp.isfile(f) and (why := self.main_checkout_why(h, cur)) and _git('-C', osp.dirname(f), 'check-ignore', '-q', '--', f).code == 1:
                        self.deny(f'kit guard: {h} {why} (rule write-place)')
                    if not re.match(rm_rx, w, re.I):
                        self.off += self.off_layout(h, cur)
        self.check_discard()

    def shell_commands(self, raw=None):
        """Each command of the text, a cd, pushd or ( ) followed: (its words without quotes and redirects, what stands before it, its folder, its text)."""
        base = old = self.here
        pushed, shells = [], []
        text = re.sub(r'''("(?:\\.|[^"\\])*"|'[^']*')|(?<!\\)([()])''', lambda x: x[1] or f'\nkit-shell-{"in" if x[2] == "(" else "out"}\n', re.sub(r'\d*>&\d', '', strip_docs(self.raw if raw is None else raw)))
        for seg in split_command_segments(text, self.tn):
            if seg.startswith('kit-shell'):   # a cd inside ( ) ends with it
                if seg.endswith('in'):
                    shells.append((base, old, list(pushed)))
                elif shells:
                    base, old, pushed = shells.pop()
                continue
            m = re.match(r'\s*(?:(?:then|do|else|elif|if|while|until|!|\{|command|sudo|nohup|time|exec|env|xargs(?:\s+-\S+(?:\s+(?:\d+|\{\}|[%@]|\W\\\w\W))?)*|\w+=\S*)\s+)*', seg)
            w = [re.sub('["\']', '', x) for x in re.findall(r"""(?:"(?:\\.|[^"\\])*"|'[^']*'|[^\s"'])+""", seg[m.end():], re.S)]
            w = [x for i, x in enumerate(w) if not re.match(r'\d*[<>]', x) and not (i and re.match(r'\d*(>>?|<)$', w[i - 1]))]   # redirects
            w = [re.sub(r'\$\{PWD\}|\$PWD\b', lambda _: base or '$PWD', x) for x in w]
            if w and w[0] == 'popd' and pushed:
                base = pushed.pop()
                continue
            if len(w) > 1 and w[0] == 'pushd':
                pushed.append(base)
            if w == ['cd'] and self.tn == 'Bash':
                w = ['cd', '~']
            if len(w) > 1 and re.match(rf'^({CD_WORDS})$', w[0], re.I):
                to = next((x for x in w[1:] if x == '-' or not x.startswith('-')), w[1])
                to = re.sub(r'^~(?=[\\/]|$)', lambda _: self.uh, v[0]) if len(v := self.filled(to)) == 1 else to
                base, old = old if to == '-' else self.full_of(to, base), base
                continue
            yield w, m[0], base, seg

    def check_wide_search(self):
        """rule wide-search: a recursive grep / rg over the whole runtime, kit or workspace ends after 60 s with the quick ways named (2026-12-30: 67 and 42 minutes);
        a narrow folder has no limit, `timeout <s> grep` has its own."""
        rt = self.rt_full
        roots, found = [x for x in (rt, _jp(rt, 'work'), _jp(rt, 'work/agents'), self.live, self.kit_root, self.ws_root, *self.wt_roots) if x], {}
        for w, pre, base, _ in self.shell_commands():
            name = re.match(r'(?:([ef]?grep)|rg)$', w[0]) if w and self.tn == 'Bash' and not re.search(r'\b(?:xargs|command|sudo|nohup|exec|env)\b', pre) else None
            if not name or name[1] and not any(re.match(r'-(?!-)\w*[rR]|--(?:recursive|dereference-recursive)$', x) for x in w[1:]):
                continue
            given = [x for x in w[1:] if not re.match(r'-|\d+$', x)][0 if any(re.match(r'-(?!-)\w*[ef]$|--(?:regexp|file)\b', x) for x in w[1:]) else 1:]
            if not given and not name[1] and re.search(r'\|\s*rg\b', self.raw):
                continue   # it reads the pipe
            at = [f for x in given or ['.'] for v in self.filled(x) if (f := self.full_of(re.sub(r'(?:[\\/]\*+)+$|^\*+$', '', v) or '.', base))]
            if any(under(r, f) for f in at for r in roots):
                found['grep' if name[1] else 'rg'] = True
        if not found:
            return
        how = ('this search covers the whole runtime, kit or workspace: it stops after 60 s; quicker: name a narrow folder (one agent, one task), the Grep tool, '
               'or the verb that knows (bossy.py decide show, crafty.py tracker view) (rule wide-search)')
        if not _ieq(self.in_.get('permission_mode'), 'by' + 'passPermissions') and not self.rw_prefix:   # a changed command would ask the person
            return self.hint(f'kit guard: {how}')
        run = {'grep': 'grep --line-buffered "$@"', 'rg': "bash -c 'kit_wide_rg \"$@\"' rg \"$@\""}
        rg = 'declare -F rg >/dev/null && eval "kit_wide_$(declare -f rg)" || kit_wide_rg() { command rg "$@"; }; export -f kit_wide_rg; ' if 'rg' in found else ''
        free = {'grep': 'local x w=; for x in "$@"; do case "$x" in --) break;; --recursive|--dereference-recursive|-[rR]*|-[!-]*[rR]*) w=1;; esac; done; [ "$w" ] || { command grep "$@"; return; }; ',
                'rg': '[ -p /dev/stdin ] && ! [ /dev/stdin -ef /proc/$$/fd/0 ] && { kit_wide_rg "$@"; return; }; '}   # one that reads a pipe waits for a command of any length
        own = ''.join(f'{n}() {{ {free[n]}command timeout -k 5 60 {run[n]}; local r=$?; [ $r = 124 ] && echo "kit guard: {how}" >&2; return $r; }}; ' for n in sorted(found))   # param-ok: the limit the text names
        if 'grep' in found and 'function egrep' not in self.rw_prefix:
            own += 'egrep() { grep -E "$@"; }; fgrep() { grep -F "$@"; }; '
        self.rw_prefix = rg + own + self.rw_prefix   # first: skip_private's functions wrap the ones that are there
        self.rw_why = _uniq([*self.rw_why, how])

    # ---- discard: uncommitted work of a main checkout, thrown away with no way back
    def check_discard(self):
        """Deny git reset --hard, checkout / restore of paths, -f switches and clean -f while a main checkout (repos[].checkout, the live kit, the org layer)
        holds work they would lose; a worktree and any other repo pass. A folder the guard cannot read is skipped (deny only what surely runs there)."""
        mains = {x.replace('\\', '/').rstrip('/').lower() for x in (_full(r) for r in [*self.main_roots, self.live, self.conf.org_dir] if r) if x}
        added = {}
        for w, pre, base, seg in self.shell_commands():
            if not (w and re.match(r'(?i)^\\?(?:.*[\\/])?git(?:\.exe)?$', w[0])):
                continue
            d, i = base, 1
            while i < len(w) and w[i].startswith('-'):
                k, eq, v = w[i].partition('=')
                if k in ('-C', '-c', '--git-dir', '--work-tree', '--namespace') and not eq:
                    i += 1
                    v = w[i] if i < len(w) else ''
                if k in ('-C', '--work-tree'):
                    d = self.full_of(v, d)
                i += 1
            verb, args = w[i] if i < len(w) else '', w[i + 1:]
            if verb == 'clean' and re.search(r'(?i)clean\.requireforce=(false|no|off|0)', seg):
                args = ['-f', *args]
            if verb not in ('add', 'stage', 'reset', 'checkout', 'switch', 'restore', 'clean', 'rm', 'checkout-index', 'read-tree') or not d or not osp.isdir(d):
                continue
            top = _git_out('-C', d, 'rev-parse', '--show-toplevel')
            if not top or (_full(top) or '').replace('\\', '/').rstrip('/').lower() not in mains:
                continue
            if verb in ('add', 'stage'):
                named = [self.full_of(x, d) for x in args if not x.startswith('-')]   # a path not read for sure counts as all
                plain = named and 'xargs' not in pre and '--pathspec' not in seg and all(f and osp.exists(f) and under(f, _full(top)) for f in named)
                added.setdefault(top, []).extend(named if plain else [':/'])
                continue
            if lost := self.discards(verb, args, d, top, 'xargs' in pre, added.get(top)):
                self.deny(f'kit guard: git {verb} here would throw away {lost} in the main checkout {top}, with no way back. What works: commit it first '
                          '(crafty.py wt commit, then this in its own call), or do this in your own worktree (crafty.py wt lease; the kit: crafty.py wt new). With nothing to lose '
                          "it is not refused; the owner's own terminal is not affected.")

    def discards(self, verb, args, d, top, piped, added):
        """What `git <verb> <args>` run in d would lose for good ('' = nothing). piped: more paths come from xargs. added: the call ran `git add` there first."""
        cut = args.index('--') if '--' in args else len(args)
        opts, pos, after, value, keep = [], [], args[cut + 1:], '', []
        it = iter(args[:cut])
        for a in it:
            if verb == 'clean' and (x := re.match(r'-([A-Za-df-z]*)e(.*)|--e[a-z]*(?:=(.*))?$', a)):   # -e takes a value, in a bundle too
                keep += ['-e', x[2] or x[3] or next(it, '')]
                opts += ['-' + x[1]] if x[1] else []
            elif verb == 'checkout-index' and (x := re.match(r'(?s)--p[a-z]*(?:=(.*))?$', a)):
                value = x[1] if x[1] is not None else next(it, '')
            elif verb == 'restore' and a in ('-s', '--source'):
                value = next(it, '')
                opts += [a, value]
            elif a.startswith('-') and len(a) > 1:
                opts.append(a)
            else:
                pos.append(a)

        def has(letter, *long):
            return any(len(k := o.split('=')[0]) > 2 and k[:2] == '--' and any(x.startswith(k) for x in long)   # git takes a shortened long option
                       or bool(letter) and re.match(rf'-[A-Za-z]*{letter}', o) for o in opts)

        def git(at, *a):
            return _git('-C', at, '-c', 'core.quotePath=false', *a)

        def changed(at, paths, staged=False):
            r = git(at, 'diff', '--quiet', '--ignore-submodules=dirty', *(['--cached'] if staged else []), '--', *paths)
            if not r.code:
                return ''
            return ('staged changes' if staged else 'uncommitted changes') if r.code == 1 else 'work that could not be checked'

        def overwritten(at, tree, paths):   # untracked files the tree also holds
            new = git(at, 'ls-files', '-o', '--exclude-standard', '--', *paths)
            if not new.code and not new.out:
                return ''
            held = git(at, 'ls-tree', '-r', '--name-only', tree, '--', *paths)
            return 'untracked files' if new.code or held.code or set(new.out.splitlines()) & set(held.out.splitlines()) else ''

        def paths_of(found):
            return [':/'] if piped or any(re.search(r'[$`]', x) for x in found) or has('', '--pathspec-from-file') else found

        def new_work():   # an `add` earlier in the call makes untracked files part of what a later command drops
            return 'untracked files' if added and git(top, 'ls-files', '-o', '--exclude-standard', '--', *added).out else ''

        def whole(tree):
            return changed(top, ['.']) or changed(top, ['.'], True) or overwritten(top, 'HEAD' if re.search(r'[$`]', tree) else tree, ['.']) or new_work()

        if verb == 'reset':
            if has('', '--hard'):
                return whole(pos[0] if pos else 'HEAD')
            return changed(top, ['.'], True) or new_work() if has('', '--merge') else ''   # --keep aborts rather than lose a change
        if verb == 'clean':
            if has('n', '--dry-run') or not (has('f', '--force') or has('i', '--interactive')):
                return ''
            keep += [o for o in (re.sub('[fiq]', '', o) for o in opts if not o.startswith('--')) if o != '-']
            r = git(d, 'clean', '-n', *keep, '--', *([] if piped else paths_of(pos + after)))
            return 'untracked files' if r.code or r.out else ''
        if verb == 'rm':
            found = paths_of(pos + after)
            kept = has('n', '--dry-run') or has('', '--cached') or not has('f', '--force')   # without -f git refuses to lose a change
            return '' if kept or not found else changed(d, found) or changed(d, found, True) or new_work()
        if verb == 'checkout-index':
            to = '' if re.search(r'[$`]', value) else (self.full_of(value, top) or '') if value else ''
            root = (_full(top) or '').replace('\\', '/').rstrip('/').lower() + '/'
            away = to and not (to.replace('\\', '/').rstrip('/').lower() + '/').startswith(root)
            if away or has('', '--temp') or not has('f', '--force'):   # an export writes elsewhere
                return ''
            found = paths_of(pos + after)
            return changed(top, ['.']) if has('a', '--all') or has('', '--stdin') else changed(d, found) if found else ''
        if verb == 'read-tree':
            return whole(pos[-1] if pos else 'HEAD') if has('', '--reset') and has('u') and not has('n', '--dry-run') else ''
        if verb == 'switch':
            return whole(pos[0] if pos else 'HEAD') if has('f', '--force', '--discard-changes') else ''
        if verb == 'checkout':
            if has('f', '--force'):
                return whole(pos[0] if pos and '--' not in args else 'HEAD')
            if has('b', '--orphan') or has('B'):
                return ''
            if '--' not in args and len(pos) == 1 and re.search(r'[$`]', pos[0]) and not piped:
                return ''   # most often a branch switch: git keeps the changes
            tree = pos[0] if pos and ('--' in args or git(d, 'rev-parse', '-q', '--verify', pos[0] + '^{commit}').code == 0) else ''
            found = paths_of(pos[1 if tree else 0:] + after)
            if not found:
                return changed(top, ['.']) if has('p', '--patch') else ''
            return changed(d, found) or (tree and (changed(d, found, True) or overwritten(d, tree, found))) or ''
        # restore
        source = next((o.partition('=')[2] for o in opts if o.startswith('--source=')), '') or value or next((o[2:] for o in opts if re.match('-s.', o)), '')
        staged = has('S', '--staged')
        if staged and not has('W', '--worktree'):
            return ''   # the index only
        found = paths_of(pos + after)
        if not found:
            return ''
        return changed(d, found) or (staged and changed(d, found, True)) or (source and overwritten(d, source, found)) or (staged and new_work()) or ''

    # ---- heavy: builds, tests, e2e through the memory gate; background shells
    def check_heavy(self):
        """Redirect heavy builds/tests through `crafty gate` instead of raw un-gated execution."""
        cmd, raw, dev = re.sub(r'\\\r?\n', ' ', self.cmd), self.raw, kit_cmd('dev')
        gated = re.search(r'''crafty\.py["']?\s+(gate|check)\b|phoney\.py["']?\s+build\b|gate\.ps1|check\.ps1|app-build\.ps1''', cmd, re.I)   # ref-ok: gated wrapper names an agent may type
        # pytest / docker at a command's start (a grep or a message is no run): quoted tool paths unwrapped, quotes emptied, wrappers skipped
        hv = re.sub(QUOTED_RX, '""', re.sub(r'"[^"]*[\\/]((?:python[\d.]*|py|pytest|docker(?:-compose)?)(?:\.exe)?)"', r'\1', strip_docs(raw)))
        at = r'(^|[;&|(\n]|\bthen\b|\bdo\b)\s*(&\s*)?((\w+=\S*|sudo|env|time|nohup|exec|setsid|timeout\s+\S+)\s+)*(\S*[\\/])?'
        heavy = re.search(r'''(^|[\s;&|('"])(\.[\\/])?(mvnw|mvnd|mvn)(\.cmd)?([ \t][^|;&\n]*)?[ \t](compile|test|package|install|verify)\b''', cmd, re.I) or \
            re.search(r'gradlew(\.bat)?([ \t][^|;&\n]*)?[ \t](assemble\w*|build|test\w*|bundle\w*|lint\w*)\b', cmd, re.I) or \
            re.search(r'''(^|[\s;&|('"])msbuild(\.exe)?(\s|$)''', cmd, re.I) or \
            re.search(r'\b(ng\s+(build|test)|dotnet\s+(build|test|publish)|cargo\s+(build|test)|npx(\.cmd)?\s+(jest|vitest|tsc)\b|npm(\.cmd)?\s+(run\s+)?(build|test)\b|yarn\s+(build|test)\b|'
                      r'(pnpm|bun)\s+(run\s+)?(build|test)\b)', cmd, re.I) or \
            (re.search(at + r'((uv|poetry|pipenv|hatch|pdm)\s+run\s+)?(pytest|py\.test|(py|python[\d.]*)(\.exe)?(\s+-\S+(\s+(?!-)[^\s;&|]+)?)*?\s+-m\s+pytest)(\.exe)?(?=\s|$|[;&|)])', hv, re.I)
             and not re.search(r'pytest[^|;&\n]*\s(--version|--help|-h|--collect-only|--co)\b', hv, re.I)) or \
            (re.search(at + r'(docker(\.exe)?\s+(--?\w[\w-]*(\s+(?!-)[^\s;&|]+)?\s+)*(compose\s+(-\S+(\s+(?!-)[^\s;&|]+)?\s+)*(build|run|up)|build|run|(buildx|image|container)\s+(build|run))|'
                       r'docker-compose(\.exe)?\s+(-\S+(\s+(?!-)[^\s;&|]+)?\s+)*(build|run|up))\b', hv, re.I) and not re.search(r'docker[^|;&\n]*\s(--help|-h)\b', hv, re.I)) or \
            [p for p in _texts('guard.heavyPatterns') if _rs(net_rx(p), cmd)]   # a stack's own heavy commands (bazel build, sbt test, ...)
        # e2e only via check -Step e2e (else the whole suite); guard.e2ePatterns: more e2e runners
        e2e = (r'\b(cypress\s+run|playwright\s+test)\b|\b(npm|yarn|pnpm|bun)\s+(run\s+)?(e2e|cypress|playwright)\b(?![:-](open|verify|install|lint)\b)'
               r'(?!\s+(install|verify|info|cache|open|codegen|show-report)\b)') + ''.join(f'|(?:{net_rx(p)})' for p in _texts('guard.e2ePatterns'))
        if not (self.typed and gated) and [x for x in re.split(r'\r?\n|;|&&|\|\||\|', cmd) if _rs(e2e, x) and not re.search(r'''crafty\.py["']?\s+check\b''', x, re.I)]:
            self.deny(f"e2e runs go through python -X utf8 {dev} check -Dir <module> -Step e2e: only the specs related to the change (the whole suite: -AllTests, on the owner's word).")
        # gate + build tool, no -Log: whole log in context (11k-token reads)
        gm = re.search(r'''-Cmd\s+("[^"]*"|'[^']*'|\S+)''', raw, re.I) or re.search(r'''crafty\.py["']?\s+gate\s+("[^"]*"|'[^']*'|[^-\s]\S*)''', raw, re.I)
        if re.search(r'''crafty\.py["']?\s+gate\b''', cmd, re.I) and not re.search(r'\s-Log\s', cmd, re.I) and gm and '>' not in gm.group(1) and \
                re.search(r'''(^|[\s"'\\/.])(mvnw?|mvnd|gradlew?|pytest|jest|vitest)(\.cmd|\.bat)?(\s|$)|\b(dotnet|ng)\s+(test|build)\b|\b(npm|yarn|pnpm)\s+(run\s+)?(test|build)\b''', gm.group(1), re.I):
            self.hint('kit guard: crafty.py gate + a build / test tool: -Log <file> prints a digest + first failures, not the whole log.')
        cdm = re.match(r'''\s*(?:cd|pushd|Set-Location)\s+(?:/d\s+)?["']?([^"'\s;&|]+)''', cmd, re.I)   # an agent's cwd resets to the kit: judge by the cd target or the file's path
        base, kit_rx = (cdm.group(1) if cdm else self.here).replace('\\', '/'), r'kitlib|\.kit-worktrees[\\/][^\\/\s]*-\.claude\b|[\\/]\.claude\b'
        kt = sorted({n.replace('_', '-') for p, n in re.findall(r'(\S*?)(?<!\w)test_(\w+)\.py\b', cmd) if re.search(kit_rx, f := p if re.match(r'["\']?([A-Za-z]:|/)', p) else f'{base}/{p}')
                     and not re.search(r'[\\/]\.runtime[\\/]', f)})   # an agent's own repro there is no kit test
        if heavy and not gated and kt:   # audit 2026-12-21: 40 kit pytest runs denied with the product hint, some twice
            self.deny(f"Kit tests run per area: python -X utf8 kitlib/tests/kit_tests.py --area {','.join(kt)} from the worktree root (area = the test file's name; "
                      "-k / ::node picks run the whole area).")
        elif heavy and not gated:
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
