// WhatsApp chat picker in the compiled Studio on an isolated real server (driven by
// 02.TESTS/tests/test_whatsapp_chat_picker_live.py): Settings > Connections > WhatsApp shows "All chats" with the list
// greyed; turning it off, ticking one chat and saving shows "1 chat chosen", and a reload reads the same choice.
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');

(async () => {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  const newest = pattern => fs.readdirSync(input.browserCache).filter(name => pattern.test(name)).sort((a, b) => Number(b.split('-').at(-1)) - Number(a.split('-').at(-1)))[0];
  const full = newest(/^chromium-\d+$/), shell = newest(/^chromium_headless_shell-\d+$/);
  const executablePath = full ? path.join(input.browserCache, full, 'chrome-win64/chrome.exe') : path.join(input.browserCache, shell, 'chrome-headless-shell-win64/chrome-headless-shell.exe');
  const browser = await chromium.launch({headless: true, executablePath});
  const report = {errors: []};
  const shot = async (page, name) => { if (input.shots) { fs.mkdirSync(input.shots, {recursive: true}); await page.screenshot({path: path.join(input.shots, name)}); } };
  try {
    const context = await browser.newContext({viewport: {width: 1440, height: 960}});
    await context.addCookies([{name: 'archhub_studio', value: input.cookie, url: input.url}]);
    const page = await context.newPage();
    await page.route('**/api/universal/desktop-access', route => route.fulfill({json: {ok: true, admitted: true, state: 'admitted', subject: 'picker-test', email: 'picker@example.test'}}));
    page.on('pageerror', error => report.errors.push(error.message));
    const open = async () => {
      await page.goto(input.url);
      await page.locator('.app-rail button[aria-label="Settings"]').click();
      await page.getByRole('navigation', {name: 'Settings categories'}).getByRole('button', {name: 'Connections', exact: true}).click();
      await page.locator('.sheet-connection-tile', {hasText: 'WhatsApp'}).first().click();
      const picker = page.locator('section[aria-label="WhatsApp chats"]');
      await picker.locator('ul[aria-label="Chats"] li').first().waitFor({timeout: 60000});
      return picker;
    };
    const consoleErrors = [];
    page.on('console', message => { if (message.type() === 'error') consoleErrors.push(message.text()); });
    let picker;
    try { picker = await open(); }
    catch (error) {
      const text = await page.evaluate(() => (document.body?.innerText || '').slice(0, 400)).catch(() => '?');
      await shot(page, 'whatsapp-chats-failed.png');
      throw Error(error.message + ' | page: ' + page.url() + ' | text: ' + JSON.stringify(text) + ' | errors: ' + JSON.stringify(report.errors) + ' | console: ' + JSON.stringify(consoleErrors.slice(0, 5)));
    }
    report.before = await picker.locator('small[role="status"]').innerText();
    report.greyed = await picker.locator('ul[aria-label="Chats"] input[type=checkbox]').evaluateAll(boxes => boxes.length > 0 && boxes.every(box => box.disabled && box.checked));
    await shot(page, 'whatsapp-chats-all-1440.png');
    await picker.getByRole('switch', {name: 'All chats'}).click();
    await picker.locator('li', {hasText: 'Sample Group'}).locator('input[type=checkbox]').check();
    await picker.getByPlaceholder('Search chats').fill('group');
    await page.waitForTimeout(800);
    await shot(page, 'whatsapp-chats-choosing-1440.png');
    await picker.getByPlaceholder('Search chats').fill('');
    await picker.getByRole('button', {name: 'Save chats'}).click();
    await picker.locator('small[role="status"]', {hasText: 'chosen'}).waitFor({timeout: 30000});
    report.after = await picker.locator('small[role="status"]').innerText();
    await shot(page, 'whatsapp-chats-saved-1440.png');
    picker = await open();
    await picker.locator('small[role="status"]', {hasText: 'chosen'}).waitFor({timeout: 30000});
    report.reloaded = await picker.locator('small[role="status"]').innerText();
    report.ticked = await picker.locator('li').evaluateAll(rows => rows.filter(row => row.querySelector('input:checked')).map(row => row.querySelector('span').textContent));
    await context.close();
  } finally {
    await browser.close();
  }
  console.log(JSON.stringify(report));
})().catch(error => { console.error(error.stack || error); process.exit(1); });
