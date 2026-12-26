"""Guard rules script-faults, agent-id, file-dumps (helpers: guard_shell.py; python -c reads: guard_pyread.py; base-tools: guard_basetools.py).
script-faults (owner 2026-11-25): agents' commands that fail the same way again and again (python -c through a .bat shim, bash -n
failures, shell -Command payloads that do not parse, Git Bash /x arguments, bare java tools, case-clashing agent scripts, decide wait
under timeout, /tmp in python / node code, sed -i on .py, cd to a missing folder, a work/ script opening a relative argv path after os.chdir, python -c opening a missing file or key or importing a
module its sys.path lacks or a name its module lacks, git rev-parse of a cut ref, git of a commit the repo lacks, open(p, 'wb').write(<expr>) emptying p first,
s.index('<anchor>') on a read file that lacks it).
file-dumps: a whole-file cat / type / Get-Content over the Read caps.
The shim, MSYS, JDK and /tmp rules run on Windows only (guard is_win). ref-ok: PowerShell tool commands are parsed by pwsh (stdin, 10 s; missing = no error).
Usage: imported by crafty.lib.guard (registers its rules at import). Exit codes: none (library).
Sections: L30-621 commands · L623-681 agent id · L683-733 reads · L736-748 moved"""
import glob
import importlib
import json
import os
import re

from _kit import adapters, paths
from crafty.lib.guard import CD_WORDS, _HD_RX, drive_path, is_rooted, is_win
from crafty.lib.guard_localenv import _g
from crafty.lib.guard_shell import (  # noqa: F401  (moved; callers import it here)
    BASH_PARSED, JSON_WALK_MAX_BYTES, SCRIPT_SCAN_MAX_BYTES, _int, bare_kit_script, _join_path, _leaf_name, _ls, _split_path, _ulen, ansi_cr, bash_expansion, bash_parse, bash_words, ps_case_clash, ps_cmd_asts,
    ps_parse_error, py_code, py_real, py_shim, rev_many, rev_miss, sha_miss, shell_var,
)
from crafty.lib.guard_pyread import (  # noqa: F401  (moved; callers import it here)
    _alone, _named_twice, _py_kit_dep_miss, _tests_dir, py_argv, py_attr_miss, py_chdir_arg, py_file_read, py_log_rows,
    loop_work, py_name_miss, py_script_miss,
)


# ---- commands: shim quotes, bash -n, shell -Command payloads, MSYS path conversion, case-clashing agent scripts
_DOC_BODY = re.compile(_HD_RX)   # groups: 3 the opener's rest of line, 4 the body
_HD_PS1 = [re.compile(r'(?ms)(?<!>)>\s*["\']?(?P<f>[^\s"\'<>;&|]+\.ps1)["\']?\s*<<-?\s*(?P<q>[\'"]?)(?P<t>\w+)(?P=q)[^\n]*\n(?P<b>.*?)^\s*(?P=t)\s*$'),   # ref-ok: a heredoc writing a PowerShell script
           re.compile(r'(?ms)<<-?\s*(?P<q>[\'"]?)(?P<t>\w+)(?P=q)\s*(?<!>)>(?!>)\s*["\']?(?P<f>[^\s"\'<>;&|]+\.ps1)["\']?[^\n]*\n(?P<b>.*?)^\s*(?P=t)\s*$')]   # ref-ok: a heredoc writing a PowerShell script
_HD_PY = [re.compile(rx.pattern.replace(r'\.ps1', r'\.py')) for rx in _HD_PS1]   # ref-ok: the same heredoc writing a Python script
_AGENT_PS1 = re.compile(r'(?:-File\s+|(?:^|[;|&(\n]\s*)(?:[&.]\s+)?)[\'"]?(?P<p>[^\s\'"`;|&(){}]+[\\/]work[\\/]agents[\\/][^\s\'"`;|&(){}]+\.ps1)\b')   # ref-ok: an agent's own PowerShell script
_MS_LEAF = re.compile(r'^(node|python[\d.]*|py|pwsh|powershell|java|javac|mvnw?|mvnd|gradlew?|npx|npm|yarn|pnpm|adb|dotnet|glab|gh|aws|docker|kubectl|curl|ffmpeg|git)$', re.I)   # ref-ok: Windows programs a typed command may start
_MS_AT = r'(^|^[^=]*=|")/'


_XARGS_READ = re.compile(r'''\s*(?:\|\s*(?:grep|sort|head)\b(?:'[^']*'|"(?:\\.|[^"\\])*"|[^|;&\n'"])*)*\|\s*xargs\s+(?:-(?:0|r|d\s*\S+|[nPL]\s*\d+|I\s*\S+)\s+)*(?:python[\d.]*|py|node|cat|grep|wc|sed|head|tail)(?=[\s;|&)]|$)''')   # xargs into a program that opens each name
_PY_TRUNC = re.compile(r'''\bopen\(\s*(?:[^,()]|\([^()]*\))+,\s*(?:mode\s*=\s*)?['"]w\+?b\+?['"][^()]*\)\s*\.write\(''')   # binary: a byte-exact scripted edit (testy.js still writes 'w' run.json)
_PY_DOC = re.compile(r'''(?ms)^[^\n]*\bpython[^\n]*?<<-?\s*(['"]?)(\w+)\1[^\n]*\n(.*?)^\s*\2\s*$''')   # python - <<EOF: its body


def py_truncating_write(code):
    """open(p, 'wb').write(<expr>): the file is emptied before <expr> runs; <expr> raising leaves 0 bytes (kitty 2026-12-09: envy verbs.py)."""
    if not _PY_TRUNC.search(code or ''):
        return None
    return ("kit guard: open(<file>, 'wb').write(<expr>) empties the file before <expr> runs: an error in <expr> leaves it 0 bytes. "
            "Build the bytes first (new = ...), then write them (with open(p, 'wb') as fh: fh.write(new)), or use the Edit tool (script-fault py-truncate).")


def py_anchor_miss(code, dir_, args=()):
    """s = open(<literal file | sys.argv[N]>).read() then a top-level s.index('<literal>') the file lacks, or a s.find('<literal>') it lacks
    cutting the text a json.loads / raw_decode parses -> deny text (faults 12-04..12-21: scripted cuts raising ValueError: substring not
    found; 12-21: t[t.find('{"agents"'):] of indented JSON); the file is read the way the code reads it (newline set, 'rb' + decode: CRLF kept)."""
    code = py_argv(code or '', args)
    if not re.search(r'\.r?index\(', code) and not (re.search(r'\.r?find\(', code) and re.search(r'\b(raw_decode|loads)\(', code)) or re.search(r'\bchdir\(|\bos\.(system|replace|rename|remove)\b|\b(shutil|subprocess)\.|\.(open|write_text|write_bytes)\('
                                                          r'|\bfrom\s+(os|io|shutil|pathlib)\s+import\b', code):
        return ''   # no cut, or the code may move its cwd or change files another way than open()
    try:
        return _py_anchor_miss(code, dir_)
    except Exception:   # a guard crash blocks the call: no guess
        return ''


