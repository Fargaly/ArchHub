// The bridge's own check before anything leaves (spec §9.7, broker reviews of 15086a34 and 0801d3dd).
// A row acts only for the founder's own request:
//   - "card2:<id>:<sha256 of card-v2, the chat and the exact sent text>": his Approve on that card, for this chat and
//     this very text, used once, queued within cardWindowS (whatsapp_link.card_trigger);
//   - "card:<id>:<sha256 of the exact sent text>": a card approved by an older release, the 0b5c1c3 rule exactly;
//     the two prefixes never share a digest rule, so no approved text can stand for another format's digest;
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
import { createHash, createHmac, randomBytes } from 'node:crypto';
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
  if (row.kind !== 'delete') return ['sent', sent?.key?.id || row.message_id || '', null];
  return sent?.key?.id ? ['revoke_sent', sent.key.id, null] : ['failed', null, 'WhatsApp did not confirm the revoke'];
}

// The next approved outbox row, with every column authorize() reads (created: a card's window starts there).
export const nextRow = (db) => db.prepare(
  "SELECT seq, chat, text, kind, ref, ref_from_me, trigger, created FROM outbox WHERE state = 'approved' ORDER BY seq LIMIT 1").get();

// A row counts as used unless it failed before any send was tried: a row whose send was tried keeps its message id,
// whatever happened after (Codex effects review c5b633f161a4), so a card or trigger is never freed by a later failure.
const USED = "(COALESCE(state, '') != 'failed' OR message_id IS NOT NULL)";

const withinWindow = (stamp, now, seconds) => {
  const age = now - Number(stamp);
  return Number.isFinite(age) && age >= 0 && age <= seconds;
};

