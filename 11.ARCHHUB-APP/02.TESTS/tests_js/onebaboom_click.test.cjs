// ONEBABOOM: his panel lives in his own desktop window, never in the page. "Ask BABOOM" points the one composer at
// him; the page feeds his panel the selected thread's lines; the page's BABOOM door opens it in his window.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {spawn}=require('node:child_process');
const {chromium}=require('playwright');

test('Ask BABOOM points the composer at him; his panel is fed from the page and never drawn in it', {timeout:120000}, async t=>{
  const root=path.resolve(__dirname,'../..'), app=path.join(root,'01.APP');
  const cache=path.join(root,'.cache');
  fs.mkdirSync(cache,{recursive:true});
  const profile=fs.mkdtempSync(path.join(cache,'onebaboom-click-'));
  const env={...process.env,HOME:profile,USERPROFILE:profile,LOCALAPPDATA:path.join(profile,'LOCAL'),
    APPDATA:path.join(profile,'ROAMING'),TEMP:profile,TMP:profile,ARCHHUB_HOME:profile,
    ARCHHUB_TEST_STATE_DIR:path.join(profile,'state'),WORKSHOP_STATE_DIR:path.join(profile,'workshop'),ARCHHUB_TEST_SECRET_STORE:'memory'};
  const python=process.env.ARCHHUB_COURT_PYTHON ||
    path.join(process.env.LOCALAPPDATA,'ArchHub','.venv','Scripts','python.exe');
  const code=[
    'import json, os, sys',
    'from nodelang.nograph_server import NoGraphServer',
    'from nodelang.window_commands import COMPANION_BRIDGE',
    'server=NoGraphServer(os.environ["ARCHHUB_TEST_STATE_DIR"], port=0).start()',
    'print(json.dumps({"url":server.public_url,"bootstrap":server.browser_bootstrap_token,"companionBridge":COMPANION_BRIDGE}),flush=True)',
    'try: sys.stdin.read()',
    'finally: server.close(); os._exit(0)',
  ].join('\n');
  const owner=spawn(python,['-B','-c',code],{cwd:app,env,windowsHide:true});
  const exited=new Promise(resolve=>owner.once('exit',resolve));
  let browser;
  t.after(async()=>{
    await browser?.close();
    owner.stdin.end();
    await Promise.race([exited, new Promise(resolve => setTimeout(() => { owner.kill(); resolve(); }, 2000))]);
  });
  const server=await new Promise((resolve,reject)=>{
    let output='',errors='';
    owner.stderr.on('data',data=>{errors+=data;});
    owner.stdout.on('data',data=>{
      output+=data;
      if(output.includes('\n')){
        try{resolve(JSON.parse(output.split('\n')[0]));}catch(error){reject(error);}
      }
    });
    owner.once('close',code=>reject(Error('Studio owner exited '+code+': '+errors)));
    owner.once('error',reject);
  });
  const chrome=process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE;
  browser=await chromium.launch({headless:true,...(chrome?{executablePath:chrome}:{})});
  const problems=[];
  const page=await browser.newPage({viewport:{width:1280,height:900}});
  page.setDefaultTimeout(12000);
  page.on('pageerror',error=>problems.push(error.message));
  await page.route('**/*',route=>new URL(route.request().url()).origin===server.url?
    route.continue():route.abort());
  await page.route('**/api/universal/desktop-access', route => route.fulfill({
    json: {ok: true, admitted: true, state: 'admitted', subject: 'studio-test', email: 'studio@example.test'}
  }));
  // Supply a recipient without contacting a live external agent.
  await page.addInitScript(()=>{
    let api;
    Object.defineProperty(window,'ArchHubAPI',{
      configurable:true,
      get:()=>api,
      set:value=>{
        const snapshot=value.getSnapshot;
        const views=new WeakMap();
        api={...value,getSnapshot:()=>{
          const current=snapshot();
          if(!views.has(current)){
            views.set(current,{...current,liveAgents:[{agent:'Claude Code / drawings / session-abcdef12',
              name:'Drawing reviewer',handle:'drawing-reviewer',app:'claude',status:'working',task:'Reviews the drawing set',session:'court-1'}]});
          }
          return views.get(current);
        }};
      },
    });
  });
  await page.goto(server.url+'/studio?bootstrap='+server.bootstrap,{waitUntil:'domcontentloaded'});
  await page.waitForFunction(()=>document.querySelector('.boot-evidence:not([hidden])')||
    !document.getElementById('studio-boot')&&document.querySelector('[data-home-page]'));
  assert.deepEqual(await page.locator('.boot-evidence:not([hidden])').allTextContents(),[]);
  // Run the desktop's own bridge in Studio. Only the receiving Qt object is replaced here.
  // companionStep is what his own desktop window draws his panel from (founder: nothing of BABOOM in the page).
  await page.addScriptTag({content:`{const channel={objects:{desktopWindow:{companionHome(){},
    companionSees(needs,listening){window.companionReceipt={needs,listening};},
    companionStep(detail){window.companionStepReceipt=detail;},companionOpen(){window.companionOpened=(window.companionOpened||0)+1;}}}};${server.companionBridge}}`});
  const badge=needs=>page.waitForFunction(count=>window.companionReceipt?.needs===count,needs);
  await badge(0);
  const composer=page.locator('[data-design="composer.surface"]').first();
  const recipient=composer.locator('.recipient-name');
  const inPage=page.locator('[aria-label="BABOOM companion"]');
  // What his panel's "Ask BABOOM" reaches the page as (nograph_launcher.ask_baboom).
  const click=()=>page.evaluate(()=>window.dispatchEvent(new CustomEvent('archhub:ask-baboom')));
  const pick=async name=>{
    await composer.locator('.ws-to>.ws-link').click();
    await composer.getByRole('option',{name}).click();
  };
  await pick('Drawing reviewer');
  assert.equal(await recipient.textContent(),'@Drawing reviewer');

  await click();
  await page.waitForFunction(()=>document.querySelector('[data-design="composer.surface"] .recipient-name')?.textContent==='@BABOOM');
  assert.equal(await recipient.textContent(),'@BABOOM','Ask BABOOM points the composer at him');
  assert.equal(await page.evaluate(()=>document.activeElement.closest('[data-design="composer.surface"]')!==null&&
    document.activeElement.tagName),'TEXTAREA','with the caret in it');
  assert.equal(await inPage.count(),0,'nothing of BABOOM in the page');
  // The page's own BABOOM door (a menu line, a doc's Ask) opens his panel in his window.
  await page.evaluate(()=>window.ARCHHUB_BABOOM_OPEN());
  assert.equal(await page.evaluate(()=>window.companionOpened),1);
  assert.equal(await inPage.count(),0);

  // A line of his menu that the user finishes in his own words (nograph_launcher.ask_baboom with words): the
  // composer points at him and starts with those words.
  const line=text=>page.evaluate(text=>window.dispatchEvent(new CustomEvent('archhub:ask-baboom',{detail:{text}})),text);
  const starts=text=>page.waitForFunction(text=>document.activeElement.tagName==='TEXTAREA'&&
    document.activeElement.closest('[data-design="composer.surface"]')!==null&&document.activeElement.value===text,text);
  await line('remember: ');
  await starts('remember: ');
  assert.equal(await recipient.textContent(),'@BABOOM');
  await line('tell codex: ');
  await starts('tell codex: ');
  // His panel's "Give BABOOM a task" (nograph_launcher 'work'): the composer scoped to a new task, caret in it.
  await page.evaluate(()=>window.dispatchEvent(new CustomEvent('archhub:baboom-work')));
  await page.waitForFunction(()=>document.activeElement.tagName==='TEXTAREA'&&
    document.activeElement.placeholder==='Say what BABOOM should do. It gets its own task and Canvas');
  const panelHas=(text,present=true)=>page.waitForFunction(([text,present])=>
    (window.companionStepReceipt?.panel?.messages||[]).some(m=>m.text===text)===present,[text,present]);

  // Seed replies in the two actual session files, without calling a model.
  let selectedId;
  for(const title of ['Door review','Level review']){
    selectedId=await page.evaluate(async title=>{
      const api=window.ArchHubAPI;
      const {taskId}=await api.createTask(title);
      const text=title+' reply';
      const saved=await api.setTaskSession(taskId,{messages:[{id:taskId+'-reply',who:'BABOOM',text}]});
      if(!saved.messages?.some(message=>message.text===text))throw Error('Reply was not saved to the test session');
      return taskId;
    },title);
    await page.locator(`[data-hbrow="${selectedId}"]`).click({position:{x:8,y:8}});  // a Sessions row selects its session
    await page.waitForFunction(id=>window.UI.homeShown()===id,selectedId);
    await panelHas(title+' reply');                 // his panel shows the selected session's thread
    await panelHas((title==='Door review'?'Level review':'Door review')+' reply',false);
  }
  const scope=composer.locator('[data-design="composer.to"]');
  await scope.click();
  await composer.getByRole('button',{name:'Composer scope: New session. Change'}).waitFor();
  assert.equal(await page.evaluate(()=>window.UI.homeShown()),selectedId,'the rail still targets the selected Canvas');
  await panelHas('Level review reply',false);       // New session must clear the last conversation
  await scope.click();
  await panelHas('Level review reply');
  assert.equal(await inPage.count(),0);

  // The badge follows task changes even while Home is unmounted and its list cannot trigger a repaint.
  await page.locator('.app-rail button[aria-label="Settings"]').click();
  await page.locator('.settings-sheet').waitFor();
  const review=await page.evaluate(async()=>{
    const api=window.ArchHubAPI;
    const task=(await api.createTask('Review the drawing set')).taskId;
    await api.openTaskGraph(task);
    const gate=api.getSnapshot().libraryPorts.find(item=>item.engine==='approval.gate'&&!item.noEngine);
    if(!gate)throw Error('The approval gate is missing from the Canvas library');
    const node=await api.addNode(gate.id,{x:300,y:0});
    const run=await api.runNode(node.id);
    const card=api.getSnapshot().approvals.find(row=>row.id===run.approvalId&&row.status==='pending');
    if(!card||!(card.taskId===task||card.taskIds?.includes(task)))throw Error('The pending approval did not belong to the test task');
    return card.id;
  });
  assert.equal(await page.locator('.settings-sheet:visible').count(),1);
  await badge(1);
  const settled=await page.evaluate(id=>window.ArchHubAPI.decline(id),review);
  assert.equal(settled.status,'declined');
  await badge(0);
  assert.deepEqual(problems,[]);
});
