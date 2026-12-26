'use strict';
const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const h = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids.filter(k => k != null)); return e; };
const NOTES = ['c', 'c#', 'd', 'd#', 'e', 'f', 'f#', 'g', 'g#', 'a', 'a#', 'b'];
const SCALES = ['major', 'minor', 'major_pentatonic', 'minor_pentatonic', 'blues', 'dorian', 'mixolydian', 'phrygian', 'harmonic_minor'];
const TYPES = ['kick', 'snare', 'hat', 'clap', 'perc', 'tom', 'bass', 'riff', 'loop', 'hit', 'foley', 'fx', 'texture', 'ambience', 'vocal'];
const keep = (k, v) => localStorage.setItem('samplelab.' + k, JSON.stringify(v));
const kept = (k, d) => { try { return JSON.parse(localStorage.getItem('samplelab.' + k)) ?? d; } catch { return d; } };
const clock = (t, ms = 3) => { t = Math.max(0, t); const p = 10 ** ms; t = Math.round(t * p) / p; const s = t % 60, m = Math.floor(t / 60) % 60, H = Math.floor(t / 3600);
  return (H ? H + ':' : '') + String(m).padStart(2, '0') + ':' + s.toFixed(ms).padStart(ms ? ms + 3 : 2, '0'); };
const unclock = s => { const p = String(s).replace(',', '.').split(':').map(Number); return p.some(isNaN) || !String(s).trim() ? NaN : p.reduce((a, b) => a * 60 + b, 0); };
const pretty = s => s.replace(/_/g, ' ');
const cap = s => s && s[0].toUpperCase() + s.slice(1);
const stem = n => n.replace(/\.[^.]+$/, '');

let toastTimer;
function toast(text) { const t = $('#toast'); const bad = text.startsWith('! '); t.textContent = cap(bad ? text.slice(2) : text); t.classList.toggle('bad', bad); t.hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => t.hidden = true, 5000); }
async function api(path, data, method) {
  const r = await fetch('/api/' + path, data || method ? {method: method || 'POST', headers: {'Content-Type': 'application/json'}, body: data && JSON.stringify(data)} : {});
  if (!r.ok) { let m = 'something went wrong'; try { m = (await r.json()).error || m; } catch {} throw Error(m); }
  return r.status === 204 || r.status === 202 && !r.headers.get('content-type')?.includes('json') ? null : r.json();
}
const guard = fn => async (...a) => { try { return await fn(...a); } catch (e) { toast('! ' + e.message); } };
const on = (sel, ev, fn) => $(sel).addEventListener(ev, guard(fn));

const player = new Player();
let state = {sources: [], jobs: [], settings: {}}, cur = null, info = {}, lib = {files: [], folders: []};
let view = [0, 1], sel = null, cursor = 0, noise = null, tab = 'create', detected = {}, detectRun = 0;
const color = n => getComputedStyle(document.documentElement).getPropertyValue('--' + n).trim();
let C = {}; const colors = () => { C = Object.fromEntries(['background', 'foreground', 'muted-foreground', 'border', 'primary', 'faint'].map(n => [n, `hsl(${color(n)})`])); C.range = `hsl(${color('primary')} / .18)`; };
colors(); matchMedia('(prefers-color-scheme:dark)').addEventListener('change', () => { colors(); redraw(); drawRows(); });

function ask({title, text = '', value = null, ok = 'OK'}) {
  const d = $('#d-ask'), i = $('#ask-input');
  $('#ask-title').textContent = cap(title); $('#ask-text').textContent = cap(text); $('#ask-ok').textContent = ok; $('#ask-ok').classList.toggle('danger', ok === 'Delete');
  i.hidden = value === null; i.value = value ?? ''; d.returnValue = 'cancel'; d.showModal(); if (value !== null) i.select();
  return new Promise(r => d.addEventListener('close', () => r(d.returnValue === 'ok' ? (value === null ? true : i.value) : null), {once: true}));
}

// ---------- state from the server ----------

let pollTimer;
async function poll() {
  clearTimeout(pollTimer);
  try {
    const before = cur && find(cur.id)?.state;
    state = await api('state' + (cur ? '?open=' + cur.id : ''));
    drawSources(); drawJobs();
    if (cur) {
      const now = find(cur.id);
      if (now && now.state !== before) await open(cur.id, true);
      else if (now) { cur = now; film(); }
    }
  } catch (e) { $('#jobs').textContent = 'The app is not running. Start it again.'; }
  const busy = state.jobs.some(j => j.state !== 'error') || state.sources.some(s => ['queued', 'working', 'analysing'].includes(s.state) || s.preview === 'working');
  pollTimer = setTimeout(poll, busy ? 1000 : 5000);
}
const find = id => state.sources.find(s => s.id === id);

function drawJobs() {
  const waiting = state.sources.filter(s => ['queued', 'working', 'analysing'].includes(s.state)).length;
  $('#jobs').replaceChildren(...(waiting ? [h('span', {className: 'dim', textContent: `Preparing ${waiting} recording${waiting > 1 ? 's' : ''}`})] : []), ...state.jobs.map(j => {
    const eta = j.eta > 60 ? ` about ${Math.round(j.eta / 60)} min left` : '';
    const text = j.state === 'error' ? `${j.title}: ${j.error}` : j.state === 'queued' ? `${j.title} waiting` : `${j.title} ${Math.round(j.progress * 100)}%${eta}`;
    return h('div', {className: 'job'}, j.state === 'running' ? h('progress', {value: j.progress}) : null, h('span', {textContent: text}),
      h('button', {textContent: j.state === 'error' ? 'OK' : 'Stop', onclick: guard(async () => { await api(`jobs/${j.id}/cancel`, {}); poll(); })}));
  }));
}

let sourcesKey = '';
function drawSources() {
  const q = $('#find-source').value.toLowerCase();
  const key = JSON.stringify([state.sources, cur?.id, q]);
  if (key === sourcesKey) return; sourcesKey = key;
  const tops = state.sources.filter(s => !s.parent || !find(s.parent)), out = [];
  const row = s => {
    const facts = s.state === 'ready' ? [clock(s.duration, 0), s.bpm && Math.round(s.bpm) + ' BPM', s.key].filter(Boolean).join(' · ')
      : s.state === 'error' ? cap(s.error) : s.state === 'queued' ? 'Waiting' : s.state === 'working' ? 'Reading' : 'Listening for beats and notes';
    const child = !!s.parent;
    const e = h('div', {className: 'item' + (child ? ' child' : ''), tabIndex: 0, title: s.path},
      child ? null : s.video && s.state !== 'working' ? h('img', {src: `/api/sources/${s.id}/thumb`, alt: '', loading: 'lazy', onerror() { this.replaceWith(h('span', {className: 'noimg', textContent: 'video'})); }}) : h('span', {className: 'noimg', textContent: s.video ? 'video' : 'audio'}),
      h('div', {}, h('div', {className: 't', textContent: child ? cap(s.variant === 'rest' ? 'everything else' : pretty(s.variant).replace(/-/g, ' ')) + ' ' + clock(s.offset || 0, 0) : s.name}), h('div', {className: 's dim', textContent: facts})),
      h('button', {textContent: '×', title: 'Remove from list', ariaLabel: `remove ${s.name} from list`, onclick: guard(async ev => { ev.stopPropagation(); await drop(s); })}));
    if (cur?.id === s.id) e.setAttribute('aria-current', 'true');
    e.onclick = guard(() => open(s.id)); e.onkeydown = ev => { if (ev.key === 'Enter' && ev.target === e) open(s.id); };
    return e;
  };
  for (const s of tops) {
    const kids = state.sources.filter(k => k.parent === s.id);
    if (q && !s.name.toLowerCase().includes(q) && !kids.some(k => k.name.toLowerCase().includes(q))) continue;
    out.push(row(s), ...kids.map(row));
  }
  $('#sources').replaceChildren(...out);
}