export function authorize({ db, channelDb, row, founderIds, channel, now, triggerWindowS, cardWindowS, followups = false,
  noticePerHour, noticeDedupeS, channelNow = channel, revoke = false }) {  // notice limits: Settings › WhatsApp; missing = refused
  // reads older messages from the phone and sends nothing; a card approves one plain text, never a history request
  if (row.kind === 'history') return !/^card2?:/.test(String(row.trigger || ''));
  // A window or limit that is missing or not a number refuses the send (fail closed): never a NaN compare.
  if (![triggerWindowS, cardWindowS].every((n) => Number.isFinite(n) && n > 0)) return false;
  const trigger = row.trigger || '';
  if (!trigger) return false;
  if (reactsOnApprovalNote(row, db, channelDb)) return false;  // only his phone decides a card (B13)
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
    const repeat = db.prepare("SELECT 1 FROM outbox WHERE trigger IN (?, ?, ?) AND seq != ? AND " + USED + " AND created > ?")
      .get(trigger, bare, older, row.seq, now - noticeDedupeS);
    const hour = db.prepare("SELECT COUNT(*) AS n FROM outbox WHERE trigger LIKE 'notice:%' AND seq != ? AND state IN ('sending', 'sent') AND created > ?")
      .get(row.seq, now - 3600).n;
    return Boolean(channel) && row.chat === channel && row.kind === 'text' && !row.ref && trigger === 'notice:' + text
      && !repeat && hour < noticePerHour && withinWindow(row.created, now, cardWindowS);
  }
  if (trigger.startsWith('approval:')) {
    const digest = trigger.split(':').pop();
    const text = createHash('sha256').update(String(row.text), 'utf8').digest('hex');
    const reused = db.prepare("SELECT 1 FROM outbox WHERE trigger = ? AND seq != ? AND " + USED)
      .get(trigger, row.seq);
    return Boolean(channel) && row.chat === channel && row.kind === 'text' && digest === text && !reused
      && withinWindow(row.created, now, cardWindowS);
  }
  if (trigger.startsWith('card:') || trigger.startsWith('card2:')) {
    // a card approves one text reply; the digest covers agentText, so any other kind (a reaction sends raw text) refuses
    if ((row.kind || 'text') !== 'text' || row.ref) return false;
    const v2 = trigger.startsWith('card2:');
    const digest = trigger.split(':').pop();
    const sent = agentText(row.text);
    // card2: his Approve covers this chat and these exact sent words (whatsapp_link.card_digest);
    // card: an older release's card, the 0b5c1c3 rule: the digest of the outgoing text itself
    const text = createHash('sha256').update(v2 ? 'card-v2\n' + String(row.chat) + '\n' + sent : sent, 'utf8').digest('hex');
    // one card is used once whatever prefix or digest wrote it: the reuse check is by card id (453858463ae3), compared in
    // JavaScript, never by a SQL length (a non-BMP id counts differently there; 54afeecb2fa4)
    const id = trigger.slice(trigger.indexOf(':') + 1, trigger.length - digest.length);   // '<card id>:'
    const reused = db.prepare("SELECT trigger FROM outbox WHERE (trigger LIKE 'card:%' OR trigger LIKE 'card2:%') AND seq != ?"
      + ' AND ' + USED).all(row.seq)
      .some((r) => r.trigger === trigger || String(r.trigger).startsWith('card:' + id) || String(r.trigger).startsWith('card2:' + id));
    return digest === text && !reused && withinWindow(row.created, now, cardWindowS);
  }
  const ask = db.prepare('SELECT chat, ts FROM asks WHERE id = ?').get(trigger);
  if (ask && ask.chat === row.chat && withinWindow(ask.ts, now, triggerWindowS)) return true;
  const said = channelDb.prepare('SELECT chat, sender, from_me, ts FROM messages WHERE id = ?').get(trigger);
  if (said && channel && said.chat === channel && (said.from_me || founderIds.has(bare(said.sender)))
    && withinWindow(said.ts, now, triggerWindowS)) return true;
  if (!followups || row.kind !== 'text') return false;
  const reply = db.prepare('SELECT chat, sender, from_me, quoted, ts FROM messages WHERE id = ?').get(trigger);
  if (!reply || !reply.quoted || reply.chat !== row.chat || !withinWindow(reply.ts, now, triggerWindowS)) return false;
  // Anyone else's reply: talk only (D-070), a text answer to that very reply; the owner composed it with no tools.
  if (!reply.from_me && !founderIds.has(bare(reply.sender)) && row.ref !== trigger) return false;
  // Only a text this bridge sent is "ours": history and read rows record someone else's message id as their anchor.
  const ours = db.prepare("SELECT 1 FROM outbox WHERE message_id = ? AND chat = ? AND state = 'sent' AND COALESCE(kind, 'text') = 'text'")
    .get(reply.quoted, reply.chat);
  const used = db.prepare("SELECT 1 FROM outbox WHERE trigger = ? AND seq != ? AND " + USED)
    .get(trigger, row.seq);
  return Boolean(ours && !used);
}

// One outbox action, as link.mjs runs it every outboxPollMs (one at a time): the next approved row (history paced,
// sends never wait), claimed once, authorized before anything leaves, then settled with the socket's own answer.
// Here so the real dispatch is driven with a fake socket in tests; link.mjs hands over its live socket.
// admitted(chat): his chat choice read again at dispatch; authorized(row): authorize() with the bridge's values.
// The reason a refused older "card:" row carries (whatsapp_link.LEGACY_CARD_REASON is the same words).
export const LEGACY_CARD_REASON = 'This approval was made in the old format; approve again';

// A message id in WhatsApp's own shape (Baileys generateMessageIDV2: '3EB0' + 18 upper hex), chosen before sending.
export const ownMessageId = () => '3EB0' + randomBytes(9).toString('hex').toUpperCase();

