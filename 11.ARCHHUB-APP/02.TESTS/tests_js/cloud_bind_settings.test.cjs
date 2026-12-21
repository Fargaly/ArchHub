const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {chromium}=require('playwright');
const studio=path.resolve(__dirname,'../../01.APP/nodelang/studio');
test('Cloud model paths are visible, editable, cleared and reread on workspace change',async()=>{
 const cache=process.env.PLAYWRIGHT_BROWSERS_PATH||path.join(os.homedir(),'AppData/Local/ms-playwright');
 const full=fs.readdirSync(cache).filter(name=>/^chromium-\d+$/.test(name)).sort((a,b)=>Number(b.split('-').at(-1))-Number(a.split('-').at(-1)))[0];
 const browser=await chromium.launch({headless:true,executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE||path.join(cache,full,'chrome-win64/chrome.exe')});
 try {
  const page=await browser.newPage({viewport:{width:1440,height:1000}});
  page.setDefaultTimeout(5000);
  await page.route('**/*',route=>route.fulfill({contentType:'text/html',body:'<div id="root"></div>'}));
  await page.goto('http://cloudbind.test');
  for(const name of ['react.js','react-dom.js','babel.js'])await page.addScriptTag({path:path.join(studio,'vendor',name)});
  await page.evaluate(()=>{
   const listeners=new Set();
   window.fixture={profile:{},settings:[],hosts:[],agents:[],providers:[],connections:[],capabilities:[],pages:[],
    workspaces:[{id:'p1',name:'First',folder:'C:\\First'},{id:'p2',name:'Second',folder:'C:\\Second'}],activeWorkspace:'p1',
    workspaceHealth:{state:'ready'},graph:{workspaceIds:[]},settingsScope:'User',runtimeParameters:{}};
   window.update=values=>{window.fixture={...window.fixture,...values};listeners.forEach(fn=>fn());};
   window.bindings={p1:{cloud_paths:[],cloud_models:[]},p2:{cloud_paths:['BIM 360://Second/'],cloud_models:[]}};
   window.writes=[];
   window.ArchHubAPI={subscribe:fn=>{listeners.add(fn);return()=>listeners.delete(fn);},getSnapshot:()=>window.fixture,
    supportsAction:()=>true,refreshRouter:async()=>({models:[]}),readHostAvailability:async()=>[],listAgentsWorking:async()=>[],
    refreshSettingsControls:async()=>({}),readSessionsFolder:async()=>'',readWorkspaceAccess:async()=>({readOnlyWorkspaces:[]}),
    readWorkspaceCloudBindings:async()=>({workspaceCloudBindings:window.structuredClone(window.bindings)}),
    setWorkspaceCloudBindings:async(id,values)=>{window.writes.push({id,values});Object.assign(window.bindings[id],values);return {workspaceCloudBindings:window.structuredClone(window.bindings)};}};
  });
  for(const name of ['tokens.jsx','ds/index.jsx','icons.jsx','ui.jsx','ds_settings3.jsx']) {
   const content=await page.evaluate(source=>window.Babel.transform(source,{presets:['react']}).code,fs.readFileSync(path.join(studio,name),'utf8'));
   await page.addScriptTag({content});
  }
  await page.evaluate(()=>{
   for(const name of ['MemoryRules','Automations','HostSkills','SystemGraph','Providers'])window.UI[name]=()=>null;
   function Harness(){const u={go:()=>{},act:async fn=>fn(),show:()=>{},advanced:false,settingsOrigin:'home'};
    return React.createElement(window.UI.Ctx.Provider,{value:u},React.createElement(window.UI.Settings,{page:'Appearance'}));}
   window.ReactDOM.createRoot(document.getElementById('root')).render(React.createElement(Harness));
  });
  const field=page.getByRole('textbox',{name:'Cloud model paths',exact:true});
  await field.waitFor();
  assert.equal(await field.inputValue(),'');
  await field.fill('Autodesk Docs://Example/Models/\nBIM 360://Legacy/');
  await field.blur();
  await page.waitForFunction(()=>window.writes.length===1);
  assert.deepEqual(await page.evaluate(()=>window.writes[0]),{id:'p1',values:{cloud_paths:['Autodesk Docs://Example/Models/','BIM 360://Legacy/']}});
  await page.evaluate(()=>window.update({activeWorkspace:'p2'}));
  await page.waitForFunction(()=>document.querySelector('textarea[aria-label="Cloud model paths"]')?.value==='BIM 360://Second/');
  await field.fill('');await field.blur();
  await page.waitForFunction(()=>window.writes.length===2);
  assert.deepEqual(await page.evaluate(()=>window.bindings.p2.cloud_paths),[]);
 } finally {await browser.close();}
});
