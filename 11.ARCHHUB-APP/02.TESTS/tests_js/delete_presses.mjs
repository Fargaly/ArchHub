import assert from 'node:assert/strict';
import {chromium} from 'playwright';
import os from 'node:os';
import {readFileSync, readdirSync} from 'node:fs';
import path from 'node:path';
import {execFileSync} from 'node:child_process';
const config = JSON.parse(readFileSync(0, 'utf8'));
const cache = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(os.userInfo().homedir, 'AppData/Local/ms-playwright');
const shell = readdirSync(cache).filter(name => /^chromium_headless_shell-\d+$/.test(name)).sort((a, b) => Number(b.split('-').at(-1)) - Number(a.split('-').at(-1)))[0];
// A key or mouse press waits until nobody is typing at this PC, by the app's own reader of the input age.
const idleOrAway = () => execFileSync(config.python, ['-c',
  'from nodelang.baboom_native_companion import desktop_input_idle_seconds as age; print(age() >= 2)'],
  {cwd: config.app, encoding: 'utf8', windowsHide: true}).trim() === 'True';
const whenIdle = async work => {
  for (const until = Date.now() + 60000; Date.now() < until; await new Promise(done => setTimeout(done, 500)))
    if (await work()) return;
  throw new Error('Someone is using this PC, so the key was not pressed.');
};
const browser = await chromium.launch({headless: true, executablePath: path.join(cache, shell, 'chrome-headless-shell-win64/chrome-headless-shell.exe')});
const failed = [];
try {
  const page = await browser.newPage({viewport: {width: 1440, height: 1000}});
  page.setDefaultTimeout(8000);
  page.on('pageerror', error => console.log('Studio error:', error.message));
  await page.route('**/*', route => new URL(route.request().url()).origin === new URL(config.url).origin ? route.continue() : route.abort());
  await page.route('**/api/universal/desktop-access', route => route.fulfill({
    json: {ok: true, admitted: true, state: 'admitted', subject: 'delete-presses', email: 'delete-presses@example.test'}}));
  await page.goto(config.url);
  await page.waitForFunction(() => window.ArchHubAPI);
  await page.evaluate(() => window.ArchHubAPI.ready);
  await page.waitForFunction(() => !document.getElementById('studio-boot') && document.querySelector('[data-home-ready]'));

  const content = () => page.evaluate(() => {
    const d = window.ArchHubAPI.getSessionDocument();
    return {nodes: d.nodes.map(({result, ...n}) => n).sort((a, b) => a.id < b.id ? -1 : 1), wires: [...d.wires].sort((a, b) => a.id < b.id ? -1 : 1)};
  });
  const ids = async () => (await content()).nodes.map(n => n.id);
  const fixed = async () => (await content()).nodes.filter(n => n.fixed).map(n => n.id);
  const undo = () => page.evaluate(() => window.ArchHubAPI.undo());
  const same = async before => { await page.waitForFunction(count => window.ArchHubAPI.getSessionDocument().nodes.length === count, before.nodes.length); assert.deepEqual(await content(), before); };
  const head = id => page.locator(`[data-graph-node="${id}"] .node-header`).first();
  const items = () => page.locator('.context-menu button').allInnerTexts();
  const key = name => whenIdle(async () => {
    if (idleOrAway()) { await page.keyboard.press(name); return true; }
    return false;
  });
  const clickAt = at => whenIdle(async () => {
    if (idleOrAway()) { await page.mouse.click(at.x, at.y); return true; }
    return false;
  });
  const press = async (name, work) => {
    try { await work(); console.log('OK   ' + name); }
    catch (error) {
      failed.push(name);
      console.log('FAIL ' + name + ': ' + String(error.message).slice(0, 900));
      console.log('     menu:', JSON.stringify(await items()), 'toast:', JSON.stringify(await page.locator('[role="status"],.toast').allInnerTexts()));
      await key('Escape');
    }
  };

  // Home first: the row's own menu.
  await press('Home row: Archive, then Undo', async () => {
    const row = page.locator(`[data-hbrow="${config.inner.id}"]`);
    await row.click({button: 'right'});
    await page.locator('.hbmenu').getByRole('menuitem', {name: 'Archive', exact: true}).click();
    await row.waitFor({state: 'detached'});
    await page.getByRole('button', {name: 'Undo', exact: true}).click();
    await row.waitFor();
  });
  await press('Home row: More opens the whole session menu', async () => {
    await page.locator(`[data-hbrow="${config.inner.id}"]`).click({button: 'right'});
    await page.locator('.hbmenu').getByRole('menuitem', {name: 'More…', exact: true}).click();
    await page.locator('.context-menu button').first().waitFor();
    const shown = (await items()).join('\n');
    for (const label of ['Rename', 'Duplicate', 'Archive', 'Delete']) assert.match(shown, new RegExp(label));
    await key('Escape');
  });

  await page.locator(`[data-hbrow="${config.main.id}"]`).click({button: 'right'});
  await page.locator('.hbmenu').getByRole('menuitem', {name: 'Open canvas', exact: true}).click();
  await page.locator('[data-graph-node="list"]').waitFor();
  const canvas = page.getByLabel('Workflow canvas', {exact: true});

  await press('Ctrl+A, Delete keeps the fixed nodes and removes the others', async () => {
    const before = await content(), stay = await fixed();
    assert(stay.length > 0);
    await canvas.focus();
    await key('Control+a');
    await key('Delete');
    await page.waitForFunction(() => !window.ArchHubAPI.getSessionDocument().nodes.some(n => n.id === 'list'));
    assert.deepEqual(await ids(), stay);
    await undo();
    await same(before);
  });
  await press('Embedded session: its menu and its Delete', async () => {
    const had = await ids();
    await page.evaluate(file => window.ArchHubAPI.insertSession(file, {x: 640, y: 420}), config.inner.path);
    await page.waitForFunction(count => window.ArchHubAPI.getSessionDocument().nodes.length > count, had.length);
    const before = await content(), made = (await ids()).find(id => !had.includes(id));
    await page.evaluate(() => window.ArchHubAPI.saveSession());
    const card = page.locator(`[data-graph-node="${made}"]`);
    await card.waitFor();
    for (const open of [() => head(made).click({button: 'right'}), () => card.locator('.canvas-node-menu').click()]) {
      await open();
      await page.locator('.context-menu button').first().waitFor();
      const shown = (await items()).join('\n');
      for (const label of ['Open', 'Detach', 'Delete']) assert.match(shown, new RegExp(label));
      if (open.toString().includes('right')) await key('Escape');
    }
    await page.locator('.context-menu button').filter({hasText: /^Delete/}).click();
    await page.waitForFunction(id => !window.ArchHubAPI.getSessionDocument().nodes.some(n => n.id === id), made);
    await undo();
    await same(before);
  });
  await press('Inspector: Delete wire', async () => {
    const before = await content();
    const at = await page.locator('.react-flow__edge[data-id="a"] path').first().evaluate(line => {
      const p = line.getPointAtLength(line.getTotalLength() / 2).matrixTransform(line.getScreenCTM());
      return {x: p.x, y: p.y};
    });
    await clickAt(at);
    await page.getByRole('button', {name: /^Delete wire/}).click();
    await page.waitForFunction(() => !window.ArchHubAPI.getSessionDocument().wires.some(w => w.id === 'a'));
    assert.deepEqual((await content()).nodes.map(n => n.id), before.nodes.map(n => n.id));
    await undo();
    await page.waitForFunction(() => window.ArchHubAPI.getSessionDocument().wires.some(w => w.id === 'a'));
    await same(before);
  });
  await press('Right-click a node: Delete', async () => {
    const before = await content();
    await head('slice').click({button: 'right'});
    await page.locator('.context-menu button').filter({hasText: /^Delete/}).click();
    await page.waitForFunction(() => !window.ArchHubAPI.getSessionDocument().nodes.some(n => n.id === 'slice'));
    await undo();
    await same(before);
  });

  await press('My files: Remove takes the row only, Undo puts it back in its place', async () => {
    const before = await content();
    const saved = () => JSON.parse(readFileSync(config.list, 'utf8')).files;
    await page.getByRole('button', {name: 'Settings', exact: true}).first().click();
    await page.getByRole('button', {name: /^This PC/}).first().click();
    await page.locator('[data-setting="myFiles"], [data-row="myFiles"]').getByRole('button', {name: 'Open', exact: true}).click();
    const row = page.getByRole('dialog').locator('.row').filter({hasText: config.rows[0].name});
    await row.getByRole('button', {name: 'Remove', exact: true}).click();
    await row.waitFor({state: 'detached'});
    assert.deepEqual(saved(), [config.rows[1]]);
    assert.deepEqual(await content(), before);
    await page.getByRole('button', {name: 'Undo', exact: true}).click();
    await row.waitFor();
    assert.deepEqual(saved(), config.rows);
  });
} finally { await browser.close(); }
assert.deepEqual(failed, []);
