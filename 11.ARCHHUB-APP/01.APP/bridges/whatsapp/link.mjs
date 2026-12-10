// ArchHub WhatsApp link: one linked device (like WhatsApp Desktop) on the user's PC.
// Adapted from Baileys' example (MIT, github.com/WhiskeySockets/Baileys): no store library;
// messages go to one ArchHub-owned SQLite file (node:sqlite, no native build). It acts only on
// 'approved' outbox rows (send, reply, react, mark read) that nodelang/whatsapp_link writes.
// Usage: node link.mjs <state-dir>   (state-dir holds auth/, link.sqlite3, status.json, qr.png)
import { createCipheriv, createDecipheriv, randomBytes } from 'node:crypto';
import { mkdirSync, readdirSync, readFileSync, unlinkSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import QRCode from 'qrcode';
import { allowedIn, askAnchors, authorize, bare, DECISION_EMOJI, installedOrStricter, finishHistory, gapAnchors, gapRequests, historyTurn, isEdit,
  nextRow, nextSend, openGaps, outboxMessage, outboxResult, queueBackfill, settleHistory } from './authorize.mjs';
import { hear, VOICE } from './voice.mjs';
import { MEDIA, see, videoLink } from './media.mjs';
import makeWASocket, { ALL_WA_PATCH_NAMES, Browsers, BufferJSON, DisconnectReason, fetchLatestWaWebVersion, initAuthCreds, normalizeMessageContent, proto } from '@whiskeysockets/baileys';

// Credentials at rest: Baileys' multi-file layout, each file sealed with AES-256-GCM under the key the app
// hands over in ARCHHUB_WA_KEY (kept DPAPI-protected by nodelang/whatsapp_link). A plain file left by an
// older version is read once and written back sealed.
const KEY = Buffer.from(process.env.ARCHHUB_WA_KEY || '', 'hex');
delete process.env.ARCHHUB_WA_KEY;
const SEALED = 'ah1:';
function seal(text) {
  const iv = randomBytes(12);
  const cipher = createCipheriv('aes-256-gcm', KEY, iv);
  const body = Buffer.concat([cipher.update(text, 'utf8'), cipher.final()]);
  return SEALED + Buffer.concat([iv, cipher.getAuthTag(), body]).toString('base64');
}
function unseal(stored) {
  if (!stored.startsWith(SEALED)) return stored;
  const raw = Buffer.from(stored.slice(SEALED.length), 'base64');
  const decipher = createDecipheriv('aes-256-gcm', KEY, raw.subarray(0, 12));
  decipher.setAuthTag(raw.subarray(12, 28));
  return Buffer.concat([decipher.update(raw.subarray(28)), decipher.final()]).toString('utf8');
}
async function useSealedAuthState(folder) {
  const file = (name) => join(folder, `${name.replace(/\//g, '__').replace(/:/g, '-')}.json`);
  const write = (data, name) => writeFileSync(file(name), seal(JSON.stringify(data, BufferJSON.replacer)));
  const read = (name) => {
    try { return JSON.parse(unseal(readFileSync(file(name), 'utf8')), BufferJSON.reviver); }
    catch (error) { if (error?.code !== 'ENOENT') warn('credential file unreadable:', name, error.message); return null; }
  };
  for (const name of readdirSync(folder)) {  // migrate plain files from before sealing
    const path = join(folder, name);
    const stored = readFileSync(path, 'utf8');
    if (name.endsWith('.json') && !stored.startsWith(SEALED)) writeFileSync(path, seal(stored));
  }
  const creds = read('creds') || initAuthCreds();
  return {
    state: {
      creds,
      keys: {
        get: async (type, ids) => Object.fromEntries(ids.map((id) => {
          let value = read(`${type}-${id}`);
          if (type === 'app-state-sync-key' && value) value = proto.Message.AppStateSyncKeyData.fromObject(value);
          return [id, value];
        })),
        set: async (data) => {
          for (const type in data) for (const id in data[type]) {
            const value = data[type][id];
            if (value) write(value, `${type}-${id}`);
            else try { unlinkSync(file(`${type}-${id}`)); } catch (error) { if (error?.code !== 'ENOENT') warn('key not removed:', error.message); }
          }
        },
      },
    },
    saveCreds: async () => write(creds, 'creds'),
  };
}

// The link node's typed parameters (milliseconds).
const NODE = { id: 'whatsapp.link', params: { reconnectMs: 3000, outboxPollMs: 1500, historyPage: 50, busyMs: 10000, gapMinS: 120, activeDays: 30, historyPerHour: 20, historySpacingS: 30 } };  // voice limits: VOICE in voice.mjs
const PARAMS = NODE.params;
// Train 1: the request and Approve windows, notice limits and ask emoji are fixed at the installed values (WhatsApp
// owner decision; Settings › WhatsApp shows them inert). Train 2 makes them persisted owner values (authorize.settingFrom).
// A stricter value he saved before still holds (a shorter window, fewer notices); nothing can widen past the fixed one.
const SETTINGS = { file: process.env.ARCHHUB_WA_SETTINGS || "", defaults: JSON.parse(process.env.ARCHHUB_WA_DEFAULTS || "{}"),
  ranges: JSON.parse(process.env.ARCHHUB_WA_RANGES || "{}") };
// One read state for the bridge's life; settings.seen beside the link carries "it was read" across restarts.
const HELD = { ...SETTINGS, seen: {}, last: {}, mark: join(process.argv[2] || '.', 'settings.seen') };
// Reading the saved Settings values at all ships off (the launcher sets no ARCHHUB_WA_LIVE_SETTINGS): the bridge opens no
// settings file and uses exactly the installed values (Codex release review edc47a96888b). Train 2 turns it on.
const limit = (key, fixed, scale, longer = false) => installedOrStricter(process.env.ARCHHUB_WA_LIVE_SETTINGS === '1', HELD, key, fixed, scale, longer);
const FIXED = { askEmoji: '🤖', get triggerWindowS() { return limit('waTriggerMin', 1800, 60); },
  get cardWindowS() { return limit('waCardS', 60, 1); }, get noticePerHour() { return limit('waNoticePerHour', 6, 1); },
  get noticeDedupeS() { return limit('waNoticeDedupeMin', 3600, 60, true); } };
// libsignal prints session records (key bytes) through console.*; nothing of that may reach bridge.log.
const warn = (...parts) => process.stderr.write(parts.map(String).join(' ') + '\n');
console.log = console.info = console.warn = console.debug = console.error = () => {};
const dir = process.argv[2];
if (!dir) { warn('usage: node link.mjs <state-dir>'); process.exit(2); }
if (KEY.length !== 32) { warn('no credential key: start the link from ArchHub'); process.exit(2); }
mkdirSync(join(dir, 'auth'), { recursive: true });

const db = new DatabaseSync(join(dir, 'link.sqlite3'));
// The app reads and queues while this process writes: WAL plus a busy wait, never "database is locked".
db.exec('PRAGMA journal_mode = WAL');
db.exec('PRAGMA busy_timeout = ' + NODE.params.busyMs);
db.exec(`CREATE TABLE IF NOT EXISTS messages (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, chat TEXT, sender TEXT, name TEXT,
  from_me INTEGER, ts INTEGER, text TEXT)`);
db.exec(`CREATE TABLE IF NOT EXISTS outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT, text TEXT,
  state TEXT, message_id TEXT, error TEXT, created INTEGER)`);
// kind: text (ref = message quoted), react (text = emoji, ref = message), read (ref = message),
// history (page back one batch in this chat).
const present = new Set(db.prepare('PRAGMA table_info(outbox)').all().map((row) => row.name));
for (const column of ['kind TEXT', 'ref TEXT', 'ref_from_me INTEGER', 'trigger TEXT', 'done INTEGER']) {
  if (!present.has(column.split(' ')[0])) db.exec('ALTER TABLE outbox ADD COLUMN ' + column);
}
db.exec('CREATE TABLE IF NOT EXISTS names (jid TEXT PRIMARY KEY, name TEXT)');
const nameOf = db.prepare('INSERT INTO names (jid, name) VALUES (?, ?) ON CONFLICT(jid) DO UPDATE SET name = excluded.name');
function keepNames(list, field) {
  for (const item of list || []) {
    const name = item?.[field] || item?.name || item?.notify || item?.verifiedName;
    // A contact can be addressed by phone JID or by its LID; chats use either, so both get the name.
    for (const jid of [item?.id, item?.lid, item?.phoneNumber]) if (jid && name) nameOf.run(jid, String(name).slice(0, 200));
  }
}
// The quoted text comes only from the destination chat: an id from another chat never carries its words along.
const quotedText = db.prepare('SELECT text FROM messages WHERE id = ? AND chat = ?');
const oldestIn = db.prepare('SELECT id, from_me, ts FROM messages WHERE chat = ? AND ts > 0 ORDER BY ts LIMIT 1');
const claim = db.prepare("UPDATE outbox SET state = 'sending' WHERE seq = ? AND state = 'approved'");
const finish = db.prepare('UPDATE outbox SET state = ?, message_id = ?, error = ? WHERE seq = ?');
const stampTry = db.prepare('UPDATE outbox SET done = ? WHERE seq = ?');
// quoted: the message this one replies to (so "from this message on" can be read exactly).
if (!new Set(db.prepare('PRAGMA table_info(messages)').all().map((r) => r.name)).has('quoted')) {
  db.exec('ALTER TABLE messages ADD COLUMN quoted TEXT');
}
const insert = db.prepare('INSERT OR IGNORE INTO messages (id, chat, sender, name, from_me, ts, text, quoted) VALUES (?, ?, ?, ?, ?, ?, ?, ?)');
db.exec(`CREATE TABLE IF NOT EXISTS asks (id TEXT PRIMARY KEY, chat TEXT, target TEXT, ts INTEGER,
  state TEXT DEFAULT 'open')`);
const askFor = db.prepare('INSERT OR IGNORE INTO asks (id, chat, target, ts) VALUES (?, ?, ?, ?)');
// Check and cross reactions in his channel chat, as WhatsApp reports them (sender = the reacting member); the app decides.
db.exec(`CREATE TABLE IF NOT EXISTS reactions (id TEXT PRIMARY KEY, chat TEXT, target TEXT, sender TEXT,
  from_me INTEGER, emoji TEXT, ts INTEGER)`);
const reacted = db.prepare('INSERT OR IGNORE INTO reactions (id, chat, target, sender, from_me, emoji, ts) VALUES (?, ?, ?, ?, ?, ?, ?)');
// The message inside every wrapper WhatsApp uses (disappearing, view once v1/v2, album child, edited, document
// with caption): Baileys' own unwrapping, so no kind of message is skipped as empty.
const content = (m) => normalizeMessageContent(m?.message) || {};

function quotedId(m) {
  const inner = content(m);
  for (const part of Object.values(inner)) if (part?.contextInfo?.stanzaId) return part.contextInfo.stanzaId;
  return null;
}

const PAGE = `<!doctype html><meta charset="utf-8"><title>Link WhatsApp · ArchHub</title>
<style>body{font:18px system-ui;background:#102021;color:#fff;display:grid;place-items:center;min-height:95vh;margin:0}
img{background:#fff;border-radius:12px;width:380px}p{max-width:40ch;text-align:center}</style>
<div><p>On your phone: WhatsApp &rarr; Settings &rarr; <b>Linked devices</b> &rarr; <b>Link a device</b>, then scan.</p>
<img id="q" src="qr.png" alt="QR code"></div>
<script>setInterval(()=>{document.getElementById('q').src='qr.png?'+Date.now()},3000)</script>`;

const status = (state, extra = {}) =>
  writeFileSync(join(dir, 'status.json'), JSON.stringify({ state, pid: process.pid, at: Date.now(), ...extra }));

function textOf(m) {
  const inner = content(m);
  return inner.conversation || inner.extendedTextMessage?.text || inner.imageMessage?.caption
    || inner.videoMessage?.caption || inner.documentMessage?.caption
    || (inner.documentMessage ? '[document] ' + (inner.documentMessage.fileName || '') : '')
    || (inner.imageMessage ? '[image]' : '') || (inner.audioMessage ? '[voice note]' : '')
    || (inner.videoMessage ? '[video]' : '') || '';
}

// The user's chosen chats, read on every use so a change in Settings applies at once (authorize.allowedIn).
// One choice for every linked number: the first number's folder holds allow.json (whatsapp_link.keep_only).
// Each number reads its own allow.json (whatsapp_link.keep_only writes every number's); a further number with no
// file of its own keeps no chat (Codex release review 9422fb5c98ed).
const furtherNumber = Boolean(process.env.ARCHHUB_WA_MAIN_DB) && process.env.ARCHHUB_WA_MAIN_DB !== join(dir, 'link.sqlite3');
const allowed = () => allowedIn(dir, warn, furtherNumber);
// His ArchHub channel is kept because it is listed in his choice (whatsapp_link writes it into every list), never
// as a bypass of the list (Codex release review 309655580551).
const admits = (only, chat) => Boolean(chat) && (!only || only.has(chat));

function keep(list, live = false) {
  const only = allowed();
  for (const m of list || []) {
    if (isEdit(m)) continue;
    const reaction = m?.message?.reactionMessage;
    if (reaction) {
      const chan = channelNow();  // his channel as set now in Settings › WhatsApp
      if (chan && m.key?.remoteJid === chan && reaction.key?.id && DECISION_EMOJI.has(reaction.text)) {
        reacted.run(m.key.id, chan, reaction.key.id, m.key.participant || m.key.remoteJid || '',
          m.key.fromMe ? 1 : 0, reaction.text, Number(m.messageTimestamp || 0));
      }
      // The user's own 🤖 reaction on any message asks ArchHub to answer that message in its chat.
      // An ask emoji that is unavailable (unreadable settings) or empty matches nothing: a removed reaction is never an ask.
      // Only a live reaction asks: one replayed by history sync may have meant something else under an earlier emoji.
      else if (live && m.key?.fromMe && typeof reaction.text === 'string' && reaction.text.trim()
        && !DECISION_EMOJI.has(reaction.text) && reaction.text === FIXED.askEmoji && reaction.key?.id
        && admits(allowed(), reaction.key.remoteJid || m.key.remoteJid)) {
        askFor.run(m.key.id, reaction.key.remoteJid || m.key.remoteJid, reaction.key.id, Number(m.messageTimestamp || 0));
      }
      continue;
    }
    const text = textOf(m);
    if (!text && m?.messageStubType === proto.WebMessageInfo.StubType.CIPHERTEXT && m.key?.remoteJid) { unreadable(m); continue; }
    if (!m?.key?.id || !text || m.key.remoteJid === 'status@broadcast') continue;
    if (!admits(only, m.key.remoteJid)) continue;
    if (live && text === '[voice note]' && WHISPER.bin && WHISPER.model) { voiceLater(m); continue; }
    if (live && byFounder(m) && mediaOf(m)) { mediaLater(m, text); continue; }
    store(m, text);
  }
}

// Backfill (authorize.mjs): each chat's open gap is kept in the store (gaps), opened at start and after the socket
// was closed for longer than gapMinS, so a restart never forgets it. Anchors become 'history' outbox rows.
openGaps(db, Date.now() / 1000, PARAMS);
settleHistory(db);  // older history rows that ended 'sent' with their anchor as message_id
let closedAt = 0;
function backfill(list) {
  const only = allowed();
  const now = Date.now() / 1000;
  const real = (list || []).filter((m) => !isEdit(m) && !m?.message?.reactionMessage && textOf(m));
  for (const a of gapAnchors(db, real, pending)) {
    pending.delete(a.chat);
    if (admits(only, a.chat)) queueBackfill(db, { ...a, now });
  }
  for (const a of askAnchors(db)) if (admits(only, a.chat)) queueBackfill(db, { ...a, now });
}
// At each connect: every active chat that already holds a message after its open gap is asked over the outage.
function backfillGaps() {
  const only = allowed();
  const now = Date.now() / 1000;
  for (const a of gapRequests(db)) if (admits(only, a.chat)) queueBackfill(db, { ...a, now });
  backfill([]);  // asks whose message never arrived
}

// A message WhatsApp delivered but this device could not decrypt arrives as an empty stub: never silent. Baileys
// asks the sender to retry; the chat is also marked so its next readable message pages back over the stub.
const pending = new Map();
let unreadCount = 0;
let unreadSaid = 0;
function unreadable(m) {
  const ts = Number(m.messageTimestamp || 0) || Date.now() / 1000;
  pending.set(m.key.remoteJid, Math.min(pending.get(m.key.remoteJid) || ts, ts));
  unreadCount += 1;
  if (Date.now() - unreadSaid > 60000) {
    warn('messages not decrypted yet (WhatsApp retries; the next readable message in that chat pages back):', unreadCount);
    unreadSaid = Date.now();
  }
}

// A batch that fails to store is logged, never dropped silently (Baileys' own logger is silent here).
const guarded = (name, work) => (...args) => {
  try { work(...args); } catch (error) { warn(name + ' not stored:', error?.message || error); }
};

function store(m, text) {
  // Read again at the moment of storing: a voice note or media item finished after the chat was left out stays out.
  if (!admits(allowed(), m.key.remoteJid)) return;
  insert.run(m.key.id, m.key.remoteJid || '', m.key.participant || m.key.remoteJid || '', m.pushName || '',
    m.key.fromMe ? 1 : 0, Number(m.messageTimestamp || 0), text.slice(0, 8000), quotedId(m));
}

// A new voice note is stored once heard (voice.mjs, D-071), so readers get "[voice] <text>", or
// "[voice note]" if it could not be heard. One at a time; history is not heard.
const WHISPER = { bin: process.env.ARCHHUB_WA_WHISPER_BIN || '', model: process.env.ARCHHUB_WA_WHISPER_MODEL || '' };
const voiceQueue = [];
let voiceBusy = false;

function voiceLater(m) {
  if (voiceQueue.length >= VOICE.maxQueue) {  // a flood of notes: the oldest waiting one stays unheard, kept as text
    warn('voice queue full: oldest note stored unheard');
    store(voiceQueue.shift(), '[voice note]');
  }
  voiceQueue.push(m);
  if (!voiceBusy) drainVoice();
}

async function drainVoice() {
  voiceBusy = true;
  while (voiceQueue.length) {
    const m = voiceQueue.shift();
    let text = '[voice note]';
    try {
      const audio = content(m).audioMessage;
      // voice.mjs fetches (no redirects), decrypts and hears it itself, inside one budget.
      const said = await hear(audio, { bin: WHISPER.bin, model: WHISPER.model });
      if (said) text = '[voice] ' + said;
    } catch (error) { warn('voice note not transcribed:', error?.message || error); }
    store(m, text);
  }
  voiceBusy = false;
}

// A new image, video or shared video link that he sent himself is seen (media.mjs, D-073): stored once seen as
// "[image] … | file: <path>" or "[video] … | said: … | frames: <paths>", files under <state>/media/<message id>.
// Anything that cannot be seen is stored as before. One at a time; history and other senders' media are not fetched.
const TOOLS = { ffmpeg: process.env.ARCHHUB_WA_FFMPEG_BIN || '', ytdlp: process.env.ARCHHUB_WA_YTDLP_BIN || '' };
const mediaQueue = [];
let mediaBusy = false;
const byFounder = (m) => Boolean(m?.key?.fromMe) || founderIds.has(bare(m?.key?.participant || m?.key?.remoteJid || ''));

function mediaOf(m) {
  const inner = content(m);
  if (inner.imageMessage) return { kind: 'image', item: inner.imageMessage };
  if (!TOOLS.ffmpeg) return null;
  if (inner.videoMessage) return { kind: 'video', item: inner.videoMessage };
  const link = TOOLS.ytdlp && videoLink(inner.conversation || inner.extendedTextMessage?.text);
  return link ? { kind: 'link', link } : null;
}

function mediaLater(m, text) {
  if (mediaQueue.length >= MEDIA.maxQueue) {  // a flood: the oldest waiting item stays unseen, kept as text
    warn('media queue full: oldest item stored unseen');
    const [oldest, oldText] = mediaQueue.shift();
    store(oldest, oldText);
  }
  mediaQueue.push([m, text]);
  if (!mediaBusy) drainMedia();
}

async function drainMedia() {
  mediaBusy = true;
  while (mediaQueue.length) {
    const [m, text] = mediaQueue.shift();
    let seen = text;
    try {
      const { kind, item, link } = mediaOf(m);
      const caption = kind === 'link' ? text : (item.caption || '');
      seen = await see(item, { kind, link, caption, id: m.key.id, root: join(dir, 'media'),
        ffmpeg: TOOLS.ffmpeg, ytdlp: TOOLS.ytdlp, bin: WHISPER.bin, model: WHISPER.model });
    } catch (error) { warn('media not seen:', error?.message || error); }
    store(m, seen);
  }
  mediaBusy = false;
}

async function connect() {
  const { state, saveCreds } = await useSealedAuthState(join(dir, 'auth'));
  // A desktop profile with syncFullHistory receives the whole chat archive at link time (Baileys docs).
  // The current WhatsApp Web version (Baileys' own lookup), so the client never lags WhatsApp; on failure Baileys'
  // built-in version is used.
  const web = await fetchLatestWaWebVersion({}).catch(() => ({}));
  if (web?.version) warn('whatsapp web version', web.version.join('.'));
  const sock = makeWASocket({ auth: state, browser: Browsers.windows('Desktop'), markOnlineOnConnect: false,
    ...(web?.version ? { version: web.version } : {}),
    syncFullHistory: true, logger: (await import('pino')).default({ level: 'silent' }) });
  sock.ev.on('creds.update', saveCreds);
  // 'append' carries messages that arrived while this bridge was down: they are heard and seen like new ones.
  // Anchors are read before the batch is stored, so "already held" means held before this batch.
  sock.ev.on('messages.upsert', guarded('messages', ({ messages, type }) => {
    backfill(messages); keep(messages, type === 'notify' || type === 'append');
  }));
  sock.ev.on('messaging-history.set', guarded('history', ({ messages, chats, contacts }) => {
    backfill(messages); keep(messages); keepNames(chats, 'name'); keepNames(contacts, 'name');
  }));
  sock.ev.on('contacts.upsert', (list) => keepNames(list, 'name'));
  sock.ev.on('contacts.update', (list) => keepNames(list, 'name'));
  sock.ev.on('chats.upsert', (list) => keepNames(list, 'name'));
  sock.ev.on('groups.upsert', (list) => keepNames(list, 'subject'));
  sock.ev.on('connection.update', async ({ connection, lastDisconnect, qr }) => {
    if (qr) {
      await QRCode.toFile(join(dir, 'qr.png'), qr, { width: 420, margin: 2 });
      // WhatsApp rotates the code every ~20 s; the page reloads the image so one open window stays valid.
      writeFileSync(join(dir, 'qr.html'), PAGE);
      status('scan', { qr: join(dir, 'qr.html') });
    }
    if (connection === 'open') {
      // The founder's own identities, read from these credentials: only they can authorize an action.
      for (const jid of [sock.user?.id, sock.user?.lid]) if (jid) founderIds.add(bare(jid));
      status('linked', { me: sock.user?.name || '', me_ids: [...founderIds] }); live = sock;
      if (closedAt && Date.now() / 1000 - closedAt >= PARAMS.gapMinS) openGaps(db, Date.now() / 1000, PARAMS);
      closedAt = 0;
      backfillGaps();
      // Group subjects, so a chat can be found by its name.
      sock.groupFetchAllParticipating().then((groups) => keepNames(Object.values(groups), 'subject'))
        .catch((error) => warn('group names unavailable:', error?.message || error));
      // The phone's contact names reach a linked device through app-state sync (contactAction).
      // With no contact name held yet, drop the saved versions once so the phone sends a full snapshot.
      const fresh = !db.prepare("SELECT 1 FROM names WHERE jid NOT LIKE '%@g.us' LIMIT 1").get();
      const reset = fresh
        ? state.keys.set({ 'app-state-sync-version': Object.fromEntries(ALL_WA_PATCH_NAMES.map((n) => [n, null])) })
        : Promise.resolve();
      reset.then(() => sock.resyncAppState(ALL_WA_PATCH_NAMES, fresh))
        .then(() => warn('contact names held:', db.prepare("SELECT COUNT(*) AS n FROM names WHERE jid NOT LIKE '%@g.us'").get().n))
        .catch((error) => warn('contact names unavailable:', error?.message || error));
    }
    if (connection === 'close') {
      const code = lastDisconnect?.error?.output?.statusCode;
      if (code === DisconnectReason.loggedOut) { status('logged_out'); process.exit(0); }
      status('reconnecting', { code: code || 0 });
      if (!closedAt) closedAt = Date.now() / 1000;
      setTimeout(connect, PARAMS.reconnectMs);
    }
  });
}

// Authorization before anything leaves: authorize.mjs (tested on its own). The founder's identities come
// from these credentials and the app; the first number's store from the app; the channel from channel.json, per use.
const founderIds = new Set((process.env.ARCHHUB_WA_FOUNDER_IDS || '').split(',').filter(Boolean).map(bare));
const channelDb = process.env.ARCHHUB_WA_MAIN_DB && process.env.ARCHHUB_WA_MAIN_DB !== join(dir, 'link.sqlite3')
  ? new DatabaseSync(process.env.ARCHHUB_WA_MAIN_DB, { readOnly: true }) : db;
// His followups grant lives beside his channel (main number's folder); read per row, so a change applies at once.
const channelFile = join(process.env.ARCHHUB_WA_MAIN_DB ? join(process.env.ARCHHUB_WA_MAIN_DB, '..') : dir, 'channel.json');
const followups = () => { try { return Boolean(JSON.parse(readFileSync(channelFile, 'utf8')).followups); } catch { return false; } };
// His channel, pinned when the bridge starts (as before): a change in Settings › WhatsApp restarts the bridge through
// whatsapp_link.set_channel, so no live edit of channel.json redirects notices or triggers (Codex release review
// 98f156a3d02e). Unreadable = no channel, so channel-bound sends are refused.
// The launcher hands it over (whatsapp_link.link, as in 0b5c1c3): no launcher channel = no channel, whatever the file
// says (Codex release review 396231c50639).
const PINNED_CHANNEL = process.env.ARCHHUB_WA_CHANNEL || '';
const channelNow = () => PINNED_CHANNEL;
const authorized = (row) => authorize({ db, channelDb, row, founderIds, channel: channelNow(), now: Date.now() / 1000,
  triggerWindowS: FIXED.triggerWindowS, cardWindowS: FIXED.cardWindowS, followups: followups(),
  noticePerHour: FIXED.noticePerHour, noticeDedupeS: FIXED.noticeDedupeS, channelNow: channelNow() });

// One outbox action at a time, at human pace, and only for an authorized row.
let live = null;
let busy = false;
setInterval(async () => {
  if (!live || busy) return;
  const now = Date.now() / 1000;
  let row = nextRow(db);
  if (row?.kind === 'history' && !historyTurn(db, now, PARAMS)) row = nextSend(db);  // paced; sends never wait
  if (!row || claim.run(row.seq).changes !== 1) return;
  if (row.kind === 'history') stampTry.run(Math.floor(now), row.seq);  // counts toward the pace even if it fails
  if (!authorized(row)) { finish.run('refused', null, 'not asked for by the user', row.seq); return; }
  busy = true;
  try {
    const key = row.ref ? { remoteJid: row.chat, id: row.ref, fromMe: !!row.ref_from_me } : null;
    if (row.kind === 'history' && !admits(allowed(), row.chat)) {
      // His chat choice is read again at dispatch: a request queued before he dropped the chat never reaches the phone.
      finish.run('failed', null, 'chat is not in the chosen chats', row.seq);
    } else if (row.kind === 'history') {
      // Ask the phone for the messages before an anchor (given, else the oldest held); they arrive as
      // messaging-history.set. A given anchor (ref, text = its unix time) reaches a chat with nothing held.
      const oldest = row.ref ? { id: row.ref, from_me: row.ref_from_me, ts: Number(row.text) } : oldestIn.get(row.chat);
      if (!oldest) { finish.run('failed', null, 'no message in this chat to page back from', row.seq); return; }
      await live.fetchMessageHistory(NODE.params.historyPage,
        { remoteJid: row.chat, id: oldest.id, fromMe: !!oldest.from_me }, oldest.ts);
      finishHistory(db, row.seq);
    } else if (row.kind === 'read') {
      await live.readMessages([key]);
      finish.run('read', row.ref, null, row.seq);
    } else {
      const [content, options] = outboxMessage(row, row.ref ? quotedText.get(row.ref, row.chat)?.text || '' : '');
      const sent = await live.sendMessage(row.chat, content, options);
      finish.run(...outboxResult(row, sent), row.seq);
    }
  } catch (error) {
    finish.run('failed', null, String(error?.message || error).slice(0, 300), row.seq);
  } finally { busy = false; }
}, PARAMS.outboxPollMs);

status('starting');
connect().catch((error) => { status('failed', { error: String(error?.message || error).slice(0, 300) }); process.exit(1); });
