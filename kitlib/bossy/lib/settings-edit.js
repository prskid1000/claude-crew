// settings-edit.js: the dashboard Settings edit page JS (settings_edit.edit_js strips these comment lines).
// Sections: L3-90 page
// ---- page: the Settings edit core (kcSetCore) and its controls
function kcSetCore(env){var w=env.win,X=env.data,te=new TextEncoder();
function hex(b){return Array.prototype.map.call(new Uint8Array(b),function(x){return ('0'+x.toString(16)).slice(-2)}).join('')}
async function sign(body){var c=w.crypto.subtle,k=await c.importKey('raw',te.encode(X.tok),{name:'HMAC',hash:'SHA-256'},false,['sign']);return hex(await c.sign('HMAC',k,te.encode(body)))}
async function file(edits){var body=JSON.stringify(edits),id=Date.now().toString(36)+Math.random().toString(36).slice(2,8);return {text:JSON.stringify({v:1,id:id,build:X.build,exp:X.exp,tok:X.tok,body:body,sig:await sign(id+'|'+body)})}}
async function save(edits){var f=await file(edits),r;try{r=await w.fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:f.text})}catch(e){throw new Error('the dashboard server is down: the kit starts it again on its next tick; reload then')}
 var o=await r.json().catch(function(){return {}});if(!r.ok)throw new Error(o.error||('server answered '+r.status));return {results:o.results||[]}}
