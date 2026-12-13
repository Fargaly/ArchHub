// GROUPREAD: on the compiled Studio, a group card shows each request in full before any Approve can be pressed (card
// rule: what, who, where): Home's group row and the Canvas Workshop dock show every member's exact text and its To
// name; while a member's text has not arrived, its Approve and the group's stay disabled.
// Driven by 02.TESTS/tests/test_group_card_built_studio.py::test_a_group_card_shows_each_request_in_full_before_approve.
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
      json: {ok: true, admitted: true, state: 'admitted', subject: 'group-read-test', email: 'group-read@example.test'}}));
    // First load: the owner's group answer arrives without one member's text (as before it has rendered).
    let blank = true;
    await page.route('**/api/universal/workshop', async route => {
      if (!blank || !/listApprovals/.test(route.request().postData() || '')) return route.continue();
      const response = await route.fetch(), body = await response.json();
      for (const card of body.result || []) if (card.approvalKind === 'group') card.members[0].text = '';
      return route.fulfill({response, json: body});
    });
    await page.goto(input.url);
    const group = page.locator('[data-hbgroup]');
    await group.waitFor({timeout: 30000});
    const first = input.members[0].id;
    await page.locator('[data-hbok="' + input.members[1].id + '"]').waitFor();
    for (const {id} of input.members)
      assert.equal(await page.locator('[data-hbok="' + id + '"]').isDisabled(), true, 'Approve waits until every request is shown: ' + id);
    assert.equal(await page.locator('[data-hbgrouptext="' + first + '"]').count(), 0);
    // Every member's text arrives: each request shows its exact sent text and its To name, then Approve works.
    blank = false;
    await page.reload();
    await group.waitFor({timeout: 30000});
    for (const {id, text, to} of input.members) {
      assert.equal(await page.locator('[data-hbgrouptext="' + id + '"]').innerText(), text, 'the full text of ' + id);
      assert.equal(await page.locator('[data-hbgroupto="' + id + '"]').innerText(), 'To ' + to, 'the destination of ' + id);
      assert.equal(await page.locator('[data-hbok="' + id + '"]').isDisabled(), false, 'Approve is live once shown: ' + id);
    }
    if (input.shots) await page.screenshot({path: path.join(input.shots, 'group-read-home.png')});
    // The Canvas Workshop dock: the same requests in full.
    await page.locator('[data-home-task="' + input.task + '"]').first().dblclick();
    const dock = page.locator('[data-dock-workshop] [data-ws-group]');
    await dock.waitFor({timeout: 30000});
    for (const {id, text, to} of input.members) {
      assert.equal(await dock.locator('[data-ws-grouptext="' + id + '"]').innerText(), text, 'the dock shows ' + id);
      assert.equal(await dock.locator('[data-ws-groupto="' + id + '"]').innerText(), 'To ' + to);
    }
    if (input.shots) await page.screenshot({path: path.join(input.shots, 'group-read-dock.png')});
    assert.deepEqual(errors, []);
    console.log('GROUPREAD OK');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
