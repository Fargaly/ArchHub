import assert from 'node:assert/strict';
import {chromium} from 'playwright';
import os from 'node:os';
import {readFileSync, readdirSync} from 'node:fs';
import path from 'node:path';
const config = JSON.parse(readFileSync(0, 'utf8'));
const cache = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(os.userInfo().homedir, 'AppData/Local/ms-playwright');
const shell = readdirSync(cache).filter(name => /^chromium_headless_shell-\d+$/.test(name)).sort((a, b) => Number(b.split('-').at(-1)) - Number(a.split('-').at(-1)))[0];
const browser = await chromium.launch({headless: true, executablePath: path.join(cache, shell, 'chrome-headless-shell-win64/chrome-headless-shell.exe')});
try {
  const page = await browser.newPage({viewport: {width: 1440, height: 1000}});
  page.setDefaultTimeout(10000);
  await page.route('**/*', route => new URL(route.request().url()).origin === new URL(config.url).origin ? route.continue() : route.abort());
  await page.route('**/api/universal/desktop-access', route => route.fulfill({
    json: {ok: true, admitted: true, state: 'admitted', subject: 'home-projects', email: 'home-projects@example.test'}}));
  // The account answers late, as it does over a slow line: the project must not disappear while it does.
  for (const owner of ['cloud-session', 'settings-action'])
    await page.route('**/api/universal/' + owner, async route => {
      if (owner === 'cloud-session' || JSON.parse(route.request().postData() || '{}').function === 'read') await new Promise(done => setTimeout(done, 1500));
      await route.fallback();
    });
  await page.addInitScript(() => {
    let seen = false; window.projectLost = false;
    setInterval(() => {
      const count = window.ArchHubAPI?.getSnapshot?.()?.workspaces?.length || 0;
      if (count) seen = true; else if (seen) window.projectLost = true;
    }, 20);
  });
  const answered = page.waitForResponse(answer => answer.url().includes('/settings-action')
    && JSON.parse(answer.request().postData() || '{}').function === 'read', {timeout: 60000});
  await page.goto(config.url);
  await page.waitForFunction(() => window.ArchHubAPI);
  await page.evaluate(() => window.ArchHubAPI.ready);
  await page.waitForFunction(() => !document.getElementById('studio-boot') && document.querySelector('[data-home-ready]'));
  await answered;
  const row = page.locator('[data-hbrow^="approval:"]');
  await row.waitFor().catch(async error => { throw new Error(error.message + '\n' + (await page.locator('[data-home-page]').innerText()).slice(0, 1500)); });
  await page.waitForFunction(() => window.ArchHubAPI.getSnapshot?.()?.workspaces?.length || document.querySelector('[data-hbproj]')).catch(() => {});
  const listed = await page.locator('[data-hbproj]').evaluateAll(cards => cards.map(card => card.dataset.hbproj));
  assert.deepEqual(listed, [config.project]);
  assert.match(await page.locator('[data-home-page]').innerText(), /, 1 project\./);
  // The waiting approval is counted, and found, under the project it asks in.
  await page.locator(`[data-hbproj="${config.project}"]`).getByTitle('Show needs you in ' + config.project).click();
  await row.waitFor();
  assert.equal(await page.locator('[data-hbrow]').count(), 1);
  // The session without a project is still there, one press away, and is not called a project.
  await page.locator('[data-hbloose="No project"]').click();
  await page.waitForFunction(() => !document.querySelector('[data-hbrow^="approval:"]'));
  assert.equal(await page.evaluate(() => window.projectLost), false, 'the project list was emptied after it was read');
} finally { await browser.close(); }
