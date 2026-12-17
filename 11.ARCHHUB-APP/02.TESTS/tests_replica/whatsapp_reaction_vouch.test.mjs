import test from 'node:test';
import assert from 'node:assert/strict';
import { PassThrough } from 'node:stream';
import { DatabaseSync } from 'node:sqlite';
import { createHash } from 'node:crypto';
import { agentText, authorize, gapAnchors, messageWriter, openGapsPerChat, outboxDispatcher, queueBackfill, reactionsIn, reactionWriter,
  readKey, reactsOnApprovalNote, rowSig, sentSig } from '../../01.APP/bridges/whatsapp/authorize.mjs';

// B13: the bridge signs each decision row with an HMAC under the key the app hands over on stdin; the app verifies
// with whatsapp_approvals.verify_bridge_event over the same bytes. Made-up chats and numbers only.
const KEY = Buffer.from([...Array(32).keys()]);
const OTHER = Buffer.alloc(32, 7);
const G = '1203630@g.us';
// the signed layout: [id, chat, sender, fromMe, ts, text, target, emoji]
const reactionSig = (key, [id, chat, target, sender, fromMe, emoji, ts]) => rowSig(key, [id, chat, sender, fromMe, ts, null, target, emoji]);
const messageSig = (key, [id, chat, sender, fromMe, ts, text, quoted]) => rowSig(key, [id, chat, sender, fromMe, ts, text, quoted, null]);

function store() {
  const db = new DatabaseSync(':memory:');
  db.exec(`CREATE TABLE messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, chat TEXT, sender TEXT,
             name TEXT, from_me INTEGER, ts INTEGER, text TEXT, quoted TEXT, sig TEXT);
           CREATE TABLE reactions (id TEXT PRIMARY KEY, chat TEXT, target TEXT, sender TEXT, from_me INTEGER,
             emoji TEXT, ts INTEGER, sig TEXT)`);
  return db;
}

test('the bridge signs the same bytes as the app verifies (one vector, test_whatsapp_reaction_vouch.py)', () => {
  assert.equal(rowSig(KEY, ['r1', G, '100000000000001@lid', 0, 1700000000, null, 'note1', '✅']),
    '72b2faf494a05424d1f583106eaff7a02c66c58696e1773fc1fe3dfc21404b6d');
  assert.equal(rowSig(KEY, ['m1', G, '500000002@lid', 0, 1700000000, 'أيوة "x"\n', 'note1', null]),
    '64ac677d98a543cc7755d953d8dfebc8bf900097c2776c73a529304b831a4e78');
  assert.equal(rowSig(Buffer.alloc(0), ['r1']), null);  // no key, no signature
  // the 'sent:' row the real dispatcher signs (test_python_and_the_bridge_sign_the_same_sent_row)
  assert.equal(sentSig(KEY, { seq: 7, chat: G, text: '🤖 موافقة مطلوبة: Send' }, 'note1'),
    '1c94d02481a288f8c1a46495fde3296c938dba000781b5000f75f28f37f496bf');
});

test('the real dispatch signs what it sent with its own key, never with the quoted message', async () => {
  const db = store();
  db.exec(`CREATE TABLE outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT, text TEXT, state TEXT, message_id TEXT,
             error TEXT, created INTEGER, kind TEXT, ref TEXT, ref_from_me INTEGER, trigger TEXT, done INTEGER)`);
  db.prepare("INSERT INTO outbox (chat, text, state, created, kind, trigger) VALUES (?, 'note', 'approved', 1, 'text', 't')").run(G);
  db.prepare("INSERT INTO outbox (chat, text, state, created, kind, ref, trigger) VALUES (?, 'reply', 'approved', 1, 'text', 'm0', 't2')").run(G);
  const ids = ['note1', 'reply1'];
  const dispatch = outboxDispatcher(db, { historyPage: 50, historyPerHour: 20, historySpacingS: 30 }, KEY);
  for (let i = 0; i < 2; i++) {
    await dispatch({ sendMessage: async () => ({ key: { id: ids[i] } }) }, { authorized: () => true, admitted: () => true, now: 2 });
  }
  const rows = db.prepare('SELECT seq, chat, text, message_id, sig FROM outbox ORDER BY seq').all();
  for (const r of rows) assert.equal(r.sig, sentSig(KEY, r, r.message_id));
});

