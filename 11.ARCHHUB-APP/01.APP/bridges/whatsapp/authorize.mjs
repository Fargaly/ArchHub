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
import { closeSync, constants, lstatSync, openSync, readFileSync, realpathSync } from 'node:fs';

// A marker is present when anything is at its path, a dangling link included (lstat, never followed).
const present = (path) => { try { lstatSync(path); return true; } catch { return false; } };
// A marker is written only as a new plain file (exclusive create): never through a link to a place outside.
// Anything already there (a link included, checked without following it) is never written through.
const markOnce = (path) => {
  if (present(path)) return !lstatSync(path).isSymbolicLink();
  try { closeSync(openSync(path, constants.O_CREAT | constants.O_EXCL | constants.O_WRONLY)); return true; }
  catch (error) { return error?.code === 'EEXIST' && !lstatSync(path).isSymbolicLink(); }
};
import { dirname, join, resolve } from 'node:path';

export const bare = (jid) => String(jid).replace(/:\d+(?=@)/, '');

// One Settings › WhatsApp value (settings_owner owns it in settings.json), read on every use so an edit applies at
// once; a row he never set takes the default the app handed over. Nothing here holds a value of its own.
// Fail closed (Codex release review 9422fb5c98ed): a settings file that exists but cannot be read gives no value
// (undefined: every send and notice that needs it is refused), never the defaults; a number outside its declared
// range (ranges, from the row) counts as unset; a default that is missing or out of range is no value either.
// seen: { read: true } once the file was read; a file that goes missing after that gives no value (fail closed).
export function settingFrom(file, defaults, key, ranges = {}, seen = {}) {
  // an empty text counts as unset too: an empty ask emoji would make any outgoing reaction a request
  const fits = (value) => typeof value === typeof defaults[key] && (typeof value !== 'string' || value.trim().length > 0)
    && (typeof value !== 'number' || (Number.isFinite(value)
    && (!ranges[key] || (value >= ranges[key][0] && value <= ranges[key][1]))));
  let held = {};
  try { held = JSON.parse(readFileSync(file, 'utf8').replace(/^﻿/, '')); seen.read = true; }
  catch (error) { if (file && (error?.code !== 'ENOENT' || seen.read)) return undefined; held = {}; }
  if (!held || typeof held !== 'object' || Array.isArray(held)) return undefined;
  // a value he stored that does not fit is no value (refused), never the default: a malformed setting cannot widen
  if (key in held) return fits(held[key]) ? held[key] : undefined;
  return fits(defaults[key]) ? defaults[key] : undefined;
}

// Train 1: a WhatsApp window or limit is fixed at its installed value; a stricter value he saved before still holds
// (smaller, or larger where longer is stricter), never a wider one. held = { file, defaults, ranges, seen } for the
// bridge's life: once the file was read, a missing or unreadable file refuses (undefined), never the defaults.
// held.mark (optional): a file kept beside the link once the owner file was read, so a restart with the owner file
// missing refuses (undefined) instead of returning the fixed value; a mark that cannot be written refuses too.
export function stricterSetting(held, key, fixed, scale, longerIsStricter = false) {
  if (held.mark && held.seen.read === undefined) held.seen.read = present(held.mark) || undefined;
  const read = settingFrom(held.file, held.defaults, key, held.ranges, held.seen);
  // The mark is kept the moment the owner file was read, whatever its values (Codex release review 23b6dcfdca20).
  if (held.mark && held.seen.read && !markOnce(held.mark)) return undefined;  // a mark that cannot be kept refuses
  // Unknown restriction (unreadable file, a rejected value, a file gone after it was read): refused, never a fallback.
  if (!(Number.isFinite(read) && read > 0)) return undefined;
  return longerIsStricter ? Math.max(fixed, read * scale) : Math.min(fixed, read * scale);
}