async function drop(s) {
  const kids = state.sources.filter(k => k.parent === s.id).length;
  if (s.parent || kids) if (!await ask({title: 'remove from list', ok: 'Remove', text: s.parent ? 'this deletes the separated stem. Saved samples stay.' : `this also deletes its ${kids} separated stems. The original file and saved samples stay.`})) return;
  if (cur && (cur.id === s.id || cur.parent === s.id)) { player.stop(); $('#video').removeAttribute('src'); $('#video').load(); cur = null; $('#work').hidden = true; $('#empty').hidden = false; }
  await api('sources/' + s.id, null, 'DELETE'); poll();
}

// ---------- opening a recording ----------

async function open(id, refresh) {
  const s = await api('sources/' + id);
  if (!refresh) player.stop();
  const fresh = !cur || cur.id !== id || !cur.duration;
  cur = s; info = s.analysis || {}; if (!s.frames) info = {};
  $('#empty').hidden = true; $('#work').hidden = false;
  $('#name').textContent = s.name;
  const k = info.key;
  $('#facts').textContent = s.state === 'error' ? cap(s.error) : !s.frames ? 'Reading the file' : [clock(s.duration, 1), `${s.sr / 1000} kHz`, s.channels === 1 ? 'mono' : 'stereo',
    s.state !== 'ready' ? 'listening for beats and notes' : info.bpm ? `${info.bpm} BPM${info.confidence < .35 ? ' (unsure)' : ''}` : 'no steady beat', s.state === 'ready' ? (k?.root ? `${k.root} ${pretty(k.scale)}${k.confidence < .4 ? ' (unsure)' : ''}` : 'no clear key') : null].filter(Boolean).join(' · ');
  if (fresh) {
    sel = null; cursor = 0; noise = null; view = [0, s.duration || 1]; tiles.wave = tiles.over = null; detected = {}; rendered = null; $('#result').hidden = true; $('#hear-note').textContent = '';
    form.set({type: form.get().parts.type, original: s.original || stem(s.name), name: '', variant: s.variant || ''}); fill({});
  }
  $('#event-count').textContent = info.events ? `${info.events.length} sound${info.events.length === 1 ? '' : 's'}` : '';
  $('#prev').disabled = $('#next').disabled = !info.events?.length;
  film(); noiseText(); selText(); drawSources(); redraw(); nameSoon();
}

function film() {
  const base = cur.parent ? find(cur.parent) : cur, has = !!base?.video, v = $('#video');
  $('#film').hidden = !has; $('#stage').classList.toggle('film', has); if (!has) { if (v.src) { v.removeAttribute('src'); v.load(); } return; }
  const url = `/api/sources/${base.id}/video` + (base.preview === 'ready' ? '?compatible=1' : '');
  if (v.dataset.url !== url || !v.src) { v.dataset.url = url; v.src = url; }
  $('#film-note').textContent = base.preview === 'working' ? 'Making a preview this browser can play' : base.preview === 'failed' ? 'No preview possible for this video' : '';
}
async function needPreview() { const b = cur && (cur.parent ? find(cur.parent) : cur); if (b?.video && !b.preview) { await api(`sources/${b.id}/preview`, {}); poll(); } }
$('#video').addEventListener('error', guard(async () => { if ($('#video').src) await needPreview(); }));
$('#video').addEventListener('loadedmetadata', guard(async () => { if (!$('#video').videoWidth) await needPreview(); }));   // sound only: codec unknown

// ---------- waveforms ----------

