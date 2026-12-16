// Called by test_canvas_projects_save.py: actual HTTP owner, compiled Studio, actual disk read-back.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const {createHash} = require('node:crypto');
const {chromium} = require('playwright');

(async () => {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  const full = fs.readdirSync(input.browserCache).filter(name=>/^chromium-\d+$/.test(name)).sort((a,b)=>Number(b.split('-').at(-1))-Number(a.split('-').at(-1)))[0];
  const browser = await chromium.launch({headless:true, executablePath:path.join(input.browserCache,full,'chrome-win64/chrome.exe')});
  try {
    const context = await browser.newContext({viewport:{width:1440,height:1000}});
    await context.addCookies([{name:'archhub_studio',value:input.cookie,url:input.url}]);
    const page = await context.newPage();
    const errors = [];
    const artifacts = [], artifactReads = [];
    const recordArtifact = response=>{
      if(!/\/compiled\/(?:manifest\.json|ds_home2\.js)(?:[?#]|$)/.test(response.url()))return;
      artifactReads.push((async()=>{
        const body=await response.body(),name=new URL(response.url()).pathname.split('/').at(-1);
        const local=path.resolve(__dirname,'../../01.APP/nodelang/studio/compiled',name);
        artifacts.push({url:response.url(),status:response.status(),bytes:body.length,
          sha256:createHash('sha256').update(body).digest('hex'),
          worktreePath:local,worktreeSha256:fs.existsSync(local)?createHash('sha256').update(fs.readFileSync(local)).digest('hex'):null});
      })());
    };
    page.on('response',recordArtifact);
    page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/api/universal/desktop-access',route=>route.fulfill({json:{ok:true,admitted:true,state:'admitted',subject:'canvas-projects-save',email:'save@example.test'}}));
    await page.goto(input.url);
    try {
      await page.waitForFunction(()=>document.querySelector('#studio-boot')?.dataset.bootPhase==='error' || window.ArchHubAPI?.getSnapshot().desktopAccess?.admitted && Array.isArray(window.ArchHubAPI.getSnapshot().libraryPorts));
      if (await page.locator('#studio-boot[data-boot-phase="error"]').count()) throw Error(await page.locator('#studio-boot').innerText());
    } catch (error) {
      throw Error(JSON.stringify({error:error.message,errors,body:(await page.locator('body').innerText()).slice(0,1200),access:await page.evaluate(()=>window.ArchHubAPI?.getSnapshot()?.desktopAccess)}));
    }
    const original = await page.evaluate(async()=>{
      await window.ArchHubAPI.newSession('Original workflow');
      return window.ArchHubAPI.saveSession();
    });
    const originalBytes = fs.readFileSync(original.path);
    await page.getByRole('button',{name:'Canvas',exact:true}).first().click();
    await page.getByRole('button',{name:'Save As',exact:true}).click();
    await page.waitForFunction(chosen=>window.ArchHubAPI.getSnapshot().sessionFile===chosen,input.chosen);
    assert.equal(JSON.parse(fs.readFileSync(input.chosen,'utf8')).title,'Chosen name');
    assert.deepEqual(fs.readFileSync(original.path),originalBytes,'Save As preserves its original');
    console.log('PASS Save As visible button -> native picker -> chosen folder/name -> disk read-back; original retained');
    await page.screenshot({path:path.join(input.proof,input.baseline?'save-before.png':'save-after.png'),fullPage:true});

    await page.evaluate(folder=>window.ArchHubAPI.chooseDefaultSessionsFolder(folder),input.default);
    const listed = await page.evaluate(()=>window.ArchHubAPI.getSnapshot().graphs.map(row=>row.path));
    assert.ok(listed.includes(original.path),'Library still lists the old default-folder file');
    assert.ok(listed.includes(input.chosen),'Library still lists the Save As file');
    const home = await page.evaluate(async()=>{
      const listed = await window.ArchHubAPI.listSessionModel();
      return listed.groups.flatMap(group=>group.sessions.map(row=>row.path));
    });
    assert.ok(home.includes(original.path),'Home still lists the old default-folder file');
    assert.ok(home.includes(input.chosen),'Home still lists the Save As file');
    const saved = await page.evaluate(async()=>{
      await window.ArchHubAPI.newSession('New default workflow');
      return window.ArchHubAPI.saveSession();
    });
    assert.equal(path.resolve(path.dirname(saved.path)),path.resolve(input.default));
    assert.equal(JSON.parse(fs.readFileSync(saved.path,'utf8')).title,'New default workflow');
    assert.deepEqual(fs.readFileSync(original.path),originalBytes,'changing default preserves existing files');
    assert.equal(JSON.parse(fs.readFileSync(input.chosen,'utf8')).title,'Chosen name');
    console.log('PASS default folder -> new workflow save -> chosen default directory -> disk read-back; existing paths retained');

    // Setup uses the real registered-workspace owner and its native picker; creation itself is a Home click-through.
    const parent = await page.evaluate(()=>window.ArchHubAPI.addWorkspace());
    assert.equal(path.resolve(parent.root.path),path.resolve(input.projectParent));
    const task = await page.evaluate(()=>window.ArchHubAPI.createTask('Browser archive session','',''));
    assert.ok(fs.existsSync(task.path),'ordinary task has a real saved session file');
    await page.getByRole('button',{name:'Home',exact:true}).first().click();
    await page.locator('[data-home-board]').waitFor();
    await page.getByRole('button',{name:'New project',exact:true}).first().click();
    const dialog = page.getByRole('dialog',{name:'Workspaces',exact:true});
    await dialog.getByRole('textbox',{name:'Project name',exact:true}).fill('Browser project');
    await dialog.getByRole('combobox',{name:'Parent workspace',exact:true}).selectOption(parent.root.root_id);
    await dialog.getByRole('button',{name:'Create project',exact:true}).click();
    await page.waitForFunction(()=>window.ArchHubAPI.getSnapshot().workspaces.some(row=>row.name==='Browser project'));
    const project = await page.evaluate(()=>window.ArchHubAPI.getSnapshot().workspaces.find(row=>row.name==='Browser project'));
    const createdPath = path.join(input.projectParent,'Browser project');
    assert.equal(fs.statSync(createdPath).isDirectory(),true,'New project creates its chosen folder');
    assert.ok(JSON.parse(fs.readFileSync(input.workspaceStore,'utf8')).roots.some(row=>row.root_id===project.id&&path.resolve(row.path)===path.resolve(createdPath)),'workspace owner persisted new project registration');
    const registered=JSON.parse(fs.readFileSync(input.workspaceStore,'utf8'));
    Object.assign(registered.roots.find(row=>row.root_id===project.id),{privacy:'internal',profile:'office'});
    fs.writeFileSync(input.workspaceStore,JSON.stringify(registered));
    await page.evaluate(()=>window.ArchHubAPI.listWorkspaces());
    fs.writeFileSync(path.join(createdPath,'keep.txt'),'Project files stay intact.');
    await dialog.getByRole('button',{name:'Close dialog',exact:true}).click();
    await page.locator('[data-hbproj="Browser project"]').getByRole('button',{name:'Delete Browser project',exact:true}).click();
    await page.waitForFunction(id=>!window.ArchHubAPI.getSnapshot().workspaces.some(row=>row.id===id),project.id);
    assert.ok(!JSON.parse(fs.readFileSync(input.workspaceStore,'utf8')).roots.some(row=>row.root_id===project.id),'Delete persisted project unregister');
    assert.equal(fs.readFileSync(path.join(createdPath,'keep.txt'),'utf8'),'Project files stay intact.');
    await page.getByRole('button',{name:'Undo',exact:true}).click();
    await page.waitForFunction(()=>window.ArchHubAPI.getSnapshot().workspaces.some(row=>row.name==='Browser project'));
    const restoredProject=await page.evaluate(()=>window.ArchHubAPI.getSnapshot().workspaces.find(row=>row.name==='Browser project'));
    assert.ok(JSON.parse(fs.readFileSync(input.workspaceStore,'utf8')).roots.some(row=>row.root_id===restoredProject.id&&path.resolve(row.path)===path.resolve(createdPath)),'Undo persisted folder re-registration');
    assert.equal(restoredProject.privacy,'internal');
    assert.equal(restoredProject.profile,'office');
    assert.equal(fs.readFileSync(path.join(createdPath,'keep.txt'),'utf8'),'Project files stay intact.');
    await page.locator('[data-hbproj="Browser project"]').getByRole('button',{name:'Delete Browser project',exact:true}).click();
    await page.waitForFunction(id=>!window.ArchHubAPI.getSnapshot().workspaces.some(row=>row.id===id),restoredProject.id);
    console.log('PASS Home project Delete -> Undo re-registers folder -> owner disk read-back; files retained');

    await page.locator('[data-home-task="'+task.taskId+'"]').getByRole('button',{name:'Delete Browser archive session',exact:true}).click();
    await page.waitForFunction(id=>!window.ArchHubAPI.getSnapshot().tasks.some(row=>row.id===id&&row.status!=='ARCHIVED'),task.taskId);
    assert.equal(await page.locator('[data-home-task="'+task.taskId+'"]').count(),0);
    assert.ok(fs.existsSync(task.path),'task archive retains the saved session file');
    console.log('PASS visible ordinary session Delete -> actual Workshop archive -> row removed; saved file retained');

    await page.getByRole('button',{name:'Delete New default workflow',exact:true}).click();
    await page.waitForFunction(file=>window.ArchHubAPI.getSnapshot().graphs.some(row=>row.path===file&&row.state==='archived'),saved.path);
    assert.equal((await page.evaluate(file=>window.ArchHubAPI.readSessionModel(file),saved.path)).state,'archived','session model owner persisted the workflow archive');
    assert.equal(JSON.parse(fs.readFileSync(saved.path,'utf8')).properties.state,'archived','workflow file persisted archive state');
    const debugHome = async stage => {
      await Promise.allSettled(artifactReads);
      const details=await page.evaluate(async file=>{
        const snapshot=window.ArchHubAPI.getSnapshot(), fresh=await window.ArchHubAPI.readHomeLayout();
        const rows=window.UI.homeRows(snapshot,fresh.homeLayout);
        const matching=rows.sessionRows.filter(row=>row.id===file||row.sessionPath===file||String(row.title||'').includes('New default workflow'));
        return {file,snapshotHomeLayout:snapshot.homeLayout,freshReadHomeLayout:fresh,sessionModel:await window.ArchHubAPI.readSessionModel(file),
          matchingRows:matching.map(row=>({...row,shown:rows.shown(row),section:rows.sectionOf(row)})),
          remainingDom:[...document.querySelectorAll('[data-hbrow]')].filter(row=>row.dataset.homeSessionPath===file||row.textContent.includes('New default workflow')).map(row=>({
            id:row.dataset.hbrow,task:row.dataset.homeTask,path:row.dataset.homeSessionPath,title:row.querySelector('.hbname')?.textContent,
            visible:!!row.getBoundingClientRect().height,html:row.outerHTML.slice(0,2500)})),
          scripts:[...document.scripts].map(script=>script.src).filter(Boolean),
          resources:window.performance.getEntriesByType('resource').map(resource=>resource.name).filter(name=>name.includes('/compiled/'))};
      },saved.path);
      const evidence={stage,serverStudioPath:input.serverStudioPath,artifacts,diskState:JSON.parse(fs.readFileSync(saved.path,'utf8')).properties.state,...details};
      fs.writeFileSync(path.join(input.proof,'home-live-'+stage+'.json'),JSON.stringify(evidence,null,2));
      return evidence;
    };
    await debugHome('before-wait');
    try { await page.getByRole('button',{name:'Delete New default workflow',exact:true}).waitFor({state:'detached',timeout:5000}); }
    catch(error) {
      const evidence=await debugHome('failure');
      await page.screenshot({path:path.join(input.proof,'home-live-failure.png'),fullPage:true});
      console.error('HOME LIVE DIAGNOSIS '+JSON.stringify({artifacts:evidence.artifacts,remainingDom:evidence.remainingDom,matchingRows:evidence.matchingRows,snapshotHomeLayout:evidence.snapshotHomeLayout,freshReadHomeLayout:evidence.freshReadHomeLayout}));
      throw error;
    }
    assert.equal(await page.getByRole('button',{name:'Delete New default workflow',exact:true}).count(),0);
    assert.equal(JSON.parse(fs.readFileSync(saved.path,'utf8')).title,'New default workflow');
    await Promise.all(artifactReads);
    for(const name of ['manifest.json','ds_home2.js']){
      const served=artifacts.filter(row=>new URL(row.url).pathname.endsWith('/'+name));
      assert.ok(served.length>0,'captured the served '+name);
      assert.ok(served.every(row=>row.sha256===row.worktreeSha256),'served '+name+' matches this worktree');
    }
    page.off('response',recordArtifact);
    await page.reload();
    await page.locator('[data-home-board]').waitFor();
    await page.getByText('Archived workflows (1)',{exact:true}).click();
    await page.getByRole('button',{name:'Restore New default workflow',exact:true}).click();
    await page.getByRole('button',{name:'Delete New default workflow',exact:true}).waitFor();
    assert.equal((await page.evaluate(file=>window.ArchHubAPI.readSessionModel(file),saved.path)).state,'open');
    const restoredState=JSON.parse(fs.readFileSync(saved.path,'utf8')).properties.state;
    assert.equal(restoredState,'open','Restore persisted through the session owner');
    console.log('PASS Home archived workflow survives reload -> Restore -> visible active row and disk state open');
    await page.screenshot({path:path.join(input.proof,'home-live-restored.png'),fullPage:true});
    // Keep the existing archive end-state court as well as the new Restore round trip.
    await page.getByRole('button',{name:'Delete New default workflow',exact:true}).click();
    await page.waitForFunction(file=>window.ArchHubAPI.getSnapshot().graphs.some(row=>row.path===file&&row.state==='archived'),saved.path);
    assert.equal(JSON.parse(fs.readFileSync(saved.path,'utf8')).properties.state,'archived');
    fs.writeFileSync(path.join(input.proof,'home-live-receipt.json'),JSON.stringify({projectId:project.id,taskId:task.taskId,taskPath:task.path,workflowPath:saved.path,workflowRestoreState:restoredState},null,2));
    await page.screenshot({path:path.join(input.proof,'home-live-after.png'),fullPage:true});
    console.log('PASS visible saved workflow Delete -> session model and disk archive read-back -> row removed; workflow file retained');
    assert.deepEqual(errors,[],'no browser runtime errors');
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
