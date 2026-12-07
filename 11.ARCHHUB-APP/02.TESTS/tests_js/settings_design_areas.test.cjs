// Exercises the real Settings component, shared controls and action registry in a disposable browser.
const {test}=require('node:test');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const {chromium}=require('playwright'),{transformSync}=require('esbuild');
const root=path.resolve(__dirname,'../..');
const studio=path.join(root,'01.APP/nodelang/studio');
function panelsScript(){
 const built=path.join(studio,'compiled/react-resizable-panels.js');
 if(fs.existsSync(built))return fs.readFileSync(built,'utf8');
 const shim='window.jsxRuntime=window.jsxRuntime||{Fragment:React.Fragment,jsx:function(t,p,k){return React.createElement(t,k===undefined?p:Object.assign({},p,{key:k}));}};window.jsxRuntime.jsxs=window.jsxRuntime.jsx;\n';
 const head=shim+'(function(){var module={exports:{}},exports=module.exports,require=function(n){if(n===\'react\')return React;'
  +'if(n===\'react/jsx-runtime\')return window.jsxRuntime;throw new Error(\'Unbundled module: \'+n);};\n';
 const pkg=path.dirname(require.resolve('react-resizable-panels/package.json',{paths:[root,process.env.ARCHHUB_NODE_MODULES&&path.dirname(process.env.ARCHHUB_NODE_MODULES)].filter(Boolean)}));
 return head+fs.readFileSync(path.join(pkg,'dist/react-resizable-panels.cjs'),'utf8')+'\n;window.ReactResizablePanels=module.exports;})();\n';
}
function executable(){
 const cache=process.env.PLAYWRIGHT_BROWSERS_PATH||path.join(os.homedir(),'AppData/Local/ms-playwright');
 const full=fs.existsSync(cache)&&fs.readdirSync(cache).filter(name=>/^chromium-\d+$/.test(name)).sort((a,b)=>Number(b.split('-').at(-1))-Number(a.split('-').at(-1)))[0];
 return process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE||(process.platform==='win32'&&full?path.join(cache,full,'chrome-win64/chrome.exe'):undefined);
}
async function mount(page,profile,extra){
 await page.route('**/*',route=>route.fulfill({contentType:'text/html',body:'<meta charset="utf-8"><div id="root"></div>'}));
 await page.goto('http://settings-review.test');
 await page.addStyleTag({path:path.join(studio,'style.css')});
 await page.addStyleTag({content:'html,body,#root{height:100%;margin:0}'});
 for(const name of ['react.js','react-dom.js'])await page.addScriptTag({path:path.join(studio,'vendor',name)});
 await page.evaluate(({profile,extra})=>{
  window.fixture={profile,settings:[],dependencies:[],hosts:[],agents:[],providers:[],workspaces:[{id:'example',name:'Example workspace',folder:'C:\\Example',path:'C:\\Example',available:true}],activeWorkspace:'example',workspaceHealth:{state:'ready'},graph:{workspaceIds:[]},connections:[],capabilities:[],pages:['Account','Appearance','Workshop','Privacy'],settingsScope:'User',settingsDestination:{scope:'User',workspace:'example',session:'fixture'},keyboardCommands:[{id:'keyboard.save',label:'Save workflow',contexts:['canvas'],value:'Ctrl S'}],sessionsFolder:'Sessions',runtimeParameters:{},update:{state:'idle',installed:'fixture-build',available:null},router:{default_model:'free',models:['free','other'],fallback_models:[],requests:[],free_first:true,live_agents:{complete:true,processes:[]}},...extra};
  window.writes=[];const listeners=new Set();
  window.ArchHubAPI={subscribe:f=>{listeners.add(f);return()=>listeners.delete(f);},getSnapshot:()=>window.fixture,supportsAction:()=>true,
   refreshRouter:async()=>({default_model:'free',models:['free','other'],fallback_models:[],requests:[],free_first:true}),readHostAvailability:async()=>[],listAgentsWorking:async()=>{
     if(!extra?.holdAgentRead)return [];
     await new Promise(resolve=>{window.releaseAgentRead=resolve;});
     window.fixture={...window.fixture,agents:[{id:'qa',name:'QA Agent',presence:'working',status_text:'Working'}]};
     listeners.forEach(f=>f());return window.fixture.agents;
   },listSessionModel:async()=>({groups:[{sessions:extra?.pickerSessions||[]}]}),refreshSettingsControls:async()=>({}),readSessionsFolder:async()=> 'Sessions',
   setSetting:async(id,value)=>{window.writes.push({id,value});window.fixture={...window.fixture,settings:window.fixture.settings.map(r=>r.id===id?{...r,value}:r)};listeners.forEach(f=>f());return {ok:true};},
  };
  window.ArchHubAPI.setKeybinding=async(id,value,destination)=>{
   const keyboardCommands=window.fixture.keyboardCommands.map(row=>row.id===id?{...row,value,changed:true}:row);
   window.writes.push({id,value,destination});window.fixture={...window.fixture,keyboardCommands};listeners.forEach(f=>f());
   return {keyboardCommands};
  };
  window.ArchHubAPI.resetSetting=async id=>window.ArchHubAPI.setSetting(id,window.fixture.settings.find(row=>row.id===id).default);
  window.ArchHubAPI.setSettingsScope=async scope=>{window.writes.push({scope});return {ok:true};};
  window.ArchHubAPI.exposeSettingsPage=async page=>{window.writes.push({page});return {ok:true};};
  window.ArchHubAPI.setRouterSettings=async router=>{window.writes.push({router});return {default_model:router.default_model||'free',models:['free','other'],fallback_models:[],requests:[],free_first:true};};
  let permissions={runMode:'Ask first',runModes:['Ask first','Accept edits','Plan only'],tools:{},toolModes:['Ask','Allow','Deny']};
  window.ArchHubAPI.readPermissions=async()=>permissions;
  window.ArchHubAPI.setPermissions=async values=>{window.writes.push({permissions:values});permissions={...permissions,...values};return permissions;};
  let approvals={modes:['Ask me','Run, ask for risky','Run without asking','Plan only'],selectedMode:'Ask me',locked:false,canLock:true,alwaysAllow:[]};
  window.ArchHubAPI.readApprovals=async()=>approvals;
  window.ArchHubAPI.setApprovals=async(level,mode)=>{window.writes.push({approvals:[level,mode]});approvals={...approvals,selectedMode:mode};return approvals;};
  // Owner reads on pages this test only opens (Updates, Library, ...) resolve empty; writes stay recorded above.
  window.ArchHubAPI=new Proxy(window.ArchHubAPI,{get:(target,key)=>key in target||typeof key!=='string'?target[key]:async()=>({})});
 },{profile,extra});
 for(const name of ['tokens.jsx','ds/index.jsx','icons.jsx','ui.jsx','dependencies.jsx','ds_settings3.jsx']){
  const file=path.join(studio,name);
  // Settings reads the provider owner at load; its own file is not part of this fixture.
  if(name==='ds_settings3.jsx')await page.evaluate(()=>{window.UI.Providers=()=>React.createElement('p',null,'Providers owner');});
  await page.addScriptTag({content:transformSync(fs.readFileSync(file,'utf8'),{loader:'jsx'}).code});
 }
 await page.evaluate(()=>{
  for(const name of ['MemoryRules','Automations','HostSkills','Providers','Social','Access','Colleagues','Brain','Meetings','ModelReview','Watcher','Xray'])window.UI[name]=()=>React.createElement('p',null,name+' owner');
  function Harness(){const [page,setPage]=React.useState('Account');const [advanced,setAdvanced]=React.useState(false);const [homeInspector,setHomeInspector]=React.useState(null);const [dialog,setDialog]=React.useState('');
   const u={homeInspector,setHomeInspector,setSelectedNodeId:()=>{},openSavedSession:async path=>{window.openedPath=path;setPage('canvas');return {ok:true};},go:route=>{window.lastRoute=route;if(route.startsWith('settings/'))setPage(route.slice(9));},act:async fn=>fn(),show:k=>{window.lastShown=k;setDialog(k);},settingsOrigin:'home',advanced,setAdvanced};window.goSettings=u.go;
   return React.createElement(window.UI.Ctx.Provider,{value:u},page==='canvas' ? React.createElement(window.UI.Canvas,{active:true}) : React.createElement(window.UI.Settings,{key:page,page}),dialog==='Keyboard shortcuts'&&React.createElement('div',{role:'dialog','aria-label':dialog},React.createElement(window.UI.KeyboardSettings)));}
  window.ReactDOM.createRoot(document.getElementById('root')).render(React.createElement(Harness));
 });
}
async function openSettingsMenu(page){
 const menu=page.locator('details.sheet-tools-menu');
 if(!await menu.evaluate(node=>node.open))await menu.locator('summary').click();
 return menu;
}
test('Settings design areas, exact owner navigation, edits, reset and global Changed',async()=>{
 const browser=await chromium.launch({headless:true,executablePath:executable()});
 try{
  for(const width of [1440,900]){
   const page=await browser.newPage({viewport:{width,height:950}}),errors=[];
   page.setDefaultTimeout(6000);
   page.on('pageerror',e=>{errors.push(e.message);console.error('PAGEERROR',e.message);});
   await mount(page,{name:'Design reviewer',email:'review@example.test',signedIn:false,checking:false},{settings:[
    {id:'Projects.Angle precision',page:'Projects',group:'Units and precision',label:'Angle precision',type:'number',control:'range',min:0,max:3,default:1,value:1},
    {id:'Projects.Dates',page:'Projects',group:'Units and precision',label:'Dates',type:'choice',options:['DD/MM/YYYY','YYYY-MM-DD','MM/DD/YYYY'],default:'DD/MM/YYYY',value:'DD/MM/YYYY'},
    {id:'Projects.Area',page:'Projects',group:'Units and precision',label:'Area',type:'choice',options:['m²','ft²'],default:'m²',value:'m²'},
    {id:'Projects.Area precision',page:'Projects',group:'Units and precision',label:'Area precision',type:'number',control:'range',min:0,max:3,default:2,value:2},
    {id:'Projects.Length',page:'Projects',group:'Units and precision',label:'Length',type:'choice',options:['Millimetres','Centimetres','Metres','Feet and inches'],default:'Millimetres',value:'Millimetres'},
    {id:'Projects.Length precision',page:'Projects',group:'Units and precision',label:'Length precision',type:'number',control:'range',min:0,max:3,default:0,value:0},
    {id:'Appearance.Theme',page:'Appearance',group:'Theme and colour',label:'Theme',type:'enum',options:['Dark','Light','System'],value:'Dark',default:'Dark'},
    {id:'Appearance.Text scale',page:'Appearance',group:'Size and density',label:'Text scale',type:'number',value:110,default:100},
    {id:'Workshop.Keep messages',page:'Workshop',group:'Messages',label:'Keep messages',description:'Conversation retention',type:'number',value:20,default:10},
    {id:'Privacy.Review',page:'Privacy',group:'Privacy',label:'Review before sharing',type:'boolean',value:true,default:true},
    {id:'Advanced.Limit',page:'Advanced',group:'Budgets',label:'Call limit',type:'number',value:30,default:20,advanced:true},
    {id:'Appearance.Node radius',page:'Appearance',group:'Canvas',label:'Node radius',type:'number',value:6,default:6,advanced:true},
   ]});
   await page.locator('.sheet-columns:not([hidden])').waitFor();
   const nav=page.getByRole('navigation',{name:'Settings categories'});
   const expected=['Account','Projects','Agents','Connections','This PC'];
   assert.deepEqual(await nav.getByRole('button').evaluateAll(nodes=>nodes.map(n=>n.getAttribute('aria-label'))),expected,'at most five Settings pages');
   // Old menu entries open the canonical area's design card, with all its sibling cards.
   for(const [former,area,screen,heading] of [
    ['Look','This PC','Appearance','Theme and colour'],['You','This PC','Privacy','Workspaces and files'],
    ['System','This PC','System graph','Agents on this PC'],['Updates & About','This PC','Updates & About','The app'],
    ['Advanced','This PC','Advanced','Workspaces and files'],['Models','Agents','Agents','Models'],
    ['Permissions','Agents','Agents','What agents may do'],['Hooks','Agents','Agents','What agents may do'],
    ['Workshop','Agents','Agents','Workshop'],['Automations','Agents','Agents','Automations'],
    ['Library & Mods','Agents','Agents','Tools in the Library'],['BABOOM','Agents','Agents','BABOOM'],
    ['Brain','Account','Account','Brain and cloud sync'],['Providers','Connections','Connections','AI providers'],
    ['Social','Connections','Connections','Accounts']
   ]){
    await page.evaluate(route=>window.goSettings(route),'settings/'+former);
    const sheet=page.locator('[data-screen="settings/'+screen+'"]');
    await sheet.waitFor();
    assert.equal(await nav.locator('button[aria-current="page"]').getAttribute('aria-label'),area,former);
    const cards=sheet.locator('.sheet-columns > section[data-design-section]');
    assert.deepEqual(await cards.locator(':scope > header h3').allTextContents(),DESIGN_SECTIONS[area]);
    await page.waitForFunction(title=>{
      const card=[...document.querySelectorAll('.sheet-columns > section[data-design-section]')].find(c=>c.dataset.designSection===title);
      const rect=card?.querySelector('header')?.getBoundingClientRect();
      return rect&&rect.bottom>0&&rect.top<window.innerHeight;
    },heading);
   }
   // Dependencies is a section of Settings › This PC (one door), never a page of its own.
   await page.evaluate(()=>window.goSettings('settings/Dependencies'));
   await page.locator('[data-screen="settings/Dependencies"] section[data-design-section="Dependencies"]').waitFor();
   assert.equal(await nav.locator('[aria-current=page]').getAttribute('aria-label'),'This PC');
   assert.equal(await page.evaluate(()=>window.lastRoute),'settings/Dependencies','no route leaves Settings');
   // Models and Permissions open Agents' real owners, not Account; an edit reaches that owner.
   await page.evaluate(()=>window.goSettings('settings/Models'));
   await page.locator('[data-screen="settings/Agents"]').waitFor();
   assert.equal(await nav.locator('button[aria-current="page"]').getAttribute('aria-label'),'Agents');
   assert.equal(await page.getByRole('heading',{name:'Your identity',exact:true}).count(),0,'Models is not Account');
   await page.getByLabel('Default model',{exact:true}).selectOption('other');
   assert.deepEqual(await page.evaluate(()=>window.writes.at(-1)),{router:{default_model:'other'}});
   await page.evaluate(()=>window.goSettings('settings/Permissions'));
   await page.locator('[data-screen="settings/Agents"]').waitFor();
   assert.equal(await nav.locator('button[aria-current="page"]').getAttribute('aria-label'),'Agents');
   assert.equal(await page.getByRole('heading',{name:'Your identity',exact:true}).count(),0,'Permissions is not Account');
   // The design's Approvals card holds the run mode (D-057); a choice reaches the approval owner.
   await page.locator('[data-design-section="Approvals"] [role=group][aria-label="When an agent wants to change something"]').getByRole('button',{name:'Plan only',exact:true}).click();
   await page.waitForFunction(()=>JSON.stringify(window.writes.at(-1))===JSON.stringify({approvals:['Everywhere','Plan only']}));
   await page.evaluate(()=>window.goSettings('settings/Social'));
   await page.locator('[data-screen="settings/Connections"]').waitFor();
   await page.waitForFunction(()=>{
    const target=document.querySelector('[data-design-section="Accounts"] h3'),shell=document.querySelector('.settings-sheet');
    if(!target||!shell)return false;
    const r=target.getBoundingClientRect();
    return shell.getBoundingClientRect().top>=-1&&r.top>=-1&&r.bottom<=window.innerHeight;
   },null,{timeout:3000});
   // The design's Accounts card is its tiles only: no embedded Social media page (founder 2026-11-27).
   assert.equal(await page.locator('[data-design-section="Accounts"] details').count(),0,'no page embedded in Accounts');
   // Each page shows only its own rows.
   for(const [route,shown,hidden] of [['settings/Privacy','Privacy.Review','Workshop.Keep messages'],['settings/Look','Appearance.Theme','Workshop.Keep messages'],['settings/Updates & About','Privacy.Review','Workshop.Keep messages'],['settings/Workshop','Workshop.Keep messages','Privacy.Review'],['settings/Automations',null,'Workshop.Keep messages'],['settings/Hooks',null,'Workshop.Keep messages']]){
    await page.evaluate(r=>window.goSettings(r),route);
    await page.locator(`[data-screen="settings/${({'settings/Look':'Appearance','settings/Workshop':'Agents','settings/Automations':'Agents','settings/Hooks':'Agents'})[route]||route.slice(9)}"]`).waitFor();
    if(shown)assert.equal(await page.locator(`[data-setting="${shown}"]`).count(),1,shown+' on '+route);
    assert.equal(await page.locator(`[data-setting="${hidden}"]`).count(),0,hidden+' not on '+route);
   }
   await page.evaluate(()=>window.goSettings('settings/Account'));
   await nav.getByRole('button',{name:'Agents',exact:true}).click();
   const agentsMenu=await openSettingsMenu(page);
   await agentsMenu.getByRole('navigation',{name:'Agents pages'}).getByRole('button',{name:'Workshop',exact:true}).click();
   await page.locator('[data-screen="settings/Agents"]').waitFor();
   await page.getByLabel('Keep messages',{exact:true}).waitFor();
   await page.getByLabel('Search settings',{exact:true}).fill('where do I change message retention');
   await page.getByRole('listbox',{name:'Settings results'}).getByRole('option').first().waitFor();
   assert.match(await page.getByRole('listbox',{name:'Settings results'}).getByRole('option').first().innerText(),/Keep messages/);
   await page.getByLabel('Search settings',{exact:true}).press('Enter');
   await page.locator('[data-screen="settings/Agents"]').waitFor();
   assert.equal(await page.getByLabel('Search settings',{exact:true}).inputValue(),'');
   await page.getByLabel('Keep messages',{exact:true}).fill('25');
   assert.deepEqual(await page.evaluate(()=>window.writes.at(-1)),{id:'Workshop.Keep messages',value:25});
   await page.getByRole('button',{name:/^Changed(?: only)?(?: \d+)?$/}).first().click();
   assert.equal(await page.locator('[data-setting="Appearance.Text scale"]').count(),1,'changed results cross areas');
   assert.equal(await page.locator('[data-setting="Workshop.Keep messages"]').count(),1);
   assert.equal(await page.locator('[data-setting="Privacy.Review"]').count(),0);
   assert.equal(await page.getByRole('button',{name:'Open Workshop',exact:true}).isVisible(),false,'Changed hides non-setting panels');
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true,'page overflow '+JSON.stringify(await page.locator('*').evaluateAll(nodes=>nodes.filter(n=>n.getBoundingClientRect().right>window.innerWidth+1&&n.getBoundingClientRect().width).slice(0,8).map(n=>({tag:n.tagName,cls:n.className,width:n.getBoundingClientRect().width,right:n.getBoundingClientRect().right})))));
   assert.deepEqual(errors,[]);
   await page.getByRole('button',{name:'All',exact:true}).click();
   await nav.getByRole('button',{name:'This PC',exact:true}).click();
   await page.locator('[data-screen="settings/Appearance"]').waitFor();
   assert.equal(await page.locator('.sheet-page-heading h2').innerText(),'This PC');
   await page.getByRole('button',{name:'Light',exact:true}).click();
   assert.deepEqual(await page.evaluate(()=>window.writes.at(-1)),{id:'Appearance.Theme',value:'Light'});
   await page.getByRole('button',{name:'Reset Theme',exact:true}).click();
   assert.deepEqual(await page.evaluate(()=>window.writes.at(-1)),{id:'Appearance.Theme',value:'Dark'});
   const shortcut=page.getByRole('button',{name:'Change shortcut for Save workflow'});
   // Design: the Keyboard card has one row; Show all opens the shortcuts dialog.
   await page.locator('[data-row=shortcuts]').getByRole('button',{name:'Show all',exact:true}).click();
   await shortcut.click();
   await shortcut.press('Control+Shift+K');
   assert.deepEqual(await page.evaluate(()=>window.writes.at(-1)),{id:'keyboard.save',value:'Ctrl Shift K',destination:{scope:'User',workspace:'example',session:'fixture'}});
   await page.getByRole('navigation',{name:'On this page'}).getByRole('button').first().click();
   const tools=await openSettingsMenu(page);
   const hideAdvanced=tools.getByRole('button',{name:'Hide advanced',exact:true});
   if(await hideAdvanced.isVisible())await hideAdvanced.click();
   assert.equal(await page.locator('[data-setting="Appearance.Node radius"]').count(),0);
   await tools.getByRole('button',{name:'Show advanced',exact:true}).click();
   await page.getByLabel('Node radius',{exact:true}).waitFor();
   await tools.locator('summary').first().click();
   await page.getByRole('button',{name:'Put on Canvas',exact:true}).click();
   assert.deepEqual(await page.evaluate(()=>window.writes.at(-1)),{page:'Appearance'});
   const scope=(await openSettingsMenu(page)).getByLabel('Settings scope',{exact:true});
   const workspace=scope.locator('option[value=Workspace]');
   assert.equal(await workspace.evaluate(option=>option.matches(':disabled')),true,await workspace.evaluate(option=>option.outerHTML));
   await scope.focus();
   await scope.press('End');
   assert.equal(await scope.inputValue(),'User','keyboard selection must skip the unavailable workspace scope');
   assert.equal(await page.evaluate(()=>window.writes.some(row=>'scope' in row)),false);
   await tools.locator('summary').first().click();
   await nav.getByRole('button',{name:'Projects',exact:true}).click();
   await page.getByLabel('Length',{exact:true}).selectOption('Metres');
   await page.getByRole('button',{name:'Increase Length precision',exact:true}).click();
   assert.deepEqual(await page.evaluate(()=>window.writes.slice(-2)),[{id:'Projects.Length',value:'Metres'},{id:'Projects.Length precision',value:1}]);
   await page.getByRole('group',{name:'Area',exact:true}).getByRole('button',{name:'ft²',exact:true}).click();
   await page.getByRole('button',{name:'Increase Area precision',exact:true}).click();
   assert.deepEqual(await page.evaluate(()=>window.writes.slice(-2)),[{id:'Projects.Area',value:'ft²'},{id:'Projects.Area precision',value:3}]);
   await page.getByRole('button',{name:'Increase Angle precision',exact:true}).click();
   await page.getByLabel('Dates',{exact:true}).selectOption('YYYY-MM-DD');
   assert.deepEqual(await page.evaluate(()=>window.writes.slice(-2)),[{id:'Projects.Angle precision',value:2},{id:'Projects.Dates',value:'YYYY-MM-DD'}]);
   assert.deepEqual(errors,[]);
   console.log(JSON.stringify({width,areas:expected.length,wordSearch:true,keyboardJump:true,globalChanged:true,errors}));
   await page.close();
  }
 }finally{await browser.close();}
});