const tiles = {wave: null, over: null}, W = $('#wave'), O = $('#overview');
let peakRun = 0;
async function loadPeaks(ref, from, to, px) {
  const r = await fetch(`/api/peaks?ref=${encodeURIComponent(ref)}&from=${from}&to=${to}&px=${px}`);
  if (!r.ok) throw Error('no waveform');
  return {from, to, data: new Int16Array(await r.arrayBuffer())};
}
let peakTimer;
function wantPeaks() {
  clearTimeout(peakTimer);
  peakTimer = setTimeout(async () => {
    if (!cur?.frames) return;
    const run = ++peakRun, id = cur.id, [a, b] = view, w = W.clientWidth * devicePixelRatio, pad = (b - a) / 2;
    const from = Math.max(0, a - pad), to = Math.min(cur.duration, b + pad), t = tiles.wave;
    const fine = (to - from) / Math.round(w * (to - from) / (b - a));
    if (!(t && t.id === id && t.from <= a + 1e-9 && t.to >= b - 1e-9 && (t.to - t.from) / (t.data.length / 2) < fine * 1.3)) try {
      const n = await loadPeaks('s:' + id, from, to, Math.round(w * (to - from) / (b - a)));
      if (run === peakRun && cur?.id === id) { tiles.wave = {...n, id}; draw(); }
    } catch {}
    if (tiles.over?.id !== id) try { const n = await loadPeaks('s:' + id, 0, cur.duration, Math.round(O.clientWidth * devicePixelRatio)); if (cur?.id === id) { tiles.over = {...n, id}; draw(); } } catch {}
  }, 40);
}
function prep(c) {
  const r = devicePixelRatio, w = Math.round(c.clientWidth * r), ht = Math.round((c.dataset.h ||= c.getAttribute('height')) * r);
  if (c.width !== w || c.height !== ht) { c.width = w; c.height = ht; c.style.height = c.dataset.h + 'px'; }
  const g = c.getContext('2d'); g.setTransform(1, 0, 0, 1, 0, 0); g.clearRect(0, 0, w, ht); return [g, w, ht, r];
}
function paint(g, t, a, b, w, top, ht, col) {
  if (!t) return; const n = t.data.length / 2, mid = top + ht / 2, k = ht / 2 / 32768, step = (t.to - t.from) / n; g.fillStyle = col;
  for (let x = 0; x < w; x++) {
    let i = Math.floor((a + (b - a) * x / w - t.from) / step), j = Math.max(i + 1, Math.floor((a + (b - a) * (x + 1) / w - t.from) / step)), lo = 32767, hi = -32768;
    if (j <= 0 || i >= n) continue; i = Math.max(0, i); j = Math.min(n, j);
    for (; i < j; i++) { lo = Math.min(lo, t.data[2 * i]); hi = Math.max(hi, t.data[2 * i + 1]); }
    const y = mid - hi * k; g.fillRect(x, y, 1, Math.max(1, (hi - lo) * k));
  }
}
const nice = [.001, .002, .005, .01, .02, .05, .1, .2, .5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600];
function firstAt(list, t, get = x => x) { let a = 0, b = list.length; while (a < b) { const m = (a + b) >> 1; if (get(list[m]) < t) a = m + 1; else b = m; } return a; }
function draw() {
  if (!cur || tab !== 'create') return;
  const playing = playhead(), at = playing ?? cursor;
  let [g, w, ht, r] = prep(W); const [a, b] = view, X = t => (t - a) / (b - a) * w, bar = 20 * r;
  if (sel) { g.fillStyle = C.range; g.fillRect(X(sel[0]), bar, Math.max(1, X(sel[1]) - X(sel[0])), ht); }
  const step = nice.find(n => n / (b - a) * w > 90 * r) || 3600, ms = step < .01 ? 3 : step < .1 ? 2 : step < 1 ? 1 : 0;
  g.font = `${11 * r}px ${getComputedStyle(document.body).fontFamily}`; g.textBaseline = 'middle';
  for (let i = Math.ceil(a / step); i * step <= b; i++) { const x = Math.round(X(i * step)); g.fillStyle = C.faint; g.fillRect(x, 0, r, bar); g.fillStyle = C['muted-foreground']; g.fillText(clock(i * step, ms), x + 4 * r, bar / 2); }
  g.fillStyle = C.foreground; g.fillRect(0, bar, w, 1);
  const beats = info.beats || [], i0 = firstAt(beats, a), i1 = firstAt(beats, b);
  if ((i1 - i0) * 7 * r < w) { g.fillStyle = C.faint; for (let i = i0; i < i1; i++) for (let y = bar; y < ht; y += 6 * r) g.fillRect(Math.round(X(beats[i])), y, 1 * r, 3 * r); }
  g.fillStyle = C['muted-foreground']; for (const e of info.events || []) if (e[1] > a && e[0] < b) g.fillRect(X(e[0]), ht - 4 * r, Math.max(2 * r, X(e[1]) - X(e[0]) - 2 * r), 3 * r);
  paint(g, tiles.wave?.id === cur.id ? tiles.wave : tiles.over?.id === cur.id ? tiles.over : null, a, b, w, bar, ht - bar - 6 * r, C.foreground);
  if (sel) { g.fillStyle = C.foreground; for (const t of sel) { const x = Math.round(X(t)); g.fillRect(x - r, bar, 2 * r, ht); g.fillRect(x - 4 * r, bar, 8 * r, 8 * r); } }
  if (at >= a && at <= b) { g.fillStyle = C.primary; g.fillRect(Math.round(X(at)) - r / 2, 0, 2 * r, ht); }
  [g, w, ht, r] = prep(O); const D = cur.duration || 1;
  if (sel) { g.fillStyle = C.range; g.fillRect(sel[0] / D * w, 0, Math.max(2 * r, (sel[1] - sel[0]) / D * w), ht); }
  paint(g, tiles.over?.id === cur.id ? tiles.over : null, 0, D, w, 0, ht, C['muted-foreground']);
  g.strokeStyle = C.foreground; g.lineWidth = 2 * r; g.strokeRect(a / D * w + r, r, Math.max(4 * r, (b - a) / D * w - 2 * r), ht - 2 * r);
  g.fillStyle = C.primary; g.fillRect(at / D * w, 0, 2 * r, ht);
}
function redraw() { draw(); wantPeaks(); }
new ResizeObserver(redraw).observe($('#waves'));

function zoom(f, at = (view[0] + view[1]) / 2) {
  const D = cur.duration, len = Math.min(D, Math.max(0.01, (view[1] - view[0]) * f)), k = (at - view[0]) / (view[1] - view[0]);
  show(at - k * len, len);
}
function show(a, len) { a = Math.max(0, Math.min(a, cur.duration - len)); view = [a, a + len]; redraw(); }
function reveal(a, b) { const len = view[1] - view[0]; if (a < view[0] || b > view[1]) show((a + b) / 2 - Math.max(len, (b - a) * 1.5) / 2, Math.min(cur.duration, Math.max(len, (b - a) * 1.5))); }

const timeAt = ev => { const q = W.getBoundingClientRect(); return Math.min(cur.duration, Math.max(0, view[0] + (ev.clientX - q.left) / q.width * (view[1] - view[0]))); };
function snap(t) {
  const list = {beat: info.beats, hit: info.onsets}[$('#snap').value]; if (!list?.length) return t;
  const i = firstAt(list, t), c = [list[i - 1], list[i]].filter(x => x != null).sort((x, y) => Math.abs(x - t) - Math.abs(y - t))[0];
  return Math.abs(c - t) < (view[1] - view[0]) / W.clientWidth * 24 ? c : t;
}
W.addEventListener('pointerdown', ev => {
  if (!cur?.frames || ev.button) return; W.setPointerCapture(ev.pointerId);
  const t0 = timeAt(ev), x0 = ev.clientX, near = 6 / W.clientWidth * (view[1] - view[0]);
  let fixed = ev.shiftKey ? (sel ? (t0 < (sel[0] + sel[1]) / 2 ? sel[1] : sel[0]) : cursor) : sel && Math.abs(t0 - sel[0]) < near ? sel[1] : sel && Math.abs(t0 - sel[1]) < near ? sel[0] : null;
  const edge = fixed !== null; let moved = ev.shiftKey; if (!edge) fixed = snap(t0);
  const go = e => { if (Math.abs(e.clientX - x0) > 3) moved = true; if (moved) { const t = snap(timeAt(e)); if (Math.abs(t - fixed) > .002) sel = [Math.min(t, fixed), Math.max(t, fixed)]; selText(); draw(); } };
  const up = guard(async e => {
    W.removeEventListener('pointermove', go); go(e);
    if (moved) { cursor = sel ? sel[0] : cursor; selected(); if (player.playing) await play(); }
    else if (!edge) { cursor = t0; const inside = sel && t0 >= sel[0] && t0 <= sel[1]; if (sel && !inside) { sel = null; selected(); } else draw(); if (player.playing) await play(t0); else syncVideo(true); }
  });
  W.addEventListener('pointermove', go); W.addEventListener('pointerup', up, {once: true});
});
W.addEventListener('pointermove', ev => { if (!ev.buttons) W.classList.toggle('edge', !!sel && sel.some(t => Math.abs(timeAt(ev) - t) < 6 / W.clientWidth * (view[1] - view[0]))); });
// Middle button pans. Cancelling mousedown keeps the browser's autoscroll away.
W.addEventListener('mousedown', ev => { if (ev.button === 1) ev.preventDefault(); });
W.addEventListener('pointerdown', ev => {
  if (!cur?.frames || ev.button !== 1) return; W.setPointerCapture(ev.pointerId); W.classList.add('pan'); let x = ev.clientX;
  const go = e => { const len = view[1] - view[0]; show(view[0] - (e.clientX - x) / W.clientWidth * len, len); x = e.clientX; };
  W.addEventListener('pointermove', go);
  W.addEventListener('lostpointercapture', () => { W.removeEventListener('pointermove', go); W.classList.remove('pan'); }, {once: true});
});
W.addEventListener('wheel', ev => {
  if (!cur?.frames) return; ev.preventDefault(); const len = view[1] - view[0];
  if (ev.shiftKey || Math.abs(ev.deltaX) > Math.abs(ev.deltaY)) show(view[0] + (ev.deltaX || ev.deltaY) / 1000 * len, len);
  else zoom(Math.exp(Math.max(-120, Math.min(120, ev.deltaY)) * .002), timeAt(ev));
}, {passive: false});
O.addEventListener('pointerdown', ev => { if (!cur?.frames) return; O.setPointerCapture(ev.pointerId); const go = e => { const q = O.getBoundingClientRect(), len = view[1] - view[0]; show((e.clientX - q.left) / q.width * cur.duration - len / 2, len); };
  go(ev); O.addEventListener('pointermove', go); O.addEventListener('pointerup', () => O.removeEventListener('pointermove', go), {once: true}); });

