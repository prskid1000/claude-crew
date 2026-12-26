"""Guard rule base-tools: a shell command doing a base tool's job is denied with that tool; the case-clash check of an agent's
own script edits (moved from guard_scripts.py; guard_scripts re-exports the names).
Usage: imported by crafty.lib.guard (registers its rule at import). Exit codes: none (library).
Sections: L17-55 edits · L58-478 base tools · L481-870 small reads · L873-1345 check"""
import json, os, re, shlex, time

from _kit import adapters, paths
from _kit.config import setting
from _kit.params import param
from crafty.lib.guard import CD_WORDS, QUOTED_RX, _HS_RX, drive_path, is_rooted
from crafty.lib.guard_kill import KILL_HOW, kill_why
from crafty.lib.guard_pyread import py_script_miss
from crafty.lib.guard_scripts import _DOC_BODY, py_truncating_write
from crafty.lib.guard_shell import SCRIPT_SCAN_MAX_BYTES, _int, bare_kit_script, _join_path, _leaf_name, _num, _ulen, _var_path, bash_words, ps_case_clash


# ---- edits: Write / Edit / MultiEdit content of an agent's own script (case clash); only new problems count
def script_edit(path, tool_input):
    """Validate Write/Edit script targets against notebook overwrite or agent-script case-clash rules."""
    ti = tool_input or {}
    fp = str(ti.get('file_path') or '')
    if re.search(r'\.ipynb$', fp, re.I) and os.path.isfile(fp) and base_mode('notebook') == 'on':
        return (f"kit guard: Write / Edit of a notebook breaks its JSON cells: use {base_tool('NotebookEdit')}, e.g. NotebookEdit notebook_path <file> "
                'cell_id <id> new_source <code> (base-tool notebook; AGENTS.md "Base tools")')
    path = str(path or '')
    is_py = bool(re.search(r'\.py$', path, re.I) and re.search(r'/work/(agents|qa-runs)/', path.replace('\\', '/'), re.I))
    if not path or not (is_py or re.search(r'\.ps1$', path, re.I) and re.search(r'/work/agents/', path.replace('\\', '/'), re.I)):   # ref-ok: an agent's own PowerShell script
        return None
    old = ''
    try:
        if os.path.isfile(path) and not (is_py and os.path.getsize(path) >= SCRIPT_SCAN_MAX_BYTES):
            with open(path, encoding='utf-8-sig', errors='replace') as fh:
                old = fh.read()
        elif os.path.isfile(path):
            return None   # a large generated file: no scan on each edit
    except OSError:
        return None
    new = str(ti['content']) if ti.get('content') is not None else old
    eds = [ti] if ti.get('old_string') is not None else list(ti.get('edits') or [])
    for ed in eds:
        if not ed or ed.get('old_string') is None:
            continue
        o, nw = str(ed['old_string']), str(ed.get('new_string') or '')
        at = new.find(o)
        if at < 0:
            return None   # the tool itself refuses a missing old_string
        new = new.replace(o, nw) if ed.get('replace_all') else new[:at] + nw + new[at + len(o):]
    if is_py:
        return (None if py_truncating_write(old) else py_truncating_write(new)) or py_script_miss(path, new)   # only new problems count
    was, now = ps_case_clash(old, new)
    hit = [x for x in now if x.lower() not in {w.lower() for w in was}]
    if hit:
        return (f'kit guard: {path}: {hit[0]} are ONE variable (PowerShell names are case-insensitive: the second overwrites the first): rename one to a '   # ref-ok: an agent's own PowerShell script
                'full word ($appPath, $argList) (script-fault ps-case-clash)')
    return None


# ---- base tools: a shell command doing a base tool's job is denied with that tool (owner 2026-12-01, AGENTS.md "Base tools")
# guard.baseTools.<class>: on (default; lsp: warn) | warn | off; guard.baseTools.local.<Tool>: a local model proxy's tool; KIT_GUARD_BASETOOLS: all (tests)
_DEFERRED = ('webfetch', 'websearch', 'notebookedit', 'lsp', 'monitor', 'taskstop')


def base_mode(cls):
    """Return configured guard mode ('on' | 'warn' | 'off') for a base-tool class."""
    if os.environ.get('KIT_GUARD_BASETOOLS'):
        return os.environ['KIT_GUARD_BASETOOLS']
    m = str(setting(f'guard.baseTools.{cls}', '') or '').lower()
    if m in ('on', 'warn', 'off'):
        return m
    if cls in ('grep', 'glob') and os.environ.get('CLAUDE_CODE_ENTRYPOINT') == 'claude-desktop':
        return 'off'   # the desktop Code tab has no Grep / Glob tool: the shell is the only way (set the class 'on' to force)
    return 'warn' if cls in ('lsp', 'bigdiff') else 'on'


def base_tool(tool):
    """Resolve active base tool name (accounting for loopback proxy tool overrides)."""
    if re.match(r'^https?://(localhost|127\.[\d.]+|\[::1\])(:|/|$)', os.environ.get('ANTHROPIC_BASE_URL', ''), re.I) and (
            own := str(setting(f'guard.baseTools.local.{tool}', '') or '')):
        return own
    if tool.lower() == 'sql':   # the allowed MCP SQL tool by name (the hook matcher's mcp__*sql|query*), else the generic one
        for f in (os.path.join(paths.KIT_DIR, 'settings.local.json'), os.path.join(paths.KIT_DIR, 'settings.json'), os.path.expanduser('~/.claude/settings.json')):
            try:
                with open(f, encoding='utf-8') as fh:
                    allow = ((json.load(fh) or {}).get('permissions') or {}).get('allow') or []
            except (OSError, ValueError, AttributeError):
                continue
            names = [t for t in allow if isinstance(t, str) and re.fullmatch(r'mcp__[\w-]+__\w*(sql|query)\w*', t, re.I)
                     and not re.search(r'(?i)write|exec|insert|update|delete', t)]   # a write tool never stands in for the read-only one
            if names:
                return f"{sorted(names, key=lambda t: not t.lower().endswith('sql'))[0]} (project + env; read-only)"
        return 'the read-only SQL MCP tool (ToolSearch query "sql")'
    return f'{tool} (not in your tools: ToolSearch select:{tool})' if tool.lower() in _DEFERRED else tool


def in_workflow(hook):
    """Return True when agent session is running as a workflow step (cannot receive Monitor notifications)."""
    from crafty import guard_client
    return guard_client.in_workflow(str((hook or {}).get('agent_id') or ''), str((hook or {}).get('transcript_path') or ''))


def _wf_wait():
    """A workflow step's foreground wait slice (guard_client.wf_wait_sec: one bound for both guards)."""
    from crafty.guard_client import wf_wait_sec
    return wf_wait_sec(_int('guard.fgTimeoutMaxSec'))


_WAIT_VERBS = ((r'land\s+status', 'bossy.py land wait -Branch <kit/branch> -Agent <you>'), (r'decide\s+(?:list|show|status)', 'bossy.py decide wait -Id <id> -MaxMinutes 55'),
               (r'\bglab\s+(?:ci|mr)\b|\bgh\s+(?:run|pr\s+checks)\b|/pipelines\b|crafty\.py\S*\s+(?:pipes|mr)\b', 'crafty.py pipes -Mrs <repo!iid> -MaxMinutes 55'),
               (r'tracker\s+(?:show|get|status)', 'crafty.py tracker wait <id> <status> -MaxMinutes 55'), (r'envy\.py\S*\s+(?:status|list)', 'envy.py wait -Id <request> -Wait 55'),
               (r'deploy\s+(?:status|show)', 'bossy.py deploy watch -Env <env>'), (r'board\s+(?:show|inbox)', 'bossy.py board msg -To <agent> (the reply wakes you)'))
_KIT_LONG = (r'(?<!\.)\bpy(?:thon[\d.]*)?(?:\.exe)?["\']?(?:\s+-X\s+\S+)?\s+["\']?\S*kit_tests\.py(?![^;&|\n]*\s(?:-h|--help|--ask-full)\b)'
             r'|(?:crafty\.py\S*\s+(?:check|gate|pipes|tracker\s+wait)|bossy\.py\S*\s+(?:deploy\s+watch|land\s+wait|decide\s+wait|wake\s+wait))\b(?![^;&|\n]*\s(?:-h|--help)\b)'
             r'|envy\.py\S*\s+wait\b|phoney\.py\S*\s+acquire\b')
_LONG_RX = (rf'(?i)(?P<kit>{_KIT_LONG})|\bgradlew?(?:\.bat)?\s+(?!help\b)(?:[^;&|\n]*\s)?(?:build|test|assemble|check)\b'
            r'|\bmvnw?(?:\.cmd)?\s+(?:[^;&|\n]*\s)?(?:package|install|verify|test)\b|\b(?:npm|yarn|pnpm)\s+(?:run\s+)?build\b|\bng\s+build\b')


_NO_RESUME = (r'(?i)deploy|(?<![a-z])land(?:ing)?(?![a-z])|migrat|restore|rollback|rollout|backfill|publish|release|liquibase|flyway|alembic|terraform|pulumi|ansible|(?<![a-z])helm(?![a-z])|kubectl'
              r'|\bprisma\s+db\b|\bef\s+database\b|\bdb:|\b(?:mysql|mariadb|psql|sqlcmd|mongosh)\b')   # cut off half done: a workflow step's background run ends with the step
FG_WAIT_SEC = 600   # the timeout a kit wait asks for; Claude Code (seen from 2.1.352) moves a subagent's command to the background after 180 s at the latest


def _wait_verb(cmd):
    """G1: the kit wait verb for what a poll loop checks ('' none)."""
    return next((v for rx, v in _WAIT_VERBS if re.search(rx, cmd, re.I)), '')


def _short_call(cmd, ti, at):
    """A call bounded to guard.sleepMaxSec (the Bash timeout, or a timeout N wrapping the statement at offset at): a foreground wait that may
    stay (crew "Waits": <= 30 s)."""
    cap, t = _int('guard.sleepMaxSec'), ti.get('timeout')
    if isinstance(t, (int, float)) and 0 < t <= cap * 1000:
        return True
    w = re.search(r'(?:^|[;&|(\n])\s*timeout\s+(?:-\S+\s+)*(\d+)s?\s[^;&|\n]*$', cmd[:at])
    return bool(w) and int(w.group(1)) <= cap


def _dir_call():
    """The exact call that prints an agent's file path (the inline-code deny named '<crafty.py dir file>': 76 repeats, tidy-19)."""
    return f"python -X utf8 {paths.KIT_DIR.replace(chr(92), '/')}/kitlib/crafty/crafty.py dir -Agent <your RUN-ID> -Name <name>.py (prints the path)"


def _file_edit(code):
    """True for a program that writes back the file it read (guard log 12-21: 9 of 31 over the cap): read + replace + write, or one path opened for both."""
    if re.search(r'(?<!stdin)\.read\(|read_text\(', code) and re.search(r'(?<!stdout)\.write\(|write_text\(', code) and re.search(r'\.replace\(|\.index\(|re\.sub\(', code) or re.search(r"""\bopen\([^\n]*?['"]r[bt]?\+""", code):
        return True
    a = r"""((?:[^,()]|\([^()]*\))+?)"""
    rd = [*re.findall(r'\bopen\(\s*' + a + r"""\s*(?:,\s*(?:encoding|newline|errors|['"]r[bt]?['"])[^()]*)?\)""", code), *re.findall(r'(\w+|Path\([^()]*\))\.read_(?:text|bytes)\(', code), *re.findall(r'readFileSync\(\s*([^,()]+)', code)]
    wr = [*re.findall(r'\bopen\(\s*' + a + r"""\s*,\s*(?:mode\s*=\s*)?['"](?:[wa]|r[bt]?\+)""", code), *re.findall(r'(\w+|Path\([^()]*\))\.write_(?:text|bytes)\(', code), *re.findall(r'writeFileSync\(\s*([^,()]+)', code)]
    return bool({x.strip() for x in rd} & {x.strip() for x in wr})


def _inline_over(code, cap):
    """The cap an inline program breaks, as text ('' none): a scripted edit keeps the old cap (dec-raise-guard raised it for other code)."""
    n = _size(code)[0]
    return f'(cap {cap}: guard.inlineMaxLines)' if n - code.endswith('\n') > cap else '(it edits a file)' if n > 8 and _file_edit(code) else ''


def _inline_use(code, run):
    """(use, e.g.) of an over-cap program: an edit's is the Edit tool."""
    if _file_edit(code):
        return 'Edit (one call per change)', 'Edit file_path <file> old_string <exact text> new_string <new text>'
    return 'Write, then run the file', f'{_dir_call()}, Write the program there, then {run} <that path>'


