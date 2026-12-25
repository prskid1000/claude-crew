"""Guard rule helpers: guard scope, Windows paths, bash words and shell variables, the python shim, Git Bash, parsers (moved from
guard_scripts.py; the rule modules import them from here, guard_scripts re-exports them).
Usage: imported by the guard rule modules (no CLI). Exit codes: none (library).
Sections: L17-484 helpers"""
import base64, json, os, re, time

from _kit import paths
from _kit.fmt import ps_num
from _kit.params import num as pnum
from _kit.proc import run_exe, which
from crafty.lib.guard import _git, drive_path, is_rooted, is_win


JSON_WALK_MAX_BYTES, SCRIPT_SCAN_MAX_BYTES = 4 << 20, 200000   # param-ok: a hook's parse cost bounds, not tunables


# ---- helpers: guard scope, Windows paths, bash words, the python shim, Git Bash, parsers
def _int(key):
    """Read integer parameter value via kit_param, rounded to nearest int (0 when unset)."""
    return int(round(pnum(key)))


def _num(v):
    """A number as the legacy kit printed it: 300.0 -> 300."""
    return ps_num(v, text=True)


def _ulen(s):
    """.NET string Length (UTF-16 units)."""
    return len(s.encode('utf-16-le')) // 2


def _u16_idx(s, off):
    """A .NET (UTF-16) offset into s as a Python index."""
    n = 0
    for i, ch in enumerate(s):
        if n >= off:
            return i
        n += 2 if ord(ch) > 0xFFFF else 1
    return len(s)


def _join_path(a, b):
    """Join-Path a b (OS separators throughout, unlike guard._jp: deny texts and _split_path read them)."""
    return (a or '').replace('/', os.sep).rstrip('\\/') + os.sep + (b or '').replace('/', os.sep).lstrip('\\/')


def _split_path(p):
    """Split-Path p (the parent, OS separators); '' above a root."""
    sep = os.sep
    p = (p or '').replace('/', sep)
    if re.match(r'^([A-Za-z]:)?[\\/]?$', p):
        return ''
    p = p.rstrip('\\/')
    i = p.rfind(sep)
    if i < 0:
        return ''
    up = p[:i]
    return up + sep if (not up or re.match(r'^[A-Za-z]:$', up)) else up


def _leaf_name(p):
    """Split-Path -Leaf."""
    return re.split(r'[\\/]', p.rstrip('\\/'))[-1]


def _ls(d, dirs):
    """Get-ChildItem -LiteralPath d -File / -Directory -Force: names in enumeration order."""
    try:
        with os.scandir(d) as it:
            return [e.name for e in it if (e.is_dir() if dirs else e.is_file())]
    except OSError:
        return []


def bare_kit_script(name, cwd):
    """<kit>/kitlib/<skill>/<name> for a bare entry script name (<skill>.py, kitbag.py, devtools.py) no file in cwd answers, else '' (prompts name pokey.py);
    a cwd inside a kit tree (a kit worktree) runs that tree's script, never the live clone's."""
    if not re.match(r'^\w+\.py$', name or '') or not cwd or os.path.exists(os.path.join(cwd, name)):
        return ''
    root, up = None, os.path.abspath(cwd)
    while up and not root:
        root = up if os.path.isfile(os.path.join(up, 'kitlib', 'bossy', 'kitbag.py')) else None
        up = '' if os.path.dirname(up) == up else os.path.dirname(up)
    kl = os.path.join(root or paths.KIT_DIR, 'kitlib')
    hit = [c for c in _ls(kl, True) if name in (f'{c}.py', 'kitbag.py', 'devtools.py') and os.path.isfile(os.path.join(kl, c, name))]
    return f"{kl.replace(chr(92), '/')}/{hit[0]}/{name}" if len(hit) == 1 and ' ' not in kl else ''


def _git_at(gw, cwd, win):
    """git [-C dir] <words>: (the folder it runs in, its words after -C dir)."""
    d = cwd
    if gw[:1] == ['-C'] and len(gw) > 1:
        d, gw = drive_path(gw[1]) if win else gw[1], gw[2:]
        d = d if is_rooted(d) else _join_path(cwd, d) if cwd else ''   # unknown base: no check
    return d, gw


