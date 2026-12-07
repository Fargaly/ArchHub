// Founder 2026-12-06: "ليه في ديد بوتنز" (why are there dead buttons). The release crawl calls a control DEAD only when
// pressing it changed nothing the user can see: a chosen option, a pressed or current state or a scroll counts.
// Pressing the place you are already on (Home on Home, the open tab) is "already-here", never a pass for a no-op elsewhere.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as verdict from '../../03.TOOLS/tools/real_app_check/scenarios/press_verdict.mjs';
const {pressVerdict} = verdict;

const page = (over = {}) => ({title: 'ArchHub · Settings', screens: ['settings/Account'], pages: [], dialogs: [], menus: 0, status: '', hash: '1:100', fetches: 0, log: 0, errs: 0, blk: 0, state: 'Personal/,,,,,|0|0', ...over});

test('a press that changes nothing is DEAD, unless the control already showed it is the current place', () => {
  assert.equal(pressVerdict(page(), page()), 'DEAD');
  assert.equal(pressVerdict(page(), page(), {wasCurrent: true}), 'already-here');
});

test('changes the text hash cannot see still count: a chosen option, a pressed state, a scroll', () => {
  for (const state of ['Office B/,,,,,|0|0', 'Personal/,,true,,,|0|0', 'Personal/,,,,,|240:0|0'])
    assert.equal(pressVerdict(page(), page({state})), 'did-its-action', state);
});

test('a current-place control that does act is classified by what it did, never hidden as already-here', () => {
  assert.equal(pressVerdict(page(), page({screens: ['home'], title: 'ArchHub · Home'}), {wasCurrent: true}), 'opened-a-design-place');
  assert.equal(pressVerdict(page(), page({errs: 1}), {wasCurrent: true}), 'error');
});

// Settings > Account > Photo > Change clicks a hidden file input: the OS chooser it opens is invisible to the page, so the
// crawl read the press as DEAD. The page guard records the chooser as a stubbed effect and never opens it.
test('a file input click is recorded as a stubbed effect and opens no chooser; other inputs click as before', () => {
  assert.equal(typeof verdict.FILE_CHOOSER_STUB, 'string', 'press_verdict.mjs exports FILE_CHOOSER_STUB');
  const opened = [];
  class HTMLInputElement { constructor(type, accept) { this.type = type; this.accept = accept; } getAttribute(n) { return n === 'accept' ? this.accept : null; } click() { opened.push(this.type); } }
  const log = [];
  new Function('HTMLInputElement', 'log', `(${verdict.FILE_CHOOSER_STUB})(log)`)(HTMLInputElement, log);
  new HTMLInputElement('file', 'image/*').click();
  new HTMLInputElement('checkbox').click();
  assert.deepEqual(log, ['file-chooser:image/*']);
  assert.deepEqual(opened, ['checkbox']);
  const before = {title: 'ArchHub · Settings', screens: [], pages: [], dialogs: [], menus: 0, status: '', hash: '1', fetches: 0, log: 0, errs: 0, blk: 0};
  assert.equal(pressVerdict(before, {...before, log: log.length}), 'did-its-action(stubbed-effect)');
});
