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
import { admits, allowedIn, askAnchors, authorize, bare, bridgeOwnReaction, DECISION_EMOJI, gapAnchors, gapRequests, isEdit,
  messageWriter, openGaps, outboxDispatcher, queueBackfill, reactionsIn, reactionWriter, readKey, reconnectBackfill,
  recoverChannel, resignSent, settleHistory, statusSig } from './authorize.mjs';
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
// The bridge reads no settings file (Codex release reviews edc47a96888b, dac62223f513): no environment switch can turn
// reading on. Train 2 wires authorize.installedOrStricter (kept and tested) to persisted owner values.
const FIXED = { askEmoji: '🤖', triggerWindowS: 1800, cardWindowS: 60, noticePerHour: 6, noticeDedupeS: 3600 };
// libsignal prints session records (key bytes) through console.*; nothing of that may reach bridge.log.
const warn = (...parts) => process.stderr.write(parts.map(String).join(' ') + '\n');
console.log = console.info = console.warn = console.debug = console.error = () => {};
const dir = process.argv[2];
if (!dir) { warn('usage: node link.mjs <state-dir>'); process.exit(2); }
if (KEY.length !== 32) { warn('no credential key: start the link from ArchHub'); process.exit(2); }
// The row key (B13): fresh per spawn, from the app over stdin only. The bridge lives as long as that pipe: when the
// app that spawned it is gone, it exits, so what arrives meanwhile waits at WhatsApp and reaches the next spawn,
// which signs it with the next key (no row is ever left under a key nobody holds).
const MAC_KEY = await readKey(process.stdin);
if (MAC_KEY.length !== 32) { warn('no row key: start the link from ArchHub'); process.exit(2); }
process.stdin.once('end', () => process.exit(0));
process.stdin.resume();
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
// LOCK 5 (D-073): what a later on-demand download needs, kept for every media message and link preview WITHOUT
// fetching anything. media_key is a decryption key for a file on WhatsApp's own CDN: this file stays inside the
// user's profile like the messages beside it. shortcut: stored as base64 text, not sealed; seal it if the file is ever synced.
db.exec(`CREATE TABLE IF NOT EXISTS media_items (id TEXT PRIMARY KEY, chat TEXT, kind TEXT, mimetype TEXT,
  file_name TEXT, file_length INTEGER, url TEXT, direct_path TEXT, media_key TEXT, file_sha256 TEXT, thumb TEXT, ts INTEGER)`);
const nameOf = db.prepare('INSERT INTO names (jid, name) VALUES (?, ?) ON CONFLICT(jid) DO UPDATE SET name = excluded.name');
function keepNames(list, field) {
  for (const item of list || []) {
    const name = item?.[field] || item?.name || item?.notify || item?.verifiedName;
    // A contact can be addressed by phone JID or by its LID; chats use either, so both get the name.
    for (const jid of [item?.id, item?.lid, item?.phoneNumber]) if (jid && name) nameOf.run(jid, String(name).slice(0, 200));
  }
}
// quoted: the message this one replies to (so "from this message on" can be read exactly).
if (!new Set(db.prepare('PRAGMA table_info(messages)').all().map((r) => r.name)).has('quoted')) {
  db.exec('ALTER TABLE messages ADD COLUMN quoted TEXT');
}
// Check and cross reactions in his channel chat, as WhatsApp reports them (sender = the reacting member); the app decides.
db.exec(`CREATE TABLE IF NOT EXISTS reactions (id TEXT PRIMARY KEY, chat TEXT, target TEXT, sender TEXT,
  from_me INTEGER, emoji TEXT, ts INTEGER)`);
for (const table of ['messages', 'reactions']) {
  if (!new Set(db.prepare(`PRAGMA table_info(${table})`).all().map((r) => r.name)).has('sig')) {
    db.exec(`ALTER TABLE ${table} ADD COLUMN sig TEXT`);  // this bridge's signature (authorize.rowSig)
  }
}
const insert = messageWriter(db, MAC_KEY);
db.exec(`CREATE TABLE IF NOT EXISTS asks (id TEXT PRIMARY KEY, chat TEXT, target TEXT, ts INTEGER,
  state TEXT DEFAULT 'open')`);
const askFor = db.prepare('INSERT OR IGNORE INTO asks (id, chat, target, ts) VALUES (?, ?, ?, ?)');
const reacted = reactionWriter(db, MAC_KEY);  // table and sig column made above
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

