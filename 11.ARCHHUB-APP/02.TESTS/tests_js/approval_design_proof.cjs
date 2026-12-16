'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {pathToFileURL}=require('node:url');
const {chromium}=require('playwright');
test('design source exposes the same selection and irreversible confirmation',async()=>{
 const design=process.env.ARCHHUB_DESIGN_SOURCE||'C:/Users/fargaly/00.ARCHUB/30.KNOWLEDGE/35.DESIGN-SYSTEM/35.02-APP-DESIGN/01.WIP/archhub-directions/index.html';
 const proof=path.resolve(__dirname,'../../../_WIP/proof');fs.mkdirSync(proof,{recursive:true});
 const browser=await chromium.launch({headless:true,executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'});
 try{
  const page=await browser.newPage({viewport:{width:1496,height:960}});
  await page.route('https://**',r=>r.abort());
  await page.goto(pathToFileURL(design).href);await page.locator('.hb').waitFor();
  const boxes=page.locator('[data-approval-select]');assert.ok(await boxes.count()>=2);
  await boxes.nth(0).check();await boxes.nth(1).check();
  await page.screenshot({path:path.join(proof,'design-selected-home.png')});
  await page.locator('.hbtop').getByRole('button',{name:'Approve selected (2)',exact:true}).click();
  const overlay=page.locator('.overlay');assert.match(await overlay.innerText(),/Approve 2 requests\?/);
  assert.match(await overlay.innerText(),/2 of them can't be undone:/);
  assert.equal(await overlay.locator('[data-approval-irreversible]').count(),2);
  await page.waitForTimeout(250);await page.screenshot({path:path.join(proof,'design-selected-confirm.png')});
  await overlay.getByRole('button',{name:'Cancel',exact:true}).click();
  assert.ok(await page.locator('[data-approval-select]').count()>=2);
 }finally{await browser.close();}
});