// The bridge's limit: the installed value when reading saved settings is off (no settings file is opened at all),
// else the stricter of it and the saved value (stricterSetting). Codex release review edc47a96888b.
export function installedOrStricter(liveSettings, held, key, fixed, scale, longerIsStricter = false) {
  return liveSettings ? stricterSetting(held, key, fixed, scale, longerIsStricter) : fixed;
}

// Every text the bridge sends, with link previews off: Baileys 7 builds a preview (fetching the URL and
// attaching its thumbnail) unless linkPreview is given; null skips generateLinkPreviewIfRequired entirely.
// A reply someone else induced can therefore never make this PC fetch a URL.
export const textContent = (text) => ({ text: String(text ?? ''), linkPreview: null });
// Every text an agent sends from his number opens with the robot, so no one reads it as him (founder style rule).
export const agentText = (text) => (String(text ?? '').trimStart().startsWith('🤖') ? String(text ?? '') : '🤖 ' + String(text ?? ''));

// What one authorized outbox row hands to sock.sendMessage: a text (quoting ref), a reaction on ref, or a revoke of
// ref (delete for everyone; always one of our own messages, so fromMe).
export function outboxMessage(row, quotedText = '') {
  const key = row.ref ? { remoteJid: row.chat, fromMe: row.kind === 'delete' || !!row.ref_from_me, id: row.ref } : null;
  if (row.kind === 'delete') return [{ delete: key }, {}];
  if (row.kind === 'react') return [{ react: { text: row.text, key } }, {}];
  return [textContent(agentText(row.text)), key ? { quoted: { key, message: { conversation: quotedText } } } : {}];
}

// [state, message_id, error] for a row once sock.sendMessage answered. A revoke ends 'revoke_sent' with the revoke's
// own id (WhatsApp took it), never 'sent', so it is never taken for a message this bridge wrote; no id back = unconfirmed.
export function outboxResult(row, sent) {
  if (row.kind !== 'delete') return ['sent', sent?.key?.id || '', null];
  return sent?.key?.id ? ['revoke_sent', sent.key.id, null] : ['failed', null, 'WhatsApp did not confirm the revoke'];
}

// The next approved outbox row, with every column authorize() reads (created: a card's window starts there).
export const nextRow = (db) => db.prepare(
  "SELECT seq, chat, text, kind, ref, ref_from_me, trigger, created FROM outbox WHERE state = 'approved' ORDER BY seq LIMIT 1").get();

