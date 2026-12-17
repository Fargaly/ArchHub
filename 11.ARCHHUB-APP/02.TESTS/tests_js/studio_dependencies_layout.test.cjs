// Real compiled Studio and Home owner on a disposable signed-in server.
// Only npm inventory is supplied as deterministic presentation input; no tool is changed.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {test}=require('node:test');
test('compiled Home saves quietly and Dependencies stays aligned', {skip:!process.env.DECLUTTER_BROWSER_SCRIPT}, async()=>{
 const input=JSON.parse(fs.readFileSync(0,'utf8'));
 const proof=path.resolve(__dirname,'../../../_WIP/proof');
 const cache='C:/Users/fargaly/AppData/Local/ms-playwright',build=fs.readdirSync(cache).filter(n=>/^chromium_headless_shell-/.test(n)).sort().at(-1);
 const browser=await chromium.launch({headless:true,executablePath:path.join(cache,build,'chrome-headless-shell-win64/chrome-headless-shell.exe')});
 try{
  const context=await browser.newContext({viewport:{width:1496,height:960}});
  await context.addCookies([{name:'archhub_studio',value:input.cookie,url:input.url}]);
  const page=await context.newPage(),errors=[],saves=[];let refuse=false;
  page.on('pageerror',e=>errors.push(e.message));
  const dependencies=['Claude Code','Codex','Gemini CLI','OpenCode'].map((name,i)=>({id:'tool-'+i,name,group:'Agent tool',version:'1.2.3',state:i?'Update ready':'Ready'}));
  await page.route('**/api/universal/settings-action',async route=>{
   const body=route.request().postDataJSON();
   if(body.function==='checkDependencies')return route.fulfill({json:{ok:true,result:{dependencies}}});
   if(body.function==='setHomeLayout'){
    saves.push(body.args[0]);
    if(refuse)return route.fulfill({json:{ok:true,result:{ok:false,error:'Choose the session list and resumed session.'}}});
   }
   return route.continue();
  });
  await page.goto(input.url+'/studio/');
  await page.locator('[data-home-ready]').waitFor({state:'attached',timeout:45000});
  const reset=async()=>{
   await page.locator('.hb').evaluate(el=>el.dispatchEvent(new window.MouseEvent('contextmenu',{bubbles:true,cancelable:true,clientX:300,clientY:150})));
   await page.getByRole('menuitem',{name:'Reset Home',exact:true}).click();
  };
  await reset();await page.waitForFunction(()=>window.ArchHubAPI.getSnapshot().homeLayout?.board?.v===3);
  assert.equal(saves.length,1);assert.deepEqual(Object.keys(saves[0]).sort(),['board','collapsed','hidden','order','resume','width']);
  assert.equal(await page.locator('[data-toast]').count(),0,'successful background save stays quiet');
  // The API also strips retired fields from the same spread used by Home callers.
  const saved=await page.evaluate(async()=>window.ArchHubAPI.setHomeLayout({...window.ArchHubAPI.getSnapshot().homeLayout,inner:280}));
  assert.ok(saved.homeLayout.board);assert.ok(!('inner' in saves.at(-1)));
  refuse=true;await reset();
  await page.locator('[data-toast]').waitFor();
  assert.equal(await page.locator('[data-toast]').innerText(),'Your Home layout could not be saved.\nDismiss');
  assert.equal(await page.locator('[data-toast]').count(),1);
  await page.locator('[data-toast]').getByRole('button',{name:'Dismiss',exact:true}).click();refuse=false;
  await page.getByRole('navigation',{name:'Main navigation'}).getByRole('button',{name:'Settings',exact:true}).click();
  const swept=[];
  for(const category of ['Account','Projects','Agents','Connections','This PC']){
  await page.getByRole('navigation',{name:'Settings categories'}).getByRole('button',{name:category,exact:true}).click();
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const jammed=await page.locator('.settings-reference .sheet-property-copy').evaluateAll(elements=>elements.flatMap(el=>{
   const help=el.querySelector(':scope > small');
   const title=[...el.childNodes].find(n=>n.nodeType===Node.TEXT_NODE&&n.textContent.trim());
   if(!help||!title||!el.getBoundingClientRect().height)return [];
   const range=document.createRange();range.selectNodeContents(title);
   return help.getBoundingClientRect().top<range.getBoundingClientRect().bottom-1?[title.textContent.trim()]:[];
  }));
  assert.deepEqual(jammed,[],category+' Settings titles and descriptions occupy separate lines');swept.push(category);
  }
  fs.mkdirSync(proof,{recursive:true});await page.screenshot({path:path.join(proof,'settings-followup-titles.png')});
  await page.locator('.dependencies-section').getByRole('button',{name:'Open',exact:true}).click();
  const dialog=page.locator('.dependencies-dialog');await dialog.locator('.dependency-row').first().waitFor();
  const geometry=await dialog.evaluate(el=>{
   const box=e=>{const r=e.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,cy:(r.top+r.bottom)/2};};
   return {metrics:[...el.querySelectorAll('.dependency-metric')].map(e=>({value:box(e.querySelector('b')),label:box(e.querySelector('small'))})),
    stats:box(el.querySelector('.dependency-metrics')),search:box(el.querySelector('.dependency-find')),
    rows:[...el.querySelectorAll('.dependency-row')].map(e=>({name:box(e.querySelector('b')),meta:box(e.querySelector('small')),status:box(e.querySelector('.sheet-property-control').firstElementChild),action:e.querySelector('.sheet-property-control button')?box(e.querySelector('.sheet-property-control button')):null}))};
  });
  for(const metric of geometry.metrics){assert.ok(metric.label.left-metric.value.right>=6);assert.ok(Math.abs(metric.value.bottom-metric.label.bottom)<6);}
  assert.ok(geometry.search.top-geometry.stats.bottom<=16,'search follows stats without a blank band');
  for(const row of geometry.rows){assert.ok(row.meta.left-row.name.right>=6,'name and meta have a visible gap');assert.ok(Math.abs(row.name.cy-row.meta.cy)<6,'name and meta share a line');assert.ok(row.status.left>row.meta.right);if(row.action)assert.ok(Math.abs(row.status.cy-row.action.cy)<3,'status and action share a line');}
  const actions=geometry.rows.filter(r=>r.action).map(r=>r.action.right);assert.ok(Math.max(...actions)-Math.min(...actions)<2,'actions align right');
  fs.mkdirSync(proof,{recursive:true});await page.screenshot({path:path.join(proof,'dependencies-followup-desktop.png')});
  await dialog.getByRole('textbox',{name:'Find a tool'}).fill('Claude');assert.equal(await dialog.locator('.dependency-row').count(),1);
  await dialog.getByRole('textbox',{name:'Find a tool'}).fill('');
  await page.setViewportSize({width:1009,height:800});await page.screenshot({path:path.join(proof,'dependencies-followup-narrow.png')});
  assert.deepEqual(errors,[]);
  console.log('PASS: compiled Studio; real Home owner round-trip; quiet success; retired inner removed; one plain failure notice; four aligned tool rows; stats/search alignment; filtering; desktop and narrow screenshots; Settings title/description sweep '+swept.join(', ')+'; page errors []');
 }finally{await browser.close();}
});