def sha_miss(gw, cwd, win):
    """git [-C dir] show / diff / log / cat-file ... <hex sha>: (sha, dir) when the repo lacks that object (fatal: Not a valid object name, faults 2026-12-17), else None."""
    d, gw = _git_at(gw, cwd, win)
    if gw[:1] not in (['show'], ['diff'], ['log'], ['cat-file'], ['rev-parse'], ['merge-base'], ['rev-list'], ['diff-tree'], ['cherry-pick']) or not d or not os.path.isdir(d):
        return None
    if {'-e', '-q', '--quiet', '--verify', '--is-ancestor', '-t', '-s'} & set(gw):
        return None   # a probe: its exit code is the answer
    rest = gw[1:gw.index('--')] if '--' in gw else gw[1:]   # after --: paths
    for i, w in enumerate(rest):
        if (i and rest[i - 1] in ('-S', '-G', '--grep', '--author', '--committer', '-m')) or os.path.exists(os.path.join(d, w)):
            continue   # an option's value or a real path, not a rev
        for sha in re.findall(r'(?:^|\.\.\.?)([0-9a-f]{7,40})(?=$|[\^~:@{]|\.\.)', w):
            if not (re.search(r'\d', sha) and re.search(r'[a-f]', sha)):
                continue
            r = _git('-C', d, 'cat-file', '-e', sha, timeout=10)   # param-ok: hang bound
            if r.code != 0 and 'ambiguous' not in (r.err or ''):   # ambiguous: git lists the candidates itself
                return sha, d
    return None


def _rev_refs(gw, cwd, win):
    """git [-C dir] rev-parse ...: (dir, its words from rev-parse, refs); not rev-parse or a quiet probe (never fails loud): None."""
    d, gw = _git_at(gw, cwd, win)
    if gw[:1] != ['rev-parse'] or {'-q', '--quiet', '--'} & set(gw):
        return None
    gw = gw[:next((i for i, w in enumerate(gw) if re.match(r'^\d*[<>]', w)), len(gw))]   # > /dev/null, >> f: no ref
    opt_arg = {'--git-path', '--resolve-git-dir', '--prefix', '--default', '--show-object-format', '--since', '--until', '--after', '--before'}
    return d, gw, [w for k, w in enumerate(gw[1:], 1) if not w.startswith('-') and gw[k - 1] not in opt_arg and re.match(r'^[\w./-]+$', w)]


def rev_many(gw, cwd, win):
    """rev-parse --short / --verify with 2+ refs: those refs (git takes one there: fatal: Needed a single revision, faults 2026-12-09), else []."""
    r = _rev_refs(gw, cwd, win)
    return r[2] if r and len(r[2]) > 1 and any(w == '--verify' or w.startswith('--short') for w in r[1]) else []


def rev_miss(gw, cwd, win):
    """git [-C dir] rev-parse <ref>: (ref, dir, [refs it starts]) when the repo lacks the ref but has longer ones (a cut name), else None."""
    d, _, refs = _rev_refs(gw, cwd, win) or ('', [], [])
    if not refs or not d or not os.path.isdir(d):
        return None
    for ref in refs:
        if _git('-C', d, 'rev-parse', '--verify', '-q', ref, timeout=10).code == 0:   # param-ok: hang bound
            continue
        r = _git('-C', d, 'for-each-ref', '--format=%(refname:short)', 'refs/heads', 'refs/remotes', 'refs/tags', timeout=10)   # param-ok: hang bound
        near = [x for x in (r.out or '').splitlines() if x.startswith(ref) and x != ref][:8] if r.code == 0 else []
        if near:
            return ref, d, near
    return None


def _bash_word(text, at):
    """Parse one bash token starting at `at` with quotes stripped ($vars preserved) -> (value, next_index)."""
    sb, i, n = [], at, len(text)
    while i < n and not text[i].isspace() and text[i] not in ';|&<>()':
        ch = text[i]
        if ch == "'":
            j = text.find("'", i + 1)
            if j < 0:
                return None, n
            sb.append(text[i + 1:j])
            i = j + 1
        elif ch == '"':
            i += 1
            while i < n and text[i] != '"':
                if text[i] == '\\' and i + 1 < n and text[i + 1] in '"\\$`':
                    i += 1
                sb.append(text[i])
                i += 1
            if i >= n:
                return None, n
            i += 1
        elif ch == '\\' and i + 1 < n:
            sb.append(text[i + 1])
            i += 2
        else:
            sb.append(ch)
            i += 1
    return ''.join(sb), i