// own_ids (this linked account's own ids, as its credentials say) carry this run's signature: the app records the
// founder only from signed lists, and never the channel bridge's own account.
const status = (state, extra = {}) =>
  writeFileSync(join(dir, 'status.json'), JSON.stringify({ state, pid: process.pid, at: Date.now(), ...extra,
    ...(extra.own_ids ? { sig: statusSig(MAC_KEY, dir, extra.own_ids) } : {}) }));

// A shared link's preview (title and description WhatsApp already put in the message) rides with its text, so an
// agent sees what a /p/ post or article is about without fetching it.
function previewText(inner) {
  const x = inner.extendedTextMessage;
  const said = [x?.title, x?.description].map((s) => String(s || '').trim()).filter(Boolean).join(' - ');
  return x?.text && said ? `${x.text}\n[preview] ${said.slice(0, 400)}` : '';
}

function textOf(m) {
  const inner = content(m);
  return inner.conversation || previewText(inner) || inner.extendedTextMessage?.text || inner.imageMessage?.caption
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
// The launcher's word on the first number's legacy list, for a further number only; this bridge never reads that file.
const legacyEvery = furtherNumber && process.env.ARCHHUB_WA_LEGACY_EVERY === '1';
const mainMark = furtherNumber ? join(process.env.ARCHHUB_WA_MAIN_DB, '..', 'allow.chosen') : undefined;  // presence only
const allowed = () => allowedIn(dir, warn, furtherNumber, { legacyEvery, mainMark });

function keep(list, live = false) {
  const only = allowed();
  for (const m of list || []) {
    if (isEdit(m)) continue;
    // his channel as set now in Settings › WhatsApp: live reactions, and those a message brings back from history
    // B13 signs what it keeps; B7's provenance filter refuses the bridge's own (an agent's) reaction first
    for (const fields of reactionsIn(m, channelNow())) if (!bridgeOwnReaction(db, fields)) reacted(fields);
    resignSent(db, MAC_KEY, m, channelNow());  // a note an earlier run sent, bound again from WhatsApp's own copy
    const reaction = m?.message?.reactionMessage;
    if (reaction) {
      // The user's own 🤖 reaction on any message asks ArchHub to answer that message in its chat.
      // An ask emoji that is unavailable (unreadable settings) or empty matches nothing: a removed reaction is never an ask.
      // Only a live reaction asks: one replayed by history sync may have meant something else under an earlier emoji.
      if (live && m.key?.fromMe && typeof reaction.text === 'string' && reaction.text.trim()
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
    keepMedia(m);
    if (live && text === '[voice note]' && WHISPER.bin && WHISPER.model) { voiceLater(m); continue; }
    if (live && byFounder(m) && mediaOf(m)) { mediaLater(m, text); continue; }
    store(m, text);
  }
}

// Backfill (authorize.mjs): each chat's open gap is kept in the store (gaps), opened at start and after the socket
// was closed for longer than gapMinS, so a restart never forgets it. Anchors become 'history' outbox rows.
openGaps(db, Date.now() / 1000, PARAMS);  // GAP_BACKFILL off: the 0b5c1c3 per-chat rule (authorize.mjs)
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

const MEDIA_FIELDS = { documentMessage: 'document', imageMessage: 'image', videoMessage: 'video', audioMessage: 'audio' };
const saveMedia = db.prepare(`INSERT OR IGNORE INTO media_items
  (id, chat, kind, mimetype, file_name, file_length, url, direct_path, media_key, file_sha256, thumb, ts)
  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`);
const b64 = (bytes) => (bytes?.length ? Buffer.from(bytes).toString('base64') : '');
// Nothing is downloaded here: only the descriptor (download.mjs fetches one item when an agent asks).
function keepMedia(m) {
  const inner = content(m), id = m.key.id, chat = m.key.remoteJid || '', ts = Number(m.messageTimestamp || 0);
  for (const [field, kind] of Object.entries(MEDIA_FIELDS)) {
    const x = inner[field];
    if (!x?.mediaKey?.length || !(x.url || x.directPath)) continue;
    saveMedia.run(id, chat, kind, String(x.mimetype || ''), String(x.fileName || ''), Number(String(x.fileLength ?? 0)),
      String(x.url || ''), String(x.directPath || ''), b64(x.mediaKey), b64(x.fileSha256), '', ts);
  }
  const link = inner.extendedTextMessage;
  if (link?.jpegThumbnail?.length) {
    saveMedia.run(id + ':preview', chat, 'preview', 'image/jpeg', '', link.jpegThumbnail.length, '', '', '', '', b64(link.jpegThumbnail), ts);
  }
}

function store(m, text) {
  // Read again at the moment of storing: a voice note or media item finished after the chat was left out stays out.
  if (!admits(allowed(), m.key.remoteJid)) return;
  insert([m.key.id, m.key.remoteJid || '', m.key.participant || m.key.remoteJid || '', m.pushName || '',
    m.key.fromMe ? 1 : 0, Number(m.messageTimestamp || 0), text.slice(0, 8000), quotedId(m)]);
}

// Persist before asynchronous hearing: a crash or memory failure must not lose the incoming message.
// The same signed row is enriched once heard; an unheard note is retried on demand by the responder.
const WHISPER = { bin: process.env.ARCHHUB_WA_WHISPER_BIN || '', model: process.env.ARCHHUB_WA_WHISPER_MODEL || '' };
db.exec('CREATE TABLE IF NOT EXISTS voice_jobs (id TEXT PRIMARY KEY, deadline INTEGER)');
const voiceQueue = [];
let voiceBusy = false;

function voiceLater(m) {
  db.prepare('INSERT OR IGNORE INTO voice_jobs (id, deadline) VALUES (?, 0)').run(m.key.id);
  store(m, '[voice note]');
  if (voiceQueue.length >= VOICE.maxQueue) {  // a flood of notes: the oldest waiting one stays unheard, kept as text
    warn('voice queue full: oldest note stored unheard');
    const oldest = voiceQueue.shift();
    store(oldest, '[voice note]');
    db.prepare('DELETE FROM voice_jobs WHERE id = ? AND deadline = 0').run(oldest.key.id);
  }
  voiceQueue.push(m);
  if (!voiceBusy) drainVoice();
}

async function drainVoice() {
  voiceBusy = true;
  while (voiceQueue.length) {
    db.exec('BEGIN IMMEDIATE');
    // Python's on-demand retry reserves the same slot in this owner store.
    if (db.prepare('SELECT 1 FROM voice_jobs WHERE deadline > ?').get(Date.now())) {
      db.exec('COMMIT');
      voiceBusy = false;
      setTimeout(() => { if (!voiceBusy) drainVoice(); }, PARAMS.outboxPollMs);
      return;
    }
    const m = voiceQueue.shift();
    // An on-demand reader can take a queued note before initial hearing starts.
    const claimed = db.prepare('UPDATE voice_jobs SET deadline = ? WHERE id = ? AND deadline = 0').run(Date.now() + VOICE.budgetMs + PARAMS.busyMs, m.key.id).changes;
    db.exec('COMMIT');
    if (!claimed) continue;
    let text = '[voice note]';
    try {
      const audio = content(m).audioMessage;
      // voice.mjs fetches (no redirects), decrypts and hears it itself, inside one budget.
      const said = await hear(audio, { bin: WHISPER.bin, model: WHISPER.model });
      if (said) text = '[voice] ' + said;
    } catch (error) { warn('voice note not transcribed:', error?.message || error); }
    try { store(m, text); }
    finally { db.prepare('DELETE FROM voice_jobs WHERE id = ?').run(m.key.id); }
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
      const own = [sock.user?.id, sock.user?.lid].filter(Boolean).map(bare);
      for (const jid of own) founderIds.add(jid);
      status('linked', { me: sock.user?.name || '', me_ids: [...founderIds], own_ids: own }); live = sock;
      if (closedAt && Date.now() / 1000 - closedAt >= PARAMS.gapMinS) openGaps(db, Date.now() / 1000, PARAMS);
      closedAt = 0;
      reconnectBackfill(backfill, backfillGaps);  // off: as 0b5c1c3, asks whose message never arrived (4e76ce4420f7)
      recoverChannel(db, MAC_KEY, channelNow(), Date.now() / 1000);  // B13: his ✅ under an earlier run's key, from WhatsApp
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

// One outbox action at a time, at human pace, and only for an authorized row (authorize.outboxDispatcher).
let live = null;
let busy = false;
const dispatch = outboxDispatcher(db, PARAMS, MAC_KEY);
setInterval(async () => {
  if (!live || busy) return;
  busy = true;
  try {
    await dispatch(live, { authorized, admitted: (chat) => admits(allowed(), chat), now: Date.now() / 1000 });
  } finally { busy = false; }
}, PARAMS.outboxPollMs);

status('starting');
connect().catch((error) => { status('failed', { error: String(error?.message || error).slice(0, 300) }); process.exit(1); });