def _usable(path):
    """An example's path with an open $name or a glob in it -> (its folder, the rest as a glob); else (path, '')."""
    m = re.match(r'([^$*?]+)/([^/$*?]*[$*?].*)$', path)
    return (m[1] + '/' * m[1].endswith(':'), re.sub(r'\$\{[^}]*\}|\$\([^)]*\)|\$(?:env:)?\w*', '*', m[2])) if m else (path, '')


def format_base_call(cls, p, cwd, head):
    """Format-KitBaseCall: the exact base-tool call for a denied command: its own pattern, paths and limits (retro tidy-13)."""
    av = list(p.get('args') or [])
    hl = f' head_limit {head}' if head else ''
    leaf, text = p.get('leaf') or '', p.get('text') or ''

    typed = dict(reversed([*zip(p.get('words') or [], bash_words(text.replace('\\', '/')))])) if p.get('ps') else {}   # its \ is no escape: the word as typed, the first of two alike

    def full(f):
        f = typed.get(f, f)
        f = drive_path(_var_path(str(f or '').strip('\'"'), p.get('raw') or ''))
        if f.startswith('$'):
            return f   # a variable the call computes: never joined to the folder
        try:
            return os.path.abspath(f if is_rooted(f) else _join_path(cwd, f)).replace('\\', '/')
        except (OSError, ValueError):
            return f
    if cls == 'grep':
        pat, pths, mode, flags = None, [], 'content', ''
        ext = leaf not in ('grep', 'findstr')
        ss = leaf in ('select-string', 'sls')
        ci, lit, i = ss, False, 0
        while i < len(av):
            x = av[i]
            if (re.match(r'^(-e|--regexp)$', x) or (ss and re.match(r'^-Pattern$', x, re.I))) and i + 1 < len(av):
                i += 1
                pat = av[i]
            elif ss and re.match(r'^-(Path|LiteralPath)$', x, re.I) and i + 1 < len(av):
                i += 1
                pths += [s.strip() for s in av[i].split(',') if s.strip()]
            elif ss:
                if re.match(r'^-List$', x, re.I):
                    mode = 'files_with_matches'
                elif re.match(r'^-CaseSensitive$', x, re.I):
                    ci = False
                elif re.match(r'^-SimpleMatch$', x, re.I):
                    lit = True
                elif not x.startswith('-'):
                    if pat is None:
                        pat = x
                    else:
                        pths.append(x)
            elif fm := re.match(r'^-([ABC])(\d*)$', x):
                nv = fm.group(2)
                if not nv and i + 1 < len(av):
                    i += 1
                    nv = av[i]
                flags += f' -{fm.group(1)} {nv or ""}'
            elif gm := re.match(r'^--(include|glob)=(.+)$', x, re.I):
                flags += f' glob "{gm.group(2).strip(chr(39) + chr(34))}"'
            elif re.match(r'^-g$|^--(include|glob)$', x) and i + 1 < len(av):
                i += 1
                flags += f' glob "{av[i].strip(chr(39) + chr(34))}"'
            elif re.match(r'^(-[mtTf]|--(max-count|type|type-not|exclude|exclude-dir|file))$', x):
                i += 1   # flags with a value: skip it
            elif x.startswith('-'):
                if re.match(r'^-[a-zA-Z]*i', x) or x.lower() == '--ignore-case':
                    flags += ' -i true'
                if re.match(r'^-[a-zA-Z]*l', x):
                    mode = 'files_with_matches'
                elif re.match(r'^-[a-zA-Z]*c', x):
                    mode = 'count'
                if re.match(r'^-[a-zA-Z]*[EP]', x):
                    ext = True
            elif pat is None:
                pat = x
            else:
                pths.append(x)
            i += 1
        if ss:
            if ci:
                flags += ' -i true'
            ext = True
            if lit:
                from _kit.host import _net_escape
                pat = _net_escape(pat or '')
        # grep's basic regex: \| \( \) are the operators, bare ( ) + ? { } literal; ripgrep reads them the other way round
        if not ext:
            pat = re.sub(r'\\([|(){}+?])|([(){}+?])', lambda m: m.group(1) if m.group(1) is not None else '\\' + m.group(2), pat or '')
        where, names = _usable(full(pths[0]) if pths else cwd.replace('\\', '/'))
        names = names.replace(' ', '?')   # a blank parts two globs
        if names.strip('*') and not re.search(r'[\w*?\]}]\.[\w*?{},]+$', names):   # maybe a folder: its files too
            names = f'{names} {names}/**'   # Grep takes no braces in braces
        flags += f' glob "{names}"' if names and ' glob "' not in flags else ''
        more = f' (+{len(pths) - 1} more path(s): one call each, or their folder)' if len(pths) > 1 else ''
        return f'Grep pattern "{pat or ""}" path "{where}" output_mode {mode}{" -n true" if mode == "content" else ""}{flags}{hl}{more}'
    if cls == 'glob':
        name = dir_ = None
        shell = False
        av = [x for x in av if not re.match(r'^\d*[<>]', x) and not (re.match(r'^\d+$', x) and re.search(rf'(^|\s){x}[<>]|[<>]&{x}\b', text))]   # 2>&1 (args 2, 1): no folder 2
        deep = leaf in ('find', 'fd', 'fdfind', 'locate') or bool(re.search(r'\s(-Recurse|-r|-R|--recursive|/s)\b', text, re.I))
        i = 0
        while i < len(av):
            x = av[i]
            if re.match(r'^-(i?name|i?path|Filter|Include)$', x, re.I) and i + 1 < len(av):
                i += 1
                name = av[i].strip('\'"')
            elif re.match(r'^-(Path|LiteralPath)$', x, re.I) and i + 1 < len(av):
                i += 1
                dir_ = av[i]
            elif re.match(r'^[-/]', x):
                pass
            elif re.search(r'[*?]', x):
                name, shell = x.strip('\'"'), True
            elif not dir_:
                dir_ = x
            i += 1
        if name is not None and (nm := re.match(r'^(.*)[\\/]([^\\/]*)$', name)):
            # a shell glob (ls T8 T8/*) is relative to the cwd, never to the other folder named: no T8/T8
            dir_ = nm.group(1) if shell or not dir_ or is_rooted(nm.group(1)) else f'{dir_}/{nm.group(1)}'
            name = nm.group(2)
        if not name:
            name = '*'   # ls -R: **/*; guard_client glob_rule lets a small folder list whole and answers a big one with its counts
        return f'Glob pattern "{"**/" if deep else ""}{name}" path "{full(dir_) if dir_ else cwd.replace(chr(92), "/")}"'
    if cls == 'read':
        f = next((x for x in av if not re.match(r'^[-+]', x) and not re.match(r'^\d+$', x) and not re.match(r'^\d+,\d+p$', x, re.I)), None)
        at, names = _usable(full(f))
        at, found = (at.rstrip('/') + '/<file>', f' (Glob pattern "{names}" path "{at}" names it)') if names else (at, '')
        off, lim = 1, 40
        # the end of a file: Read takes an offset, so the call names the file and the count (its line count - N + 1)
        if leaf == 'tail' or re.search(r'\s-Tail\s+\d', text, re.I):
            tm = re.search(r'(?:\s-n\s*|\s-|-Tail\s+)(\d+)\b', text, re.I)
            tn = int(tm.group(1)) if tm else 10
            return (f'Read file_path "{at}" offset <its line count - {tn - 1}> limit {tn} (the last {tn} lines; a growing log: offset = the last '
                    f'line you saw + 1){found}')
        if leaf in ('head', 'get-content', 'gc') and (hm := re.search(r'(?:\s-n\s*|\s-|-TotalCount\s+|-Head\s+|-First\s+)(\d+)\b', text, re.I)):
            lim = int(hm.group(1))
        elif leaf == 'sed' and (sm := re.search(r'(\d+),(\d+)p', text, re.I)):
            off, lim = int(sm.group(1)), int(sm.group(2)) - int(sm.group(1)) + 1
        elif head:
            lim = head
        return f'Read file_path "{at}" offset {off} limit {lim}{found}'
    return None


def split_shell_statements(text, tool):
    """Split-KitShellStatements: statements (; && || & newline), each a list of its pipeline's commands (|)."""
    out, cmds, sb, q, bash, piped = [], [], [], '', tool == 'Bash', False
    esc = '\\' if bash else '`'

    def end_cmd():
        t = ''.join(sb).strip()
        sb.clear()
        if t:
            cmds.append(t)

    def end_st():
        end_cmd()
        if cmds:
            out.append(list(cmds))
        cmds.clear()
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        nx = text[i + 1] if i + 1 < n else '\0'
        if q:
            if q == '"' and ch == esc:
                sb += [ch, nx]
                i += 2
                continue
            if ch == q:
                q = ''
            sb.append(ch)
        elif ch in '\'"':
            q = ch
            sb.append(ch)
        elif ch == esc:   # an escape, or a line continuation
            if nx not in '\n\r':
                sb += [ch, nx]
            i += 1
        elif ch == '#' and (not sb or sb[-1].isspace()):
            while i + 1 < n and text[i + 1] != '\n':
                i += 1
        else:
            last = sb[-1] if sb else '\0'
            if ch == '|':
                if nx == '|':
                    end_st()
                    i += 1
                    piped = False
                elif last == '>':
                    sb.append(ch)
                else:
                    end_cmd()
                    if nx == '&':
                        i += 1
                    piped = True
            elif ch == '&':
                if nx == '&':
                    end_st()
                    i += 1
                    piped = False
                elif nx == '>' or last in '><' or (not bash and not ''.join(sb).strip()):
                    sb.append(ch)   # 2>&1, &>, the & call operator
                else:
                    end_st()
                    piped = False
            elif ch == '\r':
                pass
            elif ch in ';\n':
                if not (ch == '\n' and piped and not ''.join(sb).strip()):
                    end_st()
                    piped = False
            else:
                sb.append(ch)
                if not ch.isspace():
                    piped = False
        i += 1
    end_st()
    return out


def free_step(p):
    """Return True if chain segment performs a read-only step exempt from guard.chainMaxSegments."""
    text, leaf, av = p.get('text') or '', p.get('leaf') or '', list(p.get('args') or [])
    if re.search(r'^\$\w+\s*=\s*(\'[^\']*\'|"[^"]*")$', text, re.I) or (leaf == '' and not re.search(r'\$\(|`', text)):
        return True
    if re.search(r'\$\(|`|[<>]\(', text) or re.search(r'(?<![<>-])(\d*|&)>>?\|?\s*(?!&|/dev/null|\$null|nul\b)[^\s|&;]', text, re.I):
        return False   # a substitution runs anything; 1>f, &>f write
    if leaf == 'git':
        gi = 0
        while gi < len(av) and av[gi].startswith('-'):
            gi += 2 if re.match(r'^-[Cc]$', av[gi]) else 1
        return gi < len(av) and av[gi].lower() in ('log', 'status', 'show', 'diff', 'rev-parse', 'ls-files', 'blame')
    if leaf == 'sed':
        return not [x for x in av if re.match(r'^(-[a-zA-Z]*i|--in-place)', x)]
    return leaf in ('ls', 'dir', 'pwd', 'cd', 'echo', 'printf', 'true', 'test', '[', 'grep', 'egrep', 'fgrep', 'sort', 'uniq', 'wc', 'cut', 'head', 'tail', 'tr', 'jq')


def big_git_hint(pre, gv):
    """git diff / show past the big-result line (44 agents to 12-17): (why, the narrower call) or None for named files."""
    sub, rest = gv[0], gv[1:]
    cut = rest.index('--') if '--' in rest else len(rest)
    paths, revs = rest[cut + 1:], [x for x in rest[:cut] if not x.startswith('-')]
    blob = next((x for x in revs if ':' in x and not re.match(r'^[A-Za-z]:[\\/]', x)), '')
    if sub == 'show' and blob:
        rev, _, path = blob.partition(':')
        return 'git show <rev>:<file> prints the whole file', f"{pre} grep -n '<pattern>' {rev} -- {path}, then {pre} show {blob} | sed -n '<from>,<to>p'"
    if paths and all(re.search(r'\.\w+$', x) and not re.search(r'[*?]', x) for x in paths):
        return None
    r = ''.join(f' {x}' for x in revs) + (f" -- {' '.join(paths)}" if paths else '')
    why = f"git {sub} {'of a folder or glob' if paths else 'with no path'} prints every changed file"
    m = re.fullmatch(r'(.+)\.\.\.(.+)' if sub == 'diff' else r'()([^.]+)', revs[0]) if len(revs) == 1 and len(paths) < 2 and not any(re.fullmatch('-[nSGOL]', x) for x in rest[:cut]) else None
    c = re.fullmatch(r'git(?: -C ((?:(?! -).)+))?(?: -c \S+)*', pre)   # another git option: the --stat hint
    if m and c:   # committed work: the whole diff in parts that each fit a result
        return why, (f"{_dir_call().split(' dir ')[0]} diff -Repo {shlex.quote(c[1] or '.')}{f' -Base {m[1]}' if m[1] else ''} -Head {m[2]}"
                     f"{f' -Path {shlex.quote(paths[0])}' if paths else ''} (lists its parts), then the same with -Part <n>")
    return (why,
            f'{pre} {sub} --stat{r}, then without --stat for one file of it')


