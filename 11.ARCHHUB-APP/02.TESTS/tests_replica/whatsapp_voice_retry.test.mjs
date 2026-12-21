import test from 'node:test';
import { setImmediate } from 'node:timers';
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { messageWriter } from '../../01.APP/bridges/whatsapp/authorize.mjs';
import * as authorization from '../../01.APP/bridges/whatsapp/authorize.mjs';
import { SourceTextModule, SyntheticModule, createContext } from 'node:vm';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

test('a stored unheard voice can be enriched without losing its original identity', () => {
  const db = new DatabaseSync(':memory:');
  try {
    db.exec(`CREATE TABLE messages (seq INTEGER PRIMARY KEY, id TEXT UNIQUE, chat TEXT, sender TEXT,
      name TEXT, from_me INTEGER, ts INTEGER, text TEXT, quoted TEXT, sig TEXT)`);
    const put = messageWriter(db, Buffer.alloc(32, 1));
    const row = ['synthetic-id', 'synthetic@lid', 'synthetic@lid', '', 0, 1, '[voice note]', null];
    put(row);
    const before = db.prepare('SELECT * FROM messages').get();
    assert.equal(before.text, '[voice note]');
    put([...row.slice(0, 6), '[voice] synthetic transcript', null]);
    const after = db.prepare('SELECT * FROM messages').get();
    assert.equal(after.text, '[voice] synthetic transcript');
    assert.equal(after.seq, before.seq);
    assert.notEqual(after.sig, before.sig);
    put(row); // a redelivery cannot erase the transcript
    assert.equal(db.prepare('SELECT text FROM messages').get().text, after.text);
    put(['synthetic-id', 'different@lid', ...row.slice(2, 6), '[voice] changed', null]);
    assert.equal(db.prepare('SELECT chat FROM messages').get().chat, row[1]);
  } finally { db.close(); }
});

test('the real bridge stores a voice from a new chat before hearing settles', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'voicefix-'));
  const handlers = new Map(), databases = [];
  let release;
  const hearing = new Promise(resolve => { release = resolve; });
  const socket = { ev: { on: (event, fn) => handlers.set(event, fn) } };
  const context = createContext({ Buffer, URL, console: { ...console },
    setInterval() {}, setTimeout, clearTimeout,
    process: { env: { ARCHHUB_WA_KEY: '01'.repeat(32), ARCHHUB_WA_WHISPER_BIN: 'synthetic',
      ARCHHUB_WA_WHISPER_MODEL: 'synthetic' }, argv: ['node', 'link.mjs', dir],
      stdin: { once() {}, resume() {} }, stderr: { write() {} }, exit(code) { throw Error('exit ' + code); } } });
  const fakeBaileys = { default: () => socket, ALL_WA_PATCH_NAMES: [], Browsers: { windows: () => [] },
    BufferJSON: {}, DisconnectReason: {}, fetchLatestWaWebVersion: async () => ({}),
    initAuthCreds: () => ({}), normalizeMessageContent: x => x, proto: { WebMessageInfo: { StubType: {} } } };
  const mock = exports => new SyntheticModule(Object.keys(exports), function () {
    for (const [key, value] of Object.entries(exports)) this.setExport(key, value);
  }, { context });
  const module = new SourceTextModule(readFileSync(new URL('../../01.APP/bridges/whatsapp/link.mjs', import.meta.url), 'utf8'), {
    context, importModuleDynamically: async spec => {
      const m = mock(spec === 'pino' ? { default: () => ({}) } : {});
      await m.link(() => {}); await m.evaluate(); return m;
    } });
  try {
    await module.link(async spec => {
      if (spec === './authorize.mjs') return mock({ ...authorization, readKey: async () => Buffer.alloc(32, 1) });
      if (spec === './voice.mjs') return mock({ VOICE: { maxQueue: 20, budgetMs: 300000 }, hear: () => hearing });
      if (spec === './media.mjs') return mock({ MEDIA: { maxQueue: 20 }, see() {}, videoLink() {} });
      if (spec === '@whiskeysockets/baileys') return mock(fakeBaileys);
      if (spec === 'qrcode') return mock({ default: {} });
      if (spec === 'node:sqlite') return mock({ DatabaseSync: class extends DatabaseSync {
        constructor(...args) { super(...args); databases.push(this); }
      } });
      return mock(await import(spec));
    });
    await module.evaluate();
    for (let n = 0; n < 20 && !handlers.has('messages.upsert'); n++) await new Promise(setImmediate);
    assert.ok(handlers.has('messages.upsert'));
    handlers.get('messages.upsert')({ type: 'notify', messages: [{ key: {
      id: 'synthetic-incoming', remoteJid: 'new-chat@lid', fromMe: false }, messageTimestamp: 1,
      message: { audioMessage: { mimetype: 'audio/ogg', mediaKey: Buffer.alloc(32), url: 'https://mmg.whatsapp.net/synthetic' } } }] });
    const db = databases[0];
    assert.equal(db.prepare('SELECT text FROM messages WHERE id=?').get('synthetic-incoming')?.text, '[voice note]');
    assert.equal(db.prepare('SELECT kind FROM media_items WHERE id=?').get('synthetic-incoming')?.kind, 'audio');
    release('synthetic heard words');
    await new Promise(setImmediate);
    assert.equal(db.prepare('SELECT text FROM messages WHERE id=?').get('synthetic-incoming')?.text, '[voice] synthetic heard words');
  } finally {
    release(''); await new Promise(setImmediate);
    for (const db of databases) db.close();
    rmSync(dir, { recursive: true, force: true });
  }
});
