const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {execFileSync} = require('node:child_process');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '../..'), studio = path.join(root, '01.APP/nodelang/studio');
const baseline = process.argv.includes('--baseline');
const source = process.env.HOME_SOURCE === '1' || !fs.existsSync(path.join(studio, 'compiled/ds_home2.js'));
function homeScript() {
  if (!source && !baseline) return fs.readFileSync(path.join(studio, 'compiled/ds_home2.js'), 'utf8');
  const Babel = {};
  vm.runInNewContext(fs.readFileSync(path.join(studio, 'vendor/babel.js'), 'utf8'), {exports:Babel,module:{exports:Babel}});
  const code = baseline ? execFileSync('git',['show','70798c553:11.ARCHHUB-APP/01.APP/nodelang/studio/ds_home2.jsx'],{cwd:root,encoding:'utf8'}) : fs.readFileSync(path.join(studio, 'ds_home2.jsx'), 'utf8');
  return Babel.transform(code, {presets:['react']}).code;
}
async function fixture(t, options = {}) {
  const browser = await chromium.launch({headless:true, executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'});
  t.after(() => browser.close());
  const page = await browser.newPage({viewport:{width:1440,height:1000}});
  page.setDefaultTimeout(5000);
  await page.setContent('<div id="root"></div>');
  await page.addStyleTag({path:path.join(studio,'style.css')});
  for (const name of ['react.js','react-dom.js']) await page.addScriptTag({path:path.join(studio,'vendor',name)});
  await page.evaluate(options => {
    window.events = [];
    const homeLayout = {hidden:[],order:[],board:{v:3,blocks:[
      {id:'sessions',type:'sessions',w:3,h:4,p:{}}, {id:'projects',type:'projects',w:1,h:4,p:{}}]}};
    window.state = {profile:{name:'Home test'},settings:[],graph:{nodes:[],wires:[]},approvals:options.approvals || [],graphs:options.graphs || [],approvedProjects:[],homeLayout,
      tasks:[{id:'failed',title:'Agent failure',status:'IN REVIEW',project:'Tower',workspace:'tower',progress:{step:'failed'}},
        {id:'review',title:'Review output',status:'IN REVIEW',project:'Tower',workspace:'tower'},
        {id:'queued',title:'Queued work',status:'PLANNED',project:'Tower',workspace:'tower'}],
      workspaces:[{id:'tower',name:'Tower',label:'Tower',removable:true},{id:'protected',name:'Protected',label:'Protected',removable:false}, {name:'Unidentified',label:'Unidentified'}, {id:'empty',folder:'C:/Empty project',privacy:'internal',profile:'office',name:'Empty project',label:'Empty project',removable:true}]};
    const listeners = new Set();
    const publish = patch => {window.state = {...window.state,...patch}; listeners.forEach(fn=>fn());};
    window.ArchHubAPI = {
      executeAction:(id,context,event) => typeof context === 'function' ? context(event) : context?.handler?.(event),
      sameSessionPath:(a,b)=>a===b,sessionPathKey:p=>p||'',getSnapshot:()=>window.state,bulkApprovable:cards=>cards.filter(c=>c.status==='pending'),
      readHomeLayout:async()=>({homeLayout}),listSessionModel:async()=>({groups:[]}), addWorkspace:async input=>{window.events.push(['addWorkspace',input]);publish({workspaces:[...window.state.workspaces,{id:'empty',name:'Empty project',folder:input.folder}]});}, setSessionModel:async(path,fields)=>{window.events.push(['setSessionModel',path,fields]);publish({graphs:window.state.graphs.map(row=>row.path===path?{...row,...fields}:row)});}, refreshLibraryPorts:async()=>({}), decline:async id=>window.events.push(['decline',id]), approveAll:async()=>window.events.push(['approveAll']),refreshCommunity:async()=>({}),
      readApprovals:async()=>({}),readTaskPreview:async()=>null,setHomeLayout:async layout=>publish({homeLayout:layout}),
      archiveTask:async id=>{window.events.push(['archiveTask',id]);publish({tasks:window.state.tasks.map(t=>t.id===id?{...t,status:'ARCHIVED'}:t)});return {ok:true};},
      removeWorkspace:async id=>{window.events.push(['removeWorkspace',id]);publish({workspaces:window.state.workspaces.filter(w=>w.id!==id)});return {ok:true};},
      removeGraph:async id=>{window.events.push(['removeGraph',id]);return {ok:true};}
    };
    const Btn = ({children,p,sm,plain,ghost,...props}) => React.createElement('button',props,children);
    window.AHIcon = () => null;
    window.UI = {Btn,taskRowReason:()=>'',useAction:()=>({state:'loaded',run:fn=>fn()}),
      useApprovalSelection:()=>({tick:()=>null,buttons:(cards,props)=>React.createElement(Btn,{...props,onClick:()=>window.ArchHubAPI.approveAll()},'Approve all')}),
      ApprovalDescription:({card})=>React.createElement('span',null,card.payload?.what||card.title),
      useData:()=>React.useSyncExternalStore(fn=>{listeners.add(fn);return()=>listeners.delete(fn);},()=>window.state),
      useApp:()=>({act:fn=>fn(),show:(...args)=>window.events.push(['show',...args]),setToast:toast=>{window.lastToast=toast;},go:()=>{}}),
      Av:()=>React.createElement('span',{className:'av','aria-hidden':true},'A'),Composer:()=>null,officeRules:()=>[],communityWorkflows:()=>[],productLabel:x=>x};
  }, options);
  await page.addScriptTag({content:homeScript()});
  await page.evaluate(()=>window.ReactDOM.createRoot(document.getElementById('root')).render(React.createElement(window.UI.HomeBoard)));
  await page.locator('[data-home-board]').waitFor();
  const proof = path.resolve(root,'../_WIP/proof');
  fs.mkdirSync(proof,{recursive:true});
  await page.screenshot({path:path.join(proof,baseline?'home-before.png':'home-after.png'),fullPage:true});
  return page;
}
test('Home Needs you excludes agent failures while retaining their ordinary session row',async t=>{
  const page = await fixture(t);
  assert.equal(await page.locator('[data-hbgrp="need"] [data-hbrow="failed"]').count(),0);
  assert.equal(await page.locator('[data-hbrow="failed"]').count(),1);
  assert.equal(await page.locator('[data-hbgrp="need"] [data-hbrow="review"]').count(),1);
  assert.match(await page.locator('[data-home-status]').innerText(),/1 need you/);
});
test('Home offers archive Delete for rows and all registered projects, and New project',async t=>{
  const page = await fixture(t);
  await page.locator('[data-hbrow="queued"]').getByRole('button',{name:'Delete Queued work',exact:true}).click();
  assert.equal(await page.locator('[data-hbrow="queued"]').count(),0);
  assert.deepEqual(await page.evaluate(()=>window.events.find(e=>e[0]==='archiveTask')),['archiveTask','queued']);
  await page.locator('[data-hbproj="Empty project"]').getByRole('button',{name:'Delete Empty project',exact:true}).click();
  assert.equal(await page.locator('[data-hbproj="Empty project"]').count(),0);
  assert.deepEqual(await page.evaluate(()=>window.events.find(e=>e[0]==='removeWorkspace')),['removeWorkspace','empty']);
  await page.getByRole('button',{name:'New project',exact:true}).first().click();
  assert.deepEqual(await page.evaluate(()=>window.events.find(e=>e[0]==='show')),['show','Workspaces',{newProject:true}]);
});


test('Approval rows never offer Delete and retain the dedicated approval actions', async t=>{
  const page=await fixture(t,{approvals:[{id:'held-request',title:'Write a file',status:'pending',payload:{what:'Write a file'}}]});
  const row=page.locator('[data-hbrow="approval:held-request"]');
  await row.waitFor();
  assert.equal(await row.getByRole('button',{name:/^Delete /}).count(),0);
  assert.equal(await page.getByRole('button',{name:'New project',exact:true}).count()>0,true);
  await page.locator('[data-home-approve-all]').click();
  assert.deepEqual(await page.evaluate(()=>window.events),[['approveAll']]);
});

test('Project Delete disables protected and unidentified rows and offers folder registration Undo',async t=>{
  const page=await fixture(t);
  assert.equal(await page.getByRole('button',{name:'Delete Protected',exact:true}).isDisabled(),true);
  assert.equal(await page.getByRole('button',{name:'Delete Unidentified',exact:true}).isDisabled(),true);
  await page.getByRole('button',{name:'Delete Empty project',exact:true}).click();
  assert.equal(await page.evaluate(()=>window.lastToast.label),'Undo');
  await page.evaluate(()=>window.lastToast.action());
  await page.locator('[data-hbproj="Empty project"]').waitFor();
  assert.deepEqual(await page.evaluate(()=>window.events.find(e=>e[0]==='addWorkspace')),['addWorkspace',{folder:'C:/Empty project',privacy:'internal',profile:'office'}]);
});

test('Archived workflow Restore remains available on Home after reload',async t=>{
  const page=await fixture(t,{graphs:[{id:'workflow',path:'C:/Work/Workflow.archhub',title:'Workflow',kind:'workflow',state:'archived'}]});
  await page.getByText('Archived workflows (1)',{exact:true}).click();
  await page.getByRole('button',{name:'Restore Workflow',exact:true}).click();
  await page.getByRole('button',{name:'Delete Workflow',exact:true}).waitFor();
  assert.deepEqual(await page.evaluate(()=>window.events.find(e=>e[0]==='setSessionModel')),['setSessionModel','C:/Work/Workflow.archhub',{state:'open'}]);
});
