// REINSTALL on the compiled Studio: a safety check that failed because the install itself is broken shows
// "Reinstall ArchHub" on its Home card; his click calls the application-update route's 'repair' action once.
// Driven by 02.TESTS/tests_replica/test_repair_install.py; input.shots is a path prefix for screenshots.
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
    const posted = [];
    page.on('request', request => { if (request.url().endsWith('/api/universal/application-update') && request.method() === 'POST') posted.push(request.postDataJSON()); });
    await page.route('**/api/universal/desktop-access', route => route.fulfill({
      json: {ok: true, admitted: true, state: 'admitted', subject: 'reinstall-test', email: 'reinstall@example.test'}}));
    await page.goto(input.url);
    const row = page.locator('[data-hbrow="approval:hook-health:codex"]');
    await row.waitFor({timeout: 30000});
    assert.equal(await row.locator('.hbr2').innerText(), "Codex is paused: ArchHub's safety check file is missing.");
    const reinstall = row.locator('[data-hbnoticereinstall="hook-health:codex"]');
    assert.equal(await reinstall.count(), 1, 'a broken install offers Reinstall ArchHub');
    assert.equal((await reinstall.innerText()).trim(), 'Reinstall ArchHub');
    assert.equal(await row.locator('[data-hbnoticerepair]').count(), 0, 'no channel Repair that cannot help');
    if (input.shots) await page.screenshot({path: input.shots + '1-card.png'});
    await reinstall.click();
    await page.waitForFunction(() => window.ArchHubAPI.getSnapshot().update?.state === 'checking', null, {timeout: 30000});
    assert.deepEqual(posted, [{action: 'repair'}]);
    assert.deepEqual(errors, []);
    console.log('REINSTALL OK');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
