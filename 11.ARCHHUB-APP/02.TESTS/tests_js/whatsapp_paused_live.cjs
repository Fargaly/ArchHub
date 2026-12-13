// WAPAUSED on the compiled Studio: "WhatsApp approvals paused" is a Home card in plain words, the linked ids shown as
// phone numbers (raw ids behind a closed Advanced), with one click "These numbers are mine" and no QR or pairing step;
// after the click the card resolves. Driven by 02.TESTS/tests_replica/test_whatsapp_paused_card.py.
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
      json: {ok: true, admitted: true, state: 'admitted', subject: 'wa-paused-test', email: 'wa-paused@example.test'}}));
    await page.goto(input.url);
    const row = page.locator('[data-hbrow="approval:whatsapp:numbers"]');
    await row.waitFor({timeout: 30000});
    assert.equal(await row.locator('.hbname').innerText(), 'WhatsApp approvals paused');
    assert.equal(await row.locator('.hbr2').innerText(), 'Approving from your phone is paused until you confirm these linked numbers are yours.');
    assert.deepEqual(await row.locator('[data-hbnumber]').allInnerTexts(), input.numbers, 'ids shown as phone numbers');
    const detail = row.locator('[data-hbnoticedetail="whatsapp:numbers"]');
    assert.equal(await detail.evaluate(node => node.open), false, 'raw ids start closed');
    for (const id of input.ids) assert.equal(await row.getByText(id).isVisible(), false, 'raw id hidden: ' + id);
    const raw = await detail.evaluate(node => node.textContent);
    for (const id of input.ids) assert.ok(raw.includes(id), 'raw id under Advanced: ' + id);
    assert.ok(!/QR|scan|pair/i.test(await row.innerText()), 'no QR or pairing step');
    assert.equal(await row.locator('[data-hbnoticeseen]').count(), 0, 'a paused channel is not dismissed with OK');
    const mine = row.locator('[data-hbconfirmnumbers="whatsapp:numbers"]');
    assert.equal(await mine.innerText(), 'These numbers are mine');
    await shot(page, '1-before');
    await mine.click();
    await row.waitFor({state: 'detached', timeout: 30000});
    await page.waitForTimeout(1500);  // a full snapshot later it stays resolved
    assert.equal(await row.count(), 0, 'the card resolved');
    await shot(page, '2-after');
    assert.deepEqual(errors, []);
    console.log('WAPAUSED OK');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