// Approved card titles, in their visible order in the binding design.
const DESIGN_SECTIONS={
 Account:['Account','Plan & access','Community','Social media','Brain and cloud sync'],
 Projects:['Project register','Units and precision','Office standard','Templates','Location','Revit worksharing','IFC and BCF','Print and PDF','CAD','File naming','CDE folders'],
 Agents:['Your agents','Models','Approvals','What agents may do','Workshop','Automations','Meetings','BABOOM','Tools in the Library'],
 Connections:['Programs','Accounts','Subscriptions','Tool servers (MCP)','Program options','AI providers','Phone and cloud','Network','Notifications'],
 'This PC':['Theme and colour','Size and density','Panels','Canvas','Keyboard','Agents on this PC','Workspaces and files','Privacy and keys','The app','Dependencies','System graph']
};
test('the five Settings pages show all 45 design cards in order with live owners and inert unwired controls',async()=>{
 assert.equal(Object.values(DESIGN_SECTIONS).flat().length,45);
 const browser=await chromium.launch({headless:true,executablePath:executable()});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:950}}),errors=[];
  page.setDefaultTimeout(6000);page.on('pageerror',e=>errors.push(e.message));
  await mount(page,{name:'Design reviewer',email:'review@example.test',signedIn:false,checking:false},{settings:[{id:'Privacy.Review',page:'Privacy',group:'Privacy',label:'Review before sharing',type:'boolean',value:true,default:true}]});
  const nav=page.getByRole('navigation',{name:'Settings categories'}),content=page.locator('.sheet-content');
  for(const [area,expected] of Object.entries(DESIGN_SECTIONS)){
   await nav.getByRole('button',{name:area,exact:true}).click();
   await page.locator('[data-screen="settings/'+(area==='This PC'?'Appearance':area)+'"]').waitFor();
   assert.deepEqual(await content.locator('section[data-design-section] > header h3').allTextContents(),expected,area+' exact card order');
   const soon=content.locator('[data-soon]');
   // An area may have no unsupported control (This PC's Put on Canvas now places the page, design gaps 15-17); any it has stays inert.
   assert.ok(await soon.evaluateAll(parts=>parts.every(node=>node.getAttribute('aria-disabled')==='true'&&node.querySelector('.soon-part[inert]'))),area+' unsupported controls must stay inert');
  }
  // The new doors open the existing owner screens.
  for(const [route,door,target] of [['Connections','Add a provider','My secrets']]){
   await page.evaluate(r=>window.goSettings(r),'settings/'+route);
   await page.locator(`[data-screen="settings/${route}"]`).waitFor();
   await page.evaluate(()=>{window.lastRoute=undefined;window.lastShown=undefined;});
   await page.locator('.sheet-content').getByRole('button',{name:door,exact:true}).click();
   assert.equal(await page.evaluate(()=>window.lastRoute||window.lastShown),target,door);
  }
  // Design: Theme and colour has no embedded page; the former Interface studio route opens that card's rows.
  await page.evaluate(()=>window.goSettings('settings/Account'));
  await page.evaluate(()=>window.goSettings('settings/Interface studio'));
  await page.locator('[data-screen="settings/Appearance"] [data-design-section="Theme and colour"]').waitFor();
  assert.equal(await page.locator('[data-design-section="Theme and colour"] details, [data-design-section="The app"] details').count(),0,'no inline page in Theme and colour or The app');
  // Former page routes open the card that holds their rows; the card shows only the design's rows, never the old page.
  for(const [former,area,card] of [['Meetings','Agents','Meetings'],['Model review','Agents','Models'],['Watcher','Agents','Automations'],
    ['X-RAY','Agents','Tools in the Library'],['Access','Account','Plan & access'],['Team','Account','Plan & access'],['Brain','Account','Brain and cloud sync'],
    ['Social','Connections','Accounts'],['Providers','Connections','AI providers']]){
   await page.evaluate(()=>window.goSettings('settings/Account'));
   await page.evaluate(r=>window.goSettings(r),'settings/'+former);
   await page.locator(`[data-screen="settings/${area}"]`).waitFor();
   const section=page.locator(`[data-design-section="${card}"]`);await section.waitFor();
   assert.equal(await section.locator('details.sheet-embed').count(),0,former+' embeds no page');
   assert.equal(await section.getByText(/ owner$/).count(),0,former+' mounts no page owner');
  }
  const settingsMenu=await openSettingsMenu(page);
  assert.equal(await settingsMenu.getByRole('button',{name:'Hide advanced',exact:true}).count(),1);
  // New project folders is a working workflow, not a whole-feature placeholder.
  await page.evaluate(()=>window.goSettings('settings/Projects'));
  await page.locator('[data-screen="settings/Projects"]').waitFor();
  assert.equal(await page.getByRole('group',{name:'New project folders. Coming soon: not built yet',exact:true}).count(),0,'no false placeholder');
  // The design opens New project as a dialog: the Workspaces dialog with its New project form open.
  await page.evaluate(()=>{window.lastShown=undefined;});
  await page.getByRole('button',{name:'Open New project',exact:true}).click();
  assert.equal(await page.evaluate(()=>window.lastShown),'Workspaces');
  // The form itself, as the dialog mounts it.
  await page.evaluate(()=>{const host=document.createElement('div');host.id='dialog-host';document.body.append(host);
   window.ReactDOM.createRoot(host).render(React.createElement(window.UI.Ctx.Provider,{value:{act:async fn=>fn(),show:()=>{},go:()=>{},confirm:()=>{},pickWorkspace:()=>{}}},React.createElement(window.UI.WorkspaceRows,{startNew:true})));});
  const folders=page.locator('#dialog-host').getByLabel('New project folders',{exact:true});
  await folders.waitFor();
  assert.equal(await folders.locator('option[value="ISO 19650 CDE tree"]').evaluate(o=>o.disabled),false,'the ISO tree is built from Settings › Projects › CDE folders');
  await folders.selectOption('Office project tree');
  await page.locator('#dialog-host').getByRole('button',{name:'Choose template folder',exact:true}).waitFor();
  assert.equal(await page.locator('#dialog-host').getByLabel('Project name',{exact:true}).count(),1,'registration fields stay separate in the New project form');
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({orderedDesignCards:43,areas:5,errors}));
  await page.close();
 }finally{await browser.close();}
});