def close_paren(text, i):
    """The index of the ) that closes the ( at i (quotes skipped), -1 none."""
    n, q = 0, ''
    while i < len(text):
        ch = text[i]
        if ch == '\\' and q != "'":
            i += 1
        elif q:
            q = '' if ch == q else q
        elif ch in '\'"':
            q = ch
        elif ch in '()':
            n += 1 if ch == '(' else -1
            if not n:
                return i
        i += 1
    return -1


def bash_words(text, source=False):
    """Tokenize one bash command segment into unquoted values and original raw word slices."""
    out, i, text = [], 0, text or ''
    while i < len(text):
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text):
            break
        w, nx = _bash_word(text, i)
        if nx <= i:
            i += 1
            continue
        if w is not None:
            out.append(text[i:nx] if source else w)
        i = nx
    return out


def bash_expansion(word):
    """Return shell expansion marker present in raw word: '`', '$', or ''."""
    live = re.sub(r'\\[$`"\\]', '', re.sub(r"'[^']*'", '', word))
    return '`' if '`' in live else '$' if re.search(r'\$[\w{(?@*#!-]', live) else ''


def py_code(words, args=False):
    """Extract inline `-c` code string from a bare python/python3/py invocation, else None; args: the words after the code instead."""
    at = next((k for k, w in enumerate(words) if re.match(r'^py(thon[\d.]*)?(\.exe)?$', w, re.I)), -1)
    if at < 0:
        return None
    j = at + 1
    while j < len(words):
        w = words[j]
        if w == '-c':
            return words[j + 2:] if args else words[j + 1] if j + 1 < len(words) else None
        if w == '-m':
            return None
        if re.match(r'^-[XW]$', w):
            j += 1
        elif not w.startswith('-'):
            return None
        j += 1
    return None


_SHIM = {}


def py_shim():
    """Return pyenv-win .bat/.cmd python shim path on PATH, or '' if direct executable."""
    if 'v' not in _SHIM:
        ev = os.environ.get('KIT_PY_SHIM', '')
        if ev:
            _SHIM['v'] = '' if ev == '0' else ev
        else:
            p = which('python') or ''
            _SHIM['v'] = p if re.search(r'\.(bat|cmd)$', p, re.I) else ''
    return _SHIM['v']


