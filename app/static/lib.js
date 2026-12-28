// Small helpers shared by every page. Text always goes in as text nodes, never as HTML.
export function h(tag, props = {}, ...kids) {
  const el = tag === 'svg' || props?.svg ? document.createElementNS('http://www.w3.org/2000/svg', tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false || k === 'svg') continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k in el && !['list', 'form', 'viewBox', 'width', 'height', 'x', 'y'].includes(k) && el.namespaceURI.endsWith('xhtml')) el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...kids.flat(9).filter(k => k != null && k !== false));
  return el;
}

export async function api(path, { method, json, form } = {}) {
  let r;
  try {
    r = await fetch(path, { method: method || (json || form ? 'POST' : 'GET'), body: form || (json ? JSON.stringify(json) : undefined),
      headers: json ? { 'Content-Type': 'application/json' } : {} });
  } catch { throw new Error("Can't reach the server. Check that Freevox is still running."); }
  if (!r.ok) {
    const d = (await r.json().catch(() => ({}))).detail;
    const e = new Error(typeof d === 'string' ? d : d?.[0]?.msg || `The server returned an error (${r.status}).`);
    e.status = r.status;
    if (r.status === 401 && !path.startsWith('/api/auth') && path !== '/api/me') location.reload();
    throw e;
  }
  return r.headers.get('content-type')?.includes('json') ? r.json() : r.blob();
}

export function toast(msg) {
  const t = h('div', { className: 'toast' }, msg);
  document.getElementById('toasts').append(t);
  setTimeout(() => t.remove(), 6000);
}

// Runs an async action from a button: disables it meanwhile and shows any error.
export const act = fn => async e => {
  const b = e?.currentTarget?.tagName === 'FORM' ? e.currentTarget.querySelector('[type=submit]') : e?.currentTarget;
  e?.preventDefault?.();
  if (b) b.disabled = true;
  try { await fn(e); } catch (err) { toast(err.message); } finally { if (b) b.disabled = false; }
};

export const clock = s => { s = Math.round(s || 0); const m = Math.floor(s / 60); return m >= 60 ? `${Math.floor(m / 60)}:${String(m % 60).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}` : `${m}:${String(s % 60).padStart(2, '0')}`; };
export const when = t => new Date(t * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
export const btn = (label, onclick, cls = '', more = {}) => h('button', { type: 'button', className: 'btn ' + cls, onclick, ...more }, label);
export const field = (label, control, hint) => h('label', { className: 'field' }, label, control, hint && h('span', { className: 'soft small' }, hint));
export const options = (sel, pairs, value) => { sel.replaceChildren(...pairs.map(([v, t]) => h('option', { value: v }, t))); if (value != null) sel.value = value; return sel; };

// A voice's picture: a little waveform drawn from its id, so each one is recognisable.
export function glyph(id) {
  let n = 2166136261;
  for (const c of id) n = Math.imul(n ^ c.charCodeAt(0), 16777619) >>> 0;
  const hue = n % 360, bars = [];
  for (let i = 0; i < 6; i++) { n = Math.imul(n ^ (n >>> 13), 1540483477) >>> 0; const t = 7 + n % 20; bars.push(h('rect', { svg: 1, x: 6 + i * 5, y: 20 - t / 2, width: 3, height: t, rx: 1.5, fill: `hsl(${hue} 85% 88%)` })); }
  return h('svg', { class: 'glyph', viewBox: '0 0 40 40', 'aria-hidden': 'true' }, h('rect', { svg: 1, width: 40, height: 40, fill: `hsl(${hue} 42% 32%)` }), bars);
}

export function dialog(title, body, slim) {
  const d = h('dialog', { className: slim ? 'slim' : '', onclose: () => d.remove(), 'aria-label': title },
    h('div', { className: 'row' }, h('h2', { className: 'grow' }, title), btn('Close', () => d.close(), 'tiny')), body);
  document.body.append(d); d.showModal();
  return d;
}

export const confirmDelete = (what, fn) => {
  const d = dialog(`Delete ${what}?`, h('div', { className: 'stack' }, h('p', {}, "This can't be undone."),
    h('div', { className: 'row' }, btn('Delete', act(async () => { await fn(); d.close(); }), 'bad'), btn('Keep it', () => d.close()))), true);
};

// File chooser with drag and drop and microphone recording. Calls onfile(File) each time.
export function dropzone({ accept = 'audio/*,video/*', multiple = false, record = true, onfile, hint }) {
  const input = h('input', { type: 'file', accept, multiple, hidden: true, onchange: () => { [...input.files].forEach(onfile); input.value = ''; } });
  let rec;
  const mic = btn('Record', act(async () => {
    if (rec) return rec.stop();
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch { throw new Error("Can't use the microphone. Allow access in your browser. Recording also needs HTTPS or localhost."); }
    const parts = []; let secs = 0;
    rec = new MediaRecorder(stream);
    const tick = setInterval(() => { mic.textContent = `Stop (${clock(++secs)})`; }, 1000);
    rec.ondataavailable = e => parts.push(e.data);
    rec.onstop = () => { clearInterval(tick); stream.getTracks().forEach(t => t.stop()); const type = rec.mimeType || 'audio/webm'; rec = null; mic.textContent = 'Record';
      onfile(new File(parts, `Recording.${type.includes('mp4') ? 'm4a' : type.includes('ogg') ? 'ogg' : 'webm'}`, { type })); };
    rec.start(); mic.textContent = 'Stop (0:00)';
  }));
  const zone = h('div', { className: 'drop' }, h('p', { className: 'soft' }, hint || 'Drop a file here, or'),
    h('div', { className: 'row' }, btn(multiple ? 'Choose files' : 'Choose a file', () => input.click()), record && mic), input);
  zone.ondragover = e => { e.preventDefault(); zone.classList.add('over'); };
  zone.ondragleave = () => zone.classList.remove('over');
  zone.ondrop = e => { e.preventDefault(); zone.classList.remove('over'); [...e.dataTransfer.files].slice(0, multiple ? 5 : 1).forEach(onfile); };
  return zone;
}