_KIT_RX = re.compile(r'(^|[\\/])(skills|kitlib|workflows|tests)[\\/]([\w.-]+[\\/])*[\w.-]+\.(ps1|py|mjs)$', re.I)
_LIMIT = re.compile(r'^(head|tail|more|less|cat|nl|select-object|select|out-host|out-string|format-table|ft|format-list|fl)$', re.I)
_CODE_EXT = re.compile(r'\.(java|kt|kts|scala|ts|tsx|js|jsx|mjs|py|cs|go|rs|php|rb|swift|dart|vue)$', re.I)
_STDIN_PROG = re.compile(r'(^|[\s;&|(])(python[\d.]*|py|node|deno|bun|pwsh|powershell|bash|sh|zsh|perl|ruby|php)(\.exe)?(\s+-[\w-]+(\s+utf8)?)*(\s+-)?\s*(<<|$)', re.I)   # ref-ok: interpreters a typed command may feed
_HS_RUN = re.compile(r'\|\s*&?\s*(python[\d.]*|py|node|pwsh|powershell|bash|sh)\b|\b(Invoke-Expression|iex)\b|\[scriptblock\]::Create|-Command\s+\$', re.I)   # ref-ok: interpreters a typed command may feed
_TO_FILE = re.compile(r'(?<![\d&<>-])>>?\s*(?!&|/dev/null|\$null|nul\b)[^\s|&;]', re.I)
_WRITE_RX = re.compile(_TO_FILE.pattern + r'|\btee\b|\b(Set-Content|Add-Content|Out-File)\b|::(Write|Append)All', re.I)
_QUOTED = re.compile(QUOTED_RX)
_CD = re.compile(r'(?<![\w./-])(cd|pushd|popd)(?![\w./=-])')   # a cd anywhere in a call, also in braces or after a !
_UNIT = {'': 1, 's': 1, 'm': 60, 'h': 3600, 'd': 86400}
_TASK_OUT = re.compile(r'[\\/]tasks[\\/][\w-]+\.output$', re.I)   # the harness's background-command output
_REDIR = re.compile(r'\d*(?:<<<|>>|>|<)\s*(?:&\d+|"(?:\\.|[^"\\])*"|\'[^\']*\'|[^\s;|&]+)')


def sed_address(s):
    """The regex of a sed /regex/ address; '' none."""
    from crafty.lib.guard_rules import run_matches
    m = next(run_matches(s, [r'^\s*/(?=[^/])'], [r'\\.', r'[^/]'], '/'), None)
    return s[:m[1].start()].lstrip()[1:] if m else ''


def read_args(p):
    """(files, sed script) a read command names: redirect targets and sed's own script are no files (guard log 2026-12-21: hints named /dev/null, a sed script)."""
    w, out, script, i = bash_words(_REDIR.sub(' ', p['text'])), [], None, 0
    w = w[w.index(p['words'][p['at']]) + 1:] if p['at'] < len(p['words']) and p['words'][p['at']] in w else p['args']
    while i < len(w):
        x = w[i]
        if p['leaf'] == 'sed' and re.match(r'^(-e|-f|--expression|--file)$', x):
            script, i = w[i + 1] if i + 1 < len(w) else '', i + 2
            continue
        if not re.match(r'^[-+]', x) and not re.match(r'^\d+$', x):
            if p['leaf'] == 'sed' and script is None:
                script = x
            else:
                out.append(x)
        i += 1
    return out, script or ''


def _size(t):
    return t.count('\n') + 1, _ulen(t)


_NO_WRITE = ('a kit command (your role has no Write tool)', "crafty.py check -Dir <dir> -Step test -Tests <files>, crafty.py gate -Dir <dir> -Cmd '<cmd>' -Log <file>, "
             'or split the code into calls within the cap')


def agent_writes(agent_type):
    """False when agents/<type>.md lists tools without Write (a crew agent); the main session or an unknown type: True."""
    af = os.path.join(paths.KIT_DIR, 'agents', f'{agent_type}.md') if agent_type and re.match(r'^[\w-]+$', str(agent_type)) else ''
    try:
        with open(af, encoding='utf-8-sig') as fh:
            m = re.search(r'(?m)^tools:\s*(.+)$', fh.read(4000))
    except OSError:
        return True
    return not m or bool(re.search(r'\bWrite\b', m.group(1)))


# ---- small reads: a call made only of the forms below runs, its long reads cut; anything else keeps every deny (owner 2026-12-23: 1,768 denied calls in 24 h)
# an allow list, never a deny list: two reviews (revy-2383, revy-2387) walked 20 inputs past a list of what to refuse
_TOK = re.compile(r'''[ \t]*(?:(?P<op>&&|\|\||;|\||\n)|(?P<red>2>&1|2> ?/dev/null|> ?)|(?P<w>(?:[\w./:@%+=,*?!^-]|\$\?|'[^'\n]*'|"(?:[^"\\$`\n]|\\[^\n]|\$(?=[?"|)\s\\/.,:'\]^]))*")+))''')
_COUNT = re.compile(r'-(?:n ?)?(\d+)|--lines=(\d+)')
_NAME = r'[A-Z][A-Z0-9]?|[a-z]|WT|DIR|OUT|LOG|KIT|ROOT|REPO'   # names the shell and its programs give no meaning to (never PATH, IFS, HOME)
_VAR = re.compile(r'''(?:^|(?<=[;\n])|(?<=&&))[ \t]*(''' + _NAME + r''')=(["']?)([\w./:-]+)\2[ \t]*(?=;|\n|&&)''')
_KIT_VERBS = {'kitbag.py': 'note|cost|lint|budget|flow|paths|prose|shape|sections|naming|parity|state', 'bossy.py': 'board|audit|usage|decide|learn',
              'crafty.py': 'dir|checkpoint|config|prior|pipes|check|tracker', 'devtools.py': 'spec|brief'}

# read-only git verbs: what each of their arguments may be
_GIT_READS = {**dict.fromkeys(('log', 'status', 'show', 'diff', 'rev-parse', 'ls-files', 'merge-base', 'ls-tree', 'rev-list', 'show-ref'), r'(?s:.*)'),
              'grep': r'-[nioEFPwcHhlLsv]+|-[ABC]\d+|--cached|--|(?!-)(?s:.*)', 'blame': r'-[wsl]+|-L[\d,+]*|--|(?!-).*', 'check-ignore': r'-[vqn]+|--|(?!-).*',
              'branch': r'--show-current|-[arv]+|--list', 'worktree': r'list|--porcelain', 'tag': r'-l|--list'}


class _Unplain(Exception):
    """The call leaves the known forms: every deny stays."""


def _need(ok):
    if not ok:
        raise _Unplain


def _tokens(raw):
    """[[stage, ...], start, end, next operator] per statement; a stage: [(value, quoted, redirect)]."""
    names, quoted = {}, [x.span() for x in _SPANS.finditer(raw)]
    for m in _VAR.finditer(raw):   # NAME=<literal>, once each; its uses are read as the value
        _need(m.group(1) not in names and not any(a < m.start(1) < b for a, b in quoted))   # one value a name, never one set inside quotes
        names[m.group(1)] = m.group(3), m.end()
    text, back, i = [], [], 0   # text: raw with the variables' values; back: each char's offset in raw
    for m in re.finditer(r'\$(\w+)|\$\{(\w+)\}', raw):
        _need((len(raw[:m.start()]) - len(raw[:m.start()].rstrip('\\'))) % 2 == 0)   # \$W is no use of W
        v, since = names.get(m.group(1) or m.group(2), (None, 0))
        _need(v is not None and since <= m.start() and raw[:m.start()].count("'") % 2 == 0)   # used before it is set, it is empty
        text += raw[i:m.start()] + v
        back += list(range(i, m.start())) + [m.start()] * (len(v) - 1) + [m.end() - 1]   # a cut after the value goes after the variable
        i = m.end()
    text, back = ''.join(text) + raw[i:], back + list(range(i, len(raw) + 1))
    out, stages, cur, pos, start, end = [], [], [], 0, None, 0
    text = text.rstrip()
    while pos < len(text):
        m = _TOK.match(text, pos)
        _need(m is not None)
        pos, op = m.end(), m.group('op')
        if op == '|':
            _need(cur)
            stages, cur = stages + [cur], []
        elif op:
            if cur or stages:
                _need(cur)
                out.append([stages + [cur], start, end, op])
            stages, cur, start = [], [], None
        else:
            start, end = back[m.start()] if start is None else start, back[pos - 1] + 1
            w = m.group('w') or ''
            if re.fullmatch(r"""'[^']*'""", w):
                cur.append((w[1:-1], True, ''))
            elif re.fullmatch(r'"(?:[^"\\]|\\.)*"', w):
                cur.append((re.sub(r'\\([$`"\\])', r'\1', w[1:-1]), True, ''))
            else:
                _need(not ('"' in w and "'" in w) and not re.search(r'\\[$`"\\]', w))
                cur.append((re.sub(r'''['"]''', '', w), False, (m.group('red') or '').replace(' ', '')))
    if cur or stages:
        _need(cur)
        out.append([stages + [cur], start, end, ''])
    _need(sum(bool(re.match(r'\w+=', s[0][0][0][0])) for s in out) == len(names))   # an assignment _VAR did not record (after &&)
    return out


_LOOP = re.compile(r'\bfor[ \t]+([a-z]|[A-Z])[ \t]+in((?:[ \t]+[\w./:@=,+-]+){1,12})[ \t]*[;\n]\s*do[ \t\n]+((?:(?!\b(?:for|do|done|cd)\b).)*?)[;\n][ \t]*done(?=[ \t]*(?:$|;|\n|&&))', re.S)
_SPANS = re.compile(r'''\\.|'[^']*'|"(?:[^"\\]|\\.)*"''', re.S)


def _unroll(raw):
    """raw with each `for f in <typed words>; do ..; done` written out as its steps, for judging only: the call runs as typed."""
    names, quoted = set(), [x.span() for x in _SPANS.finditer(raw)]

    def steps(m):
        var, body = m.group(1), m.group(3)
        if any(a < m.start() < b for a, b in quoted):
            return m.group(0)   # quoted text is no loop
        names.add(var)
        _need(re.search(r'(^|[;\n]|&&)[ \t]*$', raw[:m.start()]) and not re.search(r'''['"\\]''', _SPANS.sub('', body)))   # an open quote: the loop ends elsewhere
        bare = _SPANS.sub(lambda q: re.sub(r'[;\n&|]', '_', q.group(0)), body)   # a quoted ; | & parts no command
        _need(not re.search(r'''(?:^|[;\n&|])[ \t]*[^\s;&|]*[$='"]''', bare))   # a command word is typed plain: no assignment, variable or quoted cd
        out = []
        for word in m.group(2).split():
            use = re.compile(rf'\$(?:{var}(?!\w)|\{{{var}\}})')
            for u in use.finditer(body):
                _need(body[:u.start()].count("'") % 2 == 0 and not body[:u.start()].endswith('\\'))
            out.append(use.sub(lambda _: word, body))
        return '; '.join(out)
    out = _LOOP.sub(steps, raw)
    for var in names:   # after its loop the name keeps the last word: a use or setting left over would be read wrong
        _need(not re.search(rf'(?<![\w-]){var}=|\$\{{?{var}(?!\w)', out))
    return out


def _opts(words, flags, valued=''):
    """(options, operands) of a stage; an option outside flags (a regex) or valued (letters taking the next word) leaves the known forms."""
    opts, rest, i = [], [], 0
    while i < len(words):
        x = words[i][0]
        if not x.startswith('-'):
            rest.append(words[i])
        elif valued and re.fullmatch(f'-[{valued}]', x):
            _need(i + 1 < len(words) and re.fullmatch(r'\d+', words[i + 1][0]))
            i += 1
            opts.append(f'{x} {words[i][0]}')
        else:
            _need(re.fullmatch(flags, x))
            opts.append(x)
        i += 1
    return opts, rest


