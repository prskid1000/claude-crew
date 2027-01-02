"""Guard rules script-faults, agent-id (helpers: guard_shell.py; base-tools: guard_basetools.py).
script-faults (owner 2026-11-25; 2026-12-27: a guess never blocks): commands that fail the same way again and again. Rewritten where the fix is
known (python -c through a .bat shim, Git Bash /x arguments, bare java tools, a kit script's real path); denied when the shell cannot parse the
command; else run with a note (a folder or script that is not there, halved backslashes, a write that empties its file first, /tmp in python code).
The shim, MSYS, JDK and /tmp rules run on Windows only (guard is_win). ref-ok: PowerShell tool commands are parsed by pwsh (stdin, 10 s; missing = no error).
Usage: imported by crafty.lib.guard (registers its rules at import). Exit codes: none (library).
Sections: L23-392 commands · L394-487 agent id · L490-515 typed steps · L518-529 moved"""
import glob
import importlib.util
import json
import os
import re

from _kit import adapters, paths
from crafty.lib.guard import _HD_RX, drive_path, is_rooted, is_win
from crafty.lib.guard_localenv import _g
from crafty.lib.guard_shell import (  # noqa: F401  (moved; callers import it here)
    BASH_PARSED, _int, bare_kit_script, _join_path, _leaf_name, _ls, _split_path, _ulen, ansi_cr, bash_expansion, bash_parse, bash_words, ps_case_clash, ps_cmd_asts,
    ps_parse_error, py_code, py_real, py_shim, shell_var,
)


# ---- commands: shim quotes, bash -n, shell -Command payloads, MSYS path conversion, case-clashing agent scripts
_DOC_BODY = re.compile(_HD_RX)   # groups: 3 the opener's rest of line, 4 the body
_HD_PS1 = [re.compile(r'(?ms)(?<!>)>\s*["\']?(?P<f>[^\s"\'<>;&|]+\.ps1)["\']?\s*<<-?\s*(?P<q>[\'"]?)(?P<t>\w+)(?P=q)[^\n]*\n(?P<b>.*?)^\s*(?P=t)\s*$'),   # ref-ok: a heredoc writing a PowerShell script
           re.compile(r'(?ms)<<-?\s*(?P<q>[\'"]?)(?P<t>\w+)(?P=q)\s*(?<!>)>(?!>)\s*["\']?(?P<f>[^\s"\'<>;&|]+\.ps1)["\']?[^\n]*\n(?P<b>.*?)^\s*(?P=t)\s*$')]   # ref-ok: a heredoc writing a PowerShell script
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


def kit_path_part(code):
    """A python snippet that puts kitlib/<entry>/lib on sys.path and never kitlib itself: most modules there import _kit from kitlib.
    Not kitlib/<entry> (kitbag, devtools, guard_client ... import from there alone) nor pokey (browser does)."""
    m = re.search(r"""\bsys\.path\.(?:insert\(\s*\d+\s*,|append\()\s*r?['"]([^'"\n]*?kitlib)[\\/]+(?!(?:tests|pokey)\b)\w+[\\/]+lib[\\/]*['"]""", code or '')
    if not m or re.search(r"""kitlib[\\/]*['"]""", code):
        return None
    return (f"kit guard: only a part of kitlib is on sys.path, its modules import _kit: put '{m[1]}' there instead and import <entry>.lib.<module> (rule kit-path).")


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


def kit_part(path):
    """'' or the note for a kit part run as a script: <kit>/kitlib/<e>/lib/<x>.py has no start of its own, <e>.py runs its verbs."""
    m = re.match(r'(.*/kitlib/(\w+))/lib/\w+\.py$', os.path.abspath(path).replace('\\', '/'))
    entry = m and f'{m[1]}/{m[2]}.py'
    if not m or not os.path.isfile(path) or not os.path.isfile(entry):
        return ''
    with open(path, encoding='utf-8', errors='replace') as fh:
        if '__main__' in fh.read():
            return ''
    return f'{path} is a part of {entry} and does not start by itself: python -X utf8 {entry} --help lists the verbs'


