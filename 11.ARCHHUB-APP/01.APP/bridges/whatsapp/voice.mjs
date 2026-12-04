// A voice note heard on this PC (D-071): WhatsApp's Ogg/Opus decoded in WASM (ogg-opus-decoder, MIT),
// 16 kHz mono WAV, then whisper.cpp from the app's own runtime (nodelang/daily_work_nodes). The audio is
// written only to a private temporary folder and removed at once; only the transcript is kept.
// Bounded (release review of b548a2de): media only from WhatsApp's own media hosts, a size and length cap,
// and one time budget over download, decode and transcription together.
import { execFile } from 'node:child_process';
import { createDecipheriv, createHmac, hkdfSync, timingSafeEqual } from 'node:crypto';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { cpus, tmpdir } from 'node:os';
import { join } from 'node:path';
import { Worker } from 'node:worker_threads';

// The voice node's typed parameters: bytes, seconds, notes waiting, and one budget (ms) for the whole hearing.
const NODE = { id: 'whatsapp.voice', params: { maxBytes: 16 << 20, maxSeconds: 300, maxQueue: 20, budgetMs: 300000 } };
export const VOICE = NODE.params;
// Baileys' DEF_MEDIA_HOST and its fallback (WABinary constants): the only hosts a voice note is fetched from.
export const MEDIA_HOSTS = new Set(['mmg.whatsapp.net', 'mmg-fallback.whatsapp.net']);

// The exact URL Baileys' downloadContentFromMessage would fetch, or null when it is not on a WhatsApp media
// host over plain https (a sender sets url and directPath; neither may point anywhere else).
export function mediaUrl({ url, directPath } = {}) {
  let host = url && URL.canParse(url) ? new URL(url).host : undefined;
  if (host === 'a.whatsapp.net') host = undefined;  // Baileys' placeholder host: directPath goes to the default
  const target = String((directPath ? `https://${host || 'mmg.whatsapp.net'}${directPath}` : url) || '');
  if (!URL.canParse(target)) return null;
  const parsed = new URL(target);
  const clean = parsed.protocol === 'https:' && !parsed.username && !parsed.password && !parsed.port
    && parsed.host === parsed.hostname && MEDIA_HOSTS.has(parsed.hostname);
  return clean ? parsed.href : null;
}

const count = (value) => Number(String(value ?? 0));  // protobuf Long or number

// Settles with the promise, or rejects the moment the signal aborts (a hung step can never outlive the budget).
function guard(promise, signal) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) { reject(signal.reason); return; }
    const stop = () => reject(signal.reason);
    signal.addEventListener('abort', stop, { once: true });
    Promise.resolve(promise).then(resolve, reject).finally(() => signal.removeEventListener('abort', stop));
  });
}

// The media fetch is ours, not Baileys' (its getHttpStream follows redirects and takes no signal): no redirect
// is followed, the answering URL is re-checked, the body is capped, and on any stop the body is cancelled.
export async function fetchMedia(url, { signal, maxBytes, fetchImpl = fetch }) {
  const response = await guard(fetchImpl(url, { redirect: 'error', signal, headers: { Origin: 'https://web.whatsapp.com' } }), signal);
  const reader = response.body?.getReader();
  const cancel = (why) => reader?.cancel(why).then(undefined,
    (error) => process.stderr.write('voice download not cancelled: ' + (error?.message || error) + '\n'));
  const refuse = (why) => { cancel(why); throw new Error(why); };
  if (!reader || !response.ok || response.redirected || mediaUrl({ url: response.url || url }) === null) {
    refuse('voice note media did not come from a WhatsApp media host');
  }
  if (count(response.headers.get('content-length')) > maxBytes) refuse('voice note is larger than the limit');
  const parts = [];
  let held = 0;
  for (;;) {
    const step = await guard(reader.read(), signal).catch((error) => { cancel(String(error?.message || error)); throw error; });
    if (step.done) break;
    held += step.value.length;
    if (held > maxBytes) refuse('voice note is larger than the limit');
    parts.push(step.value);
  }
  return Buffer.concat(parts);
}

// WhatsApp media encryption (the scheme Baileys' getMediaKeys and downloadEncryptedContent implement):
// HKDF-SHA256 of the message's mediaKey into iv, cipher key and MAC key; the file is AES-256-CBC data plus a
// 10-byte HMAC-SHA256 tag over iv and data. The tag is checked before anything is decrypted.
export function decryptMedia(file, mediaKey, info = 'WhatsApp Audio Keys') {
  const key = typeof mediaKey === 'string' ? Buffer.from(mediaKey, 'base64') : Buffer.from(mediaKey || []);
  if (!key.length || file.length <= 10) throw new Error('voice note has no media key or no data');
  const expanded = Buffer.from(hkdfSync('sha256', key, Buffer.alloc(0), info, 112));
  const iv = expanded.subarray(0, 16), cipherKey = expanded.subarray(16, 48), macKey = expanded.subarray(48, 80);
  const data = file.subarray(0, file.length - 10), tag = file.subarray(file.length - 10);
  const expected = createHmac('sha256', macKey).update(iv).update(data).digest().subarray(0, 10);
  if (!timingSafeEqual(expected, tag)) throw new Error('voice note failed its integrity check');
  const decipher = createDecipheriv('aes-256-cbc', cipherKey, iv);
  return Buffer.concat([decipher.update(data), decipher.final()]);
}