_GREP = r'-[nioEFwcHhlsv]+|-[ABCm]\d+|--color=never'
_HEAD = r'-\d+|-n\d+|-c\d+|-q|--lines=\d+|--bytes=\d+'


def _globs(w):
    """An unquoted word the shell may expand to file names."""
    return not w[1] and bool(re.search(r'[*?]', w[0]))


def _count(opts, unit='n'):
    """Lines (or bytes: unit c) a head / tail keeps, None when it counts the other unit."""
    n = [int(m.group(1)) for x in opts if (m := re.fullmatch({'n': r'-(?:n ?|-lines=)?(\d+)', 'c': r'-(?:c ?|-bytes=)(\d+)'}[unit], x))]
    return n[-1] if n else None


_SED_P = re.compile(r'\d+(,\d+)?p(; ?\d+(,\d+)?p)*')


def _filter(words):
    """A later pipe stage that only filters its input: no file, no program. True when it also bounds it."""
    leaf, args = words[0][0], words[1:]
    _need(not any(_globs(w) for w in args))   # expanded, its names would be files to read
    if leaf in ('head', 'tail'):
        opts, rest = _opts(args, _HEAD, 'nc')
        _need(not rest)
        c = _count(opts, 'c')
        _need(c is None or _count(opts) is None)   # the last one counts
        return c <= git_cap_chars() if c is not None else (_count(opts) or 10) <= git_cap()
    if leaf in ('grep', 'egrep', 'fgrep'):
        _need(len(_opts(args, _GREP, 'ABCm')[1]) == 1)
    elif leaf == 'sed':   # line ranges only: any other script can write (w) or run (e)
        _need(len(args) == 2 and args[0][0] == '-n' and _SED_P.fullmatch(args[1][0]))
        return sum(max(1, int(b or a) - int(a) + 1) for a, b in re.findall(r'(\d+)(?:,(\d+))?p', args[1][0])) <= git_cap()
    elif leaf == 'tr':   # tr opens no file
        _need(not any(red for _, _, red in args))
    elif leaf == 'wc':
        _need(not _opts(args, r'-[lcw]+')[1])
        return True
    elif leaf == 'sort':
        _need(not _opts(args, r'-[nruhV]+|-k[\d,nr]+')[1])
    elif leaf == 'uniq':
        _need(not _opts(args, r'-[cdu]+')[1])
    elif leaf == 'cut':
        _need(re.fullmatch(r'-[cb][\d,-]+|-d ?. ?-f ?[\d,-]+', ' '.join(x for x, _, _ in args)))
    else:
        _need(False)
    return False


def _shallow(x):
    """At most two wildcard folders: a deeper glob walks a tree before it answers."""
    return sum(bool(re.search(r'[*?]', p)) for p in re.split(r'[\\/]', x)) <= 2


def _paths_of(words, cwd, made, seen, dirs=False):
    """The existing files (dirs: folders too) the words name, globs of * and ? expanded; none private, by its name or its link's target."""
    import glob
    from crafty.guard_client import private_name, secret_paths
    out, stores = [], secret_paths()
    _need(words)
    for x, quoted, _ in words:
        f = drive_path(x)
        f = os.path.abspath(f if is_rooted(f) else os.path.join(cwd, f))
        if re.search(r'[*?]', x):
            _need(not quoted and _shallow(x))
            hits = glob.glob(f, include_hidden=True)
        else:
            hits = [f]
        seen[0] += len(hits)
        _need(hits and seen[0] <= 3000)   # a call opens or walks 3000 names at most (the hook's 30 s)
        for h in hits:
            _need(not private_name(h, stores) and not private_name(os.path.realpath(h), stores) and (h in made or os.path.isfile(h) or dirs and os.path.isdir(h)))
        out += hits
    return out


def _span(f, a, b, tail=False):
    """Bytes of lines a..b of a file (tail: of its last b lines)."""
    size = os.path.getsize(f)
    with open(f, 'rb') as h:
        if tail:
            h.seek(max(0, size - 200000))
            return sum(map(len, h.read().splitlines(True)[-b:])) if b else 0
        n = 0
        for i, ln in enumerate(h, 1):
            if i > b or n > 1000000:
                break
            n += len(ln) if i >= a else 0
        return n


def _view_size(leaf, args, cwd, made, seen):
    """Bytes a cat / head / tail / sed -n prints; None: not known (a file this call writes)."""
    if leaf == 'sed':
        _need(len(args) >= 3 and args[0][0] == '-n' and _SED_P.fullmatch(args[1][0]) and not any(x.startswith('-') for x, _, _ in args[2:]))
        files = _paths_of(args[2:], cwd, made, seen)
        rs = [(int(a), int(b or a)) for a, b in re.findall(r'(\d+)(?:,(\d+))?p', args[1][0])]
        return None if set(files) & made else sum(_span(files[0], a, b) for a, b in rs) if len(files) == 1 else sum(map(os.path.getsize, files))   # sed counts lines across files
    opts, rest = _opts(args, r'-n' if leaf == 'cat' else _HEAD, '' if leaf == 'cat' else 'nc')
    files = _paths_of(rest, cwd, made, seen)
    kit = os.path.abspath(paths.KIT_DIR).lower() + os.sep
    _need(not any(re.search(r'\.(ipynb|png|jpe?g|gif|webp|bmp|pdf)$', f, re.I) or leaf == 'cat' and f.lower().startswith(kit) and _KIT_RX.search(f) for f in files))
    if leaf == 'cat':
        return None if set(files) & made else sum(map(os.path.getsize, files))
    c, n = _count(opts, 'c'), _count(opts)
    _need(c is None or n is None)   # the last one counts
    n = 10 if n is None else n
    if c is not None or set(files) & made:
        return (c if c is not None else n * 100) * len(files)
    return sum(_span(f, 1, n, leaf == 'tail') for f in files)


def _grep_size(args, cwd, made, seen):
    """Bytes of the files a grep opens (0: it prints a line a file at most); a folder: every file under it is walked, none private."""
    from crafty.guard_client import private_name, secret_paths
    import fnmatch
    inc = [x[10:] for x, _, _ in args if x.startswith('--include=')]
    _need(all(re.fullmatch(r'[\w.*?-]+', g) for g in inc))
    opts, rest = _opts([a for a in args if not a[0].startswith('--include=')], _GREP + r'|-[nioEFwcHhlsv]*r[nioEFwcHhlsv]*', 'ABCm')
    deep = any(re.fullmatch(r'-[a-zA-Z]*r[a-zA-Z]*', x) for x in opts)
    _need(rest and not _globs(rest[0]) and (len(rest) > 1 or deep))   # an expanded pattern names files
    files, stores = [], secret_paths()
    for f in _paths_of(rest[1:] or [('.', False, '')], cwd, made, seen, dirs=deep):
        if not os.path.isdir(f):
            files.append(f)
            continue
        for d, subs, names in os.walk(f):
            seen[0] += len(names) + len(subs)
            _need(seen[0] <= 3000)
            names = [n for n in names if not inc or any(fnmatch.fnmatch(n, g) for g in inc)]
            _need(not any(private_name(os.path.join(d, n), stores) or os.path.islink(os.path.join(d, n)) and private_name(os.path.realpath(os.path.join(d, n)), stores) for n in names))
            files += [os.path.join(d, n) for n in names]
    if len(files) <= 60 and any(re.fullmatch(r'-[a-zA-Z]*[cl][a-zA-Z]*', x) for x in opts):
        return 0
    return None if set(files) & made else sum(map(os.path.getsize, files))


def _names(leaf, args, cwd):
    """Names an ls or find prints, None: not counted (a find). No file is opened; a find never starts above several repos, the workspace or home."""
    import glob
    from crafty.guard_client import _child_repos
    if leaf == 'ls':
        _, rest = _opts(args, r'-[ladhtrS1FAp]+|--time-style=[\w+%:-]+|--color=never')
        n = 0
        for x, quoted, _ in rest or [('.', False, '')]:
            f = drive_path(x)
            f = f if is_rooted(f) else os.path.join(cwd, f)
            _need(quoted or _shallow(x))
            hits = glob.glob(f) if re.search(r'[*?]', x) and not quoted else []
            n += sum(1 if any('d' in o[0] for o in args if o[0].startswith('-')) or not os.path.isdir(h) else 1 + len(os.listdir(h)) for h in hits)
        return n
    i = next((k for k, a in enumerate(args) if a[0].startswith('-')), len(args))
    _need(not any(_globs(w) or re.search(r'\s', w[0]) for w in args))   # expanded or with a space: the words below would shift
    _need(re.fullmatch(r'(?: (?:-(?:max|min)depth \d+|-type [fd]|-i?(?:name|path) \S+|-not|-o|-m(?:min|time) [-+]?\d+))*', ''.join(f' {x}' for x, _, _ in args[i:])))
    ws = os.path.join(os.path.normcase(os.path.dirname(os.path.abspath(paths.KIT_DIR))), '')
    home = os.path.normcase(os.path.expanduser('~'))
    for x, _, _ in args[:i] or [('.', False, '')]:
        f = drive_path(x)
        f = os.path.abspath(f if is_rooted(f) else os.path.join(cwd, f))
        fc = os.path.join(os.path.normcase(f), '')
        _need(os.path.isdir(f) and not ws.startswith(fc) and not os.path.join(home, '').startswith(fc) and len(_child_repos(f)) <= 1)
    return None


def _kit_call(words, cwd, made):
    """python -X utf8 <kit>/kitlib/.../<entry>.py <a verb that reads, notes or checks>, its output maybe in a file (added to made)."""
    from crafty.guard_client import private_name
    vals = [x for x, _, red in words if not red]
    i = 2 if vals[0] == 'timeout' and len(vals) > 2 and vals[1].isdigit() else 0
    _need(re.fullmatch(r'python3?', vals[i]))
    i += 3 if vals[i + 1:i + 3] == ['-X', 'utf8'] else 1
    _need(len(vals) > i + 1)
    f = drive_path(vals[i])
    f = os.path.abspath(f if is_rooted(f) else os.path.join(cwd, f)).replace('\\', '/')
    verbs = _KIT_VERBS.get(f.rsplit('/', 1)[-1])
    _need(verbs and re.search(r'/kitlib/(bossy|crafty)/\w+\.py$', f) and os.path.isfile(f) and re.fullmatch(verbs, vals[i + 1]))
    _need(not re.search(r'(?i)kit_tests|deploy|--fix|--write|-Cmd\b|--delete|\bprune\b', ' '.join(vals[i + 2:])))
    for k, (x, _, red) in enumerate(words):
        if red == '>':
            _need(k + 1 < len(words) and not re.search(r'[*?]', words[k + 1][0]))
            o = drive_path(words[k + 1][0])
            _need(not private_name(o))
            made.add(os.path.abspath(o if is_rooted(o) else os.path.join(cwd, o)))


def _git_opens(x):
    """A git option that writes a file, runs a program or reads outside the repo, also shortened (--out); --oneline is none."""
    stem = x[2:].split('=')[0] if x.startswith('--') else ''
    return x.startswith('-O') or bool(stem) and any(f.startswith(stem) or stem.startswith(f) for f in ('output', 'ext-diff', 'textconv', 'open-files-in-pager', 'no-index'))