def _py_anchor_miss(code, dir_):
    import ast
    tree = ast.parse(code)
    stores, tested, compared = {}, set(), set()

    def flat(st):   # one simple statement's expressions, no branch (x if c else y, a and b, lambdas, comprehensions)
        todo = [st]
        while todo:
            n = todo.pop()
            yield n
            todo += [c for c in ast.iter_child_nodes(n) if not isinstance(c, (ast.IfExp, ast.BoolOp, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp))]
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            stores[n.id] = stores.get(n.id, 0) + 1
        elif isinstance(n, ast.Try):
            return ''   # the code handles its own miss
        elif isinstance(n, ast.Compare):
            compared |= {c.id for c in [n.left, *n.comparators] if isinstance(c, ast.Name)}
            if any(isinstance(o, (ast.In, ast.NotIn)) for o in n.ops):
                tested |= {c.id for c in n.comparators if isinstance(c, ast.Name)}   # 'x' in s: the code tests the anchor first
    sets = {st.targets[0].id: st.value for st in tree.body if isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name)}
    cuts = set()   # a top-level parse of the text from a .find('<literal>'): t[t.find(x):], or i = t.find(x) never compared, then t[i:]
    for n in (x for st in tree.body if isinstance(st, (ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign)) for x in flat(st)):   # a branch or def may skip the parse
        if isinstance(n, ast.Call) and getattr(n.func, 'attr', '') in ('raw_decode', 'loads') and n.args and isinstance(n.args[0], ast.Subscript) \
                and isinstance(n.args[0].value, ast.Name) and isinstance(n.args[0].slice, ast.Slice):
            lo = n.args[0].slice.lower
            lo = sets.get(lo.id) if isinstance(lo, ast.Name) and stores.get(lo.id) == 1 and lo.id not in compared else lo
            if isinstance(lo, ast.Call) and getattr(lo.func, 'attr', '') in ('find', 'rfind') and getattr(lo.func.value, 'id', '') == n.args[0].value.id \
                    and lo.args and isinstance(lo.args[0], ast.Constant):
                cuts.add(lo)
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and n.attr in ('find', 'rfind', 'count', 'startswith', 'endswith') and isinstance(n.value, ast.Name) \
                and not any(c.func is n for c in cuts):
            tested.add(n.value.id)
    lits = {n.targets[0].id: n.value.value for n in ast.walk(tree) if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
            and stores.get(n.targets[0].id) == 1 and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)}   # p = '<file>'; open(p)

    def rp(x):   # one spelling per file: ./a.py, a.py and <cwd>/a.py match
        return os.path.normcase(os.path.normpath(x if is_rooted(x) or not dir_ else _join_path(dir_, x)))
    wrote = set()   # files the code writes: read back after the write, the disk copy is stale (None: a path known only at run time)
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == 'open':
            m = n.args[1] if len(n.args) > 1 else next((k.value for k in n.keywords if k.arg == 'mode'), ast.Constant('r'))
            if not (isinstance(m, ast.Constant) and isinstance(m.value, str) and not re.search(r'[wax+]', m.value)):
                a = n.args[0] if n.args else next((k.value for k in n.keywords if k.arg == 'file'), None)
                w = a.value if isinstance(a, ast.Constant) else lits.get(a.id) if isinstance(a, ast.Name) else None
                wrote.add(rp(w) if isinstance(w, str) else None)
    if None in wrote:
        return ''
    texts = {}
    for st in tree.body:   # top level only: a branch or loop may skip the call
        one = isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name) and stores.get(st.targets[0].id) == 1
        v, val = (st.targets[0].id, st.value) if one else ('', None)
        dec = isinstance(val, ast.Call) and isinstance(val.func, ast.Attribute) and val.func.attr == 'decode'
        rd = val.func.value if dec else val
        op = rd.func.value if isinstance(rd, ast.Call) and isinstance(rd.func, ast.Attribute) and rd.func.attr == 'read' and not rd.args else None
        if isinstance(op, ast.Call) and isinstance(op.func, ast.Name) and op.func.id == 'open' and op.args and v not in tested:
            f = op.args[0].value if isinstance(op.args[0], ast.Constant) else lits.get(getattr(op.args[0], 'id', None))
            known = all(isinstance(x, ast.Constant) for x in op.args[1:] + [k.value for k in op.keywords] + (val.args + [k.value for k in val.keywords] if dec else []))
            kw = {k.arg: k.value.value for k in op.keywords} if known else {}
            mode = op.args[1].value if len(op.args) > 1 else kw.get('mode', 'r')
            p = f if not isinstance(f, str) or is_rooted(f) else _join_path(dir_, f) if dir_ else None
            if known and isinstance(p, str) and rp(p) not in wrote and isinstance(mode, str) and os.path.isfile(p) and os.path.getsize(p) <= JSON_WALK_MAX_BYTES:
                with open(p, 'rb') as fh:
                    b = fh.read()
                if 'b' in mode:
                    texts[v] = (f, b.decode(str((val.args[0].value if val.args else None) or 'utf-8'), 'replace') if dec else b)
                elif not dec:
                    t = b.decode(str(kw.get('encoding') or 'utf-8'), 'replace')
                    texts[v] = (f, t if kw.get('newline') is not None else t.replace('\r\n', '\n').replace('\r', '\n'))   # any newline= keeps \r\n
            continue
        if not texts or not isinstance(st, (ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign)):
            continue   # if / for / while / with / def bodies may never run the call
        for n in flat(st):
            if n in cuts and n.func.value.id in texts and type(n.args[0].value) is type(texts[n.func.value.id][1]) and n.args[0].value not in texts[n.func.value.id][1]:
                f, a = texts[n.func.value.id][0], n.args[0].value
                return (f'kit guard: {f} has no {a!r}: {n.func.value.id}.{n.func.attr}() gives -1, so the parse reads only its last character '
                        f'(JSONDecodeError); an indented file spaces it out: json.load the whole file, kitbag.py shape {f} prints the tree (script-fault data-shape).')
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ('index', 'rindex') and n.args
                    and isinstance(n.func.value, ast.Name) and n.func.value.id in texts and isinstance(n.args[0], ast.Constant)):
                (f, t), a = texts[n.func.value.id], n.args[0].value
                if type(a) is type(t) and a not in t:
                    crlf = (' (its lines end in CRLF: ' + repr(a.replace('\n', '\r\n')) + ' is there)'
                            if isinstance(a, str) and '\n' in a and a.replace('\n', '\r\n') in t else '')
                    return (f'kit guard: {f} has no {a!r}{crlf}: {n.func.value.id}.{n.func.attr}() raises ValueError: substring not found. '
                            'Grep the anchor first and copy it, or use the Edit tool (old_string); a scripted cut: .find() and stop on -1 (script-fault py-anchor).')
    return ''


def _py_risky(code):
    """cmd.exe ends at a newline, toggles on \\", splits a space-free argument at & | < > ^."""
    return bool(re.search(r'[\r\n"]', code) or (not re.search(r'\s', code) and re.search(r'[&|<>^()%]', code)))


def _board_sessions(segs):
    """The -Session values the call's own board check / beat / leave steps pass (one named in a message or an echo is text)."""
    out = set()
    for seg in segs:
        w = bash_words(seg)
        at = next((k for k in range(1, len(w) - 1) if w[k] == 'board' and w[k + 1] in ('check', 'beat', 'leave')), 0)
        if at and re.search(r'(^|[\\/])bossy(\.py)?$|^\$\{?\w+\}?$', w[at - 1]) and not any(x in ('echo', 'printf') for x in w[:at]):
            out |= {w[k + 1] for k in range(at, len(w) - 1) if w[k] == '-Session' and re.fullmatch(r'[\w.@:-]+', w[k + 1])}
    return out


def _msg_sender(ses, hook):
    """The sender words for a board msg that names none: the call's one board -Session, else the calling subagent's live board row, bound to
    its transcript (an unbound one may be a quoted line of another agent); '' = unknown."""
    if ses or not hook.get('agent_id'):
        return f'-Session {next(iter(ses))}' if len(ses) == 1 else ''
    from bossy.ctx_hook import row_of, transcript_of
    try:
        row = row_of(transcript_of(hook), paths.kit_path('board')) or {}
    except Exception:   # no transcript, an odd row: the script's usage line answers (a guard crash blocks the call)
        row = {}
    me = str(row.get('agent') or '') if row.get('transcript') else ''
    return f'-Agent {me}' if re.fullmatch(r'[\w.@:-]+', me) else ''


