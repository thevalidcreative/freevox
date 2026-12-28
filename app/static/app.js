import { h, api, toast, act, clock, when, btn, field, options, glyph, dialog, confirmDelete, dropzone } from './lib.js';

const root = document.getElementById('root');
const S = { user: null, config: null, voices: [], page: 0 };
const saved = (k, v) => { try { if (v === undefined) return localStorage.getItem('fv_' + k); localStorage.setItem('fv_' + k, v); } catch { return null; } };
const voice = id => S.voices.find(v => v.id === id);
const loadVoices = async () => { S.voices = await api('/api/voices'); };
const langs = v => v.languages.length > 2 ? `${v.languages.length} languages` : v.languages.map(l => S.config.languages[l]).join(', ');
const speaks = (v, lang) => v.languages.includes(lang) || (lang?.startsWith('en') && v.languages.some(l => l.startsWith('en')));

// ---------- player ----------
const audio = h('audio', { controls: true });
const nowPlaying = h('div', { className: 'title' });
const player = h('div', { className: 'player', hidden: true, role: 'region', 'aria-label': 'Player' }, nowPlaying, audio, btn('Close', () => { audio.pause(); player.hidden = true; }, 'tiny'));
function play(url, title, at) {
  player.hidden = false; nowPlaying.textContent = title;
  audio.src = url;
  if (at != null) audio.addEventListener('loadedmetadata', () => { audio.currentTime = at; }, { once: true });
  audio.play().catch(e => { if (e.name === 'NotSupportedError') toast("That audio can't be played yet. Try again in a moment."); });
}
const playVoice = (v, lang) => play(`/api/voices/${v.id}/preview${lang && v.languages.includes(lang) ? '?language=' + lang : ''}`, v.name);
const playBtn = (label, fn) => btn('▶', fn, 'icon', { 'aria-label': label, title: label });

// ---------- voice picking ----------
function voiceGrid({ onpick, chosen, lang, onremove }) {
  const q = h('input', { type: 'search', placeholder: 'Search voices', 'aria-label': 'Search voices' });
  const l = options(h('select', { 'aria-label': 'Language' }), [['', 'Any language'], ...Object.entries(S.config.languages)], lang || '');
  const k = options(h('select', { 'aria-label': 'Type' }), [['', 'All types'], ['mine', 'My voices'], ['female', 'Female'], ['male', 'Male'], ['Turbo', 'Turbo (fastest)']]);
  const grid = h('div', { className: 'voices' });
  const draw = () => {
    const list = S.voices.filter(v => v.name.toLowerCase().includes(q.value.trim().toLowerCase()) && (!l.value || v.languages.includes(l.value))
      && (!k.value || (k.value === 'mine' ? v.kind !== 'library' : v.gender === k.value || v.model === k.value)));
    grid.replaceChildren(...list.map(v => {
      const info = h('div', { className: 'grow' }, h('div', { className: 'name' }, v.name), h('div', { className: 'soft small' }, v.kind === 'cloned' ? 'Clone, English' : v.kind === 'designed' ? 'Designed, ' + langs(v) : `${langs(v)}`));
      const main = onpick ? h('button', { type: 'button', className: 'voice grow' + (v.id === chosen ? ' chosen' : ''), onclick: () => onpick(v) }, glyph(v.id), info)
        : h('div', { className: 'voice grow' }, glyph(v.id), info, playBtn(`Hear ${v.name}`, () => playVoice(v, l.value)), onremove && v.kind !== 'library' && btn('Delete', () => onremove(v), 'tiny bad'));
      return onpick ? h('div', { className: 'row', style: 'flex-wrap:nowrap;gap:.4rem' }, main, playBtn(`Hear ${v.name}`, () => playVoice(v, l.value))) : main;
    }));
    if (!list.length) grid.replaceChildren(h('p', { className: 'empty' }, k.value === 'mine' ? "You haven't made a voice yet. Clone or design one on the Voices page." : 'No voices match. Try a different search or filter.'));
  };
  [q, l, k].forEach(e => e.addEventListener('input', draw)); draw();
  return h('div', {}, h('div', { className: 'filters' }, q, l, k), grid);
}

function voicePicker(id, { lang, onchange } = {}) {
  let v = voice(id) || voice('af_heart');
  const slot = h('div');
  const draw = () => slot.replaceChildren(h('button', { type: 'button', className: 'voice', 'aria-label': `Voice: ${v.name}. Change`, onclick: () => {
    const d = dialog('Choose a voice', voiceGrid({ chosen: v.id, lang, onpick: x => { v = x; draw(); onchange?.(v); d.close(); } }));
  } }, glyph(v.id), h('div', { className: 'grow' }, h('div', { className: 'name' }, v.name), h('div', { className: 'soft small' }, langs(v))), h('span', { className: 'soft small' }, 'Change')));
  draw();
  return { el: slot, get value() { return v; } };
}

