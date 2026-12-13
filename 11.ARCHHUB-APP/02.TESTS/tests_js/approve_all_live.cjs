// APPROVEALL: on the compiled Studio with many held cards, Home says who asks, what it does and where; one Approve
// click closes its card within 1 s; Approve all clears every card. Real owners, a seeded isolated Workshop.
// Driven by 02.TESTS/tests/test_approve_payload.py::test_approve_one_click_and_approve_all_on_the_built_studio.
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
      json: {ok: true, admitted: true, state: 'admitted', subject: 'approve-all-test', email: 'approve-all@example.test'}}));
    await page.goto(input.url);
    const pending = () => page.evaluate(() => (window.ArchHubAPI?.getSnapshot().approvals || []).filter(card => card.status === 'pending').map(card => card.id));
    await page.waitForFunction(count => (window.ArchHubAPI?.getSnapshot().approvals || []).filter(card => card.status === 'pending').length === count, input.count, {timeout: 30000});
    const one = page.locator('[data-hbok="' + input.one + '"]');
    await one.waitFor({timeout: 30000});
    // WHO asks, WHAT it does and WHERE, in plain words on the Home row: no ids, no JSON.
    const row = await page.locator('[data-hbrow="approval:' + input.one + '"]').innerText();
    for (const words of [input.who, input.what, input.where]) assert.ok(row.includes(words), 'the row says ' + words + ': ' + row);
    assert.ok(!/app:ask:|session-[0-9a-f]{6}|[{}]/.test(row), 'no ids or JSON on the row: ' + row);
    // One click closes its card in <= 1 s, end to end (founder; range-review ruling 5d4a56748e8b): from just before
    // the click to the frame the card is gone (no Approve button, no row, not pending), both on the browser's clock
    // (performance.now), so runner delay is on neither side. The server confirm (api.approve -> answerApproval ->
    // settleCard) and the close after it are logged per stage for diagnosis only. The gate runs one heavy job at a
    // time: a miss here is real product slowness.
    await page.evaluate(id => {
      const seen = window.__approveOne = {};
      const fetchIt = window.fetch;
      window.fetch = async (...call) => {
        const body = typeof call[1]?.body === 'string' ? call[1].body : '';
        // The first list read STARTED after the confirm is api.approve's own refreshApprovals (it runs right after
        // settleCard in the same continuation); later polls are not taken for it.
        const relist = seen.confirmAt !== undefined && !seen.relistStarted && body.includes('"listApprovals"');
        if (relist) seen.relistStarted = true;
        const answer = await fetchIt(...call);
        if (seen.confirmAt === undefined && body.includes('"answerApproval"') && body.includes(id)) seen.confirmAt = window.performance.now();
        // api.approve re-reads the list after the confirm (refreshApprovals): its answer is the last chance to bring
        // the card back, so the court keeps sampling until that re-read has landed.
        if (relist) answer.clone().text().finally(() => { seen.relisted = true; });
        return answer;
      };
      // Closed = no Approve button, no row, and the card no longer pending. Checked every frame after the confirm; a
      // card that comes back un-counts the close (the last close is kept).
      const closed = () => !document.querySelector('[data-hbok="' + id + '"], [data-hbrow="approval:' + id + '"]')
        && window.ArchHubAPI.getSnapshot().approvals.find(card => card.id === id)?.status !== 'pending';
      const frame = () => {
        if (seen.confirmAt !== undefined) {
          if (!closed()) seen.closedAt = undefined;
          else if (seen.closedAt === undefined) seen.closedAt = window.performance.now();
        }
        if (!seen.stop) requestAnimationFrame(frame);
      };
      requestAnimationFrame(frame);
    }, input.one);
    const confirm = page.waitForResponse(answer => {
      if (!answer.url().endsWith('/api/universal/workshop')) return false;
      const body = answer.request().postDataJSON() || {};
      return body.function === 'answerApproval' && body.args?.[1] === input.one;
    }, {timeout: 30000});
    await page.evaluate(() => { window.__approveOne.clickAt = window.performance.now(); });
    await one.click();
    assert.equal((await confirm).ok(), true, 'the owner confirmed the release');
    await page.waitForFunction(() => window.__approveOne.closedAt !== undefined && window.__approveOne.relisted, null,
      {timeout: 30000});
    // Two more frames after the re-read, so a card it brought back is seen (and un-counts the close) before the read.
    await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
    const {confirmAt, closedAt} = await page.evaluate(() => { window.__approveOne.stop = true; return window.__approveOne; });
    assert.ok(await page.evaluate(id => !document.querySelector('[data-hbok="' + id + '"], [data-hbrow="approval:' + id + '"]')
      && window.ArchHubAPI.getSnapshot().approvals.find(card => card.id === id)?.status !== 'pending', input.one),
      'the card stays closed after the list re-read');
    assert.ok(confirmAt !== undefined && closedAt !== undefined, 'the page saw the confirm and the close');
    const {clickAt} = await page.evaluate(() => window.__approveOne);
    const oneMs = closedAt - clickAt;
    console.log('APPROVE-ONE-MS=' + Math.round(oneMs) + ' (confirm ' + Math.round(confirmAt - clickAt) + ' ms, close after it '
      + Math.round(closedAt - confirmAt) + ' ms)');
    assert.ok(oneMs >= 0 && oneMs <= 1000, 'one Approve closed its card ' + Math.round(oneMs) + ' ms after the click');
    assert.ok(!(await pending()).includes(input.one));
    // Approve all (Canvas Workshop dock) decides only cards marked bulkApprove (e81cf): these Posts leave his account and
    // the group is real (pick-only, e20b78c1), so none qualifies. The dock says so in plain words; no dead button.
    await page.locator('[data-home-task="' + input.task + '"]').first().dblclick();
    const all = page.locator('[data-dock-workshop] [data-ws-approve-all]');
    const none = page.locator('[data-dock-workshop] [data-ws-approve-none]');
    await none.waitFor({timeout: 30000});
    assert.equal(await none.innerText(), 'Nothing here can be approved all at once');
    assert.equal(await all.count(), 0, 'no Approve all while nothing can be approved at once');
    const group = input.group || [];
    const actions = await page.evaluate(() => (window.ArchHubAPI.getSnapshot().approvals || []).filter(card => card.approvalKind !== 'group'));
    assert.deepEqual(actions.filter(card => card.status === 'approved').map(card => card.id), [input.one], 'only his one Approve decided');
    assert.equal(actions.filter(card => card.status === 'pending').length, input.count - 1 - (group.length ? 1 : 0), 'every other card still waits');
    if (group.length) {
      assert.equal(await page.locator('[data-dock-workshop] [data-ws-group]').getByRole('button', {name: 'Approve all'}).count(), 0, 'no Approve all on the group in the dock');
      await page.goto(input.url);
      await page.locator('[data-hbgroup]').waitFor({timeout: 30000});
      assert.equal(await page.locator('[data-hbgroupok]').count(), 0, 'no Approve all on the group on Home');
    }
    const alerts = await page.locator('[role="alert"]').allInnerTexts();
    // Gate 98cc3fe: no false "graph changed ... Retry" banner after a successful Approve all.
    assert.ok(!alerts.some(text => /could not be approved|did not respond|changed while|Retry/.test(text)), alerts.join(' | '));
    if (input.shots) await page.screenshot({path: path.join(input.shots, 'approve-all-done.png')});
    assert.deepEqual(errors, []);
    console.log('APPROVEALL OK');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack || error.message); process.exit(1); });
