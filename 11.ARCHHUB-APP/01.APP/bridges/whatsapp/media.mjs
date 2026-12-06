// Images and videos seen on this PC (D-073; founder 2026-12-06: "لازم اركهب يخلي الايجنتس بتاعتي تقدر تشوف
// وتعمل كل حاجة", ArchHub must let my agents see and do everything). Same custody as voice notes (D-071):
// WhatsApp media only from WhatsApp's own media hosts, fetched with no redirect and decrypted (voice.mjs); a
// shared reel link only from the listed video sites, through the app's pinned yt-dlp. What is kept is a file an
// agent can open: the image itself, or for a video up to maxFrames still frames (the app's pinned ffmpeg) plus
// its speech heard by whisper.cpp. The video itself is removed at once. One budget covers each item.
import { execFile } from 'node:child_process';
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { decryptMedia, fetchMedia, mediaUrl, transcribe } from './voice.mjs';

// The media node's typed parameters: bytes, seconds, frames, frame width (px), items waiting, one budget (ms).
const NODE = { id: 'whatsapp.media', params: { maxImageBytes: 16 << 20, maxVideoBytes: 64 << 20, maxSeconds: 600,
  maxFrames: 8, frameWidth: 768, maxQueue: 10, budgetMs: 600000 } };
export const MEDIA = NODE.params;
// Sites a shared video link is fetched from (yt-dlp extractors); any other link stays text.
export const VIDEO_SITES = ['instagram.com', 'youtube.com', 'youtu.be', 'tiktok.com', 'facebook.com', 'fb.watch', 'x.com', 'twitter.com'];

const count = (value) => Number(String(value ?? 0));  // protobuf Long or number
const folderName = (id) => String(id).replace(/[^A-Za-z0-9_-]/g, '').slice(0, 64) || 'item';

// The first https link in a message that points at a listed video site, or null.
export function videoLink(text) {
  for (const word of String(text || '').split(/\s+/)) {
    if (!URL.canParse(word)) continue;
    const link = new URL(word);
    const host = link.hostname.replace(/^(www|m)\./, '');
    if (link.protocol === 'https:' && !link.username && !link.password
      && VIDEO_SITES.some((site) => host === site || host.endsWith('.' + site))) return link.href;
  }
  return null;
}

// A tool run that the item's budget kills; resolves with { stdout, stderr } even on a non-zero exit when allowed.
function run(bin, args, signal, { tolerate = false, cwd, env } = {}) {
  return new Promise((resolve, reject) => execFile(bin, args, { signal, cwd, env, windowsHide: true, maxBuffer: 1 << 22, encoding: 'utf8' },
    (error, stdout, stderr) => (error && !(tolerate && !signal.aborted && typeof error.code === 'number')
      ? reject(error) : resolve({ stdout, stderr }))));
}

// ffmpeg is confined to the one video file (security review of 0b4b5771): only the file protocol, only video
// container demuxers (no playlist, concat or image-sequence demuxer can name another path), and no external
// track references (mov drefs). It runs in the item's private folder.
export const DEMUXERS = 'mov,mp4,m4a,3gp,3g2,mj2,matroska,webm';
const CONFINED = ['-hide_banner', '-protocol_whitelist', 'file', '-format_whitelist', DEMUXERS, '-enable_drefs', '0'];
const INPUT = (file, limits) => [...CONFINED, '-v', 'error', '-t', String(limits.maxSeconds), '-i', file];
// yt-dlp loads no plugin and no config file, so only the pinned executable's own code runs.
export function ytdlpCall(link, video, ffmpeg, limits = MEDIA) {
  return { args: ['--ignore-config', '--no-plugin-dirs', '--no-playlist', '--quiet', '--no-warnings',
    '--max-filesize', String(limits.maxVideoBytes), '-f', 'b[ext=mp4]/b', '--ffmpeg-location', ffmpeg, '-o', video, '--', link],
  env: { ...process.env, YTDLP_NO_PLUGINS: '1' } };
}

async function seconds(ffmpeg, file, signal) {
  const { stderr } = await run(ffmpeg, [...CONFINED, '-i', file], signal, { tolerate: true, cwd: dirname(file) });
  const found = /Duration: (\d+):(\d+):(\d+(?:\.\d+)?)/.exec(stderr);
  return found ? Number(found[1]) * 3600 + Number(found[2]) * 60 + Number(found[3]) : 0;
}