test('the key is the first stdin line; a missing or malformed line gives no key', async () => {
  const pipe = new PassThrough();
  const got = readKey(pipe);
  pipe.write(KEY.toString('hex').slice(0, 10));
  pipe.write(KEY.toString('hex').slice(10) + '\nnext');
  assert.deepEqual(await got, KEY);
  for (const sent of ['', 'zz\n', KEY.toString('hex')]) {   // EOF without a newline is no key either
    const p = new PassThrough();
    const k = readKey(p);
    p.end(sent);
    assert.equal((await k).length, sent === KEY.toString('hex') ? 32 : 0);
  }
});

test('a reaction delivered again by WhatsApp is re-signed under the new key; other rows are never touched', () => {
  const db = store();
  db.prepare('INSERT INTO reactions (id, chat, target, sender, from_me, emoji, ts) VALUES (?,?,?,?,?,?,?)')
    .run('forged1', G, 'note1', 'x@s.whatsapp.net', 1, '✅', 5);
  const fields = ['r1', G, 'note1', '971500000001@s.whatsapp.net', 1, '✅', 10];
  reactionWriter(db, OTHER)(fields);                         // the earlier spawn's key
  reactionWriter(db, KEY)(fields);                           // the same reaction to the next spawn
  reactionWriter(db, KEY)(['r2', ...fields.slice(1, 5), '❌', 11]);
  const sig = (id) => db.prepare('SELECT sig FROM reactions WHERE id = ?').get(id).sig;
  assert.equal(sig('r1'), reactionSig(KEY, fields));
  assert.equal(sig('r2'), reactionSig(KEY, ['r2', ...fields.slice(1, 5), '❌', 11]));
  assert.equal(sig('forged1'), null);
});

test('a held message is signed only when it equals what WhatsApp delivered, and keeps its text', () => {
  const db = store();
  const put = messageWriter(db, KEY);
  const row = ['m1', G, '500000002@lid', 'Owner', 0, 10, 'أيوة', 'note1'];
  put(row);
  assert.equal(db.prepare('SELECT sig FROM messages').get().sig, messageSig(KEY, ['m1', G, '500000002@lid', 0, 10, 'أيوة', 'note1']));
  db.prepare("INSERT INTO messages (id, chat, sender, name, from_me, ts, text, quoted) VALUES ('m2', ?, 'x', '', 0, 10, 'لأ', 'note1')").run(G);
  messageWriter(db, OTHER)(['m2', G, 'x', '', 0, 10, 'أيوة', 'note1']);  // different content: stays unsigned
  const m2 = db.prepare("SELECT text, sig FROM messages WHERE id = 'm2'").get();
  assert.deepEqual({ ...m2 }, { text: 'لأ', sig: null });
});

// ---- nothing lost while ArchHub is down (stubs of the protocol layer; never the live WhatsApp) ----
const HIS_LID = '100000000000001@lid';  // made up
const live = (id, ts) => ({ key: { remoteJid: G, id, fromMe: false, participant: HIS_LID }, messageTimestamp: ts,
  message: { reactionMessage: { key: { remoteJid: G, id: 'note1' }, text: '✅' } } });
const quote = (id, ts) => ({ key: { remoteJid: G, id, fromMe: false, participant: HIS_LID }, messageTimestamp: ts,
  message: { extendedTextMessage: { text: 'أيوة', contextInfo: { stanzaId: 'note1' } } } });
const note = (reactions) => ({ key: { remoteJid: G, id: 'note1', fromMe: true }, messageTimestamp: 100,
  message: { conversation: 'note' }, reactions });

// keep() for his channel as link.mjs runs it: decision reactions from any message, then the message itself.
function keep(db, key, list) {
  const put = reactionWriter(db, key);
  const msg = messageWriter(db, key);
  for (const m of list) {
    for (const f of reactionsIn(m, G)) put(f);
    const text = m.message?.extendedTextMessage?.text || m.message?.conversation;
    if (!m.message?.reactionMessage && text) {
      msg([m.key.id, G, m.key.participant || G, '', m.key.fromMe ? 1 : 0, Number(m.messageTimestamp),
        text, m.message?.extendedTextMessage?.contextInfo?.stanzaId || null]);
    }
  }
}

test('a reaction from history and the same reaction live are one row: one id on both paths', () => {
  assert.deepEqual(reactionsIn(live('r1', 200), G), [['r1', G, 'note1', HIS_LID, 0, '✅', 200]]);
  assert.deepEqual(reactionsIn(note([{ key: { remoteJid: G, id: 'r1', fromMe: false, participant: HIS_LID }, text: '✅',
    senderTimestampMs: 200999 }]), G), [['r1', G, 'note1', HIS_LID, 0, '✅', 200]]);
  assert.deepEqual(reactionsIn(live('r1', 200), 'other@g.us'), []);  // only his channel
  assert.deepEqual(reactionsIn({ ...live('r2', 1), message: { reactionMessage: { key: { id: 'note1' }, text: '👍' } } }, G), []);
});

