// PHONEAPPROVE (res-094 brief A), two real-browser checks driven by 02.TESTS/tests/test_phone_approve_live.py:
//  settings: compiled Studio, isolated profile: Settings › Connections › Phone and cloud holds the four phone rows as
//            real Settings-owner controls, and Ask on the phone saves.
//  phone:    the archhub.io phone page at phone width shows the designed Approve card and sends Approve as the exact
//            card and digest. The api.archhub.io origin is answered here (no network).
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
    if (input.mode === 'settings') {
      const context = await browser.newContext({viewport: {width: 1600, height: 1000}});
      await context.addCookies([{name: 'archhub_studio', value: input.cookie, url: input.url}]);
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.route('**/api/universal/desktop-access', route => route.fulfill({
        json: {ok: true, admitted: true, state: 'admitted', subject: 'phone-test', email: 'phone@example.test'}}));
      await page.goto(input.url);
      await page.locator('.app-rail button[aria-label="Settings"]').click();
      await page.getByRole('navigation', {name: 'Settings categories'}).getByRole('button', {name: 'Connections', exact: true}).click();
      const card = page.locator('[data-design-section="Phone and cloud"]');
      await card.waitFor({timeout: 30000});
      for (const id of ['phoneAsk', 'phoneAway', 'phoneAwayMins', 'phoneSecs', 'phoneThen']) {
        const row = card.locator('[data-row="' + id + '"]');
        await row.waitFor({timeout: 30000});
        assert.equal(await row.locator('[data-soon]').count(), 0, id + ' is a real control, not Coming soon');
        assert.ok(await row.locator('input,select,[role="switch"]').count() > 0, id + ' has a control');
      }
      assert.ok((await card.locator('[data-row="phone"]').innerText()).includes('api.archhub.io/m'));
      await card.scrollIntoViewIfNeeded();
      if (input.shots) await card.screenshot({path: path.join(input.shots, 'phone-settings-off.png')});
      await card.locator('[data-row="phoneAsk"] [role="switch"]').click();
      await page.waitForFunction(() => document.querySelector('[data-row="phoneAsk"] [role="switch"]')?.getAttribute('aria-checked') === 'true', null, {timeout: 15000});
      if (input.shots) await card.screenshot({path: path.join(input.shots, 'phone-settings-on.png')});
      assert.deepEqual(errors, []);
      console.log('PHONEAPPROVE SETTINGS OK');
    } else {
      const context = await browser.newContext({viewport: {width: 375, height: 812}, isMobile: true, hasTouch: true});
      const page = await context.newPage();
      const decided = [];
      let pending = [input.card];
      await page.route('https://api.archhub.io/**', async route => {
        const request = route.request(), url = new URL(request.url());
        if (url.pathname === '/m') return route.fulfill({contentType: 'text/html', body: input.page});
        if (url.pathname === '/v1/phone/approvals' && request.method() === 'GET')
          return route.fulfill({json: {ok: true, armed: true, away: true, cards: pending}});
        if (url.pathname === '/v1/phone/approvals' && request.method() === 'PATCH') {
          decided.push(request.postDataJSON()); pending = [];
          return route.fulfill({json: {ok: true, id: input.card.id, status: 'approved'}});
        }
        return route.fulfill({status: 404, body: ''});
      });
      await page.goto('https://api.archhub.io/m');
      const card = page.locator('.approve-card');
      await card.waitFor({timeout: 15000});
      const text = await card.innerText();
      assert.ok(/needs your approval/i.test(text) && text.includes(input.card.title) && text.toLowerCase().includes(input.card.who.toLowerCase()), text);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth), 'no sideways scroll at phone width');
      if (input.shots) await page.screenshot({path: path.join(input.shots, 'phone-page-card.png')});
      await card.getByRole('button', {name: 'Approve'}).click();
      await page.getByText('Nothing needs you.').waitFor({timeout: 15000});
      assert.deepEqual(decided, [{id: input.card.id, digest: input.card.digest, decision: 'approve'}]);
      if (input.shots) await page.screenshot({path: path.join(input.shots, 'phone-page-after.png')});
      console.log('PHONEAPPROVE PHONE OK');
    }
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