test('search reveals a design-only advanced row across pages and an owner row stays editable',async()=>{
 const browser=await chromium.launch({headless:true,executablePath:executable()});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:950}});
  const errors=[];page.on('pageerror',error=>errors.push(error.message));
  await mount(page,{name:'Reviewer',signedIn:false,checking:false},{settings:[
   {id:'Appearance.Theme',page:'Appearance',label:'Theme',group:'Theme and colour',type:'enum',options:['Dark','Light','System'],value:'Dark',default:'Dark'},
  ]});
  const search=page.getByRole('textbox',{name:'Search settings'}),hits=page.getByRole('listbox',{name:'Settings results'});
  for(const [query,label,area,field] of [
    ['where do I find sampling breadth','Sampling breadth','Agents','topP'],
    ['thickness of wires','Wire width','Appearance','wire']
  ]){
   await search.fill(query);
   assert.match(await page.getByText(/^Found [0-9]+\. Enter goes to the first\./).innerText(), /Enter/);
   assert.ok((await hits.getByRole('option',{name:new RegExp(label)}).first().innerText()).includes(' › '));
   await hits.getByRole('option',{name:new RegExp(label)}).click();
   await page.locator('[data-screen="settings/'+area+'"]').waitFor();
   const row=page.locator('[data-row="'+field+'"]');
   await row.locator('[data-soon] .soon-part[inert]').waitFor();
   assert.equal(await row.evaluate(el=>document.activeElement===el),true,'keyboard focus follows the search result');
   assert.equal(await search.inputValue(),'');
  }
  await search.fill('Choose the application theme');
  await search.press('Enter');
  await page.locator('[data-row=theme]').getByRole('button',{name:'Light',exact:true}).click();
  assert.deepEqual(await page.evaluate(()=>window.writes),[{id:'Appearance.Theme',value:'Light'}]);
  assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});