export function outboxDispatcher(db, params, signKey = null) {
  if (!db.prepare('PRAGMA table_info(outbox)').all().some((c) => c.name === 'sig')) db.exec('ALTER TABLE outbox ADD COLUMN sig TEXT');
  // B13: a sent row carries this run's signature over (seq, chat, text, message id), so the app binds an approval note
  // to the message WhatsApp took, never to a message_id anything else wrote into the row.
  if (!db.prepare('PRAGMA table_info(outbox)').all().some((c) => c.name === 'sign_error')) db.exec('ALTER TABLE outbox ADD COLUMN sign_error TEXT');
  const signSent = db.prepare('UPDATE outbox SET sig = ? WHERE seq = ?');
  const signFailed = db.prepare('UPDATE outbox SET sign_error = ? WHERE seq = ?');
  // The quoted text comes only from the destination chat: an id from another chat never carries its words along.
  const quotedText = db.prepare('SELECT text FROM messages WHERE id = ? AND chat = ?');
  const oldestIn = db.prepare('SELECT id, from_me, ts FROM messages WHERE chat = ? AND ts > 0 ORDER BY ts LIMIT 1');
  const claim = db.prepare("UPDATE outbox SET state = 'sending' WHERE seq = ? AND state = 'approved'");
  const finish = db.prepare('UPDATE outbox SET state = ?, message_id = ?, error = ? WHERE seq = ?');
  const stampTry = db.prepare('UPDATE outbox SET done = ? WHERE seq = ?');
  const stampId = db.prepare("UPDATE outbox SET message_id = ? WHERE seq = ? AND state = 'sending'");
  return async (live, { authorized, admitted, now }) => {
    let own = null;
    let row = nextRow(db);
    if (row?.kind === 'history' && !historyTurn(db, now, params)) row = nextSend(db);  // paced; sends never wait
    if (!row || claim.run(row.seq).changes !== 1) return;
    if (row.kind === 'history') stampTry.run(Math.floor(now), row.seq);  // counts toward the pace even if it fails
    if (!authorized(row)) {
      // an older release's "card:" approval never vanishes: it fails visibly, and whatsapp_link tells its card and asker
      if (String(row.trigger || '').startsWith('card:')) finish.run('failed', null, LEGACY_CARD_REASON, row.seq);
      else finish.run('refused', null, 'not asked for by the user', row.seq);
      return;
    }
    try {
      const key = row.ref ? { remoteJid: row.chat, id: row.ref, fromMe: !!row.ref_from_me } : null;
      if (row.kind === 'history' && !admitted(row.chat)) {
        // His chat choice is read again at dispatch: a request queued before he dropped the chat never reaches the phone.
        finish.run('failed', null, 'chat is not in the chosen chats', row.seq);
      } else if (row.kind === 'history') {
        // Ask the phone for the messages before an anchor (given, else the oldest held); they arrive as
        // messaging-history.set. A given anchor (ref, text = its unix time) reaches a chat with nothing held.
        const oldest = row.ref ? { id: row.ref, from_me: row.ref_from_me, ts: Number(row.text) } : oldestIn.get(row.chat);
        if (!oldest) { finish.run('failed', null, 'no message in this chat to page back from', row.seq); return; }
        await live.fetchMessageHistory(params.historyPage,
          { remoteJid: row.chat, id: oldest.id, fromMe: !!oldest.from_me }, oldest.ts);
        finishHistory(db, row.seq);
      } else if (row.kind === 'read') {
        await live.readMessages([key]);
        finish.run('read', row.ref, null, row.seq);
      } else {
        const [content, options] = outboxMessage(row, row.ref ? quotedText.get(row.ref, row.chat)?.text || '' : '');
        // Provenance before anything leaves (B7): a text or reaction goes with an id chosen here and kept on its row first,
        // so WhatsApp's echo of it (which can arrive before sendMessage resolves) is already known as ours.
        own = row.kind === 'delete' ? null : ownMessageId();
        if (own) stampId.run(own, row.seq);
        const sent = await live.sendMessage(row.chat, content, own ? { ...options, messageId: own } : options);
        const result = outboxResult({ ...row, message_id: own }, sent);
        finish.run(...result, row.seq);
        // B13: the sent row is signed over the id WhatsApp took (its answer, else the id it was sent with)
        // A signing failure never un-sends the row (c5b633f161a4): it stays sent with its id, unsigned (so it never counts
        // as his decision), and the failure is kept apart in sign_error and the bridge log.
        if (result[0] === 'sent' && result[1]) {
          try { signSent.run(sentSig(signKey, row, result[1]), row.seq); }
          catch (error) {
            const why = String(error?.message || error).slice(0, 300);
            signFailed.run(why, row.seq);
            process.stderr.write(`outbox ${row.seq}: sent, signing failed: ${why}
`);
          }
        }
      }
    } catch (error) {
      // a send that was tried keeps its id (it may have landed), so its card stays used (USED in authorize)
      finish.run('failed', own, String(error?.message || error).slice(0, 300), row.seq);
    }
  };
}

