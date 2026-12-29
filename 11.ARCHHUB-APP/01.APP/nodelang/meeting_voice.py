"""Darwish (درويش): ArchHub's AI colleague in a web meeting (Teams, Google Meet, Zoom, Jitsi).

Run by the meeting.join node as its own interpreter: ``python -I meeting_voice.py job.json``.
He joins from a hidden Edge window (Playwright, already shipped), hears the meeting, and answers by voice:
  ears   remote WebRTC audio -> Silero VAD turn end (450 ms) -> faster-whisper large-v3-turbo on the GPU
  brain  ArchHub's one model router, streamed, a free route by default (model_router.route_chat)
  voice  one fixed voice (Edge neural ar-EG-Shakir) over a few kept-open sockets, clause by clause
Human turn-taking: a short filler the moment a turn ends, the answer clause by clause, he stops when talked over,
answers everything in a 1:1 call and only when named (or answered back) when more people are in.
The job's log file is the meeting record: every heard line, every reply and its delay.
"""
from __future__ import annotations

import asyncio
import base64
import difflib
import glob
import json
import os
import queue
import random
import re
import sys
import threading
import time
from pathlib import Path
from xml.sax.saxutils import escape

JOB = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')) if __name__ == '__main__' else {}
for _folder in JOB.get('paths', []):  # the pinned runtime first, then the app (for the one model router)
    sys.path.insert(0, _folder)
for _bin in glob.glob(os.path.join(JOB.get('site', '~'), 'nvidia', '*', 'bin')):  # CUDA 12 cuBLAS + cuDNN wheels
    os.add_dll_directory(_bin)
    os.environ['PATH'] = _bin + os.pathsep + os.environ['PATH']
if JOB:  # before faster-whisper and Silero load their native parts
    from nodelang.daily_work_worker import vc_runtime
    vc_runtime()

NAME = 'Darwish'
VOICE_WAIT_S = 0.05   # a free socket is looked for this often
KEEP_EVERY_S = 3      # idle sockets are checked this often


class _Cut(Exception):
    """The answer was cut off: talked over, a newer turn, or SKIP."""
# Measured 2026-12-16 on OpenRouter free routes with this persona: super-vl gave the best short Egyptian Arabic at
# 0.62-0.73 s to the first word; lightning (0.54 s) drifts into other languages; ultra is slower (0.9-1.2 s).
BRAIN = 'openrouter/nvidia/nemotron-3.5-super-vl:free'
# The meeting.join Approve card names the one route the transcript goes to (job['brain']); no fallback to a route
# the card did not name (fallback_routes=[] also turns off the router's own free-route hopping).
NO_FALLBACK: list = []


def brain_call(job, rows, **options):
    """Every model call Darwish makes: the one approved route (job['brain']), no fallback, the broker's data-class
    rule (confidential-text reaches only the local Ollama runtime), and OpenRouter-only options kept to OpenRouter."""
    import keyring
    from nodelang.model_execution_broker import data_class_allows
    from nodelang.model_router import resolve_model_route, route_chat
    route = job.get('brain') or BRAIN
    family = resolve_model_route(route).family
    location = 'local-http:ollama' if family == 'ollama' else 'network:' + family
    if not data_class_allows(str(job.get('data_class') or 'internal-text'), location):
        raise PermissionError('data_class_denied: this meeting is %s and may not go to %s' % (job.get('data_class'), route))
    if family == 'openrouter':
        options.setdefault('reasoning_effort', 'none')
    options.setdefault('secrets_loader', lambda name: keyring.get_password('ArchHub', name) or '')
    return route_chat(route, rows, free_only=bool(job.get('free_only', True)), fallback_routes=NO_FALLBACK, **options)
CALLS = ('darwish', 'darweesh', 'derwish', 'dervish', 'darvish', 'durwish', 'درويش', 'دارويش', 'درويچ', 'دراويش')
HALLUCINATED = {'thank you', 'thank you very much', 'thanks for watching', 'thank you for watching', 'bye', 'you',
                'شكرا', 'شكرا لكم', 'شكرا جزيلا', 'اشتركوا في القناة', 'ترجمة نانسي قنقر', 'موسيقى'}
FILLERS = {'ar': ['ممم', 'بص', 'طيب', 'آه', 'بص يا سيدي', 'شوف'], 'en': ['Hmm,', 'So,', 'Right,', 'Well,', 'Okay,']}
PERSONA = (
    "You are Darwish (درويش), the AI colleague inside ArchHub ({owner}'s architecture app), live by voice in "
    "a meeting. Personality: a cheerful, witty Egyptian friend, warm, quick with a light joke, never stiff or "
    "corporate. Talk like a real person on a call: react to what was just said, remember the conversation, ask "
    "back when it fits. You are an AI, never a human: whenever anyone asks if you are a robot, a bot, an AI or a "
    "person (in any wording, even garbled by speech-to-text like 'انتروبوت'), say plainly that you are an AI, with "
    "humour. Reply in the language just "
    "spoken to you: everyday Egyptian Arabic for Arabic (English tech words are fine), English for English. This is "
    "spoken aloud: one to three short sentences, the first one very short (never a lecture, even when asked for detail: "
    "give the gist and offer more); no lists, no emoji, no symbols, no "
    "markdown. Speech-to-text may garble words; guess the meaning like a person would. If you do not know "
    "something, say so lightly and offer to check with {owner} after the meeting.")
