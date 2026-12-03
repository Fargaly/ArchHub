// APPROVEALL: on the compiled Studio with many held cards, Home says who asks, what it does and where; one Approve
// click closes its card within 1 s; Approve all clears every card. Real owners, a seeded isolated Workshop.
// Driven by 02.TESTS/tests/test_approve_payload.py::test_approve_one_click_and_approve_all_on_the_built_studio.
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
    const context = await browser.newContext({viewport: {width: 1440, height: 900}});
    await context.addCookies([{name: 'archhub_studio', value: input.cookie, url: input.url}]);
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/api/universal/desktop-access', route => route.fulfill({
      json: {ok: true, admitted: true, state: 'admitted', subject: 'approve-all-test', email: 'approve-all@example.test'}}));
    await page.goto(input.url);
    const pending = () => page.evaluate(() => (window.ArchHubAPI?.getSnapshot().approvals || []).filter(card => card.status === 'pending').map(card => card.id));
    await page.waitForFunction(count => (window.ArchHubAPI?.getSnapshot().approvals || []).filter(card => card.status === 'pending').length === count, input.count, {timeout: 30000});
    const one = page.locator('[data-hbok="' + input.one + '"]');
    await one.waitFor({timeout: 30000});
    // WHO asks, WHAT it does and WHERE, in plain words on the Home row: no ids, no JSON.
    const row = await page.locator('[data-hbrow="approval:' + input.one + '"]').innerText();
    for (const words of [input.who, input.what, input.where]) assert.ok(row.includes(words), 'the row says ' + words + ': ' + row);
    assert.ok(!/app:ask:|session-[0-9a-f]{6}|[{}]/.test(row), 'no ids or JSON on the row: ' + row);
    // One click: the card closes within 1 s.
    const started = Date.now();
    await one.click();
    await page.waitForFunction(id => !document.querySelector('[data-hbok="' + id + '"]')
      && window.ArchHubAPI.getSnapshot().approvals.find(card => card.id === id)?.status !== 'pending', input.one, {timeout: 1000});
    const oneMs = Date.now() - started;
    console.log('APPROVE-ONE-MS=' + oneMs);
    assert.ok(oneMs <= 1000, 'one Approve closed its card in ' + oneMs + ' ms');
    assert.ok(!(await pending()).includes(input.one));
    // Approve all: every other card, from one button.
    const all = page.locator('[data-hbokall]');
    assert.ok((await all.innerText()).includes('Approve all'));
    const began = Date.now();
    await all.click();
    await page.waitForFunction(() => !(window.ArchHubAPI.getSnapshot().approvals || []).some(card => card.status === 'pending'), null, {timeout: 30000});
    console.log('APPROVE-ALL-MS=' + (Date.now() - began));
    assert.equal(await page.locator('[data-hbokall]').count(), 0, 'nothing left to approve');
    const alerts = await page.locator('[role="alert"]').allInnerTexts();
    // Gate 98cc3fe: no false "graph changed ... Retry" banner after a successful Approve all.
    assert.ok(!alerts.some(text => /could not be approved|did not respond|changed while|Retry/.test(text)), alerts.join(' | '));
    if (input.shots) await page.screenshot({path: path.join(input.shots, 'approve-all-done.png')});
    assert.deepEqual(errors, []);
    console.log('APPROVEALL OK');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
