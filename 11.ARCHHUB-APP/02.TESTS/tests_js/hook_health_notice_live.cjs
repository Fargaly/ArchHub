// HOOKHEALTH on the compiled Studio: a failing Codex safety check (the native launcher's deny) is a notice on Home in
// plain words, the raw cause and the menu path behind Advanced; its one-step Repair runs the channel repair, the card
// shows the repaired state, then leaves Home. OK stays as dismiss.
// Driven by 02.TESTS/tests_replica/test_hook_fail_closed.py; input.phase is 'failing' or 'repair'; input.shots is a
// path prefix for the screenshots (before, repairing click, after).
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
    const context = await browser.newContext({viewport: {width: 1920, height: 1032}});
    await context.addCookies([{name: 'archhub_studio', value: input.cookie, url: input.url}]);
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/api/universal/desktop-access', route => route.fulfill({
      json: {ok: true, admitted: true, state: 'admitted', subject: 'hook-health-test', email: 'hook-health@example.test'}}));
    await page.goto(input.url);
    await page.waitForFunction(() => window.ArchHubAPI && window.ArchHubAPI.getSnapshot && Array.isArray(window.ArchHubAPI.getSnapshot().approvals),
                               null, {timeout: 30000});
    const row = page.locator('[data-hbrow="approval:hook-health:codex"]');
    await row.waitFor({timeout: 30000});
    const main = await row.locator('.hbr2').innerText();
    const words = input.phase === 'failing' ? "Codex is paused: ArchHub's Python is missing." : "Codex is paused: Codex's link to ArchHub is set up wrong.";
    assert.equal(main, words, 'Use-lens words only: ' + main);
    const detail = row.locator('[data-hbnoticedetail="hook-health:codex"]');
    assert.equal(await detail.evaluate(node => node.open), false, 'the raw detail starts closed');
    assert.equal(await detail.locator('summary').innerText(), 'Advanced');
    const fix = input.phase === 'failing' ? 'reinstall ArchHub' : 'Review channel repair';
    // The fix words inside Advanced (the card's own Reinstall ArchHub button carries the same words).
    assert.equal(await detail.getByText(fix).isVisible(), false, 'the raw detail is hidden until opened');
    const raw = await detail.evaluate(node => node.textContent);
    const cause = input.phase === 'failing' ? /interpreter is missing \(.*python\.exe\)/ : /registered without --within/;
    assert.ok(cause.test(raw) && raw.includes(fix), 'raw cause and fix behind Advanced: ' + raw);
    assert.equal(await row.locator('[data-hbnoticeseen="hook-health:codex"]').count(), 1, 'his OK is offered');
    const repair = row.locator('[data-hbnoticerepair="hook-health:codex"]');
    if (input.phase === 'failing') {
      assert.equal(await repair.count(), 0, 'a broken install offers no Repair that cannot help');
      assert.equal(await row.locator('[data-hbnoticereinstall="hook-health:codex"]').count(), 1, 'it offers Reinstall ArchHub');
      await shot(page, '1-before');  // Advanced closed, as he first sees it
      await detail.locator('summary').click();
      assert.equal(await detail.getByText(fix).isVisible(), true, 'Advanced opens on his click');
    } else {
      assert.equal(await repair.count(), 1, 'one-step Repair for a drifted registration');
      await repair.click();
      await row.getByText('Repaired. Codex can run again.').waitFor({timeout: 30000});
      assert.equal(await row.locator('.hbname').innerText(), 'Codex safety check repaired');
      assert.equal(await row.locator('[data-hbnoticeseen]').count(), 0, 'the repaired card has nothing to press');
      await shot(page, '2-repair-click');
      await row.waitFor({state: 'detached', timeout: 30000});
      await page.waitForTimeout(1500);  // a full snapshot after the card left: it does not come back
      assert.equal(await row.count(), 0, 'repaired: the card left Home');
      await shot(page, '3-after');
    }
    assert.deepEqual(errors, []);
    console.log('HOOKHEALTH OK ' + input.phase);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