// ---------- selection ----------

function selText() {
  $('#sel-a').value = sel ? clock(sel[0]) : ''; $('#sel-b').value = sel ? clock(sel[1]) : '';
  const s = sel && sel[1] - sel[0]; $('#sel-len').textContent = sel ? (s < 1 ? Math.round(s * 1000) + ' ms' : clock(s, 2)) : 'Whole recording';
  $('#zoom-sel').disabled = $('#sel-clear').disabled = $('#noise-set').disabled = !sel;
}
let detectTimer;
function selected() { selText(); draw(); clearTimeout(detectTimer); detected = {}; rendered = null; $('#result').hidden = true; $('#hear-note').textContent = ''; detectRun++; fill({}); if (cur?.frames && sel) detectTimer = setTimeout(guard(detect), 350); else fileFacts(); }
function fileFacts() { if (cur?.state === 'ready') fill({bpm: info.bpm, key: info.key}, ''); }

async function detect() {
  const run = ++detectRun; $('#detect-state').textContent = 'listening';
  try {
    const d = await api('analyze', {ref: 's:' + cur.id, start: sel[0], end: sel[1]}); if (run !== detectRun) return;
    const from = [];
    if (!d.bpm && info.bpm) { const inside = info.beats.filter(t => t >= sel[0] - .05 && t <= sel[1] + .05).length; if (inside > 2) { d.bpm = info.bpm; from.push('bpm'); } }
    if (!d.key?.root && info.key?.root && sel[1] - sel[0] > .5) { d.key = info.key; from.push('scale'); }
    fill(d, from.length ? `${from.join(' and ')} from the whole recording` : d.bpm && d.confidence < .35 ? 'bpm unsure' : '');
  } catch (e) { if (run === detectRun) { $('#detect-state').textContent = ''; throw e; } }
}
function fill(d, note = '') {
  detected = d; $('#detect-state').textContent = note;
  $('#f-bpm').value = d.bpm ? +(+d.bpm).toFixed(1) : ''; $('#f-pitch').value = d.pitch?.note || ''; $('#f-root').value = d.key?.root || ''; $('#f-scale').value = d.key?.scale || '';
  const p = d.pitch; $('#pitch-note').textContent = p?.note ? `${p.note}${p.octave} ${p.hz} Hz ${p.cents > 0 ? '+' : ''}${p.cents} ct` : '';
  $('#alternatives').replaceChildren(...(d.key?.alternatives?.length ? ['or ', ...d.key.alternatives.map(k => h('button', {textContent: `${k.root} ${pretty(k.scale)}`, onclick() { $('#f-root').value = k.root; $('#f-scale').value = k.scale; nameSoon(); }}))] : []));
  nameSoon();
}
const fields = p => { const pitch = $(`#${p}-pitch`).value || null; return {bpm: parseFloat($(`#${p}-bpm`).value.replace(',', '.')) || null, pitch, root: $(`#${p}-root`).value || null, scale: $(`#${p}-scale`).value || null}; };
for (const p of ['f', 'r']) {
  for (const f of ['pitch', 'root']) $(`#${p}-${f}`).append(h('option', {value: '', textContent: '-'}), ...NOTES.map(n => h('option', {textContent: n})));
  $(`#${p}-scale`).append(h('option', {value: '', textContent: '-'}), ...SCALES.map(n => h('option', {value: n, textContent: pretty(n)})));
}
function setSel(a, b) { a = Math.max(0, a); b = Math.min(cur.duration, b); if (!(b - a > .005)) return selText(); sel = [a, b]; cursor = a; reveal(a, b); selected(); if (player.playing) play(); }
for (const id of ['#sel-a', '#sel-b']) $(id).addEventListener('change', () => { const a = unclock($('#sel-a').value), b = unclock($('#sel-b').value); setSel(isNaN(a) ? cursor : a, isNaN(b) ? (isNaN(a) ? cursor : a) + 1 : b); });
$$('[data-bars]').forEach(b => b.onclick = () => { const bpm = fields('f').bpm || info.bpm; if (!bpm) return toast('! set a bpm first'); const a = sel ? sel[0] : snap(cursor); setSel(a, a + b.dataset.bars * 240 / bpm); });
$$('[data-times]').forEach(b => b.onclick = () => { const v = fields('f').bpm; if (v) { $('#f-bpm').value = +(v * b.dataset.times).toFixed(1); nameSoon(); } });
function step(d) {
  const e = info.events || []; if (!e.length) return; const at = sel ? sel[0] : cursor;
  const i = d > 0 ? e.findIndex(x => x[0] > at + .002) : e.findLastIndex(x => x[0] < at - .002);
  if (i >= 0) setSel(...e[i]);
}

// ---------- playing ----------

