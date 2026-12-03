// Phone train T2, driven by 02.TESTS/tests/test_phone_studio_live.py: a phone-sized real browser opens the CLOUD address
// and gets this PC's own Studio through the account tunnel. Only the first, baseline timing opens the PC directly.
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
  const shot = async (page, name) => { if (input.shots) await page.screenshot({path: path.join(input.shots, name)}); };
  try {
    if (input.direct) {  // the same Studio straight from this PC, for the budget comparison only
      const local = await browser.newContext({viewport: {width: 390, height: 844}});
      const lp = await local.newPage();
      await lp.route('**/api/universal/desktop-access', route => route.fulfill({
        json: {ok: true, admitted: true, state: 'admitted', subject: 'phone-test', email: 'phone-owner@example.test'}}));
      const begun = Date.now();
      await lp.goto(input.direct);
      await lp.getByText('Export issue package').first().waitFor({timeout: 60000});
      console.log('direct home ms', Date.now() - begun);
      await local.close();
    }
    const context = await browser.newContext({viewport: {width: 390, height: 844}, deviceScaleFactor: 2, isMobile: true, hasTouch: true});
    await context.addCookies([{name: 'archhub_session', value: input.token, url: input.url}]);
    const page = await context.newPage();
    const errors = [], bodies = [];
    page.on('console', m => { if (m.type() === 'error' || m.type() === 'warning') errors.push('console: ' + m.text().slice(0, 300)); });
    page.on('pageerror', error => errors.push(error.message));
    page.on('response', async response => { try { bodies.push(await response.text()); } catch (_) { /* redirects */ } });
    // Identity is the account's own check (desktop access); this run stands in for an admitted account.
    await page.route('**/api/universal/desktop-access', route => route.fulfill({
      json: {ok: true, admitted: true, state: 'admitted', subject: 'phone-test', email: 'phone-owner@example.test'}}));
    const started = Date.now();
    await page.goto(input.url + '/studio/');
    assert.ok(page.url().startsWith(input.url + '/studio/'), 'stays on the cloud address: ' + page.url());
    await page.getByText('Export issue package').first().waitFor({timeout: 60000});
    console.log('home ms', Date.now() - started);
    await page.waitForTimeout(800);
    await shot(page, 'phone-home-390.png');
    const width = await page.evaluate(() => document.documentElement.scrollWidth);
    console.log('scrollWidth', width);
    if (input.mode === 'probe') { console.log('PHONE STUDIO OK'); return; }
    assert.ok(width <= 390, 'no sideways scroll at phone width: ' + width);
    assert.ok(await page.locator('nav.app-rail').evaluate(n => n.getBoundingClientRect().top > 700), 'the rail is the bottom bar');
    const tapped = Date.now();
    await page.getByText('Export issue package').first().click();
    await page.locator('.dslot[aria-label=Thread]').getByText('Transmittal zipped').first().waitFor({timeout: 30000});
    console.log('thread ms', Date.now() - tapped);
    await page.waitForTimeout(500);
    const composer = await page.locator('form[data-design="composer.surface"]').first().boundingBox();
    assert.ok(composer && composer.x >= 0 && composer.x + composer.width <= 390 && composer.y + composer.height <= 844 - 56,
      'the thread composer sits on screen above the bottom bar: ' + JSON.stringify(composer));
    await shot(page, 'phone-thread-390.png');
    if (input.shots) fs.writeFileSync(path.join(input.shots, 'thread-outline.txt'), await page.evaluate(() => {
      const out = [], walk = (el, d) => { if (d > 9) return; const r = el.getBoundingClientRect();
        out.push(' '.repeat(d) + el.tagName.toLowerCase() + (el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\s+/).join('.') : '')
          + [...el.attributes].filter(a => a.name.startsWith('data-') || a.name === 'aria-label').map(a => '[' + a.name + '=' + a.value.slice(0, 30) + ']').join('')
          + ' ' + Math.round(r.x) + ',' + Math.round(r.y) + ' ' + Math.round(r.width) + 'x' + Math.round(r.height));
        [...el.children].forEach(c => walk(c, d + 1)); };
      walk(document.querySelector('.app-window'), 0); return out.join(String.fromCharCode(10)); }));
    for (const secret of input.secrets) assert.ok(!bodies.some(text => text.includes(secret)), 'a boot secret reached the phone');
    assert.deepEqual(errors, []);
    console.log('PHONE STUDIO OK');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });
