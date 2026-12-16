// Render every disclosure's real JSX subtree with bounded owner data, and compare
// its frame/typography to the read-only design source. Never edit the reference.
const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {createHash}=require('node:crypto');
const {chromium}=require('playwright');
const studio=path.resolve(__dirname,'../../01.APP/nodelang/studio');
const proof=path.resolve(__dirname,'../../../_WIP/proof/disclosures');
const reference=process.env.ARCHHUB_DESIGN_SOURCE || 'C:/Users/fargaly/00.ARCHUB/30.KNOWLEDGE/35.DESIGN-SYSTEM/35.02-APP-DESIGN/01.WIP/archhub-directions/index.html';
const Babel={};vm.runInNewContext(fs.readFileSync(path.join(studio,'vendor/babel.js'),'utf8'),{exports:Babel,module:{exports:Babel}});
const entries=[];
for(const file of ['ds_settings3.jsx','ds_screens.jsx','ds_home2.jsx']){
  const source=fs.readFileSync(path.join(studio,file),'utf8');
  // Parse without transforming JSX so start/end retain each actual subtree.
  const parsed=Babel.transform(source,{ast:true,code:false,parserOpts:{plugins:['jsx']}}).ast;
  function visit(node){
    if(!node||typeof node!=='object')return;
    if(node.type==='JSXElement'&&node.openingElement.name.name==='details'){
      entries.push({file,line:node.loc.start.line,sha256:createHash('sha256').update(source).digest('hex'),jsx:source.slice(node.start,node.end)});
    }
    for(const [key,value] of Object.entries(node))if(key!=='loc'){
      if(Array.isArray(value))value.forEach(visit);else if(value&&typeof value==='object')visit(value);
    }
  }
  visit(parsed);
}
test('each disclosure renders, toggles by keyboard, and matches the design frame',async t=>{
  fs.mkdirSync(proof,{recursive:true});
  const browser=await chromium.launch({headless:true,executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'});
  t.after(()=>browser.close());
  const ref=await browser.newPage({viewport:{width:640,height:400}});
  await ref.route('**/*',route=>route.abort());
  // Read-only source CSS, including original tokens, without executing its app.
  const html=fs.readFileSync(reference,'utf8'),styles=[...html.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/gi)].map(m=>m[1]).join('\n');
  const font='@font-face{font-family:Inter;src:url(data:font/woff2;base64,'+fs.readFileSync(path.join(studio,'fonts/inter-variable.woff2')).toString('base64')+') format("woff2");font-weight:100 900}';
  const specimen='html,body{display:block;background:#15151a}#root{position:relative;inset:auto;display:flow-root;width:560px;height:auto;margin:24px;padding:0}';
  await ref.setContent('<style>'+styles+font+specimen+'</style><main id="root"><details class="adv"><summary>Details</summary><p>Saved properties</p></details></main>');
  await ref.evaluate(()=>document.fonts.ready);
  const refMetrics=await ref.locator('details').evaluate(el=>{
    const c=window.getComputedStyle(el),s=window.getComputedStyle(el.querySelector('summary'));
    return {border:c.borderTopWidth,radius:c.borderRadius,padding:c.padding,font:s.fontSize,color:s.color,marker:s.listStyleType,markerPosition:s.listStylePosition};
  });
  const page=await browser.newPage({viewport:{width:640,height:400}});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.setContent('<main id="root" style="width:560px;margin:24px"></main>');
  await page.addStyleTag({path:path.join(studio,'style.css')});
  await page.addStyleTag({content:font+specimen});
  await page.evaluate(()=>document.fonts.ready);
  for(const name of ['react.js','react-dom.js'])await page.addScriptTag({path:path.join(studio,'vendor',name)});
  await page.evaluate(()=>{
    const h=React.createElement,noop=()=>{},Empty=()=>h('span',null,'Saved properties');
    window.specimenRoot=window.ReactDOM.createRoot(document.getElementById('root'));
    window.ownerData={React,window,group:'Nodes',rows:[],on:()=>0,off:new Set(),advanced:false,additional:{Controls:[]},card:{id:'approval',title:'Controls',text:'Requested parameters'},
      raw:['One','Two'],label:'Values',p:{key:'value'},save:noop,n:{actions:h('button',null,'Inspect'),params:{},agentWork:{}},load:noop,error:'',history:{calls:[]},
      source:['Workspace'],action:'Edit values',describe:String,full:'Workflow.archhub',middle:String,scopeValue:'Project',task:{id:'task',workflow:[],parameters:[],checkpoints:[]},checkpoint:'',plan:[],choices:null,
      summary:String,useLabel:String,saveSession:noop,setCheckpoint:noop,stamp:'fixture',commit:noop,setRows:noop,
      stepOf:()=>({kind:'next'}),hiddenTabs:[{id:'task',title:'Workflow'}],tabTitle:x=>x.title,tabRemoved:()=>false,workingElsewhere:[{id:'agent',name:'Agent',task:'task'}],tasks:[],saveFile:noop,
      r:{approval:'approval',notice:{detail:'Source request details'},id:'workflow',sessionPath:'Workflow.archhub'},archived:[{id:'workflow',title:'Workflow'}],titleOf:x=>x.title,restoreWorkflow:noop,
      advancedOpen:false,setAdvancedOpen:noop,needle:'',changedOnly:false,area:{label:'Tools',pages:[]},currentCategory:'Library',pageLabels:{},go:noop,
      api:{setSettingsScope:noop},act:noop,s:{settingsDestination:'User',settingsScope:'User',settingsScopes:{},settingsScopePending:false},
      u:{act:fn=>fn(),show:noop,go:noop},executeAction:(_,fn)=>typeof fn==='function'?fn():fn.handler?.(),
      Icon:Empty,Btn:({children,...props})=>h('button',props,children),ValueWidget:Empty,SettingControl:Empty,WorkspaceRows:Empty,PreferencesTransfer:Empty,LookTransfer:Empty,D:{Toggle:Empty},setHomeFolder:noop,
    };
    window.AHIcon=()=>h('svg',{width:16,height:16,viewBox:'0 0 16 16','aria-hidden':true},[4,8,12].map(cx=>h('circle',{key:cx,cx,cy:8,r:1,fill:'currentColor'})));
  });
  const results=[];
  for(const [index,entry] of entries.entries()){
    const code=Babel.transform('('+entry.jsx+')',{presets:['react']}).code.replace(/^"use strict";\s*/,'').replace(/;\s*$/,'');
    await page.evaluate(({code,object})=>{
      window.ownerData.raw=object?{Name:'Value'}:['One','Two'];
      const element=new Function('data','with(data){return '+code+';}')(window.ownerData);
      window.specimenRoot.render(element);
    },{code,object:entry.jsx.includes('v48-object-widget')});
    const detail=page.locator('#root > details'),summary=detail.locator(':scope > summary');
    await detail.waitFor();await detail.evaluate(el=>{el.open=false;});
    const name=String(index+1).padStart(2,'0')+'-'+entry.file.replace('.jsx','')+'-'+entry.line;
    await page.screenshot({path:path.join(proof,name+'-actual-closed.png')});
    const label=await summary.innerText();
    await ref.locator('summary').evaluate((el,label)=>{el.textContent=label;el.parentElement.open=false;},label);
    await ref.screenshot({path:path.join(proof,name+'-design-closed.png')});
    const metrics=await detail.evaluate(el=>{
      const c=window.getComputedStyle(el),s=window.getComputedStyle(el.querySelector('summary'));
      const summary=el.querySelector('summary'),walker=document.createTreeWalker(summary,window.NodeFilter.SHOW_TEXT,{acceptNode:n=>n.textContent.trim()?window.NodeFilter.FILTER_ACCEPT:window.NodeFilter.FILTER_REJECT}),first=walker.nextNode(),range=document.createRange();
      let labelOffset=null;if(first){range.setStart(first,0);range.setEnd(first,1);labelOffset=range.getBoundingClientRect().left-summary.getBoundingClientRect().left;}
      return {border:c.borderTopWidth,radius:c.borderRadius,padding:c.padding,font:s.fontSize,fontFamily:s.fontFamily,color:s.color,marker:s.listStyleType,markerPosition:s.listStylePosition,markerSide:'left',labelOffset};
    });
    assert.equal(metrics.marker,refMetrics.marker,name+' matches the design triangle');
    assert.equal(metrics.markerPosition,refMetrics.markerPosition,name+' matches the design marker position');
    if(metrics.labelOffset!==null)assert.ok(metrics.labelOffset>=8,name+' leaves the marker before its label');
    assert.match(metrics.fontFamily,/Inter/,name+' uses the design font');
    if(!entry.jsx.includes('ah-disclosure-menu')&&!entry.jsx.includes('dx-fact')&&!entry.jsx.includes('dx-plan-summary')){
      assert.equal(metrics.font,refMetrics.font,name+' design typography');
      assert.equal(metrics.radius,refMetrics.radius,name+' design radius');
      assert.equal(metrics.border,refMetrics.border,name+' design border');
    }
    await summary.press('Enter');
    assert.equal(await detail.evaluate(el=>el.open),true,name+' Enter opens');
    const openMetrics=await detail.evaluate(el=>{
      const s=window.getComputedStyle(el.querySelector('summary')),box=el.getBoundingClientRect();
      return {marker:s.listStyleType,markerPosition:s.listStylePosition,contentInside:[...el.children].filter(child=>child.tagName!=='SUMMARY').every(child=>{const r=child.getBoundingClientRect();return r.left>=box.left-.1&&r.right<=box.right+.1&&r.bottom<=box.bottom+.1;})};
    });
    assert.equal(openMetrics.marker,'disclosure-open',name+' matches the open design triangle');
    if(!entry.jsx.includes('ah-disclosure-menu'))assert.equal(openMetrics.contentInside,true,name+' keeps content within the frame');
    await summary.evaluate(el=>el.blur());
    await page.screenshot({path:path.join(proof,name+'-actual-open.png')});
    await ref.locator('details').evaluate(el=>{el.open=true;});
    const referenceOpen=await ref.locator('summary').evaluate(el=>({marker:window.getComputedStyle(el).listStyleType,markerPosition:window.getComputedStyle(el).listStylePosition}));
    assert.equal(openMetrics.marker,referenceOpen.marker,name+' matches the open reference marker');
    assert.equal(openMetrics.markerPosition,referenceOpen.markerPosition,name+' matches the open reference position');
    await ref.screenshot({path:path.join(proof,name+'-design-open.png')});
    await summary.press('Space');
    assert.equal(await detail.evaluate(el=>el.open),false,name+' Space closes');
    results.push({file:entry.file,line:entry.line,sha256:entry.sha256,label,metrics,openMetrics,reference:refMetrics,referenceOpen,proof:name});
  }
  assert.deepEqual(errors,[]);
  fs.writeFileSync(path.join(proof,'coverage.json'),JSON.stringify({reference,reference_sha256:createHash('sha256').update(html).digest('hex'),stylesheet_sha256:createHash('sha256').update(fs.readFileSync(path.join(studio,'style.css'))).digest('hex'),count:results.length,entries:results},null,2));
  console.log('PASS '+results.length+' actual JSX disclosure subtrees; closed/open screenshot pairs; Enter/Space toggles');
});