let mode = null, rendered = null;       // mode: 'source' | 'result' | 'sample'
const playSource = () => ({ref: 's:' + cur.id, sr: cur.sr, channels: cur.channels, frames: cur.frames});
async function play(from) {
  if (!cur?.frames) return; mode = 'source'; const loop = $('#loop').checked, inside = sel && (from == null || from >= sel[0] && from <= sel[1]);
  buttons(true); await player.play(playSource(), inside ? {from: from ?? sel[0], start: sel[0], end: sel[1], loop} : {from: from ?? cursor});
}
function buttons() {
  const p = player.playing || arguments[0]; $('#play').textContent = p && mode === 'source' ? 'Stop' : 'Play'; $('#hear').textContent = p && mode === 'result' ? 'Stop' : 'Hear result';
}
player.onstop = () => { buttons(false); $('#video').pause(); draw(); if (tab === 'library') drawSlots(); };
function playhead() { const p = player.position(); return p == null ? null : mode === 'source' ? p : mode === 'result' ? Math.min(p + (sel?.[0] || 0), cur.duration) : null; }
function syncVideo(jump) {
  const v = $('#video'); if ($('#film').hidden || !v.src || !v.videoWidth) return; const p = playhead(), t = (p ?? cursor) + (cur.offset || 0);
  if (p == null) { if (!v.paused) v.pause(); if (jump) v.currentTime = t; return; }
  if (Math.abs(v.currentTime - t) > .15 && !v.seeking) v.currentTime = t; if (v.paused) v.play().catch(() => {});
}
(function tick() {
  requestAnimationFrame(tick); if (!player.playing) { if (cur && tab === 'create') $('#clock').textContent = clock(cursor); return; }
  const p = playhead(); if (p == null) return; $('#clock').textContent = clock(p);
  if (mode === 'source' && !sel && p > view[1] && view[1] < cur.duration && !W.classList.contains('pan')) { show(p, view[1] - view[0]); }
  syncVideo(); draw();
})();
const toggle = guard(async () => { if (player.playing && mode === 'source') { const p = playhead(); player.stop(); if (p != null && !sel) cursor = p; draw(); } else await play(); });

// ---------- clean up ----------

const cleanFields = ['c-hp', 'c-hp-hz', 'c-hum', 'c-hum-hz', 'c-dn', 'c-dn-amt', 'c-trim', 'c-mono', 'c-norm', 'c-norm-db', 'c-fin', 'c-fout'];
function clean() {
  const v = i => $('#' + i).checked, n = i => +$('#' + i).value || 0;
  return {highpass: v('c-hp') ? n('c-hp-hz') : null, hum: v('c-hum') ? n('c-hum-hz') : null, denoise: v('c-dn') ? n('c-dn-amt') : null, trim: v('c-trim'), mono: v('c-mono'), normalize: v('c-norm') ? n('c-norm-db') : null, fade_in: n('c-fin'), fade_out: n('c-fout')};
}
const request = () => ({id: cur.id, start: sel?.[0] ?? 0, end: sel?.[1] ?? cur.duration, clean: clean(), noise});
function noiseText() { const q = info.quiet; $('#noise-from').textContent = noise ? `Noise from ${clock(noise[0], 1)}` : q != null ? `Noise from quietest spot, ${clock(q, 1)}` : ''; }
$('#noise-set').onclick = () => { if (sel) { noise = [...sel]; noiseText(); $('#c-dn').checked = true; cleanChanged(); toast('noise sample set. Now select the part you want to keep'); } };
function cleanChanged() { keep('clean', Object.fromEntries(cleanFields.map(i => [i, $('#' + i).type === 'checkbox' ? $('#' + i).checked : $('#' + i).value]))); if (mode === 'result' && player.playing) hear(true).catch(e => toast('! ' + e.message)); }
cleanFields.forEach(i => { const v = kept('clean', {})[i], e = $('#' + i); if (v != null) e.type === 'checkbox' ? e.checked = v : e.value = v; e.addEventListener('change', cleanChanged); });
let hearRun = 0;
async function hear(again) {
  if (!cur?.frames) return; if (player.playing && mode === 'result' && !again) return player.stop();
  const run = ++hearRun, body = request(), key = JSON.stringify(body); if (body.end - body.start > 600) throw Error('select a part of up to 10 minutes to hear the result');
  if (rendered?.key !== key) {
    $('#hear-note').textContent = 'Working'; let r;
    try { r = await api('render', body); } finally { if (run === hearRun) $('#hear-note').textContent = ''; }
    const i = await api('info?ref=' + r.ref); if (run !== hearRun) return; rendered = {key, ...r, ...i};
    const c = $('#result'); c.hidden = false; const t = await loadPeaks(r.ref, 0, i.duration, Math.round(c.clientWidth * devicePixelRatio)); const [g, w, ht] = prep(c); paint(g, t, 0, i.duration, w, 0, ht, C.foreground);
  }
  $('#hear-note').textContent = `${clock(rendered.duration, 2)}, peak ${rendered.peak > 0 ? (20 * Math.log10(rendered.peak)).toFixed(1) : '-inf'} dB${rendered.peak > 1 ? ', too loud' : ''}`;
  mode = 'result'; buttons(true); await player.play(rendered, {loop: $('#loop').checked});
}

// ---------- names ----------

class NameForm {
  constructor(box, change) {
    this.box = $(box); this.box.append($('#name-form').content.cloneNode(true)); this.variant = '';
    this.box.addEventListener('input', change); this.box.addEventListener('change', change);
  }
  q(k) { return this.box.querySelector(k); }
  set(p, use) { for (const k of ['type', 'original', 'name']) this.q(`[data-p=${k}]`).value = p[k] || ''; this.variant = p.variant || ''; this.q('[data-u=variant]').closest('label').hidden = !this.variant;
    if (use) for (const e of this.box.querySelectorAll('[data-u]')) e.checked = !!use[e.dataset.u]; }
  get() { const parts = {variant: this.variant}, use = {}; this.box.querySelectorAll('[data-p]').forEach(e => parts[e.dataset.p] = e.value); this.box.querySelectorAll('[data-u]').forEach(e => use[e.dataset.u] = e.checked); return {parts, use}; }
}
const USE = {number: true, original: true, bpm: true, pitch: true, octave: false, scale: true, variant: true};
const form = new NameForm('#save-form', () => { keep('use', form.get().use); nameSoon(); });
form.set({type: kept('type', '')}, kept('use', USE));
function full(f, p, d) { const {parts, use} = f.get(), x = fields(p); return {parts: {...parts, ...x, octave: x.pitch && x.pitch === d?.pitch?.note ? d.pitch.octave : null}, use}; }
let nameTimer, nameRun = 0;
function nameSoon() { clearTimeout(nameTimer); nameTimer = setTimeout(async () => { const run = ++nameRun; try { const r = await api('name', {...full(form, 'f', detected), folder: $('#s-folder').value}); if (run === nameRun) $('#filename').textContent = r.name; } catch {} }, 80); }
['#f-bpm', '#f-pitch', '#f-root', '#f-scale', '#s-folder'].forEach(i => $(i).addEventListener('input', nameSoon));
let saving = false;
async function save() {
  if (!cur?.frames || saving) return; if (!sel && cur.duration > 60 && !await ask({title: 'save the whole recording?', text: `nothing is selected. This saves all ${clock(cur.duration, 0)}.`, ok: 'Save all'})) return;
  saving = true; $('#save').disabled = true;
  try {
    const r = await api('save', {...request(), ...full(form, 'f', detected), folder: $('#s-folder').value, bits: +$('#s-bits').value, rate: +$('#s-rate').value || null});
    keep('type', form.get().parts.type); toast('saved ' + r.path); await loadLibrary();
  } finally { saving = false; $('#save').disabled = false; }
}
for (const [i, k] of [['#s-folder', 'folder'], ['#s-bits', 'bits'], ['#s-rate', 'rate'], ['#snap', 'snap']]) { if (kept(k) != null && i !== '#s-folder') $(i).value = kept(k); $(i).addEventListener('change', () => keep(k, $(i).value)); }