def read_plan(raw, cwd):
    """[(offset, lines, tail)]: where the call's long reads are cut (tail: a cut that tells itself what it hid), [] when it runs as typed; None: not made of the known forms only, so every deny stays."""
    try:
        cuts, made, shown, moved, seen, op = [], set(), 0, False, [0], ''
        typed, raw = raw, _unroll(raw)
        _need(len(raw) <= 4000)
        for stages, _, end, nxt in _tokens(raw):
            head, args = stages[0][0][0], stages[0][1:]
            prev, op = op, nxt
            runs = prev in ('', ';', '\n') or prev == '&&' and not moved   # no failed step skips it: only cd, export and NAME= before
            for st in stages[1:]:
                _need(not any(red == '>' for _, _, red in st))
            stages = [stages[0]] + [[w for w in st if not w[2]] for st in stages[1:]]
            _need(all(stages))
            bound = any([_filter(st) for st in stages[1:]])
            plain = [w for w in args if not w[2]]
            if head == 'cd':
                _need(len(stages) == 1 and len(args) == 1 and not args[0][2] and runs and not re.search(r'[*?]|^-', args[0][0]))
                to = drive_path(args[0][0])
                cwd = os.path.abspath(to if is_rooted(to) else os.path.join(cwd, to))
                _need(os.path.isdir(cwd))
                continue
            if re.fullmatch(rf'({_NAME})=[\w./:-]+', head) and not args:
                _need(runs and len(stages) == 1)
                continue
            if head == 'export':   # the crew's own name, before or after its cd
                _need(len(stages) == 1 and len(args) == 1 and re.fullmatch(r'CLAUDE_AGENT=[\w.-]+', args[0][0]))
                continue
            moved = True   # a cd after a command could be skipped by it
            _need(head == 'echo' or not any('$?' in x for st in stages for x, _, _ in st))
            if head in ('python', 'python3', 'timeout'):
                _kit_call(stages[0], cwd, made)
                continue
            _need(not any(red == '>' for _, _, red in args) and not stages[0][0][1])
            if head in ('echo', 'pwd', 'date'):
                _need(head == 'echo' or head == 'date' and all(re.fullmatch(r'-u|-I\w*|\+.*', x) for x, _, _ in plain) or not args)
                continue
            if head == 'git':
                i = 2 if plain[:1] and plain[0][0] == '-C' else 0
                _need(len(plain) > i and plain[i][0] in _GIT_READS and all(re.fullmatch(_GIT_READS[plain[i][0]], x) for x, _, _ in plain[i + 1:]) and not any(_git_opens(x) for x, _, _ in plain))
                if plain[i][0] == 'grep' and not bound and nxt not in ('&&', '||') and not any(re.fullmatch(r'-[a-zA-Z]*[clL][a-zA-Z]*', x) for x, q, _ in plain[i + 1:] if not q):
                    cuts.append((end, _int('guard.grepMaxLines') or 60, True))
                continue
            if head == 'wc':
                n = len(_paths_of(_opts(plain, r'-[lcwm]+')[1], cwd, made, seen))
                _need(bound or n <= _int('guard.globMaxHits'))   # a line a file
                continue
            if head in ('cat', 'head', 'tail', 'sed'):
                size = _view_size(head, plain, cwd, made, seen)
                shown += size or 0
                fits, lines = size is not None and shown <= git_cap_chars(), git_cap()
            elif head in ('grep', 'egrep', 'fgrep'):
                size = _grep_size(plain, cwd, made, seen)
                shown += size or 0
                fits, lines = size is not None and shown <= git_cap_chars(), _int('guard.grepMaxLines') or 60
            else:
                _need(head in ('ls', 'find'))
                n, lines = _names(head, plain, cwd), _int('guard.globMaxHits')
                fits = n is not None and n <= lines
            if not fits and not bound:
                _need(nxt not in ('&&', '||'))   # its exit code decides what runs next
                cuts.append((end, lines, False))
        _need(not cuts or raw == typed and '$?' not in raw)   # no place to cut inside a loop; a cut would change what $? says
        return cuts
    except (_Unplain, OSError, ValueError, IndexError):
        return None


def _short_view(text, leaf, files, raw, cwd, hit):
    """True: a cat / head / tail / sed -n beside a step read_plan does not know (a python run) still prints little, so it runs like it
    does among the known forms (read denies 12-26: the whole call was resent): the call's such views together under git_cap_chars(),
    no private file, and a file only read steps name (one the call writes first can grow past the size read now)."""
    other = ' '.join(s for s in re.split(r'[;&|\n]+', raw.replace('2>/dev/null', '')) if not re.match(r'\s*(cat|head|tail|sed\s+-n|grep|wc|ls)\b[^>]*$', s))
    if leaf not in ('cat', 'head', 'tail', 'sed') or any(_leaf_name(f) in other for f in files):
        return False
    try:
        words = next(iter(_tokens(text)))[0][0]
        size = _view_size(leaf, [w for w in words[1:] if not w[2]], cwd, set(), [0])
    except (_Unplain, OSError, ValueError, IndexError, StopIteration):
        return False
    hit['shown'] = hit.get('shown', 0) + (size or 0)
    return size is not None and hit['shown'] <= git_cap_chars()