test('Look uses the five design families and passes the actual workflow to the existing read-only Canvas',()=>{
 const React=require('react'),{renderToStaticMarkup}=require('react-dom/server'),vm=require('node:vm');
 const graph={id:'actual-workflow',scopeKey:'actual-workflow',name:'Opened workflow',nodes:[{id:'real-node',title:'Actual node'}],wires:[]};
 const settings=[['Theme','Theme and colour'],['Text scale','Size and density'],['Inspector width','Panels'],['Canvas grid','Canvas']].map(([label,group],i)=>({id:'Appearance.'+label,page:'Appearance',label,group,type:'text',value:String(i),default:String(i)}));
 const data={settings,graph,pages:['Appearance'],profile:{checking:false},runtimeParameters:{},hosts:[],agents:[],workspaces:[],connections:[],settingsScope:'User'};
 const calls=[];
 const plain=({children})=>React.createElement('div',null,children);
 const window={UI:{A:{},D:{Toggle:plain},productLabel:label=>label,api:{supportsAction:()=>false},useData:()=>data,useApp:()=>({}),useRegisteredActions:()=>({}),RegisteredActionStatus:()=>null,
  Btn:plain,Card:plain,Empty:plain,Heading:plain,Chip:plain,Providers:plain,Soon:plain,Ctx:React.createContext(null),
  SettingControl:({row})=>React.createElement('div',{'data-setting':row.id},row.label),settingOverridden:row=>row.default!==undefined&&JSON.stringify(row.value)!==JSON.stringify(row.default),
  Canvas:props=>{calls.push(props);return React.createElement('div',{'data-preview':props.preview.id});}},AHIcon:()=>null};
 vm.runInNewContext(transformSync(fs.readFileSync(path.join(studio,'ds_settings3.jsx'),'utf8'),{loader:'jsx'}).code,{window,React});
 const html=renderToStaticMarkup(React.createElement(window.UI.Settings,{page:'Appearance'}));
 for(const name of ['Theme and colour','Size and density','Panels','Canvas','Keyboard'])assert.ok(html.includes('<h3>'+name+'</h3>'),name);
 for(const row of settings)assert.equal(html.split('data-setting="'+row.id+'"').length-1,1,row.id+' has one editor');
 assert.equal(calls.length,1);assert.equal(calls[0].preview,graph);assert.equal(calls[0].embedded,true);assert.equal(calls[0].externalInspector,true);
 assert.ok(html.includes('inert=""'),'the live preview cannot edit or run the workflow');
 // Design keysDialog: Look's Keyboard card holds Show all, which opens the shortcuts editor as its own dialog.
 assert.ok(html.includes('Show all'),'the Keyboard card opens the shortcuts editor');
 assert.equal(typeof window.UI.KeyboardSettings,'function','the shortcuts dialog body is defined');
 data.graph={workspaceIds:[]};
 const empty=renderToStaticMarkup(React.createElement(window.UI.Settings,{page:'Appearance'}));
 assert.ok(empty.includes('Open a workflow to preview its real nodes here.'));
 assert.equal(calls.length,1,'an unloaded workflow does not mount a Canvas');
});

