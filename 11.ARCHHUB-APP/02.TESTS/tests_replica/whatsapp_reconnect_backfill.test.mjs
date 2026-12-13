import test from 'node:test';
import assert from 'node:assert/strict';
import { GAP_BACKFILL, reconnectBackfill } from '../../01.APP/bridges/whatsapp/authorize.mjs';

// Codex test review 4e76ce4420f7: on every reconnect the 0b5c1c3 bridge asked again for asks whose message never
// arrived (backfill([])). link.mjs calls reconnectBackfill on reconnect; neither switch state may skip both paths.
function run(gapOn) {
  const calls = { backfill: [], gaps: 0 };
  reconnectBackfill((list) => calls.backfill.push(list), () => { calls.gaps += 1; }, gapOn);
  return calls;
}

test('train 1 ships the store-wide gap backfill off', () => {
  assert.equal(GAP_BACKFILL, false);
});

test('with the switch off a reconnect asks again exactly as 0b5c1c3 did', () => {
  const calls = run(false);
  assert.deepEqual(calls.backfill, [[]]);
  assert.equal(calls.gaps, 0);
});

test('with the switch on a reconnect asks over every open gap instead', () => {
  const calls = run(true);
  assert.deepEqual(calls.backfill, []);
  assert.equal(calls.gaps, 1);
});

test('the shipped default never skips both', () => {
  const calls = run(undefined);
  assert.equal(calls.backfill.length + calls.gaps, 1);
});
