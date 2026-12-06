'use strict';
// One account identity (founder 2026-12-06): "Why does the account panel show initials instead of the
// account photo ... why isn't everything connected and propagated across the whole application?"
// Every "you" avatar is UI.UserAvatar, fed live by UI.accountIdentity from the one account owner (state.profile).
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const {chromium} = require('playwright');
const {transformSync} = require('esbuild');

const studio = path.resolve(__dirname, '../../01.APP/nodelang/studio');
const TINY_PNG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAQAAAAECAYAAACp8Z5+AAAAEklEQVR42mP8z8AARAwMjDAGACWBAQfb2s9AAAAAAElFTkSuQmCC';

function chromiumExecutable() {
  const cache = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(os.homedir(), 'AppData/Local/ms-playwright');
  const full = fs.existsSync(cache) && fs.readdirSync(cache).filter(name => /^chromium-\d+$/.test(name)).sort((a, b) => Number(b.split('-').at(-1)) - Number(a.split('-').at(-1)))[0];
  return process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || (process.platform === 'win32' && full ? path.join(cache, full, 'chrome-win64/chrome.exe') : undefined);
}

test('every "you" avatar reads the one account identity, live: picture, own photo, initials', {timeout: 90000}, async () => {
  const browser = await chromium.launch({headless: true, executablePath: chromiumExecutable()});
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    // The account picture host is served locally so the test never reaches the network.
    await page.route('https://lh3.googleusercontent.com/**', route => route.fulfill({contentType: 'image/png', body: Buffer.from(TINY_PNG.split(',')[1], 'base64')}));
    await page.route('http://127.0.0.1:1/**', route => route.fulfill({contentType: 'text/html', body: '<meta charset="utf-8"><div id="root"></div>'}));
    await page.goto('http://127.0.0.1:1/studio');
    for (const name of ['react.js', 'react-dom.js']) await page.addScriptTag({path: path.join(studio, 'vendor', name)});
    await page.evaluate(() => {
      const listeners = new Set();
      let state = {profile: {id: 'u1', name: 'Test Architect', email: 'architect@studio.test', signedIn: true, photo: '', picture: ''}, settings: [], agents: [], providers: [], people: []};
      window.publishFixture = patch => { state = {...state, ...patch}; listeners.forEach(fn => fn()); };
      window.ArchHubAPI = new Proxy({subscribe: fn => { listeners.add(fn); return () => listeners.delete(fn); }, getSnapshot: () => state},
        {get: (t, k) => k in t || typeof k !== 'string' ? t[k] : async () => ({ok: true})});
      window.executeAction = (_id, payload) => payload?.handler?.();
    });
    for (const name of ['tokens.jsx', 'ds/index.jsx', 'icons.jsx', 'ui.jsx']) {
      await page.addScriptTag({content: transformSync(fs.readFileSync(path.join(studio, name), 'utf8'), {loader: 'jsx', target: 'es2022'}).code});
    }
    await page.evaluate(() => {
      const e = React.createElement;
      window.ReactDOM.createRoot(document.getElementById('root')).render(e('div', null,
        e('span', {id: 'rail'}, e(window.UI.UserAvatar, {size: 32})),
        e('span', {id: 'thread'}, e(window.UI.UserAvatar, {size: 28, tone: 'me'})),
        e('span', {id: 'strip'}, e(window.UI.Av, {id: 'Test Architect', size: 22})),
        e('span', {id: 'you'}, e(window.UI.Av, {id: 'You', size: 24})),
        e('span', {id: 'agent'}, e(window.UI.Av, {id: 'Claude Code', size: 22}))));
    });
    const read = () => page.evaluate(() => Object.fromEntries(['rail', 'thread', 'strip', 'you', 'agent'].map(id => {
      const el = document.querySelector('#' + id + ' > *');
      return [id, {design: el?.getAttribute('data-design') || el?.firstElementChild?.getAttribute('data-design') || '', avatar: el?.getAttribute('data-avatar') || '',
        src: el?.querySelector('img')?.getAttribute('src') || '', text: el?.textContent || '', radius: el ? window.getComputedStyle(el).borderRadius : ''}];
    })));
    await page.waitForSelector('#rail [data-design="user.avatar"]');

    let seen = await read();
    for (const id of ['rail', 'thread', 'strip', 'you']) {
      assert.equal(seen[id].design, 'user.avatar', id + ' is the one account avatar');
      assert.equal(seen[id].avatar, 'initials', id + ' shows initials with no picture');
      assert.equal(seen[id].text, 'TA', id + ' initials come from the account name');
      assert.equal(seen[id].radius, '50%', id + ' is a circle, never a blob');
    }
    assert.notEqual(seen.agent.design, 'user.avatar', 'an agent keeps its own mark');

    const google = 'https://lh3.googleusercontent.com/a/test-avatar=s96-c';
    await page.evaluate(src => window.publishFixture({profile: {...window.ArchHubAPI.getSnapshot().profile, picture: src}}), google);
    await page.waitForFunction(() => document.querySelectorAll('[data-avatar="photo"]').length === 4);
    seen = await read();
    for (const id of ['rail', 'thread', 'strip', 'you']) assert.equal(seen[id].src, google, id + ' shows the account picture, live');

    await page.evaluate(src => window.publishFixture({profile: {...window.ArchHubAPI.getSnapshot().profile, photo: src}}), TINY_PNG);
    await page.waitForFunction(src => [...document.querySelectorAll('[data-avatar="photo"] img')].every(img => img.getAttribute('src') === src), TINY_PNG);
    seen = await read();
    for (const id of ['rail', 'thread', 'strip', 'you']) assert.equal(seen[id].src, TINY_PNG, id + ' prefers the photo set in ArchHub');

    await page.route('https://lh3.googleusercontent.com/**', route => route.abort());
    const offline = 'https://lh3.googleusercontent.com/a/unreachable=s96-c';
    await page.evaluate(src => window.publishFixture({profile: {...window.ArchHubAPI.getSnapshot().profile, photo: '', picture: src}}), offline);
    await page.waitForFunction(() => document.querySelectorAll('[data-avatar="initials"]').length === 4);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
});
