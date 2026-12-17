const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const {chromium} = require('playwright');

(async () => {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  const full = fs.readdirSync(input.browserCache).filter(n => /^chromium-\d+$/.test(n)).sort().at(-1);
  const browser = await chromium.launch({headless:true, executablePath:path.join(input.browserCache, full, 'chrome-win64/chrome.exe')});
  try {
    const context = await browser.newContext({viewport:{width:1366,height:900}});
    await context.addCookies([{name:'archhub_studio',value:input.cookie,url:input.url}]);
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.route('**/api/universal/desktop-access', route => route.fulfill({json:{ok:true,admitted:true,state:'admitted',subject:'approval-test'}}));
    let raced = false;
    await page.route('**/api/universal/workshop', async route => {
      const body = route.request().postDataJSON();
      if (body.function === 'answerApproval' && body.args[3] === 'approve' && !raced) {
        raced = true;
        const args = [...body.args]; args[3] = 'deny';
        const response = await context.request.post(route.request().url(), {headers:route.request().headers(),data:{...body,args}});
        assert.equal(response.status(),200);
      }
      await route.continue();
    });
    await page.goto(input.url);
    await page.locator('[data-home-board]').waitFor({timeout:30000});
    const item = page.locator('[data-hbgroupitem]').first();
    await item.waitFor({timeout:30000});
    assert.match(await item.innerText(), /Rename walls in current Revit model \(name not supplied\) \/ current view \(name not supplied\)/);
    assert.ok(!(await item.innerText()).includes('C_SHARP_SENTINEL'));
    await item.locator('summary').click();
    assert.ok((await item.innerText()).includes('C_SHARP_SENTINEL'));
    await item.locator('summary').click();
    await item.locator('[data-hbok]').click();
    await page.locator('[data-design="approval.closed"]').waitFor();
    assert.equal(await page.locator('[data-design="approval.closed"]').innerText(),'This request already closed. Removed from Needs you.');
    assert.ok(raced);
    const heading = await page.locator('.hbhi h1').boundingBox();
    const notice = await page.locator('[data-design="approval.closed"]').boundingBox();
    assert.ok(notice.y >= heading.y + heading.height, 'status line must not cover the Home heading');
    assert.ok(!(await page.locator('body').innerText()).includes('This approval is closed.'));
    const pending = await page.evaluate(() => window.ArchHubAPI.getSnapshot().approvals.filter(c => c.status==='pending').map(c=>c.id));
    assert.ok(!pending.includes(input.expired) && !pending.includes(input.decided));
    assert.equal(await page.locator('[data-hbgroupitem]').count(),1,'only the still-pending group member remains');
    assert.deepEqual(errors,[]);
    await page.screenshot({path:input.screenshot});
    console.log('HOME DECIDED APPROVAL OK: compiled Chromium, summary, disclosure, concurrent close, stale filtering');
  } finally { await browser.close(); }
})().catch(error => {console.error(error.stack);process.exitCode=1;});