test('named project stays in Settings and a named file opens its own Session inspector',async()=>{
 const browser=await chromium.launch({headless:true,executablePath:executable()});
 try{
  const page=await browser.newPage({viewport:{width:1360,height:930}});page.setDefaultTimeout(6000);
  const pathB='/sessions/drawing-review.archhub';
  await mount(page,{name:'Reviewer'},{activeWorkspace:'office',workspaces:[{id:'office',name:'Office'},{id:'demo',name:'Demo Block',available:true}],pickerSessions:[{path:pathB,title:'Drawing set review'}],settingsScopes:{Workspace:true},graph:{id:'drawing',name:'Drawing set review',nodes:[],wires:[],workspaceIds:[]},catalogue:[],approvals:[],messages:[],workspacePolicies:{}});
  const xy=require('./studio_xyflow.cjs');
  await page.addScriptTag({content:xy.script()});
  await page.addScriptTag({content:panelsScript()});
  for(const file of ['ds_home2.jsx','ds_screens.jsx'])await page.addScriptTag({content:transformSync(fs.readFileSync(path.join(studio,file),'utf8'),{loader:'jsx'}).code});
  await page.evaluate(()=>{
   const a=window.ArchHubAPI;
   a.getSessionPath=()=>window.openedPath;a.sessionPathKey=p=>p;a.getSessionDocument=()=>({properties:{}});
   a.readSessionModel=async path=>{window.inspectedPath=path;return {members:[]};};a.sessionInputLinks=async()=>[];
   a.setSettingsScope=async(scope,destination,workspace)=>{
    window.writes.push({scope,destination,workspace});
    window.fixture={...window.fixture,activeWorkspace:workspace,settingsScope:scope,settingsDestination:{...destination,scope,workspace}};
    return {ok:true};
   };
  });
  const project=page.getByLabel('Which project');await project.click();await project.selectOption('demo');
  await page.getByRole('heading',{name:'Projects · Demo Block',exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.lastRoute),'settings/Projects');
  assert.equal(await page.evaluate(()=>window.writes.at(-1).workspace),'demo');
  const session=page.getByLabel('Which session');await session.click();await session.selectOption(pathB);
  await page.getByRole('complementary',{name:'Session settings'}).getByLabel('Done when').waitFor();
  assert.equal(await page.evaluate(()=>window.inspectedPath),pathB);
 }finally{await browser.close();}
});

