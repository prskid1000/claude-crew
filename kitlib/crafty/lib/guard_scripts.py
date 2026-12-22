"""Guard rules script-faults, agent-id, file-dumps, base-tools.
script-faults (owner 2026-11-25): agents' commands that fail the same way again and again (python -c through a .bat shim, bash -n
failures, shell -Command payloads that do not parse, Git Bash /x arguments, bare java tools, case-clashing agent scripts, decide wait
under timeout, /tmp in python / node code, sed -i on .py, cd to a missing folder, a work/ script opening a relative argv path after os.chdir, python -c opening a missing file or key or importing a
module its sys.path lacks or a name its module lacks, git rev-parse of a cut ref, git of a commit the repo lacks, open(p, 'wb').write(<expr>) emptying p first,
s.index('<anchor>') on a read file that lacks it).
file-dumps: a whole-file cat / type / Get-Content over the Read caps. base-tools: a shell command doing a base tool's job.
The shim, MSYS, JDK and /tmp rules run on Windows only (guard is_win). ref-ok: PowerShell tool commands are parsed by pwsh (stdin, 10 s; missing = no error).
Usage: imported by crafty.lib.guard (registers its rules at import). Exit codes: none (library).
Sections: L31-446 helpers · L449-1609 json walk · L1612-1650 edits · L1653-2206 commands · L2208-2265 agent id ·
  L2267-2317 reads · L2319-2989 base tools"""
import base64
import fnmatch
import glob
import json
import os
import re
import time

from _kit import adapters, paths
from _kit.config import setting
from _kit.fmt import ps_num
from _kit.params import num as pnum, param
from _kit.proc import run_exe, which
from crafty.lib.guard import CD_WORDS, QUOTED_RX, _HD_RX, _HS_RX, drive_path, is_rooted, is_win
from crafty.lib.guard_localenv import _g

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
            r = run_exe('git', ['-C', d, 'cat-file', '-e', sha], timeout=10)   # param-ok: hang bound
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
        if run_exe('git', ['-C', d, 'rev-parse', '--verify', '-q', ref], timeout=10).code == 0:   # param-ok: hang bound
            continue
        r = run_exe('git', ['-C', d, 'for-each-ref', '--format=%(refname:short)', 'refs/heads', 'refs/remotes', 'refs/tags'], timeout=10)   # param-ok: hang bound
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
            cands = [os.path.join(up, 'bin', 'bash.exe'), os.path.join(os.path.dirname(up), 'bin', 'bash.exe')] if git else []
            _GITBASH['v'] = next((c for c in cands if os.path.exists(c)), '')
    return _GITBASH['v']


def bash_parse(text):
    """Run `bash -n` syntax check bounded by guard.bashParseMs, returning first error line or ''."""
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


# ---- json walk: python -c reads of one JSON file run on the real document; python -c imports and literal file reads
class _JsonMiss(Exception):
    """The first read the real document refuses: (ast node, why)."""


class _JsonFlow(Exception):
    """break / continue / the end of what the walk can know: (kind,)."""


_J_UNK = type('unknown', (), {'__repr__': lambda s: '?'})()
_J_FULL = {'list', 'tuple', 'set', 'frozenset', 'dict', 'sorted', 'sum', 'max', 'min', 'Counter', 'join'}   # they read every item of a generator
_J_CHANGE = {'append', 'extend', 'insert', 'update', 'setdefault', 'pop', 'popitem', 'remove', 'clear', 'sort', 'reverse'}
_J_PURE = _J_FULL | {'print', 'len', 'str', 'repr', 'type', 'isinstance', 'enumerate', 'zip', 'reversed', 'any', 'all', 'next', 'range', 'int', 'float',
                     'bool', 'map', 'filter', 'round', 'abs', 'iter', 'json', 'collections', 'itertools', 'pprint', 're', 'os', 'sys', 'math'}   # never change an argument


def _json_say(v):
    return 'null' if v is None else f'an object (keys: {", ".join(map(str, list(v)[:12])) or "none"})' if isinstance(v, dict) else \
        f'a list of {len(v)}' if isinstance(v, (list, tuple)) else \
        f"the string {v[:40]!r}{' (JSON text: json.loads it first)' if v.lstrip()[:1] in ('{', '[') else ''}" if isinstance(v, str) else f'the {type(v).__name__} {v!r}'


