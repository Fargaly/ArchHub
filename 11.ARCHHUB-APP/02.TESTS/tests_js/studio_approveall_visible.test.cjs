'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {chromium}=require('playwright');
const {transformSync}=require('esbuild');
const xyflow=require('./studio_xyflow.cjs');
const root=path.resolve(__dirname,'../..'),studio=path.join(root,'01.APP/nodelang/studio');
const read=name=>fs.readFileSync(path.join(studio,name),'utf8');
const script=name=>name.endsWith('.jsx')?(process.env.APPROVEALL_SOURCE==='1'?transformSync(read(name),{loader:'jsx'}).code:read('compiled/'+name.replaceAll('/','-').replace('.jsx','.js'))):read(name==='api.js'&&process.env.APPROVEALL_SOURCE!=='1'?'compiled/api.js':name);
const registry=JSON.parse(fs.readFileSync(process.env.ARCHHUB_COMMAND_REGISTRY||path.join(root,'.cache/testiso-commandregistry/commands.json'),'utf8'));
const proof=path.resolve(root,'../_WIP/proof');

async function open(t,{group=false,fail=false,dock=false,missing=false,retryCase="",closed=false,agentFailures=false,cardContext=false}={}){
 const browser=await chromium.launch({headless:true,executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'});t.after(()=>browser.close());
 const page=await browser.newPage({viewport:{width:1496,height:960}});page.setDefaultTimeout(8000);
 const errors=[];page.on('pageerror',e=>{errors.push(e.message);console.error(e.stack);});
 page.on('console',m=>{if(m.type()==='error')console.error(m.text());});
 await page.route('**/*',r=>r.fulfill({contentType:'text/html',body:'<div id="root" style="height:100vh;display:grid"></div>'}));
 await page.goto('https://approveall.test');
 await page.addStyleTag({content:xyflow.css()+read('style.css')+'html,body{margin:0;height:100%;font:13px/1.45 Inter,system-ui,sans-serif}#root{overflow:hidden}'});
 for(const name of ['vendor/react.js','vendor/react-dom.js','tokens.jsx','ds/index.jsx','icons.jsx'])await page.addScriptTag({content:script(name)});
 await page.addScriptTag({content:xyflow.script()});
 await page.evaluate(({registry,group,fail,missing,retryCase,closed,agentFailures,cardContext})=>{
  window.calls=[];window.ARCHHUB_BOOT={token:'fixture',csrf:'fixture'};
  const chain=['Project','Host','Filter','Step','Results'];
  window.scattered={format:'archhub',version:1,id:'task-doc',title:'Scattered task',groups:[],notes:[],viewport:{x:0,y:0,zoom:1},properties:{revision:4,canvasLayout:'v48',taskContext:{task:'task-1'}},
   nodes:chain.map((title,i)=>({id:'n'+i,type:'param.text',title,params:{value:title},ports:{source:[{id:'value',type:'text'}],target:[{id:'in',type:'text'}]},position:{x:[1600,10,1100,-300,500][i],y:[500,900,-200,650,0][i]}})),
   wires:chain.slice(1).map((_,i)=>({id:'w'+i,from:{node:'n'+i,socket:'value'},to:{node:'n'+(i+1),socket:'in'}}))};
  const blank={...window.scattered,id:'blank',title:'Untitled',nodes:[],wires:[],properties:{revision:1}};
  const cards=Array.from({length:3},(_,i)=>({id:'ask-'+i,input_digest:'digest-'+i,approvalKind:'ask',status:'pending',title:'Command '+i,who:'Builder',groupBulk:false,...(group?{group:'group-1'}:{}),payload:{what:'Command '+i,run:'echo '+i,to:'Project'}}));
  const taskRows=retryCase?[{id:'task-1',title:'Failed agent task',status:'IN REVIEW',outcome:'failed',sessionPath:'C:/isolated/task.archhub',owner:'Claude',members:[{name:'Claude',live:false}],workflow:retryCase==='node'?[{id:'n2',type:'param.text',title:'Failed step'}]:[],activity:retryCase==='node'?[{id:'n2',status:'Error'}]:[]}]:agentFailures?[
   {id:'agent-failed',title:'Agent interrupted',status:'IN REVIEW',outcome:'interrupted'},
   {id:'session-failed',title:'Agent limit',status:'IN REVIEW',capacity:'LIMIT_REACHED',rowState:'limit reached'},
   {id:'question',title:'Choose the finish',status:'IN REVIEW'}
  ]:[];
  if(cardContext){Object.assign(cards[0],{project:'Tower',asker:{session:'session-1'},taskTitle:'Coordinate door tags'});Object.assign(cards[0].payload,{effect:'Rename two wall tags',undo:'Revit Undo',why:'Resolve coordination',steps:['Read current tags','Rename the selected tags']});}
  if(retryCase||agentFailures)cards.splice(0);
  if(missing)cards[1].payload.missing='The request has no reviewable payload';
  const grouped=()=>({id:'group-1',input_digest:'group-digest',approvalKind:'group',status:cards.some(c=>c.status==='pending')?'pending':'closed',title:'Run commands',who:'Builder',action:'Run commands',bulkApprove:false,waiting:cards.filter(c=>c.status==='pending').length,members:cards.map(c=>({...c,text:c.payload.run}))});
  window.fetch=async(url,init={})=>{
   const body=init.body?JSON.parse(init.body):null;window.calls.push({url,body});
   let data={ok:true,result:[],providers:[],agents:[],items:[],workspaces:[],templates:[]};
   const action=url==='/api/session-files'?body?.action:null;
   if(url==='/api/commands')data=registry;
   else if(url==='/api/universal/desktop-access')data={ok:true,admitted:true,state:'admitted',subject:'fixture'};
   else if(url==='/api/universal/session')data={token:'fixture',csrf:'fixture'};
   else if(action==='initial')data={ok:true,document:blank,path:'C:/isolated/blank.archhub'};
   else if(action==='open')data={ok:true,document:window.structuredClone(window.scattered),path:body.path};
   else if(action==='validate')data={ok:true,document:body.document};
   else if(action==='catalogue')data={ok:true,items:[],sessions:[],directory:'mem'};
   else if(action==='solve')data={ok:true,results:{},solved:[],stale:[],ms:0};
   else if(action==='run'){
    window.retryStarted=true;await new Promise(resolve=>{window.finishRetry=resolve;});taskRows[0].outcome='';taskRows[0].status='DONE';taskRows[0].activity=[{id:'n2',status:'Done'}];
    data={ok:true,succeeded:true,results:{n2:{status:'Done',output:'retried'}}};
   }
   else if(action==='head')data={ok:true,revision:4};
   else if(action==='save'||action==='autosave')data={ok:true,path:body.path,revision:5,document:{...body.document,properties:{...body.document.properties,revision:5}}};
   else if(url==='/api/universal/workshop'){
    if(body.function==='listTasks')data={ok:true,result:taskRows};
    else if(body.function==='listLiveAgents')data={ok:true,result:window.taskRunning?[{id:'live-agent',name:'Claude',status:'working',task:'task-1'}]:[]};
    else if(body.function==='reassignTask'){
     window.retryStarted=true;await new Promise(resolve=>{window.finishRetry=resolve;});window.taskRunning=true;taskRows[0].status='WIP';taskRows[0].outcome='';taskRows[0].activity=[];data={ok:true,result:taskRows[0]};
    }
    else if(body.function==='listApprovals')data={ok:true,result:group?[grouped(),...cards]:cards};
    else if(body.function==='listWorkshopMessages')data={ok:true,result:{messages:[]}};
    else if(body.function==='openTaskGraph')data={ok:true,result:{id:'task-1',taskId:'task-1',path:'C:/isolated/task.archhub',title:'Scattered task',workflow:[],parameters:[],activity:[],messages:[]}};
    else if(body.function==='answerApproval'){
     const card=cards.find(c=>c.id===body.args[1]);
     if(closed){card.status='denied';data={ok:true,result:{ok:false,error:'This approval is closed.'}};}
     else if(fail&&card?.id==='ask-1')data={ok:true,result:{ok:false,error:'Command 1 refused'}};
     else {if(card)card.status='approved';data={ok:true,result:{ok:true,id:card?.id,status:'approved'}};}
    }
   }
   else if(url==='/api/universal/settings-action'&&body.function==='readHomeLayout')data={ok:true,result:{homeLayout:{width:300,collapsed:false,order:[],hidden:[],board:{v:1,cols:12,blocks:[{id:'sessions',type:'sessions',x:0,y:0,w:12,h:4,p:{}}]}}}};
   return {ok:true,status:200,headers:{get:()=>null},json:async()=>data};
  };
 },{registry,group,fail,missing,retryCase,closed,agentFailures,cardContext});
 for(const name of ['studio-authority.js','api.js'])await page.addScriptTag({content:script(name)});
 await page.evaluate(()=>window.ArchHubAPI.ready);
 for(const name of ['ui.jsx','answer-widgets.jsx','ds_home2.jsx','ds_workshop3.jsx','ds_library.jsx','ds_screens.jsx','context-menus.jsx'])await page.addScriptTag({content:script(name)});
 await page.addScriptTag({path:path.join(studio,'compiled/react-resizable-panels.js')});
 if(dock)await page.addScriptTag({content:script('dock.jsx')});
 await page.evaluate(()=>Object.assign(window.UI,{Workshop:()=>null,Settings:()=>null,Composer:()=>null,AccountIdentity:()=>null,BaboomSprite:()=>null,GraphProperties:()=>null,NodeRunPolicy:()=>null,MixedProperties:()=>null,CapabilityRows:()=>null}));
 if(dock)await page.evaluate(()=>{window.UI.HomeBoard=()=>React.createElement(React.Fragment,null,React.createElement('span',{'data-home-ready':''}),React.createElement(window.UI.DockWorkshop,{onShow:()=>{}}));});
 await page.addScriptTag({content:script('app.jsx')});
 try{await page.locator('[data-home-ready]').waitFor({state:'attached'});}catch(e){console.error(await page.locator('body').innerText());throw e;}
 return {page,errors};
}
const decisions=page=>page.evaluate(()=>window.calls.filter(c=>c.body?.function==='answerApproval'));
async function screenshot(page,name){fs.mkdirSync(proof,{recursive:true});await page.screenshot({path:path.join(proof,name+'.png')});}

test('select two of three irreversible requests, review exactly those summaries, and approve only those two',async t=>{
 const {page,errors}=await open(t);
 const boxes=page.locator('[data-approval-select]');assert.equal(await boxes.count(),3);
 await boxes.nth(0).check();await boxes.nth(2).check();
 await screenshot(page,'app-selected-home');
 await page.getByRole('button',{name:'Approve selected (2)',exact:true}).click();
 const dialog=page.getByRole('dialog');assert.match(await dialog.innerText(),/Approve 2 requests\?/);
 assert.match(await dialog.innerText(),/2 of them can't be undone:/);
 assert.equal(await dialog.locator('[data-approval-irreversible]').count(),2);
 assert.match(await dialog.innerText(),/Command 0/);assert.match(await dialog.innerText(),/Command 2/);assert.doesNotMatch(await dialog.innerText(),/Command 1/);
 await screenshot(page,'app-selected-confirm');await dialog.getByRole('button',{name:'Approve 2',exact:true}).click();
 await page.waitForFunction(()=>window.calls.filter(c=>c.body?.function==='answerApproval').length===2);
 assert.deepEqual((await decisions(page)).map(c=>c.body.args[1]),['ask-0','ask-2']);assert.deepEqual(errors,[]);
});
test('approval summary is one line and commands stay in a closed Show code disclosure',async t=>{
 const {page}=await open(t);const row=page.locator('[data-hbrow="approval:ask-0"]');
 assert.equal(await row.locator('[data-approval-summary]').innerText(),'Command 0');
 assert.ok(!(await row.innerText()).includes('echo 0'));
 const disclosure=row.locator('details');assert.equal(await disclosure.getAttribute('open'),null);
 await disclosure.locator('summary').click();assert.match(await row.innerText(),/echo 0/);
 await screenshot(page,'app-code');
});
test('a request without a reviewable payload never reaches its owner through bulk approval',async t=>{
 const {page}=await open(t,{missing:true});
 await page.getByRole('button',{name:'Approve all (2)',exact:true}).click();
 await page.getByRole('dialog').getByRole('button',{name:'Approve 2',exact:true}).click();
 await page.waitForFunction(()=>window.calls.filter(c=>c.body?.function==='answerApproval').length===2);
 assert.deepEqual((await decisions(page)).map(c=>c.body.args[1]),['ask-0','ask-2']);
});
test('Workshop dock shares selection, cancel, irreversible list, and owner decisions',async t=>{
 const {page,errors}=await open(t,{dock:true});
 await page.locator('[data-ws-approval="ask-0"] [data-approval-select]').check();
 await page.locator('[data-ws-approval="ask-2"] [data-approval-select]').check();
 await page.getByRole('button',{name:'Approve selected (2)',exact:true}).click();
 const dialog=page.getByRole('dialog');assert.equal(await dialog.locator('[data-approval-irreversible]').count(),2);
 await dialog.getByRole('button',{name:'Cancel',exact:true}).click();assert.equal((await decisions(page)).length,0);
 await page.getByRole('button',{name:'Approve selected (2)',exact:true}).click();await screenshot(page,'app-dock-confirm');
 await page.getByRole('dialog').getByRole('button',{name:'Approve 2',exact:true}).click();
 await page.waitForFunction(()=>window.calls.filter(c=>c.body?.function==='answerApproval').length===2);
 assert.deepEqual((await decisions(page)).map(c=>c.body.args[1]),['ask-0','ask-2']);assert.deepEqual(errors,[]);
});
test('group header approves only its selected members',async t=>{
 const {page}=await open(t,{group:true});
 await page.locator('[data-hbgroupitem="ask-0"] [data-approval-select]').check();
 await page.locator('[data-hbgroupitem="ask-2"] [data-approval-select]').check();
 await page.locator('[data-hbgroupok="group-1"]').getByRole('button',{name:'Approve selected (2)',exact:true}).click();
 assert.equal(await page.getByRole('dialog').locator('[data-approval-irreversible]').count(),2);
 await page.getByRole('dialog').getByRole('button',{name:'Approve 2',exact:true}).click();
 await page.waitForFunction(()=>window.calls.filter(c=>c.body?.function==='answerApproval').length===2);
 assert.deepEqual((await decisions(page)).map(c=>c.body.args[1]),['ask-0','ask-2']);
});

test('three non-undoable cards: top Approve all is visible; cancel decides none; confirm uses each existing owner path',async t=>{
 const {page,errors}=await open(t);
 const button=page.locator('[data-home-approve-all]');assert.equal(await button.count(),1);
 await button.click();await page.getByRole('button',{name:'Cancel',exact:true}).waitFor();
 assert.match(await page.locator('[role="dialog"]').innerText(),/Approve 3 requests\?/);
 assert.match(await page.locator('[role="dialog"]').innerText(),/3 of them can't be undone:/);
 await screenshot(page,'confirm');await page.getByRole('button',{name:'Cancel',exact:true}).click();assert.equal((await decisions(page)).length,0);
 await screenshot(page,'home');await button.click();await page.getByRole('button',{name:'Approve 3',exact:true}).click();
 await page.waitForFunction(()=>window.calls.filter(c=>c.body?.function==='answerApproval').length===3);
 assert.deepEqual((await decisions(page)).map(c=>c.body.args),[0,1,2].map(i=>['ask','ask-'+i,'digest-'+i,'approve','']));assert.deepEqual(errors,[]);
});
test('non-undoable group has Approve all and confirms its members through single Approve',async t=>{
 const {page}=await open(t,{group:true});const button=page.locator('[data-hbgroupok="group-1"]');assert.equal(await button.count(),1);
 await button.click();await page.getByRole('dialog').getByRole('button',{name:'Approve 3',exact:true}).click();
 await page.waitForFunction(()=>window.calls.filter(c=>c.body?.function==='answerApproval').length===3);assert.equal((await decisions(page)).length,3);
});
test('partial refusal is reported and remaining requests are still approved',async t=>{
 const {page}=await open(t,{fail:true});await page.locator('[data-home-approve-all]').click();await page.getByRole('button',{name:'Approve 3',exact:true}).click();
 await page.getByText(/Command 1 refused/).waitFor();assert.equal((await decisions(page)).length,3);
});
test('opening scattered task renders project, host, filter, steps, results in order without saving; Save persists arrangement',async t=>{
 const {page,errors}=await open(t);await page.waitForTimeout(400);
 await page.evaluate(async()=>{window.calls=[];await window.ArchHubAPI.openTaskGraph('task-1');});
 await page.getByRole('button',{name:'Canvas',exact:true}).click();await page.locator('[data-graph-node="n4"]').waitFor();
 await page.waitForTimeout(700);
 const positions=await page.evaluate(()=>window.ArchHubAPI.getSnapshot().graph.nodes.map(n=>({id:n.id,x:n.x,y:n.y})));
 for(let i=1;i<positions.length;i++)assert.ok(positions[i].x>positions[i-1].x,JSON.stringify(positions));
 const rendered=await page.locator('[data-graph-node]').evaluateAll(nodes=>nodes.map(n=>({id:n.dataset.graphNode,x:n.getBoundingClientRect().x})).sort((a,b)=>a.id.localeCompare(b.id)));
 for(let i=1;i<rendered.length;i++)assert.ok(rendered[i].x>rendered[i-1].x,JSON.stringify(rendered));
 assert.equal(await page.evaluate(()=>window.calls.filter(c=>['save','autosave'].includes(c.body?.action)).length),0);
 await screenshot(page,'canvas');await page.evaluate(()=>window.ArchHubAPI.saveSession());
 const saved=await page.evaluate(()=>window.calls.find(c=>c.body?.action==='save').body.document);
 for(let i=1;i<saved.nodes.length;i++)assert.ok(saved.nodes[i].position.x>saved.nodes[i-1].position.x);assert.deepEqual(errors,[]);
});

test('a concurrently closed approval leaves Home immediately and stays absent after refresh',async t=>{
 const {page,errors}=await open(t,{closed:true});
 const row=page.locator('[data-hbrow="approval:ask-0"]');await row.locator('[data-hbok]').click();
 await page.getByText('This request already closed. Removed from Needs you.',{exact:true}).waitFor();
 assert.equal(await row.count(),0);await page.evaluate(()=>window.ArchHubAPI.listTasks());assert.equal(await row.count(),0);assert.deepEqual(errors,[]);
});
for(const retryCase of ['node','agent'])test('Retry '+retryCase+' failure executes its existing owner while Home shows running',async t=>{
 const {page,errors}=await open(t,{retryCase});const row=page.locator('[data-home-task="task-1"]');
 await row.getByRole('button',{name:'Retry',exact:true}).click();
 await page.waitForFunction(()=>window.retryStarted===true);
 assert.equal(await row.getAttribute('data-home-state'),'Running');
 assert.ok(await page.locator('[data-home-ready]').count(),'Retry keeps Home open');
 const calls=await page.evaluate(()=>window.calls);
 if(retryCase==='node')assert.ok(calls.some(c=>c.body?.action==='run'&&c.body.again===true&&c.body.roots?.includes('n2')));
 else {assert.ok(calls.some(c=>c.body?.function==='reassignTask'&&c.body.args[0]==='task-1'));assert.equal(calls.filter(c=>c.body?.function==='openTaskGraph').length,0);}
 await page.evaluate(()=>window.finishRetry());await page.waitForTimeout(100);assert.deepEqual(errors,[]);
});
test('agent and session failures stay outside Needs you while a founder question remains',async t=>{
 const {page,errors}=await open(t,{agentFailures:true});
 const needs=page.locator('[data-hbgrp="need"]');
 assert.equal(await needs.locator('[data-home-task="agent-failed"]').count(),0);
 assert.equal(await needs.locator('[data-home-task="session-failed"]').count(),0);
 assert.equal(await needs.locator('[data-home-task="question"]').count(),1);
 assert.equal(await page.locator('[data-home-task="agent-failed"]').count(),1);
 assert.equal(await page.locator('[data-home-task="session-failed"]').count(),1);assert.deepEqual(errors,[]);
});
for(const dock of [false,true])test((dock?'Workshop':'Home')+' approval cards show only supplied project, requester, effect, steps and reason',async t=>{
 const {page,errors}=await open(t,{cardContext:true,dock});
 const context=page.locator((dock?'[data-ws-approval="ask-0"]':'[data-hbrow="approval:ask-0"]')+' [data-approval-context]');
 assert.match(await context.innerText(),/Project: Tower/);assert.match(await context.innerText(),/Requested by: Builder · session-1/);
 assert.match(await context.innerText(),/Rename two wall tags · Revit Undo/);assert.match(await context.innerText(),/Resolve coordination/);
 assert.deepEqual(await context.locator('li').allTextContents(),['Read current tags','Rename the selected tags']);assert.deepEqual(errors,[]);
});