// ---------- stems ----------

let families;
on('#stems-open', 'click', async () => {
  if (!cur?.frames) return; families ??= await api('instruments'); if (!families.available) throw Error('the separation model is missing. Run setup.ps1');
  if (!$('#families').children.length) $('#families').append(...families.families.map(f => h('div', {}, h('h3', {textContent: f.name}), ...f.stems.map(s => h('label', {className: 'check'}, h('input', {type: 'checkbox', value: s.id}), s.label)))));
  const q = $('#stems-q'), len = sel ? sel[1] - sel[0] : cur.duration, tell = () => { const m = len / 60 * (q.value === 'best' ? 8 : 4.5); $('#stems-time').textContent = `Takes about ${m < 1.5 ? '1 minute' : m < 90 ? Math.round(m) + ' minutes' : (m / 60).toFixed(1) + ' hours'}. You can keep working.`; };
  $('#stems-range').textContent = sel ? `Selection ${clock(sel[0], 1)} to ${clock(sel[1], 1)}. Pick only what is really playing; the rest becomes "everything else".` : `The whole recording, ${clock(len, 0)}. Selecting a part first is much faster.`;
  q.onchange = tell; tell(); const d = $('#d-stems'); d.returnValue = 'cancel'; d.showModal();
});
$('#d-stems').addEventListener('close', guard(async () => { if ($('#d-stems').returnValue !== 'ok') return; const r = request(); await api('stems', {id: r.id, start: r.start, end: r.end, stems: $$('#families input:checked').map(e => e.value), quality: $('#stems-q').value}); toast('separating. The stems appear under the recording on the left'); poll(); }));

// ---------- sample folder ----------

