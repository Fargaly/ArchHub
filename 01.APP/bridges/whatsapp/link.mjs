// ArchHub WhatsApp link: one linked device (like WhatsApp Desktop) on the user's PC.
// Adapted from Baileys' example (MIT, github.com/WhiskeySockets/Baileys): no store library;
// messages go to one ArchHub-owned SQLite file (node:sqlite, no native build). It acts only on
// 'approved' outbox rows (send, reply, react, mark read) that nodelang/whatsapp_link writes.
// Usage: node link.mjs <state-dir>   (state-dir holds auth/, link.sqlite3, status.json, qr.png)
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import QRCode from 'qrcode';
import makeWASocket, { Browsers, DisconnectReason, useMultiFileAuthState } from '@whiskeysockets/baileys';

// The link node's typed parameters (milliseconds).
const NODE = { id: 'whatsapp.link', params: { reconnectMs: 3000, outboxPollMs: 1500, historyPage: 50, busyMs: 10000 } };
const PARAMS = NODE.params;
const dir = process.argv[2];
if (!dir) { console.error('usage: node link.mjs <state-dir>'); process.exit(2); }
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
const quotedText = db.prepare('SELECT text FROM messages WHERE id = ?');
const oldestIn = db.prepare('SELECT id, from_me, ts FROM messages WHERE chat = ? AND ts > 0 ORDER BY ts LIMIT 1');
const claim = db.prepare("UPDATE outbox SET state = 'sending' WHERE seq = ? AND state = 'approved'");
const finish = db.prepare('UPDATE outbox SET state = ?, message_id = ?, error = ? WHERE seq = ?');
const insert = db.prepare('INSERT OR IGNORE INTO messages (id, chat, sender, name, from_me, ts, text) VALUES (?, ?, ?, ?, ?, ?, ?)');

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

function keep(list) {
  for (const m of list || []) {
    const text = textOf(m);
    if (!m?.key?.id || !text || m.key.remoteJid === 'status@broadcast') continue;
    insert.run(m.key.id, m.key.remoteJid || '', m.key.participant || m.key.remoteJid || '', m.pushName || '',
      m.key.fromMe ? 1 : 0, Number(m.messageTimestamp || 0), text.slice(0, 8000));
  }
}

async function connect() {
  const { state, saveCreds } = await useMultiFileAuthState(join(dir, 'auth'));
  // A desktop profile with syncFullHistory receives the whole chat archive at link time (Baileys docs).
  const sock = makeWASocket({ auth: state, browser: Browsers.windows('Desktop'), markOnlineOnConnect: false,
    syncFullHistory: true, logger: (await import('pino')).default({ level: 'silent' }) });
  sock.ev.on('creds.update', saveCreds);
  sock.ev.on('messages.upsert', ({ messages }) => keep(messages));
  sock.ev.on('messaging-history.set', ({ messages }) => keep(messages));
  sock.ev.on('connection.update', async ({ connection, lastDisconnect, qr }) => {
    if (qr) {
      await QRCode.toFile(join(dir, 'qr.png'), qr, { width: 420, margin: 2 });
      // WhatsApp rotates the code every ~20 s; the page reloads the image so one open window stays valid.
      writeFileSync(join(dir, 'qr.html'), PAGE);
      status('scan', { qr: join(dir, 'qr.html') });
    }
    if (connection === 'open') { status('linked', { me: sock.user?.name || '' }); live = sock; }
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
      // Ask the phone for the messages before the oldest one held; they arrive as messaging-history.set.
      const oldest = oldestIn.get(row.chat);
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