def check_script_faults(a, verb=None):
    """Register-KitAdapter guard script-faults: deny (or rewrite) commands that fail the same way again and again; each names its fix."""
    raw, rw = str(a.get('raw') or ''), str(a.get('rw') or '')
    hook = a.get('hook') or {}
    tool = str(hook.get('tool_name') or '')
    cwd = str(hook.get('cwd') or '') or os.getcwd()
    cwd0 = cwd   # cwd follows cd; None after a cd to an unknown place
    is_bash = tool == 'Bash'
    win = is_win()
    fix = f"python -X utf8 {_g('kit_cmd')('dev')} dir -Agent <id> -Name"
    body = _DOC_BODY.sub(r'<<doc\3', raw)   # heredoc bodies are data
    segs = _g('split_command_segments')(body, 'Bash') if is_bash or not tool else []
    py_src = [c for s in segs if (c := py_code(bash_words(s)))] + [m.group(3) for m in _PY_DOC.finditer(raw)]   # code only: a message quoting it is data
    if tw := next((t for c in py_src if (t := py_truncating_write(c))), None):
        return tw
    ps_memo = {}

    def ps_cmds():
        if 'v' not in ps_memo:   # the parser only when a python word can be there
            ps_memo['v'] = ps_cmd_asts(rw) if tool == 'PowerShell' and re.search(r'py', rw, re.I) else []   # ref-ok: the tool name
        return ps_memo['v']
    # python -c through a .bat shim: cmd.exe re-parses quotes, | & < > ^ % and cuts at a newline; Bash: rewritten to the real python.exe
    py_r, shim_deny, ps_py_rw = '', None, None
    shim = py_shim() if win else ''
    if win and shim:
        codes = [py_code(c['w']) for c in ps_cmds()] if tool == 'PowerShell' else [py_code(bash_words(s)) for s in segs]   # ref-ok: the tool name
        if any(c is not None and _py_risky(c) for c in codes):
            py_r = py_real()
            how = (f'Run the real exe inline: "{py_r}" -X utf8 -c \'<code>\'' if py_r
                   else "Feed the code on stdin: python -X utf8 - <<'EOF' (short code)")
            shim_deny = (f"kit guard: python here is {shim} (a .bat shim: cmd.exe re-reads python -c code, so quotes, | & < > ^ ( ) % and newlines "
                         f"break it: '|| goto :error'). {how} (script-fault py-shim-quote).")
            # the other tool: each bare python / python3 command word -> & "<real exe>" (tidy-11: 231 denies); past the command word: denied
            if tool == 'PowerShell' and py_r:   # ref-ok: the tool name
                ps_hit = [c for c in ps_cmds() if (pc := py_code(c['w'])) is not None and pc != '' and _py_risky(pc)]
                if [c for c in ps_hit if not re.match(r'^python3?$', str(c.get('t0') or ''), re.I)]:
                    return shim_deny
                ps_py_rw = rw
                for ph in sorted(ps_hit, key=lambda c: c['s'], reverse=True):
                    ps_py_rw = ps_py_rw[:ph['s']] + (f'& "{py_r}"' if ph.get('amp') else f'"{py_r}"') + ps_py_rw[ph['e']:]   # ref-ok: a PowerShell rewrite
            elif not (is_bash and py_r):
                return shim_deny
    if is_bash and re.search(BASH_PARSED, raw) and (be := bash_parse(raw)):
        return (f"kit guard: Bash cannot parse this command (bash -n: {be}): an unbalanced quote or heredoc marker. Fix the quoting and keep it one "
                "level deep (code in '...', a ' inside it as '\\''); a long program: Write a file and run it (script-fault sh-quote).")
    # a heredoc that writes a script (often run next in the same call): its code must parse (faults 2026-11-26)
    if is_bash:
        for hd_rx in _HD_PS1:
            for hm in hd_rx.finditer(raw):
                if pe := ps_parse_error(hm.group('b')):
                    return (f"kit guard: the heredoc writes {hm.group('f')} with code that does not parse ({pe}): write the file with the Write "
                            'tool, then run it (script-fault ps-parse).')
        for hd_rx in _HD_PY:   # a work/ script a heredoc writes: its kit imports must load (faults 2026-12-09: pokey.lib from <kit>/skills)
            for hm in hd_rx.finditer(raw):
                if not hm.group('q') and re.search(r'[$`]', hm.group('b')):
                    continue   # <<EOF: bash expands the body, the file holds other text
                hd_cd = re.findall(r'(?:^|[;&|\n(])\s*cd\s+("[^"]+"|\'[^\']+\'|[^\s;&|)]+)', raw[:hm.start()])
                hd_dir = drive_path(hd_cd[-1].strip('\'"')) if hd_cd else cwd0
                hd_f = drive_path(hm.group('f').replace('\\', '/'))
                hd_abs = hd_f if re.match(r'^[A-Za-z]:', hd_f) else _join_path(hd_dir, hd_f) if re.match(r'^[A-Za-z]:', hd_dir or '') else ''
                if hd_abs and not re.search(r'[$`~*?]', hd_abs) and re.search(r'/work/(agents|qa-runs)/', hd_abs.replace('\\', '/'), re.I):
                    if hd_miss := py_script_miss(hd_abs, hm.group('b'), raw, hd_dir):
                        return hd_miss
    # the Bash tool and Git Bash on Windows change a command after bash -n passed (measured 2026-12-01)
    if win and is_bash:
        if _ulen(raw) > (b_max := _int('guard.bashMaxChars')):
            return (f'kit guard: this Bash command is {_ulen(raw)} chars, over guard.bashMaxChars ({b_max}): the Bash tool breaks long commands (-c: line <n>: unexpected EOF while '
                    'looking for a matching quote; bash -n passes). Write file content with the Write tool (a heredoc body is file content), then run a '
                    'short command (script-fault sh-quote).')
        # \\ arrives as \: in a quoted heredoc, '...', outside quotes and \\\\ in "..."; a ' inside "..." is no quote (faults 2026-12-03)
        halved = [m.group(4) for m in _DOC_BODY.finditer(raw) if m.group(1) or re.search(r'\\\\[\\$`]', m.group(4))]
        for seg in segs:
            for sw in bash_words(seg, True):
                no_dq = re.sub(r'"(?:\\.|[^"\\])*"', '', sw)
                halved += re.findall(r"'[^']*'", no_dq)
                if re.search(r'\\\\', re.sub(r"'[^']*'", '', no_dq)) or [q for q in re.findall(r'"(?:\\.|[^"\\])*"|\'[^\']*\'', sw)
                                                                         if q[0] == '"' and re.search(r'\\\\\\\\', q)]:
                    halved.append(sw)
        if [h for h in halved if '\\\\' in h]:
            return (r"""kit guard: the Bash tool turns \\ into \ before bash runs (heredoc bodies, '...', outside quotes, \\\\ in "..."). """
                    r"""Write the program or file with the Write tool (""" + fix +
                    ' x.py) and run it (script-fault py-shell-source).')
        if ansi_cr(body):
            return (r"""kit guard: a $'\r' inside $(...) loses its CR in Git Bash, two in one "..." fail (eval: unexpected EOF while looking for a """
                    r"""matching paren; bash -n passes; a .sh file fails the same way): set cr=$'\r' before the $(...) and use "$cr", or tr -d '\r' """
                    '(script-fault sh-quote).')
    ms_ins, ms_from, ms_why = [], 0, None   # msys rewrite: each bad segment's place in the command (in order)
    work = loop_work()   # one cap for every loop the call's code unrolls
    py_notes = []   # py_file_read notes (keys a .get never finds)
    hd_bodies = iter(m.group(4) for m in _DOC_BODY.finditer(raw))   # one per <<doc marker in body, same order
    if tool == 'PowerShell':   # ref-ok: the tool name
        ps_dir = cwd0
        for c in ps_cmds():
            fw = c['w']
            if fw and re.match(rf'^({CD_WORDS}|Pop-Location|popd)$', fw[0], re.I):
                to = fw[1] if len(fw) == 2 and not re.search('Pop', fw[0], re.I) else None   # follows a literal location
                ps_dir = (None if not to or re.search(r'[$`~*?]', to) else to if is_rooted(to) else _join_path(ps_dir, to) if ps_dir else None)
                continue
            if (pc := py_code(fw)) and (fr := py_file_read(pc, ps_dir, raw, work=work)):
                if fr.get('deny'):
                    return fr['deny']
                py_notes.append(fr['note'])
    jv_ed = []   # command-word swaps: (place, length, new text, why) of each bare java / javac / jshell / jar, shimmed python

    def cmd_word_at(seg, wi, s_at, st):   # the command word itself: past its prefix words, inside this segment; (place, length) or None
        src = bash_words(seg, True)
        at = s_at
        jp = 0
        while jp <= wi and jp < len(src) and at >= 0:
            h = rw.find(src[jp], at)
            at = -1 if h < 0 else (h + len(src[jp]) if jp < wi else h)
            jp += 1
        if at >= 0 and wi < len(src) and at + len(src[wi]) <= s_at + len(st) and not [e for e in jv_ed if e[0] == at]:
            return at, len(src[wi])
        return None
    for seg in segs:
        st = seg.strip()
        s_at = rw.find(st, ms_from) if st else -1
        if s_at >= 0:
            ms_from = s_at + len(st)
        words = bash_words(seg)
        seg_docs = [next(hd_bodies, None) for _ in range(seg.count('<<doc'))]   # each <<doc marker takes its own body, whatever the segment
        if not words:
            continue
        wi = 0
        while wi < len(words) and re.match(r'^\w+=|^(env|command|exec|nohup|timeout|sudo|time|do|then|\d+[smh]?)$', words[wi], re.I):   # do / then: a loop or if body on the same line (not else: the if test guards it)
            wi += 1
        if wi >= len(words):
            continue
        leaf = re.sub(r'\.(exe|cmd|bat)$', '', re.sub(r'^.*[\\/]', '', words[wi]).lower())
        # Git Bash misses a JDK that PATH holds in Windows form (faults 2026-11-26): run JAVA_HOME's binary
        jh = os.environ.get('JAVA_HOME', '')
        if (win and is_bash and s_at >= 0 and re.match(r'^(java|javac|jshell|jar)(\.exe)?$', words[wi], re.I) and jh
                and os.path.exists(os.path.join(jh, 'bin', f'{leaf}.exe')) and (cw := cmd_word_at(seg, wi, s_at, st))):
            jv_ed.append((cw[0], cw[1], f'"$JAVA_HOME/bin/{leaf}"',
                          f'Git Bash misses {leaf} when PATH holds the JDK in Windows form: "$JAVA_HOME/bin/{leaf}" runs the JDK the gated build uses (script-fault jdk-path)'))
        # board msg with no sender: the one -Session a board verb of the call names, else the subagent's own board row (faults 2026-12-21, 12-23: a long message typed twice)
        if (is_bash and s_at >= 0 and (bi := next((k for k in range(wi, min(wi + 5, len(words))) if words[k].endswith('bossy.py')), -1)) >= 0
                and words[bi + 1:bi + 3] == ['board', 'msg'] and not any(re.match(r'(?i)--?(ag|fr|se)\w*(?:[:=]|$)', w) for w in words) and not st.endswith('\\') and not re.search(r'\b(KIT|CLAUDE)_AGENT=', raw)
                and not re.search(r'[<>]', re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", '', st))
                and (who := _msg_sender(_board_sessions(segs), hook))):   # appended: positionals after -Session are lost
            jv_ed.append((s_at + len(st), 0, f' {who}', f'board msg had no sender: {who} sends it (script-fault board-msg-sender)'))
        # python -c code Bash's quoting broke (faults 12-25: \\' inside "..." ends an r-string's quote): refused with the line, nothing half run
        if is_bash and re.match(r'^python3?$', words[wi]) and (pc := py_code(words)) and not bash_expansion(seg):
            try:
                compile(pc, '<-c>', 'exec')
            except SyntaxError as e:
                if re.search(r'unterminated|line continuation', str(e.msg)):
                    return (f'kit guard: the python -c code does not parse after Bash quoting (line {e.lineno}: {e.msg}; inside "..." Bash turns \\\\ into \\): '
                            f'write it with the Write tool ({fix} x.py) and run it (script-fault py-shell-source).')
            except ValueError:
                pass
        # glab api has no --jq (faults 12-25, 3 agents: "Unknown flag")
        if re.match(r'^glab(\.exe)?$', words[wi]) and words[wi + 1:wi + 2] == ['api'] and any(w == '--jq' or w.startswith('--jq=') for w in words):   # ref-ok: names what was typed
            return ('kit guard: glab api has no --jq flag: pipe the JSON, e.g. glab api <path> | python -X utf8 <kit>/kitlib/bossy/kitbag.py shape - '   # ref-ok: names what was typed
                    '(then --get <path> for the fields) (script-fault glab-jq).')
        # python -c code the shim breaks: the real python.exe runs it
        if py_r and (pc := py_code(words)) and _py_risky(pc):
            if s_at < 0 or not re.match(r'^python3?$', words[wi], re.I) or not (cw := cmd_word_at(seg, wi, s_at, st)):
                return shim_deny
            jv_ed.append((cw[0], cw[1], f'"{py_r}"', f'python here is a .bat shim that breaks python -c code: "{py_r}" runs it (script-fault py-shim-quote)'))
        # timeout <n> python: a killed python loses its buffered output (faults 2026-12-08: 'Bash returned no output')
        if (is_bash and s_at >= 0 and re.match(r'^(python[\d.]*|py)$', leaf) and 'timeout' in [w.lower() for w in words[:wi]]
                and 'time' not in [w.lower() for w in words[:wi]]   # VAR=1 time ...: bash no longer reads time as its keyword
                and '-u' not in words[wi + 1:] and not any(w.startswith('PYTHONUNBUFFERED=1') for w in words[:wi])
                and not re.search(r'\bexport\b[^;\n]*\bPYTHONUNBUFFERED=1', raw) and ((kw := next(k for k, w in enumerate(words) if w not in ('do', 'then'))) == 0 or (ub_at := cmd_word_at(seg, kw, s_at, st)))):   # this segment's own or an exported one; past a do / then (before them no command: script-fault sh-quote)
            jv_ed.append((ub_at[0] if kw else s_at, 0, 'PYTHONUNBUFFERED=1 ', 'PYTHONUNBUFFERED=1 set: a python that timeout stops keeps its prints (script-fault timeout-silent)'))
        # pyflakes - opens a file named '-' (faults 12-21..22: 3 agents' git show | python -m pyflakes -): with no file word it reads stdin
        pf = next((k for k in range(wi, len(words) - 1) if words[k] == 'pyflakes' and (k == wi or (words[k - 1] == '-m' and re.match(r'^(python[\d.]*|py)$', leaf)))), -1) if is_bash and s_at >= 0 else -1
        if pf >= 0 and (dk := next((k for k in range(pf + 1, len(words)) if words[k] == '-'), -1)) > 0 and (cw := cmd_word_at(seg, dk, s_at, st)):
            jv_ed.append((cw[0] - 1, cw[1] + 1, '', "pyflakes reads a file named '-': without it pyflakes reads its file words, or stdin when there are none (script-fault path-missing)"))
        # git diff --name-only | xargs python: a deleted file's name stops the reader (faults 2026-12-23): the diff leaves those names out
        gi = next((k for k in range(wi + 1, len(words)) if not words[k].startswith('-') and words[k - 1] not in ('-C', '-c')), -1) if is_bash and s_at >= 0 and leaf == 'git' else -1   # git's subcommand
        nk = next((k for k in range(gi + 1, len(words)) if words[k] in ('--name-only', '--')), -1) if gi > 0 and words[gi] == 'diff' and '-R' not in words else -1   # -R swaps added and deleted
        if (nk > 0 and words[nk] == '--name-only' and not any(w.startswith('--diff-filter') for w in words) and _XARGS_READ.match(rw[s_at + len(st):])
                and (cw := cmd_word_at(seg, nk, s_at, st))):
            jv_ed.append((cw[0] + cw[1], 0, ' --diff-filter=d', 'git diff --name-only also names deleted files, which the xargs command cannot open: --diff-filter=d leaves them out (script-fault path-missing)'))
        if re.match(r'^(pwsh|powershell)$', leaf):   # ref-ok: a typed shell launcher; the payload it gets after Bash removed the quotes
            ci = next((k for k, w in enumerate(words) if re.match(r'^-(c|command)$', w, re.I)), -1)
            src = bash_words(seg, True)
            exp = bash_expansion(src[ci + 1]) if 0 < ci and ci + 1 < len(src) else None
            if exp == '`':
                return ("kit guard: Bash runs the backticks inside this double-quoted pwsh -Command as a command substitution (PowerShell's escape "   # ref-ok: names what was typed
                        f'character is Bash\'s): single-quote the code; long code: write it to a file (Write tool; {fix} x.py) and run python '
                        '-X utf8 <file> (script-fault ps-parse).')
            if not exp and 0 < ci and ci + 1 < len(words) and words[ci + 1] != '-' and (pe := ps_parse_error(words[ci + 1])):
                return (f"kit guard: the -Command code the shell gets after Bash quoting does not parse ({pe}; '' inside '...' ends the Bash quote). "
                        f"Fix the quoting (a ' inside '...' as '\\''); long code: write it to a file (Write tool; {fix} x.py) and run python "
                        '-X utf8 <file> (script-fault ps-parse).')
            # 'a''b' parses but loses its quotes (faults 2026-12-02); '\'' is the right way: never denied
            sq = re.sub(r"'\\''", '_', src[ci + 1]) if 0 < ci and ci + 1 < len(src) else ''
            if sq.startswith("'") and re.search(r"[^']''[^']", sq):
                return ("kit guard: '' inside a single-quoted Bash word ends and restarts the quote: the shell gets the text without those quotes. "
                        f"Write a ' inside '...' as '\\'' (or double-quote the code); long code: write it to a file (Write tool; {fix} x.py) "
                        'and run python -X utf8 <file> (script-fault ps-quote).')
            # "...$x...": Bash puts its own (mostly unset: empty) value in first; what the shell then gets must parse (faults 2026-12-01)
            if exp == '$' and 0 < ci and ci + 1 < len(src) and (dm := re.match(r'^"(?P<in>[\s\S]*)"$', src[ci + 1], re.I)):
                sim = re.sub(r'\$(\{[^}]*\}|[\w?@*#!-]+)', '', dm.group('in').replace('\\$', '\x01')).replace('\x01', '$')
                sim = re.sub(r'\\(["\\`])', r'\1', sim)
                if pe := ps_parse_error(sim):
                    return (f'kit guard: Bash replaces each $name in this double-quoted pwsh -Command before the shell runs it (an unset one with '   # ref-ok: names what was typed
                            f'nothing), and the code it then gets does not parse ({pe}). Single-quote the code; long code: write it to a file '
                            f'(Write tool; {fix} x.py) and run python -X utf8 <file> (script-fault ps-parse).')
            # -File <an agent's own script>: parsed first, so a syntax slip costs no run
            fi = next((k for k, w in enumerate(words) if re.match(r'^-(f|file)$', w, re.I)), -1)
            ps_f = drive_path(words[fi + 1].replace('\\', '/')) if 0 < fi and fi + 1 < len(words) else ''
            # -File <a script that is not there> (faults 2026-12-03: an agent with no Write tool ran the file it never made)
            if (is_bash and ps_f.lower().endswith('.ps1') and '/' in ps_f and not re.search(r'[$*?~`]', ps_f) and not _named_twice(raw, _leaf_name(ps_f))   # ref-ok: a typed script path
                    and not re.search(r'\|\||2>\s*/dev/null', raw)):
                ps_abs = ps_f if re.match(r'^[A-Za-z]:|^/', ps_f) else (_join_path(cwd, ps_f) if cwd and not is_rooted(ps_f) else '')
                ps_up = _split_path(ps_abs) if ps_abs and not os.path.isfile(ps_abs) else ''
                while ps_up and not os.path.isdir(ps_up):
                    ps_up = _split_path(ps_up)
                if ps_up and _split_path(ps_up):   # a guess inside a real folder
                    near = [x for x in _ls(ps_up, False) if x.lower().endswith('.ps1')][:10]   # ref-ok: lists the folder's scripts
                    return (f"kit guard: script {words[fi + 1]} does not exist ({ps_up} holds: {', '.join(near) or 'no script'}): write it first (Write tool) "
                            "or run the code inline (pwsh -Command '<code>') (script-fault path-missing).")   # ref-ok: names what was typed
            if re.search(r'/work/agents/.+\.ps1$', ps_f, re.I) and os.path.isfile(ps_f):   # ref-ok: an agent's own PowerShell script
                with open(ps_f, encoding='utf-8-sig', errors='replace') as fh:
                    pe = ps_parse_error(fh.read())
                if pe:
                    return f'kit guard: {words[fi + 1]} does not parse ({pe}): fix it with the Edit tool, then run it (script-fault ps-parse).'
            if 0 < ci and ci + 1 < len(words) and re.search(r'(^|[\s;&(])python[\d.]*(\.exe)?\s(-\w+\s+\S+\s+)*-c\s', words[ci + 1], re.I):
                return ("kit guard: python -c inside pwsh -Command passes three quoting layers (Bash, PowerShell, the python shim): its strings end early "   # ref-ok: names what was typed
                        "(SyntaxError: unterminated string literal). Run python -X utf8 -c '<code>' straight from Bash (one layer; the guard runs the real "
                        'python.exe) (script-fault py-shell-source).')
        # sed -i with an escaped backslash on a .py: Bash and sed each eat one level of the escapes
        if (leaf == 'sed' and [w for w in words if re.match(r'^-[a-zA-Z]*i', w)] and [w for w in words if re.search(r'\.py$', w, re.I)]
                and re.search(r'\\\\', seg)):
            return ('kit guard: sed -i with escaped backslashes on a .py file loses a level of escaping (SyntaxError: unexpected character after line '
                    'continuation character): change it with the Edit tool (script-fault py-shell-source).')
        # cd / git -C to a guessed absolute folder (faults 2026-12-02); a probe (2>/dev/null, ||, test -d) or a command making it: allowed
        pw, pm_leaf = words, leaf   # G="git -C <dir>"; $G fetch: the literal value stands in (faults 2026-12-08)
        if (va := shell_var(words[wi], body)) is not None:
            pw = words[:wi] + bash_words(va) + words[wi + 1:]
            pm_leaf = re.sub(r'\.exe$', '', re.sub(r'^.*[\\/]', '', pw[wi]).lower()) if wi < len(pw) else ''
        pm_at = wi + 1 if pm_leaf == 'cd' else wi + 2 if pm_leaf == 'git' and wi + 1 < len(pw) and pw[wi + 1] == '-C' else -1
        if 0 < pm_at < len(pw) and (va := shell_var(pw[pm_at], body)) is not None:   # C=<dir>; git -C $C (faults 2026-12-09)
            pw = pw[:pm_at] + [va] + pw[pm_at + 1:]
        elif (0 < pm_at < len(pw) and (lv := re.match(r'^"?\$\{?(\w+)\}?"?$', pw[pm_at])) and (fl := re.search(rf'\bfor\s+{lv.group(1)}\s+in\s+([^;\n]+?)\s*;\s*do\b', body))
              and not re.search(rf'(?:\btest|\[\[?)\s+(?:!\s+)?-[de]\s+["\']?\$\{{?{lv.group(1)}\b', body)):   # the loop probes its own folder
            # for r in <abs dir> <abs dir>; do git -C $r ...: the first listed folder that is not there stands in (faults 2026-12-15)
            pw = pw[:pm_at] + [next((w for w in bash_words(fl.group(1)) if re.match(r'^([A-Za-z]:)?/', w) and not re.search(r'[$*?~`{]', w)
                                     and not os.path.isdir(drive_path(w))),pw[pm_at])] + pw[pm_at + 1:]
        pm_probe = (re.search(r'^[^;&|\n]*?(\|\||2>\s*/dev/null)', rw[s_at:], re.I) if s_at >= 0 else re.search(r'\|\||2>\s*/dev/null', raw))
        if (is_bash and 0 < pm_at < len(pw) and not pm_probe
                and not re.search(r'\b(mkdir|clone|worktree\s+add|wt\s+(new|lease)|init|cp|mv|ln|tar|unzip|rsync|venv|create)\b', raw, re.I)):
            pm_dir = pw[pm_at].replace('\\', '/')
            pm_dir = drive_path(pm_dir)
            pm_abs = pm_dir if re.match(r'^([A-Za-z]:)?/', pm_dir) else (_join_path(cwd, pm_dir) if cwd and not is_rooted(pm_dir) else '')
            if pm_abs and not re.search(r'[$*?~`]', pm_dir) and not os.path.isdir(pm_abs) and not _tests_dir(raw, pm_dir, cwd):
                pm_up = _split_path(pm_abs)
                while pm_up and not os.path.isdir(pm_up):
                    pm_up = _split_path(pm_up)
                if pm_up and _split_path(pm_up):   # a guess inside a real folder (a root: a made-up path, left to the shell)
                    pm_has = ', '.join(_ls(pm_up, True)[:15])
                    pm_rest = pm_abs.replace('\\', '/')[len(pm_up.replace('\\', '/')):].strip('/')   # one level deeper: repos under <ws>/<group>/ (faults 2026-12-08)
                    pm_real = [f"{pm_up.replace(chr(92), '/').rstrip('/')}/{c}/{pm_rest}" for c in _ls(pm_up, True) if os.path.isdir(os.path.join(pm_up, c, pm_rest))][:3]
                    return (f"kit guard: {pm_dir} does not exist ({'it is at ' + ' or '.join(pm_real) if pm_real else pm_up + ' holds: ' + pm_has}): "
                            f'{pm_leaf} to the real folder (repo folders: the repos setting, kitbag.py settings explain repos) (script-fault path-missing).')
        if is_bash and re.match(r'^(python[\d.]*|py)$', leaf) and not pm_probe and not py_code(words):
            to_seg = re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", lambda q: q[0].replace('>', ' '), seg)   # a > in quotes is text
            py_arg = next((w for w in words[wi + 1:] if not w.startswith('-') and not re.match(r'^utf8$', w, re.I)
                           and not re.search(rf'>\s*["\']?{re.escape(w)}(?=["\'\s;&|)]|$)', to_seg)), '')   # a redirect's target is no script
            py_f = drive_path(py_arg.replace('\\', '/'))
            ch_abs = (py_f if re.match(r'^[A-Za-z]:|^/', py_f) else _join_path(cwd, py_f) if cwd else '') if py_f.lower().endswith('.py') else ''
            if ch_abs and re.search(r'[\\/]work[\\/](agents|qa-runs)[\\/]', ch_abs, re.I) and os.path.isfile(ch_abs) and os.path.getsize(ch_abs) < SCRIPT_SCAN_MAX_BYTES:
                try:   # a bare name runs from the tracked cwd too; an unreadable file: no guess (a guard crash blocks the call)
                    with open(ch_abs, encoding='utf-8-sig', errors='replace') as ch_fh:
                        ch_code = ch_fh.read()
                except OSError:
                    ch_code = ''
                ch_args = []
                for ch_w in words[words.index(py_arg) + 1:]:
                    if re.match(r'^\d*[<>|&]', ch_w):
                        break   # a redirect or the next step: not sys.argv
                    ch_args.append(ch_w)
                if ch_deny := py_chdir_arg(ch_abs, ch_code, ch_args, cwd, raw[raw.find(py_arg):] if py_arg in raw else ''):
                    return ch_deny
            if s_at >= 0 and py_arg in words and (ks := bare_kit_script(py_f, cwd if cwd == cwd0 else '')) and (cw := cmd_word_at(seg, words.index(py_arg), s_at, st)):
                jv_ed.append((cw[0], cw[1], ks, f'{py_arg} is a kit script: {ks} runs (script-fault path-missing)'))   # step prompts name kit scripts bare after the first full path
            if (py_f.lower().endswith('.py') and ('/' in py_f or cwd and cwd != cwd0 and _alone(raw, raw.rfind(py_arg))
                                                       and not re.search(r'\|\||\|&|\$\(|`|(?<![&>|])[&|](?![&|>])', raw[:raw.rfind(py_arg)]))   # a bare name right after its cd (faults 2026-12-23); cd a || cd b, cd a &, cd a |: cwd unknown
                    and not re.search(r'[$*?~`]', py_f) and not _named_twice(raw, _leaf_name(py_f))
                    and not any(re.match(r'-(?:$|[bBdEiIOqsSuvx]*[mc])', w) for w in words[wi + 1:words.index(py_arg) if py_arg in words else len(words)])):
                py_abs = py_f if re.match(r'^[A-Za-z]:|^/', py_f) else (_join_path(cwd, py_f) if cwd and not is_rooted(py_f) else '')
                py_up = _split_path(py_abs) if py_abs else ''
                if py_abs and py_up and os.path.isdir(py_up) and not os.path.isfile(py_abs):
                    near = [x for x in _ls(py_up, False) if x.lower().endswith('.py')][:10]
                    py_leaf = _leaf_name(py_f)   # one folder down: kitlib/kitbag.py -> kitlib/bossy/kitbag.py (retro tidy-20: 88 repeated denials)
                    deeper = [f"{py_f[:len(py_f) - len(py_leaf)]}{c}/{py_leaf}" for c in _ls(py_up, True) if os.path.isfile(os.path.join(py_up, c, py_leaf))][:3]
                    if (sk := re.match(r'^(.*)/skills/([^/]+)$', py_up.replace('\\', '/'))) and os.path.isfile(kl := f'{sk[1]}/kitlib/{sk[2]}/{py_leaf}'):
                        deeper.append(kl)   # skills/<s>/x.py -> kitlib/<s>/x.py (tidy-27: skills/crafty/crafty.py named no hint)
                    where = f"it is at {' or '.join(deeper)}" if deeper else f"{py_up} holds: {', '.join(near)}"
                    if len(deeper) == 1 and '/' in py_f and ' ' not in deeper[0] and s_at >= 0 and (cw := cmd_word_at(seg, words.index(py_arg), s_at, st)):
                        jv_ed.append((cw[0], cw[1], deeper[0], f'python script {py_arg} does not exist: {deeper[0]} runs (script-fault path-missing)'))   # one real script: run it, no round trip (38 denials 2026-12-18)
                    else:
                        return f"kit guard: python script {py_arg} does not exist ({where}): run the real script (script-fault path-missing)."
                if py_abs and py_up and not os.path.isdir(py_up) and (kb := re.match(r'^(.*/kitlib)/[^/]+/[^/]+\.py$', py_abs.replace('\\', '/'), re.I)) and os.path.isdir(kb[1]):
                    kl_hit = [f'{kb[1]}/{c}/{_leaf_name(py_f)}' for c in _ls(kb[1], True) if os.path.isfile(os.path.join(kb[1], c, _leaf_name(py_f)))][:3]   # kitlib/devtools/devtools.py -> kitlib/crafty/devtools.py (learny-11: 8 lookups)
                    if kl_hit:
                        return f"kit guard: python script {py_arg} does not exist (it is at {' or '.join(kl_hit)}): run the real script (script-fault path-missing)."
                if py_abs and re.search(r'[\\/]work[\\/](agents|qa-runs)[\\/]', py_abs, re.I) and os.path.isfile(py_abs) and os.path.getsize(py_abs) < SCRIPT_SCAN_MAX_BYTES:
                    with open(py_abs, encoding='utf-8-sig', errors='replace') as py_fh:
                        py_miss = py_script_miss(py_abs, py_fh.read(), raw, cwd or None, words[words.index(py_arg) + 1:])
                    if py_miss:
                        return py_miss
        # git rev-parse of a cut or mistyped ref (fatal: Needed a single revision, faults 2026-12-06): the refs it starts
        if is_bash and leaf == 'git' and not pm_probe and (rm := rev_many(words[wi + 1:], cwd, win)):
            return (f"kit guard: git rev-parse --short / --verify takes one ref, not {len(rm)} ({' '.join(rm)}): one git rev-parse --short <ref> each, "
                    f"or git rev-parse {' '.join(rm)} (full shas) (script-fault ref-missing).")
        if is_bash and leaf == 'git' and not pm_probe and (rv := rev_miss(words[wi + 1:], cwd, win)):
            return (f"kit guard: ref {rv[0]} is not in {rv[1]}; refs it starts: {', '.join(rv[2])}: name the whole ref "
                    '(script-fault ref-missing).')
        if (is_bash and leaf == 'git' and not pm_probe and not re.search(r'\b(fetch|pull|clone|remote\s+update|wt\s+(lease|sync|new)|(mr|pr)\s+checkout)\b|\|\||(&|\d)?>\s*/dev/null', raw)
                and not any(w.startswith('GIT_') for w in words[:wi]) and (sm :=sha_miss(words[wi + 1:], cwd, win))):   # a fetch in the call may bring it: unknown until it runs
            return (f"kit guard: commit {sm[0]} is not in {sm[1]}: fetch it first (git -C {sm[1]} fetch origin <branch>; an MR head: "
                    "GitLab merge-requests/<iid>/head, GitHub pull/<n>/head), or it is another repo's commit (script-fault sha-missing).")
        pa = py_code(words, True) if is_bash else None
        if pa and re.search(r'[<>]', re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", '', seg)):
            pa = []   # bash_words drops < / > but keeps their targets: argv positions unknown
        pa = [shell_var(w, raw) or w for w in pa or ()]   # F=<file>; python -c "..." $F: the literal it names (faults 2026-12-21: KeyError 'line')
        for j, lw in enumerate(pa if cwd and not re.search(r'\bshopt\s+-s\s+nullglob\b', raw) else ()):   # for f in <glob>; do python -c "open(sys.argv[1])" $f: a glob matching nothing arrives as its text (faults 2026-12-21)
            lv = re.match(r'^"?\$\{?(\w+)\}?"?$', lw)
            fl = lv and ([*re.finditer(rf'\bfor\s+{lv.group(1)}\s+in\s+([^;\n]+?)\s*;\s*do\b', body[:body.find(st) + len(st)] if st in body else body)] or [None])[-1]   # the loop this python runs in
            if (not fl or not re.search(rf'\bopen\(\s*sys\.argv\[\s*{j + 1}\s*\]', py_code(words) or '') or re.search(rf'(?:\btest|\[\[?)\s+(?:!\s+)?-[efs]\s+["\']?\$\{{?{lv.group(1)}\b', body)
                    or re.search(rf'(exists|isfile)\(\s*sys\.argv\[\s*{j + 1}\s*\]|\btry\s*:', py_code(words) or '')
                    or re.search(r'\b(mkdir|touch|cp|mv|tee|unzip|tar)\b|\s-Save\s|(?<![2&])>\s*[^&\s]', body[:fl.start()])):   # the code checks it; an earlier step may make it
                continue
            for fw in bash_words(fl.group(1)):
                fp = drive_path(fw)
                if not re.search(r'[$`~{]', fw) and not glob.glob(fp if is_rooted(fp) else _join_path(cwd, fp)):
                    return (f'kit guard: for {lv.group(1)} in ...: {fw} names no file, so bash passes it as typed and open(sys.argv[{j + 1}]) fails: '
                            f'drop the word, or skip it in the loop ([ -e "${lv.group(1)}" ] || continue) (script-fault path-missing).')
        pargs = re.sub(r'(^|\s)-[XW]\s+\S+', ' ', ' '.join(bash_words(re.sub(r'<<doc[^\n]*', '', seg))[wi + 1:])).split() if seg_docs else []
        nf = next((w for w in pargs if w == '-' or not w.startswith('-')), '-')   # the first non-option word: '-' or none = stdin is code
        pd = (seg_docs[0] if is_bash and seg_docs and re.match(r'python[\d.]*$', leaf) and nf == '-'
              else None)   # python [-flags] [-] <<E: its body is the code; a script's stdin is data (faults 2026-12-22)
        if is_bash and (pc := py_code(words) or pd) and (nm := py_name_miss(pc) or py_anchor_miss(pc, cwd, pa) or py_log_rows(pc)):
            return nm
        if is_bash and (pc := py_code(words) or pd) and (fr := py_file_read(pc, cwd, raw, pa or (), work=work)):
            if fr.get('deny'):
                return fr['deny']
            py_notes.append(fr['note'])
        if leaf in ('cd', 'pushd', 'popd'):   # cwd follows a literal cd; popd, cd -, bare cd: unknown
            to = drive_path(words[wi + 1]) if leaf != 'popd' and wi + 1 < len(words) and words[wi + 1] != '-' else None
            cwd = (None if not to or re.search(r'[$`~*?]', to) else to if re.match(r'^[A-Za-z]:', to)
                   else _join_path(cwd, to) if cwd and not is_rooted(to) else None)
        # Git Bash turns a /x argument into C:/Program Files/Git/x for a Windows program (measured 2026-12-02): MSYS_NO_PATHCONV=1 (rewrite)
        # unless the segment also passes a mount path; pokey.py api turns it back itself
        if (win and is_bash and not re.search(r'MSYS_NO_PATHCONV=1|MSYS2_ARG_CONV_EXCL', raw, re.I) and _MS_LEAF.match(leaf)
                and not re.search(r'pokey\.py', raw, re.I)):
            after = words[wi + 1:]
            bad = [x for x in after if re.search(_MS_AT + r'(?![/\s]|(tmp|dev|proc|usr|bin|etc|mingw64|cmd|[A-Za-z])(/|$))[\w.@~+-]', x, re.I)
                   and not re.search(r'\s|\*', x)]
            if bad:
                mount = len([x for x in after if re.search(_MS_AT + r'(tmp|dev|proc|usr|bin|etc|mingw64|cmd)(/|$)', x, re.I) and not re.search(r'\s', x)])
                ms_part = re.sub(r'^(?:[^=]*=|.*")(?=/)', '', bad[0], count=1, flags=re.I)
                if s_at >= 0 and not mount:
                    ms_ins.append(s_at)
                    if not ms_why:
                        ms_why = f'Git Bash would turn {bad[0]} for {leaf} into C:/Program Files/Git{ms_part}: MSYS_NO_PATHCONV=1 keeps it (rule msys-path)'
                    continue
                return (f'kit guard: Git Bash rewrites the argument {bad[0]} for {leaf} (a Windows program) into C:/Program Files/Git{ms_part} (MSYS path '
                        'conversion). Prefix the command with MSYS_NO_PATHCONV=1 (or export MSYS_NO_PATHCONV=1 first) '
                        '(rule msys-path).')
    # stderr merged into JSON a python reads from the pipe (faults 2026-12-08: JSONDecodeError on a warning or an 'HTTP 200' line)
    if is_bash and (jp := re.search(r'2>&1\s*\|\s*(?:\S*[\\/])?(?:python[\d.]*|py)(?:\.exe)?\s[^|]*', body, re.I)) \
            and re.search(r'\bsys\.stdin', jp.group(0)) and re.search(r'\bjson\.(load|loads|JSONDecoder)\b', jp.group(0)) and 'except' not in jp.group(0):
        return ('kit guard: 2>&1 sends warnings and errors into the JSON this python reads from the pipe (JSONDecodeError): use 2>/dev/null, '
                f"i.e. {re.sub(r'2>&1', '2>/dev/null', jp.group(0), count=1)[:120]}, or save it to a file and run kitbag.py shape <file> first; pokey.py api prints 'HTTP <status>' before the body: -Save <name> "
                'writes it as {response: {body}} (script-fault json-stderr).')
    # pokey.py api stdout starts 'HTTP <status>': never one JSON document (faults 2026-12-17: Expecting value, line 1 column 1)
    if is_bash and (jp := re.search(r'\bpokey\.py\s+api\b[^|;&\n]*\|\s*(?:\S*[\\/])?(?:python[\d.]*|py)(?:\.exe)?\s[^|]*', body, re.I)) \
            and re.search(r'\bsys\.stdin', jp.group(0)) and re.search(r'\bjson\.(load|loads|JSONDecoder)\b', jp.group(0)) and 'except' not in jp.group(0) \
            and not re.search(r'readline\(|next\(sys\.stdin|splitlines\(|\[1:\]', jp.group(0)):   # the status line skipped first
        return ("kit guard: pokey.py api prints 'HTTP <status>' before the body, so json.load(sys.stdin) fails at line 1: add -Save <name> -OutDir <dir> "
                'and read <dir>/<name>.json ({meta, request, response: {status, body}}) after kitbag.py shape <file> (script-fault json-pokey-pipe).')
    # the same into a file a later python of this call json-reads (faults 2026-12-11: cost --json > f 2>&1; json.load(open(f)))
    for jm in (re.finditer(r'(?:&>|>)\s*(?P<f>[^\s;&|<>]+\.json)\b(?P<e>\s*2>&1)?', body) if is_bash else ()):
        rest = body[jm.end():]
        if (jm.group(0).startswith('&>') or jm.group('e')) and _leaf_name(jm.group('f').strip('\'"')) in rest and re.search(r'\bjson\.loads?\(', rest):
            return (f"kit guard: 2>&1 writes warnings and errors into {jm.group('f')}, the JSON this call reads next (JSONDecodeError): "
                    f"use 2>/dev/null or 2>{jm.group('f')}.err, then kitbag.py shape {jm.group('f')} (script-fault json-stderr).")
    # a fetch writes the file a later python of this call json-reads: an HTML page, an empty body or pokey's 'HTTP <status>' line (faults 2026-12-18/19)
    # a kit verb's --json / -Json into the file too: the walk cannot see a file the call has not written yet (faults 2026-12-21: tracker view --json assignees are names)
    for fm in (re.finditer(r'\b(?P<w>curl|wget|pokey\.py\s+api|(?P<k>(?:bossy|crafty|kitbag|envy|phoney)\.py)(?=[^;&|\n]*?\s-(?:-json|Json)\b))\b[^;&|\n]*?(?:\s(?P<o>-o|-O|--output(?:-document)?)[\s=]+|\s>\s*)["\']?(?P<f>[^\s;&|<>"\']+)', body) if is_bash else ()):
        f = fm.group('f')
        if f.lower() in ('-', '/dev/null', 'nul') or (fm.group('w') == 'wget' and fm.group('o') == '-o'):
            continue   # stdout, a discard or wget's log: no file read next
        rest, leaf = body[fm.end():], _leaf_name(f)
        word = r'(?<![\w.-])' + re.escape(leaf) + r'(?![\w.-])'
        if leaf and re.search(word, rest) and re.search(r'\bjson\.loads?\(', rest) and 'except' not in rest and not re.search(r'\bshape\b[^;&|\n]*' + word, rest):
            if fm.group('k'):
                seg = next((c.group(2) for c in re.finditer(r'''-c\s+(["'])(.*?)(?<!\\)\1''', rest, re.S) if re.search(word, c.group(2))), rest)   # the python code that opens it
                if not re.search(r'[\w\])]\s*\[(?!\s*\])|\.(get|items|keys|values)\(|\bfor\b', seg):
                    continue   # the whole document printed or passed on: nothing indexed
                return (f"kit guard: {fm.group('k')} writes {f} in the same call that json-reads it, so its shape is unknown before the read "
                        f"(a list of names where a dict is expected): run the verb alone, then kitbag.py shape {f}, then read it (script-fault data-shape).")
            return (f"kit guard: {fm.group('w').split()[0]} writes {f} in the same call that json-reads it: an error page, an empty body or "
                    f"pokey's 'HTTP <status>' line fails at line 1 (JSONDecodeError): run the fetch alone (pokey.py api: -Save <name> -OutDir <dir>), "
                    f"then kitbag.py shape {f}, then read it (script-fault json-fetch).")
    # killed waits, Git Bash /tmp (faults: decide wait under timeout, /tmp read by a Windows python)
    if (is_bash and re.search(r'\bdecide\s+wait\b', raw, re.I) and re.search(r'(^|[;&|(]\s*)timeout\s+\S+\s', raw, re.I)
            and not re.search('-MaxMinutes', raw, re.I)):
        return ('kit guard: a shell timeout kills decide wait mid-poll and drops its answer: run decide wait -Id <id> -MaxMinutes <m> (PENDING + exit 1 '
                'at the limit; its default stays inside the 5 min prompt cache) (script-fault decide-wait-timeout).')
    if win and is_bash and re.search(r'(^|[\s;&|(])(python[\d.]*|py|node)(\.exe)?\s', raw, re.I) and re.search(r'[(=,\[]\s*r?[\'"]/tmp/', raw, re.I):   # arch-ok: the rule detects /tmp
        return (r"kit guard: a /tmp path inside python or node code opens <drive>:\tmp, not Git Bash's /tmp (only a bare argument is converted): "   # arch-ok: deny text
                f'put the file under {fix} <file> (script-fault posix-path).')   # arch-ok: matches agents' /tmp, writes none
    # an agent's own script about to run with $a / $A in one scope (the second spelling overwrites the first)
    for m in _AGENT_PS1.finditer(raw):
        sp = drive_path(m.group('p'))
        sp = sp if is_rooted(sp) else _join_path(cwd0, sp)
        if os.path.isfile(sp):
            with open(sp, encoding='utf-8-sig', errors='replace') as fh:
                cc = ps_case_clash(fh.read())[0]
            if cc:
                return (f"kit guard: {m.group('p')}: {cc[0]} are ONE variable (PowerShell names are case-insensitive: the second overwrites the first): "   # ref-ok: an agent's own PowerShell script
                        'rename one to a full word, then run it (script-fault ps-case-clash).')
    if ps_py_rw is not None:
        return {'rewrite': ps_py_rw, 'why': f'python here is a .bat shim that breaks python -c code: "{py_r}" runs it (script-fault py-shim-quote)' +
                ''.join(f'; {n}' for n in py_notes)}
    if ms_ins or jv_ed:   # every edit, last first; at one place the jdk swap before the msys prefix
        out = rw
        eds = [(e[0], e[1], e[2], 0) for e in jv_ed] + [(at, 0, 'MSYS_NO_PATHCONV=1 ', 1) for at in ms_ins]
        for at, ln, txt, _o in sorted(eds, key=lambda e: (-e[0], e[3])):
            out = out[:at] + txt + out[at + ln:]
        why = [w for w in dict.fromkeys([ms_why] + [e[3] for e in jv_ed] + py_notes) if w]
        return {'rewrite': out, 'why': '; '.join(why)}
    if py_notes:
        return {'note': '\n'.join(py_notes)}
    return None


adapters.register('guard', 'script-faults', {'check': check_script_faults})

# ---- agent id: a crew agent never acts as another board agent (2026-12-08: a finishing devy wrote a stopped agent's check rows as it)
_AGENT_SET = re.compile(r'(?:^|[\s;&|(])(?:export\s+)?(?:CLAUDE_AGENT|KIT_AGENT)=([\'"]?)([^\s\'";&|)]+)\1')
_AGENT_ARG = re.compile(r'\b(?:devtools\.py\s+cases|crafty\.py["\']?\s+env\s+drop)\b[^;&|\n]*?\s(?:-Agent|--agent)\s+([\'"]?)([^\s\'";&|)]+)\1')   # cases, env drop -Agent <id>: the same id

def check_agent_id(a):
    """CLAUDE_AGENT / KIT_AGENT set by a subagent that used its own id before to another id the board knows, or to any other id on a
    devtools.py call: denied (2026-12-10: a devy wrote a left devy's case rows as it; a loop set $ag)."""
    hook = a.get('hook') or {}
    raw = str(a.get('raw') or '')
    sub, tp = str(hook.get('agent_id') or ''), str(hook.get('transcript_path') or '')
    want = {(shell_var(v, raw) or v) if v.startswith('$') else v for v in (m.group(2) for rx in (_AGENT_SET, _AGENT_ARG) for m in rx.finditer(raw))}   # ME=x; CLAUDE_AGENT=$ME: x
    if not (sub and tp and want):
        return None   # the main session or no id set: nothing to compare
    own = ''
    tdir = re.sub(r'(?i)\.jsonl$', '', tp)
    own_f = os.path.join(tdir, 'subagents', f'agent-{sub}.jsonl')
    if not os.path.isfile(own_f):   # workflow agents live one folder deeper
        own_f = next(iter(glob.glob(os.path.join(tdir, 'subagents', 'workflows', '*', f'agent-{sub}.jsonl'))), own_f)
    joined, named, taken = set(), set(), set()
    try:   # the first id this subagent set in its own transcript; the ids its board join gave it (a line that starts with RUN-ID or PARALLEL: a relaunch's devy-a-2; a quoted one names nobody)
        with open(own_f, encoding='utf-8', errors='replace') as fh:
            for line in fh:
                if 'you are ' in line:
                    joined.update(re.findall(r'(?:"|\\n)(?:RUN-ID|PARALLEL)[^"\\]*?you are ([\w@:.-]+)', line))
                if 'PARALLEL: ' in line:   # the id a relaunch's board join took over from: not the prompt's name any more
                    taken.update(re.findall(r'(?:"|\\n)PARALLEL: ([\w@:.-]+) runs in', line))
                if not named and 'AGENT NAME: start every' in line and '"tool_result"' not in line and '"tool_use"' not in line:   # the prompt's own line (buildy.js AGENT_ENV, e.g. review-<id>), never quoted tool output
                    named.update(re.findall(r"AGENT NAME: start every shell command with\s+export CLAUDE_AGENT='([\w@:.-]+)'", line))
                if not own and '"tool_use"' in line and ('CLAUDE_AGENT=' in line or 'KIT_AGENT=' in line):
                    j = json.loads(line)
                    msg = j.get('message') if isinstance(j, dict) else None   # a non-dict line is no tool call
                    for c in (msg.get('content') or [] if isinstance(msg, dict) else []):
                        if isinstance(c, dict) and c.get('type') == 'tool_use' and (m := _AGENT_SET.search(str((c.get('input') or {}).get('command') or ''))):
                            own = m.group(2)
                            break
    except (OSError, ValueError):
        return None
    own = sorted(joined)[0] if len(joined) == 1 else own   # the board's id wins over a first set one (12-11: a devy that once wrote as another was held to it)
    want = {x for x in want if own and not own.startswith('$') and x != own and x not in joined and x not in named - taken}
    if not want:
        return None   # its own id: the board (3,000+ files, 220 ms) is not read
    board = set()
    for n in _ls(paths.kit_path('board'), False):
        try:
            with open(os.path.join(paths.kit_path('board'), n), encoding='utf-8-sig') as fh:
                r = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(r, dict) and r.get('agent'):
            board.add(str(r['agent']))
    made = want if re.search(r'\bdevtools\.py\b', raw) else set()   # a case-store call: any other id, a left agent's (board file pruned) or a computed $x
    bad = sorted((want & board) | made)
    if bad:
        return (f'kit guard: you are {own}; {bad[0]} would act as another agent. Its rows stay its own: devtools.py cases add <task> <spec> --replace -Agent {own} '
                f'takes over a stopped agent\'s rows (left, or no beat for idle.beatMinutes; logged), else board msg it (rule agent-id).')
    return None


adapters.register('guard', 'agent-id', {'check': check_agent_id})

# ---- reads: cat / type / Get-Content of a whole file skips the Read caps (owner 2026-11-27); a limiter pipe, a redirect or a range passes
_FD_CMD = re.compile(r'(?im)(?:^|[;&\n]|\|\|)\s*(?:cat|type|Get-Content|gc)\s+(?P<a>[^;&|\n<>()]+?)\s*(?P<n>$|[;&\n)]|\|\s*(?P<p>[\w-]+)|>)')
_FD_CD = re.compile(r'(?:^|[;&\n])\s*cd\s+(?P<d>"[^"]+"|\'[^\']+\'|[^\s;&|]+)')


def check_file_dumps(a, verb=None):
    """Register-KitAdapter guard file-dumps: a whole-file cat / type / Get-Content over guard.kitReadLines / guard.readMaxLines."""
    hook = a.get('hook') or {}
    cwd = str(hook.get('cwd') or '') or os.getcwd()
    body = re.sub(r'\s\d?>&\d|\s\d>\s*\S+', ' ', _DOC_BODY.sub(r'<<doc\3', str(a.get('raw') or '')))   # 2>&1, 2>/dev/null: stderr only
    kit = paths.KIT_DIR.replace('\\', '/')
    kit_cap, any_cap = _int('guard.kitReadLines'), _int('guard.readMaxLines')
    printer = re.compile(r'^(more|less|cat|Out-Host|Out-String|Write-Output|echo)$', re.I)   # a pipe into anything else consumes the text
    for m in _FD_CMD.finditer(body):
        if (m.group('n') == '>' or (m.group('p') is not None and not printer.match(m.group('p')))
                or re.search(r'(^|\s)-(TotalCount|Head|Tail|First|Last)\b', m.group('a'), re.I)):
            continue
        d = cwd
        cds = list(_FD_CD.finditer(body[:m.start()]))
        if cds:
            d = drive_path(cds[-1].group('d').strip('\'"'))
        for f in [x for x in re.split(r'\s+', m.group('a')) if x and not x.startswith('-')]:
            f = drive_path(f.strip('\'"'))
            if re.search(r'[$*?`{]', f) or re.search(r'\.(png|jpe?g|gif|webp|pdf|zip|exe|dll|class|jar)$', f, re.I):
                continue
            try:
                full = os.path.abspath(f if is_rooted(f) else _join_path(d, f))
            except (OSError, ValueError):
                continue
            if not os.path.isfile(full):
                continue
            is_kit = full.replace('\\', '/').lower().startswith(kit.lower() + '/') and re.search(r'\.(md|json|jsonl|log|txt|ya?ml|csv)$', full, re.I)
            cap = kit_cap if is_kit else any_cap
            n = 0   # stops at cap + 1
            try:
                with open(full, encoding='utf-8', errors='replace') as fh:
                    for _ in fh:
                        n += 1
                        if n > cap:
                            break
            except OSError:
                continue
            if cap and n > cap:
                which_cap = 'kitReadLines (kit docs, run files)' if is_kit else 'readMaxLines'
                return (f'kit guard: {f} is over {cap} lines: a whole-file cat / type / Get-Content puts all of it in your context (cap {cap} lines: '
                        f"guard.{which_cap}). Read tool: the top 40 lines (its map; a .md: Grep '^#'), then the range you need (offset / limit); a run's "
                        'lead notes: pokey.py lead-notes show -RunDir <run> [-Code <code>] [-Last 5].')
    return None


adapters.register('guard', 'file-dumps', {'check': check_file_dumps})


# ---- moved: names now in other modules, loaded on first use (no import cycle)
_MOVED = {
    'crafty.lib.guard_basetools': ('agent_writes', 'base_mode', 'base_tool', 'check_base_tools', 'in_workflow',
                                   'script_edit'),
}


def __getattr__(name):
    """old `guard_scripts.<name>` callers of the moved names keep working."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