// ---------- jobs ----------
const KINDS = { tts: 'Speech', studio: 'Studio', transcript: 'Transcript', isolation: 'Isolated voice', voice_change: 'Voice change', dub_draft: 'Dub draft', dub: 'Dub' };
const busy = g => g.status === 'queued' || g.status === 'running';

function jobRow(g, { ondone, ongone } = {}) {
  const el = h('div', { className: 'job' }), page = S.page;
  const url = `/api/generations/${g.id}`;
  const draw = () => {
    const meta = [KINDS[g.kind], g.params.voice, g.duration && clock(g.duration), when(g.created_at)].filter(Boolean).join(' · ');
    el.replaceChildren(
      h('div', { className: 'row' },
        g.media === 'audio' && playBtn(`Play ${g.title}`, () => play(`${url}/media`, g.title)),
        h('div', { className: 'grow' }, h('div', { className: 'title', title: g.title }, g.title), h('div', { className: 'soft small num' }, meta)),
        g.kind === 'transcript' && g.status === 'done' && btn('Open', () => { location.hash = '#/transcribe/' + g.id; }, 'tiny'),
        g.kind === 'dub_draft' && g.status === 'done' && btn('Open', () => { location.hash = '#/dub/' + g.id; }, 'tiny'),
        g.status === 'done' && g.media && h('a', { className: 'btn tiny', href: `${url}/media?download=true` }, g.media === 'video' ? 'MP4' : 'MP3'),
        g.status === 'done' && g.media === 'audio' && h('a', { className: 'btn tiny', href: `${url}/media?format=wav` }, 'WAV'),
        busy(g) ? btn('Cancel', act(() => api(`${url}/cancel`, { method: 'POST' })), 'tiny')
          : btn('Delete', () => confirmDelete('this item', async () => { await api(url, { method: 'DELETE' }); el.remove(); ongone?.(); }), 'tiny bad')),
      busy(g) ? h('div', {}, h('div', { className: 'bar', role: 'progressbar', 'aria-valuenow': Math.round(g.progress * 100), 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-label': 'Progress' }, h('i', { style: `width:${Math.max(3, g.progress * 100)}%` })),
        h('div', { className: 'soft small num' }, g.status === 'queued' ? 'Waiting to start' : `${g.step || 'Working'}, ${Math.round(g.progress * 100)}%`)) : '',
      g.status === 'error' ? h('div', { className: 'err' }, g.error) : g.status === 'cancelled' ? h('div', { className: 'soft small' }, 'Cancelled') : '',
      g.media === 'video' && g.status === 'done' ? h('video', { controls: true, preload: 'metadata', src: `${url}/media` }) : '');
  };
  const poll = async () => {
    if (S.page !== page) return;
    try { const n = await api(url); const change = n.progress !== g.progress || n.status !== g.status || n.step !== g.step; g = n; if (change) draw(); if (!busy(g)) { ondone?.(g); return; } } catch (e) { if (e.status === 404) return; }
    setTimeout(poll, 700);
  };
  draw(); if (busy(g)) setTimeout(poll, 300);
  return el;
}

function results(kinds, emptyText) {
  const box = h('div', { className: 'card' }), page = S.page;
  const none = () => { if (!box.querySelector('.job')) box.replaceChildren(h('p', { className: 'empty', style: 'margin:0' }, emptyText)); };
  Promise.all(kinds.map(k => api(`/api/generations?kind=${k}&limit=15`))).then(r => {
    if (S.page !== page) return;
    box.append(...r.flat().sort((a, b) => b.created_at - a.created_at).slice(0, 15).map(g => jobRow(g, { ongone: none }))); none();
  }).catch(e => toast(e.message));
  return { el: h('section', { style: 'margin-top:1.75rem' }, h('h2', {}, 'Recent'), box),
    async add(id, opt = {}) { const g = await api('/api/generations/' + id); box.querySelector('.empty')?.remove(); box.prepend(jobRow(g, { ongone: none, ...opt })); return g; } };
}
const page = (title, intro, ...body) => [h('header', {}, h('h1', {}, title), intro && h('p', { className: 'soft', style: 'margin:0' }, intro)), ...body];

// ---------- pages ----------
function speechPage() {
  const list = results(['tts'], 'Speech you generate shows up here.');
  const text = h('textarea', { className: 'big', placeholder: 'Type or paste what you want to hear…', 'aria-label': 'Text to speak', value: saved('draft') || '' });
  const count = h('span', { className: 'soft small num' });
  const lang = h('select'), langField = field('Language', lang);
  const speed = h('input', { type: 'range', min: .5, max: 2, step: .05, value: 1 }), speedOut = h('span', { className: 'num' }, '1×');
  speed.oninput = () => { speedOut.textContent = `${+speed.value}×`; };
  const setLangs = v => { options(lang, v.languages.map(l => [l, S.config.languages[l]])); langField.hidden = v.languages.length < 2; };
  const pick = voicePicker(saved('voice'), { onchange: v => { saved('voice', v.id); setLangs(v); } });
  setLangs(pick.value);
  const tally = () => { count.textContent = `${text.value.length.toLocaleString()} of ${S.config.max_chars.toLocaleString()} characters`; saved('draft', text.value); };
  text.oninput = tally; tally();
  const go = act(async () => {
    const { id } = await api('/api/speech', { json: { voice_id: pick.value.id, text: text.value, language: lang.value, speed: +speed.value } });
    const g = await list.add(id);
    play(`/api/generations/${id}/media`, g.title); // starts while the rest is still being made
  });
  text.onkeydown = e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) go(); };
  return page('Text to speech', null, h('div', { className: 'two' },
    h('div', { className: 'card' }, text, h('div', { className: 'row', style: 'justify-content:space-between;margin-top:.75rem' }, count,
      btn('Add a 1 s pause', () => { text.setRangeText(' <break time="1s"/> ', text.selectionStart, text.selectionEnd, 'end'); text.focus(); tally(); }, 'tiny'))),
    h('div', { className: 'card stack' }, field('Voice', pick.el), langField, h('label', { className: 'field' }, h('span', { className: 'row', style: 'justify-content:space-between;font-size:inherit;font-weight:inherit' }, 'Speed', speedOut), speed),
      btn('Generate speech', go, 'main'))), list.el);
}