// An edit of an earlier message (WhatsApp's protocol edit, or its edited-message wrapper). Never stored: an edit can
// never turn an old message into a new instruction or an Approve decision.
export const isEdit = (m) => Boolean(m?.message?.editedMessage || m?.message?.protocolMessage?.editedMessage
  || m?.message?.protocolMessage?.type === 14);

// The decision reactions kept from his channel (✅ approve, ❌ deny; nodelang/whatsapp_approvals decides).
export const DECISION_EMOJI = new Set(['✅', '❌']);

// Rows that can decide an Approve card are signed by this bridge (B13, D-085 rev 2): an HMAC over exactly what WhatsApp
// delivered, under the key the running app hands over on this process's stdin (never env, argv or disk). The app
// (whatsapp_approvals.verify_bridge_event) acts only on a row whose sig matches the key it holds, so a row written into
// link.sqlite3 by anything else, or under another run's key, decides nothing. The signed bytes are
// whatsapp_approvals.bridge_event_material: the JSON of [id, chat, sender, fromMe (true/false), ts, text, target, emoji].
export const rowSig = (key, [id, chat, sender, fromMe, ts, text, target, emoji]) => (key?.length >= 32
  ? createHmac('sha256', key).update(JSON.stringify([id, chat, sender, Boolean(fromMe), ts, text ?? null, target ?? null,
    emoji ?? null]), 'utf8').digest('hex') : null);
// B13 recovery at each connect: a decision reaction in his channel stored under an earlier run's key (that run ended
// before the app read it) is asked of WhatsApp's own history again, never re-signed from this store. The page before
// the newest such reaction holds its note with the note's reactions; keep() signs them under this run's key.
export function recoverChannel(db, key, chan, now, windowS = 3600) {
  if (!chan || !key?.length) return false;
  const stale = db.prepare('SELECT id, chat, target, sender, from_me, emoji, ts, sig FROM reactions WHERE chat = ? AND ts >= ?'
    + ' ORDER BY ts DESC').all(chan, Math.floor(now - windowS))
    .find((r) => r.sig !== rowSig(key, [r.id, r.chat, r.sender, r.from_me, r.ts, null, r.target, r.emoji]));
  return Boolean(stale) && db.prepare("INSERT INTO outbox (chat, text, state, created, kind, ref, ref_from_me) SELECT ?, ?,"
    + " 'approved', ?, 'history', ?, ? WHERE NOT EXISTS (SELECT 1 FROM outbox WHERE kind = 'history' AND chat = ? AND ref = ?"
    + " AND state = 'approved')").run(chan, String(stale.ts + 1), Math.floor(now), stale.id, stale.from_me ? 1 : 0, chan,
    stale.id).changes === 1;
}
// A message this account sent, as WhatsApp delivers it back (live echo or a history page): its outbox row in his
// channel, with that very text and that message id, is signed under this run's key (a note sent by an earlier run is
// thus bound again from what WhatsApp itself reports, never from the row alone).
export function resignSent(db, key, m, chan) {
  const text = m?.message?.conversation ?? m?.message?.extendedTextMessage?.text;
  if (!key?.length || !chan || m?.key?.remoteJid !== chan || !m.key.fromMe || !m.key.id || typeof text !== 'string') return 0;
  const row = db.prepare("SELECT seq, chat, text FROM outbox WHERE message_id = ? AND chat = ? AND state = 'sent'").get(m.key.id, chan);
  if (!row || agentText(row.text) !== text) return 0;
  return db.prepare('UPDATE outbox SET sig = ? WHERE seq = ?').run(sentSig(key, row, m.key.id), row.seq).changes;
}
// One sent outbox row: whatsapp_approvals._sent_event checks the same bytes.
export const sentSig = (key, row, messageId) => rowSig(key, ['sent:' + row.seq, row.chat, '', true, 0,
  createHash('sha256').update(String(row.text ?? ''), 'utf8').digest('hex'), messageId, null]);
