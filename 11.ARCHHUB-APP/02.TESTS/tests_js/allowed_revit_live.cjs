// ALLOWEDREVIT: in Settings > Hooks he sets Revit to Allowed; after a reload it is still Allowed. Compiled Studio,
// real settings owner, isolated profile. Driven by
// 02.TESTS/tests/test_approve_payload.py::test_allowed_for_revit_persists_and_revit_csharp_makes_no_card.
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
    const context = await browser.newContext({viewport: {width: 1440, height: 900}});
    await context.addCookies([{name: 'archhub_studio', value: input.cookie, url: input.url}]);
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/api/universal/desktop-access', route => route.fulfill({
      json: {ok: true, admitted: true, state: 'admitted', subject: 'allowed-revit-test', email: 'allowed@example.test'}}));
    // A loaded machine (the gate's one-process run): the first owner read answers after the panel's 8 s budget.
    // It must still show; before, the panel stayed on its error until Retry and the input never appeared (30 s).
    let slowed = false;
    await page.route('**/api/universal/settings-action', async route => {
      if (!slowed && route.request().postDataJSON()?.function === 'readPermissions') {
        slowed = true;
        await new Promise(resolve => setTimeout(resolve, 9000));
      }
      await route.continue();
    });
    const openHooks = async () => {
      await page.goto(input.url);
      // His path: Settings, Agents, the Tool rules row of "What agents may do" (it opens Settings > Hooks).
      await page.locator('.app-rail button[aria-label="Settings"]').click();
      await page.getByRole('navigation', {name: 'Settings categories'}).getByRole('button', {name: 'Agents', exact: true}).click();
      await page.locator('[data-row="toolRules"]').getByRole('button', {name: /Tool rules/}).click();
      await page.locator('[aria-label="Tool name or pattern"]').waitFor({timeout: 30000});
    };
    await openHooks();
    // The choice he made in the 0.x app (revit_execute_csharp: allow, saved on disk) shows as his tool mode.
    const saved = page.locator('select[aria-label="Mode for revit_execute_csharp"]');
    await saved.waitFor({timeout: 10000});
    assert.equal(await saved.inputValue(), 'Allowed', 'his saved Allowed for revit_execute_csharp is shown');
    await page.locator('[aria-label="Tool name or pattern"]').fill('Revit');
    await page.getByRole('button', {name: 'Add tool'}).click();
    const mode = page.locator('select[aria-label="Mode for Revit"]');
    await mode.waitFor({timeout: 10000});
    const saveLanded = page.waitForResponse(answer => answer.url().endsWith('/api/universal/settings-action')
      && answer.request().postDataJSON()?.args?.[0]?.tools?.Revit === 'Allowed', {timeout: 0});
    await mode.selectOption('Allowed');
    await page.waitForFunction(() => document.querySelector('select[aria-label="Mode for Revit"]')?.value === 'Allowed');
    await saveLanded;  // the settings owner's own answer, never a fixed pause (a 500 ms sleep lost the race under load)
    // Reload: the choice comes back from the settings owner, not from the page.
    await openHooks();
    const after = page.locator('select[aria-label="Mode for Revit"]');
    await after.waitFor({timeout: 10000});
    assert.equal(await after.inputValue(), 'Allowed', 'Revit is still Allowed after a reload');
    assert.equal(await page.locator('select[aria-label="Mode for revit_execute_csharp"]').inputValue(), 'Allowed', 'his earlier choice is kept');
    if (input.shots) await page.screenshot({path: path.join(input.shots, 'allowed-revit.png')});
    assert.deepEqual(errors, []);
    console.log('ALLOWEDREVIT OK');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