def py_real():
    """Resolve real python.exe backing pyenv-win shim with 24 h cache (cache/python-exe.txt)."""
    if os.environ.get('KIT_PY_SHIM'):
        return os.environ.get('KIT_PY_REAL', '').replace('\\', '/')
    shim = py_shim()
    ver_f = os.path.join(os.environ.get('PYENV') or os.path.dirname(os.path.dirname(shim)), 'version')   # pyenv global: a switch changes the key
    ticks = str(os.stat(ver_f).st_mtime_ns // 100 + 621355968000000000) if os.path.exists(ver_f) else ''
    key = f'{shim}|{ticks}'
    pf = os.path.join(paths.kit_path('cache'), 'python-exe.txt')
    pc = []
    try:
        if time.time() - os.path.getmtime(pf) < 86400:
            with open(pf, encoding='utf-8-sig') as fh:
                pc = fh.read().splitlines()
    except OSError:
        pass
    if len(pc) >= 2 and pc[0] == key and os.path.exists(pc[1]):
        exe = pc[1]
    else:   # Get-Python: ask the shim
        exe = 'python'
        if shim:
            r = run_exe(shim, ['-c', 'import sys; print(sys.executable)'], timeout=30)   # param-ok: hang bound
            real = (r.out.splitlines() or [''])[-1].strip() if r.code == 0 else ''
            if real and os.path.exists(real):
                exe = real
    if exe == 'python' or not os.path.exists(exe):
        return ''
    if '|'.join(pc) != f'{key}|{exe}':
        try:
            os.makedirs(os.path.dirname(pf), exist_ok=True)
            with open(pf, 'w', encoding='utf-8') as fh:
                fh.write(f'{key}\n{exe}\n')
        except OSError:
            pass
    return exe.replace('\\', '/')


_GITBASH = {}


def git_bash():
    """Locate Git for Windows bash.exe (avoiding WSL System32 bash), or /bin/bash on POSIX."""
    if 'v' not in _GITBASH:
        if not is_win():
            _GITBASH['v'] = '/bin/bash'
        else:
            git = which('git') or ''
            up = os.path.dirname(os.path.dirname(git)) if git else ''
            cands = [os.path.join(d, *b, 'bash.exe') for d in (up, os.path.dirname(up)) for b in (('usr', 'bin'), ('bin',))] if git else []   # bin/ is a wrapper that starts usr/bin's (twice the time)
            _GITBASH['v'] = next((c for c in cands if os.path.exists(c)), '')
    return _GITBASH['v']


_AHEAD = {}


def bash_parse_ahead(text):
    """Start bash_parse(text) beside the rules that run before its answer is asked."""
    import threading
    box, _ = {}, _AHEAD.clear()
    if re.search(BASH_PARSED, text):
        _AHEAD[text] = (t := threading.Thread(target=lambda: box.update(v=bash_parse(text, True)), daemon=True), box)
        t.start()


BASH_PARSED = r'[\'"`(]|<<'   # other text cannot be cut off


def bash_parse(text, ahead=False):
    """Run `bash -n` syntax check bounded by guard.bashParseMs, returning first error line or ''."""
    if not ahead and text in _AHEAD:
        t, box = _AHEAD.pop(text)
        t.join()
        if 'v' in box:
            return box['v']
    exe = git_bash()
    if not exe:
        return ''
    t0 = time.monotonic()
    # igncr: a text pipe on Windows sends CRLF; bash wants LF
    r = run_exe(exe, (['-o', 'igncr'] if is_win() else []) + ['-n'], timeout=max(0.1, pnum('guard.bashParseMs') / 1000), stdin=text.replace('\r\n', '\n'))
    try:
        from _kit.params import add_elapsed
        add_elapsed('guard.bashParseMs', time.monotonic() - t0, failed=r.timed_out)
    except Exception:
        pass
    if r.timed_out or r.code in (0, 127):
        return ''
    first = next((ln for ln in r.err.splitlines() if ln.strip()), '')
    return re.sub(r'^.*?bash(\.exe)?: ', '', first, count=1, flags=re.I)


# ref-ok: PowerShell's parser (ParseInput) in pwsh checks PowerShell tool commands: texts in on stdin (base64 JSON), ASCII JSON out
_PS_SCRIPT = r'''
$q = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::In.ReadToEnd().Trim())) | ConvertFrom-Json
$auto = @('_', 'psitem', 'true', 'false', 'null', 'args', 'input', 'this', 'matches', 'error', 'lastexitcode', 'home', 'host', 'pid', 'pwd', 'psscriptroot', 'pscommandpath', 'myinvocation', 'psboundparameters', 'executioncontext', 'foreach', 'switch', 'ofs', 'sender', 'event', 'eventargs', 'profile', 'psversiontable', 'psitem', 'stacktrace', 'iswindows', 'islinux', 'ismacos', 'erroractionpreference', 'verbosepreference', 'progresspreference', 'warningpreference', 'informationpreference', 'confirmpreference', 'whatifpreference', 'pshome', 'shellid', 'nestedpromptlevel')
$res = [Collections.Generic.List[object]]::new()
foreach ($t in @($q.texts)) {
  $tokens = $null; $errs = $null; $ast = [System.Management.Automation.Language.Parser]::ParseInput([string]$t, [ref]$tokens, [ref]$errs)
  if ($q.op -eq 'parse') { $res.Add($(if (@($errs).Count) { "line $($errs[0].Extent.StartLineNumber): $($errs[0].Message)" } else { '' })); continue }
  if ($q.op -eq 'asts') { if (@($errs).Count) { $res.Add($null); continue }
    $res.Add(@(foreach ($c in @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true))) { $e0 = $c.CommandElements[0].Extent
      [ordered]@{ w = @($c.CommandElements | ForEach-Object { if ($null -ne $_.Value) { "$($_.Value)" } else { "$($_.Extent.Text)" } }); t0 = $e0.Text; s = $e0.StartOffset; e = $e0.EndOffset; amp = $c.InvocationOperator -eq [System.Management.Automation.Language.TokenKind]::Unknown } })); continue }
  $byScope = @{}
  foreach ($v in @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.VariableExpressionAst] }, $true))) {
    $path = $v.VariablePath; if ($path.IsDriveQualified -and -not ($path.IsScript -or $path.IsGlobal -or $path.IsLocal -or $path.IsPrivate)) { continue }
    $name = $path.UserPath -replace '^(script|global|local|private|using):', ''; if ($name.ToLower() -in $auto) { continue }
    $scope = $v.Parent; while ($scope -and $scope -isnot [System.Management.Automation.Language.FunctionDefinitionAst]) { $scope = $scope.Parent }
    $key = if ($scope) { $scope.Extent.StartOffset } else { -1 }
    $set = ($v.Parent -is [System.Management.Automation.Language.AssignmentStatementAst] -and [object]::ReferenceEquals($v.Parent.Left, $v)) -or ($v.Parent -is [System.Management.Automation.Language.ForEachStatementAst] -and [object]::ReferenceEquals($v.Parent.Variable, $v))
    if (-not $byScope[$key]) { $byScope[$key] = @{} }; $low = $name.ToLower(); if (-not $byScope[$key][$low]) { $byScope[$key][$low] = [Collections.Generic.List[object]]::new() }
    $forms = $byScope[$key][$low]; $seen = @($forms | Where-Object { $_.name -ceq $name })[0]
    if (-not $seen) { $forms.Add(@{ name = $name; line = $v.Extent.StartLineNumber; set = $set }) } elseif ($set) { $seen.set = $true }
  }
  $res.Add(@(foreach ($scopeVars in $byScope.Values) { foreach ($forms in $scopeVars.Values) {
      $sets = @($forms | Where-Object { $_.set }); if ($sets.Count -gt 1) { "`$$($sets[0].name) (line $($sets[0].line)) / `$$($sets[1].name) (line $($sets[1].line))" } } }))
}
[Console]::Out.Write((ConvertTo-Json -InputObject $res -Depth 6 -Compress -EscapeHandling EscapeNonAscii))
'''
_PS_ENC = base64.b64encode(_PS_SCRIPT.encode('utf-16-le')).decode()


def _ps(op, texts):
    """One parser run of op (parse / asts / clash) over texts: a list per text, None when the parser is missing, slow or fails."""
    feed = base64.b64encode(json.dumps({'op': op, 'texts': list(texts)}).encode('utf-8')).decode()
    r = run_exe('pwsh', ['-NoProfile', '-NonInteractive', '-EncodedCommand', _PS_ENC], timeout=10, stdin=feed)   # ref-ok: the PowerShell parser for PowerShell tool commands; param-ok: hang bound
    if r.code != 0 or r.timed_out:
        return None
    try:
        out = json.loads(r.out)
    except ValueError:
        return None
    out = out if isinstance(out, list) else [out]
    return out if len(out) == len(texts) else None


def ps_parse_error(text):
    """Validate script syntax via AST parser, returning first 'line <n>: <msg>' error or ''."""
    r = _ps('parse', [text])
    return str(r[0] or '') if r else ''


def ps_case_clash(*texts):
    """Find-KitPsCaseClash: per text, the variables assigned under two spellings in one scope ('$a (line 3) / $A (line 9)')."""
    r = _ps('clash', texts) or [[] for _ in texts]
    return [[str(x) for x in (v if isinstance(v, list) else [v] if v else [])] for v in r]


def ps_cmd_asts(text):
    """CmdAsts (crafty.py guard): the commands of a PowerShell tool text (ref-ok: the tool), each {w: words, t0, s, e (Python indexes of the command word), amp}; [] = parse error."""
    r = _ps('asts', [text])
    cmds = (r[0] if r else None) or []
    cmds = cmds if isinstance(cmds, list) else [cmds]
    for c in cmds:
        c['w'] = [str(x) for x in (c.get('w') if isinstance(c.get('w'), list) else [c.get('w')])]
        c['s'], c['e'] = _u16_idx(text, int(c['s'])), _u16_idx(text, int(c['e']))
    return cmds


def ansi_cr(text):
    """Find-KitAnsiCr: a $'..\\r..' inside $(...): Git Bash drops the CR, two in one "..." fail (eval: unexpected EOF); bash -n passes."""
    stack, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        top = stack[-1] if stack else '\0'
        if ch == '\\':
            i += 2
            continue
        if top != '"' and ch == "'":
            end = i + 1
            ansi = i > 0 and text[i - 1] == '$'
            while end < n and text[end] != "'":
                if ansi and text[end] == '\\':
                    end += 1
                end += 1
            if ansi and '(' in stack and re.search(r'\\(r|x0?[dD](?![0-9a-fA-F])|0?15(?![0-7])|u0*[dD](?![0-9a-fA-F])|c[mM])',
                                                   text[i + 1:i + 1 + max(0, min(end, n) - i - 1)], re.I):
                return True
            i = end + 1
            continue
        if ch == '"':
            if top == '"':
                stack.pop()
            else:
                stack.append('"')
        elif ch == '$' and i + 1 < n and text[i + 1] == '(':
            stack.append('(')
            i += 2
            continue
        elif ch == ')' and top == '(':
            stack.pop()
        i += 1
    return False


_NET_TYPE = {str: 'String', bool: 'Boolean', int: 'Int64', float: 'Double', dict: 'OrderedHashtable', list: 'Object[]'}


def json_shape(node, depth=0):
    """Format a compact 2-level schema summary of parsed JSON ({a, b: [3] of {c, d}})."""
    if isinstance(node, dict):
        ks = [f'{k}: {json_shape(v, depth + 1)}' if depth < 1 and isinstance(v, (dict, list)) else str(k) for k, v in list(node.items())[:10]]
        return '{' + ', '.join(ks) + (', ...' if len(node) > 10 else '') + '}'
    if isinstance(node, list):
        if not node:
            return '[0]'
        first = node[0]
        inner = json_shape(first, depth + 1) if depth < 2 else 'null' if first is None else _NET_TYPE.get(type(first), type(first).__name__)
        return f'[{len(node)}] of {inner}'
    return 'null' if node is None else _NET_TYPE.get(type(node), type(node).__name__).lower()


def json_keys(node, want):
    """Check whether expected keys or string values are missing anywhere in parsed JSON."""
    left = list(want)
    stack = [node]
    while stack and left:
        n = stack.pop()
        items = n.items() if isinstance(n, dict) else ((None, x) for x in n) if isinstance(n, list) else ()
        for k, v in items:
            if k is not None and str(k) in left:
                left.remove(str(k))
            if isinstance(v, str):
                if v in left:
                    left.remove(v)
            elif isinstance(v, (dict, list)):
                stack.append(v)
    return left


def shell_var(word, body):
    """A $X / ${X} / "$X" word's value when the call sets X once, as a statement, to a literal (X=v, X="v", X='v', export X=v) before its
    first use; None: not a variable, set twice or computed (any later X=, X+=), a one-command prefix (X=v cmd), or set after the use."""
    vm = re.match(r'^("?)\$(?:(\w+)|\{(\w+)\})\1$', word or '')
    if not vm:
        return None
    name = vm.group(2) or vm.group(3)
    sets = list(re.finditer(rf'(?:^|[;&|\n(])\s*(?:(?:export|local|declare|readonly)\s+)?{name}\+?=([^;&|\n]*)', body))
    use = re.search(rf'\$(?:{name}\b|\{{{name}\}})', body)
    lit = (len(sets) == 1 and use and sets[0].end() <= use.start()
           and re.match(r'^(?:"([^"$`]*)"|\'([^\']*)\'|([^\s"\'$`;&|()<>]+))\s*$', sets[0].group(1)))   # a trailing word: X=v cmd
    return next((g for g in lit.groups() if g is not None), '') if lit else None


def _var_path(word, body):
    """A path word with a leading $X / ${X}: X's literal value from the call (shell_var), else unchanged (guard log 12-21: hints named <cwd>/$W/...)."""
    return re.sub(r'^\$\{?(\w+)\}?(?=[\\/]|$)', lambda m: shell_var('$' + m.group(1), body) or m.group(0), word or '')