def py_json_walk(code, doc, cap=400, budget=60000, src=None):
    """Run the code's reads of its one json.load document on the real data: ['k'] / [n] / .get / .items / attributes, for loops,
    comprehensions and the if tests the data decides -> (line, expression, why) of the first read Python would refuse, else None.
    Anything it cannot know (another source, a call, a store into the data) is left alone: no guess (faults 2026-12-07)."""
    import ast
    tree = ast.parse(code)
    for i, st in enumerate(tree.body):   # from the first statement that changes the data or handles its own misses: not walked (the reads before it run on the file as read; faults 2026-12-21 d['pages'] += after the miss)
        if any((isinstance(n, (ast.Subscript, ast.Attribute)) and not isinstance(n.ctx, ast.Load)) or isinstance(n, (ast.Try, ast.Global, ast.Nonlocal))
               or (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in _J_CHANGE) for n in ast.walk(st)):
            del tree.body[i:]
            break
    env, left = {}, [budget]

    def stored(node):
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                env[n.id] = _J_UNK
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                env[n.name] = _J_UNK

    def bind(target, v):
        if isinstance(target, ast.Name):
            env[target.id] = v
        elif isinstance(target, (ast.Tuple, ast.List)) and isinstance(v, (tuple, list)) and len(v) == len(target.elts) \
                and not any(isinstance(e, ast.Starred) for e in target.elts):
            for e, x in zip(target.elts, v):
                bind(e, x)
        else:
            stored(target)

    def items(node, v):
        if isinstance(v, (list, tuple)):
            return list(v)
        if isinstance(v, dict):
            return list(v)
        if v is None or isinstance(v, (bool, int, float)):
            raise _JsonMiss(node, f'it is {_json_say(v)}: a loop cannot walk it')
        if isinstance(v, str) and v:   # its first character stands for all: .get on one fails on each (faults 2026-12-10: a body kept as JSON text)
            return [v[0]]
        return None   # unknown

    def comp(node, elts, lazy=False, first=False, until=''):
        out, known, outer = [], [True], dict(env)

        def done():   # next(): its first item; any() / all(): the first item that decides it (or one it cannot know)
            return (first and (out or not known[0])) or (until and (not known[0] or (out and (out[-1] is _J_UNK or bool(out[-1]) == (until == 'any')))))

        def level(i):
            if i == len(node.generators):
                out.append(tuple(ev(e) for e in elts) if len(elts) > 1 else ev(elts[0]))
                return
            g = node.generators[i]
            gv = ev(g.iter)
            seq = items(g.iter, gv)
            known[0] = known[0] and not isinstance(gv, str)   # one character walked, not the whole text: no value
            if seq is None or len(seq) > cap:
                known[0] = False
                stored(g.target)
                return
            for x in seq:
                bind(g.target, x)
                for c in g.ifs:
                    t = ev(c)
                    if t is _J_UNK or not t:
                        known[0] = known[0] and t is not _J_UNK
                        break
                else:
                    level(i + 1)
                if done():   # next(<generator>), any(), all(): they stop early
                    return
                if lazy:   # a generator its caller may stop early: only its first item is sure to be read
                    known[0] = False
                    return
        try:
            level(0)
        finally:   # its loop names are its own
            env.clear()
            env.update(outer)
        if first:
            return out[:1] if known[0] else _J_UNK   # [] = known empty
        return out if known[0] and not any(x is _J_UNK for x in out) else _J_UNK
    full = set()   # generators handed whole to a caller that reads every item

    def ev(n):
        left[0] -= 1
        if left[0] < 0:
            raise _JsonFlow('end')
        if isinstance(n, ast.Constant):
            return n.value
        if isinstance(n, ast.Name):
            return env.get(n.id, _J_UNK)
        if isinstance(n, ast.Subscript):
            v = ev(n.value)
            if isinstance(n.slice, ast.Slice):
                lo, hi, st = (ev(x) if x is not None else None for x in (n.slice.lower, n.slice.upper, n.slice.step))
                if isinstance(v, (list, tuple, str)) and all(x is None or (isinstance(x, int) and not isinstance(x, bool)) for x in (lo, hi, st)) and st != 0:
                    return v[lo:hi:st]
                if v is None or isinstance(v, (dict, bool, int, float)):
                    raise _JsonMiss(n, f'it is {_json_say(v)}: it has no slice')
                return _J_UNK
            k = ev(n.slice)
            if v is _J_UNK or k is _J_UNK:
                return _J_UNK
            if isinstance(v, dict):
                if isinstance(k, (str, int, float, bool, type(None))):
                    if k in v:
                        return v[k]
                    raise _JsonMiss(n, f'no key {k!r}: it is {_json_say(v)}')
                return _J_UNK
            if isinstance(v, (list, tuple, str)):
                if isinstance(k, int) and not isinstance(k, bool):
                    if -len(v) <= k < len(v):
                        return v[k]
                    raise _JsonMiss(n, f'no item {k}: it is {_json_say(v)}')
                if isinstance(k, str):
                    raise _JsonMiss(n, f'it is {_json_say(v)}, not an object: no key {k!r}')
                return _J_UNK
            if v is None or isinstance(v, (bool, int, float)):
                raise _JsonMiss(n, f'it is {_json_say(v)}: it has no [{k!r}]')
            return _J_UNK
        if isinstance(n, ast.Attribute):
            v = ev(n.value)
            if v is not _J_UNK and not hasattr(v, n.attr):
                raise _JsonMiss(n, f'it is {_json_say(v)}: it has no .{n.attr}')
            return _J_UNK
        if isinstance(n, ast.Call):
            f, kws = n.func, {k.arg: k.value for k in n.keywords}
            if isinstance(f, ast.Attribute) and f.attr in ('load', 'loads') and isinstance(f.value, ast.Name) and f.value.id == 'json':
                if set(kws) - {'encoding'}:
                    return _J_UNK   # a hook or decoder class makes other values
                sv = ev(n.args[0]) if f.attr == 'loads' and len(n.args) == 1 else _J_UNK
                if isinstance(sv, str):   # a text value of the document (a saved body): parsed as Python would (faults 2026-12-10: Extra data, a cut body)
                    try:
                        return json.loads(sv)
                    except ValueError as e:
                        raise _JsonMiss(n, f'json.loads fails on its text of {len(sv)} chars ({str(e).splitlines()[0]}), starting {sv[:40]!r}') from None
                if sv is not _J_UNK or (src and f.attr == 'loads' and not (lambda a0: isinstance(a0, ast.Name) and a0.id == src)(n.args[0].value if n.args and isinstance(n.args[0], ast.Subscript) else n.args[0] if n.args else None)):
                    return _J_UNK   # a dict / list given, or text not read from the file: not the document (faults 2026-12-14: r = json.loads(r) if isinstance(r, str) else r)
                return doc
            name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ''
            if name in ('exit', 'quit', '_exit'):
                raise _JsonFlow('end')
            builtin = isinstance(f, ast.Name) and f.id not in env
            if builtin and name == 'isinstance' and len(n.args) == 2 and not kws:
                kinds = {'dict': dict, 'list': list, 'str': str, 'int': int, 'float': float, 'bool': bool, 'tuple': tuple}
                v, want = ev(n.args[0]), n.args[1].elts if isinstance(n.args[1], ast.Tuple) else [n.args[1]]
                if v is not _J_UNK and all(isinstance(w, ast.Name) and w.id in kinds and w.id not in env for w in want):
                    return isinstance(v, tuple(kinds[w.id] for w in want))
                return _J_UNK
            if builtin and name == 'next' and 1 <= len(n.args) <= 2 and isinstance(n.args[0], ast.GeneratorExp) and not kws:   # faults 2026-12-21: next(v for v in d.values() if ...)
                r = comp(n.args[0], [n.args[0].elt], first=True)
                if len(n.args) == 2:   # its default is read before next() runs
                    ev(n.args[1])
                elif r == []:
                    raise _JsonMiss(n, 'no item passes its filters: next() raises StopIteration (give it a default)')
                return r[0] if r and r is not _J_UNK else _J_UNK
            if builtin and name in ('any', 'all') and len(n.args) == 1 and isinstance(n.args[0], ast.GeneratorExp) and not kws:   # faults 2026-12-21: if any(x in fl for x in (...)) gated f['line']
                r = comp(n.args[0], [n.args[0].elt], until=name)
                return r if r is _J_UNK else (any if name == 'any' else all)(r)
            recv, root = _J_UNK, f
            while isinstance(root, ast.Attribute):
                root = root.value
            if isinstance(f, ast.Attribute):
                recv = ev(f.value)
                if recv is not _J_UNK and not hasattr(recv, f.attr):
                    raise _JsonMiss(n, f'it is {_json_say(recv)}: it has no .{f.attr}()')
            elif not isinstance(f, ast.Name):
                ev(f)
            if len(n.args) == 1 and isinstance(n.args[0], ast.GeneratorExp) and name in _J_FULL and (builtin or isinstance(f, ast.Attribute)):
                full.add(id(n.args[0]))
            args = [ev(a.value if isinstance(a, ast.Starred) else a) for a in n.args]
            for x in kws.values():
                ev(x)
            pure = recv is not _J_UNK or (isinstance(root, ast.Name) and root.id in _J_PURE and root.id not in env)
            if not pure and any(isinstance(a, (dict, list)) for a in args):
                raise _JsonFlow('end')   # an unknown function may change the data it gets
            if any(isinstance(a, ast.Starred) for a in n.args) or kws or any(a is _J_UNK for a in args):
                return _J_UNK
            if isinstance(recv, dict) and isinstance(f, ast.Attribute):
                if f.attr == 'get' and 1 <= len(args) <= 2 and isinstance(args[0], (str, int, float, bool, type(None))):
                    return recv.get(*args)
                if f.attr in ('items', 'values', 'keys') and not args:
                    return [tuple(x) for x in recv.items()] if f.attr == 'items' else list(getattr(recv, f.attr)())
            elif builtin and len(args) == 1 and isinstance(args[0], (dict, list, tuple)):
                v = args[0]
                if name in ('len', 'list', 'tuple', 'reversed', 'enumerate'):
                    return len(v) if name == 'len' else list(enumerate(v)) if name == 'enumerate' else list(v)[::-1] if name == 'reversed' else list(v)
            return _J_UNK
        if isinstance(n, ast.BoolOp):
            v = _J_UNK
            for x in n.values:
                v = ev(x)
                if v is _J_UNK or bool(v) == isinstance(n.op, ast.Or):
                    return v
            return v
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            if isinstance(n.op, ast.USub) and isinstance(v, (int, float)) and not isinstance(v, bool):
                return -v
            return (not v) if isinstance(n.op, ast.Not) and v is not _J_UNK else _J_UNK
        if isinstance(n, ast.Compare):
            a, b = ev(n.left), ev(n.comparators[0])
            if len(n.ops) > 1 or a is _J_UNK or b is _J_UNK:
                return _J_UNK
            op = n.ops[0]
            try:
                return ((a in b) != isinstance(op, ast.NotIn) if isinstance(op, (ast.In, ast.NotIn)) else
                        (a == b) != isinstance(op, ast.NotEq) if isinstance(op, (ast.Eq, ast.NotEq)) else
                        (a is b) != isinstance(op, ast.IsNot) if isinstance(op, (ast.Is, ast.IsNot)) and b is None else _J_UNK)
            except TypeError:
                return _J_UNK
        if isinstance(n, ast.IfExp):
            t = ev(n.test)
            if t is _J_UNK:   # json.loads(t[t.index('{'):]) if ... else json.loads(t): either branch is the document (faults 2026-12-08)
                b = [ev(x) for x in (n.body, n.orelse) if isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and x.func.attr in ('load', 'loads')]
                return doc if len(b) == 2 and all(x is doc for x in b) else _J_UNK
            return ev(n.body if t else n.orelse)
        if isinstance(n, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            return comp(n, [n.elt], isinstance(n, ast.GeneratorExp) and id(n) not in full)
        if isinstance(n, ast.DictComp):
            comp(n, [n.key, n.value])
            return _J_UNK
        if isinstance(n, ast.NamedExpr):
            v = ev(n.value)
            bind(n.target, v)
            return v
        if isinstance(n, (ast.List, ast.Tuple)):
            vs = [ev(e.value if isinstance(e, ast.Starred) else e) for e in n.elts]
            if any(v is _J_UNK for v in vs) or any(isinstance(e, ast.Starred) for e in n.elts):
                return _J_UNK
            return vs if isinstance(n, ast.List) else tuple(vs)
        if isinstance(n, ast.Dict):
            ks, vs = [ev(k) if k is not None else _J_UNK for k in n.keys], [ev(v) for v in n.values]
            ok = all(isinstance(k, (str, int, float, bool)) for k in ks) and not any(v is _J_UNK for v in vs)
            return dict(zip(ks, vs)) if ok else _J_UNK
        if isinstance(n, ast.Lambda):
            return _J_UNK
        for c in ast.iter_child_nodes(n):   # f-strings, arithmetic, sets, starred: their parts are read, the value is not known
            if isinstance(c, ast.expr):
                ev(c)
        return _J_UNK

    def breaks(node, stop=False):
        return any(isinstance(x, (ast.Break, ast.Return, ast.Raise) if stop else (ast.Break, ast.Continue, ast.Return, ast.Raise)) or
                   (isinstance(x, ast.Call) and (getattr(x.func, 'attr', '') or getattr(x.func, 'id', '')) in ('exit', 'quit', '_exit')) for x in ast.walk(node))

    def run(body):
        for s in body:
            if isinstance(s, ast.Expr):
                ev(s.value)
            elif isinstance(s, ast.Assign):
                v = ev(s.value)
                for t in s.targets:
                    bind(t, v)
            elif isinstance(s, (ast.AugAssign, ast.AnnAssign)):
                if s.value is not None:
                    ev(s.value)
                stored(s.target)
            elif isinstance(s, ast.If):
                t = ev(s.test)
                if t is _J_UNK:
                    stored(s)
                    if breaks(s):   # an undecided break or exit may stop the loop: later items stay unread
                        raise _JsonFlow('end' if breaks(s, stop=True) else 'continue')
                else:
                    run(s.body if t else s.orelse)
            elif isinstance(s, ast.For):
                sv = ev(s.iter)
                seq = items(s.iter, sv)
                if seq is None or len(seq) > cap:
                    stored(s)
                    continue
                for x in seq:
                    bind(s.target, x)
                    try:
                        run(s.body)
                    except _JsonFlow as e:
                        if e.args[0] == 'break':
                            break
                        if e.args[0] == 'end':
                            raise
                stored(ast.Module(body=s.orelse, type_ignores=[]))
                if isinstance(sv, str):
                    stored(s)   # one character stood for all: what the body set is unknown after it
            elif isinstance(s, (ast.Break, ast.Continue)):
                raise _JsonFlow('break' if isinstance(s, ast.Break) else 'continue')
            elif isinstance(s, (ast.Import, ast.ImportFrom)):
                for a in s.names:
                    if not (isinstance(s, ast.Import) and not a.asname and a.name in _J_PURE):   # import json: the module stays pure (json.dump(r, f) kept the walk: faults 2026-12-14)
                        env[(a.asname or a.name).split('.')[0]] = _J_UNK
            elif isinstance(s, ast.Assert):
                t = ev(s.test)
                if t is _J_UNK or not t:
                    raise _JsonFlow('end')
            elif isinstance(s, (ast.Return, ast.Raise)):
                raise _JsonFlow('end')
            elif isinstance(s, ast.Pass):
                pass
            else:   # def, class, while, with, match: what they store is unknown from here on
                stored(s)
                if isinstance(s, (ast.While, ast.With, ast.Match)) and breaks(s):
                    raise _JsonFlow('end')
    try:
        run(tree.body)
    except _JsonFlow:
        return None
    except _JsonMiss as e:
        node, why = e.args
        return node.lineno, (ast.get_source_segment(code, node) or '')[:80], why
    return None


# python -c code that opens a literal file (faults 2026-12-03, path-missing / data-shape: agents guess file names and keys)
_PY_OPEN = re.compile(r'\bopen\(\s*r?([\'"])(?P<f>[^\'"\r\n{}$*?%]+)\1(?P<rest>[^)]*)\)')
_PY_WOPEN = re.compile(r'''\bopen\((?:[^()]|\([^()]*\))*?,\s*(?:mode\s*=\s*)?['"][^'"]*[wax][^'"]*['"]''')   # open(p, 'w' / 'a' / 'x'): a file the code writes
_RO_SEG = re.compile(r'(?m)(?:^|(?<=[;&|]))\s*(?:grep|egrep|rg|ls|cat|head|tail|wc|stat|git\s+(?:-C\s+\S+\s+)?(?:ls-files|log|show|diff|grep|status))\b(?![^;&|\n>]*--output\b)[^;&|\n>]*(?=[;&\n]|\|(?!\s*(?:xargs|while)\b)|$)')   # a shell step that only reads (no > / --output write, no | xargs / while after it)


def _named_twice(raw, leaf, code=''):
    """leaf is named twice outside read-only shell steps (an earlier step may write it); code: the python -c text, counted as typed."""
    at = raw.find(code[:40]) if code else -1
    if code and at < 0:
        return raw.count(leaf) > 1   # code not found as typed: no split
    shell = raw[:at] + raw[at + len(code):] if code else raw
    return _RO_SEG.sub('', shell).count(leaf) + code.count(leaf) > 1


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
_PY_JL = re.compile(r'\bjson\.load\(\s*open\(\s*r?([\'"])(?P<f>[^\'"\r\n{}$*?%]+)\1')
_PY_JT = re.compile(r'\b(?P<v>\w+)\s*=\s*open\(\s*r?([\'"])(?P<f>[^\'"\r\n{}$*?%]+)\2[^)]*\)\.read\(\)(?:\.strip\(\))?(?=\s*(?:[;\n]|$))')   # a file read as text and kept whole, json.loads'd below
_PY_TEXT = re.compile(r'\b(?P<v>\w+)\s*=\s*open\(\s*r?([\'"])[^\'"\r\n]+\2[^)]*\)\.read\(\)')


def _py_text_reads(code):
    """Names a literal file is read into as text and never parsed (t = open('doc.md').read(); print(t[:99])): a second file, no JSON source."""
    return [m.group('v') for m in _PY_TEXT.finditer(code) if not re.search(rf"\bjson\.loads?\([^)\n]*\b{re.escape(m.group('v'))}\b", code)]


_PY_WANT = re.compile(r'(?<=[\w)\]])\[\s*(?P<q1>[\'"])(?P<k1>[^\'"\r\n]{1,80})(?P=q1)\s*\]|\.get\(\s*(?P<q2>[\'"])(?P<k2>[^\'"\r\n]{1,80})(?P=q2)')
_PY_IMP = re.compile(r'(?:^|;)\s*(?:from\s+(?P<f>[\w.]+)\s+import\b|import\s+(?P<i>[\w.]+(?:\s+as\s+\w+)?(?:\s*,\s*[\w.]+(?:\s+as\s+\w+)?)*))', re.M)
_PY_IMPMOD = re.compile(r'\bimportlib\.import_module\(\s*r?[\'"]([\w.]+)[\'"]\s*\)')
_PY_SPECFILE = re.compile(r'\bspec_from_file_location\(\s*r?[\'"][\w.]+[\'"]\s*,\s*r?([\'"])(?P<f>[^\'"\r\n]+\.py)\1\s*\)')   # a module loaded by file path
_PY_SPECLOAD = re.compile(r'\bimportlib\.util\b(?:\s+as\s+\w+)?|\bfrom\s+importlib(?:\.util)?\s+import\s+[\w ,]+|(?:\b[\w.]+\.)?\b(?:spec_from_file_location|module_from_spec)\(|\.loader\.exec_module\(')
_PY_TOPIMP = re.compile(r'(?m)^(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))')   # a module's own top-level imports (column 0)
_PY_SETPATH = re.compile(r'(?m)^[ \t]*sys\.path(?:\.insert|\.append|\[[^\]]*\]\s*=)')
_PY_SYSPATH = re.compile(r'sys\.path\.(?P<op>insert)\(\s*0\s*,\s*r?(?P<q>[\'"])(?P<p>[^\'"\r\n]*)(?P=q)\s*\)|sys\.path\.(?P<op2>append)\(\s*r?(?P<q2>[\'"])(?P<p2>[^\'"\r\n]*)(?P=q2)\s*\)'
                         r'|sys\.path\[\s*:\s*0\s*\]\s*=\s*\[(?P<l>(?:\s*r?[\'"][^\'"\r\n]*[\'"]\s*,?)*)\]')
_PY_GLOB = re.compile(r'(?:^|[;\n])\s*(?P<v>\w+)\s*=\s*(?P<e>[^;\n]*?\bglob\.glob\(\s*r?(?P<q>[\'"])(?P<p>[^\'"\r\n]+)(?P=q)\s*\)[^;\n]*)')
_PY_GLOB_PICK = re.compile(r'(?P<s>sorted\(\s*)?glob\.glob\([^)]*\)(?(s)\s*\))\s*\[\s*(?P<i>0|-1)\s*\]')
_PY_PRINT_GLOB = re.compile(r'(?m)^[ \t]*print\(\s*(sorted\(\s*)?(?:glob\.)?glob\([^()\n]*\)\s*(?(1)\))\s*\)[ \t]*$')   # a line holding only print(glob(p)): a look, no check
_PY_GLOB_ONLY = re.compile(r'(sorted\(\s*)?glob\.glob\([^)]*\)(?(1)\s*\))|\[\s*(\w+)\s+for\s+\2\s+in\s+glob\.glob\([^)]*\)\s*\]')   # v = glob(p) / sorted(...) / [x for x in ...]


def _py_find(spec, n):
    """(module file, package folders) of dotted n from its top-level spec: a module (file, []); a package (__init__.py or None, folders);
    a part no folder holds: (None, None)."""
    dirs = list(spec.submodule_search_locations or [])
    f = spec.origin if spec.origin and spec.origin.endswith('.py') else None
    for part in n.split('.')[1:]:
        pkg = next((os.path.join(d, part) for d in dirs if os.path.isfile(os.path.join(d, part, '__init__.py'))), None)
        mod = next((os.path.join(d, part + '.py') for d in dirs if os.path.isfile(os.path.join(d, part + '.py'))), None)
        ns = [os.path.join(d, part) for d in dirs if os.path.isdir(os.path.join(d, part))]
        if pkg:
            dirs, f = [pkg], os.path.join(pkg, '__init__.py')
        elif mod:
            dirs, f = [], mod
        elif ns:
            dirs, f = ns, None
        else:
            return None, None
    return f, dirs


def _py_defs(f):
    """Top-level names module file f defines; None: names it makes at run time (globals() writes, setattr, sys.modules, __getattr__,
    import *) or unreadable."""
    import ast
    if not f:
        return None   # a .pyd / .so / sourceless module: no source to read
    try:
        with open(f, encoding='utf-8') as fh:
            src = fh.read()
        tree = ast.parse(src)
    except (OSError, SyntaxError, ValueError):
        return None
    if re.search(r'\bglobals\(\)\s*(\[[^\]]*\]\s*=(?!=)|\.(update|setdefault)\()|\bsetattr\(|sys\.modules\[', src):
        return None   # a globals() read (kitbag's plugin hand-off) makes no name
    have = set()
    for s in tree.body:
        if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            have.add(s.name)
        elif isinstance(s, (ast.Import, ast.ImportFrom)):
            if any(a.name == '*' for a in s.names):
                return None
            have |= {(a.asname or a.name).split('.')[0] for a in s.names}
        else:   # names an if / try at the top makes
            have |= {x.id for x in ast.walk(s) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)}
            have |= {x.name for x in ast.walk(s) if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
            have |= {a.asname or a.name.split('.')[0] for x in ast.walk(s) if isinstance(x, (ast.Import, ast.ImportFrom)) for a in x.names}
    return None if '__getattr__' in have else have


def _py_uses(code, al):
    """(names read as al.x, names set as al.x = ...: the caller makes those) in code."""
    import io
    import tokenize
    if not al:
        return [], set()
    try:   # strings and comments blanked: 'write dirs.yaml' reads no attribute
        ls = code.splitlines(True)
        at = [0]
        for x in ls:
            at.append(at[-1] + len(x))
        cut = [(at[t.start[0] - 1] + t.start[1], at[t.end[0] - 1] + t.end[1]) for t in tokenize.generate_tokens(io.StringIO(code).readline)
               if t.type in (tokenize.STRING, tokenize.COMMENT, getattr(tokenize, 'FSTRING_MIDDLE', -1))]
        for a, b in reversed(cut):
            code = code[:a] + ' ' * (b - a) + code[b:]
    except (tokenize.TokenError, SyntaxError, IndexError):
        pass
    return re.findall(rf'(?<![\w.]){re.escape(al)}\.(\w+)\b', code), set(re.findall(rf'(?<![\w.]){re.escape(al)}\.(\w+)\s*=(?!=)', code))


def _py_no_name(n, where, w, have, home=''):
    import difflib
    near = difflib.get_close_matches(w, sorted(have), 3, 0.5)
    return f"kit guard: {n} ({where}) has no {w}{'; it is in ' + home if home else ''}{'; near: ' + ', '.join(near) if near else ''}: use a name it has (Grep 'def ' / Glob in it) (script-fault py-attr)."


def py_attr_miss(code, n, spec):
    """from <n> import x / <n or its alias>.x of a name the local module does not define; from <package n> import x naming no module,
    folder or __init__ name, or x's alias.y its module lacks -> deny text (faults 2026-12-04 / 12-09: a guessed helper or module name);
    names made at run time or an unreadable file -> ''."""
    import importlib.machinery
    f, dirs = _py_find(spec, n)
    if dirs is None:   # a dotted part no folder holds (faults 2026-12-16: import pokey.lib.user_cmd, a module that exists nowhere)
        at, up = list(spec.submodule_search_locations or []), n.split('.')[0]
        for part in n.split('.')[1:]:
            nxt = [os.path.join(d, part) for d in at if os.path.isdir(os.path.join(d, part))]
            if not nxt and any(os.path.isfile(os.path.join(d, part + s)) for d in at for s in importlib.machinery.all_suffixes()):
                return ''   # a module (.py, .pyd, .so, .pyc): its own names are not read here
            if not nxt:
                have = {x[:-3] for d in at for x in _ls(d, False) if x.endswith('.py')} | {x for d in at for x in _ls(d, True)}
                return _py_no_name(up, ', '.join(at), part, {x for x in have if not x.startswith(('_', '.'))})
            at, up = nxt, up + '.' + part
        return ''
    if not f and not dirs:
        return ''   # a .pyd / .so / sourceless module
    imps = [(w, a or w) for m in re.finditer(rf'\bfrom\s+{re.escape(n)}\s+import[ \t]+([\w \t,]+)', code) for w, a in re.findall(r'(\w+)(?:\s+as\s+(\w+))?', m.group(1))]
    if dirs:   # a package: each imported part is a module, a folder or an __init__ name
        init = _py_defs(f) if f else set()
        for w, al in imps:
            sub = next((os.path.join(d, w + '.py') for d in dirs if os.path.isfile(os.path.join(d, w + '.py'))), None)
            if sub and not (init and w in init):   # __init__ may bind the name to another object (from .api import api)
                have, (used, sets) = _py_defs(sub), _py_uses(code, al)
                miss = next((x for x in dict.fromkeys(used) if have is not None and x not in have | sets and not x.startswith('__')), None)
                if miss:
                    return _py_no_name(f'{n}.{w}', sub, miss, have)
            elif init is not None and w not in init and not any(os.path.isdir(os.path.join(d, w)) for d in dirs):
                parts = {x[:-3] for d in dirs for x in _ls(d, False) if x.endswith('.py')} | {x for d in dirs for x in _ls(d, True)}
                return _py_no_name(n, ', '.join(dirs), w, {x for x in parts | init if not x.startswith(('_', '.'))})
        for m in re.finditer(rf'\bimport\s+{re.escape(n)}(?:\s+as\s+(\w+))?(?![\w.])', code):   # import <package>; <package>.x (faults 2026-12-21: _kit.log_file)
            used, sets = _py_uses(code, m.group(1) or (n if '.' not in n else ''))
            if re.search(rf'\bsetattr\(\s*{re.escape(m.group(1) or n)}\s*,', code):
                continue   # the code makes names at run time
            for w in dict.fromkeys(used):
                if init is None or w in init | sets or w.startswith('__') or any(os.path.exists(os.path.join(d, w + s)) for d in dirs for s in ('', *importlib.machinery.all_suffixes())):
                    continue
                homes = [os.path.join(d, x) for d in dirs for x in _ls(d, False) if x.endswith('.py') and w in (_py_defs(os.path.join(d, x)) or ())]
                own = [p for p in homes if re.search(rf'^(def|class)\s+{w}\b|^{w}\s*=', open(p, encoding='utf-8').read(), re.M)]   # its definer over a re-import
                home = os.path.basename((own or homes or [''])[0])[:-3]
                return _py_no_name(n, ', '.join(dirs), w, init, f'{n}.{home}: from {n}.{home} import {w}' if home else '')
        return ''
    have = _py_defs(f)
    if have is None:
        return ''
    want = [w for w, _ in imps]
    for m in re.finditer(rf'\bimport\s+{re.escape(n)}(?:\s+as\s+(\w+))?(?![\w.])', code):
        used, sets = _py_uses(code, m.group(1) or (n if '.' not in n else ''))
        want, have = want + used, have | sets
    miss = next((w for w in dict.fromkeys(want) if w not in have and not w.startswith('__')), None)
    return _py_no_name(n, f, miss, have) if miss else ''


def py_name_miss(code):
    """python -c code reading a global name no line sets, imports or defines (not a builtin) -> deny text (faults 2026-12-04..09:
    NameError load_json, KIT_DIR); exec / eval / globals() / import * / del (names made or dropped at run time): ''."""
    import ast
    import builtins
    if re.search(r'\b(exec|eval|globals|locals|vars|__import__)\s*\(|\bimport\s+\*|__builtins__|\bdel\s', code):
        return ''
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, TypeError):
        return ''
    # a name bound in any scope counts (no scope rules: never a false deny); annotations are lazy (PEP 649): not read
    lazy = {id(x) for n in ast.walk(tree) for a in (getattr(n, 'annotation', None), getattr(n, 'returns', None)) if a is not None for x in ast.walk(a)}
    have = set(dir(builtins))
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            have.add(n.id)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            have.add(n.name)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            have |= {(a.asname or a.name).split('.')[0] for a in n.names}
        elif isinstance(n, ast.arg):
            have.add(n.arg)
        elif isinstance(n, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and n.name:
            have.add(n.name)
        elif isinstance(n, ast.MatchMapping) and n.rest:
            have.add(n.rest)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            have |= set(n.names)
    read = [n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and id(n) not in lazy]
    miss = next((x for x in read if x not in have and not x.startswith('__')), None)
    if not miss:
        return ''
    ln = next((k for k, x in enumerate(code.splitlines(), 1) if re.search(rf'(?<![\w.]){re.escape(miss)}\b', x)), 0)
    return (f'kit guard: python -c reads {miss} (line {ln}) but no line sets, imports or defines it: NameError at run time; '
            'set or import it first (a kitbag plugin\'s names: kitbag.plugin(\'<x>\')) (script-fault py-name).')


def py_script_miss(path, code, raw='', cwd=None, args=()):
    """An agent's own work/ script whose kit import cannot load -> the deny text (faults 2026-12-07: QA scripts put <kit>/skills on sys.path
    for pokey.lib, which lives in <kit>/kitlib); sys.path[0] is its own folder, relative inserts follow cwd (None: unknown, no guess);
    sys.argv[N] (+ '<literal>') reads its literal path argument (faults 2026-12-11: sys.path.insert(0, sys.argv[1]) lacked kitlib for _kit);
    a third-party module: no note (its runner may differ)."""
    folded = py_argv(code, args) if args else code
    if not re.search(r'sys\.argv\[\s*\d+\s*\]\s*[-+%.\[(]|[+%]\s*sys\.argv', folded):   # still built from argv: no guess
        code = folded
    if re.match(r'(test_.*|.*_test|conftest)\.py$', os.path.basename(path), re.I):
        return None   # pytest sets the path
    if plug := _py_plugin_deny(code):
        return plug   # fails under any sys.path, a built one too (faults 2026-12-21: kit + '/kitlib/bossy' fell through to _kit)
    if not _PY_SYSPATH.search(code):
        return None   # no literal sys.path of its own: the runner (PYTHONPATH, -m, pytest) sets it; no guess
    try:
        im = py_import_miss(code, os.path.dirname(os.path.abspath(path)).replace('\\', '/'), raw, what=os.path.basename(path), cwd=cwd)
    except Exception:   # a finder's own error: no guess (a guard crash blocks the call)
        return None
    deny = (im or {}).get('deny') or ''
    return deny if 'script-fault py-import)' in deny else None   # the attr / importlib rules read prose in a whole file: python -c only


def py_chdir_arg(path, code, args, cwd, later=''):
    """An agent's own script that runs os.chdir(sys.argv[K]) before it opens sys.argv[N] (or a name set only from them), given a
    relative path that a later step of the call names again (later: the call from the script name on) -> the deny text (faults 2026-12-22: cat-dump.py changed to the
    kit root, wrote old-cat.json there, the next step read it from cwd). One chdir only; any other target (__file__, a computed path): no guess."""
    names = {}
    for m in re.finditer(r'^\s*(\w+)\s*=\s*(.+?)\s*$', code, re.M):   # a name set once from sys.argv[N]; set again from anything else: dropped
        v = re.fullmatch(r'sys\.argv\[\s*(\d+)\s*\]', m.group(2))
        if v and m.group(1) not in names:
            names[m.group(1)] = v.group(1)
        else:
            names[m.group(1)] = None
    cds = list(re.finditer(r'\bos\.chdir\(\s*(?:sys\.argv\[\s*(\d+)\s*\]|(\w+))\s*\)', code))
    if len(re.findall(r'\bos\.chdir\(', code)) != 1 or len(cds) != 1 or not cwd:
        return None
    cd = cds[0]
    if not (cd.group(1) or names.get(cd.group(2))):
        return None   # the target is not a sys.argv word
    for m in re.finditer(r'\bopen\(\s*(?:sys\.argv\[\s*(\d+)\s*\]|(\w+)\s*[,)])', code[cd.end():]):
        n = int(m.group(1) or names.get(m.group(2)) or 0)
        a = args[n - 1] if 0 < n <= len(args) else ''
        if (a and a[:1] != '-' and not re.search(r'[$`~*?]', a) and not is_rooted(a) and not re.match(r'^[A-Za-z]:', a)
                and len(re.findall(rf'(?<![\w./\\-]){re.escape(a)}(?![\w-])', later)) > 1):   # later = the call from its args on: named again, read from cwd
            return (f"kit guard: {_leaf_name(path)} runs os.chdir() before it opens sys.argv[{n}] ({a}, a relative path), so the file is "
                    f"opened in the folder it changes to, not {cwd}: pass {_join_path(cwd, a).replace(chr(92), '/')} (script-fault path-missing).")
    return None


def _py_try_import(code):
    """An import (statement, import_module, __import__) inside a try body: the code handles its own miss -> True."""
    import ast
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return bool(re.search(r'\btry\s*:[\s\S]*?\bimport', code))   # unparsable: the old guess
    tries = (ast.Try,) + ((ast.TryStar,) if hasattr(ast, 'TryStar') else ())
    return any(isinstance(n, (ast.Import, ast.ImportFrom)) or (isinstance(n, ast.Call) and getattr(n.func, 'attr', getattr(n.func, 'id', '')) in ('import_module', '__import__'))
               for t in ast.walk(tree) if isinstance(t, tries) for s in t.body for n in ast.walk(s))


_OTHER_PY = re.compile(r'activate|VIRTUAL_ENV|\b(uv|poetry|pipenv|pdm|hatch|conda)\s+run\b|\bpy\s+-\d|python\d')   # another python than the guard's runs it


def _is_std(top):
    """A stdlib or builtin module name."""
    import sys
    return top in sys.builtin_module_names or top in getattr(sys, 'stdlib_module_names', ())


def _kitlib_of(p):
    """The kitlib folder p lies in (or is), else ''."""
    m = re.match(r'(?i)^(.*?[\\/]kitlib)(?=[\\/]|$)', p or '')
    return m.group(1) if m else ''


def _py_version_miss(code, names, raw, where):
    """<pkg>.__version__ / from <pkg> import __version__ of a package (first on where: the call's sys.path) whose __init__ defines none
    -> deny text (faults 2026-12-04..21: playwright.__version__ six times); another python (venv, uv run), a try, or names made at run time -> ''."""
    import importlib.machinery
    if _OTHER_PY.search(raw) or re.search(r'\btry\s*:', code):
        return ''
    for top in dict.fromkeys(n.split('.')[0] for n in names):
        if _is_std(top):
            continue
        if not re.search(rf'(?<![\w.]){re.escape(top)}\.__version__\b|\bfrom\s+{re.escape(top)}\s+import\s[^\n;]*\b__version__\b', code):
            continue
        spec = importlib.machinery.PathFinder.find_spec(top, where)
        have = _py_defs(spec.origin) if spec and (spec.origin or '').endswith('__init__.py') else None
        if have is not None and '__version__' not in have:
            return (f'kit guard: {top} defines no __version__ (AttributeError): '
                    f'import importlib.metadata as m; print(m.version({top!r})) (script-fault py-attr).')
    return ''


def _py_import_names(code):
    """Top names a code imports: import / from statements and importlib.import_module('<literal>'), relative ones dropped."""
    names = []
    for m in _PY_IMP.finditer(code):
        names += [m.group('f')] if m.group('f') else [re.split(r'\s+as\s+', x.strip())[0] for x in m.group('i').split(',')]
    names += _PY_IMPMOD.findall(code)   # importlib.import_module('<literal>') loads like an import (faults 2026-12-09)
    return [n for n in dict.fromkeys(names) if n and not n.startswith('.')]


def _py_plugin_deny(code):
    """A kitbag_<x> plugin imported straight -> the deny text ('' none): it fails under any sys.path (no kitbag names, no _kit path)."""
    plug = next((n for n in _py_import_names(re.sub(r'(?s)(\'\'\'|""").*?\1', '', code)) if re.match(r'kitbag_\w+$', n)), None)   # an import line inside a string is text
    return (f"kit guard: {plug} is a kitbag plugin: it gets kitbag's names (KIT_DIR, load_json, read) only through kitbag: "
            f"import kitbag; m = kitbag.plugin('{plug[7:]}') (script-fault kit-plugin).") if plug else ''


def py_import_miss(code, dir_, raw, what='python -c', cwd=''):
    """A python -c import that cannot load -> {'deny'} naming where the module lives (faults 2026-12-05: No module named, 'bossy' is not
    a package, NameError from a kitbag_<x> plugin imported straight); a guess (non-literal sys.path, an import inside try, cwd unknown) -> None
    (faults 2026-12-10: any except, even round a page wait, skipped the check)."""
    import importlib.machinery
    import sys
    names = _py_import_names(code)
    if (re.search(r'(?<!from )\bimportlib\.util\.', code) and re.search(r'\bimport\s+([\w.]+\s*,\s*)*importlib\b(?!\.)', code)
            and not re.search(r'\bimport\s+([\w.]+(\s+as\s+\w+)?\s*,\s*)*importlib\.util\b|\bfrom\s+importlib(\.util)?\s+import\b', code)):
        return {'deny': 'kit guard: import importlib does not load importlib.util (AttributeError): import importlib.util (script-fault py-attr).'}
    plug = _py_plugin_deny(code)
    if plug:
        return {'deny': plug}
    specs = [m.group('f') for m in _PY_SPECFILE.finditer(code)] if 'exec_module(' in code else []
    scan = _PY_IMPMOD.sub('', code)
    if (not dir_ or not names or _py_try_import(code) or re.search(r'importlib\.|import_module|__import__|runpy|os\.chdir|\bsite\.|\bfrom\s+sys\s+import\b|\bimport\s+sys\s+as\b', _PY_SPECLOAD.sub('', scan) if specs else scan)
            or re.search(r'PYTHONPATH', raw)
            or code.count('sys.path') != len(_PY_SYSPATH.findall(code))):
        return None   # a path or import the code builds itself
    front, back = [], []
    for m in _PY_SYSPATH.finditer(code):
        if m.group('op'):
            front.insert(0, m.group('p'))
        elif m.group('op2'):
            back.append(m.group('p2'))
        else:
            front = re.findall(r'[\'"]([^\'"\r\n]*)[\'"]', m.group('l')) + front
    rel = dir_ if cwd == '' else cwd   # a script: relative inserts follow the shell's cwd, its own folder comes first
    if not rel and any(not is_rooted(p) for p in front + back):
        return None
    here = [p if is_rooted(p) else _join_path(rel, p) for p in front] + [dir_]
    back = [p if is_rooted(p) else _join_path(rel, p) for p in back]
    for p in here + back:   # the warm guard server would keep a then-missing folder cached as None
        sys.path_importer_cache.pop(p, None)
    kit_lib = os.path.dirname(os.path.dirname(os.path.abspath(paths.__file__)))
    env = [p for p in sys.path if p and not os.path.abspath(p).lower().startswith(kit_lib.lower())]
    if what == 'python -c' and (ver := _py_version_miss(code, names, raw, here + back + [p for p in sys.path if p])):
        return {'deny': ver}
    pf, found = importlib.machinery.PathFinder, []
    for n in names:
        top = n.split('.')[0]
        if _is_std(top) or re.search(rf'(>\s*|\btee\s+(-\S+\s+)*|\b(cp|mv|install|Copy-Item|Move-Item)\s+(-\S+\s+)*\S+\s+|\b(Set-Content|Out-File|Add-Content)\s+(-\w+\s+)*|open\(\s*[\'"])\S*\b{top}\.py\b', raw):
            continue   # the call writes it first (faults 2026-12-09: a bossy.py path in an argument skipped the check)
        spec = pf.find_spec(top, here)
        if spec and spec.origin in (None, 'namespace') and '.' in n and not pf.find_spec(n.split('.')[1], list(spec.submodule_search_locations or [])):
            spec = None   # a folder without __init__.py that lacks the part (<kit>/skills/pokey: pokey.lib lives in <kit>/kitlib)
        if spec:
            parts = [os.path.basename(spec.origin or '')[:-3]] + n.split('.')[1:] + [w for m in re.finditer(rf'\bfrom\s+{re.escape(n)}\s+import[ \t]+([\w \t,]+)', code) for w in re.findall(r'(\w+)(?:\s+as\s+\w+)?', m.group(1))]
            if what == 'python -c' and any(re.fullmatch(r'test_\w*|\w+_test|conftest', p) for p in parts if p):
                return {'deny': f'kit guard: python -c imports a test module ({n}): its tests need the runner\'s setup (conftest, fixtures, '
                                f'sys.path): python -m pytest <its file>::<test> (kit tests: kit_tests.py) (script-fault py-import).'}
            if '.' in n and spec.submodule_search_locations is None and '__path__' in (_py_defs(spec.origin) or set()):
                spec = pf.find_spec(top, [os.path.dirname(os.path.dirname(spec.origin))]) or spec   # a kit entry setting __path__ is its folder's package: same checks
            if '.' in n and spec.submodule_search_locations is None:
                org = os.path.normpath(spec.origin)
                up = os.path.dirname(os.path.dirname(org))
                return {'deny': f'kit guard: {n}: {org} is a module, not the package {top}/ (its folder is on sys.path before {up}): put only '
                                f'{up} on sys.path, or with {os.path.dirname(org)} on it import the part straight (script-fault py-import).'}
            if (miss := py_attr_miss(code, n, spec)):
                return {'deny': miss}
            found.append((n, spec))
            continue
        if (any(f.find_spec(top, None) for f in sys.meta_path if f is not pf and hasattr(f, 'find_spec'))
                or pf.find_spec(top, env) or pf.find_spec(top, back)):
            continue
        lib = (_kitlib_of(dir_) or kit_lib).replace('\\', '/')
        at = ([f'sys.path.insert(0, {lib!r})'] if os.path.isdir(os.path.join(lib, top)) else
              [f'sys.path.insert(0, {lib!r}); from {d} import {top}' if os.path.isfile(os.path.join(lib, d, '__init__.py')) else f'sys.path.insert(0, {lib + "/" + d!r})'
               for d in _ls(lib, True) if os.path.isfile(os.path.join(lib, d, top + '.py'))
               and (what == 'python -c' or not os.path.isfile(os.path.join(lib, d, '__init__.py')))])   # a script's bare name (markdown): third-party, not _kit.markdown
        if not at:   # a third-party module: the command's python (venv, uv / poetry run, py -3.x) may differ from the guard's
            if _OTHER_PY.search(raw):
                return None
            venv, up = '', dir_
            for _ in range(8):   # the repo root is a few folders up
                venv = venv or next((os.path.join(up, v) for v in ('.venv', 'venv') if up and os.path.isdir(os.path.join(up, v))), '')
                up = _split_path(up) if up else ''
            how = f'the repo venv ({venv}) python, or crafty.py check' if venv else f'pip list; Glob {top}.py'
            return {'note': f'kit guard: {what} imports {n}, which this python lacks ({how}) (script-fault py-import).'}
        return {'deny': f'kit guard: {what} imports {n}, which its sys.path ({dir_} + its inserts) does not hold: a kit module: {at[0]} (script-fault py-import).'}
    loads = [f for f in (p if is_rooted(p) else _join_path(rel, p) for p in specs if rel or is_rooted(p))
             if os.path.isfile(f) and not re.search(r'(?i)[\\/]kitlib[\\/]', f)]   # outside kitlib: its own sys.path setup finds no kit
    return _py_kit_dep_miss(code, found, here + back, loads, kit_lib)


def _py_sets_path(src):
    """A module that edits sys.path before its first top-level kit import (faults 2026-12-11: a sys.path.append inside a later
    function of bossy/lib/usage.py runs only when called, its _kit import still failed)."""
    first = next((m.start() for m in _PY_TOPIMP.finditer(src) if not _is_std((m.group(1) or m.group(2)).split('.')[0])), -1)
    return any(m.start() < first for m in _PY_SETPATH.finditer(src))


def _py_kit_dep_miss(code, found, path, loads=(), kit_lib=''):
    """A kit module the code loads whose own top-level kit import that sys.path lacks -> {'deny'} (faults 2026-12-09: from lib import
    guard_scripts with only kitlib/crafty on sys.path: No module named '_kit'); a loaded module that edits sys.path itself -> None.
    loads: files run by spec_from_file_location outside a kitlib folder, checked against kit_lib even when they edit sys.path
    (a kit module copied to a work folder: its own setup finds no kit, faults 2026-12-09)."""
    import importlib.machinery
    pf, files = importlib.machinery.PathFinder, []
    for n, spec in found:
        if spec.origin and spec.origin.endswith('.py'):
            files.append((n, spec.origin))
        for m in re.finditer(rf'\bfrom\s+{re.escape(n)}\s+import[ \t]+([\w \t,]+)', code):   # from pkg import submodule
            for w in re.findall(r'(\w+)(?:\s+as\s+\w+)?', m.group(1)):
                files += [(f'{n}.{w}', os.path.join(d, w + '.py')) for d in spec.submodule_search_locations or [] if os.path.isfile(os.path.join(d, w + '.py'))]
    srcs = []
    for n, f in files:
        try:
            with open(f, encoding='utf-8', errors='replace') as fh:
                srcs.append((n, f, fh.read()))
        except OSError:
            continue
    for n, f, src in srcs:
        if (part := _py_part_miss(n, f, src, path)):
            return part   # checked before the own-path skip: the module's own inserts may miss its parts' folders
    if any(_py_sets_path(s) for _, _, s in srcs):
        srcs = []   # it puts its own folders on sys.path
    for f in loads:
        try:
            with open(f, encoding='utf-8', errors='replace') as fh:
                srcs.append((os.path.basename(f), f, fh.read()))
        except OSError:
            continue
    for n, f, src in srcs:
        lib = _kitlib_of(f) or (kit_lib if f in loads else '')
        if not lib:
            continue
        for a, b in _PY_TOPIMP.findall(src):
            dep = a or b
            top = dep.split('.')[0]
            if _is_std(top) or not pf.find_spec(top, [lib]):
                continue   # not a kit module
            fd = os.path.dirname(f)   # a loaded file also finds its own folder and its literal inserts
            s = pf.find_spec(top, path + [fd] + [p if is_rooted(p) else _join_path(fd, p) for m in _PY_SYSPATH.finditer(src) for p in [m.group('p') or m.group('p2')] if p]
                             if f in loads else path)
            if s and not ('.' in dep and s.submodule_search_locations is None):
                continue
            kl = lib.replace('\\', '/')
            return {'deny': f'kit guard: {n} ({f}) imports {dep}, which its sys.path does not hold as a package: put {kl} first: '
                            f'sys.path.insert(0, {kl!r}), then import it by its full name (script-fault py-import).'}
    return None


_PY_PART = re.compile(r'(?m)^_part\(\s*[\'"](\w+)[\'"]')   # a column-0 _part('x'): <stem>_x.py runs in the module's namespace


def _py_part_miss(n, f, src, path):
    """A kit module's part (_part('x') -> <stem>_x.py, exec'd in its namespace) whose top-level kit import neither the call's sys.path,
    a top-level import of the module nor any sys.path line of the module names -> {'deny'} (faults 2026-12-22: video_detect.py import
    kitbag after a video.py edit put only kitlib on sys.path)."""
    import importlib.machinery
    pf, lib = importlib.machinery.PathFinder, _kitlib_of(f)
    if not lib:
        return None
    fd, stem = os.path.dirname(f), os.path.basename(f)[:-3]
    seen = set()
    for m in _PY_PART.finditer(src):
        x, before = m.group(1), src[:m.start()]   # only lines above this _part ran before it (a later function's insert is too late)
        if x in seen:
            continue
        seen.add(x)
        sets = ' '.join(re.findall(r'(?m)^.*\bsys\.path\b.*$', before)).replace('"', "'")
        try:
            with open(os.path.join(fd, f'{stem}_{x}.py'), encoding='utf-8', errors='replace') as fh:
                part = fh.read()
        except OSError:
            continue
        for a, b in _PY_TOPIMP.findall(part):
            top = (a or b).split('.')[0]
            if _is_std(top) or re.search(rf'(?m)^(from|import)\s+{re.escape(top)}\b', before):
                continue   # stdlib, or already in sys.modules
            home = next((d for d in [lib] + [os.path.join(lib, s) for s in _ls(lib, True)] if pf.find_spec(top, [d])), '')
            if not home or pf.find_spec(top, path + [fd]) or re.search(rf"[/\\']{re.escape(os.path.basename(home))}'", sets):
                continue
            kl = home.replace('\\', '/')
            return {'deny': f'kit guard: {n} ({f}) runs its part {stem}_{x}.py, which imports {top} at load, but no sys.path line of {stem}.py '
                            f'above _part({x!r}) puts {kl} on it (ModuleNotFoundError): add it beside {stem}.py\'s top-level sys.path edit (script-fault py-import).'}
    return None


def py_shell_expand(code, raw):
    """python -c "<code>": each $X / ${X} as bash expands it when the call sets X to a literal first (shell_var); '<code>': unchanged
    (faults 2026-12-09: KeyError 'body' from glob.glob('$O/evidence/...')[0])."""
    at = raw.find(code.strip()[:40]) if raw and '$' in code else -1
    if at < 0 or not re.search(r'-c\s+"\s*$', raw[:at]):
        return code
    pre = re.sub(r'(?:^|[;&|\n(])\s*(?:export\s+)?\w+=[^;&|\n]*', '', raw[:at])   # the steps before the code, minus the X= sets

    def sub(m):   # $X an earlier step names (-Save "$F") may be a file that step writes: unchanged
        n = m.group(1).strip('{}')
        v = None if re.search(rf'\$(?:{n}\b|\{{{n}\}})', pre) else shell_var(m.group(0), raw)
        return m.group(0) if v is None else v
    return re.sub(r'\$(\w+|\{\w+\})', sub, code)


def py_argv(code, args):
    """python -c "<code>" <path> ...: sys.argv[N] (+ '<literal>') -> that literal path word (faults 2026-12-10: KeyError 'next' from
    open(sys.argv[1]); 2026-12-11: sys.path[:0] = [sys.argv[1] + '/..'] lacked kitlib for _kit)."""
    lit = [a if re.search(r'[\\/.]', a) and not re.search(r'[$`*?\'"]', a) else None for a in args]

    def sub(m):
        n, more = int(m.group(1)), re.match(r'\s*[-+*/%.\[(]', m.string[m.end():])   # more built on it: no guess
        return repr(lit[n - 1] + (m.group(3) or '')) if 0 < n <= len(lit) and lit[n - 1] and not more else m.group(0)
    return re.sub(r'''\bsys\.argv\[\s*(\d+)\s*\](?:\s*\+\s*(['"])([^'"\\\r\n]*)\2)?''', sub, code)


def py_const_open(code):
    """f = '<literal>' (set once, no loop target) and open(f ...) -> open('<literal>' ...) (faults 2026-12-10: AttributeError .get over a name holding the file)."""
    for m in re.finditer(r'(?:^|[;\n])[ \t]*(\w+)[ \t]*=[ \t]*(r?([\'"])[^\'"\r\n{}$*?%]+\3)[ \t]*(?=[;\n]|$)', code):
        v = re.escape(m.group(1))
        if _const_ok(code, m.group(1)):
            code = re.sub(rf'(?<![\w.])open\(\s*{v}(?=\s*[,)])', lambda _m: 'open(' + m.group(2), code)
    return code


def _const_ok(code, name):
    """name is bound once and only read as the file of a builtin open() in read mode (no parameter, loop target, import, write)."""
    import ast
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return False
    ns = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == name]
    reads = {id(c.args[0]) for c in ast.walk(tree) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == 'open' and c.args
             and not any(isinstance(a, ast.Constant) and isinstance(a.value, str) and re.search('[wax+]', a.value) for a in c.args[1:2] + [k.value for k in c.keywords if k.arg == 'mode'])}
    return (sum(not isinstance(n.ctx, ast.Load) for n in ns) == 1 and all(id(n) in reads for n in ns if isinstance(n.ctx, ast.Load))
            and not any(isinstance(n, ast.arg) and n.arg == name or isinstance(n, ast.alias) and (n.asname or n.name) == name for n in ast.walk(tree)))


