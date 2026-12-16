// Founder option C (2026-12-16) supersedes the undoable-only bulk limit.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const {chromium} = require('playwright');

(async () => {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  const newest = pattern => fs.readdirSync(input.browserCache).filter(name => pattern.test(name)).sort((a, b) => Number(b.split('-').at(-1)) - Number(a.split('-').at(-1)))[0];
  const full = newest(/^chromium-\d+$/), shell = newest(/^chromium_headless_shell-\d+$/);
  const executablePath = full ? path.join(input.browserCache, full, 'chrome-win64/chrome.exe') : path.join(input.browserCache, shell, 'chrome-headless-shell-win64/chrome-headless-shell.exe');
  const browser = await chromium.launch({headless: true, executablePath});
  const shot = async (page, name) => { if (input.shots) await page.screenshot({path: input.shots + name + '.png'}); };
  try {
    const context = await browser.newContext({viewport: {width: 1440, height: 900}});
    await context.addCookies([{name: 'archhub_studio', value: input.cookie, url: input.url}]);
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/api/universal/desktop-access', route => route.fulfill({
      json: {ok: true, admitted: true, state: 'admitted', subject: 'approve-count-test', email: 'approve-count@example.test'}}));
    await page.goto(input.url);
    const status = () => page.evaluate(() => Object.fromEntries((window.ArchHubAPI?.getSnapshot().approvals || [])
      .filter(card => card.approvalKind !== 'group').map(card => [card.id, card.status])));
    await page.waitForFunction(count => (window.ArchHubAPI?.getSnapshot().approvals || []).filter(card => card.approvalKind !== 'group' && card.status === 'pending').length === count,
                               input.bulk.length + 2, {timeout: 30000});
    assert.equal(await page.evaluate(id => window.ArchHubAPI.getSnapshot().approvals.find(card => card.id === id)?.triage?.class, input.unsure), 'unsure');
    const header = page.locator('[data-home-approve-all]');
    await header.waitFor({timeout: 30000});
    assert.equal(await header.innerText(), 'Approve all (' + (input.bulk.length + 2) + ')');
    assert.equal(await page.locator('[data-hbgroupok]').count(), 1, 'Home group keeps its own Approve all');
    let button = input.control === 'home-group' ? page.locator('[data-hbgroupok]').getByRole('button', {name: 'Approve all (' + input.bulk.length + ')', exact: true}) : header;
    if (input.control.startsWith('dock')) {
      await page.locator('[data-home-task="' + input.task + '"]').first().dblclick();
      const dockHeader = page.locator('[data-dock-workshop] [data-ws-approve-all]');
      await dockHeader.waitFor({timeout: 30000});
      assert.equal(await dockHeader.innerText(), 'Approve all (' + (input.bulk.length + 2) + ')');
      const group = page.locator('[data-dock-workshop] [data-ws-group]').getByRole('button', {name: 'Approve all (' + input.bulk.length + ')', exact: true});
      assert.equal(await group.count(), 1, 'dock group keeps its own Approve all');
      button = input.control === 'dock-group' ? group : dockHeader;
    }
    await shot(page, '1-ready');
    await button.click();
    const chosen = input.control.endsWith('group') ? input.bulk : [...input.bulk, input.send, input.unsure];
    const confirm = page.getByRole('dialog', {name: 'Approve ' + chosen.length + ' requests?', exact: true});
    await confirm.waitFor();
    assert.equal(await confirm.locator('[data-approval-irreversible]').count(), input.control.endsWith('group') ? 0 : 2);
    await confirm.getByRole('button', {name: 'Approve ' + chosen.length, exact: true}).click();
    await page.waitForFunction(ids => ids.every(id => (window.ArchHubAPI.getSnapshot().approvals || []).find(c => c.id === id)?.status === 'approved'), chosen, {timeout: 30000});
    const after = await status();
    for (const id of chosen) assert.equal(after[id], 'approved', id);
    if (input.control.endsWith('group')) {
      assert.equal(after[input.send], 'pending');assert.equal(after[input.unsure], 'pending');
    } else { assert.equal(after[input.send], 'approved');assert.equal(after[input.unsure], 'approved'); }
    assert.deepEqual(errors, []);
    console.log('APPROVECOUNT OK');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
