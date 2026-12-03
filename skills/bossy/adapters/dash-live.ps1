<#
dash-live.ps1 (core): the dashboard's files and live refresh (owner 2026-12-03, disk writes; docs/reference/dashboard.md "Live"),
dot-sourced by bossy.ps1 (skills/bossy/adapters/): the cheap collectors both entry points share (Get-KitDashLive), the local
server's Runs refresh (Update-KitDashSections; bossy.ps1 supervise -Collect -Sections runs), each section's data file written only
when its bytes changed (Write-KitDashFiles, ConvertTo-KitSecPack), the shell's boot (Get-KitDashBootJs), the page's poll and
in-place swap (Get-KitLiveJs) and the inlined page from the files (Read-KitDashPage: tests, checks).
Usage: dot-sourced by bossy.ps1 (adapters/*.ps1), not run on its own.
Exit codes: none (functions only).
Sections: L12 collect · L24 files · L62 live
#>
#Requires -Version 7
# ---- collect: one code path for the sweep and the server's refresh
# the cheap collectors (owner 2026-12-03, one code path): the sweep's report and the server's refresh both read the live board rows
# and the usage pass result (the Runs section) through this
function Get-KitDashLive { [pscustomobject]@{ boardLive = @(Get-KitBoardLive | Select-Object agent, type, run, area, transcript, joined, beat, spend); usage = (Select-KitUsageSince (Read-KitUsageResult) (Get-KitStatsCutoff)) } }
# the server's cheap refresh (bossy.ps1 supervise -Collect -Sections runs): the last sweep's data with Get-KitDashLive's values, those
# sections rendered as the sweep renders them, a file written only when it changed; nothing else runs (no flags, no actions)
function Update-KitDashSections([string[]]$Names = @('runs'), [datetime]$Now = (Get-Date)) {
  $pj = [IO.Path]::ChangeExtension((Get-KitPath supervise-report -Create), '.json')
  $j = try { Read-KitText $pj | ConvertFrom-Json } catch { $null }; if (-not $j) { return 'SKIP: no sweep data yet (bossy.ps1 supervise writes it)' }
  $dl = Get-KitDashLive; $j.boardLive = $dl.boardLive; $j.stats | Add-Member -Force NoteProperty usage $dl.usage; $j.at = Get-KitStamp stored $Now   # in memory: the json stays the sweep's
  $r = Write-KitDashFiles $j (Split-Path $pj) -Only $Names; "sections $($Names -join ','): $($r.files) file(s), $($r.bytes) bytes written"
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
# the page's files (owner 2026-12-03, disk writes): a section's file and the shell are written only when their bytes changed; returns
# @{ files; bytes } written; -Only: those sections (the server's cheap refresh); run pages as before
function Write-KitDashFiles($j, [string]$Dir, [string[]]$Only = @()) {
  $pages = @{}; $pt = Format-KitSuperviseHtml $j $pages -Parts -Only $Only; $n = 0; $b = 0L
  $dd = Join-Path $Dir 'supervise-data'; $null = New-Item -ItemType Directory -Force $dd
  $put = { param([string]$f, [string]$txt) $by = [Text.Encoding]::UTF8.GetBytes($txt); $old = if ([IO.File]::Exists($f)) { [IO.File]::ReadAllBytes($f) }
    if ($old -and $old.Length -eq $by.Length -and [Convert]::ToBase64String($old) -ceq [Convert]::ToBase64String($by)) { return }; Write-KitAtomic $f $txt; $script:KitDashW.n++; $script:KitDashW.b += $by.Length }
  $script:KitDashW = @{ n = 0; b = 0L }
  foreach ($sk in $pt.secs.Keys) { $tm = ConvertTo-KitSecPack (ConvertTo-KitLaneText $pt.secs[$sk]); & $put (Join-Path $dd "$sk.js") "kcSec($($sk | ConvertTo-Json -Compress),$($tm.h | ConvertTo-Json -Compress),$(ConvertTo-Json @($tm.t) -Compress))" }
  if (-not $Only.Count) { & $put (Join-Path $Dir 'supervise-report.html') (ConvertTo-KitLaneText $pt.shell) }
  $rpd = Join-Path $Dir 'supervise-runs'; $null = New-Item -ItemType Directory -Force $rpd   # a run's step table, linked from its row
  foreach ($rk in @($pages.Keys)) { & $put (Join-Path $rpd "$rk.html") (ConvertTo-KitLaneText $pages[$rk]) }   # an ended run's page: written once
  if (-not $Only.Count) { Get-ChildItem -LiteralPath $rpd -Filter '*.html' -File -ErrorAction SilentlyContinue | Where-Object { -not $pages.ContainsKey($_.BaseName) } | Remove-Item -Force -ErrorAction SilentlyContinue }   # runs no longer shown
  [pscustomobject]@{ files = $script:KitDashW.n; bytes = $script:KitDashW.b; dir = $dd }
}
# the page as one string from its files (the shell's layout with each section's file unpacked): tests and checks read what a browser shows
function Read-KitDashPage([string]$Html) {
  $sh = Get-Content -LiteralPath $Html -Raw; $dd = Join-Path (Split-Path $Html) 'supervise-data'; $sec = @{}
  foreach ($f in @(Get-ChildItem -LiteralPath $dd -Filter '*.js' -File -ErrorAction SilentlyContinue)) { $m = [regex]::Match((Get-Content -LiteralPath $f.FullName -Raw), '^kcSec\(("(?:[^"\\]|\\.)*"),("(?:[^"\\]|\\.)*"),(\[.*\])\)$', 'Singleline')
    if ($m.Success) { $t = @($m.Groups[3].Value | ConvertFrom-Json); $h = [regex]::Replace(($m.Groups[2].Value | ConvertFrom-Json), ' data-ti=(\d+)', { param($x) " title='$($t[[int]$x.Groups[1].Value])'" })
      $sec[($m.Groups[1].Value | ConvertFrom-Json)] = [regex]::Replace($h, "$([char]0xE000)(\d+)$([char]0xE001)", { param($x) '<i></i>' * [int]$x.Groups[1].Value }) } }
  $lay = [regex]::Match($sh, 'var L=("(?:[^"\\]|\\.)*")').Groups[1].Value | ConvertFrom-Json
  $sh -replace '(?s)<noscript>.*?var k=document.getElementById\(''kc-title''\);if\(k\)document.title=k.textContent\}\)\(\)</script>', ([regex]::Replace($lay, '<!--kc:(\w+)-->', { param($x) "$($sec[$x.Groups[1].Value])" }) -replace '\$', '$$$$')
}
# ---- live: the served page's poll and in-place swap
# live page (owner 2026-12-03; docs/reference/dashboard.md "Live"): served only; one /api/live poll at a time while visible; a
# newer sweep swaps in place; a sweep past 2x NEXT asks POST /api/sweep (once per NEXT); server down: the
# last sweep stays, polls back off (x2, max x10) and live returns by itself
function Get-KitLiveJs { @'
(function(){var d=document,c=d.getElementById('lvs'),a=d.getElementById('age');if(!c||!a||!/^https?:/.test(location.protocol))return;var rs=Math.max(5,+c.dataset.rs||30)*1e3,nx=+a.dataset.next||15,pa=new Date(a.dataset.at),c0=c.textContent,tm,busy=0,ask=0,last=0,gone=0,fails=0,tries={};
function kcStale(age,nx,last,now){return age!=null&&age>120*nx&&now-last>6e4*nx}
function kcBusy(){return !window.kcAr||!kcAr()||!!d.querySelector('dialog[open],tr.ed')||!!(d.activeElement&&d.activeElement.matches('input,textarea,select'))}
function kcDraw(j){c.textContent='live';c.className='chip ok';c.title='live: every section refreshes in place on each new sweep (last '+(j.sweep&&j.sweep.at?new Date(j.sweep.at).toLocaleTimeString():'none')+')';
 var sw=j.sweep||{};if(sw.at&&new Date(sw.at)-pa>1e3&&!kcBusy()&&Date.now()-(tries[sw.at]=tries[sw.at]||Date.now())<6e4*nx)return kcSwap();   // the page lands after its .json: retried for one NEXT, busy polls not counted
 if(!ask&&kcStale(sw.age,nx,last,Date.now())){last=Date.now();ask=1;fetch('/api/sweep',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).catch(function(){}).finally(function(){ask=0;kcPoll()})}}
function kcSwap(){return fetch('/',{cache:'no-store'}).then(function(r){if(!r.ok)throw 0;return r.text()}).then(function(h){var m=/id=age[^>]*data-at='([^']+)'/.exec(h);if(!m||new Date(m[1])-pa<=1e3||kcBusy())return;
  if(window.kcTipOff)kcTipOff();kcKeep();gone=1;for(var i=setTimeout(function(){},0);i>0;i--){clearTimeout(i);clearInterval(i)}d.open();d.write(h);d.close()})}
function kcDown(){c.textContent=c0;c.className='chip';c.title='the last sweep: the local server is down (health and the OS timer start it)'}
function kcWait(rs,fails){return rs*Math.min(10,Math.pow(2,fails))}
function kcPoll(){clearTimeout(tm);if(gone||d.hidden||busy)return;busy=1;fetch('/api/live',{cache:'no-store'}).then(function(r){if(!r.ok)throw 0;return r.json()}).then(function(j){fails=0;return kcDraw(j)}).catch(function(){if(!gone){fails++;kcDown()}}).finally(function(){busy=0;if(!gone&&!d.hidden)tm=setTimeout(kcPoll,kcWait(rs,fails))})}
d.addEventListener('visibilitychange',function(){if(d.hidden)clearTimeout(tm);else kcPoll()});kcPoll()})();
'@ }
