<#
dash-live.ps1 (core): the dashboard's files and live refresh (owner 2026-12-03, disk writes; docs/reference/dashboard.md "Live"),
dot-sourced by bossy.ps1 (skills/bossy/adapters/): the cheap collectors both entry points share (Get-KitDashLive), the local
server's Runs refresh (Update-KitDashSections; bossy.ps1 supervise -Collect -Sections runs), each section's data file written only
when its bytes changed (Write-KitDashFiles, ConvertTo-KitSecPack), the shell's boot (Get-KitDashBootJs), the page's poll and
in-place swap (Get-KitLiveJs) and the inlined page from the files (Read-KitDashPage: tests, checks).
Usage: dot-sourced by bossy.ps1 (adapters/*.ps1), not run on its own.
Exit codes: none (functions only).
Sections: L12 collect · L29 json · L60 files · L101 rows · L120 live
#>
#Requires -Version 7
# ---- collect: one code path for the sweep and the server's refresh
# the cheap collectors (owner 2026-12-03, one code path): the sweep's report and the server's refresh both read the live board rows
# and the usage pass result (the Runs section) through this
function Get-KitDashLive { [pscustomobject]@{ boardLive = @(Get-KitBoardLive | Select-Object agent, type, run, area, transcript, joined, beat, spend); usage = (Select-KitUsageSince (Read-KitUsageResult) (Get-KitStatsCutoff)) } }
# supervise -Collect (owner 2026-12-03): the server's gather; exit 3 = skipped (memory pressure, or the sections' own skip); $script:KitCollectDone = done here (its lines are the output)
function Invoke-KitCollectGate([string]$Sections) {
  if ($env:KIT_COLLECT_PRESSURE -eq '1' -or (Get-GateAvailGB (Get-SysMem)) -lt (Get-KitKeepFreeGB)) { 'SKIP: memory pressure (under the gate floor)'; exit 3 }
  if (-not $Sections) { return }
  $us = Update-KitDashSections @(Split-KitList $Sections); $us; $script:KitCollectDone = $true; if ("$us" -like 'SKIP*') { exit 3 } }
# the server's cheap refresh (bossy.ps1 supervise -Collect -Sections runs): the last sweep's data with Get-KitDashLive's values, those
# sections rendered as the sweep renders them, a file written only when it changed; nothing else runs (no flags, no actions)
function Update-KitDashSections([string[]]$Names = @('runs'), [datetime]$Now = (Get-Date)) {
  $pj = [IO.Path]::ChangeExtension((Get-KitPath supervise-report -Create), '.json')
  $j = try { Read-KitText $pj | ConvertFrom-Json } catch { $null }; if (-not $j) { return 'SKIP: no sweep data yet (bossy.ps1 supervise writes it)' }
  $dl = Get-KitDashLive; $j.boardLive = $dl.boardLive; $j.stats | Add-Member -Force NoteProperty usage $dl.usage; $j.at = Get-KitStamp stored $Now   # in memory: the json stays the sweep's
  $r = Write-KitDashFiles $j (Split-Path $pj) -Only $Names; "sections $($Names -join ','): $($r.files) file(s), $($r.bytes) bytes written"
}
# ---- json: the sweep's data; its rolling parts in jsonl files
# owner 2026-12-03, disk writes: history, stats.live and the closed flag hours (0.7 of the 1.1 MB json) grow by a line a sweep or an
# hour; each lives in supervise-<name>.jsonl (oldest first), new lines appended, rewritten once it holds as many dropped lines as kept
function Get-KitDashRollPaths { $rd = Split-Path (Get-KitPath supervise-report); foreach ($n in 'history', 'live', 'flaghours') { Join-Path $rd "supervise-$n.jsonl" } }
function Read-KitDashRoll([string]$Dir, [string]$Name) { @(foreach ($l in @(Get-Content -LiteralPath (Join-Path $Dir "supervise-$Name.jsonl") -ErrorAction SilentlyContinue)) { if ($l) { try { $l | ConvertFrom-Json } catch { } } }) }
# Items: the list as it is now, oldest first; m = the file's longest tail that starts Items (both parsed: one JSON form); the rest appended
function Write-KitDashRoll([string]$Dir, [string]$Name, $Items) {
  $f = Join-Path $Dir "supervise-$Name.jsonl"; $js = { param($x) $x | ConvertTo-Json -Depth 8 -Compress }
  $hv = @(Read-KitDashRoll $Dir $Name | ForEach-Object { & $js $_ }); $wv = @($Items | Where-Object { $_ } | ForEach-Object { & $js $_ }); $m = 0
  for ($i = 0; $i -lt $hv.Count -and $wv.Count; $i++) { $n = $hv.Count - $i; if ($n -gt $wv.Count -or $hv[$i] -cne $wv[0]) { continue }
    $ok = $true; for ($q = 1; $q -lt $n; $q++) { if ($hv[$i + $q] -cne $wv[$q]) { $ok = $false; break } }; if ($ok) { $m = $n; break } }
  $gone = $hv.Count - $m; if ($gone -and (-not $m -or $gone -ge $wv.Count)) { Write-KitAtomic $f (-join @($wv | ForEach-Object { "$_`n" })); return }
  if ($wv.Count -gt $m) { [IO.File]::AppendAllText($f, -join @($wv[$m..($wv.Count - 1)] | ForEach-Object { "$_`n" })) }
}
# the json with its rolls merged back (a roll file missing: the json's own list, an older json); none or unreadable: $null
function Read-KitDashJson([string]$Path) {
  $j = try { Read-KitText $Path | ConvertFrom-Json } catch { $null }; if (-not $j) { return }; $dir = Split-Path $Path
  if (Test-Path -LiteralPath (Join-Path $dir 'supervise-history.jsonl')) { $h = @(Read-KitDashRoll $dir history); [array]::Reverse($h); $j | Add-Member -Force NoteProperty history $h }
  foreach ($rp in @(@('live', 'live'), @('flaghours', 'flagHours'))) { if ($j.stats -and (Test-Path -LiteralPath (Join-Path $dir "supervise-$($rp[0]).jsonl"))) {   # the json keeps the open item (the last sample, this hour)
      $ro = @(Read-KitDashRoll $dir $rp[0]); $op = @(Get-KitMember $j.stats $rp[1] | Where-Object { $_ })
      if ($ro.Count -and $op.Count -and ($ro[-1] | ConvertTo-Json -Depth 8 -Compress) -ceq ($op[0] | ConvertTo-Json -Depth 8 -Compress)) { $op = @() }   # a crash between roll and json: once
      $j.stats | Add-Member -Force NoteProperty $rp[1] @($ro + $op) } }
  $j
}
# compact, no copy of usage.result.json (0.7 MB) or the settings rows; the rolls written first: the json keeps the open flag hour
function Write-KitDashJson([string]$Path, $j) {
  $dir = Split-Path $Path; $st = $j.stats; $fh = @($st.flagHours | Where-Object { $_ }); $hs = @($j.history | Where-Object { $_ }); [array]::Reverse($hs)
  $lv = @($st.live | Where-Object { $_ }); Write-KitDashRoll $dir history $hs; Write-KitDashRoll $dir live @($lv | Select-Object -SkipLast 1); Write-KitDashRoll $dir flaghours @($fh | Select-Object -SkipLast 1)
  $sj = [ordered]@{}; foreach ($sk in $st.Keys) { if ($sk -notin 'usage', 'setx', 'live', 'flagHours') { $sj[$sk] = $st[$sk] } }; $sj.live = @($lv | Select-Object -Last 1); $sj.flagHours = @($fh | Select-Object -Last 1); $sj.usageFile = (Get-KitPath usage-cache) -replace '\.json$', '.result.json'
  $jw = $j | Select-Object * -ExcludeProperty history, stats; $jw | Add-Member NoteProperty stats $sj; Write-KitAtomic $Path ($jw | ConvertTo-Json -Depth 9 -Compress)
}
# ---- files: a section's data file and the shell, written on change
# the shell's boot: the layout with each section (a missing one says so), tooltips back from the section's map, the title
function Get-KitDashBootJs([string]$Layout) {
  "(function(){var L=$(($Layout | ConvertTo-Json -Compress) -replace '<', ('\' + 'u003c')),S=window.KC_SEC;function ex(s){var t=s[1];return s[0].replace(/ data-ti=(\d+)/g,function(m,i){return "" title='""+t[+i]+""'""}).replace(/\uE000(\d+)\uE001/g,function(m,n){return new Array(+n+1).join('<i></i>')})}" +
  "document.write(L.replace(/<!--kc:(\w+)-->/g,function(m,n){return S[n]?ex(S[n]):""<p class='m kc-miss'>""+n+"": no data yet (the next sweep writes it)</p>""}));var k=document.getElementById('kc-title');if(k)document.title=k.textContent})()"
}
# a section's file body (owner 2026-12-03, page size): tooltips into one map (title='x' -> data-ti=<n>, map[n] = x, still HtmlEncoded)
# and a run of idle heat cells (<i></i> x n) -> U+E000 n U+E001; the boot (Get-KitDashBootJs) restores both
function ConvertTo-KitSecPack([string]$Html) {
  $ix = @{}; $tl = [Collections.Generic.List[string]]::new()
  $h = [regex]::Replace($Html, " title='([^']{24,})'", { param($m) $v = $m.Groups[1].Value; if (-not $ix.ContainsKey($v)) { $ix[$v] = $tl.Count; $tl.Add($v) }; " data-ti=$($ix[$v])" })
  $h = [regex]::Replace($h, '(?:<i></i>){2,}', { param($m) "$([char]0xE000)$($m.Length / 7)$([char]0xE001)" })
  [pscustomobject]@{ h = $h; t = @($tl) }
}
# the shell: what the local server serves at / (kitbag_serve.py SHELL)
function Get-KitDashShell { Join-Path (Split-Path (Get-KitPath supervise-report -Create)) 'supervise-data/index.html' }
# the page's files (owner 2026-12-03, disk writes): a section's file and the shell are written only when their bytes changed; returns
# @{ files; bytes } written; -Only: those sections (the server's cheap refresh); run pages as before
function Write-KitDashFiles($j, [string]$Dir, [string[]]$Only = @()) {
  $pages = @{}; $pt = Format-KitSuperviseHtml $j $pages -Parts -Only $Only; $n = 0; $b = 0L
  $dd = Join-Path $Dir 'supervise-data'; $null = New-Item -ItemType Directory -Force $dd
  $put = { param([string]$f, [string]$txt) $by = [Text.Encoding]::UTF8.GetBytes($txt); $old = if ([IO.File]::Exists($f)) { [IO.File]::ReadAllBytes($f) }
    if ($old -and $old.Length -eq $by.Length -and [Convert]::ToBase64String($old) -ceq [Convert]::ToBase64String($by)) { return }; Write-KitAtomic $f $txt; $script:KitDashW.n++; $script:KitDashW.b += $by.Length }
  $script:KitDashW = @{ n = 0; b = 0L }
  foreach ($sk in $pt.secs.Keys) { $tm = ConvertTo-KitSecPack (ConvertTo-KitLaneText $pt.secs[$sk]); & $put (Join-Path $dd "$sk.js") "kcSec($($sk | ConvertTo-Json -Compress),$($tm.h | ConvertTo-Json -Compress),$(ConvertTo-Json @($tm.t) -Compress))" }
  if (-not $Only.Count) { & $put (Join-Path $dd 'index.html') (ConvertTo-KitLaneText $pt.shell); Remove-Item -LiteralPath (Join-Path $Dir 'supervise-report.html') -Force -ErrorAction SilentlyContinue   # the old file page (owner 2026-12-03: served only)
    Get-ChildItem -LiteralPath $dd -Filter '*.js' -File -ErrorAction SilentlyContinue | Where-Object { $_.BaseName -notin $pt.names } | Remove-Item -Force -ErrorAction SilentlyContinue }   # a section the shell no longer loads
  $rpd = Join-Path $Dir 'supervise-runs'; $null = New-Item -ItemType Directory -Force $rpd   # a run's step table, linked from its row
  foreach ($rk in @($pages.Keys)) { & $put (Join-Path $rpd "$rk.html") (ConvertTo-KitLaneText $pages[$rk]) }   # an ended run's page: written once
  if (-not $Only.Count) { Get-ChildItem -LiteralPath $rpd -Filter '*.html' -File -ErrorAction SilentlyContinue | Where-Object { -not $pages.ContainsKey($_.BaseName) } | Remove-Item -Force -ErrorAction SilentlyContinue }   # runs no longer shown
  [pscustomobject]@{ files = $script:KitDashW.n; bytes = $script:KitDashW.b; dir = $dd }
}
# the page as one string from its files (the shell's layout with each section's file unpacked): tests and checks read what a browser shows
function Read-KitDashPage([string]$Html = (Get-KitDashShell)) {
  $sh = Get-Content -LiteralPath $Html -Raw; $dd = Split-Path $Html; $sec = @{}
  foreach ($f in @(Get-ChildItem -LiteralPath $dd -Filter '*.js' -File -ErrorAction SilentlyContinue)) { $m = [regex]::Match((Get-Content -LiteralPath $f.FullName -Raw), '^kcSec\(("(?:[^"\\]|\\.)*"),("(?:[^"\\]|\\.)*"),(\[.*\])\)$', 'Singleline')
    if ($m.Success) { $t = @($m.Groups[3].Value | ConvertFrom-Json); $h = [regex]::Replace(($m.Groups[2].Value | ConvertFrom-Json), ' data-ti=(\d+)', { param($x) " title='$($t[[int]$x.Groups[1].Value])'" })
      $sec[($m.Groups[1].Value | ConvertFrom-Json)] = [regex]::Replace($h, "$([char]0xE000)(\d+)$([char]0xE001)", { param($x) '<i></i>' * [int]$x.Groups[1].Value }) } }
  $lay = [regex]::Match($sh, 'var L=("(?:[^"\\]|\\.)*")').Groups[1].Value | ConvertFrom-Json
  $sh -replace '(?s)<noscript>This page.*?var k=document.getElementById\(''kc-title''\);if\(k\)document.title=k.textContent\}\)\(\)</script>', ([regex]::Replace($lay, '<!--kc:(\w+)-->', { param($x) "$($sec[$x.Groups[1].Value])" }) -replace '\$', '$$$$')
}
# ---- rows: ended runs' rendered rows and step tables, kept between renders
# owner 2026-12-03, rule-minimal-disk (was a 3.2 MB rewrite a sweep): <cache>/runs-rows.jsonl, one {k, h} line per block (k = SHA-256 of
# what it is drawn from and the code that draws it), new ones appended; a render of Runs that left as many unused lines as used ones
# rewrites it with the used ones. Never a running run's (its html changes every refresh). Concurrent writers: a lost line is a miss.
function Open-KitDashRowCache {
  $f = Join-Path (Get-KitPath cache -Create) 'runs-rows.jsonl'; $c = @{ f = $f; h = @{}; n = 0; used = @{}; add = [Collections.Generic.List[string]]::new() }
  Remove-Item -LiteralPath ([IO.Path]::ChangeExtension($f, '.json')) -Force -ErrorAction SilentlyContinue   # the old whole-file cache
  foreach ($l in @(if ([IO.File]::Exists($f)) { [IO.File]::ReadAllLines($f) })) { if (-not $l) { continue }; $c.n++; try { $o = ConvertFrom-Json $l; $c.h["$($o.k)"] = "$($o.h)" } catch { } }
  $c }
function Get-KitDashRowKey([string]$Text) { Get-KitHash $Text }
# $null: not kept, render it and Add-KitDashRow
function Get-KitDashRow($C, [string]$Text) { $k = Get-KitDashRowKey $Text; $C.used[$k] = 1; $C.h[$k] }
function Add-KitDashRow($C, [string]$Text, [string]$Html) { $k = Get-KitDashRowKey $Text; $C.used[$k] = 1; $C.h[$k] = $Html; $C.add.Add((ConvertTo-Json -Compress -InputObject ([ordered]@{ k = $k; h = $Html }))); $Html }
# -Full: Runs was rendered (every kept block it shows was asked for), so unused lines may go
function Save-KitDashRowCache($C, [switch]$Full) {
  $live = @($C.used.Keys | Where-Object { $C.h.ContainsKey($_) }); $gone = $C.n + $C.add.Count - $live.Count
  if ($Full -and $gone -gt 0 -and $gone -ge $live.Count) { Write-KitAtomic $C.f (-join @($live | ForEach-Object { (ConvertTo-Json -Compress -InputObject ([ordered]@{ k = $_; h = $C.h[$_] })) + "`n" })); return }
  if ($C.add.Count) { [IO.File]::AppendAllText($C.f, -join @($C.add | ForEach-Object { "$_`n" })) }
}
# ---- live: the served page's poll and in-place swap
# live page (owner 2026-12-03; docs/reference/dashboard.md "Live"): one /api/live poll at a time while visible; a section file
# newer than the page's load swaps in place (its unchanged files: 304); each section's .asof = when the server last gathered it
# (before the first poll: the sweep); server down: the last data stays, polls back off (x2, max x10) and live returns by itself.
# owner 2026-12-04: the header (updated, next) follows /api/live's sweep (the newest report) even when a swap waits; the chip says
# live only when a poll answered within 3 beats of the page AND the newest report is under 2 x heartbeat old, else stale + why;
# a poll or swap fetch times out (a hung one left busy=1: no poll ever again, the old chip stayed live)
function Get-KitLiveJs { @'
(function(){var d=document,c=d.getElementById('lvs'),a=d.getElementById('age');if(!c||!a)return;var t0=window.KC_T0||Date.now(),rs=Math.max(5,+c.dataset.rs||30)*1e3,c0=c.textContent,tm,busy=0,gone=0,fails=0,ok=Date.now(),sw=0,pend=0,at0=a.dataset.at,nx=d.getElementById('nx');
function kcT(s){var t=new Date(s);return ('0'+t.getHours()).slice(-2)+':'+('0'+t.getMinutes()).slice(-2)}
function kcHm(s){return isNaN(new Date(s))?'':'as of '+kcT(s)}
function kcState(n,ok,at,hb,rs){return n-ok>3*rs+1e4?'the dashboard server did not answer since '+kcT(ok):n-new Date(at)>2*hb*6e4?'server up, last data '+kcT(at)+' (older than 2 x '+hb+' min heartbeat)':''}
function kcChip(){if(fails)return;var w=kcState(Date.now(),ok,sw&&sw.at?sw.at:at0,sw?sw.hb:+a.dataset.next||15,rs);c.textContent=w?'stale':pend?'new data':'live';c.className=w||pend?'chip warn':'chip ok';
 c.title=w?'stale: '+w:pend?'newer data is ready: auto-refresh is off or a field is being edited; reload to show it':'live: a section refreshes in place when the local server gathers new data for it'}
function kcHead(s){if(!s||!s.at)return;a.dataset.at=s.at;if(s.nextMin)a.dataset.next=s.nextMin;var dn=s.osNext?(new Date(s.osNext)-new Date(s.at))/6e4:s.nextMin;if(nx&&dn){nx.dataset.dn=dn;nx.dataset.due=kcT(new Date(s.at).getTime()+dn*6e4)}if(window.kcU)kcU()}
function kcAsOf(ck,at){[].forEach.call(d.querySelectorAll('details.sec>summary>.asof'),function(s){var n=s.parentNode.parentNode.id.slice(4);s.textContent=kcHm(ck&&(ck[n]||n=='internals'&&ck.trends)||at)})}
function kcNewer(sec,t0){for(var n in sec)if(sec[n]&&sec[n][0]/1e6>t0)return n;return ''}
kcAsOf(null,at0);setInterval(kcChip,1e4);
function kcBusy(){return !window.kcAr||!kcAr()||!!d.querySelector('dialog[open],tr.ed')||!!(d.activeElement&&d.activeElement.matches('input,textarea,select'))}
function kcDraw(j){sw=j.sweep||0;ok=Date.now();kcHead(sw);var nw=kcNewer(j.sections||{},t0);pend=!!nw;if(!nw)kcAsOf(j.checked,at0);kcChip();
 if(nw&&!kcBusy())return kcSwap()}
function kcSig(){return window.AbortSignal&&AbortSignal.timeout?AbortSignal.timeout(rs):null}
function kcSwap(){return fetch('/',{cache:'no-store',signal:kcSig()}).then(function(r){if(!r.ok)throw 0;return r.text()}).then(function(h){if(kcBusy())return;
  if(window.kcTipOff)kcTipOff();kcKeep();gone=1;for(var i=setTimeout(function(){},0);i>0;i--){clearTimeout(i);clearInterval(i)}d.open();d.write(h);d.close()})}
function kcDown(){c.textContent=c0;c.className='chip';c.title='the last data: the dashboard server is down (the kit starts it again)'}
function kcWait(rs,fails){return rs*Math.min(10,Math.pow(2,fails))}
function kcPoll(){clearTimeout(tm);if(gone||d.hidden||busy)return;busy=1;fetch('/api/live',{cache:'no-store',signal:kcSig()}).then(function(r){if(!r.ok)throw 0;return r.json()}).then(function(j){fails=0;return kcDraw(j)}).catch(function(){if(!gone){fails++;kcDown()}}).finally(function(){busy=0;if(!gone&&!d.hidden)tm=setTimeout(kcPoll,kcWait(rs,fails))})}
d.addEventListener('visibilitychange',function(){if(d.hidden)clearTimeout(tm);else kcPoll()});kcPoll()})();
'@ }
