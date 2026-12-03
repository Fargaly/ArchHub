// ArchHub WhatsApp link: one linked device (like WhatsApp Desktop) on the user's PC.
// Adapted from Baileys' example (MIT, github.com/WhiskeySockets/Baileys): no store library;
// messages go to one ArchHub-owned SQLite file (node:sqlite, no native build). It acts only on
// 'approved' outbox rows (send, reply, react, mark read) that nodelang/whatsapp_link writes.
// Usage: node link.mjs <state-dir>   (state-dir holds auth/, link.sqlite3, status.json, qr.png)
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import QRCode from 'qrcode';
import makeWASocket, { ALL_WA_PATCH_NAMES, Browsers, DisconnectReason, useMultiFileAuthState } from '@whiskeysockets/baileys';

// The link node's typed parameters (milliseconds).
const NODE = { id: 'whatsapp.link', params: { reconnectMs: 3000, outboxPollMs: 1500, historyPage: 50, busyMs: 10000, askEmoji: '🤖' } };
const PARAMS = NODE.params;
// libsignal prints session records (key bytes) through console.*; nothing of that may reach bridge.log.
const warn = (...parts) => process.stderr.write(parts.map(String).join(' ') + '\n');
console.log = console.info = console.warn = console.debug = console.error = () => {};
const dir = process.argv[2];
if (!dir) { warn('usage: node link.mjs <state-dir>'); process.exit(2); }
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
for (const column of ['kind TEXT', 'ref TEXT', 'ref_from_me INTEGER']) {
  if (!present.has(column.split(' ')[0])) db.exec('ALTER TABLE outbox ADD COLUMN ' + column);
}
const nextApproved = db.prepare(
  "SELECT seq, chat, text, kind, ref, ref_from_me FROM outbox WHERE state = 'approved' ORDER BY seq LIMIT 1");
db.exec('CREATE TABLE IF NOT EXISTS names (jid TEXT PRIMARY KEY, name TEXT)');
const nameOf = db.prepare('INSERT INTO names (jid, name) VALUES (?, ?) ON CONFLICT(jid) DO UPDATE SET name = excluded.name');
function keepNames(list, field) {
  for (const item of list || []) {
    const name = item?.[field] || item?.name || item?.notify || item?.verifiedName;
    // A contact can be addressed by phone JID or by its LID; chats use either, so both get the name.
    for (const jid of [item?.id, item?.lid, item?.phoneNumber]) if (jid && name) nameOf.run(jid, String(name).slice(0, 200));
  }
}
const quotedText = db.prepare('SELECT text FROM messages WHERE id = ?');
const oldestIn = db.prepare('SELECT id, from_me, ts FROM messages WHERE chat = ? AND ts > 0 ORDER BY ts LIMIT 1');
const claim = db.prepare("UPDATE outbox SET state = 'sending' WHERE seq = ? AND state = 'approved'");
const finish = db.prepare('UPDATE outbox SET state = ?, message_id = ?, error = ? WHERE seq = ?');
// quoted: the message this one replies to (so "from this message on" can be read exactly).
if (!new Set(db.prepare('PRAGMA table_info(messages)').all().map((r) => r.name)).has('quoted')) {
  db.exec('ALTER TABLE messages ADD COLUMN quoted TEXT');
}
const insert = db.prepare('INSERT OR IGNORE INTO messages (id, chat, sender, name, from_me, ts, text, quoted) VALUES (?, ?, ?, ?, ?, ?, ?, ?)');
db.exec(`CREATE TABLE IF NOT EXISTS asks (id TEXT PRIMARY KEY, chat TEXT, target TEXT, ts INTEGER,
  state TEXT DEFAULT 'open')`);
const askFor = db.prepare('INSERT OR IGNORE INTO asks (id, chat, target, ts) VALUES (?, ?, ?, ?)');
function quotedId(m) {
  const c = m?.message || {};
  const inner = c.ephemeralMessage?.message || c;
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
  const c = m?.message || {};
  const inner = c.ephemeralMessage?.message || c.viewOnceMessage?.message || c;
  return inner.conversation || inner.extendedTextMessage?.text || inner.imageMessage?.caption
    || inner.videoMessage?.caption || inner.documentMessage?.caption
    || (inner.documentMessage ? '[document] ' + (inner.documentMessage.fileName || '') : '')
    || (inner.imageMessage ? '[image]' : '') || (inner.audioMessage ? '[voice note]' : '')
    || (inner.videoMessage ? '[video]' : '') || '';
}

