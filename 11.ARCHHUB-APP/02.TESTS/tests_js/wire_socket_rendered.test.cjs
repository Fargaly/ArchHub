'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {transformSync}=require('esbuild'),{chromium}=require('playwright'),xyflow=require('./studio_xyflow.cjs');
const studio=path.resolve(__dirname,'../../01.APP/nodelang/studio');
const read=name=>fs.readFileSync(path.join(studio,name),'utf8');
const script=name=>name.endsWith('.jsx')?transformSync(read(name),{loader:'jsx'}).code:read(name);
const port=id=>({id,name:id,type:'text'});
const node=(id,x,y)=>({id,title:id,kind:'Input',type:'input',x,y,parent:null,children:[],status:'Done',params:{},defaults:{},inputs:[],outputs:[]});

test('WIRESOCKET cables meet task, Project and ArchHub socket centres after layout and viewport changes',async t=>{
 const graph={id:'fixture',name:'Task canvas',nodes:[
  {...node('task',70,70),fixed:true,type:'thing.session',outputs:['value','parameters','tools','context','project folder','standard'].map(port)},
  {...node('agent',0,0),fixed:true,type:'thing.agent',params:{agent:'Codex'},outputs:[port('value')]},
  {...node('Project',430,100),outputs:[port('value')]},
  {...node('ArchHub',780,250),inputs:['project','agent','context'].map(port)}],wires:[
  {id:'agent-app',from:'agent',fromPort:'value',to:'ArchHub',toPort:'agent',type:'text'},
  {id:'project-app',from:'Project',fromPort:'value',to:'ArchHub',toPort:'project',type:'text'},
  {id:'context-app',from:'task',fromPort:'context',to:'ArchHub',toPort:'context',type:'text'}]};
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});t.after(()=>browser.close());
 const page=await browser.newPage({viewport:{width:1496,height:960}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/*',r=>r.fulfill({contentType:'text/html',body:'<div id="root" style="display:grid;height:100vh"></div>'}));await page.goto('http://wiresocket.test');
 await page.addStyleTag({content:xyflow.css()+read('style.css')+'html,body{margin:0;height:100%}'});
 for(const name of ['vendor/react.js','vendor/react-dom.js','xyflow','tokens.jsx','ds/index.jsx','icons.jsx','ui.jsx'])await page.addScriptTag({content:name==='xyflow'?xyflow.script():script(name)});
 await page.evaluate(graph=>{
  const R=window.React,h=R.createElement,Flow=window.ReactFlow.ReactFlow;window.ReactFlow.ReactFlow=props=>h(Flow,{...props,onInit:inst=>{window.fixtureFlow=inst;props.onInit?.(inst);}});
  let state={revision:1,graph,profile:{name:'Verifier'},tasks:[],liveAgents:[],approvals:[],providers:[],hosts:[],settings:[],workspaces:[],catalogue:[],templates:[],runs:[],mods:[]};
  const listeners=new Set();window.fixtureState=()=>state;
  const publish=()=>{state={...state,revision:state.revision+1};listeners.forEach(f=>f());};
  window.fixtureChange=fn=>{state.graph=fn(state.graph);publish();};
  const api={refreshProjects:async()=>{},getSnapshot:()=>state,getNodeParameters:()=>[],getSessionPath:()=>'',setSetting:async()=>{},readApprovals:async()=>({effective:'Ask'}),hostPrograms:async()=>({programs:[]}),hostProgramState:async()=>({reachable:false}),connectorActions:async()=>({actions:[],connectors:[]}),moveNodes:async positions=>window.fixtureChange(g=>({...g,nodes:g.nodes.map(n=>({...n,...positions[n.id]}))}))};
  window.ArchHubAPI=api;
  window.UI={...window.UI,A:window.AH,D:window.AH_DS,api,Chip:({children})=>h('span',null,children),Empty:({children})=>h('p',null,children),useData:()=>R.useSyncExternalStore(f=>{listeners.add(f);return()=>listeners.delete(f);},()=>state),useApp:()=>window.fixtureApp,GraphProperties:()=>null,NodeRunPolicy:()=>null,MixedProperties:()=>null,CompositeParameters:()=>null,Av:()=>h('span'),homeTaskMessages:()=>[]};
  window.mountFixture=()=>{function App(){const [libraryOpen,setLibraryOpen]=R.useState(false),[selectedNodeId,setSelectedNodeId]=R.useState(null);window.fixtureApp={libraryOpen,setLibraryOpen,selectedNodeId,setSelectedNodeId,act:f=>Promise.resolve(f()),show(){},go(){},canvasTabs:{expanded:false,active:'fixture',tabs:[{id:'fixture',flow:false}]}};return h(window.UI.Canvas);}window.ReactDOM.createRoot(document.getElementById('root')).render(h(App));};
 },graph);
 for(const name of ['answer-widgets.jsx','ds_library.jsx','ds_screens.jsx'])await page.addScriptTag({content:script(name)});
 await page.evaluate(()=>window.mountFixture());await page.locator('[data-graph-wire]').first().waitFor();
 await page.locator('.react-flow__pane').click({position:{x:15,y:15}});
 const samples=[];
 const check=async label=>{
  await page.waitForTimeout(120);
  const rows=await page.evaluate(()=>[...document.querySelectorAll('[data-graph-wire]')].map(p=>{
   const wire=window.fixtureState().graph.wires.find(w=>w.id===p.dataset.graphWire),matrix=p.getScreenCTM();
   const a=p.getPointAtLength(0).matrixTransform(matrix),b=p.getPointAtLength(p.getTotalLength()).matrixTransform(matrix);
   const at=(id,side,port)=>{if(id==='agent'){port=id+':'+port;id='task';}const handle=[...document.querySelectorAll('[data-port-key]')].find(e=>e.dataset.portKey===id+':'+side+':'+port),shape=handle?.querySelector('[data-socket-dot]')||handle?.querySelector('[data-ds-socket]')?.firstElementChild||handle,r=shape?.getBoundingClientRect();return r?{x:r.x+r.width/2,y:r.y+r.height/2}:null;};
   const source=at(wire.from,'out',wire.fromPort),target=at(wire.to,'in',wire.toPort);return {id:wire.id,source,target,sourceError:source?Math.hypot(a.x-source.x,a.y-source.y):Infinity,targetError:target?Math.hypot(b.x-target.x,b.y-target.y):Infinity};
  }));samples.push({label,rows});assert.equal(rows.length,await page.evaluate(()=>window.fixtureState().graph.wires.length));for(const r of rows)assert.ok(r.sourceError<=2&&r.targetError<=2,JSON.stringify({label,...r}));
 };
 for(const zoom of [1,1.5]){await page.evaluate(zoom=>window.fixtureFlow.setViewport({x:20,y:20,zoom}),zoom);await check('zoom '+zoom);assert.equal(await page.evaluate(()=>window.fixtureFlow.getViewport().zoom),zoom);}
 await page.evaluate(()=>window.fixtureFlow.setViewport({x:60,y:35,zoom:1}));await check('pan');
 await page.locator('[data-graph-node="task"]').evaluate(el=>el.style.height=el.offsetHeight+'px');
 await page.locator('[data-design="session.panel.agent"]').click();await check('expanded Agent at fixed height');
 await page.locator('[data-design="session.panel.agent"]').click();await check('collapsed Agent');
 const header=page.locator('[data-graph-node="Project"] .node-header'),before=await header.boundingBox();
 await header.dragTo(header,{sourcePosition:{x:60,y:12},targetPosition:{x:20,y:25}});await check('after drag');
 const after=await header.boundingBox();assert.ok(Math.hypot(after.x-before.x,after.y-before.y)>30,'node actually dragged');
 await page.evaluate(()=>window.fixtureFlow.setViewport({x:20,y:20,zoom:1.5}));await check('150 percent after drag');
 await page.evaluate(()=>window.fixtureFlow.setViewport({x:20,y:20,zoom:1}));
 await page.setViewportSize({width:1550,height:1000});await check('resized canvas');
 await page.evaluate(()=>window.fixtureChange(g=>({...g,nodes:g.nodes.map(n=>n.id==='ArchHub'?{...n,inputs:[{id:'new row',name:'new row',type:'text'},...n.inputs]}:n)})));await check('added row');
 // A saved wire can outlive a renderer's port list. Both named sockets must be shown.
 await page.evaluate(()=>window.fixtureChange(g=>({...g,wires:[...g.wires,{id:'missing-sockets',from:'task',fromPort:'saved output',to:'ArchHub',toPort:'saved input',type:'text'}]})));await check('missing sockets shown');
 assert.equal(await page.locator('[data-wire-fallback] .react-flow__handle').count(),2);
 await page.setViewportSize({width:1800,height:1050});await page.evaluate(()=>window.fixtureFlow.setViewport({x:20,y:20,zoom:1}));await check('screenshot at 100 percent');
 const cache=path.resolve(__dirname,'../../../.cache');fs.mkdirSync(cache,{recursive:true});await page.screenshot({path:path.join(cache,'wire-socket.png')});fs.writeFileSync(path.join(cache,'wire-socket-measurements.json'),JSON.stringify(samples,null,2));
 assert.deepEqual(errors,[]);console.log(JSON.stringify({states:samples.length,endpoints:samples.reduce((count,s)=>count+s.rows.length*2,0),maxError:Math.max(...samples.flatMap(s=>s.rows.flatMap(r=>[r.sourceError,r.targetError])))}));
});
