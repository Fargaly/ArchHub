// Called by test_canvas_projects_save.py: actual HTTP owner, compiled Studio, actual disk read-back.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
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
    fs.writeFileSync(path.join(createdPath,'keep.txt'),'Project files stay intact.');
    await dialog.getByRole('button',{name:'Close dialog',exact:true}).click();
    await page.locator('[data-hbproj="Browser project"]').getByRole('button',{name:'Delete Browser project',exact:true}).click();
    await page.waitForFunction(id=>!window.ArchHubAPI.getSnapshot().workspaces.some(row=>row.id===id),project.id);
    assert.ok(!JSON.parse(fs.readFileSync(input.workspaceStore,'utf8')).roots.some(row=>row.root_id===project.id),'Delete persisted project unregister');
    assert.equal(fs.readFileSync(path.join(createdPath,'keep.txt'),'utf8'),'Project files stay intact.');
    console.log('PASS Home New project -> actual creation dialog -> disk and workspace register read-back -> visible Delete unregisters and keeps files');

    await page.locator('[data-home-task="'+task.taskId+'"]').getByRole('button',{name:'Delete Browser archive session',exact:true}).click();
    await page.waitForFunction(id=>!window.ArchHubAPI.getSnapshot().tasks.some(row=>row.id===id&&row.status!=='ARCHIVED'),task.taskId);
    assert.equal(await page.locator('[data-home-task="'+task.taskId+'"]').count(),0);
    assert.ok(fs.existsSync(task.path),'task archive retains the saved session file');
    console.log('PASS visible ordinary session Delete -> actual Workshop archive -> row removed; saved file retained');

    await page.getByRole('button',{name:'Delete New default workflow',exact:true}).click();
    await page.waitForFunction(async file=>(await window.ArchHubAPI.readHomeLayout()).homeLayout.hidden.includes(file),saved.path);
    await page.getByRole('button',{name:'Delete New default workflow',exact:true}).waitFor({state:'detached',timeout:5000});
    assert.equal(await page.getByRole('button',{name:'Delete New default workflow',exact:true}).count(),0);
    assert.equal(JSON.parse(fs.readFileSync(saved.path,'utf8')).title,'New default workflow');
    fs.writeFileSync(path.join(input.proof,'home-live-receipt.json'),JSON.stringify({projectId:project.id,taskId:task.taskId,taskPath:task.path,workflowPath:saved.path},null,2));
    await page.screenshot({path:path.join(input.proof,'home-live-after.png'),fullPage:true});
    console.log('PASS visible saved workflow Delete -> actual Home owner hidden read-back -> row removed; workflow file retained');
    assert.deepEqual(errors,[],'no browser runtime errors');
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