# ---- check: the rule itself
def check_base_tools(a, verb=None):
    """Register-KitAdapter guard base-tools: a Bash / PowerShell command doing a base tool's job runs when it prints little, runs cut
    or with a capped wait when the guard knows that form (bypass mode), else is denied (or noted) with the tool's exact call."""
    hook = a.get('hook') or {}
    tool = str(hook.get('tool_name') or '')
    if tool not in ('Bash', 'PowerShell'):
        return None
    raw = str(a.get('raw') or '')
    ti = hook.get('tool_input') or {}
    bg = ti.get('run_in_background') is True or str(ti.get('run_in_background')).lower() == 'true'
    bash = tool == 'Bash'
    notes, hit, fg_max = [], {'deny': None}, _int('guard.fgTimeoutMaxSec')
    bypass = bash and str(hook.get('permission_mode') or '').lower() == 'bypasspermissions'   # a rewrite prompts in any other mode: the deny there
    plan = read_plan(raw, str(hook.get('cwd') or '') or os.getcwd()) if bash else None   # [] runs as typed, cuts need bypass mode, None: every deny stays
    known, new = plan is not None, {}   # new: changed input fields
    if plan and not bypass:
        plan = None if any(not told for _, _, told in plan) else []

    def say(cls, what, use, eg):
        if hit['deny']:
            return
        mode = base_mode(cls).lower()
        if mode == 'off':
            return
        if cls == 'inline' and not agent_writes(hook.get('agent_type')):   # revy: "Write, then run the file" named a tool it lacks (tidy-22)
            use, eg = _NO_WRITE
        if cls == 'monitor' and in_workflow(hook):
            fg = _wf_wait()
            use = 'a bounded foreground wait (you run as a workflow step: your turn end is your result, a Monitor notice never reaches you)'
            eg = f"Bash timeout {fg} bash -c 'until <done>; do sleep 2; done', then Read the output file, repeat"
        what = '' if eg.startswith(f'{use} ') and cls in ('read', 'grep', 'glob') and ' (a symbol: ' not in what else f'{what}: '   # the call says it
        part = '; nothing in this call ran: resend it without this part' if cls in ('read', 'grep', 'glob') and mode != 'warn' and len(split_shell_statements(raw, tool)) > 1 \
            and not re.search(r'\b(do|then)\b|\{', raw) else ''   # a loop or block left empty is a syntax error
        if cls in ('read', 'grep', 'glob') and (lp_ := _LOOP.search(raw)) and (hole := re.search(rf'\$\{{?{lp_[1]}(?!\w)\}}?', eg)):   # a loop's name is no path
            eg = f'{eg.replace(hole[0], lp_[2].split()[0])} (one call each: {", ".join(lp_[2].split())})'
        msg = f'kit guard: {what}use {use}, e.g. {eg}{part} (base-tool {cls})'
        if mode == 'warn':
            notes.append(msg)
        else:
            hit['deny'] = msg

    def cap_wait():
        """A foreground wait over the cap runs with the cap as its Bash timeout, whatever the call holds (every other rule still judges it): past it
        Claude Code moves the command to the background, it never stops it (195 of 195 in workflow steps, 2026-12-25). A shell timeout stays: lowered it would."""
        if not bypass or base_mode('monitor').lower() != 'on' or base_mode('timeout').lower() != 'on' or (wf and re.search(_NO_RESUME, raw)):
            return False
        if not new and not 0 < float(ti.get('timeout') or 0) <= fg_max * 1000:   # never raised
            new['timeout'] = fg_max * 1000
            notes.append(f"kit guard: timeout capped at {new['timeout']} ms; a longer run goes on in the background: {'Read its output file until it is done, it stops with your last answer' if wf else 'end your turn, its exit wakes you'}; known to be long: run_in_background (base-tool timeout)")
        return True
    if base_mode('kill').lower() != 'off' and (killed := kill_why(raw, not bash, str(hook.get('cwd') or ''))):
        say('kill', killed, base_tool('TaskStop'), KILL_HOW)
    wf = in_workflow(hook)
    w_max_l, w_max_c, code_max = _int('guard.writeMaxLines'), _int('guard.writeMaxChars'), _int('guard.inlineMaxLines')
    dbl = re.search(r'(?:[A-Za-z]:|/[A-Za-z])?[\\/][^\s\'"]*?\.claude[\\/]\.claude(?=[\\/\s\'"]|$)[^\s\'"]*', raw)
    if dbl and not os.path.exists(drive_path(re.sub(r'(\.claude[\\/]\.claude).*', r'\1', dbl.group(0), flags=re.S))):   # a kit path built as <workspace root>/.claude + <kit dir> (36x in one run); a real doubled folder passes
        fixed = re.sub(r'\.claude[\\/]\.claude', '.claude', dbl.group(0)).replace('\\', '/')
        fixed = re.sub(r'^/([A-Za-z])/', lambda m: m.group(1).upper() + ':/', fixed)
        say('kit-path', f'{dbl.group(0)} doubles .claude (the kit folder is <kit>, never <kit>/.claude)', 'the kit path itself', fixed)
    for wk in re.finditer(r'(?:[A-Za-z]:|/[A-Za-z])[\\/][^\s\'"]*?[\\/]\.claude(?=[\\/]kitlib[\\/][\w\\/.-]+\.py)([\\/][\w\\/.-]+\.py)', raw):   # a relative kit path made absolute under a product repo (7 steps, 12-21)
        if not os.path.exists(drive_path(wk.group(0))) and os.path.isfile(str(paths.KIT_DIR) + wk.group(1).replace('\\', '/')):
            fixed = str(paths.KIT_DIR).replace('\\', '/') + wk.group(1).replace('\\', '/')
            say('kit-path', f'no {wk.group(0)}: the kit is not under that folder', 'the kit path itself', fixed)
            break
    # heredocs (Bash) and here-strings (the other tool): a body written to a file is Write's, a body fed to an interpreter is a file to run
    for hd in re.finditer(r'(?ms)^([^\n]*?)<<-?\s*([\'"]?)(\w+)\2([^\n]*)\n(.*?)^\s*\3\s*$', raw):
        opn = hd.group(1) + ' ' + hd.group(4)
        n = _size(hd.group(5))
        if _WRITE_RX.search(opn):
            if n[0] > w_max_l or n[1] > w_max_c:
                say('write', f'a heredoc writes {n[0]} lines / {n[1]} chars (cap {w_max_l} / {w_max_c}: guard.writeMaxLines, guard.writeMaxChars)', 'Write',
                    'Write file_path <file> content <the text>')
        elif _STDIN_PROG.search(opn) and (over := _inline_over(hd.group(5), code_max)):
            say('inline', f'a {n[0] - 1}-line program on stdin {over}', *_inline_use(hd.group(5), 'python -X utf8'))
    for hs in re.finditer(r'(?s)@([\'"])\r?\n(.*?)\r?\n\1@', raw):
        n = _size(hs.group(2))
        if _WRITE_RX.search(raw):
            if n[0] > w_max_l or n[1] > w_max_c:
                say('write', f'a here-string writes {n[0]} lines / {n[1]} chars (cap {w_max_l} / {w_max_c})', 'Write', 'Write file_path <file> content <the text>')
        elif _HS_RUN.search(raw) and (over := _inline_over(hs.group(2), code_max)):
            say('inline', f'a {n[0]}-line here-string program {over}', 'Write, then run the file',
                'Write <file>.py, then python -X utf8 <file>')
    body = re.sub(_HS_RX, '""', _DOC_BODY.sub(r'<<doc\3', raw))
    loop_txt = re.sub(r'(?m)(^|\s)#[^\n]*', '', _QUOTED.sub('""', body))   # loop syntax only: comments and quoted text dropped
    loop_rx = r'(?is)(?<![-\w])(until|while)\b[^;{\n]*(;\s*do\b(?:(?!\bdone\b).)*?\bsleep\b|\{[^}]*?\bStart-Sleep\b)'
    loop_src = re.sub(r'(\b(?:ba)?sh(?:\.exe)?\s+-c\s+)(?:"((?:\\.|[^"\\])*)"|\'([^\']*)\')', lambda m: m.group(1) + (m.group(2) or m.group(3) or '').replace('\\"', '"'),
                      body)   # a bash -c script is code, in place; other quoted text is not
    loop_src = re.sub(r'(?m)(^|\s)#[^\n]*', '', _QUOTED.sub('""', loop_src))
    lp = re.search(loop_rx, loop_src)
    if not wf and lp and (not bg and not _short_call(loop_src, ti, lp.start()) or _wait_verb(loop_src)):   # G1: a poll loop
        fg = hook.get('agent_id') and re.search(_KIT_LONG, _wait_verb(loop_src), re.I)
        say('monitor', 'a poll loop (while / until + sleep)' + ('' if bg else ' in the foreground'), *('the kit wait', f'{_wait_verb(loop_src)} in the foreground, timeout {FG_WAIT_SEC * 1000}') if fg else ('one background wait',
            f"{_wait_verb(loop_src) or 'timeout 3300 bash -c ' + chr(39) + 'until <check>; do sleep 20; done' + chr(39)} with run_in_background true, then end your turn"))
    elif wf and not bg and re.search(loop_rx, loop_txt):   # a workflow step: bare loops only (its bounded slice is a quoted bash -c)
        say('monitor', 'a poll loop (while / until + sleep) in the foreground', 'a bounded foreground slice',
            f"Bash timeout {_wf_wait()} bash -c 'until <done>; do sleep 2; done', then Read the output file, repeat")
    no_text = re.sub(r'(\s-(?:m|-message|Text|Body|Notes|Title|Why|Reason)\s+)("[^"]*"|\'[^\']*\')', r'\1""', body)   # message operands name no command
    no_text = re.sub(r'"[^"]*"|\'[^\']*\'', lambda q: q.group(0) if not re.search(r'\s', q.group(0)) or (q.group(0)[0] == '"' and re.search(r'\$\(|`', q.group(0))) or re.search(
        r'(?i)(?:(?:^|[;&|(\n])\s*|(?:[-/]\w*c|-command|\beval)\s+)$', no_text[:q.start()]) else '""', no_text)   # quoted prose (a todo text) names no command; a command word, a -c / -Command / eval script or a "$(...)" substitution runs (12-23)
    if not bg and not wf and (long_ := re.search(_LONG_RX, no_text)) and not _short_call(no_text, ti, long_.start()):   # G2: a known long command
        if long_.group('kit'):   # a build in the same call keeps its own rule
            long_ = next((m for m in re.finditer(_LONG_RX, no_text) if not m.group('kit') and not _short_call(no_text, ti, m.start())), long_)
        if long_.group('kit') and hook.get('agent_id'):   # a subagent's turn stays open: its end with work open costs the coordinator a call (45% of its tokens, 2026-12-24)
            fg_max = FG_WAIT_SEC
            if ti.get('timeout') == fg_max * 1000:
                pass
            elif bypass and base_mode('monitor').lower() == 'on':
                new['timeout'] = fg_max * 1000
                notes.append('kit guard: waits here up to 3 min; moved to the background then: end your turn, its exit wakes you (base-tool monitor)')
            else:
                say('monitor', f'{long_.group(0).strip()} runs for minutes', 'a longer timeout', f'the same call with timeout {fg_max * 1000} (ms)')
        elif bypass and base_mode('monitor').lower() == 'on' and known:
            new.update(run_in_background=True, timeout=None)
            notes.append(f'kit guard: {long_.group(0).strip()} runs for minutes: started in the background; end your turn, its exit wakes you (base-tool monitor)')
        else:
            say('monitor', f'{long_.group(0).strip()} runs for minutes in the foreground', 'one background command',
                'the same call with run_in_background true and no timeout, then end your turn')
    sts = split_shell_statements(body, tool)
    seg_n, any_kit, slept = 0, False, 0.0
    kr = os.path.abspath(paths.KIT_DIR).replace('\\', '/').rstrip('/').lower() + '/'
    cwd_b = str(hook.get('cwd') or '') or os.getcwd()
    for st in sts:
        pipe = [c for c in (re.sub(r'^((do|then|else|elif|\{|\(|!)\s+)+', '', c, flags=re.I) for c in st)
                if c and not re.match(r'^(do|done|then|fi|else|elif|esac|\{|\}|\(|\))$', c, re.I)]
        if not pipe:
            continue
        parsed = []
        for c in pipe:
            w = bash_words(c)
            wi = 0
            while wi < len(w):   # $t = Get-Content ...: the command after the assignment
                if re.match(r'^\w+=|^(env|command|exec|nohup|time|sudo|&|\.|xargs)$', w[wi], re.I):
                    wi += 1
                elif re.match(r'^\$[\w:]+$', w[wi]) and wi + 1 < len(w) and re.match(r'^[+-]?=$', w[wi + 1]):
                    wi += 2
                else:
                    break
            to = 0.0   # GNU timeout wraps a command; Windows timeout /t waits
            if wi + 1 < len(w) and w[wi].lower() == 'timeout' and not re.match(r'^/[tT]$', w[wi + 1]):
                wi += 1
                while wi < len(w) and w[wi].startswith('-'):
                    if re.match(r'^-(k|s)$', w[wi], re.I):
                        wi += 1
                    wi += 1
                if wi < len(w) and (dm := re.match(r'^(\d+(\.\d+)?)([smhd]?)$', w[wi], re.I)):
                    to = float(dm.group(1)) * _UNIT[dm.group(3).lower()]
                    wi += 1
            leaf = re.sub(r'\.(exe|cmd|bat)$', '', re.sub(r'^.*[\\/]', '', w[wi]).lower()) if wi < len(w) else ''
            # a kit run: the script a program or interpreter starts is a kit file (never one named as an argument); python -X utf8 $D: $D set to one
            script0 = None
            if re.match(r'^(pwsh|powershell|python[\d.]*|py|node)$', leaf):   # ref-ok: interpreters a typed command may start
                script0 = next((x for x in w[wi + 1:] if not x.startswith('-') and not re.match('^(utf8|By' + 'pass|RemoteSigned|Unrestricted)$', x, re.I)), None)
            elif wi < len(w):
                script0 = w[wi]
            if (vm := re.match(r'^\$(\w+)$', script0 or '', re.I)) and (am := re.search(
                    r'\$' + vm.group(1) + r'\s*=\s*[\'"]([^\'"]*(skills|kitlib|workflows)[\\/][^\'"]*\.(ps1|py|mjs))[\'"]', raw, re.I)):
                script0 = am.group(1)
            # a shell -Command "& '<kit>/x' <plain args>": the script it calls, only when nothing else runs in it (tidy-11)
            if re.match(r'^(pwsh|powershell)$', leaf) and (sm := re.match(r'^\s*&\s*([\'"]?)([^\'"\s;|&]+\.ps1)\1(\s+[^;|&`$()]*)?$', script0 or '', re.I)):   # ref-ok: a typed launcher
                script0 = sm.group(2)
            # cd <dir> && python -X utf8 <rel kit script>: resolved from <dir>; a subshell's cd stays in it, popd goes back
            cd_arg = next((x for x in w[wi + 1:] if not x.startswith('-')), None)
            if re.match(rf'^({CD_WORDS})$', leaf, re.I) and cd_arg and not re.match(r'^\s*\(', st[0]):
                t = drive_path(_var_path(cd_arg, raw))
                try:
                    cwd_b = os.path.abspath(t if is_rooted(t) else os.path.join(cwd_b, t))
                except (OSError, ValueError):
                    pass
            elif re.match(r'^(popd|pop-location)$', leaf):
                cwd_b = str(hook.get('cwd') or '') or os.getcwd()
            if script0 and not _KIT_RX.search(script0) and re.match(r'^(python[\d.]*|py)$', leaf) and (ks := bare_kit_script(script0, cwd_b if cwd_b == (str(hook.get('cwd') or '') or os.getcwd()) else '')):   # no guess after a cd
                script0 = ks   # a bare kit entry name runs as its kitlib path (script-faults rewrites it)
            kit_run = False
            if script0 and _KIT_RX.search(script0):
                try:
                    kit_run = os.path.abspath(script0 if is_rooted(script0) else os.path.join(cwd_b, script0)).replace('\\', '/').lower().startswith(kr)
                except (OSError, ValueError):
                    kit_run = False
            any_kit = any_kit or kit_run
            parsed.append({'text': c, 'words': w, 'at': wi, 'leaf': leaf, 'args': w[wi + 1:], 'timeout': to, 'kit': kit_run, 'raw': raw, 'ps': tool != 'Bash'})
        seg_n += len([p for p in parsed if not free_step(p)])
        head = parsed[0]
        fed = bool([p for p in parsed[1:] if not _LIMIT.match(p['leaf'])])   # piped into a program: its input
        to_file = bool(_TO_FILE.search(pipe[-1]))
        st_text = ' | '.join(pipe)
        st_data = _QUOTED.sub('""', st_text)
        hm = re.search(r'\|\s*(?:head\s+(?:-n\s*)?-?|Select-Object\s+-First\s+)(\d+)', st_text, re.I)
        head_n = int(hm.group(1)) if hm else 0
        for p in parsed:
            if p['kit']:
                continue
            lf, av = p['leaf'], p['args']
            files = [x for x in av if not re.match(r'^[-+]', x) and not re.match(r'^\d+$', x)]
            # wait: a long sleep, a timeout wrapper, a poll loop, a followed log
            if not bg:
                sec = None
                if lf == 'sleep' and av and (sm := re.match(r'^(\d+(\.\d+)?)([smhd]?)$', av[0], re.I)):
                    sec = float(sm.group(1)) * _UNIT[sm.group(3).lower()]
                elif lf == 'start-sleep':
                    if mm := re.search(r'-m(illi\w*)?\s+(\d+)', p['text'], re.I):
                        sec = float(mm.group(2)) / 1000
                    elif sm := re.search(r'(?:-s\w*\s+)?(\d+(\.\d+)?)\s*$', p['text'], re.I):
                        sec = float(sm.group(1))
                elif lf == 'timeout' and (tm := re.search(r'/t\s+(\d+)', p['text'], re.I)):
                    sec = float(tm.group(1))
                slept += sec or 0   # the call's total: one bounded wait
                if sec is not None and sec > _int('guard.sleepMaxSec') and not (slept <= _wf_wait() and in_workflow(hook)):   # a step's own wait hint: 19 denied 12-21
                    say('monitor', f"a {_num(sec)} s sleep in the foreground (cap {_num(param('guard.sleepMaxSec'))} s: guard.sleepMaxSec)", 'a background wait',
                        (f'the kit wait verb in the foreground, timeout {FG_WAIT_SEC * 1000}, or the command itself' if hook.get('agent_id') else 'the kit wait verb or the command itself')
                        + ' with run_in_background true, then end your turn')
                if p['timeout'] > (fg_max if re.search(_KIT_LONG, p['text'], re.I) else _int('guard.fgTimeoutMaxSec')) and not cap_wait():
                    say('monitor', f"timeout {_num(p['timeout'])} s in the foreground (cap {_num(param('guard.fgTimeoutMaxSec'))} s: guard.fgTimeoutMaxSec)",
                        'a background wait', f"timeout {_int('guard.fgTimeoutMaxSec')}, or the same call with run_in_background true and no shell timeout, then end your turn")
                if ((lf == 'tail' and [x for x in av if re.match(r'^-[a-zA-Z]*[fF]|^--follow', x)])
                        or (re.match(r'^(get-content|gc|cat|type)$', lf) and re.search(r'\s-Wait\b', p['text'], re.I))):
                    say('monitor', 'a followed log in the foreground never ends', base_tool('Monitor'), 'Monitor with tail -f <log> | grep --line-buffered <pattern>')
            first_arg = next((x for x in av if not x.startswith('-')), '')
            if ((lf == 'claude' and [x for x in av if re.match(r'^(-p|--print)$', x, re.I)]) or (lf == 'codex' and first_arg.lower() in ('exec', 'e'))
                    or (re.match(r'^(gemini|cursor-agent)$', lf) and [x for x in av if re.match(r'^(-p|--prompt)$', x, re.I)])
                    or (lf == 'opencode' and av and av[0].lower() == 'run') or (lf == 'aider' and [x for x in av if re.match(r'^(-m|--message)', x, re.I)])):
                say('agent', f'{lf} runs another agent from the shell (no board, budget or report)', 'Agent', 'Agent subagent_type <crew type> prompt <brief>')
            if re.match(r'^(mysql|mariadb|mysqlsh)$', lf):
                sq = []
                for j, x in enumerate(av):
                    if re.match(r'^(-e|--execute|--sql)$', x, re.I) and j + 1 < len(av):
                        sq.append(av[j + 1])
                    elif em := re.match(r'^(-e|--execute=|--sql=)(.+)$', x, re.I):
                        sq.append(em.group(2))
                if [s for s in sq if re.match(r'^\s*\(?\s*(select|show|describe|desc|explain|with)\b', s, re.I)]:
                    say('sql', f'a {lf} CLI read', base_tool('SQL'), 'run_sql with project, env and the query (LIMIT <= guard.sqlMaxRows)')
            if re.match(r'^(curl|wget|invoke-webrequest|iwr|invoke-restmethod|irm|http|https|lynx|w3m)$', lf):
                url = next((x for x in av if re.match(r'^https?://', x, re.I)), None)
                um = re.match(r'^https?://([^/:?#]+)', url or '', re.I)
                host = um.group(1).lower() if um else ''
                if (re.match(r'^https?://([\w-]+\.)*(google|bing|duckduckgo|yahoo|yandex|baidu|startpage|brave|ecosia|qwant)\.[\w.]+/(search|html|\?|s\?|web)', url or '', re.I)
                        or re.search(r'^(html\.|lite\.)?duckduckgo\.com$|^search\.', host, re.I)):
                    say('websearch', 'a search engine fetched with the shell', base_tool('WebSearch'), 'WebSearch query <words>')
                elif (url and not re.search(r'^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[?::1)|\.(local|internal|lan)$', host, re.I)
                      and not re.search(r'/api(/|\?|$)|/v\d+(/|$)|\.json(\?|$)|/graphql|/rest/|/oauth|/token', url, re.I) and not fed and not to_file
                      and not [x for x in av if re.match(r'^(-H|--header|-u|--user|-X|--request|-d|--data.*|-F|--form|--json|-o|-O|--output|--remote-name.*|-I|'
                                                         r'--head|-w|--write-out|-b|--cookie|--oauth2-bearer|-T|--upload-file|--post-data|--post-file|-Headers|'
                                                         r'-Method|-Body|-OutFile|-Credential|-Authentication|-Token|-WebSession|-InFile|-Form)(=.*)?$', x)]):
                    say('webfetch', f'{lf} GETs a web page', base_tool('WebFetch'), f'WebFetch url {url} prompt <what you need>')
            # files: in-place edits, writes, reads, finds, searches
            read_in = [m.group(3).lower() for m in re.finditer(r'(?i)\b(Get-Content|gc|ReadAllText)\b[\s(]+(-\w+\s+)*[\'"]?([^\s\'")|,]+)', st_text)]
            nb = bool([x for x in files if re.search(r'\.ipynb$', x, re.I)])
            if ((lf == 'sed' and [x for x in av if re.match(r'^(-[a-zA-Z]*i|--in-place)', x)]) or (re.match(r'^(perl|ruby)$', lf) and [x for x in av if re.match(r'^-[a-zA-Z]*i', x)])
                    or (re.match(r'^g?awk$', lf) and re.search(r'-i\s+inplace\b', p['text'], re.I))
                    or (re.match(r'^(set-content|sc|out-file)$', lf) and [x for x in files if x.lower() in read_in])):   # the file it reads, written back
                if nb:
                    say('notebook', f'{lf} edits a notebook in place', base_tool('NotebookEdit'), 'NotebookEdit notebook_path <file> cell_id <id> new_source <code>')
                else:
                    say('edit', f'{lf} edits a file in place', 'Edit', 'Edit file_path <file> old_string <exact text> new_string <new text>')
            if re.search(r'::WriteAll\w*\(', st_data, re.I) and re.search(r'::ReadAll\w*\(', st_data, re.I):
                say('edit', 'ReadAllText + WriteAllText edits a file in place', 'Edit', 'Edit file_path <file> old_string <exact text> new_string <new text>')
            if re.match(r'^(echo|printf|write-output|set-content|sc|add-content|ac|out-file|tee)$', lf) and _WRITE_RX.search(st_data):
                lit = re.sub(r'\\n', '\n', '\n'.join(_QUOTED.findall(st_text)), flags=re.I)
                n = _size(lit)
                if lit and (n[0] > w_max_l or n[1] > w_max_c):
                    say('write', f'{lf} writes {n[0]} lines / {n[1]} chars (cap {w_max_l} / {w_max_c})', 'Write', 'Write file_path <file> content <the text>')
            code_arg = None
            if re.match(r'^(python[\d.]*|py|node|deno|bun|perl|ruby|php|bash|sh|zsh|pwsh|powershell)$', lf):   # ref-ok: interpreters a typed command may start
                code_arg = next((av[j + 1] for j in range(len(av) - 1) if re.match(r'^(-c|-e|--eval|-p|--print|-Command|-command|-r)$', av[j])), None)
            if code_arg and (over := _inline_over(code_arg, code_max)):
                say('inline', f'{lf} runs {_size(code_arg)[0]} lines of inline code {over}', *_inline_use(code_arg, lf))
            if p is not head:
                continue   # only a pipeline's own first command reads, finds or searches for you
            lsp_hit = (re.match(r'^(grep|egrep|rg|ag|ack|select-string|sls)$', lf)
                       and (re.search(r'--include=\S*\.(java|kt|ts|tsx|js|py|cs|go)|\s(-t|--type)[ =]?(java|kotlin|ts|js|py|cs|go)\b', p['text'], re.I)
                            or [x for x in files if _CODE_EXT.search(x)])
                       and re.match(r'^(\\b)?((class|interface|enum|def|function|func|fun|struct)\s+)?[A-Za-z_]\w{2,}(\\b|\\?\()?$', first_arg, re.I) and first_arg)
            lsp_use = f"{base_tool('LSP')} goToDefinition / findReferences"
            lsp_eg = 'filePath <file> line <n> character <n>'
            if re.match(r'^(find|get-childitem|gci|dir|ls)$', lf) and re.search(
                    r'-exec(dir)?\s+(e|f)?grep\b|\|\s*(xargs\s+(-\S+\s+)*)?(e|f)?grep\b|\|\s*(Select-String|sls)\b', st_data, re.I):
                # the exact call, its own pattern and folder (tidy-19: 122 repeats of a <regex> <dir> example); a bare | grep filters names
                if plan is not None:
                    continue
                gp = next((g for g in parsed[1:] if re.match(r'^((e|f)?grep|select-string|sls)$', g['leaf'])), None)
                where = format_base_call('glob', p, cwd_b, 0).split(' path ')[-1]   # "<the folder ls / find names>"
                if re.search(r'-exec(dir)?\s+(e|f)?grep\b|\|\s*xargs\s+(-\S+\s+)*(e|f)?grep\b', st_data, re.I):
                    say('grep', f'{lf} + grep searches file contents', 'Grep',
                        format_base_call('grep', gp, cwd_b, 0) if gp else f'Grep pattern "<regex>" path {where} output_mode content')
                else:
                    pat = next((x for x in (gp or {}).get('args', []) if not x.startswith('-')), '').strip('^$')
                    lit = gp and not {'-v', '--invert-match', '-A', '-B', '-C', '-e', '-f'} & set(gp['args']) and all(re.fullmatch(r'[\w.-]+', x) for x in re.split(r'\\?\|', pat))
                    name = '{' + re.sub(r'\\?\|', ',', pat) + '}' if re.search(r'\|', pat) else pat   # grep's a|b is Glob's {a,b}
                    say('glob', f'{lf} | grep filters file names', 'Glob', f'Glob pattern "**/*{name if lit else "<name part>"}*" path {where}')
                continue
            if to_file or (fed and not (lf == 'git' and all(_LIMIT.match(g['leaf']) or _sed_view(g) for g in parsed[1:]))):   # git | sed -n a,bp: a viewer, checked below
                if lsp_hit:
                    say('lsp', f'{lf} searches code for a symbol', lsp_use, lsp_eg)
                continue
            media = bool([x for x in files if re.search(r'\.(png|jpe?g|gif|webp|bmp|pdf)$', x, re.I)])
            rf, sed_s = read_args(p) if bash and not media else (files, '')
            opt = ' '.join(x for x in av if x not in rf)
            cm, lm = re.search(r'(-c\s*|--bytes=)(\d+)\b', opt), re.search(r'(-n\s*|--lines=|^-|\s-)(\d+)\b', opt)
            if (lf == 'tail' and rf and all(_TASK_OUT.search(x) for x in rf) and re.search(r'\b(until|sleep)\b', re.sub(r'(?m)(^|\s)#[^\n]*', '', raw))
                    and '+' not in opt and (not cm or int(cm.group(2)) <= 4000) and (not lm or int(lm.group(2)) <= 60)):
                rf = []   # the wait hint's own end: a capped tail of the waited-on task output (14 denied 12-21)
            cap = re.search(r'(\w+)=(?:\$\(|`)', p['text'])   # V=$(...): captured, not shown, unless the call prints $V
            if rf and not (cap and not re.search(r'\b(echo|printf|cat)\b[^;|&]*\$\{?' + cap.group(1) + r'\b', raw)) and (re.match(r'^(cat|head|tail|less|more|nl|get-content|gc)$', lf) or (not bash and lf == 'type')
                                                                   or (lf == 'sed' and [x for x in av if re.match(r'^-[a-zA-Z]*n', x)] and not [x for x in av if re.match(r'^(-[a-zA-Z]*i|--in-place)', x)])
                                                                   or (media and re.match(r'^(xxd|od|hexdump|base64|strings|pdftotext|pdfinfo|exiftool|identify)$', lf))):
                if plan is not None or _short_view(p['text'], lf, rf, raw, cwd_b, hit):
                    continue
                rm_ = sed_address(sed_s)   # a /regex/ address: find its line first
                eg = (f"Read file_path {files[0]}{' pages 1-5' if re.search(r'[.]pdf$', files[0], re.I) else ''}" if media
                      else format_base_call('grep', dict(p, leaf='rg', args=['-e', rm_, *rf]), cwd_b, 0) + ', then Read from that line'
                      if lf == 'sed' and rm_ else format_base_call('read', dict(p, args=rf), cwd_b, head_n))
                say('read', f"{lf} reads a file{' (image / PDF)' if media else ''}", 'Read', eg)
            quiet = bool([x for x in av if re.match(r'^(-[a-zA-Z]*q|--quiet)$', x)])   # a condition (if grep -q ...): the shell needs its exit code
            searches = bool(re.match(r'^(rg|ag|ack)$', lf) or (re.match(r'^(grep|egrep|fgrep|findstr|select-string|sls)$', lf) and (
                len(files) >= 2 or [x for x in av if re.match(r'^-[a-zA-Z]*[rR]|^--recursive$|^-Path$|^/[sS]$', x)])))
            if searches and not quiet and plan is None:
                say('grep', f"{lf} searches file contents{f' (a symbol: {lsp_use})' if lsp_hit else ''}", 'Grep', format_base_call('grep', p, cwd_b, head_n))
                continue
            if lsp_hit:
                say('lsp', f'{lf} searches code for a symbol', lsp_use, lsp_eg)
            if ((lf == 'find' and [x for x in av if re.match(r'^-(i?name|i?path|i?regex|iwholename|wholename)$', x, re.I)]
                 and not [x for x in av if re.match(r'^-(exec|execdir|ok|delete)$', x, re.I)]) or re.match(r'^(fd|fdfind|locate)$', lf)
                    or (lf == 'ls' and bash and [x for x in av if re.search(r'[*?]', x) or re.match(r'^-[a-zA-Z]*R|^--recursive', x)])
                    or (lf == 'dir' and re.search(r'\s/s\b', p['text'], re.I))
                    or (re.match(r'^(get-childitem|gci|ls|dir)$', lf) and not bash and re.search(r'\s-(Recurse|r|Filter|Include)\b|[*?]', p['text'], re.I))):
                if plan is None:
                    say('glob', f'{lf} finds files', 'Glob', format_base_call('glob', p, cwd_b, 0))
            if lf == 'git' and not any(_git_limited(g) for g in parsed[1:]):
                gi = 0
                while gi < len(av) and av[gi].startswith('-'):
                    gi += 2 if re.match(r'^-[Cc]$', av[gi]) else 1
                gv, pre = av[gi:], ' '.join(['git'] + av[:gi])
                if gv[:1] == ['log'] and not re.search(r'(^|\s)(-n\s*\d+|-\d+|--max-count\b|--since\b|--after\b|-L\b|--count\b)|(?:^|\s)(?!-)[^\s=]*[^\s/=]\.\.\.?[^\s/.]|--format=%H\s*$', p['text']):   # a range word (main..x), not a path or option value
                    say('bigout', 'git log with no count or range prints the whole history (git results over the big-result line in 32 agents)', 'a count or a range',
                        f'{pre} log -n 20 --oneline [-- <path>], or {pre} log --oneline <base>..<head>')
                elif gv[:1] in (['diff'], ['show']) and not [x for x in gv if re.match(r'^(--(stat|shortstat|numstat|name-only|name-status|dirstat|summary|no-patch|quiet|exit-code|check)\b|-s$)', x)]:
                    big_git = big_git_hint(pre, gv)
                    if big_git:
                        say('bigdiff', big_git[0], 'the narrower call first', big_git[1])
                        hit['wide'] = len(notes) - 1, big_git
                    base_ = re.sub(r'[\s;]+$', '', raw)   # a rewrite prompts outside bypass mode: the note alone there; named files too (revy: 7k-token diffs of 2-3 files, usage -Context 12-21)
                    if (base_mode('bigdiff').lower() == 'warn' and bash and not to_file and '<<' not in raw and not re.search(r'[&\\]$', base_)
                            and str(hook.get('permission_mode') or '').lower() == 'bypasspermissions' and not re.search(r'(^|\s)#', _QUOTED.sub('""', base_.splitlines()[-1]))):
                        gc, hit['grp'] = git_cap(), hit.get('grp') or st is not sts[-1]   # an earlier statement (git diff a; git diff b): the whole call is capped (revy 12-23: 6.6k)
                        hit['cap'], hit['n'] = (f'{{ {base_}\n}}' if hit['grp'] else base_) + f' | head -n {gc} | head -c {git_cap_chars()}', gc   # chars too: 177 long diff lines were 5.4k tokens (revy 12-23)
                        hit['more'] = ('more: one diff per call; the cap covers the whole call, so a later command may be cut or missing: run it alone' if hit['grp']
                                       else '' if big_git else f'more: the same call | sed -n {gc + 1},{2 * gc}p')
                        if st is sts[-1]:   # the last statement alone: the fallback when the group cannot run
                            hit['last'] = (f'{base_} | head -n {gc} | head -c {git_cap_chars()}', '' if big_git else f'more: the same call | sed -n {gc + 1},{2 * gc}p')
                    elif bash and len(pipe) > 1 and not big_git and not to_file:   # a prompting mode: the note alone
                        say('bigdiff', f'the pipe keeps more than {git_cap()} lines (usage.context.bigResultTokens)', 'a smaller range', f'| sed -n 1,{git_cap()}p')
    # how long and how chained: one short call per step (owner 2026-12-01: 38 of 53 commands over 7,000 chars failed)
    t_max = fg_max
    tv = ti.get('timeout')
    if not bg and tv is not None and float(tv) > t_max * 1000 and not any_kit and not cap_wait():
        say('timeout', f'a {round(float(tv) / 1000)} s foreground timeout (cap {t_max} s: guard.fgTimeoutMaxSec)', 'run_in_background',
            f'timeout {t_max * 1000} (ms); longer: the same call with run_in_background true and no timeout, then end your turn')
    seg_max, c_max = _int('guard.chainMaxSegments'), _int('guard.cmdMaxChars')
    if seg_max and seg_n > seg_max:
        say('chain', f'{seg_n} changing commands in one call (cap {seg_max}: guard.chainMaxSegments; ls, echo, grep, git log are free)', 'separate tool calls', f'at most {seg_max} changing steps per Bash call')
    if c_max and _ulen(raw) > c_max and not any_kit:
        say('chain', f'a {_ulen(raw)}-char command (cap {c_max}: guard.cmdMaxChars)', 'separate tool calls, file content via Write',
            'one call per step; long code: Write a file, run it')
    if hit['deny']:
        return hit['deny']
    lead = m.end() if (m := re.match(r'''\s*cd\s+(?:"[^"]*"|'[^']*'|[^\s;&|"'()]+)\s*(?:&&|;|\n)\s*''', raw)) else 0   # a first cd stays outside the group: it moves the shell
    if '$' in raw[:lead] and '&&' in raw[:lead]:   # a cd that may fail would skip the whole group
        lead = 0
    if known and not re.search(r'\b(python3?|timeout)\b', raw):   # cat, sed and grep only read: head may end them early
        seg_n = 0
    if hit.get('grp') and not seg_n and lead and not _CD.search(raw[lead:]):
        hit['cap'] = f"{raw[:lead]}{{ {hit['cap'][2 + lead:]}"
    elif hit.get('grp') and (seg_n or _CD.search(raw)):   # a changing step behind head could die mid-way; a grouped cd would not move the shell
        hit['cap'], hit['more'], hit['grp'] = *(hit.get('last') or (None, '')), False   # the plan's own cuts still apply
        say('bigdiff', 'a git diff / show before another statement prints in full', 'one diff per call', f'<the diff> | sed -n 1,{git_cap()}p')
    if hit.get('cap'):
        shown = f'first {hit["n"]} lines / {git_cap_chars()} chars shown'
        if hit['more']:
            notes.append(f'kit guard: {shown}; {hit["more"]}')
        else:   # one line: the cut, the narrower call
            at, (_, eg) = hit['wide']
            notes[at] = f'kit guard: {shown}; the rest: {eg} (base-tool bigdiff)'
    if plan and not hit.get('grp'):   # grp: the whole call is capped already
        base_ = out = re.sub(r'[\s;]+$', '', raw)
        for at, n, told in reversed(plan):
            out = f"{out[:at]} | {_told_cut(n) if told else f'head -n {n} | head -c {git_cap_chars()}'}{out[at:]}"
        if plan[-1][2] and plan[-1][0] == len(base_):   # the call's last step ends with its own exit code, not awk's: a failed grep is no 'no hits'
            out += '; (exit ${PIPESTATUS[@]: -2:1})'
        hit['cap'] = hit['cap'].replace(base_, out, 1) if hit.get('cap') else out
        if any(not told for _, _, told in plan):
            notes.append(f'kit guard: long output capped ({", ".join(str(n) for _, n, told in plan if not told)} lines, {git_cap_chars()} chars): more: Read / Grep with offset (base-tool read)')
    if bypass and not bg and not hit.get('cap'):
        hit['cap'] = _filed_cut(raw, hook)
    if hit.get('cap') or new:
        return {'rewrite': hit.get('cap'), 'set': new, 'why': _told_once(notes)}
    if notes:
        return {'note': _told_once(notes)}
    return None


