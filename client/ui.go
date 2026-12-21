package main

// uiPage is the app window: a local page served on 127.0.0.1 only. __KEY__ is replaced with the per-run random key,
// which every request back to the app must carry (so other web pages in the browser cannot drive it).
// 2.3.0: renamed Armillary (formerly Home Games); the favicon is the Armillary logo as a data URI (the CSP allows data: images).
// 1.1.0 (persona review): rows update in place (focus kept), dark mode, labelled fields, game names instead of ids,
// "Check files", inline messages instead of alert boxes, cancel, upload progress, autostart and game folder settings.
const uiPage = `<!doctype html><html lang="en-GB"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Armillary</title><link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 64 64%22%3E%3Cdefs%3E%3ClinearGradient id=%22g%22 x1=%220%22 y1=%220%22 x2=%221%22 y2=%221%22%3E%3Cstop offset=%220%22 stop-color=%22%234f46e5%22/%3E%3Cstop offset=%221%22 stop-color=%22%2306b6d4%22/%3E%3C/linearGradient%3E%3C/defs%3E%3Crect width=%2264%22 height=%2264%22 rx=%2215%22 fill=%22url(%23g)%22/%3E%3Cg fill=%22none%22 stroke=%22%23fff%22 stroke-width=%223.2%22 stroke-linecap=%22round%22 stroke-linejoin=%22round%22%3E%3Ccircle cx=%2232%22 cy=%2232%22 r=%2217%22/%3E%3Cellipse cx=%2232%22 cy=%2232%22 rx=%2217%22 ry=%226.5%22/%3E%3Cellipse cx=%2232%22 cy=%2232%22 rx=%226.5%22 ry=%2217%22 transform=%22rotate(35 32 32)%22/%3E%3Ccircle cx=%2232%22 cy=%2232%22 r=%223.2%22 fill=%22%23fff%22 stroke=%22none%22/%3E%3Cpath d=%22M32 49v6M24 55h16%22/%3E%3C/g%3E%3C/svg%3E"><style>
:root{--bg:#f6f6f4;--card:#fff;--fg:#1f2328;--muted:#5f5e59;--line:#e5e7eb;--blue:#1f5fd6;--ok:#137333;--err:#b42318}
@media(prefers-color-scheme:dark){:root{--bg:#111827;--card:#1f2937;--fg:#e5e7eb;--muted:#a3a3a3;--line:#374151;--blue:#3b82f6;--ok:#4ade80;--err:#f87171}}
body{font-family:system-ui,sans-serif;margin:0;background:var(--bg);color:var(--fg)}header{background:#1f2a37;color:#fff;padding:14px 22px;display:flex;flex-wrap:wrap;gap:8px;justify-content:space-between;align-items:center}
header h1{margin:0;font-size:20px}#who{color:#cbd5e1;font-size:14px}main{padding:18px 22px;max-width:920px}section{background:var(--card);border-radius:10px;padding:14px 18px;margin-bottom:16px;box-shadow:0 1px 3px rgba(0,0,0,.08)}
h2{margin:0 0 10px;font-size:17px}h3{margin:12px 0 6px;font-size:15px}table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:8px;border-bottom:1px solid var(--line);font-size:15px;vertical-align:top}
button{background:var(--blue);color:#fff;border:0;border-radius:6px;padding:7px 13px;font-size:15px;cursor:pointer;margin:2px 4px 2px 0}button.grey{background:#4b5563}button.red{background:#b42318}
button:disabled{opacity:.6;cursor:default}img.cover{float:left;width:42px;height:56px;object-fit:cover;border-radius:4px;margin:0 10px 2px 0}button:focus,input:focus,summary:focus{outline:3px solid #f59e0b;outline-offset:1px}
input[type=text],input:not([type]){padding:7px;border:1px solid #9ca3af;border-radius:6px;font-size:15px;background:var(--card);color:var(--fg)}
label{display:inline-block;margin:4px 12px 4px 0}.muted{color:var(--muted);font-size:14px}.bar{height:10px;background:var(--line);border-radius:5px;overflow:hidden;margin-top:6px}.bar>div{height:10px;background:var(--blue);width:0}
.err{color:var(--err)}.ok{color:var(--ok);font-weight:600}#msg:empty{display:none}#msg{padding:10px 14px;border-left:5px solid var(--blue)}#msg.bad{border-color:var(--err)}
.banner{border-left:5px solid var(--err)}@media(max-width:640px){main{padding:10px}td,th{padding:6px 4px}}</style></head><body>
<header><h1>Armillary</h1><span id="who"></span></header><main>
<section id="msg" role="status" aria-live="polite"></section>
<section id="removed" class="banner" hidden><h2>Pair this device again</h2><p>This device was removed from Armillary on the server. Press "Add a device" on the Armillary web page and type the new code below.</p></section>
<section id="pair" hidden><h2>Pair this device</h2><p class="muted">1. On the Armillary web page press "Add a device". 2. Type the code here and press Pair.</p>
<p><label>Server <input id="server" size="38"></label></p><p><label>Pairing code <input id="code" size="10" autocomplete="off" autocapitalize="characters"></label>
<label>Device name <input id="name" size="20"></label></p><p><label><input type="checkbox" id="auto" checked> Start Armillary when I sign in (so installs sent from the web page arrive)</label></p>
<p><button id="pairbtn">Pair</button></p></section>
<section id="work" hidden><h2 id="worktitle"></h2><div class="bar" role="progressbar" aria-labelledby="worktitle" id="workbarwrap"><div id="workbar"></div></div><p id="workmsg" class="muted"></p><button class="grey" id="cancelbtn" hidden>Cancel</button></section>
<section id="up" hidden><h2 id="uptitle"></h2><div class="bar" role="progressbar" aria-labelledby="uptitle" id="upbarwrap"><div id="upbar"></div></div><p id="upmsg" class="muted"></p></section>
<section id="unf" hidden><h2>Unfinished installs</h2><p class="muted">These stopped part way (cancelled, a problem, or the device was off). Carry on copies only what is missing.</p><table id="unft" aria-label="Unfinished installs"></table></section>
<section id="lib" hidden><h2>Games</h2><p><label>Find a game <input id="find" size="24" type="text"></label></p>
<h3>Installed here</h3><table id="inst" aria-label="Games installed here"></table><h3>On the server</h3><table id="avail" aria-label="Games on the server"></table><p id="gerr" class="err"></p></section>
<section id="settings" hidden><h2>Settings</h2>
<p><label for="root">Install folder</label><input id="root" size="50"> <button class="grey" id="rootbtn">Save</button><br><span class="muted">New installs go here, one folder per game. Uninstall only removes folders Armillary made. <span id="free"></span></span></p>
<p><label><input type="checkbox" id="auto2"> Start Armillary when I sign in</label></p>
<h3>Game folders to offer the server</h3><p class="muted">Armillary finds games in Steam's non-Steam shortcuts and the usual Games folders. Add any other game folder here so the web page can bring it to the server.</p>
<p><label>Folder <input id="addf" size="40"></label><label>Start file (optional) <input id="adde" size="22"></label><button class="grey" id="addbtn">Add folder</button></p><ul id="manual"></ul></section>
<p class="muted" id="ver"></p></main>
<script>
const K='__KEY__';const $=id=>document.getElementById(id);
async function api(p,b){const r=await fetch(p,{method:b?'POST':'GET',headers:{'X-HG-Key':K,'Content-Type':'application/json'},body:b?JSON.stringify(b):undefined});return r.json()}
function mb(n){return n<0?'size not counted yet':n>=10*1073741824?(n/1073741824).toFixed(1)+' GB':Math.round(n/1048576)+' MB'}
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function say(t,bad){const m=$('msg');m.textContent=t||'';m.className=bad?'bad':''}
async function act(a,g,extra){const r=await api('/api/do',Object.assign({action:a,game:g},extra||{}));if(r.error)say(r.error,true);else if(r.message)say(r.message);refresh()}
document.addEventListener('click',e=>{const b=e.target.closest('button[data-act]');if(!b)return;const a=b.dataset.act,g=b.dataset.game,n=b.dataset.name;
 if(a==='uninstall'&&!confirm('Uninstall '+n+'? Its files on this device are deleted, including saves kept in the game folder. It stays on the server.'))return;
 if(a==='rmfolder'){act('rmfolder','',{folder:b.dataset.folder});return}
 if(a==='rmunfinished'){if(confirm('Remove the unfinished copy of '+n+'?'))act('rmunfinished','',{folder:b.dataset.folder});return}
 act(a,g)});
$('pairbtn').onclick=async()=>{say('Pairing...');const r=await api('/api/do',{action:'pair',code:$('code').value,name:$('name').value,server:$('server').value,auto:$('auto').checked});
 say(r.error||'Paired. Games sent from the web page now arrive here.',!!r.error);refresh()};
$('rootbtn').onclick=()=>act('root','',{root:$('root').value});
$('auto2').onchange=()=>act('autostart','',{on:$('auto2').checked});
$('addbtn').onclick=()=>{act('addfolder','',{folder:$('addf').value,exe:$('adde').value});$('addf').value='';$('adde').value=''};
$('cancelbtn').onclick=()=>act('cancel','');
$('find').oninput=()=>render(last);
let rootSet=false,last=null,sig='',sigM='',sigU='',noted=false;
function setList(el,html){const fo=document.activeElement;const was=!!fo&&el.contains(fo);const k=was&&fo.dataset?(fo.dataset.act||'')+'|'+(fo.dataset.folder||fo.dataset.game||''):'';el.innerHTML=html;
 if(k){const c=[...el.querySelectorAll('button[data-act]')].find(b=>(b.dataset.act||'')+'|'+(b.dataset.folder||b.dataset.game||'')===k);if(c)c.focus()}}
function row(g,i,busy){const n=esc(g.name);const where=i?'<br><span class="muted">'+esc(i.path)+'</span>':'';const d=busy?' disabled':'';
 const gone=i&&g.gone;const cover=g.has_cover?'<img class="cover" alt="" src="/api/cover?k='+K+'&id='+encodeURIComponent(g.id)+'">':'';
 const btns=i?'<button data-act="launch" data-game="'+esc(g.id)+'" aria-label="Play '+n+'"'+d+'>Play</button>'+
  (gone?'':'<button class="grey" data-act="install" data-game="'+esc(g.id)+'" aria-label="Check files of '+n+'"'+d+'>Check files</button>')+
  '<button class="red" data-act="uninstall" data-game="'+esc(g.id)+'" data-name="'+n+'" aria-label="Uninstall '+n+'"'+d+'>Uninstall</button>'
  :'<button data-act="install" data-game="'+esc(g.id)+'" aria-label="Install '+n+'"'+d+'>Install</button>';
 const info=gone?'no longer on the server':(g.proton?'Windows game':'native game')+(g.version?' · '+esc(g.version):'')+(g.unpacked_bytes?' · '+mb(g.unpacked_bytes):'');
 return '<tr><td>'+cover+'<b>'+n+'</b>'+(busy?' <span class="muted">(working on it)</span>':'')+'<br><span class="muted">'+info+'</span>'+where+'</td><td>'+btns+'</td></tr>'}
function render(s){if(!s)return;const st=s.status;const f=$('find').value.trim().toLowerCase();const srv={};(s.games||[]).forEach(g=>srv[g.id]=g);
 // installed games come from this device's own list, so they stay playable when the server is out of reach
 const insAll=Object.keys(s.installed||{}).map(id=>srv[id]||{id:id,name:s.installed[id].name,proton:s.installed[id].proton,gone:!s.games_error});
 const ins=insAll.filter(g=>!f||g.name.toLowerCase().includes(f)).sort((a,b)=>a.name.localeCompare(b.name));
 const av=(s.games||[]).filter(g=>!s.installed[g.id]&&(!f||g.name.toLowerCase().includes(f))).sort((a,b)=>a.name.localeCompare(b.name));const busy=g=>st.busy===g.id;
 const ns=JSON.stringify([f,st.busy,ins.map(g=>g.id+s.installed[g.id].path+g.gone+g.has_cover),av.map(g=>g.id+g.unpacked_bytes+g.has_cover)]);if(ns===sig)return;sig=ns;
 const fo=document.activeElement;const key=fo&&fo.dataset?fo.dataset.act+'|'+fo.dataset.game:'';
 $('inst').innerHTML=ins.length?ins.map(g=>row(g,s.installed[g.id],busy(g))).join(''):'<tr><td class="muted">'+(f?'No installed game matches.':'Nothing installed yet. Install a game below.')+'</td></tr>';
 $('avail').innerHTML=av.length?av.map(g=>row(g,null,busy(g))).join(''):'<tr><td class="muted">'+(f?'No game matches.':'Every game on the server is installed here.')+'</td></tr>';
 if(key){const el=document.querySelector('button[data-act="'+key.split('|')[0]+'"][data-game="'+key.split('|')[1]+'"]');if(el)el.focus()}}
async function refresh(){let s;try{s=await api('/api/state')}catch(e){$('who').textContent='app not responding';return}last=s;
 const st=s.status;$('who').textContent=s.paired?(s.device+' · '+(st.online?'online':'cannot reach the server')):'not paired yet';
 $('removed').hidden=!st.removed;$('pair').hidden=s.paired&&!st.removed;$('lib').hidden=!s.paired||st.removed;$('settings').hidden=false;
 if(!s.paired&&!$('server').value)$('server').value=s.server;if(!$('name').value)$('name').value=s.default_name||'';
 if(!rootSet){$('root').value=s.install_root;rootSet=true}
 $('auto2').checked=!!s.autostart;$('free').textContent=s.free_bytes>0?mb(s.free_bytes)+' free there.':'';
 const mh=(s.manual||[]).map(m=>'<li>'+esc(m.folder)+(m.exe?' (starts '+esc(m.exe)+')':'')+' <button class="grey" data-act="rmfolder" data-folder="'+esc(m.folder)+'" aria-label="Remove '+esc(m.folder)+'">Remove</button></li>').join('');
 if(mh!==sigM){sigM=mh;setList($('manual'),mh)}
 if(s.app_note&&!noted){noted=true;say(s.app_note)}
 $('ver').textContent='Armillary '+s.version+' ('+s.os+') · server '+s.server;
 $('work').hidden=!st.busy&&!st.last_error;$('cancelbtn').hidden=!st.busy;
 const bn=st.busy_name&&st.busy_name!==st.busy?st.busy_name:((s.games||[]).find(g=>g.id===st.busy)||{}).name||st.busy_name||st.busy;
 $('worktitle').textContent=st.busy?(bn+': '+({preparing:'getting ready on the server',copying:'copying',done:'done'}[st.state]||st.state)):'Last job';
 $('workbar').style.width=Math.round((st.busy?st.fraction:0)*100)+'%';$('workbarwrap').setAttribute('aria-valuenow',Math.round((st.busy?st.fraction:0)*100));
 $('workmsg').innerHTML=st.busy?esc(st.message):(st.last_error?'<span class="err">'+esc(st.last_error)+'</span>':'');
 $('up').hidden=!st.up_name&&!st.up_error;$('uptitle').textContent=st.up_name?'Sending '+st.up_name+' to the server':'Last upload';
 $('upbar').style.width=Math.round((st.up_fraction||0)*100)+'%';$('upbarwrap').setAttribute('aria-valuenow',Math.round((st.up_fraction||0)*100));
 const un=s.unfinished||[];$('unf').hidden=!un.length;const uh=un.map(u=>'<tr><td><b>'+esc(u.name)+'</b><br><span class="muted">'+mb(u.bytes)+' copied so far · '+esc(u.path)+'</span></td><td>'+
  '<button data-act="install" data-game="'+esc(u.id)+'" aria-label="Carry on installing '+esc(u.name)+'">Carry on</button><button class="red" data-act="rmunfinished" data-folder="'+esc(u.path)+'" data-name="'+esc(u.name)+'" aria-label="Remove the unfinished copy of '+esc(u.name)+'">Remove</button></td></tr>').join('');if(uh!==sigU){sigU=uh;setList($('unft'),uh)}$('upmsg').innerHTML=st.up_name?esc(st.up_message):'<span class="err">'+esc(st.up_error||'')+'</span>';
 $('gerr').textContent=s.paired?(s.games_error?'Cannot reach the Armillary server ('+s.games_error+'). The list shows again when it can.':''):'';
 render(s)}
refresh();setInterval(refresh,2000);
</script></body></html>`
