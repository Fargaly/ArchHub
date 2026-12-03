"""Approve on phone (res-094 brief A): the account's archhub.io phone page.

It shows the SAME Ask cards the app shows (hook_decision's one approvals file) and answers them through the
same ask_apply call, carried by the existing app relay (app_relay.approval_call). The cloud stores no card and
no decision. The page polls only while it is open; nothing runs when it is closed.
"""
from __future__ import annotations

# Design source SjoeeD5h7qmo1t7aBdgF4L (archhub-directions): tokens from index.html :root, the card is apCardHTML
# (.approve-card: eyebrow "Needs your approval · requested by ...", title, why, Approve / Reject).
PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>ArchHub · Approvals</title><style>
:root{color-scheme:dark;--bg:#0e0e11;--bgRaised:#1d1d22;--bgPanel:#15151a;--line:#26262e;--ink:#ece8e0;--ink2:#9b938a;
--ink3:#8b837a;--accent:#d97757;--accentSoft:#3a2018;--ok:#7ec18e;--warn:#e5b25a;--err:#e6705f;--f-ui:"Inter",system-ui,sans-serif}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 var(--f-ui)}
header{display:flex;align-items:center;gap:10px;padding:14px 16px;border-bottom:1px solid var(--line)}
header b{font-size:15px}header small{margin-left:auto;color:var(--ink3)}
main{padding:16px;display:grid;gap:14px}
.approve-card{padding:16px;border-radius:10px;background:var(--bgRaised);
box-shadow:0 0 0 1px var(--warn),0 0 0 4px color-mix(in srgb,var(--warn) 13%,transparent),0 8px 28px rgba(0,0,0,.35)}
.eyebrow{display:block;font:600 11px var(--f-ui);letter-spacing:.06em;text-transform:uppercase;color:var(--warn);margin:0 0 4px}
h3{margin:2px 0 6px;font-size:16px}p{margin:0 0 6px;color:var(--ink2)}.left{color:var(--ink3);font-size:12px}
.acts{display:flex;gap:8px;margin-top:10px}
.btn{flex:1;height:44px;border:0;border-radius:6px;background:var(--bgPanel);color:var(--ink);font:500 15px var(--f-ui)}
.btn-primary{background:var(--accentSoft);color:var(--accent);font-weight:600}.btn:disabled{opacity:.5}
.hint{color:var(--ink3);text-align:center;padding:32px 8px}.hint a{color:var(--accent)}
</style></head><body><header><b>ArchHub</b><span>Approvals</span><small id="st" role="status">Reading…</small></header>
<main id="list" aria-live="polite"></main><script>
(()=>{const L=document.getElementById('list'),S=document.getElementById('st'),O={credentials:'include',headers:{'Content-Type':'application/json'}};
const esc=t=>String(t==null?'':t).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'})[c]);
let busy=false,timer=0;
function card(c){return '<section class="approve-card" data-digest="'+esc(c.digest)+'" data-id="'+esc(c.id)+'"><span class="eyebrow">Needs your approval'+(c.who?' · requested by '+esc(c.who):'')+'</span>'
+'<h3>'+esc(c.title)+'</h3>'+(c.summary?'<p>'+esc(c.summary)+'</p>':'')+'<p class="left">'+esc([c.session,c.where].filter(Boolean).join(' · '))
+(c.secondsLeft!=null?' · '+c.secondsLeft+' s left on the phone':'')+'</p><div class="acts"><button class="btn btn-primary" data-d="approve">Approve</button>'
+'<button class="btn" data-d="deny">Reject</button></div></section>'}
function hint(h){L.innerHTML='<p class="hint">'+h+'</p>'}
function paint(v){if(!v.armed)return hint('Ask on the phone is off. Turn it on in ArchHub: Settings › Connections › Phone and cloud.');
if(!v.cards.length)return hint(v.away===false?'You are at your PC, so approvals wait there. Only when I am away is on.':'Nothing needs you.');
L.innerHTML=v.cards.map(card).join('');L.querySelectorAll('[data-d]').forEach(b=>b.onclick=()=>decide(b.closest('[data-id]'),b.dataset.d))}
function poll(){clearTimeout(timer);if(document.hidden)return;if(busy){timer=setTimeout(poll,4000);return}
fetch('/v1/phone/approvals',O).then(r=>r.json().then(b=>({r,b}))).then(({r,b})=>{
if(r.status===401){S.textContent='Signed out';return hint('<a href="/signin?next=phone">Sign in</a> with the same account as ArchHub on your PC.')}
if(!b.ok){S.textContent='PC offline';hint(esc(b.message||'ArchHub is not open on your PC.'))}else{S.textContent='Live';paint(b)}
timer=setTimeout(poll,5000)}).catch(()=>{S.textContent='No connection';timer=setTimeout(poll,10000)})}
function decide(el,d){busy=true;el.querySelectorAll('button').forEach(b=>b.disabled=true);
fetch('/v1/phone/approvals',Object.assign({method:'PATCH',body:JSON.stringify({id:el.dataset.id,digest:el.dataset.digest,decision:d})},O))
.then(r=>r.json()).then(b=>{S.textContent=b.ok?(d==='approve'?'Approved':'Rejected'):'Not saved';if(!b.ok)alert(b.message||'Not saved');})
.finally(()=>{busy=false;poll()})}
document.addEventListener('visibilitychange',poll);poll()})()</script></body></html>"""