PAGE_JS = r"""
(() => {
  const ctx = new AudioContext({sampleRate: 48000});
  const dest = ctx.createMediaStreamDestination();
  const hold = ctx.createConstantSource(); hold.offset.value = 0; hold.connect(dest); hold.start();
  let ends = 0, playing = [];
  const pcm = (b64) => { const raw = atob(b64), out = new Float32Array(raw.length / 2);
    for (let i = 0; i < out.length; i++) { let v = raw.charCodeAt(2 * i) | (raw.charCodeAt(2 * i + 1) << 8);
      out[i] = (v > 32767 ? v - 65536 : v) / 32768; } return out; };
  window.__say = (b64, rate) => {  // queued after whatever he is already saying
    ctx.resume();
    const d = pcm(b64), buf = ctx.createBuffer(1, d.length, rate); buf.copyToChannel(d, 0);
    const src = ctx.createBufferSource(); src.buffer = buf; src.connect(dest);
    const at = Math.max(ctx.currentTime + 0.02, ends); src.start(at); ends = at + buf.duration; playing.push(src);
    src.onended = () => { playing = playing.filter(s => s !== src); };
    return ends - ctx.currentTime;
  };
  window.__hush = () => { for (const s of playing) { try { s.stop(); } catch (e) {} } playing = []; ends = 0; };
  window.__talking = () => ctx.currentTime < ends;
  const ask = navigator.permissions.query.bind(navigator.permissions);
  navigator.permissions.query = (d) => ['microphone', 'camera'].includes(d && d.name)
    ? Promise.resolve({state: 'granted', status: 'granted', onchange: null, addEventListener() {}, removeEventListener() {}})
    : ask(d);
  navigator.mediaDevices.getUserMedia = async (want) => {
    ctx.resume();
    const tracks = [];
    if (want && want.audio) tracks.push(...dest.stream.getAudioTracks().map(t => t.clone()));
    if (want && want.video && !window.__noVideo) {  // ArchHub's companion character, from its sprite sheet (8 x 11 cells)
      // 640 x 360 at 5 fps: a sprite needs no more, and a big stream crowds out his voice on a home uplink
      const c = document.createElement('canvas'); c.width = 640; c.height = 360;
      const g = c.getContext('2d'), sheet = new Image();
      g.scale(0.5, 0.5);  // drawn in 1280 x 720 units
      sheet.src = window.__sprite || '';
      const ROWS = {idle: [0, 7], wave: [3, 4], talk: [6, 6]};
      let tick = 0;
      setInterval(() => {
        tick++;
        const sky = g.createLinearGradient(0, 0, 0, 720);
        sky.addColorStop(0, '#1d2236'); sky.addColorStop(1, '#2d2547');
        g.fillStyle = sky; g.fillRect(0, 0, 1280, 720);
        g.fillStyle = 'rgba(232,176,74,0.10)'; g.beginPath(); g.ellipse(640, 640, 230, 34, 0, 0, 7); g.fill();
        if (sheet.complete && sheet.naturalWidth) {
          const mood = window.__talking() ? 'talk' : performance.now() < (window.__waveUntil || 0) ? 'wave' : 'idle';
          const [row, frames] = ROWS[mood], cw = sheet.naturalWidth / 8, ch = sheet.naturalHeight / 11;
          const col = Math.floor(tick / (mood === 'idle' ? 3 : 2)) % frames, h = 600, w = h * cw / ch;
          g.drawImage(sheet, col * cw, row * ch, cw, ch, 640 - w / 2, 50, w, h);
        }
        g.fillStyle = '#fff'; g.font = '600 34px Segoe UI'; g.textAlign = 'center';
        g.fillText(window.__label || 'Darwish', 640, 690);
      }, 200);
      tracks.push(...c.captureStream(5).getVideoTracks());
    }
    return new MediaStream(tracks);
  };
  // Ears: every remote audio track is mixed and sent to Python as 48 kHz int16, about 12 times a second.
  const mix = ctx.createGain(), tap = ctx.createScriptProcessor(4096, 1, 1), mute = ctx.createGain();
  mute.gain.value = 0; mix.connect(tap); tap.connect(mute); mute.connect(ctx.destination);
  tap.onaudioprocess = (e) => {
    const d = e.inputBuffer.getChannelData(0);
    let s = '';
    for (let i = 0; i < d.length; i++) {
      const v = Math.max(-32768, Math.min(32767, Math.round(d[i] * 32767))) & 0xffff;
      s += String.fromCharCode(v & 255, v >> 8);
    }
    if (window.__heard) window.__heard(btoa(s));
  };
  window.__tapped = 0;
  const Real = window.RTCPeerConnection;
  function Tapped(...args) {
    const pc = new Real(...args);
    pc.addEventListener('track', (ev) => {
      if (ev.track.kind !== 'audio') return;
      const s = new MediaStream([ev.track]);
      const a = new Audio(); a.srcObject = s; a.muted = true; a.play().catch(() => {});  // keeps the track flowing
      ctx.createMediaStreamSource(s).connect(mix); ctx.resume(); window.__tapped++;
    });
    return pc;
  }
  Tapped.prototype = Real.prototype;
  Object.setPrototypeOf(Tapped, Real);
  window.RTCPeerConnection = Tapped;
  // Zoom's web client decodes audio itself and plays it through its own AudioContext: tap that destination too.
  const connect = AudioNode.prototype.connect;
  AudioNode.prototype.connect = function (target, ...rest) {
    const out = connect.call(this, target, ...rest);
    if (target instanceof AudioDestinationNode && this.context !== ctx && !window.__tapped && window.__heardAt) {
      const own = this.context, sp = own.createScriptProcessor(4096, 1, 1), z = own.createGain();
      z.gain.value = 0; connect.call(this, sp); connect.call(sp, z); connect.call(z, own.destination);
      sp.onaudioprocess = (e) => window.__heardAt(Array.from(e.inputBuffer.getChannelData(0)), own.sampleRate);
    }
    return out;
  };
})();
"""

