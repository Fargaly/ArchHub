// The CPU-bound half of hearing a voice note (D-071): decrypt, Ogg/Opus decode in WASM and 16 kHz resample.
// It runs in a worker thread so the bridge's own thread keeps the time budget and can stop it with
// worker.terminate() (voice.mjs prepareInWorker); a synchronous parse or WASM loop cannot outlast that.
import { parentPort, workerData } from 'node:worker_threads';
import { decodeOgg, decryptMedia, wav16k } from './voice.mjs';

const { file, mediaKey, maxSeconds, decoderModule } = workerData;
// decoderModule: tests name a stand-in decoder; the bridge uses ogg-opus-decoder.
const Decoder = decoderModule ? (await import(decoderModule)).OggOpusDecoder : undefined;
const decoded = await decodeOgg(decryptMedia(Buffer.from(file), mediaKey), { maxSeconds, Decoder });
const wav = wav16k(decoded.channelData, decoded.sampleRate);
parentPort.postMessage(wav, [wav.buffer]);
