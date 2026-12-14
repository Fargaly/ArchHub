// Group approve card on Home (approvals triage §4.3.1): cards held in a group show once, as their group's row in the
// existing approvals rows; a denied real group stays as a notice row until he has seen it. Run as the Studio runs it.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {transformSync} = require('esbuild');

const source = fs.readFileSync(path.join(__dirname, '../../01.APP/nodelang/studio/ds_home2.jsx'), 'utf8');
const context = vm.createContext({
  window: {structuredClone:globalThis.structuredClone, crypto: require('node:crypto').webcrypto, addEventListener() {}, dispatchEvent() {},
    AHIcon() {}, UI: {useData() {}, useApp() {}, Btn() {}, taskRowReason: () => ''}},
  document: {hidden:true, addEventListener() {}}, fetch: () => new Promise(() => {}),
  setTimeout, clearTimeout, CustomEvent:class {}
});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../../01.APP/nodelang/studio/api.js'), 'utf8'), context);
vm.runInContext(transformSync(source, {loader: 'jsx'}).code, context);
const homeRows = context.window.UI.homeRows;
const member = (id, extra = {}) => ({id, status: 'pending', approvalKind: 'ask', input_digest: 'd' + id, title: 'Delete', group: 'app:group:g1', ...extra});
const group = (extra = {}) => ({id: 'app:group:g1', approvalKind: 'group', status: 'pending', input_digest: 'pairs', title: 'Delete · 3 requests',
  who: 'Claude', class: 'real', members: ['1', '2', '3'].map(id => ({id, input_digest: 'd' + id, status: 'pending', title: 'Delete'})), waiting: 3, bulkApprove: false, ...extra});
const approvalRows = seen => Array.from(seen.sessionRows).filter(row => String(row.id).startsWith('approval:')).map(row => row.id);

test('three cards held in one group are one row on Home, and counted once', () => {
  const state = {tasks: [], graphs: [], agentGraph: {sessions: []},
    approvals: [member('1'), member('2'), member('3'), group(), {id: '9', status: 'pending', approvalKind: 'ask', input_digest: 'd9', title: 'Send'}]};
  const seen = homeRows(state, undefined);
  assert.deepEqual(approvalRows(seen).sort(), ['approval:9', 'approval:app:group:g1']);
  assert.equal(seen.needsYou, 2);
  const row = Array.from(seen.sessionRows).find(r => r.id === 'approval:app:group:g1');
  assert.equal(seen.heldOf(row).approvalKind, 'group');
});

test('a denied real group stays as a notice row until seen, then leaves Home', () => {
  const closed = group({status: 'closed', waiting: 0, notice: {text: 'Denied 3 of 3 by founder, nothing ran', seen: false}});
  const base = {tasks: [], graphs: [], agentGraph: {sessions: []}};
  const seen = homeRows({...base, approvals: [closed]}, undefined);
  const row = Array.from(seen.sessionRows).find(r => r.id === 'approval:app:group:g1');
  assert.equal(row.notice.text, 'Denied 3 of 3 by founder, nothing ran');
  assert.equal(seen.sectionOf(row), 'Today');
  assert.equal(seen.needsYou, 0, 'a decided notice needs no further decision');
  assert.deepEqual(approvalRows(homeRows({...base, approvals: [{...closed, notice: {...closed.notice, seen: true}}]}, undefined)), []);
});
