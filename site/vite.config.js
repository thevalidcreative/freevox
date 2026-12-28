import { readFileSync } from 'node:fs';
import { defineConfig } from 'vite';

// Preview with the same headers that Vercel sends, so problems show up before deploying.
const headers = Object.fromEntries(JSON.parse(readFileSync('vercel.json')).headers[0].headers.map(h => [h.key, h.value]));
export default defineConfig({ worker: { format: 'es' }, build: { target: 'es2022', chunkSizeWarningLimit: 3000 }, preview: { headers } });