function voicesPage() {
  const holder = h('div');
  const draw = () => holder.replaceChildren(voiceGrid({ onremove: v => confirmDelete(v.name, async () => { await api('/api/voices/' + v.id, { method: 'DELETE' }); await loadVoices(); draw(); }) }));
  draw();
  const after = async (v, d) => { await loadVoices(); draw(); d.close(); toast(`${v.name} is ready to use.`); playVoice(v); };
  return page('Voices', `${S.voices.length} voices, all free to use.`,
    h('div', { className: 'row', style: 'margin-bottom:1.25rem' }, btn('Clone a voice', () => cloneDialog(after), 'main'), btn('Design a voice', () => designDialog(after))), holder);
}

function cloneDialog(after) {
  const files = [], list = h('div', { className: 'stack', style: 'gap:.35rem' });
  const draw = () => list.replaceChildren(...files.map((f, i) => h('div', { className: 'row' }, h('span', { className: 'grow small' }, f.name), btn('Remove', () => { files.splice(i, 1); draw(); }, 'tiny'))));
  const name = h('input', { type: 'text', maxLength: 60, required: true }), ok = h('input', { type: 'checkbox', required: true }), clean = h('input', { type: 'checkbox' });
  const go = h('button', { className: 'btn main', type: 'submit' }, 'Create voice');
  const d = dialog('Clone a voice', h('form', { className: 'stack', onsubmit: act(async () => {
    if (!files.length) throw new Error('Add a recording first.');
    const form = new FormData(); files.forEach(f => form.append('files', f)); form.append('name', name.value); form.append('consent', ok.checked); form.append('remove_background_noise', clean.checked);
    go.textContent = 'Creating…';
    try { await after(await api('/api/voices/clone', { form }), d); } finally { go.textContent = 'Create voice'; }
  }) }, h('p', { style: 'margin:0' }, 'Use 10 to 15 seconds of one person speaking clearly, with no music. Cloned voices speak English.'),
    dropzone({ multiple: true, onfile: f => { if (files.length < 5) files.push(f); draw(); } }), list, field('Name', name),
    h('label', { className: 'check' }, clean, h('span', {}, 'Remove background noise first')),
    h('label', { className: 'check' }, ok, h('span', {}, 'This is my voice, or the speaker gave me permission to clone it.')), go), true);
}

function designDialog(after) {
  const pool = S.voices.filter(v => v.kind === 'library' && v.model === 'Studio' && v.languages[0] !== 'zh');
  const name = h('input', { type: 'text', maxLength: 60, required: true });
  const lang = options(h('select'), Object.entries(S.config.languages).filter(([k]) => k !== 'zh' && k !== 'ko'));
  const parts = [['af_heart', 60], ['bm_george', 40], ['', 30]].map(([id, w]) => {
    const sel = options(h('select', { 'aria-label': 'Voice to blend' }), [['', 'None'], ...pool.map(v => [v.id, `${v.name} (${S.config.languages[v.languages[0]]})`])], id);
    return { sel, amt: h('input', { type: 'range', min: 5, max: 100, step: 5, value: w, 'aria-label': 'Amount' }) };
  });
  const mix = () => { const m = {}; parts.forEach(p => { if (p.sel.value) m[p.sel.value] = (m[p.sel.value] || 0) + +p.amt.value; }); if (Object.keys(m).length < 2) throw new Error('Choose at least two different voices.');
    const total = Object.values(m).reduce((a, b) => a + b); return Object.fromEntries(Object.entries(m).map(([k, v]) => [k, v / total * 100])); };
  const d = dialog('Design a voice', h('form', { className: 'stack', onsubmit: act(async () => after(await api('/api/voices/blend', { json: { mix: mix(), name: name.value, language: lang.value } }), d)) },
    h('p', { style: 'margin:0' }, 'Blend two or three voices into a new one. The sliders set how much of each you hear.'),
    ...parts.map(p => h('div', { style: 'display:grid;grid-template-columns:1.4fr 1fr;gap:.75rem;align-items:center' }, p.sel, p.amt)), field('Speaks', lang), field('Name', name),
    h('div', { className: 'row' }, btn('Listen', act(async () => play(URL.createObjectURL(await api('/api/voices/blend/preview', { json: { mix: mix(), language: lang.value } })), 'New voice'))), h('button', { className: 'btn main', type: 'submit' }, 'Save voice'))), true);
}

