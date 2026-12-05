// Home in the compiled Studio on a seeded isolated Workshop, at 1920x1032 and 1366x768: the approved board of parametric
// blocks (design archhub-directions app.js 1c0f3198). The status line counts what the header counts; Sessions groups the
// seeded work with the held run under Needs you and an in-row Approve; a row opens in place; a block parameter is written to
// the Home owner record; a header count filters Sessions; the floating composer covers no control; every Home control acts.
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
    for (const [width, height] of [[1920, 1032], [1366, 768]]) {
      const context = await browser.newContext({viewport: {width, height}});
      await context.addCookies([{name: 'archhub_studio', value: input.cookie, url: input.url}]);
      const page = await context.newPage();
      await page.route('**/api/universal/desktop-access', route => route.fulfill({json: {ok: true, admitted: true, state: 'admitted', subject: 'home-test', email: 'home@example.test'}}));
      const errors = [], at = ' at ' + width + 'x' + height;
      page.on('pageerror', error => { errors.push(error.message); console.error('PAGEERROR ' + error.message); });
      page.on('console', m => { if (m.type() === 'error') console.error('CONSOLE ' + m.text().slice(0, 600)); });
      await page.goto(input.url);
      const board = page.locator('[data-home-board]');
      await board.waitFor();
      const status = board.locator('[data-home-status]');
      // The app layout never leaves Home (founder 2026-12-03): strip on top, left dock, right dock, each a real drawn region.
      const region = async selector => { const box = await page.locator(selector).first().boundingBox(); return box && box.width > 40 && box.height > 30 ? box : null; };
      await page.locator('[data-home-board] .dock.left:not(.empty)').first().waitFor();
      const marks = {strip: await region('[data-home-board] .home-map-bar'), 'left dock': await region('[data-home-board] .dock.left:not(.empty)'), 'right dock': await region('[data-home-board] .dock.right:not(.empty)')};
      for (const [name, box] of Object.entries(marks)) assert.ok(box, 'Home keeps its ' + name + at);
      if (width === 1920) {
        assert.ok(marks['left dock'].x < 120 && marks['left dock'].width >= 200, 'left dock on the left' + at);
        assert.ok(marks['right dock'].x + marks['right dock'].width > width - 8 && marks['right dock'].width >= 240, 'right dock on the right' + at);
        assert.ok(marks.strip.y < 100 && marks.strip.width > 1000, 'strip across the top' + at);
        console.log('LANDMARKS ' + input.mode + ' ' + JSON.stringify(marks));
      }
      // The Map panel draws the board in small, one box per block (it was empty after the Home map canvas went).
      if (input.mode !== 'empty') {
        await page.locator('[data-home-board] [data-tab="map"]').first().click();
        const map = page.locator('[data-home-board-map] .hbm-block');
        await map.first().waitFor();
        assert.equal(await map.count(), await board.locator('[data-hbb]').count(), 'one map box per block' + at);
        await shot(page, 'home-map-' + width + 'x' + height);
        await page.locator('[data-home-board] [data-tab="library"]').first().click();
      }
      if (input.mode === 'empty') {
        await status.filter({hasText: 'Nothing is open yet'}).waitFor();
        await board.getByRole('heading', {name: 'What do you need?'}).waitFor();
        assert.equal(await board.locator('[data-hbb]').count(), 6, 'the six default blocks' + at);
        await shot(page, 'home-empty-' + width + 'x' + height);
        assert.deepEqual(errors, [], 'no page errors' + at);
        await context.close();
        continue;
      }
      const row = title => board.locator('[data-hbrow]').filter({has: page.locator('.hbname', {hasText: title})}).first();
      await row(input.echo).waitFor().catch(async e => { await shot(page, 'fail-' + width); console.error('BODY ' + (await page.evaluate(() => document.body.innerText)).slice(0, 1500) + ' ERRORS ' + errors.join(' | ')); throw e; });
      await board.locator('[data-hbgrp="need"] [data-hbok]').first().waitFor();
      // One number: the header's need-you count is the status line's.
      const seen = await page.evaluate(() => {
        const count = word => Number(([...document.querySelectorAll('.header-status button')].map(b => b.textContent.trim()).find(t => t.endsWith(word)) || '0').split(' ')[0]) || 0;
        const box = e => { const r = e.getBoundingClientRect(); return {left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width}; };
        return {header: count('need you'), line: Number((document.querySelector('[data-home-status]').textContent.match(/^(\d+) need you/) || [0, 0])[1]),
          blocks: [...document.querySelectorAll('[data-hbb]')].map(e => e.getAttribute('aria-label')), scroll: document.documentElement.scrollWidth, inner: window.innerWidth,
          grid: box(document.querySelector('.hbgrid')), composer: box(document.querySelector('.hb-composer')), text: document.body.innerText,
          approve: [...document.querySelectorAll('[data-hbok]')].map(box)};
      });
      assert.ok(seen.line >= 1, 'the held run needs him' + at);
      assert.equal(seen.header, seen.line, 'the header agrees with the status line' + at);
      assert.deepEqual(seen.blocks, ['Sessions', 'Projects', 'Brain', 'Community', 'New features', 'Account'], 'the approved blocks' + at);
      assert.equal(seen.scroll, seen.inner, 'no sideways scroll' + at);
      assert.doesNotMatch(seen.text, /session-[0-9a-f]{6,}/i, 'no raw session id' + at);
      assert.equal(await board.getByText('Thread', {exact: true}).count(), 0, 'no Thread column' + at);
      for (const a of seen.approve) assert.ok(a.right <= seen.composer.left || a.left >= seen.composer.right || a.bottom <= seen.composer.top, 'the composer covers no Approve' + at);
      await shot(page, 'home-normal-' + width + 'x' + height);
      // A row opens in place: the latest words and Open canvas; Escape closes it.
      await row(input.echo).locator('.hbname').click();
      await row(input.echo).locator('.hbpeek [data-hbcanvas]').waitFor();
      await shot(page, 'home-selected-' + width + 'x' + height);
      await page.evaluate(() => window.dispatchEvent(new window.KeyboardEvent('keydown', {key: 'Escape'})));  // the board's Escape, sent inside this headless page
      await board.locator('.hbpeek').waitFor({state: 'detached'});
      // A block parameter is a value in the Home owner record.
      const held = fn => page.waitForFunction(fn);
      await board.getByRole('button', {name: 'Sessions parameters', exact: true}).click();
      const cfg = board.getByRole('group', {name: 'Sessions parameters'});
      await cfg.locator('.hbcr').filter({hasText: 'Group by'}).getByRole('button', {name: 'Project', exact: true}).click();
      await held(() => (window.ArchHubAPI.getSnapshot().homeLayout?.board?.blocks || []).find(b => b.type === 'sessions')?.p?.group === 'Project');
      await cfg.getByRole('button', {name: 'Compact', exact: true}).click();
      await board.locator('.hbb-sessions.compact').waitFor();
      await cfg.getByRole('button', {name: 'Reset block', exact: true}).click();
      await held(() => Object.keys((window.ArchHubAPI.getSnapshot().homeLayout?.board?.blocks || []).find(b => b.type === 'sessions')?.p || {x: 1}).length === 0);
      await cfg.getByRole('button', {name: 'Done', exact: true}).click();
      // A header count filters the Sessions block.
      await page.locator('.header-status button').filter({hasText: 'need you'}).click();
      await board.locator('.hbfchip').filter({hasText: 'Needs you'}).waitFor();
      await board.locator('.hbfchip').filter({hasText: 'Needs you'}).click();
      await board.locator('.hbfchip').waitFor({state: 'detached'});
      // Projects: a project name filters Sessions; again clears it.
      const proj = board.locator('.hbpjn').first();
      await proj.click();
      await board.locator('.hbfchip').first().waitFor();
      await proj.click();
      await board.locator('.hbfchip').waitFor({state: 'detached'});
      // Right-click on a block and on a row: their menus; Customise adds, duplicates and removes a block.
      await board.locator('[data-hbb]').nth(1).locator('.hbph b').click({button: 'right'});
      await page.getByRole('menuitem', {name: 'Duplicate', exact: true}).click();
      await board.locator('[data-hbb][aria-label="Projects (copy)"]').waitFor();
      await board.locator('[data-hbb][aria-label="Projects (copy)"] .hbph b').click({button: 'right'});
      await page.getByRole('menuitem', {name: 'Remove block', exact: true}).click();
      await board.locator('[data-hbb][aria-label="Projects (copy)"]').waitFor({state: 'detached'});
      await row(input.echo).locator('.hbname').click({button: 'right'});
      await page.getByRole('menuitem', {name: 'Open it here', exact: true}).waitFor();
      await page.locator('.hbmenu-scrim').click({position: {x: 2, y: 2}});
      await board.locator('#hbcust').click();
      await board.getByRole('toolbar', {name: 'Customise Home'}).waitFor();
      await board.getByRole('toolbar', {name: 'Customise Home'}).getByText('Add block').click();
      await page.getByRole('menuitem', {name: 'Add Brain', exact: true}).click();
      await held(() => (window.ArchHubAPI.getSnapshot().homeLayout?.board?.blocks || []).filter(b => b.type === 'brain').length === 2);
      await board.getByRole('toolbar', {name: 'Customise Home'}).getByText('Reset Home').click();
      await held(() => (window.ArchHubAPI.getSnapshot().homeLayout?.board?.blocks || []).length === 6);
      await board.locator('#hbcust').click();
      // Double-click enters the session; Home in the path comes back to the board.
      await row(input.echo).locator('.hbname').dblclick();
      await page.locator('.dx-home-root[data-screen="task-file"]').waitFor();
      await page.locator('.app-header .header-page').filter({hasText: 'Home'}).first().click();
      await board.waitFor();
      assert.deepEqual(errors, [], 'no page errors' + at);
      await context.close();
    }
    console.log('OK home board ' + (input.mode || 'normal') + ' at 1920x1032, 1366x768');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });
