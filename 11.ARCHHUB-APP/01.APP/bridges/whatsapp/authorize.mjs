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
import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

// The user's chosen chats (allow.json from nodelang/whatsapp_link.keep_only): null = every chat, else only these.
// A choice of no chat ({"mode":"chosen","chats":[]}, or the allow.chosen mark beside an empty or missing list) keeps none.
// first = the first number's folder: a further number with no list of its own keeps none when that folder carries
// a newer version's mark that chats are chosen per number.
export function allowedIn(folder, warn = () => {}, first = folder) {
  const marked = existsSync(join(folder, 'allow.chosen'));
  const chosenOnFirst = first !== folder && ['allow.chosen', 'allow.numbers-migrated'].some((name) => existsSync(join(first, name)));
  let found;
  try { found = JSON.parse(readFileSync(join(folder, 'allow.json'), 'utf8')); }
  catch (error) {
    if (error?.code === 'ENOENT') return marked || chosenOnFirst ? new Set() : null;
    warn('allow.json unreadable:', error.message); return new Set();  // a choice that can't be read never widens
  }
  const chats = Array.isArray(found?.chats) ? found.chats : [];
  return chats.length || marked || found?.mode === 'chosen' ? new Set(chats) : null;
}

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
  // Only a text this bridge sent is "ours": history and read rows record someone else's message id as their anchor.
  const ours = db.prepare("SELECT 1 FROM outbox WHERE message_id = ? AND chat = ? AND state = 'sent' AND COALESCE(kind, 'text') = 'text'")
    .get(reply.quoted, reply.chat);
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

// Backfill after the link was down (founder 2026-12-07: messages sent while it was down never arrived).
// WhatsApp's on-demand history (fetchMessageHistory, the existing 'history' outbox kind) returns the messages
// BEFORE an anchor, so a gap is filled from the first message held after it, page by page, until a page reaches a
// message already held. One statement checks and queues, so an anchor is asked for once however often it is seen.
export const queueBackfill = (db, { chat, id, fromMe, ts, now }) => Boolean(chat && id) && db.prepare(
  "INSERT INTO outbox (chat, text, state, created, kind, ref, ref_from_me) SELECT ?, ?, 'approved', ?, 'history', ?, ?"
  + " WHERE NOT EXISTS (SELECT 1 FROM outbox WHERE kind = 'history' AND chat = ? AND ref = ?)")
  .run(chat, String(Number(ts) || 0), Math.floor(now), id, fromMe ? 1 : 0, chat, id).changes === 1;

// Each chat's open gap lives in the store (live 2026-12-07: a restart before the gap was filled forgot it). When the
// link starts, or comes back after a long drop, every chat's newest held message opens a gap there; INSERT OR IGNORE
// keeps an older gap that is still open. A gap closes when a batch reaches a held message at or before its start.
export function openGaps(db) {
  db.exec('CREATE TABLE IF NOT EXISTS gaps (chat TEXT PRIMARY KEY, since INTEGER)');
  db.exec("INSERT OR IGNORE INTO gaps (chat, since) SELECT chat, MAX(ts) FROM messages"
    + " WHERE ts > 0 AND chat != 'status@broadcast' GROUP BY chat");
}

// The anchors a batch of not-yet-stored messages gives: per chat with an open gap, its oldest message newer than the
// gap start, unless the batch reaches a held message at or before that start (then the gap is closed), or something
// newer than the start and older than that anchor is held (the gap below it was reached already). `pending`
// (chat -> time) is a chat's own gap: a message there could not be decrypted then, so the next readable one pages back.
// openGaps(db) must have run (the bridge calls it at start and after a long drop, never per batch).
export function gapAnchors(db, list, pending = new Map()) {
  const held = db.prepare('SELECT ts FROM messages WHERE id = ?');
  const gap = db.prepare('SELECT since FROM gaps WHERE chat = ?');
  const close = db.prepare('DELETE FROM gaps WHERE chat = ? AND since = ?');
  const between = db.prepare('SELECT 1 FROM messages WHERE chat = ? AND ts > ? AND ts < ? LIMIT 1');
  const chats = new Map();
  for (const m of list || []) {
    const chat = m?.key?.remoteJid;
    if (!chat || !m.key.id || chat === 'status@broadcast') continue;
    const open = gap.get(chat)?.since;
    const from = pending.has(chat) ? pending.get(chat) - 1 : open;
    if (!from) continue;
    const entry = chats.get(chat) || { reached: false, oldest: null, from, open };
    const was = held.get(m.key.id);
    if (was && Number(was.ts) <= from) entry.reached = true;
    const ts = Number(m.messageTimestamp || 0);
    if (ts > from && (!entry.oldest || ts < entry.oldest.ts)) entry.oldest = { chat, id: m.key.id, fromMe: !!m.key.fromMe, ts };
    chats.set(chat, entry);
  }
  for (const [chat, e] of chats) if (e.reached && e.open) close.run(chat, e.open);
  return [...chats.values()].filter((e) => e.oldest && !e.reached && !between.get(e.oldest.chat, e.from, e.oldest.ts))
    .map((e) => e.oldest);
}

// A history request reads from the phone and sends nothing: it ends 'requested' with no message id, so its anchor
// (someone's message, kept in ref) is never taken for a message this bridge sent. settleHistory fixes older rows.
export const finishHistory = (db, seq) =>
  db.prepare("UPDATE outbox SET state = 'requested', message_id = NULL, error = NULL WHERE seq = ?").run(seq);
export const settleHistory = (db) =>
  db.prepare("UPDATE outbox SET state = 'requested', message_id = NULL WHERE kind = 'history' AND state = 'sent'").run().changes;

// His 🤖 asks whose message never arrived: the ask (his reaction, in that chat, after the message) is the anchor.
export const askAnchors = (db) => db.prepare(
  "SELECT a.chat AS chat, a.id AS id, 1 AS fromMe, a.ts AS ts FROM asks a WHERE a.state = 'open'"
  + ' AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.id = a.target)').all();