// The user's chosen chats (allow.json from nodelang/whatsapp_link.keep_only); none = every chat.
function allowed() {
  try { return new Set(JSON.parse(readFileSync(join(dir, 'allow.json'), 'utf8')).chats || []); }
  catch (error) { if (error?.code !== 'ENOENT') warn('allow.json unreadable:', error.message); return new Set(); }
}

function keep(list) {
  const only = allowed();
  for (const m of list || []) {
    const reaction = m?.message?.reactionMessage;
    if (reaction) {
      // The user's own 🤖 reaction on any message asks ArchHub to answer that message in its chat.
      if (m.key?.fromMe && reaction.text === NODE.params.askEmoji && reaction.key?.id) {
        askFor.run(m.key.id, reaction.key.remoteJid || m.key.remoteJid, reaction.key.id, Number(m.messageTimestamp || 0));
      }
      continue;
    }
    const text = textOf(m);
    if (!m?.key?.id || !text || m.key.remoteJid === 'status@broadcast') continue;
    if (only.size && !only.has(m.key.remoteJid)) continue;
    insert.run(m.key.id, m.key.remoteJid || '', m.key.participant || m.key.remoteJid || '', m.pushName || '',
      m.key.fromMe ? 1 : 0, Number(m.messageTimestamp || 0), text.slice(0, 8000), quotedId(m));
  }
}

async function connect() {
  const { state, saveCreds } = await useMultiFileAuthState(join(dir, 'auth'));
  // A desktop profile with syncFullHistory receives the whole chat archive at link time (Baileys docs).
  const sock = makeWASocket({ auth: state, browser: Browsers.windows('Desktop'), markOnlineOnConnect: false,
    syncFullHistory: true, logger: (await import('pino')).default({ level: 'silent' }) });
  sock.ev.on('creds.update', saveCreds);
  sock.ev.on('messages.upsert', ({ messages }) => keep(messages));
  sock.ev.on('messaging-history.set', ({ messages, chats, contacts }) => {
    keep(messages); keepNames(chats, 'name'); keepNames(contacts, 'name');
  });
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
      status('linked', { me: sock.user?.name || '' }); live = sock;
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
      setTimeout(connect, PARAMS.reconnectMs);
    }
  });
}

// One outbox action at a time, at human pace. Only nodelang/whatsapp_link writes 'approved' rows:
// on the user's own instruction (whatsapp.send / react / read) or their Approve on a card.
let live = null;
let busy = false;
setInterval(async () => {
  if (!live || busy) return;
  const row = nextApproved.get();
  if (!row || claim.run(row.seq).changes !== 1) return;
  busy = true;
  try {
    const key = row.ref ? { remoteJid: row.chat, id: row.ref, fromMe: !!row.ref_from_me } : null;
    if (row.kind === 'history') {
      // Ask the phone for the messages before an anchor (given, else the oldest held); they arrive as
      // messaging-history.set. A given anchor (ref, text = its unix time) reaches a chat with nothing held.
      const oldest = row.ref ? { id: row.ref, from_me: row.ref_from_me, ts: Number(row.text) } : oldestIn.get(row.chat);
      if (!oldest) { finish.run('failed', null, 'no message in this chat to page back from', row.seq); return; }
      await live.fetchMessageHistory(NODE.params.historyPage,
        { remoteJid: row.chat, id: oldest.id, fromMe: !!oldest.from_me }, oldest.ts);
      finish.run('sent', oldest.id, null, row.seq);
    } else if (row.kind === 'read') {
      await live.readMessages([key]);
      finish.run('sent', row.ref, null, row.seq);
    } else {
      const quoted = row.kind !== 'react' && key
        ? { quoted: { key, message: { conversation: quotedText.get(row.ref)?.text || '' } } } : {};
      const content = row.kind === 'react' ? { react: { text: row.text, key } } : { text: row.text };
      const sent = await live.sendMessage(row.chat, content, quoted);
      finish.run('sent', sent?.key?.id || '', null, row.seq);
    }
  } catch (error) {
    finish.run('failed', null, String(error?.message || error).slice(0, 300), row.seq);
  } finally { busy = false; }
}, PARAMS.outboxPollMs);

status('starting');
connect().catch((error) => { status('failed', { error: String(error?.message || error).slice(0, 300) }); process.exit(1); });