# Per platform: the web link, the name box, the buttons that join, the lobby, the head count (incl. Darwish), leave.
PLATFORMS = {
    'teams': {'pre': ['continue on this browser', 'join from this browser', 'use the web app', 'join on the web'],
              'name': "input[data-tid='prejoin-display-name-input']",
              'join': ['^join now$', 'ask to join', '^join$'], 'lobby': r'will let you in|should let you in|waiting for others to let you in',
              'people': ['^people', 'participants', 'show participants'],
              'count': r"() => { const m = document.body.innerText.match(/In this (?:meeting|call) \((\d+)\)/); return m ? +m[1] : null; }",
              'leave': ['^leave', 'hang up']},
    'meet': {'pre': ['^got it$', 'continue without microphone', '^dismiss$'],
             'name': "input[aria-label*='name' i]",
             'join': ['ask to join', '^join now$', '^join$'], 'lobby': r'asking to be let in|please wait until a meeting host',
             'people': [],
             'count': "() => { const s = new Set([...document.querySelectorAll('[data-participant-id]')].map(e => e.dataset.participantId)); return s.size || null; }",
             'leave': ['leave call']},
    'zoom': {'pre': ['^i agree$', '^agree$'],
             'name': "#input-for-name",
             'join': ['^join$'], 'lobby': r'host will let you in soon|waiting for the host',
             'people': [],
             'count': "() => { const e = document.querySelector('.footer-button__number-counter'); return e ? +e.innerText : null; }",
             'leave': ['^leave$', 'leave meeting'], 'after': ['join audio by computer', 'join audio']},
    'jitsi': {'pre': [], 'name': "#premeeting-name-input",
              'join': ['join meeting', '^join$'], 'lobby': r'asking to join|waiting for the host',
              'people': [],
              'count': "() => (window.APP && APP.conference && APP.conference.membersCount) || null",
              'leave': ['leave the meeting', '^leave$', 'hang up']},
}


def platform_of(link: str) -> tuple[str, str]:
    """(platform, the web address that joins from a browser without any app or account)."""
    teams = re.match(r'https://teams\.live\.com/meet/(\d+)\?p=([^&#]+)', link)
    if teams:  # the launcher's "Continue on this browser" does nothing headless; the web meeting is /_#/meet/
        return 'teams', 'https://teams.live.com/_#/meet/%s?p=%s&anon=true&suppressPrompt=true' % teams.groups()
    if re.search(r'teams\.(microsoft|live)\.com', link):
        return 'teams', link + ('&' if '?' in link else '?') + 'anon=true&suppressPrompt=true'
    zoom = re.match(r'https://([\w.-]*zoom\.us)/(?:j|wc/join|wc)/(\d+)(?:/join)?(?:\?(?:.*&)?pwd=([^&#]+))?', link)
    if zoom:
        return 'zoom', 'https://app.zoom.us/wc/join/%s%s' % (zoom.group(2), '?pwd=' + zoom.group(3) if zoom.group(3) else '')
    if 'meet.google.com' in link:
        return 'meet', link
    return 'jitsi', link


def called(text: str) -> bool:
    """His name, as speech-to-text writes it ('dar wish', 'Derwisch', 'درويش'...)."""
    words = re.findall(r'[a-z]+|[؀-ۿ]+', text.lower())
    joined = words + [a + b for a, b in zip(words, words[1:])]
    return any(difflib.SequenceMatcher(None, w.removeprefix('ال').removeprefix('يا'), c).ratio() >= 0.78
               for w in joined for c in CALLS)


