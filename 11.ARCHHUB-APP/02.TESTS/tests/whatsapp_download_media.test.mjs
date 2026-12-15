// LOCK 5: download.mjs fetches one kept attachment on demand: decrypts it, checks the sender's SHA-256, keeps the
// name inside the output folder, and refuses a host that is not WhatsApp's media host. No WhatsApp connection.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createCipheriv, createHash, createHmac, hkdfSync, randomBytes } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import { mkdtempSync, readFileSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const here = resolve(import.meta.dirname, '..', '..', '01.APP', 'bridges', 'whatsapp');
const { download, safeName } = await import(pathToFileURL(join(here, 'download.mjs')).href);

function encrypt(plain, mediaKey, info) {
  const expanded = Buffer.from(hkdfSync('sha256', mediaKey, Buffer.alloc(0), info, 112));
  const iv = expanded.subarray(0, 16), cipher = createCipheriv('aes-256-cbc', expanded.subarray(16, 48), iv);
  const data = Buffer.concat([cipher.update(plain), cipher.final()]);
  const tag = createHmac('sha256', expanded.subarray(48, 80)).update(iv).update(data).digest().subarray(0, 10);
  return Buffer.concat([data, tag]);
}

function fixture({ name = 'revit_probe.txt', host = 'mmg.whatsapp.net', sha } = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'wa-dl-'));
  const key = randomBytes(32), plain = Buffer.from('probe=ok\nkey=abc123\n');
  const db = new DatabaseSync(join(dir, 'link.sqlite3'));
  db.exec(`CREATE TABLE media_items (id TEXT PRIMARY KEY, chat TEXT, kind TEXT, mimetype TEXT, file_name TEXT,
    file_length INTEGER, url TEXT, direct_path TEXT, media_key TEXT, file_sha256 TEXT, thumb TEXT, ts INTEGER)`);
  db.prepare('INSERT INTO media_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?)').run('M1', 'c@g.us', 'document', 'text/plain', name,
    plain.length, `https://${host}/v/t62/probe.enc`, '', key.toString('base64'),
    sha ?? createHash('sha256').update(plain).digest('base64'), '', 1);
  db.prepare('INSERT INTO media_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?)').run('M2:preview', 'c@g.us', 'preview', 'image/jpeg', '', 3,
    '', '', '', '', Buffer.from([1, 2, 3]).toString('base64'), 1);
  db.close();
  const body = encrypt(plain, key, 'WhatsApp Document Keys');
  const fetchImpl = async () => new Response(body, { status: 200, headers: { 'content-length': String(body.length) } });
  return { dir, plain, fetchImpl };
}

test('a kept document is fetched, decrypted, verified and saved under the output folder', async () => {
  const { dir, plain, fetchImpl } = fixture();
  const answer = await download(join(dir, 'link.sqlite3'), 'M1', join(dir, 'out'), { fetchImpl });
  assert.equal(answer.ok, true);
  assert.equal(answer.verified, true);
  assert.deepEqual(readFileSync(answer.path), plain);
  assert.ok(resolve(answer.path).startsWith(resolve(dir, 'out')));
});

test('a checksum that differs from the sender\'s is refused and nothing is saved', async () => {
  const { dir, fetchImpl } = fixture({ sha: Buffer.alloc(32).toString('base64') });
  const answer = await download(join(dir, 'link.sqlite3'), 'M1', join(dir, 'out'), { fetchImpl });
  assert.equal(answer.ok, false);
  assert.equal(existsSync(join(dir, 'out')), false);
});

test('a url that is not on WhatsApp\'s media host is never fetched', async () => {
  const { dir } = fixture({ host: 'evil.example.com' });
  let called = false;
  const answer = await download(join(dir, 'link.sqlite3'), 'M1', join(dir, 'out'), { fetchImpl: async () => { called = true; } });
  assert.equal(answer.ok, false);
  assert.equal(called, false);
});

test('an unknown message id answers plainly, and a link preview picture is written without any fetch', async () => {
  const { dir } = fixture();
  assert.equal((await download(join(dir, 'link.sqlite3'), 'nope', join(dir, 'out'))).ok, false);
  const preview = await download(join(dir, 'link.sqlite3'), 'M2:preview', join(dir, 'out'));
  assert.equal(preview.ok, true);
  assert.deepEqual([...readFileSync(preview.path)], [1, 2, 3]);
});

test('a sender-chosen file name cannot leave the folder', () => {
  assert.equal(safeName('..\\..\\Windows\\evil.dll', 'document'), 'evil.dll');
  assert.equal(safeName('../../x/y.txt', 'document'), 'y.txt');
  assert.equal(safeName('', 'document'), 'attachment.bin');
  assert.equal(safeName('..', 'image'), 'attachment.jpg');
});
