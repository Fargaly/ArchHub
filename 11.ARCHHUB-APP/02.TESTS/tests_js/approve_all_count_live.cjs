// APPROVECOUNT on the compiled Studio: Approve all was removed (Codex effects review 853be2354b30 #5, the installed
// build 0b5c1c3 has none). Cards marked recoverable by an old store + 1 send: the Workshop dock shows no Approve all
// button, only the plain reason, and every card still waits for its own Approve. Driven by
// 02.TESTS/tests/test_approve_all_count.py.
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
                               input.bulk.length + 1, {timeout: 30000});
    await page.locator('[data-home-task="' + input.task + '"]').first().dblclick();
    const none = page.locator('[data-dock-workshop] [data-ws-approve-none]');
    await none.waitFor({timeout: 30000});
    assert.equal(await none.innerText(), 'Nothing here can be approved all at once');
    assert.equal(await page.locator('[data-dock-workshop] [data-ws-approve-all]').count(), 0, 'no Approve all button');
    await shot(page, '1-none');
    const after = await status();
    for (const id of [...input.bulk, input.send]) assert.equal(after[id], 'pending', id);
    assert.deepEqual(errors, []);
    console.log('APPROVECOUNT OK');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
