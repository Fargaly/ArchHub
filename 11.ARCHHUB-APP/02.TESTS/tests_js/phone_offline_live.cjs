// Phone T4 (founder 2026-12-03), driven by 02.TESTS/tests/test_phone_offline_live.py: no PC online. The phone opens
// api.archhub.io/studio/ and gets the ONE Studio its PC last served (offline_studio keeps it; studio.html with boot
// {"offline": true}); the account comes from /v1/me; chat answers on the cloud model (/v1/offline/chat); any other
// Studio request gets the tunnel's 503 (X-ArchHub-PC: offline) and the Studio says it waits for a PC.
// The api.archhub.io origin is answered here from the PC server's own files (no network).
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
    const page = await context.newPage();
    const errors = [], chats = [], refused = [], consoleLines = [], bad = [];
    page.on('console', message => consoleLines.push(message.type() + ': ' + message.text()));
    page.on('response', response => { if (response.status() >= 400) bad.push(response.status() + ' ' + new URL(response.url()).pathname); });
    page.on('pageerror', error => errors.push(error.message));
    await page.route('https://api.archhub.io/**', async route => {
      const request = route.request(), url = new URL(request.url());
      if (url.pathname === '/studio' || url.pathname === '/studio/')
        return route.fulfill({contentType: 'text/html; charset=utf-8', body: input.html, headers: {'X-ArchHub-PC': 'offline'}});
      if (url.pathname.startsWith('/studio/') || url.pathname.startsWith('/assets/') || url.pathname === '/api/commands') {
        // What the tunnel carried while the PC was online (with the PC's own session), kept by the cloud.
        const answer = await route.fetch({url: input.pc + url.pathname, headers: {cookie: 'archhub_studio=' + input.cookie,
          'X-ArchHub-Session': input.token, 'X-ArchHub-CSRF': input.csrf, 'X-ArchHub-Renderer': 'studio'}});
        return route.fulfill({response: answer, headers: {...answer.headers(), 'x-archhub-pc': 'offline'}});
      }
      if (url.pathname === '/v1/me') return route.fulfill({json: {email: 'phone@example.test', plan: 'trial'}});
      if (url.pathname === '/v1/offline/chat' && request.method() === 'PATCH') {
        chats.push(request.postDataJSON());
        return route.fulfill({contentType: 'text/event-stream', headers: {'X-ArchHub-PC': 'offline'},
          body: 'data: {"choices":[{"delta":{"content":"Cloud says: "}}]}\n\ndata: {"choices":[{"delta":{"content":"the tower has 12 sheets."}}]}\n\ndata: [DONE]\n\n'});
      }
      if (url.pathname.startsWith('/api/')) {
        if (request.method() !== 'GET') refused.push(url.pathname);
        return route.fulfill({status: 503, json: {ok: false, error: 'ArchHub is not open on any of your PCs.'}, headers: {'X-ArchHub-PC': 'offline'}});
      }
      return route.fulfill({status: 404, body: ''});
    });
    await page.goto('https://api.archhub.io/studio/');
    const home = page.locator('.global-composer');
    await home.waitFor({timeout: 60000}).catch(async error => {
      await shot(page, 'offline-boot-failed');
      console.error(JSON.stringify({errors, console: [...new Set(consoleLines)].slice(0, 30), bad: [...new Set(bad)]}, null, 1));
      throw error; });
    await page.locator('text=/Your PC is offline/ >> visible=true').first().waitFor({timeout: 30000}).catch(async error => { await shot(page, 'offline-notice-missing'); throw error; });
    const widths = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
    assert.ok(widths[0] <= widths[1], 'no sideways scroll at phone width: ' + widths);
    await shot(page, 'phone-offline-home');
    const message = home.getByLabel('Message', {exact: true});
    await message.fill('how many sheets in the tower?');
    await message.press('Enter');
    await page.getByText('the tower has 12 sheets.').first().waitFor({timeout: 60000}).catch(async error => { await shot(page, 'offline-chat-failed'); throw error; });
    assert.deepEqual(chats.map(body => body.text), ['how many sheets in the tower?']);
    await shot(page, 'phone-offline-chat');
    assert.deepEqual(errors, []);
    console.log('PHONEOFFLINE OK ' + JSON.stringify({chats: chats.length, widths, refusedWrites: [...new Set(refused)]}));
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