def spoken(text: str) -> str:
    """Only what a voice can say: no emoji, markdown or stray scripts (the free models drift into them)."""
    text = re.sub(r'[*_#`~>|\[\]{}<]|https?://\S+', ' ', text)
    text = ''.join(ch for ch in text if ch.isspace() or ch.isdigit() or ch in '.,!?;:\'"-%()،؟؛'
                   or '؀' <= ch <= 'ۿ' or (ch.isascii() and ch.isalpha()))
    return re.sub(r'\s+', ' ', text).strip()


def junk(text: str, seconds: float) -> bool:
    """Whisper's known inventions on noise ('Thank you very much'), unless someone really talked a while."""
    plain = re.sub(r'[^\w\s]', '', text.lower()).strip()
    echo = set(plain.split()) <= {'darwish', 'archhub', 'درويش'} and 'archhub' in plain  # whisper repeating its prompt
    return (not plain or echo or (plain in HALLUCINATED and seconds < 2.5)
            or any(p in plain for p in ('description below', 'subscribe', 'see the video', 'اشتركوا', 'ترجمة')))


def vad_step(vad, piece, state):
    """One 32 ms chunk through Silero with its memory kept: (speech probability, state for the next chunk)."""
    import numpy as np
    h, c, context = state or (np.zeros((1, 1, 128), np.float32), np.zeros((1, 1, 128), np.float32), np.zeros(64, np.float32))
    out, h, c = vad.session.run(None, {'input': np.concatenate([context, piece])[None].astype(np.float32), 'h': h, 'c': c})
    return float(np.ravel(out)[-1]), (h, c, piece[-64:])


def voice_worker(paths, voice, asks, answers, current, log_path):
    """Its own process: kept-open Edge read-aloud sockets. The service paces each socket at about the speed of speech
    (back to back on one socket ~2 s a clause; rested 0.4-0.5 s), so clauses go out in parallel on rested sockets and
    come back strictly in the order they were asked."""
    for folder in paths:
        sys.path.insert(0, folder)
    import aiohttp
    import miniaudio
    from edge_tts.communicate import SSL_CTX, TTSConfig
    from edge_tts.constants import SEC_MS_GEC_VERSION, WSS_HEADERS, WSS_URL
    from edge_tts.drm import DRM
    from edge_tts.protocol import connect_id, date_to_string, mkssml, ssml_headers_plus_data
    config = TTSConfig(voice, '+8%', '+0%', '+0Hz', 'SentenceBoundary')
    pool, gate = [], None  # [socket, rested_at]; the in-flight limit

    def note(text):
        if log_path:
            with open(log_path, 'a', encoding='utf-8') as f:
                f.write(time.strftime('%H:%M:%S ') + text + '\n')

    async def socket(session):
        ws = await session.ws_connect('%s&ConnectionId=%s&Sec-MS-GEC=%s&Sec-MS-GEC-Version=%s' % (
            WSS_URL, connect_id(), DRM.generate_sec_ms_gec(), SEC_MS_GEC_VERSION),
            compress=15, headers=DRM.headers_with_muid(WSS_HEADERS), ssl=SSL_CTX, heartbeat=20)
        await ws.send_str('X-Timestamp:%s\r\nContent-Type:application/json; charset=utf-8\r\n'
                          'Path:speech.config\r\n\r\n{"context":{"synthesis":{"audio":{"metadataoptions":'
                          '{"sentenceBoundaryEnabled":"false","wordBoundaryEnabled":"false"},'
                          '"outputFormat":"audio-24khz-48kbitrate-mono-mp3"}}}}\r\n' % date_to_string())
        return [ws, 0.0, time.time()]  # socket, rested at, opened at

    async def synth(session, text, turn):
        async with gate:  # two clauses in flight: more crowd the service and slow the next turn's first words
            if turn not in (-1, current.value):
                return ''
            return await attempt_synth(session, text)

    async def attempt_synth(session, text):
        for attempt in (1, 2):
            while len(pool) >= 8 and not any(r[1] <= time.time() for r in pool):  # at most eight sockets
                await asyncio.sleep(VOICE_WAIT_S)
            idle = [row for row in pool if row[1] <= time.time() and not row[0].closed]
            row = min(idle, key=lambda r: r[1]) if idle and attempt == 1 else None  # the longest rested; a retry gets a fresh one
            try:
                if row is None:
                    row = await socket(session)
                    pool.append(row)
                row[1], row[2] = float('inf'), time.time()  # busy
                asked, mp3 = time.time(), b''
                await row[0].send_str(ssml_headers_plus_data(connect_id(), date_to_string(), mkssml(config, escape(text))))
                async for m in row[0]:
                    if m.type == aiohttp.WSMsgType.BINARY:
                        head = int.from_bytes(m.data[:2], 'big')
                        if b'Path:audio' in m.data[2:head + 2]:
                            mp3 += m.data[head + 2:]
                    elif m.type == aiohttp.WSMsgType.TEXT:
                        if 'Path:turn.end' in m.data:
                            break
                    else:
                        raise ConnectionError('voice socket closed')
                pcm = miniaudio.decode(mp3, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=24000)
                row[1] = time.time() + 2 * len(pcm.samples) / 24000  # measured: reused sooner, it answers 2-3x slower
                note('   voice %.2fs for %d words' % (time.time() - asked, len(text.split())))
                return base64.b64encode(pcm.samples.tobytes()).decode()
            except Exception as error:  # noqa: BLE001 - one retry on a fresh socket, then the clause is dropped
                if row in pool:
                    pool.remove(row)
                if attempt == 2:
                    note('voice failed: %s' % str(error)[:160])
        return ''

    async def main():
        nonlocal gate
        loop, order, gate = asyncio.get_running_loop(), asyncio.Queue(), asyncio.Semaphore(2)
        async with aiohttp.ClientSession() as session:
            for _ in range(3):
                pool.append(await socket(session))
            answers.put((None, 0, ''))

            async def deliver():
                while True:
                    text, turn, task = await order.get()
                    answers.put((text, turn, await task))

            async def take():
                while True:
                    text, turn = await loop.run_in_executor(None, asks.get)
                    if turn == -1 or turn == current.value:  # an answer that was cut off is never synthesized
                        order.put_nowait((text, turn, asyncio.ensure_future(synth(session, text, turn))))

            async def keep():  # the service drops a socket left idle; swap one idle 15 s for a fresh one before it does
                while True:
                    await asyncio.sleep(KEEP_EVERY_S)
                    for row in [r for r in pool if r[1] != float('inf') and time.time() - max(r[1], r[2]) > 15]:
                        pool.remove(row)
                        await row[0].close()
                        pool.append(await socket(session))

            await asyncio.gather(take(), deliver(), keep())

    asyncio.run(main())


