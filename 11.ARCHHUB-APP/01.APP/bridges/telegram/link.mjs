// ArchHub Telegram link (D-075): one signed-in Telegram account through TDLib, Telegram's own client library
// (tdl + prebuilt-tdlib, both MIT; TDLib is Boost-licensed). Sign-in is a QR code shown inside ArchHub.
// Messages go to one ArchHub-owned SQLite file (node:sqlite); it sends only 'approved' outbox rows that
// nodelang/telegram_link writes, after its own check (authorize.mjs). Event-driven: TDLib updates in, and a
// watch on outbox.signal for rows out. Content never leaves this PC except as messages the user asked to send.
// Usage: node link.mjs <state-dir>   (state-dir holds td/, files/, link.sqlite3, status.json, qr.png)
import { mkdirSync, watch, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { authorize, backfill, nextRow } from './authorize.mjs';

// The link node's typed parameters (milliseconds, seconds where named S).
const NODE = { id: 'telegram.link', params: { busyMs: 10000, paceMs: 3000, sendBudgetMs: 60000, triggerWindowS: 1800, cardWindowS: 60 } };
const PARAMS = NODE.params;
const warn = (...parts) => process.stderr.write(parts.map(String).join(' ') + '\n');
console.log = console.info = console.warn = console.debug = console.error = () => {};  // no library output in bridge.log

// The key (DPAPI-held by the app) encrypts TDLib's database; the app id is ArchHub's own Telegram app.
const KEY = Buffer.from(process.env.ARCHHUB_TG_KEY || '', 'hex');
const API_ID = Number(process.env.ARCHHUB_TG_API_ID || 0);
const API_HASH = process.env.ARCHHUB_TG_API_HASH || '';
delete process.env.ARCHHUB_TG_KEY;
delete process.env.ARCHHUB_TG_API_HASH;
const dir = process.argv[2];
if (!dir) { warn('usage: node link.mjs <state-dir>'); process.exit(2); }
const status = (state, extra = {}) =>
  writeFileSync(join(dir, 'status.json'), JSON.stringify({ state, pid: process.pid, at: Date.now(), ...extra }));
mkdirSync(dir, { recursive: true });
if (!API_ID || !API_HASH) { status('failed', { error: "Telegram linking waits for ArchHub's Telegram app id" }); process.exit(2); }
if (KEY.length !== 32) { status('failed', { error: 'no database key: start the link from ArchHub' }); process.exit(2); }

const db = new DatabaseSync(join(dir, 'link.sqlite3'));
db.exec('PRAGMA journal_mode = WAL');
db.exec('PRAGMA busy_timeout = ' + PARAMS.busyMs);
db.exec(`CREATE TABLE IF NOT EXISTS messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, chat TEXT,
  sender TEXT, name TEXT, from_me INTEGER, ts INTEGER, text TEXT, quoted TEXT)`);
db.exec(`CREATE TABLE IF NOT EXISTS outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT, text TEXT, state TEXT,
  message_id TEXT, error TEXT, created INTEGER, kind TEXT, ref TEXT, trigger TEXT)`);
db.exec('CREATE TABLE IF NOT EXISTS names (id TEXT PRIMARY KEY, name TEXT)');
const nameOf = db.prepare('INSERT INTO names (id, name) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET name = excluded.name');
const nameFor = db.prepare('SELECT name FROM names WHERE id = ?');
const insert = db.prepare('INSERT OR IGNORE INTO messages (id, chat, sender, name, from_me, ts, text, quoted) VALUES (?, ?, ?, ?, ?, ?, ?, ?)');
const claim = db.prepare("UPDATE outbox SET state = 'sending' WHERE seq = ? AND state = 'approved'");
const finish = db.prepare('UPDATE outbox SET state = ?, message_id = ?, error = ? WHERE seq = ?');

const PAGE = `<!doctype html><meta charset="utf-8"><title>Sign in to Telegram · ArchHub</title>
<style>body{font:18px system-ui;background:#102021;color:#fff;display:grid;place-items:center;min-height:95vh;margin:0}
img{background:#fff;border-radius:12px;width:380px}p{max-width:40ch;text-align:center}</style>
<div><p>On your phone: Telegram &rarr; Settings &rarr; <b>Devices</b> &rarr; <b>Link Desktop Device</b>, then scan.</p>
<img id="q" src="qr.png" alt="QR code"></div>
<script>setInterval(()=>{document.getElementById('q').src='qr.png?'+Date.now()},3000)</script>`;

// Telegram message ids are unique per chat, so a stored id is "<chat>:<message>".
const idOf = (chat, message) => `${chat}:${message}`;
const KINDS = { messagePhoto: '[image]', messageVideo: '[video]', messageVoiceNote: '[voice note]', messageAudio: '[audio]',
  messageAnimation: '[animation]', messageSticker: '[sticker]', messageVideoNote: '[video note]' };
const textOf = (c) => {
  if (c?._ === 'messageText') return c.text?.text || '';
  const caption = c?.caption?.text ? ' ' + c.caption.text : '';
  if (c?._ === 'messageDocument') return '[document] ' + (c.document?.file_name || '') + caption;
  return KINDS[c?._] ? KINDS[c._] + caption : '';
};

function keep(m) {
  if (!m || m.sending_state) return;  // a send in progress is kept once Telegram confirms it
  const text = textOf(m.content);
  if (!text) return;
  const chat = String(m.chat_id);
  const sender = String(m.sender_id?.user_id ?? m.sender_id?.chat_id ?? '');
  const quoted = m.reply_to?._ === 'messageReplyToMessage' ? idOf(m.reply_to.chat_id || chat, m.reply_to.message_id) : null;
  // A forwarded message is someone else's words, even in his Saved Messages: never "from me".
  const mine = m.is_outgoing && !m.forward_info ? 1 : 0;
  insert.run(idOf(chat, m.id), chat, sender, nameFor.get(sender)?.name || '', mine, Number(m.date || 0), text.slice(0, 8000), quoted);
}

let meId = '';
let live = false;
let loggingOut = false;
const settled = new Map();  // temporary message id -> final message or error (updateMessageSend*)
const waiting = new Map();

const tdl = (await import('tdl')).default;
const prebuilt = (await import('prebuilt-tdlib')).default;
tdl.configure({ tdjson: prebuilt.getTdjson(), verbosityLevel: 0 });  // TDLib logs fatal errors only
const client = tdl.createClient({
  apiId: API_ID, apiHash: API_HASH, databaseDirectory: join(dir, 'td'), filesDirectory: join(dir, 'files'),
  databaseEncryptionKey: KEY.toString('base64'),  // TDLib 'bytes' fields travel as base64
  tdlibParameters: { use_message_database: true, use_secret_chats: false, system_language_code: 'en',
    application_version: '1.0', device_model: 'ArchHub', system_version: 'Windows' },
});
client.on('error', (error) => warn('telegram error:', error?.message || error));

// Messages sent while this link was down: fetched once on sign-in and after each reconnect (authorize.mjs backfill).
let wasDown = false;
let catching = false;
async function catchUp() {
  if (catching) return;
  catching = true;
  try { await backfill({ db, invoke: (q) => client.invoke(q), keep, now: Date.now() / 1000, warn }); }
  finally { catching = false; }
}

function sendSettled(oldId, result) {
  const done = waiting.get(oldId);
  if (done) { waiting.delete(oldId); done(result); } else settled.set(oldId, result);
}

client.on('update', async (u) => {
  switch (u._) {
    case 'updateAuthorizationState': {
      const a = u.authorization_state;
      if (a._ === 'authorizationStateWaitPhoneNumber') {
        await client.invoke({ _: 'requestQrCodeAuthentication', other_user_ids: [] })
          .catch((error) => status('failed', { error: String(error?.message || error).slice(0, 300) }));
      } else if (a._ === 'authorizationStateWaitOtherDeviceConfirmation') {
        // Telegram rotates the token; each new link replaces the code, and the page reloads it.
        const QRCode = (await import('qrcode')).default;
        await QRCode.toFile(join(dir, 'qr.png'), a.link, { width: 420, margin: 2 });
        writeFileSync(join(dir, 'qr.html'), PAGE);
        status('scan', { qr: join(dir, 'qr.html') });
      } else if (a._ === 'authorizationStateWaitPassword') {
        status('failed', { error: 'This Telegram account has a two-step password, which ArchHub cannot take yet' });
      } else if (a._ === 'authorizationStateReady') {
        const me = await client.invoke({ _: 'getMe' });
        meId = String(me.id);
        status('linked', { me: [me.first_name, me.last_name].filter(Boolean).join(' '), me_ids: [meId] });
        live = true;
        drain();
        catchUp();
      } else if (a._ === 'authorizationStateLoggingOut') {
        loggingOut = true; live = false;
        status('logged_out');
      } else if (a._ === 'authorizationStateClosed') {
        process.exit(loggingOut ? 0 : 1);
      }
      break;
    }
    case 'updateConnectionState': {
      const ready = u.state._ === 'connectionStateReady';
      if (meId) status(ready ? 'linked' : 'reconnecting', { me_ids: [meId] });
      if (ready && wasDown && meId) catchUp();
      wasDown = !ready;
      break;
    }
    case 'updateNewChat': nameOf.run(String(u.chat.id), String(u.chat.title || '').slice(0, 200)); break;
    case 'updateChatTitle': nameOf.run(String(u.chat_id), String(u.title || '').slice(0, 200)); break;
    case 'updateUser': nameOf.run(String(u.user.id), [u.user.first_name, u.user.last_name].filter(Boolean).join(' ').slice(0, 200)); break;
    case 'updateNewMessage': keep(u.message); break;
    case 'updateMessageSendSucceeded': keep(u.message); sendSettled(u.old_message_id, u.message); break;
    case 'updateMessageSendFailed': sendSettled(u.old_message_id, new Error(u.error?.message || 'Telegram refused the message')); break;
  }
});

// One outbox row at a time, at human pace, and only for a row this bridge authorizes.
let busy = false;
let last = 0;
async function drain() {
  if (!live || busy) return;
  busy = true;
  try {
    for (let row = nextRow(db); row && live; row = nextRow(db)) {
      if (claim.run(row.seq).changes !== 1) continue;
      if (!authorize({ db, row, meId, now: Date.now() / 1000, triggerWindowS: PARAMS.triggerWindowS, cardWindowS: PARAMS.cardWindowS })) {
        finish.run('refused', null, 'not asked for by the user', row.seq);
        continue;
      }
      await new Promise((resolve) => setTimeout(resolve, Math.max(0, last + PARAMS.paceMs - Date.now())));
      try {
        const temp = await client.invoke({ _: 'sendMessage', chat_id: Number(row.chat),
          reply_to: row.ref ? { _: 'inputMessageReplyToMessage', message_id: Number(String(row.ref).split(':').pop()) } : null,
          input_message_content: { _: 'inputMessageText', text: { _: 'formattedText', text: String(row.text) },
            link_preview_options: { _: 'linkPreviewOptions', is_disabled: true } } });  // never fetch a URL
        const result = settled.get(temp.id) ?? await new Promise((resolve) => {
          waiting.set(temp.id, resolve);
          setTimeout(() => sendSettled(temp.id, new Error('Telegram has not confirmed yet')), PARAMS.sendBudgetMs);
        });
        settled.delete(temp.id);
        if (result instanceof Error) throw result;
        finish.run('sent', idOf(row.chat, result.id), null, row.seq);
      } catch (error) {
        finish.run('failed', null, String(error?.message || error).slice(0, 300), row.seq);
      }
      last = Date.now();
    }
  } finally { busy = false; }
}

// nodelang/telegram_link.send writes outbox.signal after each row: the only trigger to look at the outbox.
watch(dir, (_event, name) => { if (name === 'outbox.signal') drain(); });
status('starting');
