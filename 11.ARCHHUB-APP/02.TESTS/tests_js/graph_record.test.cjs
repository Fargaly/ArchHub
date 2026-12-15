'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../../01.APP/nodelang/studio/api.js'), 'utf8');
const start = source.indexOf('const arrangeDocument=d=>{');
const end = source.indexOf('// Only his Tidy up', start);
const context = vm.createContext({document: {querySelectorAll: () => []}});
vm.runInContext(source.slice(start, end) + '\nthis.arrange=arrangeDocument;', context);
const node = (id, extra={}) => ({id, type:'note', params:{}, position:{x:0,y:0}, ...extra});
const wire = (a,b) => ({id:a+'-'+b, from:{node:a,socket:'result'},to:{node:b,socket:'task'}});

test('door-tag order is project, host, category filter, tag, compare even with recorded tool children', () => {
  const order = ['project','host','category-filter','tag','compare'];
  const record = id => node(id, {type:'thing.agent',params:{workshop_step:true},agentWork:{role:'session'}});
  const d = {nodes:[record('compare'),node('project'),record('tag'),node('host'),record('category-filter'),
    node('tool',{agentWork:{role:'step',owner:'tag'},parent:'tag'})],
    wires:order.slice(1).map((id,i)=>wire(order[i],id)),properties:{}};
  context.arrange(d);
  const xs = order.map(id=>d.nodes.find(n=>n.id===id).position.x);
  assert.ok(xs.every((x,i)=>i===0||x>xs[i-1]), JSON.stringify(xs));
  const once = JSON.stringify(d);
  context.arrange(d);
  assert.equal(JSON.stringify(d),once);
});

test('actual dependencies retain left-to-right order through the session node', () => {
  const d = {nodes:[node('compare'),node('session',{type:'thing.session',fixed:true}),node('host'),node('project')],
    wires:[wire('project','host'),wire('host','session'),wire('session','compare')],properties:{}};
  context.arrange(d);
  const xs = ['project','host','session','compare'].map(id=>d.nodes.find(n=>n.id===id).position.x);
  assert.ok(xs.every((x,i)=>i===0||x>xs[i-1]),JSON.stringify(xs));
});

test('compiled Studio lays out the door-tag sequence in real Chromium', async () => {
  const {chromium} = require('playwright');
  const os = require('node:os');
  const cache = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(os.userInfo().homedir, 'AppData/Local/ms-playwright');
  const shell = fs.readdirSync(cache).filter(name => /^chromium_headless_shell-\d+$/.test(name)).sort((a,b)=>Number(b.split('-').at(-1))-Number(a.split('-').at(-1)))[0];
  const full = fs.readdirSync(cache).filter(name => /^chromium-\d+$/.test(name)).sort((a,b)=>Number(b.split('-').at(-1))-Number(a.split('-').at(-1)))[0];
  const executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || (process.platform==='win32' && (shell||full) ? path.join(cache,shell||full,shell?'chrome-headless-shell-win64/chrome-headless-shell.exe':'chrome-win64/chrome.exe') : undefined);
  const browser = await chromium.launch({headless:true,executablePath});
  try {
    const compiled = fs.readFileSync(path.join(__dirname,'../../01.APP/nodelang/studio/compiled/api.js'),'utf8');
    const first = compiled.indexOf('var arrangeDocument = function arrangeDocument(d) {');
    const last = compiled.indexOf('// Only his Tidy up',first);
    const page = await browser.newPage();
    const prelude = compiled.slice(0,compiled.indexOf('\n(function ('));
    await page.addScriptTag({content:prelude+'\n'+compiled.slice(first,last)+'\nwindow.arrange=arrangeDocument;'});
    const positions = await page.evaluate(() => {
      const order = ['project','host','category-filter','tag','compare'];
      const d = {nodes:order.toReversed().map(id=>({id,type:'note',params:{},position:{x:0,y:0}})),
        wires:order.slice(1).map((id,i)=>({from:{node:order[i],socket:'out'},to:{node:id,socket:'in'}})),properties:{}};
      window.arrange(d);
      return order.map(id=>d.nodes.find(n=>n.id===id).position.x);
    });
    assert.ok(positions.every((x,i)=>i===0||x>positions[i-1]),JSON.stringify(positions));
  } finally { await browser.close(); }
});