def _loop_end(code, m):
    """End offset of the for-block m heads (a one-line body: its own line); an open after the loop reads one item only."""
    nl = code.find('\n', m.end())
    if nl < 0 or code[m.end():nl].strip():
        return len(code) if nl < 0 else nl
    e = re.search(rf'(?m)^(?!{re.escape(m.group("ind"))}[ \t]+\S|[ \t]*$)', code[nl + 1:])
    return nl + 1 + e.start() if e else len(code)


def py_loop_files(code):
    """for f in ['a.json', 'b.json']: ... open(f) once, or for r in (1, 2): ... open(f'run{r}.json') once -> one code per file (the loop
    replaced by f = <item>; if 1:, the open by the file literal), else [] (faults 2026-12-21: print(f) kept open(f) unwalked; an f-string path)."""
    if re.search(r'[\'"][wax]\+?b?[\'"]', code):
        return []
    for m in re.finditer(r'(?m)^(?P<ind>[ \t]*)for[ \t]+(?P<v>\w+)[ \t]+in[ \t]*[\[(](?P<l>(?:\s*(?:([\'"])[^\'"\r\n{}$*?%]+\4|\d+)\s*,?){2,6})\s*[\])][ \t]*:', code):
        v, items = m.group('v'), re.findall(r'([\'"])([^\'"\r\n]+)\1|(\d+)', m.group('l'))
        op = list(re.finditer(rf'\bopen\(\s*(?:{v}|f([\'"])(?P<t>[^\'"\r\n{{}}]*\{{{v}\}}[^\'"\r\n{{}}]*)\1)(?=\s*[,)])', code))
        if len(op) == 1 and m.end() < op[0].start() < _loop_end(code, m) and not re.search(rf'\b{v}\s*=(?!=)', code) \
                and (op[0].group('t') or all(q and re.search(r'\.\w{2,5}$', x) for q, x, _ in items)):
            break   # the first loop whose own open reads its name (a loop over numbers before it opens nothing)
    else:
        return []
    o, out = op[0], []
    for q, x, n in items:   # the source's own quoting: a path keeps its backslashes as written
        lit = o.group(1) + o.group('t').replace('{' + v + '}', x or n) + o.group(1) if o.group('t') else q + x + q
        out.append(code[:m.start()] + f"{m.group('ind')}{v} = {q + x + q if q else n}\n{m.group('ind')}if 1:" + code[m.end():o.start()] + f'open({lit}' + code[o.end():])
    return out


