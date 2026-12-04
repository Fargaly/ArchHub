// The design-parametric audit's build list, each gap checked in the compiled Studio on a seeded isolated Workshop
// (design archhub-directions app.js is the reference named in each check). One gap per run: input.gap picks it.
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
  const context = await browser.newContext({viewport: {width: 1920, height: 1032}});
  await context.addCookies([{name: 'archhub_studio', value: input.cookie, url: input.url}]);
  const page = await context.newPage();
  await page.route('**/api/universal/desktop-access', route => route.fulfill({json: {ok: true, admitted: true, state: 'admitted', subject: 'gaps-test', email: 'gaps@example.test'}}));
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const shot = async name => { if (input.shots) await page.screenshot({path: path.join(input.shots, input.gap + '-' + name + '.png')}); };
  const held = (fn, arg = null) => page.waitForFunction(fn, arg, {timeout: 15000});
  const board = page.locator('[data-home-board]');
  const toast = page.locator('[data-toast]');
  const row = title => board.locator('[data-hbrow]').filter({has: page.locator('.hbname', {hasText: title})}).first();
  const openCanvas = async () => {
    await row(input.task).waitFor();
    await row(input.task).locator('.hbname').dblclick();
    await page.locator('.dx-home-root[data-screen="task-file"]').waitFor();
    await page.locator('[data-properties-pane]').first().waitFor({state: 'attached'});
  };
  const pane = page.locator('[data-properties-pane]').first();
  try {
    await page.goto(input.url);
    await board.waitFor();
    const gap = {
      // Gap 1 (design app.js:2606): the "removed from Home." toast carries Undo, and Undo brings the block back where it was.
      async 'home-undo'() {
        const blocks = () => page.evaluate(() => (window.ArchHubAPI.getSnapshot().homeLayout?.board?.blocks || []).map(b => b.type).join());
        await board.locator('[data-hbb]').first().waitFor();
        await held(() => (window.ArchHubAPI.getSnapshot().homeLayout?.board?.blocks || []).length === 6).catch(() => {});
        const before = await page.evaluate(() => [...document.querySelectorAll('[data-hbb]')].map(e => e.getAttribute('aria-label')).join());
        await board.locator('[data-hbb]').nth(1).locator('.hbph b').click({button: 'right'});
        await page.getByRole('menuitem', {name: 'Remove block', exact: true}).click();
        await toast.getByText('removed from Home.', {exact: false}).waitFor();
        assert.equal(await board.locator('[data-hbb]').count(), 5);
        await toast.getByRole('button', {name: 'Undo', exact: true}).click();
        await held(b => [...document.querySelectorAll('[data-hbb]')].map(e => e.getAttribute('aria-label')).join() === b, before);
        await held(() => (window.ArchHubAPI.getSnapshot().homeLayout?.board?.blocks || []).map(b => b.type).join() === 'sessions,projects,brain,community,news,account');
        assert.match(await blocks(), /projects/, 'the owner record has the block back');
      },
      // Gaps 5+6 (design_Canvas.png): an open canvas shows This task in the Inspector with its tabs, never a blank panel.
      async 'inspector-task'() {
        await openCanvas();
        await pane.waitFor();
        await pane.getByRole('tab', {name: 'This task'}).waitFor();
        assert.equal(await pane.getByRole('tab', {name: 'This task'}).getAttribute('aria-selected'), 'true');
        assert.match(await pane.locator('.properties-eyebrow').innerText(), /THIS TASK/);
        await pane.getByRole('textbox', {name: 'Workflow description'}).waitFor();
        await shot('canvas');
      },
      // Gaps 7-9 (design app.js:2188-2190): the Session tab has Density per session and Make an automation, Duplicate, Archive.
      async 'session-tab'() {
        await openCanvas();
        await pane.getByRole('tab', {name: 'Session'}).click();
        const sess = pane.locator('.shared-properties-task:not([hidden])');
        const density = sess.getByRole('group', {name: 'Density for this session'});
        await density.waitFor();
        for (const o of ['Same as Settings', 'Compact', 'Comfortable']) await density.getByRole('button', {name: o, exact: true}).waitFor();
        assert.equal(await density.getByRole('button', {name: 'Same as Settings', exact: true}).getAttribute('aria-pressed'), 'true');
        await density.getByRole('button', {name: 'Compact', exact: true}).click();
        await held(() => document.querySelector('.dx-home-root[data-screen="task-file"]')?.dataset.density === 'Compact');
        await held(t => (window.ArchHubAPI.getSnapshot().graph.properties?.session?.density || window.ArchHubAPI.getSnapshot().graph.session?.density) === 'Compact', input.task).catch(async () => {
          const props = await page.evaluate(() => JSON.stringify(window.ArchHubAPI.getSnapshot().graph).slice(0, 800)); throw new Error('density not saved in the session: ' + props); });
        for (const name of ['Make an automation from it', 'Duplicate', 'Archive']) await sess.getByRole('button', {name, exact: true}).waitFor();
        await sess.getByRole('button', {name: 'Make an automation from it', exact: true}).click();
        assert.equal(await pane.getByRole('tab', {name: 'Automate'}).getAttribute('aria-selected'), 'true', 'Make an automation opens Automate');
        await shot('session');
      },
      // Gaps 10+11 (design_Canvas.png, app.js:1374): the session card names its agent (or says there is none) and shows only the
      // task socket until something outside reads another one.
      async 'session-node'() {
        await openCanvas();
        const card = page.locator('[data-design="session.node"]').first();
        await card.waitFor();
        const head = await card.locator('.node-header').innerText();
        assert.doesNotMatch(head, /^\s*Session\s*\n\s*Session\s*$/, 'no "Session / Session" header');
        assert.match(head, /No agent on it yet/);
        assert.deepEqual(await card.locator('.v48-session-port-name').allInnerTexts(), ['task'], 'only the task socket shows');
        await shot('card');
      },
      // Coordinator fix (surfaces.jsx:60): Receipts › Copy report says so when the clipboard is refused.
      async 'receipts-copy'() {
        await page.evaluate(() => { Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {writeText: () => Promise.reject(new Error('Write permission denied.'))}}); });
        await page.locator('[data-design="header.receipts"]').click();
        await page.getByRole('button', {name: 'Copy report', exact: true}).click();
        await toast.getByText('Could not copy the report: Write permission denied.').waitFor();
      },
      async probe() {
        await openCanvas();
        await page.waitForTimeout(1500);
        await shot('probe');
        console.log('PANE ' + (await page.evaluate(() => { const p = document.querySelector('[data-properties-pane]'); return p ? p.outerHTML.slice(0, 1200) + ' VISIBLE=' + !!p.offsetParent : 'none'; })));
        console.log('NODE ' + (await page.evaluate(() => (document.querySelector('.react-flow__node') || {}).innerText)));
      },
    }[input.gap];
    assert.ok(gap, 'unknown gap ' + input.gap);
    await gap();
    assert.deepEqual(errors, [], 'no page errors');
    console.log('OK ' + input.gap);
  } catch (error) {
    await shot('fail').catch(() => {});
    console.error('ERRORS ' + errors.join(' | '));
    throw error;
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });
