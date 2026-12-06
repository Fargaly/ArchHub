// Release status coherence court, Studio side. One page stays open for the whole court (never reloaded).
// For each expected line on stdin it waits, without any trigger, until the app's own refresh shows that line in
// the Home news block and the update route answers it.
const fs = require('node:fs');
const path = require('node:path');
const readline = require('node:readline');
const {chromium} = require('playwright');

(async () => {
  const lines = readline.createInterface({input: process.stdin});
  const queue = [];
  let wake = null;
  lines.on('line', line => { queue.push(line); if (wake) { wake(); wake = null; } });
  const next = async () => { while (!queue.length) await new Promise(resolve => { wake = resolve; }); return JSON.parse(queue.shift()); };
  const input = await next();
  const newest = pattern => fs.readdirSync(input.browserCache).filter(name => pattern.test(name)).sort((a, b) => Number(b.split('-').at(-1)) - Number(a.split('-').at(-1)))[0];
  const full = newest(/^chromium-\d+$/), shell = newest(/^chromium_headless_shell-\d+$/);
  const executablePath = full ? path.join(input.browserCache, full, 'chrome-win64/chrome.exe') : path.join(input.browserCache, shell, 'chrome-headless-shell-win64/chrome-headless-shell.exe');
  const browser = await chromium.launch({headless: true, executablePath});
  try {
    const context = await browser.newContext({viewport: {width: 1920, height: 1032}});
    await context.addCookies([{name: 'archhub_studio', value: input.cookie, url: input.url}]);
    const page = await context.newPage();
    // Account admission is the cloud's answer (as home_look.cjs does); every other route is the real server.
    await page.route('**/api/universal/desktop-access', route => route.fulfill({json: {ok: true, admitted: true, state: 'admitted', subject: 'court', email: 'court@example.test'}}));
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    // The route value is what the Studio's own update reads received (their real headers, their real answers).
    let routeLine = '';
    page.on('response', response => {
      if (!response.url().endsWith('/api/universal/application-update') || response.request().method() !== 'GET') return;
      response.json().then(data => { routeLine = data?.release?.line || ''; }).catch(() => {});
    });
    await page.goto(input.url);
    try { await page.locator('[data-home-page]').waitFor({state: 'attached'}); }
    catch (error) { throw new Error('Home never rendered: ' + (await page.innerText('body')).slice(0, 600) + ' | ' + errors.join(' ; ')); }
    let loads = 0;
    page.on('load', () => { loads += 1; });
    for (;;) {
      const step = await next();
      if (step.done) break;
      const started = Date.now();
      let home = '', route = '';
      while (Date.now() - started < step.timeoutMs) {
        await page.waitForTimeout(1000);   // the app's own 5 s refresh re-reads the update route; nothing is triggered
        route = routeLine;
        home = (await page.locator('.hbli').allInnerTexts()).join(' | ');
        if (home.includes(step.line) && route === step.line) break;
      }
      if (step.shot) await page.screenshot({path: step.shot});
      console.log(JSON.stringify({step: step.name, home, route, ms: Date.now() - started, reloads: loads, errors}));
    }
    await context.close();
  } finally {
    lines.close();   // an open stdin reader would keep node alive after the court
    await browser.close();
  }
})().catch(error => { console.log(JSON.stringify({fatal: String(error && error.stack || error)})); process.exit(1); });