test('what arrives while the bridge is stopped is kept once, by redelivery and by the gap backfill from history', async () => {
  const db = store();
  db.exec(`CREATE TABLE outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT, text TEXT, state TEXT, message_id TEXT,
             error TEXT, created INTEGER, kind TEXT, ref TEXT, ref_from_me INTEGER, trigger TEXT, done INTEGER)`);
  keep(db, OTHER, [note([])]);                     // held before the stop (earlier spawn)
  openGapsPerChat(db);                             // the next spawn opens the gap at the newest held message
  // 1) WhatsApp redelivers what came while it was down ('append'): kept under the new key
  const after = [quote('q1', 300), live('r1', 310)];
  for (const a of gapAnchors(db, after)) queueBackfill(db, { ...a, now: 400 });
  keep(db, KEY, after);
  // 2) the gap backfill asks WhatsApp's own history (never this store) and the page holds the same things again
  const page = [note([{ key: { remoteJid: G, id: 'r1', fromMe: false, participant: HIS_LID }, text: '✅', senderTimestampMs: 310000 }]),
    quote('q1', 300)];
  const asked = [];
  const dispatch = outboxDispatcher(db, { historyPage: 50, historyPerHour: 20, historySpacingS: 30 });
  await dispatch({ fetchMessageHistory: async (n, anchor, ts) => { asked.push(anchor.id); keep(db, KEY, page); } },
    { authorized: () => true, admitted: () => true, now: 400 });
  assert.deepEqual(asked, ['q1']);                 // paged back from the first message after the gap
  keep(db, KEY, page);                             // a second page with the same messages
  keep(db, KEY, after);                            // and a second redelivery
  const rows = (table) => db.prepare(`SELECT id, sig FROM ${table} WHERE id IN ('q1', 'r1')`).all().map((r) => ({ ...r }));
  assert.deepEqual(rows('reactions'), [{ id: 'r1', sig: reactionSig(KEY, ['r1', G, 'note1', HIS_LID, 0, '✅', 310]) }]);
  assert.deepEqual(rows('messages'), [{ id: 'q1', sig: messageSig(KEY, ['q1', G, HIS_LID, 0, 300, 'أيوة', 'note1']) }]);
});

test('the bridge never sends a reaction onto an approval note', () => {
  const db = store();
  db.exec(`CREATE TABLE outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT, text TEXT, state TEXT, message_id TEXT,
             trigger TEXT)`);
  db.prepare("INSERT INTO outbox (chat, text, state, message_id, trigger) VALUES (?, 'n', 'sent', 'note1', 'approval:a:d:s')").run(G);
  const main = new DatabaseSync(':memory:');
  main.exec('CREATE TABLE outbox (message_id TEXT, trigger TEXT)');
  main.prepare("INSERT INTO outbox VALUES ('note2', 'approval:b:d:s')").run();
  assert.equal(reactsOnApprovalNote({ kind: 'react', ref: 'note1' }, db, main), true);
  assert.equal(reactsOnApprovalNote({ kind: 'react', ref: 'note2' }, db, main), true);   // the main number's note
  assert.equal(reactsOnApprovalNote({ kind: 'react', ref: 'other' }, db, main), false);
  assert.equal(reactsOnApprovalNote({ kind: 'text', ref: 'note1' }, db, main), false);
});

// Codex effects review c5b633f161a4: once WhatsApp took a card's text, nothing after it (a signing failure, a throw)
// can free that card for a second delivery, and the sent row keeps its id; an unsigned row still decides nothing.
const cardStore = () => {
  const db = store();
  db.exec(`CREATE TABLE outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT, text TEXT, state TEXT, message_id TEXT,
             error TEXT, created INTEGER, kind TEXT, ref TEXT, ref_from_me INTEGER, trigger TEXT, done INTEGER)`);
  const text = 'the approved reply';
  const trigger = 'card2:c1:' + createHash('sha256').update('card-v2\n' + G + '\n' + agentText(text), 'utf8').digest('hex');
  const queueCard = () => db.prepare("INSERT INTO outbox (chat, text, state, created, kind, trigger) VALUES (?, ?, 'approved', 1, 'text', ?)")
    .run(G, text, trigger);
  const authorized = (row) => authorize({ db, channelDb: db, row, founderIds: new Set(), channel: G, now: 2,
    triggerWindowS: 60, cardWindowS: 60 });
  return { db, queueCard, authorized };
};