function uploadPage({ title, intro, kinds, empty, controls, url, form, label, ondone }) {
  const list = results(kinds, empty);
  let file; const chosen = h('div', { className: 'row', hidden: true });
  const go = btn(label, act(async () => {
    const f = new FormData(); f.append('file', file); form(f);
    const { id } = await api(url, { form: f }); await list.add(id, { ondone: g => g.status === 'done' && ondone?.(g) });
  }), 'main', { disabled: true });
  const zone = dropzone({ onfile: f => {
    if (f.size > S.config.max_upload_mb * 1e6) return toast(`Files can be at most ${S.config.max_upload_mb} MB.`);
    file = f; go.disabled = false; chosen.hidden = false;
    chosen.replaceChildren(h('strong', { className: 'grow' }, f.name), playBtn('Play the original', () => play(URL.createObjectURL(f), f.name)));
  }, hint: `Drop audio or video here, up to ${S.config.max_audio_minutes} minutes, or` });
  return page(title, intro, h('div', { className: 'two' }, h('div', { className: 'stack' }, zone, chosen), h('div', { className: 'card stack' }, controls, go)), list.el);
}
const spoken = () => options(h('select'), [['', 'Detect automatically'], ...Object.entries({ en: 'English', es: 'Spanish', fr: 'French', de: 'German', it: 'Italian', pt: 'Portuguese', nl: 'Dutch', pl: 'Polish', ru: 'Russian', uk: 'Ukrainian', tr: 'Turkish', ar: 'Arabic', hi: 'Hindi', ur: 'Urdu', bn: 'Bengali', id: 'Indonesian', vi: 'Vietnamese', th: 'Thai', zh: 'Chinese', ja: 'Japanese', ko: 'Korean', sw: 'Swahili', yo: 'Yoruba', ha: 'Hausa' })]);
const howMany = () => options(h('select'), [['0', 'Detect automatically'], ...[1, 2, 3, 4, 5, 6, 7, 8].map(n => [n, n])]);

function transcribePage(id) {
  if (id) return transcriptView(id);
  const lang = spoken(), n = howMany(), who = h('input', { type: 'checkbox', checked: true });
  return uploadPage({ title: 'Transcribe', intro: 'Turn recordings into text and subtitles, with a label for each speaker.', kinds: ['transcript'], empty: 'Your transcripts show up here.',
    url: '/api/transcripts', label: 'Transcribe', controls: [field('Spoken language', lang), h('label', { className: 'check' }, who, h('span', {}, 'Label speakers')), field('Number of speakers', n)],
    form: f => { f.append('language', lang.value); f.append('speakers', who.checked); f.append('num_speakers', n.value); }, ondone: g => { location.hash = '#/transcribe/' + g.id; } });
}
async function transcriptView(id) {
  const g = await api('/api/generations/' + id), r = g.result;
  if (!r) throw new Error('That transcript is not ready.');
  const plain = r.segments.map(s => (r.speakers > 1 ? `Speaker ${s.speaker + 1}: ` : '') + s.text).join('\n');
  return page(g.title, [clock(g.duration), r.speakers > 1 && `${r.speakers} speakers`, !r.exact_timing && 'timings are approximate for this language'].filter(Boolean).join(' · '),
    h('div', { className: 'row', style: 'margin-bottom:1rem' }, btn('Copy text', act(async () => { await navigator.clipboard.writeText(plain); toast('Copied.'); })), ...['txt', 'srt', 'vtt', 'json'].map(f => h('a', { className: 'btn', href: `/api/generations/${id}/transcript.${f}` }, f.toUpperCase())), h('a', { href: '#/transcribe' }, 'All transcripts')),
    h('div', { className: 'card' }, r.segments.map(s => h('div', { className: 'seg' }, h('span', { className: 'soft num' }, clock(s.start)), h('span', { className: 'soft' }, r.speakers > 1 ? `Speaker ${s.speaker + 1}` : ''), h('div', {}, s.text)))));
}

