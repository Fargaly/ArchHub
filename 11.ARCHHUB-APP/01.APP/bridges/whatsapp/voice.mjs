// A voice note heard on this PC (D-071): WhatsApp's Ogg/Opus decoded in WASM (ogg-opus-decoder, MIT),
// 16 kHz mono WAV, then whisper.cpp from the app's own runtime (nodelang/daily_work_nodes). The audio is
// written only to a private temporary folder and removed at once; only the transcript is kept.
// Bounded (release review of b548a2de): media only from WhatsApp's own media hosts, a size and length cap,
// and one time budget over download, decode and transcription together.
import { execFile } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { cpus, tmpdir } from 'node:os';
import { join } from 'node:path';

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

export async function readCapped(stream, maxBytes, deadline) {
  const parts = [];
  let held = 0;
  const timer = setTimeout(() => stream.destroy(new Error('voice note download ran out of time')),
    Math.max(0, deadline - Date.now()));
  try {
    for await (const chunk of stream) {
      held += chunk.length;
      if (held > maxBytes) { stream.destroy(); throw new Error('voice note is larger than the limit'); }
      parts.push(chunk);
    }
  } finally { clearTimeout(timer); }
  return Buffer.concat(parts);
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
export async function decodeOgg(bytes, { maxSeconds = VOICE.maxSeconds, deadline = Infinity, Decoder } = {}) {
  const Make = Decoder || (await import('ogg-opus-decoder')).OggOpusDecoder;
  const decoder = new Make();
  await decoder.ready;
  const kept = [];
  let samples = 0, sampleRate = 48000;
  const take = (part) => {
    sampleRate = part.sampleRate || sampleRate;
    if (part.samplesDecoded) kept.push(part.channelData[0].slice(0, part.samplesDecoded));  // a copy: the decoder reuses its buffer
    samples += part.samplesDecoded || 0;
    if (samples > maxSeconds * sampleRate) throw new Error('voice note is longer than the limit');
    if (Date.now() > deadline) throw new Error('voice note decoding ran out of time');
  };
  try {
    for (let at = 0; at < bytes.length; at += 65536) take(await decoder.decode(bytes.subarray(at, at + 65536)));
    take(await decoder.flush());
  } finally { decoder.free(); }
  const merged = new (kept[0]?.constructor || Array)(samples).fill(0);  // the decoder's own sample array type
  let at = 0;
  for (const part of kept) { merged.set(part, at); at += part.length; }
  return { channelData: [merged], sampleRate };
}

export async function transcribe(bytes, { bin, model, deadline, maxSeconds = VOICE.maxSeconds, Decoder }) {
  const decoded = await decodeOgg(bytes, { maxSeconds, deadline, Decoder });
  const left = Math.floor(deadline - Date.now());
  if (left <= 0) throw new Error('voice note ran out of time before transcription');
  const scratch = mkdtempSync(join(tmpdir(), 'archhub-voice-'));
  try {
    const file = join(scratch, 'voice.wav');
    writeFileSync(file, wav16k(decoded.channelData, decoded.sampleRate));
    const threads = String(Math.max(1, Math.floor(cpus().length / 2)));
    const said = await new Promise((resolve, reject) => execFile(bin,
      ['-m', model, '-f', file, '-l', 'auto', '-t', threads, '-nt', '-np'],
      { timeout: left, windowsHide: true, maxBuffer: 1 << 22, encoding: 'utf8' },
      (error, stdout) => (error ? reject(error) : resolve(stdout))));
    return said.replace(/\[BLANK_AUDIO\]/g, '').replace(/\s+/g, ' ').trim();
  } finally { rmSync(scratch, { recursive: true, force: true, maxRetries: 5 }); }  // a killed whisper can hold the WAV briefly
}

// One voice note, start to finish, inside one budget. download(audio, url) returns the media byte stream.
export async function hear(audio, { download, bin, model, limits = VOICE, Decoder }) {
  const deadline = Date.now() + limits.budgetMs;
  const url = mediaUrl(audio || {});
  if (!url) throw new Error('voice note media is not on a WhatsApp media host');
  if (count(audio.fileLength) > limits.maxBytes || count(audio.seconds) > limits.maxSeconds) {
    throw new Error('voice note is over the size or length limit');
  }
  const bytes = await readCapped(await download(audio, url), limits.maxBytes, deadline);
  return transcribe(bytes, { bin, model, deadline, maxSeconds: limits.maxSeconds, Decoder });
}
