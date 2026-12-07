// The Telegram bridge's own check before anything leaves (same rules as bridges/whatsapp/authorize.mjs, D-075).
// A row acts only for the user's own request, on this account:
//   - "card:<id>:<sha256 of the exact text>": his Approve on that card, for this very text, used once,
//     queued within cardWindowS;
//   - a message id: his own message (from_me as TDLib reports it) in his Saved Messages, within triggerWindowS.
// Anything this bridge itself sent (its outbox message ids) can never be a trigger, so agent output cannot
// renew its own permission. Identity is what TDLib reports, never message text.
import { createHash } from 'node:crypto';

// The next approved outbox row, with every column authorize() reads.
export const nextRow = (db) => db.prepare(
  "SELECT seq, chat, text, kind, ref, trigger, created FROM outbox WHERE state = 'approved' ORDER BY seq LIMIT 1").get();

export function authorize({ db, row, meId, now, triggerWindowS, cardWindowS }) {
  const trigger = row.trigger || '';
  if (!trigger) return false;
  if (db.prepare("SELECT 1 FROM outbox WHERE message_id = ? AND state = 'sent'").get(trigger)) return false;
  if (trigger.startsWith('card:')) {
    const digest = trigger.split(':').pop();
    const text = createHash('sha256').update(String(row.text), 'utf8').digest('hex');
    const reused = db.prepare("SELECT 1 FROM outbox WHERE trigger = ? AND seq != ? AND state IN ('sending', 'sent')")
      .get(trigger, row.seq);
    return digest === text && !reused && now - Number(row.created) <= cardWindowS;
  }
  const said = db.prepare('SELECT chat, from_me, ts FROM messages WHERE id = ?').get(trigger);
  return Boolean(said && meId && said.chat === String(meId) && said.from_me && now - said.ts <= triggerWindowS);
}