def check_script_faults(a, verb=None):
    """Register-KitAdapter guard script-faults: rewrite, note or deny commands that fail the same way again and again; each names its fix."""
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
    notes = [tw] if (tw := next((t for c in py_src if (t := py_truncating_write(c) or kit_path_part(c))), None)) else []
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
    # the Bash tool and Git Bash on Windows change a command after bash -n passed (measured 2026-12-01)
    if win and is_bash:
        if _ulen(raw) > (b_max := _int('guard.bashMaxChars')):
            notes.append(f'kit guard: a {_ulen(raw)}-char Bash command (over {b_max}) can break in the Bash tool (unexpected EOF while looking for a matching quote): '
                         'if it does, check what ran, write the content with the Write tool and run a short command (script-fault sh-quote).')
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
            notes.append(r"""kit guard: the Bash tool turns \\ into \ before bash runs (heredoc bodies, '...', outside quotes, \\\\ in "..."): this call's code gets """
                         'one backslash: write it with the Write tool, then run the file (script-fault py-shell-source).')
        if ansi_cr(body):
            return (r"""kit guard: a $'\r' inside $(...) loses its CR in Git Bash, two in one "..." fail (eval: unexpected EOF while looking for a """
                    r"""matching paren; bash -n passes; a .sh file fails the same way): set cr=$'\r' before the $(...) and use "$cr", or tr -d '\r' """
                    '(script-fault sh-quote).')
    ms_ins, ms_from, ms_why = [], 0, None   # msys rewrite: each bad segment's place in the command (in order)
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
        # python -c code the shim breaks: the real python.exe runs it
        if py_r and (pc := py_code(words)) and _py_risky(pc):
            if s_at < 0 or not re.match(r'^python3?$', words[wi], re.I) or not (cw := cmd_word_at(seg, wi, s_at, st)):
                return shim_deny
            jv_ed.append((cw[0], cw[1], f'"{py_r}"', f'python here is a .bat shim that breaks python -c code: "{py_r}" runs it (script-fault py-shim-quote)'))
        # timeout <n> python | bash <file>: a killed python loses its buffered output (faults 2026-12-08: 'Bash returned no output')
        if (is_bash and s_at >= 0 and re.match(r'^((python[\d.]*|py)( |$)|(ba)?sh [^-])', ' '.join([leaf, *words[wi + 1:]])) and 'timeout' in [w.lower() for w in words[:wi]]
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
            if re.search(r'/work/agents/.+\.ps1$', ps_f, re.I) and os.path.isfile(ps_f):   # ref-ok: an agent's own PowerShell script
                with open(ps_f, encoding='utf-8-sig', errors='replace') as fh:
                    pe = ps_parse_error(fh.read())
                if pe:
                    return f'kit guard: {words[fi + 1]} does not parse ({pe}): fix it with the Edit tool, then run it (script-fault ps-parse).'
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
                for _ in range(64):   # up to the nearest folder that is there; '' past the root
                    pm_up = pm_up if not pm_up or os.path.isdir(pm_up) else _split_path(pm_up)
                if pm_up and _split_path(pm_up):   # a guess inside a real folder (a root: a made-up path, left to the shell)
                    pm_has = ', '.join(_ls(pm_up, True)[:15])
                    pm_rest = pm_abs.replace('\\', '/')[len(pm_up.replace('\\', '/')):].strip('/')   # one level deeper: repos under <ws>/<group>/ (faults 2026-12-08)
                    pm_real = [f"{pm_up.replace(chr(92), '/').rstrip('/')}/{c}/{pm_rest}" for c in _ls(pm_up, True) if os.path.isdir(os.path.join(pm_up, c, pm_rest))][:3]
                    notes.append(f"kit guard: {pm_dir} does not exist ({'it is at ' + ' or '.join(pm_real) if pm_real else pm_up + ' holds: ' + pm_has}) (script-fault path-missing).")
        if is_bash and re.match(r'^(python[\d.]*|py)$', leaf) and not pm_probe and not py_code(words):
            to_seg = re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", lambda q: q[0].replace('>', ' '), seg)   # a > in quotes is text
            py_arg = next((w for w in words[wi + 1:] if not w.startswith('-') and not re.match(r'^utf8$', w, re.I)
                           and not re.search(rf'>\s*["\']?{re.escape(w)}(?=["\'\s;&|)]|$)', to_seg)), '')   # a redirect's target is no script
            py_f = drive_path(py_arg.replace('\\', '/'))
            if s_at >= 0 and py_arg in words and (ks := bare_kit_script(py_f, cwd if cwd == cwd0 else '')) and (cw := cmd_word_at(seg, words.index(py_arg), s_at, st)):
                jv_ed.append((cw[0], cw[1], ks, f'{py_arg} is a kit script: {ks} runs (script-fault path-missing)'))   # step prompts name kit scripts bare after the first full path
            if (py_f.lower().endswith('.py') and ('/' in py_f or cwd and cwd != cwd0 and _alone(raw, raw.rfind(py_arg))
                                                       and not re.search(r'\|\||\|&|\$\(|`|(?<![&>|])[&|](?![&|>])', raw[:raw.rfind(py_arg)]))   # a bare name right after its cd (faults 2026-12-23); cd a || cd b, cd a &, cd a |: cwd unknown
                    and not re.search(r'[$*?~`]', py_f) and not _named_twice(raw, _leaf_name(py_f))
                    and not any(re.match(r'-(?:$|[bBdEiIOqsSuvx]*[mc])', w) for w in words[wi + 1:words.index(py_arg) if py_arg in words else len(words)])):
                py_abs = py_f if re.match(r'^[A-Za-z]:|^/', py_f) else (_join_path(cwd, py_f) if cwd and not is_rooted(py_f) else '')
                py_up = _split_path(py_abs) if py_abs else ''
                if py_abs and (part := kit_part(py_abs)):
                    notes.append(f'kit guard: {part} (script-fault kit-part).')
                if py_abs and py_up and os.path.isdir(py_up) and not os.path.isfile(py_abs):
                    near = [x for x in _ls(py_up, False) if x.lower().endswith('.py')][:10]
                    py_leaf = _leaf_name(py_f)   # one folder down: kitlib/kitbag.py -> kitlib/bossy/kitbag.py (retro tidy-20: 88 repeated denials)
                    deeper = [f"{py_f[:len(py_f) - len(py_leaf)]}{c}/{py_leaf}" for c in _ls(py_up, True) if os.path.isfile(os.path.join(py_up, c, py_leaf))][:3]
                    if (sk := re.match(r'^(.*)/skills/([^/]+)$', py_up.replace('\\', '/'))) and os.path.isfile(kl := f'{sk[1]}/kitlib/{sk[2]}/{py_leaf}'):
                        deeper.append(kl)   # skills/<s>/x.py -> kitlib/<s>/x.py (tidy-27: skills/crafty/crafty.py named no hint)
                    where = f"it is at {' or '.join(deeper)}" if deeper else f"{py_up} holds: {', '.join(near)}"
                    if len(deeper) == 1 and (part := kit_part(os.path.join(cwd or '', deeper[0]))):
                        notes.append(f'kit guard: python script {py_arg} does not exist: {part} (script-fault kit-part).')
                    elif len(deeper) == 1 and '/' in py_f and ' ' not in deeper[0] and s_at >= 0 and (cw := cmd_word_at(seg, words.index(py_arg), s_at, st)):
                        jv_ed.append((cw[0], cw[1], deeper[0], f'python script {py_arg} does not exist: {deeper[0]} runs (script-fault path-missing)'))   # one real script: run it, no round trip (38 denials 2026-12-18)
                    else:
                        notes.append(f"kit guard: python script {py_arg} does not exist ({where}) (script-fault path-missing).")
                if py_abs and py_up and not os.path.isdir(py_up) and (kb := re.match(r'^(.*/kitlib)/[^/]+/[^/]+\.py$', py_abs.replace('\\', '/'), re.I)) and os.path.isdir(kb[1]):
                    kl_hit = [f'{kb[1]}/{c}/{_leaf_name(py_f)}' for c in _ls(kb[1], True) if os.path.isfile(os.path.join(kb[1], c, _leaf_name(py_f)))][:3]   # kitlib/devtools/devtools.py -> kitlib/crafty/devtools.py (learny-11: 8 lookups)
                    if kl_hit:
                        notes.append(f"kit guard: python script {py_arg} does not exist (it is at {' or '.join(kl_hit)}) (script-fault path-missing).")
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
                kw = next(k for k, w in enumerate(words) if w not in ('do', 'then'))   # the prefix goes after the shell's own word
                if s_at >= 0 and not mount and (cw := cmd_word_at(seg, kw, s_at, st) if kw else (s_at,)):
                    ms_ins.append(cw[0])
                    if not ms_why:
                        ms_why = f'Git Bash would turn {bad[0]} for {leaf} into C:/Program Files/Git{ms_part}: MSYS_NO_PATHCONV=1 keeps it (rule msys-path)'
                    continue
                notes.append(f'kit guard: Git Bash rewrites the argument {bad[0]} for {leaf} (a Windows program) into C:/Program Files/Git{ms_part}: '
                             'export MSYS_NO_PATHCONV=1 first keeps it (rule msys-path).')
    if win and is_bash and re.search(r'(^|[\s;&|(])(python[\d.]*|py|node)(\.exe)?\s', raw, re.I) and re.search(r'[(=,\[]\s*r?[\'"]/tmp/', raw, re.I):   # arch-ok: the rule detects /tmp
        notes.append(r"kit guard: a /tmp path inside python or node code opens <drive>:\tmp, not Git Bash's /tmp (only a bare argument is converted): "   # arch-ok: hint text
                     f'put the file under {fix} <file> (script-fault posix-path).')   # arch-ok: matches agents' /tmp, writes none
    # an agent's own script about to run with $a / $A in one scope (the second spelling overwrites the first)
    for m in _AGENT_PS1.finditer(raw):
        sp = drive_path(m.group('p'))
        sp = sp if is_rooted(sp) else _join_path(cwd0, sp)
        if os.path.isfile(sp):
            with open(sp, encoding='utf-8-sig', errors='replace') as fh:
                cc = ps_case_clash(fh.read())[0]
            if cc:
                notes.append(f"kit guard: {m.group('p')}: {cc[0]} are ONE variable (PowerShell names are case-insensitive: the second overwrites the first): "   # ref-ok: an agent's own PowerShell script
                             'rename one to a full word (script-fault ps-case-clash).')
    if note := _repo_python(raw, cwd0):
        notes.append(note)
    if ps_py_rw is not None:
        return {'rewrite': ps_py_rw, 'why': f'python here is a .bat shim that breaks python -c code: "{py_r}" runs it (script-fault py-shim-quote)' +
                ''.join(f'; {n}' for n in notes)}
    if ms_ins or jv_ed:   # every edit, last first; at one place the jdk swap before the msys prefix
        out = rw
        eds = [(e[0], e[1], e[2], 0) for e in jv_ed] + [(at, 0, 'MSYS_NO_PATHCONV=1 ', 1) for at in ms_ins]
        for at, ln, txt, _o in sorted(eds, key=lambda e: (-e[0], e[3])):
            out = out[:at] + txt + out[at + ln:]
        why = [w for w in dict.fromkeys([ms_why] + [e[3] for e in jv_ed] + notes) if w]
        return {'rewrite': out, 'why': '; '.join(why)}
    if notes:
        return {'note': '\n'.join(notes)}
    return None


adapters.register('guard', 'script-faults', {'check': check_script_faults})


def _repo_python(raw, cwd):
    """A note when inline python run with the PC's own interpreter imports a module only the repo's venv holds, else ''."""
    m = re.search(r'(?:^|[;&|\n])[ \t]*python3?(?:\.exe)?[ \t]+(?:-X[ \t]+utf8[ \t]+)?(?:-c\s|-?[ \t]*<<)', raw)
    if not m:
        return ''
    cds = re.findall(r'(?:^|[;&|\n])[ \t]*cd[ \t]+["\']?([^\s;&|"\']+)', raw[:m.start() + 1])
    folder = drive_path(cds[-1]) if cds else cwd
    folder = folder if is_rooted(folder) else os.path.join(cwd, folder)
    for venv in ('.venv', 'venv'):
        for site in glob.glob(os.path.join(glob.escape(folder), venv, 'Lib', 'site-packages')) + glob.glob(os.path.join(glob.escape(folder), venv, 'lib', 'python*', 'site-packages')):
            for n in re.findall(r'(?m)(?:^|[;"\'])[ \t]*(?:import|from)[ \t]+([A-Za-z_]\w*)', raw[m.start():]):
                if (os.path.isdir(os.path.join(site, n)) or os.path.isfile(os.path.join(site, n + '.py'))) and importlib.util.find_spec(n) is None:
                    exe = os.path.join(folder, venv, 'Scripts/python.exe' if os.name == 'nt' else 'bin/python').replace('\\', '/')
                    return f"kit guard: '{n}' is not in this PC's Python; the repo's own has it: {exe} (script-fault repo-python)."
    return ''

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


_NO_NAME = re.compile(r"""(?im)(?:^|[;&|({\s"'])(?:export\s+|set\s+|\$env:)?["']?KIT_TRANSCRIPT\s*=|\b(?:unset|export\s+-n|env\s[^;&|\n]*-u)\s*(?:-v\s+)?["']?KIT_TRANSCRIPT\b|\benv\s+(?:-\S+\s+)*-(?:i\b|-ignore-env)|\bRemove-Item\s+(?:-\w+\s+)*env:\\?KIT_TRANSCRIPT""")
_DECIDE = re.compile(r"""\bbossy\.py["']?(?:\s+--?\w[\w-]*)*\s+["']?decide["']?\s+(?:--?Action[=\s]+)?["']?(record|answer|withdraw|rules)\b["']?((?:"(?:[^"\\]|\\.)*"|'[^']*'|[^"';&|\n])*)""", re.I)


def check_owner_word(a):
    """A crew agent's call that writes down a person's word (decide record / answer, rules -Text / -Approve / -Revoke / -PickRx), or that hides who
    calls from a verb which records it. The verbs refuse it too (_kit.decisions.crew_why): this one also holds where the call does not name its agent."""
    from crafty.lib.guard import split_command_segments, strip_docs
    raw = strip_docs(str(a.get('raw') or ''))   # a here-doc a shell reads stays, a note's text goes
    if not (a.get('hook') or {}).get('agent_id'):
        return None
    own = re.sub(rf"""(?i)KIT_TRANSCRIPT\s*=\s*['"]?[^\s'";]*[\\/]agent-{re.escape(str(a['hook']['agent_id']))}\.jsonl['"]?(?=\s|;|$)""", '', raw)   # its own name
    text = r'(?i)\s*(?:(?:grep|rg|git\s+(?:-C\s+\S+\s+)?(?:commit|log|grep))\s(?!.*(?<=\s)["\']?(?:-O|--open|--pre))|python\S*\s+(?:-X\s+utf8\s+)?\S*(?:bossy\.py["\']?\s+(?:board\s+msg|learn|decide\s+ask)|kitbag\.py["\']?\s+note\s+save)\s)'   # ref-ok: a search, a commit or a message text that only names it
    own = re.sub(r'''(?s)"(?:[^"\\]|\\.)*"|\$'(?:[^'\\]|\\.)*'|'[^']*'|\\.''', lambda q: '_' if q[0][0] == '\\' and q[0][1] in '"\'' else q[0].replace("\\'", '_') if q[0][0] == '$' else q[0], own)   # an escaped quote opens no text
    own = '\n'.join(re.sub(r""""(?:[^"\\`$]|\\.)*"|'[^']*'""", '""', s) if re.match(text, s) else s for s in split_command_segments(own, 'Bash'))
    if _NO_NAME.search(own) and re.search(r'\.py\b|\bpython', raw) and (re.search(r'\bdecide\b', raw) or not re.search(r'\bcompact\s+find\b', raw)):   # compact find asks for it where the guard named none
        return ('kit guard: KIT_TRANSCRIPT tells the kit which agent calls; the guard sets it, a crew agent never changes or clears it: run the command without that part (rule owner-word)')
    if not re.search(r'bossy\.py', raw):
        return None
    bare = re.sub(r"""=?"(?:[^"\\]|\\.)*"|=?'[^']*'""", lambda q: '""' if re.search(r'\s', q[0]) and not re.search(r'bossy\.py.$', q[0]) else q[0], raw)   # text that only names a call is none
    for m in _DECIDE.finditer(bare):
        verb, args = f'decide {m[1].lower()}', m[2]
        has = lambda *names: re.search(rf"(?i)(?<!\S)--?(?:{'|'.join(names)})(?![\w-])", args)
        said = verb == 'decide record' and not has('Rule') or verb == 'decide answer' and not re.search(r"""(?i)(?<!\S)--?Id[=\s]+["']?envfix-""", args) \
            or verb == 'decide rules' and has('Text', 'Approve', 'Revoke', 'PickRx', 'pick-rx')
        if said and not has('help', 'h'):
            return ("kit guard: a person's word is written down by the main session, which heard it, never by a crew agent. Need one: bossy.py decide ask, or board msg "
                    '-To coordinator with the words and where they were said; it passes you the id. Yours to run: decide record -Rule <id>, decide answer on an ENV-FIX '
                    '(rule owner-word)')
    return None


adapters.register('guard', 'owner-word', {'check': check_owner_word})


# ---- typed steps: what else the call does with a name
_RO_SEG = re.compile(r'(?m)(?:^|(?<=[;&|]))\s*(?:grep|egrep|rg|ls|cat|head|tail|wc|stat|git\s+(?:-C\s+\S+\s+)?(?:ls-files|log|show|diff|grep|status))\b(?![^;&|\n>]*--output\b)[^;&|\n>]*(?=[;&\n]|\|(?!\s*(?:xargs|while)\b)|$)')   # a shell step that only reads (no > / --output write, no | xargs / while after it)


def _named_twice(raw, leaf):
    """leaf is named twice outside read-only shell steps (an earlier step may write it), as a whole path part: no nm in tmp1inm6 or nm-old."""
    return len(re.findall(r'(?<![\w.-])(?:-[A-Za-z]{1,6})?' + re.escape(leaf) + r'(?![\w-])', _RO_SEG.sub('', raw))) > 1   # curl -sodata.json: a flag's own value


def _tests_dir(raw, d, cwd=''):
    """raw holds its own test -d / [ -d ] of folder d (a leading $VAR is read as its value, whole path parts compared); a loop var's test of other folders is no guard."""
    parts = d.rstrip('/').lower().split('/')
    for t in re.findall(r'(?:^|[\s;&|(!])(?:test|\[\[?)\s+(?:!\s+)?-[de]\s+("[^"\n]*"|\'[^\'\n]*\'|[^\s;&|)]+)', raw):
        t = re.sub(r'^\$\{?(\w+)\}?(?=/|$)', lambda m: shell_var('$' + m.group(1), raw) or m.group(0), t.strip('"\''))
        t = t.replace('\\', '/').rstrip('/')
        t = drive_path(t)
        at = t if not cwd or re.match(r'^([A-Za-z]:|/)', t) else _join_path(cwd, t)
        tp = t.lower().split('/')
        if parts[-1] in tp or (tp[-1] in parts and not os.path.isdir(at)):
            return True
    return False


def _alone(raw, at):
    """Only cd / export / VAR= run before raw[at:] (steps split on && || ; | & newline): no earlier step writes what it reads."""
    return at >= 0 and all(re.match(r'\s*(cd\s|export\s|\w+=\S*\s*$|$)', s) for s in re.split(r'&&|\|\||[;|\n]|(?<![<>])&(?!>)', raw[:at].rstrip())[:-1])   # 2>&1 / &> are redirects; rstrip: code opening on a new line (faults 2026-12-22)


# ---- moved: names now in other modules, loaded on first use (no import cycle)
_MOVED = {
    'crafty.lib.guard_basetools': ('base_mode', 'base_tool', 'check_base_tools', 'in_workflow', 'script_edit'),
}


def __getattr__(name):
    """old `guard_scripts.<name>` callers of the moved names keep working."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
