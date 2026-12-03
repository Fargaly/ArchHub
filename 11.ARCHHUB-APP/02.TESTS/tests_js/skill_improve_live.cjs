// IMPROVESKILL (res-094 brief D), real browser on the compiled Studio, isolated profile, driven by
// 02.TESTS/tests/test_skill_improve.py::test_the_library_shows_improve_this_skill_in_workflows_and_skills.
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
    const context = await browser.newContext({viewport: {width: 1600, height: 1000}});
    await context.addCookies([{name: 'archhub_studio', value: input.cookie, url: input.url}]);
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/api/universal/desktop-access', route => route.fulfill({
      json: {ok: true, admitted: true, state: 'admitted', subject: 'improve-test', email: 'improve@example.test'}}));
    await page.goto(input.url);
    await page.getByRole('navigation').getByRole('button', {name: 'Canvas', exact: true}).first().click();
    const button = page.locator('[data-design="canvas.library"]');
    await button.waitFor({timeout: 30000});
    if (await button.getAttribute('aria-pressed') === 'false') await button.click();
    const shelf = page.locator('[data-screen="library"]').first();
    await shelf.waitFor({timeout: 30000});
    await shelf.locator('#libq').fill('Improve');
    await shelf.getByRole('button', {name: /Improve this skill/}).first().waitFor({timeout: 30000});
    assert.ok((await shelf.locator('[data-library-category="skill"]').innerText()).includes('Improve this skill'), 'listed under Workflows and skills');
    if (input.shots) await shelf.screenshot({path: path.join(input.shots, 'improve-skill-library.png')});
    assert.deepEqual(errors, []);
    console.log('IMPROVESKILL OK');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