export function wav16k(channelData, sampleRate) {
  const src = channelData[0], step = sampleRate / 16000, n = Math.floor(src.length / step);
  const out = Buffer.alloc(44 + n * 2);
  out.write('RIFF', 0); out.writeUInt32LE(36 + n * 2, 4); out.write('WAVEfmt ', 8); out.writeUInt32LE(16, 16);
  out.writeUInt16LE(1, 20); out.writeUInt16LE(1, 22); out.writeUInt32LE(16000, 24); out.writeUInt32LE(32000, 28);
  out.writeUInt16LE(2, 32); out.writeUInt16LE(16, 34); out.write('data', 36); out.writeUInt32LE(n * 2, 40);
  for (let i = 0; i < n; i++) {  // average each window: a plain low-pass before dropping samples
    const a = Math.floor(i * step), b = Math.max(a + 1, Math.floor((i + 1) * step));
    let sum = 0;
    for (let j = a; j < b; j++) sum += src[j] || 0;
    out.writeInt16LE(Math.max(-32768, Math.min(32767, Math.round((sum / (b - a)) * 32767))), 44 + i * 2);
  }
  return out;
}

// Decoded in 64 KB pieces, so a short file that expands to hours of audio stops at maxSeconds, not in memory.
// Runs inside the voice-decode.mjs worker, never on the bridge's own thread (see prepareInWorker).
export async function decodeOgg(bytes, { maxSeconds = VOICE.maxSeconds, Decoder } = {}) {
  const Make = Decoder || (await import('ogg-opus-decoder')).OggOpusDecoder;
  const decoder = new Make();
  const kept = [];
  let samples = 0, sampleRate = 48000;
  const take = (part) => {
    sampleRate = part.sampleRate || sampleRate;
    if (part.samplesDecoded) kept.push(part.channelData[0].slice(0, part.samplesDecoded));  // a copy: the decoder reuses its buffer
    samples += part.samplesDecoded || 0;
    if (samples > maxSeconds * sampleRate) throw new Error('voice note is longer than the limit');
  };
  try {
    await decoder.ready;
    for (let at = 0; at < bytes.length; at += 65536) take(await decoder.decode(bytes.subarray(at, at + 65536)));
    take(await decoder.flush());
  } finally { decoder.free(); }
  const merged = new (kept[0]?.constructor || Array)(samples).fill(0);  // the decoder's own sample array type
  let at = 0;
  for (const part of kept) { merged.set(part, at); at += part.length; }
  return { channelData: [merged], sampleRate };
}

// Decrypt, decode and resample are CPU-bound (synchronous parsing and WASM), so they run in a worker thread:
// the bridge's thread keeps the budget and stops the worker with terminate(), which no busy loop can resist.
export function prepareInWorker(file, mediaKey, { maxSeconds = VOICE.maxSeconds, signal, decoderModule } = {}) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) { reject(signal.reason); return; }
    const worker = new Worker(new URL('./voice-decode.mjs', import.meta.url),
      { workerData: { file, mediaKey, maxSeconds, decoderModule }, execArgv: [] });  // no inherited process flags
    const end = () => worker.terminate().then(undefined,
      (error) => process.stderr.write('voice decoder not stopped: ' + (error?.message || error) + '\n'));
    const stop = () => { end(); reject(signal.reason); };
    signal.addEventListener('abort', stop, { once: true });
    const settle = (fn) => (value) => { signal.removeEventListener('abort', stop); end(); fn(value); };
    worker.once('message', settle((wav) => resolve(Buffer.from(wav.buffer, wav.byteOffset, wav.byteLength))));
    worker.once('error', settle(reject));
    worker.once('exit', settle((code) => reject(new Error('voice decoder stopped early (' + code + ')'))));
  });
}

export async function transcribe(wav, { bin, model, signal }) {
  if (signal.aborted) throw signal.reason;
  const scratch = mkdtempSync(join(tmpdir(), 'archhub-voice-'));
  try {
    const file = join(scratch, 'voice.wav');
    writeFileSync(file, wav);
    const threads = String(Math.max(1, Math.floor(cpus().length / 2)));
    const said = await new Promise((resolve, reject) => execFile(bin,
      ['-m', model, '-f', file, '-l', 'auto', '-t', threads, '-nt', '-np'],
      { signal, windowsHide: true, maxBuffer: 1 << 22, encoding: 'utf8' },  // the budget's abort kills whisper
      (error, stdout) => (error ? reject(error) : resolve(stdout))));
    return said.replace(/\[BLANK_AUDIO\]/g, '').replace(/\s+/g, ' ').trim();
  } finally { rmSync(scratch, { recursive: true, force: true, maxRetries: 5 }); }  // a killed whisper can hold the WAV briefly
}

// One voice note, start to finish, inside one budget that starts before the first await: download, decrypt,
// decode and transcription all stop at it, the HTTP body is cancelled and whisper is killed.
export async function hear(audio, { bin, model, limits = VOICE, decoderModule, fetchImpl = fetch }) {
  const control = new AbortController();
  const timer = setTimeout(() => control.abort(new Error('voice note ran out of time')), limits.budgetMs);
  try {
    const url = mediaUrl(audio || {});
    if (!url) throw new Error('voice note media is not on a WhatsApp media host');
    if (count(audio.fileLength) > limits.maxBytes || count(audio.seconds) > limits.maxSeconds) {
      throw new Error('voice note is over the size or length limit');
    }
    const file = await fetchMedia(url, { signal: control.signal, maxBytes: limits.maxBytes + 10, fetchImpl });
    const wav = await prepareInWorker(file, audio.mediaKey,
      { maxSeconds: limits.maxSeconds, signal: control.signal, decoderModule });
    return await transcribe(wav, { bin, model, signal: control.signal });
  } finally { clearTimeout(timer); }
}