// This account's own ids as the bridge reports them in status.json (whatsapp_link._verified_ids checks the same bytes).
export const statusSig = (key, dir, ids) => rowSig(key, ['status', dir, '', false, 0, ids.join(','), null, null]);
// The first stdin line (hex of 32 to 64 bytes; the app sends 32), or an empty key when it is missing or malformed.
export const readKey = (stream) => new Promise((done) => {
  let text = '';
  let over = false;
  const finish = () => {
    if (over) return;
    over = true;
    stream.removeListener('data', more);
    const line = text.split('\n')[0].trim();
    done(Buffer.from(/^(?:[0-9a-f]{2}){32,64}$/.test(line) ? line : '', 'hex'));
  };
  const more = (chunk) => { text += chunk; if (text.includes('\n')) { stream.pause(); finish(); } };
  stream.setEncoding('utf8');
  stream.on('data', more);
  stream.once('end', finish);
});
// The decision reactions one WhatsApp message carries in his channel, as [id, chat, target, sender, fromMe 0/1, emoji,
// ts]: a live reaction message (its own key; it reacts to reactionMessage.key), or the reactions a message holds when
// it comes back from WhatsApp's history (each with the reacting message's own key). One reaction has one id on both
// paths, so a reaction that arrives both ways is one row and one decision.
export function reactionsIn(m, chan) {
  if (!chan || m?.key?.remoteJid !== chan) return [];
  const live = m.message?.reactionMessage;
  const found = live ? [{ key: m.key, target: live.key?.id, text: live.text, ts: Number(m.messageTimestamp || 0) }]
    : (m.reactions || []).map((r) => ({ key: r.key, target: m.key.id, text: r.text,
      ts: Math.floor(Number(r.senderTimestampMs || 0) / 1000) }));
  return found.filter((r) => r.key?.id && r.target && DECISION_EMOJI.has(r.text))
    .map((r) => [r.key.id, chan, r.target, r.key.participant || r.key.remoteJid || '', r.key.fromMe ? 1 : 0, r.text, r.ts]);
}
// A reaction ArchHub would send onto one of its approval notes (in this store or the main number's): never sent, so no
// agent can put a decision emoji on a card note through the bridge.
export const reactsOnApprovalNote = (row, ...stores) => row.kind === 'react' && Boolean(row.ref) && stores.some((s) =>
  s.prepare("SELECT 1 FROM outbox WHERE message_id = ? AND trigger LIKE 'approval:%'").get(row.ref));
// A decision reaction as WhatsApp delivered it: [id, chat, target, sender, fromMe 0/1, emoji, ts]. A redelivery of the
// same reaction from WhatsApp replaces the row with the protocol's fields and this key's sig.
export function reactionWriter(db, key) {
  const put = db.prepare('INSERT INTO reactions (id, chat, target, sender, from_me, emoji, ts, sig) VALUES (?, ?, ?, ?, ?, ?, ?, ?)'
    + ' ON CONFLICT(id) DO UPDATE SET chat = excluded.chat, target = excluded.target, sender = excluded.sender,'
    + ' from_me = excluded.from_me, emoji = excluded.emoji, ts = excluded.ts, sig = excluded.sig');
  return ([id, chat, target, sender, fromMe, emoji, ts]) => put.run(id, chat, target, sender, fromMe, emoji, ts,
    rowSig(key, [id, chat, sender, fromMe, ts, null, target, emoji]));
}
// A message as WhatsApp delivered it: [id, chat, sender, name, fromMe 0/1, ts, text, quoted]. A held row keeps its
// text (a seen media item is richer than its redelivery); it gets this key's sig only when its signed fields equal
// what WhatsApp just delivered, so no row is ever signed for content the protocol did not carry.
export function messageWriter(db, key) {
  const put = db.prepare('INSERT INTO messages (id, chat, sender, name, from_me, ts, text, quoted, sig)'
    + ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET sig = excluded.sig'
    + ' WHERE chat IS excluded.chat AND sender IS excluded.sender AND from_me IS excluded.from_me AND ts IS excluded.ts'
    + ' AND text IS excluded.text AND quoted IS excluded.quoted');
  return ([id, chat, sender, name, fromMe, ts, text, quoted]) =>
    put.run(id, chat, sender, name, fromMe, ts, text, quoted, rowSig(key, [id, chat, sender, fromMe, ts, text, quoted, null]));
}