def _load_certain(code, lds):
    """Every json load line runs: no branch, short-circuit, loop skip or deferred call in the code (py_loop_files' `if 1:` is no branch)."""
    body = re.sub(r'(?m)^[ \t]*if 1:[ \t]*$', '', code)
    if re.search(r'(?m)^[ \t]*(elif|while|for|def|class|with)\b|\b(if|and|or|lambda|continue|break|return)\b', body):
        return False
    ind = min((len(ln) - len(ln.lstrip()) for ln in body.splitlines() if ln.strip()), default=0)
    return all(len(ln) - len(ln.lstrip()) == ind for ln in lds)


_SAVE_LIT = 'pokey-save.json'   # stands for a file an earlier pokey.py api -Save step of the same call writes
_POKEY_SAVE = re.compile(r'\bpokey(?:\.py)?\b[^;&|\n]*?\sapi\b[^;&|\n]*?\s-Save\s+["\']?(?P<s>[^\s"\';&|]+)')


def py_save_open(code, raw, at, dir_=''):
    """json.load(open(<the file an earlier pokey.py api -Save step writes>)) -> (code opening _SAVE_LIT, the -Save layout with unknown
    values, the path as written), else (code, None, '') (faults 2026-12-09: for a in d / d.get('body', d) over {meta, request, response})."""
    names = {re.sub(r'\.json$', '', _leaf_name(m.group('s'))) for m in _POKEY_SAVE.finditer(raw[:at])} if raw and at and at > 0 else set()
    m = re.search(r'\bjson\.load\(\s*open\(\s*r?([\'"])(?P<f>[^\'"\r\n]+)\1', code) if names else None
    one = names and not m and len(re.findall(r'\bglob\(', code)) == 1
    g = _PY_GLOB.search(code) if one else None   # v = glob.glob('<dir>/*<name>*.json'); open(v[0]) (faults 2026-12-14)
    fg = None if g or not one else re.search(r'(?m)^(?P<ind>[ \t]*)for[ \t]+(?P<v>\w+)[ \t]+in[ \t]+glob\.glob\(\s*r?(?P<q>[\'"])(?P<p>[^\'"\r\n]+)(?P=q)\s*\)[ \t]*:', code)   # for f in glob(p): open(f) (faults 2026-12-21)
    gp = (g or fg).group('p') if g or fg else ''
    leaf = _leaf_name(gp).lower()
    pick = g and _PY_GLOB_PICK.fullmatch(g.group('e').strip()) and len(re.findall(rf"\bopen\(\s*{g.group('v')}\s*[,)]", code)) == 1 \
        and len(re.findall(rf"\b{g.group('v')}\s*=(?!=)", code)) == 1   # v = glob(p)[0]; open(v) (faults 2026-12-22)
    ok = (pick or g and re.fullmatch(r'glob\.glob\([^)]*\)', g.group('e').strip()) and re.search(rf"\bopen\(\s*{re.escape(g.group('v'))}\[\s*(0|-1)\s*\]", code)
          or fg and len(re.findall(rf"\bopen\(\s*{fg.group('v')}\s*[,)]", code)) == 1 and not re.search(rf"\b{fg.group('v')}\s*=(?!=)", code))
    if ok and any(n.lower() in leaf and fnmatch.fnmatch(n.lower() + '.json', leaf) for n in names) \
            and not re.search(r'[*?\[]', re.sub(r'[^\\/]*$', '', gp)) \
            and not glob.glob(gp if is_rooted(gp) or re.match(r'^[A-Za-z]:', gp) or not dir_ else _join_path(dir_, gp)):   # a file there now: no layout guess
        if fg:
            out = code[:fg.start()] + f"{fg.group('ind')}{fg.group('v')} = {_SAVE_LIT!r}\n{fg.group('ind')}if 1:" + code[fg.end():]
            return re.sub(rf"\bopen\(\s*{fg.group('v')}(?=\s*[,)])", lambda _m: f'open({_SAVE_LIT!r}', out), _save_doc(), gp
        out = code[:g.start('e')] + (repr(_SAVE_LIT) if pick else f'[{_SAVE_LIT!r}]') + code[g.end('e'):]
        out = re.sub(rf"\bopen\(\s*{re.escape(g.group('v'))}" + (r'(?=\s*[,)])' if pick else r'\[\s*(0|-1)\s*\]'), lambda _m: f'open({_SAVE_LIT!r}', out)
        return out, _save_doc(), g.group('p')
    if not m or re.sub(r'\.json$', '', _leaf_name(m.group('f'))) not in names:
        return code, None, ''
    f = m.group('f')
    if '$' not in f and os.path.isfile(f if is_rooted(f) or re.match(r'^[A-Za-z]:', f) or not dir_ else _join_path(dir_, f)):
        return code, None, ''   # a file there now (maybe another one of the same name): no layout guess
    return code[:m.start('f')] + _SAVE_LIT + code[m.end('f'):], _save_doc(), m.group('f')


