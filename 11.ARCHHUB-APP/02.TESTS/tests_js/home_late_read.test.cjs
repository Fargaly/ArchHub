// Home's bounded read (studio/ds_home2.jsx loaded without a page): past the bound it shows Retry, and the answer still lands.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {transformSync} = require('esbuild');

const context = vm.createContext({
  window: {addEventListener() {}, UI: {useData() {}, useApp() {}}, ARCHHUB_BOOT: {home_load_ms: 10}, setTimeout, clearTimeout,
    ArchHubAPI: {getSnapshot: () => ({}), executeAction() {}}}
});
const source = fs.readFileSync(path.join(__dirname, '../../01.APP/nodelang/studio/ds_home2.jsx'), 'utf8');
vm.runInContext(transformSync(source, {loader: 'jsx'}).code, context);
const {homeKeptRead} = context.window.UI;

// The same shape as UI.useAction: one run at a time, an error until the next run.
const action = () => { const a = {state: 'empty', pending: false};
  a.run = fn => { if (a.pending) return null; a.pending = true; a.state = 'waiting';
    return Promise.resolve().then(fn).then(r => { a.state = 'loaded'; return r; }, e => { a.state = 'error'; a.error = e.message; })
      .finally(() => { a.pending = false; }); };
  return a; };
const slow = () => { let answer; const read = new Promise(done => { answer = done; }); return {read: () => read, answer}; };
const settle = () => new Promise(done => setTimeout(done, 5));

test('a late answer is applied and clears the message; a newer answer or a closed Home drops it', async () => {
  const list = action(), seq = {asked: 0, answered: 0}, shown = [];
  const first = slow();
  await homeKeptRead(list, seq, first.read, 'The session list', r => shown.push(r.n));
  assert.equal(list.state, 'error'); assert.equal(list.error, 'The session list did not answer. Retry.');
  first.answer({n: 1}); await settle();
  assert.deepEqual(shown, [1]); assert.equal(list.state, 'loaded');

  const old = slow();
  await homeKeptRead(list, seq, old.read, 'The session list', r => shown.push(r.n));
  await homeKeptRead(list, seq, () => ({n: 3}), 'The session list', r => shown.push(r.n));
  old.answer({n: 2}); await settle();
  assert.deepEqual(shown, [1, 3]);

  const closing = slow();
  await homeKeptRead(list, seq, closing.read, 'The session list', r => shown.push(r.n));
  seq.answered = Infinity;
  closing.answer({n: 4}); await settle();
  assert.deepEqual(shown, [1, 3]);
});