function changerPage() {
  const pick = voicePicker(saved('voice'));
  return uploadPage({ title: 'Voice changer', intro: 'Keeps your words and timing, and says them in another voice. The new voice uses its own expression, not yours.', kinds: ['voice_change'], empty: 'Changed recordings show up here.',
    url: '/api/voice-changes', label: 'Change voice', controls: [field('New voice', pick.el)], form: f => f.append('voice_id', pick.value.id) });
}
function isolatePage() {
  const mode = options(h('select'), [['noise', 'Background noise'], ['music', 'Music']]);
  return uploadPage({ title: 'Voice isolator', intro: 'Keep the voice and remove everything else.', kinds: ['isolation'], empty: 'Cleaned recordings show up here.',
    url: '/api/isolations', label: 'Isolate voice', controls: [field('What to remove', mode, 'Music takes longer: roughly as long as the recording on a small computer.')], form: f => f.append('mode', mode.value) });
}

function dubPage(id) {
  if (id) return dubView(id);
  const target = options(h('select'), Object.entries(S.config.languages), 'en'), lang = spoken(), n = howMany();
  return uploadPage({ title: 'Dubbing', intro: 'Replace the speech in a video or recording with another language, keeping music and background sound.', kinds: ['dub_draft', 'dub'], empty: 'Your dubs show up here.',
    url: '/api/dubs', label: 'Start dub', controls: [field('Dub into', target, 'You get a draft translation to check before the dub is made.'), field('Spoken language', lang), field('Number of speakers', n)],
    form: f => { f.append('target', target.value); f.append('language', lang.value); f.append('num_speakers', n.value); }, ondone: g => { location.hash = '#/dub/' + g.id; } });
}
async function dubView(id) {
  const g = await api('/api/generations/' + id), r = g.result;
  if (!r) throw new Error('That dub is not ready.');
  const fits = S.voices.filter(v => v.kind === 'library' && speaks(v, r.target));
  const picks = Array.from({ length: Math.max(1, ...r.segments.map(s => s.speaker + 1)) }, (_, i) => voicePicker(fits[i % fits.length].id, { lang: r.target }));
  const bed = h('input', { type: 'checkbox', checked: true }), out = h('div', { className: 'card', hidden: true, style: 'margin-top:1rem' });
  const rows = r.segments.map(s => ({ s, t: h('textarea', { rows: 2, value: s.text, 'aria-label': `Translation at ${clock(s.start)}`, lang: r.target }) }));
  return page(g.title, r.translated ? 'Check the wording, choose voices, then create the dub.' : `Write the ${S.config.languages[r.target]} translation for each line, choose voices, then create the dub.`,
    h('div', { className: 'two' }, h('div', { className: 'card' }, rows.map(({ s, t }) => h('div', { className: 'seg' }, h('span', { className: 'soft num' }, clock(s.start)), h('span', { className: 'soft' }, picks.length > 1 ? `Speaker ${s.speaker + 1}` : ''), h('div', {}, s.source && h('div', { className: 'soft small', style: 'margin-bottom:.35rem' }, s.source), t)))),
      h('div', { className: 'card stack' }, picks.map((p, i) => field(picks.length > 1 ? `Speaker ${i + 1}` : 'Voice', p.el)), h('label', { className: 'check' }, bed, h('span', {}, 'Keep music and background sound')),
        btn('Create dub', act(async () => { const { id: n } = await api(`/api/dubs/${id}/render`, { json: { segments: rows.map(({ s, t }) => ({ start: s.start, end: s.end, speaker: s.speaker, text: t.value })), voices: picks.map(p => p.value.id), keep_background: bed.checked } });
          out.hidden = false; out.prepend(jobRow(await api('/api/generations/' + n))); out.scrollIntoView({ behavior: 'smooth', block: 'center' }); }), 'main'), h('a', { href: '#/dub' }, 'All dubs'))), out);
}