let folder = null, picked = new Set(), active = null, sort = kept('sort', ['name', 1]), shown = [], slot = null;
const facts = f => { const m = f.meta?.parts || f.meta || {}; return {bpm: m.bpm, pitch: m.pitch, octave: m.octave, scale: m.root ? `${m.root} ${pretty(m.scale || '')}` : '', type: m.type}; };
async function loadLibrary() {
  lib = await api('library'); const names = new Set(lib.files.map(f => f.path)); picked = new Set([...picked].filter(p => names.has(p))); if (!names.has(active)) active = null; if (folder && !lib.folders.includes(folder)) folder = null;
  const want = $('#s-folder').value || kept('folder', ''); const opts = () => [h('option', {value: '', textContent: '(Sample folder)'}), ...lib.folders.map(f => h('option', {value: f, textContent: f}))];
  $('#s-folder').replaceChildren(...opts()); $('#s-folder').value = lib.folders.includes(want) ? want : ''; $('#move').replaceChildren(h('option', {value: '\0', textContent: 'Folder'}), ...opts());
  $('#types').replaceChildren(...[...new Set([...TYPES, ...lib.files.map(f => facts(f).type).filter(Boolean)])].map(t => h('option', {value: t})));
  $('#root-path').textContent = lib.root; $('#numbering').value = state.settings.numbering || 'library'; drawFolders(); drawRows(); nameSoon();
}
function drawFolders() {
  const count = f => lib.files.filter(x => f === null || x.folder === f || x.folder.startsWith(f + '/')).length;
  const row = (f, label, depth) => { const e = h('div', {className: 'item', tabIndex: 0, onclick() { folder = f; drawFolders(); drawRows(); }, onkeydown(ev) { if (ev.key === 'Enter') this.click(); }}, h('span', {className: 't', textContent: label, style: `padding-left:${depth * 2}ch`}), h('span', {className: 'dim', textContent: count(f)}));
    if (folder === f) e.setAttribute('aria-current', 'true');
    e.ondragover = ev => { if (ev.dataTransfer.types.includes('text/samples')) { ev.preventDefault(); e.classList.add('over'); } }; e.ondragleave = () => e.classList.remove('over'); e.ondrop = guard(async ev => { ev.preventDefault(); e.classList.remove('over'); await move(JSON.parse(ev.dataTransfer.getData('text/samples')), f || ''); }); return e; };
  $('#folders').replaceChildren(row(null, 'All samples', 0), ...lib.folders.map(f => row(f, f.split('/').pop(), f.split('/').length - 1)));
}
function mini(f) { return h('canvas', {className: 'mini', ariaHidden: 'true', thumb: f.thumb}); }
function drawMini(c) { const r = devicePixelRatio, w = c.width = c.clientWidth * r, ht = c.height = c.clientHeight * r, g = c.getContext('2d'), n = c.thumb.length; g.fillStyle = getComputedStyle(c).color; for (let i = 0; i < n; i++) { const y = Math.max(r, c.thumb[i] * ht); g.fillRect(i / n * w, (ht - y) / 2, Math.max(1, w / n - r), y); } }
function drawRows() {
  const words = $('#find').value.toLowerCase().split(/\s+/).filter(Boolean), [by, dir] = sort;
  shown = lib.files.filter(f => (folder === null || f.folder === folder || f.folder.startsWith(folder + '/')) && words.every(w => `${f.path} ${facts(f).scale} ${facts(f).bpm ? Math.round(facts(f).bpm) + 'bpm' : ''} ${facts(f).pitch || ''}`.toLowerCase().includes(w)));
  const val = f => ['name', 'duration', 'folder', 'modified'].includes(by) ? f[by] : facts(f)[by]; shown.sort((a, b) => { const x = val(a), y = val(b); if (x == null || x === '') return y == null || y === '' ? 0 : 1; if (y == null || y === '') return -1; return dir * (typeof x === 'number' ? x - y : String(x).localeCompare(y)); });
  $('#rows').replaceChildren(...shown.map(f => { const d = facts(f), t = v => h('td', {textContent: v ?? ''}); const tick = h('input', {type: 'checkbox', checked: picked.has(f.path), ariaLabel: 'tick ' + f.name, onclick: ev => { ev.stopPropagation(); mark(f.path); }});
    const e = h('tr', {draggable: true}, h('td', {}, tick), h('td', {className: 'n', textContent: f.name, title: f.meta?.source ? `from ${f.meta.source} at ${clock(f.meta.start || 0, 1)}` : f.path}), h('td', {}, mini(f)), t(d.bpm && Math.round(d.bpm)), t(d.pitch && d.pitch + (d.octave ?? '')), t(d.scale), t(f.duration != null ? (f.duration < 10 ? f.duration.toFixed(2) + ' s' : clock(f.duration, 0)) : ''), t(f.folder), t(new Date(f.modified * 1000).toLocaleDateString()));
    e.dataset.path = f.path; if (active === f.path) e.setAttribute('aria-selected', 'true'); e.onclick = guard(() => listen(f)); e.ondragstart = ev => ev.dataTransfer.setData('text/samples', JSON.stringify(picked.has(f.path) ? [...picked] : [f.path])); return e; }));
  if (tab === 'library') $$('#rows .mini').forEach(drawMini);
  $('#l-empty').hidden = !!shown.length; $('#l-empty').textContent = lib.files.length ? 'No sample matches.' : 'No samples yet. Cut one in the Create tab.'; $('#count').textContent = `${shown.length} sample${shown.length === 1 ? '' : 's'}`;
  $$('th[data-sort]').forEach(t => { t.dataset.sort === by ? t.setAttribute('aria-sort', dir > 0 ? 'ascending' : 'descending') : t.removeAttribute('aria-sort'); }); drawPicked();
}
function drawPicked() { const n = targets().length; $('#picked').textContent = picked.size ? `${picked.size} ticked` : ''; $('#all').checked = shown.length > 0 && shown.every(f => picked.has(f.path)); $('#move').disabled = $('#trash').disabled = !n; $('#rename').disabled = $('#reopen').disabled = n !== 1; drawSlots(); }
const targets = () => picked.size ? [...picked] : active ? [active] : [];
function mark(p) { picked.has(p) ? picked.delete(p) : picked.add(p); const e = $$('#rows tr').find(r => r.dataset.path === p); if (e) e.querySelector('input').checked = picked.has(p); drawPicked(); }
const sampleSrc = f => ({ref: 'l:' + f.path, sr: f.sr, channels: f.channels, frames: Math.round(f.duration * f.sr), gain: 1});
async function listen(f, opts = {}) {
  active = f.path; $$('#rows tr').forEach(r => r.dataset.path === active ? r.setAttribute('aria-selected', 'true') : r.removeAttribute('aria-selected')); $$('#rows tr').find(r => r.dataset.path === active)?.scrollIntoView({block: 'nearest'});
  slot = opts.slot ?? null; drawPicked(); if (!f.sr) throw Error('this format cannot be played here. Use Open in editor'); mode = 'sample'; const src = sampleSrc(f); if (opts.gain) src.gain = opts.gain; const p = player.play(src, {loop: !!opts.loop}); drawSlots(); await p;
}
const slots = () => lib.files.filter(f => picked.has(f.path)).slice(0, 9);
function drawSlots() {
  const s = slots(); $('#cmp-hint').textContent = picked.size < 2 ? 'Tick two or more samples' : picked.size > 9 ? 'The first 9 ticked samples' : '';
  $('#slots').replaceChildren(...(s.length > 1 ? s : []).map((f, i) => { const e = h('button', {className: 'slot' + (player.playing && mode === 'sample' && slot === f.path ? ' live' : ''), title: f.name, onclick: guard(() => compare(i))}, h('b', {textContent: `${i + 1} ${stem(f.name)}`}), mini(f)); return e; })); if (tab === 'library') $$('#slots .mini').forEach(drawMini);
}
async function compare(i) {
  const s = slots(), f = s[i]; if (s.length < 2 || !f) return; if (slot === f.path && player.playing) return player.stop();
  const quiet = Math.min(...s.map(x => x.level ?? 0)), gain = $('#cmp-match').checked && f.level != null ? 10 ** ((quiet - f.level) / 20) : 1;
  await listen(f, {slot: f.path, loop: $('#cmp-loop').checked, gain: Math.max(gain, .02)});
}
async function move(paths, to) { if (mode === 'sample') player.stop(); const r = await api('library/move', {paths, folder: to}); picked.clear(); active = null; await loadLibrary(); toast(`moved ${r.paths.length} to ${to || 'sample folder'}`); }
$('#move').addEventListener('change', guard(async () => { const to = $('#move').value; $('#move').value = '\0'; if (to !== '\0') await move(targets(), to); }));
on('#trash', 'click', async () => { const t = targets(); if (!await ask({title: `delete ${t.length} sample${t.length > 1 ? 's' : ''}?`, text: 'goes to the Windows Recycle Bin: ' + t.slice(0, 5).join(', ') + (t.length > 5 ? ` and ${t.length - 5} more` : ''), ok: 'Delete'})) return; player.stop(); await api('library/trash', {paths: t}); await loadLibrary(); });
on('#reopen', 'click', async () => { const r = await api('library/open', {path: targets()[0]}); player.stop(); setTab('create'); await poll(); await open(r.id); });
async function newFolder(then) { const n = await ask({title: 'new folder', text: 'use / for a folder inside a folder, for example drums/kicks', value: '', ok: 'Create'}); if (!n) return; const r = await api('library/folder', {name: n}); await loadLibrary(); then?.(r.path); }
on('#l-newfolder', 'click', () => newFolder()); on('#s-newfolder', 'click', () => newFolder(p => { $('#s-folder').value = p; keep('folder', p); nameSoon(); }));
on('#root-change', 'click', async () => { const r = await api('pick', {kind: 'library'}); if (r.path) { state.settings = await api('settings', {library: r.path}); await loadLibrary(); } });
on('#numbering', 'change', async () => { state.settings = await api('settings', {numbering: $('#numbering').value}); nameSoon(); });
$('#find').addEventListener('input', drawRows); $('#find-source').addEventListener('input', drawSources);
$('#all').addEventListener('change', () => { for (const f of shown) $('#all').checked ? picked.add(f.path) : picked.delete(f.path); drawRows(); });
$$('th[data-sort]').forEach(t => t.onclick = () => { sort = [t.dataset.sort, sort[0] === t.dataset.sort ? -sort[1] : 1]; keep('sort', sort); drawRows(); });