def _told_once(notes):
    """The notes of one call: each line once, one narrower-diff hint; a note that says what was cut always stays."""
    out, hint = [], 'use the narrower call first'
    for n in notes:
        if n not in out and not (hint in n and any(hint in o for o in out)):
            out.append(n)
    return '\n'.join(out)


def _told_cut(n):
    """A pipe step that prints n lines (up to the char cap) and, only when it hid some, how many and how to see them."""
    return (f"awk '{{c+=length($0)+1}} NR<={n}&&c<={git_cap_chars()}{{print;k=NR}} NR==1&&!k{{print substr($0,1,{git_cap_chars()})\" ...(line cut)\"}} END{{if(NR>k)print \"kit guard: \"NR-k\" more lines not shown: "
            f"a narrower pattern or path, or the same call | sed -n \"k+1\",\"k+{n}\"p\"}}'")


_PY_LAST = re.compile(r'''(?:^|;|(?<!\\)\n|&&)[ \t]*(?P<run>python3?(?:[ ]+-X[ ]+utf8)?[ ]+(?:-c[ ]+(?:"(?:[^"\\]|\\.)*"|'[^']*')|"[\w./:$-]*work/agents/[\w./-]+\.py"|[\w./:$-]*work/agents/[\w./-]+\.py)(?:[ ]+(?:[\w./:=,@+-]+|"[^"`$\n]*"|'[^'\n]*'))*(?:[ ]+2>&1)?)\s*$''', re.S)
_TRACE = r'^[ |+]*(Exception Group )?Traceback \('
_FAILED = r'(^|[^A-Za-z_])(FAIL|FAILED|ERROR|BAD|REFUSED)([^A-Za-z_]|$)|(^|[^0-9])[1-9][0-9]* (failed|errors?)([^A-Za-z]|$)'


