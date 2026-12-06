// The bridge's own check before anything leaves (spec §9.7, broker reviews of 15086a34 and 0801d3dd).
// A row acts only for the founder's own request:
//   - "card:<id>:<sha256 of the exact text>": his Approve on that card, for this very text, used once,
//     queued within cardWindowS;
//   - "approval:<card id>:<input digest>:<sha256 of the exact text>": the app telling him in his own channel chat
//     that an Approve card waits (or how it was decided); his channel only, this very text, used once, queued
//     within cardWindowS (nodelang/whatsapp_approvals writes these; send() never accepts them);
//   - "notice:<sha256 of the exact text>": FOUNDER-NOW, a short informational text to his own channel chat only, with
//     no quote, at most noticePerHour sent in the last hour, the same text once per noticeDedupeS
//     (nodelang/whatsapp_link.tell_founder writes these; send() never accepts them);
//   - an ask id: his own 🤖 reaction on that chat, within triggerWindowS;
//   - a message id: his own message in his channel chat, within triggerWindowS;
//   - when he allowed followups (his standing order, D-070, "anyone: talk only"): a message that replies to
//     one this bridge sent, answered in that same chat, with text, once, within triggerWindowS; anyone else's
//     reply (by the sender WhatsApp reports) only as a text that quotes that very reply.
// Anything this bridge itself sent (its outbox message ids) can never be a trigger, so agent output
// cannot renew its own permission. Identity is the sender WhatsApp reports, never message text.
import { createHash } from 'node:crypto';

export const bare = (jid) => String(jid).replace(/:\d+(?=@)/, '');

// Every text the bridge sends, with link previews off: Baileys 7 builds a preview (fetching the URL and
// attaching its thumbnail) unless linkPreview is given; null skips generateLinkPreviewIfRequired entirely.
// A reply someone else induced can therefore never make this PC fetch a URL.
export const textContent = (text) => ({ text: String(text ?? ''), linkPreview: null });

// The next approved outbox row, with every column authorize() reads (created: a card's window starts there).
export const nextRow = (db) => db.prepare(
  "SELECT seq, chat, text, kind, ref, ref_from_me, trigger, created FROM outbox WHERE state = 'approved' ORDER BY seq LIMIT 1").get();

export function authorize({ db, channelDb, row, founderIds, channel, now, triggerWindowS, cardWindowS, followups = false,
  noticePerHour = 6, noticeDedupeS = 3600 }) {
  if (row.kind === 'history') return true;  // reads older messages from the phone; sends nothing
  const trigger = row.trigger || '';
  if (!trigger) return false;
  const sentBy = (store) => store.prepare("SELECT 1 FROM outbox WHERE message_id = ? AND state = 'sent'").get(trigger);
  if (sentBy(db) || (channelDb !== db && sentBy(channelDb))) return false;
  if (trigger.startsWith('notice:')) {
    const text = createHash('sha256').update(String(row.text), 'utf8').digest('hex');
    const repeat = db.prepare("SELECT 1 FROM outbox WHERE trigger = ? AND seq != ? AND state IN ('sending', 'sent') AND created > ?")
      .get(trigger, row.seq, now - noticeDedupeS);
    const hour = db.prepare("SELECT COUNT(*) AS n FROM outbox WHERE trigger LIKE 'notice:%' AND seq != ? AND state IN ('sending', 'sent') AND created > ?")
      .get(row.seq, now - 3600).n;
    return Boolean(channel) && row.chat === channel && row.kind === 'text' && !row.ref && trigger === 'notice:' + text
      && !repeat && hour < noticePerHour && now - Number(row.created) <= cardWindowS;
  }
  if (trigger.startsWith('approval:')) {
    const digest = trigger.split(':').pop();
    const text = createHash('sha256').update(String(row.text), 'utf8').digest('hex');
    const reused = db.prepare("SELECT 1 FROM outbox WHERE trigger = ? AND seq != ? AND state IN ('sending', 'sent')")
      .get(trigger, row.seq);
    return Boolean(channel) && row.chat === channel && row.kind === 'text' && digest === text && !reused
      && now - Number(row.created) <= cardWindowS;
  }
  if (trigger.startsWith('card:')) {
    const digest = trigger.split(':').pop();
    const text = createHash('sha256').update(String(row.text), 'utf8').digest('hex');
    const reused = db.prepare("SELECT 1 FROM outbox WHERE trigger = ? AND seq != ? AND state IN ('sending', 'sent')")
      .get(trigger, row.seq);
    return digest === text && !reused && now - Number(row.created) <= cardWindowS;
  }
  const ask = db.prepare('SELECT chat, ts FROM asks WHERE id = ?').get(trigger);
  if (ask && ask.chat === row.chat && now - ask.ts <= triggerWindowS) return true;
  const said = channelDb.prepare('SELECT chat, sender, from_me, ts FROM messages WHERE id = ?').get(trigger);
  if (said && channel && said.chat === channel && (said.from_me || founderIds.has(bare(said.sender)))
    && now - said.ts <= triggerWindowS) return true;
  if (!followups || row.kind !== 'text') return false;
  const reply = db.prepare('SELECT chat, sender, from_me, quoted, ts FROM messages WHERE id = ?').get(trigger);
  if (!reply || !reply.quoted || reply.chat !== row.chat || now - reply.ts > triggerWindowS) return false;
  // Anyone else's reply: talk only (D-070), a text answer to that very reply; the owner composed it with no tools.
  if (!reply.from_me && !founderIds.has(bare(reply.sender)) && row.ref !== trigger) return false;
  const ours = db.prepare("SELECT 1 FROM outbox WHERE message_id = ? AND chat = ? AND state = 'sent'").get(reply.quoted, reply.chat);
  const used = db.prepare("SELECT 1 FROM outbox WHERE trigger = ? AND seq != ? AND state IN ('sending', 'sent')")
    .get(trigger, row.seq);
  return Boolean(ours && !used);
}

// An edit of an earlier message (WhatsApp's protocol edit, or its edited-message wrapper). Never stored: an edit can
// never turn an old message into a new instruction or an Approve decision.
export const isEdit = (m) => Boolean(m?.message?.editedMessage || m?.message?.protocolMessage?.editedMessage
  || m?.message?.protocolMessage?.type === 14);

// The decision reactions kept from his channel (✅ approve, ❌ deny; nodelang/whatsapp_approvals decides).
export const DECISION_EMOJI = new Set(['✅', '❌']);