export function authorize({ db, channelDb, row, founderIds, channel, now, triggerWindowS, cardWindowS, followups = false,
  noticePerHour, noticeDedupeS, channelNow = channel, revoke = false }) {  // notice limits: Settings › WhatsApp; missing = refused
  if (row.kind === 'history') return true;  // reads older messages from the phone; sends nothing
  // A window or limit that is missing or not a number refuses the send (fail closed): never a NaN compare.
  if (![triggerWindowS, cardWindowS].every((n) => Number.isFinite(n) && n > 0)) return false;
  const trigger = row.trigger || '';
  if (!trigger) return false;
  // "revoke:<message id>": delete for everyone one agent message in his channel chat (whatsapp_link.delete writes
  // these; send() never does). Only that message, held in this bridge's own store as from_me in his channel as it is
  // set now (channelNow, read per row), and only a text this bridge itself sent: never his own words.
  if (row.kind === 'delete' || trigger.startsWith('revoke:')) {
    if (!revoke) return false;  // off in train 1 (whatsapp.link revoke_enabled): nothing shows he authorized it
    const chan = channelNow;
    if (row.kind !== 'delete' || !chan || row.chat !== chan || !row.ref || trigger !== 'revoke:' + row.ref) return false;
    const held = db.prepare('SELECT chat, from_me, text FROM messages WHERE id = ?').get(row.ref);
    const ours = db.prepare("SELECT 1 FROM outbox WHERE message_id = ? AND chat = ? AND state = 'sent' AND COALESCE(kind, 'text') = 'text'")
      .get(row.ref, chan);
    return Boolean(held && held.chat === chan && held.from_me && ours);
  }
  // an id this bridge used (a sent message, or a read receipt's anchor) never authorizes again (453858463ae3)
  const sentBy = (store) => store.prepare("SELECT 1 FROM outbox WHERE message_id = ? AND state IN ('sent', 'read')").get(trigger);
  if (sentBy(db) || (channelDb !== db && sentBy(channelDb))) return false;
  if (trigger.startsWith('notice:')) {
    if (![noticePerHour, noticeDedupeS].every((n) => Number.isFinite(n) && n > 0)) return false;
    // the digest is the text actually sent (robot included), so one notice with or without the robot dedupes (a062e39ca7f5)
    const text = createHash('sha256').update(agentText(row.text), 'utf8').digest('hex');
    // a notice stored by an older release carries the digest of its bare text: it still counts (50d717688dfe)
    const bare = 'notice:' + createHash('sha256').update(String(row.text ?? ''), 'utf8').digest('hex');
    const older = 'notice:' + createHash('sha256').update(String(row.text ?? '').replace(/^\s*🤖\s?/u, ''), 'utf8').digest('hex');
    const repeat = db.prepare("SELECT 1 FROM outbox WHERE trigger IN (?, ?, ?) AND seq != ? AND COALESCE(state, '') != 'failed' AND created > ?")
      .get(trigger, bare, older, row.seq, now - noticeDedupeS);
    const hour = db.prepare("SELECT COUNT(*) AS n FROM outbox WHERE trigger LIKE 'notice:%' AND seq != ? AND state IN ('sending', 'sent') AND created > ?")
      .get(row.seq, now - 3600).n;
    return Boolean(channel) && row.chat === channel && row.kind === 'text' && !row.ref && trigger === 'notice:' + text
      && !repeat && hour < noticePerHour && now - Number(row.created) <= cardWindowS;
  }
  if (trigger.startsWith('approval:')) {
    const digest = trigger.split(':').pop();
    const text = createHash('sha256').update(String(row.text), 'utf8').digest('hex');
    const reused = db.prepare("SELECT 1 FROM outbox WHERE trigger = ? AND seq != ? AND COALESCE(state, '') != 'failed'")
      .get(trigger, row.seq);
    return Boolean(channel) && row.chat === channel && row.kind === 'text' && digest === text && !reused
      && now - Number(row.created) <= cardWindowS;
  }
  if (trigger.startsWith('card:')) {
    // a card approves one text reply; the digest covers agentText, so any other kind (a reaction sends raw text) refuses
    if ((row.kind || 'text') !== 'text' || row.ref) return false;
    const digest = trigger.split(':').pop();
    // his Approve covers this chat and these exact sent words (whatsapp_link.card_digest)
    // 'card-v2' marks this format: a base card's digest of its bare text can never match it (c291d8dd188d)
    const text = createHash('sha256').update('card-v2\n' + String(row.chat) + '\n' + agentText(row.text), 'utf8').digest('hex');
    // one card is used once whatever digest an older release wrote for it: the reuse check is by card id (453858463ae3)
    // compared in JavaScript, never by a SQL length (a non-BMP id counts differently there; 54afeecb2fa4)
    const card = trigger.slice(0, trigger.length - digest.length);
    const reused = db.prepare("SELECT trigger FROM outbox WHERE trigger LIKE 'card:%' AND seq != ? AND COALESCE(state, '') != 'failed'")
      .all(row.seq).some((r) => r.trigger === trigger || String(r.trigger).startsWith(card));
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
  const used = db.prepare("SELECT 1 FROM outbox WHERE trigger = ? AND seq != ? AND COALESCE(state, '') != 'failed'")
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

// A gap means the link was down. Its start is one time for the whole store: the newest message held when the link
// starts or comes back after a long drop. It is kept in the store (a restart before it is filled never forgets it)
// and opened only for chats active in the last activeDays, never for dormant ones; INSERT OR IGNORE keeps an older
// gap still open. A gap closes when a batch reaches a held message at or before its start, or after activeDays.
// Rows from the earlier per-chat scheme (each chat's own last message, months back) are replaced once; that one
// time, the start is the most recent store-wide silence longer than silenceS in the last day (the outage it missed).
// The 0b5c1c3 gap rule, used while the store-wide gap rule below ships off (GAP_BACKFILL): every chat's newest
// held message opens a gap there; INSERT OR IGNORE keeps an older gap that is still open (Codex release review
// 3967e0f879d1: the new rule could move a gap start back and re-request closed history).
export function openGapsPerChat(db) {
  db.exec('CREATE TABLE IF NOT EXISTS gaps (chat TEXT PRIMARY KEY, since INTEGER)');
  db.exec("INSERT OR IGNORE INTO gaps (chat, since) SELECT chat, MAX(ts) FROM messages"
    + " WHERE ts > 0 AND chat != 'status@broadcast' GROUP BY chat");
}

// Open item (Codex release reviews a7884cd51d9b, 3967e0f879d1): the store-wide gap rule and reconnect backfill of
// inferred gaps re-deliver old channel messages as new events before their age is checked. Off: openGaps keeps the
// 0b5c1c3 per-chat rule and the bridge skips reconnect backfill; on once the responder checks age first.
export const GAP_BACKFILL = false;
export const openGaps = (db, now, params) => (GAP_BACKFILL ? openGapsStoreWide(db, now, params) : openGapsPerChat(db));
export function openGapsStoreWide(db, now, { activeDays = 30, silenceS = 3600 } = {}) {
  db.exec('CREATE TABLE IF NOT EXISTS gaps (chat TEXT PRIMARY KEY, since INTEGER)');
  db.exec('CREATE TABLE IF NOT EXISTS link_state (key TEXT PRIMARY KEY, value INTEGER)');
  let since = Number(db.prepare("SELECT MAX(ts) AS t FROM messages WHERE chat != 'status@broadcast'").get().t || 0);
  if (db.prepare("SELECT value FROM link_state WHERE key = 'gaps'").get()?.value !== 2) {
    db.exec('DELETE FROM gaps');
    const silence = db.prepare('SELECT prev FROM (SELECT ts, LAG(ts) OVER (ORDER BY ts) AS prev FROM messages'
      + " WHERE ts > ? AND chat != 'status@broadcast') WHERE prev IS NOT NULL AND ts - prev > ? ORDER BY ts DESC LIMIT 1")
      .get(now - 86400, silenceS);
    if (silence) since = Number(silence.prev);
    db.prepare("INSERT OR REPLACE INTO link_state (key, value) VALUES ('gaps', 2)").run();
  }
  const cutoff = now - activeDays * 86400;
  db.prepare('DELETE FROM gaps WHERE since < ?').run(cutoff);
  if (since) db.prepare("INSERT OR IGNORE INTO gaps (chat, since) SELECT chat, ? FROM messages WHERE ts > ?"
    + " AND chat != 'status@broadcast' GROUP BY chat").run(since, cutoff);
}

// Every chat with an open gap that already holds a message after it: page back from its oldest such message, so each
// active chat is asked over the outage, not only the chats that happen to get a new message.
export const gapRequests = (db) => db.prepare(
  'SELECT g.chat AS chat, (SELECT id FROM messages WHERE chat = g.chat AND ts > g.since ORDER BY ts LIMIT 1) AS id,'
  + ' (SELECT from_me FROM messages WHERE chat = g.chat AND ts > g.since ORDER BY ts LIMIT 1) AS fromMe,'
  + ' (SELECT ts FROM messages WHERE chat = g.chat AND ts > g.since ORDER BY ts LIMIT 1) AS ts FROM gaps g').all()
  .filter((a) => a.id);

// History requests are paced so the phone is never flooded (account risk): at most historyPerHour an hour and one
// per historySpacingS, counted from `done` (stamped when a request is tried, success or not). A held history row
// never blocks a real send: nextSend is the next approved row that is not a history request.
export function historyTurn(db, now, { historyPerHour = 20, historySpacingS = 30 } = {}) {
  const r = db.prepare("SELECT COUNT(*) AS n, MAX(done) AS last FROM outbox WHERE kind = 'history' AND done > ?").get(now - 3600);
  return r.n < historyPerHour && !(Number(r.last) > now - historySpacingS);
}
export const nextSend = (db) => db.prepare("SELECT seq, chat, text, kind, ref, ref_from_me, trigger, created FROM outbox"
  + " WHERE state = 'approved' AND COALESCE(kind, 'text') != 'history' ORDER BY seq LIMIT 1").get();

// The anchors a batch of not-yet-stored messages gives: per chat with an open gap, its oldest message newer than the
// gap start, unless the batch reaches a held message at or before that start (then the gap is closed), or something
// newer than the start and older than that anchor is held (the gap below it was reached already). `pending`
// (chat -> time) is a chat's own gap: a message there could not be decrypted then, so the next readable one pages back.
// openGaps must have run (the bridge calls it at start and after a long drop, never per batch).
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

// The user's chosen chats (allow.json, written by nodelang/whatsapp_link.keep_only from Settings > WhatsApp or the
// whatsapp.keep_chats node). No file = every chat (null); an empty list = no chat; unreadable = no chat (fail closed).
// allow.chosen beside it marks that he made a choice: with the mark, a missing file or an empty list is no chat, never
// every chat (Codex release reviews). A non-empty list from before the mark existed is a choice too: the mark is written.
// strict: a further linked number. Its own file decides; with none it keeps no chat (the first number's chat ids mean
// nothing on another account), never every chat. {"mode": "all"} is his explicit every-chat choice.
// The folder and every folder above it are plain folders (no junction or link on the way), checked without
// following any: a write there lands where the path says.
const plainFolder = (folder) => {
  const chain = [resolve(folder)];
  while (dirname(chain.at(-1)) !== chain.at(-1)) chain.push(dirname(chain.at(-1)));
  try {
    return chain.every((at) => !lstatSync(at).isSymbolicLink() && realpathSync.native(at).toLowerCase() === at.toLowerCase());
  } catch { return false; }
};
// Open item (Codex release reviews 54afeecb2fa4, cbc53a46ea43): marking a legacy list chosen from the bridge is a write
// on a read path that a swapped parent folder can redirect. Off: the bridge only reads, as in 0b5c1c3; his picks are
// still marked by the app (whatsapp_link.keep_only). On once the mark is written through an opened folder handle.
export const CHOICE_MARK = false;
export function allowedIn(folder, warn = () => {}, strict = false, { mark = CHOICE_MARK } = {}) {
  const marked = present(join(folder, 'allow.chosen'));  // anything there counts (fail closed: no chat widening)
  let found;
  try { found = JSON.parse(readFileSync(join(folder, 'allow.json'), 'utf8')); }
  catch (error) {
    if (error?.code === 'ENOENT') return marked || strict ? new Set() : null;
    warn('allow.json unreadable:', error.message); return new Set();
  }
  // Any entry that is not a chat id makes the whole list unreadable: no chat (never partly used).
  if (!Array.isArray(found?.chats) || !found.chats.every((c) => typeof c === 'string' && c.includes('@'))) {
    warn('allow.json has no valid chat list'); return new Set();
  }
  if (strict && found.mode === 'all' && !found.chats.length && !marked) return null;  // explicit every-chat choice
  if (strict && !found.chats.length) return new Set();  // a further number: an empty list without mode "all" is no chat
  if (!found.chats.length && found.mode !== 'chosen' && !marked) return null;  // a file from before the picker: every chat
  if (found.chats.length && !marked && mark) {
    // a choice whose mark cannot be kept admits no chat: a later missing allow.json must never read as every chat.
    // The mark is written only in the link folder itself: a folder reached through a junction or link is never
    // written through (Codex release review 54afeecb2fa4), and that choice admits no chat.
    if (!plainFolder(folder) || !markOnce(join(folder, 'allow.chosen'))) { warn('allow.chosen not written'); return new Set(); }
  }
  return new Set(found.chats);
}
