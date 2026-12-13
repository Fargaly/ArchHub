// HOMESTART on the compiled Studio: a message typed on Home with no session selected makes its session, then posts
// /api/router/chat with fresh:true for that session. The session opens ONLY once the agent answered; a refused or
// unanswered start keeps Home and gives the typed text back in the composer (restore()).
// Driven by 02.TESTS/tests_replica/test_chat_works.py; input.mode is 'answered', 'refused' or 'unanswered';
// input.agent is 'BABOOM' (plain text) or 'claude' (@claude typed): both take the same start path.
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
    const errors = [], opened = [];
    page.on('pageerror', error => errors.push(error.message));
    page.on('request', request => {
      if (!request.url().endsWith('/api/universal/workshop') || request.method() !== 'POST') return;
      const body = JSON.parse(request.postData() || '{}');
      if (body.function === 'openTaskGraph') opened.push(body.args[0]);
    });
    await page.route('**/api/universal/desktop-access', route => route.fulfill({
      json: {ok: true, admitted: true, state: 'admitted', subject: 'home-start-test', email: 'home-start@example.test'}}));
    // The agent's side of /api/router/chat is the one thing stood in for: the request is held until the test has
    // looked at the page, then answered (a result event), refused (400) or left without a result.
    let release, chat;
    const held = new Promise(resolve => { release = resolve; });
    const posted = new Promise(resolve => {
      page.route('**/api/router/chat', async route => {
        chat = JSON.parse(route.request().postData() || '{}');
        resolve();
        await held;
        if (input.mode === 'refused') return route.fulfill({status: 400, json: {ok: false, error: 'No agent answered this start.'}});
        const events = input.mode === 'answered'
          ? [{delta: 'There are 12 sheets.'}, {result: {ok: true, answer: 'There are 12 sheets.', provider: 'Codex', model: 'ACP', steps: []}}]
          : [{delta: 'There are'}];
        return route.fulfill({status: 200, headers: {'Content-Type': 'text/event-stream; charset=utf-8'},
          body: events.map(event => 'data: ' + JSON.stringify(event) + '\n\n').join('')});
      });
    });
    await page.goto(input.url);
    const board = page.locator('[data-home-board]');
    await board.waitFor({timeout: 30000});
    const message = page.locator('[data-design="composer.msg"]');
    // Home has no agent picker (ui.jsx: "an agent is picked with @ in the text there"): the other agent is an @mention.
    const typed = (input.agent === 'claude' ? '@claude ' : '') + 'How many sheets does the model have?';
    await message.fill(typed);
    await page.locator('[data-design="composer.send"]').click();
    await posted;
    assert.equal(chat.fresh, true, 'the start posts fresh:true: ' + JSON.stringify(chat));
    assert.equal(chat.prompt, typed);
    assert.equal(chat.agent, 'BABOOM', 'a Home start posts through the one router turn; an @agent rides in the prompt');
    assert.ok(typeof chat.task === 'string' && chat.task, 'the start names the session made for it: ' + JSON.stringify(chat));
    const task = chat.task;
    // refreshTasks may read the new session's document (api.js: the server's sessionOpen row) without showing it;
    // "opens" is what he sees: Home leaves for that session.
    await page.waitForTimeout(1000);
    assert.ok(await board.isVisible(), 'no session opens before the agent answers: Home stays while the start waits');
    release();
    if (input.mode === 'answered') {
      await page.waitForFunction(() => !document.querySelector('[data-home-board]'), null, {timeout: 30000});
      assert.ok(opened.includes(task), 'the answered start opens its own session: ' + JSON.stringify(opened));
      assert.ok(opened.every(id => id === task), 'and no other: ' + JSON.stringify(opened));
    } else {
      await page.waitForFunction(text => document.querySelector('[data-design="composer.msg"]')?.value === text, typed, {timeout: 15000});
      await page.waitForTimeout(1000);
      assert.ok(await board.isVisible(), 'a ' + input.mode + ' start opens nothing: Home stays');
      assert.equal(await message.inputValue(), typed, 'the typed text is back in the Home composer');
    }
    assert.deepEqual(errors, []);
    console.log('HOMESTART OK ' + input.agent + ' ' + input.mode);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