for (const kind of ['card2', 'approval', 'notice']) {
  for (const [created, expected] of [[3, false], [2, true], [-58, true], [-59, false], [Infinity, false]]) {
    test(`${kind} time window: created=${created}`, () => {
      const { db, queueCard } = cardStore();
      try {
        queueCard();
        const row = { ...db.prepare('SELECT * FROM outbox').get(), created };
        if (kind === 'approval') row.trigger = 'approval:fixture:' + createHash('sha256').update(row.text).digest('hex');
        if (kind === 'notice') row.trigger = 'notice:' + createHash('sha256').update(agentText(row.text)).digest('hex');
        assert.equal(authorize({ db, channelDb: db, row, founderIds: new Set(), channel: G, now: 2,
          triggerWindowS: 60, cardWindowS: 60, noticePerHour: 3, noticeDedupeS: 5 }), expected);
      } finally { db.close(); }
    });
  }
}

for (const source of ['ask', 'founder', 'reply']) {
  for (const [ts, expected] of [[3, false], [2, true], [-58, true], [-59, false]]) {
    test(`${source} trigger window: timestamp=${ts}`, () => {
      const { db, queueCard } = cardStore();
      try {
        db.exec('CREATE TABLE asks (id TEXT, chat TEXT, ts INTEGER)');
        queueCard();
        const row = { ...db.prepare('SELECT * FROM outbox').get(), trigger: 'time-fixture' };
        if (source === 'ask') db.prepare('INSERT INTO asks VALUES (?, ?, ?)').run(row.trigger, G, ts);
        if (source === 'founder') db.prepare('INSERT INTO messages (id, chat, sender, from_me, ts) VALUES (?, ?, ?, 1, ?)')
          .run(row.trigger, G, 'owner@s.whatsapp.net', ts);
        if (source === 'reply') {
          row.ref = row.trigger;
          db.prepare('INSERT INTO messages (id, chat, sender, from_me, ts, quoted) VALUES (?, ?, ?, 0, ?, ?)')
            .run(row.trigger, G, 'peer@s.whatsapp.net', ts, 'agent-original');
          db.prepare("INSERT INTO outbox (chat, text, state, message_id, kind, trigger) VALUES (?, 'previous', 'sent', 'agent-original', 'text', 'previous')")
            .run(G);
        }
        assert.equal(authorize({ db, channelDb: db, row, founderIds: new Set(), channel: G, now: 2,
          triggerWindowS: 60, cardWindowS: 60, followups: source === 'reply' }), expected);
      } finally { db.close(); }
    });
  }
}

test('a signing failure after the send keeps the row sent with its id, and the card is never used again', async () => {
  const { db, queueCard, authorized } = cardStore();
  queueCard();
  let sends = 0;
  const live = { sendMessage: async () => { sends += 1; return { key: { id: 'took' + sends } }; } };
  const badKey = { length: 32 };   // passes the length check, then createHmac throws: signing fails after the send
  const dispatch = outboxDispatcher(db, { historyPage: 50, historyPerHour: 20, historySpacingS: 30 }, badKey);
  await dispatch(live, { authorized, admitted: () => true, now: 2 });
  const first = db.prepare('SELECT * FROM outbox WHERE seq = 1').get();
  assert.equal(sends, 1);
  assert.equal(first.state, 'sent');
  assert.equal(first.message_id, 'took1');
  assert.equal(first.sig, null);                  // unsigned: it can never count as his decision (B13)
  assert.ok(first.sign_error);                    // the signing failure is kept apart
  queueCard();                                    // a second delivery with the same card
  await dispatch(live, { authorized, admitted: () => true, now: 2 });
  assert.equal(sends, 1);
  assert.equal(db.prepare('SELECT state FROM outbox WHERE seq = 2').get().state, 'refused');
});

test('a send that threw after its id was chosen still uses up the card', async () => {
  const { db, queueCard, authorized } = cardStore();
  queueCard();
  let sends = 0;
  const live = { sendMessage: async () => { sends += 1; throw new Error('socket closed'); } };
  const dispatch = outboxDispatcher(db, { historyPage: 50, historyPerHour: 20, historySpacingS: 30 }, KEY);
  await dispatch(live, { authorized, admitted: () => true, now: 2 });
  const first = db.prepare('SELECT state, message_id FROM outbox WHERE seq = 1').get();
  assert.equal(first.state, 'failed');
  assert.ok(first.message_id);                    // it may have landed: the attempt stays on the row
  queueCard();
  await dispatch(live, { authorized, admitted: () => true, now: 2 });
  assert.equal(sends, 1);
  assert.equal(db.prepare('SELECT state FROM outbox WHERE seq = 2').get().state, 'refused');
});
