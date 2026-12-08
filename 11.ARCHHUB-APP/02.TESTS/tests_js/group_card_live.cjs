// GROUPCARD: on the compiled Studio, held deletes of one kind from one asker are ONE row in Home's approvals rows,
// each request listed with its own Approve/Reject (a real group is pick-only); Reject all denies every one, leaves a
// "nothing ran" notice until OK. Driven by 02.TESTS/tests/test_group_card_built_studio.py.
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
  try {
    const context = await browser.newContext({viewport: {width: 1920, height: 1032}});
    await context.addCookies([{name: 'archhub_studio', value: input.cookie, url: input.url}]);
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/api/universal/desktop-access', route => route.fulfill({
      json: {ok: true, admitted: true, state: 'admitted', subject: 'group-card-test', email: 'group-card@example.test'}}));
    await page.goto(input.url);
    const group = page.locator('[data-hbgroup]');
    await group.waitFor({timeout: 30000});
    assert.equal(await group.count(), 1, 'one group row');
    assert.equal(await page.locator('[data-hbgroupitem]').count(), input.count, 'every request listed inside it');
    assert.equal(await page.locator('[data-hbrow^="approval:app:ask:"]').count(), 0, 'no request is its own row');
    assert.equal(await page.locator('[data-hbgroupok]').count(), 0, 'a real group offers no Approve all');
    const text = await group.innerText();
    assert.ok(/Reject all/.test(text) && /one by one/.test(text), text);
    assert.ok(!/app:ask:|session-[0-9a-f]{6}|[{}]/.test(text), 'no ids or JSON: ' + text);
    if (input.shots) await page.screenshot({path: path.join(input.shots, 'group-card-desktop.png')});
    await page.setViewportSize({width: 400, height: 860});
    await group.scrollIntoViewIfNeeded();
    if (input.shots) await page.screenshot({path: path.join(input.shots, 'group-card-phone.png')});
    await page.setViewportSize({width: 1920, height: 1032});
    await page.locator('[data-hbgroupno]').click();
    await page.waitForFunction(() => !(window.ArchHubAPI.getSnapshot().approvals || []).some(card => card.status === 'pending'), null, {timeout: 30000});
    const notice = page.locator('[data-hbnoticeseen]');
    await notice.waitFor({timeout: 10000});
    assert.ok(/nothing ran/.test(await page.locator('[data-hbrow^="approval:app:group:"]').innerText()));
    if (input.shots) await page.screenshot({path: path.join(input.shots, 'group-card-notice.png')});
    await notice.click();
    await page.waitForFunction(() => !document.querySelector('[data-hbnoticeseen]'), null, {timeout: 10000});
    assert.deepEqual(errors, []);
    console.log('GROUPCARD OK');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