// Up to maxFrames frames spread over the clip, and its speech (none when it has no sound).
async function look(video, folder, scratch, { ffmpeg, bin, model, length, limits, signal }) {
  const span = Math.min(length || limits.maxSeconds, limits.maxSeconds);
  const every = Math.max(0.5, span / limits.maxFrames);
  await run(ffmpeg, [...INPUT(video, limits), '-vf', `fps=1/${every},scale=${limits.frameWidth}:-2`,
    '-frames:v', String(limits.maxFrames), '-q:v', '4', join(folder, 'frame-%02d.jpg')], signal, { cwd: scratch });
  const frames = readdirSync(folder).filter((name) => name.endsWith('.jpg')).sort();
  if (!frames.length) throw new Error('video has no picture');
  let said = '';
  if (bin && model) {
    const wav = join(scratch, 'sound.wav');
    const sound = await run(ffmpeg, [...INPUT(video, limits), '-vn', '-ac', '1', '-ar', '16000', '-f', 'wav', wav], signal, { tolerate: true, cwd: scratch });
    if (!sound.stderr.trim()) said = await transcribe(readFileSync(wav), { bin, model, signal });
  }
  return { frames: frames.map((name) => join(folder, name)), said };
}

// One image, video or video link, start to finish, inside one budget. Returns the message text to store:
// "[image] <caption> | file: <path>" or "[video] <caption> | said: <speech> | frames: <paths>".
export async function see(item, { kind, id, caption = '', link = '', root, ffmpeg, ytdlp, bin, model, limits = MEDIA, fetchImpl = fetch }) {
  const control = new AbortController();
  const signal = control.signal;
  const timer = setTimeout(() => control.abort(new Error('media ran out of time')), limits.budgetMs);
  const folder = join(root, folderName(id));
  const scratch = mkdtempSync(join(tmpdir(), 'archhub-media-'));
  try {
    mkdirSync(folder, { recursive: true });
    const head = (caption ? ' ' + caption : '');
    if (kind === 'image') {
      const url = mediaUrl(item || {});
      if (!url) throw new Error('image is not on a WhatsApp media host');
      if (count(item.fileLength) > limits.maxImageBytes) throw new Error('image is over the size limit');
      const file = await fetchMedia(url, { signal, maxBytes: limits.maxImageBytes + 10, fetchImpl });
      const path = join(folder, 'image.jpg');
      writeFileSync(path, decryptMedia(file, item.mediaKey, 'WhatsApp Image Keys'));
      return `[image]${head} | file: ${path}`;
    }
    if (!ffmpeg) throw new Error('no ffmpeg runtime');
    const video = join(scratch, 'video.mp4');
    let length = 0;
    if (kind === 'video') {
      const url = mediaUrl(item || {});
      if (!url) throw new Error('video is not on a WhatsApp media host');
      if (count(item.fileLength) > limits.maxVideoBytes) throw new Error('video is over the size limit');
      const file = await fetchMedia(url, { signal, maxBytes: limits.maxVideoBytes + 10, fetchImpl });
      writeFileSync(video, decryptMedia(file, item.mediaKey, 'WhatsApp Video Keys'));
      length = count(item.seconds);
    } else {
      if (!ytdlp || videoLink(link) !== link) throw new Error('video link is not on a listed video site');
      const call = ytdlpCall(link, video, ffmpeg, limits);
      await run(ytdlp, call.args, signal, { cwd: scratch, env: call.env });
    }
    length = length || await seconds(ffmpeg, video, signal);
    const seen = await look(video, folder, scratch, { ffmpeg, bin, model, length, limits, signal });
    return `[video]${head}${seen.said ? ' | said: ' + seen.said : ''} | frames: ${seen.frames.join(' ')}`;
  } catch (error) {
    rmSync(folder, { recursive: true, force: true, maxRetries: 5 });
    throw error;
  } finally {
    clearTimeout(timer);
    rmSync(scratch, { recursive: true, force: true, maxRetries: 5 });  // a killed tool can hold the file briefly
  }
}