let rn = null; const rform = new NameForm('#rn-form', renameSoon); let rnTimer, rnRun = 0;
function renameSoon() { clearTimeout(rnTimer); rnTimer = setTimeout(guard(async () => { const run = ++rnRun; if (!rn) return; const r = await api('name', {...full(rform, 'r', rn.found), number: rn.f.number, folder: rn.f.folder}); if (run === rnRun) $('#rn-new').textContent = stem(r.name) + rn.f.name.slice(stem(rn.f.name).length).toLowerCase(); }), 80); }
['#r-bpm', '#r-pitch', '#r-root', '#r-scale'].forEach(i => $(i).addEventListener('input', renameSoon));
function fillRename(d) { $('#r-bpm').value = d.bpm ? +(+d.bpm).toFixed(1) : ''; $('#r-pitch').value = d.pitch || ''; $('#r-root').value = d.root || ''; $('#r-scale').value = d.scale || ''; }
$('#rename').onclick = () => { const f = lib.files.find(x => x.path === targets()[0]); if (!f) return; const p = f.meta?.parts; rn = {f, found: {pitch: {note: p?.pitch, octave: p?.octave}}}; $('#rn-old').textContent = f.name;
  rform.set(p || {original: stem(f.name).replace(/^\d{3,5}_/, '')}, f.meta?.use || {...USE, number: f.number != null, bpm: false, pitch: false, scale: false}); fillRename(p || {}); renameSoon(); const d = $('#d-rename'); d.returnValue = 'cancel'; d.showModal(); };
on('#rn-detect', 'click', async () => { const b = $('#rn-detect'); b.disabled = true; try { const d = await api('analyze', {ref: 'l:' + rn.f.path}); const old = fields('r'); if (d.pitch.note) rn.found = d;
  fillRename({bpm: d.bpm || old.bpm, pitch: d.pitch.note || old.pitch, ...(d.key.root ? d.key : old)}); if (!d.bpm && !d.pitch.note && !d.key.root) toast('nothing clear found in this sample'); renameSoon(); } finally { b.disabled = false; } });
$('#d-rename').addEventListener('close', guard(async () => { const f = rn?.f, data = rn && full(rform, 'r', rn.found); rn = null; if ($('#d-rename').returnValue !== 'ok' || !f) return; if (mode === 'sample') player.stop(); const r = await api('library/rename', {path: f.path, ...data}); picked.delete(f.path); active = r.path; await loadLibrary(); toast('renamed to ' + r.path); }));

// ---------- adding files, keys, tabs ----------

const added = r => { if (r.picked === 0) return; toast(r.added ? `added ${r.added} recording${r.added > 1 ? 's' : ''}` : 'nothing new to add'); return poll(); };
on('#add-files', 'click', async () => added(await api('pick', {kind: 'files'}))); on('#add-folder', 'click', async () => added(await api('pick', {kind: 'folder'})));
on('#add-path', 'submit', async ev => { ev.preventDefault(); const i = ev.target.path; if (!i.value.trim()) return; const r = await api('sources', {paths: [i.value]}); i.value = ''; await added(r); });
const hasFiles = ev => ev.dataTransfer?.types.includes('Files'); let depth = 0;
addEventListener('dragenter', ev => { if (hasFiles(ev)) { depth++; $('#drop').hidden = false; } }); addEventListener('dragleave', ev => { if (hasFiles(ev) && --depth <= 0) { depth = 0; $('#drop').hidden = true; } }); addEventListener('dragover', ev => { if (hasFiles(ev)) ev.preventDefault(); });
async function walk(e) { if (e.isFile) return [await new Promise((y, n) => e.file(y, n))]; const r = e.createReader(), out = []; for (;;) { const b = await new Promise((y, n) => r.readEntries(y, n)); if (!b.length) return out; for (const x of b) out.push(...await walk(x)); } }
addEventListener('drop', guard(async ev => { if (!hasFiles(ev)) return; ev.preventDefault(); depth = 0; $('#drop').hidden = true; const entries = [...ev.dataTransfer.items].map(i => i.webkitGetAsEntry?.()).filter(Boolean), files = []; for (const e of entries) files.push(...await walk(e));
  let n = 0, bad = 0; for (const f of files) { toast(`copying ${f.name}`); const r = await fetch('/api/upload?name=' + encodeURIComponent(f.name), {method: 'POST', body: f}); r.ok ? n++ : bad++; poll(); } toast(`added ${n}` + (bad ? `, skipped ${bad} that are not audio or video` : '')); setTab('create'); }));

function setTab(t) { if (t === tab) return; player.stop(); tab = t; for (const n of ['create', 'library']) { $('#' + n).hidden = n !== t; $('#tab-' + n).setAttribute('aria-selected', n === t); } if (t === 'library') loadLibrary().catch(e => toast('! ' + e.message)); else redraw(); }
$('#tab-create').onclick = () => setTab('create'); $('#tab-library').onclick = () => setTab('library');
on('#play', 'click', toggle); on('#hear', 'click', () => hear()); on('#save', 'click', save);
$('#loop').addEventListener('change', guard(async () => { if (player.playing && mode === 'source') await play(playhead()); else if (player.playing && mode === 'result') await hear(true); }));
$('#zoom-in').onclick = () => cur?.frames && zoom(.5); $('#zoom-out').onclick = () => cur?.frames && zoom(2); $('#zoom-all').onclick = () => cur?.frames && show(0, cur.duration); $('#zoom-sel').onclick = () => { if (sel) { const n = (sel[1] - sel[0]) * 1.1; show((sel[0] + sel[1]) / 2 - n / 2, Math.min(n, cur.duration)); } };
$('#prev').onclick = () => step(-1); $('#next').onclick = () => step(1); $('#sel-clear').onclick = () => { sel = null; selected(); };
$('#volume').value = kept('volume', .9); player.setVolume(+$('#volume').value); $('#volume').addEventListener('input', () => { player.setVolume(+$('#volume').value); keep('volume', +$('#volume').value); });
addEventListener('keydown', ev => {
  if (document.querySelector('dialog[open]')) return; const save_ = (ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === 's';
  if (save_) { ev.preventDefault(); if (tab === 'create') guard(save)(); return; } if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
  const e = ev.target, typing = e.matches('input:not([type=checkbox]):not([type=range]),select,textarea'); if (typing || (e.matches('button,input') && ev.key === ' ' && e.id !== 'play' && !e.classList.contains('slot'))) return;
  const go = {create: {' ': toggle, l: () => $('#loop').click(), h: guard(() => hear()), ArrowRight: () => step(1), ArrowLeft: () => step(-1), '+': () => $('#zoom-in').click(), '-': () => $('#zoom-out').click()},
    library: {' ': guard(async () => { if (player.playing) player.stop(); else { const f = lib.files.find(x => x.path === active); if (f) await listen(f); } }), x: () => active && mark(active),
      ...Object.fromEntries([1, -1].map(d => [d > 0 ? 'ArrowDown' : 'ArrowUp', guard(async () => { const i = shown.findIndex(f => f.path === active), f = shown[i < 0 ? 0 : i + d]; if (f) await listen(f); })])), ...Object.fromEntries([...Array(9)].map((_, i) => [String(i + 1), guard(() => compare(i))]))}}[tab][ev.key];
  if (go && !(e.type === 'range')) { ev.preventDefault(); go(); }
});
poll(); loadLibrary().catch(e => toast('! ' + e.message)); selText();
