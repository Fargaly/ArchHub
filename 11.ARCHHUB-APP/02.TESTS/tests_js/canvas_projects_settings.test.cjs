const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {chromium} = require('playwright');
const root = path.resolve(__dirname,'../..');
const studio = path.join(root,'01.APP/nodelang/studio');
const baseline = process.argv.includes('--baseline');
const proof = path.resolve(root,'../_WIP/proof');
fs.mkdirSync(proof,{recursive:true});
const old = file => execFileSync('git',['show','70798c553:11.ARCHHUB-APP/01.APP/nodelang/studio/'+file],{cwd:root,encoding:'utf8',maxBuffer:4*1024*1024});
// Reuse the established Settings mount and its admitted action registry; substitute only the artifact under test.
const harness = fs.readFileSync(path.join(__dirname,'settings_design_areas.test.cjs'),'utf8').split('async function openSettingsMenu')[0];
const artifactFs = {...fs,readFileSync(file,...args) {
  if(typeof file==='string' && file.startsWith(studio) && file.endsWith('.jsx')) {
    const name = path.relative(studio,file).replaceAll('\\','/');
    return baseline ? old(name) : fs.readFileSync(path.join(studio,'compiled',name.replaceAll('/','-').replace('.jsx','.js')),...args);
  }
  return fs.readFileSync(file,...args);
}};
const {mount} = new Function('require','__dirname',harness+'\nreturn {mount};')(name=>name==='node:fs'?artifactFs:require(name),__dirname);
async function fixture(t,width=1440) {
  const browser = await chromium.launch({headless:true,executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'});
  t.after(()=>browser.close());
  const page = await browser.newPage({viewport:{width,height:1000}});
  page.setDefaultTimeout(5000);
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  const addStyle = page.addStyleTag.bind(page);
  page.addStyleTag = input => baseline && input.path===path.join(studio,'style.css') ? addStyle({content:old('style.css')}) : addStyle(input);
  await mount(page,{name:'Settings check',email:'settings@example.test',signedIn:false,checking:false},{settings:[]});
  return {page,errors};
}
test('This PC cards flow in two desktop columns and one narrow column without gaps or split cards',async t=>{
  const {page,errors}=await fixture(t);
  for(const [width,expected] of [[1440,2],[900,1]]) {
    await page.setViewportSize({width,height:1000});
    await page.evaluate(()=>window.goSettings('settings/Appearance'));
    await page.locator('[data-screen="settings/Appearance"] .sheet-columns:not([hidden]) > section').first().waitFor();
    const boxes=await page.locator('.sheet-columns:not([hidden]) > section[data-design-section]').evaluateAll(cards=>cards.map(card=>{
      const r=card.getBoundingClientRect();return {title:card.dataset.designSection,x:r.x,y:r.y,bottom:r.bottom,width:r.width,fragments:card.getClientRects().length};
    }));
    if(width===1440)await page.screenshot({path:path.join(proof,baseline?'settings-before.png':'settings-after.png'),fullPage:true});
    const columns=[];
    for(const box of boxes) {
      assert.equal(box.fragments,1,box.title+' must remain whole');
      let col=columns.find(items=>Math.abs(items[0].x-box.x)<1);
      if(!col){col=[];columns.push(col);}col.push(box);
    }
    assert.equal(columns.length,expected,JSON.stringify(boxes));
    for(const col of columns) {
      col.sort((a,b)=>a.y-b.y);
      for(let i=1;i<col.length;i++) {
        const gap=col[i].y-col[i-1].bottom;
        assert.ok(gap>=-0.1 && gap<=16.1,`${col[i-1].title} -> ${col[i].title}: ${gap}px gap`);
      }
    }
  }
  assert.deepEqual(errors,[]);
});
test('Default project folder chooses the new-save folder without invoking the move action',async t=>{
  const {page,errors}=await fixture(t);
  await page.evaluate(()=>{
    window.ArchHubAPI.chooseDefaultSessionsFolder=async()=>{window.writes.push({action:'chooseDefaultSessionsFolder'});return {sessionsFolder:'D:/Projects'};};
    window.ArchHubAPI.chooseSessionsFolder=async()=>{window.writes.push({action:'chooseSessionsFolder'});return {};};
    window.goSettings('settings/Appearance');
  });
  const row=page.locator('[data-row="sessions"]');
  await row.waitFor();
  assert.match(await row.innerText(),/Default project folder/);
  await row.getByRole('button').click();
  assert.deepEqual(await page.evaluate(()=>window.writes),[{action:'chooseDefaultSessionsFolder'}]);
  assert.deepEqual(errors,[]);
});
test('Registered project is a visible labelled selector without a collapsed disclosure',async t=>{
  const {page,errors}=await fixture(t);
  await page.evaluate(()=>window.goSettings('settings/Projects'));
  const select=page.getByRole('combobox',{name:'Registered project',exact:true});
  await select.waitFor({state:'attached'});
  assert.equal(await select.isVisible(),true);
  assert.equal(await select.evaluate(node=>Boolean(node.closest('details'))),false);
  assert.equal(await select.inputValue(),'example');
  assert.deepEqual(errors,[]);
});