test('dimensioned schedule keeps its warning, quantity and source measurement', async()=>{
 const browser=await chromium.launch({headless:true,executablePath:executable()});
 try{
  const page=await browser.newPage();
  await mount(page,{name:'Reviewer'}, {settings:[{id:'Projects.Length',value:'Metres'},{id:'Projects.Length precision',value:2}]});
  await page.evaluate(()=>{window.ReactResizablePanels={};});
  await page.addScriptTag({content:transformSync(fs.readFileSync(path.join(studio,'ds_screens.jsx'),'utf8'),{loader:'jsx'}).code});
  await page.evaluate(()=>{
   const result={columns:['length_mm','qty'],rows:[[1250,2]],warnings:['Two source rows were excluded']};
   window.rawSchedule=result;
   window.ReactDOM.createRoot(document.body.appendChild(document.createElement('section'))).render(window.React.createElement(window.UI.ResultPreview,{value:result}));
  });
  const preview=page.locator('section').filter({has:page.getByRole('columnheader',{name:'Length',exact:true})}).last();
  await preview.getByText('1.25 m',{exact:true}).waitFor();
  assert.deepEqual(await preview.locator('td').allTextContents(),['1.25 m','2']);
  assert.equal(await preview.locator('dd').innerText(),'Two source rows were excluded');
  assert.equal(await page.evaluate(()=>window.rawSchedule.rows[0][0]),1250);
 }finally{await browser.close();}
});