def _save_doc():
    u = _J_UNK   # the layout kitlib/pokey/lib/api.py writes (pokey SKILL.md step 3); body: whatever the server sent
    return {'meta': dict.fromkeys(('code', 'check', 'target', 'tenant', 'user', 'at', 'durationMs', 'tool'), u),
            'request': dict.fromkeys(('method', 'url', 'headers', 'body'), u), 'response': dict.fromkeys(('status', 'headers', 'body'), u)}


def _alone(raw, at):
    """Only cd / export / VAR= run before raw[at:] (steps split on && || ; | & newline): no earlier step writes what it reads."""
    return at >= 0 and all(re.match(r'\s*(cd\s|export\s|\w+=\S*\s*$|$)', s) for s in re.split(r'&&|\|\||[;|\n]|(?<![<>])&(?!>)', raw[:at].rstrip())[:-1])   # 2>&1 / &> are redirects; rstrip: code opening on a new line (faults 2026-12-22)


def py_glob_one(code, dir_, raw='', at=None):
    """v = glob.glob('<literal>') matching one file, opened as v[0] / v[-1] -> the code with that file literal; else the code unchanged
    (faults 2026-12-08: KeyError 'events' read from the one pokey -Save file a glob found). Only cd / export / VAR= run before it
    (another step may write the file the glob finds); wildcards in the last path part only (no tree walk inside the hook).
    at: where the code starts in raw (None: found from the code, which py_shell_expand may have changed)."""
    m = _PY_GLOB.search(code) if dir_ and len(re.findall(r'\bglob\(', code)) == 1 else None
    pick = _PY_GLOB_PICK.fullmatch(m.group('e').strip()) if m else None   # v = sorted(glob(p))[-1]: v is the path itself (faults 2026-12-09)
    if not m or not (pick or _PY_GLOB_ONLY.fullmatch(m.group('e').strip())) or re.search(r'[*?\[]', re.sub(r'[^\\/]*$', '', m.group('p'))):
        return code
    if not _alone(raw, (raw.find(code.strip()[:40]) if raw else 0) if at is None else at):
        return code
    v, p = re.escape(m.group('v')), m.group('p')
    hits = glob.glob(p if is_rooted(p) or re.match(r'^[A-Za-z]:', p) else _join_path(dir_, p))
    if pick:
        hits = [sorted(hits)[int(pick.group('i'))]] if hits and (pick.group('s') or len(hits) == 1) else []
        if not hits or not os.path.isfile(hits[0]) or not re.search(rf'\bopen\(\s*{v}\s*[,)]', code):
            return code
        lit = repr(hits[0].replace('\\', '/'))
        out = code[:m.start('e')] + lit + code[m.end('e'):]
        return re.sub(rf'\bopen\(\s*{v}(?=\s*[,)])', lambda _m: 'open(' + lit, out)
    if len(hits) != 1 or not os.path.isfile(hits[0]) or not re.search(rf'\bopen\(\s*{v}\[\s*(0|-1)\s*\]', code):
        return code
    lit = repr(hits[0].replace('\\', '/'))
    out = code[:m.start('e')] + '[' + lit + ']' + code[m.end('e'):]
    return re.sub(rf'\bopen\(\s*{v}\[\s*(0|-1)\s*\]', lambda _m: 'open(' + lit, out)