return {sign:sign,file:file,save:save}}
(function(){if(typeof document==='undefined')return;var d=document,el=d.getElementById('setx');if(!el)return;var X=Object.assign(JSON.parse(el.textContent),JSON.parse((d.getElementById('setxk')||{}).textContent||'{}')),R={},J=JSON.stringify,DUR={ms:.001,s:1,min:60,h:3600,d:86400},LY=['user','machine','org'];
X.rows.forEach(function(r){R[r.k]=r});
var core=kcSetCore({win:window,data:X});
function E(s){return String(s==null?'':s).replace(/[&<>"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]})}
function fv(v){return v==null?'default':typeof v==='string'?v:J(v)}
function cur(r){return r.v===undefined?r.d:r.v}
function hm(at){var t=new Date(at);return ('0'+t.getHours()).slice(-2)+':'+('0'+t.getMinutes()).slice(-2)}   // the stamp is UTC, the page shows local times
function chip(x){return '<span class=sch data-v="'+E(J(x))+'">'+E(x)+'<button type=button class=scx data-sa=rm aria-label="remove '+E(x)+'">&times;</button></span>'}
function ctl(r,v){var c=r.ct;
 if(c==='toggle'){var on=r.m?v==='on':!!v;return '<button type=button class=stg role=switch aria-checked='+on+' data-sa=tg aria-label="'+E(r.k)+'"><span class=str></span><span>'+(on?'on':'off')+'</span></button>'}
 if(c==='segmented')return '<span class=sseg role=radiogroup aria-label="'+E(r.k)+'">'+r.m.map(function(m){return '<button type=button role=radio aria-checked='+(J(m)===J(v))+' data-sa=seg data-m="'+E(J(m))+'">'+E(m)+'</button>'}).join('')+'</span>';
 if(c==='dropdown')return '<select class=sf aria-label="'+E(r.k)+'">'+r.m.map(function(m){return '<option value="'+E(J(m))+'"'+(J(m)===J(v)?' selected':'')+'>'+E(m)+'</option>'}).join('')+'</select>';
 if(c==='duration')return '<input class="sf sn" type=number step=any min=0 value="'+E(v)+'" aria-label="'+E(r.k)+'"><select class=sf data-u="'+E(r.u)+'" data-p="'+E(r.u)+'" aria-label="unit">'+Object.keys(DUR).map(function(u){return '<option'+(u===r.u?' selected':'')+'>'+u+'</option>'}).join('')+'</select>';
 if(r.d==='auto'&&c==='number')return '<input class="sf sn" value="'+E(v)+'" placeholder="auto or a number" aria-label="'+E(r.k)+'"><span class=su>'+E(r.u||'')+'</span>';
 if(c==='number'||c==='port'||c==='slider')return '<input class="sf sn" type=number step='+(c==='port'?1:'any')+(r.mn!=null?' min='+r.mn:'')+(r.mx!=null?' max='+r.mx:'')+' value="'+E(v)+'" aria-label="'+E(r.k)+'"><span class=su>'+E(r.u||'')+(r.mn!=null||r.mx!=null?' '+(r.mn!=null?r.mn:'')+'..'+(r.mx!=null?r.mx:''):'')+'</span>';
 if(c==='chips'||c==='order')return '<span class=schs>'+(v||[]).map(chip).join('')+'<input class="sf sadd" placeholder="add, Enter" aria-label="add to '+E(r.k)+'"></span>';
 if(c==='text'||c==='path'||c==='url'||c==='template')return '<input class="sf sw" value="'+E(v)+'" aria-label="'+E(r.k)+'">';
 return '<textarea class="sf sw" rows=3 aria-label="'+E(r.k)+'">'+E(JSON.stringify(v==null?null:v,null,1))+'</textarea>'}
function secs(i,u){return i.dataset.w===i.value?Number(i.dataset.x):Number(i.value)*DUR[u]}   // the exact seconds while the number is the one a change of unit wrote
function add(r,t){var s=t.value.trim();if(!s)return;var v=(r.d||r.v||[]).some(function(z){return typeof z!=='string'})?(function(){try{return JSON.parse(s)}catch(z){return s}})():s;t.insertAdjacentHTML('beforebegin',chip(v));t.value=''}
function read(r,c){var i=c.querySelector('input,textarea,select'),t=r.ct;
 if(t==='toggle'){var on=c.querySelector('[role=switch]').getAttribute('aria-checked')==='true';return r.m?(on?'on':'off'):on}
 if(t==='segmented'){var s=c.querySelector('[aria-checked=true]');return s?JSON.parse(s.dataset.m):null}
 if(t==='dropdown')return JSON.parse(i.value);
 if(t==='duration'){if(i.value==='')return null;var u=c.querySelector('select');return Math.round(secs(i,u.value)/DUR[u.dataset.u]*1000)/1000}
 if(t==='number'||t==='port'||t==='slider'){var n=i.value.trim();return n===''?null:n===r.d?n:Number(n)}
 if(t==='chips'||t==='order')return [].map.call(c.querySelectorAll('[data-v]'),function(x){return JSON.parse(x.dataset.v)});
 if(t==='text'||t==='path'||t==='url'||t==='template')return i.value;
 return JSON.parse(i.value)}
function check(r,v){if(r.m&&!r.m.some(function(m){return J(m)===J(v)}))return 'one of '+r.m.join(' | ');
 if(v!==r.d&&(r.b==='number'||r.b==='modes'&&typeof v==='number')){if(v===null||!isFinite(v))return 'a number';if(r.ct==='port'&&!(v%1===0&&v>=1&&v<=65535))return 'a port: a whole number 1..65535';
  if(r.mn!=null&&v<r.mn)return 'at least '+r.mn;if(r.mx!=null&&v>r.mx)return 'at most '+r.mx;if(r.mn==null&&typeof r.d==='number'&&r.d>=0&&v<0)return 'not below 0'}
 if(r.ct==='url'&&v&&!/^https?:\/\/\S+$/.test(v))return 'an http(s) URL';return ''}
function mark(tr){var k=tr.dataset.k,s=X.edits[k],td=tr.querySelector('td.tv'),h='';if(!td)return;
 if(s&&s.status==='refused')h='<span class="sst sr" title="'+E(s.why)+'">refused: '+E(s.why)+'</span>';
 else if(s&&s.warn&&Date.now()-new Date(s.at)<864e5)h='<span class="sst sw" title="'+E(s.warn)+'">saved '+hm(s.at)+(s.nv?' → '+E(s.nv):'')+', but '+E(s.warn)+'</span>';
 else if(s&&s.status==='applied'&&Date.now()-new Date(s.at)<864e5)h='<span class="sst sa">applied '+hm(s.at)+(s.nv?' → '+E(s.nv):'')+'</span>';
 var o=td.querySelector('.sst');if(o)o.remove();if(h)td.insertAdjacentHTML('beforeend',h)}
function drafts(){try{return JSON.parse(sessionStorage.getItem('kc-set-drafts'))||{}}catch(e){return {}}}
function draft(tr,z){var o=drafts();if(z)o[tr.dataset.k]=z;else delete o[tr.dataset.k];try{sessionStorage.setItem('kc-set-drafts',J(o))}catch(e){}}
function snap(tr){var x=tr.nextElementSibling,c=x.querySelector('.sc');   // what is typed goes into the markup: kept over a sort, another tab, a reload
 c.querySelectorAll('input').forEach(function(i){i.setAttribute('value',i.value)});c.querySelectorAll('textarea').forEach(function(t){t.defaultValue=t.value});
 c.querySelectorAll('option').forEach(function(o){o.toggleAttribute('selected',o.selected)});
 draft(tr,{ct:R[tr.dataset.k].ct,h:c.innerHTML,ly:x.querySelector('[data-sa=level]').value,er:x.querySelector('.serr').textContent})}
function back(){var o=drafts();d.querySelectorAll('.tkt tr[data-k]').forEach(function(tr){var z=o[tr.dataset.k],r=R[tr.dataset.k];if(z&&r&&z.ct===r.ct)open(tr,z)})}
function close(tr){var n=tr.nextElementSibling;if(n&&n.classList.contains('sedr'))n.remove();tr.classList.remove('ed')}
function open(tr,z){if(tr.classList.contains('ed'))return;var r=R[tr.dataset.k];if(!r)return;tr.classList.add('ed');
 var lay=LY.map(function(l){return '<option'+(l===r.t?' selected':'')+(l==='org'&&X.org?' disabled':'')+'>'+l+'</option>'}).join('');
 tr.insertAdjacentHTML('afterend','<tr class="sedr'+(tr.classList.contains('c7')?' c7':'')+'"><td colspan='+tr.cells.length+'><div class=sed><span class=sc>'+ctl(r,cur(r))+'</span><span class=sbt><button type=button class="tgk spr" data-sa=save>Save</button><button type=button class=tgk data-sa=cancel>Cancel</button>'+
  (LY.indexOf(r.ly)>=0?'<button type=button class=tgk data-sa=reset title="remove it from '+E(r.ly)+'">Reset to default</button>':'')+'<label class=su>save to <select class=sf data-sa=level aria-label="level"'+(X.org?' title="org: '+E(X.org)+'"':'')+'>'+lay+'</select></label></span><span class=serr role=alert></span>'+
  '<span class=su>default '+E(fv(r.d))+(tr.dataset.ln?' · '+E(tr.dataset.ln):'')+'</span></div></td></tr>');
 var x=tr.nextElementSibling;if(z){x.querySelector('.sc').innerHTML=z.h;x.querySelector('[data-sa=level]').value=z.ly;x.querySelector('.serr').textContent=z.er;return}
 var f=x.querySelector('input,select,textarea,button');if(f)f.focus()}
async function send(tr,edits){var x=tr.nextElementSibling,er=x.querySelector('.serr'),res;er.textContent='';x.querySelectorAll('button').forEach(function(b){b.disabled=true});
 function no(w){er.textContent=w;x.querySelectorAll('button').forEach(function(b){b.disabled=false});snap(tr)}
 try{res=await core.save(edits)}catch(e){return no('not saved: '+((e&&e.message)||e))}
 var bad='';res.results.forEach(function(s){if(s.status==='refused')bad=s.why||'no reason given';var e=edits.filter(function(z){return z.key===s.key})[0]||{};s.nv=e.reset?'default':fv(e.value);X.edits[s.key]=s});mark(tr);if(bad)return no('refused: '+bad);draft(tr);close(tr)}
function act(tr,a){var r=R[tr.dataset.k],x=tr.nextElementSibling,c=x&&x.querySelector('.sc'),ly=x&&x.querySelector('[data-sa=level]');
 if(a==='cancel'){draft(tr);close(tr);tr.querySelector('td.tv').focus();return}
 if(a==='reset')return send(tr,[{key:r.k,reset:true,level:r.ly}]);
 if(a==='save'){var v,e='',t=c.querySelector('.sadd');if(t&&t.value.trim()){add(r,t);snap(tr)}try{v=read(r,c);e=check(r,v)}catch(z){e='not valid JSON: '+z.message}if(e){x.querySelector('.serr').textContent=e;return}
  if(v==='auto'&&cur(r)==='auto'){draft(tr);close(tr);return}
  return send(tr,[{key:r.k,value:v,level:ly.value}])}}
d.querySelectorAll('.tkt tr[data-k]').forEach(mark);back();
d.addEventListener('click',function(e){if(!e.target.closest('.tks'))return;d.querySelectorAll('tr.ed').forEach(close);setTimeout(back,0)},true);   // the rows move alone, then a typed value comes back under its row
d.addEventListener('click',function(e){var t=e.target,b=t.closest('[data-sa]'),tr;
 if(b&&(tr=b.closest('tr.sedr'))){var a=b.dataset.sa,own=tr.previousElementSibling;
  if(a==='tg'){var on=b.getAttribute('aria-checked')!=='true';b.setAttribute('aria-checked',on);b.lastElementChild.textContent=on?'on':'off';snap(own);return}
  if(a==='seg'){b.parentElement.querySelectorAll('button').forEach(function(z){z.setAttribute('aria-checked',z===b)});snap(own);return}
  if(a==='rm'){b.closest('[data-v]').remove();snap(own);return}
  if(a!=='level')act(own,a);return}
 var td=t.closest('td.tve');if(td)open(td.parentElement)});
d.addEventListener('keydown',function(e){var t=e.target;
 if(e.key==='Enter'&&t.matches&&t.matches('td.tve')){e.preventDefault();open(t.parentElement);return}
 var x=t.closest&&t.closest('tr.sedr');if(!x)return;var own=x.previousElementSibling;
 if(e.key==='Escape'){e.stopPropagation();act(own,'cancel');return}
 if(e.key==='Enter'&&t.classList.contains('sadd')){e.preventDefault();add(R[own.dataset.k],t);snap(own);return}
 if(e.key==='Enter'&&t.tagName==='INPUT'){e.preventDefault();act(own,'save')}},true);
d.addEventListener('change',function(e){var t=e.target;if(t.tagName!=='SELECT'||!t.dataset.u)return;var n=t.parentElement.querySelector('input');if(n.value!==''){n.dataset.x=secs(n,t.dataset.p);n.value=Number((n.dataset.x/DUR[t.value]).toPrecision(4));n.dataset.w=n.value}t.dataset.p=t.value});
['input','change'].forEach(function(n){d.addEventListener(n,function(e){var x=e.target.closest('tr.sedr');if(x)snap(x.previousElementSibling)})})})();
