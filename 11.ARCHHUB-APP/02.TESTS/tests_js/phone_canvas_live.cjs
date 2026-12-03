// Phone T3 (founder 2026-12-03), driven by 02.TESTS/tests/test_phone_canvas_live.py: the ONE Studio at 390px with a
// PC online (the studio tunnel carries it unchanged, so the PC's own server is the same page). A canvas opens, fits the
// width, a tapped node opens the Inspector as a bottom sheet inside the screen, a parameter edit lands in the file and
// re-solves, and Run is on the top bar.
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
  const shot = async (page, name) => { if (input.shots) await page.screenshot({path: path.join(input.shots, name + '.png')}); };
  try {
    const context = await browser.newContext({viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true});
    await context.addCookies([{name: 'archhub_studio', value: input.cookie, url: input.url}]);
    context.setDefaultTimeout(20000);
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/api/universal/desktop-access', route => route.fulfill({
      json: {ok: true, admitted: true, state: 'admitted', subject: 'phone-test', email: 'phone@example.test'}}));
    await page.goto(input.url, {waitUntil: 'domcontentloaded'});
    await page.waitForFunction(() => window.ArchHubAPI && !document.getElementById('studio-boot') && document.querySelector('[data-home-ready]'), null, {timeout: 60000});
    await page.locator('.app-rail button[aria-label="Canvas"]').first().click();   // the phone's bottom bar
    await page.evaluate(file => window.ArchHubAPI.openSession(file), input.file);
    const card = page.locator('.react-flow__node[data-id="width"]').first();
    await card.waitFor().catch(async error => { await shot(page, 'phone-canvas-failed'); throw error; });
    const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);
    assert.ok(await fits(), 'no sideways scroll at phone width');
    const box = await page.locator('.node-canvas').first().boundingBox();
    assert.ok(box && box.x >= 0 && box.x + box.width <= 390 + 1 && box.width >= 300, 'the canvas takes the phone width: ' + JSON.stringify(box));
    await page.getByRole('button', {name: /Run/}).first().waitFor();
    await shot(page, 'phone-canvas');
    await card.locator('[data-node-card-title]').first().click();
    const inspector = page.locator('[data-node-inspector="width"]');
    await inspector.waitFor();
    await page.waitForTimeout(400);
    await shot(page, 'phone-canvas-inspector');
    const sheet = await page.locator('#canvas-inspection').boundingBox();
    assert.ok(sheet && sheet.y > 200 && sheet.y + sheet.height <= 844 + 1 && sheet.width >= 380, 'the Inspector is a bottom sheet: ' + JSON.stringify(sheet));
    const field = inspector.locator('input[type="number"], input:not([type]), input[type="text"]').first();
    await field.fill('42');
    await field.press('Enter');
    await page.waitForFunction(() => String(window.ArchHubAPI.getSessionDocument().nodes.find(n => n.id === 'width')?.params?.value) === '42', null, {timeout: 30000});
    assert.ok(await fits(), 'still no sideways scroll with the Inspector open');
    await page.evaluate(() => window.ArchHubAPI.saveSession());   // the pending autosave, written now (Ctrl+S)
    await shot(page, 'phone-canvas-edited');
    assert.deepEqual(errors, []);
    console.log('PHONECANVAS OK');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