def py_file_read(code, dir_, raw, args=()):
    """Flag missing literal file/module reads (with near-match suggestions) or unverified direct key indexing on json.load results.
    args: the words after the -c code (sys.argv[1:])."""
    try:
        im = py_import_miss(code, dir_, raw)
    except Exception:   # a finder's own error: no guess (a guard crash blocks the call)
        im = None
    if im:
        return im
    at0, src = raw.find(code.strip()[:40]) if raw else 0, code.strip()
    code, save_doc, save_f = py_save_open(py_glob_one(py_argv(py_const_open(py_shell_expand(code, raw)), args), dir_, raw, at0), raw, at0, dir_)
    if re.search(r'\b(exists|isfile|is_file|glob)\(|\bexcept\b|\bwalk\(|listdir\(', _PY_PRINT_GLOB.sub('', code), re.I):
        return None   # the code checks or lists itself
    src_n = _PY_PRINT_GLOB.sub('', src)   # a printed glob guards no open and names no file twice (faults 2026-12-22)
    raw_n = raw.replace(src, src_n) if src in raw else raw
    opens = [m.group('f') for m in _PY_OPEN.finditer(code)
             if not re.search(r'^\s*,\s*[\'"][^\'"]*[wax+]|\bmode\s*=\s*[\'"][^\'"]*[wax+]', m.group('rest'), re.I)]   # a write mode: made here
    loops = []
    if not re.search(r'([\'"])[wax]\+?b?\1', code, re.I):
        for lm in re.finditer(r'\bfor\s+(?P<v>\w+)\s+in\s*[\[(](?P<l>[^\])\r\n]*)[\])]', code):   # for f in ['a.json', ...]: open(f)
            if re.search(rf'\bopen\(\s*{lm.group("v")}\b', code, re.I):
                loops += [m.group('f') for m in re.finditer(r'([\'"])(?P<f>[^\'"{}$*?%]+\.\w{2,5})\1', lm.group('l'))]
        for lm in re.finditer(r'\bfor\s+(?P<v>\w+)\s+in\s+sys\.argv\[\s*1\s*:\s*\]', code):   # for f in sys.argv[1:]: open(f) (faults 2026-12-14)
            if re.search(rf'\bopen\(\s*{lm.group("v")}\s*[,)]', code) and not re.search(r'\bif\b', code):   # a bare open(f) over every word
                loops += [a for a in args if a[:1] != '-' and re.search(r'[\\/.]', a) and not re.search(r'[$`*?\'"]', a)]

    def resolve(f):
        f = drive_path(f.replace('\\\\', '\\'))
        if re.match(r'^[A-Za-z]:|^\\\\', f):
            return f
        return _join_path(dir_, f) if dir_ and not is_rooted(f) else None   # /x and no cwd: unknown
    for f in dict.fromkeys(opens + loops):
        p = resolve(f) if f != _SAVE_LIT else None
        if not p or os.path.isfile(p):
            continue
        leaf = _leaf_name(p)
        if _named_twice(raw_n, leaf, src_n):
            continue   # named twice: an earlier step may write it (a grep / ls / git ls-files of it writes nothing: faults 2026-12-11)
        up = _split_path(p)
        if not up or not _split_path(up):
            continue
        if not os.path.isdir(up):   # a missing folder on the way (faults 2026-12-20: a deps store with no node_modules)
            have, miss = up, ''
            while have and _split_path(have) and not os.path.isdir(have):
                have, miss = _split_path(have), _leaf_name(have)
            if have and _split_path(have) and _alone(raw, at0) and not _named_twice(raw_n, miss, src_n):   # an earlier step (npm ci, clone, unzip) may make it
                return {'deny': f'kit guard: the python code opens {f}, but the folder {up} does not exist (nearest existing: {have}): Glob the real file there first (script-fault path-missing).'}
            continue
        stem = leaf[:6]
        near = [x for x in _ls(up, False) if x.lower().startswith(stem.lower())][:8]
        deep, queue = [], [(up, 0)]
        while queue and len(deep) < 3:   # EnumerateFiles(up, leaf, depth 2)
            d, lv = queue.pop(0)
            try:
                with os.scandir(d) as it:
                    for e in it:
                        if e.is_file() and e.name.lower() == leaf.lower() and len(deep) < 3:
                            deep.append(d.rstrip('\\/') + os.sep + e.name)
                        elif e.is_dir() and lv < 2:
                            queue.append((e.path, lv + 1))
            except OSError:
                pass
        has = f"found at: {', '.join(deep)}" if deep else f"{up} holds: {', '.join(near)}" if near else f'{up} has no {stem}* file'
        return {'deny': f'kit guard: the python code opens {f}, which does not exist ({has}): open the real file (Glob finds it); a file made first: check os.path.exists (script-fault path-missing).'}
    for m in _PY_OPEN.finditer(code) if _alone(raw, at0) else ():   # no earlier step makes the folder   # open('<folder>/x', 'w') into a folder that is not there (faults 2026-12-14: FileNotFoundError writing findings.json)
        if not re.search(r'^\s*,\s*[\'"][^\'"]*[wax]|\bmode\s*=\s*[\'"][^\'"]*[wax]', m.group('rest'), re.I) or code[:m.start()].endswith('.') \
                or re.search(r'mkdir|makedirs|exist_ok|New-Item|-OutDir|-Save|\bis_?dir\(|chdir\(|copytree\(|extract(all)?\(|unpack_archive\(|\bmove\(|rename\(|subprocess|os\.system\(', src + raw):
            continue
        p = resolve(m.group('f'))
        up = _split_path(p) if p else None
        if up and _split_path(up) and not os.path.isdir(up):
            have = _split_path(up)
            while have and _split_path(have) and not os.path.isdir(have):
                have = _split_path(have)
            return {'deny': f'kit guard: the python code writes {m.group("f")}, but the folder {up} does not exist (nearest existing: {have}): os.makedirs({up!r}, exist_ok=True) first (script-fault path-missing).'}
    each = py_loop_files(code)   # for f in ['a.json', 'b.json']: json.load(open(f)): each file's walk, one at a time (faults 2026-12-16: .get on a str in the 2nd file)
    if each:
        return next((r for r in (py_file_read(c, dir_, raw, args) for c in each) if r and 'data-shape' in str(r)), None)
    # keys: one json.load of one literal file this command does not write (a note: Counter, regex groups, second sources stay possible)
    jl, cut = _PY_JL.search(code), None
    if (not jl and (jt := _PY_JT.search(code))   # t = open(x).read(); json.loads(t[t.find('{'):]), each json.loads on t (... if ... else json.loads(t)) (faults 2026-12-08)
            and not re.search(r'\bjson\.load\(', code)):   # another json.loads(x) is walked: unknown text there, a string value parsed
        tv = re.escape(jt.group('v'))
        cuts = [(m.group('c') or '', bool(m.group('e'))) for m in re.finditer(   # t[t.find('{'):] or up to its last } (t.rindex('}')+1)
            rf'\bjson\.loads\(\s*{tv}\s*(?:\[\s*{tv}\.(?:find|index)\(\s*([\'"])(?P<c>[{{\[])\1\s*\)\s*:\s*(?P<e>{tv}\.r(?:find|index)\(\s*([\'"])[}}\]]\4\s*\)\s*\+\s*1\s*)?\]\s*)?\)', code)]
        jl, cut = (jt, list(dict.fromkeys(cuts))) if cuts and len(cuts) == len(re.findall(rf'\bjson\.loads\(\s*{tv}\b', code)) else (None, None)   # another cut (t[5:]): no guess
    if (not jl or (cut is None and len(re.findall(r'\bjson\.load\(', code)) != 1)   # a json.loads too: no other source below, so it parses the document's own text (faults 2026-12-08)
            or len(re.findall(r'\bopen\(', code)) - len(_PY_WOPEN.findall(code)) - len(_py_text_reads(code)) != 1   # a second file read: its keys are not the first one's; a write or a text read is no source
            or re.search(r'\bsys\.(argv|stdin)|\bopen\(\s*(?![rR][\'"])[A-Za-z_]|\.read_(text|bytes)\(|\bcsv\.|environ\[|urlopen|requests\.|subprocess', code, re.I)):
        return None
    f = save_f or (jl or jt).group('f')
    p = resolve(f)
    if not save_doc and (not p or _named_twice(raw, _leaf_name(p), src) or not os.path.isfile(p) or os.path.getsize(p) > JSON_WALK_MAX_BYTES):   # cap up from 256 KB: big report files are walked too (fault 2026-12-18: a 1.7 MB report, an empty filtered list indexed [0]); the walk's budget still bounds the cost
        return None
    dv_rx = r'\b(\w+)\s*=\s*' + (r'json\.load\(\s*open\(' if cut is None else rf"json\.loads\(\s*{jt.group('v')}\b")   # cut set: jl is the text read jt

    def own(k):   # a key the code makes itself
        q = re.escape(k)
        return re.search(rf'([\'"]){q}\1\s*:|\[\s*([\'"]){q}\2\s*\]\s*([-+*/|&]|//)?=(?!=)|\b{q}\s*=(?!=)', code, re.I)
    want = [] if save_doc else list(dict.fromkeys(k for k in ((m.group('k1') or m.group('k2')) for m in _PY_WANT.finditer(code)) if not own(k)))
    try:
        text = ''
        if not save_doc:
            with open(p, encoding='utf-8-sig') as fh:
                text = fh.read()
        for i, (c, e) in enumerate(cut or [('', False)]):   # the code's own cuts (the text from its first { or [): the first that parses
            try:
                doc = save_doc or json.loads(text[text.find(c):text.rfind('}' if c == '{' else ']') + 1 if e else None] if c else text)
                break
            except ValueError:
                if i == len(cut or ['']) - 1:
                    raise
    except ValueError as e:   # Python's json message, not .NET's
        lds = [ln for ln in code.splitlines() if re.search(r'\bjson\.loads?\(', ln)]   # each load unindented and unconditional: a certain crash
        if str(e).startswith('Extra data') and not re.search(r'\bexcept\b|raw_decode|suppress\(', code) and all(ln == ln.lstrip() and not re.search(r'\bif\b', ln) for ln in lds):
            return {'deny': f'kit guard: {f} holds more than one JSON document or text after it ({str(e).splitlines()[0]}): json.JSONDecoder().raw_decode(text[text.find(<first {{ or [>):])[0] reads the first; a .jsonl: one json.loads per line (script-fault json-extra).'}
        if str(e).startswith('Expecting value') and not re.search(r'\bexcept\b|raw_decode|suppress\(', code) and lds and _load_certain(code, lds):   # faults 2026-12-17: empty evidence files, a failed writer hidden by 2>/dev/null
            what = 'does not start with JSON' if getattr(e, 'pos', 0) == len(text) - len(text.lstrip()) else 'breaks off mid-document (a cut or half-written file)'
            return {'deny': f'kit guard: {f} {what} ({str(e).splitlines()[0]}): empty or cut means the writer that made it failed and hid the error (check its exit code, rerun it); kitbag.py shape {f} shows what it holds (script-fault data-shape).'}
        return {'note': f'kit guard: {f} is not one JSON document ({str(e).splitlines()[0]}): a .jsonl is one json.loads per non-empty line; kitbag.py shape {f} shows what it holds (script-fault data-shape).'}
    except OSError:
        return None
    dv = re.search(dv_rx, code)
    for lm in re.finditer(rf'\bfor\s+(\w+)\s+in\s+{re.escape(dv.group(1)) if dv else "@"}(?:\[\s*([\'"])([^\'"\r\n]+)\2\s*\]|\.get\(\s*([\'"])([^\'"\r\n]+)\4\s*\))\s*:', code):
        k, lv = lm.group(3) or lm.group(5), lm.group(1)   # for x in d['k']: x.get(...) over an object walks its keys (faults 2026-12-04: 'str' has no 'get')
        if isinstance(doc, dict) and isinstance(doc.get(k), dict) and re.search(rf'\b{lv}(\.get\(|\[\s*[\'"])', code) and '.items()' not in code:
            return {'deny': f"kit guard: {f}[{k!r}] is an object ({json_shape(doc[k])[:200]}): a for loop over it yields its keys (str); "
                            f"loop over [{k!r}].items() or .values() (script-fault data-shape)."}
    try:   # the reads run on the real document: the first one Python would refuse (a key one item lacks, .get on a string)
        hit = py_json_walk(code, doc, src=jl.group('v') if 'v' in jl.re.groupindex else None)
    except Exception:   # the walk's own error: no guess (a guard crash blocks the call)
        hit = None
    walk = {'deny': f'kit guard: {f}: line {hit[0]} `{hit[1]}` fails on this file: {hit[2]}. kitbag.py shape {f} prints the tree; test the key '
                    '(.get, in, isinstance) (script-fault data-shape).'} if hit else None
    miss = json_keys(doc, want) if want else []
    if not miss:   # a key found deeper only: indexed straight off the loaded document, the top level must hold it (faults 2026-12-04: KeyError 'checks')
        v = dv
        head = rf'\b{re.escape(v.group(1))}' if v else r'json\.load\(\s*open\([^)]*\)\s*\)' if cut is None else r'(?!)'
        again = v and (len(re.findall(rf'\b{re.escape(v.group(1))}\s*=(?!=)', code)) > 1   # a reassigned name is no longer the document
                       or re.search(rf'\b{re.escape(v.group(1))}\s*=\s*json\.loads?\((?:[^()\n]|\([^()\n]*(?:\([^()\n]*\))?[^()\n]*\))*\)\s*\[', code))   # nor a part of it (d = json.load(...)['response'])
        top = [] if again else [m.group(2) for m in re.finditer(head + r'\[\s*([\'"])([^\'"\r\n]{1,80})\1\s*\]', code) if not own(m.group(2))]
        miss = [k for k in dict.fromkeys(top) if not isinstance(doc, dict) or k not in doc]
        if miss:
            tl = f'top level keys: {", ".join(map(str, list(doc)[:12]))}' if isinstance(doc, dict) else f'a top level {type(doc).__name__}, not an object'
            why = f'kit guard: {f}[{miss[0]!r}]: the top level has no such key ({tl}); kitbag.py shape {f} prints the tree (script-fault data-shape).'
            q = re.escape(miss[0])
            tested = re.search(rf'([\'"]){q}\1\s+(not\s+)?in\b|\.get\(\s*([\'"]){q}\3|\bisinstance\(|\bif\b[^:\n]*\belse\b', code)   # a branch may skip it
            return (walk or {'note': why}) if tested else {'deny': why}   # a note let the KeyError run anyway (faults 2026-12-05)
        return walk
    if walk:
        return walk
    shape = json_shape(doc)
    if _ulen(shape) > 400:
        shape = shape[:400] + '...'
    keys = ', '.join(f"'{k}'" for k in miss)
    return {'note': f'kit guard: {f} has no key {keys} at any depth; it holds {shape}. kitbag.py shape {f} prints the tree; index the keys it has (script-fault data-shape).'}


# ---- edits: Write / Edit / MultiEdit content of an agent's own script (case clash); only new problems count
def script_edit(path, tool_input):
    """Validate Write/Edit script targets against notebook overwrite or agent-script case-clash rules."""
    ti = tool_input or {}
    fp = str(ti.get('file_path') or '')
    if re.search(r'\.ipynb$', fp, re.I) and os.path.isfile(fp) and base_mode('notebook') == 'on':
        return (f"kit guard: Write / Edit of a notebook breaks its JSON cells: use {base_tool('NotebookEdit')}, e.g. NotebookEdit notebook_path <file> "
                'cell_id <id> new_source <code> (base-tool notebook; skills/crew/SKILL.md "Base tools first")')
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


# ---- commands: shim quotes, bash -n, shell -Command payloads, MSYS path conversion, case-clashing agent scripts
_DOC_BODY = re.compile(_HD_RX)   # groups: 3 the opener's rest of line, 4 the body
_HD_PS1 = [re.compile(r'(?ms)(?<!>)>\s*["\']?(?P<f>[^\s"\'<>;&|]+\.ps1)["\']?\s*<<-?\s*(?P<q>[\'"]?)(?P<t>\w+)(?P=q)[^\n]*\n(?P<b>.*?)^\s*(?P=t)\s*$'),   # ref-ok: a heredoc writing a PowerShell script
           re.compile(r'(?ms)<<-?\s*(?P<q>[\'"]?)(?P<t>\w+)(?P=q)\s*(?<!>)>(?!>)\s*["\']?(?P<f>[^\s"\'<>;&|]+\.ps1)["\']?[^\n]*\n(?P<b>.*?)^\s*(?P=t)\s*$')]   # ref-ok: a heredoc writing a PowerShell script
