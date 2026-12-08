const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const React=require('react');
const {transformSync}=require('esbuild');
// PROVENANCE (founder decision 2026-12-08): an agent answer shows where it came from as a small receipt in its heading,
// as provenance.py read it from the agent's own tool calls. "Check fresh source" only fills the composer: it never runs
// by itself. The component is loaded from review-states.jsx as the Studio loads it, and pressed in a real DOM.
function load(actions){
  const window={ArchHubAPI:{executeAction:(name,fn,...rest)=>{actions.push(name);return name==='ui.select'?fn(...rest):undefined;}},
    UI:{A:{},D:{},api:{},useData:()=>({}),useApp:()=>({}),Btn:()=>null,Card:()=>null,Chip:()=>null,Table:()=>null}};
  vm.runInNewContext(transformSync(fs.readFileSync(path.join(__dirname,'../../01.APP/nodelang/studio/review-states.jsx'),'utf8'),
    {loader:'jsx',jsx:'transform'}).code,{window,React,console});
  return window.UI.ProvenanceBadge;
}
async function render(element,body){
  const {JSDOM}=require('jsdom');
  const dom=new JSDOM('<div id="root"></div>',{url:'http://127.0.0.1/'});
  const old=[globalThis.window,globalThis.document];
  globalThis.window=dom.window;globalThis.document=dom.window.document;globalThis.IS_REACT_ACT_ENVIRONMENT=true;
  const {createRoot}=require('react-dom/client');
  const root=createRoot(dom.window.document.getElementById('root'));
  try{
    await React.act(async()=>root.render(element));
    await body(dom.window.document);
  }finally{
    await React.act(async()=>root.unmount());dom.window.close();[globalThis.window,globalThis.document]=old;
    delete globalThis.IS_REACT_ACT_ENVIRONMENT;
  }
}

test('An answer after a web fetch shows Fetched with the date, and each URL with its fetch date when opened',async()=>{
  const actions=[],Badge=load(actions);
  const message={id:'a1',text:'Pikovski, Physics Today.',provenance:{kind:'fetched',model:'',cutoff:'',
    fetched:[{url:'https://arxiv.org/abs/2611.07447',date:'2026-12-08'}]}};
  await render(React.createElement(Badge,{message,onCheck:()=>assert.fail('a fetched answer offers no fresh-source check')}),async doc=>{
    const badge=doc.querySelector('details.dx-provenance');
    assert.equal(badge.querySelector('summary').textContent,'Fetched · 8 Dec 2026');
    assert.match(badge.textContent,/https:\/\/arxiv\.org\/abs\/2611\.07447 · fetched 8 Dec 2026/);
    assert.equal([...doc.querySelectorAll('button')].length,0);
  });
  assert.deepEqual(actions,[]);
});

test('An answer with no tool call shows Training with its cutoff, and Check fresh source never runs by itself',async()=>{
  const actions=[],asked=[],Badge=load(actions);
  const message={id:'a2',text:'Detection is impossible.',provenance:{kind:'training',model:'claude-opus-5-5',cutoff:'2026-06'}};
  await render(React.createElement(Badge,{message,onCheck:m=>asked.push(m.id)}),async doc=>{
    assert.equal(doc.querySelector('summary').textContent,'Training · cutoff Jun 2026');
    await new Promise(resolve=>setTimeout(resolve,50));
    assert.deepEqual(asked,[],'rendering, waiting and opening run nothing');
    assert.deepEqual(actions,[]);
    const check=[...doc.querySelectorAll('button')].find(b=>b.textContent==='Check fresh source');
    await React.act(async()=>check.click());
    assert.deepEqual(asked,['a2'],'only his press asks, once');
    assert.deepEqual(actions,['ui.select'],'the press selects; it sends nothing');
  });
});

test('A training answer whose cutoff is unknown says so, files and mixed answers name their sources',async()=>{
  const Badge=load([]);
  const cases=[[{kind:'training',model:'gpt-test',cutoff:''},'Training · cutoff unknown'],
    [{kind:'workspace',workspace:[{path:'C:/work/a.txt'},{path:'C:/work/b.txt'}]},'From 2 files'],
    [{kind:'workspace',workspace:[{search:'sheet'}]},'Searched files'],
    [{kind:'fetched',carried:true,fetched:[{url:'https://example.org',date:'2026-12-08'}]},'Fetched · 8 Dec 2026 · earlier in this chat'],
    [{kind:'mixed',fetched:[{url:'https://example.org',date:'2026-12-07'}],workspace:[{path:'C:/work/a.txt'}]},'Fetched + files · 7 Dec 2026']];
  for(const [provenance,label] of cases){
    await render(React.createElement(Badge,{message:{id:'m',provenance}}),async doc=>{
      assert.equal(doc.querySelector('summary').textContent,label);
      for(const row of provenance.workspace||[])assert.ok(doc.body.textContent.includes(row.path||'Searched files: '+row.search));
    });
  }
  await render(React.createElement(Badge,{message:{id:'n',text:'no provenance'}}),async doc=>assert.equal(doc.querySelector('details'),null));
});
