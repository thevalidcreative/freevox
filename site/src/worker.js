// Runs the voice model off the main thread, so the page stays responsive.
import { env } from '@huggingface/transformers';
import { KokoroTTS } from 'kokoro-js';

const wasm = env.backends.onnx.wasm;
wasm.wasmPaths = new URL('/ort/', self.location.origin).href;
if (self.crossOriginIsolated) wasm.numThreads = Math.min(8, Math.max(1, navigator.hardwareConcurrency || 1)); // the default uses half the cores, up to 4
let model, current = 0;

const load = () => model ??= KokoroTTS.from_pretrained('onnx-community/Kokoro-82M-v1.0-ONNX', {
  dtype: 'q8', device: 'wasm',
  progress_callback: p => { if (p.status === 'progress' && p.file.endsWith('.onnx')) postMessage({ type: 'loading', done: p.loaded, total: p.total }); },
}).catch(e => { model = undefined; throw e; });

onmessage = async ({ data }) => {
  current = data.id;
  if (data.type === 'stop') return;
  const { id, chunks, voice, speed } = data;
  try {
    const tts = await load();
    postMessage({ type: 'ready', id });
    for (let i = 0; i < chunks.length; i++) {
      if (current !== id) return;
      const { audio, sampling_rate: rate } = await tts.generate(chunks[i], { voice, speed });
      if (current !== id) return;
      postMessage({ type: 'audio', id, audio, rate, done: i + 1, total: chunks.length }, [audio.buffer]);
      await new Promise(r => setTimeout(r)); // lets a stop message in
    }
    postMessage({ type: 'done', id });
  } catch (e) {
    console.error(e);
    postMessage({ type: 'error', id });
  }
};