_HD_PY = [re.compile(rx.pattern.replace(r'\.ps1', r'\.py')) for rx in _HD_PS1]   # ref-ok: the same heredoc writing a Python script
_AGENT_PS1 = re.compile(r'(?:-File\s+|(?:^|[;|&(\n]\s*)(?:[&.]\s+)?)[\'"]?(?P<p>[^\s\'"`;|&(){}]+[\\/]work[\\/]agents[\\/][^\s\'"`;|&(){}]+\.ps1)\b')   # ref-ok: an agent's own PowerShell script
_MS_LEAF = re.compile(r'^(node|python[\d.]*|py|pwsh|powershell|java|javac|mvnw?|mvnd|gradlew?|npx|npm|yarn|pnpm|adb|dotnet|glab|gh|aws|docker|kubectl|curl|ffmpeg|git)$', re.I)   # ref-ok: Windows programs a typed command may start
_MS_AT = r'(^|^[^=]*=|")/'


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
                   else "Feed the code on stdin: python -X utf8 - <<'EOF' (<= 8 lines)")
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
    if is_bash and re.search(r'[\'"`(]|<<', raw) and (be := bash_parse(raw)):
        return (f"kit guard: Bash cannot parse this command (bash -n: {be}): an unbalanced quote or heredoc marker. Fix the quoting and keep it one "
                "level deep (code in '...', a ' inside it as '\\''); a program over 8 lines: Write a file and run it (script-fault sh-quote).")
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
            return (r"""kit guard: the Bash tool turns \\ into \ before bash runs (in heredoc bodies, '...', outside quotes, \\\\ in "..."; a written '\\n' """
                    r"""arrives as '\n': SyntaxError: unterminated string literal). Write the program or file with the Write tool (""" + fix +
                    ' x.py) and run it (script-fault py-shell-source).')
        if ansi_cr(body):
            return (r"""kit guard: a $'\r' inside $(...) loses its CR in Git Bash, two in one "..." fail (eval: unexpected EOF while looking for a """
                    r"""matching paren; bash -n passes; a .sh file fails the same way): set cr=$'\r' before the $(...) and use "$cr", or tr -d '\r' """
                    '(script-fault sh-quote).')
    ms_ins, ms_from, ms_why = [], 0, None   # msys rewrite: each bad segment's place in the command (in order)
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
            if (pc := py_code(fw)) and (fr := py_file_read(pc, ps_dir, raw)):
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
        # board msg with no sender after a board verb's -Session in the same call: that session sends it (faults 2026-12-21: 3 usage errors)
        if (is_bash and s_at >= 0 and (bi := next((k for k in range(wi, min(wi + 5, len(words))) if words[k].endswith('bossy.py')), -1)) >= 0
                and words[bi + 1:bi + 3] == ['board', 'msg'] and not {'-Agent', '-From', '-Session'} & set(words) and not re.search(r'\b(KIT|CLAUDE)_AGENT=', raw)
                and not re.search(r'[<>]', re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", '', st))
                and len(ses := set(re.findall(r'\bboard\s+(?:check|beat|leave)\b[^;&|\n]*?\s-Session\s+([\w.@:-]+)(?=\s|$|[;&|)])', body))) == 1):   # appended: positionals after -Session are lost
            jv_ed.append((s_at + len(st), 0, f' -Session {next(iter(ses))}', 'board msg had no sender: the -Session this call gives board check / beat sends it (script-fault board-msg-sender)'))
        # python -c code the shim breaks: the real python.exe runs it
        if py_r and (pc := py_code(words)) and _py_risky(pc):
            if s_at < 0 or not re.match(r'^python3?$', words[wi], re.I) or not (cw := cmd_word_at(seg, wi, s_at, st)):
                return shim_deny
            jv_ed.append((cw[0], cw[1], f'"{py_r}"', f'python here is a .bat shim that breaks python -c code: "{py_r}" runs it (script-fault py-shim-quote)'))
        # timeout <n> python: a killed python loses its buffered output (faults 2026-12-08: 'Bash returned no output')
        if (is_bash and s_at >= 0 and re.match(r'^(python[\d.]*|py)$', leaf) and 'timeout' in [w.lower() for w in words[:wi]]
                and 'time' not in [w.lower() for w in words[:wi]]   # VAR=1 time ...: bash no longer reads time as its keyword
                and '-u' not in words[wi + 1:] and not any(w.startswith('PYTHONUNBUFFERED=1') for w in words[:wi])
                and not re.search(r'\bexport\b[^;\n]*\bPYTHONUNBUFFERED=1', raw)):   # this segment's own or an exported one
            jv_ed.append((s_at, 0, 'PYTHONUNBUFFERED=1 ', 'a python that timeout stops loses what it printed but not yet wrote out: PYTHONUNBUFFERED=1 keeps it (script-fault timeout-silent)'))
        if re.match(r'^(pwsh|powershell)$', leaf):   # ref-ok: a typed shell launcher; the payload it gets after Bash removed the quotes
            ci = next((k for k, w in enumerate(words) if re.match(r'^-(c|command)$', w, re.I)), -1)
            src = bash_words(seg, True)
            exp = bash_expansion(src[ci + 1]) if 0 < ci and ci + 1 < len(src) else None
            if exp == '`':
                return ("kit guard: Bash runs the backticks inside this double-quoted pwsh -Command as a command substitution (PowerShell's escape "   # ref-ok: names what was typed
                        f'character is Bash\'s): single-quote the code; code over 8 lines: write it to a file (Write tool; {fix} x.py) and run python '
                        '-X utf8 <file> (script-fault ps-parse).')
            if not exp and 0 < ci and ci + 1 < len(words) and words[ci + 1] != '-' and (pe := ps_parse_error(words[ci + 1])):
                return (f"kit guard: the -Command code the shell gets after Bash quoting does not parse ({pe}; '' inside '...' ends the Bash quote). "
                        f"Fix the quoting (a ' inside '...' as '\\''); code over 8 lines: write it to a file (Write tool; {fix} x.py) and run python "
                        '-X utf8 <file> (script-fault ps-parse).')
            # 'a''b' parses but loses its quotes (faults 2026-12-02); '\'' is the right way: never denied
            sq = re.sub(r"'\\''", '_', src[ci + 1]) if 0 < ci and ci + 1 < len(src) else ''
            if sq.startswith("'") and re.search(r"[^']''[^']", sq):
                return ("kit guard: '' inside a single-quoted Bash word ends and restarts the quote: the shell gets the text without those quotes. "
                        f"Write a ' inside '...' as '\\'' (or double-quote the code); code over 8 lines: write it to a file (Write tool; {fix} x.py) "
                        'and run python -X utf8 <file> (script-fault ps-quote).')
            # "...$x...": Bash puts its own (mostly unset: empty) value in first; what the shell then gets must parse (faults 2026-12-01)
            if exp == '$' and 0 < ci and ci + 1 < len(src) and (dm := re.match(r'^"(?P<in>[\s\S]*)"$', src[ci + 1], re.I)):
                sim = re.sub(r'\$(\{[^}]*\}|[\w?@*#!-]+)', '', dm.group('in').replace('\\$', '\x01')).replace('\x01', '$')
                sim = re.sub(r'\\(["\\`])', r'\1', sim)
                if pe := ps_parse_error(sim):
                    return (f'kit guard: Bash replaces each $name in this double-quoted pwsh -Command before the shell runs it (an unset one with '   # ref-ok: names what was typed
                            f'nothing), and the code it then gets does not parse ({pe}). Single-quote the code; code over 8 lines: write it to a file '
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
            py_arg = next((w for w in words[wi + 1:] if not w.startswith('-') and not re.match(r'^utf8$', w, re.I)), '')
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
            if (py_f.lower().endswith('.py') and '/' in py_f and not re.search(r'[$*?~`]', py_f) and not _named_twice(raw, _leaf_name(py_f))
                    and not any(w in ('-m', '-c') for w in words[wi + 1:words.index(py_arg) if py_arg in words else len(words)])):
                py_abs = py_f if re.match(r'^[A-Za-z]:|^/', py_f) else (_join_path(cwd, py_f) if cwd and not is_rooted(py_f) else '')
                py_up = _split_path(py_abs) if py_abs else ''
                if py_abs and py_up and os.path.isdir(py_up) and not os.path.isfile(py_abs):
                    near = [x for x in _ls(py_up, False) if x.lower().endswith('.py')][:10]
                    py_leaf = _leaf_name(py_f)   # one folder down: kitlib/kitbag.py -> kitlib/bossy/kitbag.py (retro tidy-20: 88 repeated denials)
                    deeper = [f"{py_f[:len(py_f) - len(py_leaf)]}{c}/{py_leaf}" for c in _ls(py_up, True) if os.path.isfile(os.path.join(py_up, c, py_leaf))][:3]
                    if (sk := re.match(r'^(.*)/skills/([^/]+)$', py_up.replace('\\', '/'))) and os.path.isfile(kl := f'{sk[1]}/kitlib/{sk[2]}/{py_leaf}'):
                        deeper.append(kl)   # skills/<s>/x.py -> kitlib/<s>/x.py (tidy-27: skills/crafty/crafty.py named no hint)
                    where = f"it is at {' or '.join(deeper)}" if deeper else f"{py_up} holds: {', '.join(near)}"
                    if len(deeper) == 1 and ' ' not in deeper[0] and s_at >= 0 and (cw := cmd_word_at(seg, words.index(py_arg), s_at, st)):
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
        if is_bash and (pc := py_code(words) or pd) and (nm := py_name_miss(pc) or py_anchor_miss(pc, cwd, pa)):
            return nm
        if is_bash and (pc := py_code(words) or pd) and (fr := py_file_read(pc, cwd, raw, pa or ())):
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
_AGENT_ARG = re.compile(r'\bdevtools\.py\s+cases\b[^;&|\n]*?\s(?:-Agent|--agent)\s+([\'"]?)([^\s\'";&|)]+)\1')   # cases -Agent <id>: the same id

def check_agent_id(a):
    """CLAUDE_AGENT / KIT_AGENT set by a subagent that used its own id before to another id the board knows, or to any other id on a
    devtools.py call: denied (2026-12-10: a devy wrote a left devy's case rows as it; a loop set $ag)."""
    hook = a.get('hook') or {}
    raw = str(a.get('raw') or '')
    sub, tp = str(hook.get('agent_id') or ''), str(hook.get('transcript_path') or '')
    want = {(shell_var(v, raw) or v) if v.startswith('$') else v for v in (m.group(2) for rx in (_AGENT_SET, _AGENT_ARG) for m in rx.finditer(raw))}   # ME=x; CLAUDE_AGENT=$ME: x
    if not (sub and tp and want):
        return None   # the main session or no id set: nothing to compare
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
    if not want & board and not made:
        return None
    own = ''
    tdir = re.sub(r'(?i)\.jsonl$', '', tp)
    own_f = os.path.join(tdir, 'subagents', f'agent-{sub}.jsonl')
    if not os.path.isfile(own_f):   # workflow agents live one folder deeper
        own_f = next(iter(glob.glob(os.path.join(tdir, 'subagents', 'workflows', '*', f'agent-{sub}.jsonl'))), own_f)
    joined, named, taken = set(), set(), set()
    try:   # the first id this subagent set in its own transcript; the ids its board join gave it (RUN-ID, PARALLEL: a relaunch's devy-a-2)
        with open(own_f, encoding='utf-8', errors='replace') as fh:
            for line in fh:
                if 'you are ' in line:
                    joined.update(re.findall(r'(?:RUN-ID|PARALLEL)[^"\\]*?you are ([\w@:.-]+)', line))
                if 'PARALLEL: ' in line:   # the id a relaunch's board join took over from: not the prompt's name any more
                    taken.update(re.findall(r'PARALLEL: ([\w@:.-]+) runs in', line))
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
    bad = sorted(x for x in (want & board) | made if own and not own.startswith('$') and x != own and x not in joined and x not in named - taken)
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

# ---- base tools: a shell command doing a base tool's job is denied with that tool (owner 2026-12-01, skills/crew/SKILL.md "Base tools first")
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


def _dir_call():
    """The exact call that prints an agent's file path (the inline-code deny named '<crafty.py dir file>': 76 repeats, tidy-19)."""
    return f"python -X utf8 {paths.KIT_DIR.replace(chr(92), '/')}/kitlib/crafty/crafty.py dir -Agent <your RUN-ID> -Name <name>.py (prints the path)"


def _inline_use(code, run):
    """(use, e.g.) of an over-cap program: one that reads a file, replaces text and writes it back is an edit (guard log 12-21: 9 of 31)."""
    if re.search(r'(?<!stdin)\.read\(|read_text\(', code) and re.search(r'(?<!stdout)\.write\(|write_text\(', code) and re.search(r'\.replace\(|\.index\(|re\.sub\(', code):
        return 'Edit (one call per change)', 'Edit file_path <file> old_string <exact text> new_string <new text>'
    return 'Write, then run the file', f'{_dir_call()}, Write the program there, then {run} <that path>'


def format_base_call(cls, p, cwd, head):
    """Format-KitBaseCall: the exact base-tool call for a denied command: its own pattern, paths and limits (retro tidy-13)."""
    av = list(p.get('args') or [])
    hl = f' head_limit {head}' if head else ''
    leaf, text = p.get('leaf') or '', p.get('text') or ''

    def full(f):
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
        where = full(pths[0]) if pths else cwd.replace('\\', '/')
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
        off, lim = 1, 40
        # the end of a file: Read takes an offset, so the call names the file and the count (its line count - N + 1)
        if leaf == 'tail' or re.search(r'\s-Tail\s+\d', text, re.I):
            tm = re.search(r'(?:\s-n\s*|\s-|-Tail\s+)(\d+)\b', text, re.I)
            tn = int(tm.group(1)) if tm else 10
            return (f'Read file_path "{full(f)}" offset <its line count - {tn - 1}> limit {tn} (the last {tn} lines; a growing log: offset = the last '
                    'line you saw + 1)')
        if leaf in ('head', 'get-content', 'gc') and (hm := re.search(r'(?:\s-n\s*|\s-|-TotalCount\s+|-Head\s+|-First\s+)(\d+)\b', text, re.I)):
            lim = int(hm.group(1))
        elif leaf == 'sed' and (sm := re.search(r'(\d+),(\d+)p', text, re.I)):
            off, lim = int(sm.group(1)), int(sm.group(2)) - int(sm.group(1)) + 1
        elif head:
            lim = head
        return f'Read file_path "{full(f)}" offset {off} limit {lim}'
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
    return (f"git {sub} {'of a folder or glob' if paths else 'with no path'} prints every changed file",
            f'{pre} {sub} --stat{r}, then {pre} {sub}{"".join(f" {x}" for x in revs)} -- <one file>')


_KIT_RX = re.compile(r'(^|[\\/])(skills|kitlib|workflows|tests)[\\/]([\w.-]+[\\/])*[\w.-]+\.(ps1|py|mjs)$', re.I)
_LIMIT = re.compile(r'^(head|tail|more|less|cat|nl|select-object|select|out-host|out-string|format-table|ft|format-list|fl)$', re.I)
_CODE_EXT = re.compile(r'\.(java|kt|kts|scala|ts|tsx|js|jsx|mjs|py|cs|go|rs|php|rb|swift|dart|vue)$', re.I)
_STDIN_PROG = re.compile(r'(^|[\s;&|(])(python[\d.]*|py|node|deno|bun|pwsh|powershell|bash|sh|zsh|perl|ruby|php)(\.exe)?(\s+-[\w-]+(\s+utf8)?)*(\s+-)?\s*(<<|$)', re.I)   # ref-ok: interpreters a typed command may feed
_HS_RUN = re.compile(r'\|\s*&?\s*(python[\d.]*|py|node|pwsh|powershell|bash|sh)\b|\b(Invoke-Expression|iex)\b|\[scriptblock\]::Create|-Command\s+\$', re.I)   # ref-ok: interpreters a typed command may feed
_TO_FILE = re.compile(r'(?<![\d&<>-])>>?\s*(?!&|/dev/null|\$null|nul\b)[^\s|&;]', re.I)
_WRITE_RX = re.compile(_TO_FILE.pattern + r'|\btee\b|\b(Set-Content|Add-Content|Out-File)\b|::(Write|Append)All', re.I)
_QUOTED = re.compile(QUOTED_RX)
_UNIT = {'': 1, 's': 1, 'm': 60, 'h': 3600, 'd': 86400}
_TASK_OUT = re.compile(r'[\\/]tasks[\\/][\w-]+\.output$', re.I)   # the harness's background-command output
_REDIR = re.compile(r'\d*(?:<<<|>>|>|<)\s*(?:&\d+|"(?:\\.|[^"\\])*"|\'[^\']*\'|[^\s;|&]+)')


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


def check_base_tools(a, verb=None):
    """Register-KitAdapter guard base-tools: a Bash / PowerShell command doing a base tool's job is denied (or noted) with that tool."""
    hook = a.get('hook') or {}
    tool = str(hook.get('tool_name') or '')
    if tool not in ('Bash', 'PowerShell'):
        return None
    raw = str(a.get('raw') or '')
    ti = hook.get('tool_input') or {}
    bg = ti.get('run_in_background') is True or str(ti.get('run_in_background')).lower() == 'true'
    bash = tool == 'Bash'
    notes, hit = [], {'deny': None}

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
        msg = f'kit guard: {what}: use {use}, e.g. {eg} (base-tool {cls}; skills/crew/SKILL.md "Base tools first")'
        if mode == 'warn':
            notes.append(msg)
        else:
            hit['deny'] = msg
    w_max_l, w_max_c, code_max = _int('guard.writeMaxLines'), _int('guard.writeMaxChars'), _int('guard.inlineMaxLines')
    dbl = re.search(r'(?:[A-Za-z]:|/[A-Za-z])?[\\/][^\s\'"]*?\.claude[\\/]\.claude(?=[\\/\s\'"]|$)[^\s\'"]*', raw)
    if dbl and not os.path.exists(drive_path(re.sub(r'(\.claude[\\/]\.claude).*', r'\1', dbl.group(0), flags=re.S))):   # a kit path built as <workspace root>/.claude + <kit dir> (36x in one run); a real doubled folder passes
        fixed = re.sub(r'\.claude[\\/]\.claude', '.claude', dbl.group(0)).replace('\\', '/')
        fixed = re.sub(r'^/([A-Za-z])/', lambda m: m.group(1).upper() + ':/', fixed)
        say('kit-path', f'{dbl.group(0)} doubles .claude (the kit folder is <kit>, never <kit>/.claude)', 'the kit path itself', fixed)
    # heredocs (Bash) and here-strings (the other tool): a body written to a file is Write's, a body fed to an interpreter is a file to run
    for hd in re.finditer(r'(?ms)^([^\n]*?)<<-?\s*([\'"]?)(\w+)\2([^\n]*)\n(.*?)^\s*\3\s*$', raw):
        opn = hd.group(1) + ' ' + hd.group(4)
        n = _size(hd.group(5))
        if _WRITE_RX.search(opn):
            if n[0] > w_max_l or n[1] > w_max_c:
                say('write', f'a heredoc writes {n[0]} lines / {n[1]} chars (cap {w_max_l} / {w_max_c}: guard.writeMaxLines, guard.writeMaxChars)', 'Write',
                    'Write file_path <file> content <the text>')
        elif _STDIN_PROG.search(opn) and n[0] > code_max:
            say('inline', f'a {n[0]}-line program on stdin (cap {code_max}: guard.inlineMaxLines)', *_inline_use(hd.group(5), 'python -X utf8'))
    for hs in re.finditer(r'(?s)@([\'"])\r?\n(.*?)\r?\n\1@', raw):
        n = _size(hs.group(2))
        if _WRITE_RX.search(raw):
            if n[0] > w_max_l or n[1] > w_max_c:
                say('write', f'a here-string writes {n[0]} lines / {n[1]} chars (cap {w_max_l} / {w_max_c})', 'Write', 'Write file_path <file> content <the text>')
        elif _HS_RUN.search(raw) and n[0] > code_max:
            say('inline', f'a {n[0]}-line here-string program (cap {code_max}: guard.inlineMaxLines)', 'Write, then run the file',
                'Write <file>.py, then python -X utf8 <file>')
    body = re.sub(_HS_RX, '""', _DOC_BODY.sub(r'<<doc\3', raw))
    loop_txt = re.sub(r'(?m)(^|\s)#[^\n]*', '', _QUOTED.sub('""', body))   # loop syntax only: comments and quoted text dropped
    if not bg and re.search(r'(?is)(?<![-\w])(until|while)\b[^;{\n]*(;\s*do\b(?:(?!\bdone\b).)*?\bsleep\b|\{[^}]*?\bStart-Sleep\b)', loop_txt):
        say('monitor', 'a poll loop (while / until + sleep) in the foreground', base_tool('Monitor'),
            f'Monitor command "until <check>; do sleep 5; done" timeout_ms {(_int("guard.warmSec") or 270) * 1000}')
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
            kit_run = False
            if script0 and _KIT_RX.search(script0):
                try:
                    kit_run = os.path.abspath(script0 if is_rooted(script0) else os.path.join(cwd_b, script0)).replace('\\', '/').lower().startswith(kr)
                except (OSError, ValueError):
                    kit_run = False
            any_kit = any_kit or kit_run
            parsed.append({'text': c, 'words': w, 'at': wi, 'leaf': leaf, 'args': w[wi + 1:], 'timeout': to, 'kit': kit_run, 'raw': raw})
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
                        'the kit wait verb or the command itself with run_in_background true, then end your turn: its exit wakes you (skills/crew/SKILL.md "Waits")')
                if p['timeout'] > _int('guard.fgTimeoutMaxSec'):
                    say('monitor', f"timeout {_num(p['timeout'])} s in the foreground (cap {_num(param('guard.fgTimeoutMaxSec'))} s: guard.fgTimeoutMaxSec)",
                        'a background wait', f"timeout {_int('guard.fgTimeoutMaxSec')} (the cap, not a lower guess), or the same call with run_in_background "
                        'true and no shell timeout, then end your turn: its exit wakes you (skills/crew/SKILL.md "Waits")')
                if ((lf == 'tail' and [x for x in av if re.match(r'^-[a-zA-Z]*[fF]|^--follow', x)])
                        or (re.match(r'^(get-content|gc|cat|type)$', lf) and re.search(r'\s-Wait\b', p['text'], re.I))):
                    say('monitor', 'a followed log in the foreground never ends', base_tool('Monitor'), 'Monitor with tail -f <log> | grep --line-buffered <pattern>')
            if re.match(r'^(kill|pkill|killall|taskkill|stop-process|spps)$', lf) and not [x for x in av if re.match(r'^-(0|l|L)$', x, re.I)]:   # arch-ok: a deny list (any OS)
                say('kill', f'{lf} stops a process from the shell', base_tool('TaskStop'),
                    'TaskStop task_id <your background shell id>; a kit service: its kit verb (envy.py down)')   # arch-ok: matches agents' commands, runs none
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
            if code_arg and (n := _size(code_arg))[0] > code_max:
                say('inline', f'{lf} runs {n[0]} lines of inline code (cap {code_max}: guard.inlineMaxLines)', *_inline_use(code_arg, lf))
            if p is not head:
                continue   # only a pipeline's own first command reads, finds or searches for you
            lsp_hit = (re.match(r'^(grep|egrep|rg|ag|ack|select-string|sls)$', lf)
                       and (re.search(r'--include=\S*\.(java|kt|ts|tsx|js|py|cs|go)|\s(-t|--type)[ =]?(java|kotlin|ts|js|py|cs|go)\b', p['text'], re.I)
                            or [x for x in files if _CODE_EXT.search(x)])
                       and re.match(r'^(\\b)?((class|interface|enum|def|function|func|fun|struct)\s+)?[A-Za-z_]\w{2,}(\\b|\\?\()?$', first_arg, re.I) and first_arg)
            lsp_use = f"{base_tool('LSP')} goToDefinition / findReferences"
            lsp_eg = 'LSP operation goToDefinition filePath <file> line <n> character <n>'
            if re.match(r'^(find|get-childitem|gci|dir|ls)$', lf) and re.search(
                    r'-exec(dir)?\s+(e|f)?grep\b|\|\s*(xargs\s+(-\S+\s+)*)?(e|f)?grep\b|\|\s*(Select-String|sls)\b', st_data, re.I):
                # the exact call, its own pattern and folder (tidy-19: 122 repeats of a <regex> <dir> example); a bare | grep filters names
                gp = next((g for g in parsed[1:] if re.match(r'^((e|f)?grep|select-string|sls)$', g['leaf'])), None)
                where = format_base_call('glob', p, cwd_b, 0).split(' path ')[-1]   # "<the folder ls / find names>"
                if re.search(r'-exec(dir)?\s+(e|f)?grep\b|\|\s*xargs\s+(-\S+\s+)*(e|f)?grep\b', st_data, re.I):
                    say('grep', f'{lf} + grep searches file contents', 'Grep',
                        format_base_call('grep', gp, cwd_b, 0) if gp else f'Grep pattern "<regex>" path {where} output_mode content')
                else:
                    pat = next((x for x in (gp or {}).get('args', []) if not x.startswith('-')), '').strip('^$')
                    lit = gp and not {'-v', '--invert-match', '-A', '-B', '-C', '-e', '-f'} & set(gp['args']) and re.fullmatch(r'[\w.-]+', pat)
                    say('glob', f'{lf} | grep filters file names', 'Glob', f'Glob pattern "**/*{pat if lit else "<name part>"}*" path {where}')
                continue
            if to_file or fed:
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
                rm_ = re.match(r'^\s*/((?:\\.|[^/])+)/', sed_s)   # a /regex/ address: find its line first
                eg = (f"Read file_path {files[0]}{' pages 1-5' if re.search(r'[.]pdf$', files[0], re.I) else ''}" if media
                      else f'Grep pattern "{rm_.group(1)}" path "{format_base_call("read", dict(p, args=rf), cwd_b, 0).split(chr(34))[1]}" -n, then Read from that line'
                      if lf == 'sed' and rm_ else format_base_call('read', dict(p, args=rf), cwd_b, head_n))
                say('read', f"{lf} reads a file{' (image / PDF)' if media else ''}", 'Read', eg)
            quiet = bool([x for x in av if re.match(r'^(-[a-zA-Z]*q|--quiet)$', x)])   # a condition (if grep -q ...): the shell needs its exit code
            searches = bool(re.match(r'^(rg|ag|ack)$', lf) or (re.match(r'^(grep|egrep|fgrep|findstr|select-string|sls)$', lf) and (
                len(files) >= 2 or [x for x in av if re.match(r'^-[a-zA-Z]*[rR]|^--recursive$|^-Path$|^/[sS]$', x)])))
            if searches and not quiet:
                say('grep', f"{lf} searches file contents{f' (a symbol: {lsp_use})' if lsp_hit else ''}", 'Grep', format_base_call('grep', p, cwd_b, head_n))
                continue
            if lsp_hit:
                say('lsp', f'{lf} searches code for a symbol', lsp_use, lsp_eg)
            if ((lf == 'find' and [x for x in av if re.match(r'^-(i?name|i?path|i?regex|iwholename|wholename)$', x, re.I)]
                 and not [x for x in av if re.match(r'^-(exec|execdir|ok|delete)$', x, re.I)]) or re.match(r'^(fd|fdfind|locate)$', lf)
                    or (lf == 'ls' and bash and [x for x in av if re.search(r'[*?]', x) or re.match(r'^-[a-zA-Z]*R|^--recursive', x)])
                    or (lf == 'dir' and re.search(r'\s/s\b', p['text'], re.I))
                    or (re.match(r'^(get-childitem|gci|ls|dir)$', lf) and not bash and re.search(r'\s-(Recurse|r|Filter|Include)\b|[*?]', p['text'], re.I))):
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
                    base_ = re.sub(r'[\s;]+$', '', raw)   # a rewrite prompts outside bypass mode: the note alone there; named files too (revy: 7k-token diffs of 2-3 files, usage -Context 12-21)
                    if (base_mode('bigdiff').lower() == 'warn' and bash and st is sts[-1] and len(pipe) == 1 and not to_file and '<<' not in raw and not re.search(r'[&\\]$', base_)
                            and str(hook.get('permission_mode') or '').lower() == 'bypasspermissions' and not re.search(r'(^|\s)#', _QUOTED.sub('""', base_.splitlines()[-1]))):
                        gc = git_cap()
                        hit['cap'], hit['n'] = f'{base_} | head -n {gc}', gc   # the last statement: a note alone let 6-9k-token git results through (usage -Context 12-21)
                        hit['more'] = 'the narrower call above shows the rest' if big_git else f'more: the same call | sed -n {gc + 1},{2 * gc}p'
                    elif bash and len(pipe) > 1 and not big_git and not to_file:   # a file diff | head -n 300: no rewrite, no hint (revy 12-22)
                        say('bigdiff', f'the pipe keeps more than {git_cap()} lines (usage.context.bigResultTokens)', 'a smaller range', f'| sed -n 1,{git_cap()}p')
    # how long and how chained: one short call per step (owner 2026-12-01: 38 of 53 commands over 7,000 chars failed)
    t_max = _int('guard.fgTimeoutMaxSec')
    tv = ti.get('timeout')
    if not bg and tv is not None and float(tv) > t_max * 1000 and not any_kit:
        say('timeout', f'a {round(float(tv) / 1000)} s foreground timeout (cap {t_max} s: guard.fgTimeoutMaxSec)', 'run_in_background',
            f'timeout {t_max * 1000} (ms, the cap, not a lower guess) or none; longer: the same {tool} call with run_in_background true and no timeout, then '
            'end your turn: its exit wakes you (skills/crew/SKILL.md "Waits")')
    seg_max, c_max = _int('guard.chainMaxSegments'), _int('guard.cmdMaxChars')
    if seg_max and seg_n > seg_max:
        say('chain', f'{seg_n} commands that change something in one call (cap {seg_max}: guard.chainMaxSegments; ls, cd, echo, git log / status / show / diff, '
            'grep / sort / uniq / wc / cut on output are free)', 'separate tool calls', 'one Bash call per changing step (split at && and ;), the free ones may stay')
    if c_max and _ulen(raw) > c_max and not any_kit:
        say('chain', f'a {_ulen(raw)}-char command (cap {c_max}: guard.cmdMaxChars)', 'separate tool calls, file content via Write',
            'one call per step; code over 8 lines: Write a file, run it')
    if hit['deny']:
        return hit['deny']
    if hit.get('cap'):
        return {'rewrite': hit['cap'], 'why': '\n'.join(notes + [f'kit guard: first {hit["n"]} lines shown; {hit["more"]}'])}
    if notes:
        return {'note': '\n'.join(notes)}
    return None


def git_cap():
    """Lines a git diff / show may print: usage.context.bigResultTokens at ~27 tokens a diff line (300 lines gave 5.4-6.2k-token results, usage -Context 12-22)."""
    return max(100, _int('usage.context.bigResultTokens') // 27)


def _git_limited(g):
    """A pipe step after git that keeps <= git_cap() lines: grep / wc / awk, head / tail -n N, sed -n a,bp, select -First N (CTX-2: | head -n 2000 or | cat passed)."""
    lf, t, cap_n = g['leaf'].lower(), ' '.join(g['args']), git_cap()
    if lf in ('grep', 'wc', 'awk'):
        return True
    if lf in ('head', 'tail'):
        m = re.search(r'(?:^|\s)(?:-n\s*|--lines[=\s]|-)([+-]?)(\d+)\b', t)
        return not m.group(1) and int(m.group(2)) <= cap_n if m else not re.search(r'(^|\s)-c\b', t)   # default 10 lines; tail -n +N, head -n -N, -c bytes: no line count
    if lf == 'sed':
        rs = re.findall(r'(\d+)\s*,\s*(\d+)\s*p', t) if re.search(r'(^|\s)-n\b', t) else []
        return bool(rs) and sum(int(b) - int(a) + 1 for a, b in rs) <= cap_n
    m = re.search(r'-(?:First|Last)\s+(\d+)', t, re.I) if lf in ('select-object', 'select') else None
    return bool(m) and int(m.group(1)) <= cap_n
adapters.register('guard', 'base-tools', {'check': check_base_tools})