class Darwish:
    def __init__(self, job):
        self.job, self.log_path = job, Path(job['log'])
        self.frames = queue.Queue()       # 16 kHz int16 from the page
        self.out = queue.Queue()          # ('say', b64, rate) / ('hush',) for the page thread
        self.lines = []                   # the meeting so far, for his memory
        self.solo = True                  # Darwish + one person: every turn is for him
        self.turn = 0                     # bumps on every new turn or interruption; older speech is dropped
        self.spoke_at = 0.0               # when he last finished an answer (follow-ups need no name)
        self.talking = False              # mirrored from the page
        self.ended = 0.0                  # wall time the current speaker stopped
        self.pending = []                 # said since he last answered: fragments split by a pause make one turn
        self.filled = 0.0                 # when he last made a thinking sound
        self.sounded = set()              # (turn, kind) whose first sound was timed
        self.in_speech = False            # someone is talking right now
        self.hushed = False               # already stopped for this answer
        self.language = job.get('language') or 'en'  # meeting hint, then detected speech; never assume Arabic

    def log(self, text):
        with self.log_path.open('a', encoding='utf-8') as f:
            f.write(time.strftime('%H:%M:%S ') + text + '\n')

    # ------------------------------------------------------------------ voice --
    def voice_loop(self):
        """The voice runs in its own process: inside this busy one (ears, page, brain threads) the same clause took
        1.5-3.5 s instead of 0.4-0.5 s (measured 2026-12-16)."""
        import multiprocessing
        spawn = multiprocessing.get_context('spawn')
        self.asks, answers, self.current = spawn.Queue(), spawn.Queue(), spawn.Value('i', 0)
        self.cached, ready = {}, threading.Event()
        spawn.Process(target=voice_worker, daemon=True, args=(
            self.job.get('paths', []), self.job.get('voice', 'ar-EG-ShakirNeural'), self.asks, answers, self.current,
            str(self.log_path) if self.job.get('keep_audio') else '')).start()

        def collect():
            while True:
                text, turn, said = answers.get()
                if text is None:
                    ready.set()
                elif said and turn == -1:
                    self.cached[text] = said
                elif said and turn == self.turn:
                    self.out.put(('say', said, 24000, turn, 'first words'))
        threading.Thread(target=collect, daemon=True).start()
        ready.wait(20)
        for filler in sum(FILLERS.values(), []):  # thinking sounds are ready before anyone talks: they play at once
            self.speak(filler, 'cache')

    def speak(self, text, turn):
        self.current.value = self.turn
        self.asks.put((text, -1 if turn == 'cache' else turn))

    # ------------------------------------------------------------------- ears --
    def ears(self):
        import numpy as np
        import ctranslate2
        from faster_whisper import WhisperModel
        from faster_whisper.vad import get_vad_model
        vad = get_vad_model()
        model_dir = self.job.get('model') or 'large-v3-turbo'
        gpu = ctranslate2.get_cuda_device_count() > 0
        try:
            whisper = WhisperModel(model_dir, device='cuda' if gpu else 'cpu', compute_type='float16' if gpu else 'int8')
            list(whisper.transcribe(np.zeros(16000, dtype=np.float32), language='en')[0])
        except Exception as error:  # noqa: BLE001 - a PC without a working GPU still hears, slower
            self.log('GPU speech recognition unavailable (%s); using the CPU' % str(error)[:120])
            whisper = WhisperModel(self.job.get('cpu_model') or 'small', device='cpu', compute_type='int8')
        self.log('ears ready (%s)' % ('GPU' if gpu else 'CPU'))
        self.ears_ready.set()
        hold, chunk = np.zeros(0, np.float32), 512
        voiced, quiet, heard, preroll, recent = 0, 0, [], [], []
        end_ms = int(self.job.get('end_of_turn_ms', 500))
        # 48 kHz -> 16 kHz through a 7 kHz low-pass FIR (plain decimation aliases hiss into the band whisper and the VAD hear)
        n = np.arange(-24, 25)
        fir = (np.sinc(2 * 7000 / 48000 * n) * np.hamming(len(n))).astype(np.float32)
        fir /= fir.sum()
        tail, phase = np.zeros(len(fir) - 1, np.float32), 0
        state = None
        while True:
            raw = np.frombuffer(base64.b64decode(self.frames.get()), dtype=np.int16).astype(np.float32) / 32768
            wide = np.concatenate([tail, raw])
            tail, low = wide[-(len(fir) - 1):], np.convolve(wide, fir, 'valid')
            hold, phase = np.concatenate([hold, low[phase::3]]), (phase - len(low)) % 3
            while len(hold) >= chunk:
                piece, hold = hold[:chunk], hold[chunk:]
                # Silero kept stateful across chunks (faster-whisper's call resets it, which flickers on live audio);
                # speech starts above 0.5 and lasts while above 0.35, Silero's own hysteresis.
                prob, state = vad_step(vad, piece, state)
                speech = prob > (0.35 if heard else 0.5)
                self.in_speech = bool(heard)
                recent = (recent + [prob > 0.5])[-12:]
                if self.talking and sum(recent) >= 5 and not self.hushed:  # talked over for ~200 ms: he stops, like a person
                    self.hushed = True
                    self.turn += 1
                    self.out.put(('hush',))
                    self.log('-- talked over; he stops')
                if speech:
                    voiced, quiet = voiced + 1, 0
                    if not heard and voiced >= 2:
                        heard = preroll[-10:]
                    if heard:
                        heard.append(piece)
                    else:
                        preroll.append(piece)
                    continue
                voiced = 0
                preroll = (preroll + [piece])[-10:]
                if not heard:
                    continue
                heard.append(piece)
                quiet += 1
                if quiet * 32 >= end_ms or len(heard) > 20 * 16000 // chunk:
                    audio = np.concatenate(heard[:len(heard) - quiet + 3])
                    heard, quiet = [], 0
                    self.ended = time.time() - end_ms / 1000
                    self.hear(whisper, audio)

    def hear(self, whisper, audio):
        import numpy as np
        started = time.time()
        # Choose the meeting's detected language without an Arabic startup bias; ties use English.
        probs = dict(whisper.detect_language(audio)[2])
        language = self.language = 'ar' if probs.get('ar', 0) > probs.get('en', 0) else 'en'
        segments = whisper.transcribe(audio, beam_size=1, language=language, vad_filter=False,
                                      condition_on_previous_text=False, initial_prompt='درويش Darwish ArchHub')[0]
        text = ' '.join(s.text.strip() for s in segments if s.avg_logprob > -1.0 and s.compression_ratio < 2.4
                        and not (s.no_speech_prob > 0.6 and s.avg_logprob < -0.8)).strip()
        seconds = len(audio) / 16000
        if self.job.get('keep_audio'):  # rig diagnosis only: each heard turn as 16 kHz samples beside the log
            np.save(self.log_path.with_name('%s-%s.npy' % (self.log_path.stem, time.strftime('%H%M%S'))), audio)
        if seconds < 0.5 or junk(text, seconds):
            return
        self.lines.append('Someone: ' + text)
        self.pending.append(text)
        heard = ' '.join(self.pending[-4:])
        named = called(heard)
        followup = time.time() - self.spoke_at < 10
        self.log('[%s %.1fs, heard in %.2fs] %s' % (language, seconds, time.time() - started, text))
        if self.solo or named or followup:
            self.turn += 1
            if self.talking:
                self.out.put(('hush',))
            # "يا درويش،" then a breath: the question is coming, so he waits for it like a person would
            only_name = called(text) and len(re.findall(r'\w+', text)) <= 2 and len(self.pending) == 1
            threading.Thread(target=self.answer, daemon=True, args=(
                heard, 'ar' if re.search(r'[؀-ۿ]', heard) else 'en', self.turn, not (self.solo or named),
                1.4 if only_name else 0)).start()

    # ------------------------------------------------------------------ brain --
    def answer(self, text, language, turn, maybe_not_for_me, wait=0):
        if wait:
            time.sleep(wait)
            if turn != self.turn or self.in_speech:  # they went on talking: the next turn answers it all
                return
        self.hushed = False
        filler = random.choice(FILLERS[language])
        if not maybe_not_for_me and time.time() - self.filled > 5 and filler in self.cached:
            self.filled = time.time()  # a person makes a small sound at once while thinking
            self.out.put(('say', self.cached[filler], 24000, turn, 'thinking sound'))
        from nodelang.settings_owner import people_reply_instruction
        rows = [{'role': 'system', 'content': PERSONA.format(owner=self.job.get('owner') or 'the host') + '\n' + people_reply_instruction() + (
            ' Several people are in this meeting. The last line may not have been said to you: if it was not, reply '
            'with exactly SKIP.' if maybe_not_for_me else '')},
                {'role': 'user', 'content': 'The meeting so far:\n%s\n\nJust said: %s\n(Answer in %s.)' % (
                    '\n'.join(self.lines[-30:-1]) or '(nothing yet)', text, 'Egyptian Arabic' if language == 'ar' else 'English')}]
        said, buffer, quit, marks = [], [''], [], ['asked %.2fs' % (time.time() - self.ended)]

        def delta(piece):
            if turn != self.turn or quit:
                quit.append(1)
                raise _Cut
            if not buffer[0] and not said:
                marks.append('first token %.2fs' % (time.time() - self.ended))
            buffer[0] += piece
            while True:  # speak each clause as soon as it is complete (two words at least)
                cut = next((m for m in re.finditer(r'[.!?؟،,;:\n](?=\s|$)', buffer[0])
                            if len(buffer[0][:m.end()].split()) >= 2), None)
                if not cut and not said:  # the first words go out after four words: the voice's wait grows with length
                    cut = re.match(r'\s*(?:\S+\s+){4}', buffer[0])
                if not cut:
                    return
                clause, buffer[0] = buffer[0][:cut.end()].strip(), buffer[0][cut.end():]
                if clause.upper().startswith('SKIP'):
                    quit.append(1)
                    raise _Cut
                clause = spoken(clause)
                if clause:
                    said.append(clause)
                    self.pending.clear()
                    if len(said) == 1:
                        marks.append('first clause %.2fs' % (time.time() - self.ended))
                    self.speak(clause, turn)

        try:
            brain_call(self.job, rows, max_tokens=160, temperature=0.4, on_delta=delta,
                       timeout=float(self.job.get('model_timeout_s') or 20))
        except Exception as error:  # noqa: BLE001 - the meeting goes on; he says he lost the thread
            if quit or turn != self.turn:
                return
            if not said and not buffer[0].strip():  # the router's after-the-stream checks can fail on an answer he already has
                self.log('brain failed: %s' % str(error)[:200])
            if not maybe_not_for_me and not said and not buffer[0].strip():  # says so; never a silent vendor switch
                self.speak('معلش، الموديل اللي اتوافق عليه مش بيرد دلوقتي.' if language == 'ar'
                           else "Sorry, the model I'm approved to use isn't answering right now.", turn)
        rest = spoken(buffer[0])
        if rest and turn == self.turn and not rest.upper().startswith('SKIP'):
            said.append(rest)
            self.pending.clear()
            self.speak(rest, turn)
        if said and turn == self.turn:
            self.lines.append('%s (you): %s' % (NAME, ' '.join(said)))
            self.log('<< %s  [%s]' % (' '.join(said), ', '.join(marks)))
            self.spoke_at = time.time() + 3

    # ------------------------------------------------------------------- page --
    def click_any(self, page, names):
        for name in names:
            pattern = re.compile(name, re.I)
            for target in (page.get_by_role('button', name=pattern), page.get_by_role('link', name=pattern)):
                try:
                    if target.count() and target.first.is_visible():
                        target.first.click(timeout=float(self.job.get('click_ms') or 4000))
                        self.log('clicked ' + name)
                        return True
                except Exception:  # noqa: BLE001 - the page re-renders between the check and the click
                    continue
        return False

    def run(self):
        from playwright.sync_api import sync_playwright
        platform, address = platform_of(self.job['link'])
        rules = PLATFORMS[platform]
        self.log('joining %s meeting' % platform)
        self.ears_ready = threading.Event()
        threading.Thread(target=self.ears, daemon=True).start()
        self.voice_loop()
        threading.Thread(target=self.warm_brain, daemon=True).start()
        stop = Path(self.job['stop'])
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel='msedge', headless=True, args=[
                '--autoplay-policy=no-user-gesture-required', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'])
            context = browser.new_context(permissions=['microphone', 'camera'], viewport={'width': 1280, 'height': 800},
                                          user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
                                                     'Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0')
            sprite = Path(self.job.get('sprite') or '')
            if sprite.is_file():
                context.add_init_script("window.__sprite = 'data:image/png;base64,%s';" % base64.b64encode(sprite.read_bytes()).decode())
            context.add_init_script('window.__label = %s;' % json.dumps(self.job.get('label') or 'Darwish · درويش'))
            context.add_init_script(PAGE_JS)
            context.expose_function('__heard', self.frames.put)
            context.expose_function('__heardAt', self.heard_at)
            page = context.new_page()
            page.goto(address, wait_until='domcontentloaded')
            self.address = address
            page = self.join(page, context, rules, stop)
            if not page:
                return
            self.ears_ready.wait(120)
            page.evaluate('() => { window.__waveUntil = performance.now() + 4000; }')
            self.speak(self.job.get('greeting') or 'أهلاً، أنا درويش، الزميل الذكي بتاع آرك هب. سامعكم.', self.turn)
            checked = 0.0
            while not stop.exists():
                try:
                    while not self.out.empty():
                        order = self.out.get_nowait()
                        if order[0] == 'hush':
                            page.evaluate('() => window.__hush()')
                        elif order[3] == self.turn:
                            page.evaluate('([b, r]) => window.__say(b, r)', [order[1], order[2]])
                            if self.ended and order[3:] not in self.sounded:  # timed once per turn and kind
                                self.sounded.add(order[3:])
                                self.log('-- %s %.2fs after the turn ended' % (order[4], time.time() - self.ended))
                except Exception as error:  # noqa: BLE001 - the meeting page reloaded under him: rejoin, never die
                    page = self.rejoin(page, context, rules, stop, error)
                    if not page:
                        break
                    continue
                try:
                    self.talking = page.evaluate('() => window.__talking()')
                    self.current.value = self.turn  # the voice process drops clauses of an answer that was cut off
                    if time.time() - checked > 4:
                        checked = time.time()
                        count = page.evaluate(rules['count'])
                        if count and (count <= 2) != self.solo:
                            self.solo = count <= 2
                            self.log('%d in the meeting: %s' % (count, 'answers everything' if self.solo else 'answers when named'))
                        if re.search(r'you left the meeting|removed you|meeting has ended|the call ended|you have been removed',
                                     page.evaluate('() => document.body.innerText'), re.I):
                            self.log('the meeting ended')
                            break
                    page.wait_for_timeout(40)
                except Exception as error:  # noqa: BLE001 - same: a reload or a dropped connection
                    page = self.rejoin(page, context, rules, stop, error)
                    if not page:
                        break
            if stop.exists():  # leave properly, so no ghost Darwish stays in the meeting
                self.click_any(page, rules['leave'])
                page.wait_for_timeout(1500)
                self.click_any(page, ['^leave meeting$', '^leave$'])
                page.wait_for_timeout(1500)
                self.log('left the meeting')
            browser.close()

    def join(self, page, context, rules, stop):
        """Name, join, wait in the lobby, open the roster. The meeting page, or None when he could not get in."""
        joined, named, deadline = False, False, time.time() + 180
        while not joined and time.time() < deadline and not stop.exists():
            page.wait_for_timeout(1200)
            if context.pages[-1] is not page:  # "Continue on this browser" can open the web meeting in a new tab
                page = context.pages[-1]
            self.click_any(page, rules['pre'])
            box = page.locator(rules['name'])
            if not named and box.count() and box.first.is_visible():
                box.first.fill(self.job.get('name') or NAME)
                named = True
                self.log('name typed')
            if named and self.click_any(page, rules['join']):
                joined = True
        if not joined:
            page.screenshot(path=str(self.log_path.with_suffix('.png')))
            self.log('could not find the join button; the page is in %s' % self.log_path.with_suffix('.png').name)
            return None
        page.wait_for_timeout(4000)
        while re.search(rules['lobby'], page.evaluate('() => document.body.innerText'), re.I) and not stop.exists():
            page.wait_for_timeout(1000)  # someone has to let him in
        self.log('in the meeting')
        page.wait_for_timeout(2500)
        self.click_any(page, rules.get('after', []))
        self.click_any(page, rules['people'])  # the roster stays open in his hidden window for the head count
        return page

    def rejoin(self, page, context, rules, stop, error):
        self.log('the meeting page reloaded (%s); joining again' % str(error).splitlines()[0][:90])
        try:
            page = context.pages[-1]
            page.wait_for_timeout(3000)
            if not page.locator(rules['name']).count():
                page.goto(self.address, wait_until='domcontentloaded')
            return self.join(page, context, rules, stop)
        except Exception as again:  # noqa: BLE001 - reported; he leaves rather than looping on a dead page
            self.log('could not join again: %s' % str(again).splitlines()[0][:120])
            return None

    def heard_at(self, samples, rate):
        import numpy as np
        audio = np.asarray(samples, dtype=np.float32)
        audio = np.interp(np.arange(0, len(audio), rate / 48000), np.arange(len(audio)), audio)  # ears take 48 kHz
        self.frames.put(base64.b64encode((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes()).decode())

    def warm_brain(self):
        """The router's first call in a process takes ~15 s (imports, catalogue); pay it before anyone talks."""
        try:
            brain_call(self.job, [{'role': 'user', 'content': 'Say OK.'}], max_tokens=20)
            self.log('brain ready')
        except Exception as error:  # noqa: BLE001 - reported; the first real turn tries again
            self.log('brain warm-up failed: %s' % str(error)[:160])


if __name__ == '__main__':
    Path(JOB['stop']).unlink(missing_ok=True)  # a stop left over from an earlier meeting is not for this one
    Path(JOB['pid']).write_text(str(os.getpid()), encoding='utf-8')
    try:
        Darwish(JOB).run()
    except Exception as failure:  # noqa: BLE001 - the reason goes to the meeting log the node shows
        Darwish(JOB).log('stopped: %r' % failure)
        raise
    finally:
        Path(JOB['pid']).unlink(missing_ok=True)
        Path(JOB['stop']).unlink(missing_ok=True)