async function studioPage(id) {
  if (id) return projectView(id);
  const list = await api('/api/projects');
  const make = act(async () => { const { id } = await api('/api/projects', { json: { blocks: [{ voice_id: saved('voice') || 'af_heart', text: '' }] } }); location.hash = '#/studio/' + id; });
  return page('Studio', 'Build audiobooks, podcasts and dialogue with a different voice for each part.', h('div', { className: 'row', style: 'margin-bottom:1rem' }, btn('New project', make, 'main')),
    h('div', { className: 'card' }, list.length ? list.map(p => { const el = h('div', { className: 'job row' }, h('div', { className: 'grow' }, h('a', { className: 'title', href: '#/studio/' + p.id }, p.title), h('div', { className: 'soft small' }, `${p.blocks} ${p.blocks === 1 ? 'part' : 'parts'} · ${when(p.updated_at)}`)),
      btn('Delete', () => confirmDelete(p.title, async () => { await api('/api/projects/' + p.id, { method: 'DELETE' }); el.remove(); }), 'tiny bad')); return el; }) : h('p', { className: 'empty', style: 'margin:0' }, 'No projects yet. Start one, then write parts or paste a script.')));
}
async function projectView(id) {
  const p = await api('/api/projects/' + id), here = S.page;
  const list = h('div'), state = h('span', { className: 'soft small' }, 'Saved'), out = h('div', { className: 'card', hidden: true, style: 'margin-top:1rem' });
  const title = h('input', { type: 'text', value: p.title, maxLength: 120, 'aria-label': 'Project title', style: 'font-size:1.35rem;font-weight:700' });
  const gap = h('input', { type: 'number', min: 0, max: 5, step: .1, value: p.gap });
  let timer, blocks = p.blocks;
  const save = async () => { clearTimeout(timer); timer = null; await api('/api/projects/' + id, { method: 'PUT', json: { title: title.value, gap: +gap.value || 0, blocks } }); state.textContent = 'Saved'; };
  const dirty = () => { state.textContent = 'Saving…'; clearTimeout(timer); timer = setTimeout(() => save().catch(e => { state.textContent = 'Not saved'; toast(e.message); }), 800); };
  S.leave = () => { if (timer) save().catch(e => toast(e.message)); };
  title.oninput = gap.oninput = dirty;
  const add = (at, b) => { blocks.splice(at, 0, b); draw(); dirty(); };
  const draw = () => list.replaceChildren(...blocks.map((b, i) => h('div', { className: 'block' },
    h('div', { className: 'stack', style: 'gap:.4rem' }, b.speaker && h('strong', { className: 'small' }, b.speaker), voicePicker(b.voice_id, { onchange: v => { blocks.forEach(x => { if (x === b || (b.speaker && x.speaker === b.speaker)) { x.voice_id = v.id; x.language = null; } }); draw(); dirty(); } }).el),
    h('textarea', { rows: Math.min(10, 2 + Math.floor(b.text.length / 80)), value: b.text, placeholder: 'What this voice says…', 'aria-label': `Part ${i + 1}`, oninput: e => { b.text = e.target.value; dirty(); } }),
    h('div', { className: 'row' }, btn('Remove', () => { blocks.splice(i, 1); draw(); dirty(); }, 'tiny bad', { 'aria-label': `Remove part ${i + 1}` })))));
  draw();
  const paste = () => {
    const t = h('textarea', { rows: 10, placeholder: 'ANA: Welcome to the show.\nBEN: Thanks for having me.', 'aria-label': 'Script' });
    const d = dialog('Paste a script', h('div', { className: 'stack' }, h('p', { style: 'margin:0' }, 'Start each line with a name and a colon. Each name gets its own voice, which you can change.'), t, btn('Add to project', act(async () => {
      const parsed = await api('/api/script', { json: { script: t.value } }); if (!parsed.length) throw new Error('Paste a script first.');
      const cast = {}, pool = S.voices.filter(v => v.kind === 'library' && v.model === 'Studio' && v.languages[0].startsWith('en')), order = ['af_heart', 'am_michael', 'bf_emma', 'bm_george', 'af_bella', 'am_fenrir'];
      parsed.forEach(b => { const n = Object.keys(cast).length; b.voice_id = cast[b.speaker] ??= order[n] || pool[n % pool.length].id; b.speed = 1; b.language = null; });
      blocks = [...blocks.filter(b => b.text.trim()), ...parsed]; draw(); dirty(); d.close(); }), 'main')));
  };
  return [h('header', {}, title, h('div', { className: 'row', style: 'margin-top:.6rem' }, h('a', { href: '#/studio' }, 'All projects'), state)), h('div', { className: 'card' }, list,
    h('div', { className: 'row', style: 'margin-top:1rem' }, btn('Add part', () => add(blocks.length, { voice_id: blocks.at(-1)?.voice_id || 'af_heart', text: '', speaker: '', speed: 1, language: null })), btn('Paste a script', paste))),
    h('div', { className: 'row', style: 'margin-top:1rem;align-items:flex-end' }, h('div', { style: 'width:190px' }, field('Pause between parts (s)', gap)),
      btn('Create audio', act(async () => { await save(); const { id: g } = await api(`/api/projects/${id}/render`, { method: 'POST' }); if (S.page !== here) return; out.hidden = false; out.prepend(jobRow(await api('/api/generations/' + g))); }), 'main')), out];
}

function historyPage() {
  const box = h('div', { className: 'card' }); let last;
  const more = btn('Show more', act(load), '', { hidden: true });
  async function load() {
    const r = await api(`/api/generations?limit=30${last ? '&before=' + last : ''}`);
    box.append(...r.map(g => jobRow(g))); last = r.at(-1)?.created_at; more.hidden = r.length < 30;
    if (!box.children.length) box.append(h('p', { className: 'empty', style: 'margin:0' }, 'Everything you make shows up here.'));
  }
  load().catch(e => toast(e.message));
  return page('History', null, box, h('div', { className: 'row', style: 'margin-top:1rem' }, more));
}

