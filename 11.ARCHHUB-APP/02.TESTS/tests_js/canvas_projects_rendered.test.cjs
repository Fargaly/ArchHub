'use strict';
module.paths.push('C:/Users/fargaly/00.ARCHUB/10.PRODUCT/11.ARCHHUB-APP/node_modules');
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {transformSync}=require('esbuild'),{chromium}=require('playwright'),xyflow=require('./studio_xyflow.cjs');
const studio=path.resolve(__dirname,'../../01.APP/nodelang/studio'),proof=path.resolve(__dirname,'../../../_WIP/proof');
const baseline=process.env.CANVAS_PROJECTS_BASELINE==='1';
const read=name=>baseline?require('node:child_process').execFileSync('git',['show','70798c553:11.ARCHHUB-APP/01.APP/nodelang/studio/'+name],{cwd:path.resolve(studio,'../../..'),encoding:'utf8',maxBuffer:4e6}):fs.readFileSync(path.join(studio,name),'utf8');
const script=name=>!baseline&&process.env.CANVAS_PROJECTS_SOURCE!=='1'?fs.readFileSync(path.join(studio,'compiled',name.replaceAll('/','-').replace('.jsx','.js')),'utf8'):transformSync(read(name),{loader:'jsx'}).code;
const node=(id,i)=>({id,title:'Node '+id,kind:'Input',x:100+i*360,y:100,parent:null,children:[],status:'Done',params:{},defaults:{},inputs:[{id:'in',name:'Input',type:'text'}],outputs:[{id:'out',name:'Output',type:'text'}]});
const fixture=()=>({id:'fixture',name:'Socket alignment',nodes:[node('a',0),node('b',1)],wires:[{id:'wire',from:'a',to:'b',fromPort:'out',toPort:'in',type:'text'}]});
const typedFixture=()=>{
 const g=fixture();g.nodes[0].outputs.push({id:'list',name:'Numbers',type:'number',list:true},{id:'event',name:'Finished',type:'event'});g.nodes[1].inputs.push({id:'list',name:'Numbers',type:'number',list:true},{id:'event',name:'Start',type:'event'});
 g.wires.push({id:'list-wire',from:'a',to:'b',fromPort:'list',toPort:'list',type:'number',list:true},{id:'event-wire',from:'a',to:'b',fromPort:'event',toPort:'event',type:'event'});return g;
};
const specializedFixture=()=>{
 const g=typedFixture();
 g.nodes.push({...node('parameter',2),type:'param.value',params:{value:1},pure:true,inputs:[],outputs:[{id:'value',name:'Value',type:'number'}],parameterSchema:[{key:'value',type:'number',editable:true}]});
 g.nodes.push({...node('dataset',3),title:'Records',dataset:{fields:[{id:'amount',name:'Amount',type:'number'}],records:[{cells:{amount:2}}]}});
 g.nodes.push({...node('field',4),column:{dataset:'Records',field:'amount',label:'number'},inputs:[],outputs:[{id:'value',name:'Amount',type:'number',list:true}]});
 g.nodes.push({...node('agent',5),agentStep:true,agentTask:'fixture-task',params:{status:'Done',vendor:'Codex'},inputs:[{id:'task',name:'Step',type:'event'}],outputs:[{id:'result',name:'Step',type:'event'}]});
 g.nodes.push({...node('session',6),type:'thing.session',fixed:true,inputs:[],outputs:[{id:'value',name:'task',type:'event'}]});
 g.nodes.forEach((n,i)=>{n.x=100+i%3*360;n.y=100+Math.floor(i/3)*360;});
 g.nodes[1].inputs.push({id:'number',name:'Value',type:'number'},{id:'field',name:'Field',type:'number',list:true},{id:'agent',name:'Agent',type:'event'},{id:'session',name:'Session',type:'event'});
 g.wires.push({id:'parameter-wire',from:'parameter',to:'b',fromPort:'value',toPort:'number',type:'number'},{id:'field-wire',from:'field',to:'b',fromPort:'value',toPort:'field',type:'number',list:true},{id:'agent-wire',from:'agent',to:'b',fromPort:'result',toPort:'agent',type:'event'},{id:'session-wire',from:'session',to:'b',fromPort:'value',toPort:'session',type:'event'});return g;
};
async function mount(t,graph,{flow=false}={}){
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});t.after(()=>browser.close());
 const page=await browser.newPage({viewport:{width:1496,height:960}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/*',r=>r.fulfill({contentType:'text/html',body:'<div id="root" style="display:grid;height:100vh"></div>'}));await page.goto('http://canvas-projects.test/');
 await page.addStyleTag({content:xyflow.css()+read('style.css')+'html,body{margin:0;height:100%}'});
 for(const name of ['vendor/react.js','vendor/react-dom.js','xyflow','tokens.jsx','ds/index.jsx','icons.jsx','ui.jsx'])await page.addScriptTag({content:name==='xyflow'?xyflow.script():name.endsWith('.jsx')?script(name):read(name)});
 await page.evaluate(({graph,flow})=>{
  const R=window.React,h=R.createElement,Flow=window.ReactFlow.ReactFlow;window.ReactFlow.ReactFlow=props=>h(Flow,{...props,onInit:inst=>{window.fixtureFlow=inst;props.onInit?.(inst);}});
  const state={revision:1,graph,profile:{name:'Verifier'},tasks:[],liveAgents:[],approvals:[],providers:[],hosts:[],settings:[],workspaces:[],catalogue:[],templates:[],runs:[],mods:[]};window.fixtureState=()=>state;
  const api={refreshProjects:async()=>{},getSnapshot:()=>state,getNodeParameters:()=>[],getSessionPath:()=>'',setSetting:async()=>{},readApprovals:async()=>({effective:'Ask'}),hostPrograms:async()=>({programs:[]}),hostProgramState:async()=>({reachable:false}),connectorActions:async()=>({actions:[],connectors:[]})};
  window.UI={...window.UI,A:window.AH,D:window.AH_DS,api,Chip:({children})=>h('span',null,children),Empty:({children})=>h('p',null,children),useData:()=>state,useApp:()=>window.fixtureApp,GraphProperties:()=>null,NodeRunPolicy:()=>null,MixedProperties:()=>null,CompositeParameters:()=>null,Av:()=>h('span'),homeTaskMessages:()=>[]};
  window.mountFixture=()=>{function App(){const [libraryOpen,setLibraryOpen]=R.useState(false),[selectedNodeId,setSelectedNodeId]=R.useState(null);window.fixtureApp={libraryOpen,setLibraryOpen,selectedNodeId,setSelectedNodeId,act:f=>Promise.resolve(f()),show(){},go(){},canvasTabs:{expanded:false,active:'fixture',tabs:[{id:'fixture',flow}]}};return h(window.UI.Canvas,{embedded:flow});}window.fixtureRoot=window.ReactDOM.createRoot(document.getElementById('root'));window.fixtureRoot.render(h(App));};
 },{graph,flow});
 for(const name of ['answer-widgets.jsx','ds_library.jsx','ds_screens.jsx'])await page.addScriptTag({content:script(name)});
 await page.evaluate(()=>window.mountFixture());try{await page.locator('[data-graph-node]').first().waitFor({timeout:5000});}catch(error){throw Error(JSON.stringify({errors,body:await page.locator('body').innerText()}));}await page.waitForTimeout(150);t.after(()=>assert.deepEqual(errors,[],'no browser errors'));return page;
}
async function endpoints(page){return page.evaluate(()=>[...document.querySelectorAll('[data-graph-wire]')].map(p=>{
 const matrix=p.getScreenCTM(),a=p.getPointAtLength(0).matrixTransform(matrix),b=p.getPointAtLength(p.getTotalLength()).matrixTransform(matrix),wire=window.fixtureState().graph.wires.find(w=>w.id===p.dataset.graphWire);
 const at=(id,side,port)=>{const handle=document.querySelector('.node-canvas[data-flow]')?document.querySelector('[data-graph-node="'+id+'"] [data-flow-socket="flow:'+side+'"]'):document.querySelector('[data-port-key="'+id+':'+side+':'+port+'"]'),shape=handle?.querySelector('[data-ds-socket]')?.firstElementChild||handle,r=shape?.getBoundingClientRect();return r?{x:r.x+r.width/2,y:r.y+r.height/2}:null;};
 const source=at(wire.from,'out',wire.fromPort),target=at(wire.to,'in',wire.toPort);return {id:p.dataset.graphWire,source,target,a:{x:a.x,y:a.y},b:{x:b.x,y:b.y},sourceError:source?Math.hypot(a.x-source.x,a.y-source.y):Infinity,targetError:target?Math.hypot(b.x-target.x,b.y-target.y):Infinity};
}));}
test('wire endpoints meet rendered socket centres within 2px at 50/100/200 percent',async t=>{
 const page=await mount(t,specializedFixture());await page.waitForFunction(()=>window.fixtureFlow&&document.querySelectorAll('[data-graph-wire]').length===7);const measurements=[];
 for(const zoom of [.5,1,2]){await page.evaluate(zoom=>window.fixtureFlow.setViewport({x:30,y:30,zoom}),zoom);await page.waitForTimeout(150);measurements.push({zoom,at:await endpoints(page)});}
 fs.mkdirSync(proof,{recursive:true});const label=baseline?'before':'after';await page.screenshot({path:path.join(proof,label+'-wire-sockets.png')});fs.writeFileSync(path.join(proof,label+'-wire-sockets.json'),JSON.stringify(measurements,null,2));
 for(const {zoom,at} of measurements){assert.equal(at.length,7);for(const e of at)assert.ok(e.sourceError<=2&&e.targetError<=2,JSON.stringify({zoom,...e}));}
});
test('ordinary, agent, parameter and field node types use the shared card component',async t=>{
 const g=fixture();g.wires=[];g.nodes.push({...node('parameter',2),type:'param.value',params:{value:1},pure:true,inputs:[],outputs:[{id:'value',name:'Value',type:'number'}],parameterSchema:[{key:'value',type:'number',editable:true}]});
 g.nodes.push({...node('dataset',3),title:'Records',dataset:{fields:[{id:'amount',name:'Amount',type:'number'}],records:[{cells:{amount:2}}]}});
 g.nodes.push({...node('field',4),column:{dataset:'Records',field:'amount',label:'number'},inputs:[],outputs:[{id:'value',name:'Amount',type:'number',list:true}]});
 g.nodes.push({...node('agent',5),agentStep:true,agentTask:'fixture-task',params:{status:'Done',vendor:'Codex'},inputs:[{id:'task',name:'Step',type:'event'}],outputs:[{id:'result',name:'Step',type:'event'}]});
 g.nodes.push({...node('session',6),type:'thing.session',fixed:true,inputs:[],outputs:[{id:'value',name:'task',type:'event'}]});
 g.nodes.forEach((n,i)=>{n.x=100+i%3*360;n.y=100+Math.floor(i/3)*360;});
 const page=await mount(t,g),rendered=await page.locator('[data-graph-node]').evaluateAll(nodes=>nodes.map(n=>({id:n.dataset.graphNode,cards:[...n.querySelectorAll('[data-card-component]')].map(c=>c.dataset.cardComponent)})));
 await page.setViewportSize({width:1600,height:1400});await page.evaluate(()=>window.fixtureFlow.setViewport({x:30,y:30,zoom:1}));await page.waitForTimeout(150);fs.mkdirSync(proof,{recursive:true});await page.screenshot({path:path.join(proof,(baseline?'before':'after')+'-all-card-types.png')});
 fs.mkdirSync(proof,{recursive:true});fs.writeFileSync(path.join(proof,(baseline?'before':'after')+'-card-components.json'),JSON.stringify(rendered,null,2));assert.equal(rendered.length,g.nodes.length);for(const n of rendered)assert.deepEqual(n.cards,['Node'],JSON.stringify(n));
});
test('Flow view wire endpoints meet their smaller rendered socket centres at every zoom',async t=>{
 const page=await mount(t,fixture(),{flow:true});await page.waitForFunction(()=>window.fixtureFlow&&document.querySelector('[data-graph-wire]'));
 const measurements=[];for(const zoom of [.5,1,2]){await page.evaluate(zoom=>window.fixtureFlow.setViewport({x:30,y:30,zoom}),zoom);await page.waitForTimeout(150);measurements.push({zoom,at:await endpoints(page)});}
 fs.mkdirSync(proof,{recursive:true});const label=baseline?'before':'after';await page.screenshot({path:path.join(proof,label+'-flow-wire-sockets.png')});fs.writeFileSync(path.join(proof,label+'-flow-wire-sockets.json'),JSON.stringify(measurements,null,2));
 for(const {zoom,at} of measurements){assert.equal(at.length,1);for(const e of at)assert.ok(e.sourceError<=2&&e.targetError<=2,JSON.stringify({zoom,...e}));}
});
test('This PC cards flow down columns without a short card leaving a row-height hole',async t=>{
 const page=await mount(t,fixture());await page.setViewportSize({width:1920,height:1080});
 await page.evaluate(()=>{
  Object.assign(window.fixtureState(),{profile:{name:'Verifier',checking:false},dependencies:[],agents:[],connections:[],capabilities:[],pages:['Appearance'],settingsScope:'User',settingsDestination:{scope:'User'},keyboardCommands:[],sessionsFolder:'C:/fixture',runtimeParameters:{},update:{state:'idle',installed:'fixture'},router:{models:[],requests:[]}});
  const reads={refreshRouter:async()=>({models:[],requests:[]}),readHostAvailability:async()=>[],listAgentsWorking:async()=>[],listSessionModel:async()=>({groups:[]}),refreshSettingsControls:async()=>({}),readSessionsFolder:async()=>'C:/fixture',listWorkspaces:async()=>[],supportsAction:()=>true};
  window.UI.api=new Proxy({...window.UI.api,...reads},{get:(target,key)=>key in target?target[key]:async()=>({})});window.UI.Providers=()=>null;
 });
 for(const name of ['dependencies.jsx','ds_settings3.jsx'])await page.addScriptTag({content:script(name)});
 await page.evaluate(()=>{window.fixtureApp.settingsOrigin='home';window.fixtureRoot.render(window.React.createElement(window.UI.Settings,{page:'Appearance'}));});
 await page.locator('.sheet-columns > section').first().waitFor();await page.waitForTimeout(300);
 const boxes=await page.locator('.sheet-columns > section').evaluateAll(nodes=>nodes.map(n=>({title:n.querySelector('h2,h3')?.textContent,...n.getBoundingClientRect().toJSON()})));
 assert.ok(boxes.length>=4,'at least four actual This PC cards');
 const columns=[];for(const box of boxes){let column=columns.find(c=>Math.abs(c[0].x-box.x)<2);if(!column){column=[];columns.push(column);}column.push(box);}
 fs.mkdirSync(proof,{recursive:true});const label=baseline?'before':'after';await page.screenshot({path:path.join(proof,label+'-this-pc-columns.png')});fs.writeFileSync(path.join(proof,label+'-this-pc-columns.json'),JSON.stringify(boxes,null,2));
 assert.ok(columns.length>=2,'wide This PC uses columns');
 for(const column of columns){column.sort((a,b)=>a.y-b.y);for(let i=1;i<column.length;i++){const gap=column[i].top-column[i-1].bottom;assert.ok(gap>=0&&gap<=24,JSON.stringify({previous:column[i-1].title,next:column[i].title,gap}));}}
 await page.getByPlaceholder('Search, or ask where something is').fill('Theme');
 assert.equal(await page.locator('.sheet-columns').evaluate(n=>window.getComputedStyle(n).display),'none','search hides the complete This PC column layout');
});