// B7 provenance (62358c5d3), kept as an extra filter before reactionWriter: it only refuses rows, never accepts one
// that B13's signed-row check would refuse. A decision reaction [id, chat, target, sender, fromMe, emoji, ts] is the
// bridge's own (an agent's whatsapp.react echoes back from_me, maybe before its outbox row has WhatsApp's id) when its
// id is on an outbox row, or it is from_me on a message the bridge reacts on (an outbox 'react' row there in any
// state: a send that threw may still have landed).
export const bridgeOwnReaction = (db, [id, chat, target, , fromMe]) => Boolean(
  db.prepare('SELECT 1 FROM outbox WHERE message_id = ?').get(id)
  || (fromMe && db.prepare("SELECT 1 FROM outbox WHERE chat = ? AND ref = ? AND kind = 'react'").get(chat, target)));
// The reactions row one incoming live reaction would store, or null: only a ✅/❌ in his channel, never the bridge's own.
export function decisionReaction(db, m, chan) {
  const reaction = m?.message?.reactionMessage;
  if (!chan || m?.key?.remoteJid !== chan || !reaction?.key?.id || !DECISION_EMOJI.has(reaction.text)) return null;
  const row = [m.key.id, chan, reaction.key.id, m.key.participant || m.key.remoteJid || '', m.key.fromMe ? 1 : 0, reaction.text,
    Number(m.messageTimestamp || 0)];
  return bridgeOwnReaction(db, row) ? null : row;
}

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
// On each reconnect: the store-wide gap requests when GAP_BACKFILL is on (they end in backfill([]) too); off, exactly
// 0b5c1c3's backfill([]) for asks whose message never arrived. One of the two always runs (Codex 4e76ce4420f7).
export function reconnectBackfill(backfill, backfillGaps, gapOn = GAP_BACKFILL) {
  if (gapOn) backfillGaps(); else backfill([]);
}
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
// A chat is admitted when it is in his choice (null = every chat). His ArchHub channel is kept because it is listed in
// his choice (whatsapp_link writes it into every list), never as a bypass of the list (Codex release review 309655580551).
export const admits = (only, chat) => Boolean(chat) && (!only || only.has(chat));
// legacyEvery: the launcher's word (ARCHHUB_WA_LEGACY_EVERY, set by whatsapp_link.link() for a further number only)
// that the first number holds the legacy list from before the picker. A further number with no file of its own then
// keeps every chat, as at 0b5c1c3. The bridge never opens the first number's file itself (effects review 5eba21d02dba).
// mainMark: the first number's allow.chosen, checked for presence only (lstat, never opened or followed) on every use:
// the moment his choice there is marked, the launch word no longer applies (live revocation, no restart needed).
export function allowedIn(folder, warn = () => {}, strict = false, { mark = CHOICE_MARK, legacyEvery = false, mainMark } = {}) {
  const marked = present(join(folder, 'allow.chosen'));  // anything there counts (fail closed: no chat widening)
  let found;
  try { found = JSON.parse(readFileSync(join(folder, 'allow.json'), 'utf8')); }
  catch (error) {
    // only a truly absent file: a dangling link at that name is an unreadable choice (no chat)
    if (error?.code === 'ENOENT' && strict && !marked && legacyEvery === true && mainMark && !present(mainMark)
      && !present(join(folder, 'allow.json'))) return null;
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