async function apiPage() {
  const list = h('div');
  const draw = async () => { const keys = await api('/api/keys'); list.replaceChildren(...(keys.length ? keys.map(k => h('div', { className: 'job row' }, h('div', { className: 'grow' }, h('div', { className: 'title' }, k.name), h('div', { className: 'soft small' }, h('code', {}, k.hint), ` · ${k.last_used ? 'last used ' + when(k.last_used) : 'never used'}`)),
    btn('Delete', () => confirmDelete(k.name, async () => { await api('/api/keys/' + k.id, { method: 'DELETE' }); await draw(); }), 'tiny bad'))) : [h('p', { className: 'empty', style: 'margin:0' }, 'No keys yet.')])); };
  await draw();
  const name = h('input', { type: 'text', placeholder: 'Key name', 'aria-label': 'Key name', maxLength: 60 });
  const o = location.origin;
  const code = `curl -X POST ${o}/v1/text-to-speech/af_heart \\\n  -H "xi-api-key: YOUR_KEY" -H "Content-Type: application/json" \\\n  -d '{"text": "Hello from Freevox"}' --output hello.mp3`;
  return page('API', 'Use Freevox from your own code. The main /v1 routes follow the ElevenLabs format, so many existing tools work once you change the address and key.',
    h('div', { className: 'stack' }, h('div', { className: 'card' }, h('h2', {}, 'Keys'), h('form', { className: 'row', style: 'margin-bottom:1rem', onsubmit: act(async () => {
      const k = await api('/api/keys', { json: { name: name.value } }); name.value = ''; await draw();
      dialog('Copy your key now', h('div', { className: 'stack' }, h('p', { style: 'margin:0' }, "It won't be shown again."), h('pre', {}, h('code', {}, k.key)), btn('Copy key', act(async () => { await navigator.clipboard.writeText(k.key); toast('Copied.'); }), 'main')), true); }) },
      h('div', { className: 'grow' }, name), h('button', { className: 'btn main', type: 'submit' }, 'Create key')), list),
    h('div', { className: 'card' }, h('h2', {}, 'Try it'), h('pre', {}, h('code', {}, code)), h('p', { style: 'margin:1rem 0 0' }, h('a', { href: '/docs', target: '_blank' }, 'See every endpoint'))),
    h('div', { className: 'card' }, h('h2', {}, 'Models and licences'), h('ul', { className: 'small', style: 'margin:0;padding-left:1.2rem' }, S.config.models.map(m => h('li', {}, `${m.purpose}: ${m.license}`))))));
}

// ---------- shell ----------
const PAGES = [['speech', 'Text to speech', speechPage], ['voices', 'Voices', voicesPage], ['studio', 'Studio', studioPage], ['transcribe', 'Transcribe', transcribePage], ['dub', 'Dubbing', dubPage], ['changer', 'Voice changer', changerPage], ['isolate', 'Voice isolator', isolatePage], null, ['history', 'History', historyPage], ['api', 'API', apiPage]];
const main = h('main', { tabIndex: -1 });
const nav = PAGES.map(p => p ? h('a', { className: 'nav', href: '#/' + p[0] }, p[1]) : h('hr'));

async function route() {
  S.leave?.(); S.leave = null;
  document.querySelectorAll('dialog').forEach(d => d.close());
  const n = ++S.page, [, name, id] = location.hash.split('/'), i = Math.max(0, PAGES.findIndex(p => p && p[0] === name));
  nav.forEach((a, k) => k === i ? a.setAttribute('aria-current', 'page') : a.removeAttribute?.('aria-current'));
  nav[i].scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  document.title = `${PAGES[i][1]} · Freevox`;
  let body;
  try { body = await PAGES[i][2](id); } catch (e) { body = page('Something went wrong', e.message); }
  if (n === S.page) { main.replaceChildren(...body); scrollTo(0, 0); }
}

function shell() {
  root.replaceChildren(h('div', { className: 'app' }, h('nav', { className: 'side', 'aria-label': 'Main' }, h('a', { className: 'logo', href: '#/speech' }, h('img', { src: '/static/icon.svg', alt: '' }), h('span', {}, 'Freevox')), nav,
    h('div', { className: 'me small' }, h('span', { className: 'soft' }, S.user.email, h('br')), h('button', { className: 'link', type: 'button', onclick: act(async () => { await api('/api/auth/logout', { method: 'POST' }); location.reload(); }) }, 'Sign out'))),
    main, player));
  if (S.config.models_missing.length) toast('Some voice models are still missing. On the server, run: python -m app.models');
  addEventListener('hashchange', route); route();
}

