// APPROVALSCOPENAMES: Settings > Agents > "Projects approved up front" names each switch's project, and a Home approval
// card whose project is no longer registered names its folder, never an id. Compiled Studio, real owners, isolated
// profile. Driven by 02.TESTS/tests/test_approval_scope.py::test_settings_and_home_name_projects_never_ids.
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
    const context = await browser.newContext({viewport: {width: 1920, height: 1032}});
    await context.addCookies([{name: 'archhub_studio', value: input.cookie, url: input.url}]);
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/api/universal/desktop-access', route => route.fulfill({
      json: {ok: true, admitted: true, state: 'admitted', subject: 'approval-scope-test', email: 'scope@example.test'}}));
    await page.goto(input.url);

    // Home: the held payment of a project that is no longer registered says where in plain words.
    const card = page.locator('[data-hbrow="approval:' + input.hold + '"]');
    await card.waitFor({timeout: 30000});
    const said = await card.innerText();
    assert.ok(said.includes(input.folder), 'the Home card names the folder: ' + said);
    assert.ok(!/workspace:[0-9a-f]+/.test(await page.locator('body').innerText()), 'Home never shows a project id');
    if (input.shots) await page.screenshot({path: path.join(input.shots, 'home-unregistered-card.png')});

    // Settings > Agents: each "approved up front" switch sits beside its project's name.
    await page.locator('.app-rail button[aria-label="Settings"]').click();
    await page.getByRole('navigation', {name: 'Settings categories'}).getByRole('button', {name: 'Agents', exact: true}).click();
    const row = page.locator('[data-row="approvedProjects"]');
    await row.waitFor({timeout: 30000});
    await page.waitForFunction(count => document.querySelectorAll('[data-row="approvedProjects"] [role="switch"]').length === count,
                               input.projects.length, {timeout: 30000});
    const text = await row.innerText();
    for (const name of input.projects)
      assert.ok(text.includes(name), 'the switch list names ' + name + ': ' + text);
    assert.ok(!/workspace:[0-9a-f]+/.test(text), 'no project id in the list: ' + text);
    for (const [name, on] of Object.entries(input.approved))
      assert.equal(await row.getByRole('switch', {name, exact: true}).getAttribute('aria-checked'), String(on), name);
    if (input.shots) await row.screenshot({path: path.join(input.shots, 'settings-approved-up-front.png')});
    assert.deepEqual(errors, []);
    console.log('APPROVALSCOPENAMES OK');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
