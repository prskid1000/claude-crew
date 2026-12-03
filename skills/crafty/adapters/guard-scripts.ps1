#Requires -Version 7
# Usage: dot-sourced by lib.ps1 from adapters/. Exit codes: none here (its verbs exit through lib.ps1).
# The .bat shim, MSYS path, JDK path and /tmp rules run on Windows only ($script:GuardWin, crafty.ps1 guard): Git Bash, cmd.exe shims.
# guard rule script-faults (owner 2026-11-25; the classes of kitbag.py faults): agents' own commands and scripts that fail the same way
# again and again: python -c through a .bat shim (Bash: rewritten to the real python.exe), a Bash command bash -n cannot parse, a PowerShell payload (pwsh -Command from Bash)
# that does not parse, a Git Bash "/x" argument to a Windows program (rewritten with MSYS_NO_PATHCONV=1), a bare java / javac / jshell / jar (rewritten to "$JAVA_HOME/bin/<tool>"), a work/agents .ps1 whose
# variables differ only by case; decide wait under a shell timeout, Git Bash /tmp to a Windows python or node, python -c inside
# pwsh -Command, sed -i with backslashes on a .py, cd / git -C to a missing absolute folder, python -c opening a missing literal
# file or indexing a key its JSON file lacks (Test-KitPyFileRead); what the Bash tool and Git Bash break after bash -n passed (a command over
# guard.bashMaxChars, \\ the tool halves, $'\r' inside $(...)). Test-KitScriptEdit (crafty.ps1 guard, file edits): the .ps1 case check.
# Retired 2026-11-27 (0 hits in 30 d, the tool says it): a PowerShell tool command that does not parse, a missing mvnw / gradlew,
# .state/tracking.json, illegal Java escapes. Each deny names the fix and its class (script-fault <class>). Rule file-dumps: a
# whole-file cat / type / Get-Content over the Read caps. Rule base-tools: a shell command doing a base tool's job (Read, Write, Edit, Glob, ...).
# Sections: L15 helpers · L149 edits · L162 commands · L291 reads · L311 base tools
# ---- helpers: bash words, the python shim, Git Bash, parsers
function Get-KitBashWord([string]$Text, [int]$At) {   # the bash word at $At, quotes removed ($vars kept): @(value, next index); $null = an open quote
  $sb = [Text.StringBuilder]::new(); $i = $At
  while ($i -lt $Text.Length -and -not [char]::IsWhiteSpace($Text[$i]) -and ';|&<>()'.IndexOf($Text[$i]) -lt 0) {
    $ch = $Text[$i]
    if ($ch -eq "'") { $j = $Text.IndexOf("'", $i + 1); if ($j -lt 0) { return @($null, $Text.Length) }; [void]$sb.Append($Text.Substring($i + 1, $j - $i - 1)); $i = $j + 1 }
    elseif ($ch -eq '"') {
      $i++; while ($i -lt $Text.Length -and $Text[$i] -ne '"') { if ($Text[$i] -eq '\' -and $i + 1 -lt $Text.Length -and '"\$`'.IndexOf($Text[$i + 1]) -ge 0) { $i++ }; [void]$sb.Append($Text[$i]); $i++ }
      if ($i -ge $Text.Length) { return @($null, $Text.Length) }; $i++ }
    elseif ($ch -eq '\' -and $i + 1 -lt $Text.Length) { [void]$sb.Append($Text[$i + 1]); $i += 2 }
    else { [void]$sb.Append($ch); $i++ }
  }
  @($sb.ToString(), $i)
}
function Get-KitBashWords([string]$Text, [switch]$Source) {   # every bash word of one command segment; -Source: as written (quotes kept)
  $i = 0; while ($i -lt $Text.Length) { while ($i -lt $Text.Length -and [char]::IsWhiteSpace($Text[$i])) { $i++ }; if ($i -ge $Text.Length) { break }
    $w = Get-KitBashWord $Text $i; if ($w[1] -le $i) { $i++; continue }; if ($null -ne $w[0]) { , $(if ($Source) { $Text.Substring($i, $w[1] - $i) } else { $w[0] }) }; $i = $w[1] }
}
function Get-KitBashExpansion([string]$Word) {   # what Bash expands in a word as written: '`' (command substitution), '$', or ''
  $live = $Word -replace "'[^']*'", '' -replace '\\[$`"\\]', ''
  if ($live.Contains('`')) { '`' } elseif ($live -match '\$[\w{(?@*#!-]') { '$' } else { '' }
}
function Get-KitPyCode([string[]]$Words) {   # the -c code of a bare python / python3 / py call (its options first), else $null
  $pyAt = [array]::FindIndex($Words, [Predicate[string]] { param($w) $w -match '^py(thon[\d.]*)?(\.exe)?$' }); if ($pyAt -lt 0) { return $null }
  for ($j = $pyAt + 1; $j -lt $Words.Count; $j++) { if ($Words[$j] -ceq '-c') { return $(if ($j + 1 -lt $Words.Count) { $Words[$j + 1] }) }; if ($Words[$j] -ceq '-m') { return $null }; if ($Words[$j] -cmatch '^-[XW]$') { $j++ } elseif ($Words[$j] -notmatch '^-') { return $null } }
}
function Get-KitPyShim {   # the python on PATH when it is a .bat / .cmd shim (pyenv-win): cmd.exe re-reads its arguments; KIT_PY_SHIM: tests ('0' = none)
  if ($null -eq $script:KitPyShimFound) {
    $script:KitPyShimFound = if ($env:KIT_PY_SHIM) { if ($env:KIT_PY_SHIM -eq '0') { '' } else { $env:KIT_PY_SHIM } } else { [string](@(Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1 | ForEach-Object Source | Where-Object { $_ -match '\.(bat|cmd)$' })[0]) } }   # the first one runs
  $script:KitPyShimFound
}
function Get-KitPyReal {   # the python.exe behind the shim, / separators, '' = unknown; cached a day (cache/python-exe.txt: shim, exe): a guard call skips the shim's start. KIT_PY_REAL: tests
  if ($env:KIT_PY_SHIM) { return "$env:KIT_PY_REAL" -replace '\\', '/' }
  $verF = Join-Path "$(if ($env:PYENV) { $env:PYENV } else { Split-Path (Split-Path (Get-KitPyShim)) })" 'version'   # pyenv global: a switch changes the key
  $shim = "$(Get-KitPyShim)|$(if (Test-Path -LiteralPath $verF) { (Get-Item -LiteralPath $verF).LastWriteTimeUtc.Ticks })"; $pf = Join-Path (Get-KitPath cache) 'python-exe.txt'
  $pc = @(if ((Test-Path -LiteralPath $pf) -and ((Get-Date) - (Get-Item -LiteralPath $pf).LastWriteTime).TotalHours -lt 24) { Get-Content -LiteralPath $pf })
  $exe = if ($pc.Count -ge 2 -and $pc[0] -eq $shim -and (Test-Path -LiteralPath $pc[1])) { $pc[1] } else { $script:KitPythonExe = $null; try { Get-Python } catch { 'python' } }   # the warm server keeps Get-Python's answer
  if ($exe -eq 'python' -or -not (Test-Path -LiteralPath $exe)) { return '' }
  if (($pc -join '|') -ne "$shim|$exe") { try { $null = New-Item -ItemType Directory -Force (Split-Path $pf); Set-Content -LiteralPath $pf $shim, $exe } catch { } }
  $exe -replace '\\', '/'
}
function Get-KitGitBash {   # Git for Windows' bash.exe (never WSL's System32 bash); elsewhere /bin/bash
  if ($null -eq $script:KitGitBashFound) {
    $gitExe = @(Get-Command git -CommandType Application -ErrorAction SilentlyContinue)[0].Source
    $script:KitGitBashFound = [string]$(if (-not $IsWindows) { '/bin/bash' } elseif ($gitExe) { @((Join-Path (Split-Path (Split-Path $gitExe)) 'bin/bash.exe'), (Join-Path (Split-Path (Split-Path (Split-Path $gitExe))) 'bin/bash.exe')) | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1 }) }
  $script:KitGitBashFound
}
function Test-KitBashParse([string]$Text) {   # bash -n's first error line ('' = parses, no bash, or no answer within guard.bashParseMs)
  $bashExe = Get-KitGitBash; if (-not $bashExe) { return '' }
  $psi = [Diagnostics.ProcessStartInfo]::new($bashExe, '-n'); $psi.RedirectStandardInput = $true; $psi.RedirectStandardError = $true; $psi.RedirectStandardOutput = $true; $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
  try { $proc = [Diagnostics.Process]::Start($psi); $errTask = $proc.StandardError.ReadToEndAsync(); $proc.StandardInput.Write($Text.Replace("`r`n", "`n")); $proc.StandardInput.Close()
    $swParse = [Diagnostics.Stopwatch]::StartNew(); $parsed = $proc.WaitForExit([int](Get-KitParam 'guard.bashParseMs')); Add-KitParamElapsed 'guard.bashParseMs' $swParse   # 1 in 20 kept (sample=20); a cutoff = timeout
    if (-not $parsed) { try { $proc.Kill() } catch {}; return '' }
    if ($proc.ExitCode -eq 0) { return '' }; "$(@("$($errTask.Result)" -split "`r?`n" | Where-Object { $_.Trim() })[0])" -replace '^.*?bash(\.exe)?: ', '' } catch { '' }
}
function Get-KitPsParseError([string]$Text) {   # the first PowerShell parse error: 'line <n>: <message>' ('' = parses)
  $tokens = $null; $errs = $null; $null = [System.Management.Automation.Language.Parser]::ParseInput($Text, [ref]$tokens, [ref]$errs)
  if (@($errs).Count) { "line $($errs[0].Extent.StartLineNumber): $($errs[0].Message)" } else { '' }
}
function Find-KitAnsiCr([string]$Text) {   # a $'..\r..' inside $(...): Git Bash drops the CR, two in one "..." fail (eval: unexpected EOF); bash -n passes
  $stack = [Collections.Generic.List[char]]::new(); $i = 0
  while ($i -lt $Text.Length) {
    $ch = $Text[$i]; $top = if ($stack.Count) { $stack[$stack.Count - 1] } else { [char]0 }
    if ($ch -eq [char]'\') { $i += 2; continue }
    if ($top -ne [char]'"' -and $ch -eq [char]"'") {
      $end = $i + 1; $ansi = $i -gt 0 -and $Text[$i - 1] -eq [char]'$'
      while ($end -lt $Text.Length -and $Text[$end] -ne [char]"'") { if ($ansi -and $Text[$end] -eq [char]'\') { $end++ }; $end++ }
      if ($ansi -and $stack.Contains([char]'(') -and $Text.Substring($i + 1, [Math]::Max(0, [Math]::Min($end, $Text.Length) - $i - 1)) -match '\\(r|x0?[dD](?![0-9a-fA-F])|0?15(?![0-7])|u0*[dD](?![0-9a-fA-F])|c[mM])') { return $true }
      $i = $end + 1; continue }
    if ($ch -eq [char]'"') { if ($top -eq [char]'"') { $stack.RemoveAt($stack.Count - 1) } else { $stack.Add([char]'"') } }
    elseif ($ch -eq [char]'$' -and $i + 1 -lt $Text.Length -and $Text[$i + 1] -eq [char]'(') { $stack.Add([char]'('); $i += 2; continue }
    elseif ($ch -eq [char]')' -and $top -eq [char]'(') { $stack.RemoveAt($stack.Count - 1) }
    $i++
  }
  $false
}
$script:KitPsAutoVars = @('_', 'psitem', 'true', 'false', 'null', 'args', 'input', 'this', 'matches', 'error', 'lastexitcode', 'home', 'host', 'pid', 'pwd', 'psscriptroot', 'pscommandpath', 'myinvocation', 'psboundparameters', 'executioncontext', 'foreach', 'switch', 'ofs', 'sender', 'event', 'eventargs', 'profile', 'psversiontable', 'psitem', 'stacktrace', 'iswindows', 'islinux', 'ismacos', 'erroractionpreference', 'verbosepreference', 'progresspreference', 'warningpreference', 'informationpreference', 'confirmpreference', 'whatifpreference', 'pshome', 'shellid', 'nestedpromptlevel')
function Find-KitPsCaseClash([string]$Text) {   # one variable assigned under two spellings in one function or the script body (the second overwrites the first): '$a (line 3) / $A (line 9)'
  $tokens = $null; $errs = $null; $ast = [System.Management.Automation.Language.Parser]::ParseInput($Text, [ref]$tokens, [ref]$errs)
  $byScope = @{}
  foreach ($v in @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.VariableExpressionAst] }, $true))) {
    $path = $v.VariablePath; if ($path.IsDriveQualified -and -not ($path.IsScript -or $path.IsGlobal -or $path.IsLocal -or $path.IsPrivate)) { continue }
    $name = $path.UserPath -replace '^(script|global|local|private|using):', ''; if ($name.ToLower() -in $script:KitPsAutoVars) { continue }
    $scope = $v.Parent; while ($scope -and $scope -isnot [System.Management.Automation.Language.FunctionDefinitionAst]) { $scope = $scope.Parent }
    $key = if ($scope) { $scope.Extent.StartOffset } else { -1 }
    $set = ($v.Parent -is [System.Management.Automation.Language.AssignmentStatementAst] -and [object]::ReferenceEquals($v.Parent.Left, $v)) -or ($v.Parent -is [System.Management.Automation.Language.ForEachStatementAst] -and [object]::ReferenceEquals($v.Parent.Variable, $v))   # -and / -or: one precedence; a param reassigned ($Path -> $path) is no clash
    if (-not $byScope[$key]) { $byScope[$key] = @{} }; $low = $name.ToLower(); if (-not $byScope[$key][$low]) { $byScope[$key][$low] = [Collections.Generic.List[object]]::new() }
    $forms = $byScope[$key][$low]; $seen = @($forms | Where-Object { $_.name -ceq $name })[0]   # case-sensitive: a hashtable key would fold $P into $p
    if (-not $seen) { $forms.Add(@{ name = $name; line = $v.Extent.StartLineNumber; set = $set }) } elseif ($set) { $seen.set = $true }
  }
  foreach ($scopeVars in $byScope.Values) { foreach ($forms in $scopeVars.Values) {
      $sets = @($forms | Where-Object { $_.set }); if ($sets.Count -gt 1) { "`$$($sets[0].name) (line $($sets[0].line)) / `$$($sets[1].name) (line $($sets[1].line))" } } }
}
function Get-KitJsonShape($Node, [int]$Depth = 0) {   # one-line shape of parsed JSON: {a, b: [3] of {c, d}} (2 levels, 10 keys each)
  if ($Node -is [Collections.IDictionary]) { $ks = @($Node.Keys | Select-Object -First 10 | ForEach-Object { if ($Depth -lt 1 -and ($Node[$_] -is [Collections.IDictionary] -or $Node[$_] -is [Collections.IList])) { "$_`: $(Get-KitJsonShape $Node[$_] ($Depth + 1))" } else { "$_" } }); return "{$($ks -join ', ')$(if ($Node.Count -gt 10) { ', ...' })}" }
  if ($Node -is [Collections.IList]) { return "[$($Node.Count)]$(if ($Node.Count) { " of $(if ($Depth -lt 2) { Get-KitJsonShape $Node[0] ($Depth + 1) } elseif ($null -eq $Node[0]) { 'null' } else { $Node[0].GetType().Name })" })" }
  if ($null -eq $Node) { 'null' } else { $Node.GetType().Name.ToLower() }
}
function Get-KitJsonKeys($Node, [Collections.Generic.HashSet[string]]$Want) {   # the wanted keys found nowhere in parsed JSON (keys or short string values: Counter / groupby keys), early stop
  $left = [Collections.Generic.HashSet[string]]::new($Want); $stack = [Collections.Generic.Stack[object]]::new(); $stack.Push($Node)
  while ($stack.Count -and $left.Count) { $n = $stack.Pop()
    if ($n -is [Collections.IDictionary]) { foreach ($k in $n.Keys) { [void]$left.Remove("$k"); $v = $n[$k]; if ($v -is [string]) { [void]$left.Remove($v) } elseif ($v -is [Collections.IEnumerable]) { $stack.Push($v) } } }
    elseif ($n -is [Collections.IList]) { foreach ($x in $n) { if ($x -is [string]) { [void]$left.Remove($x) } elseif ($x -is [Collections.IEnumerable]) { $stack.Push($x) } } } }
  @($left)
}
# python -c code that opens a literal file (faults 2026-12-03, script-faults data-shape / path-missing: agents guess file names and keys):
# a missing file -> @{ deny } with its folder's near names; one json.load(open(<file>)) without a key the code indexes -> @{ note } with its shape
function Test-KitPyFileRead([string]$Code, [string]$Dir, [string]$Raw) {
  if ($Code -match '\b(exists|isfile|is_file|glob)\(|\bexcept\b|\bwalk\(|listdir\(') { return }   # the code checks or lists itself
  $opens = @([regex]::Matches($Code, '\bopen\(\s*r?([''"])(?<f>[^''"\r\n{}$*?%]+)\1(?<rest>[^)]*)\)') | Where-Object { $_.Groups['rest'].Value -notmatch '^\s*,\s*[''"][^''"]*[wax+]|\bmode\s*=\s*[''"][^''"]*[wax+]' } | ForEach-Object { $_.Groups['f'].Value })   # a write mode (positional or mode=): made here
  $loops = @(if ($Code -notmatch '([''"])[wax]\+?b?\1') { foreach ($lm in [regex]::Matches($Code, '\bfor\s+(?<v>\w+)\s+in\s*[\[(](?<l>[^\])\r\n]*)[\])]')) {   # for f in ['a.json', ...]: open(f)
        if ($Code -match "\bopen\(\s*$($lm.Groups['v'].Value)\b") { [regex]::Matches($lm.Groups['l'].Value, '([''"])(?<f>[^''"{}$*?%]+\.\w{2,5})\1') | ForEach-Object { $_.Groups['f'].Value } } } })
  $resolve = { param($f) $f = $f -replace '\\\\', '\' -replace '^/([A-Za-z])(?=/)', '$1:'
    if ($f -match '^[A-Za-z]:|^\\\\') { $f } elseif ($Dir -and -not [IO.Path]::IsPathRooted($f)) { Join-Path $Dir $f } }   # /x and no cwd: unknown, skipped
  foreach ($f in @($opens + $loops | Select-Object -Unique)) { $p = & $resolve $f; if (-not $p -or (Test-Path -LiteralPath $p -PathType Leaf)) { continue }
    $leafName = Split-Path $p -Leaf; if (([regex]::Matches($Raw, [regex]::Escape($leafName))).Count -gt 1) { continue }   # named twice: an earlier step may write it
    $up = Split-Path $p; if (-not $up -or -not (Split-Path $up) -or -not (Test-Path -LiteralPath $up -PathType Container)) { continue }
    $stem = $leafName.Substring(0, [Math]::Min(6, $leafName.Length))
    $near = @(Get-ChildItem -LiteralPath $up -File -Force -ErrorAction SilentlyContinue | Where-Object { $_.Name.StartsWith($stem, 'OrdinalIgnoreCase') } | Select-Object -First 8 | ForEach-Object Name)
    $deep = @(try { [IO.Directory]::EnumerateFiles($up, $leafName, [IO.EnumerationOptions]@{ RecurseSubdirectories = $true; MaxRecursionDepth = 2; IgnoreInaccessible = $true }) | Select-Object -First 3 } catch { })
    $has = if ($deep) { "found at: $($deep -join ', ')" } elseif ($near) { "$up holds: $($near -join ', ')" } else { "$up has no $stem* file" }
    return @{ deny = "kit guard: the python code opens $f, which does not exist ($has): open the real file (Glob finds it); a file made first: check os.path.exists (script-fault path-missing)." } }
  # keys: one json.load, of one literal file this command does not write (a note: Counter, regex groups and second sources stay possible)
  $jl = [regex]::Match($Code, '\bjson\.load\(\s*open\(\s*r?([''"])(?<f>[^''"\r\n{}$*?%]+)\1')
  if (-not $jl.Success -or ([regex]::Matches($Code, '\bjson\.loads?\(')).Count -ne 1 -or $Code -match '\bsys\.(argv|stdin)|\bopen\(\s*[A-Za-z_]|\bcsv\.|environ\[|urlopen|requests\.|subprocess') { return }
  $f = $jl.Groups['f'].Value; $p = & $resolve $f
  if (-not $p -or ([regex]::Matches($Raw, [regex]::Escape((Split-Path $p -Leaf)))).Count -gt 1 -or -not (Test-Path -LiteralPath $p -PathType Leaf) -or (Get-Item -LiteralPath $p).Length -gt 256KB) { return }
  $own = { param($k) $q = [regex]::Escape($k); $Code -match "([''`"])$q\1\s*:|\[\s*([''`"])$q\2\s*\]\s*([-+*/|&]|//)?=(?!=)|\b$q\s*=(?!=)" }   # a key the code makes itself
  $want = [Collections.Generic.HashSet[string]]::new([string[]]@([regex]::Matches($Code, '(?<=[\w)\]])\[\s*([''"])(?<k>[^''"\r\n]{1,80})\1\s*\]|\.get\(\s*([''"])(?<k>[^''"\r\n]{1,80})\2') | ForEach-Object { $_.Groups['k'].Value } | Where-Object { -not (& $own $_) }))
  try { $doc = [IO.File]::ReadAllText($p) | ConvertFrom-Json -AsHashtable -Depth 200 -NoEnumerate -ErrorAction Stop } catch { return @{ note = "kit guard: $f is not one JSON document ($("$($_.Exception.Message)".Split("`n")[0])): a .jsonl is one json.loads per non-empty line; kitbag.py shape $f shows what it holds (script-fault data-shape)." } }
  if (-not $want.Count -or -not ($miss = @(Get-KitJsonKeys $doc $want))) { return }
  $shape = Get-KitJsonShape $doc; if ($shape.Length -gt 400) { $shape = $shape.Substring(0, 400) + '...' }
  @{ note = "kit guard: $f has no key $(($miss | ForEach-Object { "'$_'" }) -join ', ') at any depth; it holds $shape. kitbag.py shape $f prints the tree; index the keys it has (script-fault data-shape)." }
}
# ---- edits: Write / Edit / MultiEdit content of a work/agents .ps1 (case clash); only new problems count
function Test-KitScriptEdit([string]$Path, $ToolInput) {   # also: Write / Edit of an existing notebook (a new one: Write; NotebookEdit edits existing ones)
  if ("$($ToolInput.file_path)" -match '\.ipynb$' -and (Test-Path -LiteralPath "$($ToolInput.file_path)" -PathType Leaf) -and (Get-KitBaseMode 'notebook') -eq 'on') { return "kit guard: Write / Edit of a notebook breaks its JSON cells: use $(Get-KitBaseTool 'NotebookEdit'), e.g. NotebookEdit notebook_path <file> cell_id <id> new_source <code> (base-tool notebook; AGENTS.md `"Base tools first`")" }
  if (-not $Path -or $Path -notmatch '\.ps1$' -or ($Path -replace '\\', '/') -notmatch '/work/agents/') { return }
  $old = if (Test-Path -LiteralPath $Path -PathType Leaf) { [IO.File]::ReadAllText($Path) } else { '' }
  $new = if ($null -ne $ToolInput.content) { [string]$ToolInput.content } else { $old }
  foreach ($ed in @($(if ($null -ne $ToolInput.old_string) { $ToolInput } else { @($ToolInput.edits) })) | Where-Object { $_ -and $null -ne $_.old_string }) {
    $at = $new.IndexOf([string]$ed.old_string); if ($at -lt 0) { return }   # the tool itself refuses a missing old_string
    $new = if ($ed.replace_all) { $new.Replace([string]$ed.old_string, [string]$ed.new_string) } else { $new.Substring(0, $at) + $ed.new_string + $new.Substring($at + ([string]$ed.old_string).Length) }
  }
  $was = @(Find-KitPsCaseClash $old); $hit = @(Find-KitPsCaseClash $new | Where-Object { $_ -notin $was })
  if ($hit) { return "kit guard: $Path`: $($hit[0]) are ONE variable (PowerShell names are case-insensitive: the second overwrites the first): rename one to a full word (`$appPath, `$argList) (script-fault ps-case-clash)" }
}
# ---- commands: shim quotes, bash -n, PowerShell payloads, MSYS path conversion, case-clashing agent scripts
Register-KitAdapter 'guard' 'script-faults' @{ check = { param($a)
    $raw = "$($a.raw)"; $hook = $a.hook; $tool = "$($hook.tool_name)"; $cwd = if ($hook.cwd) { "$($hook.cwd)" } else { (Get-Location).Path }; $cwd0 = $cwd   # $cwd follows cd; $null after a cd to an unknown place
    $isBash = $tool -eq 'Bash'
    $fix = "& $($KitCmd.dev) dir -Agent <id> -Name"
    $body = [regex]::Replace($raw, '(?ms)<<-?\s*([''"]?)(\w+)\1([^\n]*)\n.*?^\s*\2\s*$', '<<doc$3')   # heredoc bodies are data
    $segs = if ($isBash -or -not $tool) { @(Split-CommandSegments $body 'Bash') } else { @() }
    # python -c through a .bat shim: cmd.exe re-parses quotes, | & < > ^ % and cuts at a newline ('|| goto :error'); Bash: a bare python /
    # python3 runs as the real python.exe behind it (rewrite below; owner 2026-12-01: a one-off python -c runs inline, no script file)
    $pyRisky = { param($code) $code -match '[\r\n"]' -or ($code -notmatch '\s' -and $code -match '[&|<>^()%]') }   # cmd.exe ends at a newline, toggles on \", splits a space-free argument at & | < > ^
    $pyReal = ''; $pyShimDeny = $null; $psPyRw = $null
    if ($script:GuardWin -and ($shim = Get-KitPyShim)) {
      # a bare python / python3 / py only: an explicit python.exe path skips the shim
      $psWords = { param($cAst) @($cAst.CommandElements | ForEach-Object { if ($null -ne $_.Value) { "$($_.Value)" } else { "$($_.Extent.Text)" } }) }
      $psCmds = if ($tool -eq 'PowerShell') { @(@(CmdAsts "$($a.rw)") | Where-Object { $_ }) } else { @() }
      $codes = if ($tool -eq 'PowerShell') { @($psCmds | ForEach-Object { Get-KitPyCode (& $psWords $_) }) }
        else { @(foreach ($seg in $segs) { Get-KitPyCode @(Get-KitBashWords $seg) }) }
      if (@($codes | Where-Object { & $pyRisky $_ }).Count) { $pyReal = Get-KitPyReal
        $pyHow = if ($pyReal) { 'Run the real exe inline: "' + $pyReal + '" -X utf8 -c ''<code>'' (PowerShell: & first)' } else { 'Feed the code on stdin: python -X utf8 - <<''EOF'' (<= 8 lines)' }
        $pyShimDeny = "kit guard: python here is $shim (a .bat shim: cmd.exe re-reads python -c code, so quotes, | & < > ^ ( ) % and newlines break it: '|| goto :error'). $pyHow (script-fault py-shim-quote)."
        # PowerShell: each bare python / python3 command word -> & "<real exe>" (tidy-11: 231 denies); a python past the command word: denied
        if ($tool -eq 'PowerShell' -and $pyReal) {
          $psHit = @($psCmds | Where-Object { ($pyC = Get-KitPyCode (& $psWords $_)) -and (& $pyRisky $pyC) })
          if (@($psHit | Where-Object { "$($_.CommandElements[0].Extent.Text)" -notmatch '^python3?$' }).Count) { return $pyShimDeny }
          $psPyRw = "$($a.rw)"
          foreach ($ph in @($psHit | Sort-Object { $_.CommandElements[0].Extent.StartOffset } -Descending)) { $e0 = $ph.CommandElements[0].Extent
            $psPyRw = $psPyRw.Remove($e0.StartOffset, $e0.EndOffset - $e0.StartOffset).Insert($e0.StartOffset, $(if ($ph.InvocationOperator -eq [System.Management.Automation.Language.TokenKind]::Unknown) { "& `"$pyReal`"" } else { "`"$pyReal`"" })) } }
        elseif (-not ($isBash -and $pyReal)) { return $pyShimDeny } }
    }
    if ($isBash -and $raw -match '[''"`(]|<<' -and ($be = Test-KitBashParse $raw)) { return "kit guard: Bash cannot parse this command (bash -n: $be): an unbalanced quote or heredoc marker. Fix the quoting and keep it one level deep (code in '...', a ' inside it as '\''); a program over 8 lines: Write a file and run it (script-fault sh-quote)." }
    # a heredoc that writes a .ps1 (often run next in the same call): its code must parse (faults 2026-11-26: ParserError <file>:2)
    if ($isBash) { foreach ($hdRx in '(?ms)(?<!>)>\s*["'']?(?<f>[^\s"''<>;&|]+\.ps1)["'']?\s*<<-?\s*([''"]?)(?<t>\w+)\1[^\n]*\n(?<b>.*?)^\s*\k<t>\s*$', '(?ms)<<-?\s*([''"]?)(?<t>\w+)\1\s*(?<!>)>(?!>)\s*["'']?(?<f>[^\s"''<>;&|]+\.ps1)["'']?[^\n]*\n(?<b>.*?)^\s*\k<t>\s*$') {
        foreach ($hdM in [regex]::Matches($raw, $hdRx)) { if ($pe = Get-KitPsParseError $hdM.Groups['b'].Value) { return "kit guard: the heredoc writes $($hdM.Groups['f'].Value) with PowerShell that does not parse ($pe): write the file with the Write tool, then run it (script-fault ps-parse)." } } } }
    # the Bash tool and Git Bash on Windows change a command after bash -n passed (measured 2026-12-01)
    if ($script:GuardWin -and $isBash) {
      if ($raw.Length -gt [int](Get-KitParam 'guard.bashMaxChars')) { return "kit guard: this Bash command is $($raw.Length) chars: the Bash tool breaks commands over ~7000 (-c: line <n>: unexpected EOF while looking for a matching quote; bash -n passes). Write file content with the Write tool (a heredoc body is file content), then run a short command (script-fault sh-quote)." }
      # \\ arrives as \: in a quoted heredoc, '...', outside quotes and \\\\ in "..." that changes the text bash gets ("\\" alone: same result)
      $halved = @([regex]::Matches($raw, '(?ms)<<-?\s*([''"]?)(\w+)\1[^\n]*\n(.*?)^\s*\2\s*$') | Where-Object { $_.Groups[1].Value -or $_.Groups[3].Value -match '\\\\[\\$`]' } | ForEach-Object { $_.Groups[3].Value }) + @(foreach ($seg in $segs) { foreach ($sw in @(Get-KitBashWords $seg -Source)) {
            $noDq = $sw -replace '"(?:\\.|[^"\\])*"', ''; [regex]::Matches($noDq, "'[^']*'") | ForEach-Object Value
            # a ' inside "..." is no quote (faults 2026-12-03: python -c "...replace('\\\\','')" passed): "..." parts matched first
            if (($noDq -replace "'[^']*'", '') -match '\\\\' -or @([regex]::Matches($sw, '"(?:\\.|[^"\\])*"|''[^'']*''') | Where-Object { $_.Value[0] -eq '"' -and $_.Value -match '\\\\\\\\' }).Count) { $sw } } })
      if (@($halved | Where-Object { $_.Contains('\\') }).Count) { return "kit guard: the Bash tool turns \\ into \ before bash runs (in heredoc bodies, '...', outside quotes, \\\\ in `"...`"; a written '\\n' arrives as '\n': SyntaxError: unterminated string literal). Write the program or file with the Write tool ($fix x.py) and run it (script-fault py-shell-source)." }
      if (Find-KitAnsiCr $body) { return "kit guard: a `$'\r' inside `$(...) loses its CR in Git Bash, two in one `"...`" fail (eval: unexpected EOF while looking for a matching paren; bash -n passes; a .sh file fails the same way): set cr=`$'\r' before the `$(...) and use `"`$cr`", or tr -d '\r' (script-fault sh-quote)." }
    }
    $msIns = [Collections.Generic.List[int]]::new(); $msFrom = 0; $msWhy = $null   # msys rewrite: each bad segment's place in the command (in order)
    $pyNotes = [Collections.Generic.List[string]]::new()   # Test-KitPyFileRead notes (keys a .get never finds)
    if ($tool -eq 'PowerShell') { $psDir = $cwd0; foreach ($pyAst in @(@(CmdAsts "$($a.rw)") | Where-Object { $_ })) {
        $pyFw = @($pyAst.CommandElements | ForEach-Object { if ($null -ne $_.Value) { "$($_.Value)" } else { "$($_.Extent.Text)" } })
        if ($pyFw[0] -match '^(Set-Location|cd|sl|chdir|Push-Location|pushd|Pop-Location|popd)$') { $psTo = if ($pyFw.Count -eq 2 -and $pyFw[0] -notmatch 'Pop') { $pyFw[1] }   # follows a literal location
          $psDir = if (-not $psTo -or $psTo -match '[$`~*?]') { $null } elseif ([IO.Path]::IsPathRooted($psTo)) { $psTo } elseif ($psDir) { Join-Path $psDir $psTo }; continue }
        if (($pyFc = Get-KitPyCode $pyFw) -and ($pyFr = Test-KitPyFileRead $pyFc $psDir $raw)) { if ($pyFr.deny) { return $pyFr.deny }; $pyNotes.Add($pyFr.note) } } }
    $jvEd = [Collections.Generic.List[object]]::new()   # command-word swaps: (place, length, new text, why) of each bare java / javac / jshell / jar, shimmed python
    $cmdWordAt = { param($seg, $wi, $sAt, $st)   # the command word itself: past its prefix words, inside this segment; @(place, length) or $null
      $jvSrc = @(Get-KitBashWords $seg -Source); $jvRw = "$($a.rw)"; $jvAt = $sAt
      for ($jp = 0; $jp -le $wi -and $jp -lt $jvSrc.Count -and $jvAt -ge 0; $jp++) { $jvHit = $jvRw.IndexOf($jvSrc[$jp], $jvAt); $jvAt = if ($jvHit -lt 0) { -1 } elseif ($jp -lt $wi) { $jvHit + $jvSrc[$jp].Length } else { $jvHit } }
      if ($jvAt -ge 0 -and $wi -lt $jvSrc.Count -and $jvAt + $jvSrc[$wi].Length -le $sAt + $st.Length -and -not @($jvEd | Where-Object { $_[0] -eq $jvAt }).Count) { @($jvAt, $jvSrc[$wi].Length) } }
    foreach ($seg in $segs) {
      $st = $seg.Trim(); $sAt = if ($st) { "$($a.rw)".IndexOf($st, $msFrom) } else { -1 }; if ($sAt -ge 0) { $msFrom = $sAt + $st.Length }
      $words = @(Get-KitBashWords $seg); if (-not $words.Count) { continue }
      $wi = 0; while ($wi -lt $words.Count -and $words[$wi] -match '^\w+=|^(env|command|exec|nohup|timeout|sudo|time|\d+[smh]?)$') { $wi++ }; if ($wi -ge $words.Count) { continue }
      $leaf = ($words[$wi] -replace '^.*[\\/]', '').ToLower() -replace '\.(exe|cmd|bat)$', ''
      # Git Bash misses a JDK that PATH holds in Windows form (faults 2026-11-26: javac: command not found): run JAVA_HOME's binary
      if ($script:GuardWin -and $isBash -and $sAt -ge 0 -and $words[$wi] -match '^(java|javac|jshell|jar)(\.exe)?$' -and $env:JAVA_HOME -and (Test-Path -LiteralPath (Join-Path $env:JAVA_HOME "bin/$leaf.exe")) -and ($cw = & $cmdWordAt $seg $wi $sAt $st)) {
        $jvEd.Add(@($cw[0], $cw[1], "`"`$JAVA_HOME/bin/$leaf`"", "Git Bash misses $leaf when PATH holds the JDK in Windows form: `"`$JAVA_HOME/bin/$leaf`" runs the JDK the gated build uses (script-fault jdk-path)")) }
      # python -c code the shim breaks: the real python.exe runs it (a python not at the command word: denied above's way)
      if ($pyReal -and ($pyC = Get-KitPyCode $words) -and (& $pyRisky $pyC)) {
        if ($sAt -lt 0 -or $words[$wi] -notmatch '^python3?$' -or -not ($cw = & $cmdWordAt $seg $wi $sAt $st)) { return $pyShimDeny }
        $jvEd.Add(@($cw[0], $cw[1], "`"$pyReal`"", "python here is a .bat shim that breaks python -c code: `"$pyReal`" runs it (script-fault py-shim-quote)")) }
      if ($leaf -match '^(pwsh|powershell)$') {   # the payload PowerShell gets after Bash removed the quotes ('' is no escape in Bash)
        $ci = [array]::FindIndex([string[]]$words, [Predicate[string]] { param($w) $w -match '^-(c|command)$' }); $src = @(Get-KitBashWords $seg -Source)
        $exp = if ($ci -gt 0 -and $ci + 1 -lt $src.Count) { Get-KitBashExpansion $src[$ci + 1] }
        if ($exp -eq '`') { return "kit guard: Bash runs the backticks inside this double-quoted pwsh -Command as a command substitution (PowerShell's escape character is Bash's): single-quote the code; code over 8 lines: write it to a .ps1 (Write tool; $fix x.ps1) and run pwsh -NoProfile -File <file> (script-fault ps-parse)." }
        # -Command -: the code comes on stdin
        if (-not $exp -and $ci -gt 0 -and $ci + 1 -lt $words.Count -and $words[$ci + 1] -ne '-' -and ($pe = Get-KitPsParseError $words[$ci + 1])) { return "kit guard: the -Command code PowerShell gets after Bash quoting does not parse ($pe; '' inside '...' ends the Bash quote). Fix the quoting (a ' inside '...' as '\''); code over 8 lines: write it to a .ps1 (Write tool; $fix x.ps1) and run pwsh -NoProfile -File <file> (script-fault ps-parse)." }
        # 'a''b' parses but loses its quotes (faults 2026-12-02: -Filter "Name=''java.exe''" reached CIM as Name=java.exe: Invalid query)
        $sqWord = if ($ci -gt 0 -and $ci + 1 -lt $src.Count) { $src[$ci + 1] -replace "'\\''", '_' }   # '\'' is the right way: never denied
        if ($sqWord -match "^'" -and $sqWord -match "[^']''[^']") { return "kit guard: '' inside a single-quoted Bash word ends and restarts the quote: PowerShell gets the text without those quotes. Write a ' inside '...' as '\'' (or double-quote the code); code over 8 lines: write it to a .ps1 (Write tool; $fix x.ps1) and run pwsh -NoProfile -File <file> (script-fault ps-quote)." }
        # "...$x...": Bash puts its own (mostly unset: empty) value in first; what PowerShell then gets must parse (faults 2026-12-01)
        if ($exp -eq '$' -and $ci -gt 0 -and $ci + 1 -lt $src.Count -and $src[$ci + 1] -match '^"(?<in>[\s\S]*)"$') { $psSim = $Matches['in'] -replace '\\\$', "`u{1}" -replace '\$(\{[^}]*\}|[\w?@*#!-]+)', '' -replace "`u{1}", '$' -replace '\\(["\\`])', '$1'
          if ($pe = Get-KitPsParseError $psSim) { return "kit guard: Bash replaces each `$name in this double-quoted pwsh -Command before PowerShell runs it (an unset one with nothing), and the code it then gets does not parse ($pe). Single-quote the code; code over 8 lines: write it to a .ps1 (Write tool; $fix x.ps1) and run pwsh -NoProfile -File <file> (script-fault ps-parse)." } }
        # pwsh -File <an agent's .ps1>: parsed first, so a syntax slip costs no run (the PowerShell tool parses its own)
        $fi = [array]::FindIndex([string[]]$words, [Predicate[string]] { param($w) $w -match '^-(f|file)$' })
        if ($fi -gt 0 -and $fi + 1 -lt $words.Count -and ($words[$fi + 1] -replace '\\', '/') -match '/work/agents/.+\.ps1$' -and (Test-Path -LiteralPath $words[$fi + 1] -PathType Leaf) -and ($pe = Get-KitPsParseError ([IO.File]::ReadAllText($words[$fi + 1])))) { return "kit guard: $($words[$fi + 1]) does not parse ($pe): fix it with the Edit tool, then run it (script-fault ps-parse)." }
        if ($ci -gt 0 -and $ci + 1 -lt $words.Count -and $words[$ci + 1] -match '(^|[\s;&(])python[\d.]*(\.exe)?\s(-\w+\s+\S+\s+)*-c\s') { return "kit guard: python -c inside pwsh -Command passes three quoting layers (Bash, PowerShell, the python shim): its strings end early (SyntaxError: unterminated string literal). Run python -X utf8 -c '<code>' straight from Bash (one layer; the guard runs the real python.exe) (script-fault py-shell-source)." }
      }
      # sed -i with an escaped backslash on a .py: Bash and sed each eat one level of the escapes (SyntaxError at the next run)
      if ($leaf -eq 'sed' -and @($words | Where-Object { $_ -cmatch '^-[a-zA-Z]*i' }).Count -and @($words | Where-Object { $_ -match '\.py$' }).Count -and $seg -match '\\\\') { return "kit guard: sed -i with escaped backslashes on a .py file loses a level of escaping (SyntaxError: unexpected character after line continuation character): change it with the Edit tool (script-fault py-shell-source)." }
      # cd / git -C to a guessed absolute folder (faults 2026-12-02: repo and org folders by name): the nearest real parent's folders instead;
      # a probe (its own 2>/dev/null or ||; test -d) or a command that makes the folder first: allowed (faults 2026-12-03: a later 2>/dev/null let cd through)
      $pmAt = if ($leaf -eq 'cd') { $wi + 1 } elseif ($leaf -eq 'git' -and $words[$wi + 1] -ceq '-C') { $wi + 2 } else { -1 }
      $pmProbe = if ($sAt -ge 0) { "$($a.rw)".Substring($sAt) -match '^[^;&|\n]*?(\|\||2>\s*/dev/null)' } else { $raw -match '\|\||2>\s*/dev/null' }
      if ($isBash -and $pmAt -gt 0 -and $pmAt -lt $words.Count -and -not $pmProbe -and $raw -notmatch '(^|[\s;&|(!])(test|\[\[?)\s+-[de]\s|\b(mkdir|clone|worktree|wt\s+new|init|cp|mv|ln|tar|unzip|rsync|venv|create)\b') {
        $pmDir = $words[$pmAt] -replace '\\', '/'; if ($script:GuardWin) { $pmDir = $pmDir -replace '^/([A-Za-z])(?=/|$)', '$1:' }
        if ($pmDir -match '^([A-Za-z]:)?/' -and $pmDir -notmatch '[$*?~`]' -and -not (Test-Path -LiteralPath $pmDir -PathType Container)) {
          $pmUp = Split-Path $pmDir; while ($pmUp -and -not (Test-Path -LiteralPath $pmUp -PathType Container)) { $pmUp = Split-Path $pmUp }
          if ($pmUp -and (Split-Path $pmUp)) {   # a guess inside a real folder (a drive or file-system root: a made-up path, left to the shell)
            $pmHas = @(Get-ChildItem -LiteralPath $pmUp -Directory -Force -ErrorAction SilentlyContinue | Select-Object -First 15 | ForEach-Object Name) -join ', '
            return "kit guard: $pmDir does not exist ($pmUp holds: $pmHas): $leaf to the real folder (repo folders: the repos setting, kitbag.py settings explain repos) (script-fault path-missing)." } } }
      if ($isBash -and ($pyFc = Get-KitPyCode $words) -and ($pyFr = Test-KitPyFileRead $pyFc $cwd $raw)) { if ($pyFr.deny) { return $pyFr.deny }; $pyNotes.Add($pyFr.note) }
      if ($leaf -match '^(cd|pushd|popd)$') { $cdTo = if ($leaf -ne 'popd' -and $wi + 1 -lt $words.Count -and $words[$wi + 1] -ne '-') { $words[$wi + 1] -replace '^/([A-Za-z])(?=/|$)', '$1:' }   # $cwd follows a literal cd; popd, cd -, bare cd: unknown
        $cwd = if (-not $cdTo -or $cdTo -match '[$`~*?]') { $null } elseif ($cdTo -match '^[A-Za-z]:') { $cdTo } elseif ($cwd -and -not [IO.Path]::IsPathRooted($cdTo)) { Join-Path $cwd $cdTo } else { $null } }
      # Git Bash turns a /x argument into C:/Program Files/Git/x for a Windows program (/d/x: the Git Bash path rule; /tmp, /dev: mounts):
      # the segment runs with MSYS_NO_PATHCONV=1 (rewrite), unless it also passes a mount path that needs the conversion
      # converted (measured 2026-12-02): a leading /x, /x after the first =, /x after a " anywhere (git grep 'Mapping\("/a'); never an arg with a space
      if ($script:GuardWin -and $isBash -and $raw -notmatch 'MSYS_NO_PATHCONV=1|MSYS2_ARG_CONV_EXCL' -and $leaf -match '^(node|python[\d.]*|py|pwsh|powershell|java|javac|mvnw?|mvnd|gradlew?|npx|npm|yarn|pnpm|adb|dotnet|glab|gh|aws|docker|kubectl|curl|ffmpeg|git)$' -and $raw -notmatch 'pokey\.ps1') {   # pokey.ps1 api turns C:/Program Files/Git/x back into /x
        $argsAfter = @($words | Select-Object -Skip ($wi + 1)); $msAt = '(^|^[^=]*=|")/'
        $bad = @($argsAfter | Where-Object { $_ -match "$msAt(?![/\s]|(tmp|dev|proc|usr|bin|etc|mingw64|cmd|[A-Za-z])(/|$))[\w.@~+-]" -and $_ -notmatch '\s|\*' })
        if ($bad) {
          $mount = @($argsAfter | Where-Object { $_ -match "$msAt(tmp|dev|proc|usr|bin|etc|mingw64|cmd)(/|$)" -and $_ -notmatch '\s' }).Count; $msPart = $bad[0] -replace '^(?:[^=]*=|.*")(?=/)', ''
          if ($sAt -ge 0 -and -not $mount) { $msIns.Add($sAt); if (-not $msWhy) { $msWhy = "Git Bash would turn $($bad[0]) for $leaf into C:/Program Files/Git$($msPart): MSYS_NO_PATHCONV=1 keeps it (rule msys-path)" }; continue }
          return "kit guard: Git Bash rewrites the argument $($bad[0]) for $leaf (a Windows program) into C:/Program Files/Git$($msPart) (MSYS path conversion). Prefix the command with MSYS_NO_PATHCONV=1 (or export MSYS_NO_PATHCONV=1 first), or run it from the PowerShell tool (rule msys-path)." }
      }
    }
    # killed waits, Git Bash /tmp (faults: decide wait under timeout, /tmp read by a Windows python)
    if ($isBash -and $raw -match '\bdecide\s+wait\b' -and $raw -match '(^|[;&|(]\s*)timeout\s+\S+\s' -and $raw -notmatch '-MaxMinutes') { return "kit guard: a shell timeout kills decide wait mid-poll and drops its answer: run decide wait -Id <id> -MaxMinutes <m> (PENDING + exit 1 at the limit; default 4, inside the 5 min prompt cache) (script-fault decide-wait-timeout)." }
    if ($script:GuardWin -and $isBash -and $raw -match '(^|[\s;&|(])(python[\d.]*|py|node)(\.exe)?\s' -and $raw -match '[(=,\[]\s*r?[''"]/tmp/') { return "kit guard: a /tmp path inside python or node code opens <drive>:\tmp, not Git Bash's /tmp (only a bare argument is converted): put the file under $fix <file> (script-fault posix-path)." }   # arch-ok: matches agents' /tmp, writes none
    # a work/agents .ps1 about to run with $a / $A in one scope (the second spelling overwrites the first)
    foreach ($m in [regex]::Matches($raw, '(?:-File\s+|(?:^|[;|&(\n]\s*)(?:[&.]\s+)?)[''"]?(?<p>[^\s''"`;|&(){}]+[\\/]work[\\/]agents[\\/][^\s''"`;|&(){}]+\.ps1)\b')) {
      $sp = $m.Groups['p'].Value -replace '^/([A-Za-z])(?=/)', '$1:'; $sp = if ([IO.Path]::IsPathRooted($sp)) { $sp } else { Join-Path $cwd0 $sp }
      if ((Test-Path -LiteralPath $sp -PathType Leaf) -and ($cc = @(Find-KitPsCaseClash ([IO.File]::ReadAllText($sp))))) { return "kit guard: $($m.Groups['p'].Value): $($cc[0]) are ONE variable (PowerShell names are case-insensitive: the second overwrites the first): rename one to a full word, then run it (script-fault ps-case-clash)." }
    }
    if ($psPyRw) { return @{ rewrite = $psPyRw; why = "python here is a .bat shim that breaks python -c code: `"$pyReal`" runs it (script-fault py-shim-quote)$(@($pyNotes | ForEach-Object { "; $_" }) -join '')" } }
    if ($msIns.Count -or $jvEd.Count) { $msOut = "$($a.rw)"   # every edit, last first; at one place the jdk swap before the msys prefix
      $allEd = @(@($jvEd | ForEach-Object { [pscustomobject]@{ at = $_[0]; len = $_[1]; text = $_[2]; ord = 0 } }) + @($msIns | ForEach-Object { [pscustomobject]@{ at = $_; len = 0; text = 'MSYS_NO_PATHCONV=1 '; ord = 1 } }))
      foreach ($ed in @($allEd | Sort-Object @{ Expression = 'at'; Descending = $true }, @{ Expression = 'ord'; Descending = $false })) { $msOut = $msOut.Remove($ed.at, $ed.len).Insert($ed.at, $ed.text) }
      $whyAll = @($msWhy) + @($jvEd | ForEach-Object { $_[3] }) + @($pyNotes)
      return @{ rewrite = $msOut; why = (@($whyAll | Where-Object { $_ } | Select-Object -Unique) -join '; ') } }
    if ($pyNotes.Count) { return @{ note = ($pyNotes -join "`n") } }
  } }
# ---- reads: cat / type / Get-Content of a whole file skips the Read caps (owner 2026-11-27: SKILL.md, lead notes, briefs, results
# and product files dumped whole); a pipe to a limiter, a redirect or a ranged Get-Content passes
Register-KitAdapter 'guard' 'file-dumps' @{ check = { param($a)
    $hook = $a.hook; $cwd = if ($hook.cwd) { "$($hook.cwd)" } else { (Get-Location).Path }
    $body = [regex]::Replace([regex]::Replace("$($a.raw)", '(?ms)<<-?\s*([''"]?)(\w+)\1([^\n]*)\n.*?^\s*\2\s*$', '<<doc$3'), '\s\d?>&\d|\s\d>\s*\S+', ' ')   # 2>&1, 2>/dev/null: stderr only
    $kit = "$script:KitRoot" -replace '\\', '/'; $kitCap = [int](Get-KitParam 'guard.kitReadLines'); $anyCap = [int](Get-KitParam 'guard.readMaxLines')
    $printer = '^(more|less|cat|Out-Host|Out-String|Write-Output|echo)$'   # a pipe into anything else consumes the text; $(...) / (...) feed a command
    foreach ($m in [regex]::Matches($body, '(?im)(?:^|[;&\n]|\|\|)\s*(?:cat|type|Get-Content|gc)\s+(?<a>[^;&|\n<>()]+?)\s*(?<n>$|[;&\n)]|\|\s*(?<p>[\w-]+)|>)')) {
      if ($m.Groups['n'].Value -eq '>' -or ($m.Groups['p'].Success -and $m.Groups['p'].Value -notmatch $printer) -or $m.Groups['a'].Value -match '(^|\s)-(TotalCount|Head|Tail|First|Last)\b') { continue }
      $dir = $cwd; $cds = [regex]::Matches($body.Substring(0, $m.Index), '(?:^|[;&\n])\s*cd\s+(?<d>"[^"]+"|''[^'']+''|[^\s;&|]+)'); if ($cds.Count) { $dir = $cds[$cds.Count - 1].Groups['d'].Value.Trim('''"') -replace '^/([A-Za-z])(?=/|$)', '$1:' }
      foreach ($f in @($m.Groups['a'].Value -split '\s+' | Where-Object { $_ -and $_ -notmatch '^-' })) {
        $f = $f.Trim('''"') -replace '^/([A-Za-z])(?=/)', '$1:'; if ($f -match '[$*?`{]' -or $f -match '\.(png|jpe?g|gif|webp|pdf|zip|exe|dll|class|jar)$') { continue }
        $full = try { [IO.Path]::GetFullPath($(if ([IO.Path]::IsPathRooted($f)) { $f } else { Join-Path $dir $f })) } catch { continue }
        $fi = Get-Item -LiteralPath $full -ErrorAction SilentlyContinue; if (-not $fi -or $fi.PSIsContainer) { continue }
        $isKit = ($full -replace '\\', '/').StartsWith("$kit/", [StringComparison]::OrdinalIgnoreCase) -and $full -match '\.(md|json|jsonl|log|txt|ya?ml|csv)$'
        $cap = if ($isKit) { $kitCap } else { $anyCap }; $n = 0; $sr = $null   # stops at cap + 1; an undisposed ReadLines kept the file locked in guard_server
        try { $sr = [IO.StreamReader]::new($full); while ($null -ne $sr.ReadLine() -and ++$n -le $cap) { } } catch { continue } finally { if ($sr) { $sr.Dispose() } }
        if ($cap -and $n -gt $cap) { return "kit guard: $f is over $cap lines: a whole-file cat / type / Get-Content puts all of it in your context (cap $cap lines: guard.$(if ($isKit) { 'kitReadLines (kit docs, run files)' } else { 'readMaxLines' })). Read tool: the top 40 lines (its map; a .md: Grep '^#'), then the range you need (offset / limit); a run's lead notes: pokey.ps1 lead-notes show -RunDir <run> [-Code <code>] [-Last 5]." }
      }
    } } }
# ---- base tools: a shell command doing a base tool's job is denied with that tool (owner 2026-12-01, AGENTS.md "Base tools first";
# 519 commands over 6,500 chars in one session). kit.local.json guard.baseTools.<class>: on (default; lsp: warn) | warn | off;
# guard.baseTools.local.<Tool>: a local model proxy's own tool name; KIT_GUARD_BASETOOLS: every class (tests). Thresholds: guard.* params. A kit script is run (exempt); background shells skip the wait classes.
$script:KitBaseDeferred = 'WebFetch', 'WebSearch', 'NotebookEdit', 'LSP', 'Monitor', 'TaskStop'
function Get-KitBaseMode([string]$Class) {
  if ($env:KIT_GUARD_BASETOOLS) { return "$env:KIT_GUARD_BASETOOLS" }
  $m = "$(Get-KitSetting "guard.baseTools.$Class" '')"; if ($m -in 'on', 'warn', 'off') { $m } elseif ($Class -eq 'lsp') { 'warn' } else { 'on' }
}
function Get-KitBaseTool([string]$Tool) {   # the tool's name here: a local model proxy (ANTHROPIC_BASE_URL on loopback) may serve its own (guard.baseTools.local.<Tool>)
  if ("$env:ANTHROPIC_BASE_URL" -match '^https?://(localhost|127\.[\d.]+|\[::1\])(:|/|$)' -and ($own = "$(Get-KitSetting "guard.baseTools.local.$Tool" '')")) { return $own }
  if ($Tool -eq 'SQL') { return 'the read-only SQL MCP tool (ToolSearch query "sql")' }
  if ($Tool -in $script:KitBaseDeferred) { "$Tool (not in your tools: ToolSearch select:$Tool)" } else { $Tool }
}
# a workflow step agent's turn end is its result, so a Monitor notice never reaches it (same test as guard_client.mjs inWorkflow)
function Test-KitInWorkflow($Hook) {
  $sub = "$($Hook.agent_id)"; $tp = "$($Hook.transcript_path)"; if (-not $sub -or -not $tp) { return $false }
  $wd = Join-Path (($tp -replace '[\\/]subagents[\\/].*$', '') -replace '\.jsonl$', '') 'subagents/workflows'
  foreach ($m in @(Get-ChildItem -LiteralPath $wd -Filter "agent-$sub.meta.json" -Recurse -Depth 1 -ErrorAction SilentlyContinue)) {
    try { if ((Get-Content -LiteralPath $m.FullName -Raw | ConvertFrom-Json).inWorkflowRun -ne $false) { return $true } } catch { } }
  $false
}
# the exact base-tool call for a denied command: its own pattern, paths and limits (retro tidy-13: 38 repeats of one deny with a generic example)
function Format-KitBaseCall([string]$Class, $P, [string]$Cwd, [int]$Head) {
  $av = @($P.args); $hl = if ($Head) { " head_limit $Head" } else { '' }
  $full = { param($f) $f = "$f".Trim('''"') -replace '^/([A-Za-z])(?=/|$)', '$1:'; try { [IO.Path]::GetFullPath($(if ([IO.Path]::IsPathRooted($f)) { $f } else { Join-Path $Cwd $f })) -replace '\\', '/' } catch { $f } }
  if ($Class -eq 'grep') {
    $pat = $null; $paths = [Collections.Generic.List[string]]::new(); $mode = 'content'; $flags = ''; $ext = $P.leaf -notin 'grep', 'findstr'
    $ss = $P.leaf -in 'select-string', 'sls'; $ci = $ss; $lit = $false
    for ($i = 0; $i -lt $av.Count; $i++) { $x = $av[$i]
      if (($x -cmatch '^(-e|--regexp)$' -or ($ss -and $x -match '^-Pattern$')) -and $i + 1 -lt $av.Count) { $pat = $av[++$i]; continue }
      if ($ss -and $x -match '^-(Path|LiteralPath)$' -and $i + 1 -lt $av.Count) { foreach ($sp in "$($av[++$i])" -split ',') { if ($sp.Trim()) { $paths.Add($sp.Trim()) } }; continue }
      if ($ss) { if ($x -match '^-List$') { $mode = 'files_with_matches' } elseif ($x -match '^-CaseSensitive$') { $ci = $false } elseif ($x -match '^-SimpleMatch$') { $lit = $true } elseif ($x -notmatch '^-') { if ($null -eq $pat) { $pat = $x } else { $paths.Add($x) } }; continue }
      if ($x -cmatch '^-([ABC])(\d*)$') { $n = if ($Matches[2]) { $Matches[2] } elseif ($i + 1 -lt $av.Count) { $av[++$i] }; $flags += " -$($Matches[1]) $n"; continue }
      if ($x -match '^--(include|glob)=(.+)$') { $flags += " glob `"$($Matches[2].Trim('''"'))`""; continue }
      if ($x -cmatch '^-g$|^--(include|glob)$' -and $i + 1 -lt $av.Count) { $flags += " glob `"$($av[++$i].Trim('''"'))`""; continue }
      if ($x -cmatch '^(-[mtTf]|--(max-count|type|type-not|exclude|exclude-dir|file))$') { $i++; continue }   # flags with a value: skip it
      if ($x -match '^-') { if ($x -cmatch '^-[a-zA-Z]*i' -or $x -eq '--ignore-case') { $flags += ' -i true' }; if ($x -cmatch '^-[a-zA-Z]*l') { $mode = 'files_with_matches' } elseif ($x -cmatch '^-[a-zA-Z]*c') { $mode = 'count' }; if ($x -cmatch '^-[a-zA-Z]*[EP]') { $ext = $true }; continue }
      if ($null -eq $pat) { $pat = $x } else { $paths.Add($x) } }
    if ($ss) { if ($ci) { $flags += ' -i true' }; $ext = $true; if ($lit) { $pat = [regex]::Escape("$pat") } }
    # grep's basic regex: \| \( \) are the operators, bare ( ) + ? { } are literal; Grep (ripgrep) reads them the other way round
    if (-not $ext) { $pat = [regex]::Replace("$pat", '\\([|(){}+?])|([(){}+?])', { param($m) if ($m.Groups[1].Success) { $m.Groups[1].Value } else { '\' + $m.Groups[2].Value } }) }
    $where = if ($paths.Count) { & $full $paths[0] } else { $Cwd -replace '\\', '/' }
    return "Grep pattern `"$pat`" path `"$where`" output_mode $mode$(if ($mode -eq 'content') { ' -n true' })$flags$hl$(if ($paths.Count -gt 1) { " (+$($paths.Count - 1) more path(s): one call each, or their folder)" })" }
  if ($Class -eq 'glob') {
    $name = $null; $dir = $null; $deep = $P.leaf -in 'find', 'fd', 'fdfind', 'locate' -or $P.text -match '\s(-Recurse|-r|-R|--recursive|/s)\b'
    for ($i = 0; $i -lt $av.Count; $i++) { $x = $av[$i]
      if ($x -match '^-(i?name|i?path|Filter|Include)$' -and $i + 1 -lt $av.Count) { $name = $av[++$i].Trim('''"'); continue }
      if ($x -match '^-(Path|LiteralPath)$' -and $i + 1 -lt $av.Count) { $dir = $av[++$i]; continue }
      if ($x -match '^[-/]') { continue }
      if ($x -match '[*?]') { $name = $x.Trim('''"') } elseif (-not $dir) { $dir = $x } }
    if ($name -match '^(.*)[\\/]([^\\/]*)$') { $dir = if ($dir) { "$dir/$($Matches[1])" } else { $Matches[1] }; $name = $Matches[2] }
    if (-not $name) { $name = '*' }
    return "Glob pattern `"$(if ($deep) { '**/' })$name`" path `"$(if ($dir) { & $full $dir } else { $Cwd -replace '\\', '/' })`"" }
  if ($Class -eq 'read') {
    $f = @($av | Where-Object { $_ -notmatch '^[-+]' -and $_ -notmatch '^\d+$' -and $_ -notmatch '^\d+,\d+p$' })[0]; $off = 1; $lim = 40
    # the end of a file: Read takes an offset, so the call names the file and the count (its line count - N + 1)
    if ($P.leaf -eq 'tail' -or $P.text -match '\s-Tail\s+\d') { $tn = if ($P.text -match '(?:\s-n\s*|\s-|-Tail\s+)(\d+)\b') { [int]$Matches[1] } else { 10 }; return "Read file_path `"$(& $full $f)`" offset <its line count - $($tn - 1)> limit $tn (the last $tn lines; a growing log: offset = the last line you saw + 1)" }
    if ($P.leaf -in 'head', 'get-content', 'gc' -and $P.text -match '(?:\s-n\s*|\s-|-TotalCount\s+|-Head\s+|-First\s+)(\d+)\b') { $lim = [int]$Matches[1] }
    elseif ($P.leaf -eq 'sed' -and $P.text -match '(\d+),(\d+)p') { $off = [int]$Matches[1]; $lim = [int]$Matches[2] - $off + 1 }
    elseif ($Head) { $lim = $Head }
    return "Read file_path `"$(& $full $f)`" offset $off limit $lim" }
}
function Split-KitShellStatements([string]$Text, [string]$Tool) {   # statements (; && || & newline), each an array of its pipeline's commands (|)
  $out = [Collections.Generic.List[object]]::new(); $cmds = [Collections.Generic.List[string]]::new(); $sb = [Text.StringBuilder]::new(); $q = ''; $bash = $Tool -eq 'Bash'; $piped = $false
  $endCmd = { $t = $sb.ToString().Trim(); [void]$sb.Clear(); if ($t) { $cmds.Add($t) } }
  $endSt = { & $endCmd; if ($cmds.Count) { $out.Add($cmds.ToArray()) }; $cmds.Clear() }
  for ($i = 0; $i -lt $Text.Length; $i++) {
    $ch = $Text[$i]; $nx = if ($i + 1 -lt $Text.Length) { $Text[$i + 1] } else { [char]0 }
    if ($q) { if ($q -eq '"' -and (($bash -and $ch -eq '\') -or (-not $bash -and $ch -eq '`'))) { [void]$sb.Append($ch).Append($nx); $i++; continue }; if ($ch -eq $q) { $q = '' }; [void]$sb.Append($ch); continue }
    if ($ch -eq "'" -or $ch -eq '"') { $q = $ch; [void]$sb.Append($ch); continue }
    if (($bash -and $ch -eq '\') -or (-not $bash -and $ch -eq '`')) { if ($nx -ne "`n" -and $nx -ne "`r") { [void]$sb.Append($ch).Append($nx) }; $i++; continue }   # an escape, or a line continuation
    if ($ch -eq '#' -and ($sb.Length -eq 0 -or [char]::IsWhiteSpace($sb[$sb.Length - 1]))) { while ($i + 1 -lt $Text.Length -and $Text[$i + 1] -ne "`n") { $i++ }; continue }
    $last = if ($sb.Length) { $sb[$sb.Length - 1] } else { [char]0 }
    if ($ch -eq '|') { if ($nx -eq '|') { & $endSt; $i++; $piped = $false; continue }; if ($last -eq '>') { [void]$sb.Append($ch); continue }; & $endCmd; if ($nx -eq '&') { $i++ }; $piped = $true; continue }
    if ($ch -eq '&') {
      if ($nx -eq '&') { & $endSt; $i++; $piped = $false; continue }
      if ($nx -eq '>' -or $last -eq '>' -or $last -eq '<' -or (-not $bash -and -not $sb.ToString().Trim())) { [void]$sb.Append($ch); continue }   # 2>&1, &>, PowerShell's call operator
      & $endSt; $piped = $false; continue }
    if ($ch -eq "`r") { continue }
    if ($ch -eq ';' -or $ch -eq "`n") { if ($ch -eq "`n" -and $piped -and -not $sb.ToString().Trim()) { continue }; & $endSt; $piped = $false; continue }
    [void]$sb.Append($ch); if (-not [char]::IsWhiteSpace($ch)) { $piped = $false }
  }
  & $endSt; , $out.ToArray()
}
# a chain step that changes nothing is free under guard.chainMaxSegments (owner 2026-12-01): a literal assignment, ls / cd / echo, git
# log / status / show / diff, filters (grep, sort, uniq, wc, cut, sed without -i) on output; a write redirect, tee, install or push counts
function Test-KitFreeStep($P) {
  if ($P.text -match '^\$\w+\s*=\s*(''[^'']*''|"[^"]*")$' -or ($P.leaf -eq '' -and $P.text -notmatch '\$\(|`')) { return $true }
  if ($P.text -match '\$\(|`|[<>]\(' -or $P.text -match '(?<![<>-])(\d*|&)>>?\|?\s*(?!&|/dev/null|\$null|nul\b)[^\s|&;]') { return $false }   # a substitution runs anything; 1>f, &>f write
  $av = @($P.args)
  if ($P.leaf -eq 'git') { $gi = 0; while ($gi -lt $av.Count -and $av[$gi] -match '^-') { $gi += $(if ($av[$gi] -cmatch '^-[Cc]$') { 2 } else { 1 }) }; return ($gi -lt $av.Count -and $av[$gi] -in 'log', 'status', 'show', 'diff', 'rev-parse', 'ls-files', 'blame') }
  if ($P.leaf -eq 'sed') { return -not @($av | Where-Object { $_ -cmatch '^(-[a-zA-Z]*i|--in-place)' }).Count }
  $P.leaf -in 'ls', 'dir', 'pwd', 'cd', 'echo', 'printf', 'true', 'test', '[', 'grep', 'egrep', 'fgrep', 'sort', 'uniq', 'wc', 'cut', 'head', 'tail', 'tr', 'jq'
}
Register-KitAdapter 'guard' 'base-tools' @{ check = { param($a)
    $hook = $a.hook; $tool = "$($hook.tool_name)"; if ($tool -notin 'Bash', 'PowerShell') { return }
    $raw = "$($a.raw)"; $ti = $hook.tool_input; $bg = $ti.run_in_background -eq $true; $bash = $tool -eq 'Bash'
    $notes = [Collections.Generic.List[string]]::new(); $hit = @{ deny = $null }
    $say = { param($class, $what, $use, $eg) if ($hit.deny) { return }; $mode = Get-KitBaseMode $class; if ($mode -eq 'off') { return }
      if ($class -eq 'monitor' -and (Test-KitInWorkflow $hook)) { $fgSec = [math]::Max(10, [int](Get-KitParam 'guard.fgTimeoutMaxSec') - 30); $use = 'a bounded foreground wait (you run as a workflow step: your turn end is your result, a Monitor notice never reaches you)'; $eg = "Bash timeout $fgSec bash -c 'until <done>; do sleep 2; done' (PowerShell: while (-not (<done>) -and (Get-Date) -lt `$t) { Start-Sleep 2 }), then Read the output file, repeat" }
      $msg = "kit guard: $what`: use $use, e.g. $eg (base-tool $class; AGENTS.md `"Base tools first`")"; if ($mode -eq 'warn') { $notes.Add($msg) } else { $hit.deny = $msg } }
    $kitRx = '(^|[\\/])(skills|workflows|tests)[\\/]([\w.-]+[\\/])*[\w.-]+\.(ps1|py|mjs)$'
    $limit = '^(head|tail|more|less|cat|nl|select-object|select|out-host|out-string|format-table|ft|format-list|fl)$'
    $codeExt = '\.(java|kt|kts|scala|ts|tsx|js|jsx|mjs|py|cs|go|rs|php|rb|swift|dart|vue)$'
    $wMaxL = [int](Get-KitParam 'guard.writeMaxLines'); $wMaxC = [int](Get-KitParam 'guard.writeMaxChars'); $codeMax = [int](Get-KitParam 'guard.inlineMaxLines')
    $size = { param([string]$t) $lineN = $t.Split("`n").Count; @($lineN, $t.Length) }
    # heredocs (Bash) and here-strings (PowerShell): a body written to a file is Write's, a body fed to an interpreter is a file to run
    $stdinProg = '(^|[\s;&|(])(python[\d.]*|py|node|deno|bun|pwsh|powershell|bash|sh|zsh|perl|ruby|php)(\.exe)?(\s+-[\w-]+(\s+utf8)?)*(\s+-)?\s*(<<|$)'   # no script argument: the heredoc is the program
    $hsRun = '\|\s*&?\s*(python[\d.]*|py|node|pwsh|powershell|bash|sh)\b|\b(Invoke-Expression|iex)\b|\[scriptblock\]::Create|-Command\s+\$'   # a here-string run as code (else it is data: a message, a body)
    $writeRx = '(?<![\d&<>-])>>?\s*(?!&|/dev/null|\$null|nul\b)[^\s|&;]|\btee\b|\b(Set-Content|Add-Content|Out-File)\b|::(Write|Append)All'
    foreach ($hd in [regex]::Matches($raw, '(?ms)^([^\n]*?)<<-?\s*([''"]?)(\w+)\2([^\n]*)\n(.*?)^\s*\3\s*$')) {
      $open = $hd.Groups[1].Value + ' ' + $hd.Groups[4].Value; $n = & $size $hd.Groups[5].Value
      if ($open -match $writeRx) { if ($n[0] -gt $wMaxL -or $n[1] -gt $wMaxC) { & $say 'write' "a heredoc writes $($n[0]) lines / $($n[1]) chars (cap $wMaxL / $($wMaxC): guard.writeMaxLines, guard.writeMaxChars)" 'Write' 'Write file_path <file> content <the text>' } }
      elseif ($open -match $stdinProg -and $n[0] -gt $codeMax) { & $say 'inline' "a $($n[0])-line program on stdin (cap $($codeMax): guard.inlineMaxLines)" 'Write, then run the file' "Write <crafty.ps1 dir file>.py, then python -X utf8 <file>" }
    }
    foreach ($hs in [regex]::Matches($raw, '(?s)@([''"])\r?\n(.*?)\r?\n\1@')) {
      $n = & $size $hs.Groups[2].Value
      if ($raw -match $writeRx) { if ($n[0] -gt $wMaxL -or $n[1] -gt $wMaxC) { & $say 'write' "a here-string writes $($n[0]) lines / $($n[1]) chars (cap $wMaxL / $wMaxC)" 'Write' 'Write file_path <file> content <the text>' } }
      elseif ($raw -match $hsRun -and $n[0] -gt $codeMax) { & $say 'inline' "a $($n[0])-line here-string program (cap $($codeMax): guard.inlineMaxLines)" 'Write, then run the file' 'Write <file>.ps1, then pwsh -NoProfile -File <file>' }
    }
    $body = [regex]::Replace([regex]::Replace($raw, '(?ms)<<-?\s*([''"]?)(\w+)\1([^\n]*)\n.*?^\s*\2\s*$', '<<doc$3'), '(?s)@([''"])\r?\n.*?\r?\n\1@', '""')
    $loopTxt = [regex]::Replace([regex]::Replace($body, '"(?:\\.|[^"\\])*"|''[^'']*''', '""'), '(?m)(^|\s)#[^\n]*', '')   # loop syntax only (crafty.ps1 bgWhy shape), comments and quoted text dropped
    if (-not $bg -and $loopTxt -match '(?is)(?<![-\w])(until|while)\b[^;{\n]*(;\s*do\b(?:(?!\bdone\b).)*?\bsleep\b|\{[^}]*?\bStart-Sleep\b)') { & $say 'monitor' 'a poll loop (while / until + sleep) in the foreground' (Get-KitBaseTool 'Monitor') 'Monitor command "until <check>; do sleep 5; done" timeout_ms 270000' }
    $sts = Split-KitShellStatements $body $tool; $segN = 0; $anyKit = $false   # already one array of statements: @() would nest it
    $kr = ([IO.Path]::GetFullPath("$script:KitRoot") -replace '\\', '/').TrimEnd('/') + '/'; $cwdB = if ($hook.cwd) { "$($hook.cwd)" } else { (Get-Location).Path }
    foreach ($st in $sts) {
      $pipe = @($(foreach ($c in $st) { $c -replace '^((do|then|else|elif|\{|\(|!)\s+)+', '' }) | Where-Object { $_ -and $_ -notmatch '^(do|done|then|fi|else|elif|esac|\{|\}|\(|\))$' })
      if (-not $pipe.Count) { continue }
      $parsed = @(foreach ($c in $pipe) {
          $w = @(Get-KitBashWords $c); $wi = 0
          while ($wi -lt $w.Count) { if ($w[$wi] -match '^\w+=|^(env|command|exec|nohup|time|sudo|&|\.|xargs)$') { $wi++ } elseif ($w[$wi] -match '^\$[\w:]+$' -and $wi + 1 -lt $w.Count -and $w[$wi + 1] -match '^[+-]?=$') { $wi += 2 } else { break } }   # $t = Get-Content ...: the command after the assignment
          $to = 0; if ($wi + 1 -lt $w.Count -and $w[$wi] -eq 'timeout' -and $w[$wi + 1] -notmatch '^/[tT]$') { $wi++; while ($wi -lt $w.Count -and $w[$wi] -match '^-') { if ($w[$wi] -match '^-(k|s)$') { $wi++ }; $wi++ }; if ($wi -lt $w.Count -and $w[$wi] -match '^(\d+(\.\d+)?)([smhd]?)$') { $to = [double]$Matches[1] * @{ '' = 1; s = 1; m = 60; h = 3600; d = 86400 }[$Matches[3]]; $wi++ } }   # GNU timeout wraps a command; Windows timeout /t waits
          $leaf = if ($wi -lt $w.Count) { ($w[$wi] -replace '^.*[\\/]', '').ToLower() -replace '\.(exe|cmd|bat)$', '' } else { '' }
          # a kit run: the script a program or interpreter starts is a kit file (never a kit file named as an argument: sed -i, cat); & $D: $D set to one
          $script0 = if ($leaf -match '^(pwsh|powershell|python[\d.]*|py|node)$') { @($w | Select-Object -Skip ($wi + 1) | Where-Object { $_ -notmatch '^-' -and $_ -notmatch ('^(utf8|By' + 'pass|RemoteSigned|Unrestricted)$') })[0] } elseif ($wi -lt $w.Count) { $w[$wi] }   # By + pass split: SBLOG
          if ("$script0" -match '^\$(\w+)$' -and $raw -match ('\$' + $Matches[1] + '\s*=\s*[''"]([^''"]*(skills|workflows)[\\/][^''"]*\.(ps1|py|mjs))[''"]')) { $script0 = $Matches[1] }
          # pwsh -Command "& '<kit>/x.ps1' <plain args>": the script it calls, only when nothing else runs in it (tidy-11: 91 timeout denies)
          if ($leaf -match '^(pwsh|powershell)$' -and "$script0" -match '^\s*&\s*([''"]?)([^''"\s;|&]+\.ps1)\1(\s+[^;|&`$()]*)?$') { $script0 = $Matches[2] }
          # cd <dir> && pwsh -File <rel kit script>: resolved from <dir>; a subshell's cd stays in it, popd goes back
          $cdArg = @($w | Select-Object -Skip ($wi + 1) | Where-Object { $_ -notmatch '^-' })[0]
          if ($leaf -match '^(cd|pushd|set-location|sl|push-location)$' -and $cdArg -and "$($st[0])" -notmatch '^\s*\(') { try { $cwdB = [IO.Path]::GetFullPath([IO.Path]::Combine($cwdB, ($cdArg -replace '^/([A-Za-z])(?=/|$)', '$1:'))) } catch { } }
          elseif ($leaf -match '^(popd|pop-location)$') { $cwdB = if ($hook.cwd) { "$($hook.cwd)" } else { (Get-Location).Path } }
          $kitRun = "$script0" -match $kitRx -and $(try { ([IO.Path]::GetFullPath([IO.Path]::Combine($cwdB, "$script0")) -replace '\\', '/').StartsWith($kr, [StringComparison]::OrdinalIgnoreCase) } catch { $false })
          if ($kitRun) { $anyKit = $true }
          [pscustomobject]@{ text = $c; words = $w; at = $wi; leaf = $leaf; args = @($w | Select-Object -Skip ($wi + 1)); timeout = $to; kit = $kitRun } })
      $segN += @($parsed | Where-Object { -not (Test-KitFreeStep $_) }).Count
      $head = $parsed[0]; $fed =@($parsed | Select-Object -Skip 1 | Where-Object { $_.leaf -notmatch $limit }).Count -gt 0   # piped into a program: its input
      $toFile = $pipe[-1] -match '(?<![\d&<>-])>>?\s*(?!&|/dev/null|\$null|nul\b)[^\s|&;]'
      $stText = $pipe -join ' | '; $stData = [regex]::Replace($stText, '"(?:\\.|[^"\\])*"|''[^'']*''', '""')
      $headN = if ($stText -match '\|\s*(?:head\s+(?:-n\s*)?-?|Select-Object\s+-First\s+)(\d+)') { [int]$Matches[1] } else { 0 }
      foreach ($p in $parsed) {
        if ($p.kit) { continue }
        $lf = $p.leaf; $av = @($p.args); $files = @($av | Where-Object { $_ -notmatch '^[-+]' -and $_ -notmatch '^\d+$' })
        # wait: a long sleep, a timeout wrapper, a poll loop, a followed log
        if (-not $bg) {
          $sec = if ($lf -eq 'sleep' -and $av -and $av[0] -match '^(\d+(\.\d+)?)([smhd]?)$') { [double]$Matches[1] * @{ '' = 1; s = 1; m = 60; h = 3600; d = 86400 }[$Matches[3]] }
                 elseif ($lf -match '^(start-sleep)$') { $ms = $p.text -match '-m(illi\w*)?\s+(\d+)'; if ($ms) { [double]$Matches[2] / 1000 } elseif ($p.text -match '(?:-s\w*\s+)?(\d+(\.\d+)?)\s*$') { [double]$Matches[1] } }
                 elseif ($lf -eq 'timeout' -and $p.text -match '/t\s+(\d+)') { [double]$Matches[1] }
          if ($sec -gt [int](Get-KitParam 'guard.sleepMaxSec')) { & $say 'monitor' "a $sec s sleep in the foreground (cap $(Get-KitParam 'guard.sleepMaxSec') s: guard.sleepMaxSec)" (Get-KitBaseTool 'Monitor') 'run_in_background, then Monitor with an until-loop and timeout_ms' }
          if ($p.timeout -gt [int](Get-KitParam 'guard.fgTimeoutMaxSec')) { & $say 'monitor' "timeout $($p.timeout) s in the foreground (cap $(Get-KitParam 'guard.fgTimeoutMaxSec') s: guard.fgTimeoutMaxSec)" (Get-KitBaseTool 'Monitor') 'run_in_background, then Monitor (timeout_ms <= 270000, re-armed)' }
          if (($lf -eq 'tail' -and @($av | Where-Object { $_ -cmatch '^-[a-zA-Z]*[fF]|^--follow' }).Count) -or ($lf -match '^(get-content|gc|cat|type)$' -and $p.text -match '\s-Wait\b')) { & $say 'monitor' 'a followed log in the foreground never ends' (Get-KitBaseTool 'Monitor') 'Monitor with tail -f <log> | grep --line-buffered <pattern>' }
        }
        if ($lf -match '^(kill|pkill|killall|taskkill|stop-process|spps)$' -and -not @($av | Where-Object { $_ -match '^-(0|l|L)$' }).Count) { & $say 'kill' "$lf stops a process from the shell" (Get-KitBaseTool 'TaskStop') 'TaskStop task_id <your background shell id>; a kit service: its kit verb (envy.ps1 down)' }   # arch-ok: matches agents' commands, runs none
        if (($lf -eq 'claude' -and @($av | Where-Object { $_ -match '^(-p|--print)$' }).Count) -or ($lf -eq 'codex' -and @($av | Where-Object { $_ -notmatch '^-' })[0] -in 'exec', 'e') -or ($lf -match '^(gemini|cursor-agent)$' -and @($av | Where-Object { $_ -match '^(-p|--prompt)$' }).Count) -or ($lf -eq 'opencode' -and @($av)[0] -eq 'run') -or ($lf -eq 'aider' -and @($av | Where-Object { $_ -match '^(-m|--message)' }).Count)) {
          & $say 'agent' "$lf runs another agent from the shell (no board, budget or report)" 'Agent' 'Agent subagent_type <crew type> prompt <brief>' }
        if ($lf -match '^(mysql|mariadb|mysqlsh)$') {
          $sq = for ($j = 0; $j -lt $av.Count; $j++) { if ($av[$j] -match '^(-e|--execute|--sql)$' -and $j + 1 -lt $av.Count) { $av[$j + 1] } elseif ($av[$j] -match '^(-e|--execute=|--sql=)(.+)$') { $Matches[2] } }
          if (@($sq | Where-Object { $_ -match '^\s*\(?\s*(select|show|describe|desc|explain|with)\b' }).Count) { & $say 'sql' "a $lf CLI read" (Get-KitBaseTool 'SQL') 'run_sql with project, env and the query (LIMIT <= guard.sqlMaxRows)' } }
        if ($lf -match '^(curl|wget|invoke-webrequest|iwr|invoke-restmethod|irm|http|https|lynx|w3m)$') {
          $url = @($av | Where-Object { $_ -match '^https?://' })[0]; $hostName = if ($url -match '^https?://([^/:?#]+)') { $Matches[1].ToLower() } else { '' }
          if ($url -match '^https?://([\w-]+\.)*(google|bing|duckduckgo|yahoo|yandex|baidu|startpage|brave|ecosia|qwant)\.[\w.]+/(search|html|\?|s\?|web)' -or $hostName -match '^(html\.|lite\.)?duckduckgo\.com$|^search\.') {
            & $say 'websearch' 'a search engine fetched with the shell' (Get-KitBaseTool 'WebSearch') 'WebSearch query <words>' }
          elseif ($url -and $hostName -notmatch '^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[?::1)|\.(local|internal|lan)$' -and $url -notmatch '/api(/|\?|$)|/v\d+(/|$)|\.json(\?|$)|/graphql|/rest/|/oauth|/token' -and -not $fed -and -not $toFile -and
            -not @($av | Where-Object { $_ -cmatch '^(-H|--header|-u|--user|-X|--request|-d|--data.*|-F|--form|--json|-o|-O|--output|--remote-name.*|-I|--head|-w|--write-out|-b|--cookie|--oauth2-bearer|-T|--upload-file|--post-data|--post-file|-Headers|-Method|-Body|-OutFile|-Credential|-Authentication|-Token|-WebSession|-InFile|-Form)(=.*)?$' }).Count) {
            & $say 'webfetch' "$lf GETs a web page" (Get-KitBaseTool 'WebFetch') "WebFetch url $url prompt <what you need>" } }
        # files: in-place edits, writes, reads, finds, searches
        $readIn = @([regex]::Matches($stText, '(?i)\b(Get-Content|gc|ReadAllText)\b[\s(]+(-\w+\s+)*[''"]?([^\s''")|,]+)') | ForEach-Object { $_.Groups[3].Value })
        $nb = @($files | Where-Object { $_ -match '\.ipynb$' }).Count -gt 0
        if (($lf -eq 'sed' -and @($av | Where-Object { $_ -cmatch '^(-[a-zA-Z]*i|--in-place)' }).Count) -or ($lf -match '^(perl|ruby)$' -and @($av | Where-Object { $_ -cmatch '^-[a-zA-Z]*i' }).Count) -or ($lf -match '^g?awk$' -and $p.text -match '-i\s+inplace\b') -or ($lf -match '^(set-content|sc|out-file)$' -and @($files | Where-Object { $_ -in $readIn }).Count)) {   # the file it reads, written back
          if ($nb) { & $say 'notebook' "$lf edits a notebook in place" (Get-KitBaseTool 'NotebookEdit') 'NotebookEdit notebook_path <file> cell_id <id> new_source <code>' } else { & $say 'edit' "$lf edits a file in place" 'Edit' 'Edit file_path <file> old_string <exact text> new_string <new text>' } }
        if ($stData -match '::WriteAll\w*\(' -and $stData -match '::ReadAll\w*\(') { & $say 'edit' 'ReadAllText + WriteAllText edits a file in place' 'Edit' 'Edit file_path <file> old_string <exact text> new_string <new text>' }
        if ($lf -match '^(echo|printf|write-output|set-content|sc|add-content|ac|out-file|tee)$' -and $stData -match $writeRx) {
          $lit = (@([regex]::Matches($stText, '"(?:\\.|[^"\\])*"|''[^'']*''') | ForEach-Object Value) -join "`n") -replace '\\n', "`n"; $n = & $size $lit
          if ($lit -and ($n[0] -gt $wMaxL -or $n[1] -gt $wMaxC)) { & $say 'write' "$lf writes $($n[0]) lines / $($n[1]) chars (cap $wMaxL / $wMaxC)" 'Write' 'Write file_path <file> content <the text>' } }
        $codeArg = for ($j = 0; $j -lt $av.Count; $j++) { if ($lf -match '^(python[\d.]*|py|node|deno|bun|perl|ruby|php|bash|sh|zsh|pwsh|powershell)$' -and $av[$j] -cmatch '^(-c|-e|--eval|-p|--print|-Command|-command|-r)$' -and $j + 1 -lt $av.Count) { $av[$j + 1]; break } }
        if ($codeArg -and ($n = & $size $codeArg)[0] -gt $codeMax) { & $say 'inline' "$lf runs $($n[0]) lines of inline code (cap $($codeMax): guard.inlineMaxLines)" 'Write, then run the file' "Write <crafty.ps1 dir file>, then $lf <file>" }
        if (-not [object]::ReferenceEquals($p, $head)) { continue }   # only a pipeline's own first command reads, finds or searches for you
        $lspHit = $lf -match '^(grep|egrep|rg|ag|ack|select-string|sls)$' -and ($p.text -match '--include=\S*\.(java|kt|ts|tsx|js|py|cs|go)|\s(-t|--type)[ =]?(java|kotlin|ts|js|py|cs|go)\b' -or @($files | Where-Object { $_ -match $codeExt }).Count) -and @($av | Where-Object { $_ -notmatch '^-' })[0] -match '^(\\b)?((class|interface|enum|def|function|func|fun|struct)\s+)?[A-Za-z_]\w{2,}(\\b|\\?\()?$'
        $lspUse = "$(Get-KitBaseTool 'LSP') goToDefinition / findReferences"; $lspEg = 'LSP operation goToDefinition filePath <file> line <n> character <n>'
        if ($lf -match '^(find|get-childitem|gci|dir|ls)$' -and $stData -match '-exec(dir)?\s+(e|f)?grep\b|\|\s*(xargs\s+(-\S+\s+)*)?(e|f)?grep\b|\|\s*(Select-String|sls)\b') { & $say 'grep' "$lf + grep searches file contents" 'Grep' 'Grep pattern <regex> path <dir> glob "*.java" output_mode content'; continue }
        if ($toFile -or $fed) { if ($lspHit) { & $say 'lsp' "$lf searches code for a symbol" $lspUse $lspEg }; continue }
        $media = @($files | Where-Object { $_ -match '\.(png|jpe?g|gif|webp|bmp|pdf)$' }).Count -gt 0
        if ($files -and ($lf -match '^(cat|head|tail|less|more|nl|get-content|gc)$' -or (-not $bash -and $lf -eq 'type') -or ($lf -eq 'sed' -and @($av | Where-Object { $_ -cmatch '^-[a-zA-Z]*n' }).Count -and -not @($av | Where-Object { $_ -cmatch '^(-[a-zA-Z]*i|--in-place)' }).Count) -or ($media -and $lf -match '^(xxd|od|hexdump|base64|strings|pdftotext|pdfinfo|exiftool|identify)$'))) {
          & $say 'read' "$lf reads a file$(if ($media) { ' (image / PDF)' })" 'Read' $(if ($media) { "Read file_path $($files[0])$(if ($files[0] -match '\.pdf$') { ' pages 1-5' })" } else { Format-KitBaseCall 'read' $p $cwdB $headN }) }
        $quiet = @($av | Where-Object { $_ -cmatch '^(-[a-zA-Z]*q|--quiet)$' }).Count -gt 0   # a condition (if grep -q ...): the shell needs its exit code
        $searches = $lf -match '^(rg|ag|ack)$' -or ($lf -match '^(grep|egrep|fgrep|findstr|select-string|sls)$' -and ($files.Count -ge 2 -or @($av | Where-Object { $_ -cmatch '^-[a-zA-Z]*[rR]|^--recursive$|^-Path$|^/[sS]$' }).Count))
        if ($searches -and -not $quiet) {
          & $say 'grep' "$lf searches file contents$(if ($lspHit) { " (a symbol: $lspUse)" })" 'Grep' (Format-KitBaseCall 'grep' $p $cwdB $headN); continue }
        if ($lspHit) { & $say 'lsp' "$lf searches code for a symbol" $lspUse $lspEg }
        if (($lf -eq 'find' -and @($av | Where-Object { $_ -match '^-(i?name|i?path|i?regex|iwholename|wholename)$' }).Count -and -not @($av | Where-Object { $_ -match '^-(exec|execdir|ok|delete)$' }).Count) -or $lf -match '^(fd|fdfind|locate)$' -or
            ($lf -eq 'ls' -and $bash -and @($av | Where-Object { $_ -match '[*?]' -or $_ -cmatch '^-[a-zA-Z]*R|^--recursive' }).Count) -or ($lf -eq 'dir' -and $p.text -match '\s/s\b') -or
            ($lf -match '^(get-childitem|gci|ls|dir)$' -and -not $bash -and $p.text -match '\s-(Recurse|r|Filter|Include)\b|[*?]')) {
          & $say 'glob' "$lf finds files" 'Glob' (Format-KitBaseCall 'glob' $p $cwdB 0) }
      }
    }
    # how long and how chained: one short call per step (owner 2026-12-01: 38 of 53 commands over 7,000 chars failed)
    $tMax = [int](Get-KitParam 'guard.fgTimeoutMaxSec')
    if (-not $bg -and $null -ne $ti.timeout -and [double]$ti.timeout -gt $tMax * 1000 -and -not $anyKit) { & $say 'timeout' "a $([math]::Round([double]$ti.timeout / 1000)) s foreground timeout (cap $tMax s: guard.fgTimeoutMaxSec)" "run_in_background + $(Get-KitBaseTool 'Monitor')" "the same $tool call with run_in_background true and no timeout, then wait for its exit notice (or Monitor timeout_ms 270000, re-armed); a kit wait (decide wait, envy.ps1 wait) returns within 270 s: rerun it with no timeout" }
    $segMax = [int](Get-KitParam 'guard.chainMaxSegments'); $cMax = [int](Get-KitParam 'guard.cmdMaxChars')
    if ($segMax -and $segN -gt $segMax) { & $say 'chain' "$segN commands that change something in one call (cap $($segMax): guard.chainMaxSegments; ls, cd, echo, git log / status / show / diff, grep / sort / uniq / wc / cut on output are free)" 'separate tool calls' 'one call per step' }
    if ($cMax -and $raw.Length -gt $cMax -and -not $anyKit) { & $say 'chain' "a $($raw.Length)-char command (cap $($cMax): guard.cmdMaxChars)" 'separate tool calls, file content via Write' 'one call per step; code over 8 lines: Write a file, run it' }
    if ($hit.deny) { return $hit.deny }
    if ($notes.Count) { return @{ note = ($notes -join "`n") } }
  } }