test('square-metre Revit fields display in project area units and preserve warnings and untyped values',async()=>{
 const browser=await chromium.launch({headless:true,executablePath:executable()});
 try{
  const page=await browser.newPage();
  await mount(page,{name:'Reviewer'},{settings:[{id:'Projects.Area',value:'ft²'},{id:'Projects.Area precision',value:3}]});
  await page.evaluate(()=>{window.ReactResizablePanels={};});
  await page.addScriptTag({content:transformSync(fs.readFileSync(path.join(studio,'ds_screens.jsx'),'utf8'),{loader:'jsx'}).code});
  await page.evaluate(()=>{
   const result={columns:['area_m2','area'],rows:[[1,2.75],[0,0],[null,'']],total_area_m2:1,warnings:['Some elements were missing']};
   window.rawArea=result;
   window.ReactDOM.createRoot(document.body.appendChild(document.createElement('article'))).render(window.React.createElement(window.UI.ResultPreview,{value:result}));
  });
  const preview=page.locator('article').filter({has:page.getByRole('columnheader',{name:'Area',exact:true})}).last();
  await preview.locator('td').first().waitFor();
  assert.deepEqual(await preview.locator('td').allTextContents(),['10.764 ft²','2.75','0.000 ft²','0','','']);
  assert.deepEqual(await preview.locator('dd').allTextContents(),['10.764 ft²','Some elements were missing']);
  assert.deepEqual(await page.evaluate(()=>window.rawArea.rows),[[1,2.75],[0,0],[null,'']]);
  await page.evaluate(()=>window.ArchHubAPI.setSetting('Projects.Area','m²'));
  await preview.getByRole('cell',{name:'1.000 m²',exact:true}).waitFor();
 }finally{await browser.close();}
});

test('register field previews apply project formats only to declared angles and civil dates',async()=>{
 const browser=await chromium.launch({headless:true,executablePath:executable()});
 try{
  const page=await browser.newPage({timezoneId:'America/Los_Angeles'});
  await mount(page,{name:'Reviewer'},{settings:[{id:'Projects.Angle precision',value:2},{id:'Projects.Dates',value:'MM/DD/YYYY'}]});
  const xy=require('./studio_xyflow.cjs');
  await page.addScriptTag({content:xy.script()});
  await page.addStyleTag({content:xy.css()});
  await page.addScriptTag({content:panelsScript()});
  await page.addScriptTag({content:transformSync(fs.readFileSync(path.join(studio,'ds_screens.jsx'),'utf8'),{loader:'jsx'}).code});
  await page.evaluate(()=>{
   const defs=[{id:'turn',name:'Turn',type:'number',unit:'rad'},{id:'issued',name:'Issued',type:'date'},{id:'key',name:'Key',type:'text'}];
   const cells={turn:Math.PI/2,issued:'2024-02-29',key:'2024-02-29'};
   const base={kind:'Node',params:{},inputs:[],outputs:[],x:0,y:0};
   const graph={id:'register',name:'Register',wires:[],nodes:[
    {...base,id:'table',title:'Register',type:'data.dataset',dataset:{fields:defs,records:[{cells}]}},
    ...defs.map((f,i)=>({...base,id:f.id,title:f.name,x:380,y:120*i,type:'data.field',column:{dataset:'Register',field:f.id,label:f.type}}))]};
   window.fixture={...window.fixture,graph,catalogue:[],approvals:[],messages:[],workspacePolicies:{}};
   const stage=document.body.appendChild(document.createElement('div'));
   stage.style.cssText='width:1000px;height:700px';
   window.ReactDOM.createRoot(stage).render(window.React.createElement(window.UI.Ctx.Provider,{value:{act:f=>f(),show(){},go(){}}},window.React.createElement(window.UI.Canvas,{embedded:true,preview:graph})));
  });
  for(const [key,expected] of [['turn','1.57'],['issued','02/29/2024'],['key','2024-02-29']]){
   const out=page.locator('[data-column-of="Register.'+key+'"]');
   await out.waitFor({timeout:4000});
   assert.equal((await out.textContent()).trim(),expected+'  ›');
  }
 }finally{await browser.close();}
});


