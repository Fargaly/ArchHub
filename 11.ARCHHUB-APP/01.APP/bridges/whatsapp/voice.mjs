// A voice note heard on this PC (D-071): WhatsApp's Ogg/Opus decoded in WASM (ogg-opus-decoder, MIT),
// 16 kHz mono WAV, then whisper.cpp from the app's own runtime (nodelang/daily_work_nodes). The audio is
// written only to a private temporary folder and removed at once; only the transcript is kept.
import { execFile } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { cpus, tmpdir } from 'node:os';
import { join } from 'node:path';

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

export async function decodeOgg(bytes) {
  const { OggOpusDecoder } = await import('ogg-opus-decoder');
  const decoder = new OggOpusDecoder();
  await decoder.ready;
  try { return await decoder.decodeFile(bytes); } finally { decoder.free(); }  // a Buffer is a Uint8Array
}

export async function transcribe(bytes, { bin, model, timeoutMs }) {
  const decoded = await decodeOgg(bytes);
  const scratch = mkdtempSync(join(tmpdir(), 'archhub-voice-'));
  try {
    const file = join(scratch, 'voice.wav');
    writeFileSync(file, wav16k(decoded.channelData, decoded.sampleRate));
    const threads = String(Math.max(1, Math.floor(cpus().length / 2)));
    const said = await new Promise((resolve, reject) => execFile(bin,
      ['-m', model, '-f', file, '-l', 'auto', '-t', threads, '-nt', '-np'],
      { timeout: timeoutMs, windowsHide: true, maxBuffer: 1 << 22, encoding: 'utf8' },
      (error, stdout) => (error ? reject(error) : resolve(stdout))));
    return said.replace(/\[BLANK_AUDIO\]/g, '').replace(/\s+/g, ' ').trim();
  } finally { rmSync(scratch, { recursive: true, force: true, maxRetries: 5 }); }  // a killed whisper can hold the WAV briefly
}
