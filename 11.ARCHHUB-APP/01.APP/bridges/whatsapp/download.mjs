// LOCK 5 (D-073): fetch ONE kept WhatsApp attachment on demand, for an agent that asked (whatsapp_download_media).
// It opens no WhatsApp connection (never a second session on the live account): it reads the descriptor link.mjs
// kept in link.sqlite3 and takes the file from WhatsApp's own media host through voice.mjs (no redirect, size cap,
// MAC check), then checks the decrypted bytes against the sender's SHA-256. One JSON line on stdout.
//   node download.mjs <link.sqlite3> <message id> <output folder>
import { DatabaseSync } from 'node:sqlite';
import { createHash } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { decryptMedia, fetchMedia, mediaUrl } from './voice.mjs';
import { MEDIA } from './media.mjs';

// The whatsapp.media node's parameters already carry the size cap and the one time budget of an item (D-073).
export const MAX_BYTES = MEDIA.maxVideoBytes;
const KEYS = { document: 'WhatsApp Document Keys', image: 'WhatsApp Image Keys', video: 'WhatsApp Video Keys', audio: 'WhatsApp Audio Keys' };
const EXTENSION = { document: '.bin', image: '.jpg', video: '.mp4', audio: '.ogg' };

// A name from the sender: its last path part only, no control characters, never empty.
export const safeName = (name, kind) => {
  const base = String(name || '').split(/[\\/]/).pop().replace(/[\x00-\x1f<>:"|?*]/g, '_').replace(/^\.+/, '').slice(0, 120);
  return base || 'attachment' + (EXTENSION[kind] || '.bin');
};

export async function download(dbPath, id, outDir, { fetchImpl = fetch, limit = MAX_BYTES } = {}) {
  const db = new DatabaseSync(dbPath, { readOnly: true });
  try {
    const row = db.prepare('SELECT * FROM media_items WHERE id = ?').get(String(id));
    if (!row) return { ok: false, reason: 'no attachment kept for this message (older than this feature, or not media)' };
    const folder = join(outDir, String(id).replace(/[^A-Za-z0-9_:-]/g, '').replace(/:/g, '_').slice(0, 64) || 'item');
    if (row.kind === 'preview') {
      mkdirSync(folder, { recursive: true });
      const path = join(folder, 'preview.jpg');
      writeFileSync(path, Buffer.from(row.thumb, 'base64'));
      return { ok: true, kind: row.kind, path, bytes: Buffer.from(row.thumb, 'base64').length, verified: false };
    }
    const info = KEYS[row.kind];
    const url = mediaUrl({ url: row.url, directPath: row.direct_path });
    if (!info || !url) return { ok: false, reason: 'the attachment is not on a WhatsApp media host' };
    if (row.file_length > limit) return { ok: false, reason: `the attachment is larger than ${limit >> 20} MB` };
    const control = new AbortController();
    const timer = setTimeout(() => control.abort(new Error('download ran out of time')), MEDIA.budgetMs);
    try {
      const file = await fetchMedia(url, { signal: control.signal, maxBytes: limit + 10, fetchImpl });
      const bytes = decryptMedia(file, row.media_key, info);
      const digest = createHash('sha256').update(bytes).digest('base64');
      if (row.file_sha256 && digest !== row.file_sha256) return { ok: false, reason: 'the downloaded file does not match the sender\'s checksum' };
      mkdirSync(folder, { recursive: true });
      const path = join(folder, safeName(row.file_name, row.kind));
      writeFileSync(path, bytes);
      return { ok: true, kind: row.kind, path, bytes: bytes.length, mimetype: row.mimetype, verified: Boolean(row.file_sha256) };
    } finally {
      clearTimeout(timer);
    }
  } catch (error) {
    return { ok: false, reason: String(error?.message || error).slice(0, 200) };
  } finally {
    db.close();
  }
}

if (process.argv[1] && import.meta.url.endsWith(process.argv[1].replace(/\\/g, '/').split('/').pop())) {
  const [dbPath, id, outDir] = process.argv.slice(2);
  download(dbPath, id, outDir).then((answer) => process.stdout.write(JSON.stringify(answer) + '\n'));
}
