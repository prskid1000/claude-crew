<#
settings-edit.ps1 (core): the dashboard Settings section's edit in place (owner 2026-12-01; local server 2026-12-02), dot-sourced by
bossy.ps1 (skills/bossy/adapters/): Get-KitSettingsEditJs (the page JS: a control per type under the row; served by kitbag_serve.py
a signed POST applied at once, opened as a file a signed edits file to the inbox or a download) and the sweep flag (-AutoFix only)
that starts the server when it is down (kitbag.py serve ensure) and applies the files (kitbag.py settings edits --apply).
Usage: dot-sourced by bossy.ps1 (adapters/*.ps1), not run on its own.
Exit codes: none (functions only).
Sections: L11 page js · L100 sweep · L112 rows
#>
#Requires -Version 7
# ---- page js: the edit controls, signing and saving
# the Settings section's edit in place: kcSetCore signs an edits doc and POSTs it (served page), else writes it to the inbox (File
# System Access, handle kept in IndexedDB) or downloads it (no API); the UI opens a control per type under the row (tests run kcSetCore in node)
function Get-KitSettingsEditJs { @'
function kcSetCore(env){var w=env.win,X=env.data,idb=env.idb,te=new TextEncoder();
function hex(b){return Array.prototype.map.call(new Uint8Array(b),function(x){return ('0'+x.toString(16)).slice(-2)}).join('')}
async function sign(body){var c=w.crypto.subtle,k=await c.importKey('raw',te.encode(X.tok),{name:'HMAC',hash:'SHA-256'},false,['sign']);return hex(await c.sign('HMAC',k,te.encode(body)))}
async function file(edits){var body=JSON.stringify(edits),id=Date.now().toString(36)+Math.random().toString(36).slice(2,8);return {name:'kit-settings-edits-'+id+'.json',text:JSON.stringify({v:1,id:id,build:X.build,exp:X.exp,tok:X.tok,body:body,sig:await sign(id+'|'+body)})}}
async function inbox(){var h=await idb.get('inbox');
 if(h){var q=await h.queryPermission({mode:'readwrite'});if(q!=='granted')q=await h.requestPermission({mode:'readwrite'});if(q==='granted')return h}
 h=await w.showDirectoryPicker({id:'kit-settings-inbox',mode:'readwrite'});if(h.name!=='settings-inbox')throw new Error('that folder is '+h.name+': pick '+X.inbox);try{await idb.set('inbox',h)}catch(e){}return h}
async function save(edits){var f=await file(edits),loc=w.location;
 if(loc&&/^https?:$/.test(loc.protocol)){var r;try{r=await w.fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:f.text})}catch(e){throw new Error('the local server is down: the kit starts it again on its next tick; reload then')}
  var o=await r.json().catch(function(){return {}});if(!r.ok)throw new Error(o.error||('server answered '+r.status));return {via:'server',name:f.name,results:o.results||[]}}
 if(typeof w.showDirectoryPicker==='function'){var h=await inbox(),fh=await h.getFileHandle(f.name,{create:true}),wr=await fh.createWritable();await wr.write(f.text);await wr.close();return {via:'inbox',name:f.name}}
 var u=w.URL.createObjectURL(new w.Blob([f.text],{type:'application/json'})),a=env.doc.createElement('a');a.href=u;a.download=f.name;env.doc.body.appendChild(a);a.click();a.remove();setTimeout(function(){w.URL.revokeObjectURL(u)},4e3);return {via:'download',name:f.name}}
return {sign:sign,file:file,inbox:inbox,save:save}}
function kcIdb(){function op(m,f){return new Promise(function(ok,no){var q=indexedDB.open('kit-settings',1);q.onupgradeneeded=function(){q.result.createObjectStore('h')};q.onerror=function(){no(q.error)};
 q.onsuccess=function(){try{var r=f(q.result.transaction('h',m).objectStore('h'));r.onsuccess=function(){ok(r.result)};r.onerror=function(){no(r.error)}}catch(e){no(e)}}})}
 return {get:function(k){return op('readonly',function(s){return s.get(k)})},set:function(k,v){return op('readwrite',function(s){return s.put(v,k)})}}}
(function(){if(typeof document==='undefined')return;var d=document,el=d.getElementById('setx');if(!el)return;var X=Object.assign(JSON.parse(el.textContent),JSON.parse((d.getElementById('setxk')||{}).textContent||'{}')),R={},L=localStorage,P={},ID=0,J=JSON.stringify,DUR={ms:.001,s:1,min:60,h:3600,d:86400},LY=['personal','machine','org'];
X.rows.forEach(function(r){R[r.k]=r});try{P=JSON.parse(L.getItem('kc-setpend')||'{}')}catch(e){}
var core=kcSetCore({win:window,doc:d,data:X,idb:kcIdb()}),sx=d.querySelector('.sxs'),FT=' Opened as a file, Save writes a signed edits file the next sweep applies.';
if(sx){if(/^https?:$/.test(location.protocol))sx.textContent='Served by the local server: Save applies at once.';else{sx.textContent='Opened as a file: the served page (the kit keeps it running, link in the heartbeat report) applies a Save at once.'+FT;
 if(X.srv)fetch(X.srv+'health',{mode:'no-cors'}).then(function(){sx.innerHTML='Edit live at <a href="'+E(X.srv)+'">'+E(X.srv)+'</a> (Save applies at once).'+FT},function(){})}}
function E(s){return String(s==null?'':s).replace(/[&<>"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]})}
function fv(v){return v==null?'default':typeof v==='string'?v:J(v)}
function keep(){try{L.setItem('kc-setpend',J(P))}catch(e){}}
function cur(r){return r.k in P&&!P[r.k].reset?P[r.k].v:r.v===undefined?r.d:r.v}
function chip(x){return '<span class=sch data-v="'+E(J(x))+'">'+E(x)+'<button type=button class=scx data-sa=rm aria-label="remove '+E(x)+'">&times;</button></span>'}
function ctl(r,v){var c=r.ct;
 if(c==='toggle'){var on=r.m?v==='on':!!v;return '<button type=button class=stg role=switch aria-checked='+on+' data-sa=tg aria-label="'+E(r.k)+'"><span class=str></span><span>'+(on?'on':'off')+'</span></button>'}
 if(c==='segmented')return '<span class=sseg role=radiogroup aria-label="'+E(r.k)+'">'+r.m.map(function(m){return '<button type=button role=radio aria-checked='+(J(m)===J(v))+' data-sa=seg data-m="'+E(J(m))+'">'+E(m)+'</button>'}).join('')+'</span>';
 if(c==='dropdown')return '<select class=sf aria-label="'+E(r.k)+'">'+r.m.map(function(m){return '<option value="'+E(J(m))+'"'+(J(m)===J(v)?' selected':'')+'>'+E(m)+'</option>'}).join('')+'</select>';
 if(c==='duration')return '<input class="sf sn" type=number step=any min=0 value="'+E(v)+'" aria-label="'+E(r.k)+'"><select class=sf data-u="'+E(r.u)+'" data-p="'+E(r.u)+'" aria-label="unit">'+Object.keys(DUR).map(function(u){return '<option'+(u===r.u?' selected':'')+'>'+u+'</option>'}).join('')+'</select>';
 if(c==='number'||c==='port'||c==='slider')return '<input class="sf sn" type=number step='+(c==='port'?1:'any')+(r.mn!=null?' min='+r.mn:'')+(r.mx!=null?' max='+r.mx:'')+' value="'+E(v)+'" aria-label="'+E(r.k)+'"><span class=su>'+E(r.u||'')+(r.mn!=null||r.mx!=null?' '+(r.mn!=null?r.mn:'')+'..'+(r.mx!=null?r.mx:''):'')+'</span>';
 if(c==='chips'||c==='order')return '<span class=schs>'+(v||[]).map(chip).join('')+'<input class="sf sadd" placeholder="add, Enter" aria-label="add to '+E(r.k)+'"></span>';
 if(c==='text'||c==='path'||c==='url'||c==='template')return '<input class="sf sw" value="'+E(v)+'" aria-label="'+E(r.k)+'">';
 return '<textarea class="sf sw" rows=3 aria-label="'+E(r.k)+'">'+E(JSON.stringify(v==null?null:v,null,1))+'</textarea>'}
function read(r,c){var i=c.querySelector('input,textarea,select'),t=r.ct;
 if(t==='toggle'){var on=c.querySelector('[role=switch]').getAttribute('aria-checked')==='true';return r.m?(on?'on':'off'):on}
 if(t==='segmented'){var s=c.querySelector('[aria-checked=true]');return s?JSON.parse(s.dataset.m):null}
 if(t==='dropdown')return JSON.parse(i.value);
 if(t==='duration'){if(i.value==='')return null;var u=c.querySelector('select');return Math.round(Number(i.value)*DUR[u.value]/DUR[u.dataset.u]*1000)/1000}
 if(t==='number'||t==='port'||t==='slider')return i.value===''?null:Number(i.value);
 if(t==='chips'||t==='order')return [].map.call(c.querySelectorAll('[data-v]'),function(x){return JSON.parse(x.dataset.v)});
 if(t==='text'||t==='path'||t==='url'||t==='template')return i.value;
 return JSON.parse(i.value)}
function check(r,v){if(r.m&&!r.m.some(function(m){return J(m)===J(v)}))return 'one of '+r.m.join(' | ');
 if(r.b==='number'||r.b==='modes'&&typeof v==='number'){if(v===null||!isFinite(v))return 'a number';if(r.ct==='port'&&!(v%1===0&&v>=1&&v<=65535))return 'a port: a whole number 1..65535';
  if(r.mn!=null&&v<r.mn)return 'at least '+r.mn;if(r.mx!=null&&v>r.mx)return 'at most '+r.mx;if(r.mn==null&&typeof r.d==='number'&&r.d>=0&&v<0)return 'not below 0'}
 if(r.ct==='url'&&v&&!/^https?:\/\/\S+$/.test(v))return 'an http(s) URL';return ''}
function mark(tr){var k=tr.dataset.k,s=X.edits[k],p=P[k],td=tr.querySelector('td.tv'),h='';if(!td)return;
 if(p&&(s&&new Date(s.at)>=new Date(p.at)||Date.now()-new Date(p.at)>864e5)){delete P[k];keep();p=null}
 if(p)h='<span class="sst sp" title="saved '+E(p.at.slice(0,16).replace('T',' '))+' ('+E(p.via)+')">pending → '+E(p.reset?'default':fv(p.v))+' (applies at next sweep)</span>';
 else if(s&&s.status==='refused')h='<span class="sst sr" title="'+E(s.why)+'">refused: '+E(s.why)+'</span>';
 else if(s&&s.status==='applied'&&Date.now()-new Date(s.at)<864e5)h='<span class="sst sa">applied '+E(String(s.at).slice(11,16))+(s.nv?' → '+E(s.nv):'')+'</span>';
 var o=td.querySelector('.sst');if(o)o.remove();if(h)td.insertAdjacentHTML('beforeend',h)}
function close(tr){var n=tr.nextElementSibling;if(n&&n.classList.contains('sedr'))n.remove();tr.classList.remove('ed')}
function open(tr){if(tr.classList.contains('ed'))return;var r=R[tr.dataset.k];if(!r)return;tr.classList.add('ed');
 var lay=LY.map(function(l){return '<option'+(l===r.t?' selected':'')+(l==='org'&&X.org?' disabled':'')+'>'+l+'</option>'}).join('');
 tr.insertAdjacentHTML('afterend','<tr class="sedr'+(tr.classList.contains('c7')?' c7':'')+'"><td colspan='+tr.cells.length+'><div class=sed><span class=sc>'+ctl(r,cur(r))+'</span><span class=sbt><button type=button class="tgk spr" data-sa=save>Save</button><button type=button class=tgk data-sa=cancel>Cancel</button>'+
  (LY.indexOf(r.ly)>=0?'<button type=button class=tgk data-sa=reset title="remove it from '+E(r.ly)+'">Reset to default</button>':'')+'<label class=su>save to <select class=sf data-sa=layer aria-label="layer"'+(X.org?' title="org: '+E(X.org)+'"':'')+'>'+lay+'</select></label></span><span class=serr role=alert></span>'+
  '<span class=su>default '+E(fv(r.d))+(r.rule?' · '+E(r.rule):'')+(tr.dataset.ln?' · '+E(tr.dataset.ln):'')+'</span></div></td></tr>');
 var f=tr.nextElementSibling.querySelector('input,select,textarea,button');if(f)f.focus()}
async function send(tr,edits){var x=tr.nextElementSibling,er=x.querySelector('.serr'),res;er.textContent='';x.querySelectorAll('button').forEach(function(b){b.disabled=true});
 try{res=await core.save(edits)}catch(e){er.textContent='not saved: '+(e&&e.name==='AbortError'?'no folder picked; pick '+X.inbox:(e&&e.message)||e);x.querySelectorAll('button').forEach(function(b){b.disabled=false});return}
 var at=new Date().toISOString();if(res.via==='server')res.results.forEach(function(s){var e=edits.filter(function(z){return z.key===s.key})[0]||{};s.nv=e.reset?'default':fv(e.value);X.edits[s.key]=s;delete P[s.key]});else edits.forEach(function(e){P[e.key]={v:e.reset?null:e.value,reset:!!e.reset,at:at,via:res.via}});keep();close(tr);mark(tr)}
function act(tr,a){var r=R[tr.dataset.k],x=tr.nextElementSibling,c=x&&x.querySelector('.sc'),ly=x&&x.querySelector('[data-sa=layer]');
 if(a==='cancel'){close(tr);tr.querySelector('td.tv').focus();return}
 if(a==='reset')return send(tr,[{key:r.k,reset:true,layer:r.ly}]);
 if(a==='save'){var v,e='';try{v=read(r,c);e=check(r,v)}catch(z){e='not valid JSON: '+z.message}if(e){x.querySelector('.serr').textContent=e;return}return send(tr,[{key:r.k,value:v,layer:ly.value}])}}
d.querySelectorAll('.tkt tr[data-k]').forEach(mark);
d.addEventListener('click',function(e){if(e.target.closest('.tks'))d.querySelectorAll('tr.ed').forEach(close)},true);
d.addEventListener('click',function(e){var t=e.target,b=t.closest('[data-sa]'),tr;
 if(b&&(tr=b.closest('tr.sedr'))){var a=b.dataset.sa,own=tr.previousElementSibling;
  if(a==='tg'){var on=b.getAttribute('aria-checked')!=='true';b.setAttribute('aria-checked',on);b.lastElementChild.textContent=on?'on':'off';return}
  if(a==='seg'){b.parentElement.querySelectorAll('button').forEach(function(z){z.setAttribute('aria-checked',z===b)});return}
  if(a==='rm'){b.closest('[data-v]').remove();return}
  if(a!=='layer')act(own,a);return}
 var td=t.closest('td.tve');if(td)open(td.parentElement)});
d.addEventListener('keydown',function(e){var t=e.target;
 if(e.key==='Enter'&&t.matches&&t.matches('td.tve')){e.preventDefault();open(t.parentElement);return}
 var x=t.closest&&t.closest('tr.sedr');if(!x)return;var own=x.previousElementSibling;
 if(e.key==='Escape'){e.stopPropagation();act(own,'cancel');return}
 if(e.key==='Enter'&&t.classList.contains('sadd')){e.preventDefault();var s=t.value.trim();if(!s)return;var r=R[own.dataset.k],v=(r.d||r.v||[]).some(function(z){return typeof z!=='string'})?(function(){try{return JSON.parse(s)}catch(z){return s}})():s;t.insertAdjacentHTML('beforebegin',chip(v));t.value='';return}
 if(e.key==='Enter'&&t.tagName==='INPUT'){e.preventDefault();act(own,'save')}},true);
d.addEventListener('change',function(e){var t=e.target;if(t.tagName!=='SELECT'||!t.dataset.u)return;var n=t.parentElement.querySelector('input');if(n.value!=='')n.value=Math.round(Number(n.value)*DUR[t.dataset.p]/DUR[t.value]*1000)/1000;t.dataset.p=t.value})})();
'@ }
# ---- sweep: apply the saved edits files
# dashboard settings edits (owner 2026-12-01): -AutoFix starts the local server when down (dec-dashboard-3: the heartbeat does), then
# applies the signed files (inbox, then Downloads; kitbag_settings.py apply_edits)
function Get-KitSuperviseFlagsSettingsEdits([switch]$AutoFix) {
  if (-not $AutoFix) { return }
  $sv = Invoke-KitExe (Get-Python) @('-X', 'utf8', $KitCmd.kitbag, 'serve', 'ensure') 30
  if ($sv.code) { [pscustomobject]@{ level = 'WATCH'; what = "dashboard server did not start: $("$($sv.out) $($sv.err)".Trim())"; action = 'Run kitbag.py serve run and fix what it prints.' } }
  $r = Invoke-KitExe (Get-Python) @('-X', 'utf8', $KitCmd.kitbag, 'settings', 'edits', '--apply') 120
  if ($r.code) { $why = "$($r.err) $($r.out)".Trim() -replace '\s+', ' '; return [pscustomobject]@{ level = 'WATCH'; what = "settings edits apply failed (exit $($r.code)): $($why.Substring(0, [math]::Min(200, $why.Length)))"; action = 'Run kitbag.py settings edits --apply and fix what it prints.' } }
  foreach ($l in @("$($r.out)" -split "`r?`n" | Where-Object { $_ -match '^(INFO|WATCH) ' })) { $lv, $tx = $l -split ' ', 2
    [pscustomobject]@{ level = $lv; what = $(if ($lv -eq 'INFO') { "auto-fixed: $tx" } else { $tx }); action = $(if ($lv -eq 'INFO') { 'Nothing to do.' } else { 'Fix the named key or file, then save it again from the dashboard Settings.' }) } }
}
# ---- rows: the Settings section's data
# the Settings section data (stats.setx = kitbag.py settings dash): rows by key, a row's facet tokens (data-f) and layer, the facet
# chips (AND across facets, OR within), the edit note + JSON (rows a click can edit, the page token; a map with entries: its entries)
function Get-KitSettingsEditParts($Setx, [scriptblock]$e, $Prm = @()) {
  $sxR = [ordered]@{}; foreach ($sx0 in @($Setx.rows | Where-Object { $_ })) { $sxR["$($sx0.k)"] = $sx0 }
  $prmK = @{}; foreach ($p0 in $Prm) { if ("$($p0.ctx)" -in '', '_' -and -not ([int]$sxR["$($p0.key)"].n -gt 0)) { $prmK["$($p0.key)"] = 1 } }   # learned keys without a scope (a map with entries: its header and entry rows instead)
  $sxF = { param($p) if ($p) { (@("a:$($p.a)", "kd:$($p.kd)", "c:$($p.c)") + @(@($p.lys) | Where-Object { $_ } | ForEach-Object { "ly:$_" }) + @(@($p.s) | Where-Object { $_ } | ForEach-Object { "s:$_" })) -join ' ' } }
  $sxLy = { param($p) if ($p -and "$($p.ly)" -in 'personal', 'machine', 'org') { "$($p.ly)" } }
  $sfN = [ordered]@{ ly = 'layer'; a = 'audience'; kd = 'kind'; c = 'class'; s = 'state' }; $sfC = @{}
  # a chip counts keys: a map's entry rows (p = its map) are not keys
  foreach ($sx1 in @($sxR.Values | Where-Object { -not $_.p })) { foreach ($tk in @((& $sxF $sx1) -split ' ' | Where-Object { $_ -notmatch ':$' })) { $sfC[$tk] = 1 + [int]$sfC[$tk] } }
  # owner 2026-12-02 ("arrange this and make it little cooler"): one row per facet, a fixed label column, chips in the facet's own
  # order (layers low to high, classes a b c, else by name), the count a muted badge, class chips by name (steps.registry.json _readme)
  $sfOrd = @{ ly = @('default', 'org', 'personal', 'machine'); c = @('a', 'b', 'c') }
  $sfName = @{ 'c:a' = @('free', 'class a: may be turned off freely'); 'c:b' = @('needs a word', 'class b: off only with its replacement, on an owner word (a decision id)'); 'c:c' = @('fixed', 'class c: fixed, read-only here') }
  $sfRows = @(foreach ($fk in $sfN.Keys) { $vs = @($sfC.Keys | Where-Object { $_.StartsWith("$($fk):") } | Sort-Object { $ix = [array]::IndexOf(@($sfOrd[$fk]), $_.Substring($fk.Length + 1)); if ($ix -lt 0) { 99 } else { $ix } }, { $_ })
      if ($vs.Count) { "<div class=sfr data-g=$fk><b class=sfl>$($sfN[$fk])</b><span class=sfv>$(@($vs | ForEach-Object { $nm = $sfName[$_]; "<button type=button class=tgk data-sf='$(& $e $_)' aria-pressed=false translate=no$(if ($nm) { " title='$(& $e $nm[1])'" })>$(& $e $(if ($nm) { $nm[0] } else { $_.Substring($fk.Length + 1) }))<small>$($sfC[$_])</small></button>" }) -join '')</span></div>" } })
  $sfHtml = if ($sfRows.Count) { "<div class=sfc role=group aria-label='Filter settings'>$($sfRows -join '')<div class=sfr><span class=sfl></span><span class=sfv><button type=button class='tgk sfx' data-sfx hidden>× Clear filters</button></span></div></div>" }
  # the page token (new each sweep) apart from the rows: the rows' section file stays unchanged, unwritten (rule-minimal-disk)
  $sxK = if ($sxR.Count) { ([ordered]@{ build = "$($Setx.build)"; exp = $Setx.exp; tok = "$($Setx.tok)" } | ConvertTo-Json -Compress) }   # a stamp, hex and a number: no '<' to escape
  $sxJ = if ($sxR.Count) { ([ordered]@{ inbox ="$($Setx.inbox)"; org = "$($Setx.org)"; srv = "$($Setx.srv)"; edits = $Setx.edits
        rows = @($sxR.Values | Where-Object { -not $_.lk -and -not $_.n } | Select-Object k, v, d, ly, t, ct, b, m, mn, mx, u, rule) } | ConvertTo-Json -Depth 8 -Compress) -replace '<', '\u003c' }   # JSON escape: no tag can start inside the script
  $sxNote = if ($sxJ) { "<p class=sxn>Click a value to edit it. <span class=sxs>Served by the local server, Save applies at once; opened as a file, Save writes a signed edits file to <code>$(& $e $Setx.inbox)</code> (the browser asks for that folder once) and the next sweep applies it.</span></p><script type=application/json id=setx>$sxJ</script>" }
  [pscustomobject]@{ rows = $sxR; f = $sxF; ly = $sxLy; prmK = $prmK; chips = $sfHtml; note = $sxNote; json = $sxJ; keys = $(if ($sxK) { "<script type=application/json id=setxk>$sxK</script>" }) }
}
# the Settings rows of keys no learned param row shows ($Skip: map entries a learned scope row edits); a map with entries = a header
# row (its entry count, not editable), each entry its own row keyed <map>.<entry> (owner 2026-12-02)
function Get-KitSettingsKeyRows($P, $Skip, [scriptblock]$tv, [scriptblock]$hm) {
  foreach ($r in @($P.rows.Values | Where-Object { -not $P.prmK["$($_.k)"] -and -not $Skip["$($_.k)"] })) { $lyx = & $P.ly $r; $hd = [int]$r.n -gt 0
    [pscustomobject]@{ key = $(if ($r.p) { "$($r.p)" } else { "$($r.k)" }); ctx = ''; ent = "$($r.e)"; ek = $(if ($r.p) { "$($r.k)" }); hd = $hd; val = $(if ($null -ne $r.n) { "$($r.n) entr$(if ($r.n -eq 1) { 'y' } else { 'ies' })" } else { & $tv $r.v }); dflt = $(if ($null -eq $r.n) { & $tv $r.d })
      src = $(if ($hd) { '' } elseif ($lyx) { 'local config' } else { 'default' }); chg = & $hm $r.lt; chgAt = $(try { Get-KitStamp stored ([datetime]$r.lt) } catch { '' }); c7 = @($r.s) -contains 'week'; why = ''; f = & $P.f $r; ed = -not $r.lk -and -not $hd; lk = "$($r.lk)"; ly = $lyx; ds = "$($r.ds)"; lr = "$($r.lr)"; ln = '' } }
}
# effective supervise.* settings: kit.example.json defaults, kit.local.json overrides (with the default), supervise.* params
function Get-KitSuperviseSettings($Params = @()) {
  $out = [ordered]@{}; $js = { param($v) if ($v -is [string] -or $v -is [ValueType]) { $v } else { $v | ConvertTo-Json -Compress -Depth 4 } }
  if ($script:KitExample.supervise -is [psobject]) { foreach ($p in (Get-KitProps $script:KitExample.supervise)) { $out["supervise.$($p.Name)"] = [pscustomobject]@{ value = (& $js $p.Value); source = 'default' } } }
  foreach ($p in @($Params | Where-Object { "$($_.key)" -like 'supervise.*' -and "$($_.ctx)" -in '', '_' })) {
    $out["$($p.key)"] = [pscustomobject]@{ value = $p.value; source = $(if ("$($p.source)" -match 'learned') { 'learned' } elseif ("$($p.source)" -match '^default') { 'default' } else { ("$($p.source)" -split ' ')[0] }) } }
  $set = Get-KitSetting 'supervise' $null
  if ($set -is [psobject]) { foreach ($p in (Get-KitProps $set)) { $k = "supervise.$($p.Name)"; $was = $out[$k]
      if (-not $was) { $rd = (Get-KitParamSpec $k).default; if ($null -ne $rd) { $was = [pscustomobject]@{ value = $rd } } }   # no sample: the params registry default
      $out[$k] = [pscustomobject]@{ value = $(if ($p.Name -eq 'publish') { '(set)' } else { & $js $p.Value }); source = 'local'; default = $(if ($was -and "$($was.value)" -ne "$(& $js $p.Value)") { $was.value }) } } }
  [pscustomobject]$out
}