def _filed_cut(raw, hook):
    """A call that ends in inline python or an agent's own script: its output streams up to the caps while all of it goes to a file, named once
    the cap is hit (a stopped run too; kept 72 h, removed when all was shown). Then a failure (exit code, traceback) prints the rest; a clean
    run its last 5 lines and each FAIL line with the 5 after it. None: another form, or a call that could print a private file."""
    m = _PY_LAST.search(raw) if '<<' not in raw and len(raw) <= 8000 else None
    if not m or re.search(r'''["'`]|(?:^|\s)#[^\n]*$''', _QUOTED.sub('', raw[:m.start('run')])):   # inside a quote or a comment
        return None
    from crafty.lib.guard_localenv import private_read
    if private_read(raw, str(hook.get('cwd') or '')):   # its values never go to a file
        return None
    who = re.sub(r'[^\w-]', '', str(hook.get('agent_id') or hook.get('session_id') or 'main'))[:40]
    f = paths.kit_path('check-logs', create=True).replace('\\', '/').rstrip('/') + f'/inline-{who}-{time.time_ns() // 1000000}-{os.getpid()}.txt'
    n, chars = git_cap(), git_cap_chars()
    first = (f'{{c+=length($0)+1}} NR<={n}&&c<={chars}{{print;fflush();next}} NR==1{{print substr($0,1,{chars})" ...(line cut)"}} '
             '!t{t=1;print "kit guard: long output, all of it in "f": Grep or Read a range";fflush()}')
    rest = (f'{{a[NR]=$0;c+=length($0)+1}} NR<={n}&&c<={chars}{{k=NR}} /{_TRACE}/{{w=1}} /{_FAILED}/{{e=NR+5}} NR<=e{{s[NR]=1}} '
            'END{if(NR==k+0){system("rm -f \\""f"\\"");exit} for(i=k+1;i<=NR;i++)if(rc||w)print a[i];else if(s[i]||i>NR-5)print (length(a[i])>500?substr(a[i],1,500)" ...(line cut)":a[i]);else h++;if(h)print "kit guard: "h" lines not shown"}')
    awk = f'LC_ALL=C awk -v f="{f}"'
    return (f'{raw[:m.start("run")]}{{ {m.group("run")}\n}} | tee "{f}" | {awk} \'{first}\' && r=${{PIPESTATUS[0]}} || r=${{PIPESTATUS[0]}}; '
            f'[ -f "{f}" ] && {awk} -v rc=$r \'{rest}\' "{f}"; (exit $r)')


def git_cap():
    """Lines a git diff / show may print: usage.context.bigResultTokens at ~27 tokens a diff line (300 lines gave 5.4-6.2k-token results, usage -Context 12-22)."""
    return max(100, _int('usage.context.bigResultTokens') // 27)


def git_cap_chars():
    """Chars a git diff / show may print: usage.context.bigResultTokens at 3.5 chars a token (diff text measured 3.7, revy 12-23)."""
    return max(4000, _int('usage.context.bigResultTokens') * 7 // 2)


def _sed_view(g):
    """sed -n <a>,<b>p and nothing else (no in-place edit, no script): a viewer like head."""
    t = ' '.join(g['args'])
    return g['leaf'].lower() == 'sed' and bool(re.search(r'(^|\s)-n\b', t)) and not re.search(r'(^|\s)(-[a-zA-Z]*i|--in-place)', t) and all(
        re.fullmatch(r"['\"]?\d+(,\d+)?p(\s*;\s*\d+(,\d+)?p)*;?['\"]?", x) for x in g['args'] if not x.startswith('-'))


def _git_limited(g):
    """A pipe step after git that keeps <= git_cap() lines: grep / wc / awk, head / tail -n N, sed -n a,bp, select -First N (CTX-2: | head -n 2000 or | cat passed)."""
    lf, t, cap_n = g['leaf'].lower(), ' '.join(g['args']), git_cap()
    if lf in ('grep', 'wc', 'awk'):
        return True
    if lf in ('head', 'tail'):
        m = re.search(r'(?:^|\s)(?:-n\s*|--lines[=\s]|-)([+-]?)(\d+)\b', t)
        return not m.group(1) and int(m.group(2)) <= cap_n if m else not re.search(r'(^|\s)-c\b', t)   # default 10 lines; tail -n +N, head -n -N, -c bytes: no line count
    if lf == 'sed':
        rs = re.findall(r'(\d+)(?:\s*,\s*(\d+))?\s*p', t) if re.search(r'(^|\s)-n\b', t) else []
        return bool(rs) and sum(max(1, int(b or a) - int(a) + 1) for a, b in rs) <= cap_n   # 9,1p prints line 9
    m = re.search(r'-(?:First|Last)\s+(\d+)', t, re.I) if lf in ('select-object', 'select') else None
    return bool(m) and int(m.group(1)) <= cap_n
adapters.register('guard', 'base-tools', {'check': check_base_tools})
