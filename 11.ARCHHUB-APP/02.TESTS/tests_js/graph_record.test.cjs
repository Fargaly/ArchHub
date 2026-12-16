'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const structuredClone = globalThis.structuredClone;
const source = fs.readFileSync(path.join(__dirname, '../../01.APP/nodelang/studio/api.js'), 'utf8');
const start = source.indexOf('const arrangeDocument=d=>{');
const end = source.indexOf('// Only his Tidy up', start);
const context = vm.createContext({document: {querySelectorAll: () => []}});
vm.runInContext(source.slice(start, end) + '\nthis.arrange=arrangeDocument;', context);
const node = (id, extra={}) => ({id, type:'note', params:{}, position:{x:0,y:0}, ...extra});
const wire = (a,b) => ({id:a+'-'+b, from:{node:a,socket:'result'},to:{node:b,socket:'task'}});

test('a two-node loop arranges after ranked work in saved order', () => {
  for (const ranked of [[], [node('project'), node('host')]]) {
    const d = {nodes:[...ranked,node('second',{position:{x:20,y:900}}),node('first',{position:{x:90,y:10}})],
      wires:[...(ranked.length?[wire('project','host')]:[]),wire('second','first'),wire('first','second')],properties:{}};
    assert.doesNotThrow(()=>context.arrange(d));
    const [second,first]=d.nodes.slice(-2);
    assert.equal(second.position.x,first.position.x);
    assert.ok(second.position.y<first.position.y);
    if(ranked.length)assert.ok(second.position.x>ranked.at(-1).position.x);
    const once=JSON.stringify(d);
    context.arrange(d);
    assert.equal(JSON.stringify(d),once);
  }
});

test('a never-arranged two-node loop opens and tidies through the Studio file API', async () => {
  const d={format:'archhub',version:1,id:'loop',title:'Loop',nodes:[node('second'),node('first')],
    wires:[wire('second','first'),wire('first','second')],groups:[],notes:[],viewport:{x:0,y:0,zoom:1},properties:{revision:1}};
  const page={console,structuredClone,URLSearchParams,AbortSignal,setTimeout,clearTimeout,
    setInterval:()=>0,clearInterval(){},CustomEvent:class{},
    document:{hidden:true,addEventListener(){},querySelectorAll:()=>[]},
    crypto:{randomUUID:()=> 'fixture'},ARCHHUB_BOOT:{token:'fixture',csrf:'fixture'},
    sessionStorage:{getItem:()=>null,setItem(){},removeItem(){}},
    localStorage:{getItem:()=>null,setItem(){},removeItem(){}},addEventListener(){},dispatchEvent(){},
    fetch:async(url,init={})=>{
      const body=init.body?JSON.parse(init.body):null;
      let data={ok:true,result:[],items:[],recent:[],directory:'mem',sessions:[],messages:[],agents:[],providers:[],commands:[]};
      if(url==='/api/universal/desktop-access')data={ok:true,admitted:true,state:'admitted',subject:'loop-fixture'};
      else if(url==='/api/session-files'&&body?.action==='initial')data={ok:true,document:structuredClone(d),path:'C:/isolated/loop.archhub'};
      else if(url==='/api/session-files'&&body?.action==='autosave')data={ok:true,document:body.document,path:body.path,revision:2};
      else if(url==='/api/session-files'&&body?.action==='solve')data={ok:true,results:{},solved:[],stale:[],ms:0};
      return {ok:true,status:200,headers:{get:()=>null},json:async()=>data};
    }};
  page.window=page;vm.createContext(page);
  const studio=path.join(__dirname,'../../01.APP/nodelang/studio');
  for(const name of ['studio-authority.js','api.js'])vm.runInContext(fs.readFileSync(path.join(studio,name),'utf8'),page,{filename:name});
  const api=page.ArchHubAPI;
  await api.ready;
  assert.equal(api.getSessionDocument().nodes.length,2);
  await api.arrangeGraph();
  const [second,first]=api.getSessionDocument().nodes;
  assert.equal(second.position.x,first.position.x);
  assert.ok(second.position.y<first.position.y);
  assert.equal(api.getSessionDocument().wires.length,2);
});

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
