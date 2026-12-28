import './style.css';

const $ = id => document.getElementById(id);
const VOICES = {
  'American women': 'af_heart af_bella af_nicole af_aoede af_kore af_sarah af_nova af_sky af_alloy af_jessica af_river',
  'American men': 'am_michael am_fenrir am_puck am_echo am_eric am_liam am_onyx am_adam am_santa',
  'British women': 'bf_emma bf_isabella bf_alice bf_lily',
  'British men': 'bm_george bm_fable bm_lewis bm_daniel',
};
const MAX = 2000, EXAMPLES = [
  ['Story', 'The lighthouse had been dark for eleven years. So when the beam swept across the bay that night, the whole village stopped to look up.'],
  ['Advert', 'Fresh bread, baked before sunrise. Come early, bring a friend, and leave the diet at the door.'],
  ['Lesson', 'Sound is a wave. When something vibrates, it pushes the air around it, and that push travels all the way to your ear.'],
];

for (const [group, ids] of Object.entries(VOICES)) {
  const g = document.createElement('optgroup');
  g.label = group;
  for (const id of ids.split(' ')) g.append(new Option(id[3].toUpperCase() + id.slice(4), id));
  $('voice').append(g);
}
const text = $('text');
const count = () => { $('count').textContent = `${text.value.length.toLocaleString()} of ${MAX.toLocaleString()}`; };
text.maxLength = MAX; text.value = EXAMPLES[0][1]; text.oninput = count; count();
for (const [name, t] of EXAMPLES) {
  const b = document.createElement('button');
  Object.assign(b, { type: 'button', className: 'chip', textContent: name, onclick: () => { text.value = t; count(); } });
  $('examples').append(b);
}
$('speed').oninput = () => { $('speedOut').textContent = `${+$('speed').value}×`; };

// Sentences are grouped to about 200 characters. The first stays alone, so sound starts sooner.
function split(t) {
  const out = [];
  for (let s of t.replace(/\s+/g, ' ').match(/.+?(?:[.!?…]+["'”’)]*(?=\s|$)|$)/g) || []) {
    s = s.trim();
    while (s.length > 250) { const cut = Math.max(s.lastIndexOf(', ', 249) + 1, 0) || Math.max(s.lastIndexOf(' ', 249), 0) || 249; out.push(s.slice(0, cut).trim()); s = s.slice(cut).trim(); }
    if (out.length > 1 && out.at(-1).length + s.length < 200) out[out.length - 1] += ' ' + s;
    else if (s) out.push(s);
  }
  return out.filter(s => /[\p{L}\p{N}]/u.test(s));
}

function wav(parts, rate) {
  const n = parts.reduce((a, p) => a + p.length, 0), v = new DataView(new ArrayBuffer(44 + n * 2));
  const str = (o, s) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  str(0, 'RIFF'); v.setUint32(4, 36 + n * 2, true); str(8, 'WAVEfmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); str(36, 'data'); v.setUint32(40, n * 2, true);
  let o = 44;
  for (const p of parts) for (const x of p) { v.setInt16(o, Math.max(-1, Math.min(1, x)) * 32767, true); o += 2; }
  return new Blob([v], { type: 'audio/wav' });
}

let worker, ctx, id = 0, busy = false, parts = [], rate = 24000, playAt = 0, url;
let sizes = [], began = 0, playing = false; // for deciding when playback can start without gaps later
const say = (msg, bad) => { $('status').textContent = msg; $('status').classList.toggle('bad', !!bad); };
const bar = p => { $('bar').hidden = p == null; if (p != null) $('bar').value = p; };
function idle() { busy = false; $('go').textContent = 'Generate speech'; $('go').classList.remove('stop'); bar(null); }

function start() {
  const chunks = split(text.value);
  if (!chunks.length) { say('Type something to hear first.', true); text.focus(); return; }
  ctx?.close(); ctx = new AudioContext(); playAt = 0; parts = []; playing = false; began = 0; sizes = chunks.map(c => c.length);
  $('result').hidden = true; $('player').pause();
  busy = true; $('go').textContent = 'Stop'; $('go').classList.add('stop'); say('Getting ready…'); bar(0);
  if (!worker) {
    worker = new Worker(new URL('./worker.js', import.meta.url), { type: 'module' });
    worker.onmessage = receive;
    worker.onerror = () => { worker = null; if (busy) { idle(); say("The voice couldn't start in this browser. Try an up-to-date Chrome, Edge, Firefox or Safari.", true); } };
  }
  worker.postMessage({ type: 'speak', id: ++id, chunks, voice: $('voice').value, speed: +$('speed').value });
}

function schedule(samples) {
  const b = ctx.createBuffer(1, samples.length, rate); b.copyToChannel(samples, 0);
  const s = ctx.createBufferSource(); s.buffer = b; s.connect(ctx.destination);
  playAt = Math.max(playAt, ctx.currentTime + 0.05); s.start(playAt); playAt += b.duration;
}

function receive({ data: m }) {
  if (m.type === 'ready') { if (m.id === id && busy) { began = performance.now(); say('Making your speech…'); bar(0); } return; }
  if (m.type === 'loading') { if (busy) { const mb = x => Math.round(x / 1e6); say(`Downloading the voice, first time only: ${mb(m.done)} of ${mb(m.total)} MB`); bar(m.done / m.total); } return; }
  if (m.id !== id || !busy) return;
  if (m.type === 'error') { idle(); say('Something went wrong. Check your connection and try again.', true); return; }
  if (m.type === 'audio') {
    parts.push(m.audio); rate = m.rate; bar(m.done / m.total);
    const sum = a => a.reduce((x, y) => x + y, 0);
    const left = sum(sizes.slice(m.done)) / sum(sizes.slice(0, m.done)) * (performance.now() - began) / 1000; // seconds of work to go
    if (playing) schedule(m.audio);
    else if (m.done === m.total || sum(parts.map(p => p.length)) / rate > left * 1.15) { playing = true; parts.forEach(schedule); }
    say(playing ? 'Speaking.' : `Making your speech: part ${m.done} of ${m.total}. It plays as soon as it can run without gaps.`);
    return;
  }
  if (url) URL.revokeObjectURL(url);
  url = URL.createObjectURL(wav(parts, rate));
  $('player').src = $('save').href = url; $('result').hidden = false; idle();
  say(`Ready: ${(parts.reduce((a, p) => a + p.length, 0) / rate).toFixed(1)} seconds of audio.`);
}

$('player').onplay = () => { ctx?.close(); ctx = null; }; // never two at once
$('go').onclick = () => {
  if (!busy) return start();
  worker?.postMessage({ type: 'stop', id: ++id }); ctx?.close(); ctx = null; idle(); say('Stopped.');
};
$('copy').onclick = async () => { await navigator.clipboard.writeText($('cmd').textContent); $('copy').textContent = 'Copied'; setTimeout(() => { $('copy').textContent = 'Copy'; }, 2000); };