test('Look owner controls and model choices are usable while the Workshop agent read is pending', async()=>{
 const browser=await chromium.launch({headless:true,executablePath:executable()});
 try{
  const page=await browser.newPage({viewport:{width:1360,height:930}});
  const errors=[];page.on('pageerror',error=>errors.push(error.message));
  await mount(page,{name:'Reviewer',signedIn:false,checking:false},{holdAgentRead:true,settings:[
   {id:'Appearance.Theme',page:'Appearance',group:'Theme and colour',label:'Theme',type:'enum',options:['Dark','Light','System'],value:'Dark',default:'Dark'},
   {id:'Appearance.Text scale',page:'Appearance',group:'Size and density',label:'Text scale',type:'number',value:100,default:100}
  ]});
  await page.evaluate(()=>window.goSettings('settings/Look'));
  const theme=page.locator('[data-setting="Appearance.Theme"]');
  await page.getByRole('heading',{name:'Theme and colour',exact:true}).waitFor();
  await theme.waitFor({state:'visible'});
  assert.deepEqual(await theme.locator('button[data-theme-option]').allTextContents(),['Dark','Light','System']);
  await theme.getByRole('button',{name:'System',exact:true}).press('Enter');
  await theme.getByRole('button',{name:'System',exact:true,pressed:true}).waitFor();
  assert.deepEqual(await page.evaluate(()=>window.writes.at(-1)),{id:'Appearance.Theme',value:'System'});
  await page.evaluate(()=>window.goSettings('settings/Models'));
  await page.getByLabel('Default model',{exact:true}).selectOption('other');
  assert.deepEqual(await page.evaluate(()=>window.writes.at(-1)),{router:{default_model:'other'}});
  await page.evaluate(()=>window.goSettings('settings/Agents'));
  await page.getByText('Reading agents…',{exact:true}).waitFor();
  await page.evaluate(()=>window.releaseAgentRead());
  await page.getByText('QA Agent',{exact:true}).waitFor();
  assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});


test('workspace rules show owner titles, preserve confirmed values on refusal and survive returning to Settings',async()=>{
 const browser=await chromium.launch({headless:true,executablePath:executable()});
 try{
  const page=await browser.newPage();
  page.setDefaultTimeout(5000);
  await mount(page,{name:'Reviewer'},{});
  await page.evaluate(()=>{
   const policy={runMode:'Ask first',runModes:['Ask first'],tools:{},toolModes:['Ask'],
    rules:{'loose-root-file':{state:'On',onViolation:'Refuse',appliesTo:'All agents',params:{}},extra:{state:'Off'}},ruleModes:['On','Off'],
    ruleViolations:['Refuse','Ask','Note'],ruleCatalogue:{'loose-root-file':{standard:'FOLDERS-02',title:'Keep files in numbered folders',params:{rootFiles:'README.md'}},extra:{title:'A second workspace rule'}}};
   window.ArchHubAPI.readPermissions=async()=>window.structuredClone(policy);
   window.ArchHubAPI.setPermissions=async change=>{
    window.writes.push(change);
    if(window.denyRule)throw Error('Rule update refused');
    for(const [id,patch] of Object.entries(change.rules))Object.assign(policy.rules[id],patch);return window.structuredClone(policy);
   };
   window.goSettings('settings/Agents');
  });
  const rules=page.getByRole('group',{name:'Workspace rules',exact:true});
  const select=rules.getByRole('combobox',{name:'Keep files in numbered folders'});
  assert.equal(await select.inputValue(),'On');
  await select.selectOption('Off');
  await page.waitForFunction(()=>window.writes.length===1);
  assert.deepEqual(await page.evaluate(()=>window.writes[0]),{rules:{'loose-root-file':{state:'Off'}}});
  const rule=rules.getByRole('group',{name:/STD FOLDERS-02/});
  await rule.getByLabel('When broken').selectOption('Note');
  await rule.getByLabel('Applies to').fill('codex');
  await rule.getByLabel('Applies to').press('Enter');
  await rule.getByLabel('rootFiles').fill('README.md, NOTICE.md');
  await rule.getByLabel('rootFiles').press('Enter');
  assert.deepEqual(await page.evaluate(()=>window.writes.slice(1)),[
   {rules:{'loose-root-file':{onViolation:'Note'}}},{rules:{'loose-root-file':{appliesTo:'codex'}}},{rules:{'loose-root-file':{params:{rootFiles:'README.md, NOTICE.md'}}}}
  ]);
  await page.evaluate(()=>window.goSettings('settings/Account'));
  await page.getByRole('navigation',{name:'Settings categories'}).getByRole('button',{name:'Agents',exact:true}).click();
  assert.equal(await select.inputValue(),'Off');
  await page.evaluate(()=>{window.denyRule=true;});
  await rule.getByLabel('rootFiles').fill('Refused');
  await rule.getByLabel('rootFiles').press('Enter');
  await page.getByRole('alert').filter({hasText:'Rule update refused'}).waitFor();
  assert.equal(await select.inputValue(),'Off');
  assert.equal(await rule.getByLabel('rootFiles').inputValue(),'README.md, NOTICE.md');
  assert.equal(await rule.getByLabel('When broken').inputValue(),'Note');
  assert.equal(await rule.getByLabel('Applies to').inputValue(),'codex');
  assert.equal(await rules.getByRole('combobox',{name:'A second workspace rule'}).inputValue(),'Off');
 }finally{await browser.close();}
});

// Founder 2026-12-06: "ليه في ديد بوتنز" (why are there dead buttons). A list with one choice offers nothing to press:
// Account › Active office shows that one office without inviting a press; with two offices it switches through the owner.
test('Active office and Which project with one choice are not pressable; with two they switch',async()=>{
 const browser=await chromium.launch({headless:true,executablePath:executable()});
 try{
  for(const [firms,enabled] of [[undefined,false],[[{id:'a',name:'Office A'}],false],[[{id:'a',name:'Office A'},{id:'b',name:'Office B'}],true]]){
   const page=await browser.newPage({viewport:{width:1440,height:950}}),errors=[];
   page.setDefaultTimeout(6000);page.on('pageerror',e=>errors.push(e.message));
   await mount(page,{name:'Reviewer',email:'review@example.test',signedIn:true},{firms,activeFirm:'a'});
   await page.evaluate(()=>{window.ArchHubAPI.selectFirm=async id=>{window.writes.push({firm:id});return {ok:true};};});
   const office=page.getByLabel('Active office',{exact:true});await office.waitFor();
   assert.equal(await office.isEnabled(),enabled,"firms: "+JSON.stringify(firms??null));
   if(enabled){await office.selectOption('b');assert.deepEqual(await page.evaluate(()=>window.writes.filter(w=>w.firm)),[{firm:'b'}]);}
   else assert.equal(await office.getAttribute('title'),'Join or create an office to switch');
   assert.deepEqual(errors,[]);await page.close();
  }
  // The same for Which project: with no registered project, "All projects" is the one choice.
  for(const [workspaces,enabled] of [[[{id:'shared',name:'Shared',builtIn:true}],false],[[{id:'example',name:'Example workspace',available:true}],true]]){
   const page=await browser.newPage({viewport:{width:1440,height:950}});page.setDefaultTimeout(6000);
   await mount(page,{name:'Reviewer'},{workspaces});
   const project=page.getByLabel('Which project',{exact:true});await project.waitFor();
   assert.equal(await project.isEnabled(),enabled,'workspaces: '+JSON.stringify(workspaces));await page.close();
  }
 }finally{await browser.close();}
});