const emailed = () => location.hash.match(/^#\/(verify|reset)\/([\w-]+)$/);
addEventListener('hashchange', () => { if (emailed()) location.reload(); });

function door(mode = S.config.signup ? 'signup' : 'login', { token, note } = {}) {
  const send = (path, json) => api('/api/auth/' + path, { json });
  const enter = async u => { S.user = u; await loadVoices(); shell(); };
  const M = {
    signup: ['Create your account', 'Create account', async () => { const u = await send('signup', { email: email.value, password: pw.value }); return u.check_email ? show('login', `Check your inbox. We sent ${email.value} a link to confirm your email.`) : enter(u); }],
    login: ['Sign in', 'Sign in', async () => enter(await send('login', { email: email.value, password: pw.value }))],
    forgot: ['Reset your password', 'Email me a link', async () => { await send('forgot', { email: email.value }); show('login', `If ${email.value} has an account, we've sent it a link to choose a new password.`); }],
    reset: ['Choose a new password', 'Save password', async () => { await send('reset', { token, password: pw.value }); show('login', "Password changed, and you're signed out everywhere. API keys still work, so delete any you don't recognise."); }],
  };
  const email = h('input', { type: 'email', required: true, autocomplete: 'email' }), pw = h('input', { type: 'password', required: true });
  const title = h('h2', { style: 'font-size:1.4rem;margin:0' }), go = h('button', { className: 'btn main', type: 'submit' }), info = h('div', { className: 'info', role: 'status' }), err = h('div', { className: 'err', role: 'alert', style: 'margin:0' });
  const hint = h('span', { className: 'soft small' }, 'At least 8 characters'), emailField = field('Email', email), pwField = h('div', {}, field('Password', pw), hint), links = h('div', { className: 'stack', style: 'gap:.5rem;align-items:flex-start' });
  const link = (text, fn) => h('button', { type: 'button', className: 'link', onclick: fn }, text);
  const show = (m, msg) => {
    mode = m; title.textContent = M[m][0]; go.textContent = M[m][1]; info.textContent = msg || ''; info.hidden = !msg; err.hidden = true; pw.value = '';
    emailField.hidden = email.disabled = m === 'reset'; pwField.hidden = pw.disabled = m === 'forgot'; hint.hidden = m === 'login'; pw.autocomplete = m === 'login' ? 'current-password' : 'new-password';
    links.replaceChildren(...[m === 'login' && link('Forgot your password?', () => S.config.email ? show('forgot') : show('login', "This server doesn't send email. Ask its owner to run: ./run.sh reset-password YOUR_EMAIL")),
      m === 'login' && S.config.signup && link('Create an account', () => show('signup')), m === 'signup' && link('I already have an account', () => show('login')), (m === 'forgot' || m === 'reset') && link('Back to sign in', () => show('login'))].filter(Boolean));
  };
  show(mode, note);
  const bars = Array.from({ length: 64 }, (_, i) => { const t = 10 + 95 * Math.abs(Math.sin(i * .37) * Math.cos(i * .11)); return h('rect', { svg: 1, x: i * 10, y: 60 - t / 2, width: 5, height: t, rx: 2.5, fill: i % 9 === 4 ? '#ffc24b' : '#3d6e61' }); });
  root.replaceChildren(h('div', { className: 'door' }, h('div', { className: 'pitch' }, h('div', { className: 'row', style: 'font-weight:700;font-size:1.15rem' }, h('img', { src: '/static/icon.svg', alt: '', width: 32 }), 'Freevox'),
    h('div', {}, h('h1', {}, 'Every voice. No meter running.'), h('p', { style: 'margin-top:1rem' }, 'Text to speech, voice cloning, transcription and dubbing on open models that run on your own machine.')),
    h('svg', { class: 'wave', viewBox: '0 0 636 120', preserveAspectRatio: 'none', 'aria-hidden': 'true' }, bars)),
  h('div', { className: 'form' }, h('form', { className: 'stack', onsubmit: async e => { e.preventDefault(); go.disabled = true; err.hidden = true;
    try { await M[mode][2](); } catch (x) { err.textContent = x.message; err.hidden = false; } finally { go.disabled = false; } } },
    title, info, emailField, pwField, err, go, links))));
}

try {
  S.config = await api('/api/config');
  const [, kind, token] = emailed() || [];
  if (kind) history.replaceState(null, '', '/'); // keep the token out of the address bar and history
  if (kind === 'reset') door('reset', { token });
  else if (kind === 'verify') door('login', { note: await api('/api/auth/verify', { json: { token } }).then(() => 'Email confirmed. Sign in to start.', e => e.message.replace('Ask for a new one.', 'Sign in to get a new one.')) });
  else try { S.user = await api('/api/me'); } catch (e) { if (e.status !== 401) throw e; }
  if (kind) { /* the sign-in page is already showing */ } else if (S.user) { await loadVoices(); shell(); } else door();
} catch (e) { root.replaceChildren(h('main', {}, ...page('Freevox is not responding', e.message))); }
