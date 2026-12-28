// Serves the speech runtime from our own domain instead of a CDN.
import { cpSync, mkdirSync, readdirSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname } from 'node:path';

const dist = dirname(createRequire(createRequire(import.meta.url).resolve('kokoro-js')).resolve('@huggingface/transformers'));
mkdirSync('public/ort', { recursive: true });
const files = readdirSync(dist).filter(f => /^ort-wasm.*\.(wasm|mjs)$/.test(f));
if (!files.length) throw new Error(`No ONNX Runtime files in ${dist}`);
for (const f of files) cpSync(`${dist}/${f}`, `public/ort/${f}`);
console.log('Copied', files.join(', '));
